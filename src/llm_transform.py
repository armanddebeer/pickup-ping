"""The one AI step: pick a category and write a short message (contract 2)."""
import json
import os

from dotenv import load_dotenv
from openai import OpenAI, OpenAIError

from src.output_validation import MAX_MESSAGE_CHARS, LLMOutputError, validate_llm_output

load_dotenv()
MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

SYSTEM_PROMPT = """You write pickup alerts for someone driving to the airport to collect a passenger.
You receive flight facts as JSON. Do exactly two things:
1. Pick ONE category from: on_time, early, delayed, landed_walking_out_soon, cancelled.
   - status "cancelled" -> cancelled
   - status "landed" -> landed_walking_out_soon
   - otherwise: minutes_late > 10 -> delayed, minutes_late < -10 -> early, else on_time
2. Write ONE friendly, plain-English message, MAX 300 characters. One or two emoji are fine.
   Use this style (short sentences, skip anything that is null):
   "LH1113 from Madrid is running about 50 minutes late. It should land at 16:41 at Terminal 1.
   Bags usually take around 40 minutes, and the drive is about 27 minutes.
   🚗 Leave home at 16:54. I'll message you again if anything changes."
   - Always include leave_home_at (HH:MM) if it is not null.
   - If passport_control is true, add: "It's coming from outside Schengen, so I've added
     20 minutes for passport control." (use passport_minutes). If it is false or "unknown", say nothing about passports.
   - Say "I'll message you again if anything changes." only if will_update is true.
   - If cancelled: tell the driver not to leave, and give no times.
Rules:
- Only use times and numbers that appear in the facts. Never calculate or invent a time or a number of minutes.
- Say "N minutes late" or "N minutes early" with the exact minutes_late number (without the minus sign).
- Never invent gates, baggage belts, terminals or reasons for a delay.
- If origin_city is null, leave out "from <city>".
- If the message gets too long, drop the terminal first.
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


def friendly_message(context):
    """The friendly message written by Python (used when the AI fails). Always <= 300 chars."""
    flight = context["flight_number"]
    city = context.get("origin_city")
    origin = f" from {city}" if city else ""
    expected = context["expected_arrival_local"]
    late = context["minutes_late"]
    terminal = context.get("terminal")

    if late > 10:
        state = f"is running about {late} minutes late"
    elif late < -10:
        state = f"is about {-late} minutes early"
    else:
        state = "is on time"
    if context["status"] == "landed":
        heads = [f"{flight}{origin} has landed at {expected}."]
    else:
        land = f"{flight}{origin} {state}. It should land at {expected}"
        heads = [land + (f" at Terminal {terminal}." if terminal else "."), land + "."]

    passport = ""
    if context.get("passport_control") is True:
        passport = (f" It's coming from outside Schengen, so I've added "
                    f"{context['passport_minutes']} minutes for passport control.")
    bags = (f" Bags usually take around {context.get('bag_minutes', 40)} minutes, "
            f"and the drive is about {context['drive_minutes']} minutes.")
    leave = f" 🚗 Leave home at {context['leave_home_at']}."
    again = " I'll message you again if anything changes." if context.get("will_update", True) else ""

    # Try the longest version first (with the terminal), then shorter ones until it fits.
    for head in heads:
        text = head + passport + bags + leave + again
        if len(text) <= MAX_MESSAGE_CHARS:
            return text
    return f"{flight}: landing {expected}." + passport + leave + again


def fallback_message(context):
    """A safe message built by Python when the AI fails twice."""
    category = category_from_facts(context)
    if category == "cancelled":
        text = f"Flight {context['flight_number']} is cancelled, so there's no need to leave. 👍"
    else:
        text = friendly_message(context)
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
