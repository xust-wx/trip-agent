"""Meal insertion with dietary filtering, Top-3 Haversine screening, and window recheck."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace

from trip_agent.mcp_client import MapService
from trip_agent.schemas import (
    GroundedPOI,
    MealSlot,
    ScheduledStop,
    TransitLeg,
    TransportMode,
)

LUNCH_WINDOW: tuple[int, int] = (690, 810)
DINNER_WINDOW: tuple[int, int] = (1050, 1200)

_MAX_COMPRESSION_RATIO = 0.15
_TOP_K_SCREEN = 3
_MAX_DAY_MINUTE = 1440
_MEAL_TRIGGER_LEAD_MIN = 90
_MIN_SLOT_SPAN_MIN = 30
_PREF_BONUS_KM = 1.5
_SOCIAL_HOT_BONUS_KM = 2.0
_RATING_BONUS_PER_POINT_KM = 0.8
_SPLIT_PREF_RE = re.compile(r"[\s,，、;/|]+")

# Mapping from dietary restriction trigger phrases to conflicting cuisine/dish keywords.
_RESTRICTION_CONFLICT_RULES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (
        ("不吃辣", "忌辣", "免辣", "少辣", "清淡", "no spicy", "mild"),
        (
            "辣",
            "川菜",
            "川味",
            "火锅",
            "麻辣",
            "湘菜",
            "串串",
            "冒菜",
            "水煮",
            "干锅",
            "毛血旺",
            "麻婆",
            "酸辣",
            "spicy",
            "chili",
            "sichuan",
        ),
    ),
    (
        ("素食", "吃素", "纯素", "vegetarian", "vegan"),
        (
            "肉",
            "牛",
            "羊",
            "猪",
            "鸡",
            "鸭",
            "鹅",
            "鱼",
            "虾",
            "蟹",
            "海鲜",
            "烧烤",
            "烤肉",
            "烤鸭",
            "涮肉",
            "火锅",
            "meat",
            "beef",
            "pork",
            "seafood",
            "bbq",
        ),
    ),
    (
        ("海鲜", "鱼虾", "seafood"),
        ("海鲜", "鱼", "虾", "蟹", "贝", "蚝", "生蚝", "刺身", "日料", "seafood", "fish", "crab"),
    ),
    (
        ("猪肉", "清真", "回民", "pork", "halal"),
        (
            "猪",
            "肉夹馍",
            "排骨",
            "红烧肉",
            "东坡肉",
            "回锅肉",
            "叉烧",
            "腊肉",
            "火腿",
            "五花肉",
            "小笼",
            "pork",
        ),
    ),
    (
        ("牛羊", "牛肉", "羊肉", "beef", "lamb"),
        ("牛", "羊", "涮肉", "泡馍", "牛肉", "羊肉", "beef", "lamb", "mutton"),
    ),
    (
        ("无麸质", "面食", "gluten"),
        ("面", "粉", "饺", "包", "馍", "饼", "拉面", "小笼", "noodle", "bread", "wheat"),
    ),
)

_SPLIT_RESTRICTION_RE = re.compile(r"[,，、;；/|]+")
_RESTRICTION_PREFIXES = ("不吃", "不要", "忌口", "忌", "免", "过敏", "no ")


@dataclass
class _TimelineNode:
    """Mutable working node for single-day meal trial insertion and compression."""

    poi: GroundedPOI
    base_duration_min: int
    duration_min: int
    meal_slot: MealSlot | None = None
    notes: str = ""
    orig_notes: str = ""
    compressed_min: int = 0


@dataclass(frozen=True)
class _TimelineEval:
    """Outcome of recomputing a day's schedule against open windows and day cutoff."""

    feasible: bool
    stops: list[ScheduledStop]
    total_transit_min: int
    total_distance_m: int
    final_departure: int
    meal_wait: int = 0
    meal_service_start: int = 0
    meal_departure: int = 0


def _restaurant_search_text(poi: GroundedPOI) -> str:
    """Extract normalized lowercase text describing a restaurant's name and cuisine."""
    parts: list[str] = [poi.name]
    meta = poi.raw_metadata or {}
    for key in ("type", "tag", "tags", "cuisine", "specialty", "dish", "category"):
        val = meta.get(key)
        if isinstance(val, str) and val:
            parts.append(val)
        elif isinstance(val, list):
            parts.extend(str(item) for item in val if item)
    biz_ext = meta.get("biz_ext")
    if isinstance(biz_ext, dict):
        for key in ("tag", "type"):
            val = biz_ext.get(key)
            if isinstance(val, str) and val:
                parts.append(val)
    return " ".join(parts).lower()


def _single_clause_conflicts(text: str, clause: str) -> bool:
    """Return True when a single normalized dietary clause conflicts with restaurant text."""
    clean = clause.strip().lower()
    if not clean:
        return False

    matched_rule = False
    for triggers, bad_words in _RESTRICTION_CONFLICT_RULES:
        if any(t in clean for t in triggers):
            matched_rule = True
            if any(word in text for word in bad_words):
                return True

    if matched_rule:
        return False

    token = clean
    for prefix in _RESTRICTION_PREFIXES:
        token = token.replace(prefix, "")
    token = token.strip()
    if token and f"无{token}" not in text:
        return token in text
    return False


def _conflicts_with_restriction(text: str, restriction: str) -> bool:
    """Return True when any sub-clause in a dietary restriction conflicts with text."""
    clauses = [part.strip() for part in _SPLIT_RESTRICTION_RE.split(restriction) if part.strip()]
    return any(_single_clause_conflicts(text, clause) for clause in clauses)


def _preference_score(text: str, pref_clean: str, pref_tokens: list[str]) -> int:
    if not pref_clean:
        return 0
    score = 2 if pref_clean in text else 0
    score += sum(1 for tok in pref_tokens if tok in text)
    return score


def filter_restaurants_by_dietary(
    restaurants: list[GroundedPOI],
    dietary_restrictions: list[str],
    meal_preference: str | None = None,
) -> list[GroundedPOI]:
    """Filter restaurants violating dietary restrictions and prioritize meal preferences."""
    active_restrictions = [r.strip() for r in dietary_restrictions if r and r.strip()]
    kept: list[GroundedPOI] = []
    for poi in restaurants:
        text = _restaurant_search_text(poi)
        if any(_conflicts_with_restriction(text, rest) for rest in active_restrictions):
            continue
        kept.append(poi)

    if meal_preference and meal_preference.strip():
        pref_clean = meal_preference.strip().lower()
        pref_tokens = [tok for tok in _SPLIT_PREF_RE.split(pref_clean) if tok]
        kept = sorted(
            kept,
            key=lambda poi: (
                -_preference_score(_restaurant_search_text(poi), pref_clean, pref_tokens)
            ),
        )
    return kept


class _RouteCache:
    """In-memory transit leg cache scoped to a single insert_meals_into_day call."""

    def __init__(
        self,
        day_stops: list[ScheduledStop],
        map_service: MapService,
        mode: TransportMode,
        city: str,
        start_anchor: GroundedPOI | None,
    ) -> None:
        self._map_service = map_service
        self._mode = mode
        self._city = city
        self._legs: dict[tuple[str, str], TransitLeg] = {}
        self._coord_legs: dict[tuple[str, str], TransitLeg] = {}
        self._implicit_gaps: dict[tuple[str, str], int] = {}

        for idx, stop in enumerate(day_stops):
            prev_poi = start_anchor if idx == 0 else day_stops[idx - 1].poi
            if prev_poi is None:
                continue
            pair = (prev_poi.poi_id, stop.poi.poi_id)
            leg = stop.transit_from_prev
            if (
                leg is not None
                and leg.from_poi_id == prev_poi.poi_id
                and leg.to_poi_id == stop.poi.poi_id
            ):
                self._legs[pair] = leg
                orig_s = prev_poi.location.to_amap_str()
                dest_s = stop.poi.location.to_amap_str()
                self._coord_legs[(orig_s, dest_s)] = leg
            elif idx > 0:
                gap = max(0, stop.arrival_minute - day_stops[idx - 1].departure_minute)
                self._implicit_gaps[pair] = gap

    async def prefetch_leg(self, origin: GroundedPOI, destination: GroundedPOI) -> TransitLeg:
        """Fetch and cache the real route between two POIs via MapService if not cached."""
        pair = (origin.poi_id, destination.poi_id)
        if pair in self._legs:
            return self._legs[pair]

        if origin.poi_id == destination.poi_id:
            zero_leg = TransitLeg(
                from_poi_id=origin.poi_id,
                to_poi_id=destination.poi_id,
                mode=self._mode,
                distance_m=0,
                duration_min=0,
                source="mock",
            )
            self._legs[pair] = zero_leg
            return zero_leg

        coord_pair = (origin.location.to_amap_str(), destination.location.to_amap_str())
        base_leg = self._coord_legs.get(coord_pair)
        if base_leg is None:
            base_leg = await self._map_service.get_route(
                origin=origin.location,
                destination=destination.location,
                mode=self._mode,
                city=self._city,
            )
            self._coord_legs[coord_pair] = base_leg

        bound_leg = base_leg.model_copy(
            update={"from_poi_id": origin.poi_id, "to_poi_id": destination.poi_id}
        )
        self._legs[pair] = bound_leg
        return bound_leg

    def get_sync(
        self, origin: GroundedPOI | None, destination: GroundedPOI
    ) -> tuple[TransitLeg | None, int, int]:
        """Synchronously read cached leg or preserved implicit gap between stops."""
        if origin is None:
            return None, 0, 0
        pair = (origin.poi_id, destination.poi_id)
        leg = self._legs.get(pair)
        if leg is not None:
            return leg, leg.duration_min, leg.distance_m
        if pair in self._implicit_gaps:
            return None, self._implicit_gaps[pair], 0
        return None, 0, 0


def _recompute_timeline(
    nodes: list[_TimelineNode],
    route_cache: _RouteCache,
    day_start_minute: int,
    day_end_minute: int,
    start_anchor: GroundedPOI | None,
    end_anchor: GroundedPOI | None,
    tracked_meal_idx: int | None = None,
) -> _TimelineEval:
    """Recompute full-day arrival, wait, departure, and anchor totals; verify all windows."""
    eff_end = min(day_end_minute, _MAX_DAY_MINUTE)
    if not nodes:
        return _TimelineEval(
            feasible=(day_start_minute <= eff_end),
            stops=[],
            total_transit_min=0,
            total_distance_m=0,
            final_departure=day_start_minute,
        )

    if day_start_minute < 0 or day_start_minute > eff_end:
        return _TimelineEval(
            feasible=False,
            stops=[],
            total_transit_min=0,
            total_distance_m=0,
            final_departure=_MAX_DAY_MINUTE + 1,
        )

    cur_time = day_start_minute
    total_transit = 0
    total_dist = 0
    stops: list[ScheduledStop] = []
    feasible = True
    meal_wait = 0
    meal_start = 0
    meal_dep = 0

    for idx, node in enumerate(nodes):
        prev_poi = start_anchor if idx == 0 else nodes[idx - 1].poi
        leg, leg_dur, leg_dist = route_cache.get_sync(prev_poi, node.poi)

        arrival = cur_time + leg_dur
        open_min = node.poi.open_window.open_minute
        close_min = node.poi.open_window.close_minute
        win_end: int | None = None

        if node.meal_slot is not None:
            win_start, win_end = LUNCH_WINDOW if node.meal_slot == "lunch" else DINNER_WINDOW
            open_min = max(open_min, win_start)

        wait = max(0, open_min - arrival)
        service_start = arrival + wait
        departure = service_start + node.duration_min

        if arrival > _MAX_DAY_MINUTE or departure > eff_end or departure > close_min:
            feasible = False
        if win_end is not None and service_start > win_end:
            feasible = False

        if idx == tracked_meal_idx:
            meal_wait = wait
            meal_start = service_start
            meal_dep = departure

        if arrival > _MAX_DAY_MINUTE or departure > _MAX_DAY_MINUTE:
            return _TimelineEval(
                feasible=False,
                stops=[],
                total_transit_min=total_transit,
                total_distance_m=total_dist,
                final_departure=departure,
                meal_wait=meal_wait,
                meal_service_start=meal_start,
                meal_departure=meal_dep,
            )

        stops.append(
            ScheduledStop(
                poi=node.poi,
                arrival_minute=arrival,
                departure_minute=departure,
                wait_minute=wait,
                transit_from_prev=leg,
                meal_slot=node.meal_slot,
                notes=node.notes,
            )
        )
        cur_time = departure
        total_transit += leg_dur
        total_dist += leg_dist

    final_dep = cur_time
    if end_anchor is not None:
        _, ret_dur, ret_dist = route_cache.get_sync(nodes[-1].poi, end_anchor)
        final_dep += ret_dur
        total_transit += ret_dur
        total_dist += ret_dist
        if final_dep > eff_end:
            feasible = False

    return _TimelineEval(
        feasible=feasible,
        stops=stops,
        total_transit_min=total_transit,
        total_distance_m=total_dist,
        final_departure=final_dep,
        meal_wait=meal_wait,
        meal_service_start=meal_start,
        meal_departure=meal_dep,
    )


def _needs_meal_slot(
    stops: list[ScheduledStop],
    slot: MealSlot,
    day_start_minute: int,
    day_end_minute: int,
) -> bool:
    """Check whether the day's schedule covers the meal window enough to attempt insertion."""
    if not stops:
        return False
    if any(s.meal_slot == slot for s in stops):
        return False
    win_start, win_end = LUNCH_WINDOW if slot == "lunch" else DINNER_WINDOW
    eff_end = min(day_end_minute, _MAX_DAY_MINUTE)
    if day_start_minute > win_end or eff_end < win_start + _MIN_SLOT_SPAN_MIN:
        return False
    last_dep = stops[-1].departure_minute
    return last_dep >= win_start - _MEAL_TRIGGER_LEAD_MIN


def _select_candidate_positions(
    nodes: list[_TimelineNode],
    baseline: _TimelineEval,
    slot: MealSlot,
    route_cache: _RouteCache,
    day_start_minute: int,
    day_end_minute: int,
    end_anchor: GroundedPOI | None,
    min_meal_dur: int,
) -> list[int]:
    """Rank insertion indices via lightweight downstream cascade without MapService calls."""
    win_start, win_end = LUNCH_WINDOW if slot == "lunch" else DINNER_WINDOW
    eff_end = min(day_end_minute, _MAX_DAY_MINUTE)
    scored: list[tuple[tuple[int, int, int], int]] = []
    ret_dur = (
        route_cache.get_sync(nodes[-1].poi, end_anchor)[1]
        if end_anchor is not None and nodes
        else 0
    )

    for pos in range(len(nodes) + 1):
        prev_dep = day_start_minute if pos == 0 else baseline.stops[pos - 1].departure_minute
        est_arr = prev_dep + 10
        est_wait = max(0, win_start - est_arr)
        est_start = est_arr + est_wait
        meal_over = max(0, est_start - win_end)
        meal_end = est_start + min_meal_dur
        prev_cap = _max_additional_reduce(nodes[pos - 1]) if pos > 0 else 0
        next_cap = _max_additional_reduce(nodes[pos]) if pos < len(nodes) else 0
        adj_cap = prev_cap + next_cap

        cur_time = meal_end
        lateness = meal_over + max(0, meal_end - eff_end)
        max_downstream_over = max(0, meal_end - eff_end)

        for j in range(pos, len(nodes)):
            if j == pos:
                leg_dur = 10
            else:
                leg_dur = max(
                    0, baseline.stops[j].arrival_minute - baseline.stops[j - 1].departure_minute
                )
            arr_j = cur_time + leg_dur
            start_j = max(arr_j, nodes[j].poi.open_window.open_minute)
            dep_j = start_j + nodes[j].duration_min
            limit_j = min(nodes[j].poi.open_window.close_minute, eff_end)
            over_j = max(0, dep_j - limit_j)
            lateness += over_j
            max_downstream_over = max(max_downstream_over, over_j)
            cur_time = dep_j

        if end_anchor is not None:
            tail_leg = 10 if pos == len(nodes) else ret_dur
            tail_over = max(0, cur_time + tail_leg - eff_end)
            lateness += tail_over
            max_downstream_over = max(max_downstream_over, tail_over)

        out_of_win = 1 if (meal_over > prev_cap or max_downstream_over > adj_cap) else 0
        center = (win_start + win_end) // 2
        score = (out_of_win, lateness + est_wait, abs(est_start - center))
        scored.append((score, pos))

    scored.sort(key=lambda item: item[0])
    if len(scored) <= 1:
        return [pos for _, pos in scored]
    # Keep at most 2 competitive positions with matching reachability tier.
    best_tier, best_penalty, _ = scored[0][0]
    chosen = [scored[0][1]]
    if scored[1][0][0] == best_tier and scored[1][0][1] <= best_penalty + 45:
        chosen.append(scored[1][1])
    return chosen


def _is_restaurant_window_compatible(
    restaurant: GroundedPOI,
    slot: MealSlot,
    day_start_minute: int,
    day_end_minute: int,
) -> bool:
    """Return True if restaurant opening hours intersect the meal slot and day cutoff."""
    win_start, win_end = LUNCH_WINDOW if slot == "lunch" else DINNER_WINDOW
    eff_end = min(day_end_minute, _MAX_DAY_MINUTE)
    earliest_start = max(restaurant.open_window.open_minute, win_start, day_start_minute)
    if earliest_start > win_end:
        return False
    close_limit = min(restaurant.open_window.close_minute, eff_end)
    return earliest_start + restaurant.suggested_duration_min <= close_limit


def _haversine_detour_km(
    prev_poi: GroundedPOI | None,
    restaurant: GroundedPOI,
    next_poi: GroundedPOI | None,
) -> float:
    if prev_poi is not None and next_poi is not None:
        return (
            prev_poi.location.haversine_km(restaurant.location)
            + restaurant.location.haversine_km(next_poi.location)
            - prev_poi.location.haversine_km(next_poi.location)
        )
    if prev_poi is not None:
        return prev_poi.location.haversine_km(restaurant.location)
    if next_poi is not None:
        return restaurant.location.haversine_km(next_poi.location)
    return 0.0


def _screen_top3_candidates(
    candidates: list[GroundedPOI],
    nodes: list[_TimelineNode],
    positions: list[int],
    start_anchor: GroundedPOI | None,
    end_anchor: GroundedPOI | None,
    meal_preference: str | None,
) -> list[GroundedPOI]:
    """Screen at most Top-3 candidates by Haversine detour across competitive positions."""
    pref_clean = meal_preference.strip().lower() if meal_preference else ""
    pref_tokens = [tok for tok in _SPLIT_PREF_RE.split(pref_clean) if tok] if pref_clean else []

    scored: list[tuple[tuple[float, float, int, str], GroundedPOI]] = []
    for idx, rest in enumerate(candidates):
        min_detour = min(
            _haversine_detour_km(
                nodes[pos - 1].poi if pos > 0 else start_anchor,
                rest,
                nodes[pos].poi if pos < len(nodes) else end_anchor,
            )
            for pos in positions
        )
        pref_hits = (
            _preference_score(_restaurant_search_text(rest), pref_clean, pref_tokens)
            if pref_clean
            else 0
        )
        meta = rest.raw_metadata or {}
        is_social_hot = bool(meta.get("social_hot"))
        rating_val = rest.rating if rest.rating is not None else 4.0
        social_bonus = _SOCIAL_HOT_BONUS_KM if is_social_hot else 0.0
        rating_bonus = max(-0.8, (rating_val - 4.0) * _RATING_BONUS_PER_POINT_KM)
        effective_km = (
            min_detour - (_PREF_BONUS_KM if pref_hits > 0 else 0.0) - social_bonus - rating_bonus
        )
        scored.append(((effective_km, -rating_val, idx, rest.poi_id), rest))

    scored.sort(key=lambda item: item[0])
    return [rest for _, rest in scored[:_TOP_K_SCREEN]]


def _build_trial_nodes(
    nodes: list[_TimelineNode],
    pos: int,
    restaurant: GroundedPOI,
    slot: MealSlot,
) -> list[_TimelineNode]:
    meal_note = "午餐安排" if slot == "lunch" else "晚餐安排"
    meta = restaurant.raw_metadata or {}
    sig_items = [
        str(item).strip() for item in (meta.get("signature_items") or []) if str(item).strip()
    ]
    if meta.get("social_hot") and sig_items:
        meal_note = f"{meal_note} · 小红书/抖音热门，必点推荐：{'、'.join(sig_items[:3])}"
    elif meta.get("social_hot"):
        meal_note = f"{meal_note} · 小红书/抖音热门推荐"
    elif sig_items:
        meal_note = f"{meal_note} · 招牌推荐：{'、'.join(sig_items[:3])}"
    meal_node = _TimelineNode(
        poi=restaurant,
        base_duration_min=restaurant.suggested_duration_min,
        duration_min=restaurant.suggested_duration_min,
        meal_slot=slot,
        notes=meal_note,
        orig_notes=meal_note,
    )
    cloned = [replace(n) for n in nodes]
    cloned.insert(pos, meal_node)
    return cloned


def _max_additional_reduce(node: _TimelineNode) -> int:
    if node.meal_slot is not None:
        return 0
    min_allowed = max(1, math.ceil(node.base_duration_min * (1.0 - _MAX_COMPRESSION_RATIO)))
    return max(0, node.duration_min - min_allowed)


def _apply_compression(
    trial_nodes: list[_TimelineNode],
    adj_indices: tuple[int | None, int | None],
    reductions: tuple[int, int],
) -> list[_TimelineNode]:
    updated = [replace(n) for n in trial_nodes]
    for idx, red in zip(adj_indices, reductions, strict=True):
        if idx is None or red <= 0:
            continue
        node = updated[idx]
        node.duration_min -= red
        node.compressed_min += red
        comp_note = f"弹性压缩{node.compressed_min}分钟(<=15%)以匹配餐窗与闭馆时间"
        node.notes = f"{node.orig_notes}; {comp_note}" if node.orig_notes else comp_note
    return updated


def _min_binary_reduction(
    trial_nodes: list[_TimelineNode],
    adj_indices: tuple[int | None, int | None],
    varying_slot: int,
    fixed_other: int,
    max_vary: int,
    route_cache: _RouteCache,
    day_start_minute: int,
    day_end_minute: int,
    start_anchor: GroundedPOI | None,
    end_anchor: GroundedPOI | None,
    meal_idx: int,
) -> int | None:
    """Find the smallest reduction in [0, max_vary] that makes the timeline feasible."""
    lo, hi = 0, max_vary
    ans: int | None = None
    while lo <= hi:
        mid = (lo + hi) // 2
        reds = (mid, fixed_other) if varying_slot == 0 else (fixed_other, mid)
        cand_nodes = _apply_compression(trial_nodes, adj_indices, reds)
        res = _recompute_timeline(
            cand_nodes,
            route_cache,
            day_start_minute,
            day_end_minute,
            start_anchor,
            end_anchor,
            tracked_meal_idx=meal_idx,
        )
        if res.feasible:
            ans = mid
            hi = mid - 1
        else:
            lo = mid + 1
    return ans


def _try_compress_adjacent(
    trial_nodes: list[_TimelineNode],
    meal_idx: int,
    route_cache: _RouteCache,
    day_start_minute: int,
    day_end_minute: int,
    start_anchor: GroundedPOI | None,
    end_anchor: GroundedPOI | None,
) -> tuple[list[_TimelineNode], _TimelineEval, int] | None:
    """Tier 2 fallback: compress adjacent non-meal attractions by <= 15%."""
    prev_idx = (
        meal_idx - 1 if meal_idx > 0 and trial_nodes[meal_idx - 1].meal_slot is None else None
    )
    next_idx = (
        meal_idx + 1
        if meal_idx + 1 < len(trial_nodes) and trial_nodes[meal_idx + 1].meal_slot is None
        else None
    )
    cap_prev = _max_additional_reduce(trial_nodes[prev_idx]) if prev_idx is not None else 0
    cap_next = _max_additional_reduce(trial_nodes[next_idx]) if next_idx is not None else 0
    if cap_prev == 0 and cap_next == 0:
        return None

    adj = (prev_idx, next_idx)
    max_nodes = _apply_compression(trial_nodes, adj, (cap_prev, cap_next))
    max_eval = _recompute_timeline(
        max_nodes,
        route_cache,
        day_start_minute,
        day_end_minute,
        start_anchor,
        end_anchor,
        tracked_meal_idx=meal_idx,
    )
    if not max_eval.feasible:
        return None

    best_pair: tuple[int, int] | None = None

    # Prefer compressing only one adjacent stop (after-meal first, then before-meal).
    if cap_next > 0:
        r_next = _min_binary_reduction(
            trial_nodes,
            adj,
            1,
            0,
            cap_next,
            route_cache,
            day_start_minute,
            day_end_minute,
            start_anchor,
            end_anchor,
            meal_idx,
        )
        if r_next is not None:
            best_pair = (0, r_next)

    if cap_prev > 0:
        r_prev = _min_binary_reduction(
            trial_nodes,
            adj,
            0,
            0,
            cap_prev,
            route_cache,
            day_start_minute,
            day_end_minute,
            start_anchor,
            end_anchor,
            meal_idx,
        )
        if r_prev is not None and (best_pair is None or r_prev < sum(best_pair)):
            best_pair = (r_prev, 0)

    if best_pair is None and cap_prev > 0 and cap_next > 0:
        r_prev_full = _min_binary_reduction(
            trial_nodes,
            adj,
            0,
            cap_next,
            cap_prev,
            route_cache,
            day_start_minute,
            day_end_minute,
            start_anchor,
            end_anchor,
            meal_idx,
        )
        if r_prev_full is not None:
            r_next_min = _min_binary_reduction(
                trial_nodes,
                adj,
                1,
                r_prev_full,
                cap_next,
                route_cache,
                day_start_minute,
                day_end_minute,
                start_anchor,
                end_anchor,
                meal_idx,
            )
            best_pair = (r_prev_full, r_next_min if r_next_min is not None else cap_next)

    if best_pair is None:
        best_pair = (cap_prev, cap_next)

    final_nodes = _apply_compression(trial_nodes, adj, best_pair)
    final_eval = _recompute_timeline(
        final_nodes,
        route_cache,
        day_start_minute,
        day_end_minute,
        start_anchor,
        end_anchor,
        tracked_meal_idx=meal_idx,
    )
    return final_nodes, final_eval, sum(best_pair)


async def _prefetch_insertion_routes(
    top3: list[GroundedPOI],
    nodes: list[_TimelineNode],
    positions: list[int],
    route_cache: _RouteCache,
    start_anchor: GroundedPOI | None,
    end_anchor: GroundedPOI | None,
) -> None:
    """Query real routes ONLY for the Top-3 screened restaurants and fixed end anchor."""
    for rest in top3:
        for pos in positions:
            prev_poi = nodes[pos - 1].poi if pos > 0 else start_anchor
            next_poi = nodes[pos].poi if pos < len(nodes) else end_anchor
            if prev_poi is not None:
                await route_cache.prefetch_leg(prev_poi, rest)
            if next_poi is not None:
                await route_cache.prefetch_leg(rest, next_poi)


def _evaluate_meal_tier(
    top3: list[GroundedPOI],
    positions: list[int],
    nodes: list[_TimelineNode],
    slot: MealSlot,
    route_cache: _RouteCache,
    day_start_minute: int,
    day_end_minute: int,
    start_anchor: GroundedPOI | None,
    end_anchor: GroundedPOI | None,
    allow_compression: bool,
) -> tuple[GroundedPOI, list[_TimelineNode], _TimelineEval] | None:
    """Evaluate all (top3, pos) pairs for either Tier 1 (uncompressed) or Tier 2 (<=15%)."""
    win_end = LUNCH_WINDOW[1] if slot == "lunch" else DINNER_WINDOW[1]
    best_key: tuple[int, float, int, int, int, int] | None = None
    best_pick: tuple[GroundedPOI, list[_TimelineNode], _TimelineEval] | None = None

    for rank_idx, rest in enumerate(top3):
        for pos_idx, pos in enumerate(positions):
            trial_nodes = _build_trial_nodes(nodes, pos, rest, slot)
            reduced_total = 0
            if not allow_compression:
                ev = _recompute_timeline(
                    trial_nodes,
                    route_cache,
                    day_start_minute,
                    day_end_minute,
                    start_anchor,
                    end_anchor,
                    tracked_meal_idx=pos,
                )
                if not ev.feasible:
                    continue
                chosen_nodes = trial_nodes
            else:
                comp = _try_compress_adjacent(
                    trial_nodes,
                    pos,
                    route_cache,
                    day_start_minute,
                    day_end_minute,
                    start_anchor,
                    end_anchor,
                )
                if comp is None:
                    continue
                chosen_nodes, ev, reduced_total = comp

            key = (
                reduced_total,
                ev.total_transit_min + 0.5 * ev.meal_wait,
                1 if ev.meal_departure > win_end else 0,
                rank_idx,
                ev.total_distance_m,
                pos_idx,
            )
            if best_key is None or key < best_key:
                best_key = key
                best_pick = (rest, chosen_nodes, ev)

    return best_pick


async def _insert_single_meal(
    nodes: list[_TimelineNode],
    baseline: _TimelineEval,
    slot: MealSlot,
    candidate_restaurants: list[GroundedPOI],
    used_restaurant_ids: set[str],
    route_cache: _RouteCache,
    day_start_minute: int,
    day_end_minute: int,
    start_anchor: GroundedPOI | None,
    end_anchor: GroundedPOI | None,
    dietary_restrictions: list[str],
    meal_preference: str | None,
) -> tuple[list[_TimelineNode], _TimelineEval, str | None]:
    """Run dietary filter -> Haversine Top-3 -> Tier 1/2/3 insertion for one meal slot."""
    slot_label = "午餐" if slot == "lunch" else "晚餐"
    deduped_unused: list[GroundedPOI] = []
    seen: set[str] = set()
    for rest in candidate_restaurants:
        if rest.poi_id in used_restaurant_ids or rest.poi_id in seen:
            continue
        seen.add(rest.poi_id)
        deduped_unused.append(rest)

    eligible = filter_restaurants_by_dietary(
        deduped_unused,
        dietary_restrictions=dietary_restrictions,
        meal_preference=meal_preference,
    )
    if not eligible:
        return (
            nodes,
            baseline,
            f"{slot_label}已跳过：无符合饮食忌口且未重复的候选餐厅",
        )

    compatible = [
        rest
        for rest in eligible
        if _is_restaurant_window_compatible(rest, slot, day_start_minute, day_end_minute)
    ]
    if not compatible:
        return (
            nodes,
            baseline,
            f"{slot_label}已跳过：无营业时间与{slot_label}餐窗及当日行程相交的候选餐厅",
        )

    min_meal_dur = min(rest.suggested_duration_min for rest in compatible)
    positions = _select_candidate_positions(
        nodes=nodes,
        baseline=baseline,
        slot=slot,
        route_cache=route_cache,
        day_start_minute=day_start_minute,
        day_end_minute=day_end_minute,
        end_anchor=end_anchor,
        min_meal_dur=min_meal_dur,
    )
    top3 = _screen_top3_candidates(
        compatible, nodes, positions, start_anchor, end_anchor, meal_preference
    )
    await _prefetch_insertion_routes(top3, nodes, positions, route_cache, start_anchor, end_anchor)

    for allow_compression in (False, True):
        picked = _evaluate_meal_tier(
            top3=top3,
            positions=positions,
            nodes=nodes,
            slot=slot,
            route_cache=route_cache,
            day_start_minute=day_start_minute,
            day_end_minute=day_end_minute,
            start_anchor=start_anchor,
            end_anchor=end_anchor,
            allow_compression=allow_compression,
        )
        if picked is not None:
            chosen, new_nodes, new_eval = picked
            used_restaurant_ids.add(chosen.poi_id)
            return new_nodes, new_eval, None

    # Tier 3: safely skip this meal slot and emit informative warning.
    return (
        nodes,
        baseline,
        (
            f"{slot_label}已跳过：尝试 Top-{len(top3)} 近邻餐厅并弹性压缩相邻景点"
            "不超过15%后仍超出营业时间窗或当日截止时间"
        ),
    )


async def insert_meals_into_day(
    day_stops: list[ScheduledStop],
    candidate_restaurants: list[GroundedPOI],
    used_restaurant_ids: set[str],
    map_service: MapService,
    mode: TransportMode,
    city: str,
    day_start_minute: int,
    day_end_minute: int,
    start_anchor: GroundedPOI | None,
    end_anchor: GroundedPOI | None,
    dietary_restrictions: list[str] | None = None,
    meal_preference: str | None = None,
) -> tuple[list[ScheduledStop], int, int, list[str]]:
    """Insert lunch/dinner stops via Top-3 Haversine screening and closed-loop window checks."""
    if not day_stops:
        return [], 0, 0, []

    route_cache = _RouteCache(
        day_stops=day_stops,
        map_service=map_service,
        mode=mode,
        city=city,
        start_anchor=start_anchor,
    )
    if start_anchor is not None and day_stops[0].transit_from_prev is None:
        await route_cache.prefetch_leg(start_anchor, day_stops[0].poi)
    if end_anchor is not None:
        await route_cache.prefetch_leg(day_stops[-1].poi, end_anchor)

    nodes: list[_TimelineNode] = []
    for stop in day_stops:
        raw_dur = stop.departure_minute - stop.arrival_minute - stop.wait_minute
        base_dur = raw_dur if raw_dur > 0 else stop.poi.suggested_duration_min
        if stop.meal_slot is not None:
            used_restaurant_ids.add(stop.poi.poi_id)
        nodes.append(
            _TimelineNode(
                poi=stop.poi,
                base_duration_min=base_dur,
                duration_min=base_dur,
                meal_slot=stop.meal_slot,
                notes=stop.notes,
                orig_notes=stop.notes,
            )
        )

    current_eval = _recompute_timeline(
        nodes, route_cache, day_start_minute, day_end_minute, start_anchor, end_anchor
    )
    if not current_eval.stops:
        fallback_min = sum(
            s.transit_from_prev.duration_min for s in day_stops if s.transit_from_prev is not None
        )
        fallback_dist = sum(
            s.transit_from_prev.distance_m for s in day_stops if s.transit_from_prev is not None
        )
        if start_anchor is not None and day_stops[0].transit_from_prev is None:
            _, s_dur, s_dist = route_cache.get_sync(start_anchor, day_stops[0].poi)
            fallback_min += s_dur
            fallback_dist += s_dist
        if end_anchor is not None:
            _, e_dur, e_dist = route_cache.get_sync(day_stops[-1].poi, end_anchor)
            fallback_min += e_dur
            fallback_dist += e_dist
        return (
            list(day_stops),
            fallback_min,
            fallback_dist,
            ["当日基础行程重算超出24:00上限，已保留原景点排程并跳过加餐"],
        )

    warnings: list[str] = []
    restrictions = dietary_restrictions or []

    for slot in ("lunch", "dinner"):
        typed_slot: MealSlot = slot  # type: ignore[assignment]
        if not _needs_meal_slot(current_eval.stops, typed_slot, day_start_minute, day_end_minute):
            continue
        nodes, current_eval, warn = await _insert_single_meal(
            nodes=nodes,
            baseline=current_eval,
            slot=typed_slot,
            candidate_restaurants=candidate_restaurants,
            used_restaurant_ids=used_restaurant_ids,
            route_cache=route_cache,
            day_start_minute=day_start_minute,
            day_end_minute=day_end_minute,
            start_anchor=start_anchor,
            end_anchor=end_anchor,
            dietary_restrictions=restrictions,
            meal_preference=meal_preference,
        )
        if warn is not None:
            warnings.append(warn)

    # Ensure final return leg to end_anchor is cached if last stop changed (e.g., dinner added).
    if end_anchor is not None and nodes:
        await route_cache.prefetch_leg(nodes[-1].poi, end_anchor)
        recomputed = _recompute_timeline(
            nodes, route_cache, day_start_minute, day_end_minute, start_anchor, end_anchor
        )
        if recomputed.stops:
            current_eval = recomputed

    return (
        current_eval.stops,
        current_eval.total_transit_min,
        current_eval.total_distance_m,
        warnings,
    )
