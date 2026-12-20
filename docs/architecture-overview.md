# TripAgent 2.0 项目功能与架构全景文档

> **文档目的**：提供 TripAgent 2.0 的一站式系统视图，涵盖设计理念、整体分层、LangGraph 编排状态机、神经符号确定性优化内核、前后端工程结构、API 与 SSE 流式协议、存储模型、外部源降级链及质量门禁体系。

---

## 1. 项目定位与核心设计理念

TripAgent 2.0 是一款面向中国国内旅行规划的 **Neuro-Symbolic（神经符号双引擎）交互式多智能体工作台**。系统通过严格划分大语言模型（LLM）、真实物理世界数据源与确定性运筹优化算法的职责边界，从根本上解决纯大模型规划常见的“虚假地点、营业时间冲突、跨城折返与预算失真”问题：

| 计算范式 | 负责模块 | 核心职责 |
| :--- | :--- | :--- |
| **Neural（大语言模型）** | `agent/`、`llm/`、`memory/` | 意图路由（新规划 / 微调 / 重开 / 澄清 / 咨询 / 境外拦截）、目的地推荐、别名自主改写重试、从搜索结果中提炼攻略/餐厅/酒店、硬约束冲突协商选项生成、行程叙事合成、用户长期偏好抽取 |
| **Grounding（真实世界锚定）** | `mcp_client/`、`tools/` | 高德官方 Streamable HTTP MCP 检索、坐标/营业时间/闭馆日锚定与路网通勤测距；Open-Meteo 16 天气象预报；博查 / Tavily / DuckDuckGo 多源联网搜索（小红书/抖音口碑攻略、携程酒店榜）；6 城离线真值 Mock 库 |
| **Symbolic（确定性优化内核）** | `optimizer/` | 平衡 K-Medoids + 2-Swap 空间聚类分天、精确 TSPTW 时间窗路径求解、酒店质心排序与连锁加权、午晚餐 Top-3 顺路插入、硬约束 Critic 审查、最多 2 轮定向局部修复（`local_repair`）与增量重算（`apply_partial_replan`） |

---

## 2. 总体系统分层架构

```mermaid
flowchart TB
    subgraph FE["前端工作台层 (Vue 3 + TypeScript + Tailwind CSS v4)"]
        COVER["Cover 首屏输入与示例引导"]
        TOP["TopBar 模式徽章与抽屉入口 (历史行程 / 偏好档案 / 执行追踪)"]
        CHAT["ChatPanel 对话流 + HITL #1 / #2 / 冲突协商卡片 + Worker 进度条"]
        MAP["ItineraryMap 全景地图 (高德 JS API 2.0 / 真实坐标 SVG 拓扑降级)"]
        TABS["三详情页签 (TimelineTab 每日时间轴 / LogisticsTab 交通住宿 / OptimizationTab 优化对比)"]
    end

    subgraph API["后端运行时与接口层 (FastAPI + Uvicorn 单进程)"]
        REST["REST 接口 (/api/v1/health, /trips, /profile/preferences)"]
        SSE["SSE 流式推送与断点续接 (POST stream + GET events?after=seq + 15s 心跳)"]
        GUARD["X-User-Id 零登录多用户隔离 + 原子并发抢锁 (409 RUN_IN_PROGRESS)"]
    end

    subgraph AGENT["LangGraph 智能体编排层 (TripAgentGraph)"]
        ENTRY["入口路由 + 多轮澄清 + 气象窗口建议"]
        FANOUT["并行召回 Workers (worker_pois / worker_hotels / worker_restaurants)"]
        HITL["双阶段 HITL + 不可行冲突协商中断 (AsyncSqliteSaver 持久化断点)"]
        OBS["TraceCollector 节点耗时/并行加速比/缓存命中率 + 协程隔离 Token 统计"]
        MEM["异步长期偏好抽取 (不阻塞 SSE 完成)"]
    end

    subgraph OPT["确定性时空优化内核 (optimizer)"]
        CLU["空间聚类分天 (平衡 K-Medoids + 2-Swap)"]
        ANCHOR["酒店质心排序 (携程评分口碑 + 连锁加权, 隔离高德原分)"]
        TSPTW["精确 TSPTW 排序 + 餐次 Top-3 插入 + 90 分钟返程枢纽缓冲"]
        CRITIC["置信度分级 Critic 审查 + 2 轮定向局部修复 + 增量微调"]
    end

    subgraph INFRA["外部能力降级链与三库持久化层"]
        LLM["LLM 客户端 (DeepSeek OpenAI 兼容 / MockLLMClient)"]
        MCP["地图服务 (高德 Streamable HTTP MCP / 6 城真值 Mock)"]
        WEA["多日气象 (Open-Meteo 16 天预报 / 高德天气 / Mock)"]
        SEARCH["联网搜索 (博查 -> Tavily -> DuckDuckGo -> 离线 Mock)"]
        DB["SQLite WAL 三库 (app.db 业务事件 / checkpoints.db 断点 / cache.db 缓存)"]
    end

    FE -->|"fetch + ReadableStream / REST (X-User-Id)"| API
    API --> AGENT
    AGENT --> OPT
    AGENT --> INFRA
    OPT --> MCP
    API --> DB
    INFRA --> DB
```

---

## 3. 核心业务功能全景

### 3.1 智能入口路由与多轮自然语言澄清
入口节点 `load_memory_and_route`（[nodes_entry.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_entry.py)）结合用户长期偏好档案与会话上下文，将请求路由至六种模式之一：
- `new_trip`：新规划流程，支持已指定城市直进并查天气，也支持模糊方向（如“暖和的海边城市玩 3 天”）进入 2～3 城候选比选。
- `partial_replan`：对已完成行程执行增量微调（如加减景点、换交通方式、调节奏/预算/日期），尽量保留未受影响天次。
- `restart_trip`：当用户在既有行程中更换目的地、总天数或整体出发日期时，创建关联子线程（`parent_thread_id`）保留原行程历史只读不覆盖。
- `clarify`：当无明确目的地且缺失天数、预算、出行方式等关键条件时，追问 1～2 句收敛需求，达到 **2 轮上限** 后强制收敛进入 `new_trip`。
- `general_qa`：纯旅行常识咨询，直接流式回答。
- `unsupported_region`：境外目的地请求，礼貌告知专注中国大陆与港澳台行程并推荐境内平替。

### 3.2 三类人机协同断点（HITL + 冲突协商）
基于 LangGraph `AsyncSqliteSaver` 原生 `interrupt()` 实现可跨请求恢复的幂等中断机制：
1. **HITL #1（方向与日期确认 `hitl1_wait`）**：展示 2～3 个候选城市、推荐出行日期窗口（附 Open-Meteo 16 天预报与气候置信等级）以及出发地，支持用户确认、切换城市或自然语言补充修订。
2. **HITL #2（景点 / 酒店 / 忌口确认 `hitl2_wait`）**：展示候选 POI、按携程评分与连锁品牌排序的酒店列表及饮食偏好。支持按域修订（`revise_scope` 仅重新触发对应 Worker）与用户输入自定义想去景点（经 `validate_custom_pois` 严格做高德地理校验，未对齐时回退断点提示修正）。
3. **硬约束冲突协商（`conflict_mediator` -> `conflict_wait`）**：当闭馆日、超载必去景点或返程时间冲突经 2 轮 `local_repair` 仍无法自动消除（`repair_exhausted=True` 或存在 `error` 级违约）时，LLM 结合具体冲突原因生成 2～3 个可执行妥协方案（如顺延出发日避开周一闭馆、剔除/替换冲突景点等），也允许用户选择 `keep_as_is` 诚实保留告警继续出单。

### 3.3 多源并行召回与 Agent 化检索机制
在 `dispatch_workers` 阶段通过 LangGraph `Send` 并发启动三个领域 Worker（[nodes_workers.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_workers.py)），再由 `pool_merger`（`defer=True`）汇总：

| Worker | 核心流程与 Agent 化增强 |
| :--- | :--- |
| **`worker_pois`** | 结合高德 MCP 与小红书/抖音口碑攻略召回景点；对必去景点或核心候选若遇别名/网红俗称（如“小冰岛”“小瑞士”）对齐失败，触发**最多 2 轮自主改写重试**；若有效景点不足以支撑天数，自动补足景区避免“空天/自由活动”。 |
| **`worker_hotels`** | **以携程（Ctrip）评分、口碑榜与参考房价为第一优先级**：联网搜携程榜并由 LLM 抽取 `CandidateHotelList`（配合邻近窗口摘要正则兜底提取 `ctrip_price_cny`，标记 `price_source="ctrip_reference"` 并无条件覆盖高德价格，原高德价留存 `raw_metadata["amap_cost_cny"]`），高德仅做坐标/地址锚定与携程无价格时的兜底（高德原评分隔离标记为 `rating_source="amap"`）；结合 `detect_chain_hotel_brand` 识别主流连锁酒店，候选不足 6 家时按每晚参考预算分档用连锁品牌词补齐。同时生成携带 `countryId=1`、`cityId`、`optionId`、`searchWord`、`searchType=CT`、`directSearch=1`、`old=1` 的**新版携程直达查价链接**（冷门城市自动前置城市名兜底）与高德定位链接。 |
| **`worker_restaurants`** | 检索当地小红书/抖音热门餐厅与地道必吃美食，与高德餐饮 POI 锚定后交由优化器按忌口过滤并插入每日午/晚餐窗口。 |
| **`pool_merger`** | 对三路结果去重并记录来源标签；结合真实城市机场校验与城际距离生成 `LogisticsAdvice`（高铁/航班/自驾建议），排除无机场城市误推航班；对距离景点重心超过 6 km 的情形自动补充周边连锁酒店。 |

### 3.4 确定性时空优化内核与 Critic 修复闭环
由 [engine.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/optimizer/engine.py) 统一调度：
- **空间分天聚类**（[clustering.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/optimizer/clustering.py)）：基于节奏容量上限（`relaxed`/`balanced`/`intensive`）执行平衡 K-Medoids + 2-Swap 空间交换聚类，并融合天气适宜度（雨天自动倾向室内馆）。
- **精确 TSPTW 求解**（[tsptw.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/optimizer/tsptw.py)）：在营业时间窗、闭馆星期、游览时长约束下求解每日最优游览序列，并为最后一天预留返程枢纽 `90` 分钟缓冲（`_RETURN_BUFFER_MIN = 90`）。
- **酒店质心排序**（[hotel_anchor.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/optimizer/hotel_anchor.py)）：综合景点加权质心距离、每晚预算贴合度、**携程评分与口碑加分**以及 **知名连锁品牌加分**（`chain_bonus = -1.5`），`rating_source=="amap"` 的酒店忽略高德评分按中性 `4.0` 计分。
- **餐次插入**（[meals.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/optimizer/meals.py)）：在 `LUNCH_WINDOW` 与 `DINNER_WINDOW` 时段从餐饮候选池按顺路程度 Top-3 插入推荐餐厅。
- **硬约束 Critic 与基线对照**：[critic.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/optimizer/critic.py) 负责闭馆日、时间窗越界、超预算与返程超时等违约审查；[engine.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/optimizer/engine.py)（`compute_baselines`）在同一景点集合与耗时矩阵上计算 `recall_order`（原始召回顺序）与 `greedy_nearest_neighbor` 基线及其违约数，用于效率与可行性对比展示。

---

## 4. LangGraph 状态机与全节点映射

主图在 [graph.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/graph.py) 中编译（共 24 个图节点）：

```mermaid
flowchart TD
    START(["START"]) --> LMR["load_memory_and_route"]
    LMR -->|"general_qa / unsupported"| GR["general_responder"] --> END1(["END"])
    LMR -->|"clarify (<=2 轮)"| CR["clarify_responder"] --> END2(["END"])
    LMR -->|"restart_trip"| MR["mark_restart"] --> END3(["END"])
    LMR -->|"partial_replan"| DP["delta_planner"]
    LMR -->|"new_trip"| DWA["destination_weather_advisor"]

    DWA -->|"需确认/推荐城市"| H1["hitl1_wait (中断)"]
    DWA -->|"明确单城直进"| DW["dispatch_workers"]
    H1 --> AH1["apply_hitl1_decision"]
    AH1 -->|"继续微调"| DWA
    AH1 -->|"确认方向与日期"| DW

    DW --> WP["worker_pois (Send)"]
    DW --> WH["worker_hotels (Send)"]
    DW --> WR["worker_restaurants (Send)"]
    WP --> PM["pool_merger (defer)"]
    WH --> PM
    WR --> PM

    PM --> H2["hitl2_wait (中断)"]
    H2 -->|"revise 局部修订"| RR["revise_router"] --> DW
    H2 -->|"confirm 确认"| VCP["validate_custom_pois"]
    VCP -->|"自定义 POI 无效"| H2
    VCP -->|"校验通过"| OPT["spatio_temporal_optimizer"]

    DP -->|"需增补POI"| DF["delta_fetch"] --> OPT
    DP -->|"无需外调"| OPT

    OPT --> CRIT["hard_constraint_critic"]
    CRIT -->|"repair_rounds < 2 且可自动修复"| LR["local_repair"] --> OPT
    CRIT -->|"仍存在 error 或修复耗尽"| CM["conflict_mediator"]
    CRIT -->|"无阻断冲突"| SYN["synthesizer (流式合成)"]

    CM -->|"生成折中方案"| CW["conflict_wait (中断)"]
    CM -->|"无需或直通"| SYN
    CW --> ACR["apply_conflict_resolution"]
    ACR -->|"apply_patch 重算"| OPT
    ACR -->|"keep_as_is"| SYN
    SYN --> END4(["END"])
```

### 节点源码与职责速查表

| 节点名 | 所在模块 | 核心职责 |
| :--- | :--- | :--- |
| `load_memory_and_route` | [nodes_entry.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_entry.py) | 加载 `UserPreferences`、识别六类意图与多轮澄清收敛 |
| `clarify_responder` / `general_responder` / `mark_restart` | [nodes_entry.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_entry.py) | 处理追问澄清、问答与境外拒答、会话分叉重置 |
| `destination_weather_advisor` / `hitl1_wait` / `apply_hitl1_decision` | [nodes_entry.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_entry.py) | 推荐城市与日期气象窗口、触发 HITL #1 中断及状态写入 |
| `dispatch_workers` / `worker_pois` / `worker_hotels` / `worker_restaurants` / `pool_merger` | [nodes_workers.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_workers.py) | 并行 Send 召回三类实体（含别名改写、携程连锁酒店优先与城际校验）及汇总 |
| `hitl2_wait` / `revise_router` / `validate_custom_pois` | [nodes_workers.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_workers.py) | HITL #2 中断、按 `revise_scope` 定向重查与自定义 POI 高德强校验 |
| `delta_planner` / `delta_fetch` | [nodes_plan_synth.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_plan_synth.py) | 增量微调意图解析（`EditPatch`）与差量候选检索 |
| `spatio_temporal_optimizer` / `hard_constraint_critic` / `local_repair` | [nodes_plan_synth.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_plan_synth.py) | 调用确定性引擎计算日程、违约审查与 2 轮局部修复 |
| `conflict_mediator` / `conflict_wait` / `apply_conflict_resolution` | [nodes_plan_synth.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_plan_synth.py) | 无解硬约束方案协商、第 3 类冲突中断及补丁回写重算 |
| `synthesizer` | [nodes_plan_synth.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_plan_synth.py) | 流式生成旅行日志 Markdown 攻略，并在完成后异步触发偏好提取 |

---

## 5. 后端 API、SSE 实时协议与三库存储设计

后端采用单进程 FastAPI（[app.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/api/app.py)）+ 后台任务调度器 `RunManager`（[run_manager.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/api/run_manager.py)）。所有业务接口通过请求头 **`X-User-Id`** 强制鉴权隔离。

### 5.1 REST 与 SSE 接口清单

| 分类 | 方法与路径 | 说明 |
| :--- | :--- | :--- |
| **元数据与健康** | `GET /api/v1/health` | 返回服务健康度、各外部数据源有效模式、缓存命中率及前端公开高德 JS Key |
| **偏好档案** | `GET /api/v1/profile/preferences`<br>`PUT /api/v1/profile/preferences`<br>`DELETE /api/v1/profile/preferences`<br>`POST /api/v1/profile/preferences/reset` | 查询、更新与重置当前匿名用户的长期旅行偏好 |
| **行程管理** | `GET /api/v1/trips`<br>`GET /api/v1/trips/{thread_id}`<br>`DELETE /api/v1/trips/{thread_id}`（兼容 `POST .../delete`） | 分页查询用户行程、获取完整行程/消息历史与可恢复状态、级联删除隐私数据 |
| **交通重算与追踪** | `PATCH /api/v1/trips/{thread_id}/origin`（兼容 `POST`）<br>`GET /api/v1/trips/{thread_id}/traces` | 修改出发城市即时重算城际大交通建议；查询节点执行耗时与 Token 追踪摘要 |
| **SSE 对话与恢复** | `POST /api/v1/trips/chat/stream`<br>`POST /api/v1/trips/{thread_id}/resume/stream` | 建流前完成鉴权与原子抢锁并返回实时 SSE（携带 `X-Thread-Id` / `X-Run-Id` 头） |
| **断线续传与取消** | `GET /api/v1/trips/{thread_id}/runs/{run_id}/events?after={seq}`<br>`POST /api/v1/trips/{thread_id}/runs/{run_id}/cancel` | 支持按 `seq` 增量补拉 JSON 或无缝转为 SSE 实时订阅；协同终止运行中任务 |

**统一错误码契约**：`401 MISSING_USER_ID`、`403 TRIP_ACCESS_DENIED`、`404 TRIP_NOT_FOUND` / `RUN_NOT_FOUND`、`409 RUN_IN_PROGRESS` / `INVALID_HITL_STATE`。

### 5.2 SSE 实时断线续接机制（[sse.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/api/sse.py)）
- 后台任务独立于客户端 HTTP 连接寿命运行，即便客户端断网或刷新页面，图执行仍继续并在 `run_events` 落盘单调递增 `seq` 事件。
- 每隔 `15s`（`SSE_HEARTBEAT_SECONDS`）输出一条不落盘的 `event: heartbeat`（`seq: null`）防止网关断开长连接。
- 客户端断线重连通过 `GET .../events?after={lastSeq}` 补拉缺口并无缝续接实时事件流，保证不丢帧、不重复。

### 5.3 SQLite WAL 三库存储设计

| 数据库文件 | 管理模块 | 核心存储内容 |
| :--- | :--- | :--- |
| **`app.db`** | [app_db.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/storage/app_db.py) | 五张核心业务表：**`trips`**（线程索引、状态、原子 `active_run_id`、最新 `latest_itinerary_json`）、**`run_events`**（`UNIQUE(run_id, seq)` SSE 事件流水）、**`user_preferences`**（用户偏好档案）、**`run_traces`**（全链路追踪摘要）、**`trip_messages`**（持久化对话消息）；另预留 `auth_accounts` 扩展表。 |
| **`checkpoints.db`** | [checkpointer.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/storage/checkpointer.py) | LangGraph `AsyncSqliteSaver` 原生状态快照，注册白名单模型 `AGENT_STATE_MODELS` 实现安全的 HITL 跨断点反序列化。 |
| **`cache.db`** | [cache.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/core/cache.py) | 按外部模块区分的缓存条目（地图 POI 检索、测距矩阵、气象预报、联网搜索），记录命中/未命中统计并通过 `/api/v1/health` 暴露。 |

---

## 6. 前端界面架构与安全/性能红线

前端以“**纸本旅行日志（Paper Travel Journal）**”为视觉风格，核心状态集中由组合式函数 [useTripWorkspace.ts](file:///d:/Code/Projects/trip-agent/frontend/src/composables/useTripWorkspace.ts) 管理。

### 6.1 页面与组件树

| 区域 | 核心组件 | 职责 |
| :--- | :--- | :--- |
| **全局顶栏与抽屉** | [TopBar.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/TopBar.vue)、[TripHistoryDrawer.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/TripHistoryDrawer.vue)、[PreferencesDrawer.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/PreferencesDrawer.vue)、[TraceDrawer.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/TraceDrawer.vue) | 展示运行模式印章（LLM / 地图 / 天气 / 搜索）；管理历史行程切换/子线程标识/删除、用户长期偏好配置、节点耗时及并行加速比追踪 |
| **首屏与对话协同区** | [Cover.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/Cover.vue)、[ChatPanel.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/ChatPanel.vue)、[WorkerProgressCard.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/WorkerProgressCard.vue)、[Hitl1Card.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/Hitl1Card.vue)、[Hitl2Card.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/Hitl2Card.vue)、[ConflictMediationCard.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/ConflictMediationCard.vue) | 引导页快速开局；SSE 流式输出与三路 Worker 并发动画；内联呈现 HITL #1/#2、硬约束冲突协商卡（含携程评分/连锁品牌徽章/屏蔽高德原生分、携程查价直达与高德定位双链） |
| **右侧地图与行程视图** | [ItineraryMap.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/ItineraryMap.vue)、[ItineraryHeader.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/ItineraryHeader.vue)、[DayStrip.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/DayStrip.vue)、[TimelineTab.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/TimelineTab.vue)、[LogisticsTab.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/LogisticsTab.vue)、[OptimizationTab.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/OptimizationTab.vue) | 自动加载高德 JS 2.0（或无 Key 自动降级为真实坐标 SVG 拓扑图）；分日时间线、小红书/抖音口碑推荐标签、城际出行与携程酒店票据、TSPTW vs Recall/Greedy 基线与违约对照 |
| **安全基础组件与工具** | [SafeMarkdown.vue](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/SafeMarkdown.vue)、[safeRender.ts](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/utils/safeRender.ts)、[sse.ts](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/api/sse.ts)、[amapLoader.ts](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/utils/amapLoader.ts)、`components/ui/*` | 纯 VNode Markdown 渲染、`sanitizeExternalUrl` 协议白名单、`buildCtripHotelUrl` / `upgradeCtripUrlIfNeeded` 新旧链接兼容升级、基于 `fetch + ReadableStream` 的 POST SSE 解析器 |

### 6.2 前端工程红线
1. **零 XSS 注入面**：严禁使用 `v-html` 或 `innerHTML`，Markdown 与外部链接全部由 `SafeMarkdown` + `safeRender.ts` 构建纯 Vue VNode 并校验 `http:`/`https:` 协议。
2. **标准 POST SSE 传输**：严禁使用原生的只支持 GET 的 `EventSource`，统一使用 [sse.ts](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/api/sse.ts) 的 `fetch + ReadableStream` 携带 `X-User-Id` 解析事件并支持中断恢复。
3. **流畅交互性能**：侧边与底部收起折叠使用 GPU `transform` 与 `v-show` 保活，避免长攻略 Markdown 反复挂载卸载引起的卡顿。

---

## 7. 技术栈、外部集成降级链与配置部署

### 7.1 核心技术栈（依据 `pyproject.toml` & `package.json`）

| 端别 | 技术栈 |
| :--- | :--- |
| **后端** | Python `>=3.11`、FastAPI `>=0.115.0`、Uvicorn `>=0.32.0`、Pydantic v2 `>=2.9.0`、Pydantic-Settings `>=2.6.0`、LangGraph `>=1.0.0`、`langgraph-checkpoint-sqlite>=2.0.0`、MCP `>=1.6.0`、`openai>=1.55.0`、`aiosqlite>=0.20.0`、`httpx>=0.27.0`、`numpy>=2.1.0`、`tavily-python>=0.5.0`、`ddgs>=9.0.0` |
| **前端** | Vue `^3.5.13`、TypeScript `^5.7.2`、Vite `^6.0.5`、`vue-tsc ^2.2.0`、Tailwind CSS `^4.3.5`、`lucide-vue-next ^1.0.0`、Vitest `^5.1.2` + `@vue/test-utils ^2.6.0` |

### 7.2 多源外部能力自动降级链（零 Key 亦可全链路运行）

| 能力模块 | 默认 `auto` 优先级与降级策略 | 对应模块 |
| :--- | :--- | :--- |
| **LLM** | 配置有效 `LLM_API_KEY` -> OpenAI 兼容接口（默认 DeepSeek `https://api.deepseek.com/v1`）；未配置 -> `MockLLMClient` | [llm/client.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/llm/client.py)、[mock_client.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/llm/mock_client.py) |
| **地图与测距** | 配置 `AMAP_API_KEY` -> 高德 Streamable HTTP MCP（`https://mcp.amap.com/mcp`，并发受 `AMAP_MAX_CONCURRENCY` 限流保护）；未配置/熔断 -> 6 城真值 `MockMapProvider`（北京/杭州/成都/西安/厦门/上海），测距兜底球面公式 | [mcp_client/amap_mcp.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/mcp_client/amap_mcp.py)、[service.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/mcp_client/service.py) |
| **多日气象** | Open-Meteo 免费 16 天预报（免 Key） -> 高德天气 -> 离线 Mock | [tools/weather.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/tools/weather.py) |
| **联网搜索** | 博查（`BOCHA_API_KEY`） -> Tavily（`TAVILY_API_KEY`） -> DuckDuckGo（超时熔断，无自编幻觉） -> 离线 `MockSearchProvider`（按城精准匹配防串味） | [tools/search.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/tools/search.py) |

### 7.3 启动与容器部署
- **本地开发**：
  - 后端环境自检与启动：在 `backend/` 下激活虚拟环境运行 `python scripts/check_setup.py`，随后执行 `uvicorn trip_agent.main:app --host 127.0.0.1 --port 8000`（强制单进程 `workers=1` 确保 SQLite 与内存运行锁安全）。
  - 前端开发服务：在 `frontend/` 执行 `npm run dev`（默认端口 `5173`，CORS 白名单已在 [config.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/core/config.py) 默认放行）。
- **Docker Compose 生产部署**（[docker-compose.yml](file:///d:/Code/Projects/PyProjects/trip-agent/docker-compose.yml)）：
  - `backend` 容器挂载 `./deploy/data:/app/data` 持久化三库（`app.db`、`checkpoints.db`、`cache.db`），并通过 `/api/v1/health` 执行健康检查。
  - `web` Nginx 容器依赖 `backend` 健康后启动并暴露 `${WEB_PORT:-80}:80` 服务。

---

## 8. 仓库目录导航与质量门禁

```text
trip-agent/
├── backend/
│   ├── pyproject.toml                   # 后端依赖、pytest / ruff 规范配置
│   ├── scripts/check_setup.py           # 环境与外部源连通性自检
│   ├── src/trip_agent/
│   │   ├── main.py                      # Uvicorn 单进程入口
│   │   ├── core/                        # Settings 配置、日志、SQLiteCache
│   │   ├── schemas/models.py            # 核心领域模型 (TripRequest/GroundedPOI/TripItinerary 等)
│   │   ├── llm/                         # OpenAI 兼容客户端与 MockLLMClient
│   │   ├── mcp_client/                  # 高德 MCP、连锁品牌识别、携程 URL 构造、6 城 Mock 真值
│   │   ├── tools/                       # 博查/Tavily/DDG 搜索、Open-Meteo 天气、日期解析
│   │   ├── optimizer/                   # clustering / hotel_anchor / meals / tsptw / critic / engine
│   │   ├── memory/                      # 异步偏好抽取与合并
│   │   ├── observability/               # TraceCollector 全链路跟踪
│   │   ├── storage/                     # AppDatabase 五表与 AsyncSqliteSaver
│   │   ├── agent/                       # state / graph / nodes_entry / nodes_workers / nodes_plan_synth
│   │   └── api/                         # FastAPI app / RunManager / SSE / REST 路由
│   └── tests/                           # 34 个测试模块（单元、并发、SSE、QA 回归与评测）
├── frontend/
│   ├── src/api/                         # HTTP client 与 SSE 流解析
│   ├── src/composables/                 # useTripWorkspace 全局状态驱动
│   ├── src/components/                  # 页面主卡片、抽屉、地图、Tab 与 UI 原子组件
│   ├── src/types/api.ts                 # 前后端契约 TypeScript 定义
│   └── src/utils/                       # safeRender / amapLoader / userId
├── eval/                                # L1 (22 场景) 与 L2 多基线离线/在线评测脚本及报告
├── deploy/                              # 一键部署脚本
├── docs/                                # 规格设计、QA 测试报告、架构全景文档
└── docker-compose.yml                   # 前后端联合容器编排
```

### 质量门禁基线

| 门禁项 | 验证命令 | 最新验证结果 |
| :--- | :--- | :--- |
| **后端代码规范与 Lint** | `.\.venv\Scripts\python.exe -m ruff format --check src tests` & `ruff check src tests` | **86 files** 格式合规，`All checks passed!` |
| **后端全量测试** | `.\.venv\Scripts\python.exe -m pytest -q`（排除 `live`） | **278 passed**（零失败、零跳过） |
| **L1 多基线离线评测** | `.\backend\.venv\Scripts\python.exe eval\run_l1_eval.py` | 22 场景（6 城）**100% Grounded**、Feasible 零违约 **100% (21/21)**、Core Saved vs Recall **+4.77%**（基线含 15 处冲突） / vs Greedy **+5.03%**（基线含 12 处冲突）、P95 延迟 **159.34 ms** |
| **L2 端到端评测（Mock）** | `.\backend\.venv\Scripts\python.exe eval\run_l2_eval.py --mode mock`（见 [l2_mock_report.md](file:///d:/Code/Projects/PyProjects/trip-agent/eval/reports/l2_mock_report.md)） | **22/22 通过（100%）**、Feasible 零违约 **100% (19/19)**、局部编辑意图/零回归/冻结天 **100%**、并行加速比 **2.26x**、P95 延迟 **1258.17 ms** |
| **L2 端到端评测（Live 基线存档）** | `eval/reports/l2_live_report.md`（真实 DeepSeek + 高德 MCP 5 场景历史基线：[l2_live_report.md](file:///d:/Code/Projects/PyProjects/trip-agent/eval/reports/l2_live_report.md)） | **1/5 通过（20%）**、Grounded **100%** vs Pure LLM **77.12%**（幻觉率 22.88%）、零违约 **80%**（消除 18 处 Error 违约）、LLM-as-a-Judge **4 胜 1 负**（3.25 vs 2.75）、P95 延迟 **48.6 s**、缓存命中 **3.73%**；该历史存档暴露的必去景点别名未锚定（灵隐寺/大熊猫基地/兵马俑）及 `relaxed` 超 330 分钟问题已在本轮 P0 修复，后续可重跑 Live 复测 |
| **前端单测与类型构建** | `npm test` & `npm run build` | Vitest **5 files / 72 tests passed**；`vue-tsc --noEmit && vite build` 通过 |
| **前端静态安全扫描** | 扫描 `src/` 非测试 `.ts/.vue` 的 `v-html=` / `innerHTML` / `new EventSource` | `SECURITY_SCAN_ZERO_HITS`（零命中） |

---

## 9. 已知限制与演进路线

### 当前已知限制
1. **单进程部署边界**：当前依赖单进程 FastAPI 内存 `RunManager` 锁与本地 SQLite WAL 文件（`workers=1`），不直接支持多副本水平扩展。
2. **离线 Mock 覆盖边界**：无外部 Key 的纯离线 Mock 地图真值仅内置 **北京、杭州、成都、西安、厦门、上海** 6 城；扩展至其他国内城市需配置 `AMAP_API_KEY`。
3. **口碑/评分数据来源性质**：携程酒店推荐与小红书/抖音餐厅摘要均通过联网搜索摘要 + LLM 抽取 + 高德实体校验获得（非直连商业私有 API），携程查价链接直接跳转携程搜索列表页，实时房价以携程页面为准。
4. **Live 链路实测待复跑**：历史 L2 Live 评测报告（`2026-12-08` 存档，P95 延迟 48.6 s）尚未在接入 P0 必去通道、容量硬约束、HITL #1 预取与快模型路由后于外部 Key 环境下重新采样。

### 后续演进路线
- **已落地（P0 核心效果）**：Recall 基线回归原始召回顺序与违约对照展示、必去景点独立别名锚定通道与 HITL #2 标红告警、全节奏容量硬约束与未安排备选景点前后端透出及一键替换、HITL #1 预取、快模型结构化提取、城市+类别缓存键归一及骨架先行流式推送。
- **中期（P1 架构与安全）**：TOPTW/ALNS 联合建模替代三段式分解、API 按 IP/`X-User-Id` 限流与配额熔断、VCR/Cassette 形态可复现 L2-replay 评测集、OpenTelemetry / Langfuse 追踪导出，以及多实例扩展路线（`langgraph-checkpoint-postgres` + Redis 锁与事件流）。
- **远期（P2 产品体验）**：地图拖拽跨天重排、ICS 日历/只读分享导出、出发前动态复查与多城市联程规划。
