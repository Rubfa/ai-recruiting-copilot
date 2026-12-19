/**
 * 面试 SSE 事件流客户端（同源 fetch 流式读取）。
 * 不使用 EventSource：后端在发送 done 后主动结束响应，自动重连会反复回放；
 * 这里自行解析 SSE 帧、记录 Last-Event-ID，并在意外断流时带上它重连，保证不丢不重。
 */
import { interviewEventsUrl } from './index'

export interface SseEventFrame {
  id: string
  event: string
  data: unknown
}

export type InterviewStreamStatus = 'connecting' | 'open' | 'reconnecting' | 'closed' | 'error'

export interface InterviewStreamOptions {
  /** 上次收到的事件 id（Last-Event-ID，优先级高于 afterTurnNo） */
  lastEventId?: string
  /** 无 Last-Event-ID 时，从该轮之后开始回放（按 turn_no 断点） */
  afterTurnNo?: number
  afterSeq?: number
  signal?: AbortSignal
  maxRetries?: number
  retryDelayMs?: number
  onEvent: (frame: SseEventFrame) => void
  onStatus?: (status: InterviewStreamStatus, detail?: string) => void
  fetchImpl?: typeof fetch
}

/** 面试事件流错误：携带后端统一错误信封中的 code / retryable。 */
export class InterviewStreamError extends Error {
  code: string
  retryable: boolean
  status: number

  constructor(message: string, code = 'STREAM_ERROR', retryable = false, status = 0) {
    super(message)
    this.name = 'InterviewStreamError'
    this.code = code
    this.retryable = retryable
    this.status = status
  }
}

/** 解析单个 SSE 事件块（以空行分隔后的文本）；无有效字段返回 null。 */
export function parseSseBlock(raw: string): SseEventFrame | null {
  let id = ''
  let event = 'message'
  const dataLines: string[] = []
  for (const line of raw.split(/\r?\n/)) {
    if (!line || line.startsWith(':')) continue
    const colon = line.indexOf(':')
    const field = colon >= 0 ? line.slice(0, colon) : line
    let value = colon >= 0 ? line.slice(colon + 1) : ''
    if (value.startsWith(' ')) value = value.slice(1)
    if (field === 'id') id = value
    else if (field === 'event') event = value || 'message'
    else if (field === 'data') dataLines.push(value)
  }
  if (!id && !dataLines.length && event === 'message') return null
  const text = dataLines.join('\n')
  let data: unknown = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = text
    }
  }
  return { id, event, data }
}

function abortableDelay(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = window.setTimeout(resolve, ms)
    if (signal) {
      signal.addEventListener(
        'abort',
        () => {
          window.clearTimeout(timer)
          resolve()
        },
        { once: true },
      )
    }
  })
}

async function readErrorEnvelope(response: Response): Promise<InterviewStreamError> {
  try {
    const body = (await response.json()) as { error?: { code?: string; message?: string; retryable?: boolean } }
    const err = body?.error || {}
    return new InterviewStreamError(
      err.message || `事件流请求失败（HTTP ${response.status}）`,
      err.code || 'STREAM_HTTP_ERROR',
      Boolean(err.retryable),
      response.status,
    )
  } catch {
    return new InterviewStreamError(`事件流请求失败（HTTP ${response.status}）`, 'STREAM_HTTP_ERROR', false, response.status)
  }
}

/**
 * 连接面试事件流，直到收到 done 或中止信号。
 * 网络中断（fetch 异常或流未以 done 结束即关闭）时自动带最后事件 id 重连，最多 maxRetries 次；
 * HTTP 4xx/5xx 属于明确错误，直接抛出由页面展示中文错误态。
 */
export async function streamInterviewEvents(
  interviewId: string,
  options: InterviewStreamOptions,
): Promise<void> {
  const {
    signal,
    onEvent,
    onStatus,
    maxRetries = 3,
    retryDelayMs = 300,
    fetchImpl = window.fetch.bind(window),
  } = options
  let lastEventId = options.lastEventId || ''
  let attempt = 0

  while (!signal?.aborted) {
    onStatus?.(attempt === 0 ? 'connecting' : 'reconnecting')
    const url = new URL(interviewEventsUrl(interviewId), window.location.origin)
    // 只有没有 Last-Event-ID 时才使用 query 断点；Last-Event-ID 的优先级更高。
    if (!lastEventId) {
      if (options.afterTurnNo && options.afterTurnNo > 0) {
        url.searchParams.set('after_turn_no', String(options.afterTurnNo))
      }
      if (options.afterSeq && options.afterSeq > 0) {
        url.searchParams.set('after_seq', String(options.afterSeq))
      }
    }
    const headers: Record<string, string> = { Accept: 'text/event-stream' }
    if (lastEventId) headers['Last-Event-ID'] = lastEventId

    let response: Response
    try {
      response = await fetchImpl(url.toString(), {
        headers,
        signal,
        cache: 'no-store',
        credentials: 'same-origin',
      })
    } catch (err) {
      if (signal?.aborted) return
      void err
      attempt += 1
      if (attempt > maxRetries) {
        onStatus?.('error', '事件流连接失败，请检查后端服务后重试。')
        throw new InterviewStreamError('事件流连接失败，请检查后端服务后重试。', 'STREAM_NETWORK_ERROR', true)
      }
      onStatus?.('reconnecting', `连接中断，正在第 ${attempt} 次重连…`)
      await abortableDelay(retryDelayMs, signal)
      continue
    }
    if (!response.ok) {
      throw await readErrorEnvelope(response)
    }
    if (!response.body) {
      throw new InterviewStreamError('当前浏览器不支持流式响应。', 'STREAM_UNSUPPORTED', false)
    }
    onStatus?.('open')
    attempt = 0
    const reader = response.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''
    let sawDone = false
    try {
      while (true) {
        const { value, done } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        let sep = buffer.indexOf('\n\n')
        while (sep >= 0) {
          const raw = buffer.slice(0, sep)
          buffer = buffer.slice(sep + 2)
          const frame = parseSseBlock(raw)
          if (frame) {
            if (frame.id) lastEventId = frame.id
            onEvent(frame)
            if (frame.event === 'done') sawDone = true
          }
          sep = buffer.indexOf('\n\n')
        }
      }
    } catch (err) {
      if (signal?.aborted) return
      void err
    } finally {
      try {
        await reader.cancel()
      } catch {
        // 流已关闭时取消可能抛错，忽略即可。
      }
    }
    if (signal?.aborted) return
    if (sawDone) {
      onStatus?.('closed')
      return
    }
    attempt += 1
    if (attempt > maxRetries) {
      onStatus?.('error', '事件流连接中断，重连次数已达上限。')
      throw new InterviewStreamError('事件流连接中断，重连次数已达上限。', 'STREAM_INTERRUPTED', true)
    }
    onStatus?.('reconnecting', `事件流中断，正在从断点重连（第 ${attempt} 次）…`)
    await abortableDelay(retryDelayMs, signal)
  }
}
