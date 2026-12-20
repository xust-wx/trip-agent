"""三项 Agent 化核心升级端到端回归测试：
1. 景点/酒店召回与实体对齐失败时的自主改写重试（最多 2 轮）
2. 硬约束冲突无解时的主动协商与取舍建议（conflict_mediator -> conflict_wait -> 重算）
3. 模糊需求下的多轮自然语言澄清（clarify -> 条件融合 -> new_trip）
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from trip_agent.agent import (
    AGENT_STATE_MODELS,
    CandidateHotelList,
    CandidatePOIList,
    ConflictResumeInput,
    GraphDependencies,
    HotelCandidate,
    IntentRouteDecision,
    POIRewriteBatch,
    POIRewriteSuggestion,
    TripSessionRunner,
    apply_conflict_resolution,
    conflict_mediator,
    load_memory_and_route,
    route_after_conflict,
    route_after_mediator,
    route_from_entry,
    worker_hotels,
    worker_pois,
)
from trip_agent.core import Settings, SQLiteCache
from trip_agent.llm import create_llm_client
from trip_agent.mcp_client import MapService, detect_chain_hotel_brand, is_chain_hotel_poi
from trip_agent.optimizer import rank_hotels_by_centroid
from trip_agent.schemas import (
    ConstraintViolation,
    GeoPoint,
    GroundedPOI,
    POICandidate,
    TripIntent,
    TripRequest,
    WeatherDay,
)
from trip_agent.storage import AppDatabase, open_sqlite_checkpointer
from trip_agent.tools import (
    SearchResponse,
    SearchResult,
    SearchService,
    WeatherService,
    shanghai_today,
)


def _make_deps(tmp_path: Path) -> GraphDependencies:
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )
    cache = SQLiteCache(settings.resolved_cache_db_path)
    return GraphDependencies(
        settings=settings,
        llm_client=create_llm_client(settings),
        map_service=MapService(settings=settings, cache=cache),
        weather_service=WeatherService(settings=settings, cache=cache),
        search_service=SearchService(settings=settings, cache=cache),
    )


@pytest.mark.asyncio
async def test_worker_pois_autonomous_rewrite_recovers_alias_and_skips_fictional(
    tmp_path: Path,
) -> None:
    """升级 1：网红别名'杭州小冰岛'通过自主改写重试对齐高德真实地点，虚构地点不死循环。"""
    deps = _make_deps(tmp_path)
    orig_complete = deps.llm_client.complete_structured
    rewrite_calls: list[str] = []

    async def _stub_complete(
        system_prompt: str, user_prompt: str, response_model: Any, **kw: Any
    ) -> Any:
        if response_model is CandidatePOIList:
            return CandidatePOIList(
                candidates=[
                    POICandidate(name="杭州小冰岛", category="scenic", priority=5),
                    POICandidate(name="西湖海底水晶宫", category="scenic", priority=4),
                    POICandidate(name="灵隐寺", category="scenic", priority=4),
                ]
            )
        if response_model is POIRewriteBatch:
            rewrite_calls.append(user_prompt)
            return await orig_complete(system_prompt, user_prompt, response_model, **kw)
        return await orig_complete(system_prompt, user_prompt, response_model, **kw)

    deps.llm_client.complete_structured = _stub_complete  # type: ignore[method-assign]
    out = await worker_pois(
        {
            "trip_request": TripRequest(
                destination="杭州",
                days=2,
                start_date="2026-12-20",
                must_visit=["杭州小冰岛"],
            ),
            "weather_days": [
                WeatherDay(date="2026-12-20", day_weather="晴"),
                WeatherDay(date="2026-12-21", day_weather="晴"),
            ],
        },
        deps,
    )

    assert len(rewrite_calls) >= 1
    assert len(rewrite_calls) <= 2
    names = [p.name for p in out["poi_pool"]]
    assert any("西溪国家湿地公园" in n for n in names)
    assert not any("水晶宫" in n for n in names)

    rewritten_poi = next(p for p in out["poi_pool"] if "西溪国家湿地公园" in p.name)
    assert rewritten_poi.raw_metadata.get("rewritten_from") == "杭州小冰岛"
    assert rewritten_poi.raw_metadata.get("rewrite_rounds") == 1


@pytest.mark.asyncio
async def test_worker_pois_zero_rewrite_calls_when_all_core_candidates_ground(
    tmp_path: Path,
) -> None:
    """升级 1：首轮全部对齐成功时零额外改写 LLM 调用。"""
    deps = _make_deps(tmp_path)
    orig_complete = deps.llm_client.complete_structured
    rewrite_calls = 0

    async def _stub_complete(
        system_prompt: str, user_prompt: str, response_model: Any, **kw: Any
    ) -> Any:
        nonlocal rewrite_calls
        if response_model is POIRewriteBatch:
            rewrite_calls += 1
        return await orig_complete(system_prompt, user_prompt, response_model, **kw)

    deps.llm_client.complete_structured = _stub_complete  # type: ignore[method-assign]
    await worker_pois(
        {
            "trip_request": TripRequest(destination="杭州", days=2, start_date="2026-12-20"),
            "weather_days": [],
        },
        deps,
    )
    assert rewrite_calls == 0


@pytest.mark.asyncio
async def test_worker_hotels_rewrites_preferred_hotel_alias(tmp_path: Path) -> None:
    """升级 1：锚定酒店名首次搜不到时，触发改写重试对齐真实酒店。"""
    deps = _make_deps(tmp_path)
    orig_search_poi = deps.map_service.search_poi
    orig_complete = deps.llm_client.complete_structured

    async def _alias_search_poi(keywords: str, city: str = "") -> list[dict[str, Any]]:
        if "西湖湖畔神秘酒店别名" in keywords:
            return []
        return await orig_search_poi(keywords=keywords, city=city)

    async def _hotel_rewrite(
        system_prompt: str, user_prompt: str, response_model: Any, **kw: Any
    ) -> Any:
        if response_model is POIRewriteBatch:
            return POIRewriteBatch(
                rewrites=[
                    POIRewriteSuggestion(
                        original_name="西湖湖畔神秘酒店别名",
                        rewritten_name="杭州君悦酒店",
                        reason="对齐官方酒店全称",
                    )
                ]
            )
        return await orig_complete(system_prompt, user_prompt, response_model, **kw)

    deps.map_service.search_poi = _alias_search_poi  # type: ignore[method-assign]
    deps.llm_client.complete_structured = _hotel_rewrite  # type: ignore[method-assign]

    out = await worker_hotels(
        {
            "trip_request": TripRequest(
                destination="杭州",
                days=2,
                start_date="2026-12-20",
                hotel_name="西湖湖畔神秘酒店别名",
            )
        },
        deps,
    )
    matched = next((h for h in out["hotel_pool"] if "杭州君悦酒店" in h.name), None)
    assert matched is not None
    assert matched.raw_metadata.get("rewritten_from") == "西湖湖畔神秘酒店别名"


@pytest.mark.asyncio
async def test_conflict_mediation_resolves_monday_closure_and_supports_keep_as_is(
    tmp_path: Path,
) -> None:
    """升级 2：端到端触发周一闭馆 conflict 中断，顺延重算消错，keep_as_is 诚实放行。"""
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    today = shanghai_today()
    days_until_mon = (0 - today.weekday()) % 7
    if days_until_mon == 0:
        days_until_mon = 7
    next_monday = (today + dt.timedelta(days=days_until_mon)).isoformat()
    next_tuesday = (today + dt.timedelta(days=days_until_mon + 1)).isoformat()

    async with open_sqlite_checkpointer(
        tmp_path / "ckpt.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        llm = create_llm_client(settings)
        orig_complete = llm.complete_structured

        async def _with_must_visit(sys_p: str, usr_p: str, rm: Any, **kw: Any) -> Any:
            if rm is IntentRouteDecision:
                return IntentRouteDecision(
                    route="new_trip",
                    intent=TripIntent(
                        destination="北京",
                        days=1,
                        start_date=next_monday,
                        must_visit=["故宫博物院"],
                    ),
                )
            return await orig_complete(sys_p, usr_p, rm, **kw)

        llm.complete_structured = _with_must_visit  # type: ignore[method-assign]
        runner = TripSessionRunner(
            settings=settings,
            app_db=app_db,
            checkpointer=ckpt,
            llm_client=llm,
        )

        async def _drive_to_conflict(user_id: str) -> tuple[str, dict[str, Any]]:
            r1 = await runner.start_or_chat(
                user_id=user_id,
                message=f"{next_monday}去北京玩1天",
            )
            assert r1.status == "waiting_hitl" and r1.interrupt_type == "hitl2"
            pois = (r1.interrupt_payload or {}).get("pois") or []
            museum_poi = next(
                (p for p in pois if "故宫" in p["name"] or p["category"] == "museum"), pois[0]
            )

            r_conf = await runner.resume_hitl(
                user_id=user_id,
                thread_id=r1.thread_id,
                resume_payload={
                    "action": "confirm",
                    "selected_poi_ids": [museum_poi["poi_id"]],
                },
            )
            assert r_conf.status == "waiting_hitl"
            assert r_conf.interrupt_type == "conflict"
            assert r_conf.interrupt_payload is not None
            return r1.thread_id, r_conf.interrupt_payload

        # 场景 A：采纳顺延出发日方案 -> 重算后零 error 违约完成
        tid_a, payload_a = await _drive_to_conflict("u_conf_a")
        shift_opt = next(
            o for o in payload_a["options"] if o["patch"]["kind"] == "shift_start_date"
        )
        assert any(o["patch"]["kind"] == "keep_as_is" for o in payload_a["options"])

        res_a = await runner.resume_hitl(
            user_id="u_conf_a",
            thread_id=tid_a,
            resume_payload={"action": "select_option", "option_id": shift_opt["option_id"]},
        )
        assert res_a.status == "completed"
        assert res_a.itinerary is not None
        assert res_a.itinerary.request.start_date == next_tuesday
        assert not any(v.severity == "error" for v in res_a.itinerary.violations)

        # 场景 B：选择保留当前安排 -> 直接完成并保留 CLOSED_ON_WEEKDAY 告警
        tid_b, _ = await _drive_to_conflict("u_conf_b")
        res_b = await runner.resume_hitl(
            user_id="u_conf_b",
            thread_id=tid_b,
            resume_payload={"action": "keep_as_is", "option_id": "opt_keep"},
        )
        assert res_b.status == "completed"
        assert res_b.itinerary is not None
        assert res_b.itinerary.request.start_date == next_monday
        assert any(v.code == "CLOSED_ON_WEEKDAY" for v in res_b.itinerary.violations)


@pytest.mark.asyncio
async def test_conflict_mediation_overloaded_pois_extends_days_and_resets_buckets(
    tmp_path: Path,
) -> None:
    """升级 2：景点过多超负荷冲突时，conflict_mediator 给出扩天/精简选项并在应用后重置修复轮次。"""
    deps = _make_deps(tmp_path)
    p1 = GroundedPOI(
        poi_id="P1",
        name="西湖",
        city="杭州",
        category="scenic",
        location=GeoPoint(lng=120.14, lat=30.24),
        priority=5,
    )
    p2 = GroundedPOI(
        poi_id="P2",
        name="灵隐寺",
        city="杭州",
        category="scenic",
        location=GeoPoint(lng=120.10, lat=30.24),
        priority=5,
    )
    req = TripRequest(destination="杭州", days=1, start_date="2026-12-20", pace="relaxed")
    violations = [
        ConstraintViolation(
            code="OVERLOADED_DAY",
            severity="error",
            day_index=1,
            message="第 1 天景点过多超出轻松节奏游览上限",
        )
    ]

    med_out = await conflict_mediator(
        {
            "trip_request": req,
            "confirmed_pois": [p1, p2],
            "poi_pool": [p1, p2],
            "violations": violations,
            "weather_days": [WeatherDay(date="2026-12-20", day_weather="晴")],
        },
        deps,
    )
    payload = med_out["conflict_payload"]
    assert route_after_mediator(med_out) == "conflict_wait"
    extend_opt = next(o for o in payload.options if o.patch.kind == "extend_days")
    assert extend_opt.patch.new_days == 2

    resume_decision = ConflictResumeInput(action="select_option", option_id=extend_opt.option_id)
    apply_out = await apply_conflict_resolution(
        {
            "trip_request": req,
            "confirmed_pois": [p1, p2],
            "poi_pool": [p1, p2],
            "weather_days": [WeatherDay(date="2026-12-20", day_weather="晴")],
            "conflict_payload": payload,
            "conflict_decision": resume_decision,
        },
        deps,
    )
    assert apply_out["trip_request"].days == 2
    assert len(apply_out["weather_days"]) == 2
    assert apply_out["conflict_mediation_done"] is True
    assert (
        route_after_conflict(
            {
                "conflict_payload": payload,
                "conflict_decision": resume_decision,
            }
        )
        == "spatio_temporal_optimizer"
    )


@pytest.mark.asyncio
async def test_fuzzy_request_triggers_multi_turn_clarify_and_converges_to_new_trip(
    tmp_path: Path,
) -> None:
    """升级 3：模糊开放需求首轮走 clarify 追问，次轮补齐条件后融合进入 new_trip。"""
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    async with open_sqlite_checkpointer(
        tmp_path / "ckpt.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)

        # 第一轮：模糊需求 -> 自然语言澄清，不直接强推表单
        r1 = await runner.start_or_chat(
            user_id="u_clarify",
            message="想带爸妈五一找个人少凉快的地方躺平",
        )
        assert r1.status == "completed"
        assert r1.interrupt_type is None
        assert r1.itinerary is None
        assert r1.response_text
        assert "几天" in r1.response_text or "预算" in r1.response_text

        # 第二轮：补充天数/出发地/预算/交通方式 -> 自动融合进入 new_trip 并触发 HITL #1
        r2 = await runner.start_or_chat(
            user_id="u_clarify",
            message="玩4天，从上海出发，预算6000，坐高铁不自驾",
            thread_id=r1.thread_id,
        )
        assert r2.status == "waiting_hitl"
        assert r2.interrupt_type == "hitl1"
        assert r2.interrupt_payload is not None
        assert len(r2.interrupt_payload.get("destinations") or []) >= 2

        st = await runner._get_thread_state(r1.thread_id)
        assert st is not None
        intent = st.values["intent"]
        assert intent.days == 4
        assert intent.origin_city == "上海"
        assert intent.budget_cny == 6000.0
        assert intent.pace == "relaxed"
        assert "人少" in intent.preferences


@pytest.mark.asyncio
async def test_clarify_round_cap_forces_new_trip_after_two_rounds(tmp_path: Path) -> None:
    """升级 3：当 clarify_rounds 达到 2 轮上限时，强制收敛至 new_trip。"""
    deps = _make_deps(tmp_path)

    async def _stubborn_clarify(
        system_prompt: str, user_prompt: str, response_model: Any, **kw: Any
    ) -> Any:
        _ = (system_prompt, user_prompt, kw)
        return IntentRouteDecision(
            route="clarify",
            intent=TripIntent(),
            reason="stubborn clarify",
            reply="再请问一次您打算去哪里？",
        )

    deps.llm_client.complete_structured = _stubborn_clarify  # type: ignore[method-assign]

    res = await load_memory_and_route(
        {
            "user_id": "u_cap",
            "user_message": "随便看看哪里都行",
            "pending_clarification": True,
            "clarify_rounds": 2,
            "clarify_history": ["想出去散心", "都可以"],
        },
        deps,
    )
    assert res["route"] == "new_trip"
    assert route_from_entry(res) == "destination_weather_advisor"


def test_chain_hotel_brand_detection() -> None:
    """常见连锁酒店品牌应被准确识别，非连锁民宿与小旅馆不应误判为连锁。"""
    assert detect_chain_hotel_brand("全季酒店(北京天安门前门店)") == "全季"
    assert detect_chain_hotel_brand("亚朵酒店(西湖店)") == "亚朵"
    assert detect_chain_hotel_brand("汉庭优佳酒店(东四店)") == "汉庭"
    assert detect_chain_hotel_brand("桔子水晶") == "桔子水晶"
    assert detect_chain_hotel_brand("希尔顿欢朋酒店") == "希尔顿欢朋"
    for chain_name in (
        "全季酒店(北京天安门前门店)",
        "亚朵酒店(西湖店)",
        "汉庭优佳酒店(东四店)",
        "桔子水晶",
        "希尔顿欢朋酒店",
    ):
        assert is_chain_hotel_poi(chain_name) is True

    assert detect_chain_hotel_brand("西湖山水精品民宿") is None
    assert is_chain_hotel_poi("西湖山水精品民宿") is False
    assert detect_chain_hotel_brand("老街私人旅馆") is None
    assert is_chain_hotel_poi("老街私人旅馆") is False


def test_hotel_ranking_prefers_ctrip_and_chain_over_amap_rating() -> None:
    """酒店排序应优先携程评分与连锁品牌，且高德原生评分不再影响排序权重。"""
    poi_center = GroundedPOI(
        poi_id="P_CENTER",
        name="天安门广场",
        city="北京",
        address="东长安街",
        location=GeoPoint(lng=116.397477, lat=39.903738),
        category="scenic",
        rating=4.9,
        estimated_cost_cny=0,
    )
    # 距重心约 0.5km 的高德高分非连锁单体酒店（rating_source=amap）
    amap_solo_high = GroundedPOI(
        poi_id="H_AMAP_HIGH",
        name="前门老胡同精品宾馆",
        city="北京",
        address="前门西河沿",
        location=GeoPoint(lng=116.3975, lat=39.8992),
        category="hotel",
        rating=4.9,
        estimated_cost_cny=420,
        raw_metadata={"rating_source": "amap", "is_chain_hotel": False},
    )
    # 距重心约 1.2km 的携程 4.7 分连锁全季酒店
    ctrip_chain = GroundedPOI(
        poi_id="H_CTRIP_CHAIN",
        name="全季酒店(北京天安门前门店)",
        city="北京",
        address="前门大街",
        location=GeoPoint(lng=116.3975, lat=39.8929),
        category="hotel",
        rating=4.7,
        estimated_cost_cny=420,
        raw_metadata={
            "rating_source": "ctrip",
            "ctrip_rating": 4.7,
            "ctrip_recommended": True,
            "is_chain_hotel": True,
            "chain_brand": "全季",
        },
    )
    ranked, _ = rank_hotels_by_centroid([amap_solo_high, ctrip_chain], [poi_center])
    assert ranked[0].poi_id == "H_CTRIP_CHAIN"

    # 同等距离/价格的两家纯高德非连锁酒店（4.9 vs 3.5）评分权重完全打平（按 poi_id 破平）
    amap_high_z = amap_solo_high.model_copy(update={"poi_id": "H_Z_AMAP_HIGH"})
    amap_low_a = GroundedPOI(
        poi_id="H_A_AMAP_LOW",
        name="前门另一家普通宾馆",
        city="北京",
        address="前门西河沿",
        location=GeoPoint(lng=116.3975, lat=39.8992),
        category="hotel",
        rating=3.5,
        estimated_cost_cny=420,
        raw_metadata={"rating_source": "amap", "is_chain_hotel": False},
    )
    ranked_tied, _ = rank_hotels_by_centroid([amap_high_z, amap_low_a], [poi_center])
    assert [h.poi_id for h in ranked_tied] == ["H_A_AMAP_LOW", "H_Z_AMAP_HIGH"]

    # 若高德 3.5 分酒店仅比高德 4.9 分近约 50 米，忽略高德评分后近距离者应反超
    amap_low_nearer = amap_low_a.model_copy(
        update={"location": GeoPoint(lng=116.3975, lat=39.8997)}
    )
    ranked_nearer, _ = rank_hotels_by_centroid([amap_high_z, amap_low_nearer], [poi_center])
    assert ranked_nearer[0].poi_id == "H_A_AMAP_LOW"


@pytest.mark.asyncio
async def test_worker_hotels_recalls_ctrip_chain_hotels_and_isolates_amap_rating(
    tmp_path: Path,
) -> None:
    """worker_hotels 应优先从携程召回连锁酒店，并保持纯高德兜底酒店为 amap 隔离态。"""
    deps = _make_deps(tmp_path)

    async def _ctrip_search(query: str, max_results: int = 5) -> SearchResponse:
        _ = (query, max_results)
        return SearchResponse(
            results=[
                SearchResult(
                    title="携程北京高分连锁酒店榜：全季酒店(北京天安门前门店) 4.8分推荐",
                    url="https://hotels.ctrip.com/hotels/list?city=1&keyword=%E5%85%A8%E5%AD%A3",
                    snippet="携程住客好评4.8分，全季连锁品质保障，近前门地铁站。",
                    source_provider="mock",
                )
            ],
            provider="mock",
            degraded=False,
            degrade_reason="",
        )

    orig_complete = deps.llm_client.complete_structured

    async def _extract_one_ctrip_chain(
        system_prompt: str, user_prompt: str, response_model: Any, **kw: Any
    ) -> Any:
        if response_model is CandidateHotelList:
            return CandidateHotelList(
                candidates=[
                    HotelCandidate(
                        name="全季酒店(北京天安门前门店)",
                        brand="全季",
                        ctrip_rating=4.8,
                        ctrip_price_cny=420,
                        ctrip_recommended=True,
                        is_chain=True,
                        reason="携程口碑榜高分连锁酒店",
                    )
                ]
            )
        return await orig_complete(system_prompt, user_prompt, response_model, **kw)

    deps.search_service.search = _ctrip_search  # type: ignore[method-assign]
    deps.llm_client.complete_structured = _extract_one_ctrip_chain  # type: ignore[method-assign]

    out = await worker_hotels(
        {"trip_request": TripRequest(destination="北京", days=2, start_date="2026-12-20")},
        deps,
    )
    assert out["hotel_sources"], "应返回携程酒店检索来源"
    assert any(
        "携程" in s.get("title", "") or "ctrip" in s.get("url", "") for s in out["hotel_sources"]
    )

    pool = out["hotel_pool"]
    ctrip_hit = next((h for h in pool if "全季酒店(北京天安门前门店)" in h.name), None)
    assert ctrip_hit is not None
    assert ctrip_hit.raw_metadata.get("rating_source") == "ctrip"
    assert ctrip_hit.raw_metadata.get("chain_brand") == "全季"
    assert ctrip_hit.estimated_cost_cny == 420.0
    assert ctrip_hit.price_source == "ctrip_reference"
    assert ctrip_hit.price_confidence == "high"

    fallback_hotels = [h for h in pool if "全季酒店(北京天安门前门店)" not in h.name]
    assert fallback_hotels, "不足 6 家时应触发高德连锁兜底补齐"
    assert all(h.raw_metadata.get("rating_source") == "amap" for h in fallback_hotels)


@pytest.mark.asyncio
async def test_worker_hotels_ctrip_price_overrides_amap_verified(tmp_path: Path) -> None:
    """携程提取价优先：即使高德返回 lowest_price(amap_verified) 也必须覆盖并留存溯源。"""
    deps = _make_deps(tmp_path)

    async def _ctrip_search(query: str, max_results: int = 5) -> SearchResponse:
        _ = (query, max_results)
        return SearchResponse(
            results=[
                SearchResult(
                    title="携程北京高分酒店：北京王府井希尔顿酒店 4.8分 ¥468/晚",
                    url="https://hotels.ctrip.com/hotels/list?cityId=1&searchWord=hilton",
                    snippet="携程参考价 ¥468/晚起，住客评分4.8分，紧邻王府井。",
                    source_provider="mock",
                )
            ],
            provider="mock",
            degraded=False,
            degrade_reason="",
        )

    orig_complete = deps.llm_client.complete_structured
    orig_ground = deps.map_service.ground_candidates

    async def _extract_hilton(
        system_prompt: str, user_prompt: str, response_model: Any, **kw: Any
    ) -> Any:
        if response_model is CandidateHotelList:
            return CandidateHotelList(
                candidates=[
                    HotelCandidate(
                        name="北京王府井希尔顿酒店",
                        brand="希尔顿",
                        ctrip_rating=4.8,
                        ctrip_price_cny=468.0,
                        ctrip_recommended=True,
                        is_chain=True,
                        reason="携程口碑榜高分连锁酒店",
                    )
                ]
            )
        return await orig_complete(system_prompt, user_prompt, response_model, **kw)

    async def _ground_with_amap_price(candidates: Any, city: str) -> list[GroundedPOI]:
        grounded = await orig_ground(candidates, city)
        return [
            h.model_copy(
                update={
                    "estimated_cost_cny": 288.0,
                    "price_source": "amap_verified",
                    "price_confidence": "high",
                }
            )
            for h in grounded
        ]

    deps.search_service.search = _ctrip_search  # type: ignore[method-assign]
    deps.llm_client.complete_structured = _extract_hilton  # type: ignore[method-assign]
    deps.map_service.ground_candidates = _ground_with_amap_price  # type: ignore[method-assign]

    out = await worker_hotels(
        {"trip_request": TripRequest(destination="北京", days=2, start_date="2026-12-20")},
        deps,
    )
    hit = next((h for h in out["hotel_pool"] if "北京王府井希尔顿酒店" in h.name), None)
    assert hit is not None
    assert hit.estimated_cost_cny == 468.0
    assert hit.price_source == "ctrip_reference"
    assert hit.price_confidence == "high"
    assert hit.raw_metadata.get("amap_cost_cny") == 288.0
    assert hit.raw_metadata.get("ctrip_price_cny") == 468.0
    assert hit.raw_metadata.get("price_source_platform") == "ctrip"


@pytest.mark.asyncio
async def test_worker_hotels_extracts_ctrip_price_from_snippet_and_falls_back_to_amap(
    tmp_path: Path,
) -> None:
    """LLM 未填 ctrip_price_cny 时从摘要窗口正则提取并覆盖高德价，无房价绝不误抓年份/评分。"""
    deps = _make_deps(tmp_path)

    async def _search_with_price_snippet(query: str, max_results: int = 5) -> SearchResponse:
        _ = (query, max_results)
        return SearchResponse(
            results=[
                SearchResult(
                    title="携程北京酒店推荐榜单",
                    url="https://hotels.ctrip.com/hotels/list?cityId=1",
                    snippet=(
                        "2026年口碑榜：全季酒店(北京天安门前门店) 4.8分 ¥458/晚起，交通便利；"
                        "北京王府井希尔顿酒店 4.9分 2026年点评300条，位置极佳。"
                    ),
                    source_provider="mock",
                )
            ],
            provider="mock",
            degraded=False,
            degrade_reason="",
        )

    orig_complete = deps.llm_client.complete_structured
    orig_ground = deps.map_service.ground_candidates

    async def _extract_no_price(
        system_prompt: str, user_prompt: str, response_model: Any, **kw: Any
    ) -> Any:
        if response_model is CandidateHotelList:
            return CandidateHotelList(
                candidates=[
                    HotelCandidate(
                        name="全季酒店(北京天安门前门店)",
                        brand="全季",
                        ctrip_rating=4.8,
                        ctrip_price_cny=None,
                        ctrip_recommended=True,
                        is_chain=True,
                        reason="携程口碑榜推荐",
                    ),
                    HotelCandidate(
                        name="北京王府井希尔顿酒店",
                        brand="希尔顿",
                        ctrip_rating=4.9,
                        ctrip_price_cny=None,
                        ctrip_recommended=True,
                        is_chain=True,
                        reason="携程口碑榜推荐",
                    ),
                ]
            )
        return await orig_complete(system_prompt, user_prompt, response_model, **kw)

    async def _ground_with_amap_prices(candidates: Any, city: str) -> list[GroundedPOI]:
        grounded = await orig_ground(candidates, city)
        out_list: list[GroundedPOI] = []
        for h in grounded:
            amap_price = 310.0 if "全季" in h.name else 899.0
            out_list.append(
                h.model_copy(
                    update={
                        "estimated_cost_cny": amap_price,
                        "price_source": "amap_verified",
                        "price_confidence": "high",
                    }
                )
            )
        return out_list

    deps.search_service.search = _search_with_price_snippet  # type: ignore[method-assign]
    deps.llm_client.complete_structured = _extract_no_price  # type: ignore[method-assign]
    deps.map_service.ground_candidates = _ground_with_amap_prices  # type: ignore[method-assign]

    out = await worker_hotels(
        {"trip_request": TripRequest(destination="北京", days=2, start_date="2026-12-20")},
        deps,
    )
    pool = out["hotel_pool"]
    quanji = next((h for h in pool if "全季酒店(北京天安门前门店)" in h.name), None)
    assert quanji is not None
    assert quanji.estimated_cost_cny == 458.0
    assert quanji.price_source == "ctrip_reference"
    assert quanji.price_confidence == "high"
    assert quanji.raw_metadata.get("amap_cost_cny") == 310.0

    hilton = next((h for h in pool if "北京王府井希尔顿酒店" in h.name), None)
    assert hilton is not None
    assert hilton.estimated_cost_cny == 899.0
    assert hilton.price_source == "amap_verified"
    assert hilton.price_confidence == "high"


@pytest.mark.asyncio
async def test_worker_hotels_preferred_name_retains_ctrip_price_on_dedupe(tmp_path: Path) -> None:
    """用户指定 hotel_name 时，同 poi_id 不得因高德先命中而被去重吞掉携程评分与价格。"""
    deps = _make_deps(tmp_path)

    async def _search_preferred(query: str, max_results: int = 5) -> SearchResponse:
        _ = (query, max_results)
        return SearchResponse(
            results=[
                SearchResult(
                    title="携程 北京王府井希尔顿酒店 4.9分 房价 ¥988/晚",
                    url="https://hotels.ctrip.com/hotels/list?cityId=1&searchWord=hilton",
                    snippet="携程参考价 ¥988/晚，真实住客评价 4.9分。",
                    source_provider="mock",
                )
            ],
            provider="mock",
            degraded=False,
            degrade_reason="",
        )

    orig_complete = deps.llm_client.complete_structured
    orig_ground_raw = deps.map_service.ground_raw_item
    orig_ground_cands = deps.map_service.ground_candidates

    async def _extract_preferred(
        system_prompt: str, user_prompt: str, response_model: Any, **kw: Any
    ) -> Any:
        if response_model is CandidateHotelList:
            return CandidateHotelList(
                candidates=[
                    HotelCandidate(
                        name="北京王府井希尔顿酒店",
                        brand="希尔顿",
                        ctrip_rating=4.9,
                        ctrip_price_cny=988.0,
                        ctrip_recommended=True,
                        is_chain=True,
                        reason="用户指定携程高分酒店",
                    )
                ]
            )
        return await orig_complete(system_prompt, user_prompt, response_model, **kw)

    async def _ground_raw_amap(*args: Any, **kwargs: Any) -> GroundedPOI | None:
        item = await orig_ground_raw(*args, **kwargs)
        if item is None:
            return None
        return item.model_copy(
            update={
                "estimated_cost_cny": 720.0,
                "price_source": "amap_verified",
                "price_confidence": "high",
            }
        )

    async def _ground_cands_amap(candidates: Any, city: str) -> list[GroundedPOI]:
        items = await orig_ground_cands(candidates, city)
        return [
            item.model_copy(
                update={
                    "estimated_cost_cny": 720.0,
                    "price_source": "amap_verified",
                    "price_confidence": "high",
                }
            )
            for item in items
        ]

    deps.search_service.search = _search_preferred  # type: ignore[method-assign]
    deps.llm_client.complete_structured = _extract_preferred  # type: ignore[method-assign]
    deps.map_service.ground_raw_item = _ground_raw_amap  # type: ignore[method-assign]
    deps.map_service.ground_candidates = _ground_cands_amap  # type: ignore[method-assign]

    out = await worker_hotels(
        {
            "trip_request": TripRequest(
                destination="北京",
                days=2,
                start_date="2026-12-20",
                hotel_name="北京王府井希尔顿酒店",
            )
        },
        deps,
    )
    pool = out["hotel_pool"]
    assert pool, "酒店池不应为空"
    first = pool[0]
    assert "北京王府井希尔顿酒店" in first.name
    assert first.priority == 5
    assert first.estimated_cost_cny == 988.0
    assert first.price_source == "ctrip_reference"
    assert first.price_confidence == "high"
    assert first.rating == 4.9
    assert first.raw_metadata.get("rating_source") == "ctrip"
    assert first.raw_metadata.get("amap_cost_cny") == 720.0


def test_synthesizer_prompt_marks_ctrip_reference_price() -> None:
    """攻略合成 prompt 应优先标注携程参考价。"""
    from trip_agent.agent.nodes_plan_synth import _build_synthesizer_prompt
    from trip_agent.schemas import GeoPoint, TimeWindow, TripItinerary

    hotel = GroundedPOI(
        poi_id="H_CTRIP_1",
        name="全季酒店(西湖湖滨店)",
        city="杭州",
        location=GeoPoint(lng=120.16, lat=30.25),
        category="hotel",
        rating=4.8,
        open_window=TimeWindow(open_minute=0, close_minute=1440),
        estimated_cost_cny=420.0,
        price_source="ctrip_reference",
        price_confidence="high",
        raw_metadata={"rating_source": "ctrip", "ctrip_rating": 4.8, "is_chain_hotel": True},
    )
    itinerary = TripItinerary(
        request=TripRequest(destination="杭州", days=2, start_date="2026-12-20"),
        hotel_anchor=hotel,
        days=[],
    )
    prompt = _build_synthesizer_prompt(itinerary, logistics=None, sources=[])
    assert "¥420/晚（携程参考价，实时房价以携程查价页为准）" in prompt
