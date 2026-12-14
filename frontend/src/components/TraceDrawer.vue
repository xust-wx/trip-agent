<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RefreshCw } from 'lucide-vue-next'
import type {
  BaselineMetrics,
  NodeTraceSpan,
  RunTraceRecord,
  RunTraceSummary,
} from '../types/api'
import Drawer from './ui/Drawer.vue'
import InkButton from './ui/InkButton.vue'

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

const selectedRunId = ref<string>('')

watch(
  () => [props.latestTrace?.run_id ?? null, props.tracesHistory] as const,
  ([latestId, history], oldVal) => {
    const prevLatestId = oldVal?.[0] ?? null
    const validIds = new Set<string>()
    if (latestId) validIds.add(latestId)
    for (const item of history) {
      if (item.run_id) validIds.add(item.run_id)
    }
    if (latestId && latestId !== prevLatestId) {
      selectedRunId.value = latestId
      return
    }
    if (!selectedRunId.value || !validIds.has(selectedRunId.value)) {
      selectedRunId.value = latestId ?? history[0]?.run_id ?? ''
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
  if (matched) return normalizeTraceFromRecord(matched)
  if (props.latestTrace) return props.latestTrace
  if (props.tracesHistory.length > 0) return normalizeTraceFromRecord(props.tracesHistory[0])
  return null
})

interface WaterfallEntry {
  kind: 'single' | 'parallel'
  spans: NodeTraceSpan[]
}

const waterfallGroups = computed<WaterfallEntry[]>(() => {
  const spans = activeTrace.value?.spans ?? []
  const entries: WaterfallEntry[] = []
  let parallelBucket: NodeTraceSpan[] = []

  const flushParallel = () => {
    if (parallelBucket.length > 0) {
      entries.push({ kind: 'parallel', spans: [...parallelBucket] })
      parallelBucket = []
    }
  }

  for (const s of spans) {
    if (s.worker_id) {
      parallelBucket.push(s)
    } else {
      flushParallel()
      entries.push({ kind: 'single', spans: [s] })
    }
  }
  flushParallel()
  return entries
})

function spanBarColor(span: NodeTraceSpan): string {
  const st = span.status.toLowerCase()
  if (st === 'failed' || st === 'error') return 'var(--color-vermilion-600)'
  if (st.includes('cache')) return 'var(--color-moss-600)'
  return 'var(--color-indigo-700)'
}

function spanScaleRatio(elapsedMs: number): number {
  const total = Math.max(1, activeTrace.value?.total_elapsed_ms ?? 1)
  const ratio = Math.min(1, Math.max(0.05, elapsedMs / total))
  return Number(ratio.toFixed(4))
}

const ledgerRows = computed<Array<{ label: string; value: string }>>(() => {
  const t = activeTrace.value
  if (!t) return []
  const rows: Array<{ label: string; value: string }> = [
    { label: '修复轮次', value: String(t.repair_rounds) },
    { label: '地图 API 调用', value: `${t.map_api_calls} 次` },
  ]
  for (const [k, v] of Object.entries(t.data_sources ?? {})) {
    rows.push({ label: `数据源 · ${k}`, value: String(v) })
  }
  return rows
})

const workerMaxMs = computed<number>(() => {
  const t = activeTrace.value
  if (!t) return 1
  return Math.max(1, t.worker_sum_ms, t.worker_wall_ms)
})
</script>

<template>
  <Drawer
    :open="props.open"
    title="编辑台日志 · 执行追踪"
    aria-label="运行观测抽屉"
    close-label="关闭运行观测抽屉"
    @close="emit('close')"
  >
    <template #header-actions>
      <InkButton
        size="sm"
        data-testid="trace-refresh-btn"
        :disabled="loading"
        @click="emit('refresh')"
      >
        <RefreshCw class="h-3.5 w-3.5" :class="loading ? 'animate-spin' : ''" :stroke-width="1.5" aria-hidden="true" />
        <span>刷新</span>
      </InkButton>
    </template>

    <div class="space-y-5 p-5">
      <!-- 历史 run 下拉切换 -->
      <div v-if="tracesHistory.length > 0" class="flex items-center justify-between gap-2">
        <label for="trace-run-select" class="text-xs font-medium text-[var(--color-ink-700)]">
          运行批次
        </label>
        <select
          id="trace-run-select"
          v-model="selectedRunId"
          data-testid="trace-run-select"
          class="font-mono-id h-8 rounded-[2px] border border-[var(--color-paper-300)] bg-[var(--color-paper-50)] px-2 text-xs text-[var(--color-ink-900)] focus:border-[var(--color-vermilion-600)] focus:outline-none"
        >
          <option
            v-if="latestTrace && !tracesHistory.some((h) => h.run_id === latestTrace!.run_id)"
            :value="latestTrace.run_id"
          >
            {{ latestTrace.run_id }} (当前)
          </option>
          <option v-for="rec in tracesHistory" :key="rec.run_id" :value="rec.run_id">
            {{ rec.run_id }} · {{ rec.total_elapsed_ms }} ms
          </option>
        </select>
      </div>

      <div
        v-if="!activeTrace"
        class="rounded-[4px] border border-dashed border-[var(--color-paper-300)] px-5 py-12 text-center"
      >
        <p class="font-serif-journal text-base font-semibold text-[var(--color-ink-900)]">暂无运行观测记录</p>
        <p class="mt-1.5 text-xs text-[var(--color-ink-500)]">
          完成一次行程规划后，这里将展示并行泳道瀑布图、缓存命中率与账本指标。
        </p>
      </div>

      <template v-else>
        <!-- 顶部 4 个 40px 衬线大数字 -->
        <div class="grid grid-cols-2 gap-3">
          <div class="rounded-[4px] border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] p-3">
            <span class="text-xs text-[var(--color-ink-500)]">总耗时</span>
            <p class="font-serif-journal tabular-nums mt-1 text-[34px] font-bold leading-none text-[var(--color-ink-900)]">
              {{ activeTrace.total_elapsed_ms }}<span class="ml-1 font-mono-id text-xs font-normal text-[var(--color-ink-500)]">ms</span>
            </p>
          </div>

          <div class="rounded-[4px] border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] p-3">
            <span class="text-xs text-[var(--color-ink-500)]">LLM 调用次数</span>
            <p class="font-serif-journal tabular-nums mt-1 text-[34px] font-bold leading-none text-[var(--color-ink-900)]">
              {{ activeTrace.llm_calls }}
            </p>
          </div>

          <div class="rounded-[4px] border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] p-3">
            <span class="text-xs text-[var(--color-ink-500)]">总 Tokens</span>
            <p class="font-serif-journal tabular-nums mt-1 text-[34px] font-bold leading-none text-[var(--color-ink-900)]">
              {{ activeTrace.total_tokens }}
            </p>
          </div>

          <div class="rounded-[4px] border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] p-3">
            <span class="text-xs text-[var(--color-ink-500)]">缓存命中率</span>
            <p class="font-serif-journal tabular-nums mt-1 text-[34px] font-bold leading-none text-[var(--color-ink-900)]">
              {{ (activeTrace.cache_hit_rate * 100).toFixed(1) }}%
            </p>
          </div>
        </div>

        <!-- 并行加速比双条对比 -->
        <section class="rounded-[4px] border border-[var(--color-paper-300)] bg-[var(--color-paper-50)] p-3.5" aria-label="并行加速比">
          <div class="mb-2 flex items-baseline justify-between gap-2">
            <h3 class="font-serif-journal text-sm font-semibold text-[var(--color-ink-900)]">并行效率</h3>
            <span class="font-hand-journal text-xs text-[var(--color-vermilion-600)]">
              并行加速 ×{{ activeTrace.parallel_speedup.toFixed(1) }}
            </span>
          </div>

          <div class="space-y-2 text-xs">
            <div class="flex items-center gap-2">
              <span class="w-12 shrink-0 text-[var(--color-ink-500)]">串行合计</span>
              <div class="h-2.5 flex-1 overflow-hidden rounded-[2px] bg-[var(--color-paper-100)]">
                <div
                  class="h-full w-full origin-left bg-[var(--color-paper-300)]"
                  :style="{ transform: `scaleX(${Math.min(1, activeTrace.worker_sum_ms / workerMaxMs)})` }"
                />
              </div>
              <span class="font-mono-id tabular-nums w-16 text-right text-[var(--color-ink-700)]">
                {{ activeTrace.worker_sum_ms }} ms
              </span>
            </div>

            <div class="flex items-center gap-2">
              <span class="w-12 shrink-0 text-[var(--color-ink-900)]">实际墙钟</span>
              <div class="h-2.5 flex-1 overflow-hidden rounded-[2px] bg-[var(--color-paper-100)]">
                <div
                  class="h-full w-full origin-left bg-[var(--color-indigo-700)]"
                  :style="{ transform: `scaleX(${Math.min(1, activeTrace.worker_wall_ms / workerMaxMs)})` }"
                />
              </div>
              <span class="font-mono-id tabular-nums w-16 text-right font-medium text-[var(--color-ink-900)]">
                {{ activeTrace.worker_wall_ms }} ms
              </span>
            </div>
          </div>
        </section>

        <!-- 瀑布图（并行 worker 同组左括号标注"并行"，条上不放字） -->
        <section class="rounded-[4px] border border-[var(--color-paper-300)] bg-[var(--color-paper-50)] p-3.5" aria-label="节点耗时瀑布图">
          <h3 class="font-serif-journal mb-3 text-sm font-semibold text-[var(--color-ink-900)]">
            节点 Span 瀑布图
          </h3>

          <div v-if="waterfallGroups.length === 0" class="text-xs text-[var(--color-ink-500)]">
            暂无节点 Span 明细
          </div>

          <div v-else class="space-y-2">
            <template v-for="(grp, gIdx) in waterfallGroups" :key="gIdx">
              <!-- 并行泳道组 -->
              <div
                v-if="grp.kind === 'parallel'"
                data-testid="trace-parallel-group"
                class="flex items-stretch gap-2 border-l-2 border-[var(--color-indigo-700)] pl-2.5"
              >
                <span class="font-hand-journal shrink-0 self-center text-[11px] text-[var(--color-indigo-700)]">
                  并行
                </span>
                <div class="min-w-0 flex-1 space-y-1.5">
                  <div
                    v-for="(span, sIdx) in grp.spans"
                    :key="`${span.node}-${span.worker_id ?? sIdx}`"
                    class="flex items-center gap-2"
                  >
                    <div class="h-2.5 flex-1 overflow-hidden rounded-[2px] bg-[var(--color-paper-100)]">
                      <div
                        class="h-full w-full origin-left"
                        :style="{
                          transform: `scaleX(${spanScaleRatio(span.elapsed_ms)})`,
                          backgroundColor: spanBarColor(span),
                        }"
                      />
                    </div>
                    <span class="font-mono-id tabular-nums shrink-0 text-[11px] text-[var(--color-ink-700)]">
                      {{ span.worker_id || span.node }} · {{ span.elapsed_ms }}ms
                    </span>
                  </div>
                </div>
              </div>

              <!-- 单节点泳道 -->
              <div
                v-else
                class="flex items-center gap-2"
              >
                <div class="h-2.5 flex-1 overflow-hidden rounded-[2px] bg-[var(--color-paper-100)]">
                  <div
                    class="h-full w-full origin-left"
                    :style="{
                      transform: `scaleX(${spanScaleRatio(grp.spans[0].elapsed_ms)})`,
                      backgroundColor: spanBarColor(grp.spans[0]),
                    }"
                  />
                </div>
                <span class="font-mono-id tabular-nums shrink-0 text-[11px] text-[var(--color-ink-700)]">
                  {{ grp.spans[0].node }} · {{ grp.spans[0].elapsed_ms }}ms
                </span>
              </div>
            </template>
          </div>
        </section>

        <!-- 账本两列表格 -->
        <section class="rounded-[4px] border border-[var(--color-paper-300)] bg-[var(--color-paper-50)] p-3.5" aria-label="系统运行账本">
          <h3 class="font-serif-journal mb-2 text-sm font-semibold text-[var(--color-ink-900)]">
            数据源与修复账本
          </h3>
          <table class="w-full border-collapse text-xs">
            <tbody class="divide-y divide-[var(--color-paper-200)]">
              <tr v-for="row in ledgerRows" :key="row.label">
                <td class="py-1.5 text-[var(--color-ink-500)]">{{ row.label }}</td>
                <td class="font-mono-id py-1.5 text-right font-medium text-[var(--color-ink-900)]">
                  {{ row.value }}
                </td>
              </tr>
            </tbody>
          </table>
        </section>
      </template>
    </div>
  </Drawer>
</template>
