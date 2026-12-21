<script setup lang="ts">
import { computed } from 'vue'
import type { DayPlan, TripItinerary } from '../types/api'
import SafeMarkdown from './SafeMarkdown.vue'

const props = defineProps<{
  itinerary: TripItinerary
}>()

const WEEKDAY_LABELS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

function formatMinute(min: number): string {
  const clamped = Math.max(0, Math.min(1440, Math.round(min)))
  const h = Math.floor(clamped / 60)
  const m = clamped % 60
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`
}

function formatDayMeta(day: DayPlan): string {
  const parts: string[] = []
  if (day.date) parts.push(day.date)
  if (typeof day.weekday === 'number' && day.weekday >= 0 && day.weekday <= 6) {
    parts.push(WEEKDAY_LABELS[day.weekday])
  }
  return parts.join(' ')
}

const estimatedTotal = computed<number>(() => {
  const land = props.itinerary.metrics?.estimated_land_total_cny ?? 0
  const intercity = props.itinerary.logistics?.estimated_intercity_cost_cny ?? 0
  return Math.round(land + intercity)
})
</script>

<template>
  <article
    class="printable-journal hidden bg-white text-[#1F1B16] print:block"
    aria-label="打印版旅行手账"
  >
    <header class="border-b-2 border-[#1F1B16] pb-4">
      <h1 class="font-serif-journal text-3xl font-bold tracking-tight">
        {{ itinerary.request.destination }} · {{ itinerary.request.days }} 日旅行手账
      </h1>
      <p class="mt-2 font-mono-id text-xs text-[#3F382F]">
        出发日期：{{ itinerary.request.start_date }}
        <span v-if="itinerary.request.origin_city"> · 出发地：{{ itinerary.request.origin_city }}</span>
        · 同行 {{ itinerary.request.traveler_count }} 人
        · 总通勤 {{ Math.round(itinerary.metrics?.total_transit_min ?? 0) }} 分钟
        · 总里程 {{ (itinerary.metrics?.total_distance_km ?? 0).toFixed(1) }} km
        <span v-if="estimatedTotal > 0"> · 预估总花销 ¥{{ estimatedTotal }}</span>
      </p>
      <p v-if="itinerary.hotel_anchor" class="mt-1 text-xs text-[#3F382F]">
        锚定住宿：{{ itinerary.hotel_anchor.name }}
        <span v-if="itinerary.hotel_anchor.address">（{{ itinerary.hotel_anchor.address }}）</span>
        <span v-if="itinerary.hotel_anchor.estimated_cost_cny > 0">
          · 参考价 ¥{{ Math.round(itinerary.hotel_anchor.estimated_cost_cny) }}/晚
        </span>
      </p>
    </header>

    <section
      v-for="day in itinerary.days"
      :key="`print-day-${day.day_index}`"
      class="print-day-block mt-6 border-b border-[#D6CBB0] pb-4"
    >
      <div class="mb-3 flex items-baseline justify-between gap-2">
        <h2 class="font-serif-journal text-xl font-bold">
          Day {{ day.day_index }} · {{ day.theme || itinerary.request.destination }}
        </h2>
        <span class="font-mono-id text-xs text-[#6B6254]">
          {{ formatDayMeta(day) }} · 通勤 {{ day.total_transit_min }} 分钟 · ¥{{ Math.round(day.estimated_cost_cny) }}
        </span>
      </div>

      <table class="w-full border-collapse text-left text-xs">
        <thead>
          <tr class="border-b border-[#3F382F] text-[#3F382F]">
            <th class="w-24 py-1.5 pr-2 font-medium">时间</th>
            <th class="py-1.5 pr-2 font-medium">站点与地址</th>
            <th class="w-16 py-1.5 pr-2 font-medium">停留</th>
            <th class="w-16 py-1.5 text-right font-medium">费用</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="(stop, idx) in day.stops"
            :key="`print-stop-${day.day_index}-${stop.poi.poi_id}-${idx}`"
            class="border-b border-[#E9E1CF] align-top"
          >
            <td class="font-mono-id py-2 pr-2 whitespace-nowrap">
              {{ formatMinute(stop.arrival_minute) }}–{{ formatMinute(stop.departure_minute) }}
            </td>
            <td class="py-2 pr-2">
              <div class="font-semibold">
                <span v-if="stop.meal_slot === 'lunch'" class="mr-1 font-normal">[午餐]</span>
                <span v-else-if="stop.meal_slot === 'dinner'" class="mr-1 font-normal">[晚餐]</span>
                {{ stop.poi.name }}
              </div>
              <div v-if="stop.poi.address" class="mt-0.5 text-[11px] text-[#6B6254]">
                {{ stop.poi.address }}
              </div>
              <div v-if="stop.notes" class="mt-0.5 text-[11px] text-[#3F382F]">
                {{ stop.notes }}
              </div>
            </td>
            <td class="font-mono-id py-2 pr-2 whitespace-nowrap text-[#6B6254]">
              {{ stop.poi.suggested_duration_min }}m
            </td>
            <td class="font-mono-id py-2 text-right whitespace-nowrap">
              {{ stop.poi.estimated_cost_cny > 0 ? `¥${Math.round(stop.poi.estimated_cost_cny)}` : '免费' }}
            </td>
          </tr>
        </tbody>
      </table>
    </section>

    <section v-if="itinerary.summary_markdown" class="mt-6">
      <h2 class="font-serif-journal mb-2 text-lg font-bold">随行笔录</h2>
      <SafeMarkdown :content="itinerary.summary_markdown" variant="compact" />
    </section>
  </article>
</template>
