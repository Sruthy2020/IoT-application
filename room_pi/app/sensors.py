"""
Sensor reading and periodic worker thread.

Read from the Sense HAT when available; otherwise we return dev-friendly
randomized values so the UI and telemetry remain useful in headless mode.
"""

from __future__ import annotations
import logging
import random
import threading
import time
from typing import Callable, Optional

logger = logging.getLogger("room.sensors")





class SensorReader:
    """Encapsulate HAT/env sensor access and a dev-mode fallback."""

    def __init__(self):
        self._sense = None
        try:
            from sense_hat import SenseHat  # type: ignore
            self._sense = SenseHat()
        except Exception:
            try:
                from sense_emu import SenseHat  # type: ignore
                self._sense = SenseHat()
            except Exception:
                self._sense = None




    def read(self) -> dict:
        """Return a dict with temperature/humidity/pressure."""
        if self._sense:
            try:
                t = round(self._sense.get_temperature(), 1)
                h = round(self._sense.get_humidity(), 1)
                p = round(self._sense.get_pressure(), 1)
                return {"temperature": t, "humidity": h, "pressure": p}
            except Exception:
                logger.exception("Sense HAT read failed")
        # Dev fallback values
        t = round(22.0 + random.uniform(-1.0, 1.5), 1)
        h = round(45.0 + random.uniform(-3.0, 3.0), 1)
        p = round(1012.0 + random.uniform(-5.0, 5.0), 1)
        return {"temperature": t, "humidity": h, "pressure": p}





class PeriodicThread:
    """
    Simple periodic worker that calls `func` every `interval` seconds.
    We use an Event so we can stop cleanly if needed.
    """

    def __init__(self, interval: int, func: Callable[[], None], name: str = "periodic"):
        self.interval = interval
        self.func = func
        self.name = name
        self._stop = threading.Event()
        self._th: Optional[threading.Thread] = None




    def start(self) -> None:
        if self._th and self._th.is_alive():
            return
        self._th = threading.Thread(target=self._run, name=self.name, daemon=True)
        self._th.start()




    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.func()
            except Exception:
                logger.exception("[%s] tick error", self.name)
            self._stop.wait(self.interval)




    def stop(self) -> None:
        self._stop.set()
