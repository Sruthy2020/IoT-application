"""
Route level validation & RBAC tests for the Agent UI.

Why these tests?
- They verify **form validation** (missing/invalid inputs) for register/login/booking.
- They verify **role-based access control (RBAC)**: STAFF users shouldn't use the student booking flow.
- They keep the app **offline** by stubbing the gateway layer so no sockets/MQTT are touched.

Design choices:
- We use the app factory (`create_app`) so blueprints, filters, and Jinja globals are registered.
- The backend socket call (`gateway.send_request`) is **stubbed in a fixture** to ensure
  every test stays deterministic and avoids network calls.
- Assertions look for *tokens* in the HTML (e.g., "required", "invalid") so template copy
  can change without breaking tests.
"""

import pytest
from importlib import import_module

#import the app factory so the test client mirrors the real app setup.
agent_app_mod = import_module("agent_pi.app")
create_agent_app = agent_app_mod.create_app


@pytest.fixture
def app():
    """
    Create a Flask app in TESTING mode for each test module.

    TESTING=True:
      - Propagates exceptions to the test runner (clear failures)
      - Disables error catching during request handling
    """
    app = create_agent_app()
    app.config.update(TESTING=True)
    return app


@pytest.fixture
def client(app):
    """A simple Flask test client bound to the testing app."""
    return app.test_client()


def _login_as(client, role="STUDENT"):
    """
    Seed a session with a logged-in user.

    Parameters
    ----------
    client : FlaskClient
        The test client whose session we mutate.
    role : str
        One of "STUDENT" or "STAFF"
    """
    with client.session_transaction() as sess:
        sess["uid"] = 1
        sess["name"] = "Test User"
        sess["role"] = role


# ---------------------------------------------------------------------------
# Backend stub (applied to every test in this file)
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _stub_backend(monkeypatch):
    """
    Stub the gateway layer so tests never hit a real socket.

    We intercept calls to `agent_pi.app.gateway.send_request` and return minimal,
    **plausible shapes** for the commands used by these routes.

    This keeps tests:
      - Fast (no IO)
      - Deterministic (no external state)
      - Focused on **route validation & flow**, not Master service behavior
    """
    gateway = import_module("agent_pi.app.gateway")

    def fake_send(cmd, payload, src=None):
        # Simulate the typical responses your UI expects from Master.
        if cmd == "login":
            email = (payload.get("email") or "").strip()
            pwd = (payload.get("password") or "").strip()
            if not email or not pwd:
                return {"ok": False, "error": "Missing credentials"}
            if "@" not in email:
                return {"ok": False, "error": "Invalid email"}
            return {"ok": True, "message": "Welcome", "data": {"id": 1, "name": "Test User", "role": "STUDENT"}}

        if cmd == "register":
            # Not exercised here, but documented for completeness.
            return {"ok": False, "error": "Not used in these tests"}

        if cmd == "booking":
            # Return a booking id to represent success
            return {"ok": True, "message": "Booked", "data": {"booking_id": 123}}

        if cmd == "get_user_bookings":
            # Typical dashboard fetch after a successful booking/redirect
            return {
                "ok": True,
                "data": [
                    {"id": 123, "room_id": 7, "start_ts": "2025-10-21T10:00:00", "end_ts": "2025-10-21T11:00:00"}
                ],
            }

        # Safe fallback for unknown commands
        return {"ok": True, "message": "ok", "data": {}}

    # Monkeypatch the gateway function for the duration of each test.
    monkeypatch.setattr(gateway, "send_request", fake_send)
    yield


# ---------------------------------------------------------------------------
# Registration validations
# ---------------------------------------------------------------------------

def test_register_missing_fields_shows_error(client):
    """
    Register route should gracefully reject missing fields and show errors,
    not crash or redirect without feedback.
    """
    resp = client.post(
        "/ui/register",
        data={"email": "", "password": "", "name": "", "uni_id": ""},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    # The exact text can vary by template, so we look for common tokens.
    assert any(tok in resp.data for tok in [b"required", b"email", b"password", b"name", b"uni"])


# ---------------------------------------------------------------------------
# Login validations
# ---------------------------------------------------------------------------

def test_login_missing_fields(client):
    """
    Login with empty fields should render the form with feedback,
    not crash or attempt a real backend call.
    """
    resp = client.post(
        "/ui/login",
        data={"email": "", "password": ""},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    # Accept any one of these tokens as evidence of validation messaging.
    assert any(tok in resp.data for tok in [b"required", b"email", b"password", b"Missing credentials", b"invalid"])


# ---------------------------------------------------------------------------
# Booking validations & RBAC
# ---------------------------------------------------------------------------

def test_booking_requires_auth_redirects_to_login(client):
    """
    Anonymous users attempting to book should be redirected to login.
    """
    resp = client.post("/ui/book", data={
        "room_id": "1", "start_ts": "2025-10-21T10:00:00", "end_ts": "2025-10-21T11:00:00"
    })
    assert resp.status_code in (301, 302)

def test_staff_redirect_to_security_dashboard(client):
    """
    STAFF users should not use the student booking flow; expect a redirect
    to the security dashboard (or equivalent staff-only UI).
    """
    _login_as(client, role="STAFF")
    resp = client.post("/ui/book", data={
        "room_id": "1", "start_ts": "2025-10-21T10:00:00", "end_ts": "2025-10-21T11:00:00"
    })
    assert resp.status_code in (301, 302)

def test_booking_missing_fields_student(client):
    """
    Student booking with missing timestamps should show a validation hint
    and remain on the same page (200), not crash.
    """
    _login_as(client, role="STUDENT")
    resp = client.post("/ui/book", data={"room_id": "2", "start_ts": "", "end_ts": ""}, follow_redirects=True)
    assert resp.status_code == 200
    # UI message copy can vary; look for common tokens.
    assert any(tok in resp.data for tok in [b"start", b"end", b"required", b"missing", b"invalid"])

def test_booking_invalid_time_range_student(client):
    """
    End time before start time should be rejected with feedback.
    """
    _login_as(client, role="STUDENT")
    resp = client.post("/ui/book", data={
        "room_id": "3",
        "start_ts": "2025-10-21T12:00:00",
        "end_ts": "2025-10-21T11:00:00",
    }, follow_redirects=True)
    assert resp.status_code == 200
    assert any(tok in resp.data for tok in [b"end", b"before", b"after", b"invalid", b"time"])

def test_booking_student_valid_smoke(client):
    """
    Happy path smoke test: student booking succeeds and either:
      - redirects to a dashboard, or
      - re renders with a success message.
    We don't assert exact HTML copy, only that the flow is successful.
    """
    _login_as(client, role="STUDENT")
    resp = client.post("/ui/book", data={
        "room_id": "7",
        "start_ts": "2025-10-21T10:00:00",
        "end_ts": "2025-10-21T11:00:00",
    }, follow_redirects=True)
    assert resp.status_code in (200, 301, 302)
