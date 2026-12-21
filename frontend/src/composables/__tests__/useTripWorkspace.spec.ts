import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import type {
  CancelRunResponse,
  DeleteTripResponse,
  HealthResponse,
  SseEvent,
  TripDetailResponse,
  TripItinerary,
  TripListResponse,
  TripSummaryDTO,
  TripTracesResponse,
  UpdateOriginResponse,
  UserPreferences,
} from '../../types/api'
import { ApiError } from '../../api/client'
import * as apiClient from '../../api/client'
import * as sseClient from '../../api/sse'
import { useTripWorkspace } from '../useTripWorkspace'

vi.mock('../../api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api/client')>()
  return {
    ...actual,
    fetchHealth: vi.fn(),
    listTrips: vi.fn(),
    getTripDetail: vi.fn(),
    deleteTrip: vi.fn(),
    updateTripOrigin: vi.fn(),
    getTripTraces: vi.fn(),
    cancelRun: vi.fn(),
    getPreferences: vi.fn(),
    putPreferences: vi.fn(),
    deletePreferences: vi.fn(),
    quickEditTrip: vi.fn(),
    restoreTripItinerary: vi.fn(),
    refreshTripSummary: vi.fn(),
  }
})

vi.mock('../../api/sse', () => ({
  streamChat: vi.fn(),
  streamResume: vi.fn(),
  streamReplayEvents: vi.fn(),
}))

function makeItinerary(destination = '杭州', originCity: string | null = '北京'): TripItinerary {
  return {
    request: {
      destination,
      days: 3,
      start_date: '2026-05-01',
      origin_city: originCity,
      budget_cny: 3000,
      budget_scope: 'total',
      traveler_count: 2,
      travelers: '情侣',
      pace: 'balanced',
      transport_mode: 'transit',
      day_start_minute: 540,
      day_end_minute: 1260,
      must_visit: [],
      avoid: [],
      preferences: [],
      dietary_restrictions: [],
      hotel_name: null,
      return_departure_minute: null,
      return_hub: null,
    },
    hotel_anchor: null,
    logistics: {
      origin_city: originCity,
      intercity_options: [],
      hub_transfer_tips: '建议高铁直达',
      estimated_intercity_cost_cny: 600,
    },
    days: [
      {
        day_index: 1,
        date: '2026-05-01',
        weekday: 5,
        theme: '西湖人文',
        stops: [],
        total_transit_min: 30,
        total_distance_m: 4500,
        estimated_cost_cny: 300,
      },
      {
        day_index: 2,
        date: '2026-05-02',
        weekday: 6,
        theme: '灵隐禅意',
        stops: [],
        total_transit_min: 40,
        total_distance_m: 6000,
        estimated_cost_cny: 350,
      },
    ],
    weather: [],
    violations: [],
    metrics: {
      total_candidates: 8,
      grounded_count: 8,
      poi_grounded_rate: 1,
      itinerary_grounded_rate: 1,
      total_transit_min: 70,
      avg_transit_per_stop_min: 17.5,
      total_distance_km: 10.5,
      violation_count: 0,
      baseline_transit_min: 110,
      transit_saved_percent: 36.4,
      baselines: [],
    },
    sources: [],
    summary_markdown: '# 杭州三日游',
  }
}

function makeSummary(overrides: Partial<TripSummaryDTO> = {}): TripSummaryDTO {
  return {
    thread_id: 'thr-1',
    parent_thread_id: null,
    title: '杭州三日游',
    destination: '杭州',
    status: 'completed',
    active_run_id: null,
    has_itinerary: true,
    created_at: 1700000000,
    updated_at: 1700000100,
    ...overrides,
  }
}

function makeDefaultPreferences(overrides: Partial<UserPreferences> = {}): UserPreferences {
  return {
    user_id: 'user-1',
    origin_city: '北京',
    travelers: '情侣',
    pace: 'balanced',
    budget_cny: 3000,
    budget_scope: 'total',
    dietary_restrictions: [],
    preferences: ['人文'],
    avoid: [],
    transport_mode: 'transit',
    ...overrides,
  }
}

describe('useTripWorkspace composable', () => {
  beforeEach(() => {
    vi.clearAllMocks()

    const defaultHealth: HealthResponse = {
      status: 'ok',
      modes: { llm: 'mock', amap: 'mock', weather: 'mock', search: 'mock' },
      cache_stats: {},
      recovered_stale_runs: 0,
    }
    vi.mocked(apiClient.fetchHealth).mockResolvedValue(defaultHealth)
    vi.mocked(apiClient.listTrips).mockResolvedValue({ items: [], total: 0 } satisfies TripListResponse)
    vi.mocked(apiClient.getPreferences).mockResolvedValue(makeDefaultPreferences())
    vi.mocked(apiClient.getTripTraces).mockResolvedValue({
      thread_id: 'thr-1',
      traces: [],
      baseline_comparison: [],
      itinerary_metrics: null,
    } satisfies TripTracesResponse)
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('test_bootstrap_restores_pending_hitl_and_resumes_active_run_events', async () => {
    const liveSummary = makeSummary({
      thread_id: 'tid-live',
      status: 'planning',
      active_run_id: 'r-live',
      has_itinerary: false,
    })
    const liveDetail: TripDetailResponse = {
      thread_id: 'tid-live',
      parent_thread_id: null,
      title: '杭州规划中',
      destination: '杭州',
      status: 'planning',
      active_run_id: 'r-live',
      latest_run_id: 'r-live',
      pending_interrupt: null,
      messages: [{ role: 'user', content: '帮我规划杭州三日游' }],
      itinerary: null,
      created_at: 1700000000,
      updated_at: 1700000050,
    }

    vi.mocked(apiClient.listTrips).mockResolvedValueOnce({
      items: [liveSummary],
      total: 1,
    })
    vi.mocked(apiClient.getTripDetail).mockResolvedValueOnce(liveDetail)

    const liveItinerary = makeItinerary('杭州', '北京')
    let snapshotMessagesBeforeReplay: string[] = []
    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })

    vi.mocked(sseClient.streamReplayEvents).mockImplementationOnce(
      async (_tid, _rid, _afterSeq, handlers) => {
        // 断言进入补拉时已有快照消息被回显
        snapshotMessagesBeforeReplay = ws.messages.value.map((m) => m.content)
        handlers.onEvent({
          type: 'node_update',
          seq: 1,
          run_id: 'r-live',
          thread_id: 'tid-live',
          node: 'weather',
          worker_id: 'w1',
          status: 'completed',
          summary: '晴朗适合出行',
        })
        handlers.onEvent({
          type: 'itinerary_updated',
          seq: 2,
          run_id: 'r-live',
          thread_id: 'tid-live',
          itinerary: liveItinerary,
        })
        handlers.onEvent({
          type: 'token_delta',
          seq: 3,
          run_id: 'r-live',
          thread_id: 'tid-live',
          delta: '行程已生成。',
        })
        handlers.onEvent({
          type: 'trace_completed',
          seq: 4,
          run_id: 'r-live',
          thread_id: 'tid-live',
          status: 'completed',
          trace: {
            run_id: 'r-live',
            thread_id: 'tid-live',
            total_elapsed_ms: 1200,
            llm_calls: 2,
            prompt_tokens: 100,
            completion_tokens: 50,
            total_tokens: 150,
            worker_wall_ms: 400,
            worker_sum_ms: 600,
            parallel_speedup: 1.5,
            cache_hits_delta: 1,
            cache_misses_delta: 0,
            cache_hit_rate: 1,
            map_api_calls: 3,
            repair_rounds: 0,
            data_sources: {},
            spans: [],
          },
        })
      },
    )

    await ws.bootstrap()

    expect(snapshotMessagesBeforeReplay).toEqual(['帮我规划杭州三日游'])
    expect(sseClient.streamReplayEvents).toHaveBeenCalledWith(
      'tid-live',
      'r-live',
      0,
      expect.objectContaining({ onEvent: expect.any(Function) }),
    )
    expect(ws.activeThreadId.value).toBe('tid-live')
    expect(ws.activeRunId.value).toBeNull()
    expect(ws.lastSeq.value).toBe(4)
    expect(ws.itinerary.value?.request.destination).toBe('杭州')
    expect(ws.latestTrace.value?.run_id).toBe('r-live')
    expect(ws.messages.value.map((m) => m.role)).toEqual(['user', 'assistant'])
    expect(ws.isStreaming.value).toBe(false)

    // Case B: waiting_hitl 且 active_run_id = null 时精确还原 pendingInterrupt(hitl1)
    const hitlDetail: TripDetailResponse = {
      thread_id: 'tid-hitl',
      parent_thread_id: null,
      title: '目的地确认',
      destination: null,
      status: 'waiting_hitl',
      active_run_id: null,
      latest_run_id: 'r-old',
      pending_interrupt: {
        interrupt_type: 'hitl1',
        payload: {
          destinations: [
            {
              city: '苏州',
              reason: '园林山水',
              best_window: null,
              estimated_budget_cny: 2500,
              highlights: ['拙政园'],
            },
          ],
          date_windows: [],
          suggested_origin_city: '上海',
          prompt_message: '请选择目的地与日期',
        },
        validation_errors: [],
      },
      messages: [{ role: 'user', content: '周末去哪玩' }],
      itinerary: null,
      created_at: 1700000100,
      updated_at: 1700000200,
    }
    vi.mocked(apiClient.getTripDetail).mockResolvedValueOnce(hitlDetail)
    vi.mocked(sseClient.streamReplayEvents).mockClear()

    await ws.selectTrip('tid-hitl')

    expect(sseClient.streamReplayEvents).not.toHaveBeenCalled()
    expect(ws.activeThreadId.value).toBe('tid-hitl')
    expect(ws.activeRunId.value).toBeNull()
    expect(ws.isStreaming.value).toBe(false)
    expect(ws.pendingInterrupt.value?.interrupt_type).toBe('hitl1')
  })

  it('test_send_message_handles_stream_disconnect_and_auto_replays_after_seq', async () => {
    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })

    vi.mocked(sseClient.streamChat).mockImplementationOnce(async (_req, handlers) => {
      handlers.onHeaders?.({ threadId: 'thr-net', runId: 'run-net' })
      handlers.onEvent({
        type: 'run_started',
        seq: 1,
        run_id: 'run-net',
        thread_id: 'thr-net',
        parent_thread_id: null,
      })
      handlers.onEvent({
        type: 'node_update',
        seq: 2,
        run_id: 'run-net',
        thread_id: 'thr-net',
        node: 'poi_search',
        worker_id: 'w-poi',
        status: 'running',
        summary: '检索西湖景区',
      })
      throw new TypeError('network connection dropped')
    })

    vi.mocked(sseClient.streamReplayEvents).mockImplementationOnce(
      async (_tid, _rid, _afterSeq, handlers) => {
        handlers.onEvent({
          type: 'node_update',
          seq: 3,
          run_id: 'run-net',
          thread_id: 'thr-net',
          node: 'poi_search',
          worker_id: 'w-poi',
          status: 'completed',
          summary: '已命中 12 个 POI',
        })
        handlers.onEvent({
          type: 'hitl_interrupt',
          seq: 4,
          run_id: 'run-net',
          thread_id: 'thr-net',
          interrupt_type: 'hitl2',
          payload: {
            pois: [],
            hotels: [],
            default_hotel_id: null,
            dietary_options: [],
            validation_errors: [],
          },
          validation_errors: [],
        })
      },
    )

    await ws.sendMessage('规划杭州三日游')

    expect(sseClient.streamReplayEvents).toHaveBeenCalledTimes(1)
    expect(sseClient.streamReplayEvents).toHaveBeenCalledWith(
      'thr-net',
      'run-net',
      2,
      expect.objectContaining({ onEvent: expect.any(Function) }),
    )
    expect(ws.lastSeq.value).toBe(4)
    expect(ws.nodeUpdates.value).toHaveLength(1)
    expect(ws.nodeUpdates.value[0].status).toBe('completed')
    expect(ws.pendingInterrupt.value?.interrupt_type).toBe('hitl2')
    expect(ws.streamError.value).toBeNull()
    expect(ws.isStreaming.value).toBe(false)
  })

  it('test_restart_trip_switches_active_thread_and_preserves_parent_in_history', async () => {
    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })

    let capturedRunIdDuringR2NodeUpdate: string | null = null
    vi.mocked(sseClient.streamChat).mockImplementationOnce(async (_req, handlers) => {
      handlers.onHeaders?.({ threadId: 'T1', runId: 'R1' })
      handlers.onEvent({
        type: 'run_started',
        seq: 1,
        run_id: 'R1',
        thread_id: 'T1',
        parent_thread_id: null,
      })
      // 同一流中收到 restart_trip 派生的子线程 run_started
      handlers.onEvent({
        type: 'run_started',
        seq: 1,
        run_id: 'R2',
        thread_id: 'T2',
        parent_thread_id: 'T1',
      })
      handlers.onEvent({
        type: 'node_update',
        seq: 2,
        run_id: 'R2',
        thread_id: 'T2',
        node: 'intent',
        worker_id: null,
        status: 'completed',
        summary: '识别新旅程需求',
      })
      capturedRunIdDuringR2NodeUpdate = ws.activeRunId.value
      handlers.onEvent({
        type: 'hitl_interrupt',
        seq: 3,
        run_id: 'R2',
        thread_id: 'T2',
        interrupt_type: 'hitl1',
        payload: {
          destinations: [],
          date_windows: [],
          suggested_origin_city: '上海',
          prompt_message: '请确认新行程',
        },
        validation_errors: [],
      })
    })

    const t1Summary = makeSummary({ thread_id: 'T1', title: '杭州旧行程' })
    const t2Summary = makeSummary({
      thread_id: 'T2',
      parent_thread_id: 'T1',
      title: '苏州新行程',
      destination: '苏州',
      status: 'waiting_hitl',
      has_itinerary: false,
    })

    vi.mocked(apiClient.listTrips).mockResolvedValue({
      items: [t2Summary, t1Summary],
      total: 2,
    })

    await ws.sendMessage('我想改去苏州玩三天')

    expect(ws.activeThreadId.value).toBe('T2')
    expect(capturedRunIdDuringR2NodeUpdate).toBe('R2')
    expect(ws.lastSeq.value).toBe(3)
    expect(ws.pendingInterrupt.value?.interrupt_type).toBe('hitl1')

    const suzhouItinerary = makeItinerary('苏州', '上海')
    vi.mocked(sseClient.streamResume).mockImplementationOnce(async (_tid, _payload, handlers) => {
      handlers.onHeaders?.({ threadId: 'T2', runId: 'R3' })
      handlers.onEvent({
        type: 'run_started',
        seq: 1,
        run_id: 'R3',
        thread_id: 'T2',
        parent_thread_id: 'T1',
      })
      handlers.onEvent({
        type: 'itinerary_updated',
        seq: 2,
        run_id: 'R3',
        thread_id: 'T2',
        itinerary: suzhouItinerary,
      })
      handlers.onEvent({
        type: 'trace_completed',
        seq: 3,
        run_id: 'R3',
        thread_id: 'T2',
        status: 'completed',
        trace: {
          run_id: 'R3',
          thread_id: 'T2',
          total_elapsed_ms: 800,
          llm_calls: 1,
          prompt_tokens: 50,
          completion_tokens: 30,
          total_tokens: 80,
          worker_wall_ms: 300,
          worker_sum_ms: 300,
          parallel_speedup: 1,
          cache_hits_delta: 0,
          cache_misses_delta: 1,
          cache_hit_rate: 0,
          map_api_calls: 2,
          repair_rounds: 0,
          data_sources: {},
          spans: [],
        },
      })
    })

    await ws.submitHitlResume({
      action: 'confirm',
      destination: '苏州',
      start_date: '2026-05-01',
      days: 3,
    })

    expect(sseClient.streamResume).toHaveBeenCalledWith(
      'T2',
      expect.objectContaining({ action: 'confirm', destination: '苏州' }),
      expect.any(Object),
    )
    expect(ws.activeThreadId.value).toBe('T2')
    expect(ws.itinerary.value?.request.destination).toBe('苏州')
    expect(ws.trips.value.map((t) => t.thread_id)).toEqual(expect.arrayContaining(['T1', 'T2']))
  })

  it('test_409_or_403_api_error_resets_streaming_state_without_stuck_loading', async () => {
    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })

    vi.mocked(sseClient.streamChat).mockRejectedValueOnce(
      new ApiError(
        409,
        'RUN_IN_PROGRESS',
        'A planning run is already active for this trip',
        'active_run_id r-conflict',
      ),
    )

    await ws.sendMessage('再生成一次')

    expect(ws.isStreaming.value).toBe(false)
    expect(ws.isCancelling.value).toBe(false)
    expect(ws.streamError.value).toBeTruthy()
    expect(ws.streamError.value).toMatch(/正在执行|进行中|冲突/)
    expect(sseClient.streamReplayEvents).not.toHaveBeenCalled()

    vi.mocked(sseClient.streamChat).mockRejectedValueOnce(
      new ApiError(403, 'FORBIDDEN', 'Trip access denied', 'owner mismatch'),
    )

    await ws.sendMessage('越权访问')

    expect(ws.isStreaming.value).toBe(false)
    expect(ws.streamError.value).toMatch(/无权|权限|校验/)
    expect(sseClient.streamReplayEvents).not.toHaveBeenCalled()
  })

  it('test_stop_current_run_calls_backend_cancel_endpoint', async () => {
    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })

    let resolveStream!: () => void
    const streamStartedPromise = new Promise<void>((resolve) => {
      resolveStream = resolve
    })

    vi.mocked(sseClient.streamChat).mockImplementationOnce(async (_req, handlers) => {
      handlers.onHeaders?.({ threadId: 'thr-cancel', runId: 'run-cancel' })
      handlers.onEvent({
        type: 'run_started',
        seq: 1,
        run_id: 'run-cancel',
        thread_id: 'thr-cancel',
        parent_thread_id: null,
      })
      resolveStream()

      await new Promise<void>((resolve) => {
        if (handlers.signal?.aborted) {
          resolve()
          return
        }
        handlers.signal?.addEventListener('abort', () => resolve(), { once: true })
      })
    })

    vi.mocked(apiClient.cancelRun).mockResolvedValueOnce({
      thread_id: 'thr-cancel',
      run_id: 'run-cancel',
      status: 'cancelled',
      cancelled: true,
    } satisfies CancelRunResponse)

    const chatPromise = ws.sendMessage('规划北京五日游')
    await streamStartedPromise

    expect(ws.isStreaming.value).toBe(true)
    expect(ws.activeThreadId.value).toBe('thr-cancel')
    expect(ws.activeRunId.value).toBe('run-cancel')

    await ws.stopCurrentRun()
    await chatPromise

    expect(apiClient.cancelRun).toHaveBeenCalledWith('thr-cancel', 'run-cancel')
    expect(ws.isStreaming.value).toBe(false)
    expect(ws.isCancelling.value).toBe(false)
    expect(ws.activeRunId.value).toBeNull()
  })

  it('test_patch_origin_and_delete_active_or_inactive_trip', async () => {
    const tripA = makeSummary({ thread_id: 'trip-a', title: '杭州A' })
    const tripB = makeSummary({ thread_id: 'trip-b', title: '南京B' })
    const initialItinerary = makeItinerary('杭州', '北京')

    vi.mocked(apiClient.listTrips).mockResolvedValueOnce({
      items: [tripA, tripB],
      total: 2,
    })
    vi.mocked(apiClient.getTripDetail).mockResolvedValueOnce({
      thread_id: 'trip-a',
      parent_thread_id: null,
      title: '杭州A',
      destination: '杭州',
      status: 'completed',
      active_run_id: null,
      latest_run_id: 'run-a',
      pending_interrupt: null,
      messages: [{ role: 'user', content: '杭州A' }],
      itinerary: initialItinerary,
      created_at: 1700000000,
      updated_at: 1700000100,
    })

    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })
    await ws.bootstrap()

    const updatedItinerary = makeItinerary('杭州', '上海')
    vi.mocked(apiClient.updateTripOrigin).mockResolvedValueOnce({
      thread_id: 'trip-a',
      origin_city: '上海',
      logistics: updatedItinerary.logistics!,
      itinerary: updatedItinerary,
    } satisfies UpdateOriginResponse)

    await ws.patchOriginCity('上海', true)

    expect(apiClient.updateTripOrigin).toHaveBeenCalledWith('trip-a', {
      origin_city: '上海',
      save_to_preferences: true,
    })
    expect(ws.itinerary.value?.request.origin_city).toBe('上海')
    expect(ws.itinerary.value?.logistics?.origin_city).toBe('上海')
    expect(ws.preferences.value?.origin_city).toBe('上海')

    // 删除非激活行程 trip-b：当前画布保留
    vi.mocked(apiClient.deleteTrip).mockResolvedValueOnce({
      deleted: true,
      thread_id: 'trip-b',
    } satisfies DeleteTripResponse)

    await ws.removeTrip('trip-b')

    expect(apiClient.deleteTrip).toHaveBeenCalledWith('trip-b')
    expect(ws.trips.value.map((t) => t.thread_id)).toEqual(['trip-a'])
    expect(ws.activeThreadId.value).toBe('trip-a')
    expect(ws.itinerary.value).not.toBeNull()

    // 删除激活行程 trip-a：清空当前画布并选中安全空态
    vi.mocked(apiClient.deleteTrip).mockResolvedValueOnce({
      deleted: true,
      thread_id: 'trip-a',
    } satisfies DeleteTripResponse)

    await ws.removeTrip('trip-a')

    expect(apiClient.deleteTrip).toHaveBeenCalledWith('trip-a')
    expect(ws.trips.value).toEqual([])
    expect(ws.activeThreadId.value).toBeNull()
    expect(ws.itinerary.value).toBeNull()
    expect(ws.messages.value).toEqual([])
    expect(ws.pendingInterrupt.value).toBeNull()
  })

  it('test_stop_current_run_concurrency_and_failed_cancel_does_not_clobber_newer_session', async () => {
    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })

    let resolveFirstStream!: () => void
    let releaseFirstStream!: () => void
    const firstStarted = new Promise<void>((r) => {
      resolveFirstStream = r
    })
    const firstStreamHold = new Promise<void>((r) => {
      releaseFirstStream = r
    })

    vi.mocked(sseClient.streamChat).mockImplementationOnce(async (_req, handlers) => {
      handlers.onHeaders?.({ threadId: 'T-old', runId: 'R-old' })
      handlers.onEvent({
        type: 'run_started',
        seq: 1,
        run_id: 'R-old',
        thread_id: 'T-old',
        parent_thread_id: null,
      })
      resolveFirstStream()
      await firstStreamHold
    })

    let resolveCancel!: (val: CancelRunResponse) => void
    let rejectCancel!: (err: unknown) => void
    vi.mocked(apiClient.cancelRun).mockImplementationOnce(
      () =>
        new Promise<CancelRunResponse>((resolve, reject) => {
          resolveCancel = resolve
          rejectCancel = reject
        }),
    )

    const p1 = ws.sendMessage('第一次请求')
    await firstStarted

    // 并发重入：第二次 stopCurrentRun 不应重复触发 cancelRun
    const stop1 = ws.stopCurrentRun()
    const stop2 = ws.stopCurrentRun()
    expect(apiClient.cancelRun).toHaveBeenCalledTimes(1)

    // 先验证 cancelRun 失败回滚：500 错误应恢复 stopRequested 并允许后续正常推进，且不撕裂状态
    rejectCancel(new ApiError(500, 'INTERNAL_ERROR', 'cancel failed'))
    await Promise.all([stop1, stop2])
    expect(ws.isCancelling.value).toBe(false)
    expect(ws.streamError.value).toContain('500')

    // 再次发起取消，但在 cancelRun 返回前切换到全新会话并启动新流
    let resolveNewStream!: () => void
    const newStreamHold = new Promise<void>((r) => {
      resolveNewStream = r
    })
    vi.mocked(apiClient.cancelRun).mockImplementationOnce(
      () =>
        new Promise<CancelRunResponse>((resolve) => {
          resolveCancel = resolve
        }),
    )

    const stop3 = ws.stopCurrentRun()
    // 结束旧流并立即切换为新会话，模拟旧 cancelRun 慢返回
    releaseFirstStream()
    await p1

    await ws.startNewTripSession()
    vi.mocked(sseClient.streamChat).mockImplementationOnce(async (_req, handlers) => {
      handlers.onHeaders?.({ threadId: 'T-new', runId: 'R-new' })
      handlers.onEvent({
        type: 'run_started',
        seq: 1,
        run_id: 'R-new',
        thread_id: 'T-new',
        parent_thread_id: null,
      })
      await newStreamHold
    })
    const p2 = ws.sendMessage('全新规划')

    // 旧 cancelRun 此时返回，绝不能覆盖 T-new / R-new 的状态
    resolveCancel({
      thread_id: 'T-old',
      run_id: 'R-old',
      status: 'cancelled',
      cancelled: true,
    })
    await stop3

    expect(ws.activeThreadId.value).toBe('T-new')
    expect(ws.activeRunId.value).toBe('R-new')
    expect(ws.isStreaming.value).toBe(true)

    resolveNewStream()
    await p2
  })

  it('test_select_trip_race_and_bootstrap_does_not_hijack_active_send_message', async () => {
    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })

    // 1. rapid selectTrip('A') -> selectTrip('B'): 慢响应 A 绝不能覆盖 B
    let resolveDetailA!: (val: TripDetailResponse) => void
    vi.mocked(apiClient.getTripDetail).mockImplementationOnce(
      () =>
        new Promise<TripDetailResponse>((resolve) => {
          resolveDetailA = resolve
        }),
    )
    vi.mocked(apiClient.getTripDetail).mockResolvedValueOnce({
      thread_id: 'trip-B',
      parent_thread_id: null,
      title: '成都B',
      destination: '成都',
      status: 'completed',
      active_run_id: null,
      latest_run_id: 'run-B',
      pending_interrupt: null,
      messages: [{ role: 'user', content: '去成都' }],
      itinerary: makeItinerary('成都', '北京'),
      created_at: 1700000000,
      updated_at: 1700000100,
    })

    const selectA = ws.selectTrip('trip-A')
    const selectB = ws.selectTrip('trip-B')
    await selectB

    expect(ws.activeThreadId.value).toBe('trip-B')
    expect(ws.itinerary.value?.request.destination).toBe('成都')

    resolveDetailA({
      thread_id: 'trip-A',
      parent_thread_id: null,
      title: '西安A',
      destination: '西安',
      status: 'completed',
      active_run_id: null,
      latest_run_id: 'run-A',
      pending_interrupt: null,
      messages: [{ role: 'user', content: '去西安' }],
      itinerary: makeItinerary('西安', '北京'),
      created_at: 1700000000,
      updated_at: 1700000100,
    })
    await selectA

    expect(ws.activeThreadId.value).toBe('trip-B')
    expect(ws.itinerary.value?.request.destination).toBe('成都')

    // 2. bootstrap 不得劫持正在进行的 sendMessage
    const ws2 = useTripWorkspace({ retryBaseDelayMs: 0 })
    let resolveTrips!: (val: TripListResponse) => void
    vi.mocked(apiClient.listTrips).mockImplementationOnce(
      () =>
        new Promise<TripListResponse>((resolve) => {
          resolveTrips = resolve
        }),
    )
    let resolveSend!: () => void
    vi.mocked(sseClient.streamChat).mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          resolveSend = resolve
        }),
    )

    const bootPromise = ws2.bootstrap()
    const sendPromise = ws2.sendMessage('新发起的提问')

    resolveTrips({
      items: [makeSummary({ thread_id: 'old-trip', title: '旧行程' })],
      total: 1,
    })
    await bootPromise

    expect(ws2.messages.value).toEqual([{ role: 'user', content: '新发起的提问' }])
    expect(ws2.activeThreadId.value).toBeNull()
    expect(ws2.isStreaming.value).toBe(true)

    resolveSend()
    await sendPromise
  })

  it('test_clean_eof_without_terminal_event_triggers_replay_and_reconciles', async () => {
    const ws = useTripWorkspace({ retryBaseDelayMs: 0, maxReconnectAttempts: 2 })

    // streamChat 收到 run_started 后正常 resolve（无抛错），但未收到终结事件
    vi.mocked(sseClient.streamChat).mockImplementationOnce(async (_req, handlers) => {
      handlers.onHeaders?.({ threadId: 'thr-eof', runId: 'run-eof' })
      handlers.onEvent({
        type: 'run_started',
        seq: 1,
        run_id: 'run-eof',
        thread_id: 'thr-eof',
        parent_thread_id: null,
      })
      handlers.onEvent({
        type: 'token_delta',
        seq: 2,
        run_id: 'run-eof',
        thread_id: 'thr-eof',
        delta: '第一段',
      })
    })

    // 第一次 replay 也正常 resolve 但仍无终结事件；第二次 replay 返回 trace_completed
    vi.mocked(sseClient.streamReplayEvents)
      .mockImplementationOnce(async (_tid, _rid, _after, handlers) => {
        handlers.onEvent({
          type: 'token_delta',
          seq: 3,
          run_id: 'run-eof',
          thread_id: 'thr-eof',
          delta: '第二段',
        })
      })
      .mockImplementationOnce(async (_tid, _rid, _after, handlers) => {
        handlers.onEvent({
          type: 'trace_completed',
          seq: 4,
          run_id: 'run-eof',
          thread_id: 'thr-eof',
          status: 'completed',
          trace: {
            run_id: 'run-eof',
            thread_id: 'thr-eof',
            total_elapsed_ms: 500,
            llm_calls: 1,
            prompt_tokens: 10,
            completion_tokens: 10,
            total_tokens: 20,
            worker_wall_ms: 100,
            worker_sum_ms: 100,
            parallel_speedup: 1,
            cache_hits_delta: 0,
            cache_misses_delta: 0,
            cache_hit_rate: 0,
            map_api_calls: 0,
            repair_rounds: 0,
            data_sources: {},
            spans: [],
          },
        })
      })

    await ws.sendMessage('测试无异常 EOF 自动续传')

    expect(sseClient.streamReplayEvents).toHaveBeenCalledTimes(2)
    expect(ws.lastSeq.value).toBe(4)
    expect(ws.messages.value.find((m) => m.role === 'assistant')?.content).toBe('第一段第二段')
    expect(ws.isStreaming.value).toBe(false)
    expect(ws.activeRunId.value).toBeNull()
  })

  it('test_restart_trip_clears_previous_thread_itinerary_and_traces', async () => {
    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })

    vi.mocked(apiClient.getTripDetail).mockResolvedValueOnce({
      thread_id: 'T1',
      parent_thread_id: null,
      title: '杭州旧行程',
      destination: '杭州',
      status: 'completed',
      active_run_id: null,
      latest_run_id: 'R1',
      pending_interrupt: null,
      messages: [{ role: 'user', content: '杭州三日游' }],
      itinerary: makeItinerary('杭州', '北京'),
      created_at: 1700000000,
      updated_at: 1700000100,
    })
    vi.mocked(apiClient.getTripTraces).mockResolvedValueOnce({
      thread_id: 'T1',
      traces: [
        {
          run_id: 'R1',
          thread_id: 'T1',
          user_id: 'u1',
          status: 'completed',
          total_elapsed_ms: 1000,
          total_tokens: 100,
          trace_payload: {},
          created_at: 1700000100,
        },
      ],
      baseline_comparison: [
        {
          baseline_name: 'greedy',
          total_transit_min: 100,
          avg_transit_per_stop_min: 20,
          violation_count: 1,
          grounded_rate: 0.9,
        },
      ],
      itinerary_metrics: null,
    })

    await ws.selectTrip('T1')
    ws.selectDay(2)
    ws.focusPoi('poi-1', 2)
    expect(ws.itinerary.value?.request.destination).toBe('杭州')
    expect(ws.tracesHistory.value).toHaveLength(1)
    expect(ws.baselineComparison.value).toHaveLength(1)

    vi.mocked(sseClient.streamChat).mockImplementationOnce(async (_req, handlers) => {
      handlers.onHeaders?.({ threadId: 'T1', runId: 'R-restart' })
      handlers.onEvent({
        type: 'run_started',
        seq: 1,
        run_id: 'R-restart',
        thread_id: 'T1',
        parent_thread_id: null,
      })
      handlers.onEvent({
        type: 'run_started',
        seq: 1,
        run_id: 'R2',
        thread_id: 'T2',
        parent_thread_id: 'T1',
      })
      handlers.onEvent({
        type: 'hitl_interrupt',
        seq: 2,
        run_id: 'R2',
        thread_id: 'T2',
        interrupt_type: 'hitl1',
        payload: {
          destinations: [],
          date_windows: [],
          suggested_origin_city: null,
          prompt_message: '确认重启后目的地',
        },
        validation_errors: [],
      })
    })

    await ws.sendMessage('换成去云南七日游')

    expect(ws.activeThreadId.value).toBe('T2')
    expect(ws.itinerary.value).toBeNull()
    expect(ws.tracesHistory.value).toEqual([])
    expect(ws.baselineComparison.value).toEqual([])
    expect(ws.selectedDayIndex.value).toBe(1)
    expect(ws.selectedPoiId.value).toBeNull()
  })

  it('test_422_and_409_preserve_pending_interrupt_and_active_run_id', async () => {
    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })

    vi.mocked(apiClient.getTripDetail).mockResolvedValueOnce({
      thread_id: 'thr-hitl',
      parent_thread_id: null,
      title: '等待确认',
      destination: '杭州',
      status: 'waiting_hitl',
      active_run_id: null,
      latest_run_id: 'run-prev',
      pending_interrupt: {
        interrupt_type: 'hitl1',
        payload: {
          destinations: [],
          date_windows: [],
          suggested_origin_city: '北京',
          prompt_message: '请确认出行日期',
        },
        validation_errors: [],
      },
      messages: [{ role: 'user', content: '杭州旅游' }],
      itinerary: null,
      created_at: 1700000000,
      updated_at: 1700000100,
    })

    await ws.selectTrip('thr-hitl')
    expect(ws.pendingInterrupt.value?.interrupt_type).toBe('hitl1')

    // 422 校验失败时必须保留 pendingInterrupt 供用户修改重试
    vi.mocked(sseClient.streamResume).mockRejectedValueOnce(
      new ApiError(422, 'VALIDATION_ERROR', 'days must be >= 1', 'body.days: must be >= 1'),
    )
    await ws.submitHitlResume({ action: 'confirm', days: 0 })

    expect(ws.pendingInterrupt.value?.interrupt_type).toBe('hitl1')
    expect(ws.streamError.value).toContain('参数有误')
    expect(ws.isStreaming.value).toBe(false)

    // 409 RUN_IN_PROGRESS 发生时，若当前已有 activeRunId，不得将其误清为 null
    vi.mocked(sseClient.streamChat).mockImplementationOnce(async (_req, handlers) => {
      handlers.onHeaders?.({ threadId: 'thr-live', runId: 'run-live' })
      handlers.onEvent({
        type: 'run_started',
        seq: 1,
        run_id: 'run-live',
        thread_id: 'thr-live',
        parent_thread_id: null,
      })
      // 模拟无终结事件流中断前先切回可发送或直接在已有 activeRunId 时报 409
      throw new ApiError(409, 'RUN_IN_PROGRESS', 'Run already active')
    })

    await ws.startNewTripSession()
    await ws.sendMessage('并发冲突测试')

    expect(ws.activeRunId.value).toBe('run-live')
    expect(ws.isStreaming.value).toBe(false)
    expect(ws.streamError.value).toMatch(/正在执行|进行中|冲突/)
  })

  it('test_duplicate_seq_ignored_within_same_run_and_patch_origin_ignores_stale_trip', async () => {
    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })

    vi.mocked(sseClient.streamChat).mockImplementationOnce(async (_req, handlers) => {
      handlers.onHeaders?.({ threadId: 'thr-dedup', runId: 'run-dedup' })
      handlers.onEvent({
        type: 'run_started',
        seq: 1,
        run_id: 'run-dedup',
        thread_id: 'thr-dedup',
        parent_thread_id: null,
      })
      handlers.onEvent({
        type: 'token_delta',
        seq: 2,
        run_id: 'run-dedup',
        thread_id: 'thr-dedup',
        delta: '你好',
      })
      throw new TypeError('socket closed')
    })

    // 回放时故意重复推送 seq=1(run_started) 和 seq=2(token_delta)，随后才是 seq=3
    vi.mocked(sseClient.streamReplayEvents).mockImplementationOnce(
      async (_tid, _rid, _after, handlers) => {
        handlers.onEvent({
          type: 'run_started',
          seq: 1,
          run_id: 'run-dedup',
          thread_id: 'thr-dedup',
          parent_thread_id: null,
        })
        handlers.onEvent({
          type: 'token_delta',
          seq: 2,
          run_id: 'run-dedup',
          thread_id: 'thr-dedup',
          delta: '你好',
        })
        handlers.onEvent({
          type: 'heartbeat',
          seq: null,
          run_id: 'run-dedup',
          thread_id: 'thr-dedup',
          ts: 1700009999,
        })
        handlers.onEvent({
          type: 'token_delta',
          seq: 3,
          run_id: 'run-dedup',
          thread_id: 'thr-dedup',
          delta: '世界',
        })
        handlers.onEvent({
          type: 'trace_completed',
          seq: 4,
          run_id: 'run-dedup',
          thread_id: 'thr-dedup',
          status: 'completed',
          trace: {
            run_id: 'run-dedup',
            thread_id: 'thr-dedup',
            total_elapsed_ms: 200,
            llm_calls: 1,
            prompt_tokens: 10,
            completion_tokens: 10,
            total_tokens: 20,
            worker_wall_ms: 50,
            worker_sum_ms: 50,
            parallel_speedup: 1,
            cache_hits_delta: 0,
            cache_misses_delta: 0,
            cache_hit_rate: 0,
            map_api_calls: 0,
            repair_rounds: 0,
            data_sources: {},
            spans: [],
          },
        })
      },
    )

    await ws.sendMessage('去重测试')

    expect(ws.lastSeq.value).toBe(4)
    expect(ws.lastHeartbeatAt.value).toBe(1700009999)
    expect(ws.messages.value.find((m) => m.role === 'assistant')?.content).toBe('你好世界')

    // patchOriginCity 竞态守卫：修改 A 的出发地期间切到 B，A 的迟到响应不能污染 B 的行程
    vi.mocked(apiClient.getTripDetail)
      .mockResolvedValueOnce({
        thread_id: 'trip-1',
        parent_thread_id: null,
        title: 'Trip 1',
        destination: '杭州',
        status: 'completed',
        active_run_id: null,
        latest_run_id: null,
        pending_interrupt: null,
        messages: [],
        itinerary: makeItinerary('杭州', '北京'),
        created_at: 1700000000,
        updated_at: 1700000100,
      })
      .mockResolvedValueOnce({
        thread_id: 'trip-2',
        parent_thread_id: null,
        title: 'Trip 2',
        destination: '成都',
        status: 'completed',
        active_run_id: null,
        latest_run_id: null,
        pending_interrupt: null,
        messages: [],
        itinerary: makeItinerary('成都', '深圳'),
        created_at: 1700000000,
        updated_at: 1700000100,
      })

    await ws.selectTrip('trip-1')

    let resolveOriginPatch!: (val: UpdateOriginResponse) => void
    vi.mocked(apiClient.updateTripOrigin).mockImplementationOnce(
      () =>
        new Promise<UpdateOriginResponse>((resolve) => {
          resolveOriginPatch = resolve
        }),
    )

    const patchPromise = ws.patchOriginCity('广州', false)
    await ws.selectTrip('trip-2')

    const staleTrip1Itinerary = makeItinerary('杭州', '广州')
    resolveOriginPatch({
      thread_id: 'trip-1',
      origin_city: '广州',
      logistics: staleTrip1Itinerary.logistics!,
      itinerary: staleTrip1Itinerary,
    })
    await patchPromise

    expect(ws.activeThreadId.value).toBe('trip-2')
    expect(ws.itinerary.value?.request.destination).toBe('成都')
    expect(ws.itinerary.value?.request.origin_city).toBe('深圳')
  })

  it('test_error_event_after_token_delta_clears_streaming_text_and_resets_streaming_flag', async () => {
    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })

    vi.mocked(sseClient.streamChat).mockImplementationOnce(async (_req, handlers) => {
      handlers.onHeaders?.({ threadId: 'thr-err', runId: 'run-err' })
      handlers.onEvent({
        type: 'run_started',
        seq: 1,
        run_id: 'run-err',
        thread_id: 'thr-err',
        parent_thread_id: null,
      })
      handlers.onEvent({
        type: 'token_delta',
        seq: 2,
        run_id: 'run-err',
        thread_id: 'thr-err',
        delta: '部分生成的攻略内容...',
      })
      expect(ws.streamingText.value).toBe('部分生成的攻略内容...')
      handlers.onEvent({
        type: 'error',
        seq: 3,
        run_id: 'run-err',
        thread_id: 'thr-err',
        code: 'LLM_TIMEOUT',
        message: '上游模型响应超时',
        recoverable: false,
      })
    })

    await ws.sendMessage('测试异常中断清空流式文本')

    expect(ws.isStreaming.value).toBe(false)
    expect(ws.streamingText.value).toBe('')
    expect(ws.streamError.value).toBe('上游模型响应超时')

    // 非正常 EOF（无 thread_id/run_id 无法续传）同样清空残留 streamingText
    vi.mocked(sseClient.streamChat).mockImplementationOnce(async (_req, handlers) => {
      handlers.onEvent({
        type: 'token_delta',
        seq: 1,
        run_id: 'run-abrupt',
        thread_id: 'thr-err',
        delta: '半截文本',
      })
    })
    await ws.startNewTripSession()
    await ws.sendMessage('测试无终结提前断开')
    expect(ws.isStreaming.value).toBe(false)
    expect(ws.streamingText.value).toBe('')

    // 同时验证 itinerary_updated 保留 selectedDayIndex === 0 并清理已不存在的 selectedPoiId
    ws.selectDay(0)
    ws.focusPoi('stale-poi-999')
    ws._handleSseEvent({
      type: 'itinerary_updated',
      seq: 1,
      run_id: 'run-it',
      thread_id: 'thr-err',
      itinerary: makeItinerary('杭州', '上海'),
    })
    expect(ws.selectedDayIndex.value).toBe(0)
    expect(ws.selectedPoiId.value).toBeNull()
  })

  it('test_bug017_restart_trip_clears_old_city_messages_and_failed_send_rolls_back_bubble', async () => {
    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })

    // 1. 先产生旧城市会话记录
    vi.mocked(sseClient.streamChat).mockImplementationOnce(async (_req, handlers) => {
      handlers.onEvent({
        type: 'run_started',
        seq: 1,
        run_id: 'r-hz',
        thread_id: 'T-HZ',
        parent_thread_id: null,
      })
      handlers.onEvent({
        type: 'token_delta',
        seq: 2,
        run_id: 'r-hz',
        thread_id: 'T-HZ',
        delta: '杭州旧方案',
      })
      handlers.onEvent({
        type: 'trace_completed',
        seq: 3,
        run_id: 'r-hz',
        thread_id: 'T-HZ',
        status: 'completed',
        trace: {
          run_id: 'r-hz',
          thread_id: 'T-HZ',
          total_elapsed_ms: 100,
          llm_calls: 1,
          prompt_tokens: 10,
          completion_tokens: 10,
          total_tokens: 20,
          worker_wall_ms: 0,
          worker_sum_ms: 0,
          parallel_speedup: 1,
          cache_hits_delta: 0,
          cache_misses_delta: 0,
          cache_hit_rate: 0,
          map_api_calls: 0,
          repair_rounds: 0,
          data_sources: {},
          spans: [],
        },
      })
    })
    await ws.sendMessage('杭州 3 天游')
    expect(ws.messages.value).toHaveLength(2)

    // 2. restart_trip 切换到子线程 T-CD：清空旧杭州对话，只保留本次重开的用户消息和成都回复
    vi.mocked(sseClient.streamChat).mockImplementationOnce(async (_req, handlers) => {
      handlers.onEvent({
        type: 'run_started',
        seq: 1,
        run_id: 'r-cd',
        thread_id: 'T-CD',
        parent_thread_id: 'T-HZ',
      })
      handlers.onEvent({
        type: 'token_delta',
        seq: 2,
        run_id: 'r-cd',
        thread_id: 'T-CD',
        delta: '成都新方案',
      })
      handlers.onEvent({
        type: 'trace_completed',
        seq: 3,
        run_id: 'r-cd',
        thread_id: 'T-CD',
        status: 'completed',
        trace: {
          run_id: 'r-cd',
          thread_id: 'T-CD',
          total_elapsed_ms: 100,
          llm_calls: 1,
          prompt_tokens: 10,
          completion_tokens: 10,
          total_tokens: 20,
          worker_wall_ms: 0,
          worker_sum_ms: 0,
          parallel_speedup: 1,
          cache_hits_delta: 0,
          cache_misses_delta: 0,
          cache_hit_rate: 0,
          map_api_calls: 0,
          repair_rounds: 0,
          data_sources: {},
          spans: [],
        },
      })
    })
    await ws.sendMessage('改去成都玩 3 天')
    expect(ws.activeThreadId.value).toBe('T-CD')
    expect(ws.messages.value).toEqual([
      { role: 'user', content: '改去成都玩 3 天' },
      { role: 'assistant', content: '成都新方案' },
    ])

    // 3. sendMessage 遇到 422/网络失败时自动回滚乐观插入的用户消息气泡
    vi.mocked(sseClient.streamChat).mockRejectedValueOnce(
      new ApiError(422, 'VALIDATION_ERROR', 'message too long'),
    )
    await ws.sendMessage('超长失败消息')
    expect(ws.streamError.value).toContain('请求参数有误')
    expect(ws.messages.value).toHaveLength(2)
    expect(ws.messages.value.some((m) => m.content === '超长失败消息')).toBe(false)
  })

  it('test_multiple_quick_edits_preserve_summary_stale_across_partial_undo', async () => {
    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })
    const baseItin = makeItinerary('杭州', '北京')
    const edited1 = makeItinerary('杭州', '北京')
    edited1.summary_markdown = '旧笔录'
    const edited2 = makeItinerary('杭州', '北京')
    edited2.summary_markdown = '旧笔录'

    vi.mocked(apiClient.getTripDetail).mockResolvedValueOnce({
      thread_id: 'T-UNDO',
      parent_thread_id: null,
      title: '杭州撤销测试',
      destination: '杭州',
      status: 'completed',
      active_run_id: null,
      latest_run_id: 'R-1',
      pending_interrupt: null,
      messages: [],
      itinerary: baseItin,
      undo_count: 0,
      created_at: 1700000000,
      updated_at: 1700000100,
    })
    vi.mocked(apiClient.getTripTraces).mockResolvedValueOnce({
      thread_id: 'T-UNDO',
      traces: [],
      baseline_comparison: [],
      itinerary_metrics: null,
    })

    await ws.selectTrip('T-UNDO')
    expect(ws.summaryStale.value).toBe(false)
    expect(ws.canUndo.value).toBe(false)

    vi.mocked(apiClient.quickEditTrip)
      .mockResolvedValueOnce({
        thread_id: 'T-UNDO',
        action: 'move_stop',
        changed: true,
        summary: '第一次调整',
        affected_days: [1],
        elapsed_ms: 12,
        summary_stale: true,
        itinerary: edited1,
      })
      .mockResolvedValueOnce({
        thread_id: 'T-UNDO',
        action: 'remove_stop',
        changed: true,
        summary: '第二次调整',
        affected_days: [1],
        elapsed_ms: 15,
        summary_stale: true,
        itinerary: edited2,
      })

    await ws.applyQuickEdit({ action: 'move_stop', day_index: 1, poi_id: 'p1', direction: 'down' })
    expect(ws.summaryStale.value).toBe(true)
    await ws.applyQuickEdit({ action: 'remove_stop', day_index: 1, poi_id: 'p1' })
    expect(ws.summaryStale.value).toBe(true)
    expect(ws.undoStack.value).toHaveLength(2)

    vi.mocked(apiClient.restoreTripItinerary)
      .mockResolvedValueOnce({
        thread_id: 'T-UNDO',
        restored: true,
        itinerary: edited1,
        remaining_undo_count: 1,
      })
      .mockResolvedValueOnce({
        thread_id: 'T-UNDO',
        restored: true,
        itinerary: baseItin,
        remaining_undo_count: 0,
      })

    // 撤销第 1 次回到 edited1：笔录仍过时！
    await ws.undoLastEdit()
    expect(apiClient.restoreTripItinerary).toHaveBeenLastCalledWith('T-UNDO')
    expect(ws.summaryStale.value).toBe(true)
    expect(ws.undoStack.value).toHaveLength(1)

    // 撤销第 2 次回到 baseItin：恢复新鲜状态
    await ws.undoLastEdit()
    expect(ws.summaryStale.value).toBe(false)
    expect(ws.undoStack.value).toHaveLength(0)

    // 刷新笔录后历史栈应全部标记为 summaryStale=true
    vi.mocked(apiClient.quickEditTrip).mockResolvedValueOnce({
      thread_id: 'T-UNDO',
      action: 'move_stop',
      changed: true,
      summary: '再次调整',
      affected_days: [1],
      elapsed_ms: 10,
      summary_stale: true,
      itinerary: edited1,
    })
    vi.mocked(apiClient.refreshTripSummary).mockResolvedValueOnce({
      thread_id: 'T-UNDO',
      summary_markdown: '全新笔录',
      itinerary: { ...edited1, summary_markdown: '全新笔录' },
    })
    await ws.applyQuickEdit({ action: 'move_stop', day_index: 1, poi_id: 'p1', direction: 'down' })
    await ws.refreshSummary()
    expect(ws.summaryStale.value).toBe(false)
    vi.mocked(apiClient.restoreTripItinerary).mockResolvedValueOnce({
      thread_id: 'T-UNDO',
      restored: true,
      itinerary: baseItin,
      remaining_undo_count: 0,
    })
    await ws.undoLastEdit()
    expect(ws.summaryStale.value).toBe(true)
  })

  it('test_itinerary_updated_in_run_stays_false_for_qa_and_off_topic_replies', () => {
    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })
    const tracePayload = {
      run_id: 'r-qa',
      thread_id: 't-1',
      total_elapsed_ms: 80,
      llm_calls: 1,
      prompt_tokens: 10,
      completion_tokens: 20,
      total_tokens: 30,
      worker_wall_ms: 0,
      worker_sum_ms: 0,
      parallel_speedup: 1,
      cache_hits_delta: 0,
      cache_misses_delta: 0,
      cache_hit_rate: 0,
      map_api_calls: 0,
      repair_rounds: 0,
      data_sources: {},
      spans: [],
    }

    ws._handleSseEvent({
      type: 'run_started',
      seq: 1,
      run_id: 'r-qa',
      thread_id: 't-1',
      parent_thread_id: null,
    })
    ws._handleSseEvent({
      type: 'token_delta',
      seq: 2,
      run_id: 'r-qa',
      thread_id: 't-1',
      delta: '暂时无法处理非旅游请求',
    })
    ws._handleSseEvent({
      type: 'trace_completed',
      seq: 3,
      run_id: 'r-qa',
      thread_id: 't-1',
      status: 'completed',
      trace: tracePayload,
    })
    expect(ws.itineraryUpdatedInRun.value).toBe(false)

    ws._handleSseEvent({
      type: 'run_started',
      seq: 1,
      run_id: 'r-itin',
      thread_id: 't-1',
      parent_thread_id: null,
    })
    ws._handleSseEvent({
      type: 'itinerary_updated',
      seq: 2,
      run_id: 'r-itin',
      thread_id: 't-1',
      is_skeleton: false,
      itinerary: makeItinerary('杭州', '北京'),
    })
    expect(ws.itineraryUpdatedInRun.value).toBe(true)
  })

  it('test_bootstrap_skips_empty_off_topic_shells', async () => {
    vi.mocked(apiClient.listTrips).mockResolvedValueOnce({
      items: [
        makeSummary({
          thread_id: 'shell-1',
          title: '新行程',
          destination: null,
          status: 'completed',
          has_itinerary: false,
        }),
        makeSummary({
          thread_id: 'real-2',
          title: '杭州三日游',
          destination: '杭州',
          status: 'completed',
          has_itinerary: true,
        }),
      ],
      total: 2,
    })
    vi.mocked(apiClient.getTripDetail).mockResolvedValueOnce({
      thread_id: 'real-2',
      parent_thread_id: null,
      title: '杭州三日游',
      destination: '杭州',
      status: 'completed',
      active_run_id: null,
      latest_run_id: 'run-2',
      pending_interrupt: null,
      messages: [{ role: 'user', content: '去杭州' }],
      itinerary: makeItinerary('杭州', '北京'),
      created_at: 1700000000,
      updated_at: 1700000200,
    })

    const ws = useTripWorkspace({ retryBaseDelayMs: 0 })
    await ws.bootstrap()
    expect(apiClient.getTripDetail).toHaveBeenCalledWith('real-2')
    expect(ws.activeThreadId.value).toBe('real-2')

    // 列表全为空壳时留在封面页，不拉详情
    vi.mocked(apiClient.getTripDetail).mockClear()
    vi.mocked(apiClient.listTrips).mockResolvedValueOnce({
      items: [
        makeSummary({
          thread_id: 'shell-only',
          title: '新行程',
          destination: null,
          status: 'completed',
          has_itinerary: false,
        }),
      ],
      total: 1,
    })
    const ws2 = useTripWorkspace({ retryBaseDelayMs: 0 })
    await ws2.bootstrap()
    expect(apiClient.getTripDetail).not.toHaveBeenCalled()
    expect(ws2.activeThreadId.value).toBeNull()
  })
})
