<script setup lang="ts">
import { computed } from 'vue'
import {
  AlertTriangle,
  Building2,
  CheckCircle2,
  Circle,
  Loader2,
  MapPin,
  Utensils,
} from 'lucide-vue-next'
import type { SseNodeUpdateEvent } from '../types/api'

const props = defineProps<{
  nodes: SseNodeUpdateEvent[]
  isStreaming: boolean
}>()

const NODE_LABEL_MAP: Record<string, string> = {
  load_memory_and_route: '意图识别与偏好加载',
  mark_restart: '派生新行程上下文',
  general_responder: '旅行顾问回复',
  destination_weather_advisor: '目的地与气象窗口评估',
  hitl1_wait: '等待确认目的地与日期',
  apply_hitl1_decision: '锁定目的地与出行日期',
  dispatch_workers: '并发调度信息采集',
  worker_pois: '景点并发检索与对齐',
  worker_hotels: '酒店商圈并发检索',
  worker_restaurants: '特色餐饮并发检索',
  pool_merger: '候选池去重合并',
  hitl2_wait: '等待确认景点酒店与忌口',
  revise_router: '解析局部调整意见',
  validate_custom_pois: '校验自定义景点与酒店',
  delta_planner: '局部微调规划',
  delta_fetch: '补充微调候选实体',
  spatio_temporal_optimizer: '时空路径与 TSPTW 优化',
  hard_constraint_critic: '硬约束审计',
  local_repair: '局部冲突修复',
  synthesizer: '生成结构化攻略',
}

const WORKER_KEYS = new Set(['worker_pois', 'worker_hotels', 'worker_restaurants'])

function resolveNodeKey(ev: SseNodeUpdateEvent): string {
  return ev.worker_id || ev.node
}

function getNodeLabel(ev: SseNodeUpdateEvent): string {
  const key = resolveNodeKey(ev)
  return NODE_LABEL_MAP[key] || NODE_LABEL_MAP[ev.node] || key
}

function normalizeStatus(status: string): 'running' | 'completed' | 'failed' | 'pending' {
  const s = status.toLowerCase()
  if (s === 'running' || s === 'started' || s === 'in_progress') return 'running'
  if (s === 'completed' || s === 'ok' || s === 'done' || s === 'success') return 'completed'
  if (s === 'error' || s === 'failed') return 'failed'
  return 'pending'
}

function formatStatusText(status: string): string {
  const norm = normalizeStatus(status)
  if (norm === 'running') return '执行中'
  if (norm === 'completed') return '已完成'
  if (norm === 'failed') return '异常'
  return status || '等待中'
}

function formatElapsedMs(ms?: number): string {
  if (typeof ms !== 'number' || Number.isNaN(ms)) return ''
  if (ms >= 1000) {
    return `${(ms / 1000).toFixed(2)} s`
  }
  return `${Math.round(ms)} ms`
}

const parallelWorkers = computed(() =>
  props.nodes.filter((item) => WORKER_KEYS.has(resolveNodeKey(item))),
)

const timelineNodes = computed(() =>
  props.nodes.filter((item) => !WORKER_KEYS.has(resolveNodeKey(item))),
)
</script>

<template>
  <section
    class="rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4 shadow-[var(--shadow-subtle)]"
    aria-label="节点执行进度"
  >
    <div class="mb-3 flex items-center justify-between gap-2">
      <h3 class="text-[13px] font-semibold text-[var(--ink-primary)]">规划执行进度</h3>

      <span
        v-if="isStreaming"
        class="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--accent)]"
      >
        <Loader2 class="h-3.5 w-3.5 animate-spin" :stroke-width="1.5" aria-hidden="true" />
        <span>实时同步中</span>
      </span>
      <span
        v-else
        class="inline-flex items-center gap-1.5 text-xs text-[var(--ink-muted)]"
      >
        <CheckCircle2 class="h-3.5 w-3.5 text-[var(--accent)]" :stroke-width="1.5" aria-hidden="true" />
        <span>阶段已就绪</span>
      </span>
    </div>

    <div
      v-if="nodes.length === 0 && isStreaming"
      class="flex items-center gap-2 rounded-[8px] bg-[var(--bg-subtle)] px-3 py-2 text-[13px] text-[var(--ink-secondary)]"
    >
      <Loader2 class="h-4 w-4 animate-spin text-[var(--accent)]" :stroke-width="1.5" aria-hidden="true" />
      <span>正在初始化行程规划流程…</span>
    </div>

    <!-- 并行 Worker 三路采集卡片 -->
    <div
      v-if="parallelWorkers.length > 0"
      class="mb-3 grid grid-cols-1 gap-2 sm:grid-cols-3"
    >
      <div
        v-for="worker in parallelWorkers"
        :key="`${worker.node}-${worker.worker_id}`"
        class="flex flex-col gap-1.5 rounded-[8px] border p-3"
        :class="
          normalizeStatus(worker.status) === 'failed'
            ? 'border-[var(--semantic-danger-border)] bg-[var(--semantic-danger-bg)]'
            : normalizeStatus(worker.status) === 'completed'
              ? 'border-[var(--border-hairline)] bg-[var(--bg-subtle)]'
              : 'border-[var(--accent-border)] bg-[var(--accent-soft)]/50'
        "
      >
        <div class="flex items-center justify-between gap-2">
          <span class="inline-flex min-w-0 items-center gap-1.5 text-xs font-medium text-[var(--ink-primary)]">
            <MapPin
              v-if="resolveNodeKey(worker) === 'worker_pois'"
              class="h-3.5 w-3.5 shrink-0 text-[var(--ink-muted)]"
              :stroke-width="1.5"
              aria-hidden="true"
            />
            <Building2
              v-else-if="resolveNodeKey(worker) === 'worker_hotels'"
              class="h-3.5 w-3.5 shrink-0 text-[var(--ink-muted)]"
              :stroke-width="1.5"
              aria-hidden="true"
            />
            <Utensils
              v-else
              class="h-3.5 w-3.5 shrink-0 text-[var(--ink-muted)]"
              :stroke-width="1.5"
              aria-hidden="true"
            />
            <span class="truncate">{{ getNodeLabel(worker) }}</span>
          </span>

          <Loader2
            v-if="normalizeStatus(worker.status) === 'running'"
            class="h-3.5 w-3.5 shrink-0 animate-spin text-[var(--accent)]"
            :stroke-width="1.5"
            aria-hidden="true"
          />
          <CheckCircle2
            v-else-if="normalizeStatus(worker.status) === 'completed'"
            class="h-3.5 w-3.5 shrink-0 text-[var(--accent)]"
            :stroke-width="1.5"
            aria-hidden="true"
          />
          <AlertTriangle
            v-else-if="normalizeStatus(worker.status) === 'failed'"
            class="h-3.5 w-3.5 shrink-0 text-[var(--semantic-danger)]"
            :stroke-width="1.5"
            aria-hidden="true"
          />
          <Circle
            v-else
            class="h-3.5 w-3.5 shrink-0 text-[var(--ink-muted)]"
            :stroke-width="1.5"
            aria-hidden="true"
          />
        </div>

        <p v-if="worker.summary" class="line-clamp-2 text-xs leading-relaxed text-[var(--ink-secondary)]">
          {{ worker.summary }}
        </p>

        <div class="mt-auto flex items-center justify-between pt-1 text-xs text-[var(--ink-muted)]">
          <span>{{ formatStatusText(worker.status) }}</span>
          <span v-if="formatElapsedMs(worker.elapsed_ms)" class="font-mono-num tabular-nums">
            {{ formatElapsedMs(worker.elapsed_ms) }}
          </span>
        </div>
      </div>
    </div>

    <!-- 其余主图节点步骤 -->
    <ul v-if="timelineNodes.length > 0" class="divide-y divide-[var(--border-hairline)]">
      <li
        v-for="item in timelineNodes"
        :key="`${item.node}-${item.worker_id ?? ''}`"
        class="flex items-start justify-between gap-3 py-2 text-[13px] first:pt-0 last:pb-0"
      >
        <div class="flex min-w-0 items-start gap-2.5">
          <Loader2
            v-if="normalizeStatus(item.status) === 'running'"
            class="mt-0.5 h-4 w-4 shrink-0 animate-spin text-[var(--accent)]"
            :stroke-width="1.5"
            aria-hidden="true"
          />
          <CheckCircle2
            v-else-if="normalizeStatus(item.status) === 'completed'"
            class="mt-0.5 h-4 w-4 shrink-0 text-[var(--accent)]"
            :stroke-width="1.5"
            aria-hidden="true"
          />
          <AlertTriangle
            v-else-if="normalizeStatus(item.status) === 'failed'"
            class="mt-0.5 h-4 w-4 shrink-0 text-[var(--semantic-danger)]"
            :stroke-width="1.5"
            aria-hidden="true"
          />
          <Circle
            v-else
            class="mt-0.5 h-4 w-4 shrink-0 text-[var(--ink-muted)]"
            :stroke-width="1.5"
            aria-hidden="true"
          />

          <div class="min-w-0">
            <p class="font-medium text-[var(--ink-primary)]">{{ getNodeLabel(item) }}</p>
            <p v-if="item.summary" class="truncate text-xs text-[var(--ink-secondary)]">
              {{ item.summary }}
            </p>
          </div>
        </div>

        <div class="shrink-0 pt-0.5 text-xs text-[var(--ink-muted)]">
          <span v-if="formatElapsedMs(item.elapsed_ms)" class="font-mono-num tabular-nums">
            {{ formatElapsedMs(item.elapsed_ms) }}
          </span>
          <span v-else>{{ formatStatusText(item.status) }}</span>
        </div>
      </li>
    </ul>
  </section>
</template>
