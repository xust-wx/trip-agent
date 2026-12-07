from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from pathlib import Path
from typing import TypeVar

import pytest
from pydantic import BaseModel

from trip_agent.agent import (
    AGENT_STATE_MODELS,
    InvalidResumeStateError,
    PreparedRun,
    TripSessionRunner,
    build_logistics_advice,
)
from trip_agent.core import Settings
from trip_agent.mcp_client import MapService
from trip_agent.schemas import DayPlan, TripItinerary, TripRequest
from trip_agent.storage import (
    AppDatabase,
    RunEventRecord,
    RunInProgressError,
    RunTraceRecord,
    TripAccessDeniedError,
    TripNotFoundError,
    open_sqlite_checkpointer,
)
from trip_agent.tools import shanghai_today

T = TypeVar("T", bound=BaseModel)


class _FailingLLMClient:
    """注入故障的测试用 LLM 客户端，在入口结构化解析时直接抛出 RuntimeError。"""

    is_configured = True

    async def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> str:
        raise RuntimeError("boom")

    async def stream_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        if False:
            yield ""
        raise RuntimeError("boom")

    async def complete_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        temperature: float | None = None,
        max_retries: int = 2,
    ) -> T:
        raise RuntimeError("boom")


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )


@pytest.mark.asyncio
async def test_prepare_chat_run_preacquires_lock_and_rejects_concurrent(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)

        prepared = await runner.prepare_chat_run(user_id="u1")
        assert isinstance(prepared, PreparedRun)
        assert prepared.is_new_trip is True

        locked_trip = await app_db.get_trip_for_user(prepared.thread_id, user_id="u1")
        assert locked_trip.active_run_id == prepared.run_id
        assert locked_trip.status == "planning"

        with pytest.raises(RunInProgressError):
            await runner.prepare_chat_run(user_id="u1", thread_id=prepared.thread_id)

        records: list[RunEventRecord] = []

        async def _rec_sink(rec: RunEventRecord) -> None:
            records.append(rec)

        start_d = (shanghai_today() + dt.timedelta(days=3)).isoformat()
        result = await runner.execute_prepared_chat_run(
            prepared=prepared,
            user_id="u1",
            message=f"从南京出发，{start_d}去杭州玩2天",
            record_sink=_rec_sink,
        )
        assert result.run_id == prepared.run_id
        assert result.status == "waiting_hitl"
        assert result.interrupt_type == "hitl2"
        assert len(records) > 0

        released_trip = await app_db.get_trip_for_user(prepared.thread_id, user_id="u1")
        assert released_trip.active_run_id is None
        assert released_trip.status == "waiting_hitl"

        snapshot = await runner.inspect_thread_snapshot(user_id="u1", thread_id=prepared.thread_id)
        assert snapshot["pending_interrupt"] is not None
        assert snapshot["pending_interrupt"]["interrupt_type"] == "hitl2"
        assert len(snapshot["committed_user_messages"]) == 1


@pytest.mark.asyncio
async def test_prepare_resume_run_rejects_non_hitl_and_restores_status(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)

        # 1. 新建但尚无 checkpoint 的线程
        blank_trip = await app_db.create_trip(user_id="u1", title="空白行程")
        with pytest.raises(InvalidResumeStateError):
            await runner.prepare_resume_run(user_id="u1", thread_id=blank_trip.thread_id)

        after_blank = await app_db.get_trip_for_user(blank_trip.thread_id, user_id="u1")
        assert after_blank.active_run_id is None
        assert after_blank.status == "waiting_hitl"

        # 2. 已处于 completed 状态的线程
        prepared = await runner.prepare_chat_run(user_id="u1")
        res = await runner.execute_prepared_chat_run(
            prepared=prepared,
            user_id="u1",
            message="北京故宫什么时候开放？",
        )
        assert res.status == "completed"

        with pytest.raises(InvalidResumeStateError):
            await runner.prepare_resume_run(user_id="u1", thread_id=prepared.thread_id)

        after_completed = await app_db.get_trip_for_user(prepared.thread_id, user_id="u1")
        assert after_completed.active_run_id is None
        assert after_completed.status == "completed"


@pytest.mark.asyncio
async def test_record_sink_receives_monotonic_seq_matching_db(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)
        prepared = await runner.prepare_chat_run(user_id="u1")
        captured: list[RunEventRecord] = []

        async def _rec_sink(rec: RunEventRecord) -> None:
            captured.append(rec)

        start_d = (shanghai_today() + dt.timedelta(days=4)).isoformat()
        res = await runner.execute_prepared_chat_run(
            prepared=prepared,
            user_id="u1",
            message=f"从上海出发，{start_d}去杭州玩2天",
            record_sink=_rec_sink,
        )
        assert res.run_id == prepared.run_id
        assert len(captured) >= 3

        seqs = [r.seq for r in captured]
        assert seqs == list(range(1, len(captured) + 1))

        db_events = await app_db.list_run_events(
            prepared.run_id, thread_id=prepared.thread_id, user_id="u1"
        )
        assert len(db_events) == len(captured)
        for sink_rec, db_rec in zip(captured, db_events, strict=True):
            assert sink_rec.id == db_rec.id
            assert sink_rec.run_id == db_rec.run_id
            assert sink_rec.thread_id == db_rec.thread_id
            assert sink_rec.seq == db_rec.seq
            assert sink_rec.event_type == db_rec.event_type
            assert sink_rec.payload == db_rec.payload


@pytest.mark.asyncio
async def test_failed_run_emits_structured_error_event_and_releases_lock(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(
            settings=settings,
            app_db=app_db,
            checkpointer=ckpt,
            llm_client=_FailingLLMClient(),
        )
        prepared = await runner.prepare_chat_run(user_id="u1")
        captured: list[RunEventRecord] = []

        async def _rec_sink(rec: RunEventRecord) -> None:
            captured.append(rec)

        with pytest.raises(RuntimeError, match="boom"):
            await runner.execute_prepared_chat_run(
                prepared=prepared,
                user_id="u1",
                message="明天去杭州玩2天",
                record_sink=_rec_sink,
            )

        trip = await app_db.get_trip_for_user(prepared.thread_id, user_id="u1")
        assert trip.active_run_id is None
        assert trip.status == "failed"

        db_events = await app_db.list_run_events(
            prepared.run_id, thread_id=prepared.thread_id, user_id="u1"
        )
        error_events = [e for e in db_events if e.event_type == "error"]
        assert len(error_events) == 1
        err_payload = error_events[0].payload
        assert err_payload["code"]
        assert "boom" in err_payload["message"]
        assert err_payload["recoverable"] is True
        assert any(e.event_type == "error" for e in captured)


@pytest.mark.asyncio
async def test_general_responder_emits_token_delta_for_unsupported_region(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)
        prepared = await runner.prepare_chat_run(user_id="u1")
        captured: list[RunEventRecord] = []

        async def _rec_sink(rec: RunEventRecord) -> None:
            captured.append(rec)

        res = await runner.execute_prepared_chat_run(
            prepared=prepared,
            user_id="u1",
            message="我想去东京玩 5 天",
            record_sink=_rec_sink,
        )
        assert res.status == "completed"
        deltas = [r.payload["delta"] for r in captured if r.event_type == "token_delta"]
        assert len(deltas) >= 1
        assert "暂不支持境外目的地" in "".join(deltas)


@pytest.mark.asyncio
async def test_update_itinerary_snapshot_and_build_logistics_advice(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    assert settings.sse_heartbeat_seconds == 15.0
    assert settings.run_event_retention_seconds == 86400
    assert settings.cors_origins == ["http://localhost:5173", "http://127.0.0.1:5173"]
    map_service = MapService(settings=settings)
    advice = await build_logistics_advice("杭州", "上海", 2, map_service)
    assert advice.origin_city == "上海"
    assert len(advice.intercity_options) == 2
    modes = {opt["mode"] for opt in advice.intercity_options}
    assert modes == {"高铁", "航班"}
    assert advice.estimated_intercity_cost_cny > 0

    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()
    trip = await app_db.create_trip(user_id="u1", title="杭州之旅", destination="杭州")

    assert await app_db.get_latest_run_id(trip.thread_id, user_id="u1") is None
    assert await app_db.has_run_for_thread(trip.thread_id, "missing-run", user_id="u1") is False

    itinerary = TripItinerary(
        request=TripRequest(destination="杭州", days=1, start_date="2026-12-20"),
        days=[DayPlan(day_index=1, date="2026-12-20", theme="西湖经典")],
        summary_markdown="杭州一日游",
    )

    with pytest.raises(TripAccessDeniedError):
        await app_db.update_trip_itinerary_snapshot(trip.thread_id, "other-user", itinerary)
    with pytest.raises(TripNotFoundError):
        await app_db.update_trip_itinerary_snapshot("nonexistent-tid", "u1", itinerary)

    updated = await app_db.update_trip_itinerary_snapshot(trip.thread_id, "u1", itinerary)
    assert updated.latest_itinerary is not None
    assert updated.latest_itinerary.summary_markdown == "杭州一日游"

    active_run_id = await app_db.acquire_run_lock(trip.thread_id, user_id="u1", run_id="run-active")
    assert await app_db.get_latest_run_id(trip.thread_id, user_id="u1") == active_run_id
    assert await app_db.has_run_for_thread(trip.thread_id, active_run_id, user_id="u1") is True

    with pytest.raises(RunInProgressError):
        await app_db.update_trip_itinerary_snapshot(trip.thread_id, "u1", itinerary)

    await app_db.append_run_event(active_run_id, trip.thread_id, "run_started", {"ok": True})
    await app_db.save_run_trace(
        RunTraceRecord(
            run_id=active_run_id,
            thread_id=trip.thread_id,
            user_id="u1",
            status="completed",
        )
    )
    await app_db.release_run_lock(trip.thread_id, active_run_id, final_status="completed")

    assert await app_db.get_latest_run_id(trip.thread_id, user_id="u1") == active_run_id
    assert await app_db.has_run_for_thread(trip.thread_id, active_run_id, user_id="u1") is True
    assert await app_db.has_run_for_thread(trip.thread_id, "unknown-run", user_id="u1") is False

    # 模拟旧 run_events 被清理后仍能从 run_traces 回退查找
    await app_db.cleanup_expired_events(retention_seconds=-1)
    assert await app_db.get_latest_run_id(trip.thread_id, user_id="u1") == active_run_id
    assert await app_db.has_run_for_thread(trip.thread_id, active_run_id, user_id="u1") is True
