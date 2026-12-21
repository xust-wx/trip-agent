from __future__ import annotations

import math
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from trip_agent.core import Settings
from trip_agent.mcp_client import MapService
from trip_agent.mcp_client.amap_mcp import AMapAPIError
from trip_agent.optimizer.hotel_anchor import (
    rank_hotels_by_centroid,
    select_or_enrich_hotels,
    weighted_geo_centroid,
)
from trip_agent.schemas import GeoPoint, GroundedPOI


def _make_poi(
    pid: str, name: str, lng: float, lat: float, priority: int = 3, **kw: object
) -> GroundedPOI:
    return GroundedPOI(
        poi_id=pid,
        name=name,
        city="北京",
        location=GeoPoint(lng=lng, lat=lat),
        priority=priority,
        **kw,  # type: ignore[arg-type]
    )


def test_weighted_centroid_and_hotel_ranking() -> None:
    pois = [
        _make_poi("P1", "故宫", 116.397, 39.918, priority=5),
        _make_poi("P2", "天安门", 116.397, 39.904, priority=5),
        _make_poi("P3", "颐和园", 116.275, 40.000, priority=1),
    ]
    c = weighted_geo_centroid(pois)
    # 高优先级在市中心，重心应明显靠近故宫而非颐和园
    assert c.haversine_km(pois[0].location) < 3.0

    near_h = _make_poi(
        "H1", "近处酒店", 116.405, 39.914, category="hotel", rating=4.8, estimated_cost_cny=450
    )
    far_h = _make_poi(
        "H2", "郊区酒店", 116.200, 40.080, category="hotel", rating=4.9, estimated_cost_cny=450
    )
    ranked, min_km = rank_hotels_by_centroid([far_h, near_h], pois)
    assert ranked[0].poi_id == "H1"
    assert min_km < 2.0


def test_weighted_centroid_rejects_empty_pois() -> None:
    with pytest.raises(ValueError):
        weighted_geo_centroid([])


def test_rank_hotels_empty_and_budget_scope() -> None:
    pois = [_make_poi("P1", "故宫", 116.397, 39.918, priority=5)]
    empty_ranked, empty_min = rank_hotels_by_centroid([], pois)
    assert empty_ranked == []
    assert math.isinf(empty_min)

    # 两家酒店同在核心区 1km 内，预算紧张 vs 人均预算放缩
    luxury = _make_poi(
        "H_LUX", "奢华酒店", 116.399, 39.918, category="hotel", rating=4.9, estimated_cost_cny=900
    )
    value = _make_poi(
        "H_VAL", "舒适酒店", 116.404, 39.918, category="hotel", rating=4.6, estimated_cost_cny=380
    )
    # 3天(2晚) 总预算 2000 -> 单晚住宿指引约 400 元，奢华酒店严重超支应排在后面
    ranked_total, _ = rank_hotels_by_centroid(
        [luxury, value],
        pois,
        budget_cny=2000,
        days=3,
        budget_scope="total",
        traveler_count=3,
    )
    assert ranked_total[0].poi_id == "H_VAL"

    # per_person=2000 且 3 人同行 -> 有效总预算 6000（约 1200/晚），两家均在预算内，近且高分者胜出
    ranked_per_person, _ = rank_hotels_by_centroid(
        [value, luxury],
        pois,
        budget_cny=2000,
        days=3,
        budget_scope="per_person",
        traveler_count=3,
    )
    assert ranked_per_person[0].poi_id == "H_LUX"


@pytest.mark.asyncio
async def test_select_or_enrich_hotels_triggers_around_search_when_over_6km(
    tmp_path: Path,
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "h.db")))
    pois = [_make_poi("P1", "故宫", 116.397, 39.918, priority=5)]
    far_only = [
        _make_poi(
            "H_FAR",
            "远郊酒店",
            116.150,
            40.100,
            category="hotel",
            rating=4.9,
            estimated_cost_cny=500,
        )
    ]
    enriched = await select_or_enrich_hotels(svc, pois, far_only, city="北京", days=3)
    # 距重心 > 6km 触发周边补查后，应找到故宫 6km 内的 Mock 酒店并排在远郊酒店之前
    assert len(enriched) >= 2
    assert enriched[0].poi_id != "H_FAR"


@pytest.mark.asyncio
async def test_select_or_enrich_hotels_skips_around_search_within_6km(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "h2.db")))
    spy_around = AsyncMock(wraps=svc.search_around)
    svc.search_around = spy_around  # type: ignore[method-assign]

    pois = [_make_poi("P1", "故宫", 116.397, 39.918, priority=5)]
    near_hotel = _make_poi(
        "H_NEAR",
        "王府井酒店",
        116.410,
        39.915,
        category="hotel",
        rating=4.7,
        estimated_cost_cny=480,
    )
    result = await select_or_enrich_hotels(svc, pois, [near_hotel], city="北京", days=2)
    assert [h.poi_id for h in result] == ["H_NEAR"]
    spy_around.assert_not_awaited()


@pytest.mark.asyncio
async def test_select_or_enrich_hotels_handles_empty_candidates_and_empty_pois(
    tmp_path: Path,
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "h3.db")))
    pois = [_make_poi("P1", "故宫", 116.397, 39.918, priority=5)]
    enriched = await select_or_enrich_hotels(svc, pois, [], city="北京", days=2)
    assert len(enriched) >= 1
    assert all(h.category == "hotel" for h in enriched)

    # pois 为空时不触发 search_around，直接返回有序候选酒店
    spy_around = AsyncMock(wraps=svc.search_around)
    svc.search_around = spy_around  # type: ignore[method-assign]
    h1 = _make_poi(
        "H1", "酒店1", 116.405, 39.914, category="hotel", rating=4.5, estimated_cost_cny=400
    )
    res_no_pois = await select_or_enrich_hotels(svc, [], [h1], city="北京", days=2)
    assert [h.poi_id for h in res_no_pois] == ["H1"]
    spy_around.assert_not_awaited()


@pytest.mark.asyncio
async def test_select_or_enrich_hotels_degrades_on_around_and_detail_errors(
    tmp_path: Path,
) -> None:
    pois = [_make_poi("P1", "故宫", 116.397, 39.918, priority=5)]
    far_hotel = _make_poi(
        "H_FAR",
        "远郊酒店",
        116.150,
        40.100,
        category="hotel",
        rating=4.9,
        estimated_cost_cny=500,
    )

    # 1. search_around 抛出瞬态异常时降级保留现有候选
    svc_around_fail = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "h_fail1.db"))
    )
    svc_around_fail.search_around = AsyncMock(  # type: ignore[method-assign]
        side_effect=AMapAPIError("rate limited")
    )
    res_around_fail = await select_or_enrich_hotels(
        svc_around_fail, pois, [far_hotel], city="北京", days=3
    )
    assert [h.poi_id for h in res_around_fail] == ["H_FAR"]

    # 2. search_around 成功但某家酒店 get_poi_detail 抛异常时，跳过失败项并保留其余成功对齐酒店
    svc_detail_fail = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "h_fail2.db"))
    )
    orig_get_detail = svc_detail_fail.get_poi_detail
    failed_once = False

    async def flaky_get_detail(poi_id: str) -> dict[str, object] | None:
        nonlocal failed_once
        if not failed_once:
            failed_once = True
            raise AMapAPIError("detail timeout")
        return await orig_get_detail(poi_id)

    svc_detail_fail.get_poi_detail = flaky_get_detail  # type: ignore[method-assign]
    res_detail_fail = await select_or_enrich_hotels(
        svc_detail_fail, pois, [far_hotel], city="北京", days=3
    )
    assert failed_once
    assert len(res_detail_fail) >= 2
    assert res_detail_fail[0].poi_id != "H_FAR"
    # 存在 <=10km 城区酒店时硬淘汰 >10km 远郊酒店
    assert all(h.poi_id != "H_FAR" for h in res_detail_fail)


def test_clustering_avoids_closed_monday_and_assigns_indoor_to_rainy_day() -> None:
    from trip_agent.optimizer.clustering import DayContext, cluster_pois_into_days

    pois = [
        _make_poi(
            "M1",
            "故宫博物院",
            116.397,
            39.918,
            priority=5,
            category="museum",
            closed_weekdays=[0],
            indoor=True,
            suggested_duration_min=180,
        ),
        _make_poi(
            "M2",
            "国家博物馆",
            116.401,
            39.905,
            priority=4,
            category="museum",
            closed_weekdays=[0],
            indoor=True,
            suggested_duration_min=150,
        ),
        _make_poi(
            "O1",
            "颐和园",
            116.275,
            40.000,
            priority=4,
            category="nature",
            indoor=False,
            suggested_duration_min=180,
        ),
        _make_poi(
            "O2",
            "圆明园",
            116.300,
            40.008,
            priority=3,
            category="nature",
            indoor=False,
            suggested_duration_min=150,
        ),
        _make_poi(
            "I1",
            "798艺术区",
            116.496,
            39.984,
            priority=3,
            category="museum",
            indoor=True,
            suggested_duration_min=120,
        ),
    ]
    # Day 1: 周一晴天; Day 2: 周二大雨
    days = [
        DayContext(day_index=1, date="2026-12-07", weekday=0, is_rainy=False),
        DayContext(day_index=2, date="2026-12-08", weekday=1, is_rainy=True),
    ]
    buckets = cluster_pois_into_days(pois, days, pace="balanced")
    assert len(buckets) == 2
    day1_ids = {p.poi_id for p in buckets[0]}
    day2_ids = {p.poi_id for p in buckets[1]}
    # 周一闭馆的 M1/M2 绝不能分到 Day 1（周一）
    assert "M1" not in day1_ids and "M2" not in day1_ids
    # 户外公园 O1/O2 应优先分到晴天 Day 1，室内博物馆分到雨天 Day 2
    assert "O1" in day1_ids and "O2" in day1_ids
    assert "M1" in day2_ids


def test_clustering_edge_cases_empty_and_single_day_and_fewer_pois() -> None:
    from trip_agent.optimizer.clustering import (
        PACE_CAPACITY_MIN,
        DayContext,
        cluster_pois_into_days,
    )

    assert PACE_CAPACITY_MIN == {"relaxed": 330, "balanced": 420, "intensive": 510}

    days = [
        DayContext(day_index=1, date="2026-12-07", weekday=0),
        DayContext(day_index=2, date="2026-12-08", weekday=1),
        DayContext(day_index=3, date="2026-12-09", weekday=2),
    ]
    assert cluster_pois_into_days([], days) == [[], [], []]

    p1 = _make_poi("P1", "故宫博物院", 116.397, 39.918, closed_weekdays=[0, 1], indoor=True)
    p2 = _make_poi("P2", "天坛公园", 116.410, 39.882, indoor=False)
    assert cluster_pois_into_days([p1, p2], []) == []

    single = cluster_pois_into_days([p1, p2], [days[0]])
    assert len(single) == 1
    assert [p.poi_id for p in single[0]] == ["P1", "P2"]

    # 景点少于天数：唯一景点的闭馆日为周一、周二，只能落到周三（Day 3）
    fewer = cluster_pois_into_days([p1], days)
    assert len(fewer) == 3
    assert [p.poi_id for p in fewer[2]] == ["P1"]
    assert fewer[0] == [] and fewer[1] == []


def test_clustering_capacity_balancing_across_relaxed_and_intensive_paces() -> None:
    from trip_agent.optimizer.clustering import DayContext, cluster_pois_into_days

    # 同一片区 4 个各 140 min 的景点（总 560 min），2 天游玩
    pois = [
        _make_poi("A1", "景点1", 116.400, 39.910, suggested_duration_min=140, priority=4),
        _make_poi("A2", "景点2", 116.403, 39.912, suggested_duration_min=140, priority=4),
        _make_poi("A3", "景点3", 116.406, 39.914, suggested_duration_min=140, priority=3),
        _make_poi("A4", "景点4", 116.409, 39.916, suggested_duration_min=140, priority=3),
    ]
    days = [
        DayContext(day_index=1, date="2026-12-08", weekday=1),
        DayContext(day_index=2, date="2026-12-09", weekday=2),
    ]
    # relaxed 上限 330 min，必须平衡拆分为 2+2（每日 280 min <= 330）
    relaxed_buckets = cluster_pois_into_days(pois, days, pace="relaxed")
    relaxed_loads = [sum(p.suggested_duration_min for p in b) for b in relaxed_buckets]
    assert relaxed_loads == [280, 280]

    # 若仅 3 个景点共 420 min（每点 140），relaxed (330) 不能把 3 点全塞一天，而必须拆成 280/140
    three_pois = pois[:3]
    relaxed_three = cluster_pois_into_days(three_pois, days, pace="relaxed")
    assert all(sum(p.suggested_duration_min for p in b) <= 330 for b in relaxed_three)

    # intensive 上限 510 min，再加更紧凑的两个远近片区（西 3 点共 450 vs 东 1 点 120）
    cluster_pois = [
        _make_poi("W1", "西1", 116.270, 40.000, suggested_duration_min=150, priority=4),
        _make_poi("W2", "西2", 116.273, 40.002, suggested_duration_min=150, priority=4),
        _make_poi("W3", "西3", 116.276, 40.004, suggested_duration_min=150, priority=3),
        _make_poi("E1", "东1", 116.520, 39.910, suggested_duration_min=120, priority=4),
    ]
    intensive_buckets = cluster_pois_into_days(cluster_pois, days, pace="intensive")
    intensive_loads = [sum(p.suggested_duration_min for p in b) for b in intensive_buckets]
    # 西部 3 点 450 <= 510 应可聚在同一天，而不把西点拆去东边
    assert sorted(intensive_loads) == [120, 450]
    # 同组点在 relaxed (330) 下必然拆分不超 330
    relaxed_split = cluster_pois_into_days(cluster_pois, days, pace="relaxed")
    assert all(sum(p.suggested_duration_min for p in b) <= 330 for b in relaxed_split)


def test_clustering_respects_indoor_only_days() -> None:
    from trip_agent.optimizer.clustering import DayContext, cluster_pois_into_days

    pois = [
        _make_poi("IN1", "首都博物馆", 116.342, 39.906, indoor=True, suggested_duration_min=150),
        _make_poi("IN2", "自然博物馆", 116.399, 39.882, indoor=True, suggested_duration_min=150),
        _make_poi("OUT1", "奥森公园", 116.392, 40.015, indoor=False, suggested_duration_min=180),
        _make_poi("OUT2", "香山公园", 116.188, 39.991, indoor=False, suggested_duration_min=180),
    ]
    # 两天均晴，但 Day 1 被用户标记为 indoor_only=True
    days = [
        DayContext(day_index=1, date="2026-12-08", weekday=1, is_rainy=False, indoor_only=True),
        DayContext(day_index=2, date="2026-12-09", weekday=2, is_rainy=False, indoor_only=False),
    ]
    buckets = cluster_pois_into_days(pois, days, pace="balanced")
    assert {p.poi_id for p in buckets[0]} == {"IN1", "IN2"}
    assert {p.poi_id for p in buckets[1]} == {"OUT1", "OUT2"}


def test_clustering_uses_duration_matrix_min_over_haversine() -> None:
    from trip_agent.optimizer.clustering import DayContext, cluster_pois_into_days

    # P0 与 P1 地理很近（~1km），但矩阵中隔江绕行需要 95 min；P0 与 P2 地理略远但地铁仅 6 min
    pois = [
        _make_poi("P0", "北岸甲", 116.400, 39.900, priority=5, suggested_duration_min=150),
        _make_poi("P1", "南岸乙", 116.408, 39.900, priority=3, suggested_duration_min=150),
        _make_poi("P2", "北岸丙", 116.460, 39.900, priority=4, suggested_duration_min=150),
        _make_poi("P3", "南岸丁", 116.468, 39.900, priority=3, suggested_duration_min=150),
    ]
    # 矩阵：(P0, P2)=6, (P1, P3)=6, 跨岸全部 95 min
    dur_matrix = [
        [0, 95, 6, 95],
        [95, 0, 95, 6],
        [6, 95, 0, 95],
        [95, 6, 95, 0],
    ]
    days = [
        DayContext(day_index=1, date="2026-12-08", weekday=1),
        DayContext(day_index=2, date="2026-12-09", weekday=2),
    ]
    buckets = cluster_pois_into_days(pois, days, pace="balanced", duration_matrix_min=dur_matrix)
    groups = [frozenset(p.poi_id for p in b) for b in buckets]
    assert frozenset({"P0", "P2"}) in groups
    assert frozenset({"P1", "P3"}) in groups


def test_clustering_preserves_must_visit_names_and_prioritizes_valid_day() -> None:
    from trip_agent.optimizer.clustering import DayContext, cluster_pois_into_days

    # 两个都在周一闭馆的博物馆竞争周二仅有 240 min 余量；"故宫"在 must_visit_names 中应优先保在周二
    pois = [
        _make_poi(
            "M_MUST",
            "故宫博物院",
            116.397,
            39.918,
            priority=3,
            closed_weekdays=[0],
            indoor=True,
            suggested_duration_min=180,
        ),
        _make_poi(
            "M_OPT",
            "首都博物馆",
            116.342,
            39.906,
            priority=4,
            closed_weekdays=[0],
            indoor=True,
            suggested_duration_min=180,
        ),
        _make_poi(
            "O1",
            "景山公园",
            116.396,
            39.926,
            priority=4,
            indoor=False,
            suggested_duration_min=120,
        ),
    ]
    days = [
        DayContext(day_index=1, date="2026-12-07", weekday=0),
        DayContext(day_index=2, date="2026-12-08", weekday=1),
    ]
    buckets = cluster_pois_into_days(
        pois,
        days,
        pace="relaxed",
        must_visit_names=["故宫"],
    )
    all_ids = {p.poi_id for b in buckets for p in b}
    assert all_ids == {"M_MUST", "M_OPT", "O1"}
    day2_ids = {p.poi_id for p in buckets[1]}
    assert "M_MUST" in day2_ids


def test_clustering_2swap_resolves_cross_cluster_weekday_and_rain_conflicts() -> None:
    from trip_agent.optimizer.clustering import DayContext, cluster_pois_into_days

    # 西片区(W_IN 周一闭馆+室内, W_OUT 户外) 与 东片区(E_IN 周一闭馆+室内, E_OUT 户外)
    # 纯地理聚类会把西放一簇、东放一簇，必然冲突；唯有跨片区 2-Swap 才能实现 0 违约
    pois = [
        _make_poi(
            "W_IN",
            "西区博物馆",
            116.275,
            40.000,
            priority=4,
            closed_weekdays=[0],
            indoor=True,
            suggested_duration_min=160,
        ),
        _make_poi(
            "W_OUT",
            "西区公园",
            116.277,
            40.002,
            priority=4,
            indoor=False,
            suggested_duration_min=160,
        ),
        _make_poi(
            "E_IN",
            "东区美术馆",
            116.500,
            39.920,
            priority=4,
            closed_weekdays=[0],
            indoor=True,
            suggested_duration_min=160,
        ),
        _make_poi(
            "E_OUT",
            "东区湿地",
            116.502,
            39.922,
            priority=4,
            indoor=False,
            suggested_duration_min=160,
        ),
    ]
    days = [
        DayContext(day_index=1, date="2026-12-07", weekday=0, is_rainy=False),
        DayContext(day_index=2, date="2026-12-08", weekday=1, is_rainy=True),
    ]
    buckets = cluster_pois_into_days(pois, days, pace="relaxed")
    assert {p.poi_id for p in buckets[0]} == {"W_OUT", "E_OUT"}
    assert {p.poi_id for p in buckets[1]} == {"W_IN", "E_IN"}
    # 完全确定性校验
    buckets_repeat = cluster_pois_into_days(pois, days, pace="relaxed")
    assert [[p.poi_id for p in b] for b in buckets] == [
        [p.poi_id for p in b] for b in buckets_repeat
    ]


def test_clustering_respects_day_end_minute_capacity_and_is_fast() -> None:
    import time

    from trip_agent.optimizer.clustering import DayContext, cluster_pois_into_days

    pois = [
        _make_poi(
            f"P{i}",
            f"景点{i}",
            116.35 + (i % 5) * 0.03,
            39.88 + (i // 5) * 0.03,
            priority=5 - (i % 4),
            suggested_duration_min=90,
            indoor=(i % 2 == 0),
        )
        for i in range(20)
    ]
    # 最后一天为返程日，14:30 截断（day_end_minute=870）
    days = [
        DayContext(day_index=1, date="2026-12-07", weekday=0),
        DayContext(day_index=2, date="2026-12-08", weekday=1, is_rainy=True),
        DayContext(day_index=3, date="2026-12-09", weekday=2),
        DayContext(day_index=4, date="2026-12-10", weekday=3),
        DayContext(day_index=5, date="2026-12-11", weekday=4, day_end_minute=870),
    ]
    t0 = time.perf_counter()
    buckets = cluster_pois_into_days(pois, days, pace="balanced")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert elapsed_ms < 200.0
    assert sum(len(b) for b in buckets) == 20
    # 返程短日分配时长应小于普通全天最大时长（不给返程半天硬塞超量景点）
    day5_dur = sum(p.suggested_duration_min for p in buckets[4])
    assert day5_dur <= 270


def test_clustering_must_visit_beats_higher_priority_optional_on_conflict() -> None:
    from trip_agent.optimizer.clustering import DayContext, cluster_pois_into_days

    # 两户外景点各 300 min，晴天 Day 1 容量 330，被迫有一点落去大雨 Day 2
    # 即使 O_OPT 的 priority=5 高于 O_MUST 的 priority=2，must_visit_names 仍保住 O_MUST 在晴天
    o_opt = _make_poi(
        "O_OPT",
        "非必去公园",
        116.397,
        39.918,
        priority=5,
        indoor=False,
        suggested_duration_min=300,
    )
    o_must = _make_poi(
        "O_MUST",
        "颐和园风景区",
        116.275,
        40.000,
        priority=2,
        indoor=False,
        suggested_duration_min=300,
    )
    days = [
        DayContext(day_index=1, date="2026-12-08", weekday=1, is_rainy=False),
        DayContext(day_index=2, date="2026-12-09", weekday=2, is_rainy=True),
    ]
    buckets = cluster_pois_into_days(
        [o_opt, o_must],
        days,
        pace="relaxed",
        must_visit_names=["颐和园"],
    )
    assert {p.poi_id for p in buckets[0]} == {"O_MUST"}
    assert {p.poi_id for p in buckets[1]} == {"O_OPT"}


def test_clustering_2swap_works_when_single_move_is_blocked_by_capacity() -> None:
    from trip_agent.optimizer.clustering import _repair_via_move_and_2swap

    # 4 个 300 min 景点分 2 天（cap=330），初始 Day 0={0,1}(indoor)、Day 1={2,3}(outdoor)
    # 其中 Day 0 晴天、Day 1 雨天（compat: indoor 在 Day 1 为 -40，outdoor 在 Day 1 为 +3000）
    # 单点 Move 会让目标天负荷 600->900（超容惩罚增 15000+ >> 3000），唯有 2-Swap 能解开
    dur = [300, 300, 300, 300]
    day_caps = [330, 330]
    target_loads = [600.0, 600.0]
    compat = [
        [0.0, -40.0],
        [0.0, -40.0],
        [0.0, 3000.0],
        [0.0, 3000.0],
    ]
    travel = [[0.0] * 4 for _ in range(4)]
    repaired = _repair_via_move_and_2swap(
        [[0, 1], [2, 3]],
        num_pois=4,
        dur=dur,
        day_caps=day_caps,
        target_loads=target_loads,
        compat=compat,
        travel=travel,
    )
    assert repaired == [[2, 3], [0, 1]]


def test_clustering_rejects_invalid_pace() -> None:
    from trip_agent.optimizer.clustering import DayContext, cluster_pois_into_days

    pois = [_make_poi("P1", "故宫博物院", 116.397, 39.918)]
    days = [DayContext(day_index=1, date="2026-12-08", weekday=1)]
    with pytest.raises(ValueError, match="Unsupported pace mode"):
        cluster_pois_into_days(pois, days, pace="invalid")  # type: ignore[arg-type]
