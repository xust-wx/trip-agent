import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import App from '../../App.vue'
import TimelineTab from '../TimelineTab.vue'
import LogisticsTab from '../LogisticsTab.vue'
import OptimizationTab from '../OptimizationTab.vue'
import PreferencesDrawer from '../PreferencesDrawer.vue'
import TraceDrawer from '../TraceDrawer.vue'
import TripHistoryDrawer from '../TripHistoryDrawer.vue'
import DayStrip from '../DayStrip.vue'
import ItineraryHeader from '../ItineraryHeader.vue'
import PrintableJournal from '../PrintableJournal.vue'
import BottomSheet from '../ui/BottomSheet.vue'
import type {
  BaselineMetrics,
  GroundedPOI,
  RunTraceRecord,
  RunTraceSummary,
  TripItinerary,
  UserPreferences,
} from '../../types/api'

const EMOJI_RE = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u

function makePoi(overrides: Partial<GroundedPOI> = {}): GroundedPOI {
  return {
    poi_id: 'poi-1',
    name: '西湖风景名胜区',
    city: '杭州',
    address: '西湖区龙井路1号',
    location: { lng: 120.148, lat: 30.242 },
    category: 'scenic',
    rating: 4.9,
    open_window: { open_minute: 480, close_minute: 1080 },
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

function makeItinerary(): TripItinerary {
  const poi1 = makePoi({ poi_id: 'poi-1', name: '西湖风景名胜区', estimated_cost_cny: 0 })
  const poi2 = makePoi({
    poi_id: 'poi-2',
    name: '楼外楼（孤山路店）',
    category: 'food',
    estimated_cost_cny: 160,
    price_source: 'llm_estimated',
    price_confidence: 'medium',
  })
  const hotel = makePoi({
    poi_id: 'hotel-1',
    name: '杭州西湖国宾馆',
    category: 'hotel',
    address: '西湖区杨公堤18号',
    rating: 4.8,
    estimated_cost_cny: 680,
    price_source: 'default_heuristic',
    price_confidence: 'low',
    indoor: true,
  })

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
      must_visit: ['西湖'],
      avoid: [],
      preferences: ['人文历史'],
      dietary_restrictions: [],
      hotel_name: '杭州西湖国宾馆',
      return_departure_minute: null,
      return_hub: null,
    },
    hotel_anchor: hotel,
    logistics: {
      origin_city: '上海',
      intercity_options: [
        {
          mode: '高铁',
          duration: '约 1 小时',
          cost_cny: 73,
          summary: '上海虹桥站 -> 杭州东站，班次密集',
        },
      ],
      hub_transfer_tips: '杭州东站乘坐地铁1号线直达西湖文化广场或龙翔桥站',
      estimated_intercity_cost_cny: 146,
    },
    days: [
      {
        day_index: 1,
        date: '2026-05-01',
        weekday: 5,
        theme: '西湖湖滨经典漫步',
        stops: [
          {
            poi: poi1,
            arrival_minute: 540,
            departure_minute: 690,
            wait_minute: 0,
            transit_from_prev: null,
            meal_slot: null,
            notes: '清晨人少，适合沿着白堤散步',
          },
          {
            poi: poi2,
            arrival_minute: 710,
            departure_minute: 800,
            wait_minute: 10,
            transit_from_prev: {
              from_poi_id: 'poi-1',
              to_poi_id: 'poi-2',
              mode: 'walking',
              distance_m: 950,
              duration_min: 15,
              polyline: [],
              source: 'amap_mcp',
            },
            meal_slot: 'lunch',
            notes: '体验经典杭帮菜西湖醋鱼',
          },
        ],
        total_transit_min: 15,
        total_distance_m: 950,
        estimated_cost_cny: 160,
      },
      {
        day_index: 2,
        date: '2026-05-02',
        weekday: 6,
        theme: '灵隐禅意与龙井茶园',
        stops: [
          {
            poi: makePoi({
              poi_id: 'poi-3',
              name: '灵隐寺',
              estimated_cost_cny: 75,
            }),
            arrival_minute: 570,
            departure_minute: 720,
            wait_minute: 0,
            transit_from_prev: null,
            meal_slot: null,
            notes: '建议提前预约飞来峰门票',
          },
        ],
        total_transit_min: 35,
        total_distance_m: 8200,
        estimated_cost_cny: 75,
      },
    ],
    weather: [
      {
        date: '2026-05-01',
        day_weather: '多云',
        night_weather: '晴',
        day_temp: '24',
        night_temp: '15',
        temp_max_c: 24,
        temp_min_c: 15,
        precipitation_prob: 15,
        precipitation_mm: 0,
        suitability_score: 92,
        confidence: 'medium',
        is_rainy: false,
      },
      {
        date: '2026-05-02',
        day_weather: '小雨',
        night_weather: '阴',
        day_temp: '20',
        night_temp: '14',
        temp_max_c: 20,
        temp_min_c: 14,
        precipitation_prob: 65,
        precipitation_mm: 4.5,
        suitability_score: 72,
        confidence: 'climate_only',
        is_rainy: true,
      },
    ],
    violations: [
      {
        code: 'TIGHT_TRANSFER',
        severity: 'warning',
        day_index: 1,
        poi_name: '楼外楼（孤山路店）',
        message: '午高峰可能存在 10 分钟等位缓冲',
      },
      {
        code: 'CLOSED_DAY',
        severity: 'error',
        day_index: 2,
        poi_name: '某闭馆景点',
        message: '与周一闭馆时间冲突，需调整顺序',
      },
    ],
    metrics: {
      total_candidates: 12,
      grounded_count: 11,
      poi_grounded_rate: 0.917,
      itinerary_grounded_rate: 1.0,
      total_transit_min: 50,
      avg_transit_per_stop_min: 16.7,
      total_distance_km: 9.15,
      violation_count: 0,
      baseline_transit_min: 82,
      transit_saved_percent: 39.0,
      baselines: [
        {
          baseline_name: '无序贪心基线',
          total_transit_min: 82,
          avg_transit_per_stop_min: 27.3,
          violation_count: 2,
          grounded_rate: 0.78,
        },
        {
          baseline_name: '纯LLM直出基线',
          total_transit_min: 95,
          avg_transit_per_stop_min: 31.6,
          violation_count: 3,
          grounded_rate: 0.62,
        },
      ],
    },
    sources: [
      { title: '杭州文旅官方攻略', url: 'https://travel.hangzhou.example.com/guide' },
      { title: '恶意脚本来源', url: 'javascript:alert(1)' },
      { title: '危险DataURI', url: 'data:text/html,<script>alert(1)</script>' },
    ],
    summary_markdown:
      '## 行程亮点\n- **Day 1**：西湖经典环线，参考 [官方导览](https://hangzhou.example.com) 与 [危险注入](javascript:alert(2))\n- <img src=x onerror=alert(1)> 安全纯文本展示',
  }
}

describe('TabsAndDrawers', () => {
  it('test_timeline_tab_shows_bookmarks_stops_wait_notes_and_safe_source_links', async () => {
    const itinerary = makeItinerary()
    const wrapper = mount(TimelineTab, {
      props: {
        itinerary,
        selectedDayIndex: 1,
        selectedPoiId: 'poi-2',
      },
    })

    const text = wrapper.text()
    expect(EMOJI_RE.test(text)).toBe(false)

    // 书签日选择器与时间轴站点
    expect(text).toContain('Day 1')
    expect(text).toContain('5/1')
    expect(text).toContain('西湖风景名胜区')
    expect(text).toContain('09:00')
    expect(text).toContain('11:30')
    expect(text).toContain('楼外楼（孤山路店）')
    expect(text).toContain('11:50')
    expect(text).toContain('等待 10 分钟（未开门）')
    expect(text).toContain('午')

    const selectedStopBtn = wrapper.find('[data-poi-id="poi-2"]')
    expect(selectedStopBtn.exists()).toBe(true)
    expect(selectedStopBtn.attributes('data-selected')).toBe('true')

    await wrapper.find('[data-poi-id="poi-1"]').trigger('click')
    expect(wrapper.emitted('select-poi')).toEqual([['poi-1', 1]])

    const day2Tab = wrapper.find('[data-day-tab="2"]')
    expect(day2Tab.exists()).toBe(true)
    await day2Tab.trigger('click')
    expect(wrapper.emitted('select-day')).toEqual([[2]])

    expect(wrapper.find('img').exists()).toBe(false)
    expect(wrapper.html()).not.toContain('<img')
    expect(wrapper.html()).toContain('&lt;img')
    const anchors = wrapper.findAll('a')
    const hrefs = anchors.map((a) => a.attributes('href'))
    expect(hrefs).toContain('https://travel.hangzhou.example.com/guide')
    expect(hrefs).toContain('https://hangzhou.example.com')
    for (const anchor of anchors) {
      const href = anchor.attributes('href') ?? ''
      expect(href.startsWith('https://') || href.startsWith('http://')).toBe(true)
      expect(anchor.attributes('target')).toBe('_blank')
      expect(anchor.attributes('rel')).toContain('noopener')
      expect(anchor.attributes('rel')).toContain('noreferrer')
    }
    expect(text).toContain('恶意脚本来源')
    expect(text).toContain('危险DataURI')
  })

  it('test_timeline_tab_renders_xiaohongshu_douyin_badges_and_snippets', () => {
    const itinerary = makeItinerary()
    itinerary.sources = [
      {
        title: '杭州两天一夜宝藏线路 - 小红书',
        url: 'https://www.xiaohongshu.com/explore/hz-999',
        platform: 'xiaohongshu',
        snippet: '必去西湖曲院风荷与小河直街，晚饭推荐福缘居酒楼。',
      },
      {
        title: '抖音杭州街头必吃老字号合集',
        url: 'https://www.douyin.com/video/dy-888',
        platform: 'douyin',
        snippet: '河坊街片儿川与葱包桧值得一试，XSS <script>alert(1)</script> 仅纯文本。',
      },
    ]

    const wrapper = mount(TimelineTab, {
      props: {
        itinerary,
        selectedDayIndex: 0,
        selectedPoiId: null,
      },
    })

    const text = wrapper.text()
    expect(text).toContain('小红书 / 抖音与攻略参考')
    expect(text).toContain('小红书')
    expect(text).toContain('抖音')
    expect(text).toContain('必去西湖曲院风荷与小河直街')
    expect(wrapper.findAll('[data-testid="source-platform-badge"]')).toHaveLength(2)
    expect(wrapper.findAll('[data-testid="source-snippet"]')).toHaveLength(2)
    expect(wrapper.html()).not.toContain('<script>')
  })

  it('test_itinerary_header_and_daystrip_interactions', async () => {
    const itinerary = makeItinerary()
    const headerWrapper = mount(ItineraryHeader, {
      props: { itinerary, activeTab: 'timeline' },
    })
    expect(headerWrapper.text()).toContain('杭州')
    expect(headerWrapper.text()).toContain('比朴素排法少走了 39%')
    expect(headerWrapper.text()).toContain('1 条提醒')

    await headerWrapper.findAll('button').find((b) => b.text().includes('优化对比'))!.trigger('click')
    expect(headerWrapper.emitted('update:activeTab')?.[0]).toEqual(['optimization'])

    const stripWrapper = mount(DayStrip, {
      props: {
        itinerary,
        selectedDayIndex: 1,
        selectedPoiId: null,
        expanded: false,
      },
    })
    const blocks = stripWrapper.findAll('[data-testid="daystrip-block"]')
    expect(blocks).toHaveLength(2)
    expect(blocks[0].attributes('style')).toContain('left:')
    expect(blocks[0].attributes('style')).toContain('width:')

    await blocks[1].trigger('click')
    expect(stripWrapper.emitted('select-poi')?.[0]).toEqual(['poi-2', 1])

    await stripWrapper.get('[data-testid="daystrip-toggle-btn"]').trigger('click')
    expect(stripWrapper.emitted('update:expanded')?.[0]).toEqual([true])
  })

  it('test_logistics_tab_quick_origin_fill_emits_patch_payload', async () => {
    const itinerary = makeItinerary()
    itinerary.request.origin_city = null
    itinerary.logistics = {
      origin_city: null,
      intercity_options: [
        {
          mode: '动车/高铁',
          duration: '2.5 小时',
          cost_cny: 180,
          summary: '直达杭州东站',
        },
      ],
      hub_transfer_tips: '建议落地后乘坐机场快线',
      estimated_intercity_cost_cny: 360,
    }

    const wrapper = mount(LogisticsTab, {
      props: {
        itinerary,
        updating: false,
      },
    })

    const text = wrapper.text()
    expect(EMOJI_RE.test(text)).toBe(false)
    expect(text).toContain('杭州西湖国宾馆')
    expect(text).toContain('建议落地后乘坐机场快线')
    expect(text).toContain('高德核验')
    expect(text).toContain('智能估算')
    expect(text).toContain('待核实')

    const originInput = wrapper.find('input[data-testid="origin-city-input"]')
    expect(originInput.exists()).toBe(true)
    await originInput.setValue('  南京  ')

    const savePrefCheckbox = wrapper.find('input[data-testid="save-origin-pref-checkbox"]')
    expect(savePrefCheckbox.exists()).toBe(true)
    expect((savePrefCheckbox.element as HTMLInputElement).checked).toBe(true)

    await wrapper.find('form[data-testid="origin-form"]').trigger('submit.prevent')
    expect(wrapper.emitted('update-origin')).toEqual([['南京', true]])

    await savePrefCheckbox.setValue(false)
    await originInput.setValue('苏州')
    await wrapper.find('form[data-testid="origin-form"]').trigger('submit.prevent')
    expect(wrapper.emitted('update-origin')?.[1]).toEqual(['苏州', false])
  })

  it('test_logistics_tab_renders_backend_intercity_from_to_and_advice_and_keeps_edit_open_while_updating', async () => {
    const itinerary = makeItinerary()
    itinerary.logistics = {
      origin_city: '上海',
      intercity_options: [
        {
          mode: '高铁',
          from: '上海',
          to: '杭州东站',
          advice: '建议提前 1-2 周在 12306 购票，车程约 1 小时',
        },
      ],
      hub_transfer_tips: '杭州东站换乘地铁1号线直达西湖',
      estimated_intercity_cost_cny: 900,
    }

    const wrapper = mount(LogisticsTab, {
      props: {
        itinerary,
        updating: false,
      },
    })

    const text = wrapper.text()
    expect(text).toContain('高铁')
    expect(text).toContain('上海 → 杭州东站')
    expect(text).toContain('建议提前 1-2 周在 12306 购票，车程约 1 小时')

    await wrapper.find('[data-testid="edit-origin-btn"]').trigger('click')
    expect(wrapper.find('form[data-testid="origin-form"]').exists()).toBe(true)

    await wrapper.find('input[data-testid="origin-city-input"]').setValue('北京')
    await wrapper.find('form[data-testid="origin-form"]').trigger('submit.prevent')
    expect(wrapper.emitted('update-origin')).toEqual([['北京', true]])
    expect(wrapper.find('form[data-testid="origin-form"]').exists()).toBe(true)

    await wrapper.setProps({ updating: true })
    expect(wrapper.find('form[data-testid="origin-form"]').exists()).toBe(true)

    const updatedItinerary = makeItinerary()
    updatedItinerary.request.origin_city = '北京'
    updatedItinerary.logistics = {
      ...itinerary.logistics,
      origin_city: '北京',
    }
    await wrapper.setProps({ itinerary: updatedItinerary, updating: false })
    expect(wrapper.find('form[data-testid="origin-form"]').exists()).toBe(false)
  })

  it('test_logistics_tab_renders_hotel_dual_links_and_budget_tick', async () => {
    const itinerary = makeItinerary()
    itinerary.logistics = {
      origin_city: '上海',
      intercity_options: [],
      hub_transfer_tips: '地铁直达',
      estimated_intercity_cost_cny: 450,
    }
    if (itinerary.hotel_anchor) {
      itinerary.hotel_anchor.detail_url = 'https://ditu.amap.com/place/hotel-1'
      itinerary.hotel_anchor.booking_url = 'https://hotels.ctrip.com/hotels/list?keyword=test'
      itinerary.hotel_anchor.price_confidence = 'low'
      itinerary.hotel_anchor.price_source = 'default_heuristic'
    }

    const wrapper = mount(LogisticsTab, {
      props: {
        itinerary,
        updating: false,
      },
    })

    const amapLink = wrapper.get('[data-testid="hotel-amap-link"]')
    const bookingLink = wrapper.get('[data-testid="hotel-booking-link"]')
    expect(amapLink.attributes('href')).toBe('https://ditu.amap.com/place/hotel-1')
    expect(amapLink.attributes('rel')).toBe('noopener noreferrer')
    expect(amapLink.attributes('referrerpolicy')).toBe('no-referrer')
    const bookingHref = bookingLink.attributes('href') ?? ''
    expect(bookingHref.startsWith('https://hotels.ctrip.com/hotels/list?')).toBe(true)
    expect(bookingHref).toContain('cityId=17')
    expect(bookingHref).toContain('searchWord=')
    expect(bookingHref).toContain('directSearch=1')
    expect(bookingHref).toContain('old=1')
    expect(bookingHref).toContain('checkin=2026-05-01')
    expect(bookingHref).toContain('checkout=2026-05-02')
    expect(bookingLink.attributes('referrerpolicy')).toBe('no-referrer')
    expect(wrapper.text()).toContain('参考区间(非实时)')
    expect(wrapper.text()).toContain('参考 ¥')
    expect(wrapper.find('[data-testid="logistics-budget-tick"]').exists()).toBe(true)

    await wrapper.find('[data-testid="edit-origin-btn"]').trigger('click')
    expect(wrapper.find('form[data-testid="origin-form"]').exists()).toBe(true)
    await wrapper.find('form[data-testid="origin-form"]').trigger('submit.prevent')
    await wrapper.setProps({ updating: true })
    await wrapper.setProps({ updating: false })
    expect(wrapper.find('form[data-testid="origin-form"]').exists()).toBe(false)
  })

  it('test_logistics_tab_renders_ctrip_reference_hotel_price_and_legend', () => {
    const itinerary = makeItinerary()
    if (itinerary.hotel_anchor) {
      itinerary.hotel_anchor.estimated_cost_cny = 468
      itinerary.hotel_anchor.price_source = 'ctrip_reference'
      itinerary.hotel_anchor.price_confidence = 'high'
    }

    const wrapper = mount(LogisticsTab, {
      props: {
        itinerary,
        updating: false,
      },
    })

    const text = wrapper.text()
    expect(text).toContain('¥468/晚')
    expect(text).toContain('携程参考')
    expect(text).toContain('携程参考/高德核验')
  })

  it('test_optimization_tab_renders_metrics_and_baseline_comparison', () => {
    const itinerary = makeItinerary()
    const baselines: BaselineMetrics[] = itinerary.metrics.baselines

    const wrapper = mount(OptimizationTab, {
      props: {
        itinerary,
        baselines,
      },
    })

    const text = wrapper.text()
    expect(EMOJI_RE.test(text)).toBe(false)
    expect(text).toContain('100%')
    expect(text).toContain('91.7%')
    expect(text).toContain('50')
    expect(text).toContain('少 39%')
    expect(text).toContain('无冲突')
    expect(text).toContain('无序贪心基线')
    expect(text).toContain('纯LLM直出基线')
    expect(text).toContain('82')
    expect(text).toContain('95')
  })

  it('test_preferences_drawer_saves_and_resets_preferences', async () => {
    const prefs: UserPreferences = {
      user_id: 'u-1',
      origin_city: '上海',
      travelers: '情侣',
      pace: 'balanced',
      budget_cny: 3000,
      budget_scope: 'total',
      dietary_restrictions: ['不吃辣'],
      preferences: ['人文历史'],
      avoid: ['网红排队'],
      transport_mode: 'transit',
    }

    const wrapper = mount(PreferencesDrawer, {
      props: {
        open: true,
        preferences: prefs,
        saving: false,
      },
    })

    expect(EMOJI_RE.test(wrapper.text())).toBe(false)

    await wrapper.find('input[data-testid="pref-origin-city"]').setValue('北京')
    await wrapper.find('input[data-testid="pref-budget-cny"]').setValue('4500')
    await wrapper.find('button[data-testid="pref-pace-relaxed"]').trigger('click')
    await wrapper.find('button[data-testid="pref-transport-driving"]').trigger('click')
    await wrapper.find('input[data-testid="pref-dietary"]').setValue('海鲜过敏')

    await wrapper.find('form[data-testid="preferences-form"]').trigger('submit.prevent')

    const saved = wrapper.emitted('save')
    expect(saved).toBeTruthy()
    expect(saved?.[0]?.[0]).toMatchObject({
      origin_city: '北京',
      budget_cny: 4500,
      pace: 'relaxed',
      transport_mode: 'driving',
      dietary_restrictions: ['不吃辣', '海鲜过敏'],
    })

    await wrapper.find('button[data-testid="pref-reset-btn"]').trigger('click')
    await wrapper.find('button[data-testid="pref-clear-confirm-btn"]').trigger('click')
    expect(wrapper.emitted('reset')).toHaveLength(1)

    await wrapper.find('button[aria-label="关闭偏好设置抽屉"]').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('test_trace_drawer_renders_parallel_lanes_cache_hit_and_spans', async () => {
    const latestTrace: RunTraceSummary = {
      run_id: 'run-abc-123',
      thread_id: 'thread-xyz',
      total_elapsed_ms: 4200,
      llm_calls: 5,
      prompt_tokens: 1800,
      completion_tokens: 900,
      total_tokens: 2700,
      worker_wall_ms: 1200,
      worker_sum_ms: 2940,
      parallel_speedup: 2.45,
      cache_hits_delta: 6,
      cache_misses_delta: 2,
      cache_hit_rate: 0.75,
      map_api_calls: 4,
      repair_rounds: 1,
      data_sources: { amap: 'live', weather: 'live' },
      spans: [
        {
          node: 'intent_parser',
          worker_id: null,
          status: 'completed',
          elapsed_ms: 450,
          summary: '解析用户意图完成',
        },
        {
          node: 'poi_worker',
          worker_id: 'w-poi-1',
          status: 'completed',
          elapsed_ms: 1180,
          summary: '检索并核验 12 个候选景点',
        },
        {
          node: 'hotel_worker',
          worker_id: 'w-hotel-1',
          status: 'completed',
          elapsed_ms: 900,
          summary: '检索酒店完成',
        },
      ],
    }

    const tracesHistory: RunTraceRecord[] = [
      {
        run_id: 'run-abc-123',
        thread_id: 'thread-xyz',
        user_id: 'u-1',
        status: 'completed',
        total_elapsed_ms: 4200,
        total_tokens: 2700,
        trace_payload: { ...latestTrace },
        created_at: 1765000000,
      },
    ]

    const wrapper = mount(TraceDrawer, {
      props: {
        open: true,
        latestTrace,
        tracesHistory,
        baselines: [],
        loading: false,
      },
    })

    const text = wrapper.text()
    expect(EMOJI_RE.test(text)).toBe(false)
    expect(text).toContain('run-abc-123')
    expect(text).toContain('×2.5')
    expect(text).toContain('75.0%')
    expect(text).toContain('2700')
    expect(text).toContain('intent_parser')
    expect(text).toContain('w-poi-1')
    expect(wrapper.find('[data-testid="trace-parallel-group"]').exists()).toBe(true)

    await wrapper.find('button[data-testid="trace-refresh-btn"]').trigger('click')
    expect(wrapper.emitted('refresh')).toHaveLength(1)
  })

  it('test_preferences_drawer_renders_error_alert_inside_drawer', async () => {
    const wrapper = mount(PreferencesDrawer, {
      props: {
        open: true,
        preferences: null,
        saving: false,
        error: '保存偏好失败：网络超时',
      },
    })

    const alertEl = wrapper.find('[role="alert"]')
    expect(alertEl.exists()).toBe(true)
    expect(alertEl.text()).toContain('保存偏好失败：网络超时')

    await wrapper.setProps({ error: null })
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it('test_preferences_drawer_validates_non_positive_budget_and_drawers_close_on_escape', async () => {
    const prefWrapper = mount(PreferencesDrawer, {
      props: {
        open: true,
        preferences: null,
        saving: false,
      },
    })

    const budgetInput = prefWrapper.find('input[data-testid="pref-budget-cny"]')
    expect(budgetInput.attributes('min')).toBe('1')

    await budgetInput.setValue('0')
    await prefWrapper.find('form[data-testid="preferences-form"]').trigger('submit.prevent')
    expect(prefWrapper.emitted('save')).toBeUndefined()
    expect(prefWrapper.find('[role="alert"]').text()).toContain('大于 0')

    await budgetInput.setValue('-100')
    await prefWrapper.find('form[data-testid="preferences-form"]').trigger('submit.prevent')
    expect(prefWrapper.emitted('save')).toBeUndefined()

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(prefWrapper.emitted('close')).toHaveLength(1)
    prefWrapper.unmount()

    const traceWrapper = mount(TraceDrawer, {
      props: {
        open: true,
        latestTrace: null,
        tracesHistory: [],
        baselines: [],
      },
    })
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(traceWrapper.emitted('close')).toHaveLength(1)
    traceWrapper.unmount()
  })

  it('test_trace_drawer_preserves_selected_run_on_refresh_and_resets_on_trip_switch', async () => {
    const makeRun = (runId: string, elapsedMs: number): RunTraceSummary => ({
      run_id: runId,
      thread_id: 'thread-1',
      total_elapsed_ms: elapsedMs,
      llm_calls: 2,
      prompt_tokens: 500,
      completion_tokens: 300,
      total_tokens: 800,
      worker_wall_ms: 400,
      worker_sum_ms: 700,
      parallel_speedup: 1.75,
      cache_hits_delta: 2,
      cache_misses_delta: 1,
      cache_hit_rate: 0.667,
      map_api_calls: 2,
      repair_rounds: 0,
      data_sources: {},
      spans: [],
    })

    const makeRecord = (summary: RunTraceSummary): RunTraceRecord => ({
      run_id: summary.run_id,
      thread_id: summary.thread_id,
      user_id: 'u-1',
      status: 'completed',
      total_elapsed_ms: summary.total_elapsed_ms,
      total_tokens: summary.total_tokens,
      trace_payload: { ...summary },
      created_at: 1765000000,
    })

    const run1 = makeRun('run-hist-111111', 1111)
    const run2 = makeRun('run-curr-222222', 2222)
    const run3 = makeRun('run-next-333333', 3333)
    const otherTripRun = makeRun('run-other-444444', 4444)

    const wrapper = mount(TraceDrawer, {
      props: {
        open: true,
        latestTrace: run2,
        tracesHistory: [makeRecord(run2), makeRecord(run1)],
        baselines: [],
      },
    })

    expect(wrapper.text()).toContain('2222ms')

    const selectEl = wrapper.get<HTMLSelectElement>('[data-testid="trace-run-select"]')
    await selectEl.setValue('run-hist-111111')
    expect(wrapper.text()).toContain('1111ms')

    await wrapper.setProps({
      tracesHistory: [makeRecord(run2), makeRecord(run1)],
    })
    expect(wrapper.text()).toContain('1111ms')

    await wrapper.setProps({
      latestTrace: run3,
      tracesHistory: [makeRecord(run3), makeRecord(run2), makeRecord(run1)],
    })
    expect(wrapper.text()).toContain('3333ms')

    await wrapper.setProps({
      latestTrace: null,
      tracesHistory: [makeRecord(otherTripRun)],
    })
    expect(wrapper.text()).toContain('4444ms')

    await wrapper.setProps({
      latestTrace: null,
      tracesHistory: [],
    })
    expect(wrapper.text()).toContain('暂无运行观测记录')
  })
})

describe('App workbench integration', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('test_app_mounts_with_cover_and_opens_drawers', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof Request ? input.url : String(input)
      if (url.includes('/health')) {
        return new Response(
          JSON.stringify({
            status: 'ok',
            modes: { llm: 'mock', amap: 'mock', weather: 'mock', search: 'mock' },
            cache_stats: {},
            recovered_stale_runs: 0,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/preferences')) {
        return new Response(
          JSON.stringify({
            user_id: 'u-test',
            origin_city: '上海',
            travelers: '情侣',
            pace: 'balanced',
            budget_cny: 3000,
            budget_scope: 'total',
            dietary_restrictions: [],
            preferences: [],
            avoid: [],
            transport_mode: 'transit',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      return new Response(JSON.stringify({ items: [], total: 0 }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    })

    const wrapper = mount(App)
    await flushPromises()

    expect(fetchMock).toHaveBeenCalled()
    expect(EMOJI_RE.test(wrapper.text())).toBe(false)
    expect(wrapper.text()).toContain('旅程簿')
    expect(wrapper.text()).toContain('这次，想去哪里？')
    expect(wrapper.text()).toContain('地图将随行程出现')

    await wrapper.find('button[aria-label="偏好设置"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"][aria-label="偏好设置抽屉"]').exists()).toBe(true)
    await wrapper.find('button[aria-label="关闭偏好设置抽屉"]').trigger('click')

    await wrapper.find('button[aria-label="运行观测"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"][aria-label="运行观测抽屉"]').exists()).toBe(true)

    wrapper.unmount()
  })

  it('test_bug003_logistics_tab_includes_hotel_cost_and_scales_per_person_budget', () => {
    const itinerary = makeItinerary()
    itinerary.request.days = 3
    itinerary.request.traveler_count = 3
    itinerary.request.budget_cny = 1000
    itinerary.request.budget_scope = 'per_person'
    itinerary.hotel_anchor!.estimated_cost_cny = 400
    itinerary.metrics.estimated_hotel_cost_cny = 1600
    itinerary.metrics.estimated_land_total_cny = 1835
    itinerary.logistics!.estimated_intercity_cost_cny = 300

    const wrapper = mount(LogisticsTab, {
      props: { itinerary, updating: false },
    })

    expect(wrapper.get('[data-testid="cost-hotel-row"]').text()).toContain('¥1600')
    expect(wrapper.get('[data-testid="logistics-grand-total"]').text()).toBe('¥2135')
    const badge = wrapper.get('[data-testid="logistics-budget-badge"]')
    expect(badge.text()).toContain('¥3000')
    expect(badge.text()).toContain('人均 ¥1000')
  })

  it('test_bug010_optimization_tab_uses_core_transit_min_consistently_with_baselines', () => {
    const itinerary = makeItinerary()
    itinerary.metrics.total_transit_min = 205
    itinerary.metrics.core_transit_min = 123
    itinerary.metrics.baseline_transit_min = 123
    itinerary.metrics.transit_saved_percent = 0
    itinerary.metrics.baselines = [
      {
        baseline_name: 'greedy_nearest_neighbor',
        total_transit_min: 123,
        avg_transit_per_stop_min: 41,
        violation_count: 0,
        grounded_rate: 1,
      },
    ]

    const wrapper = mount(OptimizationTab, {
      props: { itinerary, baselines: itinerary.metrics.baselines },
    })

    expect(wrapper.get('[data-testid="opt-current-core-transit"]').text()).toContain('123 分钟')
    expect(wrapper.get('[data-testid="opt-meal-transit-note"]').text()).toContain('205 分钟')
  })

  it('test_bug011_timeline_tab_beautifies_amap_map_source_and_hides_empty_mock_placeholder', () => {
    const itinerary = makeItinerary()
    itinerary.sources = [
      { type: 'map', provider: 'mock' },
      { type: 'map', provider: 'amap_mcp' },
    ]
    const wrapper = mount(TimelineTab, {
      props: { itinerary, selectedDayIndex: 0, selectedPoiId: null },
    })
    const text = wrapper.text()
    expect(text).not.toContain('参考来源 1')
    expect(text).not.toContain('纯文本来源')
    expect(text).toContain('高德地图开放平台 POI 与路径规划数据')
  })

  it('test_daystrip_preserves_timeline_dom_across_collapse_and_skips_long_markdown', async () => {
    const itinerary = makeItinerary()
    itinerary.summary_markdown = '这是一段仅手账正文区展示的详细攻略摘要，不应该在底部日程带重复渲染。'
    const wrapper = mount(DayStrip, {
      props: {
        itinerary,
        selectedDayIndex: 1,
        selectedPoiId: null,
        expanded: false,
      },
    })

    // 初次收起态未展开过，不渲染内部 TimelineTab
    expect(wrapper.findComponent(TimelineTab).exists()).toBe(false)

    // 首次展开：懒挂载 TimelineTab，精简模式下隐藏长文攻略摘要
    await wrapper.setProps({ expanded: true })
    expect(wrapper.findComponent(TimelineTab).exists()).toBe(true)
    expect(wrapper.text()).not.toContain('随行笔录')

    // 再次收起：保留 DOM 实例（v-show 复用，不销毁重建）
    await wrapper.setProps({ expanded: false })
    expect(wrapper.findComponent(TimelineTab).exists()).toBe(true)
  })

  it('test_app_sidebar_collapse_uses_gpu_transform_and_keeps_panel_mounted', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof Request ? input.url : String(input)
      if (url.includes('/health')) {
        return new Response(
          JSON.stringify({
            status: 'ok',
            modes: { llm: 'mock', amap: 'mock', weather: 'mock', search: 'mock' },
            cache_stats: {},
            recovered_stale_runs: 0,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/preferences')) {
        return new Response(
          JSON.stringify({
            user_id: 'u-test',
            origin_city: '上海',
            travelers: '情侣',
            pace: 'balanced',
            budget_cny: 3000,
            budget_scope: 'total',
            dietary_restrictions: [],
            preferences: [],
            avoid: [],
            transport_mode: 'transit',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      return new Response(JSON.stringify({ items: [], total: 0 }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    })

    const wrapper = mount(App)
    await flushPromises()

    const mainAside = wrapper.get('aside[aria-label="手账主页面板"]')
    expect(mainAside.classes()).toContain('translate-x-0')
    expect(mainAside.classes()).not.toContain('-translate-x-full')

    await wrapper.get('button[aria-label="收起手账页"]').trigger('click')
    // 收起后主面板仍留在 DOM 中，靠 GPU transform 移出而非销毁组件
    expect(wrapper.find('aside[aria-label="手账主页面板"]').exists()).toBe(true)
    expect(wrapper.get('aside[aria-label="手账主页面板"]').classes()).toContain('-translate-x-full')
    expect(wrapper.get('aside[aria-label="展开手账书脊"]').attributes('style')).not.toContain('display: none')

    await wrapper.get('button[aria-label="展开手账页"]').trigger('click')
    expect(wrapper.get('aside[aria-label="手账主页面板"]').classes()).toContain('translate-x-0')

    wrapper.unmount()
  })

  it('test_optimization_tab_displays_baseline_violation_counts', () => {
    const itinerary = makeItinerary()
    const baselines: BaselineMetrics[] = [
      {
        baseline_name: 'recall_order',
        total_transit_min: 190,
        avg_transit_per_stop_min: 31.7,
        violation_count: 3,
        grounded_rate: 1.0,
      },
      {
        baseline_name: 'greedy_nearest_neighbor',
        total_transit_min: 165,
        avg_transit_per_stop_min: 27.5,
        violation_count: 0,
        grounded_rate: 1.0,
      },
    ]

    const wrapper = mount(OptimizationTab, {
      props: { itinerary, baselines },
    })
    expect(wrapper.get('[data-testid="opt-baseline-violations"]').text()).toContain('含 3 处冲突')
    expect(wrapper.text()).toContain('无冲突')
    expect(wrapper.text()).toContain('原始召回顺序')
    expect(wrapper.text()).toContain('最近邻贪心')
  })

  it('test_timeline_tab_fixes_weekday_offset_and_marks_high_meal_cost', () => {
    const itinerary = makeItinerary()
    itinerary.days[0].date = '2026-12-22'
    itinerary.days[0].weekday = 1 // Python date.weekday() == 1 -> 周二
    itinerary.days[0].stops.push({
      poi: makePoi({
        poi_id: 'food-expensive',
        name: '西子湖四季餐厅',
        category: 'food',
        estimated_cost_cny: 380,
      }),
      arrival_minute: 1080,
      departure_minute: 1170,
      wait_minute: 0,
      transit_from_prev: null,
      meal_slot: 'dinner',
      notes: '',
    })

    const wrapper = mount(TimelineTab, {
      props: { itinerary, selectedDayIndex: 1, selectedPoiId: null },
    })
    expect(wrapper.text()).toContain('周二')
    expect(wrapper.find('[data-testid="high-meal-cost-badge"]').text()).toContain('高人均')
  })

  it('test_preferences_drawer_enter_does_not_submit_and_pace_stays_selected', async () => {
    const wrapper = mount(PreferencesDrawer, {
      props: {
        open: true,
        preferences: {
          user_id: 'u-1',
          origin_city: '上海',
          travelers: '情侣',
          pace: 'balanced',
          budget_cny: 3000,
          budget_scope: 'total',
          dietary_restrictions: [],
          preferences: [],
          avoid: [],
          transport_mode: 'transit',
        },
        saving: false,
      },
    })

    const dietInput = wrapper.find('input[data-testid="pref-dietary"]')
    await dietInput.setValue('香菜')
    await dietInput.trigger('keydown.enter')
    expect(wrapper.emitted('save')).toBeUndefined()
    expect(wrapper.text()).toContain('香菜')

    // 二次点击已选中的节奏按钮不得清空为 null
    await wrapper.find('button[data-testid="pref-pace-balanced"]').trigger('click')
    await wrapper.find('form[data-testid="preferences-form"]').trigger('submit.prevent')
    const saved = wrapper.emitted('save')
    expect(saved?.[0]?.[0]).toMatchObject({ pace: 'balanced', dietary_restrictions: ['香菜'] })
  })

  it('test_trace_drawer_hides_empty_parallel_and_localizes_real_nodes', () => {
    const wrapper = mount(TraceDrawer, {
      props: {
        open: true,
        latestTrace: {
          run_id: 'run-seq',
          thread_id: 't-1',
          total_elapsed_ms: 900,
          llm_calls: 1,
          prompt_tokens: 100,
          completion_tokens: 50,
          total_tokens: 150,
          worker_wall_ms: 0,
          worker_sum_ms: 0,
          parallel_speedup: 1,
          cache_hits_delta: 0,
          cache_misses_delta: 1,
          cache_hit_rate: 0,
          map_api_calls: 0,
          repair_rounds: 0,
          data_sources: {},
          spans: [
            {
              node: 'worker_hotels',
              worker_id: null,
              status: 'completed',
              elapsed_ms: 500,
              summary: 'done',
            },
          ],
        },
        tracesHistory: [],
        baselines: [
          {
            baseline_name: 'recall_order',
            total_transit_min: 180,
            avg_transit_per_stop_min: 30,
            violation_count: 2,
            grounded_rate: 1,
          },
        ],
        loading: false,
      },
    })
    expect(wrapper.find('[data-testid="trace-parallel-efficiency"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('携程酒店检索与锚定')
    expect(wrapper.text()).toContain('原始召回顺序')
  })

  it('test_history_drawer_shows_start_date_and_days_metadata', () => {
    const wrapper = mount(TripHistoryDrawer, {
      props: {
        open: true,
        trips: [
          {
            thread_id: 't-hz-1',
            parent_thread_id: null,
            title: '杭州之旅',
            destination: '杭州',
            start_date: '2026-12-22',
            days: 3,
            status: 'completed',
            active_run_id: null,
            has_itinerary: true,
            created_at: 1765000000,
            updated_at: 1765000000,
          },
        ],
        activeThreadId: null,
        loading: false,
      },
    })
    expect(wrapper.get('[data-testid="history-trip-meta"]').text()).toContain('2026-12-22 出发 · 3 天')
  })

  it('test_timeline_tab_renders_unscheduled_pois_and_emits_replace', async () => {
    const itinerary = makeItinerary()
    itinerary.unscheduled_pois = [
      {
        poi: makePoi({ poi_id: 'poi-alt', name: '宋城千古情' }),
        reason: 'capacity_limit',
        reason_detail: '第 1 天节奏容量上限为 330 分钟，暂移入备选池',
      },
    ]

    const wrapper = mount(TimelineTab, {
      props: {
        itinerary,
        selectedDayIndex: 1,
        selectedPoiId: null,
      },
    })

    const section = wrapper.get('[data-testid="unscheduled-pois-section"]')
    expect(section.text()).toContain('宋城千古情')
    expect(section.text()).toContain('节奏容量上限')
    expect(section.text()).toContain('330 分钟')

    await wrapper.get('[data-testid="replace-unscheduled-btn"]').trigger('click')
    expect(wrapper.emitted('replace-unscheduled-poi')?.[0]?.[0]).toEqual({
      poiName: '宋城千古情',
      dayIndex: 1,
    })
  })

  it('test_itinerary_header_diff_undo_pace_variants_and_export_events', async () => {
    const itinerary = makeItinerary()
    itinerary.pace_variants = [
      {
        pace: 'relaxed',
        label: '从容版',
        total_stops: 4,
        avg_stops_per_day: 2.0,
        avg_end_minute: 1020,
        total_transit_min: 35,
        unscheduled_count: 1,
        is_current: false,
      },
      {
        pace: 'balanced',
        label: '均衡版',
        total_stops: 6,
        avg_stops_per_day: 3.0,
        avg_end_minute: 1140,
        total_transit_min: 50,
        unscheduled_count: 0,
        is_current: true,
      },
    ]

    const wrapper = mount(ItineraryHeader, {
      props: {
        itinerary,
        activeTab: 'timeline',
        latestDiff: {
          summary: '已更新 Day 1：加入「灵隐寺」',
          changedDays: [1],
          unchangedDays: [2],
          changedPoiIds: ['poi-new'],
          removedNames: [],
        },
        canUndo: true,
      },
    })

    expect(wrapper.get('[data-testid="visual-diff-banner"]').text()).toContain('灵隐寺')
    await wrapper.get('[data-testid="undo-edit-btn"]').trigger('click')
    expect(wrapper.emitted('undo')).toHaveLength(1)

    await wrapper.get('[data-testid="pace-variant-relaxed"]').trigger('click')
    expect(wrapper.emitted('switch-pace')?.[0]).toEqual(['relaxed'])

    await wrapper.get('[data-testid="export-ics-btn"]').trigger('click')
    expect(wrapper.emitted('export-ics')).toHaveLength(1)

    await wrapper.get('[data-testid="print-pdf-btn"]').trigger('click')
    expect(wrapper.emitted('print-pdf')).toHaveLength(1)
  })

  it('test_timeline_tab_quick_edit_amap_nav_updated_badge_and_refresh_summary', async () => {
    const itinerary = makeItinerary()
    const firstPoiId = itinerary.days[0].stops[0].poi.poi_id
    itinerary.summary_markdown = '旧的手账笔录'
    itinerary.unscheduled_pois = [
      {
        poi: makePoi({ poi_id: 'poi-alt', name: '宋城千古情' }),
        reason: 'capacity_limit',
      },
    ]

    const wrapper = mount(TimelineTab, {
      props: {
        itinerary,
        selectedDayIndex: 1,
        selectedPoiId: null,
        changedPoiIds: [firstPoiId],
        summaryStale: true,
      },
    })

    expect(wrapper.get('[data-testid="stop-updated-badge"]').text()).toBe('已更新')
    expect(wrapper.get('[data-testid="stop-amap-nav-link"]').attributes('href')).toContain(
      'https://uri.amap.com/marker?',
    )

    await wrapper.get('[data-testid="quick-remove-stop-btn"]').trigger('click')
    expect(wrapper.emitted('quick-edit')?.[0]?.[0]).toEqual({
      action: 'remove_stop',
      day_index: 1,
      poi_id: firstPoiId,
    })

    await wrapper.get('[data-testid="quick-insert-unscheduled-btn"]').trigger('click')
    expect(wrapper.emitted('quick-edit')?.[1]?.[0]).toEqual({
      action: 'insert_unscheduled',
      day_index: 1,
      poi_id: 'poi-alt',
    })

    await wrapper.get('[data-testid="refresh-summary-btn"]').trigger('click')
    expect(wrapper.emitted('refresh-summary')).toHaveLength(1)
  })

  it('test_printable_journal_renders_safe_markdown_without_raw_symbols', () => {
    const itinerary = makeItinerary()
    itinerary.summary_markdown =
      '### 行程亮点\n\n推荐 **西湖断桥** 晨游。<script>alert(1)</script>'

    const wrapper = mount(PrintableJournal, {
      props: { itinerary },
    })

    const html = wrapper.html()
    expect(wrapper.find('h3').text()).toBe('行程亮点')
    expect(wrapper.find('strong').text()).toBe('西湖断桥')
    expect(html).not.toContain('### ')
    expect(html).not.toContain('**西湖断桥**')
    expect(html).not.toContain('<script>')
  })

  it('test_history_drawer_hides_empty_off_topic_chat_shells', () => {
    const wrapper = mount(TripHistoryDrawer, {
      props: {
        open: true,
        trips: [
          {
            thread_id: 't-shell',
            parent_thread_id: null,
            title: '新行程',
            destination: null,
            status: 'completed',
            active_run_id: null,
            has_itinerary: false,
            created_at: 1700000000,
            updated_at: 1700000100,
          },
          {
            thread_id: 't-real',
            parent_thread_id: null,
            title: '杭州之旅',
            destination: '杭州',
            start_date: '2026-12-22',
            days: 3,
            status: 'completed',
            active_run_id: null,
            has_itinerary: true,
            created_at: 1700000000,
            updated_at: 1700000200,
          },
        ],
        activeThreadId: 't-real',
        loading: false,
      },
    })

    const items = wrapper.findAll('[data-testid="history-trip-item"]')
    expect(items).toHaveLength(1)
    expect(items[0].text()).toContain('杭州')
    expect(wrapper.text()).not.toContain('新行程')
  })

  it('test_history_drawer_hides_empty_shell_even_when_active', () => {
    const wrapper = mount(TripHistoryDrawer, {
      props: {
        open: true,
        trips: [
          {
            thread_id: 't-shell-active',
            parent_thread_id: null,
            title: '新行程',
            destination: null,
            status: 'completed',
            active_run_id: null,
            has_itinerary: false,
            created_at: 1700000000,
            updated_at: 1700000100,
          },
        ],
        activeThreadId: 't-shell-active',
        loading: false,
      },
    })
    expect(wrapper.findAll('[data-testid="history-trip-item"]')).toHaveLength(0)
  })

  it('test_itinerary_header_keeps_undo_btn_visible_without_latest_diff_for_multi_undo', async () => {
    const itinerary = makeItinerary()
    const wrapper = mount(ItineraryHeader, {
      props: {
        itinerary,
        activeTab: 'timeline',
        latestDiff: null,
        canUndo: true,
        undoCount: 2,
      },
    })
    const btn = wrapper.get('[data-testid="undo-edit-btn"]')
    expect(btn.text()).toContain('剩2步')
    await btn.trigger('click')
    expect(wrapper.emitted('undo')).toHaveLength(1)
  })

  it('test_daystrip_header_title_nowrap_and_timeline_stop_no_nested_buttons', () => {
    const itinerary = makeItinerary()
    const stripWrapper = mount(DayStrip, {
      props: {
        itinerary,
        selectedDayIndex: 1,
        selectedPoiId: null,
        expanded: false,
      },
    })
    expect(stripWrapper.html()).toContain('whitespace-nowrap')

    const timelineWrapper = mount(TimelineTab, {
      props: {
        itinerary,
        selectedDayIndex: 1,
        selectedPoiId: null,
      },
    })
    expect(timelineWrapper.find('button button').exists()).toBe(false)
    expect(timelineWrapper.find('[role="button"] button').exists()).toBe(false)
  })

  it('test_bottom_sheet_free_drag_ratio_without_percentage_labels', async () => {
    const prevH = window.innerHeight
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 800 })
    try {
      const wrapper = mount(BottomSheet, {
        props: {
          heightRatio: 0.54,
          title: '杭州 3日手账',
        },
        slots: {
          default: '<div>手账内容</div>',
        },
      })

      // 绝不显示任何百分比或比例数字
      expect(wrapper.text()).not.toMatch(/%/)
      expect(wrapper.text()).not.toContain('20%')
      expect(wrapper.text()).not.toContain('55%')
      expect(wrapper.text()).not.toContain('92%')

      // 拖拽手柄自由连续调节高度
      const handle = wrapper.get('[data-testid="bottom-sheet-drag-handle"]')
      await handle.trigger('pointerdown', { clientY: 400, pointerId: 1 })
      window.dispatchEvent(new MouseEvent('pointermove', { clientY: 280 }))
      window.dispatchEvent(new MouseEvent('pointerup'))

      const dragEmits = wrapper.emitted('update:heightRatio') as number[][] | undefined
      expect(dragEmits?.length).toBeGreaterThanOrEqual(1)
      const nextRatio = dragEmits![0][0]
      expect(nextRatio).toBeCloseTo(0.69, 2)
      expect(nextRatio).toBeGreaterThan(0.54)
      expect(nextRatio).toBeLessThan(0.9)

      // 键盘滑块连续微调
      const slider = wrapper.get('[role="slider"]')
      await slider.trigger('keydown', { key: 'ArrowUp' })
      await slider.trigger('keydown', { key: 'ArrowDown' })
      expect((wrapper.emitted('update:heightRatio') as number[][]).length).toBeGreaterThanOrEqual(3)

      // 右侧纯图标按钮切换档位且不含百分比文字
      const toggleBtn = wrapper.get('[data-testid="bottom-sheet-toggle-btn"]')
      expect(toggleBtn.text()).toBe('')
      await toggleBtn.trigger('click')
      const lastEmitted = (wrapper.emitted('update:heightRatio') as number[][]).at(-1)![0]
      expect(lastEmitted).toBeGreaterThan(0.54)
      wrapper.unmount()
    } finally {
      Object.defineProperty(window, 'innerHeight', { configurable: true, value: prevH })
    }
  })
})
