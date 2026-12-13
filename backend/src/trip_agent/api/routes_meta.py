from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from trip_agent.api.deps import AppContainer, ContainerDep, CurrentUserId
from trip_agent.api.schemas import HealthResponse, UserPreferencesUpdate
from trip_agent.core import SQLiteCache
from trip_agent.schemas import UserPreferences

router = APIRouter(prefix="/api/v1", tags=["meta"])


def _collect_cache_stats(container: AppContainer) -> dict[str, dict[str, Any]]:
    runner = container.runner
    services = (
        ("map", runner.map_service),
        ("weather", runner.weather_service),
        ("search", runner.search_service),
    )
    stats: dict[str, dict[str, Any]] = {}
    for name, svc in services:
        cache = getattr(svc, "cache", None)
        if isinstance(cache, SQLiteCache):
            stats[name] = {
                "hits": cache.stats.hits,
                "misses": cache.stats.misses,
                "total": cache.stats.total,
                "hit_rate": round(cache.stats.hit_rate, 4),
            }
    return stats


@router.get("/health", response_model=HealthResponse)
async def health_check(
    container: ContainerDep,
) -> HealthResponse:
    """服务健康检查、各外部数据源有效模式、缓存命中率及前端公开配置。"""
    runner = container.runner
    public_config: dict[str, str] = {}
    if container.settings.amap_js_key.strip():
        public_config["amap_js_key"] = container.settings.amap_js_key.strip()
    if container.settings.amap_security_js_code.strip():
        public_config["amap_security_js_code"] = container.settings.amap_security_js_code.strip()

    return HealthResponse(
        status="ok",
        modes={
            "llm": container.settings.effective_llm_mode,
            "amap": runner.map_service.mode,
            "weather": runner.weather_service.provider.provider_name,
            "search": runner.search_service.provider.provider_name,
        },
        cache_stats=_collect_cache_stats(container),
        recovered_stale_runs=container.recovered_stale_runs,
        public_config=public_config,
    )


@router.get("/profile/preferences", response_model=UserPreferences)
async def get_preferences(
    user_id: CurrentUserId,
    container: ContainerDep,
) -> UserPreferences:
    """读取当前匿名用户的长期偏好画像。"""
    return await container.app_db.get_user_preferences(user_id)


@router.put("/profile/preferences", response_model=UserPreferences)
async def put_preferences(
    body: UserPreferencesUpdate,
    user_id: CurrentUserId,
    container: ContainerDep,
) -> UserPreferences:
    """保存或覆盖当前用户的长期偏好画像（强制绑定 Header X-User-Id）。"""
    prefs = body.to_user_preferences(user_id)
    return await container.app_db.save_user_preferences(prefs)


@router.delete("/profile/preferences", response_model=UserPreferences)
@router.post("/profile/preferences/reset", response_model=UserPreferences)
async def delete_preferences(
    user_id: CurrentUserId,
    container: ContainerDep,
) -> UserPreferences:
    """清空当前用户偏好并返回重置后的默认空画像（同时提供 POST 兼容路由以适配网关限制）。"""
    await container.app_db.delete_user_preferences(user_id)
    return await container.app_db.get_user_preferences(user_id)
