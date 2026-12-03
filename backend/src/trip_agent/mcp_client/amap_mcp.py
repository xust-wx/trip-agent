from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from trip_agent.mcp_client.base import MapProvider
from trip_agent.schemas import GeoPoint, TransitLeg, TransportMode, WeatherDay

logger = logging.getLogger(__name__)


def _parse_mcp_result(result: Any) -> Any:
    """将 MCP CallToolResult 统一解析为 Python dict / list。"""
    if getattr(result, "isError", False):
        texts = [getattr(c, "text", str(c)) for c in getattr(result, "content", [])]
        raise RuntimeError(f"AMap MCP tool error: {' '.join(texts)}")

    content = getattr(result, "content", None) or []
    for item in content:
        text = getattr(item, "text", None)
        if not text:
            continue
        text = text.strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"raw_text": text}
    return {}


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _parse_polyline(raw_polyline: str) -> list[GeoPoint]:
    points: list[GeoPoint] = []
    if not raw_polyline:
        return points
    for seg in raw_polyline.split(";"):
        if "," not in seg:
            continue
        try:
            points.append(GeoPoint.from_amap_str(seg))
        except ValueError:
            continue
    return points


class AMapMCPProvider(MapProvider):
    """通过官方 MCP Streamable HTTP 协议对接高德地图 MCP Server。"""

    provider_name = "amap_mcp"

    def __init__(self, endpoint_url: str, max_concurrency: int = 5) -> None:
        if not endpoint_url or "key=" not in endpoint_url or endpoint_url.endswith("key="):
            raise ValueError("AMap MCP endpoint requires a valid AMAP_API_KEY.")
        self.endpoint_url = endpoint_url
        self._semaphore = asyncio.Semaphore(max_concurrency)

    async def _call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        async with (
            self._semaphore,
            streamable_http_client(self.endpoint_url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            result = await session.call_tool(tool_name, arguments=arguments)
            return _parse_mcp_result(result)

    async def list_tools(self) -> list[str]:
        async with (
            self._semaphore,
            streamable_http_client(self.endpoint_url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            resp = await session.list_tools()
            return [tool.name for tool in resp.tools]

    async def search_poi(self, keywords: str, city: str) -> list[dict[str, Any]]:
        data = await self._call_tool(
            "maps_text_search",
            {"keywords": keywords, "city": city, "citylimit": True},
        )
        pois = (data.get("pois") or []) if isinstance(data, dict) else []
        normalized: list[dict[str, Any]] = []
        for item in pois:
            loc = item.get("location")
            if not loc or "," not in str(loc):
                continue
            normalized.append(
                {
                    "poi_id": str(item.get("id") or ""),
                    "name": str(item.get("name") or ""),
                    "address": str(item.get("address") or ""),
                    "city": str(item.get("cityname") or city),
                    "location": str(loc),
                    "type": str(item.get("type") or item.get("typecode") or ""),
                    "raw": item,
                }
            )
        return normalized

    async def search_around(
        self, location: GeoPoint, keywords: str, radius_m: int = 5000
    ) -> list[dict[str, Any]]:
        data = await self._call_tool(
            "maps_around_search",
            {
                "location": location.to_amap_str(),
                "keywords": keywords,
                "radius": str(max(100, min(50000, int(radius_m)))),
            },
        )
        pois = (data.get("pois") or []) if isinstance(data, dict) else []
        normalized: list[dict[str, Any]] = []
        for item in pois:
            loc = item.get("location")
            if not loc or "," not in str(loc):
                continue
            normalized.append(
                {
                    "poi_id": str(item.get("id") or ""),
                    "name": str(item.get("name") or ""),
                    "address": str(item.get("address") or ""),
                    "city": str(item.get("cityname") or ""),
                    "location": str(loc),
                    "type": str(item.get("type") or item.get("typecode") or ""),
                    "raw": item,
                }
            )
        return normalized

    async def geocode_city(self, city: str) -> GeoPoint | None:
        data = await self._call_tool("maps_geo", {"address": city, "city": city})
        results = (
            (data.get("results") or data.get("geocodes") or [])
            if isinstance(data, dict)
            else []
        )
        for item in results:
            loc = item.get("location") if isinstance(item, dict) else None
            if loc and "," in str(loc):
                return GeoPoint.from_amap_str(str(loc))
        return None

    async def get_poi_detail(self, poi_id: str) -> dict[str, Any] | None:
        if not poi_id:
            return None
        data = await self._call_tool("maps_search_detail", {"id": poi_id})
        if not isinstance(data, dict) or not data:
            return None
        return data

    async def get_weather(self, city: str) -> list[WeatherDay]:
        data = await self._call_tool("maps_weather", {"city": city})
        forecasts = []
        if isinstance(data, dict):
            forecasts = data.get("forecasts") or data.get("casts") or []
            if forecasts and isinstance(forecasts[0], dict) and "casts" in forecasts[0]:
                forecasts = forecasts[0]["casts"]
        days: list[WeatherDay] = []
        for item in forecasts:
            if not isinstance(item, dict):
                continue
            day_w = str(item.get("dayweather") or "")
            night_w = str(item.get("nightweather") or "")
            days.append(
                WeatherDay(
                    date=str(item.get("date") or ""),
                    day_weather=day_w,
                    night_weather=night_w,
                    day_temp=str(item.get("daytemp") or ""),
                    night_temp=str(item.get("nighttemp") or ""),
                    is_rainy=("雨" in day_w or "雪" in day_w),
                )
            )
        return days

    async def get_route(
        self,
        origin: GeoPoint,
        destination: GeoPoint,
        mode: TransportMode,
        city: str = "",
    ) -> TransitLeg:
        origin_s = origin.to_amap_str()
        dest_s = destination.to_amap_str()

        if mode == "driving":
            data = await self._call_tool(
                "maps_direction_driving",
                {"origin": origin_s, "destination": dest_s},
            )
            paths = data.get("paths") or data.get("route", {}).get("paths") or []
            path = paths[0] if paths else {}
            distance_m = _safe_int(path.get("distance"), 0)
            duration_s = _safe_int(path.get("duration"), 0)
            polyline = self._extract_steps_polyline(path.get("steps", []))
        elif mode == "walking":
            data = await self._call_tool(
                "maps_direction_walking",
                {"origin": origin_s, "destination": dest_s},
            )
            paths = data.get("paths") or data.get("route", {}).get("paths") or []
            path = paths[0] if paths else {}
            distance_m = _safe_int(path.get("distance"), 0)
            duration_s = _safe_int(path.get("duration"), 0)
            polyline = self._extract_steps_polyline(path.get("steps", []))
        else:
            args = {"origin": origin_s, "destination": dest_s}
            if city:
                args["city"] = city
                args["cityd"] = city
            data = await self._call_tool("maps_direction_transit_integrated", args)
            transits = data.get("transits") or data.get("route", {}).get("transits") or []
            transit = transits[0] if transits else {}
            distance_m = _safe_int(
                transit.get("distance") or data.get("route", {}).get("distance"), 0
            )
            duration_s = _safe_int(transit.get("duration"), 0)
            polyline = []

        return TransitLeg(
            from_poi_id=origin_s,
            to_poi_id=dest_s,
            mode=mode,
            distance_m=distance_m,
            duration_min=max(1, round(duration_s / 60)) if duration_s > 0 else 1,
            polyline=polyline,
            source="amap_mcp",
        )

    async def get_distances(
        self,
        origins: list[GeoPoint],
        destination: GeoPoint,
        mode: TransportMode,
    ) -> list[tuple[int, int]]:
        # 高德 maps_distance type: 1=驾车, 0=直线, 3=步行；公交模式下用驾车*1.35做粗矩阵或单点路线精算
        amap_type = "3" if mode == "walking" else "1"
        origins_str = "|".join(p.to_amap_str() for p in origins)
        data = await self._call_tool(
            "maps_distance",
            {
                "origins": origins_str,
                "destination": destination.to_amap_str(),
                "type": amap_type,
            },
        )
        results = data.get("results", []) if isinstance(data, dict) else []
        out: list[tuple[int, int]] = []
        for idx, origin in enumerate(origins):
            if idx < len(results):
                dist_m = _safe_int(results[idx].get("distance"), 0)
                dur_s = _safe_int(results[idx].get("duration"), 0)
                dur_min = max(1, round(dur_s / 60)) if dur_s > 0 else 1
                if mode == "transit":
                    dur_min = max(5, round(dur_min * 1.35) + 6)
                out.append((dist_m, dur_min))
            else:
                km = origin.haversine_km(destination)
                out.append((int(km * 1250), max(5, round(km * 3.5))))
        return out

    @staticmethod
    def _extract_steps_polyline(steps: list[dict[str, Any]]) -> list[GeoPoint]:
        pts: list[GeoPoint] = []
        for step in steps:
            if isinstance(step, dict) and step.get("polyline"):
                pts.extend(_parse_polyline(str(step["polyline"])))
        return pts
