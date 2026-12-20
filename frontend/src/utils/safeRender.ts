import type { GroundedPOI, PriceSource } from '../types/api'

export type SafeMdSegment =
  | { type: 'text'; text: string }
  | { type: 'bold'; text: string; children?: SafeMdSegment[] }
  | { type: 'italic'; text: string }
  | { type: 'code'; text: string }
  | { type: 'link'; text: string; href: string }

export type SafeMdLineKind =
  | 'h1'
  | 'h2'
  | 'h3'
  | 'h4'
  | 'h5'
  | 'h6'
  | 'blockquote'
  | 'hr'
  | 'table'
  | 'bullet'
  | 'ordered'
  | 'paragraph'
  | 'blank'

export interface SafeMdLine {
  kind: SafeMdLineKind
  marker?: string
  segments: SafeMdSegment[]
  tableHeaders?: SafeMdSegment[][]
  tableRows?: SafeMdSegment[][][]
}

const INLINE_TOKEN_RE =
  /(`[^`\n]+`|\*\*(?:(?!\*\*).)+\*\*|\[[^\]]+\]\([^()\s]+(?:\([^()\s]*\)[^()\s]*)*\)|\*[^\s*](?:[^*\n]*[^\s*])?\*)/g
const CODE_RE = /^`([^`\n]+)`$/
const BOLD_RE = /^\*\*((?:(?!\*\*).)+)\*\*$/
const ITALIC_RE = /^\*([^\s*](?:[^*\n]*[^\s*])?)\*$/
const LINK_RE = /^\[([^\]]+)\]\(([^()\s]+(?:\([^()\s]*\)[^()\s]*)*)\)$/
const ORDERED_LIST_RE = /^(\d+\.)\s+(.*)$/
const HR_RE = /^(?:-{3,}|\*{3,}|_{3,})$/
const TABLE_SEPARATOR_RE = /^\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?$/

/**
 * 校验外部链接 URL，仅放行 http: / https: 协议，阻断 javascript:/data:/vbscript:/file: 等 XSS 协议。
 */
export function sanitizeExternalUrl(url: string): string | null {
  const trimmed = url.trim()
  if (!trimmed || trimmed.startsWith('//')) {
    return null
  }
  try {
    const parsed = new URL(trimmed)
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return null
    }
    return trimmed
  } catch {
    return null
  }
}

function pushTextSegment(segments: SafeMdSegment[], text: string): void {
  if (!text) return
  const last = segments[segments.length - 1]
  if (last && last.type === 'text') {
    last.text += text
    return
  }
  segments.push({ type: 'text', text })
}

function flattenSegmentsText(segments: SafeMdSegment[]): string {
  return segments
    .map((seg) => (seg.type === 'bold' && seg.children ? flattenSegmentsText(seg.children) : seg.text))
    .join('')
}

function parseInlineSegments(content: string, depth = 0): SafeMdSegment[] {
  const segments: SafeMdSegment[] = []
  let lastIndex = 0

  for (const match of content.matchAll(INLINE_TOKEN_RE)) {
    const idx = match.index ?? 0
    if (idx > lastIndex) {
      pushTextSegment(segments, content.slice(lastIndex, idx))
    }

    const token = match[0]
    const codeMatch = CODE_RE.exec(token)
    if (codeMatch) {
      segments.push({ type: 'code', text: codeMatch[1] })
    } else {
      const boldMatch = BOLD_RE.exec(token)
      if (boldMatch) {
        const inner = boldMatch[1]
        if (depth < 2 && (inner.includes('](') || inner.includes('`'))) {
          const children = parseInlineSegments(inner, depth + 1)
          segments.push({
            type: 'bold',
            text: flattenSegmentsText(children),
            children,
          })
        } else {
          segments.push({ type: 'bold', text: inner })
        }
      } else {
        const linkMatch = LINK_RE.exec(token)
        if (linkMatch) {
          const label = linkMatch[1]
          const safeHref = sanitizeExternalUrl(linkMatch[2])
          if (safeHref) {
            segments.push({ type: 'link', text: label, href: safeHref })
          } else {
            pushTextSegment(segments, label)
          }
        } else {
          const italicMatch = ITALIC_RE.exec(token)
          if (italicMatch) {
            segments.push({ type: 'italic', text: italicMatch[1] })
          } else {
            pushTextSegment(segments, token)
          }
        }
      }
    }

    lastIndex = idx + token.length
  }

  if (lastIndex < content.length) {
    pushTextSegment(segments, content.slice(lastIndex))
  }

  return segments
}

function splitTableCells(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '')
  return trimmed.split('|').map((cell) => cell.trim())
}

function isLikelyTableHeader(headerLine: string, separatorLine: string | undefined): boolean {
  if (!separatorLine) return false
  const hTrim = headerLine.trim()
  const sTrim = separatorLine.trim()
  if (!hTrim.includes('|')) return false
  return TABLE_SEPARATOR_RE.test(sTrim)
}

/**
 * 将 Markdown 文本拆分为结构化纯数据块与行内片段，供 Vue 模板/VNode 安全渲染（严禁 v-html）。
 */
export function parseSafeMarkdownLines(markdown: string): SafeMdLine[] {
  if (!markdown) {
    return []
  }

  const rawLines = markdown.split(/\r?\n/)
  const result: SafeMdLine[] = []
  let i = 0

  while (i < rawLines.length) {
    const trimmed = rawLines[i].trim()
    if (!trimmed) {
      result.push({ kind: 'blank', segments: [] })
      i += 1
      continue
    }

    if (isLikelyTableHeader(trimmed, rawLines[i + 1])) {
      const headerCells = splitTableCells(trimmed)
      const tableHeaders = headerCells.map((cell) => parseInlineSegments(cell))
      const colCount = headerCells.length
      const tableRows: SafeMdSegment[][][] = []
      i += 2
      while (i < rawLines.length) {
        const rowTrim = rawLines[i].trim()
        if (!rowTrim || !rowTrim.includes('|')) {
          break
        }
        const cells = splitTableCells(rowTrim)
        const normalizedCells: SafeMdSegment[][] = []
        for (let c = 0; c < colCount; c += 1) {
          normalizedCells.push(parseInlineSegments(cells[c] ?? ''))
        }
        tableRows.push(normalizedCells)
        i += 1
      }
      result.push({
        kind: 'table',
        segments: [],
        tableHeaders,
        tableRows,
      })
      continue
    }

    if (HR_RE.test(trimmed)) {
      result.push({ kind: 'hr', segments: [] })
      i += 1
      continue
    }
    if (trimmed.startsWith('###### ')) {
      result.push({ kind: 'h6', segments: parseInlineSegments(trimmed.slice(7)) })
      i += 1
      continue
    }
    if (trimmed.startsWith('##### ')) {
      result.push({ kind: 'h5', segments: parseInlineSegments(trimmed.slice(6)) })
      i += 1
      continue
    }
    if (trimmed.startsWith('#### ')) {
      result.push({ kind: 'h4', segments: parseInlineSegments(trimmed.slice(5)) })
      i += 1
      continue
    }
    if (trimmed.startsWith('### ')) {
      result.push({ kind: 'h3', segments: parseInlineSegments(trimmed.slice(4)) })
      i += 1
      continue
    }
    if (trimmed.startsWith('## ')) {
      result.push({ kind: 'h2', segments: parseInlineSegments(trimmed.slice(3)) })
      i += 1
      continue
    }
    if (trimmed.startsWith('# ')) {
      result.push({ kind: 'h1', segments: parseInlineSegments(trimmed.slice(2)) })
      i += 1
      continue
    }
    if (trimmed.startsWith('>')) {
      const quoteContent = trimmed.replace(/^>\s?/, '')
      result.push({ kind: 'blockquote', segments: parseInlineSegments(quoteContent) })
      i += 1
      continue
    }
    if (trimmed.startsWith('- ') || trimmed.startsWith('* ')) {
      result.push({ kind: 'bullet', segments: parseInlineSegments(trimmed.slice(2)) })
      i += 1
      continue
    }
    const orderedMatch = ORDERED_LIST_RE.exec(trimmed)
    if (orderedMatch) {
      result.push({
        kind: 'ordered',
        marker: orderedMatch[1],
        segments: parseInlineSegments(orderedMatch[2]),
      })
      i += 1
      continue
    }
    result.push({ kind: 'paragraph', segments: parseInlineSegments(trimmed) })
    i += 1
  }

  return result
}

export interface HotelLinks {
  amapUrl: string | null
  bookingUrl: string | null
}

export interface ResolveHotelLinksOptions {
  checkIn?: string
  checkOut?: string
}

const CTRIP_CITY_IDS: Record<string, number> = {
  北京: 1,
  上海: 2,
  天津: 3,
  重庆: 4,
  哈尔滨: 5,
  大连: 6,
  青岛: 7,
  西安: 10,
  敦煌: 11,
  南京: 12,
  无锡: 13,
  苏州: 14,
  扬州: 15,
  镇江: 16,
  杭州: 17,
  舟山: 19,
  绍兴: 22,
  黄山: 23,
  厦门: 25,
  张家界: 27,
  成都: 28,
  深圳: 30,
  珠海: 31,
  广州: 32,
  桂林: 33,
  昆明: 34,
  西双版纳: 35,
  大理: 36,
  丽江: 37,
  贵阳: 38,
  乌鲁木齐: 39,
  拉萨: 41,
  海口: 42,
  三亚: 43,
  香港: 58,
  澳门: 59,
  银川: 99,
  兰州: 100,
  呼和浩特: 103,
  太原: 105,
  西宁: 124,
  大同: 136,
  济南: 144,
  长春: 158,
  吉林: 159,
  威海: 179,
  北海: 189,
  长沙: 206,
  常州: 213,
  潮州: 215,
  东莞: 223,
  佛山: 251,
  福州: 258,
  合肥: 278,
  惠州: 299,
  金华: 308,
  洛阳: 350,
  开封: 351,
  宁波: 375,
  南昌: 376,
  南宁: 380,
  泉州: 406,
  汕头: 447,
  沈阳: 451,
  武汉: 477,
  温州: 491,
  延吉: 523,
  烟台: 533,
  义乌: 536,
  郑州: 559,
  嘉兴: 571,
  台州: 578,
  台北: 617,
  香格里拉: 648,
  阳朔: 702,
}

const AUTONOMOUS_PREFECTURE_ALIASES: Record<string, string> = {
  大理白族自治州: '大理',
  西双版纳傣族自治州: '西双版纳',
  迪庆藏族自治州: '香格里拉',
  延边朝鲜族自治州: '延吉',
  湘西土家族苗族自治州: '凤凰',
  阿坝藏族羌族自治州: '九寨沟',
}

function normalizeCtripCityKey(city: string): string {
  const clean = (city || '').trim()
  if (AUTONOMOUS_PREFECTURE_ALIASES[clean]) {
    return AUTONOMOUS_PREFECTURE_ALIASES[clean]
  }
  for (const suffix of ['特别行政区', '自治州', '地区', '市']) {
    if (clean.length > suffix.length && clean.endsWith(suffix)) {
      const trimmed = clean.slice(0, -suffix.length)
      return AUTONOMOUS_PREFECTURE_ALIASES[trimmed] ?? trimmed
    }
  }
  return clean
}

export function buildCtripHotelUrl(
  city: string,
  name: string,
  options?: ResolveHotelLinksOptions,
): string | null {
  const cleanName = (name || '').trim()
  if (!cleanName) return null
  const cleanCity = normalizeCtripCityKey(city)
  const params = new URLSearchParams()
  params.set('countryId', '1')
  const cityId = CTRIP_CITY_IDS[cleanCity]
  let searchWord = cleanName
  if (cityId !== undefined) {
    const cityIdStr = String(cityId)
    params.set('cityId', cityIdStr)
    params.set('optionId', cityIdStr)
    params.set('cityName', cleanCity)
    params.set('destName', cleanCity)
  } else if (cleanCity) {
    params.set('cityName', cleanCity)
    params.set('destName', cleanCity)
    if (!cleanName.includes(cleanCity)) {
      searchWord = `${cleanCity} ${cleanName}`
    }
  }
  params.set('searchWord', searchWord)
  params.set('searchType', 'CT')
  const checkIn = options?.checkIn?.trim()
  const checkOut = options?.checkOut?.trim()
  if (checkIn && /^\d{4}-\d{2}-\d{2}$/.test(checkIn)) {
    params.set('checkin', checkIn)
  }
  if (checkOut && /^\d{4}-\d{2}-\d{2}$/.test(checkOut)) {
    params.set('checkout', checkOut)
  }
  params.set('crn', '1')
  params.set('curr', 'CNY')
  params.set('locale', 'zh-CN')
  params.set('directSearch', '1')
  params.set('old', '1')
  return sanitizeExternalUrl(`https://hotels.ctrip.com/hotels/list?${params.toString()}`)
}

function upgradeCtripUrlIfNeeded(
  providedBooking: string | null,
  city: string,
  name: string,
  options?: ResolveHotelLinksOptions,
): string | null {
  const built = buildCtripHotelUrl(city, name, options)
  if (!providedBooking) return built
  try {
    const parsed = new URL(providedBooking)
    if (parsed.hostname.endsWith('ctrip.com') && parsed.pathname.includes('/hotels/list')) {
      const cleanCity = normalizeCtripCityKey(city)
      const expectedCityId = CTRIP_CITY_IDS[cleanCity]
      const missingSearchWord = !parsed.searchParams.get('searchWord')
      const missingDirectOrOld =
        parsed.searchParams.get('directSearch') !== '1' ||
        parsed.searchParams.get('old') !== '1'
      const missingMappedCityId =
        expectedCityId !== undefined && !parsed.searchParams.get('cityId')
      const needsDates =
        Boolean(options?.checkIn || options?.checkOut) &&
        !parsed.searchParams.has('checkin') &&
        !parsed.searchParams.has('checkout')
      if (missingSearchWord || missingDirectOrOld || missingMappedCityId || needsDates) {
        return built ?? providedBooking
      }
    }
  } catch {
    return built ?? providedBooking
  }
  return providedBooking
}

/**
 * 统一解析酒店的高德地图详情/检索外链与携程实时查价搜索外链，全部通过 sanitizeExternalUrl 协议校验。
 */
export function resolveHotelLinks(
  hotel: Pick<GroundedPOI, 'poi_id' | 'name' | 'city' | 'source' | 'detail_url' | 'booking_url'>,
  options?: ResolveHotelLinksOptions,
): HotelLinks {
  const cleanName = (hotel.name || '').trim()
  const cleanCity = (hotel.city || '').trim().replace(/市$/, '')
  const query = `${cleanCity} ${cleanName}`.trim()

  const providedDetail = hotel.detail_url ? sanitizeExternalUrl(hotel.detail_url) : null
  const providedBooking = hotel.booking_url ? sanitizeExternalUrl(hotel.booking_url) : null

  let fallbackDetail: string | null = null
  const cleanId = (hotel.poi_id || '').trim()
  if (hotel.source === 'amap_mcp' && cleanId && !cleanId.startsWith('mock_')) {
    fallbackDetail = sanitizeExternalUrl(`https://ditu.amap.com/place/${encodeURIComponent(cleanId)}`)
  } else if (query) {
    fallbackDetail = sanitizeExternalUrl(
      `https://ditu.amap.com/search?query=${encodeURIComponent(query)}`,
    )
  }

  return {
    amapUrl: providedDetail ?? fallbackDetail,
    bookingUrl: upgradeCtripUrlIfNeeded(providedBooking, cleanCity, cleanName, options),
  }
}

export function getPriceSourceShortLabel(source: PriceSource): string {
  if (source === 'ctrip_reference') return '携程参考'
  if (source === 'amap_verified') return '高德核验'
  if (source === 'llm_estimated') return '智能估算'
  return '参考区间(非实时)'
}

export interface HotelPriceDisplay {
  priceText: string
  sourceLabel: string
  isEstimatedRange: boolean
}

/**
 * 将酒店房价与置信来源格式化为诚实展示文本，携程参考价优先，其次高德核验与档位估算区间。
 */
export function formatHotelPrice(
  hotel: Pick<GroundedPOI, 'estimated_cost_cny' | 'price_source' | 'price_confidence'>,
): HotelPriceDisplay {
  const cost = Number(hotel.estimated_cost_cny || 0)
  if (!Number.isFinite(cost) || cost <= 0) {
    return {
      priceText: '待查实时价',
      sourceLabel: '暂未报价',
      isEstimatedRange: false,
    }
  }
  if (hotel.price_source === 'ctrip_reference') {
    return {
      priceText: `¥${Math.round(cost)}/晚`,
      sourceLabel: '携程参考',
      isEstimatedRange: false,
    }
  }
  if (hotel.price_source === 'amap_verified') {
    return {
      priceText: `¥${Math.round(cost)}/晚`,
      sourceLabel: '高德核验',
      isEstimatedRange: false,
    }
  }
  if (hotel.price_source === 'llm_estimated') {
    return {
      priceText: `约 ¥${Math.round(cost)}/晚`,
      sourceLabel: '智能估算',
      isEstimatedRange: false,
    }
  }
  const low = Math.max(60, Math.round((cost * 0.8) / 10) * 10)
  const high = Math.max(low + 40, Math.round((cost * 1.25) / 10) * 10)
  return {
    priceText: `参考 ¥${low}-${high}/晚`,
    sourceLabel: '参考区间(非实时)',
    isEstimatedRange: true,
  }
}

export type SourcePlatform = 'xiaohongshu' | 'douyin' | 'web'

export interface SourcePlatformMeta {
  platform: SourcePlatform
  label: string
  badgeClass: string
}

export function detectSourcePlatform(src: {
  url?: string
  title?: string
  platform?: string
}): SourcePlatformMeta {
  const rawPlatform = (src.platform || '').trim().toLowerCase()
  const rawUrl = (src.url || '').trim().toLowerCase()
  const rawTitle = (src.title || '').trim()

  if (
    rawPlatform === 'xiaohongshu' ||
    rawUrl.includes('xiaohongshu.com') ||
    rawUrl.includes('xhslink.com') ||
    rawTitle.includes('小红书')
  ) {
    return {
      platform: 'xiaohongshu',
      label: '小红书',
      badgeClass: 'border-[#E7C6CC] bg-[#FCF4F5] text-[#9F1239]',
    }
  }
  if (
    rawPlatform === 'douyin' ||
    rawUrl.includes('douyin.com') ||
    rawUrl.includes('iesdouyin.com') ||
    rawTitle.includes('抖音')
  ) {
    return {
      platform: 'douyin',
      label: '抖音',
      badgeClass: 'border-[var(--border-strong)] bg-[var(--bg-raised)] text-[var(--ink-primary)]',
    }
  }
  return {
    platform: 'web',
    label: '联网攻略',
    badgeClass: 'border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)]',
  }
}
