"""Pick Up Ping chat bot: talks to people in Telegram and tells them when to leave for the airport.

Run it with:  python -m src.bot
It uses Telegram "long polling": it keeps asking Telegram "any new messages?" (getUpdates).
No web server and no webhook are needed.
"""
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests
from dotenv import load_dotenv

from src.flight_client import SourceError, get_record
from src.input_validation import FLIGHT_NUMBER_PATTERN, InputError, validate_input
from src.llm_transform import transform
from src.output_validation import OutputError, build_payload
from src.pickup_math import build_context, expected_arrival, leave_datetime
from src.routes_client import get_drive_minutes
from src.telegram_client import DestinationError, send_message

load_dotenv()

DATA_FILE = Path("data/pickups.json")  # holds home addresses: keep it out of git!
POLL_SECONDS = 30  # how long Telegram may hold one getUpdates request open
LOCAL_ZONE = "Europe/Berlin"

# The three (and only three) flight lookups per pickup.
CHECK_FIRST = "initial"  # (a) right when the user sends the flight
CHECK_LANDING = "landing60"  # (b) about 60 minutes before landing
CHECK_LEAVE = "leave20"  # (c) about 20 minutes before the leave time
ALL_CHECKS = (CHECK_FIRST, CHECK_LANDING, CHECK_LEAVE)
LANDING_LEAD = timedelta(minutes=60)
LEAVE_LEAD = timedelta(minutes=20)
SAME_CHECK_WINDOW = timedelta(minutes=10)  # checks this close together count as one lookup
GIVE_UP_AFTER = timedelta(hours=3)  # forget a pickup this long after landing

GREETING = ("👋 Hi! I'll tell you exactly when to leave for the airport. "
            "Which flight are you picking up? Just type the flight number, like LH1113.")
BAD_FLIGHT = ("Hmm, that doesn't look like a flight number. "
              "Please type it like LH1113: two letters, then the number.")
ASK_DRIVE = ("I couldn't work out the drive automatically. "
             "How many minutes does it take you to drive to the airport? Just type a number, like 30.")
BAD_DRIVE = "Please type just a number of minutes, like 30."
BAD_ADDRESS = "That's a bit short for an address. Please send the street, number and town."
NOT_FOUND = ("I couldn't find {flight} for today. Please check the number and send it again.")
SERVICE_DOWN = ("The flight data service isn't answering right now. "
                "Please send me the flight number again in a minute.")
BAD_DATA = ("I got flight data I couldn't make sense of. "
            "Please try again in a bit, or send a different flight number.")
CANCELLED = "OK, I've forgotten that pickup. Send me a flight number whenever you need me again."
NOTHING_TO_CANCEL = "There's no pickup to cancel. Send me a flight number to start one."
TRACKING = ("I'm already watching {flight} for you and I'll message you if anything changes. "
            "Send /cancel to stop, or a new flight number to switch.")
ONLY_TEXT = "I can only read text messages. Please type the flight number, like LH1113."
OOPS = "Sorry, something went wrong on my side. Please try again in a moment."


# ---------- small helpers (no network) ----------

def normalise_flight_number(text):
    """'lh 1113' -> 'LH1113'. Returns None if it can't be a flight number."""
    cleaned = re.sub(r"[\s\-]+", "", text or "").upper()
    match = re.fullmatch(r"([A-Z0-9]{2})0*(\d{1,4})", cleaned)
    if not match or int(match.group(2)) == 0 or match.group(1).isdigit():
        return None  # airline codes always contain a letter, so "1113" alone is not a flight
    number = match.group(1) + match.group(2)
    return number if FLIGHT_NUMBER_PATTERN.match(number) else None


def today_local(now):
    """Today's date in Germany (the flight date we ask AeroDataBox for)."""
    try:
        return now.astimezone(ZoneInfo(LOCAL_ZONE)).date()
    except ZoneInfoNotFoundError:  # no time zone database installed: use the computer's zone
        return now.astimezone().date()


def check_times(state):
    """When checks (b) and (c) become due, based on the latest landing and leave time."""
    landing = datetime.fromisoformat(state["landing_at"])
    leave = datetime.fromisoformat(state["leave_at"])
    return {CHECK_LANDING: landing - LANDING_LEAD, CHECK_LEAVE: leave - LEAVE_LEAD}


def due_checks(state, now):
    """The checks that are due right now and not done yet."""
    times = check_times(state)
    return [name for name in (CHECK_LANDING, CHECK_LEAVE)
            if name not in state["checks_done"] and times[name] <= now]


def mark_checks_done(state, now, ran=()):
    """Record the checks this lookup covered. A check due within 10 minutes counts as covered too."""
    done = set(state["checks_done"]) | set(ran)
    for name, when in check_times(state).items():
        if when <= now + SAME_CHECK_WINDOW:
            done.add(name)
    state["checks_done"] = [name for name in ALL_CHECKS if name in done]
    if set(ALL_CHECKS) <= done:
        state["step"] = "done"  # all three lookups used: nothing left to do


def late_message(context):
    """The leave time has already passed (or the flight landed long ago): say so clearly."""
    flight, leave = context["flight_number"], context["leave_home_at"]
    drive = context["drive_minutes"]
    if context["status"] == "landed":
        return (f"{flight} has already landed (at {context['expected_arrival_local']}). "
                f"You should have left home at {leave}, so please go now! 🚗 "
                f"The drive is about {drive} minutes.")
    return (f"{flight} should land at {context['expected_arrival_local']}, "
            f"so your time to leave home ({leave}) has already passed. Please go now! 🚗 "
            f"The drive is about {drive} minutes.")


def update_message(context, old_expected):
    """⏰ message sent only when the leave time changed."""
    flight, leave = context["flight_number"], context["leave_home_at"]
    expected = context["expected_arrival_local"]
    if context["status"] == "landed":
        return f"⏰ Update: {flight} has landed at {expected}. Leave home at {leave} instead."
    if expected != old_expected:
        return f"⏰ Update: {flight} is now landing at {expected}. Leave home at {leave} instead."
    return (f"⏰ Update: the drive now takes about {context['drive_minutes']} minutes. "
            f"Leave home at {leave} instead.")


# ---------- talking to Telegram ----------

class PollingError(Exception):
    """getUpdates failed. The text never contains the bot token."""


def get_updates(offset, timeout=POLL_SECONDS):
    """Ask Telegram for new messages. Returns a list of updates (maybe empty)."""
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise PollingError("TELEGRAM_BOT_TOKEN is not set")
    url = f"https://api.telegram.org/bot{token}/getUpdates"
    params = {"offset": offset, "timeout": timeout, "allowed_updates": json.dumps(["message"])}
    try:
        response = requests.get(url, params=params, timeout=timeout + 15)
    except requests.RequestException as exc:
        raise PollingError(f"network error ({type(exc).__name__})") from None
    if response.status_code == 409:
        raise PollingError("409: another copy of the bot is running, or a webhook is set")
    if response.status_code != 200:
        raise PollingError(f"telegram answered {response.status_code}")
    body = response.json()
    if not body.get("ok"):
        raise PollingError("telegram answered ok=false")
    return body["result"]


def send_text(chat_id, text):
    """Send one message to one chat (checked by contract 3 first)."""
    return send_message(build_payload(chat_id, text))


def log(*parts):
    """Print a short status line. Never print messages, addresses, keys or tokens."""
    print(datetime.now().strftime("%H:%M:%S"), *parts, flush=True)


# ---------- the bot ----------

class PickupBot:
    """One conversation per chat. Everything that touches the outside world is passed in,
    so the tests can replace it with fakes."""

    def __init__(self, data_file=DATA_FILE, send=send_text, fetch=get_record,
                 get_drive=get_drive_minutes, make_message=transform, now=None):
        self.data_file = Path(data_file)
        self.send = send
        self.fetch = fetch
        self.get_drive = get_drive
        self.make_message = make_message
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.chats = {}  # type: Dict[str, Dict[str, Any]]
        self.offset = 0
        self.load()

    # --- saving and loading (so a restart doesn't lose pickups) ---

    def load(self):
        if not self.data_file.exists():
            return
        try:
            data = json.loads(self.data_file.read_text())
            self.chats = data.get("chats", {})
            self.offset = int(data.get("offset", 0))
        except (ValueError, OSError):
            log("could not read", self.data_file, "- starting empty")

    def save(self):
        self.data_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.data_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"offset": self.offset, "chats": self.chats}, indent=2))
        tmp.replace(self.data_file)

    # --- sending ---

    def say(self, chat_id, text):
        """Send a message. Returns True if Telegram took it. Never raises."""
        try:
            self.send(chat_id, text)
            return True
        except (DestinationError, OutputError) as exc:
            log("could not send to", chat_id, "-", type(exc).__name__)
            return False

    # --- what the user types ---

    def handle_text(self, chat_id, text):
        """Decide what to do with one incoming message."""
        key = str(chat_id)
        text = (text or "").strip()
        state = self.chats.get(key)
        command = text.split()[0].lower().split("@")[0] if text.startswith("/") else None

        if command == "/cancel":
            if state and state["step"] in ("ask_address", "ask_drive", "tracking"):
                self.chats[key] = {"step": "ask_flight", "last_address": state.get("last_address")}
                self.save()
                self.say(chat_id, CANCELLED)
            else:
                self.say(chat_id, NOTHING_TO_CANCEL)
            return

        if command == "/start" or state is None or state["step"] == "done":
            last_address = state.get("last_address") if state else None
            state = {"step": "ask_flight", "last_address": last_address}
            self.chats[key] = state
            flight = None if command else normalise_flight_number(text)
            if not flight:  # first message wasn't a flight number: say hello
                self.save()
                self.say(chat_id, GREETING)
                return
            text = flight

        step = state["step"]
        if step == "ask_flight":
            self.got_flight(chat_id, state, text)
        elif step == "ask_address":
            self.got_address(chat_id, state, text)
        elif step == "ask_drive":
            self.got_drive_minutes(chat_id, state, text)
        elif step == "tracking":
            flight = normalise_flight_number(text)
            if flight and flight != state.get("flight_number"):
                state.update({"step": "ask_flight"})
                self.got_flight(chat_id, state, flight)
            else:
                self.say(chat_id, TRACKING.format(flight=state["flight_number"]))

    def got_flight(self, chat_id, state, text):
        flight = normalise_flight_number(text)
        if not flight:
            self.say(chat_id, BAD_FLIGHT)
            return
        state.update({"flight_number": flight, "step": "ask_address", "checks_done": []})
        self.save()
        ask = "Got it ✈️ Where will you be driving from? Send me your address."
        if state.get("last_address"):
            ask += f' Or type "same" to use: {state["last_address"][:80]}'
        self.say(chat_id, ask)

    def got_address(self, chat_id, state, text):
        if text.lower() in ("same", "same address") and state.get("last_address"):
            address = state["last_address"]
        elif 5 <= len(text) <= 200 and not text.startswith("/"):
            address = text
        else:
            self.say(chat_id, BAD_ADDRESS)
            return
        state["home_address"] = address
        state["last_address"] = address
        self.start_pickup(chat_id, state)

    def got_drive_minutes(self, chat_id, state, text):
        if not re.fullmatch(r"\d{1,3}", text) or not 1 <= int(text) <= 300:
            self.say(chat_id, BAD_DRIVE)
            return
        record = validate_input(state.pop("pending_record"))
        self.first_answer(chat_id, state, record, int(text), "user_fallback")

    # --- lookup number 1 ---

    def trip_for(self, state, chat_id):
        """The little 'trip' dict that flight_client.get_record wants."""
        today = state.get("flight_date") or today_local(self.now()).isoformat()
        state["flight_date"] = today
        return {
            "request_id": f"tg-{chat_id}-{state['flight_number']}-{today}",
            "flight_number": state["flight_number"],
            "flight_date": today,
            "home_address": state["home_address"],
            "drive_minutes_fallback": state.get("drive_minutes"),
        }

    def fail_back_to_start(self, chat_id, state, text):
        state["step"] = "ask_flight"
        self.save()
        self.say(chat_id, text)

    def start_pickup(self, chat_id, state):
        """Lookup (a): fetch the flight, work out the drive, send the first answer."""
        state["flight_date"] = today_local(self.now()).isoformat()
        state.pop("drive_minutes", None)
        self.say(chat_id, f"🔎 Checking {state['flight_number']} for you...")
        try:
            data = self.fetch(self.trip_for(state, chat_id))
        except SourceError as exc:
            log("lookup failed:", exc)
            text = NOT_FOUND.format(flight=state["flight_number"]) if "not found" in str(exc) else SERVICE_DOWN
            self.fail_back_to_start(chat_id, state, text)
            return
        try:
            record = validate_input(data)
        except InputError as exc:
            log("flight data rejected:", exc)
            self.fail_back_to_start(chat_id, state, BAD_DATA)
            return

        minutes, source = self.get_drive(record)
        if minutes is None:  # Google Routes didn't work and we have no typed time: ask
            state["pending_record"] = data
            state["step"] = "ask_drive"
            self.save()
            self.say(chat_id, ASK_DRIVE)
            return
        self.first_answer(chat_id, state, record, minutes, source)

    def first_answer(self, chat_id, state, record, minutes, source):
        """Work out the leave time and send the first message."""
        now = self.now()
        context = build_context(record, minutes, source)
        leave = leave_datetime(record, minutes)
        state.update({"drive_minutes": minutes, "drive_source": source})

        if record.status == "cancelled":
            self.say(chat_id, self.words(context))
            state.update({"step": "done"})
            self.save()
            return

        state.update({
            "step": "tracking",
            "landing_at": expected_arrival(record).isoformat(),
            "leave_at": leave.isoformat(),
            "last_leave": context["leave_home_at"],
            "last_expected": context["expected_arrival_local"],
            "checks_done": [CHECK_FIRST],
        })
        if record.status == "landed" or leave <= now:
            self.say(chat_id, late_message(context))
            state["step"] = "done"
        else:
            self.say(chat_id, self.words(context))
            mark_checks_done(state, now)
        self.save()

    def words(self, context):
        """The message text: the AI writes it (checked), or Python's friendly template."""
        answer, source, errors = self.make_message(context)
        if errors:
            log("message source:", source, errors)
        return answer["message"]

    # --- lookups number 2 and 3 ---

    def run_due_checks(self):
        """Look at every tracked pickup and do the lookups that are due."""
        now = self.now()
        for key, state in list(self.chats.items()):
            if state.get("step") != "tracking":
                continue
            if now > datetime.fromisoformat(state["landing_at"]) + GIVE_UP_AFTER:
                state["step"] = "done"
                self.save()
                continue
            due = due_checks(state, now)
            if due:
                try:
                    self.recheck(int(key), state, due, now)
                except Exception as exc:  # one bad pickup must never stop the bot
                    log("recheck failed:", type(exc).__name__)
                    mark_checks_done(state, now, ran=due)
                    self.save()

    def recheck(self, chat_id, state, due, now):
        """One flight lookup for a pickup. Message the user only if the leave time changed."""
        trip = self.trip_for(state, chat_id)
        try:
            record = validate_input(self.fetch(trip))
        except (SourceError, InputError) as exc:
            log("recheck lookup failed:", type(exc).__name__)  # used up: keeps the quota safe
            mark_checks_done(state, now, ran=due)
            self.save()
            return

        minutes, source = self.get_drive(record)
        if minutes is None:
            minutes, source = state["drive_minutes"], state.get("drive_source", "user_fallback")
        context = build_context(record, minutes, source)
        leave = leave_datetime(record, minutes)
        old_expected = state.get("last_expected")
        state["drive_minutes"] = minutes

        if record.status == "cancelled":
            self.say(chat_id, f"⏰ Update: {record.flight_number} has been cancelled. No need to leave.")
            state["step"] = "done"
            self.save()
            return

        state.update({"landing_at": expected_arrival(record).isoformat(), "leave_at": leave.isoformat()})
        changed = context["leave_home_at"] != state["last_leave"]
        if record.status == "landed" or leave <= now:
            if changed or leave <= now:
                self.say(chat_id, late_message(context) if leave <= now else update_message(context, old_expected))
            state["step"] = "done"
        else:
            if changed:
                self.say(chat_id, update_message(context, old_expected))
            mark_checks_done(state, now, ran=due)
        state.update({"last_leave": context["leave_home_at"], "last_expected": context["expected_arrival_local"]})
        if record.status == "landed":
            state["checks_done"] = list(ALL_CHECKS)
        self.save()

    # --- the polling loop ---

    def handle_update(self, update):
        message = update.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        if chat_id is None:
            return
        text = message.get("text")
        try:
            if text is None:
                self.say(chat_id, ONLY_TEXT)
            else:
                self.handle_text(chat_id, text)
        except Exception as exc:  # keep the bot alive, say sorry, never print the message
            log("error while handling a message:", type(exc).__name__)
            self.say(chat_id, OOPS)

    def poll_once(self, timeout=POLL_SECONDS):
        """Fetch new messages, answer them, then do any lookups that are due."""
        for update in get_updates(self.offset, timeout):
            self.offset = update["update_id"] + 1
            self.handle_update(update)
            self.save()
        self.run_due_checks()


def main():
    if not os.getenv("TELEGRAM_BOT_TOKEN"):
        print("TELEGRAM_BOT_TOKEN is not set. Add it to your .env file first.")
        return
    bot = PickupBot()
    log(f"Pick Up Ping is running ({len(bot.chats)} saved chats). Press Ctrl+C to stop.")
    try:
        while True:
            try:
                bot.poll_once()
            except PollingError as exc:
                log("polling problem:", exc, "- trying again in 5 seconds")
                time.sleep(5)
    except KeyboardInterrupt:
        log("stopped")


if __name__ == "__main__":
    main()
