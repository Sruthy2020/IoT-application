"""
Room Pi routes & module initialization.

We expose a minimal display at `/` showing status/env/next booking.
`init_room_module(cfg)` boots HAT, MQTT, and the periodic sensor/telemetry loops.
"""

from __future__ import annotations
import logging
from flask import Blueprint, render_template
from .config import Config
from .sensors import SensorReader, PeriodicThread
from .mqtt_client import RoomState, RoomMQTT
try:
    from .hat_display import HatDisplay, EnvSnapshot
except Exception:
    HatDisplay = None  # type: ignore
    EnvSnapshot = None  # type: ignore

logger = logging.getLogger("room.routes")

bp = Blueprint("room", __name__, template_folder="templates")

_cfg: Config | None = None
_state: RoomState | None = None
_mqtt: RoomMQTT | None = None
_hat: "HatDisplay|None" = None

_sensor = SensorReader()
_sensor_t: PeriodicThread | None = None
_tele_t: PeriodicThread | None = None





def init_room_module(cfg: Config) -> None:
    """start the HAT, connect MQTT, and kick off periodic jobs."""
    global _cfg, _state, _mqtt, _sensor_t, _tele_t, _hat
    _cfg = cfg

    _hat = HatDisplay() if HatDisplay else None

    _state = RoomState(cfg.ROOM_CODE)
    _mqtt = RoomMQTT(cfg, _state, hat=_hat)
    _mqtt.connect()

    try:
        if _hat:
            _hat.show_status(_state.status)
    except Exception:
        logger.exception("HAT initial render failed")




    def _tick_read_sensor():
        env = _sensor.read()
        _state.set_env(env)
        try:
            if _hat and EnvSnapshot:
                _hat.show_env(EnvSnapshot(**env))
        except Exception:
            logger.exception("HAT env render error")

    _sensor_t = PeriodicThread(cfg.SENSOR_PERIOD, _tick_read_sensor, name="sensor")
    _sensor_t.start()

    _tele_t = PeriodicThread(cfg.TELEMETRY_PERIOD, _mqtt.publish_telemetry, name="telemetry")
    _tele_t.start()

    logger.info("Room module initialized (room=%s)", cfg.ROOM_CODE)






@bp.get("/")
def display_root():
    """start the 8x8 status page with current env and next booking."""
    data = _state.get()
    status = data["status"]
    status_class = (
        "st-in_use" if status == "IN_USE"
        else "st-maintenance" if status == "MAINTENANCE"
        else "st-fault" if status == "FAULT"
        else "st-available"
    )
    return render_template(
        "display.html",
        room_code=_cfg.ROOM_CODE,
        env=data["env"],
        status=status,
        status_emoji=data["status_emoji"],
        status_class=status_class,
        next_booking=data["next_booking"],
        refresh_secs=max(5, int(getattr(_cfg, "TELEMETRY_PERIOD", 10))),
    )
