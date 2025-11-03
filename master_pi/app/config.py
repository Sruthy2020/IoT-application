import os
from urllib.parse import quote_plus
import dotenv
from zoneinfo import ZoneInfo
import logging

dotenv.load_dotenv()  # Load .env once, early in process

# Used for formatting/reporting
LOCAL_TZ = ZoneInfo(os.getenv("LOCAL_TZ", "Australia/Melbourne"))

class Config:
    # Flask / Security
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret")

    # SQLAlchemy (MySQL via PyMySQL)
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    DB_USER = os.getenv("DB_USER", "")
    DB_PASS = os.getenv("DB_PASS", "")
    DB_NAME = os.getenv("DB_NAME", "iot_a2")
    DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
    DB_PORT = int(os.getenv("DB_PORT", "3306"))
    DB_PASS_Q = quote_plus(DB_PASS) if DB_PASS is not None else ""
    SQLALCHEMY_DATABASE_URI = (
        f"mysql+pymysql://{DB_USER}:{DB_PASS_Q}@{DB_HOST}:{DB_PORT}/{DB_NAME}?charset=utf8mb4"
    )

    # MQTT (single source of truth for broker settings)
    MQTT_BROKER = os.getenv("MQTT_BROKER", "broker.emqx.io")
    MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
    MQTT_KEEPALIVE = int(os.getenv("MQTT_KEEPALIVE", "60"))

    # Background watcher cadence (seconds)
    WATCH_INTERVAL = int(os.getenv("WATCH_INTERVAL", "30"))

    # Logging level can be overridden via LOG_LEVEL=DEBUG|INFO|WARNING|ERROR
    LOG_LEVEL = getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO)
