"""CLI helpers for database maintenance and seeding demo data.

Commands registered:
  - reset-db : Drop all tables and recreate them (DANGER in prod!)
  - seed     : Populate minimal users, rooms, and bookings for testing

Utilities:
  - _ensure_user(...)    : idempotently create a user if missing
  - _ensure_room(...)    : idempotently create a room if missing
  - _ensure_booking(...) : idempotently create a booking if missing
"""

import click, secrets 
from datetime import datetime, timedelta
from werkzeug.security import generate_password_hash
from flask.cli import with_appcontext

from .extensions import db
from .models import (
    User, Room, Booking, AccessToken, RoomStateLog,
    EnvReading, Announcement, MessageLog,
    Role, RoomStatus, BookingStatus
)


@click.command("reset-db")
@with_appcontext
def reset_db():
    """Drop *all* tables and recreate them. Use in dev only."""
    db.drop_all()
    db.create_all()
    click.echo("Database reset.")




def _ensure_user(email, pw, name, role=Role.STUDENT, uni_id=None):
    """Create a user if it doesn't exist; return the (existing/new) instance."""
    u = User.query.filter_by(email=email).first()
    if u:
        return u
    u = User(
        email=email,
        pw_hash=generate_password_hash(pw),
        name=name,
        role=role,
        uni_id=uni_id,
    )
    db.session.add(u)
    db.session.flush()  # assign id without committing the whole transaction
    return u




def _ensure_room(code, name, capacity=1, status=RoomStatus.AVAILABLE):
    """Create a room if it doesn't exist; return the (existing/new) instance."""
    r = Room.query.filter_by(code=code).first()
    if r:
        return r
    r = Room(code=code, name=name, capacity=capacity, status=status)
    db.session.add(r)
    db.session.flush()
    return r




def _ensure_booking(user_id, room_id, start_ts, end_ts, status=BookingStatus.BOOKED):
    """Create a booking for (room_id, start_ts) if missing; return booking."""
    b = Booking.query.filter_by(room_id=room_id, start_ts=start_ts).first()
    if b:
        return b
    b = Booking(
        user_id=user_id,
        room_id=room_id,
        start_ts=start_ts,
        end_ts=end_ts,
        status=status,
    )
    db.session.add(b)
    db.session.flush()
    return b




@click.command("seed")
@with_appcontext
def seed():
    """Seed a small demo dataset of users, rooms, and bookings."""
    # Avoid duplicating data if the database is already populated enough.
    if User.query.count() and Room.query.count():
        click.echo("Seed skipped: data exists.")
        return

    # --- Users (roles: ADMIN, STAFF, STUDENT) ---
    admin = _ensure_user(
        "admin@rmit.edu.au", "admin123", "System Admin",
        role=Role.ADMIN, uni_id="A000"
    )
    s1 = _ensure_user(
        "sara@rmit.edu.au", "pass123", "Sara Student",
        role=Role.STUDENT, uni_id="U101"
    )
    s2 = _ensure_user(
        "tom@rmit.edu.au", "pass123", "Tom Learner",
        role=Role.STUDENT, uni_id="U102"
    )
    st1 = _ensure_user(
        "tina@rmit.edu.au", "pass123", "Tina Teacher",
        role=Role.STAFF, uni_id="T201"
    )

    # --- Rooms (mix of AVAILABLE/IN_USE/MAINTENANCE/FAULT) ---
    rooms_to_seed = [
        ("A101", "Room A101",   30,  RoomStatus.AVAILABLE),
        ("A102", "Room A102",   20,  RoomStatus.MAINTENANCE),
        ("A103", "Room A103",   12,  RoomStatus.AVAILABLE),
        ("A104", "Room A104",    8,  RoomStatus.IN_USE),
        ("A105", "Room A105",   24,  RoomStatus.AVAILABLE),
        ("B201", "Room B201",   18,  RoomStatus.AVAILABLE),
        ("B202", "Room B202",   10,  RoomStatus.FAULT),
        ("B203", "Room B203",   36,  RoomStatus.AVAILABLE),
        ("C301", "Room C301",   50,  RoomStatus.IN_USE),
        ("C302", "Room C302",   16,  RoomStatus.AVAILABLE),
        ("C303", "Room C303",   14,  RoomStatus.MAINTENANCE),
        ("D401", "Lab D401",    28,  RoomStatus.AVAILABLE),
        ("D402", "Lab D402",    28,  RoomStatus.AVAILABLE),
        ("E501", "Theatre E501",120,  RoomStatus.AVAILABLE),
    ]

    room_map = {}
    for code, name, cap, status in rooms_to_seed:
        # Store in a map for convenient lookup when creating bookings.
        room_map[code] = _ensure_room(code, name, capacity=cap, status=status)

    # Convenience aliases for bookings below
    rA = room_map["A101"]
    rB = room_map["A102"]  # currently not used; left for future examples

    # --- Bookings: past USED/NO_SHOW and upcoming BOOKED windows ---
    now = datetime.utcnow()

    # Past booking that was used
    _ensure_booking(
        s1.id, rA.id,
        now - timedelta(hours=5),
        now - timedelta(hours=4),
        BookingStatus.USED
    )

    # Past booking that became a no-show
    _ensure_booking(
        s2.id, rA.id,
        now - timedelta(hours=3),
        now - timedelta(hours=2),
        BookingStatus.NO_SHOW
    )

    # Upcoming booking (rounded to neat hour marks)
    _ensure_booking(
        st1.id, rA.id,
        (now + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0),
        (now + timedelta(minutes=90)).replace(minute=0, second=0, microsecond=0),
        BookingStatus.BOOKED
    )

    # Another upcoming booking in a different room
    rC = room_map["C302"]
    _ensure_booking(
        s1.id, rC.id,
        (now + timedelta(hours=2)).replace(minute=0, second=0, microsecond=0),
        (now + timedelta(hours=3)).replace(minute=0, second=0, microsecond=0),
        BookingStatus.BOOKED
    )

    # --- Announcement example ---
    db.session.add(Announcement(
        title="Fire Drill at 3 PM",
        body="Evacuation practice. Follow instructions."
    ))

    # Persist all staged objects
    db.session.commit()
    click.echo("Seed complete.")




def register_cli(app):
    """Attach the CLI commands to the Flask app instance."""
    app.cli.add_command(reset_db)
    app.cli.add_command(seed)
