"""
conftest.py
-----------
Pytest configuration and shared fixtures for the multi Pi project.

This file does three important things:

1) **Environment bootstrapping (EARLY):**
   Sets required environment variables *before* any application modules import,
   so module-level config (e.g., `Config()` classes that read env vars at import-time)
   won't crash during test collection.

2) **Import shimming for package layout:**
   We create *namespace-like* modules for `agent_pi`, `room_pi`, and `master_pi` so imports
   such as `import agent_pi.app` work without changing our repo.

3) **Broker isolation:**
   We install a tiny fake `paho.mqtt.client.Client` that records `publish` and
   `subscribe` calls in memory. This keeps tests fast, deterministic, and offline.
"""

from __future__ import annotations

import os
import sys
import pathlib
import types
import pytest

# =============================================================================
# 1) Set ENV VARS EARLY before anything imports our app modules
# =============================================================================
# These defaults keep module-level config code from raising on missing env.
# If a test needs specific values, it can override with monkeypatch or os.environ.
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("ROOM_CODE", "T000")
os.environ.setdefault("MQTT_BROKER", "broker.emqx.io")
os.environ.setdefault("MASTER_HOST", "127.0.0.1")
os.environ.setdefault("MASTER_PORT", "7000")


# =============================================================================
# 2) Make `agent_pi`, `room_pi`, and `master_pi` importable as top-level packages
# =============================================================================
# Some repos don’t include top-level __init__.py, so Python can’t import
# `agent_pi.app`. The helper below creates a minimal module object with a
# `__path__` pointing to your folder, which is enough for `import agent_pi.app`
# to succeed without modifying the project source tree.
ROOT = pathlib.Path(__file__).resolve().parents[1]


def _ensure_namespace_pkg(name: str, path: pathlib.Path) -> None:
    """
    Ensure a top-level pseudo-package is present in sys.modules.

    Parameters
    ----------
    name : str
        The package name to provide (e.g., "agent_pi").
    path : pathlib.Path
        Filesystem path to the folder that should act as that package root.

    Effect
    ------
    Inserts a simple module into sys.modules with `__path__` set to [path],
    making imports like `import agent_pi.app` work even without __init__.py.
    """
    if name not in sys.modules:
        mod = types.ModuleType(name)
        mod.__path__ = [str(path)]  # mark it as a namespace-like package
        sys.modules[name] = mod


_ensure_namespace_pkg("agent_pi", ROOT / "agent_pi")
_ensure_namespace_pkg("room_pi",  ROOT / "room_pi")
_ensure_namespace_pkg("master_pi", ROOT / "master_pi")

# Also add repo root so `agent_pi.app` etc. can be located by the import system.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# =============================================================================
# 3) Install a fake paho.mqtt.client before tests import any module that uses it
# =============================================================================
# Many codepaths do `import paho.mqtt.client as mqtt` and then `mqtt.Client()`.
# We provide a minimal in-memory stand-in to avoid depending on the real broker
# or package. Tests can assert against `client.published` / `client.subscriptions`.
if "paho.mqtt.client" not in sys.modules:
    paho = types.ModuleType("paho")
    mqtt = types.ModuleType("mqtt")
    client = types.ModuleType("client")

    class FakeMQTTClient:
        """
        Minimal test double for paho.mqtt.client.Client.

        Captures:
          - .published: list[(topic, payload, qos, retain)]
          - .subscriptions: list[(topic, qos)]
        Provides:
          - connect(), loop_start() no-ops
          - subscribe() stores topic(s)
          - publish() stores topic/payload and returns an object with rc=0
        """
        def __init__(self) -> None:
            self.published: list[tuple[str, object, int, bool]] = []
            self.subscriptions: list[tuple[str, int]] = []
            self.on_connect = None
            self.on_message = None

        def connect(self, *args, **kwargs) -> None:
            """No-op: prevent network access during tests."""
            return None

        def loop_start(self) -> None:
            """No-op: event loop isn't needed in unit tests."""
            return None

        def subscribe(self, pairs) -> None:
            """
            Accept either a single topic string or an iterable of (topic, qos).
            Mirrors paho flexibility loosely, sufficient for contract checks.
            """
            if isinstance(pairs, (list, tuple)):
                for p in pairs:
                    if isinstance(p, (list, tuple)) and len(p) == 2:
                        self.subscriptions.append((str(p[0]), int(p[1])))
                    else:
                        self.subscriptions.append((str(p), 0))
            else:
                self.subscriptions.append((str(pairs), 0))

        def publish(self, topic: str, payload, qos: int = 0, retain: bool = False):
            """
            Record publish calls for assertions in tests.
            Returns a minimal object with rc=0 like paho's result object.
            """
            self.published.append((str(topic), payload, int(qos), bool(retain)))
            return types.SimpleNamespace(rc=0)

    #expose FakeMQTTClient as `paho.mqtt.client.Client`...
    client.Client = FakeMQTTClient
    mqtt.client = client
    paho.mqtt = mqtt

    sys.modules["paho"] = paho
    sys.modules["paho.mqtt"] = mqtt
    sys.modules["paho.mqtt.client"] = client


# =============================================================================
# 4) Session-level fixture (placeholder hook)
# =============================================================================
# We keep a session-scoped fixture here as a convenient hook if you want to add
# global setup/teardown later (e.g., temporary directories, log capture).
@pytest.fixture(autouse=True, scope="session")
def _env_defaults():
    """
    Session level placeholder fixture.

    Currently a no op because we set env vars at import time above. Keeping this
    allows us to add test-wide setup/teardown later without touching all tests.
    """
    yield
