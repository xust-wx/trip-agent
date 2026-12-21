from __future__ import annotations

import asyncio
import contextvars
import copy
import datetime as dt
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Literal, TypeVar

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from pydantic import BaseModel

from trip_agent.agent.nodes_entry import (
    apply_hitl1_decision,
    clarify_responder,
    destination_weather_advisor,
    general_responder,
    hitl1_wait,
    load_memory_and_route,
    mark_restart,
    route_after_advisor,
    route_after_hitl1,
    route_from_entry,
)
from trip_agent.agent.nodes_plan_synth import (
    _SYNTHESIZER_SYSTEM_PROMPT,
    _build_synthesizer_prompt,
    apply_conflict_resolution,
    conflict_mediator,
    conflict_wait,
    delta_fetch,
    delta_planner,
    hard_constraint_critic,
    local_repair,
    route_after_conflict,
    route_after_critic_main,
    route_after_delta,
    route_after_mediator,
    spatio_temporal_optimizer,
    synthesizer,
)
from trip_agent.agent.nodes_workers import (
    _prefetch_fingerprint,
    dispatch_workers,
    dispatch_workers_node,
    hitl2_wait,
    pool_merger,
    revise_router,
    route_after_hitl2,
    route_after_validate_custom,
    validate_custom_pois,
    worker_hotels,
    worker_pois,
    worker_restaurants,
)
from trip_agent.agent.state import GraphDependencies, HITL1PrefetchStore, TripGraphState
from trip_agent.core.cache import SQLiteCache
from trip_agent.core.config import Settings
from trip_agent.llm import (
    LLMClient,
    LLMClientProtocol,
    LLMUsage,
    MockLLMClient,
    UsageCallback,
    create_fast_llm_client,
    create_llm_client,
)
from trip_agent.mcp_client import MapService
from trip_agent.memory import extract_and_save_preferences
from trip_agent.observability import EventSink, RunTraceSummary, TraceCollector
from trip_agent.schemas import (
    LogisticsAdvice,
    TripIntent,
    TripItinerary,
    TripRequest,
    TripStatus,
    UserPreferences,
)
from trip_agent.storage import AppDatabase, RunEventRecord, RunTraceRecord
from trip_agent.tools import SearchService, WeatherService, parse_date_expression, shanghai_today

T = TypeVar("T", bound=BaseModel)

logger = logging.getLogger(__name__)

_HITL_WAIT_NODES = ("hitl1_wait", "hitl2_wait", "conflict_wait")

RecordSink = Callable[[RunEventRecord], Awaitable[None]]


class InvalidResumeStateError(ValueError):
    """目标线程未处于 HITL 挂起态，拒绝恢复并已释放原子锁。"""


class PreparedRun(BaseModel):
    """SSE 建流前完成鉴权、原子抢锁与挂起态预检后的运行句柄。"""

    run_id: str
    thread_id: str
    parent_thread_id: str | None = None
    prev_status: TripStatus
    is_new_trip: bool = False


class SessionRunResult(BaseModel):
    """单次会话或 HITL 恢复执行的统一结构化结果。"""

    run_id: str
    thread_id: str
    parent_thread_id: str | None = None
    status: TripStatus
    route: str | None = None
    itinerary_changed: bool = False
    interrupt_type: Literal["hitl1", "hitl2", "conflict"] | None = None
    interrupt_payload: dict[str, Any] | None = None
    response_text: str = ""
    itinerary: TripItinerary | None = None
    trace: RunTraceSummary | None = None


def _bind_node(
    fn: Callable[[TripGraphState, GraphDependencies], Awaitable[dict[str, Any]]],
    deps: GraphDependencies,
) -> Callable[[TripGraphState], Awaitable[dict[str, Any]]]:
    async def _node(state: TripGraphState) -> dict[str, Any]:
        return await fn(state, deps)

    return _node


def build_trip_agent_graph(
    deps: GraphDependencies,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    """编译 TripAgent 2.0 神经符号混合多智能体主图（含双断点 HITL 与 Critic 循环）。"""
    graph = StateGraph(TripGraphState)

    graph.add_node("load_memory_and_route", _bind_node(load_memory_and_route, deps))
    graph.add_node("clarify_responder", _bind_node(clarify_responder, deps))
    graph.add_node("mark_restart", _bind_node(mark_restart, deps))
    graph.add_node("general_responder", _bind_node(general_responder, deps))
    graph.add_node(
        "destination_weather_advisor",
        _bind_node(destination_weather_advisor, deps),
    )
    graph.add_node("hitl1_wait", hitl1_wait)
    graph.add_node("apply_hitl1_decision", _bind_node(apply_hitl1_decision, deps))

    graph.add_node("dispatch_workers", dispatch_workers_node)
    graph.add_node("worker_pois", _bind_node(worker_pois, deps))
    graph.add_node("worker_hotels", _bind_node(worker_hotels, deps))
    graph.add_node("worker_restaurants", _bind_node(worker_restaurants, deps))
    graph.add_node("pool_merger", _bind_node(pool_merger, deps), defer=True)
    graph.add_node("hitl2_wait", hitl2_wait)
    graph.add_node("revise_router", _bind_node(revise_router, deps))
    graph.add_node("validate_custom_pois", _bind_node(validate_custom_pois, deps))

    graph.add_node("delta_planner", _bind_node(delta_planner, deps))
    graph.add_node("delta_fetch", _bind_node(delta_fetch, deps))
    graph.add_node("spatio_temporal_optimizer", _bind_node(spatio_temporal_optimizer, deps))
    graph.add_node("hard_constraint_critic", _bind_node(hard_constraint_critic, deps))
    graph.add_node("local_repair", _bind_node(local_repair, deps))
    graph.add_node("conflict_mediator", _bind_node(conflict_mediator, deps))
    graph.add_node("conflict_wait", conflict_wait)
    graph.add_node("apply_conflict_resolution", _bind_node(apply_conflict_resolution, deps))
    graph.add_node("synthesizer", _bind_node(synthesizer, deps))

    graph.add_edge(START, "load_memory_and_route")
    graph.add_conditional_edges(
        "load_memory_and_route",
        route_from_entry,
        [
            "general_responder",
            "clarify_responder",
            "mark_restart",
            "delta_planner",
            "destination_weather_advisor",
        ],
    )
    graph.add_edge("general_responder", END)
    graph.add_edge("clarify_responder", END)
    graph.add_edge("mark_restart", END)

    graph.add_conditional_edges(
        "destination_weather_advisor",
        route_after_advisor,
        ["hitl1_wait", "dispatch_workers"],
    )
    graph.add_edge("hitl1_wait", "apply_hitl1_decision")
    graph.add_conditional_edges(
        "apply_hitl1_decision",
        route_after_hitl1,
        ["destination_weather_advisor", "dispatch_workers"],
    )

    graph.add_conditional_edges(
        "dispatch_workers",
        dispatch_workers,
        ["worker_pois", "worker_hotels", "worker_restaurants"],
    )
    graph.add_edge("worker_pois", "pool_merger")
    graph.add_edge("worker_hotels", "pool_merger")
    graph.add_edge("worker_restaurants", "pool_merger")
    graph.add_edge("pool_merger", "hitl2_wait")

    graph.add_conditional_edges(
        "hitl2_wait",
        route_after_hitl2,
        ["revise_router", "validate_custom_pois"],
    )
    graph.add_edge("revise_router", "dispatch_workers")
    graph.add_conditional_edges(
        "validate_custom_pois",
        route_after_validate_custom,
        ["hitl2_wait", "spatio_temporal_optimizer"],
    )

    graph.add_conditional_edges(
        "delta_planner",
        route_after_delta,
        ["delta_fetch", "spatio_temporal_optimizer"],
    )
    graph.add_edge("delta_fetch", "spatio_temporal_optimizer")

    graph.add_edge("spatio_temporal_optimizer", "hard_constraint_critic")
    graph.add_conditional_edges(
        "hard_constraint_critic",
        route_after_critic_main,
        ["local_repair", "conflict_mediator", "synthesizer"],
    )
    graph.add_edge("local_repair", "spatio_temporal_optimizer")
    graph.add_conditional_edges(
        "conflict_mediator",
        route_after_mediator,
        ["conflict_wait", "synthesizer"],
    )
    graph.add_edge("conflict_wait", "apply_conflict_resolution")
    graph.add_conditional_edges(
        "apply_conflict_resolution",
        route_after_conflict,
        ["spatio_temporal_optimizer", "synthesizer"],
    )
    graph.add_edge("synthesizer", END)

    return graph.compile(checkpointer=checkpointer)


_ACTIVE_USAGE_CALLBACK: contextvars.ContextVar[UsageCallback | None] = contextvars.ContextVar(
    "trip_agent_active_usage_callback",
    default=None,
)


def _install_context_usage_dispatcher(inner: Any) -> bool:
    """在自定义共享 LLM 客户端上幂等安装一次基于 ContextVar 的无竞态回调分派器。"""
    if not hasattr(inner, "on_usage"):
        return False
    if getattr(inner, "_trip_agent_ctx_dispatch_installed", False):
        return True
    orig_cb = inner.on_usage

    def _dispatch(usage: LLMUsage) -> None:
        if orig_cb is not None:
            orig_cb(usage)
        scoped_cb = _ACTIVE_USAGE_CALLBACK.get()
        if scoped_cb is not None:
            scoped_cb(usage)

    inner.on_usage = _dispatch
    inner._trip_agent_ctx_dispatch_installed = True
    return True


class _ScopedUsageLLMClient:
    """为单次图运行绑定协程隔离 Token 统计回调的轻量代理，杜绝并发串台。"""

    def __init__(self, inner: LLMClientProtocol, on_usage: UsageCallback) -> None:
        self._inner = inner
        self._on_usage = on_usage
        self._uses_ctx_dispatch = _install_context_usage_dispatcher(inner)

    @property
    def is_configured(self) -> bool:
        return self._inner.is_configured

    async def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> str:
        if self._uses_ctx_dispatch:
            token = _ACTIVE_USAGE_CALLBACK.set(self._on_usage)
            try:
                return await self._inner.complete_text(
                    system_prompt, user_prompt, temperature=temperature
                )
            finally:
                _ACTIVE_USAGE_CALLBACK.reset(token)

        t0 = time.perf_counter()
        result = await self._inner.complete_text(
            system_prompt, user_prompt, temperature=temperature
        )
        self._emit_fallback_usage(system_prompt + user_prompt, result, t0)
        return result

    async def stream_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float | None = None,
    ) -> AsyncIterator[str]:
        if self._uses_ctx_dispatch:
            token = _ACTIVE_USAGE_CALLBACK.set(self._on_usage)
            try:
                async for chunk in self._inner.stream_text(
                    system_prompt, user_prompt, temperature=temperature
                ):
                    yield chunk
            finally:
                _ACTIVE_USAGE_CALLBACK.reset(token)
            return

        t0 = time.perf_counter()
        collected = 0
        async for chunk in self._inner.stream_text(
            system_prompt, user_prompt, temperature=temperature
        ):
            collected += len(chunk)
            yield chunk
        self._emit_fallback_usage(system_prompt + user_prompt, "x" * collected, t0)

    async def complete_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        temperature: float | None = None,
        max_retries: int = 2,
    ) -> T:
        if self._uses_ctx_dispatch:
            token = _ACTIVE_USAGE_CALLBACK.set(self._on_usage)
            try:
                return await self._inner.complete_structured(
                    system_prompt,
                    user_prompt,
                    response_model,
                    temperature=temperature,
                    max_retries=max_retries,
                )
            finally:
                _ACTIVE_USAGE_CALLBACK.reset(token)

        t0 = time.perf_counter()
        result = await self._inner.complete_structured(
            system_prompt,
            user_prompt,
            response_model,
            temperature=temperature,
            max_retries=max_retries,
        )
        self._emit_fallback_usage(system_prompt + user_prompt, result.model_dump_json(), t0)
        return result

    def _emit_fallback_usage(self, prompt_text: str, output_text: str, t0: float) -> None:
        p_tok = max(1, len(prompt_text) // 2)
        c_tok = max(1, len(output_text) // 2)
        self._on_usage(
            LLMUsage(
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=p_tok + c_tok,
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                model="custom-llm",
            )
        )


def _bind_llm_for_run(
    base_client: LLMClientProtocol | None,
    settings: Settings,
    on_usage: UsageCallback,
) -> LLMClientProtocol:
    """为单次执行构造带隔离 on_usage 回调的 LLM 客户端实例。"""
    if base_client is None:
        return create_llm_client(settings, on_usage=on_usage)

    has_method_override = any(
        name in vars(base_client)
        for name in ("complete_text", "stream_text", "complete_structured")
    )
    if isinstance(base_client, (LLMClient, MockLLMClient)) and not has_method_override:
        cloned = copy.copy(base_client)
        prev_cb = base_client.on_usage

        def _chained(usage: LLMUsage) -> None:
            if prev_cb is not None:
                prev_cb(usage)
            on_usage(usage)

        cloned.on_usage = _chained
        return cloned

    return _ScopedUsageLLMClient(base_client, on_usage=on_usage)


def _build_restart_user_message(intent: TripIntent | None, fallback_message: str) -> str:
    """将继承后的 restart_intent 转为无旧城市否定词的干净新规划描述，避免二次误触发重开。"""
    if intent is None:
        return fallback_message

    parts: list[str] = []
    if intent.origin_city:
        parts.append(f"从{intent.origin_city}出发")
    if intent.start_date:
        parts.append(intent.start_date)
    elif intent.raw_date_expr:
        parts.append(intent.raw_date_expr)

    dest_part = f"去{intent.destination}" if intent.destination else ""
    days_part = f"玩{intent.days}天" if intent.days else ""
    if dest_part or days_part:
        parts.append(f"{dest_part}{days_part}")

    if intent.budget_cny is not None:
        scope_lbl = "人均" if intent.budget_scope == "per_person" else ""
        parts.append(f"{scope_lbl}预算{intent.budget_cny:g}元")
    if intent.dietary_restrictions:
        parts.append("、".join(intent.dietary_restrictions))
    if intent.pace == "relaxed":
        parts.append("节奏轻松")
    elif intent.pace == "intensive":
        parts.append("节奏紧凑")
    if intent.avoid:
        parts.append(f"避开{'、'.join(intent.avoid)}")
    if intent.preferences:
        parts.append(f"偏好{'、'.join(intent.preferences)}")
    if intent.hotel_name:
        parts.append(f"入住{intent.hotel_name}")

    return "，".join(parts) if parts else fallback_message


def _collect_data_sources(deps: GraphDependencies, values: dict[str, Any]) -> dict[str, Any]:
    itinerary: TripItinerary | None = values.get("current_itinerary")
    return {
        "llm": deps.settings.effective_llm_mode,
        "map": deps.map_service.mode,
        "weather": deps.weather_service.provider.provider_name,
        "search": deps.search_service.provider.provider_name,
        "sources_count": len(itinerary.sources) if itinerary is not None else 0,
    }


def _extract_interrupt_info(
    raw_result: dict[str, Any] | None,
    next_nodes: tuple[str, ...],
    tasks: tuple[Any, ...],
    values: dict[str, Any],
) -> tuple[Literal["hitl1", "hitl2", "conflict"] | None, dict[str, Any] | None]:
    interrupt_type: Literal["hitl1", "hitl2", "conflict"] | None = None
    if "hitl1_wait" in next_nodes:
        interrupt_type = "hitl1"
    elif "hitl2_wait" in next_nodes:
        interrupt_type = "hitl2"
    elif "conflict_wait" in next_nodes:
        interrupt_type = "conflict"
    if interrupt_type is None:
        return None, None

    if raw_result and raw_result.get("__interrupt__"):
        items = raw_result["__interrupt__"]
        first_val = getattr(items[0], "value", None)
        if isinstance(first_val, dict):
            return interrupt_type, dict(first_val)

    for task in tasks:
        task_interrupts = getattr(task, "interrupts", ()) or ()
        if task_interrupts:
            val = getattr(task_interrupts[0], "value", None)
            if isinstance(val, dict):
                return interrupt_type, dict(val)

    if interrupt_type == "hitl1":
        payload_key = "hitl1_payload"
    elif interrupt_type == "hitl2":
        payload_key = "hitl2_payload"
    else:
        payload_key = "conflict_payload"
    fallback_payload = values.get(payload_key)
    if isinstance(fallback_payload, BaseModel):
        return interrupt_type, fallback_payload.model_dump()
    if isinstance(fallback_payload, dict):
        return interrupt_type, dict(fallback_payload)
    return interrupt_type, {}


class TripSessionRunner:
    """封装服务端原子并发锁、HITL 自动续跑、restart_trip 子线程接力与后台记忆提炼的会话执行器。"""

    def __init__(
        self,
        settings: Settings,
        app_db: AppDatabase,
        checkpointer: AsyncSqliteSaver,
        llm_client: LLMClientProtocol | None = None,
        fast_llm_client: LLMClientProtocol | None = None,
        map_service: MapService | None = None,
        weather_service: WeatherService | None = None,
        search_service: SearchService | None = None,
        quota_guard: Any | None = None,
    ) -> None:
        self.settings = settings
        self.app_db = app_db
        self.checkpointer = checkpointer
        self._base_llm_client = llm_client
        self._base_fast_llm_client = fast_llm_client
        self.map_service = map_service or MapService(settings=settings)
        self.weather_service = weather_service or WeatherService(
            settings=settings,
            map_service=self.map_service,
        )
        self.search_service = search_service or SearchService(settings=settings)
        self.quota_guard = quota_guard
        self._prefetch_store = HITL1PrefetchStore()
        self._prefetch_tasks: set[asyncio.Task[Any]] = set()

    def invalidate_prefetch(self, thread_id: str) -> None:
        """清理指定线程关联的 HITL #1 预取缓存与在途后台任务。"""
        if thread_id:
            self._prefetch_store.invalidate_thread(thread_id)

    async def aclose(self) -> None:
        """取消并等待全部 HITL #1 后台预取任务退出，释放内存缓存。"""
        tasks = [t for t in self._prefetch_tasks if not t.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._prefetch_tasks.clear()
        self._prefetch_store.clear()

    def _caches_map(self) -> dict[str, SQLiteCache]:
        caches: dict[str, SQLiteCache] = {}
        if hasattr(self.map_service, "cache") and isinstance(self.map_service.cache, SQLiteCache):
            caches["map"] = self.map_service.cache
        if hasattr(self.weather_service, "cache") and isinstance(
            self.weather_service.cache, SQLiteCache
        ):
            caches["weather"] = self.weather_service.cache
        if hasattr(self.search_service, "cache") and isinstance(
            self.search_service.cache, SQLiteCache
        ):
            caches["search"] = self.search_service.cache
        return caches

    def _build_run_deps(
        self,
        run_id: str,
        thread_id: str,
        event_sink: EventSink | None,
        record_sink: RecordSink | None = None,
    ) -> tuple[TraceCollector, GraphDependencies]:
        async def _safe_notify(
            sink_name: str,
            coro: Awaitable[None],
            evt: str,
        ) -> None:
            if evt in ("trace_completed", "error"):
                try:
                    await coro
                except Exception:
                    logger.warning(
                        "External %s failed on %s for run=%s thread=%s",
                        sink_name,
                        evt,
                        run_id,
                        thread_id,
                        exc_info=True,
                    )
            else:
                await coro

        async def _recording_sink(evt: str, payload: dict[str, Any]) -> None:
            rec = await self.app_db.append_run_event(run_id, thread_id, evt, payload)
            if event_sink is not None:
                await _safe_notify("event_sink", event_sink(evt, payload), evt)
            if record_sink is not None:
                await _safe_notify("record_sink", record_sink(rec), evt)

        tracer = TraceCollector(
            run_id=run_id,
            thread_id=thread_id,
            caches=self._caches_map(),
            event_sink=_recording_sink,
        )
        scoped_llm = _bind_llm_for_run(
            self._base_llm_client,
            self.settings,
            on_usage=tracer.record_llm_usage,
        )
        fast_base = self._base_fast_llm_client
        if fast_base is None and self.settings.llm_fast_model.strip():
            fast_base = create_fast_llm_client(self.settings)
        scoped_fast = (
            _bind_llm_for_run(
                fast_base,
                self.settings,
                on_usage=tracer.record_llm_usage,
            )
            if fast_base is not None
            else None
        )
        deps = GraphDependencies(
            settings=self.settings,
            llm_client=scoped_llm,
            map_service=self.map_service,
            weather_service=self.weather_service,
            search_service=self.search_service,
            app_db=self.app_db,
            tracer=tracer,
            fast_llm_client=scoped_fast,
            prefetch_store=self._prefetch_store,
        )
        return tracer, deps

    def _maybe_schedule_hitl1_prefetch(
        self,
        *,
        thread_id: str,
        values: dict[str, Any],
        interrupt_payload: dict[str, Any] | None,
        run_id: str,
    ) -> None:
        intent = values.get("intent")
        payload_dict = interrupt_payload or {}
        destinations = list(payload_dict.get("destinations") or [])
        dest_opts = list(values.get("destination_options") or [])
        raw_dest = ""
        if destinations and isinstance(destinations[0], dict):
            raw_dest = str(destinations[0].get("city") or "")
        if not raw_dest and dest_opts:
            raw_dest = str(getattr(dest_opts[0], "city", "") or "")
        if not raw_dest and isinstance(intent, TripIntent):
            raw_dest = str(intent.destination or "")
        dest = raw_dest.strip().removesuffix("市").removesuffix("特别行政区")
        if not dest:
            return
        supported, _ = self.map_service.check_city_support(dest)
        if not supported:
            return

        days = intent.days if isinstance(intent, TripIntent) and intent.days else 3
        best_win_start = ""
        if destinations and isinstance(destinations[0], dict):
            bw = destinations[0].get("best_window")
            if isinstance(bw, dict):
                best_win_start = str(bw.get("start_date") or "")
        payload_windows = list(payload_dict.get("date_windows") or [])
        first_win_start = (
            str(payload_windows[0].get("start_date") or "")
            if payload_windows and isinstance(payload_windows[0], dict)
            else ""
        )
        intent_start = (
            str(intent.start_date or "")
            if isinstance(intent, TripIntent)
            and (intent.destination or "").strip().removesuffix("市") == dest
            else ""
        )
        raw_start = (
            best_win_start.strip()
            or first_win_start.strip()
            or intent_start.strip()
            or (shanghai_today() + dt.timedelta(days=1)).isoformat()
        )
        try:
            final_start = dt.date.fromisoformat(raw_start).isoformat()
        except ValueError:
            final_start = parse_date_expression(raw_start, days=days).window_start.isoformat()

        pref_intent = intent if isinstance(intent, TripIntent) else TripIntent()
        prefetch_req = TripRequest(
            destination=dest,
            origin_city=pref_intent.origin_city,
            start_date=final_start,
            days=days,
            travelers=pref_intent.travelers,
            traveler_count=pref_intent.traveler_count,
            budget_cny=pref_intent.budget_cny,
            budget_scope=pref_intent.budget_scope,
            pace=pref_intent.pace,
            must_visit=list(pref_intent.must_visit),
            avoid=list(pref_intent.avoid),
            preferences=list(pref_intent.preferences),
            dietary_restrictions=list(pref_intent.dietary_restrictions),
            hotel_name=pref_intent.hotel_name,
            transport_mode=pref_intent.transport_mode,
        )
        weather_days = list(values.get("weather_days") or [])
        fingerprint = _prefetch_fingerprint(prefetch_req)

        async def _prefetch_job() -> None:
            prefetch_tracer: TraceCollector | None = None
            try:

                async def _noop_emit(_evt: str, _payload: dict[str, Any]) -> None:
                    return None

                prefetch_tracer = TraceCollector(
                    run_id=f"prefetch_{run_id}",
                    thread_id=thread_id,
                    caches=self._caches_map(),
                    event_sink=_noop_emit,
                )
                scoped_llm = _bind_llm_for_run(
                    self._base_llm_client,
                    self.settings,
                    on_usage=prefetch_tracer.record_llm_usage,
                )
                fast_base = self._base_fast_llm_client
                if fast_base is None and self.settings.llm_fast_model.strip():
                    fast_base = create_fast_llm_client(self.settings)
                scoped_fast = (
                    _bind_llm_for_run(
                        fast_base,
                        self.settings,
                        on_usage=prefetch_tracer.record_llm_usage,
                    )
                    if fast_base is not None
                    else None
                )
                # prefetch_store 传 None 防止内部 worker 递归等待自己 task
                prefetch_deps = GraphDependencies(
                    settings=self.settings,
                    llm_client=scoped_llm,
                    map_service=self.map_service,
                    weather_service=self.weather_service,
                    search_service=self.search_service,
                    app_db=None,
                    tracer=prefetch_tracer,
                    fast_llm_client=scoped_fast,
                    prefetch_store=None,
                )
                prefetch_state: TripGraphState = {
                    "thread_id": thread_id,
                    "trip_request": prefetch_req,
                    "weather_days": weather_days,
                }
                poi_out, hotel_out, rest_out = await asyncio.gather(
                    worker_pois(prefetch_state, prefetch_deps),
                    worker_hotels(prefetch_state, prefetch_deps),
                    worker_restaurants(prefetch_state, prefetch_deps),
                )
                self._prefetch_store.put(
                    thread_id,
                    dest,
                    fingerprint=fingerprint,
                    payloads={
                        "worker_pois": poi_out,
                        "worker_hotels": hotel_out,
                        "worker_restaurants": rest_out,
                    },
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "HITL1 background prefetch skipped (%s/%s): %s",
                    thread_id,
                    dest,
                    exc,
                )
            finally:
                if prefetch_tracer is not None and self.quota_guard is not None:
                    record_fn = getattr(self.quota_guard, "record_usage", None)
                    if callable(record_fn):
                        summary = prefetch_tracer.finalize()
                        record_fn(
                            tokens=int(summary.total_tokens or 0),
                            map_calls=int(summary.map_api_calls or 0),
                        )

        task = asyncio.create_task(_prefetch_job())
        self._prefetch_tasks.add(task)
        task.add_done_callback(self._prefetch_tasks.discard)
        self._prefetch_store.register_task(thread_id, dest, task)

    async def _get_thread_state(self, thread_id: str) -> Any:
        """构造只读图读取指定线程的 Checkpoint 状态快照。"""
        _, deps = self._build_run_deps("__inspect__", thread_id, event_sink=None)
        readonly_graph = build_trip_agent_graph(deps, checkpointer=self.checkpointer)
        return await readonly_graph.aget_state({"configurable": {"thread_id": thread_id}})

    async def sync_origin_to_checkpoint(
        self,
        thread_id: str,
        *,
        updated_request: TripRequest | None = None,
        updated_itinerary: TripItinerary | None = None,
        logistics: LogisticsAdvice | None = None,
    ) -> None:
        """将出发城市更新同步写回 checkpoints.db，防止后续 partial_replan 回滚丢失。"""
        _, deps = self._build_run_deps("__sync_origin__", thread_id, event_sink=None)
        graph = build_trip_agent_graph(deps, checkpointer=self.checkpointer)
        config = {"configurable": {"thread_id": thread_id}}
        ckpt_state = await graph.aget_state(config)
        if not ckpt_state or not ckpt_state.values:
            return
        patch_values: dict[str, Any] = {}
        if updated_request is not None:
            patch_values["trip_request"] = updated_request
        elif logistics is not None and logistics.origin_city:
            existing_req = ckpt_state.values.get("trip_request")
            if isinstance(existing_req, TripRequest):
                patch_values["trip_request"] = existing_req.model_copy(
                    update={"origin_city": logistics.origin_city}
                )
        if updated_itinerary is not None:
            patch_values["current_itinerary"] = updated_itinerary
        if logistics is not None:
            patch_values["logistics_advice"] = logistics
        if patch_values:
            await graph.aupdate_state(config, patch_values)

    async def sync_itinerary_to_checkpoint(
        self,
        thread_id: str,
        *,
        updated_itinerary: TripItinerary,
        updated_request: TripRequest | None = None,
    ) -> None:
        """将极速微调/一键撤销后的最新行程同步写回 checkpoints.db。"""
        _, deps = self._build_run_deps("__sync_itinerary__", thread_id, event_sink=None)
        graph = build_trip_agent_graph(deps, checkpointer=self.checkpointer)
        config = {"configurable": {"thread_id": thread_id}}
        ckpt_state = await graph.aget_state(config)
        if not ckpt_state or not ckpt_state.values:
            return
        patch_values: dict[str, Any] = {
            "current_itinerary": updated_itinerary,
            "days": updated_itinerary.days,
            "violations": updated_itinerary.violations,
            "summary_markdown": updated_itinerary.summary_markdown,
        }
        if updated_request is not None:
            patch_values["trip_request"] = updated_request
        await graph.aupdate_state(config, patch_values)

    async def get_thread_pools(self, thread_id: str) -> dict[str, Any]:
        """读取线程 Checkpoint 中的候选景点、餐厅池、天气与行程请求供极速微调使用。"""
        ckpt_state = await self._get_thread_state(thread_id)
        values = dict(ckpt_state.values) if ckpt_state and ckpt_state.values else {}
        return {
            "trip_request": values.get("trip_request"),
            "poi_pool": list(values.get("poi_pool") or []),
            "restaurant_pool": list(values.get("restaurant_pool") or []),
            "weather_days": list(values.get("weather_days") or []),
            "return_hub_poi": values.get("return_hub_poi"),
            "logistics_advice": values.get("logistics_advice"),
            "raw_recall_poi_order": list(values.get("raw_recall_poi_order") or []),
            "total_candidates": int(values.get("total_candidates") or 0),
        }

    async def refresh_itinerary_summary(
        self,
        thread_id: str,
        itinerary: TripItinerary,
    ) -> TripItinerary:
        """按需重生成当前行程的手账笔录（同步累计每日 LLM 配额并写回 Checkpoint）。"""
        pools = await self.get_thread_pools(thread_id)
        scheduled_rest_ids = {
            s.poi.poi_id
            for day in itinerary.days
            for s in day.stops
            if s.meal_slot is not None or s.poi.category == "food"
        }
        extra_restaurants = [
            r for r in (pools.get("restaurant_pool") or []) if r.poi_id not in scheduled_rest_ids
        ]
        user_prompt = _build_synthesizer_prompt(
            itinerary,
            itinerary.logistics or pools.get("logistics_advice"),
            list(itinerary.sources),
            extra_restaurants=extra_restaurants or None,
        )

        def _record_usage(usage: LLMUsage) -> None:
            if self.quota_guard is not None:
                record_fn = getattr(self.quota_guard, "record_usage", None)
                if callable(record_fn):
                    record_fn(tokens=int(usage.total_tokens or 0), map_calls=0)

        llm_client = _bind_llm_for_run(
            self._base_llm_client,
            self.settings,
            on_usage=_record_usage,
        )
        chunks: list[str] = []
        async for chunk in llm_client.stream_text(_SYNTHESIZER_SYSTEM_PROMPT, user_prompt):
            if chunk:
                chunks.append(chunk)
        new_summary = "".join(chunks).strip() or itinerary.summary_markdown
        updated = itinerary.model_copy(update={"summary_markdown": new_summary})
        await self.sync_itinerary_to_checkpoint(thread_id, updated_itinerary=updated)
        return updated

    async def run_memory_extraction(
        self,
        user_id: str,
        itinerary: TripItinerary,
        committed_user_messages: list[str] | None = None,
        thread_id: str | None = None,
    ) -> UserPreferences:
        """在主图热路径外执行长期偏好提炼（供直接 await 或 FastAPI BackgroundTasks 调用）。"""
        msgs = committed_user_messages
        if msgs is None:
            msgs = []
            if thread_id is not None:
                ckpt_tuple = await self.checkpointer.aget_tuple(
                    {"configurable": {"thread_id": thread_id}}
                )
                if ckpt_tuple is not None:
                    channel_values = ckpt_tuple.checkpoint.get("channel_values", {})
                    msgs = list(channel_values.get("committed_user_messages") or [])

        def _record_usage(usage: LLMUsage) -> None:
            if self.quota_guard is not None:
                record_fn = getattr(self.quota_guard, "record_usage", None)
                if callable(record_fn):
                    record_fn(tokens=int(usage.total_tokens or 0), map_calls=0)

        llm_client = _bind_llm_for_run(
            self._base_llm_client,
            self.settings,
            on_usage=_record_usage,
        )
        return await extract_and_save_preferences(
            user_id=user_id,
            confirmed_itinerary=itinerary,
            committed_user_messages=list(msgs),
            llm_client=llm_client,
            app_db=self.app_db,
        )

    async def cancel_run_state(self, user_id: str, thread_id: str, run_id: str) -> None:
        """校验行程归属并原子释放活动运行锁，将状态标记为 cancelled。"""
        trip = await self.app_db.get_trip_for_user(thread_id, user_id)
        await self.app_db.release_run_lock(
            thread_id=thread_id,
            run_id=run_id,
            final_status="cancelled",
        )
        if trip.active_run_id == run_id:
            await self.app_db.append_run_event(
                run_id,
                thread_id,
                "run_cancelled",
                {"run_id": run_id, "thread_id": thread_id},
            )

    async def inspect_thread_snapshot(self, user_id: str, thread_id: str) -> dict[str, Any]:
        """校验归属并从 Checkpoint 提炼线程的挂起中断、历史消息、回复与最新行程。"""
        trip = await self.app_db.get_trip_for_user(thread_id, user_id)
        ckpt_state = await self._get_thread_state(thread_id)
        next_nodes = tuple(ckpt_state.next) if ckpt_state and ckpt_state.next else ()
        tasks = tuple(ckpt_state.tasks) if ckpt_state and ckpt_state.tasks else ()
        values = dict(ckpt_state.values) if ckpt_state and ckpt_state.values else {}

        interrupt_type, interrupt_payload = _extract_interrupt_info(
            None,
            next_nodes,
            tasks,
            values,
        )
        pending_interrupt: dict[str, Any] | None = None
        if interrupt_type is not None:
            payload_dict = dict(interrupt_payload or {})
            pending_interrupt = {
                "interrupt_type": interrupt_type,
                "payload": payload_dict,
                "validation_errors": list(payload_dict.get("validation_errors") or []),
            }

        committed_user_messages = [str(m) for m in (values.get("committed_user_messages") or [])]
        itinerary: TripItinerary | None = values.get("current_itinerary") or trip.latest_itinerary
        response_text = str(
            values.get("general_reply")
            or values.get("summary_markdown")
            or (itinerary.summary_markdown if itinerary is not None else "")
            or ""
        )
        return {
            "pending_interrupt": pending_interrupt,
            "committed_user_messages": committed_user_messages,
            "response_text": response_text,
            "itinerary": itinerary,
        }

    async def prepare_chat_run(
        self,
        user_id: str,
        thread_id: str | None = None,
    ) -> PreparedRun:
        """在建流前创建或校验行程归属并原子抢占 active_run_id 锁。"""
        if thread_id is None:
            trip = await self.app_db.create_trip(user_id=user_id)
            is_new_trip = True
        else:
            trip = await self.app_db.get_trip_for_user(thread_id, user_id)
            is_new_trip = False

        run_id = await self.app_db.acquire_run_lock(trip.thread_id, user_id=user_id)
        return PreparedRun(
            run_id=run_id,
            thread_id=trip.thread_id,
            parent_thread_id=trip.parent_thread_id,
            prev_status=trip.status,
            is_new_trip=is_new_trip,
        )

    async def execute_prepared_chat_run(
        self,
        *,
        prepared: PreparedRun,
        user_id: str,
        message: str,
        event_sink: EventSink | None = None,
        record_sink: RecordSink | None = None,
        run_background_memory: bool = True,
        seed_intent: TripIntent | None = None,
    ) -> SessionRunResult:
        """基于预锁句柄执行对话/规划运行，支持实时回传持久化 RunEventRecord。"""

        async def _prepare_input(
            graph: CompiledStateGraph[Any, Any, Any, Any],
            config: dict[str, Any],
        ) -> Any:
            graph_input: Any = {
                "thread_id": prepared.thread_id,
                "run_id": prepared.run_id,
                "user_id": user_id,
                "user_message": message,
            }
            if seed_intent is not None:
                graph_input["intent"] = seed_intent
            if prepared.is_new_trip:
                return graph_input

            ckpt_state = await graph.aget_state(config)
            next_nodes = tuple(ckpt_state.next) if ckpt_state and ckpt_state.next else ()
            ckpt_values = dict(ckpt_state.values) if ckpt_state and ckpt_state.values else {}

            if prepared.prev_status in ("cancelled", "failed"):
                if ckpt_values.get("current_itinerary") is None:
                    await self.checkpointer.adelete_thread(prepared.thread_id)
            elif prepared.prev_status == "waiting_hitl" and any(
                node in next_nodes for node in _HITL_WAIT_NODES
            ):
                return Command(resume={"action": "revise", "message": message})
            return graph_input

        return await self._run_with_lock_guard(
            user_id=user_id,
            thread_id=prepared.thread_id,
            parent_thread_id=prepared.parent_thread_id,
            prev_status=prepared.prev_status,
            run_id=prepared.run_id,
            original_message=message,
            prepare_input=_prepare_input,
            event_sink=event_sink,
            record_sink=record_sink,
            run_background_memory=run_background_memory,
        )

    async def prepare_resume_run(
        self,
        user_id: str,
        thread_id: str,
    ) -> PreparedRun:
        """在建流前抢锁并校验目标线程是否处于 HITL 挂起态，否则立即释放锁并抛错。"""
        trip = await self.app_db.get_trip_for_user(thread_id, user_id)
        run_id = await self.app_db.acquire_run_lock(thread_id, user_id=user_id)
        try:
            ckpt_state = await self._get_thread_state(thread_id)
            next_nodes = tuple(ckpt_state.next) if ckpt_state and ckpt_state.next else ()
            if not any(node in next_nodes for node in _HITL_WAIT_NODES):
                await self.app_db.release_run_lock(
                    thread_id=thread_id,
                    run_id=run_id,
                    final_status=trip.status,
                )
                raise InvalidResumeStateError(
                    f"Trip '{thread_id}' is not waiting at an HITL interrupt"
                )
        except InvalidResumeStateError:
            raise
        except BaseException:
            await self.app_db.release_run_lock(
                thread_id=thread_id,
                run_id=run_id,
                final_status=trip.status,
            )
            raise

        return PreparedRun(
            run_id=run_id,
            thread_id=thread_id,
            parent_thread_id=trip.parent_thread_id,
            prev_status=trip.status,
            is_new_trip=False,
        )

    async def execute_prepared_resume_run(
        self,
        *,
        prepared: PreparedRun,
        user_id: str,
        resume_payload: dict[str, Any],
        event_sink: EventSink | None = None,
        record_sink: RecordSink | None = None,
        run_background_memory: bool = True,
    ) -> SessionRunResult:
        """基于预锁句柄恢复 HITL 中断，支持实时回传持久化 RunEventRecord。"""

        async def _prepare_input(
            graph: CompiledStateGraph[Any, Any, Any, Any],
            config: dict[str, Any],
        ) -> Any:
            ckpt_state = await graph.aget_state(config)
            next_nodes = tuple(ckpt_state.next) if ckpt_state and ckpt_state.next else ()
            if not any(node in next_nodes for node in _HITL_WAIT_NODES):
                await self.app_db.release_run_lock(
                    thread_id=prepared.thread_id,
                    run_id=prepared.run_id,
                    final_status=prepared.prev_status,
                )
                raise InvalidResumeStateError(
                    f"Trip '{prepared.thread_id}' is not waiting at an HITL interrupt"
                )
            return Command(resume=resume_payload)

        return await self._run_with_lock_guard(
            user_id=user_id,
            thread_id=prepared.thread_id,
            parent_thread_id=prepared.parent_thread_id,
            prev_status=prepared.prev_status,
            run_id=prepared.run_id,
            original_message="",
            prepare_input=_prepare_input,
            event_sink=event_sink,
            record_sink=record_sink,
            run_background_memory=run_background_memory,
        )

    async def start_or_chat(
        self,
        user_id: str,
        message: str,
        thread_id: str | None = None,
        event_sink: EventSink | None = None,
        run_background_memory: bool = True,
    ) -> SessionRunResult:
        """发起新会话、在 HITL 中断态自动转 revise 续跑，或恢复已取消/已完成的线程。"""
        prepared = await self.prepare_chat_run(user_id=user_id, thread_id=thread_id)
        return await self.execute_prepared_chat_run(
            prepared=prepared,
            user_id=user_id,
            message=message,
            event_sink=event_sink,
            run_background_memory=run_background_memory,
        )

    async def resume_hitl(
        self,
        user_id: str,
        thread_id: str,
        resume_payload: dict[str, Any],
        event_sink: EventSink | None = None,
        run_background_memory: bool = True,
    ) -> SessionRunResult:
        """校验归属与中断状态后，通过 Command(resume=...) 幂等恢复 HITL #1 或 HITL #2。"""
        prepared = await self.prepare_resume_run(user_id=user_id, thread_id=thread_id)
        return await self.execute_prepared_resume_run(
            prepared=prepared,
            user_id=user_id,
            resume_payload=resume_payload,
            event_sink=event_sink,
            run_background_memory=run_background_memory,
        )

    async def _run_with_lock_guard(
        self,
        *,
        user_id: str,
        thread_id: str,
        parent_thread_id: str | None,
        prev_status: TripStatus,
        run_id: str,
        original_message: str,
        prepare_input: Callable[
            [CompiledStateGraph[Any, Any, Any, Any], dict[str, Any]],
            Awaitable[Any],
        ],
        event_sink: EventSink | None,
        record_sink: RecordSink | None,
        run_background_memory: bool,
    ) -> SessionRunResult:
        tracer, deps = self._build_run_deps(run_id, thread_id, event_sink, record_sink=record_sink)
        graph = build_trip_agent_graph(deps, checkpointer=self.checkpointer)
        config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}

        try:
            graph_input = await prepare_input(graph, config)
        except InvalidResumeStateError:
            raise
        except asyncio.CancelledError:
            await self._handle_run_failure(
                user_id=user_id,
                thread_id=thread_id,
                run_id=run_id,
                status="cancelled",
                deps=deps,
                tracer=tracer,
            )
            raise
        except BaseException as exc:
            await self._handle_run_failure(
                user_id=user_id,
                thread_id=thread_id,
                run_id=run_id,
                status="failed",
                deps=deps,
                tracer=tracer,
                error=exc,
            )
            raise

        return await self._execute_and_handle_restart(
            user_id=user_id,
            thread_id=thread_id,
            parent_thread_id=parent_thread_id,
            prev_status=prev_status,
            run_id=run_id,
            original_message=original_message,
            graph_input=graph_input,
            graph=graph,
            config=config,
            deps=deps,
            tracer=tracer,
            event_sink=event_sink,
            record_sink=record_sink,
            run_background_memory=run_background_memory,
        )

    async def _persist_trace_and_release_lock(
        self,
        *,
        user_id: str,
        thread_id: str,
        run_id: str,
        final_status: TripStatus,
        deps: GraphDependencies,
        tracer: TraceCollector,
        values: dict[str, Any] | None = None,
        title: str | None = None,
        destination: str | None = None,
        latest_itinerary: TripItinerary | None = None,
    ) -> RunTraceSummary:
        state_vals = values or {}
        trace_summary = tracer.finalize(
            repair_rounds=int(state_vals.get("repair_rounds") or 0),
            data_sources=_collect_data_sources(deps, state_vals),
        )
        await self.app_db.save_run_trace(
            RunTraceRecord(
                run_id=run_id,
                thread_id=thread_id,
                user_id=user_id,
                status=final_status,
                total_elapsed_ms=trace_summary.total_elapsed_ms,
                total_tokens=trace_summary.total_tokens,
                trace_payload=trace_summary.model_dump(),
            )
        )
        if latest_itinerary is not None:
            try:
                existing_trip = await self.app_db.get_trip_for_user(thread_id, user_id)
                prev_itin = existing_trip.latest_itinerary
                if prev_itin is not None and prev_itin.model_dump(
                    exclude={"summary_markdown"}
                ) != latest_itinerary.model_dump(exclude={"summary_markdown"}):
                    await self.app_db.push_undo_snapshot(thread_id, prev_itin)
            except Exception:
                logger.warning(
                    "Failed to push undo snapshot for thread=%s",
                    thread_id,
                    exc_info=True,
                )
        await self.app_db.release_run_lock(
            thread_id=thread_id,
            run_id=run_id,
            final_status=final_status,
            title=title,
            destination=destination,
            latest_itinerary=latest_itinerary,
        )
        return trace_summary

    async def _execute_and_handle_restart(
        self,
        *,
        user_id: str,
        thread_id: str,
        parent_thread_id: str | None,
        prev_status: TripStatus,
        run_id: str,
        original_message: str,
        graph_input: Any,
        graph: CompiledStateGraph[Any, Any, Any, Any],
        config: dict[str, Any],
        deps: GraphDependencies,
        tracer: TraceCollector,
        event_sink: EventSink | None,
        record_sink: RecordSink | None,
        run_background_memory: bool,
    ) -> SessionRunResult:
        run_finalized = False
        restart_needed = False
        restart_intent: TripIntent | None = None

        try:
            await tracer.emit_event(
                "run_started",
                {
                    "run_id": run_id,
                    "thread_id": thread_id,
                    "parent_thread_id": parent_thread_id,
                },
            )
            raw_result = await graph.ainvoke(graph_input, config)
            post_state = await graph.aget_state(config)
            next_nodes = tuple(post_state.next) if post_state and post_state.next else ()
            tasks = tuple(post_state.tasks) if post_state and post_state.tasks else ()
            values = (
                dict(post_state.values) if post_state and post_state.values else dict(raw_result)
            )

            if values.get("restart_requested") is True:
                self.invalidate_prefetch(thread_id)
                old_status: TripStatus = (
                    prev_status
                    if prev_status in ("completed", "waiting_hitl")
                    else ("completed" if values.get("current_itinerary") is not None else "failed")
                )
                await self._persist_trace_and_release_lock(
                    user_id=user_id,
                    thread_id=thread_id,
                    run_id=run_id,
                    final_status=old_status,
                    deps=deps,
                    tracer=tracer,
                    values=values,
                )
                run_finalized = True
                restart_needed = True
                restart_intent = values.get("restart_intent")
            else:
                interrupt_type, interrupt_payload = _extract_interrupt_info(
                    raw_result if isinstance(raw_result, dict) else None,
                    next_nodes,
                    tasks,
                    values,
                )
                final_status: TripStatus = (
                    "waiting_hitl" if interrupt_type is not None else "completed"
                )
                itinerary: TripItinerary | None = values.get("current_itinerary")
                trip_req = values.get("trip_request")
                intent: TripIntent | None = values.get("intent")
                destination = (
                    (itinerary.request.destination if itinerary is not None else None)
                    or (trip_req.destination if trip_req is not None else None)
                    or (intent.destination if intent is not None else None)
                )
                title = f"{destination}之旅" if destination else None
                response_text = str(
                    values.get("general_reply") or values.get("summary_markdown") or ""
                )

                clean_user_msg = original_message.strip()
                if clean_user_msg:
                    await self.app_db.append_trip_message(
                        thread_id,
                        "user",
                        clean_user_msg,
                        run_id=run_id,
                    )
                if interrupt_type is None and response_text.strip():
                    await self.app_db.append_trip_message(
                        thread_id,
                        "assistant",
                        response_text,
                        run_id=run_id,
                    )

                trace_summary = await self._persist_trace_and_release_lock(
                    user_id=user_id,
                    thread_id=thread_id,
                    run_id=run_id,
                    final_status=final_status,
                    deps=deps,
                    tracer=tracer,
                    values=values,
                    title=title,
                    destination=destination,
                    latest_itinerary=itinerary,
                )
                run_finalized = True

                # 必须在数据库释放 active_run_id 锁之后再推送 hitl_interrupt，消除快速恢复 409 竞态
                if interrupt_type is not None:
                    await tracer.emit_event(
                        "hitl_interrupt",
                        {
                            "run_id": run_id,
                            "thread_id": thread_id,
                            "interrupt_type": interrupt_type,
                            "payload": interrupt_payload,
                            "validation_errors": list(
                                (interrupt_payload or {}).get("validation_errors") or []
                            ),
                        },
                    )

                await tracer.emit_event(
                    "trace_completed",
                    {
                        "run_id": run_id,
                        "thread_id": thread_id,
                        "status": final_status,
                        "trace": trace_summary.model_dump(),
                    },
                )

                if interrupt_type == "hitl1" and self.settings.enable_hitl1_prefetch:
                    self._maybe_schedule_hitl1_prefetch(
                        thread_id=thread_id,
                        values=values,
                        interrupt_payload=interrupt_payload,
                        run_id=run_id,
                    )

                route_val = values.get("route")
                itinerary_changed = (
                    bool(values.get("itinerary_updated_this_turn")) and itinerary is not None
                )
                if (
                    final_status == "completed"
                    and itinerary is not None
                    and itinerary_changed
                    and run_background_memory
                ):
                    committed_msgs = list(values.get("committed_user_messages") or [])
                    try:
                        await self.run_memory_extraction(
                            user_id=user_id,
                            itinerary=itinerary,
                            committed_user_messages=committed_msgs,
                        )
                    except Exception:
                        logger.warning(
                            "Background memory extraction failed for user=%s thread=%s",
                            user_id,
                            thread_id,
                            exc_info=True,
                        )

                return SessionRunResult(
                    run_id=run_id,
                    thread_id=thread_id,
                    parent_thread_id=parent_thread_id,
                    status=final_status,
                    route=str(route_val) if route_val is not None else None,
                    itinerary_changed=itinerary_changed,
                    interrupt_type=interrupt_type,
                    interrupt_payload=interrupt_payload,
                    response_text=response_text,
                    itinerary=itinerary,
                    trace=trace_summary,
                )
        except asyncio.CancelledError:
            if not run_finalized:
                await self._handle_run_failure(
                    user_id=user_id,
                    thread_id=thread_id,
                    run_id=run_id,
                    status="cancelled",
                    deps=deps,
                    tracer=tracer,
                )
            raise
        except BaseException as exc:
            if not run_finalized:
                await self._handle_run_failure(
                    user_id=user_id,
                    thread_id=thread_id,
                    run_id=run_id,
                    status="failed",
                    deps=deps,
                    tracer=tracer,
                    error=exc,
                )
            raise

        assert restart_needed
        child_dest = restart_intent.destination if restart_intent else None
        child_title = f"{child_dest}之旅" if child_dest else "新行程"
        child_trip = await self.app_db.create_trip(
            user_id=user_id,
            title=child_title,
            destination=child_dest,
            parent_thread_id=thread_id,
        )
        child_message = _build_restart_user_message(restart_intent, original_message)
        child_prepared = await self.prepare_chat_run(
            user_id=user_id,
            thread_id=child_trip.thread_id,
        )
        return await self.execute_prepared_chat_run(
            prepared=child_prepared,
            user_id=user_id,
            message=child_message,
            event_sink=event_sink,
            record_sink=record_sink,
            run_background_memory=run_background_memory,
            seed_intent=restart_intent,
        )

    async def _handle_run_failure(
        self,
        *,
        user_id: str,
        thread_id: str,
        run_id: str,
        status: TripStatus,
        deps: GraphDependencies,
        tracer: TraceCollector,
        error: BaseException | None = None,
    ) -> None:
        if status == "failed":
            error_code = type(error).__name__ if error is not None else "RUN_FAILED"
            error_message = (
                (str(error).strip() or type(error).__name__)
                if error is not None
                else "Run execution failed"
            )
            try:
                await tracer.emit_event(
                    "error",
                    {
                        "run_id": run_id,
                        "thread_id": thread_id,
                        "code": error_code,
                        "message": error_message,
                        "recoverable": True,
                    },
                )
            except Exception:
                logger.warning(
                    "Failed to emit error event for run=%s thread=%s",
                    run_id,
                    thread_id,
                    exc_info=True,
                )
        await self._persist_trace_and_release_lock(
            user_id=user_id,
            thread_id=thread_id,
            run_id=run_id,
            final_status=status,
            deps=deps,
            tracer=tracer,
        )
