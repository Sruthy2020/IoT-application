"""Lightweight mediator to decouple Master MQTT handling from other subsystems.

Hooks here are invoked by master.mqtt_room after it updates the database.
They can fan out to auditing, booking coordination, or policy evaluation.
"""

from __future__ import annotations
from typing import Optional, Literal

# NOTE: This redefines RoomStatus as a typing Literal, which *shadows* the Enum
# used in the database models. It’s intentional here for type hints on the
# mediator's external API, but be mindful not to mix this with models.RoomStatus.
RoomStatus = Literal["AVAILABLE", "IN_USE", "MAINTENANCE", "FAULT"]



# [PATTERN: MEDIATOR] Decouple MQTT handlers from cross-service side effects (audit, bookings).
class MasterRoomMediator:
    """
    Minimal mediator to coordinate cross-service actions.

    Args:
        bus:     object with publish_next_booking(...) etc. (e.g., MasterRoomMQTT)
        bookings: booking service with next_booking_for(room_code) -> dict|None
        audit:    audit service exposing record(event, payload)
        policy:   optional policy engine
    """

    def __init__(self, bus=None, bookings=None, audit=None, policy=None):
        self.bus = bus
        self.bookings = bookings
        self.audit = audit
        self.policy = policy



    def on_room_status(self, room_code: str, new_status: RoomStatus):
        """Called whenever a room status update is processed."""
        if self.audit:
            try:
                self.audit.record("room_status", {"room": room_code, "status": new_status})
            except Exception:
                # Auditing should never break the main flow
                pass

        # When not FAULT, proactively push upcoming booking to the room device
        if self.bookings and self.bus and new_status != "FAULT":
            try:
                nb = self.bookings.next_booking_for(room_code)
                if nb:
                    self.bus.publish_next_booking(room_code, nb=nb)
            except Exception:
                # Don't fail on downstream errors
                pass



    def on_fault_alert(self, room_code: str):
        """Called when a FAULT alert is raised (e.g., from security channel)."""
        if self.audit:
            try:
                self.audit.record("fault_alert", {"room": room_code})
            except Exception:
                pass
        return
