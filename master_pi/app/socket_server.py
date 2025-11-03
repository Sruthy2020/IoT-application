"""
Simple TCP socket server for the Master Pi.

This service accepts a single JSON request per connection, routes the request by
`type`, performs DB work, and replies with a single JSON response. It also
audits requests into MessageLog and coordinates with the MQTT bridge (app.mqtt_master)
to notify rooms about status/booking changes.

Security notes (lab scope):
- No authentication on the TCP socket itself; callers are expected to be trusted
  components on the same network.
- Inputs are validated per endpoint (e.g., timestamp parse, enum checks).
"""

import socket
import threading
import json
import re
import secrets
from datetime import datetime
from urllib import response

from app.extensions import db
from app.models import (
    User, Role, Room, EnvReading, RoomStatus, RoomStateLog, MessageLog,
    Booking, AccessToken, BookingStatus
)
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy.orm import joinedload

# Server bind address/port (keep in sync with socket_client)
HOST = "0.0.0.0"
PORT = 6002

# Only allow @rmit.edu.au identities
_RMIT_ADMIN_RE = re.compile(r"@rmit\.edu\.au\Z", re.IGNORECASE)




def enforce_rmit_student(email: str):
    """
    Policy gate: only allow '@rmit.edu.au' accounts; assign STUDENT role.

    Returns:
        (ok: bool, role: Role|None, error: str|None)
    """
    if _RMIT_ADMIN_RE.search(email or ""):
        return True, Role.STUDENT, None
    return False, None, "Only @rmit.edu.au addresses are allowed."






def _log_socket_message(topic_or_cmd: str, payload: dict):
    """
    Persist a copy of the inbound socket message for audit/traceability.

    We DO NOT commit here; callers should commit or rollback within their flow.
    """
    db.session.add(MessageLog(
        direction="in",
        channel="socket",
        topic_or_cmd=topic_or_cmd,
        payload_json=payload,
        src="room_pi",
        dst="master_pi",
    ))






def handle_client(conn, addr, app):
    """
    Handle one TCP connection (single request/response).

    Flow:
      1) Receive up to 4096 bytes (assumes small requests; see note below).
      2) Parse JSON to a dict (fallback to empty dict).
      3) Route on 'type'.
      4) Send a single JSON response.
    NOTE: If messages may exceed 4KiB, add a length-prefix protocol.
    """
    with app.app_context():
        print(f"[Socket] Connected by {addr}")
        try:
            with conn:
                # ---- Read one frame -------------------------------------------------
                data_bytes = conn.recv(4096)
                if not data_bytes:
                    return

                # Best-effort decoding (never explode on bad JSON)
                try:
                    payload = json.loads(data_bytes.decode())
                except Exception:
                    payload = {}
                print(f"[Master] Received: {payload}")

                msg_type = (payload.get("type") or "").strip()
                response = {"ok": False, "error": "Unknown request type"}







                # ====================================================================
                # ========== REGISTER =================================================
                # ====================================================================
                if msg_type == "register":
                    # Support two possible input shapes: registration_payload or payload
                    data = (
                        payload.get("registration_payload")
                        or payload.get("payload")
                        or {}
                    )
                    email  = (data.get("email") or "").strip()
                    pw     = (data.get("password") or "")
                    name   = (data.get("name") or "").strip()
                    uni_id = (data.get("uni_id") or "").strip()

                    # Validate required fields first
                    missing = [k for k, v in {"email": email, "password": pw, "name": name}.items() if not v]
                    if missing:
                        response = {"ok": False, "error": f"Missing fields: {', '.join(missing)}"}
                    else:
                        # Policy: only @rmit.edu.au and new to system
                        ok, role, err = enforce_rmit_student(email)
                        if not ok:
                            response = {"ok": False, "error": err}
                        elif User.query.filter_by(email=email).first():
                            response = {"ok": False, "error": "Email already exists"}
                        elif uni_id and User.query.filter_by(uni_id=uni_id).first():
                            response = {"ok": False, "error": "University ID already exists"}
                        else:
                            # Create user with hashed password
                            user = User(
                                email=email,
                                pw_hash=generate_password_hash(pw),
                                name=name,
                                uni_id=uni_id,
                                role=role
                            )
                            db.session.add(user)
                            _log_socket_message("register", payload)
                            db.session.commit()
                            response = {"ok": True, "message": f"User registered as {role.value}"}








                # ====================================================================
                # ========== LOGIN ====================================================
                # ====================================================================
                elif msg_type == "login":
                    data  = payload.get("payload") or {}
                    email = (data.get("email") or "").strip()
                    pw    = data.get("password") or ""
                    user  = User.query.filter_by(email=email).first()

                    # Optional admin-gate: role=ADMIN must be admin in DB
                    admin = True if (data.get("role") or "").upper() == "ADMIN" else False

                    if not user:
                        response = {"ok": False, "error": "User not found"}
                    elif not check_password_hash(user.pw_hash, pw):
                        response = {"ok": False, "error": "Incorrect password"}
                    elif admin and user.role is not Role.ADMIN:
                        response = {"ok": False, "error": "Access denied: insufficient permissions"}
                    # Also block non-admin trying to log in as admin UI
                    elif not admin and user.role is Role.ADMIN:
                        response = {"ok": False, "error": "Access denied: insufficient permissions"}
                    else:
                        # Domain policy still enforced on login
                        ok, _, err = enforce_rmit_student(email)
                        if not ok:
                            response = {"ok": False, "error": err}
                        else:
                            _log_socket_message("login", payload)
                            db.session.commit()
                            response = {
                                "ok": True,
                                "message": "Login successful",
                                "data": {
                                    "id": user.id,
                                    "name": user.name,
                                    "email": user.email,
                                    "role": user.role.value,
                                }
                            }







                # ====================================================================
                # ========== BOOKING ==================================================
                # ====================================================================
                elif msg_type == "booking":
                    try:
                        data = payload.get("payload") or {}
                        user_id = data.get("user_id")
                        room_id = data.get("room_id")
                        start_ts = data.get("start_ts")
                        end_ts = data.get("end_ts")

                        # Validate required fields exist
                        if not all([user_id, room_id, start_ts, end_ts]):
                            response = {"ok": False, "error": "Missing booking fields"}
                        else:
                            # Parse ISO timestamps; raise clear error if bad format
                            try:
                                start_dt = datetime.fromisoformat(start_ts)
                                end_dt = datetime.fromisoformat(end_ts)
                            except ValueError:
                                response = {"ok": False, "error": "Invalid timestamp format"}
                            else:
                                if end_dt <= start_dt:
                                    response = {"ok": False, "error": "End time must be after start time"}
                                else:
                                    # Ensure user and room exist
                                    user = User.query.get(user_id)
                                    room = Room.query.get(room_id)
                                    if not user:
                                        response = {"ok": False, "error": "User not found"}
                                    elif not room:
                                        response = {"ok": False, "error": "Room not found"}
                                    else:
                                        # Reject overlapping bookings on the same room (BOOKED only)
                                        conflict = Booking.query.filter(
                                            Booking.room_id == room_id,
                                            Booking.status == BookingStatus.BOOKED,
                                            Booking.start_ts < end_dt,
                                            Booking.end_ts > start_dt
                                        ).first()
                                        if conflict:
                                            response = {"ok": False, "error": "Room already booked for this timeslot"}
                                        else:
                                            # Create booking + access token (single-use)
                                            booking = Booking(
                                                user_id=user_id,
                                                room_id=room_id,
                                                start_ts=start_dt,
                                                end_ts=end_dt
                                            )
                                            db.session.add(booking)
                                            db.session.flush()  # get booking.id

                                            token = AccessToken(
                                                booking_id=booking.id,
                                                token=secrets.token_hex(16)  # 32 hex chars
                                            )
                                            db.session.add(token)

                                            _log_socket_message("booking", payload)
                                            db.session.commit()

                                            # Notify the room about next booking (best effort)
                                            try:
                                                room = Room.query.get(booking.room_id)
                                                if room:
                                                    app.mqtt_master.publish_next_booking(room.code)
                                            except Exception:
                                                pass

                                            response = {
                                                "ok": True,
                                                "message": "Booking successful",
                                                "data": {
                                                    "booking_id": booking.id,
                                                    "room_id": booking.room_id,
                                                    "start_ts": booking.start_ts.isoformat(),
                                                    "end_ts": booking.end_ts.isoformat(),
                                                    "token": token.token
                                                }
                                            }
                    except Exception as e:
                        # Keep the server alive if something unexpected happens
                        print(f"[SocketServer][ERROR booking] {type(e).__name__}: {e}")
                        response = {"ok": False, "error": str(e)}





                # ====================================================================
                # ========== SEARCH ROOMS ============================================
                # ====================================================================
                elif msg_type == "search_rooms":
                    data = payload.get("payload") or {}
                    start_ts = data.get("start_ts")
                    end_ts = data.get("end_ts")

                    # Validate inputs first
                    if not all([start_ts, end_ts]):
                        response = {"ok": False, "error": "Missing start_ts or end_ts"}
                    else:
                        try:
                            start_dt = datetime.fromisoformat(start_ts)
                            end_dt = datetime.fromisoformat(end_ts)
                        except ValueError:
                            response = {"ok": False, "error": "Invalid timestamp format"}
                        else:
                            if end_dt <= start_dt:
                                response = {"ok": False, "error": "End time must be after start time"}
                            else:
                                rooms = Room.query.all()
                                room_list = []
                                now = datetime.utcnow()

                                for room in rooms:
                                    # Overlap: any BOOKED/USED booking that intersects the requested window
                                    conflict = Booking.query.filter(
                                        Booking.room_id == room.id,
                                        (Booking.status == BookingStatus.BOOKED) | (Booking.status == BookingStatus.USED),
                                        Booking.start_ts < end_dt,
                                        Booking.end_ts > start_dt
                                    ).first()

                                    # Guard against attribute issues (e.g., raw str vs Enum)
                                    try:
                                        room_status = room.status
                                    except Exception:
                                        room_status = getattr(room, "status", None)

                                    # Hard blocks: FAULT/MAINTENANCE are never bookable
                                    if room_status in (RoomStatus.MAINTENANCE, RoomStatus.FAULT):
                                        is_bookable = False
                                    else:
                                        # If any overlap exists → not available
                                        if conflict:
                                            is_bookable = False
                                        else:
                                            # If currently IN_USE, ensure the active booking ends before requested start
                                            if room_status == RoomStatus.IN_USE:
                                                active_now = Booking.query.filter(
                                                    Booking.room_id == room.id,
                                                    (Booking.status == BookingStatus.BOOKED) | (Booking.status == BookingStatus.USED),
                                                    Booking.start_ts <= now,
                                                    Booking.end_ts > now
                                                ).first()
                                                is_bookable = not (active_now and active_now.end_ts > start_dt)
                                            else:
                                                is_bookable = True

                                    room_list.append({
                                        "room_id": room.id,
                                        "code": room.code,
                                        "name": room.name,
                                        "capacity": room.capacity,
                                        "status": room.status.value if hasattr(room.status, "value") else str(room.status),
                                        "available": bool(is_bookable)
                                    })

                                _log_socket_message("search_rooms", payload)
                                db.session.commit()
                                response = {"ok": True, "data": room_list}







                # ====================================================================
                # ========== GET USER BOOKINGS =======================================
                # ====================================================================
                elif msg_type == "get_user_bookings":
                    data = payload.get("payload") or {}
                    user_id = data.get("user_id")
                    if not user_id:
                        response = {"ok": False, "error": "Missing user_id"}
                    else:
                        # Preload Room to avoid N+1 queries
                        bookings = Booking.query.options(joinedload(Booking.room)).filter_by(user_id=user_id).all()
                        booking_list = []
                        for b in bookings:
                            booking_list.append({
                                "booking_id": b.id,
                                "room_id": b.room.id,
                                "room_code": b.room.code,
                                "start_ts": b.start_ts.isoformat(),
                                "end_ts": b.end_ts.isoformat(),
                                "status": b.status.value
                            })
                        _log_socket_message("get_user_bookings", payload)
                        db.session.commit()
                        response = {"ok": True, "data": booking_list}





                # ====================================================================
                # ========== CANCEL BOOKING ==========================================
                # ====================================================================
                elif msg_type == "cancel_booking":
                    data = payload.get("payload") or {}
                    user_id = data.get("user_id")
                    booking_id = data.get("booking_id")

                    # Only the booking owner can cancel; only BOOKED status is cancelable
                    if not all([user_id, booking_id]):
                        response = {"ok": False, "error": "Missing fields"}
                    else:
                        booking = Booking.query.filter_by(id=booking_id, user_id=user_id).first()
                        if not booking:
                            response = {"ok": False, "error": "Booking not found"}
                        elif booking.status != BookingStatus.BOOKED:
                            response = {"ok": False, "error": "Only BOOKED bookings can be cancelled"}
                        else:
                            booking.status = BookingStatus.CANCELLED
                            db.session.add(booking)
                            # Remove any access tokens for this booking
                            AccessToken.query.filter_by(booking_id=booking.id).delete(synchronize_session=False)

                            _log_socket_message("cancel_booking", payload)
                            db.session.commit()
                            response = {"ok": True, "message": "Booking cancelled and access token(s) deleted"}








                # ====================================================================
                # ========== ROOM AUTH ===============================================
                # ====================================================================
                elif msg_type == "room_auth":
                    data = payload.get("payload") or {}
                    booking_id = data.get("booking_id")
                    token_str = data.get("token")
                    room_id = data.get("room_id")

                    # Validate presence of all required fields
                    if not all([booking_id, token_str, room_id]):
                        response = {"ok": False, "error": "Missing fields"}
                    else:
                        # Find token; must exist and not be used
                        token = AccessToken.query.filter_by(booking_id=booking_id, token=token_str).first()
                        if not token:
                            response = {"ok": False, "error": "Invalid booking ID or token"}
                        elif token.used:
                            response = {"ok": False, "error": "Token has already been used"}
                        else:
                            # Validate booking time window
                            booking = Booking.query.filter_by(id=booking_id).first()
                            if not booking:
                                response = {"ok": False, "error": "Booking not found"}
                            else:
                                now = datetime.now()
                                if now < booking.start_ts:
                                    response = {"ok": False, "error": "Too early: your booking has not started yet"}
                                elif now > booking.end_ts:
                                    response = {"ok": False, "error": "Booking has already ended"}
                                else:
                                    # Mark token used and transition booking/room to IN_USE
                                    token.used = True
                                    token.used_ts = now
                                    db.session.add(token)

                                    room = Room.query.filter_by(id=room_id).first()
                                    if room:
                                        # In some schemas Room.status is an Enum; in others it’s a str.
                                        # Here we set the Enum value explicitly for consistency.
                                        room.status = RoomStatus.IN_USE.value
                                        db.session.add(room)

                                    booking.status = BookingStatus.USED
                                    db.session.add(booking)

                                    # Commit DB changes first, then publish MQTT )
                                    try:
                                        db.session.commit()
                                    except Exception as e:
                                        db.session.rollback()
                                        response = {"ok": False, "error": str(e)}
                                    else:
                                        _log_socket_message("room_auth", payload)
                                        try:
                                            app.mqtt_master.publish_set_status(room.code, "IN_USE")
                                            app.mqtt_master.publish_next_booking(room.code)
                                        except Exception:
                                            pass
                                        response = {"ok": True, "message": "Access granted", "room_id": room.id}






                # ====================================================================
                # ========== RETURN ROOM =============================================
                # ====================================================================
                elif msg_type == "return_room":
                    # Mark the room as AVAILABLE again and notify via MQTT.
                    data = payload.get("payload") or {}
                    user_id = data.get("user_id")
                    booking_id = data.get("booking_id")
                    if not all([user_id, booking_id]):
                        response = {"ok": False, "error": "Missing fields"}
                    else:
                        booking = Booking.query.filter_by(id=booking_id, user_id=user_id).first()
                        if not booking:
                            response = {"ok": False, "error": "Booking not found"}
                        else:
                            room = Room.query.filter_by(id=booking.room_id).first()
                            if not room:
                                response = {"ok": False, "error": "Room not found"}
                            else:
                                room.status = RoomStatus.AVAILABLE.value
                                db.session.add(room)
                                _log_socket_message("return_room", payload)
                                db.session.commit()
                                try:
                                    app.mqtt_master.publish_set_status(room.code, "AVAILABLE")
                                    app.mqtt_master.publish_next_booking(room.code)
                                except Exception:
                                    pass
                                response = {"ok": True, "message": "Room returned successfully."}






                # ====================================================================
                # ========== TELEMETRY (proxy to MQTT + DB) ==========================
                # ====================================================================
                elif msg_type == "telemetry":
                    # Allows trusted clients to push environment readings over TCP.
                    code = (payload.get("room_code") or "").strip()
                    env  = payload.get("env") or {}
                    room = Room.query.filter_by(code=code).first()
                    if not room:
                        response = {"ok": False, "error": f"unknown room {code}"}
                    else:
                        db.session.add(EnvReading(
                            room_id=room.id,
                            temperature=env.get("temperature"),
                            humidity=env.get("humidity"),
                            pressure=env.get("pressure"),
                        ))
                        _log_socket_message("telemetry", payload)
                        db.session.commit()

                        # Mirror to MQTT telemetry topic
                        try:
                            app.mqtt_master.client.publish(
                                f"university/rooms/{code}/telemetry",
                                json.dumps({"room_code": code, "env": env}),
                                qos=0, retain=False
                            )
                        except Exception:
                            pass

                        response = {"ok": True}





                # ====================================================================
                # ========== TOKEN LOOKUP =============================================
                # ====================================================================
                elif msg_type == "get_booking_token":
                    data = payload.get("payload") or {}
                    booking_id = data.get("booking_id")
                    if not booking_id:
                        response = {"ok": False, "error": "missing booking_id"}
                    else:
                        token = AccessToken.query.filter_by(booking_id=booking_id).first()
                        if not token:
                            response = {"ok": False, "error": "token not found"}
                        else:
                            _log_socket_message("get_booking_token", payload)
                            db.session.commit()
                            response = {"ok": True, "data": {"token": token.token}}





                # ====================================================================
                # ========== ADMIN: LIST ROOMS =======================================
                # ====================================================================
                elif msg_type == "get_rooms":
                    # Only ADMIN/STAFF can call this endpoint
                    data = payload.get("payload") or {}
                    user_id = data.get("user_id")
                    if not user_id:
                        response = {"ok": False, "error": "missing user_id"}
                    else:
                        user = User.query.filter_by(id=user_id).first()
                        if not user:
                            response = {"ok": False, "error": "user not found"}
                        elif user.role not in [Role.ADMIN, Role.STAFF]:
                            response = {"ok": False, "error": "insufficient permissions"}
                        else:
                            rooms = Room.query.all()
                            room_list = []
                            for room in rooms:
                                room_list.append({
                                    "room_id": room.id,
                                    "code": room.code,
                                    "name": room.name,
                                    "capacity": room.capacity,
                                    "status": room.status.value,
                                })
                            _log_socket_message("get_rooms", payload)
                            db.session.commit()
                            response = {"ok": True, "data": room_list}





                # ====================================================================
                # ========== ADMIN: DIRECT STATUS UPDATE =============================
                # ====================================================================
                elif msg_type == "status_update":
                    # Directly update room.status and broadcast on MQTT /status.
                    code   = (payload.get("room_code") or "").strip()
                    status = (payload.get("status") or "").upper()
                    valid  = {s.value for s in RoomStatus}
                    room = Room.query.filter_by(code=code).first()
                    if not room:
                        response = {"ok": False, "error": f"unknown room {code}"}
                    elif status not in valid:
                        response = {"ok": False, "error": f"invalid status {status}"}
                    else:
                        old = room.status
                        new = RoomStatus(status)
                        if old != new:
                            room.status = new
                            db.session.add(room)
                            db.session.flush()
                            db.session.add(RoomStateLog(room_id=room.id, old_state=old, new_state=new))

                        _log_socket_message("status_update", payload)
                        db.session.commit()

                        # Additionally publish retained status to the room’s status topic.
                        try:
                            app.mqtt_master.client.publish(
                                f"university/rooms/{code}/status",
                                json.dumps({"room_code": code, "status": status}),
                                qos=1, retain=True
                            )
                            # If FAULT, raise an alert to security channel (non-retained)
                            if status == "FAULT":
                                app.mqtt_master.client.publish(
                                    "university/alerts/security",
                                    json.dumps({"room_code": code, "status": "FAULT",
                                                "message": f"Room {code} entered FAULT state!"}),
                                    qos=1, retain=False
                                )
                        except Exception:
                            pass

                        response = {"ok": True}





                # ====================================================================
                # ========== ADMIN: PUBLISH SET_STATUS ===============================
                # ====================================================================
                elif msg_type == "room_set_status":
                    # Push a transient /set_status command to a specific room.
                    data = payload.get("payload") or {}
                    room_code = (data.get("room_code") or "").strip()
                    status = (data.get("status") or "").strip().upper()

                    try:
                        # Fetch the room from DB
                        room = Room.query.filter_by(code=room_code).first()
                        if not room:
                            response = {"ok": False, "error": f"Room not found: {room_code}"}
                        else:
                            old_status = room.status
                            room.status = status  # Update the status in DB

                            # Log the status change
                            log = RoomStateLog(room_id=room.id, old_state=old_status, new_state=status)
                            db.session.add(log)
                            db.session.add(room)

                            # Publish to MQTT so devices update too
                            app.mqtt_master.publish_set_status(room_code, status)

                            db.session.commit()
                            _log_socket_message("room_set_status", payload)
                            response = {"ok": True, "message": f"Status updated and sent to {room_code}: {status}"}

                    except Exception as e:
                        db.session.rollback()
                        response = {"ok": False, "error": f"{type(e).__name__}: {e}"}

                # ---- Send single response back to caller ---------------------------
                conn.sendall(json.dumps(response).encode())


        except Exception as e:
            # Defensive: ensure client sees an error JSON instead of a dropped socket
            try:
                conn.sendall(json.dumps({"ok": False, "error": str(e)}).encode())
            except Exception:
                pass





def start_socket_server(app):
    """
    Start the TCP listener and spawn a thread per connection.

    This is sufficient for lab/demo scale. For higher throughput/robustness,
    consider asyncio, uvloop, or a length-prefixed protocol with backpressure.
    """
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind((HOST, PORT))
    server.listen()
    print(f"[Master Socket] Listening on {HOST}:{PORT}")

    while True:
        conn, addr = server.accept()
        thread = threading.Thread(
            target=handle_client,
            args=(conn, addr, app),
            daemon=True,
            name="socket-client",
        )
        thread.start()
