<script setup lang="ts">
/**
 * 终评报告总览：汇总全部面试场次的终评状态、平均分、录用建议与 HR 决策。
 * 仅在面试达到 awaiting_hr / completed 且报告已生成时展示报告卡；进行中场次只给面试间入口。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowRight, ChatLineRound, Document, Refresh, Search, Warning } from '@element-plus/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import ScoreRing from '@/components/ScoreRing.vue'
import StatePanel from '@/components/StatePanel.vue'
import StatusPill from '@/components/StatusPill.vue'
import { errorMessage } from '@/api/client'
import { listInterviews } from '@/api'
import type { InterviewView } from '@/api/types'
import { formatDateTime } from '@/utils/format'

const router = useRouter()

const loading = ref(true)
const refreshing = ref(false)
const loadError = ref('')
const interviews = ref<InterviewView[]>([])

const searchText = ref('')
const statusFilter = ref('all')
const recommendationFilter = ref('all')
const hrFilter = ref('all')
const sortBy = ref('recent')

interface ReportCard {
  interviewId: string
  applicationId: string
  personaLabel: string
  status: string
  ready: boolean
  recommendation: string | null
  averageScore: number | null
  hrDecision: string | null
  hrReason: string | null
  turnCount: number
  mode: string
  endedAt: string | null
  createdAt: string | null
  pendingRounds: number
}

function isReady(view: InterviewView): boolean {
  if (!['awaiting_hr', 'completed'].includes(String(view.status || ''))) return false
  return Boolean(view.report_meta || view.report)
}

function recommendationOf(view: InterviewView): string | null {
  const value = view.report_meta?.recommendation || view.report?.recommendation || ''
  return value ? String(value) : null
}

function averageOf(view: InterviewView): number | null {
  const raw = view.report_meta?.average_score ?? view.report?.average_score
  if (raw === null || raw === undefined) return null
  const num = Number(raw)
  return Number.isFinite(num) ? num : null
}

function hrDecisionOf(view: InterviewView): string | null {
  const value = view.report_meta?.hr_decision || view.hr_decision?.decision || ''
  return value ? String(value) : null
}

function hrReasonOf(view: InterviewView): string | null {
  const value = view.report_meta?.hr_reason
  return value === null || value === undefined ? null : String(value)
}

const cards = computed<ReportCard[]>(() =>
  interviews.value.map((view) => {
    const snapshot = (view.persona_snapshot || view.report?.persona_snapshot || {}) as Record<string, unknown>
    const ready = isReady(view)
    return {
      interviewId: String(view.interview_id || ''),
      applicationId: String(view.application_id || ''),
      personaLabel: String(snapshot.label || view.persona_id || '未记录人设'),
      status: String(view.status || ''),
      ready,
      recommendation: ready ? recommendationOf(view) : null,
      averageScore: ready ? averageOf(view) : null,
      hrDecision: hrDecisionOf(view) || (view.hr_decision?.final ? String(view.hr_decision?.decision || '') || null : null),
      hrReason: hrReasonOf(view),
      turnCount: Number(view.report?.turn_count ?? view.turn_no ?? 0),
      mode: String(view.report?.mode || (((view.report?.prompt_meta || {}) as Record<string, unknown>).evaluate as Record<string, unknown> | undefined)?.mode || ((view.provider || {}) as Record<string, unknown>).mode || 'mock'),
      endedAt: typeof view.ended_at === 'string' ? view.ended_at : null,
      createdAt: typeof view.created_at === 'string' ? view.created_at : typeof view.started_at === 'string' ? view.started_at : null,
      pendingRounds: Number(view.pending_rounds ?? view.hr_decision?.pending_rounds ?? 0),
    }
  }),
)

const stats = computed(() => {
  const ready = cards.value.filter((c) => c.ready)
  return {
    total: ready.length,
    awaiting: ready.filter((c) => c.status === 'awaiting_hr').length,
    completed: ready.filter((c) => c.status === 'completed').length,
    positive: ready.filter((c) => c.recommendation === '强烈推荐' || c.recommendation === '推荐').length,
  }
})

const statusOptions = computed(() => {
  const base = [
    { value: 'all', label: '全部状态' },
    { value: 'awaiting_hr', label: '待 HR 决策' },
    { value: 'completed', label: '已完成' },
    { value: 'in_progress', label: '面试进行中（报告未生成）' },
  ]
  return base
})

const recommendationOptions = computed(() => {
  const values = new Set<string>()
  for (const card of cards.value) {
    if (card.recommendation) values.add(card.recommendation)
  }
  const ordered = ['强烈推荐', '推荐', '待定', '不推荐'].filter((v) => values.has(v))
  return [
    { value: 'all', label: '全部建议' },
    ...ordered.map((v) => ({ value: v, label: v })),
    { value: '__none__', label: '报告未生成' },
  ]
})

const hrOptions = computed(() => {
  const values = new Set<string>()
  for (const card of cards.value) {
    if (card.hrDecision) values.add(card.hrDecision)
  }
  const ordered = ['通过', '待定', '淘汰']
  const extra = [...values].filter((v) => !ordered.includes(v))
  return [
    { value: 'all', label: '全部 HR 决策' },
    ...ordered.filter((v) => values.has(v)).map((v) => ({ value: v, label: v })),
    ...extra.map((v) => ({ value: v, label: v })),
    { value: '__none__', label: '尚未决策' },
  ]
})

const filteredCards = computed(() => {
  const keyword = searchText.value.trim().toLowerCase()
  const rows = cards.value.filter((card) => {
    if (statusFilter.value !== 'all' && card.status !== statusFilter.value) return false
    if (recommendationFilter.value !== 'all') {
      if (recommendationFilter.value === '__none__') {
        if (card.recommendation) return false
      } else if (card.recommendation !== recommendationFilter.value) {
        return false
      }
    }
    if (hrFilter.value !== 'all') {
      if (hrFilter.value === '__none__') {
        if (card.hrDecision) return false
      } else if (card.hrDecision !== hrFilter.value) {
        return false
      }
    }
    if (keyword) {
      const haystack = [card.interviewId, card.applicationId, card.personaLabel, card.recommendation || '', card.hrDecision || '']
        .join(' ')
        .toLowerCase()
      if (!haystack.includes(keyword)) return false
    }
    return true
  })
  const sorted = [...rows]
  sorted.sort((a, b) => {
    if (sortBy.value === 'score_desc' || sortBy.value === 'score_asc') {
      const av = a.averageScore
      const bv = b.averageScore
      if (av === null && bv === null) return 0
      if (av === null) return 1
      if (bv === null) return -1
      return sortBy.value === 'score_desc' ? bv - av : av - bv
    }
    const at = a.endedAt || a.createdAt || ''
    const bt = b.endedAt || b.createdAt || ''
    return bt.localeCompare(at)
  })
  return sorted
})

const hasActiveFilter = computed(
  () =>
    Boolean(searchText.value.trim()) ||
    statusFilter.value !== 'all' ||
    recommendationFilter.value !== 'all' ||
    hrFilter.value !== 'all',
)

function resetFilters() {
  searchText.value = ''
  statusFilter.value = 'all'
  recommendationFilter.value = 'all'
  hrFilter.value = 'all'
  sortBy.value = 'recent'
}

function ringTone(recommendation: string | null): 'brand' | 'success' | 'warning' | 'danger' {
  if (recommendation === '强烈推荐' || recommendation === '推荐') return 'success'
  if (recommendation === '待定') return 'warning'
  if (recommendation === '不推荐') return 'danger'
  return 'brand'
}

function goReport(card: ReportCard) {
  void router.push(`/interviews/${encodeURIComponent(card.interviewId)}/report`)
}

function goRoom(card: ReportCard) {
  void router.push(`/interviews/${encodeURIComponent(card.interviewId)}`)
}

async function loadAll(isRefresh = false) {
  if (isRefresh) refreshing.value = true
  else loading.value = true
  loadError.value = ''
  try {
    const data = await listInterviews()
    interviews.value = Array.isArray(data.interviews) ? data.interviews : []
  } catch (err) {
    loadError.value = errorMessage(err, '加载终评报告列表失败，请稍后重试。')
  } finally {
    loading.value = false
    refreshing.value = false
  }
}

onMounted(() => {
  void loadAll()
})
</script>

<template>
  <div class="page final-reports-page">
    <PageHeader
      eyebrow="场景二 · 终评报告"
      title="终评报告：逐题证据、维度分与 HR 决策"
      description="报告在面试结束时由后端确定性聚合生成：逐题原文引用、11 维覆盖、沟通表达、优势风险与录用建议。待 HR 决策或已完成场次均可查看；通过 / 淘汰的终局反馈写入 decision_feedback。"
    >
      <template #actions>
        <button type="button" class="btn-ghost" :disabled="refreshing" data-testid="final-reports-refresh" @click="loadAll(true)">
          <el-icon><Refresh /></el-icon>
          <span>{{ refreshing ? '刷新中…' : '刷新' }}</span>
        </button>
        <button type="button" class="btn-soft" data-testid="final-reports-goto-room" @click="router.push('/interviews')">
          <el-icon><ChatLineRound /></el-icon>
          <span>面试间</span>
          <el-icon><ArrowRight /></el-icon>
        </button>
      </template>
    </PageHeader>

    <div v-if="loadError" class="alert-error" role="alert" data-testid="final-reports-load-error">
      <el-icon><Warning /></el-icon>
      <span>{{ loadError }}</span>
      <button type="button" class="link-btn" @click="loadAll()">重试</button>
    </div>

    <div class="stats-grid">
      <article class="stat-card card">
        <p class="stat-label">已生成报告</p>
        <p class="stat-value" data-testid="final-reports-stat-total">{{ stats.total }}</p>
        <p class="stat-sub">面试结束的场次（含待 HR 决策）</p>
      </article>
      <article class="stat-card card">
        <p class="stat-label">待 HR 决策</p>
        <p class="stat-value" data-testid="final-reports-stat-awaiting">{{ stats.awaiting }}</p>
        <p class="stat-sub">报告已生成，可提交通过 / 待定 / 淘汰</p>
      </article>
      <article class="stat-card card">
        <p class="stat-label">已完成</p>
        <p class="stat-value" data-testid="final-reports-stat-completed">{{ stats.completed }}</p>
        <p class="stat-sub">HR 已提交终局决策（通过 / 淘汰）</p>
      </article>
      <article class="stat-card card is-accent">
        <p class="stat-label">强烈推荐 / 推荐</p>
        <p class="stat-value" data-testid="final-reports-stat-positive">{{ stats.positive }}</p>
        <p class="stat-sub">后端按维度均分阈值给出的录用建议</p>
      </article>
    </div>

    <section class="card filter-card" aria-label="终评报告筛选">
      <div class="filter-grid">
        <label class="filter-item search-item">
          <span class="filter-label">搜索</span>
          <div class="search-box">
            <el-icon><Search /></el-icon>
            <input
              v-model="searchText"
              type="search"
              placeholder="面试 ID / 申请编号 / 人设"
              aria-label="搜索终评报告"
              data-testid="final-reports-search"
            />
          </div>
        </label>
        <label class="filter-item">
          <span class="filter-label">面试状态</span>
          <select v-model="statusFilter" aria-label="按面试状态筛选" data-testid="final-reports-status-filter">
            <option v-for="opt in statusOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
          </select>
        </label>
        <label class="filter-item">
          <span class="filter-label">录用建议</span>
          <select v-model="recommendationFilter" aria-label="按录用建议筛选" data-testid="final-reports-recommendation-filter">
            <option v-for="opt in recommendationOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
          </select>
        </label>
        <label class="filter-item">
          <span class="filter-label">HR 决策</span>
          <select v-model="hrFilter" aria-label="按 HR 决策筛选" data-testid="final-reports-hr-filter">
            <option v-for="opt in hrOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
          </select>
        </label>
        <label class="filter-item">
          <span class="filter-label">排序</span>
          <select v-model="sortBy" aria-label="终评报告排序" data-testid="final-reports-sort">
            <option value="recent">最近结束优先</option>
            <option value="score_desc">平均分从高到低</option>
            <option value="score_asc">平均分从低到高</option>
          </select>
        </label>
      </div>
      <div class="filter-foot">
        <span class="filter-count" data-testid="final-reports-count">
          显示 {{ filteredCards.length }} / {{ cards.length }} 场
          <template v-if="hasActiveFilter"> · 已应用筛选</template>
        </span>
        <button v-if="hasActiveFilter" type="button" class="link-btn" data-testid="final-reports-reset" @click="resetFilters">
          重置筛选
        </button>
      </div>
    </section>

    <StatePanel v-if="loading" variant="loading" title="正在加载终评报告…" :loading-rows="4" />

    <StatePanel
      v-else-if="!interviews.length"
      variant="empty"
      title="还没有可查看的终评报告"
      description="先完成一场模拟面试（回答至少一轮后可由面试官或 HR 结束），报告会在面试结束、等待 HR 决策时生成并出现在这里。"
      data-testid="final-reports-empty"
    >
      <button type="button" class="btn-primary" data-testid="final-reports-empty-goto-room" @click="router.push('/interviews')">
        <el-icon><ChatLineRound /></el-icon>
        <span>去面试间开始面试</span>
      </button>
      <div class="empty-hint">
        <p class="muted">也可以直接用命令行跑通 Mock 全流程（无需 API Key）：</p>
        <code>python -m app.cli screen --data-dir data/demo &amp;&amp; python -m app.cli interview --data-dir data/demo --json</code>
      </div>
    </StatePanel>

    <StatePanel
      v-else-if="!cards.length"
      variant="empty"
      title="还没有生成终评报告的面试场次"
      description="当前面试记录处于进行中或异常中止状态，终评报告尚未生成。请进入面试间继续完成，或新开一场面试。"
    >
      <button type="button" class="btn-primary" @click="router.push('/interviews')">去面试间</button>
    </StatePanel>

    <StatePanel
      v-else-if="!filteredCards.length"
      variant="empty"
      title="没有符合筛选条件的终评报告"
      description="可以放宽搜索关键词、切换面试状态或清除 HR 决策筛选后重试。"
      data-testid="final-reports-filter-empty"
    >
      <button type="button" class="btn-ghost" data-testid="final-reports-empty-reset" @click="resetFilters">重置筛选</button>
    </StatePanel>

    <div v-else class="report-grid" data-testid="final-reports-list">
      <article
        v-for="card in filteredCards"
        :key="card.interviewId"
        class="report-card card"
        :class="{ 'is-ready': card.ready }"
        :data-testid="`final-report-card-${card.interviewId}`"
      >
        <div class="report-top">
          <ScoreRing
            :value="card.averageScore"
            :max="10"
            :size="104"
            :stroke="9"
            label="平均分"
            :tone="ringTone(card.recommendation)"
          />
          <div class="report-head-main">
            <div class="report-title-row">
              <h2 class="report-id">{{ card.interviewId }}</h2>
              <StatusPill :status="card.status" size="sm" />
            </div>
            <p class="report-sub">
              <span class="mono">{{ card.applicationId }}</span>
              <span class="dot-sep">·</span>
              <span>{{ card.personaLabel }}</span>
              <span class="dot-sep">·</span>
              <span class="mono">{{ card.mode }}</span>
            </p>
            <div class="report-tags">
              <StatusPill
                v-if="card.ready"
                :status="card.recommendation || '待定'"
                :label="card.recommendation ? undefined : '待定'"
                size="sm"
              />
              <StatusPill v-else status="in_progress" label="报告未生成" tone="warning" size="sm" />
              <StatusPill v-if="card.hrDecision" :status="card.hrDecision" size="sm" />
              <span v-else-if="card.status === 'awaiting_hr'" class="pending-note" data-testid="final-report-awaiting-hr">
                待 HR 决策{{ card.pendingRounds > 0 ? ` · 已待定 ${card.pendingRounds} 次` : '' }}
              </span>
              <span v-if="card.turnCount" class="mini-tag">{{ card.turnCount }} 轮提问</span>
            </div>
          </div>
        </div>

        <div v-if="card.ready" class="report-meta">
          <div class="meta-line">
            <span class="meta-label">录用建议</span>
            <span class="meta-value">{{ card.recommendation || '报告未给出建议' }}</span>
          </div>
          <div class="meta-line">
            <span class="meta-label">维度均分</span>
            <span class="meta-value">{{ card.averageScore === null ? '未充分考察' : `${card.averageScore} / 10` }}</span>
          </div>
          <div class="meta-line">
            <span class="meta-label">HR 决策</span>
            <span class="meta-value">{{ card.hrDecision || '尚未决策' }}</span>
          </div>
          <div class="meta-line">
            <span class="meta-label">结束时间</span>
            <span class="meta-value">{{ formatDateTime(card.endedAt || card.createdAt) }}</span>
          </div>
          <p v-if="card.hrReason" class="hr-reason-line">
            <span class="meta-label">HR 理由</span>
            <span>{{ card.hrReason }}</span>
          </p>
        </div>
        <div v-else class="report-meta is-pending">
          <p class="pending-copy">
            <el-icon><Document /></el-icon>
            <span>面试尚在进行中，终评报告需在面试结束（达到轮次上限、题目用尽或提前结束）后生成；当前不展示任何分数。</span>
          </p>
        </div>

        <footer class="report-foot">
          <span class="foot-note">
            {{ card.ready ? (card.status === 'completed' ? 'HR 终局已完成，报告只读' : '报告已生成，等待 HR 决策') : '进入面试间继续作答或提前结束' }}
          </span>
          <button
            v-if="card.ready"
            type="button"
            class="btn-primary btn-sm"
            :data-testid="`final-report-open-${card.interviewId}`"
            @click="goReport(card)"
          >
            <el-icon><Document /></el-icon>
            <span>查看终评报告</span>
            <el-icon><ArrowRight /></el-icon>
          </button>
          <button
            v-else
            type="button"
            class="btn-soft btn-sm"
            :data-testid="`final-report-room-${card.interviewId}`"
            @click="goRoom(card)"
          >
            <el-icon><ChatLineRound /></el-icon>
            <span>进入面试间</span>
            <el-icon><ArrowRight /></el-icon>
          </button>
        </footer>
      </article>
    </div>

    <p class="page-foot-note">
      说明：终评报告由后端确定性代码聚合生成；<code>prompts/interview_report.jinja2</code> 为预留模板（纳入配置版本校验），当前不参与渲染。Mock 模式报告不代表真实面试质量。
    </p>
  </div>
</template>

<style scoped>
.final-reports-page {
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

.stats-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-4);
}

.stat-card {
  padding: var(--space-5);
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
}

.stat-card.is-accent {
  border-color: rgba(59, 130, 246, 0.28);
  background: linear-gradient(160deg, #ffffff 0%, #f5f8ff 100%);
}

.stat-label {
  font-size: var(--text-sm);
  color: var(--c-text-muted);
  font-weight: 600;
}

.stat-value {
  font-size: 30px;
  line-height: 1.2;
  font-weight: 800;
  color: var(--c-text);
  font-variant-numeric: tabular-nums;
}

.stat-sub {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  line-height: 1.6;
}

.filter-card {
  padding: var(--space-4) var(--space-5);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.filter-grid {
  display: grid;
  grid-template-columns: minmax(220px, 1.5fr) repeat(4, minmax(0, 1fr));
  gap: var(--space-3);
}

.filter-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.filter-label {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-muted);
}

.filter-item select,
.search-box {
  width: 100%;
  height: 38px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: #fff;
  font-size: var(--text-sm);
  color: var(--c-text);
}

.filter-item select {
  padding: 0 10px;
}

.search-box {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 12px;
  color: var(--c-text-muted);
}

.search-box input {
  flex: 1;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  font-size: var(--text-sm);
  color: var(--c-text);
}

.filter-item select:focus-visible,
.search-box:focus-within {
  border-color: var(--c-primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
}

.filter-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.filter-count {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.report-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-4);
}

.report-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  padding: var(--space-5);
}

.report-top {
  display: flex;
  align-items: center;
  gap: var(--space-4);
  min-width: 0;
}

.report-head-main {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.report-title-row {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.report-id {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 800;
  color: var(--c-text);
  word-break: break-all;
  line-height: 1.3;
}

.report-sub {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin: 0;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  line-height: 1.5;
}

.dot-sep {
  opacity: 0.5;
}

.report-tags {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 2px;
}

.mini-tag {
  display: inline-flex;
  align-items: center;
  padding: 1px 8px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--c-border);
  background: var(--c-surface-soft);
  font-size: 11px;
  font-weight: 600;
  color: var(--c-text-muted);
  white-space: nowrap;
}

.pending-note {
  font-size: 11px;
  color: #b45309;
  font-weight: 600;
}

.report-meta {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-2) var(--space-4);
  padding: var(--space-3) var(--space-4);
  border-radius: var(--radius-md);
  background: #f8fafc;
  border: 1px solid #eef2f7;
}

.report-meta.is-pending {
  display: block;
}

.pending-copy {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin: 0;
  font-size: var(--text-sm);
  line-height: 1.6;
  color: #92400e;
}

.pending-copy .el-icon {
  margin-top: 3px;
  flex: none;
}

.meta-line {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--space-3);
  min-width: 0;
}

.meta-label {
  flex: none;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.meta-value {
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--c-text);
  text-align: right;
  word-break: break-word;
}

.hr-reason-line {
  grid-column: 1 / -1;
  display: flex;
  gap: var(--space-3);
  margin: 0;
  padding-top: var(--space-2);
  border-top: 1px dashed #e2e8f0;
  font-size: var(--text-xs);
  line-height: 1.6;
  color: var(--c-text-muted);
}

.report-foot {
  margin-top: auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.foot-note {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.btn-sm {
  height: 34px;
  padding: 0 12px;
  font-size: var(--text-xs);
}

.empty-hint {
  margin-top: var(--space-3);
  display: flex;
  flex-direction: column;
  gap: 6px;
  align-items: center;
}

.empty-hint code {
  font-size: 12px;
  padding: 6px 10px;
  border-radius: var(--radius-sm);
  background: #0f172a;
  color: #e2e8f0;
  word-break: break-all;
}

.page-foot-note {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  line-height: 1.7;
}

.page-foot-note code {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 4px;
  background: #f1f5f9;
}

.alert-error {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  border-radius: var(--radius-md);
  border: 1px solid #fecaca;
  background: #fef2f2;
  color: #b91c1c;
  font-size: var(--text-sm);
  flex-wrap: wrap;
}

@media (max-width: 1180px) {
  .stats-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .filter-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .report-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 720px) {
  .stats-grid,
  .filter-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .report-top {
    align-items: flex-start;
  }

  .report-meta {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
