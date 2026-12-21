from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from trip_agent.agent import PreparedRun, RecordSink, SessionRunResult, TripSessionRunner
from trip_agent.api.sse import format_heartbeat_event, format_sse_event
from trip_agent.storage import RunEventRecord

logger = logging.getLogger(__name__)


class RunNotFoundError(LookupError):
    """目标行程下不存在指定的 run_id。"""


@dataclass
class _ActiveExecution:
    """跟踪单个独立后台运行及其可能接力的子线程/子运行别名和 SSE 订阅者。"""

    primary_thread_id: str
    primary_run_id: str
    current_thread_id: str
    current_run_id: str
    user_id: str
    subscribers: set[asyncio.Queue[RunEventRecord | None]] = field(default_factory=set)
    done: asyncio.Event = field(default_factory=asyncio.Event)
    started: asyncio.Event = field(default_factory=asyncio.Event)
    cleanup_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    linked_keys: list[tuple[str, str]] = field(default_factory=list)
    linked_threads: set[str] = field(default_factory=set)
    task: asyncio.Task[Any] | None = None
    cancel_requested: bool = False
    broadcasted_cancelled_runs: set[str] = field(default_factory=set)


class RunManager:
    """管理独立于 SSE 连接的后台规划任务、事件广播、断线重连补拉与心跳保活。"""

    def __init__(
        self,
        runner: TripSessionRunner,
        heartbeat_seconds: float = 15.0,
        quota_guard: Any | None = None,
    ) -> None:
        if heartbeat_seconds <= 0:
            raise ValueError("heartbeat_seconds must be positive")
        self.runner = runner
        self.heartbeat_seconds = float(heartbeat_seconds)
        self.quota_guard = quota_guard
        self._active_by_key: dict[tuple[str, str], _ActiveExecution] = {}
        self._active_by_thread: dict[str, _ActiveExecution] = {}
        self._memory_tasks: set[asyncio.Task[None]] = set()

    def is_run_active(self, thread_id: str, run_id: str) -> bool:
        """判断指定 (thread_id, run_id) 是否仍在后台活跃执行。"""
        exec_handle = self._active_by_key.get((thread_id, run_id))
        return (
            exec_handle is not None
            and not exec_handle.done.is_set()
            and exec_handle.task is not None
            and not exec_handle.task.done()
        )

    async def start_chat_stream(
        self,
        *,
        user_id: str,
        message: str,
        thread_id: str | None = None,
    ) -> tuple[PreparedRun, AsyncIterator[str]]:
        """在建流前同步抢锁，启动独立后台运行并返回 (PreparedRun, SSE 流)。"""
        prepared = await self.runner.prepare_chat_run(user_id=user_id, thread_id=thread_id)
        return await self._launch_execution(
            prepared=prepared,
            user_id=user_id,
            execute_fn=lambda record_sink: self.runner.execute_prepared_chat_run(
                prepared=prepared,
                user_id=user_id,
                message=message,
                record_sink=record_sink,
                run_background_memory=False,
            ),
        )

    async def start_resume_stream(
        self,
        *,
        user_id: str,
        thread_id: str,
        resume_payload: dict[str, Any],
    ) -> tuple[PreparedRun, AsyncIterator[str]]:
        """在建流前完成抢锁与 HITL 挂起态预检，启动独立后台恢复运行并返回 SSE 流。"""
        prepared = await self.runner.prepare_resume_run(user_id=user_id, thread_id=thread_id)
        return await self._launch_execution(
            prepared=prepared,
            user_id=user_id,
            execute_fn=lambda record_sink: self.runner.execute_prepared_resume_run(
                prepared=prepared,
                user_id=user_id,
                resume_payload=resume_payload,
                record_sink=record_sink,
                run_background_memory=False,
            ),
        )

    async def stream_run_events(
        self,
        *,
        user_id: str,
        thread_id: str,
        run_id: str,
        after_seq: int = 0,
    ) -> AsyncIterator[str]:
        """校验归属与 run 存在性后返回可断点补拉并无缝续接实时广播的 SSE 流。"""
        await self.runner.app_db.get_trip_for_user(thread_id, user_id)

        exec_handle = self._active_by_key.get((thread_id, run_id))
        if exec_handle is not None and not exec_handle.done.is_set():
            # 必须先挂载订阅队列再查询 DB，防止补拉窗口内丢失实时事件
            queue: asyncio.Queue[RunEventRecord | None] = asyncio.Queue()
            exec_handle.subscribers.add(queue)
            keys_snapshot = list(exec_handle.linked_keys)
            try:
                history = await self.runner.app_db.list_run_events(
                    run_id,
                    after_seq=after_seq,
                    thread_id=thread_id,
                    user_id=user_id,
                )
                target_key = (thread_id, run_id)
                if target_key in keys_snapshot:
                    target_idx = keys_snapshot.index(target_key)
                    for child_tid, child_rid in keys_snapshot[target_idx + 1 :]:
                        child_history = await self.runner.app_db.list_run_events(
                            child_rid,
                            after_seq=0,
                            thread_id=child_tid,
                            user_id=user_id,
                        )
                        history.extend(child_history)
            except BaseException:
                exec_handle.subscribers.discard(queue)
                raise
            return self._stream_events(
                exec_handle=exec_handle,
                queue=queue,
                initial_history=history,
                initial_run_id=run_id,
                initial_thread_id=thread_id,
                after_seq=after_seq,
            )

        has_run = await self.runner.app_db.has_run_for_thread(thread_id, run_id, user_id)
        if not has_run:
            raise RunNotFoundError(f"Run '{run_id}' not found for trip '{thread_id}'")

        history = await self.runner.app_db.list_run_events(
            run_id,
            after_seq=after_seq,
            thread_id=thread_id,
            user_id=user_id,
        )
        return self._stream_events(
            exec_handle=None,
            queue=None,
            initial_history=history,
            initial_run_id=run_id,
            initial_thread_id=thread_id,
            after_seq=after_seq,
        )

    async def cancel_run(
        self,
        *,
        user_id: str,
        thread_id: str,
        run_id: str,
    ) -> dict[str, Any]:
        """校验归属并取消活跃后台任务或释放残留 DB 锁，等待清理完成后幂等返回状态。"""
        trip = await self.runner.app_db.get_trip_for_user(thread_id, user_id)
        invalidate_fn = getattr(self.runner, "invalidate_prefetch", None)
        if callable(invalidate_fn):
            invalidate_fn(thread_id)
        exec_handle = self._active_by_key.get((thread_id, run_id))

        if exec_handle is not None and not exec_handle.done.is_set():
            await self._cancel_execution_handle(exec_handle)
        elif trip.active_run_id == run_id:
            await self.runner.cancel_run_state(user_id, thread_id, run_id)
        else:
            has_run = await self.runner.app_db.has_run_for_thread(thread_id, run_id, user_id)
            if not has_run:
                raise RunNotFoundError(f"Run '{run_id}' not found for trip '{thread_id}'")

        updated = await self.runner.app_db.get_trip_for_user(thread_id, user_id)
        return {
            "thread_id": thread_id,
            "run_id": run_id,
            "status": updated.status,
            "cancelled": updated.status == "cancelled",
        }

    async def cancel_active_for_thread(self, *, user_id: str, thread_id: str) -> None:
        """在删除行程前安全中止并等待该线程关联的活跃后台任务完全退出。"""
        trip = await self.runner.app_db.get_trip_for_user(thread_id, user_id)
        invalidate_fn = getattr(self.runner, "invalidate_prefetch", None)
        if callable(invalidate_fn):
            invalidate_fn(thread_id)
        exec_handle = self._active_by_thread.get(thread_id)
        if exec_handle is not None and not exec_handle.done.is_set():
            await self._cancel_execution_handle(exec_handle)
            return
        if trip.active_run_id is not None:
            await self.runner.cancel_run_state(user_id, thread_id, trip.active_run_id)

    async def wait_for_background_tasks(self, timeout: float = 5.0) -> None:
        """等待所有异步后台记忆提炼任务收尾（供测试与优雅停机使用）。"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            pending_tasks = [t for t in self._memory_tasks if not t.done()]
            if not pending_tasks:
                return
            remaining = deadline - loop.time()
            if remaining <= 0:
                logger.warning(
                    "Timed out waiting for %d background memory task(s)",
                    len(pending_tasks),
                )
                return
            await asyncio.wait(pending_tasks, timeout=remaining)

    async def shutdown(self) -> None:
        """取消全部活跃后台运行并等待异步记忆任务收尾。"""
        handles = list({id(h): h for h in self._active_by_key.values()}.values())
        if handles:
            await asyncio.gather(
                *(self._cancel_execution_handle(handle) for handle in handles),
                return_exceptions=True,
            )
        await self.wait_for_background_tasks()
        remaining = [t for t in self._memory_tasks if not t.done()]
        if remaining:
            for task in remaining:
                task.cancel()
            await asyncio.gather(*remaining, return_exceptions=True)
        if hasattr(self.runner, "aclose"):
            await self.runner.aclose()

    async def _ensure_cancelled_finalized(
        self,
        exec_handle: _ActiveExecution,
        thread_id: str,
        run_id: str,
    ) -> None:
        """幂等地将已取消运行置为终态、释放 DB 锁并唤醒订阅者。"""
        async with exec_handle.cleanup_lock:
            if exec_handle.done.is_set():
                return
            try:
                await self._finalize_cancelled_execution(
                    user_id=exec_handle.user_id,
                    exec_handle=exec_handle,
                    thread_id=thread_id,
                    run_id=run_id,
                )
            finally:
                self._cleanup_execution(exec_handle)

    async def _cancel_execution_handle(self, exec_handle: _ActiveExecution) -> None:
        if exec_handle.task is None:
            if not exec_handle.done.is_set():
                await self._ensure_cancelled_finalized(
                    exec_handle,
                    exec_handle.current_thread_id,
                    exec_handle.current_run_id,
                )
            return
        if not exec_handle.cancel_requested and not exec_handle.task.done():
            exec_handle.cancel_requested = True
            exec_handle.task.cancel()
        await asyncio.gather(exec_handle.task, return_exceptions=True)
        if not exec_handle.done.is_set():
            await self._ensure_cancelled_finalized(
                exec_handle,
                exec_handle.current_thread_id,
                exec_handle.current_run_id,
            )
        await exec_handle.done.wait()

    async def _launch_execution(
        self,
        *,
        prepared: PreparedRun,
        user_id: str,
        execute_fn: Callable[[RecordSink], Awaitable[SessionRunResult]],
    ) -> tuple[PreparedRun, AsyncIterator[str]]:
        initial_queue: asyncio.Queue[RunEventRecord | None] = asyncio.Queue()
        exec_handle = _ActiveExecution(
            primary_thread_id=prepared.thread_id,
            primary_run_id=prepared.run_id,
            current_thread_id=prepared.thread_id,
            current_run_id=prepared.run_id,
            user_id=user_id,
            subscribers={initial_queue},
            linked_keys=[(prepared.thread_id, prepared.run_id)],
            linked_threads={prepared.thread_id},
        )
        self._active_by_key[(prepared.thread_id, prepared.run_id)] = exec_handle
        self._active_by_thread[prepared.thread_id] = exec_handle

        task = asyncio.create_task(
            self._run_detached(
                exec_handle=exec_handle,
                user_id=user_id,
                execute_fn=execute_fn,
            )
        )
        exec_handle.task = task
        task.add_done_callback(lambda _: exec_handle.started.set())

        try:
            await exec_handle.started.wait()
        except BaseException:
            if not exec_handle.done.is_set():
                await self._cancel_execution_handle(exec_handle)
                if not exec_handle.done.is_set():
                    await self._ensure_cancelled_finalized(
                        exec_handle,
                        exec_handle.current_thread_id,
                        exec_handle.current_run_id,
                    )
            raise

        if task.done() and not exec_handle.done.is_set():
            await self._ensure_cancelled_finalized(
                exec_handle,
                exec_handle.current_thread_id,
                exec_handle.current_run_id,
            )

        stream = self._stream_events(
            exec_handle=exec_handle,
            queue=initial_queue,
            initial_history=[],
            initial_run_id=prepared.run_id,
            initial_thread_id=prepared.thread_id,
            after_seq=0,
        )
        return prepared, stream

    async def _run_detached(
        self,
        *,
        exec_handle: _ActiveExecution,
        user_id: str,
        execute_fn: Callable[[RecordSink], Awaitable[SessionRunResult]],
    ) -> None:
        async def _record_sink(rec: RunEventRecord) -> None:
            if rec.event_type == "run_started":
                exec_handle.current_thread_id = rec.thread_id
                exec_handle.current_run_id = rec.run_id
                key = (rec.thread_id, rec.run_id)
                if key not in exec_handle.linked_keys:
                    exec_handle.linked_keys.append(key)
                exec_handle.linked_threads.add(rec.thread_id)
                self._active_by_key[key] = exec_handle
                self._active_by_thread[rec.thread_id] = exec_handle
            elif rec.event_type == "run_cancelled":
                exec_handle.broadcasted_cancelled_runs.add(rec.run_id)

            for sub_q in list(exec_handle.subscribers):
                sub_q.put_nowait(rec)

        result: SessionRunResult | None = None
        try:
            exec_handle.started.set()
            result = await execute_fn(_record_sink)
        except asyncio.CancelledError:
            target_thread_id = exec_handle.current_thread_id
            target_run_id = exec_handle.current_run_id
            cleanup_task = asyncio.create_task(
                self._ensure_cancelled_finalized(
                    exec_handle,
                    target_thread_id,
                    target_run_id,
                )
            )
            while not cleanup_task.done():
                try:
                    await asyncio.shield(cleanup_task)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    logger.warning(
                        "Failed to finalize cancelled run=%s thread=%s",
                        target_run_id,
                        target_thread_id,
                        exc_info=True,
                    )
                    break
            raise
        except Exception:
            logger.warning(
                "Detached execution failed for run=%s thread=%s",
                exec_handle.current_run_id,
                exec_handle.current_thread_id,
                exc_info=True,
            )
        finally:
            if not exec_handle.done.is_set():
                self._cleanup_execution(exec_handle)

        if result is not None and result.trace is not None and self.quota_guard is not None:
            record_fn = getattr(self.quota_guard, "record_usage", None)
            if callable(record_fn):
                record_fn(
                    tokens=int(getattr(result.trace, "total_tokens", 0) or 0),
                    map_calls=int(getattr(result.trace, "map_api_calls", 0) or 0),
                )

        if (
            result is not None
            and result.status == "completed"
            and result.itinerary is not None
            and getattr(result, "itinerary_changed", True)
        ):
            self._schedule_memory_task(user_id=user_id, result=result)

    async def _finalize_cancelled_execution(
        self,
        *,
        user_id: str,
        exec_handle: _ActiveExecution,
        thread_id: str,
        run_id: str,
    ) -> None:
        await self.runner.cancel_run_state(user_id, thread_id, run_id)
        trip = await self.runner.app_db.get_trip_for_user(thread_id, user_id)
        if trip.status != "cancelled":
            return
        events = await self.runner.app_db.list_run_events(
            run_id,
            thread_id=thread_id,
            user_id=user_id,
        )
        cancelled_rec = next((e for e in events if e.event_type == "run_cancelled"), None)
        if cancelled_rec is None:
            cancelled_rec = await self.runner.app_db.append_run_event(
                run_id,
                thread_id,
                "run_cancelled",
                {"run_id": run_id, "thread_id": thread_id},
            )
        if run_id not in exec_handle.broadcasted_cancelled_runs:
            exec_handle.broadcasted_cancelled_runs.add(run_id)
            for sub_q in list(exec_handle.subscribers):
                sub_q.put_nowait(cancelled_rec)

    def _cleanup_execution(self, exec_handle: _ActiveExecution) -> None:
        for key in exec_handle.linked_keys:
            if self._active_by_key.get(key) is exec_handle:
                self._active_by_key.pop(key, None)
        for tid in exec_handle.linked_threads:
            if self._active_by_thread.get(tid) is exec_handle:
                self._active_by_thread.pop(tid, None)
        exec_handle.done.set()
        for sub_q in list(exec_handle.subscribers):
            sub_q.put_nowait(None)

    def _schedule_memory_task(self, *, user_id: str, result: SessionRunResult) -> None:
        assert result.itinerary is not None
        itinerary = result.itinerary
        target_thread_id = result.thread_id

        async def _run_memory() -> None:
            try:
                await self.runner.run_memory_extraction(
                    user_id=user_id,
                    itinerary=itinerary,
                    thread_id=target_thread_id,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning(
                    "Background memory extraction failed for user=%s thread=%s",
                    user_id,
                    target_thread_id,
                    exc_info=True,
                )

        task = asyncio.create_task(_run_memory())
        self._memory_tasks.add(task)
        task.add_done_callback(self._memory_tasks.discard)

    @staticmethod
    def _emit_if_new(
        record: RunEventRecord,
        last_seq_by_run: dict[str, int],
    ) -> str | None:
        prev_seq = last_seq_by_run.get(record.run_id, 0)
        if record.seq <= prev_seq:
            return None
        last_seq_by_run[record.run_id] = record.seq
        return format_sse_event(record)

    async def _stream_events(
        self,
        *,
        exec_handle: _ActiveExecution | None,
        queue: asyncio.Queue[RunEventRecord | None] | None,
        initial_history: list[RunEventRecord],
        initial_run_id: str,
        initial_thread_id: str,
        after_seq: int,
    ) -> AsyncIterator[str]:
        # after_seq 仅约束初始 run_id，子 run_id 接力时从 seq=1 起正常下发
        last_seq_by_run: dict[str, int] = {}
        if after_seq > 0:
            last_seq_by_run[initial_run_id] = after_seq

        try:
            for rec in initial_history:
                frame = self._emit_if_new(rec, last_seq_by_run)
                if frame is not None:
                    yield frame

            while queue is not None:
                try:
                    item = await asyncio.wait_for(
                        queue.get(),
                        timeout=self.heartbeat_seconds,
                    )
                except TimeoutError:
                    hb_run_id = (
                        exec_handle.current_run_id if exec_handle is not None else initial_run_id
                    )
                    hb_thread_id = (
                        exec_handle.current_thread_id
                        if exec_handle is not None
                        else initial_thread_id
                    )
                    yield format_heartbeat_event(run_id=hb_run_id, thread_id=hb_thread_id)
                    continue

                if item is None:
                    break

                frame = self._emit_if_new(item, last_seq_by_run)
                if frame is not None:
                    yield frame
        finally:
            if exec_handle is not None and queue is not None:
                exec_handle.subscribers.discard(queue)
