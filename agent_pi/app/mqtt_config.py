"""
Environment-based MQTT configuration.

We keep defaults that work for development.
"""

import os

MQTT_BROKER: str = os.getenv("MQTT_BROKER", "broker.emqx.io")
MQTT_PORT: int = int(os.getenv("MQTT_PORT", "1883"))
MQTT_KEEPALIVE: int = int(os.getenv("MQTT_KEEPALIVE", "60"))
