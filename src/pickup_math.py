"""All the time maths. The AI never calculates times; this file does."""
from datetime import datetime, timedelta

BAG_MINUTES = 40  # time from landing until the passenger walks out


def to_clock(moment):
    """Turn a date-time into HH:MM, e.g. 15:40."""
    return moment.strftime("%H:%M")


def build_context(record, drive_minutes, drive_source):
    """Return only the facts the AI is allowed to see (contract 2)."""
    scheduled = datetime.fromisoformat(record.scheduled_arrival)
    expected_text = record.actual_arrival or record.estimated_arrival
    expected = datetime.fromisoformat(expected_text) if expected_text else scheduled

    minutes_late = round((expected - scheduled).total_seconds() / 60)

    if record.status == "cancelled":
        expected_clock = None
        leave_home_at = None
    else:
        walk_out = expected + timedelta(minutes=BAG_MINUTES)
        leave = walk_out - timedelta(minutes=drive_minutes)
        expected_clock = to_clock(expected)
        leave_home_at = to_clock(leave)

    return {
        "flight_number": record.flight_number,
        "status": record.status,
        "arrival_airport": record.arrival_airport,
        "terminal": record.terminal,
        "scheduled_arrival_local": to_clock(scheduled),
        "expected_arrival_local": expected_clock,
        "minutes_late": minutes_late,
        "drive_minutes": drive_minutes,
        "drive_source": drive_source,
        "leave_home_at": leave_home_at,
    }


if __name__ == "__main__":
    import json
    import sys

    from src.input_validation import validate_input

    with open(sys.argv[1]) as file:
        record = validate_input(json.load(file))
    context = build_context(record, record.drive_minutes_fallback or 35, "user_fallback")
    print(json.dumps(context, indent=2))