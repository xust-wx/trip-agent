from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from trip_agent.agent import AGENT_STATE_MODELS, InvalidResumeStateError, TripSessionRunner
from trip_agent.api.deps import AppContainer, MissingUserIdError
from trip_agent.api.rate_limit import (
    DailyQuotaExceededError,
    DailyQuotaGuard,
    RateLimitExceededError,
    SlidingWindowRateLimiter,
)
from trip_agent.api.routes_meta import router as meta_router
from trip_agent.api.routes_stream import router as stream_router
from trip_agent.api.routes_trips import router as trips_router
from trip_agent.api.run_manager import RunManager, RunNotFoundError
from trip_agent.api.schemas import ErrorResponse
from trip_agent.core import Settings, get_settings
from trip_agent.llm import LLMClientProtocol
from trip_agent.mcp_client import MapService
from trip_agent.storage import (
    AppDatabase,
    RunInProgressError,
    TripAccessDeniedError,
    TripNotFoundError,
    open_sqlite_checkpointer,
)
from trip_agent.tools import SearchService, WeatherService

logger = logging.getLogger(__name__)

_DEFAULT_CORS_ORIGINS: tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)
_STATIC_FILE_SUFFIXES: frozenset[str] = frozenset(
    {
        ".js",
        ".mjs",
        ".css",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".svg",
        ".ico",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".map",
        ".json",
        ".txt",
    }
)

_EXCEPTION_MAP: tuple[tuple[type[Exception], int, str, str], ...] = (
    (MissingUserIdError, 401, "MISSING_USER_ID", "Authentication header X-User-Id is required"),
    (TripAccessDeniedError, 403, "TRIP_ACCESS_DENIED", "Access denied for the requested trip"),
    (TripNotFoundError, 404, "TRIP_NOT_FOUND", "Requested trip was not found"),
    (RunNotFoundError, 404, "RUN_NOT_FOUND", "Requested run was not found"),
    (RunInProgressError, 409, "RUN_IN_PROGRESS", "A planning run is already active for this trip"),
    (
        InvalidResumeStateError,
        409,
        "INVALID_HITL_STATE",
        "Trip is not awaiting human-in-the-loop input",
    ),
    (
        DailyQuotaExceededError,
        429,
        "DAILY_QUOTA_EXCEEDED",
        "Daily usage quota exceeded",
    ),
)


async def _close_if_supported(target: Any) -> None:
    """安全调用外部服务或其底层 provider 的异步 aclose()（若存在）。"""
    for candidate in (target, getattr(target, "provider", None)):
        if candidate is None:
            continue
        aclose = getattr(candidate, "aclose", None)
        if callable(aclose):
            try:
                res = aclose()
                if inspect.isawaitable(res):
                    await res
            except Exception:
                logger.warning(
                    "Failed to close resource %s",
                    type(candidate).__name__,
                    exc_info=True,
                )


def _register_exception_handlers(app: FastAPI) -> None:
    for exc_type, status_code, code, message in _EXCEPTION_MAP:

        def _make_handler(
            sc: int = status_code,
            err_code: str = code,
            err_msg: str = message,
        ):
            async def _handler(_request: Request, exc: Exception) -> JSONResponse:
                payload = ErrorResponse(code=err_code, message=err_msg, detail=str(exc))
                return JSONResponse(status_code=sc, content=payload.model_dump())

            return _handler

        app.add_exception_handler(exc_type, _make_handler())


class _RateLimitMiddleware:
    """按真实 client_ip 与 X-User-Id 双桶独立实施 60s 滑窗限流，放行健康检查与静态资源。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    @staticmethod
    def _resolve_client_ip(scope: Scope, *, trust_proxy_headers: bool) -> str:
        headers = scope.get("headers") or ()
        if trust_proxy_headers:
            real_ip = ""
            forwarded_for = ""
            for k, v in headers:
                kl = k.lower()
                if kl == b"x-real-ip" and not real_ip:
                    real_ip = v.decode("latin-1").strip()
                elif kl == b"x-forwarded-for" and not forwarded_for:
                    forwarded_for = v.decode("latin-1").strip()
            if real_ip:
                return real_ip[:64]
            if forwarded_for:
                first_hop = forwarded_for.split(",", 1)[0].strip()
                if first_hop:
                    return first_hop[:64]
        client = scope.get("client")
        return str(client[0])[:64] if client else "unknown"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path") or "")
        if not path.startswith("/api/") or path == "/api/v1/health":
            await self.app(scope, receive, send)
            return
        fastapi_app = scope.get("app")
        state = getattr(fastapi_app, "state", None)
        container = getattr(state, "container", None)
        limiter: SlidingWindowRateLimiter | None = (
            getattr(container, "rate_limiter", None) if container is not None else None
        )
        if limiter is None or not limiter.enabled:
            await self.app(scope, receive, send)
            return

        settings = getattr(container, "settings", None)
        trust_proxy = bool(getattr(settings, "trust_proxy_headers", True))
        real_ip = self._resolve_client_ip(scope, trust_proxy_headers=trust_proxy)
        user_id = ""
        for k, v in scope.get("headers") or ():
            if k.lower() == b"x-user-id":
                user_id = v.decode("latin-1").strip()[:128]
                break
        bucket_keys = [f"ip:{real_ip}"]
        if user_id:
            bucket_keys.append(f"uid:{user_id}")
        try:
            limiter.check_and_record_many(bucket_keys)
        except RateLimitExceededError as exc:
            payload = ErrorResponse(
                code="RATE_LIMITED",
                message="Too many requests, please slow down.",
                detail=str(exc),
            )
            resp = JSONResponse(
                status_code=429,
                content=payload.model_dump(),
                headers={"Retry-After": str(exc.retry_after_seconds)},
            )
            await resp(scope, receive, send)
            return

        await self.app(scope, receive, send)


class _DynamicCORSMiddleware:
    """惰性解析运行时 CORS 配置并在 origins 未变化时复用 CORSMiddleware。"""

    def __init__(self, app: ASGIApp, *, static_origins: tuple[str, ...] | None = None) -> None:
        self.app = app
        self._static_origins = static_origins
        self._cached_origins: tuple[str, ...] | None = None
        self._cors_middleware: CORSMiddleware | None = None

    def _resolve_origins(self, scope: Scope) -> tuple[str, ...]:
        if self._static_origins is not None:
            return self._static_origins
        fastapi_app = scope.get("app")
        state = getattr(fastapi_app, "state", None)
        container = getattr(state, "container", None)
        if container is not None and getattr(container, "settings", None) is not None:
            return tuple(container.settings.cors_origins)
        return _DEFAULT_CORS_ORIGINS

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        origins = self._resolve_origins(scope)
        if self._cors_middleware is None or self._cached_origins != origins:
            self._cached_origins = origins
            self._cors_middleware = CORSMiddleware(
                app=self.app,
                allow_origins=list(origins),
                allow_credentials=True,
                allow_methods=["*"],
                allow_headers=["*"],
                expose_headers=["X-Thread-Id", "X-Run-Id"],
            )
        await self._cors_middleware(scope, receive, send)


def create_app(
    settings: Settings | None = None,
    *,
    llm_client: LLMClientProtocol | None = None,
    map_service: MapService | None = None,
    weather_service: WeatherService | None = None,
    search_service: SearchService | None = None,
    heartbeat_seconds: float | None = None,
) -> FastAPI:
    """构建惰性初始化的 FastAPI 应用实例，不提前读取全局配置或打开 SQLite。"""

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
        effective_settings = settings or get_settings()
        app_db = AppDatabase(effective_settings.resolved_app_db_path)
        await app_db.initialize()
        recovered_stale_runs = await app_db.recover_stale_runs()
        await app_db.cleanup_expired_events(effective_settings.run_event_retention_seconds)

        effective_map = map_service or MapService(settings=effective_settings)
        effective_weather = weather_service or WeatherService(
            settings=effective_settings,
            map_service=effective_map,
        )
        effective_search = search_service or SearchService(settings=effective_settings)
        effective_heartbeat = (
            heartbeat_seconds
            if heartbeat_seconds is not None
            else effective_settings.sse_heartbeat_seconds
        )

        async def _periodic_event_cleanup() -> None:
            interval = max(60.0, float(effective_settings.run_event_cleanup_interval_seconds))
            while True:
                await asyncio.sleep(interval)
                try:
                    await app_db.cleanup_expired_events(
                        effective_settings.run_event_retention_seconds
                    )
                except Exception:
                    logger.warning("Periodic run_events cleanup failed", exc_info=True)

        async with open_sqlite_checkpointer(
            effective_settings.resolved_checkpoint_db_path,
            extra_models=AGENT_STATE_MODELS,
        ) as checkpointer:
            rate_limiter = SlidingWindowRateLimiter(
                enabled=effective_settings.rate_limit_enabled,
                max_requests_per_minute=effective_settings.rate_limit_rpm,
            )
            quota_guard = DailyQuotaGuard(
                daily_token_budget=effective_settings.daily_llm_token_budget,
                daily_map_api_budget=effective_settings.daily_map_api_budget,
            )
            runner = TripSessionRunner(
                settings=effective_settings,
                app_db=app_db,
                checkpointer=checkpointer,
                llm_client=llm_client,
                map_service=effective_map,
                weather_service=effective_weather,
                search_service=effective_search,
                quota_guard=quota_guard,
            )
            run_manager = RunManager(
                runner=runner,
                heartbeat_seconds=effective_heartbeat,
                quota_guard=quota_guard,
            )
            fastapi_app.state.container = AppContainer(
                settings=effective_settings,
                app_db=app_db,
                checkpointer=checkpointer,
                runner=runner,
                run_manager=run_manager,
                recovered_stale_runs=recovered_stale_runs,
                rate_limiter=rate_limiter,
                quota_guard=quota_guard,
            )
            cleanup_task = asyncio.create_task(_periodic_event_cleanup())
            warmup_task = (
                asyncio.create_task(effective_map.warmup_popular_cities())
                if effective_settings.enable_cache_warmup
                else None
            )
            try:
                yield
            finally:
                if warmup_task is not None:
                    warmup_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await warmup_task
                cleanup_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await cleanup_task
                try:
                    await run_manager.shutdown()
                finally:
                    await _close_if_supported(effective_map)
                    await _close_if_supported(effective_weather)
                    await _close_if_supported(effective_search)
                    fastapi_app.state.container = None

    docs_enabled = (
        settings.enable_api_docs
        if settings is not None
        else os.getenv("ENABLE_API_DOCS", "").strip().lower() in ("1", "true", "yes")
    )
    fastapi_app = FastAPI(
        title="TripAgent API",
        version="2.0.0",
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )

    static_origins = tuple(settings.cors_origins) if settings is not None else None
    fastapi_app.add_middleware(_RateLimitMiddleware)
    fastapi_app.add_middleware(
        _DynamicCORSMiddleware,
        static_origins=static_origins,
    )

    _register_exception_handlers(fastapi_app)
    fastapi_app.include_router(meta_router)
    fastapi_app.include_router(trips_router)
    fastapi_app.include_router(stream_router)

    @fastapi_app.api_route(
        "/{full_path:path}",
        methods=["GET", "HEAD"],
        include_in_schema=False,
        response_model=None,
    )
    async def serve_spa(request: Request, full_path: str = "") -> FileResponse | JSONResponse:
        if full_path == "api" or full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})

        container = getattr(request.app.state, "container", None)
        dist_dir = (
            container.settings.resolved_frontend_dist_dir
            if container is not None and getattr(container, "settings", None) is not None
            else None
        )
        if dist_dir is None or not dist_dir.is_dir():
            return JSONResponse(status_code=404, content={"detail": "Not Found"})

        base_dir = dist_dir.resolve()
        is_asset_path = full_path == "assets" or full_path.startswith("assets/")
        suffix = Path(full_path).suffix.lower() if full_path else ""
        is_static_request = is_asset_path or (suffix in _STATIC_FILE_SUFFIXES)

        if full_path:
            candidate = (base_dir / full_path).resolve()
            try:
                candidate.relative_to(base_dir)
            except ValueError:
                return JSONResponse(status_code=404, content={"detail": "Not Found"})
            if candidate.is_file():
                cache_header = (
                    "public, max-age=2592000, immutable"
                    if is_asset_path
                    else ("no-cache" if candidate.name == "index.html" else "public, max-age=3600")
                )
                return FileResponse(candidate, headers={"Cache-Control": cache_header})
            if is_static_request:
                return JSONResponse(status_code=404, content={"detail": "Not Found"})

        index_file = base_dir / "index.html"
        if index_file.is_file():
            return FileResponse(index_file, headers={"Cache-Control": "no-cache"})
        return JSONResponse(status_code=404, content={"detail": "Not Found"})

    return fastapi_app


app = create_app()
