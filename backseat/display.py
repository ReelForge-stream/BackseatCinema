"""Screen brightness: the sun button on the start screen and in the player.

Five steps. How they're done depends on the screen:

- backlight: a screen the Pi drives directly (DSI), through /sys/class/backlight.
- ddc: an HDMI monitor that takes brightness commands over its cable (DDC/CI), through ddcutil.
- software: neither. The picture is darkened instead: a dark layer over the show picker, and the same over the
  show in mpv (the controls script draws it). It can't make the screen brighter than it is, only dimmer.

Finding out which takes a few seconds (ddcutil asks the monitor), so it happens once, in the background.
"""

from __future__ import annotations

import logging
import subprocess
import threading
from pathlib import Path

log = logging.getLogger("backseat.display")

LEVELS = (1, 2, 3, 4, 5)
# Backlight or monitor brightness for each step, in percent.
HARDWARE_PERCENT = {1: 10, 2: 30, 3: 55, 4: 80, 5: 100}
# How dark the layer over the picture is for each step, when the screen can't be told.
SOFTWARE_DIM = {1: 0.6, 2: 0.45, 3: 0.3, 4: 0.15, 5: 0.0}


def clamp_level(value, default: int = 5) -> int:
    try:
        return max(1, min(5, int(value)))
    except (TypeError, ValueError):
        return default


class Display:
    def __init__(self, run=None, backlight_root: Path = Path("/sys/class/backlight")):
        self.run = run or (lambda args, timeout=10: subprocess.run(args, capture_output=True, text=True, timeout=timeout))
        self.backlight_root = backlight_root
        self._mode: str | None = None  # None: not checked yet
        self._backlight: Path | None = None
        self._lock = threading.Lock()
        self._want: int | None = None  # the newest step asked for (ddcutil is slow: only the newest is sent)
        self._sending = False

    # ---------- which kind of screen ----------
    @property
    def mode(self) -> str:
        return self._mode or "software"

    def detect(self) -> str:
        """Backlight, then DDC/CI, else software. Remembered: the screen doesn't change while the Pi runs."""
        bl = self._find_backlight()
        if bl is not None:
            self._backlight, self._mode = bl, "backlight"
        elif self._ddc_works():
            self._mode = "ddc"
        else:
            self._mode = "software"
        log.info("screen brightness: %s", self._mode)
        return self._mode

    def _find_backlight(self) -> Path | None:
        try:
            for d in sorted(self.backlight_root.iterdir()):
                b = d / "brightness"
                if b.is_file() and (d / "max_brightness").is_file():
                    try:
                        with open(b, "a"):  # writable? (setup.sh's udev rule lets the video group write it)
                            pass
                        return d
                    except OSError:
                        continue
        except OSError:
            pass
        return None

    def _ddc_works(self) -> bool:
        try:
            r = self.run(["ddcutil", "--brief", "getvcp", "10"], timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return r.returncode == 0 and "VCP 10" in (r.stdout or "")

    # ---------- setting it ----------
    def dim(self, level: int) -> float:
        """How dark the layer over the picture should be: only when the screen itself can't be dimmed."""
        return SOFTWARE_DIM[clamp_level(level)] if self.mode == "software" else 0.0

    def view(self, level: int) -> dict:
        level = clamp_level(level)
        return {"level": level, "mode": self.mode, "dim": self.dim(level), "checked": self._mode is not None}

    def apply(self, level: int) -> dict:
        """Sets the screen to a step (the hardware part in the background) and says what the picture should do."""
        level = clamp_level(level)
        if self.mode == "backlight" and self._backlight is not None:
            try:
                top = int((self._backlight / "max_brightness").read_text().strip() or 0)
                value = max(1, round(top * HARDWARE_PERCENT[level] / 100))
                (self._backlight / "brightness").write_text(str(value))
            except (OSError, ValueError) as e:
                log.info("couldn't set the backlight: %s", e)
        elif self.mode == "ddc":
            with self._lock:
                self._want = level
                start = not self._sending
                self._sending = True
            if start:
                threading.Thread(target=self._send_ddc, daemon=True).start()
        return self.view(level)

    def _send_ddc(self) -> None:
        while True:
            with self._lock:
                level, self._want = self._want, None
                if level is None:
                    self._sending = False
                    return
            try:
                r = self.run(["ddcutil", "--noverify", "setvcp", "10", str(HARDWARE_PERCENT[level])], timeout=15)
                if r.returncode != 0:
                    log.info("the monitor didn't take the brightness: %s", (r.stderr or "").strip()[:200])
            except (OSError, subprocess.TimeoutExpired) as e:
                log.info("couldn't reach the monitor: %s", e)
