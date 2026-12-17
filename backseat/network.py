"""Wi-Fi for the car: which networks it knows, home or phone hotspot, and how much phone data it used today.

The player decides by itself:
  - home Wi-Fi: download everything over the home network (ReelForge's home address)
  - anything else with internet (a phone hotspot): only finish this trip's picks, next-up first, within the
    day's phone-data limit, through ReelForge's away address (home.reelforge.stream)
  - no network: play what's on the player

Wi-Fi is NetworkManager's (Raspberry Pi OS); the backseat user may change it (polkit rule from setup.sh).
"""

from __future__ import annotations

import json
import subprocess
import time
from datetime import date
from pathlib import Path

from .config import Config
from .sync import write_json

HOME, HOTSPOT = "home", "hotspot"


def split_terse(line: str) -> list[str]:
    """nmcli -t: fields joined by ':', with ':' and '\\' inside a field escaped by a backslash."""
    out, cur, esc = [], [], False
    for c in line:
        if esc:
            cur.append(c)
            esc = False
        elif c == "\\":
            esc = True
        elif c == ":":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    out.append("".join(cur))
    return out


class Networks:
    """Which saved networks are home Wi-Fi and which are phone hotspots (networks.json in the media folder)."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.path = cfg.media_dir / "networks.json"

    def kinds(self) -> dict[str, str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        kinds = {str(k): v for k, v in data.items() if v in (HOME, HOTSPOT)} if isinstance(data, dict) else {}
        for s in self.cfg.home_ssids:
            kinds.setdefault(s, HOME)
        return kinds

    def set(self, ssid: str, kind: str | None) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            data = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            data = {}
        if kind is None:
            data.pop(ssid, None)
        else:
            data[ssid] = kind
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_json(self.path, data)

    def homes(self) -> set[str]:
        return {s for s, k in self.kinds().items() if k == HOME}

    def where(self, ssid: str | None) -> str:
        """'home', 'away' or 'offline'. With no home networks set up at all, everywhere counts as home (as before)."""
        homes = self.homes()
        if not homes:
            return HOME
        if ssid is None:
            return "offline"
        return HOME if ssid in homes else "away"


class DataUsage:
    """Phone data used today (data-usage.json). Resets each day."""

    def __init__(self, media_dir: Path, today=date.today):
        self.path = media_dir / "data-usage.json"
        self.today = today

    def _read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def used(self) -> int:
        d = self._read()
        return int(d.get("bytes") or 0) if d.get("day") == self.today().isoformat() else 0

    def add(self, n: int) -> None:
        if n <= 0:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_json(self.path, {"day": self.today().isoformat(), "bytes": self.used() + int(n)})

    def left(self, limit_gb: float) -> int:
        return max(0, int(limit_gb * 1024**3) - self.used())


def phone_data_allowed(settings: dict) -> bool:
    """Background downloads on a phone hotspot: Automatically, or Ask first and a grown-up said yes for this trip."""
    mode = settings.get("phoneData")
    return mode == "auto" or (mode == "ask" and float(settings.get("phoneDataOkUntil") or 0) > time.time())


class Wifi:
    """NetworkManager through nmcli. `run` is swappable for tests."""

    def __init__(self, networks: Networks, run=None, iface: str = "wlan0"):
        self.networks = networks
        self.iface = iface
        self.run = run or (lambda args, timeout=20: subprocess.run(args, capture_output=True, text=True, timeout=timeout))

    def _nmcli(self, *args, timeout=20) -> str:
        r = self.run(["nmcli", *args], timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout or "nmcli failed").strip().splitlines()[-1])
        return r.stdout

    def current(self) -> dict | None:
        try:
            out = self._nmcli("-t", "-f", "ACTIVE,SSID,SIGNAL", "dev", "wifi")
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            return None
        for line in out.splitlines():
            f = split_terse(line)
            if len(f) >= 3 and f[0] == "yes" and f[1]:
                return {"ssid": f[1], "signal": int(f[2] or 0)}
        return None

    def saved(self) -> list[str]:
        """SSIDs of saved Wi-Fi connections."""
        return list(self.names())

    def names(self) -> dict[str, list[str]]:
        """SSID -> the saved connections for it (setup may have saved home Wi-Fi as "preconfigured")."""
        out = self._nmcli("-t", "-f", "NAME,TYPE", "connection", "show")
        names: dict[str, list[str]] = {}
        for line in out.splitlines():
            f = split_terse(line)
            if len(f) >= 2 and f[1] == "802-11-wireless":
                ssid = self._nmcli("-g", "802-11-wireless.ssid", "connection", "show", "id", f[0]).strip() or f[0]
                names.setdefault(ssid, []).append(f[0])
        return names

    def scan(self) -> list[dict]:
        out = self._nmcli("-t", "-f", "SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "yes", timeout=30)
        best: dict[str, dict] = {}
        for line in out.splitlines():
            f = split_terse(line)
            if len(f) < 3 or not f[0]:
                continue
            n = {"ssid": f[0], "signal": int(f[1] or 0), "secure": f[2] not in ("", "--")}
            if f[0] not in best or n["signal"] > best[f[0]]["signal"]:
                best[f[0]] = n
        return sorted(best.values(), key=lambda n: -n["signal"])

    def status(self) -> dict:
        try:
            saved = self.saved()
            ok = True
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            saved, ok = [], False
        cur = self.current()
        kinds = self.networks.kinds()
        nets = [{"ssid": s, "kind": kinds.get(s, HOTSPOT), "connected": bool(cur and cur["ssid"] == s)} for s in saved]
        return {"available": ok, "current": cur, "where": self.networks.where(cur["ssid"] if cur else None), "networks": nets}

    def add(self, ssid: str, password: str, kind: str) -> None:
        """Save and join. Home Wi-Fi is preferred over a hotspot when both are in range; a hotspot is metered."""
        if not ssid or len(ssid) > 32 or kind not in (HOME, HOTSPOT):
            raise ValueError("bad network")
        if password and not 8 <= len(password) <= 63:
            raise ValueError("Wi-Fi passwords are 8 to 63 characters.")
        self.forget(ssid)  # replaces an old entry for the same network
        args = ["connection", "add", "type", "wifi", "con-name", ssid, "ifname", self.iface, "ssid", ssid,
                "connection.autoconnect-priority", "20" if kind == HOME else "10",
                "connection.metered", "no" if kind == HOME else "yes"]
        if password:
            args += ["wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", password]
        self._nmcli(*args)
        self.networks.set(ssid, kind)
        try:
            self._nmcli("connection", "up", "id", ssid, timeout=45)
        except (RuntimeError, subprocess.TimeoutExpired):
            self.forget(ssid)
            raise RuntimeError(f"Couldn't join {ssid}. Check the password, and that the hotspot is on.") from None

    def forget(self, ssid: str) -> None:
        try:
            names = self.names().get(ssid) or [ssid]
        except RuntimeError:
            names = [ssid]
        for name in names:
            try:
                self._nmcli("connection", "delete", "id", name)
            except RuntimeError:
                pass
        self.networks.set(ssid, None)
