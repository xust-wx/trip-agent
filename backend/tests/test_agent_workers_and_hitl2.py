from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from trip_agent.agent.nodes_workers import (
    dispatch_workers,
    dispatch_workers_node,
    hitl2_wait,
    pool_merger,
    revise_router,
    route_after_hitl2,
    route_after_validate_custom,
    validate_custom_pois,
    worker_hotels,
    worker_pois,
    worker_restaurants,
)
from trip_agent.agent.state import GraphDependencies, HITL2ResumeInput, TripGraphState
from trip_agent.core import Settings, SQLiteCache
from trip_agent.llm import create_llm_client
from trip_agent.mcp_client import MapService
from trip_agent.observability import TraceCollector
from trip_agent.schemas import TripRequest
from trip_agent.tools import SearchService, WeatherService


def _deps(
    tmp_path: Path,
    llm_spy: list[str] | None = None,
    tracer: TraceCollector | None = None,
) -> GraphDependencies:
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "c.db"),
    )
    cache = SQLiteCache(settings.resolved_cache_db_path)
    llm = create_llm_client(
        settings,
        on_usage=tracer.record_llm_usage if tracer is not None else None,
    )
    if llm_spy is not None:
        orig = llm.complete_structured

        async def _wrap(s: str, u: str, m: Any, **kw: Any) -> Any:
            llm_spy.append(m.__name__)
            return await orig(s, u, m, **kw)

        llm.complete_structured = _wrap  # type: ignore[method-assign]
    return GraphDependencies(
        settings=settings,
        llm_client=llm,
        map_service=MapService(settings=settings, cache=cache),
        weather_service=WeatherService(settings=settings, cache=cache),
        search_service=SearchService(settings=settings, cache=cache),
        tracer=tracer,
    )


@pytest.mark.asyncio
async def test_send_defer_single_worker_revise_and_custom_poi_validation_loop(
    tmp_path: Path,
) -> None:
    llm_calls: list[str] = []
    deps = _deps(tmp_path, llm_spy=llm_calls)
    counts = {"pois": 0, "hotels": 0, "restaurants": 0, "merger": 0}

    async def w_p(st: TripGraphState) -> dict[str, Any]:
        counts["pois"] += 1
        return await worker_pois(st, deps)

    async def w_h(st: TripGraphState) -> dict[str, Any]:
        counts["hotels"] += 1
        return await worker_hotels(st, deps)

    async def w_r(st: TripGraphState) -> dict[str, Any]:
        counts["restaurants"] += 1
        return await worker_restaurants(st, deps)

    async def m_node(st: TripGraphState) -> dict[str, Any]:
        counts["merger"] += 1
        return await pool_merger(st, deps)

    async def rev_node(st: TripGraphState) -> dict[str, Any]:
        return await revise_router(st, deps)

    async def val_node(st: TripGraphState) -> dict[str, Any]:
        return await validate_custom_pois(st, deps)

    async def opt_stub(st: TripGraphState) -> dict[str, Any]:
        return {"execution_mode": "full_optimize"}

    g = StateGraph(TripGraphState)
    g.add_node("worker_pois", w_p)
    g.add_node("worker_hotels", w_h)
    g.add_node("worker_restaurants", w_r)
    g.add_node("pool_merger", m_node, defer=True)
    g.add_node("hitl2_wait", hitl2_wait)
    g.add_node("revise_router", rev_node)
    g.add_node("validate_custom_pois", val_node)
    g.add_node("spatio_temporal_optimizer", opt_stub)

    g.add_conditional_edges(
        START, dispatch_workers, ["worker_pois", "worker_hotels", "worker_restaurants"]
    )
    g.add_edge("worker_pois", "pool_merger")
    g.add_edge("worker_hotels", "pool_merger")
    g.add_edge("worker_restaurants", "pool_merger")
    g.add_edge("pool_merger", "hitl2_wait")
    g.add_conditional_edges(
        "hitl2_wait", route_after_hitl2, ["revise_router", "validate_custom_pois"]
    )
    g.add_conditional_edges(
        "revise_router",
        dispatch_workers,
        ["worker_pois", "worker_hotels", "worker_restaurants"],
    )
    g.add_conditional_edges(
        "validate_custom_pois",
        route_after_validate_custom,
        ["hitl2_wait", "spatio_temporal_optimizer"],
    )
    g.add_edge("spatio_temporal_optimizer", END)
    app = g.compile(checkpointer=InMemorySaver())

    req = TripRequest(destination="杭州", days=2, start_date="2026-12-10", origin_city=None)
    cfg = {"configurable": {"thread_id": "t_workers"}}

    # 1. 初次全发：3路各1次 + merger 精确1次；缺少 origin_city 时必须给机场/高铁站接驳建议
    await app.ainvoke({"trip_request": req, "revise_scope": "all"}, cfg)
    assert counts == {"pois": 1, "hotels": 1, "restaurants": 1, "merger": 1}
    st1 = (await app.aget_state(cfg)).values
    orig_poi_ids = [p.poi_id for p in st1["poi_pool"]]
    orig_rest_ids = [r.poi_id for r in st1["restaurant_pool"]]
    assert st1["logistics_advice"].hub_transfer_tips != ""
    assert st1["logistics_advice"].intercity_options == []

    # 2. 仅刷新酒店：只重跑 worker_hotels + merger 1次，景点和餐厅池原样保留
    await app.ainvoke(Command(resume={"action": "revise", "message": "酒店换全季"}), cfg)
    assert counts == {"pois": 1, "hotels": 2, "restaurants": 1, "merger": 2}
    st2 = (await app.aget_state(cfg)).values
    assert [p.poi_id for p in st2["poi_pool"]] == orig_poi_ids
    assert [r.poi_id for r in st2["restaurant_pool"]] == orig_rest_ids
    assert any("全季" in h.name for h in st2["hotel_pool"])

    # 3. 确认并传入虚构自定义景点 "西湖海底水晶宫" -> 拦截并回跳 hitl2_wait 且不重跑任何 Worker
    llm_count_before_val = len(llm_calls)
    await app.ainvoke(Command(resume={"action": "confirm", "custom_pois": ["西湖海底水晶宫"]}), cfg)
    assert counts["merger"] == 2
    assert (
        len(llm_calls) == llm_count_before_val
    )  # hitl2_wait + validate_custom_pois 零重复 LLM 调用
    st3 = await app.aget_state(cfg)
    assert "hitl2_wait" in st3.next
    assert any("西湖海底水晶宫" in err for err in st3.values["custom_poi_errors"])

    # 4. 改填真实景点 "灵隐寺" -> 校验通过放行到 optimizer
    res = await app.ainvoke(
        Command(
            resume={
                "action": "confirm",
                "selected_poi_ids": orig_poi_ids[:3],
                "custom_pois": ["灵隐寺"],
            }
        ),
        cfg,
    )
    assert any("灵隐寺" in p.name for p in res["confirmed_pois"])
    assert res["custom_poi_errors"] == []
    assert res["working_buckets"] == []
    assert res["repair_rounds"] == 0
    assert res["repair_exhausted"] is False
    assert res["banned_restaurant_ids"] == []
    assert res["selected_hotel"] is not None


@pytest.mark.asyncio
async def test_worker_disjoint_write_keys_and_domain_behaviors(tmp_path: Path) -> None:
    tracer = TraceCollector(run_id="r_w", thread_id="t_w")
    deps = _deps(tmp_path, tracer=tracer)
    req = TripRequest(
        destination="北京",
        days=2,
        start_date="2026-12-10",
        origin_city="上海",
        must_visit=["故宫博物院"],
        avoid=["798艺术区", "博物馆"],
        dietary_restrictions=["不吃辣"],
    )
    state: TripGraphState = {"trip_request": req, "revise_scope": "all"}

    assert dispatch_workers_node(state) == {}
    assert [s.node for s in dispatch_workers({"revise_scope": "all"})] == [
        "worker_pois",
        "worker_hotels",
        "worker_restaurants",
    ]
    assert [s.node for s in dispatch_workers({"revise_scope": "pois"})] == ["worker_pois"]
    assert [s.node for s in dispatch_workers({"revise_scope": "hotels"})] == ["worker_hotels"]
    assert [s.node for s in dispatch_workers({"revise_scope": "restaurants"})] == [
        "worker_restaurants"
    ]

    p_out = await worker_pois(state, deps)
    h_out = await worker_hotels(state, deps)
    r_out = await worker_restaurants(state, deps)

    # 严格不交写键检查（Ruling #3）
    assert set(p_out.keys()) == {
        "poi_pool",
        "total_candidates",
        "poi_sources",
        "must_visit_warnings",
    }
    assert set(h_out.keys()) == {"hotel_pool", "hotel_sources"}
    assert set(r_out.keys()) == {"restaurant_pool", "logistics_advice", "food_sources"}

    # avoid 过滤但豁免 must_visit 覆盖
    poi_names = [p.name for p in p_out["poi_pool"]]
    assert any("故宫" in name for name in poi_names)
    assert all("798" not in name for name in poi_names)
    assert p_out["total_candidates"] >= len(p_out["poi_pool"])

    # 指定 origin_city 时包含城际交通与费用估算
    advice = r_out["logistics_advice"]
    assert advice.origin_city == "上海"
    assert len(advice.intercity_options) >= 1
    assert advice.estimated_intercity_cost_cny > 0
    assert advice.hub_transfer_tips != ""

    summary = tracer.finalize()
    worker_spans = [sp for sp in summary.spans if sp.worker_id is not None]
    assert {sp.worker_id for sp in worker_spans} == {
        "worker_pois",
        "worker_hotels",
        "worker_restaurants",
    }


@pytest.mark.asyncio
async def test_custom_hotel_validation_and_revise_message_isolation(tmp_path: Path) -> None:
    deps = _deps(tmp_path)
    req = TripRequest(destination="北京", days=2, start_date="2026-12-10")
    g = StateGraph(TripGraphState)
    g.add_node("dispatch", dispatch_workers_node)
    g.add_node("worker_pois", partial(worker_pois, deps=deps))
    g.add_node("worker_hotels", partial(worker_hotels, deps=deps))
    g.add_node("worker_restaurants", partial(worker_restaurants, deps=deps))
    g.add_node("pool_merger", partial(pool_merger, deps=deps), defer=True)
    g.add_node("hitl2_wait", hitl2_wait)
    g.add_node("revise_router", partial(revise_router, deps=deps))
    g.add_node("validate_custom_pois", partial(validate_custom_pois, deps=deps))

    g.add_edge(START, "dispatch")
    g.add_conditional_edges(
        "dispatch", dispatch_workers, ["worker_pois", "worker_hotels", "worker_restaurants"]
    )
    g.add_edge("worker_pois", "pool_merger")
    g.add_edge("worker_hotels", "pool_merger")
    g.add_edge("worker_restaurants", "pool_merger")
    g.add_edge("pool_merger", "hitl2_wait")
    g.add_conditional_edges(
        "hitl2_wait", route_after_hitl2, ["revise_router", "validate_custom_pois"]
    )
    g.add_conditional_edges(
        "revise_router",
        dispatch_workers,
        ["worker_pois", "worker_hotels", "worker_restaurants"],
    )
    g.add_conditional_edges(
        "validate_custom_pois",
        route_after_validate_custom,
        {"hitl2_wait": "hitl2_wait", "spatio_temporal_optimizer": END},
    )
    app = g.compile(checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "t_custom_hotel"}}

    await app.ainvoke(
        {"trip_request": req, "revise_scope": "all", "committed_user_messages": ["去北京玩2天"]},
        cfg,
    )
    # 纯文本饮食修订仅进入 hitl_revise_messages，不污染 committed_user_messages
    await app.ainvoke(Command(resume="餐厅想吃火锅且不吃海鲜"), cfg)
    st_rev = (await app.aget_state(cfg)).values
    assert st_rev["revise_scope"] == "restaurants"
    assert st_rev["committed_user_messages"] == ["去北京玩2天"]
    assert "餐厅想吃火锅且不吃海鲜" in st_rev["hitl_revise_messages"]

    # 虚构自定义酒店被拦截
    await app.ainvoke(Command(resume={"action": "confirm", "custom_hotel": "火星银河大酒店"}), cfg)
    st_err = await app.aget_state(cfg)
    assert "hitl2_wait" in st_err.next
    assert any("火星银河大酒店" in e for e in st_err.values["custom_poi_errors"])

    # 真实酒店放行
    res = await app.ainvoke(Command(resume={"action": "confirm", "custom_hotel": "全季酒店"}), cfg)
    assert res["selected_hotel"] is not None
    assert "全季" in res["selected_hotel"].name
    assert res["custom_poi_errors"] == []


@pytest.mark.asyncio
async def test_revise_router_empty_message_structured_ignores_stale_user_message(
    tmp_path: Path,
) -> None:
    llm_calls: list[str] = []
    deps = _deps(tmp_path, llm_spy=llm_calls)
    req = TripRequest(destination="北京", days=2, start_date="2026-12-10")

    # 1. 单元验证：decision.message 为 None/空白时忽略陈旧 user_message 且零 LLM 调用
    for msg_val in (None, "   "):
        stale_state: TripGraphState = {
            "trip_request": req,
            "user_message": "去北京玩2天，酒店换全季",
            "hitl_revise_messages": [],
            "hitl2_decision": HITL2ResumeInput(
                action="revise",
                message=msg_val,
                dietary_restrictions=["不吃辣"],
            ),
        }
        out = await revise_router(stale_state, deps)
        assert llm_calls == []
        assert out["revise_scope"] == "restaurants"
        assert out["hotel_keyword"] is None
        assert out["hitl_revise_messages"] == []
        assert out["trip_request"].dietary_restrictions == ["不吃辣"]

    # 2. 图内回归：结构化仅改忌口时只刷新餐厅池
    counts = {"pois": 0, "hotels": 0, "restaurants": 0, "merger": 0}

    async def w_p(st: TripGraphState) -> dict[str, Any]:
        counts["pois"] += 1
        return await worker_pois(st, deps)

    async def w_h(st: TripGraphState) -> dict[str, Any]:
        counts["hotels"] += 1
        return await worker_hotels(st, deps)

    async def w_r(st: TripGraphState) -> dict[str, Any]:
        counts["restaurants"] += 1
        return await worker_restaurants(st, deps)

    async def m_node(st: TripGraphState) -> dict[str, Any]:
        counts["merger"] += 1
        return await pool_merger(st, deps)

    g = StateGraph(TripGraphState)
    g.add_node("worker_pois", w_p)
    g.add_node("worker_hotels", w_h)
    g.add_node("worker_restaurants", w_r)
    g.add_node("pool_merger", m_node, defer=True)
    g.add_node("hitl2_wait", hitl2_wait)
    g.add_node("revise_router", partial(revise_router, deps=deps))
    g.add_node("validate_custom_pois", partial(validate_custom_pois, deps=deps))

    g.add_conditional_edges(
        START, dispatch_workers, ["worker_pois", "worker_hotels", "worker_restaurants"]
    )
    g.add_edge("worker_pois", "pool_merger")
    g.add_edge("worker_hotels", "pool_merger")
    g.add_edge("worker_restaurants", "pool_merger")
    g.add_edge("pool_merger", "hitl2_wait")
    g.add_conditional_edges(
        "hitl2_wait", route_after_hitl2, ["revise_router", "validate_custom_pois"]
    )
    g.add_conditional_edges(
        "revise_router",
        dispatch_workers,
        ["worker_pois", "worker_hotels", "worker_restaurants"],
    )
    g.add_conditional_edges(
        "validate_custom_pois",
        route_after_validate_custom,
        {"hitl2_wait": "hitl2_wait", "spatio_temporal_optimizer": END},
    )
    app = g.compile(checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "t_empty_msg_revise"}}

    await app.ainvoke(
        {
            "trip_request": req,
            "revise_scope": "all",
            "user_message": "去北京玩2天，酒店换全季",
        },
        cfg,
    )
    llm_before = len(llm_calls)
    await app.ainvoke(
        Command(resume={"action": "revise", "dietary_restrictions": ["不吃辣"]}),
        cfg,
    )
    assert len(llm_calls) == llm_before
    assert counts == {"pois": 1, "hotels": 1, "restaurants": 2, "merger": 2}
    st = (await app.aget_state(cfg)).values
    assert st["revise_scope"] == "restaurants"
    assert st["hitl_revise_messages"] == []
    assert st["trip_request"].dietary_restrictions == ["不吃辣"]


@pytest.mark.asyncio
async def test_worker_search_poi_and_ground_candidate_degrade_gracefully_on_amap_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from trip_agent.agent.nodes_workers import _find_city_hub_name
    from trip_agent.mcp_client import AMapAPIError

    deps = _deps(tmp_path)

    async def _fail_search_poi(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        raise AMapAPIError("rate limited")

    async def _fail_ground_candidate(*args: Any, **kwargs: Any) -> Any:
        raise AMapAPIError("grounding rate limited")

    monkeypatch.setattr(deps.map_service, "search_poi", _fail_search_poi)

    hub = await _find_city_hub_name("杭州", deps)
    assert hub == "杭州站/机场"

    req = TripRequest(
        destination="杭州",
        days=2,
        start_date="2026-12-10",
        hotel_name="杭州西湖国宾馆",
    )
    h_out = await worker_hotels({"trip_request": req}, deps)
    assert "hotel_pool" in h_out
    assert isinstance(h_out["hotel_pool"], list)

    async def _one_hotel_hit(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return [{"poi_id": "H_ERR", "name": "国宾馆", "location": "120.1,30.2", "type": "住宿服务"}]

    async def _fail_detail(*args: Any, **kwargs: Any) -> dict[str, Any] | None:
        raise AMapAPIError("detail failed")

    monkeypatch.setattr(deps.map_service, "search_poi", _one_hotel_hit)
    monkeypatch.setattr(deps.map_service, "get_poi_detail", _fail_detail)
    h_out_detail_err = await worker_hotels({"trip_request": req}, deps)
    assert "hotel_pool" in h_out_detail_err

    monkeypatch.setattr(deps.map_service, "ground_candidate", _fail_ground_candidate)
    v_out = await validate_custom_pois(
        {
            "trip_request": req,
            "hitl2_decision": HITL2ResumeInput(
                action="confirm",
                custom_pois=["灵隐寺"],
                custom_hotel="西湖国宾馆",
            ),
        },
        deps,
    )
    assert len(v_out["custom_poi_errors"]) == 2
    assert any("灵隐寺" in err for err in v_out["custom_poi_errors"])
    assert any("西湖国宾馆" in err for err in v_out["custom_poi_errors"])
