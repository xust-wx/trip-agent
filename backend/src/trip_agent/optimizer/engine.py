"""Unified itinerary optimizer, bounded repair, partial replanning, and baselines."""

from __future__ import annotations

import datetime as dt
import logging
import re
import time
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from trip_agent.mcp_client import MapService
from trip_agent.mcp_client.amap_mcp import AMapAPIError
from trip_agent.mcp_client.mock_provider import MockMapProvider, _estimate_leg
from trip_agent.optimizer.clustering import (
    PACE_CAPACITY_MIN,
    DayContext,
    _day_capacity_minutes,
    cluster_pois_into_days,
)
from trip_agent.optimizer.critic import (
    estimate_trip_cost,
    evaluate_itinerary,
    suggest_budget_downgrade,
)
from trip_agent.optimizer.hotel_anchor import select_or_enrich_hotels
from trip_agent.optimizer.meals import (
    DINNER_WINDOW,
    LUNCH_WINDOW,
    filter_restaurants_by_dietary,
    insert_meals_into_day,
)
from trip_agent.optimizer.tsptw import DistanceFn, solve_day_tsptw
from trip_agent.schemas import (
    BaselineMetrics,
    ConstraintViolation,
    DayPlan,
    EditPatch,
    GeoPoint,
    GroundedPOI,
    ItineraryMetrics,
    PaceMode,
    PaceVariantOption,
    POICandidate,
    ScheduledStop,
    TransitLeg,
    TransportMode,
    TripItinerary,
    TripRequest,
    UnscheduledPOI,
    UnscheduledReason,
    WeatherDay,
)

logger = logging.getLogger(__name__)

_MAX_REPAIR_ROUNDS = 2
_RETURN_BUFFER_MIN = 90
_MAX_DAY_MINUTE = 1440
_SHORTENED_RAIN_DURATION_MIN = 90
_EMPTY_DAY_FALLBACK_THEME = "城市漫游与美食探索"

_LegSource = Literal["amap_mcp", "mock", "haversine_fallback"]


class OptimizationResult(BaseModel):
    """Output bundle returned by full optimization and partial replanning."""

    itinerary: TripItinerary
    repair_rounds: int = 0
    elapsed_ms: float = 0.0
    matrix_is_estimated: bool = False
    attraction_transit_min: int = 0
    replan_noop_notice: str = ""


class RepairStepOutcome(BaseModel):
    """Single bounded repair step outcome for graph-level Critic loops."""

    changed: bool
    new_hotel: GroundedPOI | None = None
    working_buckets: list[list[GroundedPOI]] = Field(default_factory=list)
    banned_restaurant_ids: list[str] = Field(default_factory=list)


_PARENS_RE = re.compile(r"[（(]([^）)]+)[）)]")


def _normalize_token(text: str) -> str:
    return "".join(text.split()).lower()


def _poi_matches_token(poi: GroundedPOI, norm_token: str) -> bool:
    if not norm_token:
        return False
    norm_no_parens = _normalize_token(_PARENS_RE.sub("", norm_token))
    meta = poi.raw_metadata or {}
    candidates = [
        _normalize_token(poi.poi_id),
        _normalize_token(poi.name),
        _normalize_token(_PARENS_RE.sub("", poi.name)),
        _normalize_token(str(meta.get("must_visit_alias") or "")),
        _normalize_token(str(meta.get("rewritten_from") or "")),
    ]
    for cand in candidates:
        if not cand:
            continue
        if norm_token == cand or (norm_no_parens and norm_no_parens == cand):
            return True
        if len(norm_token) >= 2 and (norm_token in cand or (len(cand) >= 2 and cand in norm_token)):
            return True
        if len(norm_no_parens) >= 2 and (
            norm_no_parens in cand or (len(cand) >= 2 and cand in norm_no_parens)
        ):
            return True
    return False


def _is_must_visit(poi: GroundedPOI, must_tokens: list[str]) -> bool:
    return any(_poi_matches_token(poi, token) for token in must_tokens)


def _resolve_must_visit_ids(pois: list[GroundedPOI], must_visit: list[str]) -> set[str]:
    tokens = [_normalize_token(m) for m in must_visit if m.strip()]
    if not tokens:
        return set()
    return {p.poi_id for p in pois if _is_must_visit(p, tokens)}


def _dedup_pois(pois: list[GroundedPOI]) -> list[GroundedPOI]:
    by_id: dict[str, GroundedPOI] = {}
    order: list[str] = []
    for poi in pois:
        existing = by_id.get(poi.poi_id)
        if existing is None:
            by_id[poi.poi_id] = poi
            order.append(poi.poi_id)
        elif poi.priority > existing.priority:
            by_id[poi.poi_id] = poi
    return [by_id[pid] for pid in order]


def _day_effective_end(request: TripRequest, day_index: int) -> int:
    if day_index == request.days and request.return_departure_minute is not None:
        return min(request.day_end_minute, request.return_departure_minute - _RETURN_BUFFER_MIN)
    return request.day_end_minute


def _day_end_anchor(
    request: TripRequest,
    day_index: int,
    hotel_anchor: GroundedPOI | None,
    return_hub_poi: GroundedPOI | None,
) -> GroundedPOI | None:
    if day_index == request.days and (
        request.return_departure_minute is not None or return_hub_poi is not None
    ):
        return return_hub_poi or hotel_anchor
    return hotel_anchor


def _build_day_contexts(
    request: TripRequest,
    weather: list[WeatherDay],
    indoor_only_days: set[int] | None = None,
) -> list[DayContext]:
    start_date = dt.date.fromisoformat(request.start_date)
    weather_by_date = {w.date: w for w in weather}
    indoor_set = indoor_only_days or set()
    contexts: list[DayContext] = []
    for idx in range(request.days):
        day_index = idx + 1
        d_obj = start_date + dt.timedelta(days=idx)
        d_str = d_obj.isoformat()
        w_day = weather_by_date.get(d_str)
        eff_end = max(0, _day_effective_end(request, day_index))
        contexts.append(
            DayContext(
                day_index=day_index,
                date=d_str,
                weekday=d_obj.weekday(),
                is_rainy=bool(w_day.is_rainy) if w_day is not None else False,
                indoor_only=(day_index in indoor_set),
                day_end_minute=eff_end,
            )
        )
    return contexts


def _make_distance_fn(
    dist_matrix: list[list[int]],
    dur_matrix: list[list[int]],
    index_map: dict[str, int],
    mode: TransportMode,
) -> DistanceFn:
    def _dist(a: GroundedPOI, b: GroundedPOI) -> tuple[int, int]:
        if a.poi_id == b.poi_id:
            return 0, 0
        ia = index_map.get(a.poi_id)
        ib = index_map.get(b.poi_id)
        if ia is not None and ib is not None:
            return dist_matrix[ia][ib], dur_matrix[ia][ib]
        return _estimate_leg(a.location, b.location, mode)

    return _dist


async def _resolve_weather(
    map_service: MapService,
    city: str,
    weather: list[WeatherDay] | None,
) -> list[WeatherDay]:
    if weather is not None:
        return list(weather)
    try:
        return await map_service.get_weather(city)
    except (AMapAPIError, httpx.HTTPError, TimeoutError, RuntimeError, OSError) as exc:
        logger.warning("Weather lookup failed for %s: %s", city, exc)
        return []


async def _resolve_return_hub(
    map_service: MapService,
    request: TripRequest,
    return_hub_poi: GroundedPOI | None,
) -> GroundedPOI | None:
    if return_hub_poi is not None:
        return return_hub_poi
    if not request.return_hub or not request.return_hub.strip():
        return None
    try:
        hits = await map_service.search_poi(keywords=request.return_hub, city=request.destination)
        if not hits:
            return None
        return await map_service._raw_to_grounded(
            hits[0],
            city=request.destination,
            fallback_category="other",
            duration_min=20,
        )
    except (AMapAPIError, httpx.HTTPError, TimeoutError, RuntimeError, OSError, ValueError) as exc:
        logger.warning("Return hub grounding failed for %s: %s", request.return_hub, exc)
        return None


async def _resolve_single_hotel_by_name(
    map_service: MapService,
    hotel_name: str,
    city: str,
    candidate_hotels: list[GroundedPOI],
) -> GroundedPOI | None:
    token = _normalize_token(hotel_name)
    for hotel in candidate_hotels:
        if hotel.poi_id == hotel_name.strip() or _normalize_token(hotel.name) == token:
            return hotel
    for hotel in candidate_hotels:
        if _poi_matches_token(hotel, token):
            return hotel
    try:
        hits = await map_service.search_poi(keywords=hotel_name, city=city)
    except (AMapAPIError, httpx.HTTPError, TimeoutError, RuntimeError, OSError) as exc:
        logger.warning("Hotel search failed for %s: %s", hotel_name, exc)
        return None
    for raw in hits[:5]:
        grounded = await map_service._raw_to_grounded(
            raw, city=city, fallback_category="hotel", duration_min=30
        )
        if grounded is not None and grounded.category == "hotel":
            return grounded
    if hits:
        return await map_service._raw_to_grounded(
            hits[0], city=city, fallback_category="hotel", duration_min=30
        )
    return None


async def _resolve_hotel_pool_and_anchor(
    map_service: MapService,
    request: TripRequest,
    active_pois: list[GroundedPOI],
    hotels: list[GroundedPOI] | None,
    selected_hotel: GroundedPOI | None,
) -> tuple[list[GroundedPOI], GroundedPOI | None]:
    if hotels is not None:
        pool = _dedup_pois(hotels)
    else:
        pool = await map_service.search_category_pois(request.destination, "hotel", limit=6)

    if selected_hotel is not None:
        pool = _dedup_pois([selected_hotel, *pool])
        return pool, selected_hotel

    if request.hotel_name and request.hotel_name.strip():
        matched = await _resolve_single_hotel_by_name(
            map_service, request.hotel_name, request.destination, pool
        )
        if matched is not None:
            pool = _dedup_pois([matched, *pool])
            return pool, matched

    ranked = await select_or_enrich_hotels(
        map_service=map_service,
        pois=active_pois,
        candidate_hotels=pool,
        city=request.destination,
        budget_cny=request.budget_cny,
        days=request.days,
        budget_scope=request.budget_scope,
        traveler_count=request.traveler_count,
    )
    anchor = ranked[0] if ranked else None
    return ranked, anchor


async def _resolve_restaurants(
    map_service: MapService,
    city: str,
    restaurants: list[GroundedPOI] | None,
) -> list[GroundedPOI]:
    if restaurants is not None:
        return _dedup_pois(restaurants)
    return await map_service.search_category_pois(city, "food", limit=10)


class _MatrixBackedRouteProxy:
    """Request-scoped proxy reusing core matrix legs and memoizing get_route calls."""

    def __init__(
        self,
        map_service: MapService,
        core_pois: list[GroundedPOI],
        dist_matrix: list[list[int]],
        dur_matrix: list[list[int]],
        index_map: dict[str, int],
        leg_source: _LegSource,
        matrix_is_estimated: bool,
    ) -> None:
        self._inner = map_service
        self._dist_matrix = dist_matrix
        self._dur_matrix = dur_matrix
        self._leg_source = leg_source
        self._matrix_is_estimated = matrix_is_estimated
        self._coord_to_idx: dict[str, int] = {
            poi.location.to_amap_str(): index_map[poi.poi_id]
            for poi in core_pois
            if poi.poi_id in index_map
        }
        self._route_memo: dict[tuple[str, str, TransportMode, str], TransitLeg] = {}

    def update_matrix(
        self,
        core_pois: list[GroundedPOI],
        dist_matrix: list[list[int]],
        dur_matrix: list[list[int]],
        index_map: dict[str, int],
        leg_source: _LegSource,
        matrix_is_estimated: bool,
    ) -> None:
        self._dist_matrix = dist_matrix
        self._dur_matrix = dur_matrix
        self._leg_source = leg_source
        self._matrix_is_estimated = matrix_is_estimated
        self._coord_to_idx = {
            poi.location.to_amap_str(): index_map[poi.poi_id]
            for poi in core_pois
            if poi.poi_id in index_map
        }
        self._route_memo.clear()

    async def get_route(
        self,
        origin: GeoPoint,
        destination: GeoPoint,
        mode: TransportMode,
        city: str = "",
    ) -> TransitLeg:
        orig_s = origin.to_amap_str()
        dest_s = destination.to_amap_str()
        key = (orig_s, dest_s, mode, city.strip())
        cached = self._route_memo.get(key)
        if cached is not None:
            return cached

        if not self._matrix_is_estimated:
            ia = self._coord_to_idx.get(orig_s)
            ib = self._coord_to_idx.get(dest_s)
            if ia is not None and ib is not None:
                leg = TransitLeg(
                    from_poi_id=orig_s,
                    to_poi_id=dest_s,
                    mode=mode,
                    distance_m=self._dist_matrix[ia][ib],
                    duration_min=self._dur_matrix[ia][ib],
                    polyline=[origin, destination],
                    source=self._leg_source,
                )
                self._route_memo[key] = leg
                return leg

        if self._can_bypass_mock_disk_cache():
            leg = await self._inner.provider.get_route(
                origin=origin, destination=destination, mode=mode, city=city
            )
        else:
            leg = await self._inner.get_route(
                origin=origin, destination=destination, mode=mode, city=city
            )
        self._route_memo[key] = leg
        return leg

    def _can_bypass_mock_disk_cache(self) -> bool:
        return (
            isinstance(self._inner.provider, MockMapProvider)
            and "get_route" not in vars(self._inner)
            and type(self._inner).get_route is MapService.get_route
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


async def _build_core_matrix(
    active_pois: list[GroundedPOI],
    hotel_anchor: GroundedPOI | None,
    return_hub_poi: GroundedPOI | None,
    map_service: MapService,
    mode: TransportMode,
) -> tuple[list[GroundedPOI], list[list[int]], list[list[int]], dict[str, int], _LegSource, bool]:
    """Build N×N matrix exclusively over attractions + anchored hotel + optional return hub."""
    entities: list[GroundedPOI] = list(active_pois)
    if hotel_anchor is not None:
        entities.append(hotel_anchor)
    if return_hub_poi is not None:
        entities.append(return_hub_poi)
    core_pois = _dedup_pois(entities)
    matrix_res = await map_service.build_travel_matrix_detailed(core_pois, mode)
    index_map = {p.poi_id: idx for idx, p in enumerate(core_pois)}
    return (
        core_pois,
        matrix_res.distance_m,
        matrix_res.duration_min,
        index_map,
        matrix_res.source,
        matrix_res.is_estimated,
    )


def _submatrix_duration(
    pois: list[GroundedPOI],
    dur_matrix: list[list[int]],
    index_map: dict[str, int],
) -> list[list[int]]:
    return [[dur_matrix[index_map[a.poi_id]][index_map[b.poi_id]] for b in pois] for a in pois]


def _day_theme(stops: list[ScheduledStop]) -> str:
    scenic_names = [s.poi.name for s in stops if s.meal_slot is None and s.poi.category != "food"]
    if not scenic_names:
        return _EMPTY_DAY_FALLBACK_THEME
    return " · ".join(scenic_names[:2])


def _compute_day_cost(request: TripRequest, day: DayPlan) -> float:
    return estimate_trip_cost(request, [day], hotel_anchor=None).land_cost_cny


async def _build_single_day_plan(
    request: TripRequest,
    day_ctx: DayContext,
    bucket: list[GroundedPOI],
    distance_fn: DistanceFn,
    leg_source: _LegSource,
    must_visit_ids: set[str],
    hotel_anchor: GroundedPOI | None,
    return_hub_poi: GroundedPOI | None,
    candidate_restaurants: list[GroundedPOI],
    used_restaurant_ids: set[str],
    map_service: MapService,
    meal_preference: str | None = None,
) -> tuple[DayPlan, list[GroundedPOI], list[str], int]:
    end_anchor = _day_end_anchor(request, day_ctx.day_index, hotel_anchor, return_hub_poi)
    eff_end = _day_effective_end(request, day_ctx.day_index)

    if not bucket:
        empty_day = DayPlan(
            day_index=day_ctx.day_index,
            date=day_ctx.date,
            weekday=day_ctx.weekday,
            theme=_EMPTY_DAY_FALLBACK_THEME,
            stops=[],
            total_transit_min=0,
            total_distance_m=0,
            estimated_cost_cny=0.0,
        )
        return empty_day, [], [], 0

    tsptw_res = solve_day_tsptw(
        pois=bucket,
        distance_fn=distance_fn,
        start_minute=request.day_start_minute,
        end_minute=eff_end,
        mode=request.transport_mode,
        start_anchor=hotel_anchor,
        end_anchor=end_anchor,
        leg_source=leg_source,
        must_visit_ids=must_visit_ids,
    )

    if not tsptw_res.stops:
        empty_day = DayPlan(
            day_index=day_ctx.day_index,
            date=day_ctx.date,
            weekday=day_ctx.weekday,
            theme=_EMPTY_DAY_FALLBACK_THEME,
            stops=[],
            total_transit_min=0,
            total_distance_m=0,
            estimated_cost_cny=0.0,
        )
        return empty_day, tsptw_res.dropped_pois, [], 0

    stops, total_transit_min, total_distance_m, meal_warnings = await insert_meals_into_day(
        day_stops=tsptw_res.stops,
        candidate_restaurants=candidate_restaurants,
        used_restaurant_ids=used_restaurant_ids,
        map_service=map_service,
        mode=request.transport_mode,
        city=request.destination,
        day_start_minute=request.day_start_minute,
        day_end_minute=eff_end,
        start_anchor=hotel_anchor,
        end_anchor=end_anchor,
        dietary_restrictions=request.dietary_restrictions,
        meal_preference=meal_preference,
    )
    day_plan = DayPlan(
        day_index=day_ctx.day_index,
        date=day_ctx.date,
        weekday=day_ctx.weekday,
        theme=_day_theme(stops),
        stops=stops,
        total_transit_min=total_transit_min,
        total_distance_m=total_distance_m,
        estimated_cost_cny=0.0,
    )
    day_plan.estimated_cost_cny = _compute_day_cost(request, day_plan)
    return day_plan, tsptw_res.dropped_pois, meal_warnings, tsptw_res.total_transit_min


async def _build_all_days(
    request: TripRequest,
    day_contexts: list[DayContext],
    buckets: list[list[GroundedPOI]],
    distance_fn: DistanceFn,
    leg_source: _LegSource,
    must_visit_ids: set[str],
    hotel_anchor: GroundedPOI | None,
    return_hub_poi: GroundedPOI | None,
    candidate_restaurants: list[GroundedPOI],
    map_service: MapService,
) -> tuple[list[DayPlan], list[GroundedPOI], list[str], int]:
    days: list[DayPlan] = []
    dropped_all: list[GroundedPOI] = []
    all_warnings: list[str] = []
    used_restaurants: set[str] = set()
    attraction_transit_min = 0

    for ctx, bucket in zip(day_contexts, buckets, strict=True):
        day_plan, dropped, warnings, core_transit = await _build_single_day_plan(
            request=request,
            day_ctx=ctx,
            bucket=bucket,
            distance_fn=distance_fn,
            leg_source=leg_source,
            must_visit_ids=must_visit_ids,
            hotel_anchor=hotel_anchor,
            return_hub_poi=return_hub_poi,
            candidate_restaurants=candidate_restaurants,
            used_restaurant_ids=used_restaurants,
            map_service=map_service,
        )
        days.append(day_plan)
        dropped_all.extend(dropped)
        all_warnings.extend(warnings)
        attraction_transit_min += core_transit
    return days, dropped_all, all_warnings, attraction_transit_min


def _poi_fits_day_window(
    poi: GroundedPOI,
    ctx: DayContext,
    day_start_minute: int,
) -> bool:
    if ctx.day_end_minute <= day_start_minute:
        return False
    earliest = max(day_start_minute, poi.open_window.open_minute)
    latest = min(ctx.day_end_minute, poi.open_window.close_minute)
    return earliest + poi.suggested_duration_min <= latest


def _find_best_target_day_for_poi(
    poi: GroundedPOI,
    src_idx: int,
    buckets: list[list[GroundedPOI]],
    day_contexts: list[DayContext],
    day_start_minute: int,
    require_non_rainy: bool = False,
) -> int | None:
    best_idx: int | None = None
    best_key: tuple[int, int, int, int, int] | None = None
    for idx, ctx in enumerate(day_contexts):
        if idx == src_idx:
            continue
        if ctx.weekday in poi.closed_weekdays:
            continue
        if ctx.indoor_only and not poi.indoor:
            continue
        if require_non_rainy and ctx.is_rainy and not poi.indoor:
            continue
        if not _poi_fits_day_window(poi, ctx, day_start_minute):
            continue
        available_span = ctx.day_end_minute - day_start_minute
        load = sum(p.suggested_duration_min for p in buckets[idx])
        fits_cap = 0 if load + poi.suggested_duration_min <= available_span else 1
        remaining_margin = available_span - load
        rain_pen = 1 if (ctx.is_rainy and not poi.indoor) else 0
        key = (rain_pen, fits_cap, -remaining_margin, len(buckets[idx]), idx)
        if best_key is None or key < best_key:
            best_key = key
            best_idx = idx
    return best_idx


def _try_move_or_swap_poi(
    poi: GroundedPOI,
    src_idx: int,
    buckets: list[list[GroundedPOI]],
    day_contexts: list[DayContext],
    must_tokens: list[str],
    day_start_minute: int,
    require_non_rainy: bool = False,
    prefer_indoor_swap: bool = False,
) -> bool:
    if prefer_indoor_swap:
        src_ctx = day_contexts[src_idx]
        src_avail = src_ctx.day_end_minute - day_start_minute
        src_load = sum(p.suggested_duration_min for p in buckets[src_idx])
        for dst_idx, dst_ctx in enumerate(day_contexts):
            if dst_idx == src_idx:
                continue
            if dst_ctx.weekday in poi.closed_weekdays:
                continue
            if dst_ctx.indoor_only and not poi.indoor:
                continue
            if require_non_rainy and dst_ctx.is_rainy and not poi.indoor:
                continue
            if not _poi_fits_day_window(poi, dst_ctx, day_start_minute):
                continue
            dst_avail = dst_ctx.day_end_minute - day_start_minute
            dst_load = sum(p.suggested_duration_min for p in buckets[dst_idx])
            for swap_cand in buckets[dst_idx]:
                if not swap_cand.indoor:
                    continue
                if src_ctx.weekday in swap_cand.closed_weekdays:
                    continue
                if src_ctx.indoor_only and not swap_cand.indoor:
                    continue
                if not _poi_fits_day_window(swap_cand, src_ctx, day_start_minute):
                    continue
                new_dst_load = (
                    dst_load - swap_cand.suggested_duration_min + poi.suggested_duration_min
                )
                new_src_load = (
                    src_load - poi.suggested_duration_min + swap_cand.suggested_duration_min
                )
                if new_dst_load > dst_avail or new_src_load > src_avail:
                    continue
                buckets[src_idx].remove(poi)
                buckets[dst_idx].remove(swap_cand)
                buckets[src_idx].append(swap_cand)
                buckets[dst_idx].append(poi)
                return True

    dst_idx = _find_best_target_day_for_poi(
        poi,
        src_idx,
        buckets,
        day_contexts,
        day_start_minute,
        require_non_rainy=require_non_rainy,
    )
    if dst_idx is None:
        return False
    buckets[src_idx].remove(poi)
    buckets[dst_idx].append(poi)
    return True


def _repair_day_closures(
    violations: list[ConstraintViolation],
    buckets: list[list[GroundedPOI]],
    day_contexts: list[DayContext],
    must_tokens: list[str],
    day_start_minute: int,
) -> bool:
    changed = False
    for v in violations:
        if v.code != "CLOSED_ON_WEEKDAY" or v.severity != "error" or v.day_index is None:
            continue
        src_idx = v.day_index - 1
        if not (0 <= src_idx < len(buckets)):
            continue
        weekday = day_contexts[src_idx].weekday
        poi = next(
            (
                p
                for p in buckets[src_idx]
                if weekday in p.closed_weekdays and (v.poi_name is None or p.name == v.poi_name)
            ),
            None,
        )
        if poi is None:
            continue
        if _try_move_or_swap_poi(
            poi, src_idx, buckets, day_contexts, must_tokens, day_start_minute
        ):
            changed = True
        elif not _is_must_visit(poi, must_tokens):
            buckets[src_idx].remove(poi)
            changed = True
    return changed


def _pick_unused_indoor_replacement(
    ctx: DayContext,
    active_pois: list[GroundedPOI],
    present_ids: set[str],
    day_start_minute: int,
) -> GroundedPOI | None:
    candidates = [
        p
        for p in active_pois
        if p.poi_id not in present_ids
        and p.indoor
        and p.category not in ("hotel", "food")
        and ctx.weekday not in p.closed_weekdays
        and _poi_fits_day_window(p, ctx, day_start_minute)
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda p: (-p.priority, -(p.rating or 0.0), p.poi_id))
    return candidates[0]


def _repair_rainy_outdoor(
    violations: list[ConstraintViolation],
    buckets: list[list[GroundedPOI]],
    day_contexts: list[DayContext],
    must_tokens: list[str],
    day_start_minute: int,
    active_pois: list[GroundedPOI] | None = None,
) -> bool:
    changed = False
    present_ids = {p.poi_id for bucket in buckets for p in bucket}
    rainy_days = sorted(
        {
            v.day_index - 1
            for v in violations
            if v.code == "RAINY_OUTDOOR_CONFLICT" and v.severity == "error" and v.day_index
        }
    )
    for src_idx in rainy_days:
        if not (0 <= src_idx < len(buckets)):
            continue
        ctx = day_contexts[src_idx]
        outdoor_pois = [p for p in buckets[src_idx] if not p.indoor and p.category != "food"]
        outdoor_pois.sort(
            key=lambda p: (
                1 if _is_must_visit(p, must_tokens) else 0,
                p.priority,
                -p.suggested_duration_min,
                p.poi_id,
            )
        )
        for poi in outdoor_pois:
            total_out = sum(
                p.suggested_duration_min
                for p in buckets[src_idx]
                if not p.indoor and p.category != "food"
            )
            if total_out < 120:
                break
            if _try_move_or_swap_poi(
                poi,
                src_idx,
                buckets,
                day_contexts,
                must_tokens,
                day_start_minute,
                require_non_rainy=True,
                prefer_indoor_swap=True,
            ):
                changed = True
                continue

            if active_pois:
                indoor_rep = _pick_unused_indoor_replacement(
                    ctx, active_pois, present_ids, day_start_minute
                )
                if indoor_rep is not None:
                    pos = buckets[src_idx].index(poi)
                    buckets[src_idx][pos] = indoor_rep
                    present_ids.discard(poi.poi_id)
                    present_ids.add(indoor_rep.poi_id)
                    changed = True
                    continue

            if not _is_must_visit(poi, must_tokens):
                if len(buckets[src_idx]) > 1:
                    buckets[src_idx].remove(poi)
                    present_ids.discard(poi.poi_id)
                    changed = True
                elif poi.suggested_duration_min >= 120:
                    pos = buckets[src_idx].index(poi)
                    buckets[src_idx][pos] = poi.model_copy(
                        update={"suggested_duration_min": _SHORTENED_RAIN_DURATION_MIN}
                    )
                    changed = True
    return changed


def _backfill_empty_buckets(
    buckets: list[list[GroundedPOI]],
    active_pois: list[GroundedPOI],
    day_contexts: list[DayContext],
    must_tokens: list[str],
    day_start_minute: int,
    pace: PaceMode | None = None,
) -> bool:
    """当存在空天且有合适景点或多余天站点时进行补位，防止无故生成空天并遵守容量上限。"""
    changed = False
    present_ids = {p.poi_id for bucket in buckets for p in bucket}

    for idx, ctx in enumerate(day_contexts):
        if buckets[idx] or (ctx.day_end_minute - day_start_minute) < 60:
            continue
        day_cap = _day_capacity_minutes(ctx, pace) if pace is not None else 10**6

        unused_cands = [
            p
            for p in active_pois
            if p.poi_id not in present_ids
            and p.category not in ("hotel", "food")
            and ctx.weekday not in p.closed_weekdays
            and not (ctx.indoor_only and not p.indoor)
            and _poi_fits_day_window(p, ctx, day_start_minute)
        ]
        if unused_cands:
            unused_cands.sort(
                key=lambda p: (
                    0 if p.suggested_duration_min <= day_cap else 1,
                    0 if (not ctx.is_rainy or p.indoor) else 1,
                    -p.priority,
                    -(p.rating or 0.0),
                    p.poi_id,
                )
            )
            chosen = unused_cands[0]
            if ctx.is_rainy and not chosen.indoor and chosen.suggested_duration_min >= 120:
                chosen = chosen.model_copy(
                    update={"suggested_duration_min": _SHORTENED_RAIN_DURATION_MIN}
                )
            buckets[idx].append(chosen)
            present_ids.add(chosen.poi_id)
            changed = True
            continue

        donor_order = sorted(
            (d for d in range(len(buckets)) if len(buckets[d]) >= 2),
            key=lambda d: (-len(buckets[d]), d),
        )
        moved = False
        for donor_idx in donor_order:
            movable = [
                p
                for p in buckets[donor_idx]
                if p.category not in ("hotel", "food")
                and ctx.weekday not in p.closed_weekdays
                and not (ctx.indoor_only and not p.indoor)
                and _poi_fits_day_window(p, ctx, day_start_minute)
            ]
            if not movable:
                continue
            movable.sort(
                key=lambda p: (
                    0 if p.suggested_duration_min <= day_cap else 1,
                    0 if (not ctx.is_rainy or p.indoor) else 1,
                    1 if _is_must_visit(p, must_tokens) else 0,
                    p.priority,
                    p.poi_id,
                )
            )
            donor_poi = movable[0]
            buckets[donor_idx].remove(donor_poi)
            pushed = (
                donor_poi.model_copy(
                    update={"suggested_duration_min": _SHORTENED_RAIN_DURATION_MIN}
                )
                if (
                    ctx.is_rainy
                    and not donor_poi.indoor
                    and donor_poi.suggested_duration_min >= 120
                )
                else donor_poi
            )
            buckets[idx].append(pushed)
            moved = True
            changed = True
            break
        _ = moved

    return changed


def _enforce_pace_day_capacity(
    buckets: list[list[GroundedPOI]],
    day_contexts: list[DayContext],
    pace: PaceMode,
    must_tokens: list[str],
    day_start_minute: int,
) -> list[UnscheduledPOI]:
    """按节奏档位强制执行每日景点时长上限：先跨天均衡迁移，放不下则移入未安排备选池。"""
    dropped: list[UnscheduledPOI] = []

    for src_idx in range(len(buckets)):
        day_cap = _day_capacity_minutes(day_contexts[src_idx], pace)
        while len(buckets[src_idx]) > 1:
            total_min = sum(p.suggested_duration_min for p in buckets[src_idx])
            if total_min <= day_cap:
                break
            optional = [p for p in buckets[src_idx] if not _is_must_visit(p, must_tokens)]
            if not optional:
                break
            victim = min(optional, key=lambda p: (p.priority, -p.suggested_duration_min, p.poi_id))

            target_idx: int | None = None
            best_load: tuple[int, int, int] | None = None
            for dst_idx, dst_ctx in enumerate(day_contexts):
                if dst_idx == src_idx:
                    continue
                if dst_ctx.weekday in victim.closed_weekdays:
                    continue
                if dst_ctx.indoor_only and not victim.indoor:
                    continue
                if dst_ctx.is_rainy and not victim.indoor:
                    continue
                if not _poi_fits_day_window(victim, dst_ctx, day_start_minute):
                    continue
                dst_cap = _day_capacity_minutes(dst_ctx, pace)
                dst_load = sum(p.suggested_duration_min for p in buckets[dst_idx])
                if dst_load + victim.suggested_duration_min > dst_cap:
                    continue
                cand_key = (len(buckets[dst_idx]), dst_load, dst_idx)
                if best_load is None or cand_key < best_load:
                    best_load = cand_key
                    target_idx = dst_idx

            buckets[src_idx].remove(victim)
            if target_idx is not None:
                buckets[target_idx].append(victim)
            else:
                dropped.append(
                    UnscheduledPOI(
                        poi=victim,
                        reason="capacity_limit",
                        reason_detail=(
                            f"第 {day_contexts[src_idx].day_index} 天节奏容量上限为 "
                            f"{day_cap} 分钟，未能并入其余天次，暂移入备选池"
                        ),
                    )
                )

    return dropped


def _classify_tsptw_dropped(
    poi: GroundedPOI,
    day_contexts: list[DayContext],
    request: TripRequest,
) -> tuple[UnscheduledReason, str]:
    available_days = [
        ctx for ctx in day_contexts if (ctx.day_end_minute - request.day_start_minute) >= 60
    ]
    if available_days and all(ctx.weekday in poi.closed_weekdays for ctx in available_days):
        return "closed_day", "行程所选日期均为该景点闭馆日，暂无法排入"
    last_ctx = next((ctx for ctx in day_contexts if ctx.day_index == request.days), None)
    if (
        request.return_departure_minute is not None
        and last_ctx is not None
        and not _poi_fits_day_window(poi, last_ctx, request.day_start_minute)
    ):
        return "return_buffer", "受返程交通 90 分钟缓冲与当日营业时间窗限制未能排入"
    return "time_window", "因当日游览总时长或开放时间窗约束未能排入正日程"


def _repair_missing_must_visit(
    violations: list[ConstraintViolation],
    active_pois: list[GroundedPOI],
    buckets: list[list[GroundedPOI]],
    day_contexts: list[DayContext],
    must_tokens: list[str],
    day_start_minute: int,
) -> bool:
    changed = False
    present_ids = {p.poi_id for b in buckets for p in b}
    for v in violations:
        if v.code != "MUST_VISIT_MISSING" or v.severity != "error" or not v.poi_name:
            continue
        token = _normalize_token(v.poi_name)
        target = next((p for p in active_pois if _poi_matches_token(p, token)), None)
        if target is None or target.poi_id in present_ids:
            continue
        dst_idx = _find_best_target_day_for_poi(target, -1, buckets, day_contexts, day_start_minute)
        if dst_idx is None:
            # Fallback only across days whose remaining span is most capable of holding target.
            dst_idx = min(
                range(len(buckets)),
                key=lambda i: (
                    0 if _poi_fits_day_window(target, day_contexts[i], day_start_minute) else 1,
                    -(
                        day_contexts[i].day_end_minute
                        - day_start_minute
                        - sum(p.suggested_duration_min for p in buckets[i])
                    ),
                    len(buckets[i]),
                    i,
                ),
            )
        # Drop lowest-priority optional attraction in destination day if space is tight.
        opt_in_dst = [p for p in buckets[dst_idx] if not _is_must_visit(p, must_tokens)]
        if opt_in_dst:
            victim = min(
                opt_in_dst, key=lambda p: (p.priority, -p.suggested_duration_min, p.poi_id)
            )
            buckets[dst_idx].remove(victim)
            present_ids.discard(victim.poi_id)
        buckets[dst_idx].append(target)
        present_ids.add(target.poi_id)
        changed = True
    return changed


def _repair_day_overtime_or_window(
    violations: list[ConstraintViolation],
    buckets: list[list[GroundedPOI]],
    day_contexts: list[DayContext],
    must_tokens: list[str],
    day_start_minute: int,
) -> bool:
    changed = False
    target_days = sorted(
        {
            v.day_index - 1
            for v in violations
            if v.code in ("DAY_OVERTIME", "OUTSIDE_OPEN_WINDOW")
            and v.severity == "error"
            and v.day_index
        }
    )
    for src_idx in target_days:
        if not (0 <= src_idx < len(buckets)):
            continue
        optional = [p for p in buckets[src_idx] if not _is_must_visit(p, must_tokens)]
        if not optional:
            continue
        victim = min(optional, key=lambda p: (p.priority, -p.suggested_duration_min, p.poi_id))
        if not _try_move_or_swap_poi(
            victim, src_idx, buckets, day_contexts, must_tokens, day_start_minute
        ):
            buckets[src_idx].remove(victim)
        changed = True
    return changed


def _extract_scenic_buckets(days: list[DayPlan]) -> list[list[GroundedPOI]]:
    return [
        [s.poi for s in day.stops if s.meal_slot is None and s.poi.category != "food"]
        for day in days
    ]


def _buckets_signature(
    hotel: GroundedPOI | None,
    banned_restaurants: set[str],
    buckets: list[list[GroundedPOI]],
) -> tuple[str | None, frozenset[str], tuple[tuple[tuple[str, int], ...], ...]]:
    return (
        hotel.poi_id if hotel else None,
        frozenset(banned_restaurants),
        tuple(tuple((p.poi_id, p.suggested_duration_min) for p in bucket) for bucket in buckets),
    )


def _simulate_baseline_days(
    request: TripRequest,
    day_buckets: list[list[GroundedPOI]],
    hotel_anchor: GroundedPOI | None,
    index_map: dict[str, int],
    dist_matrix: list[list[int]],
    dur_matrix: list[list[int]],
) -> list[DayPlan]:
    """Simulate DayPlan sequence without time-window/weekday repair for fair baseline scoring."""
    start_date = dt.date.fromisoformat(request.start_date)
    leg_fn = _make_distance_fn(dist_matrix, dur_matrix, index_map, request.transport_mode)
    days: list[DayPlan] = []

    for idx, bucket in enumerate(day_buckets):
        day_index = idx + 1
        d_obj = start_date + dt.timedelta(days=idx)
        cur_time = request.day_start_minute
        total_transit = 0
        total_dist = 0
        stops: list[ScheduledStop] = []
        prev_poi = hotel_anchor

        for poi in bucket:
            if prev_poi is not None:
                d_m, d_min = leg_fn(prev_poi, poi)
                leg: TransitLeg | None = TransitLeg(
                    from_poi_id=prev_poi.poi_id,
                    to_poi_id=poi.poi_id,
                    mode=request.transport_mode,
                    distance_m=d_m,
                    duration_min=d_min,
                    source="mock",
                )
            else:
                d_m, d_min = 0, 0
                leg = None

            raw_arr = cur_time + d_min
            wait = max(0, poi.open_window.open_minute - raw_arr)
            raw_dep = raw_arr + wait + poi.suggested_duration_min
            arr = min(_MAX_DAY_MINUTE, max(0, raw_arr))
            dep = min(_MAX_DAY_MINUTE, max(arr, raw_dep))

            stops.append(
                ScheduledStop(
                    poi=poi,
                    arrival_minute=arr,
                    departure_minute=dep,
                    wait_minute=wait,
                    transit_from_prev=leg,
                )
            )
            cur_time = dep
            total_transit += d_min
            total_dist += d_m
            prev_poi = poi

        if bucket and hotel_anchor is not None:
            ret_m, ret_min = leg_fn(bucket[-1], hotel_anchor)
            total_transit += ret_min
            total_dist += ret_m

        day_plan = DayPlan(
            day_index=day_index,
            date=d_obj.isoformat(),
            weekday=d_obj.weekday(),
            theme=_day_theme(stops),
            stops=stops,
            total_transit_min=total_transit,
            total_distance_m=total_dist,
            estimated_cost_cny=0.0,
        )
        day_plan.estimated_cost_cny = _compute_day_cost(request, day_plan)
        days.append(day_plan)

    return days


def _recall_buckets(pois: list[GroundedPOI], num_days: int) -> list[list[GroundedPOI]]:
    if num_days <= 0:
        return []
    if not pois:
        return [[] for _ in range(num_days)]
    base, rem = divmod(len(pois), num_days)
    buckets: list[list[GroundedPOI]] = []
    pos = 0
    for idx in range(num_days):
        count = base + (1 if idx < rem else 0)
        buckets.append(list(pois[pos : pos + count]))
        pos += count
    return buckets


def _greedy_nn_buckets(
    pois: list[GroundedPOI],
    request: TripRequest,
    hotel_anchor: GroundedPOI | None,
    index_map: dict[str, int],
    dist_matrix: list[list[int]],
    dur_matrix: list[list[int]],
) -> list[list[GroundedPOI]]:
    num_days = request.days
    if num_days <= 0:
        return []
    if not pois:
        return [[] for _ in range(num_days)]

    leg_fn = _make_distance_fn(dist_matrix, dur_matrix, index_map, request.transport_mode)
    cap = PACE_CAPACITY_MIN[request.pace]
    remaining = list(pois)
    buckets: list[list[GroundedPOI]] = [[] for _ in range(num_days)]

    for day_idx in range(num_days):
        if not remaining:
            break
        cur = hotel_anchor
        visit_sum = 0
        rem_days_after = num_days - 1 - day_idx
        while remaining:
            if day_idx < num_days - 1:
                min_reserve = rem_days_after if len(pois) >= num_days else 0
                if buckets[day_idx] and len(remaining) <= min_reserve:
                    break
            if cur is None:
                chosen = remaining[0]
            else:
                chosen = min(
                    remaining,
                    key=lambda p: (leg_fn(cur, p)[1], leg_fn(cur, p)[0], p.poi_id),
                )
            if (
                day_idx < num_days - 1
                and buckets[day_idx]
                and visit_sum + chosen.suggested_duration_min > cap
            ):
                break
            remaining.remove(chosen)
            buckets[day_idx].append(chosen)
            visit_sum += chosen.suggested_duration_min
            cur = chosen

    return buckets


def _score_baseline(
    name: str,
    request: TripRequest,
    baseline_days: list[DayPlan],
    hotel_anchor: GroundedPOI | None,
    weather: list[WeatherDay],
) -> BaselineMetrics:
    total_transit = sum(d.total_transit_min for d in baseline_days)
    all_stops = [s for d in baseline_days for s in d.stops]
    total_stops = len(all_stops)
    avg_transit = round(total_transit / total_stops, 2) if total_stops > 0 else 0.0
    violations = evaluate_itinerary(request, baseline_days, weather, hotel_anchor=hotel_anchor)
    grounded = (
        round(sum(1 for s in all_stops if bool(s.poi.poi_id)) / total_stops, 4)
        if total_stops > 0
        else 0.0
    )
    return BaselineMetrics(
        baseline_name=name,
        total_transit_min=total_transit,
        avg_transit_per_stop_min=avg_transit,
        violation_count=len(violations),
        grounded_rate=grounded,
    )


def compute_baselines(
    request: TripRequest,
    pois: list[GroundedPOI],
    dist_matrix: list[list[int]],
    dur_matrix: list[list[int]],
    index_map: dict[str, int],
    hotel_anchor: GroundedPOI | None,
    weather: list[WeatherDay],
) -> list[BaselineMetrics]:
    """Compute fair greedy_nearest_neighbor and recall_order baselines on the same attractions."""
    unique_pois = _dedup_pois(pois)
    greedy_buckets = _greedy_nn_buckets(
        unique_pois, request, hotel_anchor, index_map, dist_matrix, dur_matrix
    )
    greedy_days = _simulate_baseline_days(
        request, greedy_buckets, hotel_anchor, index_map, dist_matrix, dur_matrix
    )
    recall_buckets = _recall_buckets(unique_pois, request.days)
    recall_days = _simulate_baseline_days(
        request, recall_buckets, hotel_anchor, index_map, dist_matrix, dur_matrix
    )
    return [
        _score_baseline("greedy_nearest_neighbor", request, greedy_days, hotel_anchor, weather),
        _score_baseline("recall_order", request, recall_days, hotel_anchor, weather),
    ]


def _default_map_source(mode: str) -> dict[str, str]:
    if mode == "amap_mcp":
        return {
            "type": "map",
            "provider": mode,
            "title": "高德地图开放平台 POI 与路径规划数据",
            "url": "https://lbs.amap.com/",
        }
    return {
        "type": "map",
        "provider": mode,
        "title": "TripAgent 内置国内 6 城真值地理与路网演示数据",
        "url": "",
    }


def _compute_metrics(
    days: list[DayPlan],
    violations: list[ConstraintViolation],
    baselines: list[BaselineMetrics],
    grounded_count: int,
    total_candidates: int | None,
    attraction_transit_min: int | None = None,
    request: TripRequest | None = None,
    hotel_anchor: GroundedPOI | None = None,
) -> ItineraryMetrics:
    eff_total_cand = total_candidates if total_candidates is not None else grounded_count
    eff_total_cand = max(eff_total_cand, grounded_count)
    poi_grounded_rate = round(grounded_count / eff_total_cand, 4) if eff_total_cand > 0 else 1.0

    all_stops = [s for d in days for s in d.stops]
    total_stops = len(all_stops)
    itinerary_grounded = (
        round(sum(1 for s in all_stops if bool(s.poi.poi_id)) / total_stops, 4)
        if total_stops > 0
        else 1.0
    )

    total_transit = sum(d.total_transit_min for d in days)
    avg_transit = round(total_transit / total_stops, 2) if total_stops > 0 else 0.0
    total_dist_km = round(sum(d.total_distance_m for d in days) / 1000.0, 2)

    core_transit = attraction_transit_min if attraction_transit_min is not None else total_transit
    recall_b = next((b for b in baselines if b.baseline_name == "recall_order"), None)
    base_transit = recall_b.total_transit_min if recall_b is not None else None
    if base_transit is not None and base_transit > 0:
        saved_pct = round(((base_transit - core_transit) / base_transit) * 100.0, 2)
    elif base_transit == 0 and core_transit == 0:
        saved_pct = 0.0
    else:
        saved_pct = None

    hotel_cost = 0.0
    ticket_cost = 0.0
    meal_cost = 0.0
    transit_cost = 0.0
    land_total = 0.0
    if request is not None:
        breakdown = estimate_trip_cost(request, days, hotel_anchor=hotel_anchor)
        hotel_cost = breakdown.hotel_cost_cny
        ticket_cost = breakdown.ticket_cost_cny
        meal_cost = breakdown.meal_cost_cny
        transit_cost = breakdown.transit_cost_cny
        land_total = breakdown.land_cost_cny

    return ItineraryMetrics(
        total_candidates=eff_total_cand,
        grounded_count=grounded_count,
        poi_grounded_rate=poi_grounded_rate,
        itinerary_grounded_rate=itinerary_grounded,
        total_transit_min=total_transit,
        core_transit_min=core_transit,
        avg_transit_per_stop_min=avg_transit,
        total_distance_km=total_dist_km,
        violation_count=len(violations),
        baseline_transit_min=base_transit,
        transit_saved_percent=saved_pct,
        estimated_hotel_cost_cny=hotel_cost,
        estimated_ticket_cost_cny=ticket_cost,
        estimated_meal_cost_cny=meal_cost,
        estimated_transit_cost_cny=transit_cost,
        estimated_land_total_cny=land_total,
        baselines=baselines,
    )


def _build_summary_markdown(
    request: TripRequest,
    hotel_anchor: GroundedPOI | None,
    days: list[DayPlan],
    violations: list[ConstraintViolation],
    warnings: list[str],
) -> str:
    lines = [f"# {request.destination} {request.days}日行程规划（{request.start_date} 出发）"]
    if hotel_anchor is not None:
        lines.append(f"- 锚定酒店：{hotel_anchor.name}")
    for day in days:
        names = " -> ".join(s.poi.name for s in day.stops) or "周边街区漫游与本地美食探索"
        date_str = day.date or ""
        lines.append(
            f"- 第 {day.day_index} 天（{date_str}）：{names}（通勤 {day.total_transit_min} min）"
        )
    if violations:
        lines.append("- 约束提示：" + "；".join(v.message for v in violations[:3]))
    if warnings:
        lines.append("- 餐食调度提示：" + "；".join(warnings[:3]))
    return "\n".join(lines)


def compute_single_repair_step(
    request: TripRequest,
    days: list[DayPlan],
    violations: list[ConstraintViolation],
    active_pois: list[GroundedPOI],
    weather_days: list[WeatherDay],
    current_hotel: GroundedPOI | None,
    candidate_hotels: list[GroundedPOI],
    candidate_restaurants: list[GroundedPOI],
    banned_restaurant_ids: set[str] | list[str] | None = None,
    dur_matrix: list[list[int]] | None = None,
    index_map: dict[str, int] | None = None,
    working_buckets: list[list[GroundedPOI]] | None = None,
) -> RepairStepOutcome:
    """Execute one bounded local repair step from Critic error violations."""
    buckets = (
        [list(bucket) for bucket in working_buckets]
        if working_buckets is not None
        else _extract_scenic_buckets(days)
    )
    banned_set: set[str] = set(banned_restaurant_ids or ())
    errors = [v for v in violations if v.severity == "error"]
    if not errors:
        return RepairStepOutcome(
            changed=False,
            new_hotel=current_hotel,
            working_buckets=buckets,
            banned_restaurant_ids=sorted(banned_set),
        )

    deduped_active = _dedup_pois(active_pois)
    day_contexts = _build_day_contexts(request, weather_days)
    must_tokens = [_normalize_token(m) for m in request.must_visit if m.strip()]
    prev_sig = _buckets_signature(current_hotel, banned_set, buckets)
    has_budget_err = any(v.code == "BUDGET_EXCEEDED" for v in errors)
    budget_hotel_or_drop = False
    resolved_hotel = current_hotel

    if has_budget_err:
        avail_rests = [r for r in candidate_restaurants if r.poi_id not in banned_set]
        new_hotel, remove_ids, budget_changed = suggest_budget_downgrade(
            request=request,
            days=days,
            hotel_anchor=resolved_hotel,
            candidate_hotels=candidate_hotels,
            candidate_restaurants=avail_rests,
        )
        if budget_changed:
            if new_hotel is not None and (
                resolved_hotel is None or new_hotel.poi_id != resolved_hotel.poi_id
            ):
                resolved_hotel = new_hotel
            if remove_ids:
                rest_id_set = {r.poi_id for r in candidate_restaurants}
                for rid in remove_ids:
                    if rid in rest_id_set:
                        banned_set.add(rid)
                buckets = [
                    [
                        p
                        for p in bucket
                        if p.poi_id not in remove_ids or _is_must_visit(p, must_tokens)
                    ]
                    for bucket in buckets
                ]
            budget_hotel_or_drop = True

    directional_fix = False
    directional_fix |= _repair_missing_must_visit(
        errors,
        deduped_active,
        buckets,
        day_contexts,
        must_tokens,
        request.day_start_minute,
    )
    directional_fix |= _repair_day_closures(
        errors, buckets, day_contexts, must_tokens, request.day_start_minute
    )
    directional_fix |= _repair_rainy_outdoor(
        errors,
        buckets,
        day_contexts,
        must_tokens,
        request.day_start_minute,
        active_pois=deduped_active,
    )
    directional_fix |= _repair_day_overtime_or_window(
        errors, buckets, day_contexts, must_tokens, request.day_start_minute
    )
    if deduped_active and any(not b for b in buckets):
        directional_fix |= _backfill_empty_buckets(
            buckets,
            deduped_active,
            day_contexts,
            must_tokens,
            request.day_start_minute,
            pace=request.pace,
        )
    cap_dropped = _enforce_pace_day_capacity(
        buckets,
        day_contexts,
        request.pace,
        must_tokens,
        request.day_start_minute,
    )
    if cap_dropped:
        directional_fix = True

    new_sig = _buckets_signature(resolved_hotel, banned_set, buckets)
    if new_sig == prev_sig:
        return RepairStepOutcome(
            changed=False,
            new_hotel=resolved_hotel,
            working_buckets=buckets,
            banned_restaurant_ids=sorted(banned_set),
        )

    remaining_pois = [p for bucket in buckets for p in bucket]
    if (
        budget_hotel_or_drop
        and not directional_fix
        and any(not b for b in buckets)
        and len(remaining_pois) >= request.days
    ):
        rem_dur = (
            _submatrix_duration(remaining_pois, dur_matrix, index_map)
            if dur_matrix is not None and index_map is not None
            else None
        )
        buckets = cluster_pois_into_days(
            pois=remaining_pois,
            day_contexts=day_contexts,
            pace=request.pace,
            duration_matrix_min=rem_dur,
            must_visit_names=request.must_visit,
        )

    return RepairStepOutcome(
        changed=True,
        new_hotel=resolved_hotel,
        working_buckets=buckets,
        banned_restaurant_ids=sorted(banned_set),
    )


async def optimize_itinerary(
    request: TripRequest,
    pois: list[GroundedPOI],
    map_service: MapService,
    weather: list[WeatherDay] | None = None,
    hotels: list[GroundedPOI] | None = None,
    restaurants: list[GroundedPOI] | None = None,
    selected_hotel: GroundedPOI | None = None,
    return_hub_poi: GroundedPOI | None = None,
    total_candidates: int | None = None,
    max_repair_rounds: int = 2,
    initial_buckets: list[list[GroundedPOI]] | None = None,
    banned_restaurant_ids: set[str] | None = None,
    recall_order_pois: list[GroundedPOI] | None = None,
) -> OptimizationResult:
    """Orchestrate hotel anchoring, clustering, TSPTW, meals, critic, and bounded repair."""
    t0 = time.perf_counter()

    active_pois = _dedup_pois(pois)
    weather_days = await _resolve_weather(map_service, request.destination, weather)
    candidate_hotels, current_hotel = await _resolve_hotel_pool_and_anchor(
        map_service, request, active_pois, hotels, selected_hotel
    )
    candidate_restaurants = await _resolve_restaurants(
        map_service, request.destination, restaurants
    )
    resolved_hub = await _resolve_return_hub(map_service, request, return_hub_poi)

    day_contexts = _build_day_contexts(request, weather_days)
    must_visit_ids = _resolve_must_visit_ids(active_pois, request.must_visit)

    core_pois, dist_m, dur_m, index_map, leg_source, is_estimated = await _build_core_matrix(
        active_pois, current_hotel, resolved_hub, map_service, request.transport_mode
    )
    route_proxy = _MatrixBackedRouteProxy(
        map_service=map_service,
        core_pois=core_pois,
        dist_matrix=dist_m,
        dur_matrix=dur_m,
        index_map=index_map,
        leg_source=leg_source,
        matrix_is_estimated=is_estimated,
    )
    must_tokens = [_normalize_token(m) for m in request.must_visit if m.strip()]
    capacity_dropped: list[UnscheduledPOI] = []
    if initial_buckets is not None:
        buckets = [list(bucket) for bucket in initial_buckets[: request.days]]
        if len(buckets) < request.days:
            buckets.extend([] for _ in range(request.days - len(buckets)))
    else:
        sub_dur = _submatrix_duration(active_pois, dur_m, index_map)
        buckets = cluster_pois_into_days(
            pois=active_pois,
            day_contexts=day_contexts,
            pace=request.pace,
            duration_matrix_min=sub_dur if active_pois else None,
            must_visit_names=request.must_visit,
        )
        if active_pois and any(not b for b in buckets):
            _backfill_empty_buckets(
                buckets,
                active_pois,
                day_contexts,
                must_tokens,
                request.day_start_minute,
                pace=request.pace,
            )
        capacity_dropped.extend(
            _enforce_pace_day_capacity(
                buckets, day_contexts, request.pace, must_tokens, request.day_start_minute
            )
        )
    distance_fn = _make_distance_fn(dist_m, dur_m, index_map, request.transport_mode)

    banned_restaurants: set[str] = set(banned_restaurant_ids or ())
    initial_restaurants = [r for r in candidate_restaurants if r.poi_id not in banned_restaurants]
    days, dropped_all, meal_warnings, attraction_transit_min = await _build_all_days(
        request=request,
        day_contexts=day_contexts,
        buckets=buckets,
        distance_fn=distance_fn,
        leg_source=leg_source,
        must_visit_ids=must_visit_ids,
        hotel_anchor=current_hotel,
        return_hub_poi=resolved_hub,
        candidate_restaurants=initial_restaurants,
        map_service=route_proxy,  # type: ignore[arg-type]
    )
    violations = evaluate_itinerary(request, days, weather_days, hotel_anchor=current_hotel)

    # Bounded Local Repair loop (<= 2 rounds)
    repair_rounds = 0
    repair_limit = max(0, min(max_repair_rounds, _MAX_REPAIR_ROUNDS))
    working_buckets = _extract_scenic_buckets(days)

    if (
        active_pois
        and any(not b for b in working_buckets)
        and not any(v.severity == "error" for v in violations)
        and _backfill_empty_buckets(
            working_buckets,
            active_pois,
            day_contexts,
            must_tokens,
            request.day_start_minute,
            pace=request.pace,
        )
    ):
        capacity_dropped.extend(
            _enforce_pace_day_capacity(
                working_buckets,
                day_contexts,
                request.pace,
                must_tokens,
                request.day_start_minute,
            )
        )
        days, dropped_all, meal_warnings, attraction_transit_min = await _build_all_days(
            request=request,
            day_contexts=day_contexts,
            buckets=working_buckets,
            distance_fn=distance_fn,
            leg_source=leg_source,
            must_visit_ids=must_visit_ids,
            hotel_anchor=current_hotel,
            return_hub_poi=resolved_hub,
            candidate_restaurants=initial_restaurants,
            map_service=route_proxy,  # type: ignore[arg-type]
        )
        violations = evaluate_itinerary(request, days, weather_days, hotel_anchor=current_hotel)
        working_buckets = _extract_scenic_buckets(days)

    while repair_rounds < repair_limit:
        step = compute_single_repair_step(
            request=request,
            days=days,
            violations=violations,
            active_pois=active_pois,
            weather_days=weather_days,
            current_hotel=current_hotel,
            candidate_hotels=candidate_hotels,
            candidate_restaurants=candidate_restaurants,
            banned_restaurant_ids=banned_restaurants,
            dur_matrix=dur_m,
            index_map=index_map,
            working_buckets=working_buckets,
        )
        if not step.changed:
            break

        repair_rounds += 1
        current_hotel = step.new_hotel
        working_buckets = step.working_buckets
        banned_restaurants = set(step.banned_restaurant_ids)
        if initial_buckets is None:
            capacity_dropped.extend(
                _enforce_pace_day_capacity(
                    working_buckets,
                    day_contexts,
                    request.pace,
                    must_tokens,
                    request.day_start_minute,
                )
            )

        if current_hotel is not None and current_hotel.poi_id not in index_map:
            core_pois, dist_m, dur_m, index_map, leg_source, est_flag = await _build_core_matrix(
                active_pois,
                current_hotel,
                resolved_hub,
                map_service,
                request.transport_mode,
            )
            is_estimated = is_estimated or est_flag
            distance_fn = _make_distance_fn(dist_m, dur_m, index_map, request.transport_mode)
            route_proxy.update_matrix(
                core_pois=core_pois,
                dist_matrix=dist_m,
                dur_matrix=dur_m,
                index_map=index_map,
                leg_source=leg_source,
                matrix_is_estimated=est_flag,
            )

        filtered_restaurants = [
            r for r in candidate_restaurants if r.poi_id not in banned_restaurants
        ]
        days, dropped_all, meal_warnings, attraction_transit_min = await _build_all_days(
            request=request,
            day_contexts=day_contexts,
            buckets=working_buckets,
            distance_fn=distance_fn,
            leg_source=leg_source,
            must_visit_ids=must_visit_ids,
            hotel_anchor=current_hotel,
            return_hub_poi=resolved_hub,
            candidate_restaurants=filtered_restaurants,
            map_service=route_proxy,  # type: ignore[arg-type]
        )
        violations = evaluate_itinerary(request, days, weather_days, hotel_anchor=current_hotel)
        working_buckets = _extract_scenic_buckets(days)

    scheduled_attractions = _dedup_pois(
        [p for bucket in _extract_scenic_buckets(days) for p in bucket]
    )
    scheduled_ids = {p.poi_id for p in scheduled_attractions}
    recall_source = recall_order_pois if recall_order_pois is not None else active_pois
    recall_ordered_scheduled = _dedup_pois(
        [
            *[p for p in recall_source if p.poi_id in scheduled_ids],
            *scheduled_attractions,
        ]
    )
    baselines = compute_baselines(
        request=request,
        pois=recall_ordered_scheduled,
        dist_matrix=dist_m,
        dur_matrix=dur_m,
        index_map=index_map,
        hotel_anchor=current_hotel,
        weather=weather_days,
    )
    metrics = _compute_metrics(
        days=days,
        violations=violations,
        baselines=baselines,
        grounded_count=len(active_pois),
        total_candidates=total_candidates,
        attraction_transit_min=attraction_transit_min,
        request=request,
        hotel_anchor=current_hotel,
    )
    unscheduled_pois: list[UnscheduledPOI] = []
    seen_unscheduled_ids: set[str] = set()
    for p in dropped_all:
        if p.poi_id in scheduled_ids or p.poi_id in seen_unscheduled_ids:
            continue
        reason, reason_detail = _classify_tsptw_dropped(p, day_contexts, request)
        unscheduled_pois.append(UnscheduledPOI(poi=p, reason=reason, reason_detail=reason_detail))
        seen_unscheduled_ids.add(p.poi_id)
    for item in capacity_dropped:
        pid = item.poi.poi_id
        if pid in scheduled_ids or pid in seen_unscheduled_ids:
            continue
        unscheduled_pois.append(item)
        seen_unscheduled_ids.add(pid)

    pace_variants = await _build_pace_variants(
        request=request,
        active_pois=active_pois,
        day_contexts=day_contexts,
        weather_days=weather_days,
        current_days=days,
        current_unscheduled_count=len(unscheduled_pois),
        dist_m=dist_m,
        dur_m=dur_m,
        index_map=index_map,
        core_pois=core_pois,
        leg_source=leg_source,
        distance_fn=distance_fn,
        must_visit_ids=must_visit_ids,
        must_tokens=must_tokens,
        hotel_anchor=current_hotel,
        return_hub_poi=resolved_hub,
        candidate_restaurants=filtered_restaurants if repair_rounds > 0 else initial_restaurants,
        existing_memo=route_proxy._route_memo,
    )
    itinerary = TripItinerary(
        request=request,
        hotel_anchor=current_hotel,
        days=days,
        unscheduled_pois=unscheduled_pois,
        weather=weather_days,
        violations=violations,
        metrics=metrics,
        pace_variants=pace_variants,
        sources=[_default_map_source(map_service.mode)],
        summary_markdown=_build_summary_markdown(
            request, current_hotel, days, violations, meal_warnings
        ),
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return OptimizationResult(
        itinerary=itinerary,
        repair_rounds=repair_rounds,
        elapsed_ms=elapsed_ms,
        matrix_is_estimated=is_estimated,
        attraction_transit_min=attraction_transit_min,
    )


async def _retime_day_with_anchors(
    day: DayPlan,
    request: TripRequest,
    hotel_anchor: GroundedPOI | None,
    return_hub_poi: GroundedPOI | None,
    map_service: MapService,
) -> DayPlan:
    """Recompute first/last hotel transit legs and shift timeline without reordering stops."""
    if not day.stops:
        return day.model_copy(deep=True)

    route_reader = _MatrixBackedRouteProxy(
        map_service=map_service,
        core_pois=[],
        dist_matrix=[],
        dur_matrix=[],
        index_map={},
        leg_source="mock",
        matrix_is_estimated=True,
    )
    end_anchor = _day_end_anchor(request, day.day_index, hotel_anchor, return_hub_poi)
    first_leg: TransitLeg | None = None
    if hotel_anchor is not None:
        raw_first = await route_reader.get_route(
            origin=hotel_anchor.location,
            destination=day.stops[0].poi.location,
            mode=request.transport_mode,
            city=request.destination,
        )
        first_leg = raw_first.model_copy(
            update={"from_poi_id": hotel_anchor.poi_id, "to_poi_id": day.stops[0].poi.poi_id}
        )

    last_leg: TransitLeg | None = None
    if end_anchor is not None:
        raw_last = await route_reader.get_route(
            origin=day.stops[-1].poi.location,
            destination=end_anchor.location,
            mode=request.transport_mode,
            city=request.destination,
        )
        last_leg = raw_last.model_copy(
            update={"from_poi_id": day.stops[-1].poi.poi_id, "to_poi_id": end_anchor.poi_id}
        )

    base_visit_durs: list[int] = []
    for orig in day.stops:
        dur = orig.departure_minute - orig.arrival_minute - orig.wait_minute
        if dur <= 0:
            dur = orig.poi.suggested_duration_min
        base_visit_durs.append(max(30, dur))

    def _simulate_stops(visit_durs: list[int]) -> tuple[list[ScheduledStop], int, int]:
        cur_time = request.day_start_minute
        total_transit = 0
        total_dist = 0
        stops_out: list[ScheduledStop] = []

        for idx, orig in enumerate(day.stops):
            if idx == 0:
                leg = first_leg
                leg_dur = leg.duration_min if leg is not None else 0
                leg_dist = leg.distance_m if leg is not None else 0
            else:
                leg = orig.transit_from_prev
                if leg is not None:
                    leg_dur = leg.duration_min
                    leg_dist = leg.distance_m
                else:
                    leg_dur = max(0, orig.arrival_minute - day.stops[idx - 1].departure_minute)
                    leg_dist = 0

            raw_arr = cur_time + leg_dur
            open_min = orig.poi.open_window.open_minute
            if orig.meal_slot == "lunch":
                open_min = max(open_min, LUNCH_WINDOW[0])
            elif orig.meal_slot == "dinner":
                open_min = max(open_min, DINNER_WINDOW[0])

            wait = max(0, open_min - raw_arr)
            visit_dur = visit_durs[idx]
            raw_dep = raw_arr + wait + visit_dur

            close_min = orig.poi.open_window.close_minute
            if orig.meal_slot == "lunch":
                close_min = min(close_min, LUNCH_WINDOW[1])
            elif orig.meal_slot == "dinner":
                close_min = min(close_min, DINNER_WINDOW[1])
            service_start = raw_arr + wait
            min_reasonable_visit = max(45, int(visit_dur * 0.6))
            if raw_dep > close_min and (close_min - service_start) >= min_reasonable_visit:
                raw_dep = close_min

            arr = min(_MAX_DAY_MINUTE, max(0, raw_arr))
            dep = min(_MAX_DAY_MINUTE, max(arr, raw_dep))
            stops_out.append(
                ScheduledStop(
                    poi=orig.poi.model_copy(deep=True),
                    arrival_minute=arr,
                    departure_minute=dep,
                    wait_minute=wait,
                    transit_from_prev=leg.model_copy(deep=True) if leg is not None else None,
                    meal_slot=orig.meal_slot,
                    notes=orig.notes,
                )
            )
            cur_time = dep
            total_transit += leg_dur
            total_dist += leg_dist

        if last_leg is not None:
            total_transit += last_leg.duration_min
            total_dist += last_leg.distance_m
        return stops_out, total_transit, total_dist

    working_durs = list(base_visit_durs)
    new_stops, total_transit, total_dist = _simulate_stops(working_durs)

    # 更换酒店锚点导致末段返程轻微超时时，在不删站点、不改顺序的前提下温和压缩停留时长
    day_end_limit = _day_effective_end(request, day.day_index)
    return_dur = last_leg.duration_min if last_leg is not None else 0
    for _ in range(3):
        if not new_stops:
            break
        overtime = (new_stops[-1].departure_minute + return_dur) - day_end_limit
        if overtime <= 0:
            break
        trimmed_any = False
        for idx in range(len(day.stops) - 1, -1, -1):
            if overtime <= 0:
                break
            stop_orig = day.stops[idx]
            min_floor = (
                45 if stop_orig.meal_slot is not None else max(60, int(base_visit_durs[idx] * 0.7))
            )
            slack = max(0, working_durs[idx] - min_floor)
            if slack <= 0:
                continue
            cut = min(slack, overtime)
            working_durs[idx] -= cut
            overtime -= cut
            trimmed_any = True
        if not trimmed_any:
            break
        new_stops, total_transit, total_dist = _simulate_stops(working_durs)

    updated = DayPlan(
        day_index=day.day_index,
        date=day.date,
        weekday=day.weekday,
        theme=day.theme,
        stops=new_stops,
        total_transit_min=total_transit,
        total_distance_m=total_dist,
        estimated_cost_cny=0.0,
    )
    updated.estimated_cost_cny = _compute_day_cost(request, updated)
    return updated


async def _resolve_add_pois(
    tokens: list[str],
    city: str,
    candidate_pois: list[GroundedPOI] | None,
    map_service: MapService,
) -> list[GroundedPOI]:
    pool = candidate_pois or []
    resolved: list[GroundedPOI] = []
    for raw_tok in tokens:
        tok = raw_tok.strip()
        if not tok:
            continue
        norm = _normalize_token(tok)
        matched = next(
            (p for p in pool if p.poi_id == tok or _normalize_token(p.name) == norm), None
        )
        if matched is None:
            matched = next((p for p in pool if _poi_matches_token(p, norm)), None)
        if matched is None:
            matched = await map_service.ground_candidate(
                POICandidate(name=tok, category="scenic", priority=4), city
            )
        if matched is not None:
            resolved.append(matched)
    return _dedup_pois(resolved)


async def _ensure_indoor_replacements(
    day_bucket: list[GroundedPOI],
    day_ctx: DayContext,
    city: str,
    used_ids: set[str],
    must_tokens: list[str],
    candidate_pois: list[GroundedPOI] | None,
    map_service: MapService,
) -> list[GroundedPOI]:
    """Replace optional outdoor POIs with unused indoor attractions on indoor-only days."""
    kept: list[GroundedPOI] = []
    outdoor_optional_count = 0
    for poi in day_bucket:
        if poi.indoor or _is_must_visit(poi, must_tokens):
            kept.append(poi)
        else:
            outdoor_optional_count += 1
            used_ids.discard(poi.poi_id)

    if outdoor_optional_count == 0:
        return kept

    def _eligible_indoor(candidates: list[GroundedPOI]) -> list[GroundedPOI]:
        return [
            p
            for p in candidates
            if p.indoor
            and p.poi_id not in used_ids
            and p.category not in ("hotel", "food")
            and day_ctx.weekday not in p.closed_weekdays
        ]

    pool = list(candidate_pois or [])
    indoor_candidates = _eligible_indoor(pool)
    if len(indoor_candidates) < outdoor_optional_count:
        fetched = await map_service.search_category_pois(city, "scenic", limit=12)
        pool = _dedup_pois([*pool, *fetched])
        indoor_candidates = _eligible_indoor(pool)

    for cand in indoor_candidates[:outdoor_optional_count]:
        kept.append(cand)
        used_ids.add(cand.poi_id)
    return kept


def _determine_affected_days(itinerary: TripItinerary, patch: EditPatch) -> set[int]:
    num_days = itinerary.request.days
    affected: set[int] = {d for d in patch.target_days if 1 <= d <= num_days}
    affected.update(d for d in patch.indoor_only_days if 1 <= d <= num_days)

    if patch.remove_poi_ids:
        rem_set = set(patch.remove_poi_ids)
        for day in itinerary.days:
            if any(s.poi.poi_id in rem_set for s in day.stops):
                affected.add(day.day_index)

    if patch.add_pois and not affected and itinerary.days:
        lightest = min(itinerary.days, key=lambda d: (len(d.stops), d.day_index))
        affected.add(lightest.day_index)

    if (patch.meal_preference_override or patch.pace_override is not None) and not affected:
        affected.update(range(1, num_days + 1))

    return affected


def _compute_core_chain_transit_min(
    day: DayPlan,
    hotel_anchor: GroundedPOI | None,
    end_anchor: GroundedPOI | None,
    distance_fn: DistanceFn,
) -> int:
    attractions = [s.poi for s in day.stops if s.meal_slot is None and s.poi.category != "food"]
    if not attractions:
        return 0
    total = 0
    if hotel_anchor is not None:
        total += distance_fn(hotel_anchor, attractions[0])[1]
    for idx in range(1, len(attractions)):
        total += distance_fn(attractions[idx - 1], attractions[idx])[1]
    if end_anchor is not None:
        total += distance_fn(attractions[-1], end_anchor)[1]
    return total


def _adapt_affected_buckets_for_pace(
    *,
    sorted_affected: list[int],
    affected_buckets: dict[int, list[GroundedPOI]],
    ctx_by_idx: dict[int, DayContext],
    req: TripRequest,
    must_tokens: list[str],
    used_attraction_ids: set[str],
    protected_added_ids: set[str],
    recluster: bool,
) -> None:
    """Re-cluster affected days and/or trim optional POIs to fit the updated pace budget."""
    if recluster and len(sorted_affected) > 1:
        combined_pool = _dedup_pois([p for idx in sorted_affected for p in affected_buckets[idx]])
        aff_contexts = [ctx_by_idx[idx] for idx in sorted_affected]
        reclustered = cluster_pois_into_days(
            pois=combined_pool,
            day_contexts=aff_contexts,
            pace=req.pace,
            must_visit_names=req.must_visit,
        )
        for idx, bucket in zip(sorted_affected, reclustered, strict=True):
            affected_buckets[idx] = bucket

    pace_cap = PACE_CAPACITY_MIN[req.pace]
    for idx in sorted_affected:
        ctx = ctx_by_idx[idx]
        avail_span = max(0, ctx.day_end_minute - req.day_start_minute)
        day_cap = min(pace_cap, avail_span)
        bucket = affected_buckets[idx]
        total_dur = sum(p.suggested_duration_min for p in bucket)
        while total_dur > day_cap:
            optional = [p for p in bucket if not _is_must_visit(p, must_tokens)]
            if not optional:
                break
            victim = min(
                optional,
                key=lambda p: (
                    1 if p.poi_id in protected_added_ids else 0,
                    p.priority,
                    -p.suggested_duration_min,
                    p.poi_id,
                ),
            )
            bucket.remove(victim)
            used_attraction_ids.discard(victim.poi_id)
            total_dur -= victim.suggested_duration_min


def _finalize_replan_result(
    *,
    orig_itinerary: TripItinerary,
    req: TripRequest,
    hotel_anchor: GroundedPOI | None,
    days: list[DayPlan],
    all_attractions: list[GroundedPOI],
    dist_m: list[list[int]],
    dur_m: list[list[int]],
    index_map: dict[str, int],
    is_estimated: bool,
    attraction_transit_min: int,
    meal_warnings: list[str],
    map_service: MapService,
    t0: float,
    unscheduled_pois: list[UnscheduledPOI] | None = None,
    recall_order_pois: list[GroundedPOI] | None = None,
    total_candidates: int | None = None,
    grounded_count_override: int | None = None,
    replan_noop_notice: str = "",
) -> OptimizationResult:
    violations = evaluate_itinerary(req, days, orig_itinerary.weather, hotel_anchor=hotel_anchor)
    scheduled_attractions = _dedup_pois(
        [p for bucket in _extract_scenic_buckets(days) for p in bucket]
    )
    scheduled_ids = {p.poi_id for p in scheduled_attractions}
    recall_source = recall_order_pois if recall_order_pois is not None else all_attractions
    recall_ordered_scheduled = _dedup_pois(
        [
            *[p for p in recall_source if p.poi_id in scheduled_ids],
            *scheduled_attractions,
        ]
    )
    baselines = compute_baselines(
        request=req,
        pois=recall_ordered_scheduled,
        dist_matrix=dist_m,
        dur_matrix=dur_m,
        index_map=index_map,
        hotel_anchor=hotel_anchor,
        weather=orig_itinerary.weather,
    )
    eff_grounded = (
        grounded_count_override
        if grounded_count_override is not None
        else max(len(all_attractions), orig_itinerary.metrics.grounded_count)
    )
    eff_total_candidates = max(
        total_candidates or 0,
        orig_itinerary.metrics.total_candidates,
        eff_grounded,
    )
    metrics = _compute_metrics(
        days,
        violations,
        baselines,
        grounded_count=eff_grounded,
        total_candidates=eff_total_candidates,
        attraction_transit_min=attraction_transit_min,
        request=req,
        hotel_anchor=hotel_anchor,
    )
    updated_itinerary = TripItinerary(
        request=req,
        hotel_anchor=hotel_anchor,
        logistics=orig_itinerary.logistics,
        days=days,
        unscheduled_pois=list(unscheduled_pois or []),
        weather=list(orig_itinerary.weather),
        violations=violations,
        metrics=metrics,
        sources=list(orig_itinerary.sources) or [_default_map_source(map_service.mode)],
        summary_markdown=(
            orig_itinerary.summary_markdown
            if replan_noop_notice
            else _build_summary_markdown(req, hotel_anchor, days, violations, meal_warnings)
        ),
    )
    return OptimizationResult(
        itinerary=updated_itinerary,
        repair_rounds=0,
        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        matrix_is_estimated=is_estimated,
        attraction_transit_min=attraction_transit_min,
        replan_noop_notice=replan_noop_notice,
    )


async def apply_partial_replan(
    itinerary: TripItinerary,
    patch: EditPatch,
    map_service: MapService,
    candidate_pois: list[GroundedPOI] | None = None,
    candidate_hotels: list[GroundedPOI] | None = None,
    candidate_restaurants: list[GroundedPOI] | None = None,
    recall_order_pois: list[GroundedPOI] | None = None,
    total_candidates: int | None = None,
) -> OptimizationResult:
    """Apply localized itinerary edits while strictly freezing untouched days or hotel order."""
    t0 = time.perf_counter()
    req = itinerary.request
    if patch.pace_override is not None:
        req = req.model_copy(update={"pace": patch.pace_override})

    hotel_anchor = itinerary.hotel_anchor
    if patch.replace_hotel and patch.replace_hotel.strip():
        resolved_hotel = await _resolve_single_hotel_by_name(
            map_service, patch.replace_hotel, req.destination, candidate_hotels or []
        )
        if resolved_hotel is not None:
            hotel_anchor = resolved_hotel

    resolved_hub = await _resolve_return_hub(map_service, req, None)
    affected_days = _determine_affected_days(itinerary, patch)

    day_map: dict[int, DayPlan] = {d.day_index: d for d in itinerary.days}
    day_contexts = _build_day_contexts(
        req, itinerary.weather, indoor_only_days=set(patch.indoor_only_days)
    )
    ctx_by_idx = {c.day_index: c for c in day_contexts}

    # Pure indoor-only edit noop check: if affected days are already all indoor, reply directly
    is_pure_indoor_patch = (
        bool(patch.indoor_only_days)
        and not patch.add_pois
        and not patch.remove_poi_ids
        and not patch.replace_hotel
        and patch.pace_override is None
        and not patch.meal_preference_override
    )
    if is_pure_indoor_patch and affected_days:
        must_tokens_check = [_normalize_token(m) for m in req.must_visit if m.strip()]
        all_already_indoor = True
        existing_indoor_names: list[str] = []
        used_ids_check: set[str] = set()
        for d in itinerary.days:
            for s in d.stops:
                if s.meal_slot is None and s.poi.category != "food":
                    used_ids_check.add(s.poi.poi_id)
        for idx in sorted(affected_days):
            orig_day = day_map.get(idx)
            if orig_day is None:
                continue
            for s in orig_day.stops:
                if s.meal_slot is not None or s.poi.category == "food":
                    continue
                if s.poi.indoor:
                    existing_indoor_names.append(s.poi.name)
                elif not _is_must_visit(s.poi, must_tokens_check):
                    all_already_indoor = False
                    break
            if not all_already_indoor:
                break

        if all_already_indoor:
            day_label = "、".join(f"第 {idx} 天" for idx in sorted(affected_days))
            existing_str = "、".join(existing_indoor_names[:3]) or "室内场馆"
            alt_pool = list(candidate_pois or [])
            alt_indoor = [
                p.name
                for p in alt_pool
                if p.indoor
                and p.poi_id not in used_ids_check
                and p.category not in ("hotel", "food")
                and all(ctx_by_idx[i].weekday not in p.closed_weekdays for i in affected_days)
            ]
            alt_hint = (
                f"若需替换为其他室内馆，可试试：{'、'.join(dict.fromkeys(alt_indoor[:3]))}，"
                "或直接告诉我偏好的场馆名。"
                if alt_indoor
                else "如需切换具体场馆，请直接告诉我偏好的室内景点名称。"
            )
            noop_notice = (
                f"{day_label}原本已全部安排为室内场馆（{existing_str}），无需额外更换。{alt_hint}"
            )
            frozen_all_days = [
                day_map[idx].model_copy(deep=True)
                if idx in day_map
                else DayPlan(
                    day_index=idx,
                    date=ctx_by_idx[idx].date,
                    weekday=ctx_by_idx[idx].weekday,
                    theme=_EMPTY_DAY_FALLBACK_THEME,
                )
                for idx in range(1, req.days + 1)
            ]
            all_attr_noop = _dedup_pois(
                [
                    s.poi
                    for d in frozen_all_days
                    for s in d.stops
                    if s.meal_slot is None and s.poi.category != "food"
                ]
            )
            _, dist_m_n, dur_m_n, index_map_n, _, is_est_n = await _build_core_matrix(
                all_attr_noop, hotel_anchor, resolved_hub, map_service, req.transport_mode
            )
            dist_fn_n = _make_distance_fn(dist_m_n, dur_m_n, index_map_n, req.transport_mode)
            core_transit_n = sum(
                _compute_core_chain_transit_min(
                    day=d,
                    hotel_anchor=hotel_anchor,
                    end_anchor=_day_end_anchor(req, d.day_index, hotel_anchor, resolved_hub),
                    distance_fn=dist_fn_n,
                )
                for d in frozen_all_days
            )
            return _finalize_replan_result(
                orig_itinerary=itinerary,
                req=req,
                hotel_anchor=hotel_anchor,
                days=frozen_all_days,
                all_attractions=all_attr_noop,
                dist_m=dist_m_n,
                dur_m=dur_m_n,
                index_map=index_map_n,
                is_estimated=is_est_n,
                attraction_transit_min=core_transit_n,
                meal_warnings=[],
                map_service=map_service,
                t0=t0,
                unscheduled_pois=list(itinerary.unscheduled_pois),
                recall_order_pois=recall_order_pois,
                total_candidates=total_candidates,
                replan_noop_notice=noop_notice,
            )

    # Fast path: pure hotel swap -> preserve exact POI IDs and stop order across every day.
    if not affected_days:
        new_days: list[DayPlan] = []
        for idx in range(1, req.days + 1):
            orig_day = day_map.get(idx)
            if orig_day is None:
                ctx = ctx_by_idx[idx]
                new_days.append(
                    DayPlan(
                        day_index=idx,
                        date=ctx.date,
                        weekday=ctx.weekday,
                        theme=_EMPTY_DAY_FALLBACK_THEME,
                    )
                )
            elif patch.replace_hotel:
                new_days.append(
                    await _retime_day_with_anchors(
                        orig_day, req, hotel_anchor, resolved_hub, map_service
                    )
                )
            else:
                new_days.append(orig_day.model_copy(deep=True))

        all_attractions = _dedup_pois(
            [
                s.poi
                for d in new_days
                for s in d.stops
                if s.meal_slot is None and s.poi.category != "food"
            ]
        )
        _, dist_m, dur_m, index_map, _, is_estimated = await _build_core_matrix(
            all_attractions, hotel_anchor, resolved_hub, map_service, req.transport_mode
        )
        distance_fn = _make_distance_fn(dist_m, dur_m, index_map, req.transport_mode)
        attraction_transit_min = sum(
            _compute_core_chain_transit_min(
                day=d,
                hotel_anchor=hotel_anchor,
                end_anchor=_day_end_anchor(req, d.day_index, hotel_anchor, resolved_hub),
                distance_fn=distance_fn,
            )
            for d in new_days
        )
        return _finalize_replan_result(
            orig_itinerary=itinerary,
            req=req,
            hotel_anchor=hotel_anchor,
            days=new_days,
            all_attractions=all_attractions,
            dist_m=dist_m,
            dur_m=dur_m,
            index_map=index_map,
            is_estimated=is_estimated,
            attraction_transit_min=attraction_transit_min,
            meal_warnings=[],
            map_service=map_service,
            t0=t0,
            unscheduled_pois=list(itinerary.unscheduled_pois),
            recall_order_pois=recall_order_pois,
            total_candidates=total_candidates,
        )

    # Day-scoped partial replanning: untouched days are deep-copied verbatim (unless hotel changed)
    remove_set = set(patch.remove_poi_ids)
    must_tokens = [_normalize_token(m) for m in req.must_visit if m.strip()]
    sorted_affected = sorted(affected_days)

    frozen_days: dict[int, DayPlan] = {}
    used_restaurants: set[str] = set()
    used_attraction_ids: set[str] = set()

    for idx in range(1, req.days + 1):
        if idx in affected_days:
            continue
        orig_day = day_map.get(idx)
        if orig_day is None:
            ctx = ctx_by_idx[idx]
            frozen_days[idx] = DayPlan(
                day_index=idx, date=ctx.date, weekday=ctx.weekday, theme=_EMPTY_DAY_FALLBACK_THEME
            )
            continue
        if patch.replace_hotel:
            frozen_day = await _retime_day_with_anchors(
                orig_day, req, hotel_anchor, resolved_hub, map_service
            )
        else:
            frozen_day = orig_day.model_copy(deep=True)
        frozen_days[idx] = frozen_day
        for stop in frozen_day.stops:
            if stop.meal_slot is not None or stop.poi.category == "food":
                used_restaurants.add(stop.poi.poi_id)
            else:
                used_attraction_ids.add(stop.poi.poi_id)

    affected_buckets: dict[int, list[GroundedPOI]] = {}
    for idx in sorted_affected:
        orig_day = day_map.get(idx)
        scenic_pois = (
            [
                s.poi
                for s in orig_day.stops
                if s.meal_slot is None
                and s.poi.category != "food"
                and s.poi.poi_id not in remove_set
            ]
            if orig_day is not None
            else []
        )
        affected_buckets[idx] = scenic_pois
        used_attraction_ids.update(p.poi_id for p in scenic_pois)

    added_ids: set[str] = set()
    if patch.add_pois:
        added_pois = await _resolve_add_pois(
            patch.add_pois, req.destination, candidate_pois, map_service
        )
        new_added = [p for p in added_pois if p.poi_id not in used_attraction_ids]
        added_ids.update(p.poi_id for p in new_added)
        if len(sorted_affected) == 1:
            affected_buckets[sorted_affected[0]].extend(new_added)
        else:
            combined_pool = _dedup_pois(
                [p for idx in sorted_affected for p in affected_buckets[idx]] + new_added
            )
            aff_contexts = [ctx_by_idx[idx] for idx in sorted_affected]
            reclustered = cluster_pois_into_days(
                pois=combined_pool,
                day_contexts=aff_contexts,
                pace=req.pace,
                must_visit_names=req.must_visit,
            )
            for idx, bucket in zip(sorted_affected, reclustered, strict=True):
                affected_buckets[idx] = bucket
        used_attraction_ids.update(added_ids)

    if patch.pace_override is not None:
        _adapt_affected_buckets_for_pace(
            sorted_affected=sorted_affected,
            affected_buckets=affected_buckets,
            ctx_by_idx=ctx_by_idx,
            req=req,
            must_tokens=must_tokens,
            used_attraction_ids=used_attraction_ids,
            protected_added_ids=added_ids,
            recluster=(not patch.add_pois),
        )

    indoor_set = set(patch.indoor_only_days)
    for idx in sorted_affected:
        if idx in indoor_set:
            affected_buckets[idx] = await _ensure_indoor_replacements(
                day_bucket=affected_buckets[idx],
                day_ctx=ctx_by_idx[idx],
                city=req.destination,
                used_ids=used_attraction_ids,
                must_tokens=must_tokens,
                candidate_pois=candidate_pois,
                map_service=map_service,
            )

    # 强制对受影响天执行节奏容量上限（保护必去与本次新添加景点）
    aff_buckets_list = [affected_buckets[idx] for idx in sorted_affected]
    aff_ctxs_list = [ctx_by_idx[idx] for idx in sorted_affected]
    protected_tokens = list(must_tokens)
    for idx in sorted_affected:
        for p in affected_buckets[idx]:
            if p.poi_id in added_ids:
                protected_tokens.append(_normalize_token(p.name))
    capacity_dropped = _enforce_pace_day_capacity(
        buckets=aff_buckets_list,
        day_contexts=aff_ctxs_list,
        pace=req.pace,
        must_tokens=protected_tokens,
        day_start_minute=req.day_start_minute,
    )
    for idx, bucket in zip(sorted_affected, aff_buckets_list, strict=True):
        affected_buckets[idx] = bucket

    restaurants = await _resolve_restaurants(map_service, req.destination, candidate_restaurants)
    filtered_restaurants = [r for r in restaurants if r.poi_id not in remove_set]

    affected_attractions = _dedup_pois(
        [p for idx in sorted_affected for p in affected_buckets[idx]]
    )
    all_attractions = _dedup_pois(
        [
            *[
                s.poi
                for idx, fd in frozen_days.items()
                for s in fd.stops
                if s.meal_slot is None and s.poi.category != "food"
            ],
            *affected_attractions,
        ]
    )
    core_pois, dist_m, dur_m, index_map, leg_source, is_estimated = await _build_core_matrix(
        all_attractions, hotel_anchor, resolved_hub, map_service, req.transport_mode
    )
    route_proxy = _MatrixBackedRouteProxy(
        map_service=map_service,
        core_pois=core_pois,
        dist_matrix=dist_m,
        dur_matrix=dur_m,
        index_map=index_map,
        leg_source=leg_source,
        matrix_is_estimated=is_estimated,
    )
    distance_fn = _make_distance_fn(dist_m, dur_m, index_map, req.transport_mode)
    must_visit_ids = _resolve_must_visit_ids(all_attractions, req.must_visit)

    rebuilt_days: dict[int, DayPlan] = {}
    dropped_replan: list[GroundedPOI] = []
    meal_warnings: list[str] = []
    attraction_transit_min = 0
    for idx, fd in frozen_days.items():
        attraction_transit_min += _compute_core_chain_transit_min(
            day=fd,
            hotel_anchor=hotel_anchor,
            end_anchor=_day_end_anchor(req, idx, hotel_anchor, resolved_hub),
            distance_fn=distance_fn,
        )
    for idx in sorted_affected:
        day_plan, dropped_day, warns, core_transit = await _build_single_day_plan(
            request=req,
            day_ctx=ctx_by_idx[idx],
            bucket=affected_buckets[idx],
            distance_fn=distance_fn,
            leg_source=leg_source,
            must_visit_ids=must_visit_ids,
            hotel_anchor=hotel_anchor,
            return_hub_poi=resolved_hub,
            candidate_restaurants=filtered_restaurants,
            used_restaurant_ids=used_restaurants,
            map_service=route_proxy,  # type: ignore[arg-type]
            meal_preference=patch.meal_preference_override,
        )
        rebuilt_days[idx] = day_plan
        dropped_replan.extend(dropped_day)
        meal_warnings.extend(warns)
        attraction_transit_min += core_transit

    final_days = [
        rebuilt_days[idx] if idx in rebuilt_days else frozen_days[idx]
        for idx in range(1, req.days + 1)
    ]
    final_scheduled_ids = {s.poi.poi_id for d in final_days for s in d.stops if s.meal_slot is None}
    merged_unscheduled: list[UnscheduledPOI] = []
    seen_unscheduled: set[str] = set()
    for item in capacity_dropped:
        pid = item.poi.poi_id
        if pid in final_scheduled_ids or pid in remove_set or pid in seen_unscheduled:
            continue
        merged_unscheduled.append(item)
        seen_unscheduled.add(pid)
    for p in dropped_replan:
        if (
            p.poi_id in final_scheduled_ids
            or p.poi_id in remove_set
            or p.poi_id in seen_unscheduled
        ):
            continue
        reason, reason_detail = _classify_tsptw_dropped(p, day_contexts, req)
        merged_unscheduled.append(UnscheduledPOI(poi=p, reason=reason, reason_detail=reason_detail))
        seen_unscheduled.add(p.poi_id)
    for prev_item in itinerary.unscheduled_pois:
        pid = prev_item.poi.poi_id
        if pid in final_scheduled_ids or pid in remove_set or pid in seen_unscheduled:
            continue
        merged_unscheduled.append(prev_item)
        seen_unscheduled.add(pid)

    return _finalize_replan_result(
        orig_itinerary=itinerary,
        req=req,
        hotel_anchor=hotel_anchor,
        days=final_days,
        all_attractions=all_attractions,
        dist_m=dist_m,
        dur_m=dur_m,
        index_map=index_map,
        is_estimated=is_estimated,
        attraction_transit_min=attraction_transit_min,
        meal_warnings=meal_warnings,
        map_service=map_service,
        t0=t0,
        unscheduled_pois=merged_unscheduled,
        recall_order_pois=recall_order_pois,
        total_candidates=total_candidates,
    )


class _OfflineMatrixRouteProxy:
    """Zero-API route proxy reusing in-memory matrix + memo, falling back to haversine."""

    def __init__(
        self,
        *,
        core_pois: list[GroundedPOI],
        dist_matrix: list[list[int]],
        dur_matrix: list[list[int]],
        index_map: dict[str, int],
        leg_source: _LegSource,
        existing_memo: dict[tuple[str, str, TransportMode, str], TransitLeg] | None = None,
    ) -> None:
        self._dist_matrix = dist_matrix
        self._dur_matrix = dur_matrix
        self._leg_source = leg_source
        self._coord_to_idx: dict[str, int] = {
            poi.location.to_amap_str(): index_map[poi.poi_id]
            for poi in core_pois
            if poi.poi_id in index_map
        }
        self._memo: dict[tuple[str, str, TransportMode, str], TransitLeg] = (
            dict(existing_memo) if existing_memo else {}
        )

    async def get_route(
        self,
        origin: GeoPoint,
        destination: GeoPoint,
        mode: TransportMode,
        city: str = "",
    ) -> TransitLeg:
        orig_s = origin.to_amap_str()
        dest_s = destination.to_amap_str()
        key = (orig_s, dest_s, mode, city.strip())
        cached = self._memo.get(key)
        if cached is not None:
            return cached
        ia = self._coord_to_idx.get(orig_s)
        ib = self._coord_to_idx.get(dest_s)
        if ia is not None and ib is not None:
            leg = TransitLeg(
                from_poi_id=orig_s,
                to_poi_id=dest_s,
                mode=mode,
                distance_m=self._dist_matrix[ia][ib],
                duration_min=self._dur_matrix[ia][ib],
                polyline=[origin, destination],
                source=self._leg_source,
            )
            self._memo[key] = leg
            return leg
        dist_m, dur_min = _estimate_leg(origin, destination, mode)
        leg = TransitLeg(
            from_poi_id=orig_s,
            to_poi_id=dest_s,
            mode=mode,
            distance_m=dist_m,
            duration_min=dur_min,
            polyline=[origin, destination],
            source="haversine_fallback",
        )
        self._memo[key] = leg
        return leg


def _summarize_pace_variant(
    pace: Literal["relaxed", "balanced"],
    days: list[DayPlan],
    unscheduled_count: int,
    *,
    is_current: bool,
) -> PaceVariantOption:
    total_stops = sum(len(d.stops) for d in days)
    day_count = len(days) or 1
    non_empty_ends = [d.stops[-1].departure_minute for d in days if d.stops]
    avg_end = round(sum(non_empty_ends) / len(non_empty_ends)) if non_empty_ends else 0
    total_transit = sum(d.total_transit_min for d in days)
    label = "从容版" if pace == "relaxed" else "均衡版"
    desc = (
        "节奏舒缓、留足拍照与休整时间，晚间更早结束"
        if pace == "relaxed"
        else "覆盖核心必打卡与餐饮动线，兼顾丰富度与舒适度"
    )
    return PaceVariantOption(
        pace=pace,
        label=label,
        description=desc,
        total_stops=total_stops,
        avg_stops_per_day=round(total_stops / day_count, 1),
        avg_end_minute=avg_end,
        total_transit_min=total_transit,
        unscheduled_count=unscheduled_count,
        is_current=is_current,
    )


def _restaurant_fits_meal_slot(
    poi: GroundedPOI,
    meal_slot: Literal["lunch", "dinner"] | None,
    weekday: int | None,
) -> bool:
    """校验候选餐厅在目标日期未闭馆，且与午/晚餐时间窗至少有 45 分钟有效营业交集。"""
    if weekday is not None and weekday in poi.closed_weekdays:
        return False
    if meal_slot == "lunch":
        slot_start, slot_end = LUNCH_WINDOW
    elif meal_slot == "dinner":
        slot_start, slot_end = DINNER_WINDOW
    else:
        return True
    overlap_start = max(poi.open_window.open_minute, slot_start)
    overlap_end = min(poi.open_window.close_minute, slot_end)
    return (overlap_end - overlap_start) >= 45


async def _build_pace_variants(
    *,
    request: TripRequest,
    active_pois: list[GroundedPOI],
    day_contexts: list[DayContext],
    weather_days: list[WeatherDay],
    current_days: list[DayPlan],
    current_unscheduled_count: int,
    dist_m: list[list[int]],
    dur_m: list[list[int]],
    index_map: dict[str, int],
    core_pois: list[GroundedPOI],
    leg_source: _LegSource,
    distance_fn: DistanceFn,
    must_visit_ids: set[str],
    must_tokens: list[str],
    hotel_anchor: GroundedPOI | None,
    return_hub_poi: GroundedPOI | None,
    candidate_restaurants: list[GroundedPOI],
    existing_memo: dict[tuple[str, str, TransportMode, str], TransitLeg] | None = None,
) -> list[PaceVariantOption]:
    """零额外地图 API 生成 relaxed / balanced 双节奏摘要供扉页一键对比。"""
    if not active_pois:
        return []
    offline_proxy = _OfflineMatrixRouteProxy(
        core_pois=core_pois,
        dist_matrix=dist_m,
        dur_matrix=dur_m,
        index_map=index_map,
        leg_source=leg_source,
        existing_memo=existing_memo,
    )
    sub_dur = _submatrix_duration(active_pois, dur_m, index_map)
    variants: list[PaceVariantOption] = []
    for pace_target in ("relaxed", "balanced"):
        if request.pace == pace_target:
            variants.append(
                _summarize_pace_variant(
                    pace_target,
                    current_days,
                    current_unscheduled_count,
                    is_current=True,
                )
            )
            continue
        alt_req = request.model_copy(update={"pace": pace_target})
        buckets = cluster_pois_into_days(
            pois=active_pois,
            day_contexts=day_contexts,
            pace=pace_target,
            duration_matrix_min=sub_dur if active_pois else None,
            must_visit_names=alt_req.must_visit,
        )
        if active_pois and any(not b for b in buckets):
            _backfill_empty_buckets(
                buckets,
                active_pois,
                day_contexts,
                must_tokens,
                alt_req.day_start_minute,
                pace=pace_target,
            )
        cap_dropped = _enforce_pace_day_capacity(
            buckets, day_contexts, pace_target, must_tokens, alt_req.day_start_minute
        )
        alt_days, alt_dropped, _warns, _core_t = await _build_all_days(
            request=alt_req,
            day_contexts=day_contexts,
            buckets=buckets,
            distance_fn=distance_fn,
            leg_source=leg_source,
            must_visit_ids=must_visit_ids,
            hotel_anchor=hotel_anchor,
            return_hub_poi=return_hub_poi,
            candidate_restaurants=candidate_restaurants,
            map_service=offline_proxy,  # type: ignore[arg-type]
        )
        alt_violations = evaluate_itinerary(
            alt_req, alt_days, weather_days, hotel_anchor=hotel_anchor
        )
        alt_working = _extract_scenic_buckets(alt_days)
        if (
            active_pois
            and any(not b for b in alt_working)
            and not any(v.severity == "error" for v in alt_violations)
            and _backfill_empty_buckets(
                alt_working,
                active_pois,
                day_contexts,
                must_tokens,
                alt_req.day_start_minute,
                pace=pace_target,
            )
        ):
            cap_dropped.extend(
                _enforce_pace_day_capacity(
                    alt_working,
                    day_contexts,
                    pace_target,
                    must_tokens,
                    alt_req.day_start_minute,
                )
            )
            alt_days, alt_dropped, _warns, _core_t = await _build_all_days(
                request=alt_req,
                day_contexts=day_contexts,
                buckets=alt_working,
                distance_fn=distance_fn,
                leg_source=leg_source,
                must_visit_ids=must_visit_ids,
                hotel_anchor=hotel_anchor,
                return_hub_poi=return_hub_poi,
                candidate_restaurants=candidate_restaurants,
                map_service=offline_proxy,  # type: ignore[arg-type]
            )
            alt_violations = evaluate_itinerary(
                alt_req, alt_days, weather_days, hotel_anchor=hotel_anchor
            )
            alt_working = _extract_scenic_buckets(alt_days)

        if any(v.severity == "error" for v in alt_violations):
            step = compute_single_repair_step(
                request=alt_req,
                days=alt_days,
                violations=alt_violations,
                active_pois=active_pois,
                weather_days=weather_days,
                current_hotel=hotel_anchor,
                candidate_hotels=[hotel_anchor] if hotel_anchor is not None else [],
                candidate_restaurants=candidate_restaurants,
                banned_restaurant_ids=set(),
                dur_matrix=dur_m,
                index_map=index_map,
                working_buckets=alt_working,
            )
            if step.changed:
                alt_working = step.working_buckets
                cap_dropped.extend(
                    _enforce_pace_day_capacity(
                        alt_working,
                        day_contexts,
                        pace_target,
                        must_tokens,
                        alt_req.day_start_minute,
                    )
                )
                repaired_banned = set(step.banned_restaurant_ids)
                repaired_restaurants = [
                    r for r in candidate_restaurants if r.poi_id not in repaired_banned
                ]
                alt_days, alt_dropped, _warns, _core_t = await _build_all_days(
                    request=alt_req,
                    day_contexts=day_contexts,
                    buckets=alt_working,
                    distance_fn=distance_fn,
                    leg_source=leg_source,
                    must_visit_ids=must_visit_ids,
                    hotel_anchor=step.new_hotel,
                    return_hub_poi=return_hub_poi,
                    candidate_restaurants=repaired_restaurants,
                    map_service=offline_proxy,  # type: ignore[arg-type]
                )
        scheduled_ids = {s.poi.poi_id for d in alt_days for s in d.stops if s.meal_slot is None}
        dropped_ids = {
            item.poi.poi_id for item in cap_dropped if item.poi.poi_id not in scheduled_ids
        }
        dropped_ids.update(p.poi_id for p in alt_dropped if p.poi_id not in scheduled_ids)
        variants.append(
            _summarize_pace_variant(
                pace_target,
                alt_days,
                len(dropped_ids),
                is_current=False,
            )
        )
    return variants


QuickEditAction = Literal[
    "remove_stop",
    "move_stop",
    "swap_restaurant",
    "insert_unscheduled",
    "switch_pace_variant",
]


class QuickEditOutcome(BaseModel):
    """结构化极速微调结果（零 LLM 调用）。"""

    itinerary: TripItinerary
    action: QuickEditAction
    summary: str
    affected_days: list[int] = Field(default_factory=list)
    elapsed_ms: float = 0.0
    changed: bool = True


async def _rebuild_day_legs_and_retime(
    *,
    day: DayPlan,
    request: TripRequest,
    hotel_anchor: GroundedPOI | None,
    return_hub_poi: GroundedPOI | None,
    map_service: MapService,
) -> DayPlan:
    """Recompute pairwise transit legs for a manually edited day stop list and retime."""
    if not day.stops:
        return day.model_copy(update={"total_transit_min": 0, "total_distance_m": 0})
    updated_stops: list[ScheduledStop] = []
    for idx, stop in enumerate(day.stops):
        if idx == 0:
            updated_stops.append(stop.model_copy(update={"transit_from_prev": None}))
            continue
        prev = day.stops[idx - 1].poi
        dist_m, dur_min = _estimate_leg(prev.location, stop.poi.location, request.transport_mode)
        leg = TransitLeg(
            from_poi_id=prev.poi_id,
            to_poi_id=stop.poi.poi_id,
            mode=request.transport_mode,
            distance_m=dist_m,
            duration_min=dur_min,
            polyline=[prev.location, stop.poi.location],
            source="haversine_fallback",
        )
        updated_stops.append(stop.model_copy(update={"transit_from_prev": leg}))
    patched_day = day.model_copy(update={"stops": updated_stops})
    return await _retime_day_with_anchors(
        day=patched_day,
        request=request,
        hotel_anchor=hotel_anchor,
        return_hub_poi=return_hub_poi,
        map_service=map_service,
    )


async def apply_quick_edit(
    *,
    itinerary: TripItinerary,
    action: QuickEditAction,
    map_service: MapService,
    day_index: int | None = None,
    poi_id: str | None = None,
    direction: Literal["up", "down"] | None = None,
    pace_target: Literal["relaxed", "balanced"] | None = None,
    poi_pool: list[GroundedPOI] | None = None,
    restaurant_pool: list[GroundedPOI] | None = None,
    weather_days: list[WeatherDay] | None = None,
    return_hub_poi: GroundedPOI | None = None,
    recall_order_pois: list[GroundedPOI] | None = None,
    total_candidates: int | None = None,
) -> QuickEditOutcome:
    """零 LLM 极速确定性微调（<200ms）：删除站点、上下调序、换顺路餐厅、插入备选、切换节奏。"""
    t0 = time.perf_counter()
    req = itinerary.request.model_copy(deep=True)
    days = [d.model_copy(deep=True) for d in itinerary.days]
    unscheduled = [u.model_copy(deep=True) for u in itinerary.unscheduled_pois]
    eff_weather = list(weather_days) if weather_days is not None else list(itinerary.weather)
    hotel = itinerary.hotel_anchor
    resolved_hub = return_hub_poi
    all_rest_pool = _dedup_pois(
        [
            *(restaurant_pool or []),
            *[
                s.poi
                for d in days
                for s in d.stops
                if s.meal_slot is not None or s.poi.category == "food"
            ],
        ]
    )

    affected_days: list[int] = []
    summary = "未检测到变更"
    changed = False

    if action == "switch_pace_variant":
        target = pace_target or ("relaxed" if req.pace != "relaxed" else "balanced")
        if target == req.pace and itinerary.pace_variants:
            return QuickEditOutcome(
                itinerary=itinerary,
                action=action,
                summary=f"当前已是{'从容版' if target == 'relaxed' else '均衡版'}",
                affected_days=[],
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                changed=False,
            )
        all_attractions = _dedup_pois(
            [
                *[s.poi for d in days for s in d.stops if s.meal_slot is None],
                *[u.poi for u in unscheduled],
                *(poi_pool or []),
            ]
        )
        # 仅保留当前已选与备选池内的景点，避免把用户未勾选的候选项误塞进来
        active_ids = {
            *[s.poi.poi_id for d in days for s in d.stops if s.meal_slot is None],
            *[u.poi.poi_id for u in unscheduled],
        }
        active_attractions = [p for p in all_attractions if p.poi_id in active_ids]
        switched_req = req.model_copy(update={"pace": target})
        opt = await optimize_itinerary(
            request=switched_req,
            pois=active_attractions,
            map_service=map_service,
            weather=eff_weather,
            hotels=[hotel] if hotel is not None else [],
            restaurants=all_rest_pool,
            selected_hotel=hotel,
            return_hub_poi=resolved_hub,
            recall_order_pois=recall_order_pois,
            total_candidates=total_candidates or itinerary.metrics.total_candidates,
            max_repair_rounds=1,
        )
        preserved = opt.itinerary.model_copy(
            update={
                "logistics": itinerary.logistics,
                "sources": list(itinerary.sources),
            }
        )
        label = "从容版" if target == "relaxed" else "均衡版"
        return QuickEditOutcome(
            itinerary=preserved,
            action=action,
            summary=f"已切换为「{label}」，站点密度与每日结束时间已重算",
            affected_days=[d.day_index for d in preserved.days],
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            changed=True,
        )

    day_by_idx = {d.day_index: i for i, d in enumerate(days)}

    if action == "remove_stop":
        if not poi_id:
            return QuickEditOutcome(
                itinerary=itinerary,
                action=action,
                summary="缺少待移出的站点 ID",
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                changed=False,
            )
        target_pos = None
        if day_index is not None and day_index in day_by_idx:
            d_pos = day_by_idx[day_index]
            s_idx = next(
                (i for i, s in enumerate(days[d_pos].stops) if s.poi.poi_id == poi_id),
                None,
            )
            if s_idx is not None:
                target_pos = (d_pos, s_idx)
        if target_pos is None:
            for d_pos, d in enumerate(days):
                s_idx = next((i for i, s in enumerate(d.stops) if s.poi.poi_id == poi_id), None)
                if s_idx is not None:
                    target_pos = (d_pos, s_idx)
                    break
        if target_pos is not None:
            d_pos, s_idx = target_pos
            removed = days[d_pos].stops.pop(s_idx)
            days[d_pos] = await _rebuild_day_legs_and_retime(
                day=days[d_pos],
                request=req,
                hotel_anchor=hotel,
                return_hub_poi=resolved_hub,
                map_service=map_service,
            )
            if removed.meal_slot is None and all(
                u.poi.poi_id != removed.poi.poi_id for u in unscheduled
            ):
                unscheduled.append(
                    UnscheduledPOI(
                        poi=removed.poi.model_copy(deep=True),
                        reason="other",
                        reason_detail="已手动移入备选池",
                    )
                )
            affected_days = [days[d_pos].day_index]
            summary = (
                f"已将「{removed.poi.name}」移入备选池（Day {days[d_pos].day_index} 已顺延重排）"
            )
            changed = True

    elif action == "move_stop":
        if (
            day_index is None
            or day_index not in day_by_idx
            or not poi_id
            or direction
            not in (
                "up",
                "down",
            )
        ):
            return QuickEditOutcome(
                itinerary=itinerary,
                action=action,
                summary="调整顺序参数不完整",
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                changed=False,
            )
        d_pos = day_by_idx[day_index]
        stops = days[d_pos].stops
        s_idx = next((i for i, s in enumerate(stops) if s.poi.poi_id == poi_id), None)
        if s_idx is not None:
            swap_idx = s_idx - 1 if direction == "up" else s_idx + 1
            if 0 <= swap_idx < len(stops):
                stops[s_idx], stops[swap_idx] = stops[swap_idx], stops[s_idx]
                moved_name = stops[swap_idx].poi.name
                days[d_pos] = await _rebuild_day_legs_and_retime(
                    day=days[d_pos],
                    request=req,
                    hotel_anchor=hotel,
                    return_hub_poi=resolved_hub,
                    map_service=map_service,
                )
                affected_days = [day_index]
                dir_label = "上移" if direction == "up" else "下移"
                summary = f"已在 Day {day_index} 将「{moved_name}」{dir_label}并重算通勤时间"
                changed = True

    elif action == "swap_restaurant":
        if day_index is None or day_index not in day_by_idx or not poi_id:
            return QuickEditOutcome(
                itinerary=itinerary,
                action=action,
                summary="缺少待替换的餐厅参数",
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                changed=False,
            )
        d_pos = day_by_idx[day_index]
        stops = days[d_pos].stops
        s_idx = next((i for i, s in enumerate(stops) if s.poi.poi_id == poi_id), None)
        if s_idx is not None:
            old_stop = stops[s_idx]
            used_all_ids = {
                s.poi.poi_id for d in days for s in d.stops if s.poi.poi_id != old_stop.poi.poi_id
            }
            anchor_points: list[GeoPoint] = []
            if s_idx > 0:
                anchor_points.append(stops[s_idx - 1].poi.location)
            if s_idx + 1 < len(stops):
                anchor_points.append(stops[s_idx + 1].poi.location)
            if not anchor_points:
                anchor_points.append(old_stop.poi.location)

            def _avg_dist_km(poi: GroundedPOI) -> float:
                return sum(poi.location.haversine_km(pt) for pt in anchor_points) / len(
                    anchor_points
                )

            diet_pool = (
                filter_restaurants_by_dietary(all_rest_pool, req.dietary_restrictions)
                if req.dietary_restrictions
                else all_rest_pool
            )
            eligible_pool = diet_pool or all_rest_pool
            day_weekday = days[d_pos].weekday
            meal_slot = old_stop.meal_slot
            slot_eligible = [
                r for r in eligible_pool if _restaurant_fits_meal_slot(r, meal_slot, day_weekday)
            ]
            cands = [
                r
                for r in slot_eligible
                if r.poi_id != old_stop.poi.poi_id and r.poi_id not in used_all_ids
            ]
            if not cands:
                cands = [r for r in slot_eligible if r.poi_id != old_stop.poi.poi_id]
            if cands:
                cands.sort(
                    key=lambda r: (
                        round(_avg_dist_km(r) / 2.0),
                        -(1 if (r.raw_metadata or {}).get("social_hot") else 0),
                        -(r.rating if r.rating is not None else 0.0),
                        _avg_dist_km(r),
                    )
                )
                chosen = cands[0]
                sig = [
                    str(x).strip()
                    for x in ((chosen.raw_metadata or {}).get("signature_items") or [])
                    if str(x).strip()
                ]
                note = f"顺路替换为 {chosen.name}"
                if sig:
                    note += f"（必点：{'、'.join(sig[:2])}）"
                stops[s_idx] = old_stop.model_copy(
                    update={"poi": chosen.model_copy(deep=True), "notes": note}
                )
                days[d_pos] = await _rebuild_day_legs_and_retime(
                    day=days[d_pos],
                    request=req,
                    hotel_anchor=hotel,
                    return_hub_poi=resolved_hub,
                    map_service=map_service,
                )
                affected_days = [day_index]
                summary = (
                    f"已将 Day {day_index}「{old_stop.poi.name}」替换为顺路餐厅「{chosen.name}」"
                )
                changed = True
            else:
                summary = "当前备选池暂无符合该用餐时段的顺路餐厅"

    elif action == "insert_unscheduled":
        if not poi_id:
            return QuickEditOutcome(
                itinerary=itinerary,
                action=action,
                summary="缺少待插入的备选景点 ID",
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                changed=False,
            )
        target_item = next((u for u in unscheduled if u.poi.poi_id == poi_id), None)
        if target_item is not None and days:
            if day_index is not None and day_index in day_by_idx:
                d_pos = day_by_idx[day_index]
            else:
                d_pos = min(
                    range(len(days)),
                    key=lambda i: sum(1 for s in days[i].stops if s.meal_slot is None),
                )
            chosen_day = days[d_pos]
            existing_scenic = [s.poi for s in chosen_day.stops if s.meal_slot is None]
            bucket = _dedup_pois([*existing_scenic, target_item.poi])
            all_attractions = _dedup_pois(
                [
                    *[s.poi for d in days for s in d.stops if s.meal_slot is None],
                    *[u.poi for u in unscheduled],
                    *(poi_pool or []),
                ]
            )
            day_contexts = _build_day_contexts(req, eff_weather)
            ctx = day_contexts[d_pos]
            (
                core_pois,
                dist_m,
                dur_m,
                index_map,
                leg_source,
                _is_estimated,
            ) = await _build_core_matrix(
                bucket, hotel, resolved_hub, map_service, req.transport_mode
            )
            route_proxy = _OfflineMatrixRouteProxy(
                core_pois=core_pois,
                dist_matrix=dist_m,
                dur_matrix=dur_m,
                index_map=index_map,
                leg_source=leg_source,
            )
            distance_fn = _make_distance_fn(dist_m, dur_m, index_map, req.transport_mode)
            must_ids = _resolve_must_visit_ids(all_attractions, req.must_visit)
            used_other_rest = {
                s.poi.poi_id
                for idx_i, d in enumerate(days)
                if idx_i != d_pos
                for s in d.stops
                if s.meal_slot is not None
            }
            rebuilt_day, dropped_day, _warns, _core_t = await _build_single_day_plan(
                request=req,
                day_ctx=ctx,
                bucket=bucket,
                distance_fn=distance_fn,
                leg_source=leg_source,
                must_visit_ids=must_ids,
                hotel_anchor=hotel,
                return_hub_poi=resolved_hub,
                candidate_restaurants=all_rest_pool,
                used_restaurant_ids=used_other_rest,
                map_service=route_proxy,  # type: ignore[arg-type]
            )
            rebuilt_ids = {s.poi.poi_id for s in rebuilt_day.stops if s.meal_slot is None}
            if target_item.poi.poi_id in rebuilt_ids:
                days[d_pos] = rebuilt_day
                unscheduled = [u for u in unscheduled if u.poi.poi_id != target_item.poi.poi_id]
                for dp in dropped_day:
                    if dp.poi_id not in rebuilt_ids and all(
                        u.poi.poi_id != dp.poi_id for u in unscheduled
                    ):
                        reason, detail = _classify_tsptw_dropped(dp, day_contexts, req)
                        unscheduled.append(
                            UnscheduledPOI(poi=dp, reason=reason, reason_detail=detail)
                        )
                affected_days = [chosen_day.day_index]
                summary = f"已将备选景点「{target_item.poi.name}」加入 Day {chosen_day.day_index}"
                changed = True
            else:
                summary = (
                    f"Day {chosen_day.day_index} 时间窗或闭馆日冲突，"
                    f"无法插入「{target_item.poi.name}」"
                )

    if not changed:
        return QuickEditOutcome(
            itinerary=itinerary,
            action=action,
            summary=summary,
            affected_days=[],
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            changed=False,
        )

    violations = evaluate_itinerary(req, days, eff_weather, hotel_anchor=hotel)
    orig_scheduled_ids = {
        s.poi.poi_id for d in itinerary.days for s in d.stops if s.meal_slot is None
    }
    scheduled_attractions = _dedup_pois(
        [s.poi for d in days for s in d.stops if s.meal_slot is None]
    )
    scheduled_ids = {p.poi_id for p in scheduled_attractions}

    # 构建纯内存零外部 API 的景点+锚点矩阵，严格按不含午晚餐口径重算核心通勤与基线
    metric_entities: list[GroundedPOI] = list(scheduled_attractions)
    if hotel is not None and all(e.poi_id != hotel.poi_id for e in metric_entities):
        metric_entities.append(hotel)
    if resolved_hub is not None and all(e.poi_id != resolved_hub.poi_id for e in metric_entities):
        metric_entities.append(resolved_hub)
    m_size = len(metric_entities)
    m_dist = [[0] * m_size for _ in range(m_size)]
    m_dur = [[0] * m_size for _ in range(m_size)]
    m_index = {ent.poi_id: idx for idx, ent in enumerate(metric_entities)}
    for i in range(m_size):
        for j in range(m_size):
            if i == j:
                continue
            leg_dist, leg_dur = _estimate_leg(
                metric_entities[i].location,
                metric_entities[j].location,
                req.transport_mode,
            )
            m_dist[i][j] = leg_dist
            m_dur[i][j] = leg_dur
    metric_distance_fn = _make_distance_fn(m_dist, m_dur, m_index, req.transport_mode)
    core_transit_total = sum(
        _compute_core_chain_transit_min(
            day=d,
            hotel_anchor=hotel,
            end_anchor=_day_end_anchor(req, d.day_index, hotel, resolved_hub),
            distance_fn=metric_distance_fn,
        )
        for d in days
    )

    attraction_set_changed = (
        action in ("remove_stop", "insert_unscheduled") or scheduled_ids != orig_scheduled_ids
    )
    if attraction_set_changed and scheduled_attractions:
        recall_source = (
            recall_order_pois if recall_order_pois is not None else scheduled_attractions
        )
        recall_ordered_scheduled = _dedup_pois(
            [
                *[p for p in recall_source if p.poi_id in scheduled_ids],
                *scheduled_attractions,
            ]
        )
        eff_baselines = compute_baselines(
            request=req,
            pois=recall_ordered_scheduled,
            dist_matrix=m_dist,
            dur_matrix=m_dur,
            index_map=m_index,
            hotel_anchor=hotel,
            weather=eff_weather,
        )
    elif attraction_set_changed:
        eff_baselines = []
    else:
        eff_baselines = list(itinerary.metrics.baselines)

    eff_grounded_count = max(len(scheduled_attractions), itinerary.metrics.grounded_count)
    eff_total_candidates = max(
        total_candidates or itinerary.metrics.total_candidates,
        eff_grounded_count,
    )
    metrics = _compute_metrics(
        days=days,
        violations=violations,
        baselines=eff_baselines,
        grounded_count=eff_grounded_count,
        total_candidates=eff_total_candidates,
        attraction_transit_min=core_transit_total,
        request=req,
        hotel_anchor=hotel,
    )
    updated_variants = [
        _summarize_pace_variant(v.pace, days, len(unscheduled), is_current=True)
        if v.pace == req.pace
        else v.model_copy(update={"is_current": False})
        for v in itinerary.pace_variants
    ]
    updated_itinerary = itinerary.model_copy(
        update={
            "request": req,
            "days": days,
            "unscheduled_pois": unscheduled,
            "violations": violations,
            "metrics": metrics,
            "pace_variants": updated_variants,
        }
    )
    return QuickEditOutcome(
        itinerary=updated_itinerary,
        action=action,
        summary=summary,
        affected_days=affected_days,
        elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        changed=True,
    )
