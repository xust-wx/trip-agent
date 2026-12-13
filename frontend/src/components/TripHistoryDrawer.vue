<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  AlertTriangle,
  GitBranch,
  Loader2,
  Plus,
  Trash2,
  X,
} from 'lucide-vue-next'
import type { TripStatus, TripSummaryDTO } from '../types/api'

const props = withDefaults(
  defineProps<{
    open: boolean
    trips: TripSummaryDTO[]
    activeThreadId: string | null
    loading: boolean
    error?: string | null
  }>(),
  {
    error: null,
  },
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'select-trip', threadId: string): void
  (e: 'delete-trip', threadId: string): void
  (e: 'new-trip'): void
}>()

const pendingDeleteId = ref<string | null>(null)

watch(
  () => props.open,
  (isOpen) => {
    if (!isOpen) {
      pendingDeleteId.value = null
    }
  },
)

function handleWindowKeydown(event: KeyboardEvent): void {
  if (!props.open) return
  if (event.key === 'Escape') {
    if (pendingDeleteId.value) {
      pendingDeleteId.value = null
      return
    }
    emit('close')
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleWindowKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleWindowKeydown)
})

function requestDelete(threadId: string): void {
  pendingDeleteId.value = threadId
}

function cancelDelete(): void {
  pendingDeleteId.value = null
}

function confirmDelete(threadId: string): void {
  pendingDeleteId.value = null
  emit('delete-trip', threadId)
}

const STATUS_META: Record<TripStatus, { label: string; dotClass: string; textClass: string }> = {
  planning: {
    label: '规划中',
    dotClass: 'bg-[var(--map-hotel)]',
    textClass: 'text-[var(--ink-secondary)]',
  },
  waiting_hitl: {
    label: '待确认',
    dotClass: 'bg-[var(--semantic-warn)]',
    textClass: 'text-[var(--semantic-warn)]',
  },
  completed: {
    label: '已完成',
    dotClass: 'bg-[var(--accent)]',
    textClass: 'text-[var(--ink-secondary)]',
  },
  failed: {
    label: '失败',
    dotClass: 'bg-[var(--semantic-danger)]',
    textClass: 'text-[var(--semantic-danger)]',
  },
  cancelled: {
    label: '已取消',
    dotClass: 'bg-[var(--ink-muted)]',
    textClass: 'text-[var(--ink-muted)]',
  },
}

function formatUpdatedAt(ts: number): string {
  if (!ts) return ''
  const date = new Date(ts > 1e12 ? ts : ts * 1000)
  if (Number.isNaN(date.getTime())) return ''
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  const hour = String(date.getHours()).padStart(2, '0')
  const minute = String(date.getMinutes()).padStart(2, '0')
  return `${month}-${day} ${hour}:${minute}`
}
</script>

<template>
  <div
    v-if="open"
    class="fixed inset-0 z-50 flex justify-start"
    role="dialog"
    aria-modal="true"
    aria-label="历史行程抽屉"
  >
    <div
      class="ui-backdrop-in fixed inset-0 bg-[#1C1917]/30"
      aria-hidden="true"
      @click="emit('close')"
    />

    <aside
      class="ui-drawer-left-in relative z-10 flex h-full w-full max-w-sm flex-col border-r border-[var(--border-hairline)] bg-[var(--bg-surface)] shadow-[var(--shadow-float)]"
    >
      <header class="flex h-14 shrink-0 items-center justify-between border-b border-[var(--border-hairline)] px-6">
        <h2 class="text-[15px] font-semibold text-[var(--ink-primary)]">历史行程记录</h2>

        <div class="flex items-center gap-2">
          <button
            type="button"
            class="ui-transition ui-press inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-[8px] bg-[var(--accent)] px-3 text-xs font-medium text-white hover:bg-[var(--accent-hover)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            @click="emit('new-trip')"
          >
            <Plus class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
            <span>新建</span>
          </button>

          <button
            type="button"
            aria-label="关闭历史行程抽屉"
            class="ui-transition inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-[8px] text-[var(--ink-muted)] hover:bg-[var(--bg-raised)] hover:text-[var(--ink-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            @click="emit('close')"
          >
            <X class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
          </button>
        </div>
      </header>

      <div
        v-if="error"
        data-testid="history-error-alert"
        role="alert"
        class="mx-4 mt-4 flex items-start gap-2.5 rounded-[8px] border border-[var(--semantic-danger-border)] bg-[var(--semantic-danger-bg)] px-3 py-2.5 text-xs text-[var(--semantic-danger)]"
      >
        <AlertTriangle class="mt-0.5 h-4 w-4 shrink-0" :stroke-width="1.5" aria-hidden="true" />
        <p class="leading-[1.6]">{{ error }}</p>
      </div>

      <div class="flex-1 overflow-y-auto bg-[var(--bg-canvas)] p-4">
        <div
          v-if="loading && trips.length === 0"
          class="flex flex-col items-center justify-center gap-2 py-12 text-xs text-[var(--ink-secondary)]"
        >
          <Loader2 class="h-5 w-5 animate-spin text-[var(--accent)]" :stroke-width="1.5" aria-hidden="true" />
          <span>正在加载历史行程…</span>
        </div>

        <div
          v-else-if="trips.length === 0"
          class="rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-5 py-10 text-center text-[13px] text-[var(--ink-secondary)]"
        >
          暂无历史行程记录，在左侧发送一段需求即可开启规划。
        </div>

        <ul v-else class="space-y-2">
          <li v-for="trip in trips" :key="trip.thread_id">
            <div
              data-testid="history-trip-item"
              class="ui-transition group relative flex items-start gap-2 rounded-[12px] border p-4"
              :class="
                trip.thread_id === activeThreadId
                  ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
                  : 'border-[var(--border-hairline)] bg-[var(--bg-surface)] hover:border-[var(--border-strong)]'
              "
            >
              <button
                type="button"
                data-testid="history-trip-select-btn"
                class="flex min-w-0 flex-1 cursor-pointer flex-col gap-2 rounded-[6px] text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
                @click="emit('select-trip', trip.thread_id)"
              >
                <p class="w-full truncate text-sm font-semibold text-[var(--ink-primary)]">
                  {{ trip.title || trip.destination || '未命名行程' }}
                </p>

                <div class="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs">
                  <span
                    class="inline-flex items-center gap-1.5 font-medium"
                    :class="STATUS_META[trip.status]?.textClass ?? STATUS_META.cancelled.textClass"
                  >
                    <span
                      class="h-1.5 w-1.5 rounded-full"
                      :class="STATUS_META[trip.status]?.dotClass ?? STATUS_META.cancelled.dotClass"
                      aria-hidden="true"
                    />
                    <span>{{ STATUS_META[trip.status]?.label ?? trip.status }}</span>
                  </span>

                  <span v-if="trip.destination" class="text-[var(--ink-secondary)]">
                    {{ trip.destination }}
                  </span>

                  <span
                    v-if="trip.has_itinerary"
                    class="rounded-[4px] bg-[var(--bg-raised)] px-1.5 py-0.5 text-xs text-[var(--ink-secondary)]"
                  >
                    已生成攻略
                  </span>

                  <span
                    v-if="trip.parent_thread_id"
                    class="inline-flex items-center gap-1 rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-xs text-[var(--ink-secondary)]"
                    :title="`派生自会话 ${trip.parent_thread_id}`"
                  >
                    <GitBranch class="h-3 w-3 text-[var(--ink-muted)]" :stroke-width="1.5" aria-hidden="true" />
                    <span>重开派生</span>
                  </span>
                </div>

                <div class="font-mono-id flex w-full items-center justify-between text-xs text-[var(--ink-muted)]">
                  <span class="truncate">{{ trip.thread_id.slice(0, 12) }}</span>
                  <span class="tabular-nums shrink-0">{{ formatUpdatedAt(trip.updated_at) }}</span>
                </div>
              </button>

              <div
                v-if="pendingDeleteId === trip.thread_id"
                data-testid="history-delete-confirm-bar"
                class="flex shrink-0 items-center gap-1.5"
              >
                <button
                  type="button"
                  data-testid="history-delete-confirm-btn"
                  class="ui-transition ui-press h-7 cursor-pointer rounded-[6px] bg-[var(--semantic-danger)] px-2 text-xs font-medium text-white hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--semantic-danger)]"
                  @click="confirmDelete(trip.thread_id)"
                >
                  确认删除
                </button>
                <button
                  type="button"
                  data-testid="history-delete-cancel-btn"
                  class="ui-transition h-7 cursor-pointer rounded-[6px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-2 text-xs font-medium text-[var(--ink-secondary)] hover:bg-[var(--bg-raised)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
                  @click="cancelDelete"
                >
                  取消
                </button>
              </div>

              <button
                v-else
                type="button"
                data-testid="history-delete-btn"
                aria-label="删除行程"
                class="ui-transition inline-flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-[6px] text-[var(--ink-muted)] hover:bg-[var(--semantic-danger-bg)] hover:text-[var(--semantic-danger)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--semantic-danger)]"
                @click="requestDelete(trip.thread_id)"
              >
                <Trash2 class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
              </button>
            </div>
          </li>
        </ul>
      </div>
    </aside>
  </div>
</template>
