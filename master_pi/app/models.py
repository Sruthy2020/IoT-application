"""SQLAlchemy models and core enums for the Master Pi system.

Defines users, rooms, bookings, access tokens, environment readings,
announcements, message audit log, and room state transitions.
"""

from enum import Enum
from sqlalchemy import UniqueConstraint 
from .extensions import db


# ------------------------------- Enums ---------------------------------------

class Role(Enum):
    """Application roles for access control."""
    ADMIN   = "ADMIN"
    STAFF   = "STAFF"
    STUDENT = "STUDENT"

# [PATTERN: STATE] Explicit room lifecycle states drive transitions and UI behavior.
class RoomStatus(Enum):
    """Operational state of a room."""
    AVAILABLE    = "AVAILABLE"
    MAINTENANCE  = "MAINTENANCE"
    IN_USE       = "IN_USE"
    FAULT        = "FAULT"


class BookingStatus(Enum):
    BOOKED   = "BOOKED"
    USED     = "USED"
    NO_SHOW  = "NO_SHOW"
    CANCELLED= "CANCELLED"
    COMPLETED = "COMPLETED"

class User(db.Model):
    """Users of the system (admins, staff, students)."""
    __tablename__ = "users"

    id        = db.Column(db.Integer, primary_key=True)
    email     = db.Column(db.String(255), unique=True, nullable=False, index=True)
    pw_hash   = db.Column(db.String(255), nullable=False)   # Password hash (Werkzeug)
    name      = db.Column(db.String(120), nullable=False)
    uni_id    = db.Column(db.String(64), unique=True, nullable=False)
    role      = db.Column(db.Enum(Role), nullable=False, default=Role.STUDENT)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())




class Room(db.Model):
    """A physical room that can be booked."""
    __tablename__ = "rooms"

    id       = db.Column(db.Integer, primary_key=True)
    code     = db.Column(db.String(32), unique=True, nullable=False, index=True)  # e.g., "A101"
    name     = db.Column(db.String(120), nullable=False)
    capacity = db.Column(db.Integer, nullable=False, default=1)
    status   = db.Column(db.Enum(RoomStatus, name="room_status_enum"),
                         nullable=False, default=RoomStatus.AVAILABLE)




class Booking(db.Model):
    """A booking connecting a user to a room for a time window."""
    __tablename__ = "bookings"

    id       = db.Column(db.Integer, primary_key=True)
    user_id  = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    room_id  = db.Column(db.Integer, db.ForeignKey("rooms.id"), nullable=False, index=True)
    start_ts = db.Column(db.DateTime, nullable=False, index=True)
    end_ts   = db.Column(db.DateTime, nullable=False)
    status   = db.Column(db.Enum(BookingStatus, name="booking_status_enum"),
                         nullable=False, default=BookingStatus.BOOKED)

    # Relationship to convenience-load the room for this booking
    room = db.relationship("Room", backref="bookings")




class AccessToken(db.Model):
    """One-time token allowing a user to authenticate entry for a booking."""
    __tablename__ = "access_tokens"

    id         = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(db.Integer, db.ForeignKey("bookings.id"), nullable=False, index=True)
    token      = db.Column(db.String(64), unique=True, nullable=False, index=True)  # e.g., hex(16 bytes)
    used       = db.Column(db.Boolean, nullable=False, default=False)
    issued_ts  = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    used_ts    = db.Column(db.DateTime)



# [PATTERN: STATE] Persisted transitions (old_state -> new_state) for audit and replay.
class RoomStateLog(db.Model):
    """Audit trail of (old_state -> new_state) transitions for each room."""
    __tablename__ = "room_state_logs"

    id        = db.Column(db.Integer, primary_key=True)
    room_id   = db.Column(db.Integer, db.ForeignKey("rooms.id"), nullable=False, index=True)
    old_state = db.Column(db.Enum(RoomStatus, name="room_status_enum"), nullable=False)
    new_state = db.Column(db.Enum(RoomStatus, name="room_status_enum"), nullable=False)
    by_user_id = db.Column(db.Integer, db.ForeignKey("users.id"), index=True)  # its optional: who changed it
    ts        = db.Column(db.DateTime, nullable=False, server_default=db.func.now())




class EnvReading(db.Model):
    """Environmental telemetry captured for rooms (temperature, humidity, pressure)."""
    __tablename__ = "env_readings"

    id          = db.Column(db.Integer, primary_key=True)
    room_id     = db.Column(db.Integer, db.ForeignKey("rooms.id"), nullable=False, index=True)
    ts          = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    temperature = db.Column(db.Float)
    humidity    = db.Column(db.Float)
    pressure    = db.Column(db.Float)

    # helpful composite index for time-series queries
    __table_args__ = (db.Index("ix_env_room_ts", "room_id", "ts"),)




class Announcement(db.Model):
    """Announcements to be shown to an audience (ALL/STAFF/STUDENT)."""
    __tablename__ = "announcements"

    id       = db.Column(db.Integer, primary_key=True)
    title    = db.Column(db.String(200), nullable=False)
    body     = db.Column(db.Text, nullable=False)
    audience = db.Column(db.String(32), nullable=False, default="ALL")
    ts       = db.Column(db.DateTime, nullable=False, server_default=db.func.now())




class MessageLog(db.Model):
    """General-purpose audit log of inbound/outbound messages (MQTT/socket/etc.)."""
    __tablename__ = "messages_log"

    id           = db.Column(db.Integer, primary_key=True)
    direction    = db.Column(db.String(8), nullable=False)     # "in" | "out"
    channel      = db.Column(db.String(12), nullable=False)    # e.g., "mqtt", "socket"
    topic_or_cmd = db.Column(db.String(200), nullable=False)   # MQTT topic or command name
    payload_json = db.Column(db.JSON)                          # raw payload (if JSON-serializable)
    ts           = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    src          = db.Column(db.String(64))                    # source system identifier
    dst          = db.Column(db.String(64))                    # destination system identifier
