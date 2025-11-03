"""
Room Pi MQTT client and state machine.

We keep a small state object for the room, render status on the HAT, and publish telemetry/status/alerts. 
Incoming topics control our status
and deliver events like check-in/checkout.
"""

from __future__ import annotations
import json
import logging
import time
import threading
from typing import Any, Dict, Optional
import paho.mqtt.client as mqtt  # type: ignore
from .config import Config
from .hat_display import HatDisplay, EnvSnapshot
logger = logging.getLogger("room.mqtt")




STATUS_EMOJI = {
    "AVAILABLE": "🟢",
    "IN_USE": "🔵",
    "MAINTENANCE": "🟠",
    "FAULT": "🔴",
}






# ------------------------------ State objects ------------------------------ #

class _BaseStatusState:
    name = "UNKNOWN"

    def on_enter(self, room_state: "RoomState", host: "RoomMQTT") -> None:
        """Render on HAT and publish status whenever we enter a state."""
        try:
            if host.hat:
                host.hat.show_status(self.name)
        except Exception:
            logger.exception("HAT status render error")
        try:
            host.publish_status()
        except Exception:
            logger.exception("MQTT publish_status error")





class _AvailableState(_BaseStatusState):
    name = "AVAILABLE"





class _InUseState(_BaseStatusState):
    name = "IN_USE"





class _MaintenanceState(_BaseStatusState):
    name = "MAINTENANCE"





class _FaultState(_BaseStatusState):
    name = "FAULT"

    def on_enter(self, room_state: "RoomState", host: "RoomMQTT") -> None:
        super().on_enter(room_state, host)
        try:
            host.publish_fault_alert()
        except Exception:
            logger.exception("MQTT publish_fault_alert error")





_STATUS_CLASSES = {
    "AVAILABLE": _AvailableState,
    "IN_USE": _InUseState,
    "MAINTENANCE": _MaintenanceState,
    "FAULT": _FaultState,
}





def _make_state(name: str) -> _BaseStatusState:
    cls = _STATUS_CLASSES.get(name.upper())
    return cls() if cls else _BaseStatusState()







# --------------------------------- Model ---------------------------------- #

class RoomState:
    """hold the canonical status/env/next_booking with a small lock."""

    def __init__(self, room_code: str):
        self.room_code = room_code
        self.status = "AVAILABLE"
        self.last_env: Dict[str, Any] = {"temperature": None, "humidity": None, "pressure": None}
        self.next_booking: Optional[Dict[str, Any]] = None
        self._lock = threading.Lock()

    def get(self) -> Dict[str, Any]:
        with self._lock:
            nb = self._normalize_next_booking(self.next_booking)
            return {
                "room_code": self.room_code,
                "status": self.status,
                "status_emoji": STATUS_EMOJI.get(self.status, "⚪"),
                "env": self.last_env.copy(),
                "next_booking": nb,
            }





    @staticmethod
    def _normalize_next_booking(nb: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not nb:
            return None
        return {
            "user_name": nb.get("user_name") or nb.get("name") or nb.get("user") or "User",
            "start_ts": nb.get("start_ts") or nb.get("start") or nb.get("from"),
            "end_ts": nb.get("end_ts") or nb.get("end") or nb.get("to"),
        }



    def set_env(self, env: Dict[str, Any]) -> None:
        with self._lock:
            self.last_env = env



    def set_status(self, new_status: str) -> bool:
        new_status = (new_status or "").upper()
        if new_status not in STATUS_EMOJI:
            return False
        with self._lock:
            changed = (new_status != self.status)
            self.status = new_status
        return changed



    def set_next_booking(self, nb: Optional[Dict[str, Any]]) -> None:
        with self._lock:
            self.next_booking = nb



    def apply_effects(self, host: "RoomMQTT") -> None:
        """Run side effects for the current status via the State pattern."""
        cur = _make_state(self.status)
        cur.on_enter(self, host)







# ------------------------------ MQTT wrapper ------------------------------ #

class RoomMQTT:
    """Thin Paho client wrapper + convenience publishers."""

    def __init__(self, cfg: Config, state: RoomState, hat: Optional[HatDisplay] = None):
        self.cfg = cfg
        self.state = state
        self.hat = hat
        self.client = mqtt.Client()
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message




    def connect(self) -> None:
        self.client.connect(self.cfg.MQTT_BROKER, self.cfg.MQTT_PORT, self.cfg.MQTT_KEEPALIVE)
        self.client.loop_start()
        logger.info("MQTT connecting to %s:%s", self.cfg.MQTT_BROKER, self.cfg.MQTT_PORT)




    def _on_connect(self, client, userdata, flags, rc):
        logger.info("MQTT connected rc=%s", rc)
        t1 = f"university/rooms/{self.state.room_code}/set_status"
        t2 = f"university/rooms/{self.state.room_code}/events"
        client.subscribe([(t1, 1), (t2, 1)])
        logger.info("MQTT subscribed: %s, %s", t1, t2)
        # Ask upstream for current state right after we connect
        self.request_state()




    def _on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode() or "{}")
        except Exception:
            logger.warning("MQTT invalid JSON on %s", msg.topic)
            return

        topic: str = msg.topic
        if topic.endswith("/set_status"):
            cmd = str(payload.get("status", "")).upper()
            if self.state.set_status(cmd):
                logger.info("MQTT remote status → %s", cmd)
                self.state.apply_effects(self)
            return

        if topic.endswith("/events"):
            etype = (payload.get("type") or "").lower()
            if etype == "checkin":
                if self.state.set_status("IN_USE"):
                    logger.info("Event: check-in → IN_USE")
                    self.state.apply_effects(self)
            elif etype in ("checkout", "booking_ended"):
                if self.state.set_status("AVAILABLE"):
                    logger.info("Event: checkout/end → AVAILABLE")
                    self.state.apply_effects(self)
            elif etype == "next_booking":
                self.state.set_next_booking(payload.get("next_booking"))
            return




    # publishers / requests
    def publish_telemetry(self) -> None:
        data = self.state.get()
        topic = f"university/rooms/{self.state.room_code}/telemetry"
        self.client.publish(
            topic,
            json.dumps({"room_code": data["room_code"], "env": data["env"], "ts": int(time.time())}),
            qos=0,
            retain=False,
        )




    def publish_status(self) -> None:
        data = self.state.get()
        topic = f"university/rooms/{self.state.room_code}/status"
        self.client.publish(
            topic,
            json.dumps({"room_code": data["room_code"], "status": data["status"], "ts": int(time.time())}),
            qos=1,
            retain=True,
        )




    def request_state(self) -> None:
        topic = f"university/rooms/{self.state.room_code}/events"
        self.client.publish(topic, json.dumps({"type": "request_state"}), qos=1, retain=False)
        logger.info("→ %s request_state", topic)




    def request_next_booking(self) -> None:
        topic = f"university/rooms/{self.state.room_code}/events"
        self.client.publish(topic, json.dumps({"type": "request_next_booking"}), qos=1, retain=False)
        logger.info("→ %s request_next_booking", topic)





    def publish_fault_alert(self) -> None:
        alert_topic = "university/alerts/security"
        alert = {
            "room_code": self.state.room_code,
            "status": "FAULT",
            "emoji": "🔴",
            "message": f"Room {self.state.room_code} entered FAULT state!",
            "ts": int(time.time()),
        }
        self.client.publish(alert_topic, json.dumps(alert), qos=1, retain=False)
        logger.warning("Alert sent → %s: %s", alert_topic, alert["message"])
