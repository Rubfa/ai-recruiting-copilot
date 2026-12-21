<script setup lang="ts">
/**
 * 匹配报告列表：把全部筛选运行的 11 维匹配结论汇总为可筛选的报告卡。
 * 分数、硬门槛、蓝军复核、Flag 全部来自后端 report，页面不计算任何结论。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  ArrowRight,
  CircleClose,
  DataAnalysis,
  DocumentAdd,
  Refresh,
  Search,
} from '@element-plus/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import ScoreRing from '@/components/ScoreRing.vue'
import StatePanel from '@/components/StatePanel.vue'
import StatusPill from '@/components/StatusPill.vue'
import { getScreeningReport, listJobs, listScreenings } from '@/api'
import { errorMessage } from '@/api/client'
import type { DimensionScore, JobRecord, MatchReport, ScreeningRow } from '@/api/types'
import { flagLabel } from '@/utils/rubric'
import { rowErrorText } from '@/utils/screeningError'

interface ReportCard {
  row: ScreeningRow
  report: MatchReport
  jobTitle: string
  key: string
}

const router = useRouter()

const loading = ref(true)
const error = ref('')
const jobs = ref<JobRecord[]>([])
const rows = ref<ScreeningRow[]>([])
const reportMap = ref<Record<string, MatchReport>>({})
const skipped = ref(0)

const keyword = ref('')
const jobFilter = ref('')
const suggestionFilter = ref('')
const gateFilter = ref('')
const flagOnly = ref(false)

const SUGGESTIONS = ['强烈推进', '建议面试', '待定', '不推进', '待人工核实']
const GATE_OPTIONS = [
  { value: 'passed', label: '硬门槛通过' },
  { value: 'failed', label: '硬门槛未通过' },
  { value: 'manual', label: '学历待人工复核' },
]

function rowKey(row: ScreeningRow): string {
  return `${row.application_id}:${row.run_version}`
}

const jobTitleMap = computed(() => {
  const map: Record<string, string> = {}
  for (const job of jobs.value) map[job.job_id] = job.title
  return map
})

/** 运行失败（status=error）的筛选：没有匹配报告，单独展示后端脱敏错误摘要。 */
const errorRows = computed<ScreeningRow[]>(() => rows.value.filter((row) => rowErrorText(row) !== ''))

const cards = computed<ReportCard[]>(() => {
  const out: ReportCard[] = []
  for (const row of rows.value) {
    const report = reportMap.value[rowKey(row)]
    if (!report) continue
    out.push({
      row,
      report,
      key: rowKey(row),
      jobTitle:
        row.job_title ||
        jobTitleMap.value[String(row.job_id || report.job_id || '')] ||
        String(report.job_id || '—'),
    })
  }
  return out.sort((a, b) => {
    const at = a.report.total
    const bt = b.report.total
    if (at === null || at === undefined) return bt === null || bt === undefined ? 0 : 1
    if (bt === null || bt === undefined) return -1
    return Number(bt) - Number(at)
  })
})

function gateBucket(report: MatchReport): string {
  const status = String(report.hard_gate?.status || '')
  if (status === 'passed' || report.hard_gate?.passed === true) return 'passed'
  if (status === 'manual' || status === 'needs_manual_education') return 'manual'
  return 'failed'
}

function flagCount(report: MatchReport): number {
  return (report.flags?.length || 0) + (report.injection_hits?.length ? 1 : 0)
}

const filteredCards = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  return cards.value.filter(({ row, report, jobTitle }) => {
    if (jobFilter.value && String(row.job_id || report.job_id) !== jobFilter.value) return false
    if (suggestionFilter.value && report.decision_suggestion !== suggestionFilter.value) return false
    if (gateFilter.value && gateBucket(report) !== gateFilter.value) return false
    if (flagOnly.value && flagCount(report) === 0) return false
    if (kw) {
      const hay = [row.application_id, jobTitle, report.decision_suggestion, report.mode]
        .filter(Boolean)
        .join(' ')
        .toLowerCase()
      if (!hay.includes(kw)) return false
    }
    return true
  })
})

const dimensionsSorted = (report: MatchReport): DimensionScore[] => {
  const dims = [...(report.dimensions || [])]
  return dims.sort((a, b) => {
    const av = a.score === null || a.score === undefined ? -1 : Number(a.score)
    const bv = b.score === null || b.score === undefined ? -1 : Number(b.score)
    return bv - av
  })
}

function topStrength(report: MatchReport): DimensionScore | undefined {
  return dimensionsSorted(report).find(
    (dim) => typeof dim.score === 'number' && dim.status !== 'insufficient_evidence' && dim.status !== 'optional_missing',
  )
}

function topGap(report: MatchReport): DimensionScore | undefined {
  const dims = report.dimensions || []
  const explicitGap = dims.find((dim) => dim.gap && dim.status !== 'optional_missing')
  if (explicitGap) return explicitGap
  return [...dims]
    .filter((dim) => typeof dim.score === 'number')
    .sort((a, b) => Number(a.score) - Number(b.score))[0]
}

function ringTone(report: MatchReport): 'brand' | 'success' | 'warning' | 'danger' {
  const s = report.decision_suggestion
  if (s === '强烈推进' || s === '建议面试') return 'success'
  if (s === '不推进') return 'danger'
  if (s === '待定' || s === '待人工核实') return 'warning'
  return 'brand'
}

function formatDate(value?: string): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number): string => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

const activeFilters = computed(
  () =>
    Boolean(
      keyword.value.trim() ||
        jobFilter.value ||
        suggestionFilter.value ||
        gateFilter.value ||
        flagOnly.value,
    ),
)

function clearFilters(): void {
  keyword.value = ''
  jobFilter.value = ''
  suggestionFilter.value = ''
  gateFilter.value = ''
  flagOnly.value = false
}

async function refresh(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const [jobsData, screeningData] = await Promise.all([listJobs(false), listScreenings()])
    jobs.value = jobsData.jobs || []
    rows.value = screeningData.screenings || []
    let failed = 0
    // 硬门槛拦截/运行失败在规则层直接终结，不会生成匹配报告；不为它们发请求，避免浏览器控制台出现无意义的 404。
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
          failed += 1
          return [rowKey(row), null] as const
        }
      }),
    )
    const map: Record<string, MatchReport> = {}
    for (const [key, report] of entries) {
      if (report) map[key] = report
    }
    reportMap.value = map
    skipped.value = failed
  } catch (err) {
    error.value = errorMessage(err, '匹配报告列表加载失败')
  } finally {
    loading.value = false
  }
}

function openReport(card: ReportCard): void {
  void router.push({
    path: `/reports/${encodeURIComponent(card.row.application_id)}`,
    query: { run_version: String(card.row.run_version) },
  })
}

function openReportRow(row: ScreeningRow): void {
  void router.push({
    path: `/reports/${encodeURIComponent(row.application_id)}`,
    query: { run_version: String(row.run_version) },
  })
}

function openQuestionSet(card: ReportCard): void {
  void router.push({
    path: `/question-sets/${encodeURIComponent(card.row.application_id)}`,
    query: { run_version: String(card.row.run_version) },
  })
}

function goCandidates(): void {
  void router.push('/candidates')
}

onMounted(refresh)
</script>

<template>
  <div class="page reports-page">
    <PageHeader
      eyebrow="决策依据 · 匹配报告"
      title="11 维匹配报告，一页看清证据与红线"
      description="每份报告由后端按 rubric 锚点计算分数并聚合维度证据；蓝军复核、硬门槛与注入检查结果随报告一并留痕。点击卡片查看完整证据链与 HR 决策。"
    >
      <template #actions>
        <el-button :icon="Refresh" :loading="loading" data-testid="refresh-reports" @click="refresh">
          刷新
        </el-button>
        <el-button type="primary" :icon="DocumentAdd" data-testid="reports-go-upload" @click="goCandidates">
          上传简历
        </el-button>
      </template>
    </PageHeader>

    <section class="report-summary" aria-label="报告概览">
      <div class="summary-item">
        <span class="summary-label">报告总数</span>
        <span class="summary-value">{{ cards.length }}</span>
      </div>
      <div class="summary-item">
        <span class="summary-label">建议推进 / 面试</span>
        <span class="summary-value">{{ cards.filter((c) => ['强烈推进', '建议面试'].includes(String(c.report.decision_suggestion || ''))).length }}</span>
      </div>
      <div class="summary-item">
        <span class="summary-label">待定 / 待人工核实</span>
        <span class="summary-value">{{ cards.filter((c) => ['待定', '待人工核实'].includes(String(c.report.decision_suggestion || ''))).length }}</span>
      </div>
      <div class="summary-item">
        <span class="summary-label">硬门槛拦截</span>
        <span class="summary-value">{{ cards.filter((c) => c.report.hard_gate && c.report.hard_gate.passed === false && gateBucket(c.report) === 'failed').length }}</span>
      </div>
    </section>

    <section class="card filter-card">
      <div class="filters" role="search" aria-label="报告筛选">
        <div class="filter-item filter-keyword">
          <label for="report-keyword" class="field-label">搜索</label>
          <el-input
            id="report-keyword"
            v-model="keyword"
            :prefix-icon="Search"
            clearable
            placeholder="申请编号 / 岗位 / 建议"
            data-testid="report-keyword"
          />
        </div>
        <div class="filter-item">
          <label for="report-job" class="field-label">岗位</label>
          <select id="report-job" v-model="jobFilter" class="native-select" data-testid="report-job-filter">
            <option value="">全部岗位</option>
            <option v-for="job in jobs" :key="job.job_id" :value="job.job_id">{{ job.title }}</option>
          </select>
        </div>
        <div class="filter-item">
          <label for="report-suggestion" class="field-label">决策建议</label>
          <select
            id="report-suggestion"
            v-model="suggestionFilter"
            class="native-select"
            data-testid="report-suggestion-filter"
          >
            <option value="">全部建议</option>
            <option v-for="s in SUGGESTIONS" :key="s" :value="s">{{ s }}</option>
          </select>
        </div>
        <div class="filter-item">
          <label for="report-gate" class="field-label">硬门槛</label>
          <select id="report-gate" v-model="gateFilter" class="native-select" data-testid="report-gate-filter">
            <option value="">全部</option>
            <option v-for="g in GATE_OPTIONS" :key="g.value" :value="g.value">{{ g.label }}</option>
          </select>
        </div>
        <label class="flag-toggle">
          <input v-model="flagOnly" type="checkbox" data-testid="report-flag-only" />
          <span>只看带 Flag / 注入信号</span>
        </label>
        <div v-if="activeFilters" class="filter-reset">
          <el-button text :icon="CircleClose" @click="clearFilters">清空筛选</el-button>
        </div>
      </div>
    </section>

    <StatePanel v-if="loading" variant="loading" title="正在加载匹配报告" :loading-rows="6" />
    <StatePanel v-else-if="error" variant="error" title="匹配报告加载失败" :description="error">
      <el-button :icon="Refresh" @click="refresh">重新加载</el-button>
    </StatePanel>
    <StatePanel
      v-else-if="!cards.length && !errorRows.length"
      variant="empty"
      title="还没有匹配报告"
      description="上传简历并创建筛选后，系统会生成 11 维匹配报告。也可以运行演示脚本：python scripts/seed_demo.py"
    >
      <el-button type="primary" :icon="DocumentAdd" @click="goCandidates">去上传简历</el-button>
    </StatePanel>
    <StatePanel
      v-else-if="cards.length && !filteredCards.length && !errorRows.length"
      variant="info"
      compact
      title="没有符合条件的报告"
      description="尝试调整岗位、决策建议或硬门槛筛选条件。"
    >
      <el-button @click="clearFilters">清空筛选</el-button>
    </StatePanel>

    <template v-else>
      <section
        v-if="errorRows.length"
        class="run-error-panel"
        data-testid="report-run-errors"
        aria-label="运行失败的筛选"
      >
        <h3 class="run-error-title">运行失败（{{ errorRows.length }}）</h3>
        <p class="run-error-hint">
          以下运行在筛选阶段失败，未生成匹配报告；仅展示后端脱敏错误码与短中文提示，不展示原始异常或简历信息。
        </p>
        <ul class="run-error-list">
          <li
            v-for="row in errorRows"
            :key="rowKey(row)"
            class="run-error-item"
            :data-testid="`report-error-row-${row.application_id}-${row.run_version}`"
          >
            <button type="button" class="report-link" @click="openReportRow(row)">
              {{ row.application_id }}
            </button>
            <span class="version-chip">v{{ row.run_version }}</span>
            <StatusPill :status="row.status" size="sm" />
            <span class="run-error-text">{{ rowErrorText(row) }}</span>
          </li>
        </ul>
      </section>

      <p v-if="skipped" class="skipped-note">
        有 {{ skipped }} 份报告读取失败（可能仍在生成或已归档），当前仅展示可用报告。
      </p>

      <StatePanel
        v-if="cards.length && !filteredCards.length"
        variant="info"
        compact
        title="没有符合条件的报告"
        description="尝试调整岗位、决策建议或硬门槛筛选条件。"
      >
        <el-button @click="clearFilters">清空筛选</el-button>
      </StatePanel>

      <div v-if="filteredCards.length" class="report-grid" data-testid="report-cards">
        <article
          v-for="card in filteredCards"
          :key="card.key"
          class="report-card"
          :data-testid="`report-card-${card.row.application_id}-${card.row.run_version}`"
        >
          <div class="report-card-top">
            <ScoreRing
              :value="card.report.total"
              :max="100"
              :size="88"
              :stroke="8"
              :tone="ringTone(card.report)"
              label="总分"
            />
            <div class="report-card-main">
              <div class="report-title-row">
                <button type="button" class="report-link" @click="openReport(card)">
                  {{ card.row.application_id }}
                </button>
                <span class="version-chip">v{{ card.row.run_version }}</span>
                <StatusPill :status="card.row.status" size="sm" />
              </div>
              <p class="report-job">{{ card.jobTitle }}</p>
              <div class="pill-row">
                <StatusPill
                  v-if="card.report.decision_suggestion"
                  :status="card.report.decision_suggestion"
                  :label="card.report.decision_suggestion"
                  size="sm"
                />
                <StatusPill
                  v-if="card.report.hard_gate"
                  :status="gateBucket(card.report) === 'passed' ? '通过' : gateBucket(card.report) === 'manual' ? '待定' : '淘汰'"
                  :label="gateBucket(card.report) === 'passed' ? '硬门槛通过' : gateBucket(card.report) === 'manual' ? '学历待人工复核' : '硬门槛未通过'"
                  size="sm"
                />
                <span v-if="card.report.reflection?.triggered" class="mini-tag">
                  蓝军复核{{ card.report.reflection.resolved ? '已收敛' : '未收敛' }}
                </span>
                <span v-if="card.report.education_bonus?.points" class="mini-tag">
                  学历加分 +{{ card.report.education_bonus.points }}
                </span>
              </div>
            </div>
          </div>

          <div class="report-insights">
            <div v-if="topStrength(card.report)" class="insight-row">
              <span class="insight-tag is-good">优势</span>
              <span class="insight-text">
                {{ topStrength(card.report)?.id }} {{ topStrength(card.report)?.name }}：
                {{ Number(topStrength(card.report)?.score).toFixed(1) }} 分
              </span>
            </div>
            <div v-if="topGap(card.report)" class="insight-row">
              <span class="insight-tag is-risk">待核实</span>
              <span class="insight-text">
                {{ topGap(card.report)?.id }} {{ topGap(card.report)?.name }}：
                <template v-if="topGap(card.report)?.status === 'optional_missing'">可选维未举证（记 0）</template>
                <template v-else-if="topGap(card.report)?.status === 'insufficient_evidence'">证据不足</template>
                <template v-else-if="typeof topGap(card.report)?.score === 'number'">{{ Number(topGap(card.report)?.score).toFixed(1) }} 分</template>
                <template v-else>未评分</template>
              </span>
            </div>
          </div>

          <div v-if="card.report.flags?.length || card.report.injection_hits?.length" class="report-flags">
            <el-tooltip
              v-for="flag in (card.report.flags || []).slice(0, 3)"
              :key="flag"
              :content="flagLabel(flag)"
              placement="top"
            >
              <span class="flag-chip">{{ flagLabel(flag) }}</span>
            </el-tooltip>
            <span v-if="card.report.injection_hits?.length" class="flag-chip is-danger">
              注入信号 ×{{ card.report.injection_hits.length }}
            </span>
            <span
              v-if="(card.report.flags?.length || 0) > 3"
              class="flag-more"
            >
              +{{ (card.report.flags?.length || 0) - 3 }}
            </span>
          </div>

          <div class="report-card-foot">
            <span class="muted report-time">
              {{ formatDate(card.report.created_at) }} · {{ card.report.mode === 'real' ? '真实 LLM' : 'Mock' }}
            </span>
            <div class="report-actions">
              <el-button text size="small" :icon="DocumentAdd" @click="openQuestionSet(card)">题单</el-button>
              <el-button type="primary" size="small" :icon="DataAnalysis" @click="openReport(card)">
                查看匹配报告
                <el-icon class="el-icon--right"><ArrowRight /></el-icon>
              </el-button>
            </div>
          </div>
        </article>
      </div>
    </template>
  </div>
</template>

<style scoped>
.report-summary {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-4);
}

.summary-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: var(--space-4) var(--space-5);
  background: var(--c-surface);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-card);
}

.summary-label {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-muted);
  letter-spacing: 0.04em;
}

.summary-value {
  font-size: var(--text-2xl);
  font-weight: 800;
  color: var(--c-text);
  font-variant-numeric: tabular-nums;
}

.filter-card {
  padding: var(--space-4) var(--space-5);
}

.filters {
  display: flex;
  align-items: flex-end;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.filter-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 150px;
  flex: 1 1 160px;
}

.filter-keyword {
  flex: 2 1 220px;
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
}

.flag-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 34px;
  font-size: var(--text-sm);
  color: var(--c-text-secondary);
  cursor: pointer;
  white-space: nowrap;
}

.flag-toggle input {
  accent-color: var(--c-primary);
}

.filter-reset {
  height: 34px;
  display: flex;
  align-items: center;
}

.skipped-note {
  margin: 0;
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  background: var(--c-warning-soft);
  border: 1px solid var(--c-warning-border);
  color: var(--c-warning);
  font-size: var(--text-xs);
}

.report-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-4);
}

.report-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-5);
  background: var(--c-surface);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-card);
  transition: box-shadow var(--transition-fast), border-color var(--transition-fast);
}

.report-card:hover {
  border-color: var(--c-primary-border);
  box-shadow: var(--shadow-card-hover);
}

.report-card-top {
  display: flex;
  gap: var(--space-4);
  align-items: center;
}

.report-card-main {
  flex: 1;
  min-width: 0;
}

.report-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.report-link {
  border: 0;
  background: transparent;
  padding: 0;
  font-family: var(--font-mono);
  font-size: var(--text-md);
  font-weight: 800;
  color: var(--c-primary-strong);
  text-align: left;
  word-break: break-all;
}

.report-link:hover {
  text-decoration: underline;
}

.version-chip {
  padding: 0 6px;
  border-radius: var(--radius-pill);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
  font-family: var(--font-mono);
  font-size: 10px;
  color: var(--c-text-secondary);
}

.report-job {
  margin: 4px 0 8px;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--c-text-secondary);
}

.pill-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.mini-tag {
  font-size: 11px;
  padding: 2px 7px;
  border-radius: var(--radius-xs);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
  color: var(--c-text-secondary);
}

.report-insights {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
}

.insight-row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: var(--text-xs);
}

.insight-tag {
  flex: none;
  padding: 1px 6px;
  border-radius: var(--radius-xs);
  font-weight: 700;
  font-size: 11px;
}

.insight-tag.is-good {
  background: var(--c-success-soft);
  color: var(--c-success);
}

.insight-tag.is-risk {
  background: var(--c-warning-soft);
  color: var(--c-warning);
}

.insight-text {
  color: var(--c-text-secondary);
  line-height: 1.5;
}

.report-flags {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.flag-chip {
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

.flag-more {
  font-size: 11px;
  color: var(--c-text-muted);
  align-self: center;
}

.report-card-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
  padding-top: var(--space-3);
  border-top: 1px dashed var(--c-border);
}

.report-time {
  font-size: var(--text-xs);
}

.report-actions {
  display: flex;
  align-items: center;
  gap: 4px;
}

/* 运行失败面板：仅显示脱敏错误码与短中文提示，视觉上与可用报告卡片区分。 */
.run-error-panel {
  margin-bottom: var(--space-4);
  padding: var(--space-4);
  border: 1px solid var(--c-danger-border);
  border-radius: var(--radius-md);
  background: var(--c-danger-soft);
}

.run-error-title {
  margin: 0 0 var(--space-1);
  font-size: var(--text-sm);
  font-weight: 800;
  color: var(--c-danger);
}

.run-error-hint {
  margin: 0 0 var(--space-3);
  font-size: var(--text-xs);
  line-height: 1.6;
  color: var(--c-text-secondary);
}

.run-error-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  margin: 0;
  padding: 0;
  list-style: none;
}

.run-error-item {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
  padding: var(--space-2) var(--space-3);
  border: 1px solid var(--c-danger-border);
  border-radius: var(--radius-sm);
  background: var(--c-surface);
}

.run-error-text {
  font-size: var(--text-xs);
  line-height: 1.5;
  color: var(--c-danger);
  overflow-wrap: anywhere;
}

@media (max-width: 1120px) {
  .report-summary {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .report-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
