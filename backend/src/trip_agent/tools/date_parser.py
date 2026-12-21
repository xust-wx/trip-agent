from __future__ import annotations

import contextvars
import datetime as dt
import re
from collections.abc import Iterator
from contextlib import contextmanager
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel

_SHANGHAI_TODAY_OVERRIDE: contextvars.ContextVar[dt.date | None] = contextvars.ContextVar(
    "_SHANGHAI_TODAY_OVERRIDE",
    default=None,
)

_ISO_DATE_RE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_CN_SHORT_RANGE_RE = re.compile(
    r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]?\s*(?:到|至|-|~)\s*(\d{1,2})(?!\s*月)[日号]?"
)
_CN_DATE_RE = re.compile(r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]?")


@contextmanager
def override_shanghai_today(target: dt.date | None) -> Iterator[None]:
    """在当前异步/同步上下文内临时固定 shanghai_today() 返回值（None 时不覆盖）。"""
    if target is None:
        yield
        return
    token = _SHANGHAI_TODAY_OVERRIDE.set(target)
    try:
        yield
    finally:
        _SHANGHAI_TODAY_OVERRIDE.reset(token)


def shanghai_today() -> dt.date:
    """获取当前北京时间（Asia/Shanghai / UTC+8）日期，支持上下文覆盖以保评测可复现。"""
    override = _SHANGHAI_TODAY_OVERRIDE.get()
    if override is not None:
        return override
    try:
        tz: dt.tzinfo = ZoneInfo("Asia/Shanghai")
    except ZoneInfoNotFoundError:
        tz = dt.timezone(dt.timedelta(hours=8))
    return dt.datetime.now(tz).date()


def _safe_date(year: int, month: int, day: int) -> dt.date | None:
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def _resolve_cn_date(
    year_s: str | None, month: int, day: int, base_today: dt.date
) -> dt.date | None:
    if year_s:
        return _safe_date(int(year_s), month, day)
    for delta_y in range(5):
        cand = _safe_date(base_today.year + delta_y, month, day)
        if cand is not None and cand >= base_today:
            return cand
    return None


class ParsedDateRange(BaseModel):
    """日期表达解析后的候选出发区间与唯一窗口判定。"""

    window_start: dt.date
    window_end: dt.date
    is_unique_window: bool
    note: str = ""


def _default_fallback_range(base_today: dt.date, days: int, note: str = "") -> ParsedDateRange:
    res = _finalize_range(
        base_today + dt.timedelta(days=1),
        base_today + dt.timedelta(days=14),
        days=days,
    )
    if note:
        res.note = note
    return res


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

    if end < start:
        start, end = end, start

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
        return _default_fallback_range(base_today, days)

    iso_matches = _ISO_DATE_RE.findall(text)
    if len(iso_matches) >= 2:
        d1 = _safe_date(*map(int, iso_matches[0]))
        d2 = _safe_date(*map(int, iso_matches[1]))
        if d1 and d2:
            s_d, e_d = (d1, d2) if d1 <= d2 else (d2, d1)
            if s_d < base_today:
                return _default_fallback_range(
                    base_today,
                    days,
                    note=f"指定日期 {s_d.isoformat()} 已过，请重新确认出行日期",
                )
            return _finalize_range(s_d, e_d, days=days)
        return _default_fallback_range(base_today, days, note="日期格式无效，已回退至近期推荐区间")
    if len(iso_matches) == 1:
        d1 = _safe_date(*map(int, iso_matches[0]))
        if d1:
            if d1 < base_today:
                return _default_fallback_range(
                    base_today,
                    days,
                    note=f"指定日期 {d1.isoformat()} 已过，请重新确认出行日期",
                )
            return _finalize_range(d1, d1, days=days, explicit_single_start=True)
        return _default_fallback_range(base_today, days, note="日期无效，已回退至近期推荐区间")

    # 先匹配双完整中文日期（如“12月30日到1月2日”），避免短范围误吞第二段月份数字
    cn_matches = _CN_DATE_RE.findall(text)
    if len(cn_matches) >= 2:
        y1_s = cn_matches[0][0] or None
        y2_s = cn_matches[1][0] or None
        d1 = _resolve_cn_date(y1_s, int(cn_matches[0][1]), int(cn_matches[0][2]), base_today)
        d2 = _resolve_cn_date(y2_s, int(cn_matches[1][1]), int(cn_matches[1][2]), d1 or base_today)
        if d1 and d2:
            if d1 < base_today or d2 < base_today:
                past = min(d1, d2)
                return _default_fallback_range(
                    base_today,
                    days,
                    note=f"指定日期 {past.isoformat()} 已过，请重新确认出行日期",
                )
            return _finalize_range(d1, d2, days=days)
        return _default_fallback_range(base_today, days, note="日期无效，已回退至近期推荐区间")

    short_range = _CN_SHORT_RANGE_RE.search(text)
    if short_range:
        y_s, m_s, d1_s, d2_s = short_range.groups()
        d1 = _resolve_cn_date(y_s, int(m_s), int(d1_s), base_today)
        d2 = (
            _safe_date(d1.year, int(m_s), int(d2_s))
            if d1 is not None
            else _resolve_cn_date(y_s, int(m_s), int(d2_s), base_today)
        )
        if d1 and d2:
            if d1 < base_today or d2 < base_today:
                past = min(d1, d2)
                return _default_fallback_range(
                    base_today,
                    days,
                    note=f"指定日期 {past.isoformat()} 已过，请重新确认出行日期",
                )
            return _finalize_range(d1, d2, days=days)
        return _default_fallback_range(base_today, days, note="日期无效，已回退至近期推荐区间")

    if len(cn_matches) == 1:
        y_s, m_s, d_s = cn_matches[0]
        cand = _resolve_cn_date(y_s or None, int(m_s), int(d_s), base_today)
        if cand:
            if cand < base_today:
                return _default_fallback_range(
                    base_today,
                    days,
                    note=f"指定日期 {cand.isoformat()} 已过，请重新确认出行日期",
                )
            return _finalize_range(cand, cand, days=days, explicit_single_start=True)
        return _default_fallback_range(base_today, days, note="日期无效，已回退至近期推荐区间")

    if "今天" in text or "今日" in text:
        return _finalize_range(base_today, base_today, days=days, explicit_single_start=True)
    if "后天" in text:
        d = base_today + dt.timedelta(days=2)
        return _finalize_range(d, d, days=days, explicit_single_start=True)
    if "明天" in text or "明日" in text:
        d = base_today + dt.timedelta(days=1)
        return _finalize_range(d, d, days=days, explicit_single_start=True)

    if "元旦" in text:
        ny_year = (
            base_today.year
            if (base_today.month == 1 and base_today.day == 1)
            else base_today.year + 1
        )
        return _finalize_range(dt.date(ny_year, 1, 1), dt.date(ny_year, 1, 3), days=days)

    if "五一" in text:
        may_start = dt.date(base_today.year, 5, 1)
        if may_start < base_today:
            may_start = dt.date(base_today.year + 1, 5, 1)
        return _finalize_range(may_start, dt.date(may_start.year, 5, 5), days=days)

    if "国庆" in text:
        oct_start = dt.date(base_today.year, 10, 1)
        if oct_start < base_today:
            oct_start = dt.date(base_today.year + 1, 10, 1)
        return _finalize_range(oct_start, dt.date(oct_start.year, 10, 7), days=days)

    if "下个月" in text or "下月" in text:
        if base_today.month == 12:
            nm_start = dt.date(base_today.year + 1, 1, 1)
        else:
            nm_start = dt.date(base_today.year, base_today.month + 1, 1)
        nm_end = nm_start + dt.timedelta(days=13)
        return _finalize_range(nm_start, nm_end, days=days)

    weekday = base_today.weekday()
    if "下周末" in text:
        next_sat = base_today + dt.timedelta(days=(7 - weekday) + 5)
        return _finalize_range(next_sat, next_sat + dt.timedelta(days=1), days=days)

    if "这周末" in text or "本周末" in text or "周末" in text:
        if weekday == 6:
            if max(1, int(days)) == 1:
                return _finalize_range(base_today, base_today, days=1, explicit_single_start=True)
            next_sat = base_today + dt.timedelta(days=6)
            res = _finalize_range(next_sat, next_sat + dt.timedelta(days=1), days=days)
            res.is_unique_window = False
            prefix = "本周六已过，已调整为下周末供确认"
            res.note = f"{prefix}；{res.note}" if res.note else prefix
            return res
        sat = base_today + dt.timedelta(days=max(0, 5 - weekday))
        sun = base_today + dt.timedelta(days=max(0, 6 - weekday))
        return _finalize_range(sat, sun, days=days)

    if "下周" in text:
        next_mon = base_today + dt.timedelta(days=7 - weekday)
        return _finalize_range(next_mon, next_mon + dt.timedelta(days=6), days=days)

    if "本周" in text or "这周" in text:
        end_sun = base_today + dt.timedelta(days=6 - weekday)
        start_d = min(base_today + dt.timedelta(days=1), end_sun)
        return _finalize_range(start_d, end_sun, days=days)

    return _default_fallback_range(
        base_today,
        days,
        note=f"未识别日期表达「{text}」，已回退至未来 14 天候选窗口供确认",
    )
