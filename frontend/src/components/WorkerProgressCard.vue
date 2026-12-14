<script setup lang="ts">
import { computed } from 'vue'
import type { SseNodeUpdateEvent } from '../types/api'

const props = defineProps<{
  nodes: SseNodeUpdateEvent[]
  isStreaming: boolean
}>()

const WORKER_KEYS: ReadonlyArray<{ key: string; label: string }> = [
  { key: 'worker_pois', label: '景点' },
  { key: 'worker_hotels', label: '酒店' },
  { key: 'worker_restaurants', label: '餐厅' },
]

const WORKER_KEY_SET = new Set(WORKER_KEYS.map((w) => w.key))

function resolveNodeKey(ev: SseNodeUpdateEvent): string {
  return ev.worker_id || ev.node
}

function normalizeStatus(status: string): 'running' | 'completed' | 'failed' | 'pending' {
  const s = status.toLowerCase()
  if (s === 'running' || s === 'started' || s === 'in_progress') return 'running'
  if (s === 'completed' || s === 'ok' || s === 'done' || s === 'success') return 'completed'
  if (s === 'error' || s === 'failed') return 'failed'
  return 'pending'
}

function formatSeconds(ms?: number): string {
  if (typeof ms !== 'number' || Number.isNaN(ms)) return ''
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`
  return `${Math.round(ms)}ms`
}

interface WorkerLineItem {
  key: string
  label: string
  status: 'running' | 'completed' | 'failed' | 'pending'
  elapsedMs?: number
  summary: string
}

const parallelWorkerLines = computed<WorkerLineItem[]>(() => {
  const map = new Map<string, SseNodeUpdateEvent>()
  for (const item of props.nodes) {
    const key = resolveNodeKey(item)
    if (WORKER_KEY_SET.has(key)) {
      map.set(key, item)
    }
  }
  if (map.size === 0) return []
  return WORKER_KEYS.filter((w) => map.has(w.key)).map((w) => {
    const ev = map.get(w.key)!
    return {
      key: w.key,
      label: w.label,
      status: normalizeStatus(ev.status),
      elapsedMs: ev.elapsed_ms,
      summary: ev.summary,
    }
  })
})

const allWorkersDone = computed<boolean>(() => {
  if (parallelWorkerLines.value.length === 0) return false
  return parallelWorkerLines.value.every((w) => w.status === 'completed')
})

const parallelSummaryText = computed<string>(() => {
  if (!allWorkersDone.value) return ''
  const times = parallelWorkerLines.value
    .map((w) => w.elapsedMs)
    .filter((ms): ms is number => typeof ms === 'number' && ms > 0)
  if (times.length < 2) return ''
  const sumMs = times.reduce((a, b) => a + b, 0)
  const wallMs = Math.max(...times)
  if (sumMs <= 0 || wallMs <= 0) return ''
  const savedPct = Math.max(0, Math.round(((sumMs - wallMs) / sumMs) * 100))
  return `三路并行，最长 ${(wallMs / 1000).toFixed(1)}s，节省约 ${savedPct}%`
})

const NODE_LABEL_MAP: Record<string, string> = {
  load_memory_and_route: '读入记忆与意图',
  clarify_responder: '自然追问补齐偏好',
  mark_restart: '开启新旅程页',
  general_responder: '顾问回应',
  destination_weather_advisor: '比对目的地与气象',
  hitl1_wait: '待确认目的地与日期',
  apply_hitl1_decision: '落笔锁定出行参数',
  dispatch_workers: '分头检索景点酒店餐饮',
  pool_merger: '整理候选清单',
  hitl2_wait: '待确认清单与忌口',
  revise_router: '梳理局部调整意见',
  validate_custom_pois: '核验手写补充地点',
  delta_planner: '局部调整规划',
  delta_fetch: '补齐调整候选',
  spatio_temporal_optimizer: '时空动线排程',
  hard_constraint_critic: '核查营业与闭馆冲突',
  local_repair: '微调修整冲突',
  conflict_mediator: '协商冲突取舍方案',
  conflict_wait: '待选择冲突调整方案',
  apply_conflict_resolution: '执行方案调整并重算',
  synthesizer: '撰写手账攻略',
}

const marginNotes = computed(() =>
  props.nodes
    .filter((item) => !WORKER_KEY_SET.has(resolveNodeKey(item)))
    .map((item) => {
      const key = resolveNodeKey(item)
      return {
        id: `${item.node}-${item.worker_id ?? ''}`,
        label: NODE_LABEL_MAP[key] || NODE_LABEL_MAP[item.node] || key,
        status: normalizeStatus(item.status),
        elapsedText: formatSeconds(item.elapsed_ms),
        summary: item.summary,
      }
    }),
)
</script>

<template>
  <aside
    class="space-y-3 border-l border-[var(--color-paper-200)] pl-3 text-xs"
    aria-label="页边铅笔笔记"
  >
    <!-- 主图页边注列表 -->
    <div v-if="nodes.length === 0 && isStreaming" class="font-hand-journal text-[var(--color-ink-500)]">
      · 正在翻开地图册…
    </div>

    <ul v-if="marginNotes.length > 0" class="space-y-1">
      <li
        v-for="note in marginNotes"
        :key="note.id"
        class="font-hand-journal flex items-baseline justify-between gap-2 text-xs leading-relaxed"
        :class="
          note.status === 'completed'
            ? 'text-[var(--color-ink-400)] line-through decoration-[var(--color-paper-300)]'
            : note.status === 'failed'
              ? 'text-[var(--color-vermilion-600)]'
              : 'text-[var(--color-ink-500)]'
        "
      >
        <span class="min-w-0 truncate">· {{ note.label }}</span>
        <span v-if="note.elapsedText" class="font-mono-id shrink-0 tabular-nums text-[11px]">
          {{ note.elapsedText }}
        </span>
      </li>
    </ul>

    <!-- 三线并行铅笔线进度 -->
    <div v-if="parallelWorkerLines.length > 0" class="space-y-2 pt-1">
      <div
        v-for="worker in parallelWorkerLines"
        :key="worker.key"
        class="flex items-center gap-2.5"
      >
        <span class="font-hand-journal w-8 shrink-0 text-xs text-[var(--color-ink-500)]">
          {{ worker.label }}
        </span>

        <!-- 铅笔水平线 -->
        <div class="relative h-px flex-1 overflow-hidden bg-[var(--color-paper-200)]">
          <div
            v-if="worker.status === 'running'"
            class="journal-animate-pencil h-px w-full bg-[var(--color-ink-700)]"
          />
          <div
            v-else-if="worker.status === 'completed'"
            class="h-px w-full bg-[var(--color-moss-600)]"
          />
          <div
            v-else-if="worker.status === 'failed'"
            class="h-px w-full bg-[var(--color-vermilion-600)]"
          />
        </div>

        <!-- 端点状态 + 等宽耗时 -->
        <div class="flex shrink-0 items-center gap-1.5">
          <span
            v-if="worker.status === 'completed'"
            class="h-2 w-2 rounded-full bg-[var(--color-moss-600)]"
            aria-label="已完成"
          />
          <span
            v-else-if="worker.status === 'failed'"
            class="font-mono-id text-xs font-semibold text-[var(--color-vermilion-600)]"
            aria-label="异常"
          >
            ×
          </span>
          <span
            v-else
            class="h-2 w-2 rounded-full border border-[var(--color-ink-500)] bg-[var(--color-paper-50)]"
            aria-label="执行中"
          />

          <span
            v-if="worker.elapsedMs != null"
            class="font-mono-id tabular-nums w-12 text-right text-[11px] text-[var(--color-ink-500)]"
          >
            {{ Math.round(worker.elapsedMs) }} ms
          </span>
        </div>
      </div>

      <p v-if="parallelSummaryText" class="font-hand-journal text-xs text-[var(--color-ink-500)]">
        {{ parallelSummaryText }}
      </p>
    </div>
  </aside>
</template>
