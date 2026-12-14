"""All the time maths. The AI never calculates times; this file does."""
from datetime import datetime, timedelta

BAG_MINUTES = 40  # time from landing until the passenger walks out
PASSPORT_MINUTES = 20  # extra time when the flight comes from outside Schengen

# Countries inside the Schengen area (no passport control when flying between them).
SCHENGEN_COUNTRIES = {
    "AT", "BE", "BG", "HR", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IS", "IT",
    "LV", "LI", "LT", "LU", "MT", "NL", "NO", "PL", "PT", "RO", "SK", "SI", "ES", "SE", "CH",
}


def to_clock(moment):
    """Turn a date-time into HH:MM, e.g. 15:40."""
    return moment.strftime("%H:%M")


def passport_control(origin_country):
    """True = outside Schengen, False = inside Schengen, "unknown" = no country given."""
    if not origin_country:
        return "unknown"
    return origin_country.upper() not in SCHENGEN_COUNTRIES


def wait_minutes(origin_country):
    """Minutes from landing until the passenger walks out: bags, plus passport control."""
    if passport_control(origin_country) is True:
        return BAG_MINUTES + PASSPORT_MINUTES
    return BAG_MINUTES  # inside Schengen, or country unknown


def expected_arrival(record):
    """The best guess for the landing time: actual, else estimated, else scheduled."""
    text = record.actual_arrival or record.estimated_arrival or record.scheduled_arrival
    return datetime.fromisoformat(text)


def leave_datetime(record, drive_minutes):
    """When to leave home: landing + wait (bags, passport) - drive. None if cancelled."""
    if record.status == "cancelled":
        return None
    walk_out = expected_arrival(record) + timedelta(minutes=wait_minutes(record.origin_country))
    return walk_out - timedelta(minutes=drive_minutes)


def build_context(record, drive_minutes, drive_source):
    """Return only the facts the AI is allowed to see (contract 2)."""
    scheduled = datetime.fromisoformat(record.scheduled_arrival)
    expected = expected_arrival(record)
    leave = leave_datetime(record, drive_minutes)

    minutes_late = round((expected - scheduled).total_seconds() / 60)
    control = passport_control(record.origin_country)

    return {
        "flight_number": record.flight_number,
        "status": record.status,
        "origin_city": record.origin_city,
        "arrival_airport": record.arrival_airport,
        "terminal": record.terminal,
        "scheduled_arrival_local": to_clock(scheduled),
        "expected_arrival_local": None if leave is None else to_clock(expected),
        "minutes_late": minutes_late,
        "drive_minutes": drive_minutes,
        "drive_source": drive_source,
        "passport_control": control,
        "bag_minutes": BAG_MINUTES,
        "passport_minutes": PASSPORT_MINUTES if control is True else 0,
        "wait_minutes": wait_minutes(record.origin_country),
        "will_update": record.status not in ("landed", "cancelled"),
        "leave_home_at": None if leave is None else to_clock(leave),
    }


if __name__ == "__main__":
    import json
    import sys

    from src.input_validation import validate_input

    with open(sys.argv[1]) as file:
        record = validate_input(json.load(file))
    context = build_context(record, record.drive_minutes_fallback or 35, "user_fallback")
    print(json.dumps(context, indent=2))
