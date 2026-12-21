import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import Hitl1Card from '../Hitl1Card.vue'
import Hitl2Card from '../Hitl2Card.vue'
import ConflictMediationCard from '../ConflictMediationCard.vue'
import TopBar from '../TopBar.vue'
import TripHistoryDrawer from '../TripHistoryDrawer.vue'
import WorkerProgressCard from '../WorkerProgressCard.vue'
import ChatPanel from '../ChatPanel.vue'
import Cover from '../Cover.vue'
import type {
  ConflictMediationPayload,
  HITL1Payload,
  HITL2Payload,
  HealthResponse,
  SseNodeUpdateEvent,
  TripSummaryDTO,
} from '../../types/api'

const EMOJI_RE = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u

describe('Hitl1Card', () => {
  it('test_hitl1_card_renders_confidence_bands_and_emits_confirm_payload_with_computed_days', async () => {
    const payload: HITL1Payload = {
      prompt_message: '请选择出行日期窗口并确认出发地',
      suggested_origin_city: '上海',
      destinations: [
        {
          city: '杭州',
          reason: '气候宜人，适合漫步西湖',
          best_window: {
            start_date: '2026-05-01',
            end_date: '2026-05-03',
            score: 92,
            confidence: 'medium',
            rainy_days: 0,
            reason: '多云为主，温度舒适',
            weather_days: [],
          },
          estimated_budget_cny: 2400,
          highlights: ['西湖', '灵隐寺'],
        },
        {
          city: '成都',
          reason: '美食丰富，熊猫基地适合休闲游',
          best_window: {
            start_date: '2026-05-10',
            end_date: '2026-05-13',
            score: 85,
            confidence: 'climate_only',
            rainy_days: 1,
            reason: '历史气候温和',
            weather_days: [],
          },
          estimated_budget_cny: 2800,
          highlights: ['大熊猫基地', '宽窄巷子'],
        },
      ],
      date_windows: [
        {
          start_date: '2026-05-01',
          end_date: '2026-05-03',
          score: 92,
          confidence: 'medium',
          rainy_days: 0,
          reason: '五一假期天气较稳定',
          weather_days: [],
        },
        {
          start_date: '2026-05-10',
          end_date: '2026-05-13',
          score: 85,
          confidence: 'climate_only',
          rainy_days: 1,
          reason: '气候温和微雨',
          weather_days: [],
        },
      ],
    }

    const wrapper = mount(Hitl1Card, {
      props: { payload },
    })

    const text = wrapper.text()
    expect(text).toContain('出发前，先确认三件事')
    expect(text).toContain('远期气象参考')
    expect(text).toContain('92分')

    const originInput = wrapper.find<HTMLInputElement>('[data-testid="hitl1-origin-input"]')
    expect(originInput.element.value).toBe('上海')
    await originInput.setValue('苏州')

    const destCards = wrapper.findAll('[data-testid="hitl1-dest-option"]')
    expect(destCards).toHaveLength(2)
    await destCards[1].trigger('click')
    expect(wrapper.text()).toContain('仅气候参考')
    expect(wrapper.text()).toContain('85分')

    const windowRadios = wrapper.findAll<HTMLInputElement>('[data-testid="hitl1-window-radio"]')
    expect(windowRadios).toHaveLength(2)
    await windowRadios[1].setValue(true)

    await wrapper.find('[data-testid="hitl1-confirm-btn"]').trigger('click')

    const emitted = wrapper.emitted('submit')
    expect(emitted).toBeTruthy()
    expect(emitted![0][0]).toEqual({
      action: 'confirm',
      destination: '成都',
      start_date: '2026-05-10',
      days: 4,
      origin_city: '苏州',
    })
  })
})

describe('Hitl2Card', () => {
  const baseHitl2Payload: HITL2Payload = {
    pois: [
      {
        poi_id: 'poi-1',
        name: '西湖风景名胜区',
        city: '杭州',
        address: '西湖区龙井路1号',
        location: { lng: 120.14, lat: 30.25 },
        category: 'scenic',
        rating: 4.9,
        open_window: { open_minute: 0, close_minute: 1440 },
        closed_weekdays: [],
        suggested_duration_min: 180,
        estimated_cost_cny: 0,
        price_source: 'amap_verified',
        price_confidence: 'high',
        priority: 5,
        indoor: false,
        source: 'amap_mcp',
        raw_metadata: {},
      },
      {
        poi_id: 'poi-2',
        name: '浙江省博物馆',
        city: '杭州',
        address: '西湖区孤山路25号',
        location: { lng: 120.145, lat: 30.254 },
        category: 'museum',
        rating: null,
        open_window: { open_minute: 540, close_minute: 1020 },
        closed_weekdays: [1],
        suggested_duration_min: 120,
        estimated_cost_cny: 40,
        price_source: 'default_heuristic',
        price_confidence: 'low',
        priority: 3,
        indoor: true,
        source: 'amap_mcp',
        raw_metadata: {},
      },
    ],
    hotels: [
      {
        poi_id: 'hotel-1',
        name: '西湖国宾馆',
        city: '杭州',
        address: '杨公堤18号',
        location: { lng: 120.13, lat: 30.24 },
        category: 'hotel',
        rating: 4.9,
        open_window: { open_minute: 0, close_minute: 1440 },
        closed_weekdays: [],
        suggested_duration_min: 30,
        estimated_cost_cny: 1200,
        price_source: 'llm_estimated',
        price_confidence: 'medium',
        priority: 4,
        indoor: true,
        source: 'amap_mcp',
        raw_metadata: { distance_center_km: 2.3 },
      },
    ],
    default_hotel_id: 'hotel-1',
    dietary_options: ['不吃辣', '素食'],
    validation_errors: ['自定义景点「不存在景点」在杭州地图真值库中未找到匹配实体'],
  }

  it('test_hitl2_card_displays_validation_errors_and_emits_custom_pois', async () => {
    const wrapper = mount(Hitl2Card, {
      props: { payload: baseHitl2Payload },
    })

    const errorBanner = wrapper.find('[data-testid="hitl2-validation-errors"]')
    expect(errorBanner.exists()).toBe(true)
    expect(errorBanner.text()).toContain('不存在景点')

    // rating 为 null 时显示 "—"；default_heuristic 显示手写体 "约"
    expect(wrapper.text()).toContain('—')
    expect(wrapper.text()).toContain('约')
    expect(wrapper.text()).toContain('距中心 2.3 km')

    const customPoiInput = wrapper.find<HTMLInputElement>(
      '[data-testid="hitl2-custom-pois-input"]',
    )
    await customPoiInput.setValue('灵隐寺, 九溪烟树')

    const customHotelInput = wrapper.find<HTMLInputElement>(
      '[data-testid="hitl2-custom-hotel-input"]',
    )
    await customHotelInput.setValue('湖滨银泰酒店')

    const dietaryButtons = wrapper.findAll('[data-testid="hitl2-dietary-chip"]')
    expect(dietaryButtons[0].attributes('aria-pressed')).toBe('true')
    expect(dietaryButtons[1].attributes('aria-pressed')).toBe('true')
    await dietaryButtons[1].trigger('click')
    expect(dietaryButtons[1].attributes('aria-pressed')).toBe('false')

    await wrapper.find('[data-testid="hitl2-confirm-btn"]').trigger('click')

    const emitted = wrapper.emitted('submit')
    expect(emitted).toBeTruthy()
    expect(emitted![0][0]).toEqual({
      action: 'confirm',
      selected_poi_ids: ['poi-1', 'poi-2'],
      custom_pois: ['灵隐寺', '九溪烟树'],
      selected_hotel_id: 'hotel-1',
      custom_hotel: '湖滨银泰酒店',
      dietary_restrictions: ['不吃辣'],
    })
  })

  it('test_bug004_and_bug013_preserves_selection_on_validation_retry_and_guards_empty_pois', async () => {
    const initialPayload: HITL2Payload = {
      ...baseHitl2Payload,
      validation_errors: [],
    }
    const wrapper = mount(Hitl2Card, {
      props: { payload: initialPayload },
    })

    const checkboxes = wrapper.findAll<HTMLInputElement>('input[type="checkbox"]')
    await checkboxes[0].setValue(false)
    const dietaryButtons = wrapper.findAll('[data-testid="hitl2-dietary-chip"]')
    await dietaryButtons[1].trigger('click')

    await wrapper.setProps({
      payload: {
        ...initialPayload,
        validation_errors: ['自定义景点「火星环形山」未找到'],
      },
    })
    expect(checkboxes[0].element.checked).toBe(false)
    expect(checkboxes[1].element.checked).toBe(true)
    expect(dietaryButtons[0].attributes('aria-pressed')).toBe('true')
    expect(dietaryButtons[1].attributes('aria-pressed')).toBe('false')

    await checkboxes[1].setValue(false)
    expect(wrapper.find('[data-testid="hitl2-empty-poi-hint"]').exists()).toBe(true)
    const confirmBtn = wrapper.find<HTMLButtonElement>('[data-testid="hitl2-confirm-btn"]')
    expect(confirmBtn.element.disabled).toBe(true)

    await wrapper.find('[data-testid="hitl2-custom-pois-input"]').setValue('雷峰塔')
    expect(confirmBtn.element.disabled).toBe(false)
    await confirmBtn.trigger('click')
    expect(wrapper.emitted('submit')?.[0]?.[0]).toMatchObject({
      action: 'confirm',
      selected_poi_ids: [],
      custom_pois: ['雷峰塔'],
      dietary_restrictions: ['不吃辣'],
    })
  })

  it('test_bug014_hitl1_switches_per_city_date_windows_and_computes_days', async () => {
    const payload: HITL1Payload = {
      prompt_message: '多城推荐确认',
      suggested_origin_city: '上海',
      destinations: [
        {
          city: '杭州',
          reason: '西湖春游',
          best_window: {
            start_date: '2026-05-01',
            end_date: '2026-05-03',
            score: 90,
            confidence: 'high',
            rainy_days: 0,
            reason: '杭州晴朗',
            weather_days: [],
          },
          date_windows: [
            {
              start_date: '2026-05-01',
              end_date: '2026-05-03',
              score: 90,
              confidence: 'high',
              rainy_days: 0,
              reason: '杭州窗口一',
              weather_days: [],
            },
          ],
          estimated_budget_cny: 2500,
          highlights: ['西湖'],
        },
        {
          city: '成都',
          reason: '熊猫美食',
          best_window: {
            start_date: '2026-05-06',
            end_date: '2026-05-09',
            score: 88,
            confidence: 'medium',
            rainy_days: 0,
            reason: '成都窗口一',
            weather_days: [],
          },
          date_windows: [
            {
              start_date: '2026-05-06',
              end_date: '2026-05-09',
              score: 88,
              confidence: 'medium',
              rainy_days: 0,
              reason: '成都窗口一',
              weather_days: [],
            },
            {
              start_date: '2026-05-12',
              end_date: '2026-05-15',
              score: 82,
              confidence: 'climate_only',
              rainy_days: 1,
              reason: '成都窗口二',
              weather_days: [],
            },
          ],
          estimated_budget_cny: 2800,
          highlights: ['大熊猫'],
        },
      ],
      date_windows: [],
    }

    const wrapper = mount(Hitl1Card, { props: { payload } })
    expect(wrapper.text()).toContain('杭州窗口一')
    expect(wrapper.text()).not.toContain('成都窗口二')

    const destCards = wrapper.findAll('[data-testid="hitl1-dest-option"]')
    await destCards[1].trigger('click')
    expect(wrapper.text()).toContain('成都窗口一')
    expect(wrapper.text()).toContain('成都窗口二')

    await wrapper.find('[data-testid="hitl1-confirm-btn"]').trigger('click')

    expect(wrapper.emitted('submit')?.[0]?.[0]).toEqual({
      action: 'confirm',
      destination: '成都',
      start_date: '2026-05-06',
      days: 4,
      origin_city: '上海',
    })
  })

  it('test_hitl2_revise_emits_revise_action_with_message', async () => {
    const wrapper = mount(Hitl2Card, {
      props: {
        payload: {
          ...baseHitl2Payload,
          validation_errors: [],
        },
      },
    })

    expect(wrapper.find('[data-testid="hitl2-validation-errors"]').exists()).toBe(false)

    await wrapper.findAll('button').find((b) => b.text().includes('我想换个想法'))!.trigger('click')
    const reviseInput = wrapper.find<HTMLInputElement>('[data-testid="hitl2-revise-input"]')
    await reviseInput.setValue('把酒店换成西湖湖滨地铁站附近')
    await wrapper.find('[data-testid="hitl2-revise-btn"]').trigger('click')

    const emitted = wrapper.emitted('submit')
    expect(emitted).toBeTruthy()
    expect(emitted![0][0]).toEqual({
      action: 'revise',
      message: '把酒店换成西湖湖滨地铁站附近',
    })
  })
})

describe('TopBar', () => {
  it('test_topbar_renders_stamp_mode_badges_without_emoji', () => {
    const health: HealthResponse = {
      status: 'ok',
      modes: {
        llm: 'mock',
        amap: 'live',
        weather: 'mock',
        search: 'live',
      },
      cache_stats: {
        amap: { hits: 8, misses: 2, total: 10, hit_rate: 0.8 },
      },
      recovered_stale_runs: 0,
    }

    const wrapper = mount(TopBar, {
      props: {
        tripTitle: '杭州三日人文游',
        health,
        isStreaming: false,
      },
    })

    const text = wrapper.text()
    expect(text).toContain('旅程簿')
    expect(text).toContain('LLM')
    expect(text).toContain('地图')
    expect(text).toContain('天气')
    expect(text).toContain('搜索')
    expect(text).toContain('模拟')
    expect(text).toContain('实时')
    expect(EMOJI_RE.test(wrapper.html())).toBe(false)
    expect(wrapper.find('button[aria-label="历史行程"]').exists()).toBe(true)
    expect(wrapper.find('button[aria-label="偏好设置"]').exists()).toBe(true)
    expect(wrapper.find('button[aria-label="运行观测"]').exists()).toBe(true)
  })
})

describe('Cover, TripHistoryDrawer, WorkerProgressCard, and ChatPanel', () => {
  it('renders Cover with lined input, sticky notes, and recent trips', async () => {
    const trips: TripSummaryDTO[] = [
      {
        thread_id: 't-1',
        parent_thread_id: null,
        title: '杭州慢游',
        destination: '杭州',
        status: 'completed',
        active_run_id: null,
        has_itinerary: true,
        created_at: 1700000000,
        updated_at: 1700003600,
      },
    ]
    const wrapper = mount(Cover, { props: { trips } })
    expect(wrapper.text()).toContain('这次，想去哪里？')
    expect(wrapper.text()).toContain('继续翻阅')
    expect(wrapper.text()).toContain('杭州')

    const notes = wrapper.findAll('[data-testid="chat-starter-chip"]')
    expect(notes).toHaveLength(3)
    await notes[0].trigger('click')
    const input = wrapper.get<HTMLTextAreaElement>('[data-testid="cover-input"]')
    expect(input.element.value).toContain('杭州')
    await wrapper.get('form').trigger('submit.prevent')
    expect(wrapper.emitted('send')?.[0]?.[0]).toContain('杭州')
  })

  it('renders parent_thread_id derived badge and emits select/delete in TripHistoryDrawer', async () => {
    const trips: TripSummaryDTO[] = [
      {
        thread_id: 'thread-child-1',
        parent_thread_id: 'thread-parent-0',
        title: '改去成都四日游',
        destination: '成都',
        status: 'completed',
        active_run_id: null,
        has_itinerary: true,
        created_at: 1700000000,
        updated_at: 1700003600,
      },
    ]

    const wrapper = mount(TripHistoryDrawer, {
      props: {
        open: true,
        trips,
        activeThreadId: 'thread-child-1',
        loading: false,
      },
    })

    expect(wrapper.text()).toContain('重开派生')
    expect(wrapper.text()).toContain('成都')

    const selectBtn = wrapper.find('[data-testid="history-trip-select-btn"]')
    await wrapper.find('button[aria-label="更多操作"]').trigger('click')
    const deleteBtn = wrapper.find('[data-testid="history-delete-btn"]')
    expect(deleteBtn.exists()).toBe(true)

    await deleteBtn.trigger('click')
    expect(wrapper.emitted('delete-trip')).toBeUndefined()
    expect(wrapper.find('[data-testid="history-delete-confirm-bar"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('级联删除')

    await wrapper.find('[data-testid="history-delete-cancel-btn"]').trigger('click')
    expect(wrapper.emitted('delete-trip')).toBeUndefined()

    await wrapper.find('button[aria-label="更多操作"]').trigger('click')
    await wrapper.find('[data-testid="history-delete-btn"]').trigger('click')
    await wrapper.find('[data-testid="history-delete-confirm-btn"]').trigger('click')
    expect(wrapper.emitted('delete-trip')?.[0]).toEqual(['thread-child-1'])
    expect(wrapper.emitted('select-trip')).toBeUndefined()

    await wrapper.setProps({ error: '删除行程失败：请重试' })
    expect(wrapper.find('[data-testid="history-error-alert"]').text()).toContain('删除行程失败')
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('close')).toHaveLength(1)

    await selectBtn.trigger('click')
    expect(wrapper.emitted('select-trip')?.[0]).toEqual(['thread-child-1'])
    wrapper.unmount()
  })

  it('test_bug009_and_bug020_chat_panel_renders_rich_safe_markdown_and_respects_scroll_position', async () => {
    const wrapper = mount(ChatPanel, {
      props: {
        messages: [
          {
            role: 'assistant',
            content:
              '#### 行程总览\n---\n> 温馨提示\n| 日期 | 站点 |\n|---|---|\n| Day 1 | **[西湖攻略](https://example.com/hz)** |',
          },
        ],
        nodeUpdates: [],
        pendingInterrupt: null,
        streamingText: '',
        streamError: null,
        isStreaming: true,
        isCancelling: false,
        hasItinerary: false,
      },
    })

    expect(wrapper.find('h4').text()).toBe('行程总览')
    expect(wrapper.find('hr').exists()).toBe(true)
    expect(wrapper.find('blockquote').text()).toContain('温馨提示')
    expect(wrapper.find('table').exists()).toBe(true)
    expect(wrapper.find('strong a').attributes('href')).toBe('https://example.com/hz')

    const scroller = wrapper.get('[data-testid="chat-scroll-container"]').element as HTMLElement
    Object.defineProperty(scroller, 'scrollHeight', { value: 1000, configurable: true })
    Object.defineProperty(scroller, 'clientHeight', { value: 400, configurable: true })
    scroller.scrollTop = 100
    await wrapper.get('[data-testid="chat-scroll-container"]').trigger('scroll')

    await wrapper.setProps({ streamingText: '第一段流式输出...' })
    expect(scroller.scrollTop).toBe(100)
  })

  it('renders parallel pencil lines and speedup summary in WorkerProgressCard', () => {
    const nodes: SseNodeUpdateEvent[] = [
      {
        type: 'node_update',
        seq: 1,
        run_id: 'run-1',
        thread_id: 'thread-1',
        node: 'worker_pois',
        worker_id: 'worker_pois',
        status: 'completed',
        elapsed_ms: 1200,
        summary: '已对齐 12 个景点',
      },
      {
        type: 'node_update',
        seq: 2,
        run_id: 'run-1',
        thread_id: 'thread-1',
        node: 'worker_hotels',
        worker_id: 'worker_hotels',
        status: 'completed',
        elapsed_ms: 800,
        summary: '已检索核心商圈酒店',
      },
    ]

    const wrapper = mount(WorkerProgressCard, {
      props: { nodes, isStreaming: false },
    })

    expect(wrapper.text()).toContain('景点')
    expect(wrapper.text()).toContain('1200 ms')
    expect(wrapper.text()).toContain('三路并行，最长 1.2s，节省约 40%')
    expect(wrapper.find('.tabular-nums').exists()).toBe(true)
  })

  it('renders safe markdown without v-html in ChatPanel', () => {
    const wrapper = mount(ChatPanel, {
      props: {
        messages: [
          {
            role: 'assistant',
            content: '点击[危险链接](javascript:alert(1))和[安全链接](https://example.com)',
          },
        ],
        nodeUpdates: [],
        pendingInterrupt: null,
        streamingText: '',
        streamError: null,
        isStreaming: false,
        isCancelling: false,
        hasItinerary: true,
      },
    })

    const links = wrapper.findAll('a')
    expect(links).toHaveLength(1)
    expect(links[0].attributes('href')).toBe('https://example.com')
    expect(links[0].attributes('rel')).toBe('noopener noreferrer')
    expect(wrapper.html()).not.toContain('javascript:alert')
  })

  it('renders hotel price badge and sanitized dual links in Hitl2Card', () => {
    const payload: HITL2Payload = {
      pois: [],
      hotels: [
        {
          poi_id: 'B0FFFAKA5A',
          name: '柠莱酒店(杭州店)',
          city: '杭州',
          address: '文渊路295号',
          location: { lng: 120.33, lat: 30.31 },
          category: 'hotel',
          rating: 4.5,
          open_window: { open_minute: 0, close_minute: 1440 },
          closed_weekdays: [],
          suggested_duration_min: 30,
          estimated_cost_cny: 158,
          price_source: 'amap_verified',
          price_confidence: 'high',
          priority: 4,
          indoor: true,
          source: 'amap_mcp',
          detail_url: 'javascript:alert(1)',
          booking_url: 'https://hotels.ctrip.com/hotels/list?keyword=hangzhou',
          raw_metadata: {},
        },
      ],
      default_hotel_id: 'B0FFFAKA5A',
      dietary_options: [],
      validation_errors: [],
    }

    const wrapper = mount(Hitl2Card, { props: { payload } })
    expect(wrapper.get('[data-testid="hitl2-hotel-price"]').text()).toContain('¥158/晚')
    expect(wrapper.text()).toContain('高德核验')

    const amapLink = wrapper.get('[data-testid="hitl2-hotel-amap-link"]')
    expect(amapLink.attributes('href')).toBe('https://ditu.amap.com/place/B0FFFAKA5A')
    expect(amapLink.attributes('rel')).toBe('noopener noreferrer')
    expect(wrapper.html()).not.toContain('javascript:alert')

    const bookingLink = wrapper.get('[data-testid="hitl2-hotel-booking-link"]')
    const bookingHref = bookingLink.attributes('href') ?? ''
    expect(bookingHref.startsWith('https://hotels.ctrip.com/hotels/list?')).toBe(true)
    expect(bookingHref).toContain('cityId=17')
    expect(bookingHref).toContain('searchWord=')
    expect(bookingHref).toContain('directSearch=1')
    expect(bookingHref).toContain('old=1')
    expect(bookingLink.attributes('target')).toBe('_blank')
    expect(bookingLink.attributes('referrerpolicy')).toBe('no-referrer')

    const fallbackPayload: HITL2Payload = {
      ...payload,
      hotels: [
        {
          ...payload.hotels[0],
          poi_id: 'H_EST',
          estimated_cost_cny: 420,
          price_source: 'default_heuristic',
          price_confidence: 'low',
        },
      ],
      default_hotel_id: 'H_EST',
    }
    const fallbackWrapper = mount(Hitl2Card, { props: { payload: fallbackPayload } })
    expect(fallbackWrapper.get('[data-testid="hitl2-hotel-price"]').text()).toContain('参考 ¥')
    expect(fallbackWrapper.text()).toContain('参考区间(非实时)')
  })

  it('test_hitl2_hotel_card_avoids_label_wrap_clicks_stop_propagation_and_shows_badges', async () => {
    const payload: HITL2Payload = {
      pois: [
        {
          poi_id: 'P1',
          name: '西湖风景名胜区',
          city: '杭州',
          address: '龙井路1号',
          location: { lng: 120.14, lat: 30.24 },
          category: 'scenic',
          rating: 4.8,
          open_window: { open_minute: 0, close_minute: 1440 },
          closed_weekdays: [],
          suggested_duration_min: 120,
          estimated_cost_cny: 0,
          price_source: 'amap_verified',
          price_confidence: 'high',
          priority: 5,
          indoor: false,
          source: 'amap_mcp',
          detail_url: '',
          booking_url: '',
          raw_metadata: {},
        },
      ],
      hotels: [
        {
          poi_id: 'H1',
          name: '杭州湖滨高分酒店',
          city: '杭州',
          address: '湖滨路10号',
          location: { lng: 120.16, lat: 30.25 },
          category: 'hotel',
          rating: 4.8,
          open_window: { open_minute: 0, close_minute: 1440 },
          closed_weekdays: [],
          suggested_duration_min: 30,
          estimated_cost_cny: 450,
          price_source: 'amap_verified',
          price_confidence: 'high',
          priority: 5,
          indoor: true,
          source: 'amap_mcp',
          detail_url: 'https://ditu.amap.com/place/H1',
          booking_url: 'https://hotels.ctrip.com/hotels/list?city=17&keyword=H1',
          raw_metadata: {},
        },
        {
          poi_id: 'H2',
          name: '杭州西溪性价比酒店',
          city: '杭州',
          address: '文一西路20号',
          location: { lng: 120.08, lat: 30.28 },
          category: 'hotel',
          rating: 4.5,
          open_window: { open_minute: 0, close_minute: 1440 },
          closed_weekdays: [],
          suggested_duration_min: 30,
          estimated_cost_cny: 320,
          price_source: 'amap_verified',
          price_confidence: 'high',
          priority: 4,
          indoor: true,
          source: 'amap_mcp',
          detail_url: 'https://ditu.amap.com/place/H2',
          booking_url: 'https://hotels.ctrip.com/hotels/list?city=17&keyword=H2',
          raw_metadata: {},
        },
      ],
      default_hotel_id: 'H1',
      dietary_options: [],
      validation_errors: [],
    }

    const wrapper = mount(Hitl2Card, { props: { payload } })
    expect(wrapper.text()).toContain('以携程评分与口碑为主 · 优先知名连锁酒店')
    expect(wrapper.text()).toContain('综合优选')
    expect(wrapper.text()).toContain('高性价比')

    const cards = wrapper.findAll('[role="radio"]')
    expect(cards).toHaveLength(2)
    expect(cards[0].element.tagName.toLowerCase()).not.toBe('label')
    expect(cards[0].attributes('aria-checked')).toBe('true')
    expect(cards[1].attributes('aria-checked')).toBe('false')

    // 点击第二张酒店的携程查价外链时，禁止冒泡触发现有选中酒店切换
    const secondBookingLink = cards[1].get('[data-testid="hitl2-hotel-booking-link"]')
    expect(secondBookingLink.attributes('referrerpolicy')).toBe('no-referrer')
    await secondBookingLink.trigger('click')
    expect(cards[0].attributes('aria-checked')).toBe('true')
    expect(cards[1].attributes('aria-checked')).toBe('false')
  })

  it('test_conflict_mediation_card_renders_options_and_emits_select_or_keep', async () => {
    const payload: ConflictMediationPayload = {
      conflict_summary: '检测到第 1 天为周一，故宫博物院闭馆导致排程冲突。',
      violations: [
        {
          code: 'CLOSED_ON_WEEKDAY',
          severity: 'error',
          day_index: 1,
          poi_name: '故宫博物院',
          message: '故宫博物院周一全天闭馆',
        },
      ],
      options: [
        {
          option_id: 'opt_shift_date',
          title: '顺延出发日至 2026-12-08',
          description: '将行程整体顺延 1 天避开周一闭馆日。',
          impact_summary: '出发日调整为 2026-12-08',
          recommended: true,
          patch: { kind: 'shift_start_date', new_start_date: '2026-12-08' },
        },
        {
          option_id: 'opt_replace',
          title: '替换为景山公园与北海公园',
          description: '保留原日期，用同区域全天开放皇家园林替代。',
          impact_summary: '替换故宫博物院',
          recommended: false,
          patch: {
            kind: 'replace_poi',
            replace_from_poi_id: 'M1',
            replace_to_poi_name: '景山公园',
          },
        },
        {
          option_id: 'opt_keep',
          title: '保留当前安排继续生成',
          description: '保留告警直接输出指南。',
          impact_summary: '保留现有安排',
          recommended: false,
          patch: { kind: 'keep_as_is' },
        },
      ],
    }

    const wrapper = mount(ConflictMediationCard, { props: { payload } })
    expect(EMOJI_RE.test(wrapper.text())).toBe(false)
    expect(wrapper.get('[data-testid="conflict-summary"]').text()).toContain('故宫博物院')

    const optionItems = wrapper.findAll('[data-testid="conflict-option-item"]')
    expect(optionItems).toHaveLength(2)
    expect(optionItems[0].attributes('aria-checked')).toBe('true')

    await optionItems[1].trigger('click')
    expect(optionItems[1].attributes('aria-checked')).toBe('true')

    await wrapper.get('[data-testid="conflict-apply-btn"]').trigger('click')
    expect(wrapper.emitted('submit')?.[0]?.[0]).toEqual({
      action: 'select_option',
      option_id: 'opt_replace',
    })

    const keepWrapper = mount(ConflictMediationCard, { props: { payload } })
    await keepWrapper.get('[data-testid="conflict-keep-btn"]').trigger('click')
    expect(keepWrapper.emitted('submit')?.[0]?.[0]).toEqual({
      action: 'keep_as_is',
      option_id: 'opt_keep',
    })
  })

  it('test_chat_panel_renders_conflict_mediation_interrupt_and_forwards_submit', async () => {
    const wrapper = mount(ChatPanel, {
      props: {
        messages: [{ role: 'user', content: '2026-12-07去北京玩1天必去故宫' }],
        nodeUpdates: [],
        pendingInterrupt: {
          interrupt_type: 'conflict',
          validation_errors: [],
          payload: {
            conflict_summary: '周一闭馆导致硬约束无法自动消解。',
            violations: [],
            options: [
              {
                option_id: 'opt_shift_date',
                title: '顺延出发日至 2026-12-08',
                description: '避开闭馆日',
                impact_summary: '出发日变为周二',
                recommended: true,
                patch: { kind: 'shift_start_date', new_start_date: '2026-12-08' },
              },
              {
                option_id: 'opt_keep',
                title: '保留当前安排继续生成',
                description: '不修改直接生成',
                impact_summary: '保留告警',
                recommended: false,
                patch: { kind: 'keep_as_is' },
              },
            ],
          },
        },
        streamingText: '',
        streamError: null,
        isStreaming: false,
      },
    })

    const card = wrapper.find('[data-testid="conflict-mediation-card"]')
    expect(card.exists()).toBe(true)
    await wrapper.get('[data-testid="conflict-apply-btn"]').trigger('click')
    expect(wrapper.emitted('submit-hitl')?.[0]?.[0]).toEqual({
      action: 'select_option',
      option_id: 'opt_shift_date',
    })
  })
})

describe('Hitl2Card ctrip rating & chain hotel priority', () => {
  it('shows ctrip rating and chain brand badge while hiding raw amap rating', () => {
    const payload: HITL2Payload = {
      pois: [
        {
          poi_id: 'P1',
          name: '西湖风景名胜区',
          city: '杭州',
          address: '龙井路1号',
          location: { lng: 120.14, lat: 30.24 },
          category: 'scenic',
          rating: 4.8,
          open_window: { open_minute: 0, close_minute: 1440 },
          closed_weekdays: [],
          suggested_duration_min: 120,
          estimated_cost_cny: 0,
          price_source: 'amap_verified',
          price_confidence: 'high',
          priority: 5,
          indoor: false,
          source: 'amap_mcp',
          detail_url: '',
          booking_url: '',
          raw_metadata: {},
        },
      ],
      hotels: [
        {
          poi_id: 'H_CTRIP',
          name: '全季酒店(西湖湖滨店)',
          city: '杭州',
          address: '延安路100号',
          location: { lng: 120.16, lat: 30.25 },
          category: 'hotel',
          rating: 4.8,
          open_window: { open_minute: 0, close_minute: 1440 },
          closed_weekdays: [],
          suggested_duration_min: 30,
          estimated_cost_cny: 420,
          price_source: 'amap_verified',
          price_confidence: 'high',
          priority: 5,
          indoor: true,
          source: 'amap_mcp',
          detail_url: 'https://ditu.amap.com/place/H_CTRIP',
          booking_url: 'https://hotels.ctrip.com/hotels/list?city=17&keyword=%E5%85%A8%E5%AD%A3',
          raw_metadata: {
            rating_source: 'ctrip',
            ctrip_rating: 4.8,
            is_chain_hotel: true,
            chain_brand: '全季',
          },
        },
        {
          poi_id: 'H_AMAP',
          name: '西湖边不知名旅馆',
          city: '杭州',
          address: '南山路88号',
          location: { lng: 120.15, lat: 30.24 },
          category: 'hotel',
          rating: 4.9,
          open_window: { open_minute: 0, close_minute: 1440 },
          closed_weekdays: [],
          suggested_duration_min: 30,
          estimated_cost_cny: 360,
          price_source: 'amap_verified',
          price_confidence: 'high',
          priority: 4,
          indoor: true,
          source: 'amap_mcp',
          detail_url: 'https://ditu.amap.com/place/H_AMAP',
          booking_url: 'https://hotels.ctrip.com/hotels/list?city=17&keyword=H_AMAP',
          raw_metadata: {
            rating_source: 'amap',
            is_chain_hotel: false,
          },
        },
      ],
      default_hotel_id: 'H_CTRIP',
      dietary_options: [],
      validation_errors: [],
    }

    const wrapper = mount(Hitl2Card, { props: { payload } })
    const cards = wrapper.findAll('[role="radio"]')
    expect(cards).toHaveLength(2)

    const ctripCardText = cards[0].text()
    expect(ctripCardText).toContain('携程 ★4.8')
    expect(ctripCardText).toContain('连锁 · 全季')
    expect(ctripCardText).toContain('携程优选')
    expect(ctripCardText.indexOf('携程查价')).toBeLessThan(ctripCardText.indexOf('高德定位'))

    const amapCardText = cards[1].text()
    expect(amapCardText).toContain('待查携程评分')
    expect(amapCardText).not.toContain('4.9')
  })

  it('displays ctrip_reference price badge without amap label or approximate suffix', () => {
    const payload: HITL2Payload = {
      pois: [],
      hotels: [
        {
          poi_id: 'H_CTRIP_PRICE',
          name: '全季酒店(西湖湖滨店)',
          city: '杭州',
          address: '延安路100号',
          location: { lng: 120.16, lat: 30.25 },
          category: 'hotel',
          rating: 4.8,
          open_window: { open_minute: 0, close_minute: 1440 },
          closed_weekdays: [],
          suggested_duration_min: 30,
          estimated_cost_cny: 420,
          price_source: 'ctrip_reference',
          price_confidence: 'high',
          priority: 5,
          indoor: true,
          source: 'amap_mcp',
          detail_url: 'https://ditu.amap.com/place/H_CTRIP_PRICE',
          booking_url: 'https://hotels.ctrip.com/hotels/list?cityId=17&searchWord=%E5%85%A8%E5%AD%A3',
          raw_metadata: {
            rating_source: 'ctrip',
            ctrip_rating: 4.8,
            is_chain_hotel: true,
            chain_brand: '全季',
          },
        },
      ],
      default_hotel_id: 'H_CTRIP_PRICE',
      dietary_options: [],
      validation_errors: [],
    }

    const wrapper = mount(Hitl2Card, { props: { payload } })
    const priceText = wrapper.get('[data-testid="hitl2-hotel-price"]').text()
    expect(priceText).toBe('¥420/晚')
    expect(priceText).not.toContain('约')
    expect(wrapper.text()).toContain('携程参考')
    expect(wrapper.text()).not.toContain('高德核验')
  })

  it('test_hitl2_renders_indoor_rain_priority_and_closed_weekday_badges', () => {
    const payload: HITL2Payload = {
      pois: [
        {
          poi_id: 'P_MUSEUM',
          name: '浙江省博物馆',
          city: '杭州',
          address: '孤山路25号',
          location: { lng: 120.141, lat: 30.252 },
          category: 'museum',
          rating: 4.9,
          open_window: { open_minute: 540, close_minute: 1020 },
          closed_weekdays: [0],
          suggested_duration_min: 120,
          estimated_cost_cny: 0,
          price_source: 'amap_verified',
          price_confidence: 'high',
          priority: 5,
          indoor: true,
          source: 'mock',
          raw_metadata: {},
        },
        {
          poi_id: 'P_LAKE',
          name: '西湖风景名胜区',
          city: '杭州',
          address: '龙井路1号',
          location: { lng: 120.15, lat: 30.25 },
          category: 'scenic',
          rating: 4.9,
          open_window: { open_minute: 0, close_minute: 1440 },
          closed_weekdays: [],
          suggested_duration_min: 120,
          estimated_cost_cny: 0,
          price_source: 'amap_verified',
          price_confidence: 'high',
          priority: 5,
          indoor: false,
          source: 'mock',
          raw_metadata: {},
        },
      ],
      hotels: [],
      default_hotel_id: null,
      dietary_options: [],
      validation_errors: [],
      has_rainy_days: true,
    }

    const wrapper = mount(Hitl2Card, { props: { payload } })
    expect(wrapper.get('[data-testid="poi-indoor-rain-badge"]').text()).toBe('室内·雨天优先')
    expect(wrapper.get('[data-testid="poi-closed-badge"]').text()).toBe('周一闭馆')
    expect(wrapper.text()).toContain('室外')
    const nameSpans = wrapper.findAll('[data-testid="hitl2-poi-name"]')
    expect(nameSpans).toHaveLength(2)
    expect(nameSpans[0].text()).toBe('浙江省博物馆')
    expect(nameSpans[0].classes()).not.toContain('truncate')
  })

  it('renders Hitl1Card weather legend and Cover sticky notes without nested buttons', () => {
    const hitl1Wrapper = mount(Hitl1Card, {
      props: {
        payload: {
          prompt_message: '请选择目的地与日期',
          destinations: [
            {
              city: '杭州',
              reason: '气候舒适',
              best_window: null,
              estimated_budget_cny: 3000,
              highlights: ['西湖'],
            },
          ],
          date_windows: [
            {
              start_date: '2026-12-22',
              end_date: '2026-12-24',
              score: 88,
              rainy_days: 1,
              confidence: 'high',
              reason: '两天晴好',
              weather_days: [
                {
                  date: '2026-12-22',
                  day_weather: '晴',
                  night_weather: '晴',
                  day_temp: '14',
                  night_temp: '5',
                  temp_min_c: 5,
                  temp_max_c: 14,
                  precipitation_prob: 5,
                  precipitation_mm: 0,
                  confidence: 'high',
                  is_rainy: false,
                  suitability_score: 90,
                },
                {
                  date: '2026-12-23',
                  day_weather: '小雨',
                  night_weather: '阴',
                  day_temp: '11',
                  night_temp: '4',
                  temp_min_c: 4,
                  temp_max_c: 11,
                  precipitation_prob: 70,
                  precipitation_mm: 4.5,
                  confidence: 'high',
                  is_rainy: true,
                  suitability_score: 52,
                },
              ],
            },
          ],
          suggested_origin_city: '上海',
        },
      },
    })
    const legend = hitl1Wrapper.get('[data-testid="hitl1-weather-legend"]')
    expect(legend.text()).toContain('晴好适宜')
    expect(legend.text()).toContain('预计有雨')
    expect(hitl1Wrapper.text()).toContain('雨')
    expect(hitl1Wrapper.text()).toContain('晴')

    const coverWrapper = mount(Cover, { props: { trips: [] } })
    expect(coverWrapper.find('button button').exists()).toBe(false)
    expect(coverWrapper.find('button [role="button"]').exists()).toBe(false)
  })
})
