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


def test_cn_date_ranges_invalid_calendar_and_jan2_new_year() -> None:
    today = dt.date(2026, 12, 3)
    r_full = parse_date_expression("12月6日到12月12日", days=3, today=today)
    assert r_full.window_start == dt.date(2026, 12, 6)
    assert r_full.window_end == dt.date(2026, 12, 12)
    assert r_full.is_unique_window is False

    r_short = parse_date_expression("12月6日至10日", days=3, today=today)
    assert r_short.window_start == dt.date(2026, 12, 6)
    assert r_short.window_end == dt.date(2026, 12, 10)
    assert r_short.is_unique_window is False

    # 非法历法日期（2026年无2月29日、2026-02-30）不得抛异常崩溃
    r_bad1 = parse_date_expression("2026-02-30", days=3, today=today)
    assert r_bad1.is_unique_window is False
    r_bad2 = parse_date_expression("2月29日", days=2, today=dt.date(2024, 5, 1))
    assert r_bad2.window_end >= r_bad2.window_start

    # 1月2日再问“元旦”，不应返回过去的前一天（1月1日），而应滚入次年
    r_ny_after = parse_date_expression("元旦", days=3, today=dt.date(2027, 1, 2))
    assert r_ny_after.window_start == dt.date(2028, 1, 1)


def test_cross_month_range_past_date_holidays_and_sunday_weekend() -> None:
    today = dt.date(2026, 12, 4)

    # 1. 跨月跨年区间：12月30日到1月2日
    r_cross = parse_date_expression("12月30日到1月2日", days=3, today=today)
    assert r_cross.window_start == dt.date(2026, 12, 30)
    assert r_cross.window_end == dt.date(2027, 1, 2)
    assert r_cross.is_unique_window is False

    # 2. 已过去日期拒绝成为唯一窗口并带提示
    r_past = parse_date_expression("2026-11-01", days=3, today=today)
    assert r_past.is_unique_window is False
    assert "已过" in r_past.note

    # 3. 节假日、下个月及未识别表达
    r_nd = parse_date_expression("国庆", days=5, today=today)
    assert r_nd.window_start == dt.date(2027, 10, 1)
    assert r_nd.window_end == dt.date(2027, 10, 7)
    assert r_nd.is_unique_window is False

    r_ld = parse_date_expression("五一", days=3, today=today)
    assert r_ld.window_start == dt.date(2027, 5, 1)
    assert r_ld.window_end == dt.date(2027, 5, 5)
    assert r_ld.is_unique_window is False

    r_nm = parse_date_expression("下个月", days=3, today=today)
    assert r_nm.window_start == dt.date(2027, 1, 1)
    assert r_nm.window_end == dt.date(2027, 1, 14)
    assert r_nm.is_unique_window is False

    r_unk = parse_date_expression("秋假那几天", days=3, today=today)
    assert r_unk.is_unique_window is False
    assert "未识别" in r_unk.note

    # 4. 周日输入“这周末”
    sunday = dt.date(2026, 12, 6)
    r_sun_1 = parse_date_expression("这周末", days=1, today=sunday)
    assert r_sun_1.window_start == dt.date(2026, 12, 6)
    assert r_sun_1.window_end == dt.date(2026, 12, 6)
    assert r_sun_1.is_unique_window is True

    r_sun_2 = parse_date_expression("这周末", days=2, today=sunday)
    assert r_sun_2.window_start == dt.date(2026, 12, 12)
    assert r_sun_2.window_end == dt.date(2026, 12, 13)
    assert r_sun_2.is_unique_window is False
    assert "下周末" in r_sun_2.note
