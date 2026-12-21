/**
 * HR 原简历查看功能 · 真实浏览器回归（A6/A7/A8/A10，Mock 模式 + 隔离临时数据目录）。
 *
 * 覆盖：报告页头部入口、证据抽屉「定位到此处」→ 全文 <mark> 高亮并滚动可见、
 * 原文按文本显示（不执行脚本）、原始文件下载链接与安全响应头、同文档不重复请求、
 * 原始文件缺失时优雅降级。
 */
import { existsSync, readFileSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test } from '@playwright/test'
import { FIXTURE_RESUMES, apiData, runRoot, trackPage } from './helpers'

const APP_ID = 'app-hr-resume-e2e-01'
const JOB_ID = 'job-hr-resume-e2e-01'
const RESUME_NAME = 'res-hr-resume-e2e.md'

test.describe.serial('HR 原简历查看（匹配报告 → 完整简历 → 证据定位）', () => {
  test('从证据定位高亮、打开原始文件，原文缺失时优雅降级（A6/A7/A8/A10）', async ({ page, request }) => {
    const tracker = trackPage(page)

    // 1) 通过 API 创建岗位（本用例聚焦报告页原简历链路）
    const createJob = await request.post('/api/jobs', {
      data: {
        job_id: JOB_ID,
        title: 'AI Agent 工程师',
        must_have: ['Python', 'LangGraph', 'RAG'],
        min_degree: 'bachelor',
      },
    })
    expect(createJob.status()).toBe(201)

    // 2) 上传含 <script> 字面量的合成简历（在 golden 简历基础上追加，验证不执行脚本）
    const baseResume = readFileSync(join(FIXTURE_RESUMES, 'res-jd-ai-agent-01.md'), 'utf8')
    const resumeBuffer = Buffer.from(
      `${baseResume}\n\n补充：<script>window.__resumeXss = 1</script>\n`,
      'utf8',
    )
    const contentRequests: string[] = []
    page.on('request', (req) => {
      if (req.method() === 'GET' && /\/api\/resumes\/[^/]+\/content/.test(req.url())) {
        contentRequests.push(req.url())
      }
    })

    await page.goto('/candidates')
    await expect(page.locator('[data-testid="resume-file-input"]')).toBeAttached()
    await page
      .locator('[data-testid="resume-file-input"]')
      .setInputFiles({ name: RESUME_NAME, mimeType: 'text/markdown', buffer: resumeBuffer })
    await page.locator('[data-testid="upload-job-select"]').selectOption(JOB_ID)
    await page.locator('input[data-testid="upload-application-id"]').fill(APP_ID)
    const submit = page.locator('[data-testid="upload-submit-btn"]')
    await expect(submit).toBeEnabled()
    await submit.click()
    await page.waitForURL(new RegExp(`/reports/${APP_ID}(\\?|$)`), { timeout: 90_000 })
    await expect(page.locator('[data-testid="dimension-list"] > li')).toHaveCount(11, { timeout: 30_000 })

    // 3) 报告 → 原简历接口溯源与缓存头（A1/A2 的浏览器侧集成）
    const reportData = await apiData<{ report: { resume_doc_id: string } }>(
      request,
      `/api/screenings/${APP_ID}/report?run_version=1`,
    )
    const docId = reportData.report.resume_doc_id
    expect(docId.length).toBeGreaterThan(0)
    const contentResp = await request.get(`/api/resumes/${docId}/content`)
    expect(contentResp.status()).toBe(200)
    expect(contentResp.headers()['cache-control']).toBe('no-store')
    const contentJson = (await contentResp.json()) as {
      data: {
        document: { sha256: string; filename: string }
        text: string
        raw_available: boolean
      }
    }
    expect(contentJson.data.raw_available).toBe(true)
    expect(contentJson.data.text).toContain('<script>window.__resumeXss = 1</script>')

    // 4) 证据抽屉 → 定位到完整原简历（A6/A7）
    await page.locator('[data-testid="dimension-evidence-d01"]').click()
    await expect(page.locator('[data-testid="evidence-drawer"]')).toBeVisible()
    const quoteText = (await page.locator('[data-testid="evidence-quote"]').innerText()).trim()
    expect(quoteText.length).toBeGreaterThan(0)
    await expect(page.locator('[data-testid="evidence-open-resume"]')).toBeVisible()
    await page.locator('[data-testid="evidence-open-resume"]').click()

    await expect(page.locator('[data-testid="resume-drawer"]')).toBeVisible()
    await expect(page.locator('[data-testid="resume-text"]')).toBeVisible({ timeout: 15_000 })
    await expect(page.locator('[data-testid="resume-drawer"] .el-drawer__title')).toContainText(
      `原简历 · ${RESUME_NAME}`,
    )
    const highlight = page.locator('[data-testid="resume-text"] .resume-highlight')
    await expect(highlight).toHaveCount(1)
    const normalize = (value: string) => value.replace(/\s+/g, ' ').trim()
    expect(normalize(await highlight.innerText())).toBe(normalize(quoteText))
    // 高亮片段滚动到视口内可见
    await expect
      .poll(async () =>
        page.locator('[data-testid="resume-text"] .resume-highlight').evaluate((el) => {
          const rect = el.getBoundingClientRect()
          return rect.height > 0 && rect.top >= 0 && rect.bottom <= window.innerHeight
        }),
      )
      .toBe(true)
    // 原文按文本原样渲染，<script> 不执行
    expect(
      await page.evaluate(() => (window as unknown as { __resumeXss?: number }).__resumeXss),
    ).toBeUndefined()

    // 5) 原始文件链接与安全响应头
    const link = page.locator('[data-testid="resume-file-link"]')
    await expect(link).toBeVisible()
    await expect(link).toHaveAttribute('href', `/api/resumes/${docId}/file`)
    const fileResp = await request.get(`/api/resumes/${docId}/file`)
    expect(fileResp.status()).toBe(200)
    expect(fileResp.headers()['content-type']).toContain('text/markdown')
    expect(fileResp.headers()['content-disposition']).toMatch(/^attachment/)
    expect(fileResp.headers()['x-content-type-options']).toBe('nosniff')
    expect(fileResp.headers()['cache-control']).toBe('no-store')

    // 6) 关闭抽屉后从头部直接打开：同一文档不重复请求 /content，且不残留高亮（A8）
    await page.keyboard.press('Escape')
    await expect(page.locator('[data-testid="resume-drawer"]')).toBeHidden()
    await page.keyboard.press('Escape')
    await expect(page.locator('[data-testid="evidence-drawer"]')).toBeHidden()
    expect(contentRequests.length).toBe(1)
    await page.locator('[data-testid="open-resume-btn"]').click()
    await expect(page.locator('[data-testid="resume-drawer"]')).toBeVisible()
    await expect(page.locator('[data-testid="resume-text"]')).toBeVisible()
    await expect(page.locator('[data-testid="resume-text"] .resume-highlight')).toHaveCount(0)
    expect(contentRequests.length).toBe(1)
    await page.keyboard.press('Escape')
    await expect(page.locator('[data-testid="resume-drawer"]')).toBeHidden()

    // 7) 删除对象存储中的原始文件后刷新：不渲染链接，提示降级，全文仍展示（A10）
    const rawPath = join(runRoot(), 'objects', 'raw', docId, contentJson.data.document.sha256)
    expect(existsSync(rawPath)).toBe(true)
    rmSync(rawPath, { force: true })
    await page.reload()
    await expect(page.locator('[data-testid="dimension-list"] > li')).toHaveCount(11, { timeout: 30_000 })
    await page.locator('[data-testid="open-resume-btn"]').click()
    await expect(page.locator('[data-testid="resume-text"]')).toBeVisible({ timeout: 15_000 })
    await expect(page.locator('[data-testid="resume-file-link"]')).toHaveCount(0)
    await expect(page.locator('.resume-raw-missing')).toContainText('原始文件不可用，仅展示解析文本')
    expect((await page.locator('[data-testid="resume-text"]').innerText()).length).toBeGreaterThan(0)

    tracker.assertClean()
  })
})
