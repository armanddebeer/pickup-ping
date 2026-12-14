"""Tests for turning AeroDataBox answers into flight records (no network)."""
import json
from pathlib import Path

import pytest

from src.flight_client import SourceError, fetch_flight, to_record
from src.input_validation import validate_input

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
TRIP = {
    "request_id": "req-test-2",
    "flight_number": "LH401",
    "flight_date": "2026-12-14",
    "home_address": "Kaiserstrasse 1, 60311 Frankfurt am Main",
    "drive_minutes_fallback": 35,
}


def load_sample(name):
    """Read one saved flight response from examples/flights."""
    return json.loads((EXAMPLES / "flights" / name).read_text())


def test_delayed_sample_maps_to_delayed_status():
    """The saved 'Delayed' flight becomes a record with status delayed."""
    record = to_record(load_sample("delayed.json"), TRIP)
    assert record["status"] == "delayed"
    assert record["estimated_arrival"] == "2026-12-14T15:40:00+01:00"
    assert validate_input(record).status == "delayed"


def test_cancelled_sample_maps_to_cancelled_status():
    """The saved 'Canceled' flight becomes status cancelled with no estimate."""
    record = to_record(load_sample("cancelled.json"), TRIP)
    assert record["status"] == "cancelled"
    assert record["estimated_arrival"] is None


def test_empty_answer_is_a_source_error():
    """An empty flight list raises source_failed: flight not found."""
    with pytest.raises(SourceError) as problem:
        to_record([], TRIP)
    assert "source_failed: flight not found" in str(problem.value)


def test_missing_flight_key_fails_without_network(monkeypatch):
    """With no flight API key set, fetch_flight fails before any request."""
    monkeypatch.delenv("FLIGHT_API_KEY")
    with pytest.raises(SourceError) as problem:
        fetch_flight("LH401", "2026-12-14")
    assert "FLIGHT_API_KEY" in str(problem.value)


def test_departure_country_and_city_are_copied_into_the_record():
    """The saved LH401 sample leaves from New York (US): outside Schengen."""
    record = to_record(load_sample("delayed.json"), TRIP)
    assert record["origin_country"] == "US"
    assert record["origin_city"] == "New York"
    assert validate_input(record).origin_country == "US"


def test_madrid_sample_is_inside_schengen():
    record = to_record(load_sample("schengen.json"), TRIP)
    assert (record["origin_country"], record["origin_city"]) == ("ES", "Madrid")


def test_missing_or_odd_departure_gives_unknown_country():
    """No departure block, or a strange country value: the country stays None."""
    flights = load_sample("delayed.json")
    flights[0]["departure"] = None
    assert to_record(flights, TRIP)["origin_country"] is None
    flights[0]["departure"] = {"airport": {"countryCode": "Germany"}}
    assert to_record(flights, TRIP)["origin_country"] is None
