from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, Request
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from trip_agent.agent import TripSessionRunner
from trip_agent.api.rate_limit import DailyQuotaGuard, SlidingWindowRateLimiter
from trip_agent.api.run_manager import RunManager
from trip_agent.core import Settings
from trip_agent.storage import AppDatabase


class MissingUserIdError(ValueError):
    """请求头缺少或携带无效的 X-User-Id 匿名身份标识。"""


@dataclass(slots=True)
class AppContainer:
    """FastAPI 应用生命周期内共享的核心依赖容器。"""

    settings: Settings
    app_db: AppDatabase
    checkpointer: AsyncSqliteSaver
    runner: TripSessionRunner
    run_manager: RunManager
    recovered_stale_runs: int = 0
    rate_limiter: SlidingWindowRateLimiter | None = None
    quota_guard: DailyQuotaGuard | None = None


async def require_user_id(
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> str:
    """校验并规范化 X-User-Id 请求头，缺失、空白、超长或含控制字符一律拒绝。"""
    if x_user_id is None:
        raise MissingUserIdError("Missing X-User-Id header")
    clean = x_user_id.strip()
    if not clean:
        raise MissingUserIdError("X-User-Id header must not be blank")
    if len(clean) > 128:
        raise MissingUserIdError("X-User-Id header exceeds 128 characters")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in clean):
        raise MissingUserIdError("X-User-Id header contains invalid control characters")
    return clean


def get_container(request: Request) -> AppContainer:
    """从 FastAPI app.state 获取已初始化的依赖容器。"""
    container: AppContainer | None = getattr(request.app.state, "container", None)
    if container is None:
        raise RuntimeError("Application container is not initialized")
    return container


CurrentUserId = Annotated[str, Depends(require_user_id)]
ContainerDep = Annotated[AppContainer, Depends(get_container)]
