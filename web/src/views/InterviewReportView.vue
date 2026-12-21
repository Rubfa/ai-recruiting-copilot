<script setup lang="ts">
/**
 * 面试终评报告详情：逐题/逐维评分与原文引用、11 维拆解、沟通表达、优势风险、
 * 下一轮建议、证据清单、人设与 Prompt 快照，以及 HR 三态决策（通过 / 待定 / 淘汰）。
 *
 * 所有分数、引用、建议均原样来自后端终评报告；前端只做分组、格式化与定位高亮，
 * 不重新计算分数、不补造引用。状态口径（D-M2-06）：
 * - 面试不存在 → 404（INTERVIEW_NOT_FOUND）；
 * - 面试存在但终评报告尚未生成（进行中/中止）→ 409 REPORT_NOT_READY 中文错误态；
 * - awaiting_hr / completed → 200 读取报告；HR 终局后页面只读。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  ArrowLeft,
  ArrowRight,
  ChatLineRound,
  CircleCheck,
  Document,
  InfoFilled,
  Lock,
  Refresh,
  Tickets,
  Warning,
  WarningFilled,
} from '@element-plus/icons-vue'
import HrDecisionForm from '@/components/HrDecisionForm.vue'
import ScoreRing from '@/components/ScoreRing.vue'
import StatePanel from '@/components/StatePanel.vue'
import StatusPill from '@/components/StatusPill.vue'
import { ApiClientError, errorMessage } from '@/api/client'
import {
  getInterview,
  getInterviewReport,
  listInterviewMessages,
  submitHrDecision,
} from '@/api'
import type {
  FinalReport,
  InterviewMessage,
  InterviewReportData,
  InterviewView,
  QuestionScoreItem,
} from '@/api/types'
import { formatDateTime, shortHash } from '@/utils/format'
import { RUBRIC_DIMENSIONS, dimensionName, runStatusLabel } from '@/utils/rubric'

const route = useRoute()
const router = useRouter()

const interviewId = computed(() => String(route.params.interviewId || ''))

const loading = ref(true)
const refreshing = ref(false)
const notFound = ref(false)
const notReady = ref(false)
const loadError = ref('')
const notFoundMessage = ref('')
const notReadyMessage = ref('')

const interview = ref<InterviewView | null>(null)
const reportData = ref<InterviewReportData | null>(null)
const messages = ref<InterviewMessage[]>([])

const submittingHr = ref(false)
const hrError = ref('')
const hrNotice = ref<{ tone: 'success' | 'info'; text: string } | null>(null)
const hrFormRef = ref<InstanceType<typeof HrDecisionForm> | null>(null)

const highlightRef = ref('')
let highlightTimer: number | null = null

const report = computed<FinalReport | null>(() => reportData.value?.report || interview.value?.report || null)

const currentStatus = computed(() => String(interview.value?.status || ''))
const statusText = computed(() => runStatusLabel(currentStatus.value))

const finalDecision = computed(() => {
  const fromReport = reportData.value?.hr_decision
  if (fromReport) return String(fromReport)
  const stateDecision = interview.value?.hr_decision
  if (stateDecision?.final && stateDecision?.decision) return String(stateDecision.decision)
  const metaDecision = interview.value?.report_meta?.hr_decision
  return metaDecision ? String(metaDecision) : ''
})
const isAwaitingHr = computed(() => currentStatus.value === 'awaiting_hr' && !finalDecision.value)

const hrReason = computed(() => {
  const fromReport = reportData.value?.hr_reason
  if (fromReport !== null && fromReport !== undefined && fromReport !== '') return String(fromReport)
  const stateReason = interview.value?.hr_decision?.reason
  if (stateReason) return String(stateReason)
  const metaReason = interview.value?.report_meta?.hr_reason
  return metaReason ? String(metaReason) : ''
})
const hrOperator = computed(() => {
  return String(reportData.value?.hr_operator || interview.value?.hr_decision?.operator || interview.value?.report_meta?.hr_operator || 'hr')
})
const hrDecidedAt = computed(() => {
  return reportData.value?.hr_decided_at || interview.value?.hr_decision?.decided_at || interview.value?.report_meta?.hr_decided_at || ''
})
const hrOptions = computed<string[]>(() => {
  const options = interview.value?.interrupt?.options
  return Array.isArray(options) && options.length ? options.map((item) => String(item)) : ['通过', '待定', '淘汰']
})
const pendingRounds = computed(() => {
  const value = interview.value?.pending_rounds ?? interview.value?.interrupt?.pending_rounds ?? interview.value?.hr_decision?.pending_rounds ?? 0
  const num = Number(value)
  return Number.isFinite(num) && num > 0 ? num : 0
})

const applicationId = computed(() => String(report.value?.application_id || interview.value?.application_id || '—'))
const displayInterviewId = computed(() => String(report.value?.interview_id || interviewId.value))
const recommendation = computed(() => String(report.value?.recommendation || reportData.value?.recommendation || '—'))
const averageScore = computed(() => normalizeScore(report.value?.average_score ?? reportData.value?.average_score))
const averageScoreLabel = computed(() => String(report.value?.average_score_label || '维度均分'))
const recommendationReason = computed(() => String(report.value?.recommendation_reason || ''))
const turnCount = computed(() => Number(report.value?.turn_count ?? interview.value?.turn_no ?? 0))
const reportMode = computed(() => String(report.value?.mode || reportData.value?.persona_snapshot?.mode || ''))
const isMock = computed(() => {
  if (reportMode.value.toLowerCase() === 'mock') return true
  return promptMetaRows.value.some((row) => row.mode.toLowerCase() === 'mock')
})
const modeLabel = computed(() => (isMock.value ? 'Mock 演示数据' : '真实模型评估'))
const reportTime = computed(() => {
  const value = interview.value?.ended_at || interview.value?.updated_at || interview.value?.created_at
  return typeof value === 'string' ? formatDateTime(value) : '—'
})
const reportHrTime = computed(() => (hrDecidedAt.value ? formatDateTime(hrDecidedAt.value) : '—'))

const recommendationTone = computed<'brand' | 'success' | 'warning' | 'danger'>(() => {
  if (recommendation.value === '强烈推荐' || recommendation.value === '推荐') return 'success'
  if (recommendation.value === '待定') return 'warning'
  if (recommendation.value === '不推荐') return 'danger'
  return 'brand'
})

function normalizeScore(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null
  const num = Number(value)
  return Number.isFinite(num) ? num : null
}

function recordOf(value: unknown): Record<string, unknown> {
  if (value && typeof value === 'object' && !Array.isArray(value)) return value as Record<string, unknown>
  return {}
}

function textOf(item: unknown): string {
  if (item === null || item === undefined) return ''
  if (typeof item === 'string') return item
  if (typeof item === 'number' || typeof item === 'boolean') return String(item)
  if (typeof item === 'object') {
    const obj = item as Record<string, unknown>
    for (const key of ['text', 'summary', 'description', 'title', 'detail', 'reason', 'suggestion', 'note']) {
      const value = obj[key]
      if (typeof value === 'string' && value.trim()) return value
    }
    try {
      return JSON.stringify(item)
    } catch {
      return String(item)
    }
  }
  return String(item)
}

function formatScore(score: number | null): string {
  if (score === null) return '未充分考察'
  return Number.isInteger(score) ? score.toFixed(1) : score.toFixed(1)
}

function scorePercent(score: number | null): string {
  if (score === null) return '0%'
  const clamped = Math.max(0, Math.min(10, score))
  return `${clamped * 10}%`
}

function scoreTone(score: number | null): 'good' | 'mid' | 'low' | 'none' {
  if (score === null) return 'none'
  if (score >= 7) return 'good'
  if (score >= 4) return 'mid'
  return 'low'
}

function levelLabel(level?: string | null): string {
  const map: Record<string, string> = {
    excellent: '优秀',
    pass: '合格',
    fail: '待提升',
    unexamined: '未充分考察',
  }
  if (!level) return '—'
  return map[level] || level
}

function levelTone(level?: string | null): 'success' | 'warning' | 'danger' | 'neutral' {
  if (level === 'excellent') return 'success'
  if (level === 'pass') return 'warning'
  if (level === 'fail') return 'danger'
  return 'neutral'
}

function domId(ref: string): string {
  return `ev-${String(ref).replace(/[^a-zA-Z0-9_-]/g, '-')}`
}

const ACTION_LABELS: Record<string, string> = {
  ask_new: '新题',
  follow_up: '追问',
  probe_evidence: '证据追问',
  challenge_contradiction: '矛盾追问',
  transition_phase: '阶段过渡',
  end_interview: '结束面试',
}

function actionLabel(action: string): string {
  return ACTION_LABELS[action] || action
}

function describeEvidenceRef(ref: string): string {
  const parts = ref.split(':')
  if (parts.length === 4 && parts[0] === 'turn') {
    const dim = parts[3]
    return `第 ${parts[1]} 轮 · ${parts[2]} · ${dim} ${dimensionName(dim)}`
  }
  return ''
}

/* ------------------------------ 逐题评分分组 ------------------------------ */

interface ScoreRow {
  key: string
  turnNo: number
  questionId: string
  dimensionId: string
  dimensionName: string
  core: boolean
  score: number | null
  level: string
  anchor: string
  quote: string
  rationale: string
  evidenceRef: string
  evidenceRefs: string[]
}

interface ScoreGroup {
  key: string
  turnNo: number
  questionId: string
  question: string
  items: ScoreRow[]
}

const scoreRows = computed<ScoreRow[]>(() => {
  const items: QuestionScoreItem[] = Array.isArray(report.value?.question_scores) ? report.value?.question_scores || [] : []
  const rows: ScoreRow[] = []
  items.forEach((item, index) => {
    const turnNo = Number(item.turn_no ?? 0) || 0
    const questionId = String(item.question_id ?? '—')
    const baseRefs = Array.isArray(item.evidence_refs) ? item.evidence_refs.map((ref) => String(ref)) : []
    const baseRef = item.evidence_ref ? String(item.evidence_ref) : baseRefs[0] || ''
    if (item.dimension_id) {
      const dimId = String(item.dimension_id)
      rows.push({
        key: `${turnNo}-${questionId}-${dimId}-${index}`,
        turnNo,
        questionId,
        dimensionId: dimId,
        dimensionName: String(item.dimension_name || dimensionName(dimId)),
        core: RUBRIC_DIMENSIONS.find((dim) => dim.id === dimId)?.core !== false,
        score: normalizeScore(item.score),
        level: String(item.level || ''),
        anchor: item.anchor === null || item.anchor === undefined ? '' : String(item.anchor),
        quote: String(item.quote || ''),
        rationale: String(item.rationale || item.note || ''),
        evidenceRef: baseRef,
        evidenceRefs: baseRefs.length ? baseRefs : baseRef ? [baseRef] : [],
      })
      return
    }
    if (Array.isArray(item.dimension_scores) && item.dimension_scores.length) {
      item.dimension_scores.forEach((sub, subIndex) => {
        const dimId = String(sub.dimension_id || '综合')
        const subRef = sub.dimension_id ? `turn:${turnNo}:${questionId}:${sub.dimension_id}` : baseRef
        rows.push({
          key: `${turnNo}-${questionId}-${dimId}-${index}-${subIndex}`,
          turnNo,
          questionId,
          dimensionId: dimId,
          dimensionName: dimensionName(dimId),
          core: RUBRIC_DIMENSIONS.find((dim) => dim.id === dimId)?.core !== false,
          score: normalizeScore(sub.score),
          level: String(sub.level || ''),
          anchor: item.anchor === null || item.anchor === undefined ? '' : String(item.anchor),
          quote: String(sub.quote || item.quote || ''),
          rationale: String(sub.rationale || item.note || ''),
          evidenceRef: subRef,
          evidenceRefs: subRef ? [subRef] : [],
        })
      })
      return
    }
    // 兼容旧的逐题单分格式（无维度拆解）
    rows.push({
      key: `${turnNo}-${questionId}-composite-${index}`,
      turnNo,
      questionId,
      dimensionId: '综合',
      dimensionName: '综合评分',
      core: true,
      score: normalizeScore(item.score),
      level: String(item.level || ''),
      anchor: item.anchor === null || item.anchor === undefined ? '' : String(item.anchor),
      quote: String(item.quote || ''),
      rationale: String(item.rationale || item.note || ''),
      evidenceRef: baseRef,
      evidenceRefs: baseRefs.length ? baseRefs : baseRef ? [baseRef] : [],
    })
  })
  return rows.sort((a, b) => a.turnNo - b.turnNo || a.questionId.localeCompare(b.questionId) || a.dimensionId.localeCompare(b.dimensionId))
})

const questionByTurn = computed<Record<number, string>>(() => {
  const map: Record<number, string> = {}
  for (const msg of messages.value) {
    if (msg.role !== 'interviewer') continue
    const plan = recordOf(msg.plan || msg.plan_json)
    const turn = Number(msg.turn_no ?? 0) || 0
    const question = String(plan.question || '')
    if (turn > 0 && question) map[turn] = question
  }
  return map
})

const scoreGroups = computed<ScoreGroup[]>(() => {
  const map = new Map<string, ScoreGroup>()
  for (const row of scoreRows.value) {
    const key = `${row.turnNo}|${row.questionId}`
    let group = map.get(key)
    if (!group) {
      group = {
        key,
        turnNo: row.turnNo,
        questionId: row.questionId,
        question: row.turnNo > 0 ? questionByTurn.value[row.turnNo] || '' : '',
        items: [],
      }
      map.set(key, group)
    }
    group.items.push(row)
  }
  return Array.from(map.values())
})

function isHighlighted(row: ScoreRow): boolean {
  if (!highlightRef.value) return false
  return row.evidenceRef === highlightRef.value || row.evidenceRefs.includes(highlightRef.value)
}

/* ------------------------------ 11 维拆解 ------------------------------ */

interface DimensionRow {
  id: string
  name: string
  core: boolean
  score: number | null
}

const dimensionRows = computed<DimensionRow[]>(() => {
  const scores = recordOf(report.value?.dimension_scores)
  const labels = recordOf(report.value?.dimension_labels)
  const rows: DimensionRow[] = RUBRIC_DIMENSIONS.map((dim) => ({
    id: dim.id,
    name: String(labels[dim.id] || dim.name),
    core: dim.core,
    score: normalizeScore(scores[dim.id]),
  }))
  for (const key of Object.keys(scores)) {
    if (!rows.some((row) => row.id === key)) {
      rows.push({
        id: key,
        name: String(labels[key] || dimensionName(key)),
        core: true,
        score: normalizeScore(scores[key]),
      })
    }
  }
  return rows
})

const coveredDimensionCount = computed(() => dimensionRows.value.filter((row) => row.score !== null).length)
const unexaminedDimensionCount = computed(() => dimensionRows.value.filter((row) => row.score === null).length)

const unexaminedItems = computed<string[]>(() => {
  const items = Array.isArray(report.value?.unexamined_items) ? report.value?.unexamined_items || [] : []
  if (items.length) return items.map((item) => textOf(item)).filter(Boolean)
  return dimensionRows.value.filter((row) => row.score === null).map((row) => `${row.id}:未充分考察`)
})

const communicationDetail = computed(() => {
  const detail = recordOf(report.value?.communication_detail)
  if (!Object.keys(detail).length) return null
  return {
    score: normalizeScore(detail.score),
    level: String(detail.level || ''),
    quote: String(detail.quote || ''),
  }
})
const communicationText = computed(() => String(report.value?.communication || ''))

/* ------------------------------ 优势 / 风险 / 建议 ------------------------------ */

const strengthTexts = computed(() => (Array.isArray(report.value?.strengths) ? report.value?.strengths || [] : []).map(textOf).filter(Boolean))
const riskTexts = computed(() => (Array.isArray(report.value?.risks) ? report.value?.risks || [] : []).map(textOf).filter(Boolean))
const nextSuggestions = computed(() =>
  (Array.isArray(report.value?.next_round_suggestions) ? report.value?.next_round_suggestions || [] : []).map(textOf).filter(Boolean),
)

const actionHistory = computed<string[]>(() => {
  if (Array.isArray(report.value?.action_history) && report.value?.action_history?.length) {
    return report.value.action_history.map((item) => String(item))
  }
  return Array.isArray(interview.value?.action_history) ? interview.value.action_history.map((item) => String(item)) : []
})
const followUpCount = computed(
  () => actionHistory.value.filter((action) => ['follow_up', 'probe_evidence', 'challenge_contradiction'].includes(action)).length,
)

/* ------------------------------ 证据索引 ------------------------------ */

const evidenceEntries = computed(() => {
  const listed = Array.isArray(report.value?.evidence_refs) ? report.value?.evidence_refs || [] : []
  const refs = listed.length ? listed.map((ref) => String(ref)) : scoreRows.value.map((row) => row.evidenceRef).filter(Boolean)
  const unique = Array.from(new Set(refs))
  return unique.map((ref) => ({ ref, desc: describeEvidenceRef(ref) }))
})

function focusEvidence(ref: string) {
  highlightRef.value = ref
  if (highlightTimer !== null) {
    window.clearTimeout(highlightTimer)
  }
  highlightTimer = window.setTimeout(() => {
    if (highlightRef.value === ref) highlightRef.value = ''
    highlightTimer = null
  }, 2600)
  void nextTick(() => {
    const el = document.getElementById(domId(ref))
    if (el && typeof el.scrollIntoView === 'function') {
      el.scrollIntoView({ behavior: 'smooth', block: 'center' })
    }
  })
}

/* ------------------------------ 人设 / 配置 / Prompt 快照 ------------------------------ */

interface PromptMetaRow {
  key: string
  label: string
  version: string
  model: string
  mode: string
  tokens: number | null
  hash: string
}

const promptMetaRows = computed<PromptMetaRow[]>(() => {
  const meta = recordOf(report.value?.prompt_meta)
  const labels: Record<string, string> = {
    persona: '人设 Prompt',
    analyze: '回答分析',
    plan: '追问规划',
    compose: '回复生成',
    evaluate: '回答评估',
  }
  const rows: PromptMetaRow[] = []
  for (const [key, value] of Object.entries(meta)) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) continue
    const item = value as Record<string, unknown>
    const version = String(
      item.prompt_version || (item.persona_id ? `${item.persona_id}@${item.persona_version || '—'}` : '—'),
    )
    rows.push({
      key,
      label: labels[key] || key,
      version,
      model: String(item.model || '—'),
      mode: String(item.mode || '—'),
      tokens: item.tokens === null || item.tokens === undefined ? null : Number(item.tokens),
      hash: String(item.prompt_hash || ''),
    })
  }
  return rows
})

const personaFacts = computed(() => {
  const merged: Record<string, unknown> = {
    ...recordOf(interview.value?.persona_snapshot),
    ...recordOf(report.value?.persona_snapshot),
  }
  return {
    label: String(merged.label || '—'),
    personaId: String(merged.persona_id || interview.value?.persona_id || '—'),
    version: String(merged.persona_version || interview.value?.persona_version || '—'),
    coreVersion: String(merged.core_version || '—'),
    styleScope: String(merged.style_scope || '—'),
    promptHash: String(merged.prompt_hash || interview.value?.prompt_hash || '—'),
    locked: merged.persona_locked === true,
    snapshotHash: String(merged.config_snapshot_hash || ''),
  }
})

const configSnapshot = computed(() => {
  const fromReport = recordOf(report.value?.config_snapshot)
  if (Object.keys(fromReport).length) return fromReport
  return recordOf(reportData.value?.config_snapshot)
})
const configSnapshotHash = computed(() => String(configSnapshot.value.config_snapshot_hash || personaFacts.value.snapshotHash || '—'))
const bundleHash = computed(() => String(configSnapshot.value.bundle_hash || '—'))
const configVersionEntries = computed<Array<[string, string]>>(() => {
  const versions = recordOf(configSnapshot.value.versions)
  return Object.entries(versions).map(([key, value]) => [key, String(value)] as [string, string])
})

/* ------------------------------ 数据加载与 HR 决策 ------------------------------ */

const notReadyDescription = computed(() => {
  const base = notReadyMessage.value || `终评报告尚未生成（409 REPORT_NOT_READY）。`
  if (currentStatus.value === 'in_progress') {
    return `${base} 该面试当前为「${statusText.value}」，尚未结束；请进入面试间继续作答，或在面试间选择提前结束，报告生成后即可查看。`
  }
  if (currentStatus.value === 'aborted') {
    return `${base} 该面试上一次运行异常中止，尚未生成终评报告；可进入面试间重试或重新发起一场面试。`
  }
  if (currentStatus.value === 'completed') {
    return `${base} 面试状态已完成，但后端尚未找到可读的终评报告（可能数据正在写入或报告记录缺失）；请稍后刷新重试。`
  }
  return `${base} 终评报告只在面试结束并生成后（待 HR 决策或已完成）才可读取；当前面试状态：${statusText.value}。`
})

function friendlyError(err: unknown, fallback: string): string {
  if (err instanceof ApiClientError) {
    if (err.code === 'REPORT_NOT_READY') return '终评报告尚未生成：面试仍在进行中或尚未正常结束，请进入面试间完成面试后再查看。'
    if (err.code === 'INTERVIEW_NOT_FOUND' || err.code === 'REPORT_NOT_FOUND') return '面试或终评报告不存在，请检查链接或返回终评报告列表。'
    return err.message || fallback
  }
  return errorMessage(err, fallback)
}

function friendlyHrError(err: unknown): string {
  if (err instanceof ApiClientError) {
    switch (err.code) {
      case 'HR_REASON_REQUIRED':
        return '淘汰必须填写非空理由，请补充决策理由后再提交。'
      case 'INVALID_HR_DECISION':
        return 'HR 决策选项不合法，请刷新页面后重新选择（通过 / 待定 / 淘汰）。'
      case 'INTERVIEW_ALREADY_COMPLETED':
        return '该面试已完成 HR 终局决策，当前页面只读，不能重复提交。'
      case 'INTERVIEW_NOT_AWAITING_HR':
        return '面试当前不在 HR 决策阶段，请刷新页面确认最新状态。'
      case 'INTERVIEW_NOT_FOUND':
        return '面试不存在或已被清理，请返回终评报告列表。'
      case 'REPORT_NOT_READY':
        return '终评报告尚未生成，暂时不能提交 HR 决策；请先完成面试。'
      default:
        return err.message || '提交 HR 决策失败，请稍后重试。'
    }
  }
  return errorMessage(err, '提交 HR 决策失败，请稍后重试。')
}

function applyFetchError(err: unknown) {
  reportData.value = null
  if (err instanceof ApiClientError) {
    if (err.status === 404) {
      notFound.value = true
      notReady.value = false
      loadError.value = ''
      notFoundMessage.value = err.message || `未找到面试 ${interviewId.value}。`
      return
    }
    if (err.status === 409 && err.code === 'REPORT_NOT_READY') {
      notReady.value = true
      notFound.value = false
      loadError.value = ''
      notReadyMessage.value = err.message || '终评报告尚未生成（409 REPORT_NOT_READY）。'
      return
    }
  }
  notFound.value = false
  notReady.value = false
  loadError.value = friendlyError(err, '加载终评报告失败，请稍后重试。')
}

async function fetchAll() {
  let iv: InterviewView
  try {
    iv = await getInterview(interviewId.value)
  } catch (err) {
    applyFetchError(err)
    return
  }
  interview.value = iv
  try {
    const rep = await getInterviewReport(interviewId.value)
    reportData.value = rep
    try {
      const msgData = await listInterviewMessages(interviewId.value)
      messages.value = Array.isArray(msgData.messages) ? msgData.messages : []
    } catch {
      // 题面映射失败不影响报告主体展示
      messages.value = []
    }
    notFound.value = false
    notReady.value = false
    loadError.value = ''
  } catch (err) {
    messages.value = []
    applyFetchError(err)
  }
}

async function loadInitial() {
  loading.value = true
  refreshing.value = false
  notFound.value = false
  notReady.value = false
  loadError.value = ''
  notFoundMessage.value = ''
  notReadyMessage.value = ''
  hrError.value = ''
  hrNotice.value = null
  highlightRef.value = ''
  reportData.value = null
  messages.value = []
  try {
    await fetchAll()
  } finally {
    loading.value = false
  }
}

async function refreshAll() {
  if (loading.value || refreshing.value) return
  refreshing.value = true
  try {
    await fetchAll()
  } finally {
    refreshing.value = false
  }
}

/** 提交 HR 决策后只刷新数据，不把页面切成整页加载态（保留表单与提示）。 */
async function refreshFromServer() {
  const iv = await getInterview(interviewId.value)
  interview.value = iv
  const rep = await getInterviewReport(interviewId.value)
  reportData.value = rep
  try {
    const msgData = await listInterviewMessages(interviewId.value)
    messages.value = Array.isArray(msgData.messages) ? msgData.messages : []
  } catch {
    // 题面映射失败不影响报告主体展示
  }
  notFound.value = false
  notReady.value = false
  loadError.value = ''
}

async function handleHrSubmit(payload: { decision: string; reason: string }) {
  if (submittingHr.value) return
  submittingHr.value = true
  hrError.value = ''
  hrNotice.value = null
  try {
    const res = await submitHrDecision(interviewId.value, {
      decision: payload.decision,
      reason: payload.reason,
      operator: 'hr',
    })
    const wasFinal = res.status === 'completed' || Boolean(res.hr_decision?.final)
    // 先用返回值合并视图，避免刷新失败时状态不一致
    interview.value = { ...(interview.value || ({} as InterviewView)), ...res }
    let refreshFailed = false
    try {
      await refreshFromServer()
    } catch (refreshErr) {
      refreshFailed = true
      hrError.value = `决策已提交成功，但刷新报告数据失败：${friendlyError(refreshErr, '请点击右上角刷新重试。')}`
    }
    if (wasFinal) {
      hrNotice.value = {
        tone: 'success',
        text: `HR 决策「${payload.decision}」已提交并完成终局，已写入 decision_feedback；当前页面已切换为只读，不可重复提交。`,
      }
      if (!refreshFailed) ElMessage.success('HR 终局决策已提交，报告已切换为只读。')
    } else {
      const rounds = pendingRounds.value
      hrNotice.value = {
        tone: 'info',
        text: `已记录「待定」${rounds ? `（第 ${rounds} 次待定）` : ''}：面试保持挂起，不结束、不写终局反馈；可继续审议后再次提交决策。`,
      }
      if (!refreshFailed) {
        ElMessage.info('已记录待定，面试保持挂起。')
        await nextTick()
        hrFormRef.value?.reset()
      }
    }
  } catch (err) {
    hrError.value = friendlyHrError(err)
    ElMessage.error(hrError.value)
  } finally {
    submittingHr.value = false
  }
}

function goRoom() {
  void router.push(`/interviews/${encodeURIComponent(interviewId.value)}`)
}

function goBack() {
  void router.push('/final-reports')
}

watch(
  () => route.params.interviewId,
  () => {
    if (route.name === 'interview-report' && interviewId.value) {
      void loadInitial()
    }
  },
)

onMounted(() => {
  void loadInitial()
})

onBeforeUnmount(() => {
  if (highlightTimer !== null) window.clearTimeout(highlightTimer)
})
</script>

<template>
  <div class="page interview-report-page" data-testid="interview-report-page">
    <!-- 加载态 -->
    <template v-if="loading">
      <div class="top-bar">
        <button type="button" class="btn-ghost" data-testid="report-back" @click="goBack">
          <el-icon><ArrowLeft /></el-icon>
          <span>返回终评报告</span>
        </button>
      </div>
      <div data-testid="report-loading">
        <StatePanel variant="loading" title="正在加载终评报告…" :loading-rows="5" />
      </div>
    </template>

    <!-- 不存在（404） -->
    <template v-else-if="notFound">
      <div class="top-bar">
        <button type="button" class="btn-ghost" data-testid="report-back" @click="goBack">
          <el-icon><ArrowLeft /></el-icon>
          <span>返回终评报告</span>
        </button>
      </div>
      <div data-testid="report-not-found">
        <StatePanel
          variant="empty"
          title="面试记录不存在"
          :description="`${notFoundMessage || `未找到面试 ${interviewId}。`}（INTERVIEW_NOT_FOUND）请检查链接是否正确，或返回终评报告列表重新选择。`"
        >
          <button type="button" class="btn-primary" data-testid="report-not-found-back" @click="goBack">
            <el-icon><ArrowLeft /></el-icon>
            <span>返回终评报告列表</span>
          </button>
          <button type="button" class="btn-ghost" @click="goRoom">
            <el-icon><ChatLineRound /></el-icon>
            <span>前往面试间</span>
          </button>
        </StatePanel>
      </div>
    </template>

    <!-- 报告尚未生成（409 REPORT_NOT_READY） -->
    <template v-else-if="notReady">
      <div class="top-bar">
        <button type="button" class="btn-ghost" data-testid="report-back" @click="goBack">
          <el-icon><ArrowLeft /></el-icon>
          <span>返回终评报告</span>
        </button>
        <div class="top-actions">
          <button type="button" class="btn-ghost" :disabled="refreshing" data-testid="report-refresh" @click="refreshAll">
            <el-icon><Refresh /></el-icon>
            <span>{{ refreshing ? '刷新中…' : '刷新' }}</span>
          </button>
        </div>
      </div>
      <div data-testid="report-not-ready">
        <StatePanel variant="info" title="终评报告尚未生成" :description="notReadyDescription">
          <div v-if="interview" class="not-ready-meta">
            <StatusPill :status="currentStatus" size="sm" />
            <span class="mono">{{ displayInterviewId }}</span>
            <span v-if="interview.persona_snapshot" class="muted">
              人设：{{ String(recordOf(interview.persona_snapshot).label || interview.persona_id || '—') }}
            </span>
          </div>
          <div class="state-actions">
            <button
              v-if="currentStatus === 'in_progress' || currentStatus === 'aborted'"
              type="button"
              class="btn-primary"
              data-testid="report-not-ready-room"
              @click="goRoom"
            >
              <el-icon><ChatLineRound /></el-icon>
              <span>进入面试间{{ currentStatus === 'in_progress' ? '继续面试' : '重试 / 查看' }}</span>
            </button>
            <button type="button" class="btn-ghost" :disabled="refreshing" @click="refreshAll">
              <el-icon><Refresh /></el-icon>
              <span>{{ refreshing ? '刷新中…' : '刷新重试' }}</span>
            </button>
            <button type="button" class="btn-ghost" data-testid="report-not-ready-back" @click="goBack">
              <el-icon><ArrowLeft /></el-icon>
              <span>返回终评报告列表</span>
            </button>
          </div>
          <p class="not-ready-code">错误码：REPORT_NOT_READY（409）· 当前状态：{{ currentStatus || 'unknown' }}（{{ statusText }}）</p>
        </StatePanel>
      </div>
    </template>

    <!-- 其它加载错误 -->
    <template v-else-if="loadError || !report">
      <div class="top-bar">
        <button type="button" class="btn-ghost" data-testid="report-back" @click="goBack">
          <el-icon><ArrowLeft /></el-icon>
          <span>返回终评报告</span>
        </button>
      </div>
      <div data-testid="report-load-error">
        <StatePanel
          variant="error"
          title="加载终评报告失败"
          :description="loadError || '后端返回了空的终评报告数据，请稍后重试。'"
        >
          <button type="button" class="btn-primary" :disabled="refreshing" data-testid="report-retry" @click="refreshAll">
            <el-icon><Refresh /></el-icon>
            <span>{{ refreshing ? '重试中…' : '重试' }}</span>
          </button>
          <button type="button" class="btn-ghost" @click="goBack">
            <el-icon><ArrowLeft /></el-icon>
            <span>返回终评报告列表</span>
          </button>
        </StatePanel>
      </div>
    </template>

    <!-- 报告正文 -->
    <template v-else>
      <div class="top-bar">
        <button type="button" class="btn-ghost" data-testid="report-back" @click="goBack">
          <el-icon><ArrowLeft /></el-icon>
          <span>返回终评报告</span>
        </button>
        <div class="top-actions">
          <span v-if="isMock" class="mode-badge is-mock" data-testid="report-mode">
            <span class="mode-dot" aria-hidden="true"></span>
            Mock 演示数据 · 不代表真实面试质量
          </span>
          <span v-else class="mode-badge is-real" data-testid="report-mode">
            <span class="mode-dot" aria-hidden="true"></span>
            真实模型评估
          </span>
          <button type="button" class="btn-ghost" :disabled="refreshing" data-testid="report-refresh" @click="refreshAll">
            <el-icon><Refresh /></el-icon>
            <span>{{ refreshing ? '刷新中…' : '刷新' }}</span>
          </button>
          <button type="button" class="btn-soft" data-testid="report-goto-room" @click="goRoom">
            <el-icon><ChatLineRound /></el-icon>
            <span>面试间</span>
          </button>
        </div>
      </div>

      <!-- 结论 hero -->
      <section class="hero card" data-testid="report-hero">
        <div class="hero-main">
          <ScoreRing
            :value="averageScore"
            :max="10"
            :size="132"
            :stroke="11"
            :label="averageScoreLabel"
            sublabel="满分 10"
            :tone="recommendationTone"
          />
          <div class="hero-body">
            <div class="hero-tags">
              <span class="eyebrow">场景二 · 终评报告</span>
              <StatusPill :status="currentStatus" />
              <StatusPill :status="recommendation" size="sm" />
              <span v-if="finalDecision" class="mini-tag">HR：{{ finalDecision }}</span>
              <span v-else-if="isAwaitingHr" class="mini-tag is-warn">待 HR 决策</span>
              <span class="mini-tag" data-testid="report-average-chip">{{ averageScoreLabel }} {{ averageScore === null ? '未充分考察' : averageScore.toFixed(1) }}</span>
              <span class="mini-tag">{{ turnCount }} 轮提问</span>
            </div>
            <h1 class="hero-title">{{ displayInterviewId }} 终评报告</h1>
            <p class="hero-sub">
              <span class="mono">{{ applicationId }}</span>
              <span class="dot-sep">·</span>
              <span>{{ personaFacts.label }}（<span class="mono">{{ personaFacts.personaId }}</span> v{{ personaFacts.version }}）</span>
              <span class="dot-sep">·</span>
              <span>报告时间 {{ reportTime }}</span>
            </p>
            <div class="recommendation-block" data-testid="report-recommendation">
              <div class="rec-head">
                <span class="rec-label">录用建议</span>
                <strong class="rec-value" :class="`tone-${recommendationTone}`">{{ recommendation }}</strong>
              </div>
              <p class="rec-reason">{{ recommendationReason || '后端未返回建议理由。' }}</p>
              <p class="threshold-note">
                后端确定性阈值：已考察维度均分 ≥ 8.0 强烈推荐 · ≥ 6.5 推荐 · ≥ 4.5 待定 · 否则不推荐；未覆盖全部维度时强烈推荐降级为推荐；候选人提前结束或已评分维度覆盖不足 50% 时只给“待定（证据不足）”；未充分考察维度不计入分母，也不补造分数。
              </p>
            </div>
          </div>
        </div>

        <div class="hero-facts">
          <div class="hero-fact">
            <span class="fact-label">面试状态</span>
            <span class="fact-value">{{ statusText }} <code class="mono">{{ currentStatus }}</code></span>
          </div>
          <div class="hero-fact">
            <span class="fact-label">题面覆盖 / 维度覆盖</span>
            <span class="fact-value" data-testid="report-coverage-summary">
              {{ coveredDimensionCount }} / {{ dimensionRows.length }} 维已得证据 · 未充分考察 {{ unexaminedDimensionCount }} 维
            </span>
          </div>
          <div class="hero-fact">
            <span class="fact-label">追问次数</span>
            <span class="fact-value">{{ followUpCount }} 次 · 共 {{ turnCount }} 轮问答</span>
          </div>
          <div class="hero-fact">
            <span class="fact-label">HR 决策</span>
            <span class="fact-value" data-testid="report-hr-summary">
              {{ finalDecision || (isAwaitingHr ? '尚未决策（等待 HR）' : '—') }}
            </span>
          </div>
          <div class="hero-fact">
            <span class="fact-label">运行模式</span>
            <span class="fact-value">{{ modeLabel }} <code v-if="reportMode" class="mono">{{ reportMode }}</code></span>
          </div>
        </div>
      </section>

      <div class="report-layout">
        <!-- 主内容 -->
        <main class="report-main">
          <!-- 逐题评分 -->
          <section class="card section-card" data-testid="report-question-scores">
            <div class="section-head">
              <div>
                <p class="eyebrow">逐题评分 · 原文引用</p>
                <h2>逐题评分与证据回验</h2>
                <p class="section-desc">
                  每轮回答按题单 rubric 的 5 / 3 / 1 评分锚点打分；引用必须能在当轮回答原文中定位，后端回验失败或空引用会降级为“未充分考察”（null），前端原样展示后端分数。
                </p>
              </div>
              <div class="section-chips">
                <span class="mini-tag">{{ scoreGroups.length }} 轮评分</span>
                <span class="mini-tag">{{ scoreRows.length }} 条维度评分</span>
              </div>
            </div>

            <StatePanel
              v-if="!scoreGroups.length"
              variant="info"
              compact
              title="没有逐题评分记录"
              description="后端终评报告未返回任何 score_rows / question_scores；请检查面试轮次数据或重新生成报告。"
            />

            <div v-else class="score-groups">
              <article
                v-for="group in scoreGroups"
                :key="group.key"
                class="question-group"
                :data-testid="`score-group-${group.turnNo}-${group.questionId}`"
              >
                <header class="question-group-head">
                  <span class="turn-chip">{{ group.turnNo > 0 ? `第 ${group.turnNo} 轮` : '轮次未记录' }}</span>
                  <span class="qid-chip mono" :data-testid="`score-group-qid-${group.turnNo}`">{{ group.questionId }}</span>
                  <span class="group-count">{{ group.items.length }} 个维度评分</span>
                  <span class="anchor-legend">锚点口径：5 优秀 · 3 合格 · 1 待提升</span>
                </header>
                <p class="question-text" :data-testid="`score-group-question-${group.turnNo}`">
                  {{ group.question || '题面未记录（可在面试消息中按轮次核对题单题干）' }}
                </p>

                <div class="score-rows">
                  <article
                    v-for="row in group.items"
                    :key="row.key"
                    class="score-row"
                    :class="[`is-${row.level || 'unknown'}`, { 'is-highlight': isHighlighted(row) }]"
                    :id="row.evidenceRef ? domId(row.evidenceRef) : undefined"
                    :data-evidence-ref="row.evidenceRef || undefined"
                    :data-testid="`score-row-${group.turnNo}-${group.questionId}-${row.dimensionId}`"
                  >
                    <div class="score-row-head">
                      <div class="score-row-title">
                        <span class="dim-name">{{ row.dimensionName }}</span>
                        <span class="dim-id mono">{{ row.dimensionId }}</span>
                        <span v-if="!row.core" class="mini-tag">可选维</span>
                        <span
                          v-if="row.anchor"
                          class="anchor-badge"
                          :class="`anchor-${row.anchor}`"
                          :data-testid="`anchor-${group.turnNo}-${group.questionId}-${row.dimensionId}`"
                        >
                          命中 {{ row.anchor }} 分锚点
                        </span>
                        <span v-if="row.level" class="level-chip" :class="`level-${row.level}`">
                          {{ levelLabel(row.level) }}
                        </span>
                      </div>
                      <div class="score-row-value">
                        <span
                          class="score-number"
                          :class="`tone-${scoreTone(row.score)}`"
                          :data-testid="`score-number-${group.turnNo}-${group.questionId}-${row.dimensionId}`"
                        >
                          {{ formatScore(row.score) }}
                        </span>
                        <span v-if="row.score !== null" class="score-max">/ 10</span>
                      </div>
                    </div>

                    <div v-if="row.score !== null" class="score-bar" aria-hidden="true">
                      <span class="score-bar-fill" :class="`tone-${scoreTone(row.score)}`" :style="{ width: scorePercent(row.score) }"></span>
                    </div>

                    <blockquote v-if="row.quote" class="quote-block" :class="{ 'is-highlight': isHighlighted(row) }">
                      <p class="quote-text">“{{ row.quote }}”</p>
                      <div class="quote-foot">
                        <span
                          class="evidence-ref mono"
                          :data-testid="`score-evidence-${group.turnNo}-${group.questionId}-${row.dimensionId}`"
                        >
                          {{ row.evidenceRef || 'evidence_ref 未提供' }}
                        </span>
                        <span v-if="row.anchor">对应 {{ row.anchor }} 分锚点</span>
                        <span>原文引用 · 后端回验</span>
                      </div>
                    </blockquote>
                    <p v-else class="quote-empty">
                      <el-icon><InfoFilled /></el-icon>
                      <span>未取得可回验的原文引用：该维度记为“未充分考察”，不补造分数与引用。</span>
                    </p>

                    <p v-if="row.rationale" class="rationale" :data-testid="`score-rationale-${group.turnNo}-${row.dimensionId}`">
                      <span class="rationale-label">评分依据</span>{{ row.rationale }}
                    </p>
                  </article>
                </div>
              </article>
            </div>
          </section>

          <!-- 11 维拆解 -->
          <section class="card section-card" data-testid="report-dimension-scores">
            <div class="section-head">
              <div>
                <p class="eyebrow">维度拆解</p>
                <h2>11 维评分拆解</h2>
                <p class="section-desc">
                  维度分由后端按题单维度映射与回答得分聚合；<code>null</code> 表示本轮没有可回验证据，统一记“未充分考察”。前端不重新计算。
                </p>
              </div>
              <div class="section-chips">
                <span class="mini-tag">已覆盖 {{ coveredDimensionCount }} / {{ dimensionRows.length }}</span>
                <span class="mini-tag">未充分考察 {{ unexaminedDimensionCount }}</span>
              </div>
            </div>
            <div class="dim-grid">
              <article
                v-for="dim in dimensionRows"
                :key="dim.id"
                class="dim-row"
                :class="{ 'is-unexamined': dim.score === null }"
                :data-testid="`dimension-row-${dim.id}`"
              >
                <div class="dim-head">
                  <span class="dim-name">{{ dim.name }}</span>
                  <span class="dim-id mono">{{ dim.id }}</span>
                  <span v-if="!dim.core" class="mini-tag">可选维</span>
                </div>
                <div class="dim-body">
                  <div class="dim-bar" aria-hidden="true">
                    <span
                      v-if="dim.score !== null"
                      class="dim-bar-fill"
                      :class="`tone-${scoreTone(dim.score)}`"
                      :style="{ width: scorePercent(dim.score) }"
                    ></span>
                  </div>
                  <span
                    class="dim-score"
                    :class="dim.score === null ? 'is-none' : `tone-${scoreTone(dim.score)}`"
                    :data-testid="`dimension-score-${dim.id}`"
                  >
                    {{ dim.score === null ? '未充分考察' : dim.score.toFixed(1) }}
                  </span>
                </div>
              </article>
            </div>
          </section>

          <!-- 沟通表达 -->
          <section class="card section-card" data-testid="report-communication">
            <div class="section-head">
              <div>
                <p class="eyebrow">沟通表达</p>
                <h2>沟通表达评估（单列展示）</h2>
                <p class="section-desc">沟通表达只作辅助参考，单独展示，不参与 11 维均分与录用建议的阈值计算。</p>
              </div>
              <span v-if="communicationDetail && communicationDetail.score !== null" class="comm-score">
                {{ formatScore(communicationDetail.score) }} / 10
              </span>
            </div>
            <div v-if="communicationDetail" class="comm-detail">
              <div class="comm-meta">
                <StatusPill
                  v-if="communicationDetail.level"
                  :status="communicationDetail.level"
                  :label="`沟通表达 · ${levelLabel(communicationDetail.level)}`"
                  :tone="levelTone(communicationDetail.level)"
                  size="sm"
                />
                <span v-if="communicationDetail.score !== null" class="mini-tag">得分 {{ formatScore(communicationDetail.score) }}</span>
              </div>
              <blockquote v-if="communicationDetail.quote" class="quote-block">
                <p class="quote-text">{{ communicationDetail.quote }}</p>
                <div class="quote-foot"><span>沟通表达代表引述 · 来自后端评估数据</span></div>
              </blockquote>
            </div>
            <p v-if="communicationText" class="comm-text" data-testid="report-communication-text">{{ communicationText }}</p>
            <p v-if="!communicationDetail && !communicationText" class="empty-copy">后端未返回沟通表达评估数据。</p>
          </section>

          <!-- 优势 / 风险 -->
          <div class="two-col">
            <section class="card section-card" data-testid="report-strengths">
              <div class="section-head">
                <div>
                  <p class="eyebrow">优势</p>
                  <h2>优势证据</h2>
                </div>
                <span class="mini-tag">{{ strengthTexts.length }} 条</span>
              </div>
              <ul v-if="strengthTexts.length" class="insight-list" data-testid="report-strengths-list">
                <li v-for="(item, index) in strengthTexts" :key="index" class="insight-item is-strength">
                  <el-icon><CircleCheck /></el-icon>
                  <span>{{ item }}</span>
                </li>
              </ul>
              <p v-else class="empty-copy" data-testid="report-strengths-empty">本轮没有维度达到优势阈值（≥ 7 分）。</p>
            </section>

            <section class="card section-card" data-testid="report-risks">
              <div class="section-head">
                <div>
                  <p class="eyebrow">风险</p>
                  <h2>风险与待核实</h2>
                </div>
                <span class="mini-tag">{{ riskTexts.length }} 条</span>
              </div>
              <ul v-if="riskTexts.length" class="insight-list" data-testid="report-risks-list">
                <li v-for="(item, index) in riskTexts" :key="index" class="insight-item is-risk">
                  <el-icon><WarningFilled /></el-icon>
                  <span>{{ item }}</span>
                </li>
              </ul>
              <p v-else class="empty-copy" data-testid="report-risks-empty">本轮没有触发低分风险项（没有维度低于 4 分）。</p>
            </section>
          </div>

          <!-- 下一轮建议 -->
          <section class="card section-card" data-testid="report-next-round">
            <div class="section-head">
              <div>
                <p class="eyebrow">下一轮建议</p>
                <h2>下一轮重点核实方向</h2>
                <p class="section-desc">建议由后端根据未充分考察与低分维度生成；下一轮面试可在题单/追问中优先补证。</p>
              </div>
              <span class="mini-tag">{{ nextSuggestions.length }} 条</span>
            </div>
            <ol v-if="nextSuggestions.length" class="suggestion-list" data-testid="report-suggestions-list">
              <li v-for="(item, index) in nextSuggestions" :key="index">
                <span class="suggestion-index">{{ index + 1 }}</span>
                <span>{{ item }}</span>
              </li>
            </ol>
            <p v-else class="empty-copy" data-testid="report-suggestions-empty">本轮所有维度均已取得证据，暂无额外的下一轮补证建议。</p>
          </section>

          <!-- 行动轨迹 -->
          <section class="card section-card" data-testid="report-action-history">
            <div class="section-head">
              <div>
                <p class="eyebrow">面试过程</p>
                <h2>提问行动轨迹</h2>
                <p class="section-desc">每轮由一个计划动作驱动：新题 / 追问 / 证据追问 / 矛盾追问 / 阶段过渡 / 结束；追问次数与轮次预算由后端校验。</p>
              </div>
              <div class="section-chips">
                <span class="mini-tag">共 {{ actionHistory.length }} 轮</span>
                <span class="mini-tag">追问 {{ followUpCount }} 次</span>
              </div>
            </div>
            <div v-if="actionHistory.length" class="action-chips" data-testid="report-action-chips">
              <span v-for="(action, index) in actionHistory" :key="`${index}-${action}`" class="action-chip">
                <span class="action-idx">第 {{ index + 1 }} 轮</span>
                <span class="action-name">{{ actionLabel(action) }}</span>
                <code class="mono">{{ action }}</code>
              </span>
            </div>
            <p v-else class="empty-copy">后端未返回行动历史。</p>
          </section>

          <!-- 证据引用清单 -->
          <section class="card section-card" data-testid="report-evidence-index">
            <div class="section-head">
              <div>
                <p class="eyebrow">证据索引</p>
                <h2>证据引用清单</h2>
                <p class="section-desc">
                  共 {{ evidenceEntries.length }} 条可回验引用（编号格式 <code>turn:{轮次}:{题号}:{维度}</code>）。点击任意一条可定位到对应评分行并高亮原文引用。
                </p>
              </div>
              <span class="mini-tag">{{ evidenceEntries.length }} 条引用</span>
            </div>
            <div v-if="evidenceEntries.length" class="evidence-list">
              <button
                v-for="(entry, index) in evidenceEntries"
                :key="entry.ref"
                type="button"
                class="evidence-chip-btn"
                :class="{ 'is-active': highlightRef === entry.ref }"
                :title="`定位到 ${entry.ref}`"
                :data-testid="`evidence-chip-${index}`"
                @click="focusEvidence(entry.ref)"
              >
                <span class="mono">{{ entry.ref }}</span>
                <span v-if="entry.desc" class="evidence-desc">{{ entry.desc }}</span>
              </button>
            </div>
            <p v-else class="empty-copy">本轮没有可回验的原文引用；对应维度应显示为“未充分考察”。</p>
          </section>

          <!-- 人设与配置快照 -->
          <section class="card section-card" data-testid="report-persona-snapshot">
            <div class="section-head">
              <div>
                <p class="eyebrow">可复现快照</p>
                <h2>人设、配置与 Prompt 快照</h2>
                <p class="section-desc">
                  人设锁定后只用于回复表达（compose_reply_only）；判断、计划与评分节点不读取人设。快照随报告留档，用于复现锁定输入。
                </p>
              </div>
              <span class="mini-tag" data-testid="report-persona-locked">
                <el-icon><Lock /></el-icon>
                persona_locked = {{ personaFacts.locked ? 'true' : 'false' }}
              </span>
            </div>

            <div class="fact-grid">
              <div class="fact">
                <span class="fact-label">人设名称</span>
                <span class="fact-value">{{ personaFacts.label }} <code class="mono">{{ personaFacts.personaId }}</code></span>
              </div>
              <div class="fact">
                <span class="fact-label">人设版本</span>
                <span class="fact-value">v{{ personaFacts.version }}</span>
              </div>
              <div class="fact">
                <span class="fact-label">核心提示词版本</span>
                <span class="fact-value">v{{ personaFacts.coreVersion }}</span>
              </div>
              <div class="fact">
                <span class="fact-label">人设作用范围</span>
                <span class="fact-value"><code class="mono">{{ personaFacts.styleScope }}</code></span>
              </div>
              <div class="fact is-wide">
                <span class="fact-label">Persona Prompt 哈希（sha256，完整）</span>
                <code class="hash-full" data-testid="report-persona-prompt-hash">{{ personaFacts.promptHash }}</code>
              </div>
              <div class="fact is-wide">
                <span class="fact-label">配置快照哈希（config_snapshot_hash）</span>
                <code class="hash-full">{{ configSnapshotHash }}</code>
              </div>
              <div class="fact is-wide">
                <span class="fact-label">配置 Bundle 哈希（bundle_hash）</span>
                <code class="hash-full">{{ bundleHash }}</code>
              </div>
            </div>

            <div v-if="configVersionEntries.length" class="config-versions">
              <span class="mini-label">配置版本</span>
              <span v-for="[key, value] in configVersionEntries" :key="key" class="mini-tag">{{ key }} {{ value }}</span>
            </div>

            <div v-if="promptMetaRows.length" class="prompt-meta" data-testid="report-prompt-meta">
              <h3 class="sub-title">实际调用 Prompt 元数据（prompt_meta）</h3>
              <div class="table-scroll">
                <table class="prompt-table">
                  <thead>
                    <tr>
                      <th scope="col">环节</th>
                      <th scope="col">Prompt 版本</th>
                      <th scope="col">模型 / 模式</th>
                      <th scope="col">tokens</th>
                      <th scope="col">Prompt 哈希（sha256）</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="row in promptMetaRows" :key="row.key" :data-testid="`prompt-meta-${row.key}`">
                      <td>{{ row.label }}</td>
                      <td><code class="mono">{{ row.version }}</code></td>
                      <td>{{ row.model }} <span class="muted">· {{ row.mode }}</span></td>
                      <td>{{ row.tokens === null || Number.isNaN(row.tokens) ? '—' : row.tokens }}</td>
                      <td><code class="mono hash-short" :title="row.hash">{{ shortHash(row.hash, 18) }}</code></td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>

            <p class="section-note">
              说明：终评报告由后端确定性代码聚合生成；<code>prompts/interview_report.jinja2</code> 为预留模板（纳入人设包的版本与 sha256 校验），当前不参与渲染。回答分析 / 计划 / 回复 / 评估 Prompt 均来自配置版本化模板，完整哈希见 <code>config_snapshot.prompts</code> 与 <code>step_runs</code> 审计。
            </p>
          </section>
        </main>

        <!-- 侧栏 -->
        <aside class="report-aside">
          <div class="hr-stack" :class="{ 'is-sticky': isAwaitingHr }" data-testid="report-hr-section">
            <div v-if="hrError" class="alert-error hr-alert" role="alert" data-testid="report-hr-error">
              <el-icon><Warning /></el-icon>
              <span>{{ hrError }}</span>
            </div>
            <div
              v-if="hrNotice"
              class="alert-info hr-alert"
              :class="`is-${hrNotice.tone}`"
              role="status"
              data-testid="report-hr-result"
            >
              <el-icon>
                <CircleCheck v-if="hrNotice.tone === 'success'" />
                <InfoFilled v-else />
              </el-icon>
              <span>{{ hrNotice.text }}</span>
            </div>

            <template v-if="isAwaitingHr">
              <HrDecisionForm
                ref="hrFormRef"
                :options="hrOptions"
                :pending-rounds="pendingRounds"
                :submitting="submittingHr"
                @submit="handleHrSubmit"
              />
              <p class="hr-side-note">
                通过 / 淘汰为终局决策，成功后写入 <code>decision_feedback</code> 且页面只读；<code>待定</code> 仅累加待定轮次并保持挂起，可再次提交。理由必填（通过也需填写说明）。
              </p>
            </template>

            <section v-else class="card aside-card hr-readonly" data-testid="report-hr-readonly">
              <div class="aside-head">
                <div>
                  <p class="eyebrow">HR 终局决策</p>
                  <h2>决策已提交 · 只读</h2>
                </div>
                <StatusPill :status="finalDecision || '通过'" :label="finalDecision || '已决策'" />
              </div>
              <dl class="hr-fact-list">
                <div>
                  <dt>决策</dt>
                  <dd data-testid="report-hr-decision-value">{{ finalDecision || '—' }}</dd>
                </div>
                <div>
                  <dt>决策理由</dt>
                  <dd data-testid="report-hr-reason-value">{{ hrReason || '未填写（通过允许空理由）' }}</dd>
                </div>
                <div>
                  <dt>操作人</dt>
                  <dd>{{ hrOperator }}</dd>
                </div>
                <div>
                  <dt>决策时间</dt>
                  <dd>{{ reportHrTime }}</dd>
                </div>
              </dl>
              <p class="readonly-note">
                <el-icon><Lock /></el-icon>
                <span>终局决策已写入 <code>decision_feedback</code>，当前场次只读，不可再次提交或修改决策。</span>
              </p>
            </section>
          </div>

          <section class="card aside-card" data-testid="report-overview">
            <div class="aside-head">
              <div>
                <p class="eyebrow">评估速览</p>
                <h2>关键读数</h2>
              </div>
            </div>
            <dl class="overview-list">
              <div>
                <dt>录用建议</dt>
                <dd><StatusPill :status="recommendation" size="sm" /></dd>
              </div>
              <div>
                <dt>维度均分</dt>
                <dd>{{ averageScore === null ? '未充分考察' : `${averageScore.toFixed(1)} / 10` }}</dd>
              </div>
              <div>
                <dt>已覆盖维度</dt>
                <dd>{{ coveredDimensionCount }} / {{ dimensionRows.length }} 维</dd>
              </div>
              <div>
                <dt>未充分考察</dt>
                <dd>{{ unexaminedDimensionCount }} 维</dd>
              </div>
              <div>
                <dt>问答轮次</dt>
                <dd>{{ turnCount }} 轮（追问 {{ followUpCount }} 次）</dd>
              </div>
              <div>
                <dt>证据引用</dt>
                <dd>{{ evidenceEntries.length }} 条</dd>
              </div>
              <div>
                <dt>面试状态</dt>
                <dd><StatusPill :status="currentStatus" size="sm" /></dd>
              </div>
            </dl>
          </section>

          <section class="card aside-card" data-testid="report-unexamined">
            <div class="aside-head">
              <div>
                <p class="eyebrow">未充分考察项</p>
                <h2>尚未取得证据的维度</h2>
              </div>
              <span class="mini-tag">{{ unexaminedItems.length }} 项</span>
            </div>
            <ul v-if="unexaminedItems.length" class="unexamined-list">
              <li v-for="(item, index) in unexaminedItems" :key="index">
                <el-icon><Warning /></el-icon>
                <span>{{ item }}</span>
              </li>
            </ul>
            <p v-else class="empty-copy">所有维度均已取得可回验证据，无未充分考察项。</p>
            <p class="aside-note">这些维度在报告中保持 <code>null</code> / “未充分考察”，不参与均分计算，也不会被伪造分数或引用。</p>
          </section>

          <section class="card aside-card" data-testid="report-quick-links">
            <div class="aside-head">
              <div>
                <p class="eyebrow">下一步</p>
                <h2>相关页面</h2>
              </div>
            </div>
            <div class="quick-links">
              <button type="button" class="btn-ghost" data-testid="report-quick-room" @click="goRoom">
                <el-icon><ChatLineRound /></el-icon>
                <span>查看面试间记录</span>
                <el-icon><ArrowRight /></el-icon>
              </button>
              <button type="button" class="btn-ghost" data-testid="report-quick-list" @click="goBack">
                <el-icon><Tickets /></el-icon>
                <span>返回终评报告列表</span>
                <el-icon><ArrowRight /></el-icon>
              </button>
              <button type="button" class="btn-ghost" data-testid="report-quick-questions" @click="router.push('/question-sets')">
                <el-icon><Document /></el-icon>
                <span>查看锁版题单</span>
                <el-icon><ArrowRight /></el-icon>
              </button>
            </div>
          </section>
        </aside>
      </div>

      <p class="page-foot-note">
        评分口径：逐题评分、维度聚合与录用建议均由后端确定性代码与 rubric 锚点计算；Mock 模式仅用于演示流程与证据链，不代表真实面试质量。真实外部服务与真实 LLM 质量属未验收项。
      </p>
    </template>
  </div>
</template>

<style scoped>
.interview-report-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-5);
}

.btn-ghost,
.btn-soft,
.btn-primary {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 8px 14px;
  border-radius: var(--radius-sm);
  font-size: var(--text-sm);
  font-weight: 600;
  cursor: pointer;
  transition: all var(--transition-fast);
  white-space: nowrap;
}

.btn-ghost {
  border: 1px solid var(--c-border);
  background: var(--c-surface);
  color: var(--c-text-secondary);
}

.btn-ghost:hover:not(:disabled) {
  border-color: var(--c-border-strong);
  background: var(--c-surface-hover);
}

.btn-soft {
  border: 1px solid var(--c-primary-border);
  background: var(--c-primary-soft);
  color: var(--c-primary-strong);
}

.btn-soft:hover:not(:disabled) {
  border-color: var(--c-primary);
}

.btn-primary {
  border: none;
  background: var(--grad-brand);
  color: #fff;
  padding: 10px 18px;
  box-shadow: 0 8px 20px rgba(59, 130, 246, 0.24);
}

.btn-primary:hover:not(:disabled) {
  filter: brightness(1.06);
}

.btn-primary:disabled,
.btn-ghost:disabled,
.btn-soft:disabled {
  opacity: 0.55;
  cursor: not-allowed;
  box-shadow: none;
}

.btn-ghost:focus-visible,
.btn-soft:focus-visible,
.btn-primary:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring);
}

.top-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.top-actions {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.mode-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: var(--radius-pill);
  font-size: var(--text-xs);
  font-weight: 700;
  border: 1px solid transparent;
  white-space: nowrap;
}

.mode-badge.is-mock {
  background: var(--c-warning-soft);
  border-color: var(--c-warning-border);
  color: var(--c-warning);
}

.mode-badge.is-real {
  background: var(--c-success-soft);
  border-color: var(--c-success-border);
  color: var(--c-success);
}

.mode-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}

.alert-error,
.alert-info {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 14px;
  border-radius: var(--radius-sm);
  font-size: var(--text-sm);
  line-height: var(--leading-normal);
  word-break: break-word;
}

.alert-error {
  background: var(--c-danger-soft);
  border: 1px solid var(--c-danger-border);
  color: var(--c-danger);
}

.alert-info {
  background: var(--c-info-soft);
  border: 1px solid var(--c-info-border);
  color: var(--c-info);
}

.alert-info.is-success {
  background: var(--c-success-soft);
  border-color: var(--c-success-border);
  color: var(--c-success);
}

.alert-error .el-icon,
.alert-info .el-icon {
  margin-top: 3px;
  flex: none;
}

/* Hero */
.hero {
  display: flex;
  flex-direction: column;
  gap: var(--space-5);
  padding: var(--space-6);
  background: linear-gradient(160deg, #ffffff 0%, #f7faff 100%);
}

.hero-main {
  display: flex;
  align-items: flex-start;
  gap: var(--space-6);
}

.hero-body {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.hero-tags {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.hero-title {
  font-size: var(--text-2xl);
  font-weight: 800;
  line-height: var(--leading-tight);
  color: var(--c-text);
  word-break: break-all;
}

.hero-sub {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: var(--text-sm);
  color: var(--c-text-muted);
  line-height: 1.6;
}

.dot-sep {
  opacity: 0.5;
}

.recommendation-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: var(--space-3) var(--space-4);
  border-radius: var(--radius-md);
  border: 1px solid var(--c-border);
  background: var(--c-surface);
}

.rec-head {
  display: flex;
  align-items: baseline;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.rec-label {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-muted);
  letter-spacing: 0.04em;
}

.rec-value {
  font-size: var(--text-xl);
  font-weight: 800;
  line-height: 1.2;
}

.rec-value.tone-success {
  color: var(--c-success);
}

.rec-value.tone-warning {
  color: var(--c-warning);
}

.rec-value.tone-danger {
  color: var(--c-danger);
}

.rec-value.tone-brand {
  color: var(--c-primary-strong);
}

.rec-reason {
  font-size: var(--text-sm);
  color: var(--c-text-secondary);
  line-height: 1.65;
  word-break: break-word;
}

.threshold-note {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  line-height: 1.6;
}

.hero-facts {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: var(--space-3);
  padding-top: var(--space-4);
  border-top: 1px dashed var(--c-border);
}

.hero-fact {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.fact-label {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  font-weight: 600;
}

.fact-value {
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--c-text);
  line-height: 1.5;
  word-break: break-word;
}

.fact-value code {
  font-weight: 500;
  color: var(--c-text-muted);
}

/* Layout */
.report-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  gap: var(--space-5);
  align-items: start;
}

.report-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: var(--space-5);
}

.report-aside {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.section-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.section-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-4);
  flex-wrap: wrap;
}

.section-head > div:first-child {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.section-head h2 {
  font-size: var(--text-xl);
  font-weight: 800;
  line-height: var(--leading-tight);
  color: var(--c-text);
}

.section-desc {
  max-width: 78ch;
  font-size: var(--text-sm);
  color: var(--c-text-muted);
  line-height: 1.7;
}

.section-desc code,
.section-note code,
.aside-note code,
.readonly-note code,
.hr-side-note code,
.page-foot-note code,
.empty-hint code {
  font-family: var(--font-mono);
  font-size: 11px;
  padding: 1px 5px;
  border-radius: 4px;
  background: #f1f5f9;
  color: var(--c-text-secondary);
  word-break: break-all;
}

.section-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.mini-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 1px 8px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--c-border);
  background: var(--c-surface-soft);
  font-size: 11px;
  font-weight: 600;
  color: var(--c-text-muted);
  white-space: nowrap;
}

.mini-tag.is-warn {
  background: var(--c-warning-soft);
  border-color: var(--c-warning-border);
  color: var(--c-warning);
}

.mini-label {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-muted);
}

/* 逐题评分 */
.score-groups {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.question-group {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-4);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface-soft);
}

.question-group-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.turn-chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 10px;
  border-radius: var(--radius-pill);
  background: var(--c-primary);
  color: #fff;
  font-size: var(--text-xs);
  font-weight: 700;
}

.qid-chip {
  padding: 2px 8px;
  border-radius: var(--radius-xs);
  background: var(--c-surface);
  border: 1px solid var(--c-border);
  color: var(--c-text-secondary);
  font-weight: 600;
}

.group-count {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.anchor-legend {
  margin-left: auto;
  font-size: 11px;
  color: var(--c-text-muted);
}

.question-text {
  font-size: var(--text-md);
  font-weight: 700;
  color: var(--c-text);
  line-height: 1.65;
  word-break: break-word;
}

.score-rows {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.score-row {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: var(--space-3) var(--space-4);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface);
  transition: box-shadow var(--transition-fast), border-color var(--transition-fast), background var(--transition-fast);
}

.score-row.is-highlight {
  border-color: var(--c-primary);
  background: var(--c-primary-soft);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
}

.score-row-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.score-row-title {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
}

.dim-name {
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--c-text);
}

.dim-id {
  color: var(--c-text-muted);
  font-weight: 600;
}

.anchor-badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 8px;
  border-radius: var(--radius-pill);
  font-size: 11px;
  font-weight: 700;
  border: 1px solid transparent;
}

.anchor-badge.anchor-5 {
  background: var(--c-success-soft);
  border-color: var(--c-success-border);
  color: var(--c-success);
}

.anchor-badge.anchor-3 {
  background: var(--c-warning-soft);
  border-color: var(--c-warning-border);
  color: var(--c-warning);
}

.anchor-badge.anchor-1,
.anchor-badge:not(.anchor-5):not(.anchor-3) {
  background: var(--c-danger-soft);
  border-color: var(--c-danger-border);
  color: var(--c-danger);
}

.level-chip {
  display: inline-flex;
  align-items: center;
  padding: 1px 8px;
  border-radius: var(--radius-pill);
  font-size: 11px;
  font-weight: 700;
  border: 1px solid transparent;
}

.level-chip.level-excellent {
  background: var(--c-success-soft);
  border-color: var(--c-success-border);
  color: var(--c-success);
}

.level-chip.level-pass {
  background: var(--c-warning-soft);
  border-color: var(--c-warning-border);
  color: var(--c-warning);
}

.level-chip.level-fail {
  background: var(--c-danger-soft);
  border-color: var(--c-danger-border);
  color: var(--c-danger);
}

.level-chip.level-unexamined {
  background: var(--c-surface-soft);
  border-color: var(--c-border);
  color: var(--c-text-muted);
}

.score-row-value {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  flex: none;
}

.score-number {
  font-size: var(--text-xl);
  font-weight: 800;
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
}

.score-number.tone-good,
.dim-score.tone-good {
  color: var(--c-success);
}

.score-number.tone-mid,
.dim-score.tone-mid {
  color: var(--c-warning);
}

.score-number.tone-low,
.dim-score.tone-low {
  color: var(--c-danger);
}

.score-number.tone-none,
.dim-score.tone-none {
  color: var(--c-text-muted);
  font-size: var(--text-sm);
  font-weight: 600;
}

.score-max {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.score-bar {
  width: 100%;
  height: 6px;
  border-radius: var(--radius-pill);
  background: #eef2f7;
  overflow: hidden;
}

.score-bar-fill {
  display: block;
  height: 100%;
  border-radius: var(--radius-pill);
  background: var(--grad-brand);
}

.score-bar-fill.tone-good {
  background: linear-gradient(90deg, #34d399 0%, #059669 100%);
}

.score-bar-fill.tone-mid {
  background: linear-gradient(90deg, #fbbf24 0%, #d97706 100%);
}

.score-bar-fill.tone-low {
  background: linear-gradient(90deg, #f87171 0%, #dc2626 100%);
}

.quote-block {
  margin: 0;
  padding: var(--space-3);
  border-left: 3px solid var(--c-primary);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
  background: var(--c-surface-soft);
  display: flex;
  flex-direction: column;
  gap: 6px;
  transition: background var(--transition-fast), border-color var(--transition-fast);
}

.quote-block.is-highlight {
  border-left-color: var(--c-violet);
  background: var(--c-violet-soft);
}

.quote-text {
  font-size: var(--text-sm);
  color: var(--c-text);
  line-height: 1.7;
  word-break: break-word;
  white-space: pre-wrap;
}

.quote-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  color: var(--c-text-muted);
}

.evidence-ref {
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--c-surface);
  border: 1px solid var(--c-border);
  color: var(--c-text-secondary);
  font-weight: 600;
}

.quote-empty {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--c-surface-soft);
  border: 1px dashed var(--c-border);
  color: var(--c-text-muted);
  font-size: var(--text-xs);
  line-height: 1.6;
}

.quote-empty .el-icon {
  margin-top: 2px;
  flex: none;
}

.rationale {
  font-size: var(--text-xs);
  color: var(--c-text-secondary);
  line-height: 1.65;
  word-break: break-word;
}

.rationale-label {
  display: inline-block;
  margin-right: 6px;
  font-weight: 700;
  color: var(--c-text-muted);
}

/* 维度 */
.dim-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-3);
}

.dim-row {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: var(--space-3) var(--space-4);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface-soft);
}

.dim-row.is-unexamined {
  background: #fbfcfe;
  border-style: dashed;
}

.dim-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.dim-body {
  display: flex;
  align-items: center;
  gap: var(--space-3);
}

.dim-bar {
  flex: 1;
  height: 7px;
  border-radius: var(--radius-pill);
  background: #e8edf5;
  overflow: hidden;
}

.dim-bar-fill {
  display: block;
  height: 100%;
  border-radius: var(--radius-pill);
  background: var(--grad-brand);
}

.dim-bar-fill.tone-good {
  background: linear-gradient(90deg, #34d399 0%, #059669 100%);
}

.dim-bar-fill.tone-mid {
  background: linear-gradient(90deg, #fbbf24 0%, #d97706 100%);
}

.dim-bar-fill.tone-low {
  background: linear-gradient(90deg, #f87171 0%, #dc2626 100%);
}

.dim-score {
  flex: none;
  min-width: 60px;
  text-align: right;
  font-size: var(--text-md);
  font-weight: 800;
  font-variant-numeric: tabular-nums;
}

.dim-score.is-none {
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--c-text-muted);
}

/* 沟通表达 */
.comm-score {
  font-size: var(--text-xl);
  font-weight: 800;
  color: var(--c-primary-strong);
  font-variant-numeric: tabular-nums;
}

.comm-detail {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.comm-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.comm-text {
  font-size: var(--text-sm);
  color: var(--c-text-secondary);
  line-height: 1.8;
  word-break: break-word;
  white-space: pre-wrap;
}

/* 优势/风险 */
.two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-4);
}

.insight-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.insight-item {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: var(--space-3);
  border-radius: var(--radius-sm);
  font-size: var(--text-sm);
  line-height: 1.7;
  word-break: break-word;
}

.insight-item .el-icon {
  margin-top: 3px;
  flex: none;
}

.insight-item.is-strength {
  background: var(--c-success-soft);
  color: #065f46;
}

.insight-item.is-strength .el-icon {
  color: var(--c-success);
}

.insight-item.is-risk {
  background: var(--c-danger-soft);
  color: #991b1b;
}

.insight-item.is-risk .el-icon {
  color: var(--c-danger);
}

.suggestion-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: 0;
  margin: 0;
  list-style: none;
}

.suggestion-list li {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--c-border);
  background: var(--c-surface-soft);
  font-size: var(--text-sm);
  line-height: 1.7;
  color: var(--c-text-secondary);
  word-break: break-word;
}

.suggestion-index {
  flex: none;
  width: 20px;
  height: 20px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  background: var(--c-primary-soft);
  color: var(--c-primary-strong);
  font-size: 11px;
  font-weight: 700;
  margin-top: 2px;
}

.empty-copy {
  font-size: var(--text-sm);
  color: var(--c-text-muted);
  line-height: 1.7;
}

/* 行动轨迹 */
.action-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.action-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--c-border);
  background: var(--c-surface-soft);
  font-size: var(--text-xs);
  color: var(--c-text-secondary);
}

.action-idx {
  color: var(--c-text-muted);
}

.action-name {
  font-weight: 700;
  color: var(--c-text);
}

.action-chip code {
  color: var(--c-text-muted);
  font-size: 10px;
}

/* 证据索引 */
.evidence-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.evidence-chip-btn {
  display: inline-flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 6px 10px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--c-border);
  background: var(--c-surface-soft);
  color: var(--c-text-secondary);
  font-size: var(--text-xs);
  text-align: left;
  transition: all var(--transition-fast);
  max-width: 100%;
}

.evidence-chip-btn:hover,
.evidence-chip-btn.is-active {
  border-color: var(--c-primary);
  background: var(--c-primary-soft);
  color: var(--c-primary-strong);
}

.evidence-desc {
  font-size: 10px;
  color: var(--c-text-muted);
}

/* 快照 */
.fact-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-3);
}

.fact {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: var(--space-3);
  border-radius: var(--radius-sm);
  border: 1px solid var(--c-border);
  background: var(--c-surface-soft);
  min-width: 0;
}

.fact.is-wide {
  grid-column: 1 / -1;
}

.hash-full {
  font-family: var(--font-mono);
  font-size: 12px;
  line-height: 1.6;
  color: var(--c-text);
  word-break: break-all;
}

.config-versions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.prompt-meta {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.sub-title {
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--c-text);
}

.prompt-table {
  width: 100%;
  min-width: 620px;
  border-collapse: collapse;
  font-size: var(--text-xs);
}

.prompt-table th,
.prompt-table td {
  padding: 8px 10px;
  text-align: left;
  border-bottom: 1px solid var(--c-border);
  vertical-align: top;
}

.prompt-table th {
  font-weight: 700;
  color: var(--c-text-muted);
  background: var(--c-surface-soft);
  white-space: nowrap;
}

.prompt-table td {
  color: var(--c-text-secondary);
  word-break: break-word;
}

.hash-short {
  color: var(--c-text);
  font-weight: 600;
}

.section-note {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  line-height: 1.75;
  padding-top: var(--space-3);
  border-top: 1px dashed var(--c-border);
}

/* 侧栏 */
.aside-card {
  padding: var(--space-5);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.aside-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.aside-head > div {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.aside-head h2 {
  font-size: var(--text-md);
  font-weight: 800;
  color: var(--c-text);
  line-height: 1.35;
}

.hr-stack {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.hr-stack.is-sticky {
  position: sticky;
  top: 80px;
  z-index: 2;
}

.hr-alert {
  box-shadow: var(--shadow-card);
}

.hr-side-note {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  line-height: 1.7;
  padding: 0 4px;
}

.hr-readonly {
  border-color: var(--c-success-border);
  background: linear-gradient(170deg, #ffffff 0%, #f6fefb 100%);
}

.hr-fact-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  margin: 0;
}

.hr-fact-list > div {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-3);
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
}

.hr-fact-list dt {
  flex: none;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  font-weight: 600;
}

.hr-fact-list dd {
  margin: 0;
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--c-text);
  text-align: right;
  line-height: 1.55;
  word-break: break-word;
}

.readonly-note {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  line-height: 1.7;
}

.readonly-note .el-icon {
  margin-top: 2px;
  flex: none;
  color: var(--c-success);
}

.overview-list {
  display: flex;
  flex-direction: column;
  gap: 0;
  margin: 0;
}

.overview-list > div {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: 8px 0;
  border-bottom: 1px dashed var(--c-border);
}

.overview-list > div:last-child {
  border-bottom: none;
  padding-bottom: 0;
}

.overview-list dt {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.overview-list dd {
  margin: 0;
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--c-text);
  text-align: right;
}

.unexamined-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.unexamined-list li {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  border-radius: var(--radius-sm);
  background: var(--c-warning-soft);
  border: 1px solid var(--c-warning-border);
  color: #92400e;
  font-size: var(--text-xs);
  font-weight: 600;
  word-break: break-word;
}

.unexamined-list .el-icon {
  flex: none;
}

.aside-note {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  line-height: 1.7;
}

.quick-links {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.quick-links .btn-ghost {
  width: 100%;
  justify-content: space-between;
}

.quick-links .btn-ghost .el-icon:first-child {
  flex: none;
}

.quick-links .btn-ghost span {
  flex: 1;
  text-align: left;
}

/* 状态页 */
.state-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: center;
  margin-top: var(--space-3);
}

.not-ready-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 8px;
  margin-top: var(--space-3);
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.not-ready-code {
  margin-top: var(--space-3);
  font-size: 11px;
  color: var(--c-text-muted);
  text-align: center;
}

.page-foot-note {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  line-height: 1.75;
}

/* 响应式 */
@media (max-width: 1280px) {
  .hero-facts {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 1080px) {
  .report-layout {
    grid-template-columns: minmax(0, 1fr);
  }

  .report-aside {
    order: -1;
  }

  .hr-stack.is-sticky {
    position: static;
  }
}

@media (max-width: 860px) {
  .hero-main {
    flex-direction: column;
    align-items: flex-start;
    gap: var(--space-4);
  }

  .hero-facts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .two-col,
  .dim-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .anchor-legend {
    margin-left: 0;
    width: 100%;
  }
}

@media (max-width: 560px) {
  .hero-facts,
  .fact-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .fact.is-wide {
    grid-column: auto;
  }
}
</style>
