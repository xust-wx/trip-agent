<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { ArrowRight } from 'lucide-vue-next'
import type { TripSummaryDTO } from '../types/api'

const props = withDefaults(
  defineProps<{
    trips: TripSummaryDTO[]
    isStreaming?: boolean
  }>(),
  {
    isStreaming: false,
  },
)

const emit = defineEmits<{
  (e: 'send', message: string): void
  (e: 'select-trip', threadId: string): void
}>()

const PLACEHOLDERS: ReadonlyArray<string> = [
  '五一想带爸妈去杭州，慢一点',
  '三天两夜成都吃吃吃，顺便看大熊猫',
  '四月想去一个气候舒服的南方小城走走',
]

const STICKY_NOTES: ReadonlyArray<{ text: string }> = [
  { text: '杭州 3 天人文美食慢游，下周出发' },
  { text: '帮我推荐 4 月适合亲子游的国内城市，玩 4 天' },
  { text: '成都 3 天大熊猫与地道川菜之旅，预算 3000 元' },
]

const draft = ref<string>('')
const coverInputRef = ref<HTMLTextAreaElement | null>(null)
const placeholderIdx = ref<number>(0)
let rotateTimer: ReturnType<typeof setInterval> | null = null

const activePlaceholder = computed<string>(() => PLACEHOLDERS[placeholderIdx.value])
const recentTrips = computed<TripSummaryDTO[]>(() =>
  props.trips
    .filter(
      (trip) =>
        !(
          trip.status === 'completed' &&
          !trip.has_itinerary &&
          !trip.destination &&
          trip.title === '新行程'
        ),
    )
    .slice(0, 3),
)

function handleSubmit(): void {
  const clean = draft.value.trim()
  if (!clean || props.isStreaming) return
  draft.value = ''
  emit('send', clean)
}

function handleKeydown(ev: KeyboardEvent): void {
  if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) {
    ev.preventDefault()
    handleSubmit()
  }
}

async function handleNoteClick(text: string): Promise<void> {
  draft.value = text
  await nextTick()
  coverInputRef.value?.focus()
}

function formatShortDate(ts: number): string {
  if (!ts) return ''
  const d = new Date(ts > 1e12 ? ts : ts * 1000)
  if (Number.isNaN(d.getTime())) return ''
  return `${d.getMonth() + 1}/${d.getDate()}`
}

onMounted(() => {
  rotateTimer = setInterval(() => {
    placeholderIdx.value = (placeholderIdx.value + 1) % PLACEHOLDERS.length
  }, 4000)
})

onBeforeUnmount(() => {
  if (rotateTimer) {
    clearInterval(rotateTimer)
    rotateTimer = null
  }
})
</script>

<template>
  <section
    class="flex min-h-full flex-col justify-between gap-8 px-6 py-8"
    aria-label="旅行手账封面"
  >
    <div class="space-y-6">
      <!-- 超大衬线标题 + 清晰副句 -->
      <div class="space-y-3 pt-2">
        <h2
          class="font-serif-journal text-[36px] font-bold leading-[1.15] tracking-[-0.01em] text-[var(--color-ink-900)] sm:text-[40px]"
        >
          这次，想去哪里？
        </h2>
        <p class="font-sans text-sm leading-relaxed text-[var(--color-ink-500)]">
          告诉我时间、同行的人与偏好，其余交给我整理。
        </p>
      </div>

      <!-- 宣纸卡片输入框 -->
      <form class="space-y-3" @submit.prevent="handleSubmit">
        <div
          class="journal-transition relative rounded-xl border border-[var(--color-paper-300)] bg-[var(--color-paper-50)] px-3.5 py-3 shadow-[0_1px_2px_rgba(31,27,22,0.04)] focus-within:border-[var(--color-ink-700)]"
        >
          <textarea
            ref="coverInputRef"
            v-model="draft"
            data-testid="cover-input"
            rows="2"
            :disabled="props.isStreaming"
            aria-label="写下本次旅行的想法"
            :placeholder="activePlaceholder"
            class="font-sans w-full resize-none bg-transparent pr-10 text-sm leading-[1.65] text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)] focus:outline-none disabled:cursor-not-allowed disabled:opacity-60"
            @keydown="handleKeydown"
          />
          <button
            type="submit"
            data-testid="cover-send-btn"
            :disabled="!draft.trim() || props.isStreaming"
            aria-label="开始规划"
            class="journal-transition absolute right-3 bottom-3 inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-full bg-[var(--color-vermilion-600)] text-[var(--color-paper-50)] hover:bg-[var(--color-vermilion-500)] active:scale-[0.97] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:bg-[var(--color-paper-200)] disabled:text-[var(--color-ink-400)]"
          >
            <ArrowRight class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
          </button>
        </div>
      </form>

      <!-- 书签式示例灵感（端正对齐，无倾斜胶带噪音） -->
      <div class="space-y-3 pt-1">
        <p class="font-sans text-xs font-medium text-[var(--color-ink-500)]">快速开始</p>
        <div class="flex flex-col gap-2.5">
          <div
            v-for="note in STICKY_NOTES"
            :key="note.text"
            class="journal-transition flex items-center justify-between gap-3 rounded-lg border border-[var(--color-paper-200)] border-l-2 border-l-[var(--color-paper-300)] bg-[var(--color-paper-100)]/60 px-3.5 py-3 text-[13px] leading-[1.6] text-[var(--color-ink-900)] hover:border-[var(--color-paper-300)] hover:border-l-[var(--color-vermilion-600)] hover:bg-[var(--color-paper-100)]"
          >
            <button
              type="button"
              data-testid="chat-starter-chip"
              class="min-w-0 flex-1 cursor-pointer text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
              @click="handleNoteClick(note.text)"
            >
              {{ note.text }}
            </button>
            <button
              type="button"
              aria-label="直接出发"
              title="直接出发"
              class="journal-transition inline-flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-full border border-[var(--color-paper-300)] bg-[var(--color-paper-50)] text-[var(--color-vermilion-600)] hover:border-[var(--color-vermilion-600)] hover:bg-[var(--color-vermilion-600)] hover:text-[var(--color-paper-50)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
              @click="emit('send', note.text)"
            >
              <ArrowRight class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- 继续翻阅：最近 3 条历史行程 -->
    <div
      v-if="recentTrips.length > 0"
      class="border-t border-[var(--color-paper-200)] pt-5"
    >
      <p class="font-sans mb-2.5 text-xs font-medium text-[var(--color-ink-500)]">继续翻阅</p>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-3 lg:grid-cols-1">
        <button
          v-for="trip in recentTrips"
          :key="trip.thread_id"
          type="button"
          class="journal-transition flex cursor-pointer items-center justify-between gap-2 rounded-lg border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] px-3.5 py-2.5 text-left hover:border-[var(--color-paper-300)] hover:bg-[var(--color-paper-100)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
          @click="emit('select-trip', trip.thread_id)"
        >
          <div class="flex min-w-0 items-center gap-2">
            <span
              class="h-2 w-2 shrink-0 rounded-full"
              :class="
                trip.status === 'completed'
                  ? 'bg-[var(--color-moss-600)]'
                  : trip.status === 'failed'
                    ? 'bg-[var(--color-vermilion-600)]'
                    : 'bg-[var(--color-indigo-700)]'
              "
              aria-hidden="true"
            />
            <span class="font-serif-journal truncate text-sm font-semibold text-[var(--color-ink-900)]">
              {{ trip.destination || trip.title || '未名手账' }}
            </span>
          </div>
          <span class="font-mono-id shrink-0 text-xs text-[var(--color-ink-500)]">
            {{ formatShortDate(trip.updated_at) }}
          </span>
        </button>
      </div>
    </div>
  </section>
</template>
