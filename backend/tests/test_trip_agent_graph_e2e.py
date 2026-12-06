from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from trip_agent.agent import AGENT_STATE_MODELS, IntentRouteDecision, TripSessionRunner
from trip_agent.agent import graph as agent_graph_mod
from trip_agent.core import Settings
from trip_agent.llm import create_llm_client
from trip_agent.schemas import EditPatch, TripIntent
from trip_agent.storage import AppDatabase, TripAccessDeniedError, open_sqlite_checkpointer
from trip_agent.tools import shanghai_today


@pytest.mark.asyncio
async def test_e2e_entry_a_custom_poi_recovery_zero_dup_llm_and_memory(tmp_path: Path) -> None:
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)
        start_d = (shanghai_today() + dt.timedelta(days=3)).isoformat()

        # 入口 A 显式日期 -> 跳过 HITL #1 直接停在 HITL #2
        events: list[tuple[str, dict[str, Any]]] = []

        async def _sink(evt: str, payload: dict[str, Any]) -> None:
            events.append((evt, payload))

        r1 = await runner.start_or_chat(
            user_id="u1",
            message=f"从南京出发，{start_d}去杭州玩2天，不吃辣",
            event_sink=_sink,
        )
        assert r1.status == "waiting_hitl"
        assert r1.interrupt_type == "hitl2"
        assert r1.interrupt_payload is not None
        assert any(evt == "run_started" for evt, _ in events)
        assert any(evt == "hitl_interrupt" for evt, _ in events)
        assert any(evt == "trace_completed" for evt, _ in events)
        assert r1.trace is not None and r1.trace.llm_calls >= 1
        assert len(r1.trace.spans) >= 5

        # 传入无效自定义景点 -> 拦截回跳 hitl2，不调用规划 LLM
        r_bad = await runner.resume_hitl(
            user_id="u1",
            thread_id=r1.thread_id,
            resume_payload={"action": "confirm", "custom_pois": ["西湖海底水晶宫"]},
        )
        assert r_bad.status == "waiting_hitl"
        assert r_bad.interrupt_type == "hitl2"
        assert r_bad.interrupt_payload is not None
        assert any("西湖海底水晶宫" in e for e in r_bad.interrupt_payload["validation_errors"])
        assert r_bad.trace is not None and r_bad.trace.llm_calls == 0  # 零重复 LLM 调用

        # 修正为真实景点 "灵隐寺" -> 确认生成完整行程并提炼长期偏好
        poi_ids = [p["poi_id"] for p in r1.interrupt_payload["pois"][:3]]
        r_done = await runner.resume_hitl(
            user_id="u1",
            thread_id=r1.thread_id,
            resume_payload={
                "action": "confirm",
                "selected_poi_ids": poi_ids,
                "custom_pois": ["灵隐寺"],
            },
        )
        assert r_done.status == "completed"
        assert r_done.itinerary is not None
        assert r_done.itinerary.metrics.itinerary_grounded_rate == 1.0
        assert r_done.response_text != ""
        assert r_done.trace is not None
        assert r_done.trace.data_sources["map"] == "mock"
        prefs = await app_db.get_user_preferences("u1")
        assert prefs.origin_city == "南京"
        assert "不吃辣" in prefs.dietary_restrictions

        # 校验 run_traces 与 run_events 已持久化到 app_db
        traces = await app_db.list_run_traces(r1.thread_id, user_id="u1")
        assert len(traces) == 3
        persisted_events = await app_db.list_run_events(
            r1.run_id, thread_id=r1.thread_id, user_id="u1"
        )
        assert any(e.event_type == "run_started" for e in persisted_events)
        assert any(e.event_type == "trace_completed" for e in persisted_events)


@pytest.mark.asyncio
async def test_e2e_entry_b_partial_replan_restart_trip_and_cancel_recovery(tmp_path: Path) -> None:
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)

        # 1. 入口 B 停在 HITL #1，对话框发自然语言自动转 revise -> 选杭州 2 天完成规划
        r1 = await runner.start_or_chat(
            user_id="u2", message="近期想找个暖和吃美食的地方玩2天，不吃辣"
        )
        assert r1.status == "waiting_hitl" and r1.interrupt_type == "hitl1"

        r1_rev = await runner.start_or_chat(
            user_id="u2", thread_id=r1.thread_id, message="还是去杭州吧"
        )
        assert r1_rev.status == "waiting_hitl" and r1_rev.interrupt_type == "hitl1"

        start_d = (shanghai_today() + dt.timedelta(days=4)).isoformat()
        r2 = await runner.resume_hitl(
            user_id="u2",
            thread_id=r1.thread_id,
            resume_payload={
                "action": "confirm",
                "destination": "杭州",
                "start_date": start_d,
                "days": 2,
            },
        )
        assert r2.status == "waiting_hitl" and r2.interrupt_type == "hitl2"

        r3 = await runner.resume_hitl(
            user_id="u2",
            thread_id=r1.thread_id,
            resume_payload={"action": "confirm"},
        )
        assert r3.status == "completed" and r3.itinerary is not None
        day1_orig_dump = r3.itinerary.days[0].model_dump()

        # 2. 局部微调第 2 天（含临时口味"火锅"）-> 第 1 天完整 DayPlan 冻结，临时口味不污染偏好
        r_edit = await runner.start_or_chat(
            user_id="u2", thread_id=r1.thread_id, message="第二天改轻松一点，我想吃火锅"
        )
        assert r_edit.status == "completed"
        assert r_edit.itinerary is not None
        assert r_edit.itinerary.days[0].model_dump() == day1_orig_dump
        prefs_u2 = await app_db.get_user_preferences("u2")
        assert "火锅" not in prefs_u2.dietary_restrictions

        # 3. restart_trip 图外子线程接力 -> 原线程杭州方案完好保留，新线程生成 parent_thread_id
        events: list[tuple[str, dict[str, Any]]] = []

        async def _sink(evt: str, payload: dict[str, Any]) -> None:
            events.append((evt, payload))

        r_restart = await runner.start_or_chat(
            user_id="u2",
            thread_id=r1.thread_id,
            message="不去杭州了，换成去成都玩3天",
            event_sink=_sink,
        )
        assert r_restart.thread_id != r1.thread_id
        assert r_restart.parent_thread_id == r1.thread_id
        assert r_restart.status == "waiting_hitl"
        assert any(
            evt == "run_started" and p.get("parent_thread_id") == r1.thread_id for evt, p in events
        )
        old_trip = await app_db.get_trip_for_user(r1.thread_id, user_id="u2")
        assert old_trip.latest_itinerary is not None
        assert old_trip.latest_itinerary.request.destination == "杭州"
        assert old_trip.status == "completed"
        child_ckpt = await ckpt.aget_tuple({"configurable": {"thread_id": r_restart.thread_id}})
        assert child_ckpt is not None
        child_intent = child_ckpt.checkpoint["channel_values"]["intent"]
        assert child_intent.destination == "成都"
        assert child_intent.days == 3
        assert "不吃辣" in child_intent.dietary_restrictions

        # 4. 境外拦截 & 取消恢复后新发消息重走入口
        r_foreign = await runner.start_or_chat(user_id="u2", message="我想去东京玩3天")
        assert r_foreign.status == "completed"
        assert "国内" in r_foreign.response_text

        r_wait = await runner.start_or_chat(user_id="u2", message="下周去北京玩2天")
        assert r_wait.status == "waiting_hitl"
        fake_lock_run = await app_db.acquire_run_lock(
            r_wait.thread_id, user_id="u2", run_id="cancel-r"
        )
        await runner.cancel_run_state(
            user_id="u2", thread_id=r_wait.thread_id, run_id=fake_lock_run
        )
        cancelled_rec = await app_db.get_trip_for_user(r_wait.thread_id, user_id="u2")
        assert cancelled_rec.status == "cancelled" and cancelled_rec.active_run_id is None
        r_after_cancel = await runner.start_or_chat(
            user_id="u2", thread_id=r_wait.thread_id, message=f"{start_d}去成都玩2天"
        )
        assert r_after_cancel.status == "waiting_hitl" and r_after_cancel.interrupt_type == "hitl2"


@pytest.mark.asyncio
async def test_e2e_hitl2_single_worker_revise_memory_isolation_and_background_mode(
    tmp_path: Path,
) -> None:
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    captured_mem_prompts: list[str] = []
    base_llm = create_llm_client(settings)
    orig_structured = base_llm.complete_structured

    async def _spy_structured(
        system_prompt: str,
        user_prompt: str,
        response_model: type[Any],
        **kwargs: Any,
    ) -> Any:
        if response_model.__name__ == "UserPreferences":
            captured_mem_prompts.append(user_prompt)
        return await orig_structured(system_prompt, user_prompt, response_model, **kwargs)

    base_llm.complete_structured = _spy_structured  # type: ignore[method-assign]

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(
            settings=settings,
            app_db=app_db,
            checkpointer=ckpt,
            llm_client=base_llm,
        )
        start_d = (shanghai_today() + dt.timedelta(days=3)).isoformat()

        r1 = await runner.start_or_chat(
            user_id="u3",
            message=f"从上海出发，{start_d}去杭州玩2天，不吃辣",
        )
        assert r1.status == "waiting_hitl" and r1.interrupt_type == "hitl2"
        st1 = await ckpt.aget_tuple({"configurable": {"thread_id": r1.thread_id}})
        assert st1 is not None
        ch1 = st1.checkpoint["channel_values"]
        assert ch1["pool_merge_count"] == 1
        orig_poi_ids = [p["poi_id"] for p in r1.interrupt_payload["pois"]]
        orig_rest_ids = [r.poi_id for r in ch1["restaurant_pool"]]

        # HITL #2 对话自动转 revise（仅刷新酒店 + 临时口味噪声），
        # 验证仅刷新酒店池且不混入 committed_user_messages
        r_rev = await runner.start_or_chat(
            user_id="u3",
            thread_id=r1.thread_id,
            message="酒店换全季，随便吃点川菜",
        )
        assert r_rev.status == "waiting_hitl" and r_rev.interrupt_type == "hitl2"
        assert r_rev.interrupt_payload is not None
        assert [p["poi_id"] for p in r_rev.interrupt_payload["pois"]] == orig_poi_ids
        assert any("全季" in h["name"] for h in r_rev.interrupt_payload["hotels"])
        st_rev = await ckpt.aget_tuple({"configurable": {"thread_id": r1.thread_id}})
        assert st_rev is not None
        ch_rev = st_rev.checkpoint["channel_values"]
        assert ch_rev["pool_merge_count"] == 2
        assert [r.poi_id for r in ch_rev["restaurant_pool"]] == orig_rest_ids

        # run_background_memory=False：trace_completed 时不触发记忆提炼，之后由外部显式调用
        events: list[tuple[str, dict[str, Any]]] = []

        async def _sink(evt: str, payload: dict[str, Any]) -> None:
            events.append((evt, payload))

        r_done = await runner.resume_hitl(
            user_id="u3",
            thread_id=r1.thread_id,
            resume_payload={"action": "confirm"},
            event_sink=_sink,
            run_background_memory=False,
        )
        assert r_done.status == "completed" and r_done.itinerary is not None
        assert any(evt == "trace_completed" for evt, _ in events)
        assert captured_mem_prompts == []
        prefs_before = await app_db.get_user_preferences("u3")
        assert prefs_before.origin_city is None

        # 显式后台记忆提炼：验证仅传入 committed_user_messages，隔离 revise 话术
        await runner.run_memory_extraction(
            user_id="u3",
            itinerary=r_done.itinerary,
            thread_id=r1.thread_id,
        )
        assert len(captured_mem_prompts) == 1
        assert "酒店换全季，随便吃点川菜" not in captured_mem_prompts[0]
        prefs_after = await app_db.get_user_preferences("u3")
        assert prefs_after.origin_city == "上海"
        assert "不吃辣" in prefs_after.dietary_restrictions
        assert "川菜" not in prefs_after.dietary_restrictions

        # 已有行程状态取消后，同线程再发消息应保留检查点并直接路由局部微调
        lock_id = await app_db.acquire_run_lock(
            r1.thread_id, user_id="u3", run_id="cancel-with-itin"
        )
        await runner.cancel_run_state(user_id="u3", thread_id=r1.thread_id, run_id=lock_id)
        r_resume_after_cancel = await runner.start_or_chat(
            user_id="u3",
            thread_id=r1.thread_id,
            message="第2天改轻松一点",
        )
        assert r_resume_after_cancel.status == "completed"
        assert r_resume_after_cancel.itinerary is not None
        assert r_resume_after_cancel.itinerary.request.destination == "杭州"

        # 越权隔离与非法状态调用保护
        with pytest.raises(TripAccessDeniedError):
            await runner.start_or_chat(user_id="intruder", thread_id=r1.thread_id, message="偷看")
        with pytest.raises(TripAccessDeniedError):
            await runner.resume_hitl(
                user_id="intruder", thread_id=r1.thread_id, resume_payload={"action": "confirm"}
            )
        with pytest.raises(ValueError, match="not waiting at an HITL interrupt"):
            await runner.resume_hitl(
                user_id="u3", thread_id=r1.thread_id, resume_payload={"action": "confirm"}
            )
        preserved = await app_db.get_trip_for_user(r1.thread_id, user_id="u3")
        assert preserved.status == "completed" and preserved.active_run_id is None


@pytest.mark.asyncio
async def test_e2e_multiday_partial_replan_freeze_and_replace_hotel_order(tmp_path: Path) -> None:
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    base_llm = create_llm_client(settings)
    orig_structured = base_llm.complete_structured

    async def _hotel_patch_llm(
        system_prompt: str,
        user_prompt: str,
        response_model: type[Any],
        **kwargs: Any,
    ) -> Any:
        if response_model is EditPatch and "全局换酒店" in user_prompt:
            return EditPatch(target_days=[], replace_hotel="杭州君悦酒店")
        return await orig_structured(system_prompt, user_prompt, response_model, **kwargs)

    base_llm.complete_structured = _hotel_patch_llm  # type: ignore[method-assign]

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(
            settings=settings,
            app_db=app_db,
            checkpointer=ckpt,
            llm_client=base_llm,
        )
        start_d = (shanghai_today() + dt.timedelta(days=2)).isoformat()

        r1 = await runner.start_or_chat(
            user_id="u4",
            message=f"{start_d}去杭州玩3天",
        )
        assert r1.status == "waiting_hitl" and r1.interrupt_type == "hitl2"
        r2 = await runner.resume_hitl(
            user_id="u4",
            thread_id=r1.thread_id,
            resume_payload={"action": "confirm"},
        )
        assert r2.status == "completed" and r2.itinerary is not None
        assert len(r2.itinerary.days) == 3
        day1_orig = r2.itinerary.days[0].model_dump()
        day3_orig = r2.itinerary.days[2].model_dump()

        # 3 天行程局部修改第 2 天 -> 第 1 天与第 3 天完整 DayPlan 必须严格冻结
        r_day2 = await runner.start_or_chat(
            user_id="u4",
            thread_id=r1.thread_id,
            message="第2天改轻松一点",
        )
        assert r_day2.status == "completed" and r_day2.itinerary is not None
        assert r_day2.itinerary.days[0].model_dump() == day1_orig
        assert r_day2.itinerary.days[2].model_dump() == day3_orig

        pre_hotel_orders = [[s.poi.poi_id for s in day.stops] for day in r_day2.itinerary.days]

        # 全局 replace_hotel -> 更换住宿锚点且保留全部天数的 stop IDs 与顺序
        r_hotel = await runner.start_or_chat(
            user_id="u4",
            thread_id=r1.thread_id,
            message="全局换酒店为杭州君悦酒店",
        )
        assert r_hotel.status == "completed" and r_hotel.itinerary is not None
        assert r_hotel.itinerary.hotel_anchor is not None
        assert "君悦" in r_hotel.itinerary.hotel_anchor.name
        post_hotel_orders = [[s.poi.poi_id for s in day.stops] for day in r_hotel.itinerary.days]
        assert post_hotel_orders == pre_hotel_orders


@pytest.mark.asyncio
async def test_e2e_background_memory_failure_does_not_overwrite_completed_trace_or_result(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    async def _boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("mem extraction boom")

    monkeypatch.setattr(agent_graph_mod, "extract_and_save_preferences", _boom)

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)
        start_d = (shanghai_today() + dt.timedelta(days=3)).isoformat()

        r1 = await runner.start_or_chat(
            user_id="u_mem_err",
            message=f"{start_d}去杭州玩2天",
        )
        assert r1.status == "waiting_hitl" and r1.interrupt_type == "hitl2"

        r_done = await runner.resume_hitl(
            user_id="u_mem_err",
            thread_id=r1.thread_id,
            resume_payload={"action": "confirm"},
        )
        assert r_done.status == "completed"
        assert r_done.itinerary is not None
        assert r_done.trace is not None

        traces = await app_db.list_run_traces(r1.thread_id, user_id="u_mem_err")
        assert traces[0].run_id == r_done.run_id
        assert traces[0].status == "completed"
        trip = await app_db.get_trip_for_user(r1.thread_id, user_id="u_mem_err")
        assert trip.status == "completed" and trip.active_run_id is None


@pytest.mark.asyncio
async def test_e2e_restart_trip_preserves_structured_seed_intent_fields(tmp_path: Path) -> None:
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    start_d = (shanghai_today() + dt.timedelta(days=3)).isoformat()
    win_start = (shanghai_today() + dt.timedelta(days=5)).isoformat()
    win_end = (shanghai_today() + dt.timedelta(days=8)).isoformat()

    base_llm = create_llm_client(settings)
    orig_structured = base_llm.complete_structured

    async def _structured_route_llm(
        system_prompt: str,
        user_prompt: str,
        response_model: type[Any],
        **kwargs: Any,
    ) -> Any:
        if response_model is IntentRouteDecision:
            if "杭州" in user_prompt and "已有行程目的地" not in user_prompt:
                return IntentRouteDecision(
                    route="new_trip",
                    intent=TripIntent(
                        destination="杭州",
                        days=2,
                        start_date=start_d,
                        travelers="亲子游",
                        traveler_count=3,
                        transport_mode="driving",
                        must_visit=["西湖风景区"],
                        return_hub="杭州东站",
                        return_departure_minute=1080,
                    ),
                )
            if "已有行程目的地:杭州" in user_prompt and "改成玩3天" in user_prompt:
                return IntentRouteDecision(
                    route="restart_trip",
                    intent=TripIntent(destination="杭州", days=3),
                )
            if "已有行程目的地:杭州" in user_prompt and "改去成都" in user_prompt:
                return IntentRouteDecision(
                    route="restart_trip",
                    intent=TripIntent(
                        destination="成都",
                        days=3,
                        date_window_start=win_start,
                        date_window_end=win_end,
                        must_visit=["成都大熊猫繁育研究基地"],
                        return_hub="成都东站",
                        return_departure_minute=1020,
                    ),
                )
        return await orig_structured(system_prompt, user_prompt, response_model, **kwargs)

    base_llm.complete_structured = _structured_route_llm  # type: ignore[method-assign]

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(
            settings=settings,
            app_db=app_db,
            checkpointer=ckpt,
            llm_client=base_llm,
        )

        r1 = await runner.start_or_chat(
            user_id="u_seed",
            message=f"{start_d}去杭州玩2天",
        )
        assert r1.status == "waiting_hitl" and r1.interrupt_type == "hitl2"
        r2 = await runner.resume_hitl(
            user_id="u_seed",
            thread_id=r1.thread_id,
            resume_payload={"action": "confirm"},
        )
        assert r2.status == "completed" and r2.itinerary is not None

        # 1. 同城天数重开 -> 继承 traveler_count/travelers/transport_mode/must_visit/return_hub
        r_same_restart = await runner.start_or_chat(
            user_id="u_seed",
            thread_id=r1.thread_id,
            message="改成玩3天",
        )
        assert r_same_restart.parent_thread_id == r1.thread_id
        same_ckpt = await ckpt.aget_tuple({"configurable": {"thread_id": r_same_restart.thread_id}})
        assert same_ckpt is not None
        same_intent = same_ckpt.checkpoint["channel_values"]["intent"]
        assert same_intent.destination == "杭州"
        assert same_intent.days == 3
        assert same_intent.travelers == "亲子游"
        assert same_intent.traveler_count == 3
        assert same_intent.transport_mode == "driving"
        assert same_intent.must_visit == ["西湖风景区"]
        assert same_intent.return_hub == "杭州东站"
        assert same_intent.return_departure_minute == 1080

        # 2. 跨城重开（携带 date_window / must_visit / return_hub）-> 保留继承字段及新重开结构化字段
        r_cross_restart = await runner.start_or_chat(
            user_id="u_seed",
            thread_id=r1.thread_id,
            message="改去成都玩3天",
        )
        assert r_cross_restart.parent_thread_id == r1.thread_id
        cross_ckpt = await ckpt.aget_tuple(
            {"configurable": {"thread_id": r_cross_restart.thread_id}}
        )
        assert cross_ckpt is not None
        cross_intent = cross_ckpt.checkpoint["channel_values"]["intent"]
        assert cross_intent.destination == "成都"
        assert cross_intent.days == 3
        assert cross_intent.travelers == "亲子游"
        assert cross_intent.traveler_count == 3
        assert cross_intent.transport_mode == "driving"
        assert cross_intent.date_window_start == win_start
        assert cross_intent.date_window_end == win_end
        assert cross_intent.must_visit == ["成都大熊猫繁育研究基地"]
        assert cross_intent.return_hub == "成都东站"
        assert cross_intent.return_departure_minute == 1020


@pytest.mark.asyncio
async def test_e2e_event_sink_failure_on_trace_completed_preserves_completed_trace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    call_order: list[str] = []
    orig_save_trace = app_db.save_run_trace
    orig_release_lock = app_db.release_run_lock

    async def _spy_save_trace(*args: Any, **kwargs: Any) -> Any:
        call_order.append("save_run_trace")
        return await orig_save_trace(*args, **kwargs)

    async def _spy_release_lock(*args: Any, **kwargs: Any) -> Any:
        call_order.append("release_run_lock")
        return await orig_release_lock(*args, **kwargs)

    monkeypatch.setattr(app_db, "save_run_trace", _spy_save_trace)
    monkeypatch.setattr(app_db, "release_run_lock", _spy_release_lock)

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)
        start_d = (shanghai_today() + dt.timedelta(days=3)).isoformat()

        r1 = await runner.start_or_chat(
            user_id="u_sink_err",
            message=f"{start_d}去杭州玩2天",
        )
        assert r1.status == "waiting_hitl" and r1.interrupt_type == "hitl2"
        assert call_order[:2] == ["save_run_trace", "release_run_lock"]

        call_order.clear()

        async def _flaky_sink(evt: str, payload: dict[str, Any]) -> None:
            if evt == "trace_completed":
                raise ConnectionError("SSE client disconnected")

        r_done = await runner.resume_hitl(
            user_id="u_sink_err",
            thread_id=r1.thread_id,
            resume_payload={"action": "confirm"},
            event_sink=_flaky_sink,
        )
        assert call_order[:2] == ["save_run_trace", "release_run_lock"]
        assert r_done.status == "completed"
        assert r_done.itinerary is not None
        assert r_done.trace is not None

        traces = await app_db.list_run_traces(r1.thread_id, user_id="u_sink_err")
        assert traces[0].run_id == r_done.run_id
        assert traces[0].status == "completed"
        persisted_events = await app_db.list_run_events(
            r_done.run_id, thread_id=r1.thread_id, user_id="u_sink_err"
        )
        assert any(e.event_type == "trace_completed" for e in persisted_events)
        trip = await app_db.get_trip_for_user(r1.thread_id, user_id="u_sink_err")
        assert trip.status == "completed" and trip.active_run_id is None


@pytest.mark.asyncio
async def test_e2e_restart_trip_child_failure_preserves_parent_completed_trace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)
        start_d = (shanghai_today() + dt.timedelta(days=3)).isoformat()

        r1 = await runner.start_or_chat(user_id="u_child_fail", message=f"{start_d}去杭州玩2天")
        assert r1.status == "waiting_hitl" and r1.interrupt_type == "hitl2"
        r2 = await runner.resume_hitl(
            user_id="u_child_fail",
            thread_id=r1.thread_id,
            resume_payload={"action": "confirm"},
        )
        assert r2.status == "completed" and r2.itinerary is not None

        orig_create_trip = app_db.create_trip

        async def _boom_child_create_trip(*args: Any, **kwargs: Any) -> Any:
            if kwargs.get("parent_thread_id") == r1.thread_id:
                raise RuntimeError("child trip creation failed")
            return await orig_create_trip(*args, **kwargs)

        monkeypatch.setattr(app_db, "create_trip", _boom_child_create_trip)

        with pytest.raises(RuntimeError, match="child trip creation failed"):
            await runner.start_or_chat(
                user_id="u_child_fail",
                thread_id=r1.thread_id,
                message="不去杭州了，换成去成都玩3天",
            )

        parent_traces = await app_db.list_run_traces(r1.thread_id, user_id="u_child_fail")
        assert len(parent_traces) == 3
        assert parent_traces[0].status == "completed"
        assert parent_traces[1].status == "completed"
        assert all(t.status != "failed" for t in parent_traces)
        parent_trip = await app_db.get_trip_for_user(r1.thread_id, user_id="u_child_fail")
        assert parent_trip.status == "completed"
        assert parent_trip.active_run_id is None
        assert parent_trip.latest_itinerary is not None
        assert parent_trip.latest_itinerary.request.destination == "杭州"


@pytest.mark.asyncio
async def test_e2e_failed_partial_checkpoint_cleared_on_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        llm_mode="mock",
        amap_mode="mock",
        weather_mode="mock",
        search_mode="mock",
        cache_db_path=str(tmp_path / "cache.db"),
    )
    app_db = AppDatabase(tmp_path / "app.db")
    await app_db.initialize()

    async with open_sqlite_checkpointer(
        tmp_path / "checkpoints.db", extra_models=AGENT_STATE_MODELS
    ) as ckpt:
        runner = TripSessionRunner(settings=settings, app_db=app_db, checkpointer=ckpt)
        trip = await app_db.create_trip(
            user_id="u_fail_retry", title="失败重试", destination="杭州"
        )

        # 写入一个没有 current_itinerary 的部分 checkpoint，并把 trip 状态置为 failed
        start_d = (shanghai_today() + dt.timedelta(days=3)).isoformat()
        await runner.start_or_chat(
            user_id="u_fail_retry",
            thread_id=trip.thread_id,
            message=f"{start_d}去杭州玩2天",
        )
        lock_id = await app_db.acquire_run_lock(
            trip.thread_id, user_id="u_fail_retry", run_id="force-fail"
        )
        await app_db.release_run_lock(
            thread_id=trip.thread_id, run_id=lock_id, final_status="failed"
        )

        adelete_calls: list[str] = []
        orig_adelete = ckpt.adelete_thread

        async def _spy_adelete(tid: str) -> None:
            adelete_calls.append(tid)
            await orig_adelete(tid)

        monkeypatch.setattr(ckpt, "adelete_thread", _spy_adelete)

        r_retry = await runner.start_or_chat(
            user_id="u_fail_retry",
            thread_id=trip.thread_id,
            message=f"{start_d}去成都玩2天",
        )
        assert adelete_calls == [trip.thread_id]
        assert r_retry.status == "waiting_hitl" and r_retry.interrupt_type == "hitl2"
        st = await ckpt.aget_tuple({"configurable": {"thread_id": trip.thread_id}})
        assert st is not None
        assert st.checkpoint["channel_values"]["trip_request"].destination == "成都"
