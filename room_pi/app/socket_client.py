"""
Room -> Master socket client.

We send JSON requests to Master Pi and parse a single JSON response.
We include a robust recv loop and clear error messages for bad JSON.
"""

from __future__ import annotations
import json
import logging
import os
import socket
from typing import Any, Dict
logger = logging.getLogger("room.sockcli")

MASTER_HOST = os.getenv("MASTER_HOST", "0.0.0.0")
MASTER_PORT = int(os.getenv("MASTER_PORT", "6002"))
SOCKET_TIMEOUT = float(os.getenv("SOCKET_TIMEOUT", "5.0"))





def _recv_all(sock: socket.socket) -> bytes:
    chunks = []
    while True:
        part = sock.recv(4096)
        if not part:
            break
        chunks.append(part)
    return b"".join(chunks)





def _parse_first_json(blob: str) -> Dict[str, Any]:
    """parse the first JSON object found in the string (tolerates extra)."""
    try:
        return json.loads(blob)
    except json.JSONDecodeError:
        dec = json.JSONDecoder()
        obj, _ = dec.raw_decode(blob.lstrip())
        return obj  # may still raise; let caller handle





def send_request(request: Dict[str, Any]) -> Dict[str, Any]:
    """send a request dict and return the response dict."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(SOCKET_TIMEOUT)
        s.connect((MASTER_HOST, MASTER_PORT))
        s.sendall(json.dumps(request).encode("utf-8"))
        data = _recv_all(s).decode("utf-8", errors="replace").strip()

    if not data:
        return {"ok": False, "error": "empty response"}

    try:
        return _parse_first_json(data)
    except Exception as e:
        logger.warning("Bad JSON from Master: %s", e)
        return {"ok": False, "error": f"bad json from server: {e}", "raw": data}





def authenticate_room_token(room_code: str, token: str) -> Dict[str, Any]:
    """authenticate this Room Pi with the Master server."""
    req = {"type": "room_auth", "room_code": room_code, "token": token}
    return send_request(req)





def send_env_reading(room_code: str, env: Dict[str, Any]) -> Dict[str, Any]:
    """send temperature/humidity/pressure to Master over the socket."""
    req = {"type": "telemetry", "room_code": room_code, "env": env}
    return send_request(req)





def send_status_update(room_code: str, status: str) -> Dict[str, Any]:
    """notify Master about a local status change."""
    req = {"type": "status_update", "room_code": room_code, "status": str(status).upper()}
    return send_request(req)
