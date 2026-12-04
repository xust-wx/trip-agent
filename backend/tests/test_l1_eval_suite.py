from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_eval_module() -> Any:
    script = REPO_ROOT / "eval" / "run_l1_eval.py"
    spec = importlib.util.spec_from_file_location("run_l1_eval", script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.asyncio
async def test_l1_22_cases_meet_phase2_exit_criteria() -> None:
    mod = _load_eval_module()
    report = await mod.run_l1_evaluation(REPO_ROOT / "eval" / "l1_cases.json")
    summary = report["summary"]
    assert summary["total_cases"] >= 20
    assert summary["itinerary_grounded_rate"] == 1.0
    assert summary["feasible_zero_violation_rate"] >= 0.95
    assert summary["avg_transit_saved_vs_recall_pct"] > 0.0
    assert summary["avg_transit_saved_vs_greedy_pct"] >= 0.0
    assert summary["edit_intent_fulfillment_rate"] >= 0.95
    assert summary["edit_zero_regression_rate"] >= 0.95
    assert summary["p95_elapsed_ms"] < 500.0


@pytest.mark.asyncio
async def test_l1_suite_covers_six_cities_hard_traps_and_replan_invariants() -> None:
    mod = _load_eval_module()
    report = await mod.run_l1_evaluation(REPO_ROOT / "eval" / "l1_cases.json")
    summary = report["summary"]
    cases = report["cases"]

    assert summary["total_cases"] == 22
    assert summary["feasible_cases"] == 21
    assert summary["infeasible_cases"] == 1
    assert summary["partial_replan_cases"] == 5
    assert set(summary["cities_covered"]) == {"北京", "杭州", "成都", "西安", "厦门", "上海"}

    infeasible = [c for c in cases if not c["feasible"]]
    assert len(infeasible) == 1
    assert infeasible[0]["repair_rounds"] <= 2
    assert "CLOSED_ON_WEEKDAY" in infeasible[0]["error_violation_codes"]

    edit_cases = [c for c in cases if c["is_edit_case"]]
    assert len(edit_cases) == 5
    assert all(c["edit_intent_fulfilled"] is True for c in edit_cases)
    assert all(c["edit_zero_regression"] is True for c in edit_cases)
    frozen_checks = [
        c["edit_frozen_days_preserved"]
        for c in edit_cases
        if c["edit_frozen_days_preserved"] is not None
    ]
    assert len(frozen_checks) >= 1
    assert all(flag is True for flag in frozen_checks)

    hotel_order_checks = [
        c["edit_hotel_order_preserved"]
        for c in edit_cases
        if c["edit_hotel_order_preserved"] is not None
    ]
    assert len(hotel_order_checks) >= 1
    assert all(flag is True for flag in hotel_order_checks)


def test_evaluate_edit_outcome_rejects_missing_first_leg_on_replace_hotel() -> None:
    from trip_agent.optimizer import OptimizationResult
    from trip_agent.schemas import (
        DayPlan,
        GeoPoint,
        GroundedPOI,
        ScheduledStop,
        TransitLeg,
        TripItinerary,
        TripRequest,
    )

    mod = _load_eval_module()
    req = TripRequest(destination="北京", days=1, start_date="2026-12-07")
    h1 = GroundedPOI(
        poi_id="H1",
        name="旧酒店",
        city="北京",
        category="hotel",
        location=GeoPoint(lng=116.40, lat=39.91),
    )
    h2 = GroundedPOI(
        poi_id="H2",
        name="新酒店",
        city="北京",
        category="hotel",
        location=GeoPoint(lng=116.42, lat=39.92),
    )
    poi = GroundedPOI(
        poi_id="P1",
        name="景点一",
        city="北京",
        category="scenic",
        location=GeoPoint(lng=116.41, lat=39.91),
    )
    base_day = DayPlan(
        day_index=1,
        date="2026-12-07",
        weekday=0,
        stops=[
            ScheduledStop(
                poi=poi,
                arrival_minute=555,
                departure_minute=645,
                transit_from_prev=TransitLeg(
                    from_poi_id="H1",
                    to_poi_id="P1",
                    mode="driving",
                    distance_m=1000,
                    duration_min=15,
                    source="mock",
                ),
            )
        ],
    )
    base_itin = TripItinerary(request=req, hotel_anchor=h1, days=[base_day])

    edited_day_missing_leg = DayPlan(
        day_index=1,
        date="2026-12-07",
        weekday=0,
        stops=[
            ScheduledStop(
                poi=poi,
                arrival_minute=555,
                departure_minute=645,
                transit_from_prev=None,
            )
        ],
    )
    edited_itin = TripItinerary(request=req, hotel_anchor=h2, days=[edited_day_missing_leg])
    edit_res = OptimizationResult(itinerary=edited_itin)

    intent_ok, zero_reg, _frozen_ok, hotel_order_ok, notes = mod._evaluate_edit_outcome(
        scenario={"type": "replace_hotel", "expected_hotel_poi_id": "H2"},
        base_itinerary=base_itin,
        edit_res=edit_res,
        removed_poi_id=None,
    )
    assert hotel_order_ok is False
    assert intent_ok is False
    assert zero_reg is False
    assert any("first leg" in n for n in notes)
