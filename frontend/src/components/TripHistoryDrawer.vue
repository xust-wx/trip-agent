<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { MoreHorizontal } from 'lucide-vue-next'
import type { TripStatus, TripSummaryDTO } from '../types/api'
import Annotation from './ui/Annotation.vue'
import Drawer from './ui/Drawer.vue'
import InkButton from './ui/InkButton.vue'
import Stamp from './ui/Stamp.vue'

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

const menuOpenId = ref<string | null>(null)
const pendingDeleteId = ref<string | null>(null)

const visibleTrips = computed<TripSummaryDTO[]>(() =>
  props.trips.filter(
    (trip) =>
      !(
        trip.status === 'completed' &&
        !trip.has_itinerary &&
        !trip.destination &&
        trip.title === '新行程' &&
        trip.thread_id !== props.activeThreadId
      ),
  ),
)

watch(
  () => props.open,
  (isOpen) => {
    if (!isOpen) {
      menuOpenId.value = null
      pendingDeleteId.value = null
    }
  },
)

const STATUS_STAMP: Record<TripStatus, { label: string; tone: 'indigo' | 'ochre' | 'moss' | 'vermilion' | 'ink' }> = {
  planning: { label: '规划中', tone: 'indigo' },
  waiting_hitl: { label: '待确认', tone: 'ochre' },
  completed: { label: '已完成', tone: 'moss' },
  failed: { label: '失败', tone: 'vermilion' },
  cancelled: { label: '已取消', tone: 'ink' },
}

function formatDate(ts: number): string {
  if (!ts) return ''
  const d = new Date(ts > 1e12 ? ts : ts * 1000)
  if (Number.isNaN(d.getTime())) return ''
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

function toggleMenu(threadId: string): void {
  if (menuOpenId.value === threadId) {
    menuOpenId.value = null
    pendingDeleteId.value = null
  } else {
    menuOpenId.value = threadId
    pendingDeleteId.value = null
  }
}

function requestDelete(threadId: string): void {
  pendingDeleteId.value = threadId
}

function cancelDelete(): void {
  pendingDeleteId.value = null
  menuOpenId.value = null
}

function confirmDelete(threadId: string): void {
  pendingDeleteId.value = null
  menuOpenId.value = null
  emit('delete-trip', threadId)
}
</script>

<template>
  <Drawer
    :open="props.open"
    title="旧车票 · 历史行程"
    aria-label="历史行程抽屉"
    close-label="关闭历史行程抽屉"
    @close="emit('close')"
  >
    <template #header-actions>
      <InkButton variant="primary" size="sm" @click="emit('new-trip')">
        新建行程
      </InkButton>
    </template>

    <div class="space-y-4 p-5">
      <Annotation
        v-if="error"
        data-testid="history-error-alert"
        tone="error"
        role="alert"
      >
        {{ error }}
      </Annotation>

      <!-- 静态纸条加载骨架（不使用 shimmer） -->
      <div v-if="loading && visibleTrips.length === 0" class="space-y-3" aria-label="正在加载历史行程">
        <div
          v-for="n in 3"
          :key="n"
          class="h-20 rounded-[4px] border border-[var(--color-paper-200)] bg-[var(--color-paper-100)]"
        />
      </div>

      <!-- 线稿旅行箱空态 -->
      <div
        v-else-if="visibleTrips.length === 0"
        class="flex flex-col items-center justify-center rounded-[4px] border border-dashed border-[var(--color-paper-300)] px-5 py-12 text-center"
      >
        <svg class="mb-3 h-12 w-12 text-[var(--color-ink-500)]" viewBox="0 0 48 48" fill="none" aria-hidden="true">
          <rect x="8" y="14" width="32" height="24" rx="2" stroke="currentColor" stroke-width="1.5" />
          <path d="M18 14v-3a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v3" stroke="currentColor" stroke-width="1.5" />
          <line x1="16" y1="14" x2="16" y2="38" stroke="#D6CBB0" stroke-width="1.5" />
          <line x1="32" y1="14" x2="32" y2="38" stroke="#D6CBB0" stroke-width="1.5" />
        </svg>
        <p class="font-hand-journal text-sm text-[var(--color-ink-700)]">
          还没有行程，去规划第一趟吧
        </p>
      </div>

      <!-- 旧车票/票根列表 -->
      <ul v-else class="space-y-3">
        <li v-for="trip in visibleTrips" :key="trip.thread_id">
          <div
            data-testid="history-trip-item"
            class="journal-transition rounded-[4px] border p-3.5"
            :class="
              trip.thread_id === activeThreadId
                ? 'paper-double-border bg-[var(--color-paper-100)]'
                : 'border-[var(--color-paper-300)] bg-[var(--color-paper-50)] hover:bg-[var(--color-paper-100)]/60'
            "
          >
            <div class="flex items-start justify-between gap-2">
              <button
                type="button"
                data-testid="history-trip-select-btn"
                class="min-w-0 flex-1 cursor-pointer text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
                @click="emit('select-trip', trip.thread_id)"
              >
                <div class="flex items-baseline justify-between gap-2">
                  <span class="font-serif-journal truncate text-lg font-semibold text-[var(--color-ink-900)]">
                    {{ trip.destination || trip.title || '未名手账' }}
                  </span>
                  <span class="font-mono-id tabular-nums shrink-0 text-xs text-[var(--color-ink-500)]">
                    {{ formatDate(trip.updated_at) }}
                  </span>
                </div>

                <p v-if="trip.title && trip.destination" class="mt-0.5 truncate text-xs text-[var(--color-ink-700)]">
                  {{ trip.title }}
                </p>

                <p
                  v-if="trip.start_date || trip.days"
                  data-testid="history-trip-meta"
                  class="font-mono-id tabular-nums mt-0.5 text-[11px] text-[var(--color-ink-500)]"
                >
                  <span v-if="trip.start_date">{{ trip.start_date }} 出发</span>
                  <span v-if="trip.start_date && trip.days"> · </span>
                  <span v-if="trip.days">{{ trip.days }} 天</span>
                </p>

                <div class="mt-2.5 flex flex-wrap items-center gap-2">
                  <Stamp
                    :text="STATUS_STAMP[trip.status]?.label ?? trip.status"
                    :tone="STATUS_STAMP[trip.status]?.tone ?? 'ink'"
                    :rotate="-2"
                  />
                  <span
                    v-if="trip.parent_thread_id"
                    class="font-hand-journal text-xs text-[var(--color-indigo-700)]"
                  >
                    重开派生
                  </span>
                  <span class="font-mono-id ml-auto text-[11px] text-[var(--color-ink-400)]">
                    {{ trip.thread_id.slice(0, 10) }}
                  </span>
                </div>
              </button>

              <!-- ⋯ 菜单触发器 -->
              <button
                type="button"
                aria-label="更多操作"
                class="inline-flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-[2px] text-[var(--color-ink-500)] hover:bg-[var(--color-paper-200)] hover:text-[var(--color-ink-900)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
                @click="toggleMenu(trip.thread_id)"
              >
                <MoreHorizontal class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
              </button>
            </div>

            <!-- 就地展开菜单与级联删除二次确认 -->
            <div
              v-if="menuOpenId === trip.thread_id"
              class="ticket-perforation mt-3 pt-2.5"
            >
              <div
                v-if="pendingDeleteId === trip.thread_id"
                data-testid="history-delete-confirm-bar"
                class="space-y-2"
              >
                <p class="text-xs text-[var(--color-vermilion-600)]">
                  将级联删除该行程的所有记录与追踪，确认继续？
                </p>
                <div class="flex items-center justify-end gap-2">
                  <InkButton
                    size="sm"
                    data-testid="history-delete-cancel-btn"
                    @click="cancelDelete"
                  >
                    取消
                  </InkButton>
                  <InkButton
                    variant="primary"
                    size="sm"
                    data-testid="history-delete-confirm-btn"
                    @click="confirmDelete(trip.thread_id)"
                  >
                    确认删除
                  </InkButton>
                </div>
              </div>

              <div v-else class="flex justify-end">
                <InkButton
                  variant="danger"
                  size="sm"
                  data-testid="history-delete-btn"
                  @click="requestDelete(trip.thread_id)"
                >
                  删除该行程
                </InkButton>
              </div>
            </div>
          </div>
        </li>
      </ul>
    </div>
  </Drawer>
</template>
