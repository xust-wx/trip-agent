<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  Activity,
  Cpu,
  Database,
  Gauge,
  Loader2,
  RefreshCw,
  Timer,
  X,
  Zap,
} from 'lucide-vue-next'
import type {
  BaselineMetrics,
  NodeTraceSpan,
  RunTraceRecord,
  RunTraceSummary,
} from '../types/api'

const props = withDefaults(
  defineProps<{
    open: boolean
    latestTrace: RunTraceSummary | null
    tracesHistory: RunTraceRecord[]
    baselines: BaselineMetrics[]
    loading?: boolean
  }>(),
  {
    loading: false,
  },
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'refresh'): void
}>()

const selectedRunId = ref<string | null>(null)

function handleKeydown(event: KeyboardEvent): void {
  if (props.open && event.key === 'Escape') {
    emit('close')
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
})

watch(
  () => [props.latestTrace?.run_id ?? null, props.tracesHistory] as const,
  ([latestId, history], oldVal) => {
    const prevLatestId = oldVal?.[0] ?? null
    const validIds = new Set<string>()
    if (latestId) {
      validIds.add(latestId)
    }
    for (const item of history) {
      if (item.run_id) {
        validIds.add(item.run_id)
      }
    }

    if (latestId && latestId !== prevLatestId) {
      selectedRunId.value = latestId
      return
    }

    if (!selectedRunId.value || !validIds.has(selectedRunId.value)) {
      selectedRunId.value = latestId ?? history[0]?.run_id ?? null
    }
  },
  { immediate: true },
)

function normalizeTraceFromRecord(rec: RunTraceRecord): RunTraceSummary {
  const p = rec.trace_payload ?? {}
  return {
    run_id: rec.run_id,
    thread_id: rec.thread_id,
    total_elapsed_ms: Number(p.total_elapsed_ms ?? rec.total_elapsed_ms ?? 0),
    llm_calls: Number(p.llm_calls ?? 0),
    prompt_tokens: Number(p.prompt_tokens ?? 0),
    completion_tokens: Number(p.completion_tokens ?? 0),
    total_tokens: Number(p.total_tokens ?? rec.total_tokens ?? 0),
    worker_wall_ms: Number(p.worker_wall_ms ?? 0),
    worker_sum_ms: Number(p.worker_sum_ms ?? 0),
    parallel_speedup: Number(p.parallel_speedup ?? 1),
    cache_hits_delta: Number(p.cache_hits_delta ?? 0),
    cache_misses_delta: Number(p.cache_misses_delta ?? 0),
    cache_hit_rate: Number(p.cache_hit_rate ?? 0),
    map_api_calls: Number(p.map_api_calls ?? 0),
    repair_rounds: Number(p.repair_rounds ?? 0),
    data_sources: (p.data_sources as Record<string, unknown>) ?? {},
    spans: Array.isArray(p.spans) ? (p.spans as NodeTraceSpan[]) : [],
  }
}

const activeTrace = computed<RunTraceSummary | null>(() => {
  if (props.latestTrace && (!selectedRunId.value || props.latestTrace.run_id === selectedRunId.value)) {
    return props.latestTrace
  }
  const matched = props.tracesHistory.find((item) => item.run_id === selectedRunId.value)
  if (matched) {
    return normalizeTraceFromRecord(matched)
  }
  if (props.latestTrace) {
    return props.latestTrace
  }
  if (props.tracesHistory.length > 0) {
    return normalizeTraceFromRecord(props.tracesHistory[0])
  }
  return null
})

const dataSourceEntries = computed<Array<{ key: string; value: string }>>(() => {
  const raw = activeTrace.value?.data_sources
  if (!raw) return []
  return Object.entries(raw).map(([key, value]) => ({
    key,
    value: String(value),
  }))
})

function spanWidthPercent(elapsedMs: number): string {
  const total = Math.max(1, activeTrace.value?.total_elapsed_ms ?? 1)
  const pct = Math.min(100, Math.max(4, (elapsedMs / total) * 100))
  return `${pct.toFixed(1)}%`
}
</script>

<template>
  <div
    v-if="open"
    class="fixed inset-0 z-50 flex justify-end"
    role="dialog"
    aria-modal="true"
    aria-label="运行观测抽屉"
  >
    <div
      class="fixed inset-0 bg-[#0F172A]/40 transition-opacity"
      aria-hidden="true"
      @click="emit('close')"
    />

    <aside
      class="relative z-10 flex h-full w-full max-w-lg flex-col border-l border-[#E2E8F0] bg-white shadow-xl"
    >
      <header class="flex items-center justify-between border-b border-[#E2E8F0] px-4 py-3.5">
        <div class="flex items-center gap-2">
          <Activity class="h-4 w-4 text-[#0F766E]" aria-hidden="true" />
          <h2 class="text-sm font-semibold text-[#0F172A]">执行链路与观测指标</h2>
        </div>

        <div class="flex items-center gap-1.5">
          <button
            type="button"
            data-testid="trace-refresh-btn"
            :disabled="loading"
            class="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[#E2E8F0] bg-white px-2.5 py-1 text-xs font-medium text-[#0F172A] transition-colors hover:bg-[#F8FAFC] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
            @click="emit('refresh')"
          >
            <Loader2 v-if="loading" class="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            <RefreshCw v-else class="h-3.5 w-3.5" aria-hidden="true" />
            <span>刷新</span>
          </button>

          <button
            type="button"
            aria-label="关闭运行观测抽屉"
            class="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-lg text-[#475569] transition-colors hover:bg-[#F1F5F9] hover:text-[#0F172A] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
            @click="emit('close')"
          >
            <X class="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </header>

      <div class="flex-1 space-y-4 overflow-y-auto p-4">
        <div
          v-if="!activeTrace"
          class="flex flex-col items-center justify-center rounded-xl border border-dashed border-[#CBD5E1] bg-[#F8FAFC] px-6 py-12 text-center"
        >
          <Activity class="mb-2 h-6 w-6 text-[#64748B]" aria-hidden="true" />
          <p class="text-sm font-semibold text-[#0F172A]">暂无运行观测记录</p>
          <p class="mt-1 text-xs text-[#475569]">
            发起或完成一次行程规划后，这里将呈现并行加速比、缓存命中率与节点 Span 耗时分解。
          </p>
        </div>

        <template v-else>
          <!-- 历史 Run 切换（多条时显示） -->
          <div v-if="tracesHistory.length > 1" class="flex flex-wrap items-center gap-1.5">
            <button
              v-for="item in tracesHistory"
              :key="item.run_id"
              type="button"
              class="font-mono-id cursor-pointer rounded-md border px-2 py-1 text-[11px] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
              :class="
                activeTrace.run_id === item.run_id
                  ? 'border-[#0F766E] bg-[#F0FDFA] font-semibold text-[#0F766E]'
                  : 'border-[#E2E8F0] bg-white text-[#475569] hover:text-[#0F172A]'
              "
              @click="selectedRunId = item.run_id"
            >
              {{ item.run_id.slice(0, 12) }}
            </button>
          </div>

          <!-- Run ID 标题栏 -->
          <div
            class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#E2E8F0] bg-[#F8FAFC] px-3.5 py-2.5 text-xs"
          >
            <div class="flex items-center gap-2">
              <span class="text-[#475569]">Run ID</span>
              <code class="font-mono-id rounded bg-white px-1.5 py-0.5 font-semibold text-[#0F172A]">
                {{ activeTrace.run_id }}
              </code>
            </div>
            <span class="tabular-nums font-medium text-[#0F766E]">
              修复轮次：{{ activeTrace.repair_rounds }}
            </span>
          </div>

          <!-- 核心 KPI 指标网格 -->
          <div class="grid grid-cols-2 gap-2.5">
            <div class="rounded-xl border border-[#E2E8F0] bg-white p-3">
              <div class="flex items-center justify-between text-[11px] text-[#475569]">
                <span>总耗时</span>
                <Timer class="h-3.5 w-3.5 text-[#0F766E]" aria-hidden="true" />
              </div>
              <p class="tabular-nums mt-1 text-lg font-bold text-[#0F172A]">
                {{ activeTrace.total_elapsed_ms }} <span class="text-xs font-normal">ms</span>
              </p>
              <p class="tabular-nums text-[11px] text-[#64748B]">
                地图 API {{ activeTrace.map_api_calls }} 次
              </p>
            </div>

            <div class="rounded-xl border border-[#CCFBF1] bg-[#F0FDFA] p-3">
              <div class="flex items-center justify-between text-[11px] text-[#115E59]">
                <span>并行加速比</span>
                <Zap class="h-3.5 w-3.5 text-[#0F766E]" aria-hidden="true" />
              </div>
              <p class="tabular-nums mt-1 text-lg font-bold text-[#0F766E]">
                {{ activeTrace.parallel_speedup.toFixed(2) }}x
              </p>
              <p class="tabular-nums text-[11px] text-[#115E59]">
                墙钟 {{ activeTrace.worker_wall_ms }}ms / 串行 {{ activeTrace.worker_sum_ms }}ms
              </p>
            </div>

            <div class="rounded-xl border border-[#E2E8F0] bg-white p-3">
              <div class="flex items-center justify-between text-[11px] text-[#475569]">
                <span>缓存命中率</span>
                <Database class="h-3.5 w-3.5 text-[#0F766E]" aria-hidden="true" />
              </div>
              <p class="tabular-nums mt-1 text-lg font-bold text-[#0F172A]">
                {{ (activeTrace.cache_hit_rate * 100).toFixed(1) }}%
              </p>
              <p class="tabular-nums text-[11px] text-[#64748B]">
                命中 +{{ activeTrace.cache_hits_delta }} / 未命中 +{{ activeTrace.cache_misses_delta }}
              </p>
            </div>

            <div class="rounded-xl border border-[#E2E8F0] bg-white p-3">
              <div class="flex items-center justify-between text-[11px] text-[#475569]">
                <span>LLM 调用与 Token</span>
                <Cpu class="h-3.5 w-3.5 text-[#0F766E]" aria-hidden="true" />
              </div>
              <p class="tabular-nums mt-1 text-lg font-bold text-[#0F172A]">
                {{ activeTrace.total_tokens }}
              </p>
              <p class="tabular-nums text-[11px] text-[#64748B]">
                {{ activeTrace.llm_calls }} 次调用 · {{ activeTrace.prompt_tokens }}/{{ activeTrace.completion_tokens }}
              </p>
            </div>
          </div>

          <!-- 数据源状态 -->
          <div v-if="dataSourceEntries.length > 0" class="flex flex-wrap items-center gap-1.5">
            <span class="text-xs font-medium text-[#475569]">数据源：</span>
            <span
              v-for="entry in dataSourceEntries"
              :key="entry.key"
              class="rounded-full border border-[#E2E8F0] bg-[#F8FAFC] px-2 py-0.5 text-[11px] text-[#334155]"
            >
              {{ entry.key }}: <strong>{{ entry.value }}</strong>
            </span>
          </div>

          <!-- 节点 Span 瀑布图 -->
          <section class="rounded-xl border border-[#E2E8F0] bg-white p-3.5" aria-label="节点耗时明细">
            <div class="mb-2.5 flex items-center gap-1.5 text-xs font-semibold text-[#0F172A]">
              <Gauge class="h-4 w-4 text-[#0F766E]" aria-hidden="true" />
              <span>节点 Span 耗时分解</span>
            </div>

            <div v-if="activeTrace.spans.length === 0" class="text-xs text-[#64748B]">
              暂无节点 Span 明细
            </div>

            <ul v-else class="space-y-2.5">
              <li
                v-for="(span, idx) in activeTrace.spans"
                :key="`${span.node}-${span.worker_id ?? idx}`"
                class="rounded-lg border border-[#F1F5F9] bg-[#F8FAFC] p-2.5"
              >
                <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div class="flex items-center gap-1.5">
                    <code class="font-mono-id font-semibold text-[#0F172A]">{{ span.node }}</code>
                    <code
                      v-if="span.worker_id"
                      class="font-mono-id rounded bg-white px-1.5 py-0.5 text-[11px] text-[#475569]"
                    >
                      {{ span.worker_id }}
                    </code>
                    <span
                      class="rounded-full px-1.5 py-0.5 text-[10px] font-medium"
                      :class="
                        span.status === 'failed' || span.status === 'error'
                          ? 'bg-[#FEF2F2] text-[#DC2626]'
                          : 'bg-[#ECFDF5] text-[#065F46]'
                      "
                    >
                      {{ span.status }}
                    </span>
                  </div>
                  <span class="tabular-nums font-semibold text-[#0F172A]">
                    {{ span.elapsed_ms }} ms
                  </span>
                </div>

                <div class="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-[#E2E8F0]">
                  <div
                    class="h-full rounded-full bg-[#0F766E]"
                    :style="{ width: spanWidthPercent(span.elapsed_ms) }"
                  />
                </div>

                <p v-if="span.summary" class="mt-1.5 text-[11px] text-[#475569]">
                  {{ span.summary }}
                </p>
              </li>
            </ul>
          </section>

          <!-- 基线对照摘要 -->
          <section
            v-if="baselines.length > 0"
            class="rounded-xl border border-[#E2E8F0] bg-white p-3.5"
            aria-label="基线对照摘要"
          >
            <h3 class="mb-2 text-xs font-semibold text-[#0F172A]">基线对照参考</h3>
            <ul class="space-y-1.5 text-xs">
              <li
                v-for="b in baselines"
                :key="b.baseline_name"
                class="flex items-center justify-between rounded-lg bg-[#F8FAFC] px-2.5 py-1.5"
              >
                <span class="font-medium text-[#334155]">{{ b.baseline_name }}</span>
                <span class="tabular-nums text-[#475569]">
                  通勤 {{ b.total_transit_min }} 分钟 · 冲突 {{ b.violation_count }}
                </span>
              </li>
            </ul>
          </section>
        </template>
      </div>
    </aside>
  </div>
</template>
