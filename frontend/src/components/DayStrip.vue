<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ChevronDown, ChevronUp } from 'lucide-vue-next'
import type { DayPlan, ScheduledStop, TripItinerary } from '../types/api'
import TimelineTab from './TimelineTab.vue'

const props = defineProps<{
  itinerary: TripItinerary
  selectedDayIndex: number
  selectedPoiId: string | null
  expanded: boolean
}>()

const emit = defineEmits<{
  (e: 'update:expanded', val: boolean): void
  (e: 'select-day', dayIndex: number): void
  (e: 'select-poi', poiId: string, dayIndex: number): void
}>()

const dragStartY = ref<number | null>(null)
const hoveredStopId = ref<string | null>(null)
const hasEverExpanded = ref<boolean>(props.expanded)

watch(
  () => props.expanded,
  (next) => {
    if (next) hasEverExpanded.value = true
  },
)

const activeDay = computed<DayPlan | null>(() => {
  if (props.itinerary.days.length === 0) return null
  if (props.selectedDayIndex > 0) {
    const matched = props.itinerary.days.find((d) => d.day_index === props.selectedDayIndex)
    if (matched) return matched
  }
  return props.itinerary.days[0]
})

const dayWindowStart = computed<number>(() => {
  const reqStart = props.itinerary.request.day_start_minute || 540
  const stops = activeDay.value?.stops ?? []
  if (stops.length === 0) return reqStart
  return Math.min(reqStart, ...stops.map((s) => s.arrival_minute))
})

const dayWindowEnd = computed<number>(() => {
  const reqEnd = props.itinerary.request.day_end_minute || 1260
  const stops = activeDay.value?.stops ?? []
  if (stops.length === 0) return Math.max(dayWindowStart.value + 60, reqEnd)
  return Math.max(reqEnd, ...stops.map((s) => s.departure_minute), dayWindowStart.value + 60)
})

function formatMinute(totalMinutes: number): string {
  const safe = Math.max(0, Math.round(totalMinutes))
  const normalized = safe % 1440
  const hour = String(Math.floor(normalized / 60)).padStart(2, '0')
  const minute = String(normalized % 60).padStart(2, '0')
  return `${hour}:${minute}`
}

interface StripBlock {
  stop: ScheduledStop
  leftPct: number
  widthPct: number
  color: string
  mealBadge: string | null
}

const stripBlocks = computed<StripBlock[]>(() => {
  const day = activeDay.value
  if (!day) return []
  const span = Math.max(60, dayWindowEnd.value - dayWindowStart.value)
  return day.stops.map((stop) => {
    const leftPct = Math.max(0, ((stop.arrival_minute - dayWindowStart.value) / span) * 100)
    const dur = Math.max(25, stop.departure_minute - stop.arrival_minute)
    const widthPct = Math.min(100 - leftPct, Math.max(5, (dur / span) * 100))
    const isMeal = stop.meal_slot !== null || stop.poi.category === 'food'
    const color = isMeal
      ? 'var(--color-pin-food)'
      : stop.poi.category === 'hotel'
        ? 'var(--color-pin-hotel)'
        : 'var(--color-pin-scenic)'
    const mealBadge = stop.meal_slot === 'lunch' ? '午' : stop.meal_slot === 'dinner' ? '晚' : null
    return {
      stop,
      leftPct: Number(leftPct.toFixed(2)),
      widthPct: Number(widthPct.toFixed(2)),
      color,
      mealBadge,
    }
  })
})

const axisTicks = computed<Array<{ label: string; pct: number }>>(() => {
  const start = dayWindowStart.value
  const end = dayWindowEnd.value
  const mid = Math.round((start + end) / 2)
  return [
    { label: formatMinute(start), pct: 0 },
    { label: formatMinute(mid), pct: 50 },
    { label: formatMinute(end), pct: 100 },
  ]
})

function handlePointerDown(ev: PointerEvent): void {
  dragStartY.value = ev.clientY
}

function handlePointerUp(ev: PointerEvent): void {
  if (dragStartY.value === null) return
  const deltaY = ev.clientY - dragStartY.value
  dragStartY.value = null
  if (deltaY < -36) emit('update:expanded', true)
  else if (deltaY > 36) emit('update:expanded', false)
}

function handleHandleKeydown(ev: KeyboardEvent): void {
  if (ev.key === 'ArrowUp') {
    ev.preventDefault()
    emit('update:expanded', true)
  } else if (ev.key === 'ArrowDown') {
    ev.preventDefault()
    emit('update:expanded', false)
  }
}
</script>

<template>
  <section
    class="paper-shadow flex flex-col rounded-lg border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] [contain:layout_style]"
    :class="props.expanded ? 'h-[60vh]' : 'h-[168px]'"
    aria-label="底部横向日程带"
  >
    <!-- 把手栏 -->
    <div
      class="flex h-10 shrink-0 touch-none items-center justify-between border-b border-[var(--color-paper-200)] px-4"
      @pointerdown="handlePointerDown"
      @pointerup="handlePointerUp"
    >
      <div class="flex min-w-0 flex-1 items-center gap-3">
        <span class="font-serif-journal shrink-0 whitespace-nowrap text-xs font-semibold text-[var(--color-ink-900)]">
          Day {{ activeDay?.day_index ?? 1 }} 日程带
        </span>
        <span v-if="activeDay?.theme" class="font-sans truncate text-xs text-[var(--color-ink-500)]">
          {{ activeDay.theme }}
        </span>
      </div>

      <button
        type="button"
        data-testid="daystrip-toggle-btn"
        :aria-expanded="props.expanded"
        :aria-label="props.expanded ? '收起日程带' : '展开日程带'"
        class="inline-flex h-7 shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-md border border-[var(--color-paper-200)] bg-[var(--color-paper-100)] px-2.5 text-xs text-[var(--color-ink-700)] hover:text-[var(--color-ink-900)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
        @click="emit('update:expanded', !props.expanded)"
        @keydown="handleHandleKeydown"
      >
        <ChevronDown v-if="props.expanded" class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
        <ChevronUp v-else class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
        <span>{{ props.expanded ? '收起' : '展开' }}</span>
      </button>
    </div>

    <!-- 收起态：横向缩略时间轴（v-show 保持挂载，避免切换销毁与重建卡顿） -->
    <div v-show="!props.expanded" class="flex min-h-0 flex-1 flex-col justify-center px-5 py-3">
      <div v-if="stripBlocks.length === 0" class="font-hand-journal text-center text-xs text-[var(--color-ink-500)]">
        当日暂无排程站点
      </div>

      <div v-else class="relative space-y-3">
        <!-- 站点色块带 -->
        <div class="relative h-14 w-full">
          <!-- 中央通勤基线 -->
          <div
            class="absolute top-1/2 right-0 left-0 h-px -translate-y-1/2 border-t border-dashed border-[var(--color-paper-300)]"
            aria-hidden="true"
          />

          <button
            v-for="item in stripBlocks"
            :key="item.stop.poi.poi_id"
            type="button"
            data-testid="daystrip-block"
            class="journal-transition absolute top-1.5 flex h-11 cursor-pointer flex-col justify-center rounded border px-2 text-left text-[var(--color-paper-50)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-ink-900)]"
            :class="
              selectedPoiId === item.stop.poi.poi_id
                ? 'z-20 border-[var(--color-ink-900)] ring-1 ring-[var(--color-ink-900)]'
                : 'z-10 border-[var(--color-paper-50)] hover:z-20'
            "
            :style="{
              left: `${item.leftPct}%`,
              width: `${item.widthPct}%`,
              backgroundColor: item.color,
            }"
            @mouseenter="hoveredStopId = item.stop.poi.poi_id"
            @mouseleave="hoveredStopId = null"
            @click="emit('select-poi', item.stop.poi.poi_id, activeDay!.day_index)"
          >
            <span class="truncate text-xs font-medium leading-tight">
              {{ item.stop.poi.name }}
            </span>
            <span class="font-mono-id truncate text-[11px] opacity-90">
              {{ formatMinute(item.stop.arrival_minute) }}
            </span>

            <!-- 餐次角标 -->
            <span
              v-if="item.mealBadge"
              class="font-sans absolute -top-2 -right-1.5 flex h-4 w-4 items-center justify-center rounded-full border border-[var(--color-ochre-500)] bg-[var(--color-paper-50)] text-[11px] leading-none text-[var(--color-ink-900)]"
            >
              {{ item.mealBadge }}
            </span>

            <!-- Hover Tooltip -->
            <div
              v-if="hoveredStopId === item.stop.poi.poi_id"
              role="tooltip"
              class="paper-shadow pointer-events-none absolute bottom-full left-0 z-30 mb-2 w-44 rounded-lg border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] p-2.5 text-xs text-[var(--color-ink-900)]"
            >
              <p class="font-serif-journal truncate font-semibold">{{ item.stop.poi.name }}</p>
              <p class="font-mono-id text-[11px] text-[var(--color-ink-500)]">
                {{ formatMinute(item.stop.arrival_minute) }}–{{ formatMinute(item.stop.departure_minute) }}
              </p>
            </div>
          </button>
        </div>

        <!-- 时间标尺 -->
        <div class="font-mono-id flex items-center justify-between text-[11px] text-[var(--color-ink-500)]">
          <span v-for="tick in axisTicks" :key="tick.label">{{ tick.label }}</span>
        </div>
      </div>
    </div>

    <!-- 展开态（60vh）：懒挂载 + 常驻复用完整竖向时间轴 -->
    <div
      v-if="hasEverExpanded"
      v-show="props.expanded"
      class="min-h-0 flex-1 overflow-y-auto [contain:layout_style]"
    >
      <TimelineTab
        :itinerary="props.itinerary"
        :selected-day-index="props.selectedDayIndex"
        :selected-poi-id="props.selectedPoiId"
        :compact-in-strip="true"
        @select-day="emit('select-day', $event)"
        @select-poi="(poiId, dayIdx) => emit('select-poi', poiId, dayIdx)"
      />
    </div>
  </section>
</template>
