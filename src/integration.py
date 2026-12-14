"""Pick Up Ping: run the whole flow for one flight record.

input check -> pickup maths -> AI message -> payload check -> duplicate check -> Telegram -> evidence log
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


def make_key(record, context):
    """Same flight + same status + same leave time = same message."""
    return f"{record.request_id}:{record.status}:{context['leave_home_at'] or 'none'}"


def already_sent(key, log_path=SENT_LOG):
    """True if this key is already in the evidence log."""
    if not log_path.exists():
        return False
    with log_path.open() as log:
        return any(json.loads(line).get("idempotency_key") == key for line in log if line.strip())


def write_evidence(entry, log_path=SENT_LOG):
    """Add one line to the evidence log (only after Telegram said ok)."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a") as log:
        log.write(json.dumps(entry) + "\n")


def run(data, dry_run=False, send=send_message, log_path=SENT_LOG, get_drive=get_drive_minutes):
    """Run every step and return a result dict. Never crashes on bad data."""
    try:
        record = validate_input(data)
    except InputError as exc:
        return {"status": "rejected", "errors": str(exc)}

    drive_minutes, drive_source = get_drive(record)
    context = build_context(record, drive_minutes, drive_source)
    key = make_key(record, context)
    if already_sent(key, log_path):  # checked before the AI, so no wasted AI call
        return {"request_id": record.request_id, "idempotency_key": key,
                "status": "duplicate_skipped"}

    answer, source, llm_errors = transform(context)

    try:
        payload = build_payload(os.getenv("TELEGRAM_CHAT_ID", ""), answer["message"])
    except OutputError as exc:
        return {"status": "rejected", "errors": str(exc)}

    result = {"request_id": record.request_id, "category": answer["category"],
              "message": answer["message"], "message_source": source,
              "llm_errors": llm_errors, "idempotency_key": key}

    if dry_run:
        return {**result, "status": "dry_run"}

    try:
        message_id = send(payload)
    except DestinationError as exc:
        return {**result, "status": "failed", "errors": str(exc)}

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
            print(json.dumps({"status": "rejected", "errors": str(exc)}, indent=2))
            return
    print(json.dumps(run(data, dry_run=args.dry_run), indent=2))


if __name__ == "__main__":
    main()
