<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ExternalLink, MapPin } from 'lucide-vue-next'
import type {
  DayPlan,
  GeoPoint,
  GroundedPOI,
  ScheduledStop,
  TripItinerary,
} from '../types/api'
import { getEffectiveAMapConfig, loadAMapSdk } from '../utils/amapLoader'
import { resolveHotelLinks } from '../utils/safeRender'

const ROUTE_PALETTE = [
  '#0F6E66',
  '#2B5B84',
  '#B8562E',
  '#8F6A1E',
  '#7A4E7A',
  '#1E727D',
  '#4D6B45',
] as const

const HOTEL_COLOR = '#2B5B84'
const MEAL_COLOR = '#B86B19'

const SVG_WIDTH = 800
const SVG_HEIGHT = 500
const SVG_PAD_X = 76
const SVG_PAD_Y = 66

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
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const amapInfoWindowRef = ref<any | null>(null)

interface AMapMarkerInfo {
  poiId: string
  name: string
  categoryText: string
  timeRange: string
  costText: string
  address: string
  color: string
  markerType: 'attraction' | 'meal' | 'hotel'
}

interface AMapMarkerRecord {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  marker: any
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
  cosLat: number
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
      cosLat: Math.cos((30.25 * Math.PI) / 180),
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

  const meanLat = (minLat + maxLat) / 2
  const cosLat = Math.max(0.2, Math.cos((meanLat * Math.PI) / 180))
  const projectedLngSpan = lngSpan * cosLat

  const innerW = SVG_WIDTH - SVG_PAD_X * 2
  const innerH = SVG_HEIGHT - SVG_PAD_Y * 2
  const scaleX = innerW / projectedLngSpan
  const scaleY = innerH / latSpan
  const scale = Math.min(scaleX, scaleY)

  const usedW = projectedLngSpan * scale
  const usedH = latSpan * scale
  const offsetX = SVG_PAD_X + (innerW - usedW) / 2
  const offsetY = SVG_PAD_Y + (innerH - usedH) / 2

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
    const links = resolveHotelLinks(hotel)
    const priceLabel =
      hotel.estimated_cost_cny > 0
        ? `约 ¥${Math.round(hotel.estimated_cost_cny)}/晚`
        : '全程住宿基准点'
    return {
      name: hotel.name,
      subtitle: '酒店锚点',
      address: hotel.address,
      timeRange: priceLabel,
      dayIndex: 0,
      color: HOTEL_COLOR,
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
          dayIndex: day.day_index,
          color: isMealStop(stop) ? MEAL_COLOR : getDayColor(day.day_index),
          amapUrl: null as string | null,
          bookingUrl: null as string | null,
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

function applyMarkerSelectionStyle(el: HTMLElement, color: string, isSelected: boolean): void {
  el.dataset.selected = isSelected ? 'true' : 'false'
  el.style.transform = isSelected ? 'scale(1.16)' : 'scale(1)'
  el.style.zIndex = isSelected ? '120' : '100'
  el.style.boxShadow = isSelected
    ? `0 0 0 4px ${color}33, 0 3px 10px rgba(28, 25, 23, 0.22)`
    : '0 2px 6px rgba(28, 25, 23, 0.18)'
}

function createStopMarkerElement(
  stop: ScheduledStop,
  dayIndex: number,
  order: number,
  isSelected: boolean,
): HTMLElement {
  const meal = isMealStop(stop)
  const color = meal ? MEAL_COLOR : getDayColor(dayIndex)

  if (meal) {
    const wrapper = document.createElement('div')
    wrapper.dataset.amapMarkerType = 'meal'
    wrapper.dataset.poiId = stop.poi.poi_id
    wrapper.dataset.dayIndex = String(dayIndex)
    wrapper.setAttribute('aria-label', `第 ${dayIndex} 天第 ${order} 站餐饮：${stop.poi.name}`)
    wrapper.style.width = '24px'
    wrapper.style.height = '24px'
    wrapper.style.borderRadius = '5px'
    wrapper.style.backgroundColor = MEAL_COLOR
    wrapper.style.border = '2px solid #FFFFFF'
    wrapper.style.display = 'flex'
    wrapper.style.alignItems = 'center'
    wrapper.style.justifyContent = 'center'
    wrapper.style.cursor = 'pointer'
    wrapper.style.transition = 'transform 150ms cubic-bezier(0.22, 1, 0.36, 1), box-shadow 150ms cubic-bezier(0.22, 1, 0.36, 1)'

    const badge = document.createElement('span')
    badge.textContent = String(order)
    badge.style.color = '#FFFFFF'
    badge.style.fontSize = '11px'
    badge.style.fontWeight = '600'
    badge.style.lineHeight = '1'
    badge.style.transform = 'rotate(-45deg)'
    wrapper.appendChild(badge)

    applyMarkerSelectionStyle(wrapper, MEAL_COLOR, isSelected)
    wrapper.style.transform = isSelected ? 'rotate(45deg) scale(1.16)' : 'rotate(45deg)'
    return wrapper
  }

  const el = document.createElement('div')
  el.dataset.amapMarkerType = 'attraction'
  el.dataset.poiId = stop.poi.poi_id
  el.dataset.dayIndex = String(dayIndex)
  el.setAttribute('aria-label', `第 ${dayIndex} 天第 ${order} 站景点：${stop.poi.name}`)
  el.textContent = String(order)
  el.style.width = '26px'
  el.style.height = '26px'
  el.style.borderRadius = '9999px'
  el.style.backgroundColor = color
  el.style.color = '#FFFFFF'
  el.style.border = '2px solid #FFFFFF'
  el.style.display = 'flex'
  el.style.alignItems = 'center'
  el.style.justifyContent = 'center'
  el.style.fontSize = '11px'
  el.style.fontWeight = '600'
  el.style.lineHeight = '1'
  el.style.cursor = 'pointer'
  el.style.transition = 'transform 150ms cubic-bezier(0.22, 1, 0.36, 1), box-shadow 150ms cubic-bezier(0.22, 1, 0.36, 1)'

  applyMarkerSelectionStyle(el, color, isSelected)
  return el
}

function createHotelMarkerElement(hotel: GroundedPOI, isSelected: boolean): HTMLElement {
  const el = document.createElement('div')
  el.dataset.amapMarkerType = 'hotel'
  el.dataset.poiId = hotel.poi_id
  el.setAttribute('aria-label', `酒店锚点：${hotel.name}`)
  el.textContent = 'H'
  el.style.width = '28px'
  el.style.height = '28px'
  el.style.borderRadius = '7px'
  el.style.backgroundColor = HOTEL_COLOR
  el.style.color = '#FFFFFF'
  el.style.border = '2px solid #FFFFFF'
  el.style.display = 'flex'
  el.style.alignItems = 'center'
  el.style.justifyContent = 'center'
  el.style.fontSize = '12px'
  el.style.fontWeight = '600'
  el.style.lineHeight = '1'
  el.style.cursor = 'pointer'
  el.style.transition = 'transform 150ms cubic-bezier(0.22, 1, 0.36, 1), box-shadow 150ms cubic-bezier(0.22, 1, 0.36, 1)'

  applyMarkerSelectionStyle(el, HOTEL_COLOR, isSelected)
  return el
}

function createInfoWindowElement(info: AMapMarkerInfo): HTMLElement {
  const card = document.createElement('div')
  card.dataset.testid = 'amap-infowindow-content'
  card.style.minWidth = '188px'
  card.style.maxWidth = '264px'
  card.style.padding = '8px 12px'
  card.style.fontFamily = '"Noto Sans SC", system-ui, -apple-system, sans-serif'
  card.style.color = '#1C1917'

  const header = document.createElement('div')
  header.style.display = 'flex'
  header.style.alignItems = 'center'
  header.style.justifyContent = 'space-between'
  header.style.gap = '8px'
  header.style.marginBottom = '4px'

  const title = document.createElement('strong')
  title.textContent = info.name
  title.style.fontSize = '13px'
  title.style.fontWeight = '600'
  title.style.color = '#1C1917'

  const badge = document.createElement('span')
  badge.textContent = info.categoryText
  badge.style.fontSize = '11px'
  badge.style.fontWeight = '500'
  badge.style.padding = '2px 6px'
  badge.style.borderRadius = '4px'
  badge.style.color = '#FFFFFF'
  badge.style.backgroundColor = info.color
  badge.style.flexShrink = '0'

  header.appendChild(title)
  header.appendChild(badge)
  card.appendChild(header)

  const meta = document.createElement('div')
  meta.style.fontSize = '12px'
  meta.style.color = '#57534E'
  meta.style.marginBottom = '2px'
  meta.textContent = info.costText ? `${info.timeRange} · ${info.costText}` : info.timeRange
  card.appendChild(meta)

  if (info.address) {
    const addr = document.createElement('div')
    addr.style.fontSize = '11px'
    addr.style.color = '#78716C'
    addr.style.lineHeight = '1.5'
    addr.textContent = info.address
    card.appendChild(addr)
  }

  return card
}

function closeAMapInfoWindow(): void {
  try {
    amapInfoWindowRef.value?.close?.()
  } catch {
    // Ignore close errors on torn-down instances
  }
}

function openAMapInfoWindow(poiId: string | null): void {
  const AMap = amapSdkRef.value
  const map = amapInstanceRef.value
  if (!AMap || !map || typeof AMap.InfoWindow !== 'function') {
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
      const infoOpts: Record<string, unknown> = {}
      if (typeof AMap.Pixel === 'function') {
        infoOpts.offset = new AMap.Pixel(0, -18)
      }
      amapInfoWindowRef.value = new AMap.InfoWindow(infoOpts)
    }
    const contentEl = createInfoWindowElement(record.info)
    amapInfoWindowRef.value.setContent?.(contentEl)
    amapInfoWindowRef.value.open?.(map, record.position)
  } catch {
    // Do not crash map interaction if InfoWindow throws in partial SDK environments
  }
}

function syncAMapSelectionVisuals(selectedId: string | null): void {
  for (const record of amapMarkerRecords.values()) {
    const isSelected = selectedId !== null && record.info.poiId === selectedId
    applyMarkerSelectionStyle(record.element, record.info.color, isSelected)
    if (record.info.markerType === 'meal') {
      record.element.style.transform = isSelected ? 'rotate(45deg) scale(1.16)' : 'rotate(45deg)'
    }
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
    const markerOffset =
      typeof AMap.Pixel === 'function' ? new AMap.Pixel(-13, -13) : undefined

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
        day.stops.forEach((stop, idx) => {
          if (!isValidGeoPoint(stop.poi.location)) return
          const order = idx + 1
          const meal = isMealStop(stop)
          const color = meal ? MEAL_COLOR : getDayColor(day.day_index)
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
          const marker = new AMap.Marker(markerOpts)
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
              color,
              markerType: meal ? 'meal' : 'attraction',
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
      const hotelMarkerOpts: Record<string, unknown> = {
        position,
        title: hotel.name,
        content: contentEl,
      }
      if (typeof AMap.Pixel === 'function') {
        hotelMarkerOpts.offset = new AMap.Pixel(-14, -14)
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
          costText:
            hotel.estimated_cost_cny > 0 ? `约 ¥${Math.round(hotel.estimated_cost_cny)}/晚` : '',
          address: hotel.address || hotel.city,
          color: HOTEL_COLOR,
          markerType: 'hotel',
        },
      })

      hotelMarker.on?.('click', () => {
        handleSelectPoi(hotel.poi_id, props.selectedDayIndex)
        syncAMapSelectionVisuals(hotel.poi_id)
      })
      overlays.push(hotelMarker)
    }

    if (overlays.length > 0) {
      map.add(overlays)
      amapOverlaysRef.value = overlays
      map.setFitView?.(overlays)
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

watch([effectiveJsKey, effectiveSecurityJsCode], ([nextKey], [prevKey]) => {
  if (nextKey && nextKey !== prevKey && mapMode.value !== 'amap') {
    void initMapEngine()
  }
})

watch(
  [() => props.itinerary, () => props.selectedDayIndex],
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

watch(
  () => props.selectedPoiId,
  (nextPoiId) => {
    if (mapMode.value === 'amap' && amapInstanceRef.value) {
      syncAMapSelectionVisuals(nextPoiId)
    }
  },
)

onBeforeUnmount(() => {
  clearAMapOverlays()
  amapInfoWindowRef.value = null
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
    class="flex h-full flex-col overflow-hidden rounded-[12px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] shadow-[var(--shadow-subtle)]"
    aria-label="行程全景地图"
  >
    <!-- Header Bar: Quiet Title, Status & Unified Day Filter -->
    <header
      class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] bg-[var(--bg-surface)] px-4 py-3"
    >
      <div class="flex w-full min-w-0 flex-wrap items-center gap-x-3 gap-y-1 sm:w-auto sm:flex-1 sm:min-w-[200px]">
        <h2 class="shrink-0 text-sm font-semibold text-[var(--ink-primary)]">全景路线地图</h2>
        <p
          data-testid="map-fallback-badge"
          class="flex min-w-0 items-center gap-1.5 truncate text-xs text-[var(--ink-muted)]"
          :title="fallbackBadgeText"
        >
          <span
            class="h-1.5 w-1.5 shrink-0 rounded-full"
            :class="mapMode === 'amap' ? 'bg-[var(--accent)]' : 'bg-[var(--semantic-warn)]'"
            aria-hidden="true"
          />
          <span class="truncate">{{ fallbackBadgeText }}</span>
        </p>
      </div>

      <div
        v-if="itinerary && itinerary.days.length > 0"
        class="flex max-w-full flex-wrap items-center gap-1.5"
        role="group"
        aria-label="按天数筛选路线"
      >
        <button
          type="button"
          data-testid="map-day-pill"
          :aria-pressed="selectedDayIndex === 0"
          class="ui-transition ui-press inline-flex h-8 shrink-0 cursor-pointer items-center rounded-[8px] border px-3 text-xs font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          :class="
            selectedDayIndex === 0
              ? 'border-[var(--accent)] bg-[var(--accent)] text-white'
              : 'border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]'
          "
          @click="handleSelectDay(0)"
        >
          全部天数
        </button>

        <button
          v-for="day in itinerary.days"
          :key="day.day_index"
          type="button"
          data-testid="map-day-pill"
          :aria-pressed="selectedDayIndex === day.day_index"
          class="ui-transition ui-press inline-flex h-8 shrink-0 cursor-pointer items-center gap-1.5 rounded-[8px] border px-3 text-xs font-medium tabular-nums focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          :class="
            selectedDayIndex === day.day_index
              ? 'border-[var(--ink-primary)] bg-[var(--ink-primary)] text-white'
              : 'border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]'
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
    <div class="relative min-h-0 flex-1 overflow-hidden bg-[#FAF8F4]">
      <!-- Cartographic Empty State (Moment #1) -->
      <div
        v-if="!hasMapData"
        data-testid="itinerary-map-empty"
        class="relative flex h-full min-h-[200px] w-full flex-col items-center justify-center px-6 py-6 text-center lg:min-h-0"
      >
        <!-- 制图等高线与经纬标尺矢量底图 -->
        <svg
          class="pointer-events-none absolute inset-0 h-full w-full"
          viewBox="0 0 900 420"
          preserveAspectRatio="xMidYMid slice"
          aria-hidden="true"
        >
          <!-- 经纬网格 -->
          <g stroke="#E5E0D5" stroke-width="1" stroke-dasharray="3 5">
            <line x1="150" y1="0" x2="150" y2="420" />
            <line x1="300" y1="0" x2="300" y2="420" />
            <line x1="450" y1="0" x2="450" y2="420" />
            <line x1="600" y1="0" x2="600" y2="420" />
            <line x1="750" y1="0" x2="750" y2="420" />
            <line x1="0" y1="105" x2="900" y2="105" />
            <line x1="0" y1="210" x2="900" y2="210" />
            <line x1="0" y1="315" x2="900" y2="315" />
          </g>

          <!-- 山水地形等高线（左翼） -->
          <g fill="none" stroke="#DCD6C8" stroke-width="1">
            <path d="M-30 340 C 70 290, 120 220, 210 245 C 280 264, 290 365, 220 430" />
            <path d="M-20 290 C 90 230, 150 165, 255 205 C 330 234, 345 360, 275 435" />
            <path d="M-10 230 C 110 160, 195 110, 315 165 C 395 202, 405 340, 335 440" />
          </g>

          <!-- 山水地形等高线（右翼） -->
          <g fill="none" stroke="#DCD6C8" stroke-width="1">
            <path d="M930 70 C 820 115, 760 175, 680 140 C 615 112, 620 25, 695 -20" />
            <path d="M930 130 C 795 185, 725 240, 625 185 C 555 148, 565 30, 645 -25" />
            <path d="M925 200 C 780 255, 700 305, 580 240" />
          </g>

          <!-- 极淡示范虚线航迹（Signature） -->
          <path
            d="M 118 292 Q 252 178, 392 232 T 658 142 T 786 218"
            fill="none"
            stroke="#0F6E66"
            stroke-opacity="0.26"
            stroke-width="1.5"
            stroke-dasharray="5 6"
          />
          <g fill="#FAF8F4" stroke="#0F6E66" stroke-opacity="0.4" stroke-width="1.5">
            <circle cx="118" cy="292" r="4" />
            <circle cx="658" cy="142" r="4" />
            <circle cx="786" cy="218" r="4" />
          </g>
        </svg>

        <!-- 中央径向柔化护底引导块（无硬矩形切痕） -->
        <div
          class="relative z-10 flex max-w-md flex-col items-center gap-2 px-10 py-6"
          style="background: radial-gradient(ellipse at center, rgba(250, 248, 244, 0.98) 42%, rgba(250, 248, 244, 0) 100%);"
        >
          <MapPin class="h-5 w-5 text-[var(--accent)]" :stroke-width="1.5" aria-hidden="true" />
          <p class="text-[15px] font-semibold text-[var(--ink-primary)]">暂无行程坐标数据</p>
          <p class="text-[13px] leading-[1.6] text-[var(--ink-secondary)]">
            在左侧输入旅行需求并确认路线后，将在此呈现真实坐标轨迹、住宿锚点与每日停靠分布。
          </p>
        </div>
      </div>

      <!-- AMap Live Container (Active only when SDK loads cleanly) -->
      <div
        v-show="hasMapData && mapMode === 'amap'"
        ref="amapContainerRef"
        data-testid="amap-live-container"
        class="h-full min-h-[200px] w-full lg:min-h-0"
      />

      <!-- Interactive Coordinate SVG Topology Fallback -->
      <div
        v-if="hasMapData && mapMode !== 'amap'"
        class="relative flex h-full min-h-[200px] w-full flex-col lg:min-h-0"
      >
        <svg
          data-testid="itinerary-svg-map"
          :viewBox="`0 0 ${SVG_WIDTH} ${SVG_HEIGHT}`"
          preserveAspectRatio="xMidYMid meet"
          class="h-full min-h-0 w-full flex-1 bg-[#FAF8F4]"
          role="img"
          aria-label="行程真实坐标 SVG 拓扑地图"
        >
          <defs>
            <filter id="marker-shadow" x="-30%" y="-30%" width="160%" height="160%">
              <feDropShadow dx="0" dy="2" stdDeviation="2" flood-color="#1C1917" flood-opacity="0.16" />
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
              stroke="#E5DFD3"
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
              stroke="#E5DFD3"
              stroke-width="1"
              stroke-dasharray="4 4"
            />
            <text
              :x="SVG_PAD_X / 2"
              :y="SVG_HEIGHT - 12"
              fill="#78716C"
              font-size="10"
              font-family="'IBM Plex Mono', ui-monospace, SFMono-Regular, Menlo, monospace"
            >
              GCJ-02 · {{ projectionBounds.minLng.toFixed(4) }}E –
              {{ projectionBounds.maxLng.toFixed(4) }}E /
              {{ projectionBounds.minLat.toFixed(4) }}N –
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
              stroke-opacity="0.88"
              fill="none"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
          </g>

          <!-- Hotel Anchor Marker -->
          <g
            v-if="hotelProjected"
            role="button"
            tabindex="0"
            data-testid="map-hotel-marker"
            :data-poi-id="hotelProjected.hotel.poi_id"
            :aria-label="`酒店锚点：${hotelProjected.hotel.name}`"
            :aria-pressed="hotelProjected.isSelected"
            class="cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent)]"
            @click="handleSelectPoi(hotelProjected.hotel.poi_id, selectedDayIndex)"
            @keydown.enter.prevent="handleSelectPoi(hotelProjected.hotel.poi_id, selectedDayIndex)"
            @keydown.space.prevent="handleSelectPoi(hotelProjected.hotel.poi_id, selectedDayIndex)"
          >
            <circle
              v-if="hotelProjected.isSelected"
              :cx="hotelProjected.x"
              :cy="hotelProjected.y"
              r="20"
              :fill="HOTEL_COLOR"
              fill-opacity="0.16"
              :stroke="HOTEL_COLOR"
              stroke-width="1.5"
            />
            <rect
              :x="hotelProjected.x - 13"
              :y="hotelProjected.y - 13"
              width="26"
              height="26"
              rx="6"
              :fill="HOTEL_COLOR"
              stroke="#FFFFFF"
              stroke-width="2"
              filter="url(#marker-shadow)"
            />
            <text
              :x="hotelProjected.x"
              :y="hotelProjected.y + 4"
              text-anchor="middle"
              fill="#FFFFFF"
              font-size="12"
              font-weight="600"
            >
              H
            </text>
            <text
              :x="hotelProjected.x"
              :y="hotelProjected.y + 27"
              text-anchor="middle"
              fill="#1C1917"
              font-size="11"
              font-weight="600"
              stroke="#FAF8F4"
              stroke-width="3.5"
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
            class="cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent)]"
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
              fill-opacity="0.18"
              :stroke="marker.color"
              stroke-width="1.5"
            />

            <!-- Dining Marker: Amber Diamond -->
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
              stroke-width="2"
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
              stroke-width="2"
              filter="url(#marker-shadow)"
            />

            <text
              :x="marker.x"
              :y="marker.y + 4"
              text-anchor="middle"
              fill="#FFFFFF"
              font-size="11"
              font-weight="600"
            >
              {{ marker.order }}
            </text>

            <text
              :x="marker.x"
              :y="marker.y - 17"
              text-anchor="middle"
              fill="#1C1917"
              font-size="11"
              font-weight="600"
              stroke="#FAF8F4"
              stroke-width="3.5"
              paint-order="stroke"
            >
              {{ marker.stop.poi.name }}
            </text>
          </g>
        </svg>
      </div>
    </div>

    <!-- Selected POI Info Banner -->
    <div
      v-if="hasMapData && selectedPoiDetails"
      data-testid="map-selected-detail"
      class="mx-3 my-2 flex shrink-0 items-center justify-between gap-3 rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-3 py-2 text-xs"
    >
      <div class="flex min-w-0 items-center gap-2">
        <span
          class="h-2.5 w-2.5 shrink-0 rounded-full"
          :style="{ backgroundColor: selectedPoiDetails.color }"
          aria-hidden="true"
        />
        <span class="truncate font-semibold text-[var(--ink-primary)]">
          {{ selectedPoiDetails.name }}
        </span>
        <span
          class="shrink-0 rounded-[4px] bg-[var(--bg-raised)] px-1.5 py-0.5 text-xs text-[var(--ink-secondary)]"
        >
          {{ selectedPoiDetails.subtitle }}
        </span>
      </div>

      <div class="font-mono-num flex shrink-0 items-center gap-3 text-[var(--ink-secondary)] tabular-nums">
        <span>{{ selectedPoiDetails.timeRange }}</span>
        <span class="max-w-[160px] truncate font-sans text-[var(--ink-muted)]">
          {{ selectedPoiDetails.address }}
        </span>
        <a
          v-if="selectedPoiDetails.amapUrl"
          :href="selectedPoiDetails.amapUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="ui-transition inline-flex items-center gap-1 rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 py-0.5 font-sans text-xs font-medium text-[var(--accent)] hover:border-[var(--accent-border)] hover:bg-[var(--accent-soft)]"
        >
          <ExternalLink class="h-3 w-3" :stroke-width="1.5" aria-hidden="true" />
          <span>高德详情</span>
        </a>
        <a
          v-if="selectedPoiDetails.bookingUrl"
          :href="selectedPoiDetails.bookingUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="ui-transition inline-flex items-center gap-1 rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 py-0.5 font-sans text-xs font-medium text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
        >
          <ExternalLink class="h-3 w-3" :stroke-width="1.5" aria-hidden="true" />
          <span>携程查价</span>
        </a>
      </div>
    </div>

    <!-- Bottom Legend: Geometric Cartographic Symbols -->
    <footer
      v-if="hasMapData"
      class="flex shrink-0 flex-wrap items-center justify-between gap-x-4 gap-y-1 border-t border-[var(--border-hairline)] bg-[var(--bg-surface)] px-4 py-2 text-xs text-[var(--ink-muted)]"
    >
      <div class="flex flex-wrap items-center gap-x-4 gap-y-1">
        <span class="inline-flex items-center gap-1.5">
          <span class="h-2.5 w-2.5 rounded-full bg-[var(--accent)]" aria-hidden="true" />
          <span>景点圆标（按天着色）</span>
        </span>
        <span class="inline-flex items-center gap-1.5">
          <span
            class="h-2 w-2 rotate-45 rounded-[2px]"
            :style="{ backgroundColor: MEAL_COLOR }"
            aria-hidden="true"
          />
          <span>餐饮菱标</span>
        </span>
        <span class="inline-flex items-center gap-1.5">
          <span
            class="h-2.5 w-2.5 rounded-[3px]"
            :style="{ backgroundColor: HOTEL_COLOR }"
            aria-hidden="true"
          />
          <span>锚定酒店</span>
        </span>
      </div>

      <div v-if="itinerary && itinerary.days.length > 0" class="flex shrink-0 items-center gap-3">
        <span
          v-for="day in itinerary.days"
          :key="`legend-day-${day.day_index}`"
          class="font-mono-num inline-flex items-center gap-1.5 tabular-nums text-[var(--ink-secondary)]"
        >
          <span
            class="h-2 w-2 rounded-full"
            :style="{ backgroundColor: getDayColor(day.day_index) }"
            aria-hidden="true"
          />
          <span>D{{ day.day_index }}</span>
        </span>
      </div>
    </footer>
  </section>
</template>
