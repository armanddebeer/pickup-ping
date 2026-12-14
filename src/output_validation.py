"""Contract 2: check the AI's answer before it can go anywhere."""
import json
import re

ALLOWED_CATEGORIES = ("on_time", "early", "delayed", "landed_walking_out_soon", "cancelled")
TIME_PATTERN = re.compile(r"\b\d{1,2}:\d{2}\b")


class LLMOutputError(Exception):
    """Raised when the AI's answer breaks the LLM contract."""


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

    return {"category": category, "message": answer["message"].strip()}