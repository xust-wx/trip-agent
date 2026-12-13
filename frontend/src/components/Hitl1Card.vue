<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  Calendar,
  Check,
  CloudRain,
  Compass,
  Info,
  MapPin,
  RefreshCw,
  Sun,
} from 'lucide-vue-next'
import type {
  DateWindowOption,
  DestinationOption,
  HITL1Payload,
  ResumeStreamRequest,
  WeatherConfidence,
} from '../types/api'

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
  (e: 'submit', payload: ResumeStreamRequest): void
}>()

const selectedDestination = ref<string>('')
const selectedStartDate = ref<string>('')
const selectedDaysInput = ref<string | number>('')
const originCity = ref<string>('')
const reviseMessage = ref<string>('')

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
    const existsInFallback = fallbackWindows.some(
      (w) => w.start_date === opt.best_window!.start_date && w.end_date === opt.best_window!.end_date,
    )
    if (!existsInFallback) {
      return [opt.best_window]
    }
  }
  return fallbackWindows
})

watch(
  () => props.payload,
  (next) => {
    const firstOpt = next.destinations?.[0]
    selectedDestination.value = firstOpt?.city ?? ''
    selectedStartDate.value =
      firstOpt?.date_windows?.[0]?.start_date ??
      next.date_windows?.[0]?.start_date ??
      firstOpt?.best_window?.start_date ??
      ''
    selectedDaysInput.value = ''
    originCity.value = next.suggested_origin_city ?? ''
    reviseMessage.value = ''
  },
  { immediate: true },
)

function selectDestination(opt: DestinationOption): void {
  if (props.disabled) return
  selectedDestination.value = opt.city
  const preferredStart =
    opt.date_windows?.[0]?.start_date ??
    (props.payload.destinations.length > 1 ? opt.best_window?.start_date : undefined)
  if (preferredStart) {
    selectedStartDate.value = preferredStart
  }
}

function getConfidenceMeta(confidence: WeatherConfidence): {
  label: string
  badgeClass: string
} {
  if (confidence === 'medium') {
    return {
      label: '远期气象参考',
      badgeClass: 'border-[#FDE68A] bg-[#FEF3C7] text-[#92400E]',
    }
  }
  if (confidence === 'climate_only') {
    return {
      label: '气候特征参考',
      badgeClass: 'border-[#CBD5E1] bg-[#F1F5F9] text-[#334155]',
    }
  }
  return {
    label: '精准气象预报',
    badgeClass: 'border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]',
  }
}

function handleConfirm(): void {
  if (props.disabled) return
  const req: ResumeStreamRequest = {
    action: 'confirm',
  }
  if (selectedDestination.value.trim()) {
    req.destination = selectedDestination.value.trim()
  }
  if (selectedStartDate.value.trim()) {
    req.start_date = selectedStartDate.value.trim()
  }
  const parsedDays = Number.parseInt(String(selectedDaysInput.value ?? '').trim(), 10)
  if (Number.isFinite(parsedDays) && parsedDays >= 1 && parsedDays <= 14) {
    req.days = parsedDays
  }
  if (originCity.value.trim()) {
    req.origin_city = originCity.value.trim()
  }
  emit('submit', req)
}

function handleRevise(): void {
  if (props.disabled) return
  const msg = reviseMessage.value.trim()
  if (!msg) return
  emit('submit', {
    action: 'revise',
    message: msg,
  })
}
</script>

<template>
  <section
    class="rounded-xl border border-[#99F6E4] bg-white p-4 shadow-xs"
    aria-label="目的地与出行日期确认"
  >
    <div class="mb-3 flex items-start gap-2.5">
      <span
        class="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-[#F0FDFA] text-[#0F766E]"
      >
        <Compass class="h-4 w-4" aria-hidden="true" />
      </span>
      <div class="min-w-0">
        <h3 class="text-sm font-semibold text-[#0F172A]">确认目的地与出行窗口</h3>
        <p class="mt-0.5 text-xs leading-relaxed text-[#475569]">
          {{ payload.prompt_message || '请确认推荐目的地、出行日期窗口与出发城市。' }}
        </p>
      </div>
    </div>

    <!-- 目的地候选（入口 B 多城对比 / 入口 A 单城摘要） -->
    <div v-if="payload.destinations.length > 0" class="mb-4 space-y-2">
      <p class="text-xs font-semibold text-[#334155]">
        {{ payload.destinations.length > 1 ? '推荐目的地候选' : '目标目的地' }}
      </p>

      <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <button
          v-for="opt in payload.destinations"
          :key="opt.city"
          type="button"
          data-testid="hitl1-dest-option"
          :disabled="disabled"
          class="flex cursor-pointer flex-col gap-1.5 rounded-xl border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E] disabled:cursor-not-allowed disabled:opacity-60"
          :class="
            selectedDestination === opt.city
              ? 'border-[#0F766E] bg-[#F0FDFA]'
              : 'border-[#E2E8F0] bg-[#F8FAFC] hover:border-[#CBD5E1] hover:bg-white'
          "
          @click="selectDestination(opt)"
        >
          <div class="flex items-center justify-between gap-2">
            <span class="inline-flex items-center gap-1.5 text-sm font-semibold text-[#0F172A]">
              <MapPin class="h-3.5 w-3.5 text-[#0F766E]" aria-hidden="true" />
              <span>{{ opt.city }}</span>
            </span>

            <span
              v-if="opt.estimated_budget_cny"
              class="tabular-nums rounded-full bg-white px-2 py-0.5 text-[11px] font-medium text-[#475569] ring-1 ring-[#E2E8F0]"
            >
              约 ¥{{ Math.round(opt.estimated_budget_cny) }}
            </span>
          </div>

          <p class="text-xs leading-relaxed text-[#475569]">{{ opt.reason }}</p>

          <div v-if="opt.highlights.length > 0" class="flex flex-wrap gap-1">
            <span
              v-for="tag in opt.highlights"
              :key="tag"
              class="rounded-md bg-white px-1.5 py-0.5 text-[11px] text-[#334155] ring-1 ring-[#E2E8F0]"
            >
              {{ tag }}
            </span>
          </div>

          <div
            v-if="opt.best_window"
            class="mt-1 flex flex-wrap items-center justify-between gap-1.5 border-t border-[#E2E8F0]/80 pt-1.5 text-[11px]"
          >
            <span class="tabular-nums text-[#334155]">
              推荐 {{ opt.best_window.start_date }} ~ {{ opt.best_window.end_date }}
            </span>
            <span
              class="rounded-full border px-1.5 py-0.5 font-medium"
              :class="getConfidenceMeta(opt.best_window.confidence).badgeClass"
            >
              {{ getConfidenceMeta(opt.best_window.confidence).label }}
            </span>
          </div>
        </button>
      </div>
    </div>

    <!-- 日期窗口单选（多城切换时自动联动当前城市的窗口列表） -->
    <div v-if="activeDateWindows.length > 0" class="mb-4 space-y-2">
      <p class="text-xs font-semibold text-[#334155]">
        {{
          selectedDestination && payload.destinations.length > 1
            ? `${selectedDestination} · 出行日期窗口`
            : '出行日期窗口'
        }}
      </p>

      <div class="space-y-2">
        <label
          v-for="win in activeDateWindows"
          :key="`${selectedDestination}-${win.start_date}-${win.end_date}`"
          class="flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 transition-colors"
          :class="
            selectedStartDate === win.start_date
              ? 'border-[#0F766E] bg-[#F0FDFA]'
              : 'border-[#E2E8F0] bg-white hover:bg-[#F8FAFC]'
          "
        >
          <input
            v-model="selectedStartDate"
            data-testid="hitl1-window-radio"
            type="radio"
            name="hitl1-date-window"
            :value="win.start_date"
            :disabled="disabled"
            class="mt-1 h-4 w-4 cursor-pointer accent-[#0F766E] focus-visible:ring-2 focus-visible:ring-[#0F766E] disabled:cursor-not-allowed"
          />

          <div class="min-w-0 flex-1 space-y-1">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="inline-flex items-center gap-1.5 text-xs font-semibold text-[#0F172A]">
                <Calendar class="h-3.5 w-3.5 text-[#0F766E]" aria-hidden="true" />
                <span class="tabular-nums">{{ win.start_date }} ~ {{ win.end_date }}</span>
              </span>

              <div class="flex flex-wrap items-center gap-1.5">
                <span
                  class="tabular-nums rounded-full bg-[#F0FDFA] px-2 py-0.5 text-[11px] font-semibold text-[#115E59]"
                >
                  适宜度 {{ Math.round(win.score) }} 分
                </span>

                <span
                  class="rounded-full border px-2 py-0.5 text-[11px] font-medium"
                  :class="getConfidenceMeta(win.confidence).badgeClass"
                >
                  {{ getConfidenceMeta(win.confidence).label }}
                </span>
              </div>
            </div>

            <div class="flex flex-wrap items-center gap-2 text-[11px] text-[#475569]">
              <span class="inline-flex items-center gap-1 tabular-nums">
                <CloudRain v-if="win.rainy_days > 0" class="h-3 w-3 text-[#2563EB]" aria-hidden="true" />
                <Sun v-else class="h-3 w-3 text-[#D97706]" aria-hidden="true" />
                <span>{{ win.rainy_days > 0 ? `预计 ${win.rainy_days} 天有雨` : '无明显降雨' }}</span>
              </span>
              <span v-if="win.reason">{{ win.reason }}</span>
            </div>
          </div>
        </label>
      </div>
    </div>

    <!-- 游玩天数与出发城市 -->
    <div class="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
      <div>
        <label for="hitl1-days" class="mb-1 flex items-center gap-1.5 text-xs font-semibold text-[#334155]">
          <Calendar class="h-3.5 w-3.5 text-[#0F766E]" aria-hidden="true" />
          <span>游玩天数（1-14天）</span>
        </label>
        <input
          id="hitl1-days"
          v-model="selectedDaysInput"
          data-testid="hitl1-days-input"
          type="number"
          min="1"
          max="14"
          :disabled="disabled"
          placeholder="默认按窗口"
          class="tabular-nums w-full rounded-lg border border-[#CBD5E1] bg-white px-3 py-2 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus-visible:border-[#0F766E] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]/30 disabled:cursor-not-allowed disabled:bg-[#F1F5F9]"
        />
      </div>

      <div class="sm:col-span-2">
        <label for="hitl1-origin" class="mb-1 flex items-center gap-1.5 text-xs font-semibold text-[#334155]">
          <Info class="h-3.5 w-3.5 text-[#475569]" aria-hidden="true" />
          <span>出发城市（可选，用于计算高铁/航班接驳建议）</span>
        </label>
        <input
          id="hitl1-origin"
          v-model="originCity"
          data-testid="hitl1-origin-input"
          type="text"
          :disabled="disabled"
          placeholder="如：上海、杭州、北京"
          class="w-full rounded-lg border border-[#CBD5E1] bg-white px-3 py-2 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus-visible:border-[#0F766E] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]/30 disabled:cursor-not-allowed disabled:bg-[#F1F5F9]"
        />
      </div>
    </div>

    <!-- 确认按钮 -->
    <div class="flex flex-wrap items-center justify-end gap-2 border-b border-[#E2E8F0] pb-3">
      <button
        type="button"
        data-testid="hitl1-confirm-btn"
        :disabled="disabled"
        class="inline-flex cursor-pointer items-center gap-1.5 rounded-lg bg-[#0F766E] px-4 py-2 text-xs font-semibold text-white transition-colors hover:bg-[#115E59] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E] focus-visible:ring-offset-1 disabled:cursor-not-allowed disabled:opacity-50"
        @click="handleConfirm"
      >
        <Check class="h-3.5 w-3.5" aria-hidden="true" />
        <span>确认行程参数并继续</span>
      </button>
    </div>

    <!-- 自然语言重新沟通栏 -->
    <form class="mt-3 flex items-center gap-2" @submit.prevent="handleRevise">
      <input
        v-model="reviseMessage"
        data-testid="hitl1-revise-input"
        type="text"
        :disabled="disabled"
        aria-label="自然语言重新沟通目的地或日期"
        placeholder="不满意当前推荐？输入新要求（如：改去厦门玩 4 天、下个月中旬出发）"
        class="min-w-0 flex-1 rounded-lg border border-[#CBD5E1] bg-[#F8FAFC] px-3 py-1.5 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus-visible:border-[#0F766E] focus-visible:bg-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]/30 disabled:cursor-not-allowed disabled:opacity-60"
      />
      <button
        type="button"
        data-testid="hitl1-revise-btn"
        :disabled="disabled || !reviseMessage.trim()"
        class="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-lg border border-[#CBD5E1] bg-white px-3 py-1.5 text-xs font-medium text-[#0F172A] transition-colors hover:bg-[#F1F5F9] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E] disabled:cursor-not-allowed disabled:opacity-50"
        @click="handleRevise"
      >
        <RefreshCw class="h-3.5 w-3.5 text-[#475569]" aria-hidden="true" />
        <span>重新沟通</span>
      </button>
    </form>
  </section>
</template>
