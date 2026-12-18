"""Headphones: find the Bluetooth transmitters, play a test chime on one, restart the sound system.

The transmitters (Avantree DG80s) are USB sound cards to the Pi: PipeWire shows each as an
``alsa_output.usb-…`` sink. The headphones paired to a transmitter are invisible to the Pi, so the
screen checks them with a chime that plays on one transmitter at a time.
"""

from __future__ import annotations

import array
import json
import logging
import math
import subprocess
import threading
import time
import wave
from pathlib import Path

from .config import Config

log = logging.getLogger("backseat.audio")

TRANSMITTER_PREFIX = "alsa_output.usb-"
# Colour stickers on the headphones, two per transmitter: A gets Red and Blue, B Green and Yellow…
HEADPHONES = [("Red", "#ff8a80"), ("Blue", "#4cc2ff"), ("Green", "#3ddc97"), ("Yellow", "#ffc83d"), ("Purple", "#c3a6ff"), ("Orange", "#ffab6b")]
LETTERS = "ABCDEF"
RATE = 48000


def chime_wav(path: Path) -> Path:
    """Three soft two-note chimes over about 3.5 seconds (stereo, 16-bit, 48 kHz). Written once."""
    if path.exists():
        return path
    notes = [(1046.5, 0.0), (1318.5, 0.16)]  # C6 then E6
    one = 0.9
    total = int(RATE * 3.6)
    samples = array.array("h", [0] * total * 2)
    for start in (0.0, 1.3, 2.6):
        for freq, offset in notes:
            t0 = int((start + offset) * RATE)
            for i in range(int(one * RATE)):
                n = t0 + i
                if n >= total:
                    break
                t = i / RATE
                env = min(1.0, t / 0.005) * math.exp(-t * 6)
                v = int(0.28 * 32767 * env * math.sin(2 * math.pi * freq * t))
                for ch in (0, 1):
                    k = n * 2 + ch
                    samples[k] = max(-32767, min(32767, samples[k] + v))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(samples.tobytes())
    tmp.replace(path)
    return path


class Audio:
    def __init__(self, cfg: Config, runtime_dir: Path, run=None, popen=None, wait_seconds: float = 8.0):
        self.cfg = cfg
        self.runtime_dir = runtime_dir
        self.run = run or (lambda args, timeout=10: subprocess.run(args, capture_output=True, text=True, timeout=timeout))
        self.popen = popen or (lambda args: subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        self.wait_seconds = wait_seconds
        self._lock = threading.Lock()

    @property
    def combined_sink(self) -> str:
        return self.cfg.audio_device.split("/", 1)[1] if self.cfg.audio_device.startswith("pipewire/") else ""

    # ---------- what's plugged in ----------
    def sinks(self) -> list[dict] | None:
        """PipeWire's sound outputs, or None if the sound system isn't answering."""
        try:
            r = self.run(["pactl", "-f", "json", "list", "sinks"])
            if r.returncode == 0 and r.stdout.strip().startswith("["):
                return [
                    {"name": s.get("name", ""), "description": s.get("description") or "", "busPath": (s.get("properties") or {}).get("device.bus_path") or ""}
                    for s in json.loads(r.stdout)
                ]
            # Older pactl without JSON: names only.
            r = self.run(["pactl", "list", "short", "sinks"])
            if r.returncode != 0:
                return None
            return [{"name": line.split("\t")[1], "description": "", "busPath": ""} for line in r.stdout.splitlines() if line.count("\t") >= 1]
        except (OSError, subprocess.TimeoutExpired, ValueError) as e:
            log.info("couldn't list sound outputs: %s", e)
            return None

    def status(self) -> dict:
        sinks = self.sinks()
        found = sorted((s for s in sinks or [] if s["name"].startswith(TRANSMITTER_PREFIX)), key=lambda s: (s["busPath"] or "~", s["name"]))
        count = max(self.cfg.transmitters, len(found))
        transmitters = []
        for i in range(min(count, len(LETTERS))):
            s = found[i] if i < len(found) else None
            transmitters.append({
                "id": LETTERS[i],
                "name": f"Transmitter {LETTERS[i]}",
                "found": s is not None,
                "sink": s["name"] if s else None,
                "description": s["description"] if s else "",
                "headphones": [{"name": n, "color": c} for n, c in HEADPHONES[i * 2:i * 2 + 2]],
            })
        return {
            "soundServer": sinks is not None,
            "combined": any(s["name"] == self.combined_sink for s in sinks or []),
            "transmitters": transmitters,
        }

    # ---------- test sound ----------
    def test(self, letter: str) -> dict:
        t = next((t for t in self.status()["transmitters"] if t["id"] == letter), None)
        if t is None:
            raise LookupError("There's no transmitter by that name.")
        if not t["found"]:
            raise LookupError(f"{t['name']} isn't plugged in.")
        wav = chime_wav(self.runtime_dir / "backseat-chime.wav")
        self.popen(["paplay", f"--device={t['sink']}", str(wav)])
        return {"playing": t["id"], "seconds": 3.6}

    # ---------- fixes ----------
    def restart(self, max_volume: int) -> dict:
        """Restart PipeWire (and with it the all-headphones output), then put the defaults back."""
        with self._lock:
            r = self.run(["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"], timeout=30)
            if r.returncode != 0:
                raise RuntimeError("The sound system didn't restart. Try restarting the Pi.")
            deadline = time.monotonic() + self.wait_seconds
            back = False
            while time.monotonic() < deadline:
                st = self.status()
                if st["combined"] or (st["soundServer"] and not self.combined_sink):
                    back = True
                    break
                time.sleep(0.5)
            if back and self.combined_sink:
                self.run(["pactl", "set-default-sink", self.combined_sink])
                self.run(["pactl", "set-sink-volume", self.combined_sink, f"{max_volume}%"])
            return {"restarted": True, "combined": back}


def power_off(run=None) -> None:
    """Turn the Pi off (the power button next to the lock). setup.sh allows exactly this sudo command too."""
    run = run or (lambda args: subprocess.run(args, capture_output=True, text=True, timeout=15))
    r = run(["sudo", "-n", "/usr/bin/systemctl", "poweroff"])
    if r.returncode != 0:
        raise RuntimeError("The Pi can't turn itself off (run setup again). Turn the car off instead.")


def reboot(run=None) -> None:
    """Restart the Pi. setup.sh allows the backseat user exactly this one sudo command."""
    run = run or (lambda args: subprocess.run(args, capture_output=True, text=True, timeout=15))
    r = run(["sudo", "-n", "/usr/bin/systemctl", "reboot"])
    if r.returncode != 0:
        raise RuntimeError("The Pi can't restart itself (run setup again). Turn the car off and on instead.")
