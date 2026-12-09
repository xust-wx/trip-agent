from __future__ import annotations

import os

import uvicorn

from trip_agent.core import get_settings


def _resolve_port(configured_port: int) -> int:
    """兼容云平台注入的 PORT 环境变量（仅在 APP_PORT 未显式指定时生效）。"""
    if os.environ.get("APP_PORT", "").strip():
        return configured_port
    raw_port = os.environ.get("PORT", "").strip()
    if raw_port.isdigit():
        port_val = int(raw_port)
        if 1 <= port_val <= 65535:
            return port_val
    return configured_port


def run_server() -> None:
    """以单 worker 进程模式启动 FastAPI 应用，确保 SQLite 检查点与运行锁一致性。"""
    settings = get_settings()
    uvicorn.run(
        "trip_agent.api.app:app",
        host=settings.app_host,
        port=_resolve_port(settings.app_port),
        workers=1,
        proxy_headers=True,
        forwarded_allow_ips="*",
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    run_server()
