/**
 * 性能 v2 A2 浏览器级回归（确定性 route fixture，不依赖 worker 实际耗时）：
 * 1) 候选人列表：运行中显示阶段与取消按钮 → 取消后进入已取消并出现重试按钮 → 重试携带同 app/job/resume 重新提交；
 * 2) 匹配报告页：取消态详情（无报告）展示「任务已取消」面板，不显示「匹配报告尚未生成」错误。
 */
import { expect, test, type Page } from '@playwright/test'
import { trackPage } from './helpers'

const APP_ID = 'app-a2-e2e'
const JOB_ID = 'job-a2-e2e'
const DOC_ID = 'doc-a2-e2e'
const FIRST_JOB = 'sj:app-a2-e2e:v1:screen:first001'

function envelope(data: unknown) {
  return JSON.stringify({ ok: true, data, error: null, evidence_refs: [], meta: {} })
}

function errorEnvelope(code: string, message: string) {
  return JSON.stringify({
    ok: false,
    data: null,
    error: { code, message, retryable: true },
    evidence_refs: [],
    meta: {},
  })
}

function rowFor(status: string, stage: string, jobId: string) {
  return {
    application_id: APP_ID,
    run_version: 1,
    job_id: JOB_ID,
    resume_doc_id: DOC_ID,
    filename: 'candidate-a2.md',
    status,
    stage,
    progress: { percent: status === 'cancelled' ? 0 : 30 },
    review_stage: 'preliminary',
    screening_job_id: jobId,
    total: null,
    decision_suggestion: '',
    created_at: '2026-12-21T00:00:00+00:00',
    updated_at: '2026-12-21T00:00:01+00:00',
  }
}

async function installScreeningRoutes(page: Page, initialPhase: 'running' | 'cancelled' | 'queued' = 'running') {
  const state = { phase: initialPhase }
  const retryRequests: Array<{ body: Record<string, unknown>; headers: Record<string, string> }> = []
  let cancelCalls = 0

  await page.route(/\/api\/screenings(\/|\?|$)/, async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname
    const method = req.method()
    const jsonHeaders = { 'content-type': 'application/json' }

    if (path === '/api/screenings' && method === 'GET') {
      const row =
        state.phase === 'running'
          ? rowFor('running', 'resume_extract', FIRST_JOB)
          : state.phase === 'cancelled'
            ? rowFor('cancelled', 'cancelled', FIRST_JOB)
            : rowFor('queued', 'starting', 'sj:app-a2-e2e:v1:screen:retry001')
      await route.fulfill({
        status: 200,
        headers: jsonHeaders,
        body: envelope({ screenings: [row], total: 1 }),
      })
      return
    }
    if (path === '/api/screenings' && method === 'POST') {
      const body = (req.postDataJSON() || {}) as Record<string, unknown>
      retryRequests.push({ body, headers: req.headers() })
      state.phase = 'queued'
      await route.fulfill({
        status: 202,
        headers: jsonHeaders,
        body: envelope({
          job_id: 'sj:app-a2-e2e:v1:screen:retry001',
          application_id: APP_ID,
          run_version: 1,
          action: 'screen',
          status: 'queued',
          stage: 'starting',
          review_stage: 'preliminary',
          idempotent: false,
        }),
      })
      return
    }
    if (path === `/api/screenings/${APP_ID}/cancel` && method === 'POST') {
      cancelCalls += 1
      state.phase = 'cancelled'
      await route.fulfill({
        status: 200,
        headers: jsonHeaders,
        body: envelope({
          job_id: FIRST_JOB,
          application_id: APP_ID,
          run_version: 1,
          action: 'screen',
          status: 'cancelled',
          stage: 'cancelled',
          review_stage: 'preliminary',
          idempotent: false,
        }),
      })
      return
    }
    if (path === `/api/screenings/${APP_ID}` && method === 'GET') {
      const status = state.phase === 'cancelled' ? 'cancelled' : state.phase
      await route.fulfill({
        status: 200,
        headers: jsonHeaders,
        body: envelope({
          application_id: APP_ID,
          run_version: 1,
          status,
          job_status: status,
          job_id: FIRST_JOB,
          screening_job_id: FIRST_JOB,
          stage: status === 'cancelled' ? 'cancelled' : 'resume_extract',
          progress: { percent: 30 },
          review_stage: 'preliminary',
          interrupted: false,
          interrupt: null,
          match_report: null,
          question_set: null,
          validation_errors: [],
          cancel_requested: status === 'cancelled',
          run: { status: 'pending', run_version: 1, job_id: JOB_ID, resume_doc_id: DOC_ID },
        }),
      })
      return
    }
    if (path === `/api/screenings/${APP_ID}/report` && method === 'GET') {
      await route.fulfill({
        status: 404,
        headers: jsonHeaders,
        body: errorEnvelope('REPORT_NOT_FOUND', '匹配报告尚未生成'),
      })
      return
    }
    if (path === '/api/decisions' && method === 'GET') {
      await route.fulfill({
        status: 200,
        headers: jsonHeaders,
        body: envelope({ decisions: [], total: 0 }),
      })
      return
    }
    await route.fallback()
  })
  return { state, retryRequests, getCancelCalls: () => cancelCalls }
}

test('A2 候选人列表：取消运行中任务并重试', async ({ page }) => {
  const tracker = trackPage(page)
  const routes = await installScreeningRoutes(page)
  await page.goto('/candidates')
  await expect(page.locator('[data-testid="candidate-table"]')).toBeVisible({ timeout: 30_000 })

  // 运行中：阶段 + 取消按钮可见，不显示重试
  await expect(page.locator(`[data-testid="candidate-stage-${APP_ID}-1"]`)).toContainText('解析简历画像')
  const cancelBtn = page.locator(`[data-testid="candidate-cancel-${APP_ID}-1"]`)
  await expect(cancelBtn).toBeVisible()
  await expect(page.locator(`[data-testid="candidate-retry-${APP_ID}-1"]`)).toHaveCount(0)

  await cancelBtn.click()
  // 取消请求 200 → 刷新列表为 cancelled → 取消按钮消失、重试按钮出现
  await expect(page.locator(`[data-testid="candidate-retry-${APP_ID}-1"]`)).toBeVisible({ timeout: 10_000 })
  expect(routes.getCancelCalls()).toBe(1)
  await expect(page.locator(`[data-testid="candidate-cancel-${APP_ID}-1"]`)).toHaveCount(0)
  await expect(page.locator(`[data-testid="candidate-stage-${APP_ID}-1"]`)).toHaveCount(0)

  // 取消后进入详情页：展示专用取消面板，不落入「匹配报告尚未生成」错误态。
  await page.locator('button.candidate-link').first().click()
  await expect(page.locator('[data-testid="report-detail-page"]')).toBeVisible({ timeout: 30_000 })
  const detailPanel = page.locator('[data-testid="report-job-status"]')
  await expect(detailPanel).toBeVisible({ timeout: 30_000 })
  await expect(detailPanel).toContainText('本次后台任务已取消')
  await expect(page.locator('[data-testid="report-job-stage"]')).toContainText('阶段：已取消')
  await expect(page.getByText('匹配报告尚未生成')).toHaveCount(0)

  // 返回候选人列表后重试同一 app/job/resume：提交后恢复运行态。
  await page.goto('/candidates')
  await expect(page.locator('[data-testid="candidate-table"]')).toBeVisible({ timeout: 30_000 })
  await page.locator(`[data-testid="candidate-retry-${APP_ID}-1"]`).click()
  await expect(page.locator(`[data-testid="candidate-cancel-${APP_ID}-1"]`)).toBeVisible({ timeout: 10_000 })
  expect(routes.retryRequests.length).toBe(1)
  expect(routes.retryRequests[0].body).toMatchObject({
    application_id: APP_ID,
    job_id: JOB_ID,
    resume_doc_id: DOC_ID,
  })
  await expect(page.getByText('已重新提交后台筛选任务').first()).toBeVisible({ timeout: 10_000 })
  tracker.assertClean()
})

test('A2 匹配报告页：取消态展示任务已取消而非报告缺失', async ({ page }) => {
  const tracker = trackPage(page)
  await installScreeningRoutes(page, 'cancelled')
  await page.goto(`/reports/${APP_ID}?run_version=1`)
  await expect(page.locator('[data-testid="report-detail-page"]')).toBeVisible({ timeout: 30_000 })
  const panel = page.locator('[data-testid="report-job-status"]')
  await expect(panel).toBeVisible({ timeout: 30_000 })
  await expect(panel).toContainText('本次后台任务已取消')
  await expect(panel).toContainText('任务已取消')
  await expect(page.locator('[data-testid="report-job-stage"]')).toContainText('阶段：已取消')
  await expect(page.getByText('匹配报告尚未生成')).toHaveCount(0)
  tracker.assertClean()
})

test('A2 匹配报告页：运行中轮询静默刷新，不切全屏加载骨架', async ({ page }) => {
  const tracker = trackPage(page)
  await installScreeningRoutes(page, 'running')
  await page.goto(`/reports/${APP_ID}?run_version=1`)
  await expect(page.locator('[data-testid="report-detail-page"]')).toBeVisible({ timeout: 30_000 })
  const panel = page.locator('[data-testid="report-job-status"]')
  await expect(panel).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('[data-testid="report-job-stage"]')).toContainText('解析简历画像')

  // 等待至少 2 个轮询周期（每 1.5 秒一次）：期间整页加载骨架不得再次出现
  const loadingSeen = await page.evaluate(async () => {
    let seen = false
    const check = (): void => {
      if (document.body.innerText.includes('正在加载匹配报告与证据')) seen = true
    }
    const observer = new MutationObserver(check)
    observer.observe(document.body, { childList: true, subtree: true, characterData: true })
    await new Promise((resolve) => window.setTimeout(resolve, 3400))
    observer.disconnect()
    return seen
  })
  expect(loadingSeen).toBe(false)
  await expect(panel).toBeVisible()
  tracker.assertClean()
})
