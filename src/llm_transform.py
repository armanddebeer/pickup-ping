"""The one AI step: pick a category and write a short message (contract 2)."""
import json
import os

from dotenv import load_dotenv
from openai import OpenAI, OpenAIError

from src.output_validation import LLMOutputError, validate_llm_output

load_dotenv()
MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

SYSTEM_PROMPT = """You write pickup alerts for someone collecting a passenger at the airport.
You receive flight facts as JSON. Do exactly two things:
1. Pick ONE category from: on_time, early, delayed, landed_walking_out_soon, cancelled.
   - status "cancelled" -> cancelled
   - status "landed" -> landed_walking_out_soon
   - otherwise: minutes_late > 10 -> delayed, minutes_late < -10 -> early, else on_time
2. Write ONE friendly message, max 300 characters, plain text, no emoji.
   - Always include leave_home_at if it is not null.
   - If cancelled: tell the driver not to leave, and give no times.
Rules:
- Only use times and numbers that appear in the facts. Never calculate or invent a time.
- Never invent gates, baggage belts, terminals or reasons for a delay.
- If expected_arrival_local is null, say the time is based on the schedule.
Reply with JSON only: {"category": "...", "message": "..."}"""


def category_from_facts(context):
    """The same category rules as the prompt, done by Python for the fallback."""
    if context["status"] == "cancelled":
        return "cancelled"
    if context["status"] == "landed":
        return "landed_walking_out_soon"
    if context["minutes_late"] > 10:
        return "delayed"
    if context["minutes_late"] < -10:
        return "early"
    return "on_time"


def fallback_message(context):
    """A safe message built by Python when the AI fails twice."""
    category = category_from_facts(context)
    if category == "cancelled":
        text = f"Flight {context['flight_number']} is cancelled. No need to leave."
    else:
        text = (
            f"Flight {context['flight_number']}: leave home at {context['leave_home_at']}. "
            f"Expected landing {context['expected_arrival_local']}."
        )
    return {"category": category, "message": text}


def ask_llm(context):
    """Send the facts to the AI and return its raw text answer."""
    client = OpenAI()
    response = client.chat.completions.create(
        model=MODEL,
        temperature=0.2,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(context)},
        ],
    )
    return response.choices[0].message.content


def transform(context, ask=ask_llm):
    """Try the AI, retry once, then fall back. Returns (answer, source, errors)."""
    errors = []
    for attempt in (1, 2):
        try:
            raw = ask(context)
            return validate_llm_output(raw, context), "llm", errors
        except LLMOutputError as problem:
            errors.append(f"attempt {attempt}: {problem}")
        except OpenAIError as problem:  # no key, network down, OpenAI outage
            errors.append(f"attempt {attempt}: llm_unavailable ({type(problem).__name__})")
    return fallback_message(context), "fallback", errors


if __name__ == "__main__":
    import sys

    from src.input_validation import validate_input
    from src.pickup_math import build_context

    with open(sys.argv[1]) as file:
        record = validate_input(json.load(file))
    context = build_context(record, record.drive_minutes_fallback or 35, "user_fallback")
    answer, source, errors = transform(context)
    print("SOURCE:", source)
    print("ERRORS:", errors or "none")
    print(json.dumps(answer, indent=2))
