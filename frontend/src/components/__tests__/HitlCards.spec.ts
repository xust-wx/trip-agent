import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import Hitl1Card from '../Hitl1Card.vue'
import Hitl2Card from '../Hitl2Card.vue'
import TopBar from '../TopBar.vue'
import TripHistoryDrawer from '../TripHistoryDrawer.vue'
import WorkerProgressCard from '../WorkerProgressCard.vue'
import ChatPanel from '../ChatPanel.vue'
import type {
  HITL1Payload,
  HITL2Payload,
  HealthResponse,
  PendingInterruptDTO,
  SseNodeUpdateEvent,
  TripSummaryDTO,
} from '../../types/api'

const EMOJI_RE = /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u

describe('Hitl1Card', () => {
  it('test_hitl1_card_renders_confidence_badges_and_emits_confirm_payload', async () => {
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
            end_date: '2026-05-12',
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
          end_date: '2026-05-12',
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
    expect(text).toContain('远期气象参考')
    expect(text).toContain('气候特征参考')
    expect(text).toContain('92')
    expect(text).toContain('85')

    const originInput = wrapper.find<HTMLInputElement>('[data-testid="hitl1-origin-input"]')
    expect(originInput.element.value).toBe('上海')
    await originInput.setValue('苏州')

    const destCards = wrapper.findAll('[data-testid="hitl1-dest-option"]')
    expect(destCards).toHaveLength(2)
    await destCards[1].trigger('click')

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
        rating: 4.8,
        open_window: { open_minute: 540, close_minute: 1020 },
        closed_weekdays: [1],
        suggested_duration_min: 120,
        estimated_cost_cny: 0,
        price_source: 'amap_verified',
        price_confidence: 'high',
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
        raw_metadata: {},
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

    expect(wrapper.text()).toContain('必去')
    expect(wrapper.text()).toContain('室内')
    expect(wrapper.text()).toContain('室外')

    const customPoiInput = wrapper.find<HTMLInputElement | HTMLTextAreaElement>(
      '[data-testid="hitl2-custom-pois-input"]',
    )
    await customPoiInput.setValue('灵隐寺, 九溪烟树')

    const customHotelInput = wrapper.find<HTMLInputElement>(
      '[data-testid="hitl2-custom-hotel-input"]',
    )
    await customHotelInput.setValue('湖滨银泰酒店')

    // BUG-004: 初始 dietary_options 默认全部预选（不吃辣 + 素食），点击第 2 个取消「素食」后仅保留「不吃辣」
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

  it('test_bug004_reopened_chatpanel_unmount_remount_restores_server_draft_selection', async () => {
    const firstInterrupt: PendingInterruptDTO = {
      interrupt_type: 'hitl2',
      payload: {
        ...baseHitl2Payload,
        validation_errors: [],
      },
      validation_errors: [],
    }

    const wrapper = mount(ChatPanel, {
      props: {
        messages: [{ role: 'user', content: '杭州 3 天慢游' }],
        nodeUpdates: [],
        pendingInterrupt: firstInterrupt,
        streamingText: '',
        streamError: null,
        isStreaming: false,
        isCancelling: false,
        hasItinerary: false,
      },
    })

    expect(wrapper.findAll('input[type="checkbox"]')).toHaveLength(2)

    // 1. 模拟提交 resume 后 SSE onHeaders / run_started 将 pendingInterrupt 置空，导致 Hitl2Card 卸载销毁
    await wrapper.setProps({ pendingInterrupt: null, isStreaming: true })
    expect(wrapper.find('[data-testid="hitl2-confirm-btn"]').exists()).toBe(false)

    // 2. 模拟后端校验失败并下发带 validation_errors 与服务端草稿的新 hitl_interrupt，Hitl2Card 重新挂载
    const retryInterrupt: PendingInterruptDTO = {
      interrupt_type: 'hitl2',
      payload: {
        ...baseHitl2Payload,
        validation_errors: ['自定义景点「火星环形山游乐园」未找到'],
        selected_poi_ids: ['poi-2'],
        selected_hotel_id: 'hotel-1',
        custom_pois: ['火星环形山游乐园'],
        custom_hotel: '太空站大酒店',
        selected_dietary: ['不吃辣', '少油'],
      },
      validation_errors: ['自定义景点「火星环形山游乐园」未找到'],
    }
    await wrapper.setProps({ pendingInterrupt: retryInterrupt, isStreaming: false })

    const checkboxes = wrapper.findAll<HTMLInputElement>('input[type="checkbox"]')
    expect(checkboxes[0].element.checked).toBe(false)
    expect(checkboxes[1].element.checked).toBe(true)
    expect(
      wrapper.get<HTMLInputElement>('[data-testid="hitl2-custom-pois-input"]').element.value,
    ).toBe('火星环形山游乐园')
    expect(
      wrapper.get<HTMLInputElement>('[data-testid="hitl2-custom-hotel-input"]').element.value,
    ).toBe('太空站大酒店')

    const chips = wrapper.findAll('[data-testid="hitl2-dietary-chip"]')
    expect(chips.map((c) => c.text())).toEqual(['不吃辣', '素食', '少油'])
    expect(chips[0].attributes('aria-pressed')).toBe('true')
    expect(chips[1].attributes('aria-pressed')).toBe('false')
    expect(chips[2].attributes('aria-pressed')).toBe('true')
  })

  it('test_bug004_and_bug013_preserves_selection_on_validation_retry_and_guards_empty_pois', async () => {
    const initialPayload: HITL2Payload = {
      ...baseHitl2Payload,
      validation_errors: [],
    }
    const wrapper = mount(Hitl2Card, {
      props: { payload: initialPayload },
    })

    // 1. 取消勾选第 1 个景点（保留 poi-2）并取消「素食」忌口
    const checkboxes = wrapper.findAll<HTMLInputElement>('input[type="checkbox"]')
    await checkboxes[0].setValue(false)
    const dietaryButtons = wrapper.findAll('[data-testid="hitl2-dietary-chip"]')
    await dietaryButtons[1].trigger('click')

    // 2. 模拟后端校验失败回跳（下发带 validation_errors 的新 payload）：用户既有勾选与忌口必须保留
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

    // 3. 取消全部系统景点且未填自定义景点 -> 禁用确认按钮并显示提示
    await checkboxes[1].setValue(false)
    expect(wrapper.find('[data-testid="hitl2-empty-poi-hint"]').exists()).toBe(true)
    const confirmBtn = wrapper.find<HTMLButtonElement>('[data-testid="hitl2-confirm-btn"]')
    expect(confirmBtn.element.disabled).toBe(true)

    // 4. 填写自定义景点后重新启用，并提交显式空 selected_poi_ids: []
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

  it('test_bug004_reopened_chatpanel_unmount_remount_restores_server_draft_selection', async () => {
    const firstInterrupt: PendingInterruptDTO = {
      interrupt_type: 'hitl2',
      payload: {
        ...baseHitl2Payload,
        validation_errors: [],
      },
      validation_errors: [],
    }

    const wrapper = mount(ChatPanel, {
      props: {
        messages: [{ role: 'user', content: '杭州 3 天慢游' }],
        nodeUpdates: [],
        pendingInterrupt: firstInterrupt,
        streamingText: '',
        streamError: null,
        isStreaming: false,
        isCancelling: false,
        hasItinerary: false,
      },
    })

    expect(wrapper.findAll('input[type="checkbox"]')).toHaveLength(2)

    // 1. 模拟提交 resume 后 SSE onHeaders / run_started 将 pendingInterrupt 置空，导致 Hitl2Card 卸载销毁
    await wrapper.setProps({ pendingInterrupt: null, isStreaming: true })
    expect(wrapper.find('[data-testid="hitl2-confirm-btn"]').exists()).toBe(false)

    // 2. 模拟后端校验失败并下发带 validation_errors 与服务端草稿的新 hitl_interrupt，Hitl2Card 重新挂载
    const retryInterrupt: PendingInterruptDTO = {
      interrupt_type: 'hitl2',
      payload: {
        ...baseHitl2Payload,
        validation_errors: ['自定义景点「火星环形山游乐园」未找到'],
        selected_poi_ids: ['poi-2'],
        selected_hotel_id: 'hotel-1',
        custom_pois: ['火星环形山游乐园'],
        custom_hotel: '太空站大酒店',
        selected_dietary: ['不吃辣', '少油'],
      },
      validation_errors: ['自定义景点「火星环形山游乐园」未找到'],
    }
    await wrapper.setProps({ pendingInterrupt: retryInterrupt, isStreaming: false })

    const checkboxes = wrapper.findAll<HTMLInputElement>('input[type="checkbox"]')
    expect(checkboxes[0].element.checked).toBe(false)
    expect(checkboxes[1].element.checked).toBe(true)
    expect(
      wrapper.get<HTMLInputElement>('[data-testid="hitl2-custom-pois-input"]').element.value,
    ).toBe('火星环形山游乐园')
    expect(
      wrapper.get<HTMLInputElement>('[data-testid="hitl2-custom-hotel-input"]').element.value,
    ).toBe('太空站大酒店')

    const chips = wrapper.findAll('[data-testid="hitl2-dietary-chip"]')
    expect(chips.map((c) => c.text())).toEqual(['不吃辣', '素食', '少油'])
    expect(chips[0].attributes('aria-pressed')).toBe('true')
    expect(chips[1].attributes('aria-pressed')).toBe('false')
    expect(chips[2].attributes('aria-pressed')).toBe('true')
  })

  it('test_bug014_hitl1_switches_per_city_date_windows_and_submits_days', async () => {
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

    // 切换推荐城市至成都 -> 下方窗口列表自动联动更新
    const destCards = wrapper.findAll('[data-testid="hitl1-dest-option"]')
    await destCards[1].trigger('click')
    expect(wrapper.text()).toContain('成都窗口一')
    expect(wrapper.text()).toContain('成都窗口二')

    // 填写自定义游玩天数 4 天
    await wrapper.find('[data-testid="hitl1-days-input"]').setValue('4')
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
  it('test_topbar_renders_degraded_mock_capsules_without_emoji', () => {
    const health: HealthResponse = {
      status: 'ok',
      modes: {
        llm: 'mock',
        amap: 'live',
        weather: 'mock',
        search: 'live',
      },
      cache_stats: {},
      recovered_stale_runs: 0,
    }

    const wrapper = mount(TopBar, {
      props: {
        tripTitle: '杭州三日人文游',
        destination: '杭州',
        health,
        mobilePane: 'copilot',
        isStreaming: false,
      },
    })

    const text = wrapper.text()
    expect(text).toContain('离线 Mock 模式')
    expect(text).toContain('LLM')
    expect(text).toContain('高德')
    expect(text).toContain('天气')
    expect(text).toContain('搜索')
    expect(EMOJI_RE.test(wrapper.html())).toBe(false)
    expect(wrapper.findAll('svg').length).toBeGreaterThan(0)
    expect(wrapper.find('button[aria-label="历史行程"]').exists()).toBe(true)
    expect(wrapper.find('button[aria-label="偏好设置"]').exists()).toBe(true)
    expect(wrapper.find('button[aria-label="运行观测"]').exists()).toBe(true)
  })
})

describe('TripHistoryDrawer, WorkerProgressCard, and ChatPanel', () => {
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
    expect(wrapper.text()).toContain('改去成都四日游')
    expect(wrapper.find('[role="button"] button').exists()).toBe(false)
    expect(wrapper.find('button button').exists()).toBe(false)

    const selectBtn = wrapper.find('[data-testid="history-trip-select-btn"]')
    const deleteBtn = wrapper.find('[data-testid="history-delete-btn"]')
    expect(selectBtn.exists()).toBe(true)
    expect(deleteBtn.exists()).toBe(true)

    // BUG-020: 点击删除先进入二次确认态，点击确认删除后才真正 emit delete-trip
    await deleteBtn.trigger('click')
    expect(wrapper.emitted('delete-trip')).toBeUndefined()
    expect(wrapper.find('[data-testid="history-delete-confirm-bar"]').exists()).toBe(true)

    // 先测取消，恢复垃圾桶图标且不触发删除
    await wrapper.find('[data-testid="history-delete-cancel-btn"]').trigger('click')
    expect(wrapper.emitted('delete-trip')).toBeUndefined()

    // 再次点击并确认删除
    await wrapper.find('[data-testid="history-delete-btn"]').trigger('click')
    await wrapper.find('[data-testid="history-delete-confirm-btn"]').trigger('click')
    expect(wrapper.emitted('delete-trip')?.[0]).toEqual(['thread-child-1'])
    expect(wrapper.emitted('select-trip')).toBeUndefined()

    // 支持抽屉内错误提示与 Escape 键关闭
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

    // BUG-020: 当用户上滑离开底部时，streamingText 增量不得强拉 scrollTop 回到底部
    const scroller = wrapper.get('[data-testid="chat-scroll-container"]').element as HTMLElement
    Object.defineProperty(scroller, 'scrollHeight', { value: 1000, configurable: true })
    Object.defineProperty(scroller, 'clientHeight', { value: 400, configurable: true })
    scroller.scrollTop = 100
    await wrapper.get('[data-testid="chat-scroll-container"]').trigger('scroll')

    await wrapper.setProps({ streamingText: '第一段流式输出...' })
    expect(scroller.scrollTop).toBe(100)
  })

  it('renders parallel workers and tabular-nums elapsed time in WorkerProgressCard', () => {
    const nodes: SseNodeUpdateEvent[] = [
      {
        type: 'node_update',
        seq: 1,
        run_id: 'run-1',
        thread_id: 'thread-1',
        node: 'worker_pois',
        worker_id: 'worker_pois',
        status: 'completed',
        elapsed_ms: 245,
        summary: '已对齐 12 个景点',
      },
      {
        type: 'node_update',
        seq: 2,
        run_id: 'run-1',
        thread_id: 'thread-1',
        node: 'worker_hotels',
        worker_id: 'worker_hotels',
        status: 'running',
        summary: '正在检索核心商圈酒店',
      },
    ]

    const wrapper = mount(WorkerProgressCard, {
      props: { nodes, isStreaming: true },
    })

    expect(wrapper.text()).toContain('景点')
    expect(wrapper.text()).toContain('245 ms')
    expect(wrapper.text()).toContain('已对齐 12 个景点')
    expect(wrapper.find('.tabular-nums').exists()).toBe(true)
  })

  it('renders safe markdown without v-html, post-itinerary chips, and stop button in ChatPanel', async () => {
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

    expect(wrapper.text()).toContain('第 2 天改轻松些')
    expect(wrapper.text()).toContain('晚餐换火锅')
    expect(wrapper.text()).toContain('帮我换家更近的酒店')

    await wrapper.findAll('[data-testid="chat-tweak-chip"]')[0].trigger('click')
    expect(wrapper.emitted('send')?.[0]).toEqual(['第 2 天改轻松些'])

    await wrapper.setProps({ isStreaming: true })
    await wrapper.find('[data-testid="chat-stop-btn"]').trigger('click')
    expect(wrapper.emitted('stop')).toBeTruthy()

    // 当 isStreaming=false 时，即使有残留 streamingText，也不得显示“正在生成攻略摘要...”spinner
    await wrapper.setProps({ isStreaming: false, streamingText: '残留文本' })
    expect(wrapper.text()).not.toContain('正在生成攻略摘要...')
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
    expect(bookingLink.attributes('href')).toBe('https://hotels.ctrip.com/hotels/list?keyword=hangzhou')
    expect(bookingLink.attributes('target')).toBe('_blank')

    // 2. 当酒店仅有档位参考估价时，应诚实展示参考区间与非实时标识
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
})
