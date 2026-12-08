import type { GroundedPOI, PriceSource } from '../types/api'

export type SafeMdSegment =
  | { type: 'text'; text: string }
  | { type: 'bold'; text: string }
  | { type: 'link'; text: string; href: string }

export type SafeMdLineKind =
  | 'h1'
  | 'h2'
  | 'h3'
  | 'bullet'
  | 'ordered'
  | 'paragraph'
  | 'blank'

export interface SafeMdLine {
  kind: SafeMdLineKind
  marker?: string
  segments: SafeMdSegment[]
}

const INLINE_TOKEN_RE = /(\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\))/g
const BOLD_RE = /^\*\*([^*]+)\*\*$/
const LINK_RE = /^\[([^\]]+)\]\(([^)]+)\)$/
const ORDERED_LIST_RE = /^(\d+\.)\s+(.*)$/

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

function parseInlineSegments(content: string): SafeMdSegment[] {
  const segments: SafeMdSegment[] = []
  let lastIndex = 0

  for (const match of content.matchAll(INLINE_TOKEN_RE)) {
    const idx = match.index ?? 0
    if (idx > lastIndex) {
      pushTextSegment(segments, content.slice(lastIndex, idx))
    }

    const token = match[0]
    const boldMatch = BOLD_RE.exec(token)
    if (boldMatch) {
      segments.push({ type: 'bold', text: boldMatch[1] })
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
        pushTextSegment(segments, token)
      }
    }

    lastIndex = idx + token.length
  }

  if (lastIndex < content.length) {
    pushTextSegment(segments, content.slice(lastIndex))
  }

  return segments
}

/**
 * 将 Markdown 文本拆分为结构化纯数据行与行内片段，供 Vue 模板文本插值安全渲染（严禁 v-html）。
 */
export function parseSafeMarkdownLines(markdown: string): SafeMdLine[] {
  if (!markdown) {
    return []
  }

  const rawLines = markdown.split(/\r?\n/)
  return rawLines.map((rawLine): SafeMdLine => {
    const trimmed = rawLine.trim()
    if (!trimmed) {
      return { kind: 'blank', segments: [] }
    }
    if (trimmed.startsWith('### ')) {
      return { kind: 'h3', segments: parseInlineSegments(trimmed.slice(4)) }
    }
    if (trimmed.startsWith('## ')) {
      return { kind: 'h2', segments: parseInlineSegments(trimmed.slice(3)) }
    }
    if (trimmed.startsWith('# ')) {
      return { kind: 'h1', segments: parseInlineSegments(trimmed.slice(2)) }
    }
    if (trimmed.startsWith('- ') || trimmed.startsWith('* ')) {
      return { kind: 'bullet', segments: parseInlineSegments(trimmed.slice(2)) }
    }
    const orderedMatch = ORDERED_LIST_RE.exec(trimmed)
    if (orderedMatch) {
      return {
        kind: 'ordered',
        marker: orderedMatch[1],
        segments: parseInlineSegments(orderedMatch[2]),
      }
    }
    return { kind: 'paragraph', segments: parseInlineSegments(trimmed) }
  })
}

export interface HotelLinks {
  amapUrl: string | null
  bookingUrl: string | null
}

/**
 * 统一解析酒店的高德地图详情/检索外链与携程实时查价搜索外链，全部通过 sanitizeExternalUrl 协议校验。
 */
export function resolveHotelLinks(
  hotel: Pick<GroundedPOI, 'poi_id' | 'name' | 'city' | 'source' | 'detail_url' | 'booking_url'>,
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

  const fallbackBooking = query
    ? sanitizeExternalUrl(`https://hotels.ctrip.com/hotels/list?keyword=${encodeURIComponent(query)}`)
    : null

  return {
    amapUrl: providedDetail ?? fallbackDetail,
    bookingUrl: providedBooking ?? fallbackBooking,
  }
}

export function getPriceSourceShortLabel(source: PriceSource): string {
  if (source === 'amap_verified') return '高德核验'
  if (source === 'llm_estimated') return '智能估算'
  return '参考估价'
}
