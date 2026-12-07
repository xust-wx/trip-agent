"""FastAPI REST & SSE streaming API layer (Phase 4)."""

from trip_agent.api.app import app, create_app
from trip_agent.api.deps import (
    AppContainer,
    ContainerDep,
    CurrentUserId,
    MissingUserIdError,
    get_container,
    require_user_id,
)
from trip_agent.api.run_manager import RunManager, RunNotFoundError
from trip_agent.api.sse import format_heartbeat_event, format_sse_event

__all__ = [
    "AppContainer",
    "ContainerDep",
    "CurrentUserId",
    "MissingUserIdError",
    "RunManager",
    "RunNotFoundError",
    "app",
    "create_app",
    "format_heartbeat_event",
    "format_sse_event",
    "get_container",
    "require_user_id",
]
