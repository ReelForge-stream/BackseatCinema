"""The show picker's local web server: the touch screen (ui/) and its API. Listens on 127.0.0.1 only.

  GET  /                      the picker (ui/index.html)
  GET  /api/library           movies, shows with their episodes, "keep watching", is a DVD in
  POST /api/play {id, kid?}   play a movie, or an episode (and the rest of its show when turns are off); kid = who picked it
  POST /api/play-dvd          play the DVD
  POST /api/stop              stop playing
  GET  /api/status            what's playing, and whose turn it is (a show played to the end passes the turn)
  GET  /api/admin             grown-ups: settings, storage, last sync
  POST /api/admin/settings    {audioDelayMs, maxVolume, turns, phoneData, dataLimitGb, playWhileDownloading, allowPhoneData}
  POST /api/admin/sync        sync with ReelForge now (any network)
  GET  /api/audio             headphones: the transmitters, is the all-headphones output there
  POST /api/audio/test {id}   play a chime on one transmitter ("A", "B")
  POST /api/audio/restart     restart the sound system
  POST /api/audio/mixer {showDb?, outDb?: {A: 10}}  the sound mixer: extra gain, 0–30 dB in steps of 5
  GET  /api/display           screen brightness: {level 1–5, mode backlight|ddc|software, dim}
  POST /api/display {level}   set it (the sun button; the player's controls script calls this too)
  POST /api/system/reboot     restart the Pi
  POST /api/system/power-off  turn the Pi off (the ⏻ next to the lock, held 5 seconds)
  GET  /api/wifi              Wi-Fi: saved networks (home or hotspot), where the car is, phone data used today
  GET  /api/wifi/scan         networks nearby
  POST /api/wifi/add          {ssid, password, kind: home|hotspot}: save and join
  POST /api/wifi/forget       {ssid}
  POST /api/wifi/kind         {ssid, kind}
  GET  /stream/<id>.mp4       a show still downloading, for mpv (waits for the bytes that haven't come yet)
  GET  /posters/<id>.jpg      a poster

Car games (backseat/games.py, docs/CAR_GAMES.md):
  GET  /api/games                       the games on the player, who can play, games to keep playing
  POST /api/games/new                   {game, seats: [{kid} | {bot, level}], options} → a new game (its page url)
  GET  /api/games/match/<id>            a game being played: seats, options, the saved state
  POST /api/games/match/<id>/save       {state, turn}: after every move
  POST /api/games/match/<id>/finish     {places, stats?, endReason?, rounds?}: into the outbox for the game site
  POST /api/games/match/<id>/quit       stop without finishing (nothing is sent)
  GET  /api/admin/games                 grown-ups: paired?, games waiting to send, sent
  POST /api/admin/games/pair            {url, code}: pair with the game site (a code from its Family page)
  POST /api/admin/games/unpair
  GET  /games/<game>/<version>/<file>   a game's car build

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
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import __version__
from .audio import Audio, power_off, reboot
from .display import Display, clamp_level
from .config import Config, load
from .games import Games, PairError
from .kids import PALETTE, Kids, Turns
from .network import DataUsage, Networks, Wifi
from .player import MIN_RESUME, Player, Progress, Settings, dvd_inserted, gain_step
from .sync import CHUNK, Busy, ItemBusy, drive_missing, Library, Meter, Server, download, entry_for, norm_id, run_locked

log = logging.getLogger("backseat.web")

UI = Path(__file__).parent / "ui"
ID = re.compile(r"^[0-9a-f]{32}$")
STREAM_WAIT = 90.0  # seconds to wait for more of a show that's still downloading


def _sort_key(e: dict):
    return (e.get("season") if e.get("season") is not None else 999, e.get("episode") if e.get("episode") is not None else 999, e.get("title") or "")



def episode_name(e: dict) -> str:
    """An episode's own name. ReelForge titles episodes "Series S05E01 · Name"; the screen already shows the
    series and the number, so that part goes ("Phineas and Ferb S05E01 · Summer Block Buster" → "Summer Block Buster")."""
    title = (e.get("title") or "").strip()
    series = (e.get("seriesName") or "").strip()
    if series and title.lower().startswith(series.lower()):
        if " · " in title:
            return title.split(" · ", 1)[1].strip()
        rest = title[len(series):].strip()
        return "" if re.fullmatch(r"S\d+E\d+(-E?\d+)?", rest, re.I) else rest
    return title

class App:
    def __init__(self, cfg: Config, player: Player | None = None, dvd=dvd_inserted, audio: Audio | None = None, reboot=reboot, wifi: Wifi | None = None, power_off=power_off, display: Display | None = None):
        self.cfg = cfg
        self.lib = Library(cfg.media_dir)
        self.settings = Settings(cfg.media_dir / "settings.json")
        self.progress = Progress(cfg.media_dir / "progress.json")
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or cfg.media_dir)
        self.networks = Networks(cfg)
        self.wifi = wifi or Wifi(self.networks)
        self.usage = DataUsage(cfg.media_dir)
        # Where the car is and whether ReelForge answers; kept fresh by watch_network() (tests set it directly).
        self.net = {"where": "offline", "ssid": None, "reachable": False}
        self._jobs: dict[str, threading.Thread] = {}
        self.kids = Kids(cfg.media_dir / "kids.json")
        self.turns = Turns(cfg.media_dir / "turn.json")
        self.games = Games(cfg.media_dir, cfg.games_url)
        self.player = player or Player(cfg, self.settings, self.progress, runtime, on_end=self.on_end)
        self.dvd = dvd
        self.audio = audio or Audio(cfg, runtime)
        self.reboot = reboot
        self.power_off = power_off
        self.display = display or Display()
        self.player.script_opts = self.player_opts
        self._sync_thread: threading.Thread | None = None

    # ---------- the library, as the picker shows it ----------
    def entries(self) -> dict[str, dict]:
        """Shows that are really on the player (downloaded and complete)."""
        return {k: e for k, e in self.lib.entries().items() if self.lib.present(k, e)}

    def coming(self) -> dict[str, dict]:
        """Picks ReelForge has ready that aren't (fully) on the player yet, from the last manifest the sync saw."""
        try:
            data = json.loads((self.cfg.media_dir / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        here = self.entries()
        out = {}
        for item in data.get("items", []) if isinstance(data, dict) else []:
            try:
                item_id = norm_id(item["itemId"])
                int(item["sizeBytes"])
            except (KeyError, TypeError, ValueError):
                continue
            if item_id not in here and ID.match(item_id):
                out[item_id] = {**entry_for(item), "fileUrl": item.get("fileUrl"), "posterUrl": item.get("posterUrl")}
        return out

    def can_play_now(self, item: dict) -> tuple[bool, str | None]:
        """A show still coming can play while it downloads: ReelForge answers, it's switched on, and on phone data
        the rest of it fits in today's limit."""
        s = self.settings.get()
        if not self.net.get("reachable") or not s["playWhileDownloading"]:
            return False, "home"
        if self.net.get("where") == "away":
            need = int(item["sizeBytes"]) - self.lib.downloading(item["itemId"])
            if need > self.usage.left(s["dataLimitGb"]):
                return False, "data"
        return True, None

    def poster(self, item_id: str) -> str | None:
        return f"/posters/{item_id}.jpg" if self.lib.poster(item_id).exists() else None

    @staticmethod
    def now_info(e: dict) -> dict:
        """What the player's controls show for one file: the show, and "Episode 4 · Name" for an episode."""
        if e.get("kind") != "episode":
            return {"title": e.get("title") or "", "subtitle": ""}
        bits = [f"Episode {e['episode']}"] if e.get("episode") is not None else []
        name = episode_name(e)
        if name:
            bits.append(name)
        return {"title": e.get("seriesName") or name or "", "subtitle": " · ".join(bits)}

    def card(self, e: dict, prog: dict) -> dict:
        p = prog.get(e["itemId"]) or {}
        dur = float(p.get("dur") or e.get("durationSeconds") or 0)
        pos = float(p.get("pos") or 0)
        started = not p.get("watched") and pos >= MIN_RESUME
        return {
            "id": e["itemId"],
            "title": episode_name(e) if e.get("kind") == "episode" else (e.get("title") or ""),
            "season": e.get("season"),
            "episode": e.get("episode"),
            "minutes": round(float(e.get("durationSeconds") or 0) / 60),
            "progress": round(min(1.0, pos / dur), 3) if started and dur else 0,
            "watched": bool(p.get("watched")),
            "poster": self.poster(e["itemId"]),
            "at": float(p.get("at") or 0),
            "kids": sorted({k.lower() for k in e.get("kids") or [] if isinstance(k, str)}),
            "here": True,
        }

    def coming_card(self, e: dict, prog: dict) -> dict:
        c = self.card(e, prog)
        ok, why = self.can_play_now(e)
        size = int(e.get("sizeBytes") or 0)
        return {**c, "here": False, "pct": round(self.lib.downloading(e["itemId"]) / size, 3) if size else 0, "canPlay": ok, "why": why}

    def library(self) -> dict:
        entries = self.entries()
        coming = self.coming()
        prog = self.progress.all()
        movies, shows = [], {}
        for e in [*entries.values(), *coming.values()]:
            if e.get("kind") == "episode":
                key = e.get("seriesId") or e.get("seriesName") or e["itemId"]
                shows.setdefault(key, []).append(e)
            else:
                movies.append(self.card(e, prog) if e["itemId"] in entries else self.coming_card(e, prog))
        show_list = []
        for key, eps in shows.items():
            eps.sort(key=_sort_key)
            cards = [self.card(e, prog) if e["itemId"] in entries else self.coming_card(e, prog) for e in eps]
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
                "kids": sorted({k for c in cards for k in c["kids"]}),
            })
        movies.sort(key=lambda m: m["title"].lower())
        show_list.sort(key=lambda s: s["name"].lower())
        keep = [{"kind": "movie", "id": m["id"], "at": m["at"]} for m in movies if m["progress"] > 0]
        keep += [{"kind": "show", "id": s["id"], "at": s["at"]} for s in show_list if s["progress"] > 0]
        keep.sort(key=lambda k: -k["at"])
        roster = self.kids.roster({**coming, **entries})
        turn = self.turn_view(roster)
        return {
            "movies": movies, "shows": show_list, "keepWatching": keep[:8],
            "dvd": self.dvd(self.cfg.dvd_device), "playing": self.player.status(),
            "kids": roster, "turn": turn,
            "net": {**self.net, "coming": len(coming)},
            "driveMissing": drive_missing(self.cfg),
            "resume": self.resume_offer(keep, movies, show_list, turn),
        }

    def resume_offer(self, keep, movies, shows, turn) -> dict | None:
        """After a stop (the car turned off and on), offer what was playing: watched in the last 6 hours, not finished."""
        if not keep or keep[0]["at"] < time.time() - 6 * 3600:
            return None
        k = keep[0]
        if k["kind"] == "movie":
            m = next((m for m in movies if m["id"] == k["id"]), None)
            if not m or not (m["here"] or m.get("canPlay")):
                return None
            return {"id": m["id"], "title": m["title"], "label": f"{max(1, round(m['minutes'] * (1 - m['progress'])))} min left", "kid": turn.get("playing"), "at": k["at"]}
        s = next((s for s in shows if s["id"] == k["id"]), None)
        e = next((e for e in s["episodes"] if e["id"] == s["next"]), None) if s else None
        if not e or not (e["here"] or e.get("canPlay")):
            return None
        label = f"Episode {e['episode']}" if e.get("episode") is not None else e["title"]
        return {"id": e["id"], "title": s["name"], "label": label, "kid": turn.get("playing"), "at": k["at"]}

    # ---------- the network ----------
    def check_network(self) -> dict:
        cur = self.wifi.current()
        ssid = cur["ssid"] if cur else None
        where = self.networks.where(ssid)
        url = self.cfg.server_url if where == "home" else self.cfg.away_url if where == "away" else ""
        reachable = False
        if url:
            srv = Server(self.cfg, url)
            srv.timeout = 6
            try:
                with srv.open("/System/Info/Public"):
                    reachable = True
            except Exception:  # offline, or a hotspot without internet
                reachable = False
        self.net = {"where": where, "ssid": ssid, "reachable": reachable}
        return self.net

    # ---------- screen brightness ----------
    def display_view(self) -> dict:
        return self.display.view(self.settings.get()["brightness"])

    def set_brightness(self, level) -> dict:
        level = clamp_level(level)
        self.settings.update({"brightness": level})
        v = self.display.apply(level)
        self.player.set_dim(v["dim"], level)
        return v

    def player_opts(self) -> dict:
        """What the controls script needs for the sun button: the step, how dark to draw, where to ask."""
        v = self.display_view()
        return {"backseat-level": v["level"], "backseat-dim": f"{v['dim']:.2f}", "backseat-mode": v["mode"],
                "backseat-api": f"http://127.0.0.1:{self.cfg.web_port}"}

    # ---------- the sound mixer ----------
    def set_mixer(self, b: dict) -> dict:
        changes = {}
        if "showDb" in b:
            changes["mixShowDb"] = gain_step(b["showDb"])
        if isinstance(b.get("outDb"), dict):
            out = dict(self.settings.get()["mixOutDb"])
            for k, v in b["outDb"].items():
                k = str(k)[:1].upper()
                if k.isalpha():
                    out[k] = gain_step(v)
            changes["mixOutDb"] = out
        s = self.settings.update(changes)
        self.audio.apply_gains(s["mixOutDb"], force=True)
        self.player.set_show_gain(s["mixShowDb"])
        return self.audio_status()

    def start_hardware(self, every: float = 10.0) -> None:
        """At start: find out what the screen can do and set the saved brightness; then keep each transmitter at
        its mixer volume (a transmitter plugged in later gets it too)."""
        def screen():
            try:
                self.display.detect()
                self.display.apply(self.settings.get()["brightness"])
            except Exception as e:
                log.info("screen brightness: %s", e)

        def sound():
            while True:
                try:
                    self.audio.apply_gains(self.settings.get()["mixOutDb"])
                except Exception as e:
                    log.info("transmitter volume: %s", e)
                time.sleep(every)

        threading.Thread(target=screen, daemon=True).start()
        threading.Thread(target=sound, daemon=True).start()

    def watch_network(self, every: float = 30.0) -> None:
        def loop():
            while True:
                try:
                    self.check_network()
                except Exception as e:
                    log.info("network check: %s", e)
                time.sleep(every)

        threading.Thread(target=loop, daemon=True).start()

    def start_download(self, item: dict) -> None:
        """Download one show now, so it can play while it comes down (phone data counted on a hotspot)."""
        item_id = item["itemId"]
        job = self._jobs.get(item_id)
        if job and job.is_alive():
            return
        away = self.net.get("where") == "away"
        server = Server(self.cfg, self.cfg.away_url if away else None)
        meter = Meter(self.usage if away else None)
        manifest_item = {**item, "itemId": item_id}

        def run():
            try:
                download(server, self.lib, manifest_item, on_bytes=meter if away else None)
                self.lib.edit(lambda e: e.__setitem__(item_id, entry_for(manifest_item)))
            except ItemBusy:
                pass  # the sync is already bringing it down; the file still grows
            except Exception as e:
                log.warning("couldn't download %s: %s", item.get("title"), e)
            finally:
                meter.flush()

        job = threading.Thread(target=run, daemon=True)
        self._jobs[item_id] = job
        job.start()

    def stream_source(self, item_id: str) -> tuple[Path, int] | None:
        """The file to play for /stream/<id>: the finished file, or the part still coming down."""
        e = self.entries().get(item_id) or self.coming().get(item_id)
        if not e:
            return None
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            for p in (self.lib.video(item_id), self.lib.part(item_id)):
                if p.exists():
                    return p, int(e["sizeBytes"])
            time.sleep(0.2)
        return None

    # ---------- whose turn ----------
    def turn_view(self, roster: list[dict] | None = None) -> dict:
        roster = self.kids.roster(self.entries()) if roster is None else roster
        on = self.settings.get()["turns"] and len(roster) >= 2
        return {"enabled": on, **self.turns.view([k["id"] for k in roster])}

    def status(self) -> dict:
        return {**self.player.status(), "turn": self.turn_view()}

    def next_episode(self, item_id: str) -> dict | None:
        entries = self.entries()
        e = entries.get(item_id)
        if not e or e.get("kind") != "episode":
            return None
        key = e.get("seriesId") or e.get("seriesName")
        eps = sorted((x for x in entries.values() if x.get("kind") == "episode" and (x.get("seriesId") or x.get("seriesName")) == key), key=_sort_key)
        ids = [x["itemId"] for x in eps]
        i = ids.index(item_id)
        if i + 1 >= len(eps):
            return None
        n = eps[i + 1]
        label = f"Episode {n['episode']}" if n.get("episode") is not None else (n.get("title") or "the next one")
        return {"id": n["itemId"], "show": n.get("seriesName") or "", "label": label}

    def on_end(self, item_id: str, finished: bool) -> None:
        """The player stopped. Played to the end with turns on: the next kid picks."""
        if not finished or not self.turn_view()["enabled"]:
            return
        roster = self.kids.roster(self.entries())
        e = self.entries().get(item_id) or {}
        title = e.get("seriesName") or e.get("title") or ""
        self.turns.finished([k["id"] for k in roster], title, self.next_episode(item_id), episode=e.get("kind") == "episode")

    # ---------- playing ----------
    def play(self, item_id: str, kid: str | None = None) -> dict:
        """kid: who picked it (their turn), or None when watching together."""
        entries = self.entries()
        e = entries.get(item_id)
        if not e:
            return self.play_coming(item_id, kid)
        files, title = [self.lib.video(item_id)], e.get("title") or ""
        turns = self.turn_view()["enabled"]
        if e.get("kind") == "episode":
            key = e.get("seriesId") or e.get("seriesName")
            eps = sorted((x for x in entries.values() if x.get("kind") == "episode" and (x.get("seriesId") or x.get("seriesName")) == key), key=_sort_key)
            ids = [x["itemId"] for x in eps]
            # With turns on, one episode at a time: when it ends, the next kid picks (or everyone watches the next one).
            chosen = ids[ids.index(item_id):][: 1 if turns else None]
            files = [self.lib.video(i) for i in chosen]
            info = [self.now_info(entries[i]) for i in chosen]
            title = e.get("seriesName") or title
        else:
            info = [self.now_info(e)]
        start = self.progress.resume_at(item_id)
        self.turns.started(kid if isinstance(kid, str) and kid in {k["id"] for k in self.kids.roster(entries)} else None)
        self.player.play(files, start, title, info)
        return {"playing": True, "title": title, "resumed": start > 0}

    def play_coming(self, item_id: str, kid: str | None) -> dict:
        item = self.coming().get(item_id)
        if not item:
            raise LookupError("That show isn't on the player any more.")
        ok, why = self.can_play_now(item)
        if not ok:
            raise LookupError("There isn't enough phone data left today. That one comes when you're home." if why == "data"
                              else "That one comes next time the car is home.")
        self.start_download(item)
        title = item.get("seriesName") or item.get("title") or ""
        self.turns.started(kid if isinstance(kid, str) and kid in {k["id"] for k in self.kids.roster({**self.coming(), **self.entries()})} else None)
        self.player.play([f"http://127.0.0.1:{self.cfg.web_port}/stream/{item_id}.mp4"], self.progress.resume_at(item_id), title, [self.now_info(item)])
        return {"playing": True, "title": title, "resumed": False, "streaming": True}

    # ---------- Wi-Fi ----------
    def wifi_status(self) -> dict:
        s = self.settings.get()
        return {
            **self.wifi.status(), "net": self.net, "awayAddress": bool(self.cfg.away_url),
            "usedBytes": self.usage.used(),
            "settings": {k: s[k] for k in ("phoneData", "dataLimitGb", "playWhileDownloading", "phoneDataOkUntil")},
        }

    def wifi_changed(self) -> None:
        threading.Thread(target=self.check_network, daemon=True).start()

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
            "net": self.net,
            "phoneBytesToday": self.usage.used(),
        }

    # ---------- car games ----------
    def roster(self) -> list[dict]:
        """Kids for games: everyone with shows on the player, then any other kid Family Hub has named."""
        out = self.kids.roster({**self.coming(), **self.entries()})
        have = {k["id"] for k in out}
        for k in self.kids.saved():
            if k["id"] not in have and k.get("name"):
                out.append({"id": k["id"], "name": k["name"], "color": k.get("color") or PALETTE[len(out) % len(PALETTE)]})
        return out

    def games_view(self) -> dict:
        return self.games.view(self.roster())

    def new_game(self, b: dict) -> dict:
        return self.games.new_match(str(b.get("game", "")), b.get("seats"), b.get("options"), self.games.players(self.roster()))

    def games_admin(self) -> dict:
        return {**self.games.admin(), "carName": self.cfg.player_name, "syncing": bool(self._sync_thread and self._sync_thread.is_alive())}

    # ---------- headphones ----------
    def audio_status(self) -> dict:
        return {**self.audio.status(), "settings": self.settings.get()}

    def restart_sound(self) -> dict:
        r = self.audio.restart(self.settings.get()["maxVolume"])
        self.audio.apply_gains(self.settings.get()["mixOutDb"], force=True)
        return r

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

        def send_file(self, path: Path, cache: str, etag: bool = False) -> None:
            tag = None
            if etag:  # revalidate: after an update the screen gets the new code at once, not an hour later
                st = path.stat()
                tag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
                if self.headers.get("If-None-Match") == tag:
                    self.send_response(304)
                    self.send_header("ETag", tag)
                    self.send_header("Cache-Control", cache)
                    self.end_headers()
                    return
            data = path.read_bytes()
            self.send_response(200)
            if tag:
                self.send_header("ETag", tag)
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache)
            self.end_headers()
            self.wfile.write(data)

        def body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            # A saved game can be big; everything else is small.
            if n > (600_000 if urlparse(self.path).path.startswith("/api/games/") else 10_000):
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
                    return self.send_json(app.status())
                if path == "/api/admin":
                    return self.send_json(app.admin())
                if path == "/api/audio":
                    return self.send_json(app.audio_status())
                if path == "/api/display":
                    return self.send_json(app.display_view())
                if path == "/api/games":
                    return self.send_json(app.games_view())
                if path == "/api/admin/games":
                    return self.send_json(app.games_admin())
                m = re.fullmatch(r"/api/games/match/([a-z0-9]{16,40})", path)
                if m:
                    try:
                        return self.send_json(app.games.public(app.games.match(m.group(1))))
                    except LookupError as e:
                        return self.send_json({"error": str(e)}, 404)
                m = re.fullmatch(r"/games/([a-z0-9-]+)/([A-Za-z0-9._-]+)/(.+)", path)
                if m:
                    p = app.games.file(m.group(1), m.group(2), m.group(3))
                    # A version's files never change, so the browser may keep them.
                    return self.send_file(p, "max-age=86400") if p else self.send_json({"error": "not found"}, 404)
                if path == "/api/wifi":
                    return self.send_json(app.wifi_status())
                if path == "/api/wifi/scan":
                    try:
                        return self.send_json({"networks": app.wifi.scan()})
                    except Exception as e:
                        return self.send_json({"error": f"Couldn't look for networks: {e}"}, 503)
                m = re.fullmatch(r"/stream/([0-9a-f]{32})\.mp4", path)
                if m:
                    return self.stream(m.group(1))
                m = re.fullmatch(r"/posters/([0-9a-f]{32})\.jpg", path)
                if m:
                    p = app.lib.poster(m.group(1))
                    return self.send_file(p, "max-age=86400") if p.exists() else self.send_json({"error": "no poster"}, 404)
                if path in ("/", "/index.html"):
                    return self.send_file(UI / "index.html", "no-store")
                if path.startswith("/ui/"):
                    p = (UI / path[4:]).resolve()
                    if UI.resolve() in p.parents and p.is_file():
                        return self.send_file(p, "no-cache", etag=True)
                self.send_json({"error": "not found"}, 404)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def stream(self, item_id: str) -> None:
            """A show as it downloads: answers with its full size, and waits for bytes that haven't come yet."""
            src = app.stream_source(item_id)
            if not src:
                return self.send_json({"error": "not here"}, 404)
            path, size = src
            start = 0
            rng = re.fullmatch(r"bytes=(\d+)-\d*", self.headers.get("Range") or "")
            if rng:
                start = int(rng.group(1))
                if start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
            self.send_response(206 if rng else 200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(size - start))
            if rng:
                self.send_header("Content-Range", f"bytes {start}-{size - 1}/{size}")
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start)
                pos, idle = start, 0.0
                while pos < size:
                    block = f.read(min(CHUNK, size - pos))
                    if block:
                        self.wfile.write(block)
                        pos += len(block)
                        idle = 0.0
                    elif idle > STREAM_WAIT:
                        break  # the download stopped (signal lost): mpv stops; the show resumes later
                    else:
                        time.sleep(0.25)
                        idle += 0.25

        def do_POST(self):
            path = urlparse(self.path).path
            try:
                b = self.body()
                if path == "/api/play":
                    item_id = str(b.get("id", "")).replace("-", "").lower()
                    if not ID.match(item_id):
                        return self.send_json({"error": "not a show"}, 400)
                    kid = b.get("kid")
                    return self.send_json(app.play(item_id, kid.lower() if isinstance(kid, str) else None))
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
                    if isinstance(b.get("turns"), bool):
                        changes["turns"] = b["turns"]
                    if b.get("phoneData") in ("auto", "ask", "never"):
                        changes["phoneData"] = b["phoneData"]
                    if isinstance(b.get("dataLimitGb"), (int, float)):
                        changes["dataLimitGb"] = int(b["dataLimitGb"])
                    if isinstance(b.get("playWhileDownloading"), bool):
                        changes["playWhileDownloading"] = b["playWhileDownloading"]
                    if isinstance(b.get("allowPhoneData"), bool):  # "Ask first": yes for this trip (12 hours)
                        changes["phoneDataOkUntil"] = time.time() + 12 * 3600 if b["allowPhoneData"] else 0
                    s = app.settings.update(changes)
                    app.player.set_audio_delay(s["audioDelayMs"])
                    return self.send_json(s)
                if path == "/api/admin/sync":
                    return self.send_json({"started": app.sync_now()})
                if path == "/api/games/new":
                    return self.send_json(app.new_game(b))
                m = re.fullmatch(r"/api/games/match/([a-z0-9]{16,40})/(save|finish|quit)", path)
                if m:
                    mid, act = m.groups()
                    if act == "save":
                        return self.send_json(app.games.save(mid, b.get("state"), b.get("turn")))
                    if act == "finish":
                        out = app.games.finish(mid, b)
                        if app.net.get("reachable") or app.net.get("where") == "home":
                            app.sync_now()  # online already: send it now
                        return self.send_json(out)
                    app.games.quit(mid)
                    return self.send_json({"quit": True})
                if path == "/api/admin/games/pair":
                    try:
                        out = app.games.pair(str(b.get("url", ""))[:200], str(b.get("code", ""))[:20], app.cfg.player_name)
                    except PairError as e:
                        return self.send_json({"error": str(e)}, 400)
                    app.sync_now()  # bring the games down now
                    return self.send_json(out)
                if path == "/api/admin/games/unpair":
                    app.games.unpair()
                    return self.send_json(app.games.pairing_view())
                if path == "/api/wifi/add":
                    app.wifi.add(str(b.get("ssid", ""))[:32], str(b.get("password", "")), str(b.get("kind", "")))
                    app.wifi_changed()
                    return self.send_json(app.wifi_status())
                if path == "/api/wifi/forget":
                    app.wifi.forget(str(b.get("ssid", ""))[:32])
                    app.wifi_changed()
                    return self.send_json(app.wifi_status())
                if path == "/api/wifi/kind":
                    if b.get("kind") not in ("home", "hotspot"):
                        return self.send_json({"error": "kind is home or hotspot"}, 400)
                    app.networks.set(str(b.get("ssid", ""))[:32], b["kind"])
                    app.wifi_changed()
                    return self.send_json(app.wifi_status())
                if path == "/api/audio/test":
                    return self.send_json(app.audio.test(str(b.get("id", ""))[:2].upper()))
                if path == "/api/audio/restart":
                    return self.send_json(app.restart_sound())
                if path == "/api/audio/mixer":
                    return self.send_json(app.set_mixer(b))
                if path == "/api/display":
                    return self.send_json(app.set_brightness(b.get("level")))
                if path == "/api/system/reboot":
                    app.player.stop()  # where they were is saved
                    app.reboot()
                    return self.send_json({"restarting": True})
                if path == "/api/system/power-off":
                    # Stop the show first, so where they were is saved.
                    app.player.stop()
                    app.power_off()
                    return self.send_json({"poweringOff": True})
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
    app = App(cfg)
    app.watch_network()
    app.start_hardware()
    httpd = serve(app, cfg.web_port)
    log.info("show picker on http://127.0.0.1:%d", cfg.web_port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
