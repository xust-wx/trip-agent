"""Zero-LLM L1 22-case multi-baseline benchmark & Phase 2 exit-criteria runner."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_SRC = REPO_ROOT / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from trip_agent.core import Settings
from trip_agent.mcp_client import MapService
from trip_agent.optimizer import (
    PACE_CAPACITY_MIN,
    OptimizationResult,
    apply_partial_replan,
    optimize_itinerary,
)
from trip_agent.schemas import (
    EditPatch,
    GroundedPOI,
    POICandidate,
    ScheduledStop,
    TripItinerary,
    TripRequest,
    WeatherDay,
)

DEFAULT_CASES_PATH = Path(__file__).resolve().parent / "l1_cases.json"
_RETURN_BUFFER_MIN = 90


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    pos = (pct / 100.0) * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return round(ordered[lo], 2)
    frac = pos - lo
    return round(ordered[lo] * (1.0 - frac) + ordered[hi] * frac, 2)


def _apply_poi_overrides(
    pois: list[GroundedPOI],
    overrides: dict[str, dict[str, Any]] | None,
) -> list[GroundedPOI]:
    if not overrides:
        return pois
    default_patch = overrides.get("ALL")
    updated: list[GroundedPOI] = []
    for poi in pois:
        patch = overrides.get(poi.name) or overrides.get(poi.poi_id) or default_patch
        if patch:
            updated.append(poi.model_copy(update=patch))
        else:
            updated.append(poi)
    return updated


def _is_meal_stop(stop: ScheduledStop) -> bool:
    return stop.meal_slot is not None or stop.poi.category == "food"


def _stop_visit_min(stop: ScheduledStop) -> int:
    dur = stop.departure_minute - stop.arrival_minute - stop.wait_minute
    return dur if dur > 0 else stop.poi.suggested_duration_min


def _restaurant_text(poi: GroundedPOI) -> str:
    meta = poi.raw_metadata or {}
    parts = [poi.name, str(meta.get("type") or ""), str(meta.get("tag") or "")]
    return " ".join(parts).lower()


async def _ground_case_inputs(
    case_spec: dict[str, Any],
    map_service: MapService,
) -> dict[str, Any]:
    req_data = case_spec["request"]
    request = TripRequest.model_validate(req_data)
    city = request.destination

    candidates = [POICandidate.model_validate(c) for c in case_spec.get("candidates", [])]
    pois = await map_service.ground_candidates(candidates, city)
    pois = _apply_poi_overrides(pois, case_spec.get("poi_overrides"))

    hotels = await map_service.search_category_pois(city, "hotel", limit=6)
    hotels = _apply_poi_overrides(hotels, case_spec.get("hotel_overrides"))

    restaurants = await map_service.search_category_pois(city, "food", limit=10)
    restaurants = _apply_poi_overrides(restaurants, case_spec.get("restaurant_overrides"))

    weather = [WeatherDay.model_validate(w) for w in case_spec.get("weather", [])]

    return_hub_poi: GroundedPOI | None = None
    hub_name = case_spec.get("return_hub_name")
    if hub_name:
        return_hub_poi = await map_service.ground_candidate(
            POICandidate(
                name=hub_name,
                category="other",
                suggested_duration_min=20,
                priority=3,
            ),
            city,
        )

    extra_pool_raw = (case_spec.get("edit_scenario") or {}).get("extra_candidate_pool", [])
    extra_cands = [POICandidate.model_validate(c) for c in extra_pool_raw]
    extra_pois = await map_service.ground_candidates(extra_cands, city) if extra_cands else []

    seen_ids = {p.poi_id for p in pois}
    candidate_pool = list(pois)
    for ep in extra_pois:
        if ep.poi_id not in seen_ids:
            candidate_pool.append(ep)
            seen_ids.add(ep.poi_id)

    return {
        "request": request,
        "pois": pois,
        "hotels": hotels,
        "restaurants": restaurants,
        "weather": weather,
        "return_hub_poi": return_hub_poi,
        "candidate_pool": candidate_pool,
        "total_candidates": len(candidates),
    }


async def _audit_standard_assertions(
    case_spec: dict[str, Any],
    res: OptimizationResult,
    return_hub_poi: GroundedPOI | None,
    map_service: MapService,
) -> list[str]:
    assertions = case_spec.get("assertions") or {}
    failures: list[str] = []
    itinerary = res.itinerary
    violations = itinerary.violations
    error_codes = [v.code for v in violations if v.severity == "error"]
    warning_codes = [v.code for v in violations if v.severity == "warning"]

    min_rep = assertions.get("min_repair_rounds")
    if min_rep is not None and res.repair_rounds < int(min_rep):
        failures.append(f"repair_rounds={res.repair_rounds} < min_repair_rounds={min_rep}")
    max_rep = assertions.get("max_repair_rounds", 2)
    if res.repair_rounds > int(max_rep):
        failures.append(f"repair_rounds={res.repair_rounds} > max_repair_rounds={max_rep}")

    for exp_err in assertions.get("expected_error_codes", []):
        if exp_err not in error_codes:
            failures.append(f"missing expected error {exp_err}")

    for exp_warn in assertions.get("expected_warning_codes", []):
        if exp_warn not in warning_codes:
            failures.append(f"missing expected warning {exp_warn}")

    all_names = {s.poi.name for d in itinerary.days for s in d.stops}
    for req_name in assertions.get("must_contain_names", []):
        if req_name not in all_names:
            failures.append(f"missing required POI {req_name}")

    for day_str, excluded in (assertions.get("day_exclude_names") or {}).items():
        day_idx = int(day_str)
        day_plan = next((d for d in itinerary.days if d.day_index == day_idx), None)
        if day_plan is not None:
            day_names = {s.poi.name for s in day_plan.stops}
            for bad_name in excluded:
                if bad_name in day_names:
                    failures.append(f"day {day_idx} unexpectedly contains {bad_name}")

    max_scenic_min = assertions.get("max_day_scenic_min")
    if max_scenic_min is not None:
        for d in itinerary.days:
            scenic_min = sum(_stop_visit_min(s) for s in d.stops if not _is_meal_stop(s))
            if scenic_min > int(max_scenic_min):
                failures.append(f"day {d.day_index} scenic_min={scenic_min} > max={max_scenic_min}")

    bad_meal_subs = assertions.get("excluded_meal_substrings", [])
    if bad_meal_subs:
        for d in itinerary.days:
            for s in d.stops:
                if _is_meal_stop(s):
                    txt = _restaurant_text(s.poi)
                    for sub in bad_meal_subs:
                        if sub.lower() in txt:
                            failures.append(f"meal {s.poi.name} violates dietary rule ({sub})")

    forbidden_hotel = assertions.get("expected_hotel_not")
    if (
        forbidden_hotel
        and itinerary.hotel_anchor is not None
        and itinerary.hotel_anchor.poi_id == forbidden_hotel
    ):
        failures.append(f"hotel was not downgraded from {forbidden_hotel}")

    if assertions.get("verify_return_hub_cutoff") and return_hub_poi is not None:
        req = itinerary.request
        if req.return_departure_minute is not None and itinerary.days:
            last_day = itinerary.days[-1]
            cutoff = min(req.day_end_minute, req.return_departure_minute - _RETURN_BUFFER_MIN)
            if last_day.stops:
                last_stop = last_day.stops[-1]
                leg = await map_service.get_route(
                    last_stop.poi.location,
                    return_hub_poi.location,
                    req.transport_mode,
                    req.destination,
                )
                if last_stop.departure_minute + leg.duration_min > cutoff:
                    failures.append(
                        "last day return arrival "
                        f"{last_stop.departure_minute + leg.duration_min} > cutoff {cutoff}"
                    )

    return failures


def _evaluate_edit_outcome(
    scenario: dict[str, Any],
    base_itinerary: TripItinerary,
    edit_res: OptimizationResult,
    removed_poi_id: str | None,
) -> tuple[bool, bool, bool | None, bool | None, list[str]]:
    notes: list[str] = []
    edited = edit_res.itinerary
    edit_type = scenario["type"]
    intent_ok = True
    frozen_ok: bool | None = None
    hotel_order_ok: bool | None = None

    frozen_days = scenario.get("frozen_days", [])
    if frozen_days:
        frozen_ok = True
        orig_by_idx = {d.day_index: d for d in base_itinerary.days}
        new_by_idx = {d.day_index: d for d in edited.days}
        for d_idx in frozen_days:
            orig_d = orig_by_idx.get(d_idx)
            new_d = new_by_idx.get(d_idx)
            if orig_d is None or new_d is None or orig_d.model_dump() != new_d.model_dump():
                frozen_ok = False
                notes.append(f"frozen day {d_idx} mutated")
        if not frozen_ok:
            intent_ok = False

    if edit_type == "target_days_remove":
        if not removed_poi_id:
            intent_ok = False
            notes.append("no scenic POI found to remove on target day")
        else:
            still_present = any(
                s.poi.poi_id == removed_poi_id for d in edited.days for s in d.stops
            )
            if still_present:
                intent_ok = False
                notes.append(f"removed POI {removed_poi_id} still present")

    elif edit_type == "add_pois":
        target_days = set(scenario.get("target_days", []))
        target_names = {
            s.poi.name
            for d in edited.days
            if (not target_days or d.day_index in target_days)
            for s in d.stops
        }
        for add_name in scenario.get("add_pois", []):
            if add_name not in target_names:
                intent_ok = False
                notes.append(f"added POI {add_name} missing in target_days={sorted(target_days)}")

    elif edit_type == "indoor_only_days":
        for d_idx in scenario.get("indoor_only_days", []):
            day_plan = next((d for d in edited.days if d.day_index == d_idx), None)
            if day_plan is None:
                intent_ok = False
                notes.append(f"indoor day {d_idx} missing")
                continue
            scenic_stops = [s for s in day_plan.stops if not _is_meal_stop(s)]
            if not scenic_stops or not all(s.poi.indoor for s in scenic_stops):
                intent_ok = False
                notes.append(f"day {d_idx} not strictly non-empty indoor-only")

    elif edit_type == "replace_hotel":
        expected_id = scenario.get("expected_hotel_poi_id")
        if edited.hotel_anchor is None or (
            expected_id and edited.hotel_anchor.poi_id != expected_id
        ):
            intent_ok = False
            notes.append(
                f"hotel_anchor={edited.hotel_anchor.poi_id if edited.hotel_anchor else None} "
                f"!= {expected_id}"
            )
        orig_orders = [[s.poi.poi_id for s in d.stops] for d in base_itinerary.days]
        new_orders = [[s.poi.poi_id for s in d.stops] for d in edited.days]
        hotel_order_ok = orig_orders == new_orders
        if edited.hotel_anchor is not None:
            for d in edited.days:
                if d.stops and (
                    d.stops[0].transit_from_prev is None
                    or d.stops[0].transit_from_prev.from_poi_id != edited.hotel_anchor.poi_id
                ):
                    hotel_order_ok = False
                    notes.append(f"day {d.day_index} first leg origin not updated to new hotel")
        if not hotel_order_ok:
            intent_ok = False
            notes.append("stop order altered on replace_hotel")

    elif edit_type == "pace_and_meal_override":
        exp_pace = scenario.get("expected_pace")
        if exp_pace:
            if edited.request.pace != exp_pace:
                intent_ok = False
                notes.append(f"pace={edited.request.pace} != {exp_pace}")
            cap = PACE_CAPACITY_MIN[exp_pace]
            for d in edited.days:
                load = sum(_stop_visit_min(s) for s in d.stops if not _is_meal_stop(s))
                if load > cap:
                    intent_ok = False
                    notes.append(f"day {d.day_index} load={load} > pace cap={cap}")

        exp_meal_kw = scenario.get("expected_meal_keyword")
        if exp_meal_kw:
            meal_hits = [
                s
                for d in edited.days
                for s in d.stops
                if _is_meal_stop(s) and exp_meal_kw.lower() in _restaurant_text(s.poi)
            ]
            if not meal_hits:
                intent_ok = False
                notes.append(f"no meal stop matched preference {exp_meal_kw}")

        all_names = {s.poi.name for d in edited.days for s in d.stops}
        for must_name in scenario.get("must_contain_names", []):
            if must_name not in all_names:
                intent_ok = False
                notes.append(f"must-visit POI {must_name} dropped during pace override")

    base_errors = sum(1 for v in base_itinerary.violations if v.severity == "error")
    post_errors = sum(1 for v in edited.violations if v.severity == "error")
    zero_regression = (
        post_errors == 0
        and post_errors <= base_errors
        and edited.metrics.itinerary_grounded_rate == 1.0
        and (frozen_ok is not False)
        and (hotel_order_ok is not False)
    )
    if post_errors > 0:
        notes.append(f"post_errors={post_errors}")
    return intent_ok, zero_regression, frozen_ok, hotel_order_ok, notes


def _build_case_record(
    *,
    case_spec: dict[str, Any],
    res: OptimizationResult,
    is_edit_case: bool,
    edit_intent_fulfilled: bool | None,
    edit_zero_regression: bool | None,
    edit_frozen_days_preserved: bool | None,
    edit_hotel_order_preserved: bool | None,
    notes: list[str],
) -> dict[str, Any]:
    itinerary = res.itinerary
    metrics = itinerary.metrics
    errors = [v for v in itinerary.violations if v.severity == "error"]
    warnings = [v for v in itinerary.violations if v.severity == "warning"]

    recall_b = next((b for b in metrics.baselines if b.baseline_name == "recall_order"), None)
    greedy_b = next(
        (b for b in metrics.baselines if b.baseline_name == "greedy_nearest_neighbor"),
        None,
    )
    recall_min = recall_b.total_transit_min if recall_b is not None else None
    greedy_min = greedy_b.total_transit_min if greedy_b is not None else None
    core_min = res.attraction_transit_min

    saved_recall = (
        round(((recall_min - core_min) / recall_min) * 100.0, 2)
        if recall_min is not None and recall_min > 0
        else None
    )
    saved_greedy = (
        round(((greedy_min - core_min) / greedy_min) * 100.0, 2)
        if greedy_min is not None and greedy_min > 0
        else None
    )

    stop_count = sum(len(d.stops) for d in itinerary.days)
    grounded_stops = sum(1 for d in itinerary.days for s in d.stops if bool(s.poi.poi_id))

    return {
        "id": case_spec["id"],
        "title": case_spec["title"],
        "city": case_spec["city"],
        "category": case_spec["category"],
        "feasible": bool(case_spec.get("feasible", True)),
        "has_return_hub": bool(case_spec.get("return_hub_name") or itinerary.request.return_hub),
        "is_edit_case": is_edit_case,
        "itinerary_grounded_rate": metrics.itinerary_grounded_rate,
        "stop_count": stop_count,
        "grounded_stop_count": grounded_stops,
        "error_violation_count": len(errors),
        "warning_violation_count": len(warnings),
        "error_violation_codes": [v.code for v in errors],
        "warning_violation_codes": [v.code for v in warnings],
        "violation_codes": [v.code for v in itinerary.violations],
        "repair_rounds": res.repair_rounds,
        "elapsed_ms": res.elapsed_ms,
        "total_transit_min": metrics.total_transit_min,
        "avg_transit_per_stop_min": metrics.avg_transit_per_stop_min,
        "attraction_transit_min": core_min,
        "recall_transit_min": recall_min,
        "greedy_transit_min": greedy_min,
        "recall_violation_count": recall_b.violation_count if recall_b is not None else 0,
        "greedy_violation_count": greedy_b.violation_count if greedy_b is not None else 0,
        "transit_saved_vs_recall_pct": saved_recall,
        "transit_saved_vs_greedy_pct": saved_greedy,
        "edit_intent_fulfilled": edit_intent_fulfilled,
        "edit_zero_regression": edit_zero_regression,
        "edit_frozen_days_preserved": edit_frozen_days_preserved,
        "edit_hotel_order_preserved": edit_hotel_order_preserved,
        "hotel_anchor_name": itinerary.hotel_anchor.name if itinerary.hotel_anchor else None,
        "passed_assertions": len(notes) == 0,
        "notes": notes,
    }


async def _run_single_case(
    case_spec: dict[str, Any],
    map_service: MapService,
) -> dict[str, Any]:
    inputs = await _ground_case_inputs(case_spec, map_service)
    base_res = await optimize_itinerary(
        request=inputs["request"],
        pois=inputs["pois"],
        map_service=map_service,
        weather=inputs["weather"],
        hotels=inputs["hotels"],
        restaurants=inputs["restaurants"],
        return_hub_poi=inputs["return_hub_poi"],
        total_candidates=inputs["total_candidates"],
    )

    scenario = case_spec.get("edit_scenario")
    if scenario is None:
        notes = await _audit_standard_assertions(
            case_spec=case_spec,
            res=base_res,
            return_hub_poi=inputs["return_hub_poi"],
            map_service=map_service,
        )
        return _build_case_record(
            case_spec=case_spec,
            res=base_res,
            is_edit_case=False,
            edit_intent_fulfilled=None,
            edit_zero_regression=None,
            edit_frozen_days_preserved=None,
            edit_hotel_order_preserved=None,
            notes=notes,
        )

    removed_poi_id: str | None = None
    remove_ids = list(scenario.get("remove_poi_ids", []))
    target_day_for_rem = scenario.get("remove_first_scenic_in_day")
    if target_day_for_rem is not None:
        day_plan = next(
            (d for d in base_res.itinerary.days if d.day_index == int(target_day_for_rem)),
            None,
        )
        if day_plan is not None:
            scenic_stop = next((s for s in day_plan.stops if not _is_meal_stop(s)), None)
            if scenic_stop is not None:
                removed_poi_id = scenic_stop.poi.poi_id
                remove_ids.append(removed_poi_id)

    patch = EditPatch(
        target_days=list(scenario.get("target_days", [])),
        add_pois=list(scenario.get("add_pois", [])),
        remove_poi_ids=remove_ids,
        replace_hotel=scenario.get("replace_hotel"),
        meal_preference_override=scenario.get("meal_preference_override"),
        pace_override=scenario.get("pace_override"),
        indoor_only_days=list(scenario.get("indoor_only_days", [])),
    )

    edit_res = await apply_partial_replan(
        base_res.itinerary,
        patch,
        map_service=map_service,
        candidate_pois=inputs["candidate_pool"],
        candidate_hotels=inputs["hotels"],
        candidate_restaurants=inputs["restaurants"],
    )
    intent_ok, zero_reg, frozen_ok, hotel_order_ok, notes = _evaluate_edit_outcome(
        scenario=scenario,
        base_itinerary=base_res.itinerary,
        edit_res=edit_res,
        removed_poi_id=removed_poi_id,
    )
    return _build_case_record(
        case_spec=case_spec,
        res=edit_res,
        is_edit_case=True,
        edit_intent_fulfilled=intent_ok,
        edit_zero_regression=zero_reg,
        edit_frozen_days_preserved=frozen_ok,
        edit_hotel_order_preserved=hotel_order_ok,
        notes=notes,
    )


def _summarize_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    total_cases = len(records)
    feasible_records = [r for r in records if r["feasible"]]
    infeasible_records = [r for r in records if not r["feasible"]]
    edit_records = [r for r in records if r["is_edit_case"]]

    total_stops = sum(r["stop_count"] for r in records)
    total_grounded = sum(r["grounded_stop_count"] for r in records)
    itinerary_grounded_rate = round(total_grounded / total_stops, 4) if total_stops > 0 else 1.0

    feasible_zero_cases = sum(
        1 for r in feasible_records if r["error_violation_count"] == 0 and r["passed_assertions"]
    )
    feasible_zero_rate = (
        round(feasible_zero_cases / len(feasible_records), 4) if feasible_records else 0.0
    )

    comparable_same_anchor = [
        r
        for r in feasible_records
        if not r["has_return_hub"]
        and r["recall_transit_min"] is not None
        and r["greedy_transit_min"] is not None
    ]
    recall_savings = [
        r["transit_saved_vs_recall_pct"]
        for r in comparable_same_anchor
        if r["transit_saved_vs_recall_pct"] is not None
    ]
    greedy_savings = [
        r["transit_saved_vs_greedy_pct"]
        for r in comparable_same_anchor
        if r["transit_saved_vs_greedy_pct"] is not None
    ]
    all_recall_savings = [
        r["transit_saved_vs_recall_pct"]
        for r in feasible_records
        if r["transit_saved_vs_recall_pct"] is not None
    ]
    all_greedy_savings = [
        r["transit_saved_vs_greedy_pct"]
        for r in feasible_records
        if r["transit_saved_vs_greedy_pct"] is not None
    ]

    edit_fulfilled_count = sum(1 for r in edit_records if r["edit_intent_fulfilled"] is True)
    edit_zero_reg_count = sum(1 for r in edit_records if r["edit_zero_regression"] is True)
    edit_intent_rate = round(edit_fulfilled_count / len(edit_records), 4) if edit_records else 1.0
    edit_zero_reg_rate = round(edit_zero_reg_count / len(edit_records), 4) if edit_records else 1.0

    latencies = [float(r["elapsed_ms"]) for r in records]
    avg_elapsed_ms = round(sum(latencies) / len(latencies), 2) if latencies else 0.0
    max_elapsed_ms = round(max(latencies), 2) if latencies else 0.0
    p95_elapsed_ms = _percentile(latencies, 95.0)

    comparable_all = [
        r
        for r in feasible_records
        if r["recall_transit_min"] is not None and r["greedy_transit_min"] is not None
    ]
    avg_full_transit = (
        round(sum(r["total_transit_min"] for r in comparable_all) / len(comparable_all), 2)
        if comparable_all
        else 0.0
    )
    avg_per_stop = (
        round(
            sum(r["avg_transit_per_stop_min"] for r in comparable_all) / len(comparable_all),
            2,
        )
        if comparable_all
        else 0.0
    )
    avg_core_transit = (
        round(
            sum(r["attraction_transit_min"] for r in comparable_same_anchor)
            / len(comparable_same_anchor),
            2,
        )
        if comparable_same_anchor
        else 0.0
    )
    avg_recall_transit = (
        round(
            sum(int(r["recall_transit_min"]) for r in comparable_same_anchor)
            / len(comparable_same_anchor),
            2,
        )
        if comparable_same_anchor
        else 0.0
    )
    avg_greedy_transit = (
        round(
            sum(int(r["greedy_transit_min"]) for r in comparable_same_anchor)
            / len(comparable_same_anchor),
            2,
        )
        if comparable_same_anchor
        else 0.0
    )
    feasible_total_violations = sum(
        r["error_violation_count"] + r["warning_violation_count"] for r in feasible_records
    )
    recall_total_violations = sum(int(r.get("recall_violation_count", 0)) for r in feasible_records)
    greedy_total_violations = sum(int(r.get("greedy_violation_count", 0)) for r in feasible_records)

    return {
        "total_cases": total_cases,
        "feasible_cases": len(feasible_records),
        "infeasible_cases": len(infeasible_records),
        "partial_replan_cases": len(edit_records),
        "comparable_same_anchor_cases": len(comparable_same_anchor),
        "feasible_zero_violation_cases": feasible_zero_cases,
        "itinerary_grounded_rate": itinerary_grounded_rate,
        "feasible_zero_violation_rate": feasible_zero_rate,
        "avg_transit_saved_vs_recall_pct": (
            round(sum(recall_savings) / len(recall_savings), 2) if recall_savings else 0.0
        ),
        "avg_transit_saved_vs_greedy_pct": (
            round(sum(greedy_savings) / len(greedy_savings), 2) if greedy_savings else 0.0
        ),
        "all_feasible_saved_vs_recall_pct": (
            round(sum(all_recall_savings) / len(all_recall_savings), 2)
            if all_recall_savings
            else 0.0
        ),
        "all_feasible_saved_vs_greedy_pct": (
            round(sum(all_greedy_savings) / len(all_greedy_savings), 2)
            if all_greedy_savings
            else 0.0
        ),
        "edit_intent_fulfillment_rate": edit_intent_rate,
        "edit_zero_regression_rate": edit_zero_reg_rate,
        "avg_full_transit_min": avg_full_transit,
        "avg_transit_per_stop_min": avg_per_stop,
        "avg_core_transit_min": avg_core_transit,
        "avg_recall_transit_min": avg_recall_transit,
        "avg_greedy_transit_min": avg_greedy_transit,
        "feasible_total_violations": feasible_total_violations,
        "recall_total_violations": recall_total_violations,
        "greedy_total_violations": greedy_total_violations,
        "avg_elapsed_ms": avg_elapsed_ms,
        "p95_elapsed_ms": p95_elapsed_ms,
        "max_elapsed_ms": max_elapsed_ms,
        "cities_covered": sorted({r["city"] for r in records}),
    }


async def run_l1_evaluation(cases_path: Path | None = None) -> dict[str, Any]:
    """Run all L1 benchmark cases inside an isolated temp cache directory."""
    resolved_path = (cases_path or DEFAULT_CASES_PATH).resolve()
    raw_doc = json.loads(resolved_path.read_text(encoding="utf-8"))
    case_specs: list[dict[str, Any]] = raw_doc.get("cases", [])

    with tempfile.TemporaryDirectory(prefix="trip_agent_l1_eval_") as tmp_dir:
        cache_db = Path(tmp_dir) / "l1_eval_cache.db"
        settings = Settings(
            llm_mode="mock",
            amap_mode="mock",
            weather_mode="mock",
            search_mode="mock",
            cache_db_path=str(cache_db),
        )
        map_service = MapService(settings=settings)
        await map_service.cache.initialize()

        records: list[dict[str, Any]] = []
        for case_spec in case_specs:
            records.append(await _run_single_case(case_spec, map_service))

    summary = _summarize_records(records)
    return {
        "suite_version": raw_doc.get("version", "1.0"),
        "cases_path": str(resolved_path),
        "summary": summary,
        "cases": records,
    }


def format_markdown_report(report: dict[str, Any]) -> str:
    """Format the L1 evaluation summary and per-case table as Markdown."""
    s = report["summary"]
    same_n = s["comparable_same_anchor_cases"]
    feas_n = s["feasible_cases"]
    cases_summary = (
        f"{s['total_cases']} / {feas_n} / {s['infeasible_cases']} / {s['partial_replan_cases']}"
    )
    zero_viol_detail = (
        f"{s['feasible_zero_violation_rate']:.2%} ({s['feasible_zero_violation_cases']}/{feas_n})"
    )
    recall_detail = (
        f"{s['avg_transit_saved_vs_recall_pct']:+.2f}% "
        f"({s['avg_core_transit_min']:.1f} vs {s['avg_recall_transit_min']:.1f} min, "
        f"基线含 {s.get('recall_total_violations', 0)} 处冲突; "
        f"all {feas_n} feasible: {s['all_feasible_saved_vs_recall_pct']:+.2f}%)"
    )
    greedy_detail = (
        f"{s['avg_transit_saved_vs_greedy_pct']:+.2f}% "
        f"({s['avg_core_transit_min']:.1f} vs {s['avg_greedy_transit_min']:.1f} min, "
        f"基线含 {s.get('greedy_total_violations', 0)} 处冲突; "
        f"all {feas_n} feasible: {s['all_feasible_saved_vs_greedy_pct']:+.2f}%)"
    )
    full_transit_detail = (
        f"{s['avg_full_transit_min']:.1f} min / {s['avg_transit_per_stop_min']:.2f} min/stop"
    )
    latency_detail = (
        f"{s['avg_elapsed_ms']:.2f} / {s['p95_elapsed_ms']:.2f} / {s['max_elapsed_ms']:.2f} ms"
    )
    breakdown_header = (
        "| ID | City | Category | Feas | Grounded | Full (min) | Avg/Stop | Core (min) | "
        "Recall | Greedy | vs Recall | vs Greedy | Err/Warn | Rep | Time (ms) | Check |"
    )
    breakdown_align = (
        "| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | "
        ":---: | :---: | :---: | :---: | :---: | :---: | :--- |"
    )
    lines = [
        "# L1 Offline Multi-Baseline Evaluation Report (22 Cases)",
        "",
        "## Summary Metrics",
        "",
        "| Metric | Value | Gate Target |",
        "| :--- | :--- | :--- |",
        f"| Total / Feasible / Infeasible / Edit Cases | {cases_summary} | >= 20 |",
        f"| Cities Covered | {', '.join(s['cities_covered'])} | 6 cities |",
        f"| Itinerary Grounded Rate | {s['itinerary_grounded_rate']:.2%} | == 100.00% |",
        f"| Feasible Zero-Violation Rate | {zero_viol_detail} | >= 95.00% |",
        f"| Avg Core Saved vs Recall ({same_n} same-anchor) | {recall_detail} | > 0.00% |",
        f"| Avg Core Saved vs Greedy ({same_n} same-anchor) | {greedy_detail} | >= 0.00% |",
        f"| Avg Full-Itinerary Transit / Per-Stop | {full_transit_detail} | Reported alongside |",
        f"| Edit Intent Fulfillment Rate | {s['edit_intent_fulfillment_rate']:.2%} | >= 95.00% |",
        f"| Edit Zero-Regression Rate | {s['edit_zero_regression_rate']:.2%} | >= 95.00% |",
        f"| Solver Latency (Avg / P95 / Max) | {latency_detail} | P95 < 500.00 ms |",
        "",
        "## Per-Case Breakdown",
        "",
        breakdown_header,
        breakdown_align,
    ]
    for c in report["cases"]:
        rec_s = f"{c['recall_transit_min']}" if c["recall_transit_min"] is not None else "-"
        grd_s = f"{c['greedy_transit_min']}" if c["greedy_transit_min"] is not None else "-"
        sv_r = (
            f"{c['transit_saved_vs_recall_pct']:+.1f}%"
            if c["transit_saved_vs_recall_pct"] is not None
            else "-"
        )
        sv_g = (
            f"{c['transit_saved_vs_greedy_pct']:+.1f}%"
            if c["transit_saved_vs_greedy_pct"] is not None
            else "-"
        )
        if c["is_edit_case"]:
            status = (
                "EDIT_OK"
                if c["edit_intent_fulfilled"] and c["edit_zero_regression"]
                else f"EDIT_FAIL({';'.join(c['notes'])})"
            )
        elif not c["feasible"]:
            status = (
                "INFEASIBLE_HONEST" if c["passed_assertions"] else f"FAIL({';'.join(c['notes'])})"
            )
        elif c["has_return_hub"]:
            status = "PASS (hub_end)" if c["passed_assertions"] else f"FAIL({';'.join(c['notes'])})"
        else:
            status = "PASS" if c["passed_assertions"] else f"FAIL({';'.join(c['notes'])})"

        lines.append(
            f"| {c['id']} | {c['city']} | {c['category']} | "
            f"{'Y' if c['feasible'] else 'N'} | {c['itinerary_grounded_rate']:.0%} | "
            f"{c['total_transit_min']} | {c['avg_transit_per_stop_min']:.2f} | "
            f"{c['attraction_transit_min']} | {rec_s} | {grd_s} | {sv_r} | {sv_g} | "
            f"{c['error_violation_count']}/{c['warning_violation_count']} | "
            f"{c['repair_rounds']} | {c['elapsed_ms']:.2f} | {status} |"
        )
    return "\n".join(lines)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run L1 22-case zero-LLM multi-baseline benchmark suite."
    )
    parser.add_argument(
        "--cases",
        type=Path,
        default=DEFAULT_CASES_PATH,
        help="Path to L1 cases JSON file (default: eval/l1_cases.json)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional output path (.md writes Markdown report; otherwise writes JSON report)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    report = asyncio.run(run_l1_evaluation(args.cases))
    markdown = format_markdown_report(report)
    print(markdown)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        if args.output.suffix.lower() == ".md":
            args.output.write_text(markdown, encoding="utf-8")
        else:
            args.output.write_text(
                json.dumps(report, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
