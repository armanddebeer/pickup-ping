"""Evidence of failed and handled-failure runs: evidence/run_log.jsonl (Day 4)."""
import json

from src import integration, llm_transform


class FakeAI:
    """A stand-in for the AI step that always writes a good message."""

    def __call__(self, context):
        return {"category": "delayed", "message": "Leave home at 15:45."}, "llm", []


def fake_drive(record):
    return 35, "user_fallback"


def read_runs(tmp_path):
    path = tmp_path / "run_log.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def transform_with_bad_ai(context):
    """The real transform, but the AI always answers with broken JSON."""
    return llm_transform.transform(context, ask=lambda ctx: "not json")


def test_rejected_input_is_logged(good_record, tmp_path, monkeypatch):
    monkeypatch.setattr(integration, "transform", FakeAI())
    del good_record["status"]
    integration.run(good_record, dry_run=True, log_path=tmp_path / "sent_log.jsonl",
                    get_drive=fake_drive)
    runs = read_runs(tmp_path)
    assert len(runs) == 1
    assert runs[0]["outcome"] == "rejected"
    assert runs[0]["is_failure"] is True
    assert runs[0]["error_type"] == "missing_field"
    assert "missing_field: status" in runs[0]["errors"]
    assert runs[0]["request_id"] == "req-test-1"


def test_duplicate_is_logged(good_record, tmp_path, monkeypatch):
    monkeypatch.setattr(integration, "transform", FakeAI())
    log = tmp_path / "sent_log.jsonl"
    integration.run(good_record, send=lambda p: 1, log_path=log, get_drive=fake_drive)
    integration.run(good_record, send=lambda p: 2, log_path=log, get_drive=fake_drive)
    runs = read_runs(tmp_path)
    assert [r["outcome"] for r in runs] == ["sent", "duplicate_skipped"]
    assert runs[1]["is_failure"] is True
    assert runs[1]["idempotency_key"] == "req-test-1:delayed:15:45"


def test_telegram_failure_is_logged_but_not_in_sent_log(good_record, tmp_path, monkeypatch):
    monkeypatch.setattr(integration, "transform", FakeAI())
    log = tmp_path / "sent_log.jsonl"

    def broken_send(payload):
        raise integration.DestinationError("destination_failed: 500 after 4 tries")

    integration.run(good_record, send=broken_send, log_path=log, get_drive=fake_drive)
    runs = read_runs(tmp_path)
    assert runs[-1]["outcome"] == "failed"
    assert runs[-1]["error_type"] == "destination_failed"
    assert not log.exists()  # a failed send can still be retried later


def test_ai_fallback_is_logged_as_handled_failure(good_record, tmp_path, monkeypatch):
    monkeypatch.setattr(integration, "transform", transform_with_bad_ai)
    result = integration.run(good_record, dry_run=True, log_path=tmp_path / "sent_log.jsonl",
                             get_drive=fake_drive)
    assert result["message_source"] == "fallback"
    runs = read_runs(tmp_path)
    assert runs[-1]["outcome"] == "dry_run_with_fallback"
    assert runs[-1]["is_failure"] is True
    assert runs[-1]["error_type"] == "llm_invalid_json"
    assert len(runs[-1]["llm_errors"]) == 2


def test_missing_chat_id_is_logged_as_rejected(good_record, tmp_path, monkeypatch):
    monkeypatch.setattr(integration, "transform", FakeAI())
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "")
    result = integration.run(good_record, dry_run=True, log_path=tmp_path / "sent_log.jsonl",
                             get_drive=fake_drive)
    assert result["status"] == "rejected"
    runs = read_runs(tmp_path)
    assert runs[-1]["outcome"] == "rejected"
    assert runs[-1]["errors"] == "output_invalid: chat_id"


def test_dry_run_success_is_logged_and_not_a_failure(good_record, tmp_path, monkeypatch):
    monkeypatch.setattr(integration, "transform", FakeAI())
    integration.run(good_record, dry_run=True, log_path=tmp_path / "sent_log.jsonl",
                    get_drive=fake_drive)
    runs = read_runs(tmp_path)
    assert runs[-1]["outcome"] == "dry_run"
    assert runs[-1]["is_failure"] is False
    assert runs[-1]["mode"] == "dry_run"


def test_run_log_never_contains_the_home_address_or_message(good_record, tmp_path, monkeypatch):
    monkeypatch.setattr(integration, "transform", FakeAI())
    log = tmp_path / "sent_log.jsonl"
    integration.run(good_record, send=lambda p: 1, log_path=log, get_drive=fake_drive)
    integration.run(good_record, dry_run=True, log_path=log, get_drive=fake_drive)
    del good_record["flight_date"]
    integration.run(good_record, dry_run=True, log_path=log, get_drive=fake_drive)
    text = (tmp_path / "run_log.jsonl").read_text()
    assert "Kaiserstrasse" not in text
    assert "Leave home" not in text
    assert "dummy-token" not in text


def test_damaged_sent_log_line_does_not_crash_duplicate_check(good_record, tmp_path, monkeypatch):
    """A half-written line in the sent log is skipped, and duplicates are still found."""
    monkeypatch.setattr(integration, "transform", FakeAI())
    log = tmp_path / "sent_log.jsonl"
    integration.run(good_record, send=lambda p: 1, log_path=log, get_drive=fake_drive)
    with log.open("a") as handle:
        handle.write('{"request_id": "broken", "idempotency_ke\n')
        handle.write('"just a string"\n')
    again = integration.run(good_record, send=lambda p: 2, log_path=log, get_drive=fake_drive)
    assert again["status"] == "duplicate_skipped"
