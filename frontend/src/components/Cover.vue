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

const STICKY_NOTES: ReadonlyArray<{ text: string; rotate: number }> = [
  { text: '杭州 3 天人文美食慢游，下周出发', rotate: -1.5 },
  { text: '帮我推荐 4 月适合亲子游的国内城市，玩 4 天', rotate: 1.2 },
  { text: '成都 3 天大熊猫与地道川菜之旅，预算 3000 元', rotate: -1.0 },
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
      <!-- 超大衬线标题 + 手写体副句 -->
      <div class="space-y-3 pt-2">
        <h2
          class="font-serif-journal text-[40px] font-bold leading-[1.12] tracking-[-0.01em] text-[var(--color-ink-900)]"
        >
          这次，想去哪里？
        </h2>
        <p class="font-hand-journal text-[15px] leading-[1.65] text-[var(--color-ink-500)]">
          告诉我时间、同行的人与心情，剩下的交给我。
        </p>
      </div>

      <!-- 横线信纸风格输入框 -->
      <form class="space-y-3" @submit.prevent="handleSubmit">
        <div class="relative">
          <textarea
            ref="coverInputRef"
            v-model="draft"
            data-testid="cover-input"
            rows="2"
            :disabled="props.isStreaming"
            aria-label="写下本次旅行的想法"
            :placeholder="activePlaceholder"
            class="lined-input font-sans w-full resize-none py-1.5 pr-10 text-sm leading-[1.65] text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)] disabled:cursor-not-allowed disabled:opacity-60"
            @keydown="handleKeydown"
          />
          <button
            type="submit"
            data-testid="cover-send-btn"
            :disabled="!draft.trim() || props.isStreaming"
            aria-label="开始规划"
            class="journal-transition absolute right-0 bottom-2 inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-full bg-[var(--color-vermilion-600)] text-[var(--color-paper-50)] hover:bg-[var(--color-vermilion-500)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:bg-[var(--color-paper-300)] disabled:text-[var(--color-ink-500)]"
          >
            <ArrowRight class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
          </button>
        </div>
      </form>

      <!-- 三张倾斜便签建议 -->
      <div class="space-y-2.5 pt-2">
        <p class="font-hand-journal text-xs text-[var(--color-ink-500)]">折角便签，点一下填入</p>
        <div class="flex flex-col gap-4 px-1">
          <button
            v-for="note in STICKY_NOTES"
            :key="note.text"
            type="button"
            data-testid="chat-starter-chip"
            class="journal-transition relative flex cursor-pointer items-center justify-between gap-2 rounded-[2px] border border-[var(--color-paper-300)] bg-[var(--color-paper-100)] px-3.5 py-2.5 text-left text-[13px] leading-[1.6] text-[var(--color-ink-900)] hover:border-[var(--color-vermilion-600)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
            :style="{ transform: `rotate(${note.rotate}deg)` }"
            @click="handleNoteClick(note.text)"
          >
            <!-- 顶部胶带条 -->
            <span
              class="tape-strip pointer-events-none absolute -top-1.5 left-5 h-3 w-10 -rotate-1"
              aria-hidden="true"
            />
            <span class="min-w-0 flex-1">{{ note.text }}</span>
            <span
              role="button"
              tabindex="0"
              aria-label="直接出发"
              title="直接出发"
              class="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-[var(--color-paper-300)] bg-[var(--color-paper-50)] text-[var(--color-vermilion-600)] hover:border-[var(--color-vermilion-600)] hover:bg-[var(--color-vermilion-600)] hover:text-[var(--color-paper-50)]"
              @click.stop="emit('send', note.text)"
              @keydown.enter.stop.prevent="emit('send', note.text)"
            >
              <ArrowRight class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
            </span>
          </button>
        </div>
      </div>
    </div>

    <!-- 继续翻阅：最近 3 条历史行程 -->
    <div
      v-if="recentTrips.length > 0"
      class="border-t border-dashed border-[var(--color-paper-300)] pt-4"
    >
      <p class="font-hand-journal mb-2.5 text-xs text-[var(--color-ink-500)]">继续翻阅</p>
      <div class="grid grid-cols-1 gap-2 sm:grid-cols-3 lg:grid-cols-1">
        <button
          v-for="trip in recentTrips"
          :key="trip.thread_id"
          type="button"
          class="journal-transition flex cursor-pointer items-center justify-between gap-2 rounded-[4px] border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] px-3 py-2 text-left hover:border-[var(--color-paper-300)] hover:bg-[var(--color-paper-100)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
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
