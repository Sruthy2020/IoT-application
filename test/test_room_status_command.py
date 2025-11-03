"""
Gateway command shaping for 'room_set_status'.

Why test this?
- It's the contract between Agent UI and Master: command name + payload keys.
- A small regression here can silently break room state updates across the fleet.

Design:
- We monkeypatch `gateway.send_request` to avoid sockets and capture what's sent.
- Assertions are tolerant of case normalization on the `status` field.
"""

from importlib import import_module
import pytest

#import the gateway module under test
gateway = import_module("agent_pi.app.gateway")
set_room_status = gateway.set_room_status


class DummySocket:
    """
    Minimal fake for the low-level socket call used by the gateway.
    Records the last (cmd, payload, src) triplet and returns a canned response.
    """
    def __init__(self, response={"ok": True, "message": "ok"}):
        self.last = None
        self.response = response

    def __call__(self, cmd, payload, src=None):
        self.last = (cmd, payload, src)
        return self.response


def test_set_room_status_formats_command(monkeypatch):
    """
    Gateway should send command 'room_set_status' with required fields:
    - room_code: str
    - status: str  (case-insensitive; gateway may normalize)
    """
    dummy = DummySocket()
    monkeypatch.setattr(gateway, "send_request", dummy)

    ok, msg = set_room_status("A101", "fault")

    assert ok is True
    assert dummy.last is not None
    cmd, payload, src = dummy.last

    assert cmd == "room_set_status"
    assert payload["room_code"] == "A101"
    #accept normalization by the gateway (upper/lower/title etc.)
    assert str(payload["status"]).lower() == "fault"
    #the gateway may set 'src' to 'agent_ui'; tolerate either
    assert src in (None, "agent_ui")


def test_set_room_status_respects_case_insensitivity(monkeypatch):
    """
    Some UIs pass mixed case statuses. Ensure the gateway either keeps or
    normalizes them, but still sends a value equivalent to the requested one.
    """
    dummy = DummySocket()
    monkeypatch.setattr(gateway, "send_request", dummy)

    ok, msg = set_room_status("B202", "In_Use")
    assert ok is True
    cmd, payload, _ = dummy.last
    assert cmd == "room_set_status"
    #regardless of normalization, semantic value should match "IN_USE"
    assert str(payload["status"]).replace("-", "_").lower() == "in_use"


def test_set_room_status_propagates_backend_error(monkeypatch):
    """
    If the master service rejects the change (e.g., invalid status or room),
    the gateway should surface that failure back to the caller.
    """
    dummy = DummySocket(response={"ok": False, "error": "invalid status"})
    monkeypatch.setattr(gateway, "send_request", dummy)

    ok, msg = set_room_status("Z999", "NOT_A_STATUS")

    assert ok is False
    #message can vary.. assert it contains some hint of failure...
    assert any(tok in str(msg).lower() for tok in ["invalid", "error", "fail"])
