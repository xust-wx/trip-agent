from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from trip_agent.core import Settings, SQLiteCache
from trip_agent.llm import LLMUsage, create_llm_client
from trip_agent.memory import extract_and_save_preferences, merge_preferences_into_intent
from trip_agent.observability import TraceCollector
from trip_agent.schemas import TripIntent, TripItinerary, TripRequest, UserPreferences
from trip_agent.storage import AppDatabase


@pytest.mark.asyncio
async def test_trace_collector_measures_parallel_speedup_tokens_and_cache_deltas(
    tmp_path: Path,
) -> None:
    map_cache = SQLiteCache(tmp_path / "cache.db")
    await map_cache.set("k", {"q": 1}, {"ok": True})
    await map_cache.get("k", {"q": 1})  # 启动前历史命中不计入本轮

    emitted: list[tuple[str, dict[str, object]]] = []

    async def _sink(evt: str, payload: dict[str, object]) -> None:
        emitted.append((evt, payload))

    tracer = TraceCollector(
        run_id="run-trace-1",
        thread_id="tid-1",
        caches={"map": map_cache},
        event_sink=_sink,
    )
    tracer.record_llm_usage(
        LLMUsage(
            prompt_tokens=120, completion_tokens=80, total_tokens=200, elapsed_ms=10.0, model="m"
        )
    )

    async def _work(wid: str) -> None:
        async with tracer.span("worker", worker_id=wid, summary=wid):
            await asyncio.sleep(0.05)

    await asyncio.gather(_work("worker_pois"), _work("worker_hotels"), _work("worker_restaurants"))
    await map_cache.get("k", {"q": 1})  # 本轮命中 +1
    await map_cache.get("k", {"q": 999})  # 本轮未命中 +1

    summary = tracer.finalize(repair_rounds=1, data_sources={"map": "mock"})
    assert summary.llm_calls == 1
    assert summary.total_tokens == 200
    assert summary.parallel_speedup >= 1.8
    assert summary.cache_hits_delta == 1
    assert summary.cache_misses_delta == 1
    assert summary.cache_hit_rate == 0.5
    assert summary.map_api_calls == 1
    assert summary.repair_rounds == 1
    assert any(evt == "node_update" and p.get("worker_id") == "worker_pois" for evt, p in emitted)


@pytest.mark.asyncio
async def test_trace_collector_span_failure_and_empty_defaults() -> None:
    emitted: list[tuple[str, dict[str, object]]] = []

    async def _sink(evt: str, payload: dict[str, object]) -> None:
        emitted.append((evt, payload))

    tracer = TraceCollector(run_id="run-fail-1", thread_id="tid-2", event_sink=_sink)

    async with tracer.span("entry", summary="init") as ctx:
        ctx["summary"] = "refined"

    with pytest.raises(RuntimeError, match="boom"):
        async with tracer.span("planner", summary="plan"):
            raise RuntimeError("boom")

    summary = tracer.finalize()
    assert summary.parallel_speedup == 1.0
    assert summary.cache_hit_rate == 0.0
    assert summary.map_api_calls == 0
    assert len(summary.spans) == 2
    assert summary.spans[0].status == "completed"
    assert summary.spans[0].summary == "refined"
    assert summary.spans[1].status == "failed"
    assert any(
        evt == "node_update" and p.get("node") == "planner" and p.get("status") == "failed"
        for evt, p in emitted
    )


@pytest.mark.asyncio
async def test_memory_merge_and_async_extractor_isolates_revise_noise(tmp_path: Path) -> None:
    db = AppDatabase(tmp_path / "app.db")
    await db.initialize()
    await db.save_user_preferences(
        UserPreferences(
            user_id="u1",
            origin_city="上海",
            pace="relaxed",
            budget_cny=3500.0,
            dietary_restrictions=["不吃辣"],
            avoid=["夜店"],
        )
    )

    # 当前轮显式指定 budget/pace 不应被历史覆盖；未填 origin_city 应由偏好补全
    intent = TripIntent(destination="杭州", days=3, budget_cny=5000.0, pace="intensive")
    merged = merge_preferences_into_intent(
        intent,
        await db.get_user_preferences("u1"),
        raw_user_text="去杭州玩3天，紧凑点，预算5000",
    )
    assert merged.origin_city == "上海"
    assert merged.pace == "intensive"
    assert merged.budget_cny == 5000.0
    assert "不吃辣" in merged.dietary_restrictions
    assert "夜店" in merged.avoid

    # 仅传 committed_user_messages（严禁传 revise 临时妥协话术）给 extract_and_save_preferences
    llm = create_llm_client(Settings(llm_mode="mock"))
    itin = TripItinerary(
        request=TripRequest(
            destination="成都",
            days=3,
            start_date="2026-12-12",
            origin_city="南京",
            dietary_restrictions=["不吃海鲜"],
            pace="balanced",
        )
    )
    updated = await extract_and_save_preferences(
        user_id="u1",
        confirmed_itinerary=itin,
        committed_user_messages=["从南京出发去成都玩3天，不吃海鲜"],
        llm_client=llm,
        app_db=db,
    )
    assert updated.origin_city == "南京"
    assert "不吃辣" in updated.dietary_restrictions
    assert "不吃海鲜" in updated.dietary_restrictions
    assert "火锅" not in updated.dietary_restrictions  # 未混入任何未提交 revise 临时口味

    persisted = await db.get_user_preferences("u1")
    assert persisted.user_id == "u1"
    assert persisted.origin_city == "南京"


def test_memory_merge_respects_raw_text_cues_and_dedupes_lists() -> None:
    prefs = UserPreferences(
        user_id="u2",
        origin_city="北京",
        travelers="亲子游",
        pace="relaxed",
        transport_mode="driving",
        budget_cny=4000.0,
        dietary_restrictions=["不吃辣", "清真"],
        preferences=["博物馆"],
        avoid=["夜店"],
    )
    # 用户显式要求“适中节奏 + 地铁公交”，即便 intent 值恰好等于默认值，也不应被旧偏好覆盖
    explicit_default_intent = TripIntent(
        destination="苏州",
        days=2,
        pace="balanced",
        transport_mode="transit",
        dietary_restrictions=["不吃辣", "素食"],
        preferences=["园林", "博物馆"],
    )
    merged = merge_preferences_into_intent(
        explicit_default_intent,
        prefs,
        raw_user_text="去苏州2天，节奏适中，全程坐地铁公交",
    )
    assert merged.origin_city == "北京"
    assert merged.travelers == "亲子游"
    assert merged.budget_cny == 4000.0
    assert merged.pace == "balanced"
    assert merged.transport_mode == "transit"
    assert merged.dietary_restrictions == ["不吃辣", "素食", "清真"]
    assert merged.preferences == ["园林", "博物馆"]
    assert merged.avoid == ["夜店"]
