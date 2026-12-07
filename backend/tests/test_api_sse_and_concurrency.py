from __future__ import annotations

import asyncio
import datetime as dt
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, TypeVar

import httpx
import pytest
from asgi_sse_helper import StreamingASGITransport, iter_sse_frames
from pydantic import BaseModel

from trip_agent.api.app import create_app
from trip_agent.core import Settings
from trip_agent.llm import create_llm_client
from trip_agent.tools import shanghai_today

T = TypeVar("T", bound=BaseModel)


class _SlowLLMWrapper:
    """包装 Mock LLM，支持注入可控延时或 Gate 以便测试 SSE 并发与取消。"""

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
        self.structured_delay = structured_delay
        self.stream_delay = stream_delay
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
        if self.structured_delay > 0:
            await asyncio.sleep(self.structured_delay)
        return await self._inner.complete_text(system_prompt, user_prompt, temperature=temperature)

    async def stream_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        if self.stream_delay > 0:
            await asyncio.sleep(self.stream_delay)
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
        if self.structured_delay > 0:
            await asyncio.sleep(self.structured_delay)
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
        app_db_path=str(tmp_path / "app.db"),
        checkpoint_db_path=str(tmp_path / "checkpoints.db"),
    )


async def _next_frame(
    frame_iter: AsyncIterator[dict[str, Any]],
    *,
    timeout: float = 10.0,
) -> dict[str, Any]:
    return await asyncio.wait_for(anext(frame_iter), timeout=timeout)


async def _collect_frames(
    frame_iter: AsyncIterator[dict[str, Any]],
    *,
    timeout: float = 15.0,
) -> list[dict[str, Any]]:
    async def _drain() -> list[dict[str, Any]]:
        return [frame async for frame in frame_iter]

    return await asyncio.wait_for(_drain(), timeout=timeout)


def _assert_contiguous_business_seqs(frames: list[dict[str, Any]], *, start: int = 1) -> list[int]:
    seqs = [f["data"]["seq"] for f in frames if f["event"] != "heartbeat"]
    assert seqs == list(range(start, start + len(seqs)))
    return seqs


@pytest.mark.asyncio
async def test_full_sse_flow_chat_hitl1_hitl2_to_completed(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    headers = {"X-User-Id": "user-sse-1"}
    start_d = (shanghai_today() + dt.timedelta(days=3)).isoformat()

    async with app.router.lifespan_context(app):
        transport = StreamingASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Chat 启动规划 -> 模糊日期触发 HITL #1
            async with client.stream(
                "POST",
                "/api/v1/trips/chat/stream",
                headers=headers,
                json={"message": "下周去杭州玩 3 天"},
            ) as resp1:
                assert resp1.status_code == 200
                assert "text/event-stream" in resp1.headers["content-type"]
                assert resp1.headers["cache-control"] == "no-cache"
                assert resp1.headers["x-accel-buffering"] == "no"
                thread_id = resp1.headers["x-thread-id"]
                run_id_1 = resp1.headers["x-run-id"]
                assert thread_id and run_id_1
                frames1 = await _collect_frames(iter_sse_frames(resp1))

            _assert_contiguous_business_seqs(frames1, start=1)
            events1 = [f["event"] for f in frames1]
            assert "run_started" in events1
            assert "node_update" in events1
            assert "trace_completed" in events1
            hitl1_frames = [f for f in frames1 if f["event"] == "hitl_interrupt"]
            assert len(hitl1_frames) == 1
            assert hitl1_frames[0]["data"]["interrupt_type"] == "hitl1"

            # 2. Resume HITL #1 -> 进入并行 Workers -> 停在 HITL #2
            async with client.stream(
                "POST",
                f"/api/v1/trips/{thread_id}/resume/stream",
                headers=headers,
                json={
                    "action": "confirm",
                    "destination": "杭州",
                    "start_date": start_d,
                    "days": 3,
                },
            ) as resp2:
                assert resp2.status_code == 200
                assert resp2.headers["x-thread-id"] == thread_id
                assert resp2.headers["x-run-id"]
                frames2 = await _collect_frames(iter_sse_frames(resp2))

            _assert_contiguous_business_seqs(frames2, start=1)
            events2 = [f["event"] for f in frames2]
            assert "run_started" in events2
            assert "trace_completed" in events2
            hitl2_frames = [f for f in frames2 if f["event"] == "hitl_interrupt"]
            assert len(hitl2_frames) == 1
            assert hitl2_frames[0]["data"]["interrupt_type"] == "hitl2"

            # 3. Resume HITL #2 -> 合成行程 -> 完成
            async with client.stream(
                "POST",
                f"/api/v1/trips/{thread_id}/resume/stream",
                headers=headers,
                json={"action": "confirm"},
            ) as resp3:
                assert resp3.status_code == 200
                assert resp3.headers["x-thread-id"] == thread_id
                assert resp3.headers["x-run-id"]
                frames3 = await _collect_frames(iter_sse_frames(resp3))

            _assert_contiguous_business_seqs(frames3, start=1)
            events3 = [f["event"] for f in frames3]
            assert "token_delta" in events3
            assert "itinerary_updated" in events3
            assert "trace_completed" in events3

            detail_resp = await client.get(f"/api/v1/trips/{thread_id}", headers=headers)
            assert detail_resp.status_code == 200
            assert detail_resp.json()["status"] == "completed"
            assert detail_resp.json()["itinerary"] is not None


@pytest.mark.asyncio
async def test_concurrent_chat_on_same_thread_returns_http_409_before_sse(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    gate = asyncio.Event()
    gated_llm = _SlowLLMWrapper(
        create_llm_client(settings),
        gate=gate,
        gate_keyword="杭州",
    )
    app = create_app(settings=settings, llm_client=gated_llm)
    headers = {"X-User-Id": "user-conc"}
    start_d = (shanghai_today() + dt.timedelta(days=4)).isoformat()

    async with app.router.lifespan_context(app):
        transport = StreamingASGITransport(app=app)
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
            client.stream(
                "POST",
                "/api/v1/trips/chat/stream",
                headers=headers,
                json={"message": f"从上海出发，{start_d}去杭州玩2天"},
            ) as resp1,
        ):
            assert resp1.status_code == 200
            thread_id = resp1.headers["x-thread-id"]
            frame_iter = iter_sse_frames(resp1)
            first_frame = await _next_frame(frame_iter)
            assert first_frame["event"] == "run_started"

            # 并发对同一 thread_id 发起 chat/stream 与 resume/stream，必须在建流前拒绝并返回 409
            chat_409, resume_409 = await asyncio.gather(
                client.post(
                    "/api/v1/trips/chat/stream",
                    headers=headers,
                    json={"message": "再加一天", "thread_id": thread_id},
                ),
                client.post(
                    f"/api/v1/trips/{thread_id}/resume/stream",
                    headers=headers,
                    json={"action": "confirm"},
                ),
            )

            for err_resp in (chat_409, resume_409):
                assert err_resp.status_code == 409
                assert "application/json" in err_resp.headers["content-type"]
                assert err_resp.json()["code"] == "RUN_IN_PROGRESS"

            gate.set()
            rest_frames = await _collect_frames(frame_iter)
            assert any(f["event"] == "trace_completed" for f in rest_frames)


@pytest.mark.asyncio
async def test_resume_on_non_hitl_thread_returns_http_409_without_leaking_lock(
    tmp_path: Path,
) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    headers = {"X-User-Id": "user-non-hitl"}
    start_d = (shanghai_today() + dt.timedelta(days=5)).isoformat()

    async with app.router.lifespan_context(app):
        transport = StreamingASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            async with client.stream(
                "POST",
                "/api/v1/trips/chat/stream",
                headers=headers,
                json={"message": f"从南京出发，{start_d}去杭州玩2天"},
            ) as resp1:
                assert resp1.status_code == 200
                thread_id = resp1.headers["x-thread-id"]
                await _collect_frames(iter_sse_frames(resp1))

            async with client.stream(
                "POST",
                f"/api/v1/trips/{thread_id}/resume/stream",
                headers=headers,
                json={"action": "confirm"},
            ) as resp2:
                assert resp2.status_code == 200
                await _collect_frames(iter_sse_frames(resp2))

            # 对已完成行程调用 resume/stream -> 409 INVALID_HITL_STATE 且立即释放锁
            bad_resume = await client.post(
                f"/api/v1/trips/{thread_id}/resume/stream",
                headers=headers,
                json={"action": "confirm"},
            )
            assert bad_resume.status_code == 409
            assert "application/json" in bad_resume.headers["content-type"]
            assert bad_resume.json()["code"] == "INVALID_HITL_STATE"

            detail = await client.get(f"/api/v1/trips/{thread_id}", headers=headers)
            assert detail.status_code == 200
            assert detail.json()["active_run_id"] is None

            # 随后同一线程仍可正常发起局部微调
            async with client.stream(
                "POST",
                "/api/v1/trips/chat/stream",
                headers=headers,
                json={"message": "第二天改轻松一点，我想吃火锅", "thread_id": thread_id},
            ) as resp_edit:
                assert resp_edit.status_code == 200
                edit_frames = await _collect_frames(iter_sse_frames(resp_edit))
            assert any(f["event"] == "itinerary_updated" for f in edit_frames)
            assert any(f["event"] == "trace_completed" for f in edit_frames)


@pytest.mark.asyncio
async def test_cross_user_access_denied_on_all_stream_and_run_routes(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    headers_a = {"X-User-Id": "user-a"}
    headers_b = {"X-User-Id": "user-b"}

    async with app.router.lifespan_context(app):
        transport = StreamingASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            async with client.stream(
                "POST",
                "/api/v1/trips/chat/stream",
                headers=headers_a,
                json={"message": "下周去杭州玩 3 天"},
            ) as resp_a:
                assert resp_a.status_code == 200
                thread_id = resp_a.headers["x-thread-id"]
                run_id = resp_a.headers["x-run-id"]
                await _collect_frames(iter_sse_frames(resp_a))

            # 用户 B 越权访问所有流式/补拉/取消端点 -> 403 TRIP_ACCESS_DENIED
            cross_checks = [
                await client.post(
                    "/api/v1/trips/chat/stream",
                    headers=headers_b,
                    json={"message": "篡改", "thread_id": thread_id},
                ),
                await client.post(
                    f"/api/v1/trips/{thread_id}/resume/stream",
                    headers=headers_b,
                    json={"action": "confirm"},
                ),
                await client.get(
                    f"/api/v1/trips/{thread_id}/runs/{run_id}/events",
                    headers=headers_b,
                    params={"format": "json"},
                ),
                await client.get(
                    f"/api/v1/trips/{thread_id}/runs/{run_id}/events",
                    headers={**headers_b, "Accept": "text/event-stream"},
                ),
                await client.post(
                    f"/api/v1/trips/{thread_id}/runs/{run_id}/cancel",
                    headers=headers_b,
                ),
            ]
            for resp in cross_checks:
                assert resp.status_code == 403
                assert resp.json()["code"] == "TRIP_ACCESS_DENIED"

            # 归属自己的线程但不存在的 run_id -> 404 RUN_NOT_FOUND（JSON 与 SSE 均一致）
            missing_json = await client.get(
                f"/api/v1/trips/{thread_id}/runs/run-missing/events",
                headers=headers_a,
                params={"format": "json"},
            )
            assert missing_json.status_code == 404
            assert missing_json.json()["code"] == "RUN_NOT_FOUND"

            missing_sse = await client.get(
                f"/api/v1/trips/{thread_id}/runs/run-missing/events",
                headers={**headers_a, "Accept": "text/event-stream"},
            )
            assert missing_sse.status_code == 404
            assert missing_sse.json()["code"] == "RUN_NOT_FOUND"

            # 缺失 X-User-Id 访问所有流式/补拉/取消路由 -> 401 MISSING_USER_ID
            unauth_checks = [
                await client.post("/api/v1/trips/chat/stream", json={"message": "去杭州"}),
                await client.post(
                    f"/api/v1/trips/{thread_id}/resume/stream",
                    json={"action": "confirm"},
                ),
                await client.get(f"/api/v1/trips/{thread_id}/runs/{run_id}/events"),
                await client.post(f"/api/v1/trips/{thread_id}/runs/{run_id}/cancel"),
            ]
            for resp in unauth_checks:
                assert resp.status_code == 401
                assert resp.json()["code"] == "MISSING_USER_ID"


@pytest.mark.asyncio
async def test_events_replay_supports_json_and_sse_after_seq_without_duplicates(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    slow_llm = _SlowLLMWrapper(create_llm_client(settings), structured_delay=0.05)
    app = create_app(settings=settings, llm_client=slow_llm)
    headers = {"X-User-Id": "user-replay"}
    start_d = (shanghai_today() + dt.timedelta(days=6)).isoformat()

    async with app.router.lifespan_context(app):
        transport = StreamingASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            initial_frames: list[dict[str, Any]] = []
            async with client.stream(
                "POST",
                "/api/v1/trips/chat/stream",
                headers=headers,
                json={"message": f"从上海出发，{start_d}去杭州玩2天"},
            ) as resp:
                assert resp.status_code == 200
                thread_id = resp.headers["x-thread-id"]
                run_id = resp.headers["x-run-id"]
                frame_iter = iter_sse_frames(resp)
                while len(initial_frames) < 2:
                    frame = await _next_frame(frame_iter)
                    if frame["event"] == "heartbeat":
                        continue
                    initial_frames.append(frame)

            assert [f["data"]["seq"] for f in initial_frames] == [1, 2]

            # 等待独立后台运行自然收敛到 waiting_hitl
            for _ in range(100):
                detail = await client.get(f"/api/v1/trips/{thread_id}", headers=headers)
                if detail.json()["active_run_id"] is None:
                    break
                await asyncio.sleep(0.03)
            assert detail.json()["active_run_id"] is None

            # 1. JSON 增量补拉 after=2
            json_replay = await client.get(
                f"/api/v1/trips/{thread_id}/runs/{run_id}/events",
                headers=headers,
                params={"after": 2, "format": "json"},
            )
            assert json_replay.status_code == 200
            json_data = json_replay.json()
            assert json_data["thread_id"] == thread_id
            assert json_data["run_id"] == run_id
            json_seqs = [ev["seq"] for ev in json_data["events"]]
            assert len(json_seqs) >= 2
            assert json_seqs == list(range(3, 3 + len(json_seqs)))
            assert json_data["last_seq"] == json_seqs[-1]
            assert any(ev["event_type"] == "trace_completed" for ev in json_data["events"])

            # 2. SSE 补拉 after=2 (Accept: text/event-stream)
            async with client.stream(
                "GET",
                f"/api/v1/trips/{thread_id}/runs/{run_id}/events",
                headers={**headers, "Accept": "text/event-stream"},
                params={"after": 2},
            ) as sse_replay:
                assert sse_replay.status_code == 200
                assert "text/event-stream" in sse_replay.headers["content-type"]
                sse_frames = await _collect_frames(iter_sse_frames(sse_replay))

            sse_seqs = _assert_contiguous_business_seqs(sse_frames, start=3)
            assert sse_seqs == json_seqs
            assert any(f["event"] == "hitl_interrupt" for f in sse_frames)
            assert any(f["event"] == "trace_completed" for f in sse_frames)


@pytest.mark.asyncio
async def test_cancel_endpoint_aborts_slow_run_and_allows_subsequent_chat(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    slow_llm = _SlowLLMWrapper(create_llm_client(settings), structured_delay=0.5)
    app = create_app(settings=settings, llm_client=slow_llm)
    headers = {"X-User-Id": "user-cancel"}
    start_d = (shanghai_today() + dt.timedelta(days=7)).isoformat()

    async with app.router.lifespan_context(app):
        transport = StreamingASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            async with client.stream(
                "POST",
                "/api/v1/trips/chat/stream",
                headers=headers,
                json={"message": f"从北京出发，{start_d}去杭州玩2天"},
            ) as resp:
                assert resp.status_code == 200
                thread_id = resp.headers["x-thread-id"]
                run_id = resp.headers["x-run-id"]
                frame_iter = iter_sse_frames(resp)
                first_frame = await _next_frame(frame_iter)
                assert first_frame["event"] == "run_started"

                cancel_resp = await client.post(
                    f"/api/v1/trips/{thread_id}/runs/{run_id}/cancel",
                    headers=headers,
                )
                assert cancel_resp.status_code == 200
                cancel_data = cancel_resp.json()
                assert cancel_data == {
                    "thread_id": thread_id,
                    "run_id": run_id,
                    "status": "cancelled",
                    "cancelled": True,
                }

                # 消费剩余事件并关闭流（应能看到 run_cancelled 且快速退出）
                remaining = await _collect_frames(frame_iter)
                assert any(f["event"] == "run_cancelled" for f in remaining)

            detail = await client.get(f"/api/v1/trips/{thread_id}", headers=headers)
            assert detail.status_code == 200
            assert detail.json()["active_run_id"] is None
            assert detail.json()["status"] == "cancelled"

            # 取消后取消延时并同一 thread_id 再次发消息可顺利完成规划
            slow_llm.structured_delay = 0.0
            async with client.stream(
                "POST",
                "/api/v1/trips/chat/stream",
                headers=headers,
                json={"message": f"从北京出发，{start_d}去杭州玩2天", "thread_id": thread_id},
            ) as resp_retry:
                assert resp_retry.status_code == 200
                retry_frames = await _collect_frames(iter_sse_frames(resp_retry))
            assert any(
                f["event"] == "hitl_interrupt" and f["data"]["interrupt_type"] == "hitl2"
                for f in retry_frames
            )

            async with client.stream(
                "POST",
                f"/api/v1/trips/{thread_id}/resume/stream",
                headers=headers,
                json={"action": "confirm"},
            ) as resp_done:
                assert resp_done.status_code == 200
                done_frames = await _collect_frames(iter_sse_frames(resp_done))
            assert any(f["event"] == "itinerary_updated" for f in done_frames)
            assert any(f["event"] == "trace_completed" for f in done_frames)

            final_detail = await client.get(f"/api/v1/trips/{thread_id}", headers=headers)
            assert final_detail.status_code == 200
            assert final_detail.json()["status"] == "completed"
