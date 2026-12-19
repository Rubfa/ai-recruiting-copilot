/**
 * M3 切片 E · 场景二（3 选角卡 → 锁版题单开场 → SSE 分块与断线重连 → ≥6 轮 →
 * 终评报告 → HR 待定/通过/淘汰 → 提前结束未充分考察 → 409/404 错误态）。
 *
 * 与 scenario-one 串行运行（workers=1）：依赖场景一生成并锁版的题单
 * `app-m3-e2e-01`（运行 v2）。所有数据均在隔离临时目录，不写仓库 data/。
 */
import { expect, test, type Page, type Route } from '@playwright/test'
import { apiData, queryDb, shot, trackPage } from './helpers'

const BASE_URL = `http://127.0.0.1:${process.env.M3_E2E_PORT || '8907'}`

/** 场景一留下的主申请（锁版题单在运行 v2）。 */
const PRIMARY_APP = 'app-m3-e2e-01'

/** 记录跨用例共享的面试场次 ID（serial 模式，测试按顺序执行）。 */
let idA = ''
let idB = ''

function answerFor(turn: number): string {
  const variants: Record<number, string> = {
    1: '我在上一家公司担任 Python 后端工程师 4 年，主导基于 LangGraph 的招聘 Agent 编排：把简历解析到匹配评分拆成状态机，通过 RAG 检索项目证据，把延迟从 2.4s 降到 0.8s，准确率从 78% 提升到 92%，线上服务 99.9% 可用；我负责 5 人小组并推动 Prompt 工程规范落地。',
    2: '项目里我负责架构拆解与核心链路实现：把 LangGraph 的节点拆成解析、检索、评分与校验四段，RAG 证据引用做了回验与去重，Python 侧用异步任务队列把批量处理延迟压到 1 秒以内，并用回归集持续验证效果。',
    3: '在团队协作上我与产品、算法和前端共同定接口：我负责 Python 服务与 LangGraph 编排落地，推进 RAG 召回评估与 Prompt 工程模板化；遇到分歧时用离线评测数据对齐，每周复盘一次性把问题收敛掉。',
    4: '关于稳定性与边界：我给关键节点加了超时、重试与降级，所有评分由规则与证据校验兜底，LLM 只负责生成可解释文本；线上 99.9% 可用，出现异常会在 5 分钟内回滚并记录复盘。',
    5: '我理解这个岗位需要把 AI Agent 做成可交付产品：除了 Python 与 LangGraph，我会先梳理业务场景的成功指标，再做小步实验验证，结合 RAG 质量评估与 Prompt 版本管理持续迭代，确保效果可量化、可回滚。',
    6: '我的优势是既有工程落地能力也懂评测：能把需求拆成可验证的里程碑，推动跨团队协作并保持高质量交付；同时持续跟进 Agent 生态，把新方法通过小范围实验验证后再引入生产。',
  }
  return variants[turn] || variants[1]
}

/** 从面试列表页创建一场面试，返回面试 ID。 */
async function startInterview(page: Page, turns: number): Promise<string> {
  await page.goto('/interviews')
  await expect(page.locator('[data-testid^="persona-card-"]')).toHaveCount(3, { timeout: 30_000 })
  await page.locator('[data-testid="persona-card-friendly_hr"]').click()

  const candidateSelect = page.locator('[data-testid="interview-candidate-select"]')
  await expect(candidateSelect.locator('option').first()).toBeAttached({ timeout: 30_000 })
  const value = await candidateSelect.locator('option').first().getAttribute('value')
  expect(value, '候选人选项应来自锁版题单的 application_id::run_version').toContain(`${PRIMARY_APP}::`)
  await candidateSelect.selectOption(value || '')

  await page.locator('[data-testid="interview-total-turns"]').fill(String(turns))
  await page.locator('[data-testid="interview-create"]').click()
  await page.waitForURL(/\/interviews\/iv-[0-9a-z]+$/i, { timeout: 30_000 })
  const match = page.url().match(/\/interviews\/(iv-[0-9a-z]+)/i)
  expect(match, '创建面试后 URL 应包含 iv- 前缀的面试 ID').not.toBeNull()
  return match![1]
}

/**
 * 等待房间首题可作答且实时面板就绪。
 * 注意：submit-answer 未填写回答时因 !answerText.trim() 一直 disabled，不能用它判断就绪；
 * 改为看「实时面板 + 当前题 + 事件流已同步 + 按钮文案回到提交回答」。
 */
async function waitRoomReady(page: Page): Promise<void> {
  await expect(page.locator('[data-testid="realtime-panel"]')).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('[data-testid="composer-question"]')).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('[data-testid="stream-status-detail"]')).toContainText('事件流已同步', {
    timeout: 30_000,
  })
  await expect(page.locator('[data-testid="submit-answer"]')).toContainText('提交回答', {
    timeout: 30_000,
  })
}

/** 读取 sessionStorage 中记录的已完成轮次事件 id（由 SSE turn_complete 写入）。 */
async function storedEventId(page: Page, interviewId: string): Promise<string> {
  return page.evaluate((key) => window.sessionStorage.getItem(key) || '', `m3.interview.sse.${interviewId}`)
}

async function waitStoredComplete(page: Page, interviewId: string, turn: number): Promise<void> {
  await expect
    .poll(async () => storedEventId(page, interviewId), { timeout: 30_000, intervals: [100, 200, 300] })
    .toBe(`${turn}.complete`)
}

/** 提交一轮回答并等待该轮流式渲染完成、SSE 关闭、可继续作答。 */
async function submitTurn(page: Page, interviewId: string, turn: number): Promise<void> {
  // 进入/恢复可作答状态：上一轮回复流式结束、按钮不再处于「等待面试官回复…」
  await expect(page.locator('[data-testid="submit-answer"]')).toContainText('提交回答', { timeout: 30_000 })
  await page.locator('[data-testid="answer-input"]').fill(answerFor(turn))
  await expect(page.locator('[data-testid="submit-answer"]')).toBeEnabled({ timeout: 15_000 })
  await page.locator('[data-testid="submit-answer"]').click()
  await expect(page.locator(`[data-testid="answer-${turn}"]`)).toBeVisible({ timeout: 15_000 })
  await waitStoredComplete(page, interviewId, turn)
  await expect(page.locator(`[data-testid="reply-${turn}"]`)).not.toHaveClass(/is-streaming/, { timeout: 30_000 })
  await expect(page.locator('[data-testid="stream-status-detail"]')).toContainText('事件流已同步', {
    timeout: 30_000,
  })
  const replyText = (await page.locator(`[data-testid="reply-${turn}"]`).innerText()).trim()
  expect(replyText.length, `第 ${turn} 轮面试官回复应渲染出文本`).toBeGreaterThan(20)
}

test.describe.serial('场景二：人设、SSE 面试间、终评报告与 HR 决策', () => {
  test('A：3 选角卡 → 6 轮 Mock 面试（SSE 断线重连）→ 终评报告 → HR 待定/通过', async ({
    page,
    request,
  }) => {
    const tracker = trackPage(page)

    // ------------------------------------------------------------------
    // 1. 人设选角：3 张卡必须完全来自 GET /api/personas（禁止硬编码）
    // ------------------------------------------------------------------
    await page.goto('/interviews')
    await expect(page.locator('[data-testid^="persona-card-"]')).toHaveCount(3, { timeout: 30_000 })
    const personasResp = await request.get('/api/personas')
    expect(personasResp.status()).toBe(200)
    const personasBody = (await personasResp.json()) as {
      data: { personas: Array<Record<string, unknown>>; count?: number }
    }
    const apiPersonas = personasBody.data.personas
    expect(apiPersonas.length).toBe(3)
    for (const persona of apiPersonas) {
      const pid = String(persona.persona_id)
      const card = page.locator(`[data-testid="persona-card-${pid}"]`)
      await expect(card).toBeVisible()
      await expect(card).toContainText(String(persona.label))
      // 读模型只允许暴露 prompt_hash（64 位 hex），不允许返回人设提示词全文
      expect(String(persona.prompt_hash || '')).toMatch(/^[0-9a-f]{64}$/)
      expect(persona).not.toHaveProperty('prompt')
      expect(persona).not.toHaveProperty('prompt_text')
      expect(persona).not.toHaveProperty('system_prompt')
    }
    await expect(page.locator('[data-testid="personas-error"]')).toHaveCount(0)

    // 选中亲切 HR、确认候选人为场景一锁版题单（运行 v2）
    await page.locator('[data-testid="persona-card-friendly_hr"]').click()
    const candidateSelect = page.locator('[data-testid="interview-candidate-select"]')
    await expect(candidateSelect.locator('option').first()).toBeAttached({ timeout: 30_000 })
    const candidateValue = await candidateSelect.locator('option').first().getAttribute('value')
    expect(candidateValue).toContain(`${PRIMARY_APP}::`)
    await candidateSelect.selectOption(candidateValue || '')
    await page.locator('[data-testid="interview-total-turns"]').fill('6')
    await shot(page, '07-interview-setup.png', { fullPage: true })

    await page.locator('[data-testid="interview-create"]').click()
    await page.waitForURL(/\/interviews\/iv-[0-9a-z]+$/i, { timeout: 30_000 })
    const match = page.url().match(/\/interviews\/(iv-[0-9a-z]+)/i)
    expect(match).not.toBeNull()
    idA = match![1]
    await waitRoomReady(page)
    await expect(page.locator('[data-testid="panel-turn-progress"]')).toContainText('0 / 6')

    // ------------------------------------------------------------------
    // 2. 第 1 轮：拦截 SSE 流，读取到 1.2 后截断，验证自动带 Last-Event-ID 重连
    // ------------------------------------------------------------------
    const intercepted: Array<{ url: string; lastEventId: string | null }> = []
    const ssePattern = '**/api/interviews/*/events*'
    const sseHandler = async (route: Route): Promise<void> => {
      const req = route.request()
      const lastEventId = req.headers()['last-event-id'] || null
      intercepted.push({ url: req.url(), lastEventId })
      if (!lastEventId) {
        // 首次连接：取完整 SSE 回放，截断在第 2 个分块（id: 1.2）后，模拟网络断流
        const response = await route.fetch()
        const full = await response.text()
        const frames = full.split('\n\n').filter(Boolean)
        const cutIndex = frames.findIndex((f) => /^id: 1\.2$/m.test(f))
        const kept = cutIndex >= 0 ? frames.slice(0, cutIndex + 1) : frames.slice(0, Math.max(1, frames.length - 1))
        await route.fulfill({
          status: 200,
          headers: { 'content-type': 'text/event-stream; charset=utf-8', 'cache-control': 'no-cache' },
          body: `${kept.join('\n\n')}\n\n`,
        })
        return
      }
      // 重连：留 700ms 窗口让浏览器处于流式渲染中，再放行到真实后端
      await new Promise((resolve) => setTimeout(resolve, 700))
      await route.continue()
    }
    await page.route(ssePattern, sseHandler)

    await page.locator('[data-testid="answer-input"]').fill(answerFor(1))
    await page.locator('[data-testid="submit-answer"]').click()
    const reply1 = page.locator('[data-testid="reply-1"]')
    await expect(page.locator('[data-testid="answer-1"]')).toBeVisible({ timeout: 15_000 })
    await expect(reply1).toHaveClass(/is-streaming/, { timeout: 15_000 })
    const streamingReply = (await reply1.innerText()).trim()
    expect(streamingReply.length, '断流前应已渲染部分分块').toBeGreaterThan(0)

    await waitStoredComplete(page, idA, 1)
    await expect(page.locator('[data-testid="stream-error-banner"]')).toHaveCount(0)
    await expect(page.locator('[data-testid="stream-status-detail"]')).toContainText('事件流已同步', {
      timeout: 30_000,
    })
    await expect(reply1).not.toHaveClass(/is-streaming/, { timeout: 30_000 })
    await expect(page.locator('[data-testid="submit-answer"]')).toContainText('提交回答', {
      timeout: 30_000,
    })

    await expect
      .poll(() => intercepted.length, { timeout: 15_000, intervals: [100, 200, 300] })
      .toBeGreaterThanOrEqual(2)
    const retryCall = intercepted.slice(1).find((call) => call.lastEventId === '1.2')
    expect(retryCall, '重连请求必须携带断流前最后事件 id（Last-Event-ID: 1.2）').toBeTruthy()
    const retryUrl = new URL(retryCall!.url)
    expect(retryUrl.searchParams.has('after_turn_no')).toBe(false)
    expect(retryUrl.searchParams.has('after_seq')).toBe(false)

    const finalReply1 = (await reply1.innerText()).trim()
    expect(finalReply1.length, '续传后回复应比断流前更完整').toBeGreaterThan(streamingReply.length)
    expect(await storedEventId(page, idA)).toBe('1.complete')

    // 最终文本应与后端落库的面试官消息一致（不重复、不拼接错乱）
    const messagesAfter1 = await apiData<{
      messages: Array<{ role: string; turn_no: number; content: string }>
    }>(request, `/api/interviews/${idA}/messages`)
    const interviewerTurn1 = messagesAfter1.messages.find(
      (m) => m.role === 'interviewer' && Number(m.turn_no) === 1,
    )
    expect(interviewerTurn1, '后端应已落库第 1 轮面试官消息').toBeTruthy()
    expect(finalReply1).toBe(String(interviewerTurn1!.content || '').trim())

    await page.unroute(ssePattern, sseHandler)
    await shot(page, '08-interview-room.png', { fullPage: true })

    // ------------------------------------------------------------------
    // 3. 继续第 2–6 轮，共 ≥6 轮 → 自动进入 awaiting_hr
    // ------------------------------------------------------------------
    for (let turn = 2; turn <= 6; turn += 1) {
      await submitTurn(page, idA, turn)
      if (turn < 6) {
        await expect(page.locator('[data-testid="submit-answer"]')).toContainText('提交回答', {
          timeout: 30_000,
        })
      }
    }

    await expect(page.locator('[data-testid="room-awaiting-hr"]')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-testid="goto-report"]')).toBeVisible()

    // 3 个选角卡接口字段检查（角色影响表达风格，不影响评分/计划）
    expect(apiPersonas.map((p) => String(p.persona_id)).sort()).toEqual(
      ['friendly_hr', 'strict_tech_director', 'structured_hiring_manager'].sort(),
    )

    // ------------------------------------------------------------------
    // 4. 进入终评报告：结构化字段、引用、11 维、HR 表单
    // ------------------------------------------------------------------
    await page.locator('[data-testid="goto-report"]').click()
    await page.waitForURL(new RegExp(`/interviews/${idA}/report`), { timeout: 30_000 })
    await expect(page.locator('[data-testid="report-hero"]')).toBeVisible({ timeout: 30_000 })

    const reportA = await apiData<{
      interview_id: string
      report: {
        question_scores: Array<Record<string, unknown>>
        dimension_scores: Record<string, number | null>
        strengths: string[]
        risks: string[]
        next_round_suggestions: string[]
        evidence_refs: string[]
        unexamined_items: string[]
        recommendation: string
        average_score: number
        turn_count: number
      }
      recommendation: string
      average_score: number
      hr_decision: string | null
    }>(request, `/api/interviews/${idA}/report`)
    expect(reportA.report.turn_count).toBe(6)
    expect(reportA.report.question_scores.length).toBeGreaterThan(0)
    expect(Object.keys(reportA.report.dimension_scores).length).toBe(11)
    expect(Array.isArray(reportA.report.strengths)).toBe(true)
    expect(Array.isArray(reportA.report.risks)).toBe(true)
    expect(Array.isArray(reportA.report.next_round_suggestions)).toBe(true)
    expect(Array.isArray(reportA.report.evidence_refs)).toBe(true)
    expect(reportA.report.recommendation).toBe(reportA.recommendation)
    expect(typeof reportA.report.average_score).toBe('number')
    expect(reportA.hr_decision).toBeNull()

    await expect(page.locator('.question-group')).toHaveCount(6, { timeout: 15_000 })
    await expect(page.locator('[data-testid="report-dimension-scores"] [data-testid^="dimension-row-"]')).toHaveCount(11)
    await expect(page.locator('[data-testid="report-communication"]')).toBeVisible()
    await expect(page.locator('[data-testid="report-strengths"]')).toBeVisible()
    await expect(page.locator('[data-testid="report-risks"]')).toBeVisible()
    await expect(page.locator('[data-testid="report-next-round"]')).toBeVisible()
    await expect(page.locator('[data-testid="report-evidence-index"]')).toBeVisible()
    await expect(page.locator('[data-testid="report-persona-snapshot"]')).toBeVisible()
    await expect(page.locator('[data-testid="report-persona-locked"]')).toBeVisible()
    await expect(page.locator('[data-testid="report-prompt-meta"]')).toBeVisible()
    await expect(page.locator('[data-testid="score-evidence-1-q1-d01"]')).toBeVisible()
    await expect(page.locator('[data-testid="report-hr-summary"]')).toContainText('待 HR')
    await shot(page, '09-final-report.png')

    // ------------------------------------------------------------------
    // 5. HR 待定：三态理由必填；待定不写终局反馈，可再次决策
    // ------------------------------------------------------------------
    const hrForm = page.locator('[data-testid="hr-decision-form"]')
    await expect(hrForm).toBeVisible()
    await page.locator('[data-testid="hr-decision-submit"]').click()
    await expect(page.locator('[data-testid="hr-decision-error"]')).toContainText('请选择 HR 决策')

    await page.locator('[data-testid="hr-decision-option-待定"]').click()
    await page.locator('[data-testid="hr-reason-input"]').fill('   ')
    await page.locator('[data-testid="hr-decision-submit"]').click()
    await expect(page.locator('[data-testid="hr-decision-error"]')).toContainText('请填写 HR 决策理由')
    await expect(hrForm).toBeVisible()

    const pendingReason = '待定：需补充关键维度证据后再行审议。'
    await page.locator('[data-testid="hr-reason-input"]').fill(pendingReason)
    await page.locator('[data-testid="hr-decision-submit"]').click()
    await expect(page.locator('[data-testid="report-hr-result"]')).toContainText('待定', { timeout: 30_000 })
    await expect(page.locator('[data-testid="report-hr-result"]')).toContainText('不写终局反馈')
    await expect(page.locator('[data-testid="hr-pending-rounds"]')).toContainText('已待定 1 次')
    await expect(page.locator('[data-testid="report-hr-readonly"]')).toHaveCount(0)
    await expect(page.locator('[data-testid="hr-decision-form"]')).toBeVisible()
    const pendingFeedback = queryDb<{ decision: string }>(
      'SELECT decision FROM decision_feedback WHERE decision_id = ?',
      `interview:${idA}`,
    )
    expect(pendingFeedback, '待定不得写入 decision_feedback').toEqual([])
    const afterPendingReport = await apiData<{ hr_decision: string | null }>(
      request,
      `/api/interviews/${idA}/report`,
    )
    expect(afterPendingReport.hr_decision).toBeNull()

    // ------------------------------------------------------------------
    // 6. HR 通过：通过也必须填理由；终局写入 decision_feedback 后只读
    // ------------------------------------------------------------------
    await expect(page.locator('[data-testid="hr-decision-option-通过"]')).toBeEnabled({ timeout: 15_000 })
    await page.locator('[data-testid="hr-decision-option-通过"]').click()
    await page.locator('[data-testid="hr-decision-submit"]').click()
    await expect(page.locator('[data-testid="hr-decision-error"]')).toContainText('理由')
    await expect(page.locator('[data-testid="hr-decision-error"]')).toContainText('通过 / 待定 / 淘汰均需说明依据')

    const passReason = '综合达标：核心维度证据充分，建议进入终局。'
    await page.locator('[data-testid="hr-reason-input"]').fill(passReason)
    await page.locator('[data-testid="hr-decision-submit"]').click()
    await expect(page.locator('[data-testid="report-hr-readonly"]')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-testid="hr-decision-form"]')).toHaveCount(0)
    await expect(page.locator('[data-testid="report-hr-decision-value"]')).toHaveText('通过')
    await expect(page.locator('[data-testid="report-hr-reason-value"]')).toContainText(passReason)
    await expect(page.locator('[data-testid="report-hr-result"]')).toContainText('decision_feedback')
    await expect(page.locator('[data-testid="report-hr-result"]')).toContainText('只读')

    const feedbackA = queryDb<{ decision: string; reason_text: string; reason_code: string; operator: string }>(
      'SELECT decision, reason_text, reason_code, operator FROM decision_feedback WHERE decision_id = ?',
      `interview:${idA}`,
    )
    expect(feedbackA.length).toBe(1)
    expect(feedbackA[0].decision).toBe('通过')
    expect(feedbackA[0].reason_text).toBe(passReason)
    expect(feedbackA[0].reason_code).toBe('HR_FINAL')
    expect(feedbackA[0].operator).toBe('hr')

    const interviewAfterPass = await apiData<{ status: string; hr_decision: { decision: string } | null }>(
      request,
      `/api/interviews/${idA}`,
    )
    expect(interviewAfterPass.status).toBe('completed')
    expect(interviewAfterPass.hr_decision?.decision).toBe('通过')
    const reportRowA = queryDb<{ hr_decision: string; hr_reason: string; status: string }>(
      'SELECT r.hr_decision, r.hr_reason, i.status FROM interview_reports r JOIN interviews i ON i.interview_id = r.interview_id WHERE r.interview_id = ?',
      idA,
    )
    expect(reportRowA.length).toBe(1)
    expect(reportRowA[0].hr_decision).toBe('通过')
    expect(reportRowA[0].hr_reason).toBe(passReason)
    expect(reportRowA[0].status).toBe('completed')

    await shot(page, '12-hr-decision-feedback.png')
    tracker.assertClean()
  })

  test('B：提前结束面试 → 未充分考察不补造分 → HR 淘汰理由必填并写入 decision_feedback', async ({
    page,
    request,
  }) => {
    const tracker = trackPage(page)
    idB = await startInterview(page, 12)
    await waitRoomReady(page)
    await submitTurn(page, idB, 1)
    await expect(page.locator('[data-testid="end-interview"]')).toBeEnabled({ timeout: 30_000 })

    // 提前结束：确认提示必须说明未覆盖维度记未充分考察、不补造分
    await page.locator('[data-testid="end-interview"]').click()
    const box = page.locator('.el-message-box')
    await expect(box).toBeVisible()
    await expect(box).toContainText('未充分考察')
    await box.locator('.el-button--primary').click()

    await expect(page.locator('[data-testid="room-awaiting-hr"]')).toBeVisible({ timeout: 30_000 })
    await waitStoredComplete(page, idB, 2)
    await page.locator('[data-testid="goto-report"]').click()
    await page.waitForURL(new RegExp(`/interviews/${idB}/report`), { timeout: 30_000 })
    await expect(page.locator('[data-testid="report-hero"]')).toBeVisible({ timeout: 30_000 })

    // 未充分考察：后端不补造分，UI 如实展示 null → “未充分考察”
    const reportB = await apiData<{
      report: {
        dimension_scores: Record<string, number | null>
        question_scores: Array<{ score: number | null; quote: string; evidence_ref: string }>
        unexamined_items: string[]
        turn_count: number
      }
    }>(request, `/api/interviews/${idB}/report`)
    const nullDims = Object.entries(reportB.report.dimension_scores).filter(([, v]) => v === null)
    expect(nullDims.length, '提前结束必然存在未充分考察维度').toBeGreaterThan(0)
    expect(reportB.report.unexamined_items.length).toBeGreaterThan(0)
    expect(reportB.report.turn_count, '只回答 1 轮后提前结束，轮次应明显少于 12').toBeLessThan(12)
    await expect(page.locator('[data-testid="report-unexamined"]')).toBeVisible()
    for (const [dimId] of nullDims.slice(0, 3)) {
      await expect(page.locator(`[data-testid="dimension-score-${dimId}"]`)).toContainText('未充分考察')
    }
    await expect(page.locator('[data-testid="report-hr-summary"]')).toContainText('待 HR')
    await shot(page, '15-early-end-unexamined.png', { fullPage: true })

    // HR 三态：淘汰空理由/空白理由被前端阻止且提示可读
    await expect(page.locator('[data-testid="hr-decision-form"]')).toBeVisible()
    await page.locator('[data-testid="hr-decision-option-淘汰"]').click()
    await page.locator('[data-testid="hr-decision-submit"]').click()
    await expect(page.locator('[data-testid="hr-decision-error"]')).toContainText('淘汰必须填写非空理由')
    await page.locator('[data-testid="hr-reason-input"]').fill('   ')
    await page.locator('[data-testid="hr-decision-submit"]').click()
    await expect(page.locator('[data-testid="hr-decision-error"]')).toContainText('仅空白字符不算理由')
    await expect(page.locator('[data-testid="report-hr-readonly"]')).toHaveCount(0)

    const rejectReason = '核心系统设计证据不足，与岗位要求存在明显差距，本轮不推进。'
    await page.locator('[data-testid="hr-reason-input"]').fill(rejectReason)
    await page.locator('[data-testid="hr-decision-submit"]').click()
    await expect(page.locator('[data-testid="report-hr-readonly"]')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-testid="report-hr-decision-value"]')).toHaveText('淘汰')
    await expect(page.locator('[data-testid="report-hr-reason-value"]')).toContainText(rejectReason)
    await expect(page.locator('[data-testid="hr-decision-form"]')).toHaveCount(0)

    const feedbackB = queryDb<{ decision: string; reason_text: string; reason_code: string }>(
      'SELECT decision, reason_text, reason_code FROM decision_feedback WHERE decision_id = ?',
      `interview:${idB}`,
    )
    expect(feedbackB.length).toBe(1)
    expect(feedbackB[0].decision).toBe('淘汰')
    expect(feedbackB[0].reason_text).toBe(rejectReason)
    expect(feedbackB[0].reason_code).toBe('HR_FINAL')
    const interviewAfterReject = await apiData<{ status: string }>(request, `/api/interviews/${idB}`)
    expect(interviewAfterReject.status).toBe('completed')
    tracker.assertClean()
  })

  test('C：终评列表/只读、运行中报告 409 REPORT_NOT_READY、未知面试 404', async ({
    page,
    request,
    browser,
  }) => {
    expect(idA, '用例 A 应已创建面试 A').not.toBe('')
    expect(idB, '用例 B 应已创建面试 B').not.toBe('')
    const tracker = trackPage(page)

    // 直接调 API 创建一场进行中的面试 C（不结束），用于验证 409 与列表“报告未生成”
    const qsData = await apiData<{
      question_sets: Array<{ id: string; status: string }>
    }>(request, `/api/question-sets/${PRIMARY_APP}?run_version=2`)
    const qset = qsData.question_sets.find((q) => q.status === 'locked') || qsData.question_sets[0]
    expect(qset, '场景一应已生成锁版题单').toBeTruthy()
    const createResp = await request.post('/api/interviews', {
      data: {
        application_id: PRIMARY_APP,
        persona_id: 'structured_hiring_manager',
        question_set_id: qset.id,
        run_version: 2,
        total_turns_max: 6,
      },
    })
    expect(createResp.status()).toBe(201)
    const createBody = (await createResp.json()) as { data?: { interview_id?: string } }
    const idC = String(createBody.data?.interview_id || '')
    expect(idC).toMatch(/^iv-[0-9a-z]+$/i)

    // ------------------------------------------------------------------
    // 1. 运行中的终评报告：409 REPORT_NOT_READY 中文错误态（允许该 409）
    // ------------------------------------------------------------------
    const ctx409 = await browser.newContext({ viewport: { width: 1280, height: 800 }, baseURL: BASE_URL })
    const page409 = await ctx409.newPage()
    const tracker409 = trackPage(page409, { allowStatuses: [409] })
    await page409.goto(`/interviews/${idC}/report`)
    await expect(page409.locator('[data-testid="report-not-ready"]')).toBeVisible({ timeout: 30_000 })
    await expect(page409.locator('[data-testid="report-not-ready"]')).toContainText('REPORT_NOT_READY')
    await expect(page409.locator('[data-testid="report-not-ready"]')).toContainText('409')
    await expect(page409.locator('[data-testid="report-not-ready-room"]')).toBeVisible()
    await expect(page409.locator('[data-testid="report-hero"]')).toHaveCount(0)
    await shot(page409, '16-report-not-ready-409.png')
    tracker409.assertClean()
    await ctx409.close()

    // ------------------------------------------------------------------
    // 2. 未知面试：404 INTERVIEW_NOT_FOUND（允许该 404）
    // ------------------------------------------------------------------
    const ctx404 = await browser.newContext({ viewport: { width: 1280, height: 800 }, baseURL: BASE_URL })
    const page404 = await ctx404.newPage()
    const tracker404 = trackPage(page404, { allowStatuses: [404] })
    await page404.goto('/interviews/iv-does-not-exist/report')
    await expect(page404.locator('[data-testid="report-not-found"]')).toBeVisible({ timeout: 30_000 })
    await expect(page404.locator('[data-testid="report-not-found"]')).toContainText('不存在')
    await expect(page404.locator('[data-testid="report-not-found-back"]')).toBeVisible()
    await expect(page404.locator('[data-testid="report-hero"]')).toHaveCount(0)
    await shot(page404, '17-report-not-found-404.png')
    tracker404.assertClean()
    await ctx404.close()

    // ------------------------------------------------------------------
    // 3. 终评报告列表：统计、搜索筛选、只读报告
    // ------------------------------------------------------------------
    await page.goto('/final-reports')
    await expect(page.locator('[data-testid="final-reports-list"]')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator(`[data-testid="final-report-card-${idA}"]`)).toBeVisible()
    await expect(page.locator(`[data-testid="final-report-card-${idB}"]`)).toBeVisible()
    await expect(page.locator(`[data-testid="final-report-card-${idC}"]`)).toBeVisible()
    await expect(page.locator('[data-testid^="final-report-card-"]')).toHaveCount(3)
    // 统计卡「已生成报告」只统计 awaiting_hr/completed（C 场仍在进行中，没有报告）
    await expect(page.locator('[data-testid="final-reports-stat-total"]')).toHaveText('2')
    await expect(page.locator('[data-testid="final-reports-stat-awaiting"]')).toHaveText('0')
    await expect(page.locator('[data-testid="final-reports-stat-completed"]')).toHaveText('2')
    await expect(page.locator('[data-testid="final-report-awaiting-hr"]')).toHaveCount(0)

    const cardC = page.locator(`[data-testid="final-report-card-${idC}"]`)
    await expect(cardC).toContainText('报告未生成')
    await expect(cardC.locator(`[data-testid="final-report-open-${idC}"]`)).toHaveCount(0)
    await expect(cardC.locator(`[data-testid="final-report-room-${idC}"]`)).toBeVisible()
    const cardA = page.locator(`[data-testid="final-report-card-${idA}"]`)
    await expect(cardA).toContainText('通过')
    await expect(cardA).toContainText('综合达标：核心维度证据充分，建议进入终局。')
    await shot(page, '18-final-reports-list.png', { fullPage: true })

    // 搜索筛选：输入面试 ID → 只剩 1 张卡 → 重置恢复
    const search = page.locator('input[data-testid="final-reports-search"]')
    await search.fill(idA)
    await expect(page.locator('[data-testid^="final-report-card-"]')).toHaveCount(1)
    await expect(cardA).toBeVisible()
    await page.locator('[data-testid="final-reports-reset"]').click()
    await expect(page.locator('[data-testid^="final-report-card-"]')).toHaveCount(3)

    // 打开已终局报告：只读、无 HR 表单
    await page.locator(`[data-testid="final-report-open-${idA}"]`).click()
    await page.waitForURL(new RegExp(`/interviews/${idA}/report`), { timeout: 30_000 })
    await expect(page.locator('[data-testid="report-hero"]')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('[data-testid="report-hr-readonly"]')).toBeVisible()
    await expect(page.locator('[data-testid="hr-decision-form"]')).toHaveCount(0)
    await expect(page.locator('[data-testid="report-hr-decision-value"]')).toHaveText('通过')
    await expect(page.locator('[data-testid="report-hr-reason-value"]')).toContainText(
      '综合达标：核心维度证据充分，建议进入终局。',
    )
    await expect(page.locator('[data-testid="report-mode"]')).toContainText('Mock')
    await shot(page, '19-final-report-readonly.png')
    tracker.assertClean()
  })
})
