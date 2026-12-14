<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ArrowRight, ChevronLeft, ChevronRight, Square } from 'lucide-vue-next'
import ChatPanel, { type HitlCandidateSelection } from './components/ChatPanel.vue'
import Cover from './components/Cover.vue'
import DayStrip from './components/DayStrip.vue'
import ItineraryHeader, { type DetailTabKey } from './components/ItineraryHeader.vue'
import ItineraryMap from './components/ItineraryMap.vue'
import LogisticsTab from './components/LogisticsTab.vue'
import OptimizationTab from './components/OptimizationTab.vue'
import PreferencesDrawer from './components/PreferencesDrawer.vue'
import TimelineTab from './components/TimelineTab.vue'
import TopBar from './components/TopBar.vue'
import TraceDrawer from './components/TraceDrawer.vue'
import TripHistoryDrawer from './components/TripHistoryDrawer.vue'
import Annotation from './components/ui/Annotation.vue'
import BottomSheet, { type SheetSnap } from './components/ui/BottomSheet.vue'
import { useTripWorkspace } from './composables/useTripWorkspace'
import type {
  ConstraintViolation,
  GroundedPOI,
  HITL2Payload,
  ResumeStreamRequest,
  UserPreferencesUpdate,
} from './types/api'

const workspace = useTripWorkspace()

const activeTab = ref<DetailTabKey>('timeline')
const journalCollapsed = ref<boolean>(false)
const dayStripExpanded = ref<boolean>(false)
const mobileSheetSnap = ref<SheetSnap>('half')
const historyOpen = ref<boolean>(false)
const preferencesOpen = ref<boolean>(false)
const tracesOpen = ref<boolean>(false)
const tracesLoading = ref<boolean>(false)
const backendUnreachable = ref<boolean>(false)
const actionError = ref<string | null>(null)
const historyError = ref<string | null>(null)
const preferencesError = ref<string | null>(null)
const hitl1ConfirmedSummary = ref<string | null>(null)
const hitl2ConfirmedSummary = ref<string | null>(null)
const hitl2CandidateSelection = ref<HitlCandidateSelection>({
  selectedPoiIds: [],
  selectedHotelId: null,
})

const draftMessage = ref<string>('')
const textareaRef = ref<HTMLTextAreaElement | null>(null)

const runtimeAmapJsKey = computed<string | undefined>(() => {
  const key = workspace.health.value?.public_config?.amap_js_key?.trim()
  return key || undefined
})

const runtimeAmapSecurityCode = computed<string | undefined>(() => {
  const code = workspace.health.value?.public_config?.amap_security_js_code?.trim()
  return code || undefined
})

const activeTripSummary = computed(() => {
  if (!workspace.activeThreadId.value) return null
  return (
    workspace.trips.value.find((item) => item.thread_id === workspace.activeThreadId.value) ?? null
  )
})

const tripTitle = computed<string>(() => {
  if (workspace.itinerary.value?.request.destination) {
    const { destination, days } = workspace.itinerary.value.request
    return `${destination} ${days}日手账`
  }
  return activeTripSummary.value?.title || '未名手账'
})

const isCoverMode = computed<boolean>(
  () =>
    !workspace.activeThreadId.value &&
    workspace.messages.value.length === 0 &&
    !workspace.isStreaming.value &&
    !workspace.pendingInterrupt.value &&
    !workspace.itinerary.value,
)

const anyDrawerOpen = computed<boolean>(
  () => historyOpen.value || preferencesOpen.value || tracesOpen.value,
)

const mapLeftInsetPx = computed<number>(() => {
  if (journalCollapsed.value) return 88
  return 460
})

const mapBottomInsetPx = computed<number>(() => {
  if (!workspace.itinerary.value) return 80
  if (dayStripExpanded.value) return 380
  return 192
})

const hitl2CandidatePois = computed<GroundedPOI[]>(() => {
  if (workspace.pendingInterrupt.value?.interrupt_type !== 'hitl2') return []
  const raw = workspace.pendingInterrupt.value.payload as Partial<HITL2Payload>
  return Array.isArray(raw.pois) ? raw.pois : []
})

const hitl2CandidateHotels = computed<GroundedPOI[]>(() => {
  if (workspace.pendingInterrupt.value?.interrupt_type !== 'hitl2') return []
  const raw = workspace.pendingInterrupt.value.payload as Partial<HITL2Payload>
  return Array.isArray(raw.hotels) ? raw.hotels : []
})

const composerPlaceholder = computed<string>(() => {
  if (workspace.itinerary.value) {
    return '想调整什么？比如：第二天少走点路'
  }
  return '写下旅行想法，或补充目的地、天数与偏好…'
})

onMounted(async () => {
  await workspace.bootstrap()
  if (!workspace.health.value) {
    backendUnreachable.value = true
  }
})

watch(
  () => workspace.health.value,
  (val) => {
    if (val) backendUnreachable.value = false
  },
)

function adjustTextareaHeight(): void {
  const el = textareaRef.value
  if (!el) return
  el.style.height = 'auto'
  const maxPx = 144 // ~6 lines
  el.style.height = `${Math.min(el.scrollHeight, maxPx)}px`
}

watch(draftMessage, async () => {
  await nextTick()
  adjustTextareaHeight()
})

function handleOpenHistory(): void {
  actionError.value = null
  historyError.value = null
  preferencesOpen.value = false
  tracesOpen.value = false
  historyOpen.value = true
  void workspace.loadTrips({ silent: true })
}

function handleCloseHistory(): void {
  historyError.value = null
  historyOpen.value = false
}

function handleOpenPreferences(): void {
  actionError.value = null
  preferencesError.value = null
  historyOpen.value = false
  tracesOpen.value = false
  preferencesOpen.value = true
  void workspace.loadPreferences({ silent: true })
}

function handleClosePreferences(): void {
  preferencesError.value = null
  preferencesOpen.value = false
}

async function handleRefreshTraces(): Promise<void> {
  if (!workspace.activeThreadId.value) return
  tracesLoading.value = true
  try {
    await workspace.loadTripTraces()
  } finally {
    tracesLoading.value = false
  }
}

function handleOpenTraces(): void {
  actionError.value = null
  historyOpen.value = false
  preferencesOpen.value = false
  tracesOpen.value = true
  void handleRefreshTraces()
}

function handleNewTrip(): void {
  actionError.value = null
  historyError.value = null
  historyOpen.value = false
  journalCollapsed.value = false
  hitl1ConfirmedSummary.value = null
  hitl2ConfirmedSummary.value = null
  workspace.startNewTripSession()
}

async function handleSelectTrip(threadId: string): Promise<void> {
  actionError.value = null
  historyError.value = null
  historyOpen.value = false
  journalCollapsed.value = false
  hitl1ConfirmedSummary.value = null
  hitl2ConfirmedSummary.value = null
  await workspace.selectTrip(threadId)
}

async function handleDeleteTrip(threadId: string): Promise<void> {
  actionError.value = null
  historyError.value = null
  try {
    await workspace.removeTrip(threadId)
  } catch (err) {
    historyError.value = err instanceof Error ? err.message : '删除历史行程失败'
  }
}

async function handleSendMessage(message: string): Promise<void> {
  actionError.value = null
  await workspace.sendMessage(message)
}

async function handleReplaceUnscheduledPoi(payload: {
  poiName: string
  dayIndex: number
}): Promise<void> {
  await handleSendMessage(
    `请将第${payload.dayIndex}天的一个非必去景点替换为「${payload.poiName}」`,
  )
}

function handleComposerSubmit(): void {
  const clean = draftMessage.value.trim()
  if (!clean || workspace.isStreaming.value) return
  draftMessage.value = ''
  void handleSendMessage(clean)
}

function handleTextareaKeydown(event: KeyboardEvent): void {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    handleComposerSubmit()
  }
}

async function handleSubmitHitl(
  payload: ResumeStreamRequest,
  meta?: { saveOriginPref?: boolean; summaryText?: string },
): Promise<void> {
  actionError.value = null
  if (payload.action === 'confirm') {
    if (workspace.pendingInterrupt.value?.interrupt_type === 'hitl1') {
      if (meta?.summaryText) hitl1ConfirmedSummary.value = meta.summaryText
      if (meta?.saveOriginPref && payload.origin_city) {
        void workspace.savePreferences({ origin_city: payload.origin_city }).catch(() => {
          // 静默忽略偏好保存失败，不阻塞主流程
        })
      }
    } else if (workspace.pendingInterrupt.value?.interrupt_type === 'hitl2') {
      if (meta?.summaryText) hitl2ConfirmedSummary.value = meta.summaryText
    }
  }
  await workspace.submitHitlResume(payload)
}

async function handleUpdateOrigin(originCity: string, saveToPreferences: boolean): Promise<void> {
  actionError.value = null
  try {
    await workspace.patchOriginCity(originCity, saveToPreferences)
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '更新出发城市失败'
  }
}

async function handleSavePreferences(payload: UserPreferencesUpdate): Promise<void> {
  preferencesError.value = null
  try {
    await workspace.savePreferences(payload)
    preferencesOpen.value = false
  } catch (err) {
    preferencesError.value = err instanceof Error ? err.message : '保存偏好设置失败'
  }
}

async function handleResetPreferences(): Promise<void> {
  preferencesError.value = null
  try {
    await workspace.resetPreferences()
  } catch (err) {
    preferencesError.value = err instanceof Error ? err.message : '恢复默认偏好失败'
  }
}

function handleFocusViolation(v: ConstraintViolation): void {
  activeTab.value = 'timeline'
  if (v.day_index && workspace.itinerary.value) {
    const targetDay = workspace.itinerary.value.days.find((d) => d.day_index === v.day_index)
    const matchedStop = targetDay?.stops.find((s) => s.poi.name === v.poi_name)
    if (matchedStop) {
      workspace.focusPoi(matchedStop.poi.poi_id, v.day_index)
      return
    }
    workspace.selectDay(v.day_index)
  }
}

function handleHitlFocusPoi(poiId: string): void {
  workspace.focusPoi(poiId)
}
</script>

<template>
  <div class="relative h-screen w-screen overflow-hidden bg-[var(--color-paper-50)] text-[var(--color-ink-900)]">
    <!-- 印章边缘轻微粗糙全局 SVG Filter（强度 ≤ 1.2） -->
    <svg class="pointer-events-none absolute h-0 w-0" aria-hidden="true">
      <defs>
        <filter id="journal-stamp-edge" x="-5%" y="-5%" width="110%" height="110%">
          <feTurbulence type="fractalNoise" baseFrequency="0.65" numOctaves="2" result="noise" />
          <feDisplacementMap in="SourceGraphic" in2="noise" scale="1.1" />
        </filter>
      </defs>
    </svg>

    <!-- ⓪ 全屏底层地图层 -->
    <div class="fixed inset-0 z-0">
      <ItineraryMap
        :itinerary="workspace.itinerary.value"
        :selected-day-index="workspace.selectedDayIndex.value"
        :selected-poi-id="workspace.selectedPoiId.value"
        :amap-js-key="runtimeAmapJsKey"
        :amap-security-js-code="runtimeAmapSecurityCode"
        :left-inset-px="mapLeftInsetPx"
        :bottom-inset-px="mapBottomInsetPx"
        :candidate-pois="hitl2CandidatePois"
        :selected-candidate-poi-ids="hitl2CandidateSelection.selectedPoiIds"
        :candidate-hotels="hitl2CandidateHotels"
        :selected-candidate-hotel-id="hitl2CandidateSelection.selectedHotelId"
        @select-poi="workspace.focusPoi"
        @select-day="workspace.selectDay"
      />
    </div>

    <!-- ① 顶部书脊 -->
    <TopBar
      :trip-title="tripTitle"
      :health="workspace.health.value"
      :is-streaming="workspace.isStreaming.value"
      :backend-unreachable="backendUnreachable"
      @open-history="handleOpenHistory"
      @open-preferences="handleOpenPreferences"
      @open-traces="handleOpenTraces"
      @new-trip="handleNewTrip"
    />

    <!-- 全局操作报错批注 -->
    <div
      v-if="actionError"
      role="alert"
      class="fixed top-12 left-1/2 z-40 w-[min(420px,92vw)] -translate-x-1/2"
    >
      <Annotation tone="error" class="paper-shadow">
        <div class="flex items-center justify-between gap-2">
          <span>{{ actionError }}</span>
          <button
            type="button"
            class="cursor-pointer font-sans text-xs underline"
            @click="actionError = null"
          >
            关闭
          </button>
        </div>
      </Annotation>
    </div>

    <!-- ②-a 桌面端左侧「手账书脊」收起态触发条（≥1100px，与展开态主卡分离，避免宽度重排与子树销毁） -->
    <aside
      v-show="journalCollapsed"
      aria-label="展开手账书脊"
      class="paper-shadow fixed bottom-0 left-0 z-20 hidden w-12 flex-col items-center border-r border-[var(--color-paper-300)] bg-[var(--color-paper-50)] py-3 min-[1100px]:flex"
      :class="[backendUnreachable ? 'top-[72px]' : 'top-11']"
    >
      <button
        type="button"
        aria-label="展开手账页"
        class="journal-transition flex h-8 w-8 cursor-pointer items-center justify-center rounded-[2px] text-[var(--color-ink-700)] hover:bg-[var(--color-paper-100)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
        @click="journalCollapsed = false"
      >
        <ChevronRight class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
      </button>
      <span class="font-serif-journal mt-6 text-xs tracking-widest text-[var(--color-ink-500)] [writing-mode:vertical-rl]">
        {{ tripTitle }}
      </span>
    </aside>

    <!-- ②-b 桌面端左侧「手账页」浮动纸片（≥1100px，常驻挂载 + GPU 位移过渡消除卡顿） -->
    <aside
      aria-label="手账主页面板"
      :aria-hidden="journalCollapsed"
      class="paper-shadow fixed bottom-0 left-0 z-20 hidden w-[clamp(380px,32vw,460px)] flex-col border-r border-[var(--color-paper-300)] bg-[var(--color-paper-50)] transition-transform duration-200 ease-out will-change-transform [contain:layout_style] min-[1100px]:flex"
      :class="[
        backendUnreachable ? 'top-[72px]' : 'top-11',
        journalCollapsed ? 'pointer-events-none -translate-x-full' : 'translate-x-0',
        anyDrawerOpen ? 'opacity-90' : 'opacity-100',
      ]"
    >
      <!-- 展开态：纵向唯一叙事流（常驻挂载，收起时不销毁 DOM） -->
      <div class="flex h-full min-h-0 flex-col">
        <!-- 顶部收起把手 -->
        <div class="flex h-9 shrink-0 items-center justify-between border-b border-[var(--color-paper-200)] px-4">
          <span class="font-hand-journal text-xs text-[var(--color-ink-500)]">
            {{ isCoverMode ? '封面' : '手账正文' }}
          </span>
          <button
            type="button"
            aria-label="收起手账页"
            class="journal-transition inline-flex h-6 cursor-pointer items-center gap-0.5 rounded-[2px] px-1.5 text-xs text-[var(--color-ink-500)] hover:bg-[var(--color-paper-100)] hover:text-[var(--color-ink-900)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
            @click="journalCollapsed = true"
          >
            <ChevronLeft class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
            <span>收起</span>
          </button>
        </div>

        <!-- 独立滚动区：封面 OR（叙事流 + 行程扉页 & 3 Tab） -->
        <div class="min-h-0 flex-1 overflow-y-auto">
          <Cover
            v-if="isCoverMode"
            :trips="workspace.trips.value"
            :is-streaming="workspace.isStreaming.value"
            @send="handleSendMessage"
            @select-trip="handleSelectTrip"
          />

          <template v-else>
            <ChatPanel
              :messages="workspace.messages.value"
              :node-updates="workspace.nodeUpdates.value"
              :pending-interrupt="workspace.pendingInterrupt.value"
              :streaming-text="workspace.streamingText.value"
              :stream-error="workspace.streamError.value"
              :is-streaming="workspace.isStreaming.value"
              :is-cancelling="workspace.isCancelling.value"
              :has-itinerary="Boolean(workspace.itinerary.value)"
              :hitl1-confirmed-summary="hitl1ConfirmedSummary"
              :hitl2-confirmed-summary="hitl2ConfirmedSummary"
              @send="handleSendMessage"
              @stop="workspace.stopCurrentRun"
              @submit-hitl="handleSubmitHitl"
              @open-history="handleOpenHistory"
              @new-trip="handleNewTrip"
              @focus-poi="handleHitlFocusPoi"
              @hitl2-selection-change="hitl2CandidateSelection = $event"
            />

            <!-- 行程总览扉页 + 三页签（在同一滚动容器内） -->
            <template v-if="workspace.itinerary.value">
              <ItineraryHeader
                :itinerary="workspace.itinerary.value"
                :active-tab="activeTab"
                @update:active-tab="activeTab = $event"
                @focus-violation="handleFocusViolation"
              />

              <div
                :id="`canvas-panel-${activeTab}`"
                :aria-labelledby="`canvas-tab-${activeTab}`"
                role="tabpanel"
              >
                <TimelineTab
                  v-if="activeTab === 'timeline'"
                  :itinerary="workspace.itinerary.value"
                  :selected-day-index="workspace.selectedDayIndex.value"
                  :selected-poi-id="workspace.selectedPoiId.value"
                  @select-day="workspace.selectDay"
                  @select-poi="workspace.focusPoi"
                  @replace-unscheduled-poi="handleReplaceUnscheduledPoi"
                />
                <LogisticsTab
                  v-else-if="activeTab === 'logistics'"
                  :itinerary="workspace.itinerary.value"
                  :updating="workspace.originUpdating.value"
                  @update-origin="handleUpdateOrigin"
                />
                <OptimizationTab
                  v-else
                  :itinerary="workspace.itinerary.value"
                  :baselines="workspace.baselineComparison.value"
                />
              </div>
            </template>
          </template>
        </div>

        <!-- ⑤ 贴在手账页底部的输入栏（封面模式已有内置输入栏） -->
        <div
          v-if="!isCoverMode"
          class="shrink-0 border-t border-[var(--color-ink-900)] bg-[var(--color-paper-50)] px-4 py-3"
        >
          <form class="flex items-end gap-2.5" @submit.prevent="handleComposerSubmit">
            <textarea
              ref="textareaRef"
              v-model="draftMessage"
              data-testid="chat-input"
              rows="1"
              :disabled="workspace.isStreaming.value"
              aria-label="输入旅行需求或微调指令"
              :placeholder="composerPlaceholder"
              class="min-h-[34px] max-h-[144px] min-w-0 flex-1 resize-none bg-transparent py-1 text-sm leading-[1.6] text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)] focus:outline-none disabled:cursor-not-allowed disabled:opacity-60"
              @keydown="handleTextareaKeydown"
            />

            <button
              v-if="workspace.isStreaming.value"
              type="button"
              data-testid="chat-stop-btn"
              :disabled="workspace.isCancelling.value"
              class="journal-transition inline-flex h-8 shrink-0 cursor-pointer items-center gap-1.5 rounded-[2px] border border-[var(--color-vermilion-600)] bg-[var(--color-paper-50)] px-3 text-xs font-medium text-[var(--color-vermilion-600)] hover:bg-[var(--color-vermilion-100)]/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)] disabled:cursor-not-allowed disabled:opacity-50"
              @click="workspace.stopCurrentRun"
            >
              <Square class="h-3 w-3 fill-current" :stroke-width="1.5" aria-hidden="true" />
              <span>{{ workspace.isCancelling.value ? '正在收笔…' : '停止' }}</span>
            </button>

            <button
              v-else
              type="submit"
              data-testid="chat-send-btn"
              :disabled="!draftMessage.trim()"
              aria-label="发送消息"
              class="journal-transition inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-full bg-[var(--color-vermilion-600)] text-[var(--color-paper-50)] hover:bg-[var(--color-vermilion-500)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:bg-[var(--color-paper-300)] disabled:text-[var(--color-ink-500)]"
            >
              <ArrowRight class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
            </button>
          </form>
        </div>
      </div>
    </aside>

    <!-- ③ 桌面端底部「日程带」浮层（无行程时隐藏；取消 left 逐帧动画避免内容重排卡顿） -->
    <div
      v-if="workspace.itinerary.value"
      class="fixed right-4 bottom-4 z-15 hidden [contain:layout_style] min-[1100px]:block"
      :style="{
        left: journalCollapsed ? '64px' : 'calc(clamp(380px, 32vw, 460px) + 16px)',
        right: '210px',
      }"
    >
      <DayStrip
        :itinerary="workspace.itinerary.value"
        :selected-day-index="workspace.selectedDayIndex.value"
        :selected-poi-id="workspace.selectedPoiId.value"
        :expanded="dayStripExpanded"
        @update:expanded="dayStripExpanded = $event"
        @select-day="workspace.selectDay"
        @select-poi="workspace.focusPoi"
      />
    </div>

    <!-- 平板 / 手机端（<lg）：三档吸附底部 Sheet -->
    <BottomSheet v-model:snap="mobileSheetSnap" :title="tripTitle">
      <div class="flex flex-col">
        <Cover
          v-if="isCoverMode"
          :trips="workspace.trips.value"
          :is-streaming="workspace.isStreaming.value"
          @send="handleSendMessage"
          @select-trip="handleSelectTrip"
        />

        <template v-else>
          <ChatPanel
            :messages="workspace.messages.value"
            :node-updates="workspace.nodeUpdates.value"
            :pending-interrupt="workspace.pendingInterrupt.value"
            :streaming-text="workspace.streamingText.value"
            :stream-error="workspace.streamError.value"
            :is-streaming="workspace.isStreaming.value"
            :is-cancelling="workspace.isCancelling.value"
            :has-itinerary="Boolean(workspace.itinerary.value)"
            :hitl1-confirmed-summary="hitl1ConfirmedSummary"
            :hitl2-confirmed-summary="hitl2ConfirmedSummary"
            @send="handleSendMessage"
            @stop="workspace.stopCurrentRun"
            @submit-hitl="handleSubmitHitl"
            @open-history="handleOpenHistory"
            @new-trip="handleNewTrip"
            @focus-poi="handleHitlFocusPoi"
            @hitl2-selection-change="hitl2CandidateSelection = $event"
          />

          <template v-if="workspace.itinerary.value">
            <ItineraryHeader
              :itinerary="workspace.itinerary.value"
              :active-tab="activeTab"
              @update:active-tab="activeTab = $event"
              @focus-violation="handleFocusViolation"
            />
            <TimelineTab
              v-if="activeTab === 'timeline'"
              :itinerary="workspace.itinerary.value"
              :selected-day-index="workspace.selectedDayIndex.value"
              :selected-poi-id="workspace.selectedPoiId.value"
              @select-day="workspace.selectDay"
              @select-poi="workspace.focusPoi"
              @replace-unscheduled-poi="handleReplaceUnscheduledPoi"
            />
            <LogisticsTab
              v-else-if="activeTab === 'logistics'"
              :itinerary="workspace.itinerary.value"
              :updating="workspace.originUpdating.value"
              @update-origin="handleUpdateOrigin"
            />
            <OptimizationTab
              v-else
              :itinerary="workspace.itinerary.value"
              :baselines="workspace.baselineComparison.value"
            />
          </template>

          <div class="sticky bottom-0 border-t border-[var(--color-ink-900)] bg-[var(--color-paper-50)] px-4 py-2.5">
            <form class="flex items-end gap-2" @submit.prevent="handleComposerSubmit">
              <textarea
                v-model="draftMessage"
                rows="1"
                :disabled="workspace.isStreaming.value"
                aria-label="输入旅行需求或微调指令"
                :placeholder="composerPlaceholder"
                class="min-h-[32px] max-h-28 min-w-0 flex-1 resize-none bg-transparent py-1 text-sm text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)] focus:outline-none"
                @keydown="handleTextareaKeydown"
              />
              <button
                v-if="workspace.isStreaming.value"
                type="button"
                :disabled="workspace.isCancelling.value"
                class="h-8 shrink-0 rounded-[2px] border border-[var(--color-vermilion-600)] px-3 text-xs font-medium text-[var(--color-vermilion-600)]"
                @click="workspace.stopCurrentRun"
              >
                {{ workspace.isCancelling.value ? '正在收笔…' : '停止' }}
              </button>
              <button
                v-else
                type="submit"
                :disabled="!draftMessage.trim()"
                aria-label="发送消息"
                class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[var(--color-vermilion-600)] text-[var(--color-paper-50)] disabled:bg-[var(--color-paper-300)]"
              >
                <ArrowRight class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
              </button>
            </form>
          </div>
        </template>
      </div>
    </BottomSheet>

    <!-- 三个右侧抽屉（同一时刻仅开一个） -->
    <TripHistoryDrawer
      :open="historyOpen"
      :trips="workspace.trips.value"
      :active-thread-id="workspace.activeThreadId.value"
      :loading="workspace.historyLoading.value"
      :error="historyError"
      @close="handleCloseHistory"
      @select-trip="handleSelectTrip"
      @delete-trip="handleDeleteTrip"
      @new-trip="handleNewTrip"
    />

    <PreferencesDrawer
      :open="preferencesOpen"
      :preferences="workspace.preferences.value"
      :saving="workspace.preferencesSaving.value"
      :error="preferencesError"
      @close="handleClosePreferences"
      @save="handleSavePreferences"
      @reset="handleResetPreferences"
    />

    <TraceDrawer
      :open="tracesOpen"
      :latest-trace="workspace.latestTrace.value"
      :traces-history="workspace.tracesHistory.value"
      :baselines="workspace.baselineComparison.value"
      :loading="tracesLoading"
      @close="tracesOpen = false"
      @refresh="handleRefreshTraces"
    />
  </div>
</template>
