<script setup lang="ts">
import { computed, ref } from 'vue'
import { Calendar, ChevronDown, ChevronRight, Printer, Undo2, X } from 'lucide-vue-next'
import type {
  ConstraintViolation,
  ItineraryVisualDiff,
  PaceVariantOption,
  TripItinerary,
} from '../types/api'
import Annotation from './ui/Annotation.vue'

export type DetailTabKey = 'timeline' | 'logistics' | 'optimization'

const props = defineProps<{
  itinerary: TripItinerary
  activeTab: DetailTabKey
  latestDiff?: ItineraryVisualDiff | null
  canUndo?: boolean
  undoCount?: number
  quickEditPending?: boolean
}>()

const emit = defineEmits<{
  (e: 'update:activeTab', tab: DetailTabKey): void
  (e: 'focus-violation', violation: ConstraintViolation): void
  (e: 'undo'): void
  (e: 'dismiss-diff'): void
  (e: 'switch-pace', pace: 'relaxed' | 'balanced'): void
  (e: 'export-ics'): void
  (e: 'print-pdf'): void
}>()

const paceVariants = computed<PaceVariantOption[]>(() => props.itinerary.pace_variants ?? [])

function formatEndTime(minutes: number): string {
  if (!minutes || minutes <= 0) return '—'
  const clamped = Math.min(1440, Math.max(0, Math.round(minutes)))
  const h = Math.floor(clamped / 60)
  const m = clamped % 60
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`
}

const warningsExpanded = ref<boolean>(false)

const TABS: ReadonlyArray<{ key: DetailTabKey; label: string }> = [
  { key: 'timeline', label: '每日行程' },
  { key: 'logistics', label: '出行与住宿' },
  { key: 'optimization', label: '优化对比' },
]

const dateStampText = computed<string>(() => {
  const startStr = props.itinerary.request.start_date
  if (!startStr) return `${props.itinerary.days.length}日`
  const start = new Date(`${startStr}T00:00:00`)
  if (Number.isNaN(start.getTime())) return startStr
  const daysCount = Math.max(1, props.itinerary.days.length || props.itinerary.request.days || 1)
  const end = new Date(start)
  end.setDate(start.getDate() + daysCount - 1)
  return `${start.getMonth() + 1}/${start.getDate()}–${end.getMonth() + 1}/${end.getDate()}`
})

const totalStops = computed<number>(() =>
  props.itinerary.days.reduce((sum, d) => sum + d.stops.length, 0),
)

const formattedTransit = computed<string>(() => {
  const totalMin = props.itinerary.metrics?.total_transit_min ?? 0
  if (totalMin < 60) return `${Math.round(totalMin)}m`
  const h = Math.floor(totalMin / 60)
  const m = Math.round(totalMin % 60)
  return m > 0 ? `${h}h ${m}m` : `${h}h`
})

const estimatedTotalCost = computed<number>(() => {
  const land = props.itinerary.metrics?.estimated_land_total_cny
  const intercity = props.itinerary.logistics?.estimated_intercity_cost_cny ?? 0
  if (typeof land === 'number' && Number.isFinite(land) && land > 0) {
    return Math.round(land + intercity)
  }
  const daysCost = props.itinerary.days.reduce((sum, d) => sum + (d.estimated_cost_cny || 0), 0)
  const hotelNightly = props.itinerary.hotel_anchor?.estimated_cost_cny ?? 0
  const nights = Math.max(0, (props.itinerary.days.length || 1) - 1)
  return Math.round(daysCost + hotelNightly * nights + intercity)
})

const errorViolations = computed<ConstraintViolation[]>(() =>
  props.itinerary.violations.filter((v) => v.severity === 'error'),
)

const warningViolations = computed<ConstraintViolation[]>(() =>
  props.itinerary.violations.filter((v) => v.severity === 'warning'),
)

const savedPercent = computed<number | null>(() => {
  const pct = props.itinerary.metrics?.transit_saved_percent
  if (typeof pct !== 'number' || !Number.isFinite(pct) || pct <= 0) return null
  return Math.round(pct)
})
</script>

<template>
  <section
    class="border-t border-[var(--color-paper-300)] bg-[var(--color-paper-50)] px-5 pt-6"
    aria-label="行程扉页"
  >
    <!-- 64px 衬线城市名 + 朱砂圆形日期印章 -->
    <div class="flex flex-wrap items-start justify-between gap-4">
      <h2
        class="font-serif-journal text-[48px] font-bold leading-[1.05] tracking-[-0.01em] text-[var(--color-ink-900)] sm:text-[64px]"
      >
        {{ itinerary.request.destination }}
      </h2>

      <span
        class="stamp-surface font-hand-journal inline-flex h-16 w-16 shrink-0 -rotate-3 items-center justify-center rounded-full border border-[var(--color-vermilion-600)] bg-[var(--color-paper-50)] px-1 text-center text-xs font-medium leading-tight text-[var(--color-vermilion-600)]"
      >
        {{ dateStampText }}
      </span>
    </div>

    <!-- 等宽统计行 -->
    <p
      class="font-mono-id tabular-nums mt-4 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-[var(--color-ink-700)]"
    >
      <span>{{ itinerary.days.length }} 天</span>
      <span aria-hidden="true">·</span>
      <span>{{ totalStops }} 个站点</span>
      <span aria-hidden="true">·</span>
      <span>总通勤 {{ formattedTransit }}</span>
      <span aria-hidden="true">·</span>
      <span>总里程 {{ (itinerary.metrics?.total_distance_km ?? 0).toFixed(1) }} km</span>
      <span aria-hidden="true">·</span>
      <span class="font-medium text-[var(--color-ink-900)]">预估 ¥{{ estimatedTotalCost }}</span>
    </p>

    <!-- 优化节省手写批注 & 导出动作 -->
    <div class="mt-2.5 flex flex-wrap items-center justify-between gap-2">
      <button
        v-if="savedPercent !== null"
        type="button"
        class="font-hand-journal cursor-pointer text-[13px] text-[var(--color-ink-900)] underline decoration-[var(--color-vermilion-600)] decoration-2 underline-offset-4 hover:text-[var(--color-vermilion-600)]"
        @click="emit('update:activeTab', 'optimization')"
      >
        比朴素排法少走了 {{ savedPercent }}%
      </button>
      <span v-else />

      <div class="flex shrink-0 flex-wrap items-center gap-1.5">
        <button
          v-if="props.canUndo && !props.latestDiff"
          type="button"
          data-testid="undo-edit-btn"
          :disabled="props.quickEditPending"
          class="journal-transition inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--color-vermilion-600)] bg-[var(--color-paper-50)] px-2.5 py-1.5 text-xs font-medium text-[var(--color-vermilion-600)] hover:bg-[var(--color-vermilion-100)]/60 disabled:cursor-not-allowed disabled:opacity-50"
          @click="emit('undo')"
        >
          <Undo2 class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
          <span>{{ props.undoCount && props.undoCount > 1 ? `撤销调整（剩${props.undoCount}步）` : '撤销调整' }}</span>
        </button>
        <button
          type="button"
          data-testid="export-ics-btn"
          class="journal-transition inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-[var(--color-paper-200)] bg-[var(--color-paper-100)]/70 px-2.5 py-1.5 text-xs text-[var(--color-ink-700)] hover:border-[var(--color-paper-300)] hover:bg-[var(--color-paper-100)] hover:text-[var(--color-ink-900)]"
          @click="emit('export-ics')"
        >
          <Calendar class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
          <span>导出日历 (.ics)</span>
        </button>
        <button
          type="button"
          data-testid="print-pdf-btn"
          class="journal-transition inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-[var(--color-paper-200)] bg-[var(--color-paper-100)]/70 px-2.5 py-1.5 text-xs text-[var(--color-ink-700)] hover:border-[var(--color-paper-300)] hover:bg-[var(--color-paper-100)] hover:text-[var(--color-ink-900)]"
          @click="emit('print-pdf')"
        >
          <Printer class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
          <span>打印 / PDF</span>
        </button>
      </div>
    </div>

    <!-- 微调变更摘要条（Visual Diff）+ 一键撤销 -->
    <div
      v-if="props.latestDiff"
      data-testid="visual-diff-banner"
      class="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--color-vermilion-600)]/40 bg-[var(--color-vermilion-100)]/30 px-3.5 py-2.5 text-xs text-[var(--color-ink-900)]"
    >
      <p class="min-w-0 flex-1 leading-snug">{{ props.latestDiff.summary }}</p>
      <div class="flex shrink-0 items-center gap-2">
        <button
          v-if="props.canUndo"
          type="button"
          data-testid="undo-edit-btn"
          :disabled="props.quickEditPending"
          class="journal-transition inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--color-vermilion-600)] bg-[var(--color-paper-50)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-vermilion-600)] hover:bg-[var(--color-vermilion-100)]/60 disabled:cursor-not-allowed disabled:opacity-50"
          @click="emit('undo')"
        >
          <Undo2 class="h-3 w-3" :stroke-width="1.5" aria-hidden="true" />
          <span>{{ props.undoCount && props.undoCount > 1 ? `撤销本次调整（剩${props.undoCount}步）` : '撤销本次调整' }}</span>
        </button>
        <button
          type="button"
          aria-label="关闭变更摘要"
          class="cursor-pointer rounded-md p-1 text-[var(--color-ink-500)] hover:bg-[var(--color-paper-100)] hover:text-[var(--color-ink-900)]"
          @click="emit('dismiss-diff')"
        >
          <X class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
        </button>
      </div>
    </div>

    <!-- 双节奏方案一键对比切换（从容版 vs 均衡版） -->
    <div
      v-if="paceVariants.length >= 2"
      data-testid="pace-variants-switcher"
      class="mt-3 grid grid-cols-2 gap-2.5"
      role="group"
      aria-label="节奏双方案对比切换"
    >
      <button
        v-for="variant in paceVariants"
        :key="variant.pace"
        type="button"
        :data-testid="`pace-variant-${variant.pace}`"
        :aria-pressed="variant.is_current"
        :disabled="props.quickEditPending"
        class="journal-transition flex cursor-pointer flex-col items-start gap-1 rounded-lg border p-3 text-left disabled:cursor-not-allowed disabled:opacity-60"
        :class="
          variant.is_current
            ? 'border-[var(--color-vermilion-600)]/80 bg-[var(--color-vermilion-100)]/25 text-[var(--color-ink-900)]'
            : 'border-[var(--color-paper-200)] bg-[var(--color-paper-100)]/50 text-[var(--color-ink-700)] hover:border-[var(--color-paper-300)] hover:bg-[var(--color-paper-100)]'
        "
        @click="!variant.is_current && emit('switch-pace', variant.pace)"
      >
        <div class="flex w-full items-center justify-between gap-1">
          <span class="font-serif-journal text-xs font-semibold">{{ variant.label }}</span>
          <span
            v-if="variant.is_current"
            class="rounded bg-[var(--color-vermilion-600)] px-1.5 py-0.5 text-[11px] leading-none text-[var(--color-paper-50)]"
          >
            当前
          </span>
        </div>
        <span class="font-mono-id tabular-nums text-[11px] text-[var(--color-ink-500)]">
          日均 {{ variant.avg_stops_per_day }} 站 · 约 {{ formatEndTime(variant.avg_end_minute) }} 结束
        </span>
        <span class="font-mono-id tabular-nums text-[11px] text-[var(--color-ink-500)]">
          总通勤 {{ variant.total_transit_min }}m<template v-if="variant.unscheduled_count > 0"> · 备选 {{ variant.unscheduled_count }}</template>
        </span>
      </button>
    </div>

    <!-- 冲突与提醒批注 -->
    <div v-if="errorViolations.length > 0 || warningViolations.length > 0" class="mt-4 space-y-2">
      <Annotation v-if="errorViolations.length > 0" tone="error">
        <ul class="space-y-1">
          <li v-for="(v, idx) in errorViolations" :key="`err-${idx}`">
            <button
              type="button"
              class="cursor-pointer text-left hover:underline"
              @click="emit('focus-violation', v)"
            >
              <span v-if="v.day_index" class="font-mono-id mr-1">D{{ v.day_index }}</span>
              <span v-if="v.poi_name" class="font-medium">{{ v.poi_name }}：</span>
              <span>{{ v.message }}</span>
            </button>
          </li>
        </ul>
      </Annotation>

      <div v-if="warningViolations.length > 0" class="space-y-1.5">
        <button
          type="button"
          class="font-hand-journal inline-flex cursor-pointer items-center gap-1 text-xs text-[var(--color-ink-700)] hover:text-[var(--color-ink-900)]"
          @click="warningsExpanded = !warningsExpanded"
        >
          <ChevronDown v-if="warningsExpanded" class="h-3.5 w-3.5" :stroke-width="1.5" />
          <ChevronRight v-else class="h-3.5 w-3.5" :stroke-width="1.5" />
          <span>{{ warningViolations.length }} 条提醒</span>
        </button>

        <Annotation v-if="warningsExpanded" tone="warn">
          <ul class="space-y-1">
            <li v-for="(v, idx) in warningViolations" :key="`warn-${idx}`">
              <button
                type="button"
                class="cursor-pointer text-left hover:underline"
                @click="emit('focus-violation', v)"
              >
                <span v-if="v.day_index" class="font-mono-id mr-1">D{{ v.day_index }}</span>
                <span v-if="v.poi_name" class="font-medium">{{ v.poi_name }}：</span>
                <span>{{ v.message }}</span>
              </button>
            </li>
          </ul>
        </Annotation>
      </div>
    </div>

    <!-- 三个下划线式页签（不是胶囊） -->
    <div
      role="tablist"
      aria-label="行程详情视图切换"
      class="mt-5 flex items-center gap-6 border-b border-[var(--color-paper-200)]"
    >
      <button
        v-for="tab in TABS"
        :id="`canvas-tab-${tab.key}`"
        :key="tab.key"
        type="button"
        role="tab"
        :aria-selected="props.activeTab === tab.key"
        :aria-controls="`canvas-panel-${tab.key}`"
        class="journal-transition cursor-pointer border-b-2 pb-2.5 text-[13px] font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
        :class="
          props.activeTab === tab.key
            ? 'border-[var(--color-vermilion-600)] font-serif-journal font-semibold text-[var(--color-ink-900)]'
            : 'border-transparent text-[var(--color-ink-500)] hover:text-[var(--color-ink-900)]'
        "
        @click="emit('update:activeTab', tab.key)"
      >
        {{ tab.label }}
      </button>
    </div>
  </section>
</template>
