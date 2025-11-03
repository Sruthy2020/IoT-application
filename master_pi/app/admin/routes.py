# - Defines the admin Blueprint and all admin-facing views (dashboard, users, rooms,
#   announcements, logs, reports, environment guard, and per-room charts).
# - Routes are protected with admin_required (checks session["role"] == "ADMIN"]).
# - Uses SQLAlchemy for data access and Matplotlib for on-demand chart generation.
from __future__ import annotations
from datetime import datetime, timedelta
import os
from functools import wraps
from flask import (
    Blueprint, render_template, session, redirect, url_for,
    request, flash, current_app
)
from sqlalchemy import func, and_, or_
from ..extensions import db
from ..models import (
    User, Role, Room, RoomStatus,
    Booking, BookingStatus,
    Announcement, MessageLog, EnvReading
)
from . import admin_bp
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
import numpy as np
from werkzeug.security import generate_password_hash
from ..env_policy import (
    Thresholds, CompositePolicy, AvgThresholdStrategy, ZScoreStrategy, build_baseline
)
from sqlalchemy import select
from flask import render_template, jsonify, request, make_response
from flask import send_file, abort
from io import BytesIO
from datetime import datetime, timedelta, timezone
from app.config import LOCAL_TZ
from app.report import build_usage_report
import logging
logger = logging.getLogger("master.admin")



# -----------------------------------------------------------------------------
# helpers..
# -----------------------------------------------------------------------------
# [PATTERN: DECORATOR] Cross-cutting access control, reusable on many routes.
def admin_required(fn):
    """Decorator to ensure the user is an ADMIN; otherwise redirect to login."""
    @wraps(fn)
    def _wrap(*args, **kwargs):
        if session.get("role") != "ADMIN":
            return redirect(url_for("auth.ui_login"))
        return fn(*args, **kwargs)
    return _wrap





def to_iso_utc(dt):
    """Convert a datetime (naive assumed local) to ISO-8601 UTC '...Z' string."""
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=LOCAL_TZ)
    else:
        dt = dt.astimezone(LOCAL_TZ)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")





def _ensure_reports_dir() -> str:
    """Ensure /static/reports exists under the Flask app root and return its path."""
    out_dir = os.path.join(current_app.root_path, "static", "reports")
    os.makedirs(out_dir, exist_ok=True)
    return out_dir





def _iter_hours(start_dt: datetime, end_dt: datetime):
    """Yield each (UTC) hour boundary overlapped by [start_dt, end_dt)."""
    cur = start_dt.replace(minute=0, second=0, microsecond=0)
    while cur < end_dt:
        yield cur
        cur += timedelta(hours=1)





# -----------------------------------------------------------------------------
# dashboard..
# -----------------------------------------------------------------------------
@admin_bp.get("/")
@admin_required
def dashboard():
    """Admin landing page: show quick counts and recent non-telemetry logs."""
    counts = {
        "users":   db.session.scalar(db.select(func.count()).select_from(User)) or 0,
        "staff":   db.session.scalar(db.select(func.count()).select_from(User).filter(User.role == Role.STAFF)) or 0,
        "rooms":   db.session.scalar(db.select(func.count()).select_from(Room)) or 0,
        "bookings":db.session.scalar(db.select(func.count()).select_from(Booking)) or 0,
        "ann":     db.session.scalar(db.select(func.count()).select_from(Announcement)) or 0,
        "faults":  db.session.scalar(db.select(func.count()).select_from(Room).filter(Room.status == RoomStatus.FAULT)) or 0,
    }

    # Show last 10 non-telemetry messages for a higher-signal feed
    non_tel_q = (
        db.select(MessageLog)
          .where(~MessageLog.topic_or_cmd.ilike("%/telemetry"))
    )
    recent_logs = db.session.execute(
        non_tel_q.order_by(MessageLog.ts.desc()).limit(10)
    ).scalars().all()

    # Count non-telemetry messages in the last hour
    one_hr_ago = datetime.utcnow() - timedelta(hours=1)
    non_tel_count = db.session.scalar(
        db.select(func.count()).select_from(MessageLog)
          .where(
              MessageLog.ts >= one_hr_ago,
              ~MessageLog.topic_or_cmd.ilike("%/telemetry")
          )
    ) or 0

    # Latest telemetry timestamp (if any)
    last_tel = db.session.execute(
        db.select(MessageLog.ts)
          .where(MessageLog.topic_or_cmd.ilike("%/telemetry"))
          .order_by(MessageLog.ts.desc())
          .limit(1)
    ).scalar()

    return render_template(
        "admin/dashboard.html",
        counts=counts,
        recent_logs=recent_logs,
        non_tel_count=non_tel_count,
        last_tel=last_tel,
    )







# -----------------------------------------------------------------------------
# Users and roles..
# -----------------------------------------------------------------------------
@admin_bp.get("/users")
@admin_required
def users():
    """List users by type (students or staff; admins excluded)."""
    kind = (request.args.get("kind") or "users").lower()
    q = db.select(User).where(User.role != Role.ADMIN)
    if kind == "users":
        q = q.where(User.role == Role.STUDENT)
    elif kind == "staff":
        q = q.where(User.role == Role.STAFF)
    q = q.order_by(User.created_at.desc())
    items = db.session.execute(q).scalars().all()
    return render_template("admin/users.html", users=items, Role=Role, kind=kind)




@admin_bp.post("/users/<int:uid>/role")
@admin_required
def set_role(uid: int):
    """Change a user's role (STUDENT/STAFf only; Admins immutable here)."""
    role_str = (request.form.get("role") or "").upper()

    if role_str not in {"STUDENT", "STAFF"}:
        flash("Invalid role.", "danger")
        return redirect(url_for("admin.users", kind=request.args.get("kind", "users")))

    u = db.session.get(User, uid)
    if not u:
        flash("User not found.", "danger")
        return redirect(url_for("admin.users"))

    if u.role == Role.ADMIN:
        flash("Admin accounts cannot be modified here.", "danger")
        return redirect(url_for("admin.users"))

    u.role = Role(role_str)
    db.session.add(u)
    db.session.commit()
    flash(f"Updated role for {u.email} → {u.role.value}", "success")
    return redirect(url_for("admin.users", kind=request.args.get("kind", "users")))




@admin_bp.post("/staff/new")
@admin_required
def staff_new():
    """Create a STAFF account with basic validation on email/password/uni_id."""
    import re

    email = (request.form.get("email") or "").strip().lower()
    name  = (request.form.get("name") or "").strip()
    pw    = (request.form.get("password") or "").strip()
    uni   = (request.form.get("uni_id") or "").strip()

    # Required fields
    if not (email and name and pw):
        flash("All fields required.", "danger")
        return redirect(url_for("admin.users", kind="staff"))

    # Enforce RMIT domain for staff creation
    if not re.fullmatch(r"^[A-Za-z0-9._%+-]+@rmit\.edu\.au$", email):
        flash("Email must be a valid RMIT address (e.g. name@rmit.edu.au).", "danger")
        return redirect(url_for("admin.users", kind="staff"))

    if len(pw) < 6:
        flash("Password must be at least 6 characters.", "danger")
        return redirect(url_for("admin.users", kind="staff"))

    # Auto-generate uni_id from email prefix if not provided
    if not uni:
        uni = email.split("@", 1)[0]

    # Uniqueness checks
    exists_email = db.session.scalar(db.select(User.id).filter(User.email == email))
    if exists_email:
        flash("Email already exists.", "danger")
        return redirect(url_for("admin.users", kind="staff"))

    # Ensure unique uni_id (append -N suffix if needed)
    base_uni = uni
    i = 1
    while db.session.scalar(db.select(User.id).filter(User.uni_id == uni)):
        i += 1
        uni = f"{base_uni}-{i}"

    # Create the staff user
    u = User(
        email=email,
        name=name,
        pw_hash=generate_password_hash(pw),
        role=Role.STAFF,
        uni_id=uni,
    )
    db.session.add(u)
    db.session.commit()
    logger.info(f"Created staff: {email} (ID: {uni})")
    flash(f"Created staff: {email} (ID: {uni})", "success")
    return redirect(url_for("admin.users", kind="staff"))




@admin_bp.post("/staff/<int:uid>/delete")
@admin_required
def staff_delete(uid: int):
    """Delete a STAFF account (students/admins not allowed here)."""
    u = db.session.get(User, uid)
    if not u or u.role != Role.STAFF:
        flash("Only staff accounts can be deleted here.", "danger")
        return redirect(url_for("admin.users", kind="staff"))
    db.session.delete(u)
    db.session.commit()
    logger.info(f"Deleted staff account: {u.email} (ID: {u.uni_id})")
    flash("Staff account deleted.", "success")
    return redirect(url_for("admin.users", kind="staff"))




@admin_bp.get("/users/<int:uid>/edit")
@admin_required
def user_edit(uid: int):
    """Render edit form for a non-admin user."""
    u = db.session.get(User, uid)
    if not u:
        flash("User not found.", "danger")
        return redirect(url_for("admin.users"))
    if u.role == Role.ADMIN:
        flash("Admin accounts cannot be edited here.", "danger")
        return redirect(url_for("admin.users"))
    kind = (request.args.get("kind") or "users").lower()
    return redirect(url_for("admin.users", kind=kind)) 


@admin_bp.post("/users/<int:uid>/update")
@admin_required
def user_update(uid: int):
    """Persist edits to a non-admin user's profile (name/email/uni_id/role)."""
    kind = (request.form.get("kind") or "users").lower()

    u = db.session.get(User, uid)
    if not u:
        flash("User not found.", "danger")
        return redirect(url_for("admin.users", kind=kind))
    if u.role == Role.ADMIN:
        flash("Admin accounts cannot be edited here.", "danger")
        return redirect(url_for("admin.users", kind=kind))

    name   = (request.form.get("name") or "").strip()
    email  = (request.form.get("email") or "").strip().lower()
    uni_id = (request.form.get("uni_id") or "").strip()

    # Basic validation and uniqueness checks
    if not name or not email:
        flash("Name and email are required.", "danger")
        return redirect(url_for("admin.users", uid=uid, kind=kind))

    exists = db.session.scalar(
        db.select(User.id).where(User.email == email, User.id != uid)
    )
    if exists:
        flash("Email already in use.", "danger")
        return redirect(url_for("admin.users", uid=uid, kind=kind))

    if not uni_id:
        flash("University ID is required.", "danger")
        return redirect(url_for("admin.users", uid=uid, kind=kind))

    exists_uni = db.session.scalar(
        db.select(User.id).where(User.uni_id == uni_id, User.id != uid)
    )
    if exists_uni:
        flash("University ID already in use.", "danger")
        return redirect(url_for("admin.users", uid=uid, kind=kind))

    # Apply updates
    u.name = name
    u.email = email
    u.uni_id = uni_id

    # Optional role change (staff/student only)
    role_str = (request.form.get("role") or "").upper()
    if role_str in {"STUDENT", "STAFF"}:
        u.role = Role(role_str)

    db.session.add(u)
    db.session.commit()
    logger.info(f"Updated user: {u.email} (ID: {u.uni_id})")
    flash("Account updated.", "success")
    return redirect(url_for("admin.users", kind=kind))




@admin_bp.post("/users/<int:uid>/resetpw")
@admin_required
def user_resetpw(uid: int):
    """Admin-triggered user password reset (non-admin accounts)."""
    kind = (request.form.get("kind") or "users").lower()

    u = db.session.get(User, uid)
    if not u:
        flash("User not found.", "danger")
        return redirect(url_for("admin.users", kind=kind))
    if u.role == Role.ADMIN:
        flash("Admin accounts cannot be edited here.", "danger")
        return redirect(url_for("admin.users", kind=kind))

    new_pw = (request.form.get("password") or "").strip()
    if len(new_pw) < 6:
        flash("Password must be at least 6 characters.", "danger")
        return redirect(url_for("admin.users", uid=uid, kind=kind))

    u.pw_hash = generate_password_hash(new_pw)
    db.session.add(u)
    db.session.commit()
    logger.info(f"Reset password for user: {u.email} (ID: {u.uni_id})")
    flash("Password reset.", "success")
    return redirect(url_for("admin.users", uid=uid, kind=kind))








# -----------------------------------------------------------------------------
# Rooms and status..
# -----------------------------------------------------------------------------
@admin_bp.get("/rooms")
@admin_required
def rooms():
    """List all rooms and their current status."""
    q = db.session.execute(
        db.select(Room).order_by(Room.code.asc())
    ).scalars().all()
    return render_template("admin/rooms.html", rooms=q, RoomStatus=RoomStatus)




@admin_bp.post("/rooms/<string:code>/status")
@admin_required
def room_set_status(code: str):
    """Update a room's status and publish to MQTT (set_status)."""
    status = (request.form.get("status") or "").upper()
    if status not in {s.value for s in RoomStatus}:
        flash("Invalid status.", "danger")
        return redirect(url_for("admin.rooms"))

    room = db.session.execute(
        db.select(Room).filter(Room.code == code)
    ).scalar()
    if not room:
        flash("Room not found.", "danger")
        return redirect(url_for("admin.rooms"))

    old = room.status
    room.status = RoomStatus(status)
    db.session.add(room)
    db.session.commit()
    logger.info(f"Updated room: {room.name} (Code: {room.code})")

    # Best-effort publish to device network
    try:
        # [PATTERN: FACADE] Publish via simple method instead of raw MQTT client calls.
        current_app.mqtt_master.publish_set_status(code, status)
    except Exception:
        pass

    flash(f"{code}: {old.value} → {status}", "success")
    return redirect(url_for("admin.rooms"))




@admin_bp.post("/rooms/new")
@admin_required
def room_create():
    """Create a new room with code/name/capacity validation."""
    import re
    code = (request.form.get("code") or "").strip().upper()
    name = (request.form.get("name") or "").strip()
    cap_raw = (request.form.get("capacity") or "").strip()

    if not (code and name and cap_raw):
        flash("All fields are required.", "danger")
        return redirect(url_for("admin.rooms"))

    # Enforce short, clean codes
    if not re.fullmatch(r"^[A-Z0-9_-]{2,10}$", code):
        flash("Code must be 2-10 chars (A-Z, 0-9, _ or -).", "danger")
        return redirect(url_for("admin.rooms"))

    # Capacity numeric check
    try:
        capacity = int(cap_raw)
        if capacity < 1:
            raise ValueError
    except Exception:
        flash("Capacity must be a positive integer.", "danger")
        return redirect(url_for("admin.rooms"))

    # Unique room code
    exists = db.session.scalar(db.select(Room.id).where(Room.code == code))
    if exists:
        flash(f"Room code {code} already exists.", "danger")
        return redirect(url_for("admin.rooms"))

    r = Room(code=code, name=name, capacity=capacity)
    db.session.add(r)
    db.session.commit()
    logger.info(f"Created room: {name} (Code: {code}, Capacity: {capacity})")
    flash(f"Room {code} created.", "success")
    return redirect(url_for("admin.rooms"))











# -----------------------------------------------------------------------------
# Announcements
# -----------------------------------------------------------------------------
@admin_bp.get("/announcements")
@admin_required
def announcements():
    """List announcements newest first."""
    items = db.session.execute(
        db.select(Announcement).order_by(Announcement.ts.desc())
    ).scalars().all()
    return render_template("admin/announcements.html", items=items)




@admin_bp.post("/announcements/new")
@admin_required
def announcements_new():
    """Create and immediately publish an announcement over MQTT."""
    title = (request.form.get("title") or "").strip()
    body  = (request.form.get("body") or "").strip()
    audience = (request.form.get("audience") or "ALL").upper()
    if audience not in {"ALL", "STUDENTS", "STAFF"}:
        audience = "ALL"

    if not (title and body):
        flash("Title & body required.", "danger")
        return redirect(url_for("admin.announcements"))

    a = Announcement(title=title, body=body, audience=audience)
    db.session.add(a)
    db.session.commit()

    logger.info(f"Created announcement: {title} (ID: {a.id})")

    # Broadcast via MQTT; ignore failures
    try:
        topic = "university/alerts/all" if audience=="ALL" else (
            "university/alerts/students" if audience=="STUDENTS" else "university/alerts/staff"
        )
        current_app.mqtt_master.client.publish(
            topic, f"{title}: {body}", qos=1
        )
    except Exception:
        pass

    flash("Announcement published.", "success")
    return redirect(url_for("admin.announcements"))




@admin_bp.post("/announcements/<int:ann_id>/delete")
@admin_required
def announcements_delete(ann_id: int):
    """Delete an announcement by id."""
    a = db.session.get(Announcement, ann_id)
    if not a:
        flash("Announcement not found.", "danger")
        return redirect(url_for("admin.announcements"))
    db.session.delete(a)
    db.session.commit()
    logger.info(f"Deleted announcement: {a.title} (ID: {a.id})")
    flash("Announcement deleted.", "success")
    return redirect(url_for("admin.announcements"))







# -----------------------------------------------------------------------------
# logs..
# -----------------------------------------------------------------------------
@admin_bp.get("/logs")
@admin_required
def logs():
    """Paginated views for booking and message logs, with filters."""
    tab = (request.args.get("tab") or "bookings").lower()
    if tab not in {"bookings", "messages"}:
        tab = "bookings"

    # Bookings (pagination)
    bpage     = int(request.args.get("bpage", 1))
    b_perpage = 20
    bq = db.select(Booking).order_by(Booking.start_ts.desc())
    bookings = db.paginate(bq, page=bpage, per_page=b_perpage, error_out=False)

    # Preload small lookup maps for display (user name, room code)
    user_ids = {b.user_id for b in bookings.items}
    room_ids = {b.room_id for b in bookings.items}
    user_names = dict(
        db.session.execute(
            db.select(User.id, User.name).where(User.id.in_(user_ids) if user_ids else db.text("0=1"))
        ).all()
    )
    room_codes = dict(
        db.session.execute(
            db.select(Room.id, Room.code).where(Room.id.in_(room_ids) if room_ids else db.text("0=1"))
        ).all()
    )

    # Messages (pagination + filters)
    mpage      = int(request.args.get("mpage", 1))
    m_perpage  = 50
    q          = (request.args.get("q") or "").strip()
    chan       = (request.args.get("channel") or "").strip().lower()
    direction  = (request.args.get("direction") or "").strip().lower()
    src        = (request.args.get("src") or "").strip()
    dst        = (request.args.get("dst") or "").strip()
    non_tel    = (request.args.get("non_tel") == "1")
    time_min   = (request.args.get("time_min") or "").strip()
    time_max   = (request.args.get("time_max") or "").strip()

    mq = db.select(MessageLog).order_by(MessageLog.ts.desc())
    if q:
        like = f"%{q}%"
        mq = mq.where(or_(
            MessageLog.topic_or_cmd.ilike(like),
            MessageLog.src.ilike(like),
            MessageLog.dst.ilike(like),
        ))
    if chan:
        mq = mq.where(MessageLog.channel.ilike(chan))
    if direction in {"in", "out"}:
        mq = mq.where(MessageLog.direction.ilike(direction))
    if src:
        mq = mq.where(MessageLog.src.ilike(f"%{src}%"))
    if dst:
        mq = mq.where(MessageLog.dst.ilike(f"%{dst}%"))
    if non_tel:
        mq = mq.where(~MessageLog.topic_or_cmd.ilike("%/telemetry"))
    # Optional time range filters (ISO-8601)
    try:
        if time_min:
            mq = mq.where(MessageLog.ts >= datetime.fromisoformat(time_min))
        if time_max:
            dt = datetime.fromisoformat(time_max)
            # If date-only supplied, extend to end-of-day
            if len(time_max) == 10:
                dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
            mq = mq.where(MessageLog.ts <= dt)
    except Exception:
        pass

    msgs = db.paginate(mq, page=mpage, per_page=m_perpage, error_out=False)

    return render_template(
        "admin/logs.html",
        tab=tab,
        bookings=bookings,
        msgs=msgs,
        user_names=user_names,
        room_codes=room_codes,
        q=q, chan=chan, direction=direction, src=src, dst=dst,
        non_tel="1" if non_tel else "",
        time_min=time_min, time_max=time_max,
    )








# -----------------------------------------------------------------------------
# reports + PNG Export...
# -----------------------------------------------------------------------------
def _auto_bucket(days: int) -> str:
    """Choose an aggregation bucket based on period length."""
    if days <= 14:   return "day"
    if days <= 90:   return "week"
    return "month"



# [ENHANCEMENT: Prediction Dashboard] Report export includes usage + status panels.
@admin_bp.post("/reports/export")
@admin_required
def reports_export():
    """Generate usage report images and redirect to /reports for display."""
    try:
        days = int(request.form.get("days", 30))
    except Exception:
        days = 30

    bucket = _auto_bucket(days)

    end   = datetime.utcnow()
    start = end - timedelta(days=days)

    # Build the PNGs and get their filenames (with cache-busting query params)
    abs_path, urls, saved_at = build_usage_report(start, end, bucket=bucket, fmt="png")
    base = urls["root"]; ext = urls["fmt"]

    return redirect(url_for(
        "admin.reports",
        img=f"{base}.{ext}",
        br=f"{base}_br.{ext}",
        heat=f"{base}_heat.{ext}",
        trend=f"{base}_trend.{ext}",
        hod=f"{base}_hod.{ext}",
        pie=f"{base}_pie.{ext}",
        dur=f"{base}_dur.{ext}",
        days=days
    ))




@admin_bp.get("/reports")
@admin_required
def reports():
    """Display usage report composites and aggregate KPIs for a time window."""
    try:
        days = int(request.args.get("days", 30))
    except Exception:
        days = 30

    bucket = _auto_bucket(days)

    end   = datetime.utcnow()
    start = end - timedelta(days=days)

    def _cachebust(name):
        """Return (url, saved_at_str) for a static/report file with cache-buster."""
        if not name:
            return None, None
        path = os.path.join(current_app.root_path, "static", "reports", name)
        if os.path.exists(path):
            mt = int(os.path.getmtime(path))
            return (
                url_for("static", filename=f"reports/{name}") + f"?v={mt}",
                datetime.utcfromtimestamp(mt).strftime("%Y-%m-%d %H:%M UTC"),
            )
        # If missing, produce a version key so the URL is uniqueish
        nowv = int(end.timestamp())
        return (
            url_for("static", filename=f"reports/{name}") + f"?v={nowv}",
            end.strftime("%Y-%m-%d %H:%M UTC"),
        )

    # Image names from query string (produced by /reports/export)
    img_name  = request.args.get("img")
    br_name   = request.args.get("br")
    heat_name = request.args.get("heat")
    trend_name= request.args.get("trend")
    hod_name  = request.args.get("hod")
    pie_name  = request.args.get("pie")
    dur_name  = request.args.get("dur")

    # Final URLs with cache-busting + saved_at labels
    img_url,  img_saved_at = _cachebust(img_name)
    br_url,   _ = _cachebust(br_name)
    heat_url, _ = _cachebust(heat_name)
    trend_url,_ = _cachebust(trend_name)
    hod_url,  _ = _cachebust(hod_name)
    pie_url,  _ = _cachebust(pie_name)
    dur_url,  _ = _cachebust(dur_name)

    # ---------------- KPIs over window ----------------
    overlap = and_(Booking.start_ts < end, Booking.end_ts > start)

    total = db.session.scalar(
        db.select(func.count()).select_from(Booking).where(overlap)
    ) or 0

    used = db.session.scalar(
        db.select(func.count()).select_from(Booking).where(
            overlap, Booking.status == BookingStatus.USED
        )
    ) or 0

    #Completed sessions in the window
    completed = db.session.scalar(
        db.select(func.count()).select_from(Booking).where(
            overlap, Booking.status == BookingStatus.COMPLETED
        )
    ) or 0

    no_show = db.session.scalar(
        db.select(func.count()).select_from(Booking).where(
            overlap, Booking.status == BookingStatus.NO_SHOW
        )
    ) or 0
    cancelled  = db.session.scalar(db.select(func.count()).select_from(Booking).where(overlap, Booking.status == BookingStatus.CANCELLED)) or 0

    # Bookings *starting* in the window and still BOOKED at start time
    booked = db.session.scalar(
        db.select(func.count()).select_from(Booking).where(
            Booking.status == BookingStatus.BOOKED,
            Booking.start_ts >= start,
            Booking.start_ts <= end,
        )
    ) or 0

    # Optional KPI that many dashboards like to show
    used_or_completed = used + completed

    # ---------------- Per room counts (for bar shading) ----------------
    # Include COMPLETED so historical usage “weights” rooms correctly.
    pairs = db.session.execute(
        db.select(Room.code, func.count())
          .join(Booking, Booking.room_id == Room.id)
          .where(
              and_(Booking.start_ts < end, Booking.end_ts > start),
              Booking.status.in_([
                  BookingStatus.BOOKED,
                  BookingStatus.USED,
                  BookingStatus.COMPLETED,
                  BookingStatus.NO_SHOW,
                  BookingStatus.CANCELLED,
              ])
          )
          .group_by(Room.code)
    ).all()
    by_room = {code: cnt for code, cnt in pairs}
    max_val = max(by_room.values(), default=1)

    # Render and disable cache on response
    resp = make_response(render_template(
        "admin/reports.html",
        # headline KPIs
        total=total,
        used=used,
        completed=completed,
        cancelled=cancelled,
        used_or_completed=used_or_completed,
        no_show=no_show,
        booked=booked,

        # per-room shading + images
        by_room=by_room, max_val=max_val,
        img_url=img_url, img_saved_at=img_saved_at or end.strftime("%Y-%m-%d %H:%M UTC"),
        img_by_room=br_url, img_heat=heat_url, img_trend=trend_url,
        img_hod=hod_url, img_pie=pie_url, img_dur=dur_url,

        days=days, bucket=bucket
    ))
    resp.headers["Cache-Control"] = "no-store, max-age=0"
    return resp







# ----------------------------------------------------------------------------- 
# Environment Guard (shared compute + HTML + JSON)
# -----------------------------------------------------------------------------
def _compute_env_guard():
    """Compute environment guard severity per room using threshold + z-score policies."""
    # Thresholds and window settings are tweakable via query params
    t = Thresholds(
        temp_warn       = float(request.args.get("tw", 28.0)),
        temp_fault      = float(request.args.get("tf", 32.0)),
        humid_warn      = float(request.args.get("hw", 75.0)),
        humid_fault     = float(request.args.get("hf", 85.0)),
        press_low_fault = float(request.args.get("pl", 980.0)),
    )
    mins = int(request.args.get("mins", 10))
    since = (datetime.now(LOCAL_TZ) - timedelta(minutes=mins)).replace(tzinfo=None)
    baseline_days = int(request.args.get("base_days", 7))
    base_since = (datetime.now(LOCAL_TZ) - timedelta(days=baseline_days)).replace(tzinfo=None)

    ts_col = EnvReading.ts
    rooms = db.session.execute(
        db.select(Room).order_by(Room.code.asc())
    ).scalars().all()

    # Combine average thresholds and anomaly detection
    policy = CompositePolicy([AvgThresholdStrategy(t), ZScoreStrategy(2.0, 3.0)])
    rows = []

    for room_obj in rooms:
        # Short-term window for current status
        short_q = (EnvReading.query
                   .filter(EnvReading.room_id == room_obj.id, ts_col >= since)
                   .order_by(ts_col.desc()).limit(240).all())
        # Long-term baseline window for z-scores
        base_q = (EnvReading.query
                  .filter(EnvReading.room_id == room_obj.id, ts_col >= base_since)
                  .order_by(ts_col.desc()).limit(5000).all())

        readings = [{"temperature": e.temperature, "humidity": e.humidity, "pressure": e.pressure} for e in short_q]
        baseline = [{"temperature": e.temperature, "humidity": e.humidity, "pressure": e.pressure} for e in base_q]
        ctx = {"baseline": build_baseline(baseline)}

        # Evaluate composite decision
        dec = policy.run(readings, ctx)
        row = {
            "room": room_obj,
            "severity": dec.severity,
            "reason": dec.reason,
            "stats": dec.stats,
            "latest_at": short_q[0].ts if short_q else None,
        }
        rows.append(row)

    # Sort by severity (FAULT first) then by room code
    sev_rank = {"FAULT": 0, "WARN": 1, "OK": 2}
    rows.sort(key=lambda d: (sev_rank.get(d["severity"], 3), d["room"].code))

    return {"rows": rows, "thresholds": t, "window_mins": mins}




# [ENHANCEMENT: Prediction Dashboard] /admin/env-guard -> live classification OK/warn/fault per room.
@admin_bp.get("/env-guard")
@admin_required
def env_guard():
    """Render the environment guard page (HTML view)."""
    data = _compute_env_guard()
    for r in data["rows"]:
        r["latest_iso"] = to_iso_utc(r["latest_at"])
    return render_template(
        "admin/env_guard.html",
        rows=data["rows"],
        thresholds=data["thresholds"],
        window_mins=data["window_mins"],
    )



# [ENHANCEMENT: Prediction Dashboard] JSON feed for refresh on env guard page.
@admin_bp.get("/env-guard/data")
@admin_required
def env_guard_data():
    """JSON endpoint with environment guard rows for frontend polling."""
    data = _compute_env_guard()
    def ser_row(d):
        s = d["stats"]
        latest_iso = to_iso_utc(d["latest_at"])
        return {
            "code": d["room"].code,
            "severity": d["severity"],
            "reason": d["reason"],
            "temp_avg": s.get("temp_avg"),
            "hum_avg":  s.get("hum_avg"),
            "press_avg":s.get("press_avg"),
            "n": s.get("n", 0),
            "latest_at": latest_iso,
        }
    resp = make_response(jsonify({"rows": [ser_row(d) for d in data["rows"]]}))
    resp.headers["Cache-Control"] = "no-store, max-age=0"
    return resp





# -----------------------------------------------------------------------------
# Room telemetry mini-report (HTML + JSON + image)
# [ENHANCEMENT: Prediction Dashboard]
# This per-room telemetry report powers the admin "Env Guard" experience:
# - Computes recent KPIs (avg temp/hum/pressure) for a room
# - Serves HTML + JSON
# - Streams a themed PNG chart (not the general booking usage report)
# -----------------------------------------------------------------------------

def _room_window_stats(room, hours: int):
    """Compute KPIs for the last N hours for a single room.
    [ENHANCEMENT: Prediction Dashboard] Aggregates recent readings for the room-level view.
    """
    since = (datetime.now(LOCAL_TZ) - timedelta(hours=hours)).replace(tzinfo=None)

    q = (EnvReading.query
         .filter(EnvReading.room_id == room.id, EnvReading.ts >= since)
         .order_by(EnvReading.ts.desc()))
    rows = q.all()

    n = len(rows)
    latest_at = rows[0].ts if n else None

    # Basic stats for the admin card
    temps = [r.temperature for r in rows if r.temperature is not None]
    hums  = [r.humidity    for r in rows if r.humidity    is not None]
    press = [r.pressure    for r in rows if r.pressure    is not None]

    def avg(arr):
        return (sum(arr) / len(arr)) if arr else None

    return {
        "n": n,
        "temp_avg":  avg(temps),
        "hum_avg":   avg(hums),
        "press_avg": avg(press),
        "latest_at": latest_at,
        "img_url":   None,
    }


@admin_bp.get("/rooms/<code>/report")
@admin_required
def room_report(code):
    """Render the per-room telemetry report page (with optional chart image).
    [ENHANCEMENT: Prediction Dashboard] HTML entrypoint (room detail view).
    """
    room  = Room.query.filter_by(code=code).first_or_404()
    hours = float(request.args.get("hours", 24))
    view  = request.args.get("view", "all")
    stats = _room_window_stats(room, hours)

    # Cache-busted PNG if we have data
    if stats["n"] > 0:
        stats["img_url"] = url_for(
            "admin.room_report_image",
            code=room.code, hours=hours, view=view, _=int(datetime.utcnow().timestamp())
        )
    else:
        stats["img_url"] = None

    latest = stats["latest_at"]
    latest_iso = to_iso_utc(latest)

    return render_template(
        "admin/room_report.html",
        room=room, hours=hours, view=view, latest_at_iso=latest_iso, **stats
    )


@admin_bp.get("/rooms/<code>/report/data")
@admin_required
def room_report_data(code):
    """JSON data for per-room report (KPIs + optional image link).
    [ENHANCEMENT: Prediction Dashboard] JSON feed for AJAX refresh on the room page.
    """
    room  = Room.query.filter_by(code=code).first_or_404()
    hours = float(request.args.get("hours", 24))
    view  = request.args.get("view", "all")
    stats = _room_window_stats(room, hours)

    latest = stats["latest_at"]
    stats["latest_at"] = (
        latest.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
        if latest else None
    )

    if stats["n"] > 0 and request.args.get("regen"):
        stats["img_url"] = url_for(
            "admin.room_report_image",
            code=room.code, hours=hours, view=view,
            _=int(datetime.utcnow().timestamp())
        )
    else:
        stats["img_url"] = None
    return jsonify(stats)


@admin_bp.get("/rooms/<code>/report/image")
@admin_required
def room_report_image(code):
    """Generate and stream a PNG line chart for a room's recent telemetry.
    [ENHANCEMENT: Prediction Dashboard] Per-room chart (distinct from the *booking* usage report).
    """
    room  = Room.query.filter_by(code=code).first_or_404()
    hours = float(request.args.get("hours", 24))
    view  = request.args.get("view", "all").lower()

    # Query the recent telemetry window
    since = datetime.utcnow() - timedelta(hours=hours)
    rows = (EnvReading.query
            .filter(EnvReading.room_id == room.id, EnvReading.ts >= since)
            .order_by(EnvReading.ts.asc())
            .all())
    if not rows:
        abort(404)

    # Dark theme for consistency with admin UI
    BG="#0b0f17"; FG="#e8eef6"; GRID="#253043"; BORDER="#263041"
    C_TEMP="#e11d2e"; C_HUM="#22d3ee"; C_PRES="#a78bfa"
    BAND_WARN="#f59e0b33"; BAND_FAULT="#ef444433"

    ts   = [r.ts for r in rows]
    temp = [r.temperature for r in rows]
    hum  = [r.humidity    for r in rows]
    pres = [r.pressure    for r in rows]

    # Admin-tunable thresholds (via query params)
    t = Thresholds(
        temp_warn       = float(request.args.get("tw", 28.0)),
        temp_fault      = float(request.args.get("tf", 32.0)),
        humid_warn      = float(request.args.get("hw", 75.0)),
        humid_fault     = float(request.args.get("hf", 85.0)),
        press_low_fault = float(request.args.get("pl", 980.0)),
    )

    # Base figure setup
    fig, ax1 = plt.subplots(figsize=(12, 4.6), dpi=140)
    fig.patch.set_facecolor(BG)
    ax1.set_facecolor(BG)
    for sp in ax1.spines.values(): sp.set_color(BORDER)
    ax1.grid(True, linestyle="--", linewidth=0.7, alpha=0.25, color=GRID)
    ax1.tick_params(axis="both", colors=FG)
    ax1.set_xlabel("Time (local)", color=FG)

    def bands_for(ax, metric):
        """Draw warning/fault background bands from thresholds."""
        if metric == "temp":
            ax.axhspan(t.temp_warn,  t.temp_fault, facecolor=BAND_WARN,  edgecolor="none")
            ax.axhspan(
                t.temp_fault,
                max((x for x in temp if x is not None), default=t.temp_fault + 5) + 5,
                facecolor=BAND_FAULT, edgecolor="none"
            )
        elif metric == "hum":
            ax.axhspan(t.humid_warn,  t.humid_fault, facecolor=BAND_WARN,  edgecolor="none")
            ax.axhspan(t.humid_fault, 100,           facecolor=BAND_FAULT, edgecolor="none")
        elif metric == "press":
            ax.axhspan(0, t.press_low_fault, facecolor=BAND_FAULT, edgecolor="none")

    # Plot according to selected view
    if view == "temp":
        ax1.set_ylabel("Temp (°C)", color=FG)
        bands_for(ax1, "temp")
        ax1.plot(ts, temp, color=C_TEMP, linewidth=1.8, label="Temp (°C)")
        ax1.legend(loc="upper left", frameon=True).get_frame().set_edgecolor(BORDER)

    elif view == "hum":
        ax1.set_ylabel("Humidity (%)", color=FG)
        bands_for(ax1, "hum")
        ax1.plot(ts, hum, color=C_HUM, linewidth=1.8, label="Humidity (%)")
        ax1.legend(loc="upper left", frameon=True).get_frame().set_edgecolor(BORDER)

    elif view == "press":
        ax1.set_ylabel("Pressure (hPa)", color=FG)
        bands_for(ax1, "press")
        ax1.plot(ts, pres, color=C_PRES, linewidth=1.8, label="Pressure (hPa)")
        ax1.legend(loc="upper left", frameon=True).get_frame().set_edgecolor(BORDER)

    else:  # "all"
        ax1.set_ylabel("Temp (°C) + Pressure (hPa)", color=FG)
        bands_for(ax1, "temp")
        ax1.plot(ts, temp, color=C_TEMP, linewidth=1.8, label="Temp (°C)")
        ax1.plot(ts, pres, color=C_PRES, linewidth=1.4, linestyle=":", label="Pressure (hPa)")

        # Secondary Y-axis for humidity
        ax2 = ax1.twinx()
        for sp in ax2.spines.values(): sp.set_color(BORDER)
        ax2.tick_params(axis="y", colors=FG)
        ax2.set_ylabel("Humidity (%)", color=FG)
        bands_for(ax2, "hum")
        ax2.plot(ts, hum, color=C_HUM, linewidth=1.6, linestyle="--", label="Humidity (%)")

        # Merge legends
        h1, l1 = ax1.get_legend_handles_labels()
        h2, l2 = ax2.get_legend_handles_labels()
        leg = ax1.legend(h1 + h2, l1 + l2, loc="upper left", frameon=True)
        leg.get_frame().set_edgecolor(BORDER)

    ax1.set_title(
        f"Room {room.code} • {view.upper()} • Last {hours:g}h",
        color=FG, pad=10, fontsize=12, fontweight="bold"
    )
    fig.tight_layout()

    # Stream PNG to client (no disk write)
    buf = BytesIO()
    fig.savefig(buf, format="png", dpi=140, facecolor=fig.get_facecolor(), bbox_inches="tight")
    plt.close(fig); buf.seek(0)
    return send_file(
        buf, mimetype="image/png",
        download_name=f"{room.code.lower()}_{view}_{hours}h.png",
        max_age=0
    )
