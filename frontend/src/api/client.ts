import type {
  CancelRunResponse,
  DeleteTripResponse,
  HealthResponse,
  QuickEditRequest,
  QuickEditResponse,
  RefreshSummaryResponse,
  RestoreItineraryResponse,
  RunEventsResponse,
  TripDetailResponse,
  TripListResponse,
  TripTracesResponse,
  UpdateOriginRequest,
  UpdateOriginResponse,
  UserPreferences,
  UserPreferencesUpdate,
} from '../types/api'
import { getOrCreateUserId } from '../utils/userId'

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '')

/**
 * 统一 API 异常类型，封装 HTTP 状态码、后端错误码与可读明细。
 */
export class ApiError extends Error {
  status: number
  code: string
  detail: string

  constructor(status: number, code: string, message: string, detail = '') {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.detail = detail
  }
}

export function buildApiUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) {
    return path
  }
  const normalizedPath = path.startsWith('/') ? path : `/${path}`
  return `${API_BASE_URL}${normalizedPath}`
}

interface FastApiValidationItem {
  loc?: Array<string | number>
  msg?: string
  type?: string
}

function formatValidationDetail(items: FastApiValidationItem[]): string {
  return items
    .map((item) => {
      const loc = Array.isArray(item.loc) ? item.loc.join('.') : 'input'
      const msg = typeof item.msg === 'string' ? item.msg : 'invalid value'
      return `${loc}: ${msg}`
    })
    .join('; ')
}

/**
 * 解析非 2xx HTTP 响应为结构化 ApiError，兼容后端 ErrorResponse 与 FastAPI 422 校验错误。
 */
export async function parseApiError(response: Response): Promise<ApiError> {
  const status = response.status
  let rawText = ''
  try {
    rawText = await response.text()
  } catch {
    rawText = ''
  }

  if (rawText) {
    try {
      const parsed: unknown = JSON.parse(rawText)
      if (parsed && typeof parsed === 'object') {
        const record = parsed as Record<string, unknown>

        if (typeof record.code === 'string' && typeof record.message === 'string') {
          const detail =
            typeof record.detail === 'string'
              ? record.detail
              : record.detail != null
                ? JSON.stringify(record.detail)
                : ''
          return new ApiError(status, record.code, record.message, detail)
        }

        if (Array.isArray(record.detail)) {
          const detail = formatValidationDetail(record.detail as FastApiValidationItem[])
          return new ApiError(
            status,
            status === 422 ? 'VALIDATION_ERROR' : `HTTP_${status}`,
            detail || '请求参数校验失败',
            detail,
          )
        }

        if (typeof record.detail === 'string') {
          return new ApiError(status, `HTTP_${status}`, record.detail, record.detail)
        }

        // 兼容云托管边缘网关（如 ModelScope Studio / 阿里云 WAF）返回的非业务 JSON 报错格式
        const gatewayCode = record.Code ?? record.code
        const gatewayMsg =
          typeof record.Message === 'string'
            ? record.Message
            : typeof record.message === 'string'
              ? record.message
              : ''
        if (gatewayCode != null || gatewayMsg) {
          const normalizedCode = String(gatewayCode ?? `HTTP_${status}`)
          if (
            normalizedCode === 'AccessDenied' ||
            /unauthorized method/i.test(gatewayMsg) ||
            status === 403
          ) {
            return new ApiError(
              status,
              'GATEWAY_ACCESS_DENIED',
              '请求被运行环境网关拦截，请刷新页面后重试或检查服务网关配置。',
              gatewayMsg || rawText,
            )
          }
          return new ApiError(
            status,
            normalizedCode,
            gatewayMsg || `请求失败（HTTP ${status}）`,
            rawText,
          )
        }
      }
    } catch {
      // 非 JSON 响应体，退回纯文本处理
    }
  }

  const fallbackMessage = rawText.trim() || response.statusText || `HTTP ${status}`
  return new ApiError(status, `HTTP_${status}`, fallbackMessage, rawText)
}

export interface ApiFetchOptions extends RequestInit {
  skipAuth?: boolean
}

/**
 * 统一带匿名身份头的 fetch 封装：除 /api/v1/health 外强制注入 X-User-Id。
 */
export async function apiFetch(path: string, options: ApiFetchOptions = {}): Promise<Response> {
  const { skipAuth = false, headers: initHeaders, ...rest } = options
  const headers = new Headers(initHeaders)

  if (!skipAuth) {
    headers.set('X-User-Id', getOrCreateUserId())
  }

  if (
    rest.body != null &&
    typeof rest.body === 'string' &&
    !headers.has('Content-Type')
  ) {
    headers.set('Content-Type', 'application/json')
  }

  const response = await fetch(buildApiUrl(path), {
    ...rest,
    headers,
  })

  if (!response.ok) {
    throw await parseApiError(response)
  }

  return response
}

async function apiJson<T>(path: string, options: ApiFetchOptions = {}): Promise<T> {
  const response = await apiFetch(path, options)
  return (await response.json()) as T
}

export async function fetchHealth(): Promise<HealthResponse> {
  return apiJson<HealthResponse>('/api/v1/health', { skipAuth: true })
}

export async function listTrips(limit = 50): Promise<TripListResponse> {
  return apiJson<TripListResponse>(`/api/v1/trips?limit=${encodeURIComponent(String(limit))}`)
}

export async function getTripDetail(threadId: string): Promise<TripDetailResponse> {
  return apiJson<TripDetailResponse>(`/api/v1/trips/${encodeURIComponent(threadId)}`)
}

export async function deleteTrip(threadId: string): Promise<DeleteTripResponse> {
  return apiJson<DeleteTripResponse>(
    `/api/v1/trips/${encodeURIComponent(threadId)}/delete`,
    {
      method: 'POST',
    },
  )
}

export async function updateTripOrigin(
  threadId: string,
  payload: UpdateOriginRequest,
): Promise<UpdateOriginResponse> {
  return apiJson<UpdateOriginResponse>(`/api/v1/trips/${encodeURIComponent(threadId)}/origin`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function quickEditTrip(
  threadId: string,
  payload: QuickEditRequest,
): Promise<QuickEditResponse> {
  return apiJson<QuickEditResponse>(
    `/api/v1/trips/${encodeURIComponent(threadId)}/quick-edit`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export async function restoreTripItinerary(threadId: string): Promise<RestoreItineraryResponse> {
  return apiJson<RestoreItineraryResponse>(
    `/api/v1/trips/${encodeURIComponent(threadId)}/restore`,
    {
      method: 'POST',
      body: JSON.stringify({}),
    },
  )
}

export async function refreshTripSummary(threadId: string): Promise<RefreshSummaryResponse> {
  return apiJson<RefreshSummaryResponse>(
    `/api/v1/trips/${encodeURIComponent(threadId)}/refresh-summary`,
    {
      method: 'POST',
    },
  )
}

export async function getTripTraces(threadId: string): Promise<TripTracesResponse> {
  return apiJson<TripTracesResponse>(`/api/v1/trips/${encodeURIComponent(threadId)}/traces`)
}

export async function getRunEventsJson(
  threadId: string,
  runId: string,
  after = 0,
): Promise<RunEventsResponse> {
  const safeAfter = Number.isFinite(after) ? Math.max(0, Math.floor(after)) : 0
  return apiJson<RunEventsResponse>(
    `/api/v1/trips/${encodeURIComponent(threadId)}/runs/${encodeURIComponent(runId)}/events?after=${safeAfter}&format=json`,
  )
}

export async function cancelRun(threadId: string, runId: string): Promise<CancelRunResponse> {
  return apiJson<CancelRunResponse>(
    `/api/v1/trips/${encodeURIComponent(threadId)}/runs/${encodeURIComponent(runId)}/cancel`,
    { method: 'POST' },
  )
}

export async function getPreferences(): Promise<UserPreferences> {
  return apiJson<UserPreferences>('/api/v1/profile/preferences')
}

export async function putPreferences(payload: UserPreferencesUpdate): Promise<UserPreferences> {
  return apiJson<UserPreferences>('/api/v1/profile/preferences', {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export async function deletePreferences(): Promise<UserPreferences> {
  return apiJson<UserPreferences>('/api/v1/profile/preferences/reset', {
    method: 'POST',
  })
}
