"""Car games: turn-based family games the kids play on the touch screen, with no internet.

The games come from the family's game site (the Family Game Launcher) at home, and finished games go back to it
the next time the car has internet, so the kids get XP, badges and history there (car games never change ranks).

Everything lives on the shows' drive, in <media_dir>/games/:

  pairing.json             the game site's address and this car's token (set once with a code from the site's
                           Family page; readable by the player's user only)
  catalog.json             the games the site gave this car, and the family's players
  <game>/<version>/...     each game's car build (index.html, rules.js, ...), checked against its SHA-256
  saves/<match>.json       games being played: saved after every move, so turning the car off loses nothing
  outbox/<match>.json      finished games waiting for internet
  sent.json                the last finished games the site took, for the grown-ups screen
  status.json              how the last games sync went

A game page is served at /games/<game>/<version>/ and talks to this server through /ui/car-sdk.js
(see docs/CAR_GAMES.md). Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .sync import write_json

log = logging.getLogger("backseat.games")

GAME_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MATCH_ID = re.compile(r"^[a-z0-9]{16,40}$")
FILE_PATH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*$")
SHA = re.compile(r"^[0-9a-f]{64}$")
MAX_SEATS = 6
MAX_STATE = 512 * 1024        # one saved game
MAX_FILE = 20 * 1024 * 1024   # one file of a game build
KEEP_SENT = 20
RESUME_DAYS = 3               # "Keep playing?" offers a game saved in the last few days
BOT_LEVELS = ("easy", "normal", "hard")


class PairError(Exception):
    """Pairing didn't work; the message is for the grown-ups screen."""


def _now() -> float:
    return time.time()


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def _read(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _clean_text(s, n: int = 60) -> str:
    return "".join(c for c in str(s or "") if c.isprintable()).strip()[:n]


def _clean_url(url: str) -> str | None:
    u = str(url or "").strip().rstrip("/")
    if u and "://" not in u:
        u = "https://" + u
    p = urllib.parse.urlparse(u)
    if p.scheme not in ("http", "https") or not p.netloc or p.username or p.password:
        return None
    return f"{p.scheme}://{p.netloc}{p.path.rstrip('/')}"


class Site:
    """The game site's car API (docs/CAR_GAMES.md in the launcher). Bearer token after pairing."""

    def __init__(self, url: str, token: str | None = None, timeout: float = 20.0):
        self.base = url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def open(self, path: str, body: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        h = {"Accept": "application/json", "User-Agent": "BackseatCinema-games"}
        if data is not None:
            h["Content-Type"] = "application/json"
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(self.base + path, data=data, method="POST" if data is not None else "GET", headers=h)
        return urllib.request.urlopen(req, timeout=self.timeout)

    def json(self, path: str, body: dict | None = None) -> dict:
        with self.open(path, body) as r:
            return json.load(r)

    def pair(self, code: str, name: str) -> dict:
        return self.json("/api/car/pair", {"code": code, "name": name})

    def catalog(self) -> dict:
        return self.json("/api/car/catalog")

    def file(self, game: str, version: str, path: str):
        return self.open(f"/api/car/files/{game}/{urllib.parse.quote(version)}/{urllib.parse.quote(path)}")

    def result(self, result: dict) -> dict:
        return self.json("/api/car/results", result)


def _error_text(e: Exception) -> str:
    if isinstance(e, urllib.error.HTTPError):
        try:
            msg = json.loads(e.read() or b"{}").get("error")
        except (ValueError, AttributeError):
            msg = None
        return msg or f"the game site said {e.code}"
    if isinstance(e, urllib.error.URLError):
        return f"couldn't reach the game site ({e.reason})"
    return str(e) or e.__class__.__name__


class Games:
    def __init__(self, media_dir: Path, site_url: str = "", site_factory=Site):
        self.root = media_dir / "games"
        self.default_url = site_url
        self.site_factory = site_factory
        self._lock = threading.RLock()

    # ---------- folders ----------
    @property
    def saves(self) -> Path:
        return self.root / "saves"

    @property
    def outbox_dir(self) -> Path:
        return self.root / "outbox"

    def _ensure(self) -> None:
        for d in (self.root, self.saves, self.outbox_dir):
            d.mkdir(parents=True, exist_ok=True)

    # ---------- pairing ----------
    def pairing(self) -> dict | None:
        p = _read(self.root / "pairing.json")
        return p if isinstance(p, dict) and p.get("token") and p.get("url") else None

    def pair(self, url: str, code: str, name: str) -> dict:
        base = _clean_url(url or self.default_url)
        if not base:
            raise PairError("Type the game site’s address, like games.example.com")
        code = re.sub(r"[\s-]", "", str(code or "")).upper()
        if not re.fullmatch(r"[A-Z0-9]{6,10}", code):
            raise PairError("The code is 6 letters and numbers, from the game site’s Family page.")
        try:
            got = self.site_factory(base).pair(code, _clean_text(name, 40) or "Car")
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise PairError(f"That didn’t work: {_error_text(e)}") from None
        if not isinstance(got, dict) or not isinstance(got.get("token"), str):
            raise PairError("The game site gave an answer this player doesn’t understand.")
        self._ensure()
        p = {"url": base, "token": got["token"], "carId": got.get("carId"), "family": _clean_text((got.get("family") or {}).get("name")), "pairedAt": _now()}
        path = self.root / "pairing.json"
        write_json(path, p)
        os.chmod(path, 0o600)
        return self.pairing_view()

    def unpair(self) -> None:
        (self.root / "pairing.json").unlink(missing_ok=True)

    def pairing_view(self) -> dict:
        p = self.pairing()
        return {"paired": bool(p), "url": (p or {}).get("url") or self.default_url, "family": (p or {}).get("family") or ""}

    # ---------- the catalog: which games are on the player ----------
    def catalog(self) -> dict:
        c = _read(self.root / "catalog.json", {})
        return c if isinstance(c, dict) else {}

    def game_dir(self, game: str, version: str) -> Path:
        return self.root / game / version

    def installed(self) -> list[dict]:
        """Games that are really here (every file downloaded), as the Games tab shows them."""
        out = []
        for g in self.catalog().get("games") or []:
            if not isinstance(g, dict) or not GAME_ID.match(str(g.get("id"))) or not VERSION.match(str(g.get("version"))):
                continue
            if not (self.game_dir(g["id"], g["version"]) / "index.html").is_file():
                continue
            out.append({
                "id": g["id"], "name": _clean_text(g.get("name")) or g["id"], "version": g["version"],
                "blurb": _clean_text(g.get("blurb"), 120), "color": g.get("color") if re.fullmatch(r"#[0-9a-fA-F]{6}", str(g.get("color"))) else "#4cc2ff",
                "icon": f"/games/{g['id']}/{g['version']}/{g['icon']}" if FILE_PATH.match(str(g.get("icon") or "")) else None,
                "minPlayers": max(1, int(g.get("minPlayers") or 2)), "maxPlayers": min(MAX_SEATS, int(g.get("maxPlayers") or 4)),
                "bots": bool(g.get("bots", True)), "minutes": int(g.get("minutes") or 0),
            })
        return out

    def game(self, game_id: str) -> dict | None:
        return next((g for g in self.installed() if g["id"] == game_id), None)

    # ---------- who can play ----------
    def players(self, roster: list[dict]) -> list[dict]:
        """The kids in the car (names and colours from Family Hub), matched to the family's players on the game site
        by their Family Hub id, else by name. Players the site knows who aren't in the car roster can play too."""
        site = [p for p in self.catalog().get("players") or [] if isinstance(p, dict) and p.get("id") is not None]
        by_hub = {str(p.get("hubUserId")).lower(): p for p in site if p.get("hubUserId")}
        by_name = {_clean_text(p.get("name")).lower(): p for p in site}
        out, used = [], set()
        for k in roster:
            p = by_hub.get(k["id"]) or by_name.get((k.get("name") or "").lower())
            if p and p["id"] in used:
                p = None
            if p:
                used.add(p["id"])
            out.append({"id": k["id"], "name": k["name"], "color": k["color"], "playerId": p["id"] if p else None})
        for p in site:
            if p["id"] in used:
                continue
            out.append({"id": f"p{p['id']}", "name": _clean_text(p.get("name")) or "Player", "color": p.get("color") or "#4cc2ff", "playerId": p["id"]})
        return out

    # ---------- matches ----------
    def _save_path(self, match_id: str) -> Path:
        if not MATCH_ID.match(match_id):
            raise LookupError("No such game.")
        return self.saves / f"{match_id}.json"

    def new_match(self, game_id: str, seats: list, options: dict | None, players: list[dict]) -> dict:
        g = self.game(str(game_id))
        if not g:
            raise LookupError("That game isn’t in the car yet. It comes next time the car is home.")
        if not isinstance(seats, list) or not seats or len(seats) > g["maxPlayers"]:
            raise ValueError(f"{g['name']} is for {g['minPlayers']} to {g['maxPlayers']} players")
        known = {p["id"]: p for p in players}
        out, kids = [], set()
        for i, s in enumerate(seats):
            if not isinstance(s, dict):
                raise ValueError("bad seat")
            if s.get("bot"):
                level = s.get("level") if s.get("level") in BOT_LEVELS else "normal"
                out.append({"seat": i, "bot": True, "level": level, "name": _clean_text(s.get("name"), 20) or f"Robot {i + 1}", "color": "#9aa0d6"})
                continue
            p = known.get(str(s.get("kid")))
            if not p or p["id"] in kids:
                raise ValueError("pick each player once")
            kids.add(p["id"])
            out.append({"seat": i, "bot": False, "kid": p["id"], "playerId": p.get("playerId"), "name": p["name"], "color": p["color"]})
        if not kids:
            raise ValueError("at least one kid plays")
        if len(out) < g["minPlayers"]:
            raise ValueError(f"{g['name']} needs at least {g['minPlayers']} players")
        opts = options if isinstance(options, dict) and len(json.dumps(options)) < 2000 else {}
        match = {
            "matchId": secrets.token_hex(12), "game": g["id"], "gameName": g["name"], "version": g["version"],
            "seats": out, "options": opts, "startedAt": _now(), "updatedAt": _now(), "moves": 0, "state": None, "turn": None,
        }
        self._ensure()
        write_json(self._save_path(match["matchId"]), match)
        return self.public(match)

    @staticmethod
    def public(m: dict) -> dict:
        return {k: m.get(k) for k in ("matchId", "game", "gameName", "version", "seats", "options", "startedAt", "updatedAt", "moves", "state", "turn")} | \
            {"url": f"/games/{m['game']}/{m['version']}/index.html?match={m['matchId']}"}

    def match(self, match_id: str) -> dict:
        m = _read(self._save_path(match_id))
        if not isinstance(m, dict):
            raise LookupError("That game isn’t saved any more.")
        return m

    def save(self, match_id: str, state, turn=None) -> dict:
        """After every move. turn: what the Games tab shows ("Milo's turn · round 7")."""
        if len(json.dumps(state)) > MAX_STATE:
            raise ValueError("saved game too big")
        with self._lock:
            m = self.match(match_id)
            m["state"] = state
            m["turn"] = _clean_text(turn, 80) if turn else None
            m["moves"] = int(m.get("moves") or 0) + 1
            m["updatedAt"] = _now()
            write_json(self._save_path(match_id), m)
        return {"saved": True, "moves": m["moves"]}

    def quit(self, match_id: str) -> None:
        """A game the kids stopped without finishing: gone, and nothing is sent."""
        with self._lock:
            self._save_path(match_id).unlink(missing_ok=True)

    def finish(self, match_id: str, result: dict) -> dict:
        """The game is over: its result waits in the outbox until the car has internet."""
        if not isinstance(result, dict) or not isinstance(result.get("places"), list):
            raise ValueError("result needs places")
        with self._lock:
            m = self.match(match_id)
            places = result["places"]
            if len(places) != len(m["seats"]):
                raise ValueError("one place for each seat")
            stats = result.get("stats") if isinstance(result.get("stats"), list) else []
            seats = []
            for s in m["seats"]:
                i = s["seat"]
                place = places[i]
                if not isinstance(place, int) or not 1 <= place <= len(m["seats"]):
                    raise ValueError("places are 1, 2, 3…")
                st = stats[i] if i < len(stats) and isinstance(stats[i], dict) else {}
                seats.append({
                    "seat": i, "name": s["name"], "bot": s["bot"], "botLevel": s.get("level"), "kid": s.get("kid"),
                    "playerId": s.get("playerId"), "place": place,
                    "stats": {k: v for k, v in list(st.items())[:30] if re.fullmatch(r"[A-Za-z0-9_]{1,40}", k) and isinstance(v, (int, float)) and not isinstance(v, bool)},
                })
            out = {
                "schema": 1, "matchId": m["matchId"], "game": m["game"], "gameVersion": m["version"], "gameName": m["gameName"],
                "startedAt": _iso(m["startedAt"]), "endedAt": _iso(_now()), "moves": m.get("moves", 0),
                "endReason": _clean_text(result.get("endReason"), 200) or None, "rounds": result.get("rounds") if isinstance(result.get("rounds"), int) else None,
                "seats": seats,
            }
            self._ensure()
            write_json(self.outbox_dir / f"{m['matchId']}.json", out)
            self._save_path(match_id).unlink(missing_ok=True)
        winners = [s["name"] for s in seats if s["place"] == 1]
        return {"finished": True, "winners": winners}

    def unfinished(self) -> list[dict]:
        out = []
        here = {g["id"]: g for g in self.installed()}
        for p in self.saves.glob("*.json") if self.saves.is_dir() else []:
            m = _read(p)
            if not isinstance(m, dict) or m.get("game") not in here or not MATCH_ID.match(str(m.get("matchId"))):
                continue
            if not (self.game_dir(m["game"], m["version"]) / "index.html").is_file():
                continue  # the version it was started with is gone
            out.append({**self.public(m), "state": None, "color": here[m["game"]]["color"], "icon": here[m["game"]]["icon"]})
        out.sort(key=lambda m: -m["updatedAt"])
        return out

    def resume_offer(self) -> dict | None:
        """When the screen comes on: the last game being played, if it was in the last few days."""
        u = self.unfinished()
        if not u or u[0]["updatedAt"] < _now() - RESUME_DAYS * 86400 or not u[0]["moves"]:
            return None
        return u[0]

    # ---------- finished games, waiting for internet ----------
    def outbox(self) -> list[dict]:
        out = []
        for p in sorted(self.outbox_dir.glob("*.json")) if self.outbox_dir.is_dir() else []:
            r = _read(p)
            if isinstance(r, dict):
                out.append(r)
        out.sort(key=lambda r: r.get("endedAt") or "")
        return out

    def sent(self) -> list[dict]:
        s = _read(self.root / "sent.json", [])
        return s if isinstance(s, list) else []

    def status(self) -> dict:
        s = _read(self.root / "status.json", {})
        return s if isinstance(s, dict) else {}

    def view(self, roster: list[dict]) -> dict:
        """The Games tab: the games, who can play, games to keep playing, and the outbox count for the header."""
        return {
            "games": self.installed(), "players": self.players(roster), "unfinished": self.unfinished()[:6],
            "resume": self.resume_offer(), "waiting": len(self.outbox()), "paired": bool(self.pairing()),
        }

    def admin(self) -> dict:
        def brief(r):
            return {"matchId": r.get("matchId"), "game": r.get("gameName") or r.get("game"), "endedAt": r.get("endedAt"),
                    "winners": [s.get("name") for s in r.get("seats") or [] if s.get("place") == 1], "error": r.get("error")}
        return {**self.pairing_view(), "games": len(self.installed()), "waiting": [brief(r) for r in self.outbox()],
                "sent": [brief(r) for r in self.sent()[:8]], "lastSync": self.status() or None}

    # ---------- sync with the game site ----------
    def sync(self, home: bool) -> dict:
        """Send finished games (any network), then, at home only, fetch the catalog and new game builds."""
        p = self.pairing()
        if not p:
            return {"paired": False}
        site = self.site_factory(p["url"], p["token"])
        report = {"at": _now(), "ok": True, "sent": 0, "failed": 0, "downloaded": [], "error": None}
        with self._lock:
            pending = self.outbox()
        for r in pending:
            try:
                got = site.result({k: v for k, v in r.items() if k != "error"})
            except urllib.error.HTTPError as e:
                if e.code == 401:
                    report.update(ok=False, error="The game site doesn’t know this car any more. Pair it again.")
                    break
                if 400 <= e.code < 500:  # the site can't ever take it: keep it, marked, so the grown-ups see why
                    r["error"] = _error_text(e)
                    write_json(self.outbox_dir / f"{r['matchId']}.json", r)
                    report["failed"] += 1
                    continue
                report.update(ok=False, error=_error_text(e))
                break
            except (urllib.error.URLError, OSError, ValueError) as e:
                report.update(ok=False, error=_error_text(e))
                break
            self._sent(r, got)
            report["sent"] += 1
        if home and report["ok"]:
            try:
                report["downloaded"] = self.download(site)
            except urllib.error.HTTPError as e:
                report.update(ok=False, error=_error_text(e) if e.code != 401 else "The game site doesn’t know this car any more. Pair it again.")
            except (urllib.error.URLError, OSError, ValueError) as e:
                report.update(ok=False, error=_error_text(e))
        self._ensure()
        write_json(self.root / "status.json", report)
        return report

    def _sent(self, r: dict, reply: dict) -> None:
        with self._lock:
            sent = [{**r, "reply": {"xp": (reply or {}).get("xp")}, "sentAt": _now(), "error": None}] + self.sent()
            write_json(self.root / "sent.json", sent[:KEEP_SENT])
            (self.outbox_dir / f"{r['matchId']}.json").unlink(missing_ok=True)

    def download(self, site: Site) -> list[str]:
        """Fetch the catalog; download each game build that changed (every file checked); keep the version a saved
        game was started with; remove the rest."""
        cat = site.catalog()
        if not isinstance(cat, dict) or not isinstance(cat.get("games"), list):
            raise ValueError("the game site’s game list didn’t make sense")
        self._ensure()
        got = []
        keep: dict[str, set[str]] = {}
        ready = []
        for g in cat["games"]:
            if not isinstance(g, dict) or not GAME_ID.match(str(g.get("id"))) or not VERSION.match(str(g.get("version"))):
                continue
            files = [f for f in g.get("files") or [] if isinstance(f, dict) and FILE_PATH.match(str(f.get("path"))) and SHA.match(str(f.get("sha256")))
                     and ".." not in str(f["path"]) and isinstance(f.get("size"), int) and 0 <= f["size"] <= MAX_FILE]
            if not any(f["path"] == "index.html" for f in files):
                continue
            dest = self.game_dir(g["id"], g["version"])
            if not (dest / ".complete").is_file():
                self._download_game(site, g["id"], g["version"], files, dest)
                got.append(g["id"])
            keep.setdefault(g["id"], set()).add(g["version"])
            ready.append({k: g.get(k) for k in ("id", "name", "version", "blurb", "color", "icon", "minPlayers", "maxPlayers", "bots", "minutes")})
        for m in (_read(p) for p in self.saves.glob("*.json")):
            if isinstance(m, dict) and GAME_ID.match(str(m.get("game"))) and VERSION.match(str(m.get("version"))):
                keep.setdefault(m["game"], set()).add(m["version"])
        players = [{k: p.get(k) for k in ("id", "name", "color", "hubUserId", "role")} for p in cat.get("players") or [] if isinstance(p, dict)]
        write_json(self.root / "catalog.json", {"at": _now(), "family": cat.get("family"), "players": players, "games": ready})
        for gdir in self.root.iterdir():
            if not gdir.is_dir() or gdir.name in ("saves", "outbox") or not GAME_ID.match(gdir.name):
                continue
            for vdir in gdir.iterdir():
                if vdir.is_dir() and vdir.name not in keep.get(gdir.name, set()):
                    shutil.rmtree(vdir, ignore_errors=True)
            if not any(gdir.iterdir()):
                gdir.rmdir()
        return got

    def _download_game(self, site: Site, game: str, version: str, files: list[dict], dest: Path) -> None:
        tmp = dest.with_name(dest.name + ".part")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        try:
            for f in files:
                target = tmp / f["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                h = hashlib.sha256()
                n = 0
                with site.file(game, version, f["path"]) as r, open(target, "wb") as out:
                    while True:
                        block = r.read(256 * 1024)
                        if not block:
                            break
                        n += len(block)
                        if n > MAX_FILE:
                            raise ValueError(f"{game}: {f['path']} is too big")
                        h.update(block)
                        out.write(block)
                if h.hexdigest() != f["sha256"]:
                    raise ValueError(f"{game}: {f['path']} didn’t download right")
            (tmp / ".complete").write_text(version, encoding="utf-8")
            shutil.rmtree(dest, ignore_errors=True)
            os.replace(tmp, dest)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # ---------- serving a game's files ----------
    def file(self, game: str, version: str, path: str) -> Path | None:
        if not GAME_ID.match(game) or not VERSION.match(version) or not FILE_PATH.match(path) or ".." in path:
            return None
        base = self.game_dir(game, version).resolve()
        p = (base / path).resolve()
        return p if base in p.parents and p.is_file() and p.name != ".complete" else None
