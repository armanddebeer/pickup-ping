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
