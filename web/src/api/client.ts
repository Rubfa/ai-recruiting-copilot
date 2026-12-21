/**
 * HTTP 客户端：统一处理信封（{ok,data,error,evidence_refs,meta,trace_id}）、
 * 错误脱敏与 X-Trace-ID，不向页面抛出原始响应文本。
 */
import type { ApiEnvelope, ApiErrorBody } from './types'

export class ApiClientError extends Error {
  readonly status: number
  readonly code: string
  readonly retryable: boolean
  readonly details?: Record<string, unknown>
  readonly traceId: string

  constructor(options: {
    status: number
    code: string
    message: string
    retryable?: boolean
    details?: Record<string, unknown>
    traceId?: string
  }) {
    super(options.message)
    this.name = 'ApiClientError'
    this.status = options.status
    this.code = options.code
    this.retryable = Boolean(options.retryable)
    this.details = options.details
    this.traceId = options.traceId || ''
  }
}

export interface RequestOptions {
  method?: string
  query?: Record<string, string | number | boolean | undefined | null>
  json?: unknown
  formData?: FormData
  /** 附加请求头（如 Idempotency-Key） */
  headers?: Record<string, string>
  signal?: AbortSignal
  /** 预期非 JSON 的响应（例如导出文件）时绕开信封解析 */
  raw?: boolean
}

function buildUrl(path: string, query?: RequestOptions['query']): string {
  if (!query) return path
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === '') continue
    params.set(key, String(value))
  }
  const qs = params.toString()
  return qs ? `${path}?${qs}` : path
}

function envelopeError(body: Partial<ApiEnvelope<unknown>> | null, status: number, traceHeader: string): ApiClientError {
  const err: ApiErrorBody | null = (body && typeof body === 'object' && body.error) || null
  const code = err?.code || `HTTP_${status}`
  const message =
    err?.message ||
    (status === 404
      ? '请求的资源不存在'
      : status === 409
        ? '当前状态不允许该操作'
        : status >= 500
          ? '服务暂时不可用，请稍后重试'
          : `请求失败（HTTP ${status}）`)
  return new ApiClientError({
    status,
    code,
    message,
    retryable: err?.retryable ?? status >= 500,
    details: err?.details,
    traceId: (body && typeof body === 'object' && body.trace_id) || traceHeader,
  })
}

/** 发起请求并解包统一响应信封；失败抛出 ApiClientError。 */
export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json', ...(options.headers || {}) }
  let body: BodyInit | undefined
  if (options.formData) {
    body = options.formData
  } else if (options.json !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(options.json)
  }

  let response: Response
  try {
    response = await fetch(buildUrl(path, options.query), {
      method: options.method || (body ? 'POST' : 'GET'),
      headers,
      body,
      signal: options.signal,
      credentials: 'same-origin',
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw error
    }
    throw new ApiClientError({
      status: 0,
      code: 'NETWORK_ERROR',
      message: '无法连接后端服务，请确认服务已启动并稍后重试。',
      retryable: true,
    })
  }

  const traceHeader = response.headers.get('X-Trace-ID') || ''

  if (options.raw) {
    if (!response.ok) {
      let parsed: Partial<ApiEnvelope<unknown>> | null = null
      try {
        parsed = (await response.json()) as Partial<ApiEnvelope<unknown>>
      } catch {
        parsed = null
      }
      throw envelopeError(parsed, response.status, traceHeader)
    }
    return response as unknown as T
  }

  let parsed: Partial<ApiEnvelope<T>> | null = null
  try {
    parsed = (await response.json()) as Partial<ApiEnvelope<T>>
  } catch {
    throw new ApiClientError({
      status: response.status,
      code: 'INVALID_RESPONSE',
      message: `服务返回了非 JSON 响应（HTTP ${response.status}），请检查后端服务状态。`,
      retryable: response.status >= 500,
      traceId: traceHeader,
    })
  }

  if (!response.ok || !parsed || parsed.ok !== true) {
    throw envelopeError(parsed, response.status, traceHeader)
  }

  if (parsed.data === null || parsed.data === undefined) {
    throw new ApiClientError({
      status: response.status,
      code: 'EMPTY_RESPONSE',
      message: '服务返回了空数据。',
      retryable: false,
      traceId: parsed.trace_id || traceHeader,
    })
  }
  return parsed.data as T
}

/** 把任意异常转成适合展示的中文消息（不泄露堆栈与内部路径）。 */
export function errorMessage(error: unknown, fallback = '操作失败，请稍后重试。'): string {
  if (error instanceof ApiClientError) return error.message
  if (error instanceof Error && error.message) return error.message
  return fallback
}

export function errorCode(error: unknown): string {
  if (error instanceof ApiClientError) return error.code
  return 'UNKNOWN_ERROR'
}

export function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}

/** 从 Content-Disposition 中提取下载文件名（UTF-8 / ASCII 两种形式）。 */
export function filenameFromDisposition(header: string | null, fallback: string): string {
  if (!header) return fallback
  const star = /filename\*=UTF-8''([^;]+)/i.exec(header)
  if (star && star[1]) {
    try {
      return decodeURIComponent(star[1])
    } catch {
      return fallback
    }
  }
  const plain = /filename="?([^";]+)"?/i.exec(header)
  if (plain && plain[1]) return plain[1]
  return fallback
}

/** 触发浏览器下载 Blob（用于题单导出 JSON/MD）。 */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.rel = 'noopener'
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
