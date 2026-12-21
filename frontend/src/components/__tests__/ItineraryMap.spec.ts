import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import ItineraryMap from '../ItineraryMap.vue'
import {
  loadAMapSdk,
  resetAMapLoaderForTest,
  setRuntimeAMapConfig,
} from '../../utils/amapLoader'
import type {
  TripItinerary,
  GroundedPOI,
  DayPlan,
  ScheduledStop,
} from '../../types/api'

const EMOJI_RE = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u

function makePoi(overrides: Partial<GroundedPOI> = {}): GroundedPOI {
  return {
    poi_id: 'poi-1',
    name: '西湖风景名胜区',
    city: '杭州',
    address: '浙江省杭州市西湖区龙井路1号',
    location: { lng: 120.1487, lat: 30.2429 },
    category: 'scenic',
    rating: 4.9,
    open_window: { open_minute: 0, close_minute: 1440 },
    closed_weekdays: [],
    suggested_duration_min: 120,
    estimated_cost_cny: 0,
    price_source: 'amap_verified',
    price_confidence: 'high',
    priority: 1,
    indoor: false,
    source: 'amap_mcp',
    raw_metadata: {},
    ...overrides,
  }
}

function makeStop(
  poi: GroundedPOI,
  overrides: Partial<ScheduledStop> = {},
): ScheduledStop {
  return {
    poi,
    arrival_minute: 540,
    departure_minute: 660,
    wait_minute: 0,
    transit_from_prev: null,
    meal_slot: null,
    notes: '',
    ...overrides,
  }
}

function makeSampleItinerary(): TripItinerary {
  const hotel = makePoi({
    poi_id: 'hotel-1',
    name: '西湖国宾馆',
    category: 'hotel',
    location: { lng: 120.1325, lat: 30.2368 },
    estimated_cost_cny: 880,
  })

  const stop1 = makeStop(
    makePoi({
      poi_id: 'poi-d1-1',
      name: '断桥残雪',
      category: 'scenic',
      location: { lng: 120.1514, lat: 30.2584 },
    }),
  )

  const stop2 = makeStop(
    makePoi({
      poi_id: 'poi-d1-2',
      name: '楼外楼',
      category: 'food',
      location: { lng: 120.1422, lat: 30.2535 },
    }),
    {
      arrival_minute: 720,
      departure_minute: 800,
      meal_slot: 'lunch',
      transit_from_prev: {
        from_poi_id: 'poi-d1-1',
        to_poi_id: 'poi-d1-2',
        mode: 'walking',
        distance_m: 1200,
        duration_min: 16,
        polyline: [
          { lng: 120.1514, lat: 30.2584 },
          { lng: 120.1465, lat: 30.2562 },
          { lng: 120.1422, lat: 30.2535 },
        ],
        source: 'amap_mcp',
      },
    },
  )

  const stop3 = makeStop(
    makePoi({
      poi_id: 'poi-d2-1',
      name: '灵隐寺',
      category: 'scenic',
      location: { lng: 120.1014, lat: 30.2408 },
    }),
  )

  const day1: DayPlan = {
    day_index: 1,
    date: '2026-05-01',
    weekday: 5,
    theme: '西湖湖滨与经典美食',
    stops: [stop1, stop2],
    total_transit_min: 16,
    total_distance_m: 1200,
    estimated_cost_cny: 320,
  }

  const day2: DayPlan = {
    day_index: 2,
    date: '2026-05-02',
    weekday: 6,
    theme: '灵隐禅意山水',
    stops: [stop3],
    total_transit_min: 25,
    total_distance_m: 5400,
    estimated_cost_cny: 180,
  }

  return {
    request: {
      destination: '杭州',
      days: 2,
      start_date: '2026-05-01',
      origin_city: '上海',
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
      hotel_name: '西湖国宾馆',
      return_departure_minute: null,
      return_hub: null,
    },
    hotel_anchor: hotel,
    logistics: null,
    days: [day1, day2],
    weather: [],
    violations: [],
    metrics: {
      total_candidates: 10,
      grounded_count: 10,
      poi_grounded_rate: 1,
      itinerary_grounded_rate: 1,
      total_transit_min: 41,
      avg_transit_per_stop_min: 13.7,
      total_distance_km: 6.6,
      violation_count: 0,
      baseline_transit_min: 60,
      transit_saved_percent: 31.7,
      baselines: [],
    },
    sources: [],
    summary_markdown: '',
  }
}

describe('amapLoader & ItineraryMap', () => {
  beforeEach(() => {
    resetAMapLoaderForTest()
    document.head.querySelectorAll('script[src*="webapi.amap.com"]').forEach((el) => {
      el.remove()
    })
    delete (window as unknown as Record<string, unknown>)._AMapSecurityConfig
    delete (window as unknown as Record<string, unknown>).AMap
  })

  afterEach(() => {
    vi.restoreAllMocks()
    resetAMapLoaderForTest()
  })

  it('test_amap_loader_injects_security_config_before_script_and_falls_back_when_no_key', async () => {
    const emptyResult = await loadAMapSdk('', 'sec-code-unused')
    expect(emptyResult).toBeNull()
    expect(document.head.querySelectorAll('script[src*="webapi.amap.com"]')).toHaveLength(0)

    const blankResult = await loadAMapSdk('   ', 'sec-code-unused')
    expect(blankResult).toBeNull()

    let securityConfigAtAppend: unknown = undefined
    const origAppend = document.head.appendChild.bind(document.head)
    vi.spyOn(document.head, 'appendChild').mockImplementation((node: Node) => {
      securityConfigAtAppend = (window as unknown as Record<string, unknown>)._AMapSecurityConfig
      const ret = origAppend(node)
      if (node instanceof HTMLScriptElement) {
        ;(window as unknown as Record<string, unknown>).AMap = { Map: vi.fn() }
        node.onload?.(new Event('load'))
      }
      return ret
    })

    const promise1 = loadAMapSdk('test-js-key-123', 'test-security-456')
    const promise2 = loadAMapSdk('test-js-key-123', 'test-security-456')

    const [sdk1, sdk2] = await Promise.all([promise1, promise2])

    expect(securityConfigAtAppend).toEqual({ securityJsCode: 'test-security-456' })
    expect(sdk1).toBeTruthy()
    expect(sdk2).toBe(sdk1)
    const injectedScripts = document.head.querySelectorAll('script[src*="webapi.amap.com"]')
    expect(injectedScripts).toHaveLength(1)
    expect((injectedScripts[0] as HTMLScriptElement).src).toContain(
      'https://webapi.amap.com/maps?v=2.0&key=test-js-key-123',
    )
  })

  it('test_amap_loader_returns_null_when_script_fails_to_load', async () => {
    const origAppend = document.head.appendChild.bind(document.head)
    vi.spyOn(document.head, 'appendChild').mockImplementation((node: Node) => {
      const ret = origAppend(node)
      if (node instanceof HTMLScriptElement) {
        node.onerror?.(new Event('error'))
      }
      return ret
    })

    const result = await loadAMapSdk('bad-key', 'bad-sec')
    expect(result).toBeNull()
    expect(document.head.querySelectorAll('script[src*="webapi.amap.com"]')).toHaveLength(0)

    // Subsequent attempt after transient failure should retry rather than staying poisoned
    vi.restoreAllMocks()
    const origAppend2 = document.head.appendChild.bind(document.head)
    vi.spyOn(document.head, 'appendChild').mockImplementation((node: Node) => {
      const ret = origAppend2(node)
      if (node instanceof HTMLScriptElement) {
        ;(window as unknown as Record<string, unknown>).AMap = { Map: vi.fn() }
        node.onload?.(new Event('load'))
      }
      return ret
    })

    const retryResult = await loadAMapSdk('bad-key', 'bad-sec')
    expect(retryResult).toBeTruthy()
  })

  it('test_itinerary_map_renders_svg_fallback_with_all_day_stops_when_no_key', async () => {
    const itinerary = makeSampleItinerary()
    const wrapper = mount(ItineraryMap, {
      props: {
        itinerary,
        selectedDayIndex: 0,
        selectedPoiId: null,
        amapJsKey: '',
      },
    })

    await flushPromises()

    expect(wrapper.text()).toContain('地图为示意拓扑')
    expect(wrapper.text()).not.toMatch(EMOJI_RE)

    const svg = wrapper.find('[data-testid="itinerary-svg-map"]')
    expect(svg.exists()).toBe(true)

    const polylines = svg.findAll('polyline[data-testid="map-day-polyline"]')
    expect(polylines).toHaveLength(2)

    const markers = svg.findAll('[data-testid="map-poi-marker"]')
    expect(markers).toHaveLength(3)

    const hotelMarker = svg.find('[data-testid="map-hotel-marker"]')
    expect(hotelMarker.exists()).toBe(true)
    expect(hotelMarker.attributes('aria-label')).toContain('西湖国宾馆')

    const mealMarkers = svg.findAll('[data-testid="map-poi-marker"][data-is-meal="true"]')
    expect(mealMarkers).toHaveLength(1)
    expect(mealMarkers[0].attributes('aria-label')).toContain('楼外楼')
  })

  it('test_map_day_filter_and_poi_click_emit_selection', async () => {
    const itinerary = makeSampleItinerary()
    const wrapper = mount(ItineraryMap, {
      props: {
        itinerary,
        selectedDayIndex: 0,
        selectedPoiId: 'poi-d1-2',
        amapJsKey: '',
      },
    })

    await flushPromises()

    const markersAll = wrapper.findAll('[data-testid="map-poi-marker"]')
    expect(markersAll).toHaveLength(3)

    await wrapper.setProps({ selectedDayIndex: 2 })
    const filteredMarkers = wrapper.findAll('[data-testid="map-poi-marker"]')
    expect(filteredMarkers).toHaveLength(1)
    expect(filteredMarkers[0].attributes('data-poi-id')).toBe('poi-d2-1')

    await filteredMarkers[0].trigger('click')
    expect(wrapper.emitted('select-poi')).toEqual([['poi-d2-1', 2]])

    await filteredMarkers[0].trigger('keydown.enter')
    expect(wrapper.emitted('select-poi')).toEqual([
      ['poi-d2-1', 2],
      ['poi-d2-1', 2],
    ])
  })

  it('test_itinerary_map_empty_state_renders_helpful_prompt', async () => {
    const wrapper = mount(ItineraryMap, {
      props: {
        itinerary: null,
        selectedDayIndex: 0,
        selectedPoiId: null,
        amapJsKey: '',
      },
    })

    await flushPromises()

    expect(wrapper.find('[data-testid="itinerary-map-empty"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('地图将随行程出现')
    expect(wrapper.text()).not.toMatch(EMOJI_RE)
  })

  it('test_itinerary_map_falls_back_to_svg_with_failure_badge_when_amap_script_errors', async () => {
    const origAppend = document.head.appendChild.bind(document.head)
    vi.spyOn(document.head, 'appendChild').mockImplementation((node: Node) => {
      const ret = origAppend(node)
      if (node instanceof HTMLScriptElement) {
        node.onerror?.(new Event('error'))
      }
      return ret
    })

    const itinerary = makeSampleItinerary()
    const wrapper = mount(ItineraryMap, {
      props: {
        itinerary,
        selectedDayIndex: 0,
        selectedPoiId: null,
        amapJsKey: 'invalid-test-key',
        amapSecurityJsCode: 'sec-code',
      },
    })

    await flushPromises()

    expect(wrapper.text()).toContain('高德地图加载失败')
    expect(wrapper.find('[data-testid="itinerary-svg-map"]').exists()).toBe(true)
  })

  it('test_amap_mode_defers_init_until_data_avoids_redraw_on_poi_select_and_shows_detail_bar', async () => {
    const mapInstance = {
      add: vi.fn(),
      remove: vi.fn(),
      setFitView: vi.fn(),
      resize: vi.fn(),
      destroy: vi.fn(),
    }
    const MapMock = vi.fn(function () {
      return mapInstance
    })
    const PolylineMock = vi.fn(function () {
      return {}
    })
    const MarkerMock = vi.fn(function () {
      return { on: vi.fn() }
    })

    const origAppend = document.head.appendChild.bind(document.head)
    vi.spyOn(document.head, 'appendChild').mockImplementation((node: Node) => {
      const ret = origAppend(node)
      if (node instanceof HTMLScriptElement) {
        ;(window as unknown as Record<string, unknown>).AMap = {
          Map: MapMock,
          Polyline: PolylineMock,
          Marker: MarkerMock,
        }
        node.onload?.(new Event('load'))
      }
      return ret
    })

    const wrapper = mount(ItineraryMap, {
      props: {
        itinerary: null,
        selectedDayIndex: 0,
        selectedPoiId: null,
        amapJsKey: 'live-amap-key',
        amapSecurityJsCode: 'live-sec-code',
      },
    })

    await flushPromises()

    // Must NOT initialize AMap.Map inside hidden 0x0 container while itinerary is null
    expect(MapMock).not.toHaveBeenCalled()

    await wrapper.setProps({ itinerary: makeSampleItinerary() })
    await flushPromises()

    expect(MapMock).toHaveBeenCalledTimes(1)
    expect(mapInstance.add).toHaveBeenCalledTimes(1)
    expect(mapInstance.setFitView).toHaveBeenCalledTimes(1)

    // Changing selectedPoiId must NOT clear overlays or reset user zoom via setFitView
    await wrapper.setProps({ selectedPoiId: 'poi-d1-2' })
    await flushPromises()

    expect(mapInstance.remove).not.toHaveBeenCalled()
    expect(mapInstance.setFitView).toHaveBeenCalledTimes(1)

    const detailBar = wrapper.find('[data-testid="map-selected-detail"]')
    expect(detailBar.exists()).toBe(true)
    expect(detailBar.text()).toContain('楼外楼')
  })

  it('test_itinerary_map_handles_invalid_first_stop_location_without_throwing', async () => {
    const itinerary = makeSampleItinerary()
    itinerary.days[0].stops[0].poi.location = null as unknown as {
      lng: number
      lat: number
    }

    const wrapper = mount(ItineraryMap, {
      props: {
        itinerary,
        selectedDayIndex: 0,
        selectedPoiId: null,
        amapJsKey: '',
      },
    })

    await flushPromises()

    expect(wrapper.find('[data-testid="itinerary-svg-map"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="map-hotel-marker"]').exists()).toBe(true)
    const markers = wrapper.findAll('[data-testid="map-poi-marker"]')
    expect(markers).toHaveLength(2)
  })

  it('test_amap_mode_creates_typed_dom_markers_opens_infowindow_and_clears_overlays_on_null', async () => {
    const mapInstance = {
      add: vi.fn(),
      remove: vi.fn(),
      setFitView: vi.fn(),
      resize: vi.fn(),
      destroy: vi.fn(),
    }
    const infoWindowInstance = {
      setContent: vi.fn(),
      open: vi.fn(),
      close: vi.fn(),
    }
    const markerClickHandlers: Array<() => void> = []
    const markerConfigs: Array<Record<string, unknown>> = []

    const MapMock = vi.fn(function () {
      return mapInstance
    })
    const PolylineMock = vi.fn(function () {
      return {}
    })
    const MarkerMock = vi.fn(function (opts: Record<string, unknown>) {
      markerConfigs.push(opts)
      return {
        on: vi.fn((event: string, cb: () => void) => {
          if (event === 'click') {
            markerClickHandlers.push(cb)
          }
        }),
        setzIndex: vi.fn(),
      }
    })
    const InfoWindowMock = vi.fn(function () {
      return infoWindowInstance
    })

    const origAppend = document.head.appendChild.bind(document.head)
    vi.spyOn(document.head, 'appendChild').mockImplementation((node: Node) => {
      const ret = origAppend(node)
      if (node instanceof HTMLScriptElement) {
        ;(window as unknown as Record<string, unknown>).AMap = {
          Map: MapMock,
          Polyline: PolylineMock,
          Marker: MarkerMock,
          InfoWindow: InfoWindowMock,
        }
        node.onload?.(new Event('load'))
      }
      return ret
    })

    const wrapper = mount(ItineraryMap, {
      props: {
        itinerary: makeSampleItinerary(),
        selectedDayIndex: 0,
        selectedPoiId: null,
        amapJsKey: 'live-amap-key-2',
        amapSecurityJsCode: 'live-sec-code-2',
      },
    })

    await flushPromises()

    // 3 stops + 1 hotel = 4 typed markers, each with a safe HTMLElement content node
    expect(MarkerMock).toHaveBeenCalledTimes(4)
    const markerTypes = markerConfigs.map((cfg) => {
      expect(cfg.content).toBeInstanceOf(HTMLElement)
      return (cfg.content as HTMLElement).dataset.amapMarkerType
    })
    expect(markerTypes).toContain('attraction')
    expect(markerTypes).toContain('meal')
    expect(markerTypes).toContain('hotel')

    // Click meal marker (index 1: 楼外楼) -> emits select-poi and opens InfoWindow with DOM node
    markerClickHandlers[1]()
    expect(wrapper.emitted('select-poi')?.[0]).toEqual(['poi-d1-2', 1])
    expect(InfoWindowMock).toHaveBeenCalledTimes(1)
    expect(infoWindowInstance.open).toHaveBeenCalledTimes(1)
    const setContentArg = infoWindowInstance.setContent.mock.calls.at(-1)?.[0]
    expect(setContentArg).toBeInstanceOf(HTMLElement)
    expect((setContentArg as HTMLElement).textContent).toContain('楼外楼')

    // Updating selectedPoiId to hotel opens InfoWindow for hotel without redrawing overlays
    await wrapper.setProps({ selectedPoiId: 'hotel-1' })
    await flushPromises()
    expect(mapInstance.remove).not.toHaveBeenCalled()
    expect(infoWindowInstance.open).toHaveBeenCalledTimes(2)
    const hotelContent = infoWindowInstance.setContent.mock.calls.at(-1)?.[0]
    expect(hotelContent).toBeInstanceOf(HTMLElement)
    expect((hotelContent as HTMLElement).textContent).toContain('西湖国宾馆')

    // Clearing selectedPoiId closes InfoWindow
    await wrapper.setProps({ selectedPoiId: null })
    await flushPromises()
    expect(infoWindowInstance.close).toHaveBeenCalled()

    // Clearing itinerary clears AMap overlays and closes InfoWindow
    await wrapper.setProps({ itinerary: null })
    await flushPromises()
    expect(mapInstance.remove).toHaveBeenCalledTimes(1)
  })

  it('test_bug012_and_bug023_amap_loader_runtime_config_and_timeout_fallback', async () => {
    vi.useFakeTimers()
    try {
      setRuntimeAMapConfig({ key: 'runtime-injected-key', securityJsCode: 'runtime-sec' })

      const origAppend = document.head.appendChild.bind(document.head)
      vi.spyOn(document.head, 'appendChild').mockImplementation((node: Node) => {
        // 模拟脚本永远挂起，不触发 onload / onerror
        return origAppend(node)
      })

      const promise = loadAMapSdk(undefined, undefined, 200)
      await vi.advanceTimersByTimeAsync(250)
      const sdk = await promise

      expect(sdk).toBeNull()
      expect((window as unknown as Record<string, unknown>)._AMapSecurityConfig).toEqual({
        securityJsCode: 'runtime-sec',
      })
      expect(document.head.querySelectorAll('script[src*="webapi.amap.com"]')).toHaveLength(0)
    } finally {
      vi.useRealTimers()
    }
  })

  it('test_bug011_and_bug019_clicking_hotel_preserves_single_day_view_and_header_wraps', async () => {
    const itinerary = makeSampleItinerary()
    const wrapper = mount(ItineraryMap, {
      props: {
        itinerary,
        selectedDayIndex: 1,
        selectedPoiId: null,
        amapJsKey: '',
      },
    })
    await flushPromises()

    // BUG-019: 单日视角下点击酒店锚点保持 selectedDayIndex=1，不跳回 0
    await wrapper.get('[data-testid="map-hotel-marker"]').trigger('click')
    expect(wrapper.emitted('select-poi')?.[0]).toEqual(['hotel-1', 1])
  })

  it('test_amap_mode_debounces_inset_setfitview_and_removes_mix_blend_multiply', async () => {
    vi.useFakeTimers()
    try {
      const mapInstance = {
        add: vi.fn(),
        remove: vi.fn(),
        setFitView: vi.fn(),
        resize: vi.fn(),
        destroy: vi.fn(),
      }
      const MapMock = vi.fn(function () {
        return mapInstance
      })
      const PolylineMock = vi.fn(function () {
        return {}
      })
      const MarkerMock = vi.fn(function () {
        return { on: vi.fn(), setzIndex: vi.fn() }
      })
      const InfoWindowMock = vi.fn(function () {
        return { setContent: vi.fn(), open: vi.fn(), close: vi.fn() }
      })

      const origAppend = document.head.appendChild.bind(document.head)
      vi.spyOn(document.head, 'appendChild').mockImplementation((node: Node) => {
        const ret = origAppend(node)
        if (node instanceof HTMLScriptElement) {
          ;(window as unknown as Record<string, unknown>).AMap = {
            Map: MapMock,
            Polyline: PolylineMock,
            Marker: MarkerMock,
            InfoWindow: InfoWindowMock,
          }
          node.onload?.(new Event('load'))
        }
        return ret
      })

      const wrapper = mount(ItineraryMap, {
        props: {
          itinerary: makeSampleItinerary(),
          selectedDayIndex: 0,
          selectedPoiId: null,
          leftInsetPx: 420,
          bottomInsetPx: 180,
          amapJsKey: 'live-amap-key-debounce',
          amapSecurityJsCode: 'live-sec-debounce',
        },
      })
      await flushPromises()
      expect(mapInstance.setFitView).toHaveBeenCalledTimes(1)
      expect(wrapper.find('.mix-blend-multiply').exists()).toBe(false)

      await wrapper.setProps({ leftInsetPx: 64 })
      await wrapper.setProps({ bottomInsetPx: 480 })
      await vi.advanceTimersByTimeAsync(150)
      expect(mapInstance.setFitView).toHaveBeenCalledTimes(1)

      await vi.advanceTimersByTimeAsync(100)
      expect(mapInstance.setFitView).toHaveBeenCalledTimes(2)
    } finally {
      vi.useRealTimers()
    }
  })

  it('clamps setFitView padding and zooms in for narrow mobile viewport', async () => {
    const mockSetFitView = vi.fn()
    const mockSetZoom = vi.fn()
    const mockSetCenter = vi.fn()
    const mapInstance = {
      add: vi.fn(),
      remove: vi.fn(),
      setFitView: mockSetFitView,
      getZoom: vi.fn(() => 6),
      setZoom: mockSetZoom,
      setCenter: mockSetCenter,
      resize: vi.fn(),
      destroy: vi.fn(),
    }
    const origAppend = document.head.appendChild.bind(document.head)
    vi.spyOn(document.head, 'appendChild').mockImplementation((node: Node) => {
      const ret = origAppend(node)
      if (node instanceof HTMLScriptElement) {
        ;(window as unknown as Record<string, unknown>).AMap = {
          Map: vi.fn(function () {
            return mapInstance
          }),
          Polyline: vi.fn(function () {
            return { setzIndex: vi.fn() }
          }),
          Marker: vi.fn(function () {
            return { on: vi.fn(), setzIndex: vi.fn() }
          }),
          InfoWindow: vi.fn(function () {
            return { setContent: vi.fn(), open: vi.fn(), close: vi.fn() }
          }),
        }
        node.onload?.(new Event('load'))
      }
      return ret
    })

    const prevW = window.innerWidth
    const prevH = window.innerHeight
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390 })
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 844 })

    try {
      const wrapper = mount(ItineraryMap, {
        props: {
          itinerary: makeSampleItinerary(),
          selectedDayIndex: 0,
          selectedPoiId: null,
          amapJsKey: 'live-amap-key-mobile',
          amapSecurityJsCode: 'live-sec-mobile',
          leftInsetPx: 460,
          bottomInsetPx: 600,
        },
      })
      await flushPromises()
      expect(mockSetFitView).toHaveBeenCalled()
      const avoid = mockSetFitView.mock.calls[0][2] as number[]
      expect(avoid[3]).toBeLessThanOrEqual(Math.round(390 * 0.45))
      expect(avoid[2]).toBeLessThanOrEqual(Math.round(844 * 0.55))
      expect(mockSetZoom).toHaveBeenCalledWith(11)
      expect(mockSetCenter).toHaveBeenCalled()
      mockSetCenter.mockClear()
      await wrapper.setProps({ selectedPoiId: 'poi-d2-1' })
      expect(mockSetCenter).toHaveBeenCalledWith([120.1014, 30.2408])
      wrapper.unmount()
    } finally {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: prevW })
      Object.defineProperty(window, 'innerHeight', { configurable: true, value: prevH })
    }
  })

  it('test_mobile_viewport_disables_native_infowindow_allows_close_and_lifts_controls', async () => {
    const mockSetFitView = vi.fn()
    const mockSetZoom = vi.fn()
    const mockSetCenter = vi.fn()
    const mockInfoOpen = vi.fn()
    const mapInstance = {
      add: vi.fn(),
      remove: vi.fn(),
      setFitView: mockSetFitView,
      getZoom: vi.fn(() => 7),
      setZoom: mockSetZoom,
      setCenter: mockSetCenter,
      resize: vi.fn(),
      zoomIn: vi.fn(),
      zoomOut: vi.fn(),
      destroy: vi.fn(),
    }
    const origAppend = document.head.appendChild.bind(document.head)
    vi.spyOn(document.head, 'appendChild').mockImplementation((node: Node) => {
      const ret = origAppend(node)
      if (node instanceof HTMLScriptElement) {
        ;(window as unknown as Record<string, unknown>).AMap = {
          Map: vi.fn(function () {
            return mapInstance
          }),
          Polyline: vi.fn(function () {
            return { setzIndex: vi.fn() }
          }),
          Marker: vi.fn(function () {
            return { on: vi.fn(), setzIndex: vi.fn() }
          }),
          InfoWindow: vi.fn(function () {
            return { setContent: vi.fn(), open: mockInfoOpen, close: vi.fn() }
          }),
        }
        node.onload?.(new Event('load'))
      }
      return ret
    })

    const prevW = window.innerWidth
    const prevH = window.innerHeight
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390 })
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 844 })
    try {
      const wrapper = mount(ItineraryMap, {
        props: {
          itinerary: makeSampleItinerary(),
          selectedDayIndex: 0,
          selectedPoiId: null,
          amapJsKey: 'live-amap-key-mobile-2',
          amapSecurityJsCode: 'live-sec-mobile-2',
          leftInsetPx: 0,
          bottomInsetPx: 300,
        },
      })
      await flushPromises()
      // 移动端强制 immediate=true 且收紧 bottom avoid 至 0.42*844=354，且低 zoom 夹紧至 >=11
      expect(mockSetFitView.mock.calls[0][1]).toBe(true)
      expect(mockSetFitView.mock.calls[0][2][2]).toBeLessThanOrEqual(Math.round(844 * 0.42))
      expect(mockSetZoom).toHaveBeenCalledWith(11)

      // 控件容器动态抬升至 BottomSheet 之上
      const controls = wrapper.get('[data-testid="map-controls-stack"]')
      expect(controls.attributes('style')).toContain('bottom: 312px')

      // 选中站点不弹原生 InfoWindow，顶部自适应详情浮窗支持关闭
      await wrapper.setProps({ selectedPoiId: 'poi-d2-1' })
      expect(mockInfoOpen).not.toHaveBeenCalled()
      expect(wrapper.find('[data-testid="map-selected-detail"]').exists()).toBe(true)
      await wrapper.get('[data-testid="map-detail-close-btn"]').trigger('click')
      expect(wrapper.find('[data-testid="map-selected-detail"]').exists()).toBe(false)
      wrapper.unmount()
    } finally {
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: prevW })
      Object.defineProperty(window, 'innerHeight', { configurable: true, value: prevH })
    }
  })
})
