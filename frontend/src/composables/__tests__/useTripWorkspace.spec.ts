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
})
