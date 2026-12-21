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
  quickEditTrip,
  refreshTripSummary,
  restoreTripItinerary,
  updateTripOrigin,
} from '../api/client'
import {
  streamChat,
  streamReplayEvents,
  streamResume,
  type SseStreamHandlers,
} from '../api/sse'
import { setRuntimeAMapConfig } from '../utils/amapLoader'
import { computeItineraryDiff } from '../utils/tripExport'
import type {
  BaselineMetrics,
  HealthResponse,
  ItineraryVisualDiff,
  PendingInterruptDTO,
  QuickEditRequest,
  QuickEditResponse,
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
  epoch: number
  abortController: AbortController
  invalidated: boolean
  stopRequestedRunId: string | null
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
  const undoStack = ref<Array<{ summaryStale: boolean }>>([])
  const latestDiff = ref<ItineraryVisualDiff | null>(null)
  const summaryStale = ref<boolean>(false)
  const quickEditPending = ref<boolean>(false)
  const summaryRefreshing = ref<boolean>(false)
  const lastNoopNotice = ref<string | null>(null)
  const itineraryUpdatedInRun = ref<boolean>(false)

  const canUndo = computed<boolean>(() => undoStack.value.length > 0)
  const undoCount = computed<number>(() => undoStack.value.length)

  function isEmptyOffTopicShell(trip: TripSummaryDTO): boolean {
    return (
      trip.status === 'completed' &&
      !trip.has_itinerary &&
      !trip.destination &&
      trip.title === '新行程'
    )
  }

  const baselineComparison = computed<BaselineMetrics[]>(() =>
    traceBaselines.value.length > 0
      ? traceBaselines.value
      : (itinerary.value?.metrics?.baselines ?? []),
  )

  const MAX_UNDO_SNAPSHOTS = 10

  function pushUndoMeta(prevSummaryStale: boolean): void {
    const next = [...undoStack.value, { summaryStale: prevSummaryStale }]
    undoStack.value =
      next.length > MAX_UNDO_SNAPSHOTS ? next.slice(next.length - MAX_UNDO_SNAPSHOTS) : next
  }

  let workspaceEpoch = 0
  let sessionCounter = 0
  let cancelTokenCounter = 0
  let activeCancelToken = 0
  let activeSession: StreamSessionControl | null = null
  let lastSeqRunId: string | null = null

  function isSessionCurrent(session: StreamSessionControl): boolean {
    return (
      activeSession?.token === session.token &&
      !session.invalidated &&
      session.epoch === workspaceEpoch
    )
  }

  function isSessionStopRequested(session: StreamSessionControl): boolean {
    if (session.invalidated) {
      return true
    }
    if (session.stopRequestedRunId === null) {
      return false
    }
    return activeRunId.value === null || activeRunId.value === session.stopRequestedRunId
  }

  function invalidateCurrentSession(): void {
    if (activeSession) {
      activeSession.invalidated = true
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
      start_date: nextItinerary.request.start_date || current.start_date,
      days: nextItinerary.request.days || current.days,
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

  function handleStreamApiError(err: ApiError): void {
    streamError.value = formatApiErrorMessage(err)
    if (err.status !== 409 && err.code !== 'RUN_IN_PROGRESS') {
      if (err.status === 401 || err.status === 403 || err.status === 404 || !activeRunId.value) {
        activeRunId.value = null
      }
    }
  }

  /**
   * SSE 流式事件归约器，统一处理 run_started（含 restart_trip 接力）、
   * heartbeat、node_update、hitl_interrupt、token_delta、itinerary_updated、
   * trace_completed、error 与 run_cancelled，并强制校验同 run_id 内 seq 单调去重。
   */
  function _handleSseEvent(ev: SseEvent, session?: StreamSessionControl): void {
    if (session && !isSessionCurrent(session)) {
      return
    }

    if (ev.type === 'heartbeat') {
      // 心跳仅刷新时间戳，绝不修改 lastSeq
      lastHeartbeatAt.value = ev.ts
      return
    }

    if (ev.type === 'run_started') {
      if (
        ev.run_id === lastSeqRunId &&
        typeof ev.seq === 'number' &&
        ev.seq <= lastSeq.value
      ) {
        return
      }

      const previousThreadId = activeThreadId.value
      const previousRunId = activeRunId.value
      const isThreadSwitch = Boolean(
        previousThreadId && ev.thread_id && previousThreadId !== ev.thread_id,
      )
      const isNewRun = previousRunId !== ev.run_id || isThreadSwitch

      activeThreadId.value = ev.thread_id
      activeRunId.value = ev.run_id
      lastSeqRunId = ev.run_id
      lastSeq.value = typeof ev.seq === 'number' ? ev.seq : 0

      if (isNewRun) {
        pendingInterrupt.value = null
        streamError.value = null
        itineraryUpdatedInRun.value = false
        if (isThreadSwitch) {
          // restart_trip 切换到新子线程时清空旧城市消息残影，仅保留触发重开的当前用户消息
          const lastMsg = messages.value[messages.value.length - 1]
          messages.value = lastMsg && lastMsg.role === 'user' ? [lastMsg] : []
          nodeUpdates.value = []
          streamingText.value = ''
          latestTrace.value = null
          itinerary.value = null
          tracesHistory.value = []
          traceBaselines.value = []
          selectedDayIndex.value = 1
          selectedPoiId.value = null
          undoStack.value = []
          latestDiff.value = null
          summaryStale.value = false
          lastNoopNotice.value = null
        }
      }
      return
    }

    // 同 run_id 内强制要求 seq 严格单调递增，防止重放边界重复拼接 token_delta 或回滚进度
    if (
      ev.run_id === lastSeqRunId &&
      typeof ev.seq === 'number' &&
      ev.seq <= lastSeq.value
    ) {
      return
    }
    if (typeof ev.seq === 'number') {
      lastSeqRunId = ev.run_id
      lastSeq.value = ev.seq
    }

    switch (ev.type) {
      case 'node_update': {
        upsertNodeUpdate(ev)
        break
      }

      case 'hitl_interrupt': {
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
        streamingText.value += ev.delta
        break
      }

      case 'itinerary_updated': {
        if (ev.is_noop) {
          lastNoopNotice.value = ev.noop_notice?.trim() || '当前行程无需重复调整'
          itinerary.value = ev.itinerary
          break
        }
        itineraryUpdatedInRun.value = true
        const prevItin = itinerary.value
        if (
          prevItin &&
          !ev.is_skeleton &&
          (!activeThreadId.value || ev.thread_id === activeThreadId.value)
        ) {
          const diff = computeItineraryDiff(prevItin, ev.itinerary)
          if (diff.changedDays.length > 0 || prevItin.request.pace !== ev.itinerary.request.pace) {
            pushUndoMeta(summaryStale.value)
            latestDiff.value = diff
          }
          summaryStale.value = false
          lastNoopNotice.value = null
        }
        itinerary.value = ev.itinerary
        const availableDays = ev.itinerary.days.map((d) => d.day_index)
        if (availableDays.length === 0) {
          selectedDayIndex.value = 1
        } else if (
          selectedDayIndex.value !== 0 &&
          !availableDays.includes(selectedDayIndex.value)
        ) {
          selectedDayIndex.value = availableDays[0]
        }
        if (selectedPoiId.value) {
          const hotelMatches = ev.itinerary.hotel_anchor?.poi_id === selectedPoiId.value
          const stopMatches = ev.itinerary.days.some((day) =>
            day.stops.some((stop) => stop.poi.poi_id === selectedPoiId.value),
          )
          if (!hotelMatches && !stopMatches) {
            selectedPoiId.value = null
          }
        }
        syncTripSummaryFromItinerary(ev.thread_id, ev.itinerary)
        break
      }

      case 'trace_completed': {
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
        streamingText.value = ''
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
    const epoch = workspaceEpoch
    try {
      const res = await getTripTraces(tid)
      if (!res || epoch !== workspaceEpoch || activeThreadId.value !== tid) {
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
        pendingInterrupt.value = null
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

  async function reconcileRunSnapshot(session: StreamSessionControl, tid: string): Promise<void> {
    try {
      const detail = await getTripDetail(tid)
      if (!isSessionCurrent(session) || activeThreadId.value !== tid) {
        return
      }
      if (detail && typeof detail === 'object') {
        if (detail.active_run_id === null) {
          messages.value = [...detail.messages]
          itinerary.value = detail.itinerary
          pendingInterrupt.value = detail.pending_interrupt
          streamingText.value = ''
          activeRunId.value = null
          session.terminalReceived = true
          if (detail.status === 'failed' && !streamError.value) {
            streamError.value = '规划任务已结束但执行失败，请查看详情或重试。'
          }
          void loadTripTraces(tid)
          return
        }
        activeRunId.value = detail.active_run_id
      }
    } catch {
      // 忽略快照对账失败，向用户暴露可操作错误提示
    }

    if (isSessionCurrent(session) && !session.terminalReceived) {
      streamError.value = '流式连接多次中断且尚未收到完成信号，请刷新行程查看最新进度。'
    }
  }

  async function replayWithBackoff(
    session: StreamSessionControl,
    initialAttemptDelay: boolean,
  ): Promise<void> {
    const handlers = createSessionHandlers(session)

    for (let attempt = 1; attempt <= maxReconnectAttempts; attempt++) {
      if (!isSessionCurrent(session) || isSessionStopRequested(session) || session.terminalReceived) {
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
      if (!isSessionCurrent(session) || isSessionStopRequested(session) || session.terminalReceived) {
        return
      }

      try {
        await streamReplayEvents(tid, rid, lastSeq.value, handlers)
        if (session.terminalReceived || isSessionStopRequested(session) || !isSessionCurrent(session)) {
          return
        }
        // 无异常 EOF 但仍未收到终结事件，继续后续重试或最终对账
      } catch (err) {
        if (!isSessionCurrent(session) || isSessionStopRequested(session)) {
          return
        }
        if (err instanceof ApiError) {
          handleStreamApiError(err)
          return
        }
      }
    }

    if (
      isSessionCurrent(session) &&
      !isSessionStopRequested(session) &&
      !session.terminalReceived &&
      activeThreadId.value
    ) {
      await reconcileRunSnapshot(session, activeThreadId.value)
    }
  }

  async function runStreamLifecycle(
    executor: (handlers: SseStreamHandlers) => Promise<void>,
    mode: 'primary' | 'replay',
  ): Promise<void> {
    invalidateCurrentSession()
    const session: StreamSessionControl = {
      token: ++sessionCounter,
      epoch: workspaceEpoch,
      abortController: new AbortController(),
      invalidated: false,
      stopRequestedRunId: null,
      terminalReceived: false,
    }
    activeSession = session
    activeCancelToken = 0
    isStreaming.value = true
    isCancelling.value = false

    const handlers = createSessionHandlers(session)

    try {
      if (mode === 'replay') {
        await replayWithBackoff(session, false)
      } else {
        try {
          await executor(handlers)
          if (
            isSessionCurrent(session) &&
            !isSessionStopRequested(session) &&
            !session.terminalReceived
          ) {
            if (activeThreadId.value && activeRunId.value) {
              await replayWithBackoff(session, true)
            } else {
              streamError.value = '流式响应提前结束，未收到完整结果。'
            }
          }
        } catch (err) {
          if (!isSessionCurrent(session) || isSessionStopRequested(session)) {
            return
          }
          if (err instanceof ApiError) {
            handleStreamApiError(err)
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
        if (streamingText.value) {
          streamingText.value = ''
        }
        if (session.terminalReceived || isSessionStopRequested(session)) {
          activeRunId.value = null
        }
        activeSession = null
      }
    }
  }

  function resetWorkspaceCanvas(): void {
    activeCancelToken = 0
    activeThreadId.value = null
    activeRunId.value = null
    lastSeq.value = 0
    lastSeqRunId = null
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
    undoStack.value = []
    latestDiff.value = null
    summaryStale.value = false
    lastNoopNotice.value = null
    itineraryUpdatedInRun.value = false
  }

  async function startNewTripSession(): Promise<void> {
    workspaceEpoch++
    invalidateCurrentSession()
    resetWorkspaceCanvas()
  }

  async function selectTrip(threadId: string): Promise<void> {
    const epoch = ++workspaceEpoch
    invalidateCurrentSession()
    resetWorkspaceCanvas()

    try {
      const detail = await getTripDetail(threadId)
      if (epoch !== workspaceEpoch) {
        return
      }
      activeThreadId.value = detail.thread_id
      activeRunId.value = detail.active_run_id
      messages.value = [...detail.messages]
      itinerary.value = detail.itinerary
      pendingInterrupt.value = detail.pending_interrupt
      selectedDayIndex.value = detail.itinerary?.days[0]?.day_index ?? 1
      const serverUndoCount = Math.min(
        MAX_UNDO_SNAPSHOTS,
        Math.max(0, Number(detail.undo_count ?? 0) || 0),
      )
      undoStack.value = Array.from({ length: serverUndoCount }, () => ({ summaryStale: false }))

      await loadTripTraces(detail.thread_id)
      if (epoch !== workspaceEpoch) {
        return
      }

      if (detail.active_run_id) {
        await runStreamLifecycle(async () => {}, 'replay')
      } else {
        isStreaming.value = false
        isCancelling.value = false
      }
    } catch (err) {
      if (epoch !== workspaceEpoch) {
        return
      }
      streamError.value =
        err instanceof ApiError ? formatApiErrorMessage(err) : '加载行程详情失败，请重试。'
      isStreaming.value = false
      isCancelling.value = false
    }
  }

  async function bootstrap(): Promise<void> {
    const bootEpoch = workspaceEpoch
    const [healthResult, tripsResult] = await Promise.allSettled([
      fetchHealth(),
      loadTrips({ silent: true }),
      loadPreferences({ silent: true }),
    ])

    if (healthResult.status === 'fulfilled') {
      health.value = healthResult.value
      const pubCfg = healthResult.value.public_config
      if (pubCfg && (pubCfg.amap_js_key || pubCfg.amap_security_js_code)) {
        setRuntimeAMapConfig({
          key: pubCfg.amap_js_key ?? '',
          securityJsCode: pubCfg.amap_security_js_code ?? '',
        })
      }
    }

    const loadedTrips = tripsResult.status === 'fulfilled' ? tripsResult.value : trips.value
    const firstValidTrip = loadedTrips.find((t) => !isEmptyOffTopicShell(t))
    if (
      bootEpoch === workspaceEpoch &&
      !activeThreadId.value &&
      !isStreaming.value &&
      messages.value.length === 0 &&
      firstValidTrip
    ) {
      await selectTrip(firstValidTrip.thread_id)
    }
  }

  async function sendMessage(message: string): Promise<void> {
    const trimmed = message.trim()
    if (!trimmed || isStreaming.value) {
      return
    }

    const myEpoch = ++workspaceEpoch
    const previousMessages = [...messages.value]
    streamError.value = null
    lastNoopNotice.value = null
    itineraryUpdatedInRun.value = false
    nodeUpdates.value = []
    streamingText.value = ''
    latestTrace.value = null
    lastSeq.value = 0
    lastSeqRunId = null
    messages.value = [...previousMessages, { role: 'user', content: trimmed }]

    let receivedBackendEvent = false
    const targetThreadId = activeThreadId.value
    await runStreamLifecycle(
      (handlers) =>
        streamChat(
          {
            message: trimmed,
            ...(targetThreadId ? { thread_id: targetThreadId } : {}),
          },
          {
            ...handlers,
            onEvent: (ev) => {
              if (ev.type !== 'error') {
                receivedBackendEvent = true
              }
              handlers.onEvent(ev)
            },
          },
        ),
      'primary',
    )

    // 请求失败且未实际进入后端执行（如 409/422/网络异常）时，回滚乐观插入的用户消息气泡
    if (
      myEpoch === workspaceEpoch &&
      !receivedBackendEvent &&
      streamError.value !== null &&
      messages.value.length === previousMessages.length + 1
    ) {
      messages.value = previousMessages
    }
  }

  async function submitHitlResume(payload: ResumeStreamRequest): Promise<void> {
    const tid = activeThreadId.value
    if (!tid || isStreaming.value) {
      return
    }

    streamError.value = null
    lastNoopNotice.value = null
    itineraryUpdatedInRun.value = false
    nodeUpdates.value = []
    streamingText.value = ''
    latestTrace.value = null
    lastSeq.value = 0
    lastSeqRunId = null

    await runStreamLifecycle((handlers) => streamResume(tid, payload, handlers), 'primary')
  }

  async function stopCurrentRun(): Promise<void> {
    if (isCancelling.value) {
      return
    }

    const targetThreadId = activeThreadId.value
    const targetRunId = activeRunId.value
    const currentSession = activeSession

    if (!targetThreadId || !targetRunId) {
      invalidateCurrentSession()
      isStreaming.value = false
      isCancelling.value = false
      return
    }

    if (currentSession) {
      currentSession.stopRequestedRunId = targetRunId
    }
    const cancelEpoch = workspaceEpoch
    const myCancelToken = ++cancelTokenCounter
    activeCancelToken = myCancelToken
    isCancelling.value = true

    try {
      await cancelRun(targetThreadId, targetRunId)

      const stillSameRun =
        (!currentSession || isSessionCurrent(currentSession)) &&
        activeThreadId.value === targetThreadId &&
        activeRunId.value === targetRunId

      if (!stillSameRun) {
        return
      }

      if (currentSession) {
        currentSession.abortController.abort()
      }
      if (!currentSession?.terminalReceived) {
        appendSystemMessageIfNeeded('已取消当前生成任务。')
      }
      activeRunId.value = null
      isStreaming.value = false
    } catch (err) {
      const stillSameRun =
        (!currentSession || isSessionCurrent(currentSession)) &&
        activeThreadId.value === targetThreadId &&
        activeRunId.value === targetRunId

      if (err instanceof ApiError && (err.status === 404 || err.status === 409)) {
        if (stillSameRun) {
          if (currentSession) {
            currentSession.abortController.abort()
          }
          activeRunId.value = null
          isStreaming.value = false
        }
        if (!currentSession || isSessionCurrent(currentSession)) {
          streamError.value = formatApiErrorMessage(err)
        }
      } else {
        if (
          currentSession &&
          isSessionCurrent(currentSession) &&
          currentSession.stopRequestedRunId === targetRunId
        ) {
          currentSession.stopRequestedRunId = null
        }
        if (!currentSession || isSessionCurrent(currentSession)) {
          streamError.value =
            err instanceof ApiError ? formatApiErrorMessage(err) : '取消规划任务失败，请重试。'
        }
      }
    } finally {
      if (activeCancelToken === myCancelToken && cancelEpoch === workspaceEpoch) {
        isCancelling.value = false
        activeCancelToken = 0
      }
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

      if (activeThreadId.value !== tid) {
        return
      }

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

  function dismissDiff(): void {
    latestDiff.value = null
  }

  async function applyQuickEdit(req: QuickEditRequest): Promise<QuickEditResponse | null> {
    const tid = activeThreadId.value
    const current = itinerary.value
    if (!tid || !current || quickEditPending.value || isStreaming.value) {
      return null
    }
    quickEditPending.value = true
    try {
      const res = await quickEditTrip(tid, req)
      if (activeThreadId.value !== tid) {
        return null
      }
      if (res.changed) {
        pushUndoMeta(summaryStale.value)
        itinerary.value = res.itinerary
        latestDiff.value = computeItineraryDiff(current, res.itinerary, res.summary)
        summaryStale.value = res.summary_stale
        const availableDays = res.itinerary.days.map((d) => d.day_index)
        if (
          availableDays.length > 0 &&
          selectedDayIndex.value !== 0 &&
          !availableDays.includes(selectedDayIndex.value)
        ) {
          selectedDayIndex.value = availableDays[0]
        }
        syncTripSummaryFromItinerary(tid, res.itinerary)
      }
      return res
    } finally {
      quickEditPending.value = false
    }
  }

  async function undoLastEdit(): Promise<boolean> {
    const tid = activeThreadId.value
    if (!tid || undoStack.value.length === 0 || quickEditPending.value || isStreaming.value) {
      return false
    }
    const poppedMeta = undoStack.value[undoStack.value.length - 1]
    quickEditPending.value = true
    try {
      const res = await restoreTripItinerary(tid)
      if (activeThreadId.value !== tid) {
        return false
      }
      if (res.remaining_undo_count === 0) {
        undoStack.value = []
      } else {
        undoStack.value = undoStack.value.slice(0, -1)
      }
      itinerary.value = res.itinerary
      latestDiff.value = null
      summaryStale.value = poppedMeta?.summaryStale ?? false
      syncTripSummaryFromItinerary(tid, res.itinerary)
      return true
    } finally {
      quickEditPending.value = false
    }
  }

  async function refreshSummary(): Promise<boolean> {
    const tid = activeThreadId.value
    if (!tid || !itinerary.value || summaryRefreshing.value || isStreaming.value) {
      return false
    }
    summaryRefreshing.value = true
    try {
      const res = await refreshTripSummary(tid)
      if (activeThreadId.value !== tid) {
        return false
      }
      itinerary.value = res.itinerary
      undoStack.value = undoStack.value.map(() => ({ summaryStale: true }))
      summaryStale.value = false
      return true
    } finally {
      summaryRefreshing.value = false
    }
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
    undoStack,
    canUndo,
    undoCount,
    latestDiff,
    summaryStale,
    quickEditPending,
    summaryRefreshing,
    lastNoopNotice,
    itineraryUpdatedInRun,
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
    applyQuickEdit,
    undoLastEdit,
    refreshSummary,
    dismissDiff,
    // 暴露归约器便于调试或单元测试直接调用
    _handleSseEvent,
  }
}
