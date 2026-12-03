from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


def hhmm_to_minutes(hhmm: str) -> int:
    """将 '09:30' 转为当天分钟数 570。"""
    parts = hhmm.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid HH:MM format: {hhmm}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 24 and 0 <= minute < 60):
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
POICategory = Literal["scenic", "museum", "food", "shopping", "nature", "nightlife", "hotel", "other"]


class TripRequest(BaseModel):
    """用户结构化旅游需求（可由表单直传或由 Intent Parser 从自然语言解析）。"""

    destination: str = Field(..., min_length=1, description="目的地城市，如 北京 / 杭州")
    days: int = Field(..., ge=1, le=14, description="游玩天数")
    start_date: str | None = Field(default=None, description="出发日期 YYYY-MM-DD")
    budget_cny: float | None = Field(default=None, gt=0, description="人均或总预算（人民币）")
    travelers: str = Field(default="成人自由行", description="出行人群画像，如 亲子/带老人/情侣")
    pace: PaceMode = Field(default="balanced", description="行程节奏")
    transport_mode: TransportMode = Field(default="transit", description="主要市内交通方式")
    day_start_minute: int = Field(default=540, ge=360, le=780, description="每日出发时间，默认 09:00")
    day_end_minute: int = Field(default=1260, ge=900, le=1440, description="每日结束时间，默认 21:00")
    must_visit: list[str] = Field(default_factory=list, description="必去景点列表")
    avoid: list[str] = Field(default_factory=list, description="避雷/不想去的类型或地点")
    preferences: list[str] = Field(default_factory=list, description="兴趣标签，如 历史/美食/摄影")
    hotel_name: str | None = Field(default=None, description="已订酒店名称或锚点位置")


class POICandidate(BaseModel):
    """LLM 初步召回的候选 POI（尚未经过地图真值校验）。"""

    name: str
    category: POICategory = "scenic"
    reason: str = ""
    suggested_duration_min: int = Field(default=90, ge=20, le=480)
    estimated_cost_cny: float = Field(default=0.0, ge=0.0)
    priority: int = Field(default=3, ge=1, le=5, description="1-5，5 为必去最高优先级")
    preferred_time_slot: Literal["morning", "noon", "afternoon", "evening", "any"] = "any"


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
    priority: int = Field(default=3, ge=1, le=5)
    indoor: bool = Field(default=False, description="是否室内场所，用于雨天重规划")
    source: Literal["amap_mcp", "mock"] = "amap_mcp"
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
    """单日天气信息，用于雨天室内替换等约束。"""

    date: str
    day_weather: str
    night_weather: str = ""
    day_temp: str = ""
    night_temp: str = ""
    is_rainy: bool = False


class ItineraryMetrics(BaseModel):
    """行程量化评测指标（可用于前端对比展示和简历数据）。"""

    total_candidates: int = 0
    grounded_count: int = 0
    poi_grounded_rate: float = 0.0
    total_transit_min: int = 0
    total_distance_km: float = 0.0
    violation_count: int = 0
    baseline_transit_min: int | None = None
    transit_saved_percent: float | None = None


class TripItinerary(BaseModel):
    """最终输出的完整旅游规划方案。"""

    request: TripRequest
    days: list[DayPlan] = Field(default_factory=list)
    weather: list[WeatherDay] = Field(default_factory=list)
    violations: list[ConstraintViolation] = Field(default_factory=list)
    metrics: ItineraryMetrics = Field(default_factory=ItineraryMetrics)
    summary_markdown: str = ""
