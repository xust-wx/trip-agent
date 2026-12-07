<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  AlertTriangle,
  Compass,
  Hotel,
  Layers,
  MapPin,
  Navigation,
  Utensils,
} from 'lucide-vue-next'
import type {
  DayPlan,
  GeoPoint,
  GroundedPOI,
  ScheduledStop,
  TripItinerary,
} from '../types/api'
import { loadAMapSdk } from '../utils/amapLoader'

const ROUTE_PALETTE = [
  '#0F766E',
  '#2563EB',
  '#7C3AED',
  '#D97706',
  '#DB2777',
  '#0891B2',
  '#4F46E5',
] as const

const HOTEL_COLOR = '#2563EB'
const MEAL_COLOR = '#D97706'

const SVG_WIDTH = 800
const SVG_HEIGHT = 500
const SVG_PAD_X = 68
const SVG_PAD_Y = 56

const props = defineProps<{
  itinerary: TripItinerary | null
  selectedDayIndex: number
  selectedPoiId: string | null
  amapJsKey?: string
  amapSecurityJsCode?: string
}>()

const emit = defineEmits<{
  (e: 'select-poi', poiId: string, dayIndex: number): void
  (e: 'select-day', dayIndex: number): void
}>()

type MapMode = 'amap' | 'fallback_no_key' | 'fallback_error'

const amapContainerRef = ref<HTMLDivElement | null>(null)
const mapMode = ref<MapMode>('fallback_no_key')
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const amapSdkRef = ref<any | null>(null)
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const amapInstanceRef = ref<any | null>(null)
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const amapOverlaysRef = ref<any[]>([])

const effectiveJsKey = computed(() => {
  const raw =
    props.amapJsKey === undefined ? import.meta.env.VITE_AMAP_JS_KEY : props.amapJsKey
  return (raw ?? '').trim()
})

const effectiveSecurityJsCode = computed(() => {
  const raw =
    props.amapSecurityJsCode === undefined
      ? import.meta.env.VITE_AMAP_SECURITY_JS_CODE
      : props.amapSecurityJsCode
  return raw ?? ''
})

const hasMapData = computed(() => {
  if (!props.itinerary) return false
  if (props.itinerary.hotel_anchor) return true
  return props.itinerary.days.some((d) => d.stops.length > 0)
})

const visibleDays = computed<DayPlan[]>(() => {
  if (!props.itinerary) return []
  if (props.selectedDayIndex <= 0) {
    return props.itinerary.days
  }
  return props.itinerary.days.filter(
    (day) => day.day_index === props.selectedDayIndex,
  )
})

const fallbackBadgeText = computed(() => {
  if (mapMode.value === 'fallback_no_key') {
    return '未配置高德 JS Key — 已切换真实坐标拓扑图'
  }
  if (mapMode.value === 'fallback_error') {
    return '高德地图加载失败 — 已切换真实坐标拓扑图'
  }
  return '高德地图交互视图'
})

function getDayColor(dayIndex: number): string {
  const idx = Math.max(0, dayIndex - 1) % ROUTE_PALETTE.length
  return ROUTE_PALETTE[idx]
}

function isMealStop(stop: ScheduledStop): boolean {
  return stop.meal_slot !== null || stop.poi.category === 'food'
}

function isValidGeoPoint(pt: GeoPoint | null | undefined): pt is GeoPoint {
  return (
    pt !== null &&
    pt !== undefined &&
    Number.isFinite(pt.lng) &&
    Number.isFinite(pt.lat)
  )
}

function formatMinute(totalMin: number): string {
  const clamped = Math.max(0, Math.round(totalMin))
  const hh = Math.floor(clamped / 60) % 24
  const mm = clamped % 60
  return `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}`
}

interface ProjectionBounds {
  minLng: number
  maxLng: number
  minLat: number
  maxLat: number
  scale: number
  offsetX: number
  offsetY: number
}

const projectionBounds = computed<ProjectionBounds>(() => {
  const pts: GeoPoint[] = []

  const collectFromDays = (days: DayPlan[]) => {
    for (const day of days) {
      for (const stop of day.stops) {
        if (isValidGeoPoint(stop.poi.location)) {
          pts.push(stop.poi.location)
        }
        if (stop.transit_from_prev?.polyline) {
          for (const node of stop.transit_from_prev.polyline) {
            if (isValidGeoPoint(node)) {
              pts.push(node)
            }
          }
        }
      }
    }
  }

  collectFromDays(visibleDays.value)
  if (isValidGeoPoint(props.itinerary?.hotel_anchor?.location)) {
    pts.push(props.itinerary!.hotel_anchor!.location)
  }

  if (pts.length === 0 && props.itinerary) {
    collectFromDays(props.itinerary.days)
  }

  if (pts.length === 0) {
    return {
      minLng: 120.1,
      maxLng: 120.2,
      minLat: 30.2,
      maxLat: 30.3,
      scale: 1,
      offsetX: SVG_PAD_X,
      offsetY: SVG_PAD_Y,
    }
  }

  let minLng = Infinity
  let maxLng = -Infinity
  let minLat = Infinity
  let maxLat = -Infinity

  for (const pt of pts) {
    if (pt.lng < minLng) minLng = pt.lng
    if (pt.lng > maxLng) maxLng = pt.lng
    if (pt.lat < minLat) minLat = pt.lat
    if (pt.lat > maxLat) maxLat = pt.lat
  }

  const minSpan = 0.008
  let lngSpan = maxLng - minLng
  let latSpan = maxLat - minLat

  if (lngSpan < minSpan) {
    const midLng = (minLng + maxLng) / 2
    minLng = midLng - minSpan / 2
    maxLng = midLng + minSpan / 2
    lngSpan = minSpan
  } else {
    const padLng = lngSpan * 0.1
    minLng -= padLng
    maxLng += padLng
    lngSpan = maxLng - minLng
  }

  if (latSpan < minSpan) {
    const midLat = (minLat + maxLat) / 2
    minLat = midLat - minSpan / 2
    maxLat = midLat + minSpan / 2
    latSpan = minSpan
  } else {
    const padLat = latSpan * 0.1
    minLat -= padLat
    maxLat += padLat
    latSpan = maxLat - minLat
  }

  const innerW = SVG_WIDTH - SVG_PAD_X * 2
  const innerH = SVG_HEIGHT - SVG_PAD_Y * 2
  const scaleX = innerW / lngSpan
  const scaleY = innerH / latSpan
  const scale = Math.min(scaleX, scaleY)

  const usedW = lngSpan * scale
  const usedH = latSpan * scale
  const offsetX = SVG_PAD_X + (innerW - usedW) / 2
  const offsetY = SVG_PAD_Y + (innerH - usedH) / 2

  return {
    minLng,
    maxLng,
    minLat,
    maxLat,
    scale,
    offsetX,
    offsetY,
  }
})

function projectPoint(pt: GeoPoint): { x: number; y: number } {
  const b = projectionBounds.value
  const x = b.offsetX + (pt.lng - b.minLng) * b.scale
  const y = b.offsetY + (b.maxLat - pt.lat) * b.scale
  return {
    x: Number(x.toFixed(2)),
    y: Number(y.toFixed(2)),
  }
}

const gridLines = computed(() => {
  const verticalCount = 6
  const horizontalCount = 4
  const verticals: number[] = []
  const horizontals: number[] = []

  const innerW = SVG_WIDTH - SVG_PAD_X * 2
  const innerH = SVG_HEIGHT - SVG_PAD_Y * 2

  for (let i = 0; i <= verticalCount; i++) {
    verticals.push(Number((SVG_PAD_X + (innerW * i) / verticalCount).toFixed(1)))
  }
  for (let j = 0; j <= horizontalCount; j++) {
    horizontals.push(Number((SVG_PAD_Y + (innerH * j) / horizontalCount).toFixed(1)))
  }
  return { verticals, horizontals }
})

interface DayPolylineItem {
  dayIndex: number
  color: string
  pointsAttr: string
}

function extractDayRoutePoints(day: DayPlan, hotel: GroundedPOI | null): GeoPoint[] {
  const routePts: GeoPoint[] = []

  if (hotel && isValidGeoPoint(hotel.location) && day.stops.length > 0) {
    const firstStopLoc = day.stops[0]?.poi?.location
    if (
      !isValidGeoPoint(firstStopLoc) ||
      firstStopLoc.lng !== hotel.location.lng ||
      firstStopLoc.lat !== hotel.location.lat
    ) {
      routePts.push(hotel.location)
    }
  }

  for (const stop of day.stops) {
    const transitPoly = stop.transit_from_prev?.polyline ?? []
    if (transitPoly.length >= 2) {
      for (const polyPt of transitPoly) {
        if (isValidGeoPoint(polyPt)) {
          routePts.push(polyPt)
        }
      }
    }
    if (isValidGeoPoint(stop.poi.location)) {
      routePts.push(stop.poi.location)
    }
  }

  return routePts
}

const dayPolylines = computed<DayPolylineItem[]>(() => {
  const hotel = props.itinerary?.hotel_anchor ?? null
  const items: DayPolylineItem[] = []

  for (const day of visibleDays.value) {
    const rawPts = extractDayRoutePoints(day, hotel)
    if (rawPts.length < 2) continue
    const pointsAttr = rawPts
      .map((pt) => {
        const projected = projectPoint(pt)
        return `${projected.x},${projected.y}`
      })
      .join(' ')
    items.push({
      dayIndex: day.day_index,
      color: getDayColor(day.day_index),
      pointsAttr,
    })
  }
  return items
})

interface SvgStopMarker {
  poiId: string
  dayIndex: number
  order: number
  stop: ScheduledStop
  x: number
  y: number
  color: string
  isMeal: boolean
  isSelected: boolean
  ariaLabel: string
}

const svgStopMarkers = computed<SvgStopMarker[]>(() => {
  const markers: SvgStopMarker[] = []
  for (const day of visibleDays.value) {
    const dayColor = getDayColor(day.day_index)
    day.stops.forEach((stop, idx) => {
      if (!isValidGeoPoint(stop.poi.location)) return
      const { x, y } = projectPoint(stop.poi.location)
      const meal = isMealStop(stop)
      const mealLabel =
        stop.meal_slot === 'lunch'
          ? '午餐'
          : stop.meal_slot === 'dinner'
            ? '晚餐'
            : meal
              ? '餐饮'
              : '景点'
      markers.push({
        poiId: stop.poi.poi_id,
        dayIndex: day.day_index,
        order: idx + 1,
        stop,
        x,
        y,
        color: meal ? MEAL_COLOR : dayColor,
        isMeal: meal,
        isSelected: props.selectedPoiId === stop.poi.poi_id,
        ariaLabel: `第 ${day.day_index} 天第 ${idx + 1} 站 · ${mealLabel}：${stop.poi.name}`,
      })
    })
  }
  return markers
})

const hotelProjected = computed(() => {
  const hotel = props.itinerary?.hotel_anchor
  if (!hotel || !isValidGeoPoint(hotel.location)) return null
  const { x, y } = projectPoint(hotel.location)
  return {
    hotel,
    x,
    y,
    isSelected: props.selectedPoiId === hotel.poi_id,
  }
})

const selectedPoiDetails = computed(() => {
  if (!props.selectedPoiId || !props.itinerary) return null
  const hotel = props.itinerary.hotel_anchor
  if (hotel && hotel.poi_id === props.selectedPoiId) {
    return {
      name: hotel.name,
      subtitle: '酒店锚点',
      address: hotel.address,
      timeRange: '全程住宿基准点',
      dayIndex: 0,
      color: HOTEL_COLOR,
    }
  }
  for (const day of props.itinerary.days) {
    for (const stop of day.stops) {
      if (stop.poi.poi_id === props.selectedPoiId) {
        return {
          name: stop.poi.name,
          subtitle: isMealStop(stop) ? '餐饮停靠' : '景点停靠',
          address: stop.poi.address,
          timeRange: `${formatMinute(stop.arrival_minute)} - ${formatMinute(stop.departure_minute)}`,
          dayIndex: day.day_index,
          color: isMealStop(stop) ? MEAL_COLOR : getDayColor(day.day_index),
        }
      }
    }
  }
  return null
})

function handleSelectDay(dayIndex: number): void {
  emit('select-day', dayIndex)
}

function handleSelectPoi(poiId: string, dayIndex: number): void {
  emit('select-poi', poiId, dayIndex)
}

function clearAMapOverlays(): void {
  const map = amapInstanceRef.value
  if (map && amapOverlaysRef.value.length > 0) {
    try {
      map.remove(amapOverlaysRef.value)
    } catch {
      // Ignore cleanup errors on destroyed instances
    }
  }
  amapOverlaysRef.value = []
}

function renderAMapOverlays(): void {
  const AMap = amapSdkRef.value
  const map = amapInstanceRef.value
  if (!AMap || !map || !hasMapData.value) return

  clearAMapOverlays()

  try {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const overlays: any[] = []
    const hotel = props.itinerary?.hotel_anchor ?? null

    for (const day of visibleDays.value) {
      const routePts = extractDayRoutePoints(day, hotel)
      if (routePts.length >= 2 && typeof AMap.Polyline === 'function') {
        const polyline = new AMap.Polyline({
          path: routePts.map((pt) => [pt.lng, pt.lat]),
          strokeColor: getDayColor(day.day_index),
          strokeWeight: 4,
          strokeOpacity: 0.9,
          lineJoin: 'round',
        })
        overlays.push(polyline)
      }

      if (typeof AMap.Marker === 'function') {
        day.stops.forEach((stop) => {
          if (!isValidGeoPoint(stop.poi.location)) return
          const marker = new AMap.Marker({
            position: [stop.poi.location.lng, stop.poi.location.lat],
            title: stop.poi.name,
          })
          marker.on?.('click', () => {
            handleSelectPoi(stop.poi.poi_id, day.day_index)
          })
          overlays.push(marker)
        })
      }
    }

    if (hotel && isValidGeoPoint(hotel.location) && typeof AMap.Marker === 'function') {
      const hotelMarker = new AMap.Marker({
        position: [hotel.location.lng, hotel.location.lat],
        title: hotel.name,
      })
      hotelMarker.on?.('click', () => {
        handleSelectPoi(hotel.poi_id, 0)
      })
      overlays.push(hotelMarker)
    }

    if (overlays.length > 0) {
      map.add(overlays)
      amapOverlaysRef.value = overlays
      map.setFitView?.(overlays)
    }
  } catch {
    mapMode.value = 'fallback_error'
  }
}

async function ensureAMapInstanceAndRender(): Promise<void> {
  const sdk = amapSdkRef.value
  if (!sdk || typeof sdk.Map !== 'function' || !hasMapData.value) {
    return
  }

  mapMode.value = 'amap'
  await nextTick()

  if (!amapContainerRef.value) {
    mapMode.value = 'fallback_error'
    return
  }

  try {
    if (!amapInstanceRef.value) {
      amapInstanceRef.value = new sdk.Map(amapContainerRef.value, {
        zoom: 12,
        resizeEnable: true,
      })
    } else {
      amapInstanceRef.value.resize?.()
    }
    renderAMapOverlays()
  } catch {
    mapMode.value = 'fallback_error'
  }
}

async function initMapEngine(): Promise<void> {
  if (!effectiveJsKey.value) {
    mapMode.value = 'fallback_no_key'
    return
  }

  const sdk = await loadAMapSdk(effectiveJsKey.value, effectiveSecurityJsCode.value)
  if (!sdk || typeof sdk.Map !== 'function') {
    mapMode.value = 'fallback_error'
    return
  }

  amapSdkRef.value = sdk
  mapMode.value = 'amap'

  if (hasMapData.value) {
    await ensureAMapInstanceAndRender()
  }
}

onMounted(() => {
  void initMapEngine()
})

watch(
  [() => props.itinerary, () => props.selectedDayIndex],
  () => {
    if (mapMode.value === 'amap' && hasMapData.value) {
      void ensureAMapInstanceAndRender()
    }
  },
  { deep: true },
)

onBeforeUnmount(() => {
  clearAMapOverlays()
  try {
    amapInstanceRef.value?.destroy?.()
  } catch {
    // Ignore destroy errors during teardown
  }
  amapInstanceRef.value = null
})
</script>

<template>
  <section
    class="flex h-full flex-col overflow-hidden rounded-xl border border-[#E2E8F0] bg-[#FFFFFF] shadow-xs"
    aria-label="行程全景地图"
  >
    <!-- Header Bar: Mode Badge & Day Filter Pills -->
    <header
      class="flex flex-wrap items-center justify-between gap-2 border-b border-[#E2E8F0] bg-[#F8FAFC] px-4 py-2.5"
    >
      <div class="flex items-center gap-2">
        <span
          class="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-[#0F766E]/10 text-[#0F766E]"
        >
          <Compass class="h-4 w-4" aria-hidden="true" />
        </span>
        <div>
          <h2 class="text-sm font-semibold text-[#0F172A]">全景路线地图</h2>
          <p
            data-testid="map-fallback-badge"
            class="flex items-center gap-1 text-xs text-[#475569]"
          >
            <AlertTriangle
              v-if="mapMode !== 'amap'"
              class="h-3.5 w-3.5 shrink-0 text-[#D97706]"
              aria-hidden="true"
            />
            <Navigation
              v-else
              class="h-3.5 w-3.5 shrink-0 text-[#0F766E]"
              aria-hidden="true"
            />
            <span>{{ fallbackBadgeText }}</span>
          </p>
        </div>
      </div>

      <div
        v-if="itinerary && itinerary.days.length > 0"
        class="flex flex-wrap items-center gap-1.5"
        role="group"
        aria-label="按天数筛选路线"
      >
        <button
          type="button"
          data-testid="map-day-pill"
          :aria-pressed="selectedDayIndex === 0"
          class="inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0F766E]"
          :class="
            selectedDayIndex === 0
              ? 'border-[#0F766E] bg-[#0F766E] text-white'
              : 'border-[#E2E8F0] bg-white text-[#475569] hover:border-[#CBD5E1] hover:text-[#0F172A]'
          "
          @click="handleSelectDay(0)"
        >
          <Layers class="h-3 w-3" aria-hidden="true" />
          <span>全部天数</span>
        </button>

        <button
          v-for="day in itinerary.days"
          :key="day.day_index"
          type="button"
          data-testid="map-day-pill"
          :aria-pressed="selectedDayIndex === day.day_index"
          class="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium tabular-nums transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0F766E]"
          :class="
            selectedDayIndex === day.day_index
              ? 'border-[#0F172A] bg-[#0F172A] text-white'
              : 'border-[#E2E8F0] bg-white text-[#475569] hover:border-[#CBD5E1] hover:text-[#0F172A]'
          "
          @click="handleSelectDay(day.day_index)"
        >
          <span
            class="h-2 w-2 rounded-full"
            :style="{ backgroundColor: getDayColor(day.day_index) }"
            aria-hidden="true"
          />
          <span>第 {{ day.day_index }} 天</span>
        </button>
      </div>
    </header>

    <!-- Main Map Canvas Area -->
    <div class="relative flex-1 bg-[#F8FAFC]">
      <!-- Empty State -->
      <div
        v-if="!hasMapData"
        data-testid="itinerary-map-empty"
        class="flex h-full min-h-[340px] flex-col items-center justify-center gap-3 px-6 py-10 text-center"
      >
        <div
          class="flex h-12 w-12 items-center justify-center rounded-2xl border border-[#E2E8F0] bg-white text-[#0F766E] shadow-xs"
        >
          <MapPin class="h-6 w-6" aria-hidden="true" />
        </div>
        <div class="space-y-1">
          <p class="text-sm font-semibold text-[#0F172A]">暂无行程坐标数据</p>
          <p class="max-w-xs text-xs leading-relaxed text-[#475569]">
            在左侧输入旅行需求并确认路线后，将在此为您呈现真实坐标轨迹、酒店锚点与每日停靠点分布。
          </p>
        </div>
      </div>

      <!-- AMap Live Container (Active only when SDK loads cleanly) -->
      <div
        v-show="hasMapData && mapMode === 'amap'"
        ref="amapContainerRef"
        data-testid="amap-live-container"
        class="h-full min-h-[360px] w-full"
      />

      <!-- Interactive Coordinate SVG Topology Fallback -->
      <div
        v-if="hasMapData && mapMode !== 'amap'"
        class="relative flex h-full min-h-[360px] w-full flex-col justify-between p-3"
      >
        <svg
          data-testid="itinerary-svg-map"
          :viewBox="`0 0 ${SVG_WIDTH} ${SVG_HEIGHT}`"
          class="h-full w-full flex-1 rounded-lg border border-[#E2E8F0] bg-[#FFFFFF]"
          role="img"
          aria-label="行程真实坐标 SVG 拓扑地图"
        >
          <defs>
            <filter id="marker-shadow" x="-30%" y="-30%" width="160%" height="160%">
              <feDropShadow dx="0" dy="2" stdDeviation="2" flood-opacity="0.18" />
            </filter>
          </defs>

          <!-- Cartographic Subtle Gridlines -->
          <g aria-hidden="true">
            <line
              v-for="(vx, idx) in gridLines.verticals"
              :key="`vx-${idx}`"
              :x1="vx"
              :y1="SVG_PAD_Y / 2"
              :x2="vx"
              :y2="SVG_HEIGHT - SVG_PAD_Y / 2"
              stroke="#E2E8F0"
              stroke-width="1"
              stroke-dasharray="4 4"
            />
            <line
              v-for="(hy, idx) in gridLines.horizontals"
              :key="`hy-${idx}`"
              :x1="SVG_PAD_X / 2"
              :y1="hy"
              :x2="SVG_WIDTH - SVG_PAD_X / 2"
              :y2="hy"
              stroke="#E2E8F0"
              stroke-width="1"
              stroke-dasharray="4 4"
            />
            <text
              :x="SVG_PAD_X / 2"
              :y="SVG_HEIGHT - 12"
              fill="#64748B"
              font-size="10"
              font-family="ui-monospace, SFMono-Regular, Menlo, monospace"
            >
              GCJ-02 · {{ projectionBounds.minLng.toFixed(4) }}E ~
              {{ projectionBounds.maxLng.toFixed(4) }}E /
              {{ projectionBounds.minLat.toFixed(4) }}N ~
              {{ projectionBounds.maxLat.toFixed(4) }}N
            </text>
          </g>

          <!-- Per-day Colored Route Polylines -->
          <g>
            <polyline
              v-for="line in dayPolylines"
              :key="`line-day-${line.dayIndex}`"
              data-testid="map-day-polyline"
              :data-day-index="line.dayIndex"
              :points="line.pointsAttr"
              :stroke="line.color"
              stroke-width="3"
              stroke-opacity="0.85"
              fill="none"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
          </g>

          <!-- Hotel Anchor Marker (#2563EB) -->
          <g
            v-if="hotelProjected"
            role="button"
            tabindex="0"
            data-testid="map-hotel-marker"
            :data-poi-id="hotelProjected.hotel.poi_id"
            :aria-label="`酒店锚点：${hotelProjected.hotel.name}`"
            :aria-pressed="hotelProjected.isSelected"
            class="cursor-pointer outline-none"
            @click="handleSelectPoi(hotelProjected.hotel.poi_id, 0)"
            @keydown.enter.prevent="handleSelectPoi(hotelProjected.hotel.poi_id, 0)"
            @keydown.space.prevent="handleSelectPoi(hotelProjected.hotel.poi_id, 0)"
          >
            <circle
              v-if="hotelProjected.isSelected"
              :cx="hotelProjected.x"
              :cy="hotelProjected.y"
              r="20"
              fill="#2563EB"
              fill-opacity="0.18"
              stroke="#2563EB"
              stroke-width="2"
            />
            <rect
              :x="hotelProjected.x - 13"
              :y="hotelProjected.y - 13"
              width="26"
              height="26"
              rx="6"
              :fill="HOTEL_COLOR"
              stroke="#FFFFFF"
              stroke-width="2.5"
              filter="url(#marker-shadow)"
            />
            <text
              :x="hotelProjected.x"
              :y="hotelProjected.y + 4"
              text-anchor="middle"
              fill="#FFFFFF"
              font-size="12"
              font-weight="700"
            >
              H
            </text>
            <text
              :x="hotelProjected.x"
              :y="hotelProjected.y + 27"
              text-anchor="middle"
              fill="#1E3A8A"
              font-size="11"
              font-weight="600"
              stroke="#FFFFFF"
              stroke-width="3"
              paint-order="stroke"
            >
              {{ hotelProjected.hotel.name }}
            </text>
          </g>

          <!-- Scheduled Stop Markers -->
          <g
            v-for="marker in svgStopMarkers"
            :key="`stop-${marker.dayIndex}-${marker.poiId}-${marker.order}`"
            role="button"
            tabindex="0"
            data-testid="map-poi-marker"
            :data-poi-id="marker.poiId"
            :data-day-index="marker.dayIndex"
            :data-is-meal="marker.isMeal ? 'true' : 'false'"
            :aria-label="marker.ariaLabel"
            :aria-pressed="marker.isSelected"
            class="cursor-pointer outline-none"
            @click="handleSelectPoi(marker.poiId, marker.dayIndex)"
            @keydown.enter.prevent="handleSelectPoi(marker.poiId, marker.dayIndex)"
            @keydown.space.prevent="handleSelectPoi(marker.poiId, marker.dayIndex)"
          >
            <circle
              v-if="marker.isSelected"
              :cx="marker.x"
              :cy="marker.y"
              r="20"
              :fill="marker.color"
              fill-opacity="0.2"
              :stroke="marker.color"
              stroke-width="2"
            />

            <!-- Dining Marker: Amber Diamond (#D97706) -->
            <rect
              v-if="marker.isMeal"
              :x="marker.x - 11"
              :y="marker.y - 11"
              width="22"
              height="22"
              rx="4"
              :transform="`rotate(45 ${marker.x} ${marker.y})`"
              :fill="MEAL_COLOR"
              stroke="#FFFFFF"
              stroke-width="2.5"
              filter="url(#marker-shadow)"
            />
            <!-- Attraction Marker: Day Palette Circle -->
            <circle
              v-else
              :cx="marker.x"
              :cy="marker.y"
              :r="marker.isSelected ? 14 : 12"
              :fill="marker.color"
              stroke="#FFFFFF"
              stroke-width="2.5"
              filter="url(#marker-shadow)"
            />

            <text
              :x="marker.x"
              :y="marker.y + 4"
              text-anchor="middle"
              fill="#FFFFFF"
              font-size="11"
              font-weight="700"
            >
              {{ marker.order }}
            </text>

            <text
              :x="marker.x"
              :y="marker.y - 17"
              text-anchor="middle"
              fill="#0F172A"
              font-size="11"
              font-weight="600"
              stroke="#FFFFFF"
              stroke-width="3.5"
              paint-order="stroke"
            >
              {{ marker.stop.poi.name }}
            </text>
          </g>
        </svg>
      </div>
    </div>

    <!-- Selected POI Info Banner (shared by both AMap and SVG fallback modes) -->
    <div
      v-if="hasMapData && selectedPoiDetails"
      data-testid="map-selected-detail"
      class="mx-3 my-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#E2E8F0] bg-white px-3 py-2 text-xs shadow-2xs"
    >
      <div class="flex items-center gap-2">
        <span
          class="h-2.5 w-2.5 shrink-0 rounded-full"
          :style="{ backgroundColor: selectedPoiDetails.color }"
          aria-hidden="true"
        />
        <span class="font-semibold text-[#0F172A]">{{
          selectedPoiDetails.name
        }}</span>
        <span
          class="rounded bg-[#F1F5F9] px-1.5 py-0.5 text-[11px] text-[#475569]"
        >
          {{ selectedPoiDetails.subtitle }}
        </span>
      </div>
      <div class="flex items-center gap-3 text-[#475569] tabular-nums">
        <span>{{ selectedPoiDetails.timeRange }}</span>
        <span class="max-w-[220px] truncate">{{ selectedPoiDetails.address }}</span>
      </div>
    </div>

    <!-- Bottom Legend -->
    <footer
      v-if="hasMapData"
      class="flex flex-wrap items-center justify-between gap-3 border-t border-[#E2E8F0] bg-white px-4 py-2 text-xs text-[#475569]"
    >
      <div class="flex flex-wrap items-center gap-4">
        <span class="inline-flex items-center gap-1.5">
          <MapPin class="h-3.5 w-3.5 text-[#0F766E]" aria-hidden="true" />
          <span>景点圆标（按天着色）</span>
        </span>
        <span class="inline-flex items-center gap-1.5">
          <Utensils class="h-3.5 w-3.5 text-[#D97706]" aria-hidden="true" />
          <span>餐饮菱标</span>
        </span>
        <span class="inline-flex items-center gap-1.5">
          <Hotel class="h-3.5 w-3.5 text-[#2563EB]" aria-hidden="true" />
          <span>锚定酒店</span>
        </span>
      </div>

      <div v-if="itinerary && itinerary.days.length > 0" class="flex items-center gap-2">
        <span
          v-for="day in itinerary.days"
          :key="`legend-day-${day.day_index}`"
          class="inline-flex items-center gap-1 tabular-nums"
        >
          <span
            class="h-2.5 w-2.5 rounded-xs"
            :style="{ backgroundColor: getDayColor(day.day_index) }"
            aria-hidden="true"
          />
          <span>D{{ day.day_index }}</span>
        </span>
      </div>
    </footer>
  </section>
</template>
