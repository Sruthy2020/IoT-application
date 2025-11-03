from __future__ import annotations
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
import paho.mqtt.client as mqtt
from .extensions import db
from .models import (
    Room, EnvReading, RoomStateLog, RoomStatus,
    MessageLog, Booking, BookingStatus, User
)

logger = logging.getLogger("master.mqtt")
# [PATTERN: OBSERVER] Subscriptions: Master observes topics and reacts to published events.
#topics the Master subscribes to
STATUS_TOPIC = "university/rooms/+/status"
TELEM_TOPIC  = "university/rooms/+/telemetry"
EVENTS_TOPIC = "university/rooms/+/events"
ALERTS_TOPIC = "university/alerts/security"

# If a room reboots and asks for state, only replay set_status if we’ve
# seen a status message recently enough this prevents stale overrides.
REQUEST_STATE_MAX_AGE_SECS = int(os.getenv("REQUEST_STATE_MAX_AGE_SECS", "600"))



def _room_code_from(topic: str) -> str | None:
    # Topics are university/rooms/{CODE}/...; extract {CODE} safely
    parts = topic.split("/")
    return parts[2] if len(parts) >= 4 and parts[0] == "university" and parts[1] == "rooms" else None






class MasterRoomMQTT:
    """
    Master-side MQTT bridge:
      - SUB: telemetry/status/events/alerts
      - DB:  persist EnvReading; update Room.status; log transitions; audit MessageLog
      - PUB: set_status and next_booking to specific rooms
    """
    def __init__(self, app, mediator=None):
        self.app = app
        self.mediator = mediator
        self.client = mqtt.Client()
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message



    def connect(self):
        # Use Config-provided broker settings
        broker = self.app.config["MQTT_BROKER"]
        port = self.app.config["MQTT_PORT"]
        keepalive = self.app.config["MQTT_KEEPALIVE"]
        self.client.connect(broker, port, keepalive)
        self.client.loop_start()
        logger.info("MQTT Master loop started (%s:%s)", broker, port)





    # --- MQTT callbacks -------------------------------------------------------
    # [PATTERN: FACADE] Hide broker config, topics, QoS, timestamp parsing from callers.
    def on_connect(self, client, userdata, flags, rc):
        # Subscribe in one place
        logger.info("MQTT Master rc=%s", rc)
        client.subscribe([
            (STATUS_TOPIC, 1),
            (TELEM_TOPIC, 0),
            (EVENTS_TOPIC, 1),
            (ALERTS_TOPIC, 1),
        ])
        logger.info("Subscribed to status/telemetry/events/alerts")



    # [PATTERN: OBSERVER] Callback invoked by MQTT client when messages arrive.
    def on_message(self, client, userdata, msg):
        # Decode JSON payload if it “looks like” JSON; tolerate plain strings
        topic = msg.topic or ""
        raw = msg.payload.decode() if msg.payload else ""
        try:
            data = json.loads(raw) if raw and raw.strip().startswith(("{", "[")) else raw
        except Exception:
            data = {}

        # Use app context so DB/session/Config are available
        with self.app.app_context():
            try:
                if topic.endswith("/telemetry"):
                    self._handle_telemetry(topic, data)
                elif topic.endswith("/status"):
                    self._handle_status(topic, data)
                elif topic.endswith("/events"):
                    self._handle_event(topic, data)
                elif topic == ALERTS_TOPIC:
                    self._handle_alert(data)
            except Exception as e:
                # Always rollback on exceptions inside handlers
                db.session.rollback()
                logger.exception("MQTT Master handler error: %s", e)





    # --- Helpers --------------------------------------------------------------

    def _last_status_seen(self, room_id: int, room_code: str) -> datetime | None:
        """
        Determine when we last RECEIVED a status for this room.
        Preference: MessageLog timestamp for the exact topic; else last RoomStateLog.
        Used to decide whether to re send set_status on 'request_state'.
        """
        last_msg_ts = db.session.scalar(
            db.select(MessageLog.ts)
              .where(
                  MessageLog.channel == "mqtt",
                  MessageLog.direction == "in",
                  MessageLog.topic_or_cmd == f"university/rooms/{room_code}/status",
              )
              .order_by(MessageLog.ts.desc())
              .limit(1)
        )
        if last_msg_ts:
            return last_msg_ts if last_msg_ts.tzinfo else last_msg_ts.replace(tzinfo=timezone.utc)

        last_log_ts = db.session.scalar(
            db.select(RoomStateLog.ts)
              .where(RoomStateLog.room_id == room_id)
              .order_by(RoomStateLog.ts.desc())
              .limit(1)
        )
        if last_log_ts:
            return last_log_ts if last_log_ts.tzinfo else last_log_ts.replace(tzinfo=timezone.utc)
        return None





    # --- Handlers -------------------------------------------------------------
    # [PATTERN: OBSERVER] Concrete event handlers for observed topics.
    def _handle_telemetry(self, topic: str, data: dict | str):
        code = _room_code_from(topic)
        if not code:
            return

        payload = data if isinstance(data, dict) else {}
        env = payload.get("env") or {}

        room = Room.query.filter_by(code=code).first()
        if not room:
            return

        # Store reading (room_id foreign key ensures we don’t accept unknown rooms)
        db.session.add(EnvReading(
            room_id=room.id,
            temperature=env.get("temperature"),
            humidity=env.get("humidity"),
            pressure=env.get("pressure"),
        ))
        # Audit raw message for debugging/traceability
        db.session.add(MessageLog(direction="in", channel="mqtt",
                                  topic_or_cmd=topic, payload_json=payload,
                                  src="room_pi", dst="master_pi"))
        db.session.commit()







    def _handle_status(self, topic: str, data: dict | str):
        code = _room_code_from(topic)
        if not code:
            return

        payload = data if isinstance(data, dict) else {}
        status = (payload.get("status") or "").upper()

        # Reject unknown statuses but still log the message for audit
        valid_statuses = {s.value for s in RoomStatus}
        if status not in valid_statuses:
            db.session.add(MessageLog(direction="in", channel="mqtt",
                                      topic_or_cmd=topic, payload_json=payload,
                                      src="room_pi", dst="master_pi"))
            db.session.commit()
            return

        # Robust timestamp parsing: epoch or ISO8601 (fallback to now UTC)
        msg_ts = payload.get("ts")
        if isinstance(msg_ts, (int, float)):
            msg_dt = datetime.fromtimestamp(msg_ts, tz=timezone.utc)
        else:
            try:
                if isinstance(msg_ts, str) and msg_ts:
                    dt = datetime.fromisoformat(msg_ts.replace("Z", "+00:00"))
                    msg_dt = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
                else:
                    msg_dt = datetime.now(timezone.utc)
            except Exception:
                msg_dt = datetime.now(timezone.utc)

        room = Room.query.filter_by(code=code).first()
        if not room:
            return

        # Drop out-of-order status updates (compare with last status change we know about)
        last_dt = None
        if hasattr(room, "status_updated_at"):
            last_dt = room.status_updated_at
        if last_dt is None:
            last_dt = db.session.scalar(
                db.select(RoomStateLog.ts)
                  .where(RoomStateLog.room_id == room.id)
                  .order_by(RoomStateLog.ts.desc())
                  .limit(1)
            )
        if last_dt:
            last_dt = last_dt if last_dt.tzinfo else last_dt.replace(tzinfo=timezone.utc)

        if last_dt and msg_dt < last_dt:
            db.session.add(MessageLog(direction="in", channel="mqtt",
                                      topic_or_cmd=topic, payload_json=payload,
                                      src="room_pi", dst="master_pi"))
            db.session.commit()
            return

        # Apply status + log transition if changed
        old = room.status
        room.status = RoomStatus(status)
        if hasattr(room, "status_updated_at"):
            room.status_updated_at = msg_dt
        db.session.add(room)
        db.session.flush()
        if old != room.status:
            db.session.add(RoomStateLog(room_id=room.id, old_state=old, new_state=room.status))

        # Always audit the message
        db.session.add(MessageLog(direction="in", channel="mqtt",
                                  topic_or_cmd=topic, payload_json=payload,
                                  src="room_pi", dst="master_pi"))
        db.session.commit()

        # Optional extension hooks
        try:
            if self.mediator:
                self.mediator.on_room_status(code, status)
        except Exception:
            logger.exception("Mediator.on_room_status error")

        logger.info("[status] %s %s", topic, payload)

        # If recovering from FAULT, push a quick informational alert
        if old == RoomStatus.FAULT and room.status != RoomStatus.FAULT:
            self.client.publish(
                ALERTS_TOPIC,
                json.dumps({"room_code": code, "status": room.status.value, "ts": int(time.time())}),
                qos=1, retain=False
            )





    def _handle_event(self, topic: str, data: dict | str):
        payload = data if isinstance(data, dict) else {}

        # Audit any event received
        db.session.add(MessageLog(direction="in", channel="mqtt",
                                  topic_or_cmd=topic, payload_json=payload,
                                  src="room_pi", dst="master_pi"))
        db.session.commit()

        etype = (payload.get("type") or "").lower()

        #mediator hook for future extensions (e.g., policy)
        try:
            if self.mediator:
                pass
        except Exception:
            logger.exception("Mediator event hook error")

        # Room Pi asks us to send upcoming booking to its specific topic
        if etype == "request_next_booking":
            code = _room_code_from(topic)
            if code:
                self.publish_next_booking(code)

        # Room Pi has rebooted or wants to resync — send status if fresh, then next booking
        elif etype == "request_state":
            code = _room_code_from(topic)
            if code:
                room = Room.query.filter_by(code=code).first()
                if room:
                    last_seen = self._last_status_seen(room.id, code)
                    fresh_cutoff = datetime.now(timezone.utc) - timedelta(seconds=REQUEST_STATE_MAX_AGE_SECS)
                    if last_seen and last_seen >= fresh_cutoff:
                        self.publish_set_status(code, room.status.value)
                    self.publish_next_booking(code)






    def _handle_alert(self, data: dict | str):
        payload = data if isinstance(data, dict) else {}

        # Alerts are also audited; mediator may forward to other channels
        db.session.add(MessageLog(direction="in", channel="mqtt",
                                  topic_or_cmd=ALERTS_TOPIC, payload_json=payload,
                                  src="room_pi", dst="master_pi"))
        db.session.commit()
        try:
            if self.mediator:
                rc = payload.get('room_code') or payload.get('room')
                if rc:
                    self.mediator.on_fault_alert(rc)
        except Exception:
            logger.exception("Mediator.on_fault_alert error")

        logger.warning("[ALERT] %s", payload)







    # --- Publishers -----------------------------------------------------------
     # [PATTERN: FACADE] Simple, intention-revealing API for publishers.
    def publish_set_status(self, room_code: str, status: str):
        # Validate before publish to avoid spamming invalid payloads
        status = (status or "").upper()
        if status not in {"AVAILABLE", "IN_USE", "MAINTENANCE", "FAULT"}:
            raise ValueError("invalid status")
        topic = f"university/rooms/{room_code}/set_status"
        self.client.publish(topic, json.dumps({"status": status}), qos=1, retain=False)
        logger.info("-> %s %s", topic, status)

    def publish_next_booking(self, room_code: str):
        # Query next future booking and publish a small summary payload
        room = Room.query.filter_by(code=room_code).first()
        if not room:
            return
        nb = (Booking.query
              .filter(Booking.room_id == room.id,
                      Booking.status == BookingStatus.BOOKED,
                      Booking.start_ts >= db.func.now())
              .order_by(Booking.start_ts.asc())
              .first())
        payload = {"type": "next_booking", "next_booking": None}
        if nb:
            user = User.query.get(nb.user_id)
            payload["next_booking"] = {
                "user_name": user.name if user else "User",
                "start_ts": nb.start_ts.isoformat(sep=" ", timespec="minutes"),
                "end_ts":   nb.end_ts.isoformat(sep=" ", timespec="minutes"),
            }
        topic = f"university/rooms/{room_code}/events"
        self.client.publish(topic, json.dumps(payload), qos=1, retain=False)
        logger.info("-> %s next_booking sent", topic)





    def publish_security_alert(self, room_code: str, reason: str | None = None):
        # Helper to raise a FAULT alert via alerts channel
        payload = {
            "room_code": room_code,
            "status": "FAULT",
            "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        if reason:
            payload["reason"] = reason
        self.client.publish(ALERTS_TOPIC, json.dumps(payload), qos=1, retain=False)
        logger.warning("-> %s %s", ALERTS_TOPIC, payload)
