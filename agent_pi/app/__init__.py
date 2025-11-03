"""
Flask application factory and bootstrap.

We initialize the Agent Pi web application, register our blueprints,
expose useful Jinja globals, and (in the background) start our MQTT
client so we can react to room status/events in real time.

Design choices we use here:
- Flask *application factory* keeps config/testability clean.
- Background thread to start MQTT so our web server remains responsive.
- Logging instead of print, so we can control everything in one place.
"""

from __future__ import annotations
import logging
import os
import threading
from datetime import datetime
from typing import Optional
from flask import Flask, redirect, session, url_for
from .agent import agent_bp
from . import mqtt_client as _mqtt_client


# ---- internal helpers ---------------------------------------------------- #

def _start_mqtt_in_background(broker: Optional[str], port: Optional[int]) -> None:
    """
    We start the MQTT client on a daemon thread so it won't block app startup.

    Args:
        broker: MQTT broker hostname/IP. If None, we let our mqtt module use defaults.
        port:   MQTT broker port. If None, we let our mqtt module use defaults.
    """
    try:
        # Our mqtt_client module exposes a simple start function we can call.
        _mqtt_client.start_mqtt(broker, port)
    except Exception:
        # We keep this guard narrow: if MQTT fails we still serve the UI.
        logging.getLogger("agent.mqtt").exception("Failed to start MQTT client")


# ---- application factory ------------------------------------------------- #

def create_app() -> Flask:
    """
    Create and configure the Flask application for Agent Pi.

    We:
      • configure logging
      • apply Flask settings
      • register the Agent blueprint (UI)
      • expose `datetime` to Jinja templates
      • start MQTT in the background so we receive room events

    Returns:
        Configured Flask application instance.
    """
    # We set a basic logging format/level for the whole process.
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="[%(levelname)s] %(name)s: %(message)s",
    )
    log = logging.getLogger("agent.app")

    app = Flask(__name__)

    # --- configuration (we keep sensible defaults but allow env overrides) ---
    app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-agent")
    app.config.setdefault("SESSION_COOKIE_NAME", "agent_session")

    # Also allow MQTT settings to be passed via app.config or environment.
    app.config.setdefault("MQTT_BROKER", os.getenv("MQTT_BROKER"))
    # Port comes as str from env; we coerce to int if provided.
    env_port = os.getenv("MQTT_PORT")
    app.config.setdefault("MQTT_PORT", int(env_port) if env_port and env_port.isdigit() else None)

    # --- jinja globals ---
    app.jinja_env.globals["datetime"] = datetime

    # --- blueprints ---
    app.register_blueprint(agent_bp, url_prefix="/ui")

    # --- routes ---
    @app.get("/")
    def home():
        """We route users to the dashboard when logged in; otherwise to login."""
        if session.get("uid"):
            return redirect(url_for("agent.ui_dashboard"))
        return redirect(url_for("agent.ui_login"))

    # --- background MQTT startup ---
    # We intentionally do this after the app is created so logging/config are ready.
    try:
        broker = app.config.get("MQTT_BROKER")
        port = app.config.get("MQTT_PORT")
        t = threading.Thread(
            target=_start_mqtt_in_background,
            args=(broker, port),
            name="agent-mqtt",
            daemon=True,
        )
        t.start()
        log.info("MQTT background thread started (broker=%r, port=%r)", broker, port)
    except Exception:
        log.exception("Failed to spawn MQTT background thread")

    return app
