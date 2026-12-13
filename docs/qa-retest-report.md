# TripAgent 2.0 修复回归测试报告（QA Retest Report · Commit `cf0864f`）

---

## 1. 回归测试摘要与结论

### 1.1 测试对象与环境说明

| 维度 | 详情 |
| :--- | :--- |
| **被测代码版本** | `cf0864f`（`fix(qa): resolve all 23 QA report bugs and enhance hotel/airport/social recall`） |
| **前置基线报告** | [qa-test-report.md](file:///d:/Code/Projects/PyProjects/trip-agent/docs/qa-test-report.md)（共 23 项缺陷：1 P0 · 6 P1 · 11 P2 · 5 P3） |
| **线上部署状态检查** | **尚未更新**：探查 `https://fengyuyulai-trip-agent.ms.show` 仍运行旧构建（`POST /api/v1/profile/preferences/reset` 返回 `405`、`/docs` 与缺失 `/assets/*.js` 返回 `200`，`modelscope/master` 停留在 `55a3ae9`） |
| **本次回归测试环境** | 本地单容器等价生产托管形态：最新 `frontend/dist` 由单进程 FastAPI (`http://127.0.0.1:8000`) 托管，使用真实环境配置（`llm: live` · `amap: amap_mcp` · `weather: open_meteo` · `search: duckduckgo` · 高德 JS 地图）与隔离临时 SQLite 数据库 |
| **测试方式** | ① 视觉浏览器 Computer Use 全链路端到端实测（`RT-01` ~ `RT-07`）<br>② 后端 `pytest`、前端 `vitest`、`vite build` 与 `ruff` 全量自动化回归<br>③ 针对回归失败项的源码级精确定位 |

### 1.2 自动化测试回归结果

| 套件 | 执行命令 | 实测结果 | 说明 |
| :--- | :--- | :--- | :--- |
| **后端测试** | `.\.venv\Scripts\python.exe -m pytest -q` | **256 passed**（101.43s） | 较修复前 235 项新增 21 项回归用例（含 [test_qa_report_fixes.py](file:///d:/Code/Projects/PyProjects/trip-agent/backend/tests/test_qa_report_fixes.py)） |
| **后端规范** | `.\.venv\Scripts\python.exe -m ruff check src tests scripts ..\eval` | **All checks passed**（0 errors） | 源码、测试与评测脚本全通过 |
| **前端单测** | `npm test -- --run` | **5 test files / 60 passed**（1.79s） | 较修复前 48 项新增 12 项前端回归用例 |
| **前端构建** | `npm run build`（`vue-tsc --noEmit && vite build`） | **构建通过**（1.53s） | 产物：`dist/assets/index-B8jVlJrH.js` / `index-DCdGQq4T.css` |

### 1.3 回归验收总结论

- **整体回归结果**：原报告 **23 项缺陷中，21 项已彻底验证修复（VERIFIED FIXED），2 项在真实浏览器状态周期/移动端视口下未彻底闭环（PARTIAL / REOPENED）**；另在真实 LLM 语义测试中 **新发现 1 项路由缺陷（NEW-001）**。
- **核心成果**：
  - **P0 网关兼容性（BUG-001）**、**对话持久化（BUG-002）**、**住宿费用与人均预算口径（BUG-003）**、**附属设施“停车场”过滤（BUG-008）**、**Rich Markdown 零源码泄露渲染（BUG-009）**、**优化对比同口径柱状图（BUG-010）**、**SPA 404/运行时高德 JS Key（BUG-012）**、**出发地不回滚（BUG-016）** 等高影响缺陷均已在线下生产等价环境实测跑通。
- **待跟进未闭环项（建议修复后再推送 ModelScope 上线）**：
  1. **BUG-004 [P1 · REOPENED]**：HITL #2 自定义景点校验失败后，因请求期卸载重建组件导致取消勾选的推荐景点仍被重置回全选（`13/14 → 14/14`）；
  2. **BUG-011 [P2 · PARTIAL]**：390×844 移动端视口下，「全景路线地图」头部左侧标题仍与「全部天数」筛选按钮发生重叠遮挡；
  3. **NEW-001 [P2 · 新发现]**：纯推荐城市表述（如「帮我推荐近期适合人文美食游的国内城市」）被 `load_memory_and_route` 判为 `general_qa` 而非 `new_trip`（入口 B），未触发城市比选 HITL #1 卡片。

---

## 2. 23 项历史缺陷回归验证矩阵

| 缺陷 ID | 级别 | 原问题简述 | 验证方式 | 复测结论 | 实测/单测验证依据 |
| :--- | :---: | :--- | :--- | :---: | :--- |
| **BUG-001** | P0 | `DELETE`/`PATCH` 被云网关拦截导致三大功能不可用 | Computer Use + 单测 | **VERIFIED FIXED** | 实测新增 `POST .../origin`、`POST .../delete`、`POST .../preferences/reset` 全返回 `200 OK`；`test_bug001` 通过 |
| **BUG-002** | P1 | 非 `new_trip` 消息不落盘与多轮回复丢失 | Computer Use + 单测 | **VERIFIED FIXED** | RT-02 境外拦截与 RT-06 4 轮杭州微调对话在 `reload()` 后均按时序完整恢复；`test_bug002` 通过 |
| **BUG-003** | P1 | 「出行与住宿」合计预估漏算酒店费 & 人均预算误判 | Computer Use + 单测 | **VERIFIED FIXED** | RT-05 实测展示 `住宿预估（2 晚 × 1 间）¥440` + 日消费 `¥289` = `合计预估：¥729`；单测覆盖人均口径 |
| **BUG-004** | P1 | HITL #2 忌口未预选/无法取消，校验失败重置勾选 | Computer Use + 单测 | **PARTIAL / REOPENED** | ①「不吃辣」预选（`aria-pressed="true"`）与忌口覆盖已修复；<br>② **校验失败重置景点勾选未修复**：RT-04 取消第 1 项（`13/14`）提交 `火星环形山游乐园` 失败后仍恢复 `14/14` |
| **BUG-005** | P1 | `hitl_interrupt` 早于释放并发锁推送 | 自动化单测 + 代码复核 | **VERIFIED FIXED** | `test_bug005_run_lock_released_before_hitl_interrupt_emitted` 通过；RT-04 连续交互无 409 |
| **BUG-006** | P1 | `AMapWeatherProvider` 新建 `MapService` 未关闭 | 自动化单测 + 代码复核 | **VERIFIED FIXED** | `weather.py` 已支持注入共享 `map_service` 并在 `finally` 回收临时连接；`test_bug006` 通过 |
| **BUG-007** | P1 | `AMapMCPProvider` 缺超时、`aclose()` 竞态、空公交伪成功 | 自动化单测 + 代码复核 | **VERIFIED FIXED** | `amap_mcp.py` 已加 `wait_for` 超时与 `expected_generation` 锁；`test_bug007` 通过 |
| **BUG-008** | P2 | 附属「停车场」被排入核心景点行程 | Computer Use + 单测 | **VERIFIED FIXED** | RT-04 杭州召回 `14/20`，14 项全为真实景点/街区/场馆，无任何停车场/售票处/出入口；`test_bug008` 通过 |
| **BUG-009** | P2 | `SafeMarkdown` 不支持 `####`/表格/引用/分隔线 | Computer Use + 单测 | **VERIFIED FIXED** | RT-05 攻略正确渲染 `h1=1, h2=6, h3=4, hr=8, blockquote=4, table=6, links=3`，0 源码泄露 |
| **BUG-010** | P2 | 「优化对比」双口径混用造成柱状图视觉倒挂 | Computer Use + 单测 | **VERIFIED FIXED** | RT-05 实测顶部显示核心通勤 `330 分钟`（节省 `15.6%` vs `391 分钟`），下方柱状图同口径对比 `330 vs 391 / 421`，无倒挂 |
| **BUG-011** | P2 | 移动端 390px 地图头部重叠；参考来源占位文本 | Computer Use + 单测 | **PARTIAL** | ① 参考来源已显示真实标题与平台标签；<br>② **390×844 移动端地图标题仍被「全部天数」按钮重叠遮挡**（见第 4 节详情） |
| **BUG-012** | P2 | SPA 缺失资源返回 `200 HTML`；高德 JS Key 编译固化 | Computer Use + 单测 | **VERIFIED FIXED** | RT-01 实测 `/assets/nonexistent-retest.js` 返回 HTTP 404；健康检查下发运行时配置，地图加载「高德地图交互视图」 |
| **BUG-013** | P2 | HITL #2 取消全部系统景点仅留自定义景点时反向全选 | 自动化单测 + 代码复核 | **VERIFIED FIXED** | `test_bug004_and_bug013` 通过（`Hitl2Card.vue` / `nodes_workers.py` 已对齐 `None` vs `[]` 语义） |
| **BUG-014** | P2 | 入口 B 切换城市日期窗口未联动 & 缺游玩天数控件 | Computer Use + 单测 | **VERIFIED FIXED** | RT-03 实测提供 `spinbutton "游玩天数（1-14天）"`，且从苏州切换至西安时日期窗口实时联动更新 |
| **BUG-015** | P2 | API 缺输入边界与 `inf` 校验；生产默认暴露 `/docs` | Computer Use + 单测 | **VERIFIED FIXED** | RT-01 实测 `/openapi.json` 返回 HTTP 404；`test_bug012_and_bug015` 覆盖超长字符串与 `inf` 拒绝 |
| **BUG-016** | P2 | `PATCH /origin` 未同步 Checkpointer（后续微调回滚） | Computer Use + 单测 | **VERIFIED FIXED** | RT-06 局部微调「第 2 天改轻松些」并刷新后，出发城市仍保留「上海 → 杭州 ¥450」；`test_bug016` 通过 |
| **BUG-017** | P2 | `SearchService` 缺多级降级链；`restart_trip` 未清旧气泡 | 自动化单测 + 代码复核 | **VERIFIED FIXED** | `useTripWorkspace.ts` 在 `isThreadSwitch` 时仅保留触发重开的当前消息；`test_bug017` 通过 |
| **BUG-018** | P2 | Live 模式暴露「离线 Mock」文案；同城出发仍算 ¥450 | Computer Use + 单测 | **VERIFIED FIXED** | RT-05 实测同城「杭州 → 杭州」城际交通费 `¥0`；`test_bug018` 通过 |
| **BUG-019** | P3 | 点击地图酒店 `H` 锚点误重置视角为「全部天数」 | Computer Use + 单测 | **VERIFIED FIXED** | RT-05 切至「第 1 天」后点击酒店 `H` 图标，仍保持「第 1 天」筛选态 |
| **BUG-020** | P3 | 删除行程无二次确认、缺 ESC 关闭；流式锁死滚动 | Computer Use + 单测 | **VERIFIED FIXED** | RT-07 验证历史抽屉按 `Escape` 正常关闭、点击删除出现 `确认删除 / 取消` 二次确认 |
| **BUG-021** | P3 | `Dockerfile` 写死 `APP_PORT=7860` 且 root + `chmod 777` | 自动化单测 + 代码复核 | **VERIFIED FIXED** | [Dockerfile#L31-L57](file:///d:/Code/Projects/PyProjects/trip-agent/Dockerfile#L31-L57) 已改为 `PORT=7860` 与非特权用户 `appuser`；`test_bug021` 通过 |
| **BUG-022** | P3 | `cancel_run` 200、过期事件未定时清理、天气缺日期键等 | 自动化单测 + 代码复核 | **VERIFIED FIXED** | `test_bug022`、`test_bug006_and_bug022` 与 `app.py` 后台周期清理任务验证通过 |
| **BUG-023** | P3 | `amapLoader.ts` 缺加载超时；境外关键词子串误伤 | 自动化单测 + 代码复核 | **VERIFIED FIXED** | `amapLoader.ts` 已加超时；`test_bug023_foreign_detection_allows_domestic_comparison_queries` 通过 |

---

## 3. Computer Use 端到端测试执行详情（`http://127.0.0.1:8000`）

| 用例编号 | 场景与核心测试动作 | 实测关键数据与状态码 | 判定 |
| :--- | :--- | :--- | :---: |
| **RT-01** | 首页加载、运行模式与生产默认 404 检查 | 胶囊：`实时在线模式 · LLM 实时 · 高德 amap_mcp · 天气 open_meteo · 搜索 duckduckgo`；地图：`高德地图交互视图`；`GET /openapi.json` → `404`；`GET /assets/nonexistent-retest.js` → `404` | **PASS** |
| **RT-02** | 发送 `帮我规划东京 3 天美食之旅` 后刷新页面 | `route=unsupported_region, dest=东京` 推荐成都/广州/西安；`reload()` 后用户提问气泡与助手回复均按序完整保留 | **PASS** |
| **RT-03** | 入口 B 多城推荐：天数输入 & 城市联动 | ① 首句 `帮我推荐近期适合人文美食游的国内城市` 误落 `general_qa`（→ **NEW-001**）；<br>② 追加 `，安排一下行程` 触发 HITL #1：存在 `spinbutton`（1-14 天）；选「苏州」展示 `12-20~22 (89分)`，切换「西安」联动更新为 `12-21~23 (83分)` 等 | **PARTIAL FAIL** |
| **RT-04** | HITL #1 → Workers → HITL #2 校验失败保留 → 合成 | Workers：`pois=14/20 (17.65s)`, `hotels=6 (1.87s)`, `restaurants=12 (14.08s)`；无停车场等附属设施；「不吃辣」默认 `aria-pressed="true"`；取消第 1 项 (`13/14`) 提交 `火星环形山游乐园` 失败后**重置回 `14/14`**（→ **BUG-004**）；重选 13 项后生成 3 日行程（4837 chars） | **PARTIAL FAIL** |
| **RT-05** | Markdown、H 标、费用、出发地、对比、390px 移动 | Markdown `h1=1, h2=6, h3=4, hr=8, blockquote=4, table=6`（0 源码泄露）；点 `H` 保持「第 1 天」；参考来源显示真实标题（小红书/知乎/高德）；住宿 2 晚 `¥440` + 日消费 `¥289` = `¥729`；`POST .../origin` `上海` → `200`（`¥450`/`¥1179`），改 `杭州` → `¥0`/`¥729`；优化对比 `330 vs 391 / 421` 节省 `15.6%`；**`390×844` 地图头部标题与「全部天数」按钮重叠**（→ **BUG-011**） | **PARTIAL FAIL** |
| **RT-06** | 局部微调 `第 2 天改轻松些` 后校验不回滚与持久化 | `route=partial_replan, days=[2]` 完成后出发地仍为 `上海 → 杭州`（`¥450`/`¥1179`）；`reload()` 后 4 轮对话按时间序完整保留 | **PASS** |
| **RT-07** | 抽屉 ESC、二次确认 `POST` 删除、偏好 `POST` 重置 | 按 `Escape` 关闭历史抽屉；删除弹出 `确认删除 / 取消`，确认后 `POST .../delete` 返回 `200`；偏好保存 `南京`（`PUT` `200`）后点「恢复默认」走 `POST .../reset` 返回 `200` 并清空；已清理全部测试数据 | **PASS** |

---

## 4. 未彻底修复及新发现缺陷详情与根因定位

### 4.1 [P1 · REOPENED] BUG-004：HITL #2 校验失败回退后用户勾选状态仍被重置回全选

- **关联位置**：
  - [useTripWorkspace.ts#L241-L242](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/composables/useTripWorkspace.ts#L241-L242) & [useTripWorkspace.ts#L450](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/composables/useTripWorkspace.ts#L450)
  - [ChatPanel.vue#L243-L248](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/ChatPanel.vue#L243-L248)
  - [Hitl2Card.vue#L48-L73](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/Hitl2Card.vue#L48-L73)
- **复现结果**：RT-04 在 HITL #2 取消勾选第 1 个景点（`14/14 → 13/14`），填写 `火星环形山游乐园` 提交，校验失败告警弹出后第 1 个景点被重新勾选（恢复为 `14/14`）。
- **精确定位（为何单测通过但实测失败）**：
  - `Hitl2Card.vue` 在 `L51-53` 通过 `prev && next.validation_errors && next.validation_errors.length > 0` 判断是否为校验重试；
  - 然而在真实 SSE 流中，提交恢复请求时 `useTripWorkspace.ts` 于 `onHeaders`（`L450`）和 `run_started`（`L242`）将 `pendingInterrupt.value` 置为 `null`；
  - 这触发了 `ChatPanel.vue` 的 `v-if="hitl2Payload"` **卸载销毁** `<Hitl2Card>` 实例；校验失败返回新的 `hitl_interrupt` 时组件**重新挂载**，`selectedPoiIds` 被重新创建，`prev` 为 `undefined`，故 `isValidationRetry` 恒为 `false` 而走入全选分支！
- **修复建议**：
  - 方案 A（推荐）：在后端 `validate_custom_pois` 校验失败分支（`nodes_workers.py`）将用户提交的 `decision.selected_poi_ids`、`decision.selected_hotel_id`、`decision.custom_pois`、`decision.custom_hotel`、`decision.dietary_restrictions` 回写到 `HITL2Payload`（或由 `useTripWorkspace` 在 `pendingInterrupt` 中缓存上一次 HITL #2 提交草稿），即使组件卸载重挂载也能 100% 恢复用户刚才的选择；
  - 方案 B：`ChatPanel.vue` 在 `isStreaming` 期间仅禁用 `<Hitl2Card>` 而不因 `pendingInterrupt = null` 立即卸载，直到收到非 `hitl_interrupt` 的完成/节点流结果后再清除。

### 4.2 [P2 · PARTIAL] BUG-011：移动端 `390×844` 视口「全景路线地图」头部标题仍与天数按钮重叠遮挡

- **关联位置**：
  - [ItineraryMap.vue#L901-L925](file:///d:/Code/Projects/PyProjects/trip-agent/frontend/src/components/ItineraryMap.vue#L901-L925)
- **复现结果**：RT-05 切换至 `390×844` 移动端「行程画布」后，「全部天数」按钮（`x=80.09, y=112`）重叠覆盖了左侧「全景路线地图」标题（`x=57, y=106`）。
- **精确定位**：
  - 虽然 `<header>` 已添加 `flex-wrap`，但左侧标题容器使用了 `flex min-w-0 flex-1`（`flex-basis: 0%`），而其子元素 `<h2>` 带有 `shrink-0`；
  - 390px 窄屏下，Flex 布局允许左侧 `flex-1` 容器先收缩至小于 `72px`（甚至 0 宽），导致 `<header>` 判定无需换行，同时不可收缩的 `<h2>` 直接向右侧溢出与天数筛选按钮组重叠。
- **修复建议**：
  将 `ItineraryMap.vue` `L904` 左侧容器的 `flex-1` 改为 `w-full sm:w-auto sm:flex-1`（或设置 `min-w-[160px]`），确保窄屏下标题行与天数按钮行确定性地折行上下排列。

### 4.3 [P2 · 新发现] NEW-001：纯“推荐国内城市”诉求未带“行程/规划”动词时被误路由至 `general_qa`，无法拉起入口 B（HITL #1）

- **关联位置**：
  - [nodes_entry.py#L46-L52](file:///d:/Code/Projects/PyProjects/trip-agent/backend/src/trip_agent/agent/nodes_entry.py#L46-L52)
- **复现结果**：RT-03 发送 `帮我推荐近期适合人文美食游的国内城市` 时，`load_memory_and_route` 将其路由至 `route=general_qa`（`dest=待推荐`），仅输出纯文本问答，未进入 `destination_weather_advisor` 弹出带气象窗口的入口 B HITL #1 卡片；需用户显式补充「，安排一下行程」才会触发入口 B。
- **根因分析**：
  `_ROUTE_SYSTEM_PROMPT` 仅泛泛描述 `new_trip（新规划）` 与 `general_qa（纯旅行常识咨询）`，未明确界定「用户请求根据偏好/季节推荐国内旅游城市（未指定具体目的地）」应优先归类为 `new_trip`（进入入口 B 多城推荐 + 天气窗比选）。
- **修复建议**：
  在 `_ROUTE_SYSTEM_PROMPT` 中补充明确路由规则：「当用户要求推荐适合出游的国内城市、寻找旅行目的地灵感（即使尚未说明天数或未说“规划”二字）时，应判为 `new_trip`（入口 B 推荐），仅对纯景点介绍、交通政策、天气常识等无出行选城/规划意图的提问判为 `general_qa`」，并补充对应回归用例。

---

## 5. ModelScope 线上发布检查清单

1. **推送代码触发重建**：目前远端 `modelscope/master` 仍停留在旧提交 `55a3ae9`，请修复上述 `BUG-004`、`BUG-011`、`NEW-001` 后推送最新分支至 `modelscope` 触发创空间容器重建；
2. **线上环境变量核查**：
   - `ENABLE_API_DOCS`：保持默认关闭（`false`），避免生产暴露 `/docs` 与 `/openapi.json`；
   - `AMAP_JS_KEY` & `AMAP_SECURITY_JS_CODE`：如希望线上显示真实高德地图瓦片（而非 SVG 拓扑降级），请在 ModelScope Studio 运行时 Secrets 中配置这两个环境变量（已支持通过 `/api/v1/health` `public_config` 动态下发）；
3. **上线后冒烟验证**：重点在 `https://fengyuyulai-trip-agent.ms.show` 复测 `POST .../origin`、`POST .../delete`、`POST .../preferences/reset` 均为 `200 OK`，以及 `/openapi.json`、`/assets/nonexistent.js` 均为 `404`。
