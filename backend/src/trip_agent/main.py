from __future__ import annotations

import uvicorn

from trip_agent.core import get_settings


def run_server() -> None:
    """以单 worker 进程模式启动 FastAPI 应用，确保 SQLite 检查点与运行锁一致性。"""
    settings = get_settings()
    uvicorn.run(
        "trip_agent.api.app:app",
        host=settings.app_host,
        port=settings.app_port,
        workers=1,
        proxy_headers=True,
        forwarded_allow_ips="*",
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    run_server()
