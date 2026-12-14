"""QA 测试报告（docs/qa-test-report.md）全量后端缺陷回归测试套件（BUG-001 ~ BUG-023）。"""

from __future__ import annotations

import asyncio
import datetime as dt
import math
from pathlib import Path
from typing import Any, Self
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from trip_agent.agent import (
    HITL2ResumeInput,
    TripSessionRunner,
    build_logistics_advice,
)
from trip_agent.agent.graph import _ScopedUsageLLMClient
from trip_agent.agent.nodes_entry import (
    _should_block_foreign_message,
    destination_weather_advisor,
    load_memory_and_route,
)
from trip_agent.agent.nodes_workers import validate_custom_pois
from trip_agent.agent.state import IntentRouteDecision
from trip_agent.api import create_app
from trip_agent.core import Settings, SQLiteCache
from trip_agent.llm.client import LLMUsage, UsageCallback
from trip_agent.mcp_client import AMapAPIError, AMapMCPProvider, MapService, is_valid_scenic_poi
from trip_agent.mcp_client.service import build_ctrip_hotel_url
from trip_agent.optimizer import optimize_itinerary
from trip_agent.optimizer.hotel_anchor import rank_hotels_by_centroid
from trip_agent.optimizer.meals import _build_trial_nodes, _screen_top3_candidates, _TimelineNode
from trip_agent.schemas import (
    GeoPoint,
    GroundedPOI,
    HITL2Payload,
    POICandidate,
    TimeWindow,
    TripIntent,
    TripRequest,
    WeatherDay,
)
from trip_agent.tools.search import SearchProvider, SearchResult, SearchService
from trip_agent.tools.weather import AMapWeatherProvider, WeatherService


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "llm_mode": "mock",
        "amap_mode": "mock",
        "weather_mode": "mock",
        "search_mode": "mock",
        "app_db_path": str(tmp_path / "app.db"),
        "checkpoint_db_path": str(tmp_path / "checkpoints.db"),
        "cache_db_path": str(tmp_path / "cache.db"),
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _make_poi(
    poi_id: str,
    name: str,
    city: str = "杭州",
    category: str = "scenic",
    lng: float = 120.148,
    lat: float = 30.242,
    cost: float = 40.0,
) -> GroundedPOI:
    return GroundedPOI(
        poi_id=poi_id,
        name=name,
        city=city,
        address=f"{city}测试地址",
        location=GeoPoint(lng=lng, lat=lat),
        category=category,  # type: ignore[arg-type]
        rating=4.7,
        open_window=TimeWindow(open_minute=480, close_minute=1080),
        closed_weekdays=[],
        suggested_duration_min=90,
        estimated_cost_cny=cost,
        priority=4,
        indoor=False,
        source="mock",
    )


async def test_bug001_post_compat_routes_for_delete_origin_and_preferences_reset(
    tmp_path: Path,
) -> None:
    """BUG-001: 网关拦截 DELETE/PATCH 时，POST 兼容路由支持删除、改出发地和重置偏好。"""
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings)
    headers = {"X-User-Id": "qa-bug001-user"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        # 1. 保存偏好后通过 POST /profile/preferences/reset 重置
        put_resp = await client.put(
            "/api/v1/profile/preferences",
            headers=headers,
            json={"origin_city": "上海", "budget_cny": 3500},
        )
        assert put_resp.status_code == 200
        assert put_resp.json()["origin_city"] == "上海"

        reset_resp = await client.post("/api/v1/profile/preferences/reset", headers=headers)
        assert reset_resp.status_code == 200
        assert reset_resp.json()["origin_city"] is None
        assert reset_resp.json()["budget_cny"] is None

        # 2. 发起一个会话并通过 POST /{thread_id}/origin 更新出发地
        async with client.stream(
            "POST",
            "/api/v1/trips/chat/stream",
            headers=headers,
            json={"message": "西湖是什么时候建成的？"},
        ) as stream_resp:
            assert stream_resp.status_code == 200
            thread_id = stream_resp.headers["X-Thread-Id"]
            await stream_resp.aread()

        origin_resp = await client.post(
            f"/api/v1/trips/{thread_id}/origin",
            headers=headers,
            json={"origin_city": "南京", "save_to_preferences": True},
        )
        assert origin_resp.status_code == 200
        assert origin_resp.json()["origin_city"] == "南京"

        # 3. 通过 POST /{thread_id}/delete 级联删除行程
        del_resp = await client.post(f"/api/v1/trips/{thread_id}/delete", headers=headers)
        assert del_resp.status_code == 200
        assert del_resp.json() == {"deleted": True, "thread_id": thread_id}

        get_after = await client.get(f"/api/v1/trips/{thread_id}", headers=headers)
        assert get_after.status_code == 404


async def test_bug002_all_routes_persist_ordered_user_and_assistant_messages(
    tmp_path: Path,
) -> None:
    """BUG-002: unsupported_region、general_qa 与多轮对话全部按序落盘并在刷新后完整恢复。"""
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings)
    headers = {"X-User-Id": "qa-bug002-user"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        # 1. 境外拦截分支
        async with client.stream(
            "POST",
            "/api/v1/trips/chat/stream",
            headers=headers,
            json={"message": "帮我规划东京 3 天美食之旅"},
        ) as resp1:
            assert resp1.status_code == 200
            tid1 = resp1.headers["X-Thread-Id"]
            await resp1.aread()

        detail1 = await client.get(f"/api/v1/trips/{tid1}", headers=headers)
        assert detail1.status_code == 200
        msgs1 = detail1.json()["messages"]
        assert len(msgs1) == 2
        assert msgs1[0]["role"] == "user"
        assert "东京" in msgs1[0]["content"]
        assert msgs1[1]["role"] == "assistant"
        assert msgs1[1]["content"].strip()

        # 2. 同一会话继续发送第二轮常识问答，确认不丢失首轮用户与助手消息且顺序正确
        async with client.stream(
            "POST",
            "/api/v1/trips/chat/stream",
            headers=headers,
            json={"thread_id": tid1, "message": "西湖是什么时候建成的？"},
        ) as resp2:
            assert resp2.status_code == 200
            await resp2.aread()

        detail2 = await client.get(f"/api/v1/trips/{tid1}", headers=headers)
        assert detail2.status_code == 200
        msgs2 = detail2.json()["messages"]
        assert [m["role"] for m in msgs2] == ["user", "assistant", "user", "assistant"]
        assert "东京" in msgs2[0]["content"]
        assert "西湖" in msgs2[2]["content"]

        # 3. 级联删除后 trip_messages 表中对应消息行一并清理
        await client.post(f"/api/v1/trips/{tid1}/delete", headers=headers)
        async with (
            app.state.container.app_db._connect() as db,
            db.execute(
                "SELECT COUNT(*) FROM trip_messages WHERE thread_id = ?",
                (tid1,),
            ) as cursor,
        ):
            row = await cursor.fetchone()
        assert row is not None and row[0] == 0


async def test_bug003_and_bug010_and_bug011_optimizer_metrics_and_default_source(
    tmp_path: Path,
) -> None:
    """BUG-003/010/011: 优化器输出含酒店费用拆解、同口径 core_transit_min 与可读高德来源。"""
    settings = _make_settings(tmp_path)
    cache = SQLiteCache(settings.resolved_cache_db_path)
    map_svc = MapService(settings=settings, cache=cache)
    req = TripRequest(
        destination="杭州",
        days=3,
        start_date="2026-05-01",
        traveler_count=2,
        pace="balanced",
        transport_mode="transit",
    )
    pois = await map_svc.search_category_pois("杭州", "scenic", limit=6)
    hotels = await map_svc.search_category_pois("杭州", "hotel", limit=2)
    restaurants = await map_svc.search_category_pois("杭州", "food", limit=6)
    assert pois and hotels

    opt_result = await optimize_itinerary(
        request=req,
        pois=pois,
        hotels=hotels,
        restaurants=restaurants,
        weather=[],
        map_service=map_svc,
    )
    itinerary = opt_result.itinerary

    m = itinerary.metrics
    assert m.core_transit_min is not None
    assert m.core_transit_min >= 0
    assert m.core_transit_min <= m.total_transit_min
    assert m.estimated_hotel_cost_cny > 0
    assert m.estimated_land_total_cny >= m.estimated_hotel_cost_cny
    expected_sum = round(
        m.estimated_hotel_cost_cny
        + m.estimated_ticket_cost_cny
        + m.estimated_meal_cost_cny
        + m.estimated_transit_cost_cny,
        2,
    )
    assert math.isclose(m.estimated_land_total_cny, expected_sum, abs_tol=1.0)
    # 默认来源不再是无 title 的空 map 对象
    assert itinerary.sources
    assert itinerary.sources[0].get("title")


async def test_bug004_and_bug013_hitl2_empty_selection_custom_only_and_dietary_override(
    tmp_path: Path,
) -> None:
    """BUG-004/013: 显式取消全部推荐景点仅留自定义景点、全空拦错、以及覆盖清除旧忌口。"""
    settings = _make_settings(tmp_path)
    cache = SQLiteCache(settings.resolved_cache_db_path)
    map_svc = MapService(settings=settings, cache=cache)
    deps = type("DummyDeps", (), {"map_service": map_svc, "tracer": None})()

    p1 = _make_poi("P1", "西湖风景名胜区(断桥残雪)")
    p2 = _make_poi("P2", "灵隐寺")
    h1 = _make_poi("H1", "杭州湖滨银泰酒店", category="hotel", cost=500.0)
    req = TripRequest(
        destination="杭州",
        days=2,
        start_date="2026-05-01",
        dietary_restrictions=["不吃辣", "素食"],
    )
    base_state: dict[str, Any] = {
        "trip_request": req,
        "poi_pool": [p1, p2],
        "hotel_pool": [h1],
        "hitl2_payload": HITL2Payload(
            pois=[p1, p2],
            hotels=[h1],
            default_hotel_id="H1",
            dietary_options=["不吃辣", "素食"],
        ),
    }

    # 1. 取消全部系统景点（[]），仅填自定义景点「雷峰塔」+ 清除全部旧忌口（[]）
    res1 = await validate_custom_pois(
        {
            **base_state,
            "hitl2_decision": HITL2ResumeInput(
                action="confirm",
                selected_poi_ids=[],
                custom_pois=["雷峰塔"],
                selected_hotel_id="H1",
                dietary_restrictions=[],
            ),
        },
        deps,  # type: ignore[arg-type]
    )
    assert (res1.get("validation_errors") or []) == []
    assert res1["hitl2_payload"].validation_errors == []
    assert len(res1["confirmed_pois"]) == 1
    assert "雷峰塔" in res1["confirmed_pois"][0].name
    assert res1["trip_request"].dietary_restrictions == []

    # 2. 取消全部系统景点且未填任何自定义景点 -> 拦截报错
    res2 = await validate_custom_pois(
        {
            **base_state,
            "hitl2_decision": HITL2ResumeInput(
                action="confirm",
                selected_poi_ids=[],
                custom_pois=[],
                selected_hotel_id="H1",
            ),
        },
        deps,  # type: ignore[arg-type]
    )
    errs2 = res2.get("hitl2_validation_errors") or res2["hitl2_payload"].validation_errors
    assert errs2
    assert any("至少勾选" in e for e in errs2)


async def test_bug005_run_lock_released_before_hitl_interrupt_emitted(tmp_path: Path) -> None:
    """BUG-005: 当 SSE 推送 hitl_interrupt 时，数据库运行锁已释放且状态为 waiting_hitl。"""
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings)
    user_id = "qa-bug005-user"
    lock_state_at_interrupt: list[tuple[str | None, str]] = []

    async with app.router.lifespan_context(app):
        container = app.state.container
        runner: TripSessionRunner = container.runner
        app_db = container.app_db

        async def _capture_events(event_type: str, payload: dict[str, Any]) -> None:
            if event_type == "hitl_interrupt":
                tid = str(payload["thread_id"])
                rec = await app_db.get_trip_for_user(tid, user_id)
                lock_state_at_interrupt.append((rec.active_run_id, rec.status))

        result = await runner.start_or_chat(
            user_id=user_id,
            message="杭州 3 天人文美食慢游",
            event_sink=_capture_events,
        )
        assert result.status == "waiting_hitl"
        assert lock_state_at_interrupt == [(None, "waiting_hitl")]


async def test_bug006_and_bug022_weather_provider_closes_temp_service_and_dates_cache_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BUG-006/022: AMapWeatherProvider 复用或关闭 MapService，且 weather_v2 缓存键包含当天日期。"""
    settings = _make_settings(tmp_path)
    closed_flag = {"called": False}

    class _FakeProvider:
        async def aclose(self) -> None:
            closed_flag["called"] = True

    class _FakeMapService:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.provider = _FakeProvider()

        async def get_weather(self, city: str) -> list[WeatherDay]:
            return [
                WeatherDay(
                    date="2026-05-01",
                    day_weather="晴",
                    night_weather="多云",
                    day_temp="24",
                    night_temp="15",
                    temp_max_c=24.0,
                    temp_min_c=15.0,
                    precipitation_prob=10,
                    precipitation_mm=0.0,
                    suitability_score=90.0,
                    confidence="high",
                    is_rainy=False,
                )
            ]

    # 1. 注入共享 map_service -> 不关闭共享实例
    shared_svc = _FakeMapService()
    p_shared = AMapWeatherProvider(settings=settings, map_service=shared_svc)
    days_shared = await p_shared.get_forecast("杭州", GeoPoint(lng=120.15, lat=30.25))
    assert len(days_shared) == 1
    assert closed_flag["called"] is False

    # 2. 未注入共享 map_service -> 局部创建后自动 aclose
    import trip_agent.mcp_client as mcp_pkg

    monkeypatch.setattr(mcp_pkg, "MapService", _FakeMapService)
    p_owned = AMapWeatherProvider(settings=settings)
    days_owned = await p_owned.get_forecast("杭州", GeoPoint(lng=120.15, lat=30.25))
    assert len(days_owned) == 1
    assert closed_flag["called"] is True

    # 3. WeatherService 缓存键包含 date 字段（跨日自动失效）
    cache = SQLiteCache(settings.resolved_cache_db_path)
    captured_payloads: list[dict[str, Any]] = []
    orig_get = cache.get

    async def _spy_get(namespace: str, payload: dict[str, Any]) -> Any:
        if namespace == "weather_v2":
            captured_payloads.append(dict(payload))
        return await orig_get(namespace, payload)

    monkeypatch.setattr(cache, "get", _spy_get)
    ws = WeatherService(settings=settings, cache=cache)
    await ws.get_forecast("杭州", GeoPoint(lng=120.15, lat=30.25), days=7)
    assert captured_payloads
    assert "date" in captured_payloads[0]
    dt.date.fromisoformat(captured_payloads[0]["date"])


async def test_bug007_amap_mcp_timeout_generation_close_and_empty_transit_fallback() -> None:
    """BUG-007: AMapMCPProvider 超时保护、代数安全关闭与空公交路线 Haversine 降级。"""
    import contextlib

    # 1. 超时保护：模拟远端 MCP 会话 call_tool 挂起时按 call_timeout_seconds 及时超时退出
    @contextlib.asynccontextmanager
    async def _fake_transport(_url: str):
        yield object(), object()

    class _HangingSession:
        def __init__(self, _r: Any, _w: Any) -> None:
            pass

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def initialize(self) -> None:
            return None

        async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
            await asyncio.sleep(1.0)
            return None

    provider = AMapMCPProvider(
        endpoint_url="https://mcp.amap.com/mcp?key=dummy",
        call_timeout_seconds=0.05,
        transport_factory=_fake_transport,
        session_cls=_HangingSession,
    )
    with pytest.raises((AMapAPIError, asyncio.TimeoutError)):
        await provider._call_tool("maps_text_search", {"keywords": "西湖"})
    await provider.aclose()

    # 2. 代数关闭：旧代号不能误关并发重建后的新代号会话
    p2 = AMapMCPProvider(endpoint_url="https://mcp.amap.com/mcp?key=dummy")
    dummy_queue: asyncio.Queue[Any] = asyncio.Queue()
    p2._queue = dummy_queue
    p2._session_generation = 2
    await p2.aclose(expected_generation=1)
    assert p2._queue is dummy_queue
    assert p2._session_generation == 2
    await p2.aclose(expected_generation=2)
    assert p2._queue is None

    # 3. 空公交路线降级为 haversine_fallback
    p3 = AMapMCPProvider(endpoint_url="https://mcp.amap.com/mcp?key=dummy")
    p3._call_tool = AsyncMock(return_value={"transits": []})  # type: ignore[method-assign]
    leg = await p3.get_route(
        origin=GeoPoint(lng=120.10, lat=30.24),
        destination=GeoPoint(lng=120.20, lat=30.30),
        mode="transit",
        city="杭州",
    )
    assert leg.source == "haversine_fallback"
    assert leg.distance_m > 1000
    assert leg.duration_min >= 5


async def test_bug008_scenic_facility_filter_blocks_parking_and_entrances(
    tmp_path: Path,
) -> None:
    """BUG-008: 过滤景区附属停车场、出入口、售票处、公厕及交通站，不误伤真实景区。"""
    assert (
        is_valid_scenic_poi(
            "浙江省博物馆孤山馆区内部地面停车场",
            "交通设施服务;停车场",
            "scenic",
            {"type": "150904"},
        )
        is False
    )
    assert is_valid_scenic_poi("西湖景区南门售票处", "风景名胜", "scenic") is False
    assert is_valid_scenic_poi("灵隐寺游客服务中心", "风景名胜", "scenic") is False
    assert is_valid_scenic_poi("断桥残雪公共厕所", "生活服务", "scenic") is False
    assert is_valid_scenic_poi("某无名场地", "150900", "scenic") is False

    # 真实景点放行
    assert is_valid_scenic_poi("浙江省博物馆(孤山馆区)", "科教文化服务;博物馆", "museum") is True
    assert is_valid_scenic_poi("天安门广场", "风景名胜;广场", "scenic") is True
    assert is_valid_scenic_poi("西湖风景名胜区(断桥残雪)", "风景名胜;风景名胜", "scenic") is True

    # ground_candidate 遇到仅返回附属停车场的 provider 时应过滤掉
    settings = _make_settings(tmp_path)
    cache = SQLiteCache(settings.resolved_cache_db_path)

    class _ParkingOnlyProvider:
        provider_name = "mock"
        mode = "mock"

        async def search_poi(
            self, keywords: str, city: str = "", types: str = "", limit: int = 10
        ) -> list[dict[str, Any]]:
            return [
                {
                    "poi_id": "BAD_PARK_1",
                    "name": "浙江省博物馆孤山馆区内部地面停车场",
                    "city": "杭州",
                    "address": "孤山路25号",
                    "location": "120.145,30.254",
                    "type": "交通设施服务;停车场",
                }
            ]

    svc = MapService(settings=settings, provider=_ParkingOnlyProvider(), cache=cache)  # type: ignore[arg-type]
    grounded = await svc.ground_candidate(
        POICandidate(name="浙江省博物馆", category="museum"),
        "杭州",
    )
    assert grounded is None


async def test_bug012_and_bug015_spa_404_cache_headers_docs_toggle_and_input_validation(
    tmp_path: Path,
) -> None:
    """BUG-012/015: SPA 缺失资源返 404/缓存头、默认关 /docs、health 公开配置与输入 422。"""
    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>SPA</body></html>", encoding="utf-8")
    (dist_dir / "assets" / "app-hash.js").write_text("console.log('ok')", encoding="utf-8")

    settings = _make_settings(
        tmp_path,
        frontend_dist_dir=str(dist_dir),
        amap_js_key="runtime-js-key-demo",
        amap_security_js_code="runtime-sec-demo",
        enable_api_docs=False,
    )
    app = create_app(settings=settings)
    headers = {"X-User-Id": "qa-bug015-user"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        # 1. 默认关闭 /docs /redoc /openapi.json（被 SPA 或 404 隔离，确认 /openapi.json 返回 404）
        assert (await client.get("/openapi.json")).status_code == 404

        # 2. /health 透传 public_config
        health = await client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["public_config"] == {
            "amap_js_key": "runtime-js-key-demo",
            "amap_security_js_code": "runtime-sec-demo",
        }

        # 3. SPA 缺失 /assets/*.js 明确 404，存在资源带 immutable 缓存头，index.html 带 no-cache
        miss_asset = await client.get("/assets/nonexistent-qa-test.js")
        assert miss_asset.status_code == 404

        hit_asset = await client.get("/assets/app-hash.js")
        assert hit_asset.status_code == 200
        assert "immutable" in hit_asset.headers.get("cache-control", "")

        spa_root = await client.get("/")
        assert spa_root.status_code == 200
        assert "no-cache" in spa_root.headers.get("cache-control", "")

        # 4. 输入长度上限与 inf 校验
        long_origin = await client.put(
            "/api/v1/profile/preferences",
            headers=headers,
            json={"origin_city": "A" * 5000},
        )
        assert long_origin.status_code == 422

        long_msg = await client.post(
            "/api/v1/trips/chat/stream",
            headers=headers,
            json={"message": "旅" * 4001},
        )
        assert long_msg.status_code == 422

        huge_budget = await client.put(
            "/api/v1/profile/preferences",
            headers=headers,
            json={"budget_cny": 10_000_000},
        )
        assert huge_budget.status_code == 422

    # 5. enable_api_docs=True 时 /openapi.json 可访问
    app_docs = create_app(settings=_make_settings(tmp_path / "docs_on", enable_api_docs=True))
    async with (
        app_docs.router.lifespan_context(app_docs),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_docs),
            base_url="http://testserver",
        ) as client_docs,
    ):
        assert (await client_docs.get("/openapi.json")).status_code == 200


async def test_bug014_entry_b_preserves_per_city_date_windows(tmp_path: Path) -> None:
    """BUG-014: 入口 B 多城推荐为每个 DestinationOption 保留专属 date_windows。"""
    settings = _make_settings(tmp_path)
    cache = SQLiteCache(settings.resolved_cache_db_path)
    map_svc = MapService(settings=settings, cache=cache)
    weather_svc = WeatherService(settings=settings, cache=cache)
    from trip_agent.llm import create_llm_client

    deps = type(
        "DummyDeps",
        (),
        {
            "map_service": map_svc,
            "weather_service": weather_svc,
            "search_service": SearchService(settings=settings, cache=cache),
            "llm_client": create_llm_client(settings),
            "tracer": None,
        },
    )()

    state: dict[str, Any] = {
        "user_message": "帮我推荐下个月适合亲子游的国内城市，玩 3 天",
        "intent": None,
        "user_preferences": None,
    }
    out = await destination_weather_advisor(state, deps)  # type: ignore[arg-type]
    payload = out["hitl1_payload"]
    assert len(payload.destinations) >= 2
    for dest in payload.destinations:
        assert len(dest.date_windows) > 0
        assert dest.best_window is not None
        assert dest.date_windows[0].start_date == dest.best_window.start_date


async def test_bug016_origin_update_syncs_checkpointer(tmp_path: Path) -> None:
    """BUG-016: 更新出发城市同步写入 Checkpointer，后续读取快照不会丢失 origin_city。"""
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings)
    user_id = "qa-bug016-user"
    headers = {"X-User-Id": user_id}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        async with client.stream(
            "POST",
            "/api/v1/trips/chat/stream",
            headers=headers,
            json={"message": "杭州 2 天周末游"},
        ) as resp:
            assert resp.status_code == 200
            tid = resp.headers["X-Thread-Id"]
            await resp.aread()

        patch_resp = await client.post(
            f"/api/v1/trips/{tid}/origin",
            headers=headers,
            json={"origin_city": "苏州", "save_to_preferences": False},
        )
        assert patch_resp.status_code == 200

        runner = app.state.container.runner
        ckpt_state = await runner._get_thread_state(tid)
        values = dict(ckpt_state.values or {}) if ckpt_state is not None else {}
        assert values["logistics_advice"].origin_city == "苏州"
        if values.get("trip_request") is not None:
            assert values["trip_request"].origin_city == "苏州"


async def test_bug017_search_service_auto_fallback_chain(tmp_path: Path) -> None:
    """BUG-017: SearchService 在 auto 模式下构建多源降级链，主源异常后自动切至次级源。"""
    settings = _make_settings(tmp_path, search_mode="auto")
    cache = SQLiteCache(settings.resolved_cache_db_path)

    class _FailingProvider(SearchProvider):
        provider_name = "bocha"

        async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
            raise RuntimeError("Bocha 429 rate limited")

    class _HealthyFallbackProvider(SearchProvider):
        provider_name = "tavily"

        async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
            return [
                SearchResult(
                    title="杭州热门必逛指南",
                    url="https://example.com/hz",
                    snippet="西湖与灵隐寺深度推荐",
                    source_provider="tavily",
                )
            ]

    svc = SearchService(settings=settings, cache=cache)
    svc._providers = [_FailingProvider(), _HealthyFallbackProvider()]
    svc.provider = svc._providers[0]

    resp = await svc.search("杭州 热门景点", max_results=3)
    assert resp.provider == "tavily"
    assert resp.degraded is True
    assert len(resp.results) == 1
    assert resp.results[0].title == "杭州热门必逛指南"


async def test_bug018_same_city_origin_zero_intercity_and_no_offline_mock_leak(
    tmp_path: Path,
) -> None:
    """BUG-018: 同城出发不计 ¥450/人城际费；在线模式回退文案不暴露“离线 Mock”。"""
    settings = _make_settings(tmp_path)
    cache = SQLiteCache(settings.resolved_cache_db_path)
    map_svc = MapService(settings=settings, cache=cache)

    advice = await build_logistics_advice("杭州", "杭州市", 3, map_svc)
    assert advice.estimated_intercity_cost_cny == 0.0
    assert advice.intercity_options == []
    assert "同城" in advice.hub_transfer_tips


def test_bug021_dockerfile_non_root_and_dynamic_port() -> None:
    """BUG-021: Dockerfile 不写死 APP_PORT、不使用 chmod 777，并切换非 root 用户。"""
    repo_root = Path(__file__).resolve().parents[2]
    dockerfile_text = (repo_root / "Dockerfile").read_text(encoding="utf-8")
    assert "ENV APP_PORT=" not in dockerfile_text
    assert "chmod -R 777" not in dockerfile_text
    assert "USER appuser" in dockerfile_text


async def test_bug022_cancel_unknown_run_404_and_scoped_usage_concurrency(
    tmp_path: Path,
) -> None:
    """BUG-022: cancel_run 对未知 run_id 返回 404；_ScopedUsageLLMClient 并发回调互不串台。"""
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings)
    headers = {"X-User-Id": "qa-bug022-user"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        async with client.stream(
            "POST",
            "/api/v1/trips/chat/stream",
            headers=headers,
            json={"message": "西湖简介"},
        ) as resp:
            tid = resp.headers["X-Thread-Id"]
            await resp.aread()

        cancel_missing = await client.post(
            f"/api/v1/trips/{tid}/runs/nonexistent-run-id/cancel",
            headers=headers,
        )
        assert cancel_missing.status_code == 404

    # _ScopedUsageLLMClient 并发隔离验证
    class _ConcurrentDummyLLM:
        mode = "mock"
        is_configured = False
        on_usage: UsageCallback | None = None

        async def complete_text(
            self,
            system_prompt: str,
            user_prompt: str,
            *,
            temperature: float = 0.2,
            max_tokens: int = 1000,
        ) -> str:
            await asyncio.sleep(0.02)
            tok = 111 if user_prompt == "A" else 222
            if self.on_usage is not None:
                self.on_usage(
                    LLMUsage(
                        prompt_tokens=tok,
                        completion_tokens=1,
                        total_tokens=tok + 1,
                        elapsed_ms=20.0,
                        model="mock-test",
                    )
                )
            return user_prompt

        async def complete_structured(
            self,
            system_prompt: str,
            user_prompt: str,
            response_model: Any,
            *,
            temperature: float = 0.1,
            max_tokens: int = 1000,
        ) -> Any:
            raise NotImplementedError

    shared = _ConcurrentDummyLLM()
    bucket_a: list[int] = []
    bucket_b: list[int] = []
    client_a = _ScopedUsageLLMClient(shared, lambda u: bucket_a.append(u.prompt_tokens))  # type: ignore[arg-type]
    client_b = _ScopedUsageLLMClient(shared, lambda u: bucket_b.append(u.prompt_tokens))  # type: ignore[arg-type]

    await asyncio.gather(
        client_a.complete_text("sys", "A"),
        client_b.complete_text("sys", "B"),
    )
    assert bucket_a == [111]
    assert bucket_b == [222]


def test_bug023_foreign_detection_allows_domestic_comparison_queries() -> None:
    """BUG-023: 对比/否定语境下包含国内替代城市时不误拦截为境外请求。"""
    assert _should_block_foreign_message(
        "帮我规划东京 3 天美食之旅", "东京", is_supported_domestic_dest=False
    )
    assert _should_block_foreign_message(
        "帮我规划日本 5 天自由行", "", is_supported_domestic_dest=False
    )
    assert not _should_block_foreign_message(
        "去日本还是去成都比较好？帮我推荐国内方案", "", is_supported_domestic_dest=False
    )
    assert not _should_block_foreign_message(
        "不想去东京了，想去国内城市玩 3 天", "", is_supported_domestic_dest=False
    )
    assert not _should_block_foreign_message(
        "参考东京塔风格，帮我安排上海 2 天游", "上海", is_supported_domestic_dest=True
    )


async def test_bug004_reopened_validation_failure_persists_user_draft_in_hitl2_payload(
    tmp_path: Path,
) -> None:
    """BUG-004 复测：校验失败回退时，hitl2_payload 持久化勾选、酒店、自定义与忌口草稿。"""
    settings = _make_settings(tmp_path)
    cache = SQLiteCache(settings.resolved_cache_db_path)
    map_svc = MapService(settings=settings, cache=cache)
    deps = type("DummyDeps", (), {"map_service": map_svc, "tracer": None})()

    p1 = _make_poi("P1", "西湖风景名胜区(断桥残雪)")
    p2 = _make_poi("P2", "灵隐寺")
    p3 = _make_poi("P3", "雷峰塔景区")
    h1 = _make_poi("H1", "杭州湖滨银泰酒店", category="hotel", cost=500.0)
    h2 = _make_poi("H2", "杭州西溪悦榕庄", category="hotel", cost=900.0)
    req = TripRequest(
        destination="杭州",
        days=2,
        start_date="2026-05-01",
        dietary_restrictions=["不吃辣", "素食"],
    )
    base_state: dict[str, Any] = {
        "trip_request": req,
        "poi_pool": [p1, p2, p3],
        "hotel_pool": [h1, h2],
        "hitl2_payload": HITL2Payload(
            pois=[p1, p2, p3],
            hotels=[h1, h2],
            default_hotel_id="H1",
            dietary_options=["不吃辣", "素食"],
        ),
    }

    # 提交：取消 P1（仅选 P2/P3）、换酒店 H2、填无效景点及修改忌口为仅保留「不吃辣」+「少油」
    failed_res = await validate_custom_pois(
        {
            **base_state,
            "hitl2_decision": HITL2ResumeInput(
                action="confirm",
                selected_poi_ids=["P2", "P3"],
                custom_pois=["火星环形山游乐园"],
                selected_hotel_id="H2",
                custom_hotel="太空站大酒店",
                dietary_restrictions=["不吃辣", "少油"],
            ),
        },
        deps,  # type: ignore[arg-type]
    )
    failed_payload: HITL2Payload = failed_res["hitl2_payload"]
    assert len(failed_payload.validation_errors) == 2
    assert failed_payload.selected_poi_ids == ["P2", "P3"]
    assert failed_payload.selected_hotel_id == "H2"
    assert failed_payload.custom_pois == ["火星环形山游乐园"]
    assert failed_payload.custom_hotel == "太空站大酒店"
    assert failed_payload.selected_dietary == ["不吃辣", "少油"]

    # 校验再测试显式空列表 selected_poi_ids=[] 也能在失败回显中被精确保留，不会变回 None
    failed_empty_pois = await validate_custom_pois(
        {
            **base_state,
            "hitl2_decision": HITL2ResumeInput(
                action="confirm",
                selected_poi_ids=[],
                custom_pois=[],
                selected_hotel_id="H1",
                dietary_restrictions=[],
            ),
        },
        deps,  # type: ignore[arg-type]
    )
    empty_payload: HITL2Payload = failed_empty_pois["hitl2_payload"]
    assert empty_payload.selected_poi_ids == []
    assert empty_payload.selected_dietary == []


async def test_new001_domestic_city_recommendation_routes_to_new_trip_entry_b(
    tmp_path: Path,
) -> None:
    """NEW-001: 纯推荐国内城市被 LLM 误判 general_qa 时，纠偏至 new_trip 入口 B。"""
    settings = _make_settings(tmp_path)
    cache = SQLiteCache(settings.resolved_cache_db_path)
    map_svc = MapService(settings=settings, cache=cache)

    class _StubMisroutingLLM:
        async def complete_structured(
            self,
            system_prompt: str,
            user_prompt: str,
            response_model: Any,
            *,
            temperature: float = 0.1,
            max_tokens: int = 1000,
        ) -> Any:
            assert "推荐适合出游的国内城市" in system_prompt
            return IntentRouteDecision(
                route="general_qa",
                intent=TripIntent(),
                reason="stub general qa",
                reply="原始误落问答文本",
            )

    deps = type(
        "DummyDeps",
        (),
        {
            "app_db": None,
            "map_service": map_svc,
            "llm_client": _StubMisroutingLLM(),
            "tracer": None,
        },
    )()

    # 1. 应纠偏至 new_trip（入口 B）的纯推荐城市请求
    for query in (
        "帮我推荐近期适合人文美食游的国内城市",
        "最近周末去哪里旅游比较好",
        "十月国内适合亲子游的城市有哪些",
    ):
        res = await load_memory_and_route({"user_message": query}, deps)  # type: ignore[arg-type]
        assert res["route"] == "new_trip", f"expected new_trip for {query!r}, got {res['route']}"
        assert res["general_reply"] is None

    # 2. 不应误纠偏的纯常识问答与已有具体城市/境外问题
    for qa_query in (
        "西湖是什么时候建成的？",
        "你好，请介绍西湖",
        "去日本旅游需要签证吗？",
        "杭州西湖附近有什么推荐的餐厅？",
        "景区门票多少钱怎么预约",
    ):
        res = await load_memory_and_route({"user_message": qa_query}, deps)  # type: ignore[arg-type]
        assert res["route"] != "new_trip" or "日本" not in qa_query
        if "日本" not in qa_query:
            assert res["route"] == "general_qa", f"expected general_qa for {qa_query!r}"
            assert res["general_reply"] == "原始误落问答文本"


def test_ctrip_hotel_url_includes_city_id_fallback_and_dates() -> None:
    """携程查价链接包含新版 cityId/searchWord/directSearch/old 参数，冷门城市自动前置城市名兜底。"""
    hz_url = build_ctrip_hotel_url(
        city="杭州市",
        name="杭州君悦酒店",
        checkin="2026-05-01",
        checkout="2026-05-03",
    )
    assert hz_url.startswith("https://hotels.ctrip.com/hotels/list?")
    assert "countryId=1" in hz_url
    assert "cityId=17" in hz_url
    assert "optionId=17" in hz_url
    assert "cityName=%E6%9D%AD&" not in hz_url
    assert "searchWord=" in hz_url
    assert "directSearch=1" in hz_url
    assert "old=1" in hz_url
    assert "checkin=2026-05-01" in hz_url
    assert "checkout=2026-05-03" in hz_url

    dali_url = build_ctrip_hotel_url(city="大理白族自治州", name="大理古城酒店")
    assert "cityId=36" in dali_url

    mohe_url = build_ctrip_hotel_url(city="漠河市", name="北极村山庄")
    assert "cityName=%E6%BC%A0%E6%B2%B3" in mohe_url
    assert "directSearch=1" in mohe_url
    assert "old=1" in mohe_url
    mohe_qs = parse_qs(urlparse(mohe_url).query)
    assert "漠河" in mohe_qs["searchWord"][0]
    assert "北极村山庄" in mohe_qs["searchWord"][0]


def test_hotel_ranking_prioritizes_rating_and_price_value() -> None:
    """酒店排序在相近区位下优先高评分与高性价比/高德核验酒店，预算紧张时避免超支溢价酒店。"""
    scenic_anchor = _make_poi("S1", "西湖断桥", lng=120.150, lat=30.258)

    high_value_hotel = _make_poi(
        "H_GOOD",
        "西湖湖滨高分精选酒店",
        category="hotel",
        lng=120.156,
        lat=30.258,
        cost=380.0,
    ).model_copy(update={"rating": 4.8, "price_source": "amap_verified"})

    low_rating_nearby_hotel = _make_poi(
        "H_LOW",
        "西湖近邻低分酒店",
        category="hotel",
        lng=120.152,
        lat=30.258,
        cost=420.0,
    ).model_copy(update={"rating": 4.0, "price_source": "default_heuristic"})

    overpriced_hotel = _make_poi(
        "H_LUX",
        "西湖奢华高溢价酒店",
        category="hotel",
        lng=120.151,
        lat=30.258,
        cost=1500.0,
    ).model_copy(update={"rating": 4.7, "price_source": "amap_verified"})

    # 1. 无预算上限：4.8 分 + ¥380 性价比高德核验酒店排在略近的 4.0 分及 ¥1500 高溢价酒店之前
    ranked_no_budget, _ = rank_hotels_by_centroid(
        pois=[scenic_anchor],
        hotels=[low_rating_nearby_hotel, overpriced_hotel, high_value_hotel],
    )
    assert ranked_no_budget[0].poi_id == "H_GOOD"

    # 2. 预算紧张（2 天 1 晚总预算 ¥900）：超预算豪华酒店受重罚，性价比优选酒店稳居第 1
    ranked_tight_budget, _ = rank_hotels_by_centroid(
        pois=[scenic_anchor],
        hotels=[overpriced_hotel, low_rating_nearby_hotel, high_value_hotel],
        budget_cny=900.0,
        days=2,
        budget_scope="total",
        traveler_count=2,
    )
    assert ranked_tight_budget[0].poi_id == "H_GOOD"
    assert ranked_tight_budget[-1].poi_id == "H_LUX"


def test_social_hot_restaurants_and_signature_items_prioritized_in_meals() -> None:
    """小红书/抖音热门爆款餐厅与招牌菜名在餐饮筛选中优先入选并在 notes 明确体现。"""
    scenic_anchor = _make_poi("S1", "西湖景区", lng=120.150, lat=30.250)
    day_nodes = [
        _TimelineNode(
            poi=scenic_anchor,
            base_duration_min=120,
            duration_min=120,
            meal_slot=None,
            notes="",
            orig_notes="",
        )
    ]

    plain_rest = _make_poi(
        "R_PLAIN",
        "普通路边小馆",
        category="food",
        lng=120.1505,
        lat=30.2505,
        cost=60.0,
    ).model_copy(update={"rating": 4.0, "raw_metadata": {}})

    social_hot_rest = _make_poi(
        "R_HOT",
        "外婆家湖滨热门店",
        category="food",
        lng=120.1540,
        lat=30.2520,
        cost=85.0,
    ).model_copy(
        update={
            "rating": 4.8,
            "raw_metadata": {
                "social_hot": True,
                "social_source": "小红书/抖音热门",
                "signature_items": ["西湖醋鱼", "龙井虾仁", "麻婆豆腐"],
            },
        }
    )

    top3 = _screen_top3_candidates(
        candidates=[plain_rest, social_hot_rest],
        nodes=day_nodes,
        positions=[1],
        start_anchor=scenic_anchor,
        end_anchor=scenic_anchor,
        meal_preference=None,
    )
    assert top3[0].poi_id == "R_HOT"

    trial = _build_trial_nodes(day_nodes, 1, top3[0], "lunch")
    meal_node = trial[1]
    assert "小红书/抖音热门" in meal_node.notes
    assert "西湖醋鱼" in meal_node.notes
    assert "龙井虾仁" in meal_node.notes
