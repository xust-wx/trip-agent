from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel

_ISO_DATE_RE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_CN_DATE_RE = re.compile(r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]?")


def shanghai_today() -> dt.date:
    """获取当前北京时间（Asia/Shanghai / UTC+8）日期。"""
    try:
        tz: dt.tzinfo = ZoneInfo("Asia/Shanghai")
    except ZoneInfoNotFoundError:
        tz = dt.timezone(dt.timedelta(hours=8))
    return dt.datetime.now(tz).date()


class ParsedDateRange(BaseModel):
    """日期表达解析后的候选出发区间与唯一窗口判定。"""

    window_start: dt.date
    window_end: dt.date
    is_unique_window: bool
    note: str = ""


def _finalize_range(
    start: dt.date,
    end: dt.date,
    days: int,
    explicit_single_start: bool = False,
) -> ParsedDateRange:
    trip_days = max(1, int(days))
    if explicit_single_start:
        return ParsedDateRange(
            window_start=start,
            window_end=start + dt.timedelta(days=trip_days - 1),
            is_unique_window=True,
        )

    span = (end - start).days + 1
    if span < trip_days:
        expanded_end = start + dt.timedelta(days=trip_days - 1)
        return ParsedDateRange(
            window_start=start,
            window_end=expanded_end,
            is_unique_window=False,
            note=f"所选区间不足 {trip_days} 天，已自动顺延至 {expanded_end.isoformat()} 供确认",
        )
    return ParsedDateRange(
        window_start=start,
        window_end=end,
        is_unique_window=(span == trip_days),
    )


def parse_date_expression(
    expr: str | None,
    days: int,
    today: dt.date | None = None,
) -> ParsedDateRange:
    """将中文自然语言或显式日期表达确定性解析为候选出发窗口。"""
    base_today = today or shanghai_today()
    text = (expr or "").strip()

    if not text or text in {"近期", "最近", "随时"}:
        return _finalize_range(
            base_today + dt.timedelta(days=1),
            base_today + dt.timedelta(days=14),
            days=days,
        )

    iso_matches = _ISO_DATE_RE.findall(text)
    if len(iso_matches) >= 2:
        y1, m1, d1 = map(int, iso_matches[0])
        y2, m2, d2 = map(int, iso_matches[1])
        return _finalize_range(dt.date(y1, m1, d1), dt.date(y2, m2, d2), days=days)
    if len(iso_matches) == 1:
        y, m, d = map(int, iso_matches[0])
        return _finalize_range(
            dt.date(y, m, d), dt.date(y, m, d), days=days, explicit_single_start=True
        )

    cn_match = _CN_DATE_RE.search(text)
    if cn_match:
        year_s, month_s, day_s = cn_match.groups()
        year = int(year_s) if year_s else base_today.year
        candidate = dt.date(year, int(month_s), int(day_s))
        if not year_s and candidate < base_today:
            candidate = dt.date(base_today.year + 1, int(month_s), int(day_s))
        return _finalize_range(candidate, candidate, days=days, explicit_single_start=True)

    if "今天" in text or "今日" in text:
        return _finalize_range(base_today, base_today, days=days, explicit_single_start=True)
    if "后天" in text:
        d = base_today + dt.timedelta(days=2)
        return _finalize_range(d, d, days=days, explicit_single_start=True)
    if "明天" in text or "明日" in text:
        d = base_today + dt.timedelta(days=1)
        return _finalize_range(d, d, days=days, explicit_single_start=True)

    if "元旦" in text:
        ny_year = base_today.year + 1 if base_today.month >= 2 else base_today.year
        if base_today.month == 1 and base_today.day > 3:
            ny_year = base_today.year + 1
        ny_start = dt.date(ny_year, 1, 1)
        return _finalize_range(ny_start, dt.date(ny_year, 1, 3), days=days)

    weekday = base_today.weekday()  # 0=周一 ... 6=周日
    if "下周末" in text:
        days_to_next_mon = 7 - weekday
        next_sat = base_today + dt.timedelta(days=days_to_next_mon + 5)
        next_sun = next_sat + dt.timedelta(days=1)
        return _finalize_range(next_sat, next_sun, days=days)

    if "这周末" in text or "本周末" in text or "周末" in text:
        days_to_sat = 5 - weekday
        sat = base_today + dt.timedelta(days=max(0, days_to_sat))
        sun = base_today + dt.timedelta(days=max(0, 6 - weekday))
        return _finalize_range(sat, sun, days=days)

    if "下周" in text:
        days_to_next_mon = 7 - weekday
        next_mon = base_today + dt.timedelta(days=days_to_next_mon)
        next_sun = next_mon + dt.timedelta(days=6)
        return _finalize_range(next_mon, next_sun, days=days)

    if "本周" in text or "这周" in text:
        end_sun = base_today + dt.timedelta(days=6 - weekday)
        start_d = min(base_today + dt.timedelta(days=1), end_sun)
        return _finalize_range(start_d, end_sun, days=days)

    return _finalize_range(
        base_today + dt.timedelta(days=1),
        base_today + dt.timedelta(days=14),
        days=days,
    )
