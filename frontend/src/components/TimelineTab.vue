<script setup lang="ts">
import { computed } from 'vue'
import {
  ArrowDown,
  ArrowUp,
  Bus,
  Car,
  CloudRain,
  ExternalLink,
  Footprints,
  Navigation,
  Plus,
  RefreshCw,
  Star,
  Sun,
  Trash2,
  Utensils,
} from 'lucide-vue-next'
import type {
  ConstraintViolation,
  DayPlan,
  POICategory,
  QuickEditRequest,
  ScheduledStop,
  TransportMode,
  TripItinerary,
  UnscheduledPOI,
  UnscheduledReason,
  WeatherDay,
} from '../types/api'
import { detectSourcePlatform, sanitizeExternalUrl, type SourcePlatformMeta } from '../utils/safeRender'
import { buildAmapNavigationUrl, buildAmapRouteUrl } from '../utils/tripExport'
import PinIcon from './ui/PinIcon.vue'
import SafeMarkdown from './SafeMarkdown.vue'

const props = withDefaults(
  defineProps<{
    itinerary: TripItinerary | null
    selectedDayIndex: number
    selectedPoiId: string | null
    compactInStrip?: boolean
    changedPoiIds?: string[]
    quickEditPending?: boolean
    summaryStale?: boolean
    summaryRefreshing?: boolean
  }>(),
  {
    compactInStrip: false,
    changedPoiIds: () => [],
    quickEditPending: false,
    summaryStale: false,
    summaryRefreshing: false,
  },
)

const emit = defineEmits<{
  (e: 'select-day', dayIndex: number): void
  (e: 'select-poi', poiId: string, dayIndex: number): void
  (e: 'replace-unscheduled-poi', payload: { poiName: string; dayIndex: number }): void
  (e: 'quick-edit', req: QuickEditRequest): void
  (e: 'refresh-summary'): void
}>()

const changedPoiIdSet = computed<Set<string>>(() => new Set(props.changedPoiIds ?? []))

function isStopMeal(stop: ScheduledStop): boolean {
  return stop.meal_slot !== null || stop.poi.category === 'food'
}

const unscheduledPois = computed<UnscheduledPOI[]>(() => props.itinerary?.unscheduled_pois ?? [])

const replaceTargetDayIndex = computed<number>(
  () => activeDay.value?.day_index ?? props.itinerary?.days[0]?.day_index ?? 1,
)

function unscheduledReasonLabel(reason: UnscheduledReason): string {
  switch (reason) {
    case 'capacity_limit':
      return '节奏容量上限'
    case 'time_window':
      return '时间窗冲突'
    case 'closed_day':
      return '目标日闭馆'
    case 'return_buffer':
      return '返程缓冲限制'
    default:
      return '约束限制'
  }
}

const WEEKDAY_NAMES = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'] as const

const activeDay = computed<DayPlan | null>(() => {
  if (!props.itinerary || props.itinerary.days.length === 0) return null
  if (props.selectedDayIndex > 0) {
    const matched = props.itinerary.days.find((d) => d.day_index === props.selectedDayIndex)
    if (matched) return matched
  }
  return props.itinerary.days[0]
})

const weatherByDate = computed<Map<string, WeatherDay>>(() => {
  const map = new Map<string, WeatherDay>()
  for (const w of props.itinerary?.weather ?? []) {
    if (w.date) map.set(w.date, w)
  }
  return map
})

function getDayWeather(day: DayPlan): WeatherDay | null {
  if (day.date && weatherByDate.value.has(day.date)) {
    return weatherByDate.value.get(day.date) ?? null
  }
  return props.itinerary?.weather?.[day.day_index - 1] ?? null
}

function formatDayShortDate(day: DayPlan): string {
  if (!day.date) return ''
  const parts = day.date.split('-')
  if (parts.length !== 3) return day.date
  return `${Number(parts[1])}/${Number(parts[2])}`
}

function getWeekdayLabel(day: DayPlan): string {
  if (typeof day.weekday === 'number' && day.weekday >= 0 && day.weekday <= 6) {
    return WEEKDAY_NAMES[day.weekday]
  }
  if (day.date) {
    const d = new Date(`${day.date}T00:00:00`)
    if (!Number.isNaN(d.getTime())) {
      return WEEKDAY_NAMES[(d.getDay() + 6) % 7]
    }
  }
  return ''
}

function formatMinute(totalMinutes: number): string {
  const safe = Math.max(0, Math.round(totalMinutes))
  const normalized = safe % 1440
  const hour = String(Math.floor(normalized / 60)).padStart(2, '0')
  const minute = String(normalized % 60).padStart(2, '0')
  return `${hour}:${minute}`
}

function formatDistance(distanceM: number): string {
  if (distanceM >= 1000) {
    return `${(distanceM / 1000).toFixed(1)} km`
  }
  return `${Math.round(distanceM)} m`
}

function getTransportLabel(mode: TransportMode): string {
  if (mode === 'driving') return '驾车'
  if (mode === 'walking') return '步行'
  return '公交'
}

const CATEGORY_LABELS: Record<POICategory, string> = {
  scenic: '景点',
  museum: '文博',
  food: '餐饮',
  shopping: '商圈',
  nature: '自然',
  nightlife: '夜景',
  hotel: '住宿',
  other: '其他',
}

function getStopPinType(stop: ScheduledStop): 'scenic' | 'food' | 'hotel' | 'other' {
  if (stop.meal_slot !== null || stop.poi.category === 'food') return 'food'
  if (stop.poi.category === 'hotel') return 'hotel'
  if (
    stop.poi.category === 'scenic' ||
    stop.poi.category === 'museum' ||
    stop.poi.category === 'nature' ||
    stop.poi.category === 'nightlife'
  ) {
    return 'scenic'
  }
  return 'other'
}

function getStopPinLabel(stop: ScheduledStop, idx: number): string | number {
  if (stop.meal_slot === 'lunch') return 'L'
  if (stop.meal_slot === 'dinner') return 'D'
  if (stop.poi.category === 'food') return ''
  return idx + 1
}

function getStopViolation(dayIndex: number, poiName: string): ConstraintViolation | null {
  for (const v of props.itinerary?.violations ?? []) {
    if (
      (v.day_index === null || v.day_index === dayIndex) &&
      v.poi_name &&
      v.poi_name === poiName
    ) {
      return v
    }
  }
  return null
}

interface NormalizedSourceItem {
  title: string
  safeUrl: string | null
  snippet: string
  platformMeta: SourcePlatformMeta
}

const safeSources = computed<NormalizedSourceItem[]>(() => {
  if (!props.itinerary?.sources) return []
  const items: NormalizedSourceItem[] = []
  props.itinerary.sources.forEach((src, index) => {
    const rawType = (src.type || '').trim().toLowerCase()
    const rawProvider = (src.provider || '').trim().toLowerCase()
    let rawTitle = (src.title || src.name || '').trim()
    let rawUrl = (src.url || '').trim()

    if (!rawTitle && !rawUrl && rawType === 'map') {
      if (rawProvider === 'amap_mcp') {
        rawTitle = '高德地图开放平台 POI 与路径规划数据'
        rawUrl = 'https://lbs.amap.com/'
      } else {
        return
      }
    }

    const safeUrl = sanitizeExternalUrl(rawUrl)
    const snippet = (src.snippet || '').trim()
    const displayTitle = rawTitle || safeUrl || ''
    if (!displayTitle && !snippet) return

    const platformMeta = detectSourcePlatform({
      url: rawUrl,
      title: displayTitle || `参考来源 ${index + 1}`,
      platform: src.platform,
    })
    items.push({
      title: displayTitle || `参考来源 ${index + 1}`,
      safeUrl,
      snippet,
      platformMeta,
    })
  })
  return items
})

const hasSocialSource = computed<boolean>(() =>
  safeSources.value.some(
    (src) => src.platformMeta.platform === 'xiaohongshu' || src.platformMeta.platform === 'douyin',
  ),
)
</script>

<template>
  <section class="flex flex-col gap-5 px-5 py-4" aria-label="每日时间轴">
    <!-- 空状态 -->
    <div
      v-if="!itinerary"
      class="flex flex-col items-center justify-center rounded-[4px] border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] px-6 py-10 text-center"
    >
      <p class="font-serif-journal text-base font-semibold text-[var(--color-ink-900)]">
        暂无行程时间轴
      </p>
      <p class="mt-1.5 text-[13px] text-[var(--color-ink-500)]">
        确认目的地并排程后，将在这里按天呈现时间窗、气象参考与交通衔接。
      </p>
    </div>

    <template v-else>
      <!-- 横向书签日选择器 -->
      <div
        class="flex items-stretch gap-2 overflow-x-auto pb-1"
        role="group"
        aria-label="按天筛选行程"
      >
        <button
          v-for="day in itinerary.days"
          :key="day.day_index"
          type="button"
          :data-day-tab="day.day_index"
          class="journal-transition flex shrink-0 cursor-pointer flex-col items-start gap-0.5 border-b-2 px-3 py-1.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
          :class="
            activeDay?.day_index === day.day_index
              ? 'border-[var(--color-vermilion-600)] text-[var(--color-ink-900)]'
              : 'border-transparent text-[var(--color-ink-500)] hover:text-[var(--color-ink-900)]'
          "
          @click="emit('select-day', day.day_index)"
        >
          <div class="flex items-center gap-1.5">
            <span
              class="text-[13px]"
              :class="
                activeDay?.day_index === day.day_index
                  ? 'font-serif-journal font-bold'
                  : 'font-medium'
              "
            >
              Day {{ day.day_index }}
            </span>
            <CloudRain
              v-if="getDayWeather(day)?.is_rainy"
              class="h-3.5 w-3.5 text-[var(--color-rain-500)]"
              :stroke-width="1.5"
              aria-hidden="true"
            />
            <Sun
              v-else-if="getDayWeather(day)"
              class="h-3.5 w-3.5 text-[var(--color-ochre-500)]"
              :stroke-width="1.5"
              aria-hidden="true"
            />
          </div>
          <span class="font-mono-id text-[11px] text-[var(--color-ink-500)]">
            {{ formatDayShortDate(day) }} {{ getWeekdayLabel(day) }}
          </span>
        </button>
      </div>

      <!-- 当日翻页内容 -->
      <div
        v-if="activeDay"
        :key="`day-panel-${activeDay.day_index}`"
        class="journal-animate-page space-y-4"
      >
        <!-- 日标题与等宽摘要 -->
        <header class="flex flex-wrap items-baseline justify-between gap-2 border-b border-[var(--color-paper-200)] pb-3">
          <h3 class="font-serif-journal text-[22px] font-semibold leading-tight text-[var(--color-ink-900)]">
            {{ activeDay.theme || `第 ${activeDay.day_index} 天` }}
          </h3>
          <span class="font-mono-id tabular-nums text-xs text-[var(--color-ink-500)]">
            通勤 {{ activeDay.total_transit_min }} min · {{ formatDistance(activeDay.total_distance_m) }} · ¥{{ Math.round(activeDay.estimated_cost_cny) }}
          </span>
        </header>

        <!-- 空日 -->
        <div
          v-if="activeDay.stops.length === 0"
          class="flex flex-col items-center gap-2 rounded-[4px] border border-dashed border-[var(--color-paper-300)] py-8 text-center"
        >
          <p class="font-hand-journal text-sm text-[var(--color-ink-500)]">这一天还空着</p>
        </div>

        <!-- 竖向时间轴 -->
        <ol v-else class="space-y-1">
          <li
            v-for="(stop, stopIdx) in activeDay.stops"
            :key="`${activeDay.day_index}-${stop.poi.poi_id}-${stopIdx}`"
          >
            <!-- 站间通勤虚线 -->
            <div
              v-if="stop.transit_from_prev"
              class="ml-[74px] flex flex-wrap items-center gap-2 border-l border-dashed border-[var(--color-paper-300)] py-2 pl-5 text-xs text-[var(--color-ink-500)]"
            >
              <Car
                v-if="stop.transit_from_prev.mode === 'driving'"
                class="h-3.5 w-3.5"
                :stroke-width="1.5"
                aria-hidden="true"
              />
              <Footprints
                v-else-if="stop.transit_from_prev.mode === 'walking'"
                class="h-3.5 w-3.5"
                :stroke-width="1.5"
                aria-hidden="true"
              />
              <Bus v-else class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
              <span>{{ getTransportLabel(stop.transit_from_prev.mode) }}</span>
              <span class="font-mono-id tabular-nums">
                {{ stop.transit_from_prev.duration_min }} min · {{ formatDistance(stop.transit_from_prev.distance_m) }}
              </span>
              <span
                v-if="stop.wait_minute > 0"
                class="font-hand-journal text-[var(--color-ochre-500)]"
              >
                等待 {{ stop.wait_minute }} 分钟（未开门）
              </span>
              <a
                v-if="stopIdx > 0"
                :href="buildAmapRouteUrl(activeDay.stops[stopIdx - 1].poi, stop.poi, stop.transit_from_prev.mode)"
                target="_blank"
                rel="noopener noreferrer"
                class="inline-flex items-center gap-0.5 text-[11px] text-[var(--color-indigo-700)] underline decoration-dotted underline-offset-2 hover:text-[var(--color-vermilion-600)]"
              >
                <Navigation class="h-2.5 w-2.5" :stroke-width="1.5" aria-hidden="true" />
                <span>导航</span>
              </a>
            </div>

            <!-- 站点行（外层容器与操作按钮同级，避免 role="button" 嵌套 <button>） -->
            <div
              class="journal-transition group flex w-full flex-col gap-2 rounded-lg border px-3 py-3 text-left"
              :class="[
                selectedPoiId === stop.poi.poi_id
                  ? 'border-[var(--color-vermilion-600)] bg-[var(--color-vermilion-100)]/30'
                  : changedPoiIdSet.has(stop.poi.poi_id)
                    ? 'border-[var(--color-vermilion-600)]/55 bg-[var(--color-vermilion-100)]/20'
                    : 'border-transparent hover:border-[var(--color-paper-200)] hover:bg-[var(--color-paper-100)]/60',
                getStopViolation(activeDay.day_index, stop.poi.name)?.severity === 'error'
                  ? 'border-l-2 border-l-[var(--color-vermilion-600)]'
                  : getStopViolation(activeDay.day_index, stop.poi.name)
                    ? 'border-l-2 border-l-[var(--color-ochre-500)]'
                    : '',
              ]"
            >
              <button
                type="button"
                :data-poi-id="stop.poi.poi_id"
                :data-selected="selectedPoiId === stop.poi.poi_id ? 'true' : 'false'"
                :aria-current="selectedPoiId === stop.poi.poi_id ? 'true' : undefined"
                class="flex w-full cursor-pointer items-stretch gap-3 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
                @click="emit('select-poi', stop.poi.poi_id, activeDay.day_index)"
              >
                <!-- 左列：到达 / 离开等宽时间 -->
                <div class="font-mono-id tabular-nums flex w-14 shrink-0 flex-col justify-start pt-0.5 text-right">
                  <span class="text-sm font-medium leading-tight text-[var(--color-ink-900)]">
                    {{ formatMinute(stop.arrival_minute) }}
                  </span>
                  <span class="mt-0.5 text-xs leading-tight text-[var(--color-ink-400)]">
                    {{ formatMinute(stop.departure_minute) }}
                  </span>
                </div>

                <!-- 中线：1px 墨线贯穿 + 同款 PinIcon -->
                <div class="relative flex w-7 shrink-0 flex-col items-center">
                  <span
                    class="pointer-events-none absolute inset-y-[-10px] left-1/2 w-px -translate-x-1/2 bg-[var(--color-paper-300)]"
                    aria-hidden="true"
                  />
                  <div class="relative z-10 bg-[var(--color-paper-50)] py-0.5">
                    <PinIcon
                      :type="getStopPinType(stop)"
                      :label="getStopPinLabel(stop, stopIdx)"
                      :selected="selectedPoiId === stop.poi.poi_id"
                      size="sm"
                    />
                  </div>
                </div>

                <!-- 右侧内容 -->
                <div class="min-w-0 flex-1 space-y-1">
                  <div class="flex items-start justify-between gap-2">
                    <span class="font-serif-journal line-clamp-2 text-base font-semibold leading-snug text-[var(--color-ink-900)]">
                      {{ stop.poi.name }}
                      <span
                        v-if="changedPoiIdSet.has(stop.poi.poi_id)"
                        data-testid="stop-updated-badge"
                        class="ml-1 inline-block rounded border border-[var(--color-vermilion-600)]/45 bg-[var(--color-vermilion-100)]/55 px-1.5 py-0.5 align-middle font-sans text-[11px] font-medium leading-none text-[var(--color-vermilion-600)]"
                      >
                        已更新
                      </span>
                    </span>

                    <span
                      v-if="stop.meal_slot"
                      class="stamp-surface font-hand-journal shrink-0 rounded-full border border-[var(--color-ochre-500)] px-1.5 py-0.5 text-[11px] leading-none text-[var(--color-ink-900)]"
                    >
                      {{ stop.meal_slot === 'lunch' ? '午' : '晚' }}
                    </span>
                  </div>

                  <div class="font-mono-id tabular-nums flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-[var(--color-ink-500)]">
                    <span class="font-sans">{{ CATEGORY_LABELS[stop.poi.category] ?? '地点' }}</span>
                    <span>·</span>
                    <span class="inline-flex items-center gap-0.5">
                      <Star class="h-3 w-3 text-[var(--color-ochre-500)]" :stroke-width="1.5" aria-hidden="true" />
                      <span>{{ stop.poi.rating != null ? stop.poi.rating.toFixed(1) : '—' }}</span>
                    </span>
                    <span>·</span>
                    <span>{{ stop.poi.suggested_duration_min }} min</span>
                    <span v-if="stop.poi.estimated_cost_cny > 0" class="inline-flex items-center gap-1">
                      · ¥{{ Math.round(stop.poi.estimated_cost_cny) }}<span
                        v-if="stop.poi.price_source === 'default_heuristic'"
                        class="font-hand-journal ml-0.5"
                      >约</span>
                      <span
                        v-if="(stop.meal_slot !== null || stop.poi.category === 'food') && stop.poi.estimated_cost_cny >= 250"
                        data-testid="high-meal-cost-badge"
                        class="rounded border border-[var(--color-vermilion-600)]/40 bg-[var(--color-vermilion-100)]/40 px-1.5 py-0.5 font-sans text-[11px] leading-none text-[var(--color-vermilion-600)]"
                      >高人均</span>
                    </span>
                  </div>

                  <p v-if="stop.notes" class="font-sans text-xs leading-relaxed text-[var(--color-ink-500)]">
                    {{ stop.notes }}
                  </p>
                </div>
              </button>

              <!-- 极速微调 + 高德导航快捷栏（同级兄弟元素，无嵌套 button） -->
              <div
                v-if="!props.compactInStrip"
                class="ml-[96px] flex flex-wrap items-center gap-1.5 text-[11px]"
              >
                  <button
                    v-if="stopIdx > 0"
                    type="button"
                    data-testid="quick-move-up-btn"
                    :disabled="props.quickEditPending"
                    title="上移一站"
                    class="journal-transition inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] px-2 py-1 text-[var(--color-ink-700)] hover:border-[var(--color-paper-300)] hover:bg-[var(--color-paper-100)] disabled:cursor-not-allowed disabled:opacity-50"
                    @click.stop="
                      emit('quick-edit', {
                        action: 'move_stop',
                        day_index: activeDay.day_index,
                        poi_id: stop.poi.poi_id,
                        direction: 'up',
                      })
                    "
                  >
                    <ArrowUp class="h-3 w-3" :stroke-width="1.5" aria-hidden="true" />
                    <span>上移</span>
                  </button>
                  <button
                    v-if="stopIdx < activeDay.stops.length - 1"
                    type="button"
                    data-testid="quick-move-down-btn"
                    :disabled="props.quickEditPending"
                    title="下移一站"
                    class="journal-transition inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] px-2 py-1 text-[var(--color-ink-700)] hover:border-[var(--color-paper-300)] hover:bg-[var(--color-paper-100)] disabled:cursor-not-allowed disabled:opacity-50"
                    @click.stop="
                      emit('quick-edit', {
                        action: 'move_stop',
                        day_index: activeDay.day_index,
                        poi_id: stop.poi.poi_id,
                        direction: 'down',
                      })
                    "
                  >
                    <ArrowDown class="h-3 w-3" :stroke-width="1.5" aria-hidden="true" />
                    <span>下移</span>
                  </button>
                  <button
                    v-if="isStopMeal(stop)"
                    type="button"
                    data-testid="quick-swap-restaurant-btn"
                    :disabled="props.quickEditPending"
                    class="journal-transition inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--color-ochre-500)]/55 bg-[var(--color-paper-50)] px-2 py-1 text-[var(--color-ink-700)] hover:border-[var(--color-ochre-500)] hover:bg-[var(--color-paper-100)] disabled:cursor-not-allowed disabled:opacity-50"
                    @click.stop="
                      emit('quick-edit', {
                        action: 'swap_restaurant',
                        day_index: activeDay.day_index,
                        poi_id: stop.poi.poi_id,
                      })
                    "
                  >
                    <Utensils class="h-3 w-3" :stroke-width="1.5" aria-hidden="true" />
                    <span>换家顺路餐厅</span>
                  </button>
                  <button
                    type="button"
                    data-testid="quick-remove-stop-btn"
                    :disabled="props.quickEditPending"
                    class="journal-transition inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] px-2 py-1 text-[var(--color-ink-500)] hover:border-[var(--color-vermilion-600)]/70 hover:text-[var(--color-vermilion-600)] disabled:cursor-not-allowed disabled:opacity-50"
                    @click.stop="
                      emit('quick-edit', {
                        action: 'remove_stop',
                        day_index: activeDay.day_index,
                        poi_id: stop.poi.poi_id,
                      })
                    "
                  >
                    <Trash2 class="h-3 w-3" :stroke-width="1.5" aria-hidden="true" />
                    <span>移入备选</span>
                  </button>
                  <a
                    :href="buildAmapNavigationUrl(stop.poi)"
                    target="_blank"
                    rel="noopener noreferrer"
                    data-testid="stop-amap-nav-link"
                    class="journal-transition inline-flex items-center gap-1 rounded-md border border-[var(--color-indigo-500)]/40 bg-[var(--color-indigo-100)]/30 px-2 py-1 text-[var(--color-indigo-700)] hover:border-[var(--color-indigo-700)]"
                  >
                    <Navigation class="h-3 w-3" :stroke-width="1.5" aria-hidden="true" />
                    <span>高德导航</span>
                  </a>
              </div>
            </div>
          </li>
        </ol>
      </div>

      <!-- 攻略摘要（底部日程带精简模式下跳过冗余长文渲染以保流畅） -->
      <section
        v-if="itinerary.summary_markdown && !props.compactInStrip"
        class="border-t border-dashed border-[var(--color-paper-300)] pt-4"
        aria-label="行程攻略摘要"
      >
        <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h3 class="font-serif-journal text-sm font-semibold text-[var(--color-ink-900)]">
            随行笔录
          </h3>
          <button
            v-if="props.summaryStale"
            type="button"
            data-testid="refresh-summary-btn"
            :disabled="props.summaryRefreshing"
            class="journal-transition inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--color-vermilion-600)] bg-[var(--color-vermilion-100)]/30 px-2.5 py-1 text-[11px] font-medium text-[var(--color-vermilion-600)] hover:bg-[var(--color-vermilion-100)]/60 disabled:cursor-not-allowed disabled:opacity-60"
            @click="emit('refresh-summary')"
          >
            <RefreshCw
              class="h-3 w-3"
              :class="{ 'animate-spin': props.summaryRefreshing }"
              :stroke-width="1.5"
              aria-hidden="true"
            />
            <span>{{ props.summaryRefreshing ? '刷新中…' : '刷新手账笔录' }}</span>
          </button>
        </div>
        <p
          v-if="props.summaryStale"
          class="mb-2 text-[11px] text-[var(--color-ink-500)]"
        >
          刚才的极速调整已即时更新日程与地图，点击右侧按钮可同步重写下方笔录。
        </p>
        <SafeMarkdown :content="itinerary.summary_markdown" variant="compact" />
      </section>

      <!-- 未能安排的备选景点 -->
      <section
        v-if="!props.compactInStrip && unscheduledPois.length > 0"
        data-testid="unscheduled-pois-section"
        class="border-t border-dashed border-[var(--color-paper-300)] pt-4"
        aria-label="未能安排的备选景点"
      >
        <h3 class="font-serif-journal mb-2.5 text-sm font-semibold text-[var(--color-ink-900)]">
          未能安排的备选景点
        </h3>
        <ul class="space-y-2 text-xs">
          <li
            v-for="item in unscheduledPois"
            :key="item.poi.poi_id"
            class="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] px-3.5 py-2.5"
          >
            <div class="min-w-0 flex-1 space-y-0.5">
              <div class="flex flex-wrap items-center gap-1.5">
                <span class="font-serif-journal font-semibold text-[var(--color-ink-900)]">
                  {{ item.poi.name }}
                </span>
                <span
                  class="rounded border border-[var(--color-ochre-500)]/50 bg-[var(--color-paper-100)] px-1.5 py-0.5 text-[11px] text-[var(--color-ink-700)]"
                >
                  {{ unscheduledReasonLabel(item.reason) }}
                </span>
              </div>
              <p v-if="item.reason_detail" class="text-[11px] text-[var(--color-ink-500)]">
                {{ item.reason_detail }}
              </p>
            </div>
            <div class="flex shrink-0 items-center gap-1.5">
              <button
                type="button"
                data-testid="quick-insert-unscheduled-btn"
                :disabled="props.quickEditPending"
                class="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-md border border-[var(--color-vermilion-600)] bg-[var(--color-vermilion-100)]/30 px-2.5 py-1 text-[11px] font-medium text-[var(--color-vermilion-600)] hover:bg-[var(--color-vermilion-100)]/60 disabled:cursor-not-allowed disabled:opacity-50"
                @click="
                  emit('quick-edit', {
                    action: 'insert_unscheduled',
                    day_index: replaceTargetDayIndex,
                    poi_id: item.poi.poi_id,
                  })
                "
              >
                <Plus class="h-3 w-3" :stroke-width="1.5" aria-hidden="true" />
                <span>极速加入本日</span>
              </button>
              <button
                type="button"
                data-testid="replace-unscheduled-btn"
                class="shrink-0 cursor-pointer rounded-md border border-[var(--color-paper-300)] bg-[var(--color-paper-50)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-ink-900)] hover:bg-[var(--color-paper-100)]"
                @click="
                  emit('replace-unscheduled-poi', {
                    poiName: item.poi.name,
                    dayIndex: replaceTargetDayIndex,
                  })
                "
              >
                替换第 {{ replaceTargetDayIndex }} 天
              </button>
            </div>
          </li>
        </ul>
      </section>

      <!-- 参考来源 -->
      <section
        v-if="safeSources.length > 0 && !props.compactInStrip"
        class="border-t border-dashed border-[var(--color-paper-300)] pt-4"
        aria-label="参考信息来源"
      >
        <h3 class="font-serif-journal mb-2.5 text-sm font-semibold text-[var(--color-ink-900)]">
          {{ hasSocialSource ? '小红书 / 抖音与攻略参考' : '参考来源' }}
        </h3>
        <ul class="space-y-2 text-xs">
          <li
            v-for="(src, idx) in safeSources"
            :key="`${src.title}-${idx}`"
            class="space-y-1 border-l-2 border-[var(--color-paper-300)] pl-3"
          >
            <div class="flex items-center justify-between gap-2">
              <div class="flex min-w-0 items-center gap-2">
                <span
                  data-testid="source-platform-badge"
                  class="shrink-0 rounded border border-[var(--color-paper-200)] bg-[var(--color-paper-100)] px-1.5 py-0.5 text-[11px] text-[var(--color-ink-700)]"
                >
                  {{ src.platformMeta.label }}
                </span>
                <a
                  v-if="src.safeUrl"
                  :href="src.safeUrl"
                  target="_blank"
                  rel="noopener noreferrer"
                  referrerpolicy="no-referrer"
                  class="inline-flex min-w-0 items-center gap-1 font-medium text-[var(--color-indigo-700)] underline underline-offset-2 hover:text-[var(--color-indigo-500)]"
                >
                  <span class="truncate">{{ src.title }}</span>
                  <ExternalLink class="h-3 w-3 shrink-0" :stroke-width="1.5" aria-hidden="true" />
                </a>
                <span v-else class="truncate text-[var(--color-ink-700)]">{{ src.title }}</span>
              </div>
              <span v-if="!src.safeUrl" class="shrink-0 text-[var(--color-ink-500)]">纯文本来源</span>
            </div>
            <p
              v-if="src.snippet"
              data-testid="source-snippet"
              class="line-clamp-2 text-xs text-[var(--color-ink-500)]"
            >
              {{ src.snippet }}
            </p>
          </li>
        </ul>
      </section>
    </template>
  </section>
</template>
