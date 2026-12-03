from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from trip_agent.schemas import GeoPoint, TransitLeg, TransportMode, WeatherDay


class MapProvider(ABC):
    """地图数据提供者抽象接口（屏蔽高德 MCP 与离线 Mock 实现差异）。"""

    provider_name: str = "base"

    @abstractmethod
    async def list_tools(self) -> list[str]:
        """返回当前可用工具列表（用于健康检查与可观测性）。"""

    @abstractmethod
    async def search_poi(self, keywords: str, city: str) -> list[dict[str, Any]]:
        """关键词搜索 POI，返回标准化字典列表。"""

    @abstractmethod
    async def search_around(
        self, location: GeoPoint, keywords: str, radius_m: int = 5000
    ) -> list[dict[str, Any]]:
        """按中心坐标与半径(m)周边搜索 POI。"""

    @abstractmethod
    async def geocode_city(self, city: str) -> GeoPoint | None:
        """获取城市中心地理坐标（供多日气象查询与地图初始视野使用）。"""

    def supported_cities(self) -> list[str] | None:
        """返回支持的城市列表；返回 None 表示支持全国所有高德覆盖城市。"""
        return None

    @abstractmethod
    async def get_poi_detail(self, poi_id: str) -> dict[str, Any] | None:
        """按 POI ID 查询详情（含营业时间、评分等）。"""

    @abstractmethod
    async def get_weather(self, city: str) -> list[WeatherDay]:
        """查询城市未来几天天气预报。"""

    @abstractmethod
    async def get_route(
        self,
        origin: GeoPoint,
        destination: GeoPoint,
        mode: TransportMode,
        city: str = "",
    ) -> TransitLeg:
        """规划两点间真实通勤路线与耗时。"""

    @abstractmethod
    async def get_distances(
        self,
        origins: list[GeoPoint],
        destination: GeoPoint,
        mode: TransportMode,
    ) -> list[tuple[int, int]]:
        """批量测距：返回每个 origin 到 destination 的 (distance_m, duration_min)。"""
