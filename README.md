# TripAgent 2.0 — Neuro-Symbolic 多智能体交互式旅行规划工作台

> **Neuro-Symbolic 神经符号双引擎架构**：大语言模型（LLM）专司意图理解、偏好推理、候选召回与行程叙事；高德地图 MCP、Open-Meteo 气象与多源搜索提供真实物理世界锚定；确定性时空优化内核（平衡 K-Medoids + 2-Swap 分天、精确 TSPTW、餐次 Top-3 插入、Critic 修复与局部重算）消除地理幻觉、营业时间冲突与跨城折返。

---

## 核心特性

1. **Neuro-Symbolic 分层解耦**
   - LLM 不负责算坐标、时间窗和通勤耗时；所有站点强制锚定真实 `poi_id` 与 GCJ-02 坐标，硬约束（闭馆日、营业窗、返程缓冲、餐次时段）由确定性求解器与 Critic 闭环保障。
2. **双阶段幂等 HITL + 并行 Fan-out Workers**
   - **HITL #1**：确认目的地、出发日期（含 Open-Meteo 16 天预报与气候置信标注）及可选出发城市；
   - **并行召回**：`worker_pois` / `worker_hotels` / `worker_restaurants` 通过 LangGraph Send 并行并发检索并注入城际交通与锚定数据，汇总至 `pool_merger`；
   - **HITL #2**：勾选必游景点、单选酒店锚点、设置饮食忌口，支持输入自定义想去的地点并经 `validate_custom_pois` 强校验拦截无效输入。
3. **可恢复 SSE 流式架构（FastAPI + SQLite 双库）**
   - 单进程 FastAPI（`workers=1`）+ `AsyncSqliteSaver` 检查点库（`checkpoints.db`）+ 业务元数据与事件库（`app.db`）+ 外部调用缓存库（`cache.db`）；
   - 通过 `X-User-Id` 实现零登录匿名多用户数据隔离与级联隐私删除；提供原子并发锁（`409 RUN_IN_PROGRESS`）、15s 保活心跳、`GET .../events?after={seq}` 断线续传以及 `POST .../cancel` 协同中断。
4. **Vue 3 + TypeScript + Tailwind CSS v4 双栏工作台**
   - 顶栏实时展示各模块运行模式与「历史行程 / 偏好档案 / 执行追踪」抽屉；
   - 右侧支持 **高德地图 JS API 2.0**（自动前置注入 `window._AMAPSecurityConfig` 并按景点/餐饮/酒店分型标注）与 **无 Key 自动切换真实坐标 SVG 拓扑图**；
   - 前端坚持 `fetch + ReadableStream` 消费 POST SSE、零原生 `EventSource`、全纯 VNode 安全渲染（零 `v-html` / `innerHTML`）。
5. **零外部 Key 全链路可运行**
   - 未配置 `LLM_API_KEY` 与 `AMAP_API_KEY` 时，自动无缝切换至内置 `MockLLMClient` 与 **6 城真实经纬度 Mock 真值库**（北京、杭州、成都、西安、厦门、上海），配合免费免 Key 的 Open-Meteo / DuckDuckGo 即可完整跑通规划、HITL、优化与评测。

---

## 系统架构

### 1. 总体分层架构

```mermaid
flowchart TB
    subgraph FE["前端工作台 (Vue 3 + TS + Tailwind v4)"]
        UI["顶栏与抽屉 (历史行程 / 偏好档案 / 执行追踪)"]
        CHAT["对话协同栏与内联 HITL #1 / #2 确认卡"]
        MAP["全景地图 (高德 JS API 2.0 / SVG 坐标拓扑降级)"]
        TABS["三详情视图 (每日时间轴 / 出行与住宿 / 优化对比)"]
    end

    subgraph API["后端 API 与运行时 (FastAPI + RunManager)"]
        REST["REST 接口 (/api/v1/trips, /profile, /health)"]
        SSE["SSE 流式推送与断点补拉 (fetch + ReadableStream, after=seq)"]
        LOCK["归属隔离 (X-User-Id) + 原子并发锁 (409)"]
    end

    subgraph AGENT["LangGraph 智能体编排层 (TripAgentGraph)"]
        GRAPH["混合状态机 + AsyncSqliteSaver (双断点 HITL 挂起与恢复)"]
        MEM["异步长期记忆提取与上下文加载"]
        OBS["TraceCollector (节点耗时 / 并行加速比 / 缓存命中率)"]
    end

    subgraph OPT["确定性时空优化内核"]
        CLU["平衡 K-Medoids + 2-Swap 空间聚类分天"]
        TSP["精确 TSPTW 求解 + 餐次 Top-3 插入 + 返程枢纽衔接"]
        CRT["置信度分级硬约束 Critic 修复与局部重算"]
    end

    subgraph TOOLS["多源能力、降级链与持久化层"]
        LLM["大语言模型 (DeepSeek OpenAI 兼容 / MockLLMClient)"]
        MCP["地图服务 (高德 Streamable HTTP MCP / 6 城真值 Mock)"]
        WEA["多日气象 (Open-Meteo 16 天预报 / 高德天气 / Mock)"]
        SRC["联网搜索 (博查 -> Tavily -> DuckDuckGo -> Mock)"]
        DB["SQLite 三库 (cache.db / app.db / checkpoints.db)"]
    end

    FE -->|"X-User-Id 鉴权 + REST / SSE"| API
    API --> AGENT
    AGENT --> OPT
    AGENT --> TOOLS
    OPT --> MCP
    API --> DB
    TOOLS --> DB
```

### 2. LangGraph 混合编排与双断点 HITL 流程

```mermaid
flowchart LR
    START(["用户输入"]) --> LMR["加载记忆与意图路由"]
    LMR -->|"超纲拦截 / 澄清"| GR["常规回复与国内推荐"] --> END1(["结束"])
    LMR -->|"重开新行程"| MR["创建子线程并重置"] --> END2(["切换新会话"])
    LMR -->|"局部微调"| DP["增量规划与差量检索"] --> OPT
    LMR -->|"新建行程"| DWA["目的地与气象建议"] --> H1["HITL #1 方向与日期确认"]

    H1 -->|"确认 / 修订"| AH1["应用 HITL #1 决策"]
    AH1 --> DW["并行任务分发 (Fan-out)"]
    DW --> WP["景点候选 Worker"]
    DW --> WH["酒店锚点 Worker"]
    DW --> WR["餐饮候选 Worker"]
    WP --> PM["候选池汇聚与锚定"]
    WH --> PM
    WR --> PM

    PM --> H2["HITL #2 景点/酒店/忌口确认"]
    H2 -->|"按域修订"| RR["修订路由 (revise_scope)"] --> DW
    H2 -->|"自定义地点"| VCP["自定义 POI 强锚定校验"] -->|"校验通过"| OPT
    VCP -->|"校验失败回退"| H2
    H2 -->|"直接确认"| OPT["时空优化求解 (分天 + TSPTW)"]

    OPT --> CRIT["硬约束 Critic 审查"]
    CRIT -->|"触发修复"| LR["局部定向修复"] --> OPT
    CRIT -->|"通过 / 达上限"| SYN["流式攻略合成 + 异步记忆提取"] --> END3(["完成"])
```

---

## 目录结构

```text
trip-agent/
├── backend/
│   ├── pyproject.toml                       # Python >=3.11 依赖与 pytest/ruff 配置
│   ├── .env.example                         # 后端环境变量模板
│   ├── scripts/
│   │   └── check_setup.py                   # 环境与外部源连通性自检脚本
│   ├── src/trip_agent/
│   │   ├── main.py                          # 单进程 Uvicorn 服务入口 (workers=1)
│   │   ├── core/                            # 配置 (Settings)、日志、SQLite 缓存
│   │   ├── schemas/                         # Pydantic v2 强类型领域模型 (TripIntent / TripRequest 等)
│   │   ├── llm/                             # OpenAI 兼容客户端 + MockLLMClient
│   │   ├── mcp_client/                      # 高德 MCP 客户端 (Streamable HTTP) + 6 城 Mock + MapService
│   │   ├── tools/                           # 日期解析、Open-Meteo 气象、Bocha/Tavily/DDG 搜索链
│   │   ├── optimizer/                       # 聚类分天、TSPTW、酒店锚点、餐次插入、Critic 与局部重算
│   │   ├── storage/                         # app.db (trips/runs/events/traces/prefs) 与 Checkpointer
│   │   ├── observability/                   # TraceCollector 节点与并行耗时采集
│   │   ├── agent/                           # LangGraph 状态机、并行 Workers、HITL 与记忆提取
│   │   └── api/                             # FastAPI 应用工厂、RunManager、REST 与 SSE 路由
│   └── tests/                               # 222 项离线单元测试与端到端回归测试
├── frontend/
│   ├── package.json                         # Vue 3.5 + Vite 6 + Tailwind CSS v4 + Vitest
│   ├── .env.example                         # 前端可选高德 JS API Key 模板
│   ├── README.md                            # 前端详细开发与地图降级说明
│   └── src/
│       ├── api/                             # REST 封装 (client.ts) 与 ReadableStream SSE (sse.ts)
│       ├── composables/                     # useTripWorkspace 状态机 (断线补拉/并发锁/取消)
│       ├── components/                      # 顶栏、对话、HITL 卡片、高德/SVG 地图、3 Tab 与双抽屉
│       ├── utils/                           # amapLoader、safeRender (纯 VNode)、userId 持久化
│       ├── types/                           # 前后端对齐 TypeScript 类型契约
│       └── styles/                          # Tailwind v4 与 Cartographic Slate & Jade 令牌
├── eval/
│   ├── l1_cases.json                        # 22 条 L1 多城/边界/局部修改黄金评测集
│   ├── run_l1_eval.py                       # 零 LLM 多基线 (Recall / Greedy) 离线评测脚本
│   ├── l2_cases.json                        # 22 条 L2 端到端 HITL/局部修改/重开/超纲评测集
│   ├── l2_driver.py                         # L2 自动 HITL 驱动器与双模式运行引擎
│   ├── l2_baselines.py                      # Pure LLM 端到端基线、同集合再优化与 LLM-as-a-Judge
│   ├── run_l2_eval.py                       # L2 自动化端到端评测入口与 --strict 门禁校验
│   └── reports/                             # L2 Mock (22 用例) 与 Live DeepSeek 实测报告
└── docs/superpowers/
    ├── specs/2026-12-03-trip-agent-redesign-design.md
    └── plans/                               # Phase 1 ~ Phase 5 实施计划书
```

---

## 快速开始

前置条件：**Python `>= 3.11`**、**Node.js `>= 20`**（含 `npm`）。

### 1. 启动后端（`backend/`）

**Windows PowerShell 5.1：**

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
# 若暂不填入 LLM_API_KEY / AMAP_API_KEY，将以零费用 Mock 模式直接启动
.\.venv\Scripts\python.exe -m trip_agent.main
```

<details>
<summary>macOS / Linux Bash 参考命令</summary>

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
python -m trip_agent.main
```

</details>

- 后端以单 Worker 模式启动（`workers=1`），默认监听 `http://127.0.0.1:8000`；
- 如需校验环境与配置，可运行：`.\.venv\Scripts\python.exe scripts\check_setup.py`。

### 2. 启动前端（`frontend/`）

```powershell
cd frontend
npm install
# 可选：若需要真实高德 JS API 2.0 地图瓦片，复制配置并填入前端 Key
# Copy-Item .env.example .env.local
npm run dev
```

- 前端开发服务器默认监听 `http://127.0.0.1:5173`（或 `http://localhost:5173`）；
- 当 `VITE_API_BASE_URL` 留空时，`vite.config.ts` 会自动将 `/api/*`（含 SSE 长连接）代理转发至 `http://127.0.0.1:8000`；
- 更多前端配置细节参见 [frontend/README.md](frontend/README.md)。

### 3. 测试、代码规范与构建命令

**后端（在 `backend/` 目录下执行）：**

```powershell
.\.venv\Scripts\python.exe -m ruff format --check src tests scripts ..\eval; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
.\.venv\Scripts\python.exe -m ruff check src tests scripts ..\eval; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
.\.venv\Scripts\python.exe -m pytest -q
```

> 说明：`backend/pyproject.toml` 默认设置 `addopts = "-m 'not live'"`，确保回归测试在无外网/无 Key 环境下稳定通过（当前 **222 passed**）。

**前端（在 `frontend/` 目录下执行）：**

```powershell
# Vitest 单元测试 (当前 5 个测试文件 / 46 passed)
npm test

# TypeScript 严格检查与生产构建 (vue-tsc --noEmit && vite build)
npm run build

# 本地预览构建产物
npm run preview
```

---

## 环境变量与降级策略

### 后端环境变量（`backend/.env`，模板见 [backend/.env.example](backend/.env.example)）

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `LLM_API_KEY` | `""` | DeepSeek / OpenAI 兼容接口密钥 |
| `LLM_BASE_URL` | `https://api.deepseek.com/v1` | OpenAI 兼容协议 Base URL |
| `LLM_MODEL` | `deepseek-chat` | 规划与对话模型名称 |
| `LLM_TEMPERATURE` | `0.2` | 采样温度（范围 `0.0` ~ `2.0`） |
| `LLM_MODE` | `auto` | `auto`（有有效 Key 走真实 LLM，否则 Mock）/ `live` / `mock` |
| `AMAP_API_KEY` | `""` | 高德开放平台 Web 服务 Key |
| `AMAP_MCP_URL` | `https://mcp.amap.com/mcp` | 高德官方 Streamable HTTP MCP 接入点 |
| `AMAP_MODE` | `auto` | `auto`（有 Key 走高德 MCP，否则 Mock）/ `mcp` / `mock` |
| `AMAP_MAX_CONCURRENCY` | `5` | 高德 MCP 并发上限（`1` ~ `20`），防 QPS 限流 |
| `WEATHER_MODE` | `auto` | `auto` / `open_meteo` / `amap` / `mock` |
| `SEARCH_MODE` | `auto` | `auto` / `bocha` / `tavily` / `duckduckgo` / `mock` |
| `BOCHA_API_KEY` | `""` | 博查 Web Search Key（国内直连优先） |
| `TAVILY_API_KEY` | `""` | Tavily Search Key |
| `SEARCH_DDG_TIMEOUT_SECONDS` | `3.0` | DuckDuckGo 超时秒数，超时自动熔断降级 |
| `CACHE_DB_PATH` | `./data/cache.db` | 外部工具响应持久化缓存 SQLite 路径 |
| `APP_DB_PATH` | `./data/app.db` | 行程元数据、SSE 事件与用户偏好库路径 |
| `CHECKPOINT_DB_PATH` | `./data/checkpoints.db` | LangGraph `AsyncSqliteSaver` 检查点库路径 |
| `CACHE_TTL_SECONDS` | `86400` | 缓存有效时长（秒） |
| `APP_HOST` / `APP_PORT` | `127.0.0.1` / `8000` | 服务监听地址与端口 |
| `LOG_LEVEL` | `INFO` | 服务日志级别 |
| `SSE_HEARTBEAT_SECONDS` | `15.0` | SSE 保活心跳间隔（秒） |
| `CORS_ORIGINS` | `["http://localhost:5173", "http://127.0.0.1:5173"]` | 允许跨域的前端 Origin 列表 |

### 前端环境变量（`frontend/.env.local`，模板见 [frontend/.env.example](frontend/.env.example)）

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `VITE_API_BASE_URL` | `""` | 后端地址；留空由 Vite 开发代理转发 `/api` 至 `http://127.0.0.1:8000` |
| `VITE_AMAP_JS_KEY` | `""` | 高德 Web 端 JS API 2.0 Key；留空自动切换 SVG 真实坐标拓扑图 |
| `VITE_AMAP_SECURITY_JS_CODE` | `""` | 高德安全密钥（加载 SDK 前写入 `window._AMapSecurityConfig`） |

### 多源优雅降级链

| 模块 | 默认链路（`auto`） | 降级兜底行为 |
| :--- | :--- | :--- |
| **LLM 推理** | 有效 `LLM_API_KEY` -> OpenAI 兼容接口 | 自动降级为 `MockLLMClient`，支持完整对话、HITL 与攻略合成 |
| **地理与路径** | 有效 `AMAP_API_KEY` -> 高德 MCP（含无坐标列表项详情补全） | 降级为内置 **6 城真值 Mock 库**（北京/杭州/成都/西安/厦门/上海）及 Haversine 通勤回退 |
| **多日气象** | 免费免 Key **Open-Meteo**（16 天预报 + 远期气候带） | 异常或超出预报窗降级为月度气候/Mock 天气并标低置信度 |
| **联网搜索** | `Bocha` -> `Tavily` -> `DuckDuckGo` | 超时（默认 3s）或异常时自动熔断降级至本地检索摘要 |
| **前端地图** | 高德 JS API 2.0（景点/餐饮/酒店分型 DOM Marker & InfoWindow） | 无 Key（`fallback_no_key`）或 SDK 异常（`fallback_error`）自动切换带 `cos(lat)` 校正的交互式 SVG 拓扑图 |

---

## REST API 与可恢复 SSE 协议

除 `GET /api/v1/health` 外，所有 `/api/v1` 接口均需携带请求头 `X-User-Id` 用于归属隔离与偏好绑定。

### 核心接口列表

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `GET` | `/api/v1/health` | 返回 LLM / 高德 / 气象 / 搜索有效模式、缓存命中率及启动期恢复的残留任务数 |
| `POST` | `/api/v1/trips/chat/stream` | 发起新行程或现有行程续聊/微调（返回 SSE 流与 `X-Thread-Id`/`X-Run-Id`；并发冲突返回 `409`） |
| `POST` | `/api/v1/trips/{thread_id}/resume/stream` | 提交 HITL #1 / #2 `confirm` 或 `revise` 载荷恢复后台运行并返回 SSE 流 |
| `GET` | `/api/v1/trips/{thread_id}/runs/{run_id}/events` | 传 `?after={seq}&format=auto\|sse\|json` 补拉断线丢失事件或续接实时 SSE 流 |
| `POST` | `/api/v1/trips/{thread_id}/runs/{run_id}/cancel` | 中止活跃任务并等待运行锁释放（Checkpoint 保持在上一已提交节点） |
| `GET` | `/api/v1/trips` | 按更新时间倒序列出当前用户的全部历史行程（含 `parent_thread_id`） |
| `GET` | `/api/v1/trips/{thread_id}` | 恢复行程详情、历史消息、待处理 HITL 上下文与最新方案 |
| `DELETE` | `/api/v1/trips/{thread_id}` | 中止活跃运行并级联删除 `app.db` 与 `checkpoints.db` 中的全部关联数据 |
| `PATCH` | `/api/v1/trips/{thread_id}/origin` | 一键补填/更新出发城市，重算城际大交通建议并可选写入用户偏好 |
| `GET` | `/api/v1/trips/{thread_id}/traces` | 获取全部 Run 的执行 Trace 与多基线优化对比数据 |
| `GET` / `PUT` / `DELETE` | `/api/v1/profile/preferences` | 读取、更新或清空当前用户的长期偏好记忆画像 |

### SSE 事件契约

- `run_started` / `heartbeat`（`seq: null`，每 15s） / `node_update` / `hitl_interrupt`（`hitl1` 或 `hitl2`） / `token_delta` / `itinerary_updated` / `trace_completed` / `error` / `run_cancelled`。
- 前端通过 `fetch + ReadableStream` 与 `TextDecoder(..., { stream: true })` 解析 SSE 帧，按单 `run_id` 内递增 `seq` 去重，并在非正常 EOF 时指数退避调用 `events?after={lastSeq}` 与 `GET /trips/{thread_id}` 快照对账。

---

## 离线评测结果（L1 Real Measured Data）

L1 评测套件（[eval/l1_cases.json](eval/l1_cases.json) 与 [eval/run_l1_eval.py](eval/run_l1_eval.py)）无需任何外部 LLM 费用，覆盖 **6 座城市、22 个测试场景**（包含 21 个可行场景、1 个刻意构造的不可行冲突场景与 5 个局部修改回归场景），在同等真实锚定站点下与 `Recall Order` 及 `Nearest-Neighbor Greedy` 两个基线对比。

### 复现命令（在 `backend/` 目录下运行）

```powershell
.\.venv\Scripts\python.exe ..\eval\run_l1_eval.py
# 可选：导出 Markdown 或 JSON 报表
.\.venv\Scripts\python.exe ..\eval\run_l1_eval.py --output ..\eval\l1_report.md
```

### 实测汇总指标

| 评测指标 | 实测结果 | 目标门禁 |
| :--- | :--- | :--- |
| 场景总量（可行 / 不可行 / 局部修改） | `22`（`21` / `1` / `5`） | `>= 20` |
| 覆盖城市 | 上海、北京、厦门、成都、杭州、西安 | 6 城 |
| 行程站点真实锚定率（`Itinerary Grounded Rate`） | `100.00%` | `== 100.00%` |
| 可行场景硬约束零违约率（`Feasible Zero-Violation Rate`） | `100.00% (21/21)` | `>= 95.00%` |
| 核心景点通勤耗时节省 vs `Greedy`（18 同锚点场景 / 全 21 可行） | `+5.36%`（`277.8` vs `296.7 min`）/ `+1.26%` | `>= 0.00%` |
| 核心景点通勤耗时节省 vs `Recall`（18 同锚点场景 / 全 21 可行） | `+0.66%`（`277.8` vs `280.3 min`）/ `-2.45%` | `> 0.00%` |
| 全行程平均总通勤 / 单站均值 | `318.1 min` / `35.90 min/stop` | 同步披露 |
| 局部修改意图达成率（`Edit Intent Fulfillment Rate`） | `100.00%` | `>= 95.00%` |
| 局部修改零回归率（`Edit Zero-Regression Rate`） | `100.00%` | `>= 95.00%` |
| 求解器耗时（Avg / P95 / Max） | `126.90` / `190.88` / `229.71 ms` | `P95 < 500.00 ms` |

---

## L2 端到端自动 HITL 与多基线对比评测

L2 评测套件（[eval/l2_cases.json](eval/l2_cases.json) 与 [eval/run_l2_eval.py](eval/run_l2_eval.py)）通过自动 HITL 驱动器跑通完整的 `LangGraph` 状态机（含 Entry A / B 入口、自定义 POI 拦截与零额外 LLM 恢复、局部修改冻结天保护、`restart_trip` 血缘追溯与超纲地区拦截），并支持真实 `DeepSeek` 下的 `Pure LLM End-to-End` 双口径对比与 `LLM-as-a-Judge` 盲审。

### 复现命令（在 `backend/` 目录下运行）

```powershell
# 1) 全量 22 场景离线门禁模式（零外部 API 费用，--strict 校验全部核心门禁）
.\.venv\Scripts\python.exe ..\eval\run_l2_eval.py --mode mock --json-out ..\eval\reports\l2_mock_report.json --md-out ..\eval\reports\l2_mock_report.md --strict

# 2) 真实 DeepSeek + 高德 MCP 代表性子集对比评测（含低并发节流、Pure LLM 双口径对比与 LLM-as-a-Judge）
.\.venv\Scripts\python.exe ..\eval\run_l2_eval.py --mode live --live-subset --live-amap-concurrency 1 --case-delay-seconds 1.5 --compare-pure-llm --judge --json-out ..\eval\reports\l2_live_report.json --md-out ..\eval\reports\l2_live_report.md
```

- 完整 Mock 报告：[eval/reports/l2_mock_report.md](eval/reports/l2_mock_report.md)
- 完整 Live 报告：[eval/reports/l2_live_report.md](eval/reports/l2_live_report.md)

### 1. L2 Mock 全量实测汇总（22 Cases，`--strict` 通过）

| 评测指标 | 实测结果 | 目标门禁 |
| :--- | :--- | :--- |
| 用例总量 / 通过 / 失败 | `22 / 22 / 0`（`100.00%`） | `100.00%` |
| 覆盖城市 | 上海、东京、北京、厦门、成都、曼谷、杭州、西安（8 城） | `>= 6 城` |
| 行程站点真实锚定率（`Itinerary Grounded Rate`） | `100.00%`（召回锚定率 `84.13%`） | `== 100.00%` |
| 可行场景硬约束零违约率（19 可行用例） | `100.00%` | `>= 95.00%` |
| 局部修改（5 用例）意图达成 / 零回归 / 冻结天保留 | `100.00%` / `100.00%` / `100.00%` | `>= 95%` / `>= 95%` / `== 100%` |
| 自定义无效 POI 零重复 LLM 恢复 / 重开血缘 / 越界拦截 | `True` / `True` / `True` | `True` / `True` / `True` |
| 端到端耗时（Avg / P95 / Max） | `714.39 / 1258.17 / 1391.67 ms` | 同步披露 |
| 总 Token / 缓存命中率 / 并行加速比 | `40749` / `14.12%` / `2.26x` | 同步披露 |

### 2. L2 Live 代表性子集实测与多基线对比（`deepseek-chat` + 高德 MCP）

> 实测配置：`mode=live`、`live_amap_concurrency=1`、`case_delay_seconds=1.5`、`llm_model=deepseek-chat`，观测数据源 `llm=live` / `map=amap_mcp` / `weather=open_meteo` / `search=duckduckgo`；覆盖 `--live-subset` 全部 **5 个 `entry_a_*` 代表性用例**（北京、杭州、成都、西安、厦门；不含 `edit_cases`、`restart_trip` 与 `unsupported_region`，对应未测子集维度在报告中准确输出为 `N/A`）。

| 评测维度 | 指标 | 实测结果 |
| :--- | :--- | :--- |
| **TripAgent Live** | 用例通过率（Passed / Total） | `20.00%`（`1 / 5` 通过；`L2-01` 通过，`L2-02`~`L2-04` 缺失必游 POI，`L2-05` 单日景点总时长超 `relaxed` 上限） |
| **TripAgent Live** | 行程真实锚定率 / 召回锚定率 | `100.00%` / `78.28%` |
| **TripAgent Live** | 可行零违约率 / Zero-Dup-LLM 验证 | `80.00%`（`5` 可行用例中 `4/5` 零 Error 违约；仅 `L2-04` 含 `2` 项 `MUST_VISIT_MISSING`）/ `True` |
| **TripAgent Live** | 未覆盖子集维度（局部修改 / 重开血缘 / 越界拦截） | `N/A` / `N/A` / `N/A` |
| **TripAgent Live** | 耗时（Avg / P95 / Max）与并行加速 | `40559.23 / 48615.85 / 50061.73 ms` · `2.18x`（Tokens `23944`，缓存命中 `3.73%`） |
| **Pure LLM 基线** | 对比状态（OK / Error） | `5 / 0`（`5/5` 全部成功完成实体对齐与对比） |
| **Pure LLM 基线** | 平均幻觉率 / 真实对齐率 / 零违约率 | `22.88%` / `77.12%` / `20.00%` |
| **同集合再优化** | 有效对比用例平均核心通勤节省（5 cases） | **`24.22%`**（Pure LLM 单站均值 `42.02 min` vs TripAgent `45.08 min`） |
| **同集合再优化** | 累计消除硬约束 Error 违约数 | **`18` 项** |
| **LLM-as-a-Judge** | 盲审胜负与均分（5/5 已评） | **TripAgent `4` 胜 / Pure LLM `1` 胜 / `0` 平**（平均分 **`3.25` vs `2.75`**） |

> **Live 实测说明与外部限流观察**：启用评测期节流参数（`--live-amap-concurrency 1 --case-delay-seconds 1.5`）后，召回真实锚定率由并发压测时的 `35.28%` 提升至 `78.28%`，`Pure LLM` 基线亦达到 `5/5` 完整比对；但高德个人 Key 仍存在间歇 `CUQPS_HAS_EXCEEDED_THE_LIMIT` 限流且 DuckDuckGo 存在超时熔断，导致 `L2-02`~`L2-04` 缺失部分必游 POI、`L2-05` 宽松节奏单日景点超时。即便如此，Neuro-Symbolic 架构仍保证了 **100.00%** 行程站点真实锚定与 **80.00%** 可行用例零硬约束违约，并在同集合再优化中累计消除 **18** 项硬约束错误违约、节省 **24.22%** 核心通勤耗时。

---

## 交付路线图与当前状态

总设计规格参见 [2026-12-03-trip-agent-redesign-design.md](docs/superpowers/specs/2026-12-03-trip-agent-redesign-design.md)。

| 阶段 | 状态 | 内容概览与实施计划 |
| :--- | :---: | :--- |
| **Phase 1 — 模型与多源工具层** | 已完成 | `TripIntent`/`TripRequest` 拆分、Open-Meteo、多源搜索链、高德 MCP + 6 城 Mock、测试隔离（[Phase 1 Plan](docs/superpowers/plans/2026-12-03-phase1-models-and-tools.md)） |
| **Phase 2 — 时空优化引擎与 L1 评测** | 已完成 | K-Medoids + 2-Swap 分天、TSPTW、餐次 Top-3 插入、返程衔接、Critic 修复与 L1 22 用例评测（[Phase 2 Plan](docs/superpowers/plans/2026-12-04-phase2-optimizer-and-eval.md)） |
| **Phase 3 — LangGraph 状态机与记忆** | 已完成 | `TripAgentGraph`、双断点幂等 HITL、并行 Fan-out、`restart_trip` 子线程、异步记忆提取与 `TraceCollector`（[Phase 3 Plan](docs/superpowers/plans/2026-12-06-phase3-langgraph-hitl-and-memory.md)） |
| **Phase 4A — FastAPI 可恢复 SSE 服务** | 已完成 | `/api/v1` REST/SSE、匿名用户隔离、`409` 并发锁、心跳、`events?after=seq` 补拉与取消（[Phase 4A Plan](docs/superpowers/plans/2026-12-07-phase4a-fastapi-sse-service.md)） |
| **Phase 4B — Vue 3 双栏工作台** | 已完成 | Vite + Vue 3 + Tailwind v4 工作台、高德 2.0 + 真实坐标 SVG 拓扑降级图（原 P2 提前落地）、3 Tab 与偏好/Trace 双抽屉（[Phase 4B Plan](docs/superpowers/plans/2026-12-07-phase4b-vue3-workbench.md)） |
| **Phase 5 — L2 评测与可选增强** | 已完成 | 自动 HITL 驱动器、22 用例 L2 Mock (`--strict` 22/22)、真实 DeepSeek vs `Pure LLM` 双口径对比与 `LLM-as-a-Judge` 评测及实测报告同步（[Phase 5 Plan](docs/superpowers/plans/2026-12-08-phase5-l2-eval-and-polish.md)） |
