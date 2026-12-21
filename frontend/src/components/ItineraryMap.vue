<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { LocateFixed, Minus, Plus, X } from 'lucide-vue-next'
import type {
  DayPlan,
  GeoPoint,
  GroundedPOI,
  ScheduledStop,
  TripItinerary,
} from '../types/api'
import { getEffectiveAMapConfig, loadAMapSdk } from '../utils/amapLoader'
import { formatHotelPrice, resolveHotelLinks } from '../utils/safeRender'
import PinIcon from './ui/PinIcon.vue'

interface AMapPolylineLike {
  // marker or polyline overlay instance
  setzIndex?: (z: number) => void
}

interface AMapMarkerLike {
  on?: (event: string, cb: () => void) => void
  setzIndex?: (z: number) => void
}

interface AMapInfoWindowLike {
  setContent?: (el: HTMLElement) => void
  open?: (map: AMapMapLike, pos: [number, number]) => void
  close?: () => void
}

interface AMapMapLike {
  add: (overlays: unknown[]) => void
  remove: (overlays: unknown[]) => void
  setFitView?: (
    overlays: unknown[],
    immediately?: boolean,
    avoid?: number[],
    maxZoom?: number,
  ) => void
  getZoom?: () => number
  setZoom?: (zoom: number) => void
  setCenter?: (pos: [number, number]) => void
  resize?: () => void
  zoomIn?: () => void
  zoomOut?: () => void
  destroy?: () => void
}

interface AMapSdkLike {
  Map?: new (el: HTMLElement, opts: Record<string, unknown>) => AMapMapLike
  Polyline?: new (opts: Record<string, unknown>) => AMapPolylineLike
  Marker?: new (opts: Record<string, unknown>) => AMapMarkerLike
  InfoWindow?: new (opts: Record<string, unknown>) => AMapInfoWindowLike
  Pixel?: new (x: number, y: number) => unknown
}

const SVG_WIDTH = 1200
const SVG_HEIGHT = 800

const props = withDefaults(
  defineProps<{
    itinerary: TripItinerary | null
    selectedDayIndex: number
    selectedPoiId: string | null
    amapJsKey?: string
    amapSecurityJsCode?: string
    leftInsetPx?: number
    bottomInsetPx?: number
    candidatePois?: GroundedPOI[]
    selectedCandidatePoiIds?: string[]
    candidateHotels?: GroundedPOI[]
    selectedCandidateHotelId?: string | null
  }>(),
  {
    amapJsKey: undefined,
    amapSecurityJsCode: undefined,
    leftInsetPx: 460,
    bottomInsetPx: 192,
    candidatePois: () => [],
    selectedCandidatePoiIds: () => [],
    candidateHotels: () => [],
    selectedCandidateHotelId: null,
  },
)

const emit = defineEmits<{
  (e: 'select-poi', poiId: string, dayIndex: number): void
  (e: 'select-day', dayIndex: number): void
}>()

type MapMode = 'amap' | 'fallback_no_key' | 'fallback_error'

const amapContainerRef = ref<HTMLDivElement | null>(null)
const mapMode = ref<MapMode>('fallback_no_key')
const amapSdkRef = ref<AMapSdkLike | null>(null)
const amapInstanceRef = ref<AMapMapLike | null>(null)
const amapOverlaysRef = ref<unknown[]>([])
const amapInfoWindowRef = ref<AMapInfoWindowLike | null>(null)
const svgZoom = ref<number>(1)
const viewportWidth = ref<number>(typeof window !== 'undefined' ? window.innerWidth : 1280)
const viewportHeight = ref<number>(typeof window !== 'undefined' ? window.innerHeight : 720)
const dismissedPoiId = ref<string | null>(null)
const isCompactViewport = computed<boolean>(() => viewportWidth.value < 1024)
const controlsStackStyle = computed<{ bottom?: string }>(() => {
  if (!isCompactViewport.value || props.bottomInsetPx <= 0) return {}
  const bottomPx = Math.min(
    Math.max(16, Math.round(props.bottomInsetPx) + 12),
    Math.round(viewportHeight.value * 0.62),
  )
  return { bottom: `${bottomPx}px` }
})
const showLegendBody = computed<boolean>(() => {
  if (!isCompactViewport.value) return true
  if (props.bottomInsetPx <= viewportHeight.value * 0.45) return true
  return false
})

function handleWindowResize(): void {
  if (typeof window === 'undefined') return
  viewportWidth.value = window.innerWidth
  viewportHeight.value = window.innerHeight
}

interface AMapMarkerInfo {
  poiId: string
  name: string
  categoryText: string
  timeRange: string
  costText: string
  address: string
  pinType: 'scenic' | 'food' | 'hotel' | 'other'
  amapUrl: string | null
  bookingUrl: string | null
  muted: boolean
}

interface AMapMarkerRecord {
  marker: AMapMarkerLike
  element: HTMLElement
  position: [number, number]
  info: AMapMarkerInfo
}

const amapMarkerRecords = new Map<string, AMapMarkerRecord>()

const effectiveJsKey = computed(() => {
  return getEffectiveAMapConfig(props.amapJsKey, props.amapSecurityJsCode).key
})

const effectiveSecurityJsCode = computed(() => {
  return getEffectiveAMapConfig(props.amapJsKey, props.amapSecurityJsCode).securityJsCode
})

const isCandidatePreviewMode = computed<boolean>(
  () =>
    !props.itinerary &&
    (props.candidatePois.length > 0 || props.candidateHotels.length > 0),
)

const hasMapData = computed<boolean>(() => {
  if (props.itinerary) {
    if (props.itinerary.hotel_anchor) return true
    return props.itinerary.days.some((d) => d.stops.length > 0)
  }
  return isCandidatePreviewMode.value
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

const hasHaversineFallback = computed<boolean>(() => {
  if (!props.itinerary) return false
  return props.itinerary.days.some((day) =>
    day.stops.some((stop) => stop.transit_from_prev?.source === 'haversine_fallback'),
  )
})

const fallbackBadgeText = computed<string>(() => {
  if (mapMode.value === 'fallback_no_key') {
    return '地图为示意拓扑 · 配置高德 Key 后显示实景'
  }
  if (mapMode.value === 'fallback_error') {
    return '高德地图加载失败 · 已切换示意拓扑'
  }
  return '高德纸感底图'
})

const debouncedLeftInset = ref<number>(props.leftInsetPx)
const debouncedBottomInset = ref<number>(props.bottomInsetPx)
let insetDebounceTimer: ReturnType<typeof setTimeout> | null = null

function isMealStop(stop: ScheduledStop): boolean {
  return stop.meal_slot !== null || stop.poi.category === 'food'
}

function getStopPinType(stop: ScheduledStop): 'scenic' | 'food' | 'hotel' | 'other' {
  if (isMealStop(stop)) return 'food'
  if (stop.poi.category === 'hotel') return 'hotel'
  if (
    stop.poi.category === 'scenic' ||
    stop.poi.category === 'museum' ||
    stop.poi.category === 'nature' ||
    stop.poi.category === 'nightlife'
  ) {
    return 'scenic'
  }
  return 'other'
}

function getStopPinLabel(stop: ScheduledStop, index: number): string | number {
  if (stop.meal_slot === 'lunch') return 'L'
  if (stop.meal_slot === 'dinner') return 'D'
  if (isMealStop(stop)) return ''
  return index + 1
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
  cosLat: number
  scale: number
  offsetX: number
  offsetY: number
}

const projectionBounds = computed<ProjectionBounds>(() => {
  const pts: GeoPoint[] = []

  if (props.itinerary) {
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
    if (isValidGeoPoint(props.itinerary.hotel_anchor?.location)) {
      pts.push(props.itinerary.hotel_anchor.location)
    }
    if (pts.length === 0) {
      collectFromDays(props.itinerary.days)
    }
  } else if (isCandidatePreviewMode.value) {
    for (const poi of props.candidatePois) {
      if (isValidGeoPoint(poi.location)) pts.push(poi.location)
    }
    for (const hotel of props.candidateHotels) {
      if (isValidGeoPoint(hotel.location)) pts.push(hotel.location)
    }
  }

  const padLeft = Math.min(460, Math.max(80, Math.round(debouncedLeftInset.value * 0.72)))
  const padRight = 96
  const padTop = 96
  const padBottom = Math.min(240, Math.max(88, Math.round(debouncedBottomInset.value * 0.72)))

  if (pts.length === 0) {
    return {
      minLng: 120.1,
      maxLng: 120.2,
      minLat: 30.2,
      maxLat: 30.3,
      cosLat: Math.cos((30.25 * Math.PI) / 180),
      scale: 1,
      offsetX: padLeft,
      offsetY: padTop,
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

  const meanLat = (minLat + maxLat) / 2
  const cosLat = Math.max(0.2, Math.cos((meanLat * Math.PI) / 180))
  const projectedLngSpan = lngSpan * cosLat

  const innerW = Math.max(240, SVG_WIDTH - padLeft - padRight)
  const innerH = Math.max(200, SVG_HEIGHT - padTop - padBottom)
  const scaleX = innerW / projectedLngSpan
  const scaleY = innerH / latSpan
  const scale = Math.min(scaleX, scaleY) * svgZoom.value

  const usedW = projectedLngSpan * scale
  const usedH = latSpan * scale
  const offsetX = padLeft + (innerW - usedW) / 2
  const offsetY = padTop + (innerH - usedH) / 2

  return {
    minLng,
    maxLng,
    minLat,
    maxLat,
    cosLat,
    scale,
    offsetX,
    offsetY,
  }
})

function projectPoint(pt: GeoPoint): { x: number; y: number } {
  const b = projectionBounds.value
  const x = b.offsetX + (pt.lng - b.minLng) * b.cosLat * b.scale
  const y = b.offsetY + (b.maxLat - pt.lat) * b.scale
  return {
    x: Number(x.toFixed(2)),
    y: Number(y.toFixed(2)),
  }
}

const gridLines = computed(() => {
  const verticalCount = 8
  const horizontalCount = 6
  const verticals: number[] = []
  const horizontals: number[] = []

  for (let i = 1; i < verticalCount; i++) {
    verticals.push(Number(((SVG_WIDTH * i) / verticalCount).toFixed(1)))
  }
  for (let j = 1; j < horizontalCount; j++) {
    horizontals.push(Number(((SVG_HEIGHT * j) / horizontalCount).toFixed(1)))
  }
  return { verticals, horizontals }
})

interface SvgSegmentItem {
  key: string
  dayIndex: number
  isCurrentDay: boolean
  mode: string
  source: string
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

interface DayPolylineItem {
  dayIndex: number
  isCurrentDay: boolean
  pointsAttr: string
}

const dayPolylines = computed<DayPolylineItem[]>(() => {
  if (!props.itinerary) return []
  const hotel = props.itinerary.hotel_anchor ?? null
  const items: DayPolylineItem[] = []

  for (const day of props.itinerary.days) {
    if (props.selectedDayIndex > 0 && day.day_index !== props.selectedDayIndex) {
      continue
    }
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
      isCurrentDay: props.selectedDayIndex <= 0 || day.day_index === props.selectedDayIndex,
      pointsAttr,
    })
  }
  return items
})

const svgLegOverlays = computed<SvgSegmentItem[]>(() => {
  if (!props.itinerary) return []
  const segs: SvgSegmentItem[] = []
  for (const day of visibleDays.value) {
    day.stops.forEach((stop, idx) => {
      if (idx === 0 || !stop.transit_from_prev) return
      const prevStop = day.stops[idx - 1]
      const poly = stop.transit_from_prev.polyline
      const rawPts: GeoPoint[] = []
      if (poly && poly.length >= 2) {
        for (const p of poly) {
          if (isValidGeoPoint(p)) rawPts.push(p)
        }
      } else if (isValidGeoPoint(prevStop.poi.location) && isValidGeoPoint(stop.poi.location)) {
        rawPts.push(prevStop.poi.location, stop.poi.location)
      }
      if (rawPts.length < 2) return
      const pointsAttr = rawPts
        .map((pt) => {
          const p = projectPoint(pt)
          return `${p.x},${p.y}`
        })
        .join(' ')
      segs.push({
        key: `seg-${day.day_index}-${idx}`,
        dayIndex: day.day_index,
        isCurrentDay: true,
        mode: stop.transit_from_prev.mode,
        source: stop.transit_from_prev.source,
        pointsAttr,
      })
    })
  }
  return segs
})

interface SvgStopMarker {
  poiId: string
  dayIndex: number
  order: number
  stop: ScheduledStop
  x: number
  y: number
  pinType: 'scenic' | 'food' | 'hotel' | 'other'
  pinLabel: string | number
  isMeal: boolean
  isSelected: boolean
  muted: boolean
  ariaLabel: string
}

const svgStopMarkers = computed<SvgStopMarker[]>(() => {
  if (!props.itinerary) return []
  const markers: SvgStopMarker[] = []
  for (const day of visibleDays.value) {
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
        pinType: getStopPinType(stop),
        pinLabel: getStopPinLabel(stop, idx),
        isMeal: meal,
        isSelected: props.selectedPoiId === stop.poi.poi_id,
        muted: false,
        ariaLabel: `第 ${day.day_index} 天第 ${idx + 1} 站 · ${mealLabel}：${stop.poi.name}`,
      })
    })
  }
  return markers
})

interface SvgCandidateMarker {
  poi: GroundedPOI
  x: number
  y: number
  pinType: 'scenic' | 'food' | 'hotel' | 'other'
  label: string | number
  selected: boolean
  muted: boolean
}

const svgCandidateMarkers = computed<SvgCandidateMarker[]>(() => {
  if (!isCandidatePreviewMode.value) return []
  const markers: SvgCandidateMarker[] = []
  const selectedSet = new Set(props.selectedCandidatePoiIds)
  let checkedOrder = 0

  for (const poi of props.candidatePois) {
    if (!isValidGeoPoint(poi.location)) continue
    const isChecked = selectedSet.has(poi.poi_id)
    if (isChecked) checkedOrder += 1
    const { x, y } = projectPoint(poi.location)
    markers.push({
      poi,
      x,
      y,
      pinType: poi.category === 'food' ? 'food' : 'scenic',
      label: isChecked ? checkedOrder : '',
      selected: props.selectedPoiId === poi.poi_id,
      muted: !isChecked,
    })
  }

  for (const hotel of props.candidateHotels) {
    if (!isValidGeoPoint(hotel.location)) continue
    const { x, y } = projectPoint(hotel.location)
    const isHotelSelected = props.selectedCandidateHotelId === hotel.poi_id
    markers.push({
      poi: hotel,
      x,
      y,
      pinType: 'hotel',
      label: '',
      selected: props.selectedPoiId === hotel.poi_id || isHotelSelected,
      muted: !isHotelSelected,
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
  if (!props.selectedPoiId) return null
  if (props.itinerary) {
    const hotel = props.itinerary.hotel_anchor
    if (hotel && hotel.poi_id === props.selectedPoiId) {
      const links = resolveHotelLinks(hotel)
      const hotelPrice = formatHotelPrice(hotel)
      const priceLabel =
        hotel.estimated_cost_cny > 0
          ? `${hotelPrice.priceText}（${hotelPrice.sourceLabel}）`
          : '全程住宿锚点'
      return {
        name: hotel.name,
        subtitle: '酒店锚点',
        address: hotel.address,
        timeRange: priceLabel,
        pinType: 'hotel' as const,
        amapUrl: links.amapUrl,
        bookingUrl: links.bookingUrl,
      }
    }
    for (const day of props.itinerary.days) {
      for (const stop of day.stops) {
        if (stop.poi.poi_id === props.selectedPoiId) {
          return {
            name: stop.poi.name,
            subtitle: isMealStop(stop) ? '餐饮停靠' : '景点停靠',
            address: stop.poi.address,
            timeRange: `${formatMinute(stop.arrival_minute)} – ${formatMinute(stop.departure_minute)}`,
            pinType: getStopPinType(stop),
            amapUrl: null as string | null,
            bookingUrl: null as string | null,
          }
        }
      }
    }
  }
  for (const poi of props.candidatePois) {
    if (poi.poi_id === props.selectedPoiId) {
      return {
        name: poi.name,
        subtitle: '候选景点',
        address: poi.address,
        timeRange: `建议 ${poi.suggested_duration_min} 分钟`,
        pinType: 'scenic' as const,
        amapUrl: null,
        bookingUrl: null,
      }
    }
  }
  return null
})

function handleSelectPoi(poiId: string, dayIndex: number): void {
  emit('select-poi', poiId, dayIndex)
}

function fitAMapOverlays(
  overlays: unknown[],
  immediate = false,
  leftInset = props.leftInsetPx,
  bottomInset = props.bottomInsetPx,
): void {
  const map = amapInstanceRef.value
  if (!map || overlays.length === 0) return

  const rect = amapContainerRef.value?.getBoundingClientRect()
  const containerW = rect && rect.width > 0 ? rect.width : typeof window !== 'undefined' ? window.innerWidth : 1280
  const containerH = rect && rect.height > 0 ? rect.height : typeof window !== 'undefined' ? window.innerHeight : 720

  const isMobileViewport = containerW < 1024
  const safeTop = isMobileViewport
    ? Math.min(56, Math.round(containerH * 0.1))
    : Math.min(64, Math.round(containerH * 0.12))
  const safeRight = isMobileViewport
    ? Math.min(24, Math.round(containerW * 0.08))
    : Math.min(48, Math.round(containerW * 0.15))
  const safeLeft =
    leftInset > 0
      ? Math.min(Math.round(leftInset + 24), Math.round(containerW * 0.45))
      : Math.min(24, Math.round(containerW * 0.08))
  const safeBottom = Math.min(
    Math.max(48, Math.round(bottomInset)),
    Math.round(containerH * (isMobileViewport ? 0.42 : 0.55)),
  )
  const effectiveImmediate = isMobileViewport ? true : immediate

  map.setFitView?.(overlays, effectiveImmediate, [safeTop, safeRight, safeBottom, safeLeft], 16)

  const pts: GeoPoint[] = []
  if (props.itinerary) {
    for (const day of visibleDays.value) {
      for (const stop of day.stops) {
        if (isValidGeoPoint(stop.poi.location)) pts.push(stop.poi.location)
      }
    }
    if (isValidGeoPoint(props.itinerary.hotel_anchor?.location)) {
      pts.push(props.itinerary.hotel_anchor.location)
    }
  } else {
    for (const p of props.candidatePois) {
      if (isValidGeoPoint(p.location)) pts.push(p.location)
    }
    for (const h of props.candidateHotels) {
      if (isValidGeoPoint(h.location)) pts.push(h.location)
    }
  }
  if (pts.length > 0 && typeof map.getZoom === 'function') {
    const lngs = pts.map((p) => p.lng)
    const lats = pts.map((p) => p.lat)
    const minLng = Math.min(...lngs)
    const maxLng = Math.max(...lngs)
    const minLat = Math.min(...lats)
    const maxLat = Math.max(...lats)
    const maxSpan = Math.max(maxLng - minLng, maxLat - minLat)
    const isSameCitySpan = maxSpan < 1.2
    const minCityZoom = maxSpan < 0.35 ? 11 : 10
    const currentZoom = map.getZoom()
    if (typeof currentZoom === 'number' && Number.isFinite(currentZoom)) {
      if (currentZoom > 16) {
        map.setZoom?.(16)
      } else if (isSameCitySpan && currentZoom < minCityZoom) {
        map.setZoom?.(minCityZoom)
        map.setCenter?.([(minLng + maxLng) / 2, (minLat + maxLat) / 2])
      }
    }
  }
}

function handleFitAll(): void {
  if (mapMode.value === 'amap' && amapInstanceRef.value && amapOverlaysRef.value.length > 0) {
    fitAMapOverlays(amapOverlaysRef.value, false)
    return
  }
  svgZoom.value = 1
}

function handleZoomIn(): void {
  if (mapMode.value === 'amap' && amapInstanceRef.value) {
    amapInstanceRef.value.zoomIn?.()
    return
  }
  svgZoom.value = Math.min(2.4, Number((svgZoom.value + 0.25).toFixed(2)))
}

function handleZoomOut(): void {
  if (mapMode.value === 'amap' && amapInstanceRef.value) {
    amapInstanceRef.value.zoomOut?.()
    return
  }
  svgZoom.value = Math.max(0.75, Number((svgZoom.value - 0.25).toFixed(2)))
}

function buildMarkerSvgElement(
  pinType: 'scenic' | 'food' | 'hotel' | 'other',
  label: string | number,
  isSelected: boolean,
  muted: boolean,
): HTMLElement {
  const ns = 'http://www.w3.org/2000/svg'
  const wrap = document.createElement('div')
  wrap.style.width = '28px'
  wrap.style.height = '28px'
  wrap.style.display = 'flex'
  wrap.style.alignItems = 'center'
  wrap.style.justifyContent = 'center'
  wrap.style.cursor = 'pointer'
  wrap.style.opacity = muted ? '0.35' : '1'
  wrap.style.transform = isSelected ? 'scale(1.15)' : 'scale(1)'
  wrap.style.transition = 'transform 150ms cubic-bezier(.2, .7, .2, 1)'

  const svg = document.createElementNS(ns, 'svg')
  svg.setAttribute('viewBox', '0 0 32 32')
  svg.setAttribute('width', '28')
  svg.setAttribute('height', '28')
  svg.style.overflow = 'visible'

  if (isSelected) {
    const ring = document.createElementNS(ns, pinType === 'food' ? 'rect' : 'circle')
    if (pinType === 'food') {
      ring.setAttribute('x', '2.5')
      ring.setAttribute('y', '2.5')
      ring.setAttribute('width', '27')
      ring.setAttribute('height', '27')
      ring.setAttribute('rx', '6')
    } else {
      ring.setAttribute('cx', '16')
      ring.setAttribute('cy', '16')
      ring.setAttribute('r', '14')
    }
    ring.setAttribute('fill', 'none')
    ring.setAttribute('stroke', '#1F1B16')
    ring.setAttribute('stroke-width', '2')
    svg.appendChild(ring)
  }

  if (pinType === 'hotel') {
    const diamond = document.createElementNS(ns, 'polygon')
    diamond.setAttribute('points', '16,3.5 28.5,16 16,28.5 3.5,16')
    diamond.setAttribute('fill', '#25455C')
    diamond.setAttribute('stroke', '#FBF8F1')
    diamond.setAttribute('stroke-width', '2')
    svg.appendChild(diamond)

    const txt = document.createElementNS(ns, 'text')
    txt.setAttribute('x', '16')
    txt.setAttribute('y', '20')
    txt.setAttribute('text-anchor', 'middle')
    txt.setAttribute('fill', '#FBF8F1')
    txt.setAttribute('font-size', '11')
    txt.setAttribute('font-weight', '600')
    txt.textContent = 'H'
    svg.appendChild(txt)
  } else if (pinType === 'food') {
    const rect = document.createElementNS(ns, 'rect')
    rect.setAttribute('x', '4.5')
    rect.setAttribute('y', '4.5')
    rect.setAttribute('width', '23')
    rect.setAttribute('height', '23')
    rect.setAttribute('rx', '4.5')
    rect.setAttribute('fill', '#C58A1E')
    rect.setAttribute('stroke', '#FBF8F1')
    rect.setAttribute('stroke-width', '2')
    svg.appendChild(rect)

    const txt = document.createElementNS(ns, 'text')
    txt.setAttribute('x', '16')
    txt.setAttribute('y', '20')
    txt.setAttribute('text-anchor', 'middle')
    txt.setAttribute('fill', '#FBF8F1')
    txt.setAttribute('font-size', '11')
    txt.setAttribute('font-weight', '600')
    txt.textContent = String(label || '餐')
    svg.appendChild(txt)
  } else {
    const circle = document.createElementNS(ns, 'circle')
    circle.setAttribute('cx', '16')
    circle.setAttribute('cy', '16')
    circle.setAttribute('r', '11.5')
    circle.setAttribute('fill', '#B8321F')
    circle.setAttribute('stroke', '#FBF8F1')
    circle.setAttribute('stroke-width', '2')
    svg.appendChild(circle)

    if (label !== '' && !muted) {
      const txt = document.createElementNS(ns, 'text')
      txt.setAttribute('x', '16')
      txt.setAttribute('y', '20')
      txt.setAttribute('text-anchor', 'middle')
      txt.setAttribute('fill', '#FBF8F1')
      txt.setAttribute('font-size', '11')
      txt.setAttribute('font-weight', '600')
      txt.textContent = String(label)
      svg.appendChild(txt)
    }
  }

  wrap.appendChild(svg)
  return wrap
}

function createStopMarkerElement(
  stop: ScheduledStop,
  dayIndex: number,
  order: number,
  isSelected: boolean,
): HTMLElement {
  const pinType = getStopPinType(stop)
  const label = getStopPinLabel(stop, order - 1)
  const el = buildMarkerSvgElement(pinType, label, isSelected, false)
  el.dataset.amapMarkerType = pinType === 'food' ? 'meal' : 'attraction'
  el.dataset.poiId = stop.poi.poi_id
  el.dataset.dayIndex = String(dayIndex)
  el.setAttribute('aria-label', `第 ${dayIndex} 天第 ${order} 站：${stop.poi.name}`)
  return el
}

function createHotelMarkerElement(hotel: GroundedPOI, isSelected: boolean): HTMLElement {
  const el = buildMarkerSvgElement('hotel', 'H', isSelected, false)
  el.dataset.amapMarkerType = 'hotel'
  el.dataset.poiId = hotel.poi_id
  el.setAttribute('aria-label', `酒店锚点：${hotel.name}`)
  return el
}

function createInfoWindowElement(info: AMapMarkerInfo): HTMLElement {
  const card = document.createElement('div')
  card.dataset.testid = 'amap-infowindow-content'
  card.style.minWidth = '200px'
  card.style.maxWidth = '280px'
  card.style.padding = '10px 12px'
  card.style.backgroundColor = '#FBF8F1'
  card.style.border = '1px solid #D6CBB0'
  card.style.outline = '1px solid #D6CBB0'
  card.style.outlineOffset = '-4px'
  card.style.borderRadius = '4px'
  card.style.fontFamily = '"Noto Sans SC", system-ui, sans-serif'
  card.style.color = '#1F1B16'

  const header = document.createElement('div')
  header.style.display = 'flex'
  header.style.alignItems = 'center'
  header.style.justifyContent = 'space-between'
  header.style.gap = '8px'
  header.style.marginBottom = '4px'

  const title = document.createElement('strong')
  title.textContent = info.name
  title.style.fontFamily = '"Noto Serif SC", serif'
  title.style.fontSize = '14px'
  title.style.fontWeight = '600'
  title.style.color = '#1F1B16'

  const badge = document.createElement('span')
  badge.textContent = info.categoryText
  badge.style.fontSize = '11px'
  badge.style.padding = '1px 6px'
  badge.style.borderRadius = '2px'
  badge.style.border = '1px solid #D6CBB0'
  badge.style.color = '#3F382F'
  badge.style.backgroundColor = '#F4EFE3'
  badge.style.flexShrink = '0'

  header.appendChild(title)
  header.appendChild(badge)
  card.appendChild(header)

  const meta = document.createElement('div')
  meta.style.fontSize = '12px'
  meta.style.fontFamily = '"JetBrains Mono", ui-monospace, monospace'
  meta.style.color = '#3F382F'
  meta.style.marginBottom = '3px'
  meta.textContent = info.costText ? `${info.timeRange} · ${info.costText}` : info.timeRange
  card.appendChild(meta)

  if (info.address) {
    const addr = document.createElement('div')
    addr.style.fontSize = '12px'
    addr.style.color = '#6B6254'
    addr.style.lineHeight = '1.5'
    addr.textContent = info.address
    card.appendChild(addr)
  }

  if (info.amapUrl || info.bookingUrl) {
    const linksRow = document.createElement('div')
    linksRow.style.display = 'flex'
    linksRow.style.gap = '10px'
    linksRow.style.marginTop = '6px'
    linksRow.style.paddingTop = '6px'
    linksRow.style.borderTop = '1px dashed #D6CBB0'

    if (info.amapUrl) {
      const a = document.createElement('a')
      a.href = info.amapUrl
      a.target = '_blank'
      a.rel = 'noopener noreferrer'
      a.referrerPolicy = 'no-referrer'
      a.textContent = '高德详情'
      a.style.fontSize = '12px'
      a.style.color = '#25455C'
      a.style.textDecoration = 'underline'
      a.addEventListener('click', (e) => e.stopPropagation())
      linksRow.appendChild(a)
    }
    if (info.bookingUrl) {
      const b = document.createElement('a')
      b.href = info.bookingUrl
      b.target = '_blank'
      b.rel = 'noopener noreferrer'
      b.referrerPolicy = 'no-referrer'
      b.textContent = '携程查价'
      b.style.fontSize = '12px'
      b.style.color = '#25455C'
      b.style.textDecoration = 'underline'
      b.addEventListener('click', (e) => e.stopPropagation())
      linksRow.appendChild(b)
    }
    card.appendChild(linksRow)
  }

  return card
}

function closeAMapInfoWindow(): void {
  try {
    amapInfoWindowRef.value?.close?.()
  } catch {
    // Ignore close errors
  }
}

function openAMapInfoWindow(poiId: string | null): void {
  const AMap = amapSdkRef.value
  const map = amapInstanceRef.value
  if (!AMap || !map || typeof AMap.InfoWindow !== 'function') return
  if (isCompactViewport.value) {
    closeAMapInfoWindow()
    return
  }
  if (!poiId) {
    closeAMapInfoWindow()
    return
  }
  const record = amapMarkerRecords.get(poiId)
  if (!record) {
    closeAMapInfoWindow()
    return
  }
  try {
    if (!amapInfoWindowRef.value) {
      const infoOpts: Record<string, unknown> = { isCustom: true }
      if (typeof AMap.Pixel === 'function') {
        infoOpts.offset = new AMap.Pixel(0, -18)
      }
      amapInfoWindowRef.value = new AMap.InfoWindow(infoOpts)
    }
    const contentEl = createInfoWindowElement(record.info)
    amapInfoWindowRef.value.setContent?.(contentEl)
    amapInfoWindowRef.value.open?.(map, record.position)
  } catch {
    // Ignore InfoWindow errors
  }
}

function syncAMapSelectionVisuals(selectedId: string | null): void {
  for (const record of amapMarkerRecords.values()) {
    const isSelected = selectedId !== null && record.info.poiId === selectedId
    record.element.style.transform = isSelected ? 'scale(1.15)' : 'scale(1)'
    record.element.style.zIndex = isSelected ? '120' : '100'
    record.marker.setzIndex?.(isSelected ? 120 : 100)
  }
  openAMapInfoWindow(selectedId)
}

function clearAMapOverlays(): void {
  closeAMapInfoWindow()
  amapMarkerRecords.clear()
  const map = amapInstanceRef.value
  if (map && amapOverlaysRef.value.length > 0) {
    try {
      map.remove(amapOverlaysRef.value)
    } catch {
      // Ignore cleanup errors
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
    const overlays: unknown[] = []
    const hotel = props.itinerary?.hotel_anchor ?? null
    const markerOffset =
      typeof AMap.Pixel === 'function' ? new AMap.Pixel(-14, -14) : undefined

    if (props.itinerary) {
      for (const day of visibleDays.value) {
        const routePts = extractDayRoutePoints(day, hotel)
        if (routePts.length >= 2 && typeof AMap.Polyline === 'function') {
          const isCurrent = props.selectedDayIndex <= 0 || day.day_index === props.selectedDayIndex
          const polyline = new AMap.Polyline({
            path: routePts.map((pt) => [pt.lng, pt.lat]),
            strokeColor: isCurrent ? '#25455C' : '#D6CBB0',
            strokeWeight: isCurrent ? 3 : 2,
            strokeOpacity: isCurrent ? 0.92 : 0.7,
            lineJoin: 'round',
          })
          overlays.push(polyline)
        }

        if (typeof AMap.Marker === 'function') {
          const MarkerCtor = AMap.Marker
          day.stops.forEach((stop, idx) => {
            if (!isValidGeoPoint(stop.poi.location)) return
            const order = idx + 1
            const meal = isMealStop(stop)
            const isSelected = props.selectedPoiId === stop.poi.poi_id
            const contentEl = createStopMarkerElement(stop, day.day_index, order, isSelected)
            const position: [number, number] = [stop.poi.location.lng, stop.poi.location.lat]
            const markerOpts: Record<string, unknown> = {
              position,
              title: stop.poi.name,
              content: contentEl,
            }
            if (markerOffset) {
              markerOpts.offset = markerOffset
            }
            const marker = new MarkerCtor(markerOpts)
            const categoryLabel =
              stop.meal_slot === 'lunch'
                ? '午餐'
                : stop.meal_slot === 'dinner'
                  ? '晚餐'
                  : meal
                    ? '餐饮'
                    : '景点'
            const costText =
              stop.poi.estimated_cost_cny > 0 ? `约 ¥${Math.round(stop.poi.estimated_cost_cny)}` : '免费'

            amapMarkerRecords.set(stop.poi.poi_id, {
              marker,
              element: contentEl,
              position,
              info: {
                poiId: stop.poi.poi_id,
                name: stop.poi.name,
                categoryText: `D${day.day_index} · ${categoryLabel}`,
                timeRange: `${formatMinute(stop.arrival_minute)} – ${formatMinute(stop.departure_minute)}`,
                costText,
                address: stop.poi.address || stop.poi.city,
                pinType: getStopPinType(stop),
                amapUrl: null,
                bookingUrl: null,
                muted: false,
              },
            })

            marker.on?.('click', () => {
              handleSelectPoi(stop.poi.poi_id, day.day_index)
              syncAMapSelectionVisuals(stop.poi.poi_id)
            })
            overlays.push(marker)
          })
        }
      }

      if (hotel && isValidGeoPoint(hotel.location) && typeof AMap.Marker === 'function') {
        const isSelected = props.selectedPoiId === hotel.poi_id
        const contentEl = createHotelMarkerElement(hotel, isSelected)
        const position: [number, number] = [hotel.location.lng, hotel.location.lat]
        const hotelLinks = resolveHotelLinks(hotel)
        const hotelMarkerOpts: Record<string, unknown> = {
          position,
          title: hotel.name,
          content: contentEl,
        }
        if (markerOffset) {
          hotelMarkerOpts.offset = markerOffset
        }
        const hotelMarker = new AMap.Marker(hotelMarkerOpts)
        amapMarkerRecords.set(hotel.poi_id, {
          marker: hotelMarker,
          element: contentEl,
          position,
          info: {
            poiId: hotel.poi_id,
            name: hotel.name,
            categoryText: '酒店锚点',
            timeRange: '全程住宿基准点',
            costText: (() => {
              if (hotel.estimated_cost_cny <= 0) return ''
              const hp = formatHotelPrice(hotel)
              return `${hp.priceText}（${hp.sourceLabel}）`
            })(),
            address: hotel.address || hotel.city,
            pinType: 'hotel',
            amapUrl: hotelLinks.amapUrl,
            bookingUrl: hotelLinks.bookingUrl,
            muted: false,
          },
        })

        hotelMarker.on?.('click', () => {
          handleSelectPoi(hotel.poi_id, props.selectedDayIndex)
          syncAMapSelectionVisuals(hotel.poi_id)
        })
        overlays.push(hotelMarker)
      }
    } else if (isCandidatePreviewMode.value && typeof AMap.Marker === 'function') {
      const MarkerCtor = AMap.Marker
      const selectedSet = new Set(props.selectedCandidatePoiIds)
      let order = 0
      for (const poi of props.candidatePois) {
        if (!isValidGeoPoint(poi.location)) continue
        const checked = selectedSet.has(poi.poi_id)
        if (checked) order += 1
        const el = buildMarkerSvgElement(
          poi.category === 'food' ? 'food' : 'scenic',
          checked ? order : '',
          props.selectedPoiId === poi.poi_id,
          !checked,
        )
        const pos: [number, number] = [poi.location.lng, poi.location.lat]
        const marker = new MarkerCtor({
          position: pos,
          title: poi.name,
          content: el,
          ...(markerOffset ? { offset: markerOffset } : {}),
        })
        marker.on?.('click', () => handleSelectPoi(poi.poi_id, props.selectedDayIndex))
        overlays.push(marker)
      }
      for (const h of props.candidateHotels) {
        if (!isValidGeoPoint(h.location)) continue
        const isSel = props.selectedCandidateHotelId === h.poi_id
        const el = buildMarkerSvgElement('hotel', 'H', isSel, !isSel)
        const pos: [number, number] = [h.location.lng, h.location.lat]
        const marker = new MarkerCtor({
          position: pos,
          title: h.name,
          content: el,
          ...(markerOffset ? { offset: markerOffset } : {}),
        })
        marker.on?.('click', () => handleSelectPoi(h.poi_id, props.selectedDayIndex))
        overlays.push(marker)
      }
    }

    if (overlays.length > 0) {
      map.add(overlays)
      amapOverlaysRef.value = overlays
      fitAMapOverlays(overlays, false)
    }

    if (props.selectedPoiId) {
      openAMapInfoWindow(props.selectedPoiId)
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
        mapStyle: 'amap://styles/whitesmoke',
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

  const sdk = (await loadAMapSdk(
    effectiveJsKey.value,
    effectiveSecurityJsCode.value,
  )) as AMapSdkLike | null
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
  handleWindowResize()
  window.addEventListener('resize', handleWindowResize)
  void initMapEngine()
})

watch([effectiveJsKey, effectiveSecurityJsCode], ([nextKey], [prevKey]) => {
  if (nextKey && nextKey !== prevKey && mapMode.value !== 'amap') {
    void initMapEngine()
  }
})

watch(
  [
    () => props.itinerary,
    () => props.selectedDayIndex,
    () => props.candidatePois,
    () => props.selectedCandidatePoiIds,
    () => props.selectedCandidateHotelId,
  ],
  () => {
    if (!hasMapData.value) {
      clearAMapOverlays()
      return
    }
    if (mapMode.value === 'amap') {
      void ensureAMapInstanceAndRender()
    }
  },
  { deep: true },
)

function findGeoPointByPoiId(poiId: string | null): GeoPoint | null {
  if (!poiId) return null
  if (props.itinerary) {
    if (props.itinerary.hotel_anchor?.poi_id === poiId && isValidGeoPoint(props.itinerary.hotel_anchor.location)) {
      return props.itinerary.hotel_anchor.location
    }
    for (const day of props.itinerary.days) {
      for (const stop of day.stops) {
        if (stop.poi.poi_id === poiId && isValidGeoPoint(stop.poi.location)) {
          return stop.poi.location
        }
      }
    }
  }
  for (const poi of props.candidatePois) {
    if (poi.poi_id === poiId && isValidGeoPoint(poi.location)) {
      return poi.location
    }
  }
  for (const hotel of props.candidateHotels) {
    if (hotel.poi_id === poiId && isValidGeoPoint(hotel.location)) {
      return hotel.location
    }
  }
  return null
}

watch(
  () => props.selectedPoiId,
  (nextPoiId) => {
    dismissedPoiId.value = null
    if (mapMode.value === 'amap' && amapInstanceRef.value) {
      syncAMapSelectionVisuals(nextPoiId)
      const pt = findGeoPointByPoiId(nextPoiId)
      if (pt) {
        amapInstanceRef.value.setCenter?.([pt.lng, pt.lat])
      }
    }
  },
)

watch(
  [() => props.leftInsetPx, () => props.bottomInsetPx],
  ([nextLeft, nextBottom]) => {
    if (insetDebounceTimer !== null) {
      clearTimeout(insetDebounceTimer)
    }
    insetDebounceTimer = setTimeout(() => {
      insetDebounceTimer = null
      debouncedLeftInset.value = nextLeft
      debouncedBottomInset.value = nextBottom
      if (mapMode.value === 'amap' && amapInstanceRef.value && amapOverlaysRef.value.length > 0) {
        amapInstanceRef.value.resize?.()
        fitAMapOverlays(amapOverlaysRef.value, isCompactViewport.value, nextLeft, nextBottom)
      }
    }, 220)
  },
)

onBeforeUnmount(() => {
  window.removeEventListener('resize', handleWindowResize)
  if (insetDebounceTimer !== null) {
    clearTimeout(insetDebounceTimer)
    insetDebounceTimer = null
  }
  clearAMapOverlays()
  amapInfoWindowRef.value = null
  try {
    amapInstanceRef.value?.destroy?.()
  } catch {
    // Ignore destroy errors
  }
  amapInstanceRef.value = null
})
</script>

<template>
  <section
    class="relative h-full w-full overflow-hidden bg-[var(--color-paper-50)]"
    aria-label="全屏旅行地图"
  >
    <!-- AMap Live Container -->
    <div
      v-show="hasMapData && mapMode === 'amap'"
      ref="amapContainerRef"
      data-testid="amap-live-container"
      class="h-full w-full"
    />
    <!-- 轻度米色纸感护眼蒙层（移除 mix-blend-multiply 避免每帧 WebGL GPU 合成卡顿） -->
    <div
      v-if="hasMapData && mapMode === 'amap'"
      class="pointer-events-none absolute inset-0 bg-[var(--color-paper-100)]/20"
      aria-hidden="true"
    />

    <!-- 空状态：全国/纸图概览 + 罗盘线稿 -->
    <div
      v-if="!hasMapData"
      data-testid="itinerary-map-empty"
      class="relative flex h-full w-full items-center justify-center overflow-hidden bg-[var(--color-paper-50)]"
    >
      <svg
        class="journal-animate-map-drift pointer-events-none absolute inset-[-40px] h-[calc(100%+80px)] w-[calc(100%+80px)]"
        viewBox="0 0 1200 800"
        preserveAspectRatio="xMidYMid slice"
        aria-hidden="true"
      >
        <g stroke="#E9E1CF" stroke-width="1">
          <line v-for="x in [150, 300, 450, 600, 750, 900, 1050]" :key="`ev-${x}`" :x1="x" y1="0" :x2="x" y2="800" />
          <line v-for="y in [133, 266, 400, 533, 666]" :key="`eh-${y}`" x1="0" :y1="y" x2="1200" :y2="y" />
        </g>
        <!-- 等高线与海图曲线 -->
        <g fill="none" stroke="#D6CBB0" stroke-width="1">
          <path d="M-40 620 C 180 510, 290 420, 460 470 C 610 515, 650 690, 510 830" />
          <path d="M-40 530 C 210 400, 340 310, 540 385 C 710 450, 750 670, 610 840" />
          <path d="M1240 160 C 1020 240, 920 350, 760 280 C 630 225, 660 55, 810 -30" />
          <path d="M1240 260 C 980 355, 870 465, 690 365 C 550 285, 595 75, 760 -40" />
          <path d="M 380 180 Q 620 240, 880 175" stroke-dasharray="4 6" stroke="#25455C" stroke-opacity="0.3" />
        </g>
      </svg>

      <!-- 中央空罗盘线稿（桌面避让左手账页，移动端/平板避让底部 Sheet） -->
      <div
        class="relative z-10 flex flex-col items-center gap-3 pb-[44vh] text-center transition-transform duration-300 min-[1100px]:pb-0 min-[1100px]:pl-[380px]"
      >
        <svg class="h-16 w-16 text-[var(--color-ink-500)]" viewBox="0 0 64 64" fill="none" aria-hidden="true">
          <circle cx="32" cy="32" r="24" stroke="currentColor" stroke-width="1.25" />
          <circle cx="32" cy="32" r="19" stroke="#D6CBB0" stroke-width="1" stroke-dasharray="2 3" />
          <polygon points="32,14 36,32 32,36 28,32" fill="#B8321F" fill-opacity="0.85" />
          <polygon points="32,50 36,32 32,28 28,32" stroke="currentColor" stroke-width="1.2" fill="none" />
          <circle cx="32" cy="32" r="2" fill="#FBF8F1" stroke="currentColor" stroke-width="1.2" />
        </svg>
        <p class="font-serif-journal text-base font-semibold text-[var(--color-ink-700)]">
          地图将随行程出现
        </p>
        <p class="font-hand-journal text-xs text-[var(--color-ink-500)]">
          确认目的地与路线后，坐标点位与笔迹航线将落于纸面之上
        </p>
      </div>
    </div>

    <!-- 无 Key / 降级 SVG 真实坐标拓扑图 -->
    <div
      v-if="hasMapData && mapMode !== 'amap'"
      class="relative h-full w-full"
    >
      <svg
        data-testid="itinerary-svg-map"
        :viewBox="`0 0 ${SVG_WIDTH} ${SVG_HEIGHT}`"
        preserveAspectRatio="xMidYMid slice"
        class="h-full w-full bg-[var(--color-paper-50)]"
        role="img"
        aria-label="行程真实坐标 SVG 拓扑地图"
      >
        <!-- 经纬网格线（paper-200 1px） -->
        <g aria-hidden="true">
          <line
            v-for="(vx, idx) in gridLines.verticals"
            :key="`vx-${idx}`"
            :x1="vx"
            y1="0"
            :x2="vx"
            :y2="SVG_HEIGHT"
            stroke="#E9E1CF"
            stroke-width="1"
          />
          <line
            v-for="(hy, idx) in gridLines.horizontals"
            :key="`hy-${idx}`"
            x1="0"
            :y1="hy"
            :x2="SVG_WIDTH"
            :y2="hy"
            stroke="#E9E1CF"
            stroke-width="1"
          />
          <text
            :x="SVG_WIDTH - 24"
            y="36"
            text-anchor="end"
            fill="#6B6254"
            font-size="11"
            font-family="var(--font-mono)"
          >
            {{ projectionBounds.minLng.toFixed(3) }}E – {{ projectionBounds.maxLng.toFixed(3) }}E /
            {{ projectionBounds.minLat.toFixed(3) }}N – {{ projectionBounds.maxLat.toFixed(3) }}N
          </text>
        </g>

        <!-- 每日主路线（笔迹动画，白色描边底 + 黛青实线） -->
        <g>
          <polyline
            v-for="line in dayPolylines"
            :key="`outline-day-${line.dayIndex}`"
            :points="line.pointsAttr"
            stroke="#FBF8F1"
            stroke-width="6"
            fill="none"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
          <polyline
            v-for="line in dayPolylines"
            :key="`line-day-${line.dayIndex}`"
            data-testid="map-day-polyline"
            :data-day-index="line.dayIndex"
            :points="line.pointsAttr"
            :stroke="line.isCurrentDay ? '#25455C' : '#D6CBB0'"
            :stroke-width="line.isCurrentDay ? 3 : 2"
            stroke-opacity="0.92"
            fill="none"
            stroke-linecap="round"
            stroke-linejoin="round"
            class="journal-animate-draw"
          />
        </g>

        <!-- 步行虚线 / 直线估算点线覆盖层 -->
        <g>
          <polyline
            v-for="seg in svgLegOverlays"
            :key="seg.key"
            :points="seg.pointsAttr"
            :stroke="seg.source === 'haversine_fallback' ? '#B8321F' : '#FBF8F1'"
            stroke-width="2"
            :stroke-dasharray="
              seg.source === 'haversine_fallback'
                ? '2 5'
                : seg.mode === 'walking'
                  ? '5 5'
                  : 'none'
            "
            fill="none"
            stroke-linecap="round"
          />
        </g>

        <!-- HITL2 候选预览点位（未正式生成行程前） -->
        <g
          v-for="cm in svgCandidateMarkers"
          :key="`cand-${cm.poi.poi_id}`"
          role="button"
          tabindex="0"
          :aria-label="`候选地点：${cm.poi.name}`"
          class="cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--color-vermilion-600)]"
          @click="handleSelectPoi(cm.poi.poi_id, selectedDayIndex)"
          @keydown.enter.prevent="handleSelectPoi(cm.poi.poi_id, selectedDayIndex)"
        >
          <foreignObject :x="cm.x - 16" :y="cm.y - 16" width="32" height="32">
            <div class="flex h-full w-full items-center justify-center">
              <PinIcon
                :type="cm.pinType"
                :label="cm.label"
                :selected="cm.selected"
                :muted="cm.muted"
              />
            </div>
          </foreignObject>
          <text
            v-if="!cm.muted || cm.selected"
            :x="cm.x"
            :y="cm.y - 18"
            text-anchor="middle"
            fill="#1F1B16"
            font-size="11"
            font-weight="600"
            stroke="#FBF8F1"
            stroke-width="3.5"
            paint-order="stroke"
          >
            {{ cm.poi.name }}
          </text>
        </g>

        <!-- 酒店锚点 Marker（黛青菱形） -->
        <g
          v-if="hotelProjected"
          role="button"
          tabindex="0"
          data-testid="map-hotel-marker"
          :data-poi-id="hotelProjected.hotel.poi_id"
          :aria-label="`酒店锚点：${hotelProjected.hotel.name}`"
          :aria-pressed="hotelProjected.isSelected"
          class="cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--color-vermilion-600)]"
          @click="handleSelectPoi(hotelProjected.hotel.poi_id, selectedDayIndex)"
          @keydown.enter.prevent="handleSelectPoi(hotelProjected.hotel.poi_id, selectedDayIndex)"
          @keydown.space.prevent="handleSelectPoi(hotelProjected.hotel.poi_id, selectedDayIndex)"
        >
          <circle
            v-if="hotelProjected.isSelected"
            :cx="hotelProjected.x"
            :cy="hotelProjected.y"
            r="19"
            fill="none"
            stroke="#1F1B16"
            stroke-width="2"
          />
          <polygon
            :points="`${hotelProjected.x},${hotelProjected.y - 14} ${hotelProjected.x + 14},${hotelProjected.y} ${hotelProjected.x},${hotelProjected.y + 14} ${hotelProjected.x - 14},${hotelProjected.y}`"
            fill="#25455C"
            stroke="#FBF8F1"
            stroke-width="2"
          />
          <text
            :x="hotelProjected.x"
            :y="hotelProjected.y + 4"
            text-anchor="middle"
            fill="#FBF8F1"
            font-size="11"
            font-weight="600"
            font-family="var(--font-mono)"
          >
            H
          </text>
          <text
            :x="hotelProjected.x"
            :y="hotelProjected.y + 27"
            text-anchor="middle"
            fill="#25455C"
            font-size="11"
            font-weight="600"
            stroke="#FBF8F1"
            stroke-width="3.5"
            paint-order="stroke"
          >
            {{ hotelProjected.hotel.name }}
          </text>
        </g>

        <!-- 行程停靠站点 Markers -->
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
          class="cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--color-vermilion-600)]"
          @click="handleSelectPoi(marker.poiId, marker.dayIndex)"
          @keydown.enter.prevent="handleSelectPoi(marker.poiId, marker.dayIndex)"
          @keydown.space.prevent="handleSelectPoi(marker.poiId, marker.dayIndex)"
        >
          <circle
            v-if="marker.isSelected && !marker.isMeal"
            :cx="marker.x"
            :cy="marker.y"
            r="17"
            fill="none"
            stroke="#1F1B16"
            stroke-width="2"
          />
          <rect
            v-if="marker.isSelected && marker.isMeal"
            :x="marker.x - 16"
            :y="marker.y - 16"
            width="32"
            height="32"
            rx="6"
            fill="none"
            stroke="#1F1B16"
            stroke-width="2"
          />

          <!-- 餐饮：赭黄圆角方形 -->
          <rect
            v-if="marker.isMeal"
            :x="marker.x - 12"
            :y="marker.y - 12"
            width="24"
            height="24"
            rx="4.5"
            fill="#C58A1E"
            stroke="#FBF8F1"
            stroke-width="2"
          />
          <!-- 景点：朱砂圆 -->
          <circle
            v-else
            :cx="marker.x"
            :cy="marker.y"
            :r="marker.isSelected ? 13 : 12"
            fill="#B8321F"
            stroke="#FBF8F1"
            stroke-width="2"
          />

          <text
            :x="marker.x"
            :y="marker.y + 4"
            text-anchor="middle"
            fill="#FBF8F1"
            font-size="11"
            font-weight="600"
            font-family="var(--font-mono)"
          >
            {{ marker.pinLabel || marker.order }}
          </text>

          <text
            :x="marker.x"
            :y="marker.y - 18"
            text-anchor="middle"
            fill="#1F1B16"
            font-size="11"
            font-weight="600"
            stroke="#FBF8F1"
            stroke-width="3.5"
            paint-order="stroke"
          >
            {{ marker.stop.poi.name }}
          </text>
        </g>
      </svg>
    </div>

    <!-- 选中站点纸片信息浮窗（双线边框） -->
    <div
      v-if="hasMapData && selectedPoiDetails && dismissedPoiId !== props.selectedPoiId"
      data-testid="map-selected-detail"
      class="paper-double-border paper-shadow absolute top-14 right-3 left-3 z-20 flex flex-col gap-1.5 rounded-lg bg-[var(--color-paper-50)] px-3.5 py-3 text-xs sm:right-4 sm:left-auto sm:max-w-sm"
    >
      <div class="flex items-center justify-between gap-2">
        <div class="flex min-w-0 items-center gap-2">
          <PinIcon :type="selectedPoiDetails.pinType" size="sm" />
          <span class="font-serif-journal truncate text-sm font-semibold text-[var(--color-ink-900)]">
            {{ selectedPoiDetails.name }}
          </span>
        </div>
        <div class="flex shrink-0 items-center gap-1.5">
          <span class="rounded-[2px] border border-[var(--color-paper-300)] bg-[var(--color-paper-100)] px-1.5 py-0.5 text-xs text-[var(--color-ink-700)]">
            {{ selectedPoiDetails.subtitle }}
          </span>
          <button
            type="button"
            data-testid="map-detail-close-btn"
            aria-label="关闭站点浮窗"
            class="cursor-pointer rounded-md p-1 text-[var(--color-ink-500)] hover:bg-[var(--color-paper-100)] hover:text-[var(--color-ink-900)]"
            @click.stop="dismissedPoiId = props.selectedPoiId"
          >
            <X class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
          </button>
        </div>
      </div>
      <div class="font-mono-id flex items-center justify-between gap-2 text-xs text-[var(--color-ink-700)]">
        <span>{{ selectedPoiDetails.timeRange }}</span>
        <span class="truncate font-sans text-[var(--color-ink-500)]">{{ selectedPoiDetails.address }}</span>
      </div>
      <div
        v-if="selectedPoiDetails.amapUrl || selectedPoiDetails.bookingUrl"
        class="flex items-center gap-3 border-t border-dashed border-[var(--color-paper-300)] pt-1.5"
      >
        <a
          v-if="selectedPoiDetails.amapUrl"
          :href="selectedPoiDetails.amapUrl"
          target="_blank"
          rel="noopener noreferrer"
          referrerpolicy="no-referrer"
          class="text-[var(--color-indigo-700)] underline underline-offset-2 hover:text-[var(--color-indigo-500)]"
          @click.stop
        >
          高德详情
        </a>
        <a
          v-if="selectedPoiDetails.bookingUrl"
          :href="selectedPoiDetails.bookingUrl"
          target="_blank"
          rel="noopener noreferrer"
          referrerpolicy="no-referrer"
          class="text-[var(--color-indigo-700)] underline underline-offset-2 hover:text-[var(--color-indigo-500)]"
          @click.stop
        >
          携程查价
        </a>
      </div>
    </div>

    <!-- ④ 右下角图例与控件 -->
    <div
      data-testid="map-controls-stack"
      class="pointer-events-none absolute z-20 flex flex-col items-end gap-2"
      :class="isCompactViewport && props.bottomInsetPx > 0 ? 'right-3' : 'right-4 bottom-4'"
      :style="controlsStackStyle"
    >
      <!-- 缩放与适应全程 -->
      <div
        v-if="hasMapData"
        class="paper-shadow pointer-events-auto flex items-center gap-1 rounded-lg border border-[var(--color-paper-200)] bg-[var(--color-paper-50)] p-1"
      >
        <button
          type="button"
          aria-label="放大地图"
          class="journal-transition inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-md text-[var(--color-ink-700)] hover:bg-[var(--color-paper-100)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
          @click="handleZoomIn"
        >
          <Plus class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
        </button>
        <button
          type="button"
          aria-label="缩小地图"
          class="journal-transition inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-md text-[var(--color-ink-700)] hover:bg-[var(--color-paper-100)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
          @click="handleZoomOut"
        >
          <Minus class="h-4 w-4" :stroke-width="1.5" aria-hidden="true" />
        </button>
        <span class="h-4 w-px bg-[var(--color-paper-200)]" aria-hidden="true" />
        <button
          type="button"
          data-testid="map-fit-all-btn"
          class="journal-transition inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md px-2.5 text-xs font-medium text-[var(--color-ink-700)] hover:bg-[var(--color-paper-100)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-vermilion-600)]"
          @click="handleFitAll"
        >
          <LocateFixed class="h-3.5 w-3.5" :stroke-width="1.5" aria-hidden="true" />
          <span>适应全程</span>
        </button>
      </div>

      <!-- 图例卡片 -->
      <footer
        v-if="showLegendBody || mapMode !== 'amap'"
        class="paper-shadow pointer-events-auto flex max-w-[276px] flex-col items-end gap-1.5 rounded-lg border border-[var(--color-paper-200)] bg-[var(--color-paper-50)]/95 px-3.5 py-2.5 text-xs text-[var(--color-ink-700)]"
      >
        <div v-if="showLegendBody" class="flex flex-wrap items-center justify-end gap-3">
          <span class="inline-flex items-center gap-1">
            <span class="h-2.5 w-2.5 rounded-full bg-[var(--color-pin-scenic)]" aria-hidden="true" />
            <span>景点</span>
          </span>
          <span class="inline-flex items-center gap-1">
            <span class="h-2.5 w-2.5 rounded-[2px] bg-[var(--color-pin-food)]" aria-hidden="true" />
            <span>餐饮</span>
          </span>
          <span class="inline-flex items-center gap-1">
            <span class="h-2.5 w-2.5 rotate-45 bg-[var(--color-pin-hotel)]" aria-hidden="true" />
            <span>酒店</span>
          </span>
          <span v-if="hasHaversineFallback" class="inline-flex items-center gap-1 text-[var(--color-vermilion-600)]">
            <span class="inline-block w-3 border-t-2 border-dotted border-[var(--color-vermilion-600)]" aria-hidden="true" />
            <span>直线估算</span>
          </span>
        </div>

        <p
          v-if="mapMode !== 'amap'"
          data-testid="map-fallback-badge"
          class="font-hand-journal text-xs text-[var(--color-ink-500)]"
        >
          {{ fallbackBadgeText }}
        </p>
      </footer>
    </div>
  </section>
</template>
