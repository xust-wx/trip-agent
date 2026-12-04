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
    assert any(h.poi_id == "H_FAR" for h in res_detail_fail)
