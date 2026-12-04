from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import httpx
import pytest

from trip_agent.core import Settings, SQLiteCache
from trip_agent.schemas import GeoPoint, WeatherDay
from trip_agent.tools.weather import (
    ForecastResult,
    OpenMeteoProvider,
    WeatherService,
    rank_date_windows,
    score_weather_day,
)


def test_score_weather_day_confidence_attenuation() -> None:
    sunny_high = WeatherDay(
        date="2026-12-05",
        day_weather="晴",
        temp_max_c=22.0,
        temp_min_c=12.0,
        precipitation_prob=5,
        precipitation_mm=0.0,
        is_rainy=False,
        confidence="high",
    )
    sunny_med = sunny_high.model_copy(update={"date": "2026-12-13", "confidence": "medium"})
    assert score_weather_day(sunny_high) == 100
    assert score_weather_day(sunny_med) < score_weather_day(sunny_high)
    assert score_weather_day(sunny_med) == 92


def test_rank_date_windows_avoids_rain_and_handles_far_future_climate() -> None:
    today = dt.date(2026, 12, 3)
    forecast = [
        WeatherDay(
            date=(today + dt.timedelta(days=i)).isoformat(),
            day_weather="大雨" if i in (2, 3) else "晴",
            temp_max_c=20.0,
            temp_min_c=10.0,
            precipitation_prob=85 if i in (2, 3) else 5,
            precipitation_mm=30.0 if i in (2, 3) else 0.0,
            is_rainy=i in (2, 3),
            confidence="high" if i < 7 else "medium",
        )
        for i in range(16)
    ]
    opts = rank_date_windows(
        forecast,
        window_start=today + dt.timedelta(days=1),
        window_end=today + dt.timedelta(days=8),
        trip_days=3,
        top_k=2,
    )
    assert len(opts) == 2
    assert opts[0].start_date == (today + dt.timedelta(days=4)).isoformat()
    assert opts[0].score > opts[1].score

    # 超过 16 天远期窗口 -> 诚实标注无预报数据
    far_opts = rank_date_windows(
        forecast,
        window_start=today + dt.timedelta(days=30),
        window_end=today + dt.timedelta(days=35),
        trip_days=3,
        top_k=1,
    )
    assert far_opts[0].confidence == "climate_only"
    assert "无预报数据" in far_opts[0].reason


@pytest.mark.asyncio
async def test_open_meteo_parses_real_daily_payload_and_caches(tmp_path: Path) -> None:
    call_count = 0

    async def fake_ok_get(url: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
        nonlocal call_count
        call_count += 1
        assert params["timezone"] == "Asia/Shanghai"
        return {
            "latitude": 30.28,
            "longitude": 120.15,
            "timezone": "Asia/Shanghai",
            "daily": {
                "time": [f"2026-12-{4 + i:02d}" for i in range(8)],
                "weather_code": [0, 2, 61, 65, 0, 1, 3, 0],
                "temperature_2m_max": [18.2, 17.0, 14.5, 12.0, 16.0, 17.5, 16.8, 19.0],
                "temperature_2m_min": [8.1, 9.0, 7.5, 6.0, 5.5, 7.0, 8.0, 9.2],
                "precipitation_probability_max": [5, 15, 75, 95, 10, 10, 20, 5],
                "precipitation_sum": [0.0, 0.0, 6.2, 28.5, 0.0, 0.0, 0.2, 0.0],
            },
        }

    provider = OpenMeteoProvider(http_get=fake_ok_get)
    cache = SQLiteCache(tmp_path / "w_ok.db")
    service = WeatherService(
        settings=Settings(weather_mode="open_meteo", cache_db_path=str(tmp_path / "w_ok.db")),
        provider=provider,
        cache=cache,
    )
    res = await service.get_forecast("杭州", GeoPoint(lng=120.15, lat=30.28), days=8)
    assert isinstance(res, ForecastResult)
    assert res.provider == "open_meteo"
    assert res.degraded is False
    assert len(res.days) == 8
    assert res.days[0].confidence == "high"
    assert res.days[7].confidence == "medium"
    assert res.days[2].is_rainy is True
    assert res.days[3].day_weather == "大雨"

    res_cached = await service.get_forecast("杭州", GeoPoint(lng=120.15, lat=30.28), days=8)
    assert len(res_cached.days) == 8
    assert call_count == 1
    assert cache.stats.hits == 1


@pytest.mark.asyncio
async def test_online_weather_failure_degrades_to_climate_only_without_mock_fabrication(
    tmp_path: Path,
) -> None:
    captured_params: dict[str, object] = {}

    async def fake_get(url: str, params: dict[str, object], timeout: float) -> dict[str, Any]:
        captured_params.update(params)
        raise httpx.TimeoutException("timeout")

    provider = OpenMeteoProvider(http_get=fake_get)
    service = WeatherService(
        settings=Settings(weather_mode="open_meteo", cache_db_path=str(tmp_path / "w.db")),
        provider=provider,
        cache=SQLiteCache(tmp_path / "w.db"),
    )
    res = await service.get_forecast("杭州", GeoPoint(lng=120.15, lat=30.28))
    assert captured_params.get("timezone") == "Asia/Shanghai"
    # 在线失败不得回落 Mock 编造逐日预报
    assert res.degraded is True
    assert res.provider == "climate_only"
    assert res.days == []

    today = dt.date(2026, 12, 4)
    win_opts = await service.recommend_date_windows(
        "杭州",
        GeoPoint(lng=120.15, lat=30.28),
        window_start=today + dt.timedelta(days=1),
        window_end=today + dt.timedelta(days=5),
        trip_days=3,
    )
    assert len(win_opts) >= 1
    assert win_opts[0].confidence == "climate_only"
    assert "无预报数据" in win_opts[0].reason

    # 显式 mock 模式正常返回 16 天确定性 Mock 预报
    mock_svc = WeatherService(
        settings=Settings(weather_mode="mock", cache_db_path=str(tmp_path / "w_m.db")),
        cache=SQLiteCache(tmp_path / "w_m.db"),
    )
    mock_res = await mock_svc.get_forecast("杭州", GeoPoint(lng=120.15, lat=30.28))
    assert mock_res.provider == "mock"
    assert mock_res.degraded is False
    assert len(mock_res.days) == 16


@pytest.mark.asyncio
async def test_amap_weather_mode_empty_guard_and_partial_far_window_ranking(
    tmp_path: Path,
) -> None:
    today = dt.date(2026, 12, 3)
    rainy_forecast = [
        WeatherDay(
            date=(today + dt.timedelta(days=i)).isoformat(),
            day_weather="中雨",
            temp_max_c=15.0,
            temp_min_c=8.0,
            precipitation_prob=70,
            precipitation_mm=12.0,
            is_rainy=True,
            confidence="high" if i < 7 else "medium",
        )
        for i in range(16)
    ]
    mixed = rank_date_windows(
        rainy_forecast,
        window_start=today + dt.timedelta(days=13),
        window_end=today + dt.timedelta(days=18),
        trip_days=3,
        top_k=4,
    )
    assert mixed[0].confidence != "climate_only"
    partial_opt = next(
        o for o in mixed if o.start_date == (today + dt.timedelta(days=14)).isoformat()
    )
    assert len(partial_opt.weather_days) == 2

    async def empty_get(url: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
        return {"daily": {"time": []}}

    svc_empty = WeatherService(
        settings=Settings(weather_mode="open_meteo", cache_db_path=str(tmp_path / "w_emp.db")),
        provider=OpenMeteoProvider(http_get=empty_get),
        cache=SQLiteCache(tmp_path / "w_emp.db"),
    )
    empty_res = await svc_empty.get_forecast("北京", GeoPoint(lng=116.39, lat=39.91))
    assert empty_res.degraded is True
    assert empty_res.provider == "climate_only"
    assert empty_res.days == []

    svc_amap = WeatherService(
        settings=Settings(weather_mode="amap", cache_db_path=str(tmp_path / "w_amap.db")),
        cache=SQLiteCache(tmp_path / "w_amap.db"),
    )
    amap_res = await svc_amap.get_forecast("北京", GeoPoint(lng=116.39, lat=39.91))
    assert len(amap_res.days) >= 3
    assert svc_amap.provider.provider_name == "amap"
    assert amap_res.provider == "amap"
