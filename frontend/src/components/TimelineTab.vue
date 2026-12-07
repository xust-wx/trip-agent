<script setup lang="ts">
import { computed, defineComponent, h } from 'vue'
import {
  AlertCircle,
  AlertTriangle,
  Bus,
  Calendar,
  Car,
  Clock,
  CloudRain,
  Compass,
  ExternalLink,
  Footprints,
  Hotel,
  Link2,
  MapPin,
  Sparkles,
  Sun,
  Utensils,
} from 'lucide-vue-next'
import type {
  DayPlan,
  POICategory,
  TransportMode,
  TripItinerary,
  WeatherConfidence,
} from '../types/api'
import { parseSafeMarkdownLines, sanitizeExternalUrl } from '../utils/safeRender'

const props = defineProps<{
  itinerary: TripItinerary | null
  selectedDayIndex: number
  selectedPoiId: string | null
}>()

const emit = defineEmits<{
  (e: 'select-day', dayIndex: number): void
  (e: 'select-poi', poiId: string, dayIndex: number): void
}>()

const SafeSummaryMarkdown = defineComponent({
  name: 'SafeSummaryMarkdown',
  props: {
    markdown: {
      type: String,
      required: true,
    },
  },
  setup(localProps) {
    return () => {
      const lines = parseSafeMarkdownLines(localProps.markdown)
      return h(
        'div',
        { class: 'space-y-1.5 text-xs leading-relaxed text-[#334155]' },
        lines.map((line, idx) => {
          if (line.kind === 'blank') {
            return h('div', { key: idx, class: 'h-1' })
          }
          const children = line.segments.map((seg, sIdx) => {
            if (seg.type === 'bold') {
              return h('strong', { key: sIdx, class: 'font-semibold text-[#0F172A]' }, seg.text)
            }
            if (seg.type === 'link') {
              return h(
                'a',
                {
                  key: sIdx,
                  href: seg.href,
                  target: '_blank',
                  rel: 'noopener noreferrer',
                  class:
                    'underline decoration-[#0F766E]/60 underline-offset-2 text-[#0F766E] hover:text-[#115E59]',
                },
                seg.text,
              )
            }
            return seg.text
          })

          if (line.kind === 'h1' || line.kind === 'h2') {
            return h(
              'h4',
              { key: idx, class: 'pt-1 text-xs font-semibold tracking-tight text-[#0F172A]' },
              children,
            )
          }
          if (line.kind === 'h3') {
            return h(
              'h5',
              { key: idx, class: 'pt-0.5 text-xs font-medium text-[#0F172A]' },
              children,
            )
          }
          if (line.kind === 'bullet') {
            return h('div', { key: idx, class: 'flex items-start gap-2 pl-1' }, [
              h('span', {
                class: 'mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#0F766E]',
                'aria-hidden': 'true',
              }),
              h('p', { class: 'min-w-0 flex-1' }, children),
            ])
          }
          if (line.kind === 'ordered') {
            return h('div', { key: idx, class: 'flex items-start gap-1.5 pl-1' }, [
              h(
                'span',
                { class: 'tabular-nums shrink-0 font-semibold text-[#0F766E]' },
                line.marker ?? '',
              ),
              h('p', { class: 'min-w-0 flex-1' }, children),
            ])
          }
          return h('p', { key: idx, class: 'whitespace-pre-wrap' }, children)
        }),
      )
    }
  },
})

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

const safeSources = computed<Array<{ title: string; safeUrl: string | null }>>(() => {
  if (!props.itinerary?.sources) return []
  return props.itinerary.sources.map((src, index) => {
    const rawTitle = (src.title || src.name || src.url || `参考来源 ${index + 1}`).trim()
    const safeUrl = sanitizeExternalUrl(src.url ?? '')
    return {
      title: rawTitle,
      safeUrl,
    }
  })
})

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
      badgeClass: 'border-[#FDE68A] bg-[#FEF3C7] text-[#92400E]',
    }
  }
  if (confidence === 'climate_only') {
    return {
      label: '气候特征参考',
      badgeClass: 'border-[#CBD5E1] bg-[#F1F5F9] text-[#334155]',
    }
  }
  return {
    label: '精准气象预报',
    badgeClass: 'border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]',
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
    <!-- 空状态 -->
    <div
      v-if="!itinerary"
      class="flex flex-1 flex-col items-center justify-center rounded-xl border border-dashed border-[#CBD5E1] bg-[#F8FAFC] px-6 py-12 text-center"
    >
      <span
        class="mb-3 flex h-11 w-11 items-center justify-center rounded-full border border-[#E2E8F0] bg-white text-[#0F766E]"
      >
        <Compass class="h-5 w-5" aria-hidden="true" />
      </span>
      <p class="text-sm font-semibold text-[#0F172A]">暂无行程时间轴</p>
      <p class="mt-1 max-w-xs text-xs text-[#475569]">
        在左侧发起对话并确认目的地后，将在这里按天呈现精准时间窗、天气预报与交通衔接细节。
      </p>
    </div>

    <template v-else>
      <!-- 日期切换 Bar -->
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex flex-wrap items-center gap-1.5" role="group" aria-label="按天筛选行程">
          <button
            type="button"
            data-day-tab="0"
            class="cursor-pointer rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
            :class="
              selectedDayIndex <= 0
                ? 'border-[#0F766E] bg-[#0F766E] text-white'
                : 'border-[#E2E8F0] bg-white text-[#475569] hover:border-[#CBD5E1] hover:text-[#0F172A]'
            "
            @click="emit('select-day', 0)"
          >
            全部 ({{ itinerary.days.length }}天)
          </button>
          <button
            v-for="day in itinerary.days"
            :key="day.day_index"
            type="button"
            :data-day-tab="day.day_index"
            class="tabular-nums cursor-pointer rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
            :class="
              selectedDayIndex === day.day_index
                ? 'border-[#0F766E] bg-[#0F766E] text-white'
                : 'border-[#E2E8F0] bg-white text-[#475569] hover:border-[#CBD5E1] hover:text-[#0F172A]'
            "
            @click="emit('select-day', day.day_index)"
          >
            Day {{ day.day_index }}
          </button>
        </div>

        <span class="tabular-nums text-xs text-[#475569]">
          出发日期：{{ itinerary.request.start_date }} · {{ itinerary.request.traveler_count }} 人
        </span>
      </div>

      <!-- 气象预报条带 -->
      <div v-if="itinerary.weather.length > 0" class="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
        <div
          v-for="w in itinerary.weather"
          :key="w.date"
          class="flex items-start justify-between gap-2 rounded-xl border border-[#E2E8F0] bg-white p-3"
        >
          <div class="min-w-0 space-y-1">
            <div class="flex items-center gap-1.5">
              <CloudRain
                v-if="w.is_rainy"
                class="h-4 w-4 shrink-0 text-[#2563EB]"
                aria-hidden="true"
              />
              <Sun v-else class="h-4 w-4 shrink-0 text-[#D97706]" aria-hidden="true" />
              <span class="tabular-nums text-xs font-semibold text-[#0F172A]">{{ w.date }}</span>
            </div>
            <p class="text-xs text-[#334155]">
              {{ w.day_weather }} / {{ w.night_weather }} ·
              <span class="tabular-nums font-medium">
                {{ w.night_temp }}°C ~ {{ w.day_temp }}°C
              </span>
            </p>
            <p class="tabular-nums text-[11px] text-[#64748B]">
              降水概率 {{ w.precipitation_prob }}% · 适宜度 {{ Math.round(w.suitability_score) }}
            </p>
          </div>
          <span
            class="shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-medium"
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
          class="flex items-start gap-2.5 rounded-xl border px-3 py-2.5 text-xs"
          :class="
            violation.severity === 'error'
              ? 'border-[#FECACA] bg-[#FEF2F2] text-[#991B1B]'
              : 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]'
          "
        >
          <AlertCircle
            v-if="violation.severity === 'error'"
            class="mt-0.5 h-4 w-4 shrink-0 text-[#DC2626]"
            aria-hidden="true"
          />
          <AlertTriangle
            v-else
            class="mt-0.5 h-4 w-4 shrink-0 text-[#B45309]"
            aria-hidden="true"
          />
          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-1.5 font-semibold">
              <span>{{ violation.severity === 'error' ? '冲突告警' : '提醒' }}</span>
              <span v-if="violation.day_index" class="tabular-nums">
                · Day {{ violation.day_index }}
              </span>
              <span v-if="violation.poi_name">· {{ violation.poi_name }}</span>
            </div>
            <p class="mt-0.5 leading-relaxed">{{ violation.message }}</p>
          </div>
        </div>
      </div>

      <!-- 每日时间轴卡片 -->
      <div class="space-y-4">
        <article
          v-for="day in visibleDays"
          :key="day.day_index"
          class="rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-2xs"
        >
          <header class="flex flex-wrap items-center justify-between gap-2 border-b border-[#F1F5F9] pb-3">
            <div class="flex items-center gap-2">
              <span
                class="tabular-nums inline-flex h-6 items-center rounded-md bg-[#0F766E] px-2 text-xs font-semibold text-white"
              >
                Day {{ day.day_index }}
              </span>
              <span v-if="day.date" class="tabular-nums inline-flex items-center gap-1 text-xs text-[#475569]">
                <Calendar class="h-3.5 w-3.5" aria-hidden="true" />
                {{ day.date }}
              </span>
              <h3 class="text-sm font-semibold text-[#0F172A]">{{ day.theme || '行程安排' }}</h3>
            </div>

            <div class="tabular-nums flex items-center gap-3 text-xs text-[#475569]">
              <span>通勤 {{ day.total_transit_min }} 分钟</span>
              <span>{{ formatDistance(day.total_distance_m) }}</span>
              <span class="font-semibold text-[#0F172A]">¥{{ Math.round(day.estimated_cost_cny) }}</span>
            </div>
          </header>

          <ol class="mt-3 space-y-2.5">
            <li v-for="(stop, stopIdx) in day.stops" :key="`${day.day_index}-${stop.poi.poi_id}-${stopIdx}`">
              <!-- 上一段交通连接 -->
              <div
                v-if="stop.transit_from_prev"
                class="mb-2 ml-4 flex items-center gap-2 border-l-2 border-dashed border-[#CBD5E1] py-1 pl-3 text-[11px] text-[#475569]"
              >
                <Car
                  v-if="stop.transit_from_prev.mode === 'driving'"
                  class="h-3.5 w-3.5 text-[#0F766E]"
                  aria-hidden="true"
                />
                <Footprints
                  v-else-if="stop.transit_from_prev.mode === 'walking'"
                  class="h-3.5 w-3.5 text-[#0F766E]"
                  aria-hidden="true"
                />
                <Bus v-else class="h-3.5 w-3.5 text-[#0F766E]" aria-hidden="true" />
                <span>{{ getTransportLabel(stop.transit_from_prev.mode) }}</span>
                <span class="tabular-nums font-medium text-[#0F172A]">
                  {{ stop.transit_from_prev.duration_min }} 分钟
                </span>
                <span class="tabular-nums">
                  ({{ formatDistance(stop.transit_from_prev.distance_m) }})
                </span>
              </div>

              <!-- 站点按钮卡片（无嵌套交互元素） -->
              <button
                type="button"
                :data-poi-id="stop.poi.poi_id"
                :data-selected="selectedPoiId === stop.poi.poi_id ? 'true' : 'false'"
                :aria-current="selectedPoiId === stop.poi.poi_id ? 'true' : undefined"
                class="w-full cursor-pointer rounded-xl border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
                :class="
                  selectedPoiId === stop.poi.poi_id
                    ? 'border-[#0F766E] bg-[#F0FDFA] shadow-xs'
                    : 'border-[#E2E8F0] bg-[#F8FAFC] hover:border-[#CBD5E1] hover:bg-white'
                "
                @click="emit('select-poi', stop.poi.poi_id, day.day_index)"
              >
                <div class="flex flex-wrap items-start justify-between gap-2">
                  <div class="flex min-w-0 items-start gap-2.5">
                    <span
                      class="tabular-nums mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold text-white"
                      :class="
                        stop.meal_slot
                          ? 'bg-[#D97706]'
                          : stop.poi.category === 'hotel'
                            ? 'bg-[#2563EB]'
                            : 'bg-[#0F766E]'
                      "
                    >
                      {{ stopIdx + 1 }}
                    </span>
                    <div class="min-w-0">
                      <div class="flex flex-wrap items-center gap-1.5">
                        <span class="text-sm font-semibold text-[#0F172A]">{{ stop.poi.name }}</span>
                        <span
                          v-if="stop.meal_slot"
                          class="inline-flex items-center gap-1 rounded-full border border-[#FDE68A] bg-[#FFFBEB] px-2 py-0.5 text-[11px] font-medium text-[#B45309]"
                        >
                          <Utensils class="h-3 w-3" aria-hidden="true" />
                          {{ stop.meal_slot === 'lunch' ? '午餐' : '晚餐' }}
                        </span>
                        <span
                          v-else-if="stop.poi.category === 'hotel'"
                          class="inline-flex items-center gap-1 rounded-full border border-[#BFDBFE] bg-[#EFF6FF] px-2 py-0.5 text-[11px] font-medium text-[#1D4ED8]"
                        >
                          <Hotel class="h-3 w-3" aria-hidden="true" />
                          住宿
                        </span>
                        <span
                          v-else
                          class="rounded-full border border-[#E2E8F0] bg-white px-2 py-0.5 text-[11px] text-[#475569]"
                        >
                          {{ getCategoryLabel(stop.poi.category) }}
                        </span>
                      </div>

                      <p class="mt-0.5 flex items-center gap-1 text-xs text-[#475569]">
                        <MapPin class="h-3 w-3 shrink-0" aria-hidden="true" />
                        <span class="truncate">{{ stop.poi.address || stop.poi.city }}</span>
                      </p>
                    </div>
                  </div>

                  <div class="tabular-nums text-right text-xs">
                    <div class="inline-flex items-center gap-1 font-semibold text-[#0F172A]">
                      <Clock class="h-3.5 w-3.5 text-[#0F766E]" aria-hidden="true" />
                      <span>
                        {{ formatMinute(stop.arrival_minute) }} -
                        {{ formatMinute(stop.departure_minute) }}
                      </span>
                    </div>
                    <div class="mt-0.5 text-[11px] text-[#475569]">
                      <span v-if="stop.wait_minute > 0" class="mr-2 text-[#B45309]">
                        候场 {{ stop.wait_minute }}m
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

                <p v-if="stop.notes" class="mt-2 pl-8 text-xs leading-relaxed text-[#475569]">
                  {{ stop.notes }}
                </p>
              </button>
            </li>
          </ol>
        </article>
      </div>

      <!-- 攻略摘要（安全 VNode 渲染，零 v-html） -->
      <section
        v-if="itinerary.summary_markdown"
        class="rounded-xl border border-[#E2E8F0] bg-white p-4"
        aria-label="行程攻略摘要"
      >
        <div class="mb-2 flex items-center gap-1.5 text-xs font-semibold text-[#0F172A]">
          <Sparkles class="h-4 w-4 text-[#0F766E]" aria-hidden="true" />
          <span>行程攻略摘要</span>
        </div>
        <SafeSummaryMarkdown :markdown="itinerary.summary_markdown" />
      </section>

      <!-- 参考来源（严格校验 http/https 外链） -->
      <section
        v-if="safeSources.length > 0"
        class="rounded-xl border border-[#E2E8F0] bg-white p-4"
        aria-label="参考信息来源"
      >
        <div class="mb-2 flex items-center gap-1.5 text-xs font-semibold text-[#0F172A]">
          <Link2 class="h-4 w-4 text-[#0F766E]" aria-hidden="true" />
          <span>参考信息来源</span>
        </div>
        <ul class="space-y-1.5 text-xs">
          <li
            v-for="(src, idx) in safeSources"
            :key="`${src.title}-${idx}`"
            class="flex items-center justify-between gap-2 rounded-lg bg-[#F8FAFC] px-2.5 py-1.5"
          >
            <a
              v-if="src.safeUrl"
              :href="src.safeUrl"
              target="_blank"
              rel="noopener noreferrer"
              class="inline-flex min-w-0 items-center gap-1.5 font-medium text-[#0F766E] underline decoration-[#0F766E]/40 underline-offset-2 hover:text-[#115E59]"
            >
              <span class="truncate">{{ src.title }}</span>
              <ExternalLink class="h-3 w-3 shrink-0" aria-hidden="true" />
            </a>
            <span v-else class="truncate text-[#475569]">
              {{ src.title }}
            </span>
            <span v-if="!src.safeUrl" class="shrink-0 text-[11px] text-[#64748B]">纯文本来源</span>
          </li>
        </ul>
      </section>
    </template>
  </section>
</template>
