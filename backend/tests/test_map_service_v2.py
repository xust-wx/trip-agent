from __future__ import annotations

from pathlib import Path

import pytest

from trip_agent.core import Settings
from trip_agent.mcp_client import MapService
from trip_agent.schemas import GeoPoint, POICandidate


@pytest.mark.asyncio
async def test_mock_six_cities_hotels_restaurants_and_geocode(tmp_path: Path) -> None:
    service = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "m.db")))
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
    service = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "m2.db")))
    ok_dali, msg_dali = service.check_city_support("大理")
    assert ok_dali is False
    assert "离线 Mock" in msg_dali and "AMAP_API_KEY" in msg_dali

    ok_tokyo, msg_tokyo = service.check_city_support("东京")
    assert ok_tokyo is False
    assert "国内" in msg_tokyo


@pytest.mark.asyncio
async def test_search_around_returns_nearby_or_empty_safely(tmp_path: Path) -> None:
    service = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "m3.db")))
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
    service = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "m4.db")))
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


@pytest.mark.asyncio
async def test_grounding_similarity_and_category_gate_rejects_hallucinations(
    tmp_path: Path,
) -> None:
    service = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "m5.db")))

    # 反例 1：相似前缀但不同景点（“西湖梦幻水上乐园”不应被错锚定为“西湖风景名胜区”）
    fake_westlake = await service.ground_candidate(
        POICandidate(name="西湖梦幻水上乐园", category="scenic"), city="杭州"
    )
    assert fake_westlake is None

    # 反例 2：“故宫太空游乐场”不应被错锚定为“故宫博物院”
    fake_gugong = await service.ground_candidate(
        POICandidate(name="故宫太空游乐场", category="scenic"), city="北京"
    )
    assert fake_gugong is None

    # 反例 3：类别不一致（景点候选不得命中酒店）
    hotel_as_scenic = await service.ground_candidate(
        POICandidate(name="北京王府井希尔顿酒店", category="scenic"), city="北京"
    )
    assert hotel_as_scenic is None

    # 正例：合法简称、别名、带店名餐厅、精确名称应通过门禁
    assert (
        await service.ground_candidate(POICandidate(name="故宫", category="museum"), "北京")
    ) is not None
    assert (
        await service.ground_candidate(POICandidate(name="西湖", category="scenic"), "杭州")
    ) is not None
    assert (
        await service.ground_candidate(POICandidate(name="兵马俑", category="museum"), "西安")
    ) is not None
    assert (
        await service.ground_candidate(POICandidate(name="四季民福烤鸭", category="food"), "北京")
    ) is not None


@pytest.mark.asyncio
async def test_hotel_lowest_price_fallback_tier_and_dual_links(tmp_path: Path) -> None:
    service = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "m6.db")))

    # 1. Mock 酒店生成搜索式高德链接 + 携程查价链接
    mock_hotels = await service.search_category_pois("杭州", category="hotel", limit=2)
    assert len(mock_hotels) >= 1
    assert mock_hotels[0].detail_url.startswith("https://ditu.amap.com/search?query=")
    assert mock_hotels[0].booking_url.startswith("https://hotels.ctrip.com/hotels/list?")
    assert "cityId=17" in mock_hotels[0].booking_url
    assert "searchWord=" in mock_hotels[0].booking_url
    assert "directSearch=1" in mock_hotels[0].booking_url
    assert "old=1" in mock_hotels[0].booking_url

    # 2. 真实 amap_mcp 酒店：提取 lowest_price="158.00" -> 高可信核验价 + place/{poi_id}
    amap_service = MapService(
        settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "m7.db"))
    )
    object.__setattr__(amap_service.provider, "provider_name", "amap_mcp")

    hotel_with_lowest = await amap_service._raw_to_grounded(
        {
            "poi_id": "B0FFFAKA5A",
            "name": "柠莱酒店(杭州店)",
            "city": "杭州市",
            "location": "120.337429,30.319321",
            "type": "住宿服务;宾馆酒店;三星级宾馆",
            "rating": "4.0",
            "lowest_price": "158.00",
            "cost": "",
        },
        city="杭州",
        fallback_category="hotel",
    )
    assert hotel_with_lowest is not None
    assert hotel_with_lowest.estimated_cost_cny == 158.0
    assert hotel_with_lowest.price_source == "amap_verified"
    assert hotel_with_lowest.price_confidence == "high"
    assert hotel_with_lowest.detail_url == "https://ditu.amap.com/place/B0FFFAKA5A"
    assert hotel_with_lowest.booking_url.startswith("https://hotels.ctrip.com/hotels/list?")
    assert "cityId=17" in hotel_with_lowest.booking_url
    assert "searchWord=" in hotel_with_lowest.booking_url
    assert "directSearch=1" in hotel_with_lowest.booking_url
    assert "old=1" in hotel_with_lowest.booking_url

    # 3. 高德无价格酒店：按评分/星级给出低置信档位估价（绝不显示 ¥0）
    hotel_no_price = await amap_service._raw_to_grounded(
        {
            "poi_id": "B0FFHPZQLT",
            "name": "海岸假日酒店(杭州西湖河坊街店)",
            "city": "杭州市",
            "location": "120.169023,30.243047",
            "type": "住宿服务;宾馆酒店;宾馆酒店",
            "rating": "4.6",
            "lowest_price": "",
            "cost": "",
        },
        city="杭州",
        fallback_category="hotel",
    )
    assert hotel_no_price is not None
    assert hotel_no_price.estimated_cost_cny > 0
    assert hotel_no_price.price_source == "default_heuristic"
    assert hotel_no_price.price_confidence == "low"

    # 4. 免费景点仍保持 0.0 且不生成携程酒店查价链接
    free_scenic = await amap_service._raw_to_grounded(
        {
            "poi_id": "B023B0427A",
            "name": "断桥残雪",
            "city": "杭州市",
            "location": "120.151111,30.258888",
            "type": "风景名胜;风景名胜;风景名胜",
            "cost": "0.00",
        },
        city="杭州",
        fallback_category="scenic",
    )
    assert free_scenic is not None
    assert free_scenic.estimated_cost_cny == 0.0
    assert free_scenic.detail_url == "https://ditu.amap.com/place/B023B0427A"
    assert free_scenic.booking_url == ""
