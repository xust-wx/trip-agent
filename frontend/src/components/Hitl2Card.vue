<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  Check,
  ExternalLink,
  Plus,
  RefreshCw,
  ShieldAlert,
  Star,
} from 'lucide-vue-next'
import type { GroundedPOI, HITL2Payload, POICategory, ResumeStreamRequest } from '../types/api'
import { formatHotelPrice, resolveHotelLinks, type HotelLinks } from '../utils/safeRender'

const props = withDefaults(
  defineProps<{
    payload: HITL2Payload
    disabled?: boolean
  }>(),
  {
    disabled: false,
  },
)

const emit = defineEmits<{
  (e: 'submit', payload: ResumeStreamRequest): void
}>()

const CATEGORY_LABELS: Record<POICategory, string> = {
  scenic: '景点',
  museum: '博物馆',
  food: '美食',
  shopping: '购物',
  nature: '自然',
  nightlife: '夜景',
  hotel: '酒店',
  other: '其他',
}

const selectedPoiIds = ref<string[]>([])
const customPoisText = ref<string>('')
const selectedHotelId = ref<string>('')
const customHotel = ref<string>('')
const selectedDietary = ref<string[]>([])
const customDietaryInput = ref<string>('')
const extraDietaryTags = ref<string[]>([])
const reviseMessage = ref<string>('')

watch(
  () => props.payload,
  (next, prev) => {
    const hasValidationErrors = Boolean(
      next.validation_errors && next.validation_errors.length > 0,
    )
    const isValidationRetry = Boolean(prev && hasValidationErrors)
    const validPoiIds = new Set((next.pois ?? []).map((p) => p.poi_id))

    if (Array.isArray(next.selected_poi_ids)) {
      selectedPoiIds.value = next.selected_poi_ids.filter((id) => validPoiIds.has(id))
    } else if (!isValidationRetry) {
      selectedPoiIds.value = (next.pois ?? []).map((p) => p.poi_id)
    } else {
      selectedPoiIds.value = selectedPoiIds.value.filter((id) => validPoiIds.has(id))
    }

    if (typeof next.selected_hotel_id === 'string' && next.selected_hotel_id.trim()) {
      selectedHotelId.value = next.selected_hotel_id.trim()
    } else if (!isValidationRetry) {
      selectedHotelId.value = next.default_hotel_id ?? next.hotels?.[0]?.poi_id ?? ''
    }

    const baseDietary = Array.from(
      new Set((next.dietary_options ?? []).map((item) => item.trim()).filter(Boolean)),
    )
    if (Array.isArray(next.selected_dietary)) {
      const restoredDietary = Array.from(
        new Set(next.selected_dietary.map((item) => item.trim()).filter(Boolean)),
      )
      selectedDietary.value = restoredDietary
      const baseSet = new Set(baseDietary)
      const prevExtra = isValidationRetry ? extraDietaryTags.value : []
      extraDietaryTags.value = Array.from(
        new Set([
          ...prevExtra,
          ...restoredDietary.filter((tag) => !baseSet.has(tag)),
        ]),
      )
      customDietaryInput.value = ''
    } else if (!isValidationRetry) {
      selectedDietary.value = baseDietary
      extraDietaryTags.value = []
      customDietaryInput.value = ''
    }

    if (Array.isArray(next.custom_pois) && next.custom_pois.length > 0) {
      customPoisText.value = next.custom_pois
        .map((item) => item.trim())
        .filter(Boolean)
        .join(', ')
    } else if (!hasValidationErrors) {
      customPoisText.value = ''
    }

    if (typeof next.custom_hotel === 'string' && next.custom_hotel.trim()) {
      customHotel.value = next.custom_hotel.trim()
    } else if (!hasValidationErrors) {
      customHotel.value = ''
    }

    reviseMessage.value = ''
  },
  { immediate: true },
)

const allDietaryOptions = computed<string[]>(() => {
  const seen = new Set<string>()
  const merged: string[] = []
  for (const item of [...(props.payload.dietary_options ?? []), ...extraDietaryTags.value]) {
    const clean = item.trim()
    if (clean && !seen.has(clean)) {
      seen.add(clean)
      merged.push(clean)
    }
  }
  return merged
})

function toggleDietary(tag: string): void {
  if (props.disabled) return
  if (selectedDietary.value.includes(tag)) {
    selectedDietary.value = selectedDietary.value.filter((item) => item !== tag)
  } else {
    selectedDietary.value = [...selectedDietary.value, tag]
  }
}

function getHotelLinkPair(hotel: GroundedPOI): HotelLinks {
  return resolveHotelLinks(hotel)
}

function addCustomDietary(): void {
  if (props.disabled) return
  const clean = customDietaryInput.value.trim()
  if (!clean) return
  if (!allDietaryOptions.value.includes(clean)) {
    extraDietaryTags.value = [...extraDietaryTags.value, clean]
  }
  if (!selectedDietary.value.includes(clean)) {
    selectedDietary.value = [...selectedDietary.value, clean]
  }
  customDietaryInput.value = ''
}

function parseCustomPois(): string[] {
  return customPoisText.value
    .split(/[,，\n]+/)
    .map((item) => item.trim())
    .filter(Boolean)
}

const hasAnySelectedPoi = computed<boolean>(
  () => selectedPoiIds.value.length > 0 || parseCustomPois().length > 0,
)

function handleConfirm(): void {
  if (props.disabled || !hasAnySelectedPoi.value) return
  const req: ResumeStreamRequest = {
    action: 'confirm',
    selected_poi_ids: [...selectedPoiIds.value],
    custom_pois: parseCustomPois(),
    dietary_restrictions: [...selectedDietary.value],
  }
  if (selectedHotelId.value) {
    req.selected_hotel_id = selectedHotelId.value
  }
  const cleanHotel = customHotel.value.trim()
  if (cleanHotel) {
    req.custom_hotel = cleanHotel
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
    aria-label="候选景点、酒店与饮食确认"
  >
    <div class="mb-4 space-y-1">
      <p class="font-mono-num text-xs text-[var(--accent)]">阶段二 · 实体核验</p>
      <h3 class="text-[15px] font-semibold text-[var(--ink-primary)]">
        确认景点池、锚定酒店与饮食禁忌
      </h3>
      <p class="text-[13px] leading-[1.6] text-[var(--ink-secondary)]">
        勾选纳入排程的景点与住宿锚点，可补充自定义地点或按域局部重选。
      </p>
    </div>

    <!-- 自定义景点/酒店真值校验失败告警横幅 -->
    <div
      v-if="payload.validation_errors && payload.validation_errors.length > 0"
      data-testid="hitl2-validation-errors"
      role="alert"
      class="mb-4 rounded-[8px] border border-[var(--semantic-danger-border)] bg-[var(--semantic-danger-bg)] p-3 text-[13px] text-[var(--semantic-danger)]"
    >
      <div class="mb-1 flex items-center gap-2 font-medium">
        <ShieldAlert class="h-4 w-4 shrink-0" :stroke-width="1.5" aria-hidden="true" />
        <span>地图真值校验未通过，请核对以下输入：</span>
      </div>
      <ul class="list-disc space-y-1 pl-5 text-xs leading-relaxed">
        <li v-for="(err, idx) in payload.validation_errors" :key="idx">
          {{ err }}
        </li>
      </ul>
    </div>

    <!-- 候选景点复选 -->
    <div class="mb-5 space-y-2">
      <div class="flex items-center justify-between text-xs">
        <span class="font-medium text-[var(--ink-secondary)]">候选景点</span>
        <span class="font-mono-num tabular-nums text-[var(--ink-muted)]">
          已选 {{ selectedPoiIds.length }} / {{ payload.pois.length }}
        </span>
      </div>

      <div class="grid max-h-64 grid-cols-1 gap-2 overflow-y-auto pr-1 sm:grid-cols-2">
        <label
          v-for="poi in payload.pois"
          :key="poi.poi_id"
          class="ui-transition flex cursor-pointer items-start gap-2.5 rounded-[8px] border p-3"
          :class="
            selectedPoiIds.includes(poi.poi_id)
              ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
              : 'border-[var(--border-hairline)] bg-[var(--bg-subtle)] hover:border-[var(--border-strong)] hover:bg-[var(--bg-surface)]'
          "
        >
          <input
            v-model="selectedPoiIds"
            type="checkbox"
            :value="poi.poi_id"
            :disabled="disabled"
            class="mt-0.5 h-4 w-4 cursor-pointer rounded accent-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] disabled:cursor-not-allowed"
          />

          <div class="min-w-0 flex-1 space-y-1.5">
            <div class="flex flex-wrap items-center gap-1.5">
              <span class="truncate text-[13px] font-medium text-[var(--ink-primary)]">
                {{ poi.name }}
              </span>
              <span
                v-if="poi.priority >= 5"
                class="rounded-[4px] border border-[var(--semantic-warn-border)] bg-[var(--semantic-warn-bg)] px-1.5 py-0.5 text-xs font-medium leading-none text-[var(--semantic-warn)]"
              >
                必去
              </span>
            </div>

            <div class="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-[var(--ink-muted)]">
              <span>{{ CATEGORY_LABELS[poi.category] ?? poi.category }}</span>
              <span>·</span>
              <span>{{ poi.indoor ? '室内' : '室外' }}</span>
              <template v-if="poi.rating != null">
                <span>·</span>
                <span class="font-mono-num inline-flex items-center gap-0.5 tabular-nums text-[var(--ink-secondary)]">
                  <Star class="h-3 w-3 text-[var(--semantic-warn)]" :stroke-width="1.5" aria-hidden="true" />
                  <span>{{ poi.rating.toFixed(1) }}</span>
                </span>
              </template>
              <span>·</span>
              <span class="font-mono-num tabular-nums">{{ poi.suggested_duration_min }} 分钟</span>
            </div>
          </div>
        </label>
      </div>

      <!-- 自定义景点 -->
      <div class="space-y-1 pt-1">
        <label for="hitl2-custom-pois" class="block text-xs font-medium text-[var(--ink-secondary)]">
          追加自定义景点（逗号或换行分隔，将校验高德真值）
        </label>
        <input
          id="hitl2-custom-pois"
          v-model="customPoisText"
          data-testid="hitl2-custom-pois-input"
          type="text"
          :disabled="disabled"
          placeholder="如：灵隐寺, 九溪烟树"
          class="ui-transition h-9 w-full rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-[13px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus-visible:border-[var(--accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]/20 disabled:cursor-not-allowed disabled:bg-[var(--bg-raised)]"
        />
      </div>
    </div>

    <!-- 锚定酒店单选 -->
    <div class="mb-5 space-y-2">
      <span class="block text-xs font-medium text-[var(--ink-secondary)]">锚定住宿酒店</span>

      <div v-if="payload.hotels.length > 0" class="space-y-2">
        <div
          v-for="hotel in payload.hotels"
          :key="hotel.poi_id"
          class="ui-transition rounded-[8px] border p-3"
          :class="
            selectedHotelId === hotel.poi_id && !customHotel.trim()
              ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
              : 'border-[var(--border-hairline)] bg-[var(--bg-subtle)] hover:border-[var(--border-strong)] hover:bg-[var(--bg-surface)]'
          "
        >
          <label class="flex cursor-pointer items-start gap-2.5">
            <input
              v-model="selectedHotelId"
              type="radio"
              name="hitl2-hotel"
              :value="hotel.poi_id"
              :disabled="disabled"
              class="mt-0.5 h-4 w-4 cursor-pointer accent-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] disabled:cursor-not-allowed"
            />

            <div class="min-w-0 flex-1 space-y-1">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <span class="text-[13px] font-medium text-[var(--ink-primary)]">{{ hotel.name }}</span>
                <div class="flex flex-wrap items-center gap-2 text-xs text-[var(--ink-secondary)]">
                  <span v-if="hotel.rating != null" class="font-mono-num inline-flex items-center gap-0.5 tabular-nums">
                    <Star class="h-3 w-3 text-[var(--semantic-warn)]" :stroke-width="1.5" aria-hidden="true" />
                    <span>{{ hotel.rating.toFixed(1) }}</span>
                  </span>
                  <span
                    data-testid="hitl2-hotel-price"
                    class="font-mono-num tabular-nums font-medium text-[var(--ink-primary)]"
                  >
                    {{ formatHotelPrice(hotel).priceText }}
                  </span>
                  <span
                    class="rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-xs text-[var(--ink-muted)]"
                  >
                    {{ formatHotelPrice(hotel).sourceLabel }}
                  </span>
                </div>
              </div>
              <p v-if="hotel.address" class="truncate text-xs text-[var(--ink-muted)]">
                {{ hotel.address }}
              </p>
            </div>
          </label>

          <div
            v-if="getHotelLinkPair(hotel).amapUrl || getHotelLinkPair(hotel).bookingUrl"
            class="mt-2 flex flex-wrap items-center gap-2 pl-6 text-xs"
          >
            <a
              v-if="getHotelLinkPair(hotel).amapUrl"
              :href="getHotelLinkPair(hotel).amapUrl!"
              target="_blank"
              rel="noopener noreferrer"
              data-testid="hitl2-hotel-amap-link"
              class="ui-transition inline-flex items-center gap-1 rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 py-1 text-xs font-medium text-[var(--ink-secondary)] hover:border-[var(--accent-border)] hover:text-[var(--accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            >
              <ExternalLink class="h-3 w-3" :stroke-width="1.5" aria-hidden="true" />
              <span>高德详情</span>
            </a>
            <a
              v-if="getHotelLinkPair(hotel).bookingUrl"
              :href="getHotelLinkPair(hotel).bookingUrl!"
              target="_blank"
              rel="noopener noreferrer"
              data-testid="hitl2-hotel-booking-link"
              class="ui-transition inline-flex items-center gap-1 rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 py-1 text-xs font-medium text-[var(--ink-secondary)] hover:border-[var(--accent-border)] hover:text-[var(--accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            >
              <ExternalLink class="h-3 w-3" :stroke-width="1.5" aria-hidden="true" />
              <span>携程查价</span>
            </a>
          </div>
        </div>
      </div>

      <div class="space-y-1 pt-1">
        <label for="hitl2-custom-hotel" class="block text-xs font-medium text-[var(--ink-secondary)]">
          或指定自定义酒店（可选，优先于上方列表）
        </label>
        <input
          id="hitl2-custom-hotel"
          v-model="customHotel"
          data-testid="hitl2-custom-hotel-input"
          type="text"
          :disabled="disabled"
          placeholder="如：杭州西湖银泰酒店"
          class="ui-transition h-9 w-full rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-[13px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus-visible:border-[var(--accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]/20 disabled:cursor-not-allowed disabled:bg-[var(--bg-raised)]"
        />
      </div>
    </div>

    <!-- 饮食忌口快捷开关 -->
    <div class="mb-5 space-y-2">
      <span class="block text-xs font-medium text-[var(--ink-secondary)]">饮食忌口与偏好</span>

      <div class="flex flex-wrap gap-2">
        <button
          v-for="tag in allDietaryOptions"
          :key="tag"
          type="button"
          data-testid="hitl2-dietary-chip"
          :disabled="disabled"
          :aria-pressed="selectedDietary.includes(tag)"
          class="ui-transition ui-press cursor-pointer rounded-[8px] border px-3 py-1 text-xs font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] disabled:cursor-not-allowed disabled:opacity-60"
          :class="
            selectedDietary.includes(tag)
              ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]'
              : 'border-[var(--border-hairline)] bg-[var(--bg-subtle)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:bg-[var(--bg-surface)]'
          "
          @click="toggleDietary(tag)"
        >
          {{ tag }}
        </button>
      </div>

      <div class="flex items-center gap-2 pt-1">
        <input
          v-model="customDietaryInput"
          type="text"
          :disabled="disabled"
          aria-label="添加自定义忌口标签"
          placeholder="补充其他忌口（如：海鲜过敏、少油）"
          class="ui-transition h-9 min-w-0 flex-1 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-[13px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus-visible:border-[var(--accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]/20 disabled:cursor-not-allowed disabled:bg-[var(--bg-raised)]"
          @keydown.enter.prevent="addCustomDietary"
        />
        <button
          type="button"
          :disabled="disabled || !customDietaryInput.trim()"
          class="ui-transition ui-press inline-flex h-9 shrink-0 cursor-pointer items-center gap-1.5 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-[13px] font-medium text-[var(--ink-primary)] hover:bg-[var(--bg-raised)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] disabled:cursor-not-allowed disabled:opacity-50"
          @click="addCustomDietary"
        >
          <Plus class="h-4 w-4 text-[var(--ink-muted)]" :stroke-width="1.5" aria-hidden="true" />
          <span>添加</span>
        </button>
      </div>
    </div>

    <!-- 确认提交 -->
    <div class="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] pb-4">
      <p
        v-if="!hasAnySelectedPoi"
        data-testid="hitl2-empty-poi-hint"
        class="text-xs font-medium text-[var(--semantic-danger)]"
      >
        请至少保留 1 个推荐景点或填写 1 个自定义景点
      </p>
      <span v-else />
      <button
        type="button"
        data-testid="hitl2-confirm-btn"
        :disabled="disabled || !hasAnySelectedPoi"
        class="ui-transition ui-press inline-flex h-9 cursor-pointer items-center gap-2 rounded-[8px] bg-[var(--accent)] px-4 text-[13px] font-medium text-white hover:bg-[var(--accent-hover)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
        @click="handleConfirm"
      >
        <Check class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
        <span>确认候选并优化排程</span>
      </button>
    </div>

    <!-- 按域自然语言修订栏 -->
    <form class="mt-4 flex items-center gap-2" @submit.prevent="handleRevise">
      <input
        v-model="reviseMessage"
        data-testid="hitl2-revise-input"
        type="text"
        :disabled="disabled"
        aria-label="按域自然语言修改候选"
        placeholder="局部重选（如：酒店换湖滨地铁附近，或增加博物馆）"
        class="ui-transition h-9 min-w-0 flex-1 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-subtle)] px-3 text-[13px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus-visible:border-[var(--accent)] focus-visible:bg-[var(--bg-surface)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]/20 disabled:cursor-not-allowed disabled:opacity-60"
      />
      <button
        type="button"
        data-testid="hitl2-revise-btn"
        :disabled="disabled || !reviseMessage.trim()"
        class="ui-transition ui-press inline-flex h-9 shrink-0 cursor-pointer items-center gap-1.5 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-[13px] font-medium text-[var(--ink-primary)] hover:bg-[var(--bg-raised)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] disabled:cursor-not-allowed disabled:opacity-50"
        @click="handleRevise"
      >
        <RefreshCw class="h-4 w-4 text-[var(--ink-muted)]" :stroke-width="1.5" aria-hidden="true" />
        <span>局部重选</span>
      </button>
    </form>
  </section>
</template>
