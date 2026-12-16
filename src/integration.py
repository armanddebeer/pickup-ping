"""Pick Up Ping: run the whole flow for one flight record.

input check -> pickup maths -> AI message -> payload check -> duplicate check -> Telegram -> evidence log

Every run also writes one line to evidence/run_log.jsonl with its outcome (sent, dry_run,
rejected, duplicate_skipped, failed, or ..._with_fallback), so failed runs leave proof too.
"""
import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from src.flight_client import SourceError, get_record
from src.input_validation import InputError, validate_input
from src.llm_transform import transform
from src.output_validation import OutputError, build_payload
from src.pickup_math import build_context
from src.routes_client import get_drive_minutes
from src.telegram_client import DestinationError, send_message

SENT_LOG = Path("evidence/sent_log.jsonl")
RUN_LOG_NAME = "run_log.jsonl"  # every run's outcome, including failures (next to the sent log)

# Outcomes that are a failure or a handled failure. Every run is logged,
# but these are the ones that prove the failure handling works.
FAILURE_OUTCOMES = ("rejected", "duplicate_skipped", "failed",
                    "sent_with_fallback", "dry_run_with_fallback")


def make_key(record, context):
    """Same flight + same status + same leave time = same message."""
    return f"{record.request_id}:{record.status}:{context['leave_home_at'] or 'none'}"


def already_sent(key, log_path=SENT_LOG):
    """True if this key is already in the evidence log."""
    if not log_path.exists():
        return False
    with log_path.open() as log:
        for line in log:
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue  # a damaged line is skipped instead of crashing the run
            if isinstance(entry, dict) and entry.get("idempotency_key") == key:
                return True
    return False


def run_log_path(log_path=SENT_LOG):
    """The run log lives in the same folder as the sent log."""
    return Path(log_path).parent / RUN_LOG_NAME


def safe_request_id(data):
    """The request_id of the input, if it is a short piece of text. Never anything else."""
    if isinstance(data, dict) and isinstance(data.get("request_id"), str):
        return data["request_id"].strip()[:80] or None
    return None


def safe_flight_number(data):
    """The flight_number of the input, if it is a short piece of text. Never anything else."""
    if isinstance(data, dict) and isinstance(data.get("flight_number"), str):
        return data["flight_number"].strip()[:20] or None
    return None


def error_types(errors):
    """'missing_field: status; invalid_value: x' -> ['missing_field', 'invalid_value']."""
    if not errors:
        return []
    kinds = []
    for part in str(errors).split(";"):
        kind = part.split(":")[0].strip()
        if kind and kind not in kinds:
            kinds.append(kind)
    return kinds


def log_run(outcome, log_path=SENT_LOG, request_id=None, flight_number=None, error_type=None,
           errors=None, idempotency_key=None, message_source=None, llm_errors=None, mode=None):
    """Add one line to evidence/run_log.jsonl. Only safe fields: never the home address,
    the message text, keys or tokens."""
    entry = {
        "logged_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "outcome": outcome,
        "is_failure": outcome in FAILURE_OUTCOMES,
        "request_id": request_id,
        "flight_number": flight_number,
        "error_type": error_type,
        "errors": errors,
        "idempotency_key": idempotency_key,
        "message_source": message_source,
        "llm_errors": list(llm_errors) if llm_errors else [],
        "mode": mode,
    }
    path = run_log_path(log_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as log:
        log.write(json.dumps(entry) + "\n")


def write_evidence(entry, log_path=SENT_LOG):
    """Add one line to the evidence log (only after Telegram said ok)."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a") as log:
        log.write(json.dumps(entry) + "\n")


def run(data, dry_run=False, send=send_message, log_path=SENT_LOG, get_drive=get_drive_minutes):
    """Run every step, log the outcome to the run log, and return a result dict.
    Never crashes on bad data."""
    mode = "dry_run" if dry_run else "live"
    try:
        record = validate_input(data)
    except InputError as exc:
        errors = str(exc)
        log_run("rejected", log_path, request_id=safe_request_id(data),
                flight_number=safe_flight_number(data),
                error_type=(error_types(errors) or ["invalid_input"])[0], errors=errors, mode=mode)
        return {"status": "rejected", "errors": errors}

    drive_minutes, drive_source = get_drive(record)
    context = build_context(record, drive_minutes, drive_source)
    key = make_key(record, context)
    ids = {"request_id": record.request_id, "flight_number": record.flight_number,
           "idempotency_key": key, "mode": mode}
    if already_sent(key, log_path):  # checked before the AI, so no wasted AI call
        log_run("duplicate_skipped", log_path, error_type="duplicate_skipped", **ids)
        return {"request_id": record.request_id, "idempotency_key": key,
                "status": "duplicate_skipped"}

    answer, source, llm_errors = transform(context)
    ids.update({"message_source": source, "llm_errors": llm_errors})
    # The AI failed twice and Python wrote the message: a handled failure.
    fell_back = source == "fallback"
    fallback_error = None
    if fell_back:
        last = llm_errors[-1] if llm_errors else ""
        fallback_error = (error_types(last.split(": ", 1)[-1]) or ["llm_failed"])[0]

    try:
        payload = build_payload(os.getenv("TELEGRAM_CHAT_ID", ""), answer["message"])
    except OutputError as exc:
        errors = str(exc)
        log_run("rejected", log_path, error_type=(error_types(errors) or ["output_invalid"])[0],
                errors=errors, **ids)
        return {"status": "rejected", "errors": errors}

    result = {"request_id": record.request_id, "category": answer["category"],
              "message": answer["message"], "message_source": source,
              "llm_errors": llm_errors, "idempotency_key": key}

    if dry_run:
        if fell_back:
            log_run("dry_run_with_fallback", log_path, error_type=fallback_error, **ids)
        else:
            log_run("dry_run", log_path, **ids)
        return {**result, "status": "dry_run"}

    try:
        message_id = send(payload)
    except DestinationError as exc:
        errors = str(exc)
        log_run("failed", log_path, error_type=(error_types(errors) or ["destination_failed"])[0],
                errors=errors, **ids)
        return {**result, "status": "failed", "errors": errors}

    write_evidence({
        "request_id": record.request_id,
        "flight_number": record.flight_number,
        "status": record.status,
        "category": answer["category"],
        "leave_home_at": context["leave_home_at"],
        "idempotency_key": key,
        "message_source": source,
        "message_id": message_id,
        "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }, log_path)
    if fell_back:
        log_run("sent_with_fallback", log_path, error_type=fallback_error, **ids)
    else:
        log_run("sent", log_path, **ids)
    return {**result, "status": "sent", "message_id": message_id}


def main():
    parser = argparse.ArgumentParser(description="Pick Up Ping")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--input", help="a full flight record JSON file")
    group.add_argument("--trip", help="a trip JSON file: flight number, date, home address")
    parser.add_argument("--sample", help="use a saved flight response instead of the live API")
    parser.add_argument("--dry-run", action="store_true", help="do everything except send")
    args = parser.parse_args()

    if args.input:
        with open(args.input) as handle:
            data = json.load(handle)
    else:
        with open(args.trip) as handle:
            trip = json.load(handle)
        try:
            data = get_record(trip, args.sample)
        except SourceError as exc:
            errors = str(exc)
            trip_dict = trip if isinstance(trip, dict) else {}
            flight = trip_dict.get("flight_number")
            log_run("rejected", error_type=(error_types(errors) or ["source_failed"])[0],
                    errors=errors, request_id=safe_request_id(trip_dict),
                    flight_number=flight[:20] if isinstance(flight, str) else None,
                    mode="dry_run" if args.dry_run else "live")
            print(json.dumps({"status": "rejected", "errors": errors}, indent=2))
            return
    print(json.dumps(run(data, dry_run=args.dry_run), indent=2))


if __name__ == "__main__":
    main()
