from __future__ import annotations

import datetime as dt
import math
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


def hhmm_to_minutes(hhmm: str) -> int:
    """将 '09:30' 转为当天分钟数 570。"""
    parts = hhmm.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid HH:MM format: {hhmm}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 24 and 0 <= minute < 60) or (hour == 24 and minute > 0):
        raise ValueError(f"Time out of range: {hhmm}")
    return hour * 60 + minute


def minutes_to_hhmm(total_minutes: int) -> str:
    """将当天分钟数 570 转为 '09:30'。"""
    total_minutes = max(0, int(total_minutes))
    hour = (total_minutes // 60) % 24
    minute = total_minutes % 60
    return f"{hour:02d}:{minute:02d}"


class GeoPoint(BaseModel):
    """GCJ-02 (高德坐标系) 经纬度点。"""

    lng: float = Field(..., ge=-180.0, le=180.0, description="经度")
    lat: float = Field(..., ge=-90.0, le=90.0, description="纬度")

    def to_amap_str(self) -> str:
        return f"{self.lng:.6f},{self.lat:.6f}"

    @classmethod
    def from_amap_str(cls, coord: str) -> GeoPoint:
        lng_str, lat_str = coord.strip().split(",")
        return cls(lng=float(lng_str), lat=float(lat_str))

    def haversine_km(self, other: GeoPoint) -> float:
        """计算两点间球面直线距离 (km)，用于聚类与粗筛。"""
        r = 6371.0
        lat1, lon1 = math.radians(self.lat), math.radians(self.lng)
        lat2, lon2 = math.radians(other.lat), math.radians(other.lng)
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
        return 2 * r * math.asin(math.sqrt(a))


class TimeWindow(BaseModel):
    """营业/可访问时间窗，以当天 00:00 起的分钟数表示。"""

    open_minute: int = Field(default=540, ge=0, le=1440, description="开放时间，默认 09:00")
    close_minute: int = Field(default=1080, ge=0, le=1440, description="闭馆/打烊时间，默认 18:00")

    @model_validator(mode="after")
    def validate_range(self) -> TimeWindow:
        if self.close_minute <= self.open_minute:
            raise ValueError(
                f"close_minute ({self.close_minute}) must be > open_minute ({self.open_minute})"
            )
        return self

    @classmethod
    def from_hhmm(cls, open_str: str, close_str: str) -> TimeWindow:
        return cls(open_minute=hhmm_to_minutes(open_str), close_minute=hhmm_to_minutes(close_str))

    def to_hhmm_str(self) -> str:
        return f"{minutes_to_hhmm(self.open_minute)}-{minutes_to_hhmm(self.close_minute)}"


TransportMode = Literal["driving", "transit", "walking"]
PaceMode = Literal["relaxed", "balanced", "intensive"]
POICategory = Literal[
    "scenic", "museum", "food", "shopping", "nature", "nightlife", "hotel", "other"
]
BudgetScope = Literal["total", "per_person"]
PriceSource = Literal["ctrip_reference", "amap_verified", "llm_estimated", "default_heuristic"]
PriceConfidence = Literal["high", "medium", "low"]
WeatherConfidence = Literal["high", "medium", "climate_only"]
ReviseScope = Literal["pois", "hotels", "restaurants", "all"]
TripStatus = Literal["planning", "waiting_hitl", "completed", "failed", "cancelled"]
MealSlot = Literal["lunch", "dinner"]


class TripIntent(BaseModel):
    """由 Intent Router/Parser 产出的全可选中间态意图（支持无目的地的入口 B 与相对日期）。"""

    destination: str | None = Field(default=None, description="目的地城市（入口 B 可为空）")
    days: int | None = Field(default=None, ge=1, le=14, description="游玩天数")
    start_date: str | None = Field(default=None, description="显式出发日期 YYYY-MM-DD")
    date_window_start: str | None = Field(default=None, description="候选出发区间起点 YYYY-MM-DD")
    date_window_end: str | None = Field(default=None, description="候选出发区间终点 YYYY-MM-DD")
    raw_date_expr: str | None = Field(default=None, description="原始相对日期表达，如下周/这周末")
    origin_city: str | None = Field(default=None, description="出发城市（可选）")
    budget_cny: float | None = Field(default=None, gt=0, description="预算金额（人民币）")
    budget_scope: BudgetScope = Field(default="total", description="预算统计口径：总预算或人均")
    traveler_count: int = Field(default=1, ge=1, le=20, description="同行人数")
    travelers: str = Field(default="成人自由行", description="出行人群画像")
    pace: PaceMode = Field(default="balanced", description="行程节奏")
    transport_mode: TransportMode = Field(default="transit", description="主要市内交通方式")
    day_start_minute: int = Field(default=540, ge=360, le=780)
    day_end_minute: int = Field(default=1260, ge=900, le=1440)
    must_visit: list[str] = Field(default_factory=list)
    avoid: list[str] = Field(default_factory=list)
    preferences: list[str] = Field(default_factory=list)
    dietary_restrictions: list[str] = Field(default_factory=list, description="饮食忌口/偏好")
    hotel_name: str | None = Field(default=None, description="用户指定酒店名称")
    return_departure_minute: int | None = Field(
        default=None, ge=360, le=1440, description="最后一天返程发车/起飞分钟数"
    )
    return_hub: str | None = Field(default=None, description="最后一天返程枢纽，如杭州东站")


class TripRequest(BaseModel):
    """经 HITL #1 确认或直接完整解析后冻结生成的执行契约。"""

    destination: str = Field(..., min_length=1, description="已确认国内目的地城市")
    days: int = Field(..., ge=1, le=14, description="游玩天数")
    start_date: str = Field(..., min_length=8, description="已确认出发日期 YYYY-MM-DD")
    origin_city: str | None = Field(default=None, description="出发城市（可选）")
    budget_cny: float | None = Field(default=None, gt=0, description="预算金额（人民币）")
    budget_scope: BudgetScope = Field(default="total", description="total 或 per_person")
    traveler_count: int = Field(default=1, ge=1, le=20, description="同行人数")
    travelers: str = Field(default="成人自由行", description="出行人群画像")
    pace: PaceMode = Field(default="balanced", description="行程节奏")
    transport_mode: TransportMode = Field(default="transit", description="主要市内交通方式")
    day_start_minute: int = Field(
        default=540, ge=360, le=780, description="每日出发时间，默认 09:00"
    )
    day_end_minute: int = Field(
        default=1260, ge=900, le=1440, description="每日结束时间，默认 21:00"
    )
    must_visit: list[str] = Field(default_factory=list, description="必去景点列表")
    avoid: list[str] = Field(default_factory=list, description="避雷/不想去的类型或地点")
    preferences: list[str] = Field(default_factory=list, description="兴趣标签")
    dietary_restrictions: list[str] = Field(default_factory=list, description="饮食忌口/偏好")
    hotel_name: str | None = Field(default=None, description="已订酒店名称或锚点位置")
    return_departure_minute: int | None = Field(default=None, ge=360, le=1440)
    return_hub: str | None = Field(default=None)

    @field_validator("start_date")
    @classmethod
    def validate_iso_start_date(cls, v: str) -> str:
        clean = v.strip()
        dt.date.fromisoformat(clean)
        return clean

    @classmethod
    def from_intent(
        cls,
        intent: TripIntent,
        destination: str | None = None,
        start_date: str | None = None,
        days: int | None = None,
    ) -> TripRequest:
        final_dest = (destination or intent.destination or "").strip()
        final_start = (start_date or intent.start_date or "").strip()
        final_days = days if days is not None else intent.days
        if not final_dest:
            raise ValueError("destination is required to build TripRequest")
        if not final_start:
            raise ValueError("start_date is required to build TripRequest")
        if final_days is None:
            raise ValueError("days is required to build TripRequest")
        return cls(
            destination=final_dest,
            days=final_days,
            start_date=final_start,
            origin_city=intent.origin_city,
            budget_cny=intent.budget_cny,
            budget_scope=intent.budget_scope,
            traveler_count=intent.traveler_count,
            travelers=intent.travelers,
            pace=intent.pace,
            transport_mode=intent.transport_mode,
            day_start_minute=intent.day_start_minute,
            day_end_minute=intent.day_end_minute,
            must_visit=list(intent.must_visit),
            avoid=list(intent.avoid),
            preferences=list(intent.preferences),
            dietary_restrictions=list(intent.dietary_restrictions),
            hotel_name=intent.hotel_name,
            return_departure_minute=intent.return_departure_minute,
            return_hub=intent.return_hub,
        )


class POICandidate(BaseModel):
    """LLM 初步召回的候选 POI（尚未经过地图真值校验）。"""

    name: str
    category: POICategory = "scenic"
    reason: str = ""
    suggested_duration_min: int = Field(default=90, ge=20, le=480)
    estimated_cost_cny: float = Field(default=0.0, ge=0.0)
    priority: int = Field(default=3, ge=1, le=5, description="1-5，5 为必去最高优先级")
    preferred_time_slot: Literal["morning", "noon", "afternoon", "evening", "any"] = "any"
    signature_items: list[str] = Field(
        default_factory=list,
        description="推荐招牌菜品/必吃小吃或核心必体验项目（主要用于餐厅与热门打卡点）",
    )
    social_recommended: bool = Field(
        default=False,
        description="是否来源于小红书/抖音等社媒热门口碑推荐",
    )


class GroundedPOI(BaseModel):
    """经高德 MCP 实体对齐后的真实 POI，彻底消除地理幻觉。"""

    poi_id: str = Field(..., description="高德真实 POI ID 或 Mock 唯一 ID")
    name: str
    city: str
    address: str = ""
    location: GeoPoint
    category: POICategory = "scenic"
    rating: float | None = Field(default=None, ge=0.0, le=5.0)
    open_window: TimeWindow = Field(default_factory=TimeWindow)
    closed_weekdays: list[int] = Field(
        default_factory=list,
        description="闭馆星期列表，0=周一 ... 6=周日（如博物馆常为 [0]）",
    )
    suggested_duration_min: int = Field(default=90, ge=20, le=480)
    estimated_cost_cny: float = Field(default=0.0, ge=0.0)
    price_source: PriceSource = "default_heuristic"
    price_confidence: PriceConfidence = "low"
    priority: int = Field(default=3, ge=1, le=5)
    indoor: bool = Field(default=False, description="是否室内场所，用于雨天重规划")
    source: Literal["amap_mcp", "mock", "search"] = "amap_mcp"
    detail_url: str = Field(default="", description="高德官方详情/检索外链")
    booking_url: str = Field(default="", description="酒店实时查价/预订参考外链（如携程搜索）")
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


class TransitLeg(BaseModel):
    """两个 POI 之间的真实通勤路段。"""

    from_poi_id: str
    to_poi_id: str
    mode: TransportMode
    distance_m: int = Field(..., ge=0)
    duration_min: int = Field(..., ge=0)
    polyline: list[GeoPoint] = Field(default_factory=list, description="可选路线轨迹坐标点")
    source: Literal["amap_mcp", "mock", "haversine_fallback"] = "amap_mcp"


class ScheduledStop(BaseModel):
    """排程后的单站行程节点。"""

    poi: GroundedPOI
    arrival_minute: int = Field(..., ge=0, le=1440)
    departure_minute: int = Field(..., ge=0, le=1440)
    wait_minute: int = Field(default=0, ge=0, description="提前到达等待开门的分钟数")
    transit_from_prev: TransitLeg | None = None
    meal_slot: MealSlot | None = None
    notes: str = ""

    @property
    def time_range_str(self) -> str:
        return f"{minutes_to_hhmm(self.arrival_minute)}-{minutes_to_hhmm(self.departure_minute)}"


class DayPlan(BaseModel):
    """单日完整行程。"""

    day_index: int = Field(..., ge=1)
    date: str | None = None
    weekday: int | None = Field(default=None, ge=0, le=6)
    theme: str = ""
    stops: list[ScheduledStop] = Field(default_factory=list)
    total_transit_min: int = Field(default=0, ge=0)
    total_distance_m: int = Field(default=0, ge=0)
    estimated_cost_cny: float = Field(default=0.0, ge=0.0)


class ConstraintViolation(BaseModel):
    """硬约束校验器检出的冲突项。"""

    code: str
    severity: Literal["error", "warning"] = "error"
    day_index: int | None = None
    poi_name: str | None = None
    message: str


class WeatherDay(BaseModel):
    """单日天气信息，用于选日期与雨天室内替换等约束。"""

    date: str
    day_weather: str
    night_weather: str = ""
    day_temp: str = ""
    night_temp: str = ""
    temp_max_c: float | None = None
    temp_min_c: float | None = None
    precipitation_prob: int = Field(default=0, ge=0, le=100)
    precipitation_mm: float = Field(default=0.0, ge=0.0)
    suitability_score: int = Field(default=80, ge=0, le=100)
    confidence: WeatherConfidence = "high"
    is_rainy: bool = False


class DateWindowOption(BaseModel):
    """气象评分推荐的连续出行日期窗口。"""

    start_date: str
    end_date: str
    score: int = Field(..., ge=0, le=100)
    confidence: WeatherConfidence = "high"
    rainy_days: int = Field(default=0, ge=0)
    reason: str = ""
    weather_days: list[WeatherDay] = Field(default_factory=list)


class DestinationOption(BaseModel):
    """入口 B 目的地推荐项。"""

    city: str
    reason: str
    best_window: DateWindowOption | None = None
    date_windows: list[DateWindowOption] = Field(default_factory=list)
    estimated_budget_cny: float | None = None
    highlights: list[str] = Field(default_factory=list)


class LogisticsAdvice(BaseModel):
    """城际大交通与枢纽接驳建议。"""

    origin_city: str | None = None
    intercity_options: list[dict[str, Any]] = Field(default_factory=list)
    hub_transfer_tips: str = ""
    estimated_intercity_cost_cny: float = Field(default=0.0, ge=0.0)


class UserPreferences(BaseModel):
    """用户跨会话结构化长期偏好画像。"""

    user_id: str
    origin_city: str | None = None
    travelers: str | None = None
    pace: PaceMode | None = None
    budget_cny: float | None = None
    budget_scope: BudgetScope = "total"
    dietary_restrictions: list[str] = Field(default_factory=list)
    preferences: list[str] = Field(default_factory=list)
    avoid: list[str] = Field(default_factory=list)
    transport_mode: TransportMode | None = None


class EditPatch(BaseModel):
    """自然语言局部微调解析出的增量补丁。"""

    target_days: list[int] = Field(default_factory=list)
    add_pois: list[str] = Field(default_factory=list)
    remove_poi_ids: list[str] = Field(default_factory=list)
    replace_hotel: str | None = None
    meal_preference_override: str | None = None
    pace_override: PaceMode | None = None
    indoor_only_days: list[int] = Field(default_factory=list)


class HITL1Payload(BaseModel):
    """HITL #1 确认目的地与出行日期窗口交互卡数据。"""

    destinations: list[DestinationOption] = Field(default_factory=list)
    date_windows: list[DateWindowOption] = Field(default_factory=list)
    suggested_origin_city: str | None = None
    prompt_message: str = ""


class HITL2Payload(BaseModel):
    """HITL #2 确认候选景点、锚定酒店与饮食忌口交互卡数据。"""

    pois: list[GroundedPOI] = Field(default_factory=list)
    hotels: list[GroundedPOI] = Field(default_factory=list)
    default_hotel_id: str | None = None
    dietary_options: list[str] = Field(default_factory=list)
    validation_errors: list[str] = Field(default_factory=list)
    has_rainy_days: bool = False
    selected_poi_ids: list[str] | None = None
    selected_hotel_id: str | None = None
    custom_pois: list[str] = Field(default_factory=list)
    custom_hotel: str | None = None
    selected_dietary: list[str] | None = None


class BaselineMetrics(BaseModel):
    """单条对比基线的评测统计。"""

    baseline_name: str
    total_transit_min: int = 0
    avg_transit_per_stop_min: float = 0.0
    violation_count: int = 0
    grounded_rate: float = 0.0


class ItineraryMetrics(BaseModel):
    """行程量化评测指标。"""

    total_candidates: int = 0
    grounded_count: int = 0
    poi_grounded_rate: float = 0.0
    itinerary_grounded_rate: float = 1.0
    total_transit_min: int = 0
    core_transit_min: int | None = None
    avg_transit_per_stop_min: float = 0.0
    total_distance_km: float = 0.0
    violation_count: int = 0
    baseline_transit_min: int | None = None
    transit_saved_percent: float | None = None
    estimated_hotel_cost_cny: float = 0.0
    estimated_ticket_cost_cny: float = 0.0
    estimated_meal_cost_cny: float = 0.0
    estimated_transit_cost_cny: float = 0.0
    estimated_land_total_cny: float = 0.0
    baselines: list[BaselineMetrics] = Field(default_factory=list)


UnscheduledReason = Literal[
    "capacity_limit",
    "time_window",
    "closed_day",
    "return_buffer",
    "other",
]


class UnscheduledPOI(BaseModel):
    """因节奏容量、时间窗、闭馆日或返程缓冲未能排入正日程的备选景点。"""

    poi: GroundedPOI
    reason: UnscheduledReason = "other"
    reason_detail: str = ""


class PaceVariantOption(BaseModel):
    """同一测距矩阵下生成的节奏双方案对比摘要（从容版 / 均衡版）。"""

    pace: Literal["relaxed", "balanced"]
    label: str
    description: str = ""
    total_stops: int = 0
    avg_stops_per_day: float = 0.0
    avg_end_minute: int = 0
    total_transit_min: int = 0
    unscheduled_count: int = 0
    is_current: bool = False


class TripItinerary(BaseModel):
    """最终输出的完整旅游规划方案。"""

    request: TripRequest
    hotel_anchor: GroundedPOI | None = None
    logistics: LogisticsAdvice | None = None
    days: list[DayPlan] = Field(default_factory=list)
    unscheduled_pois: list[UnscheduledPOI] = Field(default_factory=list)
    weather: list[WeatherDay] = Field(default_factory=list)
    violations: list[ConstraintViolation] = Field(default_factory=list)
    metrics: ItineraryMetrics = Field(default_factory=ItineraryMetrics)
    pace_variants: list[PaceVariantOption] = Field(default_factory=list)
    sources: list[dict[str, str]] = Field(default_factory=list)
    summary_markdown: str = ""


class ConflictOptionAction(BaseModel):
    """硬约束冲突调解中可被确定性执行的修补动作。"""

    kind: Literal[
        "drop_pois",
        "replace_poi",
        "adjust_pace",
        "extend_days",
        "shift_start_date",
        "relax_budget",
        "keep_as_is",
    ]
    remove_poi_ids: list[str] = Field(default_factory=list)
    replace_from_poi_id: str | None = None
    replace_to_poi_name: str | None = None
    new_pace: PaceMode | None = None
    new_days: int | None = Field(default=None, ge=1, le=14)
    new_start_date: str | None = None
    new_budget_cny: float | None = Field(default=None, ge=0.0)


class ConflictResolutionOption(BaseModel):
    """提供给用户点选的单条硬约束妥协/替代方案。"""

    option_id: str
    title: str
    description: str
    impact_summary: str = ""
    recommended: bool = False
    patch: ConflictOptionAction


class ConflictMediationPayload(BaseModel):
    """硬约束冲突调解交互载荷（当自动局部修复耗尽后触发）。"""

    conflict_summary: str
    violations: list[ConstraintViolation] = Field(default_factory=list)
    options: list[ConflictResolutionOption] = Field(default_factory=list)
    prompt_message: str = ""
