"""
Unit tests for the Agent UI <-> Gateway layer.

Why test this layer?
- It shapes the socket payloads/commands that the Master service expects.
- It normalises responses (ok/message/data) used by the UI.
- It's a great place to catch breaking API/contract changes early.

All tests stub the real socket call (gateway.send_request) to keep things
fast, offline, and deterministic.
"""

from importlib import import_module
import pytest

#import the gateway module under test..
gateway = import_module("agent_pi.app.gateway")


class DummySocket:
    """
    Minimal fake for the low level socket call used by the gateway.

    It records the last (cmd, payload, src) triplet and returns a canned response,
    so tests can assert:
      - The command name (e.g., "register", "login", "booking")
      - The shaped payload fields/values
      - How the gateway interprets the response (ok/message/data)
    """
    def __init__(self, response):
        self.last = None
        self.response = response

    def __call__(self, cmd, payload, src=None):
        self.last = (cmd, payload, src)
        return self.response


# -----------------------------------------------------------------------------
# Registration
# -----------------------------------------------------------------------------

def test_register_user_ok(monkeypatch):
    """Gateway sends 'register' with expected fields and returns ok/message."""
    dummy = DummySocket({"ok": True, "message": "Registration successful"})
    monkeypatch.setattr(gateway, "send_request", dummy)

    ok, msg = gateway.register_user(
        {"email": "a@b.c", "password": "pw", "name": "A", "uni_id": "u1"}
    )

    assert ok is True
    assert "successful" in msg.lower()
    assert dummy.last[0] == "register"
    assert dummy.last[1]["email"] == "a@b.c"
    assert dummy.last[1]["name"] == "A"
    assert dummy.last[1]["uni_id"] == "u1"


# -----------------------------------------------------------------------------
# Login
# -----------------------------------------------------------------------------

def test_login_error(monkeypatch):
    """Gateway surfaces backend login errors and returns (False, msg, None)."""
    dummy = DummySocket({"ok": False, "error": "Invalid credentials"})
    monkeypatch.setattr(gateway, "send_request", dummy)

    ok, msg, data = gateway.login_user("a@b.c", "bad")

    assert ok is False
    assert "invalid" in msg.lower()
    assert data is None


# -----------------------------------------------------------------------------
# Booking
# -----------------------------------------------------------------------------

def test_book_room_payload_and_response(monkeypatch):
    """
    Gateway sends 'booking' with user/room/time fields and unwraps booking_id
    from the backend response.
    """
    dummy = DummySocket({"ok": True, "message": "Booked", "data": {"booking_id": 123}})
    monkeypatch.setattr(gateway, "send_request", dummy)

    ok, msg, data = gateway.book_room(
        1,  # user_id
        2,  # room_id
        "2025-10-21T10:00:00",
        "2025-10-21T11:00:00",
    )

    assert ok is True
    assert data["booking_id"] == 123

    cmd, payload, src = dummy.last
    assert cmd == "booking"
    assert payload["user_id"] == 1
    assert payload["room_id"] == 2
    assert payload["start_ts"].endswith("10:00:00")
    assert payload["end_ts"].endswith("11:00:00")
    assert src == "agent_ui" or src is None  # accept either if gateway doesn't set src


# -----------------------------------------------------------------------------
# Get user bookings 
# -----------------------------------------------------------------------------

@pytest.mark.skipif(
    not hasattr(gateway, "get_user_bookings"),
    reason="gateway.get_user_bookings not implemented in this codebase",
)
def test_get_user_bookings_ok(monkeypatch):
    """Gateway passes through 'get_user_bookings' and unwraps data list."""
    dummy = DummySocket({
        "ok": True,
        "data": [
            {"id": 10, "room_id": 5, "start_ts": "2025-10-21T09:00:00", "end_ts": "2025-10-21T10:00:00"}
        ],
    })
    monkeypatch.setattr(gateway, "send_request", dummy)

    ok, msg, data = gateway.get_user_bookings(1)

    assert ok is True
    assert isinstance(data, list) and data and data[0]["id"] == 10

    cmd, payload, src = dummy.last
    assert cmd == "get_user_bookings"
    assert payload["user_id"] == 1


@pytest.mark.skipif(
    not hasattr(gateway, "get_user_bookings"),
    reason="gateway.get_user_bookings not implemented in this codebase",
)
def test_get_user_bookings_error(monkeypatch):
    """Gateway surfaces backend errors for 'get_user_bookings'."""
    dummy = DummySocket({"ok": False, "error": "no bookings"})
    monkeypatch.setattr(gateway, "send_request", dummy)

    ok, msg, data = gateway.get_user_bookings(42)

    assert ok is False
    assert "booking" in msg.lower() or "no" in msg.lower()
    assert data is None
