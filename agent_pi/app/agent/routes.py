"""
Flask routes for the Agent UI.

We provide:
  • auth (register/login/logout)
  • student dashboard (search/book/cancel/use/return)
  • staff dashboard (room status control, notifications)
  • simple NLP booking endpoints

Design choices:
  • Routes remain thin and delegate to the gateway facade.
  • We guard all state with safe defaults and clear flashes.
  • We use logging (not print) so verbosity is configurable.
"""

from __future__ import annotations
import logging
from datetime import date
from typing import Any, Dict, List, Optional, Tuple
from flask import (
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
    flash,
)
from . import agent_bp
from ..gateway import (
    register_user,
    login_user,
    search_rooms,
    book_room,
    cancel_booking,
    use_room,
    return_room,
    set_room_status,
    get_user_bookings,
    get_booking_token,
    get_rooms,
)
from ..mqtt_client import pop_notifications
from ..nlp_booking import parse_booking_text, create_booking_from_text, validate_parsed


logger = logging.getLogger("agent.routes")






# ----------------------------- helpers ------------------------------------ #

def _require_login() -> Optional[Dict[str, Any]]:
    """
    return a minimal user context dict when logged in, else None.
    Useful for route guards without pulling from the DB again.
    """
    try:
        uid = session.get("uid")
        if not uid:
            return None
        return {"id": uid, "role": session.get("role"), "name": session.get("name")}
    except Exception:
        logger.exception("session access failed")
        return None







# -------------------------- notifications --------------------------------- #
@agent_bp.get("/notifications")
def ui_notifications():
    """
    return a filtered list of MQTT notifications for the current user role.
    Staff see /staff and /all; students see /students and /all.
    """
    user = _require_login()
    if not user:
        return jsonify([])

    role = (user.get("role") or "").upper()
    notes = pop_notifications() or []

    filtered: List[Dict[str, Any]] = []
    for note in notes:
        topic = str(note.get("topic") or "")
        if topic.endswith("/all"):
            filtered.append(note)
        elif role == "STAFF" and topic.endswith("/staff"):
            filtered.append(note)
        elif role == "STUDENT" and topic.endswith("/students"):
            filtered.append(note)

    return jsonify(filtered)






# ------------------------------- auth ------------------------------------- #
@agent_bp.get("/register")
def ui_register():
    """render the registration form."""
    return render_template("agent/register.html")







@agent_bp.post("/register")
def ui_register_post():
    """
    validate RMIT email and forward data to Master Pi via the gateway.
    On success we redirect to login; otherwise back to register with a flash.
    """
    email = (request.form.get("email") or "").strip().lower()
    if not email.endswith("@rmit.edu.au"):
        flash("Only @rmit.edu.au emails are allowed.", "danger")
        return redirect(url_for("agent.ui_register"))

    data = {
        "email": email,
        "password": request.form.get("password") or "",
        "name": (request.form.get("name") or "").strip(),
        "uni_id": (request.form.get("uni_id") or "").strip(),
    }
    ok, msg = register_user(data)
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("agent.ui_login" if ok else "agent.ui_register"))


@agent_bp.get("/login")
def ui_login():
    """render the login page."""
    return render_template("agent/login.html")


@agent_bp.post("/login")
def ui_login_post():
    """
    authenticate the user and store a tiny session context.
    Staff are later redirected to the staff dashboard automatically.
    """
    email = (request.form.get("email") or "").strip().lower()
    password = request.form.get("password") or ""
    ok, msg, user = login_user(email, password)
    if not ok or not user:
        flash(msg or "Login failed", "danger")
        return redirect(url_for("agent.ui_login"))

    session["uid"] = user.get("id")
    session["name"] = user.get("name")
    session["role"] = user.get("role")
    flash(msg or "Login successful", "success")
    return redirect(url_for("agent.ui_dashboard"))







@agent_bp.post("/logout")
def ui_logout():
    """clear the session and redirect to login."""
    session.clear()
    flash("Logged out", "success")
    return redirect(url_for("agent.ui_login"))







# --------------------------- dashboards ----------------------------------- #

@agent_bp.get("/security_dashboard")
def ui_security_dashboard():
    """
    Staff-only dashboard. We list rooms and expose room status controls.
    """
    u = _require_login()
    if not u:
        return redirect(url_for("agent.ui_login"))
    if (u.get("role") or "").upper() != "STAFF":
        flash("Access denied: Staff only.", "danger")
        return redirect(url_for("agent.ui_dashboard"))

    uid = u.get("id")
    success, msg, rooms = get_rooms(uid)
    if not success:
        flash(msg or "Failed to load rooms", "danger")
        rooms = []
    return render_template("agent/security_dashboard.html", user=u, rooms=rooms)







@agent_bp.get("/dashboard")
def ui_dashboard():
    """
    Student dashboard. If staff visits this route, we guide them to staff page.
    """
    u = _require_login()
    if not u:
        return redirect(url_for("agent.ui_login"))

    if (u.get("role") or "").upper() == "STAFF":
        return redirect(url_for("agent.ui_security_dashboard"))

    _, _, data = get_user_bookings(u["id"])
    my_bookings = data or []
    return render_template(
        "agent/dashboard.html",
        user=u,
        my_bookings=my_bookings,
        today=date.today().isoformat(),
    )







# --------------------------- student flows -------------------------------- #

@agent_bp.post("/search")
def ui_search():
    """search for available rooms for the given window."""
    u = _require_login()
    if not u:
        return redirect(url_for("agent.ui_login"))
    if (u.get("role") or "").upper() == "STAFF":
        return redirect(url_for("agent.ui_security_dashboard"))

    start_ts = request.form.get("start_ts")
    end_ts = request.form.get("end_ts")
    results = search_rooms(start_ts, end_ts) if (start_ts and end_ts) else []
    return render_template(
        "agent/search_results.html",
        user=u,
        start_ts=start_ts,
        end_ts=end_ts,
        results=results,
    )







@agent_bp.post("/book")
def ui_book():
    """create a booking for the selected room and window."""
    u = _require_login()
    if not u:
        return redirect(url_for("agent.ui_login"))
    if (u.get("role") or "").upper() == "STAFF":
        return redirect(url_for("agent.ui_security_dashboard"))

    ok, msg, data = book_room(
        u["id"],
        int(request.form["room_id"]),
        request.form["start_ts"],
        request.form["end_ts"],
    )
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("agent.ui_dashboard"))


@agent_bp.post("/cancel")
def ui_cancel():
    """cancel a booking by id."""
    u = _require_login()
    if not u:
        return redirect(url_for("agent.ui_login"))
    if (u.get("role") or "").upper() == "STAFF":
        return redirect(url_for("agent.ui_security_dashboard"))

    ok, msg = cancel_booking(u["id"], int(request.form["booking_id"]))
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("agent.ui_dashboard"))


@agent_bp.post("/use")
def ui_use():
    """request Room Pi to authorize and start the booking."""
    u = _require_login()
    if not u:
        return redirect(url_for("agent.ui_login"))
    if (u.get("role") or "").upper() == "STAFF":
        return redirect(url_for("agent.ui_security_dashboard"))

    booking_id = int(request.form["booking_id"])
    room_id = int(request.form.get("room_id"))
    token = get_booking_token(booking_id)
    logger.info("Using token for booking %s (room_id=%s)", booking_id, room_id)

    ok, msg = use_room(booking_id, token, room_id)
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("agent.ui_dashboard"))


@agent_bp.post("/return")
def ui_return():
    """mark the booking as returned/finished."""
    u = _require_login()
    if not u:
        return redirect(url_for("agent.ui_login"))
    if (u.get("role") or "").upper() == "STAFF":
        return redirect(url_for("agent.ui_security_dashboard"))

    ok, msg = return_room(u["id"], int(request.form["booking_id"]))
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("agent.ui_dashboard"))







# ------------------------------ staff ops --------------------------------- #

@agent_bp.post("/set_status")
def ui_set_room_status():
    """Staff sets a room's status (AVAILABLE/IN_USE/MAINTENANCE/FAULT)."""
    u = _require_login()
    if not u:
        return redirect(url_for("agent.ui_login"))

    room_code = (request.form.get("room_code") or "").strip()
    status = (request.form.get("status") or "").strip().upper()
    if not room_code or status not in {"AVAILABLE", "IN_USE", "MAINTENANCE", "FAULT"}:
        flash("Invalid room code or status.", "danger")
        return redirect(url_for("agent.ui_security_dashboard"))

    ok, msg = set_room_status(room_code, status)
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("agent.ui_security_dashboard"))







# ------------------------- NLP booking endpoints -------------------------- #
# [ENHANCEMENT: NLP Booking Assistant] HTTP endpoint that accepts NL text and creates a booking.
@agent_bp.get("/nlp/book")
def ui_nlp_book():
    """render the Agent-side NLP booking UI."""
    user = _require_login()
    if not user:
        flash("Please log in to use natural language booking", "warning")
        return redirect(url_for("agent.ui_login"))
    return render_template("agent/nlp_book.html", user=user)


@agent_bp.post("/nlp/book")
def api_nlp_book():
    """
    parse free-form booking text or accept a confirmation payload from the
    client and try to book accordingly.

    Body (JSON):
      - { "text": "book A101 from 1pm to 2pm" }
      - OR a confirmation payload:
        { "raw": "...", "room": "A101", "start": "...", "end": "...",
          "duration_minutes": 60, "attendees": 2 }
    """
    user = _require_login()
    if not user:
        return jsonify({"ok": False, "error": "not_logged_in"}), 401

    data = request.get_json(silent=True) or {}

    # Confirmation payload path
    if "raw" in data and ("start" in data or "duration_minutes" in data or "end" in data):
        parsed = {
            "raw": data.get("raw"),
            "room": data.get("room"),
            "start": data.get("start"),
            "end": data.get("end"),
            "duration_minutes": data.get("duration_minutes"),
            "attendees": data.get("attendees"),
            "features": data.get("features", []),
        }
        resp = create_booking_from_text(user["id"], parsed)
        return jsonify(resp)

    text = (data.get("text") or "").strip()
    if not text:
        return jsonify({"ok": False, "error": "empty_text"}), 400

    parsed = parse_booking_text(text)
    ok, missing = validate_parsed(parsed)
    if not ok:
        return jsonify({"ok": False, "missing": missing, "parsed": parsed})

    result = create_booking_from_text(user["id"], parsed)
    return jsonify(result)
