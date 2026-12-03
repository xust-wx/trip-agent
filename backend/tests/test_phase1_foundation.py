from __future__ import annotations

from pathlib import Path

import pytest

from trip_agent.core import Settings, SQLiteCache
from trip_agent.mcp_client import MapService
from trip_agent.schemas import GeoPoint, POICandidate, TimeWindow


def test_geopoint_haversine_distance() -> None:
    # 故宫 -> 颐和园 直线距离约 13.8 km
    gugong = GeoPoint.from_amap_str("116.397026,39.918058")
    yiheyuan = GeoPoint.from_amap_str("116.275473,39.999982")
    dist_km = gugong.haversine_km(yiheyuan)
    assert 12.0 < dist_km < 16.0


def test_time_window_validation() -> None:
    tw = TimeWindow.from_hhmm("08:30", "17:00")
    assert tw.open_minute == 510
    assert tw.close_minute == 1020
    assert tw.to_hhmm_str() == "08:30-17:00"

    with pytest.raises(ValueError):
        TimeWindow.from_hhmm("18:00", "09:00")


@pytest.mark.asyncio
async def test_sqlite_cache_hit_and_stats(tmp_path: Path) -> None:
    cache = SQLiteCache(tmp_path / "test_cache.db", default_ttl=300)
    payload = {"city": "北京", "keywords": "故宫"}

    assert await cache.get("poi_search", payload) is None
    assert cache.stats.misses == 1
    assert cache.stats.hits == 0

    await cache.set("poi_search", payload, [{"poi_id": "123"}])
    hit = await cache.get("poi_search", payload)
    assert hit == [{"poi_id": "123"}]
    assert cache.stats.hits == 1
    assert cache.stats.hit_rate == pytest.approx(0.5)


@pytest.mark.asyncio
async def test_map_service_auto_mock_grounding_and_matrix(tmp_path: Path) -> None:
    settings = Settings(
        amap_api_key="",
        amap_mode="auto",
        cache_db_path=str(tmp_path / "map_cache.db"),
    )
    service = MapService(settings=settings)
    assert service.mode == "mock"

    candidates = [
        POICandidate(name="故宫", category="museum", priority=5, suggested_duration_min=180),
        POICandidate(name="天坛公园", category="scenic", priority=4, suggested_duration_min=120),
        POICandidate(name="颐和园", category="nature", priority=4, suggested_duration_min=180),
        # 故意混入一个虚构的幻觉景点，验证 Grounding 过滤
        POICandidate(name="北京海底亚特兰蒂斯太空城堡", category="scenic", priority=3),
    ]

    grounded = await service.ground_candidates(candidates, city="北京")
    names = {p.name for p in grounded}
    assert "故宫博物院" in names
    assert "天坛公园" in names
    assert "颐和园" in names
    assert len(grounded) == 3  # 幻觉 POI 被成功过滤

    # 验证博物馆周一闭馆字段
    gugong = next(p for p in grounded if p.name == "故宫博物院")
    assert 0 in gugong.closed_weekdays
    assert gugong.open_window.to_hhmm_str() == "08:30-17:00"

    # 验证 N x N 真实通行矩阵与缓存命中
    dist_mat, dur_mat = await service.build_travel_matrix(grounded, mode="transit")
    assert len(dist_mat) == 3 and len(dist_mat[0]) == 3
    assert dist_mat[0][0] == 0 and dur_mat[0][0] == 0
    assert dist_mat[0][1] > 0 and dur_mat[0][1] > 0

    # 第二次构建矩阵应 100% 命中缓存
    prev_hits = service.cache.stats.hits
    await service.build_travel_matrix(grounded, mode="transit")
    assert service.cache.stats.hits - prev_hits == 3
