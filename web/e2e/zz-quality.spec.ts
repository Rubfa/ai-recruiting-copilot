/**
 * M3 切片 E · 质量门禁（主路由/可访问性/响应式复用 scenario-one / scenario-two 的隔离数据）：
 * 1) 静态卫生：无占位/外部资源/CDN，构建产物存在且不入库；
 * 2) 主路由渲染零 console/pageerror，全部请求同源；
 * 3) 可访问性基础：lang、控件标签、可交互名称、键盘焦点可见、正文/侧栏对比度；
 * 4) 1280×800 与 820×1024 无横向溢出，并保存平板响应式截图；
 * 5) 空态、加载骨架与 500 错误态中文引导、重试恢复与截图（全部使用确定性 route fixture，不依赖前置场景数据）。
 */
import { execFileSync } from 'node:child_process'
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { isAbsolute, join, relative } from 'node:path'
import { expect, test, type APIRequestContext, type Page } from '@playwright/test'
import { SHOT_DIR, WEB_ROOT, apiData, shot, trackPage } from './helpers'

const BASE_URL = `http://127.0.0.1:${process.env.M3_E2E_PORT || '8907'}`

interface Ids {
  appId: string
  completedId: string
  inProgressId: string
}

async function resolveIds(request: APIRequestContext): Promise<Ids> {
  const screenings = await apiData<{
    screenings: Array<{ application_id: string; run_version: number }>
  }>(request, '/api/screenings?application_id=app-m3-e2e-01&limit=10')
  const appRow = screenings.screenings.find((row) => Number(row.run_version) === 2) || screenings.screenings[0]
  expect(appRow, '场景一应已生成 app-m3-e2e-01 的锁版题单运行').toBeTruthy()

  const interviews = await apiData<{ interviews: Array<{ interview_id: string; status: string }> }>(
    request,
    '/api/interviews',
  )
  const completed = interviews.interviews.find((row) => row.status === 'completed')
  const inProgress = interviews.interviews.find((row) => row.status === 'in_progress')
  expect(completed, '场景二应已产生完成状态的面试').toBeTruthy()
  expect(inProgress, '场景二应已产生进行中的面试').toBeTruthy()
  return {
    appId: appRow.application_id,
    completedId: completed!.interview_id,
    inProgressId: inProgress!.interview_id,
  }
}

/** 递归收集源码文件（供静态卫生扫描）。 */
function collectSourceFiles(dir: string): string[] {
  const out: string[] = []
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry)
    const stats = statSync(full)
    if (stats.isDirectory()) out.push(...collectSourceFiles(full))
    else if (/\.(vue|ts|css|html)$/.test(entry)) out.push(full)
  }
  return out
}

/** 主路由加载完成等待：页面壳出现、加载态消失，并对详情页等待关键内容。 */
async function openRoute(page: Page, path: string): Promise<void> {
  await page.goto(path)
  await expect(page.locator('main#main-content')).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('[data-testid="state-panel"][data-variant="loading"]')).toHaveCount(0, {
    timeout: 30_000,
  })
  if (/^\/reports\/[^/]+\/?$/.test(path)) {
    await expect(page.locator('[data-testid="report-detail-page"]')).toBeVisible({ timeout: 30_000 })
  } else if (/^\/reports\/?$/.test(path)) {
    await expect(page.locator('[data-testid="report-cards"]')).toBeVisible({ timeout: 30_000 })
  } else if (/^\/question-sets\/[^/]+\/?$/.test(path)) {
    await expect(page.locator('[data-testid="qs-detail"]')).toBeVisible({ timeout: 30_000 })
  } else if (/^\/question-sets\/?$/.test(path)) {
    await expect(page.locator('[data-testid="question-set-list"]')).toBeVisible({ timeout: 30_000 })
  } else if (/^\/candidates\/?$/.test(path)) {
    await expect(page.locator('[data-testid="candidate-table"]')).toBeVisible({ timeout: 30_000 })
  } else if (/^\/interviews\/?$/.test(path)) {
    await expect(page.locator('[data-testid^="persona-card-"]')).toHaveCount(3, { timeout: 30_000 })
  } else if (/^\/final-reports\/?$/.test(path)) {
    await expect(page.locator('[data-testid="final-reports-list"]')).toBeVisible({ timeout: 30_000 })
  } else if (/^\/interviews\/[^/]+\/report\/?$/.test(path)) {
    await expect(page.locator('[data-testid="report-hero"]')).toBeVisible({ timeout: 30_000 })
  } else if (/^\/interviews\/[^/]+\/?$/.test(path)) {
    await expect(page.locator('[data-testid="realtime-panel"]')).toBeVisible({ timeout: 30_000 })
  }
  // 等待页面过渡动画结束，保证布局测量与对比度采样稳定。
  await page.waitForTimeout(450)
}

/** 运行时占位/开发占位文案检查（只检查可见文本）。 */
async function assertNoPlaceholderText(page: Page, route: string): Promise<void> {
  const text = await page.locator('body').innerText()
  expect(text, `${route} 可见文本不应包含开发占位`).not.toMatch(
    /ModulePending|Lorem ipsum|TODO\b|FIXME\b|页面待实现|待实现占位|开发占位/,
  )
  expect(text, `${route} 不应出现替换字符`).not.toContain('\uFFFD')
}

interface ContrastViolation {
  text: string
  tag: string
  cls: string
  testid: string
  fg: string
  bg: string
  ratio: number
  threshold: number
  fontSize: number
  fontWeight: string
}

/**
 * WCAG 2.x 对比度检查：对 selector 范围内直接包含文本的元素，按实际有效背景色计算
 * 对比度；大号文本（≥24px 或 ≥18.66px 且粗体）门槛 3:1，普通文本 4.5:1。
 * overrideBg 用于渐变深色侧栏（按最保守的 #0f172a 底色计算）。
 */
async function contrastViolations(
  page: Page,
  selector: string,
  overrideBg: string | null,
): Promise<ContrastViolation[]> {
  return page.evaluate(
    ({ rootSelector, bgOverride }) => {
      type Rgba = [number, number, number, number]
      const parse = (value: string): Rgba | null => {
        const m = value.match(/rgba?\(([^)]+)\)/i)
        if (!m) return null
        const parts = m[1]
          .split(/[,\s/]+/)
          .filter(Boolean)
          .map(Number)
        if (parts.length < 3 || parts.some((n) => Number.isNaN(n))) return null
        return [parts[0], parts[1], parts[2], parts.length > 3 ? parts[3] : 1]
      }
      const parseHex = (hex: string): Rgba => {
        const raw = hex.replace('#', '')
        const value = raw.length === 3 ? raw.split('').map((c) => c + c).join('') : raw
        return [
          parseInt(value.slice(0, 2), 16),
          parseInt(value.slice(2, 4), 16),
          parseInt(value.slice(4, 6), 16),
          1,
        ]
      }
      const lum = (c: Rgba): number => {
        const f = (v: number) => {
          const s = v / 255
          return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
        }
        return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])
      }
      const ratioOf = (a: Rgba, b: Rgba): number => {
        const l1 = lum(a)
        const l2 = lum(b)
        return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)
      }
      const blend = (fg: Rgba, bg: Rgba): Rgba => {
        const a = fg[3]
        return [fg[0] * a + bg[0] * (1 - a), fg[1] * a + bg[1] * (1 - a), fg[2] * a + bg[2] * (1 - a), 1]
      }
      const override = bgOverride ? parseHex(bgOverride) : null
      /** 解析元素上最近的背景：渐变取全部色标（逐色标验最差对比度），纯色取 backgroundColor。 */
      const bgCandidates = (el: Element): Rgba[] => {
        if (override) return [override]
        let cur: Element | null = el
        let under: Rgba = [255, 255, 255, 1]
        while (cur) {
          const style = getComputedStyle(cur)
          const image = style.backgroundImage || ''
          if (image && image !== 'none' && /gradient/i.test(image)) {
            const stops = (image.match(/rgba?\([^)]+\)/gi) || [])
              .map(parse)
              .filter((c): c is Rgba => Boolean(c) && c[3] > 0.01)
            if (stops.length) {
              return stops.map((c) => (c[3] >= 0.999 ? c : blend(c, under)))
            }
          }
          const bg = parse(style.backgroundColor)
          if (bg && bg[3] > 0.01) {
            under = bg[3] >= 0.999 ? bg : blend(bg, [255, 255, 255, 1])
            return [under]
          }
          cur = cur.parentElement
        }
        return [under]
      }

      const root = document.querySelector(rootSelector)
      if (!root) return []
      const violations: ContrastViolation[] = []
      const elements = Array.from(root.querySelectorAll('*')) as HTMLElement[]
      for (const el of elements) {
        if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'OPTION', 'TEMPLATE'].includes(el.tagName)) continue
        const direct = Array.from(el.childNodes)
          .filter((n) => n.nodeType === Node.TEXT_NODE)
          .map((n) => (n.textContent || '').trim())
          .join(' ')
          .trim()
        if (!direct) continue
        if (el.closest('[aria-hidden="true"]') || el.closest('.sr-only')) continue
        if (el.matches('button:disabled, [disabled], [aria-disabled="true"]')) continue
        if (el.closest('button:disabled, [aria-disabled="true"]')) continue
        const style = getComputedStyle(el)
        if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) < 0.5) continue
        const rect = el.getBoundingClientRect()
        if (rect.width < 4 || rect.height < 4) continue
        const fgRaw = parse(style.color)
        if (!fgRaw) continue
        const size = parseFloat(style.fontSize)
        if (!size || size < 1) continue
        const weight = parseInt(style.fontWeight, 10) || 400
        const large = size >= 24 || (size >= 18.66 && weight >= 700)
        const threshold = large ? 3 : 4.5
        // 渐变背景对所有色标取最差对比度（文字可能落在渐变任一段上）
        let worstRatio = Infinity
        let worstBg: Rgba = [255, 255, 255, 1]
        for (const bgCandidate of bgCandidates(el)) {
          const fg = fgRaw[3] >= 0.999 ? fgRaw : blend(fgRaw, bgCandidate)
          const r = ratioOf(fg, bgCandidate)
          if (r < worstRatio) {
            worstRatio = r
            worstBg = bgCandidate
          }
        }
        const ratio = worstRatio
        if (ratio + 0.01 < threshold) {
          violations.push({
            text: direct.slice(0, 48),
            tag: el.tagName.toLowerCase(),
            cls: String(el.className || '').slice(0, 60),
            testid: el.getAttribute('data-testid') || el.closest('[data-testid]')?.getAttribute('data-testid') || '',
            fg: style.color,
            bg: `rgb(${Math.round(worstBg[0])}, ${Math.round(worstBg[1])}, ${Math.round(worstBg[2])})`,
            ratio: Math.round(ratio * 100) / 100,
            threshold,
            fontSize: size,
            fontWeight: style.fontWeight,
          })
        }
      }
      return violations
    },
    { rootSelector: selector, bgOverride: overrideBg },
  )
}

/** 表单控件标签检查：必须存在 label[for]/aria-label/aria-labelledby/包裹 label/placeholder 之一。 */
async function controlLabelViolations(page: Page): Promise<Array<Record<string, string>>> {
  return page.evaluate(() => {
    const violations: Array<Record<string, string>> = []
    const visible = (el: Element): boolean => {
      const style = getComputedStyle(el)
      if (style.display === 'none' || style.visibility === 'hidden') return false
      if (el.closest('[aria-hidden="true"]')) return false
      const rect = el.getBoundingClientRect()
      return rect.width > 2 && rect.height > 2
    }
    const controls = Array.from(document.querySelectorAll('input, select, textarea')).filter((el) => {
      if (el.tagName === 'INPUT' && (el as HTMLInputElement).type === 'hidden') return false
      return visible(el)
    })
    for (const el of controls) {
      const html = el as HTMLInputElement
      const ariaLabel = (el.getAttribute('aria-label') || '').trim()
      const labelledBy = (el.getAttribute('aria-labelledby') || '')
        .split(/\s+/)
        .map((id) => document.getElementById(id)?.textContent || '')
        .join(' ')
        .trim()
      const labels = Array.from((el as HTMLInputElement).labels || [])
        .map((label) => (label.textContent || '').trim())
        .join(' ')
        .trim()
      const placeholder = (el.getAttribute('placeholder') || '').trim()
      const title = (el.getAttribute('title') || '').trim()
      if (!ariaLabel && !labelledBy && !labels && !placeholder && !title) {
        violations.push({
          tag: el.tagName.toLowerCase(),
          type: html.type || '',
          id: el.id || '',
          testid: el.getAttribute('data-testid') || '',
          name: el.getAttribute('name') || '',
        })
      }
    }
    return violations
  })
}

/** 可交互元素可访问名称检查（按钮/链接/单选/选项卡等必须有可见文本或 aria-label/title）。 */
async function interactiveNameViolations(page: Page): Promise<Array<Record<string, string>>> {
  return page.evaluate(() => {
    const violations: Array<Record<string, string>> = []
    const visible = (el: Element): boolean => {
      const style = getComputedStyle(el)
      if (style.display === 'none' || style.visibility === 'hidden') return false
      if (el.closest('[aria-hidden="true"]')) return false
      const rect = el.getBoundingClientRect()
      return rect.width > 2 && rect.height > 2
    }
    const selector =
      'button, a[href], [role="button"], [role="radio"], [role="tab"], [role="switch"], [role="checkbox"], [role="link"]'
    for (const el of Array.from(document.querySelectorAll(selector))) {
      if (el.matches('[disabled], [aria-disabled="true"]')) continue
      if (!visible(el)) continue
      const ariaLabel = (el.getAttribute('aria-label') || '').trim()
      const labelledBy = (el.getAttribute('aria-labelledby') || '')
        .split(/\s+/)
        .map((id) => document.getElementById(id)?.textContent || '')
        .join(' ')
        .trim()
      const text = ((el as HTMLElement).innerText || '').trim()
      const title = (el.getAttribute('title') || '').trim()
      const imgAlt = Array.from(el.querySelectorAll('img[alt]'))
        .map((img) => (img.getAttribute('alt') || '').trim())
        .join(' ')
        .trim()
      if (!ariaLabel && !labelledBy && !text && !title && !imgAlt) {
        violations.push({
          tag: el.tagName.toLowerCase(),
          cls: String(el.className || '').slice(0, 60),
          testid: el.getAttribute('data-testid') || '',
          html: el.outerHTML.slice(0, 160),
        })
      }
    }
    return violations
  })
}

test.describe.serial('质量门禁：卫生、可访问性、响应式与错误态', () => {
  test('静态卫生：无占位/外部资源/CDN，web/dist 不入库', async () => {
    // 1) 源码无开发占位与替换字符
    const sourceFiles = collectSourceFiles(join(WEB_ROOT, 'src'))
    sourceFiles.push(join(WEB_ROOT, 'index.html'))
    const badTokens: string[] = []
    const externalRefs: string[] = []
    for (const file of sourceFiles) {
      const content = readFileSync(file, 'utf8')
      const rel = relative(WEB_ROOT, file).replace(/\\/g, '/')
      expect(content, `${rel} 不应包含 U+FFFD 替换字符`).not.toContain('\uFFFD')
      if (/ModulePending|Lorem ipsum|TODO\b|FIXME\b/.test(content)) badTokens.push(rel)
      if (/https?:\/\//.test(content)) externalRefs.push(rel)
    }
    expect(badTokens, '源码中不应残留 ModulePending / Lorem / TODO / FIXME').toEqual([])
    expect(externalRefs, '源码中不应引用外部 http(s) 资源').toEqual([])

    // 2) 构建产物存在、lang=zh-CN、只引用本地 /assets 资源
    const distIndexPath = join(WEB_ROOT, 'dist', 'index.html')
    expect(existsSync(distIndexPath), '运行 E2E 前应先构建 web/dist').toBe(true)
    const distIndex = readFileSync(distIndexPath, 'utf8')
    expect(distIndex).toMatch(/<html[^>]*\blang="zh-CN"/)
    expect(distIndex).toContain('AI 招聘助手')
    const externalTag = distIndex.match(/(?:src|href)\s*=\s*["']https?:\/\/[^"']+["']/i)
    expect(externalTag, 'dist/index.html 不应引用外部脚本/样式/CDN').toBeNull()
    const assetRefs = Array.from(distIndex.matchAll(/(?:src|href)\s*=\s*["'](\/assets\/[^"']+)["']/g)).map(
      (m) => m[1],
    )
    expect(assetRefs.length, 'dist/index.html 应引用本地 /assets 构建产物').toBeGreaterThan(0)
    for (const ref of assetRefs) {
      expect(existsSync(join(WEB_ROOT, 'dist', ref.replace(/^\//, ''))), `构建资源应存在：${ref}`).toBe(true)
    }
    // dist 样式不应 @import 外部字体/样式
    const assetsDir = join(WEB_ROOT, 'dist', 'assets')
    for (const entry of readdirSync(assetsDir)) {
      if (!entry.endsWith('.css')) continue
      const css = readFileSync(join(assetsDir, entry), 'utf8')
      expect(css, `${entry} 不应 @import 外部样式/字体`).not.toMatch(/@import\s+(?:url\()?\s*["']?https?:\/\//i)
      expect(css, `${entry} 不应 url() 引用外部资源`).not.toMatch(/url\(\s*["']?https?:\/\//i)
    }

    // 3) 构建产物与依赖、测试产物均不得被 Git 跟踪
    const tracked = execFileSync(
      'git',
      ['ls-files', 'web/dist', 'web/node_modules', 'web/test-results', 'web/playwright-report', 'data'],
      { cwd: join(WEB_ROOT, '..'), encoding: 'utf8' },
    ).trim()
    expect(tracked, 'web/dist、node_modules、测试产物与 data/ 不应入库').toBe('')

    // 4) E2E 截图产物必须落在未跟踪目录，绝不能写回受跟踪的 docs/ 交付截图。
    const repoRoot = join(WEB_ROOT, '..')
    const shotRel = relative(repoRoot, SHOT_DIR).replace(/\\/g, '/')
    expect(
      shotRel === 'docs' || shotRel.startsWith('docs/'),
      `E2E 截图目录不得位于受跟踪的 docs/ 下：${shotRel}`,
    ).toBe(false)
    const shotOutsideRepo = shotRel === '..' || shotRel.startsWith('../') || isAbsolute(shotRel)
    if (!shotOutsideRepo) {
      let ignored = true
      try {
        execFileSync('git', ['check-ignore', '-q', join(shotRel, 'probe.png')], { cwd: repoRoot })
      } catch {
        ignored = false
      }
      expect(ignored, `仓库内 E2E 截图目录必须被 .gitignore 忽略：${shotRel}`).toBe(true)
    }
    const docShotsDirty = execFileSync('git', ['status', '--porcelain', '--', 'docs/assets/m3'], {
      cwd: repoRoot,
      encoding: 'utf8',
    }).trim()
    expect(docShotsDirty, 'E2E 运行不得改动受跟踪的 docs/assets/m3/ 交付截图').toBe('')
  })

  test('主路由零错误、同源请求、无占位文案、html lang=zh-CN', async ({ page, request }) => {
    const ids = await resolveIds(request)
    const tracker = trackPage(page)
    const requestUrls: string[] = []
    page.on('request', (req) => {
      if (/^https?:\/\//i.test(req.url())) requestUrls.push(req.url())
    })

    const routes = [
      '/jobs',
      '/candidates',
      '/reports',
      `/reports/${ids.appId}?run_version=2`,
      '/question-sets',
      `/question-sets/${ids.appId}`,
      '/interviews',
      '/final-reports',
      `/interviews/${ids.completedId}/report`,
      `/interviews/${ids.inProgressId}`,
    ]
    for (const route of routes) {
      await openRoute(page, route)
      expect(await page.evaluate(() => document.documentElement.lang), `${route} html lang`).toBe('zh-CN')
      await assertNoPlaceholderText(page, route)
    }

    expect(requestUrls.length, '应捕获到页面请求').toBeGreaterThan(0)
    const external = requestUrls.filter((url) => !url.startsWith(BASE_URL))
    expect(external, '全部网络请求必须同源（无外部 CDN/字体/遥测）').toEqual([])
    tracker.assertClean()
  })

  test('可访问性：控件标签、可交互名称、Tab 焦点可见、正文与侧栏对比度', async ({ page, request }) => {
    const ids = await resolveIds(request)
    const tracker = trackPage(page)
    const labelViolations: Array<Record<string, unknown>> = []
    const nameViolations: Array<Record<string, unknown>> = []
    const contrast: Array<Record<string, unknown>> = []
    const sidebarContrast: Array<Record<string, unknown>> = []

    const routes = [
      '/jobs',
      '/candidates',
      '/reports',
      `/reports/${ids.appId}?run_version=2`,
      '/question-sets',
      `/question-sets/${ids.appId}`,
      '/interviews',
      '/final-reports',
      `/interviews/${ids.completedId}/report`,
      `/interviews/${ids.inProgressId}`,
    ]
    for (const route of routes) {
      await openRoute(page, route)
      const labels = await controlLabelViolations(page)
      for (const item of labels) labelViolations.push({ route, ...item })
      const names = await interactiveNameViolations(page)
      for (const item of names) nameViolations.push({ route, ...item })
      const mainContrast = await contrastViolations(page, 'main#main-content', null)
      for (const item of mainContrast) contrast.push({ route, ...item })
      const sideContrast = await contrastViolations(page, '.sidebar', '#0f172a')
      for (const item of sideContrast) sidebarContrast.push({ route, ...item })
    }

    expect(labelViolations, `表单控件缺少标签/aria-label/placeholder：${JSON.stringify(labelViolations.slice(0, 20), null, 2)}`).toEqual([])
    expect(nameViolations, `可交互元素缺少可访问名称：${JSON.stringify(nameViolations.slice(0, 20), null, 2)}`).toEqual([])
    expect(contrast, `正文/按钮对比度未达 4.5:1（大号 3:1）：${JSON.stringify(contrast.slice(0, 25), null, 2)}`).toEqual([])
    expect(
      sidebarContrast,
      `侧栏文字对比度未达 4.5:1：${JSON.stringify(sidebarContrast.slice(0, 25), null, 2)}`,
    ).toEqual([])

    // Tab 键盘可达且焦点可见（导航/上传控件/筛选控件）
    await openRoute(page, '/candidates')
    await page.locator('body').click({ position: { x: 4, y: 4 } })
    const focused: Array<{ tag: string; name: string; outline: string; shadow: string }> = []
    for (let i = 0; i < 6; i += 1) {
      await page.keyboard.press('Tab')
      const info = await page.evaluate(() => {
        const el = document.activeElement as HTMLElement | null
        if (!el) return null
        const style = getComputedStyle(el)
        return {
          tag: el.tagName,
          name: (el.getAttribute('aria-label') || el.innerText || el.getAttribute('title') || '').trim().slice(0, 30),
          outline: `${style.outlineStyle} ${style.outlineWidth} ${style.outlineColor}`,
          shadow: style.boxShadow,
        }
      })
      if (info) focused.push(info)
    }
    const interactiveFocused = focused.filter((f) =>
      ['BUTTON', 'A', 'INPUT', 'SELECT', 'TEXTAREA'].includes(f.tag),
    )
    expect(interactiveFocused.length, 'Tab 应能聚焦到可交互元素').toBeGreaterThanOrEqual(3)
    for (const focus of interactiveFocused) {
      const outlineVisible = !/^none/.test(focus.outline) && !/\b0px\b/.test(focus.outline)
      const shadowVisible = Boolean(focus.shadow) && focus.shadow !== 'none'
      expect(
        outlineVisible || shadowVisible,
        `键盘焦点应有可见指示：${JSON.stringify(focus)}`,
      ).toBe(true)
    }

    tracker.assertClean()
  })

  test('1280×800 与 820×1024 页面无横向溢出', async ({ page, request }) => {
    const ids = await resolveIds(request)
    const tracker = trackPage(page)
    const routes = [
      '/jobs',
      '/candidates',
      '/reports',
      `/reports/${ids.appId}?run_version=2`,
      '/question-sets',
      `/question-sets/${ids.appId}`,
      '/interviews',
      '/final-reports',
      `/interviews/${ids.completedId}/report`,
      `/interviews/${ids.inProgressId}`,
    ]
    const viewports = [
      { width: 1280, height: 800, label: 'desktop-1280' },
      { width: 820, height: 1024, label: 'tablet-820' },
    ]
    for (const viewport of viewports) {
      await page.setViewportSize({ width: viewport.width, height: viewport.height })
      for (const route of routes) {
        await openRoute(page, route)
        const metrics = await page.evaluate(() => ({
          docScrollWidth: document.documentElement.scrollWidth,
          bodyScrollWidth: document.body.scrollWidth,
          innerWidth: window.innerWidth,
          clientWidth: document.documentElement.clientWidth,
        }))
        expect(
          metrics.docScrollWidth,
          `${viewport.label} ${route} 不应横向溢出（scrollWidth=${metrics.docScrollWidth}, innerWidth=${metrics.innerWidth}, bodyScrollWidth=${metrics.bodyScrollWidth}）`,
        ).toBeLessThanOrEqual(metrics.innerWidth + 1)
        expect(
          metrics.docScrollWidth,
          `${viewport.label} ${route} 的 scrollWidth 不应超过 clientWidth+1`,
        ).toBeLessThanOrEqual(metrics.clientWidth + 1)
      }
      if (viewport.width === 820) {
        await openRoute(page, '/jobs')
        await shot(page, '22-tablet-jobs.png', { fullPage: true })
        await openRoute(page, '/final-reports')
        await shot(page, '23-tablet-final-reports.png', { fullPage: true })
        await openRoute(page, '/candidates')
        await shot(page, '24-tablet-candidates.png', { fullPage: true })
      }
    }
    tracker.assertClean()
  })

  test('空态、加载骨架、500 错误态中文引导与重试恢复', async ({ page }) => {
    const tracker = trackPage(page, { allowStatuses: [500] })
    const okHeaders = { 'content-type': 'application/json; charset=utf-8' }

    // 1) 加载骨架：挂起 /api/interviews，验证 loading 面板可见
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    await page.route('**/api/interviews', async (route) => {
      await gate
      await route.fulfill({
        status: 200,
        headers: okHeaders,
        body: JSON.stringify({
          ok: true,
          data: { interviews: [], total: 0 },
          error: null,
          evidence_refs: [],
          meta: {},
          trace_id: 'e2e-empty',
        }),
      })
    })
    await page.goto('/final-reports')
    await expect(page.locator('[data-testid="state-panel"][data-variant="loading"]')).toBeVisible({
      timeout: 15_000,
    })
    release()
    const emptyPanel = page.locator('[data-testid="final-reports-empty"]')
    await expect(emptyPanel).toBeVisible({ timeout: 15_000 })
    await expect(emptyPanel).toContainText('还没有可查看的终评报告')
    await expect(emptyPanel).toContainText('python -m app.cli')
    // 空列表 fixture 不得渲染列表或报告卡，确认命中的是确定性空态数据。
    await expect(page.locator('[data-testid="final-reports-list"]')).toHaveCount(0)
    await expect(page.locator('[data-testid^="final-report-card-"]')).toHaveCount(0)
    await shot(page, '20-final-reports-empty.png')
    await page.unroute('**/api/interviews')

    // 2) 500 错误态：中文提示 + 重试按钮，无堆栈/绝对路径
    await page.route('**/api/interviews', async (route) => {
      await route.fulfill({
        status: 500,
        headers: okHeaders,
        body: JSON.stringify({
          ok: false,
          data: null,
          error: { code: 'INTERNAL_ERROR', message: '服务暂时不可用，请稍后重试。', retryable: true },
          evidence_refs: [],
          meta: {},
          trace_id: 'e2e-500',
        }),
      })
    })
    await page.reload()
    const errorBanner = page.locator('[data-testid="final-reports-load-error"]')
    await expect(errorBanner).toBeVisible({ timeout: 15_000 })
    await expect(errorBanner).toContainText('服务暂时不可用')
    const errorText = await page.locator('main#main-content').innerText()
    expect(errorText).not.toContain('Traceback')
    expect(errorText).not.toMatch(/[A-Za-z]:\\|\/web\/dist|\/app\/api/)
    await shot(page, '21-final-reports-error-500.png')

    // 3) 重试恢复：解除 500 拦截后改用确定性 3 场 fixture（2 场已出报告 + 1 场进行中），
    //    不再依赖 scenario spec 预置的真实数据库，保证本用例可单独运行；
    //    保留既有「列表可见 + 3 张报告卡」断言，并额外校验 fixture 内容实际渲染。
    const retryInterviews = [
      {
        interview_id: 'e2e-report-01',
        application_id: 'app-m3-e2e-01',
        status: 'completed',
        ended_at: '2026-01-01T10:00:00Z',
        report_meta: {
          recommendation: '推荐',
          average_score: 8.2,
          hr_decision: '通过',
          hr_reason: 'E2E 确定性夹具',
          hr_operator: 'e2e',
          hr_decided_at: '2026-01-01T10:05:00Z',
        },
      },
      {
        interview_id: 'e2e-report-02',
        application_id: 'app-m3-e2e-02',
        status: 'awaiting_hr',
        ended_at: '2026-01-01T11:00:00Z',
        report_meta: {
          recommendation: '强烈推荐',
          average_score: 9.1,
          hr_decision: null,
          hr_reason: null,
          hr_operator: null,
          hr_decided_at: null,
        },
      },
      {
        interview_id: 'e2e-report-03',
        application_id: 'app-m3-e2e-03',
        status: 'in_progress',
        report_meta: null,
        turn_no: 1,
      },
    ]
    await page.unroute('**/api/interviews')
    await page.route('**/api/interviews', async (route) => {
      await route.fulfill({
        status: 200,
        headers: okHeaders,
        body: JSON.stringify({
          ok: true,
          data: { interviews: retryInterviews, total: retryInterviews.length },
          error: null,
          evidence_refs: [],
          meta: {},
          trace_id: 'e2e-retry-fixture',
        }),
      })
    })
    await errorBanner.locator('button', { hasText: '重试' }).click()
    await expect(page.locator('[data-testid="final-reports-load-error"]')).toHaveCount(0)
    await expect(page.locator('[data-testid="final-reports-list"]')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-testid^="final-report-card-"]')).toHaveCount(3)
    await expect(page.locator('[data-testid="final-report-card-e2e-report-01"]')).toBeVisible()
    await expect(page.locator('[data-testid="final-report-card-e2e-report-03"]')).toContainText('报告未生成')

    tracker.assertClean()
  })
})
