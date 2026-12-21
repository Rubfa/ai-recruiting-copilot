<script setup lang="ts">
/**
 * 题单列表页：聚合已通过 HR 的筛选运行对应的锁版题单。
 * 题单由后端生成并锁版，页面只读展示摘要，提供查看详情与 JSON/Markdown 导出，不提供编辑/锁版写操作。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ArrowRight, Download, Refresh, Search, Tickets } from '@element-plus/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import StatePanel from '@/components/StatePanel.vue'
import StatusPill from '@/components/StatusPill.vue'
import { exportQuestionSet, getQuestionSet, listJobs, listScreenings } from '@/api'
import type { JobRecord, QuestionSet, QuestionSetRow, ScreeningRow } from '@/api/types'
import { errorMessage } from '@/api/client'
import { formatDateTime, shortHash } from '@/utils/format'

interface QuestionSetEntry {
  row: ScreeningRow
  qsRow: QuestionSetRow
  qs: QuestionSet
  jobTitle: string
  questionCount: number
  dimensionIds: string[]
  gapCount: number
  mustHaveCount: number
}

const router = useRouter()

const loading = ref(true)
const refreshing = ref(false)
const error = ref('')
const entries = ref<QuestionSetEntry[]>([])
const jobs = ref<JobRecord[]>([])
const keyword = ref('')
const jobFilter = ref('')
const sortBy = ref<'recent' | 'questions' | 'coverage'>('recent')
const exporting = ref('')
const generatingRows = ref<ScreeningRow[]>([])
let generatingTimer: number | null = null

function clearGeneratingTimer(): void {
  if (generatingTimer !== null) {
    window.clearTimeout(generatingTimer)
    generatingTimer = null
  }
}

function scheduleGeneratingPoll(): void {
  clearGeneratingTimer()
  if (!generatingRows.value.length) return
  generatingTimer = window.setTimeout(() => {
    generatingTimer = null
    void load(true)
  }, 2000)
}

/** 从题单 target_gaps 与 coverage_json.gaps 汇总被题单明确映射的维度。 */
function collectDimensions(qs: QuestionSet): string[] {
  const dims = new Set<string>()
  const gaps = (qs.coverage_json?.gaps as Record<string, unknown> | undefined) || {}
  for (const key of Object.keys(gaps)) dims.add(key)
  for (const q of qs.questions || []) {
    for (const gap of q.target_gaps || []) dims.add(gap)
  }
  return [...dims]
}

/** JD 必答项：coverage_json.must_have 的键 + 题目 must_have_refs 去重（岗位要求覆盖标签，非面试题）。 */
function collectMustHave(qs: QuestionSet): string[] {
  const items = new Set<string>()
  const must = (qs.coverage_json?.must_have as Record<string, unknown> | undefined) || {}
  for (const key of Object.keys(must)) items.add(key)
  for (const q of qs.questions || []) {
    for (const ref of q.must_have_refs || []) items.add(ref)
  }
  return [...items]
}

async function load(silent = false) {
  if (!silent) loading.value = true
  else refreshing.value = true
  clearGeneratingTimer()
  error.value = ''
  try {
    const [jobData, screeningData] = await Promise.all([listJobs(true), listScreenings()])
    jobs.value = jobData.jobs || []
    const jobMap = new Map(jobs.value.map((job) => [job.job_id, job]))
    const rows = (screeningData.screenings || []).filter((row) => Boolean(row.current_question_set_id))
    const collected: QuestionSetEntry[] = []
    // 逐条读取题单：未生成题单的运行（如 HR 尚未通过）静默跳过。
    await Promise.all(
      rows.map(async (row) => {
        try {
          const data = await getQuestionSet(row.application_id, row.run_version)
          const qsRows = data.question_sets || []
          if (!qsRows.length) return
          const qsRow = qsRows.find((item) => item.id === row.current_question_set_id) || qsRows[0]
          if (!qsRow || !qsRow.question_set) return
          const qs = qsRow.question_set
          const jobTitle =
            row.job_title || (row.job_id ? jobMap.get(row.job_id)?.title : '') || '未命名岗位'
          const gaps = (qs.coverage_json?.gaps as Record<string, unknown> | undefined) || {}
          collected.push({
            row,
            qsRow,
            qs,
            jobTitle,
            questionCount: (qs.questions || []).length,
            dimensionIds: collectDimensions(qs),
            gapCount: Object.keys(gaps).length,
            mustHaveCount: collectMustHave(qs).length,
          })
        } catch {
          // 题单尚未生成的运行不影响列表其余项。
        }
      }),
    )
    entries.value = collected
    generatingRows.value = rows.filter(
      (row) =>
        row.action === 'decision_pass' &&
        (row.status === 'queued' || row.status === 'running' || row.status === 'cancelling'),
    )
    scheduleGeneratingPoll()
  } catch (err) {
    error.value = errorMessage(err, '题单列表加载失败，请稍后重试。')
  } finally {
    loading.value = false
    refreshing.value = false
  }
}

const stats = computed(() => {
  const dims = new Set<string>()
  let questions = 0
  let locked = 0
  for (const entry of entries.value) {
    questions += entry.questionCount
    if (entry.qsRow.status === 'locked') locked += 1
    entry.dimensionIds.forEach((id) => dims.add(id))
  }
  return { total: entries.value.length, locked, questions, dims: dims.size }
})

const jobOptions = computed(() => {
  const map = new Map<string, string>()
  for (const entry of entries.value) {
    if (entry.row.job_id && !map.has(entry.row.job_id)) {
      map.set(entry.row.job_id, entry.jobTitle)
    }
  }
  return [...map.entries()].map(([id, title]) => ({ id, title }))
})

const filteredEntries = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  const list = entries.value.filter((entry) => {
    if (jobFilter.value && entry.row.job_id !== jobFilter.value) return false
    if (!kw) return true
    const haystack = [
      entry.qsRow.id,
      entry.row.application_id,
      entry.jobTitle,
      entry.qs.prompt_version || '',
      ...(entry.qs.questions || []).map((q) => `${q.id} ${q.question} ${q.category || ''}`),
    ]
      .join(' ')
      .toLowerCase()
    return haystack.includes(kw)
  })
  const sorted = [...list]
  if (sortBy.value === 'questions') {
    sorted.sort((a, b) => b.questionCount - a.questionCount)
  } else if (sortBy.value === 'coverage') {
    sorted.sort((a, b) => b.dimensionIds.length - a.dimensionIds.length)
  } else {
    sorted.sort((a, b) =>
      String(b.qsRow.locked_at || b.qsRow.created_at || '').localeCompare(
        String(a.qsRow.locked_at || a.qsRow.created_at || ''),
      ),
    )
  }
  return sorted
})

function resetFilters() {
  keyword.value = ''
  jobFilter.value = ''
  sortBy.value = 'recent'
}

function openDetail(entry: QuestionSetEntry) {
  router.push({
    path: `/question-sets/${encodeURIComponent(entry.row.application_id)}`,
    query: { run_version: String(entry.row.run_version) },
  })
}

async function handleExport(entry: QuestionSetEntry, format: 'json' | 'md') {
  if (exporting.value) return
  exporting.value = `${entry.row.application_id}:${entry.row.run_version}:${format}`
  try {
    const filename = await exportQuestionSet(entry.row.application_id, format, entry.row.run_version)
    ElMessage.success(`已导出 ${filename}`)
  } catch (err) {
    ElMessage.error(errorMessage(err, '导出失败，请稍后重试。'))
  } finally {
    exporting.value = ''
  }
}

function isExporting(entry: QuestionSetEntry, format: 'json' | 'md') {
  return exporting.value === `${entry.row.application_id}:${entry.row.run_version}:${format}`
}

onMounted(() => load())

onBeforeUnmount(() => {
  clearGeneratingTimer()
})
</script>

<template>
  <div class="page qs-page" data-testid="question-set-list">
    <PageHeader
      eyebrow="场景二 · 面试题单"
      title="锁定一套题单，让面试围绕证据展开"
      description="题单在 HR 通过匹配报告后由后端生成并锁版；每道题绑定考察点、5·3·1 锚点与追问方向。前端只读展示锁版内容，不在此修改。"
    >
      <template #actions>
        <el-button :icon="Refresh" :loading="refreshing" data-testid="qs-refresh" @click="load(true)">
          刷新
        </el-button>
        <el-button type="primary" :icon="ArrowRight" data-testid="qs-goto-reports" @click="router.push('/reports')">
          去匹配报告
        </el-button>
      </template>
    </PageHeader>

    <div
      v-if="generatingRows.length"
      class="notice-banner is-warning"
      role="status"
      data-testid="qs-generating-banner"
    >
      <span>有 {{ generatingRows.length }} 份题单正在后台生成，完成后会自动出现在列表中。</span>
      <el-button
        v-for="row in generatingRows"
        :key="`${row.application_id}-${row.run_version}`"
        size="small"
        type="primary"
        plain
        data-testid="qs-generating-open"
        @click="router.push({ path: `/question-sets/${encodeURIComponent(row.application_id)}`, query: { run_version: String(row.run_version) } })"
      >
        查看 {{ row.application_id }} · {{ row.stage || '生成中' }}
      </el-button>
    </div>

    <StatePanel
      v-if="loading"
      variant="loading"
      title="正在加载面试题单…"
      :loading-rows="4"
    />

    <StatePanel
      v-else-if="error"
      variant="error"
      title="题单列表加载失败"
      :description="error"
      data-testid="qs-error"
    >
      <el-button type="primary" :icon="Refresh" @click="load()">重试</el-button>
    </StatePanel>

    <StatePanel
      v-else-if="!entries.length && !generatingRows.length"
      variant="empty"
      title="尚无已锁版题单"
      description="题单会在 HR 于匹配报告中提交「通过」后自动生成并锁版。先上传简历完成筛选，再在报告中确认决策。"
      data-testid="qs-empty"
    >
      <el-button type="primary" :icon="ArrowRight" @click="router.push('/candidates')">去上传简历</el-button>
      <el-button :icon="Tickets" @click="router.push('/reports')">查看匹配报告</el-button>
    </StatePanel>

    <template v-else>
      <section class="stats-grid" aria-label="题单概览">
        <div class="stat-card">
          <span class="stat-label">题单总数</span>
          <span class="stat-value" data-testid="qs-stat-total">{{ stats.total }}</span>
          <span class="stat-note">对应已通过 HR 的筛选运行</span>
        </div>
        <div class="stat-card">
          <span class="stat-label">已锁版</span>
          <span class="stat-value" data-testid="qs-stat-locked">{{ stats.locked }}</span>
          <span class="stat-note">锁版后题目只读，可复现抽取快照</span>
        </div>
        <div class="stat-card">
          <span class="stat-label">题目合计</span>
          <span class="stat-value">{{ stats.questions }}</span>
          <span class="stat-note">含考察点、锚点与追问方向</span>
        </div>
        <div class="stat-card stat-accent">
          <span class="stat-label">覆盖维度</span>
          <span class="stat-value">{{ stats.dims }}<span class="stat-unit">/ 11</span></span>
          <span class="stat-note">题单 target_gaps 明确映射的维度去重</span>
        </div>
      </section>

      <section class="card list-card">
        <div class="section-head">
          <div>
            <h2 class="card-title">已锁版题单</h2>
            <p class="card-subtitle">
              每份题单对应一条候选人的面试依据；点击查看覆盖矩阵与逐题题卡，或直接导出存档。
            </p>
          </div>
          <span class="muted count-text">显示 {{ filteredEntries.length }} / {{ entries.length }} 份</span>
        </div>

        <div class="filters" role="search" aria-label="题单筛选">
          <div class="filter-item filter-keyword">
            <label for="question-set-search" class="field-label">搜索题单</label>
            <el-input
              id="question-set-search"
              v-model="keyword"
              :prefix-icon="Search"
              clearable
              placeholder="题单编号 / 申请编号 / 岗位 / 题目"
              data-testid="question-set-search"
            />
          </div>
          <div class="filter-item">
            <label for="question-set-job" class="field-label">岗位</label>
            <select
              id="question-set-job"
              v-model="jobFilter"
              class="native-select"
              data-testid="question-set-job-filter"
            >
              <option value="">全部岗位</option>
              <option v-for="job in jobOptions" :key="job.id" :value="job.id">{{ job.title }}</option>
            </select>
          </div>
          <div class="filter-item">
            <label for="question-set-sort" class="field-label">排序</label>
            <select id="question-set-sort" v-model="sortBy" class="native-select">
              <option value="recent">最近锁版优先</option>
              <option value="questions">题目数从多到少</option>
              <option value="coverage">覆盖维度从多到少</option>
            </select>
          </div>
        </div>

        <StatePanel
          v-if="!filteredEntries.length"
          variant="empty"
          compact
          title="没有符合条件的题单"
          description="换一个关键词或岗位筛选试试，或重置筛选查看全部已锁版题单。"
          data-testid="qs-filter-empty"
        >
          <el-button @click="resetFilters">重置筛选</el-button>
        </StatePanel>

        <div v-else class="qs-grid">
          <article
            v-for="entry in filteredEntries"
            :key="`${entry.row.application_id}:${entry.row.run_version}`"
            class="qs-card"
            data-testid="question-set-card"
            :data-application-id="entry.row.application_id"
            :data-question-set-id="entry.qsRow.id"
          >
            <header class="qs-card-head">
              <div class="qs-title-wrap">
                <div class="qs-title-line">
                  <h3 class="qs-title">题单 {{ entry.qsRow.id }}</h3>
                  <StatusPill
                    :status="entry.qsRow.status"
                    :label="entry.qsRow.status === 'locked' ? '已锁版 · 只读' : undefined"
                    size="sm"
                  />
                </div>
                <p class="qs-sub">
                  {{ entry.row.application_id }} · {{ entry.jobTitle }} · 运行 v{{ entry.row.run_version }}
                </p>
              </div>
              <span class="qs-version">v{{ entry.qsRow.version }}</span>
            </header>

            <div class="qs-metrics">
              <div class="qs-metric">
                <span class="qs-metric-label">题目数</span>
                <strong data-testid="qs-card-question-count">{{ entry.questionCount }}</strong>
              </div>
              <div class="qs-metric">
                <span class="qs-metric-label">覆盖维度</span>
                <strong>{{ entry.dimensionIds.length }}<span class="metric-unit"> / 11</span></strong>
              </div>
              <div class="qs-metric">
                <span class="qs-metric-label">缺口映射</span>
                <strong>{{ entry.gapCount }}</strong>
              </div>
              <div class="qs-metric">
                <span class="qs-metric-label" title="岗位 JD 的 must-have 原文条目覆盖数（不是必答面试题）">JD 必答项</span>
                <strong>{{ entry.mustHaveCount }}</strong>
              </div>
            </div>

            <div class="qs-meta">
              <span class="meta-chip mono">题单 hash {{ shortHash(entry.qsRow.hash, 12) }}</span>
              <span class="meta-chip mono">{{ entry.qs.prompt_version || 'prompt —' }}</span>
              <span class="meta-chip">{{ entry.qs.model || '—' }} · {{ entry.qs.mode || '—' }}</span>
              <span class="meta-chip">锁版 {{ formatDateTime(entry.qsRow.locked_at || entry.qsRow.created_at) }}</span>
            </div>

            <footer class="qs-card-foot">
              <el-button
                type="primary"
                :icon="ArrowRight"
                data-testid="qs-open-detail"
                @click="openDetail(entry)"
              >
                查看题单
              </el-button>
              <el-button
                :icon="Download"
                :loading="isExporting(entry, 'json')"
                data-testid="qs-export-json"
                @click="handleExport(entry, 'json')"
              >
                导出 JSON
              </el-button>
              <el-button
                :icon="Download"
                :loading="isExporting(entry, 'md')"
                data-testid="qs-export-md"
                @click="handleExport(entry, 'md')"
              >
                导出 Markdown
              </el-button>
            </footer>
          </article>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.qs-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-5);
}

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

.stat-card.stat-accent {
  background: linear-gradient(135deg, #eff6ff 0%, #eef2ff 100%);
  border-color: var(--c-primary-border);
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

.stat-unit {
  font-size: var(--text-md);
  font-weight: 700;
  color: var(--c-text-muted);
  letter-spacing: 0;
}

.stat-note {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.list-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.count-text {
  font-size: var(--text-sm);
  white-space: nowrap;
}

.filters {
  display: grid;
  grid-template-columns: minmax(220px, 1.6fr) minmax(160px, 1fr) minmax(160px, 1fr);
  gap: var(--space-3);
  align-items: end;
}

.filter-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.qs-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-4);
}

.qs-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  padding: var(--space-5);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-lg);
  background: var(--c-surface);
  transition: border-color var(--transition-fast), box-shadow var(--transition-fast);
}

.qs-card:hover {
  border-color: var(--c-primary-border);
  box-shadow: var(--shadow-card);
}

.qs-card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-3);
}

.qs-title-wrap {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.qs-title-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-2);
}

.qs-title {
  font-size: var(--text-lg);
  font-weight: 800;
  letter-spacing: -0.01em;
  color: var(--c-text);
  overflow-wrap: anywhere;
}

.qs-sub {
  font-size: var(--text-sm);
  color: var(--c-text-secondary);
  overflow-wrap: anywhere;
}

.qs-version {
  flex: none;
  padding: 2px 10px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--c-border);
  background: var(--c-surface-soft);
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-secondary);
  font-variant-numeric: tabular-nums;
}

.qs-metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-2);
}

.qs-metric {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface-soft);
  min-width: 0;
}

.qs-metric-label {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  font-weight: 700;
  white-space: nowrap;
}

.qs-metric strong {
  font-size: var(--text-xl);
  font-weight: 800;
  color: var(--c-text);
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
}

.metric-unit {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-muted);
}

.qs-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.meta-chip {
  display: inline-flex;
  align-items: center;
  max-width: 100%;
  padding: 3px 9px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-pill);
  background: var(--c-surface);
  color: var(--c-text-secondary);
  font-size: var(--text-xs);
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.qs-card-foot {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
  padding-top: var(--space-3);
  border-top: 1px solid var(--c-border);
  margin-top: auto;
}

.qs-card-foot .el-button + .el-button {
  margin-left: 0;
}

@media (max-width: 1180px) {
  .stats-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 1080px) {
  .qs-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 860px) {
  .filters {
    grid-template-columns: minmax(0, 1fr);
  }

  .qs-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .stats-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
