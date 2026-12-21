<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type {
  DateWindowOption,
  DestinationOption,
  HITL1Payload,
  ResumeStreamRequest,
  WeatherConfidence,
  WeatherDay,
} from '../types/api'
import Annotation from './ui/Annotation.vue'
import InkButton from './ui/InkButton.vue'
import PaperCard from './ui/PaperCard.vue'
import Stamp from './ui/Stamp.vue'

const props = withDefaults(
  defineProps<{
    payload: HITL1Payload
    disabled?: boolean
  }>(),
  {
    disabled: false,
  },
)

const emit = defineEmits<{
  (e: 'submit', payload: ResumeStreamRequest, meta?: { saveOriginPref: boolean; summaryText: string }): void
}>()

const selectedDestination = ref<string>('')
const selectedStartDate = ref<string>('')
const selectedEndDate = ref<string>('')
const customStartDate = ref<string>('')
const customEndDate = ref<string>('')
const useCustomDate = ref<boolean>(false)
const originCity = ref<string>('')
const saveOriginToPrefs = ref<boolean>(true)
const reviseOpen = ref<boolean>(false)
const reviseMessage = ref<string>('')
const submitting = ref<boolean>(false)
const stamped = ref<boolean>(false)
const expandedCity = ref<string | null>(null)

const isLocked = computed<boolean>(() => props.disabled || submitting.value)

const selectedDestinationOption = computed<DestinationOption | null>(() => {
  const dests = props.payload.destinations ?? []
  if (dests.length === 0) return null
  return dests.find((opt) => opt.city === selectedDestination.value) ?? dests[0]
})

const activeDateWindows = computed<DateWindowOption[]>(() => {
  const opt = selectedDestinationOption.value
  if (opt?.date_windows && opt.date_windows.length > 0) {
    return opt.date_windows
  }
  const fallbackWindows = props.payload.date_windows ?? []
  if (opt?.best_window && props.payload.destinations.length > 1) {
    const exists = fallbackWindows.some(
      (w) => w.start_date === opt.best_window!.start_date && w.end_date === opt.best_window!.end_date,
    )
    if (!exists) {
      return [opt.best_window]
    }
  }
  return fallbackWindows
})

watch(
  () => props.payload,
  (next) => {
    submitting.value = false
    stamped.value = false
    reviseOpen.value = false
    useCustomDate.value = false
    const firstOpt = next.destinations?.[0]
    selectedDestination.value = firstOpt?.city ?? ''
    const firstWin =
      firstOpt?.date_windows?.[0] ??
      next.date_windows?.[0] ??
      firstOpt?.best_window ??
      null
    selectedStartDate.value = firstWin?.start_date ?? ''
    selectedEndDate.value = firstWin?.end_date ?? ''
    customStartDate.value = firstWin?.start_date ?? ''
    customEndDate.value = firstWin?.end_date ?? ''
    originCity.value = next.suggested_origin_city ?? ''
    reviseMessage.value = ''
  },
  { immediate: true },
)

watch(
  () => props.disabled,
  (isDisabled) => {
    if (!isDisabled) {
      submitting.value = false
    }
  },
)

function selectDestination(opt: DestinationOption): void {
  if (isLocked.value) return
  selectedDestination.value = opt.city
  useCustomDate.value = false
  const preferredWin =
    opt.date_windows?.[0] ??
    (props.payload.destinations.length > 1 ? opt.best_window : undefined) ??
    props.payload.date_windows?.[0]
  if (preferredWin) {
    selectedStartDate.value = preferredWin.start_date
    selectedEndDate.value = preferredWin.end_date
  }
}

function selectWindow(win: DateWindowOption): void {
  if (isLocked.value) return
  useCustomDate.value = false
  selectedStartDate.value = win.start_date
  selectedEndDate.value = win.end_date
}

function computeDaysInclusive(startStr: string, endStr: string): number | null {
  if (!startStr || !endStr) return null
  const s = new Date(`${startStr}T00:00:00`)
  const e = new Date(`${endStr}T00:00:00`)
  if (Number.isNaN(s.getTime()) || Number.isNaN(e.getTime())) return null
  const diff = Math.round((e.getTime() - s.getTime()) / (1000 * 60 * 60 * 24)) + 1
  if (diff < 1 || diff > 14) return null
  return diff
}

function getWindowDayCells(
  win: DateWindowOption,
): Array<{ key: string; isRainy: boolean; score: number; label: string; tooltip: string }> {
  const buildCell = (key: string, dateStr: string, isRainy: boolean, score: number) => {
    const label = isRainy ? '雨' : score >= 80 ? '晴' : score >= 60 ? '阴' : '差'
    const stateText = isRainy ? '预计有雨' : score >= 80 ? '晴好适宜' : score >= 60 ? '多云一般' : '天气欠佳'
    const dateLabel = dateStr ? formatShortMd(dateStr) : ''
    const tooltip = dateLabel ? `${dateLabel} ${stateText}（${Math.round(score)}分）` : `${stateText}（${Math.round(score)}分）`
    return { key, isRainy, score, label, tooltip }
  }
  if (win.weather_days && win.weather_days.length > 0) {
    return win.weather_days.map((d: WeatherDay, idx: number) =>
      buildCell(d.date || `d-${idx}`, d.date || '', d.is_rainy, d.suitability_score),
    )
  }
  const daysCount = computeDaysInclusive(win.start_date, win.end_date) ?? 3
  return Array.from({ length: Math.min(7, Math.max(1, daysCount)) }, (_, idx) =>
    buildCell(`fallback-${idx}`, '', idx < win.rainy_days, win.score),
  )
}

function getCellToneStyle(score: number, isRainy: boolean): Record<string, string> {
  if (isRainy) {
    return { backgroundColor: '#DCE7EE', borderColor: '#4F7FA8' }
  }
  if (score >= 80) {
    return { backgroundColor: '#DFE9D5', borderColor: '#5A7A3A' }
  }
  if (score >= 60) {
    return { backgroundColor: '#F3E7CC', borderColor: '#C58A1E' }
  }
  return { backgroundColor: '#F6DDD6', borderColor: '#B8321F' }
}

function getConfidenceLabel(confidence: WeatherConfidence): string {
  if (confidence === 'climate_only') return '仅气候参考'
  if (confidence === 'medium') return '远期气象参考'
  return '精准气象预报'
}

function formatShortMd(dateStr: string): string {
  if (!dateStr) return ''
  const parts = dateStr.split('-')
  if (parts.length !== 3) return dateStr
  return `${Number(parts[1])}/${Number(parts[2])}`
}

function handleConfirm(): void {
  if (isLocked.value) return
  submitting.value = true
  stamped.value = true

  const startDate = useCustomDate.value ? customStartDate.value.trim() : selectedStartDate.value.trim()
  const endDate = useCustomDate.value ? customEndDate.value.trim() : selectedEndDate.value.trim()
  const computedDays = computeDaysInclusive(startDate, endDate)

  const req: ResumeStreamRequest = {
    action: 'confirm',
  }
  if (selectedDestination.value.trim()) {
    req.destination = selectedDestination.value.trim()
  }
  if (startDate) {
    req.start_date = startDate
  }
  if (computedDays !== null) {
    req.days = computedDays
  }
  if (originCity.value.trim()) {
    req.origin_city = originCity.value.trim()
  }

  const destLabel = req.destination || '目的地已定'
  const datePart = startDate && endDate ? `${formatShortMd(startDate)}–${formatShortMd(endDate)}` : startDate
  const originPart = req.origin_city ? ` · 自${req.origin_city}出发` : ''
  const summaryText = `已确认 · ${destLabel}${datePart ? ` · ${datePart}` : ''}${originPart}`

  emit('submit', req, {
    saveOriginPref: saveOriginToPrefs.value,
    summaryText,
  })
}

function handleRevise(): void {
  if (isLocked.value) return
  const msg = reviseMessage.value.trim()
  if (!msg) return
  submitting.value = true
  emit('submit', {
    action: 'revise',
    message: msg,
  })
}
</script>

<template>
  <PaperCard variant="ticket" padding="md" elevated aria-label="目的地与出行日期确认">
    <!-- 票据标题区 -->
    <div class="mb-4 flex items-start justify-between gap-3">
      <div class="space-y-1">
        <h3 class="font-serif-journal text-[22px] font-semibold leading-tight text-[var(--color-ink-900)]">
          出发前，先确认三件事
        </h3>
        <p class="font-hand-journal text-[13px] text-[var(--color-ink-500)]">
          {{ payload.prompt_message || '择一目的地、选一晴好窗口，再记下出发之城。' }}
        </p>
      </div>
      <Stamp
        v-if="stamped"
        text="已盖章"
        tone="vermilion"
        :rotate="-4"
        animated
      />
    </div>

    <!-- ① 目的地（竖向列表） -->
    <div v-if="payload.destinations.length > 0" class="mb-5 space-y-2">
      <p class="font-serif-journal text-xs font-semibold text-[var(--color-ink-700)]">
        一、目的地择定
      </p>

      <div class="divide-y divide-[var(--color-paper-200)] border-y border-[var(--color-paper-200)]">
        <button
          v-for="opt in payload.destinations"
          :key="opt.city"
          type="button"
          data-testid="hitl1-dest-option"
          :disabled="isLocked"
          class="journal-transition flex w-full cursor-pointer flex-col gap-1.5 py-2.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--color-vermilion-600)] disabled:cursor-not-allowed disabled:opacity-60"
          @click="selectDestination(opt)"
          @mouseenter="expandedCity = opt.city"
          @mouseleave="expandedCity = null"
        >
          <div class="flex items-center justify-between gap-2">
            <div class="flex min-w-0 items-center gap-2">
              <span
                class="h-2 w-2 shrink-0 rounded-full border"
                :class="
                  selectedDestination === opt.city
                    ? 'border-[var(--color-vermilion-600)] bg-[var(--color-vermilion-600)]'
                    : 'border-[var(--color-paper-300)] bg-transparent'
                "
                aria-hidden="true"
              />
              <span
                class="font-serif-journal text-lg font-semibold text-[var(--color-ink-900)]"
                :class="
                  selectedDestination === opt.city
                    ? 'underline decoration-[var(--color-vermilion-600)] decoration-2 underline-offset-4'
                    : ''
                "
              >
                {{ opt.city }}
              </span>
            </div>

            <span
              v-if="opt.estimated_budget_cny"
              class="font-mono-id tabular-nums shrink-0 text-xs text-[var(--color-ink-700)]"
            >
              约 ¥{{ Math.round(opt.estimated_budget_cny) }}
            </span>
          </div>

          <p
            class="pl-4 text-[13px] text-[var(--color-ink-700)]"
            :class="expandedCity === opt.city ? '' : 'truncate'"
          >
            {{ opt.reason }}
          </p>

          <div v-if="opt.highlights.length > 0" class="flex flex-wrap gap-1.5 pl-4">
            <span
              v-for="tag in opt.highlights.slice(0, 3)"
              :key="tag"
              class="rounded-[2px] border border-[var(--color-paper-300)] bg-[var(--color-paper-50)] px-1.5 py-0.5 text-xs text-[var(--color-ink-700)]"
            >
              {{ tag }}
            </span>
          </div>
        </button>
      </div>
    </div>

    <!-- ② 日期：横向日历色带 -->
    <div v-if="activeDateWindows.length > 0" class="mb-5 space-y-2.5">
      <div class="flex items-center justify-between gap-2">
        <p class="font-serif-journal text-xs font-semibold text-[var(--color-ink-700)]">
          二、出行日期窗口
        </p>
        <button
          type="button"
          class="cursor-pointer text-xs text-[var(--color-indigo-700)] underline-offset-2 hover:underline"
          @click="useCustomDate = !useCustomDate"
        >
          {{ useCustomDate ? '返回推荐窗口' : '自选日期' }}
        </button>
      </div>

      <div v-if="!useCustomDate" class="space-y-2">
        <!-- 日期色带图例说明 -->
        <div
          data-testid="hitl1-weather-legend"
          class="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-[var(--color-ink-500)]"
        >
          <span class="inline-flex items-center gap-1">
            <span class="inline-block h-2.5 w-2.5 rounded-[2px] border border-[#5A7A3A] bg-[#DFE9D5]" aria-hidden="true" />
            <span>晴好适宜</span>
          </span>
          <span class="inline-flex items-center gap-1">
            <span class="inline-block h-2.5 w-2.5 rounded-[2px] border border-[#C58A1E] bg-[#F3E7CC]" aria-hidden="true" />
            <span>多云一般</span>
          </span>
          <span class="inline-flex items-center gap-1">
            <span class="rain-hatch inline-block h-2.5 w-2.5 rounded-[2px] border border-[#4F7FA8] bg-[#DCE7EE]" aria-hidden="true" />
            <span>预计有雨</span>
          </span>
          <span class="inline-flex items-center gap-1">
            <span class="inline-block h-2.5 w-2.5 rounded-[2px] border border-[#B8321F] bg-[#F6DDD6]" aria-hidden="true" />
            <span>天气欠佳</span>
          </span>
        </div>

        <label
          v-for="win in activeDateWindows"
          :key="`${selectedDestination}-${win.start_date}-${win.end_date}`"
          class="journal-transition block cursor-pointer rounded-lg border p-3"
          :class="[
            selectedStartDate === win.start_date
              ? 'border-[var(--color-vermilion-600)] bg-[var(--color-vermilion-100)]/35'
              : 'border-[var(--color-paper-300)] bg-[var(--color-paper-50)] hover:bg-[var(--color-paper-100)]',
            win.confidence === 'climate_only' ? 'border-dashed' : 'border-solid',
            win.confidence === 'medium' ? 'opacity-90' : '',
          ]"
        >
          <div class="flex items-center gap-2">
            <input
              v-model="selectedStartDate"
              data-testid="hitl1-window-radio"
              type="radio"
              name="hitl1-date-window"
              :value="win.start_date"
              :disabled="isLocked"
              class="sr-only"
              @change="selectWindow(win)"
            />

            <span class="font-mono-id tabular-nums shrink-0 text-xs font-medium text-[var(--color-ink-900)]">
              {{ formatShortMd(win.start_date) }}–{{ formatShortMd(win.end_date) }}
            </span>

            <!-- 逐日适宜度色带 -->
            <div class="flex flex-1 items-center gap-1">
              <span
                v-for="cell in getWindowDayCells(win)"
                :key="cell.key"
                :title="cell.tooltip"
                class="flex h-5 flex-1 items-center justify-center rounded border text-[11px] leading-none text-[var(--color-ink-700)]"
                :class="cell.isRainy ? 'rain-hatch' : ''"
                :style="getCellToneStyle(cell.score, cell.isRainy)"
              >
                {{ cell.label }}
              </span>
            </div>

            <span
              class="font-mono-id tabular-nums shrink-0 text-xs text-[var(--color-ink-700)]"
            >
              {{ Math.round(win.score) }}分
            </span>
          </div>

          <div class="mt-1.5 flex flex-wrap items-center justify-between gap-2 text-xs">
            <span class="text-[var(--color-ink-500)]">
              {{ win.reason || (win.rainy_days > 0 ? `预计 ${win.rainy_days} 天有雨` : '晴好少雨') }}
            </span>
            <span
              class="rounded-[2px] border px-1.5 py-0.5 text-[11px]"
              :class="
                win.confidence === 'climate_only'
                  ? 'border-dashed border-[var(--color-paper-300)] text-[var(--color-ink-500)]'
                  : win.confidence === 'medium'
                    ? 'border-[var(--color-ochre-500)] text-[var(--color-ink-700)]'
                    : 'border-[var(--color-moss-600)] text-[var(--color-moss-600)]'
              "
            >
              {{ getConfidenceLabel(win.confidence) }}
            </span>
          </div>
        </label>
      </div>

      <!-- 自定义日期输入 -->
      <div v-else class="grid grid-cols-2 gap-3 rounded-[4px] border border-[var(--color-paper-300)] bg-[var(--color-paper-100)] p-3">
        <div class="space-y-1">
          <label for="hitl1-custom-start" class="block text-xs text-[var(--color-ink-700)]">
            出发日期
          </label>
          <input
            id="hitl1-custom-start"
            v-model="customStartDate"
            data-testid="hitl1-custom-start-date"
            type="date"
            :disabled="isLocked"
            class="font-mono-id h-9 w-full rounded-md border border-[var(--color-paper-300)] bg-[var(--color-paper-50)] px-2.5 text-xs text-[var(--color-ink-900)] focus:border-[var(--color-vermilion-600)] focus:outline-none"
          />
        </div>
        <div class="space-y-1">
          <label for="hitl1-custom-end" class="block text-xs text-[var(--color-ink-700)]">
            返程日期
          </label>
          <input
            id="hitl1-custom-end"
            v-model="customEndDate"
            data-testid="hitl1-custom-end-date"
            type="date"
            :disabled="isLocked"
            class="font-mono-id h-9 w-full rounded-md border border-[var(--color-paper-300)] bg-[var(--color-paper-50)] px-2.5 text-xs text-[var(--color-ink-900)] focus:border-[var(--color-vermilion-600)] focus:outline-none"
          />
        </div>
      </div>
    </div>

    <!-- ③ 出发城市 -->
    <div class="mb-5 space-y-2">
      <label for="hitl1-origin" class="font-serif-journal block text-xs font-semibold text-[var(--color-ink-700)]">
        三、出发城市
      </label>
      <div class="flex flex-col gap-2 sm:flex-row sm:items-center">
        <input
          id="hitl1-origin"
          v-model="originCity"
          data-testid="hitl1-origin-input"
          type="text"
          :disabled="isLocked"
          placeholder="如：上海、杭州、北京"
          class="lined-input h-8 flex-1 px-1 text-[13px] text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)] disabled:opacity-60"
        />
        <label class="inline-flex cursor-pointer items-center gap-1.5 text-xs text-[var(--color-ink-700)]">
          <input
            v-model="saveOriginToPrefs"
            type="checkbox"
            :disabled="isLocked"
            class="h-3.5 w-3.5 accent-[var(--color-vermilion-600)]"
          />
          <span>记住为我的常用出发地</span>
        </label>
      </div>
    </div>

    <!-- 虚线票据撕口 + 操作区 -->
    <div class="ticket-perforation pt-4">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <InkButton
          variant="text"
          :disabled="isLocked"
          @click="reviseOpen = !reviseOpen"
        >
          我想换个想法…
        </InkButton>

        <InkButton
          variant="primary"
          data-testid="hitl1-confirm-btn"
          :disabled="isLocked"
          @click="handleConfirm"
        >
          盖章确认
        </InkButton>
      </div>

      <Annotation v-if="reviseOpen" tone="info" class="mt-3">
        <form class="flex items-center gap-2 font-sans" @submit.prevent="handleRevise">
          <input
            v-model="reviseMessage"
            data-testid="hitl1-revise-input"
            type="text"
            :disabled="isLocked"
            aria-label="重新沟通目的地或日期"
            placeholder="写下新的想法，如：改去厦门玩 4 天"
            class="lined-input h-8 min-w-0 flex-1 px-1 text-xs text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)]"
          />
          <InkButton
            type="button"
            size="sm"
            data-testid="hitl1-revise-btn"
            :disabled="isLocked || !reviseMessage.trim()"
            @click="handleRevise"
          >
            重拟
          </InkButton>
        </form>
      </Annotation>
    </div>
  </PaperCard>
</template>
