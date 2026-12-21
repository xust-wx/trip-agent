from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any, Self

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from trip_agent.mcp_client.base import MapProvider
from trip_agent.mcp_client.mock_provider import _estimate_leg
from trip_agent.schemas import GeoPoint, TransitLeg, TransportMode, WeatherDay

logger = logging.getLogger(__name__)

_AMAP_TEXT_ERROR_CODES = (
    "INVALID_USER_KEY",
    "CUQPS_HAS_EXCEEDED_THE_LIMIT",
    "DAILY_QUERY_OVER_LIMIT",
    "INSUFFICIENT_PRIVILEGES",
)

TransportFactory = Callable[[str], AbstractAsyncContextManager[tuple[Any, Any]]]


class AMapAPIError(RuntimeError):
    """高德开放平台返回的业务错误（如限流、配额耗尽、Key 失效）。"""


def _parse_mcp_result(result: Any) -> Any:
    """将 MCP CallToolResult 统一解析为 Python dict / list，并校验高德业务状态码。"""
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
            data = json.loads(text)
        except json.JSONDecodeError:
            if any(code in text for code in _AMAP_TEXT_ERROR_CODES):
                raise AMapAPIError(f"AMap API error: {text}")
            return {"raw_text": text}

        if isinstance(data, dict):
            status = data.get("status")
            infocode = data.get("infocode")
            info = data.get("info") or data.get("errmsg") or ""
            if (status is not None and str(status) == "0") or (
                infocode is not None and str(infocode).strip() not in ("", "10000")
            ):
                raise AMapAPIError(
                    f"AMap API error: status={status}, infocode={infocode}, info={info}"
                )
        return data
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


@dataclass
class _SessionRequest:
    op: str  # "call_tool" | "list_tools"
    tool_name: str
    arguments: dict[str, Any]
    future: asyncio.Future[Any]


class AMapMCPProvider(MapProvider):
    """通过官方 MCP Streamable HTTP 协议对接高德地图 MCP Server（支持长连接会话复用）。"""

    provider_name = "amap_mcp"

    def __init__(
        self,
        endpoint_url: str,
        max_concurrency: int = 5,
        call_timeout_seconds: float = 15.0,
        transport_factory: TransportFactory | None = None,
        session_cls: type[Any] = ClientSession,
    ) -> None:
        if not endpoint_url or "key=" not in endpoint_url or endpoint_url.endswith("key="):
            raise ValueError("AMap MCP endpoint requires a valid AMAP_API_KEY.")
        self.endpoint_url = endpoint_url
        self._max_concurrency = max_concurrency
        self._call_timeout_seconds = max(0.5, float(call_timeout_seconds))
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._transport_factory: TransportFactory = transport_factory or streamable_http_client
        self._session_cls = session_cls
        self._session_lock = asyncio.Lock()
        self._session_generation: int = 0
        self._queue: asyncio.Queue[_SessionRequest | None] | None = None
        self._owner_task: asyncio.Task[None] | None = None
        self._ready_event: asyncio.Event | None = None
        self._startup_error: BaseException | None = None

    async def __aenter__(self) -> Self:
        await self._ensure_session()
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()

    async def _ensure_session(self) -> tuple[asyncio.Queue[_SessionRequest | None], int]:
        async with self._session_lock:
            if (
                self._owner_task is not None
                and not self._owner_task.done()
                and self._queue is not None
            ):
                return self._queue, self._session_generation

            self._session_generation += 1
            gen = self._session_generation
            self._queue = asyncio.Queue()
            self._ready_event = asyncio.Event()
            self._startup_error = None
            self._owner_task = asyncio.create_task(
                self._run_session_owner(self._queue, self._ready_event)
            )
            await self._ready_event.wait()
            if self._startup_error is not None:
                err = self._startup_error
                task = self._owner_task
                queue = self._queue
                self._owner_task = None
                self._queue = None
                if queue is not None:
                    await queue.put(None)
                if task is not None:
                    try:
                        await task
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("MCP session startup cleanup error: %s", exc)
                raise err
            return self._queue, gen

    async def _run_session_owner(
        self,
        queue: asyncio.Queue[_SessionRequest | None],
        ready_event: asyncio.Event,
    ) -> None:
        """在单一专用 Task 内维持长连接会话，防止 anyio 跨 Task 取消域冲突。"""
        in_flight: set[asyncio.Task[None]] = set()
        try:
            async with (
                self._transport_factory(self.endpoint_url) as (
                    read_stream,
                    write_stream,
                ),
                self._session_cls(read_stream, write_stream) as session,
            ):
                await session.initialize()
                ready_event.set()

                async def _dispatch(req: _SessionRequest) -> None:
                    try:
                        async with self._semaphore:
                            if req.op == "list_tools":
                                resp = await asyncio.wait_for(
                                    session.list_tools(),
                                    timeout=self._call_timeout_seconds,
                                )
                                res: Any = [tool.name for tool in resp.tools]
                            else:
                                raw_res = await asyncio.wait_for(
                                    session.call_tool(req.tool_name, arguments=req.arguments),
                                    timeout=self._call_timeout_seconds,
                                )
                                res = _parse_mcp_result(raw_res)
                        if not req.future.done():
                            req.future.set_result(res)
                    except Exception as exc:  # noqa: BLE001
                        if not req.future.done():
                            req.future.set_exception(exc)

                while True:
                    req = await queue.get()
                    if req is None:
                        break
                    task = asyncio.create_task(_dispatch(req))
                    in_flight.add(task)
                    task.add_done_callback(in_flight.discard)

                if in_flight:
                    await asyncio.gather(*in_flight, return_exceptions=True)
        except Exception as exc:  # noqa: BLE001
            self._startup_error = exc
            ready_event.set()
            while not queue.empty():
                pending = queue.get_nowait()
                if pending is not None and not pending.future.done():
                    pending.future.set_exception(exc)
        finally:
            if in_flight:
                for t in list(in_flight):
                    t.cancel()
                await asyncio.gather(*in_flight, return_exceptions=True)

    async def aclose(self, *, expected_generation: int | None = None) -> None:
        async with self._session_lock:
            if expected_generation is not None and expected_generation != self._session_generation:
                return
            task = self._owner_task
            queue = self._queue
            self._owner_task = None
            self._queue = None
            if queue is not None:
                await queue.put(None)
        if task is not None:
            try:
                await task
            except Exception as exc:  # noqa: BLE001
                logger.debug("MCP session owner closed with error: %s", exc)

    async def _execute_via_session(self, op: str, tool_name: str, arguments: dict[str, Any]) -> Any:
        for attempt in range(2):
            queue, generation = await self._ensure_session()
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[Any] = loop.create_future()
            await queue.put(
                _SessionRequest(op=op, tool_name=tool_name, arguments=arguments, future=fut)
            )
            try:
                return await asyncio.wait_for(fut, timeout=self._call_timeout_seconds + 2.0)
            except AMapAPIError:
                raise
            except Exception:
                await self.aclose(expected_generation=generation)
                if attempt == 1:
                    raise
        raise RuntimeError("Unreachable MCP execution state")

    async def _call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        return await self._execute_via_session("call_tool", tool_name, arguments)

    async def list_tools(self) -> list[str]:
        return await self._execute_via_session("list_tools", "", {})

    @staticmethod
    def _normalize_search_items(
        pois: list[dict[str, Any]],
        fallback_city: str = "",
    ) -> list[dict[str, Any]]:
        normalized: list[dict[str, Any]] = []
        for item in pois:
            if not isinstance(item, dict):
                continue
            poi_id = str(item.get("id") or "").strip()
            loc_raw = str(item.get("location") or "").strip()
            loc = loc_raw if "," in loc_raw else ""
            # 高德 MCP 列表搜索现已不返回 location，只要有 poi_id 就保留并在详情阶段补齐坐标
            if not poi_id and not loc:
                continue
            normalized.append(
                {
                    "poi_id": poi_id,
                    "name": str(item.get("name") or ""),
                    "address": str(item.get("address") or ""),
                    "city": str(item.get("cityname") or fallback_city),
                    "location": loc,
                    "type": str(item.get("type") or item.get("typecode") or ""),
                    "raw": item,
                }
            )
        return normalized

    async def search_poi(self, keywords: str, city: str) -> list[dict[str, Any]]:
        data = await self._call_tool(
            "maps_text_search",
            {"keywords": keywords, "city": city, "citylimit": True},
        )
        pois = (data.get("pois") or []) if isinstance(data, dict) else []
        return self._normalize_search_items(pois, fallback_city=city)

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
        return self._normalize_search_items(pois)

    async def geocode_city(self, city: str) -> GeoPoint | None:
        data = await self._call_tool("maps_geo", {"address": city, "city": city})
        results = (
            (data.get("results") or data.get("geocodes") or []) if isinstance(data, dict) else []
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
                transit.get("distance")
                or data.get("distance")
                or data.get("route", {}).get("distance"),
                0,
            )
            if distance_m <= 0:
                seg_dist = 0
                for seg in transit.get("segments") or []:
                    if not isinstance(seg, dict):
                        continue
                    walking = seg.get("walking")
                    if isinstance(walking, dict):
                        seg_dist += _safe_int(walking.get("distance"), 0)
                    bus = seg.get("bus")
                    if isinstance(bus, dict):
                        buslines = bus.get("buslines") or []
                        if buslines and isinstance(buslines[0], dict):
                            seg_dist += _safe_int(buslines[0].get("distance"), 0)
                    railway = seg.get("railway")
                    if isinstance(railway, dict):
                        seg_dist += _safe_int(railway.get("distance"), 0)
                distance_m = seg_dist
            duration_s = _safe_int(transit.get("duration"), 0)
            polyline = []

        if distance_m <= 0 and origin.haversine_km(destination) >= 0.05:
            distance_m = _estimate_leg(origin, destination, mode)[0]

        if duration_s <= 0 and origin.haversine_km(destination) >= 0.05:
            est_dist_m, est_dur_min = _estimate_leg(origin, destination, mode)
            return TransitLeg(
                from_poi_id=origin_s,
                to_poi_id=dest_s,
                mode=mode,
                distance_m=distance_m if distance_m > 0 else est_dist_m,
                duration_min=est_dur_min,
                polyline=polyline or [origin, destination],
                source="haversine_fallback",
            )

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
        # 高德 maps_distance type: 1=驾车, 0=直线, 3=步行；公交模式下用驾车*1.35+6 做矩阵估算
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
                km = origin.haversine_km(destination)
                if dist_m <= 0 and km >= 0.05:
                    est_dist_m, est_dur_min = _estimate_leg(origin, destination, mode)
                    dist_m = est_dist_m
                    if dur_s <= 0:
                        out.append((dist_m, est_dur_min))
                        continue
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
