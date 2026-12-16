# Backseat Cinema

The kids' car media player: a Raspberry Pi 5 behind a 15.6" screen between the front headrests, with four Bluetooth headphones and a USB DVD drive.
Kids pick their shows at home on the FamilyHub buddy screens, [ReelForge](https://github.com/ReelForge-stream/ReelForge) makes a small
copy of each, and this player downloads them when the car is in the driveway.

```
FamilyHub buddy screens ──picks──▶ ReelForge (Car Trip) ──720p HEVC copies──▶ Backseat Cinema (Pi 5, in the car)
        ▲                                   ▲                                          │
        └──────── "in the car" status ──────┴────────── what's on the player ─────────┘
```

## Status

| Part | State |
|---|---|
| Car Trip sync (download picks, resume, SHA-256 check, delete unpicked, report back) | ✅ this release |
| Installer (`install.sh`) and systemd timer | ✅ this release |
| ReelForge Car Trip API | ✅ ReelForge `car-trip` branch |
| Show picker (full-screen touch UI, kiosk via `cage` + Chromium) | next |
| Player (mpv, hardware HEVC, one PipeWire output to both Bluetooth transmitters, lip-sync offset) | next |
| DVD playback (mpv + libdvdnav) | next |
| Read-only system partition, so switching the car off can't corrupt anything | next |
| FamilyHub "Road Trip" page for the kids' buddy screens | next (FamilyHub repo) |

## How the sync works

Every 2 minutes (and 1 minute after boot) `backseat-sync`:

1. checks the Pi is on your home Wi-Fi (`home_ssids`), so it doesn't burn a phone hotspot;
2. asks ReelForge for the Car Trip manifest: every ready copy with its size and SHA-256;
3. deletes shows no kid has picked any more, which frees space first;
4. downloads new shows in the order the kids picked them (a season's episodes in order), resuming any download the car drove away from, and checks every file's SHA-256 before it goes live;
5. writes `library.json` (what the show picker will read) and posters;
6. tells ReelForge what's on the player, so FamilyHub can show "in the car" next to each pick.

It never fills the drive past `min_free_gb`. It uses only Python's standard library, so there's nothing to `pip install`.

The copies are 720p HEVC (8-bit Main), which the Pi 5 decodes in hardware, at about 0.75 GB an hour. Each kid can pick 15 hours (set in ReelForge),
so two kids need roughly 25 GB of the 512 GB drive.

## Install

On the Pi, with 64-bit Raspberry Pi OS on the NVMe drive:

1. In ReelForge: **Server settings → API Keys → +**, and name it `Backseat Cinema`.
2. On the Pi:
   ```bash
   git clone https://github.com/ReelForge-stream/BackseatCinema.git
   cd BackseatCinema && sudo ./install.sh
   ```
   It asks for the ReelForge address, your home Wi-Fi name and the API key. The key is stored in `/etc/backseat/reelforge.key`, readable only by the player.
3. Check it: `sudo systemctl start backseat-sync && journalctl -u backseat-sync -f`

Run `install.sh` again to update. Settings and downloaded shows are kept.

**Away from home?** Put the Pi on your NetBird network ([install](https://docs.netbird.io/how-to/installation)) and use the NetBird name as the
ReelForge address. With `home_ssids` empty it then syncs over any connection (`sudo -u backseat python3 -m backseat --config /etc/backseat/backseat.toml --any-network` does a one-off).

## Settings

`/etc/backseat/backseat.toml` (see [config/backseat.example.toml](config/backseat.example.toml)):

| Setting | Default | Meaning |
|---|---|---|
| `reelforge.url` | | ReelForge address, port 8096 |
| `reelforge.api_key_file` | `/etc/backseat/reelforge.key` | File holding the API key |
| `player.name` | `backseat` | Name shown in FamilyHub |
| `player.media_dir` | `/srv/backseat/media` | Where shows go |
| `sync.home_ssids` | `[]` | Only sync on these Wi-Fi networks. Empty: any network |
| `sync.min_free_gb` | `5` | Space always left free |

## Development

```bash
python3 -m unittest discover -s tests -t .   # runs against a fake ReelForge, no Pi needed
```
