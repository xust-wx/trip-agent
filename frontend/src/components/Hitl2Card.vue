<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ChevronDown, ChevronRight, ExternalLink, MapPin } from 'lucide-vue-next'
import type { GroundedPOI, HITL2Payload, POICategory, ResumeStreamRequest } from '../types/api'
import { formatHotelPrice, resolveHotelLinks, type HotelLinks } from '../utils/safeRender'
import Annotation from './ui/Annotation.vue'
import Chip from './ui/Chip.vue'
import InkButton from './ui/InkButton.vue'
import PaperCard from './ui/PaperCard.vue'
import Stamp from './ui/Stamp.vue'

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
  (e: 'submit', payload: ResumeStreamRequest, meta?: { summaryText: string }): void
  (e: 'focus-poi', poiId: string): void
  (e: 'selection-change', sel: { selectedPoiIds: string[]; selectedHotelId: string | null }): void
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

const WEEKDAY_LABELS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

function formatClosedWeekdays(days?: number[]): string {
  if (!Array.isArray(days) || days.length === 0) return ''
  const labels = days
    .filter((d) => Number.isInteger(d) && d >= 0 && d <= 6)
    .map((d) => WEEKDAY_LABELS[d])
  if (labels.length === 0) return ''
  return `${labels.join('/')}闭馆`
}

const selectedPoiIds = ref<string[]>([])
const customPoisList = ref<string[]>([])
const customPoiDraft = ref<string>('')
const selectedHotelId = ref<string>('')
const customHotel = ref<string>('')
const selectedDietary = ref<string[]>([])
const customDietaryDraft = ref<string>('')
const extraDietaryTags = ref<string[]>([])
const reviseOpen = ref<boolean>(false)
const reviseMessage = ref<string>('')
const collapsedGroups = ref<Record<string, boolean>>({})
const submitting = ref<boolean>(false)
const stamped = ref<boolean>(false)

const isLocked = computed<boolean>(() => props.disabled || submitting.value)

watch(
  () => props.payload,
  (next, prev) => {
    submitting.value = false
    stamped.value = false
    reviseOpen.value = false
    const isValidationRetry = Boolean(
      prev && next.validation_errors && next.validation_errors.length > 0,
    )
    if (!isValidationRetry) {
      const initialPois =
        next.selected_poi_ids && next.selected_poi_ids.length > 0
          ? next.selected_poi_ids
          : (next.pois ?? []).map((p) => p.poi_id)
      selectedPoiIds.value = [...initialPois]
      selectedHotelId.value =
        next.selected_hotel_id ?? next.default_hotel_id ?? next.hotels?.[0]?.poi_id ?? ''
      const initialDietary =
        next.selected_dietary && next.selected_dietary.length > 0
          ? next.selected_dietary
          : (next.dietary_options ?? [])
      selectedDietary.value = Array.from(
        new Set(initialDietary.map((item) => item.trim()).filter(Boolean)),
      )
      extraDietaryTags.value = []
      customDietaryDraft.value = ''
      customPoisList.value = Array.isArray(next.custom_pois) ? [...next.custom_pois] : []
      customPoiDraft.value = ''
      customHotel.value = next.custom_hotel ?? ''
    } else {
      const validPoiIds = new Set((next.pois ?? []).map((p) => p.poi_id))
      selectedPoiIds.value = selectedPoiIds.value.filter((id) => validPoiIds.has(id))
    }
    reviseMessage.value = ''
  },
  { immediate: true },
)

watch(
  () => props.disabled,
  (isDisabled) => {
    if (!isDisabled) {
      submitting.value = false
    }
  },
)

watch(
  [selectedPoiIds, selectedHotelId],
  ([poiIds, hotelId]) => {
    emit('selection-change', {
      selectedPoiIds: [...poiIds],
      selectedHotelId: hotelId || null,
    })
  },
  { deep: true, immediate: true },
)

const shouldGroupPois = computed<boolean>(() => (props.payload.pois?.length ?? 0) > 8)

const groupedPois = computed<Array<{ category: POICategory; label: string; items: GroundedPOI[] }>>(() => {
  const groups = new Map<POICategory, GroundedPOI[]>()
  for (const poi of props.payload.pois ?? []) {
    const list = groups.get(poi.category) ?? []
    list.push(poi)
    groups.set(poi.category, list)
  }
  return Array.from(groups.entries()).map(([category, items]) => ({
    category,
    label: CATEGORY_LABELS[category] ?? category,
    items,
  }))
})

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

const customPoiErrors = computed<string[]>(() =>
  (props.payload.validation_errors ?? []).filter(
    (err) => err.includes('景点') || err.includes('POI') || !err.includes('酒店'),
  ),
)

const customHotelErrors = computed<string[]>(() =>
  (props.payload.validation_errors ?? []).filter((err) => err.includes('酒店')),
)

function togglePoi(poiId: string): void {
  if (isLocked.value) return
  if (selectedPoiIds.value.includes(poiId)) {
    selectedPoiIds.value = selectedPoiIds.value.filter((id) => id !== poiId)
  } else {
    selectedPoiIds.value = [...selectedPoiIds.value, poiId]
  }
}

function addCustomPoiFromDraft(): void {
  if (isLocked.value) return
  const parts = customPoiDraft.value
    .split(/[,，\n]+/)
    .map((item) => item.trim())
    .filter(Boolean)
  if (parts.length === 0) return
  const next = new Set(customPoisList.value)
  for (const p of parts) next.add(p)
  customPoisList.value = Array.from(next)
  customPoiDraft.value = ''
}

function removeCustomPoi(name: string): void {
  if (isLocked.value) return
  customPoisList.value = customPoisList.value.filter((item) => item !== name)
}

function toggleDietary(tag: string): void {
  if (isLocked.value) return
  if (selectedDietary.value.includes(tag)) {
    selectedDietary.value = selectedDietary.value.filter((item) => item !== tag)
  } else {
    selectedDietary.value = [...selectedDietary.value, tag]
  }
}

function addCustomDietary(): void {
  if (isLocked.value) return
  const clean = customDietaryDraft.value.trim()
  if (!clean) return
  if (!allDietaryOptions.value.includes(clean)) {
    extraDietaryTags.value = [...extraDietaryTags.value, clean]
  }
  if (!selectedDietary.value.includes(clean)) {
    selectedDietary.value = [...selectedDietary.value, clean]
  }
  customDietaryDraft.value = ''
}

function getHotelLinkPair(hotel: GroundedPOI): HotelLinks {
  return resolveHotelLinks(hotel)
}

function getHotelDistanceText(hotel: GroundedPOI): string | null {
  const raw = hotel.raw_metadata?.distance_center_km ?? hotel.raw_metadata?.distance_km
  if (typeof raw === 'number' && Number.isFinite(raw)) {
    return `距中心 ${raw.toFixed(1)} km`
  }
  return null
}

function getHotelChainBrand(hotel: GroundedPOI): string | null {
  const brand = typeof hotel.raw_metadata?.chain_brand === 'string' ? hotel.raw_metadata.chain_brand.trim() : ''
  if (brand) return `连锁 · ${brand}`
  if (hotel.raw_metadata?.is_chain_hotel === true) return '连锁酒店'
  return null
}

function getHotelRatingDisplay(hotel: GroundedPOI): string {
  const meta = hotel.raw_metadata ?? {}
  const ratingSource = typeof meta.rating_source === 'string' ? meta.rating_source : ''
  const ctripRating = typeof meta.ctrip_rating === 'number' ? meta.ctrip_rating : null
  if (ratingSource === 'ctrip' || ctripRating !== null) {
    const val = ctripRating ?? hotel.rating
    return val != null ? `携程 ★${val.toFixed(1)}` : '携程口碑推荐'
  }
  if (ratingSource === 'amap') {
    return '待查携程评分'
  }
  return hotel.rating != null ? `★${hotel.rating.toFixed(1)}` : '—'
}

function getHotelBadge(hotel: GroundedPOI, idx: number, defaultId: string | null | undefined): string | null {
  const meta = hotel.raw_metadata ?? {}
  const isCtrip = meta.rating_source === 'ctrip' || meta.ctrip_rating != null
  const ctripRating = typeof meta.ctrip_rating === 'number' ? meta.ctrip_rating : hotel.rating
  if (hotel.poi_id === defaultId || idx === 0) {
    return isCtrip ? '携程优选' : '综合优选'
  }
  if (isCtrip && ctripRating != null && ctripRating >= 4.7) return '携程高分'
  if (meta.is_chain_hotel === true) return '品质连锁'
  if (!meta.rating_source && hotel.rating != null && hotel.rating >= 4.7) return '高分口碑'
  if (
    hotel.estimated_cost_cny > 0 &&
    hotel.estimated_cost_cny <= 420 &&
    (isCtrip ? (ctripRating ?? 0) >= 4.3 : !meta.rating_source && (hotel.rating ?? 0) >= 4.3)
  ) {
    return '高性价比'
  }
  return null
}

function selectHotelCard(hotelId: string): void {
  if (isLocked.value) return
  selectedHotelId.value = hotelId
}

function toggleGroup(cat: string): void {
  collapsedGroups.value = {
    ...collapsedGroups.value,
    [cat]: !collapsedGroups.value[cat],
  }
}

const effectiveCustomPois = computed<string[]>(() => {
  const draftParts = customPoiDraft.value
    .split(/[,，\n]+/)
    .map((item) => item.trim())
    .filter(Boolean)
  return Array.from(new Set([...customPoisList.value, ...draftParts]))
})

const hasAnySelectedPoi = computed<boolean>(
  () => selectedPoiIds.value.length > 0 || effectiveCustomPois.value.length > 0,
)

function handleConfirm(): void {
  if (isLocked.value || !hasAnySelectedPoi.value) return
  submitting.value = true
  stamped.value = true

  const finalCustomPois = effectiveCustomPois.value
  const req: ResumeStreamRequest = {
    action: 'confirm',
    selected_poi_ids: [...selectedPoiIds.value],
    custom_pois: finalCustomPois,
    dietary_restrictions: [...selectedDietary.value],
  }
  if (selectedHotelId.value) {
    req.selected_hotel_id = selectedHotelId.value
  }
  const cleanHotel = customHotel.value.trim()
  if (cleanHotel) {
    req.custom_hotel = cleanHotel
  }

  const poiCount = selectedPoiIds.value.length + finalCustomPois.length
  const hotelName =
    cleanHotel ||
    props.payload.hotels.find((h) => h.poi_id === selectedHotelId.value)?.name ||
    '未指定住宿'
  const dietText = selectedDietary.value.length > 0 ? selectedDietary.value.join('、') : '无特殊忌口'
  const summaryText = `已选 ${poiCount} 个景点 · ${hotelName} · ${dietText}`

  emit('submit', req, { summaryText })
}

function handleRevise(): void {
  if (isLocked.value) return
  const msg = reviseMessage.value.trim()
  if (!msg) return
  submitting.value = true
  emit('submit', {
    action: 'revise',
    message: msg,
  })
}
</script>

<template>
  <PaperCard variant="ticket" padding="md" elevated aria-label="候选景点、酒店与饮食确认">
    <!-- 清单页标题 -->
    <div class="mb-4 flex items-start justify-between gap-3">
      <div class="space-y-1">
        <h3 class="font-serif-journal text-[22px] font-semibold leading-tight text-[var(--color-ink-900)]">
          出行清单核对
        </h3>
        <p class="font-hand-journal text-[13px] text-[var(--color-ink-500)]">
          勾选想去的景点、择定住宿锚点与饮食忌口，即刻落笔排程。
        </p>
      </div>
      <Stamp v-if="stamped" text="已入池" tone="moss" :rotate="-3" animated />
    </div>

    <!-- 一、必游景点 -->
    <div class="mb-5 space-y-2.5">
      <div class="flex items-center gap-2">
        <span class="font-serif-journal text-xs font-semibold text-[var(--color-ink-900)]">一、必游景点</span>
        <span class="h-px flex-1 border-t border-dashed border-[var(--color-paper-300)]" aria-hidden="true" />
        <span class="font-mono-id tabular-nums text-xs text-[var(--color-ink-500)]">
          已选 {{ selectedPoiIds.length }}/{{ payload.pois.length }}
        </span>
      </div>

      <!-- >8 项时按 category 折叠分组 -->
      <div v-if="shouldGroupPois" class="space-y-2">
        <div v-for="grp in groupedPois" :key="grp.category" class="space-y-1">
          <button
            type="button"
            class="flex w-full cursor-pointer items-center justify-between rounded-[2px] bg-[var(--color-paper-100)] px-2 py-1 text-xs font-medium text-[var(--color-ink-700)]"
            @click="toggleGroup(grp.category)"
          >
            <span>{{ grp.label }}（{{ grp.items.length }}）</span>
            <ChevronRight v-if="collapsedGroups[grp.category]" class="h-3.5 w-3.5" :stroke-width="1.5" />
            <ChevronDown v-else class="h-3.5 w-3.5" :stroke-width="1.5" />
          </button>

          <ul v-if="!collapsedGroups[grp.category]" class="divide-y divide-[var(--color-paper-200)]">
            <li
              v-for="poi in grp.items"
              :key="poi.poi_id"
              class="py-2"
            >
              <div class="flex items-start justify-between gap-2">
                <label class="flex min-w-0 flex-1 cursor-pointer items-start gap-2.5">
                  <input
                    :checked="selectedPoiIds.includes(poi.poi_id)"
                    type="checkbox"
                    :disabled="isLocked"
                    class="sr-only"
                    @change="togglePoi(poi.poi_id)"
                  />
                  <!-- 自绘手绘勾复选框 -->
                  <span
                    class="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-[2px] border"
                    :class="
                      selectedPoiIds.includes(poi.poi_id)
                        ? 'border-[var(--color-vermilion-600)] bg-[var(--color-paper-50)]'
                        : 'border-[var(--color-paper-300)] bg-[var(--color-paper-50)]'
                    "
                    aria-hidden="true"
                  >
                    <svg
                      v-if="selectedPoiIds.includes(poi.poi_id)"
                      class="h-3.5 w-3.5 text-[var(--color-vermilion-600)]"
                      viewBox="0 0 16 16"
                      fill="none"
                    >
                      <path
                        d="M3 8.5L6.5 12L13 4.5"
                        stroke="currentColor"
                        stroke-width="1.8"
                        stroke-linecap="round"
                        stroke-linejoin="round"
                      />
                    </svg>
                  </span>
                  <span
                    data-testid="hitl2-poi-name"
                    class="min-w-0 flex-1 break-words text-[13px] font-medium leading-snug text-[var(--color-ink-900)]"
                  >
                    {{ poi.name }}
                  </span>
                </label>

                <button
                  type="button"
                  title="在地图上看"
                  aria-label="在地图上看"
                  class="mt-0.5 shrink-0 cursor-pointer text-[var(--color-indigo-700)] hover:text-[var(--color-vermilion-600)]"
                  @click="emit('focus-poi', poi.poi_id)"
                >
                  <MapPin class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
                </button>
              </div>

              <div class="mt-1 flex flex-wrap items-center justify-between gap-x-2 gap-y-1 pl-6">
                <div class="flex flex-wrap items-center gap-1.5">
                  <span class="shrink-0 text-xs text-[var(--color-ink-500)]">
                    {{ CATEGORY_LABELS[poi.category] ?? poi.category }}
                  </span>
                  <span
                    v-if="poi.indoor && payload.has_rainy_days"
                    data-testid="poi-indoor-rain-badge"
                    class="shrink-0 rounded border border-[var(--color-rain-500)]/45 bg-[var(--color-indigo-100)]/75 px-1.5 py-0.5 text-[11px] leading-none text-[var(--color-indigo-700)]"
                  >
                    室内·雨天优先
                  </span>
                  <span
                    v-else
                    class="shrink-0 rounded border border-[var(--color-paper-200)] px-1.5 py-0.5 text-[11px] leading-none text-[var(--color-ink-500)]"
                  >
                    {{ poi.indoor ? '室内' : '室外' }}
                  </span>
                  <span
                    v-if="formatClosedWeekdays(poi.closed_weekdays)"
                    data-testid="poi-closed-badge"
                    class="shrink-0 rounded border border-[var(--color-vermilion-600)]/40 bg-[var(--color-vermilion-100)]/40 px-1.5 py-0.5 text-[11px] leading-none text-[var(--color-vermilion-600)]"
                  >
                    {{ formatClosedWeekdays(poi.closed_weekdays) }}
                  </span>
                </div>

                <div class="font-mono-id tabular-nums flex shrink-0 items-center gap-2 text-xs">
                  <span class="text-[var(--color-ink-700)]">
                    {{ poi.rating != null ? `★${poi.rating.toFixed(1)}` : '—' }}
                  </span>
                  <span class="text-[var(--color-ink-500)]">{{ poi.suggested_duration_min }}m</span>
                  <span
                    :title="poi.price_confidence === 'low' ? '价格为估算' : undefined"
                    :class="[
                      poi.price_confidence === 'high'
                        ? 'text-[var(--color-ink-900)]'
                        : poi.price_confidence === 'medium'
                          ? 'text-[var(--color-ink-500)]'
                          : 'text-[var(--color-ink-500)] underline decoration-dashed underline-offset-2',
                    ]"
                  >
                    {{ poi.estimated_cost_cny > 0 ? `¥${Math.round(poi.estimated_cost_cny)}` : '免费' }}<span
                      v-if="poi.price_source === 'default_heuristic' && poi.estimated_cost_cny > 0"
                      class="font-hand-journal ml-0.5 text-[11px]"
                    >约</span>
                  </span>
                </div>
              </div>
            </li>
          </ul>
        </div>
      </div>

      <!-- ≤8 项直接清单展示 -->
      <ul v-else class="divide-y divide-[var(--color-paper-200)]">
        <li
          v-for="poi in payload.pois"
          :key="poi.poi_id"
          class="py-2"
        >
          <div class="flex items-start justify-between gap-2">
            <label class="flex min-w-0 flex-1 cursor-pointer items-start gap-2.5">
              <input
                v-model="selectedPoiIds"
                type="checkbox"
                :value="poi.poi_id"
                :disabled="isLocked"
                class="sr-only"
              />
              <span
                class="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-[2px] border"
                :class="
                  selectedPoiIds.includes(poi.poi_id)
                    ? 'border-[var(--color-vermilion-600)] bg-[var(--color-paper-50)]'
                    : 'border-[var(--color-paper-300)] bg-[var(--color-paper-50)]'
                "
                aria-hidden="true"
              >
                <svg
                  v-if="selectedPoiIds.includes(poi.poi_id)"
                  class="h-3.5 w-3.5 text-[var(--color-vermilion-600)]"
                  viewBox="0 0 16 16"
                  fill="none"
                >
                  <path
                    d="M3 8.5L6.5 12L13 4.5"
                    stroke="currentColor"
                    stroke-width="1.8"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  />
                </svg>
              </span>
              <span
                data-testid="hitl2-poi-name"
                class="min-w-0 flex-1 break-words text-[13px] font-medium leading-snug text-[var(--color-ink-900)]"
              >
                {{ poi.name }}
              </span>
            </label>

            <button
              type="button"
              title="在地图上看"
              aria-label="在地图上看"
              class="mt-0.5 shrink-0 cursor-pointer text-[var(--color-indigo-700)] hover:text-[var(--color-vermilion-600)]"
              @click="emit('focus-poi', poi.poi_id)"
            >
              <MapPin class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
            </button>
          </div>

          <div class="mt-1 flex flex-wrap items-center justify-between gap-x-2 gap-y-1 pl-6">
            <div class="flex flex-wrap items-center gap-1.5">
              <span class="shrink-0 text-xs text-[var(--color-ink-500)]">
                {{ CATEGORY_LABELS[poi.category] ?? poi.category }}
              </span>
              <span
                v-if="poi.indoor && payload.has_rainy_days"
                data-testid="poi-indoor-rain-badge"
                class="shrink-0 rounded border border-[var(--color-rain-500)]/45 bg-[var(--color-indigo-100)]/75 px-1.5 py-0.5 text-[11px] leading-none text-[var(--color-indigo-700)]"
              >
                室内·雨天优先
              </span>
              <span
                v-else
                class="shrink-0 rounded border border-[var(--color-paper-200)] px-1.5 py-0.5 text-[11px] leading-none text-[var(--color-ink-500)]"
              >
                {{ poi.indoor ? '室内' : '室外' }}
              </span>
              <span
                v-if="formatClosedWeekdays(poi.closed_weekdays)"
                data-testid="poi-closed-badge"
                class="shrink-0 rounded border border-[var(--color-vermilion-600)]/40 bg-[var(--color-vermilion-100)]/40 px-1.5 py-0.5 text-[11px] leading-none text-[var(--color-vermilion-600)]"
              >
                {{ formatClosedWeekdays(poi.closed_weekdays) }}
              </span>
            </div>

            <div class="font-mono-id tabular-nums flex shrink-0 items-center gap-2 text-xs">
              <span class="text-[var(--color-ink-700)]">
                {{ poi.rating != null ? `★${poi.rating.toFixed(1)}` : '—' }}
              </span>
              <span class="text-[var(--color-ink-500)]">{{ poi.suggested_duration_min }}m</span>
              <span
                :title="poi.price_confidence === 'low' ? '价格为估算' : undefined"
                :class="[
                  poi.price_confidence === 'high'
                    ? 'text-[var(--color-ink-900)]'
                    : poi.price_confidence === 'medium'
                      ? 'text-[var(--color-ink-500)]'
                      : 'text-[var(--color-ink-500)] underline decoration-dashed underline-offset-2',
                ]"
              >
                {{ poi.estimated_cost_cny > 0 ? `¥${Math.round(poi.estimated_cost_cny)}` : '免费' }}<span
                  v-if="poi.price_source === 'default_heuristic' && poi.estimated_cost_cny > 0"
                  class="font-hand-journal ml-0.5 text-[11px]"
                >约</span>
              </span>
            </div>
          </div>
        </li>
      </ul>

      <!-- 自定义想去的地点 -->
      <div class="space-y-2 pt-1">
        <div class="flex items-center gap-2">
          <input
            v-model="customPoiDraft"
            data-testid="hitl2-custom-pois-input"
            type="text"
            :disabled="isLocked"
            aria-label="追加自定义景点"
            placeholder="添加一行想去的地方（如：灵隐寺, 九溪烟树），回车加入"
            class="lined-input h-8 min-w-0 flex-1 px-1 text-xs text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)]"
            @keydown.enter.prevent="addCustomPoiFromDraft"
          />
          <InkButton
            size="sm"
            :disabled="isLocked || !customPoiDraft.trim()"
            @click="addCustomPoiFromDraft"
          >
            加入
          </InkButton>
        </div>

        <div v-if="customPoisList.length > 0" class="flex flex-wrap gap-1.5">
          <Chip
            v-for="name in customPoisList"
            :key="name"
            removable
            :disabled="isLocked"
            @remove="removeCustomPoi(name)"
          >
            {{ name }}
          </Chip>
        </div>

        <Annotation
          v-if="customPoiErrors.length > 0"
          data-testid="hitl2-validation-errors"
          tone="error"
          role="alert"
        >
          <ul class="space-y-0.5">
            <li v-for="(err, idx) in customPoiErrors" :key="idx">{{ err }}</li>
          </ul>
        </Annotation>
      </div>
    </div>

    <!-- 二、酒店锚点（横向滑动小票） -->
    <div class="mb-5 space-y-2.5">
      <div class="flex items-center gap-2">
        <span class="font-serif-journal shrink-0 text-xs font-semibold text-[var(--color-ink-900)]">二、酒店锚点</span>
        <span class="shrink-0 text-[11px] text-[var(--color-ink-500)]">以携程评分与口碑为主 · 优先知名连锁酒店</span>
        <span class="h-px flex-1 border-t border-dashed border-[var(--color-paper-300)]" aria-hidden="true" />
      </div>

      <div v-if="payload.hotels.length > 0" class="flex gap-2.5 overflow-x-auto pb-1">
        <div
          v-for="(hotel, hotelIdx) in payload.hotels"
          :key="hotel.poi_id"
          role="radio"
          :aria-checked="selectedHotelId === hotel.poi_id && !customHotel.trim()"
          :aria-disabled="isLocked"
          tabindex="0"
          class="journal-transition flex min-w-[228px] shrink-0 cursor-pointer flex-col justify-between gap-2 rounded-lg border p-3.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
          :class="
            selectedHotelId === hotel.poi_id && !customHotel.trim()
              ? 'border-[var(--color-vermilion-600)] bg-[var(--color-vermilion-100)]/30'
              : 'border-[var(--color-paper-300)] bg-[var(--color-paper-50)] hover:bg-[var(--color-paper-100)]'
          "
          @click="selectHotelCard(hotel.poi_id)"
          @keydown.enter.space.prevent="selectHotelCard(hotel.poi_id)"
        >
          <input
            v-model="selectedHotelId"
            type="radio"
            name="hitl2-hotel"
            :value="hotel.poi_id"
            :disabled="isLocked"
            class="sr-only"
          />

          <div class="space-y-1">
            <div class="flex items-start justify-between gap-2">
              <span class="font-serif-journal line-clamp-2 text-sm font-semibold text-[var(--color-ink-900)]">
                {{ hotel.name }}
              </span>
              <span
                v-if="getHotelBadge(hotel, hotelIdx, payload.default_hotel_id)"
                class="font-hand-journal shrink-0 text-xs text-[var(--color-vermilion-600)]"
              >
                {{ getHotelBadge(hotel, hotelIdx, payload.default_hotel_id) }}
              </span>
            </div>

            <div class="font-mono-id tabular-nums flex flex-wrap items-center gap-1.5 text-xs text-[var(--color-ink-700)]">
              <span data-testid="hitl2-hotel-rating">{{ getHotelRatingDisplay(hotel) }}</span>
              <span
                v-if="getHotelChainBrand(hotel)"
                data-testid="hitl2-hotel-chain-tag"
                class="rounded border border-[var(--color-indigo-500)]/40 bg-[var(--color-paper-100)] px-1.5 py-0.5 font-sans text-[11px] leading-none text-[var(--color-indigo-700)]"
              >
                {{ getHotelChainBrand(hotel) }}
              </span>
              <span v-if="getHotelDistanceText(hotel)" class="text-[var(--color-ink-500)]">
                {{ getHotelDistanceText(hotel) }}
              </span>
            </div>
          </div>

          <div class="space-y-1.5 border-t border-dashed border-[var(--color-paper-200)] pt-2">
            <div class="flex items-center justify-between gap-2">
              <span data-testid="hitl2-hotel-price" class="font-mono-id tabular-nums text-xs font-semibold text-[var(--color-ink-900)]">
                {{ formatHotelPrice(hotel).priceText }}<span
                  v-if="hotel.price_source === 'default_heuristic'"
                  class="font-hand-journal ml-0.5 font-normal text-[var(--color-ink-500)]"
                >约</span>
              </span>
              <span
                class="rounded-[2px] border px-1.5 py-0.5 text-[11px]"
                :class="
                  hotel.price_source === 'ctrip_reference'
                    ? 'border-solid border-[var(--color-indigo-600)] text-[var(--color-indigo-700)]'
                    : hotel.price_source === 'amap_verified'
                      ? 'border-solid border-[var(--color-moss-600)] text-[var(--color-moss-600)]'
                      : 'border-dashed border-[var(--color-ochre-500)] text-[var(--color-ink-700)]'
                "
              >
                {{ formatHotelPrice(hotel).sourceLabel }}
              </span>
            </div>

            <div
              v-if="getHotelLinkPair(hotel).bookingUrl || getHotelLinkPair(hotel).amapUrl"
              class="flex items-center gap-3 text-xs"
            >
              <a
                v-if="getHotelLinkPair(hotel).bookingUrl"
                :href="getHotelLinkPair(hotel).bookingUrl!"
                target="_blank"
                rel="noopener noreferrer"
                referrerpolicy="no-referrer"
                data-testid="hitl2-hotel-booking-link"
                class="inline-flex items-center gap-0.5 font-medium text-[var(--color-indigo-700)] hover:underline"
                @click.stop
              >
                <span>携程查价</span>
                <ExternalLink class="h-3 w-3" :stroke-width="1.5" aria-hidden="true" />
              </a>
              <a
                v-if="getHotelLinkPair(hotel).amapUrl"
                :href="getHotelLinkPair(hotel).amapUrl!"
                target="_blank"
                rel="noopener noreferrer"
                referrerpolicy="no-referrer"
                data-testid="hitl2-hotel-amap-link"
                class="inline-flex items-center gap-0.5 text-[var(--color-ink-500)] hover:underline"
                @click.stop
              >
                <span>高德定位</span>
                <ExternalLink class="h-3 w-3" :stroke-width="1.5" aria-hidden="true" />
              </a>
            </div>
          </div>
        </div>
      </div>

      <input
        v-model="customHotel"
        data-testid="hitl2-custom-hotel-input"
        type="text"
        :disabled="isLocked"
        aria-label="指定自定义酒店"
        placeholder="或自填酒店名称（如：杭州西湖银泰酒店）"
        class="lined-input h-8 w-full px-1 text-xs text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)]"
      />

      <Annotation v-if="customHotelErrors.length > 0" tone="error" role="alert">
        <ul class="space-y-0.5">
          <li v-for="(err, idx) in customHotelErrors" :key="idx">{{ err }}</li>
        </ul>
      </Annotation>
    </div>

    <!-- 三、饮食忌口 -->
    <div class="mb-5 space-y-2.5">
      <div class="flex items-center gap-2">
        <span class="font-serif-journal text-xs font-semibold text-[var(--color-ink-900)]">三、饮食忌口</span>
        <span class="h-px flex-1 border-t border-dashed border-[var(--color-paper-300)]" aria-hidden="true" />
      </div>

      <div class="flex flex-wrap gap-1.5">
        <Chip
          v-for="tag in allDietaryOptions"
          :key="tag"
          data-testid="hitl2-dietary-chip"
          :selected="selectedDietary.includes(tag)"
          :disabled="isLocked"
          @click="toggleDietary(tag)"
        >
          {{ tag }}
        </Chip>
      </div>

      <div class="flex items-center gap-2">
        <input
          v-model="customDietaryDraft"
          type="text"
          :disabled="isLocked"
          aria-label="补充饮食忌口"
          placeholder="补充其他忌口（如：海鲜过敏、少油）"
          class="lined-input h-8 min-w-0 flex-1 px-1 text-xs text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)]"
          @keydown.enter.prevent="addCustomDietary"
        />
        <InkButton
          size="sm"
          :disabled="isLocked || !customDietaryDraft.trim()"
          @click="addCustomDietary"
        >
          添加
        </InkButton>
      </div>
    </div>

    <!-- 撕口与提交 -->
    <div class="ticket-perforation pt-4">
      <p
        v-if="!hasAnySelectedPoi"
        data-testid="hitl2-empty-poi-hint"
        class="mb-2 text-xs font-medium text-[var(--color-vermilion-600)]"
      >
        请至少保留 1 个推荐景点或填写 1 个自定义景点
      </p>

      <div class="flex flex-wrap items-center justify-between gap-2">
        <InkButton
          variant="text"
          :disabled="isLocked"
          @click="reviseOpen = !reviseOpen"
        >
          我想换个想法…
        </InkButton>

        <InkButton
          variant="primary"
          data-testid="hitl2-confirm-btn"
          :disabled="isLocked || !hasAnySelectedPoi"
          @click="handleConfirm"
        >
          盖章，开始排程
        </InkButton>
      </div>

      <Annotation v-if="reviseOpen" tone="info" class="mt-3">
        <form class="flex items-center gap-2 font-sans" @submit.prevent="handleRevise">
          <input
            v-model="reviseMessage"
            data-testid="hitl2-revise-input"
            type="text"
            :disabled="isLocked"
            aria-label="按域自然语言修改候选"
            placeholder="局部重选（如：酒店换湖滨地铁附近，或增加博物馆）"
            class="lined-input h-8 min-w-0 flex-1 px-1 text-xs text-[var(--color-ink-900)] placeholder:text-[var(--color-ink-400)]"
          />
          <InkButton
            type="button"
            size="sm"
            data-testid="hitl2-revise-btn"
            :disabled="isLocked || !reviseMessage.trim()"
            @click="handleRevise"
          >
            局部重选
          </InkButton>
        </form>
      </Annotation>
    </div>
  </PaperCard>
</template>
