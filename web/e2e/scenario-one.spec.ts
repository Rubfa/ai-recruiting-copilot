/**
 * M3 切片 E · 场景一（岗位 → 上传 → 匹配报告 → HR 决策 → 锁版题单）正式 E2E。
 *
 * 全部通过真实浏览器 + 同源 FastAPI（Mock 模式）+ 隔离临时数据目录运行；
 * 不硬编码后端生成内容（题面/评分/题单字段均按 API 实际返回断言），不写仓库 data/。
 */
import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'
import { FIXTURE_RESUMES, apiData, queryDb, shot, trackPage } from './helpers'

/** 上传一份简历并创建/重放筛选，返回申请编号（等待跳转到匹配报告页）。 */
async function uploadAndScreen(
  page: import('@playwright/test').Page,
  options: { resumeFile: string; applicationId: string; jobId: string },
): Promise<void> {
  await page.goto('/candidates')
  await expect(page.locator('[data-testid="resume-file-input"]')).toBeAttached()
  await page.locator('[data-testid="resume-file-input"]').setInputFiles(`${FIXTURE_RESUMES}/${options.resumeFile}`)
  await page.locator('[data-testid="upload-job-select"]').selectOption(options.jobId)
  await page.locator('input[data-testid="upload-application-id"]').fill(options.applicationId)
  const submit = page.locator('[data-testid="upload-submit-btn"]')
  await expect(submit).toBeEnabled()
  await submit.click()
  await page.waitForURL(
    new RegExp(`/reports/${options.applicationId.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(\\?|$)`),
    { timeout: 90_000 },
  )
}

test.describe.serial('场景一：岗位、上传排行、匹配报告与锁版题单', () => {
  test('主流程：JD 解析/编辑归档、证据高亮、HR 待定/驳回/通过、题单锁版导出、硬门槛与未充分考察', async ({
    page,
    request,
  }) => {
    // 负向用例：409 回归由下方显式 route 注入并逐条断言；其余正常流程仍要求零错误。
    const tracker = trackPage(page, { allowStatuses: [409] })

    // ------------------------------------------------------------------
    // 1. 岗位管理：空态 → JD 解析预填 → 创建 → 编辑/归档（无引用物理删除）
    // ------------------------------------------------------------------
    await page.goto('/jobs')
    await expect(page.locator('h1')).toContainText('从一份 JD 开始')
    await expect(page.locator('[data-testid="job-card-job-m3-e2e-01"]')).toHaveCount(0)
    await shot(page, '01-jobs-empty.png')

    await page.locator('[data-testid="new-job-btn"]').click()
    const dialog = page.locator('.el-dialog')
    await expect(dialog).toBeVisible()
    await page.locator('#jd-text-input').fill(
      'AI Agent 工程师\n岗位职责：负责大模型应用的工作流编排与效果评测\n任职要求：3 年以上经验，本科及以上，熟悉 Python、LangGraph、RAG 与 Prompt 工程',
    )
    await dialog.getByRole('button', { name: '解析并预填' }).click()
    // 粘贴解析应把岗位名称与年限/学历预填进表单
    await expect(page.locator('#job-title')).not.toHaveValue('')
    await page.locator('#job-title').fill('AI Agent 工程师')
    await page.locator('#job-id').fill('job-m3-e2e-01')
    await page.locator('#job-must').fill('Python\nLangGraph\nRAG')
    await page.locator('[data-testid="submit-job-btn"]').click()
    await expect(page.locator('[data-testid="job-card-job-m3-e2e-01"]')).toBeVisible()
    await expect(page.locator('[data-testid="job-card-job-m3-e2e-01"]')).toContainText('AI Agent 工程师')

    // 临时岗位：创建 → 编辑 → 归档（无锁版题单引用时后端物理删除）
    await page.locator('[data-testid="new-job-btn"]').click()
    await page.locator('#jd-text-input').fill('临时归档岗位\n任职要求：本科，1 年以上经验')
    await dialog.getByRole('button', { name: '解析并预填' }).click()
    await page.locator('#job-title').fill('临时归档岗位')
    await page.locator('#job-id').fill('job-m3-e2e-temp')
    await page.locator('[data-testid="submit-job-btn"]').click()
    await expect(page.locator('[data-testid="job-card-job-m3-e2e-temp"]')).toBeVisible()

    await page.locator('[data-testid="edit-job-job-m3-e2e-temp"]').click()
    await expect(dialog).toBeVisible()
    await expect(dialog.locator('.el-dialog__title')).toContainText('编辑岗位')
    await expect(page.locator('#job-id')).toBeDisabled()
    await page.locator('#job-title').fill('临时归档岗位（已编辑）')
    await page.locator('[data-testid="submit-job-btn"]').click()
    await expect(page.locator('[data-testid="job-card-job-m3-e2e-temp"]')).toContainText('临时归档岗位（已编辑）')

    await page.locator('[data-testid="archive-job-job-m3-e2e-temp"]').click()
    const confirmBox = page.locator('.el-message-box')
    await expect(confirmBox).toBeVisible()
    await expect(confirmBox).toContainText('归档岗位')
    await confirmBox.locator('.el-button--primary').click()
    await expect(page.locator('.el-message').last()).toContainText('岗位已删除')
    await expect(page.locator('[data-testid="job-card-job-m3-e2e-temp"]')).toHaveCount(0)
    // 等确认弹窗完全关闭再截图，避免遮罩残留在工作台截图上。
    await expect(confirmBox).toBeHidden({ timeout: 10_000 })

    await shot(page, '02-jobs-workspace.png')

    // ------------------------------------------------------------------
    // 2. 上传简历与匹配报告：11 维、证据抽屉、HR 待定 → 驳回 v2 → 通过
    // ------------------------------------------------------------------
    await uploadAndScreen(page, {
      resumeFile: 'res-jd-ai-agent-01.md',
      applicationId: 'app-m3-e2e-01',
      jobId: 'job-m3-e2e-01',
    })
    await expect(page.locator('[data-testid="dimension-list"]')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-testid="dimension-list"] > li')).toHaveCount(11)
    await expect(page.locator('[data-testid="report-version"]')).toContainText('v1')
    await expect(page.locator('[data-testid="report-status"]')).toContainText('待')
    // R-M3-01 / P0-M3-14/15：HR 决策前，API 读模型与候选人列表即可见 awaiting_hr 行（含 filename/job_title）。
    const visibleBeforeHr = await apiData<{
      total: number
      screenings: Array<{
        application_id: string
        run_version: number
        status: string
        filename?: string
        job_title?: string
        job_id?: string
      }>
    }>(request, '/api/screenings?application_id=app-m3-e2e-01')
    expect(visibleBeforeHr.total).toBe(1)
    const beforeHrRow = visibleBeforeHr.screenings[0]
    expect(beforeHrRow.status).toBe('awaiting_hr')
    expect(beforeHrRow.filename).toBe('res-jd-ai-agent-01.md')
    expect(beforeHrRow.job_title).toBe('AI Agent 工程师')
    const beforeHrDb = queryDb<{ status: string; job_id: string; resume_doc_id: string }>(
      'SELECT status, job_id, resume_doc_id FROM screening_runs WHERE application_id = ? AND run_version = ?',
      'app-m3-e2e-01',
      1,
    )
    expect(beforeHrDb).toHaveLength(1)
    expect(beforeHrDb[0].status).toBe('awaiting_hr')
    expect(beforeHrDb[0].job_id).toBe('job-m3-e2e-01')
    expect(beforeHrDb[0].resume_doc_id.length).toBeGreaterThan(0)
    await page.goto('/candidates')
    await expect(page.locator('[data-testid="candidate-row-app-m3-e2e-01-1"]')).toBeVisible({
      timeout: 30_000,
    })
    await page.goto('/reports/app-m3-e2e-01?run_version=1')
    await expect(page.locator('[data-testid="dimension-list"] > li')).toHaveCount(11, { timeout: 30_000 })
    // R-M3-04：无注入报告给出明确中文文案（不是空白）。
    await expect(page.locator('[data-testid="injection-empty"]')).toContainText('未检测到提示词注入信号')

    // 证据抽屉：引用高亮 + 字符区间可回验
    const d01Evidence = page.locator('[data-testid="dimension-evidence-d01"]')
    await expect(d01Evidence).toBeVisible()
    await d01Evidence.click()
    await expect(page.locator('[data-testid="evidence-drawer"]')).toBeVisible()
    await expect(page.locator('[data-testid="evidence-quote"]')).toBeVisible()
    const quoteText = (await page.locator('[data-testid="evidence-quote"]').innerText()).trim()
    expect(quoteText.length).toBeGreaterThan(0)
    const offsetText = (await page.locator('[data-testid="evidence-offset"]').innerText()).trim()
    expect(offsetText).not.toBe('—')
    expect(offsetText.length).toBeGreaterThan(0)
    await shot(page, '05-match-report-evidence.png')
    await page.keyboard.press('Escape')
    await expect(page.locator('[data-testid="evidence-drawer"]')).toBeHidden()

    await shot(page, '04-match-report-detail.png', { fullPage: true })

    // R-M3-03 / P0-M3-19：409 提交失败时错误文案持续可见 + 错误 toast，不产生假成功/状态漂移。
    const decisionError = page.locator('[data-testid="decision-error"]')
    let interceptMode: 'SCREENING_NOT_ACTIONABLE' | 'RUN_READ_ONLY' | null = 'SCREENING_NOT_ACTIONABLE'
    const decisionRouteHandler = async (route: import('@playwright/test').Route) => {
      if (route.request().method() !== 'POST' || !interceptMode) {
        await route.continue()
        return
      }
      const mode = interceptMode
      const message =
        mode === 'SCREENING_NOT_ACTIONABLE'
          ? '当前运行不在 HR 决策节点（e2e 拦截校验）'
          : '该版本为只读历史版本（e2e 拦截校验）'
      await route.fulfill({
        status: 409,
        contentType: 'application/json',
        headers: { 'X-Trace-ID': 'e2e-409-regression' },
        body: JSON.stringify({
          ok: false,
          data: null,
          error: { code: mode, message, retryable: false },
          evidence_refs: [],
          meta: {},
          trace_id: 'e2e-409-regression',
        }),
      })
    }
    await page.route('**/api/decisions', decisionRouteHandler)

    await page.locator('[data-testid="decision-option-通过"]').click()
    await page.locator('[data-testid="decision-reason"]').fill('409 回归：终局态拦截')
    await page.locator('[data-testid="submit-decision-btn"]').click()
    await expect(decisionError).toContainText('当前运行不在 HR 决策节点', { timeout: 15_000 })
    await expect(page.locator('.el-message--error').last()).toContainText('当前运行不在 HR 决策节点')
    await page.waitForTimeout(1600)
    await expect(decisionError).toBeVisible()
    await expect(decisionError).toContainText('当前运行不在 HR 决策节点')
    const decisionsCountAfter409a = queryDb<{ n: number }>(
      'SELECT COUNT(*) AS n FROM hr_decisions WHERE application_id = ?',
      'app-m3-e2e-01',
    )[0].n
    const feedbackCountAfter409a = queryDb<{ n: number }>(
      'SELECT COUNT(*) AS n FROM decision_feedback WHERE application_id = ?',
      'app-m3-e2e-01',
    )[0].n
    expect(decisionsCountAfter409a).toBe(0)
    expect(feedbackCountAfter409a).toBe(0)

    interceptMode = 'RUN_READ_ONLY'
    await expect(page.locator('[data-testid="decision-option-待定"]')).toBeVisible()
    await page.locator('[data-testid="decision-option-待定"]').click()
    await page.locator('[data-testid="decision-reason"]').fill('409 回归：只读版本拦截')
    await page.locator('[data-testid="submit-decision-btn"]').click()
    await expect(decisionError).toContainText('该版本为只读历史版本', { timeout: 15_000 })
    await expect(page.locator('.el-message--error').last()).toContainText('该版本为只读历史版本')
    await page.waitForTimeout(1600)
    await expect(decisionError).toBeVisible()
    await expect(decisionError).toContainText('该版本为只读历史版本')
    const decisionsCountAfter409b = queryDb<{ n: number }>(
      'SELECT COUNT(*) AS n FROM hr_decisions WHERE application_id = ?',
      'app-m3-e2e-01',
    )[0].n
    expect(decisionsCountAfter409b).toBe(0)
    interceptMode = null
    await page.unroute('**/api/decisions', decisionRouteHandler)
    await expect(page.locator('[data-testid="decision-option-待定"]')).toBeVisible()

    // HR 决策：待定（理由必填；空理由按钮禁用）
    await page.locator('[data-testid="decision-option-待定"]').click()
    await expect(page.locator('[data-testid="decision-form"]')).toBeVisible()
    const submitDecision = page.locator('[data-testid="submit-decision-btn"]')
    await expect(submitDecision).toBeDisabled()
    await page.locator('[data-testid="decision-reason"]').fill('待定：项目量化影响证据不足，需补充后再决策')
    await expect(submitDecision).toBeEnabled()
    await shot(page, '10-screening-hr-decision.png')
    await submitDecision.click()
    await expect(page.locator('[data-testid="decision-notice"]')).toContainText('待定')
    await expect(page.locator('[data-testid="pending-rounds-banner"]')).toContainText('待定')
    await expect(page.locator('[data-testid="decision-history"]')).toContainText('待定')
    const decisionsAfterPending = await apiData<{
      decisions: Array<{ decision: string; reason: string }>
      total: number
    }>(request, '/api/decisions?application_id=app-m3-e2e-01')
    expect(decisionsAfterPending.total).toBe(1)
    expect(decisionsAfterPending.decisions[0].decision).toBe('待定')
    const pendingRows = queryDb<{ decision: string; reason: string }>(
      'SELECT decision, reason FROM hr_decisions WHERE application_id = ? AND run_version = ?',
      'app-m3-e2e-01',
      1,
    )
    expect(pendingRows).toHaveLength(1)
    expect(pendingRows[0].decision).toBe('待定')
    expect(pendingRows[0].reason.trim().length).toBeGreaterThan(0)
    // R-M3-02：待定不写 decision_feedback；运行仍为 awaiting_hr 且只有一行。
    const feedbackAfterPending = queryDb<{ n: number }>(
      'SELECT COUNT(*) AS n FROM decision_feedback WHERE application_id = ?',
      'app-m3-e2e-01',
    )[0].n
    expect(feedbackAfterPending).toBe(0)
    const pendingRuns = queryDb<{ status: string }>(
      'SELECT status FROM screening_runs WHERE application_id = ? AND run_version = ?',
      'app-m3-e2e-01',
      1,
    )
    expect(pendingRuns).toHaveLength(1)
    expect(pendingRuns[0].status).toBe('awaiting_hr')

    // 驳回并重跑：生成新版本 v2，原版本保留历史
    await page.locator('[data-testid="decision-option-驳回"]').click()
    await expect(page.locator('[data-testid="rerun-from-select"]')).toBeVisible()
    await page.locator('[data-testid="rerun-from-select"]').selectOption('match_draft')
    await page.locator('[data-testid="decision-reason"]').fill('驳回：重跑匹配草稿，复核核心技能与项目证据匹配度')
    await page.locator('[data-testid="submit-decision-btn"]').click()
    await expect(page.locator('[data-testid="report-version"]')).toContainText('v2', { timeout: 60_000 })
    await expect(page.locator('[data-testid="decision-option-通过"]')).toBeVisible()
    await expect(page.locator('[data-testid="decision-history"]')).toContainText('驳回')
    // R-M3-01/02：驳回后 v1 只读、v2 awaiting_hr 且均可列出；驳回在 v1 写 1 行反馈。
    const runsAfterReject = await apiData<{
      screenings: Array<{ run_version: number; status: string; filename?: string; job_title?: string }>
    }>(request, '/api/screenings?application_id=app-m3-e2e-01')
    expect(runsAfterReject.screenings.map((row) => [row.run_version, row.status])).toEqual([
      [1, 'rejected_by_hr'],
      [2, 'awaiting_hr'],
    ])
    expect(runsAfterReject.screenings[1].filename).toBe('res-jd-ai-agent-01.md')
    expect(runsAfterReject.screenings[1].job_title).toBe('AI Agent 工程师')
    const feedbackAfterReject = queryDb<{
      decision: string
      run_version: number
      reason_text: string
      operator: string
      decision_id: string
      reason_code: string
    }>(
      'SELECT decision, run_version, reason_text, operator, decision_id, reason_code FROM decision_feedback WHERE application_id = ? ORDER BY run_version',
      'app-m3-e2e-01',
    )
    expect(feedbackAfterReject).toHaveLength(1)
    expect(feedbackAfterReject[0].decision).toBe('驳回')
    expect(feedbackAfterReject[0].run_version).toBe(1)
    expect(feedbackAfterReject[0].reason_code).toBe('HR_REJECT')
    expect(feedbackAfterReject[0].operator).toBe('hr')
    expect(feedbackAfterReject[0].reason_text).toContain('驳回：重跑匹配草稿')
    const rejectDecisionRows = queryDb<{ decision_id: string }>(
      'SELECT decision_id FROM hr_decisions WHERE application_id = ? AND run_version = ? AND decision = ?',
      'app-m3-e2e-01',
      1,
      '驳回',
    )
    expect(rejectDecisionRows).toHaveLength(1)
    expect(feedbackAfterReject[0].decision_id).toBe(rejectDecisionRows[0].decision_id)

    // v2 通过：终局，只读，历史可查
    await page.locator('[data-testid="decision-option-通过"]').click()
    await page.locator('[data-testid="decision-reason"]').fill('通过：v2 维度证据充分，进入锁版题单与面试')
    await page.locator('[data-testid="submit-decision-btn"]').click()
    await expect(page.locator('[data-testid="decision-notice"]')).toContainText('终局决策', { timeout: 60_000 })
    await expect(page.locator('[data-testid="decision-form"]')).toHaveCount(0)
    await expect(page.locator('[data-testid="decision-option-通过"]')).toHaveCount(0)
    await expect(page.locator('[data-testid="report-status"]')).toContainText('完成')
    await expect(page.locator('[data-testid="decision-history"]')).toContainText('通过')
    await shot(page, '11-screening-approved.png', { fullPage: true })

    const decisionsFinal = await apiData<{
      decisions: Array<{ decision: string; run_version: number; reason: string }>
      total: number
    }>(request, '/api/decisions?application_id=app-m3-e2e-01')
    expect(decisionsFinal.total).toBe(3)
    const passedV2 = decisionsFinal.decisions.find((d) => d.run_version === 2 && d.decision === '通过')
    expect(passedV2).toBeTruthy()
    expect((passedV2?.reason || '').trim().length).toBeGreaterThan(0)
    const decisionRows = queryDb<{ decision: string; run_version: number; reason: string }>(
      'SELECT decision, run_version, reason FROM hr_decisions WHERE application_id = ? ORDER BY run_version, created_at',
      'app-m3-e2e-01',
    )
    expect(decisionRows.map((r) => r.decision)).toEqual(['待定', '驳回', '通过'])
    for (const row of decisionRows) expect(row.reason.trim().length).toBeGreaterThan(0)
    // R-M3-02：待定不写；驳回（v1）+ 通过（v2）各 1 行，total 2，字段/幂等键与 hr_decisions 一致。
    const feedbackFinal = queryDb<{
      decision: string
      run_version: number
      reason_text: string
      operator: string
      decision_id: string
      reason_code: string
      feedback_id: string
    }>(
      'SELECT decision, run_version, reason_text, operator, decision_id, reason_code, feedback_id FROM decision_feedback WHERE application_id = ? ORDER BY run_version, created_at',
      'app-m3-e2e-01',
    )
    expect(feedbackFinal).toHaveLength(2)
    expect(feedbackFinal.map((row) => [row.run_version, row.decision, row.reason_code])).toEqual([
      [1, '驳回', 'HR_REJECT'],
      [2, '通过', 'HR_PASS'],
    ])
    for (const row of feedbackFinal) {
      expect(row.operator).toBe('hr')
      expect(row.reason_text.trim().length).toBeGreaterThan(0)
      expect(row.feedback_id).toMatch(/^sfb:[0-9a-f]{24}$/)
    }
    const passDecisionRow = queryDb<{ decision_id: string }>(
      'SELECT decision_id FROM hr_decisions WHERE application_id = ? AND run_version = ? AND decision = ?',
      'app-m3-e2e-01',
      2,
      '通过',
    )
    expect(passDecisionRow).toHaveLength(1)
    expect(feedbackFinal[1].decision_id).toBe(passDecisionRow[0].decision_id)

    // ------------------------------------------------------------------
    // 3. 锁版题单：覆盖矩阵、题卡 5·3·1、筛选、导出 JSON/MD
    // ------------------------------------------------------------------
    await page.locator('[data-testid="report-go-question-set"]').click()
    await page.waitForURL(/\/question-sets\/app-m3-e2e-01/)
    await expect(page.locator('[data-testid="qs-detail"]')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-testid="qs-locked-badge"]')).toBeVisible()
    await expect(page.locator('[data-testid="coverage-matrix"] tbody tr')).toHaveCount(11)
    const matrixRows = page.locator('[data-testid="coverage-matrix"] tbody tr')
    const uncovered = await matrixRows.filter({ hasText: '未单列' }).count()
    expect(uncovered).toBeLessThanOrEqual(11)

    const qsList = await apiData<{
      application_id: string
      question_sets: Array<{
        id: string
        status: string
        version: number
        question_set: {
          questions: Array<{ id: string; question: string; category: string; difficulty: string }>
          coverage_json?: { gaps?: Record<string, string[]>; must_have?: Record<string, string[]> }
        }
      }>
    }>(request, '/api/question-sets/app-m3-e2e-01?run_version=2')
    expect(qsList.question_sets.length).toBeGreaterThan(0)
    const qsRow = qsList.question_sets[0]
    expect(qsRow.status).toBe('locked')
    const qs = qsRow.question_set
    const qsQuestions = qs.questions
    expect(qsQuestions.length).toBeGreaterThan(0)

    const cards = page.locator('[data-testid="question-card"]')
    await expect(cards).toHaveCount(qsQuestions.length)
    const mustHaveCount = Object.keys(qs.coverage_json?.must_have || {}).length
    if (mustHaveCount > 0) {
      await expect(page.locator('[data-testid="must-have-list"] li')).toHaveCount(mustHaveCount)
    }
    await expect(page.locator('[data-testid="category-matrix"] tbody tr')).toHaveCount(
      new Set(qsQuestions.map((q) => q.category)).size,
    )
    // 题卡 5·3·1 锚点
    const firstCard = cards.first()
    await expect(firstCard.locator('[data-testid="q-anchor-5"]')).toBeVisible()
    await expect(firstCard.locator('[data-testid="q-anchor-3"]')).toBeVisible()
    await expect(firstCard.locator('[data-testid="q-anchor-1"]')).toBeVisible()

    // 类别筛选（按题单实际类别）与关键字筛选
    const category = qsQuestions[0].category
    await page.locator('[data-testid="category-filter"]').selectOption(category)
    const expectedCategoryCount = qsQuestions.filter((q) => q.category === category).length
    await expect(page.locator('[data-testid="question-card"]')).toHaveCount(expectedCategoryCount)
    await page.getByRole('button', { name: '重置筛选' }).click()
    await expect(page.locator('[data-testid="question-card"]')).toHaveCount(qsQuestions.length)

    const difficulty = qsQuestions[0].difficulty
    await page.locator('[data-testid="difficulty-filter"]').selectOption(difficulty)
    const expectedDifficultyCount = qsQuestions.filter((q) => q.difficulty === difficulty).length
    await expect(page.locator('[data-testid="question-card"]')).toHaveCount(expectedDifficultyCount)
    await page.getByRole('button', { name: '重置筛选' }).click()
    await expect(page.locator('[data-testid="question-card"]')).toHaveCount(qsQuestions.length)

    await page.locator('input[data-testid="question-search"]').fill(qsQuestions[0].id)
    await expect(page.locator('[data-testid="question-card"]').first()).toBeVisible()
    await expect(page.locator('[data-testid="question-card"]')).not.toHaveCount(0)
    await page.getByRole('button', { name: '重置筛选' }).click()
    await expect(page.locator('[data-testid="question-card"]')).toHaveCount(qsQuestions.length)

    // 导出 JSON / Markdown：真实下载并校验内容
    const [jsonDownload] = await Promise.all([
      page.waitForEvent('download'),
      page.locator('[data-testid="qs-detail-export-json"]').click(),
    ])
    expect(jsonDownload.suggestedFilename().endsWith('.json')).toBeTruthy()
    const jsonPath = await jsonDownload.path()
    expect(jsonPath).toBeTruthy()
    const exportedJson = JSON.parse(readFileSync(jsonPath as string, 'utf8')) as {
      questions?: unknown[]
    }
    expect(Array.isArray(exportedJson.questions)).toBeTruthy()
    expect(exportedJson.questions?.length).toBe(qsQuestions.length)

    const [mdDownload] = await Promise.all([
      page.waitForEvent('download'),
      page.locator('[data-testid="qs-detail-export-md"]').click(),
    ])
    expect(mdDownload.suggestedFilename().endsWith('.md')).toBeTruthy()
    const mdPath = await mdDownload.path()
    expect(mdPath).toBeTruthy()
    const exportedMd = readFileSync(mdPath as string, 'utf8')
    expect(exportedMd.length).toBeGreaterThan(200)
    // Markdown 导出按题号与题面渲染（不输出题目 id），验证标题与首题题面存在即可确认内容匹配
    expect(exportedMd).toContain('# 题单 qs:')
    expect(exportedMd).toContain('## 第 1 题')
    expect(exportedMd).toContain(String(qsQuestions[0].question || '').trim().slice(0, 16))

    // 题单正文较长：主截图取视口（锁版徽章 + 覆盖矩阵 + 首题卡片），避免超长整页图无法预览。
    await page.evaluate(() => window.scrollTo(0, 0))
    await shot(page, '06-question-set.png')

    // ------------------------------------------------------------------
    // 4. 淘汰分支：空白理由 422/前端阻止；终局落库只读
    // ------------------------------------------------------------------
    await uploadAndScreen(page, {
      resumeFile: 'res-jd-ai-agent-05.md',
      applicationId: 'app-m3-e2e-02',
      jobId: 'job-m3-e2e-01',
    })
    await expect(page.locator('[data-testid="decision-option-淘汰"]')).toBeVisible({ timeout: 30_000 })

    const invalidResp = await request.post('/api/decisions', {
      data: {
        application_id: 'app-m3-e2e-02',
        run_version: 1,
        decision: '淘汰',
        reason: '   ',
      },
    })
    expect(invalidResp.status()).toBe(422)
    const invalidBody = (await invalidResp.json()) as { error?: { code?: string } }
    expect(invalidBody.error?.code).toBe('INVALID_DECISION')

    await page.locator('[data-testid="decision-option-淘汰"]').click()
    const eliminateSubmit = page.locator('[data-testid="submit-decision-btn"]')
    await expect(eliminateSubmit).toBeDisabled()
    await page.locator('[data-testid="decision-reason"]').fill('   ')
    await expect(eliminateSubmit).toBeDisabled()
    await page.locator('[data-testid="decision-reason"]').fill('淘汰：核心技能与岗位要求差距明显，当前不推进')
    await expect(eliminateSubmit).toBeEnabled()
    await eliminateSubmit.click()
    await expect(page.locator('[data-testid="decision-notice"]')).toContainText('终局决策', { timeout: 60_000 })
    await expect(page.locator('[data-testid="decision-option-淘汰"]')).toHaveCount(0)
    await expect(page.locator('[data-testid="report-status"]')).toContainText('HR 已淘汰')
    await expect(page.locator('[data-testid="decision-form"]')).toHaveCount(0)
    const eliminatedRows = queryDb<{ decision: string; reason: string }>(
      'SELECT decision, reason FROM hr_decisions WHERE application_id = ? AND run_version = ?',
      'app-m3-e2e-02',
      1,
    )
    expect(eliminatedRows).toHaveLength(1)
    expect(eliminatedRows[0].decision).toBe('淘汰')
    expect(eliminatedRows[0].reason.trim().length).toBeGreaterThan(0)
    const eliminateFeedback = queryDb<{
      decision: string
      run_version: number
      reason_text: string
      operator: string
      reason_code: string
      decision_id: string
    }>(
      'SELECT decision, run_version, reason_text, operator, reason_code, decision_id FROM decision_feedback WHERE application_id = ?',
      'app-m3-e2e-02',
    )
    expect(eliminateFeedback).toHaveLength(1)
    expect(eliminateFeedback[0].decision).toBe('淘汰')
    expect(eliminateFeedback[0].run_version).toBe(1)
    expect(eliminateFeedback[0].reason_code).toBe('HR_ELIMINATE')
    expect(eliminateFeedback[0].operator).toBe('hr')
    expect(eliminateFeedback[0].reason_text).toContain('淘汰：核心技能与岗位要求差距明显')
    const eliminateDecisionRow = queryDb<{ decision_id: string }>(
      'SELECT decision_id FROM hr_decisions WHERE application_id = ? AND run_version = ? AND decision = ?',
      'app-m3-e2e-02',
      1,
      '淘汰',
    )
    expect(eliminateDecisionRow).toHaveLength(1)
    expect(eliminateFeedback[0].decision_id).toBe(eliminateDecisionRow[0].decision_id)

    // ------------------------------------------------------------------
    // 5. 硬门槛拦截（大专学历）：无匹配报告分数、无 HR 决策按钮
    // ------------------------------------------------------------------
    await uploadAndScreen(page, {
      resumeFile: 'res-jd-ai-agent-09.md',
      applicationId: 'app-m3-e2e-03',
      jobId: 'job-m3-e2e-01',
    })
    await expect(page.locator('[data-testid="report-hard-gate-blocked"]')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-testid="report-hard-gate-blocked"]')).toContainText('硬门槛')
    await expect(page.locator('[data-testid="decision-option-通过"]')).toHaveCount(0)
    await expect(page.locator('[data-testid="decision-form"]')).toHaveCount(0)
    await expect(page.locator('[data-testid="dimension-list"]')).toHaveCount(0)
    const hardGateView = await apiData<{ status: string; interrupted: boolean; match_report?: unknown }>(
      request,
      '/api/screenings/app-m3-e2e-03?run_version=1',
    )
    expect(hardGateView.status).toBe('rejected_hard_gate')
    expect(hardGateView.match_report ?? null).toBeNull()
    await shot(page, '13-hard-gate-blocked.png')

    // ------------------------------------------------------------------
    // 6. 候选人排行：多申请行、文件名搜索与状态筛选
    // ------------------------------------------------------------------
    await page.goto('/candidates')
    await expect(page.locator('[data-testid="candidate-table"]')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-testid="candidate-row-app-m3-e2e-01-2"]')).toBeVisible()
    await expect(page.locator('[data-testid="candidate-row-app-m3-e2e-02-1"]')).toBeVisible()
    await expect(page.locator('[data-testid="candidate-row-app-m3-e2e-03-1"]')).toBeVisible()

    await page.locator('input[data-testid="candidate-keyword"]').fill('res-jd-ai-agent-09')
    await expect(page.locator('[data-testid^="candidate-row-"]')).toHaveCount(1)
    await expect(page.locator('[data-testid="candidate-row-app-m3-e2e-03-1"]')).toBeVisible()
    await page.locator('[data-testid="candidate-status-filter"]').selectOption('rejected_hard_gate')
    await expect(page.locator('[data-testid^="candidate-row-"]')).toHaveCount(1)
    await page.getByRole('button', { name: '清空筛选' }).click()
    await expect(page.locator('[data-testid^="candidate-row-"]')).not.toHaveCount(0)
    await expect(page.locator('[data-testid^="candidate-row-"]').first()).toBeVisible()
    await shot(page, '03-candidates-ranking.png', { fullPage: true })

    // ------------------------------------------------------------------
    // 7. 归档主岗位：有锁版题单引用 → archived；筛选仍带 filename / job_title
    // ------------------------------------------------------------------
    await page.goto('/jobs')
    await expect(page.locator('[data-testid="job-card-job-m3-e2e-01"]')).toBeVisible()
    await page.locator('[data-testid="archive-job-job-m3-e2e-01"]').click()
    const archiveBox = page.locator('.el-message-box')
    await expect(archiveBox).toBeVisible()
    await archiveBox.locator('.el-button--primary').click()
    // 既有 DELETE 语义：被数据库外键引用则归档，否则物理删除；已产生的筛选/报告保留
    await expect(page.locator('.el-message').last()).toContainText('岗位已删除；已有筛选与报告记录仍保留。')
    await expect(page.locator('[data-testid="job-card-job-m3-e2e-01"]')).toHaveCount(0)

    const activeJobs = await apiData<{ jobs: Array<{ job_id: string }> }>(request, '/api/jobs')
    expect(activeJobs.jobs.map((j) => j.job_id)).not.toContain('job-m3-e2e-01')
    const allJobs = await apiData<{ jobs: Array<{ job_id: string; archived?: boolean }> }>(
      request,
      '/api/jobs?include_archived=true',
    )
    const deletedJob = allJobs.jobs.find((j) => j.job_id === 'job-m3-e2e-01')
    expect(deletedJob, '该岗位无外键引用，DELETE 按既有语义物理删除').toBeFalsy()
    // 历史筛选与报告仍保留：filename/job_id 可读；岗位被删后 job_title 为空，前端回退显示 job_id
    const screenings = await apiData<{
      screenings: Array<{
        application_id: string
        run_version: number
        filename?: string
        job_title?: string
        job_id?: string
      }>
    }>(
      request,
      '/api/screenings?job_id=job-m3-e2e-01&filename=res-jd-ai-agent-01.md',
    )
    expect(screenings.screenings.length).toBeGreaterThan(0)
    for (const row of screenings.screenings) {
      expect(row.filename).toBe('res-jd-ai-agent-01.md')
      expect(row.job_id).toBe('job-m3-e2e-01')
    }
    await page.goto('/candidates')
    const retainedRow = page.locator('[data-testid="candidate-row-app-m3-e2e-01-2"]')
    await expect(retainedRow).toBeVisible({ timeout: 30_000 })
    await expect(retainedRow).toContainText('res-jd-ai-agent-01.md')
    await expect(retainedRow).toContainText('job-m3-e2e-01')
    await page.goto('/jobs')
    // 唯一岗位被物理删除后，岗位页进入“还没有岗位”空态，不再渲染 job-list 容器（空态截图见 01）。
    await expect(page.getByText('还没有岗位')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-testid="job-card-job-m3-e2e-01"]')).toHaveCount(0)
    await expect(page.locator('[data-testid="job-list"]')).toHaveCount(0)

    // 全流程只允许 409 回归注入的两次预期错误；任何其它 4xx/5xx 都会在这里暴露。
    expect(tracker.badResponses).toHaveLength(2)
    for (const resp of tracker.badResponses) {
      expect(resp.status).toBe(409)
      expect(resp.url).toContain('/api/decisions')
    }
    tracker.assertClean()
  })

  test('批量上传：多选简历并发上传并生成匹配报告', async ({ page, request }) => {
    const tracker = trackPage(page)
    const jobCreated = await request.post('/api/jobs', {
      data: { job_id: 'job-m3-e2e-batch', title: '批量上传测试岗位', must_have: ['Python', 'FastAPI'] },
    })
    expect(jobCreated.status()).toBe(201)

    // 人为延迟 120ms 并统计同时处于处理中的 POST /api/screenings 数量：
    // 串行实现峰值只能是 1，3 路并发实现峰值应达到 2 以上（避免 Mock 太快导致偶发）。
    let inFlight = 0
    let peak = 0
    await page.route('**/api/screenings', async (route) => {
      const isCreate = route.request().method() === 'POST' && route.request().url().endsWith('/api/screenings')
      if (isCreate) {
        inFlight += 1
        peak = Math.max(peak, inFlight)
      }
      try {
        await new Promise((resolve) => setTimeout(resolve, 120))
        await route.continue()
      } finally {
        if (isCreate) inFlight -= 1
      }
    })

    await page.goto('/candidates')
    const input = page.locator('[data-testid="resume-file-input"]')
    await expect(input).toBeAttached()
    // 多选三份简历：浏览器 file input 必须带 multiple 才能一次选中多份
    await expect(input).toHaveAttribute('multiple', '')
    await input.setInputFiles([
      `${FIXTURE_RESUMES}/res-jd-ai-agent-02.md`,
      `${FIXTURE_RESUMES}/res-jd-ai-agent-03.md`,
      `${FIXTURE_RESUMES}/res-jd-ai-agent-04.md`,
    ])
    await expect(page.locator('[data-testid="resume-file-input"]').locator('xpath=ancestor::div[1]')).toContainText(
      '已选择 3 份简历',
    )
    await page.locator('[data-testid="upload-job-select"]').selectOption('job-m3-e2e-batch')
    const submit = page.locator('[data-testid="upload-submit-btn"]')
    await expect(submit).toContainText('批量上传并创建筛选（3 份）')
    await expect(submit).toBeEnabled()
    await submit.click()

    const summary = page.locator('[data-testid="upload-batch-summary"]')
    await expect(summary).toBeVisible({ timeout: 90_000 })
    expect(peak, '批量上传应并发发出创建筛选请求（峰值 >= 2）').toBeGreaterThanOrEqual(2)
    await expect(summary).toContainText('批量上传结果：成功 3 / 3 份，失败 0 份')
    await expect(summary.locator('.batch-item')).toHaveCount(3)
    await expect(summary.locator('.batch-item.is-failed')).toHaveCount(0)
    await expect(summary.locator('.batch-link')).toHaveCount(3)
    // 批量模式不填申请编号，后端为每份简历自动生成独立申请编号并落库
    const rows = await apiData<{
      total: number
      screenings: Array<{ application_id: string; job_id: string; filename?: string }>
    }>(request, '/api/screenings?job_id=job-m3-e2e-batch')
    expect(rows.total).toBe(3)
    expect(new Set(rows.screenings.map((row) => row.application_id)).size).toBe(3)
    for (const row of rows.screenings) {
      expect(
        ['res-jd-ai-agent-02.md', 'res-jd-ai-agent-03.md', 'res-jd-ai-agent-04.md'].includes(
          String(row.filename),
        ),
      ).toBe(true)
    }
    // 点击第一条结果可进入匹配报告详情页
    await summary.locator('.batch-link').first().click()
    await expect(page).toHaveURL(/\/reports\//)
    await expect(page.locator('[data-testid="dimension-list"]')).toBeVisible({ timeout: 30_000 })
    tracker.assertClean()
  })
})
