from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from trip_agent.agent.nodes_plan_synth import _build_synthesizer_prompt, synthesizer
from trip_agent.agent.nodes_workers import (
    _sources_from_search,
    build_logistics_advice,
    worker_pois,
    worker_restaurants,
)
from trip_agent.agent.state import (
    CandidatePOIList,
    CandidateRestaurantList,
    GraphDependencies,
    TripGraphState,
)
from trip_agent.core import Settings, SQLiteCache
from trip_agent.llm import create_llm_client
from trip_agent.mcp_client import MapService, is_valid_hotel_poi
from trip_agent.mcp_client.service import _estimate_hotel_fallback_cost, infer_category
from trip_agent.optimizer import (
    PACE_CAPACITY_MIN,
    DayContext,
    cluster_pois_into_days,
    optimize_itinerary,
)
from trip_agent.optimizer.engine import _repair_rainy_outdoor, _retime_day_with_anchors
from trip_agent.schemas import (
    ConstraintViolation,
    DayPlan,
    GeoPoint,
    GroundedPOI,
    ItineraryMetrics,
    LogisticsAdvice,
    POICandidate,
    ScheduledStop,
    TimeWindow,
    TransitLeg,
    TripItinerary,
    TripRequest,
    WeatherDay,
)
from trip_agent.tools import SearchProvider, SearchResult, SearchService, WeatherService


def _make_poi(
    poi_id: str,
    name: str,
    *,
    city: str = "杭州",
    lng: float = 120.15,
    lat: float = 30.25,
    category: str = "scenic",
    priority: int = 3,
    rating: float = 4.6,
    open_hhmm: str = "08:30",
    close_hhmm: str = "18:00",
    duration_min: int = 120,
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
        estimated_cost_cny=40.0 if category != "food" else 90.0,
        price_source="amap_verified",
        price_confidence="high",
        priority=priority,
        indoor=indoor,
        source="mock",
    )


class _RecordingSearchProvider(SearchProvider):
    provider_name = "recording"

    def __init__(self, results_by_query: list[SearchResult] | None = None) -> None:
        self.queries: list[str] = []
        self._results = results_by_query or [
            SearchResult(
                title="杭州小红书热门打卡与雨天宝藏攻略",
                url="https://www.xiaohongshu.com/explore/hangzhou-1",
                snippet="西湖之外必去浙江美术馆、河坊街与福缘居酒楼，适合雨天室内漫游。",
                source_provider="recording",
            )
        ]

    async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        self.queries.append(query)
        return self._results[:max_results]


@pytest.mark.asyncio
async def test_infer_indoor_and_closed_weekdays_for_art_museum_and_mall(tmp_path: Path) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "m.db")))

    art_museum = await svc.ground_raw_item(
        {
            "poi_id": "AM_ZJM",
            "name": "浙江美术馆",
            "type": "风景名胜;美术馆",
            "location": "120.155,30.233",
        },
        city="杭州",
    )
    silk_museum = await svc.ground_raw_item(
        {
            "poi_id": "AM_SILK",
            "name": "中国丝绸博物馆",
            "type": "风景名胜;博物馆",
            "location": "120.151,30.228",
        },
        city="杭州",
    )
    mall = await svc.ground_raw_item(
        {
            "poi_id": "AM_INTIME",
            "name": "湖滨银泰购物中心",
            "type": "风景名胜;休闲场所",
            "location": "120.163,30.255",
        },
        city="杭州",
    )

    assert art_museum is not None and art_museum.indoor is True
    assert art_museum.category == "museum"
    assert silk_museum is not None and silk_museum.indoor is True
    assert silk_museum.category == "museum"
    assert mall is not None and mall.indoor is True
    assert mall.category != "museum"
    assert mall.closed_weekdays == []


def test_repair_rainy_outdoor_prefers_unused_indoor_and_avoids_empty_day() -> None:
    out1 = _make_poi("OUT1", "西湖断桥", lng=120.15, lat=30.26, duration_min=120, indoor=False)
    out2 = _make_poi("OUT2", "灵隐飞来峰", lng=120.10, lat=30.24, duration_min=150, indoor=False)
    unused_indoor = _make_poi(
        "IN_MUSEUM",
        "中国丝绸博物馆",
        lng=120.151,
        lat=30.228,
        category="museum",
        duration_min=120,
        indoor=True,
        closed_weekdays=[0],
    )
    contexts = [
        DayContext(day_index=1, date="2026-12-14", weekday=0, is_rainy=True, day_end_minute=1260),
        DayContext(day_index=2, date="2026-12-15", weekday=1, is_rainy=True, day_end_minute=1260),
    ]
    buckets = [[out1], [out2]]
    errs = [
        ConstraintViolation(
            code="RAINY_OUTDOOR_CONFLICT",
            severity="error",
            day_index=1,
            poi_name="西湖断桥",
            message="rainy day1",
        ),
        ConstraintViolation(
            code="RAINY_OUTDOOR_CONFLICT",
            severity="error",
            day_index=2,
            poi_name="灵隐飞来峰",
            message="rainy day2",
        ),
    ]

    changed = _repair_rainy_outdoor(
        errs,
        buckets,
        contexts,
        must_tokens=[],
        day_start_minute=540,
        active_pois=[out1, out2, unused_indoor],
    )
    assert changed is True
    # Day 1 (周一) 因博物馆闭馆不可用，缩短户外时长而不删成空天
    assert len(buckets[0]) == 1
    assert buckets[0][0].suggested_duration_min == 90
    # Day 2 (周二) 用未使用室内博物馆替换户外点
    assert len(buckets[1]) == 1
    assert buckets[1][0].poi_id == "IN_MUSEUM"


@pytest.mark.asyncio
async def test_optimize_all_rainy_days_without_indoor_shortens_duration_instead_of_emptying(
    tmp_path: Path,
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "rain.db")))
    hotel = _make_poi(
        "H1",
        "西湖中心酒店",
        lng=120.16,
        lat=30.25,
        category="hotel",
        open_hhmm="00:00",
        close_hhmm="23:59",
        duration_min=30,
        indoor=True,
    )
    out1 = _make_poi("O1", "苏堤春晓", lng=120.138, lat=30.242, duration_min=150, indoor=False)
    out2 = _make_poi("O2", "九溪烟树", lng=120.118, lat=30.205, duration_min=150, indoor=False)
    weather = [
        WeatherDay(date="2026-12-15", day_weather="小雨", night_weather="小雨", is_rainy=True),
        WeatherDay(date="2026-12-16", day_weather="小雨", night_weather="阴", is_rainy=True),
    ]
    req = TripRequest(destination="杭州", days=2, start_date="2026-12-15", pace="balanced")
    res = await optimize_itinerary(
        request=req,
        pois=[out1, out2],
        map_service=svc,
        weather=weather,
        hotels=[hotel],
        restaurants=[],
    )

    assert all(len(day.stops) >= 1 for day in res.itinerary.days)
    assert all(
        "自由活动" not in day.theme and "休整" not in day.theme for day in res.itinerary.days
    )
    assert not any(v.severity == "error" for v in res.itinerary.violations)


def test_clustering_never_leaves_empty_day_when_pois_cover_days() -> None:
    # 即使第 2 天下雨而全是户外景点，也应每天至少分配 1 站而非留空天
    pois = [
        _make_poi("P1", "景点A", lng=120.14, lat=30.25, duration_min=150, indoor=False),
        _make_poi("P2", "景点B", lng=120.15, lat=30.26, duration_min=150, indoor=False),
    ]
    contexts = [
        DayContext(day_index=1, date="2026-12-15", weekday=1, is_rainy=False),
        DayContext(day_index=2, date="2026-12-16", weekday=2, is_rainy=True),
    ]
    buckets = cluster_pois_into_days(pois, contexts, pace="balanced")
    assert all(len(b) >= 1 for b in buckets)


@pytest.mark.asyncio
async def test_worker_pois_uses_social_search_and_rainy_indoor_replenishment(
    tmp_path: Path,
) -> None:
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "wp.db"),
    )
    cache = SQLiteCache(settings.resolved_cache_db_path)
    recorder = _RecordingSearchProvider()
    llm = create_llm_client(settings)

    # 限制 LLM 只返回少量户外候选，验证雨天室内高德补齐与总数扩容
    async def _sparse_complete(sys_p: str, usr_p: str, model: Any, **kw: Any) -> Any:
        assert "至少" in usr_p
        assert "室内" in usr_p
        return CandidatePOIList(
            candidates=[
                POICandidate(name="西湖风景区", category="scenic", priority=5),
            ]
        )

    llm.complete_structured = _sparse_complete  # type: ignore[method-assign]
    deps = GraphDependencies(
        settings=settings,
        llm_client=llm,
        map_service=MapService(settings=settings, cache=cache),
        weather_service=WeatherService(settings=settings, cache=cache),
        search_service=SearchService(settings=settings, provider=recorder, cache=cache),
    )
    state: TripGraphState = {
        "trip_request": TripRequest(destination="杭州", days=2, start_date="2026-12-15"),
        "weather_days": [
            WeatherDay(date="2026-12-15", day_weather="小雨", night_weather="小雨", is_rainy=True),
            WeatherDay(date="2026-12-16", day_weather="中雨", night_weather="小雨", is_rainy=True),
        ],
    }

    out = await worker_pois(state, deps)
    assert any("小红书" in q and "抖音" in q for q in recorder.queries)
    assert any("下雨天" in q and "室内" in q for q in recorder.queries)
    assert len(out["poi_pool"]) >= 4
    assert sum(1 for p in out["poi_pool"] if p.indoor) >= 1
    assert out["poi_sources"][0]["snippet"]


@pytest.mark.asyncio
async def test_worker_restaurants_prioritizes_social_grounded_restaurants_and_keeps_snippets(
    tmp_path: Path,
) -> None:
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "wr.db"),
    )
    cache = SQLiteCache(settings.resolved_cache_db_path)
    recorder = _RecordingSearchProvider(
        results_by_query=[
            SearchResult(
                title="杭州小红书抖音必吃杭帮菜清单",
                url="https://www.douyin.com/note/hz-food",
                snippet="新白鹿餐厅湖滨店与外婆家性价比超高，福缘居酒楼适合多人聚餐。",
                source_provider="recording",
            )
        ]
    )
    llm = create_llm_client(settings)

    async def _food_complete(sys_p: str, usr_p: str, model: Any, **kw: Any) -> Any:
        assert "小红书" in sys_p
        return CandidateRestaurantList(
            candidates=[
                POICandidate(name="新白鹿餐厅", category="food", priority=5),
                POICandidate(name="虚构不存在餐厅XYZ", category="food", priority=5),
            ]
        )

    llm.complete_structured = _food_complete  # type: ignore[method-assign]
    deps = GraphDependencies(
        settings=settings,
        llm_client=llm,
        map_service=MapService(settings=settings, cache=cache),
        weather_service=WeatherService(settings=settings, cache=cache),
        search_service=SearchService(settings=settings, provider=recorder, cache=cache),
    )
    out = await worker_restaurants(
        {"trip_request": TripRequest(destination="杭州", days=2, start_date="2026-12-15")},
        deps,
    )

    assert len(recorder.queries) == 1
    assert "小红书" in recorder.queries[0] and "抖音" in recorder.queries[0]
    pool_names = [r.name for r in out["restaurant_pool"]]
    assert any("新白鹿" in name for name in pool_names)
    assert all("虚构不存在" not in name for name in pool_names)
    sources = _sources_from_search(recorder._results)
    assert sources[0]["snippet"].startswith("新白鹿餐厅")


@pytest.mark.asyncio
async def test_synthesizer_prompt_includes_extra_restaurants_and_bans_free_activity(
    tmp_path: Path,
) -> None:
    req = TripRequest(destination="杭州", days=2, start_date="2026-12-15")
    scenic = _make_poi("S1", "西湖风景区", lng=120.14, lat=30.25, indoor=False)
    scheduled_rest = _make_poi(
        "R1", "福缘居酒楼", lng=120.16, lat=30.24, category="food", indoor=True
    )
    extra_rest = _make_poi(
        "R2", "新白鹿餐厅", lng=120.162, lat=30.255, category="food", rating=4.8, indoor=True
    )
    itinerary = TripItinerary(
        request=req,
        days=[
            DayPlan(
                day_index=1,
                date="2026-12-15",
                weekday=1,
                theme="西湖风景区",
                stops=[
                    ScheduledStop(poi=scenic, arrival_minute=540, departure_minute=660),
                    ScheduledStop(
                        poi=scheduled_rest,
                        arrival_minute=690,
                        departure_minute=750,
                        meal_slot="lunch",
                    ),
                ],
            ),
            DayPlan(
                day_index=2,
                date="2026-12-16",
                weekday=2,
                theme="城市漫游与美食探索",
                stops=[],
            ),
        ],
        metrics=ItineraryMetrics(),
    )

    prompt = _build_synthesizer_prompt(
        itinerary,
        LogisticsAdvice(hub_transfer_tips="地铁直达市区"),
        [],
        extra_restaurants=[extra_rest],
    )
    assert "自由活动" not in prompt
    assert "额外口碑美食与探店备选" in prompt
    assert "新白鹿餐厅" in prompt

    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "syn.db"),
    )
    cache = SQLiteCache(settings.resolved_cache_db_path)
    captured_prompts: list[str] = []
    llm = create_llm_client(settings)
    orig_stream = llm.stream_text

    async def _spy_stream(sys_p: str, usr_p: str, **kw: Any):
        captured_prompts.append(sys_p + "\n" + usr_p)
        async for chunk in orig_stream(sys_p, usr_p, **kw):
            yield chunk

    llm.stream_text = _spy_stream  # type: ignore[method-assign]
    deps = GraphDependencies(
        settings=settings,
        llm_client=llm,
        map_service=MapService(settings=settings, cache=cache),
        weather_service=WeatherService(settings=settings, cache=cache),
        search_service=SearchService(settings=settings, cache=cache),
    )
    await synthesizer(
        {"current_itinerary": itinerary, "restaurant_pool": [scheduled_rest, extra_rest]},
        deps,
    )
    assert len(captured_prompts) == 1
    assert "严禁将任何一天的行程敷衍写成" in captured_prompts[0]
    assert "新白鹿餐厅" in captured_prompts[0]
    assert "福缘居酒楼" not in captured_prompts[0].split("额外口碑美食与探店备选")[1]


@pytest.mark.asyncio
async def test_relaxed_pace_never_leaves_empty_day_and_respects_330_cap(
    tmp_path: Path,
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "rel.db")))
    hotel = _make_poi(
        "H_R",
        "湖滨酒店",
        lng=120.16,
        lat=30.25,
        category="hotel",
        open_hhmm="00:00",
        close_hhmm="23:59",
        duration_min=30,
        indoor=True,
    )
    pois = [
        _make_poi("P1", "西湖风景区", lng=120.14, lat=30.25, duration_min=120, priority=5),
        _make_poi("P2", "灵隐寺", lng=120.10, lat=30.24, duration_min=120, priority=4),
        _make_poi("P3", "西溪湿地", lng=120.06, lat=30.27, duration_min=120, priority=3),
        _make_poi("P4", "河坊街", lng=120.17, lat=30.24, duration_min=120, indoor=True, priority=4),
        _make_poi(
            "P5",
            "浙江省博物馆",
            lng=120.14,
            lat=30.25,
            category="museum",
            duration_min=120,
            indoor=True,
            closed_weekdays=[0],
            priority=4,
        ),
        _make_poi("P6", "雷峰塔", lng=120.15, lat=30.23, duration_min=120, priority=3),
        _make_poi("P7", "小河直街", lng=120.14, lat=30.31, duration_min=120, priority=2),
    ]
    weather = [
        WeatherDay(date="2026-12-14", day_weather="晴", night_weather="多云", is_rainy=False),
        WeatherDay(date="2026-12-15", day_weather="小雨", night_weather="小雨", is_rainy=True),
    ]
    req = TripRequest(destination="杭州", days=2, start_date="2026-12-14", pace="relaxed")
    res = await optimize_itinerary(
        request=req,
        pois=pois,
        map_service=svc,
        weather=weather,
        hotels=[hotel],
        restaurants=[],
    )

    cap = PACE_CAPACITY_MIN["relaxed"]
    for day in res.itinerary.days:
        scenic_stops = [s for s in day.stops if s.meal_slot is None and s.poi.category != "food"]
        assert len(scenic_stops) >= 1
        scenic_min = sum(
            s.departure_minute - s.arrival_minute - s.wait_minute for s in scenic_stops
        )
        assert scenic_min <= cap


@pytest.mark.asyncio
async def test_retime_day_with_anchors_clamps_slight_close_window_overrun(
    tmp_path: Path,
) -> None:
    svc = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "ret.db")))
    far_hotel = _make_poi(
        "H_FAR",
        "全季酒店(杭州武林广场店)",
        lng=120.165,
        lat=30.274,
        category="hotel",
        open_hhmm="00:00",
        close_hhmm="23:59",
        duration_min=30,
        indoor=True,
    )
    stop1 = _make_poi("S_1", "博物馆站", lng=120.155, lat=30.255, duration_min=200, indoor=True)
    stop2 = _make_poi(
        "S_2",
        "西溪湿地",
        lng=120.145,
        lat=30.255,
        open_hhmm="08:00",
        close_hhmm="17:30",
        duration_min=180,
    )
    day = DayPlan(
        day_index=1,
        date="2026-12-11",
        weekday=4,
        theme="博物馆站 · 西溪湿地",
        stops=[
            ScheduledStop(poi=stop1, arrival_minute=560, departure_minute=760),
            ScheduledStop(
                poi=stop2,
                arrival_minute=870,
                departure_minute=1050,
                transit_from_prev=TransitLeg(
                    from_poi_id="S_1",
                    to_poi_id="S_2",
                    mode="transit",
                    distance_m=3000,
                    duration_min=110,
                    source="mock",
                ),
            ),
        ],
    )
    req = TripRequest(destination="杭州", days=1, start_date="2026-12-11", transport_mode="transit")
    retimed = await _retime_day_with_anchors(day, req, far_hotel, None, svc)
    assert [s.poi.poi_id for s in retimed.stops] == ["S_1", "S_2"]
    assert retimed.stops[-1].departure_minute <= stop2.open_window.close_minute


def test_infer_category_rejects_residential_typecodes_from_hotel_fallback() -> None:
    assert infer_category("120302", fallback="hotel") == "other"
    assert infer_category("商务住宅;住宅小区;住宅区", fallback="hotel") == "other"
    assert infer_category("100100", fallback="scenic") == "hotel"


def test_is_valid_hotel_poi_blocks_apartments_communities_and_subbuildings() -> None:
    assert is_valid_hotel_poi("回民街·兴林美寓", "120302", "hotel", {"type": "120302"}) is False
    assert (
        is_valid_hotel_poi("南宋御街小区", "商务住宅;住宅小区", "hotel", {"type": "120302"})
        is False
    )
    assert is_valid_hotel_poi("西湖国宾馆1号楼", "住宿服务;宾馆酒店", "hotel") is False
    assert is_valid_hotel_poi("杭州西湖柳莺里酒店-1号楼", "住宿服务;宾馆酒店", "hotel") is False
    assert is_valid_hotel_poi("华清宫-紫极苑", "住宿服务;宾馆酒店", "hotel") is False
    assert is_valid_hotel_poi("某某美寓", "住宿服务;住宿服务相关", "hotel") is False

    assert is_valid_hotel_poi("全季酒店(杭州西湖店)", "100105", "hotel", {"type": "100105"}) is True
    assert is_valid_hotel_poi("杭州西湖国宾馆", "住宿服务;宾馆酒店", "hotel") is True
    assert is_valid_hotel_poi("浙江西子宾馆(南山路店)", "100102", "hotel") is True
    assert (
        is_valid_hotel_poi("西湖边美丫美杭州民宿(南山路分店)", "住宿服务;住宿服务相关", "hotel")
        is True
    )


def test_estimate_hotel_fallback_cost_scales_by_tier_and_city() -> None:
    state_guest = _estimate_hotel_fallback_cost(
        "杭州西湖国宾馆", "住宿服务;宾馆酒店", "", 4.8, "杭州"
    )
    luxury = _estimate_hotel_fallback_cost("杭州君悦酒店", "五星级宾馆", "", 4.8, "杭州")
    mid = _estimate_hotel_fallback_cost("全季酒店(杭州西湖店)", "经济型连锁酒店", "", 4.7, "杭州")
    econ_small = _estimate_hotel_fallback_cost(
        "如家酒店(泰安店)", "经济型连锁酒店", "", 4.5, "泰安"
    )
    econ_big = _estimate_hotel_fallback_cost("如家酒店(上海店)", "经济型连锁酒店", "", 4.5, "上海")

    assert state_guest > luxury > mid > econ_small
    assert econ_big > econ_small


@pytest.mark.asyncio
async def test_build_logistics_advice_omits_flight_when_city_has_no_airport(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    svc_mock = MapService(settings=Settings(amap_mode="mock", cache_db_path=str(tmp_path / "m.db")))
    advice_hz = await build_logistics_advice("杭州", "上海", 2, svc_mock)
    modes_hz = {str(opt.get("mode")) for opt in advice_hz.intercity_options}
    assert modes_hz == {"高铁", "航班"}
    flight_hz = next(opt for opt in advice_hz.intercity_options if opt.get("mode") == "航班")
    assert flight_hz["to"] == "杭州萧山国际机场"

    # 模拟无民用机场城市（仅返苏州站，搜机场返回城市候机楼与上海虹桥机场）
    async def _fake_search_poi(keywords: str, city: str) -> list[dict[str, Any]]:
        if "火车站" in keywords:
            return [{"name": "苏州站", "type": "交通设施服务;火车站", "city": "苏州市"}]
        return [
            {"name": "苏州城市候机楼", "type": "交通设施服务", "city": "苏州市"},
            {"name": "上海虹桥国际机场", "type": "交通设施服务;飞机场", "city": "上海市"},
            {"name": "机场大巴停靠点", "type": "交通设施服务;公交站", "city": "苏州市"},
        ]

    monkeypatch.setattr(svc_mock, "search_poi", _fake_search_poi)
    advice_sz = await build_logistics_advice("苏州", "北京", 1, svc_mock)
    modes_sz = [str(opt.get("mode")) for opt in advice_sz.intercity_options]
    assert modes_sz == ["高铁"]
    assert "苏州机场" not in advice_sz.hub_transfer_tips
    assert "暂无民用机场" in advice_sz.hub_transfer_tips

    advice_sz_no_origin = await build_logistics_advice("苏州", None, 1, svc_mock)
    assert "苏州机场" not in advice_sz_no_origin.hub_transfer_tips
    assert "暂无民用机场" in advice_sz_no_origin.hub_transfer_tips


def test_sources_from_search_tags_and_prioritizes_xiaohongshu_and_douyin() -> None:
    results = [
        SearchResult(
            title="杭州官方文旅指南",
            url="https://travel.hangzhou.gov.cn/1",
            snippet="官方景点开放预约提示",
            source_provider="duckduckgo",
        ),
        SearchResult(
            title="抖音杭州周末吃喝玩乐合集",
            url="https://www.douyin.com/video/123",
            snippet="推荐河坊街小吃与西湖游船",
            source_provider="duckduckgo",
        ),
        SearchResult(
            title="杭州必吃不踩雷攻略 - 小红书",
            url="https://www.xiaohongshu.com/explore/abc",
            snippet="西湖十景与龙井村两日线路推荐",
            source_provider="duckduckgo",
        ),
    ]
    sources = _sources_from_search(results)
    assert [s["platform"] for s in sources] == ["xiaohongshu", "douyin", "web"]
    assert all(s["snippet"] for s in sources)
