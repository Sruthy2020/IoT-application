import threading
import time
from datetime import datetime
from app.models import Booking, BookingStatus, Room, RoomStatus, RoomStateLog
from app.extensions import db

WATCH_INTERVAL = 30  # seconds

def booking_watcher(app):
    """
    Periodically reconciles bookings and rooms.
    - Ends USED bookings whose end time has passed by setting the room back to AVAILABLE
      (unless the room is in MAINTENANCE/FAULT).
    - Marks BOOKED bookings as NO_SHOW if their window fully passed without check-in.
    - Publishes updated room statuses via MQTT after DB commit.
    """
    with app.app_context():
        while True:
            try:
                now = datetime.now()
                rooms_to_publish = []

                # --- 1. Handle USED bookings whose end time has passed ---
                expired_used_bookings = (
                    Booking.query
                    .filter(Booking.status == BookingStatus.USED)
                    .filter(Booking.end_ts < now)
                    .all()
                )

                for booking in expired_used_bookings:
                    room = Room.query.get(booking.room_id)
                    if not room:
                        continue

                    # Only revert to AVAILABLE if not MAINTENANCE or FAULT
                    if room.status not in (RoomStatus.MAINTENANCE, RoomStatus.FAULT):
                        # Skip if already AVAILABLE (prevents spam)
                        if room.status != RoomStatus.AVAILABLE:
                            old_status = room.status
                            room.status = RoomStatus.AVAILABLE
                            db.session.add(room)

                            # Log room state change if applicable
                            try:
                                db.session.add(RoomStateLog(
                                    room_id=room.id,
                                    old_state=old_status,
                                    new_state=room.status
                                ))
                            except Exception:
                                pass

                            rooms_to_publish.append(room)

                    # ✅ Mark booking as completed to prevent reprocessing
                    booking.status = BookingStatus.COMPLETED
                    db.session.add(booking)

                # --- 2. Handle NO SHOW bookings (missed entirely) ---
                no_show_bookings = (
                    Booking.query
                    .filter(Booking.status == BookingStatus.BOOKED)
                    .filter(Booking.start_ts < now)
                    .filter(Booking.end_ts < now)
                    .all()
                )
                for booking in no_show_bookings:
                    booking.status = BookingStatus.NO_SHOW
                    db.session.add(booking)

                # --- Commit all DB changes ---
                db.session.commit()

                # --- 3. Publish MQTT updates for changed rooms ---
                mqtt_master = getattr(app, "mqtt_master", None)
                mediator = getattr(app, "mediator", None)

                for room in rooms_to_publish:
                    try:
                        if mqtt_master and hasattr(mqtt_master, "publish_set_status"):
                            mqtt_master.publish_set_status(room.code, room.status.value)
                            print(f"[BookingWatcher] Room {room.code} → AVAILABLE (MQTT published)")
                        elif mediator and hasattr(mediator, "on_room_status_change"):
                            mediator.on_room_status_change(room.code, room.status.value)
                            print(f"[BookingWatcher] Room {room.code} → AVAILABLE (mediator callback)")
                    except Exception as pub_err:
                        print(f"[BookingWatcher] MQTT publish error for {room.code}: {pub_err}")

            except Exception as e:
                # Ensure we leave the session clean for the next loop
                db.session.rollback()
                print(f"[BookingWatcher] Error: {type(e).__name__}: {e}")

            # Safety: clear list before next loop
            rooms_to_publish = []
            time.sleep(WATCH_INTERVAL)
