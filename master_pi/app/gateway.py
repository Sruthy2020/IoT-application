"""Thin client helper for admin login via the Master Pi socket API.

This module delegates authentication to the socket server exposed by Master Pi.
"""
from .socket_client import send_request
import logging
logging = logging.getLogger("master.gateway")

# [PATTERN: PROXY] Hide socket details; present a simple login() to the web layer.
def login_user(email: str, password: str):
    """
    Authenticate an ADMIN user via the socket API.

    Returns:
        (ok: bool, message: str, data: dict|None)
        Where data (when ok) includes: id, name, email, role
    """
    # Role "ADMIN" is enforced by the server-side login handler.
    resp = send_request(
        "login",
        {"email": email, "password": password, "role": "ADMIN"},
        src="master_ui",
    )
    if resp.get("ok"):
        logging.info(f"User logged in: {email}")
        return True, resp.get("message", "Login successful"), resp.get("data")
    return False, resp.get("error", "Login failed"), None
