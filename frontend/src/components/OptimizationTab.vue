<script setup lang="ts">
import { computed } from 'vue'
import {
  Award,
  BarChart3,
  CheckCircle2,
  Clock,
  Route,
  ShieldCheck,
  TrendingDown,
} from 'lucide-vue-next'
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

function barWidthPercent(transitMin: number): string {
  const pct = Math.min(100, Math.max(6, (transitMin / maxTransitMin.value) * 100))
  return `${pct.toFixed(1)}%`
}
</script>

<template>
  <section class="flex h-full flex-col gap-4 overflow-y-auto p-4" aria-label="行程优化与基线对比">
    <div
      v-if="!hasData"
      class="flex flex-1 flex-col items-center justify-center rounded-xl border border-dashed border-[#CBD5E1] bg-[#F8FAFC] px-6 py-12 text-center"
    >
      <span
        class="mb-3 flex h-11 w-11 items-center justify-center rounded-full border border-[#E2E8F0] bg-white text-[#0F766E]"
      >
        <BarChart3 class="h-5 w-5" aria-hidden="true" />
      </span>
      <p class="text-sm font-semibold text-[#0F172A]">暂无优化指标与基线数据</p>
      <p class="mt-1 max-w-xs text-xs text-[#475569]">
        行程规划完成后，将自动计算真实落地率、通勤节省比例并与无序贪心及纯 LLM 基线方案进行对比。
      </p>
    </div>

    <template v-else>
      <!-- 核心优化指标卡 -->
      <div v-if="itinerary?.metrics" class="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <div class="rounded-xl border border-[#E2E8F0] bg-white p-3.5">
          <div class="flex items-center justify-between text-xs text-[#475569]">
            <span>行程落地率</span>
            <ShieldCheck class="h-4 w-4 text-[#0F766E]" aria-hidden="true" />
          </div>
          <p class="tabular-nums mt-1.5 text-xl font-bold text-[#0F172A]">
            {{ formatPercent(itinerary.metrics.itinerary_grounded_rate * 100) }}
          </p>
          <p class="tabular-nums mt-0.5 text-[11px] text-[#64748B]">
            POI 核验率 {{ formatPercent(itinerary.metrics.poi_grounded_rate * 100) }}
            ({{ itinerary.metrics.grounded_count }}/{{ itinerary.metrics.total_candidates }})
          </p>
        </div>

        <div class="rounded-xl border border-[#E2E8F0] bg-white p-3.5">
          <div class="flex items-center justify-between text-xs text-[#475569]">
            <span>全日程总通勤</span>
            <Clock class="h-4 w-4 text-[#0F766E]" aria-hidden="true" />
          </div>
          <p class="tabular-nums mt-1.5 text-xl font-bold text-[#0F172A]">
            {{ itinerary.metrics.total_transit_min }}
            <span class="text-xs font-normal text-[#475569]">分钟</span>
          </p>
          <p class="tabular-nums mt-0.5 text-[11px] text-[#64748B]">
            <template v-if="hasMealTransitDelta">
              核心景点通勤 {{ coreTransitMin }} 分钟 · {{ itinerary.metrics.total_distance_km.toFixed(1) }} km
            </template>
            <template v-else>
              站均 {{ itinerary.metrics.avg_transit_per_stop_min.toFixed(1) }} 分钟 ·
              {{ itinerary.metrics.total_distance_km.toFixed(1) }} km
            </template>
          </p>
        </div>

        <div class="rounded-xl border border-[#CCFBF1] bg-[#F0FDFA] p-3.5">
          <div class="flex items-center justify-between text-xs text-[#115E59]">
            <span>通勤耗时节省</span>
            <TrendingDown class="h-4 w-4 text-[#0F766E]" aria-hidden="true" />
          </div>
          <p class="tabular-nums mt-1.5 text-xl font-bold text-[#0F766E]">
            {{
              itinerary.metrics.transit_saved_percent != null
                ? formatPercent(itinerary.metrics.transit_saved_percent)
                : '--'
            }}
          </p>
          <p class="tabular-nums mt-0.5 text-[11px] text-[#115E59]">
            对比基线
            {{
              itinerary.metrics.baseline_transit_min != null
                ? `${itinerary.metrics.baseline_transit_min} 分钟`
                : '暂无'
            }}
          </p>
        </div>

        <div class="rounded-xl border border-[#E2E8F0] bg-white p-3.5">
          <div class="flex items-center justify-between text-xs text-[#475569]">
            <span>约束冲突数</span>
            <CheckCircle2
              class="h-4 w-4"
              :class="
                itinerary.metrics.violation_count === 0 ? 'text-[#0F766E]' : 'text-[#B45309]'
              "
              aria-hidden="true"
            />
          </div>
          <p class="tabular-nums mt-1.5 text-xl font-bold text-[#0F172A]">
            {{ itinerary.metrics.violation_count }}
          </p>
          <p class="mt-0.5 text-[11px] text-[#64748B]">
            {{
              itinerary.metrics.violation_count === 0
                ? '营业时间与闭馆日全部满足'
                : '存在待关注的时间窗冲突'
            }}
          </p>
        </div>
      </div>

      <!-- 基线对比条形图 -->
      <section
        v-if="effectiveBaselines.length > 0"
        class="rounded-xl border border-[#E2E8F0] bg-white p-4"
        aria-label="通勤效率基线对比柱状图"
      >
        <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-1.5 text-sm font-semibold text-[#0F172A]">
            <Route class="h-4 w-4 text-[#0F766E]" aria-hidden="true" />
            <span>核心景点通勤耗时对比（同口径，越短越优）</span>
          </div>
          <span
            v-if="itinerary?.metrics && hasMealTransitDelta"
            data-testid="opt-meal-transit-note"
            class="tabular-nums text-[11px] text-[#64748B]"
          >
            含每日餐饮接驳全日程总通勤：{{ itinerary.metrics.total_transit_min }} 分钟
          </span>
        </div>

        <div class="space-y-3">
          <!-- 当前方案（同口径核心景点通勤） -->
          <div v-if="itinerary?.metrics" class="space-y-1">
            <div class="flex items-center justify-between text-xs">
              <span class="inline-flex items-center gap-1 font-semibold text-[#0F766E]">
                <Award class="h-3.5 w-3.5" aria-hidden="true" />
                TripAgent 优化方案
              </span>
              <span
                data-testid="opt-current-core-transit"
                class="tabular-nums font-semibold text-[#0F766E]"
              >
                {{ coreTransitMin }} 分钟
              </span>
            </div>
            <div class="h-2.5 w-full overflow-hidden rounded-full bg-[#F1F5F9]">
              <div
                class="h-full rounded-full bg-[#0F766E] transition-all"
                :style="{ width: barWidthPercent(coreTransitMin) }"
              />
            </div>
          </div>

          <!-- 基线方案 -->
          <div v-for="b in effectiveBaselines" :key="b.baseline_name" class="space-y-1">
            <div class="flex items-center justify-between text-xs">
              <span class="font-medium text-[#334155]">{{ b.baseline_name }}</span>
              <span class="tabular-nums text-[#475569]">{{ b.total_transit_min }} 分钟</span>
            </div>
            <div class="h-2.5 w-full overflow-hidden rounded-full bg-[#F1F5F9]">
              <div
                class="h-full rounded-full bg-[#94A3B8] transition-all"
                :style="{ width: barWidthPercent(b.total_transit_min) }"
              />
            </div>
          </div>
        </div>
      </section>

      <!-- 基线详细指标表 -->
      <section
        v-if="effectiveBaselines.length > 0"
        class="overflow-hidden rounded-xl border border-[#E2E8F0] bg-white"
        aria-label="基线指标对比表"
      >
        <div class="border-b border-[#E2E8F0] px-4 py-3 text-sm font-semibold text-[#0F172A]">
          多维度基线对照表
        </div>
        <div class="overflow-x-auto">
          <table class="w-full border-collapse text-left text-xs">
            <thead class="bg-[#F8FAFC] text-[#475569]">
              <tr>
                <th class="px-4 py-2.5 font-medium">方案</th>
                <th class="px-4 py-2.5 font-medium">核心通勤</th>
                <th class="px-4 py-2.5 font-medium">站均通勤</th>
                <th class="px-4 py-2.5 font-medium">约束冲突</th>
                <th class="px-4 py-2.5 font-medium">真实落地率</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-[#F1F5F9] text-[#0F172A]">
              <tr v-if="itinerary?.metrics" class="bg-[#F0FDFA]/60 font-medium">
                <td class="px-4 py-2.5 text-[#0F766E]">TripAgent 当前行程</td>
                <td class="tabular-nums px-4 py-2.5">
                  {{ coreTransitMin }} 分钟
                </td>
                <td class="tabular-nums px-4 py-2.5">
                  {{ itinerary.metrics.avg_transit_per_stop_min.toFixed(1) }} 分钟
                </td>
                <td class="tabular-nums px-4 py-2.5">{{ itinerary.metrics.violation_count }}</td>
                <td class="tabular-nums px-4 py-2.5 text-[#0F766E]">
                  {{ formatPercent(itinerary.metrics.itinerary_grounded_rate * 100) }}
                </td>
              </tr>
              <tr v-for="b in effectiveBaselines" :key="`row-${b.baseline_name}`">
                <td class="px-4 py-2.5 text-[#334155]">{{ b.baseline_name }}</td>
                <td class="tabular-nums px-4 py-2.5">{{ b.total_transit_min }} 分钟</td>
                <td class="tabular-nums px-4 py-2.5">
                  {{ b.avg_transit_per_stop_min.toFixed(1) }} 分钟
                </td>
                <td class="tabular-nums px-4 py-2.5">{{ b.violation_count }}</td>
                <td class="tabular-nums px-4 py-2.5">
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
