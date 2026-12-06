from __future__ import annotations

import asyncio
import logging
import time
import warnings
from pathlib import Path
from typing import TypedDict

import aiosqlite
import pytest
from langgraph.graph import END, START, StateGraph

from trip_agent.schemas import (
    DayPlan,
    GeoPoint,
    GroundedPOI,
    ScheduledStop,
    TripIntent,
    TripItinerary,
    TripRequest,
    UserPreferences,
)
from trip_agent.storage import (
    AppDatabase,
    RunInProgressError,
    RunTraceRecord,
    TripAccessDeniedError,
    TripNotFoundError,
    build_checkpoint_serializer,
    delete_trip_everywhere,
    open_sqlite_checkpointer,
)


@pytest.mark.asyncio
async def test_trip_ownership_isolation_atomic_lock_and_stale_recovery(tmp_path: Path) -> None:
    db = AppDatabase(tmp_path / "app.db")
    await db.initialize()

    rec = await db.create_trip(user_id="user_a", title="杭州三日", destination="杭州")
    assert len(rec.thread_id) >= 16
    assert rec.status == "waiting_hitl"
    assert rec.active_run_id is None

    with pytest.raises(TripAccessDeniedError):
        await db.get_trip_for_user(rec.thread_id, user_id="user_b")
    with pytest.raises(TripNotFoundError):
        await db.get_trip_for_user("nonexistent-tid", user_id="user_a")

    run_id = await db.acquire_run_lock(rec.thread_id, user_id="user_a", run_id="run-1")
    assert run_id == "run-1"
    with pytest.raises(RunInProgressError):
        await db.acquire_run_lock(rec.thread_id, user_id="user_a", run_id="run-2")

    # 模拟进程意外重启后的僵死锁恢复
    recovered = await db.recover_stale_runs()
    assert recovered == 1
    after_recover = await db.get_trip_for_user(rec.thread_id, user_id="user_a")
    assert after_recover.status == "failed"
    assert after_recover.active_run_id is None

    # 重试抢锁并释放，且 COALESCE 保留已有快照
    await db.acquire_run_lock(rec.thread_id, user_id="user_a", run_id="run-3")
    itin = TripItinerary(request=TripRequest(destination="杭州", days=2, start_date="2026-12-10"))
    await db.release_run_lock(
        rec.thread_id, run_id="run-3", final_status="completed", latest_itinerary=itin
    )
    await db.acquire_run_lock(rec.thread_id, user_id="user_a", run_id="run-4")
    await db.release_run_lock(
        rec.thread_id, run_id="run-4", final_status="cancelled", latest_itinerary=None
    )
    final_rec = await db.get_trip_for_user(rec.thread_id, user_id="user_a")
    assert final_rec.latest_itinerary is not None
    assert final_rec.latest_itinerary.request.destination == "杭州"


@pytest.mark.asyncio
async def test_run_events_preferences_traces_and_cascade_delete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("LANGGRAPH_STRICT_MSGPACK", "true")
    db = AppDatabase(tmp_path / "app.db")
    await db.initialize()

    trip = await db.create_trip(user_id="u1", title="北京行", destination="北京")
    e1 = await db.append_run_event("r1", trip.thread_id, "run_started", {"step": 1})
    e2 = await db.append_run_event("r1", trip.thread_id, "node_update", {"node": "entry"})
    e3 = await db.append_run_event("r1", trip.thread_id, "trace_completed", {"ms": 12.0})
    assert [e1.seq, e2.seq, e3.seq] == [1, 2, 3]
    missed = await db.list_run_events("r1", after_seq=1, thread_id=trip.thread_id, user_id="u1")
    assert [e.seq for e in missed] == [2, 3]

    prefs = await db.save_user_preferences(
        UserPreferences(user_id="u1", origin_city="上海", dietary_restrictions=["不吃辣"])
    )
    assert (await db.get_user_preferences("u1")).origin_city == prefs.origin_city
    await db.save_run_trace(
        RunTraceRecord(
            run_id="r1",
            thread_id=trip.thread_id,
            user_id="u1",
            status="completed",
            total_elapsed_ms=88.5,
            total_tokens=100,
            trace_payload={"ok": True},
        )
    )
    assert len(await db.list_run_traces(trip.thread_id, user_id="u1")) == 1

    class _MiniState(TypedDict, total=False):
        intent: TripIntent
        itinerary: TripItinerary

    async def _node(state: _MiniState) -> dict[str, object]:
        poi = GroundedPOI(
            poi_id="poi-1",
            name="故宫博物院",
            city="北京",
            location=GeoPoint(lng=116.397029, lat=39.917839),
        )
        itin = TripItinerary(
            request=TripRequest(destination="北京", days=3, start_date="2026-12-10"),
            days=[
                DayPlan(
                    day_index=1,
                    stops=[ScheduledStop(poi=poi, arrival_minute=540, departure_minute=660)],
                )
            ],
        )
        return {"intent": TripIntent(destination="北京", days=3), "itinerary": itin}

    caplog.set_level(logging.WARNING)
    with warnings.catch_warnings(record=True) as caught_warnings:
        warnings.simplefilter("always")
        async with open_sqlite_checkpointer(tmp_path / "checkpoints.db") as saver:
            g = StateGraph(_MiniState)
            g.add_node("n", _node)
            g.add_edge(START, "n")
            g.add_edge("n", END)
            app = g.compile(checkpointer=saver)
            cfg = {"configurable": {"thread_id": trip.thread_id}}
            out = await app.ainvoke({}, cfg)
            assert isinstance(out["intent"], TripIntent)
            assert isinstance(out["itinerary"], TripItinerary)

            reloaded = await app.aget_state(cfg)
            assert isinstance(reloaded.values["intent"], TripIntent)
            assert isinstance(reloaded.values["itinerary"], TripItinerary)

            with pytest.raises(TripAccessDeniedError):
                await delete_trip_everywhere(db, saver, trip.thread_id, user_id="attacker")
            with pytest.raises(TripNotFoundError):
                await delete_trip_everywhere(db, saver, "missing-thread-id", user_id="u1")

            await delete_trip_everywhere(db, saver, trip.thread_id, user_id="u1")
            st = await app.aget_state(cfg)
            assert st.values == {}
            assert await db.list_run_events("r1") == []
            with pytest.raises(TripNotFoundError):
                await db.get_trip_for_user(trip.thread_id, user_id="u1")

            async with aiosqlite.connect(tmp_path / "app.db") as app_conn:
                for table in ("trips", "run_events", "run_traces"):
                    async with app_conn.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE thread_id = ?",
                        (trip.thread_id,),
                    ) as cur:
                        row = await cur.fetchone()
                        assert row is not None and row[0] == 0

            async with aiosqlite.connect(tmp_path / "checkpoints.db") as cp_conn:
                for table in ("checkpoints", "writes"):
                    async with cp_conn.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE thread_id = ?",
                        (trip.thread_id,),
                    ) as cur:
                        row = await cur.fetchone()
                        assert row is not None and row[0] == 0

    msgpack_logs = [
        rec.getMessage()
        for rec in caplog.records
        if "msgpack" in rec.getMessage().lower() or "unregistered" in rec.getMessage().lower()
    ]
    msgpack_warnings = [
        str(w.message)
        for w in caught_warnings
        if "msgpack" in str(w.message).lower() or "unregistered" in str(w.message).lower()
    ]
    assert msgpack_logs == []
    assert msgpack_warnings == []


@pytest.mark.asyncio
async def test_concurrent_locks_events_listing_preferences_and_cleanup(tmp_path: Path) -> None:
    db = AppDatabase(tmp_path / "app.db")
    await db.initialize()

    # 新建行程未抢锁前处于 waiting_hitl，不应被 recover_stale_runs 误判为 failed
    parent = await db.create_trip(user_id="u1", title="父行程", destination="杭州")
    child = await db.create_trip(
        user_id="u1",
        title="子行程",
        destination="苏州",
        parent_thread_id=parent.thread_id,
    )
    assert child.parent_thread_id == parent.thread_id
    assert await db.recover_stale_runs() == 0

    listed = await db.list_trips_for_user("u1", limit=10)
    assert [item.thread_id for item in listed] == [child.thread_id, parent.thread_id]

    # 并发抢锁仅允许 1 个成功，其余抛 RunInProgressError
    results = await asyncio.gather(
        *(db.acquire_run_lock(parent.thread_id, user_id="u1", run_id=f"r-{i}") for i in range(5)),
        return_exceptions=True,
    )
    successes = [r for r in results if isinstance(r, str)]
    conflicts = [r for r in results if isinstance(r, RunInProgressError)]
    assert len(successes) == 1
    assert len(conflicts) == 4

    # 并发追加事件 seq 严格单调无冲突
    events = await asyncio.gather(
        *(
            db.append_run_event("run-concurrent", parent.thread_id, "tick", {"idx": i})
            for i in range(10)
        )
    )
    assert sorted(ev.seq for ev in events) == list(range(1, 11))

    # 越权查询事件和 trace 均应被拒绝
    with pytest.raises(TripAccessDeniedError):
        await db.list_run_events("run-concurrent", thread_id=parent.thread_id, user_id="other_user")
    with pytest.raises(TripAccessDeniedError):
        await db.list_run_traces(parent.thread_id, user_id="other_user")

    # 过期事件清理
    async with aiosqlite.connect(tmp_path / "app.db") as conn:
        old_ts = time.time() - 90000
        await conn.execute(
            "UPDATE run_events SET created_at = ? WHERE run_id = ? AND seq <= 3",
            (old_ts, "run-concurrent"),
        )
        await conn.commit()
    deleted_count = await db.cleanup_expired_events(retention_seconds=86400)
    assert deleted_count == 3
    remaining = await db.list_run_events("run-concurrent", thread_id=parent.thread_id, user_id="u1")
    assert [ev.seq for ev in remaining] == list(range(4, 11))

    # 偏好默认读取与删除
    default_prefs = await db.get_user_preferences("fresh-user")
    assert default_prefs.user_id == "fresh-user"
    assert default_prefs.dietary_restrictions == []

    await db.save_user_preferences(UserPreferences(user_id="fresh-user", origin_city="南京"))
    assert (await db.get_user_preferences("fresh-user")).origin_city == "南京"
    await db.delete_user_preferences("fresh-user")
    assert (await db.get_user_preferences("fresh-user")).origin_city is None

    # serializer extra_models 可正常扩展
    serde = build_checkpoint_serializer(extra_models=[("custom.mod", "CustomState")])
    assert serde is not None


@pytest.mark.asyncio
async def test_delete_trip_everywhere_retries_cleanly_after_checkpointer_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = AppDatabase(tmp_path / "app.db")
    await db.initialize()
    trip = await db.create_trip(user_id="u1", title="重试删除测试", destination="成都")
    await db.append_run_event("r-retry", trip.thread_id, "run_started", {})

    class _MiniState(TypedDict, total=False):
        intent: TripIntent

    async def _node(state: _MiniState) -> dict[str, object]:
        return {"intent": TripIntent(destination="成都", days=2)}

    async with open_sqlite_checkpointer(tmp_path / "checkpoints.db") as saver:
        g = StateGraph(_MiniState)
        g.add_node("n", _node)
        g.add_edge(START, "n")
        g.add_edge("n", END)
        app = g.compile(checkpointer=saver)
        cfg = {"configurable": {"thread_id": trip.thread_id}}
        await app.ainvoke({}, cfg)

        orig_adelete_thread = saver.adelete_thread
        attempts = 0

        async def _flaky_adelete_thread(thread_id: str) -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("transient checkpoint IO error")
            await orig_adelete_thread(thread_id)

        monkeypatch.setattr(saver, "adelete_thread", _flaky_adelete_thread)

        with pytest.raises(RuntimeError, match="transient checkpoint IO error"):
            await delete_trip_everywhere(db, saver, trip.thread_id, user_id="u1")

        # 首次删除 checkpoint 失败后，app.db 行程索引必须保留，保证后续可重试且不会产生孤儿数据
        still_exists = await db.get_trip_for_user(trip.thread_id, user_id="u1")
        assert still_exists.thread_id == trip.thread_id

        # 重试后彻底清空双库
        await delete_trip_everywhere(db, saver, trip.thread_id, user_id="u1")
        assert attempts == 2
        assert (await app.aget_state(cfg)).values == {}
        assert await db.list_run_events("r-retry") == []
        with pytest.raises(TripNotFoundError):
            await db.get_trip_for_user(trip.thread_id, user_id="u1")


@pytest.mark.asyncio
async def test_open_sqlite_checkpointer_enables_wal_and_busy_timeout(tmp_path: Path) -> None:
    ckpt_path = tmp_path / "wal_check.db"
    async with open_sqlite_checkpointer(ckpt_path) as saver:
        async with saver.conn.execute("PRAGMA journal_mode") as cur:
            row = await cur.fetchone()
        assert row is not None and str(row[0]).lower() == "wal"
        async with saver.conn.execute("PRAGMA busy_timeout") as cur2:
            row2 = await cur2.fetchone()
        assert row2 is not None and int(row2[0]) == 10000
