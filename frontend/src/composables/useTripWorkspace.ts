import { computed, ref } from 'vue'
import {
  ApiError,
  cancelRun,
  deletePreferences,
  deleteTrip,
  fetchHealth,
  getPreferences,
  getTripDetail,
  getTripTraces,
  listTrips,
  putPreferences,
  updateTripOrigin,
} from '../api/client'
import {
  streamChat,
  streamReplayEvents,
  streamResume,
  type SseStreamHandlers,
} from '../api/sse'
import type {
  BaselineMetrics,
  HealthResponse,
  PendingInterruptDTO,
  ResumeStreamRequest,
  RunTraceRecord,
  RunTraceSummary,
  SseEvent,
  SseNodeUpdateEvent,
  TripItinerary,
  TripMessageDTO,
  TripSummaryDTO,
  UserPreferences,
  UserPreferencesUpdate,
} from '../types/api'

export interface UseTripWorkspaceOptions {
  /** 断线重连基础退避毫秒数（默认 300ms，测试可设为 0） */
  retryBaseDelayMs?: number
  /** 最大断线重连次数（默认 3 次） */
  maxReconnectAttempts?: number
}

interface StreamSessionControl {
  token: number
  abortController: AbortController
  stopRequested: boolean
  terminalReceived: boolean
}

const DEFAULT_RETRY_BASE_DELAY_MS = 300
const DEFAULT_MAX_RECONNECT_ATTEMPTS = 3

function sleep(ms: number): Promise<void> {
  if (ms <= 0) {
    return Promise.resolve()
  }
  return new Promise((resolve) => setTimeout(resolve, ms))
}

/**
 * 将后端 ApiError 映射为清晰易懂的中文错误提示。
 */
function formatApiErrorMessage(err: ApiError): string {
  if (err.status === 409 || err.code === 'RUN_IN_PROGRESS') {
    return '当前行程已有正在执行中的规划任务，请等待完成或先点击停止。'
  }
  if (err.status === 403) {
    return '无权访问该行程或身份校验未通过，请刷新后重试。'
  }
  if (err.status === 401) {
    return '未授权访问，请检查匿名身份标识配置。'
  }
  if (err.status === 404) {
    return '目标行程或运行记录不存在，可能已被删除。'
  }
  if (err.status === 422) {
    return `请求参数有误：${err.detail || err.message}`
  }
  return `请求失败（${err.status}）：${err.message}`
}

/**
 * 工作台核心状态机 Composable：统一管理行程列表、SSE 流式消费、断线补拉、
 * restart_trip 子线程切换、HITL 恢复、协同取消与用户偏好设置。
 */
export function useTripWorkspace(options: UseTripWorkspaceOptions = {}) {
  const retryBaseDelayMs = options.retryBaseDelayMs ?? DEFAULT_RETRY_BASE_DELAY_MS
  const maxReconnectAttempts = options.maxReconnectAttempts ?? DEFAULT_MAX_RECONNECT_ATTEMPTS

  const health = ref<HealthResponse | null>(null)
  const trips = ref<TripSummaryDTO[]>([])
  const activeThreadId = ref<string | null>(null)
  const activeRunId = ref<string | null>(null)
  const lastSeq = ref<number>(0)
  const isStreaming = ref<boolean>(false)
  const isCancelling = ref<boolean>(false)
  const streamError = ref<string | null>(null)
  const messages = ref<TripMessageDTO[]>([])
  const nodeUpdates = ref<SseNodeUpdateEvent[]>([])
  const pendingInterrupt = ref<PendingInterruptDTO | null>(null)
  const itinerary = ref<TripItinerary | null>(null)
  const streamingText = ref<string>('')
  const latestTrace = ref<RunTraceSummary | null>(null)
  const tracesHistory = ref<RunTraceRecord[]>([])
  const traceBaselines = ref<BaselineMetrics[]>([])
  const preferences = ref<UserPreferences | null>(null)
  const selectedDayIndex = ref<number>(1)
  const selectedPoiId = ref<string | null>(null)
  const historyLoading = ref<boolean>(false)
  const preferencesSaving = ref<boolean>(false)
  const originUpdating = ref<boolean>(false)
  const lastHeartbeatAt = ref<number | null>(null)

  const baselineComparison = computed<BaselineMetrics[]>(() =>
    traceBaselines.value.length > 0
      ? traceBaselines.value
      : (itinerary.value?.metrics?.baselines ?? []),
  )

  let sessionCounter = 0
  let activeSession: StreamSessionControl | null = null

  function isSessionCurrent(session: StreamSessionControl): boolean {
    return activeSession?.token === session.token
  }

  function invalidateCurrentSession(): void {
    if (activeSession) {
      activeSession.stopRequested = true
      activeSession.abortController.abort()
      activeSession = null
    }
  }

  function upsertNodeUpdate(ev: SseNodeUpdateEvent): void {
    const key = `${ev.node}::${ev.worker_id ?? ''}`
    const idx = nodeUpdates.value.findIndex(
      (item) => `${item.node}::${item.worker_id ?? ''}` === key,
    )
    if (idx === -1) {
      nodeUpdates.value = [...nodeUpdates.value, ev]
      return
    }
    const next = [...nodeUpdates.value]
    next[idx] = { ...next[idx], ...ev }
    nodeUpdates.value = next
  }

  function syncTripSummaryFromItinerary(threadId: string, nextItinerary: TripItinerary): void {
    const idx = trips.value.findIndex((item) => item.thread_id === threadId)
    if (idx === -1) {
      return
    }
    const next = [...trips.value]
    const current = next[idx]
    next[idx] = {
      ...current,
      has_itinerary: true,
      destination: nextItinerary.request.destination || current.destination,
      updated_at: Math.floor(Date.now() / 1000),
    }
    trips.value = next
  }

  function appendSystemMessageIfNeeded(content: string): void {
    const last = messages.value[messages.value.length - 1]
    if (last && last.role === 'system' && last.content === content) {
      return
    }
    messages.value = [...messages.value, { role: 'system', content }]
  }

  /**
   * SSE 流式事件归约器，统一处理 run_started（含 restart_trip 接力）、
   * heartbeat、node_update、hitl_interrupt、token_delta、itinerary_updated、
   * trace_completed、error 与 run_cancelled。
   */
  function _handleSseEvent(ev: SseEvent, session?: StreamSessionControl): void {
    if (session && !isSessionCurrent(session)) {
      return
    }

    switch (ev.type) {
      case 'run_started': {
        const previousThreadId = activeThreadId.value
        const previousRunId = activeRunId.value
        const isThreadSwitch = Boolean(
          previousThreadId && ev.thread_id && previousThreadId !== ev.thread_id,
        )
        const isNewRun = previousRunId !== ev.run_id || isThreadSwitch

        activeThreadId.value = ev.thread_id
        activeRunId.value = ev.run_id
        if (typeof ev.seq === 'number') {
          lastSeq.value = ev.seq
        }

        if (isNewRun) {
          pendingInterrupt.value = null
          streamError.value = null
          if (isThreadSwitch) {
            nodeUpdates.value = []
            streamingText.value = ''
            latestTrace.value = null
          }
        }
        break
      }

      case 'heartbeat': {
        // 心跳仅刷新时间戳，绝不修改 lastSeq
        lastHeartbeatAt.value = ev.ts
        break
      }

      case 'node_update': {
        if (typeof ev.seq === 'number') {
          lastSeq.value = ev.seq
        }
        upsertNodeUpdate(ev)
        break
      }

      case 'hitl_interrupt': {
        if (typeof ev.seq === 'number') {
          lastSeq.value = ev.seq
        }
        pendingInterrupt.value = {
          interrupt_type: ev.interrupt_type,
          payload: ev.payload,
          validation_errors: ev.validation_errors ?? [],
        }
        streamError.value = null
        activeRunId.value = null
        isStreaming.value = false
        isCancelling.value = false
        if (session) {
          session.terminalReceived = true
        }
        break
      }

      case 'token_delta': {
        if (typeof ev.seq === 'number') {
          lastSeq.value = ev.seq
        }
        streamingText.value += ev.delta
        break
      }

      case 'itinerary_updated': {
        if (typeof ev.seq === 'number') {
          lastSeq.value = ev.seq
        }
        itinerary.value = ev.itinerary
        const availableDays = ev.itinerary.days.map((d) => d.day_index)
        if (availableDays.length === 0) {
          selectedDayIndex.value = 1
        } else if (!availableDays.includes(selectedDayIndex.value)) {
          selectedDayIndex.value = availableDays[0]
        }
        syncTripSummaryFromItinerary(ev.thread_id, ev.itinerary)
        break
      }

      case 'trace_completed': {
        if (typeof ev.seq === 'number') {
          lastSeq.value = ev.seq
        }
        latestTrace.value = ev.trace
        if (streamingText.value.length > 0) {
          messages.value = [...messages.value, { role: 'assistant', content: streamingText.value }]
          streamingText.value = ''
        }
        activeRunId.value = null
        isStreaming.value = false
        isCancelling.value = false
        if (session) {
          session.terminalReceived = true
        }
        break
      }

      case 'error': {
        if (typeof ev.seq === 'number') {
          lastSeq.value = ev.seq
        }
        streamError.value = ev.message || ev.code || '规划执行过程中发生错误'
        activeRunId.value = null
        isStreaming.value = false
        isCancelling.value = false
        if (session) {
          session.terminalReceived = true
        }
        break
      }

      case 'run_cancelled': {
        if (typeof ev.seq === 'number') {
          lastSeq.value = ev.seq
        }
        streamingText.value = ''
        activeRunId.value = null
        isStreaming.value = false
        isCancelling.value = false
        appendSystemMessageIfNeeded('已取消当前生成任务。')
        if (session) {
          session.terminalReceived = true
        }
        break
      }
    }
  }

  async function loadTrips(opts: { silent?: boolean } = {}): Promise<TripSummaryDTO[]> {
    historyLoading.value = true
    try {
      const res = await listTrips()
      if (res && Array.isArray(res.items)) {
        trips.value = res.items
      }
      return trips.value
    } catch (err) {
      if (!opts.silent) {
        streamError.value =
          err instanceof ApiError ? formatApiErrorMessage(err) : '加载历史行程列表失败'
      }
      return trips.value
    } finally {
      historyLoading.value = false
    }
  }

  async function loadPreferences(opts: { silent?: boolean } = {}): Promise<UserPreferences | null> {
    try {
      const res = await getPreferences()
      if (res) {
        preferences.value = res
      }
      return preferences.value
    } catch (err) {
      if (!opts.silent) {
        streamError.value =
          err instanceof ApiError ? formatApiErrorMessage(err) : '加载用户偏好设置失败'
      }
      return preferences.value
    }
  }

  async function savePreferences(update: UserPreferencesUpdate): Promise<UserPreferences | null> {
    preferencesSaving.value = true
    try {
      const res = await putPreferences(update)
      preferences.value = res
      return res
    } finally {
      preferencesSaving.value = false
    }
  }

  async function resetPreferences(): Promise<UserPreferences | null> {
    preferencesSaving.value = true
    try {
      const res = await deletePreferences()
      preferences.value = res
      return res
    } finally {
      preferencesSaving.value = false
    }
  }

  async function loadTripTraces(threadId?: string): Promise<void> {
    const tid = threadId ?? activeThreadId.value
    if (!tid) {
      return
    }
    try {
      const res = await getTripTraces(tid)
      if (!res || activeThreadId.value !== tid) {
        return
      }
      tracesHistory.value = Array.isArray(res.traces) ? res.traces : []
      traceBaselines.value = Array.isArray(res.baseline_comparison)
        ? res.baseline_comparison
        : []
    } catch {
      // 观测数据加载失败不应阻塞主工作台交互
    }
  }

  function createSessionHandlers(session: StreamSessionControl): SseStreamHandlers {
    return {
      signal: session.abortController.signal,
      onHeaders: (headers) => {
        if (!isSessionCurrent(session)) {
          return
        }
        if (headers.threadId) {
          activeThreadId.value = headers.threadId
        }
        if (headers.runId) {
          activeRunId.value = headers.runId
        }
      },
      onEvent: (ev) => {
        _handleSseEvent(ev, session)
      },
    }
  }

  async function replayWithBackoff(
    session: StreamSessionControl,
    initialAttemptDelay: boolean,
  ): Promise<void> {
    const handlers = createSessionHandlers(session)

    for (let attempt = 1; attempt <= maxReconnectAttempts; attempt++) {
      if (!isSessionCurrent(session) || session.stopRequested || session.terminalReceived) {
        return
      }
      const tid = activeThreadId.value
      const rid = activeRunId.value
      if (!tid || !rid) {
        return
      }

      if (initialAttemptDelay || attempt > 1) {
        await sleep(retryBaseDelayMs * attempt)
      }
      if (!isSessionCurrent(session) || session.stopRequested || session.terminalReceived) {
        return
      }

      try {
        await streamReplayEvents(tid, rid, lastSeq.value, handlers)
        if (session.terminalReceived || session.stopRequested || !isSessionCurrent(session)) {
          return
        }
        // 流正常结束但未收到终结事件，视为服务端已关闭本次回放通道
        return
      } catch (err) {
        if (!isSessionCurrent(session) || session.stopRequested) {
          return
        }
        if (err instanceof ApiError) {
          streamError.value = formatApiErrorMessage(err)
          activeRunId.value = null
          return
        }
        if (attempt === maxReconnectAttempts) {
          streamError.value = '流式连接多次中断，未能完整恢复实时进度，请稍后刷新行程。'
          return
        }
      }
    }
  }

  async function runStreamLifecycle(
    executor: (handlers: SseStreamHandlers) => Promise<void>,
    mode: 'primary' | 'replay',
  ): Promise<void> {
    invalidateCurrentSession()
    const session: StreamSessionControl = {
      token: ++sessionCounter,
      abortController: new AbortController(),
      stopRequested: false,
      terminalReceived: false,
    }
    activeSession = session
    isStreaming.value = true
    isCancelling.value = false

    const handlers = createSessionHandlers(session)

    try {
      if (mode === 'replay') {
        await replayWithBackoff(session, false)
      } else {
        try {
          await executor(handlers)
        } catch (err) {
          if (!isSessionCurrent(session) || session.stopRequested) {
            return
          }
          if (err instanceof ApiError) {
            streamError.value = formatApiErrorMessage(err)
            activeRunId.value = null
            return
          }
          if (!session.terminalReceived && activeThreadId.value && activeRunId.value) {
            await replayWithBackoff(session, true)
          } else if (!session.terminalReceived) {
            streamError.value = '网络连接意外中断，请检查网络后重试。'
          }
        }
      }

      if (isSessionCurrent(session) && session.terminalReceived) {
        await loadTrips({ silent: true })
        if (latestTrace.value && activeThreadId.value) {
          await loadTripTraces(activeThreadId.value)
        }
      }
    } finally {
      if (isSessionCurrent(session)) {
        isStreaming.value = false
        isCancelling.value = false
        if (session.terminalReceived || session.stopRequested) {
          activeRunId.value = null
        }
        activeSession = null
      }
    }
  }

  function resetWorkspaceCanvas(): void {
    activeThreadId.value = null
    activeRunId.value = null
    lastSeq.value = 0
    isStreaming.value = false
    isCancelling.value = false
    streamError.value = null
    messages.value = []
    nodeUpdates.value = []
    pendingInterrupt.value = null
    itinerary.value = null
    streamingText.value = ''
    latestTrace.value = null
    tracesHistory.value = []
    traceBaselines.value = []
    selectedDayIndex.value = 1
    selectedPoiId.value = null
  }

  async function startNewTripSession(): Promise<void> {
    invalidateCurrentSession()
    resetWorkspaceCanvas()
  }

  async function selectTrip(threadId: string): Promise<void> {
    invalidateCurrentSession()
    resetWorkspaceCanvas()

    const detail = await getTripDetail(threadId)
    activeThreadId.value = detail.thread_id
    activeRunId.value = detail.active_run_id
    messages.value = [...detail.messages]
    itinerary.value = detail.itinerary
    pendingInterrupt.value = detail.pending_interrupt
    selectedDayIndex.value = detail.itinerary?.days[0]?.day_index ?? 1

    await loadTripTraces(detail.thread_id)

    if (detail.active_run_id) {
      await runStreamLifecycle(async () => {}, 'replay')
    } else {
      isStreaming.value = false
      isCancelling.value = false
    }
  }

  async function bootstrap(): Promise<void> {
    const [healthResult, tripsResult] = await Promise.allSettled([
      fetchHealth(),
      loadTrips({ silent: true }),
      loadPreferences({ silent: true }),
    ])

    if (healthResult.status === 'fulfilled') {
      health.value = healthResult.value
    }

    const loadedTrips = tripsResult.status === 'fulfilled' ? tripsResult.value : trips.value
    if (!activeThreadId.value && loadedTrips.length > 0) {
      await selectTrip(loadedTrips[0].thread_id)
    }
  }

  async function sendMessage(message: string): Promise<void> {
    const trimmed = message.trim()
    if (!trimmed || isStreaming.value) {
      return
    }

    streamError.value = null
    nodeUpdates.value = []
    streamingText.value = ''
    latestTrace.value = null
    pendingInterrupt.value = null
    lastSeq.value = 0
    messages.value = [...messages.value, { role: 'user', content: trimmed }]

    const targetThreadId = activeThreadId.value
    await runStreamLifecycle(
      (handlers) =>
        streamChat(
          {
            message: trimmed,
            ...(targetThreadId ? { thread_id: targetThreadId } : {}),
          },
          handlers,
        ),
      'primary',
    )
  }

  async function submitHitlResume(payload: ResumeStreamRequest): Promise<void> {
    const tid = activeThreadId.value
    if (!tid || isStreaming.value) {
      return
    }

    streamError.value = null
    nodeUpdates.value = []
    streamingText.value = ''
    latestTrace.value = null
    pendingInterrupt.value = null
    lastSeq.value = 0

    await runStreamLifecycle((handlers) => streamResume(tid, payload, handlers), 'primary')
  }

  async function stopCurrentRun(): Promise<void> {
    const tid = activeThreadId.value
    const rid = activeRunId.value
    if (!tid || !rid) {
      invalidateCurrentSession()
      isStreaming.value = false
      isCancelling.value = false
      return
    }

    const currentSession = activeSession
    if (currentSession) {
      currentSession.stopRequested = true
    }
    isCancelling.value = true

    try {
      await cancelRun(tid, rid)
      if (currentSession) {
        currentSession.abortController.abort()
      }
      if (!currentSession?.terminalReceived) {
        appendSystemMessageIfNeeded('已取消当前生成任务。')
      }
      activeRunId.value = null
      isStreaming.value = false
    } catch (err) {
      streamError.value =
        err instanceof ApiError ? formatApiErrorMessage(err) : '取消规划任务失败，请重试。'
    } finally {
      isCancelling.value = false
    }
  }

  async function removeTrip(threadId: string): Promise<void> {
    await deleteTrip(threadId)
    trips.value = trips.value.filter((item) => item.thread_id !== threadId)
    if (activeThreadId.value === threadId) {
      await startNewTripSession()
    }
  }

  async function patchOriginCity(originCity: string, saveToPreferences = false): Promise<void> {
    const tid = activeThreadId.value
    const trimmedOrigin = originCity.trim()
    if (!tid || !trimmedOrigin) {
      return
    }

    originUpdating.value = true
    try {
      const res = await updateTripOrigin(tid, {
        origin_city: trimmedOrigin,
        save_to_preferences: saveToPreferences,
      })

      if (res.itinerary) {
        itinerary.value = {
          ...res.itinerary,
          request: {
            ...res.itinerary.request,
            origin_city: res.origin_city,
          },
          logistics: res.logistics,
        }
      } else if (itinerary.value) {
        itinerary.value = {
          ...itinerary.value,
          request: {
            ...itinerary.value.request,
            origin_city: res.origin_city,
          },
          logistics: res.logistics,
        }
      }

      if (saveToPreferences) {
        if (preferences.value) {
          preferences.value = {
            ...preferences.value,
            origin_city: res.origin_city,
          }
        } else {
          await loadPreferences({ silent: true })
        }
      }
    } finally {
      originUpdating.value = false
    }
  }

  function selectDay(dayIndex: number): void {
    selectedDayIndex.value = dayIndex
    selectedPoiId.value = null
  }

  function focusPoi(poiId: string, dayIndex?: number): void {
    if (dayIndex !== undefined) {
      selectedDayIndex.value = dayIndex
    }
    selectedPoiId.value = poiId
  }

  return {
    // 响应式状态
    health,
    trips,
    activeThreadId,
    activeRunId,
    lastSeq,
    isStreaming,
    isCancelling,
    streamError,
    messages,
    nodeUpdates,
    pendingInterrupt,
    itinerary,
    streamingText,
    latestTrace,
    tracesHistory,
    baselineComparison,
    preferences,
    selectedDayIndex,
    selectedPoiId,
    historyLoading,
    preferencesSaving,
    originUpdating,
    lastHeartbeatAt,
    // 操作方法
    bootstrap,
    loadTrips,
    selectTrip,
    startNewTripSession,
    sendMessage,
    submitHitlResume,
    stopCurrentRun,
    removeTrip,
    patchOriginCity,
    loadPreferences,
    savePreferences,
    resetPreferences,
    loadTripTraces,
    selectDay,
    focusPoi,
    // 暴露归约器便于调试或单元测试直接调用
    _handleSseEvent,
  }
}
