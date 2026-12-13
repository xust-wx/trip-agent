# TripAgent 2.0 上线质量评估与缺陷测试报告（QA Test Report）

---

## 1. 测试概览与执行摘要

### 1.1 基本信息

| 项目维度 | 详情 |
| :--- | :--- |
| **被测系统** | TripAgent 2.0（Neuro-Symbolic 多智能体交互式旅行规划工作台） |
| **线上入口地址** | `https://www.modelscope.cn/studios/fengyuyulai/trip-agent` |
| **实际承载 Origin** | `https://fengyuyulai-trip-agent.ms.show`（通过创空间 `iframe` 与 `studio_token` 承载） |
| **线上运行模式实测** | `llm: live` · `amap: amap_mcp` · `weather: open_meteo` · `search: duckduckgo` · 地图视图：`fallback_no_key`（SVG 拓扑降级） |
| **测试执行时间** | 2026-12-10 |
| **测试方法与范围** | ① 线上浏览器端到端黑盒与 UI 实测（TC-01 ~ TC-06）<br>② 线上 HTTP API 与部署配置探针<br>③ 前后端与容器配置源码级白盒审计及本地内存边界复现<br>④ 自动化回归测试与静态检查基线复核 |

### 1.2 自动化测试与静态检查基线

| 检查套件 | 执行命令 | 实测结果 | 覆盖范围说明 |
| :--- | :--- | :--- | :--- |
| **后端单元测试与回归** | `.\.venv\Scripts\python.exe -m pytest -q` | **235 passed**（70.37s） | `pyproject.toml` 默认 `-m 'not live'` 离线回归 |
| **后端代码规范检查** | `.\.venv\Scripts\python.exe -m ruff check src tests scripts ..\eval` | **All checks passed**（0 errors） | 源码、测试、脚本与评测套件 |
| **前端单元测试** | `npm test -- --run`（Vitest v5.1.2） | **5 test files / 48 passed**（2.31s） | SSE 解析、工作台状态机、HITL 卡片、地图、Tab/抽屉 |

### 1.3 总体质量评估结论

- **综合质量评级**：**有条件可演示，存在生产阻断缺陷（建议优先热修 P0 与 P1 后对外推广）**
- **核心优势验证**：
  - 线上核心规划主干链路（`HITL #1 → 3 路并行 Workers → HITL #2 → 确定性优化 → 流式攻略合成`）可完整跑通；
  - 前后端 XSS 防护严谨（纯 VNode 渲染、零 `v-html`、外链协议白名单校验），安全探针 `<img src=x onerror=...>` 实测被完全实体转义；
  - 离线 Mock 回归门禁覆盖完善（后端 235 + 前端 48 项全通过）。
- **突出风险**：
  1. **线上网关兼容阻断（P0）**：ModelScope Studio 边缘网关拦截 `DELETE` 与 `PATCH` HTTP 方法（均返回 `HTTP 403`），导致线上**删除历史行程、恢复默认偏好、补全/修改出发城市**三大功能全量不可用；
  2. **前后端交互与计算失真（P1）**：刷新后非新建行程的用户提问丢失、费用预估漏算整段酒店费、HITL #2 忌口回显与校验失败重置状态；
  3. **真实外部源适配瑕疵（P2）**：高德 POI 召回将附属「停车场」排入核心景点、`SafeMarkdown` 对真实 LLM 输出的多级标题/表格/引用大面积源码泄露、优化对比双口径柱状图视觉倒挂、390px 移动端地图标题与按钮重叠。

---

## 2. 缺陷统计与快速索引

### 2.1 按严重程度与模块分布

| 严重程度 | 定义 | 数量 | 涉及模块分布 |
| :---: | :--- | :---: | :--- |
| **P0（阻断级）** | 线上核心功能完全不可用或部署环境阻断 | **1** | 生产网关 / API 路由方法兼容（1） |
| **P1（高危级）** | 核心数据丢失、金额/状态计算严重错误、资源泄露或并发锁竞态 | **6** | Agent/消息持久化（1）、前端费用计算（1）、HITL 状态交互（2）、后端并发/连接管理（2） |
| **P2（中危级）** | 实体精度异常、大面积渲染缺陷、口径矛盾、配置隐患或输入校验缺失 | **11** | MCP/搜索降级（2）、前端渲染与布局（3）、SPA 部署（1）、Agent/API 逻辑与校验（5） |
| **P3（低危级）** | 交互体验瑕疵、容器运维规范与边缘状态细节 | **5** | 前端交互与超时（2）、Dockerfile/运维（1）、后端边缘状态（2） |
| **合计** | — | **23** | 线上实测证实 11 项，本地复现 3 项（含交叉），纯白盒审计 10 项 |

### 2.2 缺陷总览索引表

| 缺陷 ID | 级别 | 发现方式 | 简述 | 关键位置 |
| :--- | :---: | :--- | :--- | :--- |
| [BUG-001](#bug-001) | **P0** | 线上实测 + API 探针 | ModelScope 网关拦截 `DELETE`/`PATCH` 返回 403，三大功能线上瘫痪 | `routes_trips.py`, `routes_meta.py`, `client.ts` |
| [BUG-002](#bug-002) | **P1** | 线上实测 + 白盒审计 | 非 `new_trip` 消息不落盘且仅返最后一条回复，刷新后对话残缺 | `nodes_entry.py`, `routes_trips.py` |
| [BUG-003](#bug-003) | **P1** | 线上实测 + 白盒审计 | 「出行与住宿」合计预估漏算酒店费，人均预算对比口径错误 | `LogisticsTab.vue`, `engine.py` |
| [BUG-004](#bug-004) | **P1** | 线上实测 + 本地验证 | HITL #2 忌口未预选、无法取消，且校验失败重置景点/酒店勾选 | `Hitl2Card.vue`, `nodes_workers.py` |
| [BUG-005](#bug-005) | **P1** | 白盒审计 | `hitl_interrupt` 早于释放运行锁推送，快速确认触发 `409` 竞态 | `graph.py`, `useTripWorkspace.ts` |
| [BUG-006](#bug-006) | **P1** | 白盒审计 | `AMapWeatherProvider` 每次新建 `MapService` 不关闭导致 MCP 连接泄露 | `weather.py` |
| [BUG-007](#bug-007) | **P1** | 白盒审计 | `AMapMCPProvider` 无调用超时、`aclose()` 无锁竞态与公交空路线伪成功 | `amap_mcp.py` |
| [BUG-008](#bug-008) | **P2** | 线上实测 + 白盒定位 | 附属「停车场」被当作核心游览景点排入行程（`pois=3/18`） | `service.py`, `nodes_workers.py` |
| [BUG-009](#bug-009) | **P2** | 线上实测 + 白盒审计 | `SafeMarkdown` 不支持 `####`/表格/引用/分隔线且破坏加粗链接 | `safeRender.ts` |
| [BUG-010](#bug-010) | **P2** | 线上实测 + 白盒审计 | 「优化对比」双口径混用：显示节省 0% 但柱状图大幅反超基线 | `OptimizationTab.vue`, `engine.py` |
| [BUG-011](#bug-011) | **P2** | 线上实测 + 白盒定位 | 移动端 390px 地图标题与天数按钮重叠；参考来源出现「纯文本来源」占位 | `ItineraryMap.vue`, `engine.py`, `TimelineTab.vue` |
| [BUG-012](#bug-012) | **P2** | 线上实测 + API 探针 | SPA 对缺失 `/assets/*` 返回 `200 text/html` 无缓存头；前端高德 Key 编译期固化 | `app.py`, `Dockerfile` |
| [BUG-013](#bug-013) | **P2** | 本地复现 + 白盒审计 | HITL #2 取消全部系统景点仅填自定义景点时，后端反向全选推荐池 | `nodes_workers.py`, `Hitl2Card.vue` |
| [BUG-014](#bug-014) | **P2** | 白盒审计 | 入口 B 切换推荐城市时日期窗口未联动，且缺少天数输入控件 | `nodes_entry.py`, `Hitl1Card.vue` |
| [BUG-015](#bug-015) | **P2** | API 探针 + 本地验证 | API 缺字符串/数组上限与 `inf`/`nan` 校验；生产默认暴露 `/docs` | `schemas.py`, `app.py` |
| [BUG-016](#bug-016) | **P2** | 白盒审计 | `PATCH /origin` 未同步 Checkpointer（后续微调回滚）且非原子锁校验 | `routes_trips.py` |
| [BUG-017](#bug-017) | **P2** | 白盒审计 | `SearchService` 未实现多源降级链；`restart_trip` 切换未清消息气泡 | `search.py`, `useTripWorkspace.ts` |
| [BUG-018](#bug-018) | **P2** | 白盒审计 | Live 模式不支持城市回退暴露「离线 Mock」文案；同城出发仍算 ¥450/人 | `nodes_entry.py`, `nodes_workers.py` |
| [BUG-019](#bug-019) | **P3** | 线上实测 + 白盒审计 | 点击地图酒店 `H` 锚点强制将视角重置为「全部天数」 | `ItineraryMap.vue` |
| [BUG-020](#bug-020) | **P3** | 线上实测 + 白盒审计 | 删除行程无二次确认且抽屉缺 `ESC` 关闭；流式输出锁死底部滚动条 | `TripHistoryDrawer.vue`, `ChatPanel.vue` |
| [BUG-021](#bug-021) | **P3** | 白盒审计 | `Dockerfile` 写死 `APP_PORT=7860` 屏蔽 `PORT` 且 root 运行 + `chmod 777` | `Dockerfile`, `main.py` |
| [BUG-022](#bug-022) | **P3** | 白盒审计 | `cancel_run` 查无运行返 200、过期事件仅启动清理、天气缓存键缺日期等 | `run_manager.py`, `app.py`, `weather.py`, `graph.py` |
| [BUG-023](#bug-023) | **P3** | 白盒审计 | `amapLoader.ts` 缺加载超时保护；境外关键词子串匹配易误伤国内推荐 | `amapLoader.ts`, `nodes_entry.py` |

---

## 3. 线上环境实测执行记录

### 3.1 浏览器 E2E 测试执行矩阵（目标：`https://fengyuyulai-trip-agent.ms.show`）

> **跨站 iframe 沙箱观察**：访问主入口 `https://www.modelscope.cn/studios/fengyuyulai/trip-agent` 时，实际应用运行在 `<iframe id="iFrameResizer0" src="https://fengyuyulai-trip-agent.ms.show?...">` 中；受浏览器跨站子帧安全策略限制，测试随后直接顶层导航至经 `www.modelscope.cn` 签发 `studio_token` 的真实应用 Origin `https://fengyuyulai-trip-agent.ms.show` 完成全流程验证。

| 用例编号 | 测试场景 | 判定 | 关键实测观测与证据 |
| :--- | :--- | :---: | :--- |
| **TC-01** | 首页加载与部署运行模式检查 | **PASS** | 应用标题 `TripAgent · 智能旅行规划工作台`；胶囊显示 `实时在线模式`（`LLM 实时` / `高德 amap_mcp` / `天气 open_meteo` / `搜索 duckduckgo`）；地图默认切换 SVG 拓扑；无应用侧 Console/Network 错误 |
| **TC-02** | 境外拦截与刷新持久化验证 | **PARTIAL FAIL** | 发送 `帮我规划东京 3 天美食之旅`，准确识别 `route=unsupported_region, dest=东京` 并流式推荐成都、广州、西安；**刷新页面后仅恢复助手回复，用户提问气泡丢失**（→ BUG-002） |
| **TC-03** | 核心规划全链路（HITL #1 → Workers → HITL #2 → 校验拦截 → 合成） | **PARTIAL FAIL** | ① HITL #1 正常展示 3 个窗口（12/14~16 85分精准预报等）；<br>② Workers 3 路完成：`pois=3/18 (6.67s)` / `hotels=4 (1.87s)` / `restaurants=9 (4.29s)`；<br>③ HITL #2 中「不吃辣」未预选（`aria-pressed="false"`），第 1 个推荐景点为「浙江省博物馆孤山馆区内部地面停车场」；<br>④ 取消第 1 个景点（2/3）并提交 `火星环形山游乐园` 触发校验失败后，**已取消的景点被强制恢复全选（3/3）**（→ BUG-004、BUG-008） |
| **TC-04** | 行程结果、地图、3 Tab、抽屉与响应式（390×844） | **PARTIAL FAIL** | ① 攻略正文中 `####`、`---`、`>`、`|---|` 表格全部源码泄露（→ BUG-009）；<br>② 切第 1 天后点酒店 `H` 跳回「全部天数」（→ BUG-019）；<br>③ 时间轴参考来源显示 `参考来源 1 · 纯文本来源`（→ BUG-011）；<br>④ 出行与住宿「合计预估」仅 `¥190`（漏算 ¥220/晚 住宿费）（→ BUG-003）；填入 `上海` 提交触发 **`PATCH` HTTP 403**（→ BUG-001）；<br>⑤ 优化对比显示 `节省 0%（对比基线 123 分钟）`，柱状图却为 `205 分钟 vs 123 分钟`（→ BUG-010）；<br>⑥ 运行观测抽屉正常（Run `730046d3...`, `17448.28 ms`, `3984 tokens`）；<br>⑦ `390×844` 移动端地图头部标题与天数按钮重叠遮挡（→ BUG-011） |
| **TC-05** | XSS 安全探针验证 | **PASS** | 发送 `<img src=x onerror="window.__xss=1"> 你好，请介绍西湖`，按 `general_qa` 回复，DOM 中 `<img>` 注入数为 `0`，文本安全转义为 `&lt;img ...&gt;`，无 Console 报错 |
| **TC-06** | 删除历史行程与重置偏好 | **FAIL** | 点击删除无二次确认弹窗且 `DELETE /api/v1/trips/...` 返回 **`HTTP 403`**（→ BUG-001、BUG-020）；点击偏好「恢复默认」同样因 `DELETE` 返回 **`HTTP 403`**，前端直接显示原始 JSON 报错 |

### 3.2 线上 HTTP API 与部署配置探针记录

| 探针请求 | 预期结果 | 实测结果 | 判定与对应缺陷 |
| :--- | :--- | :--- | :---: |
| `GET /api/v1/health` | `200 OK` | `200 application/json`，`modes={llm:live, amap:amap_mcp, weather:open_meteo, search:duckduckgo}`，`map` 缓存 `27/248 (10.89%)` | PASS |
| `GET /api/v1/trips`（无 `X-User-Id`） | `401 MISSING_USER_ID` | `401 Unauthorized` (`application/json`) | PASS |
| `GET /docs` & `GET /openapi.json` | 生产关闭或受保护 | **均返回 `200 OK`**，完整暴露 Swagger UI 与 OpenAPI Schema | FAIL（→ BUG-015） |
| `GET /assets/nonexistent-qa-test.js` | `404 Not Found` | **返回 `200 text/html`**（回退至 `index.html`），且 JS 资源响应头无 `Cache-Control` | FAIL（→ BUG-012） |
| `PUT /api/v1/profile/preferences`（5000 字符 `origin_city`） | `422` 超长拦截 | **返回 `200 OK`** 原样入库并回显 5201 字节响应（随后已用 `PUT {}` 重置） | FAIL（→ BUG-015） |
| `PUT /api/v1/profile/preferences`（`budget_cny: -10`） | `422` | `422` 校验拒绝 | PASS |
| `DELETE /api/v1/profile/preferences` | `200 OK` | **返回 `403 AccessDenied`**（`"unauthorized method 'DELETE'"`） | FAIL（→ BUG-001） |
| `PATCH /api/v1/trips/nonexistent-qa-id/origin` | `404 TRIP_NOT_FOUND` | **返回 `403 Forbidden`**（`"Code": 10010101007` / 浏览器同源返回 `AccessDenied: unauthorized method 'PATCH'`） | FAIL（→ BUG-001） |

---

## 4. 详细缺陷清单

---

### P0 阻断级缺陷

<a id="bug-001"></a>
#### BUG-001 [P0]：ModelScope Studio 边缘网关拦截 `DELETE` 与 `PATCH` 方法，导致线上三大核心功能全量瘫痪

- **分类**：生产部署 / 网络网关兼容性 / 前端错误处理
- **发现方式**：线上 E2E 实测（TC-04、TC-06）+ CLI API 探针实证
- **关联位置**：
  - [routes_trips.py#L80-L146](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/api/routes_trips.py#L80-L146)
  - [routes_meta.py#L74-L81](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/api/routes_meta.py#L74-L81)
  - [client.ts#L162-L215](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/api/client.ts#L162-L215)
  - [App.vue#L109-L135](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/App.vue#L109-L135)
- **问题描述**：
  ModelScope Studio（`*.ms.show`）外层反向代理/WAF 网关拦截了 `DELETE` 与 `PATCH` 请求，导致线上用户无法删除历史行程、无法恢复默认偏好、也无法在「出行与住宿」Tab 补全或修改出发城市。此外，前端直接透传后端/网关原始 JSON 字符串作为报错提示，且删除行程时的顶部错误横幅被左侧 `z-50` 抽屉遮挡不可见。
- **复现步骤**：
  1. 在线上生成任意行程后，打开「出行与住宿」Tab，输入出发城市 `上海` 并点击「确认出发地」（触发 `PATCH /api/v1/trips/{thread_id}/origin`）；
  2. 打开「历史行程」抽屉点击删除图标（触发 `DELETE /api/v1/trips/{thread_id}`）；
  3. 打开「偏好设置」抽屉点击「恢复默认」（触发 `DELETE /api/v1/profile/preferences`）。
- **实际结果 vs 预期结果**：
  - **实际结果**：3 个请求均被边缘网关拦截返回 **`HTTP 403`**：
    - `PATCH`（浏览器同源）：`{"RequestId":"e378649b-32f4-4a71-96d4-6f821eaa37f6","Code":"AccessDenied","Message":"unauthorized method 'PATCH'"}`（直接 `curl` 访问另触发 `{"Code":10010101007,"Message":"当前接口不支持通过SDK Token直接访问..."}`）
    - `DELETE /trips/...`：`{"RequestId":"c9ccddc1-e05f-4723-86dc-5a3ce9d271b9","Code":"AccessDenied","Message":"unauthorized method 'DELETE'"}`
    - `DELETE /profile/preferences`：`{"RequestId":"a4569e22-5618-4600-bd62-2488fb04ef7c","Code":"AccessDenied","Message":"unauthorized method 'DELETE'"}`
    - 界面直接打印原始 JSON 字符串，且 `App.vue` 顶部横幅被 `TripHistoryDrawer` 遮盖。
  - **预期结果**：在所有受支持部署环境中，删除行程、重置偏好、修改出发地均正常执行并返回结构化 JSON。
- **根因分析**：
  云托管空间（阿里云/ModelScope Studio 网关）虽然在 CORS 预检头中声称允许 `PUT, GET, POST, DELETE, PATCH, OPTIONS`，但实际路由/WAF 层仅将 `GET`、`POST`、`PUT` 正常透传至后端容器。后端 API 强依赖 `DELETE`/`PATCH` 动词且无 `POST` 降级路由或方法覆写中间件。
- **修复建议**：
  1. **服务端兼容**：在 `routes_trips.py` 与 `routes_meta.py` 新增 `POST` 别名端点（如 `POST /api/v1/trips/{thread_id}/delete`、`POST /api/v1/trips/{thread_id}/origin`、`POST /api/v1/profile/preferences/reset`），或在 ASGI 层添加轻量 `X-HTTP-Method-Override` 中间件（将带该头的 `POST` 转发为 `DELETE`/`PATCH`）；
  2. **前端适配**：`client.ts` 中 `deleteTrip`、`updateTripOrigin`、`deletePreferences` 改用 `POST` 兼容路径（保留 `DELETE`/`PATCH` 供外部 REST 调用）；
  3. **错误 UI**：在 `TripHistoryDrawer.vue` 内部展示删除报错，并将非业务格式的网关 JSON 报错映射为可读中文提示。

---

### P1 高危级缺陷

<a id="bug-002"></a>
#### BUG-002 [P1]：非 `new_trip` 用户消息未持久化且多轮助手回复丢失，刷新页面后对话记录残缺

- **分类**：后端状态机 / 会话恢复 API
- **发现方式**：线上 E2E 实测（TC-02）+ 白盒代码审计双重证实
- **关联位置**：
  - [nodes_entry.py#L254-L259](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_entry.py#L254-L259)
  - [routes_trips.py#L54-L60](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/api/routes_trips.py#L54-L60)
  - [graph.py#L613-L620](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/graph.py#L613-L620)
- **问题描述**：
  1. `load_memory_and_route` 节点仅在 `route == "new_trip"` 时才把 `user_message` 写入 `committed_user_messages`，导致 `unsupported_region`（境外拦截）、`general_qa`（常识问答）及 `partial_replan`（局部微调）的用户提问全部未存入 Checkpoint；
  2. `GET /api/v1/trips/{thread_id}` 在构建 `messages` 时，只把所有 `committed_user_messages` 依次塞入列表后，在末尾仅追加一条最新的 `response_text`（`general_reply` 或 `summary_markdown`），既丢失历史多轮助手回复，又导致消息顺序在多轮对话后完全错位。
- **复现步骤**：
  1. 发送一条境外规划请求 `帮我规划东京 3 天美食之旅`（`route=unsupported_region`）；
  2. 收到系统国内城市推荐回复后，按 F5 刷新整个页面。
- **实际结果 vs 预期结果**：
  - **实际结果**：线上实测刷新并恢复会话 `ae4a3eb3f80e47c5818048c15f3da523` 后，对话区仅恢复助手推荐文本，**用户原始提问「帮我规划东京 3 天美食之旅」彻底消失**。若进行了多轮局部微调或追问，同样只剩首次提问和最后一次回复。
  - **预期结果**：所有路由分支的用户消息与每轮助手回复均按时间顺序完整持久化并在刷新后无损恢复。
- **根因分析**：
  状态机以扁平的 `committed_user_messages: list[str]` 与单一标量 `general_reply` / `summary_markdown` 存储对话，缺少按轮次配对的完整消息流记录。
- **修复建议**：
  在 `TripGraphState`（或 `app.db` 新增 `trip_messages` 表）中按 `(role, content, run_id, created_at)` 持久化完整对话流水；`nodes_entry.py` 对全部分支统一记录用户消息，并在各回复节点落盘助手消息，使 `GET /api/v1/trips/{thread_id}` 返回真实时序历史。

<a id="bug-003"></a>
#### BUG-003 [P1]：「出行与住宿」Tab 费用预估严重漏算酒店住宿费，且人均预算对比口径错误

- **分类**：前后端费用汇总逻辑 / 预算展示
- **发现方式**：线上 E2E 实测（TC-04）+ 白盒代码审计双重证实
- **关联位置**：
  - [LogisticsTab.vue#L79-L89](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/LogisticsTab.vue#L79-L89)
  - [LogisticsTab.vue#L448-L459](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/LogisticsTab.vue#L448-L459)
  - [engine.py#L440-L441](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/optimizer/engine.py#L440-L441)
  - [critic.py#L125-L186](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/optimizer/critic.py#L125-L186)
- **问题描述**：
  1. 后端 `_compute_day_cost` 计算 `day.estimated_cost_cny` 时显式传入 `hotel_anchor=None`（仅包含门票、餐饮与市内交通），而前端 `LogisticsTab.vue` 计算 `estimatedGrandTotal` 时仅把各天 `day.estimated_cost_cny` 与城际交通相加，导致**整段行程的住宿费用被完全遗漏**；
  2. 当 `budget_scope === 'per_person'` 且多人出行时，前端徽章直接将总预估与单人预算 `itinerary.request.budget_cny` 比较，未乘以 `traveler_count`。
- **复现步骤**：
  1. 生成 3 天 2 晚杭州行程，住宿锚点显示 `约 ¥220 / 晚参考`（2 晚合计约 ¥440）；
  2. 切换右侧「出行与住宿」Tab，查看「费用预估与可信度明细」右上角「合计预估」。
- **实际结果 vs 预期结果**：
  - **实际结果**：线上实测右上角「合计预估」仅显示 **`¥190`**（Day 1 `¥109` + Day 2 `¥3` + Day 3 `¥78`），比实际含住宿费（`¥190 + ¥440 = ¥630`）少算 440 元。这与后端 Critic 含酒店算出的 `BUDGET_EXCEEDED` 告警自相矛盾。
  - **预期结果**：合计预估应明确纳入 `hotel_anchor.estimated_cost_cny * max(0, days - 1) * ceil(traveler_count / 2)` 并单独展示住宿分项明细；人均预算口径应按 `budget_cny * traveler_count` 计算有效上限后再比较。
- **修复建议**：
  建议后端在 `ItineraryMetrics` 或 `TripItinerary` 中直接下发 `critic.estimate_trip_cost` 产出的 `CostBreakdown`（酒店、门票、餐饮、市内交通四项拆解），前端直接展示并保持前后端口径 100% 一致。

<a id="bug-004"></a>
#### BUG-004 [P1]：HITL #2 饮食忌口未预选、后端只增不减无法取消，且校验失败强制重置用户景点/酒店选择

- **分类**：HITL 人机协同交互 / 前后端状态同步
- **发现方式**：线上 E2E 实测（TC-03）+ 本地内存验证 + 白盒审计三重证实
- **关联位置**：
  - [Hitl2Card.vue#L47-L64](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/Hitl2Card.vue#L47-L64)
  - [nodes_workers.py#L782-L788](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_workers.py#L782-L788)
- **问题描述**：
  1. 前端 `Hitl2Card` 收到 `payload.dietary_options` 后未初始化选中状态 `selectedDietary`，导致用户在首轮输入中已声明的忌口显示为未激活态；且切换历史行程时未清空组件内部 `selectedDietary` 与 `extraDietaryTags`；
  2. 后端 `validate_custom_pois` 对 `dietary_restrictions` 执行 `_dedupe_strs(req.dietary_restrictions, decision.dietary_restrictions)` 并集操作，用户即使取消勾选也无法清除旧忌口；
  3. 当自定义 POI/酒店真值校验失败返回 `hitl2_wait` 时，前端 `watch(() => props.payload)` 无条件将 `selectedPoiIds` 重置为全部推荐景点、将 `selectedHotelId` 重置为默认酒店，覆盖用户此前辛苦勾选的结果。
- **复现步骤**：
  1. 发送 `杭州 3 天人文美食慢游，下周出发，不吃辣`，推进至 HITL #2；
  2. 观察「不吃辣」芯片状态；
  3. 取消勾选第 1 个景点（`已选 2 / 3`），填写无效自定义景点 `火星环形山游乐园` 提交，观察校验失败回退后的勾选状态。
- **实际结果 vs 预期结果**：
  - **实际结果**：线上实测「不吃辣」芯片 `aria-pressed="false"` 未激活；校验失败回跳后，`已选 2 / 3` 被强制重置回 **`已选 3 / 3`**（第 1 个景点重新变为 `checked=true`）。本地内存验证在 `validate_custom_pois` 中传入 `dietary_restrictions=[]`，输出仍保留 `['不吃辣', '素食']`。
  - **预期结果**：已有忌口默认激活且允许用户取消覆盖；校验失败回退时保留用户当前的景点、酒店与忌口勾选状态。
- **修复建议**：
  1. `Hitl2Card.vue` 在无 `validation_errors` 的新中断到来时初始化 `selectedDietary = [...(next.dietary_options ?? [])]` 并重置 `extraDietaryTags`，在 `validation_errors.length > 0` 时保留当前 `selectedPoiIds`、`selectedHotelId` 与 `selectedDietary`；
  2. `validate_custom_pois` 以用户本次确认提交的 `decision.dietary_restrictions` 作为最终值（而非并集叠加）。

<a id="bug-005"></a>
#### BUG-005 [P1]：SSE `hitl_interrupt` 事件早于数据库释放并发锁推送，触发快速确认 `409 RUN_IN_PROGRESS` 竞态

- **分类**：并发控制 / SSE 时序竞态
- **发现方式**：白盒代码审计
- **关联位置**：
  - [graph.py#L991-L1039](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/graph.py#L991-L1039)
  - [useTripWorkspace.ts#L276-L289](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/composables/useTripWorkspace.ts#L276-L289)
- **问题描述**：
  后端在 `_execute_and_handle_restart` 中，于 `L992` 先调用 `tracer.emit_event("hitl_interrupt", ...)` 将中断帧推送给前端订阅队列，随后在 `L1018` 才执行 `_persist_trace_and_release_lock()` 写入 `run_traces` 并释放 `trips.active_run_id` 锁。前端收到 `hitl_interrupt` 帧后立即把 `isStreaming` 置为 `false`，解锁「确认」按钮。
- **复现步骤**：
  1. 在 SQLite I/O 稍有延迟或自动化客户端监听到 `hitl_interrupt` 后立即调用 `POST /api/v1/trips/{thread_id}/resume/stream`；
  2. 此时后端尚未执行到 `release_run_lock`。
- **实际结果 vs 预期结果**：
  - **实际结果**：`prepare_resume_run` 调用 `acquire_run_lock` 失败，抛出 `409 RUN_IN_PROGRESS`。
  - **预期结果**：`hitl_interrupt` 事件应在数据库运行锁已释放、`status='waiting_hitl'` 已落盘后再向外推送。
- **修复建议**：
  调整 `graph.py` 执行顺序：先完成 `_persist_trace_and_release_lock` 释放锁并更新状态，再向 SSE 发射 `hitl_interrupt`（与 `trace_completed` 保持一致的安全次序）。

<a id="bug-006"></a>
#### BUG-006 [P1]：`AMapWeatherProvider` 每次调用新建 `MapService` 且从不关闭，存在 MCP 长连接与后台协程泄露

- **分类**：资源泄露 / 外部服务集成
- **发现方式**：白盒代码审计
- **关联位置**：
  - [weather.py#L298-L305](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/tools/weather.py#L298-L305)
- **问题描述**：
  `AMapWeatherProvider.get_forecast` 在每次被调用时（无论是 `WEATHER_MODE=amap` 还是 Open-Meteo 失败触发的 `_amap_fallback`）都会在函数内部直接实例化一个全新的 `MapService(settings=self.settings)`。在 `AMAP_MODE=mcp` 下，这会创建一条全新的 `AMapMCPProvider` 长连接与 `_owner_task` 后台协程，且方法返回后既未复用全局 `MapService`，也未调用 `await map_svc.provider.aclose()`。
- **实际结果 vs 预期结果**：
  - **实际结果**：每触发一次高德天气回退，就会在单进程 Uvicorn 内永久遗留一个孤立 MCP HTTP 长连接会话与守护协程，长期运行可能耗尽文件描述符或高德并发配额。
  - **预期结果**：复用应用生命周期级共享的 `MapService` 实例，或在局部创建时使用 `async with` / `try...finally: await aclose()` 确定性回收。
- **修复建议**：
  在 `AppContainer` / `TripSessionRunner` 中将已有的 `map_service` 注入 `WeatherService`，或在 `AMapWeatherProvider.get_forecast` 中对临时创建的 `provider` 执行 `aclose()`。

<a id="bug-007"></a>
#### BUG-007 [P1]：`AMapMCPProvider` 长连接重连并发竞态、无调用超时保护与公交空路线伪成功

- **分类**：MCP 客户端稳定性 / 路径矩阵鲁棒性
- **发现方式**：白盒代码审计
- **关联位置**：
  - [amap_mcp.py#L174-L236](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/mcp_client/amap_mcp.py#L174-L236)
  - [amap_mcp.py#L369-L390](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/mcp_client/amap_mcp.py#L369-L390)
- **问题描述**：
  1. `L174` 的 `await session.call_tool(...)` 没有任何 `asyncio.wait_for` 超时控制，远端 MCP 响应挂起时将永久阻塞单个 Run 的锁释放；
  2. `L232-L235` 当并发 3 路 Worker 或 `ground_candidates` 同时遇到单次网络异常时，各协程分别进入 `except Exception: await self.aclose()`，而 `aclose()` 未获取 `self._session_lock`，可能把另一个协程刚刚重建好的新 `_owner_task` 意外关闭；
  3. `L374-L387` 公交规划接口若因跨区、深夜或偏远地点返回 `transits: []`（`duration_s = 0, distance_m = 0`），代码未触发降级而是强行返回 `duration_min=1, distance_m=0`，使优化器误以为两点间只需 1 分钟通勤。
- **修复建议**：
  为 `call_tool` 增加合理单次超时（如 15s）；`aclose()` 内使用 `_session_lock` 且基于对象身份（或代数代号）仅关闭触发异常的旧会话；`get_route` 在 `transits` / `paths` 为空且距离超过步行阈值时显式降级为 `_estimate_leg`（Haversine 估算）。

---

### P2 中危级缺陷

<a id="bug-008"></a>
#### BUG-008 [P2]：高德真实 POI 召回率低且未过滤附属设施，「停车场」被排入核心景点行程

- **分类**：实体对齐与召回质量 / MCP 数据清洗
- **发现方式**：线上 E2E 实测（TC-03、TC-04）+ 白盒根因定位
- **关联位置**：
  - [service.py#L136-L173](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/mcp_client/service.py#L136-L173)
  - [service.py#L685-L764](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/mcp_client/service.py#L685-L764)
  - [nodes_workers.py#L374-L403](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_workers.py#L374-L403)
- **问题描述**：
  在真实高德 MCP 检索场景下（尤其联网搜索 DuckDuckGo 超时熔断时）：
  1. `worker_pois` 请求 LLM 召回 18 个景点，但线上实测最终仅对齐 3 个（`pois=3/18`，`POI 核验率 16.7%`）；
  2. 室内/缺额补齐调用 `search_category_pois(city, "scenic", keywords="博物馆"/"景点")` 时，高德 `maps_text_search` 常返回景区附属设施（停车场、售票处、出入口、游客中心、卫生间等），而 `infer_category` 未识别排除此类设施并返回 `fallback="scenic"`，导致非游览实体直接作为景点推荐并排入行程。
- **线上实测证据**：
  TC-03 杭州 3 日游 HITL #2 候选景点第 1 项即为 **`浙江省博物馆孤山馆区内部地面停车场`**，并被实际排入 Day 3 `09:33-11:33` 游览 2 小时；连合成后的攻略文本都主动警告「排程站点名称含『内部地面停车场』」。
- **修复建议**：
  在 `service.py` 的 `infer_category` / `search_category_pois` 及 `ground_candidate` 中增加附属设施黑名单过滤（如 `停车场`、`出入口`、`门`、`售票处`、`洗手间`/`公厕`、`快递`/`服务站`、`bus station` 等）及高德停车/交通设施 `typecode`（`1509xx` 停车场、`1507xx` 公交站等）拦截。

<a id="bug-009"></a>
#### BUG-009 [P2]：`SafeMarkdown` 语法覆盖严重不足且破坏加粗链接，导致真实 LLM 攻略大面积源码泄露

- **分类**：前端内容渲染 / UI 展示
- **发现方式**：线上 E2E 实测（TC-04）+ 白盒代码审计双重证实
- **关联位置**：
  - [safeRender.ts#L23-L132](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/utils/safeRender.ts#L23-L132)
- **问题描述**：
  `parseSafeMarkdownLines` 仅支持 `# ` / `## ` / `### `、`* ` / `- `、`1. ` 与纯行内 `**bold**`、`[label](url)`，而真实 `deepseek-chat` 生成的攻略高频使用 `####` 四级标题、`| col |` Markdown 表格、`>` 引用块、`---` 分隔线、行内代码 `` `code` ``、斜体 `*text*` 以及加粗包裹链接 `**[携程查实时房价](url)**`。其中 `BOLD_RE` 会把 `**[text](url)**` 当作纯粗体字符串吞掉，直接破坏可点击外链。
- **线上实测证据**：
  TC-04 左侧对话区与「每日时间轴」攻略摘要区原样显示大量未解析源码，实测样本包括：`#### 09:11–11:30 南宋御街（shopping）`、`---`、`> 说明：本指南严格依据确定性排程时间线...`、`| 日期 | 主题 | 总通勤 | 参考花费 | 核心站点 |`、`|---|---|---|---|---|`。
- **修复建议**：
  在保持纯 VNode（零 `v-html`）安全架构下扩展 `safeRender.ts` 与 `SafeMarkdown.vue`：支持 `####`~`######` 标题、`>` 引用块、`---` 分隔线、基础 GFM 表格、`code` 行内代码，以及 `**bold**` 内部嵌套 `[link](url)` 的递归行内解析。

<a id="bug-010"></a>
#### BUG-010 [P2]：「优化对比」Tab 通勤耗时双口径混用，产生“节省 0% 但柱状图反超基线 +66.7%”的视觉矛盾

- **分类**：前后端指标口径不一致 / 可视化展示
- **发现方式**：线上 E2E 实测（TC-04）+ 白盒代码审计双重证实
- **关联位置**：
  - [OptimizationTab.vue#L160-L239](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/OptimizationTab.vue#L160-L239)
  - [engine.py#L1262-L1288](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/optimizer/engine.py#L1262-L1288)
- **问题描述**：
  后端计算 `transit_saved_percent` 时采用**不含餐饮与中途返店**的核心景点通勤耗时 `attraction_transit_min`，而 `itinerary.metrics.total_transit_min` 统计的是**包含每日午晚餐绕行与全部接驳**的总通勤耗时。前端 `OptimizationTab.vue` 在顶部 KPI 卡片展示基于核心通勤的 `transit_saved_percent` 和 `baseline_transit_min`，却在下方柱状图和对比表中将含餐饮的 `total_transit_min` 直接与不含餐饮的基线并列。
- **线上实测证据**：
  TC-04 杭州 3 日游（每天 1 个景点 + 餐饮）实测：顶部 KPI 显示 **`通勤耗时节省 0%`（`对比基线 123 分钟`）**，而下方柱状图与对照表却显示 **`TripAgent 优化方案 205 分钟`** vs **`greedy_nearest_neighbor 123 分钟` / `recall_order 123 分钟`**，使评审与用户误以为优化后通勤反增 82 分钟。
- **修复建议**：
  在 `ItineraryMetrics` 中显式补充 `core_transit_min`（核心景点通勤耗时），在「优化对比」柱状图与基线表中统一使用同口径 `core_transit_min` 与基线比较，同时在指标注释或副卡片中单独披露「含餐饮接驳全日程总通勤耗时」。

<a id="bug-011"></a>
#### BUG-011 [P2]：移动端（390×844）全景地图头部重叠遮挡，且参考来源出现无意义占位项

- **分类**：前端响应式布局 / 数据展示细节
- **发现方式**：线上 E2E 实测（TC-04）+ 白盒根因定位
- **关联位置**：
  - [ItineraryMap.vue#L910-L985](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/ItineraryMap.vue#L910-L985)
  - [engine.py#L1654](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/optimizer/engine.py#L1654)
  - [engine.py#L1988](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/optimizer/engine.py#L1988)
  - [TimelineTab.vue#L53-L63](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/TimelineTab.vue#L53-L63)
- **问题描述**：
  1. `ItineraryMap.vue` 的 `<header>` 使用 `flex shrink-0 items-center justify-between` 且未启用 `flex-wrap`，在 390px 移动端视口下，左侧「全景路线地图」标题及模式副标题与右侧 `shrink-0` 天数筛选按钮组碰撞重叠；
  2. 当线上 DuckDuckGo 搜索超时熔断导致 `search_sources` 为空时，后端 `engine.py` 在 `L1654` / `L1988` 自动写入兜底条目 `[{"type": "map", "provider": "amap_mcp"}]`（既无 `title` 也无 `url`），被 `TimelineTab.vue` 兜底渲染为毫无信息量的 `参考来源 1 · 纯文本来源`。
- **线上实测证据**：
  TC-04 在 `390×844` 视口下实测确认地图头部标题与按钮明显重叠遮挡，图例栏横向溢出；「每日时间轴」底部参考来源区实测显示 `参考来源 1 · 纯文本来源`。
- **修复建议**：
  1. 地图头部改为 `flex-wrap`（或在 `<640px` 折行两排展示标题与天数药丸）；
  2. 后端兜底写入的 map 来源补齐可读 `title`（如 `"高德地图开放平台 POI 与路径规划数据"`）及 `url: "https://lbs.amap.com/"`（或前端过滤无标题纯内部标识条目）。

<a id="bug-012"></a>
#### BUG-012 [P2]：单容器 SPA 静态托管对缺失资源返回 `200 text/html` 无缓存头，且高德前端 JS Key 编译固化导致线上地图降级

- **分类**：单容器生产部署 / SPA 托管
- **发现方式**：线上 E2E 实测（TC-01、TC-04）+ CLI API 探针 + 白盒审计
- **关联位置**：
  - [app.py#L206-L238](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/api/app.py#L206-L238)
  - [Dockerfile#L5-L12](file:///d:/Code/Projects/PyProjects/trip-agent/Dockerfile#L5-L12)
  - [amapLoader.ts#L34-L45](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/utils/amapLoader.ts#L34-L45)
- **问题描述**：
  1. 与双容器 `frontend/nginx.conf`（对 `/assets/` 配置 30 天强缓存且 `try_files $uri =404`）不同，单容器 `app.py` 的 `serve_spa` 未隔离静态资源路径：访问不存在的 `/assets/xxx.js` 时回退返回 `200 text/html` 的 `index.html`（发布新版本旧 chunk 失效时将引发浏览器严格 MIME 报错白屏），且缺少 `Cache-Control` 策略；
  2. `Dockerfile` 仅通过构建期 `ARG VITE_AMAP_JS_KEY` 注入前端高德 JS Key，而 ModelScope Studio 等平台通过运行时 Secrets 注入环境变量，导致即使服务端已配置 `AMAP_API_KEY`，前端仍无法读取 Key 而固定降级为 SVG 拓扑图。
- **线上实测证据**：
  `GET /assets/nonexistent-qa-test.js` 返回 `200 text/html; charset=utf-8`；`/assets/index-BFjb6AvF.js` 响应头 `Cache-Control` 为空；线上运行态为 `amap_mcp`，地图却提示 `未配置高德 JS Key — 已切换真实坐标拓扑图`。
- **修复建议**：
  1. `serve_spa` 中对 `assets/` 前缀及常见静态后缀（`.js`, `.css`, `.png`, `.svg`, `.ico`, `.map`）不存在时明确返回 `404`；为 `/assets/*` 增加 `Cache-Control: public, max-age=2592000, immutable`，为 `index.html` 设置 `no-cache`；
  2. 可选在后端增加 `AMAP_JS_KEY` / `AMAP_SECURITY_JS_CODE` 配置并通过 `/api/v1/health`（或 `/api/v1/config/public`）动态下发给 `amapLoader.ts` 作为兜底。

<a id="bug-013"></a>
#### BUG-013 [P2]：HITL #2 取消全部系统推荐景点仅留自定义景点时，后端反向全选所有系统推荐景点

- **分类**：HITL #2 交互逻辑漏洞
- **发现方式**：白盒代码审计 + 本地内存脚本复现证实
- **关联位置**：
  - [nodes_workers.py#L763-L768](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_workers.py#L763-L768)
  - [Hitl2Card.vue#L112-L128](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/Hitl2Card.vue#L112-L128)
- **问题描述**：
  `validate_custom_pois` 使用 `if decision.selected_poi_ids:` 判断是否按勾选过滤。当用户显式取消了所有系统推荐景点（传 `selected_poi_ids=[]`）并只填写了 `custom_pois=["雷峰塔"]` 时，`bool([])` 为 `False`，触发 `else` 分支把 `poi_pool` 中的**全部系统推荐景点强行塞回行程**。同时前端未校验「系统景点 + 自定义景点合计为 0」的空提交。
- **本地复现证据**：
  本地调用 `validate_custom_pois` 传入 3 个系统推荐池 + `HITL2ResumeInput(action='confirm', selected_poi_ids=[], custom_pois=['雷峰塔'])`，输出 `confirmed_pois` 长度为 **4**（包含全部 3 个系统推荐景点 + 雷峰塔）。
- **修复建议**：
  仅在 `selected_poi_ids` 为 `None`（未传）且无 `custom_pois` 时回退全选，若前端明确传空列表且有 `custom_pois` 则仅保留自定义景点；前端 `Hitl2Card.vue` 禁用「0 推荐景点且 0 自定义景点」提交并提示至少保留 1 个景点。

<a id="bug-014"></a>
#### BUG-014 [P2]：入口 B 多城推荐在 HITL #1 切换城市时日期窗口未联动更新，且缺少游玩天数编辑控件

- **分类**：入口 B 交互与数据契约
- **发现方式**：白盒代码审计
- **关联位置**：
  - [nodes_entry.py#L552-L580](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_entry.py#L552-L580)
  - [Hitl1Card.vue#L53-L59](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/Hitl1Card.vue#L53-L59)
- **问题描述**：
  1. 入口 B 并发拉取 3 个候选国内城市的 16 天气象窗口后，`destination_weather_advisor` 在 `L559-L561` 只把第 1 个城市的 `windows` 写入 `HITL1Payload.date_windows`，丢弃了第 2/3 个城市的候选日期窗口列表。前端点击第 2/3 个推荐城市卡片时，下方「出行日期窗口」列表仍显示第 1 个城市的天气评分与雨天预测；
  2. 当用户初始未指定天数（如仅说「帮我推荐适合亲子游的城市」），`Hitl1Payload` 提示「请确认游玩天数与出发日期窗口」，但 `Hitl1Card.vue` UI 上无天数字段输入框，只能依赖底部自然语言重聊框调整。
- **修复建议**：
  在 `DestinationOption` 或 `HITL1Payload` 中保留各城市对应的 `date_windows` 映射并在切换城市卡片时联动刷新日期列表；在 `Hitl1Card.vue` 补充 `days` 数字选择器（1~14 天）。

<a id="bug-015"></a>
#### BUG-015 [P2]：API 输入缺少字符串/数组边界与 `inf`/`nan` 校验，且生产环境默认暴露 Swagger 接口文档

- **分类**：API 安全与输入校验 / 生产加固
- **发现方式**：线上 API 探针实证 + 本地内存验证 + 白盒审计
- **关联位置**：
  - [schemas.py#L29-L191](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/api/schemas.py#L29-L191)
  - [app.py#L189-L193](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/api/app.py#L189-L193)
- **问题描述**：
  1. `ChatStreamRequest.message`、`UpdateOriginRequest.origin_city`、`ResumeStreamRequest` 各字符串及数组字段、`UserPreferencesUpdate` 均无 `max_length` / `max_items` 上限，恶意或异常请求可写入超长负载至 SQLite 与 LLM Prompt；`budget_cny: float | None = Field(default=None, gt=0)` 未限制 `allow_inf_nan=False`，接受 `Infinity`；
  2. `create_app()` 未根据环境开关禁用 `/docs`、`/redoc` 与 `/openapi.json`，生产环境直接暴露完整接口结构。
- **实测证据**：
  线上实测 `GET /docs` 与 `GET /openapi.json` 返回 `200 OK`；`PUT /api/v1/profile/preferences` 传入 **5000 字符** `origin_city` 返回 `200 OK`；本地执行 `UserPreferencesUpdate(budget_cny=float('inf'))` 通过校验输出 `inf`。
- **修复建议**：
  为所有公开请求字段加上合理 `max_length`（如消息 4000 字、城市名 64 字、数组上限 20~50 项）及 `allow_inf_nan=False`；在 `Settings` 增加 `enable_api_docs: bool = False` 控制文档路由。

<a id="bug-016"></a>
#### BUG-016 [P2]：`PATCH /{thread_id}/origin` 未同步写入 Checkpointer（后续微调将丢失修改）且存在锁检查 TOCTOU 竞态

- **分类**：双库一致性 / 并发控制
- **发现方式**：白盒代码审计
- **关联位置**：
  - [routes_trips.py#L93-L146](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/api/routes_trips.py#L93-L146)
  - [app_db.py#L601-L623](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/storage/app_db.py#L601-L623)
- **问题描述**：
  1. `update_trip_origin` 仅更新了 `app.db` 的 `latest_itinerary_json`，既没有更新 `checkpoints.db` 中的 `trip_request.origin_city`、`current_itinerary` 与 `logistics_advice`，也没有同步将结果写入 `trip_request`。此后用户只要在对话区发起任意局部微调（`partial_replan`），`LangGraph` 会从旧 Checkpoint 恢复 `current_itinerary`，直接覆盖并丢失用户刚才补填的出发城市与城际建议；
  2. `L102` 先做非原子 `if trip.active_run_id is not None` 判断再耗时调用高德检索，高并发窗口内可能与新发起的 `chat/stream` 发生竞态覆盖。
- **修复建议**：
  通过 `acquire_run_lock` / `release_run_lock` 短锁保护或事后使用 LangGraph `aupdate_state` 将更新后的 `trip_request`、`current_itinerary` 与 `logistics_advice` 同步写回 `checkpoints.db`。

<a id="bug-017"></a>
#### BUG-017 [P2]：`SearchService` 未实现文档声称的多级自动降级链；`restart_trip` 切换子线程未清空旧对话气泡

- **分类**：多源降级实现偏差 / 前端状态机
- **发现方式**：白盒代码审计（线上已观测到 DuckDuckGo 失败后未降级导致搜索来源为空）
- **关联位置**：
  - [search.py#L339-L388](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/tools/search.py#L339-L388)
  - [useTripWorkspace.ts#L243-L252](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/composables/useTripWorkspace.ts#L243-L252)
  - [useTripWorkspace.ts#L718](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/composables/useTripWorkspace.ts#L718)
- **问题描述**：
  1. 文档与注释声称 `SEARCH_MODE=auto` 为 `Bocha -> Tavily -> DuckDuckGo -> Mock` 降级链，但代码实际上仅初始化单一最高优先级 provider，主源异常后直接返回空结果 `degraded=True`，不会尝试次级可用源；
  2. `useTripWorkspace.ts` 处理 `restart_trip` 的 `run_started`（`isThreadSwitch=true`）时重置了行程、节点与 Trace，却遗漏清空 `messages.value`，导致新子线程窗口仍残留旧城市的聊天记录；另外 `sendMessage` 在请求失败（如 409/422/网络异常）时不会回滚已乐观插入的用户气泡。
- **修复建议**：
  `SearchService` 在 `auto` 模式下按配置 Key 构建候选 provider 链顺序降级；前端切换子线程时同步重置旧会话气泡（或仅保留重开指令消息），`sendMessage` 失败时回滚乐观消息。

<a id="bug-018"></a>
#### BUG-018 [P2]：Live 模式不支持城市回退暴露内部「离线 Mock」文案；同城出发仍按 ¥450/人估算城际交通

- **分类**：业务边界提示 / 城际交通逻辑
- **发现方式**：白盒代码审计
- **关联位置**：
  - [nodes_entry.py#L427-L434](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_entry.py#L427-L434)
  - [nodes_workers.py#L233-L273](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_workers.py#L233-L273)
- **问题描述**：
  1. `destination_weather_advisor` 当城市不支持时构造回退选项硬编码 `reason=f"当前离线 Mock 模式内置真值城市：{city}"`，未区分 `AMAP_MODE` 是否为真实在线模式；
  2. `build_logistics_advice` 未检查出发城市与目的地是否相同（例如同城周边游输入出发地 `杭州`、目的地 `杭州`），仍机械生成「高铁/航班」建议并计入 `450 × traveler_count` 元城际交通费用。
- **修复建议**：
  动态依据 `map_service.mode` 生成客观原因文案；`build_logistics_advice` 对归一化后同城出发的场景返回本地通勤接驳提示及 `estimated_intercity_cost_cny = 0.0`。

---

### P3 低危级与运维优化建议

<a id="bug-019"></a>
#### BUG-019 [P3]：点击地图酒店 `H` 锚点强制将单日视角重置为「全部天数」

- **发现方式**：线上 E2E 实测（TC-04）+ 白盒审计双重证实
- **关联位置**：[ItineraryMap.vue#L795-L798](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/ItineraryMap.vue#L795-L798), [ItineraryMap.vue#L1100](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/ItineraryMap.vue#L1100), [useTripWorkspace.ts#L898-L903](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/composables/useTripWorkspace.ts#L898-L903)
- **现象与建议**：
  线上实测切到「第 1 天」后点击酒店 `H` 图标，地图筛选与时间轴同步跳回「全部天数」。因点击回调写死 `handleSelectPoi(hotel.poi_id, 0)`，触发 `selectedDayIndex = 0`。建议改为仅选中酒店 `poiId` 而不改写当前 `selectedDayIndex`（`emit('select-poi', hotel.poi_id)`）。

<a id="bug-020"></a>
#### BUG-020 [P3]：历史行程删除无二次确认、抽屉缺少 `ESC` 关闭且流式输出锁死底部滚动条

- **发现方式**：线上 E2E 实测（TC-06）+ 白盒审计
- **关联位置**：[TripHistoryDrawer.vue#L184-L192](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/TripHistoryDrawer.vue#L184-L192), [ChatPanel.vue#L113-L121](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/ChatPanel.vue#L113-L121)
- **现象与建议**：
  1. 线上点击历史记录垃圾桶图标直接触发级联删除接口，无任何二次确认；且 `TripHistoryDrawer.vue` 未像另外两个抽屉一样绑定 `Escape` 关闭键；
  2. `ChatPanel.vue` 在每个 `streamingText` delta 到来时强制把 `scrollTop` 拉到底部，用户上滑回看前面攻略时会被瞬间拉回。建议增加行内确认态、ESC 监听与「仅当用户位于底部附近时自动吸底」的滚动判断。

<a id="bug-021"></a>
#### BUG-021 [P3]：`Dockerfile` 写死 `ENV APP_PORT=7860` 屏蔽云平台 `PORT` 变量且使用 `root` + `chmod 777`

- **发现方式**：白盒代码审计
- **关联位置**：[Dockerfile#L31-L59](file:///d:/Code/Projects/PyProjects/trip-agent/Dockerfile#L31-L59), [main.py#L10-L19](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/main.py#L10-L19)
- **现象与建议**：
  `main.py` 的 `_resolve_port` 设计为仅当 `APP_PORT` 为空时才读取平台注入的 `PORT` 环境变量，但 `Dockerfile` 写死了 `ENV APP_PORT=7860`，使部分 PaaS 动态分配端口失效；同时容器以 `root` 运行并对 `/app/data` 执行 `chmod -R 777`。建议留空 `APP_PORT`（默认回退 7860）并创建非特权运行用户。

<a id="bug-022"></a>
#### BUG-022 [P3]：后端状态清理、缓存键维度与并发回调隐患汇总

- **发现方式**：白盒代码审计
- **关联位置**：
  - [run_manager.py#L182-L196](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/api/run_manager.py#L182-L196)：`cancel_run` 对不存在的 `run_id` 未抛出 `RunNotFoundError`（直接返回 `200 cancelled=False`）；
  - [app.py#L145](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/api/app.py#L145)：`cleanup_expired_events` 仅在启动时执行一次，长期运行的单容器实例会持续累积 `run_events` 数据；
  - [weather.py#L343-L348](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/tools/weather.py#L343-L348)：`weather_v2` 缓存键缺少北京当前日期，跨零点后可能命中昨日起算的 16 天旧预报；
  - [graph.py#L246-L255](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/graph.py#L246-L255)：`_ScopedUsageLLMClient` 临时替换共享自定义客户端 `self._inner.on_usage`，高并发不同 Run 同时执行时存在异步竞态串台风险。

<a id="bug-023"></a>
#### BUG-023 [P3]：高德 JS SDK 加载缺超时保护；境外关键词子串匹配易误伤国内地点

- **发现方式**：白盒代码审计
- **关联位置**：
  - [amapLoader.ts#L62-L98](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/utils/amapLoader.ts#L62-L98)：`loadAMapSdk` 仅监听 `onload`/`onerror`，若网络劫持或挂起将永久停留在 Promise 等待态且无法自动回退 SVG 拓扑图，建议加 8~10 秒超时兜底；
  - [nodes_entry.py#L89-L90](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_entry.py#L89-L90) & [nodes_entry.py#L246-L249](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_entry.py#L246-L249)：`_contains_foreign_keyword` 对整句 `user_message` 做宽泛子串匹配（且 `route != "general_qa"` 条件还会误将“去日本还是去成都”等未明确目的地的对比问句一刀切拦截为 `unsupported_region`）。

---

## 5. 分批次修复优先级与回归测试建议

### 5.1 优先修复路线图

| 修复批次 | 目标周期 | 纳入缺陷 ID | 验收标准与回归用例建议 |
| :--- | :---: | :--- | :--- |
| **第一批（线上紧急热修）** | 立即 | **BUG-001**, **BUG-002**, **BUG-003**, **BUG-004** | ① ModelScope 线上删除行程、重置偏好、补填出发地全部走通 `200 OK`；<br>② 非 `new_trip` 与多轮微调对话刷新页面后用户/助手消息完整保留；<br>③ 合计预估含酒店总价且人均预算口径正确；<br>④ HITL #2 忌口支持预选与取消，校验失败保留已选景点。 |
| **第二批（稳定与核心体验）** | 本周内 | **BUG-005 ~ BUG-012**, **BUG-013 ~ BUG-018** | ① 释放锁后再发射 `hitl_interrupt`，补并发抢锁压测；<br>② 消除高德附属「停车场」类非景点干扰；<br>③ 扩展 `SafeMarkdown` 支持 `####`/表格/引用/嵌套链接；<br>④ 统一优化对比口径、修复 390px 地图头部重叠及 SPA 静态资源 404/缓存头；<br>⑤ 补齐 API 字段长度/`inf` 校验与生产关闭 `/docs`。 |
| **第三批（体验与运维打磨）** | 下迭代 | **BUG-019 ~ BUG-023** | ① 点击酒店锚点保持单日视角；<br>② 删除行程增加二次确认；<br>③ 非 root Docker、JS SDK 加载超时保护与定时清理过期 SSE 事件。 |

### 5.2 测试数据清理说明

- 本次测试中，CLI 探针用户 `qa-probe-test-user-001` 的偏好已通过 `PUT /api/v1/profile/preferences`（空载荷 `{}`）清理归零；
- 浏览器测试在独立匿名会话 `X-User-Id` 下产生的测试行程（东京/杭州/西湖），因实测触发 **BUG-001**（`DELETE` 被 ModelScope 网关返回 `403 AccessDenied`）无法在线上前端删去，仅隔离于该一次性匿名 UUID 内，不会影响其他真实用户列表。
