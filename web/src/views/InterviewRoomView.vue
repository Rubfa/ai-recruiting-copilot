<script setup lang="ts">
/**
 * 面试间：SSE 分块渲染面试官回复、Last-Event-ID 断线重连、回答与提前结束；
 * 右侧实时面板展示阶段/当前题/追问预算/覆盖度/记忆摘要/实时维度分。
 * 所有状态与分数来自后端读模型，前端不自行计算或补造评分。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  ArrowLeft,
  CircleCheck,
  Connection,
  Document,
  Refresh,
  Timer,
  VideoPause,
  Warning,
} from '@element-plus/icons-vue'
import StatePanel from '@/components/StatePanel.vue'
import StatusPill from '@/components/StatusPill.vue'
import { ApiClientError, errorMessage } from '@/api/client'
import { endInterviewEarly, getInterview, listInterviewMessages, submitInterviewAnswer } from '@/api'
import {
  InterviewStreamError,
  streamInterviewEvents,
  type InterviewStreamStatus,
  type SseEventFrame,
} from '@/api/interviewStream'
import type {
  InterviewLiveEvaluation,
  InterviewMessage,
  InterviewProgress,
  InterviewView,
} from '@/api/types'
import {
  actionLabel,
  levelLabel,
  normalizeEvaluation,
  parseTurnFromEventId,
  scoreTone,
  type CompactEvaluation,
} from '@/utils/interview'
import { formatDateTime, shortHash } from '@/utils/format'

interface StreamTurn {
  turn_no: number
  question_id: string
  question: string
  action: string
  plan_source: string
  reply: string
  chunks: string[]
  complete: boolean
  evaluation: unknown | null
  pendingMeta: {
    action?: string
    question_id?: string
    question?: string
    plan_source?: string
    evaluation?: unknown
  } | null
}

interface LiveTurn {
  turn_no: number
  question_id: string
  question: string
  answer: string
  fallbackReply: string
  fallbackAction: string
  fallbackEvaluation: unknown | null
}

interface DisplayTurn {
  turn_no: number
  question_id: string
  question: string
  action: string
  plan_source: string
  answer: string
  reply: string
  evaluation: CompactEvaluation | null
  streaming: boolean
  pending: boolean
}

interface LoadErrorInfo {
  status: number
  code: string
  message: string
  traceId?: string
}

interface MessageTurnBucket {
  candidate?: InterviewMessage
  interviewer?: InterviewMessage
  others: InterviewMessage[]
}

const route = useRoute()
const router = useRouter()
const interviewId = computed(() => String(route.params.interviewId || ''))

const view = ref<InterviewView | null>(null)
const messages = ref<InterviewMessage[]>([])
const loading = ref(true)
const loadError = ref<LoadErrorInfo | null>(null)
const actionError = ref('')
const submitting = ref(false)
const ending = ref(false)
const answerText = ref('')
const evalOpen = reactive<Record<number, boolean>>({})
const chatBodyRef = ref<HTMLElement | null>(null)

const liveTurns = reactive<Record<number, LiveTurn>>({})
const streamTurns = reactive<Record<number, StreamTurn>>({})
const streamStatus = ref<InterviewStreamStatus>('closed')
const streamDetail = ref('')
const streamError = ref('')
const streamFailed = ref(false)
const lastCompletedEventId = ref('')
const lastFrameId = ref('')

let controller: AbortController | null = null
let pumpTimer: number | null = null
let refreshSeq = 0
let refreshPromise: Promise<void> | null = null
let mounted = false

const storageKey = () => `m3.interview.sse.${interviewId.value}`
function readStoredEventId(): string {
  try {
    return window.sessionStorage.getItem(storageKey()) || ''
  } catch {
    return ''
  }
}
function writeStoredEventId(value: string) {
  try {
    window.sessionStorage.setItem(storageKey(), value)
  } catch {
    // sessionStorage 不可用时仅使用内存中的 lastEventId；不影响当前会话。
  }
}

// ---------------------------------------------------------------------------
// 只读派生
// ---------------------------------------------------------------------------
const status = computed(() => String(view.value?.status || 'in_progress'))
const interrupt = computed(() => view.value?.interrupt || null)
const isAwaitingAnswer = computed(
  () => status.value === 'in_progress' && interrupt.value?.type !== 'hr_decide',
)
const personaLabel = computed(() => {
  const snap = view.value?.persona_snapshot as Record<string, unknown> | undefined
  return String(snap?.label || view.value?.persona_id || '面试官')
})
const personaVersion = computed(() => {
  const snap = view.value?.persona_snapshot as Record<string, unknown> | undefined
  return String(snap?.persona_version || snap?.version || view.value?.persona_version || '—')
})
const personaCoreVersion = computed(() => {
  const snap = view.value?.persona_snapshot as Record<string, unknown> | undefined
  return String(snap?.core_version || '—')
})
const promptHash = computed(() => String(view.value?.prompt_hash || ''))
const totalTurnsMax = computed(() => Number(view.value?.total_turns_max || 0))
const currentTurnNo = computed(() => Number(view.value?.turn_no || 0))
const nextTurnNo = computed(() => {
  const payload = interrupt.value
  if (payload && payload.turn_no) return Number(payload.turn_no)
  return Number(view.value?.next_turn_no || currentTurnNo.value + 1)
})
const currentQuestion = computed(() => {
  const payload = interrupt.value
  if (payload && payload.type === 'await_answer' && payload.question) {
    return {
      id: String(payload.question_id || ''),
      question: String(payload.question),
      category: String(payload.category || ''),
      turn_no: Number(payload.turn_no || nextTurnNo.value),
    }
  }
  const cq = view.value?.current_question
  if (isAwaitingAnswer.value && cq && cq.question) {
    return {
      id: String(cq.id || ''),
      question: String(cq.question),
      category: String(cq.category || ''),
      turn_no: nextTurnNo.value,
    }
  }
  return null
})
const hasReport = computed(
  () => status.value === 'awaiting_hr' || status.value === 'completed' || Boolean(view.value?.report_meta),
)
const pendingRounds = computed(() => Number(view.value?.pending_rounds || interrupt.value?.pending_rounds || 0))
const hrDecisionText = computed(() =>
  String(view.value?.report_meta?.hr_decision || view.value?.hr_decision?.decision || '—'),
)
const errorText = computed(() => {
  const err = view.value?.error
  if (!err) return ''
  if (typeof err === 'string') return err
  return err.message || err.code || ''
})
const progress = computed<InterviewProgress | null>(() => view.value?.progress || null)
const dimensionItems = computed(() => progress.value?.dimension_items || [])
const dimensionLabels = computed<Record<string, string>>(() => progress.value?.dimension_labels || {})
const coverage = computed(() => progress.value?.coverage || { covered: 0, total: dimensionItems.value.length })
const coveragePct = computed(() => {
  const total = coverage.value.total || 0
  return total > 0 ? Math.round((coverage.value.covered / total) * 100) : 0
})
const followUpUsed = computed(() => Number(progress.value?.follow_up_count || 0))
const followUpMax = computed(() => Number(progress.value?.follow_up_per_question_max ?? 2))
const followUpTotal = computed(() => Number(progress.value?.follow_up_total || 0))
const memoryScope = computed(() => progress.value?.memory_scope || 'session_only')
const memorySummary = computed(() => progress.value?.memory_summary || '')
const memoryFacts = computed(() => progress.value?.memory_facts || [])
const liveEvaluation = computed<InterviewLiveEvaluation | null>(() => progress.value?.live_evaluation || null)
const latestEvalIds = computed(() => {
  const ids = new Set<string>()
  for (const item of liveEvaluation.value?.dimension_scores || []) ids.add(item.dimension_id)
  return ids
})

// ---------------------------------------------------------------------------
// 消息与流式轮次合并
// ---------------------------------------------------------------------------
const messageIndex = computed(() => {
  const map: Record<number, MessageTurnBucket> = {}
  for (const msg of messages.value) {
    const no = Number(msg.turn_no || 0)
    if (!map[no]) map[no] = { others: [] }
    const bucket = map[no]
    if (msg.role === 'candidate' && !bucket.candidate) bucket.candidate = msg
    else if (msg.role === 'interviewer' && !bucket.interviewer) bucket.interviewer = msg
    else bucket.others.push(msg)
  }
  return map
})
const maxMessageTurn = computed(() => {
  let max = 0
  for (const key of Object.keys(messageIndex.value)) {
    const no = Number(key)
    if (Number.isFinite(no) && no > max) max = no
  }
  return max
})
const hrMessages = computed(() =>
  messages.value.filter((msg) => msg.role === 'hr').sort((a, b) => Number(a.turn_no) - Number(b.turn_no)),
)
const systemMessages = computed(() =>
  messages.value.filter((msg) => msg.role === 'system').sort((a, b) => Number(a.turn_no) - Number(b.turn_no)),
)

function buildDisplayTurn(no: number): DisplayTurn {
  const bucket = messageIndex.value[no] || { others: [] }
  const live = liveTurns[no]
  const st = streamTurns[no]
  const msgPlan = ((bucket.interviewer?.plan || {}) as Record<string, unknown>) || {}
  const nestedPlan = ((msgPlan.plan || {}) as Record<string, unknown>) || {}
  const msgAnalysis = ((bucket.candidate?.analysis || {}) as Record<string, unknown>) || {}
  const answer = String(bucket.candidate?.content || live?.answer || '')
  const msgReply = String(bucket.interviewer?.content || '')
  const streamReply = st?.reply || ''
  let reply = ''
  if (live) {
    if (st && streamReply && (!streamFailed.value || st.complete)) reply = streamReply
    else if (live.fallbackReply) reply = live.fallbackReply
    else if (msgReply) reply = msgReply
    else reply = streamReply
  } else {
    reply = msgReply || streamReply
  }
  const action = String(
    st?.action || msgAnalysis.plan_action || nestedPlan.action || live?.fallbackAction || '',
  )
  const planSource = String(st?.plan_source || msgAnalysis.plan_source || msgPlan.plan_source || '')
  const question = String(live?.question || st?.question || msgPlan.question || '')
  const questionId = String(
    live?.question_id || st?.question_id || msgAnalysis.question_id || msgPlan.question_id || '',
  )
  const evaluation =
    normalizeEvaluation(st?.evaluation) ||
    normalizeEvaluation(msgAnalysis.evaluation) ||
    normalizeEvaluation(live?.fallbackEvaluation)
  const streaming = Boolean(st && !st.complete && !streamFailed.value && (!bucket.interviewer || live))
  const pending = Boolean(live && !reply && !streamFailed.value)
  return {
    turn_no: no,
    question_id: questionId,
    question,
    action,
    plan_source: planSource,
    answer,
    reply,
    evaluation,
    streaming,
    pending,
  }
}

const displayTurns = computed<DisplayTurn[]>(() => {
  const numbers = new Set<number>()
  for (const key of Object.keys(messageIndex.value)) numbers.add(Number(key))
  for (const key of Object.keys(liveTurns)) numbers.add(Number(key))
  for (const key of Object.keys(streamTurns)) numbers.add(Number(key))
  return [...numbers]
    .filter((no) => Number.isFinite(no) && no > 0)
    .sort((a, b) => a - b)
    .map((no) => buildDisplayTurn(no))
    .filter((turn) => turn.answer || turn.reply || turn.question || turn.streaming || turn.pending)
})

const anyStreamingTurn = computed(
  () => !streamFailed.value && Object.values(streamTurns).some((st) => !st.complete),
)
const streamActive = computed(() =>
  ['connecting', 'open', 'reconnecting'].includes(streamStatus.value),
)
/** 提交下一轮回答前，等待当前 SSE 关闭且分块队列排空，避免并发轮次互相覆盖。 */
const canAnswer = computed(
  () =>
    isAwaitingAnswer.value &&
    !submitting.value &&
    !ending.value &&
    !streamActive.value &&
    !anyStreamingTurn.value &&
    Boolean(currentQuestion.value),
)
const streamStatusText = computed(() => {
  switch (streamStatus.value) {
    case 'connecting':
      return '正在连接实时事件流…'
    case 'open':
      return '实时事件流已连接'
    case 'reconnecting':
      return streamDetail.value || '断线重连中…'
    case 'error':
      return streamError.value || '事件流异常'
    case 'closed':
    default:
      return '事件流已同步'
  }
})
const streamTone = computed(() => {
  if (streamStatus.value === 'open' || streamStatus.value === 'closed') return 'ok'
  if (streamStatus.value === 'error') return 'bad'
  return 'warn'
})

const turnsSignature = computed(
  () =>
    `${displayTurns.value
      .map((t) => `${t.turn_no}:${t.answer.length}:${t.reply.length}:${t.streaming ? 1 : 0}:${t.pending ? 1 : 0}`)
      .join('|')}#${messages.value.length}#${hrMessages.value.length}#${systemMessages.value.length}`,
)

function scrollChatToBottom() {
  const el = chatBodyRef.value
  if (el) el.scrollTop = el.scrollHeight
}

watch(turnsSignature, async () => {
  await nextTick()
  scrollChatToBottom()
})

// ---------------------------------------------------------------------------
// 紧凑评分展示辅助
// ---------------------------------------------------------------------------
interface EvalChip {
  id: string
  name: string
  score: number | null
  level: string
}

function evalChips(raw: unknown): EvalChip[] {
  const ev = normalizeEvaluation(raw)
  if (!ev) return []
  const labels = dimensionLabels.value
  return ev.dimension_scores.map((d) => ({
    id: d.dimension_id,
    name: labels[d.dimension_id] || d.dimension_id,
    score: d.score,
    level: d.level,
  }))
}

function evalMeta(raw: unknown): { commScore: number | null; commLevel: string; unexamined: string[] } {
  const ev = normalizeEvaluation(raw)
  return {
    commScore: ev?.communication_score ?? null,
    commLevel: ev?.communication_level || '',
    unexamined: ev?.unexamined_dimension_ids || [],
  }
}

function toggleEval(turnNo: number) {
  evalOpen[turnNo] = !evalOpen[turnNo]
}

function labelForDimension(did: string): string {
  return dimensionLabels.value[did] || did
}

// ---------------------------------------------------------------------------
// SSE 事件处理
// ---------------------------------------------------------------------------
function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
}

function ensureStreamTurn(no: number, meta: Record<string, unknown>): StreamTurn {
  let st = streamTurns[no]
  const incomingAction = String(meta.action || '')
  const incomingQuestion = String(meta.question || '')
  const incomingQid = String(meta.question_id || '')
  const incomingSource = String(meta.plan_source || '')
  if (!st || st.complete) {
    st = {
      turn_no: no,
      question_id: incomingQid,
      question: incomingQuestion,
      action: incomingAction,
      plan_source: incomingSource,
      reply: '',
      chunks: [],
      complete: false,
      evaluation: null,
      pendingMeta: null,
    }
    streamTurns[no] = st
    return st
  }
  if (incomingAction) st.action = incomingAction
  if (incomingQuestion) st.question = incomingQuestion
  if (incomingQid) st.question_id = incomingQid
  if (incomingSource) st.plan_source = incomingSource
  return st
}

function finalizeStream(st: StreamTurn) {
  if (!st.pendingMeta || st.chunks.length > 0 || st.complete) return
  const meta = st.pendingMeta
  if (meta.action) st.action = meta.action
  if (meta.question_id) st.question_id = meta.question_id
  if (meta.question) st.question = meta.question
  if (meta.plan_source) st.plan_source = meta.plan_source
  if (meta.evaluation !== undefined) st.evaluation = meta.evaluation
  st.complete = true
  st.pendingMeta = null
}

function ensurePump() {
  if (pumpTimer !== null) return
  pumpTimer = window.setInterval(pumpStep, 20)
}

function pumpStep() {
  let active = false
  for (const st of Object.values(streamTurns)) {
    if (st.chunks.length) {
      st.reply += st.chunks.shift() as string
      active = true
    }
    finalizeStream(st)
  }
  if (!active && pumpTimer !== null && !Object.values(streamTurns).some((st) => st.pendingMeta && st.chunks.length)) {
    window.clearInterval(pumpTimer)
    pumpTimer = null
  }
}

function handleStreamEvent(frame: SseEventFrame) {
  if (frame.id) lastFrameId.value = frame.id
  const data = asRecord(frame.data)
  const no = Number(data.turn_no || parseTurnFromEventId(frame.id) || 0)
  if (frame.event === 'turn_start') {
    if (no > 0) {
      ensureStreamTurn(no, data)
    }
    return
  }
  if (frame.event === 'reply_chunk') {
    if (!(no > 0)) return
    const st = ensureStreamTurn(no, data)
    const chunk = typeof data.chunk === 'string' ? data.chunk : ''
    if (chunk) {
      st.chunks.push(chunk)
      ensurePump()
    }
    return
  }
  if (frame.event === 'turn_complete') {
    if (!(no > 0)) return
    const st = ensureStreamTurn(no, data)
    st.pendingMeta = {
      action: data.action ? String(data.action) : undefined,
      question_id: data.question_id ? String(data.question_id) : undefined,
      question: data.question ? String(data.question) : undefined,
      plan_source: data.plan_source ? String(data.plan_source) : undefined,
      evaluation: data.evaluation ?? undefined,
    }
    const completedId = frame.id || `${no}.complete`
    lastCompletedEventId.value = completedId
    writeStoredEventId(completedId)
    finalizeStream(st)
    if (!st.complete) ensurePump()
    return
  }
  if (frame.event === 'done') {
    void scheduleRefresh()
    return
  }
}

function handleStreamStatus(next: InterviewStreamStatus, detail?: string) {
  streamStatus.value = next
  if (detail !== undefined) streamDetail.value = detail
  if (next === 'open' || next === 'closed') {
    streamError.value = ''
    if (next === 'closed') streamFailed.value = false
  }
  if (next === 'error') {
    streamFailed.value = true
    streamError.value = detail || '事件流连接异常，请稍后重试。'
  }
}

function serializeError(err: unknown, fallback: string): string {
  if (err instanceof InterviewStreamError) return err.message
  if (err instanceof ApiClientError) {
    const code = err.code ? `（${err.code}）` : ''
    return `${err.message}${code}`
  }
  return errorMessage(err, fallback)
}

function connectStream(options: { afterTurn?: number; forceHeader?: string } = {}) {
  controller?.abort()
  streamError.value = ''
  streamFailed.value = false
  // 保留上一次的 streamDetail 直到新连接改变状态；新连接会立即刷新状态文本。
  const ctrl = new AbortController()
  controller = ctrl
  const stored = readStoredEventId()
  let headerId = ''
  let afterTurnNo = 0
  if (options.forceHeader) {
    headerId = options.forceHeader
  } else if (options.afterTurn && options.afterTurn > 0) {
    const target = options.afterTurn - 1
    const memoryTurn = parseTurnFromEventId(lastCompletedEventId.value)
    const storedTurn = parseTurnFromEventId(stored)
    if (lastCompletedEventId.value && memoryTurn >= target) headerId = lastCompletedEventId.value
    else if (stored && storedTurn >= target) headerId = stored
    else afterTurnNo = target
  } else {
    const maxTurn = maxMessageTurn.value
    const storedTurn = parseTurnFromEventId(stored)
    if (stored && maxTurn > 0 && storedTurn >= maxTurn) headerId = stored
    else afterTurnNo = maxTurn
  }
  void streamInterviewEvents(interviewId.value, {
    lastEventId: headerId,
    afterTurnNo,
    signal: ctrl.signal,
    onEvent: handleStreamEvent,
    onStatus: handleStreamStatus,
  }).catch((err) => {
    if (ctrl.signal.aborted) return
    streamFailed.value = true
    streamStatus.value = 'error'
    streamError.value = serializeError(err, '事件流连接失败，请稍后重试。')
  })
}

function scheduleRefresh() {
  if (refreshPromise) return
  refreshPromise = (async () => {
    const seq = ++refreshSeq
    try {
      const [v, m] = await Promise.all([
        getInterview(interviewId.value),
        listInterviewMessages(interviewId.value),
      ])
      if (seq !== refreshSeq) return
      view.value = v
      messages.value = m.messages || []
      if (v.status === 'awaiting_hr' || v.status === 'completed') answerText.value = ''
    } catch (err) {
      streamDetail.value = `状态同步失败：${errorMessage(err, '请刷新页面查看最新状态。')}`
    } finally {
      refreshPromise = null
    }
  })()
}

function handleReconnect() {
  const incomplete = Object.values(streamTurns).find((st) => !st.complete)
  const frameId = lastFrameId.value
  if (incomplete && frameId && !/^\D/.test(frameId)) {
    // 中途断流：带上最后收到的事件 id（如 3.2）精确续传，不重发已收分块。
    connectStream({ forceHeader: frameId })
  } else {
    connectStream({})
  }
}

function abortStream() {
  if (controller) {
    controller.abort()
    controller = null
  }
  if (pumpTimer !== null) {
    window.clearInterval(pumpTimer)
    pumpTimer = null
  }
  streamStatus.value = 'closed'
}

// ---------------------------------------------------------------------------
// 加载与用户操作
// ---------------------------------------------------------------------------
function resetTurnState() {
  for (const key of Object.keys(liveTurns)) delete liveTurns[Number(key)]
  for (const key of Object.keys(streamTurns)) delete streamTurns[Number(key)]
  for (const key of Object.keys(evalOpen)) delete evalOpen[Number(key)]
  lastCompletedEventId.value = ''
  lastFrameId.value = ''
  streamDetail.value = ''
  streamError.value = ''
  streamFailed.value = false
}

async function loadInitial() {
  loading.value = true
  loadError.value = null
  actionError.value = ''
  abortStream()
  resetTurnState()
  try {
    const [v, m] = await Promise.all([
      getInterview(interviewId.value),
      listInterviewMessages(interviewId.value),
    ])
    view.value = v
    messages.value = m.messages || []
    loading.value = false
    connectStream({})
  } catch (err) {
    loading.value = false
    if (err instanceof ApiClientError) {
      loadError.value = {
        status: err.status,
        code: err.code,
        message: err.message,
        traceId: err.traceId,
      }
    } else {
      loadError.value = {
        status: 0,
        code: 'LOAD_ERROR',
        message: errorMessage(err, '面试间加载失败，请稍后重试。'),
      }
    }
  }
}

async function refreshNow() {
  if (loading.value) return
  actionError.value = ''
  try {
    const [v, m] = await Promise.all([
      getInterview(interviewId.value),
      listInterviewMessages(interviewId.value),
    ])
    view.value = v
    messages.value = m.messages || []
    connectStream({})
  } catch (err) {
    const msg = errorMessage(err, '刷新面试状态失败，请稍后重试。')
    actionError.value = msg
    ElMessage.error(msg)
  }
}

function describeActionError(err: unknown, prefix: string): string {
  if (err instanceof ApiClientError) {
    switch (err.code) {
      case 'INTERVIEW_AWAITING_HR':
        return '面试已结束，当前等待 HR 决策，不能继续提交回答。'
      case 'INTERVIEW_ALREADY_COMPLETED':
        return '面试已完成，回答记录只读。'
      case 'INTERVIEW_NOT_FOUND':
        return '面试不存在或已归档，请返回面试列表。'
      case 'TURN_NO_MISMATCH':
        return '轮次已变化，请点击「刷新」同步面试状态后重试。'
      case 'INVALID_ANSWER':
      case 'ANSWER_TOO_LONG':
        return err.message
      default:
        return `${prefix}：${err.message}`
    }
  }
  return `${prefix}：${errorMessage(err, '请稍后重试。')}`
}

function onComposerKeydown(event: KeyboardEvent) {
  if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
    event.preventDefault()
    void handleSubmitAnswer()
  }
}

async function handleSubmitAnswer() {
  if (submitting.value || ending.value) return
  if (!isAwaitingAnswer.value) {
    actionError.value = '当前面试阶段不可作答。'
    return
  }
  if (!canAnswer.value) {
    if (streamActive.value || anyStreamingTurn.value) {
      actionError.value = '面试官回复正在渲染中，请稍候再提交下一轮回答。'
    }
    return
  }
  const text = answerText.value.trim()
  if (!text) {
    actionError.value = '请输入候选人回答内容后再提交。'
    return
  }
  if (text.length > 20000) {
    actionError.value = '回答内容超过 20000 字符上限，请精简后再提交。'
    return
  }
  const q = currentQuestion.value
  if (!q) {
    actionError.value = '当前题目信息缺失，请刷新页面后重试。'
    return
  }
  const turnNo = Number(q.turn_no || nextTurnNo.value)
  if (!(turnNo > 0)) {
    actionError.value = '当前轮次信息异常，请刷新页面后重试。'
    return
  }
  actionError.value = ''
  submitting.value = true
  liveTurns[turnNo] = {
    turn_no: turnNo,
    question_id: q.id,
    question: q.question,
    answer: text,
    fallbackReply: '',
    fallbackAction: '',
    fallbackEvaluation: null,
  }
  answerText.value = ''
  await nextTick()
  scrollChatToBottom()
  try {
    const res = await submitInterviewAnswer(interviewId.value, { answer: text, turn_no: turnNo })
    view.value = res
    const resultTurnNo = Number(res.turn?.turn_no || turnNo)
    if (resultTurnNo !== turnNo && liveTurns[turnNo]) {
      // 极端情况下后端返回的轮次与本地预判不同：把实时占位移到后端轮次，避免悬挂气泡。
      liveTurns[resultTurnNo] = { ...liveTurns[turnNo], turn_no: resultTurnNo }
      delete liveTurns[turnNo]
    }
    const live = liveTurns[resultTurnNo]
    if (live && res.turn) {
      live.fallbackReply = String(res.turn.reply || '')
      live.fallbackAction = String(res.turn.action || '')
      live.fallbackEvaluation = res.turn.evaluation ?? null
    }
    if (res.already_processed) {
      await scheduleRefresh()
      connectStream({})
    } else {
      connectStream({ afterTurn: resultTurnNo })
    }
  } catch (err) {
    delete liveTurns[turnNo]
    answerText.value = text
    actionError.value = describeActionError(err, '提交回答失败')
    ElMessage.error(actionError.value)
  } finally {
    submitting.value = false
  }
}

async function handleEndEarly() {
  if (submitting.value || ending.value) return
  if (!isAwaitingAnswer.value) return
  try {
    await ElMessageBox.confirm(
      '提前结束面试后将立即生成终评报告；未覆盖的维度会如实记为「未充分考察」，不会补造分数。',
      '确认提前结束面试？',
      {
        confirmButtonText: '提前结束并生成报告',
        cancelButtonText: '继续面试',
        type: 'warning',
      },
    )
  } catch {
    return
  }
  const q = currentQuestion.value
  const turnNo = currentTurnNo.value + 1
  actionError.value = ''
  ending.value = true
  liveTurns[turnNo] = {
    turn_no: turnNo,
    question_id: q?.id || '',
    question: q?.question || '',
    answer: '候选人主动提前结束面试',
    fallbackReply: '',
    fallbackAction: 'end_interview',
    fallbackEvaluation: null,
  }
  await nextTick()
  scrollChatToBottom()
  try {
    const res = await endInterviewEarly(interviewId.value)
    view.value = res
    const resultTurnNo = Number(res.turn?.turn_no || turnNo)
    if (resultTurnNo !== turnNo && liveTurns[turnNo]) {
      liveTurns[resultTurnNo] = { ...liveTurns[turnNo], turn_no: resultTurnNo }
      delete liveTurns[turnNo]
    }
    const live = liveTurns[resultTurnNo]
    if (live && res.turn) {
      live.fallbackReply = String(res.turn.reply || '')
      live.fallbackAction = String(res.turn.action || 'end_interview')
      live.fallbackEvaluation = res.turn.evaluation ?? null
    }
    answerText.value = ''
    connectStream({ afterTurn: resultTurnNo })
  } catch (err) {
    delete liveTurns[turnNo]
    ending.value = false
    actionError.value = describeActionError(err, '提前结束失败')
    ElMessage.error(actionError.value)
  } finally {
    ending.value = false
  }
}

function goList() {
  void router.push('/interviews')
}

function goReport() {
  void router.push(`/interviews/${encodeURIComponent(interviewId.value)}/report`)
}

onMounted(() => {
  mounted = true
  void loadInitial()
})

watch(interviewId, () => {
  if (!mounted) return
  void loadInitial()
})

onBeforeUnmount(() => {
  mounted = false
  refreshSeq += 1
  abortStream()
  if (controller) {
    controller.abort()
    controller = null
  }
})

const dateText = (value?: string | null) => formatDateTime(value)
const shortPromptHash = computed(() => (promptHash.value ? shortHash(promptHash.value, 16) : '—'))
</script>

<template>
  <div class="page room-page">
    <!-- 加载态 -->
    <div v-if="loading" class="card room-loading" data-testid="interview-loading">
      <StatePanel variant="loading" title="正在加载面试间…" :loading-rows="4" />
    </div>

    <!-- 加载失败：404 与其它错误分开可读展示 -->
    <div v-else-if="loadError" class="card room-error" data-testid="interview-load-error">
      <StatePanel
        variant="error"
        :title="loadError.status === 404 ? '面试不存在' : '面试间加载失败'"
        :description="
          loadError.status === 404
            ? `未找到该面试场次（${interviewId}）。可能编号有误、场次已被归档，或数据目录不在当前服务中。`
            : `${loadError.message}${loadError.traceId ? `（trace ${loadError.traceId}）` : ''}`
        "
      >
        <button type="button" class="btn-ghost" @click="loadInitial">重试加载</button>
        <button type="button" class="btn-soft" @click="goList">返回面试列表</button>
      </StatePanel>
    </div>

    <template v-else-if="view">
      <!-- 顶部标题栏 -->
      <header class="card room-top">
        <div class="room-top-left">
          <button type="button" class="back-link" data-testid="room-back" @click="goList">
            <el-icon><ArrowLeft /></el-icon>
            <span>返回面试列表</span>
          </button>
          <div class="room-title-line">
            <h1>
              面试间 ·
              <span class="mono">{{ view.application_id }}</span>
            </h1>
            <StatusPill :status="status" />
            <span class="title-chip">
              人设 · {{ personaLabel }} <span class="mono">v{{ personaVersion }}</span>
            </span>
            <span v-if="view.persona_locked" class="title-chip is-lock">
              <el-icon><CircleCheck /></el-icon>
              已锁定人设
            </span>
          </div>
          <p class="room-sub">
            <span class="mono">{{ view.interview_id }}</span>
            · 题单 <span class="mono">{{ view.question_set_id || '—' }}</span>
            · 阶段 {{ view.phase || '—' }}
            · 轮次 {{ currentTurnNo }} / {{ totalTurnsMax || '—' }}
            <template v-if="view.question_count"> · 题单 {{ view.question_count }} 题</template>
          </p>
        </div>
        <div class="room-top-right">
          <button type="button" class="btn-ghost" :disabled="loading" data-testid="room-refresh" @click="refreshNow">
            <el-icon><Refresh /></el-icon>
            <span>刷新</span>
          </button>
          <button v-if="hasReport" type="button" class="btn-soft" data-testid="room-report-link" @click="goReport">
            <el-icon><Document /></el-icon>
            <span>终评报告</span>
          </button>
        </div>
      </header>

      <div class="room-grid">
        <!-- 左：对话流 -->
        <section class="card chat-card" aria-label="面试对话">
          <div class="chat-head">
            <div>
              <p class="eyebrow">实时对话</p>
              <h2>面试记录</h2>
            </div>
            <div class="chat-head-right">
              <span class="chat-count">{{ displayTurns.length }} 轮 · {{ messages.length }} 条消息</span>
              <span class="stream-live" :class="`tone-${streamTone}`" data-testid="chat-stream-state">
                <i aria-hidden="true"></i>
                {{
                  streamStatus === 'open'
                    ? 'SSE 实时连接'
                    : streamStatus === 'connecting'
                      ? '正在连接 SSE…'
                      : streamStatus === 'reconnecting'
                        ? 'SSE 重连中…'
                        : streamStatus === 'error'
                          ? 'SSE 异常'
                          : 'SSE 已同步'
                }}
              </span>
            </div>
          </div>

          <div v-if="streamError" class="stream-banner" role="alert" data-testid="stream-error-banner">
            <el-icon><Warning /></el-icon>
            <span>事件流异常：{{ streamError }}。已展示的消息与评分来自后端；可重连恢复增量事件。</span>
            <button type="button" class="link-btn" data-testid="stream-retry-banner" @click="handleReconnect">重新连接事件流</button>
          </div>

          <div ref="chatBodyRef" class="chat-body" data-testid="chat-body">
            <div v-if="!displayTurns.length && !systemMessages.length && !hrMessages.length" class="opening-card" data-testid="interview-opening">
              <div class="opening-avatar" aria-hidden="true">{{ personaLabel.slice(0, 1) }}</div>
              <p class="opening-title">面试官「{{ personaLabel }}」已就位</p>
              <p class="opening-desc">
                面试将围绕锁版题单逐题展开，最多 {{ totalTurnsMax || '—' }} 轮；每轮回答后会实时评分并按回答质量追问。
                记忆仅在本场隔离保存。请在下方回答第一个问题。
              </p>
              <div v-if="currentQuestion" class="opening-question">
                <div class="opening-q-head">
                  <span class="q-chip">第 {{ currentQuestion.turn_no }} 轮</span>
                  <span class="q-chip is-soft" v-if="currentQuestion.id">{{ currentQuestion.id }}</span>
                  <span class="q-chip is-soft" v-if="currentQuestion.category">{{ currentQuestion.category }}</span>
                </div>
                <p class="opening-q-text">{{ currentQuestion.question }}</p>
              </div>
            </div>

            <article
              v-for="turn in displayTurns"
              :key="turn.turn_no"
              class="turn-block"
              :data-testid="`turn-${turn.turn_no}`"
            >
              <div class="turn-question">
                <div class="turn-question-head">
                  <span class="turn-no">第 {{ turn.turn_no }} 轮</span>
                  <span v-if="turn.action" class="action-tag" :data-testid="`turn-${turn.turn_no}-action`">{{ actionLabel(turn.action) }}</span>
                  <span v-if="turn.question_id" class="qid-tag mono">{{ turn.question_id }}</span>
                  <span v-if="turn.plan_source === 'fallback_plan'" class="fallback-tag" title="LLM 计划被校验拒绝后由确定性兜底计划接管">
                    校验兜底
                  </span>
                </div>
                <p class="turn-question-text">{{ turn.question || '（本轮未记录题目文本，可查看终评报告核对评分依据）' }}</p>
              </div>

              <div v-if="turn.answer" class="bubble-row is-candidate" :data-testid="`answer-${turn.turn_no}`">
                <div class="bubble-avatar is-candidate" aria-hidden="true">候</div>
                <div class="bubble-main">
                  <div class="bubble-meta">
                    <span class="bubble-role">候选人</span>
                    <span class="bubble-sub">第 {{ turn.turn_no }} 轮回答</span>
                  </div>
                  <div class="bubble is-candidate">{{ turn.answer }}</div>
                </div>
              </div>

              <div class="bubble-row is-interviewer">
                <div class="bubble-avatar is-interviewer" aria-hidden="true">{{ personaLabel.slice(0, 1) }}</div>
                <div class="bubble-main">
                  <div class="bubble-meta">
                    <span class="bubble-role">面试官 · {{ personaLabel }}</span>
                    <span class="bubble-sub">
                      {{ turn.streaming ? '正在流式输出…' : turn.pending ? '正在分析回答…' : '第 ' + turn.turn_no + ' 轮回应' }}
                    </span>
                  </div>
                  <div
                    class="bubble is-interviewer"
                    :class="{ 'is-streaming': turn.streaming }"
                    :data-testid="`reply-${turn.turn_no}`"
                  >
                    <template v-if="turn.reply">{{ turn.reply }}<span v-if="turn.streaming" class="caret" aria-hidden="true"></span></template>
                    <span v-else-if="turn.pending" class="typing" aria-label="面试官正在思考">
                      <i></i><i></i><i></i>
                      <span>正在思考回应…</span>
                    </span>
                    <span v-else class="bubble-empty">（暂无回复内容）</span>
                  </div>

                  <div v-if="turn.evaluation && evalChips(turn.evaluation).length" class="eval-strip" :data-testid="`eval-${turn.turn_no}`">
                    <span class="eval-title">本轮实时评分</span>
                    <span
                      v-for="chip in evalChips(turn.evaluation)"
                      :key="chip.id"
                      class="eval-chip"
                      :class="`tone-${scoreTone(chip.score)}`"
                    >
                      {{ chip.name }}
                      <strong>{{ chip.score === null ? '未考察' : chip.score.toFixed(1) }}</strong>
                    </span>
                    <button type="button" class="link-btn eval-toggle" @click="toggleEval(turn.turn_no)">
                      {{ evalOpen[turn.turn_no] ? '收起评分依据' : '评分依据' }}
                    </button>
                  </div>
                  <div v-if="evalOpen[turn.turn_no] && turn.evaluation" class="eval-detail" :data-testid="`eval-detail-${turn.turn_no}`">
                    <div class="eval-detail-grid">
                      <div v-for="chip in evalChips(turn.evaluation)" :key="`d-${chip.id}`" class="eval-detail-item">
                        <span class="eval-detail-name">{{ chip.id }} · {{ chip.name }}</span>
                        <span class="eval-detail-score" :class="`tone-${scoreTone(chip.score)}`">
                          {{ chip.score === null ? '未充分考察' : `${chip.score.toFixed(1)} / 10` }}
                          <em v-if="chip.level">{{ levelLabel(chip.level) }}</em>
                        </span>
                      </div>
                    </div>
                    <div class="eval-detail-foot">
                      <span>
                        沟通表达：
                        <strong>
                          {{
                            evalMeta(turn.evaluation).commScore === null
                              ? '未充分考察'
                              : `${evalMeta(turn.evaluation).commScore?.toFixed(1)} / 10`
                          }}
                        </strong>
                        <template v-if="evalMeta(turn.evaluation).commLevel">（{{ levelLabel(evalMeta(turn.evaluation).commLevel) }}）</template>
                      </span>
                      <span v-if="evalMeta(turn.evaluation).unexamined.length">
                        未充分考察：{{ evalMeta(turn.evaluation).unexamined.map(labelForDimension).join('、') }}
                      </span>
                      <span class="eval-detail-note">逐维引用原文、理由与 5·3·1 锚点见终评报告。</span>
                    </div>
                  </div>
                </div>
              </div>
            </article>

            <div v-for="msg in systemMessages" :key="msg.id || `sys-${msg.turn_no}`" class="system-note" data-testid="system-message">
              {{ msg.content }}
            </div>

            <article v-for="msg in hrMessages" :key="msg.id || `hr-${msg.turn_no}`" class="hr-bubble" data-testid="hr-message">
              <span class="hr-badge">HR</span>
              <div class="hr-bubble-main">
                <p class="hr-content">{{ msg.content }}</p>
                <p class="hr-time">{{ dateText(msg.created_at) }}</p>
              </div>
            </article>
          </div>

          <!-- 底部操作区 -->
          <footer class="composer">
            <template v-if="isAwaitingAnswer">
              <div v-if="currentQuestion" class="composer-question" data-testid="composer-question">
                <span class="composer-q-tag">第 {{ currentQuestion.turn_no }} 轮 · {{ currentQuestion.id || '当前题' }}</span>
                <p :title="currentQuestion.question">{{ currentQuestion.question }}</p>
              </div>
              <div class="composer-head">
                <label for="answer-input">候选人回答</label>
                <span class="composer-hint">
                  Ctrl / ⌘ + Enter 提交 · 已用 {{ currentTurnNo }}/{{ totalTurnsMax || '—' }} 轮 · 本轮追问 {{ followUpUsed }}/{{ followUpMax }}
                </span>
              </div>
              <textarea
                id="answer-input"
                v-model="answerText"
                class="composer-input"
                rows="3"
                maxlength="20000"
                data-testid="answer-input"
                :disabled="submitting || ending"
                placeholder="请围绕当前题目作答：写明场景、个人职责、关键取舍与可验证结果…"
                @keydown="onComposerKeydown"
                @input="actionError = ''"
              ></textarea>
              <div class="composer-foot">
                <span class="composer-count">{{ answerText.length }} / 20000</span>
                <div class="composer-actions">
                  <button
                    type="button"
                    class="btn-danger-ghost"
                    :disabled="submitting || ending || streamActive"
                    data-testid="end-interview"
                    @click="handleEndEarly"
                  >
                    <el-icon><VideoPause /></el-icon>
                    <span>{{ ending ? '正在结束…' : '提前结束' }}</span>
                  </button>
                  <button
                    type="button"
                    class="btn-primary"
                    :disabled="!canAnswer || !answerText.trim()"
                    data-testid="submit-answer"
                    @click="handleSubmitAnswer"
                  >
                    <el-icon><Timer v-if="submitting || streamActive || anyStreamingTurn" /><CircleCheck v-else /></el-icon>
                    <span>{{
                      submitting
                        ? '面试官分析中…'
                        : anyStreamingTurn || streamActive
                          ? '等待面试官回复…'
                          : '提交回答'
                    }}</span>
                  </button>
                </div>
              </div>
              <p v-if="actionError" class="composer-error" role="alert" data-testid="answer-error">
                <el-icon><Warning /></el-icon>
                <span>{{ actionError }}</span>
              </p>
            </template>

            <template v-else-if="status === 'awaiting_hr'">
              <div class="result-cta" data-testid="room-awaiting-hr">
                <div>
                  <p class="result-title">面试已结束 · 终评报告已生成</p>
                  <p class="result-sub">
                    当前待 HR 决策{{ pendingRounds > 0 ? `（已待定 ${pendingRounds} 次）` : '' }}。请前往终评报告查看逐题引用与维度评分，并提交
                    通过 / 待定 / 淘汰决策；终局决策会写入 decision_feedback 并锁定场次。
                  </p>
                </div>
                <div class="result-actions">
                  <button type="button" class="btn-primary" data-testid="goto-report" @click="goReport">
                    <el-icon><Document /></el-icon>
                    <span>查看终评报告并决策</span>
                  </button>
                  <button type="button" class="btn-ghost" @click="goList">返回面试列表</button>
                </div>
              </div>
            </template>

            <template v-else-if="status === 'completed'">
              <div class="result-cta" data-testid="room-completed">
                <div>
                  <p class="result-title">面试已完成 · HR 已终局（{{ hrDecisionText }}）</p>
                  <p class="result-sub">终局决策已写入 decision_feedback，当前场次与报告均为只读。</p>
                </div>
                <div class="result-actions">
                  <button type="button" class="btn-primary" data-testid="goto-report" @click="goReport">
                    <el-icon><Document /></el-icon>
                    <span>查看终评报告</span>
                  </button>
                  <button type="button" class="btn-ghost" @click="goList">返回面试列表</button>
                </div>
              </div>
            </template>

            <template v-else>
              <div class="result-cta" data-testid="room-other-state">
                <div>
                  <p class="result-title">当前状态：{{ status }}，暂不可作答</p>
                  <p class="result-sub">{{ errorText || '请刷新同步最新状态；如问题持续，可返回面试列表新建场次。' }}</p>
                </div>
                <div class="result-actions">
                  <button type="button" class="btn-ghost" @click="refreshNow">刷新状态</button>
                  <button v-if="hasReport" type="button" class="btn-soft" @click="goReport">查看终评报告</button>
                </div>
              </div>
            </template>
          </footer>
        </section>

        <!-- 右：实时面板 -->
        <aside class="side-panel" data-testid="realtime-panel">
          <!-- 控制台 -->
          <section class="card side-card">
            <div class="side-head">
              <div>
                <p class="eyebrow">实时状态</p>
                <h2>面试控制台</h2>
              </div>
              <span class="conn-pill" :class="`tone-${streamTone}`" data-testid="stream-status">
                <el-icon><Connection /></el-icon>
                <span>{{ streamTone === 'ok' ? '实时同步' : streamTone === 'warn' ? '连接中' : '事件流异常' }}</span>
              </span>
            </div>
            <p class="conn-detail" data-testid="stream-status-detail">{{ streamStatusText }}</p>

            <div class="panel-block">
              <div class="panel-row-between">
                <span class="panel-label">轮次进度</span>
                <span class="panel-value" data-testid="panel-turn-progress">{{ currentTurnNo }} / {{ totalTurnsMax || '—' }}</span>
              </div>
              <div class="meter" role="progressbar" :aria-valuenow="currentTurnNo" aria-valuemin="0" :aria-valuemax="totalTurnsMax || 1">
                <span :style="{ width: `${totalTurnsMax ? Math.min(100, Math.round((currentTurnNo / totalTurnsMax) * 100)) : 0}%` }"></span>
              </div>
              <div class="panel-row-between">
                <span class="panel-label">当前阶段</span>
                <span class="panel-value" data-testid="panel-phase">{{ view.phase || '—' }}</span>
              </div>
            </div>

            <div class="panel-block">
              <p class="panel-label">当前题</p>
              <div v-if="currentQuestion" class="panel-question" data-testid="panel-current-question">
                <div class="panel-question-head">
                  <span class="q-chip">第 {{ currentQuestion.turn_no }} 轮</span>
                  <span class="q-chip is-soft" v-if="currentQuestion.id">{{ currentQuestion.id }}</span>
                  <span class="q-chip is-soft" v-if="currentQuestion.category">{{ currentQuestion.category }}</span>
                </div>
                <p class="panel-question-text">{{ currentQuestion.question }}</p>
              </div>
              <p v-else class="panel-empty" data-testid="panel-current-question">
                {{ isAwaitingAnswer ? '等待后端下发题目…' : '面试已结束，无待回答题目。' }}
              </p>
            </div>

            <div class="panel-block">
              <div class="panel-row-between">
                <span class="panel-label">追问预算</span>
                <span class="panel-value" data-testid="panel-followup">
                  本轮 {{ followUpUsed }} / {{ followUpMax }} 次 · 累计 {{ followUpTotal }} 次
                </span>
              </div>
              <div class="followup-dots" aria-hidden="true">
                <span
                  v-for="idx in Math.max(1, followUpMax)"
                  :key="idx"
                  class="followup-dot"
                  :class="{ 'is-used': idx <= followUpUsed }"
                ></span>
              </div>
              <p class="panel-hint">每题最多追问 {{ followUpMax }} 次；超额或越权计划会被后端校验拒绝并由确定性兜底计划接管。</p>
            </div>

            <button type="button" class="btn-ghost side-reconnect" data-testid="stream-reconnect" @click="handleReconnect">
              <el-icon><Connection /></el-icon>
              <span>重连事件流（Last-Event-ID）</span>
            </button>
          </section>

          <!-- 实时维度分 -->
          <section class="card side-card" data-testid="live-scores">
            <div class="side-head">
              <div>
                <p class="eyebrow">实时评分</p>
                <h2>维度覆盖与得分</h2>
              </div>
              <span class="coverage-chip" data-testid="panel-coverage">
                {{ coverage.covered }} / {{ coverage.total }} 维
              </span>
            </div>
            <div class="meter" role="progressbar" :aria-valuenow="coveragePct" aria-valuemin="0" aria-valuemax="100">
              <span class="is-success" :style="{ width: `${coveragePct}%` }"></span>
            </div>
            <p class="panel-hint">仅在回答有可回验证据时计分；未覆盖维度记为「未充分考察」，不补造分数。</p>

            <div v-if="dimensionItems.length" class="dim-list">
              <div
                v-for="item in dimensionItems"
                :key="item.dimension_id"
                class="dim-row"
                :class="{ 'is-latest': latestEvalIds.has(item.dimension_id), 'is-uncovered': item.score === null }"
                :data-testid="`live-dim-${item.dimension_id}`"
              >
                <div class="dim-name">
                  <span class="mono dim-id">{{ item.dimension_id }}</span>
                  <span class="dim-label">{{ item.name }}</span>
                  <span v-if="latestEvalIds.has(item.dimension_id)" class="latest-dot" title="最近一轮已评分">本轮</span>
                </div>
                <div class="dim-bar" aria-hidden="true">
                  <span
                    :class="`tone-${scoreTone(item.score)}`"
                    :style="{ width: `${item.score === null ? 0 : Math.max(0, Math.min(100, item.score * 10))}%` }"
                  ></span>
                </div>
                <span class="dim-score" :class="`tone-${scoreTone(item.score)}`">
                  {{ item.score === null ? '未考察' : item.score.toFixed(1) }}
                </span>
              </div>
            </div>
            <StatePanel
              v-else
              variant="info"
              compact
              title="实时评分待生成"
              description="面试开始并完成首轮回答后，这里会展示 11 维实时均分与覆盖度。"
            />

            <div v-if="liveEvaluation" class="latest-eval" data-testid="panel-live-eval">
              <p class="panel-label">最近一轮评分 · 第 {{ liveEvaluation.turn_no }} 轮（{{ liveEvaluation.question_id }}）</p>
              <div class="latest-eval-chips">
                <span
                  v-for="item in liveEvaluation.dimension_scores"
                  :key="item.dimension_id"
                  class="eval-chip"
                  :class="`tone-${scoreTone(item.score)}`"
                >
                  {{ item.dimension_name || labelForDimension(item.dimension_id) }}
                  <strong>{{ item.score === null ? '未考察' : item.score.toFixed(1) }}</strong>
                </span>
                <span class="eval-chip" :class="`tone-${scoreTone(liveEvaluation.communication.score)}`">
                  沟通表达
                  <strong>{{
                    liveEvaluation.communication.score === null ? '未考察' : liveEvaluation.communication.score.toFixed(1)
                  }}</strong>
                </span>
              </div>
              <p v-if="liveEvaluation.unexamined_dimension_ids.length" class="panel-hint">
                未充分考察：{{ liveEvaluation.unexamined_dimension_ids.map(labelForDimension).join('、') }}
              </p>
            </div>
          </section>

          <!-- 记忆摘要 -->
          <section class="card side-card" data-testid="memory-panel">
            <div class="side-head">
              <div>
                <p class="eyebrow">本场记忆</p>
                <h2>记忆摘要</h2>
              </div>
              <span class="scope-chip" :title="`memory_scope=${memoryScope}`">本场隔离 · 不写全局</span>
            </div>
            <div class="memory-summary" data-testid="panel-memory-summary">
              <p v-if="memorySummary">{{ memorySummary }}</p>
              <p v-else class="panel-empty">尚无滚动摘要。每次回答分析后会抽取已确认事实并压缩为本场摘要，仅用于本场追问。</p>
            </div>
            <div v-if="memoryFacts.length" class="memory-facts" data-testid="panel-memory-facts">
              <p class="panel-label">已确认事实（最近 {{ Math.min(memoryFacts.length, 6) }} / {{ memoryFacts.length }} 条）</p>
              <ul>
                <li v-for="(fact, idx) in memoryFacts.slice(-6)" :key="`${fact.turn_no}-${idx}`">
                  <span class="fact-turn">第 {{ fact.turn_no }} 轮</span>
                  <span class="fact-qid mono" v-if="fact.question_id">{{ fact.question_id }}</span>
                  <span class="fact-text">{{ fact.fact }}</span>
                </li>
              </ul>
            </div>
            <p v-else class="panel-empty" data-testid="panel-memory-facts">暂无已确认事实；记忆按 interview_id 严格隔离。</p>
            <p class="panel-hint">记忆只存在于本场 state，不进入全局知识库，也不会被其它面试读取。</p>
          </section>

          <!-- 人设快照 -->
          <section class="card side-card" data-testid="persona-panel">
            <div class="side-head">
              <div>
                <p class="eyebrow">锁定快照</p>
                <h2>人设与配置</h2>
              </div>
              <StatusPill :status="view.persona_locked ? 'locked' : 'draft'" size="sm" />
            </div>
            <dl class="persona-dl">
              <div>
                <dt>人设</dt>
                <dd>{{ personaLabel }} <span class="mono">v{{ personaVersion }}</span></dd>
              </div>
              <div>
                <dt>角色 ID</dt>
                <dd class="mono">{{ view.persona_id || '—' }}</dd>
              </div>
              <div>
                <dt>人设 Prompt 哈希</dt>
                <dd class="mono" :title="promptHash">{{ shortPromptHash }}</dd>
              </div>
              <div>
                <dt>核心提示词</dt>
                <dd class="mono">v{{ personaCoreVersion }}</dd>
              </div>
            </dl>
            <p class="panel-hint">
              人设仅在 compose_reply 注入表达风格；analyze / plan / validate / evaluate 判断节点不读取人设。快照首轮回答前锁定，
              中段换角或恢复不会改变已锁人设，换角需新建场次。
            </p>
          </section>
        </aside>
      </div>
    </template>
  </div>
</template>

<style scoped>
.room-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}
.btn-ghost,
.btn-soft,
.btn-primary,
.btn-danger-ghost {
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
.btn-danger-ghost {
  border: 1px solid var(--c-danger-border);
  background: var(--c-surface);
  color: var(--c-danger);
}
.btn-danger-ghost:hover:not(:disabled) {
  background: var(--c-danger-soft);
}
.btn-ghost:disabled,
.btn-soft:disabled,
.btn-primary:disabled,
.btn-danger-ghost:disabled {
  opacity: 0.55;
  cursor: not-allowed;
  box-shadow: none;
}
.btn-ghost:focus-visible,
.btn-soft:focus-visible,
.btn-primary:focus-visible,
.btn-danger-ghost:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring);
}
.room-loading,
.room-error {
  padding: var(--space-6);
}
.room-top {
  padding: var(--space-4) var(--space-5);
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: var(--space-4);
  flex-wrap: wrap;
}
.room-top-left {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.back-link {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  width: fit-content;
  padding: 0;
  border: none;
  background: transparent;
  color: var(--c-text-secondary);
  font-size: var(--text-xs);
  font-weight: 600;
  cursor: pointer;
}
.back-link:hover {
  color: var(--c-primary-strong);
}
.back-link:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring);
  border-radius: 4px;
}
.room-title-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.room-title-line h1 {
  margin: 0;
  font-size: var(--text-2xl);
  font-weight: 800;
  letter-spacing: -0.02em;
  color: var(--c-text);
}
.room-title-line h1 .mono {
  font-family: var(--font-mono);
  font-size: 0.9em;
  color: var(--c-primary-strong);
}
.title-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 10px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--c-border);
  background: var(--c-surface-soft);
  color: var(--c-text-secondary);
  font-size: var(--text-xs);
  font-weight: 600;
}
.title-chip.is-lock {
  border-color: var(--c-success-border);
  background: var(--c-success-soft);
  color: var(--c-success);
}
.room-sub {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  line-height: var(--leading-normal);
  overflow-wrap: anywhere;
}
.room-sub .mono {
  font-family: var(--font-mono);
  font-size: 11px;
}
.room-top-right {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}
.room-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.7fr) minmax(320px, 0.9fr);
  gap: var(--space-4);
  align-items: start;
}
.chat-card {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 194px);
  min-height: 620px;
  max-height: 1040px;
  overflow: hidden;
}
.chat-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-4) var(--space-5);
  border-bottom: 1px solid var(--c-border);
  flex-wrap: wrap;
}
.chat-head h2 {
  margin: 2px 0 0;
  font-size: var(--text-lg);
  color: var(--c-text);
}
.chat-head-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.chat-count {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}
.stream-live {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--c-border);
  background: var(--c-surface-soft);
  font-size: 11px;
  font-weight: 600;
  color: var(--c-text-secondary);
}
.stream-live i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--c-border-strong);
}
.stream-live.tone-ok {
  border-color: var(--c-success-border);
  background: var(--c-success-soft);
  color: var(--c-success);
}
.stream-live.tone-ok i {
  background: var(--c-success);
}
.stream-live.tone-warn {
  border-color: var(--c-warning-border);
  background: var(--c-warning-soft);
  color: var(--c-warning);
}
.stream-live.tone-warn i {
  background: var(--c-warning);
}
.stream-live.tone-bad {
  border-color: var(--c-danger-border);
  background: var(--c-danger-soft);
  color: var(--c-danger);
}
.stream-live.tone-bad i {
  background: var(--c-danger);
}
.stream-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 16px;
  background: var(--c-danger-soft);
  border-bottom: 1px solid var(--c-danger-border);
  color: var(--c-danger);
  font-size: var(--text-xs);
  line-height: var(--leading-normal);
  flex-wrap: wrap;
}
.chat-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: var(--space-5);
  display: flex;
  flex-direction: column;
  gap: var(--space-5);
  background: linear-gradient(180deg, #fbfcff 0%, #f6f8fd 100%);
}
.opening-card {
  margin: auto;
  max-width: 620px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  text-align: center;
  padding: var(--space-6) var(--space-4);
}
.opening-avatar {
  width: 58px;
  height: 58px;
  border-radius: 18px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--grad-brand);
  color: #fff;
  font-size: 24px;
  font-weight: 800;
  box-shadow: 0 10px 26px rgba(59, 130, 246, 0.28);
}
.opening-title {
  margin: 4px 0 0;
  font-size: var(--text-lg);
  font-weight: 700;
  color: var(--c-text);
}
.opening-desc {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--c-text-secondary);
  line-height: var(--leading-normal);
}
.opening-question {
  margin-top: 8px;
  width: 100%;
  text-align: left;
  padding: var(--space-4);
  border-radius: var(--radius-md);
  border: 1px solid var(--c-primary-border);
  background: var(--c-surface);
  box-shadow: var(--shadow-card);
}
.opening-q-head {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
}
.opening-q-text {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 600;
  color: var(--c-text);
  line-height: var(--leading-normal);
}
.q-chip {
  display: inline-flex;
  align-items: center;
  padding: 1px 8px;
  border-radius: var(--radius-pill);
  font-size: 11px;
  font-weight: 700;
  color: var(--c-primary-strong);
  background: var(--c-primary-soft);
  border: 1px solid var(--c-primary-border);
  white-space: nowrap;
}
.q-chip.is-soft {
  color: var(--c-text-secondary);
  background: var(--c-surface-soft);
  border-color: var(--c-border);
}
.turn-block {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.turn-question {
  padding: 10px 14px;
  border-radius: var(--radius-md);
  background: var(--c-surface);
  border: 1px solid var(--c-border);
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.03);
}
.turn-question-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 5px;
}
.turn-no {
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.02em;
  color: var(--c-text-secondary);
  text-transform: uppercase;
}
.action-tag {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 8px;
  border-radius: var(--radius-pill);
  color: var(--c-violet);
  background: var(--c-violet-soft);
  border: 1px solid var(--c-violet-border);
}
.qid-tag {
  font-size: 10px;
  color: var(--c-text-muted);
}
.fallback-tag {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 8px;
  border-radius: var(--radius-pill);
  color: var(--c-warning);
  background: var(--c-warning-soft);
  border: 1px solid var(--c-warning-border);
}
.turn-question-text {
  margin: 0;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--c-text);
  line-height: var(--leading-normal);
}
.bubble-row {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  max-width: 94%;
}
.bubble-row.is-candidate {
  align-self: flex-end;
  flex-direction: row-reverse;
}
.bubble-row.is-interviewer {
  align-self: flex-start;
}
.bubble-avatar {
  flex: none;
  width: 32px;
  height: 32px;
  border-radius: 10px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 800;
  color: #fff;
}
.bubble-avatar.is-candidate {
  background: linear-gradient(135deg, #64748b 0%, #475569 100%);
}
.bubble-avatar.is-interviewer {
  background: var(--grad-brand);
}
.bubble-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.bubble-row.is-candidate .bubble-main {
  align-items: flex-end;
}
.bubble-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  color: var(--c-text-muted);
}
.bubble-role {
  font-weight: 700;
  color: var(--c-text-secondary);
}
.bubble-sub {
  color: var(--c-text-faint);
}
.bubble {
  padding: 10px 14px;
  border-radius: 14px;
  font-size: var(--text-sm);
  line-height: var(--leading-normal);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.bubble.is-candidate {
  background: var(--c-primary);
  color: #fff;
  border-top-right-radius: 4px;
  max-width: 100%;
}
.bubble.is-interviewer {
  background: var(--c-surface);
  border: 1px solid var(--c-border);
  color: var(--c-text);
  border-top-left-radius: 4px;
  max-width: 100%;
  box-shadow: 0 4px 14px rgba(15, 23, 42, 0.04);
}
.bubble.is-interviewer.is-streaming {
  border-color: var(--c-primary-border);
  background: linear-gradient(180deg, #ffffff 0%, #f8fbff 100%);
}
.bubble-empty {
  color: var(--c-text-faint);
  font-size: var(--text-xs);
}
.caret {
  display: inline-block;
  width: 2px;
  height: 1.05em;
  vertical-align: -2px;
  margin-left: 2px;
  background: var(--c-primary);
  animation: caret-blink 0.9s steps(1, end) infinite;
}
@keyframes caret-blink {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0;
  }
}
.typing {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--c-text-muted);
  font-size: var(--text-xs);
}
.typing i {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--c-primary);
  opacity: 0.35;
  animation: typing-dot 1.1s infinite ease-in-out;
}
.typing i:nth-child(2) {
  animation-delay: 0.15s;
}
.typing i:nth-child(3) {
  animation-delay: 0.3s;
}
.typing span {
  margin-left: 4px;
}
@keyframes typing-dot {
  0%,
  80%,
  100% {
    opacity: 0.25;
    transform: translateY(0);
  }
  40% {
    opacity: 1;
    transform: translateY(-2px);
  }
}
.eval-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding-top: 2px;
}
.eval-title {
  font-size: 11px;
  font-weight: 700;
  color: var(--c-text-muted);
}
.eval-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--c-border);
  background: var(--c-surface);
  font-size: 11px;
  color: var(--c-text-secondary);
  line-height: 1.5;
  max-width: 100%;
}
.eval-chip strong {
  font-weight: 800;
}
.eval-chip.tone-ok,
.eval-detail-score.tone-ok {
  color: var(--c-success);
}
.eval-chip.tone-warn,
.eval-detail-score.tone-warn {
  color: var(--c-warning);
}
.eval-chip.tone-bad,
.eval-detail-score.tone-bad {
  color: var(--c-danger);
}
.eval-chip.tone-none,
.eval-detail-score.tone-none {
  color: var(--c-text-muted);
}
.eval-chip.tone-ok {
  background: var(--c-success-soft);
  border-color: var(--c-success-border);
}
.eval-chip.tone-warn {
  background: var(--c-warning-soft);
  border-color: var(--c-warning-border);
}
.eval-chip.tone-bad {
  background: var(--c-danger-soft);
  border-color: var(--c-danger-border);
}
.eval-toggle {
  font-size: 11px;
}
.eval-detail {
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  border: 1px dashed var(--c-border-strong);
  background: var(--c-surface-soft);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.eval-detail-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 14px;
}
.eval-detail-item {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  font-size: var(--text-xs);
}
.eval-detail-name {
  color: var(--c-text-secondary);
}
.eval-detail-score {
  font-weight: 700;
  white-space: nowrap;
}
.eval-detail-score em {
  font-style: normal;
  font-size: 10px;
  color: var(--c-text-muted);
  margin-left: 4px;
}
.eval-detail-foot {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  font-size: 11px;
  color: var(--c-text-muted);
  border-top: 1px dashed var(--c-border);
  padding-top: 7px;
}
.eval-detail-note {
  color: var(--c-text-faint);
}
.system-note {
  align-self: center;
  padding: 4px 12px;
  border-radius: var(--radius-pill);
  background: var(--c-surface);
  border: 1px solid var(--c-border);
  color: var(--c-text-muted);
  font-size: 11px;
}
.hr-bubble {
  display: flex;
  gap: 10px;
  padding: 12px 14px;
  border-radius: var(--radius-md);
  border: 1px solid var(--c-warning-border);
  background: var(--c-warning-soft);
}
.hr-badge {
  flex: none;
  width: 30px;
  height: 30px;
  border-radius: 9px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--c-warning);
  color: #fff;
  font-size: 11px;
  font-weight: 800;
}
.hr-bubble-main {
  min-width: 0;
}
.hr-content {
  margin: 0;
  font-size: var(--text-sm);
  font-weight: 600;
  color: #78350f;
  line-height: var(--leading-normal);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.hr-time {
  margin: 3px 0 0;
  font-size: 11px;
  color: var(--c-text-muted);
}
.composer {
  flex: none;
  border-top: 1px solid var(--c-border);
  padding: var(--space-4) var(--space-5);
  background: var(--c-surface);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.composer-question {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 7px 10px;
  border-radius: var(--radius-sm);
  background: var(--c-primary-soft);
  border: 1px solid var(--c-primary-border);
}
.composer-q-tag {
  flex: none;
  font-size: 10px;
  font-weight: 700;
  padding: 2px 7px;
  border-radius: var(--radius-pill);
  background: var(--c-surface);
  border: 1px solid var(--c-primary-border);
  color: var(--c-primary-strong);
  white-space: nowrap;
}
.composer-question p {
  margin: 0;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--c-text);
  line-height: 1.55;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.composer-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: var(--space-3);
  flex-wrap: wrap;
}
.composer-head label {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text);
}
.composer-hint {
  font-size: 11px;
  color: var(--c-text-muted);
}
.composer-input {
  width: 100%;
  min-height: 80px;
  max-height: 180px;
  resize: vertical;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--c-border);
  background: var(--c-surface);
  color: var(--c-text);
  font-family: inherit;
  font-size: var(--text-sm);
  line-height: var(--leading-normal);
  transition: border-color var(--transition-fast), box-shadow var(--transition-fast);
}
.composer-input:focus {
  outline: none;
  border-color: var(--c-primary);
  box-shadow: var(--focus-ring);
}
.composer-input:disabled {
  background: var(--c-surface-soft);
  color: var(--c-text-muted);
}
.composer-foot {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: var(--space-3);
  flex-wrap: wrap;
}
.composer-count {
  font-size: 11px;
  color: var(--c-text-faint);
}
.composer-actions {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-left: auto;
}
.composer-error {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 0;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--c-danger-soft);
  border: 1px solid var(--c-danger-border);
  color: var(--c-danger);
  font-size: var(--text-xs);
  line-height: var(--leading-normal);
}
.composer-error .el-icon {
  flex: none;
  margin-top: 2px;
}
.result-cta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: var(--space-4);
  flex-wrap: wrap;
}
.result-title {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 700;
  color: var(--c-text);
}
.result-sub {
  margin: 4px 0 0;
  font-size: var(--text-xs);
  color: var(--c-text-secondary);
  line-height: var(--leading-normal);
  max-width: 70ch;
}
.result-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}
.side-panel {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  position: sticky;
  top: var(--space-4);
}
.side-card {
  padding: var(--space-4) var(--space-5);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.side-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: var(--space-3);
}
.side-head h2 {
  margin: 2px 0 0;
  font-size: var(--text-md);
  color: var(--c-text);
}
.conn-pill {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 9px;
  border-radius: var(--radius-pill);
  font-size: 11px;
  font-weight: 700;
  border: 1px solid var(--c-border);
  background: var(--c-surface-soft);
  color: var(--c-text-secondary);
}
.conn-pill.tone-ok {
  color: var(--c-success);
  background: var(--c-success-soft);
  border-color: var(--c-success-border);
}
.conn-pill.tone-warn {
  color: var(--c-warning);
  background: var(--c-warning-soft);
  border-color: var(--c-warning-border);
}
.conn-pill.tone-bad {
  color: var(--c-danger);
  background: var(--c-danger-soft);
  border-color: var(--c-danger-border);
}
.conn-detail {
  margin: 0;
  font-size: 11px;
  color: var(--c-text-muted);
  line-height: var(--leading-normal);
  overflow-wrap: anywhere;
}
.panel-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 10px;
  border-top: 1px solid var(--c-border);
}
.panel-row-between {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.panel-label {
  margin: 0;
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-secondary);
}
.panel-value {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text);
}
.meter {
  height: 6px;
  border-radius: 999px;
  background: var(--c-surface-hover);
  overflow: hidden;
}
.meter > span {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: var(--grad-brand);
  transition: width var(--transition-base);
}
.meter > span.is-success {
  background: linear-gradient(90deg, #10b981 0%, #059669 100%);
}
.panel-question {
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.panel-question-head {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.panel-question-text {
  margin: 0;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--c-text);
  line-height: var(--leading-normal);
}
.panel-empty {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  line-height: var(--leading-normal);
}
.panel-hint {
  margin: 0;
  font-size: 11px;
  color: var(--c-text-muted);
  line-height: 1.55;
}
.followup-dots {
  display: flex;
  gap: 5px;
}
.followup-dot {
  width: 20px;
  height: 6px;
  border-radius: 999px;
  background: var(--c-border);
}
.followup-dot.is-used {
  background: var(--c-warning);
}
.side-reconnect {
  width: 100%;
  padding: 7px 10px;
  font-size: var(--text-xs);
}
.coverage-chip,
.scope-chip {
  flex: none;
  font-size: 11px;
  font-weight: 700;
  padding: 3px 9px;
  border-radius: var(--radius-pill);
  white-space: nowrap;
}
.coverage-chip {
  color: var(--c-primary-strong);
  background: var(--c-primary-soft);
  border: 1px solid var(--c-primary-border);
}
.scope-chip {
  color: var(--c-success);
  background: var(--c-success-soft);
  border: 1px solid var(--c-success-border);
}
.dim-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.dim-row {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(48px, 0.8fr) 46px;
  gap: 8px;
  align-items: center;
  padding: 3px 5px;
  border-radius: 6px;
}
.dim-row.is-latest {
  background: var(--c-primary-soft);
}
.dim-name {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  font-size: 11px;
}
.dim-id {
  font-size: 10px;
  color: var(--c-text-faint);
  flex: none;
}
.dim-label {
  color: var(--c-text-secondary);
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.latest-dot {
  flex: none;
  font-size: 9px;
  font-weight: 800;
  padding: 0 4px;
  border-radius: 4px;
  color: var(--c-primary-strong);
  background: var(--c-surface);
  border: 1px solid var(--c-primary-border);
}
.dim-bar {
  height: 5px;
  border-radius: 999px;
  background: var(--c-surface-hover);
  overflow: hidden;
}
.dim-bar > span {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: var(--c-border-strong);
}
.dim-bar > span.tone-ok {
  background: var(--c-success);
}
.dim-bar > span.tone-warn {
  background: var(--c-warning);
}
.dim-bar > span.tone-bad {
  background: var(--c-danger);
}
.dim-score {
  font-size: 11px;
  font-weight: 800;
  text-align: right;
  white-space: nowrap;
}
.dim-score.tone-ok {
  color: var(--c-success);
}
.dim-score.tone-warn {
  color: var(--c-warning);
}
.dim-score.tone-bad {
  color: var(--c-danger);
}
.dim-score.tone-none {
  color: var(--c-text-faint);
  font-weight: 600;
}
.latest-eval {
  margin-top: 4px;
  padding-top: 10px;
  border-top: 1px dashed var(--c-border);
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.latest-eval-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.memory-summary {
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
}
.memory-summary p {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--c-text-secondary);
  line-height: var(--leading-normal);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.memory-facts ul {
  margin: 6px 0 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.memory-facts li {
  display: flex;
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 5px;
  font-size: 11px;
  line-height: 1.55;
  color: var(--c-text-secondary);
}
.fact-turn {
  flex: none;
  font-weight: 700;
  padding: 0 6px;
  border-radius: 4px;
  color: var(--c-violet);
  background: var(--c-violet-soft);
  border: 1px solid var(--c-violet-border);
}
.fact-qid {
  flex: none;
  font-size: 10px;
  color: var(--c-text-faint);
}
.fact-text {
  overflow-wrap: anywhere;
}
.persona-dl {
  margin: 0;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 14px;
}
.persona-dl dt {
  font-size: 10px;
  color: var(--c-text-muted);
  margin-bottom: 2px;
}
.persona-dl dd {
  margin: 0;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--c-text);
  overflow-wrap: anywhere;
}
.persona-dl dd.mono {
  font-family: var(--font-mono);
  font-size: 11px;
}
@media (max-width: 1100px) {
  .room-grid {
    grid-template-columns: 1fr;
  }
  .chat-card {
    height: 74vh;
    min-height: 560px;
    max-height: 820px;
  }
  .side-panel {
    position: static;
  }
}
@media (max-width: 720px) {
  .bubble-row {
    max-width: 100%;
  }
  .eval-detail-grid {
    grid-template-columns: 1fr;
  }
  .room-title-line h1 {
    font-size: var(--text-xl);
  }
  .persona-dl {
    grid-template-columns: 1fr;
  }
}
</style>
