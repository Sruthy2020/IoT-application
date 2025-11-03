"""
Room Pi socket server (Agent Pi -> Room Pi).

We accept TCP connections from Agent Pi. The only current command is an
authorization request that we forward to Master Pi.

Protocol (JSON):
  Agent -> Room:
    { "type": "room_auth",
      "payload": { "booking_id": 123, "token": "...", "room_id": 5 },
      "src": "agent_ui" }
  Room -> Agent: Master Pi's response passthrough.
"""

from __future__ import annotations
import json
import logging
import os
import socket
import threading
from typing import Any, Dict, Tuple
from . import socket_client  # uses send_request() to talk to Master
from .config import Config

logger = logging.getLogger("room.sockserver")

HOST = os.getenv("ROOM_SERVER_HOST", "0.0.0.0")  # Listen on all interfaces
PORT = int(os.getenv("ROOM_SERVER_PORT", "7005"))





def _handle_agent_connection(conn: socket.socket, addr: Tuple[str, int]) -> None:
    with conn:
        logger.info("Agent connected: %s", addr)
        try:
            raw = conn.recv(4096)
            if not raw:
                return

            payload = json.loads(raw.decode())
            data = payload.get("payload", {}) or {}
            token = data.get("token")
            booking_id = data.get("booking_id")
            room_id = data.get("room_id")

            logger.debug("Received: %s", payload)

            if not token or not booking_id:
                resp = {"ok": False, "error": "Missing token or booking_id"}
            else:
                req = {
                    "type": "room_auth",
                    "payload": {"booking_id": booking_id, "token": token, "room_id": room_id},
                    "src": "room_pi",
                }
                logger.debug("Forwarding to Master: %s", req)
                resp = socket_client.send_request(req)  # passthrough

        except Exception as e:
            logger.exception("Agent connection error")
            resp = {"ok": False, "error": str(e)}

        conn.sendall(json.dumps(resp).encode())






def start_room_pi_server() -> None:
    """
    Start the Room Pi socket server to listen for Agent Pi requests.
    We run a simple accept loop and spawn one thread per connection.
    """
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind((HOST, PORT))
    server.listen()
    logger.info("Room Pi listening on %s:%s for Agent Pi connections...", HOST, PORT)

    while True:
        conn, addr = server.accept()
        threading.Thread(
            target=_handle_agent_connection,
            args=(conn, addr),
            name="room-conn",
            daemon=True,
        ).start()
