"""Settings for the Backseat Cinema player, read from /etc/backseat/backseat.toml."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PATH = Path(os.environ.get("BACKSEAT_CONFIG", "/etc/backseat/backseat.toml"))


@dataclass
class Config:
    # ReelForge server, reached over the home network or NetBird.
    server_url: str
    api_key: str
    # Where shows, posters and the library list live (the writable media partition).
    media_dir: Path
    # ReelForge's address from anywhere (a phone hotspot), e.g. https://home.reelforge.stream. Empty: home only.
    away_url: str = ""
    # Name this player reports to ReelForge, shown in FamilyHub.
    player_name: str = "backseat"
    # Only sync while connected to one of these Wi-Fi networks. Empty: whenever the server answers.
    home_ssids: list[str] = field(default_factory=list)
    # Never fill the drive past this much free space.
    min_free_gb: float = 5.0
    # The shows live on their own drive (setup.sh --data-disk): if it isn't plugged in, don't download or play.
    require_data_disk: bool = False
    timeout_seconds: float = 30.0
    # Player: mpv's hardware decoding (the Pi 5 decodes HEVC in hardware), the headphones sink setup.sh makes
    # (both Bluetooth transmitters), and the DVD drive.
    hwdec: str = "no"
    audio_device: str = "pipewire/backseat_headphones"
    dvd_device: str = "/dev/sr0"
    # How many Bluetooth transmitters the headphones screen expects (a missing one shows as "not found").
    transmitters: int = 2
    # The show picker's local web server (only the Pi's own browser uses it).
    web_port: int = 8770
    # Car games: the family's game site (Family Game Launcher), e.g. https://games.example.com. Optional: the
    # grown-ups screen asks for it when pairing.
    games_url: str = ""



def _hwdec(value) -> str:
    """mpv's video decoding. "no" (the Pi's CPU) unless a grown-up set something else.

    The old default, "auto-safe", used the Pi 5's HEVC decoder, and under the kiosk (Wayland) mpv couldn't put its
    frames on the screen: a blue screen with the sound playing. The car copies are 720p, which the Pi 5's CPU plays
    easily, so the old default now means "no". Set "drm" (or another mpv --hwdec value) here to try the hardware.
    """
    v = str(value or "no").strip()
    return "no" if v in ("", "auto-safe") else v

def load(path: Path = DEFAULT_PATH) -> Config:
    with open(path, "rb") as f:
        raw = tomllib.load(f)

    rf = raw.get("reelforge", {})
    player = raw.get("player", {})
    sync = raw.get("sync", {})
    playback = raw.get("playback", {})
    games = raw.get("games", {})

    url = str(rf.get("url", "")).rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"{path}: [reelforge] url must start with http:// or https://")

    key = str(rf.get("api_key", "")).strip()
    key_file = rf.get("api_key_file")
    if not key and key_file:
        key = Path(key_file).read_text(encoding="utf-8").strip()
    if not key:
        raise ValueError(f"{path}: set [reelforge] api_key_file (or api_key)")

    away = str(rf.get("away_url", "")).strip().rstrip("/")
    if away and not away.startswith("https://"):
        raise ValueError(f"{path}: [reelforge] away_url must start with https:// (it goes over the internet)")

    return Config(
        server_url=url,
        away_url=away,
        api_key=key,
        media_dir=Path(player.get("media_dir", "/srv/backseat/media")),
        player_name=str(player.get("name", "backseat")),
        home_ssids=[str(s) for s in sync.get("home_ssids", [])],
        min_free_gb=float(sync.get("min_free_gb", 5.0)),
        require_data_disk=bool(player.get("require_data_disk", False)),
        timeout_seconds=float(sync.get("timeout_seconds", 30.0)),
        hwdec=_hwdec(playback.get("hwdec")),
        audio_device=str(playback.get("audio_device", "pipewire/backseat_headphones")),
        dvd_device=str(playback.get("dvd_device", "/dev/sr0")),
        transmitters=max(1, min(6, int(playback.get("transmitters", 2)))),
        web_port=int(playback.get("web_port", 8770)),
        games_url=str(games.get("url", "")).strip().rstrip("/"),
    )
