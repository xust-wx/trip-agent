from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from trip_agent.schemas import (
    BaselineMetrics,
    BudgetScope,
    ItineraryMetrics,
    LogisticsAdvice,
    PaceMode,
    TransportMode,
    TripItinerary,
    TripStatus,
    UserPreferences,
)
from trip_agent.storage import RunEventRecord, RunTraceRecord, TripRecord


class ErrorResponse(BaseModel):
    """统一结构化 API 错误响应契约。"""

    code: str
    message: str
    detail: str = ""


def _validate_str_list_items(
    values: list[str] | None, *, max_item_len: int = 128
) -> list[str] | None:
    if values is None:
        return None
    cleaned: list[str] = []
    for raw in values:
        item = str(raw).strip()
        if len(item) > max_item_len:
            raise ValueError(f"list item length must be <= {max_item_len}")
        if item:
            cleaned.append(item)
    return cleaned


class ChatStreamRequest(BaseModel):
    """发起新对话或续聊的 SSE 请求体。"""

    message: str = Field(..., min_length=1, max_length=4000)
    thread_id: str | None = Field(default=None, max_length=128)

    @field_validator("message")
    @classmethod
    def validate_non_blank_message(cls, value: str) -> str:
        """去除首尾空白并校验对话消息非空。"""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("message must not be blank")
        return cleaned


class ResumeStreamRequest(BaseModel):
    """HITL #1 / #2 / 冲突调解恢复请求体，兼容结构化确认与自然语言修订。"""

    action: Literal["confirm", "revise", "select_option", "keep_as_is", "custom"] = "confirm"
    destination: str | None = Field(default=None, max_length=64)
    start_date: str | None = Field(default=None, max_length=32)
    days: int | None = Field(default=None, ge=1, le=14)
    origin_city: str | None = Field(default=None, max_length=64)
    selected_poi_ids: list[str] | None = Field(default=None, max_length=50)
    custom_pois: list[str] = Field(default_factory=list, max_length=20)
    selected_hotel_id: str | None = Field(default=None, max_length=128)
    custom_hotel: str | None = Field(default=None, max_length=128)
    dietary_restrictions: list[str] | None = Field(default=None, max_length=20)
    option_id: str | None = Field(default=None, max_length=64)
    message: str | None = Field(default=None, max_length=2000)

    @field_validator("selected_poi_ids", "custom_pois", "dietary_restrictions")
    @classmethod
    def validate_resume_lists(cls, value: list[str] | None) -> list[str] | None:
        return _validate_str_list_items(value, max_item_len=128)

    def to_resume_payload(self) -> dict[str, Any]:
        """转换为 LangGraph Command(resume=...) 所需字典载荷。"""
        return self.model_dump(exclude_none=True)


class TripSummaryDTO(BaseModel):
    """历史行程列表项摘要。"""

    thread_id: str
    parent_thread_id: str | None = None
    title: str
    destination: str | None = None
    start_date: str | None = None
    days: int | None = None
    status: TripStatus
    active_run_id: str | None = None
    has_itinerary: bool = False
    created_at: float
    updated_at: float

    @classmethod
    def from_record(cls, record: TripRecord) -> TripSummaryDTO:
        """从存储层 TripRecord 构建前端列表摘要。"""
        req = record.latest_itinerary.request if record.latest_itinerary is not None else None
        return cls(
            thread_id=record.thread_id,
            parent_thread_id=record.parent_thread_id,
            title=record.title,
            destination=record.destination,
            start_date=req.start_date if req is not None else None,
            days=req.days if req is not None else None,
            status=record.status,
            active_run_id=record.active_run_id,
            has_itinerary=record.latest_itinerary is not None,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )


class PendingInterruptDTO(BaseModel):
    """待确认的 HITL 中断上下文。"""

    interrupt_type: Literal["hitl1", "hitl2", "conflict"]
    payload: dict[str, Any] = Field(default_factory=dict)
    validation_errors: list[str] = Field(default_factory=list)


class TripMessageDTO(BaseModel):
    """会话消息视图条目。"""

    role: Literal["user", "assistant", "system"]
    content: str


class TripDetailResponse(BaseModel):
    """单个行程的完整恢复视图（含挂起中断、历史消息与最新行程）。"""

    thread_id: str
    parent_thread_id: str | None = None
    title: str
    destination: str | None = None
    status: TripStatus
    active_run_id: str | None = None
    latest_run_id: str | None = None
    pending_interrupt: PendingInterruptDTO | None = None
    messages: list[TripMessageDTO] = Field(default_factory=list)
    itinerary: TripItinerary | None = None
    undo_count: int = 0
    created_at: float
    updated_at: float


class TripListResponse(BaseModel):
    """当前用户的行程列表响应。"""

    items: list[TripSummaryDTO] = Field(default_factory=list)
    total: int = 0


class DeleteTripResponse(BaseModel):
    """删除行程响应。"""

    deleted: bool = True
    thread_id: str


class UpdateOriginRequest(BaseModel):
    """更新行程出发城市并重算城际大交通请求体。"""

    origin_city: str = Field(..., min_length=1, max_length=64)
    save_to_preferences: bool = True

    @field_validator("origin_city")
    @classmethod
    def validate_non_blank_origin(cls, value: str) -> str:
        """去除首尾空白并校验出发城市非空。"""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("origin_city must not be blank")
        return cleaned


class UpdateOriginResponse(BaseModel):
    """更新出发城市后的城际交通建议与行程快照响应。"""

    thread_id: str
    origin_city: str
    logistics: LogisticsAdvice
    itinerary: TripItinerary | None = None


QuickEditActionType = Literal[
    "remove_stop",
    "move_stop",
    "swap_restaurant",
    "insert_unscheduled",
    "switch_pace_variant",
]


class QuickEditRequest(BaseModel):
    """零 LLM 极速微调请求体（直接操控手账站点或一键切换节奏方案）。"""

    action: QuickEditActionType
    day_index: int | None = Field(default=None, ge=1, le=14)
    poi_id: str | None = Field(default=None, max_length=128)
    direction: Literal["up", "down"] | None = None
    pace_target: Literal["relaxed", "balanced"] | None = None


class QuickEditResponse(BaseModel):
    """极速微调响应：返回确定性优化后的新行程、变更摘要与耗时。"""

    thread_id: str
    action: QuickEditActionType
    changed: bool
    summary: str
    affected_days: list[int] = Field(default_factory=list)
    elapsed_ms: float = 0.0
    summary_stale: bool = False
    itinerary: TripItinerary


class RestoreItineraryRequest(BaseModel):
    """一键撤销请求体（空体即可，服务端仅从自身可信撤销栈出栈回滚，忽略客户端快照）。"""

    model_config = {"extra": "ignore"}


class RestoreItineraryResponse(BaseModel):
    """一键撤销恢复后的持久化确认响应。"""

    thread_id: str
    restored: bool = True
    itinerary: TripItinerary
    remaining_undo_count: int = 0


class RefreshSummaryResponse(BaseModel):
    """按需刷新手账笔录响应。"""

    thread_id: str
    summary_markdown: str
    itinerary: TripItinerary


class UserPreferencesUpdate(BaseModel):
    """用户长期偏好更新载荷（严禁包含可伪造的 user_id）。"""

    origin_city: str | None = Field(default=None, max_length=64)
    travelers: str | None = Field(default=None, max_length=64)
    pace: PaceMode | None = None
    budget_cny: float | None = Field(default=None, gt=0, le=1_000_000, allow_inf_nan=False)
    budget_scope: BudgetScope = "total"
    dietary_restrictions: list[str] = Field(default_factory=list, max_length=30)
    preferences: list[str] = Field(default_factory=list, max_length=30)
    avoid: list[str] = Field(default_factory=list, max_length=30)
    transport_mode: TransportMode | None = None

    @field_validator("dietary_restrictions", "preferences", "avoid")
    @classmethod
    def validate_preference_lists(cls, value: list[str]) -> list[str]:
        res = _validate_str_list_items(value, max_item_len=64)
        return res if res is not None else []

    def to_user_preferences(self, user_id: str) -> UserPreferences:
        """强制绑定鉴权后的 user_id 构造持久化偏好对象。"""
        return UserPreferences(
            user_id=user_id,
            origin_city=self.origin_city,
            travelers=self.travelers,
            pace=self.pace,
            budget_cny=self.budget_cny,
            budget_scope=self.budget_scope,
            dietary_restrictions=list(self.dietary_restrictions),
            preferences=list(self.preferences),
            avoid=list(self.avoid),
            transport_mode=self.transport_mode,
        )


class RunEventDTO(BaseModel):
    """持久化运行事件 DTO。"""

    id: int | None = None
    run_id: str
    thread_id: str
    seq: int
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: float

    @classmethod
    def from_record(cls, record: RunEventRecord) -> RunEventDTO:
        """从存储层 RunEventRecord 转换为接口 DTO。"""
        return cls(
            id=record.id,
            run_id=record.run_id,
            thread_id=record.thread_id,
            seq=record.seq,
            event_type=record.event_type,
            payload=dict(record.payload),
            created_at=record.created_at,
        )


class RunEventsResponse(BaseModel):
    """增量查询运行事件响应。"""

    thread_id: str
    run_id: str
    events: list[RunEventDTO] = Field(default_factory=list)
    last_seq: int = 0


class CancelRunResponse(BaseModel):
    """中止运行任务结果响应。"""

    thread_id: str
    run_id: str
    status: TripStatus
    cancelled: bool


class TripTracesResponse(BaseModel):
    """行程可观测性 Trace 摘要与优化基线对比响应。"""

    thread_id: str
    traces: list[RunTraceRecord] = Field(default_factory=list)
    baseline_comparison: list[BaselineMetrics] = Field(default_factory=list)
    itinerary_metrics: ItineraryMetrics | None = None


class HealthResponse(BaseModel):
    """健康检查、有效运行模式、缓存命中统计与前端公开配置响应。"""

    status: Literal["ok"] = "ok"
    modes: dict[str, str] = Field(default_factory=dict)
    cache_stats: dict[str, dict[str, Any]] = Field(default_factory=dict)
    recovered_stale_runs: int = 0
    public_config: dict[str, str] = Field(default_factory=dict)
