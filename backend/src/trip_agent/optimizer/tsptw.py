"""Exact Branch-and-Bound / Pareto DP TSPTW solver with >10 heuristic and return-hub cutoff."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from trip_agent.schemas import GroundedPOI, ScheduledStop, TransitLeg, TransportMode

DistanceFn = Callable[[GroundedPOI, GroundedPOI], tuple[int, int]]

_EXACT_MAX_POIS = 10
_MAX_DAY_MINUTE = 1440
_HEURISTIC_LOCAL_ITERS = 40
_INF = 10**12


@dataclass
class DayScheduleResult:
    """Single-day TSPTW scheduling outcome."""

    stops: list[ScheduledStop]
    total_transit_min: int
    total_distance_m: int
    return_leg: TransitLeg | None
    feasible: bool
    dropped_pois: list[GroundedPOI]


@dataclass(frozen=True)
class _TravelContext:
    """Precomputed primitive arrays for fast inner-loop TSPTW evaluation."""

    pois: list[GroundedPOI]
    n: int
    open_min: list[int]
    close_min: list[int]
    visit_dur: list[int]
    priority: list[int]
    is_must: list[bool]
    dist_m: list[list[int]]
    dur_min: list[list[int]]
    start_dist_m: list[int]
    start_dur_min: list[int]
    end_dist_m: list[int]
    end_dur_min: list[int]
    start_minute: int
    effective_end: int
    has_start: bool
    has_end: bool
    mode: TransportMode
    leg_source: Literal["amap_mcp", "mock", "haversine_fallback"]
    start_anchor: GroundedPOI | None
    end_anchor: GroundedPOI | None


# Label tuple: (departure_minute, transit_min, distance_m, node_idx, parent_label)
_Label = tuple[int, int, int, int, Any]


def _safe_measure(distance_fn: DistanceFn, a: GroundedPOI, b: GroundedPOI) -> tuple[int, int]:
    if a is b:
        return 0, 0
    dist_m, dur_min = distance_fn(a, b)
    return max(0, int(dist_m)), max(0, int(dur_min))


def _build_context(
    pois: list[GroundedPOI],
    distance_fn: DistanceFn,
    start_minute: int,
    end_minute: int,
    mode: TransportMode,
    start_anchor: GroundedPOI | None,
    end_anchor: GroundedPOI | None,
    leg_source: Literal["amap_mcp", "mock", "haversine_fallback"],
    must_visit_ids: set[str] | None,
) -> _TravelContext:
    n = len(pois)
    must_set = must_visit_ids or set()
    open_min = [p.open_window.open_minute for p in pois]
    close_min = [p.open_window.close_minute for p in pois]
    visit_dur = [p.suggested_duration_min for p in pois]
    priority = [p.priority for p in pois]
    is_must = [p.poi_id in must_set for p in pois]

    dist_m = [[0] * n for _ in range(n)]
    dur_min = [[0] * n for _ in range(n)]
    for i in range(n):
        pi = pois[i]
        for j in range(n):
            if i == j:
                continue
            d_m, d_min = _safe_measure(distance_fn, pi, pois[j])
            dist_m[i][j] = d_m
            dur_min[i][j] = d_min

    start_dist_m = [0] * n
    start_dur_min = [0] * n
    if start_anchor is not None:
        for i in range(n):
            d_m, d_min = _safe_measure(distance_fn, start_anchor, pois[i])
            start_dist_m[i] = d_m
            start_dur_min[i] = d_min

    end_dist_m = [0] * n
    end_dur_min = [0] * n
    if end_anchor is not None:
        for i in range(n):
            d_m, d_min = _safe_measure(distance_fn, pois[i], end_anchor)
            end_dist_m[i] = d_m
            end_dur_min[i] = d_min

    return _TravelContext(
        pois=pois,
        n=n,
        open_min=open_min,
        close_min=close_min,
        visit_dur=visit_dur,
        priority=priority,
        is_must=is_must,
        dist_m=dist_m,
        dur_min=dur_min,
        start_dist_m=start_dist_m,
        start_dur_min=start_dur_min,
        end_dist_m=end_dist_m,
        end_dur_min=end_dur_min,
        start_minute=start_minute,
        effective_end=min(end_minute, _MAX_DAY_MINUTE),
        has_start=start_anchor is not None,
        has_end=end_anchor is not None,
        mode=mode,
        leg_source=leg_source,
        start_anchor=start_anchor,
        end_anchor=end_anchor,
    )


def _evaluate_route(ctx: _TravelContext, route: Sequence[int]) -> tuple[bool, int, int, int, int]:
    """Evaluate a route and return (feasible, cost_x2, total_transit, total_dist, final_dep)."""
    if not route:
        return True, 0, 0, 0, ctx.start_minute

    if ctx.start_minute < 0 or ctx.start_minute > ctx.effective_end:
        return False, _INF, _INF, _INF, _INF

    open_min = ctx.open_min
    close_min = ctx.close_min
    visit_dur = ctx.visit_dur
    dur_min = ctx.dur_min
    dist_m = ctx.dist_m
    eff_end = ctx.effective_end

    first = route[0]
    if ctx.has_start:
        t_dur = ctx.start_dur_min[first]
        t_dist = ctx.start_dist_m[first]
    else:
        t_dur = 0
        t_dist = 0

    arr = ctx.start_minute + t_dur
    wait = open_min[first] - arr if arr < open_min[first] else 0
    dep = arr + wait + visit_dur[first]
    if dep > close_min[first] or dep > eff_end:
        return False, _INF, _INF, _INF, _INF

    total_transit = t_dur
    total_wait = wait
    total_dist = t_dist
    prev = first

    for idx in range(1, len(route)):
        curr = route[idx]
        leg_dur = dur_min[prev][curr]
        leg_dist = dist_m[prev][curr]
        arr = dep + leg_dur
        wait = open_min[curr] - arr if arr < open_min[curr] else 0
        dep = arr + wait + visit_dur[curr]
        if dep > close_min[curr] or dep > eff_end:
            return False, _INF, _INF, _INF, _INF
        total_transit += leg_dur
        total_wait += wait
        total_dist += leg_dist
        prev = curr

    final_dep = dep
    if ctx.has_end:
        ret_dur = ctx.end_dur_min[prev]
        ret_dist = ctx.end_dist_m[prev]
        if dep + ret_dur > eff_end:
            return False, _INF, _INF, _INF, _INF
        total_transit += ret_dur
        total_dist += ret_dist
        final_dep = dep + ret_dur

    cost_x2 = 2 * total_transit + total_wait
    return True, cost_x2, total_transit, total_dist, final_dep


def _build_result(ctx: _TravelContext, route: list[int]) -> DayScheduleResult:
    """Construct full DayScheduleResult with ScheduledStop and TransitLeg models."""
    if not route:
        return DayScheduleResult(
            stops=[],
            total_transit_min=0,
            total_distance_m=0,
            return_leg=None,
            feasible=(ctx.n == 0),
            dropped_pois=list(ctx.pois),
        )

    stops: list[ScheduledStop] = []
    total_transit_min = 0
    total_distance_m = 0
    cur_time = ctx.start_minute

    for step_idx, node_idx in enumerate(route):
        poi = ctx.pois[node_idx]
        leg: TransitLeg | None = None

        if step_idx == 0:
            if ctx.start_anchor is not None:
                d_m = ctx.start_dist_m[node_idx]
                d_min = ctx.start_dur_min[node_idx]
                leg = TransitLeg(
                    from_poi_id=ctx.start_anchor.poi_id,
                    to_poi_id=poi.poi_id,
                    mode=ctx.mode,
                    distance_m=d_m,
                    duration_min=d_min,
                    source=ctx.leg_source,
                )
                cur_time += d_min
                total_transit_min += d_min
                total_distance_m += d_m
        else:
            prev_idx = route[step_idx - 1]
            d_m = ctx.dist_m[prev_idx][node_idx]
            d_min = ctx.dur_min[prev_idx][node_idx]
            leg = TransitLeg(
                from_poi_id=ctx.pois[prev_idx].poi_id,
                to_poi_id=poi.poi_id,
                mode=ctx.mode,
                distance_m=d_m,
                duration_min=d_min,
                source=ctx.leg_source,
            )
            cur_time += d_min
            total_transit_min += d_min
            total_distance_m += d_m

        arrival = cur_time
        wait = max(0, ctx.open_min[node_idx] - arrival)
        departure = arrival + wait + ctx.visit_dur[node_idx]
        stops.append(
            ScheduledStop(
                poi=poi,
                arrival_minute=arrival,
                departure_minute=departure,
                wait_minute=wait,
                transit_from_prev=leg,
            )
        )
        cur_time = departure

    return_leg: TransitLeg | None = None
    if ctx.end_anchor is not None:
        last_idx = route[-1]
        r_m = ctx.end_dist_m[last_idx]
        r_min = ctx.end_dur_min[last_idx]
        return_leg = TransitLeg(
            from_poi_id=ctx.pois[last_idx].poi_id,
            to_poi_id=ctx.end_anchor.poi_id,
            mode=ctx.mode,
            distance_m=r_m,
            duration_min=r_min,
            source=ctx.leg_source,
        )
        total_transit_min += r_min
        total_distance_m += r_m

    kept = set(route)
    dropped_pois = [ctx.pois[i] for i in range(ctx.n) if i not in kept]
    must_dropped = any(ctx.is_must[i] for i in range(ctx.n) if i not in kept)
    return DayScheduleResult(
        stops=stops,
        total_transit_min=total_transit_min,
        total_distance_m=total_distance_m,
        return_leg=return_leg,
        feasible=not must_dropped,
        dropped_pois=dropped_pois,
    )


def _greedy_insert_candidates(
    ctx: _TravelContext,
    route: list[int],
    candidates: list[int],
) -> tuple[list[int], list[int]]:
    """Greedily insert each candidate at its minimum-cost feasible position."""
    unplaced: list[int] = []
    for cand in candidates:
        best_key: tuple[int, int, int, int] | None = None
        best_pos = -1
        for pos in range(len(route) + 1):
            trial = [*route[:pos], cand, *route[pos:]]
            ok, cost_x2, _, t_dist, final_dep = _evaluate_route(ctx, trial)
            if not ok:
                continue
            cand_key = (cost_x2, t_dist, final_dep, pos)
            if best_key is None or cand_key < best_key:
                best_key = cand_key
                best_pos = pos
        if best_pos >= 0:
            route.insert(best_pos, cand)
        else:
            unplaced.append(cand)
    return route, unplaced


def _improve_route_local(ctx: _TravelContext, route: list[int]) -> list[int]:
    """Run 2-opt segment reversals and 1-node relocations preserving feasibility."""
    k = len(route)
    if k < 2:
        return route

    _, best_cost_x2, _, best_dist, best_final = _evaluate_route(ctx, route)
    best_key = (best_cost_x2, best_dist, best_final)
    current = list(route)

    for _ in range(_HEURISTIC_LOCAL_ITERS):
        improved = False

        # 2-opt segment reversal
        best_trial: list[int] | None = None
        best_trial_key = best_key
        for i in range(k - 1):
            for j in range(i + 1, k):
                trial = [*current[:i], *reversed(current[i : j + 1]), *current[j + 1 :]]
                ok, cost_x2, _, t_dist, final_dep = _evaluate_route(ctx, trial)
                if not ok:
                    continue
                t_key = (cost_x2, t_dist, final_dep)
                if t_key < best_trial_key:
                    best_trial_key = t_key
                    best_trial = trial

        # 1-node relocation (helps asymmetrically constrained time windows)
        for src in range(k):
            node = current[src]
            without = [*current[:src], *current[src + 1 :]]
            for dst in range(k):
                if dst == src:
                    continue
                trial = [*without[:dst], node, *without[dst:]]
                ok, cost_x2, _, t_dist, final_dep = _evaluate_route(ctx, trial)
                if not ok:
                    continue
                t_key = (cost_x2, t_dist, final_dep)
                if t_key < best_trial_key:
                    best_trial_key = t_key
                    best_trial = trial

        if best_trial is not None:
            current = best_trial
            best_key = best_trial_key
            improved = True

        if not improved:
            break

    return current


def _solve_heuristic(ctx: _TravelContext) -> list[int]:
    """Time-window-aware greedy insertion + 2-opt/relocate local search."""
    if ctx.n == 0 or ctx.start_minute < 0 or ctx.start_minute > ctx.effective_end:
        return []

    def _sort_key(idx: int) -> tuple[bool, int, int, int, int, int]:
        slack = ctx.close_min[idx] - ctx.open_min[idx] - ctx.visit_dur[idx]
        return (
            not ctx.is_must[idx],
            -ctx.priority[idx],
            slack,
            ctx.close_min[idx],
            ctx.open_min[idx],
            idx,
        )

    ordered = sorted(range(ctx.n), key=_sort_key)
    must_nodes = [i for i in ordered if ctx.is_must[i]]
    opt_nodes = [i for i in ordered if not ctx.is_must[i]]

    route: list[int] = []
    unplaced: list[int] = []

    if must_nodes:
        route, unplaced_must = _greedy_insert_candidates(ctx, route, must_nodes)
        route = _improve_route_local(ctx, route)
        if unplaced_must:
            route, unplaced_must = _greedy_insert_candidates(ctx, route, unplaced_must)
            route = _improve_route_local(ctx, route)
            unplaced.extend(unplaced_must)

    if opt_nodes:
        route, unplaced_opt = _greedy_insert_candidates(ctx, route, opt_nodes)
        route = _improve_route_local(ctx, route)
        if unplaced_opt:
            route, unplaced_opt = _greedy_insert_candidates(ctx, route, unplaced_opt)
            route = _improve_route_local(ctx, route)
            unplaced.extend(unplaced_opt)

    if unplaced and route:
        unplaced.sort(key=_sort_key)
        route, _ = _greedy_insert_candidates(ctx, route, unplaced)
        route = _improve_route_local(ctx, route)

    return route


def _insert_pareto(frontier: list[_Label], candidate: _Label) -> None:
    """Maintain non-dominated (dep, transit, dist) labels for a (mask, last) state."""
    c_dep, c_transit, c_dist, _, _ = candidate
    for lbl in frontier:
        if lbl[0] <= c_dep and lbl[1] <= c_transit and lbl[2] <= c_dist:
            return
    kept = [
        lbl
        for lbl in frontier
        if not (c_dep <= lbl[0] and c_transit <= lbl[1] and c_dist <= lbl[2])
    ]
    kept.append(candidate)
    frontier[:] = kept


def _trace_route(label: _Label) -> list[int]:
    route: list[int] = []
    cur: _Label | None = label
    while cur is not None:
        route.append(cur[3])
        cur = cur[4]
    route.reverse()
    return route


@dataclass(frozen=True)
class _MaskMeta:
    sum_dur: list[int]
    must_cnt: list[int]
    sum_prio: list[int]
    popcnt: list[int]


def _precompute_mask_meta(ctx: _TravelContext) -> _MaskMeta:
    num_masks = 1 << ctx.n
    sum_dur = [0] * num_masks
    must_cnt = [0] * num_masks
    sum_prio = [0] * num_masks
    popcnt = [0] * num_masks
    for m in range(1, num_masks):
        lsb = m & -m
        bit_idx = lsb.bit_length() - 1
        prev_m = m ^ lsb
        sum_dur[m] = sum_dur[prev_m] + ctx.visit_dur[bit_idx]
        must_cnt[m] = must_cnt[prev_m] + (1 if ctx.is_must[bit_idx] else 0)
        sum_prio[m] = sum_prio[prev_m] + ctx.priority[bit_idx]
        popcnt[m] = popcnt[prev_m] + 1
    return _MaskMeta(sum_dur=sum_dur, must_cnt=must_cnt, sum_prio=sum_prio, popcnt=popcnt)


def _precompute_edge_lower_bounds(
    ctx: _TravelContext,
) -> tuple[list[int], list[int], list[int]]:
    n = ctx.n
    min_in_dur = [0] * n
    min_in_dist = [0] * n
    for u in range(n):
        in_durs = [ctx.dur_min[p][u] for p in range(n) if p != u]
        in_dists = [ctx.dist_m[p][u] for p in range(n) if p != u]
        min_in_dur[u] = min(in_durs) if in_durs else 0
        min_in_dist[u] = min(in_dists) if in_dists else 0

    if not ctx.has_end:
        return min_in_dur, min_in_dist, [0] * n

    # Multi-hop backward Bellman-Ford from end_anchor:
    # admissible lower bound on any non-negative graph
    min_exit_dur = list(ctx.end_dur_min)
    for _ in range(max(0, n - 1)):
        updated = False
        for u in range(n):
            for v in range(n):
                if v == u:
                    continue
                cand = ctx.dur_min[u][v] + ctx.visit_dur[v] + min_exit_dur[v]
                if cand < min_exit_dur[u]:
                    min_exit_dur[u] = cand
                    updated = True
        if not updated:
            break

    return min_in_dur, min_in_dist, min_exit_dur


def _seed_full_incumbent(
    ctx: _TravelContext,
) -> tuple[list[int] | None, int, int, int]:
    heur_route = _solve_heuristic(ctx)
    if len(heur_route) == ctx.n:
        ok, cost_x2, _, t_dist, final_dep = _evaluate_route(ctx, heur_route)
        if ok:
            return heur_route, cost_x2, t_dist, final_dep
    return None, _INF, _INF, _INF


def _select_best_full_route(
    ctx: _TravelContext,
    dp_full: list[list[_Label]],
    all_sum_dur: int,
    inc_route: list[int] | None,
    inc_cost_x2: int,
    inc_dist: int,
    inc_final: int,
) -> list[int] | None:
    best_route = inc_route
    best_key = (inc_cost_x2, inc_dist, inc_final)
    for last in range(ctx.n):
        ret_d = ctx.end_dur_min[last] if ctx.has_end else 0
        ret_m = ctx.end_dist_m[last] if ctx.has_end else 0
        for lbl in dp_full[last]:
            dep, transit, dist, _, _ = lbl
            final_dep = dep + ret_d
            if final_dep > ctx.effective_end:
                continue
            total_transit = transit + ret_d
            total_dist = dist + ret_m
            cost_x2 = total_transit + final_dep - ctx.start_minute - all_sum_dur
            cand_key = (cost_x2, total_dist, final_dep)
            if best_route is None or cand_key < best_key:
                best_route = _trace_route(lbl)
                best_key = cand_key
            elif cand_key == best_key:
                traced = _trace_route(lbl)
                if tuple(traced) < tuple(best_route):
                    best_route = traced
    return best_route


def _select_best_subset_route(
    ctx: _TravelContext,
    dp: list[list[list[_Label]]],
    meta: _MaskMeta,
    full_mask: int,
) -> list[int]:
    best_score: tuple[int, int, int, int, int, int] | None = None
    best_route: list[int] = []
    for mask in range(1, full_mask):
        m_must = meta.must_cnt[mask]
        m_prio = meta.sum_prio[mask]
        m_cnt = meta.popcnt[mask]
        m_dur = meta.sum_dur[mask]
        row = dp[mask]
        for last in range(ctx.n):
            labels = row[last]
            if not labels:
                continue
            ret_d = ctx.end_dur_min[last] if ctx.has_end else 0
            ret_m = ctx.end_dist_m[last] if ctx.has_end else 0
            for lbl in labels:
                dep, transit, dist, _, _ = lbl
                final_dep = dep + ret_d
                if final_dep > ctx.effective_end:
                    continue
                total_transit = transit + ret_d
                total_dist = dist + ret_m
                cost_x2 = total_transit + final_dep - ctx.start_minute - m_dur
                score = (m_must, m_prio, m_cnt, -cost_x2, -total_dist, -final_dep)
                if best_score is None or score > best_score:
                    best_score = score
                    best_route = _trace_route(lbl)
                elif score == best_score:
                    traced = _trace_route(lbl)
                    if tuple(traced) < tuple(best_route):
                        best_route = traced
    return best_route


def _solve_exact(ctx: _TravelContext) -> list[int]:
    """Exact Pareto-DP Branch-and-Bound solver for m <= 10 POIs."""
    n = ctx.n
    if n == 0 or ctx.start_minute < 0 or ctx.start_minute > ctx.effective_end:
        return []

    full_mask = (1 << n) - 1
    meta = _precompute_mask_meta(ctx)
    min_in_dur, min_in_dist, min_exit_dur = _precompute_edge_lower_bounds(ctx)
    best_full_route, best_cost_x2, best_dist, best_final = _seed_full_incumbent(ctx)

    dp: list[list[list[_Label]]] = [[[] for _ in range(n)] for _ in range(1 << n)]
    for i in range(n):
        t0 = ctx.start_dur_min[i] if ctx.has_start else 0
        d0 = ctx.start_dist_m[i] if ctx.has_start else 0
        arr = ctx.start_minute + t0
        wait = ctx.open_min[i] - arr if arr < ctx.open_min[i] else 0
        dep = arr + wait + ctx.visit_dur[i]
        if dep <= ctx.close_min[i] and dep <= ctx.effective_end:
            dp[1 << i][i].append((dep, t0, d0, i, None))

    open_min = ctx.open_min
    close_min = ctx.close_min
    visit_dur = ctx.visit_dur
    dur_min = ctx.dur_min
    dist_m = ctx.dist_m
    eff_end = ctx.effective_end
    all_sum_dur = meta.sum_dur[full_mask]
    has_incumbent = best_full_route is not None

    for mask in range(1, full_mask):
        rem_mask = full_mask ^ mask
        rem_nodes: list[int] = []
        tmp = rem_mask
        while tmp:
            lsb = tmp & -tmp
            rem_nodes.append(lsb.bit_length() - 1)
            tmp ^= lsb

        rem_sum_dur = meta.sum_dur[rem_mask]
        lb_end_dur = min(ctx.end_dur_min[u] for u in rem_nodes) if ctx.has_end else 0
        lb_end_dist = min(ctx.end_dist_m[u] for u in rem_nodes) if ctx.has_end else 0
        lb_rem_dur_total = sum(min_in_dur[u] for u in rem_nodes) + lb_end_dur
        lb_rem_dist_total = sum(min_in_dist[u] for u in rem_nodes) + lb_end_dist

        row = dp[mask]
        for last in range(n):
            labels = row[last]
            if not labels:
                continue
            dur_row = dur_min[last]
            dist_row = dist_m[last]

            for lbl in labels:
                dep, transit, dist, _, _ = lbl
                if has_incumbent:
                    lb_transit = transit + lb_rem_dur_total
                    lb_final = dep + rem_sum_dur + lb_rem_dur_total
                    lb_cost_x2 = lb_transit + lb_final - ctx.start_minute - all_sum_dur
                    if lb_cost_x2 > best_cost_x2:
                        continue
                    if lb_cost_x2 == best_cost_x2 and (dist + lb_rem_dist_total) >= best_dist:
                        continue
                    pruned = False
                    for u in rem_nodes:
                        arr_u = dep + min(min_in_dur[u], dur_row[u])
                        dep_u = max(arr_u, open_min[u]) + visit_dur[u]
                        if dep_u > close_min[u] or dep_u + min_exit_dur[u] > eff_end:
                            pruned = True
                            break
                    if pruned:
                        continue

                for v in rem_nodes:
                    dep_v = max(dep + dur_row[v], open_min[v]) + visit_dur[v]
                    if dep_v > close_min[v] or dep_v > eff_end:
                        continue
                    new_lbl: _Label = (dep_v, transit + dur_row[v], dist + dist_row[v], v, lbl)
                    _insert_pareto(dp[mask | (1 << v)][v], new_lbl)

    resolved_full = _select_best_full_route(
        ctx, dp[full_mask], all_sum_dur, best_full_route, best_cost_x2, best_dist, best_final
    )
    if resolved_full is not None:
        return resolved_full
    return _select_best_subset_route(ctx, dp, meta, full_mask)


def solve_day_tsptw(
    pois: list[GroundedPOI],
    distance_fn: DistanceFn,
    start_minute: int,
    end_minute: int,
    mode: TransportMode = "transit",
    start_anchor: GroundedPOI | None = None,
    end_anchor: GroundedPOI | None = None,
    leg_source: Literal["amap_mcp", "mock", "haversine_fallback"] = "mock",
    must_visit_ids: set[str] | None = None,
) -> DayScheduleResult:
    """Solve single-day TSPTW minimizing ``total_transit_min + 0.5 * total_wait_min``.

    Uses exact Pareto-DP Branch-and-Bound for ``m <= 10`` POIs (degrading cleanly to
    the best feasible subset prioritizing ``must_visit_ids`` and higher ``priority`` when
    the full set cannot fit), and time-window-aware greedy insertion + 2-opt/relocate
    local search for ``m > 10``.
    """
    if not pois:
        return DayScheduleResult(
            stops=[],
            total_transit_min=0,
            total_distance_m=0,
            return_leg=None,
            feasible=True,
            dropped_pois=[],
        )

    ctx = _build_context(
        pois=pois,
        distance_fn=distance_fn,
        start_minute=start_minute,
        end_minute=end_minute,
        mode=mode,
        start_anchor=start_anchor,
        end_anchor=end_anchor,
        leg_source=leg_source,
        must_visit_ids=must_visit_ids,
    )

    if ctx.n <= _EXACT_MAX_POIS:
        route = _solve_exact(ctx)
    else:
        route = _solve_heuristic(ctx)

    return _build_result(ctx, route)
