<script setup lang="ts">
import { computed } from 'vue'
import {
  AlertCircle,
  AlertTriangle,
  Bus,
  Car,
  CloudRain,
  ExternalLink,
  Footprints,
  MapPin,
  Sun,
} from 'lucide-vue-next'
import type {
  DayPlan,
  POICategory,
  TransportMode,
  TripItinerary,
  WeatherConfidence,
} from '../types/api'
import { detectSourcePlatform, sanitizeExternalUrl, type SourcePlatformMeta } from '../utils/safeRender'
import SafeMarkdown from './SafeMarkdown.vue'

const props = defineProps<{
  itinerary: TripItinerary | null
  selectedDayIndex: number
  selectedPoiId: string | null
}>()

const emit = defineEmits<{
  (e: 'select-day', dayIndex: number): void
  (e: 'select-poi', poiId: string, dayIndex: number): void
}>()

const visibleDays = computed<DayPlan[]>(() => {
  if (!props.itinerary) return []
  if (props.selectedDayIndex <= 0) {
    return props.itinerary.days
  }
  const filtered = props.itinerary.days.filter(
    (day) => day.day_index === props.selectedDayIndex,
  )
  return filtered.length > 0 ? filtered : props.itinerary.days
})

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
    if (!displayTitle && !snippet) {
      return
    }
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

function getWeatherConfidenceMeta(confidence: WeatherConfidence): {
  label: string
  badgeClass: string
} {
  if (confidence === 'medium') {
    return {
      label: '远期气象参考',
      badgeClass:
        'border-[var(--semantic-warn-border)] bg-[var(--semantic-warn-bg)] text-[var(--semantic-warn)]',
    }
  }
  if (confidence === 'climate_only') {
    return {
      label: '气候特征参考',
      badgeClass:
        'border-[var(--border-hairline)] bg-[var(--bg-raised)] text-[var(--ink-secondary)]',
    }
  }
  return {
    label: '精准气象预报',
    badgeClass:
      'border-[var(--semantic-positive-border)] bg-[var(--semantic-positive-bg)] text-[var(--semantic-positive)]',
  }
}

function getTransportLabel(mode: TransportMode): string {
  if (mode === 'driving') return '驾车'
  if (mode === 'walking') return '步行'
  return '公交/地铁'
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

function getCategoryLabel(category: POICategory): string {
  return CATEGORY_LABELS[category] ?? '地点'
}
</script>

<template>
  <section class="flex h-full flex-col gap-4 overflow-y-auto p-4" aria-label="每日时间轴">
    <!-- 安静的纸面空态 -->
    <div
      v-if="!itinerary"
      class="flex flex-1 flex-col items-center justify-center rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-6 py-12 text-center shadow-[var(--shadow-subtle)]"
    >
      <!-- 路书三节点虚线示意（Signature） -->
      <svg class="mb-4 h-7 w-40 text-[var(--border-strong)]" viewBox="0 0 160 28" fill="none" aria-hidden="true">
        <line x1="20" y1="14" x2="140" y2="14" stroke="currentColor" stroke-width="1.25" stroke-dasharray="4 4" />
        <circle cx="20" cy="14" r="4" fill="#FFFFFF" stroke="#0F6E66" stroke-width="1.5" />
        <circle cx="80" cy="14" r="4" fill="#FFFFFF" stroke="currentColor" stroke-width="1.5" />
        <circle cx="140" cy="14" r="4" fill="#FFFFFF" stroke="currentColor" stroke-width="1.5" />
      </svg>
      <p class="text-[15px] font-semibold text-[var(--ink-primary)]">暂无行程时间轴</p>
      <p class="mt-1.5 max-w-sm text-[13px] leading-[1.6] text-[var(--ink-secondary)]">
        在左侧发起对话并确认目的地后，将在这里按天呈现时间窗、气象参考与站间交通衔接。
      </p>
    </div>

    <template v-else>
      <!-- 日期切换 Bar（与地图按天筛选完全统一圆角与高度） -->
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex flex-wrap items-center gap-1.5" role="group" aria-label="按天筛选行程">
          <button
            type="button"
            data-day-tab="0"
            class="ui-transition ui-press h-8 cursor-pointer rounded-[8px] border px-3 text-xs font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            :class="
              selectedDayIndex <= 0
                ? 'border-[var(--accent)] bg-[var(--accent)] text-white'
                : 'border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]'
            "
            @click="emit('select-day', 0)"
          >
            全部（{{ itinerary.days.length }} 天）
          </button>
          <button
            v-for="day in itinerary.days"
            :key="day.day_index"
            type="button"
            :data-day-tab="day.day_index"
            class="ui-transition ui-press font-mono-num tabular-nums h-8 cursor-pointer rounded-[8px] border px-3 text-xs font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            :class="
              selectedDayIndex === day.day_index
                ? 'border-[var(--accent)] bg-[var(--accent)] text-white'
                : 'border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]'
            "
            @click="emit('select-day', day.day_index)"
          >
            Day {{ day.day_index }}
          </button>
        </div>

        <span class="font-mono-num tabular-nums text-xs text-[var(--ink-muted)]">
          出发 {{ itinerary.request.start_date }} · {{ itinerary.request.traveler_count }} 人
        </span>
      </div>

      <!-- 气象预报条带 -->
      <div v-if="itinerary.weather.length > 0" class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <div
          v-for="w in itinerary.weather"
          :key="w.date"
          class="flex items-start justify-between gap-2 rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-subtle)]"
        >
          <div class="min-w-0 space-y-1">
            <div class="flex items-center gap-2">
              <CloudRain
                v-if="w.is_rainy"
                class="h-4 w-4 shrink-0 text-[var(--ink-muted)]"
                :stroke-width="1.5"
                aria-hidden="true"
              />
              <Sun
                v-else
                class="h-4 w-4 shrink-0 text-[var(--ink-muted)]"
                :stroke-width="1.5"
                aria-hidden="true"
              />
              <span class="font-mono-num tabular-nums text-[13px] font-medium text-[var(--ink-primary)]">
                {{ w.date }}
              </span>
            </div>
            <p class="text-[13px] text-[var(--ink-secondary)]">
              {{ w.day_weather }} / {{ w.night_weather }} ·
              <span class="font-mono-num tabular-nums text-[var(--ink-primary)]">
                {{ w.night_temp }}°C – {{ w.day_temp }}°C
              </span>
            </p>
            <p class="font-mono-num tabular-nums text-xs text-[var(--ink-muted)]">
              降水 {{ w.precipitation_prob }}% · 适宜度 {{ Math.round(w.suitability_score) }}
            </p>
          </div>
          <span
            class="shrink-0 rounded-[4px] border px-2 py-0.5 text-xs font-medium"
            :class="getWeatherConfidenceMeta(w.confidence).badgeClass"
          >
            {{ getWeatherConfidenceMeta(w.confidence).label }}
          </span>
        </div>
      </div>

      <!-- 约束告警列表 -->
      <div v-if="itinerary.violations.length > 0" class="space-y-2" aria-label="行程约束提示">
        <div
          v-for="(violation, idx) in itinerary.violations"
          :key="`${violation.code}-${idx}`"
          class="flex items-start gap-3 rounded-[10px] border px-4 py-3 text-[13px]"
          :class="
            violation.severity === 'error'
              ? 'border-[var(--semantic-danger-border)] bg-[var(--semantic-danger-bg)] text-[var(--semantic-danger)]'
              : 'border-[var(--semantic-warn-border)] bg-[var(--semantic-warn-bg)] text-[var(--semantic-warn)]'
          "
        >
          <AlertCircle
            v-if="violation.severity === 'error'"
            class="mt-0.5 h-4 w-4 shrink-0"
            :stroke-width="1.5"
            aria-hidden="true"
          />
          <AlertTriangle
            v-else
            class="mt-0.5 h-4 w-4 shrink-0"
            :stroke-width="1.5"
            aria-hidden="true"
          />
          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-1.5 font-medium">
              <span>{{ violation.severity === 'error' ? '冲突告警' : '提醒' }}</span>
              <span v-if="violation.day_index" class="font-mono-num tabular-nums">
                · Day {{ violation.day_index }}
              </span>
              <span v-if="violation.poi_name">· {{ violation.poi_name }}</span>
            </div>
            <p class="mt-0.5 leading-[1.6]">{{ violation.message }}</p>
          </div>
        </div>
      </div>

      <!-- 每日路书时间轴卡片（Moment #2） -->
      <div class="space-y-4">
        <article
          v-for="day in visibleDays"
          :key="day.day_index"
          class="rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-subtle)]"
        >
          <header class="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border-hairline)] pb-4">
            <div class="flex flex-wrap items-center gap-2.5">
              <span
                class="font-mono-num tabular-nums inline-flex h-6 items-center rounded-[6px] bg-[var(--ink-primary)] px-2 text-xs font-medium text-white"
              >
                Day {{ day.day_index }}
              </span>
              <h3 class="text-[15px] font-semibold text-[var(--ink-primary)]">
                {{ day.theme || '行程安排' }}
              </h3>
              <span v-if="day.date" class="font-mono-num tabular-nums text-xs text-[var(--ink-muted)]">
                {{ day.date }}
              </span>
            </div>

            <div class="font-mono-num tabular-nums flex items-center gap-4 text-xs text-[var(--ink-secondary)]">
              <span>通勤 {{ day.total_transit_min }} 分钟</span>
              <span>{{ formatDistance(day.total_distance_m) }}</span>
              <span class="font-medium text-[var(--ink-primary)]">
                ¥{{ Math.round(day.estimated_cost_cny) }}
              </span>
            </div>
          </header>

          <ol class="mt-4 space-y-2">
            <li v-for="(stop, stopIdx) in day.stops" :key="`${day.day_index}-${stop.poi.poi_id}-${stopIdx}`">
              <!-- 上一段交通连接：制图虚线脊线 -->
              <div
                v-if="stop.transit_from_prev"
                class="my-1 ml-3 flex items-center gap-2 border-l border-dashed border-[var(--border-strong)] py-1.5 pl-5 text-xs text-[var(--ink-muted)]"
              >
                <Car
                  v-if="stop.transit_from_prev.mode === 'driving'"
                  class="h-3.5 w-3.5 shrink-0 text-[var(--ink-muted)]"
                  :stroke-width="1.5"
                  aria-hidden="true"
                />
                <Footprints
                  v-else-if="stop.transit_from_prev.mode === 'walking'"
                  class="h-3.5 w-3.5 shrink-0 text-[var(--ink-muted)]"
                  :stroke-width="1.5"
                  aria-hidden="true"
                />
                <Bus
                  v-else
                  class="h-3.5 w-3.5 shrink-0 text-[var(--ink-muted)]"
                  :stroke-width="1.5"
                  aria-hidden="true"
                />
                <span>{{ getTransportLabel(stop.transit_from_prev.mode) }}</span>
                <span class="font-mono-num tabular-nums font-medium text-[var(--ink-secondary)]">
                  {{ stop.transit_from_prev.duration_min }} 分钟
                </span>
                <span class="font-mono-num tabular-nums">
                  · {{ formatDistance(stop.transit_from_prev.distance_m) }}
                </span>
              </div>

              <!-- 站点卡片 -->
              <button
                type="button"
                :data-poi-id="stop.poi.poi_id"
                :data-selected="selectedPoiId === stop.poi.poi_id ? 'true' : 'false'"
                :aria-current="selectedPoiId === stop.poi.poi_id ? 'true' : undefined"
                class="ui-transition w-full cursor-pointer rounded-[10px] border p-4 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
                :class="
                  selectedPoiId === stop.poi.poi_id
                    ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
                    : 'border-[var(--border-hairline)] bg-[var(--bg-subtle)] hover:border-[var(--border-strong)] hover:bg-[var(--bg-surface)]'
                "
                @click="emit('select-poi', stop.poi.poi_id, day.day_index)"
              >
                <div class="flex flex-wrap items-start justify-between gap-3">
                  <div class="flex min-w-0 items-start gap-3">
                    <span
                      class="font-mono-num tabular-nums mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-medium text-white"
                      :class="
                        stop.meal_slot
                          ? 'bg-[var(--map-meal)]'
                          : stop.poi.category === 'hotel'
                            ? 'bg-[var(--map-hotel)]'
                            : 'bg-[var(--accent)]'
                      "
                    >
                      {{ stopIdx + 1 }}
                    </span>

                    <div class="min-w-0 space-y-1">
                      <div class="flex flex-wrap items-center gap-2">
                        <span class="text-sm font-semibold text-[var(--ink-primary)]">
                          {{ stop.poi.name }}
                        </span>
                        <span
                          v-if="stop.meal_slot"
                          class="rounded-[4px] border border-[var(--semantic-warn-border)] bg-[var(--semantic-warn-bg)] px-2 py-0.5 text-xs font-medium text-[var(--semantic-warn)]"
                        >
                          {{ stop.meal_slot === 'lunch' ? '午餐' : '晚餐' }}
                        </span>
                        <span
                          v-else-if="stop.poi.category === 'hotel'"
                          class="rounded-[4px] border border-[var(--border-strong)] bg-[var(--bg-raised)] px-2 py-0.5 text-xs font-medium text-[var(--ink-secondary)]"
                        >
                          住宿
                        </span>
                        <span
                          v-else
                          class="rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 py-0.5 text-xs text-[var(--ink-secondary)]"
                        >
                          {{ getCategoryLabel(stop.poi.category) }}
                        </span>
                      </div>

                      <p class="flex items-center gap-1.5 text-xs text-[var(--ink-muted)]">
                        <MapPin class="h-3.5 w-3.5 shrink-0" :stroke-width="1.5" aria-hidden="true" />
                        <span class="truncate">{{ stop.poi.address || stop.poi.city }}</span>
                      </p>
                    </div>
                  </div>

                  <!-- 右对齐等宽时刻与费用（Signature） -->
                  <div class="font-mono-num tabular-nums shrink-0 text-right">
                    <div class="text-[13px] font-medium text-[var(--ink-primary)]">
                      {{ formatMinute(stop.arrival_minute) }} – {{ formatMinute(stop.departure_minute) }}
                    </div>
                    <div class="mt-0.5 text-xs text-[var(--ink-muted)]">
                      <span v-if="stop.wait_minute > 0" class="mr-2 text-[var(--semantic-warn)]">
                        候场 {{ stop.wait_minute }} 分钟
                      </span>
                      <span>
                        {{
                          stop.poi.estimated_cost_cny > 0
                            ? `¥${Math.round(stop.poi.estimated_cost_cny)}`
                            : '免费'
                        }}
                      </span>
                    </div>
                  </div>
                </div>

                <p v-if="stop.notes" class="mt-2.5 pl-9 text-[13px] leading-[1.6] text-[var(--ink-secondary)]">
                  {{ stop.notes }}
                </p>
              </button>
            </li>
          </ol>
        </article>
      </div>

      <!-- 攻略摘要（移除 Sparkles 装饰，回归清爽文档排版） -->
      <section
        v-if="itinerary.summary_markdown"
        class="rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-subtle)]"
        aria-label="行程攻略摘要"
      >
        <h3 class="mb-3 text-sm font-semibold text-[var(--ink-primary)]">行程攻略摘要</h3>
        <SafeMarkdown :content="itinerary.summary_markdown" variant="compact" />
      </section>

      <!-- 参考来源与小红书/抖音推荐摘要 -->
      <section
        v-if="safeSources.length > 0"
        class="rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-subtle)]"
        aria-label="参考信息来源"
      >
        <h3 class="mb-3 text-sm font-semibold text-[var(--ink-primary)]">
          {{ hasSocialSource ? '小红书 / 抖音与攻略推荐摘要' : '参考信息来源' }}
        </h3>
        <ul class="divide-y divide-[var(--border-hairline)] text-[13px]">
          <li
            v-for="(src, idx) in safeSources"
            :key="`${src.title}-${idx}`"
            class="space-y-1.5 py-3 first:pt-0 last:pb-0"
          >
            <div class="flex items-center justify-between gap-2">
              <div class="flex min-w-0 items-center gap-2">
                <span
                  data-testid="source-platform-badge"
                  class="shrink-0 rounded-[4px] border px-2 py-0.5 text-xs font-medium"
                  :class="src.platformMeta.badgeClass"
                >
                  {{ src.platformMeta.label }}
                </span>
                <a
                  v-if="src.safeUrl"
                  :href="src.safeUrl"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="ui-transition inline-flex min-w-0 items-center gap-1 font-medium text-[var(--accent)] underline decoration-[var(--accent)]/40 underline-offset-2 hover:text-[var(--accent-hover)]"
                >
                  <span class="truncate">{{ src.title }}</span>
                  <ExternalLink class="h-3.5 w-3.5 shrink-0" :stroke-width="1.5" aria-hidden="true" />
                </a>
                <span v-else class="truncate text-[var(--ink-secondary)]">
                  {{ src.title }}
                </span>
              </div>
              <span v-if="!src.safeUrl" class="shrink-0 text-xs text-[var(--ink-muted)]">纯文本来源</span>
            </div>
            <p
              v-if="src.snippet"
              data-testid="source-snippet"
              class="line-clamp-2 text-xs leading-[1.6] text-[var(--ink-secondary)]"
            >
              {{ src.snippet }}
            </p>
          </li>
        </ul>
      </section>
    </template>
  </section>
</template>
