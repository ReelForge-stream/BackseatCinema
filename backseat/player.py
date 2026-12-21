"""The player: mpv, full screen over the show picker, controlled through its JSON IPC socket.

- Plays a movie, or an episode followed by the rest of that show (mpv's playlist), so the next episode starts by itself.
- Starts where the kid left off, and saves the spot every few seconds (progress.json), so switching the car off loses
  at most a few seconds.
- Plays a DVD from the USB drive.
- Sound goes to both Bluetooth transmitters at once, delayed by the lip-sync offset, never louder than the cap.

The touch controls are our own mpv script (config/mpv/scripts/backseat-controls.lua): Exit (asks first),
play/pause, back and forward 10 s, the timeline, volume, Episodes and the next episode. They learn each file's
show name and episode from a JSON file next to the socket (`now_info`).
"""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import threading
import time
from pathlib import Path

from .config import Config
from .sync import write_json

log = logging.getLogger("backseat.player")

# Within this much of the end counts as watched (credits).
WATCHED_FRACTION = 0.92
# Don't bother resuming in the first 30 seconds.
MIN_RESUME = 30.0


class Settings:
    """What a grown-up changes on the grown-ups screen: lip sync and the volume cap. Kept in the media folder."""

    DEFAULTS = {"audioDelayMs": -180, "maxVolume": 70, "turns": True,
                # Phone hotspot: finish downloads (auto / ask / never), a daily limit, and playing shows still coming.
                "phoneData": "auto", "dataLimitGb": 2, "playWhileDownloading": True, "phoneDataOkUntil": 0,
                # Screen brightness step (1–5), and the sound mixer: extra gain in dB (0–30, steps of 5) on the
                # show's sound (every headphone) and on each transmitter ({"A": 10, "B": 0}).
                "brightness": 5, "mixShowDb": 0, "mixOutDb": {}}

    def __init__(self, path: Path):
        self.path = path

    def get(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        out = dict(self.DEFAULTS)
        if isinstance(data.get("audioDelayMs"), (int, float)):
            out["audioDelayMs"] = int(max(-1000, min(1000, data["audioDelayMs"])))
        if isinstance(data.get("maxVolume"), (int, float)):
            out["maxVolume"] = int(max(10, min(100, data["maxVolume"])))
        if isinstance(data.get("turns"), bool):
            out["turns"] = data["turns"]
        if data.get("phoneData") in ("auto", "ask", "never"):
            out["phoneData"] = data["phoneData"]
        if isinstance(data.get("dataLimitGb"), (int, float)):
            out["dataLimitGb"] = int(max(1, min(50, data["dataLimitGb"])))
        if isinstance(data.get("playWhileDownloading"), bool):
            out["playWhileDownloading"] = data["playWhileDownloading"]
        if isinstance(data.get("phoneDataOkUntil"), (int, float)):
            out["phoneDataOkUntil"] = float(data["phoneDataOkUntil"])
        if isinstance(data.get("brightness"), (int, float)) and not isinstance(data.get("brightness"), bool):
            out["brightness"] = int(max(1, min(5, data["brightness"])))
        if data.get("mixShowDb") is not None:
            out["mixShowDb"] = gain_step(data["mixShowDb"])
        if isinstance(data.get("mixOutDb"), dict):
            out["mixOutDb"] = {str(k)[:1].upper(): gain_step(v) for k, v in data["mixOutDb"].items() if str(k)[:1].isalpha()}
        return out

    def update(self, changes: dict) -> dict:
        merged = {**self.get(), **{k: v for k, v in changes.items() if k in self.DEFAULTS}}
        write_json(self.path, merged)
        return self.get()


class Progress:
    """Where each show was left: {itemId: {"pos": s, "dur": s, "watched": bool, "at": t}}."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def all(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def resume_at(self, item_id: str) -> float:
        p = self.all().get(item_id) or {}
        pos, dur = float(p.get("pos") or 0), float(p.get("dur") or 0)
        if p.get("watched") or pos < MIN_RESUME or (dur and pos >= dur * WATCHED_FRACTION):
            return 0.0
        return max(0.0, pos - 5)  # a few seconds back, so they know where they are

    def save(self, item_id: str, pos: float, dur: float, watched: bool | None = None) -> None:
        with self._lock:
            data = self.all()
            done = watched if watched is not None else (dur > 0 and pos >= dur * WATCHED_FRACTION)
            data[item_id] = {"pos": round(pos, 1), "dur": round(dur, 1), "watched": bool(done), "at": time.time()}
            write_json(self.path, data)


MAX_GAIN_DB = 30
GAIN_STEP_DB = 5


def gain_step(value) -> int:
    """A mixer setting: 0 to +30 dB, in steps of 5."""
    if isinstance(value, bool):
        return 0
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0
    return int(max(0, min(MAX_GAIN_DB, round(v / GAIN_STEP_DB) * GAIN_STEP_DB)))


def show_gain_filter(db: int) -> str:
    """mpv's audio filter for the mixer's "Show sound": a gain into a limiter, so loud scenes don't crackle.

    ffmpeg's alimiter boosts the input (level_in, up to x64) and holds the peaks under the limit. Its auto-level is
    off: that would undo the boost. 0 dB: no filter at all.
    """
    if db <= 0:
        return ""
    return f"lavfi=[alimiter=level_in={10 ** (db / 20):.4f}:limit=0.89:attack=5:release=80:level=0]"


def now_path(sock: Path) -> Path:
    """Where the controls read the show name and episode of each file playing (next to the socket, in memory)."""
    return sock.with_name("backseat-now.json")


def mpv_args(files: list[Path], start: float, settings: dict, cfg: Config, sock: Path, title: str, opts: dict | None = None) -> list[str]:
    """The mpv command line for a playlist (the first file starts at `start`).

    opts: more --script-opts for the controls script (brightness: backseat-dim, backseat-level, backseat-api).
    """
    script_opts = {"backseat-now": str(now_path(sock)), **{k: str(v) for k, v in (opts or {}).items()}}
    args = [
        "mpv",
        "--fs",
        "--no-terminal",
        "--force-window=immediate",
        "--keep-open=no",
        f"--input-ipc-server={sock}",
        # mpv's log for the last show (in memory, next to the socket): `cat /run/user/*/backseat-mpv.log`.
        f"--log-file={sock.with_name('backseat-mpv.log')}",
        "--script-opts=" + ",".join(f"{k}={v}" for k, v in script_opts.items()),
        f"--hwdec={cfg.hwdec}",
        f"--title={title}",
        "--volume=100",
        "--volume-max=100",
        f"--audio-delay={settings['audioDelayMs'] / 1000:.3f}",
        "--sub-auto=no",
        # No subtitles, ever: not a show's own tracks (even one marked "default"), not a DVD's.
        "--sid=no",
        "--osd-level=1",
        "--reset-on-next-file=start",
    ]
    if cfg.audio_device and cfg.audio_device != "auto":
        args.append(f"--audio-device={cfg.audio_device}")
    gain = show_gain_filter(int(settings.get("mixShowDb") or 0))
    if gain:
        args.append(f"--af={gain}")
    if any(str(f).startswith("http") for f in files):
        # Still downloading: our server waits for bytes that haven't come yet, so give it time.
        args += ["--network-timeout=120", "--cache=yes", "--demuxer-readahead-secs=60"]
    if start > 0:
        # Only the first file resumes; --reset-on-next-file puts the rest back to the beginning.
        args.append(f"--start={start:.1f}")
    args.append("--")
    args.extend(str(f) for f in files)
    return args


def dvd_args(settings: dict, cfg: Config, sock: Path, opts: dict | None = None) -> list[str]:
    a = mpv_args([], 0, settings, cfg, sock, "DVD", opts)
    a.remove("--")
    return a + [f"--dvd-device={cfg.dvd_device}", "dvd://"]


class Mpv:
    """Just enough of mpv's JSON IPC: ask for a property, set one."""

    def __init__(self, sock: Path):
        self.sock = sock
        self._id = 0

    def _call(self, command: list, timeout: float = 2.0):
        self._id += 1
        rid = self._id
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(str(self.sock))
            s.sendall((json.dumps({"command": command, "request_id": rid}) + "\n").encode())
            buf = b""
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    return None
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if msg.get("request_id") == rid:
                        return msg.get("data") if msg.get("error") == "success" else None

    def get(self, prop: str):
        try:
            return self._call(["get_property", prop])
        except OSError:
            return None

    def set(self, prop: str, value) -> None:
        try:
            self._call(["set_property", prop, value])
        except OSError:
            pass

    def message(self, *args: str) -> None:
        """A script-message to the controls script."""
        try:
            self._call(["script-message", *[str(a) for a in args]])
        except OSError:
            pass


class Player:
    """One mpv at a time. `launch` is swappable for tests."""

    def __init__(self, cfg: Config, settings: Settings, progress: Progress, runtime_dir: Path, launch=None, poll_seconds: float = 3.0, on_end=None):
        self.cfg = cfg
        self.settings = settings
        self.progress = progress
        self.sock = runtime_dir / "backseat-mpv.sock"
        self.launch = launch or (lambda args: subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        self.poll_seconds = poll_seconds
        self._proc = None
        self._title: str | None = None
        self._lock = threading.Lock()
        self._stopped: set[int] = set()  # mpvs we stopped ourselves (✕, or something else started)
        # on_end(item_id, finished): finished is True when the show played to its end.
        self.on_end = on_end
        # More --script-opts for the controls (the app sets this: the screen brightness).
        self.script_opts = lambda: {}

    @property
    def playing(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def status(self) -> dict:
        return {"playing": self.playing, "title": self._title if self.playing else None}

    def play(self, files: list[Path], start: float, title: str, info: list[dict] | None = None) -> None:
        """info: for each file, {"title": show or movie, "subtitle": "Episode 4 · Name" or ""}, for the controls."""
        names = info or [{"title": title, "subtitle": ""} for _ in files]
        try:
            write_json(now_path(self.sock), {"items": [{"path": str(f), **n} for f, n in zip(files, names)]})
        except OSError as e:
            log.info("couldn't tell the controls what's playing: %s", e)
        self._start(mpv_args(files, start, self.settings.get(), self.cfg, self.sock, title, self.script_opts()), title, track=True)

    def play_dvd(self) -> None:
        self._start(dvd_args(self.settings.get(), self.cfg, self.sock, self.script_opts()), "DVD", track=False)

    def stop(self) -> None:
        with self._lock:
            p = self._proc
        if p and p.poll() is None:
            self._stopped.add(id(p))
            Mpv(self.sock).set("pause", True)  # one last progress save sees a still frame
            time.sleep(0.2)
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()

    def set_audio_delay(self, ms: int) -> None:
        if self.playing:
            Mpv(self.sock).set("audio-delay", ms / 1000)

    def set_show_gain(self, db: int) -> None:
        """The mixer's Show sound, on a show that's already playing."""
        if self.playing:
            Mpv(self.sock).set("af", show_gain_filter(db))

    def set_dim(self, dim: float, level: int) -> None:
        """Brightness changed: the controls script darkens the show (or stops darkening it) and shows the step."""
        if self.playing:
            Mpv(self.sock).message("backseat-dim", f"{dim:.2f}", str(level))

    def _start(self, args: list[str], title: str, track: bool) -> None:
        self.stop()
        try:
            self.sock.unlink()
        except OSError:
            pass
        cap_volume(self.cfg, self.settings.get()["maxVolume"])
        with self._lock:
            self._proc = self.launch(args)
            self._title = title
            proc = self._proc
        if track:
            threading.Thread(target=self._watch, args=(proc,), daemon=True).start()

    def _watch(self, proc) -> None:
        """Saves where the kid is every few seconds; a file that changes to the next one was watched to the end."""
        mpv = Mpv(self.sock)
        last: tuple[str, float, float] | None = None
        saved_at = 0.0
        while proc.poll() is None:
            time.sleep(self.poll_seconds)
            path = mpv.get("path")
            pos = mpv.get("time-pos")
            dur = mpv.get("duration")
            if not isinstance(path, str) or not isinstance(pos, (int, float)):
                continue
            item_id = Path(path).stem
            if last and last[0] != item_id:
                self.progress.save(last[0], last[2], last[2], watched=True)  # moved on to the next episode
                saved_at = 0.0
            last = (item_id, float(pos), float(dur or 0))
            # Every SAVE_EVERY seconds: the SD card wears with each write, and resuming steps back 5 s anyway.
            if time.monotonic() - saved_at >= SAVE_EVERY:
                self.progress.save(*last)
                saved_at = time.monotonic()
        if last:
            self.progress.save(*last)
        if last and self.on_end:
            finished = id(proc) not in self._stopped and played_to_end(last[1], last[2], self.poll_seconds)
            self._stopped.discard(id(proc))
            try:
                self.on_end(last[0], finished)
            except Exception:  # never take the player down over it
                log.exception("on_end failed")


SAVE_EVERY = 15.0  # seconds between saves of where a kid is in a show


def played_to_end(pos: float, dur: float, poll_seconds: float = 3.0) -> bool:
    """mpv quit by itself and the last position seen was at the end (✕ in the player quits early)."""
    return dur > 0 and (pos >= dur * 0.92 or dur - pos <= poll_seconds + 5)


def cap_volume(cfg: Config, percent: int) -> None:
    """The headphones sink never goes over the cap, whatever mpv's slider says (headphones also limit at 85 dB)."""
    if not cfg.audio_device.startswith("pipewire/"):
        return
    sink = cfg.audio_device.split("/", 1)[1]
    try:
        subprocess.run(["pactl", "set-sink-volume", sink, f"{percent}%"], capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.info("couldn't set the volume cap: %s", e)


def dvd_inserted(device: str) -> bool:
    """A disc is in the drive (udev knows), without spinning it up."""
    if not os.path.exists(device):
        return False
    try:
        out = subprocess.run(["udevadm", "info", "--query=property", f"--name={device}"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "ID_CDROM_MEDIA=1" in out
