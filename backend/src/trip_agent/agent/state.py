from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, TypedDict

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
    hotel_pool: list[GroundedPOI]
    restaurant_pool: list[GroundedPOI]
    logistics_advice: LogisticsAdvice | None
    return_hub_poi: GroundedPOI | None

    selected_poi_ids: list[str]
    selected_hotel_id: str | None
    custom_pois: list[str]
    custom_hotel: str | None
    custom_poi_errors: list[str]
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
    summary_markdown: str
    error_message: str | None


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
