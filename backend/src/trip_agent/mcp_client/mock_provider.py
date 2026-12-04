from __future__ import annotations

import datetime as dt
from typing import Any

from trip_agent.mcp_client.base import MapProvider
from trip_agent.mcp_client.mock_data import CITY_CENTERS, MOCK_POIS
from trip_agent.schemas import GeoPoint, TransitLeg, TransportMode, WeatherDay
from trip_agent.tools.date_parser import shanghai_today

_CATEGORY_SYNONYMS: dict[str, tuple[str, ...]] = {
    "酒店": ("住宿", "宾馆酒店", "酒店"),
    "住宿": ("住宿", "宾馆酒店", "酒店"),
    "餐厅": ("餐饮服务", "中餐厅", "小吃", "火锅"),
    "美食": ("餐饮服务", "中餐厅", "小吃", "火锅"),
    "景点": ("风景名胜", "博物馆", "美术馆", "公园", "历史街区", "古迹", "植物园", "海滩", "海岛"),
    "交通枢纽": ("交通设施", "火车站", "飞机场"),
    "火车站": ("火车站", "交通设施"),
    "高铁站": ("火车站", "交通设施"),
    "机场": ("飞机场", "交通设施"),
}


def _normalize_city(city: str) -> str:
    return city.strip().removesuffix("市").removesuffix("特别行政区")


def _estimate_leg(
    origin: GeoPoint, destination: GeoPoint, mode: TransportMode
) -> tuple[int, int]:
    """根据球面距离与城市路网迂回系数估算真实通勤距离(m)与时长(min)。"""
    straight_km = origin.haversine_km(destination)
    road_km = straight_km * 1.28
    distance_m = round(road_km * 1000)
    if distance_m < 50:
        return 0, 0
    if mode == "walking":
        minutes = max(2, round((road_km / 4.5) * 60))
    elif mode == "driving":
        minutes = max(5, round((road_km / 24.0) * 60) + 4)
    else:
        minutes = max(8, round((road_km / 18.0) * 60) + 10)
    return distance_m, minutes


class MockMapProvider(MapProvider):
    """离线高保真国内 6 城 Mock 地图提供者（零 Key 即可完整运行与单测）。"""

    provider_name = "mock"

    def __init__(self) -> None:
        self._id_index: dict[str, dict[str, Any]] = {}
        for pois in MOCK_POIS.values():
            for p in pois:
                self._id_index[p["poi_id"]] = p

    def supported_cities(self) -> list[str]:
        return list(MOCK_POIS.keys())

    async def list_tools(self) -> list[str]:
        return [
            "maps_text_search",
            "maps_around_search",
            "maps_geo",
            "maps_search_detail",
            "maps_weather",
            "maps_direction_driving",
            "maps_direction_walking",
            "maps_direction_transit_integrated",
            "maps_distance",
        ]

    @staticmethod
    def _match_score(kw: str, item: dict[str, Any]) -> int:
        name_l = str(item["name"]).lower()
        type_l = str(item["type"]).lower()
        city_l = str(item.get("city") or "").lower()
        if kw == name_l:
            return 100
        if kw in name_l or name_l in kw:
            return 80
        if kw in type_l:
            return 60
        for trigger, synonyms in _CATEGORY_SYNONYMS.items():
            if trigger in kw and any(syn in type_l for syn in synonyms):
                return 55
        # 剔除城市名与通用停用字后再计算核心实体字重叠，防止幻觉词因同带城市名误命中
        stop_chars = set(city_l) | set("市省区县店馆园景酒公")
        kw_core = set(kw) - stop_chars
        name_core = set(name_l) - stop_chars
        overlap = len(kw_core & name_core)
        return overlap * 10 if overlap >= 2 else 0

    async def search_poi(self, keywords: str, city: str) -> list[dict[str, Any]]:
        city_key = _normalize_city(city)
        pool = MOCK_POIS.get(city_key, [])
        kw = keywords.strip().lower()
        if not kw:
            return pool[:10]

        scored: list[tuple[int, float, dict[str, Any]]] = []
        for item in pool:
            sc = self._match_score(kw, item)
            if sc > 0:
                scored.append((sc, float(item.get("rating") or 0.0), item))
        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
        return [item for _, _, item in scored[:12]]

    async def search_around(
        self, location: GeoPoint, keywords: str, radius_m: int = 5000
    ) -> list[dict[str, Any]]:
        kw = keywords.strip().lower()
        radius_km = max(0.1, radius_m / 1000.0)
        hits: list[tuple[float, dict[str, Any]]] = []
        for item in self._id_index.values():
            pt = GeoPoint.from_amap_str(item["location"])
            dist_km = location.haversine_km(pt)
            if dist_km > radius_km:
                continue
            if kw and self._match_score(kw, item) == 0:
                continue
            hits.append((dist_km, item))
        hits.sort(key=lambda pair: pair[0])
        return [item for _, item in hits[:10]]

    async def geocode_city(self, city: str) -> GeoPoint | None:
        city_key = _normalize_city(city)
        coord = CITY_CENTERS.get(city_key)
        return GeoPoint.from_amap_str(coord) if coord else None

    async def get_poi_detail(self, poi_id: str) -> dict[str, Any] | None:
        return self._id_index.get(poi_id)

    async def get_weather(self, city: str) -> list[WeatherDay]:
        today = shanghai_today()
        samples = [
            ("晴", "晴", "22", "11", False),
            ("多云", "阴", "20", "12", False),
            ("小雨", "多云", "17", "10", True),
            ("晴", "多云", "23", "13", False),
        ]
        result: list[WeatherDay] = []
        for idx, (dw, nw, dt_t, nt_t, rainy) in enumerate(samples):
            day_str = (today + dt.timedelta(days=idx)).isoformat()
            result.append(
                WeatherDay(
                    date=day_str,
                    day_weather=dw,
                    night_weather=nw,
                    day_temp=dt_t,
                    night_temp=nt_t,
                    temp_max_c=float(dt_t),
                    temp_min_c=float(nt_t),
                    is_rainy=rainy,
                )
            )
        return result

    async def get_route(
        self,
        origin: GeoPoint,
        destination: GeoPoint,
        mode: TransportMode,
        city: str = "",
    ) -> TransitLeg:
        distance_m, duration_min = _estimate_leg(origin, destination, mode)
        return TransitLeg(
            from_poi_id=origin.to_amap_str(),
            to_poi_id=destination.to_amap_str(),
            mode=mode,
            distance_m=distance_m,
            duration_min=duration_min,
            polyline=[origin, destination],
            source="mock",
        )

    async def get_distances(
        self,
        origins: list[GeoPoint],
        destination: GeoPoint,
        mode: TransportMode,
    ) -> list[tuple[int, int]]:
        return [_estimate_leg(orig, destination, mode) for orig in origins]
