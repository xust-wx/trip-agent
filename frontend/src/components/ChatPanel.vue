<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import {
  AlertTriangle,
  ArrowUpRight,
  History,
  Loader2,
  RotateCcw,
  Send,
  Square,
} from 'lucide-vue-next'
import type {
  HITL1Payload,
  HITL2Payload,
  PendingInterruptDTO,
  ResumeStreamRequest,
  SseNodeUpdateEvent,
  TripMessageDTO,
} from '../types/api'
import Hitl1Card from './Hitl1Card.vue'
import Hitl2Card from './Hitl2Card.vue'
import SafeMarkdown from './SafeMarkdown.vue'
import WorkerProgressCard from './WorkerProgressCard.vue'

const props = defineProps<{
  messages: TripMessageDTO[]
  nodeUpdates: SseNodeUpdateEvent[]
  pendingInterrupt: PendingInterruptDTO | null
  streamingText: string
  streamError: string | null
  isStreaming: boolean
  isCancelling: boolean
  hasItinerary: boolean
}>()

const emit = defineEmits<{
  (e: 'send', message: string): void
  (e: 'stop'): void
  (e: 'submit-hitl', payload: ResumeStreamRequest): void
  (e: 'open-history'): void
  (e: 'new-trip'): void
}>()

const STARTER_CHIPS: ReadonlyArray<string> = [
  '杭州 3 天人文美食慢游，下周出发',
  '帮我推荐 4 月适合亲子游的国内城市，玩 4 天',
  '成都 3 天大熊猫与地道川菜之旅，预算 3000 元',
]

const TWEAK_CHIPS: ReadonlyArray<string> = [
  '第 2 天改轻松些',
  '晚餐换火锅',
  '帮我换家更近的酒店',
]

const draftMessage = ref<string>('')
const scrollContainerRef = ref<HTMLElement | null>(null)
const autoScrollPinned = ref<boolean>(true)
const AUTO_SCROLL_THRESHOLD_PX = 80

function isNearBottom(el: HTMLElement): boolean {
  return el.scrollHeight - el.scrollTop - el.clientHeight <= AUTO_SCROLL_THRESHOLD_PX
}

function handleScrollContainerScroll(): void {
  const el = scrollContainerRef.value
  if (!el) return
  autoScrollPinned.value = isNearBottom(el)
}

const hitl1Payload = computed<HITL1Payload | null>(() => {
  if (props.pendingInterrupt?.interrupt_type !== 'hitl1') {
    return null
  }
  const raw = props.pendingInterrupt.payload as Partial<HITL1Payload>
  return {
    destinations: Array.isArray(raw.destinations) ? raw.destinations : [],
    date_windows: Array.isArray(raw.date_windows) ? raw.date_windows : [],
    suggested_origin_city:
      typeof raw.suggested_origin_city === 'string' ? raw.suggested_origin_city : null,
    prompt_message: typeof raw.prompt_message === 'string' ? raw.prompt_message : '',
  }
})

const hitl2Payload = computed<HITL2Payload | null>(() => {
  if (props.pendingInterrupt?.interrupt_type !== 'hitl2') {
    return null
  }
  const raw = props.pendingInterrupt.payload as Partial<HITL2Payload>
  const payloadErrors = Array.isArray(raw.validation_errors) ? raw.validation_errors : []
  const dtoErrors = Array.isArray(props.pendingInterrupt.validation_errors)
    ? props.pendingInterrupt.validation_errors
    : []
  return {
    pois: Array.isArray(raw.pois) ? raw.pois : [],
    hotels: Array.isArray(raw.hotels) ? raw.hotels : [],
    default_hotel_id: typeof raw.default_hotel_id === 'string' ? raw.default_hotel_id : null,
    dietary_options: Array.isArray(raw.dietary_options) ? raw.dietary_options : [],
    validation_errors: payloadErrors.length > 0 ? payloadErrors : dtoErrors,
    selected_poi_ids: Array.isArray(raw.selected_poi_ids) ? raw.selected_poi_ids : null,
    selected_hotel_id: typeof raw.selected_hotel_id === 'string' ? raw.selected_hotel_id : null,
    custom_pois: Array.isArray(raw.custom_pois) ? raw.custom_pois : [],
    custom_hotel: typeof raw.custom_hotel === 'string' ? raw.custom_hotel : null,
    selected_dietary: Array.isArray(raw.selected_dietary) ? raw.selected_dietary : null,
  }
})

function sendPrompt(text: string): void {
  const clean = text.trim()
  if (!clean || props.isStreaming) return
  emit('send', clean)
}

function handleFormSubmit(): void {
  const clean = draftMessage.value.trim()
  if (!clean || props.isStreaming) return
  draftMessage.value = ''
  emit('send', clean)
}

function handleTextareaKeydown(event: KeyboardEvent): void {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    handleFormSubmit()
  }
}

watch(
  () => [props.messages.length, props.pendingInterrupt],
  async () => {
    autoScrollPinned.value = true
    await nextTick()
    if (scrollContainerRef.value) {
      scrollContainerRef.value.scrollTop = scrollContainerRef.value.scrollHeight
    }
  },
)

watch(
  () => [props.streamingText, props.nodeUpdates.length],
  async () => {
    const el = scrollContainerRef.value
    if (!el) return
    // 仅当用户原本停留在底部附近时自动吸底，允许用户流式输出期间上滑阅读前文
    const shouldFollow = autoScrollPinned.value && isNearBottom(el)
    await nextTick()
    if (shouldFollow && scrollContainerRef.value) {
      scrollContainerRef.value.scrollTop = scrollContainerRef.value.scrollHeight
    }
  },
)
</script>

<template>
  <section
    class="flex h-full min-h-0 flex-col bg-[var(--bg-subtle)]"
    aria-label="旅行协同对话面板"
  >
    <!-- 消息与协同交互时间流 -->
    <div
      ref="scrollContainerRef"
      data-testid="chat-scroll-container"
      class="flex-1 space-y-4 overflow-y-auto px-4 py-6 lg:px-6"
      @scroll="handleScrollContainerScroll"
    >
      <!-- 空状态路书扉页式开场引导 -->
      <div
        v-if="messages.length === 0 && !isStreaming && !pendingInterrupt"
        class="ui-enter flex min-h-full flex-col justify-between gap-6 py-2"
      >
        <div class="space-y-6">
          <!-- 制图虚线坐标眉线（Signature） -->
          <div class="flex items-center gap-3 font-mono-num text-xs text-[var(--ink-muted)]">
            <span>01</span>
            <span class="h-px flex-1 border-t border-dashed border-[var(--border-strong)]" aria-hidden="true" />
            <span>行程协同</span>
          </div>

          <div class="space-y-2">
            <h2 class="text-xl font-semibold leading-snug text-[var(--ink-primary)]">
              从一句想法开始规划行程
            </h2>
            <p class="max-w-md text-sm leading-[1.65] text-[var(--ink-secondary)]">
              输入目的地与天数，或只说明季节和偏好，系统会结合气象窗口、实景坐标与时空排程整理完整路书。
            </p>
          </div>

          <!-- 有序路书建议列表（告别彩色胶囊与 Sparkles） -->
          <div class="space-y-2">
            <p class="text-xs font-medium text-[var(--ink-muted)]">试着这样开始</p>
            <div
              class="overflow-hidden rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] divide-y divide-[var(--border-hairline)] shadow-[var(--shadow-subtle)]"
            >
              <button
                v-for="(chip, idx) in STARTER_CHIPS"
                :key="chip"
                type="button"
                data-testid="chat-starter-chip"
                class="ui-transition group flex w-full cursor-pointer items-center gap-3 px-4 py-3 text-left hover:bg-[var(--bg-subtle)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--accent)]"
                @click="sendPrompt(chip)"
              >
                <span class="font-mono-num w-6 shrink-0 text-xs text-[var(--ink-muted)]">
                  {{ String(idx + 1).padStart(2, '0') }}
                </span>
                <span class="min-w-0 flex-1 text-sm text-[var(--ink-primary)]">
                  {{ chip }}
                </span>
                <ArrowUpRight
                  class="ui-transition h-4 w-4 shrink-0 text-[var(--ink-muted)] group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-[var(--accent)]"
                  :stroke-width="1.5"
                  aria-hidden="true"
                />
              </button>
            </div>
          </div>

          <div class="flex flex-wrap items-center gap-2 pt-2">
            <button
              type="button"
              class="ui-transition ui-press inline-flex h-9 cursor-pointer items-center gap-2 rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-[13px] font-medium text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
              @click="emit('open-history')"
            >
              <History class="h-4 w-4 text-[var(--ink-muted)]" :stroke-width="1.5" aria-hidden="true" />
              <span>查看历史行程</span>
            </button>
            <button
              type="button"
              class="ui-transition ui-press inline-flex h-9 cursor-pointer items-center gap-2 rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-[13px] font-medium text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
              @click="emit('new-trip')"
            >
              <RotateCcw class="h-4 w-4 text-[var(--ink-muted)]" :stroke-width="1.5" aria-hidden="true" />
              <span>重置画布</span>
            </button>
          </div>
        </div>

        <!-- 底部极简规划流程说明 -->
        <div
          class="grid grid-cols-3 gap-3 border-t border-dashed border-[var(--border-hairline)] pt-4 text-xs text-[var(--ink-muted)]"
        >
          <div class="space-y-1">
            <span class="font-mono-num text-[var(--ink-secondary)]">01 选定窗口</span>
            <p class="leading-relaxed">比对天气与目的地</p>
          </div>
          <div class="space-y-1">
            <span class="font-mono-num text-[var(--ink-secondary)]">02 核验实体</span>
            <p class="leading-relaxed">锁定景点酒店与忌口</p>
          </div>
          <div class="space-y-1">
            <span class="font-mono-num text-[var(--ink-secondary)]">03 优化排程</span>
            <p class="leading-relaxed">生成路线地图与路书</p>
          </div>
        </div>
      </div>

      <!-- 历史消息列表（严格纯数据安全渲染，零 v-html） -->
      <div v-for="(msg, idx) in messages" :key="idx" class="flex flex-col">
        <div v-if="msg.role === 'user'" class="ml-auto max-w-[85%]">
          <div
            class="rounded-[14px] rounded-tr-[4px] bg-[var(--accent)] px-4 py-3 text-sm leading-[1.65] text-white"
          >
            <SafeMarkdown :content="msg.content" :inverse="true" />
          </div>
        </div>

        <div v-else-if="msg.role === 'system'" class="my-1 flex items-center gap-3 px-2">
          <span class="h-px flex-1 bg-[var(--border-hairline)]" aria-hidden="true" />
          <span class="text-xs text-[var(--ink-muted)]">{{ msg.content }}</span>
          <span class="h-px flex-1 bg-[var(--border-hairline)]" aria-hidden="true" />
        </div>

        <div v-else class="mr-auto max-w-[94%]">
          <div
            class="rounded-[14px] rounded-tl-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-4 py-3 text-sm leading-[1.65] text-[var(--ink-primary)] shadow-[var(--shadow-subtle)]"
          >
            <SafeMarkdown :content="msg.content" />
          </div>
        </div>
      </div>

      <!-- 节点与并行 Worker 实时进度卡 -->
      <WorkerProgressCard
        v-if="isStreaming || nodeUpdates.length > 0"
        :nodes="nodeUpdates"
        :is-streaming="isStreaming"
      />

      <!-- 流式增量生成文本气泡 -->
      <div v-if="streamingText" class="mr-auto max-w-[94%]">
        <div
          class="space-y-2 rounded-[14px] rounded-tl-[4px] border border-[var(--border-hairline)] border-l-2 border-l-[var(--accent)] bg-[var(--bg-surface)] px-4 py-3 text-sm leading-[1.65] text-[var(--ink-primary)] shadow-[var(--shadow-subtle)]"
        >
          <SafeMarkdown :content="streamingText" />
          <span
            v-if="isStreaming"
            class="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--accent)]"
          >
            <Loader2 class="h-3.5 w-3.5 animate-spin" :stroke-width="1.5" aria-hidden="true" />
            <span>正在生成攻略摘要</span>
          </span>
        </div>
      </div>

      <!-- HITL #1 / #2 嵌入式协同确认卡片 -->
      <Hitl1Card
        v-if="hitl1Payload"
        :payload="hitl1Payload"
        :disabled="isStreaming"
        @submit="emit('submit-hitl', $event)"
      />

      <Hitl2Card
        v-if="hitl2Payload"
        :payload="hitl2Payload"
        :disabled="isStreaming"
        @submit="emit('submit-hitl', $event)"
      />

      <!-- 流式错误提示横幅 -->
      <div
        v-if="streamError"
        role="alert"
        class="flex items-start gap-3 rounded-[12px] border border-[var(--semantic-danger-border)] bg-[var(--semantic-danger-bg)] p-4 text-[13px] text-[var(--semantic-danger)]"
      >
        <AlertTriangle class="mt-0.5 h-4 w-4 shrink-0" :stroke-width="1.5" aria-hidden="true" />
        <p class="leading-[1.6]">{{ streamError }}</p>
      </div>
    </div>

    <!-- 底部操作区：生成后快捷微调 + 一体化输入容器 -->
    <div class="border-t border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
      <div
        v-if="hasItinerary && !isStreaming && !pendingInterrupt"
        class="mb-3 flex flex-wrap items-center gap-2"
        aria-label="行程快捷微调建议"
      >
        <span class="text-xs text-[var(--ink-muted)]">快捷微调</span>
        <button
          v-for="chip in TWEAK_CHIPS"
          :key="chip"
          type="button"
          data-testid="chat-tweak-chip"
          class="ui-transition ui-press cursor-pointer rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-3 py-1 text-xs font-medium text-[var(--ink-secondary)] hover:border-[var(--accent-border)] hover:bg-[var(--accent-soft)] hover:text-[var(--accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          @click="sendPrompt(chip)"
        >
          {{ chip }}
        </button>
      </div>

      <form
        class="ui-transition rounded-[12px] border border-[var(--border-strong)] bg-[var(--bg-subtle)] p-2 focus-within:border-[var(--accent)] focus-within:bg-[var(--bg-surface)] focus-within:ring-2 focus-within:ring-[var(--accent)]/15"
        @submit.prevent="handleFormSubmit"
      >
        <textarea
          v-model="draftMessage"
          data-testid="chat-input"
          rows="2"
          :disabled="isStreaming"
          aria-label="输入旅行需求或微调指令"
          placeholder="输入旅行需求、追问景点细节，或直接说想调整的部分"
          class="min-h-[48px] max-h-32 w-full resize-none bg-transparent px-2 py-1 text-sm leading-[1.6] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:outline-none disabled:cursor-not-allowed disabled:opacity-60"
          @keydown="handleTextareaKeydown"
        />

        <div class="mt-2 flex items-center justify-between gap-2 px-1">
          <div class="hidden items-center gap-1.5 text-xs text-[var(--ink-muted)] sm:flex">
            <kbd class="ui-kbd">Enter</kbd>
            <span>发送</span>
            <span class="mx-1 text-[var(--border-strong)]">·</span>
            <kbd class="ui-kbd">Shift</kbd>
            <span>+</span>
            <kbd class="ui-kbd">Enter</kbd>
            <span>换行</span>
          </div>

          <div class="ml-auto">
            <button
              v-if="isStreaming"
              type="button"
              data-testid="chat-stop-btn"
              :disabled="isCancelling"
              class="ui-transition ui-press inline-flex h-9 shrink-0 cursor-pointer items-center gap-2 rounded-[8px] bg-[var(--semantic-danger)] px-4 text-[13px] font-medium text-white hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--semantic-danger)] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
              @click="emit('stop')"
            >
              <Square class="h-3.5 w-3.5 fill-current" :stroke-width="1.5" aria-hidden="true" />
              <span>{{ isCancelling ? '正在停止…' : '停止生成' }}</span>
            </button>

            <button
              v-else
              type="button"
              data-testid="chat-send-btn"
              :disabled="!draftMessage.trim()"
              class="ui-transition ui-press inline-flex h-9 shrink-0 cursor-pointer items-center gap-2 rounded-[8px] bg-[var(--accent)] px-4 text-[13px] font-medium text-white hover:bg-[var(--accent-hover)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:bg-[var(--bg-hover)] disabled:text-[var(--ink-muted)]"
              @click="handleFormSubmit"
            >
              <Send class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
              <span>发送</span>
            </button>
          </div>
        </div>
      </form>
    </div>
  </section>
</template>
