"""The kids on the player and whose turn it is to pick.

Names and colours come from Family Hub through ReelForge's manifest (kids.json, written by the sync). A kid
FamilyHub hasn't named yet still shows, as "Kid 1", "Kid 2"… in the order they first picked.
Turns: when a show plays to the end, the next kid picks. Watching together doesn't use up anyone's turn.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from .sync import write_if_changed

PALETTE = ["#4cc2ff", "#ff8fc7", "#3ddc97", "#ffc83d", "#c3a6ff", "#ffab6b"]
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
KID_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def clean_name(name) -> str | None:
    if not isinstance(name, str):
        return None
    s = "".join(c for c in name if c.isprintable()).strip()[:40].strip()
    return s or None


def clean_color(color) -> str | None:
    return color.strip().lower() if isinstance(color, str) and COLOR.match(color.strip()) else None


class Kids:
    def __init__(self, path: Path):
        self.path = path

    def saved(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [k for k in data if isinstance(k, dict) and isinstance(k.get("id"), str)] if isinstance(data, list) else []

    def save(self, manifest_kids) -> None:
        """From ReelForge's manifest ({kid, name, color} each, first-pick order). Anything odd is dropped."""
        if not isinstance(manifest_kids, list):
            return
        out, seen = [], set()
        for k in manifest_kids:
            kid = k.get("kid") if isinstance(k, dict) else None
            if not isinstance(kid, str) or not KID_ID.match(kid) or kid.lower() in seen:
                continue
            seen.add(kid.lower())
            out.append({"id": kid.lower(), "name": clean_name(k.get("name")), "color": clean_color(k.get("color"))})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_if_changed(self.path, out)

    def roster(self, entries: dict[str, dict]) -> list[dict]:
        """Every kid with a show on the player, named and coloured, with how many shows they picked."""
        counts: dict[str, int] = {}
        order: list[str] = []
        for e in entries.values():
            for kid in e.get("kids") or []:
                if isinstance(kid, str):
                    k = kid.lower()
                    if k not in counts:
                        order.append(k)
                    counts[k] = counts.get(k, 0) + 1
        saved = {k["id"].lower(): k for k in self.saved()}
        ids = [k for k in saved if k in counts] + [k for k in order if k not in saved]
        out = []
        for i, kid in enumerate(ids):
            s = saved.get(kid, {})
            out.append({
                "id": kid,
                "name": clean_name(s.get("name")) or f"Kid {i + 1}",
                "color": clean_color(s.get("color")) or PALETTE[i % len(PALETTE)],
                "count": counts[kid],
            })
        return out


class Turns:
    """Whose turn it is, kept in turn.json so turning the car off doesn't lose it."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def _read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def view(self, ids: list[str]) -> dict:
        d = self._read()
        up = d.get("up") if d.get("up") in ids else (ids[0] if ids else None)
        return {"up": up, "seq": int(d.get("seq") or 0), "ended": d.get("ended"), "playing": d.get("playing")}

    def started(self, picker: str | None) -> None:
        """Something started playing; picker is the kid who picked it, or None when watching together."""
        with self._lock:
            d = self._read()
            d["playing"] = picker
            write_if_changed(self.path, d)

    def finished(self, ids: list[str], title: str, next_episode: dict | None, episode: bool = False) -> dict:
        """A show played to the end: the turn passes to the kid after whoever picked it."""
        with self._lock:
            d = self._read()
            picker = d.get("playing")
            up = d.get("up") if d.get("up") in ids else (ids[0] if ids else None)
            if picker in ids:
                up = ids[(ids.index(picker) + 1) % len(ids)]
            d["up"] = up
            d["seq"] = int(d.get("seq") or 0) + 1
            d["ended"] = {"seq": d["seq"], "title": title, "episode": episode, "by": picker, "next": up, "nextEpisode": next_episode}
            d["playing"] = None
            write_if_changed(self.path, d)
            return d["ended"]
