<script setup lang="ts">
/**
 * 题单详情页：锁版题单只读快照。
 * 展示覆盖矩阵、类别×难度分布、JD 必答项覆盖与逐题题卡（考察点 / 5·3·1 锚点 / 追问方向 / 参考要点），
 * 支持关键词、类别、难度筛选与 JSON/Markdown 导出；不提供编辑或重新锁版入口。
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  ArrowLeft,
  ArrowRight,
  CircleCheck,
  Download,
  Lock,
  Refresh,
  Search,
  WarningFilled,
} from '@element-plus/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import StatePanel from '@/components/StatePanel.vue'
import StatusPill from '@/components/StatusPill.vue'
import { exportQuestionSet, getQuestionSet, listJobs } from '@/api'
import type { JobRecord, QuestionItem, QuestionSetRow } from '@/api/types'
import { errorCode, errorMessage } from '@/api/client'
import { formatDateTime, shortHash } from '@/utils/format'
import { RUBRIC_DIMENSIONS, dimensionName } from '@/utils/rubric'

interface CoverageCell {
  id: string
  name: string
  core: boolean
  qids: string[]
  mode: 'none' | 'gap' | 'direct' | 'gap+direct'
}

interface MustHaveRow {
  name: string
  qids: string[]
}

interface CategoryMatrix {
  columns: string[]
  rows: Array<{ category: string; cells: string[][]; total: number }>
}

const ANCHOR_SPECS = [
  { key: '5', fallback: 'excellent', label: '5 分', caption: '优秀', tone: 'high' },
  { key: '3', fallback: 'qualified', label: '3 分', caption: '合格', tone: 'mid' },
  { key: '1', fallback: 'unqualified', label: '1 分', caption: '待提升', tone: 'low' },
] as const

const route = useRoute()
const router = useRouter()

const loading = ref(true)
const error = ref('')
const notFound = ref(false)
const generating = ref(false)
let generatingTimer: number | null = null

function clearGeneratingTimer(): void {
  if (generatingTimer !== null) {
    window.clearTimeout(generatingTimer)
    generatingTimer = null
  }
}

function scheduleGeneratingPoll(): void {
  clearGeneratingTimer()
  generatingTimer = window.setTimeout(() => {
    generatingTimer = null
    if (generating.value) void load(true)
  }, 1500)
}
const allRows = ref<QuestionSetRow[]>([])
const jobs = ref<JobRecord[]>([])
const exporting = ref('')
const refreshing = ref(false)

const keyword = ref('')
const categoryFilter = ref('')
const difficultyFilter = ref('')
const highlightedId = ref('')
let highlightTimer: number | undefined

const appId = computed(() => String(route.params.applicationId || ''))
const runVersion = computed<number | undefined>(() => {
  const raw = Number(route.query.run_version)
  return Number.isInteger(raw) && raw >= 1 ? raw : undefined
})

const selected = computed<QuestionSetRow | null>(() => {
  const rows = allRows.value
  if (!rows.length) return null
  if (runVersion.value != null) {
    const hit = rows.find((row) => row.run_version === runVersion.value)
    if (hit) return hit
  }
  return rows[0]
})

const questionSet = computed(() => selected.value?.question_set || null)

const jobTitle = computed(() => {
  const qs = questionSet.value
  if (!qs) return '未命名岗位'
  const hit = jobs.value.find((job) => job.job_id === qs.job_id)
  return hit?.title || qs.job_id || '未命名岗位'
})

const configBundleHash = computed(() => {
  const config = questionSet.value?.config_snapshot
  if (config && typeof config === 'object') {
    const value = (config as Record<string, unknown>).bundle_hash
    if (typeof value === 'string' && value) return value
  }
  return '—'
})

const configVersionsText = computed(() => {
  const config = questionSet.value?.config_snapshot
  if (!config || typeof config !== 'object') return '—'
  const versions = (config as Record<string, unknown>).versions
  if (!versions || typeof versions !== 'object') return '—'
  const parts = Object.entries(versions as Record<string, unknown>).map(([key, value]) => {
    const short = key.replace('rubrics/', '').replace('.yaml', '')
    return `${short} ${String(value)}`
  })
  return parts.length ? parts.join(' · ') : '—'
})

/** 兜底解析引用列表：后端通常为字符串数组，也兼容对象数组（取 id/question_id）。 */
function normalizeRefList(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  return value
    .map((item) => {
      if (typeof item === 'string') return item
      if (item && typeof item === 'object') {
        const record = item as Record<string, unknown>
        return String(record.question_id ?? record.id ?? '')
      }
      return ''
    })
    .filter((item) => item.length > 0)
}

const gapMap = computed<Record<string, string[]>>(() => {
  const gaps = questionSet.value?.coverage_json?.gaps
  if (!gaps || typeof gaps !== 'object') return {}
  const result: Record<string, string[]> = {}
  for (const [dim, value] of Object.entries(gaps as Record<string, unknown>)) {
    result[dim] = normalizeRefList(value)
  }
  return result
})

/** 11 维覆盖矩阵：合并 coverage_json.gaps 与题目 target_gaps，未出现的维度明确标未单列。 */
const coverageRows = computed<CoverageCell[]>(() => {
  const qs = questionSet.value
  if (!qs) return []
  const gaps = gapMap.value
  return RUBRIC_DIMENSIONS.map((dim) => {
    const gapQids = gaps[dim.id] || []
    const directQids = (qs.questions || [])
      .filter((q) => (q.target_gaps || []).includes(dim.id))
      .map((q) => q.id)
    const qids = [...new Set([...gapQids, ...directQids])]
    let mode: CoverageCell['mode'] = 'none'
    if (gapQids.length && directQids.length) mode = 'gap+direct'
    else if (gapQids.length) mode = 'gap'
    else if (directQids.length) mode = 'direct'
    return { id: dim.id, name: dim.name, core: dim.core, qids, mode }
  })
})

const coveredDims = computed(() => coverageRows.value.filter((row) => row.qids.length > 0).length)

const gapMappedCount = computed(() => Object.keys(gapMap.value).length)

const mustHaveRows = computed<MustHaveRow[]>(() => {
  const qs = questionSet.value
  if (!qs) return []
  const source = qs.coverage_json?.must_have
  if (source && typeof source === 'object') {
    const rows = Object.entries(source as Record<string, unknown>).map(([name, qids]) => ({
      name,
      qids: normalizeRefList(qids),
    }))
    if (rows.length) return rows
  }
  const fallback = new Map<string, string[]>()
  for (const q of qs.questions || []) {
    for (const ref of q.must_have_refs || []) {
      if (!fallback.has(ref)) fallback.set(ref, [])
      fallback.get(ref)!.push(q.id)
    }
  }
  return [...fallback.entries()].map(([name, qids]) => ({ name, qids }))
})

/** 类别 × 难度分布矩阵（按实际出现的类别/难度生成，不虚构空列）。 */
const categoryMatrix = computed<CategoryMatrix>(() => {
  const qs = questionSet.value
  if (!qs) return { columns: [], rows: [] }
  const questions = qs.questions || []
  const canonicalDiff = ['基础', '进阶', '挑战']
  const presentDiff = [...new Set(questions.map((q) => q.difficulty || '未标注'))]
  const columns = [
    ...canonicalDiff.filter((diff) => presentDiff.includes(diff)),
    ...presentDiff.filter((diff) => !canonicalDiff.includes(diff)),
  ]
  const categories = [...new Set(questions.map((q) => q.category || '未分类'))]
  const rows = categories.map((category) => {
    const cells = columns.map((diff) =>
      questions
        .filter((q) => (q.category || '未分类') === category && (q.difficulty || '未标注') === diff)
        .map((q) => q.id),
    )
    return { category, cells, total: cells.reduce((sum, cell) => sum + cell.length, 0) }
  })
  return { columns, rows }
})

const categoryOptions = computed(() => [
  ...new Set((questionSet.value?.questions || []).map((q) => q.category || '未分类')),
])

const difficultyOptions = computed(() => {
  const present = new Set((questionSet.value?.questions || []).map((q) => q.difficulty || '未标注'))
  const canonical = ['基础', '进阶', '挑战']
  return [
    ...canonical.filter((diff) => present.has(diff)),
    ...[...present].filter((diff) => !canonical.includes(diff)),
  ]
})

const filteredQuestions = computed<QuestionItem[]>(() => {
  const questions = questionSet.value?.questions || []
  const kw = keyword.value.trim().toLowerCase()
  return questions.filter((q) => {
    if (categoryFilter.value && (q.category || '未分类') !== categoryFilter.value) return false
    if (difficultyFilter.value && (q.difficulty || '未标注') !== difficultyFilter.value) return false
    if (!kw) return true
    const haystack = [
      q.id,
      q.question,
      q.category || '',
      q.difficulty || '',
      ...(q.assess_points || []),
      ...(q.target_gaps || []),
      ...(q.must_have_refs || []),
    ]
      .join(' ')
      .toLowerCase()
    return haystack.includes(kw)
  })
})

function resetQuestionFilters() {
  keyword.value = ''
  categoryFilter.value = ''
  difficultyFilter.value = ''
}

function difficultyTone(difficulty?: string): 'info' | 'warning' | 'danger' | 'neutral' {
  if (difficulty === '基础') return 'info'
  if (difficulty === '进阶') return 'warning'
  if (difficulty === '挑战') return 'danger'
  return 'neutral'
}

function anchorText(q: QuestionItem, spec: (typeof ANCHOR_SPECS)[number]): string {
  return q.anchors?.[spec.key] || q.anchors?.[spec.fallback] || ''
}

/** 校验题卡字段完整性（只做展示级核对，不替代后端锁版校验）。 */
function missingFields(q: QuestionItem): string[] {
  const missing: string[] = []
  if (!q.question) missing.push('题干')
  if (!q.assess_points?.length) missing.push('考察点')
  if (!ANCHOR_SPECS.every((spec) => anchorText(q, spec))) missing.push('5·3·1 锚点')
  if (!q.follow_ups?.length) missing.push('追问方向')
  if (!q.reference_answer_outline) missing.push('参考答案要点')
  return missing
}

function totalRefs(q: QuestionItem): number {
  return new Set([...(q.resume_refs || []), ...(q.evidence_refs || [])]).size
}

async function jumpToQuestion(qid: string) {
  // 目标题目被筛选隐藏时先清空筛选，保证跳转后一定可见。
  if (!filteredQuestions.value.some((q) => q.id === qid)) resetQuestionFilters()
  await nextTick()
  const el = document.getElementById(`question-${qid}`)
  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' })
  highlightedId.value = qid
  if (highlightTimer) window.clearTimeout(highlightTimer)
  highlightTimer = window.setTimeout(() => {
    if (highlightedId.value === qid) highlightedId.value = ''
  }, 2200)
}

function onVersionChange(event: Event) {
  const value = (event.target as HTMLSelectElement).value
  if (!value) return
  router.replace({ path: route.path, query: { ...route.query, run_version: value } })
}

async function load(silent = false) {
  if (silent) refreshing.value = true
  else loading.value = true
  clearGeneratingTimer()
  error.value = ''
  notFound.value = false
  try {
    const [data, jobData] = await Promise.all([
      getQuestionSet(appId.value, runVersion.value),
      listJobs(true).catch(() => ({ jobs: [] as JobRecord[], total: 0 })),
    ])
    jobs.value = jobData.jobs || []
    allRows.value = data.question_sets || []
    if (data.status === 'generating' || !allRows.value.length) {
      const stillGenerating = data.status === 'generating'
      generating.value = stillGenerating
      notFound.value = !stillGenerating
      if (stillGenerating) {
        scheduleGeneratingPoll()
      }
    } else {
      generating.value = false
      notFound.value = false
    }
    resetQuestionFilters()
    highlightedId.value = ''
  } catch (err) {
    if (errorCode(err) === 'QUESTION_SET_NOT_FOUND') {
      generating.value = false
      notFound.value = true
    } else {
      error.value = errorMessage(err, '题单加载失败，请稍后重试。')
    }
  } finally {
    loading.value = false
    refreshing.value = false
  }
}

async function handleExport(format: 'json' | 'md') {
  if (!selected.value || exporting.value) return
  exporting.value = format
  try {
    const filename = await exportQuestionSet(appId.value, format, selected.value.run_version)
    ElMessage.success(`已导出 ${filename}`)
  } catch (err) {
    ElMessage.error(errorMessage(err, '导出失败，请稍后重试。'))
  } finally {
    exporting.value = ''
  }
}

watch(
  () => [route.params.applicationId, route.query.run_version],
  () => {
    clearGeneratingTimer()
    if (appId.value) load()
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  clearGeneratingTimer()
})

onBeforeUnmount(() => {
  if (highlightTimer) window.clearTimeout(highlightTimer)
})
</script>

<template>
  <div class="page qs-detail-page" data-testid="qs-detail">
    <div class="back-row">
      <el-button text :icon="ArrowLeft" data-testid="qs-back" @click="router.push('/question-sets')">
        返回题单列表
      </el-button>
      <div v-if="allRows.length > 1" class="version-switch">
        <label for="qs-version-select" class="field-label">运行版本</label>
        <select
          id="qs-version-select"
          class="native-select"
          :value="String(selected?.run_version ?? '')"
          data-testid="qs-version-select"
          @change="onVersionChange"
        >
          <option v-for="row in allRows" :key="row.id" :value="String(row.run_version ?? '')">
            运行 v{{ row.run_version ?? '—' }} · 题单 v{{ row.version }} · {{ row.id }}
          </option>
        </select>
      </div>
    </div>

    <StatePanel
      v-if="loading"
      variant="loading"
      title="正在加载题单详情…"
      :loading-rows="5"
    />

    <StatePanel
      v-else-if="generating"
      variant="loading"
      title="题单正在后台生成并校验…"
      description="HR 已通过，后台正在出题、校验并锁版；页面每 1.5 秒自动刷新，完成后会直接显示锁版题单。"
      :loading-rows="6"
      data-testid="qs-detail-generating"
    />

    <StatePanel
      v-else-if="error"
      variant="error"
      title="题单详情加载失败"
      :description="error"
      data-testid="qs-detail-error"
    >
      <el-button type="primary" :icon="Refresh" @click="load()">重试</el-button>
      <el-button :icon="ArrowLeft" @click="router.push('/question-sets')">返回题单列表</el-button>
    </StatePanel>

    <StatePanel
      v-else-if="notFound || !selected || !questionSet"
      variant="empty"
      title="该申请尚未生成锁版题单"
      description="题单仅在 HR 于匹配报告中提交「通过」后由后端生成并锁版。若尚未决策，请先前往匹配报告确认候选人。"
      data-testid="qs-detail-empty"
    >
      <el-button
        type="primary"
        :icon="ArrowRight"
        @click="router.push(`/reports/${encodeURIComponent(appId)}`)"
      >
        去匹配报告
      </el-button>
      <el-button :icon="ArrowLeft" @click="router.push('/question-sets')">返回题单列表</el-button>
    </StatePanel>

    <template v-else>
      <PageHeader
        eyebrow="场景二 · 面试题单"
        :title="`题单 ${selected.id}`"
        :description="`${jobTitle} · 申请 ${appId} · 运行 v${selected.run_version ?? '—'}`"
      >
        <template #actions>
          <el-button
            :icon="Download"
            :loading="exporting === 'json'"
            data-testid="qs-detail-export-json"
            @click="handleExport('json')"
          >
            导出 JSON
          </el-button>
          <el-button
            :icon="Download"
            :loading="exporting === 'md'"
            data-testid="qs-detail-export-md"
            @click="handleExport('md')"
          >
            导出 Markdown
          </el-button>
          <el-button
            :icon="Refresh"
            :loading="refreshing"
            data-testid="qs-detail-refresh"
            @click="load(true)"
          >
            刷新
          </el-button>
        </template>
      </PageHeader>

      <section class="card hero-card" aria-label="题单快照信息">
        <div class="lock-banner" data-testid="qs-locked-badge">
          <span class="lock-icon" aria-hidden="true"><el-icon :size="18"><Lock /></el-icon></span>
          <div class="lock-copy">
            <strong>已锁版 · 只读快照</strong>
            <span>
              锁版后题目、锚点、覆盖映射与题单 hash 固定，保证面试与导出可复现；前端不提供编辑、解锁或重新生成入口。
            </span>
          </div>
          <StatusPill :status="selected.status" label="locked" size="sm" />
        </div>

        <div class="hero-stats">
          <div class="hero-stat">
            <span class="hero-stat-label">题目数</span>
            <strong data-testid="qs-detail-question-total">{{ questionSet.questions.length }}</strong>
          </div>
          <div class="hero-stat">
            <span class="hero-stat-label">覆盖维度</span>
            <strong>{{ coveredDims }}<span class="unit"> / 11</span></strong>
          </div>
          <div class="hero-stat">
            <span class="hero-stat-label">缺口映射</span>
            <strong>{{ gapMappedCount }}</strong>
          </div>
          <div class="hero-stat">
            <span class="hero-stat-label">JD 必答项</span>
            <strong>{{ mustHaveRows.length }}</strong>
          </div>
        </div>

        <dl class="info-grid">
          <div class="info-item">
            <dt>申请编号</dt>
            <dd class="mono">{{ appId }}</dd>
          </div>
          <div class="info-item">
            <dt>岗位</dt>
            <dd>{{ jobTitle }}</dd>
          </div>
          <div class="info-item">
            <dt>题单版本 / 运行版本</dt>
            <dd>题单 v{{ selected.version }} · 运行 v{{ selected.run_version ?? '—' }}</dd>
          </div>
          <div class="info-item">
            <dt>锁版状态</dt>
            <dd>
              <StatusPill :status="selected.status" :label="selected.status === 'locked' ? '已锁版' : undefined" size="sm" />
            </dd>
          </div>
          <div class="info-item info-wide">
            <dt>题单哈希（sha256）</dt>
            <dd class="mono" data-testid="qs-detail-hash">{{ selected.hash || questionSet.hash || '—' }}</dd>
          </div>
          <div class="info-item info-wide">
            <dt>配置快照哈希</dt>
            <dd class="mono">{{ configBundleHash }}</dd>
          </div>
          <div class="info-item">
            <dt>抽取 Prompt</dt>
            <dd class="mono">{{ questionSet.prompt_version || '—' }}</dd>
          </div>
          <div class="info-item">
            <dt>Prompt 哈希</dt>
            <dd class="mono" :title="questionSet.prompt_hash || ''">{{ shortHash(questionSet.prompt_hash, 16) }}</dd>
          </div>
          <div class="info-item">
            <dt>模型 / 模式</dt>
            <dd>{{ questionSet.model || '—' }} · {{ questionSet.mode || '—' }}</dd>
          </div>
          <div class="info-item">
            <dt>锁版时间</dt>
            <dd>{{ formatDateTime(selected.locked_at || selected.created_at) }}</dd>
          </div>
          <div class="info-item">
            <dt>生成时间</dt>
            <dd>{{ formatDateTime(selected.created_at || questionSet.created_at) }}</dd>
          </div>
          <div class="info-item info-wide">
            <dt>配置版本</dt>
            <dd class="config-versions">{{ configVersionsText }}</dd>
          </div>
        </dl>
      </section>

      <section class="analytics-grid">
        <div class="card matrix-card">
          <div class="section-head">
            <div>
              <h2 class="card-title">维度覆盖矩阵</h2>
              <p class="card-subtitle">
                对照 11 维 rubric 查看每道题的目标缺口与覆盖映射；点击题目编号可定位到下方题卡。
              </p>
            </div>
            <span class="muted count-text">{{ coveredDims }} / 11 已单列</span>
          </div>
          <div class="table-scroll">
            <table class="matrix-table" data-testid="coverage-matrix">
              <thead>
                <tr>
                  <th scope="col">维度</th>
                  <th scope="col">关联题目</th>
                  <th scope="col">覆盖说明</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in coverageRows" :key="row.id" :data-dimension="row.id">
                  <th scope="row" class="dim-cell">
                    <span class="mono dim-id">{{ row.id }}</span>
                    <span class="dim-name">{{ row.name }}</span>
                    <span class="dim-kind" :class="{ 'is-optional': !row.core }">
                      {{ row.core ? '核心' : '可选' }}
                    </span>
                  </th>
                  <td>
                    <div v-if="row.qids.length" class="qid-list">
                      <button
                        v-for="qid in row.qids"
                        :key="qid"
                        type="button"
                        class="qid-chip"
                        :aria-label="`定位到题目 ${qid}`"
                        data-testid="coverage-qid"
                        @click="jumpToQuestion(qid)"
                      >
                        {{ qid }}
                      </button>
                    </div>
                    <span v-else class="muted">—</span>
                  </td>
                  <td>
                    <span v-if="row.mode === 'gap'" class="coverage-tag is-gap">缺口映射题</span>
                    <span v-else-if="row.mode === 'gap+direct'" class="coverage-tag is-gap">缺口 + 目标缺口</span>
                    <span v-else-if="row.mode === 'direct'" class="coverage-tag is-direct">目标缺口覆盖</span>
                    <span v-else class="coverage-tag is-none">未单列</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="matrix-note">
            缺口映射来自 coverage_json.gaps，目标缺口来自题目 target_gaps。未单列的维度不会出现在题单目标中；
            面试评分仍由代码按题面与 rubric 聚合，无证据维度会记为「未充分考察」。
          </p>
        </div>

        <div class="side-stack">
          <div class="card matrix-card">
            <div class="section-head">
              <div>
                <h2 class="card-title">类别 × 难度</h2>
                <p class="card-subtitle">题单结构分布，点击题号定位题卡。</p>
              </div>
              <span class="muted count-text">{{ questionSet.questions.length }} 题</span>
            </div>
            <div class="table-scroll">
              <table class="matrix-table compact" data-testid="category-matrix">
                <thead>
                  <tr>
                    <th scope="col">类别</th>
                    <th v-for="col in categoryMatrix.columns" :key="col" scope="col">{{ col }}</th>
                    <th scope="col">合计</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in categoryMatrix.rows" :key="row.category">
                    <th scope="row">{{ row.category }}</th>
                    <td v-for="(cell, index) in row.cells" :key="`${row.category}-${index}`">
                      <div v-if="cell.length" class="qid-list">
                        <button
                          v-for="qid in cell"
                          :key="qid"
                          type="button"
                          class="qid-chip"
                          :aria-label="`定位到题目 ${qid}`"
                          @click="jumpToQuestion(qid)"
                        >
                          {{ qid }}
                        </button>
                      </div>
                      <span v-else class="muted">—</span>
                    </td>
                    <td class="total-cell">{{ row.total }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <div class="card matrix-card">
            <div class="section-head">
              <div>
                <h2 class="card-title">JD 必答项覆盖</h2>
                <p class="card-subtitle">来自 coverage_json.must_have，是岗位 JD 的 must-have 原文条目（题目需覆盖的岗位要求，不是必答面试题）；学历、年限等硬条件由 hard_filter 核验。未覆盖的条目应在面试中重点核验。</p>
              </div>
            </div>
            <ul v-if="mustHaveRows.length" class="must-list" data-testid="must-have-list">
              <li v-for="item in mustHaveRows" :key="item.name" class="must-item">
                <span class="must-name">{{ item.name }}</span>
                <span class="must-arrow" aria-hidden="true">→</span>
                <span v-if="item.qids.length" class="qid-list">
                  <button
                    v-for="qid in item.qids"
                    :key="qid"
                    type="button"
                    class="qid-chip"
                    :aria-label="`定位到题目 ${qid}`"
                    @click="jumpToQuestion(qid)"
                  >
                    {{ qid }}
                  </button>
                </span>
                <span v-else class="muted">未映射题目</span>
              </li>
            </ul>
            <p v-else class="muted empty-must">该题单未生成 JD 必答项覆盖映射。</p>
          </div>
        </div>
      </section>

      <section class="card questions-card">
        <div class="section-head">
          <div>
            <h2 class="card-title">逐题题卡</h2>
            <p class="card-subtitle">
              每题包含考察点、5·3·1 评分锚点、追问方向与参考答案要点；锁版后仅供读取与导出。
            </p>
          </div>
          <span class="muted count-text" data-testid="question-count">
            显示 {{ filteredQuestions.length }} / {{ questionSet.questions.length }} 题
          </span>
        </div>

        <div class="filters" role="search" aria-label="题目筛选">
          <div class="filter-item filter-keyword">
            <label for="question-search" class="field-label">搜索题目</label>
            <el-input
              id="question-search"
              v-model="keyword"
              :prefix-icon="Search"
              clearable
              placeholder="题号 / 题干 / 考察点 / JD 必答项"
              data-testid="question-search"
            />
          </div>
          <div class="filter-item">
            <label for="question-category" class="field-label">类别</label>
            <select
              id="question-category"
              v-model="categoryFilter"
              class="native-select"
              data-testid="category-filter"
            >
              <option value="">全部类别</option>
              <option v-for="item in categoryOptions" :key="item" :value="item">{{ item }}</option>
            </select>
          </div>
          <div class="filter-item">
            <label for="question-difficulty" class="field-label">难度</label>
            <select
              id="question-difficulty"
              v-model="difficultyFilter"
              class="native-select"
              data-testid="difficulty-filter"
            >
              <option value="">全部难度</option>
              <option v-for="item in difficultyOptions" :key="item" :value="item">{{ item }}</option>
            </select>
          </div>
          <div class="filter-reset">
            <el-button text @click="resetQuestionFilters">重置筛选</el-button>
          </div>
        </div>

        <StatePanel
          v-if="!filteredQuestions.length"
          variant="empty"
          compact
          title="没有符合条件的题目"
          description="换一个关键词、类别或难度试试，或重置筛选查看全部题目。"
          data-testid="qs-question-filter-empty"
        >
          <el-button @click="resetQuestionFilters">重置筛选</el-button>
        </StatePanel>

        <div v-else class="question-list">
          <article
            v-for="q in filteredQuestions"
            :id="`question-${q.id}`"
            :key="q.id"
            class="question-card"
            :class="{ 'is-highlight': highlightedId === q.id }"
            data-testid="question-card"
            :data-question-id="q.id"
          >
            <header class="q-head">
              <div class="q-head-left">
                <span class="q-id mono">{{ q.id }}</span>
                <StatusPill :status="q.category || '未分类'" tone="violet" size="sm" />
                <StatusPill
                  :status="q.difficulty || '未标注'"
                  :label="`难度 · ${q.difficulty || '未标注'}`"
                  :tone="difficultyTone(q.difficulty)"
                  size="sm"
                />
              </div>
              <span class="q-lock">
                <el-icon aria-hidden="true"><Lock /></el-icon>
                锁版只读 · {{ shortHash(selected.hash, 8) }}
              </span>
            </header>

            <h3 class="q-title">{{ q.question }}</h3>

            <p v-if="q.why_this_candidate" class="q-why">
              <strong>为什么问这道题</strong>
              <span>{{ q.why_this_candidate }}</span>
            </p>

            <div class="q-two-col">
              <section class="q-block">
                <h4>考察点</h4>
                <ul v-if="q.assess_points?.length" class="q-points">
                  <li v-for="(point, index) in q.assess_points" :key="index">{{ point }}</li>
                </ul>
                <p v-else class="muted">未提供考察点</p>
              </section>
              <section class="q-block">
                <h4>追问方向</h4>
                <ol v-if="q.follow_ups?.length" class="q-points q-followups">
                  <li v-for="(item, index) in q.follow_ups" :key="index">{{ item }}</li>
                </ol>
                <p v-else class="muted">未提供追问方向</p>
              </section>
            </div>

            <section class="q-block">
              <h4>5 · 3 · 1 评分锚点</h4>
              <div class="anchors">
                <div
                  v-for="spec in ANCHOR_SPECS"
                  :key="spec.key"
                  class="anchor-box"
                  :class="`tone-${spec.tone}`"
                  :data-testid="`q-anchor-${spec.key}`"
                >
                  <span class="anchor-head">
                    <span class="anchor-score">{{ spec.label }}</span>
                    <span class="anchor-caption">{{ spec.caption }}</span>
                  </span>
                  <p class="anchor-text">{{ anchorText(q, spec) || '未提供该档锚点' }}</p>
                </div>
              </div>
            </section>

            <section class="q-block outline-block">
              <h4>参考答案要点</h4>
              <p class="outline-text">{{ q.reference_answer_outline || '未提供参考答案要点' }}</p>
            </section>

            <div class="q-tag-rows">
              <div v-if="q.target_gaps?.length" class="q-tag-row">
                <span class="q-tag-label">目标缺口</span>
                <span class="qid-list">
                  <span v-for="gap in q.target_gaps" :key="gap" class="tag-chip">
                    {{ gap }} {{ dimensionName(gap) }}
                  </span>
                </span>
              </div>
              <div v-if="q.must_have_refs?.length" class="q-tag-row">
                <span class="q-tag-label" title="岗位 JD 的 must-have 原文条目（该题覆盖的岗位要求，不是必答面试题）">JD 必答项</span>
                <span class="qid-list">
                  <span v-for="ref in q.must_have_refs" :key="ref" class="tag-chip is-must">
                    {{ ref }}
                  </span>
                </span>
              </div>
              <div v-if="q.source_question_id || q.source_question_url" class="q-tag-row">
                <span class="q-tag-label">来源题</span>
                <span v-if="q.source_question_id" class="tag-chip mono">{{ q.source_question_id }}</span>
                <a
                  v-if="q.source_question_url"
                  class="source-link"
                  :href="q.source_question_url"
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  打开来源链接
                </a>
              </div>
            </div>

            <details v-if="totalRefs(q)" class="q-refs">
              <summary>原文与证据引用（{{ totalRefs(q) }} 条）</summary>
              <div class="ref-groups">
                <div v-if="q.resume_refs?.length" class="ref-group">
                  <span class="ref-label">简历引用</span>
                  <div class="ref-chips">
                    <span v-for="ref in q.resume_refs" :key="ref" class="ref-chip mono">{{ ref }}</span>
                  </div>
                </div>
                <div v-if="q.evidence_refs?.length" class="ref-group">
                  <span class="ref-label">证据引用</span>
                  <div class="ref-chips">
                    <span v-for="ref in q.evidence_refs" :key="ref" class="ref-chip mono">{{ ref }}</span>
                  </div>
                </div>
              </div>
            </details>

            <footer class="q-foot">
              <span class="q-foot-status" :class="{ 'has-gap': missingFields(q).length > 0 }">
                <el-icon aria-hidden="true">
                  <component :is="missingFields(q).length ? WarningFilled : CircleCheck" />
                </el-icon>
                <template v-if="missingFields(q).length">
                  校验状态：随题单锁版通过（{{ selected.status }}）· 字段缺项：{{ missingFields(q).join('、') }}
                </template>
                <template v-else>
                  校验状态：随题单锁版通过（{{ selected.status }}）· 题干、锚点、追问与要点齐备
                </template>
              </span>
              <span class="q-foot-meta">类别 {{ q.category || '未分类' }} · 难度 {{ q.difficulty || '未标注' }}</span>
            </footer>
          </article>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.qs-detail-page {
  display: flex;
  flex-direction: column;
  gap: var(--space-5);
}

.back-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
  margin-bottom: calc(-1 * var(--space-2));
}

.version-switch {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}

.version-switch .field-label {
  white-space: nowrap;
}

.version-switch .native-select {
  width: auto;
  min-width: 240px;
  height: 32px;
}

.hero-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.lock-banner {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  padding: 12px 14px;
  border: 1px solid var(--c-success-border);
  border-radius: var(--radius-md);
  background: var(--c-success-soft);
}

.lock-icon {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: 50%;
  border: 1px solid var(--c-success-border);
  background: var(--c-surface);
  color: var(--c-success);
}

.lock-copy {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}

.lock-copy strong {
  font-size: var(--text-sm);
  color: var(--c-success);
}

.lock-copy span {
  font-size: var(--text-xs);
  color: var(--c-text-secondary);
  line-height: 1.6;
}

.hero-stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-3);
}

.hero-stat {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px 14px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface-soft);
  min-width: 0;
}

.hero-stat-label {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-muted);
  letter-spacing: 0.04em;
}

.hero-stat strong {
  font-size: var(--text-2xl);
  font-weight: 800;
  line-height: 1.15;
  color: var(--c-text);
  font-variant-numeric: tabular-nums;
}

.unit {
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--c-text-muted);
}

.info-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-3) var(--space-4);
  margin: 0;
  padding-top: var(--space-3);
  border-top: 1px solid var(--c-border);
}

.info-item {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.info-item.info-wide {
  grid-column: span 2;
}

.info-item dt {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-muted);
}

.info-item dd {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--c-text);
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.config-versions {
  color: var(--c-text-secondary);
  font-size: var(--text-xs);
}

.analytics-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.45fr) minmax(0, 1fr);
  gap: var(--space-4);
  align-items: start;
}

.matrix-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  min-width: 0;
}

.side-stack {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  min-width: 0;
}

.count-text {
  font-size: var(--text-sm);
  white-space: nowrap;
}

.table-scroll {
  overflow-x: auto;
}

.matrix-table {
  width: 100%;
  min-width: 520px;
  border-collapse: collapse;
  font-size: var(--text-sm);
}

.matrix-table.compact {
  min-width: 420px;
}

.matrix-table th,
.matrix-table td {
  padding: 8px 8px;
  border-bottom: 1px solid var(--c-border);
  text-align: left;
  vertical-align: middle;
}

.matrix-table thead th {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-muted);
  background: var(--c-surface-soft);
  white-space: nowrap;
}

.matrix-table tbody th {
  font-weight: 600;
  color: var(--c-text);
}

.dim-cell {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.dim-id {
  font-size: var(--text-xs);
  color: var(--c-primary-strong);
  font-weight: 700;
}

.dim-name {
  font-size: var(--text-sm);
}

.dim-kind {
  padding: 1px 6px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--c-border);
  background: var(--c-surface-soft);
  font-size: 10px;
  color: var(--c-text-muted);
  white-space: nowrap;
}

.dim-kind.is-optional {
  border-style: dashed;
}

.qid-list {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px;
}

.qid-chip {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 2px 8px;
  border: 1px solid var(--c-primary-border);
  border-radius: var(--radius-pill);
  background: var(--c-primary-soft);
  color: var(--c-primary-strong);
  font-size: var(--text-xs);
  font-weight: 700;
  line-height: 1.5;
  cursor: pointer;
  transition: background var(--transition-fast), color var(--transition-fast);
}

.qid-chip:hover {
  background: var(--c-primary);
  color: #fff;
}

.qid-chip:focus-visible {
  outline: 2px solid var(--c-primary);
  outline-offset: 2px;
}

.coverage-tag {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  border: 1px solid transparent;
  font-size: var(--text-xs);
  font-weight: 700;
  white-space: nowrap;
}

.coverage-tag.is-gap {
  background: var(--c-warning-soft);
  border-color: var(--c-warning-border);
  color: var(--c-warning);
}

.coverage-tag.is-direct {
  background: var(--c-info-soft);
  border-color: var(--c-info-border);
  color: var(--c-info);
}

.coverage-tag.is-none {
  background: var(--c-surface-soft);
  border-color: var(--c-border);
  color: var(--c-text-muted);
}

.matrix-note {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  line-height: 1.7;
}

.must-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  margin: 0;
  padding: 0;
  list-style: none;
}

.must-item {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
  padding: 8px 10px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-sm);
  background: var(--c-surface-soft);
}

.must-name {
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--c-text);
}

.must-arrow {
  color: var(--c-text-muted);
  font-size: var(--text-xs);
}

.empty-must {
  margin: 0;
  font-size: var(--text-sm);
}

.questions-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.filters {
  display: grid;
  grid-template-columns: minmax(220px, 1.6fr) minmax(160px, 1fr) minmax(160px, 1fr) auto;
  gap: var(--space-3);
  align-items: end;
}

.filter-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.filter-reset {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  padding-bottom: 2px;
}

.question-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.question-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-5);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-lg);
  background: var(--c-surface);
  scroll-margin-top: calc(var(--topbar-height) + 24px);
  transition: border-color var(--transition-fast), box-shadow var(--transition-fast);
}

.question-card.is-highlight {
  border-color: var(--c-primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.14);
}

.q-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.q-head-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.q-id {
  display: inline-flex;
  align-items: center;
  padding: 2px 9px;
  border-radius: var(--radius-sm);
  background: var(--c-text);
  color: #fff;
  font-size: var(--text-xs);
  font-weight: 700;
}

.q-lock {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  white-space: nowrap;
}

.q-title {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 700;
  line-height: 1.6;
  color: var(--c-text);
  overflow-wrap: anywhere;
}

.q-why {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 0;
  padding: 10px 12px;
  border-left: 3px solid var(--c-primary);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
  background: var(--c-primary-soft);
  font-size: var(--text-sm);
  color: var(--c-text-secondary);
  line-height: 1.7;
}

.q-why strong {
  font-size: var(--text-xs);
  color: var(--c-primary-strong);
  letter-spacing: 0.04em;
}

.q-two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-4);
  align-items: start;
}

.q-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.q-block h4 {
  margin: 0;
  font-size: var(--text-xs);
  font-weight: 800;
  letter-spacing: 0.06em;
  color: var(--c-text-muted);
}

.q-points {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: var(--text-sm);
  color: var(--c-text);
  line-height: 1.7;
}

.q-points li::marker {
  color: var(--c-text-muted);
  font-weight: 700;
}

.q-followups {
  padding-left: 18px;
}

.anchors {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-3);
}

.anchor-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface-soft);
  min-width: 0;
}

.anchor-box.tone-high {
  border-left: 3px solid var(--c-success);
}

.anchor-box.tone-mid {
  border-left: 3px solid var(--c-warning);
}

.anchor-box.tone-low {
  border-left: 3px solid var(--c-danger);
}

.anchor-head {
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.anchor-score {
  font-size: var(--text-sm);
  font-weight: 800;
  color: var(--c-text);
}

.anchor-caption {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-muted);
}

.anchor-text {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--c-text-secondary);
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.outline-block {
  padding: 10px 12px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface-soft);
}

.outline-text {
  margin: 0;
  font-size: var(--text-sm);
  line-height: 1.8;
  color: var(--c-text);
  overflow-wrap: anywhere;
}

.q-tag-rows {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.q-tag-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.q-tag-label {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-muted);
  white-space: nowrap;
}

.tag-chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-pill);
  background: var(--c-surface);
  font-size: var(--text-xs);
  color: var(--c-text-secondary);
  line-height: 1.5;
}

.tag-chip.is-must {
  border-color: var(--c-info-border);
  background: var(--c-info-soft);
  color: var(--c-info);
  font-weight: 700;
}

.source-link {
  font-size: var(--text-xs);
  color: var(--c-primary-strong);
  font-weight: 700;
  text-decoration: underline;
  overflow-wrap: anywhere;
}

.q-refs {
  border-top: 1px dashed var(--c-border);
  padding-top: var(--space-2);
}

.q-refs summary {
  cursor: pointer;
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-secondary);
}

.q-refs summary:focus-visible {
  outline: 2px solid var(--c-primary);
  outline-offset: 2px;
}

.ref-groups {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  margin-top: var(--space-3);
}

.ref-group {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.ref-label {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-muted);
}

.ref-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.ref-chip {
  display: inline-flex;
  max-width: 100%;
  padding: 2px 7px;
  border-radius: var(--radius-sm);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
  font-size: 11px;
  color: var(--c-text-secondary);
  overflow-wrap: anywhere;
}

.q-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
  padding-top: var(--space-3);
  border-top: 1px solid var(--c-border);
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.q-foot-status {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--c-success);
  font-weight: 700;
}

.q-foot-status.has-gap {
  color: var(--c-warning);
}

.q-foot-meta {
  white-space: nowrap;
}

@media (max-width: 1180px) {
  .analytics-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .info-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 860px) {
  .hero-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .filters {
    grid-template-columns: minmax(0, 1fr);
  }

  .filter-reset {
    justify-content: flex-start;
    padding-bottom: 0;
  }

  .q-two-col {
    grid-template-columns: minmax(0, 1fr);
  }

  .anchors {
    grid-template-columns: minmax(0, 1fr);
  }

  .info-item.info-wide {
    grid-column: span 1;
  }
}

@media (max-width: 640px) {
  .version-switch {
    width: 100%;
  }

  .version-switch .native-select {
    flex: 1;
    min-width: 0;
  }
}
</style>
