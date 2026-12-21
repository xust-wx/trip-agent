from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field

from trip_agent.core.config import Settings
from trip_agent.llm.client import LLMClientProtocol
from trip_agent.mcp_client import MapService
from trip_agent.observability import TraceCollector
from trip_agent.schemas import (
    ConflictMediationPayload,
    ConflictResolutionOption,
    ConstraintViolation,
    DateWindowOption,
    DayPlan,
    DestinationOption,
    EditPatch,
    GroundedPOI,
    HITL1Payload,
    HITL2Payload,
    LogisticsAdvice,
    POICandidate,
    ReviseScope,
    TripIntent,
    TripItinerary,
    TripRequest,
    UserPreferences,
    WeatherDay,
)
from trip_agent.storage import AppDatabase
from trip_agent.tools import SearchService, WeatherService

RouteType = Literal[
    "new_trip",
    "partial_replan",
    "restart_trip",
    "general_qa",
    "unsupported_region",
    "clarify",
    "off_topic",
]


class IntentRouteDecision(BaseModel):
    """入口路由决策与结构化旅行意图。"""

    route: RouteType
    intent: TripIntent = Field(default_factory=TripIntent)
    reason: str = ""
    reply: str = ""
    clarify_questions: list[str] = Field(default_factory=list)


class DestinationRecommendationList(BaseModel):
    """入口 B 模糊目的地推荐列表。"""

    destinations: list[DestinationOption] = Field(default_factory=list)


class CandidatePOIList(BaseModel):
    """Worker A 召回的候选景点列表。"""

    candidates: list[POICandidate] = Field(default_factory=list)


class CandidateRestaurantList(BaseModel):
    """Worker C 从探店攻略中提取的候选餐饮地点列表。"""

    candidates: list[POICandidate] = Field(default_factory=list)


class HotelCandidate(BaseModel):
    """Worker B 从携程榜单/口碑摘要提取的酒店候选。"""

    name: str
    brand: str = ""
    ctrip_rating: float | None = Field(default=None, ge=1.0, le=5.0)
    ctrip_price_cny: float | None = Field(default=None, ge=0.0)
    ctrip_recommended: bool = True
    is_chain: bool = True
    reason: str = ""


class CandidateHotelList(BaseModel):
    """Worker B 从携程推荐中提取的连锁/口碑酒店候选列表。"""

    candidates: list[HotelCandidate] = Field(default_factory=list)


class POIRewriteSuggestion(BaseModel):
    """地图实体对齐失败后的单个别名/正式名改写建议。"""

    original_name: str
    rewritten_name: str = ""
    use_search_query: str = ""
    reason: str = ""


class POIRewriteBatch(BaseModel):
    """Worker 实体对齐失败后的批量改写结果。"""

    rewrites: list[POIRewriteSuggestion] = Field(default_factory=list)


class ReviseScopeDecision(BaseModel):
    """HITL #2 自然语言修改意见解析出的刷新域决策。"""

    revise_scope: ReviseScope = "all"
    hotel_keyword: str | None = None
    poi_keywords: list[str] = Field(default_factory=list)
    dietary_notes: list[str] = Field(default_factory=list)
    reason: str = ""


class HITL1ResumeInput(BaseModel):
    """HITL #1 恢复入参契约（确认目的地、出发日期窗或自然语言微调）。"""

    action: Literal["confirm", "revise"] = "confirm"
    destination: str | None = None
    start_date: str | None = None
    days: int | None = Field(default=None, ge=1, le=14)
    origin_city: str | None = None
    message: str | None = None


class HITL2ResumeInput(BaseModel):
    """HITL #2 恢复入参契约（确认勾选景点、锚定酒店、忌口或提交改域要求）。"""

    action: Literal["confirm", "revise"] = "confirm"
    selected_poi_ids: list[str] | None = None
    custom_pois: list[str] = Field(default_factory=list)
    selected_hotel_id: str | None = None
    custom_hotel: str | None = None
    dietary_restrictions: list[str] | None = None
    message: str | None = None


class ConflictOptionsDraft(BaseModel):
    """LLM 生成的冲突解释与妥协选项草案。"""

    conflict_summary: str
    options: list[ConflictResolutionOption] = Field(default_factory=list)


class ConflictResumeInput(BaseModel):
    """硬约束冲突调解恢复入参契约。"""

    action: Literal["select_option", "keep_as_is", "custom"] = "select_option"
    option_id: str | None = None
    message: str | None = None


AGENT_STATE_MODELS: tuple[tuple[str, str], ...] = (
    (__name__, "IntentRouteDecision"),
    (__name__, "DestinationRecommendationList"),
    (__name__, "CandidatePOIList"),
    (__name__, "CandidateRestaurantList"),
    (__name__, "HotelCandidate"),
    (__name__, "CandidateHotelList"),
    (__name__, "POIRewriteSuggestion"),
    (__name__, "POIRewriteBatch"),
    (__name__, "ReviseScopeDecision"),
    (__name__, "HITL1ResumeInput"),
    (__name__, "HITL2ResumeInput"),
    (__name__, "ConflictOptionsDraft"),
    (__name__, "ConflictResumeInput"),
)


class TripGraphState(TypedDict, total=False):
    """LangGraph 混合状态机共享状态契约。"""

    thread_id: str
    run_id: str
    user_id: str
    user_message: str
    committed_user_messages: list[str]
    hitl_revise_messages: list[str]
    user_preferences: UserPreferences | None

    route: RouteType | None
    intent: TripIntent | None
    trip_request: TripRequest | None
    restart_requested: bool
    restart_intent: TripIntent | None
    general_reply: str | None
    clarify_rounds: int
    clarify_history: list[str]
    pending_clarification: bool

    destination_options: list[DestinationOption]
    weather_days: list[WeatherDay]
    date_windows: list[DateWindowOption]
    hitl1_required: bool
    hitl1_payload: HITL1Payload | None
    hitl1_decision: HITL1ResumeInput | None

    revise_scope: ReviseScope
    hotel_keyword: str | None
    poi_keywords: list[str]
    poi_pool: list[GroundedPOI]
    raw_recall_poi_order: list[str]
    hotel_pool: list[GroundedPOI]
    restaurant_pool: list[GroundedPOI]
    logistics_advice: LogisticsAdvice | None
    return_hub_poi: GroundedPOI | None

    selected_poi_ids: list[str]
    selected_hotel_id: str | None
    custom_pois: list[str]
    custom_hotel: str | None
    custom_poi_errors: list[str]
    must_visit_warnings: list[str]
    hitl2_payload: HITL2Payload | None
    hitl2_decision: HITL2ResumeInput | None

    search_tips: list[str]
    search_sources: list[dict[str, str]]
    poi_sources: list[dict[str, str]]
    hotel_sources: list[dict[str, str]]
    food_sources: list[dict[str, str]]
    total_candidates: int
    pool_merge_count: int

    confirmed_pois: list[GroundedPOI]
    selected_hotel: GroundedPOI | None
    execution_mode: Literal["full_optimize", "partial_replan"]
    needs_delta_fetch: bool

    edit_patch: EditPatch | None
    days: list[DayPlan]
    current_itinerary: TripItinerary | None
    working_buckets: list[list[GroundedPOI]]
    banned_restaurant_ids: list[str]
    violations: list[ConstraintViolation]
    repair_rounds: int
    repair_changed: bool
    repair_exhausted: bool
    conflict_payload: ConflictMediationPayload | None
    conflict_decision: ConflictResumeInput | None
    conflict_mediation_done: bool
    replan_noop_notice: str
    itinerary_updated_this_turn: bool
    summary_markdown: str
    error_message: str | None


def _normalize_prefetch_city(city: str) -> str:
    clean = "".join(str(city or "").split())
    for suffix in ("特别行政区", "市"):
        if len(clean) > len(suffix) and clean.endswith(suffix):
            clean = clean[: -len(suffix)]
            break
    return clean.lower()


class HITL1PrefetchStore:
    """HITL #1 等待期间的内存态候选预取存储（TTL 隔离 + 任务并发合并 + LRU 上限）。"""

    def __init__(self, *, ttl_seconds: float = 600.0, max_entries: int = 32) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._entries: dict[tuple[str, str], dict[str, Any]] = {}
        self._tasks: dict[tuple[str, str], asyncio.Task[Any]] = {}

    def _prune_expired(self) -> None:
        now = time.monotonic()
        expired = [
            key
            for key, val in self._entries.items()
            if (now - float(val.get("ts", 0.0))) > self._ttl_seconds
        ]
        for key in expired:
            self._entries.pop(key, None)

    def register_task(
        self,
        thread_id: str,
        city: str,
        task: asyncio.Task[Any],
    ) -> None:
        key = (thread_id, _normalize_prefetch_city(city))
        self._tasks[key] = task

        def _on_done(done_task: asyncio.Task[Any]) -> None:
            if self._tasks.get(key) is done_task:
                self._tasks.pop(key, None)

        task.add_done_callback(_on_done)

    def put(
        self,
        thread_id: str,
        city: str,
        *,
        fingerprint: tuple[Any, ...],
        payloads: dict[str, dict[str, Any]],
    ) -> None:
        self._prune_expired()
        key = (thread_id, _normalize_prefetch_city(city))
        if key not in self._entries and len(self._entries) >= self._max_entries:
            oldest_key = min(
                self._entries,
                key=lambda k: float(self._entries[k].get("ts", 0.0)),
            )
            self._entries.pop(oldest_key, None)
        self._entries[key] = {
            "ts": time.monotonic(),
            "fingerprint": fingerprint,
            "payloads": payloads,
        }

    async def get_for_worker(
        self,
        thread_id: str,
        city: str,
        worker_key: str,
        *,
        fingerprint: tuple[Any, ...],
        wait_timeout_seconds: float = 20.0,
    ) -> dict[str, Any] | None:
        norm_city = _normalize_prefetch_city(city)
        if not thread_id or not norm_city:
            return None
        key = (thread_id, norm_city)
        self._prune_expired()

        entry = self._entries.get(key)
        if entry is None:
            inflight = self._tasks.get(key)
            if inflight is not None and not inflight.done():
                try:
                    await asyncio.wait_for(
                        asyncio.shield(inflight),
                        timeout=wait_timeout_seconds,
                    )
                except (TimeoutError, asyncio.CancelledError, RuntimeError):
                    return None
                self._prune_expired()
                entry = self._entries.get(key)

        if entry is None:
            return None
        if entry.get("fingerprint") != fingerprint:
            return None
        worker_payload = (entry.get("payloads") or {}).get(worker_key)
        return dict(worker_payload) if isinstance(worker_payload, dict) else None

    def invalidate_thread(self, thread_id: str) -> None:
        for k in [k for k in self._entries if k[0] == thread_id]:
            self._entries.pop(k, None)
        for k in [k for k in self._tasks if k[0] == thread_id]:
            task = self._tasks.pop(k, None)
            if task is not None and not task.done():
                task.cancel()

    def clear(self) -> None:
        for task in list(self._tasks.values()):
            if not task.done():
                task.cancel()
        self._tasks.clear()
        self._entries.clear()


@dataclass(slots=True)
class GraphDependencies:
    """图节点运行时注入的非序列化外部依赖集合。"""

    settings: Settings
    llm_client: LLMClientProtocol
    map_service: MapService
    weather_service: WeatherService
    search_service: SearchService
    app_db: AppDatabase | None = None
    tracer: TraceCollector | None = None
    fast_llm_client: LLMClientProtocol | None = None
    prefetch_store: HITL1PrefetchStore | None = None

    @property
    def structured_llm(self) -> LLMClientProtocol:
        """结构化候选提取与别名改写优先使用快模型，未配置时平滑回退主模型。"""
        return self.fast_llm_client or self.llm_client
