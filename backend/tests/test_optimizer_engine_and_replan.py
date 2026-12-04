from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from trip_agent.core import Settings
from trip_agent.mcp_client import MapService
from trip_agent.optimizer import apply_partial_replan, optimize_itinerary
from trip_agent.schemas import (
    EditPatch,
    GeoPoint,
    GroundedPOI,
    TimeWindow,
    TripRequest,
    WeatherDay,
)


def _make_poi(
    poi_id: str,
    name: str,
    *,
    city: str = "北京",
    lng: float = 116.40,
    lat: float = 39.91,
    category: str = "scenic",
    cost: float = 0.0,
    price_confidence: str = "high",
    priority: int = 3,
    rating: float = 4.6,
    open_hhmm: str = "08:30",
    close_hhmm: str = "18:00",
    duration_min: int = 90,
    indoor: bool = False,
    closed_weekdays: list[int] | None = None,
) -> GroundedPOI:
    return GroundedPOI(
        poi_id=poi_id,
        name=name,
        city=city,
        location=GeoPoint(lng=lng, lat=lat),
        category=category,  # type: ignore[arg-type]
        rating=rating,
        open_window=TimeWindow.from_hhmm(open_hhmm, close_hhmm),
        closed_weekdays=closed_weekdays or [],
        suggested_duration_min=duration_min,
        estimated_cost_cny=cost,
        price_source="amap_verified" if price_confidence == "high" else "default_heuristic",
        price_confidence=price_confidence,  # type: ignore[arg-type]
        priority=priority,
        indoor=indoor,
        source="mock",
    )


@pytest.mark.asyncio
async def test_optimize_itinerary_end_to_end_with_baselines_and_repair_cap(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "eng.db")))
    scenics = await svc.search_category_pois("北京", "scenic", limit=8)
    hotels = await svc.search_category_pois("北京", "hotel", limit=3)
    foods = await svc.search_category_pois("北京", "food", limit=4)

    # 2026-12-07 周一开始玩 3 天，含周一闭馆故宫/国博 + 周二雨天
    req = TripRequest(
        destination="北京",
        days=3,
        start_date="2026-12-07",
        must_visit=["故宫博物院", "颐和园"],
        pace="balanced",
    )
    weather = [
        WeatherDay(date="2026-12-07", day_weather="晴", is_rainy=False),
        WeatherDay(date="2026-12-08", day_weather="大雨", is_rainy=True),
        WeatherDay(date="2026-12-09", day_weather="晴", is_rainy=False),
    ]
    res = await optimize_itinerary(
        request=req,
        pois=scenics,
        map_service=svc,
        weather=weather,
        hotels=hotels,
        restaurants=foods,
    )
    assert res.elapsed_ms < 500.0
    assert res.repair_rounds <= 2
    assert res.itinerary.hotel_anchor is not None
    assert len(res.itinerary.days) == 3
    assert res.itinerary.metrics.itinerary_grounded_rate == 1.0
    assert len(res.itinerary.metrics.baselines) == 2
    assert {b.baseline_name for b in res.itinerary.metrics.baselines} == {
        "greedy_nearest_neighbor",
        "recall_order",
    }
    assert res.itinerary.metrics.baseline_transit_min is not None
    assert res.itinerary.metrics.transit_saved_percent is not None
    # 周一（Day 1）不得出现故宫博物院
    assert all(s.poi.name != "故宫博物院" for s in res.itinerary.days[0].stops)
    # 必去景点均被排入
    all_names = {s.poi.name for d in res.itinerary.days for s in d.stops}
    assert "故宫博物院" in all_names and "颐和园" in all_names

    # 不可解硬冲突（只玩周一 1 天却必去故宫）必须在 <=2 轮内诚实放行并报告违约，不静默删除
    impossible_req = TripRequest(
        destination="北京", days=1, start_date="2026-12-07", must_visit=["故宫博物院"]
    )
    imp_res = await optimize_itinerary(
        request=impossible_req,
        pois=[p for p in scenics if p.name == "故宫博物院"],
        map_service=svc,
        hotels=hotels,
        restaurants=foods,
    )
    assert imp_res.repair_rounds <= 2
    assert any(v.code == "CLOSED_ON_WEEKDAY" for v in imp_res.itinerary.violations)
    assert any(s.poi.name == "故宫博物院" for s in imp_res.itinerary.days[0].stops)


@pytest.mark.asyncio
async def test_partial_replan_freezes_untouched_days_and_preserves_order_on_hotel_swap(
    tmp_path: Path,
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "rep.db")))
    scenics = await svc.search_category_pois("杭州", "scenic", limit=7)
    hotels = await svc.search_category_pois("杭州", "hotel", limit=3)
    foods = await svc.search_category_pois("杭州", "food", limit=4)
    req = TripRequest(destination="杭州", days=3, start_date="2026-12-08", pace="balanced")

    base = await optimize_itinerary(
        request=req, pois=scenics, map_service=svc, hotels=hotels, restaurants=foods
    )
    orig_day1 = base.itinerary.days[0].model_dump()
    orig_day3 = base.itinerary.days[2].model_dump()

    # 1. 仅修改第 2 天（删掉第 2 天第一个非餐饮景点）-> 第 1、3 天必须原样冻结
    day2_scenic = next(s for s in base.itinerary.days[1].stops if s.meal_slot is None)
    patched = await apply_partial_replan(
        base.itinerary,
        EditPatch(target_days=[2], remove_poi_ids=[day2_scenic.poi.poi_id]),
        map_service=svc,
        candidate_pois=scenics,
        candidate_hotels=hotels,
        candidate_restaurants=foods,
    )
    assert patched.itinerary.days[0].model_dump() == orig_day1
    assert patched.itinerary.days[2].model_dump() == orig_day3
    assert all(s.poi.poi_id != day2_scenic.poi.poi_id for s in patched.itinerary.days[1].stops)

    # 2. 更换锚定酒店 -> 各天核心景点集合与顺序保持 100% 不变
    assert base.itinerary.hotel_anchor is not None
    alt_hotel = next(h for h in hotels if h.poi_id != base.itinerary.hotel_anchor.poi_id)
    orig_orders = [[s.poi.poi_id for s in d.stops] for d in base.itinerary.days]
    swapped = await apply_partial_replan(
        base.itinerary,
        EditPatch(replace_hotel=alt_hotel.name),
        map_service=svc,
        candidate_hotels=hotels,
    )
    assert swapped.itinerary.hotel_anchor is not None
    assert swapped.itinerary.hotel_anchor.poi_id == alt_hotel.poi_id
    assert [[s.poi.poi_id for s in d.stops] for d in swapped.itinerary.days] == orig_orders
    for day in swapped.itinerary.days:
        if day.stops and day.stops[0].transit_from_prev is not None:
            assert day.stops[0].transit_from_prev.from_poi_id == alt_hotel.poi_id


@pytest.mark.asyncio
async def test_return_day_hub_cutoff_respects_90min_buffer(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "ret.db")))
    scenics = await svc.search_category_pois("北京", "scenic", limit=4)
    hotels = await svc.search_category_pois("北京", "hotel", limit=2)
    foods = await svc.search_category_pois("北京", "food", limit=3)

    # 返程 16:00 (960 min) - 90 min = 14:30 (870 min) 有效截止
    req = TripRequest(
        destination="北京",
        days=2,
        start_date="2026-12-08",
        must_visit=["天坛公园"],
        return_departure_minute=960,
        return_hub="北京南站",
    )
    hub_poi = _make_poi(
        "MOCK_BJ_HUB",
        "北京南站",
        lng=116.378963,
        lat=39.865028,
        category="other",
        open_hhmm="00:00",
        close_hhmm="23:59",
        duration_min=20,
    )
    res = await optimize_itinerary(
        request=req,
        pois=scenics,
        map_service=svc,
        hotels=hotels,
        restaurants=foods,
        return_hub_poi=hub_poi,
    )
    last_day = res.itinerary.days[-1]
    assert not any(v.code == "DAY_OVERTIME" and v.day_index == 2 for v in res.itinerary.violations)
    if last_day.stops:
        last_stop = last_day.stops[-1]
        leg_to_hub = await svc.get_route(
            last_stop.poi.location, hub_poi.location, req.transport_mode, req.destination
        )
        assert last_stop.departure_minute + leg_to_hub.duration_min <= 870


@pytest.mark.asyncio
async def test_budget_local_repair_downgrades_hotel_and_preserves_must_visit(
    tmp_path: Path,
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "bdg.db")))
    must_poi = _make_poi(
        "P_MUST",
        "故宫博物院",
        lng=116.397,
        lat=39.918,
        category="museum",
        cost=60.0,
        price_confidence="high",
        priority=5,
        open_hhmm="08:30",
        close_hhmm="17:00",
        duration_min=120,
        indoor=True,
        closed_weekdays=[0],
    )
    opt_expensive = _make_poi(
        "P_OPT_EXP",
        "高价演出",
        lng=116.410,
        lat=39.915,
        category="scenic",
        cost=500.0,
        price_confidence="high",
        priority=2,
        duration_min=90,
    )
    opt_cheap = _make_poi(
        "P_OPT_FREE",
        "景山公园",
        lng=116.397,
        lat=39.925,
        category="scenic",
        cost=10.0,
        price_confidence="high",
        priority=4,
        duration_min=90,
    )
    # 昂贵酒店紧邻重心且评分极高，初始一定被选中；便宜酒店成本低
    lux_hotel = _make_poi(
        "H_LUX",
        "奢华五星酒店",
        lng=116.398,
        lat=39.918,
        category="hotel",
        cost=1200.0,
        price_confidence="high",
        rating=5.0,
        open_hhmm="00:00",
        close_hhmm="23:59",
        duration_min=30,
        indoor=True,
    )
    eco_hotel = _make_poi(
        "H_ECO",
        "经济快捷酒店",
        lng=116.405,
        lat=39.920,
        category="hotel",
        cost=200.0,
        price_confidence="high",
        rating=4.5,
        open_hhmm="00:00",
        close_hhmm="23:59",
        duration_min=30,
        indoor=True,
    )
    cheap_food = _make_poi(
        "F_CHEAP",
        "平价简餐",
        lng=116.400,
        lat=39.919,
        category="food",
        cost=30.0,
        price_confidence="high",
        open_hhmm="10:00",
        close_hhmm="22:00",
        duration_min=45,
        indoor=True,
    )

    # 2 天（1 晚），预算 500：选 lux_hotel (1200) 会超支，降级 eco_hotel (200) + 删高价可选可过
    req = TripRequest(
        destination="北京",
        days=2,
        start_date="2026-12-08",
        budget_cny=500.0,
        must_visit=["故宫博物院"],
    )
    res = await optimize_itinerary(
        request=req,
        pois=[must_poi, opt_expensive, opt_cheap],
        map_service=svc,
        weather=[],
        hotels=[lux_hotel, eco_hotel],
        restaurants=[cheap_food],
        selected_hotel=lux_hotel,
    )
    assert 1 <= res.repair_rounds <= 2
    assert res.itinerary.hotel_anchor is not None
    assert res.itinerary.hotel_anchor.poi_id == "H_ECO"
    scheduled_ids = {s.poi.poi_id for d in res.itinerary.days for s in d.stops}
    assert "P_MUST" in scheduled_ids
    assert not any(
        v.code == "BUDGET_EXCEEDED" and v.severity == "error" for v in res.itinerary.violations
    )


@pytest.mark.asyncio
async def test_low_confidence_budget_warns_without_dropping_pois(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "lowb.db")))
    p1 = _make_poi(
        "LOW_1",
        "低置信景点A",
        lng=116.397,
        lat=39.918,
        cost=800.0,
        price_confidence="low",
        duration_min=90,
    )
    p2 = _make_poi(
        "LOW_2",
        "低置信景点B",
        lng=116.405,
        lat=39.922,
        cost=500.0,
        price_confidence="low",
        duration_min=90,
    )
    hotel = _make_poi(
        "H_LOW",
        "低置信酒店",
        lng=116.40,
        lat=39.92,
        category="hotel",
        cost=400.0,
        price_confidence="low",
        open_hhmm="00:00",
        close_hhmm="23:59",
        duration_min=30,
        indoor=True,
    )
    req = TripRequest(destination="北京", days=2, start_date="2026-12-08", budget_cny=500.0)
    res = await optimize_itinerary(
        request=req,
        pois=[p1, p2],
        map_service=svc,
        weather=[],
        hotels=[hotel],
        restaurants=[],
    )
    assert res.repair_rounds == 0
    budget_v = [v for v in res.itinerary.violations if v.code == "BUDGET_EXCEEDED"]
    assert len(budget_v) == 1 and budget_v[0].severity == "warning"
    scheduled_ids = {s.poi.poi_id for d in res.itinerary.days for s in d.stops}
    assert {"LOW_1", "LOW_2"}.issubset(scheduled_ids)


@pytest.mark.asyncio
async def test_matrix_quota_isolation_excludes_restaurants_and_handles_empty_pois(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "iso.db")))
    scenics = await svc.search_category_pois("北京", "scenic", limit=4)
    hotels = await svc.search_category_pois("北京", "hotel", limit=2)
    foods = await svc.search_category_pois("北京", "food", limit=4)
    food_ids = {f.poi_id for f in foods}

    captured_matrix_calls: list[list[str]] = []
    orig_build = svc.build_travel_matrix_detailed

    async def _spy_build(pois: list[GroundedPOI], mode: Any) -> Any:
        captured_matrix_calls.append([p.poi_id for p in pois])
        return await orig_build(pois, mode)

    monkeypatch.setattr(svc, "build_travel_matrix_detailed", _spy_build)

    req = TripRequest(destination="北京", days=2, start_date="2026-12-08")
    res = await optimize_itinerary(
        request=req, pois=scenics, map_service=svc, weather=[], hotels=hotels, restaurants=foods
    )
    assert captured_matrix_calls, "Expected build_travel_matrix_detailed to be called"
    for call_ids in captured_matrix_calls:
        assert not (set(call_ids) & food_ids), "Restaurants must never enter N×N matrix"
    assert res.itinerary.metrics.itinerary_grounded_rate == 1.0

    # 空 POI 列表兜底处理
    empty_res = await optimize_itinerary(
        request=req, pois=[], map_service=svc, weather=[], hotels=hotels, restaurants=foods
    )
    assert len(empty_res.itinerary.days) == 2
    assert all(len(d.stops) == 0 for d in empty_res.itinerary.days)
    assert empty_res.itinerary.metrics.itinerary_grounded_rate == 1.0


@pytest.mark.asyncio
async def test_partial_replan_add_pois_and_indoor_only_days(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "ind.db")))
    out1 = _make_poi("OUT1", "室外景点1", lng=116.39, lat=39.91, indoor=False, duration_min=90)
    out2 = _make_poi("OUT2", "室外景点2", lng=116.40, lat=39.92, indoor=False, duration_min=90)
    out3 = _make_poi("OUT3", "室外景点3", lng=116.41, lat=39.93, indoor=False, duration_min=90)
    in1 = _make_poi(
        "IN1",
        "室内美术馆",
        lng=116.40,
        lat=39.91,
        category="museum",
        indoor=True,
        duration_min=90,
        closed_weekdays=[],
    )
    add_target = _make_poi(
        "ADD1",
        "新增室内展馆",
        lng=116.395,
        lat=39.915,
        category="museum",
        indoor=True,
        duration_min=60,
        closed_weekdays=[],
    )
    hotel = _make_poi(
        "H1",
        "中心酒店",
        lng=116.40,
        lat=39.915,
        category="hotel",
        open_hhmm="00:00",
        close_hhmm="23:59",
        duration_min=30,
        indoor=True,
    )
    food = _make_poi(
        "F1",
        "周边餐厅",
        lng=116.402,
        lat=39.916,
        category="food",
        open_hhmm="10:00",
        close_hhmm="22:00",
        duration_min=45,
        indoor=True,
    )
    req = TripRequest(destination="北京", days=3, start_date="2026-12-08")
    base = await optimize_itinerary(
        request=req,
        pois=[out1, out2, out3],
        map_service=svc,
        weather=[],
        hotels=[hotel],
        restaurants=[food],
    )
    orig_day2 = base.itinerary.days[1].model_dump()
    orig_day3 = base.itinerary.days[2].model_dump()

    # 1. 第 1 天加点 -> 第 2、3 天冻结，第 1 天包含新增点
    added_res = await apply_partial_replan(
        base.itinerary,
        EditPatch(target_days=[1], add_pois=["新增室内展馆"]),
        map_service=svc,
        candidate_pois=[out1, out2, out3, in1, add_target],
        candidate_hotels=[hotel],
        candidate_restaurants=[food],
    )
    assert added_res.itinerary.days[1].model_dump() == orig_day2
    assert added_res.itinerary.days[2].model_dump() == orig_day3
    assert any(s.poi.poi_id == "ADD1" for s in added_res.itinerary.days[0].stops)

    # 2. 第 2 天 indoor_only_days=[2] -> 第 1、3 天冻结，第 2 天应转为室内行程
    orig_day1 = base.itinerary.days[0].model_dump()
    indoor_res = await apply_partial_replan(
        base.itinerary,
        EditPatch(target_days=[2], indoor_only_days=[2]),
        map_service=svc,
        candidate_pois=[out1, out2, out3, in1, add_target],
        candidate_hotels=[hotel],
        candidate_restaurants=[food],
    )
    assert indoor_res.itinerary.days[0].model_dump() == orig_day1
    assert indoor_res.itinerary.days[2].model_dump() == orig_day3
    day2_non_meals = [s for s in indoor_res.itinerary.days[1].stops if s.meal_slot is None]
    assert day2_non_meals
    assert all(s.poi.indoor for s in day2_non_meals)
