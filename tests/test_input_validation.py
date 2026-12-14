"""Failure cases 1 and 2: bad flight records must be rejected."""
import pytest

from src.input_validation import InputError, validate_input


def test_good_record_is_accepted(good_record):
    """A complete, correct record passes input validation."""
    assert validate_input(good_record).flight_number == "LH400"


def test_missing_field_is_rejected(good_record):
    """A record without flight_date is rejected as missing_field."""
    del good_record["flight_date"]
    with pytest.raises(InputError) as problem:
        validate_input(good_record)
    assert "missing_field: flight_date" in str(problem.value)


def test_wrong_status_value_is_rejected(good_record):
    """A status that is not in the allowed list is rejected as invalid_value."""
    good_record["status"] = "boarding"
    with pytest.raises(InputError) as problem:
        validate_input(good_record)
    assert "invalid_value: status" in str(problem.value)


def test_non_string_time_is_rejected(good_record):
    """A time given as a number instead of text is rejected as invalid_type."""
    good_record["scheduled_arrival"] = 1505
    with pytest.raises(InputError) as problem:
        validate_input(good_record)
    assert "invalid_type: scheduled_arrival" in str(problem.value)


def test_time_without_timezone_is_rejected(good_record):
    """A time with no timezone like +01:00 is rejected as invalid_value."""
    good_record["scheduled_arrival"] = "2026-12-14T15:05:00"
    with pytest.raises(InputError) as problem:
        validate_input(good_record)
    assert "invalid_value: scheduled_arrival" in str(problem.value)


def test_text_drive_minutes_is_rejected(good_record):
    """Drive minutes written as words are rejected as invalid_type."""
    good_record["drive_minutes_fallback"] = "about half an hour"
    with pytest.raises(InputError) as problem:
        validate_input(good_record)
    assert "invalid_type: drive_minutes_fallback" in str(problem.value)


def test_landed_without_actual_arrival_is_rejected(good_record):
    """A landed flight must say when it actually arrived."""
    good_record["status"] = "landed"
    with pytest.raises(InputError) as problem:
        validate_input(good_record)
    assert "invalid_value: actual_arrival" in str(problem.value)


def test_record_that_is_not_a_dict_is_rejected():
    """Something that is not a JSON object is rejected as invalid_type."""
    with pytest.raises(InputError) as problem:
        validate_input(["not", "a", "record"])
    assert "invalid_type: record" in str(problem.value)


def test_bad_origin_country_is_rejected(good_record):
    """A departure country that is not a 2-letter code is rejected as invalid_value."""
    good_record["origin_country"] = "Spain"
    with pytest.raises(InputError) as problem:
        validate_input(good_record)
    assert "invalid_value: origin_country" in str(problem.value)
