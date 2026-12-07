import type { ChatStreamRequest, ResumeStreamRequest, SseEvent } from '../types/api'
import { ApiError, apiFetch, parseApiError } from './client'

export interface SseStreamHeaders {
  threadId?: string
  runId?: string
}

export interface SseStreamHandlers {
  onEvent: (ev: SseEvent) => void
  onHeaders?: (headers: SseStreamHeaders) => void
  signal?: AbortSignal
}

const FRAME_SEPARATOR_RE = /\r?\n\r?\n/

function parseSseFrame(rawFrame: string): SseEvent | null {
  const lines = rawFrame.split(/\r?\n/)
  let eventName = ''
  const dataLines: string[] = []

  for (const line of lines) {
    if (!line || line.startsWith(':')) {
      continue
    }
    const colonIdx = line.indexOf(':')
    const field = colonIdx === -1 ? line : line.slice(0, colonIdx)
    let value = colonIdx === -1 ? '' : line.slice(colonIdx + 1)
    if (value.startsWith(' ')) {
      value = value.slice(1)
    }

    if (field === 'event') {
      eventName = value.trim()
    } else if (field === 'data') {
      dataLines.push(value)
    }
  }

  if (dataLines.length === 0) {
    return null
  }

  const rawData = dataLines.join('\n')
  let parsedValue: unknown
  try {
    parsedValue = JSON.parse(rawData)
  } catch (err) {
    throw new ApiError(
      500,
      'INVALID_SSE_FRAME',
      'Malformed SSE event payload',
      err instanceof Error ? err.message : rawData,
    )
  }
  if (!parsedValue || typeof parsedValue !== 'object' || Array.isArray(parsedValue)) {
    throw new ApiError(500, 'INVALID_SSE_FRAME', 'SSE event payload must be a JSON object', rawData)
  }
  const parsed = parsedValue as Record<string, unknown>
  if (!parsed.type && eventName) {
    parsed.type = eventName
  }
  return parsed as unknown as SseEvent
}

/**
 * 基于 fetch + ReadableStream + TextDecoder(stream: true) 解析标准 SSE 事件流。
 * 严格禁止使用原生 EventSource，支持跨 chunk 切分的多字节 UTF-8 中文文本与 \r\n\r\n 分隔符。
 */
export async function consumeSseResponse(
  response: Response,
  handlers: SseStreamHandlers,
): Promise<void> {
  if (!response.ok) {
    throw await parseApiError(response)
  }

  const threadId = response.headers.get('X-Thread-Id') ?? undefined
  const runId = response.headers.get('X-Run-Id') ?? undefined
  if (handlers.onHeaders) {
    handlers.onHeaders({ threadId, runId })
  }

  if (!response.body) {
    throw new ApiError(response.status || 500, 'EMPTY_STREAM', 'SSE response body is empty')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''

  const drainBuffer = () => {
    while (true) {
      const match = FRAME_SEPARATOR_RE.exec(buffer)
      if (!match || match.index === undefined) {
        break
      }
      const frame = buffer.slice(0, match.index)
      buffer = buffer.slice(match.index + match[0].length)
      if (frame.trim()) {
        const event = parseSseFrame(frame)
        if (event) {
          handlers.onEvent(event)
        }
      }
    }
  }

  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) {
        break
      }
      if (value) {
        buffer += decoder.decode(value, { stream: true })
        drainBuffer()
      }
    }

    buffer += decoder.decode()
    drainBuffer()
    // 依据 WHATWG SSE 规范：未以空行（\n\n / \r\n\r\n）终止的残留帧属于不完整事件，直接丢弃
  } finally {
    reader.releaseLock()
  }
}

export async function streamChat(
  req: ChatStreamRequest,
  handlers: SseStreamHandlers,
): Promise<void> {
  const response = await apiFetch('/api/v1/trips/chat/stream', {
    method: 'POST',
    headers: {
      Accept: 'text/event-stream',
    },
    body: JSON.stringify(req),
    signal: handlers.signal,
  })
  await consumeSseResponse(response, handlers)
}

export async function streamResume(
  threadId: string,
  req: ResumeStreamRequest,
  handlers: SseStreamHandlers,
): Promise<void> {
  const response = await apiFetch(`/api/v1/trips/${encodeURIComponent(threadId)}/resume/stream`, {
    method: 'POST',
    headers: {
      Accept: 'text/event-stream',
    },
    body: JSON.stringify(req),
    signal: handlers.signal,
  })
  await consumeSseResponse(response, handlers)
}

export async function streamReplayEvents(
  threadId: string,
  runId: string,
  afterSeq: number,
  handlers: SseStreamHandlers,
): Promise<void> {
  const safeAfter = Number.isFinite(afterSeq) ? Math.max(0, Math.floor(afterSeq)) : 0
  const response = await apiFetch(
    `/api/v1/trips/${encodeURIComponent(threadId)}/runs/${encodeURIComponent(runId)}/events?after=${safeAfter}&format=sse`,
    {
      method: 'GET',
      headers: {
        Accept: 'text/event-stream',
      },
      signal: handlers.signal,
    },
  )
  await consumeSseResponse(response, handlers)
}
