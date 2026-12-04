from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self

import pytest

from trip_agent.core import Settings, SQLiteCache
from trip_agent.mcp_client import AMapAPIError, AMapMCPProvider, MapService, TravelMatrixResult
from trip_agent.mcp_client.amap_mcp import _parse_mcp_result
from trip_agent.mcp_client.base import MapProvider
from trip_agent.schemas import GeoPoint, GroundedPOI, WeatherDay


class _DummyText:
    def __init__(self, text: str) -> None:
        self.text = text


class _DummyResult:
    def __init__(self, text: str, is_error: bool = False) -> None:
        self.content = [_DummyText(text)]
        self.isError = is_error


def test_parse_mcp_result_raises_on_amap_error_status_and_infocode() -> None:
    err_res = _DummyResult(
        '{"status": "0", "info": "CUQPS_HAS_EXCEEDED_THE_LIMIT", "infocode": "10021"}'
    )
    with pytest.raises(AMapAPIError, match="10021"):
        _parse_mcp_result(err_res)

    text_err = _DummyResult("INVALID_USER_KEY: key expired")
    with pytest.raises(AMapAPIError, match="INVALID_USER_KEY"):
        _parse_mcp_result(text_err)

    ok_res = _DummyResult('{"status": "1", "infocode": "10000", "pois": []}')
    parsed = _parse_mcp_result(ok_res)
    assert parsed["status"] == "1"


class _FailingOrEmptyProvider(MapProvider):
    provider_name = "amap_mcp"

    def __init__(self, mode: str = "empty") -> None:
        self.mode = mode

    async def list_tools(self) -> list[str]:
        return []

    async def search_poi(self, keywords: str, city: str) -> list[dict[str, Any]]:
        if self.mode == "error":
            raise AMapAPIError("QPS limit")
        return []

    async def search_around(
        self, location: GeoPoint, keywords: str, radius_m: int = 5000
    ) -> list[dict[str, Any]]:
        return []

    async def geocode_city(self, city: str) -> GeoPoint | None:
        if self.mode == "error":
            raise AMapAPIError("QPS limit")
        return None

    async def get_poi_detail(self, poi_id: str) -> dict[str, Any] | None:
        return None

    async def get_weather(self, city: str) -> list[WeatherDay]:
        return []

    async def get_route(
        self, origin: GeoPoint, destination: GeoPoint, mode: Any, city: str = ""
    ) -> Any:
        raise AMapAPIError("route api failed")

    async def get_distances(
        self, origins: list[GeoPoint], destination: GeoPoint, mode: Any
    ) -> list[tuple[int, int]]:
        if self.mode == "error":
            raise AMapAPIError("distance api failed")
        return [(1200, 15) for _ in origins]


@pytest.mark.asyncio
async def test_map_service_never_caches_empty_or_error_and_degrades_matrix_and_route(
    tmp_path: Path,
) -> None:
    cache_empty = SQLiteCache(tmp_path / "empty_c.db")
    svc_empty = MapService(
        settings=Settings(
            amap_mode="mcp", amap_api_key="k", cache_db_path=str(tmp_path / "empty_c.db")
        ),
        provider=_FailingOrEmptyProvider(mode="empty"),
        cache=cache_empty,
    )
    assert await svc_empty.search_poi("不存在地点", "北京") == []
    # 空列表绝对不能被缓存
    assert (
        await cache_empty.get(
            "poi_search", {"provider": "amap_mcp", "keywords": "不存在地点", "city": "北京"}
        )
        is None
    )

    # transit 在 amap_mcp 模式下必须显式标注 is_estimated=True
    pois = [
        GroundedPOI(
            poi_id="P1", name="故宫", city="北京", location=GeoPoint(lng=116.397, lat=39.918)
        ),
        GroundedPOI(
            poi_id="P2", name="天坛", city="北京", location=GeoPoint(lng=116.410, lat=39.882)
        ),
    ]
    mat_transit = await svc_empty.build_travel_matrix_detailed(pois, mode="transit")
    assert isinstance(mat_transit, TravelMatrixResult)
    assert mat_transit.source == "amap_mcp"
    assert mat_transit.is_estimated is True
    assert "估算" in mat_transit.estimation_note

    # 上游抛 AMapAPIError 时，search_category_pois/geocode_city/get_route/matrix 均应优雅降级
    cache_err = SQLiteCache(tmp_path / "err_c.db")
    svc_err = MapService(
        settings=Settings(
            amap_mode="mcp", amap_api_key="k", cache_db_path=str(tmp_path / "err_c.db")
        ),
        provider=_FailingOrEmptyProvider(mode="error"),
        cache=cache_err,
    )
    assert await svc_err.search_category_pois("北京", "hotel") == []
    assert await svc_err.geocode_city("北京") is None

    leg = await svc_err.get_route(pois[0].location, pois[1].location, mode="transit", city="北京")
    assert leg.source == "haversine_fallback"
    assert leg.duration_min > 0 and leg.distance_m > 0

    mat_fb = await svc_err.build_travel_matrix_detailed(pois, mode="driving")
    assert mat_fb.source == "haversine_fallback"
    assert mat_fb.is_estimated is True
    assert mat_fb.duration_min[0][1] > 0 and mat_fb.distance_m[0][1] > 0


@pytest.mark.asyncio
async def test_amap_mcp_provider_reuses_single_initialized_session() -> None:
    init_count = 0
    call_count = 0
    closed_count = 0

    class _FakeSession:
        def __init__(self, read_s: Any, write_s: Any) -> None:
            pass

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def initialize(self) -> None:
            nonlocal init_count
            init_count += 1

        async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
            nonlocal call_count
            call_count += 1
            return _DummyResult('{"status": "1", "pois": []}')

        async def list_tools(self) -> Any:
            return SimpleNamespace(tools=[])

    @asynccontextmanager
    async def fake_transport(url: str):
        nonlocal closed_count
        try:
            yield (object(), object())
        finally:
            closed_count += 1

    provider = AMapMCPProvider(
        endpoint_url="https://mcp.amap.com/mcp?key=testkey",
        transport_factory=fake_transport,
        session_cls=_FakeSession,
    )
    await asyncio.gather(
        provider.search_poi("故宫", "北京"),
        provider.search_poi("颐和园", "北京"),
        provider.search_poi("天坛", "北京"),
    )
    assert call_count == 3
    assert init_count == 1
    await provider.aclose()
    assert closed_count == 1
