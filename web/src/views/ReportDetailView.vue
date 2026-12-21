<script setup lang="ts">
/**
 * 匹配报告详情：11 维评分拆解、证据引用高亮、蓝军复核、硬门槛与学历加分、
 * Flag / 注入信号，以及 HR 四决策（通过 / 待定 / 驳回 / 淘汰）交互。
 *
 * 业务约束：
 * - 页面只呈现后端 report 与 screening 视图，不计算分数、不推断结论；
 * - 只有 status=awaiting_hr 且中断点为 hr_gate 时才允许提交 HR 决策；
 * - 硬门槛终态、历史只读版本只展示原因，不提供可执行决策按钮；
 * - 四种 HR 决策均要求非空理由；驳回可触发新版本重跑。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  ArrowLeft,
  CircleCheck,
  CircleClose,
  DocumentAdd,
  Refresh,
  View,
  WarningFilled,
} from '@element-plus/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import ScoreRing from '@/components/ScoreRing.vue'
import StatePanel from '@/components/StatePanel.vue'
import StatusPill from '@/components/StatusPill.vue'
import {
  cancelScreening,
  getResumeContent,
  getScreening,
  getScreeningReport,
  listDecisions,
  listJobs,
  listScreenings,
  resumeFileUrl,
  submitDecision,
} from '@/api'
import { ApiClientError, errorMessage } from '@/api/client'
import type {
  DecisionRecord,
  DimensionScore,
  EvidenceSpan,
  JobRecord,
  MatchReport,
  ResumeContentDocument,
  ScreeningRow,
  ScreeningView,
} from '@/api/types'
import { degreeLabel, flagLabel, runStatusLabel } from '@/utils/rubric'
import { formatScreeningError } from '@/utils/screeningError'
import {
  isActiveJobStatus,
  jobErrorText,
  jobStageLabel,
  waitForScreeningJob,
} from '@/utils/screeningJob'

type DecisionKind = '通过' | '待定' | '驳回' | '淘汰'

interface DecisionOption {
  value: DecisionKind
  label: string
  hint: string
  tone: 'success' | 'warning' | 'danger' | 'neutral'
}

interface EvidenceEntry {
  key: string
  label: string
  kind: string
  quote: string
  span: EvidenceSpan | null
}

const DECISION_OPTIONS: DecisionOption[] = [
  {
    value: '通过',
    label: '通过',
    hint: '标记本版本完成并写入通过反馈，流程结束。',
    tone: 'success',
  },
  {
    value: '待定',
    label: '待定',
    hint: '保持待 HR 决策状态，可稍后再次决策；不计入终局反馈。',
    tone: 'warning',
  },
  {
    value: '驳回',
    label: '驳回并重跑',
    hint: '生成新版本并重跑，当前版本转为只读。',
    tone: 'danger',
  },
  {
    value: '淘汰',
    label: '淘汰',
    hint: '结束流程并写入淘汰反馈，必须填写具体理由。',
    tone: 'danger',
  },
]

const RERUN_OPTIONS = [
  { value: 'match_draft', label: '重新生成匹配草稿（match_draft）' },
  { value: 'extract_profile', label: '重新解析候选人画像（extract_profile）' },
]

const route = useRoute()
const router = useRouter()

const loading = ref(true)
const error = ref('')
const notFound = ref(false)
const view = ref<ScreeningView | null>(null)
const jobCancelling = ref(false)
let jobPollTimer: number | null = null

function clearJobPoll(): void {
  if (jobPollTimer !== null) {
    window.clearTimeout(jobPollTimer)
    jobPollTimer = null
  }
}

const isJobActive = computed(() => {
  const v = view.value
  if (!v) return false
  return isActiveJobStatus(v.status) || v.job_status === 'queued' || v.job_status === 'running'
})

const isJobCancelled = computed(() => String(view.value?.status || '') === 'cancelled')

const jobStageText = computed(() => {
  const stage = view.value?.stage
  if (isJobActive.value && view.value?.status === 'queued' && !stage) return '已进入排队，等待 worker 接单'
  if (isJobActive.value && view.value?.status === 'cancelling') return '已请求取消，等待当前节点安全退出'
  return jobStageLabel(stage)
})

const jobErrorSummary = computed(() => jobErrorText(view.value))

const jobProgressPercent = computed<number | null>(() => {
  const progress = view.value?.progress
  if (!progress || typeof progress !== 'object') return null
  const raw = Number((progress as Record<string, unknown>).percent)
  if (!Number.isFinite(raw)) return null
  return Math.min(100, Math.max(0, Math.round(raw)))
})

const report = ref<MatchReport | null>(null)
const decisions = ref<DecisionRecord[]>([])
const runs = ref<ScreeningRow[]>([])
const jobs = ref<JobRecord[]>([])
const currentVersion = ref(1)
const activeRunVersion = ref<number | null>(null)

// HR 决策表单
const activeDecision = ref<DecisionKind | ''>('')
const decisionReason = ref('')
const rerunFrom = ref('match_draft')
const submitting = ref(false)
const decisionError = ref('')
const decisionNotice = ref('')

// 证据抽屉
const evidenceOpen = ref(false)
const evidenceTitle = ref('原文证据')
const evidenceKind = ref('')
const evidenceQuote = ref('')
const evidenceSpan = ref<EvidenceSpan | null>(null)

// 原简历抽屉：HR 在报告中核对完整简历（解析全文 + 证据片段定位 + 原始文件）
const resumeOpen = ref(false)
const resumeLoading = ref(false)
const resumeError = ref('')
const resumeDocId = ref('')
const resumeDocument = ref<ResumeContentDocument | null>(null)
const resumeText = ref('')
const resumeRawAvailable = ref(false)
const resumeHighlight = ref<{ start: number; end: number } | null>(null)
const resumeTextEl = ref<HTMLElement | null>(null)
let resumeRequestSeq = 0
// 简历正文仍在加载时收到的新证据定位目标，待加载完成后补应用高亮
let pendingResumeSpan: EvidenceSpan | null = null

const applicationId = computed(() => String(route.params.applicationId || ''))

const reportResumeDocId = computed(() => String(report.value?.resume_doc_id || ''))

const resumeTitle = computed(() =>
  resumeDocument.value?.filename ? `原简历 · ${resumeDocument.value.filename}` : '原简历',
)

const resumeMetaLine = computed(() => {
  const doc = resumeDocument.value
  if (!doc) return ''
  const parts = [doc.parser, doc.parse_status, doc.page_count ? `${doc.page_count} 页` : ''].filter(Boolean)
  return parts.join(' · ') || '—'
})

const resumeFileHref = computed(() =>
  resumeDocId.value && resumeRawAvailable.value ? resumeFileUrl(resumeDocId.value) : '',
)

// 后端 char_start/char_end 是 Python Unicode 码点偏移，前端 String#slice 按 UTF-16 码元，
// 含 emoji/非 BMP 字符时直接 slice 会偏位；统一用 Array.from 按码点切分与校验。
function codePointLength(value: string): number {
  return Array.from(value).length
}

// 高亮分段：优先使用后端校验过的码点偏移（与证据同一口径），偏移非法时回退 quote 首次出现位置
const resumeSegments = computed<{ text: string; mark: boolean }[]>(() => {
  const text = resumeText.value
  if (!text) return []
  const chars = Array.from(text)
  const hl = resumeHighlight.value
  if (hl && hl.start >= 0 && hl.end > hl.start && hl.end <= chars.length) {
    return [
      { text: chars.slice(0, hl.start).join(''), mark: false },
      { text: chars.slice(hl.start, hl.end).join(''), mark: true },
      { text: chars.slice(hl.end).join(''), mark: false },
    ].filter((seg) => seg.text.length > 0)
  }
  return [{ text, mark: false }]
})

const jobTitleMap = computed(() => {
  const map: Record<string, string> = {}
  for (const job of jobs.value) map[job.job_id] = job.title
  return map
})

const runRow = computed(() =>
  runs.value.find((row) => Number(row.run_version) === currentVersion.value),
)

const jobTitle = computed(() => {
  const jobId = String(report.value?.job_id || runRow.value?.job_id || '')
  return jobTitleMap.value[jobId] || jobId || '—'
})

const interruptPayload = computed<Record<string, unknown>>(
  () => (view.value?.interrupt as Record<string, unknown> | null) || {},
)

const pendingRounds = computed(() => Number(interruptPayload.value.pending_rounds || 0))

const isActionable = computed(
  () =>
    view.value?.status === 'awaiting_hr' &&
    Boolean(view.value?.interrupted) &&
    interruptPayload.value.gate === 'hr_gate',
)

const isHistorical = computed(
  () => activeRunVersion.value !== null && currentVersion.value !== activeRunVersion.value,
)

// 当前版本最近一次 HR 决策：用于区分 rejected_by_hr 在语义上的「驳回（历史只读）」与「淘汰（终局）」
const latestCurrentDecision = computed(() => {
  const rows = decisions.value
    .filter((d) => Number(d.run_version) === Number(currentVersion.value))
    .slice()
    .sort((a, b) => String(a.created_at || '').localeCompare(String(b.created_at || '')))
  return rows.length ? rows[rows.length - 1]?.decision || '' : ''
})

const statusText = computed(() => {
  const status = view.value?.status || ''
  const jobLabels: Record<string, string> = {
    queued: '排队中',
    running: '后台处理中',
    cancelling: '取消中',
    cancelled: '已取消',
    succeeded: '已完成',
  }
  let label = jobLabels[status] || runStatusLabel(status)
  if (status === 'rejected_by_hr' && latestCurrentDecision.value === '淘汰') {
    label = 'HR 已淘汰'
  }
  if (isHistorical.value) return `历史版本只读 · ${label}`
  return label
})

const nonActionableReason = computed(() => {
  if (isActionable.value) return ''
  const status = String(view.value?.status || '')
  const gate = report.value?.hard_gate
  if (isJobActive.value) {
    return `后台任务正在执行（${statusText.value} · ${jobStageText.value}），完成后会自动刷新报告，期间不可重复提交决策。`
  }
  if (status === 'cancelled') {
    return '本次任务已取消，未写入 HR 决策；如需继续请重新发起筛选。'
  }
  if (status === 'rejected_hard_gate') {
    return '硬门槛未通过：该运行在 HR 决策前已终止，不产生 HR 决策与终局反馈，仅可查看报告与证据。'
  }
  if (status === 'needs_manual_education') {
    return '学历待人工复核：该运行在 HR 决策前已暂停流转，当前没有可执行的 HR 决策。'
  }
  if (status === 'rejected_by_hr') {
    if (latestCurrentDecision.value === '淘汰') {
      return '该运行已按 HR「淘汰」决策终止并写入决策历史，当前只读，不可重复提交。'
    }
    if (isHistorical.value) {
      return `该版本已被驳回，当前为只读历史版本；请切换到当前版本 v${activeRunVersion.value ?? '—'} 继续决策。`
    }
    return '该版本已被驳回，当前为只读历史版本。'
  }
  if (isHistorical.value) {
    return `当前为只读历史版本，请切换到当前版本 v${activeRunVersion.value ?? '—'} 查看或继续决策。`
  }
  if (status === 'completed') {
    return '该运行已完成 HR 终局决策（通过或淘汰），决策记录只读，不可重复提交。'
  }
  if (status === 'unqualified') {
    return '题单校验未通过：该运行已终止，没有可执行的 HR 决策。'
  }
  if (status === 'error') {
    // 只展示后端脱敏后的错误码与固定短中文提示，不渲染原始异常或简历内容。
    return `运行失败：${formatScreeningError(view.value?.error)} 当前没有可执行的 HR 决策。`
  }
  if (gate && gate.passed === false) {
    return '硬门槛未通过：当前没有可执行的 HR 决策。'
  }
  if (status === 'in_progress' || status === 'pending') {
    return '筛选流程尚在进行中，尚未到达 HR 决策节点；请刷新或稍后再查看。'
  }
  return '当前运行不在 HR 决策节点，暂不可提交决策。'
})

const isHardGateBlocked = computed(() => {
  const status = String(view.value?.status || '')
  return (
    status === 'rejected_hard_gate' ||
    status === 'needs_manual_education' ||
    report.value?.hard_gate?.passed === false
  )
})

function gateTone(): 'success' | 'warning' | 'danger' | 'neutral' {
  const gate = report.value?.hard_gate
  const status = String(gate?.status || '')
  if (status === 'passed' || gate?.passed === true) return 'success'
  if (status === 'manual' || status === 'needs_manual_education') return 'warning'
  if (status === 'failed' || gate?.passed === false) return 'danger'
  return 'neutral'
}

function gateLabel(): string {
  const gate = report.value?.hard_gate
  const status = String(gate?.status || '')
  if (status === 'passed' || gate?.passed === true) return '硬门槛通过'
  if (status === 'manual' || status === 'needs_manual_education') return '学历待人工复核'
  if (status === 'failed' || gate?.passed === false) return '硬门槛未通过'
  return '硬门槛未判定'
}

function ringTone(): 'brand' | 'success' | 'warning' | 'danger' {
  const suggestion = report.value?.decision_suggestion
  if (suggestion === '强烈推进' || suggestion === '建议面试') return 'success'
  if (suggestion === '不推进') return 'danger'
  if (suggestion === '待定' || suggestion === '待人工核实') return 'warning'
  return 'brand'
}

function scoreStatusLabel(): string {
  const status = String(report.value?.score_status || '')
  if (status === 'scored' || status === 'complete') return '完整计分'
  if (status === 'insufficient_evidence') return '核心维证据不足，总分留空'
  if (status === 'optional_missing') return '部分可选维未举证'
  return status || '—'
}

function dimStatusLabel(dim: DimensionScore): string {
  const status = String(dim.status || '')
  if (status === 'scored') return '证据充分'
  if (status === 'insufficient_evidence') return '证据不足'
  if (status === 'optional_missing') return '可选维未举证'
  if (dim.score === null || dim.score === undefined) return '未评分'
  return status || '已评分'
}

function dimStatusTone(dim: DimensionScore): string {
  const status = String(dim.status || '')
  if (status === 'scored') return 'is-good'
  if (status === 'optional_missing') return 'is-warn'
  if (status === 'insufficient_evidence') return 'is-bad'
  return dim.score === null || dim.score === undefined ? 'is-muted' : 'is-good'
}

function dimBarTone(dim: DimensionScore): string {
  const status = String(dim.status || '')
  if (dim.score === null || dim.score === undefined) return 'is-muted'
  if (status === 'optional_missing') return 'is-warn'
  if (Number(dim.score) >= 7) return 'is-good'
  if (Number(dim.score) >= 4) return 'is-warn'
  return 'is-bad'
}

function dimBarWidth(dim: DimensionScore): string {
  if (dim.score === null || dim.score === undefined) return '0%'
  const pct = Math.min(100, Math.max(0, (Number(dim.score) / 10) * 100))
  return `${pct}%`
}

function dimScoreText(dim: DimensionScore): string {
  if (dim.score === null || dim.score === undefined) return '—'
  return Number(dim.score).toFixed(1)
}

function formatWeight(weight?: number): string {
  if (weight === null || weight === undefined || Number.isNaN(Number(weight))) return '—'
  const n = Number(weight)
  return n <= 1 ? `${Math.round(n * 100)}%` : `${n}%`
}

function formatConfidence(value?: number | null): string {
  if (value === null || value === undefined) return '—'
  const n = Number(value)
  return n <= 1 ? `${Math.round(n * 100)}%` : `${n}%`
}

function formatDate(value?: string): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number): string => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function shortHash(value?: string): string {
  if (!value) return '—'
  return value.length > 18 ? `${value.slice(0, 10)}…${value.slice(-6)}` : value
}

function configHash(): string {
  const snap = report.value?.config_snapshot
  if (!snap || typeof snap !== 'object') return ''
  const hash = (snap as Record<string, unknown>).bundle_hash || (snap as Record<string, unknown>).config_snapshot_hash
  return typeof hash === 'string' ? hash : ''
}

// 蓝军复核
const reflectionRows = computed(() => {
  const reflection = report.value?.reflection
  if (!reflection) return []
  const initial = reflection.initial || {}
  const review = reflection.review || {}
  const ids = Array.from(new Set([...Object.keys(initial), ...Object.keys(review)])).sort()
  const names: Record<string, string> = {}
  for (const dim of report.value?.dimensions || []) names[dim.id] = dim.name
  return ids.map((id) => {
    const a = initial[id] ?? null
    const b = review[id] ?? null
    const changed = a !== null && b !== null && Math.abs(Number(a) - Number(b)) > 0.05
    return { id, name: names[id] || id, initial: a, review: b, changed }
  })
})

const reflectionChangedCount = computed(() => reflectionRows.value.filter((r) => r.changed).length)

// 证据抽屉
const evidenceEntries = computed<EvidenceEntry[]>(() => {
  const out: EvidenceEntry[] = []
  const covered = new Set<string>()
  for (const dim of report.value?.dimensions || []) {
    const span = dim.span || null
    const quote = dim.quote || span?.quote || ''
    if (!quote && !span?.evidence_id) continue
    if (span?.evidence_id) covered.add(span.evidence_id)
    out.push({
      key: `dim:${dim.id}`,
      label: `${dim.id} ${dim.name}`,
      kind: '维度证据',
      quote,
      span,
    })
  }
  const gate = report.value?.hard_gate
  const gateSpan = gate?.span || null
  const gateQuote = gateSpan?.quote || ''
  if (gateQuote || gateSpan?.evidence_id) {
    if (gateSpan?.evidence_id) covered.add(gateSpan.evidence_id)
    out.push({
      key: 'gate',
      label: '硬门槛证据',
      kind: '硬门槛',
      quote: gateQuote,
      span: gateSpan,
    })
  }
  for (const ref of report.value?.evidence_refs || []) {
    if (covered.has(ref)) continue
    const matchedDim = (report.value?.dimensions || []).find((dim) => dim.span?.evidence_id === ref)
    out.push({
      key: `ref:${ref}`,
      label: matchedDim ? `${matchedDim.id} ${matchedDim.name}` : '证据引用',
      kind: '引用',
      quote: matchedDim?.quote || matchedDim?.span?.quote || '',
      span: matchedDim?.span || { evidence_id: ref },
    })
  }
  return out
})

const evidenceLine = computed(() => {
  const span = evidenceSpan.value
  if (!span) return ''
  const start = span.char_start
  const end = span.char_end
  if (start === undefined || end === undefined) return ''
  return `${start} – ${end}（共 ${Math.max(0, end - start)} 字符）`
})

function resolveHighlightRange(text: string, span: EvidenceSpan | null): { start: number; end: number } | null {
  if (!span || !text) return null
  const start = span.char_start
  const end = span.char_end
  const total = codePointLength(text)
  if (
    typeof start === 'number' &&
    typeof end === 'number' &&
    Number.isInteger(start) &&
    Number.isInteger(end) &&
    start >= 0 &&
    end > start &&
    end <= total
  ) {
    return { start, end }
  }
  // 回退：quote 字面首次出现位置（后端回验可能折叠过空白；落空时仅不高亮，不报错）。
  // indexOf 返回 UTF-16 下标，需换算为码点下标后再与 resumeSegments 对齐。
  const quote = String(span.quote || '')
  if (quote) {
    const idx = text.indexOf(quote)
    if (idx >= 0) {
      const cpStart = codePointLength(text.slice(0, idx))
      return { start: cpStart, end: cpStart + codePointLength(quote) }
    }
  }
  return null
}

async function scrollResumeHighlight(): Promise<void> {
  await nextTick()
  const marked = resumeTextEl.value?.querySelector('.resume-highlight')
  if (marked instanceof HTMLElement) marked.scrollIntoView({ block: 'center', behavior: 'smooth' })
}

/**
 * 打开原简历抽屉。传入 span 时在全文中高亮并滚动到对应证据片段；
 * 不传 span（如报告头部「查看原简历」）时展示完整简历、不强制高亮。
 */
async function openResume(span: EvidenceSpan | null = null): Promise<void> {
  const docId = String(span?.doc_id || reportResumeDocId.value || '')
  if (!docId) {
    ElMessage.warning('当前报告缺少简历文档编号，无法查看原简历。')
    return
  }
  resumeOpen.value = true
  resumeError.value = ''
  const targetSpan = span ? { ...span } : null
  // 已加载同一文档：直接按新的目标片段重算高亮并滚动，避免重复请求。
  if (resumeDocId.value === docId && (resumeText.value || resumeLoading.value)) {
    if (resumeLoading.value && !resumeText.value) {
      pendingResumeSpan = targetSpan
      return
    }
    resumeHighlight.value = targetSpan ? resolveHighlightRange(resumeText.value, targetSpan) : null
    await scrollResumeHighlight()
    return
  }
  const seq = ++resumeRequestSeq
  resumeDocId.value = docId
  resumeDocument.value = null
  resumeText.value = ''
  resumeRawAvailable.value = false
  resumeHighlight.value = null
  pendingResumeSpan = null
  resumeLoading.value = true
  try {
    const res = await getResumeContent(docId)
    if (seq !== resumeRequestSeq) return
    resumeDocument.value = res.document
    resumeText.value = String(res.text || '')
    resumeRawAvailable.value = Boolean(res.raw_available)
    const appliedSpan = pendingResumeSpan || targetSpan
    resumeHighlight.value = appliedSpan ? resolveHighlightRange(resumeText.value, appliedSpan) : null
    pendingResumeSpan = null
  } catch (err) {
    if (seq !== resumeRequestSeq) return
    resumeError.value = errorMessage(err, '原简历加载失败')
  } finally {
    if (seq === resumeRequestSeq) resumeLoading.value = false
  }
  if (seq === resumeRequestSeq) await scrollResumeHighlight()
}

function openEvidenceFromEntry(entry: EvidenceEntry): void {
  evidenceTitle.value = `${entry.label} · 原文引用`
  evidenceKind.value = entry.kind
  evidenceQuote.value = entry.quote
  evidenceSpan.value = entry.span
  evidenceOpen.value = true
}

function openEvidenceFromDimension(dim: DimensionScore): void {
  const entry = evidenceEntries.value.find((item) => item.key === `dim:${dim.id}`)
  if (entry) {
    openEvidenceFromEntry(entry)
    return
  }
  openEvidenceFromEntry({
    key: `dim:${dim.id}`,
    label: `${dim.id} ${dim.name}`,
    kind: '维度证据',
    quote: dim.quote || '',
    span: dim.span || null,
  })
}

function openEvidenceFromGate(): void {
  const entry = evidenceEntries.value.find((item) => item.key === 'gate')
  if (entry) openEvidenceFromEntry(entry)
}

function injectionSummary(hit: string): string {
  const text = String(hit || '').trim()
  return text.length > 90 ? `${text.slice(0, 90)}…` : text || '（空命中）'
}

// 决策历史
const sortedDecisions = computed(() => {
  const list = [...decisions.value]
  list.sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))
  return list
})

const versionOptions = computed(() =>
  [...runs.value].sort((a, b) => Number(b.run_version) - Number(a.run_version)),
)

const decisionPlaceholder = computed(() => {
  if (activeDecision.value === '淘汰') return '请写明淘汰理由（例如：核心技能与岗位要求不匹配，需具体到证据）'
  if (activeDecision.value === '驳回') return '请写明驳回原因与希望重跑补充的重点'
  if (activeDecision.value === '待定') return '请写明待定原因与需要补充核实的事项'
  if (activeDecision.value === '通过') return '可填写通过理由（例如：综合达标，建议进入面试）'
  return ''
})

function parseVersion(value: unknown): number | null {
  if (value === undefined || value === null || value === '') return null
  const n = Number(value)
  return Number.isFinite(n) && n >= 1 ? Math.trunc(n) : null
}

async function load(version?: number, options: { silent?: boolean } = {}): Promise<void> {
  if (!applicationId.value) return
  const silent = Boolean(options.silent)
  clearJobPoll()
  if (!silent) {
    loading.value = true
    error.value = ''
    notFound.value = false
  }
  try {
    // 新创建的运行在 HR 首次决策前可能尚未落 screening_runs 行（仅存在于图 checkpoint），
    // 列表接口可能查不到当前运行；页面以 getScreening 的实时视图为准，列表只用于版本切换。
    const [screeningList, jobList] = await Promise.all([
      listScreenings(applicationId.value).catch(() => ({ screenings: [], total: 0 })),
      listJobs(true),
    ])
    jobs.value = jobList.jobs || []
    const appRuns: ScreeningRow[] = (screeningList.screenings || [])
      .filter((row) => row.application_id === applicationId.value)
      .map((row) => ({ ...row }))
      .sort((a, b) => Number(b.run_version) - Number(a.run_version))
    const knownTopVersion = Number(appRuns[0]?.run_version ?? 1)
    let fallbackView: ScreeningView | null = null
    if (!appRuns.length) {
      fallbackView = await getScreening(applicationId.value, 1).catch((err) => {
        if (err instanceof ApiClientError && err.status === 404) return null
        throw err
      })
      if (fallbackView) {
        appRuns.push({
          application_id: applicationId.value,
          run_version: Number(fallbackView.run_version) || 1,
          status: fallbackView.status,
          total: fallbackView.match_report?.total ?? null,
          decision_suggestion: fallbackView.match_report?.decision_suggestion ?? undefined,
        })
      }
    }
    if (!appRuns.length) {
      notFound.value = true
      view.value = null
      report.value = null
      decisions.value = []
      clearJobPoll()
      return
    }
    runs.value = appRuns
    const active = Number(
      appRuns[0]?.active_run_version ??
        Math.max(knownTopVersion, ...appRuns.map((row) => Number(row.run_version) || 1)),
    )
    activeRunVersion.value = active
    const queryVersion = parseVersion(route.query.run_version)
    const target = version ?? queryVersion ?? active
    currentVersion.value = target
    const viewData =
      fallbackView && Number(fallbackView.run_version) === target
        ? fallbackView
        : await getScreening(applicationId.value, target)
    // 硬门槛环节/运行失败/异步任务排队或执行中：没有可读匹配报告，跳过报告请求，避免无意义 404/409 噪音。
    const skipReport =
      viewData.status === 'rejected_hard_gate' ||
      viewData.status === 'needs_manual_education' ||
      viewData.status === 'error' ||
      viewData.status === 'cancelled' ||
      isActiveJobStatus(viewData.status) ||
      viewData.job_status === 'queued' ||
      viewData.job_status === 'running'
    const [reportData, decisionData] = await Promise.all([
      skipReport
        ? Promise.resolve(null)
        : getScreeningReport(applicationId.value, target).catch((err) => {
            if (
              err instanceof ApiClientError &&
              (err.status === 404 ||
                err.code === 'REPORT_NOT_FOUND' ||
                err.code === 'REPORT_NOT_READY')
            ) {
              return null
            }
            throw err
          }),
      listDecisions(applicationId.value),
    ])
    view.value = viewData
    if (silent) {
      // 静默刷新已拿到最新视图：清除旧的找不到/错误状态，避免残留提示
      notFound.value = false
      error.value = ''
    }
    if (viewData.run_version && Number(viewData.run_version) !== currentVersion.value) {
      currentVersion.value = Number(viewData.run_version)
    }
    if (
      viewData.run_version &&
      !runs.value.some((row) => Number(row.run_version) === Number(viewData.run_version))
    ) {
      runs.value = [
        ...runs.value,
        {
          application_id: applicationId.value,
          run_version: Number(viewData.run_version),
          status: viewData.status,
          total: viewData.match_report?.total ?? null,
        },
      ].sort((a, b) => Number(b.run_version) - Number(a.run_version))
    }
    report.value = reportData?.report || viewData.match_report || null
    decisions.value = decisionData.decisions || []
    if (!report.value) {
      const activeOrCancelled =
        isActiveJobStatus(viewData.status) ||
        viewData.job_status === 'queued' ||
        viewData.job_status === 'running' ||
        viewData.status === 'cancelled'
      if (activeOrCancelled) {
        // 排队/执行中/已取消由专用任务状态面板展示，不当作加载失败
        error.value = ''
      } else {
        // status=error 时展示后端脱敏错误摘要（错误码 + 固定短中文提示），其余状态保留原提示。
        error.value =
          viewData.status === 'error'
            ? `运行失败：${formatScreeningError(viewData.error)}`
            : '匹配报告尚未生成，请稍后刷新或检查筛选运行状态。'
      }
    }
    activeDecision.value = ''
    decisionReason.value = ''
  } catch (err) {
    if (silent) {
      // 后台轮询/提交后静默刷新失败不打断当前页面，等待下一次轮询重试
      return
    }
    if (err instanceof ApiClientError && err.status === 404) {
      notFound.value = true
    } else if (err instanceof ApiClientError && err.code === 'REPORT_NOT_FOUND') {
      error.value = '匹配报告尚未生成，请稍后刷新或检查筛选运行状态。'
    } else {
      error.value = errorMessage(err, '匹配报告加载失败')
    }
  } finally {
    loading.value = false
    if (isJobActive.value && !notFound.value) scheduleJobPoll()
  }
}

function scheduleJobPoll(): void {
  clearJobPoll()
  jobPollTimer = window.setTimeout(() => {
    jobPollTimer = null
    if (isJobActive.value) void load(currentVersion.value, { silent: true })
  }, 1500)
}

async function handleCancelJob(): Promise<void> {
  if (!isJobActive.value || jobCancelling.value) return
  jobCancelling.value = true
  try {
    const res = await cancelScreening(applicationId.value, currentVersion.value)
    decisionNotice.value =
      res.status === 'cancelled' ? '任务已取消。' : '已请求取消，等待当前步骤安全退出…'
    await load(currentVersion.value, { silent: true })
  } catch (err) {
    decisionError.value = errorMessage(err, '取消任务失败，请稍后重试。')
  } finally {
    jobCancelling.value = false
  }
}

function refresh(): void {
  void load(currentVersion.value, { silent: true })
}

function goVersion(value: string | number): void {
  const next = Number(value)
  if (!Number.isFinite(next) || next === currentVersion.value) return
  decisionNotice.value = ''
  decisionError.value = ''
  activeDecision.value = ''
  void router.replace({
    path: route.path,
    query: { ...route.query, run_version: String(next) },
  })
}

function chooseDecision(kind: DecisionKind): void {
  if (!isActionable.value || submitting.value) return
  activeDecision.value = kind
  decisionError.value = ''
  decisionNotice.value = ''
}

function cancelDecision(): void {
  activeDecision.value = ''
  decisionError.value = ''
  decisionReason.value = ''
}

async function handleSubmitDecision(): Promise<void> {
  if (!isActionable.value || !activeDecision.value || submitting.value) return
  const decision = activeDecision.value
  const reason = decisionReason.value.trim()
  if (!reason) {
    decisionError.value = `「${decision}」必须填写非空理由后才能提交。`
    return
  }
  submitting.value = true
  decisionError.value = ''
  decisionNotice.value = ''
  try {
    await submitDecision({
      application_id: applicationId.value,
      run_version: currentVersion.value,
      decision,
      reason,
      rerun_from: decision === '驳回' ? rerunFrom.value : undefined,
      operator: 'hr',
    })
    activeDecision.value = ''
    decisionReason.value = ''
    const currentV = currentVersion.value
    if (decision === '待定') {
      ElMessage.success('已记录「待定」：流程保持待 HR 决策，可稍后再次决策。')
      decisionNotice.value = '已记录待定，流程保持挂起；可在同一版本再次提交决策。'
      await load(currentV, { silent: true })
    } else if (decision === '驳回') {
      const nextVersion = currentV + 1
      ElMessage.success(`已提交驳回 v${currentV}，正在后台重跑并生成新版本 v${nextVersion}…`)
      decisionNotice.value = `已提交驳回 v${currentV}；后台任务处理中，完成后将自动切换到新版本 v${nextVersion}。`
      await load(currentV, { silent: true })
      const finished = await waitForScreeningJob(applicationId.value, currentV, { intervalMs: 800 })
      if (finished && (finished.status === 'error' || finished.status === 'cancelled')) {
        ElMessage.error('驳回后台任务未成功完成，请查看任务状态后重试。')
        await load(currentV, { silent: true })
        return
      }
      ElMessage.success(`已驳回 v${currentV}，已生成新版本 v${nextVersion} 并等待复核。`)
      decisionNotice.value = `已驳回 v${currentV} 并生成新版本 v${nextVersion}；当前查看新版本，原版本保留为只读历史。`
      currentVersion.value = nextVersion
      await router.replace({ path: route.path, query: { ...route.query, run_version: String(nextVersion) } })
      await load(nextVersion, { silent: true })
    } else {
      ElMessage.success(`已提交 HR 决策「${decision}」，后台正在生成题单并完成收尾…`)
      decisionNotice.value = `已提交终局决策「${decision}」，后台任务处理中；完成后页面会自动刷新。`
      await load(currentV, { silent: true })
    }
  } catch (err) {
    if (err instanceof ApiClientError) {
      if (err.code === 'INVALID_DECISION') {
        decisionError.value = `请填写非空决策理由（所有 HR 决策均需理由）：${err.message}`
      } else if (err.code === 'SCREENING_NOT_ACTIONABLE') {
        const message =
          '当前运行不在 HR 决策节点（可能已终局或硬门槛未通过），已刷新最新状态。'
        decisionError.value = message
        ElMessage.error(message)
        await load(currentVersion.value, { silent: true })
      } else if (err.code === 'RUN_READ_ONLY') {
        const message =
          '该版本为只读历史版本，请切换到当前版本后再提交决策。'
        decisionError.value = message
        ElMessage.error(message)
        await load(currentVersion.value, { silent: true })
      } else {
        decisionError.value = err.message || '提交 HR 决策失败，请稍后重试。'
      }
    } else {
      decisionError.value = errorMessage(err, '提交 HR 决策失败，请稍后重试。')
    }
  } finally {
    submitting.value = false
  }
}

function goQuestionSet(): void {
  void router.push({
    path: `/question-sets/${encodeURIComponent(applicationId.value)}`,
    query: { run_version: String(currentVersion.value) },
  })
}

function goReports(): void {
  void router.push('/reports')
}

watch(
  () => route.query.run_version,
  (value) => {
    const parsed = parseVersion(value)
    if (parsed !== null && parsed !== currentVersion.value) {
      void load(parsed)
    }
  },
)

watch(
  () => route.params.applicationId,
  () => {
    void load()
  },
)

onMounted(() => {
  void load()
})

onBeforeUnmount(() => {
  clearJobPoll()
})
</script>

<template>
  <div class="page report-detail-page" data-testid="report-detail-page">
    <div class="back-row">
      <el-button text :icon="ArrowLeft" data-testid="report-back" @click="goReports">返回匹配报告列表</el-button>
    </div>

    <StatePanel v-if="loading" variant="loading" title="正在加载匹配报告与证据" :loading-rows="7" />

    <StatePanel
      v-else-if="notFound"
      variant="empty"
      title="没有找到该申请的筛选运行"
      :description="`申请 ${applicationId} 不存在或尚未创建筛选，请返回排行页上传简历或检查申请编号。`"
    >
      <el-button type="primary" @click="goReports">返回匹配报告列表</el-button>
    </StatePanel>

    <section
      v-else-if="!report && isHardGateBlocked"
      class="card hard-gate-blocked"
      data-testid="report-hard-gate-blocked"
      role="status"
    >
      <p class="eyebrow">硬门槛拦截 · 无匹配报告</p>
      <h2 class="blocked-title">本运行未通过硬门槛，不进入 11 维评分与 HR 决策</h2>
      <p class="blocked-desc">
        当前版本状态为「{{ statusText }}」。硬门槛在规则层直接给出结论，因此不会生成匹配报告，
        也不提供通过 / 待定 / 驳回 / 淘汰按钮；如需人工复核学历等门槛条件，请查看筛选运行详情或重新配置岗位要求后再发起筛选。
      </p>
      <el-button type="primary" @click="goReports">返回匹配报告列表</el-button>
    </section>

    <section
      v-else-if="!report && view && (isJobActive || isJobCancelled)"
      class="card job-status-card"
      data-testid="report-job-status"
      role="status"
    >
      <p class="eyebrow">{{ isJobActive ? '异步任务进行中' : '任务已取消' }}</p>
      <h2 class="blocked-title">
        {{ isJobActive ? 'AI 正在后台处理本次申请' : '本次后台任务已取消' }}
      </h2>
      <p class="blocked-desc" data-testid="report-job-stage">
        状态：{{ statusText }} · 阶段：{{ jobStageText }}
        <template v-if="jobErrorSummary"> · {{ jobErrorSummary }}</template>
      </p>
      <el-progress
        v-if="jobProgressPercent !== null && isJobActive"
        :percentage="jobProgressPercent"
        data-testid="report-job-progress"
      />
      <p v-if="isJobActive" class="blocked-desc">
        页面每 1.5 秒自动刷新阶段与结果；关闭或刷新页面不会丢失任务，重新打开会继续显示真实进度。
      </p>
      <p v-else class="blocked-desc">
        取消后未写入新的 HR 决策；如需继续，请在候选人列表重新发起筛选。
      </p>
      <div class="job-status-actions">
        <el-button
          v-if="isJobActive"
          type="danger"
          plain
          :loading="jobCancelling"
          data-testid="cancel-screening-job"
          @click="handleCancelJob"
        >
          取消任务
        </el-button>
        <el-button :icon="Refresh" data-testid="refresh-job-status" @click="refresh">刷新状态</el-button>
        <el-button data-testid="job-status-back" @click="goReports">返回匹配报告列表</el-button>
      </div>
    </section>

    <StatePanel v-else-if="error" variant="error" title="匹配报告加载失败" :description="error">
      <el-button :icon="Refresh" @click="refresh">重新加载</el-button>
    </StatePanel>

    <template v-else-if="report && view">
      <PageHeader
        eyebrow="决策依据 · 匹配报告详情"
        :title="`${applicationId} 匹配报告`"
        description="逐维核验 11 项评分、引用证据与硬门槛结论；确认无误后在右侧提交 HR 决策。"
      >
        <template #actions>
          <div class="version-switch">
            <label for="report-version-select" class="version-label">运行版本</label>
            <select
              id="report-version-select"
              class="native-select version-select"
              data-testid="report-version-select"
              :value="String(currentVersion)"
              @change="goVersion(($event.target as HTMLSelectElement).value)"
            >
              <option v-for="row in versionOptions" :key="row.run_version" :value="String(row.run_version)">
                v{{ row.run_version }}
                {{ Number(row.run_version) === activeRunVersion ? '· 当前版本' : '· 历史版本' }}
                · {{ runStatusLabel(row.status) }}
              </option>
            </select>
          </div>
          <el-button :icon="Refresh" :loading="loading" data-testid="refresh-report" @click="refresh">
            刷新
          </el-button>
          <el-button type="primary" :icon="DocumentAdd" data-testid="report-go-question-set" @click="goQuestionSet">
            查看题单
          </el-button>
        </template>
      </PageHeader>

      <div
        v-if="isJobActive"
        class="notice-banner is-warning"
        role="status"
        data-testid="report-job-running-banner"
      >
        <el-icon><Refresh /></el-icon>
        <span>后台任务处理中（{{ statusText }} · {{ jobStageText }}），完成后自动刷新；期间不可重复提交决策。</span>
        <el-button
          size="small"
          type="danger"
          plain
          :loading="jobCancelling"
          data-testid="cancel-screening-job-inline"
          @click="handleCancelJob"
        >
          取消任务
        </el-button>
      </div>

      <div v-if="decisionNotice" class="notice-banner is-success" role="status" data-testid="decision-notice">
        <el-icon><CircleCheck /></el-icon>
        <span>{{ decisionNotice }}</span>
      </div>

      <div v-if="isHistorical" class="notice-banner is-warning" role="status" data-testid="historical-banner">
        <el-icon><WarningFilled /></el-icon>
        <span>
          当前查看的是历史版本 v{{ currentVersion }}（只读）；该申请当前版本为 v{{ activeRunVersion }}。
        </span>
        <el-button
          size="small"
          type="primary"
          plain
          data-testid="go-active-version"
          @click="goVersion(activeRunVersion ?? currentVersion)"
        >
          查看当前版本 v{{ activeRunVersion }}
        </el-button>
      </div>

      <!-- 顶部总览 -->
      <section class="card hero-card" aria-label="匹配结论总览">
        <div class="hero-score">
          <ScoreRing
            :value="report.total ?? null"
            :max="100"
            :size="138"
            :stroke="11"
            :tone="ringTone()"
            label="总分"
            data-testid="report-total-ring"
          />
          <p v-if="typeof report.total === 'number'" class="hero-score-note">
            基础分 {{ report.base_100 ?? '—' }}
            <template v-if="report.education_bonus?.points"> + 学历加分 {{ report.education_bonus.points }}</template>
          </p>
          <p v-else class="hero-score-note">核心维证据不足，总分留空</p>
        </div>

        <div class="hero-main">
          <div class="hero-title-row">
            <h2 class="hero-title">{{ jobTitle }}</h2>
            <span class="version-chip" data-testid="report-version">v{{ currentVersion }}</span>
            <StatusPill :status="view.status" :label="statusText" data-testid="report-status" />
            <StatusPill
              v-if="report.decision_suggestion"
              :status="report.decision_suggestion"
              :label="`决策建议：${report.decision_suggestion}`"
              data-testid="report-suggestion"
            />
          </div>
          <p class="hero-sub">
            申请编号 <span class="mono">{{ applicationId }}</span>
            · 简历文档 <span class="mono">{{ report.resume_doc_id || '—' }}</span>
            <el-button
              v-if="reportResumeDocId"
              size="small"
              text
              type="primary"
              :icon="View"
              class="hero-resume-btn"
              data-testid="open-resume-btn"
              @click="openResume()"
            >
              查看原简历
            </el-button>
          </p>
          <div class="hero-pills">
            <StatusPill
              :status="gateTone() === 'success' ? '通过' : gateTone() === 'warning' ? '待定' : gateTone() === 'danger' ? '淘汰' : ''"
              :label="gateLabel()"
              data-testid="report-gate-pill"
            />
            <span v-if="report.reflection?.triggered" class="mini-tag">蓝军复核已触发</span>
            <span v-if="report.education_bonus?.points" class="mini-tag is-violet">
              学历加分 +{{ report.education_bonus.points }}
            </span>
            <span class="mini-tag">{{ report.mode === 'real' ? '真实 LLM' : 'Mock 演示数据' }}</span>
            <span v-if="isHardGateBlocked" class="mini-tag is-danger">硬门槛阻断，无 HR 决策</span>
          </div>
          <dl class="meta-grid">
            <div class="meta-item">
              <dt>评分状态</dt>
              <dd>{{ scoreStatusLabel() }}</dd>
            </div>
            <div class="meta-item">
              <dt>简历文档</dt>
              <dd class="mono">{{ report.resume_doc_id || '—' }}</dd>
            </div>
            <div class="meta-item">
              <dt>Prompt 版本</dt>
              <dd class="mono">{{ report.prompt_version || '—' }}</dd>
            </div>
            <div class="meta-item">
              <dt>模型</dt>
              <dd class="mono">{{ report.model || '—' }}</dd>
            </div>
            <div class="meta-item">
              <dt>生成时间</dt>
              <dd>{{ formatDate(report.created_at) }}</dd>
            </div>
            <div class="meta-item">
              <dt>Prompt 哈希</dt>
              <dd class="mono" :title="report.prompt_hash || ''">{{ shortHash(report.prompt_hash) }}</dd>
            </div>
          </dl>
        </div>
      </section>

      <div class="detail-grid">
        <!-- 左列：维度拆解 / 蓝军 / 证据 / 决策历史 -->
        <div class="detail-main">
          <section class="card dimensions-card" aria-labelledby="dimensions-title">
            <div class="card-header">
              <div>
                <h2 id="dimensions-title" class="card-title">11 维评分拆解与证据</h2>
                <p class="card-subtitle">
                  核心维证据不足时总分留空；可选维未举证记 0 并打 Flag；所有引用均由后端校验为简历原文子串。
                </p>
              </div>
              <div class="dim-legend">
                <span class="legend-dot is-good"></span>≥7 分
                <span class="legend-dot is-warn"></span>4–7 分
                <span class="legend-dot is-bad"></span>&lt;4 分
                <span class="legend-dot is-muted"></span>未评分
              </div>
            </div>

            <ul class="dimension-list" data-testid="dimension-list">
              <li
                v-for="dim in report.dimensions"
                :key="dim.id"
                class="dimension-item"
                :data-testid="`dimension-${dim.id}`"
              >
                <div class="dim-head">
                  <div class="dim-name-block">
                    <span class="dim-id mono">{{ dim.id }}</span>
                    <span class="dim-name">{{ dim.name }}</span>
                    <span v-if="dim.core === false" class="mini-tag">可选维</span>
                    <span v-else class="mini-tag is-core">核心维</span>
                    <span class="mini-tag">权重 {{ formatWeight(dim.weight) }}</span>
                  </div>
                  <div class="dim-score-block">
                    <span class="dim-score" :class="dimBarTone(dim)">{{ dimScoreText(dim) }}</span>
                    <span class="dim-status" :class="dimStatusTone(dim)" :data-testid="`dimension-status-${dim.id}`">
                      {{ dimStatusLabel(dim) }}
                    </span>
                  </div>
                </div>

                <div class="dim-bar" aria-hidden="true">
                  <div class="dim-bar-fill" :class="dimBarTone(dim)" :style="{ width: dimBarWidth(dim) }"></div>
                </div>

                <div class="dim-meta">
                  <span>置信度 <strong>{{ formatConfidence(dim.confidence) }}</strong></span>
                  <span v-if="dim.gap" class="dim-gap">缺口：{{ dim.gap }}</span>
                  <span v-else class="muted">无显式缺口</span>
                </div>

                <div v-if="dim.quote" class="dim-quote">
                  <p class="dim-quote-label">证据引用</p>
                  <p class="dim-quote-text">{{ dim.quote }}</p>
                  <div class="dim-quote-actions">
                    <el-button
                      size="small"
                      text
                      type="primary"
                      :icon="View"
                      :data-testid="`dimension-evidence-${dim.id}`"
                      @click="openEvidenceFromDimension(dim)"
                    >
                      查看原文证据
                    </el-button>
                    <span v-if="dim.span?.evidence_id" class="mono muted evidence-id">
                      {{ shortHash(dim.span.evidence_id) }}
                    </span>
                  </div>
                </div>
                <p v-else class="dim-no-quote muted">该维度暂无可用引用（不伪造证据）。</p>
              </li>
            </ul>
          </section>

          <section class="card reflection-card" aria-labelledby="reflection-title">
            <div class="card-header">
              <div>
                <h2 id="reflection-title" class="card-title">蓝军复核</h2>
                <p class="card-subtitle">
                  独立复评视图用于交叉核验初始打分分歧；复核结论与差异明细随报告留痕。
                </p>
              </div>
              <div class="pill-row">
                <StatusPill
                  :status="report.reflection?.triggered ? '待定' : '通过'"
                  :label="report.reflection?.triggered ? '已触发复核' : '未触发复核'"
                  size="sm"
                  data-testid="reflection-triggered"
                />
                <StatusPill
                  v-if="report.reflection?.triggered"
                  :status="report.reflection?.resolved ? '通过' : '淘汰'"
                  :label="report.reflection?.resolved ? '分歧已收敛' : '分歧未收敛'"
                  size="sm"
                  data-testid="reflection-resolved"
                />
              </div>
            </div>

            <div class="reflection-summary">
              <div class="reflection-metric">
                <span class="metric-label">平均分歧</span>
                <span class="metric-value">{{ report.reflection?.mean_gap ?? '—' }}</span>
              </div>
              <div class="reflection-metric">
                <span class="metric-label">最大单维分歧</span>
                <span class="metric-value">{{ report.reflection?.max_dim_gap ?? '—' }}</span>
              </div>
              <div class="reflection-metric">
                <span class="metric-label">复评发生变更</span>
                <span class="metric-value">{{ reflectionChangedCount }} 维</span>
              </div>
              <div class="reflection-metric">
                <span class="metric-label">说明</span>
                <span class="metric-note">{{ report.reflection?.note || '—' }}</span>
              </div>
            </div>

            <div v-if="reflectionRows.length" class="table-scroll">
              <table class="diff-table" data-testid="reflection-table">
                <thead>
                  <tr>
                    <th scope="col">维度</th>
                    <th scope="col">初始评分</th>
                    <th scope="col">蓝军复评</th>
                    <th scope="col">变化</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in reflectionRows" :key="row.id" :class="{ 'is-changed': row.changed }">
                    <td>
                      <span class="mono">{{ row.id }}</span> {{ row.name }}
                    </td>
                    <td class="num">{{ row.initial ?? '—' }}</td>
                    <td class="num">{{ row.review ?? '—' }}</td>
                    <td>
                      <span v-if="row.changed" class="change-chip">
                        {{ Number(row.review) > Number(row.initial) ? '+' : '' }}{{ (Number(row.review) - Number(row.initial)).toFixed(1) }}
                      </span>
                      <span v-else class="muted">一致</span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p v-else class="muted reflection-empty">
              {{ report.reflection?.triggered ? '暂无复评明细。' : '未触发蓝军复核：初始评分与复审分歧未超过阈值，无需二次复核。' }}
            </p>
          </section>

          <section class="card evidence-list-card" aria-labelledby="evidence-list-title">
            <div class="card-header">
              <div>
                <h2 id="evidence-list-title" class="card-title">证据引用清单</h2>
                <p class="card-subtitle">
                  共 {{ evidenceEntries.length }} 条引用，全部来自简历原文并由后端校验定位；点击任意条目查看高亮引用与字符区间。
                </p>
              </div>
            </div>
            <div v-if="evidenceEntries.length" class="evidence-chip-list" data-testid="evidence-chip-list">
              <button
                v-for="entry in evidenceEntries"
                :key="entry.key"
                type="button"
                class="evidence-chip"
                @click="openEvidenceFromEntry(entry)"
              >
                <span class="evidence-chip-kind">{{ entry.kind }}</span>
                <span>{{ entry.label }}</span>
              </button>
            </div>
            <p v-else class="muted">本报告暂无可展示的证据引用。</p>
          </section>

          <section class="card decision-history-card" aria-labelledby="decision-history-title">
            <div class="card-header">
              <div>
                <h2 id="decision-history-title" class="card-title">HR 决策历史</h2>
                <p class="card-subtitle">
                  所有版本的 HR 决策按时间倒序展示；待定会保留在历史中，驳回会生成新版本并记录重跑起点。
                </p>
              </div>
              <span class="muted count-text">共 {{ sortedDecisions.length }} 条</span>
            </div>
            <ol v-if="sortedDecisions.length" class="decision-timeline" data-testid="decision-history">
              <li v-for="(item, index) in sortedDecisions" :key="item.decision_id || index" class="timeline-item">
                <div class="timeline-head">
                  <StatusPill :status="item.decision" :label="item.decision" size="sm" />
                  <span class="version-chip">v{{ item.run_version ?? '—' }}</span>
                  <span class="muted timeline-time">{{ formatDate(item.created_at) }}</span>
                  <span class="muted">操作人：{{ item.operator || 'hr' }}</span>
                </div>
                <p class="timeline-reason">{{ item.reason || '（无理由记录）' }}</p>
                <div class="timeline-meta">
                  <span v-if="item.rerun_from" class="mini-tag">触发重跑：{{ item.rerun_from }}</span>
                  <span v-if="item.rerun_count !== undefined" class="mini-tag">重跑次数：{{ item.rerun_count }}</span>
                  <span v-if="item.decision_id" class="mono muted">{{ shortHash(item.decision_id) }}</span>
                </div>
              </li>
            </ol>
            <StatePanel
              v-else
              variant="info"
              compact
              title="尚无 HR 决策记录"
              description="在右侧提交通过 / 待定 / 驳回 / 淘汰后，记录会出现在这里并写入后端 HR 决策历史（hr_decisions）。"
            />
          </section>
        </div>

        <!-- 右列：HR 决策 / 硬门槛 / Flag -->
        <aside class="detail-side">
          <section class="card decision-card" aria-labelledby="decision-title">
            <div class="card-header">
              <div>
                <h2 id="decision-title" class="card-title">HR 决策</h2>
                <p class="card-subtitle">四种决策均需填写非空理由；记录写入后端 HR 决策历史（hr_decisions）。</p>
              </div>
              <StatusPill :status="view.status" :label="statusText" size="sm" />
            </div>

            <div
              v-if="isActionable && pendingRounds > 0"
              class="pending-banner"
              data-testid="pending-rounds-banner"
            >
              本版本已提交「待定」{{ pendingRounds }} 次，流程仍处于待 HR 决策，可继续选择终局或再次待定。
            </div>

            <!-- 409 等提交失败提示移到表单之外：刷新后表单可能卸载，提示仍需保持可见。 -->
            <p
              v-if="decisionError"
              class="form-error decision-error-persist"
              role="alert"
              aria-live="assertive"
              data-testid="decision-error"
            >
              {{ decisionError }}
            </p>

            <template v-if="isActionable">
              <div class="decision-options" role="group" aria-label="选择 HR 决策">
                <button
                  v-for="opt in DECISION_OPTIONS"
                  :key="opt.value"
                  type="button"
                  class="decision-option"
                  :class="[`tone-${opt.tone}`, { 'is-active': activeDecision === opt.value }]"
                  :aria-pressed="activeDecision === opt.value"
                  :disabled="submitting"
                  :data-testid="`decision-option-${opt.value}`"
                  @click="chooseDecision(opt.value)"
                >
                  <span class="option-title">{{ opt.label }}</span>
                  <span class="option-hint">{{ opt.hint }}</span>
                </button>
              </div>

              <form
                v-if="activeDecision"
                class="decision-form"
                data-testid="decision-form"
                @submit.prevent="handleSubmitDecision"
              >
                <div class="form-title-row">
                  <h3 class="form-title">确认「{{ activeDecision }}」</h3>
                  <el-button text size="small" :icon="CircleClose" :disabled="submitting" @click="cancelDecision">
                    取消选择
                  </el-button>
                </div>

                <div v-if="activeDecision === '驳回'" class="field">
                  <label for="rerun-from-select" class="field-label">重跑起点</label>
                  <select
                    id="rerun-from-select"
                    v-model="rerunFrom"
                    class="native-select"
                    data-testid="rerun-from-select"
                    :disabled="submitting"
                  >
                    <option v-for="opt in RERUN_OPTIONS" :key="opt.value" :value="opt.value">
                      {{ opt.label }}
                    </option>
                  </select>
                  <span class="field-hint">驳回后会生成新版本并重跑；当前版本保留为只读历史。</span>
                </div>

                <div class="field">
                  <label for="decision-reason" class="field-label">
                    决策理由 <span class="required">*</span>
                  </label>
                  <textarea
                    id="decision-reason"
                    v-model="decisionReason"
                    class="reason-textarea"
                    rows="4"
                    maxlength="500"
                    :placeholder="decisionPlaceholder"
                    :disabled="submitting"
                    data-testid="decision-reason"
                  ></textarea>
                  <div class="reason-foot">
                    <span class="field-hint">理由不能为空或仅空白；请写明可核对的依据。</span>
                    <span class="muted">{{ decisionReason.length }}/500</span>
                  </div>
                </div>

                <el-button
                  type="primary"
                  native-type="submit"
                  :loading="submitting"
                  :disabled="!decisionReason.trim()"
                  class="submit-decision-btn"
                  data-testid="submit-decision-btn"
                >
                  确认{{ activeDecision === '驳回' ? '驳回并重跑' : activeDecision }}
                </el-button>
              </form>

              <p v-else class="muted decision-tip">请选择一项 HR 决策，填写理由后提交。</p>
            </template>

            <StatePanel
              v-else
              variant="info"
              compact
              :title="isHardGateBlocked ? '该运行不进入 HR 决策' : '当前不可提交 HR 决策'"
              :description="nonActionableReason"
            >
              <el-button
                v-if="isHistorical && activeRunVersion"
                type="primary"
                size="small"
                @click="goVersion(activeRunVersion)"
              >
                切换到当前版本 v{{ activeRunVersion }}
              </el-button>
            </StatePanel>
          </section>

          <section class="card gate-card" aria-labelledby="gate-title">
            <div class="card-header">
              <div>
                <h2 id="gate-title" class="card-title">硬门槛与学历加分</h2>
                <p class="card-subtitle">硬门槛由后端按岗位最低要求确定性判定，不参与 11 维加权总分。</p>
              </div>
              <StatusPill
                :status="gateTone() === 'success' ? '通过' : gateTone() === 'warning' ? '待定' : gateTone() === 'danger' ? '淘汰' : ''"
                :label="gateLabel()"
                size="sm"
              />
            </div>

            <dl class="gate-grid">
              <div class="gate-row">
                <dt>岗位最低学历</dt>
                <dd>{{ degreeLabel(report.hard_gate?.required) || '—' }}</dd>
              </div>
              <div class="gate-row">
                <dt>候选人学历</dt>
                <dd>{{ degreeLabel(report.hard_gate?.actual) || '—' }}</dd>
              </div>
              <div class="gate-row gate-reason">
                <dt>判定说明</dt>
                <dd>{{ report.hard_gate?.reason || '—' }}</dd>
              </div>
            </dl>

            <div v-if="report.hard_gate?.span?.quote" class="gate-quote">
              <p class="dim-quote-label">学历证据引用</p>
              <p class="dim-quote-text">{{ report.hard_gate.span.quote }}</p>
              <el-button size="small" text type="primary" :icon="View" data-testid="gate-evidence-btn" @click="openEvidenceFromGate">
                查看原文证据
              </el-button>
            </div>

            <div class="edu-bonus">
              <div class="edu-bonus-head">
                <span class="field-label">学历加分</span>
                <span v-if="report.education_bonus?.points" class="bonus-points">
                  +{{ report.education_bonus.points }} 分
                </span>
                <span v-else class="muted">无加分</span>
              </div>
              <p v-if="report.education_bonus?.level" class="muted edu-level">
                加分档位：{{ report.education_bonus.level }}
              </p>
              <p v-if="report.education_bonus?.evidence" class="edu-evidence">
                {{ report.education_bonus.evidence }}
              </p>
            </div>
          </section>

          <section class="card flags-card" aria-labelledby="flags-title">
            <div class="card-header">
              <div>
                <h2 id="flags-title" class="card-title">Flag 与注入信号</h2>
                <p class="card-subtitle">降级/复核标记与提示词注入检测结果随报告留痕，便于人工复核。</p>
              </div>
            </div>

            <div v-if="report.injection_hits?.length" class="injection-alert" role="alert" data-testid="injection-alert">
              <div class="injection-head">
                <el-icon><WarningFilled /></el-icon>
                <span>检测到提示词注入信号 ×{{ report.injection_hits.length }}</span>
              </div>
              <p class="injection-note">命中内容已作为不可信数据隔离，仅用于标记与人工复核，不参与指令执行。</p>
              <ul class="injection-list">
                <li v-for="(hit, idx) in report.injection_hits" :key="idx" class="mono">{{ injectionSummary(hit) }}</li>
              </ul>
            </div>
            <p v-else class="muted injection-empty" data-testid="injection-empty">
              未检测到提示词注入信号。
            </p>

            <div v-if="report.flags?.length" class="flag-block">
              <p class="field-label">降级 / 复核标记（{{ report.flags.length }}）</p>
              <div class="flag-grid" data-testid="report-flags">
                <el-tooltip v-for="flag in report.flags" :key="flag" :content="flag" placement="top">
                  <span class="flag-chip">{{ flagLabel(flag) }}</span>
                </el-tooltip>
              </div>
            </div>
            <p v-else class="muted">未触发任何降级或复核标记。</p>

            <div class="prompt-meta">
              <p class="field-label">生成元数据</p>
              <dl class="meta-list">
                <div>
                  <dt>Prompt 哈希</dt>
                  <dd class="mono" :title="report.prompt_hash || ''">{{ shortHash(report.prompt_hash) }}</dd>
                </div>
                <div>
                  <dt>配置快照</dt>
                  <dd class="mono" :title="configHash()">{{ shortHash(configHash()) }}</dd>
                </div>
                <div>
                  <dt>运行模式</dt>
                  <dd>{{ report.mode === 'real' ? '真实 LLM' : 'Mock 演示（非真实模型质量）' }}</dd>
                </div>
                <div>
                  <dt>证据引用数</dt>
                  <dd>{{ report.evidence_refs?.length || 0 }}</dd>
                </div>
              </dl>
            </div>
          </section>
        </aside>
      </div>

      <!-- 原文证据抽屉：高亮引用 + 字符区间 -->
      <el-drawer
        v-model="evidenceOpen"
        :title="evidenceTitle"
        size="480px"
        direction="rtl"
        data-testid="evidence-drawer"
      >
        <div class="evidence-drawer-body">
          <div class="drawer-meta-row">
            <span class="mini-tag">{{ evidenceKind || '证据' }}</span>
            <span v-if="evidenceSpan?.doc_id" class="mono muted">{{ evidenceSpan.doc_id }}</span>
          </div>

          <template v-if="evidenceQuote">
            <p class="drawer-label">简历原文引用（高亮片段）</p>
            <blockquote class="evidence-blockquote" data-testid="evidence-quote">
              <mark class="evidence-mark">{{ evidenceQuote }}</mark>
            </blockquote>
            <p class="drawer-hint">
              高亮文本为后端校验后的简历原文子串；点击下方按钮可查看完整原简历，并在全文中定位该片段。
            </p>
          </template>
          <p v-else class="muted">该引用仅包含证据标识，暂无可见原文片段。</p>

          <el-button
            v-if="evidenceSpan?.doc_id || reportResumeDocId"
            size="small"
            type="primary"
            plain
            :icon="DocumentAdd"
            data-testid="evidence-open-resume"
            @click="openResume(evidenceSpan)"
          >
            查看完整原简历（定位到此处）
          </el-button>

          <dl class="drawer-meta">
            <div>
              <dt>证据编号</dt>
              <dd class="mono">{{ evidenceSpan?.evidence_id || '—' }}</dd>
            </div>
            <div>
              <dt>文档编号</dt>
              <dd class="mono">{{ evidenceSpan?.doc_id || '—' }}</dd>
            </div>
            <div>
              <dt>字段定位</dt>
              <dd class="mono">{{ evidenceSpan?.field || '—' }}</dd>
            </div>
            <div>
              <dt>字符区间</dt>
              <dd class="mono" data-testid="evidence-offset">{{ evidenceLine || '—' }}</dd>
            </div>
            <div>
              <dt>原文哈希（sha256）</dt>
              <dd class="mono" :title="evidenceSpan?.sha256 || ''">{{ shortHash(evidenceSpan?.sha256) }}</dd>
            </div>
          </dl>

          <p class="drawer-foot muted">
            证据链口径：每条评分引用必须能在候选人简历原文中按字符偏移定位；伪造或空引用会由后端降级为「未充分考察」，不会产生虚假分数。
          </p>
        </div>
      </el-drawer>

      <!-- 原简历抽屉：HR 在报告中核对完整简历（解析全文 + 证据片段定位高亮 + 原始文件） -->
      <el-drawer
        v-model="resumeOpen"
        :title="resumeTitle"
        size="720px"
        direction="rtl"
        data-testid="resume-drawer"
      >
        <div class="evidence-drawer-body" data-testid="resume-body">
          <div class="drawer-meta-row">
            <span class="mini-tag">原简历</span>
            <span class="mono muted">{{ resumeDocId }}</span>
            <a
              v-if="resumeRawAvailable"
              class="resume-file-link"
              :href="resumeFileHref"
              target="_blank"
              rel="noopener"
              data-testid="resume-file-link"
            >
              打开 / 下载原始文件
            </a>
            <span v-else-if="!resumeLoading && !resumeError" class="muted resume-raw-missing">
              原始文件不可用，仅展示解析文本
            </span>
          </div>
          <p v-if="resumeDocument" class="drawer-label" data-testid="resume-meta">
            文件：{{ resumeDocument.filename || '—' }}（{{ resumeMetaLine }}）
          </p>
          <p v-if="resumeLoading" class="muted" data-testid="resume-loading">正在加载原简历…</p>
          <p v-else-if="resumeError" class="resume-error" role="alert" data-testid="resume-error">
            {{ resumeError }}
          </p>
          <pre v-else ref="resumeTextEl" class="resume-text" data-testid="resume-text"><template v-for="(seg, idx) in resumeSegments" :key="idx"><mark v-if="seg.mark" class="evidence-mark resume-highlight">{{ seg.text }}</mark><template v-else>{{ seg.text }}</template></template></pre>
        </div>
      </el-drawer>
    </template>
  </div>
</template>

<style scoped>
.back-row {
  margin-bottom: -8px;
}

.card-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-4);
  margin-bottom: var(--space-4);
}

.pill-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.version-switch {
  display: flex;
  align-items: center;
  gap: 8px;
}

.version-label {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-muted);
  white-space: nowrap;
}

.native-select {
  width: 100%;
  height: 34px;
  padding: 0 10px;
  border: 1px solid var(--c-border-strong);
  border-radius: var(--radius-sm);
  background: var(--c-surface);
  color: var(--c-text);
  font-size: var(--text-sm);
}

.version-select {
  width: auto;
  min-width: 190px;
  height: 32px;
}

.native-select:focus {
  outline: 2px solid var(--c-primary);
  outline-offset: 1px;
}

.notice-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  border-radius: var(--radius-md);
  font-size: var(--text-sm);
  flex-wrap: wrap;
}

.notice-banner.is-success {
  background: var(--c-success-soft);
  border: 1px solid rgba(5, 150, 105, 0.25);
  color: var(--c-success);
}

.notice-banner.is-warning {
  background: var(--c-warning-soft);
  border: 1px solid var(--c-warning-border);
  color: var(--c-warning);
}

.hero-card {
  display: flex;
  gap: var(--space-6);
  align-items: center;
}

.hero-score {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  flex: none;
  min-width: 168px;
}

.hero-score-note {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  text-align: center;
}

.hero-main {
  flex: 1;
  min-width: 0;
}

.hero-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.hero-title {
  margin: 0;
  font-size: var(--text-xl);
  font-weight: 800;
  color: var(--c-text);
}

.hero-sub {
  margin: 6px 0 10px;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.hero-pills {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: var(--space-4);
}

.mini-tag {
  display: inline-block;
  padding: 2px 7px;
  border-radius: var(--radius-xs);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
  color: var(--c-text-secondary);
  font-size: 11px;
  white-space: nowrap;
}

.mini-tag.is-core {
  background: var(--c-primary-soft);
  border-color: var(--c-primary-border);
  color: var(--c-primary-strong);
}

.mini-tag.is-violet {
  background: #f5f3ff;
  border-color: #ddd6fe;
  color: #6d28d9;
}

.mini-tag.is-danger {
  background: var(--c-danger-soft);
  border-color: var(--c-danger-border);
  color: var(--c-danger);
}

.meta-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px 18px;
  margin: 0;
}

.meta-item {
  min-width: 0;
}

.meta-item dt {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  margin-bottom: 2px;
}

.meta-item dd {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--c-text);
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.version-chip {
  display: inline-block;
  padding: 0 7px;
  border-radius: var(--radius-pill);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--c-text-secondary);
}

.detail-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.75fr) minmax(310px, 1fr);
  gap: var(--space-5);
  align-items: start;
}

.detail-main,
.detail-side {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  min-width: 0;
}

.dim-legend {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
  font-size: 11px;
  color: var(--c-text-muted);
  white-space: nowrap;
}

.legend-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  margin-left: 6px;
}

.legend-dot.is-good {
  background: #10b981;
}
.legend-dot.is-warn {
  background: #f59e0b;
}
.legend-dot.is-bad {
  background: #ef4444;
}
.legend-dot.is-muted {
  background: #cbd5e1;
}

.dimension-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.dimension-item {
  padding: var(--space-4);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface-soft);
}

.dim-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: var(--space-3);
}

.dim-name-block {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
}

.dim-id {
  font-weight: 700;
  color: var(--c-primary-strong);
  font-size: var(--text-sm);
}

.dim-name {
  font-weight: 700;
  color: var(--c-text);
  font-size: var(--text-md);
}

.dim-score-block {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex: none;
}

.dim-score {
  font-size: var(--text-xl);
  font-weight: 800;
  font-variant-numeric: tabular-nums;
}

.dim-score.is-good {
  color: #059669;
}
.dim-score.is-warn {
  color: #b45309;
}
.dim-score.is-bad {
  color: #dc2626;
}
.dim-score.is-muted {
  color: var(--c-text-muted);
}

.dim-status {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 7px;
  border-radius: var(--radius-xs);
}

.dim-status.is-good {
  background: var(--c-success-soft);
  color: var(--c-success);
}
.dim-status.is-warn {
  background: var(--c-warning-soft);
  color: var(--c-warning);
}
.dim-status.is-bad {
  background: var(--c-danger-soft);
  color: var(--c-danger);
}
.dim-status.is-muted {
  background: var(--c-surface-soft);
  color: var(--c-text-muted);
  border: 1px solid var(--c-border);
}

.dim-bar {
  height: 6px;
  margin: 10px 0 8px;
  border-radius: var(--radius-pill);
  background: #e8eefb;
  overflow: hidden;
}

.dim-bar-fill {
  height: 100%;
  border-radius: inherit;
  transition: width var(--transition-base);
}

.dim-bar-fill.is-good {
  background: linear-gradient(90deg, #34d399, #059669);
}
.dim-bar-fill.is-warn {
  background: linear-gradient(90deg, #fbbf24, #d97706);
}
.dim-bar-fill.is-bad {
  background: linear-gradient(90deg, #f87171, #dc2626);
}
.dim-bar-fill.is-muted {
  background: #cbd5e1;
}

.dim-meta {
  display: flex;
  align-items: baseline;
  gap: 14px;
  flex-wrap: wrap;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.dim-gap {
  color: var(--c-warning);
}

.dim-quote {
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px solid var(--c-border);
  border-left: 3px solid var(--c-primary-border);
  border-radius: var(--radius-sm);
  background: var(--c-surface);
}

.dim-quote-label {
  margin: 0 0 4px;
  font-size: 11px;
  font-weight: 700;
  color: var(--c-text-muted);
  letter-spacing: 0.04em;
}

.dim-quote-text {
  margin: 0;
  font-size: var(--text-sm);
  line-height: 1.65;
  color: var(--c-text-secondary);
  white-space: pre-wrap;
  word-break: break-word;
}

.dim-quote-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 4px;
}

.evidence-id {
  font-size: 10px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.dim-no-quote {
  margin: 8px 0 0;
  font-size: var(--text-xs);
}

.reflection-summary {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-3);
  margin-bottom: var(--space-4);
}

.reflection-metric {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
  min-width: 0;
}

.reflection-metric:last-child {
  grid-column: 1 / -1;
}

.metric-label {
  font-size: 11px;
  color: var(--c-text-muted);
}

.metric-value {
  font-size: var(--text-md);
  font-weight: 800;
  color: var(--c-text);
  font-variant-numeric: tabular-nums;
}

.metric-note {
  font-size: var(--text-sm);
  color: var(--c-text-secondary);
}

.diff-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--text-sm);
}

.diff-table th,
.diff-table td {
  padding: 8px 10px;
  border-bottom: 1px solid var(--c-border);
  text-align: left;
}

.diff-table th {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  background: var(--c-surface-soft);
}

.diff-table td.num {
  font-variant-numeric: tabular-nums;
  font-weight: 700;
}

.diff-table tr.is-changed {
  background: #fffbeb;
}

.change-chip {
  padding: 1px 7px;
  border-radius: var(--radius-xs);
  background: var(--c-warning-soft);
  color: var(--c-warning);
  font-weight: 700;
  font-size: 11px;
}

.reflection-empty {
  margin: 0;
  font-size: var(--text-sm);
}

.evidence-chip-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.evidence-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-pill);
  background: var(--c-surface);
  color: var(--c-text-secondary);
  font-size: var(--text-xs);
  cursor: pointer;
  transition: border-color var(--transition-fast), background var(--transition-fast);
}

.evidence-chip:hover {
  border-color: var(--c-primary);
  background: var(--c-primary-soft);
  color: var(--c-primary-strong);
}

.evidence-chip-kind {
  font-size: 10px;
  font-weight: 700;
  color: var(--c-primary-strong);
  background: var(--c-primary-soft);
  padding: 1px 5px;
  border-radius: var(--radius-xs);
}

.decision-timeline {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.timeline-item {
  padding: var(--space-4);
  border: 1px solid var(--c-border);
  border-left: 3px solid var(--c-primary-border);
  border-radius: var(--radius-sm);
  background: var(--c-surface-soft);
}

.timeline-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.timeline-time {
  font-size: var(--text-xs);
}

.timeline-reason {
  margin: 8px 0;
  font-size: var(--text-sm);
  color: var(--c-text);
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}

.timeline-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 11px;
}

.count-text {
  font-size: var(--text-xs);
}

.decision-card .card-subtitle {
  margin-bottom: 0;
}

.pending-banner {
  margin-bottom: var(--space-3);
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--c-warning-soft);
  border: 1px solid var(--c-warning-border);
  color: var(--c-warning);
  font-size: var(--text-sm);
}

.decision-options {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-2);
}

.decision-option {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  border: 1.5px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface);
  text-align: left;
  cursor: pointer;
  transition: border-color var(--transition-fast), background var(--transition-fast);
}

.decision-option:hover:not(:disabled) {
  border-color: var(--c-primary-border);
  background: var(--c-primary-soft);
}

.decision-option:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.decision-option.is-active.tone-success {
  border-color: var(--c-success);
  background: var(--c-success-soft);
}

.decision-option.is-active.tone-warning {
  border-color: var(--c-warning);
  background: var(--c-warning-soft);
}

.decision-option.is-active.tone-danger {
  border-color: var(--c-danger);
  background: var(--c-danger-soft);
}

.decision-option.is-active.tone-neutral {
  border-color: var(--c-primary);
  background: var(--c-primary-soft);
}

.option-title {
  font-size: var(--text-sm);
  font-weight: 800;
  color: var(--c-text);
}

.option-hint {
  font-size: 11px;
  line-height: 1.5;
  color: var(--c-text-muted);
}

.decision-form {
  margin-top: var(--space-4);
  padding-top: var(--space-4);
  border-top: 1px dashed var(--c-border);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.form-title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.form-title {
  margin: 0;
  font-size: var(--text-sm);
  font-weight: 800;
  color: var(--c-text);
}

.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-label {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-secondary);
}

.required {
  color: var(--c-danger);
}

.field-hint {
  font-size: 11px;
  color: var(--c-text-muted);
}

.reason-textarea {
  width: 100%;
  padding: 10px 12px;
  border: 1px solid var(--c-border-strong);
  border-radius: var(--radius-sm);
  background: var(--c-surface);
  color: var(--c-text);
  font-family: inherit;
  font-size: var(--text-sm);
  line-height: 1.6;
  resize: vertical;
  min-height: 88px;
}

.reason-textarea:focus {
  outline: 2px solid var(--c-primary);
  outline-offset: 1px;
  border-color: var(--c-primary);
}

.reason-foot {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.form-error {
  margin: 0;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--c-danger-border);
  background: var(--c-danger-soft);
  color: var(--c-danger);
  font-size: var(--text-xs);
  line-height: 1.5;
}

.decision-error-persist {
  margin-bottom: var(--space-3);
}

.submit-decision-btn {
  width: 100%;
}

.decision-tip {
  margin: var(--space-3) 0 0;
  font-size: var(--text-xs);
}

.gate-grid {
  margin: 0 0 var(--space-3);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.gate-row {
  display: flex;
  justify-content: space-between;
  gap: var(--space-3);
  font-size: var(--text-sm);
}

.gate-row dt {
  color: var(--c-text-muted);
  flex: none;
}

.gate-row dd {
  margin: 0;
  font-weight: 600;
  color: var(--c-text);
  text-align: right;
}

.gate-row.gate-reason {
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
}

.gate-row.gate-reason dd {
  text-align: left;
  font-weight: 500;
  line-height: 1.55;
  color: var(--c-text-secondary);
}

.gate-quote {
  padding: 10px 12px;
  border: 1px solid var(--c-border);
  border-left: 3px solid var(--c-primary-border);
  border-radius: var(--radius-sm);
  background: var(--c-surface-soft);
  margin-bottom: var(--space-3);
}

.edu-bonus {
  padding-top: var(--space-3);
  border-top: 1px dashed var(--c-border);
}

.edu-bonus-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.bonus-points {
  font-size: var(--text-md);
  font-weight: 800;
  color: #6d28d9;
}

.edu-level {
  margin: 4px 0 0;
  font-size: var(--text-xs);
}

.edu-evidence {
  margin: 6px 0 0;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
  font-size: var(--text-xs);
  color: var(--c-text-secondary);
  line-height: 1.55;
  word-break: break-word;
}

.injection-alert {
  padding: 10px 12px;
  border: 1px solid var(--c-danger-border);
  border-radius: var(--radius-md);
  background: var(--c-danger-soft);
  margin-bottom: var(--space-3);
}

.injection-empty {
  margin: 0 0 var(--space-3);
}

.injection-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-weight: 800;
  color: var(--c-danger);
  font-size: var(--text-sm);
}

.injection-note {
  margin: 4px 0 6px;
  font-size: var(--text-xs);
  color: var(--c-danger);
  line-height: 1.5;
}

.injection-list {
  margin: 0;
  padding-left: 18px;
  font-size: 11px;
  color: var(--c-text-secondary);
  display: flex;
  flex-direction: column;
  gap: 3px;
  word-break: break-all;
}

.flag-block {
  margin-bottom: var(--space-3);
}

.flag-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
}

.flag-chip {
  display: inline-block;
  padding: 2px 8px;
  border-radius: var(--radius-xs);
  background: var(--c-warning-soft);
  border: 1px solid var(--c-warning-border);
  color: var(--c-warning);
  font-size: 11px;
  font-weight: 600;
}

.prompt-meta {
  padding-top: var(--space-3);
  border-top: 1px dashed var(--c-border);
}

.meta-list {
  margin: 6px 0 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.meta-list > div {
  display: flex;
  justify-content: space-between;
  gap: var(--space-3);
  font-size: var(--text-xs);
}

.meta-list dt {
  color: var(--c-text-muted);
  flex: none;
}

.meta-list dd {
  margin: 0;
  color: var(--c-text-secondary);
  text-align: right;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.evidence-drawer-body {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.drawer-meta-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.drawer-label {
  margin: 0;
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-muted);
  letter-spacing: 0.04em;
}

.evidence-blockquote {
  margin: 0;
  padding: 12px 14px;
  border: 1px solid var(--c-border);
  border-left: 4px solid var(--c-primary);
  border-radius: var(--radius-sm);
  background: var(--c-surface-soft);
  font-size: var(--text-sm);
  line-height: 1.8;
  color: var(--c-text);
  white-space: pre-wrap;
  word-break: break-word;
}

.evidence-mark {
  padding: 2px 1px;
  background: #fef08a;
  color: #1f2937;
  border-radius: 3px;
}

.drawer-hint {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  line-height: 1.6;
}

.hero-resume-btn {
  margin-left: 6px;
  vertical-align: baseline;
}

.resume-file-link {
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--c-primary);
  text-decoration: none;
}

.resume-file-link:hover {
  text-decoration: underline;
}

.resume-raw-missing {
  font-size: var(--text-xs);
}

.resume-text {
  margin: 0;
  padding: 14px 16px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-sm);
  background: var(--c-surface-soft);
  font-family: inherit;
  font-size: var(--text-sm);
  line-height: 1.8;
  color: var(--c-text);
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 68vh;
  overflow: auto;
}

.resume-highlight {
  scroll-margin-top: 80px;
}

.resume-error {
  margin: 0;
  padding: 10px 12px;
  border: 1px solid var(--c-danger-border);
  border-radius: var(--radius-sm);
  background: var(--c-danger-soft);
  color: var(--c-danger);
  font-size: var(--text-sm);
}

.drawer-meta {
  margin: 0;
  padding: 12px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.drawer-meta > div {
  display: flex;
  justify-content: space-between;
  gap: var(--space-3);
  font-size: var(--text-xs);
}

.drawer-meta dt {
  color: var(--c-text-muted);
  flex: none;
}

.drawer-meta dd {
  margin: 0;
  color: var(--c-text);
  text-align: right;
  word-break: break-all;
}

.drawer-foot {
  margin: 0;
  font-size: 11px;
  line-height: 1.6;
}

.hard-gate-blocked {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--space-3);
  max-width: 760px;
  margin: var(--space-4) auto;
  padding: var(--space-8);
  border-left: 4px solid var(--c-warning);
  background: var(--c-warning-soft);
}

.blocked-title {
  margin: 0;
  font-size: var(--text-xl);
  line-height: 1.4;
  color: var(--c-text);
}

.blocked-desc {
  margin: 0;
  font-size: var(--text-sm);
  line-height: var(--leading-normal);
  color: var(--c-text-secondary);
}

@media (max-width: 1120px) {
  .detail-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .hero-card {
    flex-direction: column;
    align-items: stretch;
  }
  .hero-score {
    flex-direction: row;
    justify-content: flex-start;
    gap: var(--space-4);
  }
  .hero-score-note {
    text-align: left;
  }
}

@media (max-width: 760px) {
  .meta-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .reflection-summary {
    grid-template-columns: minmax(0, 1fr);
  }
  .decision-options {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
