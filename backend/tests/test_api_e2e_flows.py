from __future__ import annotations

import asyncio
import datetime as dt
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, TypeVar

import aiosqlite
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
    """包装 Mock LLM，通过 asyncio.Event Gate 阻塞下游节点以便测试运行中删除。"""

    def __init__(
        self,
        inner: Any,
        *,
        gate: asyncio.Event,
        gate_keyword: str,
        entered: asyncio.Event | None = None,
    ) -> None:
        self._inner = inner
        self._gate = gate
        self._gate_keyword = gate_keyword
        self._entered = entered

    @property
    def is_configured(self) -> bool:
        return bool(getattr(self._inner, "is_configured", True))

    async def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> str:
        return await self._inner.complete_text(system_prompt, user_prompt, temperature=temperature)

    async def stream_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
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
            self._gate_keyword in (system_prompt + user_prompt)
            and "入口意图路由器" not in system_prompt
        ):
            if self._entered is not None:
                self._entered.set()
            await self._gate.wait()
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


async def _start_chat_and_collect(
    client: httpx.AsyncClient,
    *,
    headers: dict[str, str],
    message: str,
    thread_id: str | None = None,
) -> tuple[str, str, list[dict[str, Any]]]:
    payload: dict[str, Any] = {"message": message}
    if thread_id is not None:
        payload["thread_id"] = thread_id
    async with client.stream(
        "POST",
        "/api/v1/trips/chat/stream",
        headers=headers,
        json=payload,
    ) as resp:
        assert resp.status_code == 200
        tid = resp.headers["x-thread-id"]
        rid = resp.headers["x-run-id"]
        frames = await _collect_frames(iter_sse_frames(resp))
    return tid, rid, frames


async def _resume_and_collect(
    client: httpx.AsyncClient,
    *,
    headers: dict[str, str],
    thread_id: str,
    body: dict[str, Any],
) -> list[dict[str, Any]]:
    async with client.stream(
        "POST",
        f"/api/v1/trips/{thread_id}/resume/stream",
        headers=headers,
        json=body,
    ) as resp:
        assert resp.status_code == 200
        return await _collect_frames(iter_sse_frames(resp))


@pytest.mark.asyncio
async def test_e2e_entry_b_custom_poi_error_and_recovery_via_http(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    headers = {"X-User-Id": "e2e-entry-b"}
    start_d = (shanghai_today() + dt.timedelta(days=3)).isoformat()

    async with app.router.lifespan_context(app):
        transport = StreamingASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. 入口 B 模糊偏好推荐 -> 触发 HITL #1
            thread_id, _, frames1 = await _start_chat_and_collect(
                client,
                headers=headers,
                message="近期想找个西湖江南山水茶文化的地方玩2天，不吃辣",
            )
            hitl1_frames = [f for f in frames1 if f["event"] == "hitl_interrupt"]
            assert len(hitl1_frames) == 1
            assert hitl1_frames[0]["data"]["interrupt_type"] == "hitl1"
            destinations = hitl1_frames[0]["data"]["payload"]["destinations"]
            assert len(destinations) >= 1
            chosen_city = destinations[0]["city"]
            assert chosen_city == "杭州"

            # 2. HITL #1 选择推荐城市确认 -> 进入并行 Workers 并停在 HITL #2
            frames2 = await _resume_and_collect(
                client,
                headers=headers,
                thread_id=thread_id,
                body={
                    "action": "confirm",
                    "destination": chosen_city,
                    "start_date": start_d,
                    "days": 2,
                },
            )
            hitl2_frames = [f for f in frames2 if f["event"] == "hitl_interrupt"]
            assert len(hitl2_frames) == 1
            assert hitl2_frames[0]["data"]["interrupt_type"] == "hitl2"
            candidate_pois = hitl2_frames[0]["data"]["payload"]["pois"]
            assert len(candidate_pois) >= 3

            # 3. HITL #2 填入虚构自定义景点 -> 校验拦截并重新触发 hitl2（validation_errors 非空）
            frames_bad = await _resume_and_collect(
                client,
                headers=headers,
                thread_id=thread_id,
                body={
                    "action": "confirm",
                    "custom_pois": ["西湖海底水晶宫"],
                },
            )
            bad_hitl2 = [f for f in frames_bad if f["event"] == "hitl_interrupt"]
            assert len(bad_hitl2) == 1
            assert bad_hitl2[0]["data"]["interrupt_type"] == "hitl2"
            errors = bad_hitl2[0]["data"]["payload"]["validation_errors"]
            assert len(errors) >= 1
            assert any("西湖海底水晶宫" in err for err in errors)

            # 4. 改填真实地点 "灵隐寺" 再次 resume -> 成功产出行程且 100% 锚定
            frames_ok = await _resume_and_collect(
                client,
                headers=headers,
                thread_id=thread_id,
                body={
                    "action": "confirm",
                    "selected_poi_ids": [p["poi_id"] for p in candidate_pois[:3]],
                    "custom_pois": ["灵隐寺"],
                },
            )
            itin_frames = [f for f in frames_ok if f["event"] == "itinerary_updated"]
            assert len(itin_frames) == 2
            assert itin_frames[0]["data"].get("is_skeleton") is True
            assert itin_frames[-1]["data"].get("is_skeleton") is False
            assert any(f["event"] == "trace_completed" for f in frames_ok)

            detail_resp = await client.get(f"/api/v1/trips/{thread_id}", headers=headers)
            assert detail_resp.status_code == 200
            detail = detail_resp.json()
            assert detail["status"] == "completed"
            assert detail["pending_interrupt"] is None
            assert detail["itinerary"] is not None
            assert detail["itinerary"]["request"]["destination"] == "杭州"
            assert detail["itinerary"]["metrics"]["itinerary_grounded_rate"] == 1.0
            stop_names = [
                stop["poi"]["name"] for day in detail["itinerary"]["days"] for stop in day["stops"]
            ]
            assert any("灵隐寺" in name for name in stop_names)


@pytest.mark.asyncio
async def test_e2e_partial_replan_freezes_unaffected_days_via_http(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    base_llm = create_llm_client(settings)
    orig_structured = base_llm.complete_structured

    async def _ba_remove_patch_llm(
        system_prompt: str,
        user_prompt: str,
        response_model: type[Any],
        **kwargs: Any,
    ) -> Any:
        if (
            response_model.__name__ == "EditPatch"
            and "雷峰塔" in user_prompt
            and "去掉" in user_prompt
        ):
            from trip_agent.schemas import EditPatch

            return EditPatch(target_days=[2], remove_poi_ids=["雷峰塔"])
        return await orig_structured(system_prompt, user_prompt, response_model, **kwargs)

    base_llm.complete_structured = _ba_remove_patch_llm  # type: ignore[method-assign]
    app = create_app(settings=settings, llm_client=base_llm)
    headers = {"X-User-Id": "e2e-partial-replan"}
    today = shanghai_today()
    # 选取杭州 Mock 天气第 1 天为雨天且非周一的确定性出发日，使第 2 天稳定包含雷峰塔
    offset = 4 if (today + dt.timedelta(days=4)).weekday() != 0 else 10
    start_d = (today + dt.timedelta(days=offset)).isoformat()

    async with app.router.lifespan_context(app):
        transport = StreamingASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. 完成 3 天杭州行程
            thread_id, _, frames1 = await _start_chat_and_collect(
                client,
                headers=headers,
                message=f"从南京出发，{start_d}去杭州玩3天",
            )
            hitl2 = [f for f in frames1 if f["event"] == "hitl_interrupt"]
            assert len(hitl2) == 1 and hitl2[0]["data"]["interrupt_type"] == "hitl2"
            pois = hitl2[0]["data"]["payload"]["pois"]

            frames2 = await _resume_and_collect(
                client,
                headers=headers,
                thread_id=thread_id,
                body={
                    "action": "confirm",
                    "selected_poi_ids": [p["poi_id"] for p in pois],
                },
            )
            orig_itin_frames = [f for f in frames2 if f["event"] == "itinerary_updated"]
            assert len(orig_itin_frames) == 2
            assert orig_itin_frames[0]["data"].get("is_skeleton") is True
            assert orig_itin_frames[-1]["data"].get("is_skeleton") is False
            orig_itinerary = orig_itin_frames[-1]["data"]["itinerary"]
            assert len(orig_itinerary["days"]) == 3
            orig_day1 = orig_itinerary["days"][0]
            orig_day3 = orig_itinerary["days"][2]
            day2_names_before = [stop["poi"]["name"] for stop in orig_itinerary["days"][1]["stops"]]
            assert any("雷峰塔" in name for name in day2_names_before)

            # 2. 发起局部微调："把第 2 天的雷峰塔去掉"
            _, _, edit_frames = await _start_chat_and_collect(
                client,
                headers=headers,
                thread_id=thread_id,
                message="把第 2 天的雷峰塔去掉",
            )
            edit_itin_frames = [f for f in edit_frames if f["event"] == "itinerary_updated"]
            assert len(edit_itin_frames) == 2
            assert edit_itin_frames[0]["data"].get("is_skeleton") is True
            assert edit_itin_frames[-1]["data"].get("is_skeleton") is False
            assert any(f["event"] == "trace_completed" for f in edit_frames)
            new_itinerary = edit_itin_frames[-1]["data"]["itinerary"]
            assert len(new_itinerary["days"]) == 3

            # 第 1 天与第 3 天 DayPlan 站点与时刻 100% 冻结不变
            assert new_itinerary["days"][0] == orig_day1
            assert new_itinerary["days"][2] == orig_day3
            day2_names_after = [stop["poi"]["name"] for stop in new_itinerary["days"][1]["stops"]]
            assert all("雷峰塔" not in name for name in day2_names_after)


@pytest.mark.asyncio
async def test_e2e_restart_trip_same_sse_stream_preserves_parent_thread(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    headers = {"X-User-Id": "e2e-restart"}
    start_d = (shanghai_today() + dt.timedelta(days=4)).isoformat()

    async with app.router.lifespan_context(app):
        transport = StreamingASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. 完成杭州行程 T1
            t1, _, frames1 = await _start_chat_and_collect(
                client,
                headers=headers,
                message=f"从上海出发，{start_d}去杭州玩2天",
            )
            assert any(
                f["event"] == "hitl_interrupt" and f["data"]["interrupt_type"] == "hitl2"
                for f in frames1
            )
            frames2 = await _resume_and_collect(
                client,
                headers=headers,
                thread_id=t1,
                body={"action": "confirm"},
            )
            assert any(f["event"] == "itinerary_updated" for f in frames2)

            # 2. 对 T1 发起 restart_trip："改去成都玩 2 天"
            stream_tid, _, restart_frames = await _start_chat_and_collect(
                client,
                headers=headers,
                thread_id=t1,
                message="改去成都玩 2 天",
            )
            assert stream_tid == t1

            run_started_frames = [f for f in restart_frames if f["event"] == "run_started"]
            assert len(run_started_frames) >= 2
            assert run_started_frames[0]["data"]["thread_id"] == t1
            assert run_started_frames[0]["data"].get("parent_thread_id") is None

            child_started = run_started_frames[1]["data"]
            t2 = child_started["thread_id"]
            assert t2 != t1
            assert child_started["parent_thread_id"] == t1
            assert any(
                f["event"] == "hitl_interrupt" and f["data"]["thread_id"] == t2
                for f in restart_frames
            )
            assert any(
                f["event"] == "trace_completed" and f["data"]["thread_id"] == t2
                for f in restart_frames
            )

            # 3. 验证原线程 T1 完好只读保留，且列表同时列出 T1 与 T2(parent_thread_id=T1)
            t1_detail_resp = await client.get(f"/api/v1/trips/{t1}", headers=headers)
            assert t1_detail_resp.status_code == 200
            t1_detail = t1_detail_resp.json()
            assert t1_detail["status"] == "completed"
            assert t1_detail["itinerary"]["request"]["destination"] == "杭州"

            list_resp = await client.get("/api/v1/trips", headers=headers)
            assert list_resp.status_code == 200
            items_by_id = {item["thread_id"]: item for item in list_resp.json()["items"]}
            assert t1 in items_by_id
            assert t2 in items_by_id
            assert items_by_id[t1]["parent_thread_id"] is None
            assert items_by_id[t2]["parent_thread_id"] == t1


@pytest.mark.asyncio
async def test_e2e_unsupported_region_streams_domestic_alternatives(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    headers = {"X-User-Id": "e2e-foreign"}

    async with app.router.lifespan_context(app):
        transport = StreamingASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            thread_id, _, frames = await _start_chat_and_collect(
                client,
                headers=headers,
                message="我想去东京玩 5 天",
            )

            assert all(f["event"] != "hitl_interrupt" for f in frames)
            token_deltas = [f["data"]["delta"] for f in frames if f["event"] == "token_delta"]
            assert len(token_deltas) >= 1
            assert any(f["event"] == "trace_completed" for f in frames)

            full_text = "".join(token_deltas)
            assert "暂不支持境外目的地" in full_text
            assert "国内" in full_text
            assert any(
                city in full_text for city in ("厦门", "成都", "杭州", "西安", "北京", "上海")
            )

            detail_resp = await client.get(f"/api/v1/trips/{thread_id}", headers=headers)
            assert detail_resp.status_code == 200
            assert detail_resp.json()["status"] == "completed"
            assert detail_resp.json()["pending_interrupt"] is None


@pytest.mark.asyncio
async def test_e2e_delete_while_running_cancels_cleanly_without_ghost_records(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    gate = asyncio.Event()
    entered = asyncio.Event()
    gated_llm = _SlowLLMWrapper(
        create_llm_client(settings),
        gate=gate,
        gate_keyword="杭州",
        entered=entered,
    )
    app = create_app(settings=settings, llm_client=gated_llm)
    headers = {"X-User-Id": "e2e-del-running"}
    start_d = (shanghai_today() + dt.timedelta(days=5)).isoformat()

    async with app.router.lifespan_context(app):
        transport = StreamingASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            async with client.stream(
                "POST",
                "/api/v1/trips/chat/stream",
                headers=headers,
                json={"message": f"从上海出发，{start_d}去杭州玩2天"},
            ) as resp:
                assert resp.status_code == 200
                thread_id = resp.headers["x-thread-id"]
                frame_iter = iter_sse_frames(resp)
                first_frame = await _next_frame(frame_iter)
                assert first_frame["event"] == "run_started"
                await asyncio.wait_for(entered.wait(), timeout=5.0)

                # 在后台 run 处于运行中且已进入下游 LLM 节点并被 gate 阻塞时立即发起 DELETE
                del_resp = await client.delete(f"/api/v1/trips/{thread_id}", headers=headers)
                assert del_resp.status_code == 200
                assert del_resp.json() == {"deleted": True, "thread_id": thread_id}

                gate.set()
                _ = await _collect_frames(frame_iter)

            await app.state.container.run_manager.wait_for_background_tasks(timeout=5.0)
            await asyncio.sleep(0)

            get_resp = await client.get(f"/api/v1/trips/{thread_id}", headers=headers)
            assert get_resp.status_code == 404
            assert get_resp.json()["code"] == "TRIP_NOT_FOUND"

        # 校验 checkpoints.db 与 app.db 三张表均零幽灵记录
        assert (
            await app.state.container.checkpointer.aget_tuple(
                {"configurable": {"thread_id": thread_id}}
            )
            is None
        )

    async with aiosqlite.connect(settings.resolved_app_db_path) as app_conn:
        for table_name in ("trips", "run_events", "run_traces"):
            async with app_conn.execute(
                f"SELECT COUNT(*) FROM {table_name} WHERE thread_id = ?",
                (thread_id,),
            ) as cur:
                count = (await cur.fetchone())[0]
            assert count == 0, f"Ghost records found in {table_name} for {thread_id}"

    async with aiosqlite.connect(settings.resolved_checkpoint_db_path) as ckpt_conn:
        for table_name in ("checkpoints", "writes"):
            async with ckpt_conn.execute(
                f"SELECT COUNT(*) FROM {table_name} WHERE thread_id = ?",
                (thread_id,),
            ) as cur:
                count = (await cur.fetchone())[0]
            assert count == 0, f"Ghost records found in {table_name} for {thread_id}"


def test_main_module_exports_run_server(monkeypatch: pytest.MonkeyPatch) -> None:
    import trip_agent.main as main_mod
    from trip_agent.main import run_server

    assert callable(run_server)

    custom_settings = Settings(
        app_host="0.0.0.0",
        app_port=9123,
        log_level="WARNING",
    )
    captured: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def _fake_uvicorn_run(*args: Any, **kwargs: Any) -> None:
        captured.append((args, kwargs))

    monkeypatch.setattr(main_mod, "get_settings", lambda: custom_settings)
    monkeypatch.setattr(main_mod.uvicorn, "run", _fake_uvicorn_run)

    run_server()

    assert len(captured) == 1
    args, kwargs = captured[0]
    target_app = args[0] if args else kwargs.get("app")
    assert target_app == "trip_agent.api.app:app"
    assert kwargs["host"] == "0.0.0.0"
    assert kwargs["port"] == 9123
    assert kwargs["workers"] == 1
    assert kwargs["log_level"] == "warning"
