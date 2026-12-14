"""Failure cases 3 and 4: bad AI answers get one retry, then the fallback."""
import json

from src.llm_transform import transform

CONTEXT = {
    "flight_number": "LH400",
    "status": "delayed",
    "arrival_airport": "FRA",
    "terminal": "1",
    "scheduled_arrival_local": "15:05",
    "expected_arrival_local": "15:40",
    "minutes_late": 35,
    "drive_minutes": 35,
    "drive_source": "user_fallback",
    "leave_home_at": "15:45",
}

GOOD_ANSWER = json.dumps({"category": "delayed", "message": "Leave home at 15:45."})


def make_ask(answers):
    """Build a fake AI that returns the given answers one by one and counts calls."""
    calls = []

    def ask(context):
        calls.append(context)
        return answers[len(calls) - 1]

    ask.calls = calls
    return ask


def test_good_answer_is_used_first_time():
    """A valid AI answer is accepted with no retry."""
    ask = make_ask([GOOD_ANSWER])
    answer, source, errors = transform(CONTEXT, ask=ask)
    assert source == "llm"
    assert errors == []
    assert len(ask.calls) == 1


def test_non_json_twice_uses_fallback():
    """If the AI sends non-JSON twice, we retry once and then use the fallback."""
    ask = make_ask(["Sure! Leave at 15:45", "still not json"])
    answer, source, errors = transform(CONTEXT, ask=ask)
    assert source == "fallback"
    assert len(ask.calls) == 2
    assert errors == ["attempt 1: llm_invalid_json", "attempt 2: llm_invalid_json"]
    assert "15:45" in answer["message"]


def test_non_json_then_good_answer_recovers():
    """One bad answer followed by a good one still counts as an AI answer."""
    ask = make_ask(["not json", GOOD_ANSWER])
    answer, source, errors = transform(CONTEXT, ask=ask)
    assert source == "llm"
    assert len(errors) == 1


def test_missing_field_twice_uses_fallback():
    """If the AI JSON has no 'message' twice, we retry once and then use the fallback."""
    no_message = json.dumps({"category": "delayed"})
    ask = make_ask([no_message, no_message])
    answer, source, errors = transform(CONTEXT, ask=ask)
    assert source == "fallback"
    assert len(ask.calls) == 2
    assert errors == ["attempt 1: llm_missing_field: message",
                      "attempt 2: llm_missing_field: message"]
    assert answer["category"] == "delayed"


def test_invented_time_uses_fallback():
    """An AI message with a time we never gave it is rejected and replaced."""
    invented = json.dumps({"category": "delayed", "message": "Leave at 14:10."})
    ask = make_ask([invented, invented])
    answer, source, errors = transform(CONTEXT, ask=ask)
    assert source == "fallback"
    assert "llm_invented_time" in errors[0]


def test_too_long_message_twice_uses_fallback():
    """An AI message over 300 characters is rejected twice, then the fallback is used."""
    long_answer = json.dumps({"category": "delayed", "message": "Leave home at 15:45. " + "x" * 300})
    ask = make_ask([long_answer, long_answer])
    answer, source, errors = transform(CONTEXT, ask=ask)
    assert source == "fallback"
    assert errors == ["attempt 1: llm_message_too_long", "attempt 2: llm_message_too_long"]
    assert len(answer["message"]) <= 300
