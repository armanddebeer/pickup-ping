"""Contract 1: check the flight record before anything else happens."""
import json
import re
import sys
from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

FLIGHT_NUMBER_PATTERN = re.compile(r"^[A-Z0-9]{2}[0-9]{1,4}$")
AIRPORT_PATTERN = re.compile(r"^[A-Z]{3}$")
COUNTRY_PATTERN = re.compile(r"^[A-Z]{2}$")


class InputError(Exception):
    """Raised when the flight record breaks the input contract."""


class FlightRecord(BaseModel):
    model_config = ConfigDict(strict=True)

    # Required fields
    request_id: str
    flight_number: str
    flight_date: str
    status: Literal["scheduled", "active", "delayed", "landed", "cancelled"]
    scheduled_arrival: str
    arrival_airport: str
    home_address: str

    # Optional fields
    estimated_arrival: Optional[str] = None
    actual_arrival: Optional[str] = None
    terminal: Optional[str] = None
    origin_country: Optional[str] = None  # 2-letter country of the departure airport, e.g. ES
    origin_city: Optional[str] = None
    drive_minutes_fallback: Optional[int] = None

    @field_validator("request_id", "home_address")
    @classmethod
    def not_empty(cls, value):
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("flight_number")
    @classmethod
    def check_flight_number(cls, value):
        if not FLIGHT_NUMBER_PATTERN.match(value):
            raise ValueError("must look like LH400")
        return value

    @field_validator("flight_date")
    @classmethod
    def check_flight_date(cls, value):
        date.fromisoformat(value)
        return value

    @field_validator("arrival_airport")
    @classmethod
    def check_airport(cls, value):
        if not AIRPORT_PATTERN.match(value):
            raise ValueError("must be a 3-letter code like FRA")
        return value

    @field_validator("scheduled_arrival", "estimated_arrival", "actual_arrival")
    @classmethod
    def check_timestamp(cls, value):
        if value is None:
            return value
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            raise ValueError("needs a timezone, like +01:00")
        return value

    @field_validator("origin_country")
    @classmethod
    def check_country(cls, value):
        if value is not None and not COUNTRY_PATTERN.match(value):
            raise ValueError("must be a 2-letter country code like ES")
        return value

    @field_validator("drive_minutes_fallback")
    @classmethod
    def check_drive_minutes(cls, value):
        if value is not None and not 1 <= value <= 300:
            raise ValueError("must be between 1 and 300")
        return value


def error_code(error_type):
    """Turn a Pydantic error type into one of our contract error codes."""
    if error_type == "missing":
        return "missing_field"
    if error_type.endswith("_type"):
        return "invalid_type"
    return "invalid_value"


def validate_input(data):
    """Return a checked FlightRecord, or raise InputError with clear reasons."""
    if not isinstance(data, dict):
        raise InputError("invalid_type: record")
    try:
        record = FlightRecord.model_validate(data)
    except ValidationError as exc:
        problems = []
        for err in exc.errors():
            field = str(err["loc"][0]) if err["loc"] else "record"
            problems.append(f"{error_code(err['type'])}: {field}")
        raise InputError("; ".join(problems)) from None
    if record.status == "landed" and not record.actual_arrival:
        raise InputError("invalid_value: actual_arrival")
    return record


if __name__ == "__main__":
    with open(sys.argv[1]) as file:
        raw = json.load(file)
    try:
        checked = validate_input(raw)
        print("VALID:", checked.request_id, checked.flight_number, checked.status)
    except InputError as problem:
        print("REJECTED:", problem)
