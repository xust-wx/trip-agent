<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  CheckCircle2,
  Compass,
  ExternalLink,
  Hotel,
  Loader2,
  MapPin,
  Receipt,
  ShieldAlert,
  Star,
  Train,
  Wallet,
} from 'lucide-vue-next'
import type {
  PriceConfidence,
  PriceSource,
  TripItinerary,
} from '../types/api'
import { formatHotelPrice, resolveHotelLinks, type HotelLinks } from '../utils/safeRender'

const props = withDefaults(
  defineProps<{
    itinerary: TripItinerary | null
    updating?: boolean
  }>(),
  {
    updating: false,
  },
)

const emit = defineEmits<{
  (e: 'update-origin', originCity: string, saveToPreferences: boolean): void
}>()

const originInput = ref<string>('')
const saveToPreferences = ref<boolean>(true)
const editingExistingOrigin = ref<boolean>(false)

const currentOriginCity = computed<string | null>(() => {
  const fromLogistics = props.itinerary?.logistics?.origin_city?.trim()
  if (fromLogistics) return fromLogistics
  const fromReq = props.itinerary?.request.origin_city?.trim()
  return fromReq || null
})

watch(
  currentOriginCity,
  (next) => {
    originInput.value = next ?? ''
    if (next) {
      editingExistingOrigin.value = false
    }
  },
  { immediate: true },
)

watch(
  () => props.updating,
  (next, prev) => {
    if (prev && !next && currentOriginCity.value) {
      editingExistingOrigin.value = false
    }
  },
)

const hotelLinks = computed<HotelLinks>(() => {
  if (!props.itinerary?.hotel_anchor) {
    return { amapUrl: null, bookingUrl: null }
  }
  return resolveHotelLinks(props.itinerary.hotel_anchor)
})

const showOriginForm = computed<boolean>(
  () => !currentOriginCity.value || editingExistingOrigin.value,
)

const totalDaysCost = computed<number>(() => {
  if (!props.itinerary) return 0
  return props.itinerary.days.reduce((sum, day) => sum + (day.estimated_cost_cny || 0), 0)
})

const hotelNights = computed<number>(() => {
  if (!props.itinerary) return 0
  const daysCount = props.itinerary.days.length || props.itinerary.request.days || 1
  return Math.max(0, daysCount - 1)
})

const hotelRooms = computed<number>(() => {
  const travelers = Math.max(1, props.itinerary?.request.traveler_count ?? 1)
  return Math.max(1, Math.ceil(travelers / 2))
})

const hotelTotalCost = computed<number>(() => {
  if (!props.itinerary) return 0
  const fromMetrics = props.itinerary.metrics?.estimated_hotel_cost_cny
  if (typeof fromMetrics === 'number' && Number.isFinite(fromMetrics) && fromMetrics > 0) {
    return fromMetrics
  }
  const nightly = props.itinerary.hotel_anchor?.estimated_cost_cny ?? 0
  if (nightly <= 0 || hotelNights.value <= 0) return 0
  return nightly * hotelNights.value * hotelRooms.value
})

const landTotalCost = computed<number>(() => {
  if (!props.itinerary) return 0
  const fromMetrics = props.itinerary.metrics?.estimated_land_total_cny
  if (typeof fromMetrics === 'number' && Number.isFinite(fromMetrics) && fromMetrics > 0) {
    return fromMetrics
  }
  return totalDaysCost.value + hotelTotalCost.value
})

const intercityCost = computed<number>(
  () => props.itinerary?.logistics?.estimated_intercity_cost_cny ?? 0,
)

const estimatedGrandTotal = computed<number>(() => landTotalCost.value + intercityCost.value)

const effectiveBudgetTotal = computed<number | null>(() => {
  const budget = props.itinerary?.request.budget_cny
  if (!budget || !Number.isFinite(budget) || budget <= 0) return null
  const travelers = Math.max(1, props.itinerary?.request.traveler_count ?? 1)
  return props.itinerary?.request.budget_scope === 'per_person' ? budget * travelers : budget
})

interface NormalizedIntercityOption {
  title: string
  route: string
  duration: string
  costText: string
  detail: string
}

const intercityOptions = computed<NormalizedIntercityOption[]>(() => {
  const rawList = props.itinerary?.logistics?.intercity_options ?? []
  return rawList.map((item, idx) => {
    const mode = String(item.mode ?? item.type ?? item.name ?? item.title ?? `方案 ${idx + 1}`)
    const from =
      typeof item.from === 'string'
        ? item.from.trim()
        : item.from != null
          ? String(item.from).trim()
          : ''
    const to =
      typeof item.to === 'string'
        ? item.to.trim()
        : item.to != null
          ? String(item.to).trim()
          : ''
    const route = from && to ? `${from} → ${to}` : from || to || ''
    const durationRaw = item.duration ?? item.duration_min ?? item.estimated_time
    const duration =
      typeof durationRaw === 'number'
        ? `约 ${durationRaw} 分钟`
        : durationRaw != null && String(durationRaw).trim()
          ? String(durationRaw)
          : ''
    const costRaw = item.cost_cny ?? item.price_cny ?? item.price ?? item.estimated_cost
    const costText =
      typeof costRaw === 'number'
        ? `¥${Math.round(costRaw)}`
        : costRaw != null && String(costRaw).trim()
          ? String(costRaw)
          : ''
    const detail = String(
      item.advice ?? item.summary ?? item.description ?? item.tips ?? item.notes ?? '',
    )
    return {
      title: mode,
      route,
      duration,
      costText,
      detail,
    }
  })
})

function getPriceSourceLabel(source: PriceSource): string {
  if (source === 'amap_verified') return '高德核验'
  if (source === 'llm_estimated') return '智能估算'
  return '基准参考'
}

function getPriceConfidenceMeta(confidence: PriceConfidence): {
  label: string
  badgeClass: string
} {
  if (confidence === 'high') {
    return {
      label: '高可信',
      badgeClass: 'border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]',
    }
  }
  if (confidence === 'medium') {
    return {
      label: '中可信',
      badgeClass: 'border-[#FDE68A] bg-[#FEF3C7] text-[#92400E]',
    }
  }
  return {
    label: '待核实',
    badgeClass: 'border-[#CBD5E1] bg-[#F1F5F9] text-[#475569]',
  }
}

function handleOriginSubmit(): void {
  const city = originInput.value.trim()
  if (!city || props.updating) return
  emit('update-origin', city, saveToPreferences.value)
}
</script>

<template>
  <section class="flex h-full flex-col gap-4 overflow-y-auto p-4" aria-label="出行与住宿明细">
    <div
      v-if="!itinerary"
      class="flex flex-1 flex-col items-center justify-center rounded-xl border border-dashed border-[#CBD5E1] bg-[#F8FAFC] px-6 py-12 text-center"
    >
      <span
        class="mb-3 flex h-11 w-11 items-center justify-center rounded-full border border-[#E2E8F0] bg-white text-[#0F766E]"
      >
        <Train class="h-5 w-5" aria-hidden="true" />
      </span>
      <p class="text-sm font-semibold text-[#0F172A]">暂无出行与住宿信息</p>
      <p class="mt-1 max-w-xs text-xs text-[#475569]">
        生成行程后，这里将展示城际交通建议、枢纽换乘提示、住宿锚点以及逐日预算拆解。
      </p>
    </div>

    <template v-else>
      <!-- 出发地一键补全 / 修改卡片 -->
      <div
        class="rounded-xl border p-4"
        :class="
          currentOriginCity
            ? 'border-[#E2E8F0] bg-white'
            : 'border-[#FDE68A] bg-[#FFFBEB]'
        "
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <Compass
              class="h-4 w-4"
              :class="currentOriginCity ? 'text-[#0F766E]' : 'text-[#B45309]'"
              aria-hidden="true"
            />
            <div>
              <h3 class="text-sm font-semibold text-[#0F172A]">
                {{
                  currentOriginCity
                    ? `出发城市：${currentOriginCity} → ${itinerary.request.destination}`
                    : '补充出发城市以获取城际交通与成本估算'
                }}
              </h3>
              <p v-if="!currentOriginCity" class="mt-0.5 text-xs text-[#92400E]">
                当前行程尚未指定出发地，一键补全即可计算高铁/航班衔接方案（无需重跑全流程）。
              </p>
            </div>
          </div>

          <button
            v-if="currentOriginCity && !showOriginForm"
            type="button"
            data-testid="edit-origin-btn"
            class="cursor-pointer rounded-lg border border-[#E2E8F0] bg-white px-2.5 py-1 text-xs font-medium text-[#0F172A] transition-colors hover:bg-[#F8FAFC] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
            @click="editingExistingOrigin = true"
          >
            修改出发地
          </button>
        </div>

        <form
          v-if="showOriginForm"
          data-testid="origin-form"
          class="mt-3 space-y-2.5"
          @submit.prevent="handleOriginSubmit"
        >
          <div class="flex flex-col gap-2 sm:flex-row">
            <input
              v-model="originInput"
              type="text"
              data-testid="origin-city-input"
              placeholder="输入出发城市，例如：上海、南京"
              aria-label="出发城市"
              class="flex-1 rounded-lg border border-[#CBD5E1] bg-white px-3 py-1.5 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#0F766E] focus:outline-none focus:ring-2 focus:ring-[#0F766E]/20"
            />
            <div class="flex items-center gap-1.5">
              <button
                type="submit"
                :disabled="!originInput.trim() || updating"
                class="inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-lg bg-[#0F766E] px-3.5 py-1.5 text-xs font-medium text-white transition-colors hover:bg-[#115E59] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
              >
                <Loader2 v-if="updating" class="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                <CheckCircle2 v-else class="h-3.5 w-3.5" aria-hidden="true" />
                <span>{{ updating ? '更新中...' : '确认出发地' }}</span>
              </button>
              <button
                v-if="currentOriginCity"
                type="button"
                :disabled="updating"
                class="cursor-pointer rounded-lg border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs text-[#475569] hover:text-[#0F172A] disabled:cursor-not-allowed disabled:opacity-50"
                @click="editingExistingOrigin = false"
              >
                取消
              </button>
            </div>
          </div>

          <label class="inline-flex cursor-pointer items-center gap-2 text-xs text-[#475569]">
            <input
              v-model="saveToPreferences"
              type="checkbox"
              data-testid="save-origin-pref-checkbox"
              class="h-3.5 w-3.5 rounded border-[#CBD5E1] text-[#0F766E] focus:ring-[#0F766E]"
            />
            <span>同时保存为我的默认常驻出发城市</span>
          </label>
        </form>
      </div>

      <!-- 城际交通与枢纽换乘 -->
      <section
        v-if="itinerary.logistics"
        class="rounded-xl border border-[#E2E8F0] bg-white p-4"
        aria-label="城际交通与换乘建议"
      >
        <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-1.5 text-sm font-semibold text-[#0F172A]">
            <Train class="h-4 w-4 text-[#0F766E]" aria-hidden="true" />
            <span>城际交通方案</span>
          </div>
          <span
            v-if="itinerary.logistics.estimated_intercity_cost_cny > 0"
            class="tabular-nums rounded-full border border-[#CCFBF1] bg-[#F0FDFA] px-2.5 py-0.5 text-xs font-semibold text-[#115E59]"
          >
            预估城际交通 ¥{{ Math.round(itinerary.logistics.estimated_intercity_cost_cny) }}
          </span>
        </div>

        <div v-if="intercityOptions.length > 0" class="grid gap-2.5 sm:grid-cols-2">
          <div
            v-for="(opt, idx) in intercityOptions"
            :key="`${opt.title}-${idx}`"
            class="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex flex-wrap items-center gap-1.5">
                <span class="text-xs font-semibold text-[#0F172A]">{{ opt.title }}</span>
                <span
                  v-if="opt.route"
                  data-testid="intercity-route"
                  class="rounded-full border border-[#E2E8F0] bg-white px-2 py-0.5 text-[11px] font-medium text-[#334155]"
                >
                  {{ opt.route }}
                </span>
              </div>
              <span v-if="opt.costText" class="tabular-nums text-xs font-semibold text-[#0F766E]">
                {{ opt.costText }}
              </span>
            </div>
            <p v-if="opt.duration" class="tabular-nums mt-1 text-[11px] text-[#475569]">
              参考耗时：{{ opt.duration }}
            </p>
            <p
              v-if="opt.detail"
              data-testid="intercity-detail"
              class="mt-1.5 text-xs leading-relaxed text-[#475569]"
            >
              {{ opt.detail }}
            </p>
          </div>
        </div>

        <p
          v-if="itinerary.logistics.hub_transfer_tips"
          class="mt-3 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2 text-xs leading-relaxed text-[#334155]"
        >
          <span class="font-semibold text-[#0F172A]">枢纽换乘提示：</span>
          {{ itinerary.logistics.hub_transfer_tips }}
        </p>
      </section>

      <!-- 住宿锚点 -->
      <section
        v-if="itinerary.hotel_anchor"
        class="rounded-xl border border-[#BFDBFE] bg-white p-4"
        aria-label="推荐住宿锚点"
      >
        <div class="flex flex-wrap items-start justify-between gap-2">
          <div class="flex items-start gap-2.5">
            <span
              class="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[#EFF6FF] text-[#2563EB]"
            >
              <Hotel class="h-4 w-4" aria-hidden="true" />
            </span>
            <div>
              <div class="flex flex-wrap items-center gap-2">
                <h3 class="text-sm font-semibold text-[#0F172A]">
                  {{ itinerary.hotel_anchor.name }}
                </h3>
                <span
                  v-if="itinerary.hotel_anchor.rating != null"
                  class="tabular-nums inline-flex items-center gap-0.5 text-xs font-medium text-[#D97706]"
                >
                  <Star class="h-3.5 w-3.5" aria-hidden="true" />
                  {{ itinerary.hotel_anchor.rating.toFixed(1) }}
                </span>
              </div>
              <p class="mt-0.5 flex items-center gap-1 text-xs text-[#475569]">
                <MapPin class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{{ itinerary.hotel_anchor.address || itinerary.hotel_anchor.city }}</span>
              </p>
            </div>
          </div>

          <div class="text-right">
            <p class="tabular-nums text-sm font-semibold text-[#0F172A]">
              {{ formatHotelPrice(itinerary.hotel_anchor).priceText }}
            </p>
            <div class="mt-1 flex items-center justify-end gap-1.5">
              <span class="rounded border border-[#E2E8F0] bg-[#F8FAFC] px-1.5 py-0.5 text-[11px] text-[#475569]">
                {{ formatHotelPrice(itinerary.hotel_anchor).sourceLabel }}
              </span>
              <span
                class="rounded border px-1.5 py-0.5 text-[11px] font-medium"
                :class="getPriceConfidenceMeta(itinerary.hotel_anchor.price_confidence).badgeClass"
              >
                {{ getPriceConfidenceMeta(itinerary.hotel_anchor.price_confidence).label }}
              </span>
            </div>
          </div>
        </div>

        <div
          v-if="hotelLinks.amapUrl || hotelLinks.bookingUrl"
          class="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-[#E2E8F0] pt-2.5 text-xs"
        >
          <span class="text-[11px] text-[#64748B]">具体房态与实时挂牌价以预订页为准</span>
          <div class="flex flex-wrap items-center gap-2">
            <a
              v-if="hotelLinks.amapUrl"
              :href="hotelLinks.amapUrl"
              target="_blank"
              rel="noopener noreferrer"
              data-testid="hotel-amap-link"
              class="inline-flex items-center gap-1 rounded-lg border border-[#CBD5E1] bg-white px-2.5 py-1 text-xs font-medium text-[#0F766E] transition-colors hover:bg-[#F0FDFA] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0F766E]"
            >
              <ExternalLink class="h-3.5 w-3.5" aria-hidden="true" />
              <span>高德地图详情</span>
            </a>
            <a
              v-if="hotelLinks.bookingUrl"
              :href="hotelLinks.bookingUrl"
              target="_blank"
              rel="noopener noreferrer"
              data-testid="hotel-booking-link"
              class="inline-flex items-center gap-1 rounded-lg border border-[#BFDBFE] bg-[#EFF6FF] px-2.5 py-1 text-xs font-medium text-[#1D4ED8] transition-colors hover:bg-[#DBEAFE] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2563EB]"
            >
              <ExternalLink class="h-3.5 w-3.5" aria-hidden="true" />
              <span>携程查实时房价</span>
            </a>
          </div>
        </div>
      </section>

      <!-- 费用汇总与按日明细 -->
      <section class="rounded-xl border border-[#E2E8F0] bg-white p-4" aria-label="行程费用拆解">
        <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-1.5 text-sm font-semibold text-[#0F172A]">
            <Wallet class="h-4 w-4 text-[#0F766E]" aria-hidden="true" />
            <span>费用预估与可信度明细</span>
          </div>

          <div class="tabular-nums flex flex-wrap items-center gap-3 text-xs">
            <span class="text-[#475569]">
              合计预估：<strong data-testid="logistics-grand-total" class="text-sm text-[#0F172A]">¥{{ Math.round(estimatedGrandTotal) }}</strong>
            </span>
            <span
              v-if="itinerary.request.budget_cny && effectiveBudgetTotal != null"
              data-testid="logistics-budget-badge"
              class="rounded-full border px-2 py-0.5 text-[11px] font-medium"
              :class="
                estimatedGrandTotal <= effectiveBudgetTotal
                  ? 'border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]'
                  : 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]'
              "
            >
              <template
                v-if="
                  itinerary.request.budget_scope === 'per_person' &&
                  itinerary.request.traveler_count > 1
                "
              >
                预算上限 ¥{{ Math.round(effectiveBudgetTotal) }}（人均 ¥{{
                  Math.round(itinerary.request.budget_cny)
                }}
                × {{ itinerary.request.traveler_count }} 人）
              </template>
              <template v-else>
                预算上限 ¥{{ Math.round(effectiveBudgetTotal) }}
                ({{ itinerary.request.budget_scope === 'per_person' ? '人均' : '总计' }})
              </template>
            </span>
          </div>
        </div>

        <div class="space-y-2.5">
          <!-- 住宿预估分项 -->
          <div
            v-if="itinerary.hotel_anchor && hotelTotalCost > 0"
            data-testid="cost-hotel-row"
            class="rounded-lg border border-[#BFDBFE] bg-[#EFF6FF]/50 p-3"
          >
            <div class="flex flex-wrap items-center justify-between gap-2 text-xs font-semibold text-[#0F172A]">
              <span class="inline-flex items-center gap-1.5">
                <Hotel class="h-3.5 w-3.5 text-[#2563EB]" aria-hidden="true" />
                <span>住宿预估（{{ hotelNights }} 晚 × {{ hotelRooms }} 间）</span>
              </span>
              <span class="tabular-nums text-[#1D4ED8]">¥{{ Math.round(hotelTotalCost) }}</span>
            </div>
            <div class="mt-1.5 flex flex-wrap items-center justify-between gap-2 text-xs text-[#334155]">
              <span class="truncate">{{ itinerary.hotel_anchor.name }}</span>
              <div class="flex shrink-0 items-center gap-1.5">
                <span class="rounded border border-[#E2E8F0] bg-white px-1.5 py-0.5 text-[11px] text-[#475569]">
                  {{ formatHotelPrice(itinerary.hotel_anchor).sourceLabel }}
                </span>
                <span
                  class="rounded border px-1.5 py-0.5 text-[11px] font-medium"
                  :class="getPriceConfidenceMeta(itinerary.hotel_anchor.price_confidence).badgeClass"
                >
                  {{ getPriceConfidenceMeta(itinerary.hotel_anchor.price_confidence).label }}
                </span>
              </div>
            </div>
          </div>

          <!-- 城际交通预估分项 -->
          <div
            v-if="intercityCost > 0"
            data-testid="cost-intercity-row"
            class="flex items-center justify-between rounded-lg border border-[#CCFBF1] bg-[#F0FDFA]/60 px-3 py-2 text-xs font-semibold text-[#0F172A]"
          >
            <span class="inline-flex items-center gap-1.5">
              <Train class="h-3.5 w-3.5 text-[#0F766E]" aria-hidden="true" />
              <span>城际往返交通预估（{{ itinerary.request.traveler_count }} 人）</span>
            </span>
            <span class="tabular-nums text-[#0F766E]">¥{{ Math.round(intercityCost) }}</span>
          </div>
          <div
            v-for="day in itinerary.days"
            :key="`cost-${day.day_index}`"
            class="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3"
          >
            <div class="flex items-center justify-between text-xs font-semibold text-[#0F172A]">
              <span class="tabular-nums">Day {{ day.day_index }} · {{ day.theme }}</span>
              <span class="tabular-nums text-[#0F766E]">¥{{ Math.round(day.estimated_cost_cny) }}</span>
            </div>

            <ul class="mt-2 space-y-1.5">
              <li
                v-for="(stop, idx) in day.stops"
                :key="`cost-stop-${day.day_index}-${stop.poi.poi_id}-${idx}`"
                class="flex flex-wrap items-center justify-between gap-2 text-xs text-[#334155]"
              >
                <div class="flex min-w-0 items-center gap-1.5">
                  <Receipt class="h-3 w-3 shrink-0 text-[#64748B]" aria-hidden="true" />
                  <span class="truncate">{{ stop.poi.name }}</span>
                </div>
                <div class="flex shrink-0 items-center gap-1.5">
                  <span class="rounded border border-[#E2E8F0] bg-white px-1.5 py-0.5 text-[11px] text-[#475569]">
                    {{ getPriceSourceLabel(stop.poi.price_source) }}
                  </span>
                  <span
                    class="rounded border px-1.5 py-0.5 text-[11px] font-medium"
                    :class="getPriceConfidenceMeta(stop.poi.price_confidence).badgeClass"
                  >
                    {{ getPriceConfidenceMeta(stop.poi.price_confidence).label }}
                  </span>
                  <span class="tabular-nums w-14 text-right font-medium text-[#0F172A]">
                    {{
                      stop.poi.estimated_cost_cny > 0
                        ? `¥${Math.round(stop.poi.estimated_cost_cny)}`
                        : '免费'
                    }}
                  </span>
                </div>
              </li>
            </ul>
          </div>
        </div>

        <p class="mt-3 flex items-center gap-1.5 text-[11px] text-[#64748B]">
          <ShieldAlert class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>票价与餐饮费用结合高德核验与模型经验估算，实际支出请以现场及实时订单为准。</span>
        </p>
      </section>
    </template>
  </section>
</template>
