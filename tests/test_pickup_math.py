"""Happy path for the pickup maths (Python does the sums, never the AI)."""
from src.input_validation import validate_input
from src.pickup_math import build_context


def test_leave_time_is_landing_plus_bag_time_minus_drive(good_record):
    """Landing 15:40 + 40 min bag time - 35 min drive = leave home at 15:45."""
    record = validate_input(good_record)
    context = build_context(record, 35, "user_fallback")
    assert context["expected_arrival_local"] == "15:40"
    assert context["leave_home_at"] == "15:45"
    assert context["minutes_late"] == 35


def test_cancelled_flight_has_no_times(good_record):
    """A cancelled flight gets no expected arrival and no leave time."""
    good_record["status"] = "cancelled"
    good_record["estimated_arrival"] = None
    context = build_context(validate_input(good_record), 35, "user_fallback")
    assert context["expected_arrival_local"] is None
    assert context["leave_home_at"] is None


# ---------- passport control: Schengen or not ----------

import pytest

from src.pickup_math import PASSPORT_MINUTES, SCHENGEN_COUNTRIES, passport_control, wait_minutes


def test_schengen_flight_waits_only_for_bags(good_record):
    """Madrid (ES) is inside Schengen: 40 minutes, no passport control."""
    good_record["origin_country"] = "ES"
    context = build_context(validate_input(good_record), 35, "user_fallback")
    assert context["passport_control"] is False
    assert context["wait_minutes"] == 40
    assert context["leave_home_at"] == "15:45"


def test_non_schengen_flight_adds_passport_time(good_record):
    """New York (US) is outside Schengen: 40 + 20 = 60 minutes, so leave 20 minutes later."""
    good_record["origin_country"] = "US"
    context = build_context(validate_input(good_record), 35, "user_fallback")
    assert context["passport_control"] is True
    assert context["passport_minutes"] == PASSPORT_MINUTES == 20
    assert context["wait_minutes"] == 60
    assert context["leave_home_at"] == "16:05"


def test_unknown_country_uses_bag_time_and_says_unknown(good_record):
    """No country in the data: use 40 minutes and mark passport_control as unknown."""
    context = build_context(validate_input(good_record), 35, "user_fallback")
    assert context["passport_control"] == "unknown"
    assert context["wait_minutes"] == 40
    assert context["leave_home_at"] == "15:45"


@pytest.mark.parametrize("country", ["GB", "IE", "CY", "TR", "US", "AE", "ZA"])
def test_countries_outside_schengen(country):
    assert passport_control(country) is True
    assert wait_minutes(country) == 60


@pytest.mark.parametrize("country", ["DE", "es", "FR", "CH", "NO", "IS", "HR", "BG", "RO"])
def test_countries_inside_schengen(country):
    assert passport_control(country) is False
    assert wait_minutes(country) == 40


def test_schengen_list_has_29_countries():
    assert len(SCHENGEN_COUNTRIES) == 29
