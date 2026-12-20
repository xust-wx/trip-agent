"""Confidence-tiered Hard-Constraint Critic and ordered budget downgrade proposals."""

from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass

from trip_agent.optimizer.meals import filter_restaurants_by_dietary
from trip_agent.schemas import (
    ConstraintViolation,
    DayPlan,
    GroundedPOI,
    ScheduledStop,
    TransportMode,
    TripRequest,
    WeatherDay,
)

_RETURN_BUFFER_MIN = 90
_BUDGET_ERROR_TOLERANCE_RATIO = 1.15
_RAINY_OUTDOOR_ERROR_MIN = 120
_EPS = 1e-6

_HOTEL_GUESTS_PER_ROOM = 2
_TAXI_CAPACITY = 4
_TRANSIT_BASE_CNY = 3.0
_TRANSIT_BASE_KM = 6.0
_TRANSIT_PER_KM_CNY = 0.4
_TRANSIT_MAX_LEG_CNY = 10.0
_DRIVING_BASE_CNY = 14.0
_DRIVING_BASE_KM = 3.0
_DRIVING_PER_KM_CNY = 2.6

_APPROX_SPEED_M_PER_MIN: dict[TransportMode, int] = {
    "walking": 75,
    "transit": 300,
    "driving": 400,
}


@dataclass(frozen=True)
class CostBreakdown:
    """Estimated land costs (CNY) and price-confidence coverage across costed entities."""

    land_cost_cny: float
    hotel_cost_cny: float
    ticket_cost_cny: float
    meal_cost_cny: float
    transit_cost_cny: float
    high_med_confidence_ratio: float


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


def _is_meal_stop(stop: ScheduledStop) -> bool:
    return stop.meal_slot is not None or stop.poi.category == "food"


def _is_valid_priced_option(poi: GroundedPOI) -> bool:
    """Reject unknown-price heuristic placeholders (0.0 CNY with low confidence)."""
    return poi.estimated_cost_cny > 0.0 or poi.price_confidence in ("high", "medium")


def _estimate_leg_cost_cny(mode: TransportMode, distance_m: int, traveler_count: int) -> float:
    if distance_m <= 0 or mode == "walking":
        return 0.0
    dist_km = distance_m / 1000.0
    if mode == "driving":
        vehicles = max(1, math.ceil(traveler_count / _TAXI_CAPACITY))
        fare = _DRIVING_BASE_CNY + max(0.0, dist_km - _DRIVING_BASE_KM) * _DRIVING_PER_KM_CNY
        return fare * vehicles
    fare = min(
        _TRANSIT_MAX_LEG_CNY,
        _TRANSIT_BASE_CNY + max(0.0, dist_km - _TRANSIT_BASE_KM) * _TRANSIT_PER_KM_CNY,
    )
    return fare * traveler_count


def _estimate_day_transit_cost(
    day: DayPlan,
    default_mode: TransportMode,
    traveler_count: int,
) -> float:
    total = 0.0
    known_distance_m = 0
    for stop in day.stops:
        if stop.transit_from_prev is not None:
            leg = stop.transit_from_prev
            known_distance_m += leg.distance_m
            total += _estimate_leg_cost_cny(leg.mode, leg.distance_m, traveler_count)

    extra_m = max(0, day.total_distance_m - known_distance_m)
    if extra_m > 0:
        total += _estimate_leg_cost_cny(default_mode, extra_m, traveler_count)
    elif (
        day.total_distance_m == 0
        and known_distance_m == 0
        and day.total_transit_min > 0
        and default_mode != "walking"
    ):
        approx_m = day.total_transit_min * _APPROX_SPEED_M_PER_MIN[default_mode]
        total += _estimate_leg_cost_cny(default_mode, approx_m, traveler_count)
    return total


def _effective_budget_cny(request: TripRequest) -> float | None:
    if request.budget_cny is None:
        return None
    travelers = max(1, request.traveler_count)
    if request.budget_scope == "per_person":
        return float(request.budget_cny) * travelers
    return float(request.budget_cny)


def _assess_cost(
    request: TripRequest,
    days: list[DayPlan],
    hotel_anchor: GroundedPOI | None,
) -> tuple[CostBreakdown, int, int]:
    travelers = max(1, request.traveler_count)
    hotel_nights = max(0, request.days - 1) if hotel_anchor is not None else 0
    rooms = max(1, math.ceil(travelers / _HOTEL_GUESTS_PER_ROOM))

    hotel_cost = (
        hotel_anchor.estimated_cost_cny * hotel_nights * rooms
        if (hotel_anchor is not None and hotel_nights > 0)
        else 0.0
    )

    ticket_cost = 0.0
    meal_cost = 0.0
    transit_cost = 0.0
    high_med_count = 0
    total_costed = 0

    if hotel_anchor is not None and hotel_nights > 0:
        total_costed += 1
        if hotel_anchor.price_confidence in ("high", "medium"):
            high_med_count += 1

    for day in days:
        transit_cost += _estimate_day_transit_cost(day, request.transport_mode, travelers)
        for stop in day.stops:
            total_costed += 1
            if stop.poi.price_confidence in ("high", "medium"):
                high_med_count += 1
            if _is_meal_stop(stop):
                meal_cost += stop.poi.estimated_cost_cny * travelers
            elif stop.poi.category != "hotel":
                ticket_cost += stop.poi.estimated_cost_cny * travelers

    ratio = (high_med_count / total_costed) if total_costed > 0 else 0.0
    hotel_rounded = round(hotel_cost, 2)
    ticket_rounded = round(ticket_cost, 2)
    meal_rounded = round(meal_cost, 2)
    transit_rounded = round(transit_cost, 2)
    land_rounded = round(hotel_rounded + ticket_rounded + meal_rounded + transit_rounded, 2)

    breakdown = CostBreakdown(
        land_cost_cny=land_rounded,
        hotel_cost_cny=hotel_rounded,
        ticket_cost_cny=ticket_rounded,
        meal_cost_cny=meal_rounded,
        transit_cost_cny=transit_rounded,
        high_med_confidence_ratio=ratio,
    )
    return breakdown, high_med_count, total_costed


def estimate_trip_cost(
    request: TripRequest,
    days: list[DayPlan],
    hotel_anchor: GroundedPOI | None,
) -> CostBreakdown:
    """Compute itemised land costs and high/medium price-confidence coverage."""
    breakdown, _, _ = _assess_cost(request, days, hotel_anchor)
    return breakdown


def _resolve_day_date(day: DayPlan, start_date_str: str) -> str:
    if day.date:
        return day.date
    base = dt.date.fromisoformat(start_date_str)
    return (base + dt.timedelta(days=max(0, day.day_index - 1))).isoformat()


def _resolve_day_weekday(day: DayPlan, resolved_date: str) -> int:
    if day.weekday is not None:
        return day.weekday
    return dt.date.fromisoformat(resolved_date).weekday()


def _effective_day_end(request: TripRequest, day_index: int) -> int:
    if day_index == request.days and request.return_departure_minute is not None:
        return min(request.day_end_minute, request.return_departure_minute - _RETURN_BUFFER_MIN)
    return request.day_end_minute


def _infer_tail_transit_min(day: DayPlan) -> int:
    if not day.stops:
        return 0
    accounted = 0
    for idx, stop in enumerate(day.stops):
        if stop.transit_from_prev is not None:
            accounted += stop.transit_from_prev.duration_min
        elif idx > 0:
            accounted += max(0, stop.arrival_minute - day.stops[idx - 1].departure_minute)
    return max(0, day.total_transit_min - accounted)


def _stop_visit_duration(stop: ScheduledStop) -> int:
    raw = stop.departure_minute - stop.arrival_minute - stop.wait_minute
    return raw if raw > 0 else stop.poi.suggested_duration_min


def _evaluate_single_day(
    day: DayPlan,
    request: TripRequest,
    weather_by_date: dict[str, WeatherDay],
) -> list[ConstraintViolation]:
    """Evaluate closed weekdays, opening windows, day overtime, and rainy outdoor rules."""
    violations: list[ConstraintViolation] = []
    day_date = _resolve_day_date(day, request.start_date)
    day_weekday = _resolve_day_weekday(day, day_date)
    eff_end = _effective_day_end(request, day.day_index)

    for stop in day.stops:
        if day_weekday in stop.poi.closed_weekdays:
            violations.append(
                ConstraintViolation(
                    code="CLOSED_ON_WEEKDAY",
                    severity="error",
                    day_index=day.day_index,
                    poi_name=stop.poi.name,
                    message=(
                        f"第 {day.day_index} 天（{day_date}，weekday={day_weekday}）"
                        f"安排了闭馆景点「{stop.poi.name}」"
                    ),
                )
            )

        service_start = stop.arrival_minute + stop.wait_minute
        open_min = stop.poi.open_window.open_minute
        close_min = stop.poi.open_window.close_minute
        if (
            stop.departure_minute < stop.arrival_minute
            or service_start < open_min
            or stop.departure_minute > close_min
        ):
            win_str = stop.poi.open_window.to_hhmm_str()
            violations.append(
                ConstraintViolation(
                    code="OUTSIDE_OPEN_WINDOW",
                    severity="error",
                    day_index=day.day_index,
                    poi_name=stop.poi.name,
                    message=(
                        f"第 {day.day_index} 天「{stop.poi.name}」游览时段 "
                        f"{stop.time_range_str} 超出营业时间窗 {win_str}"
                    ),
                )
            )

    if day.stops:
        max_stop_dep = max(s.departure_minute for s in day.stops)
        tail_min = _infer_tail_transit_min(day)
        effective_finish = max(max_stop_dep, day.stops[-1].departure_minute + tail_min)
        if effective_finish > eff_end:
            violations.append(
                ConstraintViolation(
                    code="DAY_OVERTIME",
                    severity="error",
                    day_index=day.day_index,
                    poi_name=day.stops[-1].poi.name,
                    message=(
                        f"第 {day.day_index} 天结束时间（{effective_finish} min）"
                        f"超过当日有效截止线（{eff_end} min）"
                    ),
                )
            )

    w_day = weather_by_date.get(day_date)
    if w_day is not None and w_day.is_rainy:
        outdoor_stops = [
            s
            for s in day.stops
            if not s.poi.indoor and not _is_meal_stop(s) and s.poi.category != "hotel"
        ]
        if outdoor_stops:
            total_outdoor_min = sum(_stop_visit_duration(s) for s in outdoor_stops)
            rain_severity = "error" if total_outdoor_min >= _RAINY_OUTDOOR_ERROR_MIN else "warning"
            for stop in outdoor_stops:
                violations.append(
                    ConstraintViolation(
                        code="RAINY_OUTDOOR_CONFLICT",
                        severity=rain_severity,
                        day_index=day.day_index,
                        poi_name=stop.poi.name,
                        message=(
                            f"第 {day.day_index} 天（{day_date}，{w_day.day_weather}）"
                            f"安排了户外景点「{stop.poi.name}」"
                            f"（当日户外合计 {total_outdoor_min} min）"
                        ),
                    )
                )

    return violations


def evaluate_itinerary(
    request: TripRequest,
    days: list[DayPlan],
    weather: list[WeatherDay],
    hotel_anchor: GroundedPOI | None = None,
) -> list[ConstraintViolation]:
    """Audit all days against the 6 hard/soft constraints and return violations."""
    violations: list[ConstraintViolation] = []
    weather_by_date: dict[str, WeatherDay] = {w.date: w for w in weather}

    for day in days:
        violations.extend(_evaluate_single_day(day, request, weather_by_date))

    all_pois = [stop.poi for day in days for stop in day.stops]
    for raw_must in request.must_visit:
        clean_must = raw_must.strip()
        if not clean_must:
            continue
        token = _normalize_token(clean_must)
        if not any(_poi_matches_token(poi, token) for poi in all_pois):
            violations.append(
                ConstraintViolation(
                    code="MUST_VISIT_MISSING",
                    severity="error",
                    day_index=None,
                    poi_name=clean_must,
                    message=f"必去景点「{clean_must}」未包含在当前行程中",
                )
            )

    effective_budget = _effective_budget_cny(request)
    if effective_budget is not None:
        breakdown, high_med_count, total_costed = _assess_cost(request, days, hotel_anchor)
        if breakdown.land_cost_cny > effective_budget + _EPS:
            has_hm_majority = total_costed > 0 and (high_med_count * 2 >= total_costed)
            exceeds_tolerance = (
                breakdown.land_cost_cny > effective_budget * _BUDGET_ERROR_TOLERANCE_RATIO + _EPS
            )
            severity = "error" if (has_hm_majority and exceeds_tolerance) else "warning"
            over_pct = ((breakdown.land_cost_cny - effective_budget) / effective_budget) * 100.0
            violations.append(
                ConstraintViolation(
                    code="BUDGET_EXCEEDED",
                    severity=severity,
                    day_index=None,
                    poi_name=None,
                    message=(
                        f"预估落地总花费 ¥{breakdown.land_cost_cny:.0f} 超出预算 "
                        f"¥{effective_budget:.0f}（+{over_pct:.1f}%；"
                        f"高/中置信价格占比 {breakdown.high_med_confidence_ratio:.0%}）"
                    ),
                )
            )

    return violations


def _pick_cheaper_hotel(
    hotel_anchor: GroundedPOI | None,
    candidate_hotels: list[GroundedPOI],
    hotel_nights: int,
    rooms: int,
) -> tuple[GroundedPOI | None, float]:
    if hotel_anchor is None or hotel_nights <= 0:
        return hotel_anchor, 0.0
    cheaper = [
        h
        for h in candidate_hotels
        if h.poi_id != hotel_anchor.poi_id
        and h.estimated_cost_cny < hotel_anchor.estimated_cost_cny - _EPS
        and _is_valid_priced_option(h)
    ]
    if not cheaper:
        return hotel_anchor, 0.0
    cheaper.sort(
        key=lambda h: (
            h.estimated_cost_cny,
            0
            if h.price_source == "ctrip_reference"
            else (1 if h.price_confidence in ("high", "medium") else 2),
            -(h.rating if h.rating is not None else 0.0),
            h.poi_id,
        )
    )
    best = cheaper[0]
    saved = (hotel_anchor.estimated_cost_cny - best.estimated_cost_cny) * hotel_nights * rooms
    return best, saved


def _pick_expensive_meals_to_replace(
    days: list[DayPlan],
    candidate_restaurants: list[GroundedPOI],
    dietary_restrictions: list[str],
    must_tokens: list[str],
    travelers: int,
    projected_cost: float,
    error_limit: float,
) -> tuple[set[str], float]:
    if projected_cost <= error_limit or not candidate_restaurants:
        return set(), projected_cost

    eligible_restaurants = filter_restaurants_by_dietary(
        candidate_restaurants,
        dietary_restrictions=dietary_restrictions,
    )
    used_meal_ids = {s.poi.poi_id for d in days for s in d.stops if _is_meal_stop(s)}
    alt_pool: list[GroundedPOI] = []
    seen_alt: set[str] = set()
    for rest in eligible_restaurants:
        if (
            rest.poi_id in used_meal_ids
            or rest.poi_id in seen_alt
            or not _is_valid_priced_option(rest)
        ):
            continue
        seen_alt.add(rest.poi_id)
        alt_pool.append(rest)
    alt_pool.sort(
        key=lambda r: (r.estimated_cost_cny, -(r.rating if r.rating is not None else 0.0), r.poi_id)
    )
    if not alt_pool:
        return set(), projected_cost

    # Aggregate unit price and occurrence count per scheduled non-must restaurant ID.
    meal_groups: dict[str, tuple[float, int]] = {}
    for day in days:
        for stop in day.stops:
            if not _is_meal_stop(stop) or _is_must_visit(stop.poi, must_tokens):
                continue
            pid = stop.poi.poi_id
            prev_price, prev_cnt = meal_groups.get(pid, (stop.poi.estimated_cost_cny, 0))
            meal_groups[pid] = (prev_price, prev_cnt + 1)

    ordered_meals = sorted(meal_groups.items(), key=lambda item: (-item[1][0], item[0]))
    remove_ids: set[str] = set()
    alt_idx = 0
    for pid, (unit_cost, count) in ordered_meals:
        if projected_cost <= error_limit or alt_idx >= len(alt_pool):
            break
        if alt_idx + count > len(alt_pool):
            continue
        alts = alt_pool[alt_idx : alt_idx + count]
        replacement_unit_sum = sum(a.estimated_cost_cny for a in alts)
        old_total = unit_cost * count * travelers
        new_total = replacement_unit_sum * travelers
        if new_total >= old_total - _EPS:
            continue
        remove_ids.add(pid)
        alt_idx += count
        projected_cost -= old_total - new_total

    return remove_ids, projected_cost


def _pick_droppable_attractions(
    days: list[DayPlan],
    must_tokens: list[str],
    travelers: int,
    projected_cost: float,
    error_limit: float,
) -> set[str]:
    if projected_cost <= error_limit:
        return set()

    attraction_savings: dict[str, tuple[float, int]] = {}
    for day in days:
        for stop in day.stops:
            if _is_meal_stop(stop) or stop.poi.category == "hotel":
                continue
            if _is_must_visit(stop.poi, must_tokens):
                continue
            if stop.poi.estimated_cost_cny <= 0.0:
                continue
            pid = stop.poi.poi_id
            add_cost = stop.poi.estimated_cost_cny * travelers
            prev_cost, prev_prio = attraction_savings.get(pid, (0.0, stop.poi.priority))
            attraction_savings[pid] = (prev_cost + add_cost, min(prev_prio, stop.poi.priority))

    ordered_droppable = sorted(
        attraction_savings.items(),
        key=lambda item: (-item[1][0], item[1][1], item[0]),
    )
    remove_ids: set[str] = set()
    for pid, (savings, _) in ordered_droppable:
        if projected_cost <= error_limit:
            break
        remove_ids.add(pid)
        projected_cost -= savings
    return remove_ids


def suggest_budget_downgrade(
    request: TripRequest,
    days: list[DayPlan],
    hotel_anchor: GroundedPOI | None,
    candidate_hotels: list[GroundedPOI],
    candidate_restaurants: list[GroundedPOI],
) -> tuple[GroundedPOI | None, set[str], bool]:
    """Propose ordered cost reductions: cheaper hotel/restaurants -> costly non-must-visit POIs.

    Never emits ``BUDGET_EXCEEDED`` fixes when confidence ratio < 0.5 or overage <= 15%,
    and never puts any ``must_visit`` attraction into ``remove_poi_ids``.
    """
    effective_budget = _effective_budget_cny(request)
    if effective_budget is None:
        return hotel_anchor, set(), False

    breakdown, high_med_count, total_costed = _assess_cost(request, days, hotel_anchor)
    has_hm_majority = total_costed > 0 and (high_med_count * 2 >= total_costed)
    error_limit = effective_budget * _BUDGET_ERROR_TOLERANCE_RATIO + _EPS
    if not (has_hm_majority and breakdown.land_cost_cny > error_limit):
        return hotel_anchor, set(), False

    travelers = max(1, request.traveler_count)
    hotel_nights = max(0, request.days - 1)
    rooms = max(1, math.ceil(travelers / _HOTEL_GUESTS_PER_ROOM))

    # 1) Swap to a cheaper valid hotel first.
    new_hotel, hotel_saved = _pick_cheaper_hotel(
        hotel_anchor=hotel_anchor,
        candidate_hotels=candidate_hotels,
        hotel_nights=hotel_nights,
        rooms=rooms,
    )
    projected_cost = breakdown.land_cost_cny - hotel_saved
    changed = hotel_saved > 0.0

    must_tokens = [_normalize_token(m) for m in request.must_visit if m.strip()]

    # 1.5) Swap expensive scheduled meals if unused cheaper candidate restaurants exist.
    drop_meal_ids, projected_cost = _pick_expensive_meals_to_replace(
        days=days,
        candidate_restaurants=candidate_restaurants,
        dietary_restrictions=request.dietary_restrictions,
        must_tokens=must_tokens,
        travelers=travelers,
        projected_cost=projected_cost,
        error_limit=error_limit,
    )

    # 2) Drop costly non-must-visit attractions (highest cost, lowest priority).
    drop_poi_ids = _pick_droppable_attractions(
        days=days,
        must_tokens=must_tokens,
        travelers=travelers,
        projected_cost=projected_cost,
        error_limit=error_limit,
    )

    remove_poi_ids = drop_meal_ids | drop_poi_ids
    if remove_poi_ids:
        changed = True

    return new_hotel, remove_poi_ids, changed
