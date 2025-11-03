"""
Sense HAT display helpers.

We render a single letter (A/U/M/F) in a color that matches the room
status. In headless/dev environments we log a console representation.
"""

from __future__ import annotations
import logging
from dataclasses import dataclass
from typing import Optional, Tuple
logger = logging.getLogger("room.hat")
try:
    from sense_hat import SenseHat  # type: ignore
except Exception:
    try:
        from sense_emu import SenseHat  # type: ignore
    except Exception:
        SenseHat = None  # type: ignore

BLACK = (0, 0, 0)
GREEN = (0, 180, 60)
BLUE = (60, 120, 255)
YELL = (245, 200, 40)
RED = (240, 40, 40)

LET_A = [
    "00111000",
    "01000100",
    "10000010",
    "10000010",
    "11111110",
    "10000010",
    "10000010",
    "10000010",
]
LET_U = [
    "10000010",
    "10000010",
    "10000010",
    "10000010",
    "10000010",
    "10000010",
    "01000100",
    "00111000",
]
LET_M = [
    "10000001",
    "11000011",
    "10100101",
    "10011001",
    "10000001",
    "10000001",
    "10000001",
    "10000001",
]
LET_F = [
    "11111110",
    "10000000",
    "10000000",
    "11111000",
    "10000000",
    "10000000",
    "10000000",
    "10000000",
]

STATUS_LETTER = {
    "AVAILABLE": (LET_A, GREEN),
    "IN_USE": (LET_U, BLUE),
    "MAINTENANCE": (LET_M, YELL),
    "FAULT": (LET_F, RED),
}




@dataclass
class EnvSnapshot:
    temperature: Optional[float] = None
    humidity: Optional[float] = None
    pressure: Optional[float] = None




class HatDisplay:
    """
    Room Pi HAT display controller.

    We draw a persistent, colored letter until we are asked to change it.
    A lightweight keepalive optionally re-draws the last frame.
    """

    def __init__(self, brightness: float = 0.6, keepalive_secs: int = 30):
        self.is_console = SenseHat is None
        self.hat = SenseHat() if not self.is_console else None  # type: ignore
        self._scale = max(0.05, min(1.0, brightness))
        self._last_rows: Optional[list[str]] = None
        self._last_color: Optional[tuple[int, int, int]] = None
        self._keepalive_secs = max(0, int(keepalive_secs))
        self._ka_thread = None
        self._ka_stop = False

        if self._keepalive_secs > 0:
            self._start_keepalive()



    def _start_keepalive(self) -> None:
        import threading
        import time

        if self._ka_thread:
            return

        def _loop():
            while not self._ka_stop:
                time.sleep(self._keepalive_secs)
                try:
                    if self._last_rows is not None and self._last_color is not None:
                        self._draw_letter(self._last_rows, self._last_color)
                except Exception:
                    logger.exception("HAT keepalive draw failed")

        self._ka_thread = threading.Thread(target=_loop, daemon=True, name="hat-keepalive")
        self._ka_thread.start()



    def shutdown(self) -> None:
        """Optionally stop the keepalive thread."""
        self._ka_stop = True




    def _scale_px(self, rgb: Tuple[int, int, int]) -> Tuple[int, int, int]:
        return tuple(int(c * self._scale) for c in rgb)  # type: ignore[arg-type]




    def _letter_to_pixels(self, rows, fg, bg):
        fg_s, bg_s = self._scale_px(fg), self._scale_px(bg)
        out = []
        for r in rows:
            out.extend([fg_s if c == "1" else bg_s for c in r])
        return out




    def _draw_letter(self, rows, color) -> None:
        self._last_rows = rows
        self._last_color = color

        if self.is_console:
            logger.info("[SenseHat] letter color=%s", color)
            for r in rows:
                logger.info("%s", "".join("#" if c == "1" else "." for c in r))
            return
        if not self.hat:
            return
        try:
            self.hat.set_pixels(self._letter_to_pixels(rows, color, BLACK))
        except Exception:
            logger.exception("Sense HAT set_pixels failed")




    def show_status(self, status: str) -> None:
        """update only when status changes; otherwise we leave the last frame."""
        s = (status or "AVAILABLE").upper()
        rows, color = STATUS_LETTER.get(s, STATUS_LETTER["AVAILABLE"])
        if self._last_rows is rows and self._last_color == color:
            return
        self._draw_letter(rows, color)

    def show_env(self, env: EnvSnapshot) -> None:
        # render small numeric hints
        return

    def clear(self) -> None:
        #clear frame
        pass
