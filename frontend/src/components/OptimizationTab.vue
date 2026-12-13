<script setup lang="ts">
import { computed } from 'vue'
import type { BaselineMetrics, TripItinerary } from '../types/api'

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
</script>

<template>
  <section class="flex h-full flex-col gap-4 overflow-y-auto p-4" aria-label="行程优化与基线对比">
    <!-- 安静空态 -->
    <div
      v-if="!hasData"
      class="flex flex-1 flex-col items-center justify-center rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-6 py-12 text-center shadow-[var(--shadow-subtle)]"
    >
      <svg class="mb-4 h-7 w-40 text-[var(--border-strong)]" viewBox="0 0 160 28" fill="none" aria-hidden="true">
        <rect x="20" y="4" width="62" height="4" rx="2" fill="#0F6E66" fill-opacity="0.45" />
        <rect x="20" y="12" width="96" height="4" rx="2" fill="currentColor" fill-opacity="0.55" />
        <rect x="20" y="20" width="120" height="4" rx="2" fill="currentColor" fill-opacity="0.35" />
      </svg>
      <p class="text-[15px] font-semibold text-[var(--ink-primary)]">暂无优化指标与基线数据</p>
      <p class="mt-1.5 max-w-sm text-[13px] leading-[1.6] text-[var(--ink-secondary)]">
        行程规划完成后，将自动计算真实落地率、通勤节省比例并与无序贪心及纯 LLM 基线进行对照。
      </p>
    </div>

    <template v-else>
      <!-- 不对称主次指标布局：突出核心节省数字 + 三项紧凑数值卡（零装饰图标） -->
      <div v-if="itinerary?.metrics" class="grid gap-3 xl:grid-cols-12">
        <!-- 主指标：通勤耗时节省 -->
        <div
          class="flex flex-col justify-between rounded-[12px] border border-[var(--border-hairline)] border-l-2 border-l-[var(--accent)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-subtle)] xl:col-span-5"
        >
          <span class="text-xs font-medium text-[var(--ink-secondary)]">通勤耗时节省</span>
          <p class="font-mono-num tabular-nums mt-2 text-[32px] font-medium leading-none text-[var(--accent)]">
            {{
              itinerary.metrics.transit_saved_percent != null
                ? formatPercent(itinerary.metrics.transit_saved_percent)
                : '--'
            }}
          </p>
          <p class="font-mono-num tabular-nums mt-3 text-xs text-[var(--ink-muted)]">
            对比基线
            {{
              itinerary.metrics.baseline_transit_min != null
                ? `${itinerary.metrics.baseline_transit_min} 分钟`
                : '暂无'
            }}
          </p>
        </div>

        <!-- 三项紧凑支持指标 -->
        <div class="grid gap-3 sm:grid-cols-3 xl:col-span-7">
          <div
            class="flex flex-col justify-between rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-subtle)]"
          >
            <span class="text-xs text-[var(--ink-secondary)]">行程落地率</span>
            <p class="font-mono-num tabular-nums mt-2 text-2xl font-medium leading-none text-[var(--ink-primary)]">
              {{ formatPercent(itinerary.metrics.itinerary_grounded_rate * 100) }}
            </p>
            <p class="font-mono-num tabular-nums mt-2 text-xs text-[var(--ink-muted)]">
              POI 核验 {{ formatPercent(itinerary.metrics.poi_grounded_rate * 100) }}（{{
                itinerary.metrics.grounded_count
              }}/{{ itinerary.metrics.total_candidates }}）
            </p>
          </div>

          <div
            class="flex flex-col justify-between rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-subtle)]"
          >
            <span class="text-xs text-[var(--ink-secondary)]">全日程总通勤</span>
            <p class="font-mono-num tabular-nums mt-2 text-2xl font-medium leading-none text-[var(--ink-primary)]">
              {{ itinerary.metrics.total_transit_min }}
              <span class="font-sans text-xs font-normal text-[var(--ink-muted)]">分钟</span>
            </p>
            <p class="font-mono-num tabular-nums mt-2 text-xs text-[var(--ink-muted)]">
              <template v-if="hasMealTransitDelta">
                核心 {{ coreTransitMin }} 分钟 · {{ itinerary.metrics.total_distance_km.toFixed(1) }} km
              </template>
              <template v-else>
                站均 {{ itinerary.metrics.avg_transit_per_stop_min.toFixed(1) }} 分钟 ·
                {{ itinerary.metrics.total_distance_km.toFixed(1) }} km
              </template>
            </p>
          </div>

          <div
            class="flex flex-col justify-between rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-subtle)]"
          >
            <span class="text-xs text-[var(--ink-secondary)]">约束冲突数</span>
            <p
              class="font-mono-num tabular-nums mt-2 text-2xl font-medium leading-none"
              :class="
                itinerary.metrics.violation_count === 0
                  ? 'text-[var(--ink-primary)]'
                  : 'text-[var(--semantic-warn)]'
              "
            >
              {{ itinerary.metrics.violation_count }}
            </p>
            <p class="mt-2 text-xs text-[var(--ink-muted)]">
              {{
                itinerary.metrics.violation_count === 0
                  ? '营业时间与闭馆日全部满足'
                  : '存在待关注的时间窗冲突'
              }}
            </p>
          </div>
        </div>
      </div>

      <!-- 刻度化基线对比条形图（transform scaleX，无 width 动画） -->
      <section
        v-if="effectiveBaselines.length > 0"
        class="rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-subtle)]"
        aria-label="通勤效率基线对比柱状图"
      >
        <div class="mb-4 flex flex-wrap items-center justify-between gap-2">
          <h3 class="text-[15px] font-semibold text-[var(--ink-primary)]">
            核心景点通勤耗时对比（同口径，越短越优）
          </h3>
          <span
            v-if="itinerary?.metrics && hasMealTransitDelta"
            data-testid="opt-meal-transit-note"
            class="font-mono-num tabular-nums text-xs text-[var(--ink-muted)]"
          >
            含每日餐饮接驳总通勤 {{ itinerary.metrics.total_transit_min }} 分钟
          </span>
        </div>

        <div class="space-y-4">
          <!-- 当前优化方案：唯一主强调色 -->
          <div v-if="itinerary?.metrics" class="space-y-1.5">
            <div class="flex items-center justify-between text-[13px]">
              <span class="font-medium text-[var(--accent)]">TripAgent 优化方案</span>
              <span
                data-testid="opt-current-core-transit"
                class="font-mono-num tabular-nums font-semibold text-[var(--accent)]"
              >
                {{ coreTransitMin }} 分钟
              </span>
            </div>
            <div class="relative h-2.5 w-full overflow-hidden rounded-[4px] bg-[var(--bg-raised)]">
              <div
                class="pointer-events-none absolute inset-y-0 left-1/4 w-px bg-[var(--bg-surface)]/80"
                aria-hidden="true"
              />
              <div
                class="pointer-events-none absolute inset-y-0 left-1/2 w-px bg-[var(--bg-surface)]/80"
                aria-hidden="true"
              />
              <div
                class="pointer-events-none absolute inset-y-0 left-3/4 w-px bg-[var(--bg-surface)]/80"
                aria-hidden="true"
              />
              <div
                class="h-full w-full origin-left rounded-[4px] bg-[var(--accent)] transition-transform duration-300 ease-[var(--ease-out-quart)]"
                :style="{ transform: `scaleX(${barScaleRatio(coreTransitMin)})` }"
              />
            </div>
          </div>

          <!-- 基线方案：沉静暖灰 -->
          <div v-for="b in effectiveBaselines" :key="b.baseline_name" class="space-y-1.5">
            <div class="flex items-center justify-between text-[13px]">
              <span class="text-[var(--ink-secondary)]">{{ b.baseline_name }}</span>
              <span class="font-mono-num tabular-nums text-[var(--ink-secondary)]">
                {{ b.total_transit_min }} 分钟
              </span>
            </div>
            <div class="relative h-2.5 w-full overflow-hidden rounded-[4px] bg-[var(--bg-raised)]">
              <div
                class="pointer-events-none absolute inset-y-0 left-1/4 w-px bg-[var(--bg-surface)]/80"
                aria-hidden="true"
              />
              <div
                class="pointer-events-none absolute inset-y-0 left-1/2 w-px bg-[var(--bg-surface)]/80"
                aria-hidden="true"
              />
              <div
                class="pointer-events-none absolute inset-y-0 left-3/4 w-px bg-[var(--bg-surface)]/80"
                aria-hidden="true"
              />
              <div
                class="h-full w-full origin-left rounded-[4px] bg-[#C7C1B5] transition-transform duration-300 ease-[var(--ease-out-quart)]"
                :style="{ transform: `scaleX(${barScaleRatio(b.total_transit_min)})` }"
              />
            </div>
          </div>
        </div>
      </section>

      <!-- 多维度基线对照表 -->
      <section
        v-if="effectiveBaselines.length > 0"
        class="overflow-hidden rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] shadow-[var(--shadow-subtle)]"
        aria-label="基线指标对比表"
      >
        <div class="border-b border-[var(--border-hairline)] px-5 py-3 text-sm font-semibold text-[var(--ink-primary)]">
          多维度基线对照表
        </div>
        <div class="overflow-x-auto">
          <table class="w-full border-collapse text-[13px]">
            <thead class="bg-[var(--bg-subtle)] text-xs text-[var(--ink-muted)]">
              <tr class="border-b border-[var(--border-hairline)]">
                <th class="px-5 py-3 text-left font-medium">方案</th>
                <th class="px-4 py-3 text-right font-medium">核心通勤</th>
                <th class="px-4 py-3 text-right font-medium">站均通勤</th>
                <th class="px-4 py-3 text-right font-medium">约束冲突</th>
                <th class="px-5 py-3 text-right font-medium">真实落地率</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-[var(--border-hairline)] text-[var(--ink-primary)]">
              <tr v-if="itinerary?.metrics" class="bg-[var(--accent-soft)] font-medium">
                <td class="px-5 py-3 text-left text-[var(--accent)]">TripAgent 当前行程</td>
                <td class="font-mono-num tabular-nums px-4 py-3 text-right">
                  {{ coreTransitMin }} 分钟
                </td>
                <td class="font-mono-num tabular-nums px-4 py-3 text-right">
                  {{ itinerary.metrics.avg_transit_per_stop_min.toFixed(1) }} 分钟
                </td>
                <td class="font-mono-num tabular-nums px-4 py-3 text-right">
                  {{ itinerary.metrics.violation_count }}
                </td>
                <td class="font-mono-num tabular-nums px-5 py-3 text-right text-[var(--accent)]">
                  {{ formatPercent(itinerary.metrics.itinerary_grounded_rate * 100) }}
                </td>
              </tr>
              <tr
                v-for="b in effectiveBaselines"
                :key="`row-${b.baseline_name}`"
                class="ui-transition hover:bg-[var(--bg-subtle)]"
              >
                <td class="px-5 py-3 text-left text-[var(--ink-secondary)]">{{ b.baseline_name }}</td>
                <td class="font-mono-num tabular-nums px-4 py-3 text-right">
                  {{ b.total_transit_min }} 分钟
                </td>
                <td class="font-mono-num tabular-nums px-4 py-3 text-right">
                  {{ b.avg_transit_per_stop_min.toFixed(1) }} 分钟
                </td>
                <td class="font-mono-num tabular-nums px-4 py-3 text-right">
                  {{ b.violation_count }}
                </td>
                <td class="font-mono-num tabular-nums px-5 py-3 text-right">
                  {{ formatPercent(b.grounded_rate * 100) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
  </section>
</template>
