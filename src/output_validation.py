"""Contract 2: check the AI's answer before it can go anywhere."""
import json
import re

ALLOWED_CATEGORIES = ("on_time", "early", "delayed", "landed_walking_out_soon", "cancelled")
TIME_PATTERN = re.compile(r"\b\d{1,2}:\d{2}\b")
MINUTES_PATTERN = re.compile(r"\b(\d+)\s*(?:minutes|minute|mins|min)\b", re.IGNORECASE)


class LLMOutputError(Exception):
    """Raised when the AI's answer breaks the LLM contract."""


MAX_MESSAGE_CHARS = 300  # same limit Telegram payload check uses


def validate_llm_output(raw_text, context):
    """Return the checked AI answer as a dict, or raise LLMOutputError."""
    try:
        answer = json.loads(raw_text)
    except (json.JSONDecodeError, TypeError):
        raise LLMOutputError("llm_invalid_json") from None
    if not isinstance(answer, dict):
        raise LLMOutputError("llm_invalid_json")

    for field in ("category", "message"):
        value = answer.get(field)
        if not isinstance(value, str) or not value.strip():
            raise LLMOutputError(f"llm_missing_field: {field}")

    if len(answer["message"].strip()) > MAX_MESSAGE_CHARS:
        raise LLMOutputError("llm_message_too_long")

    category = answer["category"]
    if category not in ALLOWED_CATEGORIES:
        raise LLMOutputError("llm_invalid_category")

    status = context["status"]
    if (status == "cancelled") != (category == "cancelled"):
        raise LLMOutputError("llm_category_mismatch")
    if status == "landed" and category != "landed_walking_out_soon":
        raise LLMOutputError("llm_category_mismatch")

    allowed_times = {
        context["scheduled_arrival_local"],
        context["expected_arrival_local"],
        context["leave_home_at"],
    }
    for time_text in TIME_PATTERN.findall(answer["message"]):
        if time_text not in allowed_times:
            raise LLMOutputError("llm_invented_time")

    # Minutes are facts too: every "N minutes" must be a number Python gave the AI.
    allowed_minutes = {abs(context["minutes_late"]), context["drive_minutes"]}
    for key in ("bag_minutes", "passport_minutes", "wait_minutes"):
        if context.get(key):
            allowed_minutes.add(context[key])
    for number in MINUTES_PATTERN.findall(answer["message"]):
        if int(number) not in allowed_minutes:
            raise LLMOutputError("llm_invented_number")

    # A flight from outside Schengen needs the passport control sentence.
    if context.get("passport_control") is True and "passport" not in answer["message"].lower():
        raise LLMOutputError("llm_missing_passport")

    return {"category": category, "message": answer["message"].strip()}


class OutputError(Exception):
    """Raised when the Telegram payload breaks the output contract."""


def build_payload(chat_id, text):
    """Contract 3: return a valid Telegram payload, or raise OutputError."""
    if isinstance(chat_id, str) and re.fullmatch(r"-?\d+", chat_id.strip()):
        chat_id = int(chat_id)
    if not isinstance(chat_id, int) or isinstance(chat_id, bool):
        raise OutputError("output_invalid: chat_id")
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 300:
        raise OutputError("output_invalid: text")
    return {"chat_id": chat_id, "text": text.strip()}
