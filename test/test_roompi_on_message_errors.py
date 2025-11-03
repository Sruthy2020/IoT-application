"""
Room Pi MQTT inbound message error handling tests.

Goals:
- The Room-side MQTT handler should be resilient to:
  1) invalid JSON payloads,
  2) unexpected topic names,
  3) empty payloads.
- We do NOT assert on internal state changes here; the contract is simply
  "do not crash" for malformed inputs.

Design:
- We dynamically locate any class in room_pi.app.mqtt_client that exposes
  an `on_message(self, client, userdata, msg)` method.
- We attempt several common constructor signatures so this stays compatible
  with different student templates.
"""

import importlib
import inspect
import pytest

# Import the Room Pi mqtt module normally
room_mqtt = importlib.import_module("room_pi.app.mqtt_client")


def _find_on_message_handler(mod):
    """
    Return the first class that has an `on_message` method, or None if none found.
    This keeps the test decoupled from specific class names (e.g., MQTTClient).
    """
    for name, obj in vars(mod).items():
        if inspect.isclass(obj) and hasattr(obj, "on_message"):
            return obj
    return None


HandlerClass = _find_on_message_handler(room_mqtt)


def _make_handler_instance():
    """
    Try a few constructor signatures seen in common templates, returning
    an instance or None if instantiation fails for all patterns.
    """
    # If handler needs Config/RoomState, import them safely..
    try:
        room_cfg = importlib.import_module("room_pi.app.config")
        Config = getattr(room_cfg, "Config")
    except Exception:
        class _DummyCfg:  # very small stand in when Config import fails
            pass
        Config = _DummyCfg

    RoomState = getattr(room_mqtt, "RoomState", None)
    state = RoomState("Z909") if RoomState else None

    candidates = [
        (Config(), state, None),
        (Config(), state),
        (state,),
        tuple(),
    ]
    for args in candidates:
        try:
            return HandlerClass(*args)
        except TypeError:
            continue
    return None


@pytest.mark.skipif(
    HandlerClass is None,
    reason="No MQTT handler class with on_message in room_pi.app.mqtt_client",
)
def test_on_message_ignores_bad_json():
    """Invalid JSON payload should not raise an exception."""
    instance = _make_handler_instance()
    assert instance is not None, "Unable to instantiate MQTT handler for error test"

    class Msg:
        def __init__(self, topic, payload):
            self.topic = topic
            self.payload = payload

    # Payload is intentionally not JSON
    msg = Msg("university/rooms/Z909/set_status", b"not-json")
    instance.on_message(None, None, msg)  # should not raise


@pytest.mark.skipif(
    HandlerClass is None,
    reason="No MQTT handler class with on_message in room_pi.app.mqtt_client",
)
def test_on_message_ignores_unexpected_topic():
    """Unexpected topic should be safely ignored (no exception)."""
    instance = _make_handler_instance()
    assert instance is not None, "Unable to instantiate MQTT handler for error test"

    class Msg:
        def __init__(self, topic, payload):
            self.topic = topic
            self.payload = payload

    # Topic that does not match the handler's interest
    msg = Msg("university/rooms/Z909/unknown_command", b'{"type":"something"}')
    instance.on_message(None, None, msg)  # should not raise


@pytest.mark.skipif(
    HandlerClass is None,
    reason="No MQTT handler class with on_message in room_pi.app.mqtt_client",
)
def test_on_message_handles_empty_payload():
    """Empty payload should not cause exceptions."""
    instance = _make_handler_instance()
    assert instance is not None, "Unable to instantiate MQTT handler for error test"

    class Msg:
        def __init__(self, topic, payload):
            self.topic = topic
            self.payload = payload

    msg = Msg("university/rooms/Z909/set_status", b"")
    instance.on_message(None, None, msg) 
