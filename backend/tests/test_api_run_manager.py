from __future__ import annotations

import asyncio
import datetime as dt
import json
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, TypeVar

import pytest
from pydantic import BaseModel

from trip_agent.agent import AGENT_STATE_MODELS, TripSessionRunner
from trip_agent.api.run_manager import RunManager, RunNotFoundError
from trip_agent.api.sse import format_heartbeat_event, format_sse_event
from trip_agent.core import Settings
from trip_agent.llm import create_llm_client
from trip_agent.schemas import UserPreferences
from trip_agent.storage import (
    AppDatabase,
    RunEventRecord,
    TripAccessDeniedError,
    open_sqlite_checkpointer,
)
from trip_agent.tools import shanghai_today

T = TypeVar("T", bound=BaseModel)


class _SlowLLMWrapper:
    """包装 Mock LLM，在指定条件下注入可控异步延迟以模拟慢节点。"""

    def __init__(
        self,
        inner: Any,
        *,
        structured_delay: float = 0.0,
        stream_delay: float = 0.0,
        gate: asyncio.Event | None = None,
        gate_keyword: str | None = None,
    ) -> None:
        self._inner = inner
        self._structured_delay = structured_delay
        self._stream_delay = stream_delay
        self._gate = gate
        self._gate_keyword = gate_keyword

    @property
    def is_configured(self) -> bool:
        return bool(getattr(self._inner, "is_configured", True))

    async def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> str:
        if self._structured_delay > 0:
            await asyncio.sleep(self._structured_delay)
        return await self._inner.complete_text(system_prompt, user_prompt, temperature=temperature)

    async def stream_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        if self._stream_delay > 0:
            await asyncio.sleep(self._stream_delay)
        async for chunk in self._inner.stream_text(
            system_prompt, user_prompt, temperature=temperature
        ):
            yield chunk

    async def complete_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        temperature: float | None = None,
        max_retries: int = 2,
    ) -> T:
        if (
            self._gate is not None
            and self._gate_keyword
            and self._gate_keyword in (system_prompt + user_prompt)
            and "入口意图路由器" not in system_prompt
        ):
            await self._gate.wait()
        if self._structured_delay > 0:
            await asyncio.sleep(self._structured_delay)
        return await self._inner.complete_structured(
            system_prompt,
            user_prompt,
            response_model,
            temperature=temperature,
            max_retries=max_retries,
        )


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )


def _parse_sse_frame(raw: str) -> dict[str, Any]:
    event_id: str | None = None
    event_name: str | None = None
    data_str: str | None = None
    for line in raw.strip().splitlines():
        if line.startswith("id: "):
            event_id = line[4:]
        elif line.startswith("event: "):
            event_name = line[7:]
        elif line.startswith("data: "):
            data_str = line[6:]
    assert event_name is not None
    assert data_str is not None
    return {
        "id": event_id,
        "event": event_name,
        "data": json.loads(data_str),
    }


def test_sse_format_contains_seq_type_and_ids() -> None:
    record = RunEventRecord(
        id=1,
        run_id="run-123",
        thread_id="thread-456",
        seq=3,
        event_type="node_update",
        payload={"node": "synthesizer", "status": "completed", "elapsed_ms": 12.5},
        created_at=time.time(),
    )
    frame = format_sse_event(record)
    assert frame.endswith("\n\n")
    parsed = _parse_sse_frame(frame)
    assert parsed["id"] == "3"
    assert parsed["event"] == "node_update"
    assert parsed["data"]["seq"] == 3
    assert parsed["data"]["type"] == "node_update"
    assert parsed["data"]["run_id"] == "run-123"
    assert parsed["data"]["thread_id"] == "thread-456"
    assert parsed["data"]["node"] == "synthesizer"
    assert parsed["data"]["elapsed_ms"] == 12.5

    hb_frame = format_heartbeat_event(run_id="run-123", thread_id="thread-456")
    assert hb_frame.endswith("\n\n")
    hb_parsed = _parse_sse_frame(hb_frame)
    assert hb_parsed["id"] is None
    assert hb_parsed["event"] == "heartbeat"
    assert hb_parsed["data"]["type"] == "heartbeat"
    assert hb_parsed["data"]["seq"] is None
    assert hb_parsed["data"]["run_id"] == "run-123"
    assert hb_parsed["data"]["thread_id"] == "thread-456"
    assert isinstance(hb_parsed["data"]["ts"], float)


@pytest.mark.asyncio
async def test_client_disconnect_keeps_background_run_alive_and_replayable(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()
    slow_llm = _SlowLLMWrapper(create_llm_client(settings), structured_delay=0.08)

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(
            settings=settings, app_db=app_db, checkpointer=ckpt, llm_client=slow_llm
        )
        manager = RunManager(runner=runner, heartbeat_seconds=15.0)
        start_d = (shanghai_today() + dt.timedelta(days=3)).isoformat()

        prepared, stream = await manager.start_chat_stream(
            user_id="u1",
            message=f"从南京出发，{start_d}去杭州玩2天",
        )

        initial_frames: list[dict[str, Any]] = []
        try:
            async for raw in stream:
                initial_frames.append(_parse_sse_frame(raw))
                if len(initial_frames) == 2:
                    break
        finally:
            await stream.aclose()

        assert [f["data"]["seq"] for f in initial_frames] == [1, 2]
        assert manager.is_run_active(prepared.thread_id, prepared.run_id) is True

        # 等待后台任务自然运行完成
        for _ in range(100):
            if not manager.is_run_active(prepared.thread_id, prepared.run_id):
                break
            await asyncio.sleep(0.03)
        assert manager.is_run_active(prepared.thread_id, prepared.run_id) is False

        trip = await app_db.get_trip_for_user(prepared.thread_id, user_id="u1")
        assert trip.status == "waiting_hitl"
        assert trip.active_run_id is None

        replay_stream = await manager.stream_run_events(
            user_id="u1",
            thread_id=prepared.thread_id,
            run_id=prepared.run_id,
            after_seq=2,
        )
        replayed_frames = [_parse_sse_frame(raw) async for raw in replay_stream]
        all_frames = initial_frames + replayed_frames
        seqs = [f["data"]["seq"] for f in all_frames]
        assert seqs == list(range(1, len(all_frames) + 1))
        assert any(f["event"] == "hitl_interrupt" for f in replayed_frames)
        assert any(f["event"] == "trace_completed" for f in replayed_frames)

        await manager.shutdown()


@pytest.mark.asyncio
async def test_replay_plus_live_subscription_has_no_gaps_or_duplicates(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()
    slow_llm = _SlowLLMWrapper(create_llm_client(settings), structured_delay=0.06)

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(
            settings=settings, app_db=app_db, checkpointer=ckpt, llm_client=slow_llm
        )
        manager = RunManager(runner=runner, heartbeat_seconds=15.0)
        start_d = (shanghai_today() + dt.timedelta(days=4)).isoformat()

        prepared, primary_stream = await manager.start_chat_stream(
            user_id="u1",
            message=f"从上海出发，{start_d}去杭州玩2天",
        )

        # 读取第 1 条事件后在运行中途并发接入补拉+实时订阅流
        first_raw = await anext(primary_stream)
        first_frame = _parse_sse_frame(first_raw)
        assert first_frame["data"]["seq"] == 1
        assert manager.is_run_active(prepared.thread_id, prepared.run_id) is True

        replay_live_stream = await manager.stream_run_events(
            user_id="u1",
            thread_id=prepared.thread_id,
            run_id=prepared.run_id,
            after_seq=1,
        )

        async def _drain(it: AsyncIterator[str]) -> list[dict[str, Any]]:
            return [_parse_sse_frame(item) async for item in it]

        primary_rest, replay_live_frames = await asyncio.gather(
            _drain(primary_stream),
            _drain(replay_live_stream),
        )

        expected_seqs = list(range(2, 2 + len(primary_rest)))
        actual_seqs = [f["data"]["seq"] for f in replay_live_frames]
        assert actual_seqs == expected_seqs
        assert any(f["event"] == "trace_completed" for f in replay_live_frames)

        await manager.shutdown()


@pytest.mark.asyncio
async def test_heartbeat_emitted_during_slow_node(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()
    slow_llm = _SlowLLMWrapper(create_llm_client(settings), structured_delay=0.15)

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(
            settings=settings, app_db=app_db, checkpointer=ckpt, llm_client=slow_llm
        )
        manager = RunManager(runner=runner, heartbeat_seconds=0.04)
        start_d = (shanghai_today() + dt.timedelta(days=5)).isoformat()

        _, stream = await manager.start_chat_stream(
            user_id="u1",
            message=f"从北京出发，{start_d}去杭州玩2天",
        )
        frames = [_parse_sse_frame(raw) async for raw in stream]

        heartbeats = [f for f in frames if f["event"] == "heartbeat"]
        assert len(heartbeats) >= 1
        assert all(hb["data"]["seq"] is None for hb in heartbeats)
        assert any(f["event"] == "hitl_interrupt" for f in frames)
        assert any(f["event"] == "trace_completed" for f in frames)

        await manager.shutdown()


@pytest.mark.asyncio
async def test_restart_trip_streams_child_run_started_without_dedup_collision_and_supports_cancel(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()
    child_gate = asyncio.Event()
    gated_llm = _SlowLLMWrapper(
        create_llm_client(settings),
        gate=child_gate,
        gate_keyword="成都",
    )

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(
            settings=settings, app_db=app_db, checkpointer=ckpt, llm_client=gated_llm
        )
        manager = RunManager(runner=runner, heartbeat_seconds=15.0)
        start_d = (shanghai_today() + dt.timedelta(days=6)).isoformat()

        # 先在 T1 完成杭州行程
        prep1, stream1 = await manager.start_chat_stream(
            user_id="u1",
            message=f"从上海出发，{start_d}去杭州玩2天",
        )
        _ = [_parse_sse_frame(raw) async for raw in stream1]

        _, resume_stream = await manager.start_resume_stream(
            user_id="u1",
            thread_id=prep1.thread_id,
            resume_payload={"action": "confirm"},
        )
        _ = [_parse_sse_frame(raw) async for raw in resume_stream]
        parent_before = await app_db.get_trip_for_user(prep1.thread_id, user_id="u1")
        assert parent_before.status == "completed"
        assert parent_before.latest_itinerary is not None

        # 在 T1 上发起 restart_trip，校验同一条 SSE 流先后收到 T1 与子线程 T2 的 seq=1 run_started
        _, restart_stream = await manager.start_chat_stream(
            user_id="u1",
            thread_id=prep1.thread_id,
            message="改去成都玩 2 天",
        )

        run_started_frames: list[dict[str, Any]] = []
        trailing_frames: list[dict[str, Any]] = []
        cancel_result: dict[str, Any] | None = None
        child_thread_id: str | None = None
        child_run_id: str | None = None

        async for raw in restart_stream:
            frame = _parse_sse_frame(raw)
            if frame["event"] == "run_started":
                run_started_frames.append(frame)
                if len(run_started_frames) == 2:
                    child_thread_id = frame["data"]["thread_id"]
                    child_run_id = frame["data"]["run_id"]
                    cancel_result = await manager.cancel_run(
                        user_id="u1",
                        thread_id=child_thread_id,
                        run_id=child_run_id,
                    )
            else:
                trailing_frames.append(frame)

        assert len(run_started_frames) == 2
        parent_start, child_start = run_started_frames
        assert parent_start["data"]["seq"] == 1
        assert parent_start["data"]["thread_id"] == prep1.thread_id
        assert child_start["data"]["seq"] == 1
        assert child_start["data"]["thread_id"] != prep1.thread_id
        assert child_start["data"]["parent_thread_id"] == prep1.thread_id

        assert cancel_result is not None
        assert cancel_result["status"] == "cancelled"
        assert child_thread_id is not None
        assert child_run_id is not None

        child_trip = await app_db.get_trip_for_user(child_thread_id, user_id="u1")
        assert child_trip.status == "cancelled"
        assert child_trip.active_run_id is None
        assert any(
            f["event"] == "run_cancelled" and f["data"]["thread_id"] == child_thread_id
            for f in trailing_frames
        )

        # 原行程 T1 保持只读完整不被覆写
        parent_after = await app_db.get_trip_for_user(prep1.thread_id, user_id="u1")
        assert parent_after.status == "completed"
        assert parent_after.latest_itinerary is not None
        assert parent_after.latest_itinerary.request.destination == "杭州"

        await manager.shutdown()


@pytest.mark.asyncio
async def test_background_memory_does_not_block_sse_stream_completion(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)
        memory_calls: list[str] = []
        memory_finished = asyncio.Event()

        async def _slow_memory_extraction(
            user_id: str,
            itinerary: Any,
            committed_user_messages: list[str] | None = None,
            thread_id: str | None = None,
        ) -> UserPreferences:
            await asyncio.sleep(0.25)
            memory_calls.append(f"{user_id}:{thread_id}")
            memory_finished.set()
            return UserPreferences(user_id=user_id)

        runner.run_memory_extraction = _slow_memory_extraction  # type: ignore[method-assign]
        manager = RunManager(runner=runner, heartbeat_seconds=15.0)
        start_d = (shanghai_today() + dt.timedelta(days=7)).isoformat()

        prep, stream1 = await manager.start_chat_stream(
            user_id="u1",
            message=f"从上海出发，{start_d}去杭州玩2天",
        )
        _ = [_parse_sse_frame(raw) async for raw in stream1]

        _, resume_stream = await manager.start_resume_stream(
            user_id="u1",
            thread_id=prep.thread_id,
            resume_payload={"action": "confirm"},
        )

        t_trace: float | None = None
        frames: list[dict[str, Any]] = []
        async for raw in resume_stream:
            frame = _parse_sse_frame(raw)
            frames.append(frame)
            if frame["event"] == "trace_completed":
                t_trace = time.perf_counter()
        t_closed = time.perf_counter()

        assert t_trace is not None
        assert any(f["event"] == "trace_completed" for f in frames)
        assert (t_closed - t_trace) < 0.1
        assert len(memory_calls) == 0
        assert not memory_finished.is_set()

        await manager.wait_for_background_tasks(timeout=2.0)
        assert memory_finished.is_set()
        assert memory_calls == [f"u1:{prep.thread_id}"]

        await manager.shutdown()


@pytest.mark.asyncio
async def test_cancel_active_for_thread_and_stream_validation_guards(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()
    gate = asyncio.Event()
    gated_llm = _SlowLLMWrapper(
        create_llm_client(settings),
        gate=gate,
        gate_keyword="杭州",
    )

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(
            settings=settings, app_db=app_db, checkpointer=ckpt, llm_client=gated_llm
        )
        manager = RunManager(runner=runner, heartbeat_seconds=15.0)
        start_d = (shanghai_today() + dt.timedelta(days=8)).isoformat()

        prep, stream = await manager.start_chat_stream(
            user_id="u1",
            message=f"从上海出发，{start_d}去杭州玩2天",
        )
        first_frame = _parse_sse_frame(await anext(stream))
        assert first_frame["event"] == "run_started"

        with pytest.raises(TripAccessDeniedError):
            await manager.stream_run_events(
                user_id="intruder",
                thread_id=prep.thread_id,
                run_id=prep.run_id,
            )

        with pytest.raises(RunNotFoundError):
            await manager.stream_run_events(
                user_id="u1",
                thread_id=prep.thread_id,
                run_id="nonexistent-run-id",
            )

        # 安全中止并等待活跃线程任务退出
        await manager.cancel_active_for_thread(user_id="u1", thread_id=prep.thread_id)
        assert manager.is_run_active(prep.thread_id, prep.run_id) is False
        trip = await app_db.get_trip_for_user(prep.thread_id, user_id="u1")
        assert trip.status == "cancelled"
        assert trip.active_run_id is None

        # 幂等再次 cancel_run
        idem = await manager.cancel_run(
            user_id="u1",
            thread_id=prep.thread_id,
            run_id=prep.run_id,
        )
        assert idem["status"] == "cancelled"
        assert idem["cancelled"] is True

        # 仅 DB 持锁时 cancel_run 也应释放锁并写入 run_cancelled
        stale_run = await app_db.acquire_run_lock(
            prep.thread_id,
            user_id="u1",
            run_id="stale-db-lock",
        )
        db_cancel = await manager.cancel_run(
            user_id="u1",
            thread_id=prep.thread_id,
            run_id=stale_run,
        )
        assert db_cancel["status"] == "cancelled"
        stale_events = await app_db.list_run_events(
            stale_run,
            thread_id=prep.thread_id,
            user_id="u1",
        )
        assert [e.event_type for e in stale_events] == ["run_cancelled"]

        await stream.aclose()
        await manager.shutdown()


@pytest.mark.asyncio
async def test_concurrent_double_cancel_and_immediate_shutdown_do_not_leak_lock(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()
    gate = asyncio.Event()
    gated_llm = _SlowLLMWrapper(
        create_llm_client(settings),
        gate=gate,
        gate_keyword="杭州",
    )

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(
            settings=settings, app_db=app_db, checkpointer=ckpt, llm_client=gated_llm
        )
        manager = RunManager(runner=runner, heartbeat_seconds=15.0)
        start_d = (shanghai_today() + dt.timedelta(days=9)).isoformat()

        # 1. 并发重复取消不打断清理路径，且仅产生一条 run_cancelled
        prep1, stream1 = await manager.start_chat_stream(
            user_id="u1",
            message=f"从上海出发，{start_d}去杭州玩2天",
        )
        _ = _parse_sse_frame(await anext(stream1))

        res_a, res_b, _ = await asyncio.gather(
            manager.cancel_run(user_id="u1", thread_id=prep1.thread_id, run_id=prep1.run_id),
            manager.cancel_run(user_id="u1", thread_id=prep1.thread_id, run_id=prep1.run_id),
            manager.cancel_active_for_thread(user_id="u1", thread_id=prep1.thread_id),
        )
        assert res_a["status"] == "cancelled"
        assert res_b["status"] == "cancelled"

        trip1 = await app_db.get_trip_for_user(prep1.thread_id, user_id="u1")
        assert trip1.status == "cancelled"
        assert trip1.active_run_id is None
        events1 = await app_db.list_run_events(
            prep1.run_id, thread_id=prep1.thread_id, user_id="u1"
        )
        assert sum(1 for e in events1 if e.event_type == "run_cancelled") == 1
        rest_frames1 = [_parse_sse_frame(raw) async for raw in stream1]
        assert sum(1 for f in rest_frames1 if f["event"] == "run_cancelled") == 1

        # 2. start_chat_stream 返回后未经 await 立即 shutdown()，锁必须释放且流不挂起
        prep2, stream2 = await manager.start_chat_stream(
            user_id="u1",
            message=f"从上海出发，{start_d}去杭州玩2天",
        )
        await manager.shutdown()

        trip2 = await app_db.get_trip_for_user(prep2.thread_id, user_id="u1")
        assert trip2.status == "cancelled"
        assert trip2.active_run_id is None
        events2 = await app_db.list_run_events(
            prep2.run_id, thread_id=prep2.thread_id, user_id="u1"
        )
        assert sum(1 for e in events2 if e.event_type == "run_cancelled") == 1
        frames2 = [_parse_sse_frame(raw) async for raw in stream2]
        assert any(f["event"] == "run_cancelled" for f in frames2)


@pytest.mark.asyncio
async def test_replay_parent_run_while_active_child_run_already_started_includes_child_events(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()
    child_gate = asyncio.Event()
    gated_llm = _SlowLLMWrapper(
        create_llm_client(settings),
        gate=child_gate,
        gate_keyword="成都",
    )

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(
            settings=settings, app_db=app_db, checkpointer=ckpt, llm_client=gated_llm
        )
        manager = RunManager(runner=runner, heartbeat_seconds=15.0)
        start_d = (shanghai_today() + dt.timedelta(days=10)).isoformat()

        prep1, stream1 = await manager.start_chat_stream(
            user_id="u1",
            message=f"从上海出发，{start_d}去杭州玩2天",
        )
        _ = [_parse_sse_frame(raw) async for raw in stream1]
        _, resume_stream = await manager.start_resume_stream(
            user_id="u1",
            thread_id=prep1.thread_id,
            resume_payload={"action": "confirm"},
        )
        _ = [_parse_sse_frame(raw) async for raw in resume_stream]

        prep_restart, restart_stream = await manager.start_chat_stream(
            user_id="u1",
            thread_id=prep1.thread_id,
            message="改去成都玩 2 天",
        )

        # 等到子线程 T2 已经发射 run_started 并落库后，断掉原流并使用父 (T1, R1) 重连补拉
        child_thread_id: str | None = None
        child_run_id: str | None = None
        try:
            async for raw in restart_stream:
                frame = _parse_sse_frame(raw)
                if (
                    frame["event"] == "run_started"
                    and frame["data"]["thread_id"] != prep1.thread_id
                ):
                    child_thread_id = frame["data"]["thread_id"]
                    child_run_id = frame["data"]["run_id"]
                    break
        finally:
            await restart_stream.aclose()

        assert child_thread_id is not None and child_run_id is not None
        assert manager.is_run_active(prep1.thread_id, prep_restart.run_id) is True

        reconnected_stream = await manager.stream_run_events(
            user_id="u1",
            thread_id=prep1.thread_id,
            run_id=prep_restart.run_id,
            after_seq=1,
        )
        child_gate.set()
        reconnected_frames = [_parse_sse_frame(raw) async for raw in reconnected_stream]

        child_starts = [
            f
            for f in reconnected_frames
            if f["event"] == "run_started" and f["data"]["run_id"] == child_run_id
        ]
        assert len(child_starts) == 1
        assert child_starts[0]["data"]["seq"] == 1
        assert child_starts[0]["data"]["parent_thread_id"] == prep1.thread_id

        child_seqs = [
            f["data"]["seq"] for f in reconnected_frames if f["data"]["run_id"] == child_run_id
        ]
        assert child_seqs == list(range(1, len(child_seqs) + 1))
        assert any(
            f["event"] == "trace_completed" and f["data"]["run_id"] == child_run_id
            for f in reconnected_frames
        )

        await manager.shutdown()


@pytest.mark.asyncio
async def test_cancel_after_terminal_status_finalized_does_not_emit_spurious_run_cancelled(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)
        orig_execute = runner.execute_prepared_chat_run

        async def _cancel_after_finalized(**kwargs: Any) -> Any:
            await orig_execute(**kwargs)
            raise asyncio.CancelledError

        runner.execute_prepared_chat_run = _cancel_after_finalized  # type: ignore[method-assign]
        manager = RunManager(runner=runner, heartbeat_seconds=15.0)

        prep, stream = await manager.start_chat_stream(
            user_id="u1",
            message="我想去东京玩 5 天",
        )
        frames = [_parse_sse_frame(raw) async for raw in stream]

        assert any(f["event"] == "trace_completed" for f in frames)
        assert not any(f["event"] == "run_cancelled" for f in frames)

        trip = await app_db.get_trip_for_user(prep.thread_id, user_id="u1")
        assert trip.status == "completed"
        assert trip.active_run_id is None
        db_events = await app_db.list_run_events(
            prep.run_id, thread_id=prep.thread_id, user_id="u1"
        )
        assert not any(e.event_type == "run_cancelled" for e in db_events)

        await manager.shutdown()


@pytest.mark.asyncio
async def test_cancel_during_startup_tick_waits_for_lock_release(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)
        manager = RunManager(runner=runner, heartbeat_seconds=15.0)
        start_d = (shanghai_today() + dt.timedelta(days=11)).isoformat()

        orig_run_detached = manager._run_detached
        startup_tick_reached = asyncio.Event()
        never_entered = asyncio.Event()

        async def _pre_try_startup_window(**kwargs: Any) -> None:
            # 模拟 task 已创建并注册到 _active_by_*，但 _run_detached 尚未进入 try: 块的窗口
            startup_tick_reached.set()
            await never_entered.wait()
            await orig_run_detached(**kwargs)

        monkeypatch.setattr(manager, "_run_detached", _pre_try_startup_window)

        # 场景 1：startup-window 内调用 cancel_run，必须等到锁释放且 status == "cancelled" 才返回
        launch_task_1 = asyncio.create_task(
            manager.start_chat_stream(
                user_id="u1",
                message=f"从上海出发，{start_d}去杭州玩2天",
            )
        )
        await asyncio.wait_for(startup_tick_reached.wait(), timeout=5.0)
        handles_1 = list(manager._active_by_key.values())
        assert len(handles_1) == 1
        handle_1 = handles_1[0]

        cancel_res = await manager.cancel_run(
            user_id="u1",
            thread_id=handle_1.primary_thread_id,
            run_id=handle_1.primary_run_id,
        )
        assert handle_1.done.is_set()
        assert cancel_res["status"] == "cancelled"
        assert cancel_res["cancelled"] is True
        trip_1 = await app_db.get_trip_for_user(handle_1.primary_thread_id, user_id="u1")
        assert trip_1.status == "cancelled"
        assert trip_1.active_run_id is None

        _, stream_1 = await launch_task_1
        frames_1 = [_parse_sse_frame(raw) async for raw in stream_1]
        assert sum(1 for f in frames_1 if f["event"] == "run_cancelled") == 1

        # 场景 2：startup-window 内调用 cancel_active_for_thread，同样必须等到锁释放与 done 置位
        startup_tick_reached.clear()
        launch_task_2 = asyncio.create_task(
            manager.start_chat_stream(
                user_id="u1",
                message=f"从北京出发，{start_d}去杭州玩2天",
            )
        )
        await asyncio.wait_for(startup_tick_reached.wait(), timeout=5.0)
        handles_2 = list(manager._active_by_key.values())
        assert len(handles_2) == 1
        handle_2 = handles_2[0]

        await manager.cancel_active_for_thread(
            user_id="u1",
            thread_id=handle_2.primary_thread_id,
        )
        assert handle_2.done.is_set()
        trip_2 = await app_db.get_trip_for_user(handle_2.primary_thread_id, user_id="u1")
        assert trip_2.status == "cancelled"
        assert trip_2.active_run_id is None

        _, stream_2 = await launch_task_2
        frames_2 = [_parse_sse_frame(raw) async for raw in stream_2]
        assert sum(1 for f in frames_2 if f["event"] == "run_cancelled") == 1

        await manager.shutdown()


@pytest.mark.asyncio
async def test_shutdown_cancels_timed_out_memory_tasks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)
        manager = RunManager(runner=runner, heartbeat_seconds=15.0)

        cancelled_flag = asyncio.Event()
        started_flag = asyncio.Event()

        async def _lingering_memory() -> None:
            started_flag.set()
            try:
                await asyncio.sleep(60.0)
            except asyncio.CancelledError:
                cancelled_flag.set()
                raise

        task = asyncio.create_task(_lingering_memory())
        manager._memory_tasks.add(task)
        task.add_done_callback(manager._memory_tasks.discard)
        await asyncio.wait_for(started_flag.wait(), timeout=2.0)

        async def _immediate_timeout(timeout: float = 5.0) -> None:
            return None

        monkeypatch.setattr(manager, "wait_for_background_tasks", _immediate_timeout)
        await manager.shutdown()

        assert cancelled_flag.is_set()
        assert task.done()
        assert len(manager._memory_tasks) == 0
