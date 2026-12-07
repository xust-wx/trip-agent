# TripAgent 2.0 Phase 4B（Vue 3 双栏旅行工作台与全链路联调）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 从零在 `frontend/` 构建基于 Vue 3 + TypeScript + Tailwind CSS 的现代双栏智能旅游规划工作台，完整对接 Phase 4A `/api/v1` REST 与可恢复 SSE 流式协议（匿名 `X-User-Id`、`fetch + ReadableStream` 断线补拉、`restart_trip` 同流切线程、HITL #1/#2 交互拍板、高德 JS API + 安全密钥及无 Key 交互式 SVG 坐标拓扑降级地图、每日时间轴 / 出行与住宿一键补填出发地 / 优化对比 3 Tab、我的偏好档案抽屉、Trace & 基线对比抽屉），并完成本地前后端全链路联调与浏览器视觉验收。

**Architecture:** 采用清晰分层：`types/api.ts` 精确映射 Phase 4A 后端 Pydantic 与 SSE 契约；`utils/userId.ts` 与 `api/client.ts` / `api/sse.ts` 封装匿名身份、`fetch + ReadableStream` 分帧解析与结构化 `ApiError`；`utils/safeRender.ts` 提供无 `v-html` 的安全分段 Markdown 与 `http/https` 外链解析；`composables/useTripWorkspace.ts` 承载响应式状态机（并发控制、断线 `after=seq` 续接、页面刷新恢复、`restart_trip` 切换、双向地图-时间轴联动）；UI 组件拆分为顶栏（`TopBar.vue`）、左侧协同栏（`ChatPanel.vue` + `TripHistoryDrawer.vue` + `WorkerProgressCard.vue` + `Hitl1Card.vue` + `Hitl2Card.vue`）、右侧全景地图（`amapLoader.ts` + `ItineraryMap.vue`）、右侧下部 3 Tab（`TimelineTab.vue` + `LogisticsTab.vue` + `OptimizationTab.vue`）及两大抽屉（`PreferencesDrawer.vue` + `TraceDrawer.vue`），由 `App.vue` 总装配并配合 Vitest 单元/组件测试与本地端到端联调验收。

**Tech Stack:** Vue 3.5, TypeScript 5.7, Vite 6, Tailwind CSS v4 (`@tailwindcss/vite`), `lucide-vue-next` (100% SVG 矢量图标，零 Emoji 界面标识), 高德 JS API 2.0 (`VITE_AMAP_JS_KEY` + `VITE_AMAP_SECURITY_JS_CODE`), Vitest + `@vue/test-utils` + `jsdom`.

**Spec:** [docs/superpowers/specs/2026-12-03-trip-agent-redesign-design.md](file:///D:/Code/Projects/PyProjects/trip-agent/docs/superpowers/specs/2026-12-03-trip-agent-redesign-design.md)（Section 5.5, 5.6, 7.4）

---

## Design System & Visual Direction（"Cartographic Slate & Jade"）

结合 `frontend-design` 与 `ui-ux-pro-max` 确立“现代制图学（Cartography）× 清爽行前工作台”美学方向，拒绝廉价默认卡片墙与暗黑霓虹：
- **核心色板 Tokens**：
  - `--bg-canvas: #F6F8FA`（主画布冷灰白）
  - `--bg-surface: #FFFFFF`（主卡片/工作面板纯白表面）
  - `--bg-rail: #F1F5F9`（侧栏与次级容器底色）
  - `--border-subtle: #E2E8F0`（1px 精细制图分界线）
  - `--ink-primary: #0F172A`（深石板主文字，对比度 > 15:1）
  - `--ink-secondary: #475569`（次级元信息，对比度 > 7:1）
  - `--brand-primary: #0F766E`（翡翠松石主交互色，Hover `#115E59`）
  - `--accent-meal: #D97706`（餐饮节点琥珀色）
  - `--accent-hotel: #2563EB`（酒店锚点湖蓝色）
  - `--accent-warn: #B45309`（远期气象衰减/警告提示色）
  - `--accent-danger: #DC2626`（越界/自定义校验错误红）
  - **7 日路线循环色盘**：`#0F766E, #2563EB, #7C3AED, #D97706, #DB2777, #0891B2, #4F46E5`
- **字体排印与数字对齐**：使用零外网阻塞的清晰中文系统字体栈（`"PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", system-ui, sans-serif`），时间、价格、通勤分钟与评测指标全部开启 `font-variant-numeric: tabular-nums`，`poi_id` 与 Trace 耗时采用等宽字体。
- **矢量图标纪律**：全局仅使用 `lucide-vue-next` SVG 图标（装饰图标标 `aria-hidden="true"`，纯图标按钮提供明确 `aria-label`），严禁使用 Emoji 充当导航、状态或操作图标。
- **桌面双栏 + 移动端切换布局**：固定 `52px` 顶栏（行程标题、数据源与降级胶囊、偏好/Trace 抽屉入口）；桌面端左侧 `420px`（约 38%）协同栏 + 右侧 `flex-1` 全景工作区（上部约 `45%` 交互地图 + 下部约 `55%` 三 Tab 详情面板）；`< 1024px` 视口提供“协同对话 / 地图与行程”视图切换；尊重 `prefers-reduced-motion` 并保证键盘焦点轮廓清晰可见。

## Global Constraints

1. **流式协议硬约束**：严格使用 `fetch + ReadableStream` 消费 `POST /api/v1/trips/chat/stream`、`POST /api/v1/trips/{tid}/resume/stream` 与 `GET /api/v1/trips/{tid}/runs/{rid}/events?after={seq}&format=sse`，严禁使用原生 `EventSource`。
2. **匿名身份强注入**：除 `/api/v1/health` 外，所有接口请求必须自动携带持久化于 `localStorage`（key `trip_agent_user_id`）的 UUID v4 `X-User-Id` 请求头。
3. **协同取消语义**：停止生成按钮必须调用 `POST /api/v1/trips/{tid}/runs/{rid}/cancel` 通知后端中止独立后台任务并释放 `active_run_id` 锁，不可仅依赖前端 `AbortController.abort()`。
4. **高德安全密钥与无 Key SVG 降级**：加载高德 JS API 2.0 脚本之前必须注入 `window._AMapSecurityConfig = { securityJsCode: import.meta.env.VITE_AMAP_SECURITY_JS_CODE }`；未配置 `VITE_AMAP_JS_KEY` 或脚本加载异常时自动降级为基于真实 GCJ-02 坐标投影的交互式 SVG 拓扑图，严禁白屏或抛出未捕获异常。
5. **防 XSS 安全渲染**：外部搜索来源链接必须校验仅放行 `http:` / `https:` 协议并附带 `rel="noopener noreferrer" target="_blank"`；攻略 Markdown 渲染严禁使用未经转义的 `v-html`，统一通过结构化 AST/片段在 Vue 模板文本插值渲染。
6. **无障碍与图标规范**：100% 矢量图标（`lucide-vue-next`），无 Emoji 结构图标；所有可点击控件具备清晰焦点态、禁用态、指针手型且正文对比度 ≥ 4.5:1。
7. **构建与联调门禁**：`frontend/` 下 `npm test`（Vitest 全绿）与 `npm run build`（`vue-tsc --noEmit && vite build` 零错误）必须全通；完成本地前后端联调（校验 `/api/v1/health` 实际模式，若后端配置有效密钥则实测至少 1 次真实 DeepSeek + Open-Meteo 端到端规划与局部微调，并如实记录）与浏览器视觉/控制台零报错核验。

## Review Focus

以下 5 类高发前端问题已逐一绑定至对应 Task 的测试断言与联调核验中钉死：
1. **SSE 跨 chunk 分行与多字节 UTF-8 中文在流边界被截断** → 由 **Task 1**（`sse.spec.ts` 显式用碎片 `Uint8Array` 切开 `data:` 行与多字节汉字验证 `TextDecoder(..., { stream: true })`）钉死。
2. **非 2xx（`401/403/404/409/422`）响应导致前端卡死在流式 loading 态** → 由 **Task 1**（解析后端 `ErrorResponse` 抛出 `ApiError`）与 **Task 2**（`useTripWorkspace.spec.ts` 断言 409/403 后立即复位流状态并暴露可读提示）钉死。
3. **`restart_trip` 同流切换至子 `thread_id` 后，后续 HITL/微调仍发往旧线程或丢弃子流 `seq=1`** → 由 **Task 2**（`useTripWorkspace.spec.ts` 断言捕获子 `run_started(thread_id=T2, parent_thread_id=T1)` 后同步更新当前 `activeThreadId=T2`、`activeRunId=R2`、`lastSeq=1`，后续操作指向 `T2` 且 `T1` 留在历史列表中）钉死。
4. **刷新页面或网络意外断连后丢失运行中进度或挂起 HITL #1/#2 卡片及 `validation_errors`** → 由 **Task 2**（自动以 `GET /events?after=lastSeq&format=sse` 重连补拉，页面重加载走 `GET /trips/{tid}` 还原 `pending_interrupt` 与 `active_run_id` 续流）与 **Task 3**（`HitlCards.spec.ts` 验证 `validation_errors` 标红框显与修订直通）钉死。
5. **无高德 JS Key / 离线加载失败白屏，或恶意搜索数据 / Markdown 注入触发 XSS** → 由 **Task 1**（`safeRender` 拒掉 `javascript:` URL 并纯文本化 `<script>`）、**Task 4**（`ItineraryMap.spec.ts` 断言无 Key/加载失败优雅切换 SVG 拓扑图且支持按天/站点双向高亮）与 **Task 6**（无控制台报错浏览器实测）钉死。

---

## File Structure

| 文件 | 动作 | 职责 |
| :--- | :--- | :--- |
| `frontend/package.json` | Modify | 新增 Tailwind CSS v4、`@tailwindcss/vite`、`lucide-vue-next`、`vitest`、`@vue/test-utils`、`jsdom` 及 `test` 脚本 |
| `frontend/tsconfig.json` | Create | Vue 3 + Vite 严格 TypeScript 编译配置（含 `vite/client` 类型） |
| `frontend/tsconfig.node.json` | Create | `vite.config.ts` Node 侧 TS 配置 |
| `frontend/vite.config.ts` | Modify | 注册 `@vitejs/plugin-vue`、`@tailwindcss/vite`、`/api` 代理与 `vitest` jsdom 配置 |
| `frontend/index.html` | Create | 中文语义标题与根挂载点 |
| `frontend/.env.example` | Create | 前端环境变量模板（`VITE_AMAP_JS_KEY`、`VITE_AMAP_SECURITY_JS_CODE`） |
| `frontend/src/styles/main.css` | Create | `@import "tailwindcss";`、CSS 设计令牌变量、表格数字与 `prefers-reduced-motion` 规则 |
| `frontend/src/main.ts` | Create | Vue 应用引导与全局样式挂载 |
| `frontend/src/types/api.ts` | Create | 与 Phase 4A 后端 REST/SSE 100% 对齐的 TypeScript 契约类型 |
| `frontend/src/utils/userId.ts` | Create | 浏览器 `localStorage` 持久化 UUID v4 `X-User-Id` 管理 |
| `frontend/src/utils/safeRender.ts` | Create | 安全外链协议校验（仅 `http/https`）与无 `v-html` 轻量 Markdown 行块解析器 |
| `frontend/src/api/client.ts` | Create | 统一 REST 请求封装（`X-User-Id` 注入、`ApiError` 解析、所有 `/api/v1` 接口函数） |
| `frontend/src/api/sse.ts` | Create | `fetch + ReadableStream` SSE 客户端（UTF-8 `stream: true`、跨 chunk 缓冲、非 2xx `ApiError` 拦截、`chat`/`resume`/`events?after=seq` 消费） |
| `frontend/src/api/__tests__/sse.spec.ts` | Create | Task 1 SSE 分帧、中文截断、409/401 错误拦截与安全渲染单测 |
| `frontend/src/composables/useTripWorkspace.ts` | Create | 工作台核心状态机（会话、流式事件归约、断线自动补拉、页面恢复、`restart_trip` 切线程、后端取消、出发地补填、偏好、Trace 与地图-时间轴联动） |
| `frontend/src/composables/__tests__/useTripWorkspace.spec.ts` | Create | Task 2 状态机全面单测（含断线重连、`restart_trip`、取消与异常恢复） |
| `frontend/src/components/TopBar.vue` | Create | 顶栏：行程标题、外部数据源模式/降级胶囊、偏好与 Trace 抽屉按钮、移动端视图切换 |
| `frontend/src/components/TripHistoryDrawer.vue` | Create | 历史行程列表抽屉（支持 `parent_thread_id` 派生标识、新建行程、切换与级联删除） |
| `frontend/src/components/WorkerProgressCard.vue` | Create | 并行 Worker / 优化器 / Critic 实时节点进度卡 |
| `frontend/src/components/Hitl1Card.vue` | Create | HITL #1 卡片：推荐城市选择、带天气适宜度与 `confidence` 远期衰减标注的日期窗口选择、可选出发地与自然语言修订 |
| `frontend/src/components/Hitl2Card.vue` | Create | HITL #2 卡片：候选景点勾选、锚定酒店单选、饮食忌口快捷开关、自定义地点输入、服务端 `validation_errors` 标红提示与按域修订 |
| `frontend/src/components/ChatPanel.vue` | Create | 左侧协同栏：历史触发、欢迎引导与快捷示例、多轮对话流、嵌入式 HITL 卡片、快捷微调芯片与输入/停止栏 |
| `frontend/src/components/__tests__/HitlCards.spec.ts` | Create | Task 3 HITL #1/#2 交互、错误标红与协同栏事件单测 |
| `frontend/src/utils/amapLoader.ts` | Create | 高德 JS API 2.0 单例加载器（前置注入 `window._AMapSecurityConfig`，无 Key 或失败安全回退） |
| `frontend/src/components/ItineraryMap.vue` | Create | 右侧全景交互地图：高德地图按天分色折线/分型标点/双向定位 + 无 Key 真实 GCJ-02 坐标 SVG 拓扑降级地图 |
| `frontend/src/components/__tests__/ItineraryMap.spec.ts` | Create | Task 4 SVG 拓扑降级、按天筛选、图例与点击联动单测 |
| `frontend/src/components/TimelineTab.vue` | Create | 每日时间轴 Tab：天切换、天气与远期置信标注、精确时刻/通行耗时、避坑提示与安全来源 URL、攻略安全渲染、选中高亮 |
| `frontend/src/components/LogisticsTab.vue` | Create | 出行与住宿方案 Tab：出发地缺失一键补填表单（调 `PATCH /origin`）、城际交通方案、锚定酒店、分项预算与价格置信度标注 |
| `frontend/src/components/OptimizationTab.vue` | Create | 优化对比 Tab：优化版 vs `Greedy` / `Recall` / `Pure LLM` 通勤耗时、节省比例与硬约束零违约对比 |
| `frontend/src/components/PreferencesDrawer.vue` | Create | 「我的偏好档案」抽屉（读取、表单编辑、清空） |
| `frontend/src/components/TraceDrawer.vue` | Create | 「Trace & 三基线对比」技术透视抽屉（节点/Worker 瀑布耗时、并行加速比、Token、缓存命中率、高德调用与基线表） |
| `frontend/src/App.vue` | Create | 双栏工作台主布局与全局通知状态组装 |
| `frontend/src/components/__tests__/TabsAndDrawers.spec.ts` | Create | Task 5 3 Tab、出发地补填、安全链接、偏好与 Trace 抽屉组件单测 |
| `frontend/README.md` | Modify | 更新前端运行、构建、测试及高德 JS Key/安全密钥环境变量说明 |

---

### Task 1: 前端工程脚手架、设计令牌、API 类型契约、安全渲染器与 SSE 客户端核心

**Files:**
- Modify: `frontend/package.json`
- Modify: `frontend/vite.config.ts`
- Create: `frontend/tsconfig.json`
- Create: `frontend/tsconfig.node.json`
- Create: `frontend/index.html`
- Create: `frontend/.env.example`
- Create: `frontend/src/styles/main.css`
- Create: `frontend/src/main.ts`
- Create: `frontend/src/types/api.ts`
- Create: `frontend/src/utils/userId.ts`
- Create: `frontend/src/utils/safeRender.ts`
- Create: `frontend/src/api/client.ts`
- Create: `frontend/src/api/sse.ts`
- Test: `frontend/src/api/__tests__/sse.spec.ts`

**Interfaces:**
- Consumes: Phase 4A `/api/v1` REST & SSE JSON contracts
- Produces:
  - `src/types/api.ts`: 导出 `ErrorResponse`, `HealthResponse`, `TripSummaryDTO`, `TripDetailResponse`, `TripListResponse`, `DeleteTripResponse`, `PendingInterruptDTO`, `TripMessageDTO`, `TripItinerary`, `DayPlan`, `ScheduledStop`, `GroundedPOI`, `WeatherDay`, `DateWindowOption`, `DestinationOption`, `LogisticsAdvice`, `ItineraryMetrics`, `BaselineMetrics`, `UserPreferences`, `UserPreferencesUpdate`, `UpdateOriginResponse`, `RunTraceRecord`, `RunTraceSummary`, `TripTracesResponse`, `ChatStreamRequest`, `ResumeStreamRequest`, `RunEventsResponse`, `CancelRunResponse`, `SseEvent`（`run_started` / `heartbeat` / `node_update` / `hitl_interrupt` / `token_delta` / `itinerary_updated` / `trace_completed` / `error` / `run_cancelled` 联合类型）。
  - `src/utils/userId.ts`: `getOrCreateUserId(): string`, `USER_ID_STORAGE_KEY = "trip_agent_user_id"`。
  - `src/utils/safeRender.ts`: `sanitizeExternalUrl(url: string): string | null`, `parseSafeMarkdownLines(markdown: string): SafeMdLine[]`（将常见标题/列表/段落与安全 `http(s)` 链接拆成纯数据节点，避免 `v-html`）。
  - `src/api/client.ts`: `class ApiError extends Error { status: number; code: string; detail: string }`, `fetchHealth()`, `listTrips()`, `getTripDetail(threadId)`, `deleteTrip(threadId)`, `updateTripOrigin(threadId, payload)`, `getTripTraces(threadId)`, `getRunEventsJson(threadId, runId, after)`, `cancelRun(threadId, runId)`, `getPreferences()`, `putPreferences(payload)`, `deletePreferences()`。
  - `src/api/sse.ts`: `consumeSseResponse(response: Response, handlers: { onEvent: (ev: SseEvent) => void; onHeaders?: (headers: { threadId?: string; runId?: string }) => void }): Promise<void>`, `streamChat(req, handlers)`, `streamResume(threadId, req, handlers)`, `streamReplayEvents(threadId, runId, afterSeq, handlers)`。

- [ ] **Step 1: Scaffold frontend toolchain & dependencies, then write failing tests in `frontend/src/api/__tests__/sse.spec.ts`**

1. 更新 `frontend/package.json` 添加 dependencies（`lucide-vue-next`）、devDependencies（`tailwindcss`, `@tailwindcss/vite`, `vitest`, `@vue/test-utils`, `jsdom`）与 `"test": "vitest run"` 脚本；在 `frontend/` 执行 `npm install`。
2. 创建 `tsconfig.json`、`tsconfig.node.json`、`vite.config.ts`（配置 `tailwindcss()` + `test: { environment: 'jsdom', globals: true }`）、`index.html`、`.env.example`（含 `VITE_AMAP_JS_KEY=`、`VITE_AMAP_SECURITY_JS_CODE=`）。
3. 写入 `frontend/src/api/__tests__/sse.spec.ts` 覆盖 5 项断言（含 Review Focus #1、#2、#5）：
   - `test_parses_split_chunks_and_multibyte_utf8`: 用刻意在中文字符中间切开的多段 `Uint8Array` 流喂给 `consumeSseResponse`，断言完整解析 `run_started`、`token_delta`（中文无乱码）、`trace_completed`。
   - `test_non_2xx_response_throws_structured_api_error`: 模拟 HTTP `409` JSON `{"code":"RUN_IN_PROGRESS","message":"busy","detail":"active"}`，断言 `streamChat` 拒绝并抛出 `ApiError(status=409, code="RUN_IN_PROGRESS")`。
   - `test_api_client_injects_persistent_user_id_header`: 验证连续两次请求注入相同 UUID v4 `X-User-Id`，且 `fetchHealth` 不强制注入或可独立调用。
   - `test_sanitize_external_url_blocks_xss_schemes`: 验证 `https://example.com/a?x=1` 放行，而 `javascript:alert(1)` 与 `data:text/html,...` 返回 `null`。
   - `test_parse_safe_markdown_strips_raw_html_execution`: 验证 `<script>alert(1)</script>` 与 `[攻略](javascript:evil())` 被降级为纯文本片段而非可执行标签或危险链接。

- [ ] **Step 2: Run test to verify it fails**
Run (in `frontend/`): `npm test -- src/api/__tests__/sse.spec.ts`
Expected: FAIL (`Cannot find module '../sse'` / `'../../utils/safeRender'`)

- [ ] **Step 3: Implement `styles/main.css`, `main.ts`, `types/api.ts`, `utils/userId.ts`, `utils/safeRender.ts`, `api/client.ts`, `api/sse.ts`**
1. `styles/main.css` 定义 `@import "tailwindcss";` 与 `:root` 下完整的 `Cartographic Slate & Jade` CSS 变量、`tabular-nums` 工具类、与 `@media (prefers-reduced-motion: reduce)`。
2. `types/api.ts` 严格对照 Phase 4A 后端 `schemas/models.py`、`api/schemas.py` 与 `api/sse.py` 定义所有接口。
3. `utils/userId.ts` 生成并缓存 UUID v4 到 `localStorage.getItem("trip_agent_user_id")`，在无 `crypto.randomUUID` 的测试环境下提供安全 fallback。
4. `api/client.ts` 使用 `fetch` 统一处理响应与 `ErrorResponse` 反序列化抛出 `ApiError`。
5. `api/sse.ts` 使用 `response.body.getReader()` + `new TextDecoder("utf-8")` 传 `{ stream: true }` 解码，按 `\r?\n\r?\n` 分帧处理 `id:` / `event:` / `data:` 行，并在非 `response.ok` 时立即读取 JSON 抛出 `ApiError`（不卡死在读流）。

- [ ] **Step 4: Run tests & typecheck to verify pass**
Run (in `frontend/`): `npm test -- src/api/__tests__/sse.spec.ts` 和 `npx vue-tsc --noEmit`
Expected: All 5 tests PASS, `vue-tsc` exit 0.

- [ ] **Step 5: Commit**
```bash
git add frontend/package.json frontend/package-lock.json frontend/vite.config.ts frontend/tsconfig.json frontend/tsconfig.node.json frontend/index.html frontend/.env.example frontend/src/styles/main.css frontend/src/main.ts frontend/src/types/api.ts frontend/src/utils/userId.ts frontend/src/utils/safeRender.ts frontend/src/api/client.ts frontend/src/api/sse.ts frontend/src/api/__tests__/sse.spec.ts
git commit -m "feat(frontend): bootstrap Vite+Vue3+Tailwind stack, API types, safe renderer, and SSE client"
```

---

### Task 2: 工作台核心状态机 Composable（`useTripWorkspace.ts`）

**Files:**
- Create: `frontend/src/composables/useTripWorkspace.ts`
- Test: `frontend/src/composables/__tests__/useTripWorkspace.spec.ts`

**Interfaces:**
- Consumes: `src/types/api.ts`, `src/api/client.ts`, `src/api/sse.ts`
- Produces:
  - `useTripWorkspace()` 返回响应式状态与操作方法：
    - 状态：`health`, `trips`, `activeThreadId`, `activeRunId`, `lastSeq`, `isStreaming`, `isCancelling`, `streamError`, `messages`, `nodeUpdates`, `pendingInterrupt`, `itinerary`, `streamingText`, `latestTrace`, `tracesHistory`, `baselineComparison`, `preferences`, `selectedDayIndex`, `selectedPoiId`, `historyLoading`, `preferencesSaving`, `originUpdating`
    - 方法：`bootstrap()`, `loadTrips()`, `selectTrip(threadId)`, `startNewTripSession()`, `sendMessage(message)`, `submitHitlResume(payload)`, `stopCurrentRun()`, `removeTrip(threadId)`, `patchOriginCity(originCity, saveToPreferences?)`, `loadPreferences()`, `savePreferences(update)`, `resetPreferences()`, `loadTripTraces(threadId?)`, `selectDay(dayIndex)`, `focusPoi(poiId, dayIndex?)`

- [ ] **Step 1: Write failing tests in `frontend/src/composables/__tests__/useTripWorkspace.spec.ts`**

覆盖 6 个场景（含 Review Focus #2、#3、#4）：
1. `test_bootstrap_restores_pending_hitl_and_resumes_active_run_events`: 模拟加载带 `active_run_id="r-live"` 的行程时先回显已有快照，随后自动调用 `streamReplayEvents(tid, "r-live", 0)` 补齐实时流；加载停在 `waiting_hitl` 且 `active_run_id=null` 的行程时精确还原 `pendingInterrupt(hitl1)` 卡片。
2. `test_send_message_handles_stream_disconnect_and_auto_replays_after_seq`: 模拟 `streamChat` 收到 `seq=1 (run_started)` 与 `seq=2 (node_update)` 后意外中断（抛出非 `ApiError` 网络错误且未收到 `trace_completed`/`hitl_interrupt`），断言状态机自动调用 `streamReplayEvents(tid, rid, 2)` 补拉剩余事件直到收到 `hitl_interrupt` 或 `trace_completed`。
3. `test_restart_trip_switches_active_thread_and_preserves_parent_in_history`: 在同一条 `streamChat` 流内先收到 `T1/R1 (seq=1)` 再收到子线程 `run_started(thread_id="T2", parent_thread_id="T1", run_id="R2", seq=1)` 与后续事件，断言 `activeThreadId === "T2"`、`activeRunId === "R2"`、`lastSeq` 随 `R2` 正确更新，且随后调用 `submitHitlResume` 发往 `T2` 并刷新历史列表同时包含 `T1` 和 `T2`。
4. `test_409_or_403_api_error_resets_streaming_state_without_stuck_loading`: 模拟 `streamChat` 抛出 `ApiError(409, "RUN_IN_PROGRESS")`，断言 `isStreaming === false`、`streamError` 包含明确中文报错且未进入断线补拉死循环。
5. `test_stop_current_run_calls_backend_cancel_endpoint`: 模拟流运行中点击停止，断言调用 `cancelRun(activeThreadId, activeRunId)` 并复位流状态。
6. `test_patch_origin_and_delete_active_or_inactive_trip`: 断言 `patchOriginCity` 更新 `itinerary.request.origin_city`、`itinerary.logistics` 及 `preferences.origin_city`；`removeTrip(activeThreadId)` 删空当前画布并选中安全空态。

- [ ] **Step 2: Run test to verify it fails**
Run (in `frontend/`): `npm test -- src/composables/__tests__/useTripWorkspace.spec.ts`
Expected: FAIL (`Cannot find module '../useTripWorkspace'`)

- [ ] **Step 3: Implement `frontend/src/composables/useTripWorkspace.ts`**

关键实现约束：
- 流式事件归约器 `_handleSseEvent(ev)`：
  - `run_started`：若收到新 `ev.thread_id` / `ev.run_id`（含 `restart_trip` 子线程接力），更新 `activeThreadId = ev.thread_id`、`activeRunId = ev.run_id`、`lastSeq = ev.seq`，并清空上一旧 run 临时中断态；
  - `heartbeat`：忽略 `seq` 更新，仅刷新最近心跳时间戳；
  - `node_update`：按 `node + (worker_id || "")` 就地合并进度条条目并更新 `lastSeq`；
  - `hitl_interrupt`：写入 `pendingInterrupt` 并清空流式临时警告；
  - `token_delta`：增量拼接 `streamingText`，在 `trace_completed` 时固化为 assistant 消息气泡（流式无重复输出）；
  - `itinerary_updated`：更新 `itinerary`、重置 `selectedDayIndex = 1`（若当前越界）并同步更新行程列表摘要；
  - `trace_completed`：保存 `latestTrace`，标记本轮流式正常结束（不再触发断线补拉）；
  - `error`：写入 `streamError` 并标记本轮已收到终结事件；
  - `run_cancelled`：重置 `isStreaming = false` 并追加系统提示。
- 断线自动补拉循环：当 `streamChat` / `streamResume` 抛出非 `ApiError` 异常且既未收到 `hitl_interrupt` / `trace_completed` / `run_cancelled` / `error` 也未手动取消时，最多重连 3 次（指数退避 300ms/800ms/1500ms）调用 `streamReplayEvents(activeThreadId, activeRunId, lastSeq)`，彻底避免中途断连丢流。

- [ ] **Step 4: Run tests & typecheck to verify pass**
Run (in `frontend/`): `npm test` and `npx vue-tsc --noEmit`
Expected: All PASS

- [ ] **Step 5: Commit**
```bash
git add frontend/src/composables/useTripWorkspace.ts frontend/src/composables/__tests__/useTripWorkspace.spec.ts
git commit -m "feat(frontend): add useTripWorkspace state machine with replay, restart_trip, and cancel"
```

---

### Task 3: 顶栏、历史列表抽屉、实时进度卡与 HITL #1/#2 交互协同栏 UI

**Files:**
- Create: `frontend/src/components/TopBar.vue`
- Create: `frontend/src/components/TripHistoryDrawer.vue`
- Create: `frontend/src/components/WorkerProgressCard.vue`
- Create: `frontend/src/components/Hitl1Card.vue`
- Create: `frontend/src/components/Hitl2Card.vue`
- Create: `frontend/src/components/ChatPanel.vue`
- Test: `frontend/src/components/__tests__/HitlCards.spec.ts`

**Interfaces:**
- Consumes: `src/types/api.ts`, `src/utils/safeRender.ts`, `lucide-vue-next`
- Produces:
  - `TopBar.vue`: props(`tripTitle`, `destination`, `health`, `mobilePane`, `isStreaming`), emits(`open-history`, `open-preferences`, `open-traces`, `new-trip`, `update:mobilePane`) — 渲染数据源模式胶囊（LLM/高德/天气/搜索，当任一为 `mock` 时明确提示离线 Mock 模式）。
  - `TripHistoryDrawer.vue`: props(`open`, `trips`, `activeThreadId`, `loading`), emits(`close`, `select-trip`, `delete-trip`, `new-trip`) — 展示历史行程、`parent_thread_id` 重开派生标签与删除按钮。
  - `WorkerProgressCard.vue`: props(`nodes`, `isStreaming`) — 显示各节点及 `worker_pois`/`worker_hotels`/`worker_restaurants` 状态与耗时（`tabular-nums`）。
  - `Hitl1Card.vue`: props(`payload`, `disabled`), emits(`submit(ResumeStreamRequest)`) — 推荐城市卡片（入口 B）、带适宜度分和 `confidence === "medium"`（“远期气象参考”）/ `"climate_only"`（“气候特征参考”）角标的日期窗口单选、可选出发地输入、以及自然语言重新沟通框（`action: "revise"`）。
  - `Hitl2Card.vue`: props(`payload`, `disabled`), emits(`submit(ResumeStreamRequest)`) — 候选景点复选（含必去/室内标签）、锚定酒店单选、饮食忌口快捷开关、自定义景点/酒店输入、`payload.validation_errors` 显式红色告警横幅，以及按域自然语言修改输入框（`action: "revise"`）。
  - `ChatPanel.vue`: 完整左侧协同栏，含开场快捷示例芯片、消息时间流（安全文本渲染）、嵌入式 `WorkerProgressCard` / `Hitl1Card` / `Hitl2Card`、生成后快捷微调芯片（“第 2 天改轻松些” / “晚餐换火锅” / “帮我换家更近的酒店”）以及底部“发送 / 停止生成”操作栏。

- [ ] **Step 1: Write failing tests in `frontend/src/components/__tests__/HitlCards.spec.ts`**

覆盖 4 个测试：
1. `test_hitl1_card_renders_confidence_badges_and_emits_confirm_payload`: 挂载 `Hitl1Card`，验证 `medium` 置信窗口显示 `"远期气象参考"`、选中推荐城市/日期窗口并填写出发地 `"上海"` 后点击确认，触发 `submit` 事件且载荷包含 `action: "confirm"`、`destination`、`start_date`、`days`、`origin_city`。
2. `test_hitl2_card_displays_validation_errors_and_emits_custom_pois`: 传入含 `validation_errors: ["未能在杭州锚定景点「西湖海底水晶宫」"]` 的 `HITL2Payload`，断言页面醒目展示错误信息；修改自定义景点为 `"灵隐寺"` 并切换忌口标签后点击确认，触发正确的 `selected_poi_ids`、`selected_hotel_id`、`custom_pois`、`dietary_restrictions`。
3. `test_hitl2_revise_emits_revise_action_with_message`: 在 HITL #2 修改输入框填写 `"只换一家西湖边更安静的酒店"` 并点击提交修改，断言触发 `{ action: "revise", message: "只换一家西湖边更安静的酒店" }`。
4. `test_topbar_renders_degraded_mock_capsules_without_emoji`: 传入 `health.modes = { llm: "mock", amap: "mock", weather: "open_meteo", search: "mock" }`，断言胶囊文案清楚提示 `Mock` 与 `Open-Meteo` 且无任何 Emoji 字符。

- [ ] **Step 2: Run test to verify it fails**
Run (in `frontend/`): `npm test -- src/components/__tests__/HitlCards.spec.ts`
Expected: FAIL (`Cannot find module '../Hitl1Card.vue'`)

- [ ] **Step 3: Implement `TopBar.vue`, `TripHistoryDrawer.vue`, `WorkerProgressCard.vue`, `Hitl1Card.vue`, `Hitl2Card.vue`, `ChatPanel.vue`**
严格遵守 Design System 色板（`#0F766E` 主色、`#B45309` 气象警告、`#DC2626` 错误提示）与 `lucide-vue-next` 矢量图标要求。

- [ ] **Step 4: Run tests & typecheck to verify pass**
Run (in `frontend/`): `npm test -- src/components/__tests__/HitlCards.spec.ts` 和 `npx vue-tsc --noEmit`
Expected: All 4 tests PASS, `vue-tsc` exit 0.

- [ ] **Step 5: Commit**
```bash
git add frontend/src/components/TopBar.vue frontend/src/components/TripHistoryDrawer.vue frontend/src/components/WorkerProgressCard.vue frontend/src/components/Hitl1Card.vue frontend/src/components/Hitl2Card.vue frontend/src/components/ChatPanel.vue frontend/src/components/__tests__/HitlCards.spec.ts
git commit -m "feat(frontend): add TopBar, HistoryDrawer, WorkerProgressCard, HITL cards, and ChatPanel"
```

---

### Task 4: 右侧全景交互地图与高德安全加载 / SVG 拓扑降级（`amapLoader.ts` & `ItineraryMap.vue`）

**Files:**
- Create: `frontend/src/utils/amapLoader.ts`
- Create: `frontend/src/components/ItineraryMap.vue`
- Test: `frontend/src/components/__tests__/ItineraryMap.spec.ts`

**Interfaces:**
- Consumes: `TripItinerary`, `DayPlan`, `ScheduledStop`, `GroundedPOI`
- Produces:
  - `src/utils/amapLoader.ts`:
    - `loadAMapSdk(jsKey?: string, securityJsCode?: string): Promise<any | null>`（当 `jsKey` 为空时直接返回 `null`；有 `jsKey` 时先写 `window._AMapSecurityConfig = { securityJsCode }` 再动态注入高德 2.0 JS SDK，加载异常时安全捕获返回 `null`）
  - `src/components/ItineraryMap.vue`:
    - Props: `itinerary: TripItinerary | null`, `selectedDayIndex: number`, `selectedPoiId: string | null`
    - Emits: `select-poi(poiId: string, dayIndex: number)`, `select-day(dayIndex: number)`
    - 渲染逻辑：优先尝试初始化高德交互地图（按天切换/全览，景点/餐饮/酒店分色标点与路线折线，点击/选中高亮 InfoWindow）；当无 Key 或加载失败时，自动在同容器无缝展示基于真实经纬度边界等比映射的 **交互式 SVG 拓扑图**（含节点连线、起终点酒店菱形标识、餐厅琥珀标记、景点序号圆标、按天着色图例及点击同步选中时间轴）。

- [ ] **Step 1: Write failing tests in `frontend/src/components/__tests__/ItineraryMap.spec.ts`**

覆盖 4 个测试（含 Review Focus #5）：
1. `test_amap_loader_injects_security_config_before_script_and_falls_back_when_no_key`: 验证无 Key 时 `loadAMapSdk("")` 返回 `null` 不插脚本；有 Key 时在插入 `<script>` 前 `window._AMapSecurityConfig.securityJsCode` 已生效，脚本 `onerror` 时安全返回 `null`。
2. `test_itinerary_map_renders_svg_fallback_with_all_day_stops_when_no_key`: 挂载含 2 天行程与酒店锚点的 `ItineraryMap`，验证未配置 Key 时不白屏、无报错、渲染交互式 `<svg>` 拓扑图且清楚标注“未配置高德 JS Key — 已切换真实坐标拓扑图”。
3. `test_map_day_filter_and_poi_click_emit_selection`: 切换“第 2 天”筛选并点击站点标记，断言向父组件派发 `select-day(2)` 与 `select-poi(poiId, 2)`，且高亮态随着 `selectedPoiId` prop 响应变化。
4. `test_itinerary_map_empty_state_renders_helpful_prompt`: 传入 `itinerary=null` 时渲染引导态提示而非空白区域。

- [ ] **Step 2: Run test to verify it fails**
Run (in `frontend/`): `npm test -- src/components/__tests__/ItineraryMap.spec.ts`
Expected: FAIL (`Cannot find module '../ItineraryMap.vue'`)

- [ ] **Step 3: Implement `frontend/src/utils/amapLoader.ts` and `frontend/src/components/ItineraryMap.vue`**

- [ ] **Step 4: Run tests & typecheck to verify pass**
Run (in `frontend/`): `npm test -- src/components/__tests__/ItineraryMap.spec.ts` and `npx vue-tsc --noEmit`
Expected: All 4 tests PASS, `vue-tsc` exit 0.

- [ ] **Step 5: Commit**
```bash
git add frontend/src/utils/amapLoader.ts frontend/src/components/ItineraryMap.vue frontend/src/components/__tests__/ItineraryMap.spec.ts
git commit -m "feat(frontend): add AMap 2.0 loader with security config and coordinate SVG fallback map"
```

---

### Task 5: 右侧下部 3 Tab、偏好档案抽屉、Trace 透视抽屉与 `App.vue` 总装配

**Files:**
- Create: `frontend/src/components/TimelineTab.vue`
- Create: `frontend/src/components/LogisticsTab.vue`
- Create: `frontend/src/components/OptimizationTab.vue`
- Create: `frontend/src/components/PreferencesDrawer.vue`
- Create: `frontend/src/components/TraceDrawer.vue`
- Create: `frontend/src/App.vue`
- Test: `frontend/src/components/__tests__/TabsAndDrawers.spec.ts`

**Interfaces:**
- Consumes: `useTripWorkspace`, `safeRender.ts`, `TopBar`, `TripHistoryDrawer`, `ChatPanel`, `ItineraryMap`, `lucide-vue-next`
- Produces:
  - `TimelineTab.vue`: 按天切换，显示当日天气与 `confidence` 标注、逐站时刻与通勤时长/方式、室内/必去标签、点击站点联动 `select-poi` 高亮地图、hard-constraint violations 横幅、安全来源 URL 列表与攻略 Markdown 安全分段展示。
  - `LogisticsTab.vue`: 当 `logistics?.origin_city` 为空时提供一键补填出发城市输入框与提交按钮（触发 `update-origin` -> `PATCH /api/v1/trips/{tid}/origin`）；有出发地时展示城际高铁/航班建议与接驳指引、锚定酒店卡、分项费用及 `price_source` / `price_confidence` 标注。
  - `OptimizationTab.vue`: 展示 `ItineraryMetrics`（实体锚定率 `itinerary_grounded_rate`、总通勤、节省比例 `transit_saved_percent`、违约数）与 `baselines`（`greedy_nearest_neighbor` / `recall_order` / `pure_llm` 若存在）直观柱状对比条。
  - `PreferencesDrawer.vue`: 「我的偏好档案」抽屉，支持编辑 `origin_city`、`travelers`、`pace`、`budget_cny`、`budget_scope`、`transport_mode`、`dietary_restrictions`、`preferences`、`avoid` 与一键清空（`DELETE /api/v1/profile/preferences`）。
  - `TraceDrawer.vue`: 「Trace & 三基线对比」抽屉，展示最新 `RunTraceSummary`（总耗时、LLM 调用/Tokens、并行加速比 `parallel_speedup`、缓存命中率 `cache_hit_rate`、高德调用数 `map_api_calls`、Critic 修复轮数、数据源状态、以及全部 `spans` 耗时瀑布列表）与多轮历史 Trace 记录。
  - `App.vue`: 初始化 `useTripWorkspace().bootstrap()`，完成 52px 顶栏 + 双栏工作台 + 3 Tab + 抽屉完整连线与移动端视图切换。

- [ ] **Step 1: Write failing tests in `frontend/src/components/__tests__/TabsAndDrawers.spec.ts`**

覆盖 5 个测试：
1. `test_timeline_tab_shows_weather_confidence_stops_and_safe_source_links`: 验证渲染天气远期标注（`"远期气象参考"`）、站点精确时刻与通勤分钟、`https://` 来源正常渲染 `target="_blank"` 而 `javascript:` 来源被过滤。
2. `test_logistics_tab_quick_origin_fill_emits_patch_payload`: 当 `origin_city` 为空时输入 `"北京"` 并点击“补充出发地”，断言触发 `update-origin` 事件并显示 loading/禁用防重提交。
3. `test_optimization_tab_renders_metrics_and_baseline_comparison`: 传入含 `greedy_nearest_neighbor` 与 `recall_order` 基线数据的 `metrics`，断言正确显示 `100%` 锚定率、节省百分比与违约对比。
4. `test_preferences_drawer_saves_and_resets_preferences`: 修改节奏与忌口并保存触发 `save` 事件；点击清空触发 `reset` 事件。
5. `test_trace_drawer_renders_parallel_speedup_cache_hit_and_spans`: 验证显示 `parallel_speedup`、`cache_hit_rate`、`total_tokens` 与各节点 `spans` 耗时条目。

- [ ] **Step 2: Run test to verify it fails**
Run (in `frontend/`): `npm test -- src/components/__tests__/TabsAndDrawers.spec.ts`
Expected: FAIL (`Cannot find module '../TimelineTab.vue'`)

- [ ] **Step 3: Implement `TimelineTab.vue`, `LogisticsTab.vue`, `OptimizationTab.vue`, `PreferencesDrawer.vue`, `TraceDrawer.vue`, `App.vue`**

- [ ] **Step 4: Run full frontend tests & build check**
Run (in `frontend/`): `npm test` and `npm run build`
Expected: All Vitest tests PASS, `vue-tsc --noEmit && vite build` exits 0 cleanly.

- [ ] **Step 5: Commit**
```bash
git add frontend/src/components/TimelineTab.vue frontend/src/components/LogisticsTab.vue frontend/src/components/OptimizationTab.vue frontend/src/components/PreferencesDrawer.vue frontend/src/components/TraceDrawer.vue frontend/src/App.vue frontend/src/components/__tests__/TabsAndDrawers.spec.ts
git commit -m "feat(frontend): add 3 detail tabs, preferences and trace drawers, and main workbench App"
```

---

### Task 6: 构建门禁、本地前后端全链路联调、浏览器视觉验收与文档更新

**Files:**
- Modify: `frontend/README.md`

**Interfaces:**
- Consumes: 后端单进程服务（`python -m trip_agent.main`，端口 `8000`）+ 前端开发服务（`npm run dev`，端口 `5173`）

- [ ] **Step 1: Update `frontend/README.md`**
补充准确的安装、开发联调（前后端分别启动命令）、Vitest (`npm test`)、构建 (`npm run build`) 及 `.env` 环境变量（`VITE_AMAP_JS_KEY`、`VITE_AMAP_SECURITY_JS_CODE`）说明。

- [ ] **Step 2: Run frontend build & test gates**
Run (in `frontend/`):
- `npm test`
- `npm run build`
Expected: All unit/component tests PASS; `vue-tsc --noEmit && vite build` completes with 0 errors and produces `frontend/dist/`.

- [ ] **Step 3: Run backend regression gate**
Run (in `backend/`):
- `.venv\Scripts\python.exe -m ruff format --check src tests scripts ..\eval`
- `.venv\Scripts\python.exe -m ruff check src tests scripts ..\eval`
- `.venv\Scripts\python.exe -m pytest -q`
Expected: 196+ passed, ruff clean.

- [ ] **Step 4: Execute local full-stack integration & browser verification**
1. 启动本地后端（`backend\.venv\Scripts\python.exe -m trip_agent.main`）与前端（`frontend`: `npm run dev`），通过 `/api/v1/health` 验证 `modes`（检查当前 `.env` 是真实 `deepseek` + `open_meteo` 还是降级模式）。
2. 通过浏览器实际打开 `http://127.0.0.1:5173/`：
   - 验证首屏双栏布局、顶栏模式胶囊、无控制台报错、SVG 矢量图标与移动端切换无溢出；
   - 执行至少 1 次完整端到端规划（含 HITL #1/#2 确认、时间轴与地图联动、补充出发地、打开偏好抽屉与 Trace 抽屉，并在后端启用真实 `LLM_API_KEY` + `Open-Meteo` 时实测真实规划与 1 次局部微调）；
   - 关闭联调测试进程并检查临时数据整洁。

- [ ] **Step 5: Commit**
```bash
git add frontend/README.md
git commit -m "docs(frontend): update Phase 4B workbench setup and verification guide"
```
