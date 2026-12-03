# TripAgent — 基于 LangGraph + 高德 MCP + 时空优化的智能旅游规划 Agent

> **Neuro-Symbolic 架构**：LLM 负责意图理解、偏好推理与内容生成；高德 MCP 提供真实地理与通行耗时数据；确定性时空优化引擎负责空间聚类分天与带时间窗路径求解（TSPTW），消除地理幻觉与行程折返。

## 目录结构

```text
trip-agent/
├── backend/                # Python FastAPI + LangGraph + MCP + 时空优化引擎
│   ├── src/trip_agent/
│   │   ├── core/           # 配置管理、日志、SQLite 持久化缓存
│   │   ├── schemas/        # Pydantic v2 强类型领域模型
│   │   ├── llm/            # OpenAI 兼容协议封装 (DeepSeek / Qwen / OpenAI)
│   │   ├── mcp_client/     # 高德 MCP 客户端 (Streamable HTTP) + Mock 降级引擎
│   │   ├── optimizer/      # 空间聚类分天 + TSPTW 带时间窗路径优化 (Phase 2)
│   │   ├── agent/          # LangGraph 多节点编排 & Critic 校验闭环 (Phase 3)
│   │   └── api/            # FastAPI & SSE 流式接口 (Phase 4)
│   └── tests/              # pytest 单元测试
├── frontend/               # Vue 3 + Vite + TypeScript + 高德 JS API 地图 (Phase 4)
└── eval/                   # 离线对比评测集与指标脚本 (Phase 5)
```

## 快速开始 (Backend)

```powershell
cd D:\Code\Projects\PyProjects\trip-agent\backend
Copy-Item .env.example .env
# 编辑 .env 填入你的 LLM_API_KEY (DeepSeek) 和可选的 AMAP_API_KEY

.\.venv\Scripts\activate
pytest
```
