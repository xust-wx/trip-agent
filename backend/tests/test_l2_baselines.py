from __future__ import annotations

import datetime as dt
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, TypeVar

import pytest
from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_SRC = REPO_ROOT / "backend" / "src"
EVAL_DIR = REPO_ROOT / "eval"
for _path in (BACKEND_SRC, EVAL_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from l2_baselines import (
    JudgeScore,
    PairwiseJudgeResult,
    PureLLMComparisonResult,
    PureLLMRawDay,
    PureLLMRawItinerary,
    PureLLMRawStop,
    evaluate_with_judge,
    run_pure_llm_comparison,
)

from trip_agent.core import Settings
from trip_agent.mcp_client import MapService
from trip_agent.optimizer import optimize_itinerary
from trip_agent.schemas import POICandidate, TripItinerary, TripRequest, WeatherDay

T = TypeVar("T", bound=BaseModel)


class _StubLLMClient:
    """Deterministic LLMClientProtocol stub for testing Pure LLM & Pairwise Judge."""

    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[tuple[str, str, str]] = []

    @property
    def is_configured(self) -> bool:
        return True

    async def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> str:
        raise NotImplementedError

    async def stream_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        if False:
            yield ""
        raise NotImplementedError

    async def complete_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        temperature: float | None = None,
        max_retries: int = 2,
    ) -> T:
        self.calls.append((system_prompt, user_prompt, response_model.__name__))
        result = self._handler(system_prompt, user_prompt, response_model)
        return response_model.model_validate(result)


def _beijing_request(start_date: str = "2026-12-15", days: int = 1) -> TripRequest:
    return TripRequest(
        destination="北京",
        days=days,
        start_date=start_date,
        pace="balanced",
        transport_mode="transit",
    )


def _sunny_weather(start_date: str = "2026-12-15", days: int = 1) -> list[WeatherDay]:
    base = dt.date.fromisoformat(start_date)
    return [
        WeatherDay(
            date=(base + dt.timedelta(days=idx)).isoformat(),
            day_weather="晴",
            night_weather="晴",
            day_temp="10",
            night_temp="0",
            temp_max_c=10.0,
            temp_min_c=0.0,
            is_rainy=False,
        )
        for idx in range(days)
    ]


async def _build_beijing_tripagent_itinerary(
    map_service: MapService,
    request: TripRequest,
    weather: list[WeatherDay],
) -> TripItinerary:
    g1 = await map_service.ground_candidate(
        POICandidate(name="故宫博物院", category="museum", suggested_duration_min=120),
        "北京",
    )
    g2 = await map_service.ground_candidate(
        POICandidate(name="颐和园", category="nature", suggested_duration_min=120),
        "北京",
    )
    assert g1 is not None and g2 is not None
    opt = await optimize_itinerary(
        request,
        [g1, g2],
        map_service,
        weather=weather,
    )
    return opt.itinerary


@pytest.mark.asyncio
async def test_pure_llm_comparison_computes_dual_metrics_on_mixed_real_and_hallucinated_stops(
    tmp_path: Path,
) -> None:
    map_service = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "map.db"))
    )
    # 2026-12-14 is Monday (故宫博物院 closed_weekdays=[0]), ensuring Pure LLM hits a violation.
    request = _beijing_request(start_date="2026-12-14", days=1)
    weather = _sunny_weather(start_date="2026-12-14", days=1)
    tripagent_itinerary = await _build_beijing_tripagent_itinerary(map_service, request, weather)

    raw_payload = PureLLMRawItinerary(
        hotel_name="北京王府井希尔顿酒店",
        days=[
            PureLLMRawDay(
                day_index=1,
                stops=[
                    PureLLMRawStop(
                        name="故宫博物院",
                        category="museum",
                        start_time="09:00",
                        duration_min=120,
                    ),
                    PureLLMRawStop(
                        name="不存在的水晶宫",
                        category="scenic",
                        start_time="11:30",
                        duration_min=90,
                    ),
                    PureLLMRawStop(
                        name="颐和园",
                        category="nature",
                        start_time="14:00",
                        duration_min=120,
                    ),
                ],
            )
        ],
    )
    stub_llm = _StubLLMClient(lambda _sys, _usr, _model: raw_payload.model_dump())

    result = await run_pure_llm_comparison(
        request,
        tripagent_itinerary,
        llm_client=stub_llm,
        map_service=map_service,
        weather=weather,
        simulated=False,
    )

    assert isinstance(result, PureLLMComparisonResult)
    assert result.simulated is False
    assert result.status == "ok"
    assert result.error == ""
    assert result.raw_stop_count == 3
    assert result.grounded_stop_count == 2
    assert result.hallucinated_stops == ["不存在的水晶宫"]
    assert result.hallucination_rate == pytest.approx(1 / 3, abs=1e-4)
    assert result.grounded_rate == pytest.approx(2 / 3, abs=1e-4)

    # Metric #1: unoptimized Pure LLM violations & transit
    assert result.pure_error_violations >= 1
    assert "CLOSED_ON_WEEKDAY" in result.pure_violation_codes
    assert result.pure_zero_violation is False
    assert result.pure_total_transit_min is not None and result.pure_total_transit_min > 0
    assert result.pure_avg_transit_per_stop_min is not None
    assert result.pure_avg_transit_per_stop_min == pytest.approx(
        result.pure_total_transit_min / 2.0, abs=1e-2
    )
    assert result.tripagent_avg_transit_per_stop_min is not None

    # Metric #2: same-POI-set fair comparison
    assert result.same_set_poi_count == 2
    assert result.same_set_pure_core_transit_min is not None
    assert result.same_set_pure_core_transit_min > 0
    assert result.same_set_reopt_core_transit_min is not None
    assert result.same_set_reopt_core_transit_min >= 0
    expected_saved = round(
        (
            (result.same_set_pure_core_transit_min - result.same_set_reopt_core_transit_min)
            / result.same_set_pure_core_transit_min
        )
        * 100.0,
        2,
    )
    assert result.same_set_transit_saved_pct == pytest.approx(expected_saved, abs=1e-2)
    assert result.same_set_reopt_error_violations is not None
    assert result.same_set_violations_eliminated == (
        result.pure_error_violations - result.same_set_reopt_error_violations
    )
    assert len(stub_llm.calls) == 1
    assert "不存在的水晶宫" in result.pure_summary_text


@pytest.mark.asyncio
async def test_pure_llm_comparison_handles_all_hallucinated_zero_grounded_without_div_zero(
    tmp_path: Path,
) -> None:
    map_service = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "map_zero.db"))
    )
    request = _beijing_request(start_date="2026-12-15", days=1)
    weather = _sunny_weather(start_date="2026-12-15", days=1)
    tripagent_itinerary = await _build_beijing_tripagent_itinerary(map_service, request, weather)

    raw_payload = PureLLMRawItinerary(
        hotel_name="幻觉大酒店",
        days=[
            PureLLMRawDay(
                day_index=1,
                stops=[
                    PureLLMRawStop(name="不存在的水晶宫"),
                    PureLLMRawStop(name="虚空仙境乐园"),
                ],
            )
        ],
    )
    stub_llm = _StubLLMClient(lambda _sys, _usr, _model: raw_payload.model_dump())

    result = await run_pure_llm_comparison(
        request,
        tripagent_itinerary,
        llm_client=stub_llm,
        map_service=map_service,
        weather=weather,
        simulated=False,
    )

    assert result.status == "ok"
    assert result.raw_stop_count == 2
    assert result.grounded_stop_count == 0
    assert result.hallucinated_stops == ["不存在的水晶宫", "虚空仙境乐园"]
    assert result.hallucination_rate == 1.0
    assert result.grounded_rate == 0.0
    assert result.pure_avg_transit_per_stop_min is None
    assert result.same_set_poi_count == 0
    assert result.same_set_pure_core_transit_min is None
    assert result.same_set_reopt_core_transit_min is None
    assert result.same_set_transit_saved_pct is None


@pytest.mark.asyncio
async def test_pure_llm_comparison_catches_llm_failure_gracefully(tmp_path: Path) -> None:
    map_service = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "map_err.db"))
    )
    request = _beijing_request()
    weather = _sunny_weather()
    tripagent_itinerary = await _build_beijing_tripagent_itinerary(map_service, request, weather)

    def _raise_timeout(_sys: str, _usr: str, _model: Any) -> dict[str, Any]:
        raise RuntimeError("timeout")

    stub_llm = _StubLLMClient(_raise_timeout)
    result = await run_pure_llm_comparison(
        request,
        tripagent_itinerary,
        llm_client=stub_llm,
        map_service=map_service,
        weather=weather,
        simulated=False,
    )

    assert result.simulated is False
    assert result.status == "error"
    assert "timeout" in result.error


@pytest.mark.asyncio
async def test_pure_llm_comparison_simulated_mode_runs_without_llm_calls(tmp_path: Path) -> None:
    map_service = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "map_sim.db"))
    )
    request = _beijing_request(start_date="2026-12-15", days=2)
    weather = _sunny_weather(start_date="2026-12-15", days=2)
    tripagent_itinerary = await _build_beijing_tripagent_itinerary(map_service, request, weather)

    def _forbid_llm(_sys: str, _usr: str, _model: Any) -> dict[str, Any]:
        raise AssertionError("simulated=True must not call llm_client")

    stub_llm = _StubLLMClient(_forbid_llm)
    result = await run_pure_llm_comparison(
        request,
        tripagent_itinerary,
        llm_client=stub_llm,
        map_service=map_service,
        weather=weather,
        simulated=True,
    )

    assert result.simulated is True
    assert result.status == "ok"
    assert result.raw_stop_count >= 3
    assert result.grounded_stop_count >= 2
    assert len(result.hallucinated_stops) == 1
    assert result.same_set_poi_count >= 2
    assert len(stub_llm.calls) == 0


@pytest.mark.asyncio
async def test_evaluate_with_judge_unmaps_randomized_ab_order(tmp_path: Path) -> None:
    map_service = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "map_judge.db"))
    )
    request = _beijing_request(start_date="2026-12-15", days=1)
    weather = _sunny_weather(start_date="2026-12-15", days=1)
    tripagent_itinerary = await _build_beijing_tripagent_itinerary(map_service, request, weather)
    pure_summary = (
        "Day 1: 09:00 不存在的水晶宫 (幻觉未对齐); 14:00 颐和园 (90min). "
        "Violations: 1, Hallucinations: 1"
    )

    # 1) Deterministic simulated=True scoring works for both even & odd seeds.
    for seed in (0, 1):
        sim_res = await evaluate_with_judge(
            request,
            tripagent_itinerary,
            pure_summary,
            llm_client=_StubLLMClient(lambda *_: {}),
            simulated=True,
            seed=seed,
        )
        assert isinstance(sim_res, PairwiseJudgeResult)
        assert sim_res.simulated is True
        assert sim_res.status == "ok"
        assert isinstance(sim_res.tripagent, JudgeScore)
        assert isinstance(sim_res.pure_llm, JudgeScore)
        assert sim_res.winner == "tripagent"

    # 2) Live stubbed LLM judge with A/B swap (seed=0 vs seed=1) unmaps winner & scores accurately.
    tripagent_marker = "故宫博物院"

    def _judge_preferring_tripagent(_sys: str, user_prompt: str, _model: Any) -> dict[str, Any]:
        # Split Candidate A vs Candidate B section to verify actual placement in prompt.
        _, rest = user_prompt.split("Candidate A", 1)
        cand_a_block, cand_b_block = rest.split("Candidate B", 1)
        a_is_tripagent = tripagent_marker in cand_a_block and tripagent_marker not in cand_b_block
        hi = {
            "realism": 5,
            "coherence": 5,
            "constraint_adherence": 5,
            "practicality": 5,
            "overall": 5.0,
            "rationale": "Grounded and conflict-free",
        }
        lo = {
            "realism": 2,
            "coherence": 3,
            "constraint_adherence": 2,
            "practicality": 3,
            "overall": 2.5,
            "rationale": "Contains hallucinated stop",
        }
        if a_is_tripagent:
            return {"candidate_a": hi, "candidate_b": lo, "winner": "A"}
        return {"candidate_a": lo, "candidate_b": hi, "winner": "B"}

    stub_ta = _StubLLMClient(_judge_preferring_tripagent)
    res_even = await evaluate_with_judge(
        request,
        tripagent_itinerary,
        pure_summary,
        llm_client=stub_ta,
        simulated=False,
        seed=0,
    )
    res_odd = await evaluate_with_judge(
        request,
        tripagent_itinerary,
        pure_summary,
        llm_client=stub_ta,
        simulated=False,
        seed=1,
    )
    assert res_even.status == "ok" and res_odd.status == "ok"
    assert res_even.winner == "tripagent" and res_odd.winner == "tripagent"
    assert res_even.tripagent is not None and res_even.tripagent.overall == 5.0
    assert res_odd.tripagent is not None and res_odd.tripagent.overall == 5.0
    assert res_even.pure_llm is not None and res_even.pure_llm.overall == 2.5
    assert res_odd.pure_llm is not None and res_odd.pure_llm.overall == 2.5

    # 3) Reverse case: when judge picks Pure LLM, seed=0 and seed=1 unmap to pure_llm.
    def _judge_preferring_pure(_sys: str, user_prompt: str, _model: Any) -> dict[str, Any]:
        _, rest = user_prompt.split("Candidate A", 1)
        cand_a_block, _ = rest.split("Candidate B", 1)
        a_is_pure = "不存在的水晶宫" in cand_a_block
        hi = {
            "realism": 4,
            "coherence": 5,
            "constraint_adherence": 5,
            "practicality": 5,
            "overall": 4.75,
            "rationale": "Preferred pure",
        }
        lo = {
            "realism": 3,
            "coherence": 3,
            "constraint_adherence": 3,
            "practicality": 3,
            "overall": 3.0,
            "rationale": "Lower score",
        }
        if a_is_pure:
            return {"candidate_a": hi, "candidate_b": lo, "winner": "A"}
        return {"candidate_a": lo, "candidate_b": hi, "winner": "B"}

    stub_pure = _StubLLMClient(_judge_preferring_pure)
    rev_even = await evaluate_with_judge(
        request,
        tripagent_itinerary,
        pure_summary,
        llm_client=stub_pure,
        simulated=False,
        seed=0,
    )
    rev_odd = await evaluate_with_judge(
        request,
        tripagent_itinerary,
        pure_summary,
        llm_client=stub_pure,
        simulated=False,
        seed=1,
    )
    assert rev_even.winner == "pure_llm" and rev_odd.winner == "pure_llm"
    assert rev_even.pure_llm is not None and rev_even.pure_llm.overall == 4.75
    assert rev_odd.pure_llm is not None and rev_odd.pure_llm.overall == 4.75


@pytest.mark.asyncio
async def test_evaluate_with_judge_catches_llm_failure_gracefully(tmp_path: Path) -> None:
    map_service = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "map_jerr.db"))
    )
    request = _beijing_request()
    weather = _sunny_weather()
    tripagent_itinerary = await _build_beijing_tripagent_itinerary(map_service, request, weather)

    def _boom(_sys: str, _usr: str, _model: Any) -> dict[str, Any]:
        raise RuntimeError("judge api error")

    res = await evaluate_with_judge(
        request,
        tripagent_itinerary,
        "summary",
        llm_client=_StubLLMClient(_boom),
        simulated=False,
        seed=0,
    )
    assert res.simulated is False
    assert res.status == "error"
    assert "judge api error" in res.error
