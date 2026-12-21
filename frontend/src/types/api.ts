export type TransportMode = 'driving' | 'transit' | 'walking'
export type PaceMode = 'relaxed' | 'balanced' | 'intensive'
export type POICategory =
  | 'scenic'
  | 'museum'
  | 'food'
  | 'shopping'
  | 'nature'
  | 'nightlife'
  | 'hotel'
  | 'other'
export type BudgetScope = 'total' | 'per_person'
export type PriceSource =
  | 'ctrip_reference'
  | 'amap_verified'
  | 'llm_estimated'
  | 'default_heuristic'
export type PriceConfidence = 'high' | 'medium' | 'low'
export type WeatherConfidence = 'high' | 'medium' | 'climate_only'
export type TripStatus = 'planning' | 'waiting_hitl' | 'completed' | 'failed' | 'cancelled'
export type MealSlot = 'lunch' | 'dinner'

export interface ErrorResponse {
  code: string
  message: string
  detail: string
}

export interface CacheServiceStats {
  hits: number
  misses: number
  total: number
  hit_rate: number
}

export interface HealthResponse {
  status: 'ok' | string
  modes: {
    llm?: string
    amap?: string
    weather?: string
    search?: string
    [key: string]: string | undefined
  }
  cache_stats: Record<string, CacheServiceStats>
  recovered_stale_runs: number
  public_config?: Record<string, string>
}

export interface GeoPoint {
  lng: number
  lat: number
}

export interface TimeWindow {
  open_minute: number
  close_minute: number
}

export interface GroundedPOI {
  poi_id: string
  name: string
  city: string
  address: string
  location: GeoPoint
  category: POICategory
  rating: number | null
  open_window: TimeWindow
  closed_weekdays: number[]
  suggested_duration_min: number
  estimated_cost_cny: number
  price_source: PriceSource
  price_confidence: PriceConfidence
  priority: number
  indoor: boolean
  source: 'amap_mcp' | 'mock' | 'search'
  detail_url?: string
  booking_url?: string
  raw_metadata: Record<string, unknown>
}

export interface TransitLeg {
  from_poi_id: string
  to_poi_id: string
  mode: TransportMode
  distance_m: number
  duration_min: number
  polyline: GeoPoint[]
  source: 'amap_mcp' | 'mock' | 'haversine_fallback'
}

export interface ScheduledStop {
  poi: GroundedPOI
  arrival_minute: number
  departure_minute: number
  wait_minute: number
  transit_from_prev: TransitLeg | null
  meal_slot: MealSlot | null
  notes: string
}

export interface DayPlan {
  day_index: number
  date: string | null
  weekday: number | null
  theme: string
  stops: ScheduledStop[]
  total_transit_min: number
  total_distance_m: number
  estimated_cost_cny: number
}

export interface ConstraintViolation {
  code: string
  severity: 'error' | 'warning'
  day_index: number | null
  poi_name: string | null
  message: string
}

export interface WeatherDay {
  date: string
  day_weather: string
  night_weather: string
  day_temp: string
  night_temp: string
  temp_max_c: number | null
  temp_min_c: number | null
  precipitation_prob: number
  precipitation_mm: number
  suitability_score: number
  confidence: WeatherConfidence
  is_rainy: boolean
}

export interface DateWindowOption {
  start_date: string
  end_date: string
  score: number
  confidence: WeatherConfidence
  rainy_days: number
  reason: string
  weather_days: WeatherDay[]
}

export interface DestinationOption {
  city: string
  reason: string
  best_window: DateWindowOption | null
  date_windows?: DateWindowOption[]
  estimated_budget_cny: number | null
  highlights: string[]
}

export interface LogisticsAdvice {
  origin_city: string | null
  intercity_options: Array<Record<string, unknown>>
  hub_transfer_tips: string
  estimated_intercity_cost_cny: number
}

export interface BaselineMetrics {
  baseline_name: string
  total_transit_min: number
  avg_transit_per_stop_min: number
  violation_count: number
  grounded_rate: number
}

export interface ItineraryMetrics {
  total_candidates: number
  grounded_count: number
  poi_grounded_rate: number
  itinerary_grounded_rate: number
  total_transit_min: number
  core_transit_min?: number | null
  avg_transit_per_stop_min: number
  total_distance_km: number
  violation_count: number
  baseline_transit_min: number | null
  transit_saved_percent: number | null
  baselines: BaselineMetrics[]
  estimated_hotel_cost_cny?: number
  estimated_ticket_cost_cny?: number
  estimated_meal_cost_cny?: number
  estimated_transit_cost_cny?: number
  estimated_land_total_cny?: number
}

export interface TripRequest {
  destination: string
  days: number
  start_date: string
  origin_city: string | null
  budget_cny: number | null
  budget_scope: BudgetScope
  traveler_count: number
  travelers: string
  pace: PaceMode
  transport_mode: TransportMode
  day_start_minute: number
  day_end_minute: number
  must_visit: string[]
  avoid: string[]
  preferences: string[]
  dietary_restrictions: string[]
  hotel_name: string | null
  return_departure_minute: number | null
  return_hub: string | null
}

export type UnscheduledReason =
  | 'capacity_limit'
  | 'time_window'
  | 'closed_day'
  | 'return_buffer'
  | 'other'

export interface UnscheduledPOI {
  poi: GroundedPOI
  reason: UnscheduledReason
  reason_detail?: string
}

export interface PaceVariantOption {
  pace: 'relaxed' | 'balanced'
  label: string
  description?: string
  total_stops: number
  avg_stops_per_day: number
  avg_end_minute: number
  total_transit_min: number
  unscheduled_count: number
  is_current: boolean
}

export interface TripItinerary {
  request: TripRequest
  hotel_anchor: GroundedPOI | null
  logistics: LogisticsAdvice | null
  days: DayPlan[]
  unscheduled_pois?: UnscheduledPOI[]
  weather: WeatherDay[]
  violations: ConstraintViolation[]
  metrics: ItineraryMetrics
  pace_variants?: PaceVariantOption[]
  sources: Array<Record<string, string>>
  summary_markdown: string
}

export type QuickEditActionType =
  | 'remove_stop'
  | 'move_stop'
  | 'swap_restaurant'
  | 'insert_unscheduled'
  | 'switch_pace_variant'

export interface QuickEditRequest {
  action: QuickEditActionType
  day_index?: number | null
  poi_id?: string | null
  direction?: 'up' | 'down' | null
  pace_target?: 'relaxed' | 'balanced' | null
}

export interface QuickEditResponse {
  thread_id: string
  action: QuickEditActionType
  changed: boolean
  summary: string
  affected_days: number[]
  elapsed_ms: number
  summary_stale: boolean
  itinerary: TripItinerary
}

export interface RestoreItineraryRequest {
  itinerary: TripItinerary
}

export interface RestoreItineraryResponse {
  thread_id: string
  restored: boolean
  itinerary: TripItinerary
  remaining_undo_count?: number
}

export interface RefreshSummaryResponse {
  thread_id: string
  summary_markdown: string
  itinerary: TripItinerary
}

export interface ItineraryVisualDiff {
  summary: string
  changedDays: number[]
  unchangedDays: number[]
  changedPoiIds: string[]
  removedNames: string[]
}

export interface TripSummaryDTO {
  thread_id: string
  parent_thread_id: string | null
  title: string
  destination: string | null
  start_date?: string | null
  days?: number | null
  status: TripStatus
  active_run_id: string | null
  has_itinerary: boolean
  created_at: number
  updated_at: number
}

export interface HITL1Payload {
  destinations: DestinationOption[]
  date_windows: DateWindowOption[]
  suggested_origin_city: string | null
  prompt_message: string
}

export interface HITL2Payload {
  pois: GroundedPOI[]
  hotels: GroundedPOI[]
  default_hotel_id: string | null
  dietary_options: string[]
  validation_errors: string[]
  has_rainy_days?: boolean
  selected_poi_ids?: string[] | null
  selected_hotel_id?: string | null
  custom_pois?: string[]
  custom_hotel?: string | null
  selected_dietary?: string[] | null
}

export interface ConflictOptionAction {
  kind:
    | 'drop_pois'
    | 'replace_poi'
    | 'adjust_pace'
    | 'extend_days'
    | 'shift_start_date'
    | 'relax_budget'
    | 'keep_as_is'
  remove_poi_ids?: string[]
  replace_from_poi_id?: string | null
  replace_to_poi_name?: string | null
  new_pace?: PaceMode | null
  new_days?: number | null
  new_start_date?: string | null
  new_budget_cny?: number | null
}

export interface ConflictResolutionOption {
  option_id: string
  title: string
  description: string
  impact_summary?: string
  recommended?: boolean
  patch: ConflictOptionAction
}

export interface ConflictMediationPayload {
  conflict_summary: string
  violations: ConstraintViolation[]
  options: ConflictResolutionOption[]
  prompt_message?: string
}

export interface PendingInterruptDTO {
  interrupt_type: 'hitl1' | 'hitl2' | 'conflict'
  payload: HITL1Payload | HITL2Payload | ConflictMediationPayload | Record<string, unknown>
  validation_errors: string[]
}

export interface TripMessageDTO {
  role: 'user' | 'assistant' | 'system'
  content: string
}

export interface TripDetailResponse {
  thread_id: string
  parent_thread_id: string | null
  title: string
  destination: string | null
  status: TripStatus
  active_run_id: string | null
  latest_run_id: string | null
  pending_interrupt: PendingInterruptDTO | null
  messages: TripMessageDTO[]
  itinerary: TripItinerary | null
  undo_count?: number
  created_at: number
  updated_at: number
}

export interface TripListResponse {
  items: TripSummaryDTO[]
  total: number
}

export interface DeleteTripResponse {
  deleted: boolean
  thread_id: string
}

export interface UserPreferences {
  user_id: string
  origin_city: string | null
  travelers: string | null
  pace: PaceMode | null
  budget_cny: number | null
  budget_scope: BudgetScope
  dietary_restrictions: string[]
  preferences: string[]
  avoid: string[]
  transport_mode: TransportMode | null
}

export interface UserPreferencesUpdate {
  origin_city?: string | null
  travelers?: string | null
  pace?: PaceMode | null
  budget_cny?: number | null
  budget_scope?: BudgetScope
  dietary_restrictions?: string[]
  preferences?: string[]
  avoid?: string[]
  transport_mode?: TransportMode | null
}

export interface UpdateOriginRequest {
  origin_city: string
  save_to_preferences?: boolean
}

export interface UpdateOriginResponse {
  thread_id: string
  origin_city: string
  logistics: LogisticsAdvice
  itinerary: TripItinerary | null
}

export interface RunEventDTO {
  id: number | null
  run_id: string
  thread_id: string
  seq: number
  event_type: string
  payload: Record<string, unknown>
  created_at: number
}

export interface RunEventsResponse {
  thread_id: string
  run_id: string
  events: RunEventDTO[]
  last_seq: number
}

export interface CancelRunResponse {
  thread_id: string
  run_id: string
  status: TripStatus
  cancelled: boolean
}

export interface NodeTraceSpan {
  node: string
  worker_id: string | null
  status: string
  elapsed_ms: number
  summary: string
}

export interface RunTraceSummary {
  run_id: string
  thread_id: string
  total_elapsed_ms: number
  llm_calls: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  worker_wall_ms: number
  worker_sum_ms: number
  parallel_speedup: number
  cache_hits_delta: number
  cache_misses_delta: number
  cache_hit_rate: number
  map_api_calls: number
  repair_rounds: number
  data_sources: Record<string, unknown>
  spans: NodeTraceSpan[]
}

export interface RunTraceRecord {
  run_id: string
  thread_id: string
  user_id: string
  status: string
  total_elapsed_ms: number
  total_tokens: number
  trace_payload: Partial<RunTraceSummary> & Record<string, unknown>
  created_at: number
}

export interface TripTracesResponse {
  thread_id: string
  traces: RunTraceRecord[]
  baseline_comparison: BaselineMetrics[]
  itinerary_metrics: ItineraryMetrics | null
}

export interface ChatStreamRequest {
  message: string
  thread_id?: string | null
}

export interface ResumeStreamRequest {
  action?: 'confirm' | 'revise' | 'select_option' | 'keep_as_is' | 'custom'
  destination?: string | null
  start_date?: string | null
  days?: number | null
  origin_city?: string | null
  selected_poi_ids?: string[]
  custom_pois?: string[]
  selected_hotel_id?: string | null
  custom_hotel?: string | null
  dietary_restrictions?: string[]
  option_id?: string | null
  message?: string | null
}

export interface SseRunStartedEvent {
  type: 'run_started'
  seq: number | null
  run_id: string
  thread_id: string
  parent_thread_id: string | null
}

export interface SseHeartbeatEvent {
  type: 'heartbeat'
  seq: null
  run_id: string
  thread_id: string
  ts: number
}

export interface SseNodeUpdateEvent {
  type: 'node_update'
  seq: number | null
  run_id: string
  thread_id: string
  node: string
  worker_id: string | null
  status: string
  elapsed_ms?: number
  summary: string
}

export interface SseHitlInterruptEvent {
  type: 'hitl_interrupt'
  seq: number | null
  run_id: string
  thread_id: string
  interrupt_type: 'hitl1' | 'hitl2' | 'conflict'
  payload: HITL1Payload | HITL2Payload | ConflictMediationPayload
  validation_errors: string[]
}

export interface SseTokenDeltaEvent {
  type: 'token_delta'
  seq: number | null
  run_id: string
  thread_id: string
  delta: string
}

export interface SseItineraryUpdatedEvent {
  type: 'itinerary_updated'
  seq: number | null
  run_id: string
  thread_id: string
  itinerary: TripItinerary
  is_skeleton?: boolean
  is_noop?: boolean
  noop_notice?: string
}

export interface SseTraceCompletedEvent {
  type: 'trace_completed'
  seq: number | null
  run_id: string
  thread_id: string
  status: TripStatus
  trace: RunTraceSummary
}

export interface SseErrorEvent {
  type: 'error'
  seq: number | null
  run_id: string
  thread_id: string
  code: string
  message: string
  recoverable: boolean
}

export interface SseRunCancelledEvent {
  type: 'run_cancelled'
  seq: number | null
  run_id: string
  thread_id: string
}

export type SseEvent =
  | SseRunStartedEvent
  | SseHeartbeatEvent
  | SseNodeUpdateEvent
  | SseHitlInterruptEvent
  | SseTokenDeltaEvent
  | SseItineraryUpdatedEvent
  | SseTraceCompletedEvent
  | SseErrorEvent
  | SseRunCancelledEvent
