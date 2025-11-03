"""
Room Pi Flask application factory.

We wire up config, register the blueprint, initialize the Room module
(HAT + MQTT + sensor loops), and start our local socket server so Agent
Pi can talk to this Room Pi over TCP.
"""

from __future__ import annotations
import logging
import threading
from flask import Flask
from .config import Config
from .routes import bp, init_room_module
from . import socket_server




def create_app() -> Flask:
    """
    Create and configure the Room Pi Flask app.

    We:
      • load Config (from env/.env)
      • register the blueprint
      • initialize room devices/services (MQTT, sensors, HAT)
      • start the Room Pi socket server in a background thread
    """
    cfg = Config()

    # Configure root logging early; let LOG_LEVEL override.
    logging.basicConfig(
        level=cfg.LOG_LEVEL,
        format="[%(levelname)s] %(name)s: %(message)s",
    )
    log = logging.getLogger("room.app")

    app = Flask(__name__)
    app.config.from_object(cfg)

    @app.context_processor
    def inject_cfg():
        # We expose config to templates (e.g., refresh interval)
        return {"config": cfg}

    # Blueprint with '/' route for the room display
    app.register_blueprint(bp)

    # Bring up MQTT + sensors + HAT display
    init_room_module(cfg)

    # Local socket server (Agent Pi connects here)
    try:
        threading.Thread(
            target=socket_server.start_room_pi_server,
            name="room-socket-server",
            daemon=True,
        ).start()
        log.info("Room Pi socket server started on %s:%s", cfg.ROOM_SERVER_HOST, cfg.ROOM_SERVER_PORT)
    except Exception:
        log.exception("Failed to start Room Pi socket server")

    return app
