from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import BaseModel

import trip_agent.agent.state as state_mod
from trip_agent.agent.state import (
    AGENT_STATE_MODELS,
    CandidatePOIList,
    DestinationRecommendationList,
    GraphDependencies,
    HITL1ResumeInput,
    HITL2ResumeInput,
    IntentRouteDecision,
    ReviseScopeDecision,
    TripGraphState,
)
from trip_agent.core import Settings
from trip_agent.llm import create_llm_client
from trip_agent.mcp_client import MapService
from trip_agent.optimizer import compute_single_repair_step, optimize_itinerary
from trip_agent.schemas import EditPatch, GeoPoint, GroundedPOI, TripRequest, WeatherDay
from trip_agent.storage import build_checkpoint_serializer
from trip_agent.tools import SearchService, WeatherService


@pytest.mark.asyncio
async def test_mock_llm_phase3_structured_decisions() -> None:
    llm = create_llm_client(Settings(llm_mode="mock"))

    r_new = await llm.complete_structured("sys", "下周去杭州玩3天", IntentRouteDecision)
    assert r_new.route == "new_trip"
    assert r_new.intent.destination == "杭州"

    r_foreign = await llm.complete_structured("sys", "我想去东京玩4天", IntentRouteDecision)
    assert r_foreign.route == "unsupported_region"

    r_replan = await llm.complete_structured(
        "sys", "[已有行程目的地:杭州] 第二天改轻松点，我想吃火锅", IntentRouteDecision
    )
    assert r_replan.route == "partial_replan"

    r_restart = await llm.complete_structured(
        "sys", "[已有行程目的地:杭州] 不去杭州了，换成去成都玩4天", IntentRouteDecision
    )
    assert r_restart.route == "restart_trip"
    assert r_restart.intent.destination == "成都"
    assert r_restart.intent.days == 4

    r_qa = await llm.complete_structured("sys", "西湖一般什么时候去最好", IntentRouteDecision)
    assert r_qa.route == "general_qa"

    recs = await llm.complete_structured(
        "sys", "找个暖和海边吃美食的地方玩3天", DestinationRecommendationList
    )
    assert 2 <= len(recs.destinations) <= 3
    assert any(d.city == "厦门" for d in recs.destinations)

    rev = await llm.complete_structured("sys", "酒店换成全季酒店", ReviseScopeDecision)
    assert rev.revise_scope == "hotels"
    assert rev.hotel_keyword and "全季" in rev.hotel_keyword

    rev_rest = await llm.complete_structured("sys", "晚上想吃火锅，不吃海鲜", ReviseScopeDecision)
    assert rev_rest.revise_scope == "restaurants"

    rev_pois = await llm.complete_structured("sys", "加上灵隐寺，去掉雷峰塔", ReviseScopeDecision)
    assert rev_pois.revise_scope == "pois"

    patch = await llm.complete_structured("sys", "酒店换成杭州君悦酒店", EditPatch)
    assert patch.replace_hotel and "君悦" in patch.replace_hotel

    patch_poi = await llm.complete_structured("sys", "第2天加上灵隐寺，去掉MOCK_HZ_002", EditPatch)
    assert 2 in patch_poi.target_days
    assert "灵隐寺" in patch_poi.add_pois
    assert "MOCK_HZ_002" in patch_poi.remove_poi_ids

    cands = await llm.complete_structured("sys", "推荐成都景点", CandidatePOIList)
    assert len(cands.candidates) >= 4


@pytest.mark.asyncio
async def test_single_repair_step_and_zero_round_mode(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "opt.db")))
    hotel_exp = GroundedPOI(
        poi_id="H_EXP",
        name="奢华酒店",
        city="北京",
        category="hotel",
        location=GeoPoint(lng=116.40, lat=39.91),
        estimated_cost_cny=1200.0,
        price_source="amap_verified",
        price_confidence="high",
    )
    hotel_cheap = GroundedPOI(
        poi_id="H_CHP",
        name="经济酒店",
        city="北京",
        category="hotel",
        location=GeoPoint(lng=116.405, lat=39.912),
        estimated_cost_cny=260.0,
        price_source="amap_verified",
        price_confidence="high",
    )
    p1 = GroundedPOI(
        poi_id="P1",
        name="天安门广场",
        city="北京",
        category="scenic",
        location=GeoPoint(lng=116.397, lat=39.903),
        estimated_cost_cny=0.0,
        price_source="amap_verified",
        price_confidence="high",
        priority=5,
    )
    req = TripRequest(
        destination="北京",
        days=2,
        start_date="2026-12-08",
        budget_cny=500.0,
        must_visit=["天安门广场"],
    )
    weather = [
        WeatherDay(date="2026-12-08", day_weather="晴"),
        WeatherDay(date="2026-12-09", day_weather="晴"),
    ]

    r0 = await optimize_itinerary(
        req,
        [p1],
        svc,
        weather=weather,
        hotels=[hotel_exp, hotel_cheap],
        restaurants=[],
        selected_hotel=hotel_exp,
        max_repair_rounds=0,
    )
    assert r0.repair_rounds == 0
    assert any(
        v.code == "BUDGET_EXCEEDED" and v.severity == "error" for v in r0.itinerary.violations
    )

    step = compute_single_repair_step(
        request=req,
        days=r0.itinerary.days,
        violations=r0.itinerary.violations,
        active_pois=[p1],
        weather_days=weather,
        current_hotel=r0.itinerary.hotel_anchor,
        candidate_hotels=[hotel_exp, hotel_cheap],
        candidate_restaurants=[],
    )
    assert step.changed is True
    assert step.new_hotel is not None and step.new_hotel.poi_id == "H_CHP"

    r_repaired = await optimize_itinerary(
        req,
        [p1],
        svc,
        weather=weather,
        hotels=[hotel_exp, hotel_cheap],
        restaurants=[],
        selected_hotel=step.new_hotel,
        max_repair_rounds=0,
        initial_buckets=step.working_buckets,
        banned_restaurant_ids=set(step.banned_restaurant_ids),
    )
    assert not any(
        v.code == "BUDGET_EXCEEDED" and v.severity == "error"
        for v in r_repaired.itinerary.violations
    )


def test_agent_state_contract_models_and_msgpack_allowlist(tmp_path: Path) -> None:
    discovered = {
        (obj.__module__, obj.__name__)
        for obj in vars(state_mod).values()
        if isinstance(obj, type)
        and issubclass(obj, BaseModel)
        and obj is not BaseModel
        and obj.__module__ == state_mod.__name__
    }
    assert set(AGENT_STATE_MODELS) == discovered
    assert "hitl1_decision" in TripGraphState.__annotations__
    assert "hitl2_decision" in TripGraphState.__annotations__
    assert "hotel_keyword" in TripGraphState.__annotations__

    serde = build_checkpoint_serializer(extra_models=AGENT_STATE_MODELS)
    sample = {
        "hitl1": HITL1ResumeInput(
            action="confirm", destination="杭州", start_date="2026-12-10", days=3
        ),
        "hitl2": HITL2ResumeInput(
            action="confirm",
            selected_poi_ids=["P1"],
            selected_hotel_id="H1",
            dietary_restrictions=["不吃辣"],
        ),
        "route": IntentRouteDecision(route="new_trip"),
        "revise": ReviseScopeDecision(revise_scope="hotels", hotel_keyword="全季酒店"),
    }
    restored = serde.loads_typed(serde.dumps_typed(sample))
    assert isinstance(restored["hitl1"], HITL1ResumeInput)
    assert isinstance(restored["hitl2"], HITL2ResumeInput)
    assert restored["revise"].hotel_keyword == "全季酒店"

    settings = Settings(llm_mode="mock", amap_mode="mock", cache_db_path=str(tmp_path / "dep.db"))
    deps = GraphDependencies(
        settings=settings,
        llm_client=create_llm_client(settings),
        map_service=MapService(settings=settings),
        weather_service=WeatherService(settings=settings),
        search_service=SearchService(settings=settings),
    )
    assert deps.settings is settings
