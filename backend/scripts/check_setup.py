"""Phase 1 连通性自检脚本：验证 DeepSeek LLM 与高德 MCP（或 Mock）配置是否就绪。"""

from __future__ import annotations

import asyncio

from pydantic import BaseModel

from trip_agent.core import get_settings
from trip_agent.llm import LLMClient
from trip_agent.mcp_client import MapService
from trip_agent.schemas import POICandidate


class SmokeReply(BaseModel):
    city: str
    greeting: str


async def main() -> None:
    settings = get_settings()
    print("=== TripAgent Phase 1 连通性自检 ===")
    print(f"LLM Model     : {settings.llm_model} ({settings.llm_base_url})")
    print(f"Map Mode      : {settings.effective_amap_mode}")
    print(f"Cache DB Path : {settings.resolved_cache_db_path}")

    # 1. 测试地图服务 (MCP 或 Mock)
    map_service = MapService(settings=settings)
    tools = await map_service.list_tools()
    print(f"\n[MapService/{map_service.mode}] 可用工具 ({len(tools)}): {', '.join(tools[:8])}")
    grounded = await map_service.ground_candidates(
        [
            POICandidate(name="故宫", category="museum", priority=5),
            POICandidate(name="天坛公园", category="scenic", priority=4),
        ],
        city="北京",
    )
    print(f"[MapService/{map_service.mode}] 实体锚定结果:")
    for p in grounded:
        print(
            f"  - {p.name} | id={p.poi_id} | coord={p.location.to_amap_str()} "
            f"| open={p.open_window.to_hhmm_str()} | closed={p.closed_weekdays}"
        )

    # 2. 测试 DeepSeek LLM Structured Output
    llm = LLMClient(settings=settings)
    if not llm.is_configured:
        print("\n[LLM] 跳过：尚未在 backend/.env 中填写 LLM_API_KEY。")
        return

    reply = await llm.complete_structured(
        system_prompt="你是一个简洁的旅游规划助手。",
        user_prompt="请返回目的地 北京 和一句不超过15字的问候语。",
        response_model=SmokeReply,
    )
    print(f"\n[LLM] DeepSeek 结构化输出测试通过: {reply.model_dump()}")


if __name__ == "__main__":
    asyncio.run(main())
