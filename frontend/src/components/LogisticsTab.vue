<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ExternalLink, Star } from 'lucide-vue-next'
import type {
  PriceConfidence,
  PriceSource,
  TripItinerary,
} from '../types/api'
import { formatHotelPrice, resolveHotelLinks, type HotelLinks } from '../utils/safeRender'
import Annotation from './ui/Annotation.vue'
import InkButton from './ui/InkButton.vue'
import PaperCard from './ui/PaperCard.vue'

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

const hotelCheckDates = computed<{ checkIn?: string; checkOut?: string }>(() => {
  const startRaw = props.itinerary?.request.start_date?.trim()
  if (!startRaw || !/^\d{4}-\d{2}-\d{2}$/.test(startRaw)) {
    return {}
  }
  const days = Math.max(1, props.itinerary?.days.length || props.itinerary?.request.days || 1)
  const nights = Math.max(1, days - 1)
  const dt = new Date(`${startRaw}T00:00:00`)
  if (Number.isNaN(dt.getTime())) {
    return { checkIn: startRaw }
  }
  dt.setDate(dt.getDate() + nights)
  const yyyy = dt.getFullYear()
  const mm = String(dt.getMonth() + 1).padStart(2, '0')
  const dd = String(dt.getDate()).padStart(2, '0')
  return { checkIn: startRaw, checkOut: `${yyyy}-${mm}-${dd}` }
})

const hotelLinks = computed<HotelLinks>(() => {
  if (!props.itinerary?.hotel_anchor) {
    return { amapUrl: null, bookingUrl: null }
  }
  return resolveHotelLinks(props.itinerary.hotel_anchor, hotelCheckDates.value)
})

const showOriginForm = computed<boolean>(
  () => !currentOriginCity.value || editingExistingOrigin.value,
)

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

const ticketTotalCost = computed<number>(() => {
  if (!props.itinerary) return 0
  const fromMetrics = props.itinerary.metrics?.estimated_ticket_cost_cny
  if (typeof fromMetrics === 'number' && Number.isFinite(fromMetrics) && fromMetrics >= 0) {
    return fromMetrics
  }
  let sum = 0
  for (const day of props.itinerary.days) {
    for (const stop of day.stops) {
      if (stop.meal_slot === null && stop.poi.category !== 'food' && stop.poi.category !== 'hotel') {
        sum += stop.poi.estimated_cost_cny || 0
      }
    }
  }
  return sum
})

const mealTotalCost = computed<number>(() => {
  if (!props.itinerary) return 0
  const fromMetrics = props.itinerary.metrics?.estimated_meal_cost_cny
  if (typeof fromMetrics === 'number' && Number.isFinite(fromMetrics) && fromMetrics >= 0) {
    return fromMetrics
  }
  let sum = 0
  for (const day of props.itinerary.days) {
    for (const stop of day.stops) {
      if (stop.meal_slot !== null || stop.poi.category === 'food') {
        sum += stop.poi.estimated_cost_cny || 0
      }
    }
  }
  return sum
})

const transitTotalCost = computed<number>(() => {
  const fromMetrics = props.itinerary?.metrics?.estimated_transit_cost_cny
  if (typeof fromMetrics === 'number' && Number.isFinite(fromMetrics) && fromMetrics >= 0) {
    return fromMetrics
  }
  return 0
})

const totalDaysCost = computed<number>(() => {
  if (!props.itinerary) return 0
  return props.itinerary.days.reduce((sum, day) => sum + (day.estimated_cost_cny || 0), 0)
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

const isOverBudget = computed<boolean>(() => {
  if (effectiveBudgetTotal.value === null) return false
  return estimatedGrandTotal.value > effectiveBudgetTotal.value
})

interface CostSegment {
  key: string
  label: string
  amount: number
  color: string
  pct: number
}

const costBreakdownSegments = computed<CostSegment[]>(() => {
  const raw: Array<{ key: string; label: string; amount: number; color: string }> = [
    { key: 'hotel', label: '住宿', amount: hotelTotalCost.value, color: '#25455C' },
    { key: 'ticket', label: '门票', amount: ticketTotalCost.value, color: '#B8321F' },
    { key: 'meal', label: '餐饮', amount: mealTotalCost.value, color: '#C58A1E' },
    { key: 'transit', label: '市内交通', amount: transitTotalCost.value, color: '#5A7A3A' },
    { key: 'intercity', label: '城际往返', amount: intercityCost.value, color: '#6B6254' },
  ]
  const sumParts = raw.reduce((s, item) => s + item.amount, 0)
  const denom = Math.max(1, sumParts, estimatedGrandTotal.value)
  return raw
    .filter((item) => item.amount > 0)
    .map((item) => ({
      ...item,
      pct: Number(((item.amount / denom) * 100).toFixed(2)),
    }))
})

const budgetTickLeftPct = computed<number | null>(() => {
  if (effectiveBudgetTotal.value === null || estimatedGrandTotal.value <= 0) return null
  const denom = Math.max(estimatedGrandTotal.value, effectiveBudgetTotal.value)
  return Math.min(99, Math.max(4, Math.round((effectiveBudgetTotal.value / denom) * 100)))
})

interface NormalizedIntercityOption {
  title: string
  fromCity: string
  toCity: string
  duration: string
  schedule: string
  costText: string
  detail: string
}

const intercityOptions = computed<NormalizedIntercityOption[]>(() => {
  const rawList = props.itinerary?.logistics?.intercity_options ?? []
  return rawList.map((item, idx) => {
    const mode = String(item.mode ?? item.type ?? item.name ?? item.title ?? `方案 ${idx + 1}`)
    const fromCity = item.from != null ? String(item.from).trim() : ''
    const toCity = item.to != null ? String(item.to).trim() : ''
    const durationRaw = item.duration ?? item.duration_min ?? item.estimated_time
    const duration =
      typeof durationRaw === 'number'
        ? `约 ${durationRaw} 分钟`
        : durationRaw != null && String(durationRaw).trim()
          ? String(durationRaw)
          : ''
    const scheduleRaw = item.frequency ?? item.train_no ?? item.flight_no ?? item.schedule
    const schedule = scheduleRaw != null ? String(scheduleRaw).trim() : ''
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
      fromCity,
      toCity,
      duration,
      schedule,
      costText,
      detail,
    }
  })
})

function getPriceSourceLabel(source: PriceSource): string {
  if (source === 'ctrip_reference') return '携程参考'
  if (source === 'amap_verified') return '高德核验'
  if (source === 'llm_estimated') return '智能估算'
  return '基准参考'
}

function getPriceConfidenceLabel(confidence: PriceConfidence): string {
  if (confidence === 'high') return '高可信'
  if (confidence === 'medium') return '中可信'
  return '待核实'
}

function getAnchorChainBrand(): string | null {
  const meta = props.itinerary?.hotel_anchor?.raw_metadata ?? {}
  const brand = typeof meta.chain_brand === 'string' ? meta.chain_brand.trim() : ''
  if (brand) return `连锁 · ${brand}`
  if (meta.is_chain_hotel === true) return '连锁酒店'
  return null
}

function getAnchorRatingDisplay(): string {
  const hotel = props.itinerary?.hotel_anchor
  if (!hotel) return '—'
  const meta = hotel.raw_metadata ?? {}
  const ratingSource = typeof meta.rating_source === 'string' ? meta.rating_source : ''
  const ctripRating = typeof meta.ctrip_rating === 'number' ? meta.ctrip_rating : null
  if (ratingSource === 'ctrip' || ctripRating !== null) {
    const val = ctripRating ?? hotel.rating
    return val != null ? `携程 ${val.toFixed(1)}` : '携程推荐'
  }
  if (ratingSource === 'amap') {
    return '待查携程评分'
  }
  return hotel.rating != null ? hotel.rating.toFixed(1) : '—'
}

function handleOriginSubmit(): void {
  const city = originInput.value.trim()
  if (!city || props.updating) return
  emit('update-origin', city, saveToPreferences.value)
}
</script>

<template>
  <section class="flex flex-col gap-5 px-5 py-4" aria-label="出行与住宿明细">
    <!-- 空态 -->
    <div
      v-if="!itinerary"
      class="flex flex-col items-center justify-center rounded-[4px] border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] px-6 py-10 text-center"
    >
      <p class="font-serif-journal text-base font-semibold text-[var(--color-ink-900)]">
        暂无出行与住宿信息
      </p>
      <p class="mt-1.5 text-[13px] text-[var(--color-ink-500)]">
        生成行程后，这里将展示城际车票、住宿锚点与逐日预算账本。
      </p>
    </div>

    <template v-else>
      <!-- 出发城市行内编辑卡（更新中顶部 2px 朱砂进度线，无转圈） -->
      <div class="relative overflow-hidden rounded-[4px] border border-[var(--color-paper-300)] bg-[var(--color-paper-50)] p-4">
        <div
          v-if="props.updating"
          class="journal-animate-ink-bar absolute top-0 right-0 left-0 h-0.5 bg-[var(--color-vermilion-600)]"
          aria-hidden="true"
        />

        <div class="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 class="font-serif-journal text-sm font-semibold text-[var(--color-ink-900)]">
              {{
                currentOriginCity
                  ? `出发地：${currentOriginCity} → ${itinerary.request.destination}`
                  : '补充出发城市，测算城际交通'
              }}
            </h3>
            <p v-if="!currentOriginCity" class="font-hand-journal mt-1 text-xs text-[var(--color-ink-500)]">
              补全出发城市即可计算高铁或航班衔接方案，无需重跑全流程。
            </p>
          </div>

          <InkButton
            v-if="currentOriginCity && !showOriginForm"
            size="sm"
            data-testid="edit-origin-btn"
            @click="editingExistingOrigin = true"
          >
            修改出发地
          </InkButton>
        </div>

        <form
          v-if="showOriginForm"
          data-testid="origin-form"
          class="mt-3 space-y-2.5"
          @submit.prevent="handleOriginSubmit"
        >
          <div class="flex flex-col gap-2 sm:flex-row sm:items-center">
            <input
              v-model="originInput"
              type="text"
              data-testid="origin-city-input"
              placeholder="输入出发城市，如：上海、南京"
              aria-label="出发城市"
              class="lined-input h-8 flex-1 px-1 text-[13px] text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)]"
            />
            <div class="flex items-center gap-2">
              <InkButton
                type="submit"
                variant="primary"
                size="sm"
                :disabled="!originInput.trim() || updating"
              >
                {{ updating ? '更新中…' : '确认出发地' }}
              </InkButton>
              <InkButton
                v-if="currentOriginCity"
                size="sm"
                :disabled="updating"
                @click="editingExistingOrigin = false"
              >
                取消
              </InkButton>
            </div>
          </div>

          <label class="inline-flex cursor-pointer items-center gap-1.5 text-xs text-[var(--color-ink-700)]">
            <input
              v-model="saveToPreferences"
              type="checkbox"
              data-testid="save-origin-pref-checkbox"
              class="h-3.5 w-3.5 accent-[var(--color-vermilion-600)]"
            />
            <span>同时保存到偏好</span>
          </label>
        </form>
      </div>

      <!-- 城际交通：车票样式小卡 -->
      <section v-if="itinerary.logistics" class="space-y-2.5" aria-label="城际交通与换乘建议">
        <div class="flex items-baseline justify-between gap-2">
          <h3 class="font-serif-journal text-base font-semibold text-[var(--color-ink-900)]">
            城际交通
          </h3>
          <span
            v-if="itinerary.logistics.estimated_intercity_cost_cny > 0"
            class="font-mono-id tabular-nums text-xs text-[var(--color-ink-700)]"
          >
            预估 ¥{{ Math.round(itinerary.logistics.estimated_intercity_cost_cny) }}
          </span>
        </div>

        <div v-if="intercityOptions.length > 0" class="space-y-2">
          <div
            v-for="(opt, idx) in intercityOptions"
            :key="`${opt.title}-${idx}`"
            class="paper-double-border rounded-[4px] bg-[var(--color-paper-50)] p-3"
          >
            <div class="flex items-center justify-between gap-3">
              <!-- 左：出发 -> 到达 -->
              <div class="min-w-0">
                <p
                  v-if="opt.fromCity || opt.toCity"
                  data-testid="intercity-route"
                  class="font-serif-journal text-sm font-semibold text-[var(--color-ink-900)]"
                >
                  {{ opt.fromCity && opt.toCity ? `${opt.fromCity} → ${opt.toCity}` : opt.fromCity || opt.toCity }}
                </p>
                <p v-else class="font-serif-journal text-sm font-semibold text-[var(--color-ink-900)]">
                  {{ opt.title }}
                </p>
              </div>

              <!-- 中：方式 / 时长 / 班次 -->
              <div class="font-mono-id flex flex-wrap items-center gap-2 text-xs text-[var(--color-ink-700)]">
                <span class="font-sans">{{ opt.title }}</span>
                <span v-if="opt.duration">· {{ opt.duration }}</span>
                <span v-if="opt.schedule">· {{ opt.schedule }}</span>
              </div>

              <!-- 右：等宽价格 -->
              <span
                v-if="opt.costText"
                class="font-mono-id tabular-nums shrink-0 text-sm font-semibold text-[var(--color-vermilion-600)]"
              >
                {{ opt.costText }}
              </span>
            </div>

            <p
              v-if="opt.detail"
              data-testid="intercity-detail"
              class="mt-1.5 border-t border-dashed border-[var(--color-paper-200)] pt-1.5 text-xs text-[var(--color-ink-500)]"
            >
              {{ opt.detail }}
            </p>
          </div>
        </div>

        <Annotation v-if="itinerary.logistics.hub_transfer_tips" tone="info">
          枢纽换乘：{{ itinerary.logistics.hub_transfer_tips }}
        </Annotation>
      </section>

      <!-- 住宿锚点大票据 -->
      <section v-if="itinerary.hotel_anchor" class="space-y-2" aria-label="推荐住宿锚点">
        <h3 class="font-serif-journal text-base font-semibold text-[var(--color-ink-900)]">住宿锚点</h3>

        <PaperCard variant="ticket" padding="md">
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="min-w-0 flex-1 space-y-1">
              <div class="flex flex-wrap items-center gap-2">
                <h4 class="font-serif-journal text-base font-semibold text-[var(--color-ink-900)]">
                  {{ itinerary.hotel_anchor.name }}
                </h4>
                <span class="font-mono-id tabular-nums inline-flex items-center gap-0.5 text-xs text-[var(--color-ink-700)]">
                  <Star class="h-3 w-3 text-[var(--color-ochre-500)]" :stroke-width="1.5" aria-hidden="true" />
                  <span>{{ getAnchorRatingDisplay() }}</span>
                </span>
                <span
                  v-if="getAnchorChainBrand()"
                  class="rounded-[2px] border border-[var(--color-indigo-500)]/40 bg-[var(--color-paper-100)] px-1.5 py-0.5 text-[11px] text-[var(--color-indigo-700)]"
                >
                  {{ getAnchorChainBrand() }}
                </span>
              </div>
              <p class="text-xs text-[var(--color-ink-500)]">
                {{ itinerary.hotel_anchor.address || itinerary.hotel_anchor.city }}
              </p>
            </div>

            <div class="text-right">
              <p class="font-mono-id tabular-nums text-sm font-semibold text-[var(--color-ink-900)]">
                {{ formatHotelPrice(itinerary.hotel_anchor).priceText }}<span
                  v-if="itinerary.hotel_anchor.price_source === 'default_heuristic'"
                  class="font-hand-journal ml-0.5 font-normal text-[var(--color-ink-500)]"
                >约</span>
              </p>
              <div class="mt-1 flex items-center justify-end gap-1.5">
                <span
                  class="rounded-[2px] border px-1.5 py-0.5 text-[11px]"
                  :class="
                    itinerary.hotel_anchor.price_source === 'ctrip_reference'
                      ? 'border-solid border-[var(--color-indigo-600)] text-[var(--color-indigo-700)]'
                      : itinerary.hotel_anchor.price_source === 'amap_verified'
                        ? 'border-solid border-[var(--color-moss-600)] text-[var(--color-moss-600)]'
                        : 'border-dashed border-[var(--color-ochre-500)] text-[var(--color-ink-700)]'
                  "
                >
                  {{ formatHotelPrice(itinerary.hotel_anchor).sourceLabel }}
                </span>
                <span
                  class="rounded-[2px] border px-1.5 py-0.5 text-[11px]"
                  :class="
                    itinerary.hotel_anchor.price_confidence === 'high'
                      ? 'border-[var(--color-moss-600)] text-[var(--color-moss-600)]'
                      : itinerary.hotel_anchor.price_confidence === 'medium'
                        ? 'border-[var(--color-ochre-500)] text-[var(--color-ink-700)]'
                        : 'border-dashed border-[var(--color-paper-300)] text-[var(--color-ink-500)]'
                  "
                >
                  {{ getPriceConfidenceLabel(itinerary.hotel_anchor.price_confidence) }}
                </span>
              </div>
            </div>
          </div>

          <div
            v-if="hotelLinks.amapUrl || hotelLinks.bookingUrl"
            class="ticket-perforation mt-3 flex flex-wrap items-center justify-between gap-2 pt-3 text-xs"
          >
            <span class="font-hand-journal text-[var(--color-ink-500)]">具体房态与实时挂牌价以预订页为准</span>
            <div class="flex items-center gap-3">
              <a
                v-if="hotelLinks.bookingUrl"
                :href="hotelLinks.bookingUrl"
                target="_blank"
                rel="noopener noreferrer"
                referrerpolicy="no-referrer"
                data-testid="hotel-booking-link"
                class="inline-flex items-center gap-1 font-medium text-[var(--color-indigo-700)] underline underline-offset-2 hover:text-[var(--color-indigo-500)]"
              >
                <span>携程查实时房价</span>
                <ExternalLink class="h-3 w-3" :stroke-width="1.5" aria-hidden="true" />
              </a>
              <a
                v-if="hotelLinks.amapUrl"
                :href="hotelLinks.amapUrl"
                target="_blank"
                rel="noopener noreferrer"
                referrerpolicy="no-referrer"
                data-testid="hotel-amap-link"
                class="inline-flex items-center gap-1 text-[var(--color-ink-500)] underline underline-offset-2 hover:text-[var(--color-ink-700)]"
              >
                <span>高德地图定位</span>
                <ExternalLink class="h-3 w-3" :stroke-width="1.5" aria-hidden="true" />
              </a>
            </div>
          </div>
        </PaperCard>
      </section>

      <!-- 费用拆分：水平堆叠色带 + 预算刻度线 + 账本明细 -->
      <section
        class="rounded-[4px] border border-[var(--color-paper-300)] bg-[var(--color-paper-50)] p-4"
        aria-label="行程费用拆解"
      >
        <div class="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <h3 class="font-serif-journal text-base font-semibold text-[var(--color-ink-900)]">
            费用账本
          </h3>

          <div class="font-mono-id tabular-nums flex flex-wrap items-center gap-2 text-xs">
            <span class="text-[var(--color-ink-700)]">
              合计
              <strong data-testid="logistics-grand-total" class="ml-1 text-base text-[var(--color-ink-900)]">
                ¥{{ Math.round(estimatedGrandTotal) }}
              </strong>
            </span>

            <span
              v-if="itinerary.request.budget_cny && effectiveBudgetTotal != null"
              data-testid="logistics-budget-badge"
              class="rounded-[2px] border px-2 py-0.5 text-xs font-medium"
              :class="
                isOverBudget
                  ? 'border-[var(--color-vermilion-600)] text-[var(--color-vermilion-600)]'
                  : 'border-[var(--color-moss-600)] text-[var(--color-moss-600)]'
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
                预算上限 ¥{{ Math.round(effectiveBudgetTotal) }}（{{
                  itinerary.request.budget_scope === 'per_person' ? '人均' : '总计'
                }}）
              </template>
            </span>
          </div>
        </div>

        <!-- 水平堆叠色带 + 预算刻度线 -->
        <div v-if="costBreakdownSegments.length > 0" class="mb-4 space-y-2">
          <div class="relative pt-3">
            <div class="flex h-3.5 w-full overflow-hidden rounded-[2px] bg-[var(--color-paper-100)]">
              <div
                v-for="seg in costBreakdownSegments"
                :key="seg.key"
                :style="{ width: `${seg.pct}%`, backgroundColor: seg.color }"
                :title="`${seg.label} ¥${Math.round(seg.amount)}`"
              />
            </div>

            <!-- 预算刻度线 -->
            <div
              v-if="budgetTickLeftPct !== null"
              data-testid="logistics-budget-tick"
              class="pointer-events-none absolute top-0 bottom-0 w-0.5"
              :style="{
                left: `${budgetTickLeftPct}%`,
                backgroundColor: isOverBudget ? '#B8321F' : '#1F1B16',
              }"
            >
              <span
                class="font-hand-journal absolute -top-1 left-1.5 whitespace-nowrap text-[11px]"
                :class="isOverBudget ? 'text-[var(--color-vermilion-600)]' : 'text-[var(--color-ink-700)]'"
              >
                {{ isOverBudget ? '已超预算' : '预算线' }}
              </span>
            </div>
          </div>

          <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-[var(--color-ink-700)]">
            <span
              v-for="seg in costBreakdownSegments"
              :key="`leg-${seg.key}`"
              class="font-mono-id tabular-nums inline-flex items-center gap-1.5"
            >
              <span class="h-2 w-2 rounded-[1px]" :style="{ backgroundColor: seg.color }" aria-hidden="true" />
              <span class="font-sans">{{ seg.label }}</span>
              <span>¥{{ Math.round(seg.amount) }}</span>
            </span>
          </div>
        </div>

        <!-- 账本明细 -->
        <div class="space-y-3">
          <div
            v-if="itinerary.hotel_anchor && hotelTotalCost > 0"
            data-testid="cost-hotel-row"
            class="flex items-center justify-between gap-2 border-b border-dashed border-[var(--color-paper-200)] pb-2 text-[13px]"
          >
            <div class="min-w-0">
              <span class="font-medium text-[var(--color-ink-900)]">
                住宿预估（{{ hotelNights }} 晚 × {{ hotelRooms }} 间）
              </span>
              <span class="ml-2 text-xs text-[var(--color-ink-500)]">
                {{ formatHotelPrice(itinerary.hotel_anchor).sourceLabel }}
              </span>
            </div>
            <span class="font-mono-id tabular-nums shrink-0 font-semibold text-[var(--color-ink-900)]">
              ¥{{ Math.round(hotelTotalCost) }}
            </span>
          </div>

          <div
            v-if="intercityCost > 0"
            data-testid="cost-intercity-row"
            class="flex items-center justify-between gap-2 border-b border-dashed border-[var(--color-paper-200)] pb-2 text-[13px]"
          >
            <span class="font-medium text-[var(--color-ink-900)]">
              城际往返交通（{{ itinerary.request.traveler_count }} 人）
            </span>
            <span class="font-mono-id tabular-nums shrink-0 font-semibold text-[var(--color-ink-900)]">
              ¥{{ Math.round(intercityCost) }}
            </span>
          </div>

          <div
            v-for="day in itinerary.days"
            :key="`cost-${day.day_index}`"
            class="space-y-1.5"
          >
            <div class="flex items-center justify-between text-xs font-medium text-[var(--color-ink-700)]">
              <span class="font-serif-journal">Day {{ day.day_index }} · {{ day.theme }}</span>
              <span class="font-mono-id tabular-nums text-[var(--color-ink-900)]">
                ¥{{ Math.round(day.estimated_cost_cny) }}
              </span>
            </div>

            <ul class="divide-y divide-[var(--color-paper-200)] border-l border-[var(--color-paper-200)] pl-3">
              <li
                v-for="(stop, idx) in day.stops"
                :key="`cost-stop-${day.day_index}-${stop.poi.poi_id}-${idx}`"
                class="flex items-center justify-between gap-2 py-1.5 text-xs"
              >
                <span class="min-w-0 flex-1 truncate text-[var(--color-ink-900)]">{{ stop.poi.name }}</span>
                <div class="flex shrink-0 items-center gap-2">
                  <span class="text-[11px] text-[var(--color-ink-500)]">
                    {{ getPriceSourceLabel(stop.poi.price_source) }}
                  </span>
                  <span
                    class="rounded-[2px] border px-1.5 py-0.5 text-[11px]"
                    :class="
                      stop.poi.price_confidence === 'high'
                        ? 'border-[var(--color-moss-600)] text-[var(--color-moss-600)]'
                        : stop.poi.price_confidence === 'medium'
                          ? 'border-[var(--color-ochre-500)] text-[var(--color-ink-700)]'
                          : 'border-dashed border-[var(--color-paper-300)] text-[var(--color-ink-500)]'
                    "
                  >
                    {{ getPriceConfidenceLabel(stop.poi.price_confidence) }}
                  </span>
                  <span
                    class="font-mono-id tabular-nums w-14 text-right font-medium text-[var(--color-ink-900)]"
                    :class="stop.poi.price_confidence === 'low' ? 'underline decoration-dashed underline-offset-2' : ''"
                  >
                    {{
                      stop.poi.estimated_cost_cny > 0
                        ? `¥${Math.round(stop.poi.estimated_cost_cny)}`
                        : '免费'
                    }}<span
                      v-if="stop.poi.price_source === 'default_heuristic' && stop.poi.estimated_cost_cny > 0"
                      class="font-hand-journal ml-0.5 font-normal text-[var(--color-ink-500)]"
                    >约</span>
                  </span>
                </div>
              </li>
            </ul>
          </div>
        </div>

        <!-- 价格置信度图例 -->
        <p class="font-hand-journal mt-4 border-t border-dashed border-[var(--color-paper-200)] pt-2.5 text-xs text-[var(--color-ink-500)]">
          价格置信度：实线为携程参考/高德核验，淡色为智能估算，虚线下划线标「约」为基准参考。
        </p>
      </section>
    </template>
  </section>
</template>
