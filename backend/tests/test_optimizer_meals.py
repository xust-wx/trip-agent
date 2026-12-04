from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from trip_agent.core import Settings
from trip_agent.mcp_client import MapService
from trip_agent.optimizer.meals import (
    DINNER_WINDOW,
    LUNCH_WINDOW,
    filter_restaurants_by_dietary,
    insert_meals_into_day,
)
from trip_agent.schemas import GeoPoint, GroundedPOI, ScheduledStop, TimeWindow


def _poi(
    pid: str,
    name: str,
    lng: float,
    lat: float,
    *,
    category: str = "scenic",
    open_s: str = "08:30",
    close_s: str = "21:30",
    dur: int = 120,
    priority: int = 3,
    raw_metadata: dict | None = None,
) -> GroundedPOI:
    return GroundedPOI(
        poi_id=pid,
        name=name,
        city="北京",
        location=GeoPoint(lng=lng, lat=lat),
        category=category,  # type: ignore[arg-type]
        open_window=TimeWindow.from_hhmm(open_s, close_s),
        suggested_duration_min=dur,
        priority=priority,
        raw_metadata=raw_metadata or {},
    )


def test_dietary_filter_excludes_spicy_and_prioritizes_preference() -> None:
    spicy = GroundedPOI(
        poi_id="F1",
        name="蜀九香火锅",
        city="成都",
        location=GeoPoint(lng=104.04, lat=30.65),
        category="food",
        raw_metadata={"type": "餐饮服务;中餐厅;川味火锅"},
    )
    mild = GroundedPOI(
        poi_id="F2",
        name="洞子口凉粉",
        city="成都",
        location=GeoPoint(lng=104.07, lat=30.67),
        category="food",
        raw_metadata={"type": "餐饮服务;小吃快餐"},
    )
    filtered = filter_restaurants_by_dietary([spicy, mild], dietary_restrictions=["不吃辣"])
    assert [r.poi_id for r in filtered] == ["F2"]

    pref = filter_restaurants_by_dietary(
        [mild, spicy], dietary_restrictions=[], meal_preference="火锅"
    )
    assert pref[0].poi_id == "F1"


def test_dietary_filter_handles_vegetarian_pork_and_seafood_restrictions() -> None:
    pork_bun = _poi(
        "R_PORK",
        "子午路张记肉夹馍",
        108.95,
        34.22,
        category="food",
        raw_metadata={"type": "餐饮服务;小吃快餐;陕西小吃"},
    )
    seafood = _poi(
        "R_SEA",
        "滨海海鲜酒楼",
        118.10,
        24.45,
        category="food",
        raw_metadata={"type": "餐饮服务;海鲜餐厅"},
    )
    veg = _poi(
        "R_VEG",
        "功德林素食馆",
        121.47,
        31.23,
        category="food",
        raw_metadata={"type": "餐饮服务;素食餐厅"},
    )
    assert [
        r.poi_id for r in filter_restaurants_by_dietary([pork_bun, seafood, veg], ["素食"])
    ] == ["R_VEG"]
    assert [
        r.poi_id for r in filter_restaurants_by_dietary([pork_bun, seafood, veg], ["海鲜过敏"])
    ] == ["R_PORK", "R_VEG"]
    assert [
        r.poi_id for r in filter_restaurants_by_dietary([pork_bun, seafood, veg], ["不吃猪肉"])
    ] == ["R_SEA", "R_VEG"]


@pytest.mark.asyncio
async def test_meal_insertion_rechecks_afternoon_museum_close_window(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "meal.db")))
    foods = await svc.search_category_pois("北京", category="food", limit=5)

    # 上午 09:00-11:30 逛完故宫，下午 12:30-16:30 逛国家博物馆（17:00 闭馆）
    # 插入 60 分钟午餐 + 路途后非常紧凑，必须保证国家博物馆离开时间 <= 17:00 (1020)
    morning_poi = GroundedPOI(
        poi_id="MOCK_BJ_001",
        name="故宫博物院",
        city="北京",
        location=GeoPoint(lng=116.397026, lat=39.918058),
        category="museum",
        open_window=TimeWindow.from_hhmm("08:30", "17:00"),
        suggested_duration_min=150,
        priority=5,
    )
    afternoon_museum = GroundedPOI(
        poi_id="MOCK_BJ_004",
        name="中国国家博物馆",
        city="北京",
        location=GeoPoint(lng=116.401394, lat=39.905212),
        category="museum",
        open_window=TimeWindow.from_hhmm("09:00", "17:00"),
        suggested_duration_min=240,
        priority=4,
    )
    skeleton = [
        ScheduledStop(poi=morning_poi, arrival_minute=540, departure_minute=690),
        ScheduledStop(poi=afternoon_museum, arrival_minute=720, departure_minute=960),
    ]
    used: set[str] = set()
    updated, _, _, _ = await insert_meals_into_day(
        day_stops=skeleton,
        candidate_restaurants=foods,
        used_restaurant_ids=used,
        map_service=svc,
        mode="transit",
        city="北京",
        day_start_minute=540,
        day_end_minute=1260,
        start_anchor=None,
        end_anchor=None,
    )
    lunch_stops = [s for s in updated if s.meal_slot == "lunch"]
    assert len(lunch_stops) == 1
    museum_stop = next(s for s in updated if s.poi.poi_id == "MOCK_BJ_004")
    assert museum_stop.departure_minute <= 1020


@pytest.mark.asyncio
async def test_haversine_top3_route_quota_excludes_far_restaurants(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "quota.db")))
    morning = _poi("M1", "故宫", 116.397, 39.918, open_s="08:30", close_s="17:00", dur=150)
    afternoon = _poi("A1", "天坛", 116.410, 39.882, open_s="08:00", close_s="20:00", dur=120)
    skeleton = [
        ScheduledStop(poi=morning, arrival_minute=540, departure_minute=690),
        ScheduledStop(poi=afternoon, arrival_minute=720, departure_minute=840),
    ]

    near_3 = [
        _poi(
            f"NEAR_{i}",
            f"近邻餐厅{i}",
            116.401 + i * 0.002,
            39.900 + i * 0.002,
            category="food",
            open_s="10:00",
            close_s="21:30",
            dur=60,
        )
        for i in range(3)
    ]
    far_5 = [
        _poi(
            f"FAR_{i}",
            f"远郊餐厅{i}",
            116.65 + i * 0.03,
            40.15 + i * 0.03,
            category="food",
            open_s="10:00",
            close_s="21:30",
            dur=60,
        )
        for i in range(5)
    ]
    far_coords = {r.location.to_amap_str() for r in far_5}

    queried_coords: list[tuple[str, str]] = []
    orig_get_route = svc.get_route

    async def spy_get_route(
        origin: GeoPoint,
        destination: GeoPoint,
        mode: str,
        city: str = "",
    ):
        queried_coords.append((origin.to_amap_str(), destination.to_amap_str()))
        return await orig_get_route(origin, destination, mode, city)  # type: ignore[arg-type]

    used: set[str] = set()
    with patch.object(svc, "get_route", side_effect=spy_get_route):
        updated, _, _, warnings = await insert_meals_into_day(
            day_stops=skeleton,
            candidate_restaurants=[*far_5, *near_3],
            used_restaurant_ids=used,
            map_service=svc,
            mode="transit",
            city="北京",
            day_start_minute=540,
            day_end_minute=1020,  # 17:00 截止，仅触发午餐
            start_anchor=None,
            end_anchor=None,
        )

    assert warnings == []
    lunch_stops = [s for s in updated if s.meal_slot == "lunch"]
    assert len(lunch_stops) == 1
    assert lunch_stops[0].poi.poi_id.startswith("NEAR_")
    # 任何远郊餐厅均未进入真实路由测距调用
    for orig_s, dest_s in queried_coords:
        assert orig_s not in far_coords
        assert dest_s not in far_coords
    # 3 家近邻每家最多查询入边+出边共 2 段 => 总调用 <= 6
    assert len(queried_coords) <= 6


@pytest.mark.asyncio
async def test_tier1_switches_to_smoother_top3_candidate_without_shrinking_museum(
    tmp_path: Path,
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "t1ok.db")))
    morning = _poi("M1", "故宫", 116.397, 39.918, open_s="08:30", close_s="17:00", dur=150)
    museum = _poi("MUS", "国博", 116.401, 39.905, open_s="09:00", close_s="17:00", dur=230)
    skeleton = [
        ScheduledStop(poi=morning, arrival_minute=540, departure_minute=690),
        ScheduledStop(poi=museum, arrival_minute=715, departure_minute=945),
    ]
    r1 = _poi("R1_CONGESTED", "拥堵网红店", 116.399, 39.912, category="food", dur=60)
    r2 = _poi("R2_SMOOTH", "地铁直达店", 116.400, 39.911, category="food", dur=60)
    r3 = _poi("R3_FAR", "偏远小馆", 116.420, 39.930, category="food", dur=60)

    r1_coord = r1.location.to_amap_str()
    orig_get_route = svc.get_route

    async def scripted_route(origin: GeoPoint, destination: GeoPoint, mode: str, city: str = ""):
        leg = await orig_get_route(origin, destination, mode, city)  # type: ignore[arg-type]
        if r1_coord in (origin.to_amap_str(), destination.to_amap_str()):
            return leg.model_copy(update={"duration_min": 35, "distance_m": 6500})
        return leg.model_copy(update={"duration_min": 8, "distance_m": 1200})

    used: set[str] = set()
    with patch.object(svc, "get_route", side_effect=scripted_route):
        updated, _, _, warnings = await insert_meals_into_day(
            day_stops=skeleton,
            candidate_restaurants=[r1, r2, r3],
            used_restaurant_ids=used,
            map_service=svc,
            mode="transit",
            city="北京",
            day_start_minute=540,
            day_end_minute=1060,  # 17:40 截止（低于晚餐所需，只插午餐）
            start_anchor=None,
            end_anchor=None,
        )

    assert warnings == []
    lunch = next(s for s in updated if s.meal_slot == "lunch")
    assert lunch.poi.poi_id == "R2_SMOOTH"
    mus_stop = next(s for s in updated if s.poi.poi_id == "MUS")
    # 博物馆时长 230 未被压缩
    assert (mus_stop.departure_minute - mus_stop.arrival_minute - mus_stop.wait_minute) == 230
    assert mus_stop.departure_minute <= 1020


@pytest.mark.asyncio
async def test_tier2_15pct_compression_recovers_tight_museum_window(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "t2.db")))
    morning = _poi("M1", "故宫", 116.397, 39.918, open_s="08:30", close_s="17:00", dur=150)
    # 博物馆需要 260 min；午餐 60 min + 2 段各 10 min => 到达博物馆 690+10+60+10=770
    # 770 + 260 = 1030 > 1020（超 10 分钟），压缩 <= 15%（最多压 39 min）即可降至 <= 1020！
    museum = _poi("MUS", "国博", 116.401, 39.905, open_s="09:00", close_s="17:00", dur=260)
    skeleton = [
        ScheduledStop(poi=morning, arrival_minute=540, departure_minute=690),
        ScheduledStop(poi=museum, arrival_minute=710, departure_minute=970),
    ]
    r1 = _poi("R1", "故宫旁餐厅", 116.400, 39.912, category="food", dur=60)

    orig_get_route = svc.get_route

    async def fixed_route(origin: GeoPoint, destination: GeoPoint, mode: str, city: str = ""):
        leg = await orig_get_route(origin, destination, mode, city)  # type: ignore[arg-type]
        return leg.model_copy(update={"duration_min": 10, "distance_m": 1500})

    used: set[str] = set()
    with patch.object(svc, "get_route", side_effect=fixed_route):
        updated, _, _, warnings = await insert_meals_into_day(
            day_stops=skeleton,
            candidate_restaurants=[r1],
            used_restaurant_ids=used,
            map_service=svc,
            mode="transit",
            city="北京",
            day_start_minute=540,
            day_end_minute=1060,
            start_anchor=None,
            end_anchor=None,
        )

    assert warnings == []
    lunch_stops = [s for s in updated if s.meal_slot == "lunch"]
    assert len(lunch_stops) == 1
    assert "R1" in used
    mus_stop = next(s for s in updated if s.poi.poi_id == "MUS")
    assert mus_stop.departure_minute <= 1020
    new_dur = mus_stop.departure_minute - mus_stop.arrival_minute - mus_stop.wait_minute
    assert 260 * 0.85 <= new_dur < 260


@pytest.mark.asyncio
async def test_tier3_skips_unfixable_meal_and_logs_warning(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "t3.db")))
    morning = _poi("M1", "故宫", 116.397, 39.918, open_s="08:30", close_s="17:00", dur=150)
    # 博物馆 13:30 (810) 闭馆且全天 13:50 (830) 截止：
    # 插在馆前必破 810 闭馆线，插在馆后必破 830 截止线
    museum = _poi(
        "MUS_EARLY", "早闭馆馆", 116.401, 39.905, open_s="09:00", close_s="13:30", dur=100
    )
    skeleton = [
        ScheduledStop(poi=morning, arrival_minute=540, departure_minute=690),
        ScheduledStop(poi=museum, arrival_minute=705, departure_minute=805),
    ]
    r1 = _poi("R1", "好近餐厅", 116.400, 39.912, category="food", dur=60)

    used: set[str] = set()
    updated, _, _, warnings = await insert_meals_into_day(
        day_stops=skeleton,
        candidate_restaurants=[r1],
        used_restaurant_ids=used,
        map_service=svc,
        mode="transit",
        city="北京",
        day_start_minute=540,
        day_end_minute=830,
        start_anchor=None,
        end_anchor=None,
    )

    assert [s for s in updated if s.meal_slot == "lunch"] == []
    assert "R1" not in used
    assert len(warnings) >= 1
    mus_stop = next(s for s in updated if s.poi.poi_id == "MUS_EARLY")
    assert mus_stop.departure_minute <= 810


@pytest.mark.asyncio
async def test_cross_day_dedup_and_empty_pool_skip(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "dedup.db")))
    r1 = _poi("R1", "第一家店", 116.400, 39.912, category="food", dur=60)
    r2 = _poi("R2", "第二家店", 116.402, 39.913, category="food", dur=60)
    m1 = _poi("M1", "景点1", 116.397, 39.918, dur=150)
    a1 = _poi("A1", "景点2", 116.405, 39.905, dur=120)
    skel = [
        ScheduledStop(poi=m1, arrival_minute=540, departure_minute=690),
        ScheduledStop(poi=a1, arrival_minute=710, departure_minute=830),
    ]

    used: set[str] = set()
    day1, _, _, w1 = await insert_meals_into_day(
        day_stops=skel,
        candidate_restaurants=[r1, r2],
        used_restaurant_ids=used,
        map_service=svc,
        mode="transit",
        city="北京",
        day_start_minute=540,
        day_end_minute=1020,
        start_anchor=None,
        end_anchor=None,
    )
    day2, _, _, w2 = await insert_meals_into_day(
        day_stops=skel,
        candidate_restaurants=[r1, r2],
        used_restaurant_ids=used,
        map_service=svc,
        mode="transit",
        city="北京",
        day_start_minute=540,
        day_end_minute=1020,
        start_anchor=None,
        end_anchor=None,
    )
    day3, _, _, w3 = await insert_meals_into_day(
        day_stops=skel,
        candidate_restaurants=[r1, r2],
        used_restaurant_ids=used,
        map_service=svc,
        mode="transit",
        city="北京",
        day_start_minute=540,
        day_end_minute=1020,
        start_anchor=None,
        end_anchor=None,
    )

    assert w1 == [] and w2 == []
    d1_id = next(s.poi.poi_id for s in day1 if s.meal_slot == "lunch")
    d2_id = next(s.poi.poi_id for s in day2 if s.meal_slot == "lunch")
    assert d1_id != d2_id
    assert used == {"R1", "R2"}
    # 第 3 天无未使用餐厅，安全跳过并产出 warning
    assert [s for s in day3 if s.meal_slot is not None] == []
    assert len(w3) >= 1


@pytest.mark.asyncio
async def test_start_end_anchor_transit_accounting_and_dinner_insertion(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "anchor.db")))
    hotel = _poi(
        "H1", "锚定酒店", 116.413, 39.915, category="hotel", open_s="00:00", close_s="23:59"
    )
    morning = _poi("M1", "故宫", 116.397, 39.918, dur=150)
    afternoon = _poi("A1", "天坛", 116.411, 39.882, dur=180)

    r_lunch = _poi("L1", "午餐店", 116.402, 39.913, category="food", dur=60)
    r_dinner = _poi("D1", "晚餐店", 116.407, 39.885, category="food", dur=60)

    leg_hm = await svc.get_route(hotel.location, morning.location, "transit", "北京")
    leg_ma = await svc.get_route(morning.location, afternoon.location, "transit", "北京")
    arr_m = 540 + leg_hm.duration_min
    dep_m = arr_m + 150
    arr_a = dep_m + leg_ma.duration_min
    dep_a = arr_a + 180

    skeleton = [
        ScheduledStop(
            poi=morning,
            arrival_minute=arr_m,
            departure_minute=dep_m,
            transit_from_prev=leg_hm.model_copy(
                update={"from_poi_id": hotel.poi_id, "to_poi_id": morning.poi_id}
            ),
        ),
        ScheduledStop(
            poi=afternoon,
            arrival_minute=arr_a,
            departure_minute=dep_a,
            transit_from_prev=leg_ma.model_copy(
                update={"from_poi_id": morning.poi_id, "to_poi_id": afternoon.poi_id}
            ),
        ),
    ]

    used: set[str] = set()
    updated, total_min, total_dist, warnings = await insert_meals_into_day(
        day_stops=skeleton,
        candidate_restaurants=[r_lunch, r_dinner],
        used_restaurant_ids=used,
        map_service=svc,
        mode="transit",
        city="北京",
        day_start_minute=540,
        day_end_minute=1260,
        start_anchor=hotel,
        end_anchor=hotel,
    )

    assert warnings == []
    lunch = next(s for s in updated if s.meal_slot == "lunch")
    dinner = next(s for s in updated if s.meal_slot == "dinner")
    assert LUNCH_WINDOW[0] <= lunch.arrival_minute + lunch.wait_minute <= LUNCH_WINDOW[1]
    assert DINNER_WINDOW[0] <= dinner.arrival_minute + dinner.wait_minute <= DINNER_WINDOW[1]

    # 校验总通勤包含 start_anchor -> stops[0], 全部中间段, 及 stops[-1] -> end_anchor
    end_leg = await svc.get_route(updated[-1].poi.location, hotel.location, "transit", "北京")
    expected_min = (
        sum(s.transit_from_prev.duration_min for s in updated if s.transit_from_prev is not None)
        + end_leg.duration_min
    )
    expected_dist = (
        sum(s.transit_from_prev.distance_m for s in updated if s.transit_from_prev is not None)
        + end_leg.distance_m
    )
    assert total_min == expected_min
    assert total_dist == expected_dist
    assert updated[-1].departure_minute + end_leg.duration_min <= 1260


@pytest.mark.asyncio
async def test_return_day_cutoff_and_empty_stops(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "empty.db")))
    used: set[str] = set()
    empty_out, empty_min, empty_dist, empty_w = await insert_meals_into_day(
        day_stops=[],
        candidate_restaurants=[],
        used_restaurant_ids=used,
        map_service=svc,
        mode="transit",
        city="北京",
        day_start_minute=540,
        day_end_minute=1260,
        start_anchor=None,
        end_anchor=None,
    )
    assert empty_out == []
    assert empty_min == 0
    assert empty_dist == 0
    assert empty_w == []

    # 返程日 14:30 (870) 截断，仅允许午餐且不报晚餐跳过 warning
    morning = _poi("M1", "故宫", 116.397, 39.918, dur=120)
    r1 = _poi("R1", "故宫午餐", 116.402, 39.913, category="food", dur=60)
    hub = _poi(
        "HUB", "北京南站", 116.378, 39.865, category="other", open_s="00:00", close_s="23:59"
    )
    skel = [ScheduledStop(poi=morning, arrival_minute=560, departure_minute=680)]
    ret_stops, _, _, ret_w = await insert_meals_into_day(
        day_stops=skel,
        candidate_restaurants=[r1],
        used_restaurant_ids=used,
        map_service=svc,
        mode="transit",
        city="北京",
        day_start_minute=540,
        day_end_minute=870,
        start_anchor=None,
        end_anchor=hub,
    )
    assert [s.meal_slot for s in ret_stops] == [None, "lunch"]
    assert ret_w == []
    hub_leg = await svc.get_route(ret_stops[-1].poi.location, hub.location, "transit", "北京")
    assert ret_stops[-1].departure_minute + hub_leg.duration_min <= 870


@pytest.mark.asyncio
async def test_dietary_exclusion_all_filtered_skips_meal_without_route_calls(
    tmp_path: Path,
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "diet.db")))
    spicy_1 = _poi(
        "S1",
        "四川麻辣火锅",
        116.400,
        39.912,
        category="food",
        dur=60,
        raw_metadata={"type": "餐饮服务;中餐厅;川味火锅"},
    )
    morning = _poi("M1", "故宫", 116.397, 39.918, dur=150)
    skel = [ScheduledStop(poi=morning, arrival_minute=540, departure_minute=690)]

    used: set[str] = set()
    with patch.object(svc, "get_route", wraps=svc.get_route) as spy:
        out, _, _, warnings = await insert_meals_into_day(
            day_stops=skel,
            candidate_restaurants=[spicy_1],
            used_restaurant_ids=used,
            map_service=svc,
            mode="transit",
            city="北京",
            day_start_minute=540,
            day_end_minute=900,
            start_anchor=None,
            end_anchor=None,
            dietary_restrictions=["不吃辣"],
        )

    assert [s for s in out if s.meal_slot is not None] == []
    assert used == set()
    assert len(warnings) == 1
    assert spy.call_count == 0


@pytest.mark.asyncio
async def test_long_morning_compressed_within_15pct_and_cumulative_cap_across_meals(
    tmp_path: Path,
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "cum.db")))
    # 上午 09:00-13:30 (dur=270)，去餐厅需要 15 min -> 13:45 > LUNCH_WINDOW[1]=810
    # 压缩上午景点 <= 15%（最多压 40 min），15 分钟即可拉回 <= 13:30！
    # 下午大景点 240 min，午餐+晚餐同时跟它相邻，总压缩仍严格 <= 15% (<= 36 min)
    long_morning = _poi("LM", "颐和园", 116.275, 39.999, open_s="06:30", close_s="19:00", dur=270)
    afternoon = _poi("AF", "国家博物馆", 116.401, 39.905, open_s="09:00", close_s="18:30", dur=240)
    r_lunch = _poi("RL", "颐和园旁餐厅", 116.280, 39.998, category="food", dur=60)
    r_dinner = _poi("RD", "国博旁晚餐", 116.405, 39.908, category="food", dur=60)

    orig_get_route = svc.get_route

    async def fixed_15_route(origin: GeoPoint, destination: GeoPoint, mode: str, city: str = ""):
        leg = await orig_get_route(origin, destination, mode, city)  # type: ignore[arg-type]
        return leg.model_copy(update={"duration_min": 15, "distance_m": 2000})

    skel = [
        ScheduledStop(poi=long_morning, arrival_minute=540, departure_minute=810),
        ScheduledStop(poi=afternoon, arrival_minute=825, departure_minute=1065),
    ]
    used: set[str] = set()
    with patch.object(svc, "get_route", side_effect=fixed_15_route):
        out, _, _, warnings = await insert_meals_into_day(
            day_stops=skel,
            candidate_restaurants=[r_lunch, r_dinner],
            used_restaurant_ids=used,
            map_service=svc,
            mode="transit",
            city="北京",
            day_start_minute=540,
            day_end_minute=1200,
            start_anchor=None,
            end_anchor=None,
        )

    assert warnings == []
    lm_stop = next(s for s in out if s.poi.poi_id == "LM")
    af_stop = next(s for s in out if s.poi.poi_id == "AF")
    lunch = next(s for s in out if s.meal_slot == "lunch")
    assert LUNCH_WINDOW[0] <= lunch.arrival_minute + lunch.wait_minute <= LUNCH_WINDOW[1]
    lm_dur = lm_stop.departure_minute - lm_stop.arrival_minute - lm_stop.wait_minute
    af_dur = af_stop.departure_minute - af_stop.arrival_minute - af_stop.wait_minute
    assert 270 * 0.85 <= lm_dur <= 270
    assert 240 * 0.85 <= af_dur <= 240
    assert "弹性压缩" in lm_stop.notes


@pytest.mark.asyncio
async def test_window_filter_excludes_off_hours_restaurants_before_top3_quota(
    tmp_path: Path,
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "winf.db")))
    morning = _poi("M1", "故宫", 116.397, 39.918, dur=150)
    afternoon = _poi("A1", "天坛", 116.410, 39.882, dur=120)
    skel = [
        ScheduledStop(poi=morning, arrival_minute=540, departure_minute=690),
        ScheduledStop(poi=afternoon, arrival_minute=720, departure_minute=840),
    ]

    # 3 家紧挨景点的夜间烧烤店（17:30-23:00），若未提前按营业时间过滤会占满午餐 Top-3
    night_only = [
        _poi(
            f"NIGHT_{i}",
            f"夜市烧烤{i}",
            116.401 + i * 0.001,
            39.900 + i * 0.001,
            category="food",
            open_s="17:30",
            close_s="23:00",
            dur=60,
        )
        for i in range(3)
    ]
    all_day_lunch = _poi(
        "DAY_LUNCH",
        "全日正餐厅",
        116.425,
        39.920,
        category="food",
        open_s="10:30",
        close_s="21:30",
        dur=60,
    )
    night_coords = {r.location.to_amap_str() for r in night_only}
    queried: list[tuple[str, str]] = []
    orig_get_route = svc.get_route

    async def spy_route(origin: GeoPoint, destination: GeoPoint, mode: str, city: str = ""):
        queried.append((origin.to_amap_str(), destination.to_amap_str()))
        return await orig_get_route(origin, destination, mode, city)  # type: ignore[arg-type]

    used: set[str] = set()
    with patch.object(svc, "get_route", side_effect=spy_route):
        updated, _, _, warnings = await insert_meals_into_day(
            day_stops=skel,
            candidate_restaurants=[*night_only, all_day_lunch],
            used_restaurant_ids=used,
            map_service=svc,
            mode="transit",
            city="北京",
            day_start_minute=540,
            day_end_minute=1020,
            start_anchor=None,
            end_anchor=None,
        )

    assert warnings == []
    lunch = next(s for s in updated if s.meal_slot == "lunch")
    assert lunch.poi.poi_id == "DAY_LUNCH"
    for orig_s, dest_s in queried:
        assert orig_s not in night_coords
        assert dest_s not in night_coords

    # 若只有早午市店（07:00-14:00），排晚餐时应在筛选阶段 0 路由跳过
    daytime_only = _poi(
        "MORNING_SNACK",
        "早午小吃店",
        116.402,
        39.913,
        category="food",
        open_s="07:00",
        close_s="14:00",
        dur=60,
    )
    late_spot = _poi("L1", "夜景广场", 116.405, 39.910, open_s="10:00", close_s="22:00", dur=180)
    late_skel = [ScheduledStop(poi=late_spot, arrival_minute=870, departure_minute=1050)]
    queried.clear()
    with patch.object(svc, "get_route", side_effect=spy_route):
        late_out, _, _, late_w = await insert_meals_into_day(
            day_stops=late_skel,
            candidate_restaurants=[daytime_only],
            used_restaurant_ids=set(),
            map_service=svc,
            mode="transit",
            city="北京",
            day_start_minute=840,
            day_end_minute=1260,
            start_anchor=None,
            end_anchor=None,
        )
    assert [s for s in late_out if s.meal_slot is not None] == []
    assert len(late_w) == 1
    assert queried == []


@pytest.mark.asyncio
async def test_over_1440_recompute_preserves_original_stops_instead_of_clearing_day(
    tmp_path: Path,
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "ov1440.db")))
    hotel = _poi(
        "H1", "远郊酒店", 116.200, 40.050, category="hotel", open_s="00:00", close_s="23:59"
    )
    spot1 = _poi("S1", "夜市1", 116.400, 39.910, open_s="18:00", close_s="23:59", dur=120)
    spot2 = _poi("S2", "夜市2", 116.405, 39.915, open_s="18:00", close_s="23:59", dur=120)
    r1 = _poi("R1", "晚餐店", 116.402, 39.912, category="food", dur=60)

    # 原始骨架接近 24:00 (1430)，加上远郊酒店到夜市1的通勤后重算将超过 1440
    skel = [
        ScheduledStop(poi=spot1, arrival_minute=1180, departure_minute=1300),
        ScheduledStop(poi=spot2, arrival_minute=1310, departure_minute=1430),
    ]
    used: set[str] = set()
    out, total_min, _, warnings = await insert_meals_into_day(
        day_stops=skel,
        candidate_restaurants=[r1],
        used_restaurant_ids=used,
        map_service=svc,
        mode="transit",
        city="北京",
        day_start_minute=1180,
        day_end_minute=1440,
        start_anchor=hotel,
        end_anchor=None,
    )

    assert [s.poi.poi_id for s in out] == ["S1", "S2"]
    assert total_min > 0
    assert len(warnings) >= 1


def test_dietary_filter_handles_compound_rules_and_mixed_pork_labels() -> None:
    seafood = _poi(
        "R_SEA",
        "清蒸海鲜坊",
        116.40,
        39.91,
        category="food",
        raw_metadata={"type": "餐饮服务;海鲜餐厅"},
    )
    mixed_halal_pork = _poi(
        "R_MIX",
        "老字号牛羊肉猪肉铺",
        116.41,
        39.91,
        category="food",
        raw_metadata={"type": "餐饮服务;清真牛羊肉;猪肉小吃"},
    )
    pure_lamb = _poi(
        "R_LAMB",
        "手抓羊肉馆",
        116.42,
        39.91,
        category="food",
        raw_metadata={"type": "餐饮服务;西北菜;牛羊肉"},
    )
    mild_veg = _poi(
        "R_MILD",
        "江南时蔬馆",
        116.43,
        39.91,
        category="food",
        raw_metadata={"type": "餐饮服务;江浙菜"},
    )

    # 复合字符串“不吃辣、不吃海鲜”必须同时拦截海鲜
    res1 = filter_restaurants_by_dietary([seafood, mild_veg], ["不吃辣、不吃海鲜"])
    assert [r.poi_id for r in res1] == ["R_MILD"]

    # 复合“清真不吃辣”与“牛羊肉;猪肉”混杂标签必须拦截含猪肉餐厅，不能被牛羊肉或清真字样豁免
    res2 = filter_restaurants_by_dietary([mixed_halal_pork, pure_lamb, mild_veg], ["清真不吃辣"])
    assert [r.poi_id for r in res2] == ["R_LAMB", "R_MILD"]

    # 即使标了“素食”若混入违禁词（猪肉/pork）依然不可放行
    mixed_veg_pork = _poi(
        "R_VP",
        "素食坊(含红烧肉)",
        116.44,
        39.91,
        category="food",
        raw_metadata={"type": "餐饮服务;素食;猪肉"},
    )
    assert filter_restaurants_by_dietary([mixed_veg_pork], ["素食"]) == []

    # 复合字符串“不吃辣、不吃香菜”同时覆盖预设大类与通用关键词
    cilantro = _poi("R_CIL", "香菜面馆", 116.45, 39.91, category="food")
    assert [
        r.poi_id for r in filter_restaurants_by_dietary([cilantro, mild_veg], ["不吃辣、不吃香菜"])
    ] == ["R_MILD"]


@pytest.mark.asyncio
async def test_position_selection_cascades_downstream_close_windows_and_uses_min_meal_duration(
    tmp_path: Path,
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "casc.db")))
    # A: 09:00-11:00 (dur=120), B: 11:10-13:25 (open to 21:00, dur=135),
    # C: 13:35-17:00 (closes at 17:00=1020, dur=205)
    # pos=1 (A后B前) 因只看直接下站 B(21:00) 在旧逻辑下误判 lateness=0 且把 pos=2 剪枝丢弃；
    # 实测 pos=1 级联推迟 C 至 1090 (>1020 且不可压回)，
    # 而 pos=2 用 min_meal_dur=25 + 压缩 <=15% 可解！
    a = _poi("A", "景点A", 116.39, 39.92, open_s="08:00", close_s="21:00", dur=120)
    b = _poi("B", "景点B", 116.40, 39.91, open_s="08:00", close_s="21:00", dur=135)
    c = _poi("C", "闭馆C", 116.41, 39.90, open_s="09:00", close_s="17:00", dur=205)
    fast_lunch = _poi("FAST", "简餐店", 116.405, 39.905, category="food", dur=25)

    orig_get_route = svc.get_route

    async def fixed_10_route(origin: GeoPoint, destination: GeoPoint, mode: str, city: str = ""):
        leg = await orig_get_route(origin, destination, mode, city)  # type: ignore[arg-type]
        return leg.model_copy(update={"duration_min": 10, "distance_m": 1200})

    skel = [
        ScheduledStop(poi=a, arrival_minute=540, departure_minute=660),
        ScheduledStop(poi=b, arrival_minute=670, departure_minute=805),
        ScheduledStop(poi=c, arrival_minute=815, departure_minute=1020),
    ]

    used: set[str] = set()
    with patch.object(svc, "get_route", side_effect=fixed_10_route):
        out, _, _, warnings = await insert_meals_into_day(
            day_stops=skel,
            candidate_restaurants=[fast_lunch],
            used_restaurant_ids=used,
            map_service=svc,
            mode="transit",
            city="北京",
            day_start_minute=540,
            day_end_minute=1060,
            start_anchor=None,
            end_anchor=None,
        )

    assert warnings == []
    assert [s.poi.poi_id for s in out] == ["A", "B", "FAST", "C"]
    c_stop = next(s for s in out if s.poi.poi_id == "C")
    assert c_stop.departure_minute <= 1020
