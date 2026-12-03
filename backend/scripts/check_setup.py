"""TripAgent 2.0 多源连通性自检脚本：验证 LLM、地图 MCP、Open-Meteo 气象与联网搜索四源健康状态。"""

from __future__ import annotations

import asyncio

from pydantic import BaseModel

from trip_agent.core import get_settings
from trip_agent.llm import create_llm_client
from trip_agent.mcp_client import MapService
from trip_agent.schemas import GeoPoint, POICandidate
from trip_agent.tools import SearchService, WeatherService


class SmokeReply(BaseModel):
    city: str
    greeting: str


async def main() -> None:
    settings = get_settings()
    print("=== TripAgent 2.0 四源健康自检 ===")
    print(f"LLM Mode      : {settings.effective_llm_mode} ({settings.llm_model})")
    print(f"Map Mode      : {settings.effective_amap_mode}")
    print(f"Weather Mode  : {settings.effective_weather_mode}")
    print(f"Search Mode   : {settings.effective_search_mode}")
    print(f"Cache DB Path : {settings.resolved_cache_db_path}")

    # 1. 地图服务
    map_service = MapService(settings=settings)
    grounded = await map_service.ground_candidates(
        [
            POICandidate(name="故宫", category="museum", priority=5),
            POICandidate(name="西湖", category="scenic", priority=5),
        ],
        city="北京",
    )
    print(f"\n[1/4 MapService/{map_service.mode}] 北京锚定数: {len(grounded)}")

    # 2. 多日气象服务
    weather_service = WeatherService(settings=settings)
    center = await map_service.geocode_city("杭州") or GeoPoint(lng=120.155, lat=30.274)
    forecast = await weather_service.get_forecast("杭州", center, days=7)
    print(
        f"[2/4 WeatherService/{weather_service.last_used_provider}] "
        f"杭州未来 {len(forecast)} 天预报就绪 (首日适宜度={forecast[0].suitability_score})"
    )

    # 3. 联网搜索服务
    search_service = SearchService(settings=settings)
    hits = await search_service.search("杭州 西湖 预约 攻略", max_results=2)
    print(
        f"[3/4 SearchService/{search_service.last_used_provider}] "
        f"返回 {len(hits)} 条参考攻略 (首条={hits[0].title})"
    )

    # 4. LLM 客户端
    llm = create_llm_client(settings=settings)
    reply = await llm.complete_structured(
        system_prompt="你是一个简洁的旅游规划助手。",
        user_prompt="请返回目的地 北京 和一句不超过15字的问候语。",
        response_model=SmokeReply,
    )
    print(f"[4/4 LLM/{settings.effective_llm_mode}] 结构化输出通过: {reply.model_dump()}")


if __name__ == "__main__":
    asyncio.run(main())
