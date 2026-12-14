"""Helper: ask Google Routes how long the drive from home to the airport takes."""
import os

import requests
from dotenv import load_dotenv

load_dotenv()
ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"


def airport_destination(record):
    """Turn the airport code and terminal into something Google can find."""
    text = f"{record.arrival_airport} airport"
    if record.terminal:
        text += f" terminal {record.terminal}"
    return text


def get_drive_minutes(record):
    """Return (minutes, source). Falls back to the typed drive time if Google fails."""
    fallback = (record.drive_minutes_fallback, "user_fallback")
    key = os.getenv("GOOGLE_MAPS_API_KEY")
    if not key:
        return fallback

    body = {
        "origin": {"address": record.home_address},
        "destination": {"address": airport_destination(record)},
        "travelMode": "DRIVE",
        "routingPreference": "TRAFFIC_AWARE",
    }
    headers = {"X-Goog-Api-Key": key, "X-Goog-FieldMask": "routes.duration"}
    try:
        response = requests.post(ROUTES_URL, json=body, headers=headers, timeout=10)
        response.raise_for_status()
        seconds = int(response.json()["routes"][0]["duration"].rstrip("s"))
    except (requests.RequestException, KeyError, IndexError, ValueError):
        return fallback
    return max(1, round(seconds / 60)), "routes_api"


if __name__ == "__main__":
    import json
    import sys

    from src.input_validation import validate_input

    with open(sys.argv[1]) as handle:
        record = validate_input(json.load(handle))
    print("GOOGLE ASKED FOR:", record.home_address, "->", airport_destination(record))
    minutes, source = get_drive_minutes(record)
    print("DRIVE:", minutes, "min, source:", source)