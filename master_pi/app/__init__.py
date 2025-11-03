"""
Master Pi — Flask app factory.

We configure DB, migrations, blueprints, the MQTT master (subscribe/publish),
the TCP socket server, and the booking watcher.
"""
from __future__ import annotations
import logging
import os
import threading
from datetime import datetime
from flask import Flask, redirect, url_for, session
from .config import Config
from .extensions import db, migrate
from .cli import register_cli
from .mqtt_room import MasterRoomMQTT
from .mediator import MasterRoomMediator
from . import socket_server
from .models import Role, RoomStatus
from .auth import auth_bp
from .admin import admin_bp



# [PATTERN: FACTORY] Central app factory wires config, DB, blueprints, MQTT, sockets, background jobs.
def create_app() -> Flask:
    # Create the Flask app and load configuration (including DB and MQTT settings)
    app = Flask(__name__)
    app.config.from_object(Config)

    # Configure root logging early (uses LOG_LEVEL from Config / env)
    logging.basicConfig(
        level=app.config.get("LOG_LEVEL", logging.INFO),
        format="[%(levelname)s] %(name)s: %(message)s",
    )
    log = logging.getLogger("master.app")

    # Keep session cookies distinct if you run multiple apps on the same host
    app.config.update(SESSION_COOKIE_NAME="master_session")

    # --- Database + CLI commands ---------------------------------------------
    db.init_app(app)
    migrate.init_app(app, db)
    register_cli(app)  # adds `flask reset-db` and `flask seed`

    # Inject a few enums/utilities into Jinja templates (admin UI uses these)
    @app.context_processor
    def inject_globals():
        return {"datetime": datetime, "Role": Role, "RoomStatus": RoomStatus}

    # --- Blueprints (Auth + Admin UI) ----------------------------------------
    app.register_blueprint(auth_bp, url_prefix="/auth")
    app.register_blueprint(admin_bp)

    # Redirect root based on whether the user is logged in
    @app.get("/")
    def index():
        if session.get("uid"):
            return redirect(url_for("admin.dashboard"))
        return redirect(url_for("auth.ui_login"))

    # --- MQTT master (single source of truth for broker conn) ----------------
    # Mediator is a light layer so MQTT callbacks can notify other subsystems
    # [PATTERN: MEDIATOR] Inject mediator so MQTT layer can notify without knowing receivers.
    # [PATTERN: SINGLETON] One MQTT bus instance per process (wired here, reused everywhere).
    mediator = MasterRoomMediator()
    app.mqtt_master = MasterRoomMQTT(app, mediator=mediator)  # reads broker from Config
    mediator.bus = app.mqtt_master
    app.mqtt_master.connect()

    # --- Long-running background services ------------------------------------
    # Avoid double-starting under Werkzeug reloader:
    # WERKZEUG_RUN_MAIN=="true" means this is the "real" process after reload.
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true" or not app.debug:
        try:
            threading.Thread(
                target=socket_server.start_socket_server,
                args=(app,),
                daemon=True,
                name="master-socket-server",
            ).start()
            log.info("Socket server started on %s:%s", socket_server.HOST, socket_server.PORT)
        except Exception:
            # Don’t crash app if sidecar thread fails; just log it.
            log.exception("Failed to start socket server")

    # Start booking watcher after DB + mqtt_master are ready
    try:
        from .booking_watcher import booking_watcher
        threading.Thread(
            target=booking_watcher,
            args=(app,),
            kwargs={},
            daemon=True,
            name="booking-watcher",
        ).start()
        log.info("Booking watcher thread launched")
    except Exception:
        log.exception("Booking watcher failed to start")

    return app
