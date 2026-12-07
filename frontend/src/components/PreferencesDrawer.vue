<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { AlertCircle, Loader2, RotateCcw, Save, SlidersHorizontal, X } from 'lucide-vue-next'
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
      class="fixed inset-0 bg-[#0F172A]/40 transition-opacity"
      aria-hidden="true"
      @click="emit('close')"
    />

    <aside
      class="relative z-10 flex h-full w-full max-w-md flex-col border-l border-[#E2E8F0] bg-white shadow-xl"
    >
      <header class="flex items-center justify-between border-b border-[#E2E8F0] px-4 py-3.5">
        <div class="flex items-center gap-2">
          <SlidersHorizontal class="h-4 w-4 text-[#0F766E]" aria-hidden="true" />
          <h2 class="text-sm font-semibold text-[#0F172A]">旅行偏好档案</h2>
        </div>

        <button
          type="button"
          aria-label="关闭偏好设置抽屉"
          class="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-lg text-[#475569] transition-colors hover:bg-[#F1F5F9] hover:text-[#0F172A] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
          @click="emit('close')"
        >
          <X class="h-4 w-4" aria-hidden="true" />
        </button>
      </header>

      <form
        data-testid="preferences-form"
        class="flex flex-1 flex-col overflow-y-auto"
        @submit.prevent="handleSave"
      >
        <div class="flex-1 space-y-4 p-4">
          <div
            v-if="displayError"
            role="alert"
            class="flex items-start gap-2 rounded-lg border border-[#FECACA] bg-[#FEF2F2] px-3 py-2 text-xs text-[#B91C1C]"
          >
            <AlertCircle class="mt-0.5 h-4 w-4 shrink-0 text-[#DC2626]" aria-hidden="true" />
            <span class="min-w-0 flex-1 leading-relaxed">{{ displayError }}</span>
          </div>

          <p class="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2 text-xs text-[#475569]">
            保存后的偏好将跨会话记忆，新建行程规划时自动作为默认约束加载。
          </p>

          <!-- 常驻出发城市 -->
          <div class="space-y-1.5">
            <label for="pref-origin-city" class="block text-xs font-medium text-[#0F172A]">
              常驻出发城市
            </label>
            <input
              id="pref-origin-city"
              v-model="originCity"
              type="text"
              data-testid="pref-origin-city"
              placeholder="例如：上海、北京、广州"
              class="w-full rounded-lg border border-[#CBD5E1] px-3 py-1.5 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#0F766E] focus:outline-none focus:ring-2 focus:ring-[#0F766E]/20"
            />
          </div>

          <!-- 同行人群 -->
          <div class="space-y-1.5">
            <label for="pref-travelers" class="block text-xs font-medium text-[#0F172A]">
              常见同行人群
            </label>
            <input
              id="pref-travelers"
              v-model="travelers"
              type="text"
              data-testid="pref-travelers"
              placeholder="例如：情侣、亲子家庭、朋友结伴、独行"
              class="w-full rounded-lg border border-[#CBD5E1] px-3 py-1.5 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#0F766E] focus:outline-none focus:ring-2 focus:ring-[#0F766E]/20"
            />
          </div>

          <!-- 行程节奏 -->
          <div class="space-y-1.5">
            <span class="block text-xs font-medium text-[#0F172A]">默认行程节奏</span>
            <div class="grid grid-cols-3 gap-2">
              <button
                v-for="opt in PACE_OPTIONS"
                :key="opt.value"
                type="button"
                :data-testid="`pref-pace-${opt.value}`"
                class="cursor-pointer rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
                :class="
                  pace === opt.value
                    ? 'border-[#0F766E] bg-[#F0FDFA] text-[#0F766E]'
                    : 'border-[#E2E8F0] bg-white text-[#475569] hover:border-[#CBD5E1]'
                "
                @click="pace = pace === opt.value ? null : opt.value"
              >
                {{ opt.label }}
              </button>
            </div>
          </div>

          <!-- 出行方式 -->
          <div class="space-y-1.5">
            <span class="block text-xs font-medium text-[#0F172A]">市内优先交通方式</span>
            <div class="grid grid-cols-3 gap-2">
              <button
                v-for="opt in TRANSPORT_OPTIONS"
                :key="opt.value"
                type="button"
                :data-testid="`pref-transport-${opt.value}`"
                class="cursor-pointer rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
                :class="
                  transportMode === opt.value
                    ? 'border-[#0F766E] bg-[#F0FDFA] text-[#0F766E]'
                    : 'border-[#E2E8F0] bg-white text-[#475569] hover:border-[#CBD5E1]'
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
              <label for="pref-budget-cny" class="block text-xs font-medium text-[#0F172A]">
                预算参考 (CNY)
              </label>
              <input
                id="pref-budget-cny"
                v-model="budgetCny"
                type="number"
                min="1"
                step="100"
                data-testid="pref-budget-cny"
                placeholder="例如：3000"
                class="tabular-nums w-full rounded-lg border border-[#CBD5E1] px-3 py-1.5 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#0F766E] focus:outline-none focus:ring-2 focus:ring-[#0F766E]/20"
              />
            </div>

            <div class="space-y-1.5">
              <span class="block text-xs font-medium text-[#0F172A]">预算口径</span>
              <div class="grid grid-cols-2 gap-1.5">
                <button
                  type="button"
                  data-testid="pref-budget-scope-total"
                  class="cursor-pointer rounded-lg border px-2 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
                  :class="
                    budgetScope === 'total'
                      ? 'border-[#0F766E] bg-[#F0FDFA] text-[#0F766E]'
                      : 'border-[#E2E8F0] bg-white text-[#475569]'
                  "
                  @click="budgetScope = 'total'"
                >
                  总预算
                </button>
                <button
                  type="button"
                  data-testid="pref-budget-scope-per_person"
                  class="cursor-pointer rounded-lg border px-2 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
                  :class="
                    budgetScope === 'per_person'
                      ? 'border-[#0F766E] bg-[#F0FDFA] text-[#0F766E]'
                      : 'border-[#E2E8F0] bg-white text-[#475569]'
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
            <label for="pref-dietary" class="block text-xs font-medium text-[#0F172A]">
              饮食禁忌（逗号分隔）
            </label>
            <input
              id="pref-dietary"
              v-model="dietaryText"
              type="text"
              data-testid="pref-dietary"
              placeholder="例如：不吃辣, 海鲜过敏"
              class="w-full rounded-lg border border-[#CBD5E1] px-3 py-1.5 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#0F766E] focus:outline-none focus:ring-2 focus:ring-[#0F766E]/20"
            />
          </div>

          <!-- 兴趣偏好 -->
          <div class="space-y-1.5">
            <label for="pref-interests" class="block text-xs font-medium text-[#0F172A]">
              兴趣标签（逗号分隔）
            </label>
            <input
              id="pref-interests"
              v-model="preferencesText"
              type="text"
              data-testid="pref-interests"
              placeholder="例如：人文历史, 地道美食, 自然风光"
              class="w-full rounded-lg border border-[#CBD5E1] px-3 py-1.5 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#0F766E] focus:outline-none focus:ring-2 focus:ring-[#0F766E]/20"
            />
          </div>

          <!-- 避坑/排斥 -->
          <div class="space-y-1.5">
            <label for="pref-avoid" class="block text-xs font-medium text-[#0F172A]">
              避坑排斥（逗号分隔）
            </label>
            <input
              id="pref-avoid"
              v-model="avoidText"
              type="text"
              data-testid="pref-avoid"
              placeholder="例如：过度商业化, 网红长队"
              class="w-full rounded-lg border border-[#CBD5E1] px-3 py-1.5 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#0F766E] focus:outline-none focus:ring-2 focus:ring-[#0F766E]/20"
            />
          </div>
        </div>

        <footer class="flex items-center justify-between gap-2 border-t border-[#E2E8F0] px-4 py-3">
          <button
            type="button"
            data-testid="pref-reset-btn"
            :disabled="saving"
            class="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-medium text-[#475569] transition-colors hover:bg-[#FEF2F2] hover:text-[#DC2626] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
            @click="validationError = null; emit('reset')"
          >
            <RotateCcw class="h-3.5 w-3.5" aria-hidden="true" />
            <span>恢复默认</span>
          </button>

          <button
            type="submit"
            data-testid="pref-save-btn"
            :disabled="saving"
            class="inline-flex cursor-pointer items-center gap-1.5 rounded-lg bg-[#0F766E] px-4 py-1.5 text-xs font-medium text-white transition-colors hover:bg-[#115E59] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
          >
            <Loader2 v-if="saving" class="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            <Save v-else class="h-3.5 w-3.5" aria-hidden="true" />
            <span>{{ saving ? '保存中...' : '保存偏好' }}</span>
          </button>
        </footer>
      </form>
    </aside>
  </div>
</template>
