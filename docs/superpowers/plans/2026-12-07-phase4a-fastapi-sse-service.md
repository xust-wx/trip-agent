# TripAgent 2.0 Phase 4A（FastAPI 可恢复 SSE 服务与 REST API 层）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 Phase 3 `TripSessionRunner` 与双库持久化底座之上，构建完整的 FastAPI `/api/v1` REST 与可恢复 SSE 流式服务（含 `X-User-Id` 强越权防护、HTTP 409 原子并发锁、与 HTTP 解耦的独立后台 `asyncio.Task` 编排、15s 心跳与 `events?after={seq}` 断线补拉、`restart_trip` 同流子线程接力、取消协作、启动期僵死恢复、后台异步长期记忆提炼及一键补填出发地），为 Phase 4B Vue 3 前端工作台提供零歧义的线上契约。

**Architecture:** 复用 `TripSessionRunner`、`AppDatabase` 与 `AsyncSqliteSaver`，先在运行时衔接层将“鉴权 + 原子抢锁 + HITL 前置状态校验”拆分为同步准备阶段（`prepare_chat_run` / `prepare_resume_run`），确保所有 `401/403/404/409` 在 `StreamingResponse` 发出 `200 OK` 之前精确拒绝；再由 `api/run_manager.py` 将图执行托管为独立后台 `asyncio.Task` 并提供 `run_events` 落库回放 + 实时广播双通道（按 `(run_id, seq)` 去重）及主流程外异步记忆任务；最后按职责拆分 `routes_meta.py`、`routes_trips.py`、`routes_stream.py` 并由 `create_app` 的 `lifespan` 统一执行启动期僵死恢复与优雅关闭。

**Tech Stack:** Python 3.13 (`>=3.11`), FastAPI (`>=0.115.0`), Uvicorn (`--workers 1`), httpx (`ASGITransport` 测试), Pydantic v2, aiosqlite, LangGraph `1.2.25`, pytest, pytest-asyncio, ruff (`line-length = 100`, `E501` enabled).

**Spec:** [docs/superpowers/specs/2026-12-03-trip-agent-redesign-design.md](file:///D:/Code/Projects/PyProjects/trip-agent/docs/superpowers/specs/2026-12-03-trip-agent-redesign-design.md)（本计划覆盖第 7 节阶段 4 的后端子系统 Phase 4A；Vue 3 工作台与本地全链路联调由独立的 Phase 4B 计划承接）

---

## Global Constraints

- **严格匿名身份与越权防线**：除 `GET /api/v1/health` 外，所有 `/api/v1/*` 路由强制要求非空 `X-User-Id` 请求头（缺失或纯空白返回 `401 MISSING_USER_ID`）；所有 `/api/v1/trips/{thread_id}/*` 路由（含 `chat`、`resume`、`GET`、`DELETE`、`PATCH /origin`、`traces`、`events`、`cancel`）均必须先查 `app.db.trips` 校验 `trips.user_id == X-User-Id`，不归属一律 `403 TRIP_ACCESS_DENIED`，不存在一律 `404 TRIP_NOT_FOUND`，绝不直接透传 `thread_id` 访问 Checkpoint。
- **预检前置，禁止 200 SSE 掩盖 4xx 业务错**：鉴权、`thread_id` 归属检查、`trips.active_run_id` SQL 原子抢锁（失败返回 `409 RUN_IN_PROGRESS`）与 `resume/stream` 的 HITL 挂起态校验（失败立即释放锁并返回 `409 INVALID_HITL_STATE`）必须在返回 `StreamingResponse` 之前完成。
- **单进程部署与独立后台任务解耦**：基于 SQLite 明确按单 worker 进程部署（`uvicorn --workers 1`）；每次规划/恢复运行托管在独立后台 `asyncio.Task` 中，客户端断开 SSE 连接仅注销该订阅者，绝不中断后台运行，所有事件持续落库 `app.db.run_events` 供 `GET /events?after={seq}` 补拉。
- **SSE 帧契约与心跳**：每条业务事件同时包含 `id: {seq}`、`event: {event_type}` 与 JSON `data`（必含 `seq`、`type`、`run_id`、`thread_id`）；覆盖 `run_started`、`heartbeat`（默认每 15s，不落 `run_events`、`seq=null`）、`node_update`、`hitl_interrupt`、`token_delta`、`itinerary_updated`、`trace_completed`、`error`（结构化 `code`/`message`/`recoverable`）及 `run_cancelled`。
- **`restart_trip` 同流接力与原线程只读保护**：触发 `restart_trip` 时不覆盖旧 `thread_id` 的行程与 Checkpoint，服务端新建带 `parent_thread_id=原ID` 的子 `thread_id` 并在**同一条 SSE 流**内下发新的 `run_started(run_id, thread_id, parent_thread_id)` 继续流转；同时将新 `(child_thread_id, child_run_id)` 注册至同一后台运行句柄以支持取消。
- **启动期僵死恢复与热路径外记忆**：FastAPI `lifespan` 启动时必须调用 `app_db.recover_stale_runs()` 将残留 `status='planning'` 或 `active_run_id IS NOT NULL` 置为 `status='failed', active_run_id=NULL` 并清理过期 `run_events`；`MemoryExtractor` 移出 SSE 热路径，在 `trace_completed` 发出且流收尾后于后台任务异步执行，绝不拖慢流结束。
- **级联隐私删除与向后兼容**：`DELETE /api/v1/trips/{thread_id}` 若命中运行中任务必须先取消并等待其退出再调用 `delete_trip_everywhere` 同时清理 `app.db` 与 `checkpoints.db`；Phase 1–3 既有 156 项 `pytest` 测试必须保持 100% 绿灯，离线零真实 API 费用。
- **代码质量门禁**：在 `backend/` 下运行 `ruff format --check src tests scripts ..\eval`、`ruff check src tests scripts ..\eval` 与 `pytest -v` 必须全绿。

## Review Focus

以下 5 类最易在真实线上与前端联调中暴露的高危缺陷已逐一绑定至对应 Task 的测试断言钉死：
1. **SSE 响应头先发 `200 OK` 导致 `409 RUN_IN_PROGRESS` / `403` / `409 INVALID_HITL_STATE` 无法被 HTTP 状态码捕获** → 由 **Task 1** 与 **Task 4** 断言冲突请求与非法状态恢复直接返回精确 `409` / `403` JSON 响应而非 `text/event-stream` 钉死。
2. **客户端中途断开 SSE 意外取消后台 LangGraph 任务或遗留 `active_run_id` 死锁** → 由 **Task 2** 与 **Task 4** 模拟读到前 2 条事件即主动关闭流，断言后台任务持续执行至终态、锁已释放，且 `GET /events?after=2` 完整补拉剩余事件钉死。
3. **`events?after={seq}` 在 DB 回放与实时队列订阅切换窗口丢事件/重复事件，或 `restart_trip` 子 run `seq=1` 被错误去重吞掉** → 由 **Task 2** 与 **Task 5** 通过先订阅再查库 + 按 `(run_id, seq)` 去重，断言无空洞无重复且同条 SSE 流完整收到父子两次 `run_started` 钉死。
4. **`DELETE /trips/{thread_id}` 删除正在运行中的行程时，后台 Task 收尾写回 `run_traces`/`checkpoints.db` 残留幽灵隐私数据** → 由 **Task 3** 与 **Task 5** 断言删除运行中行程会先取消并等任务退出，再清理双库后 `app.db` 三表与 `checkpoints.db` 均彻底为空钉死。
5. **`PUT /profile/preferences` 请求体伪造他人 `user_id` 越权覆盖，或慢速 `MemoryExtractor` 阻塞 SSE 流关闭** → 由 **Task 2**（注入延迟 `MemoryExtractor` 断言 SSE 在其完成前已关闭且后台最终落库）与 **Task 3**（伪造 body `user_id` 仍只写当前 `X-User-Id`）分别钉死。

---

## File Structure

| 文件 | 动作 | 职责 |
| :--- | :--- | :--- |
| `backend/src/trip_agent/core/config.py` | Modify | 增加 `sse_heartbeat_seconds`（默认 `15.0`）、`run_event_retention_seconds`（默认 `86400`）、`cors_origins` 配置项 |
| `backend/src/trip_agent/storage/app_db.py` | Modify | 新增 `update_trip_itinerary_snapshot`（要求无活跃锁）、`get_latest_run_id`、`has_run_for_thread` 辅助方法 |
| `backend/src/trip_agent/agent/nodes_entry.py` | Modify | `general_responder` 在注入 `tracer` 时发送 `token_delta` 事件，使常规问答与境外替代推荐在 SSE 实时可见 |
| `backend/src/trip_agent/agent/nodes_workers.py` | Modify | 抽离公共 `build_logistics_advice(city, origin_city, traveler_count, map_service)` 供 Worker C 与 `PATCH /origin` 复用 |
| `backend/src/trip_agent/agent/graph.py` | Modify | 引入 `PreparedRun`、`InvalidResumeStateError`、预锁准备/执行分离 API、`record_sink`（传递带 `seq` 的 `RunEventRecord`）、失败路径 `error` 事件及检查点状态读取辅助 `get_pending_interrupt` / `inspect_thread_snapshot` |
| `backend/src/trip_agent/agent/__init__.py` | Modify | 导出 `PreparedRun`、`InvalidResumeStateError`、`build_logistics_advice` |
| `backend/src/trip_agent/api/sse.py` | Create | SSE 文本帧序列化（`format_sse_event`、`format_heartbeat_event`）与错误帧构造 |
| `backend/src/trip_agent/api/run_manager.py` | Create | `RunManager`：后台独立 `asyncio.Task` 生命周期管理、DB 回放+实时广播无缝去重、心跳、`restart_trip` 子 run 注册、协作取消、热路径外异步记忆调度与 `shutdown()` |
| `backend/src/trip_agent/api/schemas.py` | Create | 全部 `/api/v1` 请求/响应 Pydantic 模型与统一错误响应模型 `ErrorResponse` |
| `backend/src/trip_agent/api/deps.py` | Create | `AppContainer` 依赖容器、`require_user_id`（`X-User-Id` 强校验）、`get_container` |
| `backend/src/trip_agent/api/routes_meta.py` | Create | `GET /api/v1/health`、`GET/PUT/DELETE /api/v1/profile/preferences` |
| `backend/src/trip_agent/api/routes_trips.py` | Create | `GET /api/v1/trips`、`GET/DELETE /api/v1/trips/{thread_id}`、`PATCH /api/v1/trips/{thread_id}/origin`、`GET /api/v1/trips/{thread_id}/traces` |
| `backend/src/trip_agent/api/routes_stream.py` | Create | `POST /api/v1/trips/chat/stream`、`POST /api/v1/trips/{thread_id}/resume/stream`、`GET /api/v1/trips/{thread_id}/runs/{run_id}/events`（SSE/JSON）、`POST /api/v1/trips/{thread_id}/runs/{run_id}/cancel` |
| `backend/src/trip_agent/api/app.py` | Create | `create_app` 应用工厂、`lifespan`（启动僵死恢复、过期事件清理、关闭收尾）、CORS、异常映射及默认 `app` 实例 |
| `backend/src/trip_agent/api/__init__.py` | Modify | 导出 `create_app`、`app`、`RunManager` |
| `backend/src/trip_agent/main.py` | Create | Uvicorn 单 worker 启动入口（`python -m trip_agent.main`） |
| `backend/tests/test_api_runtime_hooks.py` | Create | Task 1 运行时预锁准备、`record_sink`、`error`/`token_delta` 事件、公共物流生成与 `AppDatabase` 新方法测试 |
| `backend/tests/test_api_run_manager.py` | Create | Task 2 `RunManager` 断线续跑、补拉去重、心跳、`restart_trip` 同流接力、取消与异步记忆非阻塞测试 |
| `backend/tests/test_api_rest_endpoints.py` | Create | Task 3 REST 路由、鉴权越权、`lifespan` 僵死恢复、级联删除、偏好防伪造与一键补填出发地测试 |
| `backend/tests/test_api_sse_and_concurrency.py` | Create | Task 4 流式路由、HTTP 409 并发锁/非法状态拦截、越权防护、断线补拉（SSE & JSON）与取消恢复测试 |
| `backend/tests/test_api_e2e_flows.py` | Create | Task 5 API 端到端集成测试（入口 B、HITL #2 纠错、局部微调、同流 `restart_trip`、境外拦截、运行中删除） |

---

### Task 1: 运行时衔接层增强（预锁分离、`record_sink`、`error` 事件、公共物流与仓储辅助）

**Files:**
- Modify: `backend/src/trip_agent/core/config.py:72-83`
- Modify: `backend/src/trip_agent/storage/app_db.py:350-616`
- Modify: `backend/src/trip_agent/agent/nodes_entry.py:368-401`
- Modify: `backend/src/trip_agent/agent/nodes_workers.py:191-257,385-417`
- Modify: `backend/src/trip_agent/agent/graph.py:78-105,437-981`
- Modify: `backend/src/trip_agent/agent/__init__.py`
- Test: `backend/tests/test_api_runtime_hooks.py`

**Interfaces:**
- Consumes: `AppDatabase`, `AsyncSqliteSaver`, `TripSessionRunner`, `RunEventRecord`, `TripItinerary`, `LogisticsAdvice`, `MapService`
- Produces:
  - `Settings`: 新增 `sse_heartbeat_seconds: float = 15.0`、`run_event_retention_seconds: int = 86400`、`cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]`
  - `AppDatabase`:
    - `async def update_trip_itinerary_snapshot(self, thread_id: str, user_id: str, latest_itinerary: TripItinerary) -> TripRecord`（先校验归属，仅当 `active_run_id IS NULL` 时更新 `latest_itinerary_json` 与 `updated_at`，否则抛 `RunInProgressError`）
    - `async def get_latest_run_id(self, thread_id: str, user_id: str) -> str | None`（优先返回 `active_run_id`，否则返回最近一条 `run_events` 或 `run_traces` 的 `run_id`）
    - `async def has_run_for_thread(self, thread_id: str, run_id: str, user_id: str) -> bool`
  - `nodes_workers.py`:
    - `async def build_logistics_advice(city: str, origin_city: str | None, traveler_count: int, map_service: MapService) -> LogisticsAdvice`
  - `graph.py`:
    - `RecordSink = Callable[[RunEventRecord], Awaitable[None]]`
    - `class InvalidResumeStateError(ValueError)`（`resume` 时目标线程未处于 HITL 挂起态）
    - `class PreparedRun(BaseModel)`: `run_id: str`, `thread_id: str`, `parent_thread_id: str | None = None`, `prev_status: TripStatus`, `is_new_trip: bool = False`
    - `TripSessionRunner`:
      - `async def prepare_chat_run(self, user_id: str, thread_id: str | None = None) -> PreparedRun`
      - `async def execute_prepared_chat_run(self, *, prepared: PreparedRun, user_id: str, message: str, event_sink: EventSink | None = None, record_sink: RecordSink | None = None, run_background_memory: bool = True, seed_intent: TripIntent | None = None) -> SessionRunResult`
      - `async def prepare_resume_run(self, user_id: str, thread_id: str) -> PreparedRun`（抢锁后立即检查 `checkpointer` 挂起节点，非 HITL 挂起态立即释放锁恢复 `prev_status` 并抛 `InvalidResumeStateError`）
      - `async def execute_prepared_resume_run(self, *, prepared: PreparedRun, user_id: str, resume_payload: dict[str, Any], event_sink: EventSink | None = None, record_sink: RecordSink | None = None, run_background_memory: bool = True) -> SessionRunResult`
      - `async def inspect_thread_snapshot(self, user_id: str, thread_id: str) -> dict[str, Any]`（先校验归属，再读取 checkpoint 提炼 `pending_interrupt: dict | None`、`committed_user_messages: list[str]`、`response_text: str` 与 `itinerary: TripItinerary | None`）

- [ ] **Step 1: Write failing tests in `backend/tests/test_api_runtime_hooks.py`**

覆盖 6 个测试：
1. `test_prepare_chat_run_preacquires_lock_and_rejects_concurrent`：首次 `prepare_chat_run` 返回 `PreparedRun(is_new_trip=True)` 且 `trips.active_run_id == prepared.run_id`；第二次对同一 `thread_id` 调用 `prepare_chat_run` 立刻抛 `RunInProgressError`；随后 `execute_prepared_chat_run` 带 `record_sink` 正常执行并释放锁。
2. `test_prepare_resume_run_rejects_non_hitl_and_restores_status`：对处于 `completed` 或刚创建无 checkpoint 的线程调用 `prepare_resume_run`，断言抛出 `InvalidResumeStateError` 且数据库中 `active_run_id is None`、原 `status` 未被破坏。
3. `test_record_sink_receives_monotonic_seq_matching_db`：通过 `execute_prepared_chat_run(..., record_sink=...)` 捕获所有 `RunEventRecord`，断言每个 `run_id` 内的 `seq` 从 1 严格连续递增，且与 `app_db.list_run_events(run_id)` 逐条一致。
4. `test_failed_run_emits_structured_error_event_and_releases_lock`：注入抛 `RuntimeError("boom")` 的 LLM 客户端，断言异常传播前 `run_events` 中写入了 `event_type == "error"`（payload 含 `code`、`message`、`recoverable=True`），且锁已释放、`trips.status == "failed"`。
5. `test_general_responder_emits_token_delta_for_unsupported_region`：通过 `execute_prepared_chat_run` 发送 `"我想去东京玩 5 天"`，断言捕获的 `RunEventRecord` 包含 `event_type == "token_delta"` 且拼接文本含 `"暂不支持境外目的地"`。
6. `test_update_itinerary_snapshot_and_build_logistics_advice`：验证 `build_logistics_advice("杭州", "上海", 2, map_service)` 返回含高铁/航班方案的 `LogisticsAdvice`；验证 `update_trip_itinerary_snapshot` 在无锁时成功更新、持锁时抛 `RunInProgressError`；验证 `get_latest_run_id` 与 `has_run_for_thread` 精确工作。

- [ ] **Step 2: Run test to verify it fails**

Run (in `backend/`): `.venv\Scripts\python.exe -m pytest tests/test_api_runtime_hooks.py -v`
Expected: FAIL (`ImportError` / `AttributeError` for `PreparedRun`, `InvalidResumeStateError`, `build_logistics_advice`, etc.)

- [ ] **Step 3: Implement Task 1 changes across `config.py`, `app_db.py`, `nodes_entry.py`, `nodes_workers.py`, `graph.py`, `agent/__init__.py`**

1. `core/config.py`: 增加 `sse_heartbeat_seconds: float = Field(default=15.0, gt=0.0, le=120.0)`、`run_event_retention_seconds: int = Field(default=86400, ge=60)`、`cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"])`。
2. `storage/app_db.py`: 实现 `update_trip_itinerary_snapshot`（先 `get_trip_for_user`，条件更新 `WHERE thread_id = ? AND user_id = ? AND active_run_id IS NULL`，`rowcount == 0` 抛 `RunInProgressError`）、`get_latest_run_id`（检查 `trip.active_run_id`，为空则查 `run_events` / `run_traces` 最新一条）、`has_run_for_thread`（先 `get_trip_for_user`，匹配 `trip.active_run_id == run_id` 或 `run_events`/`run_traces` 存在记录）。
3. `agent/nodes_entry.py`: 在 `general_responder` 返回 `reply` 前，若 `deps.tracer is not None and reply` 调用 `await deps.tracer.emit_event("token_delta", {"delta": reply})`。
4. `agent/nodes_workers.py`: 将 `_find_city_hub_name` 与 `_build_logistics_advice` 抽离为接收 `map_service: MapService` 的公共函数 `build_logistics_advice`，原 `_build_logistics_advice` 直接委托调用以保兼容。
5. `agent/graph.py`:
   - 定义 `RecordSink`、`InvalidResumeStateError(ValueError)`、`PreparedRun`；
   - `_build_run_deps` 接受可选 `record_sink: RecordSink | None = None`，在 `_recording_sink` 落盘 `rec = await self.app_db.append_run_event(...)` 后调用 `record_sink(rec)`（对 `trace_completed`/`error` 同样保护外部 sink 异常不阻断锁释放）；
   - 实现 `prepare_chat_run` / `execute_prepared_chat_run` 与 `prepare_resume_run` / `execute_prepared_resume_run`（`prepare_resume_run` 在抢锁后构造只读图查询 `aget_state` 的 `next_nodes`，不命中 `_HITL_WAIT_NODES` 立即释放锁恢复 `prev_status` 并抛 `InvalidResumeStateError`）；原 `start_or_chat` 与 `resume_hitl` 改为直接组合调用对应 `prepare_*` + `execute_prepared_*`；
   - 在 `_execute_and_handle_restart` 的 `restart_trip` 接力分支透传 `record_sink`（子线程创建后走 `prepare_chat_run` + `execute_prepared_chat_run`）；
   - 在 `_handle_run_failure` 中当 `status == "failed"` 时先向 `tracer` 发送 `error` 事件（`{"run_id": run_id, "thread_id": thread_id, "code": error_code, "message": error_message, "recoverable": True}`），再持久化 trace 与释放锁；
   - 实现 `inspect_thread_snapshot(user_id, thread_id)` 读取 checkpoint 返回当前待办 HITL 状态、已提交消息与最新回复。
6. `agent/__init__.py`: 导出 `PreparedRun`、`InvalidResumeStateError`、`RecordSink`、`build_logistics_advice`。

- [ ] **Step 4: Run targeted tests and full Phase 1–3 regression**

Run (in `backend/`): `.venv\Scripts\python.exe -m pytest tests/test_api_runtime_hooks.py tests/test_trip_agent_graph_e2e.py tests/test_storage_and_checkpointer.py -v`
Expected: All PASS (0 regressions)

- [ ] **Step 5: Commit**

```bash
git add backend/src/trip_agent/core/config.py backend/src/trip_agent/storage/app_db.py backend/src/trip_agent/agent/nodes_entry.py backend/src/trip_agent/agent/nodes_workers.py backend/src/trip_agent/agent/graph.py backend/src/trip_agent/agent/__init__.py backend/tests/test_api_runtime_hooks.py
git commit -m "feat(api): add preacquired lock hooks, record_sink, and error events for SSE runtime"
```

---

### Task 2: 后台独立任务托管与可恢复 SSE 引擎（`api/sse.py` & `api/run_manager.py`）

**Files:**
- Create: `backend/src/trip_agent/api/sse.py`
- Create: `backend/src/trip_agent/api/run_manager.py`
- Test: `backend/tests/test_api_run_manager.py`

**Interfaces:**
- Consumes: `TripSessionRunner`, `PreparedRun`, `RunEventRecord`, `AppDatabase`, `TripStatus`
- Produces:
  - `api/sse.py`:
    - `def format_sse_event(record: RunEventRecord) -> str`（输出 `id: {seq}\nevent: {event_type}\ndata: {json}\n\n`，其中 JSON 包含 `seq`、`type`、`run_id`、`thread_id` 与合并后的 payload 字段）
    - `def format_heartbeat_event(run_id: str, thread_id: str) -> str`（输出 `event: heartbeat\ndata: {"type":"heartbeat","seq":null,"run_id":...,"thread_id":...,"ts":...}\n\n`）
  - `api/run_manager.py`:
    - `class RunManager`:
      - `__init__(self, runner: TripSessionRunner, heartbeat_seconds: float = 15.0)`
      - `async def start_chat_stream(self, *, user_id: str, message: str, thread_id: str | None = None) -> tuple[PreparedRun, AsyncIterator[str]]`（同步执行 `prepare_chat_run` 抢锁，启动独立后台 `asyncio.Task`，先挂订阅队列再启动执行，返回 `(prepared, sse_stream)`）
      - `async def start_resume_stream(self, *, user_id: str, thread_id: str, resume_payload: dict[str, Any]) -> tuple[PreparedRun, AsyncIterator[str]]`（同步执行 `prepare_resume_run` 抢锁+挂起校验，启动后台 Task，返回 `(prepared, sse_stream)`）
      - `async def stream_run_events(self, *, user_id: str, thread_id: str, run_id: str, after_seq: int = 0) -> AsyncIterator[str]`（先校验归属与 `run_id` 存在性，若 run 活跃则先挂订阅队列再读 DB `after_seq` 补拉并按 `(run_id, seq)` 去重续接实时流；若已结束则补拉完立刻结束流）
      - `async def cancel_run(self, *, user_id: str, thread_id: str, run_id: str) -> dict[str, Any]`（校验归属；若命中活跃后台任务则取消并等待其清理释放锁；若仅 DB 持锁则释放锁记 `run_cancelled`；否则幂等返回当前状态）
      - `async def cancel_active_for_thread(self, *, user_id: str, thread_id: str) -> None`（供 `DELETE /trips/{thread_id}` 在删库前安全中止并等待该线程活跃后台任务完全退出）
      - `def is_run_active(self, thread_id: str, run_id: str) -> bool`
      - `async def wait_for_background_tasks(self, timeout: float = 5.0) -> None`（供测试与 `shutdown` 等待异步记忆任务收尾）
      - `async def shutdown(self) -> None`（取消所有活跃 run 与等待后台记忆任务收尾）

- [ ] **Step 1: Write failing tests in `backend/tests/test_api_run_manager.py`**

覆盖 6 个测试（含 Review Focus #2、#3、#5）：
1. `test_sse_format_contains_seq_type_and_ids`：断言 `format_sse_event` 生成规范 `id:`、`event:`、`data:` 帧且 `data` 解析后的 JSON 含 `seq`、`type`、`run_id`、`thread_id`；`format_heartbeat_event` 含 `seq=None`。
2. `test_client_disconnect_keeps_background_run_alive_and_replayable`：启动 `start_chat_stream`（Mock 慢节点 80ms），消费 2 条事件后立即 `await stream.aclose()` 模拟断线；断言后台 Task 未取消并最终落到 `waiting_hitl`、`active_run_id is None`；随后调 `stream_run_events(..., after_seq=2)` 补拉完整剩余事件，无重复无缺失。
3. `test_replay_plus_live_subscription_has_no_gaps_or_duplicates`：在运行中途并发启动 `stream_run_events(after_seq=1)`，断言合并后的事件序列 `seq` 严格为 `[2, 3, ..., N]` 且包含 `trace_completed`。
4. `test_heartbeat_emitted_during_slow_node`：`heartbeat_seconds=0.04`，注入耗时 `0.15s` 的慢 LLM，断言流中至少收到 1 条 `event: heartbeat` 且随后正常收到 `hitl_interrupt` / `trace_completed`。
5. `test_restart_trip_streams_child_run_started_without_dedup_collision_and_supports_cancel`：先在 `T1` 完成杭州行程，再发起 `"改去成都玩 2 天"`，断言同一条 SSE 流先后收到 `T1` 的 `run_started(seq=1)` 与子线程 `T2` 的 `run_started(seq=1, parent_thread_id=T1)`（未被错误去重），并验证可通过 `T2` 的 `(child_thread_id, child_run_id)` 取消运行中的子任务。
6. `test_background_memory_does_not_block_sse_stream_completion`：替换 `runner.run_memory_extraction` 为延迟 `0.25s` 的协程，断言 SSE 流在收到 `trace_completed` 后 `< 0.1s` 即关闭，而 `await manager.wait_for_background_tasks()` 后记忆提炼成功执行 `1` 次。

- [ ] **Step 2: Run test to verify it fails**

Run (in `backend/`): `.venv\Scripts\python.exe -m pytest tests/test_api_run_manager.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'trip_agent.api.sse'`)

- [ ] **Step 3: Implement `backend/src/trip_agent/api/sse.py` and `backend/src/trip_agent/api/run_manager.py`**

关键实现约束：
- 每个活跃运行使用 `_ActiveExecution` 数据对象保存 `task: asyncio.Task`、`primary_thread_id`、`primary_run_id`、`current_thread_id`、`current_run_id`、`subscribers: set[asyncio.Queue[RunEventRecord | None]]`、`done: asyncio.Event`、`linked_keys: set[tuple[str, str]]`。
- `record_sink` 每收到 `RunEventRecord`：若 `event_type == "run_started"` 则更新 `current_thread_id` / `current_run_id` 并在 `self._active_by_key[(rec.thread_id, rec.run_id)]` 与 `self._active_by_thread[rec.thread_id]` 注册别名（覆盖 `restart_trip` 接力子 run！），然后广播给所有 `subscribers`。
- 后台任务 `try ... finally` 中：
  - 若捕获 `asyncio.CancelledError`，确保对当前 `current_thread_id`/`current_run_id` 调用 `runner.cancel_run_state` 并在尚未广播 `run_cancelled` 时通知订阅者；
  - 正常结束拿到 `SessionRunResult` 后，先广播 `None` 哨兵并设置 `done.set()`、从 `_active_by_key`/`_active_by_thread` 摘除句柄，再若 `result.status == "completed" and result.itinerary is not None` 调度独立后台 `asyncio.Task` 执行 `runner.run_memory_extraction(...)` 并挂入 `self._memory_tasks`（不阻塞 SSE 流关闭！）。
- `stream_run_events` 在注册订阅队列**之后**再调用 `app_db.list_run_events(...)`，用 `last_seq_by_run: dict[str, int]` 去重；`after_seq` 仅作用于目标 `run_id` 初始阈值，对后续可能接力的子 `run_id` 阈值从 `0` 开始。

- [ ] **Step 4: Run tests to verify pass**

Run (in `backend/`): `.venv\Scripts\python.exe -m pytest tests/test_api_run_manager.py -v`
Expected: All 6 tests PASS

- [ ] **Step 5: Commit**

```bash
git add backend/src/trip_agent/api/sse.py backend/src/trip_agent/api/run_manager.py backend/tests/test_api_run_manager.py
git commit -m "feat(api): add detached RunManager with replayable SSE broadcast and heartbeat"
```

---

### Task 3: FastAPI 应用工厂、`lifespan` 僵死恢复、鉴权依赖与 REST 路由（`health`/`preferences`/`trips`/`origin`/`traces`）

**Files:**
- Create: `backend/src/trip_agent/api/schemas.py`
- Create: `backend/src/trip_agent/api/deps.py`
- Create: `backend/src/trip_agent/api/routes_meta.py`
- Create: `backend/src/trip_agent/api/routes_trips.py`
- Create: `backend/src/trip_agent/api/app.py`
- Modify: `backend/src/trip_agent/api/__init__.py`
- Test: `backend/tests/test_api_rest_endpoints.py`

**Interfaces:**
- Consumes: `Settings`, `AppDatabase`, `open_sqlite_checkpointer`, `delete_trip_everywhere`, `AGENT_STATE_MODELS`, `TripSessionRunner`, `RunManager`, `build_logistics_advice`, `UserPreferences`, `TripItinerary`, `BaselineMetrics`, `ItineraryMetrics`, `RunTraceRecord`, `RunEventRecord`
- Produces:
  - `api/schemas.py`:
    - `ErrorResponse(code: str, message: str, detail: str)`
    - `ChatStreamRequest(message: str, thread_id: str | None = None)`
    - `ResumeStreamRequest`: `action: Literal["confirm", "revise"] = "confirm"` + HITL #1/#2 可选字段（`destination`, `start_date`, `days`, `origin_city`, `selected_poi_ids`, `custom_pois`, `selected_hotel_id`, `custom_hotel`, `dietary_restrictions`, `message`），提供 `to_resume_payload() -> dict[str, Any]`
    - `TripSummaryDTO`, `PendingInterruptDTO`, `TripMessageDTO`, `TripDetailResponse`, `TripListResponse`
    - `UpdateOriginRequest(origin_city: str, save_to_preferences: bool = True)`, `UpdateOriginResponse(thread_id: str, origin_city: str, logistics: LogisticsAdvice, itinerary: TripItinerary | None)`
    - `UserPreferencesUpdate`（不含可伪造 `user_id`；路由强制绑定 Header `X-User-Id`）
    - `RunEventDTO`, `RunEventsResponse`, `CancelRunResponse`
    - `TripTracesResponse(thread_id: str, traces: list[RunTraceRecord], baseline_comparison: list[BaselineMetrics], itinerary_metrics: ItineraryMetrics | None)`
    - `HealthResponse(status: Literal["ok"], modes: dict[str, str], cache_stats: dict[str, dict[str, Any]], recovered_stale_runs: int)`
  - `api/deps.py`:
    - `class AppContainer`（持有 `settings`, `app_db`, `checkpointer`, `runner`, `run_manager`, `recovered_stale_runs`）
    - `async def require_user_id(x_user_id: str | None = Header(default=None, alias="X-User-Id")) -> str`
    - `def get_container(request: Request) -> AppContainer`
  - `api/app.py`:
    - `def create_app(settings: Settings | None = None, *, llm_client: LLMClientProtocol | None = None, map_service: MapService | None = None, weather_service: WeatherService | None = None, search_service: SearchService | None = None, heartbeat_seconds: float | None = None) -> FastAPI`
    - 模块级 `app = create_app()`
  - 路由：
    - `GET /api/v1/health`
    - `GET /api/v1/profile/preferences`、`PUT /api/v1/profile/preferences`、`DELETE /api/v1/profile/preferences`
    - `GET /api/v1/trips`、`GET /api/v1/trips/{thread_id}`、`DELETE /api/v1/trips/{thread_id}`
    - `PATCH /api/v1/trips/{thread_id}/origin`
    - `GET /api/v1/trips/{thread_id}/traces`

- [ ] **Step 1: Write failing tests in `backend/tests/test_api_rest_endpoints.py`**

使用 `httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")` 搭配 `lifespan` 上下文管理器，覆盖 8 个测试（含 Review Focus #4、#5）：
1. `test_health_requires_no_auth_and_reports_modes_and_cache`：`GET /api/v1/health` 不带 `X-User-Id` 返回 `200`，含 `modes.llm/amap/weather/search` 与 `cache_stats`。
2. `test_missing_or_blank_user_id_returns_401`：不带或带空白 `X-User-Id` 请求 `/api/v1/trips` 与 `/api/v1/profile/preferences` 均返回 `401` 且 `code == "MISSING_USER_ID"`。
3. `test_lifespan_recovers_stale_planning_runs_on_startup`：预先往临时 `app.db` 写入一条 `status="planning", active_run_id="stale-1"` 记录，启动 `create_app` 的 `lifespan`，断言 `GET /api/v1/health` 中 `recovered_stale_runs == 1`，且 `GET /api/v1/trips/{tid}` 显示 `status == "failed"`、`active_run_id is None`。
4. `test_cross_user_access_denied_on_all_trip_rest_routes`：用户 A 创建行程后，用户 B 调用 `GET /trips/{tid}`、`DELETE /trips/{tid}`、`PATCH /trips/{tid}/origin`、`GET /trips/{tid}/traces` 全部返回 `403` (`TRIP_ACCESS_DENIED`)；访问不存在的 `thread_id` 返回 `404` (`TRIP_NOT_FOUND`)。
5. `test_get_trip_detail_restores_pending_hitl_and_itinerary`：用容器 `runner` 把行程推至 `hitl1_wait` 时，断言 `GET /trips/{tid}` 返回 `status == "waiting_hitl"` 与非空 `pending_interrupt(interrupt_type="hitl1")`；完成后再调 `GET /trips/{tid}` 返回 `pending_interrupt is None`、完整 `itinerary` 与 `messages`。
6. `test_delete_trip_cascades_app_db_and_checkpointer`：完成行程后调用 `DELETE /api/v1/trips/{tid}` 返回 `200`，断言 `GET /trips/{tid}` 为 `404`，且 `checkpointer.aget_tuple({"configurable": {"thread_id": tid}}) is None`、`run_events` 与 `run_traces` 均为空。
7. `test_patch_origin_updates_logistics_and_persists_preference`：对无 `origin_city` 的已完成行程调用 `PATCH /api/v1/trips/{tid}/origin`（`{"origin_city": "上海"}`），断言返回的 `logistics.origin_city == "上海"` 且含高铁/航班选项、`GET /trips/{tid}` 同步反映新出发地、`GET /profile/preferences` 中 `origin_city == "上海"`。
8. `test_preferences_crud_ignores_forged_user_id_and_traces_returns_baselines`：向 `PUT /api/v1/profile/preferences` 传入额外 `"user_id": "victim"` 与 `pace="relaxed"`，断言仅更新当前 `X-User-Id` 而 `"victim"` 偏好仍为空；`DELETE /profile/preferences` 后恢复默认空画像；`GET /trips/{tid}/traces` 返回 `traces` 列表及非空 `baseline_comparison`。

- [ ] **Step 2: Run test to verify it fails**

Run (in `backend/`): `.venv\Scripts\python.exe -m pytest tests/test_api_rest_endpoints.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'trip_agent.api.app'`)

- [ ] **Step 3: Implement `schemas.py`, `deps.py`, `routes_meta.py`, `routes_trips.py`, `app.py`, and `api/__init__.py`**

关键实现约束：
- `require_user_id`：去除首尾空白，若为空或长度 `> 128` 或含控制字符（`ord(c) < 32`）抛 `HTTPException(401)`，通过统一异常处理器返回 `{"code": "MISSING_USER_ID", "message": ..., "detail": ...}`。
- 全局异常处理器映射：`TripNotFoundError` → `404 TRIP_NOT_FOUND`、`TripAccessDeniedError` → `403 TRIP_ACCESS_DENIED`、`RunInProgressError` → `409 RUN_IN_PROGRESS`、`InvalidResumeStateError` → `409 INVALID_HITL_STATE`。
- `lifespan`：启动时 `await app_db.initialize()` → `recovered = await app_db.recover_stale_runs()` → `await app_db.cleanup_expired_events(settings.run_event_retention_seconds)` → 打开 `open_sqlite_checkpointer(settings.resolved_checkpoint_db_path, extra_models=AGENT_STATE_MODELS)` → 构建 `TripSessionRunner` 与 `RunManager`；关闭时 `await run_manager.shutdown()` 并安全关闭 `map_service`/`weather_service`/`search_service`（若提供 `aclose()`）。
- `DELETE /api/v1/trips/{thread_id}`：先 `await app_db.get_trip_for_user(thread_id, user_id)` 鉴权，再 `await container.run_manager.cancel_active_for_thread(user_id=user_id, thread_id=thread_id)`，最后 `await delete_trip_everywhere(app_db, checkpointer, thread_id, user_id)`。
- `PATCH /api/v1/trips/{thread_id}/origin`：先校验归属与 `trip.active_run_id is None`（有锁返回 `409 RUN_IN_PROGRESS`）；若存在 `trip.latest_itinerary`，调用 `build_logistics_advice` 重算 `logistics`，更新 `latest_itinerary`（含 `request.origin_city` 与 `logistics`）并调 `app_db.update_trip_itinerary_snapshot`；若 `save_to_preferences=True`，合并更新 `user_preferences.origin_city`。

- [ ] **Step 4: Run tests to verify pass**

Run (in `backend/`): `.venv\Scripts\python.exe -m pytest tests/test_api_rest_endpoints.py -v`
Expected: All 8 tests PASS

- [ ] **Step 5: Commit**

```bash
git add backend/src/trip_agent/api/schemas.py backend/src/trip_agent/api/deps.py backend/src/trip_agent/api/routes_meta.py backend/src/trip_agent/api/routes_trips.py backend/src/trip_agent/api/app.py backend/src/trip_agent/api/__init__.py backend/tests/test_api_rest_endpoints.py
git commit -m "feat(api): add FastAPI app factory, auth guards, lifespan recovery, and REST routes"
```

---

### Task 4: 流式规划、HITL 恢复、断线补拉与取消路由（`routes_stream.py`）

**Files:**
- Create: `backend/src/trip_agent/api/routes_stream.py`
- Modify: `backend/src/trip_agent/api/app.py`（挂载 `routes_stream.router`）
- Test: `backend/tests/test_api_sse_and_concurrency.py`

**Interfaces:**
- Consumes: `AppContainer`, `require_user_id`, `get_container`, `RunManager`, `ChatStreamRequest`, `ResumeStreamRequest`, `RunEventDTO`, `RunEventsResponse`, `CancelRunResponse`
- Produces:
  - `POST /api/v1/trips/chat/stream`（`text/event-stream`，响应头附 `Cache-Control: no-cache`、`X-Accel-Buffering: no`、`X-Thread-Id`、`X-Run-Id`）
  - `POST /api/v1/trips/{thread_id}/resume/stream`（`text/event-stream`，响应头附 `X-Thread-Id`、`X-Run-Id`）
  - `GET /api/v1/trips/{thread_id}/runs/{run_id}/events`（Query：`after: int = 0`、`format: Literal["auto", "sse", "json"] = "auto"`；`format == "sse"` 或 `format == "auto" and "text/event-stream" in accept` 返回 SSE 流，否则返回 `RunEventsResponse` JSON）
  - `POST /api/v1/trips/{thread_id}/runs/{run_id}/cancel`（返回 `CancelRunResponse`）

- [ ] **Step 1: Write failing tests in `backend/tests/test_api_sse_and_concurrency.py`**

覆盖 6 个测试（含 Review Focus #1、#2）：
1. `test_full_sse_flow_chat_hitl1_hitl2_to_completed`：`POST /api/v1/trips/chat/stream` 发 `"下周去杭州玩 3 天"` → 解析 SSE 事件断言含 `run_started`、`node_update`、`hitl_interrupt(hitl1)`、`trace_completed` 且响应头带 `X-Thread-Id`/`X-Run-Id` → `POST /resume/stream` 确认 HITL #1 → 收到 `hitl_interrupt(hitl2)` → `POST /resume/stream` 确认 HITL #2 → 收到 `token_delta`、`itinerary_updated`、`trace_completed`，且每条业务事件均有连续递增 `seq`。
2. `test_concurrent_chat_on_same_thread_returns_http_409_before_sse`：对同一 `thread_id` 启动耗时慢请求，并发发起第二个 `POST /chat/stream` 与 `POST /resume/stream`，断言第二个请求立即返回 HTTP `409`（非 `200 text/event-stream`）且 `body["code"] == "RUN_IN_PROGRESS"`。
3. `test_resume_on_non_hitl_thread_returns_http_409_without_leaking_lock`：对刚完成行程的线程调用 `POST /resume/stream`，断言返回 HTTP `409` 且 `body["code"] == "INVALID_HITL_STATE"`，随后同一线程仍可正常发起局部微调（证明未留死锁）。
4. `test_cross_user_access_denied_on_all_stream_and_run_routes`：用户 B 对用户 A 的 `thread_id`/`run_id` 调用 `POST /chat/stream`（带 `thread_id`）、`POST /resume/stream`、`GET /events`（JSON 与 SSE）、`POST /cancel` 全部返回 `403` (`TRIP_ACCESS_DENIED`)；对归属自己但不存在的 `run_id` 调 `GET /events` 返回 `404` (`RUN_NOT_FOUND`)。
5. `test_events_replay_supports_json_and_sse_after_seq_without_duplicates`：消费一次流到 `seq=2` 后断开（模拟断线），先用 `GET /events?after=2&format=json` 验证返回 `seq > 2` 增量事件；再用 `Accept: text/event-stream` 调 `GET /events?after=2` 验证 SSE 补拉完整剩余事件并正常关闭，无重复 `seq`。
6. `test_cancel_endpoint_aborts_slow_run_and_allows_subsequent_chat`：注入慢 LLM 节点（0.5s），启动 `POST /chat/stream` 读到 `run_started` 后调 `POST /trips/{tid}/runs/{rid}/cancel`，断言返回 `200`（`status == "cancelled"`）、`GET /trips/{tid}` 中 `active_run_id is None` 且 `status == "cancelled"`，随后同一 `thread_id` 再次发消息可顺利完成规划。

- [ ] **Step 2: Run test to verify it fails**

Run (in `backend/`): `.venv\Scripts\python.exe -m pytest tests/test_api_sse_and_concurrency.py -v`
Expected: FAIL (`404 Not Found` for `/api/v1/trips/chat/stream` etc.)

- [ ] **Step 3: Implement `backend/src/trip_agent/api/routes_stream.py` and mount it in `app.py`**

关键实现约束：
- `POST /api/v1/trips/chat/stream` 与 `POST /api/v1/trips/{thread_id}/resume/stream`：在路由函数体内直接 `await container.run_manager.start_chat_stream(...)` / `start_resume_stream(...)`（此处完成全部鉴权、抢锁与 HITL 挂起检查），成功后再返回 `StreamingResponse(stream, media_type="text/event-stream", headers={...})`。
- `GET /api/v1/trips/{thread_id}/runs/{run_id}/events`：先调用 `await app_db.has_run_for_thread(thread_id, run_id, user_id)`（同步校验 `403/404` 归属），若既非活跃 run 又无 DB 记录则抛 `404 RUN_NOT_FOUND`；根据 `format` 与 `Accept` 返回 `RunEventsResponse` 或 `StreamingResponse`。
- `POST /api/v1/trips/{thread_id}/runs/{run_id}/cancel`：委托 `container.run_manager.cancel_run(user_id=user_id, thread_id=thread_id, run_id=run_id)` 返回 `CancelRunResponse`。

- [ ] **Step 4: Run tests to verify pass**

Run (in `backend/`): `.venv\Scripts\python.exe -m pytest tests/test_api_sse_and_concurrency.py -v`
Expected: All 6 tests PASS

- [ ] **Step 5: Commit**

```bash
git add backend/src/trip_agent/api/routes_stream.py backend/src/trip_agent/api/app.py backend/tests/test_api_sse_and_concurrency.py
git commit -m "feat(api): add SSE streaming, HITL resume, replay events, and cancel endpoints"
```

---

### Task 5: Uvicorn 入口对齐、API 端到端回归门禁（`restart_trip` / 纠错 / 微调 / 运行中删除）

**Files:**
- Create: `backend/src/trip_agent/main.py`
- Test: `backend/tests/test_api_e2e_flows.py`

**Interfaces:**
- Consumes: `create_app`, `get_settings`, `uvicorn`
- Produces:
  - `backend/src/trip_agent/main.py`: `def run_server() -> None`（读取 `get_settings()`，显式以 `workers=1` 启动 `uvicorn.run("trip_agent.api.app:app", host=settings.app_host, port=settings.app_port, workers=1, log_level=settings.log_level.lower())`，支持 `python -m trip_agent.main`）

- [ ] **Step 1: Write failing tests in `backend/tests/test_api_e2e_flows.py`**

覆盖 5 个端到端 API 流程（含 Review Focus #3、#4）：
1. `test_e2e_entry_b_custom_poi_error_and_recovery_via_http`：通过 `POST /chat/stream` 发起模糊偏好推荐 → HITL #1 选择推荐城市确认 → HITL #2 填入虚构自定义景点 `"西湖海底水晶宫"` → 断言流中收到再次触发的 `hitl_interrupt(hitl2)` 且 `validation_errors` 非空 → 改填真实地点再次 `POST /resume/stream` → 成功产出 `itinerary_updated` 且 `GET /trips/{tid}` 含完整行程与 100% 锚定指标。
2. `test_e2e_partial_replan_freezes_unaffected_days_via_http`：通过 HTTP 完成 3 天杭州行程 → 发起局部微调 `"把第 2 天的雷峰塔去掉"` → 断言 `itinerary_updated` 中第 1 天与第 3 天的 `DayPlan` 站点与时刻 100% 冻结不变，第 2 天不含雷峰塔。
3. `test_e2e_restart_trip_same_sse_stream_preserves_parent_thread`：完成杭州行程 `T1` → 对 `T1` 发起 `POST /chat/stream`（`"改去成都玩 2 天"`）→ 断言**同一条 SSE 流**先后收到父 `run_started(thread_id=T1)` 与子 `run_started(thread_id=T2, parent_thread_id=T1)` → `GET /trips/{T1}` 仍完整保留杭州行程，`GET /trips` 同时列出 `T1` 与 `T2(parent_thread_id=T1)`。
4. `test_e2e_unsupported_region_streams_domestic_alternatives`：发起 `"我想去东京玩 5 天"` → 断言 SSE 收到 `token_delta` 与 `trace_completed`，文本含国内替代城市推荐，且不触发 HITL 中断。
5. `test_e2e_delete_while_running_cancels_cleanly_without_ghost_records`：启动慢速后台 run，收到 `run_started` 后立即调用 `DELETE /api/v1/trips/{tid}` → 断言返回 `200`，短暂等待后确认 `app.db`（`trips`/`run_events`/`run_traces`）与 `checkpoints.db` 均无任何幽灵残留记录。

- [ ] **Step 2: Run test to verify it fails / passes & create `backend/src/trip_agent/main.py`**

先创建 `backend/src/trip_agent/main.py` 并增加 `test_main_module_exports_run_server` 校验其可导入与单 worker 配置，然后执行新端到端测试。

Run (in `backend/`): `.venv\Scripts\python.exe -m pytest tests/test_api_e2e_flows.py -v`
Expected: All PASS

- [ ] **Step 3: Run full repository verification gate (Phase 1–4A)**

Run (in `backend/`):
- `.venv\Scripts\python.exe -m ruff format --check src tests scripts ..\eval`
- `.venv\Scripts\python.exe -m ruff check src tests scripts ..\eval`
- `.venv\Scripts\python.exe -m pytest -v`
Expected: All formatting checks, lint checks, and tests (156 existing + ~31 new Phase 4A tests) PASS with 0 failures and 0 live external network calls.

- [ ] **Step 4: Commit**

```bash
git add backend/src/trip_agent/main.py backend/tests/test_api_e2e_flows.py
git commit -m "feat(api): add single-worker uvicorn entrypoint and API e2e regression suite"
```
