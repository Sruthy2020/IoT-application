"""
TCP socket RPC client adapters.

We send JSON requests to Master Pi and Room Pi with a simple
request/response pattern. We keep this small and focused so we can
stub it in tests easily.
"""



from __future__ import annotations

import json
import os
import socket
from typing import Any, Dict, Optional

# Hosts/ports default to localhost for development; override in env...
MASTER_HOST = os.getenv("MASTER_HOST", "0.0.0.0")
MASTER_PORT = int(os.getenv("MASTER_PORT", "6002"))
ROOM_HOST = os.getenv("ROOM_HOST", "127.0.0.1")
ROOM_PORT = int(os.getenv("ROOM_PORT", "7005"))

SOCKET_TIMEOUT = float(os.getenv("SOCKET_TIMEOUT", "5.0"))  # seconds




def _rpc(host: str, port: int, request: Dict[str, Any]) -> Dict[str, Any]:
    """send a single JSON request and return a parsed JSON response."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(SOCKET_TIMEOUT)
        s.connect((host, port))
        s.sendall(json.dumps(request).encode("utf-8"))
        data = s.recv(65536)
    try:
        return json.loads(data.decode("utf-8"))
    except Exception:
        return {"ok": False, "error": "invalid_json_response", "raw": data.decode("utf-8", errors="ignore")}




def send_request(request_type: str, payload: Dict[str, Any], src: Optional[str] = None) -> Dict[str, Any]:
    """
    call Master Pi.

    Args:
        request_type: API verb (e.g., 'login', 'booking', ...)
        payload: request body
        src: optional source tag for auditing

    Returns:
        Response dict from Master Pi.
    """
    return _rpc(MASTER_HOST, MASTER_PORT, {"type": request_type, "payload": payload, "src": src})





def send_room_request(request_type: str, payload: Dict[str, Any], src: Optional[str] = None) -> Dict[str, Any]:
    """
    call Room Pi.

    Args:
        request_type: API verb (e.g., 'room_auth')
        payload: request body
        src: optional source tag

    Returns:
        Response dict from Room Pi.
    """
    return _rpc(ROOM_HOST, ROOM_PORT, {"type": request_type, "payload": payload, "src": src})
