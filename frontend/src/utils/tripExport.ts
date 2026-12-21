import type {
  DayPlan,
  GroundedPOI,
  ItineraryVisualDiff,
  TransportMode,
  TripItinerary,
} from '../types/api'

function escapeIcsText(value: string): string {
  return value
    .replace(/\\/g, '\\\\')
    .replace(/;/g, '\\;')
    .replace(/,/g, '\\,')
    .replace(/\r?\n/g, '\\n')
}

function pad2(n: number): string {
  return String(Math.floor(Math.max(0, n))).padStart(2, '0')
}

function resolveDayDate(startDate: string, day: DayPlan): Date | null {
  const raw = day.date || startDate
  if (!raw) return null
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw.trim())
  if (!match) return null
  const d = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
  if (Number.isNaN(d.getTime())) return null
  if (!day.date && day.day_index > 1) {
    d.setDate(d.getDate() + (day.day_index - 1))
  }
  return d
}

function formatIcsLocalDateTime(baseDate: Date, totalMinutes: number): string {
  const clamped = Math.max(0, Math.min(1440, Math.round(totalMinutes)))
  const d = new Date(baseDate.getFullYear(), baseDate.getMonth(), baseDate.getDate())
  const hours = Math.floor(clamped / 60)
  const mins = clamped % 60
  if (hours >= 24) {
    d.setDate(d.getDate() + 1)
    return `${d.getFullYear()}${pad2(d.getMonth() + 1)}${pad2(d.getDate())}T000000`
  }
  return `${d.getFullYear()}${pad2(d.getMonth() + 1)}${pad2(d.getDate())}T${pad2(hours)}${pad2(mins)}00`
}

function formatIcsStamp(now = new Date()): string {
  return `${now.getUTCFullYear()}${pad2(now.getUTCMonth() + 1)}${pad2(now.getUTCDate())}T${pad2(now.getUTCHours())}${pad2(now.getUTCMinutes())}${pad2(now.getUTCSeconds())}Z`
}

/**
 * 生成 RFC 5545 标准 .ics 手机日历文件内容（CRLF 换行）。
 */
export function buildItineraryIcs(itinerary: TripItinerary, now = new Date()): string {
  const lines: string[] = [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    'PRODID:-//TripAgent//Travel Journal//CN',
    'CALSCALE:GREGORIAN',
    'METHOD:PUBLISH',
    `X-WR-CALNAME:${escapeIcsText(`${itinerary.request.destination}${itinerary.request.days}日行程`)}`,
    'X-WR-TIMEZONE:Asia/Shanghai',
  ]
  const dtStamp = formatIcsStamp(now)
  const dest = itinerary.request.destination || 'trip'

  for (const day of itinerary.days) {
    const baseDate = resolveDayDate(itinerary.request.start_date, day)
    if (!baseDate) continue
    day.stops.forEach((stop, idx) => {
      const startStr = formatIcsLocalDateTime(baseDate, stop.arrival_minute)
      const endMinute = Math.max(stop.arrival_minute + 15, stop.departure_minute)
      const endStr = formatIcsLocalDateTime(baseDate, endMinute)
      const mealPrefix =
        stop.meal_slot === 'lunch' ? '[午餐] ' : stop.meal_slot === 'dinner' ? '[晚餐] ' : ''
      const summary = `${mealPrefix}${stop.poi.name}`
      const location = stop.poi.address
        ? `${stop.poi.city ? `${stop.poi.city} ` : ''}${stop.poi.address}`
        : stop.poi.city || dest
      const descParts: string[] = [`第 ${day.day_index} 天 · ${day.theme || dest}`]
      if (stop.poi.estimated_cost_cny > 0) {
        descParts.push(`预计费用：¥${Math.round(stop.poi.estimated_cost_cny)}`)
      }
      if (stop.notes) {
        descParts.push(`备注：${stop.notes}`)
      }
      if (stop.poi.detail_url) {
        descParts.push(`高德详情：${stop.poi.detail_url}`)
      }
      const uid = `${dest}-d${day.day_index}-s${idx}-${stop.poi.poi_id}@trip-agent`
        .replace(/[^a-zA-Z0-9._@\-]/g, '_')
        .slice(0, 120)

      lines.push(
        'BEGIN:VEVENT',
        `UID:${uid}`,
        `DTSTAMP:${dtStamp}`,
        `DTSTART;TZID=Asia/Shanghai:${startStr}`,
        `DTEND;TZID=Asia/Shanghai:${endStr}`,
        `SUMMARY:${escapeIcsText(summary)}`,
        `LOCATION:${escapeIcsText(location)}`,
        `DESCRIPTION:${escapeIcsText(descParts.join('\n'))}`,
        'END:VEVENT',
      )
    })
  }

  lines.push('END:VCALENDAR', '')
  return lines.join('\r\n')
}

const CITY_SLUG_MAP: Record<string, string> = {
  北京: 'beijing',
  上海: 'shanghai',
  杭州: 'hangzhou',
  成都: 'chengdu',
  西安: 'xian',
  厦门: 'xiamen',
  广州: 'guangzhou',
  深圳: 'shenzhen',
  南京: 'nanjing',
  苏州: 'suzhou',
  重庆: 'chongqing',
  武汉: 'wuhan',
  长沙: 'changsha',
  青岛: 'qingdao',
  三亚: 'sanya',
  大理: 'dali',
  丽江: 'lijiang',
  桂林: 'guilin',
  昆明: 'kunming',
  哈尔滨: 'harbin',
  沈阳: 'shenyang',
  大连: 'dalian',
  天津: 'tianjin',
  济南: 'jinan',
  郑州: 'zhengzhou',
  合肥: 'hefei',
  福州: 'fuzhou',
  泉州: 'quanzhou',
  宁波: 'ningbo',
  绍兴: 'shaoxing',
  嘉兴: 'jiaxing',
  扬州: 'yangzhou',
  无锡: 'wuxi',
  常州: 'changzhou',
  珠海: 'zhuhai',
  佛山: 'foshan',
  海口: 'haikou',
  拉萨: 'lhasa',
  乌鲁木齐: 'urumqi',
  敦煌: 'dunhuang',
  张家界: 'zhangjiajie',
  黄山: 'huangshan',
  洛阳: 'luoyang',
  开封: 'kaifeng',
  大同: 'datong',
  太原: 'taiyuan',
  呼和浩特: 'hohhot',
  银川: 'yinchuan',
  兰州: 'lanzhou',
  西宁: 'xining',
  贵阳: 'guiyang',
  南宁: 'nanning',
  南昌: 'nanchang',
  长春: 'changchun',
}

export function buildIcsFilename(itinerary: TripItinerary): string {
  const rawDest = (itinerary.request.destination || '').trim().replace(/市$/, '')
  const mappedSlug = CITY_SLUG_MAP[rawDest]
  const asciiSlug = rawDest
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
  const slug = mappedSlug || asciiSlug || 'itinerary'
  const rawDate = (itinerary.request.start_date || 'itinerary').replace(/[^0-9a-zA-Z_-]/g, '')
  const safeDate = rawDate || 'itinerary'
  return `trip-${slug}-${safeDate}.ics`
}

export function downloadItineraryIcs(itinerary: TripItinerary): void {
  const ics = buildItineraryIcs(itinerary)
  const blob = new Blob([ics], { type: 'text/calendar;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = buildIcsFilename(itinerary)
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/**
 * 构建单站点高德 URI 一键导航/查看链接。
 */
export function buildAmapNavigationUrl(poi: GroundedPOI): string {
  const lng = poi.location?.lng
  const lat = poi.location?.lat
  const params = new URLSearchParams({
    position: `${lng},${lat}`,
    name: poi.name || '目的地',
    src: 'trip_agent',
    coordinate: 'gaode',
    callnative: '1',
  })
  return `https://uri.amap.com/marker?${params.toString()}`
}

/**
 * 构建站间高德 URI 路线导航链接。
 */
export function buildAmapRouteUrl(
  fromPoi: GroundedPOI,
  toPoi: GroundedPOI,
  mode: TransportMode = 'transit',
): string {
  const amapMode = mode === 'driving' ? 'car' : mode === 'walking' ? 'walk' : 'bus'
  const params = new URLSearchParams({
    from: `${fromPoi.location.lng},${fromPoi.location.lat},${fromPoi.name || '起点'}`,
    to: `${toPoi.location.lng},${toPoi.location.lat},${toPoi.name || '终点'}`,
    mode: amapMode,
    src: 'trip_agent',
    callnative: '1',
  })
  return `https://uri.amap.com/navigation?${params.toString()}`
}

/**
 * 对比调整前后的行程快照，产出可视化 Diff 摘要与需高亮站点 ID。
 */
export function computeItineraryDiff(
  before: TripItinerary,
  after: TripItinerary,
  customSummary?: string,
): ItineraryVisualDiff {
  const changedDays: number[] = []
  const unchangedDays: number[] = []
  const changedPoiIds = new Set<string>()
  const addedNames: string[] = []
  const removedNames: string[] = []

  const beforeByDay = new Map<number, DayPlan>(before.days.map((d) => [d.day_index, d]))
  const afterByDay = new Map<number, DayPlan>(after.days.map((d) => [d.day_index, d]))
  const allDayIndices = Array.from(
    new Set([...beforeByDay.keys(), ...afterByDay.keys()]),
  ).sort((a, b) => a - b)

  for (const dayIdx of allDayIndices) {
    const prevDay = beforeByDay.get(dayIdx)
    const nextDay = afterByDay.get(dayIdx)
    const prevIds = (prevDay?.stops ?? []).map((s) => s.poi.poi_id)
    const nextIds = (nextDay?.stops ?? []).map((s) => s.poi.poi_id)
    const prevSet = new Set(prevIds)
    const nextSet = new Set(nextIds)

    const orderChanged =
      prevIds.length !== nextIds.length || prevIds.some((id, i) => id !== nextIds[i])
    if (!orderChanged) {
      unchangedDays.push(dayIdx)
      continue
    }

    changedDays.push(dayIdx)
    for (const stop of nextDay?.stops ?? []) {
      const idxInNext = nextIds.indexOf(stop.poi.poi_id)
      if (!prevSet.has(stop.poi.poi_id)) {
        changedPoiIds.add(stop.poi.poi_id)
        addedNames.push(stop.poi.name)
      } else if (prevIds[idxInNext] !== stop.poi.poi_id) {
        changedPoiIds.add(stop.poi.poi_id)
      }
    }
    for (const stop of prevDay?.stops ?? []) {
      if (!nextSet.has(stop.poi.poi_id)) {
        removedNames.push(stop.poi.name)
      }
    }
  }

  let summary = customSummary?.trim() || ''
  if (!summary) {
    if (changedDays.length === 0) {
      summary = '行程站点顺序与内容未发生变化'
    } else {
      const parts: string[] = [`已更新 ${changedDays.map((d) => `Day ${d}`).join(' / ')}`]
      const detailBits: string[] = []
      if (addedNames.length > 0) {
        detailBits.push(`加入「${addedNames.slice(0, 2).join('、')}」`)
      }
      if (removedNames.length > 0) {
        detailBits.push(`移出「${removedNames.slice(0, 2).join('、')}」`)
      }
      if (detailBits.length > 0) {
        parts[0] = `${parts[0]}：${detailBits.join('，')}`
      }
      if (unchangedDays.length > 0) {
        parts.push(`${unchangedDays.map((d) => `Day ${d}`).join(' / ')} 未改动`)
      }
      summary = parts.join('，')
    }
  }

  return {
    summary,
    changedDays,
    unchangedDays,
    changedPoiIds: Array.from(changedPoiIds),
    removedNames,
  }
}
