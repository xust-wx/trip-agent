from __future__ import annotations

import itertools
import random
import time

from trip_agent.optimizer.tsptw import solve_day_tsptw
from trip_agent.schemas import GeoPoint, GroundedPOI, TimeWindow


def _poi(
    pid: str,
    lng: float,
    lat: float,
    open_s: str,
    close_s: str,
    dur: int = 90,
    priority: int = 3,
) -> GroundedPOI:
    return GroundedPOI(
        poi_id=pid,
        name=pid,
        city="北京",
        location=GeoPoint(lng=lng, lat=lat),
        open_window=TimeWindow.from_hhmm(open_s, close_s),
        suggested_duration_min=dur,
        priority=priority,
    )


def _euclid_dist(a: GroundedPOI, b: GroundedPOI) -> tuple[int, int]:
    km = a.location.haversine_km(b.location)
    return round(km * 1200), max(5, round(km * 4)) if km > 0.05 else 0


def test_exact_tsptw_respects_tight_morning_window_and_saves_transit() -> None:
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=20)
    # A 靠近酒店但只开到 11:30；B 较远但开到 21:00；C 在 A 与 B 之间
    a = _poi("A_MORNING", 116.41, 39.91, "09:00", "11:30", dur=90, priority=5)
    b = _poi("B_FAR", 116.50, 39.98, "09:00", "21:00", dur=90, priority=4)
    c = _poi("C_MID", 116.45, 39.94, "09:00", "20:00", dur=90, priority=4)

    res = solve_day_tsptw(
        pois=[b, c, a],
        distance_fn=_euclid_dist,
        start_minute=540,
        end_minute=1200,
        start_anchor=hotel,
        end_anchor=hotel,
    )
    assert res.feasible is True
    assert [s.poi.poi_id for s in res.stops] == ["A_MORNING", "C_MID", "B_FAR"]
    assert res.stops[0].departure_minute <= a.open_window.close_minute


def test_return_day_hub_cutoff_drops_low_priority_overtime_stop() -> None:
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=20)
    hub = _poi("BJ_SOUTH", 116.38, 39.86, "00:00", "23:59", dur=20)
    p1 = _poi("MUST_1", 116.40, 39.92, "09:00", "17:00", dur=180, priority=5)
    p2 = _poi("OPT_2", 116.41, 39.88, "09:00", "18:00", dur=180, priority=2)

    # 返程高铁 16:00（960），扣除 90 分钟预留缓冲 -> 有效截止 14:30（870）
    res = solve_day_tsptw(
        pois=[p1, p2],
        distance_fn=_euclid_dist,
        start_minute=540,
        end_minute=870,
        start_anchor=hotel,
        end_anchor=hub,
        must_visit_ids={"MUST_1"},
    )
    assert res.feasible is True
    assert [s.poi.poi_id for s in res.stops] == ["MUST_1"]
    assert [p.poi_id for p in res.dropped_pois] == ["OPT_2"]
    assert res.return_leg is not None
    assert res.stops[-1].departure_minute + res.return_leg.duration_min <= 870


def test_large_point_set_uses_heuristic_under_100ms() -> None:
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=20)
    pois = [
        _poi(f"P{i}", 116.35 + i * 0.01, 39.90 + (i % 3) * 0.01, "08:00", "22:00", dur=40)
        for i in range(12)
    ]
    t0 = time.perf_counter()
    res = solve_day_tsptw(
        pois=pois, distance_fn=_euclid_dist, start_minute=540, end_minute=1320, start_anchor=hotel
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert len(res.stops) >= 10
    assert elapsed_ms < 100.0


def test_empty_pois_returns_empty_feasible_schedule() -> None:
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=20)
    res = solve_day_tsptw(
        pois=[],
        distance_fn=_euclid_dist,
        start_minute=540,
        end_minute=1200,
        start_anchor=hotel,
        end_anchor=hotel,
    )
    assert res.feasible is True
    assert res.stops == []
    assert res.dropped_pois == []
    assert res.return_leg is None
    assert res.total_transit_min == 0
    assert res.total_distance_m == 0


def test_single_poi_early_arrival_records_wait_minute_and_return_leg() -> None:
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=20)
    museum = _poi("MUSEUM", 116.42, 39.91, "09:30", "17:00", dur=120, priority=5)

    def fixed_dist(a: GroundedPOI, b: GroundedPOI) -> tuple[int, int]:
        if a.poi_id == b.poi_id:
            return 0, 0
        return 2500, 10

    res = solve_day_tsptw(
        pois=[museum],
        distance_fn=fixed_dist,
        start_minute=540,  # 09:00
        end_minute=1080,
        mode="driving",
        start_anchor=hotel,
        end_anchor=hotel,
        leg_source="amap_mcp",
    )
    assert res.feasible is True
    assert len(res.stops) == 1
    stop = res.stops[0]
    assert stop.arrival_minute == 550  # 09:10
    assert stop.wait_minute == 20  # wait until 09:30 (570)
    assert stop.departure_minute == 690  # 570 + 120
    assert stop.transit_from_prev is not None
    assert stop.transit_from_prev.from_poi_id == "HOTEL"
    assert stop.transit_from_prev.to_poi_id == "MUSEUM"
    assert stop.transit_from_prev.mode == "driving"
    assert stop.transit_from_prev.source == "amap_mcp"
    assert res.return_leg is not None
    assert res.return_leg.from_poi_id == "MUSEUM"
    assert res.return_leg.to_poi_id == "HOTEL"
    assert res.total_transit_min == 20
    assert res.total_distance_m == 5000
    assert res.dropped_pois == []


def test_exact_solver_minimizes_transit_plus_half_wait_across_pareto_paths() -> None:
    # 验证精确求解器综合最小化 transit + 0.5 * wait，而不是纯粹按最短下一站贪心
    # B 早开先游览后先去 C 再回 A（等 0 分钟，总成本 20）
    # 优于 B -> A -> C（在 A 等 10 分钟，总成本 25）
    a = _poi("A_CLOSE_WAIT", 116.40, 39.91, "10:00", "12:00", dur=30)
    b = _poi("B_EARLY", 116.41, 39.91, "09:00", "10:00", dur=40)
    c = _poi("C_LATE", 116.42, 39.91, "09:00", "18:00", dur=60)

    def dist_fn(u: GroundedPOI, v: GroundedPOI) -> tuple[int, int]:
        if u.poi_id == v.poi_id:
            return 0, 0
        return 1000, 10

    res = solve_day_tsptw(
        pois=[a, b, c],
        distance_fn=dist_fn,
        start_minute=540,
        end_minute=1080,
    )
    assert res.feasible is True
    assert [s.poi.poi_id for s in res.stops] == ["B_EARLY", "C_LATE", "A_CLOSE_WAIT"]
    assert res.total_transit_min == 20
    assert sum(s.wait_minute for s in res.stops) == 0


def test_pareto_frontier_retains_both_early_departure_and_low_transit_labels() -> None:
    # 验证同一 (mask={A, B, M}, last=M) 状态下，(dep 较晚, transit 更短) 与 (dep 更早, transit 稍长)
    # 互不支配：当 C 闭馆较早时，必须保留 (dep 更早, transit 稍长) 分支才能完成全集
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=20)
    a = _poi("A_LATE_OPEN", 116.41, 39.91, "09:40", "12:00", dur=20)
    b = _poi("B_OPEN", 116.42, 39.91, "09:00", "12:00", dur=20)
    m = _poi("M_HUB", 116.43, 39.91, "09:00", "12:00", dur=20)
    c = _poi("C_TIGHT_CLOSE", 116.44, 39.91, "10:00", "11:15", dur=30)

    edges = {
        ("HOTEL", "A_LATE_OPEN"): 5,
        ("HOTEL", "B_OPEN"): 20,
        ("HOTEL", "M_HUB"): 60,
        ("HOTEL", "C_TIGHT_CLOSE"): 60,
        ("A_LATE_OPEN", "B_OPEN"): 5,
        ("B_OPEN", "A_LATE_OPEN"): 0,
        ("A_LATE_OPEN", "M_HUB"): 8,
        ("B_OPEN", "M_HUB"): 5,
        ("M_HUB", "C_TIGHT_CLOSE"): 15,
    }

    def custom_dist(u: GroundedPOI, v: GroundedPOI) -> tuple[int, int]:
        if u.poi_id == v.poi_id:
            return 0, 0
        dur = edges.get((u.poi_id, v.poi_id), 80)
        return dur * 300, dur

    res = solve_day_tsptw(
        pois=[a, b, m, c],
        distance_fn=custom_dist,
        start_minute=540,
        end_minute=1080,
        start_anchor=hotel,
    )
    assert res.feasible is True
    assert [s.poi.poi_id for s in res.stops] == ["B_OPEN", "A_LATE_OPEN", "M_HUB", "C_TIGHT_CLOSE"]
    assert res.stops[-1].departure_minute <= c.open_window.close_minute


def test_no_anchors_sets_none_for_first_transit_and_return_leg() -> None:
    p1 = _poi("P1", 116.40, 39.91, "09:00", "18:00", dur=60)
    p2 = _poi("P2", 116.42, 39.92, "09:00", "18:00", dur=60)

    res = solve_day_tsptw(
        pois=[p1, p2],
        distance_fn=_euclid_dist,
        start_minute=540,
        end_minute=1080,
        mode="walking",
        leg_source="haversine_fallback",
    )
    assert res.feasible is True
    assert len(res.stops) == 2
    assert res.stops[0].transit_from_prev is None
    assert res.stops[1].transit_from_prev is not None
    assert res.stops[1].transit_from_prev.mode == "walking"
    assert res.stops[1].transit_from_prev.source == "haversine_fallback"
    assert res.return_leg is None


def test_infeasible_must_visit_marks_feasible_false_and_drops_conflict() -> None:
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=20)
    # 两个必去点都在同一窄早窗，无法同时完成
    m1 = _poi("MUST_A", 116.40, 39.92, "09:00", "11:00", dur=100, priority=5)
    m2 = _poi("MUST_B", 116.41, 39.92, "09:00", "11:00", dur=100, priority=5)
    opt = _poi("OPT_C", 116.42, 39.93, "12:00", "18:00", dur=60, priority=2)

    res = solve_day_tsptw(
        pois=[m1, m2, opt],
        distance_fn=_euclid_dist,
        start_minute=540,
        end_minute=1080,
        start_anchor=hotel,
        end_anchor=hotel,
        must_visit_ids={"MUST_A", "MUST_B"},
    )
    assert res.feasible is False
    kept_ids = {s.poi.poi_id for s in res.stops}
    dropped_ids = {p.poi_id for p in res.dropped_pois}
    assert len(kept_ids & {"MUST_A", "MUST_B"}) == 1
    assert len(dropped_ids & {"MUST_A", "MUST_B"}) == 1
    assert "OPT_C" in kept_ids


def test_unrelated_must_visit_id_not_in_day_pois_keeps_feasible_true() -> None:
    p1 = _poi("TODAY_1", 116.40, 39.91, "09:00", "18:00", dur=90)
    res = solve_day_tsptw(
        pois=[p1],
        distance_fn=_euclid_dist,
        start_minute=540,
        end_minute=1080,
        must_visit_ids={"OTHER_DAY_MUST"},
    )
    assert res.feasible is True
    assert [s.poi.poi_id for s in res.stops] == ["TODAY_1"]
    assert res.dropped_pois == []


def test_infeasible_non_must_visit_maximizes_priority_subset() -> None:
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=20)
    high = _poi("HIGH_4", 116.40, 39.92, "09:00", "18:00", dur=180, priority=4)
    low = _poi("LOW_1", 116.41, 39.92, "09:00", "18:00", dur=180, priority=1)

    res = solve_day_tsptw(
        pois=[low, high],
        distance_fn=_euclid_dist,
        start_minute=540,
        end_minute=780,  # 仅够玩 1 个 180 min 景点加往返酒店
        start_anchor=hotel,
        end_anchor=hotel,
    )
    assert res.feasible is True
    assert [s.poi.poi_id for s in res.stops] == ["HIGH_4"]
    assert [p.poi_id for p in res.dropped_pois] == ["LOW_1"]


def test_exact_ten_pois_boundary_completes_under_100ms() -> None:
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=20)
    pois = [
        _poi(
            f"P{i}",
            116.36 + (i % 5) * 0.015,
            39.90 + (i // 5) * 0.02,
            "08:30",
            "21:30",
            dur=45,
            priority=3,
        )
        for i in range(10)
    ]
    t0 = time.perf_counter()
    res = solve_day_tsptw(
        pois=pois,
        distance_fn=_euclid_dist,
        start_minute=540,
        end_minute=1320,
        start_anchor=hotel,
        end_anchor=hotel,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert res.feasible is True
    assert len(res.stops) == 10
    assert res.dropped_pois == []
    assert elapsed_ms < 100.0


def test_large_point_set_with_cutoff_preserves_must_visit_and_respects_hub() -> None:
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=20)
    hub = _poi("HUB", 116.38, 39.86, "00:00", "23:59", dur=20)
    pois = [
        _poi(
            f"OPT_{i}",
            116.36 + i * 0.01,
            39.91,
            "09:00",
            "20:00",
            dur=60,
            priority=1 + (i % 3),
        )
        for i in range(11)
    ]
    must_poi = _poi("MUST_FINAL", 116.42, 39.92, "09:00", "18:00", dur=90, priority=5)
    all_pois = [*pois, must_poi]

    res = solve_day_tsptw(
        pois=all_pois,
        distance_fn=_euclid_dist,
        start_minute=540,
        end_minute=870,  # 只有 330 分钟可用，必定要丢掉大多数点
        start_anchor=hotel,
        end_anchor=hub,
        must_visit_ids={"MUST_FINAL"},
    )
    assert res.feasible is True
    kept_ids = {s.poi.poi_id for s in res.stops}
    assert "MUST_FINAL" in kept_ids
    assert len(res.dropped_pois) > 0
    assert len(res.stops) + len(res.dropped_pois) == len(all_pois)
    assert res.return_leg is not None
    assert res.stops[-1].departure_minute + res.return_leg.duration_min <= 870
    for stop in res.stops:
        assert stop.arrival_minute >= 540
        assert stop.departure_minute <= stop.poi.open_window.close_minute


def test_all_pois_infeasible_returns_empty_stops_and_feasible_false() -> None:
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=20)
    p1 = _poi("EARLY_CLOSE", 116.40, 39.92, "08:00", "09:15", dur=60)
    p2 = _poi("TOO_LONG", 116.41, 39.92, "09:00", "12:00", dur=200)

    res = solve_day_tsptw(
        pois=[p1, p2],
        distance_fn=_euclid_dist,
        start_minute=540,  # 09:00
        end_minute=660,  # 11:00
        start_anchor=hotel,
        end_anchor=hotel,
    )
    assert res.feasible is False
    assert res.stops == []
    assert res.return_leg is None
    assert res.total_transit_min == 0
    assert res.total_distance_m == 0
    assert [p.poi_id for p in res.dropped_pois] == ["EARLY_CLOSE", "TOO_LONG"]


def test_exact_solver_matches_bruteforce_oracle_on_random_asymmetric_instances() -> None:
    rng = random.Random(20261204)
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=20)
    hub = _poi("HUB", 116.44, 39.88, "00:00", "23:59", dur=20)

    for trial in range(15):
        n = 5 if trial % 2 == 0 else 6
        pois: list[GroundedPOI] = []
        for idx in range(n):
            open_m = rng.choice([510, 540, 570, 600, 660])
            close_m = open_m + rng.choice([90, 150, 240, 360])
            dur = rng.choice([30, 45, 60, 90])
            prio = rng.randint(1, 5)
            pois.append(
                GroundedPOI(
                    poi_id=f"T{trial}_{idx}",
                    name=f"T{trial}_{idx}",
                    city="北京",
                    location=GeoPoint(lng=116.38 + idx * 0.01, lat=39.90 + (idx % 3) * 0.01),
                    open_window=TimeWindow(open_minute=open_m, close_minute=min(1380, close_m)),
                    suggested_duration_min=dur,
                    priority=prio,
                )
            )

        # 生成确定性的非对称交通矩阵（刻意包含非三角不等式边界）
        nodes = [hotel, *pois, hub]
        matrix: dict[tuple[str, str], tuple[int, int]] = {}
        for u in nodes:
            for v in nodes:
                if u.poi_id == v.poi_id:
                    matrix[(u.poi_id, v.poi_id)] = (0, 0)
                else:
                    d_min = rng.randint(3, 25)
                    matrix[(u.poi_id, v.poi_id)] = (d_min * 350, d_min)

        def matrix_dist(
            a: GroundedPOI,
            b: GroundedPOI,
            mat: dict[tuple[str, str], tuple[int, int]] = matrix,
        ) -> tuple[int, int]:
            return mat[(a.poi_id, b.poi_id)]

        must_ids = {pois[0].poi_id} if trial % 3 == 0 else set()
        start_m = 540
        end_m = 900 if trial % 4 == 0 else 1020
        end_anchor = hub if trial % 2 == 1 else hotel

        res = solve_day_tsptw(
            pois=pois,
            distance_fn=matrix_dist,
            start_minute=start_m,
            end_minute=end_m,
            start_anchor=hotel,
            end_anchor=end_anchor,
            must_visit_ids=must_ids,
        )

        # 暴力枚举所有子集与排列作为 Oracle
        best_oracle: tuple[int, int, int, int, int] | None = None
        for size in range(1, n + 1):
            for perm in itertools.permutations(pois, size):
                cur_t = start_m
                prev = hotel
                transit = 0
                wait_sum = 0
                dist_sum = 0
                ok = True
                for p in perm:
                    dm, dmin = matrix[(prev.poi_id, p.poi_id)]
                    arr = cur_t + dmin
                    w = max(0, p.open_window.open_minute - arr)
                    dep = arr + w + p.suggested_duration_min
                    if dep > p.open_window.close_minute or dep > end_m:
                        ok = False
                        break
                    transit += dmin
                    wait_sum += w
                    dist_sum += dm
                    cur_t = dep
                    prev = p
                if not ok:
                    continue
                rm, rmin = matrix[(prev.poi_id, end_anchor.poi_id)]
                if cur_t + rmin > end_m:
                    continue
                transit += rmin
                dist_sum += rm
                cost_x2 = 2 * transit + wait_sum
                must_cnt = sum(1 for p in perm if p.poi_id in must_ids)
                prio_sum = sum(p.priority for p in perm)
                score = (must_cnt, prio_sum, size, -cost_x2, -dist_sum)
                if best_oracle is None or score > best_oracle:
                    best_oracle = score

        if best_oracle is None:
            assert res.stops == []
            assert res.feasible is False
        else:
            actual_must = sum(1 for s in res.stops if s.poi.poi_id in must_ids)
            actual_prio = sum(s.poi.priority for s in res.stops)
            actual_wait = sum(s.wait_minute for s in res.stops)
            actual_cost_x2 = 2 * res.total_transit_min + actual_wait
            actual_score = (
                actual_must,
                actual_prio,
                len(res.stops),
                -actual_cost_x2,
                -res.total_distance_m,
            )
            assert actual_score == best_oracle
            assert res.feasible is (actual_must == len(must_ids))


def test_exact_solver_multihop_non_metric_exit_bound_matches_bruteforce_oracle() -> None:
    # 非三角不等式回归测试：P1 到 HUB 直达耗时 100 且任意 1 跳也 >= 121，
    # 但多跳 P1->P2->P3->P4->HUB 仅需 1+20+1+20+1+20+1 = 64 分钟；
    # 同时启发式会停在次优全集局部最优 [P4, P1, P2, P3, P0] (total_transit=19)，
    # 若 min_exit_dur 仅算 0/1 跳就会误剪最优前缀 HOTEL->P0->P1 (total_transit=6)。
    hotel = _poi("HOTEL", 116.40, 39.91, "00:00", "23:59", dur=20)
    hub = _poi("HUB", 116.44, 39.88, "00:00", "23:59", dur=20)
    pois = [
        _poi("P0", 116.40, 39.91, "09:00", "23:59", dur=20, priority=4),
        _poi("P1", 116.41, 39.91, "09:00", "23:59", dur=20, priority=2),
        _poi("P2", 116.42, 39.91, "09:00", "23:59", dur=20, priority=1),
        _poi("P3", 116.43, 39.91, "09:00", "23:59", dur=20, priority=3),
        _poi("P4", 116.44, 39.91, "09:00", "23:59", dur=20, priority=5),
    ]
    edge_durs: dict[tuple[str, str], int] = {
        # 最优链：HOTEL -> P0 -> P1 -> P2 -> P3 -> P4 -> HUB (总通勤 6)
        ("HOTEL", "P0"): 1,
        ("P0", "P1"): 1,
        ("P1", "P2"): 1,
        ("P2", "P3"): 1,
        ("P3", "P4"): 1,
        ("P4", "HUB"): 1,
        # 次优可插入链：最终停在 [P4, P1, P2, P3, P0] (总通勤 19)
        ("HOTEL", "P4"): 4,
        ("P4", "P0"): 4,
        ("P4", "P3"): 4,
        ("P3", "P0"): 4,
        ("P4", "P1"): 4,
        ("P1", "P3"): 4,
        ("P4", "P2"): 4,
        ("P2", "P1"): 4,
        ("P0", "HUB"): 5,
    }

    def non_metric_dist(a: GroundedPOI, b: GroundedPOI) -> tuple[int, int]:
        if a.poi_id == b.poi_id:
            return 0, 0
        dur = edge_durs.get((a.poi_id, b.poi_id), 100)
        return dur * 300, dur

    start_m = 540
    end_m = 670  # 582 + 64 = 646 <= 670，但 582 + 100 = 682 > 670
    res = solve_day_tsptw(
        pois=pois,
        distance_fn=non_metric_dist,
        start_minute=start_m,
        end_minute=end_m,
        start_anchor=hotel,
        end_anchor=hub,
    )

    # 暴力枚举全部排列作为 Oracle
    best_transit: int | None = None
    best_order: list[str] | None = None
    for perm in itertools.permutations(pois):
        cur_t = start_m
        prev = hotel
        transit = 0
        ok = True
        for p in perm:
            _, dmin = non_metric_dist(prev, p)
            dep = max(cur_t + dmin, p.open_window.open_minute) + p.suggested_duration_min
            if dep > p.open_window.close_minute or dep > end_m:
                ok = False
                break
            transit += dmin
            cur_t = dep
            prev = p
        if not ok:
            continue
        _, rmin = non_metric_dist(prev, hub)
        if cur_t + rmin > end_m:
            continue
        transit += rmin
        if best_transit is None or transit < best_transit:
            best_transit = transit
            best_order = [p.poi_id for p in perm]

    assert best_transit == 6
    assert best_order == ["P0", "P1", "P2", "P3", "P4"]
    assert res.feasible is True
    assert res.total_transit_min == best_transit
    assert [s.poi.poi_id for s in res.stops] == best_order
