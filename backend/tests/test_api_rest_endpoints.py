from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import aiosqlite
import httpx
import pytest

from trip_agent.api.app import app as default_app
from trip_agent.api.app import create_app
from trip_agent.api.deps import MissingUserIdError, require_user_id
from trip_agent.api.schemas import ResumeStreamRequest
from trip_agent.core import Settings, get_settings
from trip_agent.storage import AppDatabase
from trip_agent.tools import shanghai_today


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


async def _create_completed_trip(
    app,
    user_id: str,
    *,
    message: str | None = None,
) -> str:
    runner = app.state.container.runner
    start_d = (shanghai_today() + dt.timedelta(days=3)).isoformat()
    prompt = message or f"{start_d}去杭州玩2天"
    prepared = await runner.prepare_chat_run(user_id=user_id)
    res = await runner.execute_prepared_chat_run(
        prepared=prepared,
        user_id=user_id,
        message=prompt,
    )
    if res.status == "waiting_hitl":
        if res.interrupt_type == "hitl1":
            res = await runner.resume_hitl(
                user_id=user_id,
                thread_id=prepared.thread_id,
                resume_payload={
                    "action": "confirm",
                    "destination": "杭州",
                    "start_date": start_d,
                    "days": 2,
                },
            )
        if res.status == "waiting_hitl" and res.interrupt_type == "hitl2":
            res = await runner.resume_hitl(
                user_id=user_id,
                thread_id=prepared.thread_id,
                resume_payload={"action": "confirm"},
            )
    assert res.status == "completed"
    return res.thread_id


@pytest.mark.asyncio
async def test_health_requires_no_auth_and_reports_modes_and_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _fail_get_settings():
        raise AssertionError("create_app() must not call get_settings() eagerly")

    monkeypatch.setattr(sys.modules["trip_agent.api.app"], "get_settings", _fail_get_settings)
    lazy_app = create_app()
    assert default_app is not None
    assert lazy_app is not None

    settings = _make_settings(tmp_path)
    app = create_app(settings=settings)
    # 惰性安全：create_app() 在 lifespan 启动前不得创建任何 DB 文件
    assert not (tmp_path / "app.db").exists()
    assert not (tmp_path / "checkpoints.db").exists()

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/v1/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["modes"] == {
            "llm": "mock",
            "amap": "mock",
            "weather": "mock",
            "search": "mock",
        }
        assert set(data["cache_stats"].keys()) == {"map", "weather", "search"}
        for stat in data["cache_stats"].values():
            assert {"hits", "misses", "total", "hit_rate"}.issubset(stat.keys())
        assert data["recovered_stale_runs"] == 0


@pytest.mark.asyncio
async def test_missing_or_blank_user_id_returns_401(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))

    with pytest.raises(MissingUserIdError):
        await require_user_id("bad\x00user")

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            bad_headers_list = [
                {},
                {"X-User-Id": ""},
                {"X-User-Id": "   \t  "},
                {"X-User-Id": "u" * 129},
            ]
            for headers in bad_headers_list:
                for method, path in (
                    ("GET", "/api/v1/trips"),
                    ("GET", "/api/v1/profile/preferences"),
                    ("PUT", "/api/v1/profile/preferences"),
                    ("DELETE", "/api/v1/profile/preferences"),
                    ("GET", "/api/v1/trips/nonexistent"),
                    ("DELETE", "/api/v1/trips/nonexistent"),
                    ("PATCH", "/api/v1/trips/nonexistent/origin"),
                    ("GET", "/api/v1/trips/nonexistent/traces"),
                ):
                    kwargs = {"json": {}} if method in ("PUT", "PATCH") else {}
                    resp = await client.request(method, path, headers=headers, **kwargs)
                    assert resp.status_code == 401
                    body = resp.json()
                    assert body["code"] == "MISSING_USER_ID"
                    assert body["message"]


@pytest.mark.asyncio
async def test_lifespan_recovers_stale_planning_runs_on_startup(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app_db = AppDatabase(settings.resolved_app_db_path)
    await app_db.initialize()
    stale_trip = await app_db.create_trip(
        user_id="user-stale", title="僵死行程", destination="杭州"
    )
    await app_db.acquire_run_lock(stale_trip.thread_id, user_id="user-stale", run_id="stale-1")
    await app_db.append_run_event("stale-1", stale_trip.thread_id, "run_started", {"ok": True})
    async with aiosqlite.connect(settings.resolved_app_db_path) as conn:
        await conn.execute(
            "UPDATE run_events SET created_at = 1.0 WHERE thread_id = ?",
            (stale_trip.thread_id,),
        )
        await conn.commit()

    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        assert (
            await app.state.container.app_db.list_run_events(
                "stale-1", thread_id=stale_trip.thread_id, user_id="user-stale"
            )
            == []
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            health_resp = await client.get("/api/v1/health")
            assert health_resp.status_code == 200
            assert health_resp.json()["recovered_stale_runs"] == 1

            trip_resp = await client.get(
                f"/api/v1/trips/{stale_trip.thread_id}",
                headers={"X-User-Id": "user-stale"},
            )
            assert trip_resp.status_code == 200
            detail = trip_resp.json()
            assert detail["status"] == "failed"
            assert detail["active_run_id"] is None


@pytest.mark.asyncio
async def test_cross_user_access_denied_on_all_trip_rest_routes(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    async with app.router.lifespan_context(app):
        tid = await _create_completed_trip(app, user_id="user-a")
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 列表只返回本人行程
            list_b = await client.get("/api/v1/trips", headers={"X-User-Id": "user-b"})
            assert list_b.status_code == 200
            assert list_b.json()["items"] == []

            list_a = await client.get("/api/v1/trips", headers={"X-User-Id": "user-a"})
            assert list_a.status_code == 200
            assert [item["thread_id"] for item in list_a.json()["items"]] == [tid]

            # 越权访问 user-a 的行程 -> 403 TRIP_ACCESS_DENIED
            for method, path, kwargs in (
                ("GET", f"/api/v1/trips/{tid}", {}),
                ("DELETE", f"/api/v1/trips/{tid}", {}),
                ("PATCH", f"/api/v1/trips/{tid}/origin", {"json": {"origin_city": "上海"}}),
                ("GET", f"/api/v1/trips/{tid}/traces", {}),
            ):
                resp = await client.request(
                    method,
                    path,
                    headers={"X-User-Id": "user-b"},
                    **kwargs,
                )
                assert resp.status_code == 403
                assert resp.json()["code"] == "TRIP_ACCESS_DENIED"

            # 不存在的 thread_id -> 404 TRIP_NOT_FOUND
            for method, path, kwargs in (
                ("GET", "/api/v1/trips/missing-tid", {}),
                ("DELETE", "/api/v1/trips/missing-tid", {}),
                ("PATCH", "/api/v1/trips/missing-tid/origin", {"json": {"origin_city": "上海"}}),
                ("GET", "/api/v1/trips/missing-tid/traces", {}),
            ):
                resp = await client.request(
                    method,
                    path,
                    headers={"X-User-Id": "user-a"},
                    **kwargs,
                )
                assert resp.status_code == 404
                assert resp.json()["code"] == "TRIP_NOT_FOUND"


@pytest.mark.asyncio
async def test_get_trip_detail_restores_pending_hitl_and_itinerary(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    async with app.router.lifespan_context(app):
        runner = app.state.container.runner
        user_id = "user-hitl"
        prepared = await runner.prepare_chat_run(user_id=user_id)
        hitl1_res = await runner.execute_prepared_chat_run(
            prepared=prepared,
            user_id=user_id,
            message="下周想去个地方玩2天",
        )
        assert hitl1_res.status == "waiting_hitl"
        assert hitl1_res.interrupt_type == "hitl1"

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp_wait = await client.get(
                f"/api/v1/trips/{prepared.thread_id}",
                headers={"X-User-Id": user_id},
            )
            assert resp_wait.status_code == 200
            wait_data = resp_wait.json()
            assert wait_data["status"] == "waiting_hitl"
            assert wait_data["pending_interrupt"] is not None
            assert wait_data["pending_interrupt"]["interrupt_type"] == "hitl1"
            assert wait_data["messages"][0]["role"] == "user"

            start_d = (shanghai_today() + dt.timedelta(days=3)).isoformat()
            hitl2_res = await runner.resume_hitl(
                user_id=user_id,
                thread_id=prepared.thread_id,
                resume_payload={
                    "action": "confirm",
                    "destination": "杭州",
                    "start_date": start_d,
                    "days": 2,
                },
            )
            assert hitl2_res.status == "waiting_hitl"
            assert hitl2_res.interrupt_type == "hitl2"

            done_res = await runner.resume_hitl(
                user_id=user_id,
                thread_id=prepared.thread_id,
                resume_payload={"action": "confirm"},
            )
            assert done_res.status == "completed"

            resp_done = await client.get(
                f"/api/v1/trips/{prepared.thread_id}",
                headers={"X-User-Id": user_id},
            )
            assert resp_done.status_code == 200
            done_data = resp_done.json()
            assert done_data["status"] == "completed"
            assert done_data["pending_interrupt"] is None
            assert done_data["itinerary"] is not None
            assert done_data["itinerary"]["request"]["destination"] == "杭州"
            assert len(done_data["itinerary"]["days"]) == 2
            roles = [m["role"] for m in done_data["messages"]]
            assert "user" in roles
            assert "assistant" in roles


@pytest.mark.asyncio
async def test_delete_trip_cascades_app_db_and_checkpointer(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        tid = await _create_completed_trip(app, user_id="user-del")
        container = app.state.container
        assert (
            await container.checkpointer.aget_tuple({"configurable": {"thread_id": tid}})
            is not None
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            del_resp = await client.delete(
                f"/api/v1/trips/{tid}",
                headers={"X-User-Id": "user-del"},
            )
            assert del_resp.status_code == 200
            assert del_resp.json()["deleted"] is True

            get_resp = await client.get(
                f"/api/v1/trips/{tid}",
                headers={"X-User-Id": "user-del"},
            )
            assert get_resp.status_code == 404
            assert get_resp.json()["code"] == "TRIP_NOT_FOUND"

        assert await container.checkpointer.aget_tuple({"configurable": {"thread_id": tid}}) is None

        async with aiosqlite.connect(settings.resolved_app_db_path) as conn:
            async with conn.execute(
                "SELECT COUNT(*) FROM run_events WHERE thread_id = ?", (tid,)
            ) as cur:
                events_cnt = (await cur.fetchone())[0]
            async with conn.execute(
                "SELECT COUNT(*) FROM run_traces WHERE thread_id = ?", (tid,)
            ) as cur:
                traces_cnt = (await cur.fetchone())[0]
        assert events_cnt == 0
        assert traces_cnt == 0


@pytest.mark.asyncio
async def test_patch_origin_updates_logistics_and_persists_preference(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    async with app.router.lifespan_context(app):
        start_d = (shanghai_today() + dt.timedelta(days=3)).isoformat()
        tid = await _create_completed_trip(
            app,
            user_id="user-origin",
            message=f"{start_d}去杭州玩2天",
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            patch_resp = await client.patch(
                f"/api/v1/trips/{tid}/origin",
                headers={"X-User-Id": "user-origin"},
                json={"origin_city": "上海"},
            )
            assert patch_resp.status_code == 200
            patch_data = patch_resp.json()
            assert patch_data["thread_id"] == tid
            assert patch_data["origin_city"] == "上海"
            assert patch_data["logistics"]["origin_city"] == "上海"
            modes = {opt["mode"] for opt in patch_data["logistics"]["intercity_options"]}
            assert {"高铁", "航班"}.issubset(modes)

            detail_resp = await client.get(
                f"/api/v1/trips/{tid}",
                headers={"X-User-Id": "user-origin"},
            )
            assert detail_resp.status_code == 200
            detail_itin = detail_resp.json()["itinerary"]
            assert detail_itin["request"]["origin_city"] == "上海"
            assert detail_itin["logistics"]["origin_city"] == "上海"

            pref_resp = await client.get(
                "/api/v1/profile/preferences",
                headers={"X-User-Id": "user-origin"},
            )
            assert pref_resp.status_code == 200
            assert pref_resp.json()["origin_city"] == "上海"

            # 存在活跃 run 锁时拒绝 PATCH /origin -> 409 RUN_IN_PROGRESS
            await app.state.container.app_db.acquire_run_lock(
                tid, user_id="user-origin", run_id="lock-origin"
            )
            locked_resp = await client.patch(
                f"/api/v1/trips/{tid}/origin",
                headers={"X-User-Id": "user-origin"},
                json={"origin_city": "北京"},
            )
            assert locked_resp.status_code == 409
            assert locked_resp.json()["code"] == "RUN_IN_PROGRESS"


@pytest.mark.asyncio
async def test_preferences_crud_ignores_forged_user_id_and_traces_returns_baselines(
    tmp_path: Path,
) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    async with app.router.lifespan_context(app):
        tid = await _create_completed_trip(app, user_id="attacker")
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            put_resp = await client.put(
                "/api/v1/profile/preferences",
                headers={"X-User-Id": "attacker"},
                json={
                    "user_id": "victim",
                    "pace": "relaxed",
                    "origin_city": "成都",
                    "dietary_restrictions": ["清真"],
                },
            )
            assert put_resp.status_code == 200
            assert put_resp.json()["user_id"] == "attacker"
            assert put_resp.json()["pace"] == "relaxed"

            victim_resp = await client.get(
                "/api/v1/profile/preferences",
                headers={"X-User-Id": "victim"},
            )
            assert victim_resp.status_code == 200
            victim_data = victim_resp.json()
            assert victim_data["user_id"] == "victim"
            assert victim_data["pace"] is None
            assert victim_data["origin_city"] is None
            assert victim_data["dietary_restrictions"] == []

            del_resp = await client.delete(
                "/api/v1/profile/preferences",
                headers={"X-User-Id": "attacker"},
            )
            assert del_resp.status_code == 200

            attacker_after = await client.get(
                "/api/v1/profile/preferences",
                headers={"X-User-Id": "attacker"},
            )
            assert attacker_after.status_code == 200
            assert attacker_after.json()["pace"] is None
            assert attacker_after.json()["origin_city"] is None
            assert attacker_after.json()["dietary_restrictions"] == []

            traces_resp = await client.get(
                f"/api/v1/trips/{tid}/traces",
                headers={"X-User-Id": "attacker"},
            )
            assert traces_resp.status_code == 200
            traces_data = traces_resp.json()
            assert traces_data["thread_id"] == tid
            assert len(traces_data["traces"]) >= 1
            assert traces_data["itinerary_metrics"] is not None
            assert len(traces_data["baseline_comparison"]) >= 1

            resume_req = ResumeStreamRequest(
                action="confirm",
                destination="杭州",
                selected_poi_ids=["p1"],
            )
            assert resume_req.to_resume_payload()["destination"] == "杭州"
            assert resume_req.to_resume_payload()["selected_poi_ids"] == ["p1"]


@pytest.mark.asyncio
async def test_default_app_respects_runtime_cors_origins_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_mod = sys.modules["trip_agent.api.app"]
    orig_get_settings = app_mod.get_settings

    def _fail_get_settings():
        raise AssertionError("create_app() must not call get_settings() eagerly")

    monkeypatch.setattr(app_mod, "get_settings", _fail_get_settings)
    app = create_app()
    assert not (tmp_path / "app.db").exists()

    monkeypatch.setattr(app_mod, "get_settings", orig_get_settings)
    monkeypatch.setenv("CORS_ORIGINS", '["https://trip.example.com"]')
    monkeypatch.setenv("APP_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("CHECKPOINT_DB_PATH", str(tmp_path / "checkpoints.db"))
    monkeypatch.setenv("CACHE_DB_PATH", str(tmp_path / "cache.db"))
    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.setenv("AMAP_MODE", "mock")
    monkeypatch.setenv("WEATHER_MODE", "mock")
    monkeypatch.setenv("SEARCH_MODE", "mock")
    get_settings.cache_clear()

    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                preflight = await client.options(
                    "/api/v1/health",
                    headers={
                        "Origin": "https://trip.example.com",
                        "Access-Control-Request-Method": "GET",
                    },
                )
                assert preflight.status_code == 200
                assert (
                    preflight.headers.get("access-control-allow-origin")
                    == "https://trip.example.com"
                )

                cors_get = await client.get(
                    "/api/v1/health",
                    headers={"Origin": "https://trip.example.com"},
                )
                assert cors_get.status_code == 200
                assert (
                    cors_get.headers.get("access-control-allow-origin")
                    == "https://trip.example.com"
                )

                disallowed = await client.get(
                    "/api/v1/health",
                    headers={"Origin": "https://evil.example.com"},
                )
                assert disallowed.status_code == 200
                assert "access-control-allow-origin" not in disallowed.headers
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_chat_stream_rejects_blank_message_with_422(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            for blank_msg in ("", "   \t\n  "):
                resp = await client.post(
                    "/api/v1/trips/chat/stream",
                    headers={"X-User-Id": "user-blank"},
                    json={"message": blank_msg},
                )
                assert resp.status_code == 422


@pytest.mark.asyncio
async def test_cors_exposes_thread_and_run_headers(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(
                "/api/v1/health",
                headers={"Origin": "http://localhost:5173"},
            )
            assert resp.status_code == 200
            exposed = resp.headers.get("access-control-expose-headers", "")
            exposed_tokens = {h.strip() for h in exposed.split(",") if h.strip()}
            assert {"X-Thread-Id", "X-Run-Id"}.issubset(exposed_tokens)


@pytest.mark.asyncio
async def test_spa_static_hosting_and_api_404_isolation(tmp_path: Path) -> None:
    unconfigured_app = create_app(settings=_make_settings(tmp_path / "no_spa"))
    async with unconfigured_app.router.lifespan_context(unconfigured_app):
        transport = httpx.ASGITransport(app=unconfigured_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/")
            assert resp.status_code == 404
            assert resp.json()["detail"] == "Not Found"

    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True, exist_ok=True)
    (dist_dir / "index.html").write_text(
        "<html><body>TripAgent SPA</body></html>", encoding="utf-8"
    )
    (dist_dir / "assets" / "app.js").write_text("console.log('trip-agent');", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("TOP_SECRET", encoding="utf-8")

    spa_settings = _make_settings(tmp_path / "with_spa").model_copy(
        update={"frontend_dist_dir": str(dist_dir)}
    )
    spa_app = create_app(settings=spa_settings)
    async with spa_app.router.lifespan_context(spa_app):
        transport = httpx.ASGITransport(app=spa_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            root_get = await client.get("/")
            assert root_get.status_code == 200
            assert "TripAgent SPA" in root_get.text

            root_head = await client.head("/")
            assert root_head.status_code == 200

            asset_resp = await client.get("/assets/app.js")
            assert asset_resp.status_code == 200
            assert "console.log('trip-agent');" in asset_resp.text

            fallback_resp = await client.get("/trip/demo-route")
            assert fallback_resp.status_code == 200
            assert "TripAgent SPA" in fallback_resp.text

            missing_api = await client.get("/api/v1/nonexistent")
            assert missing_api.status_code == 404
            assert missing_api.json()["detail"] == "Not Found"

            traversal_resp = await client.get("/../secret.txt")
            assert "TOP_SECRET" not in traversal_resp.text
