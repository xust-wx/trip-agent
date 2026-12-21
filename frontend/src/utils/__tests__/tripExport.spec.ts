import { describe, expect, it } from 'vitest'
import type { GroundedPOI, TripItinerary } from '../../types/api'
import {
  buildAmapNavigationUrl,
  buildAmapRouteUrl,
  buildIcsFilename,
  buildItineraryIcs,
  computeItineraryDiff,
} from '../tripExport'

function makePoi(id: string, name: string, lng = 120.15, lat = 30.25): GroundedPOI {
  return {
    poi_id: id,
    name,
    city: '杭州',
    address: `西湖区${name}`,
    location: { lng, lat },
    category: 'scenic',
    rating: 4.8,
    open_window: { open_minute: 540, close_minute: 1080 },
    closed_weekdays: [],
    suggested_duration_min: 90,
    estimated_cost_cny: 40,
    price_source: 'amap_verified',
    price_confidence: 'high',
    priority: 4,
    indoor: false,
    source: 'mock',
    raw_metadata: {},
  }
}

function makeSampleItinerary(): TripItinerary {
  return {
    request: {
      destination: '杭州',
      days: 2,
      start_date: '2026-12-22',
      origin_city: '上海',
      budget_cny: 3000,
      budget_scope: 'total',
      traveler_count: 2,
      travelers: '情侣出行',
      pace: 'balanced',
      transport_mode: 'transit',
      day_start_minute: 540,
      day_end_minute: 1260,
      must_visit: [],
      avoid: [],
      preferences: [],
      dietary_restrictions: [],
      hotel_name: null,
      return_departure_minute: null,
      return_hub: null,
    },
    hotel_anchor: null,
    logistics: null,
    days: [
      {
        day_index: 1,
        date: '2026-12-22',
        weekday: 1,
        theme: '西湖慢行',
        stops: [
          {
            poi: makePoi('p1', '西湖断桥', 120.151, 30.258),
            arrival_minute: 540,
            departure_minute: 630,
            wait_minute: 0,
            transit_from_prev: null,
            meal_slot: null,
            notes: '早间人少',
          },
        ],
        total_transit_min: 15,
        total_distance_m: 3200,
        estimated_cost_cny: 40,
      },
      {
        day_index: 2,
        date: '2026-12-23',
        weekday: 2,
        theme: '灵隐人文',
        stops: [
          {
            poi: makePoi('p2', '浙江省博物馆', 120.141, 30.252),
            arrival_minute: 600,
            departure_minute: 720,
            wait_minute: 0,
            transit_from_prev: null,
            meal_slot: null,
            notes: '',
          },
        ],
        total_transit_min: 20,
        total_distance_m: 4100,
        estimated_cost_cny: 0,
      },
    ],
    weather: [],
    violations: [],
    metrics: {
      total_candidates: 2,
      grounded_count: 2,
      poi_grounded_rate: 1,
      itinerary_grounded_rate: 1,
      total_transit_min: 35,
      avg_transit_per_stop_min: 17.5,
      total_distance_km: 7.3,
      violation_count: 0,
      baseline_transit_min: null,
      transit_saved_percent: null,
      baselines: [],
    },
    sources: [],
    summary_markdown: '杭州两日游',
  }
}

describe('tripExport utilities', () => {
  it('builds valid RFC 5545 .ics content with CRLF line endings', () => {
    const ics = buildItineraryIcs(makeSampleItinerary(), new Date('2026-12-20T00:00:00Z'))
    expect(ics).toContain('BEGIN:VCALENDAR\r\n')
    expect(ics).toContain('END:VCALENDAR\r\n')
    expect(ics).toContain('BEGIN:VEVENT\r\n')
    expect(ics).toContain('DTSTART;TZID=Asia/Shanghai:20261222T090000')
    expect(ics).toContain('DTEND;TZID=Asia/Shanghai:20261222T103000')
    expect(ics).toContain('SUMMARY:西湖断桥')
    expect(ics).toContain('SUMMARY:浙江省博物馆')
  })

  it('builds AMap marker and route navigation URLs', () => {
    const p1 = makePoi('p1', '西湖断桥', 120.151, 30.258)
    const p2 = makePoi('p2', '浙江省博物馆', 120.141, 30.252)
    const navUrl = buildAmapNavigationUrl(p1)
    expect(navUrl).toContain('https://uri.amap.com/marker?')
    expect(navUrl).toContain('120.151%2C30.258')
    expect(navUrl).toContain('callnative=1')

    const routeUrl = buildAmapRouteUrl(p1, p2, 'driving')
    expect(routeUrl).toContain('https://uri.amap.com/navigation?')
    expect(routeUrl).toContain('mode=car')
  })

  it('computes visual diff with changed days, unchanged days, and highlighted POI IDs', () => {
    const before = makeSampleItinerary()
    const after = JSON.parse(JSON.stringify(before)) as TripItinerary
    after.days[1].stops = [
      {
        poi: makePoi('p3', '中国茶叶博物馆', 120.12, 30.23),
        arrival_minute: 600,
        departure_minute: 720,
        wait_minute: 0,
        transit_from_prev: null,
        meal_slot: null,
        notes: '',
      },
    ]

    const diff = computeItineraryDiff(before, after)
    expect(diff.changedDays).toEqual([2])
    expect(diff.unchangedDays).toEqual([1])
    expect(diff.changedPoiIds).toEqual(['p3'])
    expect(diff.removedNames).toEqual(['浙江省博物馆'])
    expect(diff.summary).toContain('Day 2')
    expect(diff.summary).toContain('中国茶叶博物馆')
    expect(diff.summary).toContain('Day 1 未改动')
  })

  it('builds ASCII-safe .ics download filenames preserving city slugs', () => {
    const hz = makeSampleItinerary()
    expect(buildIcsFilename(hz)).toBe('trip-hangzhou-2026-12-22.ics')

    const hzWithSuffix = makeSampleItinerary()
    hzWithSuffix.request.destination = '杭州市'
    expect(buildIcsFilename(hzWithSuffix)).toBe('trip-hangzhou-2026-12-22.ics')

    const unknownCity = makeSampleItinerary()
    unknownCity.request.destination = '某未知小城'
    const unknownName = buildIcsFilename(unknownCity)
    expect(unknownName).toBe('trip-itinerary-2026-12-22.ics')
    expect(/^[\x20-\x7E]+$/.test(unknownName)).toBe(true)
  })
})
