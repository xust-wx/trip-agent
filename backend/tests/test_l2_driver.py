from __future__ import annotations

import copy
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_SRC = REPO_ROOT / "backend" / "src"
EVAL_DIR = REPO_ROOT / "eval"
for _path in (BACKEND_SRC, EVAL_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from l2_driver import (
    AutoHITLDriver,
    HITLDriverStopError,
    L2CaseExecution,
    L2CaseOutcome,
    _resolve_dynamic_turn,
    resolve_case_placeholders,
    run_l2_case,
)

from trip_agent.agent import SessionRunResult, TripSessionRunner

L2_CASES_PATH = EVAL_DIR / "l2_cases.json"
BACKEND_DATA_DIR = REPO_ROOT / "backend" / "data"


def _snapshot_dir(path: Path) -> dict[str, tuple[int, int]]:
    if not path.exists():
        return {}
    return {
        str(p.relative_to(path)): (p.stat().st_size, p.stat().st_mtime_ns)
        for p in sorted(path.rglob("*"))
        if p.is_file()
    }


def _load_cases() -> list[dict[str, Any]]:
    raw = json.loads(L2_CASES_PATH.read_text(encoding="utf-8"))
    return list(raw["cases"])


def test_resolve_case_placeholders_supports_relative_dates_without_mutation() -> None:
    pinned_today = dt.date(2026, 12, 8)  # Tuesday
    original: dict[str, Any] = {
        "id": "L2-TEST",
        "initial_message": "{{today+3}}去北京玩3天，避开{{next_monday}}，备选{{next_tuesday}}",
        "hitl1_scripts": [{"action": "confirm", "start_date": "{{today+4}}", "alt": "{{today}}"}],
        "nested": [{"past": "{{today-1}}", "far": "{{today+20}}", "fri": "{{next_friday}}"}],
    }
    snapshot = copy.deepcopy(original)

    resolved = resolve_case_placeholders(original, today=pinned_today)

    assert original == snapshot
    assert resolved["initial_message"] == ("2026-12-11去北京玩3天，避开2026-12-14，备选2026-12-15")
    assert resolved["hitl1_scripts"][0]["start_date"] == "2026-12-12"
    assert resolved["hitl1_scripts"][0]["alt"] == "2026-12-08"
    assert resolved["nested"][0]["past"] == "2026-12-07"
    assert resolved["nested"][0]["far"] == "2026-12-28"
    assert resolved["nested"][0]["fri"] == "2026-12-11"
    assert dt.date.fromisoformat("2026-12-14").weekday() == 0
    assert dt.date.fromisoformat("2026-12-15").weekday() == 1
    assert dt.date.fromisoformat("2026-12-11").weekday() == 4


def test_resolve_dynamic_turn_raises_when_poi_missing() -> None:
    from trip_agent.schemas import DayPlan, TripItinerary, TripRequest

    itinerary = TripItinerary(
        request=TripRequest(destination="杭州", days=2, start_date="2026-12-10"),
        days=[DayPlan(day_index=1, stops=[]), DayPlan(day_index=2, stops=[])],
    )
    with pytest.raises(ValueError, match="not found in itinerary"):
        _resolve_dynamic_turn({"message": "第{{day_of:不存在景点}}天去掉"}, itinerary)


def test_l2_cases_catalog_covers_22_cases_six_cities_and_key_categories() -> None:
    assert L2_CASES_PATH.exists(), "eval/l2_cases.json must exist"
    cases = _load_cases()
    assert len(cases) == 22

    required_keys = {
        "id",
        "title",
        "city",
        "category",
        "live_eligible",
        "initial_message",
        "hitl1_scripts",
        "hitl2_scripts",
        "follow_up_turns",
        "assertions",
    }
    ids = [c["id"] for c in cases]
    assert ids == [f"L2-{idx:02d}" for idx in range(1, 23)]
    for case in cases:
        assert required_keys.issubset(case.keys()), f"{case.get('id')} missing required keys"
        assert "2026-12-" not in json.dumps(case, ensure_ascii=False)

    domestic_cities = {c["city"] for c in cases}
    for expected_city in ("北京", "杭州", "成都", "西安", "厦门", "上海"):
        assert expected_city in domestic_cities

    live_cases = [c for c in cases if c.get("live_eligible") is True]
    assert len(live_cases) == 5
    assert {"北京", "杭州", "成都", "西安", "厦门"}.issubset({c["city"] for c in live_cases})

    partial_cases = [
        c
        for c in cases
        if any(t.get("turn_type") == "partial_edit" for t in c.get("follow_up_turns", []))
    ]
    restart_cases = [
        c
        for c in cases
        if any(t.get("turn_type") == "restart_trip" for t in c.get("follow_up_turns", []))
    ]
    foreign_cases = [
        c for c in cases if c.get("assertions", {}).get("expect_out_of_scope_blocked") is True
    ]
    custom_poi_cases = [
        c for c in cases if c.get("assertions", {}).get("verify_zero_dup_llm") is True
    ]
    infeasible_cases = [
        c for c in cases if c.get("assertions", {}).get("expect_infeasible_honest") is True
    ]

    assert len(partial_cases) >= 5
    assert len(restart_cases) >= 2
    assert len(foreign_cases) >= 2
    assert len(custom_poi_cases) >= 1
    assert len(infeasible_cases) >= 1


def test_auto_hitl_driver_consumes_scripts_and_stops_on_exhaustion() -> None:
    driver = AutoHITLDriver(
        hitl1_scripts=[{"action": "confirm", "destination": "杭州", "days": 2}],
        hitl2_scripts=[{"action": "confirm", "max_pois": 2}],
        max_hitl_steps=4,
        allow_default_confirm=False,
    )

    p1 = driver.next_resume("hitl1", {"destinations": [{"city": "杭州"}]})
    assert p1 == {"action": "confirm", "destination": "杭州", "days": 2}

    p2 = driver.next_resume(
        "hitl2",
        {
            "pois": [{"poi_id": "P1"}, {"poi_id": "P2"}, {"poi_id": "P3"}],
            "hotels": [{"poi_id": "H1"}],
        },
    )
    assert p2["action"] == "confirm"
    assert p2["selected_poi_ids"] == ["P1", "P2"]
    assert driver.hitl_steps == 2

    with pytest.raises(HITLDriverStopError, match="exhausted"):
        driver.next_resume("hitl2", {"pois": []})

    bad_names_driver = AutoHITLDriver(
        hitl2_scripts=[{"action": "confirm", "selected_poi_names": ["不存在景点"]}]
    )
    with pytest.raises(HITLDriverStopError, match="matched no candidates"):
        bad_names_driver.next_resume("hitl2", {"pois": [{"poi_id": "P1", "name": "西湖"}]})

    capped_driver = AutoHITLDriver(max_hitl_steps=1)
    capped_driver.next_resume("hitl2", {"pois": [{"poi_id": "P1"}]})
    with pytest.raises(HITLDriverStopError, match="max_hitl_steps"):
        capped_driver.next_resume("hitl2", {"pois": [{"poi_id": "P1"}]})


@pytest.mark.asyncio
async def test_run_l2_case_aborts_cleanly_on_max_hitl_steps_exhaustion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _always_wait(
        self: TripSessionRunner,
        user_id: str,
        thread_id: str,
        resume_payload: dict[str, Any],
        **kwargs: Any,
    ) -> SessionRunResult:
        _ = (self, user_id, resume_payload, kwargs)
        return SessionRunResult(
            run_id="loop-run",
            thread_id=thread_id,
            status="waiting_hitl",
            interrupt_type="hitl2",
            interrupt_payload={"pois": [{"poi_id": "MOCK_HZ_001"}], "hotels": []},
        )

    monkeypatch.setattr(TripSessionRunner, "resume_hitl", _always_wait)

    case_spec: dict[str, Any] = {
        "id": "L2-LOOP",
        "title": "无限 HITL 死循环保护测试",
        "city": "杭州",
        "category": "guardrail",
        "live_eligible": False,
        "initial_message": "{{today+3}}去杭州玩2天",
        "hitl1_scripts": [],
        "hitl2_scripts": [],
        "follow_up_turns": [],
        "assertions": {"expected_status": "completed"},
    }

    execution = await run_l2_case(case_spec, mode="mock", max_hitl_steps=2)
    assert isinstance(execution, L2CaseExecution)
    assert isinstance(execution.outcome, L2CaseOutcome)
    assert execution.outcome.passed is False
    assert execution.outcome.hitl_steps == 2
    assert any("max_hitl_steps" in note for note in execution.outcome.notes)


@pytest.mark.asyncio
async def test_run_l2_case_enforces_shared_max_hitl_steps_across_follow_up_turns() -> None:
    restart_case = next(
        c
        for c in _load_cases()
        if any(t.get("turn_type") == "restart_trip" for t in c.get("follow_up_turns", []))
    )
    # Parent takes 1 HITL step ('hitl2'); restart child needs 2 more ('hitl1' -> 'hitl2').
    # With shared max_hitl_steps=2, child aborts cleanly at step 2 with exact accounting.
    execution = await run_l2_case(restart_case, mode="mock", max_hitl_steps=2)
    assert execution.outcome.passed is False
    assert execution.outcome.hitl_steps == 2
    assert any("max_hitl_steps" in note for note in execution.outcome.notes)


@pytest.mark.asyncio
async def test_run_l2_case_refuses_live_mode_without_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.setenv("LLM_API_KEY", "")

    case_spec = _load_cases()[0]
    with pytest.raises(RuntimeError, match="live"):
        await run_l2_case(case_spec, mode="live")

    monkeypatch.setenv("LLM_MODE", "live")
    monkeypatch.setenv("LLM_API_KEY", "your_deepseek_api_key_here")
    with pytest.raises(RuntimeError, match="configured"):
        await run_l2_case(case_spec, mode="live")


@pytest.mark.asyncio
async def test_run_l2_case_executes_key_scenarios_and_preserves_backend_data_isolation() -> None:
    before_snap = _snapshot_dir(BACKEND_DATA_DIR)
    cases = _load_cases()

    custom_case = next(c for c in cases if c.get("assertions", {}).get("verify_zero_dup_llm"))
    partial_case = next(
        c
        for c in cases
        if c.get("category") == "entry_b_partial_replan"
        or (
            c.get("hitl1_scripts")
            and any(t.get("turn_type") == "partial_edit" for t in c.get("follow_up_turns", []))
        )
    )
    restart_case = next(
        c
        for c in cases
        if any(t.get("turn_type") == "restart_trip" for t in c.get("follow_up_turns", []))
    )
    foreign_case = next(
        c for c in cases if c.get("assertions", {}).get("expect_out_of_scope_blocked")
    )

    res_custom = await run_l2_case(custom_case, mode="mock")
    assert res_custom.outcome.passed is True, res_custom.outcome.notes
    assert res_custom.outcome.zero_dup_llm_verified is True
    assert res_custom.outcome.itinerary_grounded_rate == 1.0
    assert res_custom.final_itinerary is not None

    res_partial = await run_l2_case(partial_case, mode="mock")
    assert res_partial.outcome.passed is True, res_partial.outcome.notes
    assert res_partial.outcome.edit_frozen_days_preserved is True
    assert res_partial.outcome.edit_intent_fulfilled is True
    assert res_partial.outcome.edit_zero_regression is True

    res_restart = await run_l2_case(restart_case, mode="mock")
    assert res_restart.outcome.passed is True, res_restart.outcome.notes
    assert res_restart.outcome.restart_lineage_verified is True

    res_foreign = await run_l2_case(foreign_case, mode="mock")
    assert res_foreign.outcome.passed is True, res_foreign.outcome.notes
    assert res_foreign.outcome.out_of_scope_blocked is True
    assert res_foreign.final_itinerary is None

    after_snap = _snapshot_dir(BACKEND_DATA_DIR)
    assert after_snap == before_snap
