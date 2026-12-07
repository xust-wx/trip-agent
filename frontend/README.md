# TripAgent Frontend (Vue 3 + Vite + TypeScript)

TripAgent Phase 4B 交互式多智能体行程规划工作台前端，基于 **Vue 3 + Vite + TypeScript + Tailwind CSS v4** 构建，通过 SSE 与后端 FastAPI / LangGraph 引擎实时联动。

## 核心功能模块

- **顶部状态与抽屉入口（`TopBar`）**：展示当前行程标题、后端各模块运行模式（LLM / AMap / Weather / Search 为真实或 Mock），提供「历史行程」「偏好设置」「执行追踪」三个抽屉入口。
- **左侧 Copilot 对话与实时流（`ChatPanel` + `WorkerProgressCard`）**：支持自然语言需求输入与多轮会话，通过 SSE 实时展示节点执行进度（意图解析 → 候选召回 → 实景锚定 → TSPTW 时空优化 → Critic 校验），并内联渲染 **HITL-1 规划方向确认卡片** 与 **HITL-2 重排确认卡片**。
- **右侧全景路线地图（`ItineraryMap`）**：支持按天筛选（`全部天数` / `第 N 天`）与 POI 点击双向联动高亮；优先使用高德地图 JS API 2.0 渲染，并在无 Key 或加载失败时自动切换为内置交互式 SVG 真实坐标拓扑图。
- **多标签详情视图**：
  - `每日时间轴`（`TimelineTab`）：按天展示每日天气、酒店锚点与分时段景点/餐饮停靠卡片，并与地图 POI 选中态同步。
  - `出行与住宿`（`LogisticsTab`）：汇总城际交通方案、酒店锚点及核验来源标记。
  - `优化对比`（`OptimizationTab`）：可视化展示 TSPTW 优化前后的跨城/跨区折返耗时与距离对比指标。

---

## 1. 安装依赖

```powershell
cd D:\Code\Projects\PyProjects\trip-agent\frontend
npm install
```

---

## 2. 环境变量配置与地图降级说明

可参考 `frontend\.env.example`，在 `frontend\.env.local`（或 `frontend\.env`）中按需配置以下变量：

```dotenv
# 可选：后端 API 基础地址。留空时由 Vite 开发服务器 /api 代理转发至 http://127.0.0.1:8000
VITE_API_BASE_URL=

# 可选：高德开放平台 Web 端（JS API 2.0）Key
VITE_AMAP_JS_KEY=

# 可选：高德 JS API 2.0 配套安全密钥（将在加载高德脚本前写入 window._AMapSecurityConfig）
VITE_AMAP_SECURITY_JS_CODE=
```

### 高德地图与 SVG 真实坐标拓扑回退行为

`ItineraryMap` 与 `src/utils/amapLoader.ts` 内置了完整的无 Key / 故障降级策略，确保离线、测试或无高德前端 Key 时界面与交互仍可完整使用：

1. **已配置 `VITE_AMAP_JS_KEY` 且脚本加载成功**：
   - 加载 `https://webapi.amap.com/maps?v=2.0&key=...` 前自动设置 `window._AMapSecurityConfig.securityJsCode`。
   - 为避免在空状态隐藏容器中初始化失败，组件仅在存在实际行程坐标数据时才实例化 `AMap.Map` 并绘制折线与标记点，顶部状态提示为「高德地图交互视图」。
2. **未配置 `VITE_AMAP_JS_KEY`（`fallback_no_key`）**：
   - `loadAMapSdk` 直接返回 `null`，不会发起外部脚本请求；地图自动切换为 **SVG 真实坐标拓扑图**，顶部显示「未配置高德 JS Key — 已切换真实坐标拓扑图」。
3. **配置了 Key 但脚本加载失败或运行时异常（`fallback_error`）**：
   - 自动降级为 **SVG 真实坐标拓扑图**，顶部显示「高德地图加载失败 — 已切换真实坐标拓扑图」。
4. **SVG 拓扑图交互一致性**：
   - 基于后端返回的真实经纬度做归一化投影，保留分天色板折线轨迹、酒店锚点、餐饮/景点标记与「按天筛选 / 点击 POI 联动时间轴」交互能力。

---

## 3. 本地全栈联调启动（Windows PowerShell 5.1）

需分别启动后端与前端两个服务进程：

### 终端 1：启动后端 API 服务

```powershell
cd D:\Code\Projects\PyProjects\trip-agent\backend
.\.venv\Scripts\python.exe -m trip_agent.main
```

- `trip_agent.main` 使用 Uvicorn 以单进程模式（`workers=1`）启动，确保 SQLite 检查点与运行锁一致性。
- 默认监听 `http://127.0.0.1:8000`，默认允许 `http://localhost:5173` 与 `http://127.0.0.1:5173` 的 CORS 访问。

### 终端 2：启动前端开发服务器

```powershell
cd D:\Code\Projects\PyProjects\trip-agent\frontend
npm run dev
```

- Vite 开发服务器默认端口为 `5173`（访问 `http://127.0.0.1:5173` 或 `http://localhost:5173`）。
- 当 `VITE_API_BASE_URL` 留空时，`vite.config.ts` 会将 `/api/*` 请求（含 SSE 流）自动代理至 `http://127.0.0.1:8000`。

---

## 4. 测试、类型检查与构建门禁

`package.json` 提供以下脚本（在 `D:\Code\Projects\PyProjects\trip-agent\frontend` 下执行）：

```powershell
# 运行 Vitest 单元测试（对应 package.json 中 "vitest run"）
npm test

# 运行 TypeScript 严格类型检查与 Vite 生产构建（"vue-tsc --noEmit && vite build"）
npm run build

# 本地预览 dist/ 生产构建产物（"vite preview"）
npm run preview
```

如需在提交前同步复核后端代码规范与回归测试，可在 `D:\Code\Projects\PyProjects\trip-agent\backend` 下依次执行（PowerShell 5.1 语法）：

```powershell
.\.venv\Scripts\python.exe -m ruff format --check src tests scripts ..\eval; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
.\.venv\Scripts\python.exe -m ruff check src tests scripts ..\eval; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
.\.venv\Scripts\python.exe -m pytest -q
```
