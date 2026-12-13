<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  Check,
  ExternalLink,
  Loader2,
  MapPin,
  Star,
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
      badgeClass:
        'border-[var(--semantic-positive-border)] bg-[var(--semantic-positive-bg)] text-[var(--semantic-positive)]',
    }
  }
  if (confidence === 'medium') {
    return {
      label: '中可信',
      badgeClass:
        'border-[var(--semantic-warn-border)] bg-[var(--semantic-warn-bg)] text-[var(--semantic-warn)]',
    }
  }
  return {
    label: '待核实',
    badgeClass:
      'border-[var(--border-hairline)] bg-[var(--bg-raised)] text-[var(--ink-secondary)]',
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
    <!-- 安静空态 -->
    <div
      v-if="!itinerary"
      class="flex flex-1 flex-col items-center justify-center rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-6 py-12 text-center shadow-[var(--shadow-subtle)]"
    >
      <svg class="mb-4 h-7 w-40 text-[var(--border-strong)]" viewBox="0 0 160 28" fill="none" aria-hidden="true">
        <path d="M22 18 Q 80 4, 138 18" stroke="currentColor" stroke-width="1.25" stroke-dasharray="4 4" />
        <circle cx="22" cy="18" r="3.5" fill="#FFFFFF" stroke="#0F6E66" stroke-width="1.5" />
        <rect x="134.5" y="14.5" width="7" height="7" rx="1.5" fill="#FFFFFF" stroke="currentColor" stroke-width="1.5" />
      </svg>
      <p class="text-[15px] font-semibold text-[var(--ink-primary)]">暂无出行与住宿信息</p>
      <p class="mt-1.5 max-w-sm text-[13px] leading-[1.6] text-[var(--ink-secondary)]">
        生成行程后，这里将展示城际交通建议、枢纽换乘提示、住宿锚点与逐日预算拆解。
      </p>
    </div>

    <template v-else>
      <!-- 出发地一键补全 / 修改卡片（取消整卡涂黄，仅以左侧色条提示） -->
      <div
        class="rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-subtle)]"
        :class="!currentOriginCity ? 'border-l-2 border-l-[var(--semantic-warn)]' : ''"
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 class="text-[15px] font-semibold text-[var(--ink-primary)]">
              {{
                currentOriginCity
                  ? `出发城市：${currentOriginCity} → ${itinerary.request.destination}`
                  : '补充出发城市以获取城际交通与成本估算'
              }}
            </h3>
            <p v-if="!currentOriginCity" class="mt-1 text-[13px] text-[var(--ink-secondary)]">
              当前行程尚未指定出发地，补全后将直接计算高铁与航班衔接方案，无需重跑全流程。
            </p>
          </div>

          <button
            v-if="currentOriginCity && !showOriginForm"
            type="button"
            data-testid="edit-origin-btn"
            class="ui-transition ui-press h-8 cursor-pointer rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-xs font-medium text-[var(--ink-primary)] hover:bg-[var(--bg-raised)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            @click="editingExistingOrigin = true"
          >
            修改出发地
          </button>
        </div>

        <form
          v-if="showOriginForm"
          data-testid="origin-form"
          class="mt-4 space-y-3"
          @submit.prevent="handleOriginSubmit"
        >
          <div class="flex flex-col gap-2 sm:flex-row">
            <input
              v-model="originInput"
              type="text"
              data-testid="origin-city-input"
              placeholder="输入出发城市，如：上海、南京"
              aria-label="出发城市"
              class="ui-transition h-9 flex-1 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-[13px] text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--accent)] focus:outline-none focus:ring-2 focus:ring-[var(--accent)]/20"
            />
            <div class="flex items-center gap-2">
              <button
                type="submit"
                :disabled="!originInput.trim() || updating"
                class="ui-transition ui-press inline-flex h-9 cursor-pointer items-center justify-center gap-1.5 rounded-[8px] bg-[var(--accent)] px-4 text-[13px] font-medium text-white hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
              >
                <Loader2 v-if="updating" class="h-4 w-4 animate-spin" :stroke-width="1.5" aria-hidden="true" />
                <Check v-else class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
                <span>{{ updating ? '更新中…' : '确认出发地' }}</span>
              </button>
              <button
                v-if="currentOriginCity"
                type="button"
                :disabled="updating"
                class="ui-transition h-9 cursor-pointer rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-[13px] text-[var(--ink-secondary)] hover:bg-[var(--bg-raised)] hover:text-[var(--ink-primary)] disabled:cursor-not-allowed disabled:opacity-50"
                @click="editingExistingOrigin = false"
              >
                取消
              </button>
            </div>
          </div>

          <label class="inline-flex cursor-pointer items-center gap-2 text-xs text-[var(--ink-secondary)]">
            <input
              v-model="saveToPreferences"
              type="checkbox"
              data-testid="save-origin-pref-checkbox"
              class="h-4 w-4 rounded accent-[var(--accent)] focus:ring-[var(--accent)]"
            />
            <span>同时保存为默认常驻出发城市</span>
          </label>
        </form>
      </div>

      <!-- 城际交通与枢纽换乘 -->
      <section
        v-if="itinerary.logistics"
        class="rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-subtle)]"
        aria-label="城际交通与换乘建议"
      >
        <div class="mb-4 flex flex-wrap items-center justify-between gap-2">
          <h3 class="text-[15px] font-semibold text-[var(--ink-primary)]">城际交通方案</h3>
          <span
            v-if="itinerary.logistics.estimated_intercity_cost_cny > 0"
            class="font-mono-num tabular-nums text-[13px] font-medium text-[var(--accent)]"
          >
            预估城际交通 ¥{{ Math.round(itinerary.logistics.estimated_intercity_cost_cny) }}
          </span>
        </div>

        <div v-if="intercityOptions.length > 0" class="grid gap-3 sm:grid-cols-2">
          <div
            v-for="(opt, idx) in intercityOptions"
            :key="`${opt.title}-${idx}`"
            class="rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] p-4"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-sm font-semibold text-[var(--ink-primary)]">{{ opt.title }}</span>
                <span
                  v-if="opt.route"
                  data-testid="intercity-route"
                  class="rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 py-0.5 text-xs text-[var(--ink-secondary)]"
                >
                  {{ opt.route }}
                </span>
              </div>
              <span
                v-if="opt.costText"
                class="font-mono-num tabular-nums text-sm font-medium text-[var(--ink-primary)]"
              >
                {{ opt.costText }}
              </span>
            </div>
            <p v-if="opt.duration" class="font-mono-num tabular-nums mt-1.5 text-xs text-[var(--ink-muted)]">
              参考耗时 {{ opt.duration }}
            </p>
            <p
              v-if="opt.detail"
              data-testid="intercity-detail"
              class="mt-2 text-[13px] leading-[1.6] text-[var(--ink-secondary)]"
            >
              {{ opt.detail }}
            </p>
          </div>
        </div>

        <p
          v-if="itinerary.logistics.hub_transfer_tips"
          class="mt-3 rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-4 py-3 text-[13px] leading-[1.6] text-[var(--ink-secondary)]"
        >
          <span class="font-medium text-[var(--ink-primary)]">枢纽换乘提示：</span>
          {{ itinerary.logistics.hub_transfer_tips }}
        </p>
      </section>

      <!-- 住宿锚点（取消整卡亮蓝框，回归统一纸白表面） -->
      <section
        v-if="itinerary.hotel_anchor"
        class="rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-subtle)]"
        aria-label="推荐住宿锚点"
      >
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div class="space-y-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="inline-block h-2 w-2 rounded-[2px] bg-[var(--map-hotel)]" aria-hidden="true" />
              <h3 class="text-[15px] font-semibold text-[var(--ink-primary)]">
                {{ itinerary.hotel_anchor.name }}
              </h3>
              <span
                v-if="itinerary.hotel_anchor.rating != null"
                class="font-mono-num tabular-nums inline-flex items-center gap-1 text-xs font-medium text-[var(--ink-secondary)]"
              >
                <Star class="h-3.5 w-3.5 text-[var(--semantic-warn)]" :stroke-width="1.5" aria-hidden="true" />
                {{ itinerary.hotel_anchor.rating.toFixed(1) }}
              </span>
            </div>
            <p class="flex items-center gap-1.5 text-xs text-[var(--ink-muted)]">
              <MapPin class="h-3.5 w-3.5 shrink-0" :stroke-width="1.5" aria-hidden="true" />
              <span>{{ itinerary.hotel_anchor.address || itinerary.hotel_anchor.city }}</span>
            </p>
          </div>

          <div class="text-right">
            <p class="font-mono-num tabular-nums text-[15px] font-semibold text-[var(--ink-primary)]">
              {{ formatHotelPrice(itinerary.hotel_anchor).priceText }}
            </p>
            <div class="mt-1.5 flex items-center justify-end gap-1.5">
              <span class="rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-2 py-0.5 text-xs text-[var(--ink-secondary)]">
                {{ formatHotelPrice(itinerary.hotel_anchor).sourceLabel }}
              </span>
              <span
                class="rounded-[4px] border px-2 py-0.5 text-xs font-medium"
                :class="getPriceConfidenceMeta(itinerary.hotel_anchor.price_confidence).badgeClass"
              >
                {{ getPriceConfidenceMeta(itinerary.hotel_anchor.price_confidence).label }}
              </span>
            </div>
          </div>
        </div>

        <div
          v-if="hotelLinks.amapUrl || hotelLinks.bookingUrl"
          class="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-hairline)] pt-3 text-xs"
        >
          <span class="text-[var(--ink-muted)]">具体房态与实时挂牌价以预订页为准</span>
          <div class="flex flex-wrap items-center gap-2">
            <a
              v-if="hotelLinks.amapUrl"
              :href="hotelLinks.amapUrl"
              target="_blank"
              rel="noopener noreferrer"
              data-testid="hotel-amap-link"
              class="ui-transition inline-flex h-8 items-center gap-1.5 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-xs font-medium text-[var(--ink-primary)] hover:border-[var(--accent-border)] hover:text-[var(--accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            >
              <ExternalLink class="h-3.5 w-3.5 text-[var(--ink-muted)]" :stroke-width="1.5" aria-hidden="true" />
              <span>高德地图详情</span>
            </a>
            <a
              v-if="hotelLinks.bookingUrl"
              :href="hotelLinks.bookingUrl"
              target="_blank"
              rel="noopener noreferrer"
              data-testid="hotel-booking-link"
              class="ui-transition inline-flex h-8 items-center gap-1.5 rounded-[8px] border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-xs font-medium text-[var(--ink-primary)] hover:border-[var(--accent-border)] hover:text-[var(--accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            >
              <ExternalLink class="h-3.5 w-3.5 text-[var(--ink-muted)]" :stroke-width="1.5" aria-hidden="true" />
              <span>携程查实时房价</span>
            </a>
          </div>
        </div>
      </section>

      <!-- 费用汇总与按日明细 -->
      <section
        class="rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-subtle)]"
        aria-label="行程费用拆解"
      >
        <div class="mb-4 flex flex-wrap items-center justify-between gap-2">
          <h3 class="text-[15px] font-semibold text-[var(--ink-primary)]">费用预估与可信度明细</h3>

          <div class="font-mono-num tabular-nums flex flex-wrap items-center gap-3 text-xs">
            <span class="text-[var(--ink-secondary)]">
              合计预估
              <strong
                data-testid="logistics-grand-total"
                class="ml-1 text-base font-semibold text-[var(--ink-primary)]"
              >¥{{ Math.round(estimatedGrandTotal) }}</strong>
            </span>
            <span
              v-if="itinerary.request.budget_cny && effectiveBudgetTotal != null"
              data-testid="logistics-budget-badge"
              class="rounded-[6px] border px-2 py-0.5 text-xs font-medium"
              :class="
                estimatedGrandTotal <= effectiveBudgetTotal
                  ? 'border-[var(--semantic-positive-border)] bg-[#ECFDF5] text-[var(--semantic-positive)]'
                  : 'border-[var(--semantic-warn-border)] bg-[var(--semantic-warn-bg)] text-[var(--semantic-warn)]'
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

        <div class="space-y-3">
          <!-- 住宿预估分项 -->
          <div
            v-if="itinerary.hotel_anchor && hotelTotalCost > 0"
            data-testid="cost-hotel-row"
            class="rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] p-4"
          >
            <div class="flex flex-wrap items-center justify-between gap-2 text-[13px] font-medium text-[var(--ink-primary)]">
              <span>住宿预估（{{ hotelNights }} 晚 × {{ hotelRooms }} 间）</span>
              <span class="font-mono-num tabular-nums font-semibold text-[var(--ink-primary)]">
                ¥{{ Math.round(hotelTotalCost) }}
              </span>
            </div>
            <div class="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--ink-secondary)]">
              <span class="truncate">{{ itinerary.hotel_anchor.name }}</span>
              <div class="flex shrink-0 items-center gap-1.5">
                <span class="rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-xs text-[var(--ink-secondary)]">
                  {{ formatHotelPrice(itinerary.hotel_anchor).sourceLabel }}
                </span>
                <span
                  class="rounded-[4px] border px-1.5 py-0.5 text-xs font-medium"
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
            class="flex items-center justify-between rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-4 py-3 text-[13px] font-medium text-[var(--ink-primary)]"
          >
            <span>城际往返交通预估（{{ itinerary.request.traveler_count }} 人）</span>
            <span class="font-mono-num tabular-nums font-semibold text-[var(--ink-primary)]">
              ¥{{ Math.round(intercityCost) }}
            </span>
          </div>

          <!-- 按日明细 -->
          <div
            v-for="day in itinerary.days"
            :key="`cost-${day.day_index}`"
            class="rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] p-4"
          >
            <div class="flex items-center justify-between text-[13px] font-medium text-[var(--ink-primary)]">
              <span class="tabular-nums">Day {{ day.day_index }} · {{ day.theme }}</span>
              <span class="font-mono-num tabular-nums font-semibold text-[var(--ink-primary)]">
                ¥{{ Math.round(day.estimated_cost_cny) }}
              </span>
            </div>

            <ul class="mt-3 divide-y divide-[var(--border-hairline)]">
              <li
                v-for="(stop, idx) in day.stops"
                :key="`cost-stop-${day.day_index}-${stop.poi.poi_id}-${idx}`"
                class="flex flex-wrap items-center justify-between gap-2 py-2 text-[13px] text-[var(--ink-secondary)] first:pt-0 last:pb-0"
              >
                <span class="min-w-0 flex-1 truncate">{{ stop.poi.name }}</span>
                <div class="flex shrink-0 items-center gap-2">
                  <span class="rounded-[4px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-xs text-[var(--ink-muted)]">
                    {{ getPriceSourceLabel(stop.poi.price_source) }}
                  </span>
                  <span
                    class="rounded-[4px] border px-1.5 py-0.5 text-xs font-medium"
                    :class="getPriceConfidenceMeta(stop.poi.price_confidence).badgeClass"
                  >
                    {{ getPriceConfidenceMeta(stop.poi.price_confidence).label }}
                  </span>
                  <span class="font-mono-num tabular-nums w-16 text-right font-medium text-[var(--ink-primary)]">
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

        <p class="mt-4 text-xs text-[var(--ink-muted)]">
          票价与餐饮费用结合高德核验与经验估算，实际支出以现场及实时订单为准。
        </p>
      </section>
    </template>
  </section>
</template>
