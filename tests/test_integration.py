"""Failure case 6 (duplicates) plus end-to-end checks of integration.run."""
import json

from src import integration

GOOD_ANSWER = {"category": "delayed", "message": "Leave home at 15:45."}


class FakeAI:
    """A stand-in for llm_transform.transform that counts how often it is called."""

    def __init__(self):
        self.calls = 0

    def __call__(self, context):
        self.calls += 1
        return dict(GOOD_ANSWER), "llm", []


def fake_drive(record):
    """A stand-in for Google Routes: always 35 minutes."""
    return 35, "user_fallback"


def test_second_run_is_duplicate_and_skips_ai(good_record, tmp_path, monkeypatch):
    """Running the same input twice: the second is duplicate_skipped, with no AI call."""
    ai = FakeAI()
    monkeypatch.setattr(integration, "transform", ai)
    sent = []
    log = tmp_path / "sent_log.jsonl"

    def send(payload):
        sent.append(payload)
        return 99

    first = integration.run(good_record, send=send, log_path=log, get_drive=fake_drive)
    second = integration.run(good_record, send=send, log_path=log, get_drive=fake_drive)

    assert first["status"] == "sent"
    assert second["status"] == "duplicate_skipped"
    assert ai.calls == 1
    assert len(sent) == 1


def test_new_leave_time_is_not_a_duplicate(good_record, tmp_path, monkeypatch):
    """If the estimated arrival changes, the leave time changes and it is sent again."""
    ai = FakeAI()
    monkeypatch.setattr(integration, "transform", ai)
    log = tmp_path / "sent_log.jsonl"
    integration.run(good_record, send=lambda p: 1, log_path=log, get_drive=fake_drive)
    good_record["estimated_arrival"] = "2026-12-14T16:10:00+01:00"
    again = integration.run(good_record, send=lambda p: 2, log_path=log, get_drive=fake_drive)
    assert again["status"] == "sent"
    assert ai.calls == 2


def test_sent_message_is_written_to_the_log(good_record, tmp_path, monkeypatch):
    """After a successful send, one evidence line with the message_id is logged."""
    monkeypatch.setattr(integration, "transform", FakeAI())
    log = tmp_path / "sent_log.jsonl"
    integration.run(good_record, send=lambda p: 42, log_path=log, get_drive=fake_drive)
    lines = log.read_text().strip().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["message_id"] == 42


def test_bad_input_is_rejected_and_nothing_is_sent(good_record, tmp_path, monkeypatch):
    """A record with a missing field returns status rejected and never reaches the AI."""
    ai = FakeAI()
    monkeypatch.setattr(integration, "transform", ai)
    del good_record["status"]
    result = integration.run(good_record, send=lambda p: 1,
                             log_path=tmp_path / "log.jsonl", get_drive=fake_drive)
    assert result["status"] == "rejected"
    assert "missing_field: status" in result["errors"]
    assert ai.calls == 0


def test_telegram_failure_gives_failed_and_no_log(good_record, tmp_path, monkeypatch):
    """If sending fails, the result is failed and nothing is written to the log."""
    monkeypatch.setattr(integration, "transform", FakeAI())
    log = tmp_path / "sent_log.jsonl"

    def broken_send(payload):
        raise integration.DestinationError("destination_failed: 500 after 4 tries")

    result = integration.run(good_record, send=broken_send, log_path=log, get_drive=fake_drive)
    assert result["status"] == "failed"
    assert "destination_failed" in result["errors"]
    assert not log.exists()


def test_bad_ai_twice_still_sends_fallback_message(good_record, tmp_path, monkeypatch):
    """With a bad AI answer twice, the real transform falls back and the flow still sends."""
    from src import llm_transform

    def bad_ask(context):
        return "not json"

    def transform_with_bad_ai(context):
        return llm_transform.transform(context, ask=bad_ask)

    monkeypatch.setattr(integration, "transform", transform_with_bad_ai)
    result = integration.run(good_record, send=lambda p: 7,
                             log_path=tmp_path / "log.jsonl", get_drive=fake_drive)
    assert result["status"] == "sent"
    assert result["message_source"] == "fallback"
    assert len(result["llm_errors"]) == 2
