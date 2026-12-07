<script setup lang="ts">
import { computed, defineComponent, h, nextTick, ref, watch, type VNodeChild } from 'vue'
import {
  AlertTriangle,
  Compass,
  History,
  Loader2,
  MessageSquare,
  Plus,
  Send,
  Sparkles,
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
import { parseSafeMarkdownLines, type SafeMdSegment } from '../utils/safeRender'
import Hitl1Card from './Hitl1Card.vue'
import Hitl2Card from './Hitl2Card.vue'
import WorkerProgressCard from './WorkerProgressCard.vue'

const SafeMarkdownView = defineComponent({
  name: 'SafeMarkdownView',
  props: {
    content: { type: String, required: true },
    inverse: { type: Boolean, default: false },
  },
  setup(localProps) {
    const renderSegments = (segments: SafeMdSegment[]): VNodeChild[] =>
      segments.map((seg, idx) => {
        if (seg.type === 'bold') {
          return h('strong', { key: idx, class: 'font-semibold' }, seg.text)
        }
        if (seg.type === 'link') {
          return h(
            'a',
            {
              key: idx,
              href: seg.href,
              target: '_blank',
              rel: 'noopener noreferrer',
              class: localProps.inverse
                ? 'underline decoration-white/70 underline-offset-2 hover:text-[#CCFBF1]'
                : 'font-medium text-[#0F766E] underline underline-offset-2 hover:text-[#115E59]',
            },
            seg.text,
          )
        }
        return seg.text
      })

    return () => {
      const lines = parseSafeMarkdownLines(localProps.content)
      return h(
        'div',
        { class: 'space-y-1.5' },
        lines.map((line, idx) => {
          const children = renderSegments(line.segments)
          if (line.kind === 'blank') {
            return h('div', { key: idx, class: 'h-1.5' })
          }
          if (line.kind === 'h1') {
            return h('h1', { key: idx, class: 'text-sm font-bold' }, children)
          }
          if (line.kind === 'h2') {
            return h('h2', { key: idx, class: 'text-[13px] font-bold' }, children)
          }
          if (line.kind === 'h3') {
            return h('h3', { key: idx, class: 'text-xs font-semibold' }, children)
          }
          if (line.kind === 'bullet') {
            return h('div', { key: idx, class: 'flex items-start gap-2 pl-1' }, [
              h('span', {
                class: localProps.inverse
                  ? 'mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-white'
                  : 'mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#0F766E]',
                'aria-hidden': 'true',
              }),
              h('p', { class: 'min-w-0 flex-1' }, children),
            ])
          }
          if (line.kind === 'ordered') {
            return h('div', { key: idx, class: 'flex items-start gap-1.5 pl-1' }, [
              h(
                'span',
                {
                  class: localProps.inverse
                    ? 'tabular-nums shrink-0 font-semibold text-white'
                    : 'tabular-nums shrink-0 font-semibold text-[#0F766E]',
                },
                line.marker ?? '',
              ),
              h('p', { class: 'min-w-0 flex-1' }, children),
            ])
          }
          return h('p', { key: idx, class: 'whitespace-pre-wrap' }, children)
        }),
      )
    }
  },
})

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
  () => [props.messages.length, props.streamingText, props.pendingInterrupt, props.nodeUpdates.length],
  async () => {
    await nextTick()
    if (scrollContainerRef.value) {
      scrollContainerRef.value.scrollTop = scrollContainerRef.value.scrollHeight
    }
  },
)
</script>

<template>
  <section
    class="flex h-full min-h-0 flex-col bg-[#F6F8FA]"
    aria-label="旅行协同对话面板"
  >
    <!-- 消息与协同交互时间流 -->
    <div ref="scrollContainerRef" class="flex-1 space-y-4 overflow-y-auto p-4">
      <!-- 空状态开场引导与快捷芯片 -->
      <div
        v-if="messages.length === 0 && !isStreaming && !pendingInterrupt"
        class="rounded-2xl border border-[#E2E8F0] bg-white p-5 shadow-2xs"
      >
        <div class="mb-3 flex items-center gap-2.5">
          <span
            class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[#0F766E] text-white"
          >
            <Compass class="h-5 w-5" aria-hidden="true" />
          </span>
          <div>
            <h2 class="text-sm font-semibold text-[#0F172A]">开启你的国内旅行规划</h2>
            <p class="text-xs text-[#475569]">
              输入目的地与天数，或只描述偏好由顾问为你匹配最佳城市与天气窗口。
            </p>
          </div>
        </div>

        <div class="mb-4 flex flex-wrap gap-2">
          <button
            v-for="chip in STARTER_CHIPS"
            :key="chip"
            type="button"
            data-testid="chat-starter-chip"
            class="inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-[#CCFBF1] bg-[#F0FDFA] px-3 py-1.5 text-xs font-medium text-[#115E59] transition-colors hover:border-[#0F766E] hover:bg-[#CCFBF1]/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
            @click="sendPrompt(chip)"
          >
            <Sparkles class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{{ chip }}</span>
          </button>
        </div>

        <div class="flex flex-wrap items-center gap-2 border-t border-[#E2E8F0] pt-3 text-xs">
          <button
            type="button"
            class="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-2.5 py-1.5 font-medium text-[#334155] transition-colors hover:bg-[#F1F5F9] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
            @click="emit('open-history')"
          >
            <History class="h-3.5 w-3.5" aria-hidden="true" />
            <span>查看历史行程</span>
          </button>
          <button
            type="button"
            class="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-2.5 py-1.5 font-medium text-[#334155] transition-colors hover:bg-[#F1F5F9] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
            @click="emit('new-trip')"
          >
            <Plus class="h-3.5 w-3.5" aria-hidden="true" />
            <span>重置画布</span>
          </button>
        </div>
      </div>

      <!-- 历史消息列表（严格纯数据安全渲染，零 v-html） -->
      <div v-for="(msg, idx) in messages" :key="idx" class="flex flex-col">
        <div v-if="msg.role === 'user'" class="ml-auto max-w-[85%]">
          <div
            class="rounded-2xl rounded-tr-xs bg-[#0F766E] px-3.5 py-2.5 text-xs leading-relaxed text-white shadow-2xs"
          >
            <SafeMarkdownView :content="msg.content" :inverse="true" />
          </div>
        </div>

        <div v-else-if="msg.role === 'system'" class="mx-auto max-w-[92%]">
          <div
            class="inline-flex items-center gap-1.5 rounded-full border border-[#E2E8F0] bg-[#F1F5F9] px-3 py-1 text-[11px] font-medium text-[#475569]"
          >
            <MessageSquare class="h-3 w-3 shrink-0" aria-hidden="true" />
            <span>{{ msg.content }}</span>
          </div>
        </div>

        <div v-else class="mr-auto max-w-[92%]">
          <div
            class="rounded-2xl rounded-tl-xs border border-[#E2E8F0] bg-white px-4 py-3 text-xs leading-relaxed text-[#0F172A] shadow-2xs"
          >
            <SafeMarkdownView :content="msg.content" />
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
      <div v-if="streamingText" class="mr-auto max-w-[92%]">
        <div
          class="space-y-2 rounded-2xl rounded-tl-xs border border-[#99F6E4] bg-white px-4 py-3 text-xs leading-relaxed text-[#0F172A] shadow-2xs"
        >
          <SafeMarkdownView :content="streamingText" />
          <span class="inline-flex items-center gap-1 text-[11px] font-medium text-[#0F766E]">
            <Loader2 class="h-3 w-3 animate-spin" aria-hidden="true" />
            <span>正在生成攻略摘要...</span>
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
        class="flex items-start gap-2 rounded-xl border border-[#FCA5A5] bg-[#FEF2F2] p-3 text-xs text-[#991B1B]"
      >
        <AlertTriangle class="mt-0.5 h-4 w-4 shrink-0 text-[#DC2626]" aria-hidden="true" />
        <p class="leading-relaxed">{{ streamError }}</p>
      </div>
    </div>

    <!-- 底部操作区：生成后快捷微调芯片 + 发送 / 停止生成栏 -->
    <div class="border-t border-[#E2E8F0] bg-white p-3">
      <div
        v-if="hasItinerary && !isStreaming && !pendingInterrupt"
        class="mb-2.5 flex flex-wrap items-center gap-1.5"
        aria-label="行程快捷微调建议"
      >
        <span class="text-[11px] font-medium text-[#64748B]">快捷微调：</span>
        <button
          v-for="chip in TWEAK_CHIPS"
          :key="chip"
          type="button"
          data-testid="chat-tweak-chip"
          class="cursor-pointer rounded-full border border-[#E2E8F0] bg-[#F8FAFC] px-2.5 py-1 text-xs font-medium text-[#334155] transition-colors hover:border-[#0F766E] hover:bg-[#F0FDFA] hover:text-[#115E59] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
          @click="sendPrompt(chip)"
        >
          {{ chip }}
        </button>
      </div>

      <form class="flex items-end gap-2" @submit.prevent="handleFormSubmit">
        <textarea
          v-model="draftMessage"
          data-testid="chat-input"
          rows="2"
          :disabled="isStreaming"
          aria-label="输入旅行需求或微调指令"
          placeholder="输入旅行计划、追问景点细节，或调整天数/换城市重开..."
          class="min-h-[42px] max-h-32 min-w-0 flex-1 resize-none rounded-xl border border-[#CBD5E1] bg-[#F8FAFC] px-3 py-2 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus-visible:border-[#0F766E] focus-visible:bg-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]/30 disabled:cursor-not-allowed disabled:opacity-60"
          @keydown="handleTextareaKeydown"
        />

        <button
          v-if="isStreaming"
          type="button"
          data-testid="chat-stop-btn"
          :disabled="isCancelling"
          class="inline-flex h-10 shrink-0 cursor-pointer items-center gap-1.5 rounded-xl bg-[#DC2626] px-3.5 text-xs font-semibold text-white transition-colors hover:bg-[#B91C1C] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#DC2626] focus-visible:ring-offset-1 disabled:cursor-not-allowed disabled:opacity-60"
          @click="emit('stop')"
        >
          <Square class="h-3.5 w-3.5 fill-current" aria-hidden="true" />
          <span>{{ isCancelling ? '正在停止...' : '停止生成' }}</span>
        </button>

        <button
          v-else
          type="button"
          data-testid="chat-send-btn"
          :disabled="!draftMessage.trim()"
          class="inline-flex h-10 shrink-0 cursor-pointer items-center gap-1.5 rounded-xl bg-[#0F766E] px-4 text-xs font-semibold text-white transition-colors hover:bg-[#115E59] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E] focus-visible:ring-offset-1 disabled:cursor-not-allowed disabled:opacity-50"
          @click="handleFormSubmit"
        >
          <Send class="h-3.5 w-3.5" aria-hidden="true" />
          <span>发送</span>
        </button>
      </form>
    </div>
  </section>
</template>
