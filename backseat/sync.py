"""Car Trip sync: makes the player's media folder match the kids' picks in ReelForge.

Run by a systemd timer. Each run:
  1. checks it's on home Wi-Fi (if configured) and that ReelForge answers,
  2. fetches the Car Trip manifest (every ready 720p HEVC copy, with size and SHA-256),
  3. deletes shows nobody has picked any more,
  4. downloads new ones, resuming partial downloads and checking each file's SHA-256,
  5. writes library.json for the show picker, and
  6. tells ReelForge what's on the player so FamilyHub can show "in the car".

Standard library only, so nothing extra needs installing on the Pi.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import http.client
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .config import Config, load

log = logging.getLogger("backseat.sync")

CHUNK = 1024 * 1024


@dataclass
class Result:
    downloaded: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    skipped_for_space: list[str] = field(default_factory=list)
    pending_on_server: int = 0
    # Nothing was asked of ReelForge: no network, or away from home with phone data not allowed.
    away: bool = False
    # Away from home on a phone hotspot: this many bytes of phone data used, and picks left for home.
    phone_bytes: int = 0
    skipped_for_data: list[str] = field(default_factory=list)


def camel(o):
    """ReelForge runs inside Jellyfin, which sends PascalCase JSON ("Items", "ItemId"). Turn keys to camelCase
    ("items", "itemId") all the way down, so the rest of this file reads one way whichever casing comes."""
    if isinstance(o, dict):
        return {(k[:1].lower() + k[1:] if isinstance(k, str) else k): camel(v) for k, v in o.items()}
    if isinstance(o, list):
        return [camel(v) for v in o]
    return o


class Server:
    """The bits of the ReelForge Car Trip API the player uses."""

    def __init__(self, cfg: Config, base: str | None = None):
        self.base = base or cfg.server_url
        self.timeout = cfg.timeout_seconds
        self.headers = {
            "Authorization": f'MediaBrowser Client="Backseat Cinema", Device="{cfg.player_name}", '
                             f'DeviceId="backseat-{cfg.player_name}", Version="{__version__}", Token="{cfg.api_key}"',
            "Accept": "application/json",
        }

    def url(self, path: str) -> str:
        return urllib.parse.urljoin(self.base + "/", path.lstrip("/"))

    def open(self, path: str, method: str = "GET", body: dict | None = None, headers: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        h = dict(self.headers)
        if data is not None:
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        req = urllib.request.Request(self.url(path), data=data, method=method, headers=h)
        return urllib.request.urlopen(req, timeout=self.timeout)

    def manifest(self) -> dict:
        with self.open("/ReelForge/Car/Manifest") as r:
            return camel(json.load(r))

    def report(self, name: str, have: list[str], free: int, total: int, sha256: dict[str, str] | None = None) -> None:
        # Field names exactly as ReelForge's CarDeviceReport has them. HaveSha256 says which copy of each we have, so
        # ReelForge can delete its own copy once every player has that exact one.
        body = {"Name": name, "HaveItemIds": have, "FreeBytes": free, "TotalBytes": total, "Version": __version__,
                "HaveSha256": sha256 or {}}
        with self.open("/ReelForge/Car/Devices", method="POST", body=body):
            pass


def current_ssid() -> str | None:
    """The Wi-Fi network the Pi is on, or None (wired, offline, or no tool to ask)."""
    for cmd in (["iwgetid", "-r"], ["nmcli", "-t", "-f", "active,ssid", "dev", "wifi"]):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            continue
        if cmd[0] == "nmcli":
            for line in out.splitlines():
                if line.startswith("yes:"):
                    return line[4:] or None
            continue
        if out.strip():
            return out.strip()
    return None


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def write_json(path: Path, data) -> None:
    """Write via a temp file in the same folder, so the picker never reads half a file."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class Library:
    """The player's media folder: <id>.mp4 files, posters/<id>.jpg, and library.json describing them."""

    def __init__(self, root: Path):
        self.root = root
        self.posters = root / "posters"
        self.index = root / "library.json"
        root.mkdir(parents=True, exist_ok=True)
        self.posters.mkdir(exist_ok=True)

    def video(self, item_id: str) -> Path:
        return self.root / f"{item_id}.mp4"

    def part(self, item_id: str) -> Path:
        return self.root / f"{item_id}.mp4.part"

    def poster(self, item_id: str) -> Path:
        return self.posters / f"{item_id}.jpg"

    def entries(self) -> dict[str, dict]:
        try:
            data = json.loads(self.index.read_text(encoding="utf-8"))
            return {e["itemId"]: e for e in data.get("items", [])}
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def save(self, entries: dict[str, dict]) -> None:
        items = sorted(entries.values(), key=lambda e: (e.get("seriesName") or e.get("title") or "", e.get("season") or 0, e.get("episode") or 0))
        write_json(self.index, {"items": items})

    def edit(self, change) -> dict[str, dict]:
        """Read, change and write library.json under a lock: the sync and the picker (a show downloading while
        it plays) both add to it."""
        with open(self.root / ".library.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            entries = self.entries()
            change(entries)
            self.save(entries)
            return entries

    def downloading(self, item_id: str) -> int:
        """Bytes of a download in progress (0 if none)."""
        p = self.part(item_id)
        return p.stat().st_size if p.exists() else 0

    def present(self, item_id: str, entry: dict | None) -> bool:
        """The file is there and matches what the library list says about it (size check; SHA-256 was checked on download)."""
        p = self.video(item_id)
        return entry is not None and p.exists() and p.stat().st_size == entry.get("sizeBytes")

    def free_bytes(self) -> int:
        return shutil.disk_usage(self.root).free

    def total_bytes(self) -> int:
        return shutil.disk_usage(self.root).total


def norm_id(value: str) -> str:
    """ReelForge sends GUIDs with or without dashes; files use the 32-character form."""
    return value.replace("-", "").lower()


class ItemBusy(Exception):
    """Another process (the picker playing it while it downloads, or the sync) is downloading this one."""


def download(server: Server, lib: Library, item: dict, on_bytes=None) -> None:
    """Downloads one copy, resuming a partial download, and checks it before it goes live.
    on_bytes(n) is told about every block (phone data is counted)."""
    item_id = norm_id(item["itemId"])
    with open(lib.root / f".{item_id}.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ItemBusy(item_id) from None
        _download(server, lib, item, item_id, on_bytes)


def _download(server: Server, lib: Library, item: dict, item_id: str, on_bytes) -> None:
    part = lib.part(item_id)
    expected = int(item["sizeBytes"])
    have = part.stat().st_size if part.exists() else 0
    if have > expected:
        part.unlink()
        have = 0

    if have < expected:
        headers = {"Range": f"bytes={have}-"} if have else {}
        with server.open(item["fileUrl"], headers=headers) as r:
            if have and r.status != 206:
                have = 0  # server ignored the range: start over
            with open(part, "ab" if have else "wb") as f:
                while block := r.read(CHUNK):
                    f.write(block)
                    f.flush()  # the picker may be playing this file as it grows
                    if on_bytes:
                        on_bytes(len(block))
                f.flush()
                os.fsync(f.fileno())

    got = part.stat().st_size if part.exists() else 0
    if got != expected:
        # Connection dropped mid-file: keep the part so the next run resumes from here.
        raise ConnectionError(f"download of {item['title']} stopped at {got} of {expected} bytes")

    actual = sha256(part)
    if actual != item["sha256"].lower():
        part.unlink(missing_ok=True)
        raise ValueError(f"checksum mismatch for {item['title']}")
    os.replace(part, lib.video(item_id))

    fetch_poster(server, lib, item)


def fetch_poster(server: Server, lib: Library, item: dict, on_bytes=None) -> None:
    item_id = norm_id(item["itemId"])
    try:
        with server.open(item["posterUrl"]) as r:
            data = r.read(5 * 1024 * 1024)
        tmp = lib.poster(item_id).with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, lib.poster(item_id))
        if on_bytes:
            on_bytes(len(data))
    except (urllib.error.URLError, OSError) as e:  # a missing poster doesn't stop the show
        log.info("no poster for %s: %s", item.get("title"), e)


def entry_for(item: dict) -> dict:
    keep = ("itemId", "title", "kind", "seriesId", "seriesName", "season", "episode", "durationSeconds", "sizeBytes", "sha256", "kids")
    e = {k: item.get(k) for k in keep}
    e["itemId"] = norm_id(item["itemId"])
    e["sha256"] = str(item["sha256"]).lower()
    return e


def drive_missing(cfg: Config) -> bool:
    """The shows' own drive (setup.sh --data-disk) isn't plugged in. Then nothing downloads: it would land on the SD
    card, or with read-only protection in memory, and be gone at the next start."""
    return cfg.require_data_disk and not os.path.ismount(cfg.media_dir.parent)


def write_if_changed(path: Path, data) -> None:
    """The sync runs every 2 minutes; leave the SD card alone when nothing changed."""
    try:
        if json.loads(path.read_text(encoding="utf-8")) == data:
            return
    except (OSError, ValueError):
        pass
    write_json(path, data)


class Meter:
    """Counts phone data as it comes down, writing it out every 16 MB so a power cut loses little."""

    def __init__(self, usage):
        self.usage = usage
        self.pending = 0
        self.total = 0

    def __call__(self, n: int) -> None:
        self.pending += n
        self.total += n
        if self.pending >= 16 * 1024 * 1024:
            self.flush()

    def flush(self) -> None:
        if self.usage is not None and self.pending:
            self.usage.add(self.pending)
        self.pending = 0


def sync(cfg: Config, server: Server | None = None, ssid: str | None = None, check_ssid: bool = True,
         settings: dict | None = None, usage=None) -> Result:
    from .network import DataUsage, Networks, phone_data_allowed

    result = Result()
    if drive_missing(cfg):
        log.warning("the shows' drive isn't plugged in (%s isn't mounted); skipping", cfg.media_dir.parent)
        result.away = True
        return result
    place = "home"
    if check_ssid:
        net = ssid if ssid is not None else current_ssid()
        place = Networks(cfg).where(net)
        if place == "offline":
            log.info("no Wi-Fi; skipping")
            result.away = True
            return result
        if place == "away":
            if settings is None:
                from .player import Settings

                settings = Settings(cfg.media_dir / "settings.json").get()
            if not cfg.away_url or not phone_data_allowed(settings):
                log.info("on %s, not home Wi-Fi, and phone data isn't allowed; skipping", net)
                result.away = True
                return result
    away = place == "away"
    limit_gb = float((settings or {}).get("dataLimitGb", 2))
    usage = usage if usage is not None else (DataUsage(cfg.media_dir) if away else None)
    meter = Meter(usage)

    server = server or Server(cfg, cfg.away_url if away else None)
    lib = Library(cfg.media_dir)
    manifest = server.manifest()
    wanted = {norm_id(i["itemId"]): i for i in manifest.get("items", [])}
    # The picker shows what's still coming (and can play it while it downloads), even offline.
    write_if_changed(lib.root / "manifest.json", {"items": list(wanted.values()), "pending": manifest.get("pending", 0)})
    if "kids" in manifest:  # names and colours for "Who's picking?" (ReelForge 1.1.5 and newer)
        from .kids import Kids

        Kids(lib.root / "kids.json").save(manifest["kids"])
    result.pending_on_server = int(manifest.get("pending", 0))

    # 1. Shows nobody picks any more go first, to make room.
    def drop_unpicked(entries):
        for item_id in list(entries):
            if item_id not in wanted:
                lib.video(item_id).unlink(missing_ok=True)
                lib.poster(item_id).unlink(missing_ok=True)
                result.deleted.append(entries.pop(item_id).get("title") or item_id)

    entries = lib.edit(drop_unpicked)
    for stray in lib.root.glob("*.mp4*"):
        stem = stray.name.split(".")[0]
        if stem not in wanted:
            stray.unlink(missing_ok=True)

    # Posters for everything first (small), so shows still coming have one on the screen.
    if not away:
        for item_id, item in wanted.items():
            if not lib.poster(item_id).exists():
                fetch_poster(server, lib, item)

    # 2. New or changed shows, in the manifest's order: ReelForge lists them in the order the kids picked them
    #    (a season's episodes in order), so the first picks are in the car first if it leaves mid-sync.
    reserve = int(cfg.min_free_gb * 1024**3)
    todo = [i for k, i in wanted.items() if not (lib.present(k, entries.get(k)) and entries[k].get("sha256") == i["sha256"].lower())]
    try:
        for item in todo:
            item_id = norm_id(item["itemId"])
            need = int(item["sizeBytes"]) - lib.downloading(item_id)
            if lib.free_bytes() - need < reserve:
                result.skipped_for_space.append(item["title"])
                continue
            if away and need > usage.left(limit_gb) - meter.pending:
                result.skipped_for_data.append(item["title"])
                continue
            try:
                log.info("downloading %s (%.1f GB)%s", item["title"], int(item["sizeBytes"]) / 1e9, " on phone data" if away else "")
                download(server, lib, item, on_bytes=meter if away else None)
                lib.edit(lambda e, i=item_id, it=item: e.__setitem__(i, entry_for(it)))
                result.downloaded.append(item["title"])
            except ItemBusy:
                log.info("%s is already downloading (playing while it downloads)", item["title"])
            except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
                log.warning("couldn't download %s: %s", item["title"], e)
                result.failed.append(item["title"])
    finally:
        meter.flush()
        result.phone_bytes = meter.total

    # Refresh details (titles, kids) of shows that were already here.
    def refresh(entries):
        for item_id, item in wanted.items():
            if item_id in entries:
                entries[item_id] = entry_for(item)

    entries = lib.edit(refresh)
    have = [k for k in entries if lib.present(k, entries[k])]
    try:
        shas = {k: entries[k]["sha256"] for k in have if entries[k].get("sha256")}
        server.report(cfg.player_name, have, lib.free_bytes(), lib.total_bytes(), shas)
    except (urllib.error.URLError, OSError) as e:
        log.warning("couldn't report to ReelForge: %s", e)
    return result


def sync_games(cfg: Config, check_ssid: bool = True) -> None:
    """Car games, after the shows (whether or not ReelForge answered): finished games go to the game site on any
    network; new game builds come at home only. Never stops the show sync."""
    from .games import Games
    from .network import Networks

    place = Networks(cfg).where(current_ssid())
    if place == "offline":
        if check_ssid:
            return
        place = "home"  # "Sync now" with no Wi-Fi (a cable): try anyway
    try:
        Games(cfg.media_dir, cfg.games_url).sync(home=place == "home")
    except Exception as e:  # recorded for the grown-ups where it can be; the shows keep syncing
        log.warning("car games: %s", e)


class Busy(Exception):
    """Another sync (the timer, or Sync now on the grown-ups screen) is already running."""


def run_locked(cfg: Config, check_ssid: bool = True, server: Server | None = None) -> Result | None:
    """One sync at a time, whoever starts it. Records how it went in sync-status.json for the grown-ups screen.
    Returns None when it didn't run (not on home Wi-Fi is a run; ReelForge not answering is recorded and re-raised)."""
    import time

    if drive_missing(cfg):
        log.warning("the shows' drive isn't plugged in (%s isn't mounted); skipping", cfg.media_dir.parent)
        return None
    cfg.media_dir.mkdir(parents=True, exist_ok=True)
    status = cfg.media_dir / "sync-status.json"
    with open(cfg.media_dir / ".sync.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Busy() from None
        try:
            r = sync(cfg, server=server, check_ssid=check_ssid)
        except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
            write_json(status, {"at": time.time(), "ok": False, "error": f"ReelForge not reachable: {e}"})
            raise
        finally:
            sync_games(cfg, check_ssid)
        if r.away:
            return r  # keep the last real sync's status on screen
        write_json(status, {
            "at": time.time(), "ok": not r.failed, "downloaded": r.downloaded, "deleted": r.deleted,
            "failed": r.failed, "skippedForSpace": r.skipped_for_space, "pendingOnServer": r.pending_on_server,
            "skippedForData": r.skipped_for_data, "phoneBytes": r.phone_bytes,
        })
        return r


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="backseat-sync", description="Download the kids' Car Trip picks from ReelForge.")
    p.add_argument("--config", type=Path, default=None, help="settings file (default /etc/backseat/backseat.toml)")
    p.add_argument("--any-network", action="store_true", help="sync even when not on home Wi-Fi")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stdout)

    cfg = load(args.config) if args.config else load()
    try:
        r = run_locked(cfg, check_ssid=not args.any_network)
    except Busy:
        log.info("another sync is running")
        return 0
    except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
        log.info("ReelForge not reachable (%s); will try again later", e)
        return 0
    log.info("done: %d downloaded, %d removed, %d failed, %d waiting for space, %d still converting on the server",
             len(r.downloaded), len(r.deleted), len(r.failed), len(r.skipped_for_space), r.pending_on_server)
    return 1 if r.failed else 0


if __name__ == "__main__":
    sys.exit(main())
