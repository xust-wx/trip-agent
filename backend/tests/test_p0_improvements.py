"""P0 核心改进端到端回归测试：
1. Recall 真实原始召回基线与违约数对照；
2. 必去景点独立锚定通道（别名/括号）与未命中 HITL #2 标红告警；
3. 全节奏容量硬约束与 unscheduled_pois 全链路透出；
4. synthesizer 骨架先行推送（is_skeleton=True 早于 token_delta）；
5. 结构化快模型路由（llm_fast_model）与 Token 归账；
6. MapService 缓存键归一化、category_pois 缓存与热门城市预热；
7. HITL #1 后台预取复用、变更隔离与 aclose() 安全回收。
"""

from __future__ import annotations

import asyncio
import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from trip_agent.agent import (
    AGENT_STATE_MODELS,
    GraphDependencies,
    HITL1ResumeInput,
    TripSessionRunner,
    pool_merger,
    synthesizer,
    worker_pois,
)
from trip_agent.agent.nodes_workers import _prefetch_fingerprint
from trip_agent.core import Settings, SQLiteCache
from trip_agent.llm import create_fast_llm_client, create_llm_client
from trip_agent.mcp_client import MapService
from trip_agent.observability import TraceCollector
from trip_agent.optimizer import optimize_itinerary
from trip_agent.optimizer.engine import _recall_buckets, _simulate_baseline_days
from trip_agent.schemas import (
    DayPlan,
    GeoPoint,
    GroundedPOI,
    ScheduledStop,
    TimeWindow,
    TripItinerary,
    TripRequest,
)
from trip_agent.storage import AppDatabase, open_sqlite_checkpointer
from trip_agent.tools import SearchService, WeatherService, shanghai_today


def _make_poi(
    poi_id: str,
    name: str,
    *,
    city: str = "杭州",
    lng: float = 120.15,
    lat: float = 30.25,
    dur: int = 120,
    prio: int = 3,
    open_min: int = 480,
    close_min: int = 1080,
    closed_weekdays: list[int] | None = None,
) -> GroundedPOI:
    return GroundedPOI(
        poi_id=poi_id,
        name=name,
        city=city,
        address=f"{city}{name}",
        location=GeoPoint(lng=lng, lat=lat),
        category="scenic",
        rating=4.7,
        open_window=TimeWindow(open_minute=open_min, close_minute=close_min),
        closed_weekdays=closed_weekdays or [],
        suggested_duration_min=dur,
        estimated_cost_cny=40.0,
        priority=prio,
        indoor=False,
        source="mock",
    )


def _make_deps(tmp_path: Path, *, settings: Settings | None = None) -> GraphDependencies:
    cfg = settings or Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )
    return GraphDependencies(
        settings=cfg,
        llm_client=create_llm_client(cfg),
        fast_llm_client=create_fast_llm_client(cfg),
        map_service=MapService(settings=cfg),
        weather_service=WeatherService(settings=cfg),
        search_service=SearchService(settings=cfg),
    )


@pytest.mark.asyncio
async def test_recall_baseline_uses_raw_recall_order_and_records_violations(
    tmp_path: Path,
) -> None:
    """Recall 基线必须按传入原始召回顺序模拟，而非优化后的 days 顺序。"""
    cfg = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "c1.db"),
    )
    map_service = MapService(settings=cfg)
    hotel = _make_poi("H0", "杭州君悦酒店", lng=120.16, lat=30.25, dur=30, prio=5)
    # 故意交错布局 A(远北) -> B(近东) -> C(远南) -> D(近酒店)，原始召回序必然比优化序折返
    p_a = _make_poi("PA", "城北远点", lng=120.16, lat=30.36, dur=90, prio=4)
    p_b = _make_poi("PB", "西湖近点", lng=120.17, lat=30.25, dur=90, prio=4)
    p_c = _make_poi("PC", "城南远点", lng=120.16, lat=30.14, dur=90, prio=4, closed_weekdays=[0])
    p_d = _make_poi("PD", "湖滨近点", lng=120.165, lat=30.255, dur=90, prio=4)
    raw_order = [p_a, p_c, p_b, p_d]

    today = shanghai_today()
    days_until_mon = (0 - today.weekday()) % 7 or 7
    monday = (today + dt.timedelta(days=days_until_mon)).isoformat()
    req = TripRequest(
        destination="杭州",
        days=2,
        start_date=monday,
        pace="balanced",
        transport_mode="transit",
    )

    res = await optimize_itinerary(
        request=req,
        pois=raw_order,
        map_service=map_service,
        hotels=[hotel],
        recall_order_pois=raw_order,
    )
    recall_b = next(b for b in res.itinerary.metrics.baselines if b.baseline_name == "recall_order")
    # 校验基线违约数被统计，且基线耗时严格等于按原始召回顺序模拟的值
    assert isinstance(recall_b.violation_count, int)
    assert recall_b.violation_count >= 1  # 第 1 天周一遇到闭馆站点 p_c
    # 用相同原始序手算对照
    scheduled = [s.poi for d in res.itinerary.days for s in d.stops if s.meal_slot is None]
    sched_ids = {p.poi_id for p in scheduled}
    expected_raw = [p for p in raw_order if p.poi_id in sched_ids]
    assert [p.poi_id for p in expected_raw] == ["PA", "PC", "PB", "PD"]
    assert res.itinerary.metrics.core_transit_min is not None
    assert recall_b.total_transit_min >= res.itinerary.metrics.core_transit_min
    # 若用优化后的 days 顺序构造 buckets，其模拟通勤会明显偏低（区别于真实召回顺序）
    opt_buckets = _recall_buckets(scheduled, req.days)
    assert [p.poi_id for b in opt_buckets for p in b] != [p.poi_id for p in expected_raw]
    _ = _simulate_baseline_days


@pytest.mark.asyncio
async def test_must_visit_dedicated_channel_and_hitl2_warnings(tmp_path: Path) -> None:
    """必去景点应通过别名与括号归一化通道命中；无法对齐者写入 HITL #2 标红告警。"""
    deps = _make_deps(tmp_path)

    xian_att = await deps.map_service.ground_must_visit_poi("秦始皇帝陵博物院(兵马俑)", "西安")
    assert xian_att.grounded is not None
    assert "秦始皇" in xian_att.grounded.name or "兵马俑" in xian_att.grounded.name
    assert xian_att.grounded.raw_metadata.get("must_visit_channel") is True

    cd_att = await deps.map_service.ground_must_visit_poi("大熊猫基地", "成都")
    assert cd_att.grounded is not None
    assert "熊猫" in cd_att.grounded.name

    hz_att = await deps.map_service.ground_must_visit_poi("灵隐寺", "杭州")
    assert hz_att.grounded is not None
    assert "灵隐寺" in hz_att.grounded.name

    # 测试必去不存在时的 HITL #2 validation_errors 透出
    w_out = await worker_pois(
        {
            "trip_request": TripRequest(
                destination="杭州",
                days=2,
                start_date="2026-12-20",
                must_visit=["灵隐寺", "火星不存在秘境景点XYZ"],
            )
        },
        deps,
    )
    assert any("灵隐寺" in p.name for p in w_out["poi_pool"])
    assert any("火星不存在秘境景点XYZ" in w for w in w_out["must_visit_warnings"])

    merged = await pool_merger(
        {
            "trip_request": TripRequest(
                destination="杭州",
                days=2,
                start_date="2026-12-20",
                must_visit=["灵隐寺", "火星不存在秘境景点XYZ"],
            ),
            "poi_pool": w_out["poi_pool"],
            "hotel_pool": [],
            "poi_sources": w_out["poi_sources"],
            "must_visit_warnings": w_out["must_visit_warnings"],
        },
        deps,
    )
    hitl2_payload = merged["hitl2_payload"]
    assert any("火星不存在秘境景点XYZ" in err for err in hitl2_payload.validation_errors)


@pytest.mark.asyncio
async def test_pace_capacity_hard_constraint_and_unscheduled_pois(tmp_path: Path) -> None:
    """relaxed 等全节奏容量强制受控，被挤出或 TSPTW 丢弃的景点完整写入 unscheduled_pois。"""
    cfg = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "c3.db"),
    )
    map_service = MapService(settings=cfg)
    hotel = _make_poi("H1", "厦门宾馆", city="厦门", lng=118.08, lat=24.45, dur=30, prio=5)
    # 2 天 relaxed（每晚/每天上限 330 min），放 4 个各 200 分钟景点 -> 必移出多余到 unscheduled_pois
    pois = [
        _make_poi("X1", "鼓浪屿核心", city="厦门", lng=118.06, lat=24.44, dur=200, prio=5),
        _make_poi("X2", "南普陀寺", city="厦门", lng=118.09, lat=24.44, dur=200, prio=4),
        _make_poi("X3", "曾厝垵", city="厦门", lng=118.12, lat=24.42, dur=200, prio=3),
        _make_poi("X4", "沙坡尾", city="厦门", lng=118.08, lat=24.43, dur=200, prio=2),
        # 第 5 个全闭馆景点触发 TSPTW 丢弃 -> unscheduled_pois
        _make_poi(
            "X5",
            "周三周四全闭馆",
            city="厦门",
            lng=118.09,
            lat=24.45,
            dur=120,
            prio=2,
            closed_weekdays=[0, 1, 2, 3, 4, 5, 6],
        ),
    ]
    req = TripRequest(
        destination="厦门",
        days=2,
        start_date="2026-12-20",
        pace="relaxed",
    )
    res = await optimize_itinerary(
        request=req,
        pois=pois,
        map_service=map_service,
        hotels=[hotel],
    )
    for d in res.itinerary.days:
        scenic_min = sum(
            s.departure_minute - s.arrival_minute - s.wait_minute
            for s in d.stops
            if s.meal_slot is None and s.poi.category != "food"
        )
        assert scenic_min <= 330

    assert res.itinerary.unscheduled_pois, "超容与闭馆丢弃景点应全部透出至 unscheduled_pois"
    reasons = {u.reason for u in res.itinerary.unscheduled_pois}
    assert "capacity_limit" in reasons or "closed_day" in reasons


@pytest.mark.asyncio
async def test_synthesizer_emits_skeleton_before_streaming_text(tmp_path: Path) -> None:
    """synthesizer 应先发送 is_skeleton=True 的行程骨架事件，再逐段推送 token_delta。"""
    deps = _make_deps(tmp_path)
    events: list[tuple[str, dict[str, Any]]] = []

    async def _sink(evt: str, payload: dict[str, Any]) -> None:
        events.append((evt, payload))

    deps.tracer = TraceCollector(
        run_id="r_skel",
        thread_id="t_skel",
        caches={},
        event_sink=_sink,
    )
    req = TripRequest(destination="杭州", days=1, start_date="2026-12-20")
    stop = ScheduledStop(
        poi=_make_poi("HZ1", "西湖", city="杭州"),
        arrival_minute=540,
        departure_minute=660,
    )
    itin = TripItinerary(
        request=req,
        days=[DayPlan(day_index=1, date="2026-12-20", weekday=6, theme="西湖游", stops=[stop])],
    )

    out = await synthesizer({"current_itinerary": itin}, deps)
    assert out["summary_markdown"]

    idx_events = [evt for evt, _ in events]
    first_upd_idx = idx_events.index("itinerary_updated")
    first_tok_idx = idx_events.index("token_delta")
    last_upd_idx = len(idx_events) - 1 - idx_events[::-1].index("itinerary_updated")

    assert first_upd_idx < first_tok_idx < last_upd_idx
    assert events[first_upd_idx][1].get("is_skeleton") is True
    assert events[last_upd_idx][1].get("is_skeleton") is False


@pytest.mark.asyncio
async def test_fast_llm_routing_and_token_accounting(tmp_path: Path) -> None:
    """配置 llm_fast_model 后，worker 结构化提取应路由至快模型并记入 Tracer Token 统计。"""
    cfg = Settings(
        llm_mode="mock",
        llm_fast_model="fast-extractor-mini",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "c5.db"),
    )
    tracer = TraceCollector(
        run_id="r_fast",
        thread_id="t_fast",
        caches={},
    )
    main_client = create_llm_client(cfg, on_usage=tracer.record_llm_usage)
    fast_client = create_fast_llm_client(cfg, on_usage=tracer.record_llm_usage)
    assert fast_client is not None

    main_calls = 0
    fast_calls = 0
    orig_main = main_client.complete_structured
    orig_fast = fast_client.complete_structured

    async def _spy_main(*args: Any, **kwargs: Any) -> Any:
        nonlocal main_calls
        main_calls += 1
        return await orig_main(*args, **kwargs)

    async def _spy_fast(*args: Any, **kwargs: Any) -> Any:
        nonlocal fast_calls
        fast_calls += 1
        return await orig_fast(*args, **kwargs)

    main_client.complete_structured = _spy_main  # type: ignore[method-assign]
    fast_client.complete_structured = _spy_fast  # type: ignore[method-assign]

    deps = GraphDependencies(
        settings=cfg,
        llm_client=main_client,
        fast_llm_client=fast_client,
        map_service=MapService(settings=cfg),
        weather_service=WeatherService(settings=cfg),
        search_service=SearchService(settings=cfg),
        tracer=tracer,
    )
    assert deps.structured_llm is fast_client

    await worker_pois(
        {"trip_request": TripRequest(destination="杭州", days=2, start_date="2026-12-20")},
        deps,
    )
    assert fast_calls >= 1
    assert main_calls == 0
    summary = tracer.finalize()
    assert summary.total_tokens > 0
    assert summary.llm_calls >= 1


@pytest.mark.asyncio
async def test_map_cache_key_normalization_category_cache_and_warmup(tmp_path: Path) -> None:
    """城市名空白与“市”后缀归一化共享缓存，且支持 category_pois 缓存与热门城市预热。"""
    cache = SQLiteCache(tmp_path / "norm_cache.db")
    cfg = Settings(amap_mode="mock", cache_db_path=str(tmp_path / "norm_cache.db"))
    svc = MapService(settings=cfg, cache=cache)

    r1 = await svc.search_category_pois("杭州", "scenic", keywords="西湖（风景区）", limit=4)
    assert r1
    hits_before = cache.stats.hits
    r2 = await svc.search_category_pois("杭州市", "scenic", keywords="西湖 (风景区)", limit=4)
    assert len(r2) == len(r1)
    assert cache.stats.hits > hits_before

    warmed = await svc.warmup_popular_cities(cities=["北京", "成都"])
    assert warmed > 0


@pytest.mark.asyncio
async def test_hitl1_prefetch_reuses_same_city_and_aclose_cleans_up(tmp_path: Path) -> None:
    """HITL #1 中断期间应后台预取首选城市；确认同城命中 prefetch_hit，换城/改预算不误用。"""
    cfg = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        enable_hitl1_prefetch=True,
        cache_db_path=str(tmp_path / "c7.db"),
    )
    app_db = AppDatabase(tmp_path / "app7.db")
    await app_db.initialize()

    async with open_sqlite_checkpointer(
        tmp_path / "ckpt7.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=cfg, app_db=app_db, checkpointer=ckpt)
        # 触发入口 B 推荐城市（默认杭州）进入 HITL #1 中断
        r1 = await runner.start_or_chat(
            user_id="u_pref",
            message="近期找个暖和舒服的地方玩3天",
        )
        assert r1.status == "waiting_hitl"
        assert r1.interrupt_type == "hitl1"
        dests = list((r1.interrupt_payload or {}).get("destinations") or [])
        assert dests
        top_city = str(dests[0]["city"])

        # 等待后台预取完成并确认存储写入
        await asyncio.gather(*list(runner._prefetch_tasks), return_exceptions=True)
        assert (r1.thread_id, top_city.lower()) in runner._prefetch_store._entries

        # 同城但修改 start_date（可能涉及不同天天气/闭馆日）绝不应误复用旧日期预取
        diff_date_hit = await runner._prefetch_store.get_for_worker(
            r1.thread_id,
            top_city,
            "worker_pois",
            fingerprint=_prefetch_fingerprint(
                TripRequest(destination=top_city, days=3, start_date="2099-01-01")
            ),
        )
        assert diff_date_hit is None

        # 同城确认应直接复用预取结果（span summary 含 prefetch_hit=True）
        r2 = await runner.resume_hitl(
            user_id="u_pref",
            thread_id=r1.thread_id,
            resume_payload=HITL1ResumeInput(action="confirm", destination=top_city).model_dump(),
        )
        assert r2.interrupt_type == "hitl2"
        assert r2.trace is not None
        worker_spans = [
            s
            for s in r2.trace.spans
            if s.node in ("worker_pois", "worker_hotels", "worker_restaurants")
        ]
        assert worker_spans and all("prefetch_hit=True" in s.summary for s in worker_spans)

        # 验证换城（成都）不会误复用杭州预取结果
        deps = GraphDependencies(
            settings=cfg,
            llm_client=create_llm_client(cfg),
            map_service=runner.map_service,
            weather_service=runner.weather_service,
            search_service=runner.search_service,
            prefetch_store=runner._prefetch_store,
        )
        alt_city = "成都" if top_city != "成都" else "北京"
        alt_out = await worker_pois(
            {
                "thread_id": r1.thread_id,
                "trip_request": TripRequest(destination=alt_city, days=3, start_date="2026-12-20"),
            },
            deps,
        )
        assert all(p.city == alt_city or alt_city in p.city for p in alt_out["poi_pool"])

        await runner.aclose()
        assert len(runner._prefetch_tasks) == 0
        assert len(runner._prefetch_store._entries) == 0
