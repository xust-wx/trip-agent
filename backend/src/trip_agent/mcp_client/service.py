from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from trip_agent.core.cache import SQLiteCache
from trip_agent.core.config import Settings, get_settings
from trip_agent.mcp_client.amap_mcp import AMapMCPProvider
from trip_agent.mcp_client.base import MapProvider
from trip_agent.mcp_client.mock_provider import MockMapProvider
from trip_agent.schemas import (
    GeoPoint,
    GroundedPOI,
    POICandidate,
    POICategory,
    TimeWindow,
    TransitLeg,
    TransportMode,
    WeatherDay,
)

logger = logging.getLogger(__name__)

_TIME_RANGE_RE = re.compile(r"(\d{1,2}:\d{2})\s*[-~至]\s*(\d{1,2}:\d{2})")


def parse_open_window(raw_time: str | None, category: POICategory = "scenic") -> TimeWindow:
    """从高德详情字符串中解析开放时间窗；无法解析时给出按品类的合理默认值。"""
    if raw_time:
        if "24小时" in raw_time or "全天" in raw_time:
            return TimeWindow(open_minute=0, close_minute=1439)
        match = _TIME_RANGE_RE.search(raw_time)
        if match:
            try:
                return TimeWindow.from_hhmm(match.group(1), match.group(2))
            except ValueError:
                pass
    defaults: dict[POICategory, tuple[str, str]] = {
        "museum": ("09:00", "17:00"),
        "food": ("10:30", "21:30"),
        "shopping": ("10:00", "22:00"),
        "nightlife": ("18:00", "23:30"),
        "scenic": ("08:30", "18:00"),
        "nature": ("07:30", "18:00"),
        "hotel": ("00:00", "23:59"),
        "other": ("09:00", "21:00"),
    }
    open_s, close_s = defaults.get(category, ("09:00", "18:00"))
    return TimeWindow.from_hhmm(open_s, close_s)


def infer_category(type_str: str, fallback: POICategory = "scenic") -> POICategory:
    t = type_str or ""
    if "博物馆" in t or "美术馆" in t or "科技馆" in t:
        return "museum"
    if "餐饮" in t or "餐厅" in t or "小吃" in t:
        return "food"
    if "购物" in t or "商业" in t or "商圈" in t:
        return "shopping"
    if "公园" in t or "湿地" in t or "湖" in t or "山" in t:
        return "nature"
    if "酒吧" in t or "夜市" in t:
        return "nightlife"
    if "酒店" in t or "宾馆" in t:
        return "hotel"
    return fallback


class MapService:
    """统一地图服务门面：封装 MCP/Mock 切换、SQLite 持久化缓存、实体对齐与耗时矩阵构建。"""

    def __init__(
        self,
        settings: Settings | None = None,
        provider: MapProvider | None = None,
        cache: SQLiteCache | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        if provider is not None:
            self.provider = provider
        elif self.settings.effective_amap_mode == "mcp":
            self.provider = AMapMCPProvider(
                endpoint_url=self.settings.amap_mcp_endpoint,
                max_concurrency=self.settings.amap_max_concurrency,
            )
        else:
            self.provider = MockMapProvider()

        self.cache = cache or SQLiteCache(
            db_path=self.settings.resolved_cache_db_path,
            default_ttl=self.settings.cache_ttl_seconds,
        )

    @property
    def mode(self) -> str:
        return self.provider.provider_name

    async def list_tools(self) -> list[str]:
        return await self.provider.list_tools()

    async def search_poi(self, keywords: str, city: str) -> list[dict[str, Any]]:
        payload = {"provider": self.mode, "keywords": keywords.strip(), "city": city.strip()}
        cached = await self.cache.get("poi_search", payload)
        if cached is not None:
            return cached
        res = await self.provider.search_poi(keywords=keywords, city=city)
        await self.cache.set("poi_search", payload, res)
        return res

    async def get_poi_detail(self, poi_id: str) -> dict[str, Any] | None:
        payload = {"provider": self.mode, "poi_id": poi_id}
        cached = await self.cache.get("poi_detail", payload)
        if cached is not None:
            return cached
        res = await self.provider.get_poi_detail(poi_id=poi_id)
        if res is not None:
            await self.cache.set("poi_detail", payload, res)
        return res

    async def get_weather(self, city: str) -> list[WeatherDay]:
        payload = {"provider": self.mode, "city": city.strip()}
        cached = await self.cache.get("weather", payload)
        if cached is not None:
            return [WeatherDay.model_validate(item) for item in cached]
        res = await self.provider.get_weather(city=city)
        # 天气缓存 TTL 缩短为 3 小时
        await self.cache.set("weather", payload, [w.model_dump() for w in res], ttl=10800)
        return res

    async def get_route(
        self,
        origin: GeoPoint,
        destination: GeoPoint,
        mode: TransportMode,
        city: str = "",
    ) -> TransitLeg:
        payload = {
            "provider": self.mode,
            "origin": origin.to_amap_str(),
            "destination": destination.to_amap_str(),
            "mode": mode,
            "city": city.strip(),
        }
        cached = await self.cache.get("route", payload)
        if cached is not None:
            return TransitLeg.model_validate(cached)
        leg = await self.provider.get_route(
            origin=origin, destination=destination, mode=mode, city=city
        )
        await self.cache.set("route", payload, leg.model_dump())
        return leg

    async def ground_candidate(self, candidate: POICandidate, city: str) -> GroundedPOI | None:
        """将单个 LLM 候选 POI 与地图真值库对齐；查无此地返回 None（过滤幻觉）。"""
        hits = await self.search_poi(keywords=candidate.name, city=city)
        if not hits:
            logger.info("POI grounding miss (filtered hallucination): %s in %s", candidate.name, city)
            return None

        best = hits[0]
        poi_id = str(best.get("poi_id") or "")
        detail = await self.get_poi_detail(poi_id) if poi_id else None
        merged = {**best, **(detail or {})}

        loc_str = str(merged.get("location") or best.get("location") or "")
        if "," not in loc_str:
            return None
        location = GeoPoint.from_amap_str(loc_str)

        type_str = str(merged.get("type") or "")
        category = infer_category(type_str, fallback=candidate.category)
        open_raw = (
            merged.get("open_time")
            or merged.get("opentime2")
            or merged.get("business", {}).get("opentime_today")
            or merged.get("biz_ext", {}).get("open_time")
        )
        open_window = parse_open_window(str(open_raw) if open_raw else None, category=category)

        closed_weekdays = merged.get("closed_weekdays")
        if not isinstance(closed_weekdays, list):
            # 国内绝大多数博物馆周一闭馆，作为兜底启发式规则
            closed_weekdays = [0] if category == "museum" else []

        rating_val = merged.get("rating") or merged.get("biz_ext", {}).get("rating")
        try:
            rating = float(rating_val) if rating_val not in (None, "", []) else None
        except (TypeError, ValueError):
            rating = None

        indoor = bool(merged.get("indoor", category in ("museum", "food", "shopping")))

        return GroundedPOI(
            poi_id=poi_id or f"{self.mode}_{merged.get('name', candidate.name)}",
            name=str(merged.get("name") or candidate.name),
            city=str(merged.get("city") or city),
            address=str(merged.get("address") or ""),
            location=location,
            category=category,
            rating=rating,
            open_window=open_window,
            closed_weekdays=closed_weekdays,
            suggested_duration_min=candidate.suggested_duration_min,
            estimated_cost_cny=candidate.estimated_cost_cny,
            priority=candidate.priority,
            indoor=indoor,
            source="amap_mcp" if self.mode == "mcp" else "mock",
            raw_metadata=merged,
        )

    async def ground_candidates(
        self, candidates: list[POICandidate], city: str
    ) -> list[GroundedPOI]:
        """并发批量校验候选 POI，自动去重并保留最高优先级条目。"""
        results = await asyncio.gather(
            *(self.ground_candidate(c, city) for c in candidates),
            return_exceptions=True,
        )
        dedup: dict[str, GroundedPOI] = {}
        for item in results:
            if isinstance(item, Exception):
                logger.warning("POI grounding error: %s", item)
                continue
            if item is None:
                continue
            existing = dedup.get(item.poi_id)
            if existing is None or item.priority > existing.priority:
                dedup[item.poi_id] = item
        return list(dedup.values())

    async def build_travel_matrix(
        self,
        pois: list[GroundedPOI],
        mode: TransportMode,
    ) -> tuple[list[list[int]], list[list[int]]]:
        """
        构建 N x N 真实通行矩阵：(distance_matrix_m, duration_matrix_min)。
        按目标点列并发调用批量测距接口，将 N^2 次网络请求压缩为 N 次，并走本地缓存。
        """
        n = len(pois)
        dist_matrix = [[0] * n for _ in range(n)]
        dur_matrix = [[0] * n for _ in range(n)]
        if n <= 1:
            return dist_matrix, dur_matrix

        origins = [p.location for p in pois]

        async def _fetch_col(dest_idx: int) -> tuple[int, list[tuple[int, int]]]:
            dest = pois[dest_idx].location
            payload = {
                "provider": self.mode,
                "origins": [o.to_amap_str() for o in origins],
                "destination": dest.to_amap_str(),
                "mode": mode,
            }
            cached = await self.cache.get("distance_col", payload)
            if cached is not None:
                return dest_idx, [(int(d), int(t)) for d, t in cached]
            pairs = await self.provider.get_distances(origins=origins, destination=dest, mode=mode)
            await self.cache.set("distance_col", payload, [[d, t] for d, t in pairs])
            return dest_idx, pairs

        cols = await asyncio.gather(*(_fetch_col(j) for j in range(n)))
        for j, pairs in cols:
            for i, (dist_m, dur_min) in enumerate(pairs):
                if i == j:
                    dist_matrix[i][j] = 0
                    dur_matrix[i][j] = 0
                else:
                    dist_matrix[i][j] = dist_m
                    dur_matrix[i][j] = dur_min
        return dist_matrix, dur_matrix
