"""Constraint-aware capacitated balanced K-Medoids day clustering with 2-Swap repair."""

from __future__ import annotations

from dataclasses import dataclass

from trip_agent.schemas import GroundedPOI, PaceMode

PACE_CAPACITY_MIN: dict[PaceMode, int] = {
    "relaxed": 330,
    "balanced": 420,
    "intensive": 510,
}

_DEFAULT_DAY_START_MIN = 540
_DEFAULT_DAY_END_MIN = 1260
_SHORT_DAY_USABLE_RATIO = 0.75
_MIN_SHORT_DAY_CAP_MIN = 60

_ROAD_DETOUR_FACTOR = 1.28
_CITY_AVG_SPEED_KMH = 18.0
_MIN_HAVERSINE_KM = 0.05

_PENALTY_CLOSED = 100_000.0
_PENALTY_INDOOR_ONLY_OUTDOOR = 20_000.0
_PENALTY_RAINY_OUTDOOR = 3_000.0
_REWARD_RAINY_INDOOR = -40.0
_MUST_VISIT_PRIORITY_BOOST = 10
_MUST_VISIT_CONFLICT_MULTIPLIER = 1.5

_PENALTY_OVER_CAP_LINEAR = 10.0
_PENALTY_OVER_CAP_QUAD = 0.05
_BALANCE_DEVIATION_WEIGHT = 0.15
_PENALTY_EMPTY_DAY = 4_500.0

_ASSIGN_OVER_CAP_WEIGHT = 10.0
_ASSIGN_BALANCE_WEIGHT = 18.0
_FARTHEST_PRIO_WEIGHT = 0.10
_MAX_KMEDOIDS_ITERS = 15


@dataclass
class DayContext:
    """Scheduling context for a single trip day used during clustering."""

    day_index: int
    date: str
    weekday: int
    is_rainy: bool = False
    indoor_only: bool = False
    day_end_minute: int = _DEFAULT_DAY_END_MIN


def _normalize_token(text: str) -> str:
    return "".join(text.split()).lower()


def _is_must_visit(poi: GroundedPOI, must_tokens: list[str]) -> bool:
    if not must_tokens:
        return False
    poi_name = _normalize_token(poi.name)
    poi_id = _normalize_token(poi.poi_id)
    for token in must_tokens:
        if token == poi_id or token == poi_name:
            return True
        if len(token) >= 2 and (token in poi_name or (len(poi_name) >= 2 and poi_name in token)):
            return True
    return False


def _day_capacity_minutes(day: DayContext, pace: PaceMode) -> int:
    if pace not in PACE_CAPACITY_MIN:
        raise ValueError(f"Unsupported pace mode: {pace}")
    base_cap = PACE_CAPACITY_MIN[pace]
    if day.day_end_minute >= _DEFAULT_DAY_END_MIN:
        return base_cap
    available_span = max(0, day.day_end_minute - _DEFAULT_DAY_START_MIN)
    if available_span <= 0:
        return 0
    scaled_cap = max(_MIN_SHORT_DAY_CAP_MIN, int(available_span * _SHORT_DAY_USABLE_RATIO))
    return min(base_cap, scaled_cap)


def _build_travel_matrix(
    pois: list[GroundedPOI],
    duration_matrix_min: list[list[int]] | None,
) -> list[list[float]]:
    n = len(pois)
    has_valid_matrix = (
        duration_matrix_min is not None
        and len(duration_matrix_min) >= n
        and all(len(row) >= n for row in duration_matrix_min[:n])
    )
    travel: list[list[float]] = [[0.0] * n for _ in range(n)]

    if has_valid_matrix and duration_matrix_min is not None:
        for i in range(n):
            for j in range(i + 1, n):
                d_ij = max(0, duration_matrix_min[i][j])
                d_ji = max(0, duration_matrix_min[j][i])
                sym = 0.5 * (d_ij + d_ji)
                travel[i][j] = sym
                travel[j][i] = sym
        return travel

    min_per_km = (_ROAD_DETOUR_FACTOR * 60.0) / _CITY_AVG_SPEED_KMH
    for i in range(n):
        loc_i = pois[i].location
        for j in range(i + 1, n):
            km = loc_i.haversine_km(pois[j].location)
            est = 0.0 if km < _MIN_HAVERSINE_KM else km * min_per_km
            travel[i][j] = est
            travel[j][i] = est
    return travel


def _static_compat_cost(poi: GroundedPOI, day: DayContext, is_must: bool) -> float:
    cost = 0.0
    if day.weekday in poi.closed_weekdays:
        cost += _PENALTY_CLOSED
    if day.indoor_only and not poi.indoor:
        cost += _PENALTY_INDOOR_ONLY_OUTDOOR
    if day.is_rainy:
        if poi.indoor:
            cost += _REWARD_RAINY_INDOOR
        else:
            cost += _PENALTY_RAINY_OUTDOOR
    if is_must and cost > 0.0:
        cost *= _MUST_VISIT_CONFLICT_MULTIPLIER
    return cost


def _select_farthest_first_seeds(
    pois: list[GroundedPOI],
    travel: list[list[float]],
    eff_prio: list[int],
    k: int,
) -> list[int]:
    n = len(pois)
    total_dists = [sum(travel[i]) for i in range(n)]
    first = min(
        range(n),
        key=lambda i: (-eff_prio[i], -total_dists[i], pois[i].poi_id, i),
    )
    seeds = [first]
    chosen = {first}

    while len(seeds) < k:
        best_idx = -1
        best_key: tuple[float, int, str, int] | None = None
        for i in range(n):
            if i in chosen:
                continue
            min_dist = min(travel[i][s] for s in seeds)
            score = min_dist * (1.0 + _FARTHEST_PRIO_WEIGHT * eff_prio[i])
            key = (-score, -eff_prio[i], pois[i].poi_id, i)
            if best_key is None or key < best_key:
                best_key = key
                best_idx = i
        seeds.append(best_idx)
        chosen.add(best_idx)

    return seeds


def _match_seeds_to_days(
    seeds: list[int],
    compat: list[list[float]],
    eff_prio: list[int],
    num_days: int,
) -> list[int | None]:
    k = len(seeds)

    # Order seeds by priority and sensitivity (gap between 2nd-best and best day cost)
    def _seed_order_key(seed_idx: int) -> tuple[float, int, int]:
        costs = sorted(compat[seed_idx])
        sensitivity = (costs[1] - costs[0]) if len(costs) > 1 else 0.0
        return (-sensitivity, -eff_prio[seed_idx], seed_idx)

    ordered_seeds = sorted(seeds, key=_seed_order_key)
    day_medoids: list[int | None] = [None] * num_days

    for seed in ordered_seeds:
        best_day = min(
            (d for d in range(num_days) if day_medoids[d] is None),
            key=lambda d: (compat[seed][d], d),
        )
        day_medoids[best_day] = seed

    # Refine seed-to-day assignment via pairwise swaps to minimize static conflicts
    improved = True
    while improved and k > 0:
        improved = False
        for d1 in range(num_days):
            s1 = day_medoids[d1]
            if s1 is None:
                continue
            for d2 in range(d1 + 1, num_days):
                s2 = day_medoids[d2]
                cur = compat[s1][d1] + (compat[s2][d2] if s2 is not None else 0.0)
                swapped = compat[s1][d2] + (compat[s2][d1] if s2 is not None else 0.0)
                if swapped < cur - 1e-9:
                    day_medoids[d1] = s2
                    day_medoids[d2] = s1
                    improved = True
                    break
            if improved:
                break

    return day_medoids


def _best_medoid(
    members: list[int],
    travel: list[list[float]],
    eff_prio: list[int],
    pois: list[GroundedPOI],
) -> tuple[int, float]:
    best_cand = members[0]
    best_sum = float("inf")
    best_tie = (-eff_prio[best_cand], pois[best_cand].poi_id, best_cand)

    for cand in members:
        dist_sum = sum(travel[cand][other] for other in members)
        tie = (-eff_prio[cand], pois[cand].poi_id, cand)
        if dist_sum < best_sum - 1e-9 or (abs(dist_sum - best_sum) <= 1e-9 and tie < best_tie):
            best_sum = dist_sum
            best_cand = cand
            best_tie = tie
    return best_cand, best_sum


def _day_cost(
    day_idx: int,
    members: list[int],
    *,
    dur: list[int],
    day_cap: int,
    target_load: float,
    compat: list[list[float]],
    travel: list[list[float]],
    penalize_empty: bool,
) -> float:
    if not members:
        return _PENALTY_EMPTY_DAY if penalize_empty else 0.0

    cost = 0.0
    load = 0
    for idx in members:
        cost += compat[idx][day_idx]
        load += dur[idx]

    if load > day_cap:
        over = float(load - day_cap)
        cost += over * _PENALTY_OVER_CAP_LINEAR + (over * over) * _PENALTY_OVER_CAP_QUAD

    cost += _BALANCE_DEVIATION_WEIGHT * abs(float(load) - target_load)

    if len(members) > 1:
        cost += min(sum(travel[cand][other] for other in members) for cand in members)

    return cost


def _run_capacitated_kmedoids(
    pois: list[GroundedPOI],
    day_contexts: list[DayContext],
    day_caps: list[int],
    dur: list[int],
    eff_prio: list[int],
    compat: list[list[float]],
    travel: list[list[float]],
) -> list[list[int]]:
    n = len(pois)
    num_days = len(day_contexts)
    k = min(n, num_days)
    seeds = _select_farthest_first_seeds(pois, travel, eff_prio, k)
    day_medoids = _match_seeds_to_days(seeds, compat, eff_prio, num_days)

    feasible_days = [
        sum(1 for d in range(num_days) if compat[i][d] < _PENALTY_RAINY_OUTDOOR) for i in range(n)
    ]
    assign_order = sorted(
        range(n),
        key=lambda i: (-eff_prio[i], feasible_days[i], -dur[i], pois[i].poi_id, i),
    )

    clusters: list[list[int]] = [[] for _ in range(num_days)]
    for _ in range(_MAX_KMEDOIDS_ITERS):
        new_clusters: list[list[int]] = [[] for _ in range(num_days)]
        loads = [0] * num_days
        cur_medoids = list(day_medoids)

        for idx in assign_order:
            best_d = 0
            best_cost = float("inf")
            for d in range(num_days):
                med = cur_medoids[d]
                geo = travel[idx][med] if med is not None else 0.0
                new_load = loads[d] + dur[idx]
                over = max(0, new_load - day_caps[d])
                bal = _ASSIGN_BALANCE_WEIGHT * (new_load / max(1, day_caps[d]))
                score = compat[idx][d] + geo + over * _ASSIGN_OVER_CAP_WEIGHT + bal
                if score < best_cost - 1e-9:
                    best_cost = score
                    best_d = d
            new_clusters[best_d].append(idx)
            loads[best_d] += dur[idx]
            if cur_medoids[best_d] is None:
                cur_medoids[best_d] = idx

        next_medoids: list[int | None] = [
            _best_medoid(bucket, travel, eff_prio, pois)[0] if bucket else None
            for bucket in new_clusters
        ]
        normalized = [sorted(bucket) for bucket in new_clusters]
        if normalized == clusters and next_medoids == day_medoids:
            clusters = normalized
            break
        clusters = normalized
        day_medoids = next_medoids

    return clusters


def _repair_via_move_and_2swap(
    clusters: list[list[int]],
    *,
    num_pois: int,
    dur: list[int],
    day_caps: list[int],
    target_loads: list[float],
    compat: list[list[float]],
    travel: list[list[float]],
) -> list[list[int]]:
    num_days = len(clusters)
    penalize_empty = num_pois >= num_days

    def _calc_day(d: int, members: list[int]) -> float:
        return _day_cost(
            d,
            members,
            dur=dur,
            day_cap=day_caps[d],
            target_load=target_loads[d],
            compat=compat,
            travel=travel,
            penalize_empty=penalize_empty,
        )

    day_costs = [_calc_day(d, clusters[d]) for d in range(num_days)]
    max_ops = max(20, num_pois * 3)

    for _ in range(max_ops):
        best_move: tuple[float, int, int, int] | None = None
        for d_from in range(num_days):
            src = clusters[d_from]
            for idx in src:
                new_src = [x for x in src if x != idx]
                src_cost = _calc_day(d_from, new_src)
                for d_to in range(num_days):
                    if d_to == d_from:
                        continue
                    new_dst = [*clusters[d_to], idx]
                    dst_cost = _calc_day(d_to, new_dst)
                    delta = (src_cost + dst_cost) - (day_costs[d_from] + day_costs[d_to])
                    if delta < -1e-6 and (best_move is None or delta < best_move[0] - 1e-9):
                        best_move = (delta, idx, d_from, d_to)

        if best_move is not None:
            _, idx, d_from, d_to = best_move
            clusters[d_from].remove(idx)
            clusters[d_to].append(idx)
            clusters[d_from].sort()
            clusters[d_to].sort()
            day_costs[d_from] = _calc_day(d_from, clusters[d_from])
            day_costs[d_to] = _calc_day(d_to, clusters[d_to])
            continue

        best_swap: tuple[float, int, int, int, int] | None = None
        for d_a in range(num_days):
            for d_b in range(d_a + 1, num_days):
                old_pair = day_costs[d_a] + day_costs[d_b]
                for idx_a in clusters[d_a]:
                    for idx_b in clusters[d_b]:
                        new_a = [idx_b if x == idx_a else x for x in clusters[d_a]]
                        new_b = [idx_a if x == idx_b else x for x in clusters[d_b]]
                        delta = (_calc_day(d_a, new_a) + _calc_day(d_b, new_b)) - old_pair
                        if delta < -1e-6 and (best_swap is None or delta < best_swap[0] - 1e-9):
                            best_swap = (delta, idx_a, d_a, idx_b, d_b)

        if best_swap is not None:
            _, idx_a, d_a, idx_b, d_b = best_swap
            clusters[d_a] = sorted(idx_b if x == idx_a else x for x in clusters[d_a])
            clusters[d_b] = sorted(idx_a if x == idx_b else x for x in clusters[d_b])
            day_costs[d_a] = _calc_day(d_a, clusters[d_a])
            day_costs[d_b] = _calc_day(d_b, clusters[d_b])
            continue

        break

    return clusters


def cluster_pois_into_days(
    pois: list[GroundedPOI],
    day_contexts: list[DayContext],
    pace: PaceMode = "balanced",
    duration_matrix_min: list[list[int]] | None = None,
    must_visit_names: list[str] | None = None,
) -> list[list[GroundedPOI]]:
    """Partition verified POIs across trip days with capacity, weekday, and weather repair."""
    if pace not in PACE_CAPACITY_MIN:
        raise ValueError(f"Unsupported pace mode: {pace}")
    if not day_contexts:
        return []
    if not pois:
        return [[] for _ in day_contexts]
    if len(day_contexts) == 1:
        return [list(pois)]

    must_tokens = [_normalize_token(name) for name in (must_visit_names or []) if name.strip()]
    is_must = [_is_must_visit(poi, must_tokens) for poi in pois]
    eff_prio = [
        (_MUST_VISIT_PRIORITY_BOOST if must else 0) + poi.priority
        for poi, must in zip(pois, is_must, strict=True)
    ]
    dur = [poi.suggested_duration_min for poi in pois]
    day_caps = [_day_capacity_minutes(day, pace) for day in day_contexts]

    total_dur = sum(dur)
    total_cap = max(1, sum(day_caps))
    target_loads = [cap * (total_dur / total_cap) for cap in day_caps]

    travel = _build_travel_matrix(pois, duration_matrix_min)
    compat = [
        [_static_compat_cost(poi, day, must) for day in day_contexts]
        for poi, must in zip(pois, is_must, strict=True)
    ]

    clusters = _run_capacitated_kmedoids(
        pois=pois,
        day_contexts=day_contexts,
        day_caps=day_caps,
        dur=dur,
        eff_prio=eff_prio,
        compat=compat,
        travel=travel,
    )
    repaired = _repair_via_move_and_2swap(
        clusters,
        num_pois=len(pois),
        dur=dur,
        day_caps=day_caps,
        target_loads=target_loads,
        compat=compat,
        travel=travel,
    )

    return [[pois[idx] for idx in sorted(bucket)] for bucket in repaired]
