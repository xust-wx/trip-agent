from __future__ import annotations

import inspect
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from trip_agent.agent import AGENT_STATE_MODELS, InvalidResumeStateError, TripSessionRunner
from trip_agent.api.deps import AppContainer, MissingUserIdError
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
        effective_weather = weather_service or WeatherService(settings=effective_settings)
        effective_search = search_service or SearchService(settings=effective_settings)
        effective_heartbeat = (
            heartbeat_seconds
            if heartbeat_seconds is not None
            else effective_settings.sse_heartbeat_seconds
        )

        async with open_sqlite_checkpointer(
            effective_settings.resolved_checkpoint_db_path,
            extra_models=AGENT_STATE_MODELS,
        ) as checkpointer:
            runner = TripSessionRunner(
                settings=effective_settings,
                app_db=app_db,
                checkpointer=checkpointer,
                llm_client=llm_client,
                map_service=effective_map,
                weather_service=effective_weather,
                search_service=effective_search,
            )
            run_manager = RunManager(runner=runner, heartbeat_seconds=effective_heartbeat)
            fastapi_app.state.container = AppContainer(
                settings=effective_settings,
                app_db=app_db,
                checkpointer=checkpointer,
                runner=runner,
                run_manager=run_manager,
                recovered_stale_runs=recovered_stale_runs,
            )
            try:
                yield
            finally:
                try:
                    await run_manager.shutdown()
                finally:
                    await _close_if_supported(effective_map)
                    await _close_if_supported(effective_weather)
                    await _close_if_supported(effective_search)
                    fastapi_app.state.container = None

    fastapi_app = FastAPI(
        title="TripAgent API",
        version="2.0.0",
        lifespan=lifespan,
    )

    static_origins = tuple(settings.cors_origins) if settings is not None else None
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
        if full_path:
            candidate = (base_dir / full_path).resolve()
            try:
                candidate.relative_to(base_dir)
            except ValueError:
                return JSONResponse(status_code=404, content={"detail": "Not Found"})
            if candidate.is_file():
                return FileResponse(candidate)

        index_file = base_dir / "index.html"
        if index_file.is_file():
            return FileResponse(index_file)
        return JSONResponse(status_code=404, content={"detail": "Not Found"})

    return fastapi_app


app = create_app()
