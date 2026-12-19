<script setup lang="ts">
/**
 * 面试间入口：选择人设（来自 /api/personas）、候选人与已锁版题单，开启 Mock 面试；
 * 同时展示历史面试场次与终评报告入口。人设数据完全来自后端接口，不在前端硬编码。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  ArrowRight,
  ChatLineRound,
  CircleCheck,
  Lock,
  Plus,
  Refresh,
  Tickets,
  Warning,
} from '@element-plus/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import StatePanel from '@/components/StatePanel.vue'
import StatusPill from '@/components/StatusPill.vue'
import { ApiClientError, errorMessage } from '@/api/client'
import { createInterview, listInterviews, listJobs, listPersonas, listScreenings } from '@/api'
import type { InterviewView, JobRecord, PersonaInfo, ScreeningRow } from '@/api/types'
import { formatDateTime, shortHash } from '@/utils/format'

const router = useRouter()

const loading = ref(true)
const refreshing = ref(false)
const loadError = ref('')
const personas = ref<PersonaInfo[]>([])
const personasLoading = ref(true)
const personasError = ref('')
const personasErrorStatus = ref(0)
const screenings = ref<ScreeningRow[]>([])
const jobs = ref<JobRecord[]>([])
const interviews = ref<InterviewView[]>([])

const selectedPersonaId = ref('')
const selectedCandidateKey = ref('')
const totalTurns = ref<number | null>(12)
const creating = ref(false)
const createError = ref('')

function isPersonaAvailable(persona: PersonaInfo): boolean {
  return persona.available !== false && (!persona.status || persona.status === 'active')
}

const availablePersonas = computed(() => personas.value.filter((p) => isPersonaAvailable(p)))
const selectedPersona = computed(() => personas.value.find((p) => p.persona_id === selectedPersonaId.value) || null)

const lockedCandidates = computed(() =>
  screenings.value
    .filter((row) => Boolean(row.current_question_set_id))
    .sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || ''))),
)
const selectedCandidate = computed(
  () =>
    lockedCandidates.value.find((row) => `${row.application_id}::${row.run_version}` === selectedCandidateKey.value) ||
    null,
)
const jobTitleMap = computed(() => {
  const map: Record<string, string> = {}
  for (const job of jobs.value) map[job.job_id] = job.title
  return map
})

function jobTitleOf(row: ScreeningRow): string {
  return row.job_title || (row.job_id ? jobTitleMap.value[row.job_id] || row.job_id : '') || '未命名岗位'
}

const stats = computed(() => ({
  personas: availablePersonas.value.length,
  candidates: lockedCandidates.value.length,
  sessions: interviews.value.length,
  awaitingHr: interviews.value.filter((item) => item.status === 'awaiting_hr').length,
}))

function personaLabelOf(view: InterviewView): string {
  const snap = view.persona_snapshot as Record<string, unknown> | undefined
  return String(snap?.label || view.persona_id || '未记录人设')
}

async function loadPersonas() {
  personasLoading.value = true
  personasError.value = ''
  personasErrorStatus.value = 0
  try {
    const data = await listPersonas()
    personas.value = data.personas || []
    if (selectedPersonaId.value && !personas.value.some((p) => p.persona_id === selectedPersonaId.value)) {
      selectedPersonaId.value = ''
    }
    if (!selectedPersonaId.value && availablePersonas.value.length) {
      selectedPersonaId.value = availablePersonas.value[0].persona_id
    }
  } catch (err) {
    personas.value = []
    personasErrorStatus.value = err instanceof ApiClientError ? err.status : 0
    personasError.value = errorMessage(err, '人设列表加载失败，请稍后重试。')
  } finally {
    personasLoading.value = false
  }
}

async function loadWorkspace() {
  loadError.value = ''
  try {
    const [jobData, screeningData, interviewData] = await Promise.all([
      listJobs(true),
      listScreenings(),
      listInterviews(),
    ])
    jobs.value = jobData.jobs || []
    screenings.value = screeningData.screenings || []
    interviews.value = interviewData.interviews || []
    if (
      selectedCandidateKey.value &&
      !lockedCandidates.value.some((row) => `${row.application_id}::${row.run_version}` === selectedCandidateKey.value)
    ) {
      selectedCandidateKey.value = ''
    }
    if (!selectedCandidateKey.value && lockedCandidates.value.length) {
      const first = lockedCandidates.value[0]
      selectedCandidateKey.value = `${first.application_id}::${first.run_version}`
    }
  } catch (err) {
    loadError.value = errorMessage(err, '面试工作台数据加载失败，请稍后重试。')
  }
}

async function loadAll(silent = false) {
  if (silent) refreshing.value = true
  else loading.value = true
  await Promise.all([loadPersonas(), loadWorkspace()])
  loading.value = false
  refreshing.value = false
}

function selectPersona(persona: PersonaInfo) {
  if (!isPersonaAvailable(persona)) return
  selectedPersonaId.value = persona.persona_id
  createError.value = ''
}

function createErrorText(err: unknown): string {
  if (err instanceof ApiClientError) {
    if (err.code === 'QUESTION_SET_NOT_LOCKED') {
      return '所选候选人的题单尚未锁版或不存在：请先在匹配报告中提交 HR「通过」决策生成锁版题单。'
    }
    if (err.code === 'UNKNOWN_PERSONA' || err.code === 'PERSONA_UNKNOWN') {
      return '所选人设不在白名单或配置不可用，请刷新人设列表后重试。'
    }
    if (err.code === 'INTERVIEW_ALREADY_EXISTS') {
      return '该面试场次已存在，请直接进入历史面试场次查看。'
    }
    if (err.code === 'QUESTION_SET_EMPTY') {
      return '所选题单没有任何题目，无法开始面试，请重新生成题单。'
    }
    return err.message
  }
  return errorMessage(err, '创建面试失败，请稍后重试。')
}

async function handleCreate() {
  createError.value = ''
  if (!selectedPersona.value) {
    createError.value = '请先选择一个可用的人设。'
    return
  }
  if (!selectedCandidate.value) {
    createError.value = '请选择一个已有锁版题单的候选人。'
    return
  }
  if (totalTurns.value !== null && totalTurns.value !== undefined) {
    const value = Number(totalTurns.value)
    if (!Number.isInteger(value) || value < 4 || value > 12) {
      createError.value = '总轮次上限需为 4–12 的整数（默认 12）。'
      return
    }
  }
  creating.value = true
  try {
    const row = selectedCandidate.value
    const view = await createInterview({
      application_id: row.application_id,
      persona_id: selectedPersona.value.persona_id,
      question_set_id: row.current_question_set_id,
      run_version: row.run_version,
      total_turns_max: totalTurns.value ?? undefined,
    })
    ElMessage.success('面试已创建，正在进入面试间…')
    await router.push(`/interviews/${encodeURIComponent(view.interview_id)}`)
  } catch (err) {
    createError.value = createErrorText(err)
    ElMessage.error(createError.value)
  } finally {
    creating.value = false
  }
}

function goRoom(interviewId: string) {
  void router.push(`/interviews/${encodeURIComponent(interviewId)}`)
}

function goReport(interviewId: string) {
  void router.push(`/interviews/${encodeURIComponent(interviewId)}/report`)
}

const dateText = (value?: string | null) => formatDateTime(value)

onMounted(() => {
  void loadAll()
})
</script>

<template>
  <div class="page interviews-page">
    <PageHeader
      eyebrow="场景二 · 模拟面试"
      title="选择人设，开始一场有记忆的面试"
      description="从已锁版题单出发，选择面试官人设进入实时面试间；人设只影响表达语气，判断节点与评分不读取人设。"
    >
      <template #actions>
        <button type="button" class="btn-ghost" :disabled="refreshing" data-testid="interviews-refresh" @click="loadAll(true)">
          <el-icon><Refresh /></el-icon>
          <span>{{ refreshing ? '刷新中…' : '刷新' }}</span>
        </button>
        <button type="button" class="btn-soft" data-testid="interviews-goto-reports" @click="router.push('/final-reports')">
          <span>终评报告</span>
          <el-icon><ArrowRight /></el-icon>
        </button>
      </template>
    </PageHeader>

    <div v-if="loadError" class="alert-error" role="alert" data-testid="interviews-load-error">
      <el-icon><Warning /></el-icon>
      <span>{{ loadError }}</span>
      <button type="button" class="link-btn" @click="loadAll()">重试</button>
    </div>

    <div class="stats-grid">
      <article class="stat-card card">
        <p class="stat-label">可用人设</p>
        <p class="stat-value" data-testid="stat-personas">{{ stats.personas }}</p>
        <p class="stat-sub">来自 <code>/api/personas</code> 白名单</p>
      </article>
      <article class="stat-card card">
        <p class="stat-label">可面试候选人</p>
        <p class="stat-value">{{ stats.candidates }}</p>
        <p class="stat-sub">已通过 HR 并生成锁版题单</p>
      </article>
      <article class="stat-card card">
        <p class="stat-label">面试场次</p>
        <p class="stat-value">{{ stats.sessions }}</p>
        <p class="stat-sub">含进行中 / 已终评场次</p>
      </article>
      <article class="stat-card card is-accent">
        <p class="stat-label">待 HR 决策</p>
        <p class="stat-value">{{ stats.awaitingHr }}</p>
        <p class="stat-sub">报告已生成，等待终局反馈</p>
      </article>
    </div>

    <!-- 一、选择人设 -->
    <section class="card section-card">
      <div class="section-top">
        <div>
          <p class="eyebrow">第一步 · 选角</p>
          <h2 class="section-title">选择面试官人设</h2>
          <p class="section-desc">
            人设仅用于生成面试官回复（表达风格）；评分、计划与验证节点完全不读取人设。锁定后不可更换，换角色需新建场次。
          </p>
        </div>
        <span class="section-tag">人设锁角 · 快照可复现</span>
      </div>

      <StatePanel
        v-if="personasLoading"
        variant="loading"
        title="正在加载人设列表…"
        :loading-rows="2"
      />
      <div v-else-if="personasError" data-testid="personas-error">
        <StatePanel
          variant="error"
          title="人设列表接口尚未就绪"
          :description="
            personasErrorStatus === 404
              ? `GET /api/personas 返回 404：${personasError}。后端人设读模型就绪后即可在此选择角色；页面不硬编码任何角色数据。`
              : personasError
          "
        >
          <button type="button" class="btn-ghost" data-testid="personas-retry" @click="loadPersonas">重试加载人设</button>
        </StatePanel>
      </div>
      <StatePanel
        v-else-if="!personas.length"
        variant="empty"
        title="尚未配置可用人设"
        description="后端返回的人设列表为空。请检查 config/personas 白名单与配置文件后刷新。"
      >
        <button type="button" class="btn-ghost" @click="loadPersonas">刷新人设</button>
      </StatePanel>
      <div v-else class="persona-grid" role="radiogroup" aria-label="面试官人设">
        <button
          v-for="persona in personas"
          :key="persona.persona_id"
          type="button"
          class="persona-card"
          :class="{ 'is-selected': selectedPersonaId === persona.persona_id, 'is-disabled': !isPersonaAvailable(persona) }"
          role="radio"
          :aria-checked="selectedPersonaId === persona.persona_id"
          :disabled="!isPersonaAvailable(persona)"
          :data-testid="`persona-card-${persona.persona_id}`"
          @click="selectPersona(persona)"
        >
          <div class="persona-top">
            <span class="persona-avatar" aria-hidden="true">{{ String(persona.label || persona.persona_id).slice(0, 1) }}</span>
            <div class="persona-title">
              <p class="persona-name">{{ persona.label || persona.persona_id }}</p>
              <p class="persona-id mono">{{ persona.persona_id }} · v{{ persona.version || '—' }}</p>
            </div>
            <span class="persona-radio" aria-hidden="true">
              <el-icon v-if="selectedPersonaId === persona.persona_id"><CircleCheck /></el-icon>
            </span>
          </div>
          <p class="persona-desc">{{ persona.description || '未提供角色说明（以 config/personas 配置为准）。' }}</p>
          <div class="persona-tags">
            <span class="mini-tag" :class="isPersonaAvailable(persona) ? 'is-ok' : 'is-off'">
              {{ isPersonaAvailable(persona) ? '可用' : '未启用' }}
            </span>
            <span class="mini-tag mono" v-if="persona.prompt_hash">hash {{ shortHash(persona.prompt_hash, 12) }}</span>
            <span class="mini-tag" v-if="persona.core_version">核心提示词 v{{ persona.core_version }}</span>
          </div>
          <div class="persona-foot">
            <el-icon><Lock /></el-icon>
            <span>{{
              selectedPersonaId === persona.persona_id
                ? '已选择 · 创建后锁定人设快照'
                : isPersonaAvailable(persona)
                  ? '点击选择该人设'
                  : '当前不可选择'
            }}</span>
          </div>
        </button>
      </div>
    </section>

    <!-- 二、候选人与题单 -->
    <section class="card section-card">
      <div class="section-top">
        <div>
          <p class="eyebrow">第二步 · 确定题单与轮次</p>
          <h2 class="section-title">选择候选人与锁版题单</h2>
          <p class="section-desc">
            面试只读取 HR 通过后生成的锁版题单；草稿或未生成题单的筛选运行不会出现在候选中。
          </p>
        </div>
        <span class="section-tag" v-if="selectedCandidate">
          运行 v{{ selectedCandidate.run_version }} · {{ selectedCandidate.status || '已就绪' }}
        </span>
      </div>

      <StatePanel
        v-if="loading"
        variant="loading"
        title="正在加载候选人与题单…"
        :loading-rows="2"
      />
      <StatePanel
        v-else-if="!lockedCandidates.length"
        variant="info"
        title="尚无可面试的已锁版题单"
        description="请先上传简历并创建筛选，再在匹配报告中提交 HR「通过」决策生成锁版题单，然后回到这里选择候选人开始面试。"
      >
        <button type="button" class="btn-soft" @click="router.push('/candidates')">去上传与排行</button>
        <button type="button" class="btn-ghost" @click="router.push('/reports')">去匹配报告</button>
      </StatePanel>
      <div v-else class="setup-grid">
        <div class="field">
          <label for="interview-candidate-select">候选人与锁版题单 <span class="req">*</span></label>
          <select id="interview-candidate-select" v-model="selectedCandidateKey" class="select-input" data-testid="interview-candidate-select">
            <option v-for="row in lockedCandidates" :key="`${row.application_id}::${row.run_version}`" :value="`${row.application_id}::${row.run_version}`">
              {{ row.application_id }} · {{ jobTitleOf(row) }} · 题单 {{ row.current_question_set_id }}（v{{ row.run_version }}）
            </option>
          </select>
          <p class="field-hint">候选人按申请编号与运行版本选择；同一申请可存在多个运行版本。</p>
        </div>
        <div class="field">
          <label for="interview-total-turns">总轮次上限</label>
          <input
            id="interview-total-turns"
            v-model.number="totalTurns"
            class="select-input"
            type="number"
            min="4"
            max="12"
            step="1"
            data-testid="interview-total-turns"
          />
          <p class="field-hint">4–12 的整数；Mock 演示默认 12 轮，完整覆盖 10 题与追问预算（可提前结束）。</p>
        </div>
        <div v-if="selectedCandidate" class="candidate-summary">
          <div>
            <p class="summary-label">申请编号</p>
            <p class="summary-value mono">{{ selectedCandidate.application_id }}</p>
          </div>
          <div>
            <p class="summary-label">岗位</p>
            <p class="summary-value">{{ jobTitleOf(selectedCandidate) }}</p>
          </div>
          <div>
            <p class="summary-label">简历文件</p>
            <p class="summary-value">{{ selectedCandidate.filename || '未记录文件名' }}</p>
          </div>
          <div>
            <p class="summary-label">锁版题单</p>
            <p class="summary-value mono">{{ selectedCandidate.current_question_set_id }}</p>
          </div>
        </div>
        <div class="setup-actions">
          <p class="setup-note">
            <el-icon><Tickets /></el-icon>
            <span>创建后首轮回答前即写入锁定人设快照；Mock 模式无需网络与 Key。</span>
          </p>
          <button
            type="button"
            class="btn-primary"
            :disabled="creating || !selectedPersona || !selectedCandidate"
            data-testid="interview-create"
            @click="handleCreate"
          >
            <el-icon><Plus /></el-icon>
            <span>{{ creating ? '正在创建面试…' : '开始 Mock 面试' }}</span>
          </button>
        </div>
        <p v-if="createError" class="alert-error is-inline" role="alert" data-testid="interview-create-error">
          <el-icon><Warning /></el-icon>
          <span>{{ createError }}</span>
        </p>
      </div>
    </section>

    <!-- 三、历史场次 -->
    <section class="card section-card" data-testid="interview-history">
      <div class="section-top">
        <div>
          <p class="eyebrow">场次记录</p>
          <h2 class="section-title">面试场次</h2>
          <p class="section-desc">
            展示全部已创建场次；进行中可进入面试间继续作答，待 HR 决策或已完成的场次可查看终评报告并提交 HR 决策。
          </p>
        </div>
        <span class="section-tag">共 {{ interviews.length }} 场</span>
      </div>

      <StatePanel
        v-if="loading"
        variant="loading"
        title="正在加载面试场次…"
        :loading-rows="3"
      />
      <StatePanel
        v-else-if="!interviews.length"
        variant="empty"
        title="还没有面试场次"
        description="完成上方两步后即可创建第一场 Mock 面试；面试结束后会在这里生成终评报告入口。"
      />
      <div v-else class="history-list">
        <div class="history-head" aria-hidden="true">
          <span>面试 / 候选人</span>
          <span>人设</span>
          <span>状态</span>
          <span>轮次</span>
          <span>录用建议</span>
          <span>HR 决策</span>
          <span class="align-right">操作</span>
        </div>
        <article v-for="item in interviews" :key="item.interview_id" class="history-row" :data-testid="`interview-row-${item.interview_id}`">
          <div class="history-main">
            <p class="history-id mono">{{ item.interview_id }}</p>
            <p class="history-sub">{{ String(item.application_id ?? '') }} · {{ dateText(String(item.created_at || item.started_at || '')) }}</p>
          </div>
          <div class="history-persona">
            <p class="history-cell">{{ personaLabelOf(item) }}</p>
            <p class="history-sub mono">{{ item.persona_id }}<template v-if="item.persona_version"> · v{{ item.persona_version }}</template></p>
          </div>
          <div><StatusPill :status="item.status" size="sm" /></div>
          <div class="history-turn">
            <p class="history-cell">{{ item.turn_no ?? 0 }} / {{ item.total_turns_max ?? '—' }}</p>
            <p class="history-sub">{{ item.phase || '—' }}</p>
          </div>
          <div>
            <StatusPill v-if="item.report_meta?.recommendation" :status="item.report_meta.recommendation" size="sm" />
            <span v-else class="history-sub">—</span>
          </div>
          <div>
            <StatusPill
              v-if="item.report_meta?.hr_decision || item.hr_decision?.decision"
              :status="item.report_meta?.hr_decision || item.hr_decision?.decision"
              size="sm"
            />
            <span v-else class="history-sub">{{ item.status === 'awaiting_hr' ? '待决策' : '—' }}</span>
          </div>
          <div class="history-actions">
            <button type="button" class="btn-ghost" :data-testid="`interview-enter-${item.interview_id}`" @click="goRoom(item.interview_id)">
              <el-icon><ChatLineRound /></el-icon>
              <span>{{ item.status === 'awaiting_hr' || item.status === 'completed' ? '面试间' : '继续面试' }}</span>
            </button>
            <button
              v-if="item.status === 'awaiting_hr' || item.status === 'completed' || item.report_meta"
              type="button"
              class="btn-soft"
              :data-testid="`interview-report-${item.interview_id}`"
              @click="goReport(item.interview_id)"
            >
              <span>终评报告</span>
            </button>
          </div>
        </article>
      </div>
    </section>
  </div>
</template>

<style scoped>
.interviews-page {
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
.alert-error {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  border-radius: var(--radius-sm);
  background: var(--c-danger-soft);
  border: 1px solid var(--c-danger-border);
  color: var(--c-danger);
  font-size: var(--text-sm);
  line-height: var(--leading-normal);
}
.alert-error.is-inline {
  margin: 0;
}
.alert-error .el-icon {
  flex: none;
}
.stats-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-4);
}
.stat-card {
  padding: var(--space-4) var(--space-5);
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.stat-card.is-accent {
  background: linear-gradient(135deg, #f8fafc 0%, #eff6ff 100%);
  border-color: var(--c-primary-border);
}
.stat-label {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  font-weight: 600;
}
.stat-value {
  margin: 0;
  font-size: 28px;
  font-weight: 800;
  color: var(--c-text);
  line-height: 1.2;
  letter-spacing: -0.01em;
}
.stat-sub {
  margin: 0;
  font-size: 11px;
  color: var(--c-text-muted);
}
.stat-sub code {
  font-family: var(--font-mono);
  font-size: 10px;
  background: var(--c-surface-soft);
  border-radius: 4px;
  padding: 1px 4px;
}
.section-card {
  padding: var(--space-5) var(--space-6);
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}
.section-top {
  display: flex;
  justify-content: space-between;
  gap: var(--space-4);
  align-items: flex-start;
  flex-wrap: wrap;
}
.section-title {
  margin: 2px 0 6px;
  font-size: var(--text-xl);
  color: var(--c-text);
  letter-spacing: -0.01em;
}
.section-desc {
  margin: 0;
  max-width: 76ch;
  font-size: var(--text-sm);
  color: var(--c-text-secondary);
  line-height: var(--leading-normal);
}
.section-tag {
  flex: none;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--c-primary-strong);
  background: var(--c-primary-soft);
  border: 1px solid var(--c-primary-border);
  border-radius: var(--radius-pill);
  padding: 4px 12px;
  white-space: nowrap;
}
.persona-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-4);
}
.persona-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-4);
  border-radius: var(--radius-md);
  border: 1px solid var(--c-border);
  background: var(--c-surface);
  text-align: left;
  cursor: pointer;
  transition: all var(--transition-fast);
}
.persona-card:hover:not(.is-disabled) {
  border-color: var(--c-primary-border);
  box-shadow: var(--shadow-card);
  transform: translateY(-1px);
}
.persona-card:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring);
}
.persona-card.is-selected {
  border-color: var(--c-primary);
  background: linear-gradient(180deg, #ffffff 0%, #f5f8ff 100%);
  box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.14);
}
.persona-card.is-disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.persona-top {
  display: flex;
  align-items: center;
  gap: var(--space-3);
}
.persona-avatar {
  flex: none;
  width: 42px;
  height: 42px;
  border-radius: 12px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--grad-brand);
  color: #fff;
  font-size: var(--text-lg);
  font-weight: 700;
}
.persona-card.is-selected .persona-avatar {
  box-shadow: 0 6px 16px rgba(59, 130, 246, 0.3);
}
.persona-title {
  min-width: 0;
  flex: 1;
}
.persona-name {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 700;
  color: var(--c-text);
}
.persona-id {
  margin: 2px 0 0;
  font-size: 11px;
  color: var(--c-text-muted);
  overflow-wrap: anywhere;
}
.persona-radio {
  flex: none;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  border: 1px solid var(--c-border-strong);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--c-primary);
}
.persona-card.is-selected .persona-radio {
  border-color: var(--c-primary);
  background: var(--c-primary-soft);
}
.persona-desc {
  margin: 0;
  min-height: 60px;
  font-size: var(--text-sm);
  color: var(--c-text-secondary);
  line-height: var(--leading-normal);
}
.persona-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.mini-tag {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--c-border);
  background: var(--c-surface-soft);
  color: var(--c-text-secondary);
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.mini-tag.mono {
  font-family: var(--font-mono);
}
.mini-tag.is-ok {
  color: var(--c-success);
  background: var(--c-success-soft);
  border-color: var(--c-success-border);
}
.mini-tag.is-off {
  color: var(--c-text-muted);
}
.persona-foot {
  display: flex;
  align-items: center;
  gap: 5px;
  padding-top: var(--space-2);
  border-top: 1px dashed var(--c-border);
  font-size: 11px;
  color: var(--c-text-muted);
}
.persona-card.is-selected .persona-foot {
  color: var(--c-primary-strong);
  font-weight: 600;
}
.setup-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.6fr) minmax(160px, 0.6fr);
  gap: var(--space-4);
}
.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.field label {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text);
}
.req {
  color: var(--c-danger);
}
.select-input {
  width: 100%;
  padding: 9px 12px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-sm);
  background: var(--c-surface);
  color: var(--c-text);
  font-size: var(--text-sm);
  font-family: inherit;
}
.select-input:focus {
  outline: none;
  border-color: var(--c-primary);
  box-shadow: var(--focus-ring);
}
.field-hint {
  margin: 0;
  font-size: 11px;
  color: var(--c-text-muted);
  line-height: 1.5;
}
.candidate-summary {
  grid-column: 1 / -1;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  border-radius: var(--radius-md);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
}
.summary-label {
  margin: 0 0 2px;
  font-size: 11px;
  color: var(--c-text-muted);
}
.summary-value {
  margin: 0;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--c-text);
  overflow-wrap: anywhere;
}
.setup-actions {
  grid-column: 1 / -1;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: var(--space-4);
  flex-wrap: wrap;
}
.setup-note {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}
.setup-grid > .alert-error {
  grid-column: 1 / -1;
}
.history-list {
  display: flex;
  flex-direction: column;
}
.history-head,
.history-row {
  display: grid;
  grid-template-columns: minmax(220px, 1.5fr) minmax(150px, 1fr) 110px 90px 100px 100px minmax(180px, auto);
  gap: var(--space-3);
  align-items: center;
  padding: 12px 6px;
}
.history-head {
  font-size: 11px;
  font-weight: 700;
  color: var(--c-text-muted);
  border-bottom: 1px solid var(--c-border);
  padding-top: 0;
  padding-bottom: 8px;
}
.history-row {
  border-bottom: 1px solid var(--c-border);
}
.history-row:last-child {
  border-bottom: none;
}
.history-id {
  margin: 0;
  font-family: var(--font-mono);
  font-size: 12.5px;
  font-weight: 600;
  color: var(--c-primary-strong);
  overflow-wrap: anywhere;
}
.history-sub {
  margin: 2px 0 0;
  font-size: 11px;
  color: var(--c-text-muted);
  overflow-wrap: anywhere;
}
.history-cell {
  margin: 0;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--c-text);
}
.history-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
}
.history-actions .btn-ghost,
.history-actions .btn-soft {
  padding: 6px 10px;
  font-size: var(--text-xs);
}
.align-right {
  text-align: right;
}
@media (max-width: 1360px) {
  .history-head {
    display: none;
  }
  .history-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    padding: 14px 4px;
    gap: 10px var(--space-4);
  }
  .history-actions {
    grid-column: 1 / -1;
    justify-content: flex-start;
  }
}
@media (max-width: 960px) {
  .stats-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .persona-grid {
    grid-template-columns: 1fr;
  }
  .persona-desc {
    min-height: 0;
  }
  .setup-grid {
    grid-template-columns: 1fr;
  }
  .candidate-summary {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .setup-actions {
    flex-direction: column;
    align-items: stretch;
  }
  .setup-actions .btn-primary {
    width: 100%;
  }
}
</style>
