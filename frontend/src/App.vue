<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ArrowRight, ChevronLeft, ChevronRight, Square } from 'lucide-vue-next'
import ChatPanel, { type HitlCandidateSelection } from './components/ChatPanel.vue'
import Cover from './components/Cover.vue'
import DayStrip from './components/DayStrip.vue'
import ItineraryHeader, { type DetailTabKey } from './components/ItineraryHeader.vue'
import ItineraryMap from './components/ItineraryMap.vue'
import LogisticsTab from './components/LogisticsTab.vue'
import OptimizationTab from './components/OptimizationTab.vue'
import PreferencesDrawer from './components/PreferencesDrawer.vue'
import PrintableJournal from './components/PrintableJournal.vue'
import TimelineTab from './components/TimelineTab.vue'
import TopBar from './components/TopBar.vue'
import TraceDrawer from './components/TraceDrawer.vue'
import TripHistoryDrawer from './components/TripHistoryDrawer.vue'
import Annotation from './components/ui/Annotation.vue'
import BottomSheet from './components/ui/BottomSheet.vue'
import { useTripWorkspace } from './composables/useTripWorkspace'
import { downloadItineraryIcs } from './utils/tripExport'
import type {
  ConstraintViolation,
  GroundedPOI,
  HITL2Payload,
  QuickEditRequest,
  ResumeStreamRequest,
  UserPreferencesUpdate,
} from './types/api'

const workspace = useTripWorkspace()

const activeTab = ref<DetailTabKey>('timeline')
const journalView = ref<'itinerary' | 'chat'>('chat')
const journalCollapsed = ref<boolean>(false)
const dayStripExpanded = ref<boolean>(false)
const mobileSheetRatio = ref<number>(0.54)
const viewportWidth = ref<number>(typeof window !== 'undefined' ? window.innerWidth : 1280)
const viewportHeight = ref<number>(typeof window !== 'undefined' ? window.innerHeight : 720)
const toastMessage = ref<string | null>(null)
let toastTimer: ReturnType<typeof setTimeout> | null = null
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

const isDesktop = computed<boolean>(() => viewportWidth.value >= 1024)

const mapLeftInsetPx = computed<number>(() => {
  if (!isDesktop.value) return 0
  if (journalCollapsed.value) return 88
  return 460
})

const mapBottomInsetPx = computed<number>(() => {
  if (!isDesktop.value) {
    const effectiveRatio = mobileSheetRatio.value > 0.78 ? 0.22 : mobileSheetRatio.value
    return Math.round(viewportHeight.value * effectiveRatio)
  }
  if (!workspace.itinerary.value) return 80
  if (dayStripExpanded.value) return 380
  return 192
})

const isHitl1Pending = computed<boolean>(
  () => workspace.pendingInterrupt.value?.interrupt_type === 'hitl1',
)

const showJournalViewToggle = computed<boolean>(
  () => Boolean(workspace.itinerary.value) && !workspace.pendingInterrupt.value,
)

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
  if (isHitl1Pending.value) {
    return '请先在上方卡片确认或点击“我想换个想法…”修订'
  }
  if (workspace.itinerary.value) {
    return '想调整什么？比如：第二天少走点路'
  }
  return '写下旅行想法，或补充目的地、天数与偏好…'
})

function handleWindowResize(): void {
  viewportWidth.value = window.innerWidth
  viewportHeight.value = window.innerHeight
}

function showToast(msg: string, durationMs = 2200): void {
  toastMessage.value = msg
  if (toastTimer !== null) clearTimeout(toastTimer)
  toastTimer = setTimeout(() => {
    toastMessage.value = null
    toastTimer = null
  }, durationMs)
}

onMounted(async () => {
  window.addEventListener('resize', handleWindowResize)
  handleWindowResize()
  await workspace.bootstrap()
  if (!workspace.health.value) {
    backendUnreachable.value = true
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', handleWindowResize)
  if (toastTimer !== null) {
    clearTimeout(toastTimer)
    toastTimer = null
  }
})

watch(
  () => workspace.pendingInterrupt.value,
  (next) => {
    if (next) {
      journalView.value = 'chat'
    }
  },
)

watch(
  () => [workspace.isStreaming.value, Boolean(workspace.itinerary.value)] as const,
  ([streaming, hasItin], [prevStreaming, prevHasItin]) => {
    if (!workspace.pendingInterrupt.value && hasItin) {
      if (prevStreaming && !streaming && workspace.lastNoopNotice.value) {
        journalView.value = 'chat'
        showToast(workspace.lastNoopNotice.value, 4500)
        return
      }
      if (!prevHasItin || (prevStreaming && !streaming && workspace.itineraryUpdatedInRun.value)) {
        journalView.value = 'itinerary'
      }
    } else if (!hasItin) {
      journalView.value = 'chat'
    }
  },
)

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
  journalView.value = 'chat'
  hitl1ConfirmedSummary.value = null
  hitl2ConfirmedSummary.value = null
  workspace.startNewTripSession()
}

async function handleSelectTrip(threadId: string): Promise<void> {
  actionError.value = null
  historyError.value = null
  historyOpen.value = false
  journalCollapsed.value = false
  journalView.value = 'chat'
  hitl1ConfirmedSummary.value = null
  hitl2ConfirmedSummary.value = null
  await workspace.selectTrip(threadId)
  if (workspace.itinerary.value && !workspace.pendingInterrupt.value) {
    journalView.value = 'itinerary'
  } else {
    journalView.value = 'chat'
  }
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
  journalView.value = 'chat'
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
    showToast('已保存至偏好档案')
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

const mobilePeekDay = computed(() => {
  const itin = workspace.itinerary.value
  if (!itin || itin.days.length === 0) return null
  if (workspace.selectedDayIndex.value > 0) {
    return (
      itin.days.find((d) => d.day_index === workspace.selectedDayIndex.value) ?? itin.days[0]
    )
  }
  return itin.days[0]
})

const showMobilePeekCarousel = computed<boolean>(
  () =>
    !isDesktop.value &&
    mobileSheetRatio.value <= 0.24 &&
    Boolean(workspace.itinerary.value) &&
    !workspace.pendingInterrupt.value &&
    Boolean(mobilePeekDay.value && mobilePeekDay.value.stops.length > 0),
)

function formatStopMinute(min: number): string {
  const clamped = Math.max(0, Math.min(1440, Math.round(min)))
  const h = Math.floor(clamped / 60)
  const m = clamped % 60
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`
}

async function handleQuickEdit(req: QuickEditRequest): Promise<void> {
  actionError.value = null
  try {
    const res = await workspace.applyQuickEdit(req)
    if (res?.summary) {
      showToast(res.summary, 2800)
    }
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '极速微调失败，请重试'
  }
}

async function handleUndoEdit(): Promise<void> {
  actionError.value = null
  try {
    const ok = await workspace.undoLastEdit()
    if (ok) {
      showToast('已撤销上次调整')
    }
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '撤销失败，请重试'
  }
}

async function handleSwitchPace(pace: 'relaxed' | 'balanced'): Promise<void> {
  await handleQuickEdit({
    action: 'switch_pace_variant',
    pace_target: pace,
  })
}

function handleExportIcs(): void {
  if (!workspace.itinerary.value) return
  downloadItineraryIcs(workspace.itinerary.value)
  showToast('已导出日历文件 (.ics)')
}

function handlePrintPdf(): void {
  if (!workspace.itinerary.value) return
  if (typeof window !== 'undefined' && typeof window.print === 'function') {
    window.print()
  }
}

async function handleRefreshSummary(): Promise<void> {
  actionError.value = null
  try {
    const ok = await workspace.refreshSummary()
    if (ok) {
      showToast('随行笔录已更新')
    }
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '刷新手账笔录失败，请重试'
  }
}
</script>

<template>
  <div>
    <div class="no-print relative h-screen w-screen overflow-hidden bg-[var(--color-paper-50)] text-[var(--color-ink-900)]">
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

    <!-- 轻量全局 Toast 提示 -->
    <div
      v-if="toastMessage"
      data-testid="global-toast"
      role="status"
      class="paper-shadow fixed top-14 left-1/2 z-50 -translate-x-1/2 rounded-lg border border-[var(--color-moss-600)]/60 bg-[var(--color-paper-50)] px-4 py-2 text-xs font-medium text-[var(--color-moss-600)]"
    >
      {{ toastMessage }}
    </div>

    <!-- ②-a 桌面端左侧「手账书脊」收起态触发条（≥1024px，与展开态主卡分离，避免宽度重排与子树销毁） -->
    <aside
      v-show="journalCollapsed"
      aria-label="展开手账书脊"
      class="paper-shadow fixed bottom-0 left-0 z-20 hidden w-12 flex-col items-center border-r border-[var(--color-paper-200)] bg-[var(--color-paper-50)] py-3 lg:flex"
      :class="[backendUnreachable ? 'top-[76px]' : 'top-12']"
    >
      <button
        type="button"
        aria-label="展开手账页"
        class="journal-transition flex h-8 w-8 cursor-pointer items-center justify-center rounded-md text-[var(--color-ink-700)] hover:bg-[var(--color-paper-100)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
        @click="journalCollapsed = false"
      >
        <ChevronRight class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
      </button>
      <span class="font-serif-journal mt-6 text-xs tracking-widest text-[var(--color-ink-500)] [writing-mode:vertical-rl]">
        {{ tripTitle }}
      </span>
    </aside>

    <!-- ②-b 桌面端左侧「手账页」浮动纸片（≥1024px，常驻挂载 + GPU 位移过渡消除卡顿） -->
    <aside
      aria-label="手账主页面板"
      :aria-hidden="journalCollapsed"
      class="paper-shadow fixed bottom-0 left-0 z-20 hidden w-[clamp(380px,32vw,460px)] flex-col border-r border-[var(--color-paper-200)] bg-[var(--color-paper-50)] transition-transform duration-200 ease-out will-change-transform [contain:layout_style] lg:flex"
      :class="[
        backendUnreachable ? 'top-[76px]' : 'top-12',
        journalCollapsed ? 'pointer-events-none -translate-x-full' : 'translate-x-0',
        anyDrawerOpen ? 'opacity-90' : 'opacity-100',
      ]"
    >
      <!-- 展开态：纵向唯一叙事流（常驻挂载，收起时不销毁 DOM） -->
      <div class="flex h-full min-h-0 flex-col">
        <!-- 顶部收起把手 -->
        <div class="flex h-10 shrink-0 items-center justify-between border-b border-[var(--color-paper-200)] px-4">
          <span class="font-sans text-xs font-medium text-[var(--color-ink-500)]">
            {{ isCoverMode ? '封面' : '手账正文' }}
          </span>
          <button
            type="button"
            aria-label="收起手账页"
            class="journal-transition inline-flex h-7 cursor-pointer items-center gap-1 rounded-md px-2 text-xs text-[var(--color-ink-500)] hover:bg-[var(--color-paper-100)] hover:text-[var(--color-ink-900)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
            @click="journalCollapsed = true"
          >
            <ChevronLeft class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
            <span>收起</span>
          </button>
        </div>

        <!-- 顶部分段视图切换（有行程且无挂起 HITL 时显示，避免长文攻略淹没结构化行程） -->
        <div
          v-if="showJournalViewToggle"
          class="shrink-0 border-b border-[var(--color-paper-200)] bg-[var(--color-paper-50)] px-4 py-2"
        >
          <div
            class="flex items-center gap-1 rounded-lg border border-[var(--color-paper-200)] bg-[var(--color-paper-100)] p-1"
            role="tablist"
            aria-label="切换行程视图与对话视图"
          >
            <button
              type="button"
              role="tab"
              data-testid="journal-view-itinerary"
              :aria-selected="journalView === 'itinerary'"
              class="journal-transition flex-1 cursor-pointer rounded-md px-3 py-1.5 text-xs font-medium"
              :class="
                journalView === 'itinerary'
                  ? 'border border-[var(--color-paper-300)]/80 bg-[var(--color-paper-50)] text-[var(--color-ink-900)]'
                  : 'border border-transparent text-[var(--color-ink-500)] hover:text-[var(--color-ink-900)]'
              "
              @click="journalView = 'itinerary'"
            >
              行程手账
            </button>
            <button
              type="button"
              role="tab"
              data-testid="journal-view-chat"
              :aria-selected="journalView === 'chat'"
              class="journal-transition inline-flex flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium"
              :class="
                journalView === 'chat'
                  ? 'border border-[var(--color-paper-300)]/80 bg-[var(--color-paper-50)] text-[var(--color-ink-900)]'
                  : 'border border-transparent text-[var(--color-ink-500)] hover:text-[var(--color-ink-900)]'
              "
              @click="journalView = 'chat'"
            >
              <span>对话与微调</span>
              <span
                v-if="workspace.isStreaming.value"
                class="h-1.5 w-1.5 rounded-full bg-[var(--color-vermilion-600)]"
                aria-hidden="true"
              />
            </button>
          </div>
        </div>

        <!-- 独立滚动区：封面 OR 行程手账视图 OR 对话叙事流 -->
        <div class="min-h-0 flex-1 overflow-y-auto">
          <Cover
            v-if="isCoverMode"
            :trips="workspace.trips.value"
            :is-streaming="workspace.isStreaming.value"
            @send="handleSendMessage"
            @select-trip="handleSelectTrip"
          />

          <template v-else-if="showJournalViewToggle && journalView === 'itinerary' && workspace.itinerary.value">
            <ItineraryHeader
              :itinerary="workspace.itinerary.value"
              :active-tab="activeTab"
              :latest-diff="workspace.latestDiff.value"
              :can-undo="workspace.canUndo.value"
              :undo-count="workspace.undoCount.value"
              :quick-edit-pending="workspace.quickEditPending.value"
              @update:active-tab="activeTab = $event"
              @focus-violation="handleFocusViolation"
              @undo="handleUndoEdit"
              @dismiss-diff="workspace.dismissDiff"
              @switch-pace="handleSwitchPace"
              @export-ics="handleExportIcs"
              @print-pdf="handlePrintPdf"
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
                :changed-poi-ids="workspace.latestDiff.value?.changedPoiIds ?? []"
                :quick-edit-pending="workspace.quickEditPending.value"
                :summary-stale="workspace.summaryStale.value"
                :summary-refreshing="workspace.summaryRefreshing.value"
                @select-day="workspace.selectDay"
                @select-poi="workspace.focusPoi"
                @replace-unscheduled-poi="handleReplaceUnscheduledPoi"
                @quick-edit="handleQuickEdit"
                @refresh-summary="handleRefreshSummary"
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
              :latest-summary-markdown="workspace.itinerary.value?.summary_markdown ?? null"
              :hitl1-confirmed-summary="hitl1ConfirmedSummary"
              :hitl2-confirmed-summary="hitl2ConfirmedSummary"
              @send="handleSendMessage"
              @stop="workspace.stopCurrentRun"
              @submit-hitl="handleSubmitHitl"
              @open-history="handleOpenHistory"
              @new-trip="handleNewTrip"
              @focus-poi="handleHitlFocusPoi"
              @hitl2-selection-change="hitl2CandidateSelection = $event"
              @view-itinerary="journalView = 'itinerary'"
            />
          </template>
        </div>

        <!-- ⑤ 贴在手账页底部的输入栏（封面模式已有内置输入栏） -->
        <div
          v-if="!isCoverMode"
          class="shrink-0 border-t border-[var(--color-paper-200)] bg-[var(--color-paper-50)] px-4 py-3"
        >
          <form
            class="journal-transition flex items-end gap-2 rounded-xl border border-[var(--color-paper-300)] bg-[var(--color-paper-100)]/45 px-3 py-2 focus-within:border-[var(--color-ink-700)] focus-within:bg-[var(--color-paper-50)]"
            @submit.prevent="handleComposerSubmit"
          >
            <textarea
              ref="textareaRef"
              v-model="draftMessage"
              data-testid="chat-input"
              rows="1"
              :disabled="workspace.isStreaming.value || isHitl1Pending"
              aria-label="输入旅行需求或微调指令"
              :placeholder="composerPlaceholder"
              class="min-h-[32px] max-h-[144px] min-w-0 flex-1 resize-none bg-transparent py-1 text-sm leading-[1.6] text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)] focus:outline-none disabled:cursor-not-allowed disabled:opacity-60"
              @keydown="handleTextareaKeydown"
            />

            <button
              v-if="workspace.isStreaming.value"
              type="button"
              data-testid="chat-stop-btn"
              :disabled="workspace.isCancelling.value"
              class="journal-transition inline-flex h-8 shrink-0 cursor-pointer items-center gap-1.5 rounded-md border border-[var(--color-vermilion-600)] bg-[var(--color-paper-50)] px-3 text-xs font-medium text-[var(--color-vermilion-600)] hover:bg-[var(--color-vermilion-100)]/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)] disabled:cursor-not-allowed disabled:opacity-50"
              @click="workspace.stopCurrentRun"
            >
              <Square class="h-3 w-3 fill-current" :stroke-width="1.5" aria-hidden="true" />
              <span>{{ workspace.isCancelling.value ? '正在收笔…' : '停止' }}</span>
            </button>

            <button
              v-else
              type="submit"
              data-testid="chat-send-btn"
              :disabled="!draftMessage.trim() || isHitl1Pending"
              aria-label="发送消息"
              class="journal-transition inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-full bg-[var(--color-vermilion-600)] text-[var(--color-paper-50)] hover:bg-[var(--color-vermilion-500)] active:scale-[0.97] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:bg-[var(--color-paper-200)] disabled:text-[var(--color-ink-400)]"
            >
              <ArrowRight class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
            </button>
          </form>
        </div>
      </div>
    </aside>

    <!-- ③ 桌面端底部「日程带」浮层（无行程时隐藏；预留右侧 300px 给图例防止裁切） -->
    <div
      v-if="workspace.itinerary.value"
      class="fixed bottom-4 z-15 hidden [contain:layout_style] lg:block"
      :style="{
        left: journalCollapsed ? '64px' : 'calc(clamp(380px, 32vw, 460px) + 16px)',
        right: '300px',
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

    <!-- 平板 / 手机端（<lg）：自由连续拖拽底部面板（不显示比例文字） -->
    <BottomSheet v-model:height-ratio="mobileSheetRatio" :title="tripTitle">
      <div
        v-if="showMobilePeekCarousel && mobilePeekDay"
        data-testid="mobile-peek-carousel"
        class="flex snap-x snap-mandatory gap-2.5 overflow-x-auto px-4 py-2.5"
        aria-label="当日站点快捷横滑"
      >
        <button
          v-for="(stop, idx) in mobilePeekDay.stops"
          :key="`peek-${mobilePeekDay.day_index}-${stop.poi.poi_id}-${idx}`"
          type="button"
          class="journal-transition flex w-[184px] shrink-0 snap-start cursor-pointer flex-col items-start gap-1 rounded-lg border px-3 py-2 text-left"
          :class="
            workspace.selectedPoiId.value === stop.poi.poi_id
              ? 'border-[var(--color-vermilion-600)] bg-[var(--color-vermilion-100)]/30'
              : 'border-[var(--color-paper-200)] bg-[var(--color-paper-50)]'
          "
          @click="workspace.focusPoi(stop.poi.poi_id, mobilePeekDay.day_index)"
        >
          <span class="font-mono-id text-[11px] text-[var(--color-ink-500)]">
            D{{ mobilePeekDay.day_index }} · {{ formatStopMinute(stop.arrival_minute) }}
          </span>
          <span class="font-serif-journal w-full truncate text-xs font-semibold text-[var(--color-ink-900)]">
            {{ stop.poi.name }}
          </span>
        </button>
      </div>
      <div v-else class="flex min-h-full flex-col">
        <Cover
          v-if="isCoverMode"
          :trips="workspace.trips.value"
          :is-streaming="workspace.isStreaming.value"
          @send="handleSendMessage"
          @select-trip="handleSelectTrip"
        />

        <template v-else>
          <div
            v-if="showJournalViewToggle"
            class="sticky top-0 z-10 shrink-0 border-b border-[var(--color-paper-200)] bg-[var(--color-paper-50)] px-4 py-2"
          >
            <div
              class="flex items-center gap-1 rounded-lg border border-[var(--color-paper-200)] bg-[var(--color-paper-100)] p-1"
              role="tablist"
              aria-label="切换行程视图与对话视图"
            >
              <button
                type="button"
                role="tab"
                :aria-selected="journalView === 'itinerary'"
                class="journal-transition flex-1 cursor-pointer rounded-md px-3 py-1.5 text-xs font-medium"
                :class="
                  journalView === 'itinerary'
                    ? 'border border-[var(--color-paper-300)]/80 bg-[var(--color-paper-50)] text-[var(--color-ink-900)]'
                    : 'border border-transparent text-[var(--color-ink-500)]'
                "
                @click="journalView = 'itinerary'"
              >
                行程手账
              </button>
              <button
                type="button"
                role="tab"
                :aria-selected="journalView === 'chat'"
                class="journal-transition flex-1 cursor-pointer rounded-md px-3 py-1.5 text-xs font-medium"
                :class="
                  journalView === 'chat'
                    ? 'border border-[var(--color-paper-300)]/80 bg-[var(--color-paper-50)] text-[var(--color-ink-900)]'
                    : 'border border-transparent text-[var(--color-ink-500)]'
                "
                @click="journalView = 'chat'"
              >
                对话与微调
              </button>
            </div>
          </div>

          <div class="flex-1">

          <template v-if="showJournalViewToggle && journalView === 'itinerary' && workspace.itinerary.value">
            <ItineraryHeader
              :itinerary="workspace.itinerary.value"
              :active-tab="activeTab"
              :latest-diff="workspace.latestDiff.value"
              :can-undo="workspace.canUndo.value"
              :undo-count="workspace.undoCount.value"
              :quick-edit-pending="workspace.quickEditPending.value"
              @update:active-tab="activeTab = $event"
              @focus-violation="handleFocusViolation"
              @undo="handleUndoEdit"
              @dismiss-diff="workspace.dismissDiff"
              @switch-pace="handleSwitchPace"
              @export-ics="handleExportIcs"
              @print-pdf="handlePrintPdf"
            />
            <TimelineTab
              v-if="activeTab === 'timeline'"
              :itinerary="workspace.itinerary.value"
              :selected-day-index="workspace.selectedDayIndex.value"
              :selected-poi-id="workspace.selectedPoiId.value"
              :changed-poi-ids="workspace.latestDiff.value?.changedPoiIds ?? []"
              :quick-edit-pending="workspace.quickEditPending.value"
              :summary-stale="workspace.summaryStale.value"
              :summary-refreshing="workspace.summaryRefreshing.value"
              @select-day="workspace.selectDay"
              @select-poi="workspace.focusPoi"
              @replace-unscheduled-poi="handleReplaceUnscheduledPoi"
              @quick-edit="handleQuickEdit"
              @refresh-summary="handleRefreshSummary"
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

          <ChatPanel
            v-else
            :messages="workspace.messages.value"
            :node-updates="workspace.nodeUpdates.value"
            :pending-interrupt="workspace.pendingInterrupt.value"
            :streaming-text="workspace.streamingText.value"
            :stream-error="workspace.streamError.value"
            :is-streaming="workspace.isStreaming.value"
            :is-cancelling="workspace.isCancelling.value"
            :has-itinerary="Boolean(workspace.itinerary.value)"
            :latest-summary-markdown="workspace.itinerary.value?.summary_markdown ?? null"
            :hitl1-confirmed-summary="hitl1ConfirmedSummary"
            :hitl2-confirmed-summary="hitl2ConfirmedSummary"
            @send="handleSendMessage"
            @stop="workspace.stopCurrentRun"
            @submit-hitl="handleSubmitHitl"
            @open-history="handleOpenHistory"
            @new-trip="handleNewTrip"
            @focus-poi="handleHitlFocusPoi"
            @hitl2-selection-change="hitl2CandidateSelection = $event"
            @view-itinerary="journalView = 'itinerary'"
          />

          </div>

          <div class="sticky bottom-0 shrink-0 border-t border-[var(--color-paper-200)] bg-[var(--color-paper-50)] px-4 py-2.5">
            <form
              class="journal-transition flex items-end gap-2 rounded-xl border border-[var(--color-paper-300)] bg-[var(--color-paper-100)]/45 px-3 py-1.5 focus-within:border-[var(--color-ink-700)] focus-within:bg-[var(--color-paper-50)]"
              @submit.prevent="handleComposerSubmit"
            >
              <textarea
                v-model="draftMessage"
                rows="1"
                :disabled="workspace.isStreaming.value || isHitl1Pending"
                aria-label="输入旅行需求或微调指令"
                :placeholder="composerPlaceholder"
                class="min-h-[32px] max-h-28 min-w-0 flex-1 resize-none bg-transparent py-1 text-sm text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)] focus:outline-none disabled:opacity-60"
                @keydown="handleTextareaKeydown"
              />
              <button
                v-if="workspace.isStreaming.value"
                type="button"
                :disabled="workspace.isCancelling.value"
                class="h-8 shrink-0 rounded-md border border-[var(--color-vermilion-600)] bg-[var(--color-paper-50)] px-3 text-xs font-medium text-[var(--color-vermilion-600)]"
                @click="workspace.stopCurrentRun"
              >
                {{ workspace.isCancelling.value ? '正在收笔…' : '停止' }}
              </button>
              <button
                v-else
                type="submit"
                :disabled="!draftMessage.trim() || isHitl1Pending"
                aria-label="发送消息"
                class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[var(--color-vermilion-600)] text-[var(--color-paper-50)] disabled:bg-[var(--color-paper-200)] disabled:text-[var(--color-ink-400)]"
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
    <PrintableJournal v-if="workspace.itinerary.value" :itinerary="workspace.itinerary.value" />
  </div>
</template>
