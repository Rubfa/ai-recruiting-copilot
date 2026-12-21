<script setup lang="ts">
/**
 * 上传与候选人排行：
 * 1) 上传简历（PDF/DOCX/MD/TXT）→ 后端解析、脱敏注入检查 → 创建筛选 → 生成 11 维匹配报告；
 * 2) 按总分/状态/岗位/维度/Flag 筛选候选人排行，跳转匹配报告或题单。
 * 页面只呈现后端结果，不计算分数、不推断结论。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  ArrowRight,
  CircleClose,
  DocumentAdd,
  Refresh,
  Search,
  UploadFilled,
} from '@element-plus/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import StatePanel from '@/components/StatePanel.vue'
import StatusPill from '@/components/StatusPill.vue'
import { cancelScreening, createScreening, getScreeningReport, listJobs, listScreenings, uploadResume } from '@/api'
import { ApiClientError, errorMessage } from '@/api/client'
import type { JobRecord, MatchReport, ScreeningRow } from '@/api/types'
import { RUBRIC_DIMENSIONS, flagLabel } from '@/utils/rubric'
import { rowErrorText } from '@/utils/screeningError'
import { isActiveJobStatus, jobStageLabel } from '@/utils/screeningJob'

const route = useRoute()
const router = useRouter()

const ALLOWED_SUFFIXES = ['.pdf', '.docx', '.md', '.txt']
const MAX_FILE_BYTES = 10 * 1024 * 1024

interface UploadBatchItem {
  /** 简历文件名。 */
  name: string
  /** 本份是否上传并创建筛选成功。 */
  ok: boolean
  /** 成功提示或失败原因。 */
  message: string
  /** 成功时后端返回的申请编号。 */
  applicationId?: string
  /** 成功时的筛选运行版本。 */
  runVersion?: number
}

const loading = ref(true)
const error = ref('')
const jobs = ref<JobRecord[]>([])
const rows = ref<ScreeningRow[]>([])
const reports = ref<Record<string, MatchReport>>({})

// 筛选条件
const keyword = ref('')
const jobFilter = ref('')
const statusFilter = ref('')
const dimensionFilter = ref('')
const sortBy = ref<'total_desc' | 'updated_desc' | 'total_asc'>('total_desc')

// 上传表单
const fileInput = ref<HTMLInputElement | null>(null)
const uploadPanel = ref<HTMLElement | null>(null)
// 选中的文件队列：单文件沿用原有自动跳转报告流程，多文件走并发批量上传。
const pickedFiles = ref<File[]>([])
const uploadJobId = ref('')
const uploadAppId = ref('')
const dragOver = ref(false)
const uploading = ref(false)
const uploadError = ref('')
const uploadStage = ref<'idle' | 'uploading' | 'screening' | 'done'>('idle')
const progress = ref(0)
const BATCH_CONCURRENCY = 3
const batchTotal = ref(0)
const batchDone = ref(0)
const batchActiveNames = ref<string[]>([])
const batchSummary = ref<{ total: number; ok: number; failed: number; items: UploadBatchItem[] } | null>(
  null,
)

const STATUS_OPTIONS = [
  { value: 'awaiting_hr', label: '待 HR 决策' },
  { value: 'completed', label: '已完成' },
  { value: 'rejected_hard_gate', label: '硬门槛未通过' },
  { value: 'needs_manual_education', label: '学历待人工复核' },
  { value: 'rejected_by_hr', label: 'HR 已驳回' },
  { value: 'unqualified', label: '校验未通过' },
  { value: 'pending', label: '待处理' },
  { value: 'error', label: '运行失败' },
]

const stageText = computed(() => {
  const isBatch = batchTotal.value > 1
  if (isBatch) {
    if (uploadStage.value === 'done' && batchSummary.value) {
      return `批量处理完成：成功 ${batchSummary.value.ok} 份，失败 ${batchSummary.value.failed} 份`
    }
    if (uploadStage.value !== 'idle') {
      const active = batchActiveNames.value.length
        ? `，进行中 ${batchActiveNames.value.length} 份（${batchActiveNames.value.join('、')}）`
        : ''
      return `并发处理中（并发 ${BATCH_CONCURRENCY} 路）：已完成 ${batchDone.value}/${batchTotal.value} 份${active}，正在解析并生成 11 维匹配报告…`
    }
    return ''
  }
  if (uploadStage.value === 'uploading') {
    return '正在上传并解析简历（脱敏与注入检查由后端完成）…'
  }
  if (uploadStage.value === 'screening') {
    return '简历解析完成，正在生成 11 维匹配报告…'
  }
  if (uploadStage.value === 'done') {
    return '上传与筛选创建完成，即将打开匹配报告…'
  }
  return ''
})

const jobTitleMap = computed(() => {
  const map: Record<string, string> = {}
  for (const job of jobs.value) map[job.job_id] = job.title
  return map
})

function rowKey(row: ScreeningRow): string {
  return `${row.application_id}:${row.run_version}`
}

function reportFor(row: ScreeningRow): MatchReport | undefined {
  return reports.value[rowKey(row)]
}

function jobTitle(row: ScreeningRow): string {
  return row.job_title || jobTitleMap.value[String(row.job_id || '')] || row.job_id || '—'
}

function candidateFile(row: ScreeningRow): string {
  return row.filename || row.resume_doc_id || '—'
}

function rowFlags(row: ScreeningRow): string[] {
  const report = reportFor(row)
  const flags = [...(report?.flags || [])]
  if (report?.injection_hits?.length) flags.push('prompt_injection_detected')
  return flags
}

function rowInjectionCount(row: ScreeningRow): number {
  return reportFor(row)?.injection_hits?.length || 0
}

function rowDimension(row: ScreeningRow, dimId: string) {
  return reportFor(row)?.dimensions?.find((dim) => dim.id === dimId)
}

function hitDimensionFilter(row: ScreeningRow): boolean {
  if (!dimensionFilter.value) return true
  if (dimensionFilter.value === '__flag__') return rowFlags(row).length > 0 || rowInjectionCount(row) > 0
  const dim = rowDimension(row, dimensionFilter.value)
  if (!dim) return false
  if (dim.status && dim.status !== 'scored') return true
  if (dim.score !== null && dim.score !== undefined && Number(dim.score) < 5) return true
  return Boolean(dim.gap && String(dim.gap).trim())
}

const filteredRows = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  const list = rows.value.filter((row) => {
    if (jobFilter.value && row.job_id !== jobFilter.value) return false
    if (statusFilter.value && row.status !== statusFilter.value) return false
    if (!hitDimensionFilter(row)) return false
    if (kw) {
      const haystack = [row.application_id, row.resume_doc_id, row.filename, jobTitle(row)]
        .filter(Boolean)
        .join(' ')
        .toLowerCase()
      if (!haystack.includes(kw)) return false
    }
    return true
  })
  const score = (row: ScreeningRow): number => {
    if (row.total === null || row.total === undefined) return -1
    return Number(row.total)
  }
  return [...list].sort((a, b) => {
    if (sortBy.value === 'updated_desc') {
      return String(b.updated_at || '').localeCompare(String(a.updated_at || ''))
    }
    if (sortBy.value === 'total_asc') {
      const av = score(a)
      const bv = score(b)
      if (av < 0 && bv < 0) return 0
      if (av < 0) return 1
      if (bv < 0) return -1
      return av - bv
    }
    const av = score(a)
    const bv = score(b)
    if (av === bv) return String(b.updated_at || '').localeCompare(String(a.updated_at || ''))
    return bv - av
  })
})

const summary = computed(() => {
  const awaitingHr = rows.value.filter((row) => row.status === 'awaiting_hr').length
  const scored = rows.value.filter((row) => typeof row.total === 'number').length
  const flagged = rows.value.filter((row) => rowFlags(row).length > 0).length
  return { total: rows.value.length, awaitingHr, scored, flagged }
})

const activeFilters = computed(
  () => Boolean(keyword.value.trim() || jobFilter.value || statusFilter.value || dimensionFilter.value),
)

function formatDate(value?: string): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number): string => String(n).padStart(2, '0')
  return `${date.getMonth() + 1}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`
}

const rowJobCancelling = ref('')
let jobPollTimer: number | null = null

function clearJobPoll(): void {
  if (jobPollTimer !== null) {
    window.clearTimeout(jobPollTimer)
    jobPollTimer = null
  }
}

function scheduleJobPoll(): void {
  clearJobPoll()
  const active = rows.value.some((row) => isActiveJobStatus(row.status))
  if (!active) return
  jobPollTimer = window.setTimeout(() => {
    jobPollTimer = null
    void refresh(true)
  }, 2000)
}

function rowStatusLabel(row: ScreeningRow): string {
  const labels: Record<string, string> = {
    queued: '排队中',
    running: '后台处理中',
    cancelling: '取消中',
    cancelled: '已取消',
  }
  return labels[String(row.status || '')] || ''
}

function rowStageText(row: ScreeningRow): string {
  if (!isActiveJobStatus(row.status)) return ''
  return jobStageLabel(row.stage)
}

async function handleCancelJob(row: ScreeningRow): Promise<void> {
  const key = rowKey(row)
  if (rowJobCancelling.value) return
  rowJobCancelling.value = key
  try {
    const res = await cancelScreening(row.application_id, row.run_version)
    ElMessage.success(res.status === 'cancelled' ? '任务已取消。' : '已请求取消，等待当前步骤安全退出…')
    await refresh(true)
  } catch (err) {
    ElMessage.error(errorMessage(err, '取消任务失败，请稍后重试。'))
  } finally {
    rowJobCancelling.value = ''
  }
}

async function handleRetryScreening(row: ScreeningRow): Promise<void> {
  if (!row.job_id || !row.resume_doc_id) {
    ElMessage.error('缺少岗位或简历编号，无法重试，请重新上传简历。')
    return
  }
  try {
    await createScreening({
      application_id: row.application_id,
      job_id: row.job_id,
      resume_doc_id: row.resume_doc_id,
    })
    ElMessage.success('已重新提交后台筛选任务')
    await refresh(true)
  } catch (err) {
    ElMessage.error(errorMessage(err, '重试筛选失败，请稍后重试。'))
  }
}

async function refresh(silent = false): Promise<void> {
  if (!silent) loading.value = true
  else clearJobPoll()
  error.value = ''
  try {
    const [jobsData, screeningsData] = await Promise.all([listJobs(false), listScreenings()])
    jobs.value = jobsData.jobs || []
    rows.value = screeningsData.screenings || []
    // 列表读模型暂未带 11 维明细；逐条读取报告用于排行榜的维度/Flag 筛选（失败静默降级）。
    // 硬门槛拦截/运行失败/异步任务排队或执行中没有匹配报告，跳过后端请求避免无意义 404/409。
    const noReportStatuses = new Set(['rejected_hard_gate', 'needs_manual_education', 'error', 'cancelled', 'queued', 'running', 'cancelling'])
    const entries = await Promise.all(
      rows.value.map(async (row) => {
        if (noReportStatuses.has(String(row.status || ''))) {
          return [rowKey(row), null] as const
        }
        try {
          const res = await getScreeningReport(row.application_id, row.run_version)
          return [rowKey(row), res.report] as const
        } catch {
          return [rowKey(row), null] as const
        }
      }),
    )
    const map: Record<string, MatchReport> = {}
    for (const [key, report] of entries) {
      if (report) map[key] = report
    }
    reports.value = map
  } catch (err) {
    error.value = errorMessage(err, '候选人排行加载失败')
  } finally {
    loading.value = false
    scheduleJobPoll()
  }
}

function scrollToUpload(): void {
  uploadError.value = ''
  uploadPanel.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  window.setTimeout(() => fileInput.value?.focus({ preventScroll: true }), 240)
}

function onFileChange(event: Event): void {
  const input = event.target as HTMLInputElement
  pickFiles(input.files)
  input.value = ''
}

function onDrop(event: DragEvent): void {
  dragOver.value = false
  pickFiles(event.dataTransfer?.files || null)
}

function pickFiles(fileList: FileList | File[] | null): void {
  uploadError.value = ''
  batchSummary.value = null
  const files = Array.from(fileList || [])
  if (!files.length) return
  const valid: File[] = []
  const invalid: string[] = []
  for (const file of files) {
    const lower = file.name.toLowerCase()
    const suffix = lower.slice(lower.lastIndexOf('.'))
    if (!ALLOWED_SUFFIXES.includes(suffix)) {
      invalid.push(file.name)
      continue
    }
    if (file.size > MAX_FILE_BYTES) {
      invalid.push(`${file.name}（超过 10MB）`)
      continue
    }
    valid.push(file)
  }
  pickedFiles.value = valid
  if (invalid.length) {
    uploadError.value = `已跳过 ${invalid.length} 个不支持的文件：${invalid.slice(0, 3).join('、')}${
      invalid.length > 3 ? ' 等' : ''
    }（仅支持 PDF / DOCX / MD / TXT，单个文件不超过 10MB）。`
  }
  if (!valid.length && !uploadError.value) {
    uploadError.value = '仅支持 PDF / DOCX / MD / TXT 格式的简历文件。'
  }
}

function clearPickedFile(): void {
  pickedFiles.value = []
  uploadError.value = ''
  uploadStage.value = 'idle'
  progress.value = 0
  batchTotal.value = 0
  batchDone.value = 0
  batchActiveNames.value = []
  batchSummary.value = null
}

function describeUploadError(err: unknown): string {
  if (err instanceof ApiClientError) {
    if (err.code === 'SCREENING_EXISTS') {
      return '该申请编号已存在筛选运行。请更换申请编号，或在下方排行中查看已有运行。'
    }
    if (err.code === 'UNSUPPORTED_FILE_TYPE') {
      return '仅支持 PDF / DOCX / MD / TXT 格式的简历文件。'
    }
    if (err.code === 'NETWORK_ERROR') {
      return '无法连接后端服务，请确认服务已启动后重试。'
    }
    return err.message || '上传或创建筛选失败，请稍后重试。'
  }
  return errorMessage(err, '上传或创建筛选失败，请稍后重试。')
}

async function handleUpload(): Promise<void> {
  if (uploading.value) return
  if (!pickedFiles.value.length) {
    uploadError.value = '请先选择简历文件。'
    return
  }
  if (!uploadJobId.value) {
    uploadError.value = '请选择目标岗位后再创建筛选。'
    return
  }
  if (pickedFiles.value.length > 1 && uploadAppId.value.trim()) {
    uploadError.value = '批量上传时申请编号由系统自动生成，请先清空「申请编号」再提交。'
    return
  }
  uploadError.value = ''
  uploading.value = true
  batchSummary.value = null
  const files = [...pickedFiles.value]
  batchTotal.value = files.length
  batchDone.value = 0
  batchActiveNames.value = []
  try {
    if (files.length === 1) {
      await handleSingleUpload(files[0])
    } else {
      await handleBatchUpload(files)
    }
  } finally {
    uploading.value = false
  }
}

async function handleSingleUpload(file: File): Promise<void> {
  progress.value = 16
  uploadStage.value = 'uploading'
  try {
    const uploaded = await uploadResume(file, uploadJobId.value)
    const doc = uploaded.document
    if (!doc?.doc_id) throw new Error('上传响应缺少简历文档编号，请稍后重试。')
    if (doc.parse_status && doc.parse_status !== 'parsed') {
      throw new Error(`简历解析未成功（状态：${doc.parse_status}），请检查文件内容后重试。`)
    }
    progress.value = 58
    uploadStage.value = 'screening'
    const appId = uploadAppId.value.trim()
    const created = await createScreening({
      job_id: uploadJobId.value,
      resume_doc_id: doc.doc_id,
      application_id: appId || undefined,
    })
    const createdAppId = created.application_id || appId
    if (!createdAppId) throw new Error('创建筛选响应缺少申请编号，请稍后刷新列表查看。')
    progress.value = 100
    uploadStage.value = 'done'
    ElMessage.success('简历已上传并创建筛选，正在打开匹配报告…')
    pickedFiles.value = []
    uploadAppId.value = ''
    await refresh()
    await router.push({
      path: `/reports/${encodeURIComponent(createdAppId)}`,
      query: { run_version: String(created.run_version || 1) },
    })
  } catch (err) {
    uploadError.value = describeUploadError(err)
    uploadStage.value = 'idle'
    progress.value = 0
  }
}

async function handleBatchUpload(files: File[]): Promise<void> {
  const jobId = uploadJobId.value
  const results: Array<UploadBatchItem | undefined> = new Array(files.length).fill(undefined)
  let nextIdx = 0
  uploadStage.value = 'screening'
  progress.value = 0

  async function processOne(index: number): Promise<void> {
    const file = files[index]
    batchActiveNames.value = [...batchActiveNames.value, file.name]
    try {
      const uploaded = await uploadResume(file, jobId)
      const doc = uploaded.document
      if (!doc?.doc_id) throw new Error('上传响应缺少简历文档编号，请稍后重试。')
      if (doc.parse_status && doc.parse_status !== 'parsed') {
        throw new Error(`简历解析未成功（状态：${doc.parse_status}），请检查文件内容后重试。`)
      }
      // 批量模式每份申请由后端自动生成独立申请编号。
      const created = await createScreening({ job_id: jobId, resume_doc_id: doc.doc_id })
      results[index] = {
        name: file.name,
        ok: true,
        message: '已创建筛选并生成匹配报告',
        applicationId: created.application_id,
        runVersion: created.run_version || 1,
      }
    } catch (err) {
      results[index] = { name: file.name, ok: false, message: describeUploadError(err) }
    } finally {
      batchActiveNames.value = batchActiveNames.value.filter((name) => name !== file.name)
      batchDone.value += 1
      progress.value = Math.round((batchDone.value / files.length) * 100)
    }
  }

  async function worker(): Promise<void> {
    while (true) {
      const current = nextIdx
      if (current >= files.length) return
      nextIdx += 1
      await processOne(current)
    }
  }

  await Promise.all(Array.from({ length: Math.min(BATCH_CONCURRENCY, files.length) }, () => worker()))
  const items = results.filter((item): item is UploadBatchItem => Boolean(item))
  const okCount = items.filter((item) => item.ok).length
  const failed = files.length - okCount
  batchSummary.value = { total: files.length, ok: okCount, failed, items }
  uploadStage.value = 'done'
  progress.value = 100
  pickedFiles.value = []
  uploadAppId.value = ''
  if (okCount) await refresh()
  if (okCount === files.length) {
    ElMessage.success(`批量上传完成：${okCount} 份简历已创建筛选。`)
  } else if (okCount > 0) {
    ElMessage.warning(`批量上传部分完成：成功 ${okCount} 份，失败 ${failed} 份。`)
  } else {
    ElMessage.error(`批量上传失败：${files.length} 份均未成功，请查看失败原因。`)
  }
}

function goReport(row: ScreeningRow): void {
  void router.push({
    path: `/reports/${encodeURIComponent(row.application_id)}`,
    query: { run_version: String(row.run_version) },
  })
}

function goQuestionSet(row: ScreeningRow): void {
  void router.push({
    path: `/question-sets/${encodeURIComponent(row.application_id)}`,
    query: { run_version: String(row.run_version) },
  })
}

function clearFilters(): void {
  keyword.value = ''
  jobFilter.value = ''
  statusFilter.value = ''
  dimensionFilter.value = ''
}

function goJobs(): void {
  void router.push('/jobs')
}

onMounted(async () => {
  if (typeof route.query.job_id === 'string') uploadJobId.value = route.query.job_id
  await refresh()
  if (!uploadJobId.value && jobs.value.length === 1) uploadJobId.value = jobs.value[0].job_id
})

onBeforeUnmount(() => {
  clearJobPoll()
})
</script>

<template>
  <div class="page candidates-page">
    <PageHeader
      eyebrow="简历入口 · 候选人排行"
      title="上传简历，跑出第一版匹配判断"
      description="每份简历上传后会完成解析、脱敏与提示词注入检查，再由后端规则计算 11 维匹配分与硬门槛结论；排行页只呈现证据与状态。"
    >
      <template #actions>
        <el-button :icon="Refresh" :loading="loading" data-testid="refresh-candidates" @click="refresh">
          刷新
        </el-button>
        <el-button type="primary" :icon="UploadFilled" data-testid="new-screening-btn" @click="scrollToUpload">
          新建筛选
        </el-button>
      </template>
    </PageHeader>

    <section class="stats-grid" aria-label="候选人概览">
      <div class="stat-card">
        <span class="stat-label">筛选运行</span>
        <span class="stat-value" data-testid="candidate-stat-total">{{ summary.total }}</span>
        <span class="stat-note">含历史版本与当前版本</span>
      </div>
      <div class="stat-card">
        <span class="stat-label">待 HR 决策</span>
        <span class="stat-value" data-testid="candidate-stat-awaiting">{{ summary.awaitingHr }}</span>
        <span class="stat-note">可进入匹配报告提交决策</span>
      </div>
      <div class="stat-card">
        <span class="stat-label">已有总分</span>
        <span class="stat-value">{{ summary.scored }}</span>
        <span class="stat-note">核心维证据不足时总分留空</span>
      </div>
      <div class="stat-card stat-warn">
        <span class="stat-label">带 Flag / 注入信号</span>
        <span class="stat-value" data-testid="candidate-stat-flagged">{{ summary.flagged }}</span>
        <span class="stat-note">命中降级、可选维记 0 或注入信号</span>
      </div>
    </section>

    <section ref="uploadPanel" id="upload-panel" class="card upload-card" aria-labelledby="upload-title">
      <div class="card-header">
        <div>
          <h2 id="upload-title" class="card-title">上传简历并创建筛选</h2>
          <p class="card-subtitle">
            支持 PDF / DOCX / MD / TXT（≤10MB），可选择多份简历批量上传。上传后由后端解析文档、执行脱敏与注入检查，再生成匹配报告。
          </p>
        </div>
        <span class="upload-note">同文件按 sha256 幂等复用，不重复入库</span>
      </div>

      <StatePanel
        v-if="!loading && !jobs.length"
        variant="info"
        title="还没有可投递的岗位"
        description="创建岗位并填写 JD 要求后，才能上传简历创建筛选。"
      >
        <el-button type="primary" :icon="DocumentAdd" @click="goJobs">去新建岗位</el-button>
      </StatePanel>

      <template v-else>
        <div class="upload-grid">
          <div
            class="dropzone"
            :class="{ 'is-dragover': dragOver, 'has-file': pickedFiles.length > 0 }"
            role="button"
            tabindex="0"
            aria-label="选择或拖拽简历文件"
            data-testid="resume-dropzone"
            @click="fileInput?.click()"
            @keydown.enter.prevent="fileInput?.click()"
            @keydown.space.prevent="fileInput?.click()"
            @dragover.prevent="dragOver = true"
            @dragleave.prevent="dragOver = false"
            @drop.prevent="onDrop"
          >
            <input
              ref="fileInput"
              class="sr-only"
              type="file"
              accept=".pdf,.docx,.md,.txt"
              multiple
              aria-label="选择简历文件"
              data-testid="resume-file-input"
              @change="onFileChange"
            />
            <span class="drop-icon" aria-hidden="true">
              <el-icon :size="30"><UploadFilled /></el-icon>
            </span>
            <template v-if="pickedFiles.length">
              <p class="drop-title">
                {{ pickedFiles.length === 1 ? pickedFiles[0].name : `已选择 ${pickedFiles.length} 份简历` }}
              </p>
              <p class="drop-hint">
                <template v-if="pickedFiles.length === 1">
                  {{ formatSize(pickedFiles[0].size) }} · 点击可重新选择文件
                </template>
                <template v-else>
                  共 {{ formatSize(pickedFiles.reduce((total, file) => total + file.size, 0)) }} ·
                  将按 {{ BATCH_CONCURRENCY }} 路并发上传并生成匹配报告
                </template>
              </p>
            </template>
            <template v-else>
              <p class="drop-title">将简历拖到此处，或点击选择文件（可多选）</p>
              <p class="drop-hint">支持 .pdf / .docx / .md / .txt，单个文件不超过 10MB</p>
            </template>
          </div>

          <div class="upload-form">
            <div class="field">
              <label for="upload-job-select" class="field-label">目标岗位 <span class="required">*</span></label>
              <select
                id="upload-job-select"
                v-model="uploadJobId"
                class="native-select"
                data-testid="upload-job-select"
                :disabled="uploading"
              >
                <option value="">请选择岗位</option>
                <option v-for="job in jobs" :key="job.job_id" :value="job.job_id">
                  {{ job.title }}（{{ job.job_id }}）
                </option>
              </select>
              <span class="field-hint">筛选会按所选岗位的硬门槛与 JD 要求评分。</span>
            </div>
            <div class="field">
              <label for="upload-application-id" class="field-label">申请编号（可选）</label>
              <el-input
                id="upload-application-id"
                v-model="uploadAppId"
                :disabled="uploading || pickedFiles.length > 1"
                maxlength="80"
                placeholder="缺省由后端自动生成，例如 app-xxxx"
                data-testid="upload-application-id"
              />
              <span class="field-hint">
                同一申请编号只能存在一条初始筛选；重跑请使用驳回流程。批量上传时每份申请由系统自动生成编号。
              </span>
            </div>
            <div class="upload-actions">
              <el-button
                type="primary"
                size="large"
                :icon="UploadFilled"
                :loading="uploading"
                :disabled="!pickedFiles.length || !uploadJobId"
                data-testid="upload-submit-btn"
                @click="handleUpload"
              >
                {{
                  uploading
                    ? '正在处理…'
                    : pickedFiles.length > 1
                      ? `批量上传并创建筛选（${pickedFiles.length} 份）`
                      : '上传并创建筛选'
                }}
              </el-button>
              <el-button v-if="pickedFiles.length && !uploading" text :icon="CircleClose" @click="clearPickedFile">
                清空文件
              </el-button>
            </div>
          </div>
        </div>

        <div v-if="uploading || uploadStage === 'done'" class="upload-progress" data-testid="upload-progress">
          <div class="progress-head">
            <span class="progress-stage">{{ stageText }}</span>
            <span class="progress-percent">{{ progress }}%</span>
          </div>
          <div class="progress-track" role="progressbar" :aria-valuenow="progress" aria-valuemin="0" aria-valuemax="100">
            <div class="progress-bar" :style="{ width: `${progress}%` }"></div>
          </div>
          <ol class="progress-steps">
            <li :class="{ 'is-active': uploadStage === 'uploading', 'is-done': uploadStage !== 'uploading' }">
              1. 上传并解析
            </li>
            <li :class="{ 'is-active': uploadStage === 'screening', 'is-done': uploadStage === 'done' }">
              2. 11 维匹配
            </li>
            <li :class="{ 'is-active': uploadStage === 'done' }">3. 写入排行</li>
          </ol>
        </div>

        <div v-if="batchSummary" class="batch-summary" data-testid="upload-batch-summary">
          <p class="batch-summary-title">
            批量上传结果：成功 {{ batchSummary.ok }} / {{ batchSummary.total }} 份，失败
            {{ batchSummary.failed }} 份
          </p>
          <ul class="batch-list">
            <li
              v-for="(item, idx) in batchSummary.items"
              :key="idx"
              class="batch-item"
              :class="{ 'is-failed': !item.ok }"
            >
              <span class="batch-name" :title="item.name">{{ item.name }}</span>
              <span class="batch-status">{{ item.ok ? '成功' : '失败' }}</span>
              <span class="batch-message">{{ item.message }}</span>
              <router-link
                v-if="item.ok && item.applicationId"
                class="batch-link"
                :to="{
                  path: `/reports/${encodeURIComponent(item.applicationId)}`,
                  query: { run_version: String(item.runVersion || 1) },
                }"
              >
                查看报告
              </router-link>
            </li>
          </ul>
        </div>

        <p v-if="uploadError" class="form-error" role="alert" data-testid="upload-error">{{ uploadError }}</p>
      </template>
    </section>

    <section class="card ranking-card">
      <div class="section-head">
        <div>
          <h2 class="card-title">候选人排行</h2>
          <p class="card-subtitle">
            按总分排序；可按岗位、状态、维度短板与 Flag 筛选。分数与证据来自后端匹配报告。
          </p>
        </div>
        <span class="muted count-text">显示 {{ filteredRows.length }} / {{ rows.length }} 条</span>
      </div>

      <div class="filters" role="search" aria-label="候选人筛选">
        <div class="filter-item filter-keyword">
          <label for="candidate-keyword" class="field-label">搜索候选人</label>
          <el-input
            id="candidate-keyword"
            v-model="keyword"
            :prefix-icon="Search"
            clearable
            placeholder="申请编号 / 简历文件 / 岗位"
            data-testid="candidate-keyword"
          />
        </div>
        <div class="filter-item">
          <label for="candidate-job" class="field-label">岗位</label>
          <select id="candidate-job" v-model="jobFilter" class="native-select" data-testid="candidate-job-filter">
            <option value="">全部岗位</option>
            <option v-for="job in jobs" :key="job.job_id" :value="job.job_id">{{ job.title }}</option>
          </select>
        </div>
        <div class="filter-item">
          <label for="candidate-status" class="field-label">流程状态</label>
          <select
            id="candidate-status"
            v-model="statusFilter"
            class="native-select"
            data-testid="candidate-status-filter"
          >
            <option value="">全部状态</option>
            <option v-for="opt in STATUS_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
          </select>
        </div>
        <div class="filter-item">
          <label for="candidate-dimension" class="field-label">维度短板</label>
          <select
            id="candidate-dimension"
            v-model="dimensionFilter"
            class="native-select"
            data-testid="candidate-dimension-filter"
          >
            <option value="">全部维度</option>
            <option value="__flag__">任意 Flag / 注入信号</option>
            <option v-for="dim in RUBRIC_DIMENSIONS" :key="dim.id" :value="dim.id">
              {{ dim.id }} {{ dim.name }}（&lt;5 分或有缺口）
            </option>
          </select>
        </div>
        <div class="filter-item filter-sort">
          <label for="candidate-sort" class="field-label">排序</label>
          <select id="candidate-sort" v-model="sortBy" class="native-select" data-testid="candidate-sort">
            <option value="total_desc">总分从高到低</option>
            <option value="total_asc">总分从低到高</option>
            <option value="updated_desc">最近更新</option>
          </select>
        </div>
        <div v-if="activeFilters" class="filter-reset">
          <el-button text :icon="CircleClose" @click="clearFilters">清空筛选</el-button>
        </div>
      </div>

      <StatePanel v-if="loading" variant="loading" title="正在加载候选人排行" :loading-rows="5" />
      <StatePanel
        v-else-if="error"
        variant="error"
        title="候选人排行加载失败"
        :description="error"
      >
        <el-button :icon="Refresh" @click="refresh">重新加载</el-button>
      </StatePanel>
      <StatePanel
        v-else-if="!rows.length"
        variant="empty"
        title="还没有候选人"
        description="选择岗位并上传第一份简历，系统会自动创建筛选并生成 11 维匹配报告。也可以运行演示脚本：python scripts/seed_demo.py"
      >
        <el-button type="primary" :icon="UploadFilled" @click="scrollToUpload">上传第一份简历</el-button>
      </StatePanel>
      <StatePanel
        v-else-if="!filteredRows.length"
        variant="info"
        compact
        title="没有符合条件的候选人"
        description="当前筛选组合下没有匹配的筛选运行，可清空筛选查看全部候选人。"
      >
        <el-button @click="clearFilters">清空筛选</el-button>
      </StatePanel>

      <div v-else class="table-scroll">
        <p class="table-scroll-hint">左右滑动表格可查看状态与操作</p>
        <table class="rank-table" data-testid="candidate-table">
          <colgroup>
            <col class="col-rank" />
            <col class="col-candidate" />
            <col class="col-job" />
            <col class="col-score" />
            <col class="col-flags" />
            <col class="col-status" />
            <col class="col-actions" />
          </colgroup>
          <thead>
            <tr>
              <th scope="col" class="col-rank">排名</th>
              <th scope="col">候选人 / 申请</th>
              <th scope="col">岗位</th>
              <th scope="col">总分 / 建议</th>
              <th scope="col">Flag / 注入</th>
              <th scope="col">状态</th>
              <th scope="col" class="col-actions">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="(row, index) in filteredRows"
              :key="rowKey(row)"
              :data-testid="`candidate-row-${row.application_id}-${row.run_version}`"
            >
              <td class="col-rank">
                <span class="rank-badge" :class="{ 'is-top': index < 3 }">{{ index + 1 }}</span>
              </td>
              <td class="cell-candidate">
                <button type="button" class="candidate-link" @click="goReport(row)">
                  {{ row.application_id }}
                </button>
                <div class="candidate-sub">
                  <span class="version-chip">v{{ row.run_version }}</span>
                  <span class="mono" :title="candidateFile(row)">{{ candidateFile(row) }}</span>
                  <span v-if="row.updated_at" class="muted"> · {{ formatDate(row.updated_at) }}</span>
                </div>
              </td>
              <td class="cell-job">
                <span class="job-cell" :title="jobTitle(row)">{{ jobTitle(row) }}</span>
                <div class="mono muted job-id" :title="String(row.job_id || '')">{{ row.job_id }}</div>
              </td>
              <td class="cell-score">
                <div class="score-line">
                  <span v-if="typeof row.total === 'number'" class="score-number">{{ row.total.toFixed(1) }}</span>
                  <span v-else class="muted" title="核心维证据不足时总分留空">—</span>
                  <StatusPill
                    v-if="row.decision_suggestion"
                    :status="row.decision_suggestion"
                    :label="row.decision_suggestion"
                    size="sm"
                  />
                </div>
                <div v-if="typeof row.total === 'number'" class="score-track" aria-hidden="true">
                  <div class="score-fill" :style="{ width: `${Math.min(100, Math.max(0, row.total))}%` }"></div>
                </div>
              </td>
              <td class="cell-flags">
                <div v-if="rowFlags(row).length" class="flag-list">
                  <el-tooltip
                    v-for="flag in rowFlags(row).slice(0, 2)"
                    :key="flag"
                    :content="flagLabel(flag)"
                    placement="top"
                  >
                    <span class="flag-chip" :class="{ 'is-danger': flag === 'prompt_injection_detected' }">
                      {{ flagLabel(flag) }}
                    </span>
                  </el-tooltip>
                  <span v-if="rowFlags(row).length > 2" class="more-chip">+{{ rowFlags(row).length - 2 }}</span>
                </div>
                <span v-else class="muted">无</span>
              </td>
              <td class="cell-status">
                <StatusPill :status="row.status" :label="rowStatusLabel(row) || undefined" size="sm" />
                <p
                  v-if="rowStageText(row)"
                  class="row-stage-text"
                  :data-testid="`candidate-stage-${row.application_id}-${row.run_version}`"
                >
                  {{ rowStageText(row) }}
                </p>
                <p
                  v-if="rowErrorText(row)"
                  class="row-error-text"
                  :data-testid="`candidate-error-${row.application_id}-${row.run_version}`"
                >
                  {{ rowErrorText(row) }}
                </p>
              </td>
              <td class="cell-actions">
                <el-button text type="primary" size="small" :icon="DocumentAdd" @click="goReport(row)">
                  {{ isActiveJobStatus(row.status) ? '进度' : '报告' }}
                </el-button>
                <el-button text size="small" :icon="ArrowRight" @click="goQuestionSet(row)">题单</el-button>
                <el-button
                  v-if="isActiveJobStatus(row.status)"
                  text
                  type="danger"
                  size="small"
                  :loading="rowJobCancelling === rowKey(row)"
                  :data-testid="`candidate-cancel-${row.application_id}-${row.run_version}`"
                  @click="handleCancelJob(row)"
                >
                  取消
                </el-button>
                <el-button
                  v-else-if="row.status === 'error' || row.status === 'cancelled'"
                  text
                  type="warning"
                  size="small"
                  :data-testid="`candidate-retry-${row.application_id}-${row.run_version}`"
                  @click="handleRetryScreening(row)"
                >
                  重试
                </el-button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="dimension-legend">
        <span class="legend-label">维度说明：</span>
        <span v-for="dim in RUBRIC_DIMENSIONS" :key="dim.id" class="legend-item">
          <span class="mono">{{ dim.id }}</span> {{ dim.name }}
        </span>
      </div>
    </section>
  </div>
</template>

<style scoped>
.stats-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-4);
}

.stat-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: var(--space-5);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-lg);
  background: var(--c-surface);
  box-shadow: var(--shadow-card);
}

.stat-card.stat-warn {
  background: linear-gradient(135deg, #fffbeb 0%, #fff7ed 100%);
  border-color: var(--c-warning-border);
}

.stat-label {
  font-size: var(--text-xs);
  font-weight: 700;
  letter-spacing: 0.06em;
  color: var(--c-text-muted);
}

.stat-value {
  font-size: var(--text-3xl);
  font-weight: 800;
  line-height: 1.1;
  letter-spacing: -0.03em;
  color: var(--c-text);
  font-variant-numeric: tabular-nums;
}

.stat-note {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.upload-card {
  scroll-margin-top: calc(var(--topbar-height) + 16px);
}

.upload-note {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-pill);
  padding: 4px 10px;
  white-space: nowrap;
}

.upload-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr);
  gap: var(--space-5);
  align-items: stretch;
}

.dropzone {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--space-2);
  min-height: 188px;
  padding: var(--space-5);
  border: 1.5px dashed var(--c-border-strong);
  border-radius: var(--radius-md);
  background: var(--c-surface-soft);
  text-align: center;
  cursor: pointer;
  transition: border-color var(--transition-fast), background var(--transition-fast);
}

.dropzone:hover,
.dropzone.is-dragover {
  border-color: var(--c-primary);
  background: var(--c-primary-soft);
}

.dropzone.has-file {
  border-style: solid;
  border-color: var(--c-primary-border);
  background: var(--c-primary-soft);
}

.drop-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 52px;
  height: 52px;
  border-radius: 50%;
  background: var(--c-surface);
  border: 1px solid var(--c-border);
  color: var(--c-primary);
}

.drop-title {
  font-size: var(--text-md);
  font-weight: 700;
  color: var(--c-text);
  word-break: break-all;
}

.drop-hint {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.upload-form {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-label {
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--c-text);
}

.required {
  color: var(--c-danger);
}

.field-hint {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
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

.native-select:focus {
  outline: 2px solid var(--c-primary);
  outline-offset: 1px;
  border-color: var(--c-primary);
}

.native-select:disabled {
  background: var(--c-surface-soft);
  color: var(--c-text-muted);
}

.upload-actions {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  flex-wrap: wrap;
  margin-top: 4px;
}

.upload-progress {
  margin-top: var(--space-4);
  padding: var(--space-4);
  border: 1px solid var(--c-primary-border);
  border-radius: var(--radius-md);
  background: var(--c-primary-soft);
}

.progress-head {
  display: flex;
  justify-content: space-between;
  gap: var(--space-3);
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--c-primary-strong);
}

.progress-percent {
  font-variant-numeric: tabular-nums;
}

.progress-track {
  margin-top: 8px;
  height: 8px;
  border-radius: var(--radius-pill);
  background: rgba(37, 99, 235, 0.14);
  overflow: hidden;
}

.progress-bar {
  height: 100%;
  border-radius: inherit;
  background: var(--grad-brand);
  transition: width var(--transition-base);
}

.progress-steps {
  display: flex;
  justify-content: space-between;
  gap: var(--space-3);
  margin-top: 10px;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.progress-steps li.is-active {
  color: var(--c-primary-strong);
  font-weight: 700;
}

.progress-steps li.is-done {
  color: var(--c-success);
}

.form-error {
  margin-top: var(--space-3);
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--c-danger-border);
  background: var(--c-danger-soft);
  color: var(--c-danger);
  font-size: var(--text-sm);
}

.count-text {
  font-size: var(--text-sm);
}

.filters {
  display: grid;
  grid-template-columns: minmax(200px, 1.4fr) repeat(4, minmax(140px, 1fr));
  gap: var(--space-3);
  align-items: end;
  margin-bottom: var(--space-4);
}

.filter-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.filter-reset {
  grid-column: 1 / -1;
  display: flex;
  justify-content: flex-end;
  margin-top: -8px;
}

.rank-table {
  width: 100%;
  min-width: 940px;
  table-layout: fixed;
  border-collapse: collapse;
  font-size: var(--text-sm);
}

.rank-table th,
.rank-table td {
  padding: 11px 8px;
  border-bottom: 1px solid var(--c-border);
  text-align: left;
  vertical-align: middle;
  min-width: 0;
}

.rank-table th {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-muted);
  background: var(--c-surface-soft);
  white-space: nowrap;
}

.rank-table tbody tr:hover {
  background: var(--c-surface-hover);
}

.rank-table tr:last-child td {
  border-bottom: 0;
}

.col-rank {
  width: 52px;
  text-align: center;
}
.col-candidate {
  width: 24%;
}
.col-job {
  width: 15%;
}
.col-score {
  width: 17%;
}
.col-flags {
  width: 19%;
}
.col-status {
  width: 108px;
}
.col-actions {
  width: 132px;
}

.rank-table td.col-rank {
  text-align: center;
}

.rank-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
  font-size: var(--text-xs);
  font-weight: 800;
  color: var(--c-text-secondary);
}

.rank-badge.is-top {
  background: var(--grad-brand);
  border-color: transparent;
  color: #fff;
}

.candidate-link {
  display: block;
  max-width: 100%;
  border: 0;
  background: transparent;
  padding: 0;
  font-size: var(--text-sm);
  font-weight: 800;
  color: var(--c-primary-strong);
  text-align: left;
  font-family: var(--font-mono);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.candidate-link:hover {
  text-decoration: underline;
}

.candidate-sub {
  margin-top: 4px;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.version-chip {
  display: inline-block;
  padding: 0 6px;
  border-radius: var(--radius-pill);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
  font-family: var(--font-mono);
  font-size: 10px;
  color: var(--c-text-secondary);
}

/* 运行失败时的脱敏错误摘要：只展示错误码与短中文提示，允许换行但不撑破表格。 */
.row-error-text {
  margin: 6px 0 0;
  max-width: 220px;
  font-size: var(--text-xs);
  line-height: 1.45;
  color: var(--c-danger);
  white-space: normal;
  word-break: break-word;
}

.job-cell {
  display: block;
  font-weight: 600;
  color: var(--c-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.job-id {
  margin-top: 3px;
  font-size: var(--text-xs);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.score-line {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.score-number {
  font-size: var(--text-md);
  font-weight: 800;
  font-variant-numeric: tabular-nums;
  color: var(--c-text);
}

.score-track {
  height: 5px;
  margin-top: 5px;
  border-radius: var(--radius-pill);
  background: #e8eefb;
  overflow: hidden;
}

.score-fill {
  height: 100%;
  border-radius: inherit;
  background: var(--grad-brand);
}

.flag-list {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.flag-chip {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 2px 7px;
  border-radius: var(--radius-xs);
  background: var(--c-warning-soft);
  border: 1px solid var(--c-warning-border);
  color: var(--c-warning);
  font-size: 11px;
  font-weight: 600;
}

.flag-chip.is-danger {
  background: var(--c-danger-soft);
  border-color: var(--c-danger-border);
  color: var(--c-danger);
}

.more-chip {
  padding: 2px 5px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-xs);
  background: var(--c-surface);
  color: var(--c-text-muted);
  font-size: 11px;
}

.cell-actions {
  white-space: nowrap;
}

.rank-table th.col-actions {
  text-align: center;
}

.cell-actions :deep(.el-button + .el-button) {
  margin-left: 2px;
}

.cell-actions :deep(.el-button) {
  padding: 4px 6px;
}

.table-scroll-hint {
  display: none;
  margin: 0 0 8px;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.table-scroll {
  overflow-x: auto;
  padding-bottom: 4px;
}

@media (max-width: 1120px) {
  .table-scroll-hint {
    display: block;
  }
}

.dimension-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  margin-top: var(--space-4);
  padding-top: var(--space-4);
  border-top: 1px dashed var(--c-border);
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.legend-label {
  font-weight: 700;
  color: var(--c-text-secondary);
}

.legend-item {
  white-space: nowrap;
}

.batch-summary {
  margin-top: var(--space-4);
  padding: var(--space-4);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface-soft);
}

.batch-summary-title {
  margin: 0 0 var(--space-3);
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--c-text);
}

.batch-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 260px;
  overflow-y: auto;
}

.batch-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 10px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-sm);
  background: var(--c-surface);
  font-size: var(--text-xs);
}

.batch-item.is-failed {
  border-color: var(--c-danger-border);
  background: var(--c-danger-soft);
}

.batch-name {
  flex: 0 1 240px;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: var(--font-mono);
  color: var(--c-text);
}

.batch-status {
  flex: none;
  font-weight: 700;
  color: var(--c-success, #0f7b45);
}

.batch-item.is-failed .batch-status {
  color: var(--c-danger);
}

.batch-message {
  flex: 1 1 auto;
  min-width: 0;
  color: var(--c-text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.batch-link {
  flex: none;
  color: var(--c-primary-strong);
  font-weight: 600;
  text-decoration: none;
}

.batch-link:hover {
  text-decoration: underline;
}

@media (max-width: 1180px) {
  .stats-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .filters {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .filter-keyword {
    grid-column: 1 / -1;
  }
}

@media (max-width: 860px) {
  .upload-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .filters {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
