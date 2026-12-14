"""Source: get the flight's live status from AeroDataBox, or from a saved sample."""
import json
import os
import re
from datetime import datetime

import requests
from dotenv import load_dotenv

load_dotenv()
FLIGHT_URL = "https://aerodatabox.p.rapidapi.com/flights/number/{number}/{date}"
DELAY_MINUTES = 15  # later than this counts as delayed
TIMEOUT_SECONDS = 20  # the free plan often takes 8-10 seconds

# AeroDataBox status words -> our contract 1 status words
STATUS_MAP = {
    "Arrived": "landed",
    "Canceled": "cancelled",
    "CanceledUncertain": "cancelled",
    "Delayed": "delayed",
    "Departed": "active",
    "EnRoute": "active",
    "Approaching": "active",
    "Expected": "scheduled",
    "CheckIn": "scheduled",
    "Boarding": "scheduled",
    "GateClosed": "scheduled",
}


class SourceError(Exception):
    """Raised when the flight data can't be fetched."""


def iso_time(block):
    """'2026-12-14 15:05+01:00' -> '2026-12-14T15:05:00+01:00' (or None)."""
    if not block or not block.get("local"):
        return None
    day, rest = block["local"].split(" ")
    clock, offset = rest[:5], rest[5:]
    return f"{day}T{clock}:00{offset}"


def fetch_flight(flight_number, flight_date, sample=None):
    """Return the raw flight list: from the sample file, or live from the API."""
    if sample:
        with open(sample) as handle:
            return json.load(handle)

    key = os.getenv("FLIGHT_API_KEY")
    if not key:
        raise SourceError("source_failed: FLIGHT_API_KEY is not set")
    url = FLIGHT_URL.format(number=flight_number, date=flight_date)
    headers = {"X-RapidAPI-Key": key, "X-RapidAPI-Host": "aerodatabox.p.rapidapi.com"}
    params = {"withAircraftImage": "false", "withLocation": "false"}
    try:
        response = requests.get(url, headers=headers, params=params, timeout=TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        raise SourceError(f"source_failed: {type(exc).__name__}") from None
    if response.status_code == 204:
        raise SourceError("source_failed: flight not found")
    if response.status_code != 200:
        raise SourceError(f"source_failed: {response.status_code}")
    return response.json()


def to_record(flights, trip):
    """Turn the API's answer + the trip details into a contract 1 record."""
    if not isinstance(flights, list) or not flights:
        raise SourceError("source_failed: flight not found")
    # A flight number can have several legs: pick the one landing on the trip date.
    flight = next(
        (f for f in flights
         if f.get("arrival", {}).get("scheduledTime", {}).get("local", "").startswith(trip["flight_date"])),
        flights[0],
    )
    arrival = flight.get("arrival", {})
    origin = (flight.get("departure") or {}).get("airport") or {}
    country = origin.get("countryCode")
    if not (isinstance(country, str) and re.fullmatch(r"[A-Za-z]{2}", country)):
        country = None  # unknown: pickup_math then uses the normal bag time
    city = origin.get("municipalityName") or origin.get("name")

    scheduled = iso_time(arrival.get("scheduledTime"))
    raw_status = flight.get("status", "Unknown")
    status = STATUS_MAP.get(raw_status, raw_status.lower())  # unknown words fail contract 1

    estimated, actual = None, None
    if status == "landed":
        actual = iso_time(arrival.get("runwayTime")) or iso_time(arrival.get("revisedTime"))
    elif status != "cancelled":
        estimated = iso_time(arrival.get("revisedTime")) or iso_time(arrival.get("predictedTime"))

    if status in ("scheduled", "active") and scheduled and estimated:
        late = datetime.fromisoformat(estimated) - datetime.fromisoformat(scheduled)
        if late.total_seconds() / 60 > DELAY_MINUTES:
            status = "delayed"

    return {
        "request_id": trip["request_id"],
        "flight_number": trip["flight_number"],
        "flight_date": trip["flight_date"],
        "status": status,
        "scheduled_arrival": scheduled,
        "estimated_arrival": estimated,
        "actual_arrival": actual,
        "arrival_airport": arrival.get("airport", {}).get("iata"),
        "terminal": arrival.get("terminal"),
        "origin_country": country.upper() if country else None,
        "origin_city": city[:40] if isinstance(city, str) and city.strip() else None,
        "home_address": trip["home_address"],
        "drive_minutes_fallback": trip.get("drive_minutes_fallback"),
    }


def get_record(trip, sample=None):
    """Fetch the flight and return the record for contract 1."""
    flights = fetch_flight(trip["flight_number"], trip["flight_date"], sample)
    return to_record(flights, trip)


if __name__ == "__main__":
    import sys

    with open(sys.argv[1]) as handle:
        trip_data = json.load(handle)
    sample_file = sys.argv[2] if len(sys.argv) > 2 else None
    print("SOURCE:", sample_file or "live AeroDataBox")
    print(json.dumps(get_record(trip_data, sample_file), indent=2))
