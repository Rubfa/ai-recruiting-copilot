/**
 * 后端 API 契约类型（与 app/api/app.py 与领域模型对齐）。
 * 只声明工作台需要的安全字段；未出现原文/密钥类字段。
 */

/** 统一响应信封（M2+）：M1 的 ok/data/trace_id 字段保持兼容。 */
export interface ApiEnvelope<T> {
  ok: boolean
  data: T | null
  error: ApiErrorBody | null
  evidence_refs: string[]
  meta: Record<string, unknown>
  trace_id: string
}

export interface ApiErrorBody {
  code: string
  message: string
  retryable?: boolean
  details?: Record<string, unknown>
}

export interface HealthData {
  status: string
  mode: string
  llm_mode: string
  object_store: {
    backend?: string
    fallback?: boolean
    fallback_reason?: string
    [key: string]: unknown
  }
}

export interface JobRecord {
  job_id: string
  title: string
  seniority?: string
  domain?: string
  job_family?: string
  must_have?: string[]
  nice_to_have?: string[]
  responsibilities?: string[]
  soft_skills?: string[]
  disqualifiers?: string[]
  years_required?: number
  min_degree?: string
  status?: string
  created_at?: string
  updated_at?: string
}

export interface JobListData {
  jobs: JobRecord[]
  total: number
}

export interface ResumeDocumentInfo {
  doc_id: string
  kind?: string
  filename?: string
  sha256?: string
  parse_status?: string
  page_count?: number
  injection_hits?: string[]
  markdown_ref?: string
  job_id?: string
  created_at?: string
  [key: string]: unknown
}

export interface ResumeContentDocument {
  doc_id: string
  kind?: string
  filename?: string
  parser?: string
  parse_status?: string
  page_count?: number
  sha256?: string
}

export interface ResumeContentData {
  document: ResumeContentDocument
  text: string
  raw_available: boolean
}

export interface ResumeUploadData {
  document?: ResumeDocumentInfo
  parse_status?: string
  page_error?: string | null
  injection_hits?: string[]
  object_store?: { backend?: string; fallback?: boolean; fallback_reason?: string; [key: string]: unknown }
  idempotent?: boolean
  doc_id?: string
  parsed?: Record<string, unknown>
  [key: string]: unknown
}

export interface ScreeningRow {
  application_id: string
  run_version: number
  job_id?: string
  resume_doc_id?: string
  status?: string
  parent_run_id?: string
  active_run_version?: number
  rerun_count?: number
  question_round?: number
  current_question_set_id?: string
  total?: number | null
  decision_suggestion?: string
  created_at?: string
  updated_at?: string
  /** M3 最小读模型补充：简历文件名与岗位名称（便于排行展示） */
  filename?: string
  job_title?: string
  /** 运行失败时的后端脱敏错误摘要（前缀:错误码:固定中文提示），前端只按错误码展示固定文案 */
  error?: string | null
  /** 已落库最终载荷（含脱敏后的 error 摘要） */
  final_payload?: { error?: string | null; [key: string]: unknown }
  /** A2 异步任务态：任务 id/阶段/进度/错误码 */
  screening_job_id?: string
  task_job_id?: string
  job_status?: string
  stage?: string
  progress?: Record<string, unknown>
  review_stage?: string
  action?: string
  error_code?: string
  error_message?: string
  cancel_requested?: boolean
  job_created_at?: string
  job_updated_at?: string
}

export interface ScreeningListQuery {
  applicationId?: string
  jobId?: string
  filename?: string
  jobTitle?: string
  limit?: number
}

export interface ScreeningListData {
  screenings: ScreeningRow[]
  total?: number
  count?: number
}

export interface EvidenceSpan {
  evidence_id?: string
  doc_id?: string
  field?: string
  quote?: string
  char_start?: number
  char_end?: number
  sha256?: string
}

export interface DimensionScore {
  id: string
  name: string
  weight: number
  score: number | null
  quote?: string
  span?: EvidenceSpan | null
  status?: string
  gap?: string
  confidence?: number | null
  core?: boolean
}

export interface HardGateResult {
  status: string
  passed: boolean | null
  required?: string
  actual?: string
  reason?: string
  span?: EvidenceSpan | null
}

export interface ReflectionResult {
  initial?: Record<string, number | null>
  review?: Record<string, number | null>
  triggered?: boolean
  resolved?: boolean
  note?: string
  mean_gap?: number | null
  max_dim_gap?: number | null
  re_evaluated?: boolean
}

export interface MatchReport {
  application_id: string
  job_id: string
  resume_doc_id: string
  hard_gate: HardGateResult
  dimensions: DimensionScore[]
  base_100?: number | null
  education_bonus?: { level?: string; points?: number; evidence?: string }
  total?: number | null
  score_status?: string
  decision_suggestion?: string
  reflection?: ReflectionResult
  flags?: string[]
  injection_hits?: string[]
  prompt_version?: string
  prompt_hash?: string
  model?: string
  mode?: string
  config_snapshot?: Record<string, unknown>
  evidence_refs?: string[]
  created_at?: string
}

export interface ScreeningView {
  application_id: string
  run_version: number
  thread_id: string
  status: string
  interrupted: boolean
  interrupt: Record<string, unknown> | null
  phase: string | null
  next_action: string | null
  match_report: MatchReport | null
  question_set: QuestionSetSummary | null
  error: string | { code?: string; message?: string } | null
  validation_errors: string[]
  /** A2 异步任务投影 */
  job_id?: string
  screening_job_id?: string
  job_status?: string
  action?: string
  stage?: string
  stage_state?: string
  stage_updated_at?: string
  progress?: Record<string, unknown>
  review_stage?: string
  cancel_requested?: boolean
  cancel_requested_at?: string | null
  error_code?: string
  error_message?: string
  run?: Record<string, unknown> | null
}

/** A2 任务接口（POST /api/screenings、POST /api/decisions、/cancel）返回体 */
export interface ScreeningJobData {
  job_id: string
  application_id?: string
  run_version?: number
  action?: string
  status: string
  job_status?: string
  stage?: string
  review_stage?: string
  progress?: Record<string, unknown>
  cancel_requested_at?: string | null
  attempt?: number
  recovery_count?: number
  error_code?: string
  error_message?: string
  error?: string | { code?: string; message?: string } | null
  idempotent?: boolean
  decision?: string
  created_at?: string
  started_at?: string
  finished_at?: string
  updated_at?: string
  [key: string]: unknown
}

export interface QuestionAnchors {
  '5'?: string
  '3'?: string
  '1'?: string
  excellent?: string
  qualified?: string
  unqualified?: string
}

export interface QuestionItem {
  id: string
  question: string
  category?: string
  why_this_candidate?: string
  assess_points?: string[]
  difficulty?: string
  anchors?: QuestionAnchors
  follow_ups?: string[]
  reference_answer_outline?: string
  must_have_refs?: string[]
  target_gaps?: string[]
  resume_refs?: string[]
  evidence_refs?: string[]
  dimension_id?: string
  target_dimension?: string
  dimension?: string
  source_question_id?: string | null
  source_question_url?: string | null
  [key: string]: unknown
}

export interface QuestionSetSummary {
  id: string | null
  status: string | null
  version: number | null
  hash: string | null
  count: number
  prompt_version?: string
  prompt_hash?: string
  model?: string
  mode?: string
}

export interface QuestionSet {
  id: string
  job_id?: string
  version: number
  status: string
  questions: QuestionItem[]
  coverage_json?: Record<string, unknown>
  config_snapshot?: Record<string, unknown>
  hash?: string
  prompt_version?: string
  prompt_hash?: string
  model?: string
  mode?: string
  created_at?: string
  [key: string]: unknown
}

export interface QuestionSetRow {
  id: string
  application_id?: string
  run_version?: number
  version: number
  status: string
  hash: string
  created_at?: string
  locked_at?: string
  question_set: QuestionSet | null
  [key: string]: unknown
}

export interface QuestionSetData {
  application_id?: string
  run_version?: number
  status?: string
  question_set?: QuestionSet | null
  question_sets?: QuestionSetRow[]
  [key: string]: unknown
}

export interface QuestionSetExportData {
  application_id: string
  run_version: number
  question_set_id: string
  format: string
  filename: string
  content_type: string
  content: string
}

export interface DecisionRecord {
  decision_id?: string
  application_id?: string
  run_version?: number
  rerun_count?: number
  parent_run_id?: string
  decision?: string
  reason?: string
  rerun_from?: string | null
  operator?: string
  created_at?: string
}

export interface DecisionListData {
  application_id?: string
  decisions: DecisionRecord[]
  total?: number
}

export interface PersonaInfo {
  persona_id: string
  label: string
  version: string
  description?: string
  available?: boolean
  status?: string
  prompt_hash?: string
  core_version?: string
}

export interface PersonaListData {
  personas: PersonaInfo[]
  count?: number
}

export interface InterviewQuestionRef {
  id: string
  question: string
  category?: string
  dimension_id?: string
  turn_no?: number
  error?: string | null
}

export interface InterviewInterruptPayload extends InterviewQuestionRef {
  type?: string
  interview_id?: string
  thread_id?: string
  options?: string[]
  pending_rounds?: number
  [key: string]: unknown
}

export interface DimensionProgressItem {
  dimension_id: string
  name: string
  weight?: number | null
  core?: boolean
  score: number | null
  covered: boolean
}

export interface InterviewLiveEvaluation {
  turn_no: number
  question_id: string
  dimension_scores: Array<{
    dimension_id: string
    dimension_name: string
    score: number | null
    level?: string
  }>
  communication: { score: number | null; level?: string }
  unexamined_dimension_ids: string[]
}

export interface InterviewMemoryFact {
  turn_no: number
  question_id: string
  fact: string
}

export interface InterviewProgress {
  follow_up_count: number
  follow_up_total: number
  follow_up_per_question_max: number
  memory_scope: string
  memory_summary: string
  memory_facts: InterviewMemoryFact[]
  live_dimension_scores: Record<string, number | null>
  dimension_labels: Record<string, string>
  dimension_items: DimensionProgressItem[]
  coverage: { covered: number; total: number }
  live_evaluation: InterviewLiveEvaluation | null
}

export interface InterviewTurnResult {
  turn_no?: number
  question_id?: string
  question?: string
  action?: string
  reply?: string
  plan_valid?: boolean
  plan_source?: string
  plan_reasons?: string[]
  evaluation?: Record<string, unknown>
  [key: string]: unknown
}

export interface InterviewView {
  interview_id: string
  application_id: string
  run_version?: number
  status: string
  phase?: string
  turn_no?: number
  transfer_turn_no?: number
  next_turn_no?: number
  total_turns_max?: number
  current_question_id?: string
  current_question?: InterviewQuestionRef | null
  question_count?: number
  persona_id?: string
  persona_version?: string
  prompt_hash?: string
  persona_locked?: boolean
  question_set_id?: string
  persona_snapshot?: Record<string, unknown>
  last_reply?: string
  action_history?: string[]
  pending_actions?: string[]
  interrupted?: boolean
  interrupt?: InterviewInterruptPayload | null
  pending_rounds?: number
  report?: FinalReport | null
  report_meta?: {
    recommendation?: string | null
    average_score?: number | null
    hr_decision?: string | null
    hr_reason?: string | null
    hr_operator?: string | null
    hr_decided_at?: string | null
  } | null
  hr_decision?: {
    decision?: string
    reason?: string
    final?: boolean
    pending_rounds?: number
    operator?: string
    decided_at?: string
  } | null
  progress?: InterviewProgress | null
  config_snapshot?: Record<string, unknown>
  error?: { code?: string; message?: string; retryable?: boolean; node?: string } | string | null
  audit?: Array<Record<string, unknown>>
  already_processed?: boolean
  turn?: InterviewTurnResult | null
  provider?: { mode?: string; model?: string; [key: string]: unknown }
  [key: string]: unknown
}

export interface InterviewMessage {
  id?: string
  interview_id?: string
  turn_no: number
  role: 'interviewer' | 'candidate' | 'system' | 'hr' | string
  content: string
  analysis_json?: Record<string, unknown>
  plan_json?: Record<string, unknown>
  analysis?: Record<string, unknown>
  plan?: Record<string, unknown>
  created_at?: string
}

export interface InterviewListData {
  interviews: InterviewView[]
  count?: number
  [key: string]: unknown
}

export interface InterviewMessagesData {
  interview_id: string
  messages: InterviewMessage[]
}

export interface QuestionScoreItem {
  question_id: string
  score?: number | null
  quote?: string
  anchor?: string
  note?: string
  dimension_id?: string
  dimension_name?: string
  dimension_scores?: Array<{ dimension_id: string; score: number | null; level?: string; quote?: string; rationale?: string }>
  level?: string
  rationale?: string
  turn_no?: number
  evidence_ref?: string
  evidence_refs?: string[]
  [key: string]: unknown
}

export interface FinalReport {
  report_type?: string
  interview_id?: string
  application_id?: string
  job_id?: string
  thread_id?: string
  persona_snapshot?: {
    persona_id?: string
    label?: string
    persona_version?: string
    prompt_hash?: string
    persona_locked?: boolean
    core_version?: string
    [key: string]: unknown
  }
  question_scores?: QuestionScoreItem[]
  dimension_scores?: Record<string, number | null>
  dimension_labels?: Record<string, string>
  communication?: string
  communication_detail?: { score?: number | null; level?: string; quote?: string }
  strengths?: Array<string | Record<string, unknown>>
  risks?: Array<string | Record<string, unknown>>
  next_round_suggestions?: Array<string | Record<string, unknown>>
  recommendation?: string
  recommendation_reason?: string
  average_score?: number | null
  average_score_label?: string
  score_status?: string
  score_confidence?: string
  score_coverage?: {
    scored_dimensions?: number
    total_dimensions?: number
    coverage_ratio?: number
    min_coverage_ratio?: number
    full_coverage?: boolean
    sufficient_for_recommendation?: boolean
    status?: string
    confidence?: string
    [key: string]: unknown
  }
  turn_count?: number
  action_history?: string[]
  evidence_refs?: string[]
  unexamined_items?: string[]
  mode?: string
  prompt_meta?: Record<string, unknown>
  config_snapshot?: Record<string, unknown>
  [key: string]: unknown
}

export interface InterviewReportData {
  interview_id?: string
  status?: string
  report?: FinalReport | null
  recommendation?: string | null
  average_score?: number | null
  persona_snapshot?: Record<string, unknown>
  config_snapshot?: Record<string, unknown>
  hr_decision?: string | null
  hr_reason?: string | null
  hr_operator?: string | null
  hr_decided_at?: string | null
  [key: string]: unknown
}

export interface ScreeningReportData {
  application_id?: string
  run_version?: number
  status?: string
  report?: MatchReport | null
  [key: string]: unknown
}

export interface DecisionSubmitData {
  application_id?: string
  run_version?: number
  status?: string
  job_id?: string
  job_status?: string
  stage?: string
  interrupted?: boolean
  interrupt?: Record<string, unknown> | null
  [key: string]: unknown
}

export interface CreateJobPayload {
  job_id?: string
  title: string
  seniority?: string
  domain?: string
  job_family?: string
  must_have?: string[]
  nice_to_have?: string[]
  responsibilities?: string[]
  soft_skills?: string[]
  disqualifiers?: string[]
  years_required?: number | null
  min_degree?: string
}

export interface CreateScreeningPayload {
  application_id?: string
  job_id: string
  resume_doc_id: string
  resume_text?: string
  run_version?: number
}

export interface DecisionPayload {
  application_id: string
  run_version?: number
  decision: string
  reason: string
  rerun_from?: string
  operator?: string
  decision_id?: string
}

export interface CreateInterviewPayload {
  application_id: string
  persona_id: string
  question_set_id?: string
  run_version?: number
  interview_id?: string
  total_turns_max?: number
}

export interface SubmitAnswerPayload {
  answer: string
  turn_no?: number
  early_end?: boolean
}

export interface HrDecisionPayload {
  decision: string
  reason?: string
  operator?: string
}
