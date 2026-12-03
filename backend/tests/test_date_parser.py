from __future__ import annotations

import datetime as dt

from trip_agent.tools.date_parser import parse_date_expression


def test_explicit_iso_and_cn_date_is_unique_window() -> None:
    today = dt.date(2026, 12, 3)  # 周四
    res1 = parse_date_expression("2026-12-10", days=3, today=today)
    assert res1.window_start == dt.date(2026, 12, 10)
    assert res1.window_end == dt.date(2026, 12, 12)
    assert res1.is_unique_window is True

    res2 = parse_date_expression("12月6日", days=3, today=today)
    assert res2.window_start == dt.date(2026, 12, 6)
    assert res2.window_end == dt.date(2026, 12, 8)
    assert res2.is_unique_window is True

    # 今年已过去的月日自动顺延至明年
    res3 = parse_date_expression("1月5日", days=2, today=today)
    assert res3.window_start == dt.date(2027, 1, 5)
    assert res3.window_end == dt.date(2027, 1, 6)
    assert res3.is_unique_window is True


def test_next_week_cross_year_boundary() -> None:
    # 2026-12-29 周二 -> 下周应跨年到 2027-01-04 ~ 2027-01-10
    today = dt.date(2026, 12, 29)
    res = parse_date_expression("下周", days=3, today=today)
    assert res.window_start == dt.date(2027, 1, 4)
    assert res.window_end == dt.date(2027, 1, 10)
    assert res.is_unique_window is False


def test_weekend_shorter_than_days_expands_safely_and_triggers_hitl() -> None:
    today = dt.date(2026, 12, 3)  # 周四 -> 本周末 12/05-12/06
    res = parse_date_expression("这周末", days=4, today=today)
    assert res.window_start == dt.date(2026, 12, 5)
    assert res.window_end == dt.date(2026, 12, 8)
    assert res.is_unique_window is False
    assert "自动顺延" in res.note


def test_new_year_day_rolls_to_next_year_in_december() -> None:
    today = dt.date(2026, 12, 3)
    res = parse_date_expression("元旦", days=3, today=today)
    assert res.window_start == dt.date(2027, 1, 1)
    assert res.window_end == dt.date(2027, 1, 3)
    assert res.is_unique_window is True
