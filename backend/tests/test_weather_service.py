from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import httpx
import pytest

from trip_agent.core import Settings, SQLiteCache
from trip_agent.schemas import GeoPoint, WeatherDay
from trip_agent.tools.weather import (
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

    # 超过 16 天远期窗口 -> 气候兜底
    far_opts = rank_date_windows(
        forecast,
        window_start=today + dt.timedelta(days=30),
        window_end=today + dt.timedelta(days=35),
        trip_days=3,
        top_k=1,
    )
    assert far_opts[0].confidence == "climate_only"
    assert "非实时预报" in far_opts[0].reason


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
    days = await service.get_forecast("杭州", GeoPoint(lng=120.15, lat=30.28), days=8)
    assert len(days) == 8
    assert days[0].confidence == "high"
    assert days[7].confidence == "medium"
    assert days[2].is_rainy is True
    assert days[3].day_weather == "大雨"

    # 第二次读取命中 SQLite 缓存，不发 HTTP 请求
    days_cached = await service.get_forecast("杭州", GeoPoint(lng=120.15, lat=30.28), days=8)
    assert len(days_cached) == 8
    assert call_count == 1
    assert cache.stats.hits == 1


@pytest.mark.asyncio
async def test_open_meteo_passes_shanghai_tz_and_degrades_on_timeout(tmp_path: Path) -> None:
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
    days = await service.get_forecast("杭州", GeoPoint(lng=120.15, lat=30.28))
    assert captured_params.get("timezone") == "Asia/Shanghai"
    assert len(days) == 16  # 超时后自动降级至 Mock 兜底，不崩溃
