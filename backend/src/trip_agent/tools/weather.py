from __future__ import annotations

import datetime as dt
import hashlib
import logging
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from pydantic import BaseModel, Field

from trip_agent.core.cache import SQLiteCache
from trip_agent.core.config import Settings, get_settings
from trip_agent.schemas import DateWindowOption, GeoPoint, WeatherConfidence, WeatherDay
from trip_agent.tools.date_parser import shanghai_today

logger = logging.getLogger(__name__)

HttpGetFn = Callable[[str, dict[str, Any], float], Awaitable[dict[str, Any]]]


class ForecastResult(BaseModel):
    """气象查询结果，显式携带数据来源与降级标志，避免并发下的可变状态。"""

    days: list[WeatherDay] = Field(default_factory=list)
    provider: str
    degraded: bool = False
    degrade_reason: str = ""


async def _default_http_get(url: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        return resp.json()


def _wmo_code_to_cn(code: int) -> tuple[str, bool]:
    """将 Open-Meteo WMO 天气代码映射为中文天气描述与是否雨雪天。"""
    if code == 0:
        return "晴", False
    if code in (1, 2):
        return "多云", False
    if code == 3:
        return "阴", False
    if code in (45, 48):
        return "雾", False
    if code in (51, 53, 55, 56, 57, 61, 66, 80):
        return "小雨", True
    if code in (63, 81):
        return "中雨", True
    if code in (65, 67, 82):
        return "大雨", True
    if code in (71, 73, 75, 77, 85, 86):
        return "雪", True
    if code in (95, 96, 99):
        return "雷阵雨", True
    return "多云", False


def score_weather_day(day: WeatherDay) -> int:
    """计算单日出行气象适宜度得分（0~100），并对第 8~16 天远期预报做置信度衰减。"""
    raw = 100
    w = day.day_weather
    if any(k in w for k in ("大雨", "暴雨", "雷", "雪")):
        raw -= 50
    elif "中雨" in w or day.precipitation_mm >= 10.0:
        raw -= 30
    elif "雨" in w or day.is_rainy or day.precipitation_prob >= 60:
        raw -= 15
    elif day.precipitation_prob >= 40:
        raw -= 8

    if day.temp_max_c is not None and day.temp_max_c > 35.0:
        raw -= 20
    if day.temp_min_c is not None and day.temp_min_c < -5.0:
        raw -= 20

    raw = max(0, min(100, raw))
    if day.confidence == "medium":
        raw = round(75 + (raw - 75) * 0.7)
    return max(0, min(100, raw))


def rank_date_windows(
    forecast: list[WeatherDay],
    window_start: dt.date,
    window_end: dt.date,
    trip_days: int,
    top_k: int = 3,
) -> list[DateWindowOption]:
    """在指定候选区间内滑动搜索连续 trip_days 天的最佳气象出行窗口。"""
    days_n = max(1, int(trip_days))
    if window_end < window_start:
        window_end = window_start + dt.timedelta(days=days_n - 1)
    if (window_end - window_start).days + 1 < days_n:
        window_end = window_start + dt.timedelta(days=days_n - 1)

    by_date: dict[str, WeatherDay] = {d.date: d for d in forecast}
    max_forecast_date = max((dt.date.fromisoformat(d.date) for d in forecast), default=None)

    total_slots = (window_end - window_start).days + 1 - days_n + 1
    options: list[DateWindowOption] = []

    for offset in range(max(1, total_slots)):
        s_date = window_start + dt.timedelta(days=offset)
        e_date = s_date + dt.timedelta(days=days_n - 1)
        date_strs = [(s_date + dt.timedelta(days=k)).isoformat() for k in range(days_n)]

        known_days = [by_date[d_s] for d_s in date_strs if d_s in by_date]
        if max_forecast_date is None or len(known_days) < days_n:
            known_scores = [score_weather_day(d) for d in known_days]
            missing_cnt = days_n - len(known_days)
            blended_score = round((sum(known_scores) + 75 * missing_cnt) / days_n)
            known_rainy = sum(1 for d in known_days if d.is_rainy)
            options.append(
                DateWindowOption(
                    start_date=s_date.isoformat(),
                    end_date=e_date.isoformat(),
                    score=blended_score,
                    confidence="climate_only",
                    rainy_days=known_rainy,
                    reason=(
                        f"{s_date.isoformat()} 至 {e_date.isoformat()} 超出气象预报覆盖范围"
                        "（无预报数据），建议临近出发前复查天气。"
                    ),
                    weather_days=known_days,
                )
            )
            continue

        slice_days = known_days
        day_scores = [score_weather_day(d) for d in slice_days]
        avg_score = round(sum(day_scores) / len(day_scores))
        rainy_cnt = sum(1 for d in slice_days if d.is_rainy)
        conf: WeatherConfidence = (
            "medium" if any(d.confidence == "medium" for d in slice_days) else "high"
        )
        summary_weather = "/".join(dict.fromkeys(d.day_weather for d in slice_days))
        far_tag = "（含 8~16 天远期参考）" if conf == "medium" else ""
        reason = (
            f"{s_date.strftime('%m/%d')}-{e_date.strftime('%m/%d')} 主要天气 "
            f"{summary_weather}，雨天 {rainy_cnt} 天，综合适宜度 {avg_score} 分{far_tag}"
        )
        options.append(
            DateWindowOption(
                start_date=s_date.isoformat(),
                end_date=e_date.isoformat(),
                score=avg_score,
                confidence=conf,
                rainy_days=rainy_cnt,
                reason=reason,
                weather_days=slice_days,
            )
        )

    options.sort(
        key=lambda o: (
            0 if o.confidence == "climate_only" else 1,
            o.score,
            -o.rainy_days,
        ),
        reverse=True,
    )
    return options[: max(1, top_k)]


class WeatherProvider(ABC):
    provider_name: str = "base"

    @abstractmethod
    async def get_forecast(self, city: str, location: GeoPoint, days: int = 16) -> list[WeatherDay]:
        """获取未来多日逐日天气预报。"""


class OpenMeteoProvider(WeatherProvider):
    """对接免费无 Key 的 Open-Meteo 未来 16 天气象预报接口。"""

    provider_name = "open_meteo"
    ENDPOINT = "https://api.open-meteo.com/v1/forecast"

    def __init__(self, timeout_seconds: float = 8.0, http_get: HttpGetFn | None = None) -> None:
        self.timeout_seconds = timeout_seconds
        self._http_get = http_get or _default_http_get

    async def get_forecast(self, city: str, location: GeoPoint, days: int = 16) -> list[WeatherDay]:
        forecast_days = max(1, min(16, int(days)))
        params: dict[str, Any] = {
            "latitude": round(location.lat, 4),
            "longitude": round(location.lng, 4),
            "daily": (
                "weather_code,temperature_2m_max,temperature_2m_min,"
                "precipitation_probability_max,precipitation_sum"
            ),
            "timezone": "Asia/Shanghai",
            "forecast_days": forecast_days,
        }
        data = await self._http_get(self.ENDPOINT, params, self.timeout_seconds)
        daily = data.get("daily") or {}
        times: list[str] = daily.get("time") or []
        codes: list[int] = daily.get("weather_code") or []
        tmax_list: list[float] = daily.get("temperature_2m_max") or []
        tmin_list: list[float] = daily.get("temperature_2m_min") or []
        pprob_list: list[int] = daily.get("precipitation_probability_max") or []
        psum_list: list[float] = daily.get("precipitation_sum") or []

        result: list[WeatherDay] = []
        for idx, date_str in enumerate(times[:forecast_days]):
            code = int(codes[idx]) if idx < len(codes) and codes[idx] is not None else 1
            cn_weather, code_rainy = _wmo_code_to_cn(code)
            tmax = (
                float(tmax_list[idx])
                if idx < len(tmax_list) and tmax_list[idx] is not None
                else 20.0
            )
            tmin = (
                float(tmin_list[idx])
                if idx < len(tmin_list) and tmin_list[idx] is not None
                else 10.0
            )
            pprob = (
                int(pprob_list[idx]) if idx < len(pprob_list) and pprob_list[idx] is not None else 0
            )
            psum = (
                float(psum_list[idx])
                if idx < len(psum_list) and psum_list[idx] is not None
                else 0.0
            )
            is_rainy = code_rainy or pprob >= 65 or psum >= 3.0
            conf: WeatherConfidence = "high" if idx < 7 else "medium"

            day = WeatherDay(
                date=date_str,
                day_weather=cn_weather,
                night_weather=cn_weather,
                day_temp=f"{round(tmax)}",
                night_temp=f"{round(tmin)}",
                temp_max_c=tmax,
                temp_min_c=tmin,
                precipitation_prob=max(0, min(100, pprob)),
                precipitation_mm=max(0.0, psum),
                confidence=conf,
                is_rainy=is_rainy,
            )
            day.suitability_score = score_weather_day(day)
            result.append(day)
        return result


class MockWeatherProvider(WeatherProvider):
    """确定性 16 天离线气象提供者（仅在显式 mock 模式下使用）。"""

    provider_name = "mock"

    async def get_forecast(self, city: str, location: GeoPoint, days: int = 16) -> list[WeatherDay]:
        base = shanghai_today()
        seed = int(hashlib.md5(city.strip().encode("utf-8")).hexdigest()[:4], 16)
        base_tmax = 14.0 + (seed % 12)
        forecast_days = max(1, min(16, int(days)))
        result: list[WeatherDay] = []

        for idx in range(forecast_days):
            d_str = (base + dt.timedelta(days=idx)).isoformat()
            rainy_slot = ((idx + seed) % 6) == 2
            cn_weather = "小雨" if rainy_slot else ("晴" if (idx + seed) % 2 == 0 else "多云")
            tmax = round(base_tmax + ((idx % 4) - 1.5), 1)
            tmin = round(tmax - 8.5, 1)
            pprob = 75 if rainy_slot else 10
            psum = 8.0 if rainy_slot else 0.0
            conf: WeatherConfidence = "high" if idx < 7 else "medium"
            day = WeatherDay(
                date=d_str,
                day_weather=cn_weather,
                night_weather="多云",
                day_temp=f"{round(tmax)}",
                night_temp=f"{round(tmin)}",
                temp_max_c=tmax,
                temp_min_c=tmin,
                precipitation_prob=pprob,
                precipitation_mm=psum,
                confidence=conf,
                is_rainy=rainy_slot,
            )
            day.suitability_score = score_weather_day(day)
            result.append(day)
        return result


class AMapWeatherProvider(WeatherProvider):
    """通过 MapService 获取高德 3~4 天天气预报（支持复用共享实例或调用后回收连接）。"""

    provider_name = "amap"

    def __init__(
        self,
        settings: Settings | None = None,
        map_service: Any | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._map_service = map_service

    async def get_forecast(self, city: str, location: GeoPoint, days: int = 16) -> list[WeatherDay]:
        from trip_agent.mcp_client import MapService

        owns_service = self._map_service is None
        map_svc = self._map_service or MapService(settings=self.settings)
        try:
            raw_days = await map_svc.get_weather(city=city)
        finally:
            if owns_service:
                aclose = getattr(getattr(map_svc, "provider", None), "aclose", None)
                if callable(aclose):
                    await aclose()
        for d in raw_days:
            d.suitability_score = score_weather_day(d)
        return raw_days


class WeatherService:
    """多日气象门面：在线失败诚实降级为 climate_only，不编造逐日天气。"""

    CACHE_TTL_SECONDS = 10800

    def __init__(
        self,
        settings: Settings | None = None,
        provider: WeatherProvider | None = None,
        cache: SQLiteCache | None = None,
        map_service: Any | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        mode = self.settings.effective_weather_mode
        if provider is not None:
            self.provider = provider
        elif mode == "open_meteo":
            self.provider = OpenMeteoProvider()
        elif mode == "amap":
            self.provider = AMapWeatherProvider(settings=self.settings, map_service=map_service)
        else:
            self.provider = MockWeatherProvider()

        is_open_meteo = self.provider.provider_name == "open_meteo"
        self._amap_fallback: WeatherProvider | None = (
            AMapWeatherProvider(settings=self.settings, map_service=map_service)
            if (is_open_meteo and self.settings.effective_amap_mode == "mcp")
            else None
        )
        self.cache = cache or SQLiteCache(
            db_path=self.settings.resolved_cache_db_path,
            default_ttl=self.CACHE_TTL_SECONDS,
        )

    async def get_forecast(self, city: str, location: GeoPoint, days: int = 16) -> ForecastResult:
        p_name = self.provider.provider_name
        payload = {
            "provider": p_name,
            "city": city.strip(),
            "coord": f"{location.lng:.3f},{location.lat:.3f}",
            "days": days,
            "date": shanghai_today().isoformat(),
        }
        cached = await self.cache.get("weather_v2", payload)
        if cached:
            return ForecastResult(
                days=[WeatherDay.model_validate(item) for item in cached],
                provider=p_name,
                degraded=False,
            )

        try:
            res = await self.provider.get_forecast(city=city, location=location, days=days)
            if not res:
                raise RuntimeError("Upstream weather provider returned empty forecast")
            await self.cache.set(
                "weather_v2",
                payload,
                [w.model_dump() for w in res],
                ttl=self.CACHE_TTL_SECONDS,
            )
            return ForecastResult(days=res, provider=p_name, degraded=False)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Weather provider %s failed (%s): %s", p_name, city, exc)
            if self._amap_fallback is not None:
                try:
                    amap_res = await self._amap_fallback.get_forecast(
                        city=city, location=location, days=days
                    )
                    if amap_res:
                        return ForecastResult(
                            days=amap_res,
                            provider=self._amap_fallback.provider_name,
                            degraded=True,
                            degrade_reason=str(exc),
                        )
                except Exception as amap_exc:  # noqa: BLE001
                    logger.warning("AMap weather fallback also failed (%s): %s", city, amap_exc)
            return ForecastResult(
                days=[],
                provider="climate_only",
                degraded=True,
                degrade_reason=str(exc),
            )

    async def recommend_date_windows(
        self,
        city: str,
        location: GeoPoint,
        window_start: dt.date,
        window_end: dt.date,
        trip_days: int,
        top_k: int = 3,
    ) -> list[DateWindowOption]:
        forecast_res = await self.get_forecast(city=city, location=location, days=16)
        return rank_date_windows(
            forecast=forecast_res.days,
            window_start=window_start,
            window_end=window_end,
            trip_days=trip_days,
            top_k=top_k,
        )
