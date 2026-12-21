"""Baseline-1 (Pure LLM End-to-End) dual-metric comparator and optional LLM-as-a-Judge."""

from __future__ import annotations

import datetime as dt
import re
import sys
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_SRC = REPO_ROOT / "backend" / "src"
EVAL_DIR = REPO_ROOT / "eval"
for _bootstrap_path in (BACKEND_SRC, EVAL_DIR):
    if str(_bootstrap_path) not in sys.path:
        sys.path.insert(0, str(_bootstrap_path))

from trip_agent.llm import LLMClientProtocol
from trip_agent.mcp_client import MapService, TravelMatrixResult
from trip_agent.optimizer import evaluate_itinerary, optimize_itinerary
from trip_agent.schemas import (
    DayPlan,
    GroundedPOI,
    POICandidate,
    POICategory,
    ScheduledStop,
    TransitLeg,
    TripItinerary,
    TripRequest,
    WeatherDay,
    minutes_to_hhmm,
)

_HHMM_RE = re.compile(r"^\s*(-?\d{1,3})\s*[:：]\s*(\d{2})\s*$")
_VALID_CATEGORIES: frozenset[str] = frozenset(
    {"scenic", "museum", "food", "shopping", "nature", "nightlife", "hotel", "other"}
)
_CATEGORY_ALIASES: dict[str, POICategory] = {
    "attraction": "scenic",
    "sight": "scenic",
    "landmark": "scenic",
    "restaurant": "food",
    "dining": "food",
    "meal": "food",
    "park": "nature",
    "culture": "museum",
    "shop": "shopping",
    "market": "shopping",
    "bar": "nightlife",
    "accommodation": "hotel",
}
_HALLUCINATION_HINTS: tuple[str, ...] = ("幻觉", "未对齐", "hallucinat", "不存在")


class PureLLMRawStop(BaseModel):
    """Unconstrained single stop proposed directly by a Pure LLM planner."""

    name: str
    category: str = "scenic"
    start_time: str = "09:30"
    duration_min: int = 90


class PureLLMRawDay(BaseModel):
    """Unconstrained single day schedule proposed directly by a Pure LLM planner."""

    day_index: int
    stops: list[PureLLMRawStop] = Field(default_factory=list)


class PureLLMRawItinerary(BaseModel):
    """Raw structured itinerary produced by Baseline-1 Pure LLM without tool grounding."""

    hotel_name: str | None = None
    days: list[PureLLMRawDay] = Field(default_factory=list)


class PureLLMComparisonResult(BaseModel):
    """Dual-metric comparison between Baseline-1 Pure LLM and TripAgent."""

    simulated: bool
    status: Literal["ok", "error"]
    error: str = ""
    raw_stop_count: int = 0
    grounded_stop_count: int = 0
    hallucinated_stops: list[str] = Field(default_factory=list)
    hallucination_rate: float | None = None
    grounded_rate: float | None = None
    pure_error_violations: int = 0
    pure_violation_codes: list[str] = Field(default_factory=list)
    pure_zero_violation: bool | None = None
    pure_total_transit_min: int | None = None
    pure_avg_transit_per_stop_min: float | None = None
    tripagent_avg_transit_per_stop_min: float | None = None
    same_set_poi_count: int = 0
    same_set_pure_core_transit_min: int | None = None
    same_set_reopt_core_transit_min: int | None = None
    same_set_transit_saved_pct: float | None = None
    same_set_reopt_error_violations: int | None = None
    same_set_violations_eliminated: int | None = None
    elapsed_ms: float = 0.0
    pure_summary_text: str = ""


class JudgeScore(BaseModel):
    """Rubric-based quality assessment for a single candidate itinerary."""

    realism: int = Field(..., ge=1, le=5)
    coherence: int = Field(..., ge=1, le=5)
    constraint_adherence: int = Field(..., ge=1, le=5)
    practicality: int = Field(..., ge=1, le=5)
    overall: float
    rationale: str


class PairwiseJudgeResult(BaseModel):
    """Position-debiased pairwise LLM-as-a-Judge evaluation outcome."""

    simulated: bool
    status: Literal["ok", "error"]
    error: str = ""
    tripagent: JudgeScore | None = None
    pure_llm: JudgeScore | None = None
    winner: Literal["tripagent", "pure_llm", "tie", "unknown"] = "unknown"


class _RawPairwiseJudge(BaseModel):
    """Internal structured output schema for blind Candidate A vs Candidate B judging."""

    candidate_a: JudgeScore
    candidate_b: JudgeScore
    winner: Literal["A", "B", "tie"]


def _normalize_category(raw_category: str) -> POICategory:
    token = raw_category.strip().lower()
    if token in _VALID_CATEGORIES:
        return token  # type: ignore[return-value]
    return _CATEGORY_ALIASES.get(token, "scenic")


def _parse_start_minute(raw_time: str, fallback: int) -> int:
    match = _HHMM_RE.match(raw_time or "")
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2))
        if 0 <= minute < 60:
            return max(0, min(1439, hour * 60 + minute))
    return max(0, min(1439, fallback))


def _clamp_duration_min(raw_duration: int) -> int:
    return max(20, min(480, int(raw_duration)))


def _dedup_pois(pois: list[GroundedPOI]) -> list[GroundedPOI]:
    seen: set[str] = set()
    out: list[GroundedPOI] = []
    for poi in pois:
        if poi.poi_id not in seen:
            seen.add(poi.poi_id)
            out.append(poi)
    return out


def _leg_between(
    origin: GroundedPOI,
    destination: GroundedPOI,
    index_map: dict[str, int],
    matrix: TravelMatrixResult,
    request: TripRequest,
) -> tuple[int, int]:
    if origin.poi_id == destination.poi_id:
        return 0, 0
    i = index_map.get(origin.poi_id)
    j = index_map.get(destination.poi_id)
    if i is not None and j is not None:
        return matrix.distance_m[i][j], matrix.duration_min[i][j]
    road_km = origin.location.haversine_km(destination.location) * 1.28
    dist_m = round(road_km * 1000)
    if request.transport_mode == "walking":
        dur_min = max(2, round((road_km / 4.5) * 60))
    elif request.transport_mode == "driving":
        dur_min = max(5, round((road_km / 24.0) * 60) + 4)
    else:
        dur_min = max(8, round((road_km / 18.0) * 60) + 10)
    return dist_m, dur_min


def _build_pure_llm_prompts(request: TripRequest) -> tuple[str, str]:
    system_prompt = (
        "You are an unconstrained end-to-end travel planner without external map tools. "
        "Directly output a realistic day-by-day itinerary in the target Chinese city using "
        "specific attraction/restaurant names, a recommended hotel_name, start_time (HH:MM), "
        "and duration_min."
    )
    parts = [
        f"Destination: {request.destination}",
        f"Days: {request.days}",
        f"Start date: {request.start_date}",
        f"Pace: {request.pace}",
        f"Transport mode: {request.transport_mode}",
        f"Travelers: {request.traveler_count} ({request.travelers})",
        (
            f"Daily window: {minutes_to_hhmm(request.day_start_minute)}"
            f"-{minutes_to_hhmm(request.day_end_minute)}"
        ),
    ]
    if request.budget_cny is not None:
        parts.append(f"Budget: {request.budget_cny} CNY ({request.budget_scope})")
    if request.must_visit:
        parts.append(f"Must visit: {', '.join(request.must_visit)}")
    if request.avoid:
        parts.append(f"Avoid: {', '.join(request.avoid)}")
    if request.preferences:
        parts.append(f"Preferences: {', '.join(request.preferences)}")
    if request.dietary_restrictions:
        parts.append(f"Dietary restrictions: {', '.join(request.dietary_restrictions)}")
    if request.hotel_name:
        parts.append(f"Preferred hotel: {request.hotel_name}")
    if request.return_departure_minute is not None:
        parts.append(
            f"Return departure on final day: {minutes_to_hhmm(request.return_departure_minute)}"
        )
    return system_prompt, "\n".join(parts)


async def _build_simulated_raw_itinerary(
    request: TripRequest,
    map_service: MapService,
) -> PureLLMRawItinerary:
    """Create a deterministic mock Pure LLM itinerary with real POIs plus 1 hallucinated POI."""
    target_real_count = max(3, request.days * 2)
    scenics = await map_service.search_category_pois(
        request.destination, category="scenic", limit=target_real_count
    )
    hotels = await map_service.search_category_pois(request.destination, category="hotel", limit=1)
    hotel_name = hotels[0].name if hotels else request.hotel_name

    # Reorder slightly away from spatial optimum so same-set re-optimization is exercised.
    ordered_real = list(reversed(scenics)) if len(scenics) > 2 else list(scenics)
    hallucinated_name = f"{request.destination}不存在的水晶宫"
    raw_stops: list[PureLLMRawStop] = [
        PureLLMRawStop(
            name=poi.name,
            category=poi.category,
            start_time="09:00",
            duration_min=poi.suggested_duration_min,
        )
        for poi in ordered_real
    ]
    insert_pos = min(1, len(raw_stops))
    raw_stops.insert(
        insert_pos,
        PureLLMRawStop(
            name=hallucinated_name,
            category="scenic",
            start_time="11:30",
            duration_min=90,
        ),
    )

    day_buckets: list[list[PureLLMRawStop]] = [[] for _ in range(request.days)]
    for idx, stop in enumerate(raw_stops):
        day_buckets[idx % request.days].append(stop)

    days: list[PureLLMRawDay] = []
    for d_idx, bucket in enumerate(day_buckets, start=1):
        cursor_min = request.day_start_minute
        timed_stops: list[PureLLMRawStop] = []
        for stop in bucket:
            timed_stops.append(
                stop.model_copy(update={"start_time": minutes_to_hhmm(min(1380, cursor_min))})
            )
            cursor_min += stop.duration_min + 30
        days.append(PureLLMRawDay(day_index=d_idx, stops=timed_stops))

    return PureLLMRawItinerary(hotel_name=hotel_name, days=days)


async def _ground_raw_itinerary(
    raw_plan: PureLLMRawItinerary,
    request: TripRequest,
    map_service: MapService,
) -> tuple[
    GroundedPOI | None,
    dict[int, list[tuple[PureLLMRawStop, GroundedPOI | None]]],
    int,
    int,
    list[str],
]:
    pure_hotel: GroundedPOI | None = None
    if raw_plan.hotel_name and raw_plan.hotel_name.strip():
        candidate_hotel = POICandidate(
            name=raw_plan.hotel_name.strip(),
            category="hotel",
            suggested_duration_min=30,
        )
        pure_hotel = await map_service.ground_candidate(candidate_hotel, request.destination)

    grouped_days: dict[int, list[tuple[PureLLMRawStop, GroundedPOI | None]]] = {}
    raw_stop_count = 0
    grounded_stop_count = 0
    hallucinated_stops: list[str] = []

    for raw_day in raw_plan.days:
        day_idx = max(1, raw_day.day_index)
        bucket = grouped_days.setdefault(day_idx, [])
        for raw_stop in raw_day.stops:
            raw_stop_count += 1
            clean_name = raw_stop.name.strip()
            if not clean_name:
                hallucinated_stops.append(raw_stop.name)
                bucket.append((raw_stop, None))
                continue
            cand = POICandidate(
                name=clean_name,
                category=_normalize_category(raw_stop.category),
                suggested_duration_min=_clamp_duration_min(raw_stop.duration_min),
            )
            grounded = await map_service.ground_candidate(cand, request.destination)
            if grounded is None or not grounded.poi_id.strip():
                hallucinated_stops.append(clean_name)
                bucket.append((raw_stop, None))
            else:
                grounded_stop_count += 1
                bucket.append((raw_stop, grounded))

    return (
        pure_hotel,
        grouped_days,
        raw_stop_count,
        grounded_stop_count,
        hallucinated_stops,
    )


def _assemble_pure_days(
    request: TripRequest,
    grouped_days: dict[int, list[tuple[PureLLMRawStop, GroundedPOI | None]]],
    pure_hotel: GroundedPOI | None,
    matrix: TravelMatrixResult,
    index_map: dict[str, int],
    leg_source: Literal["amap_mcp", "mock", "haversine_fallback"],
) -> list[DayPlan]:
    start_date = dt.date.fromisoformat(request.start_date)
    all_indices = sorted(set(range(1, request.days + 1)) | set(grouped_days.keys()))
    pure_days: list[DayPlan] = []

    for day_idx in all_indices:
        d_obj = start_date + dt.timedelta(days=day_idx - 1)
        items = grouped_days.get(day_idx, [])
        stops: list[ScheduledStop] = []
        total_transit_min = 0
        total_distance_m = 0
        prev_poi = pure_hotel
        prev_dep = request.day_start_minute

        for raw_stop, grounded in items:
            if grounded is None:
                continue
            if prev_poi is not None:
                dist_m, dur_min = _leg_between(prev_poi, grounded, index_map, matrix, request)
                leg: TransitLeg | None = TransitLeg(
                    from_poi_id=prev_poi.poi_id,
                    to_poi_id=grounded.poi_id,
                    mode=request.transport_mode,
                    distance_m=dist_m,
                    duration_min=dur_min,
                    source=leg_source,
                )
            else:
                dist_m, dur_min = 0, 0
                leg = None

            fallback_start = prev_dep + dur_min if stops else request.day_start_minute
            parsed_start = _parse_start_minute(raw_stop.start_time, fallback=fallback_start)
            arr = max(parsed_start, prev_dep + dur_min) if stops else parsed_start
            arr = max(0, min(1439, arr))
            dep = min(1440, max(arr, arr + grounded.suggested_duration_min))

            stops.append(
                ScheduledStop(
                    poi=grounded,
                    arrival_minute=arr,
                    departure_minute=dep,
                    wait_minute=0,
                    transit_from_prev=leg,
                )
            )
            total_transit_min += dur_min
            total_distance_m += dist_m
            prev_poi = grounded
            prev_dep = dep

        if stops and pure_hotel is not None:
            ret_m, ret_min = _leg_between(stops[-1].poi, pure_hotel, index_map, matrix, request)
            total_transit_min += ret_min
            total_distance_m += ret_m

        pure_days.append(
            DayPlan(
                day_index=day_idx,
                date=d_obj.isoformat(),
                weekday=d_obj.weekday(),
                theme="Pure LLM Baseline",
                stops=stops,
                total_transit_min=total_transit_min,
                total_distance_m=total_distance_m,
            )
        )
    return pure_days


def _build_pure_summary_text(
    raw_plan: PureLLMRawItinerary,
    grouped_days: dict[int, list[tuple[PureLLMRawStop, GroundedPOI | None]]],
    pure_hotel: GroundedPOI | None,
    pure_error_violations: int,
    hallucinated_stops: list[str],
) -> str:
    hotel_line = (
        f"Hotel: {pure_hotel.name} (grounded)"
        if pure_hotel is not None
        else f"Hotel: {raw_plan.hotel_name or 'None'} (ungrounded)"
    )
    lines = [hotel_line]
    for day_idx in sorted(grouped_days.keys()):
        stop_parts: list[str] = []
        for raw_stop, grounded in grouped_days[day_idx]:
            if grounded is None:
                stop_parts.append(f"{raw_stop.start_time} {raw_stop.name} [幻觉未对齐]")
            else:
                stop_parts.append(
                    f"{raw_stop.start_time} {grounded.name} ({grounded.suggested_duration_min}min)"
                )
        lines.append(f"Day {day_idx}: " + ("; ".join(stop_parts) if stop_parts else "Free"))
    lines.append(
        f"Summary stats: hallucinations={len(hallucinated_stops)}, "
        f"error_violations={pure_error_violations}"
    )
    return "\n".join(lines)


async def _resolve_optional_return_hub(
    map_service: MapService,
    request: TripRequest,
) -> GroundedPOI | None:
    if not request.return_hub or not request.return_hub.strip():
        return None
    hits = await map_service.search_poi(keywords=request.return_hub, city=request.destination)
    if not hits:
        return None
    return await map_service.ground_raw_item(
        hits[0],
        city=request.destination,
        fallback_category="other",
        duration_min=20,
    )


async def _compute_same_set_pure_core_transit(
    request: TripRequest,
    pure_days: list[DayPlan],
    same_set_hotel: GroundedPOI | None,
    return_hub_poi: GroundedPOI | None,
    map_service: MapService,
) -> int:
    seen_ids: set[str] = set()
    day_chains: list[tuple[int, list[GroundedPOI]]] = []
    all_pois: list[GroundedPOI] = []
    if same_set_hotel is not None:
        all_pois.append(same_set_hotel)
    if return_hub_poi is not None:
        all_pois.append(return_hub_poi)

    for day in pure_days:
        chain: list[GroundedPOI] = []
        for stop in day.stops:
            if stop.meal_slot is not None or stop.poi.category in ("hotel", "food"):
                continue
            if stop.poi.poi_id in seen_ids:
                continue
            seen_ids.add(stop.poi.poi_id)
            chain.append(stop.poi)
            all_pois.append(stop.poi)
        day_chains.append((day.day_index, chain))

    dedup_pois = _dedup_pois(all_pois)
    matrix = await map_service.build_travel_matrix_detailed(dedup_pois, request.transport_mode)
    index_map = {poi.poi_id: idx for idx, poi in enumerate(dedup_pois)}

    total_core = 0
    for day_index, chain in day_chains:
        if not chain:
            continue
        end_anchor = same_set_hotel
        if day_index == request.days and (
            request.return_departure_minute is not None or return_hub_poi is not None
        ):
            end_anchor = return_hub_poi or same_set_hotel

        if same_set_hotel is not None:
            total_core += _leg_between(same_set_hotel, chain[0], index_map, matrix, request)[1]
        for idx in range(1, len(chain)):
            total_core += _leg_between(chain[idx - 1], chain[idx], index_map, matrix, request)[1]
        if end_anchor is not None:
            total_core += _leg_between(chain[-1], end_anchor, index_map, matrix, request)[1]
    return total_core


async def run_pure_llm_comparison(
    request: TripRequest,
    tripagent_itinerary: TripItinerary,
    *,
    llm_client: LLMClientProtocol,
    map_service: MapService,
    weather: list[WeatherDay],
    simulated: bool = False,
) -> PureLLMComparisonResult:
    """Compare Baseline-1 (Pure LLM End-to-End) against TripAgent on dual metrics."""
    t0 = time.perf_counter()
    try:
        if simulated:
            raw_plan = await _build_simulated_raw_itinerary(request, map_service)
        else:
            sys_prompt, usr_prompt = _build_pure_llm_prompts(request)
            raw_plan = await llm_client.complete_structured(
                sys_prompt, usr_prompt, PureLLMRawItinerary, temperature=0.2
            )

        (
            pure_hotel,
            grouped_days,
            raw_stop_count,
            grounded_stop_count,
            hallucinated_stops,
        ) = await _ground_raw_itinerary(raw_plan, request, map_service)

        grounded_all = [
            grounded
            for day_idx in sorted(grouped_days.keys())
            for _, grounded in grouped_days[day_idx]
            if grounded is not None
        ]
        matrix_pois = _dedup_pois(([pure_hotel] if pure_hotel is not None else []) + grounded_all)
        matrix = await map_service.build_travel_matrix_detailed(matrix_pois, request.transport_mode)
        index_map = {poi.poi_id: idx for idx, poi in enumerate(matrix_pois)}
        leg_source = matrix.source

        pure_days = _assemble_pure_days(
            request=request,
            grouped_days=grouped_days,
            pure_hotel=pure_hotel,
            matrix=matrix,
            index_map=index_map,
            leg_source=leg_source,
        )

        pure_violations = evaluate_itinerary(request, pure_days, weather, hotel_anchor=pure_hotel)
        pure_error_codes = [v.code for v in pure_violations if v.severity == "error"]
        pure_error_violations = len(pure_error_codes)

        hallucination_rate = (
            round(len(hallucinated_stops) / raw_stop_count, 4) if raw_stop_count > 0 else None
        )
        grounded_rate = (
            round(grounded_stop_count / raw_stop_count, 4) if raw_stop_count > 0 else None
        )
        pure_zero_violation = (pure_error_violations == 0) if grounded_stop_count > 0 else None

        pure_stop_count = sum(len(d.stops) for d in pure_days)
        if pure_stop_count > 0:
            pure_total_transit_min: int | None = sum(d.total_transit_min for d in pure_days)
            pure_avg_transit_per_stop_min: float | None = round(
                pure_total_transit_min / pure_stop_count, 2
            )
        else:
            pure_total_transit_min = None
            pure_avg_transit_per_stop_min = None

        tripagent_stops = sum(len(d.stops) for d in tripagent_itinerary.days)
        if tripagent_stops > 0:
            tripagent_total_transit = sum(d.total_transit_min for d in tripagent_itinerary.days)
            tripagent_avg_transit_per_stop_min: float | None = round(
                tripagent_total_transit / tripagent_stops, 2
            )
        else:
            tripagent_avg_transit_per_stop_min = None

        grounded_attractions = _dedup_pois(
            [
                s.poi
                for d in pure_days
                for s in d.stops
                if s.meal_slot is None and s.poi.category not in ("hotel", "food")
            ]
        )
        same_set_poi_count = len(grounded_attractions)

        same_set_pure_core_transit_min: int | None = None
        same_set_reopt_core_transit_min: int | None = None
        same_set_transit_saved_pct: float | None = None
        same_set_reopt_error_violations: int | None = None
        same_set_violations_eliminated: int | None = None

        if same_set_poi_count > 0:
            opt_res = await optimize_itinerary(
                request,
                grounded_attractions,
                map_service,
                weather=weather,
                selected_hotel=pure_hotel,
            )
            same_set_reopt_core_transit_min = opt_res.attraction_transit_min
            same_set_hotel = (
                pure_hotel if pure_hotel is not None else opt_res.itinerary.hotel_anchor
            )
            return_hub_poi = await _resolve_optional_return_hub(map_service, request)
            same_set_pure_core_transit_min = await _compute_same_set_pure_core_transit(
                request=request,
                pure_days=pure_days,
                same_set_hotel=same_set_hotel,
                return_hub_poi=return_hub_poi,
                map_service=map_service,
            )
            if same_set_pure_core_transit_min > 0:
                same_set_transit_saved_pct = round(
                    (
                        (same_set_pure_core_transit_min - same_set_reopt_core_transit_min)
                        / same_set_pure_core_transit_min
                    )
                    * 100.0,
                    2,
                )
            elif same_set_reopt_core_transit_min == 0:
                same_set_transit_saved_pct = 0.0

            same_set_reopt_error_violations = sum(
                1 for v in opt_res.itinerary.violations if v.severity == "error"
            )
            same_set_violations_eliminated = pure_error_violations - same_set_reopt_error_violations

        summary_text = _build_pure_summary_text(
            raw_plan=raw_plan,
            grouped_days=grouped_days,
            pure_hotel=pure_hotel,
            pure_error_violations=pure_error_violations,
            hallucinated_stops=hallucinated_stops,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return PureLLMComparisonResult(
            simulated=simulated,
            status="ok",
            raw_stop_count=raw_stop_count,
            grounded_stop_count=grounded_stop_count,
            hallucinated_stops=hallucinated_stops,
            hallucination_rate=hallucination_rate,
            grounded_rate=grounded_rate,
            pure_error_violations=pure_error_violations,
            pure_violation_codes=pure_error_codes,
            pure_zero_violation=pure_zero_violation,
            pure_total_transit_min=pure_total_transit_min,
            pure_avg_transit_per_stop_min=pure_avg_transit_per_stop_min,
            tripagent_avg_transit_per_stop_min=tripagent_avg_transit_per_stop_min,
            same_set_poi_count=same_set_poi_count,
            same_set_pure_core_transit_min=same_set_pure_core_transit_min,
            same_set_reopt_core_transit_min=same_set_reopt_core_transit_min,
            same_set_transit_saved_pct=same_set_transit_saved_pct,
            same_set_reopt_error_violations=same_set_reopt_error_violations,
            same_set_violations_eliminated=same_set_violations_eliminated,
            elapsed_ms=elapsed_ms,
            pure_summary_text=summary_text,
        )
    except Exception as exc:  # noqa: BLE001
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return PureLLMComparisonResult(
            simulated=simulated,
            status="error",
            error=str(exc),
            elapsed_ms=elapsed_ms,
        )


def _format_tripagent_blind_summary(itinerary: TripItinerary) -> str:
    hotel_line = (
        f"Hotel: {itinerary.hotel_anchor.name} (grounded)"
        if itinerary.hotel_anchor is not None
        else "Hotel: None"
    )
    lines = [hotel_line]
    for day in itinerary.days:
        stop_parts = [
            f"{stop.time_range_str} {stop.poi.name} ({stop.poi.category})" for stop in day.stops
        ]
        lines.append(
            f"Day {day.day_index} ({day.date or ''}): "
            + ("; ".join(stop_parts) if stop_parts else "Free")
        )
    err_count = sum(1 for v in itinerary.violations if v.severity == "error")
    lines.append(
        f"Summary stats: grounded_rate={itinerary.metrics.itinerary_grounded_rate:.2f}, "
        f"total_transit_min={itinerary.metrics.total_transit_min}, error_violations={err_count}"
    )
    return "\n".join(lines)


def _simulate_judge_scores(
    tripagent_itinerary: TripItinerary,
    pure_llm_summary: str,
) -> tuple[JudgeScore, JudgeScore, Literal["tripagent", "pure_llm", "tie"]]:
    err_count = sum(1 for v in tripagent_itinerary.violations if v.severity == "error")
    stop_count = sum(len(d.stops) for d in tripagent_itinerary.days)
    grounded_rate = tripagent_itinerary.metrics.itinerary_grounded_rate

    ta_realism = 5 if grounded_rate >= 0.99 else (4 if grounded_rate >= 0.7 else 3)
    ta_coherence = (
        5 if stop_count > 0 and tripagent_itinerary.metrics.avg_transit_per_stop_min <= 30 else 4
    )
    ta_adherence = max(1, 5 - err_count)
    ta_practicality = max(1, 5 - min(2, err_count)) if stop_count > 0 else 2
    ta_overall = round((ta_realism + ta_coherence + ta_adherence + ta_practicality) / 4.0, 2)
    ta_score = JudgeScore(
        realism=ta_realism,
        coherence=ta_coherence,
        constraint_adherence=ta_adherence,
        practicality=ta_practicality,
        overall=ta_overall,
        rationale=(
            f"Simulated rubric: grounded_rate={grounded_rate:.2f}, error_violations={err_count}."
        ),
    )

    lower_summary = pure_llm_summary.lower()
    has_hallucination = any(hint in lower_summary for hint in _HALLUCINATION_HINTS)
    has_content = bool(pure_llm_summary.strip())
    pure_realism = 2 if has_hallucination else (4 if has_content else 1)
    pure_coherence = 3 if has_content else 1
    pure_adherence = 2 if (has_hallucination or "error_violations=0" not in lower_summary) else 4
    pure_practicality = 3 if has_content else 1
    pure_overall = round(
        (pure_realism + pure_coherence + pure_adherence + pure_practicality) / 4.0, 2
    )
    pure_score = JudgeScore(
        realism=pure_realism,
        coherence=pure_coherence,
        constraint_adherence=pure_adherence,
        practicality=pure_practicality,
        overall=pure_overall,
        rationale=(
            "Simulated rubric: hallucination markers detected."
            if has_hallucination
            else "Simulated rubric: no hallucination markers detected."
        ),
    )

    if abs(ta_overall - pure_overall) < 1e-6:
        winner: Literal["tripagent", "pure_llm", "tie"] = "tie"
    elif ta_overall > pure_overall:
        winner = "tripagent"
    else:
        winner = "pure_llm"
    return ta_score, pure_score, winner


async def evaluate_with_judge(
    request: TripRequest,
    tripagent_itinerary: TripItinerary,
    pure_llm_summary: str,
    *,
    llm_client: LLMClientProtocol,
    simulated: bool = False,
    seed: int = 0,
) -> PairwiseJudgeResult:
    """Run position-debiased pairwise LLM-as-a-Judge between TripAgent and Pure LLM."""
    try:
        if simulated:
            ta_score, pure_score, winner = _simulate_judge_scores(
                tripagent_itinerary, pure_llm_summary
            )
            return PairwiseJudgeResult(
                simulated=True,
                status="ok",
                tripagent=ta_score,
                pure_llm=pure_score,
                winner=winner,
            )

        tripagent_is_a = seed % 2 == 0
        ta_summary = _format_tripagent_blind_summary(tripagent_itinerary)
        cand_a_text = ta_summary if tripagent_is_a else pure_llm_summary
        cand_b_text = pure_llm_summary if tripagent_is_a else ta_summary

        system_prompt = (
            "You are an impartial travel itinerary evaluator. Compare Candidate A and Candidate B "
            "for the same trip request on 4 criteria (integer 1-5 each): realism, coherence, "
            "constraint_adherence, and practicality, plus overall average float and concise "
            "rationale, and pick winner ('A', 'B', or 'tie')."
        )
        user_prompt = (
            f"Trip Request: destination={request.destination}, days={request.days}, "
            f"start_date={request.start_date}, pace={request.pace}, "
            f"must_visit={request.must_visit}, dietary={request.dietary_restrictions}\n\n"
            f"Candidate A:\n{cand_a_text}\n\n"
            f"Candidate B:\n{cand_b_text}"
        )

        raw = await llm_client.complete_structured(
            system_prompt, user_prompt, _RawPairwiseJudge, temperature=0.0
        )

        if tripagent_is_a:
            ta_score = raw.candidate_a
            pure_score = raw.candidate_b
            winner_mapped: Literal["tripagent", "pure_llm", "tie"] = (
                "tripagent" if raw.winner == "A" else ("pure_llm" if raw.winner == "B" else "tie")
            )
        else:
            ta_score = raw.candidate_b
            pure_score = raw.candidate_a
            winner_mapped = (
                "tripagent" if raw.winner == "B" else ("pure_llm" if raw.winner == "A" else "tie")
            )

        return PairwiseJudgeResult(
            simulated=False,
            status="ok",
            tripagent=ta_score,
            pure_llm=pure_score,
            winner=winner_mapped,
        )
    except Exception as exc:  # noqa: BLE001
        return PairwiseJudgeResult(
            simulated=simulated,
            status="error",
            error=str(exc),
        )
