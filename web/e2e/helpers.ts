/**
 * E2E 公共工具：隔离目录读取、截图落盘、浏览器错误追踪与 SQLite 只读复核。
 */
import { mkdirSync } from 'node:fs'
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { Page } from '@playwright/test'
import { expect } from '@playwright/test'
import { DatabaseSync } from 'node:sqlite'

const __dirname = dirname(fileURLToPath(import.meta.url))
export const REPO_ROOT = join(__dirname, '..', '..')
export const WEB_ROOT = join(REPO_ROOT, 'web')

/** 受跟踪的交付文档根目录：E2E 运行产物绝不能写进去（否则会把工作树写脏）。 */
const TRACKED_DOCS_ROOT = resolve(REPO_ROOT, 'docs')

/**
 * E2E 截图产物目录（未跟踪目录，不污染 docs/assets/m3/ 下的交付截图）：
 * - 默认：web/test-results/e2e-artifacts（位于 Playwright outputDir 下，已被 .gitignore 忽略）；
 * - 覆盖：环境变量 E2E_ARTIFACT_DIR，相对路径按仓库根解析；
 * - 红线：不得指向 docs/（模块加载时即 fail fast，避免误写受跟踪目录）。
 */
function resolveShotDir(): string {
  const override = process.env.E2E_ARTIFACT_DIR?.trim()
  return override ? resolve(REPO_ROOT, override) : join(WEB_ROOT, 'test-results', 'e2e-artifacts')
}

function isInsideDir(parent: string, child: string): boolean {
  const rel = relative(parent, child)
  return rel === '' || (rel !== '..' && !rel.startsWith(`..${sep}`) && !isAbsolute(rel))
}

export const SHOT_DIR = resolveShotDir()
if (isInsideDir(TRACKED_DOCS_ROOT, SHOT_DIR)) {
  throw new Error(`E2E 截图目录不得指向受跟踪的 docs/ 目录：${SHOT_DIR}（请改用未跟踪目录或 E2E_ARTIFACT_DIR）`)
}

export const FIXTURE_RESUMES = join(REPO_ROOT, 'tests', 'fixtures', 'golden', 'jd-ai-agent', 'resumes')

export function runRoot(): string {
  const root = process.env.M3_E2E_RUN_ROOT
  if (!root) throw new Error('M3_E2E_RUN_ROOT 未设置：请通过 playwright.config.ts 运行 E2E')
  return root
}

export function dbPath(): string {
  return join(runRoot(), 'recruit.sqlite')
}

/** 把截图写入未跟踪的 E2E 产物目录 SHOT_DIR（默认 web/test-results/e2e-artifacts），不写 docs/assets/m3/。 */
export async function shot(page: Page, name: string, options?: { fullPage?: boolean }): Promise<void> {
  mkdirSync(SHOT_DIR, { recursive: true })
  // 等待全局 Toast 自然消失，避免旧提示（如“已记录待定”）盖在后续状态截图上。
  await page
    .waitForFunction(() => document.querySelectorAll('.el-message').length === 0, null, { timeout: 6_000 })
    .catch(() => undefined)
  // animations: 'disabled' 会快进页面路由过渡与骨架动画，避免截到半透明淡入帧。
  await page.screenshot({
    path: join(SHOT_DIR, name),
    fullPage: Boolean(options?.fullPage),
    animations: 'disabled',
    caret: 'hide',
  })
}

/** 只读查询业务库，返回行对象数组；用于核对 decision_feedback / 终评报告落库等硬证据。 */
export function queryDb<T = Record<string, unknown>>(sql: string, ...params: Array<string | number | null>): T[] {
  const db = new DatabaseSync(dbPath(), { readOnly: true })
  try {
    const stmt = db.prepare(sql)
    return stmt.all(...params) as T[]
  } finally {
    db.close()
  }
}

export interface TrackerOptions {
  /** 预期内的 HTTP 错误状态（负向用例显式声明；正常流程不应传）。 */
  allowStatuses?: number[]
  /** 预期内的 4xx/5xx URL 子串（与 allowStatuses 配套）。 */
  allowUrlIncludes?: string[]
}

export interface PageTracker {
  consoleErrors: string[]
  pageErrors: string[]
  failedRequests: string[]
  badResponses: Array<{ status: number; url: string }>
  /** 断言除显式允许项外，无 console.error / pageerror / 请求失败 / 4xx 5xx。 */
  assertClean: () => void
}

function isExpectedResourceConsole(text: string, statuses: number[]): boolean {
  for (const status of statuses) {
    if (text.includes(`status of ${status}`) || text.includes(`HTTP ${status}`)) return true
  }
  return false
}

/** 为页面注册错误收集器（正常流程必须零错误；负向用例把预期状态放进 allowStatuses）。 */
export function trackPage(page: Page, options: TrackerOptions = {}): PageTracker {
  const allowStatuses = options.allowStatuses || []
  const allowUrlIncludes = options.allowUrlIncludes || []
  const consoleErrors: string[] = []
  const pageErrors: string[] = []
  const failedRequests: string[] = []
  const badResponses: Array<{ status: number; url: string }> = []

  const isAllowedUrl = (url: string) => allowUrlIncludes.some((part) => url.includes(part))

  page.on('console', (msg) => {
    if (msg.type() !== 'error') return
    const text = msg.text()
    if (isAllowedUrl(text) || isExpectedResourceConsole(text, allowStatuses)) return
    consoleErrors.push(text)
  })
  page.on('pageerror', (err) => {
    pageErrors.push(err.message)
  })
  page.on('requestfailed', (req) => {
    const failure = req.failure()?.errorText || ''
    // 页面跳转/主动中止造成的 aborted 不算产品错误；SSE 故障注入的断流由客户端自行重连。
    if (failure.includes('ERR_ABORTED')) return
    if (isAllowedUrl(req.url())) return
    failedRequests.push(`${req.method()} ${req.url()} ${failure}`)
  })
  page.on('response', (res) => {
    if (res.status() < 400) return
    if (isAllowedUrl(res.url())) return
    badResponses.push({ status: res.status(), url: res.url() })
  })

  return {
    consoleErrors,
    pageErrors,
    failedRequests,
    badResponses,
    assertClean() {
      expect(consoleErrors, `console.error: ${consoleErrors.join(' | ')}`).toEqual([])
      expect(pageErrors, `pageerror: ${pageErrors.join(' | ')}`).toEqual([])
      expect(failedRequests, `requestfailed: ${failedRequests.join(' | ')}`).toEqual([])
      const unexpected = badResponses.filter((r) => !allowStatuses.includes(r.status))
      expect(unexpected, `unexpected HTTP errors: ${JSON.stringify(unexpected)}`).toEqual([])
    },
  }
}

/** 从统一信封中提取 data，失败时抛出带状态与错误码的异常。 */
export async function apiData<T>(
  request: { get: (url: string) => Promise<{ status: () => number; json: () => Promise<unknown> }> },
  url: string,
): Promise<T> {
  const resp = await request.get(url)
  const status = resp.status()
  const body = (await resp.json()) as { data?: T; error?: { code?: string; message?: string } }
  if (status >= 400) {
    throw new Error(`GET ${url} -> ${status} ${body.error?.code || ''} ${body.error?.message || ''}`)
  }
  return body.data as T
}
