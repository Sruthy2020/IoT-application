"""
MQTT client wrapper and message dispatch.

Subscribe to a handful of topics and:
  • maintain a notification buffer for the UI
  • toggle our beacon when rooms enter/leave FAULT
"""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from datetime import datetime
from typing import Any, Deque, Dict, List, Optional, Tuple

import paho.mqtt.client as mqtt  # type: ignore

from .mqtt_config import MQTT_BROKER, MQTT_KEEPALIVE, MQTT_PORT
from .agent_alert import add_fault, clear_fault

logger = logging.getLogger("agent.mqtt")

# Topic conventions
ALERTS_TOPIC = "university/alerts/security"
STATUS_TOPIC = "university/rooms/+/status"
TOPICS: List[Tuple[str, int]] = [
    (ALERTS_TOPIC, 1),
    (STATUS_TOPIC, 1),
    ("university/alerts/all", 0),
    ("university/alerts/staff", 0),
    ("university/alerts/students", 0),
]

# Thread-safe in-memory notifications (cap length)
_notifications: Deque[Dict[str, Any]] = deque(maxlen=500)
_lock = threading.Lock()




def _room_from(topic: str) -> Optional[str]:
    """We extract the room code from 'university/rooms/<ROOM>/status'."""
    parts = topic.split("/")
    try:
        return parts[2] if parts[0] == "university" and parts[1] == "rooms" else None
    except IndexError:
        return None




class AgentMqttClient:
    """Our small Paho wrapper with very light message handling."""

    def __init__(self, broker: Optional[str] = MQTT_BROKER, port: Optional[int] = MQTT_PORT, keepalive: int = MQTT_KEEPALIVE) -> None:
        self.broker = broker or MQTT_BROKER
        self.port = port or MQTT_PORT
        self.keepalive = keepalive
        self.client = mqtt.Client()
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self._started = False


    # ---- callbacks -------------------------------------------------------- #

    def _on_connect(self, client, userdata, flags, rc):
        logger.info("MQTT connected rc=%s", rc)
        for topic, qos in TOPICS:
            client.subscribe(topic, qos=qos)
            logger.info("MQTT subscribed: %s", topic)



    def _on_message(self, client, userdata, msg):
        raw = msg.payload.decode(errors="ignore") if msg.payload else ""
        try:
            payload = json.loads(raw)
        except Exception:
            payload = raw

        try:
            if msg.topic == ALERTS_TOPIC and isinstance(payload, dict):
                if str(payload.get("status", "")).upper() == "FAULT":
                    room = str(payload.get("room_code", "UNKNOWN"))
                    add_fault(room)

            elif msg.topic.endswith("/status") and isinstance(payload, dict):
                status = str(payload.get("status", "")).upper()
                room = payload.get("room_code") or _room_from(msg.topic)
                if status == "FAULT":
                    add_fault(room or "UNKNOWN")
                else:
                    clear_fault(room)
        except Exception:
            logger.exception("MQTT message handler failed")

        note = {"topic": msg.topic, "payload": payload, "received_at": datetime.utcnow().isoformat() + "Z"}
        with _lock:
            _notifications.append(note)
        logger.debug("MQTT message: %s %s", msg.topic, payload)

    # ---- lifecycle -------------------------------------------------------- #

    def start(self) -> None:
        if self._started:
            return
        try:
            self.client.connect(self.broker, self.port, keepalive=self.keepalive)
            # Paho’s internal thread for socket I/O
            self.client.loop_start()
            self._started = True
            logger.info("MQTT loop started (broker=%r, port=%r)", self.broker, self.port)
        except Exception:
            logger.exception("MQTT start failed")



# singleton instance
_client = AgentMqttClient()




def start_mqtt(broker: Optional[str] = None, port: Optional[int] = None) -> None:
    """We override broker/port if provided and start the client (idempotent)."""
    if broker:
        _client.broker = broker
    if port:
        _client.port = port
    _client.start()




def pop_notifications() -> List[Dict[str, Any]]:
    """We return & clear buffered notifications (thread-safe)."""
    with _lock:
        out = list(_notifications)
        _notifications.clear()
    return out
