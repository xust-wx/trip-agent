<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  Check,
  CloudRain,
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
      badgeClass: 'border-[var(--semantic-warn-border)] bg-[var(--semantic-warn-bg)] text-[var(--semantic-warn)]',
    }
  }
  if (confidence === 'climate_only') {
    return {
      label: '气候特征参考',
      badgeClass: 'border-[var(--border-hairline)] bg-[var(--bg-raised)] text-[var(--ink-secondary)]',
    }
  }
  return {
    label: '精准气象预报',
    badgeClass: 'border-[var(--semantic-positive-border)] bg-[var(--semantic-positive-bg)] text-[var(--semantic-positive)]',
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
    class="rounded-[12px] border border-[var(--border-hairline)] border-t-2 border-t-[var(--accent)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-subtle)]"
    aria-label="目的地与出行日期确认"
  >
    <div class="mb-4 space-y-1">
      <p class="font-mono-num text-xs text-[var(--accent)]">阶段一 · 参数确认</p>
      <h3 class="text-[15px] font-semibold text-[var(--ink-primary)]">确认目的地与出行窗口</h3>
      <p class="text-[13px] leading-[1.6] text-[var(--ink-secondary)]">
        {{ payload.prompt_message || '请确认推荐目的地、出行日期窗口与出发城市。' }}
      </p>
    </div>

    <!-- 目的地候选（入口 B 多城对比 / 入口 A 单城摘要） -->
    <div v-if="payload.destinations.length > 0" class="mb-4 space-y-2">
      <p class="text-xs font-medium text-[var(--ink-secondary)]">
        {{ payload.destinations.length > 1 ? '推荐目的地候选' : '目标目的地' }}
      </p>

      <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <button
          v-for="opt in payload.destinations"
          :key="opt.city"
          type="button"
          data-testid="hitl1-dest-option"
          :disabled="disabled"
          class="ui-transition flex cursor-pointer flex-col gap-2 rounded-[8px] border p-3 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] disabled:cursor-not-allowed disabled:opacity-60"
          :class="
            selectedDestination === opt.city
              ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
              : 'border-[var(--border-hairline)] bg-[var(--bg-subtle)] hover:border-[var(--border-strong)] hover:bg-[var(--bg-surface)]'
          "
          @click="selectDestination(opt)"
        >
          <div class="flex items-center justify-between gap-2">
            <span class="text-sm font-semibold text-[var(--ink-primary)]">
              {{ opt.city }}
            </span>

            <span
              v-if="opt.estimated_budget_cny"
              class="font-mono-num tabular-nums text-xs text-[var(--ink-secondary)]"
            >
              约 ¥{{ Math.round(opt.estimated_budget_cny) }}
            </span>
          </div>

          <p class="text-[13px] leading-[1.6] text-[var(--ink-secondary)]">{{ opt.reason }}</p>

          <div v-if="opt.highlights.length > 0" class="flex flex-wrap gap-1.5">
            <span
              v-for="tag in opt.highlights"
              :key="tag"
              class="rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 py-0.5 text-xs text-[var(--ink-secondary)]"
            >
              {{ tag }}
            </span>
          </div>

          <div
            v-if="opt.best_window"
            class="mt-auto flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-hairline)] pt-2 text-xs"
          >
            <span class="font-mono-num tabular-nums text-[var(--ink-secondary)]">
              {{ opt.best_window.start_date }} – {{ opt.best_window.end_date }}
            </span>
            <span
              class="rounded-[4px] border px-1.5 py-0.5 text-xs font-medium"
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
      <p class="text-xs font-medium text-[var(--ink-secondary)]">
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
          class="ui-transition flex cursor-pointer items-start gap-3 rounded-[8px] border p-3"
          :class="
            selectedStartDate === win.start_date
              ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
              : 'border-[var(--border-hairline)] bg-[var(--bg-surface)] hover:border-[var(--border-strong)]'
          "
        >
          <input
            v-model="selectedStartDate"
            data-testid="hitl1-window-radio"
            type="radio"
            name="hitl1-date-window"
            :value="win.start_date"
            :disabled="disabled"
            class="mt-1 h-4 w-4 cursor-pointer accent-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] disabled:cursor-not-allowed"
          />

          <div class="min-w-0 flex-1 space-y-1">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="font-mono-num tabular-nums text-[13px] font-medium text-[var(--ink-primary)]">
                {{ win.start_date }} – {{ win.end_date }}
              </span>

              <div class="flex flex-wrap items-center gap-2">
                <span class="font-mono-num tabular-nums text-xs font-medium text-[var(--accent)]">
                  适宜度 {{ Math.round(win.score) }} 分
                </span>

                <span
                  class="rounded-[4px] border px-2 py-0.5 text-xs font-medium"
                  :class="getConfidenceMeta(win.confidence).badgeClass"
                >
                  {{ getConfidenceMeta(win.confidence).label }}
                </span>
              </div>
            </div>

            <div class="flex flex-wrap items-center gap-2 text-xs text-[var(--ink-secondary)]">
              <span class="inline-flex items-center gap-1 tabular-nums">
                <CloudRain
                  v-if="win.rainy_days > 0"
                  class="h-3.5 w-3.5 text-[var(--ink-muted)]"
                  :stroke-width="1.5"
                  aria-hidden="true"
                />
                <Sun
                  v-else
                  class="h-3.5 w-3.5 text-[var(--ink-muted)]"
                  :stroke-width="1.5"
                  aria-hidden="true"
                />
                <span>{{ win.rainy_days > 0 ? `预计 ${win.rainy_days} 天有雨` : '无明显降雨' }}</span>
              </span>
              <span v-if="win.reason" class="text-[var(--ink-muted)]">· {{ win.reason }}</span>
            </div>
          </div>
        </label>
      </div>
    </div>

    <!-- 游玩天数与出发城市 -->
    <div class="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
      <div class="space-y-1">
        <label for="hitl1-days" class="block text-xs font-medium text-[var(--ink-secondary)]">
          游玩天数（1–14 天）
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
          class="ui-transition font-mono-num tabular-nums h-9 w-full rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-[13px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus-visible:border-[var(--accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]/20 disabled:cursor-not-allowed disabled:bg-[var(--bg-raised)]"
        />
      </div>

      <div class="space-y-1 sm:col-span-2">
        <label for="hitl1-origin" class="block text-xs font-medium text-[var(--ink-secondary)]">
          出发城市（可选，用于计算高铁或航班接驳）
        </label>
        <input
          id="hitl1-origin"
          v-model="originCity"
          data-testid="hitl1-origin-input"
          type="text"
          :disabled="disabled"
          placeholder="如：上海、杭州、北京"
          class="ui-transition h-9 w-full rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-[13px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus-visible:border-[var(--accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]/20 disabled:cursor-not-allowed disabled:bg-[var(--bg-raised)]"
        />
      </div>
    </div>

    <!-- 确认按钮 -->
    <div class="flex flex-wrap items-center justify-end gap-2 border-b border-[var(--border-hairline)] pb-4">
      <button
        type="button"
        data-testid="hitl1-confirm-btn"
        :disabled="disabled"
        class="ui-transition ui-press inline-flex h-9 cursor-pointer items-center gap-2 rounded-[8px] bg-[var(--accent)] px-4 text-[13px] font-medium text-white hover:bg-[var(--accent-hover)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
        @click="handleConfirm"
      >
        <Check class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
        <span>确认行程参数并继续</span>
      </button>
    </div>

    <!-- 自然语言重新沟通栏 -->
    <form class="mt-4 flex items-center gap-2" @submit.prevent="handleRevise">
      <input
        v-model="reviseMessage"
        data-testid="hitl1-revise-input"
        type="text"
        :disabled="disabled"
        aria-label="自然语言重新沟通目的地或日期"
        placeholder="需要调整方案？输入新要求（如：改去厦门玩 4 天）"
        class="ui-transition h-9 min-w-0 flex-1 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-subtle)] px-3 text-[13px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus-visible:border-[var(--accent)] focus-visible:bg-[var(--bg-surface)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]/20 disabled:cursor-not-allowed disabled:opacity-60"
      />
      <button
        type="button"
        data-testid="hitl1-revise-btn"
        :disabled="disabled || !reviseMessage.trim()"
        class="ui-transition ui-press inline-flex h-9 shrink-0 cursor-pointer items-center gap-1.5 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-[13px] font-medium text-[var(--ink-primary)] hover:bg-[var(--bg-raised)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] disabled:cursor-not-allowed disabled:opacity-50"
        @click="handleRevise"
      >
        <RefreshCw class="h-4 w-4 text-[var(--ink-muted)]" :stroke-width="1.5" aria-hidden="true" />
        <span>重新沟通</span>
      </button>
    </form>
  </section>
</template>
