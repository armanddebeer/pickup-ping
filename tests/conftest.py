"""Shared test setup: make 'import src...' work and keep real keys out."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def dummy_env(monkeypatch):
    """Give every test fake keys so nothing real is ever used."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "dummy-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    monkeypatch.setenv("OPENAI_API_KEY", "dummy-openai")
    monkeypatch.setenv("FLIGHT_API_KEY", "dummy-flight")
    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)


@pytest.fixture
def good_record():
    """A valid flight record as a plain dict (a delayed flight)."""
    return {
        "request_id": "req-test-1",
        "flight_number": "LH400",
        "flight_date": "2026-12-14",
        "status": "delayed",
        "scheduled_arrival": "2026-12-14T15:05:00+01:00",
        "estimated_arrival": "2026-12-14T15:40:00+01:00",
        "actual_arrival": None,
        "arrival_airport": "FRA",
        "terminal": "1",
        "home_address": "Kaiserstrasse 1, 60311 Frankfurt am Main",
        "drive_minutes_fallback": 35,
    }
