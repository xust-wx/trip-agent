<script setup lang="ts">
import {
  CheckCircle2,
  GitBranch,
  History,
  Loader2,
  MapPin,
  Plus,
  Trash2,
  X,
} from 'lucide-vue-next'
import type { TripStatus, TripSummaryDTO } from '../types/api'

defineProps<{
  open: boolean
  trips: TripSummaryDTO[]
  activeThreadId: string | null
  loading: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'select-trip', threadId: string): void
  (e: 'delete-trip', threadId: string): void
  (e: 'new-trip'): void
}>()

const STATUS_META: Record<TripStatus, { label: string; badgeClass: string }> = {
  planning: {
    label: '规划中',
    badgeClass: 'border-[#BAE6FD] bg-[#F0F9FF] text-[#0369A1]',
  },
  waiting_hitl: {
    label: '待确认',
    badgeClass: 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]',
  },
  completed: {
    label: '已完成',
    badgeClass: 'border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]',
  },
  failed: {
    label: '失败',
    badgeClass: 'border-[#FECACA] bg-[#FEF2F2] text-[#B91C1C]',
  },
  cancelled: {
    label: '已取消',
    badgeClass: 'border-[#E2E8F0] bg-[#F1F5F9] text-[#475569]',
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
      class="fixed inset-0 bg-[#0F172A]/40 transition-opacity"
      aria-hidden="true"
      @click="emit('close')"
    />

    <aside
      class="relative z-10 flex h-full w-full max-w-sm flex-col border-r border-[#E2E8F0] bg-white shadow-xl"
    >
      <div class="flex items-center justify-between border-b border-[#E2E8F0] px-4 py-3.5">
        <div class="flex items-center gap-2">
          <History class="h-4 w-4 text-[#0F766E]" aria-hidden="true" />
          <h2 class="text-sm font-semibold text-[#0F172A]">历史行程记录</h2>
        </div>

        <div class="flex items-center gap-1.5">
          <button
            type="button"
            class="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-[#0F766E] px-2.5 py-1 text-xs font-medium text-white transition-colors hover:bg-[#115E59] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
            @click="emit('new-trip')"
          >
            <Plus class="h-3.5 w-3.5" aria-hidden="true" />
            <span>新建</span>
          </button>

          <button
            type="button"
            aria-label="关闭历史行程抽屉"
            class="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-lg text-[#475569] transition-colors hover:bg-[#F1F5F9] hover:text-[#0F172A] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
            @click="emit('close')"
          >
            <X class="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>

      <div class="flex-1 overflow-y-auto bg-[#F6F8FA] p-3">
        <div
          v-if="loading && trips.length === 0"
          class="flex flex-col items-center justify-center gap-2 py-12 text-xs text-[#475569]"
        >
          <Loader2 class="h-5 w-5 animate-spin text-[#0F766E]" aria-hidden="true" />
          <span>正在加载历史行程...</span>
        </div>

        <div
          v-else-if="trips.length === 0"
          class="rounded-xl border border-dashed border-[#CBD5E1] bg-white px-4 py-10 text-center text-xs text-[#475569]"
        >
          暂无历史行程记录，发送一段需求即可开启规划。
        </div>

        <ul v-else class="space-y-2">
          <li v-for="trip in trips" :key="trip.thread_id">
            <div
              data-testid="history-trip-item"
              role="button"
              tabindex="0"
              class="group relative flex cursor-pointer flex-col gap-2 rounded-xl border p-3 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
              :class="
                trip.thread_id === activeThreadId
                  ? 'border-[#0F766E] bg-[#F0FDFA]'
                  : 'border-[#E2E8F0] bg-white hover:border-[#CBD5E1] hover:bg-[#F8FAFC]'
              "
              @click="emit('select-trip', trip.thread_id)"
              @keydown.enter.prevent="emit('select-trip', trip.thread_id)"
              @keydown.space.prevent="emit('select-trip', trip.thread_id)"
            >
              <div class="flex items-start justify-between gap-2">
                <div class="min-w-0 flex-1">
                  <p class="truncate text-sm font-semibold text-[#0F172A]">
                    {{ trip.title || trip.destination || '未命名行程' }}
                  </p>
                </div>

                <button
                  type="button"
                  data-testid="history-delete-btn"
                  aria-label="删除行程"
                  class="inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-[#64748B] transition-colors hover:bg-[#FEF2F2] hover:text-[#DC2626] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#DC2626]"
                  @click.stop="emit('delete-trip', trip.thread_id)"
                >
                  <Trash2 class="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>

              <div class="flex flex-wrap items-center gap-1.5 text-xs">
                <span
                  class="inline-flex items-center rounded-full border px-2 py-0.5 font-medium"
                  :class="STATUS_META[trip.status]?.badgeClass ?? STATUS_META.cancelled.badgeClass"
                >
                  {{ STATUS_META[trip.status]?.label ?? trip.status }}
                </span>

                <span
                  v-if="trip.destination"
                  class="inline-flex items-center gap-1 rounded-full bg-[#F1F5F9] px-2 py-0.5 font-medium text-[#334155]"
                >
                  <MapPin class="h-3 w-3 text-[#0F766E]" aria-hidden="true" />
                  <span>{{ trip.destination }}</span>
                </span>

                <span
                  v-if="trip.has_itinerary"
                  class="inline-flex items-center gap-1 rounded-full bg-[#ECFDF5] px-2 py-0.5 font-medium text-[#047857]"
                >
                  <CheckCircle2 class="h-3 w-3" aria-hidden="true" />
                  <span>已生成攻略</span>
                </span>

                <span
                  v-if="trip.parent_thread_id"
                  class="inline-flex items-center gap-1 rounded-full border border-[#DBEAFE] bg-[#EFF6FF] px-2 py-0.5 font-medium text-[#1D4ED8]"
                  :title="`派生自会话 ${trip.parent_thread_id}`"
                >
                  <GitBranch class="h-3 w-3" aria-hidden="true" />
                  <span>重开派生</span>
                </span>
              </div>

              <div class="flex items-center justify-between text-[11px] text-[#64748B]">
                <span class="font-mono-id truncate">{{ trip.thread_id.slice(0, 12) }}</span>
                <span class="tabular-nums shrink-0">{{ formatUpdatedAt(trip.updated_at) }}</span>
              </div>
            </div>
          </li>
        </ul>
      </div>
    </aside>
  </div>
</template>
