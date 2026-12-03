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


@pytest.mark.asyncio
async def test_amap_null_pois_list_biz_ext_and_compound_hotel_keywords(tmp_path: Path) -> None:
    service = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "m4.db"))
    )
    ok_empty, _ = service.check_city_support("   ")
    assert ok_empty is False

    hotels_compound = await service.search_category_pois(
        "北京", category="hotel", keywords="高分舒适", limit=3
    )
    assert len(hotels_compound) >= 2

    hubs_xm = await service.search_poi("交通枢纽", "厦门")
    assert len(hubs_xm) >= 1

    # 验证高德真实返回中 business=None, biz_ext=[], raw.biz_ext.cost 嵌套结构不会抛 AttributeError
    weird_raw = {
        "poi_id": "",
        "name": "测试景点",
        "city": "北京",
        "location": "116.397026,39.918058",
        "type": "风景名胜;公园",
        "business": None,
        "biz_ext": [],
        "raw": {"biz_ext": {"cost": "88.0", "rating": "4.7", "open_time": "08:00-17:30"}},
    }
    grounded = await service._raw_to_grounded(weird_raw, city="北京")
    assert grounded is not None
    assert grounded.estimated_cost_cny == 88.0
    assert grounded.price_source == "amap_verified"
    assert grounded.rating == 4.7
