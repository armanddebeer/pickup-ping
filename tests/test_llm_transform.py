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


# ---------- friendly style, passport sentence, no invented numbers ----------

from src.llm_transform import fallback_message

FRIENDLY = dict(CONTEXT, origin_city="Madrid", passport_control=False, bag_minutes=40,
                passport_minutes=0, wait_minutes=40, will_update=True)
OUTSIDE = dict(FRIENDLY, origin_city="New York", passport_control=True, passport_minutes=20,
               wait_minutes=60, leave_home_at="15:45")


def answer_with(message):
    return json.dumps({"category": "delayed", "message": message})


def test_friendly_ai_message_with_emoji_is_accepted():
    msg = ("LH400 from Madrid is running about 35 minutes late. It should land at 15:40. "
           "Bags usually take around 40 minutes, and the drive is about 35 minutes. "
           "🚗 Leave home at 15:45. I'll message you again if anything changes.")
    answer, source, errors = transform(FRIENDLY, ask=make_ask([answer_with(msg)]))
    assert source == "llm"


def test_invented_minutes_are_rejected():
    msg = "LH400 is about 50 minutes late. 🚗 Leave home at 15:45."
    answer, source, errors = transform(FRIENDLY, ask=make_ask([answer_with(msg)] * 2))
    assert source == "fallback"
    assert errors[0] == "attempt 1: llm_invented_number"


def test_outside_schengen_message_must_mention_passport_control():
    msg = "LH400 is running about 35 minutes late. 🚗 Leave home at 15:45."
    answer, source, errors = transform(OUTSIDE, ask=make_ask([answer_with(msg)] * 2))
    assert source == "fallback"
    assert errors[0] == "attempt 1: llm_missing_passport"
    assert "passport control" in answer["message"]


def test_outside_schengen_message_with_passport_sentence_is_accepted():
    msg = ("LH400 from New York should land at 15:40. It's coming from outside Schengen, "
           "so I've added 20 minutes for passport control. 🚗 Leave home at 15:45.")
    answer, source, errors = transform(OUTSIDE, ask=make_ask([answer_with(msg)]))
    assert source == "llm"


def test_python_template_matches_the_approved_wording():
    text = fallback_message(FRIENDLY)["message"]
    assert text == ("LH400 from Madrid is running about 35 minutes late. It should land at 15:40 at Terminal 1. "
                    "Bags usually take around 40 minutes, and the drive is about 35 minutes. "
                    "🚗 Leave home at 15:45. I'll message you again if anything changes.")


def test_python_template_adds_passport_sentence_and_stays_under_300_characters():
    context = dict(OUTSIDE, origin_city="Frankfurt am Main", minutes_late=170)
    text = fallback_message(context)["message"]
    assert "outside Schengen, so I've added 20 minutes for passport control" in text
    assert len(text) <= 300


def test_template_does_not_promise_updates_once_landed():
    context = dict(FRIENDLY, status="landed", will_update=False)
    assert "message you again" not in fallback_message(context)["message"]
