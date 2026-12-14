"""Contract 3: deliver the checked message to Telegram, with retries."""
import os
import time

import requests
from dotenv import load_dotenv

load_dotenv()
RETRY_WAITS = (1, 2, 4)  # seconds to wait before retry 1, 2 and 3
RETRYABLE_CODES = (429, 500, 502, 503, 504)


class DestinationError(Exception):
    """Raised when Telegram does not accept the message."""


def send_message(payload, sleep=time.sleep):
    """POST the payload to Telegram and return Telegram's message_id."""
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise DestinationError("destination_failed: TELEGRAM_BOT_TOKEN is not set")
    url = f"https://api.telegram.org/bot{token}/sendMessage"

    problem = "unknown"
    for wait in (0,) + RETRY_WAITS:
        if wait:
            sleep(wait)
        try:
            response = requests.post(url, json=payload, timeout=10)
        except requests.RequestException as exc:
            # Only the error type: the full error text could contain the token.
            problem = f"network error ({type(exc).__name__})"
            continue
        if response.status_code in RETRYABLE_CODES:
            problem = str(response.status_code)
            continue
        if response.status_code != 200:
            raise DestinationError(f"destination_failed: {response.status_code}")
        body = response.json()
        if not body.get("ok"):
            raise DestinationError("destination_failed: ok=false")
        return body["result"]["message_id"]

    raise DestinationError(f"destination_failed: {problem} after 4 tries")


if __name__ == "__main__":
    from src.output_validation import build_payload

    payload = build_payload(os.getenv("TELEGRAM_CHAT_ID", ""), "Pick Up Ping test: hello from Python!")
    print("SENT, message_id:", send_message(payload))