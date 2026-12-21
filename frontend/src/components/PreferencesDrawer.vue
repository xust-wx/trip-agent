<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type {
  BudgetScope,
  PaceMode,
  TransportMode,
  UserPreferences,
  UserPreferencesUpdate,
} from '../types/api'
import Annotation from './ui/Annotation.vue'
import Chip from './ui/Chip.vue'
import Drawer from './ui/Drawer.vue'
import InkButton from './ui/InkButton.vue'
import PaperCard from './ui/PaperCard.vue'
import SegmentedControl, { type SegmentedOption } from './ui/SegmentedControl.vue'
import Stamp from './ui/Stamp.vue'

const props = withDefaults(
  defineProps<{
    open: boolean
    preferences: UserPreferences | null
    saving?: boolean
    error?: string | null
  }>(),
  {
    saving: false,
    error: null,
  },
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'save', payload: UserPreferencesUpdate): void
  (e: 'reset'): void
}>()

const originCity = ref<string>('')
const travelers = ref<string>('')
const pace = ref<PaceMode | null>(null)
const transportMode = ref<TransportMode | null>(null)
const budgetCny = ref<string | number>('')
const budgetScope = ref<BudgetScope>('total')
const dietaryTags = ref<string[]>([])
const dietaryDraft = ref<string>('')
const interestTags = ref<string[]>([])
const interestDraft = ref<string>('')
const avoidTags = ref<string[]>([])
const avoidDraft = ref<string>('')
const validationError = ref<string | null>(null)
const savedStampVisible = ref<boolean>(false)
const confirmClearAll = ref<boolean>(false)

const displayError = computed<string | null>(() => validationError.value || props.error)

const PACE_OPTIONS: ReadonlyArray<SegmentedOption<PaceMode>> = [
  { value: 'relaxed', label: '从容', testId: 'pref-pace-relaxed' },
  { value: 'balanced', label: '均衡', testId: 'pref-pace-balanced' },
  { value: 'intensive', label: '紧凑', testId: 'pref-pace-intensive' },
]

const TRANSPORT_OPTIONS: ReadonlyArray<SegmentedOption<TransportMode>> = [
  { value: 'driving', label: '驾车', testId: 'pref-transport-driving' },
  { value: 'transit', label: '公共交通', testId: 'pref-transport-transit' },
  { value: 'walking', label: '步行', testId: 'pref-transport-walking' },
]

const BUDGET_SCOPE_OPTIONS: ReadonlyArray<SegmentedOption<BudgetScope>> = [
  { value: 'total', label: '总预算', testId: 'pref-budget-scope-total' },
  { value: 'per_person', label: '人均', testId: 'pref-budget-scope-per_person' },
]

function syncFromPreferences(prefs: UserPreferences | null): void {
  originCity.value = prefs?.origin_city ?? ''
  travelers.value = prefs?.travelers ?? ''
  pace.value = prefs?.pace ?? null
  transportMode.value = prefs?.transport_mode ?? null
  budgetCny.value = prefs?.budget_cny != null ? String(prefs.budget_cny) : ''
  budgetScope.value = prefs?.budget_scope ?? 'total'
  dietaryTags.value = [...(prefs?.dietary_restrictions ?? [])]
  interestTags.value = [...(prefs?.preferences ?? [])]
  avoidTags.value = [...(prefs?.avoid ?? [])]
  dietaryDraft.value = ''
  interestDraft.value = ''
  avoidDraft.value = ''
  validationError.value = null
}

watch(budgetCny, () => {
  if (validationError.value) {
    validationError.value = null
  }
})

watch(
  () => [props.open, props.preferences] as const,
  ([isOpen, prefs]) => {
    if (isOpen || prefs) {
      syncFromPreferences(prefs)
    }
    if (!isOpen) {
      confirmClearAll.value = false
      savedStampVisible.value = false
    }
  },
  { immediate: true },
)

watch(
  () => props.saving,
  (isSaving, wasSaving) => {
    if (wasSaving && !isSaving && !props.error && props.open) {
      savedStampVisible.value = true
      setTimeout(() => {
        savedStampVisible.value = false
      }, 1800)
    }
  },
)

function parseAndMergeTags(existing: string[], draft: string): string[] {
  const seen = new Set<string>(existing)
  for (const part of draft.split(/[,，、]/)) {
    const clean = part.trim()
    if (clean) seen.add(clean)
  }
  return Array.from(seen)
}

function commitDraft(listRef: 'dietary' | 'interest' | 'avoid'): void {
  if (listRef === 'dietary') {
    dietaryTags.value = parseAndMergeTags(dietaryTags.value, dietaryDraft.value)
    dietaryDraft.value = ''
  } else if (listRef === 'interest') {
    interestTags.value = parseAndMergeTags(interestTags.value, interestDraft.value)
    interestDraft.value = ''
  } else {
    avoidTags.value = parseAndMergeTags(avoidTags.value, avoidDraft.value)
    avoidDraft.value = ''
  }
}

function handleTagInputEnter(
  ev: KeyboardEvent,
  listRef: 'dietary' | 'interest' | 'avoid',
): void {
  if (ev.isComposing) return
  ev.preventDefault()
  ev.stopPropagation()
  commitDraft(listRef)
}

function handleSave(): void {
  if (props.saving) return
  validationError.value = null
  const budgetStr = String(budgetCny.value ?? '').trim()
  let resolvedBudget: number | null = null
  if (budgetStr) {
    const parsedBudget = Number(budgetStr)
    if (!Number.isFinite(parsedBudget) || parsedBudget <= 0) {
      validationError.value = '预算参考必须为大于 0 的数字，或留空表示不限预算。'
      return
    }
    resolvedBudget = parsedBudget
  }

  const payload: UserPreferencesUpdate = {
    origin_city: originCity.value.trim() || null,
    travelers: travelers.value.trim() || null,
    pace: pace.value,
    transport_mode: transportMode.value,
    budget_cny: resolvedBudget,
    budget_scope: budgetScope.value,
    dietary_restrictions: parseAndMergeTags(dietaryTags.value, dietaryDraft.value),
    preferences: parseAndMergeTags(interestTags.value, interestDraft.value),
    avoid: parseAndMergeTags(avoidTags.value, avoidDraft.value),
  }
  emit('save', payload)
}

function handleResetDraft(): void {
  validationError.value = null
  syncFromPreferences(props.preferences)
}

function handleClearAllConfirm(): void {
  validationError.value = null
  confirmClearAll.value = false
  emit('reset')
}
</script>

<template>
  <Drawer
    :open="props.open"
    title="旅行者档案卡"
    aria-label="偏好设置抽屉"
    close-label="关闭偏好设置抽屉"
    @close="emit('close')"
  >
    <template #header-actions>
      <Stamp v-if="savedStampVisible" text="已归档" tone="moss" :rotate="-3" animated />
    </template>

    <form
      id="preferences-form"
      data-testid="preferences-form"
      class="space-y-5 p-5"
      @submit.prevent="handleSave"
    >
      <Annotation v-if="displayError" tone="error" role="alert">
        {{ displayError }}
      </Annotation>

      <PaperCard variant="note" padding="sm">
        <p class="font-sans text-xs leading-relaxed text-[var(--color-ink-700)]">
          保存后的偏好将跨会话记忆，新建行程规划时自动作为默认约束载入。
        </p>
      </PaperCard>

      <!-- 常驻出发城市 -->
      <div class="space-y-1">
        <label for="pref-origin-city" class="font-serif-journal block text-xs font-semibold text-[var(--color-ink-900)]">
          常驻出发城市
        </label>
        <input
          id="pref-origin-city"
          v-model="originCity"
          type="text"
          data-testid="pref-origin-city"
          placeholder="如：上海、北京、广州"
          class="lined-input h-8 w-full px-1 text-[13px] text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)]"
        />
        <p class="font-sans text-xs text-[var(--color-ink-500)]">
          用于估算往返高铁或航班时间与费用
        </p>
      </div>

      <!-- 同行人群 -->
      <div class="space-y-1">
        <label for="pref-travelers" class="font-serif-journal block text-xs font-semibold text-[var(--color-ink-900)]">
          常见同行人
        </label>
        <input
          id="pref-travelers"
          v-model="travelers"
          type="text"
          data-testid="pref-travelers"
          placeholder="如：情侣、亲子家庭、朋友结伴、独行"
          class="lined-input h-8 w-full px-1 text-[13px] text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)]"
        />
      </div>

      <!-- 节奏分段控件 -->
      <div class="space-y-1.5">
        <span class="font-serif-journal block text-xs font-semibold text-[var(--color-ink-900)]">默认行程节奏</span>
        <SegmentedControl
          v-model="pace"
          :options="PACE_OPTIONS"
          aria-label="默认行程节奏"
        />
      </div>

      <!-- 交通偏好分段控件 -->
      <div class="space-y-1.5">
        <span class="font-serif-journal block text-xs font-semibold text-[var(--color-ink-900)]">市内交通偏好</span>
        <SegmentedControl
          v-model="transportMode"
          :options="TRANSPORT_OPTIONS"
          aria-label="市内交通偏好"
        />
      </div>

      <!-- 预算与口径 -->
      <div class="grid grid-cols-2 gap-3">
        <div class="space-y-1">
          <label for="pref-budget-cny" class="font-serif-journal block text-xs font-semibold text-[var(--color-ink-900)]">
            预算参考（CNY）
          </label>
          <input
            id="pref-budget-cny"
            v-model="budgetCny"
            type="number"
            min="1"
            step="100"
            data-testid="pref-budget-cny"
            placeholder="如：3000"
            class="lined-input font-mono-id tabular-nums h-8 w-full px-1 text-[13px] text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)]"
          />
        </div>

        <div class="space-y-1">
          <span class="font-serif-journal block text-xs font-semibold text-[var(--color-ink-900)]">预算口径</span>
          <SegmentedControl
            :model-value="budgetScope"
            :options="BUDGET_SCOPE_OPTIONS"
            aria-label="预算口径"
            @update:model-value="(val) => { if (val) budgetScope = val }"
          />
        </div>
      </div>

      <!-- 饮食忌口 -->
      <div class="space-y-1.5">
        <label for="pref-dietary" class="font-serif-journal block text-xs font-semibold text-[var(--color-ink-900)]">
          饮食忌口
        </label>
        <div v-if="dietaryTags.length > 0" class="flex flex-wrap gap-1.5">
          <Chip
            v-for="tag in dietaryTags"
            :key="tag"
            removable
            @remove="dietaryTags = dietaryTags.filter((t) => t !== tag)"
          >
            {{ tag }}
          </Chip>
        </div>
        <input
          id="pref-dietary"
          v-model="dietaryDraft"
          type="text"
          data-testid="pref-dietary"
          placeholder="输入忌口（如：不吃辣, 海鲜过敏），回车添加"
          class="lined-input h-8 w-full px-1 text-xs text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)]"
          @keydown.enter="handleTagInputEnter($event, 'dietary')"
        />
      </div>

      <!-- 偏好标签 -->
      <div class="space-y-1.5">
        <label for="pref-interests" class="font-serif-journal block text-xs font-semibold text-[var(--color-ink-900)]">
          偏好标签
        </label>
        <div v-if="interestTags.length > 0" class="flex flex-wrap gap-1.5">
          <Chip
            v-for="tag in interestTags"
            :key="tag"
            removable
            @remove="interestTags = interestTags.filter((t) => t !== tag)"
          >
            {{ tag }}
          </Chip>
        </div>
        <input
          id="pref-interests"
          v-model="interestDraft"
          type="text"
          data-testid="pref-interests"
          placeholder="输入偏好（如：人文历史, 地道美食），回车添加"
          class="lined-input h-8 w-full px-1 text-xs text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)]"
          @keydown.enter="handleTagInputEnter($event, 'interest')"
        />
      </div>

      <!-- 避雷标签 -->
      <div class="space-y-1.5">
        <label for="pref-avoid" class="font-serif-journal block text-xs font-semibold text-[var(--color-ink-900)]">
          避雷标签
        </label>
        <div v-if="avoidTags.length > 0" class="flex flex-wrap gap-1.5">
          <Chip
            v-for="tag in avoidTags"
            :key="tag"
            removable
            @remove="avoidTags = avoidTags.filter((t) => t !== tag)"
          >
            {{ tag }}
          </Chip>
        </div>
        <input
          id="pref-avoid"
          v-model="avoidDraft"
          type="text"
          data-testid="pref-avoid"
          placeholder="输入避坑偏好（如：过度商业化, 网红长队），回车添加"
          class="lined-input h-8 w-full px-1 text-xs text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)]"
          @keydown.enter="handleTagInputEnter($event, 'avoid')"
        />
      </div>

      <!-- 清除全部二次确认区 -->
      <Annotation v-if="confirmClearAll" tone="warn">
        <div class="flex items-center justify-between gap-2 font-sans">
          <span class="text-xs">确定清空服务器上的全部偏好档案？</span>
          <div class="flex items-center gap-1.5">
            <InkButton size="sm" @click="confirmClearAll = false">取消</InkButton>
            <InkButton
              variant="danger"
              size="sm"
              data-testid="pref-clear-confirm-btn"
              @click="handleClearAllConfirm"
            >
              确认清除
            </InkButton>
          </div>
        </div>
      </Annotation>
    </form>

    <template #footer>
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex items-center gap-1.5">
          <InkButton size="sm" :disabled="saving" @click="handleResetDraft">
            重置
          </InkButton>
          <InkButton
            variant="danger"
            size="sm"
            data-testid="pref-reset-btn"
            :disabled="saving"
            @click="confirmClearAll = true"
          >
            清除全部
          </InkButton>
        </div>

        <InkButton
          type="submit"
          form="preferences-form"
          variant="primary"
          data-testid="pref-save-btn"
          :disabled="saving"
        >
          {{ saving ? '保存中…' : '保存档案' }}
        </InkButton>
      </div>
    </template>
  </Drawer>
</template>
