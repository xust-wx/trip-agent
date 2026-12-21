"""Spatio-temporal clustering & TSPTW optimization engine (Phase 2)."""

from trip_agent.optimizer.clustering import PACE_CAPACITY_MIN, DayContext, cluster_pois_into_days
from trip_agent.optimizer.critic import (
    CostBreakdown,
    estimate_trip_cost,
    evaluate_itinerary,
    suggest_budget_downgrade,
)
from trip_agent.optimizer.engine import (
    OptimizationResult,
    QuickEditOutcome,
    RepairStepOutcome,
    apply_partial_replan,
    apply_quick_edit,
    compute_baselines,
    compute_single_repair_step,
    optimize_itinerary,
)
from trip_agent.optimizer.hotel_anchor import (
    HOTEL_AROUND_RADIUS_M,
    HOTEL_MAX_CENTROID_KM,
    rank_hotels_by_centroid,
    select_or_enrich_hotels,
    weighted_geo_centroid,
)
from trip_agent.optimizer.meals import (
    DINNER_WINDOW,
    LUNCH_WINDOW,
    filter_restaurants_by_dietary,
    insert_meals_into_day,
)
from trip_agent.optimizer.tsptw import DayScheduleResult, solve_day_tsptw

__all__ = [
    "DINNER_WINDOW",
    "HOTEL_AROUND_RADIUS_M",
    "HOTEL_MAX_CENTROID_KM",
    "LUNCH_WINDOW",
    "PACE_CAPACITY_MIN",
    "CostBreakdown",
    "DayContext",
    "DayScheduleResult",
    "OptimizationResult",
    "QuickEditOutcome",
    "RepairStepOutcome",
    "apply_partial_replan",
    "apply_quick_edit",
    "cluster_pois_into_days",
    "compute_baselines",
    "compute_single_repair_step",
    "estimate_trip_cost",
    "evaluate_itinerary",
    "filter_restaurants_by_dietary",
    "insert_meals_into_day",
    "optimize_itinerary",
    "rank_hotels_by_centroid",
    "select_or_enrich_hotels",
    "solve_day_tsptw",
    "suggest_budget_downgrade",
    "weighted_geo_centroid",
]
