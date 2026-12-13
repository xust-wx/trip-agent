<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { AlertCircle, Loader2, RotateCcw, Save, X } from 'lucide-vue-next'
import type {
  BudgetScope,
  PaceMode,
  TransportMode,
  UserPreferences,
  UserPreferencesUpdate,
} from '../types/api'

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
const dietaryText = ref<string>('')
const preferencesText = ref<string>('')
const avoidText = ref<string>('')
const validationError = ref<string | null>(null)

const displayError = computed<string | null>(() => validationError.value || props.error)

const PACE_OPTIONS: ReadonlyArray<{ value: PaceMode; label: string }> = [
  { value: 'relaxed', label: '轻松慢游' },
  { value: 'balanced', label: '均衡适中' },
  { value: 'intensive', label: '紧凑充实' },
]

const TRANSPORT_OPTIONS: ReadonlyArray<{ value: TransportMode; label: string }> = [
  { value: 'transit', label: '公共交通' },
  { value: 'driving', label: '自驾/打车' },
  { value: 'walking', label: '步行漫游' },
]

function syncFromPreferences(prefs: UserPreferences | null): void {
  originCity.value = prefs?.origin_city ?? ''
  travelers.value = prefs?.travelers ?? ''
  pace.value = prefs?.pace ?? null
  transportMode.value = prefs?.transport_mode ?? null
  budgetCny.value = prefs?.budget_cny != null ? String(prefs.budget_cny) : ''
  budgetScope.value = prefs?.budget_scope ?? 'total'
  dietaryText.value = (prefs?.dietary_restrictions ?? []).join(', ')
  preferencesText.value = (prefs?.preferences ?? []).join(', ')
  avoidText.value = (prefs?.avoid ?? []).join(', ')
  validationError.value = null
}

function handleKeydown(event: KeyboardEvent): void {
  if (props.open && event.key === 'Escape') {
    emit('close')
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
})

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
  },
  { immediate: true },
)

function parseTagList(raw: string): string[] {
  const seen = new Set<string>()
  const result: string[] = []
  for (const part of raw.split(/[,，、]/)) {
    const clean = part.trim()
    if (clean && !seen.has(clean)) {
      seen.add(clean)
      result.push(clean)
    }
  }
  return result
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
    dietary_restrictions: parseTagList(dietaryText.value),
    preferences: parseTagList(preferencesText.value),
    avoid: parseTagList(avoidText.value),
  }
  emit('save', payload)
}
</script>

<template>
  <div
    v-if="open"
    class="fixed inset-0 z-50 flex justify-end"
    role="dialog"
    aria-modal="true"
    aria-label="偏好设置抽屉"
  >
    <div
      class="ui-backdrop-in fixed inset-0 bg-[#1C1917]/30"
      aria-hidden="true"
      @click="emit('close')"
    />

    <aside
      class="ui-drawer-right-in relative z-10 flex h-full w-full max-w-md flex-col border-l border-[var(--border-hairline)] bg-[var(--bg-surface)] shadow-[var(--shadow-float)]"
    >
      <header class="flex h-14 shrink-0 items-center justify-between border-b border-[var(--border-hairline)] px-6">
        <h2 class="text-[15px] font-semibold text-[var(--ink-primary)]">旅行偏好档案</h2>

        <button
          type="button"
          aria-label="关闭偏好设置抽屉"
          class="ui-transition inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-[8px] text-[var(--ink-muted)] hover:bg-[var(--bg-raised)] hover:text-[var(--ink-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          @click="emit('close')"
        >
          <X class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
        </button>
      </header>

      <form
        data-testid="preferences-form"
        class="flex flex-1 flex-col overflow-y-auto"
        @submit.prevent="handleSave"
      >
        <div class="flex-1 space-y-5 p-6">
          <div
            v-if="displayError"
            role="alert"
            class="flex items-start gap-2.5 rounded-[8px] border border-[var(--semantic-danger-border)] bg-[var(--semantic-danger-bg)] px-3 py-2.5 text-xs text-[var(--semantic-danger)]"
          >
            <AlertCircle class="mt-0.5 h-4 w-4 shrink-0" :stroke-width="1.5" aria-hidden="true" />
            <span class="min-w-0 flex-1 leading-[1.6]">{{ displayError }}</span>
          </div>

          <p class="rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-4 py-3 text-[13px] leading-[1.6] text-[var(--ink-secondary)]">
            保存后的偏好将跨会话记忆，新建行程规划时自动作为默认约束加载。
          </p>

          <!-- 常驻出发城市 -->
          <div class="space-y-1.5">
            <label for="pref-origin-city" class="block text-xs font-medium text-[var(--ink-secondary)]">
              常驻出发城市
            </label>
            <input
              id="pref-origin-city"
              v-model="originCity"
              type="text"
              data-testid="pref-origin-city"
              placeholder="如：上海、北京、广州"
              class="ui-transition h-9 w-full rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-[13px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--accent)] focus:outline-none focus:ring-2 focus:ring-[var(--accent)]/20"
            />
          </div>

          <!-- 同行人群 -->
          <div class="space-y-1.5">
            <label for="pref-travelers" class="block text-xs font-medium text-[var(--ink-secondary)]">
              常见同行人群
            </label>
            <input
              id="pref-travelers"
              v-model="travelers"
              type="text"
              data-testid="pref-travelers"
              placeholder="如：情侣、亲子家庭、朋友结伴、独行"
              class="ui-transition h-9 w-full rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-[13px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--accent)] focus:outline-none focus:ring-2 focus:ring-[var(--accent)]/20"
            />
          </div>

          <!-- 行程节奏 -->
          <div class="space-y-1.5">
            <span class="block text-xs font-medium text-[var(--ink-secondary)]">默认行程节奏</span>
            <div class="grid grid-cols-3 gap-2">
              <button
                v-for="opt in PACE_OPTIONS"
                :key="opt.value"
                type="button"
                :data-testid="`pref-pace-${opt.value}`"
                class="ui-transition ui-press h-9 cursor-pointer rounded-[8px] border px-3 text-[13px] font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
                :class="
                  pace === opt.value
                    ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]'
                    : 'border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]'
                "
                @click="pace = pace === opt.value ? null : opt.value"
              >
                {{ opt.label }}
              </button>
            </div>
          </div>

          <!-- 出行方式 -->
          <div class="space-y-1.5">
            <span class="block text-xs font-medium text-[var(--ink-secondary)]">市内优先交通方式</span>
            <div class="grid grid-cols-3 gap-2">
              <button
                v-for="opt in TRANSPORT_OPTIONS"
                :key="opt.value"
                type="button"
                :data-testid="`pref-transport-${opt.value}`"
                class="ui-transition ui-press h-9 cursor-pointer rounded-[8px] border px-3 text-[13px] font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
                :class="
                  transportMode === opt.value
                    ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]'
                    : 'border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]'
                "
                @click="transportMode = transportMode === opt.value ? null : opt.value"
              >
                {{ opt.label }}
              </button>
            </div>
          </div>

          <!-- 预算与口径 -->
          <div class="grid grid-cols-2 gap-3">
            <div class="space-y-1.5">
              <label for="pref-budget-cny" class="block text-xs font-medium text-[var(--ink-secondary)]">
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
                class="ui-transition font-mono-num tabular-nums h-9 w-full rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-[13px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--accent)] focus:outline-none focus:ring-2 focus:ring-[var(--accent)]/20"
              />
            </div>

            <div class="space-y-1.5">
              <span class="block text-xs font-medium text-[var(--ink-secondary)]">预算口径</span>
              <div class="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  data-testid="pref-budget-scope-total"
                  class="ui-transition ui-press h-9 cursor-pointer rounded-[8px] border px-2 text-[13px] font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
                  :class="
                    budgetScope === 'total'
                      ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]'
                      : 'border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)]'
                  "
                  @click="budgetScope = 'total'"
                >
                  总预算
                </button>
                <button
                  type="button"
                  data-testid="pref-budget-scope-per_person"
                  class="ui-transition ui-press h-9 cursor-pointer rounded-[8px] border px-2 text-[13px] font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
                  :class="
                    budgetScope === 'per_person'
                      ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]'
                      : 'border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)]'
                  "
                  @click="budgetScope = 'per_person'"
                >
                  人均
                </button>
              </div>
            </div>
          </div>

          <!-- 饮食忌口 -->
          <div class="space-y-1.5">
            <label for="pref-dietary" class="block text-xs font-medium text-[var(--ink-secondary)]">
              饮食禁忌（逗号分隔）
            </label>
            <input
              id="pref-dietary"
              v-model="dietaryText"
              type="text"
              data-testid="pref-dietary"
              placeholder="如：不吃辣, 海鲜过敏"
              class="ui-transition h-9 w-full rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-[13px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--accent)] focus:outline-none focus:ring-2 focus:ring-[var(--accent)]/20"
            />
          </div>

          <!-- 兴趣偏好 -->
          <div class="space-y-1.5">
            <label for="pref-interests" class="block text-xs font-medium text-[var(--ink-secondary)]">
              兴趣标签（逗号分隔）
            </label>
            <input
              id="pref-interests"
              v-model="preferencesText"
              type="text"
              data-testid="pref-interests"
              placeholder="如：人文历史, 地道美食, 自然风光"
              class="ui-transition h-9 w-full rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-[13px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--accent)] focus:outline-none focus:ring-2 focus:ring-[var(--accent)]/20"
            />
          </div>

          <!-- 避坑/排斥 -->
          <div class="space-y-1.5">
            <label for="pref-avoid" class="block text-xs font-medium text-[var(--ink-secondary)]">
              避坑排斥（逗号分隔）
            </label>
            <input
              id="pref-avoid"
              v-model="avoidText"
              type="text"
              data-testid="pref-avoid"
              placeholder="如：过度商业化, 网红长队"
              class="ui-transition h-9 w-full rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-[13px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--accent)] focus:outline-none focus:ring-2 focus:ring-[var(--accent)]/20"
            />
          </div>
        </div>

        <footer class="flex items-center justify-between gap-2 border-t border-[var(--border-hairline)] bg-[var(--bg-surface)] px-6 py-4">
          <button
            type="button"
            data-testid="pref-reset-btn"
            :disabled="saving"
            class="ui-transition ui-press inline-flex h-9 cursor-pointer items-center gap-2 rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-[13px] font-medium text-[var(--ink-secondary)] hover:border-[var(--semantic-danger-border)] hover:bg-[var(--semantic-danger-bg)] hover:text-[var(--semantic-danger)] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            @click="validationError = null; emit('reset')"
          >
            <RotateCcw class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
            <span>恢复默认</span>
          </button>

          <button
            type="submit"
            data-testid="pref-save-btn"
            :disabled="saving"
            class="ui-transition ui-press inline-flex h-9 cursor-pointer items-center gap-2 rounded-[8px] bg-[var(--accent)] px-4 text-[13px] font-medium text-white hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          >
            <Loader2 v-if="saving" class="h-4 w-4 animate-spin" :stroke-width="1.5" aria-hidden="true" />
            <Save v-else class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
            <span>{{ saving ? '保存中…' : '保存偏好' }}</span>
          </button>
        </footer>
      </form>
    </aside>
  </div>
</template>
