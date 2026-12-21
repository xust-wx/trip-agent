from __future__ import annotations

import asyncio
import logging
import statistics

import httpx

from trip_agent.mcp_client import MapService, is_chain_hotel_poi, is_valid_hotel_poi
from trip_agent.mcp_client.amap_mcp import AMapAPIError
from trip_agent.schemas import BudgetScope, GeoPoint, GroundedPOI

logger = logging.getLogger(__name__)

HOTEL_MAX_CENTROID_KM = 6.0
HOTEL_SUBURB_PENALTY_START_KM = 8.0
HOTEL_FAR_SUBURB_KM = 15.0
HOTEL_HARD_MAX_KM = 10.0
_CENTROID_OUTLIER_KM = 40.0
HOTEL_AROUND_RADIUS_M = 6000
_HOTEL_BUDGET_SHARE = 0.40


def _distance_penalty(dist_km: float) -> float:
    """距核心景点质心 ≤8km 线性计分；>8km 施加陡峭超线性惩罚避免郊区锚点漂移。"""
    if dist_km <= HOTEL_SUBURB_PENALTY_START_KM:
        return dist_km
    over = dist_km - HOTEL_SUBURB_PENALTY_START_KM
    return dist_km + 12.0 + (over**1.6) * 2.5


def weighted_geo_centroid(pois: list[GroundedPOI]) -> GeoPoint:
    """Compute the outlier-resistant priority-weighted geographic centroid of grounded POIs."""
    if not pois:
        raise ValueError("Cannot compute centroid of an empty POI list.")

    effective_pois = pois
    if len(pois) >= 3:
        median_pt = GeoPoint(
            lng=statistics.median(p.location.lng for p in pois),
            lat=statistics.median(p.location.lat for p in pois),
        )
        inliers = [p for p in pois if median_pt.haversine_km(p.location) <= _CENTROID_OUTLIER_KM]
        if len(inliers) >= 2:
            effective_pois = inliers

    total_weight = 0.0
    weighted_lng = 0.0
    weighted_lat = 0.0
    for poi in effective_pois:
        weight = float(max(1, poi.priority))
        total_weight += weight
        weighted_lng += poi.location.lng * weight
        weighted_lat += poi.location.lat * weight

    return GeoPoint(lng=weighted_lng / total_weight, lat=weighted_lat / total_weight)


def _nightly_budget_guideline(
    budget_cny: float | None,
    days: int,
    budget_scope: BudgetScope,
    traveler_count: int,
) -> float | None:
    if budget_cny is None or budget_cny <= 0:
        return None
    effective_total = (
        budget_cny * max(1, traveler_count) if budget_scope == "per_person" else budget_cny
    )
    nights = max(1, days - 1)
    return (effective_total * _HOTEL_BUDGET_SHARE) / nights


def _budget_penalty(cost_cny: float, nightly_guideline: float | None) -> float:
    if nightly_guideline is None or nightly_guideline <= 0 or cost_cny <= nightly_guideline:
        return 0.0
    over_ratio = (cost_cny - nightly_guideline) / nightly_guideline
    return over_ratio * 2.5


def _dedup_by_poi_id(hotels: list[GroundedPOI]) -> list[GroundedPOI]:
    seen: set[str] = set()
    out: list[GroundedPOI] = []
    for hotel in hotels:
        if hotel.poi_id in seen:
            continue
        seen.add(hotel.poi_id)
        out.append(hotel)
    return out


def rank_hotels_by_centroid(
    hotels: list[GroundedPOI],
    pois: list[GroundedPOI],
    budget_cny: float | None = None,
    days: int = 1,
    budget_scope: BudgetScope = "total",
    traveler_count: int = 1,
) -> tuple[list[GroundedPOI], float]:
    """Rank hotel candidates by centroid proximity, rating, and nightly budget fit.

    Returns ``(ranked_hotels, min_centroid_distance_km)``; an empty hotel list
    yields ``([], float("inf"))``.
    """
    if not hotels:
        return [], float("inf")

    nightly_guideline = _nightly_budget_guideline(
        budget_cny=budget_cny,
        days=days,
        budget_scope=budget_scope,
        traveler_count=traveler_count,
    )

    def _price_value_penalty(cost: float, guideline: float | None) -> float:
        if guideline is not None and guideline > 0:
            penalty = _budget_penalty(cost, guideline)
            if cost <= 0:
                return penalty + 0.8
            if cost <= guideline and cost > guideline * 0.8:
                penalty += ((cost - guideline * 0.8) / guideline) * 0.6
            return penalty
        if cost <= 0:
            return 0.8
        if cost < 120.0:
            return 0.6
        if cost > 550.0:
            return min(2.2, (cost - 550.0) / 350.0 * 0.9)
        return 0.0

    def _hotel_score_components(hotel: GroundedPOI) -> tuple[float, float, float, float]:
        meta = hotel.raw_metadata or {}
        r_source = str(meta.get("rating_source") or "").strip().lower()
        raw_ctrip = meta.get("ctrip_rating")
        if r_source == "ctrip" or raw_ctrip is not None:
            ctrip_r: float | None = None
            if raw_ctrip is not None:
                try:
                    ctrip_r = float(raw_ctrip)
                except (TypeError, ValueError):
                    ctrip_r = None
            if ctrip_r is None and hotel.rating is not None:
                ctrip_r = hotel.rating
            if ctrip_r is not None:
                rating_pen = max(0.0, 5.0 - ctrip_r) * 3.0
                ctrip_bon = -1.8 if meta.get("ctrip_recommended", True) else -1.0
                rating_tie = ctrip_r
            else:
                rating_pen = 1.5
                ctrip_bon = -1.4
                rating_tie = 4.5
        elif r_source == "amap":
            # 显式忽略高德地图评分，避免非携程评价干扰排序
            rating_pen = 2.4
            ctrip_bon = 0.0
            rating_tie = 4.0
        else:
            r = hotel.rating if hotel.rating is not None else 4.0
            rating_pen = max(0.0, 5.0 - r) * 2.4
            ctrip_bon = 0.0
            rating_tie = r

        hotel_type = str(meta.get("type") or "")
        is_chain = is_chain_hotel_poi(hotel.name, hotel_type, meta)
        chain_bon = -1.5 if is_chain else (0.6 if r_source else 0.0)
        return rating_tie, rating_pen, ctrip_bon, chain_bon

    def _no_poi_sort_key(h: GroundedPOI) -> tuple[float, float, float, str]:
        rating_tie, rating_penalty, ctrip_bonus, chain_bonus = _hotel_score_components(h)
        ctrip_price_bonus = -0.3 if h.price_source == "ctrip_reference" else 0.0
        total = (
            _price_value_penalty(h.estimated_cost_cny, nightly_guideline)
            + rating_penalty
            + ctrip_bonus
            + chain_bonus
            + ctrip_price_bonus
        )
        return total, -rating_tie, h.estimated_cost_cny, h.poi_id

    if not pois:
        return sorted(hotels, key=_no_poi_sort_key), float("inf")

    centroid = weighted_geo_centroid(pois)
    scored: list[tuple[tuple[float, float, float, float, str], GroundedPOI]] = []
    min_km = float("inf")

    for hotel in hotels:
        dist_km = centroid.haversine_km(hotel.location)
        min_km = min(min_km, dist_km)
        rating_tie, rating_penalty, ctrip_bonus, chain_bonus = _hotel_score_components(hotel)
        p_penalty = _price_value_penalty(hotel.estimated_cost_cny, nightly_guideline)
        hotel_type = str((hotel.raw_metadata or {}).get("type") or "")
        is_formal_hotel = any(w in hotel.name for w in ("酒店", "宾馆", "饭店")) or any(
            k in hotel_type for k in ("宾馆酒店", "星级", "连锁")
        )
        formal_bonus = -0.6 if is_formal_hotel else 0.0
        ctrip_price_bonus = -0.3 if hotel.price_source == "ctrip_reference" else 0.0
        total_cost = (
            _distance_penalty(dist_km)
            + rating_penalty
            + p_penalty
            + formal_bonus
            + ctrip_bonus
            + chain_bonus
            + ctrip_price_bonus
        )
        sort_key = (total_cost, dist_km, -rating_tie, hotel.estimated_cost_cny, hotel.poi_id)
        scored.append((sort_key, hotel))

    scored.sort(key=lambda item: item[0])
    return [item[1] for item in scored], min_km


async def select_or_enrich_hotels(
    map_service: MapService,
    pois: list[GroundedPOI],
    candidate_hotels: list[GroundedPOI],
    city: str,
    budget_cny: float | None = None,
    days: int = 1,
    budget_scope: BudgetScope = "total",
    traveler_count: int = 1,
) -> list[GroundedPOI]:
    """Rank hotels around the POI centroid, enriching via around-search if nearest > 6 km."""
    deduped_raw = _dedup_by_poi_id(candidate_hotels)
    filtered_init = [
        h
        for h in deduped_raw
        if is_valid_hotel_poi(
            h.name,
            str((h.raw_metadata or {}).get("type") or ""),
            h.category,
            h.raw_metadata,
        )
    ]
    deduped = filtered_init if filtered_init else deduped_raw
    if not pois:
        ranked_no_pois, _ = rank_hotels_by_centroid(
            deduped,
            pois,
            budget_cny=budget_cny,
            days=days,
            budget_scope=budget_scope,
            traveler_count=traveler_count,
        )
        return ranked_no_pois

    ranked, min_km = rank_hotels_by_centroid(
        deduped,
        pois,
        budget_cny=budget_cny,
        days=days,
        budget_scope=budget_scope,
        traveler_count=traveler_count,
    )
    centroid = weighted_geo_centroid(pois)

    def _filter_far_hotels(hotels_list: list[GroundedPOI]) -> list[GroundedPOI]:
        urban = [h for h in hotels_list if centroid.haversine_km(h.location) <= HOTEL_HARD_MAX_KM]
        return urban if urban else hotels_list

    top_dist_km = centroid.haversine_km(ranked[0].location) if ranked else float("inf")
    if min_km <= HOTEL_MAX_CENTROID_KM and top_dist_km <= HOTEL_SUBURB_PENALTY_START_KM:
        return _filter_far_hotels(ranked)
    try:
        raw_hits = await map_service.search_around(
            centroid,
            keywords="连锁酒店",
            radius_m=HOTEL_AROUND_RADIUS_M,
        )
        if not raw_hits:
            raw_hits = await map_service.search_around(
                centroid,
                keywords="酒店",
                radius_m=HOTEL_AROUND_RADIUS_M,
            )
    except (AMapAPIError, httpx.HTTPError, TimeoutError, RuntimeError, OSError) as exc:
        logger.warning("Hotel around-search failed near %s (%s): %s", city, centroid, exc)
        return ranked

    merged_by_id: dict[str, GroundedPOI] = {hotel.poi_id: hotel for hotel in deduped}
    if raw_hits:
        grounded_results = await asyncio.gather(
            *(
                map_service._raw_to_grounded(
                    raw_item,
                    city=city,
                    fallback_category="hotel",
                    duration_min=30,
                )
                for raw_item in raw_hits
            ),
            return_exceptions=True,
        )
        for grounded in grounded_results:
            if isinstance(grounded, BaseException):
                if isinstance(
                    grounded,
                    (
                        AMapAPIError,
                        httpx.HTTPError,
                        TimeoutError,
                        RuntimeError,
                        OSError,
                        ValueError,
                    ),
                ):
                    logger.warning(
                        "Hotel grounding failed during around-search near %s: %s", city, grounded
                    )
                    continue
                if isinstance(grounded, Exception):
                    logger.warning("Unexpected hotel grounding error near %s: %s", city, grounded)
                    continue
                raise grounded
            if grounded is None or not is_valid_hotel_poi(
                grounded.name,
                str((grounded.raw_metadata or {}).get("type") or ""),
                grounded.category,
                grounded.raw_metadata,
            ):
                continue
            if grounded.poi_id not in merged_by_id:
                merged_by_id[grounded.poi_id] = grounded

    enriched_ranked, _ = rank_hotels_by_centroid(
        list(merged_by_id.values()),
        pois,
        budget_cny=budget_cny,
        days=days,
        budget_scope=budget_scope,
        traveler_count=traveler_count,
    )
    return _filter_far_hotels(enriched_ranked)
