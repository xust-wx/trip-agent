from __future__ import annotations

from trip_agent.optimizer.critic import (
    CostBreakdown,
    estimate_trip_cost,
    evaluate_itinerary,
    suggest_budget_downgrade,
)
from trip_agent.schemas import (
    DayPlan,
    GeoPoint,
    GroundedPOI,
    ScheduledStop,
    TimeWindow,
    TransitLeg,
    TripRequest,
    WeatherDay,
)


def _make_stop(pid: str, name: str, arr: int, dep: int, **kw: object) -> ScheduledStop:
    wait_min = int(kw.pop("wait_minute", 0))  # type: ignore[arg-type]
    transit = kw.pop("transit_from_prev", None)
    meal_slot = kw.pop("meal_slot", None)
    poi = GroundedPOI(
        poi_id=pid,
        name=name,
        city="北京",
        location=GeoPoint(lng=116.4, lat=39.9),
        **kw,  # type: ignore[arg-type]
    )
    return ScheduledStop(
        poi=poi,
        arrival_minute=arr,
        departure_minute=dep,
        wait_minute=wait_min,
        transit_from_prev=transit,  # type: ignore[arg-type]
        meal_slot=meal_slot,  # type: ignore[arg-type]
    )


def test_critic_flags_closed_weekday_overtime_rainy_and_must_visit_missing() -> None:
    req = TripRequest(
        destination="北京", days=1, start_date="2026-12-07", must_visit=["故宫博物院", "天坛公园"]
    )
    # 2026-12-07 是周一(weekday=0)，故宫周一闭馆；且安排了雨天纯户外 120min
    day = DayPlan(
        day_index=1,
        date="2026-12-07",
        weekday=0,
        stops=[
            _make_stop(
                "M1",
                "故宫博物院",
                540,
                720,
                category="museum",
                closed_weekdays=[0],
                open_window=TimeWindow.from_hhmm("08:30", "17:00"),
                indoor=False,
            ),
            _make_stop(
                "O1",
                "颐和园",
                1100,
                1290,
                category="nature",
                open_window=TimeWindow.from_hhmm("06:30", "19:00"),
                indoor=False,
                suggested_duration_min=190,
            ),
        ],
    )
    weather = [WeatherDay(date="2026-12-07", day_weather="大雨", is_rainy=True)]
    violations = evaluate_itinerary(req, [day], weather)
    codes = {v.code for v in violations}
    assert "CLOSED_ON_WEEKDAY" in codes
    assert "OUTSIDE_OPEN_WINDOW" in codes
    assert "DAY_OVERTIME" in codes
    assert "RAINY_OUTDOOR_CONFLICT" in codes
    assert "MUST_VISIT_MISSING" in codes


def test_low_confidence_budget_only_warns_while_high_confidence_triggers_ordered_downgrade() -> (
    None
):
    # 1. 低置信估算价格超预算 30% -> 仅 warning，不是 error
    req_low = TripRequest(destination="北京", days=2, start_date="2026-12-08", budget_cny=500)
    day_low = DayPlan(
        day_index=1,
        date="2026-12-08",
        weekday=1,
        stops=[_make_stop("P1", "景点A", 540, 660, estimated_cost_cny=700, price_confidence="low")],
    )
    v_low = evaluate_itinerary(req_low, [day_low], [])
    budget_v = [v for v in v_low if v.code == "BUDGET_EXCEEDED"]
    assert len(budget_v) == 1 and budget_v[0].severity == "warning"

    # 低置信超预算绝不得触发 Local Repair 删点
    new_low_h, drop_low_ids, changed_low = suggest_budget_downgrade(
        req_low, [day_low], None, [], []
    )
    assert changed_low is False
    assert drop_low_ids == set()
    assert new_low_h is None

    # 2. 高置信价格超预算 > 15% -> error，修复优先换便宜酒店、绝不删必去景点
    req_hi = TripRequest(
        destination="北京",
        days=2,
        start_date="2026-12-08",
        budget_cny=600,
        must_visit=["故宫博物院"],
    )
    expensive_h = GroundedPOI(
        poi_id="H_EXP",
        name="豪华酒店",
        city="北京",
        location=GeoPoint(lng=116.4, lat=39.9),
        category="hotel",
        estimated_cost_cny=900,
        price_source="amap_verified",
        price_confidence="high",
    )
    cheap_h = GroundedPOI(
        poi_id="H_CHEAP",
        name="经济酒店",
        city="北京",
        location=GeoPoint(lng=116.4, lat=39.9),
        category="hotel",
        estimated_cost_cny=300,
        price_source="amap_verified",
        price_confidence="high",
    )
    day_hi = DayPlan(
        day_index=1,
        date="2026-12-08",
        weekday=1,
        stops=[
            _make_stop(
                "M1",
                "故宫博物院",
                540,
                720,
                estimated_cost_cny=60,
                price_source="amap_verified",
                price_confidence="high",
                priority=5,
            )
        ],
    )
    v_hi = evaluate_itinerary(req_hi, [day_hi], [], hotel_anchor=expensive_h)
    assert any(v.code == "BUDGET_EXCEEDED" and v.severity == "error" for v in v_hi)

    new_h, drop_ids, changed = suggest_budget_downgrade(
        req_hi, [day_hi], expensive_h, [expensive_h, cheap_h], []
    )
    assert changed is True
    assert new_h is not None and new_h.poi_id == "H_CHEAP"
    assert "M1" not in drop_ids


def test_estimate_trip_cost_hotel_nights_rooms_meals_and_transit() -> None:
    hotel = GroundedPOI(
        poi_id="H1",
        name="酒店",
        city="北京",
        location=GeoPoint(lng=116.4, lat=39.9),
        category="hotel",
        estimated_cost_cny=400,
        price_source="amap_verified",
        price_confidence="high",
    )
    leg1 = TransitLeg(
        from_poi_id="H1",
        to_poi_id="S1",
        mode="transit",
        distance_m=5000,
        duration_min=20,
        source="mock",
    )
    leg2 = TransitLeg(
        from_poi_id="S1",
        to_poi_id="F1",
        mode="transit",
        distance_m=6000,
        duration_min=25,
        source="mock",
    )
    day1 = DayPlan(
        day_index=1,
        date="2026-12-08",
        weekday=1,
        stops=[
            _make_stop(
                "S1",
                "景山公园",
                560,
                650,
                estimated_cost_cny=20,
                price_confidence="high",
                transit_from_prev=leg1,
            ),
            _make_stop(
                "F1",
                "烤鸭店",
                700,
                760,
                category="food",
                meal_slot="lunch",
                estimated_cost_cny=100,
                price_confidence="low",
                transit_from_prev=leg2,
            ),
        ],
        total_transit_min=65,
        total_distance_m=16000,  # 5000 + 6000 + 5000 return leg
    )

    # 1 天游：hotel_nights = 0 -> 不计酒店房费，且酒店不参与置信度占比分母
    req_1d = TripRequest(destination="北京", days=1, start_date="2026-12-08", traveler_count=3)
    cost_1d = estimate_trip_cost(req_1d, [day1], hotel)
    assert isinstance(cost_1d, CostBreakdown)
    assert cost_1d.hotel_cost_cny == 0.0
    assert cost_1d.ticket_cost_cny == 60.0  # 20 * 3
    assert cost_1d.meal_cost_cny == 300.0  # 100 * 3
    assert cost_1d.transit_cost_cny > 0.0
    assert cost_1d.high_med_confidence_ratio == 0.5  # 1 high (S1), 1 low (F1)
    assert cost_1d.land_cost_cny == round(
        cost_1d.hotel_cost_cny
        + cost_1d.ticket_cost_cny
        + cost_1d.meal_cost_cny
        + cost_1d.transit_cost_cny,
        2,
    )

    # 3 天游、3 人同行：hotel_nights = 2, rooms = ceil(3 / 2) = 2 -> 400 * 2 * 2 = 1600
    req_3d = TripRequest(destination="北京", days=3, start_date="2026-12-08", traveler_count=3)
    cost_3d = estimate_trip_cost(req_3d, [day1], hotel)
    assert cost_3d.hotel_cost_cny == 1600.0
    assert round(cost_3d.high_med_confidence_ratio, 4) == round(
        2 / 3, 4
    )  # H1(high), S1(high), F1(low)

    # 纯步行交通费为 0
    walk_leg = TransitLeg(
        from_poi_id="H1",
        to_poi_id="S1",
        mode="walking",
        distance_m=800,
        duration_min=10,
        source="mock",
    )
    day_walk = DayPlan(
        day_index=1,
        stops=[
            _make_stop(
                "S1",
                "步行景点",
                550,
                650,
                estimated_cost_cny=50,
                price_confidence="high",
                transit_from_prev=walk_leg,
            )
        ],
        total_transit_min=10,
        total_distance_m=800,
    )
    req_walk = TripRequest(
        destination="北京", days=1, start_date="2026-12-08", transport_mode="walking"
    )
    assert estimate_trip_cost(req_walk, [day_walk], None).transit_cost_cny == 0.0


def test_per_person_budget_scope_15_percent_tolerance_and_confidence_threshold() -> None:
    # per_person: 2 人 * 500 = 1000 有效总预算
    req_pp = TripRequest(
        destination="北京",
        days=1,
        start_date="2026-12-08",
        budget_cny=500,
        budget_scope="per_person",
        traveler_count=2,
    )
    # 刚好 1000 (每人 500) -> 不超预算
    day_exact = DayPlan(
        day_index=1,
        stops=[_make_stop("S1", "景点", 540, 660, estimated_cost_cny=500, price_confidence="high")],
    )
    assert not any(v.code == "BUDGET_EXCEEDED" for v in evaluate_itinerary(req_pp, [day_exact], []))

    # 边界恰好 15%: 1000 * 1.15 = 1150 (每人 575) -> 必须是 warning 而非 error (防 IEEE 754 误差)
    day_15pct = DayPlan(
        day_index=1,
        stops=[_make_stop("S1", "景点", 540, 660, estimated_cost_cny=575, price_confidence="high")],
    )
    v_15 = [v for v in evaluate_itinerary(req_pp, [day_15pct], []) if v.code == "BUDGET_EXCEEDED"]
    assert len(v_15) == 1 and v_15[0].severity == "warning"

    # 超过 15%: 每人 576 -> 1152 > 1150 -> error
    day_over15 = DayPlan(
        day_index=1,
        stops=[_make_stop("S1", "景点", 540, 660, estimated_cost_cny=576, price_confidence="high")],
    )
    v_over15 = [
        v for v in evaluate_itinerary(req_pp, [day_over15], []) if v.code == "BUDGET_EXCEEDED"
    ]
    assert len(v_over15) == 1 and v_over15[0].severity == "error"

    # 置信度占比门槛 0.5: 1 high + 1 low (ratio = 0.5 >= 0.5) 且超 30% -> error
    req_single = TripRequest(destination="北京", days=1, start_date="2026-12-08", budget_cny=100)
    day_half = DayPlan(
        day_index=1,
        stops=[
            _make_stop("S1", "景点1", 540, 600, estimated_cost_cny=65, price_confidence="high"),
            _make_stop("S2", "景点2", 620, 680, estimated_cost_cny=65, price_confidence="low"),
        ],
    )
    v_half = [
        v for v in evaluate_itinerary(req_single, [day_half], []) if v.code == "BUDGET_EXCEEDED"
    ]
    assert len(v_half) == 1 and v_half[0].severity == "error"

    # 1 medium + 2 low (ratio = 1/3 < 0.5) 且超 30% -> warning
    day_third = DayPlan(
        day_index=1,
        stops=[
            _make_stop("S1", "景点1", 540, 600, estimated_cost_cny=50, price_confidence="medium"),
            _make_stop("S2", "景点2", 620, 680, estimated_cost_cny=40, price_confidence="low"),
            _make_stop("S3", "景点3", 700, 760, estimated_cost_cny=40, price_confidence="low"),
        ],
    )
    v_third = [
        v for v in evaluate_itinerary(req_single, [day_third], []) if v.code == "BUDGET_EXCEEDED"
    ]
    assert len(v_third) == 1 and v_third[0].severity == "warning"


def test_return_day_overtime_cutoff_and_tail_transit() -> None:
    # 返程 16:00 (960)，预留 90 min -> 第 2 天截止 870 (14:30)；第 1 天仍按 1260 (21:00)
    req = TripRequest(
        destination="北京",
        days=2,
        start_date="2026-12-08",
        day_end_minute=1260,
        return_departure_minute=960,
    )
    leg_ok = TransitLeg(
        from_poi_id="H1", to_poi_id="A1", mode="transit", distance_m=2000, duration_min=15
    )
    day1_ok = DayPlan(
        day_index=1,
        stops=[
            _make_stop(
                "A0", "夜游", 1100, 1250, open_window=TimeWindow(open_minute=540, close_minute=1320)
            )
        ],
    )
    # 末站 845 离开 + 25 min 去返程枢纽 = 870 (恰好卡线，合法)
    day2_exact = DayPlan(
        day_index=2,
        stops=[_make_stop("A1", "博物馆", 600, 845, transit_from_prev=leg_ok)],
        total_transit_min=40,  # 15 + 25 return leg
    )
    assert not any(
        v.code == "DAY_OVERTIME" for v in evaluate_itinerary(req, [day1_ok, day2_exact], [])
    )

    # 末站 850 离开 + 25 min 去返程枢纽 = 875 > 870 -> 报 DAY_OVERTIME
    day2_late_tail = DayPlan(
        day_index=2,
        stops=[_make_stop("A1", "博物馆", 600, 850, transit_from_prev=leg_ok)],
        total_transit_min=40,
    )
    ot_tail = [
        v
        for v in evaluate_itinerary(req, [day1_ok, day2_late_tail], [])
        if v.code == "DAY_OVERTIME"
    ]
    assert len(ot_tail) == 1 and ot_tail[0].day_index == 2 and ot_tail[0].severity == "error"

    # 末站直接超 870 (无尾段) -> 同样报 DAY_OVERTIME
    day2_late_dep = DayPlan(
        day_index=2,
        stops=[_make_stop("A1", "博物馆", 600, 880)],
    )
    ot_dep = [
        v for v in evaluate_itinerary(req, [day1_ok, day2_late_dep], []) if v.code == "DAY_OVERTIME"
    ]
    assert len(ot_dep) == 1 and ot_dep[0].day_index == 2


def test_open_window_early_wait_and_weekday_resolution_and_rain_severity() -> None:
    req = TripRequest(destination="北京", days=2, start_date="2026-12-07")  # 2026-12-07 周一
    # Day 1 weekday=None 且未填 date，由 start_date 推导出周一(0)；08:00 到达等 30 min 开门，合法
    day1 = DayPlan(
        day_index=1,
        stops=[
            _make_stop(
                "M1",
                "故宫博物院",
                480,
                630,
                wait_minute=30,
                closed_weekdays=[0],
                open_window=TimeWindow.from_hhmm("08:30", "17:00"),
                indoor=True,
            ),
            # 未等开门就进馆 (arr=480, wait=0 < open=510) -> OUTSIDE_OPEN_WINDOW
            _make_stop(
                "S2",
                "早鸟馆",
                480,
                570,
                wait_minute=0,
                open_window=TimeWindow.from_hhmm("08:30", "17:00"),
                indoor=True,
            ),
        ],
    )
    # Day 2 小雨，仅 60 分钟短户外 -> warning；全室内 -> 无 RAINY_OUTDOOR_CONFLICT
    day2 = DayPlan(
        day_index=2,
        date="2026-12-08",
        stops=[
            _make_stop("P1", "天安门广场", 540, 600, indoor=False, suggested_duration_min=60),
            _make_stop("M2", "国家博物馆", 620, 740, indoor=True, suggested_duration_min=120),
        ],
    )
    weather = [
        WeatherDay(date="2026-12-07", day_weather="晴", is_rainy=False),
        WeatherDay(date="2026-12-08", day_weather="小雨", is_rainy=True),
    ]
    violations = evaluate_itinerary(req, [day1, day2], weather)
    assert any(v.code == "CLOSED_ON_WEEKDAY" and v.poi_name == "故宫博物院" for v in violations)
    outside = [v for v in violations if v.code == "OUTSIDE_OPEN_WINDOW"]
    assert len(outside) == 1 and outside[0].poi_name == "早鸟馆"
    rain_v = [v for v in violations if v.code == "RAINY_OUTDOOR_CONFLICT"]
    assert (
        len(rain_v) == 1 and rain_v[0].severity == "warning" and rain_v[0].poi_name == "天安门广场"
    )


def test_budget_downgrade_drops_costly_non_must_when_no_cheaper_hotel_and_respects_impossible() -> (
    None
):
    req = TripRequest(
        destination="北京",
        days=2,
        start_date="2026-12-08",
        budget_cny=500,  # 1.15 * 500 = 575
        must_visit=["故宫博物院"],
    )
    hotel = GroundedPOI(
        poi_id="H1",
        name="标准酒店",
        city="北京",
        location=GeoPoint(lng=116.4, lat=39.9),
        category="hotel",
        estimated_cost_cny=300,
        price_confidence="high",
    )
    # 0 元低置信占位酒店不得被误选为“更低价酒店”
    unknown_price_hotel = GroundedPOI(
        poi_id="H_UNKNOWN",
        name="未知价格民宿",
        city="北京",
        location=GeoPoint(lng=116.4, lat=39.9),
        category="hotel",
        estimated_cost_cny=0,
        price_source="default_heuristic",
        price_confidence="low",
    )
    # 总花费 = 300(酒店) + 300(must故宫) + 250(非必去高价秀) + 120(非必去普通) = 970 > 575
    # 删掉非必去高价秀(250) -> 720 > 575；再删非必去普通(120) -> 600 > 575（但不能删 must 故宫）
    day = DayPlan(
        day_index=1,
        weekday=1,
        stops=[
            _make_stop(
                "MUST_1",
                "故宫博物院",
                540,
                660,
                estimated_cost_cny=300,
                price_confidence="high",
                priority=5,
            ),
            _make_stop(
                "OPT_HIGH",
                "高价演出",
                680,
                800,
                estimated_cost_cny=250,
                price_confidence="high",
                priority=4,
            ),
            _make_stop(
                "OPT_MID",
                "普通景点",
                820,
                920,
                estimated_cost_cny=120,
                price_confidence="high",
                priority=2,
            ),
            _make_stop(
                "OPT_FREE",
                "免费公园",
                940,
                1020,
                estimated_cost_cny=0,
                price_confidence="high",
                priority=1,
            ),
        ],
    )
    new_h, drop_ids, changed = suggest_budget_downgrade(
        req, [day], hotel, [hotel, unknown_price_hotel], []
    )
    assert changed is True
    assert new_h is not None and new_h.poi_id == "H1"
    assert drop_ids == {"OPT_HIGH", "OPT_MID"}
    assert "MUST_1" not in drop_ids
    assert "OPT_FREE" not in drop_ids  # 免费景点不该因预算被删

    # 仅保留必去高价景点 -> 不可降本，诚实返回 changed=False 且绝不删 must_visit
    day_only_must = DayPlan(
        day_index=1,
        weekday=0,
        stops=[
            _make_stop(
                "MUST_1",
                "故宫博物院",
                540,
                660,
                closed_weekdays=[0],
                estimated_cost_cny=300,
                price_confidence="high",
                priority=5,
            )
        ],
    )
    new_h2, drop_ids2, changed2 = suggest_budget_downgrade(req, [day_only_must], hotel, [hotel], [])
    assert changed2 is False
    assert drop_ids2 == set()
    assert new_h2 is not None and new_h2.poi_id == "H1"
    # 不可解周一闭馆仍诚实报告
    assert any(
        v.code == "CLOSED_ON_WEEKDAY" for v in evaluate_itinerary(req, [day_only_must], [], hotel)
    )


def test_budget_downgrade_combines_hotel_and_restaurant_before_dropping_scenic() -> None:
    req = TripRequest(
        destination="北京",
        days=2,
        start_date="2026-12-08",
        budget_cny=500,  # 1.15 * 500 = 575
    )
    hotel_exp = GroundedPOI(
        poi_id="H_EXP",
        name="贵酒店",
        city="北京",
        location=GeoPoint(lng=116.4, lat=39.9),
        category="hotel",
        estimated_cost_cny=450,
        price_confidence="high",
    )
    hotel_mid = GroundedPOI(
        poi_id="H_MID",
        name="中档酒店",
        city="北京",
        location=GeoPoint(lng=116.4, lat=39.9),
        category="hotel",
        estimated_cost_cny=380,
        price_confidence="high",
    )
    cheap_rest = GroundedPOI(
        poi_id="R_CHEAP",
        name="平价面馆",
        city="北京",
        location=GeoPoint(lng=116.4, lat=39.9),
        category="food",
        estimated_cost_cny=40,
        price_confidence="high",
    )
    # 初始花费: 450(酒店) + 250(高价餐厅) + 80(非必去景点) = 780 > 575
    # 换 H_MID(380) -> 710 > 575；再把 R_EXP(250) 换 R_CHEAP(40) -> 500 <= 575 -> 保留景点 S1
    day = DayPlan(
        day_index=1,
        weekday=1,
        stops=[
            _make_stop(
                "R_EXP",
                "高价烤鸭",
                700,
                780,
                category="food",
                meal_slot="lunch",
                estimated_cost_cny=250,
                price_confidence="high",
            ),
            _make_stop(
                "S1",
                "天坛",
                800,
                920,
                estimated_cost_cny=80,
                price_confidence="high",
                priority=4,
            ),
        ],
    )
    new_h, drop_ids, changed = suggest_budget_downgrade(
        req, [day], hotel_exp, [hotel_exp, hotel_mid], [cheap_rest]
    )
    assert changed is True
    assert new_h is not None and new_h.poi_id == "H_MID"
    assert "R_EXP" in drop_ids
    assert "S1" not in drop_ids


def test_budget_downgrade_scales_per_person_budget_and_multi_traveler_rooms() -> None:
    # 3 人同游 per_person=400 -> 有效总预算 1200 (1.15 倍红线 = 1380), days=2 -> 1 晚 * 2 间房
    req = TripRequest(
        destination="北京",
        days=2,
        start_date="2026-12-08",
        budget_cny=400,
        budget_scope="per_person",
        traveler_count=3,
        must_visit=["故宫博物院"],
    )
    hotel_exp = GroundedPOI(
        poi_id="H_EXP",
        name="高档酒店",
        city="北京",
        location=GeoPoint(lng=116.4, lat=39.9),
        category="hotel",
        estimated_cost_cny=600,  # 2间 * 1晚 = 1200
        price_confidence="high",
    )
    hotel_mid = GroundedPOI(
        poi_id="H_MID",
        name="舒适酒店",
        city="北京",
        location=GeoPoint(lng=116.4, lat=39.9),
        category="hotel",
        estimated_cost_cny=500,  # 2间 * 1晚 = 1000
        price_confidence="high",
    )
    # 总花费: 1200(酒店) + 60*3(故宫) + 120*3(非必去) = 1740 > 1380
    # 换酒店降到 1540 > 1380 -> 仍需删 OPT_1 降到 1180 <= 1380
    day = DayPlan(
        day_index=1,
        weekday=1,
        stops=[
            _make_stop(
                "MUST_1",
                "故宫博物院",
                540,
                660,
                estimated_cost_cny=60,
                price_confidence="high",
                priority=5,
            ),
            _make_stop(
                "OPT_1",
                "商业乐园",
                680,
                800,
                estimated_cost_cny=120,
                price_confidence="high",
                priority=2,
            ),
        ],
    )
    new_h, drop_ids, changed = suggest_budget_downgrade(
        req, [day], hotel_exp, [hotel_exp, hotel_mid], []
    )
    assert changed is True
    assert new_h is not None and new_h.poi_id == "H_MID"
    assert drop_ids == {"OPT_1"}
    assert "MUST_1" not in drop_ids


def test_budget_downgrade_filters_candidate_restaurants_by_dietary_restrictions() -> None:
    req = TripRequest(
        destination="北京",
        days=2,
        start_date="2026-12-08",
        budget_cny=500,  # 1.15 * 500 = 575
        dietary_restrictions=["不吃辣"],
    )
    hotel = GroundedPOI(
        poi_id="H1",
        name="标准酒店",
        city="北京",
        location=GeoPoint(lng=116.4, lat=39.9),
        category="hotel",
        estimated_cost_cny=300,
        price_confidence="high",
    )
    # 含违背“不吃辣”的低价川菜馆(30)与合规但更贵的淮扬菜(220)
    spicy_cheap = GroundedPOI(
        poi_id="R_SPICY",
        name="超辣川菜火锅",
        city="北京",
        location=GeoPoint(lng=116.4, lat=39.9),
        category="food",
        estimated_cost_cny=30,
        price_confidence="high",
    )
    mild_expensive = GroundedPOI(
        poi_id="R_MILD_EXP",
        name="精品淮扬菜",
        city="北京",
        location=GeoPoint(lng=116.4, lat=39.9),
        category="food",
        estimated_cost_cny=220,
        price_confidence="high",
    )
    # 初始花费: 300(酒店) + 200(合规餐厅) + 180(非必去景点) = 680 > 575
    day = DayPlan(
        day_index=1,
        weekday=1,
        stops=[
            _make_stop(
                "R_COMPLIANT",
                "清淡家常菜",
                700,
                760,
                category="food",
                meal_slot="lunch",
                estimated_cost_cny=200,
                price_confidence="high",
            ),
            _make_stop(
                "S_OPT",
                "高价乐园",
                800,
                920,
                estimated_cost_cny=180,
                price_confidence="high",
                priority=3,
            ),
        ],
    )
    # R_SPICY 必须被忌口过滤排除，不能误估算其省钱从而跳过删景点或误删合规餐厅 R_COMPLIANT
    new_h, drop_ids, changed = suggest_budget_downgrade(
        req, [day], hotel, [hotel], [spicy_cheap, mild_expensive]
    )
    assert changed is True
    assert new_h is not None and new_h.poi_id == "H1"
    assert drop_ids == {"S_OPT"}
    assert "R_COMPLIANT" not in drop_ids

    # 若候选池中存在既合规又低价的餐厅(50)，则应跳过 R_SPICY 选用合规低价餐厅替换并保留 S_OPT
    mild_cheap = GroundedPOI(
        poi_id="R_MILD_CHEAP",
        name="老北京素面馆",
        city="北京",
        location=GeoPoint(lng=116.4, lat=39.9),
        category="food",
        estimated_cost_cny=50,
        price_confidence="high",
    )
    new_h2, drop_ids2, changed2 = suggest_budget_downgrade(
        req, [day], hotel, [hotel], [spicy_cheap, mild_cheap]
    )
    assert changed2 is True
    assert new_h2 is not None and new_h2.poi_id == "H1"
    assert drop_ids2 == {"R_COMPLIANT"}
    assert "S_OPT" not in drop_ids2
