"""
Room Pi & Master Pi MQTT contract tests.

What this file covers:
1) **Room state transitions** on the Room Pi side:
   - Valid transitions (AVAILABLE -> IN_USE -> FAULT)
   - Invalid codes don't change state
   - Emoji/status mapping stays consistent

2) **MQTT topic contract** on the Master Pi side:
   - We verify the presence and shape of topic constants without importing
     the Master package (imports can trigger side effects like DB wiring).
   - We parse the topic strings directly from source using a regex.
"""

import json
import pathlib
import re
import importlib

# -----------------------------------------------------------------------------
# 1) Room Pi: RoomState transitions
# -----------------------------------------------------------------------------
# We import the Room Pi module normally (our conftest makes it importable).
room_mqtt = importlib.import_module("room_pi.app.mqtt_client")

# Fallback STATUS_EMOJI so the test remains resilient if the constant is renamed/absent.
STATUS_EMOJI = getattr(
    room_mqtt,
    "STATUS_EMOJI",
    {"AVAILABLE": "🟢", "IN_USE": "🔵", "MAINTENANCE": "🟠", "FAULT": "🔴"},
)

# RoomState is required for this test; bail early with a helpful message if missing.
RoomState = getattr(room_mqtt, "RoomState", None)
assert RoomState is not None, "RoomState class not found in room_pi.app.mqtt_client"


def test_room_state_transitions():
    """
    Contract: set_status returns True for valid codes and False for invalid ones.
    The internal status remains unchanged when an invalid code is provided.
    """
    s = RoomState("A101")

    # Initial snapshot
    got = s.get()
    assert got["room_code"] == "A101"
    assert got["status"] == "AVAILABLE"

    # AVAILABLE -> IN_USE
    assert s.set_status("IN_USE") is True
    assert s.get()["status"] == "IN_USE"

    # invalid code -> NO change
    assert s.set_status("NON_EXISTENT") is False
    assert s.get()["status"] == "IN_USE"

    # IN_USE -> FAULT
    assert s.set_status("FAULT") is True
    g = s.get()
    assert g["status"] == "FAULT"
    assert g["status_emoji"] == STATUS_EMOJI["FAULT"]


# -----------------------------------------------------------------------------
# 2) Master Pi: MQTT topic contract (read file text; do NOT import package)
# -----------------------------------------------------------------------------
# Why parse file text?
# - Importing master modules may trigger app startup side effects (DB, sockets).
# - We only need to validate **topic strings** (public contract), not behavior.

ROOT = pathlib.Path(__file__).resolve().parents[1]  # repo root

# Try both double-nested and single-nested layouts; stop at the first that yields topics.
CANDIDATES = [
    # double-nested
    ROOT / "master_pi" / "master_pi" / "app" / "mqtt_room.py",
    ROOT / "master_pi" / "master_pi" / "app" / "mqtt_client.py",
    # single-nested
    ROOT / "master_pi" / "app" / "mqtt_room.py",
    ROOT / "master_pi" / "app" / "mqtt_client.py",
]

# We accept any/all of these to be present; at least one should be defined.
TOPIC_NAMES = ("STATUS_TOPIC", "TELEM_TOPIC", "EVENTS_TOPIC", "ALERTS_TOPIC")

# Regex: capture lines like STATUS_TOPIC = "university/rooms/+/status"
TOPIC_RE = re.compile(
    r"^(STATUS_TOPIC|TELEM_TOPIC|EVENTS_TOPIC|ALERTS_TOPIC)\s*=\s*['\"]([^'\"]+)['\"]",
    re.M,
)


def _extract_topics_from_file(path: pathlib.Path) -> dict:
    """
    Return a dict of {TOPIC_NAME: topic_string} parsed from the candidate file.
    If the file doesn't exist or can't be read, return {}.
    """
    if not path.exists():
        return {}
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return {}
    topics = {}
    for m in TOPIC_RE.finditer(text):
        name, val = m.group(1), m.group(2)
        topics[name] = val
    return topics


def test_mqtt_topic_contracts_master_side():
    """
    Contract: topic constants exist and follow expected shape.
    - Namespace prefix: "university/"
    - Room scoped topics include "/rooms/" and a single-level wildcard "/+/"
    - Alerts are under "university/alerts"
    """
    collected = {}

    # Look through possible files; use the first one that yields any topics.
    for p in CANDIDATES:
        topics = _extract_topics_from_file(p)
        collected.update(topics)
        if collected:
            break

    assert collected, "Could not find MQTT topic constants in mqtt_room.py / mqtt_client.py"

    for name, t in collected.items():
        assert isinstance(t, str) and t, f"{name} must be a non-empty string"
        assert "university/" in t, f"{name} should be under 'university/' namespace"

        if name in ("STATUS_TOPIC", "TELEM_TOPIC", "EVENTS_TOPIC"):
            #form: university/rooms/+/status or similar
            assert "/rooms/" in t and "/+/" in t, f"{name} should contain '/rooms/' and '/+/'"

        if name == "ALERTS_TOPIC":
            assert t.startswith("university/alerts"), "ALERTS_TOPIC should start with 'university/alerts'"
