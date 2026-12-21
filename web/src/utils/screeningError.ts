/**
 * 筛选运行错误脱敏展示：后端只返回「前缀:错误码:固定短中文提示」摘要，
 * 前端只按已知错误码映射固定中文提示；绝不渲染堆栈、原始异常正文或简历 PII。
 */
const ERROR_HINTS: Record<string, string> = {
  RESUME_EVIDENCE_SCHEMA_INVALID: '简历证据输出格式不符合模板（list[str] 需字符串数组），请重试或联系管理员。',
  RESUME_EVIDENCE_COVERAGE_INVALID: '简历证据覆盖校验未通过，请重试或联系管理员。',
  RESUME_EVIDENCE_EXTRA_SECTIONS_FORBIDDEN: '简历抽取输出包含非法自造章节，已拒绝，请重试。',
  RESUME_SECTION_SPLIT_FAILED: '简历章节切分失败，请检查简历格式后重试。',
  RESUME_EXTRACT_FAILED: '简历抽取失败，请重试或联系管理员。',
  LLM_BAD_JSON: '模型返回内容无法解析为 JSON，请重试。',
  LLM_BAD_SCHEMA: '模型返回结构不符合模板，请重试。',
  LLM_TIMEOUT: '模型调用超时，请重试。',
  LLM_HTTP_ERROR: '模型服务暂时不可用，请稍后重试。',
  LLM_CALL_FAILED: '模型调用失败，请稍后重试。',
  LLM_EMPTY_OUTPUT: '模型返回空内容，请重试。',
  LLM_BAD_RESPONSE: '模型响应异常，请稍后重试。',
  INGEST_FAILED: '简历解析失败，请检查文件格式后重试。',
  EXTRACT_FAILED: '候选人画像抽取失败，请重试。',
  MATCH_FAILED: '匹配评分失败，请重试。',
  RUN_FAILED: '运行失败，请重试或联系管理员。',
}

/** 仅在错误的开头匹配「可选 prefix: + 大写错误码 + :」，不做全文匹配，避免误取正文内容。 */
const STRUCTURED_ERROR_RE = /^(?:[a-z][a-z0-9_]*:)?([A-Z][A-Z0-9_]+):/

export function extractErrorCode(raw?: string | null): string {
  const text = String(raw ?? '').trim()
  if (!text) return ''
  const match = STRUCTURED_ERROR_RE.exec(text)
  if (!match) return ''
  const code = match[1]
  return code in ERROR_HINTS ? code : ''
}

export type ScreeningErrorPayload = string | { code?: string; message?: string } | null | undefined

function errorPayloadToText(raw: ScreeningErrorPayload): string {
  if (raw && typeof raw === 'object') {
    return [raw.code, raw.message].filter(Boolean).join(':')
  }
  return String(raw ?? '').trim()
}

/** 把后端脱敏错误摘要格式化为「错误码 CODE：短中文提示」；无法识别时只给通用提示。 */
export function formatScreeningError(raw?: ScreeningErrorPayload): string {
  const code = extractErrorCode(errorPayloadToText(raw))
  if (!code) return ERROR_HINTS.RUN_FAILED
  return `错误码 ${code}：${ERROR_HINTS[code]}`
}

export interface ScreeningErrorSource {
  status?: string
  error?: ScreeningErrorPayload
  final_payload?: { error?: ScreeningErrorPayload } | null
}

/** 仅对 status=error 的运行行返回脱敏错误文案（列表行/报告卡片共用）。 */
export function rowErrorText(row: ScreeningErrorSource): string {
  if (String(row.status || '') !== 'error') return ''
  return formatScreeningError(row.error || row.final_payload?.error || '')
}
