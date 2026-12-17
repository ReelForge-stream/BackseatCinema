"""The show picker's local web server: the touch screen (ui/) and its API. Listens on 127.0.0.1 only.

  GET  /                      the picker (ui/index.html)
  GET  /api/library           movies, shows with their episodes, "keep watching", is a DVD in
  POST /api/play {id}         play a movie, or an episode and then the rest of its show
  POST /api/play-dvd          play the DVD
  POST /api/stop              stop playing
  GET  /api/status            what's playing
  GET  /api/admin             grown-ups: settings, storage, last sync
  POST /api/admin/settings    {audioDelayMs, maxVolume}
  POST /api/admin/sync        sync with ReelForge now (any network)
  GET  /api/audio             headphones: the transmitters, is the all-headphones output there
  POST /api/audio/test {id}   play a chime on one transmitter ("A", "B")
  POST /api/audio/restart     restart the sound system
  POST /api/system/reboot     restart the Pi
  GET  /posters/<id>.jpg      a poster

Run by the kiosk session (bin/backseat-session) so mpv opens on the same screen.
"""

from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import os
import re
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import __version__
from .audio import Audio, reboot
from .config import Config, load
from .player import MIN_RESUME, Player, Progress, Settings, dvd_inserted
from .sync import Busy, Library, run_locked

log = logging.getLogger("backseat.web")

UI = Path(__file__).parent / "ui"
ID = re.compile(r"^[0-9a-f]{32}$")


def _sort_key(e: dict):
    return (e.get("season") if e.get("season") is not None else 999, e.get("episode") if e.get("episode") is not None else 999, e.get("title") or "")


class App:
    def __init__(self, cfg: Config, player: Player | None = None, dvd=dvd_inserted, audio: Audio | None = None, reboot=reboot):
        self.cfg = cfg
        self.lib = Library(cfg.media_dir)
        self.settings = Settings(cfg.media_dir / "settings.json")
        self.progress = Progress(cfg.media_dir / "progress.json")
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or cfg.media_dir)
        self.player = player or Player(cfg, self.settings, self.progress, runtime)
        self.dvd = dvd
        self.audio = audio or Audio(cfg, runtime)
        self.reboot = reboot
        self._sync_thread: threading.Thread | None = None

    # ---------- the library, as the picker shows it ----------
    def entries(self) -> dict[str, dict]:
        """Shows that are really on the player (downloaded and complete)."""
        return {k: e for k, e in self.lib.entries().items() if self.lib.present(k, e)}

    def poster(self, item_id: str) -> str | None:
        return f"/posters/{item_id}.jpg" if self.lib.poster(item_id).exists() else None

    def card(self, e: dict, prog: dict) -> dict:
        p = prog.get(e["itemId"]) or {}
        dur = float(p.get("dur") or e.get("durationSeconds") or 0)
        pos = float(p.get("pos") or 0)
        started = not p.get("watched") and pos >= MIN_RESUME
        return {
            "id": e["itemId"],
            "title": e.get("title") or "",
            "season": e.get("season"),
            "episode": e.get("episode"),
            "minutes": round(float(e.get("durationSeconds") or 0) / 60),
            "progress": round(min(1.0, pos / dur), 3) if started and dur else 0,
            "watched": bool(p.get("watched")),
            "poster": self.poster(e["itemId"]),
            "at": float(p.get("at") or 0),
        }

    def library(self) -> dict:
        entries = self.entries()
        prog = self.progress.all()
        movies, shows = [], {}
        for e in entries.values():
            if e.get("kind") == "episode":
                key = e.get("seriesId") or e.get("seriesName") or e["itemId"]
                shows.setdefault(key, []).append(e)
            else:
                movies.append(self.card(e, prog))
        show_list = []
        for key, eps in shows.items():
            eps.sort(key=_sort_key)
            cards = [self.card(e, prog) for e in eps]
            # Next up: one in progress, else the first not watched after the last one watched, else the first.
            in_progress = [c for c in cards if c["progress"] > 0]
            last_watched = max((i for i, c in enumerate(cards) if c["watched"]), default=-1)
            nxt = in_progress[0] if in_progress else next((c for c in cards[last_watched + 1:]), cards[0])
            show_list.append({
                "id": str(key).replace("-", "").lower(),
                "name": eps[0].get("seriesName") or eps[0].get("title") or "",
                "poster": next((c["poster"] for c in cards if c["poster"]), None),
                "episodes": cards,
                "next": nxt["id"],
                "progress": nxt["progress"],
                "at": max(c["at"] for c in cards),
            })
        movies.sort(key=lambda m: m["title"].lower())
        show_list.sort(key=lambda s: s["name"].lower())
        keep = [{"kind": "movie", "id": m["id"], "at": m["at"]} for m in movies if m["progress"] > 0]
        keep += [{"kind": "show", "id": s["id"], "at": s["at"]} for s in show_list if s["progress"] > 0]
        keep.sort(key=lambda k: -k["at"])
        return {"movies": movies, "shows": show_list, "keepWatching": keep[:8], "dvd": self.dvd(self.cfg.dvd_device), "playing": self.player.status()}

    # ---------- playing ----------
    def play(self, item_id: str) -> dict:
        entries = self.entries()
        e = entries.get(item_id)
        if not e:
            raise LookupError("That show isn't on the player any more.")
        files, title = [self.lib.video(item_id)], e.get("title") or ""
        if e.get("kind") == "episode":
            key = e.get("seriesId") or e.get("seriesName")
            eps = sorted((x for x in entries.values() if x.get("kind") == "episode" and (x.get("seriesId") or x.get("seriesName")) == key), key=_sort_key)
            ids = [x["itemId"] for x in eps]
            files = [self.lib.video(i) for i in ids[ids.index(item_id):]]
            title = e.get("seriesName") or title
        start = self.progress.resume_at(item_id)
        self.player.play(files, start, title)
        return {"playing": True, "title": title, "resumed": start > 0}

    # ---------- grown-ups ----------
    def admin(self) -> dict:
        usage = shutil.disk_usage(self.cfg.media_dir)
        entries = self.entries()
        try:
            last = json.loads((self.cfg.media_dir / "sync-status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            last = None
        return {
            "version": __version__,
            "name": self.cfg.player_name,
            "settings": self.settings.get(),
            "shows": len(entries),
            "usedBytes": sum(int(e.get("sizeBytes") or 0) for e in entries.values()),
            "freeBytes": usage.free,
            "totalBytes": usage.total,
            "lastSync": last,
            "syncing": bool(self._sync_thread and self._sync_thread.is_alive()),
            "audio": self.audio.status(),
        }

    # ---------- headphones ----------
    def audio_status(self) -> dict:
        return {**self.audio.status(), "settings": self.settings.get()}

    def restart_sound(self) -> dict:
        return self.audio.restart(self.settings.get()["maxVolume"])

    def sync_now(self) -> bool:
        if self._sync_thread and self._sync_thread.is_alive():
            return False

        def run():
            try:
                run_locked(self.cfg, check_ssid=False)
            except Busy:
                pass
            except Exception as e:  # recorded in sync-status.json by run_locked
                log.info("sync: %s", e)

        self._sync_thread = threading.Thread(target=run, daemon=True)
        self._sync_thread.start()
        return True


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"BackseatCinema/{__version__}"

        def log_message(self, fmt, *args):
            log.debug(fmt, *args)

        def send_json(self, data, status: int = 200) -> None:
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def send_file(self, path: Path, cache: str) -> None:
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache)
            self.end_headers()
            self.wfile.write(data)

        def body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 10_000:
                raise ValueError("too big")
            data = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(data, dict):
                raise ValueError("expected an object")
            return data

        def do_GET(self):
            path = urlparse(self.path).path
            try:
                if path == "/api/library":
                    return self.send_json(app.library())
                if path == "/api/status":
                    return self.send_json(app.player.status())
                if path == "/api/admin":
                    return self.send_json(app.admin())
                if path == "/api/audio":
                    return self.send_json(app.audio_status())
                m = re.fullmatch(r"/posters/([0-9a-f]{32})\.jpg", path)
                if m:
                    p = app.lib.poster(m.group(1))
                    return self.send_file(p, "max-age=86400") if p.exists() else self.send_json({"error": "no poster"}, 404)
                if path in ("/", "/index.html"):
                    return self.send_file(UI / "index.html", "no-store")
                if path.startswith("/ui/"):
                    p = (UI / path[4:]).resolve()
                    if UI.resolve() in p.parents and p.is_file():
                        return self.send_file(p, "max-age=3600")
                self.send_json({"error": "not found"}, 404)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_POST(self):
            path = urlparse(self.path).path
            try:
                b = self.body()
                if path == "/api/play":
                    item_id = str(b.get("id", "")).replace("-", "").lower()
                    if not ID.match(item_id):
                        return self.send_json({"error": "not a show"}, 400)
                    return self.send_json(app.play(item_id))
                if path == "/api/play-dvd":
                    if not app.dvd(app.cfg.dvd_device):
                        return self.send_json({"error": "There's no DVD in the drive."}, 409)
                    app.player.play_dvd()
                    return self.send_json({"playing": True, "title": "DVD"})
                if path == "/api/stop":
                    app.player.stop()
                    return self.send_json({"playing": False})
                if path == "/api/admin/settings":
                    changes = {}
                    if isinstance(b.get("audioDelayMs"), (int, float)):
                        changes["audioDelayMs"] = int(b["audioDelayMs"])
                    if isinstance(b.get("maxVolume"), (int, float)):
                        changes["maxVolume"] = int(b["maxVolume"])
                    s = app.settings.update(changes)
                    app.player.set_audio_delay(s["audioDelayMs"])
                    return self.send_json(s)
                if path == "/api/admin/sync":
                    return self.send_json({"started": app.sync_now()})
                if path == "/api/audio/test":
                    return self.send_json(app.audio.test(str(b.get("id", ""))[:2].upper()))
                if path == "/api/audio/restart":
                    return self.send_json(app.restart_sound())
                if path == "/api/system/reboot":
                    app.reboot()
                    return self.send_json({"restarting": True})
                self.send_json({"error": "not found"}, 404)
            except LookupError as e:
                self.send_json({"error": str(e)}, 404)
            except ValueError as e:
                self.send_json({"error": f"bad request: {e}"}, 400)
            except RuntimeError as e:
                self.send_json({"error": str(e)}, 503)
            except (BrokenPipeError, ConnectionResetError):
                pass

    return Handler


def serve(app: App, port: int) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    httpd.daemon_threads = True
    return httpd


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="backseat-web", description="Backseat Cinema's show picker (local web server).")
    p.add_argument("--config", type=Path, default=None)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stdout)
    cfg = load(args.config) if args.config else load()
    httpd = serve(App(cfg), cfg.web_port)
    log.info("show picker on http://127.0.0.1:%d", cfg.web_port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
