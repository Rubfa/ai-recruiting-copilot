<script setup lang="ts">
/**
 * 工作台 / 岗位管理：岗位列表、新建岗位（粘贴 JD / 上传 JD 文件）与招聘流程概览。
 * 评分与筛选规则由后端负责，本页不生成任何结论。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  ArrowRight,
  Delete as DeleteIcon,
  DocumentAdd,
  Edit,
  Plus,
  Refresh,
  Upload,
  UploadFilled,
} from '@element-plus/icons-vue'
import PageHeader from '@/components/PageHeader.vue'
import StatePanel from '@/components/StatePanel.vue'
import StatusPill from '@/components/StatusPill.vue'
import { createJob, deleteJob, listInterviews, listJobs, listScreenings, updateJob } from '@/api'
import { errorMessage } from '@/api/client'
import type { CreateJobPayload, JobRecord, InterviewView, ScreeningRow } from '@/api/types'
import { linesFromText, parseJdText } from '@/utils/jd'

const router = useRouter()

const loading = ref(true)
const error = ref('')
const jobs = ref<JobRecord[]>([])
const screenings = ref<ScreeningRow[]>([])
const interviews = ref<InterviewView[]>([])

const dialogVisible = ref(false)
const creating = ref(false)
const formError = ref('')
const inputMode = ref<'paste' | 'upload'>('paste')
const jdText = ref('')
const uploadFileName = ref('')
const uploadingJd = ref(false)
/** 当前编辑的岗位 ID；为空表示新建岗位。 */
const editingJobId = ref<string | null>(null)
/** 归档中的岗位 ID（防重复点击并展示按钮 loading）。 */
const archivingJobId = ref<string | null>(null)
/** 表单未展示但编辑时必须原样保留的字段，避免 PUT 全量覆盖时丢失需求。 */
const preserved = reactive({
  job_family: '',
  disqualifiers: [] as string[],
})

const form = reactive({
  job_id: '',
  title: '',
  seniority: 'mid',
  domain: '',
  years_required: null as number | null,
  min_degree: 'bachelor',
  must_have_text: '',
  nice_to_have_text: '',
  responsibilities_text: '',
  soft_skills_text: '',
})

const SENIORITY_OPTIONS = [
  { value: 'junior', label: '初级' },
  { value: 'mid', label: '中级' },
  { value: 'senior', label: '高级' },
  { value: 'lead', label: '专家 / 负责人' },
]

const DEGREE_OPTIONS = [
  { value: 'associate', label: '大专' },
  { value: 'bachelor', label: '本科' },
  { value: 'master', label: '硕士' },
  { value: 'doctorate', label: '博士' },
]

const stats = computed(() => {
  const jobIds = new Set(jobs.value.map((job) => job.job_id))
  const inPipeline = screenings.value.filter((row) => jobIds.has(String(row.job_id || '')))
  const awaitingHr = inPipeline.filter((row) => row.status === 'awaiting_hr').length
  const interviewDone = interviews.value.filter((item) => item.status === 'completed').length
  const interviewLive = interviews.value.filter((item) =>
    ['in_progress', 'awaiting_hr'].includes(String(item.status)),
  ).length
  return {
    jobs: jobs.value.length,
    screenings: inPipeline.length,
    awaitingHr,
    interviews: interviewLive,
    interviewDone,
  }
})

const recentScreenings = computed(() => screenings.value.slice(0, 6))

function formatDate(value?: string): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return `${date.getMonth() + 1} 月 ${date.getDate()} 日`
}

function jobPipelineCount(jobId: string): number {
  return screenings.value.filter((row) => row.job_id === jobId).length
}

async function refresh(): Promise<void> {
  loading.value = true
  error.value = ''
  const [jobsRes, screeningsRes, interviewsRes] = await Promise.allSettled([
    listJobs(false),
    listScreenings(),
    listInterviews(),
  ])
  if (jobsRes.status === 'fulfilled') {
    jobs.value = jobsRes.value.jobs || []
  } else {
    error.value = errorMessage(jobsRes.reason, '岗位列表加载失败')
    jobs.value = []
  }
  screenings.value = screeningsRes.status === 'fulfilled' ? screeningsRes.value.screenings || [] : []
  interviews.value = interviewsRes.status === 'fulfilled' ? interviewsRes.value.interviews || [] : []
  loading.value = false
}

function resetForm(): void {
  editingJobId.value = null
  form.job_id = ''
  form.title = ''
  form.seniority = 'mid'
  form.domain = ''
  form.years_required = null
  form.min_degree = 'bachelor'
  form.must_have_text = ''
  form.nice_to_have_text = ''
  form.responsibilities_text = ''
  form.soft_skills_text = ''
  preserved.job_family = ''
  preserved.disqualifiers = []
  jdText.value = ''
  uploadFileName.value = ''
  formError.value = ''
  inputMode.value = 'paste'
}

function openCreate(): void {
  resetForm()
  dialogVisible.value = true
}

/** 打开编辑弹窗：回填后端已存字段，并保留界面未展示的 job_family/disqualifiers。 */
function openEdit(job: JobRecord): void {
  resetForm()
  editingJobId.value = job.job_id
  form.job_id = job.job_id
  form.title = job.title || ''
  form.seniority = job.seniority || 'mid'
  form.domain = job.domain || ''
  form.years_required = job.years_required ?? null
  form.min_degree = job.min_degree || 'bachelor'
  form.must_have_text = (job.must_have || []).join('\n')
  form.nice_to_have_text = (job.nice_to_have || []).join('\n')
  form.responsibilities_text = (job.responsibilities || []).join('\n')
  form.soft_skills_text = (job.soft_skills || []).join('\n')
  preserved.job_family = job.job_family || ''
  preserved.disqualifiers = [...(job.disqualifiers || [])]
  dialogVisible.value = true
}

function handleDialogClosed(): void {
  resetForm()
}

function applyParsedTextField(raw: string): void {
  const parsed = parseJdText(raw)
  if (!raw.trim()) {
    formError.value = '请先粘贴 JD 文本或上传 JD 文件。'
    return
  }
  formError.value = ''
  if (parsed.title) form.title = parsed.title
  form.seniority = parsed.seniority || form.seniority
  form.domain = parsed.domain
  form.years_required = parsed.years_required
  form.min_degree = parsed.min_degree
  form.must_have_text = parsed.must_have.join('\n')
  form.nice_to_have_text = parsed.nice_to_have.join('\n')
  form.responsibilities_text = parsed.responsibilities.join('\n')
  form.soft_skills_text = parsed.soft_skills.join('\n')
  if (!form.title) formError.value = '未能从 JD 中识别岗位名称，请手动填写。'
}

function parsePastedJd(): void {
  applyParsedTextField(jdText.value)
  if (!formError.value) ElMessage.success('已从 JD 提取字段，请核对后保存。')
}

async function handleJdFile(uploadFile: { raw?: File; name?: string }): Promise<void> {
  const file = uploadFile.raw
  if (!file) return
  if (file.size > 256 * 1024) {
    formError.value = 'JD 文件不能超过 256KB，请精简后重试。'
    return
  }
  uploadingJd.value = true
  try {
    const text = await file.text()
    uploadFileName.value = file.name || 'JD 文件'
    jdText.value = text
    applyParsedTextField(text)
    if (!formError.value) ElMessage.success(`已读取 ${uploadFileName.value} 并预填字段。`)
  } catch {
    formError.value = '读取文件失败，请确认文件为 UTF-8 文本（.txt / .md）。'
  } finally {
    uploadingJd.value = false
  }
}

async function handleSubmit(): Promise<void> {
  if (!form.title.trim()) {
    formError.value = '岗位名称必填。'
    return
  }
  creating.value = true
  formError.value = ''
  const editing = editingJobId.value
  const payload: CreateJobPayload = {
    job_id: editing || form.job_id.trim() || undefined,
    title: form.title.trim(),
    seniority: form.seniority,
    domain: form.domain.trim(),
    job_family: preserved.job_family || undefined,
    years_required: form.years_required ?? null,
    min_degree: form.min_degree,
    must_have: linesFromText(form.must_have_text),
    nice_to_have: linesFromText(form.nice_to_have_text),
    responsibilities: linesFromText(form.responsibilities_text),
    soft_skills: linesFromText(form.soft_skills_text),
    disqualifiers: [...preserved.disqualifiers],
  }
  try {
    if (editing) {
      await updateJob(editing, payload)
      ElMessage.success('岗位已更新，后续筛选与报告将使用最新岗位要求。')
    } else {
      await createJob(payload)
      ElMessage.success('岗位已创建，可继续上传简历发起筛选。')
    }
    dialogVisible.value = false
    await refresh()
  } catch (err) {
    formError.value = errorMessage(err, editing ? '更新岗位失败' : '创建岗位失败')
  } finally {
    creating.value = false
  }
}

/** 归档/删除岗位：无关联运行由后端物理删除，有关联运行则归档并保留历史审计链。 */
async function handleArchive(job: JobRecord): Promise<void> {
  if (archivingJobId.value) return
  try {
    await ElMessageBox.confirm(
      `确认归档岗位「${job.title}」？若岗位已被锁版题单引用，后端会归档保留；否则将直接删除。已产生的筛选与报告记录仍保留（岗位被删除后标题可能仅按岗位 ID 回显）。`,
      '归档岗位',
      {
        confirmButtonText: '归档岗位',
        cancelButtonText: '取消',
        type: 'warning',
      },
    )
  } catch {
    return
  }
  archivingJobId.value = job.job_id
  try {
    const res = await deleteJob(job.job_id)
    if (res.archived) {
      ElMessage.success('岗位已归档（被锁版题单引用），历史筛选与报告记录保留。')
    } else {
      ElMessage.success('岗位已删除；已有筛选与报告记录仍保留。')
    }
    await refresh()
  } catch (err) {
    ElMessage.error(errorMessage(err, '归档岗位失败'))
  } finally {
    archivingJobId.value = null
  }
}

function goUpload(jobId: string): void {
  void router.push({ path: '/candidates', query: { job_id: jobId } })
}

function goReports(): void {
  void router.push('/reports')
}

onMounted(() => {
  void refresh()
})
</script>

<template>
  <div class="page jobs-page">
    <PageHeader
      eyebrow="工作台 · 岗位管理"
      title="从一份 JD 开始，跑完筛选与面试"
      description="维护岗位、上传简历并跟踪每位候选人的流程状态。所有评分与门槛判断由后端规则计算，前端只负责呈现证据与操作。"
    >
      <template #actions>
        <el-button :icon="Refresh" :loading="loading" @click="refresh">刷新</el-button>
        <el-button type="primary" :icon="Plus" data-testid="new-job-btn" @click="openCreate">
          新建岗位
        </el-button>
      </template>
    </PageHeader>

    <section class="stats-grid" aria-label="流程概览">
      <div class="stat-card">
        <span class="stat-label">在招岗位</span>
        <span class="stat-value" data-testid="stat-jobs">{{ stats.jobs }}</span>
        <span class="stat-note">可用于上传简历与创建筛选</span>
      </div>
      <div class="stat-card">
        <span class="stat-label">筛选运行</span>
        <span class="stat-value" data-testid="stat-screenings">{{ stats.screenings }}</span>
        <span class="stat-note">{{ stats.awaitingHr }} 条等待 HR 决策</span>
      </div>
      <div class="stat-card">
        <span class="stat-label">面试进行 / 待决策</span>
        <span class="stat-value" data-testid="stat-interviews">{{ stats.interviews }}</span>
        <span class="stat-note">{{ stats.interviewDone }} 场已终评</span>
      </div>
      <button type="button" class="stat-card stat-action" @click="goReports">
        <span class="stat-label">下一步</span>
        <span class="stat-link">查看匹配报告 <el-icon><ArrowRight /></el-icon></span>
        <span class="stat-note">核对 11 维评分、证据与红线</span>
      </button>
    </section>

    <section class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">岗位列表</h2>
          <p class="card-subtitle">维护岗位要求后，上传简历即可进入场景一筛选；进入 HR 决策与题单环节。</p>
        </div>
        <span class="muted count-text">共 {{ jobs.length }} 个岗位</span>
      </div>

      <StatePanel
        v-if="loading"
        variant="loading"
        title="正在加载岗位列表"
        :loading-rows="4"
      />
      <StatePanel
        v-else-if="error"
        variant="error"
        title="岗位列表加载失败"
        :description="error"
      >
        <el-button :icon="Refresh" @click="refresh">重新加载</el-button>
      </StatePanel>
      <StatePanel
        v-else-if="!jobs.length"
        variant="empty"
        title="还没有岗位"
        description="新建岗位可粘贴 JD 或上传文本文件，系统会预填字段；也可以运行演示脚本一键生成完整演示数据：python scripts/seed_demo.py"
      >
        <el-button type="primary" :icon="Plus" @click="openCreate">新建第一个岗位</el-button>
      </StatePanel>

      <ul v-else class="job-list" data-testid="job-list">
        <li
          v-for="job in jobs"
          :key="job.job_id"
          class="job-card"
          :data-job-id="job.job_id"
          :data-testid="`job-card-${job.job_id}`"
        >
          <div class="job-main">
            <div class="job-head">
              <h3 class="job-title">{{ job.title }}</h3>
              <StatusPill :status="job.status || 'active'" size="sm" />
              <span v-if="job.seniority" class="meta-chip">
                {{ SENIORITY_OPTIONS.find((item) => item.value === job.seniority)?.label || job.seniority }}
              </span>
              <span v-if="job.domain" class="meta-chip">{{ job.domain }}</span>
            </div>
            <p class="job-meta">
              岗位 ID <span class="mono">{{ job.job_id }}</span>
              <template v-if="job.years_required !== null && job.years_required !== undefined">
                · 经验要求 {{ job.years_required }} 年
              </template>
              <template v-if="job.min_degree">
                · 学历门槛
                {{ DEGREE_OPTIONS.find((item) => item.value === job.min_degree)?.label || job.min_degree }}
              </template>
              · 创建于 {{ formatDate(job.created_at) }}
            </p>
            <div v-if="job.must_have?.length" class="job-tags">
              <span v-for="item in job.must_have.slice(0, 5)" :key="item" class="must-chip">
                {{ item }}
              </span>
              <span v-if="job.must_have.length > 5" class="more-chip">
                +{{ job.must_have.length - 5 }}
              </span>
            </div>
          </div>
          <div class="job-side">
            <span class="pipeline-note">{{ jobPipelineCount(job.job_id) }} 条筛选运行</span>
            <div class="job-actions">
              <el-button :icon="UploadFilled" size="small" @click="goUpload(job.job_id)">
                上传简历
              </el-button>
              <el-button
                :icon="Edit"
                size="small"
                :data-testid="`edit-job-${job.job_id}`"
                @click="openEdit(job)"
              >
                编辑
              </el-button>
              <el-button
                :icon="DeleteIcon"
                size="small"
                text
                type="danger"
                :loading="archivingJobId === job.job_id"
                :disabled="Boolean(archivingJobId) && archivingJobId !== job.job_id"
                :data-testid="`archive-job-${job.job_id}`"
                @click="handleArchive(job)"
              >
                归档
              </el-button>
            </div>
          </div>
        </li>
      </ul>
    </section>

    <section class="card">
      <div class="section-head">
        <div>
          <h2 class="card-title">最近筛选运行</h2>
          <p class="card-subtitle">每条运行对应一位候选人在当前岗位版本上的完整决策链。</p>
        </div>
        <el-button text type="primary" @click="goReports">全部匹配报告</el-button>
      </div>
      <StatePanel
        v-if="!loading && !recentScreenings.length"
        variant="info"
        compact
        title="暂无筛选运行"
        description="上传简历并创建筛选后，运行状态会出现在这里。"
      >
        <el-button type="primary" :icon="Upload" @click="goUpload('')">去上传简历</el-button>
      </StatePanel>
      <div v-else class="table-scroll">
        <table class="recent-table">
          <thead>
            <tr>
              <th scope="col">申请编号</th>
              <th scope="col">岗位</th>
              <th scope="col">版本</th>
              <th scope="col">状态</th>
              <th scope="col">更新时间</th>
              <th scope="col"><span class="sr-only">操作</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in recentScreenings" :key="`${row.application_id}-${row.run_version}`">
              <td class="mono">{{ row.application_id }}</td>
              <td>{{ row.job_title || row.job_id || '—' }}</td>
              <td>v{{ row.run_version }}</td>
              <td><StatusPill :status="row.status" size="sm" /></td>
              <td class="muted">{{ formatDate(row.updated_at) }}</td>
              <td class="cell-right">
                <el-button
                  text
                  type="primary"
                  :icon="DocumentAdd"
                  @click="router.push(`/reports/${row.application_id}`)"
                >
                  报告
                </el-button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <el-dialog
      v-model="dialogVisible"
      :title="editingJobId ? '编辑岗位' : '新建岗位'"
      width="min(720px, 92vw)"
      :close-on-click-modal="false"
      destroy-on-close
      @closed="handleDialogClosed"
    >
      <div class="dialog-body">
        <div class="mode-switch" role="tablist" aria-label="JD 录入方式">
          <button
            type="button"
            role="tab"
            class="mode-tab"
            :class="{ 'is-active': inputMode === 'paste' }"
            :aria-selected="inputMode === 'paste'"
            @click="inputMode = 'paste'"
          >
            粘贴 JD 文本
          </button>
          <button
            type="button"
            role="tab"
            class="mode-tab"
            :class="{ 'is-active': inputMode === 'upload' }"
            :aria-selected="inputMode === 'upload'"
            @click="inputMode = 'upload'"
          >
            上传 JD 文件
          </button>
        </div>

        <div v-if="inputMode === 'paste'" class="jd-box">
          <label for="jd-text-input" class="field-label">JD 原文</label>
          <el-input
            id="jd-text-input"
            v-model="jdText"
            type="textarea"
            :rows="6"
            placeholder="粘贴岗位 JD，例如：&#10;高级后端工程师&#10;岗位职责：负责核心服务设计与性能优化…&#10;任职要求：5 年以上经验，熟悉 Python…"
          />
          <div class="row-between">
            <span class="field-hint">仅在本机浏览器内做字段预填，保存前可修改。</span>
            <el-button :icon="DocumentAdd" @click="parsePastedJd">解析并预填</el-button>
          </div>
        </div>

        <div v-else class="jd-box">
          <span class="field-label">上传 JD 文件（.txt / .md / .json，≤256KB）</span>
          <el-upload
            drag
            :auto-upload="false"
            :show-file-list="false"
            accept=".txt,.md,.json,text/plain,text/markdown,application/json"
            :on-change="handleJdFile"
          >
            <div class="upload-inner">
              <el-icon :size="28" class="upload-icon"><UploadFilled /></el-icon>
              <p class="upload-text">
                {{ uploadingJd ? '正在读取文件…' : uploadFileName || '将文件拖到此处，或点击选择' }}
              </p>
              <p class="upload-hint">文件只在本机读取用于预填表单，不直接上传到服务器。</p>
            </div>
          </el-upload>
        </div>

        <div class="form-grid">
          <div class="field">
            <label for="job-title" class="field-label">岗位名称 <span class="required">*</span></label>
            <el-input id="job-title" v-model="form.title" maxlength="60" placeholder="例如：高级后端工程师" />
          </div>
          <div class="field">
            <label for="job-seniority" class="field-label">职级</label>
            <el-select id="job-seniority" v-model="form.seniority" style="width: 100%">
              <el-option v-for="opt in SENIORITY_OPTIONS" :key="opt.value" :label="opt.label" :value="opt.value" />
            </el-select>
          </div>
          <div class="field">
            <label for="job-domain" class="field-label">领域</label>
            <el-input id="job-domain" v-model="form.domain" placeholder="例如：后端工程 / 大模型应用" />
          </div>
          <div class="field">
            <label for="job-years" class="field-label">经验年限要求</label>
            <el-input-number id="job-years" v-model="form.years_required" :min="0" :max="30" :step="1" style="width: 100%" />
          </div>
          <div class="field">
            <label for="job-degree" class="field-label">最低学历</label>
            <el-select id="job-degree" v-model="form.min_degree" style="width: 100%">
              <el-option v-for="opt in DEGREE_OPTIONS" :key="opt.value" :label="opt.label" :value="opt.value" />
            </el-select>
          </div>
          <div class="field">
            <label for="job-id" class="field-label">
              {{ editingJobId ? '岗位 ID（不可修改）' : '岗位 ID（可选）' }}
            </label>
            <el-input
              id="job-id"
              v-model="form.job_id"
              :disabled="Boolean(editingJobId)"
              :placeholder="editingJobId ? '岗位 ID 创建后不可修改' : '缺省自动生成 job-xxxxxxxx'"
            />
          </div>
        </div>

        <div class="field">
          <label for="job-must" class="field-label">必须满足项（每行一条）</label>
          <el-input id="job-must" v-model="form.must_have_text" type="textarea" :rows="3" placeholder="熟悉 Python 与异步编程" />
        </div>
        <div class="field">
          <label for="job-nice" class="field-label">加分项（每行一条）</label>
          <el-input id="job-nice" v-model="form.nice_to_have_text" type="textarea" :rows="2" />
        </div>
        <div class="field">
          <label for="job-resp" class="field-label">岗位职责（每行一条）</label>
          <el-input id="job-resp" v-model="form.responsibilities_text" type="textarea" :rows="2" />
        </div>
        <div class="field">
          <label for="job-soft" class="field-label">软技能要求（每行一条）</label>
          <el-input
            id="job-soft"
            v-model="form.soft_skills_text"
            type="textarea"
            :rows="2"
            placeholder="例如：跨团队沟通与推动能力"
          />
        </div>

        <p v-if="formError" class="form-error" role="alert">{{ formError }}</p>
      </div>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" data-testid="submit-job-btn" @click="handleSubmit">
          {{ editingJobId ? '保存修改' : '保存岗位' }}
        </el-button>
      </template>
    </el-dialog>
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
  text-align: left;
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

.stat-action {
  background: var(--grad-card-accent);
  border-color: var(--c-primary-border);
  cursor: pointer;
  transition: box-shadow var(--transition-fast), transform var(--transition-fast);
}

.stat-action:hover {
  box-shadow: var(--shadow-card-hover);
  transform: translateY(-1px);
}

.stat-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-lg);
  font-weight: 800;
  color: var(--c-primary-strong);
}

.count-text {
  font-size: var(--text-sm);
}

.job-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.job-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  padding: var(--space-4) var(--space-5);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface-soft);
  transition: border-color var(--transition-fast), background var(--transition-fast);
}

.job-card:hover {
  border-color: var(--c-primary-border);
  background: var(--c-surface-hover);
}

.job-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.job-head {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.job-title {
  font-size: var(--text-md);
  font-weight: 800;
  color: var(--c-text);
}

.meta-chip {
  padding: 1px 8px;
  border-radius: var(--radius-pill);
  background: var(--c-surface);
  border: 1px solid var(--c-border);
  font-size: 11px;
  color: var(--c-text-secondary);
}

.job-meta {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.job-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.must-chip {
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 2px 8px;
  border-radius: var(--radius-xs);
  background: var(--c-primary-soft);
  border: 1px solid var(--c-primary-border);
  color: var(--c-primary-strong);
  font-size: 11px;
}

.more-chip {
  font-size: 11px;
  color: var(--c-text-muted);
  padding: 2px 4px;
}

.job-side {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  flex: none;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.pipeline-note {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.job-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.recent-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--text-sm);
}

.recent-table th,
.recent-table td {
  padding: 10px 12px;
  border-bottom: 1px solid var(--c-border);
  text-align: left;
  vertical-align: middle;
  white-space: nowrap;
}

.recent-table th {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--c-text-muted);
  background: var(--c-surface-soft);
}

.recent-table tr:last-child td {
  border-bottom: 0;
}

.cell-right {
  text-align: right;
}

.dialog-body {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  max-height: 68vh;
  overflow-y: auto;
  padding-right: 4px;
}

.mode-switch {
  display: inline-flex;
  align-self: flex-start;
  padding: 3px;
  border-radius: var(--radius-md);
  background: var(--c-surface-soft);
  border: 1px solid var(--c-border);
  gap: 2px;
}

.mode-tab {
  border: 0;
  background: transparent;
  padding: 6px 14px;
  border-radius: var(--radius-sm);
  font-weight: 700;
  font-size: var(--text-sm);
  color: var(--c-text-secondary);
}

.mode-tab.is-active {
  background: var(--c-surface);
  color: var(--c-primary-strong);
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.08);
}

.jd-box {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: var(--space-4);
  border: 1px solid var(--c-border);
  border-radius: var(--radius-md);
  background: var(--c-surface-soft);
}

.field-label {
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--c-text);
}

.field-hint {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.field-grid,
.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-4);
}

.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.required {
  color: var(--c-danger);
}

.upload-inner {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: var(--space-2) 0;
}

.upload-icon {
  color: var(--c-primary);
}

.upload-text {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--c-text);
}

.upload-hint {
  font-size: var(--text-xs);
  color: var(--c-text-muted);
}

.form-error {
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--c-danger-border);
  background: var(--c-danger-soft);
  color: var(--c-danger);
  font-size: var(--text-sm);
}

@media (max-width: 1180px) {
  .stats-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 720px) {
  .job-card {
    flex-direction: column;
    align-items: flex-start;
  }

  .job-side {
    width: 100%;
    justify-content: flex-start;
  }

  .form-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
