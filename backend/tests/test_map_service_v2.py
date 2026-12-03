from __future__ import annotations

from pathlib import Path

import pytest

from trip_agent.core import Settings
from trip_agent.mcp_client import MapService
from trip_agent.schemas import GeoPoint


@pytest.mark.asyncio
async def test_mock_six_cities_hotels_restaurants_and_geocode(tmp_path: Path) -> None:
    service = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "m.db"))
    )
    for city in ["北京", "杭州", "成都", "西安", "厦门", "上海"]:
        ok, msg = service.check_city_support(city)
        assert ok is True and msg == ""
        center = await service.geocode_city(city)
        assert center is not None
        scenics = await service.search_category_pois(city, category="scenic", limit=8)
        hotels = await service.search_category_pois(city, category="hotel", limit=5)
        foods = await service.search_category_pois(city, category="food", limit=5)
        assert len(scenics) >= 6, f"{city} missing mock scenics"
        assert len(hotels) >= 3, f"{city} missing mock hotels"
        assert len(foods) >= 4, f"{city} missing mock restaurants"
        assert all(
            h.category == "hotel"
            and h.price_source == "amap_verified"
            and h.price_confidence == "high"
            and h.estimated_cost_cny > 0
            for h in hotels
        )


@pytest.mark.asyncio
async def test_mock_unsupported_and_foreign_city_messages(tmp_path: Path) -> None:
    service = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "m2.db"))
    )
    ok_dali, msg_dali = service.check_city_support("大理")
    assert ok_dali is False
    assert "离线 Mock" in msg_dali and "AMAP_API_KEY" in msg_dali

    ok_tokyo, msg_tokyo = service.check_city_support("东京")
    assert ok_tokyo is False
    assert "国内" in msg_tokyo


@pytest.mark.asyncio
async def test_search_around_returns_nearby_or_empty_safely(tmp_path: Path) -> None:
    service = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "m3.db"))
    )
    hits = await service.search_around(
        GeoPoint(lng=116.397, lat=39.918), keywords="酒店", radius_m=5000
    )
    assert len(hits) >= 1

    empty = await service.search_around(
        GeoPoint(lng=125.0, lat=20.0), keywords="酒店", radius_m=1000
    )
    assert empty == []
