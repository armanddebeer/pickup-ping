"""Failure case 5: Telegram problems must become 'destination_failed' errors."""
from unittest import mock

import pytest
import requests

from src.telegram_client import DestinationError, send_message

PAYLOAD = {"chat_id": 12345, "text": "Leave home at 15:45."}


def fake_response(status, body=None):
    """Build a fake requests response with a status code and JSON body."""
    response = mock.Mock()
    response.status_code = status
    response.json.return_value = body or {}
    return response


def test_success_returns_message_id():
    """A 200 answer with ok=true returns Telegram's message_id."""
    ok = fake_response(200, {"ok": True, "result": {"message_id": 77}})
    with mock.patch("src.telegram_client.requests.post", return_value=ok):
        assert send_message(PAYLOAD, sleep=lambda s: None) == 77


def test_400_fails_at_once_without_retry():
    """A 400 error is final: no retries, error says destination_failed: 400."""
    with mock.patch("src.telegram_client.requests.post",
                    return_value=fake_response(400)) as post:
        with pytest.raises(DestinationError) as problem:
            send_message(PAYLOAD, sleep=lambda s: None)
    assert "destination_failed: 400" in str(problem.value)
    assert post.call_count == 1


def test_500_every_time_fails_after_four_tries():
    """A 500 four times in a row gives up with destination_failed: 500."""
    waits = []
    with mock.patch("src.telegram_client.requests.post",
                    return_value=fake_response(500)) as post:
        with pytest.raises(DestinationError) as problem:
            send_message(PAYLOAD, sleep=waits.append)
    assert "destination_failed: 500" in str(problem.value)
    assert post.call_count == 4
    assert waits == [1, 2, 4]


def test_500_then_success_recovers():
    """A 500 followed by a 200 still delivers the message."""
    answers = [fake_response(500),
               fake_response(200, {"ok": True, "result": {"message_id": 5}})]
    with mock.patch("src.telegram_client.requests.post", side_effect=answers):
        assert send_message(PAYLOAD, sleep=lambda s: None) == 5


def test_network_error_message_hides_the_token():
    """A network error is reported by type only, never with the token in it."""
    boom = requests.ConnectionError("https://api.telegram.org/botdummy-token/sendMessage")
    with mock.patch("src.telegram_client.requests.post", side_effect=boom):
        with pytest.raises(DestinationError) as problem:
            send_message(PAYLOAD, sleep=lambda s: None)
    assert "ConnectionError" in str(problem.value)
    assert "dummy-token" not in str(problem.value)


def test_missing_token_fails_before_any_request(monkeypatch):
    """With no bot token set, we fail without calling Telegram at all."""
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    with mock.patch("src.telegram_client.requests.post") as post:
        with pytest.raises(DestinationError):
            send_message(PAYLOAD, sleep=lambda s: None)
    post.assert_not_called()
