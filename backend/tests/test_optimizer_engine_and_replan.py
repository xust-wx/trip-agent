from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import trip_agent.optimizer.engine as engine_mod
from trip_agent.core import Settings
from trip_agent.mcp_client import MapService
from trip_agent.optimizer import (
    PACE_CAPACITY_MIN,
    DayContext,
    apply_partial_replan,
    optimize_itinerary,
)
from trip_agent.optimizer.engine import (
    _MatrixBackedRouteProxy,
    _repair_day_closures,
    _repair_missing_must_visit,
    _repair_rainy_outdoor,
    _try_move_or_swap_poi,
)
from trip_agent.schemas import (
    ConstraintViolation,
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
    raw_metadata: dict[str, Any] | None = None,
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
        raw_metadata=raw_metadata or {},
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


@pytest.mark.asyncio
async def test_cross_day_repair_skips_tight_return_day_window(tmp_path: Path) -> None:
    must_museum = _make_poi(
        "M_PALACE",
        "故宫博物院",
        lng=116.397,
        lat=39.918,
        category="museum",
        priority=5,
        open_hhmm="08:30",
        close_hhmm="17:00",
        duration_min=120,
        indoor=True,
        closed_weekdays=[0],
    )
    opt_day2 = _make_poi(
        "OPT_2",
        "景山公园",
        lng=116.397,
        lat=39.925,
        priority=3,
        duration_min=90,
        indoor=False,
    )
    outdoor_rain = _make_poi(
        "OUT_RAIN",
        "天坛公园",
        lng=116.410,
        lat=39.882,
        priority=3,
        duration_min=150,
        indoor=False,
    )
    indoor_ret = _make_poi(
        "IN_RET",
        "首都博物馆",
        lng=116.342,
        lat=39.906,
        category="museum",
        priority=3,
        duration_min=90,
        indoor=True,
    )

    # Day 1 周一，Day 2 周二（12h 空余，90min 负载），Day 3 返程早截断至 10:00（仅 60min span）
    contexts = [
        DayContext(day_index=1, date="2026-12-07", weekday=0, day_end_minute=1260),
        DayContext(day_index=2, date="2026-12-08", weekday=1, day_end_minute=1260),
        DayContext(day_index=3, date="2026-12-09", weekday=2, day_end_minute=600),
    ]
    buckets = [[must_museum], [opt_day2], []]
    closure_err = [
        ConstraintViolation(
            code="CLOSED_ON_WEEKDAY",
            severity="error",
            day_index=1,
            poi_name="故宫博物院",
            message="closed",
        )
    ]
    assert _repair_day_closures(closure_err, buckets, contexts, ["故宫博物院"], 540) is True
    # 绝不能移入空负载但时间窗仅 60min 的返程日 Day 3
    assert must_museum in buckets[1]
    assert buckets[2] == []

    # 同样验证 MUST_VISIT_MISSING 在 Day 3 无可用时间时绝不放进 Day 3
    buckets_missing = [[], [opt_day2], []]
    missing_err = [
        ConstraintViolation(
            code="MUST_VISIT_MISSING",
            severity="error",
            day_index=None,
            poi_name="故宫博物院",
            message="missing",
        )
    ]
    assert (
        _repair_missing_must_visit(
            missing_err, [must_museum, opt_day2], buckets_missing, contexts, ["故宫博物院"], 540
        )
        is True
    )
    assert must_museum in buckets_missing[1]
    assert buckets_missing[2] == []

    # 验证 prefer_indoor_swap 分支同步遵守 dst_ctx.indoor_only 与 day_end_minute
    rain_contexts = [
        DayContext(day_index=1, date="2026-12-07", weekday=0, is_rainy=True, day_end_minute=1260),
        DayContext(day_index=2, date="2026-12-08", weekday=1, day_end_minute=1260),
        DayContext(
            day_index=3,
            date="2026-12-09",
            weekday=2,
            indoor_only=True,
            day_end_minute=630,
        ),
    ]
    rain_buckets = [[outdoor_rain], [opt_day2], [indoor_ret]]
    rain_err = [
        ConstraintViolation(
            code="RAINY_OUTDOOR_CONFLICT",
            severity="error",
            day_index=1,
            poi_name="天坛公园",
            message="rainy",
        )
    ]
    assert _repair_rainy_outdoor(rain_err, rain_buckets, rain_contexts, [], 540) is True
    # 不能把室外景点交换到 indoor_only=True 且短时间窗的 Day 3
    assert outdoor_rain not in rain_buckets[2]
    assert outdoor_rain in rain_buckets[1]

    # 端到端验证：早返程（12:00 走 -> 有效截止 10:30）时周一闭馆必去景点安全排到周二且不缺失
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "tight.db")))
    hotel = _make_poi(
        "H_T",
        "中心酒店",
        lng=116.40,
        lat=39.918,
        category="hotel",
        open_hhmm="00:00",
        close_hhmm="23:59",
        duration_min=30,
        indoor=True,
    )
    req = TripRequest(
        destination="北京",
        days=3,
        start_date="2026-12-07",
        must_visit=["故宫博物院"],
        return_departure_minute=720,
    )
    res = await optimize_itinerary(
        request=req,
        pois=[must_museum, opt_day2, outdoor_rain],
        map_service=svc,
        weather=[],
        hotels=[hotel],
        restaurants=[],
    )
    assert not any(v.severity == "error" for v in res.itinerary.violations)
    assert any(s.poi.poi_id == "M_PALACE" for s in res.itinerary.days[1].stops)


@pytest.mark.asyncio
async def test_partial_replan_combo_hotel_meal_and_pace_override_relaxed(
    tmp_path: Path,
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "combo.db")))
    must_p = _make_poi(
        "P_MUST",
        "核心故宫",
        lng=116.397,
        lat=39.918,
        priority=5,
        duration_min=120,
        indoor=True,
    )
    p2 = _make_poi("P_OPT2", "景点二", lng=116.401, lat=39.920, priority=4, duration_min=120)
    p3 = _make_poi("P_OPT3", "景点三", lng=116.403, lat=39.922, priority=3, duration_min=120)
    p4 = _make_poi("P_OPT4", "景点四", lng=116.405, lat=39.924, priority=2, duration_min=120)
    p5 = _make_poi("P_OPT5", "景点五", lng=116.407, lat=39.926, priority=1, duration_min=120)

    h1 = _make_poi(
        "H1",
        "初始酒店",
        lng=116.398,
        lat=39.919,
        category="hotel",
        open_hhmm="00:00",
        close_hhmm="23:59",
        duration_min=30,
        indoor=True,
    )
    h2 = _make_poi(
        "H2",
        "新换精品酒店",
        lng=116.404,
        lat=39.921,
        category="hotel",
        open_hhmm="00:00",
        close_hhmm="23:59",
        duration_min=30,
        indoor=True,
    )
    f_plain = _make_poi(
        "F_PLAIN",
        "家常面馆",
        lng=116.3985,
        lat=39.9195,
        category="food",
        open_hhmm="10:00",
        close_hhmm="22:00",
        duration_min=45,
        indoor=True,
        raw_metadata={"type": "餐饮服务;小吃快餐"},
    )
    f_hotpot = _make_poi(
        "F_HOTPOT",
        "老北京铜锅火锅",
        lng=116.400,
        lat=39.920,
        category="food",
        open_hhmm="10:00",
        close_hhmm="22:00",
        duration_min=45,
        indoor=True,
        raw_metadata={"type": "餐饮服务;火锅"},
    )

    req = TripRequest(
        destination="北京",
        days=2,
        start_date="2026-12-08",
        pace="intensive",
        must_visit=["核心故宫"],
    )
    base = await optimize_itinerary(
        request=req,
        pois=[must_p, p2, p3, p4, p5],
        map_service=svc,
        weather=[],
        hotels=[h1, h2],
        restaurants=[f_plain, f_hotpot],
        selected_hotel=h1,
    )
    base_max_load = max(
        sum(s.poi.suggested_duration_min for s in d.stops if s.meal_slot is None)
        for d in base.itinerary.days
    )
    assert base_max_load > PACE_CAPACITY_MIN["relaxed"]

    # 1. 组合补丁：replace_hotel + meal_preference_override（无 target_days）不能被快路径跳过
    combo_res = await apply_partial_replan(
        base.itinerary,
        EditPatch(replace_hotel=h2.name, meal_preference_override="火锅"),
        map_service=svc,
        candidate_hotels=[h1, h2],
        candidate_restaurants=[f_plain, f_hotpot],
    )
    assert combo_res.itinerary.hotel_anchor is not None
    assert combo_res.itinerary.hotel_anchor.poi_id == "H2"
    meal_ids = {s.poi.poi_id for d in combo_res.itinerary.days for s in d.stops if s.meal_slot}
    assert "F_HOTPOT" in meal_ids

    # 2. pace_override="relaxed" -> 缩减每日负荷至 <= 330min，且绝不删除 must_visit
    relaxed_res = await apply_partial_replan(
        base.itinerary,
        EditPatch(pace_override="relaxed"),
        map_service=svc,
        candidate_hotels=[h1, h2],
        candidate_restaurants=[f_plain, f_hotpot],
    )
    assert relaxed_res.itinerary.request.pace == "relaxed"
    for d in relaxed_res.itinerary.days:
        day_scenic_dur = sum(s.poi.suggested_duration_min for s in d.stops if s.meal_slot is None)
        assert day_scenic_dur <= PACE_CAPACITY_MIN["relaxed"]
    relaxed_ids = {s.poi.poi_id for d in relaxed_res.itinerary.days for s in d.stops}
    assert "P_MUST" in relaxed_ids


@pytest.mark.asyncio
async def test_metrics_transit_saved_percent_and_attraction_transit_min(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "met.db")))
    scenics = await svc.search_category_pois("北京", "scenic", limit=8)
    hotels = await svc.search_category_pois("北京", "hotel", limit=3)
    foods = await svc.search_category_pois("北京", "food", limit=4)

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
    assert res.attraction_transit_min > 0
    assert res.attraction_transit_min <= res.itinerary.metrics.total_transit_min

    recall_base = next(
        b for b in res.itinerary.metrics.baselines if b.baseline_name == "recall_order"
    )
    assert res.itinerary.metrics.baseline_transit_min == recall_base.total_transit_min
    expected_saved = round(
        (
            (recall_base.total_transit_min - res.attraction_transit_min)
            / recall_base.total_transit_min
        )
        * 100.0,
        2,
    )
    assert res.itinerary.metrics.transit_saved_percent == expected_saved
    assert res.itinerary.metrics.transit_saved_percent > 0.0

    # 纯换酒店局部重规划也保持同一 core-chain 统计口径
    assert res.itinerary.hotel_anchor is not None
    alt_hotel = next(h for h in hotels if h.poi_id != res.itinerary.hotel_anchor.poi_id)
    swapped = await apply_partial_replan(
        res.itinerary,
        EditPatch(replace_hotel=alt_hotel.name),
        map_service=svc,
        candidate_hotels=hotels,
    )
    assert swapped.attraction_transit_min > 0
    assert swapped.attraction_transit_min <= swapped.itinerary.metrics.total_transit_min
    swap_recall = next(
        b for b in swapped.itinerary.metrics.baselines if b.baseline_name == "recall_order"
    )
    assert swapped.itinerary.metrics.transit_saved_percent == round(
        (
            (swap_recall.total_transit_min - swapped.attraction_transit_min)
            / swap_recall.total_transit_min
        )
        * 100.0,
        2,
    )


@pytest.mark.asyncio
async def test_optimize_itinerary_baselines_score_only_scheduled_attractions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "base_drop.db"))
    )
    hotel = _make_poi(
        "H1", "中心酒店", category="hotel", lng=116.40, lat=39.91, cost=300.0, duration_min=30
    )
    near_poi = _make_poi(
        "P_NEAR",
        "近处必游景点",
        lng=116.405,
        lat=39.912,
        priority=5,
        duration_min=60,
        open_hhmm="08:00",
        close_hhmm="18:00",
    )
    far_poi = _make_poi(
        "P_FAR",
        "远处超窗可选景点",
        lng=116.70,
        lat=40.18,
        priority=1,
        duration_min=180,
        open_hhmm="08:00",
        close_hhmm="18:00",
    )

    captured_baseline_poi_ids: list[list[str]] = []
    orig_compute_baselines = engine_mod.compute_baselines

    def _spy_compute_baselines(*args: Any, **kwargs: Any) -> Any:
        pois_arg = kwargs["pois"] if "pois" in kwargs else args[1]
        captured_baseline_poi_ids.append([p.poi_id for p in pois_arg])
        return orig_compute_baselines(*args, **kwargs)

    monkeypatch.setattr(engine_mod, "compute_baselines", _spy_compute_baselines)

    req = TripRequest(
        destination="北京",
        days=1,
        start_date="2026-12-07",
        day_start_minute=540,
        day_end_minute=1080,
        return_departure_minute=780,  # 13:00 return -> 11:30 effective cutoff
        must_visit=["近处必游景点"],
        pace="balanced",
    )
    weather = [WeatherDay(date="2026-12-07", day_weather="晴", is_rainy=False)]
    res = await optimize_itinerary(
        request=req,
        pois=[near_poi, far_poi],
        map_service=svc,
        weather=weather,
        hotels=[hotel],
        restaurants=[],
        selected_hotel=hotel,
    )

    kept_scenic_ids = [
        s.poi.poi_id
        for d in res.itinerary.days
        for s in d.stops
        if s.meal_slot is None and s.poi.category != "food"
    ]
    assert kept_scenic_ids == ["P_NEAR"]
    assert res.itinerary.metrics.grounded_count == 2
    assert captured_baseline_poi_ids == [["P_NEAR"]]

    recall_b = next(b for b in res.itinerary.metrics.baselines if b.baseline_name == "recall_order")
    greedy_b = next(
        b for b in res.itinerary.metrics.baselines if b.baseline_name == "greedy_nearest_neighbor"
    )
    assert recall_b.total_transit_min == res.attraction_transit_min
    assert greedy_b.total_transit_min == res.attraction_transit_min
    assert recall_b.avg_transit_per_stop_min == float(recall_b.total_transit_min)
    assert res.itinerary.metrics.transit_saved_percent == 0.0


@pytest.mark.asyncio
async def test_indoor_replan_enriches_when_pool_indoor_closed_on_weekday(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "ind_enrich.db"))
    )
    hotel = _make_poi("H1", "中心酒店", category="hotel", lng=116.40, lat=39.91, cost=300.0)
    outdoor_opt = _make_poi(
        "P_OUT", "室外公园", lng=116.41, lat=39.91, indoor=False, priority=3, duration_min=90
    )
    closed_indoor = _make_poi(
        "P_IN_CLOSED",
        "周一闭馆室内博物馆",
        lng=116.42,
        lat=39.91,
        indoor=True,
        closed_weekdays=[0],
        priority=4,
        duration_min=90,
    )
    open_indoor = _make_poi(
        "P_IN_OPEN",
        "周一正常开放室内美术馆",
        lng=116.43,
        lat=39.92,
        indoor=True,
        closed_weekdays=[],
        priority=4,
        duration_min=90,
    )
    food = _make_poi(
        "F1", "测试餐厅", category="food", lng=116.41, lat=39.915, cost=80.0, duration_min=45
    )

    # 2026-12-07 is Monday (weekday == 0)
    req = TripRequest(destination="北京", days=1, start_date="2026-12-07", pace="balanced")
    weather = [WeatherDay(date="2026-12-07", day_weather="晴", is_rainy=False)]
    base = await optimize_itinerary(
        request=req,
        pois=[outdoor_opt],
        map_service=svc,
        weather=weather,
        hotels=[hotel],
        restaurants=[food],
        selected_hotel=hotel,
    )

    search_calls: list[tuple[str, str, int]] = []

    async def _spy_search_category_pois(
        city: str, category: str = "scenic", limit: int = 12
    ) -> list[GroundedPOI]:
        search_calls.append((city, category, limit))
        return [open_indoor]

    monkeypatch.setattr(svc, "search_category_pois", _spy_search_category_pois)

    edited = await apply_partial_replan(
        base.itinerary,
        EditPatch(indoor_only_days=[1]),
        map_service=svc,
        candidate_pois=[closed_indoor],
        candidate_hotels=[hotel],
        candidate_restaurants=[food],
    )

    assert len(search_calls) >= 1
    day1_scenic = [s.poi for s in edited.itinerary.days[0].stops if s.meal_slot is None]
    assert [p.poi_id for p in day1_scenic] == ["P_IN_OPEN"]
    assert all(p.indoor and 0 not in p.closed_weekdays for p in day1_scenic)


@pytest.mark.asyncio
async def test_indoor_replan_enriches_when_eligible_indoor_fewer_than_outdoor_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "ind_cnt.db"))
    )
    hotel = _make_poi("H1", "中心酒店", category="hotel", lng=116.40, lat=39.91, cost=300.0)
    out1 = _make_poi("P_OUT1", "室外公园A", lng=116.41, lat=39.91, indoor=False, duration_min=60)
    out2 = _make_poi("P_OUT2", "室外公园B", lng=116.415, lat=39.915, indoor=False, duration_min=60)
    in1 = _make_poi("P_IN1", "已有开放室内馆1", lng=116.42, lat=39.91, indoor=True, duration_min=60)
    in2 = _make_poi("P_IN2", "补充开放室内馆2", lng=116.43, lat=39.92, indoor=True, duration_min=60)
    food = _make_poi(
        "F1", "测试餐厅", category="food", lng=116.41, lat=39.915, cost=80.0, duration_min=45
    )

    req = TripRequest(destination="北京", days=1, start_date="2026-12-07", pace="balanced")
    weather = [WeatherDay(date="2026-12-07", day_weather="晴", is_rainy=False)]
    base = await optimize_itinerary(
        request=req,
        pois=[out1, out2],
        map_service=svc,
        weather=weather,
        hotels=[hotel],
        restaurants=[food],
        selected_hotel=hotel,
    )

    search_calls: list[tuple[str, str, int]] = []

    async def _spy_search_category_pois(
        city: str, category: str = "scenic", limit: int = 12
    ) -> list[GroundedPOI]:
        search_calls.append((city, category, limit))
        return [in2]

    monkeypatch.setattr(svc, "search_category_pois", _spy_search_category_pois)

    edited = await apply_partial_replan(
        base.itinerary,
        EditPatch(indoor_only_days=[1]),
        map_service=svc,
        candidate_pois=[in1],
        candidate_hotels=[hotel],
        candidate_restaurants=[food],
    )

    assert len(search_calls) >= 1
    day1_scenic_ids = {s.poi.poi_id for s in edited.itinerary.days[0].stops if s.meal_slot is None}
    assert day1_scenic_ids == {"P_IN1", "P_IN2"}


def test_try_move_or_swap_poi_rejects_overtime_indoor_swap_back() -> None:
    p_out = _make_poi("P_OUT", "户外短景", indoor=False, duration_min=60)
    p_in_src = _make_poi("P_IN_SRC", "室内常景", indoor=True, duration_min=90)
    p_in_long = _make_poi("P_IN_LONG", "室内超长展馆", indoor=True, duration_min=120)

    buckets = [[p_out, p_in_src], [p_in_long]]
    day_contexts = [
        DayContext(
            day_index=1,
            date="2026-12-07",
            weekday=0,
            is_rainy=True,
            indoor_only=False,
            day_end_minute=720,  # avail = 180 min from 09:00 (540)
        ),
        DayContext(
            day_index=2,
            date="2026-12-08",
            weekday=1,
            is_rainy=False,
            indoor_only=False,
            day_end_minute=720,  # avail = 180 min
        ),
    ]

    moved = _try_move_or_swap_poi(
        p_out,
        src_idx=0,
        buckets=buckets,
        day_contexts=day_contexts,
        must_tokens=[],
        day_start_minute=540,
        require_non_rainy=True,
        prefer_indoor_swap=True,
    )
    assert moved is True
    assert p_in_long not in buckets[0]
    assert sum(p.suggested_duration_min for p in buckets[0]) <= 180
    assert sum(p.suggested_duration_min for p in buckets[1]) <= 180


@pytest.mark.asyncio
async def test_matrix_backed_route_proxy_clears_memo_on_update_matrix(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "proxy.db")))
    p1 = _make_poi("A", "点A", lng=116.40, lat=39.91)
    p2 = _make_poi("B", "点B", lng=116.45, lat=39.95)
    proxy = _MatrixBackedRouteProxy(
        map_service=svc,
        core_pois=[p1, p2],
        dist_matrix=[[0, 1000], [1000, 0]],
        dur_matrix=[[0, 15], [15, 0]],
        index_map={"A": 0, "B": 1},
        leg_source="amap_mcp",
        matrix_is_estimated=False,
    )

    leg_before = await proxy.get_route(p1.location, p2.location, "driving", "北京")
    assert leg_before.duration_min == 15

    proxy.update_matrix(
        core_pois=[p1, p2],
        dist_matrix=[[0, 9000], [9000, 0]],
        dur_matrix=[[0, 42], [42, 0]],
        index_map={"A": 0, "B": 1},
        leg_source="amap_mcp",
        matrix_is_estimated=False,
    )
    leg_after = await proxy.get_route(p1.location, p2.location, "driving", "北京")
    assert leg_after.duration_min == 42
    assert leg_after.distance_m == 9000
