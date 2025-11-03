"""
Gateway facade for Agent Pi use-cases.

Expose a small, stable surface for our routes to call. Under the hood we send
TCP RPCs to Master Pi (and Room Pi for room auth). Keeping all transport details
here means our Flask views stay clean and testable.
"""

from __future__ import annotations
import logging
from typing import Any, Dict, List, Optional, Tuple
from .socket_client import send_request, send_room_request

logger = logging.getLogger("agent.gateway")

__all__ = [
    "register_user",
    "login_user",
    "search_rooms",
    "book_room",
    "get_user_bookings",
    "cancel_booking",
    "get_booking_token",
    "use_room",
    "return_room",
    "get_rooms",
    "set_room_status",
]


def _ok(resp: Dict[str, Any]) -> bool:
    return bool(resp.get("ok"))




def register_user(data: Dict[str, Any]) -> Tuple[bool, str]:
    """
    Register a new user via Master Pi.

    Returns:
        (ok, message)
    """
    payload = {
        "email": data["email"],
        "password": data["password"],
        "name": data["name"],
        "uni_id": data.get("uni_id"),
    }
    resp = send_request("register", payload, src="agent_ui")
    if _ok(resp):
        return True, resp.get("message", "Registration successful")
    return False, resp.get("error", resp.get("message", "Registration failed"))




def login_user(email: str, password: str) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """
    Authenticate via Master Pi.

    Returns:
        (ok, message, user_dict|None)
    """
    resp = send_request("login", {"email": email, "password": password}, src="agent_ui")
    if _ok(resp):
        return True, resp.get("message", "Login successful"), resp.get("data")
    return False, resp.get("error", "Login failed"), None


def search_rooms(start_ts: str, end_ts: str) -> List[Dict[str, Any]]:
    """Search for available rooms in a time window (ISO 8601 strings)."""
    resp = send_request("search_rooms", {"start_ts": start_ts, "end_ts": end_ts}, src="agent_ui")
    if _ok(resp):
        return list(resp.get("data", []))
    return []




def book_room(user_id: int, room_id: int, start_ts: str, end_ts: str) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Book a room; returns (ok, message, booking|None)."""
    resp = send_request(
        "booking",
        {"user_id": user_id, "room_id": room_id, "start_ts": start_ts, "end_ts": end_ts},
        src="agent_ui",
    )
    if _ok(resp):
        return True, resp.get("message", "Booking successful"), resp.get("data")
    return False, resp.get("error", "Booking failed"), None




def get_user_bookings(user_id: int) -> Tuple[bool, str, Optional[List[Dict[str, Any]]]]:
    """Fetch bookings for a user; returns (ok, message, bookings|None)."""
    resp = send_request("get_user_bookings", {"user_id": user_id}, src="agent_ui")
    if _ok(resp):
        return True, resp.get("message", "Fetched bookings"), resp.get("data")
    return False, resp.get("error", "Failed to fetch bookings"), None




def cancel_booking(user_id: int, booking_id: int) -> Tuple[bool, str]:
    """Cancel a booking; returns (ok, message)."""
    resp = send_request("cancel_booking", {"user_id": user_id, "booking_id": booking_id}, src="agent_ui")
    if _ok(resp):
        return True, resp.get("message", "Booking cancelled")
    return False, resp.get("error", "Cancellation failed")




def get_booking_token(booking_id: int) -> str:
    """Request a booking token used to open a room (Room Pi)."""
    resp = send_request("get_booking_token", {"booking_id": booking_id}, src="agent_ui")
    if _ok(resp):
        return str(resp.get("data", {}).get("token", ""))
    return ""




def use_room(booking_id: int, token: str, room_id: int) -> Tuple[bool, str]:
    """Request the Room Pi to authorize a booking token."""
    resp = send_room_request("room_auth", {"booking_id": booking_id, "token": token, "room_id": room_id}, src="agent_ui")
    if _ok(resp):
        return True, resp.get("message", "Room access granted")
    return False, resp.get("error", "Room access denied")




def return_room(user_id: int, booking_id: int) -> Tuple[bool, str]:
    """Mark a room as returned/finished for a booking."""
    resp = send_request("return_room", {"user_id": user_id, "booking_id": booking_id}, src="agent_ui")
    if _ok(resp):
        return True, resp.get("message", "Room returned successfully")
    return False, resp.get("error", "Failed to return room")




def get_rooms(user_id: int) -> Tuple[bool, str, Optional[List[Dict[str, Any]]]]:
    """Fetch the set of rooms visible to this user."""
    resp = send_request("get_rooms", {"user_id": user_id}, src="agent_ui")
    if _ok(resp):
        return True, resp.get("message", "Fetched rooms"), resp.get("data")
    return False, resp.get("error", "Failed to fetch rooms"), None




def set_room_status(room_code: str, status: str) -> Tuple[bool, str]:
    """
    Request Master Pi to set a room status (which may publish MQTT).
    Returns:
        (ok, message)
    """
    payload = {"room_code": room_code, "status": status}
    resp = send_request("room_set_status", payload, src="agent_ui")
    if _ok(resp):
        return True, resp.get("message", f"Status of {room_code} set to {status}.")
    return False, resp.get("error", "Failed to set room status.")
