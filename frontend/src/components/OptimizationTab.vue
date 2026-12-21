<script setup lang="ts">
import { computed } from 'vue'
import type { BaselineMetrics, TripItinerary } from '../types/api'
import Stamp from './ui/Stamp.vue'

const props = defineProps<{
  itinerary: TripItinerary | null
  baselines: BaselineMetrics[]
}>()

const effectiveBaselines = computed<BaselineMetrics[]>(() => {
  if (props.baselines.length > 0) {
    return props.baselines
  }
  return props.itinerary?.metrics?.baselines ?? []
})

const hasData = computed<boolean>(
  () => Boolean(props.itinerary?.metrics) || effectiveBaselines.value.length > 0,
)

const coreTransitMin = computed<number>(() => {
  const m = props.itinerary?.metrics
  if (!m) return 0
  if (typeof m.core_transit_min === 'number' && Number.isFinite(m.core_transit_min)) {
    return m.core_transit_min
  }
  return m.total_transit_min
})

const hasMealTransitDelta = computed<boolean>(() => {
  const m = props.itinerary?.metrics
  return Boolean(
    m &&
      typeof m.core_transit_min === 'number' &&
      Number.isFinite(m.core_transit_min) &&
      m.core_transit_min !== m.total_transit_min,
  )
})

const maxTransitMin = computed<number>(() => {
  const values: number[] = []
  if (props.itinerary?.metrics) {
    values.push(coreTransitMin.value)
  }
  for (const b of effectiveBaselines.value) {
    values.push(b.total_transit_min)
  }
  return Math.max(1, ...values)
})

function formatPercent(val: number): string {
  const rounded = Math.round(val * 10) / 10
  return Number.isInteger(rounded) ? `${rounded}%` : `${rounded.toFixed(1)}%`
}

function barScaleRatio(transitMin: number): number {
  const ratio = Math.min(1, Math.max(0.06, transitMin / maxTransitMin.value))
  return Number(ratio.toFixed(4))
}

const BASELINE_LABELS: Record<string, string> = {
  recall_order: '原始召回顺序',
  greedy_nearest_neighbor: '最近邻贪心',
  pure_llm: '纯大模型直出',
}

function formatBaselineName(name: string): string {
  return BASELINE_LABELS[name] ?? name
}

const savedPctLabel = computed<string | null>(() => {
  const pct = props.itinerary?.metrics?.transit_saved_percent
  if (typeof pct !== 'number' || !Number.isFinite(pct) || pct <= 0) return null
  return `少 ${formatPercent(pct)}`
})
</script>

<template>
  <section class="flex flex-col gap-5 px-5 py-4" aria-label="行程优化与基线对比">
    <!-- 空态 -->
    <div
      v-if="!hasData"
      class="flex flex-col items-center justify-center rounded-[4px] border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] px-6 py-10 text-center"
    >
      <p class="font-serif-journal text-base font-semibold text-[var(--color-ink-900)]">
        暂无优化指标与基线数据
      </p>
      <p class="mt-1.5 text-[13px] text-[var(--color-ink-500)]">
        行程排程完成后，将自动与朴素顺序排法及纯 LLM 基线方案对比通勤效率。
      </p>
    </div>

    <template v-else>
      <!-- 主视觉：横向对比条 -->
      <section
        v-if="effectiveBaselines.length > 0 || itinerary?.metrics"
        class="rounded-[4px] border border-[var(--color-paper-300)] bg-[var(--color-paper-50)] p-4"
        aria-label="通勤效率基线对比柱状图"
      >
        <div class="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <h3 class="font-serif-journal text-base font-semibold text-[var(--color-ink-900)]">
            核心景点通勤对比
          </h3>
          <span
            v-if="itinerary?.metrics && hasMealTransitDelta"
            data-testid="opt-meal-transit-note"
            class="font-mono-id tabular-nums text-xs text-[var(--color-ink-500)]"
          >
            含餐饮全日程总通勤 {{ itinerary.metrics.total_transit_min }} 分钟
          </span>
        </div>

        <div class="space-y-3">
          <!-- 本方案（朱砂实心条） -->
          <div v-if="itinerary?.metrics" class="space-y-1">
            <div class="flex items-center justify-between gap-2 text-[13px]">
              <span class="font-serif-journal font-semibold text-[var(--color-vermilion-600)]">
                本方案
              </span>
              <div class="flex items-center gap-2">
                <span
                  data-testid="opt-current-core-transit"
                  class="font-mono-id tabular-nums font-semibold text-[var(--color-ink-900)]"
                >
                  {{ coreTransitMin }} 分钟
                </span>
                <span
                  v-if="savedPctLabel"
                  class="font-hand-journal text-xs text-[var(--color-vermilion-600)]"
                >
                  {{ savedPctLabel }}
                </span>
              </div>
            </div>

            <div class="h-3 w-full overflow-hidden rounded-[2px] bg-[var(--color-paper-100)]">
              <div
                class="h-full w-full origin-left bg-[var(--color-vermilion-600)] transition-transform duration-300"
                :style="{ transform: `scaleX(${barScaleRatio(coreTransitMin)})` }"
              />
            </div>
          </div>

          <!-- 基线方案（paper-300 条） -->
          <div v-for="b in effectiveBaselines" :key="b.baseline_name" class="space-y-1">
            <div class="flex items-center justify-between gap-2 text-[13px]">
              <span class="min-w-0 truncate text-[var(--color-ink-700)]">{{ formatBaselineName(b.baseline_name) }}</span>
              <div class="font-mono-id tabular-nums flex shrink-0 items-center gap-1.5 whitespace-nowrap text-xs">
                <span class="text-[var(--color-ink-500)]">{{ b.total_transit_min }} 分钟</span>
                <span
                  v-if="b.violation_count > 0"
                  data-testid="opt-baseline-violations"
                  class="text-[var(--color-vermilion-600)]"
                >
                  · 含 {{ b.violation_count }} 处冲突
                </span>
                <span v-else class="text-[var(--color-moss-600)]">· 无冲突</span>
              </div>
            </div>

            <div class="h-3 w-full overflow-hidden rounded-[2px] bg-[var(--color-paper-100)]">
              <div
                class="h-full w-full origin-left bg-[var(--color-paper-300)] transition-transform duration-300"
                :style="{ transform: `scaleX(${barScaleRatio(b.total_transit_min)})` }"
              />
            </div>
          </div>
        </div>
      </section>

      <!-- 4 个衬线大数字指标 -->
      <div v-if="itinerary?.metrics" class="grid grid-cols-2 gap-3">
        <div class="rounded-[4px] border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] p-3.5">
          <span class="text-xs text-[var(--color-ink-500)]">POI 锚定率</span>
          <p class="font-serif-journal tabular-nums mt-1.5 text-[28px] font-bold leading-none text-[var(--color-ink-900)]">
            {{ formatPercent(itinerary.metrics.poi_grounded_rate * 100) }}
          </p>
        </div>

        <div class="rounded-[4px] border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] p-3.5">
          <span class="text-xs text-[var(--color-ink-500)]">行程锚定率</span>
          <p class="font-serif-journal tabular-nums mt-1.5 text-[28px] font-bold leading-none text-[var(--color-ink-900)]">
            {{ formatPercent(itinerary.metrics.itinerary_grounded_rate * 100) }}
          </p>
        </div>

        <div class="overflow-hidden rounded-[4px] border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] p-3.5">
          <div class="flex flex-wrap items-center justify-between gap-1.5">
            <span class="text-xs text-[var(--color-ink-500)]">约束冲突数</span>
            <Stamp
              v-if="itinerary.metrics.violation_count === 0"
              text="无冲突"
              tone="moss"
              :rotate="-2"
            />
          </div>
          <p class="font-serif-journal tabular-nums mt-1.5 text-[28px] font-bold leading-none text-[var(--color-ink-900)]">
            {{ itinerary.metrics.violation_count }}
          </p>
        </div>

        <div class="rounded-[4px] border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] p-3.5">
          <span class="text-xs text-[var(--color-ink-500)]">平均每站通勤</span>
          <p class="font-serif-journal tabular-nums mt-1.5 text-[28px] font-bold leading-none text-[var(--color-ink-900)]">
            {{ itinerary.metrics.avg_transit_per_stop_min.toFixed(1) }}
            <span class="font-sans text-xs font-normal text-[var(--color-ink-500)]">min</span>
          </p>
        </div>
      </div>

      <!-- 静态说明文字（≤80 字） -->
      <p class="font-hand-journal border-l-2 border-[var(--color-paper-300)] pl-3 text-[13px] leading-relaxed text-[var(--color-ink-500)]">
        算法负责坐标与时间窗，模型负责理解与叙事。通过真实地理校验与时空路径规划，让每天动线顺畅且营业时间不冲突。
      </p>
    </template>
  </section>
</template>
