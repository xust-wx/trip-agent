<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Loader2, RefreshCw, X } from 'lucide-vue-next'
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

function spanScaleRatio(elapsedMs: number): number {
  const total = Math.max(1, activeTrace.value?.total_elapsed_ms ?? 1)
  const ratio = Math.min(1, Math.max(0.04, elapsedMs / total))
  return Number(ratio.toFixed(4))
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
      class="ui-backdrop-in fixed inset-0 bg-[#1C1917]/30"
      aria-hidden="true"
      @click="emit('close')"
    />

    <aside
      class="ui-drawer-right-in relative z-10 flex h-full w-full max-w-lg flex-col border-l border-[var(--border-hairline)] bg-[var(--bg-surface)] shadow-[var(--shadow-float)]"
    >
      <header class="flex h-14 shrink-0 items-center justify-between border-b border-[var(--border-hairline)] px-6">
        <h2 class="text-[15px] font-semibold text-[var(--ink-primary)]">执行链路与观测指标</h2>

        <div class="flex items-center gap-2">
          <button
            type="button"
            data-testid="trace-refresh-btn"
            :disabled="loading"
            class="ui-transition ui-press inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-xs font-medium text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            @click="emit('refresh')"
          >
            <Loader2 v-if="loading" class="h-3.5 w-3.5 animate-spin" :stroke-width="1.5" aria-hidden="true" />
            <RefreshCw v-else class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
            <span>刷新</span>
          </button>

          <button
            type="button"
            aria-label="关闭运行观测抽屉"
            class="ui-transition inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-[8px] text-[var(--ink-muted)] hover:bg-[var(--bg-raised)] hover:text-[var(--ink-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            @click="emit('close')"
          >
            <X class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
          </button>
        </div>
      </header>

      <div class="flex-1 space-y-4 overflow-y-auto bg-[var(--bg-canvas)] p-6">
        <div
          v-if="!activeTrace"
          class="flex flex-col items-center justify-center rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-6 py-12 text-center"
        >
          <p class="text-[15px] font-semibold text-[var(--ink-primary)]">暂无运行观测记录</p>
          <p class="mt-1.5 max-w-xs text-[13px] leading-[1.6] text-[var(--ink-secondary)]">
            发起或完成一次行程规划后，这里将呈现并行加速比、缓存命中率与节点 Span 耗时分解。
          </p>
        </div>

        <template v-else>
          <!-- 历史 Run 切换（多条时显示） -->
          <div v-if="tracesHistory.length > 1" class="flex flex-wrap items-center gap-2">
            <button
              v-for="item in tracesHistory"
              :key="item.run_id"
              type="button"
              class="ui-transition font-mono-id h-7 cursor-pointer rounded-[6px] border px-2.5 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
              :class="
                activeTrace.run_id === item.run_id
                  ? 'border-[var(--accent)] bg-[var(--accent-soft)] font-medium text-[var(--accent)]'
                  : 'border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]'
              "
              @click="selectedRunId = item.run_id"
            >
              {{ item.run_id.slice(0, 12) }}
            </button>
          </div>

          <!-- Run ID 标题栏 -->
          <div
            class="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-4 py-3 text-xs"
          >
            <div class="flex items-center gap-2">
              <span class="text-[var(--ink-muted)]">Run ID</span>
              <code class="font-mono-id rounded-[4px] bg-[var(--bg-raised)] px-2 py-0.5 font-medium text-[var(--ink-primary)]">
                {{ activeTrace.run_id }}
              </code>
            </div>
            <span class="font-mono-num tabular-nums font-medium text-[var(--ink-secondary)]">
              修复轮次 {{ activeTrace.repair_rounds }}
            </span>
          </div>

          <!-- 核心 KPI 指标网格（静谧纸白、无冗余装饰图标） -->
          <div class="grid grid-cols-2 gap-3">
            <div class="rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-subtle)]">
              <span class="text-xs text-[var(--ink-secondary)]">总耗时</span>
              <p class="font-mono-num tabular-nums mt-2 text-2xl font-medium leading-none text-[var(--ink-primary)]">
                {{ activeTrace.total_elapsed_ms }}
                <span class="text-xs font-normal text-[var(--ink-muted)]">ms</span>
              </p>
              <p class="font-mono-num tabular-nums mt-2 text-xs text-[var(--ink-muted)]">
                地图 API {{ activeTrace.map_api_calls }} 次
              </p>
            </div>

            <div class="rounded-[12px] border border-[var(--border-hairline)] border-l-2 border-l-[var(--accent)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-subtle)]">
              <span class="text-xs text-[var(--ink-secondary)]">并行加速比</span>
              <p class="font-mono-num tabular-nums mt-2 text-2xl font-medium leading-none text-[var(--accent)]">
                {{ activeTrace.parallel_speedup.toFixed(2) }}x
              </p>
              <p class="font-mono-num tabular-nums mt-2 text-xs text-[var(--ink-muted)]">
                墙钟 {{ activeTrace.worker_wall_ms }} ms / 串行 {{ activeTrace.worker_sum_ms }} ms
              </p>
            </div>

            <div class="rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-subtle)]">
              <span class="text-xs text-[var(--ink-secondary)]">缓存命中率</span>
              <p class="font-mono-num tabular-nums mt-2 text-2xl font-medium leading-none text-[var(--ink-primary)]">
                {{ (activeTrace.cache_hit_rate * 100).toFixed(1) }}%
              </p>
              <p class="font-mono-num tabular-nums mt-2 text-xs text-[var(--ink-muted)]">
                命中 +{{ activeTrace.cache_hits_delta }} / 未命中 +{{ activeTrace.cache_misses_delta }}
              </p>
            </div>

            <div class="rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-subtle)]">
              <span class="text-xs text-[var(--ink-secondary)]">LLM 调用与 Token</span>
              <p class="font-mono-num tabular-nums mt-2 text-2xl font-medium leading-none text-[var(--ink-primary)]">
                {{ activeTrace.total_tokens }}
              </p>
              <p class="font-mono-num tabular-nums mt-2 text-xs text-[var(--ink-muted)]">
                {{ activeTrace.llm_calls }} 次 · {{ activeTrace.prompt_tokens }}/{{ activeTrace.completion_tokens }}
              </p>
            </div>
          </div>

          <!-- 数据源状态 -->
          <div v-if="dataSourceEntries.length > 0" class="flex flex-wrap items-center gap-2 text-xs">
            <span class="text-[var(--ink-muted)]">数据源</span>
            <span
              v-for="entry in dataSourceEntries"
              :key="entry.key"
              class="font-mono-id rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 py-0.5 text-xs text-[var(--ink-secondary)]"
            >
              {{ entry.key }}: <strong class="font-medium text-[var(--ink-primary)]">{{ entry.value }}</strong>
            </span>
          </div>

          <!-- 节点 Span 瀑布图 -->
          <section
            class="rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-subtle)]"
            aria-label="节点耗时明细"
          >
            <h3 class="mb-3 text-sm font-semibold text-[var(--ink-primary)]">节点 Span 耗时分解</h3>

            <div v-if="activeTrace.spans.length === 0" class="text-xs text-[var(--ink-muted)]">
              暂无节点 Span 明细
            </div>

            <ul v-else class="space-y-3">
              <li
                v-for="(span, idx) in activeTrace.spans"
                :key="`${span.node}-${span.worker_id ?? idx}`"
                class="rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] p-3"
              >
                <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div class="flex flex-wrap items-center gap-1.5">
                    <code class="font-mono-id font-medium text-[var(--ink-primary)]">{{ span.node }}</code>
                    <code
                      v-if="span.worker_id"
                      class="font-mono-id rounded-[4px] bg-[var(--bg-surface)] px-1.5 py-0.5 text-xs text-[var(--ink-secondary)]"
                    >
                      {{ span.worker_id }}
                    </code>
                    <span
                      class="rounded-[4px] px-1.5 py-0.5 text-xs font-medium"
                      :class="
                        span.status === 'failed' || span.status === 'error'
                          ? 'bg-[var(--semantic-danger-bg)] text-[var(--semantic-danger)]'
                          : 'bg-[var(--semantic-positive-bg)] text-[var(--semantic-positive)]'
                      "
                    >
                      {{ span.status }}
                    </span>
                  </div>
                  <span class="font-mono-num tabular-nums font-medium text-[var(--ink-primary)]">
                    {{ span.elapsed_ms }} ms
                  </span>
                </div>

                <div class="mt-2 h-1.5 w-full overflow-hidden rounded-[4px] bg-[var(--bg-raised)]">
                  <div
                    class="h-full w-full origin-left rounded-[4px] bg-[var(--accent)]"
                    :style="{ transform: `scaleX(${spanScaleRatio(span.elapsed_ms)})` }"
                  />
                </div>

                <p v-if="span.summary" class="mt-2 text-xs leading-relaxed text-[var(--ink-secondary)]">
                  {{ span.summary }}
                </p>
              </li>
            </ul>
          </section>

          <!-- 基线对照摘要 -->
          <section
            v-if="baselines.length > 0"
            class="rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-subtle)]"
            aria-label="基线对照摘要"
          >
            <h3 class="mb-3 text-sm font-semibold text-[var(--ink-primary)]">基线对照参考</h3>
            <ul class="divide-y divide-[var(--border-hairline)] text-xs">
              <li
                v-for="b in baselines"
                :key="b.baseline_name"
                class="flex items-center justify-between py-2 first:pt-0 last:pb-0"
              >
                <span class="font-medium text-[var(--ink-secondary)]">{{ b.baseline_name }}</span>
                <span class="font-mono-num tabular-nums text-[var(--ink-muted)]">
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
