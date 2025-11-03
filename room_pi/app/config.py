"""
Room Pi configuration.

load from environment (with .env support). We validate required values
and provide sensible defaults for development.
"""

from __future__ import annotations

import os
import logging
from dataclasses import dataclass
from dotenv import load_dotenv, find_dotenv

# Load .env from current working directory when present
load_dotenv(find_dotenv(usecwd=True), override=True)




def require(name: str) -> str:
    """fetch a required env var or raise with a clear error."""
    v = os.getenv(name)
    if not v or not v.strip():
        raise RuntimeError(f"Missing required env var: {name}")
    return v.strip()




def get_int(name: str, default: int) -> int:
    """fetch an int env var with a default fallback."""
    v = os.getenv(name)
    return int(v) if v and v.strip().isdigit() else default




def get_float(name: str, default: float) -> float:
    v = os.getenv(name)
    try:
        return float(v) if v is not None else default
    except Exception:
        return default




@dataclass
class Config:
    # Flask
    SECRET_KEY: str = require("SECRET_KEY")

    # Identity
    ROOM_CODE: str = require("ROOM_CODE")

    # MQTT broker
    MQTT_BROKER: str = require("MQTT_BROKER")
    MQTT_PORT: int = get_int("MQTT_PORT", 1883)
    MQTT_KEEPALIVE: int = get_int("MQTT_KEEPALIVE", 60)

    # Master API base 
    MASTER_API_URL: str | None = os.getenv("MASTER_API_URL", "").strip() or None

    # Periodic jobs (seconds)
    SENSOR_PERIOD: int = get_int("SENSOR_PERIOD", 10)
    TELEMETRY_PERIOD: int = get_int("TELEMETRY_PERIOD", 10)
    BOOKING_REFRESH_PERIOD: int = get_int("BOOKING_REFRESH_PERIOD", 30)

    # Local TCP server (for Agent Pi → Room Pi)
    ROOM_SERVER_HOST: str = os.getenv("ROOM_SERVER_HOST", "0.0.0.0")
    ROOM_SERVER_PORT: int = get_int("ROOM_SERVER_PORT", 7005)

    # Sockets
    SOCKET_TIMEOUT: float = get_float("SOCKET_TIMEOUT", 5.0)

    # Logging
    LOG_LEVEL: int = getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO)
