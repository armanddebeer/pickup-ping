"""Tests for the chat bot. No network: Telegram, AeroDataBox, Google and the AI are all faked."""
from datetime import datetime, timedelta, timezone

import pytest

from src import bot
from src.flight_client import SourceError, to_record
from src.llm_transform import fallback_message
from src.bot import PickupBot, normalise_flight_number

START = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)  # 10:00 in Germany


def raw_flight(estimated="16:41", status="Delayed", country="ES", city="Madrid"):
    """What AeroDataBox would answer: scheduled 15:51, estimated as given."""
    return [{
        "number": "LH 1113",
        "status": status,
        "departure": {"airport": {"iata": "XXX", "municipalityName": city, "countryCode": country}},
        "arrival": {
            "airport": {"iata": "FRA"},
            "scheduledTime": {"local": "2026-12-14 15:51+01:00"},
            "revisedTime": {"local": f"2026-12-14 {estimated}+01:00"},
            "terminal": "1",
        },
    }]


class World:
    """Fake Telegram + flight API + Google + AI + clock, with counters."""

    def __init__(self, tmp_path, drive=27):
        self.sent = []  # (chat_id, text)
        self.fetches = []
        self.raw = raw_flight()
        self.drive = drive
        self.fetch_error = None
        self.now = START
        self.bot = self.make_bot(tmp_path / "pickups.json")

    def make_bot(self, path):
        return PickupBot(
            data_file=path,
            send=lambda chat, text: self.sent.append((chat, text)),
            fetch=self.fetch,
            get_drive=lambda record: (self.drive, "routes_api") if self.drive else (None, "user_fallback"),
            make_message=lambda ctx: (fallback_message(ctx), "fallback", []),
            now=lambda: self.now,
        )

    def fetch(self, trip):
        self.fetches.append(trip["flight_number"])
        if self.fetch_error:
            raise SourceError(self.fetch_error)
        return to_record(self.raw, trip)

    def say(self, text, chat=1):
        self.bot.handle_text(chat, text)

    def texts(self, chat=1):
        return [text for who, text in self.sent if who == chat]

    def last(self, chat=1):
        return self.texts(chat)[-1]

    def clock_to(self, hour, minute):
        """Move the fake clock to HH:MM German time and let the bot do any due lookups."""
        self.now = datetime(2026, 12, 14, hour - 1, minute, tzinfo=timezone.utc)
        self.bot.run_due_checks()

    def start_pickup(self, chat=1):
        self.say("lh 1113", chat)
        self.say("Kaiserstrasse 1, Frankfurt", chat)


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


# ---------- flight number normalisation ----------

@pytest.mark.parametrize("typed, expected", [
    ("lh 1113", "LH1113"), ("LH1113", "LH1113"), ("  Lh-1113 ", "LH1113"),
    ("lh0400", "LH400"), ("4U 123", "4U123"), ("EK45", "EK45"),
])
def test_flight_numbers_are_normalised(typed, expected):
    assert normalise_flight_number(typed) == expected


@pytest.mark.parametrize("typed", ["hello", "", "LH", "1113", "LH 12345", "LH0", "hi there how are you"])
def test_bad_flight_numbers_are_refused(typed):
    assert normalise_flight_number(typed) is None


# ---------- the conversation ----------

def test_conversation_steps(world):
    world.say("/start")
    assert world.last().startswith("👋 Hi!")
    world.say("lh 1113")
    assert "Where will you be driving from" in world.last()
    world.say("Kaiserstrasse 1, Frankfurt")
    assert "Leave home at 16:54" in world.last()
    assert "LH1113 from Madrid is running about 50 minutes late" in world.last()
    assert "Schengen" not in world.last()
    assert world.fetches == ["LH1113"]


def test_first_message_that_is_not_a_flight_gets_the_greeting(world):
    world.say("hello?")
    assert world.last().startswith("👋 Hi!")


def test_first_message_that_is_a_flight_number_skips_the_greeting(world):
    world.say("LH1113")
    assert "Where will you be driving from" in world.last()


def test_bad_flight_number_is_asked_again(world):
    world.say("/start")
    world.say("banana")
    assert "doesn't look like a flight number" in world.last()
    world.say("LH1113")
    assert "Where will you be driving from" in world.last()


def test_short_address_is_asked_again_and_no_lookup_happens(world):
    world.say("LH1113")
    world.say("hi")
    assert "address" in world.last()
    assert world.fetches == []


def test_replies_go_to_whichever_chat_wrote(world):
    world.start_pickup(chat=111)
    world.start_pickup(chat=222)
    assert all("Leave home at 16:54" in world.last(c) for c in (111, 222))
    assert len(world.fetches) == 2


def test_unknown_flight_is_friendly_and_does_not_crash(world):
    world.fetch_error = "source_failed: flight not found"
    world.start_pickup()
    assert "couldn't find LH1113" in world.last()
    world.fetch_error = None
    world.say("LH1113")  # the chat is back at the start: try again
    assert "Where will you be driving from" in world.last()


def test_api_down_is_friendly(world):
    world.fetch_error = "source_failed: ReadTimeout"
    world.start_pickup()
    assert "isn't answering" in world.last()
    assert "ReadTimeout" not in world.last()


def test_drive_time_is_asked_only_when_routes_fails(tmp_path):
    world = World(tmp_path, drive=None)
    world.start_pickup()
    assert "How many minutes" in world.last()
    world.say("lots")
    assert "just a number" in world.last()
    world.say("27")
    assert "Leave home at 16:54" in world.last()
    assert world.fetches == ["LH1113"]  # the flight was NOT looked up a second time


def test_cancel_forgets_the_pickup(world):
    world.start_pickup()
    world.say("/cancel")
    assert "forgotten" in world.last()
    world.now = START + timedelta(hours=6)
    world.bot.run_due_checks()
    assert world.fetches == ["LH1113"]  # no more lookups after /cancel
    world.say("/cancel")
    assert "no pickup to cancel" in world.last()


def test_message_while_tracking_explains(world):
    world.start_pickup()
    world.say("thanks!")
    assert "already watching LH1113" in world.last()


def test_same_address_can_be_reused(world):
    world.start_pickup()
    world.say("/cancel")
    world.say("LH1113")
    assert 'type "same"' in world.last()
    world.say("same")
    assert "Leave home at 16:54" in world.last()


def test_non_text_message_gets_a_hint(world):
    world.bot.handle_update({"update_id": 1, "message": {"chat": {"id": 5}, "photo": []}})
    assert "only read text" in world.last(5)


# ---------- passport control inside the bot ----------

def test_flight_from_outside_schengen_adds_passport_time(world):
    world.raw = raw_flight(country="US", city="New York")
    world.start_pickup()
    assert "passport control" in world.last()
    assert "Leave home at 17:14" in world.last()  # 16:41 + 60 - 27
    assert len(world.last()) <= 300


# ---------- smart re-checks: exactly three lookups ----------

def test_exactly_three_lookups_when_nothing_changes(world):
    world.start_pickup()
    for hour in range(10, 20):
        for minute in range(0, 60):
            world.clock_to(hour, minute)
    assert len(world.fetches) == 3
    assert len(world.texts()) == 3  # "Got it", "Checking", and the first answer. Nothing more.
    assert not any(t.startswith("⏰") for t in world.texts())


def test_checks_happen_at_the_right_times(world):
    world.start_pickup()
    assert len(world.fetches) == 1  # (a) at 10:00
    world.clock_to(15, 40)
    assert len(world.fetches) == 1
    world.clock_to(15, 41)  # (b) 60 minutes before the 16:41 landing
    assert len(world.fetches) == 2
    world.clock_to(16, 33)
    assert len(world.fetches) == 2
    world.clock_to(16, 34)  # (c) 20 minutes before the 16:54 leave time
    assert len(world.fetches) == 3
    world.clock_to(17, 30)
    assert len(world.fetches) == 3


def test_update_is_sent_only_when_the_leave_time_changes(world):
    world.start_pickup()
    before = len(world.sent)
    world.clock_to(15, 41)  # lookup (b): nothing changed -> silence
    assert len(world.sent) == before
    world.raw = raw_flight(estimated="16:55")
    world.clock_to(16, 34)  # lookup (c): the plane is later -> update
    assert world.last() == "⏰ Update: LH1113 is now landing at 16:55. Leave home at 17:08 instead."
    assert len(world.sent) == before + 1


def test_changed_landing_in_check_b_sends_update(world):
    world.start_pickup()
    world.raw = raw_flight(estimated="16:20")
    world.clock_to(15, 41)
    assert world.last().startswith("⏰ Update: LH1113 is now landing at 16:20")
    assert "Leave home at 16:33" in world.last()


def test_landing_close_to_the_first_lookup_uses_only_two_lookups(world):
    world.now = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)  # 16:00, landing in 41 min
    world.start_pickup()
    assert len(world.fetches) == 1
    world.clock_to(16, 34)
    world.clock_to(17, 59)
    assert len(world.fetches) == 2  # (b) was already covered by (a)


def test_failed_recheck_uses_up_the_check_and_stays_quiet(world):
    world.start_pickup()
    before = len(world.sent)
    world.fetch_error = "source_failed: ReadTimeout"
    for hour in range(15, 20):
        for minute in range(0, 60):
            world.clock_to(hour, minute)
    assert len(world.sent) == before  # the user is not bothered
    assert len(world.fetches) == 3  # (a), then one failed try for (b) and one for (c): never more


def test_cancelled_flight_in_a_recheck_stops_the_pickup(world):
    world.start_pickup()
    world.raw = raw_flight(status="Canceled")
    world.clock_to(15, 41)
    assert "has been cancelled" in world.last()
    world.clock_to(18, 0)
    assert len(world.fetches) == 2


def test_flight_that_landed_long_ago_says_so(world):
    world.raw = raw_flight(estimated="09:30", status="Arrived")
    world.raw[0]["arrival"]["runwayTime"] = {"local": "2026-12-14 09:30+01:00"}
    world.start_pickup()
    assert "has already landed (at 09:30)" in world.last()
    assert "go now" in world.last()
    world.clock_to(15, 0)
    assert len(world.fetches) == 1


def test_leave_time_in_the_past_says_so_clearly(world):
    world.now = datetime(2026, 12, 14, 16, 0, tzinfo=timezone.utc)  # 17:00, leave was 16:54
    world.start_pickup()
    assert "has already passed" in world.last()
    assert "16:54" in world.last()


def test_recheck_after_the_leave_time_passed_warns_once(world):
    world.start_pickup()
    world.raw = raw_flight(estimated="16:20")  # earlier landing -> leave 16:33
    world.clock_to(16, 40)  # both (b) and (c) are due and 16:33 has passed
    assert "has already passed" in world.last()
    world.clock_to(18, 0)
    assert len(world.fetches) == 2


# ---------- saved to disk ----------

def test_pickups_survive_a_restart(world, tmp_path):
    world.start_pickup()
    again = world.make_bot(tmp_path / "pickups.json")
    assert again.chats["1"]["flight_number"] == "LH1113"
    assert again.chats["1"]["step"] == "tracking"
    world.bot = again
    world.clock_to(15, 41)
    assert len(world.fetches) == 2  # the restarted bot still does check (b)


def test_poll_once_answers_updates_and_remembers_the_offset(world, monkeypatch):
    updates = [{"update_id": 10, "message": {"chat": {"id": 9}, "text": "/start"}}]
    monkeypatch.setattr(bot, "get_updates", lambda offset, timeout: updates)
    world.bot.poll_once()
    assert world.last(9).startswith("👋 Hi!")
    assert world.bot.offset == 11


def test_an_error_inside_one_chat_does_not_kill_the_bot(world, monkeypatch):
    def boom(*args):
        raise ValueError("secret-ish detail")

    monkeypatch.setattr(world.bot, "got_flight", boom)
    world.bot.handle_update({"update_id": 1, "message": {"chat": {"id": 3}, "text": "/start"}})
    world.bot.handle_update({"update_id": 2, "message": {"chat": {"id": 3}, "text": "LH1113"}})
    assert "Sorry, something went wrong" in world.last(3)
    assert "secret-ish" not in world.last(3)
