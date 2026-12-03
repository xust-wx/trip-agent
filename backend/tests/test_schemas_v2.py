from __future__ import annotations

import pytest
from pydantic import ValidationError

from trip_agent.schemas import (
    EditPatch,
    GeoPoint,
    GroundedPOI,
    TripIntent,
    TripRequest,
    UserPreferences,
    WeatherDay,
)


def test_trip_intent_allows_empty_destination_for_entry_b() -> None:
    intent = TripIntent(
        days=3,
        budget_cny=3000,
        budget_scope="per_person",
        traveler_count=2,
        preferences=["美食", "暖和"],
    )
    assert intent.destination is None
    assert intent.budget_scope == "per_person"
    assert intent.traveler_count == 2


def test_trip_request_requires_destination_days_start_date() -> None:
    with pytest.raises(ValidationError):
        TripRequest(destination="杭州", days=3)  # type: ignore[call-arg]

    intent = TripIntent(
        days=3,
        budget_cny=4000,
        budget_scope="total",
        traveler_count=2,
        origin_city="上海",
    )
    with pytest.raises(ValueError):
        TripRequest.from_intent(intent, start_date="2026-12-10")

    req = TripRequest.from_intent(intent, destination="杭州", start_date="2026-12-10")
    assert req.destination == "杭州"
    assert req.start_date == "2026-12-10"
    assert req.origin_city == "上海"
    assert req.traveler_count == 2


def test_grounded_poi_price_confidence_and_weather_confidence() -> None:
    poi = GroundedPOI(
        poi_id="P1",
        name="西湖",
        city="杭州",
        location=GeoPoint(lng=120.15, lat=30.25),
        price_source="amap_verified",
        price_confidence="high",
        source="search",
    )
    assert poi.price_source == "amap_verified"
    assert poi.price_confidence == "high"

    w = WeatherDay(
        date="2026-12-15",
        day_weather="多云",
        temp_max_c=16.5,
        temp_min_c=7.0,
        precipitation_prob=20,
        suitability_score=88,
        confidence="medium",
    )
    assert w.confidence == "medium"
    assert w.temp_max_c == 16.5


def test_edit_patch_and_user_preferences_defaults() -> None:
    patch = EditPatch(target_days=[2], remove_poi_ids=["MOCK_BJ_001"], indoor_only_days=[2])
    assert patch.target_days == [2]
    prefs = UserPreferences(user_id="u-1", origin_city="北京", dietary_restrictions=["不吃辣"])
    assert prefs.origin_city == "北京"


def test_trip_request_rejects_invalid_iso_start_date() -> None:
    with pytest.raises(ValidationError):
        TripRequest(destination="杭州", days=3, start_date="abcdefgh")
    with pytest.raises(ValidationError):
        TripRequest(destination="杭州", days=3, start_date="2026-02-30")
