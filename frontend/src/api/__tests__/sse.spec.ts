import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { consumeSseResponse, streamChat } from '../sse'
import {
  ApiError,
  deletePreferences,
  deleteTrip,
  fetchHealth,
  getPreferences,
  listTrips,
  parseApiError,
  updateTripOrigin,
} from '../client'
import { USER_ID_STORAGE_KEY, getOrCreateUserId } from '../../utils/userId'
import {
  buildCtripHotelUrl,
  parseSafeMarkdownLines,
  resolveHotelLinks,
  sanitizeExternalUrl,
} from '../../utils/safeRender'
import type { SseEvent } from '../../types/api'

function createChunkedResponse(
  chunks: Uint8Array[],
  init: ResponseInit = { status: 200 },
): Response {
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(chunk)
      }
      controller.close()
    },
  })
  return new Response(stream, init)
}

describe('SSE client, API client & safe renderer', () => {
  const originalFetch = globalThis.fetch

  beforeEach(() => {
    localStorage.clear()
    vi.restoreAllMocks()
  })

  afterEach(() => {
    globalThis.fetch = originalFetch
  })

  it('test_parses_split_chunks_and_multibyte_utf8', async () => {
    const encoder = new TextEncoder()
    const frame1 =
      'id: 1\nevent: node_update\ndata: {"type":"node_update","seq":1,"run_id":"run-1","thread_id":"thr-1","node":"weather","worker_id":"w1","status":"completed","summary":"杭州晴朗适合出行"}\n\n'
    const frame2 =
      'event: heartbeat\ndata: {"type":"heartbeat","seq":null,"run_id":"run-1","thread_id":"thr-1","ts":1700000000}\n\n'
    const frame3 =
      'id: 2\nevent: token_delta\ndata: {"type":"token_delta","seq":2,"run_id":"run-1","thread_id":"thr-1","delta":"西湖漫步与灵隐寺祈福"}\n\n'

    // 将完整字节流刻意在多字节中文 UTF-8 字符中间切分，并混入 \r\n\r\n 分隔符验证
    const combined = encoder.encode(frame1 + frame2.replace(/\n\n$/, '\r\n\r\n') + frame3)
    const chinesePos = frame1.indexOf('杭州')
    const split1 = encoder.encode(frame1.slice(0, chinesePos)).length + 1 // 落在「杭」第 1 个字节后
    const split2 = split1 + 4 // 落在「州」字节中间
    const split3 = Math.floor(combined.length * 0.75)

    const chunks = [
      combined.slice(0, split1),
      combined.slice(split1, split2),
      combined.slice(split2, split3),
      combined.slice(split3),
    ]

    const response = createChunkedResponse(chunks, {
      status: 200,
      headers: {
        'Content-Type': 'text/event-stream',
        'X-Thread-Id': 'thr-1',
        'X-Run-Id': 'run-1',
      },
    })

    const receivedEvents: SseEvent[] = []
    let capturedHeaders: { threadId?: string; runId?: string } | undefined

    await consumeSseResponse(response, {
      onHeaders: (headers) => {
        capturedHeaders = headers
      },
      onEvent: (ev) => {
        receivedEvents.push(ev)
      },
    })

    expect(capturedHeaders).toEqual({ threadId: 'thr-1', runId: 'run-1' })
    expect(receivedEvents).toHaveLength(3)
    expect(receivedEvents[0]).toMatchObject({
      type: 'node_update',
      seq: 1,
      node: 'weather',
      summary: '杭州晴朗适合出行',
    })
    expect(receivedEvents[1]).toMatchObject({
      type: 'heartbeat',
      seq: null,
      run_id: 'run-1',
    })
    expect(receivedEvents[2]).toMatchObject({
      type: 'token_delta',
      seq: 2,
      delta: '西湖漫步与灵隐寺祈福',
    })
  })

  it('test_non_2xx_response_throws_structured_api_error', async () => {
    const conflictResponse = new Response(
      JSON.stringify({
        code: 'RUN_IN_PROGRESS',
        message: 'A planning run is already active for this trip',
        detail: 'Trip thr-9 already has active_run_id run-9',
      }),
      {
        status: 409,
        headers: { 'Content-Type': 'application/json' },
      },
    )

    globalThis.fetch = vi.fn().mockResolvedValueOnce(conflictResponse)

    let caughtError: unknown
    try {
      await streamChat({ message: '帮我规划杭州三日游', thread_id: 'thr-9' }, { onEvent: () => {} })
    } catch (err) {
      caughtError = err
    }

    expect(caughtError).toBeInstanceOf(ApiError)
    const apiErr = caughtError as ApiError
    expect(apiErr.status).toBe(409)
    expect(apiErr.code).toBe('RUN_IN_PROGRESS')
    expect(apiErr.message).toBe('A planning run is already active for this trip')
    expect(apiErr.detail).toContain('run-9')

    const validationResponse = new Response(
      JSON.stringify({
        detail: [
          {
            loc: ['body', 'message'],
            msg: 'String should have at least 1 character',
            type: 'string_too_short',
          },
        ],
      }),
      {
        status: 422,
        headers: { 'Content-Type': 'application/json' },
      },
    )

    globalThis.fetch = vi.fn().mockResolvedValueOnce(validationResponse)

    await expect(listTrips()).rejects.toSatisfy((err: unknown) => {
      expect(err).toBeInstanceOf(ApiError)
      const e = err as ApiError
      return e.status === 422 && e.code.length > 0 && e.detail.includes('body.message')
    })
  })

  it('test_api_client_injects_persistent_user_id_header', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => {
      return new Response(JSON.stringify({ items: [], total: 0 }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    })
    globalThis.fetch = fetchMock as typeof fetch

    expect(localStorage.getItem(USER_ID_STORAGE_KEY)).toBeNull()

    await listTrips()
    const persistedId = localStorage.getItem(USER_ID_STORAGE_KEY)
    expect(persistedId).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i,
    )
    expect(getOrCreateUserId()).toBe(persistedId)

    await getPreferences()
    expect(fetchMock).toHaveBeenCalledTimes(2)

    const firstHeaders = new Headers(fetchMock.mock.calls[0]?.[1]?.headers)
    const secondHeaders = new Headers(fetchMock.mock.calls[1]?.[1]?.headers)
    expect(firstHeaders.get('X-User-Id')).toBe(persistedId)
    expect(secondHeaders.get('X-User-Id')).toBe(persistedId)

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          status: 'ok',
          modes: { llm: 'mock', amap: 'mock', weather: 'mock', search: 'mock' },
          cache_stats: {},
          recovered_stale_runs: 0,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    )

    await fetchHealth()
    const healthHeaders = new Headers(fetchMock.mock.calls[2]?.[1]?.headers)
    expect(healthHeaders.has('X-User-Id')).toBe(false)
  })

  it('test_sanitize_external_url_blocks_xss_schemes', () => {
    expect(sanitizeExternalUrl('https://example.com/guide?day=1#top')).toBe(
      'https://example.com/guide?day=1#top',
    )
    expect(sanitizeExternalUrl('  http://localhost:8000/docs  ')).toBe(
      'http://localhost:8000/docs',
    )
    expect(sanitizeExternalUrl('javascript:alert(1)')).toBeNull()
    expect(sanitizeExternalUrl('JAVASCRIPT:alert(document.cookie)')).toBeNull()
    expect(sanitizeExternalUrl('data:text/html,<script>alert(1)</script>')).toBeNull()
    expect(sanitizeExternalUrl('vbscript:msgbox(1)')).toBeNull()
    expect(sanitizeExternalUrl('file:///etc/passwd')).toBeNull()
    expect(sanitizeExternalUrl('//evil.example.com/steal')).toBeNull()
    expect(sanitizeExternalUrl('/relative/path')).toBeNull()
    expect(sanitizeExternalUrl('')).toBeNull()
  })

  it('test_parse_safe_markdown_strips_raw_html_execution', () => {
    const markdown = [
      '# 杭州三日行程',
      '## 第一天',
      '- 访问 **西湖** 并参考 [官方攻略](https://example.com/westlake)',
      '1. 点击 [危险脚本](javascript:alert(1)) 应降级为纯文本',
      '普通文本包含 <script>alert("xss")</script> 和 <img src=x onerror=alert(1)>',
    ].join('\n')

    const lines = parseSafeMarkdownLines(markdown)
    expect(lines).toHaveLength(5)
    expect(lines[0]).toMatchObject({ kind: 'h1' })
    expect(lines[1]).toMatchObject({ kind: 'h2' })
    expect(lines[2]).toMatchObject({ kind: 'bullet' })
    expect(lines[3]).toMatchObject({ kind: 'ordered', marker: '1.' })
    expect(lines[4]).toMatchObject({ kind: 'paragraph' })

    const bulletSegments = lines[2].segments
    expect(bulletSegments).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ type: 'bold', text: '西湖' }),
        expect.objectContaining({
          type: 'link',
          text: '官方攻略',
          href: 'https://example.com/westlake',
        }),
      ]),
    )

    const orderedSegments = lines[3].segments
    expect(orderedSegments.some((s) => s.type === 'link')).toBe(false)
    expect(orderedSegments.map((s) => s.text).join('')).toContain('危险脚本')

    const htmlLineText = lines[4].segments.map((s) => s.text).join('')
    expect(lines[4].segments.every((s) => s.type === 'text')).toBe(true)
    expect(htmlLineText).toContain('<script>alert("xss")</script>')
    expect(htmlLineText).toContain('<img src=x onerror=alert(1)>')
  })

  it('test_discards_unterminated_trailing_sse_frame_without_throwing', async () => {
    const encoder = new TextEncoder()
    const completeFrame =
      'id: 1\nevent: token_delta\ndata: {"type":"token_delta","seq":1,"run_id":"run-1","thread_id":"thr-1","delta":"完整片段"}\n\n'
    const truncatedTrailing =
      'id: 2\nevent: token_delta\ndata: {"type":"token_delta","seq":2,"delta":"被截断'

    const response = createChunkedResponse(
      [encoder.encode(completeFrame), encoder.encode(truncatedTrailing)],
      { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
    )

    const receivedEvents: SseEvent[] = []
    await expect(
      consumeSseResponse(response, {
        onEvent: (ev) => receivedEvents.push(ev),
      }),
    ).resolves.toBeUndefined()

    expect(receivedEvents).toHaveLength(1)
    expect(receivedEvents[0]).toMatchObject({
      type: 'token_delta',
      seq: 1,
      delta: '完整片段',
    })
  })

  it('test_malformed_complete_sse_frame_throws_structured_api_error', async () => {
    const encoder = new TextEncoder()
    const malformedCompleteFrame = 'id: 3\nevent: node_update\ndata: {not-valid-json}\n\n'

    const response = createChunkedResponse([encoder.encode(malformedCompleteFrame)], {
      status: 200,
      headers: { 'Content-Type': 'text/event-stream' },
    })

    await expect(
      consumeSseResponse(response, {
        onEvent: () => {},
      }),
    ).rejects.toSatisfy((err: unknown) => {
      expect(err).toBeInstanceOf(ApiError)
      const e = err as ApiError
      return e.status === 500 && e.code === 'INVALID_SSE_FRAME'
    })
  })

  it('test_bug001_post_compat_routes_and_gateway_json_error_mapping', async () => {
    const calls: Array<{ url: string; method: string }> = []
    globalThis.fetch = vi.fn(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof Request ? input.url : String(input)
      calls.push({ url, method: init?.method ?? 'GET' })
      return new Response(JSON.stringify({ deleted: true, thread_id: 'thr-1', origin_city: '南京', logistics: { origin_city: '南京', intercity_options: [], hub_transfer_tips: '', estimated_intercity_cost_cny: 0 }, itinerary: null }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    }) as typeof fetch

    await deleteTrip('thr-1')
    await updateTripOrigin('thr-1', { origin_city: '南京', save_to_preferences: true })
    await deletePreferences()

    expect(calls[0]).toEqual({ url: '/api/v1/trips/thr-1/delete', method: 'POST' })
    expect(calls[1]).toEqual({ url: '/api/v1/trips/thr-1/origin', method: 'POST' })
    expect(calls[2]).toEqual({ url: '/api/v1/profile/preferences/reset', method: 'POST' })

    // 网关返回非业务 JSON（ModelScope AccessDenied）时应映射为清晰中文，不直接吐原始 JSON
    const gatewayResp = new Response(
      JSON.stringify({
        RequestId: 'abc-123',
        Code: 'AccessDenied',
        Message: "unauthorized method 'DELETE'",
      }),
      { status: 403, headers: { 'Content-Type': 'application/json' } },
    )
    const parsedErr = await parseApiError(gatewayResp)
    expect(parsedErr.code).toBe('GATEWAY_ACCESS_DENIED')
    expect(parsedErr.message).toContain('网关拦截')
    expect(parsedErr.message).not.toContain('RequestId')
  })

  it('test_bug009_safe_markdown_parses_h4_hr_blockquote_table_code_italic_and_bold_links', () => {
    const md = [
      '#### 09:00-11:30 西湖漫步',
      '---',
      '> 说明：严格依据确定性排程生成，支持 `transit` 与 *慢游*。',
      '| 日期 | 主题 | 参考花费 |',
      '|---|---|---|',
      '| Day 1 | **西湖环线** | **[携程查实时房价](https://hotels.ctrip.com/hotels/list?keyword=hz)** |',
      '包含 **[危险脚本](javascript:alert(1))** 时不生成链接',
    ].join('\n')

    const lines = parseSafeMarkdownLines(md)
    expect(lines.map((l) => l.kind)).toEqual(['h4', 'hr', 'blockquote', 'table', 'paragraph'])
    expect(lines[2].segments.some((s) => s.type === 'code' && s.text === 'transit')).toBe(true)
    expect(lines[2].segments.some((s) => s.type === 'italic' && s.text === '慢游')).toBe(true)

    const tableLine = lines[3]
    expect(tableLine.tableHeaders).toHaveLength(3)
    expect(tableLine.tableRows).toHaveLength(1)
    const boldLinkCell = tableLine.tableRows![0][2][0]
    expect(boldLinkCell.type).toBe('bold')
    if (boldLinkCell.type === 'bold') {
      expect(boldLinkCell.children?.[0]).toEqual({
        type: 'link',
        text: '携程查实时房价',
        href: 'https://hotels.ctrip.com/hotels/list?keyword=hz',
      })
    }

    // 危险协议的加粗链接被清洗为纯文本，不含 link 节点
    const dangerBold = lines[4].segments.find((s) => s.type === 'bold')
    expect(dangerBold).toBeTruthy()
    if (dangerBold && dangerBold.type === 'bold') {
      expect(dangerBold.children?.some((c) => c.type === 'link')).toBe(false)
      expect(dangerBold.text).toBe('危险脚本')
    }
  })

  it('test_ctrip_hotel_url_city_mapping_upgrade_and_dates', () => {
    const hzUrl = buildCtripHotelUrl('杭州市', '西湖国宾馆', {
      checkIn: '2026-05-01',
      checkOut: '2026-05-03',
    })
    expect(hzUrl).toContain('https://hotels.ctrip.com/hotels/list?')
    expect(hzUrl).toContain('cityId=17')
    expect(hzUrl).toContain('optionId=17')
    expect(hzUrl).toContain('searchWord=')
    expect(hzUrl).toContain('directSearch=1')
    expect(hzUrl).toContain('old=1')
    expect(hzUrl).toContain('checkin=2026-05-01')
    expect(hzUrl).toContain('checkout=2026-05-03')

    const daliUrl = buildCtripHotelUrl('大理白族自治州', '大理古城酒店')
    expect(daliUrl).toContain('cityId=36')

    const fallbackUrl = buildCtripHotelUrl('漠河市', '北极村山庄')
    expect(fallbackUrl).toContain('cityName=')
    expect(fallbackUrl).not.toContain('cityName=%E6%BC%A0%E6%B2%B3%E5%B8%82')
    expect(fallbackUrl).toContain('directSearch=1')
    expect(fallbackUrl).toContain('old=1')
    const fallbackSearchWord = new URL(fallbackUrl!).searchParams.get('searchWord') || ''
    expect(fallbackSearchWord).toContain('漠河')
    expect(fallbackSearchWord).toContain('北极村山庄')

    const upgradedOldKeywordOnly = resolveHotelLinks(
      {
        poi_id: 'H1',
        name: '杭州君悦酒店',
        city: '杭州',
        source: 'amap_mcp',
        detail_url: '',
        booking_url: 'https://hotels.ctrip.com/hotels/list?keyword=old',
      },
      { checkIn: '2026-06-01', checkOut: '2026-06-02' },
    )
    expect(upgradedOldKeywordOnly.bookingUrl).toContain('cityId=17')
    expect(upgradedOldKeywordOnly.bookingUrl).toContain('searchWord=')
    expect(upgradedOldKeywordOnly.bookingUrl).toContain('directSearch=1')
    expect(upgradedOldKeywordOnly.bookingUrl).toContain('old=1')
    expect(upgradedOldKeywordOnly.bookingUrl).toContain('checkin=2026-06-01')
    expect(upgradedOldKeywordOnly.bookingUrl).toContain('checkout=2026-06-02')

    const upgradedLegacyCityKeyword = resolveHotelLinks({
      poi_id: 'H2',
      name: '杭州君悦酒店',
      city: '杭州',
      source: 'amap_mcp',
      detail_url: '',
      booking_url:
        'https://hotels.ctrip.com/hotels/list?city=17&keyword=%E6%9D%AD%E5%B7%9E%E5%90%9B%E6%82%A6%E9%85%92%E5%BA%97',
    })
    expect(upgradedLegacyCityKeyword.bookingUrl).toContain('cityId=17')
    expect(upgradedLegacyCityKeyword.bookingUrl).toContain('searchWord=')
    expect(upgradedLegacyCityKeyword.bookingUrl).toContain('directSearch=1')
    expect(upgradedLegacyCityKeyword.bookingUrl).toContain('old=1')
  })
})
