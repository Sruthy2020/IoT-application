"""
Beacon controller for Sense HAT alerts.

We drive a simple two state beacon:
  • any active faults  -> flashing RED
  • no active faults   -> steady GREEN

Kept hardware optional: if Sense HAT is missing, we no op but still
maintain state (useful for development/CI).
"""

from __future__ import annotations
import logging
import threading
import time
from typing import Dict, Optional

logger = logging.getLogger("agent.alert")

# Optional hardware import (Sense HAT or emulator)
Sense = None
try:
    from sense_hat import SenseHat  # type: ignore
    Sense = SenseHat
except Exception:
    try:
        from sense_emu import SenseHat  # type: ignore
        Sense = SenseHat
    except Exception:
        Sense = None




class _Beacon:
    """encapsulate LED control and the flashing loop in a small class."""

    def __init__(self) -> None:
        self.sense = Sense() if Sense else None
        self._flash = False
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None



    def _fill(self, rgb: tuple[int, int, int] = (0, 0, 0)) -> None:
        if self.sense:
            self.sense.set_pixels([rgb] * 64)



    def _loop(self, hz: float = 2.0) -> None:
        """We toggle the panel at `hz` until `_flash` is cleared."""
        if not self.sense:
            # Headless dev path: just sleep while we "flash".
            while self._flash:
                time.sleep(0.5)
            return



        R, Z = (255, 0, 0), (0, 0, 0)
        ON, OFF = [R] * 64, [Z] * 64
        half = max(0.05, 1.0 / (2 * hz))  # safety clamp
        on = True
        while self._flash:
            try:
                self.sense.set_pixels(ON if on else OFF)
            except Exception:
                logger.exception("Sense HAT write failed")
                break
            on = not on
            time.sleep(half)
        try:
            self.sense.set_pixels(OFF)
        except Exception:
            pass



    def start_flashing_red(self, hz: float = 2.0) -> None:
        """start flashing if not already running (idempotent)."""
        with self._lock:
            if self._flash:
                return
            self._flash = True
            self._thread = threading.Thread(
                target=self._loop, args=(hz,), daemon=True, name="sense-beacon"
            )
            self._thread.start()
            logger.info("Beacon flashing started")



    def stop_flash_and_green(self) -> None:
        """stop flashing and show steady green."""
        with self._lock:
            self._flash = False
        self._fill((0, 180, 0))
        logger.info("Beacon set to steady green")

    def text(self, msg: str, speed: float = 0.05) -> None:
        """scroll a message (safe to call even without hardware)."""
        if self.sense:
            try:
                self.sense.show_message(str(msg), scroll_speed=speed)
            except Exception:
                logger.exception("Sense HAT text failed")


_beacon = _Beacon()



# Active fault set: room_code -> last update timestamp
_active_fault_ts: Dict[str, float] = {}




def add_fault(room_code: str) -> None:
    """report/refresh a fault for a room and update the beacon."""
    _active_fault_ts[str(room_code)] = time.time()
    _update_beacon()




def clear_fault(room_code: Optional[str]) -> None:
    """clear a specific room's fault (if known) and update the beacon."""
    if room_code:
        _active_fault_ts.pop(str(room_code), None)
    _update_beacon()




def clear_all() -> None:
    """clear all faults and update the beacon."""
    _active_fault_ts.clear()
    _update_beacon()



def _update_beacon() -> None:
    """drive the two-state beacon based on whether any faults exist."""
    if _active_fault_ts:
        _beacon.start_flashing_red(2.0)
    else:
        _beacon.stop_flash_and_green()




# Initialize to the correct state at import time..
_update_beacon()
