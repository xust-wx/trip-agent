<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { AlertTriangle, CheckCircle2 } from 'lucide-vue-next'
import type {
  ConflictMediationPayload,
  ConflictResolutionOption,
  ResumeStreamRequest,
} from '../types/api'
import Annotation from './ui/Annotation.vue'
import InkButton from './ui/InkButton.vue'
import PaperCard from './ui/PaperCard.vue'
import Stamp from './ui/Stamp.vue'

const props = withDefaults(
  defineProps<{
    payload: ConflictMediationPayload
    disabled?: boolean
  }>(),
  {
    disabled: false,
  },
)

const emit = defineEmits<{
  (e: 'submit', payload: ResumeStreamRequest): void
}>()

const selectedOptionId = ref<string>('')
const submitting = ref<boolean>(false)
const stamped = ref<boolean>(false)

const isLocked = computed<boolean>(() => props.disabled || submitting.value)

const actionableOptions = computed<ConflictResolutionOption[]>(() =>
  (props.payload.options ?? []).filter((opt) => opt.patch?.kind !== 'keep_as_is'),
)

const keepAsIsOption = computed<ConflictResolutionOption | null>(
  () => (props.payload.options ?? []).find((opt) => opt.patch?.kind === 'keep_as_is') ?? null,
)

watch(
  () => props.payload,
  (next) => {
    submitting.value = false
    stamped.value = false
    const opts = next.options ?? []
    const preferred =
      opts.find((opt) => opt.recommended && opt.patch?.kind !== 'keep_as_is') ??
      opts.find((opt) => opt.patch?.kind !== 'keep_as_is') ??
      opts[0]
    selectedOptionId.value = preferred?.option_id ?? ''
  },
  { immediate: true },
)

const selectedOption = computed<ConflictResolutionOption | null>(
  () => (props.payload.options ?? []).find((opt) => opt.option_id === selectedOptionId.value) ?? null,
)

function selectOption(optionId: string): void {
  if (isLocked.value) return
  selectedOptionId.value = optionId
}

function handleApplySelected(): void {
  if (isLocked.value || !selectedOption.value) return
  submitting.value = true
  stamped.value = true
  if (selectedOption.value.patch?.kind === 'keep_as_is') {
    emit('submit', {
      action: 'keep_as_is',
      option_id: selectedOption.value.option_id,
    })
    return
  }
  emit('submit', {
    action: 'select_option',
    option_id: selectedOption.value.option_id,
  })
}

function handleKeepAsIs(): void {
  if (isLocked.value) return
  submitting.value = true
  stamped.value = true
  emit('submit', {
    action: 'keep_as_is',
    option_id: keepAsIsOption.value?.option_id ?? 'opt_keep',
  })
}
</script>

<template>
  <PaperCard variant="ticket" padding="lg" class="relative" data-testid="conflict-mediation-card">
    <Stamp v-if="stamped" text="已决断" class="pointer-events-none absolute top-4 right-5 opacity-80" />

    <header class="mb-4 flex items-start justify-between gap-3 border-b border-dashed border-[var(--color-paper-300)] pb-3">
      <div class="space-y-1">
        <div class="flex items-center gap-2">
          <AlertTriangle class="h-4 w-4 text-[var(--color-vermilion-600)]" :stroke-width="1.5" aria-hidden="true" />
          <h3 class="font-serif-journal text-base font-semibold text-[var(--color-ink-900)]">
            行程冲突协商与取舍建议
          </h3>
        </div>
        <p data-testid="conflict-summary" class="text-xs leading-relaxed text-[var(--color-ink-700)]">
          {{ payload.conflict_summary }}
        </p>
      </div>
    </header>

    <Annotation v-if="payload.violations.length > 0" tone="warn" class="mb-4">
      <ul class="space-y-1 text-xs">
        <li
          v-for="(v, idx) in payload.violations.slice(0, 4)"
          :key="`${v.code}-${idx}`"
          class="leading-relaxed"
        >
          <span class="font-mono-id font-medium text-[var(--color-ink-900)]">
            {{ v.poi_name || (v.day_index ? `第 ${v.day_index} 天` : '硬约束') }}：
          </span>
          <span>{{ v.message }}</span>
        </li>
      </ul>
    </Annotation>

    <div class="mb-4 space-y-2" role="radiogroup" aria-label="冲突调解方案列表">
      <div
        v-for="opt in actionableOptions"
        :key="opt.option_id"
        role="radio"
        :aria-checked="selectedOptionId === opt.option_id"
        :aria-disabled="isLocked"
        tabindex="0"
        data-testid="conflict-option-item"
        class="journal-transition cursor-pointer rounded-[4px] border p-3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
        :class="
          selectedOptionId === opt.option_id
            ? 'border-[var(--color-vermilion-600)] bg-[var(--color-vermilion-100)]/30'
            : 'border-[var(--color-paper-300)] bg-[var(--color-paper-50)] hover:bg-[var(--color-paper-100)]'
        "
        @click="selectOption(opt.option_id)"
        @keydown.enter.space.prevent="selectOption(opt.option_id)"
      >
        <div class="flex items-start justify-between gap-2">
          <div class="flex items-center gap-2">
            <CheckCircle2
              class="h-4 w-4 shrink-0"
              :class="
                selectedOptionId === opt.option_id
                  ? 'text-[var(--color-vermilion-600)]'
                  : 'text-[var(--color-ink-300)]'
              "
              :stroke-width="1.5"
              aria-hidden="true"
            />
            <span class="font-serif-journal text-sm font-semibold text-[var(--color-ink-900)]">
              {{ opt.title }}
            </span>
          </div>
          <span
            v-if="opt.recommended"
            class="shrink-0 rounded-[2px] border border-[var(--color-vermilion-600)] bg-[var(--color-paper-50)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--color-vermilion-600)]"
          >
            推荐
          </span>
        </div>

        <p class="mt-1 pl-6 text-xs leading-relaxed text-[var(--color-ink-700)]">
          {{ opt.description }}
        </p>

        <p
          v-if="opt.impact_summary"
          class="font-hand-journal mt-1 pl-6 text-xs text-[var(--color-ink-500)]"
        >
          调整影响：{{ opt.impact_summary }}
        </p>
      </div>
    </div>

    <div class="flex flex-wrap items-center justify-end gap-2 border-t border-dashed border-[var(--color-paper-300)] pt-3">
      <InkButton
        variant="ghost"
        size="sm"
        data-testid="conflict-keep-btn"
        :disabled="isLocked"
        @click="handleKeepAsIs"
      >
        保留当前安排继续生成
      </InkButton>
      <InkButton
        variant="primary"
        size="sm"
        data-testid="conflict-apply-btn"
        :disabled="isLocked || !selectedOption"
        @click="handleApplySelected"
      >
        采纳该方案并重算
      </InkButton>
    </div>
  </PaperCard>
</template>
