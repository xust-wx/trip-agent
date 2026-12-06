from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from trip_agent.agent.nodes_entry import (
    apply_hitl1_decision,
    destination_weather_advisor,
    general_responder,
    hitl1_wait,
    load_memory_and_route,
    mark_restart,
    route_after_advisor,
    route_after_hitl1,
    route_from_entry,
)
from trip_agent.agent.state import (
    AGENT_STATE_MODELS,
    GraphDependencies,
    HITL1ResumeInput,
    TripGraphState,
)
from trip_agent.core import Settings, SQLiteCache
from trip_agent.llm import create_llm_client
from trip_agent.mcp_client import MapService
from trip_agent.observability import TraceCollector
from trip_agent.schemas import (
    DateWindowOption,
    DestinationOption,
    HITL1Payload,
    TripIntent,
    TripItinerary,
    TripRequest,
    UserPreferences,
)
from trip_agent.storage import AppDatabase, build_checkpoint_serializer
from trip_agent.tools import SearchService, WeatherService, shanghai_today


def _make_deps(
    tmp_path: Path,
    llm_spy: list[str] | None = None,
    app_db: AppDatabase | None = None,
    tracer: TraceCollector | None = None,
) -> GraphDependencies:
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )
    cache = SQLiteCache(settings.resolved_cache_db_path)
    llm = create_llm_client(
        settings,
        on_usage=tracer.record_llm_usage if tracer is not None else None,
    )
    if llm_spy is not None:
        orig = llm.complete_structured

        async def _wrapped(sys_p: str, usr_p: str, model: Any, **kw: Any) -> Any:
            llm_spy.append(model.__name__)
            return await orig(sys_p, usr_p, model, **kw)

        llm.complete_structured = _wrapped  # type: ignore[method-assign]

    return GraphDependencies(
        settings=settings,
        llm_client=llm,
        map_service=MapService(settings=settings, cache=cache),
        weather_service=WeatherService(settings=settings, cache=cache),
        search_service=SearchService(settings=settings, cache=cache),
        app_db=app_db,
        tracer=tracer,
    )


@pytest.mark.asyncio
async def test_entry_routing_and_skip_vs_trigger_hitl1(tmp_path: Path) -> None:
    deps = _make_deps(tmp_path)

    # 1. 境外城市拦截 + 国内替代建议
    s_foreign = await load_memory_and_route(
        {"user_id": "u1", "thread_id": "t1", "user_message": "下周想去东京玩4天"}, deps
    )
    assert route_from_entry(s_foreign) == "general_responder"
    resp_foreign = await general_responder(s_foreign, deps)
    assert resp_foreign["general_reply"] is not None
    assert "国内" in resp_foreign["general_reply"]
    assert any(c in resp_foreign["general_reply"] for c in ("杭州", "成都", "厦门", "上海"))

    # 2. Mock 模式下不支持城市（大理）提示 6 城边界与 AMAP_API_KEY
    s_dali = await load_memory_and_route(
        {"user_id": "u1", "thread_id": "t2", "user_message": "去大理玩3天"}, deps
    )
    assert route_from_entry(s_dali) == "destination_weather_advisor"
    adv_dali = await destination_weather_advisor(s_dali, deps)
    assert adv_dali["hitl1_required"] is True
    assert route_after_advisor(adv_dali) == "hitl1_wait"
    assert adv_dali["hitl1_payload"] is not None
    assert "AMAP_API_KEY" in adv_dali["hitl1_payload"].prompt_message

    # 3. 入口 A 显式唯一日期 + 唯一支持城市 + days -> 跳过 HITL #1（缺 origin_city 不单独拦）
    future = (shanghai_today() + dt.timedelta(days=3)).isoformat()
    s_exact = await load_memory_and_route(
        {"user_id": "u1", "thread_id": "t3", "user_message": f"{future}去杭州玩3天"}, deps
    )
    adv_exact = await destination_weather_advisor(s_exact, deps)
    assert adv_exact["hitl1_required"] is False
    assert route_after_advisor(adv_exact) == "dispatch_workers"
    assert adv_exact["trip_request"] is not None
    assert adv_exact["trip_request"].destination == "杭州"
    assert adv_exact["trip_request"].origin_city is None
    assert [w.date for w in adv_exact["weather_days"]] == [
        (shanghai_today() + dt.timedelta(days=3 + i)).isoformat() for i in range(3)
    ]

    # 4. 入口 A 相对日期区间 + 过去日期 + 入口 B -> 一律触发 HITL #1
    for msg in ("下周去杭州玩3天", "2020-01-01去杭州玩3天", "近期想找个暖和海边吃美食的地方玩3天"):
        s_case = await load_memory_and_route(
            {"user_id": "u1", "thread_id": "t4", "user_message": msg}, deps
        )
        adv_case = await destination_weather_advisor(s_case, deps)
        assert adv_case["hitl1_required"] is True
        assert route_after_advisor(adv_case) == "hitl1_wait"
        assert isinstance(adv_case["hitl1_payload"], HITL1Payload)
        assert len(adv_case["hitl1_payload"].date_windows) >= 1


@pytest.mark.asyncio
async def test_hitl1_wait_idempotent_zero_duplicate_llm_calls_and_restart_mark(
    tmp_path: Path,
) -> None:
    calls: list[str] = []
    deps = _make_deps(tmp_path, llm_spy=calls)

    async def _route_node(state: TripGraphState) -> dict[str, Any]:
        return await load_memory_and_route(state, deps)

    async def _adv_node(state: TripGraphState) -> dict[str, Any]:
        return await destination_weather_advisor(state, deps)

    async def _apply_node(state: TripGraphState) -> dict[str, Any]:
        return await apply_hitl1_decision(state, deps)

    async def _dispatch_stub(state: TripGraphState) -> dict[str, Any]:
        return {}

    g = StateGraph(TripGraphState)
    g.add_node("load", _route_node)
    g.add_node("destination_weather_advisor", _adv_node)
    g.add_node("hitl1_wait", hitl1_wait)
    g.add_node("apply_h1", _apply_node)
    g.add_node("dispatch_workers", _dispatch_stub)
    g.add_edge(START, "load")
    g.add_edge("load", "destination_weather_advisor")
    g.add_conditional_edges(
        "destination_weather_advisor",
        route_after_advisor,
        ["hitl1_wait", "dispatch_workers"],
    )
    g.add_edge("hitl1_wait", "apply_h1")
    g.add_conditional_edges(
        "apply_h1",
        route_after_hitl1,
        ["destination_weather_advisor", "dispatch_workers"],
    )
    g.add_edge("dispatch_workers", END)
    app = g.compile(
        checkpointer=InMemorySaver(
            serde=build_checkpoint_serializer(extra_models=AGENT_STATE_MODELS)
        )
    )

    cfg = {"configurable": {"thread_id": "th1"}}
    await app.ainvoke({"user_id": "u1", "thread_id": "th1", "user_message": "下周去杭州玩3天"}, cfg)
    calls_before_resume = len(calls)

    target_date = (shanghai_today() + dt.timedelta(days=5)).isoformat()
    res = await app.ainvoke(
        Command(
            resume={
                "action": "confirm",
                "destination": "杭州",
                "start_date": target_date,
                "days": 3,
            }
        ),
        cfg,
    )
    assert len(calls) == calls_before_resume
    assert res["trip_request"] is not None
    assert res["trip_request"].start_date == target_date
    assert [w.date for w in res["weather_days"]] == [
        (dt.date.fromisoformat(target_date) + dt.timedelta(days=i)).isoformat() for i in range(3)
    ]

    # restart_trip 节点必须保持只设标记不覆写原 itinerary，并继承忌口与节奏
    prev_itinerary = TripItinerary(
        request=TripRequest(
            destination="杭州",
            days=3,
            start_date=target_date,
            dietary_restrictions=["不吃辣"],
            pace="relaxed",
        )
    )
    r_mark = await mark_restart(
        {
            "user_id": "u1",
            "thread_id": "th1",
            "user_message": "改去成都",
            "intent": TripIntent(destination="成都", days=4),
            "user_preferences": None,
            "current_itinerary": prev_itinerary,
        },
        deps,
    )
    assert r_mark["restart_requested"] is True
    assert r_mark["restart_intent"] is not None
    assert r_mark["restart_intent"].destination == "成都"
    assert "不吃辣" in r_mark["restart_intent"].dietary_restrictions
    assert r_mark["restart_intent"].pace == "relaxed"
    assert "current_itinerary" not in r_mark


@pytest.mark.asyncio
async def test_hitl1_revise_isolation_and_confirmed_city_weather_resolution(
    tmp_path: Path,
) -> None:
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()
    await app_db.save_user_preferences(
        UserPreferences(
            user_id="u_mem",
            origin_city="南京",
            dietary_restrictions=["少油"],
            pace="relaxed",
        )
    )
    tracer = TraceCollector("r_entry", "th_entry")
    deps = _make_deps(tmp_path, app_db=app_db, tracer=tracer)

    async def _route_node(state: TripGraphState) -> dict[str, Any]:
        return await load_memory_and_route(state, deps)

    async def _adv_node(state: TripGraphState) -> dict[str, Any]:
        return await destination_weather_advisor(state, deps)

    async def _apply_node(state: TripGraphState) -> dict[str, Any]:
        return await apply_hitl1_decision(state, deps)

    async def _dispatch_stub(state: TripGraphState) -> dict[str, Any]:
        return {}

    g = StateGraph(TripGraphState)
    g.add_node("load", _route_node)
    g.add_node("destination_weather_advisor", _adv_node)
    g.add_node("hitl1_wait", hitl1_wait)
    g.add_node("apply_h1", _apply_node)
    g.add_node("dispatch_workers", _dispatch_stub)
    g.add_edge(START, "load")
    g.add_edge("load", "destination_weather_advisor")
    g.add_conditional_edges(
        "destination_weather_advisor",
        route_after_advisor,
        ["hitl1_wait", "dispatch_workers"],
    )
    g.add_edge("hitl1_wait", "apply_h1")
    g.add_conditional_edges(
        "apply_h1",
        route_after_hitl1,
        ["destination_weather_advisor", "dispatch_workers"],
    )
    g.add_edge("dispatch_workers", END)
    app = g.compile(
        checkpointer=InMemorySaver(
            serde=build_checkpoint_serializer(extra_models=AGENT_STATE_MODELS)
        )
    )

    cfg = {"configurable": {"thread_id": "th_entry"}}
    # 入口 B 启动 -> 加载偏好（南京/少油/relaxed），停在 HITL #1
    await app.ainvoke(
        {
            "user_id": "u_mem",
            "thread_id": "th_entry",
            "user_message": "近期想找个暖和海边吃美食的地方玩2天",
        },
        cfg,
    )
    st1 = (await app.aget_state(cfg)).values
    assert st1["committed_user_messages"] == ["近期想找个暖和海边吃美食的地方玩2天"]
    assert st1["intent"].origin_city == "南京"
    assert "少油" in st1["intent"].dietary_restrictions

    # 纯文本 revise -> 仅写入 hitl_revise_messages，绝不污染 committed_user_messages
    await app.ainvoke(Command(resume="还是去杭州吧"), cfg)
    st_rev = (await app.aget_state(cfg)).values
    assert st_rev["hitl_revise_messages"] == ["还是去杭州吧"]
    assert st_rev["committed_user_messages"] == ["近期想找个暖和海边吃美食的地方玩2天"]
    assert st_rev["intent"].destination == "杭州"
    assert st_rev["intent"].days == 2

    # 确认切换至与预加载不同城市（成都）及指定出发日 -> Pre-flight Ruling #2 必须匹配成都天气
    target_start = (shanghai_today() + dt.timedelta(days=6)).isoformat()
    res = await app.ainvoke(
        Command(
            resume={
                "action": "confirm",
                "destination": "成都",
                "start_date": target_start,
                "days": 2,
            }
        ),
        cfg,
    )
    assert res["trip_request"] is not None
    assert res["trip_request"].destination == "成都"
    assert res["trip_request"].origin_city == "南京"
    assert [w.date for w in res["weather_days"]] == [
        target_start,
        (dt.date.fromisoformat(target_start) + dt.timedelta(days=1)).isoformat(),
    ]
    # 验证成都预报与天气服务直查一致
    cd_pt = await deps.map_service.geocode_city("成都")
    assert cd_pt is not None
    cd_forecast = await deps.weather_service.get_forecast("成都", cd_pt, days=16)
    expected_cd = [w for w in cd_forecast.days if w.date in {d.date for d in res["weather_days"]}]
    assert [w.model_dump() for w in res["weather_days"]] == [w.model_dump() for w in expected_cd]

    # 验证 active itinerary 路由与 general_qa 路由 + TraceCollector spans
    s_replan = await load_memory_and_route(
        {
            "user_id": "u_mem",
            "thread_id": "th_entry",
            "user_message": "第二天改轻松点，我想吃火锅",
            "current_itinerary": TripItinerary(request=res["trip_request"]),
        },
        deps,
    )
    assert route_from_entry(s_replan) == "delta_planner"

    s_restart = await load_memory_and_route(
        {
            "user_id": "u_mem",
            "thread_id": "th_entry",
            "user_message": "改去北京玩3天",
            "current_itinerary": TripItinerary(request=res["trip_request"]),
        },
        deps,
    )
    assert route_from_entry(s_restart) == "mark_restart"

    s_qa = await load_memory_and_route(
        {"user_id": "u_mem", "thread_id": "th_qa", "user_message": "西湖一般什么时候去最好"},
        deps,
    )
    assert route_from_entry(s_qa) == "general_responder"
    qa_resp = await general_responder(s_qa, deps)
    assert qa_resp["general_reply"]
    summary = tracer.finalize()
    assert any(sp.node == "load_memory_and_route" for sp in summary.spans)


@pytest.mark.asyncio
async def test_hitl1_revise_confirm_date_shadowing_and_rejected_city_guard(
    tmp_path: Path,
) -> None:
    deps = _make_deps(tmp_path)
    today = shanghai_today()
    old_explicit = (today + dt.timedelta(days=12)).isoformat()
    new_explicit = (today + dt.timedelta(days=4)).isoformat()

    # 1. 原先有显式 start_date，revise 改为相对表达“下周” -> 必须清空旧 start_date，重算为“下周”窗口
    rev_rel = await apply_hitl1_decision(
        {
            "intent": TripIntent(destination="杭州", days=3, start_date=old_explicit),
            "hitl1_decision": HITL1ResumeInput(action="revise", message="改成下周去杭州"),
        },
        deps,
    )
    assert rev_rel["intent"].raw_date_expr == "下周"
    assert rev_rel["intent"].start_date is None
    adv_rel = await destination_weather_advisor({"intent": rev_rel["intent"]}, deps)
    assert adv_rel["hitl1_required"] is True
    assert all(w.start_date != old_explicit for w in adv_rel["date_windows"])

    # 2. 原先有 raw_date_expr="下周"，revise 覆盖 start_date -> 清空 raw_date_expr
    rev_exact = await apply_hitl1_decision(
        {
            "intent": rev_rel["intent"],
            "hitl1_decision": HITL1ResumeInput(action="revise", start_date=new_explicit),
        },
        deps,
    )
    assert rev_exact["intent"].start_date == new_explicit
    assert rev_exact["intent"].raw_date_expr is None
    adv_exact = await destination_weather_advisor({"intent": rev_exact["intent"]}, deps)
    assert adv_exact["hitl1_required"] is False
    assert adv_exact["trip_request"] is not None
    assert adv_exact["trip_request"].start_date == new_explicit

    # 3. confirm 未显式传 start_date 时，优先采纳目标城市推荐窗口而非过时/跨城 intent.start_date
    cd_win_start = (today + dt.timedelta(days=6)).isoformat()
    cd_win_end = (today + dt.timedelta(days=7)).isoformat()
    payload = HITL1Payload(
        destinations=[
            DestinationOption(
                city="成都",
                reason="推荐",
                best_window=DateWindowOption(
                    start_date=cd_win_start,
                    end_date=cd_win_end,
                    score=92,
                ),
            )
        ],
        date_windows=[
            DateWindowOption(
                start_date=old_explicit,
                end_date=(today + dt.timedelta(days=3)).isoformat(),
                score=80,
            )
        ],
    )
    confirm_cross = await apply_hitl1_decision(
        {
            "intent": TripIntent(destination="杭州", days=2, start_date="2020-01-01"),
            "hitl1_payload": payload,
            "hitl1_decision": HITL1ResumeInput(action="confirm", destination="成都"),
        },
        deps,
    )
    assert confirm_cross["trip_request"] is not None
    assert confirm_cross["trip_request"].destination == "成都"
    assert confirm_cross["trip_request"].start_date == cd_win_start

    # 4. confirm 不支持城市（大理）被拒时，不得将回退 final_start 写回 intent.start_date
    rejected = await apply_hitl1_decision(
        {
            "intent": TripIntent(destination="大理", days=2, start_date=None),
            "hitl1_payload": HITL1Payload(prompt_message="请选择城市"),
            "hitl1_decision": HITL1ResumeInput(action="confirm", destination="大理"),
        },
        deps,
    )
    assert rejected["hitl1_required"] is True
    assert rejected["trip_request"] is None
    assert rejected["intent"].start_date is None


@pytest.mark.asyncio
async def test_entry_b_live_mcp_does_not_restrict_prompt_to_six_mock_cities(
    tmp_path: Path,
) -> None:
    from trip_agent.agent.nodes_entry import _supported_domestic_cities
    from trip_agent.agent.state import DestinationRecommendationList
    from trip_agent.mcp_client.base import MapProvider
    from trip_agent.schemas import GeoPoint, TransitLeg, WeatherDay

    class _LiveStubProvider(MapProvider):
        @property
        def provider_name(self) -> str:
            return "amap_mcp"

        def supported_cities(self) -> tuple[str, ...] | None:
            return None

        async def list_tools(self) -> list[str]:
            return []

        async def search_poi(self, keywords: str, city: str) -> list[dict[str, Any]]:
            return []

        async def search_around(
            self, location: GeoPoint, keywords: str, radius_m: int = 5000
        ) -> list[dict[str, Any]]:
            return []

        async def geocode_city(self, city: str) -> GeoPoint | None:
            return GeoPoint(lng=109.5119, lat=18.2528)

        async def get_poi_detail(self, poi_id: str) -> dict[str, Any] | None:
            return None

        async def get_weather(self, city: str) -> list[WeatherDay]:
            return []

        async def get_route(
            self, origin: GeoPoint, destination: GeoPoint, mode: Any, city: str = ""
        ) -> TransitLeg:
            raise NotImplementedError

        async def get_distances(
            self, origins: list[GeoPoint], destination: GeoPoint, mode: Any
        ) -> list[tuple[int, int]]:
            return []

    deps = _make_deps(tmp_path)
    deps.map_service = MapService(
        settings=deps.settings,
        provider=_LiveStubProvider(),
        cache=deps.map_service.cache,
    )
    assert _supported_domestic_cities(deps) is None

    captured_prompts: list[str] = []
    orig_structured = deps.llm_client.complete_structured

    async def _spy_structured(sys_p: str, usr_p: str, model: Any, **kw: Any) -> Any:
        if model is DestinationRecommendationList:
            captured_prompts.append(usr_p)
            return DestinationRecommendationList(
                destinations=[
                    DestinationOption(city="三亚", reason="热带海滨", highlights=["亚龙湾"]),
                    DestinationOption(city="台北", reason="美食夜市", highlights=["士林夜市"]),
                ]
            )
        return await orig_structured(sys_p, usr_p, model, **kw)

    deps.llm_client.complete_structured = _spy_structured  # type: ignore[method-assign]

    adv = await destination_weather_advisor(
        {
            "user_id": "u_live",
            "thread_id": "t_live",
            "user_message": "想找个暖和的海边城市玩3天",
            "intent": TripIntent(days=3),
        },
        deps,
    )
    assert len(captured_prompts) == 1
    assert "可选支持城市" not in captured_prompts[0]
    assert "杭州、成都、厦门、上海、北京、西安" not in captured_prompts[0]
    assert [opt.city for opt in adv["destination_options"]] == ["三亚", "台北"]


@pytest.mark.asyncio
async def test_load_memory_and_route_resets_transient_fields_on_new_trip(tmp_path: Path) -> None:
    from trip_agent.schemas import GeoPoint, GroundedPOI

    deps = _make_deps(tmp_path)
    stale_poi = GroundedPOI(
        poi_id="STALE_1",
        name="旧景点",
        city="杭州",
        location=GeoPoint(lng=120.1, lat=30.2),
    )
    out = await load_memory_and_route(
        {
            "user_id": "u_reset",
            "thread_id": "t_reset",
            "user_message": "下周去杭州玩2天",
            "hotel_keyword": "旧酒店关键词",
            "poi_keywords": ["旧景点关键词"],
            "selected_hotel": stale_poi,
            "confirmed_pois": [stale_poi],
        },
        deps,
    )
    assert out["route"] == "new_trip"
    assert out["hotel_keyword"] is None
    assert out["poi_keywords"] == []
    assert out["selected_hotel"] is None
    assert out["confirmed_pois"] == []


@pytest.mark.asyncio
async def test_apply_hitl1_decision_ignores_whitespace_message_and_logs_default_coord_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    from trip_agent.agent.nodes_entry import _DEFAULT_CITY_POINT, _resolve_city_location

    calls: list[str] = []
    deps = _make_deps(tmp_path, llm_spy=calls)
    res = await apply_hitl1_decision(
        {
            "intent": TripIntent(destination="杭州", days=2),
            "hitl1_decision": HITL1ResumeInput(action="revise", message="   \t  "),
            "hitl_revise_messages": ["之前意见"],
        },
        deps,
    )
    assert calls == []
    assert res["hitl_revise_messages"] == ["之前意见"]

    async def _none_geocode(city: str) -> None:
        return None

    monkeypatch.setattr(deps.map_service, "geocode_city", _none_geocode)
    with caplog.at_level(logging.WARNING):
        pt = await _resolve_city_location("未知城市", deps)
    assert pt == _DEFAULT_CITY_POINT
    assert any("未知城市" in rec.message for rec in caplog.records)
