<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { ArrowDown } from 'lucide-vue-next'
import type {
  ConflictMediationPayload,
  HITL1Payload,
  HITL2Payload,
  PendingInterruptDTO,
  ResumeStreamRequest,
  SseNodeUpdateEvent,
  TripMessageDTO,
} from '../types/api'
import ConflictMediationCard from './ConflictMediationCard.vue'
import Hitl1Card from './Hitl1Card.vue'
import Hitl2Card from './Hitl2Card.vue'
import SafeMarkdown from './SafeMarkdown.vue'
import WorkerProgressCard from './WorkerProgressCard.vue'
import Annotation from './ui/Annotation.vue'

export interface HitlCandidateSelection {
  selectedPoiIds: string[]
  selectedHotelId: string | null
}

const props = withDefaults(
  defineProps<{
    messages: TripMessageDTO[]
    nodeUpdates: SseNodeUpdateEvent[]
    pendingInterrupt: PendingInterruptDTO | null
    streamingText: string
    streamError: string | null
    isStreaming: boolean
    isCancelling?: boolean
    hasItinerary?: boolean
    latestSummaryMarkdown?: string | null
    hitl1ConfirmedSummary?: string | null
    hitl2ConfirmedSummary?: string | null
  }>(),
  {
    isCancelling: false,
    hasItinerary: false,
    latestSummaryMarkdown: null,
    hitl1ConfirmedSummary: null,
    hitl2ConfirmedSummary: null,
  },
)

const emit = defineEmits<{
  (e: 'send', message: string): void
  (e: 'stop'): void
  (e: 'submit-hitl', payload: ResumeStreamRequest): void
  (e: 'open-history'): void
  (e: 'new-trip'): void
  (e: 'focus-poi', poiId: string): void
  (e: 'hitl2-selection-change', sel: HitlCandidateSelection): void
  (e: 'view-itinerary'): void
}>()

const expandedSummaryMsgIdxs = ref<Set<number>>(new Set())

function isDuplicateSummaryMessage(msg: TripMessageDTO, idx: number): boolean {
  if (!props.hasItinerary || msg.role !== 'assistant') return false
  if (expandedSummaryMsgIdxs.value.has(idx)) return false
  const latest = (props.latestSummaryMarkdown || '').trim()
  const content = (msg.content || '').trim()
  if (!latest || !content) return false
  if (content === latest) return true
  return content.length > 120 && latest.length > 120 && content.slice(0, 120) === latest.slice(0, 120)
}

function toggleExpandSummaryMsg(idx: number): void {
  const next = new Set(expandedSummaryMsgIdxs.value)
  if (next.has(idx)) next.delete(idx)
  else next.add(idx)
  expandedSummaryMsgIdxs.value = next
}

const scrollContainerRef = ref<HTMLElement | null>(null)
const autoScrollPinned = ref<boolean>(true)
const showBackToLatest = ref<boolean>(false)
const AUTO_SCROLL_THRESHOLD_PX = 80

function isNearBottom(el: HTMLElement): boolean {
  return el.scrollHeight - el.scrollTop - el.clientHeight <= AUTO_SCROLL_THRESHOLD_PX
}

function handleScrollContainerScroll(): void {
  const el = scrollContainerRef.value
  if (!el) return
  const near = isNearBottom(el)
  autoScrollPinned.value = near
  showBackToLatest.value = !near
}

function scrollToLatest(): void {
  const el = scrollContainerRef.value
  if (!el) return
  autoScrollPinned.value = true
  showBackToLatest.value = false
  el.scrollTop = el.scrollHeight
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
    selected_poi_ids: Array.isArray(raw.selected_poi_ids) ? raw.selected_poi_ids : undefined,
    selected_hotel_id: typeof raw.selected_hotel_id === 'string' ? raw.selected_hotel_id : undefined,
    custom_pois: Array.isArray(raw.custom_pois) ? raw.custom_pois : undefined,
    custom_hotel: typeof raw.custom_hotel === 'string' ? raw.custom_hotel : undefined,
    selected_dietary: Array.isArray(raw.selected_dietary) ? raw.selected_dietary : undefined,
  }
})

const conflictPayload = computed<ConflictMediationPayload | null>(() => {
  if (props.pendingInterrupt?.interrupt_type !== 'conflict') {
    return null
  }
  const raw = props.pendingInterrupt.payload as Partial<ConflictMediationPayload>
  return {
    conflict_summary:
      typeof raw.conflict_summary === 'string'
        ? raw.conflict_summary
        : '检测到难以自动化解的硬约束冲突，请选取一项调整方案。',
    violations: Array.isArray(raw.violations) ? raw.violations : [],
    options: Array.isArray(raw.options) ? raw.options : [],
    prompt_message: typeof raw.prompt_message === 'string' ? raw.prompt_message : '',
  }
})

const lastUserMessage = computed<string | null>(() => {
  for (let i = props.messages.length - 1; i >= 0; i -= 1) {
    if (props.messages[i].role === 'user') {
      return props.messages[i].content
    }
  }
  return null
})

const isRunInProgressError = computed<boolean>(() =>
  Boolean(props.streamError && props.streamError.includes('正在执行中')),
)

function handleRetryLast(): void {
  if (!lastUserMessage.value || props.isStreaming) return
  emit('send', lastUserMessage.value)
}

watch(
  () => [props.messages.length, props.pendingInterrupt],
  async () => {
    autoScrollPinned.value = true
    showBackToLatest.value = false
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
    class="relative flex flex-col"
    aria-label="手账叙事流"
  >
    <!-- 叙事流容器 -->
    <div
      ref="scrollContainerRef"
      data-testid="chat-scroll-container"
      class="space-y-5 px-5 py-5"
      @scroll="handleScrollContainerScroll"
    >
      <!-- 消息列表（非气泡，手账纸面排印） -->
      <div v-for="(msg, idx) in messages" :key="idx" class="flex flex-col">
        <!-- 用户消息：右对齐，墨色衬线引用 + 左侧 2px 朱砂竖线 -->
        <div
          v-if="msg.role === 'user'"
          class="ml-auto max-w-[88%] border-l-2 border-[var(--color-vermilion-600)] pl-3 text-right"
        >
          <div class="font-serif-journal text-[15px] leading-[1.65] text-[var(--color-ink-900)]">
            <SafeMarkdown :content="msg.content" />
          </div>
        </div>

        <!-- 系统批注（含已中止恢复按钮） -->
        <div
          v-else-if="msg.role === 'system'"
          class="flex items-center justify-between gap-3 border-y border-dashed border-[var(--color-paper-300)] py-2 text-xs text-[var(--color-ink-500)]"
        >
          <span class="font-hand-journal">{{ msg.content }}</span>
          <button
            v-if="msg.content.includes('取消') && lastUserMessage && !isStreaming"
            type="button"
            class="cursor-pointer font-medium text-[var(--color-indigo-700)] underline underline-offset-2 hover:text-[var(--color-indigo-500)]"
            @click="handleRetryLast"
          >
            继续
          </button>
        </div>

        <!-- Agent 消息：左对齐纸面直接排印（重复攻略长文自动折叠） -->
        <div
          v-else-if="isDuplicateSummaryMessage(msg, idx)"
          data-testid="duplicate-summary-collapsed"
          class="flex flex-wrap items-center justify-between gap-2 rounded-[4px] border border-[var(--color-paper-300)] bg-[var(--color-paper-100)] px-3.5 py-2.5 text-xs text-[var(--color-ink-700)]"
        >
          <span class="font-hand-journal">行程攻略已同步至「行程手账 · 随行笔录」</span>
          <div class="flex items-center gap-2.5">
            <button
              type="button"
              class="cursor-pointer font-medium text-[var(--color-vermilion-600)] hover:underline"
              @click="emit('view-itinerary')"
            >
              查看行程手账
            </button>
            <button
              type="button"
              class="cursor-pointer text-[var(--color-ink-500)] hover:text-[var(--color-ink-900)] hover:underline"
              @click="toggleExpandSummaryMsg(idx)"
            >
              展开原文
            </button>
          </div>
        </div>
        <div v-else class="mr-auto w-full text-[var(--color-ink-900)]">
          <SafeMarkdown :content="msg.content" />
        </div>
      </div>

      <!-- 已确认摘要折痕（提交 HITL 后保留印章痕迹） -->
      <div
        v-if="hitl1ConfirmedSummary"
        data-testid="hitl1-confirmed-summary"
        class="flex items-center justify-between gap-2 rounded-[4px] border border-[var(--color-paper-200)] bg-[var(--color-paper-100)] px-3 py-2 text-xs text-[var(--color-ink-700)]"
      >
        <span class="font-hand-journal">{{ hitl1ConfirmedSummary }}</span>
        <span
          class="stamp-surface font-hand-journal rounded-full border border-[var(--color-vermilion-600)] px-2 py-0.5 text-[11px] text-[var(--color-vermilion-600)]"
        >
          已确认
        </span>
      </div>

      <div
        v-if="hitl2ConfirmedSummary"
        data-testid="hitl2-confirmed-summary"
        class="flex items-center justify-between gap-2 rounded-[4px] border border-[var(--color-paper-200)] bg-[var(--color-paper-100)] px-3 py-2 text-xs text-[var(--color-ink-700)]"
      >
        <span class="font-hand-journal">{{ hitl2ConfirmedSummary }}</span>
        <span
          class="stamp-surface font-hand-journal rounded-full border border-[var(--color-moss-600)] px-2 py-0.5 text-[11px] text-[var(--color-moss-600)]"
        >
          已入池
        </span>
      </div>

      <!-- 页边注（NodeUpdates & 并行三线图） -->
      <WorkerProgressCard
        v-if="isStreaming || nodeUpdates.length > 0"
        :nodes="nodeUpdates"
        :is-streaming="isStreaming"
      />

      <!-- 流式增量生成文本（纸面直接排印 + 1px 朱砂游走下划线） -->
      <div v-if="streamingText" class="space-y-2">
        <SafeMarkdown :content="streamingText" />
        <div v-if="isStreaming" class="relative h-px w-28 overflow-hidden bg-[var(--color-paper-200)]">
          <div class="journal-animate-underline h-full w-10 bg-[var(--color-vermilion-600)]" />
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
        @focus-poi="emit('focus-poi', $event)"
        @selection-change="emit('hitl2-selection-change', $event)"
      />

      <ConflictMediationCard
        v-if="conflictPayload"
        :payload="conflictPayload"
        :disabled="isStreaming"
        @submit="emit('submit-hitl', $event)"
      />

      <!-- 流式错误批注块 -->
      <Annotation
        v-if="streamError"
        :tone="isRunInProgressError ? 'warn' : 'error'"
        role="alert"
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <p>{{ streamError }}</p>
          <div class="flex items-center gap-3 font-sans text-xs">
            <button
              v-if="isRunInProgressError"
              type="button"
              class="cursor-pointer font-medium text-[var(--color-vermilion-600)] underline underline-offset-2"
              @click="emit('stop')"
            >
              停止当前任务
            </button>
            <button
              v-else-if="lastUserMessage && !isStreaming"
              type="button"
              class="cursor-pointer font-medium text-[var(--color-indigo-700)] underline underline-offset-2"
              @click="handleRetryLast"
            >
              重试
            </button>
          </div>
        </div>
      </Annotation>
    </div>

    <!-- 回到最新浮钮 -->
    <button
      v-if="showBackToLatest"
      type="button"
      class="paper-shadow sticky right-4 bottom-3 z-10 ml-auto mr-4 inline-flex cursor-pointer items-center gap-1 rounded-full border border-[var(--color-paper-300)] bg-[var(--color-paper-50)] px-3 py-1 text-xs font-medium text-[var(--color-ink-700)] hover:text-[var(--color-ink-900)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
      @click="scrollToLatest"
    >
      <span>回到最新</span>
      <ArrowDown class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
    </button>
  </section>
</template>
