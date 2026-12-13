<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  Building2,
  Check,
  ExternalLink,
  MapPin,
  Plus,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Star,
  Utensils,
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
    const isValidationRetry = Boolean(
      prev && next.validation_errors && next.validation_errors.length > 0,
    )
    if (!isValidationRetry) {
      selectedPoiIds.value = (next.pois ?? []).map((p) => p.poi_id)
      selectedHotelId.value = next.default_hotel_id ?? next.hotels?.[0]?.poi_id ?? ''
      selectedDietary.value = Array.from(
        new Set((next.dietary_options ?? []).map((item) => item.trim()).filter(Boolean)),
      )
      extraDietaryTags.value = []
      customDietaryInput.value = ''
      if (!next.validation_errors || next.validation_errors.length === 0) {
        customPoisText.value = ''
        customHotel.value = ''
      }
    } else {
      const validPoiIds = new Set((next.pois ?? []).map((p) => p.poi_id))
      selectedPoiIds.value = selectedPoiIds.value.filter((id) => validPoiIds.has(id))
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
    class="rounded-xl border border-[#CBD5E1] bg-white p-4 shadow-xs"
    aria-label="候选景点、酒店与饮食确认"
  >
    <div class="mb-3 flex items-start gap-2.5">
      <span
        class="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-[#F0FDFA] text-[#0F766E]"
      >
        <Sparkles class="h-4 w-4" aria-hidden="true" />
      </span>
      <div>
        <h3 class="text-sm font-semibold text-[#0F172A]">确认景点池、锚定酒店与饮食禁忌</h3>
        <p class="mt-0.5 text-xs text-[#475569]">
          勾选希望纳入排程的景点与酒店锚点，也可补充自定义地点或按域重选。
        </p>
      </div>
    </div>

    <!-- 自定义景点/酒店真值校验失败告警横幅 -->
    <div
      v-if="payload.validation_errors && payload.validation_errors.length > 0"
      data-testid="hitl2-validation-errors"
      role="alert"
      class="mb-4 rounded-xl border border-[#FCA5A5] bg-[#FEF2F2] p-3 text-xs text-[#991B1B]"
    >
      <div class="mb-1 flex items-center gap-1.5 font-semibold text-[#B91C1C]">
        <ShieldAlert class="h-4 w-4 shrink-0" aria-hidden="true" />
        <span>地图真值校验未通过，请核对以下输入：</span>
      </div>
      <ul class="list-disc space-y-0.5 pl-5">
        <li v-for="(err, idx) in payload.validation_errors" :key="idx">
          {{ err }}
        </li>
      </ul>
    </div>

    <!-- 候选景点复选 -->
    <div class="mb-4 space-y-2">
      <div class="flex items-center justify-between">
        <span class="inline-flex items-center gap-1.5 text-xs font-semibold text-[#334155]">
          <MapPin class="h-3.5 w-3.5 text-[#0F766E]" aria-hidden="true" />
          <span>候选景点（已选 {{ selectedPoiIds.length }} / {{ payload.pois.length }}）</span>
        </span>
      </div>

      <div class="grid max-h-64 grid-cols-1 gap-2 overflow-y-auto pr-1 sm:grid-cols-2">
        <label
          v-for="poi in payload.pois"
          :key="poi.poi_id"
          class="flex cursor-pointer items-start gap-2 rounded-lg border p-2.5 transition-colors"
          :class="
            selectedPoiIds.includes(poi.poi_id)
              ? 'border-[#0F766E] bg-[#F0FDFA]/70'
              : 'border-[#E2E8F0] bg-[#F8FAFC] hover:bg-white'
          "
        >
          <input
            v-model="selectedPoiIds"
            type="checkbox"
            :value="poi.poi_id"
            :disabled="disabled"
            class="mt-0.5 h-4 w-4 cursor-pointer rounded accent-[#0F766E] focus-visible:ring-2 focus-visible:ring-[#0F766E] disabled:cursor-not-allowed"
          />

          <div class="min-w-0 flex-1 space-y-1">
            <div class="flex flex-wrap items-center gap-1.5">
              <span class="truncate text-xs font-semibold text-[#0F172A]">{{ poi.name }}</span>
              <span
                v-if="poi.priority >= 5"
                class="rounded-full bg-[#FEF3C7] px-1.5 py-0.5 text-[10px] font-semibold text-[#92400E]"
              >
                必去
              </span>
            </div>

            <div class="flex flex-wrap items-center gap-1.5 text-[11px] text-[#475569]">
              <span class="rounded bg-white px-1.5 py-0.5 ring-1 ring-[#E2E8F0]">
                {{ CATEGORY_LABELS[poi.category] ?? poi.category }}
              </span>
              <span class="rounded bg-white px-1.5 py-0.5 ring-1 ring-[#E2E8F0]">
                {{ poi.indoor ? '室内' : '室外' }}
              </span>
              <span v-if="poi.rating != null" class="inline-flex items-center gap-0.5 tabular-nums">
                <Star class="h-3 w-3 text-[#D97706]" aria-hidden="true" />
                <span>{{ poi.rating.toFixed(1) }}</span>
              </span>
              <span class="tabular-nums">{{ poi.suggested_duration_min }} 分钟</span>
            </div>
          </div>
        </label>
      </div>

      <!-- 自定义景点 -->
      <div>
        <label for="hitl2-custom-pois" class="mb-1 block text-xs font-medium text-[#334155]">
          追加自定义景点（逗号或换行分隔，将校验高德真值）
        </label>
        <input
          id="hitl2-custom-pois"
          v-model="customPoisText"
          data-testid="hitl2-custom-pois-input"
          type="text"
          :disabled="disabled"
          placeholder="如：灵隐寺, 九溪烟树"
          class="w-full rounded-lg border border-[#CBD5E1] bg-white px-3 py-1.5 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus-visible:border-[#0F766E] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]/30 disabled:cursor-not-allowed disabled:bg-[#F1F5F9]"
        />
      </div>
    </div>

    <!-- 锚定酒店单选 -->
    <div class="mb-4 space-y-2">
      <span class="inline-flex items-center gap-1.5 text-xs font-semibold text-[#334155]">
        <Building2 class="h-3.5 w-3.5 text-[#2563EB]" aria-hidden="true" />
        <span>锚定住宿酒店</span>
      </span>

      <div v-if="payload.hotels.length > 0" class="space-y-1.5">
        <div
          v-for="hotel in payload.hotels"
          :key="hotel.poi_id"
          class="rounded-lg border p-2.5 transition-colors"
          :class="
            selectedHotelId === hotel.poi_id && !customHotel.trim()
              ? 'border-[#2563EB] bg-[#EFF6FF]/60'
              : 'border-[#E2E8F0] bg-[#F8FAFC] hover:bg-white'
          "
        >
          <label class="flex cursor-pointer items-start gap-2.5">
            <input
              v-model="selectedHotelId"
              type="radio"
              name="hitl2-hotel"
              :value="hotel.poi_id"
              :disabled="disabled"
              class="mt-0.5 h-4 w-4 cursor-pointer accent-[#2563EB] focus-visible:ring-2 focus-visible:ring-[#2563EB] disabled:cursor-not-allowed"
            />

            <div class="min-w-0 flex-1">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <span class="text-xs font-semibold text-[#0F172A]">{{ hotel.name }}</span>
                <div class="flex flex-wrap items-center gap-1.5 text-[11px] text-[#475569]">
                  <span v-if="hotel.rating != null" class="inline-flex items-center gap-0.5 tabular-nums">
                    <Star class="h-3 w-3 text-[#D97706]" aria-hidden="true" />
                    <span>{{ hotel.rating.toFixed(1) }}</span>
                  </span>
                  <span
                    data-testid="hitl2-hotel-price"
                    class="tabular-nums font-semibold text-[#0F172A]"
                  >
                    {{ formatHotelPrice(hotel).priceText }}
                  </span>
                  <span
                    class="rounded border border-[#E2E8F0] bg-white px-1.5 py-0.5 text-[10px] text-[#475569]"
                  >
                    {{ formatHotelPrice(hotel).sourceLabel }}
                  </span>
                </div>
              </div>
              <p v-if="hotel.address" class="truncate text-[11px] text-[#475569]">
                {{ hotel.address }}
              </p>
            </div>
          </label>

          <div
            v-if="getHotelLinkPair(hotel).amapUrl || getHotelLinkPair(hotel).bookingUrl"
            class="mt-1.5 flex flex-wrap items-center gap-2 pl-6 text-[11px]"
          >
            <a
              v-if="getHotelLinkPair(hotel).amapUrl"
              :href="getHotelLinkPair(hotel).amapUrl!"
              target="_blank"
              rel="noopener noreferrer"
              data-testid="hitl2-hotel-amap-link"
              class="inline-flex items-center gap-1 rounded border border-[#CBD5E1] bg-white px-2 py-0.5 font-medium text-[#0F766E] transition-colors hover:bg-[#F0FDFA] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
            >
              <ExternalLink class="h-3 w-3" aria-hidden="true" />
              <span>高德详情</span>
            </a>
            <a
              v-if="getHotelLinkPair(hotel).bookingUrl"
              :href="getHotelLinkPair(hotel).bookingUrl!"
              target="_blank"
              rel="noopener noreferrer"
              data-testid="hitl2-hotel-booking-link"
              class="inline-flex items-center gap-1 rounded border border-[#BFDBFE] bg-white px-2 py-0.5 font-medium text-[#1D4ED8] transition-colors hover:bg-[#EFF6FF] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2563EB]"
            >
              <ExternalLink class="h-3 w-3" aria-hidden="true" />
              <span>携程查价</span>
            </a>
          </div>
        </div>
      </div>

      <div>
        <label for="hitl2-custom-hotel" class="mb-1 block text-xs font-medium text-[#334155]">
          或指定自定义酒店（可选，优先于上方列表）
        </label>
        <input
          id="hitl2-custom-hotel"
          v-model="customHotel"
          data-testid="hitl2-custom-hotel-input"
          type="text"
          :disabled="disabled"
          placeholder="如：杭州西湖银泰酒店"
          class="w-full rounded-lg border border-[#CBD5E1] bg-white px-3 py-1.5 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus-visible:border-[#0F766E] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]/30 disabled:cursor-not-allowed disabled:bg-[#F1F5F9]"
        />
      </div>
    </div>

    <!-- 饮食忌口快捷开关 -->
    <div class="mb-4 space-y-2">
      <span class="inline-flex items-center gap-1.5 text-xs font-semibold text-[#334155]">
        <Utensils class="h-3.5 w-3.5 text-[#D97706]" aria-hidden="true" />
        <span>饮食忌口与偏好</span>
      </span>

      <div class="flex flex-wrap gap-1.5">
        <button
          v-for="tag in allDietaryOptions"
          :key="tag"
          type="button"
          data-testid="hitl2-dietary-chip"
          :disabled="disabled"
          :aria-pressed="selectedDietary.includes(tag)"
          class="cursor-pointer rounded-full border px-2.5 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E] disabled:cursor-not-allowed disabled:opacity-60"
          :class="
            selectedDietary.includes(tag)
              ? 'border-[#D97706] bg-[#FEF3C7] text-[#92400E]'
              : 'border-[#E2E8F0] bg-[#F8FAFC] text-[#475569] hover:bg-white'
          "
          @click="toggleDietary(tag)"
        >
          {{ tag }}
        </button>
      </div>

      <div class="flex items-center gap-2">
        <input
          v-model="customDietaryInput"
          type="text"
          :disabled="disabled"
          aria-label="添加自定义忌口标签"
          placeholder="补充其他忌口（如：海鲜过敏、少油）"
          class="min-w-0 flex-1 rounded-lg border border-[#CBD5E1] bg-white px-3 py-1.5 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus-visible:border-[#0F766E] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]/30 disabled:cursor-not-allowed disabled:bg-[#F1F5F9]"
          @keydown.enter.prevent="addCustomDietary"
        />
        <button
          type="button"
          :disabled="disabled || !customDietaryInput.trim()"
          class="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-lg border border-[#CBD5E1] bg-white px-2.5 py-1.5 text-xs font-medium text-[#0F172A] transition-colors hover:bg-[#F1F5F9] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E] disabled:cursor-not-allowed disabled:opacity-50"
          @click="addCustomDietary"
        >
          <Plus class="h-3.5 w-3.5" aria-hidden="true" />
          <span>添加</span>
        </button>
      </div>
    </div>

    <!-- 确认提交 -->
    <div class="flex flex-wrap items-center justify-between gap-2 border-b border-[#E2E8F0] pb-3">
      <p
        v-if="!hasAnySelectedPoi"
        data-testid="hitl2-empty-poi-hint"
        class="text-xs font-medium text-[#B91C1C]"
      >
        请至少保留 1 个推荐景点或填写 1 个自定义景点
      </p>
      <span v-else />
      <button
        type="button"
        data-testid="hitl2-confirm-btn"
        :disabled="disabled || !hasAnySelectedPoi"
        class="inline-flex cursor-pointer items-center gap-1.5 rounded-lg bg-[#0F766E] px-4 py-2 text-xs font-semibold text-white transition-colors hover:bg-[#115E59] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E] focus-visible:ring-offset-1 disabled:cursor-not-allowed disabled:opacity-50"
        @click="handleConfirm"
      >
        <Check class="h-3.5 w-3.5" aria-hidden="true" />
        <span>确认候选并优化排程</span>
      </button>
    </div>

    <!-- 按域自然语言修订栏 -->
    <form class="mt-3 flex items-center gap-2" @submit.prevent="handleRevise">
      <input
        v-model="reviseMessage"
        data-testid="hitl2-revise-input"
        type="text"
        :disabled="disabled"
        aria-label="按域自然语言修改候选"
        placeholder="局部重选（如：把酒店换成西湖湖滨地铁站附近 / 景点多加博物馆）"
        class="min-w-0 flex-1 rounded-lg border border-[#CBD5E1] bg-[#F8FAFC] px-3 py-1.5 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus-visible:border-[#0F766E] focus-visible:bg-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]/30 disabled:cursor-not-allowed disabled:opacity-60"
      />
      <button
        type="button"
        data-testid="hitl2-revise-btn"
        :disabled="disabled || !reviseMessage.trim()"
        class="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-lg border border-[#CBD5E1] bg-white px-3 py-1.5 text-xs font-medium text-[#0F172A] transition-colors hover:bg-[#F1F5F9] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E] disabled:cursor-not-allowed disabled:opacity-50"
        @click="handleRevise"
      >
        <RefreshCw class="h-3.5 w-3.5 text-[#475569]" aria-hidden="true" />
        <span>局部重选</span>
      </button>
    </form>
  </section>
</template>
