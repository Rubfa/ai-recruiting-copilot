/**
 * 业务 API 封装：所有后端交互集中在这里，页面不直接拼 fetch。
 * 路由与契约见 README「M3 前端」章节与 app/api/app.py。
 */
import { request, saveBlob } from './client'
import type {
  CreateInterviewPayload,
  CreateJobPayload,
  CreateScreeningPayload,
  DecisionListData,
  DecisionPayload,
  DecisionSubmitData,
  HealthData,
  HrDecisionPayload,
  InterviewListData,
  InterviewMessagesData,
  InterviewReportData,
  InterviewView,
  JobListData,
  JobRecord,
  PersonaListData,
  QuestionSetData,
  QuestionSetExportData,
  ResumeContentData,
  ResumeUploadData,
  ScreeningJobData,
  ScreeningListData,
  ScreeningListQuery,
  ScreeningReportData,
  ScreeningView,
  SubmitAnswerPayload,
} from './types'

export const API_BASE = '/api'

export function getHealth(): Promise<HealthData> {
  return request<HealthData>(`${API_BASE}/health`)
}

export function listPersonas(): Promise<PersonaListData> {
  return request<PersonaListData>(`${API_BASE}/personas`)
}

export function listJobs(includeArchived = false): Promise<JobListData> {
  return request<JobListData>(`${API_BASE}/jobs`, { query: { include_archived: includeArchived } })
}

export function createJob(payload: CreateJobPayload): Promise<{ job: JobRecord }> {
  return request<{ job: JobRecord }>(`${API_BASE}/jobs`, { json: payload })
}

export function updateJob(jobId: string, payload: CreateJobPayload): Promise<{ job: JobRecord }> {
  return request<{ job: JobRecord }>(`${API_BASE}/jobs/${encodeURIComponent(jobId)}`, {
    method: 'PUT',
    json: payload,
  })
}

export function deleteJob(jobId: string): Promise<{ job_id: string; deleted: boolean; archived: boolean }> {
  return request(`${API_BASE}/jobs/${encodeURIComponent(jobId)}`, { method: 'DELETE' })
}

export function uploadResume(file: File, jobId?: string): Promise<ResumeUploadData> {
  const form = new FormData()
  form.append('file', file)
  if (jobId) form.append('job_id', jobId)
  return request<ResumeUploadData>(`${API_BASE}/resumes`, { formData: form })
}

/** 读取简历解析全文与原始文件可用性；供 HR 在匹配报告中核对原简历。 */
export function getResumeContent(docId: string): Promise<ResumeContentData> {
  return request<ResumeContentData>(
    `${API_BASE}/resumes/${encodeURIComponent(docId)}/content`,
  )
}

/** 原简历文件地址（同源 /api；PDF 内联预览，其余按附件下载）。 */
export function resumeFileUrl(docId: string): string {
  return `${API_BASE}/resumes/${encodeURIComponent(docId)}/file`
}

export function listScreenings(
  query: ScreeningListQuery | string = {},
): Promise<ScreeningListData> {
  const q: ScreeningListQuery = typeof query === 'string' ? { applicationId: query } : query
  return request<ScreeningListData>(`${API_BASE}/screenings`, {
    query: {
      application_id: q.applicationId,
      job_id: q.jobId,
      filename: q.filename,
      job_title: q.jobTitle,
      limit: q.limit,
    },
  })
}

export function createScreening(
  payload: CreateScreeningPayload,
  idempotencyKey?: string,
): Promise<ScreeningJobData> {
  return request<ScreeningJobData>(`${API_BASE}/screenings`, {
    json: payload,
    headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined,
  })
}

/** 取消进行中的筛选/决策任务（queued→cancelled；running→cancelling 协作式取消）。 */
export function cancelScreening(applicationId: string, runVersion?: number): Promise<ScreeningJobData> {
  return request<ScreeningJobData>(
    `${API_BASE}/screenings/${encodeURIComponent(applicationId)}/cancel`,
    { method: 'POST', query: { run_version: runVersion } },
  )
}

export function getScreening(applicationId: string, runVersion?: number): Promise<ScreeningView> {
  return request<ScreeningView>(`${API_BASE}/screenings/${encodeURIComponent(applicationId)}`, {
    query: { run_version: runVersion },
  })
}

export function getScreeningReport(
  applicationId: string,
  runVersion?: number,
): Promise<ScreeningReportData> {
  return request<ScreeningReportData>(
    `${API_BASE}/screenings/${encodeURIComponent(applicationId)}/report`,
    { query: { run_version: runVersion } },
  )
}

export function submitDecision(
  payload: DecisionPayload,
  idempotencyKey?: string,
): Promise<DecisionSubmitData> {
  return request<DecisionSubmitData>(`${API_BASE}/decisions`, {
    json: payload,
    headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined,
  })
}

export function listDecisions(applicationId: string, runVersion?: number): Promise<DecisionListData> {
  return request<DecisionListData>(`${API_BASE}/decisions`, {
    query: { application_id: applicationId, run_version: runVersion },
  })
}

export function getQuestionSet(applicationId: string, runVersion?: number): Promise<QuestionSetData> {
  return request<QuestionSetData>(`${API_BASE}/question-sets/${encodeURIComponent(applicationId)}`, {
    query: { run_version: runVersion },
  })
}

/**
 * 导出题单（JSON/MD）并触发下载；返回文件名以便测试断言。
 * 后端导出接口返回统一信封，data.content 为文本内容，由前端构造 Blob 下载。
 */
export async function exportQuestionSet(
  applicationId: string,
  format: 'json' | 'md',
  runVersion?: number,
): Promise<string> {
  const data = await request<QuestionSetExportData>(
    `${API_BASE}/question-sets/${encodeURIComponent(applicationId)}/export`,
    { query: { format, run_version: runVersion } },
  )
  const fallback = `question-set-${applicationId}.${format}`
  const filename = data.filename || fallback
  const blob = new Blob([data.content || ''], {
    type: data.content_type || (format === 'json' ? 'application/json' : 'text/markdown'),
  })
  saveBlob(blob, filename)
  return filename
}

export function createInterview(payload: CreateInterviewPayload): Promise<InterviewView> {
  return request<InterviewView>(`${API_BASE}/interviews`, { json: payload })
}

export function listInterviews(applicationId?: string): Promise<InterviewListData> {
  return request<InterviewListData>(`${API_BASE}/interviews`, {
    query: { application_id: applicationId },
  })
}

export function getInterview(interviewId: string): Promise<InterviewView> {
  return request<InterviewView>(`${API_BASE}/interviews/${encodeURIComponent(interviewId)}`)
}

export function listInterviewMessages(
  interviewId: string,
  afterTurnNo?: number,
): Promise<InterviewMessagesData> {
  return request<InterviewMessagesData>(
    `${API_BASE}/interviews/${encodeURIComponent(interviewId)}/messages`,
    { query: { after_turn_no: afterTurnNo } },
  )
}

export function submitInterviewAnswer(
  interviewId: string,
  payload: SubmitAnswerPayload,
): Promise<InterviewView> {
  return request<InterviewView>(
    `${API_BASE}/interviews/${encodeURIComponent(interviewId)}/answers`,
    { json: payload },
  )
}

export function endInterviewEarly(interviewId: string): Promise<InterviewView> {
  return request<InterviewView>(
    `${API_BASE}/interviews/${encodeURIComponent(interviewId)}/end`,
    { method: 'POST', json: {} },
  )
}

export function submitHrDecision(
  interviewId: string,
  payload: HrDecisionPayload,
): Promise<InterviewView> {
  return request<InterviewView>(
    `${API_BASE}/interviews/${encodeURIComponent(interviewId)}/hr-decision`,
    { json: payload },
  )
}

export function getInterviewReport(interviewId: string): Promise<InterviewReportData> {
  return request<InterviewReportData>(
    `${API_BASE}/interviews/${encodeURIComponent(interviewId)}/report`,
  )
}

export function interviewEventsUrl(interviewId: string): string {
  return `${API_BASE}/interviews/${encodeURIComponent(interviewId)}/events`
}
