<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { BarChart3, CalendarRange, Train } from 'lucide-vue-next'
import ChatPanel from './components/ChatPanel.vue'
import ItineraryMap from './components/ItineraryMap.vue'
import LogisticsTab from './components/LogisticsTab.vue'
import OptimizationTab from './components/OptimizationTab.vue'
import PreferencesDrawer from './components/PreferencesDrawer.vue'
import TimelineTab from './components/TimelineTab.vue'
import TopBar from './components/TopBar.vue'
import TraceDrawer from './components/TraceDrawer.vue'
import TripHistoryDrawer from './components/TripHistoryDrawer.vue'
import { useTripWorkspace } from './composables/useTripWorkspace'
import type { ResumeStreamRequest, UserPreferencesUpdate } from './types/api'

type DetailTabKey = 'timeline' | 'logistics' | 'optimization'

const workspace = useTripWorkspace()

const mobilePane = ref<'copilot' | 'workspace'>('copilot')
const activeTab = ref<DetailTabKey>('timeline')
const historyOpen = ref<boolean>(false)
const preferencesOpen = ref<boolean>(false)
const tracesOpen = ref<boolean>(false)
const tracesLoading = ref<boolean>(false)
const actionError = ref<string | null>(null)
const historyError = ref<string | null>(null)
const preferencesError = ref<string | null>(null)

const runtimeAmapJsKey = computed<string | undefined>(() => {
  const key = workspace.health.value?.public_config?.amap_js_key?.trim()
  return key || undefined
})

const runtimeAmapSecurityCode = computed<string | undefined>(() => {
  const code = workspace.health.value?.public_config?.amap_security_js_code?.trim()
  return code || undefined
})

const DETAIL_TABS: ReadonlyArray<{ key: DetailTabKey; label: string }> = [
  { key: 'timeline', label: '每日时间轴' },
  { key: 'logistics', label: '出行与住宿' },
  { key: 'optimization', label: '优化对比' },
]

const activeTripSummary = computed(() => {
  if (!workspace.activeThreadId.value) return null
  return (
    workspace.trips.value.find((item) => item.thread_id === workspace.activeThreadId.value) ?? null
  )
})

const tripTitle = computed<string>(() => {
  if (workspace.itinerary.value?.request.destination) {
    const { destination, days } = workspace.itinerary.value.request
    return `${destination} ${days}日游`
  }
  return activeTripSummary.value?.title || '新行程规划'
})

const tripDestination = computed<string | null>(() => {
  return (
    workspace.itinerary.value?.request.destination ??
    activeTripSummary.value?.destination ??
    null
  )
})

onMounted(() => {
  void workspace.bootstrap()
})

function handleOpenHistory(): void {
  actionError.value = null
  historyError.value = null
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
  tracesOpen.value = true
  void handleRefreshTraces()
}

function handleNewTrip(): void {
  actionError.value = null
  historyError.value = null
  historyOpen.value = false
  mobilePane.value = 'copilot'
  workspace.startNewTripSession()
}

async function handleSelectTrip(threadId: string): Promise<void> {
  actionError.value = null
  historyError.value = null
  historyOpen.value = false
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

async function handleSubmitHitl(payload: ResumeStreamRequest): Promise<void> {
  actionError.value = null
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
</script>

<template>
  <div class="flex h-screen flex-col overflow-hidden bg-[var(--bg-canvas)] text-[var(--ink-primary)]">
    <!-- 顶部工作台导航栏（标准 56px） -->
    <div class="shrink-0">
      <TopBar
        :trip-title="tripTitle"
        :destination="tripDestination"
        :health="workspace.health.value"
        :mobile-pane="mobilePane"
        :is-streaming="workspace.isStreaming.value"
        @update:mobile-pane="mobilePane = $event"
        @open-history="handleOpenHistory"
        @open-preferences="handleOpenPreferences"
        @open-traces="handleOpenTraces"
        @new-trip="handleNewTrip"
      />
    </div>

    <!-- 全局操作报错条（若有） -->
    <div
      v-if="actionError"
      role="alert"
      class="flex shrink-0 items-center justify-between border-b border-[var(--semantic-danger-border)] bg-[var(--semantic-danger-bg)] px-6 py-2 text-[13px] text-[var(--semantic-danger)]"
    >
      <span>{{ actionError }}</span>
      <button
        type="button"
        class="ui-transition cursor-pointer font-medium underline underline-offset-2 hover:opacity-80"
        @click="actionError = null"
      >
        关闭
      </button>
    </div>

    <!-- 双栏主体工作台 -->
    <main class="min-h-0 flex-1 lg:grid lg:grid-cols-12">
      <!-- 左侧：对话与协同规划栏（桌面 5/12） -->
      <section
        class="h-full min-h-0 flex-col border-[var(--border-hairline)] bg-[var(--bg-subtle)] lg:col-span-5 lg:flex lg:border-r"
        :class="mobilePane === 'copilot' ? 'flex' : 'hidden'"
        aria-label="对话协同区"
      >
        <ChatPanel
          :messages="workspace.messages.value"
          :node-updates="workspace.nodeUpdates.value"
          :pending-interrupt="workspace.pendingInterrupt.value"
          :streaming-text="workspace.streamingText.value"
          :stream-error="workspace.streamError.value"
          :is-streaming="workspace.isStreaming.value"
          :is-cancelling="workspace.isCancelling.value"
          :has-itinerary="Boolean(workspace.itinerary.value)"
          @send="handleSendMessage"
          @stop="workspace.stopCurrentRun"
          @submit-hitl="handleSubmitHitl"
          @open-history="handleOpenHistory"
          @new-trip="handleNewTrip"
        />
      </section>

      <!-- 右侧：地图与 3 Tab 行程画布（桌面 7/12） -->
      <section
        class="h-full min-h-0 flex-col bg-[var(--bg-canvas)] lg:col-span-7 lg:flex"
        :class="mobilePane === 'workspace' ? 'flex' : 'hidden'"
        aria-label="行程可视化画布"
      >
        <!-- 右侧上部：全景路线地图（高光时刻 #1） -->
        <div class="h-[45%] min-h-[280px] shrink-0 p-4 pb-3">
          <ItineraryMap
            :itinerary="workspace.itinerary.value"
            :selected-day-index="workspace.selectedDayIndex.value"
            :selected-poi-id="workspace.selectedPoiId.value"
            :amap-js-key="runtimeAmapJsKey"
            :amap-security-js-code="runtimeAmapSecurityCode"
            @select-poi="workspace.focusPoi"
            @select-day="workspace.selectDay"
          />
        </div>

        <!-- 右侧下部：3 Tab 详情视图 -->
        <div class="flex min-h-0 flex-1 flex-col bg-[var(--bg-canvas)]">
          <div
            role="tablist"
            aria-label="行程详情视图切换"
            class="flex h-11 shrink-0 items-stretch gap-2 border-y border-[var(--border-hairline)] bg-[var(--bg-surface)] px-4"
          >
            <button
              v-for="tab in DETAIL_TABS"
              :id="`canvas-tab-${tab.key}`"
              :key="tab.key"
              type="button"
              role="tab"
              :aria-selected="activeTab === tab.key"
              :aria-controls="`canvas-panel-${tab.key}`"
              class="ui-transition inline-flex cursor-pointer items-center gap-2 border-b-2 px-3 text-[13px] font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--accent)]"
              :class="
                activeTab === tab.key
                  ? 'border-[var(--accent)] text-[var(--ink-primary)]'
                  : 'border-transparent text-[var(--ink-muted)] hover:text-[var(--ink-primary)]'
              "
              @click="activeTab = tab.key"
            >
              <CalendarRange
                v-if="tab.key === 'timeline'"
                class="h-4 w-4"
                :class="activeTab === tab.key ? 'text-[var(--accent)]' : 'text-[var(--ink-muted)]'"
                :stroke-width="1.5"
                aria-hidden="true"
              />
              <Train
                v-else-if="tab.key === 'logistics'"
                class="h-4 w-4"
                :class="activeTab === tab.key ? 'text-[var(--accent)]' : 'text-[var(--ink-muted)]'"
                :stroke-width="1.5"
                aria-hidden="true"
              />
              <BarChart3
                v-else
                class="h-4 w-4"
                :class="activeTab === tab.key ? 'text-[var(--accent)]' : 'text-[var(--ink-muted)]'"
                :stroke-width="1.5"
                aria-hidden="true"
              />
              <span>{{ tab.label }}</span>
            </button>
          </div>

          <div
            :id="`canvas-panel-${activeTab}`"
            :aria-labelledby="`canvas-tab-${activeTab}`"
            class="min-h-0 flex-1"
            role="tabpanel"
          >
            <TimelineTab
              v-if="activeTab === 'timeline'"
              :itinerary="workspace.itinerary.value"
              :selected-day-index="workspace.selectedDayIndex.value"
              :selected-poi-id="workspace.selectedPoiId.value"
              @select-day="workspace.selectDay"
              @select-poi="workspace.focusPoi"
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
        </div>
      </section>
    </main>

    <!-- 历史行程抽屉 -->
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

    <!-- 偏好档案抽屉 -->
    <PreferencesDrawer
      :open="preferencesOpen"
      :preferences="workspace.preferences.value"
      :saving="workspace.preferencesSaving.value"
      :error="preferencesError"
      @close="handleClosePreferences"
      @save="handleSavePreferences"
      @reset="handleResetPreferences"
    />

    <!-- Trace 运行观测抽屉 -->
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
