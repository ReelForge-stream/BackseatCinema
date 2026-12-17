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
| Car Trip sync (download picks, resume, SHA-256 check, delete unpicked, report back) | ✅ |
| Show picker (full-screen touch UI, kiosk via `cage` + Chromium, keep watching, next episode) | ✅ this release |
| Player (mpv with big touch controls, hardware HEVC, one PipeWire output to both Bluetooth transmitters, lip-sync offset, volume cap) | ✅ this release |
| DVD playback (mpv + libdvdnav; libdvdcss optional) | ✅ this release |
| One-command setup and update (`setup.sh`, `backseat-update`) | ✅ this release |
| ReelForge Car Trip API | ✅ ReelForge 1.1.3 |
| FamilyHub "Road Trip" page for the kids' buddy screens | ✅ FamilyHub |
| Read-only system partition, so switching the car off can't corrupt anything | next |

Everything here is tested against fakes (no Pi needed); the first run on real hardware is the real test, so check the
screen, the sound on every headphone and a DVD before the first long drive.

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

On the Pi, with 64-bit Raspberry Pi OS (Bookworm or newer, Lite is fine) on the NVMe drive:

1. In ReelForge: **Server settings → API Keys → +**, and name it `Backseat Cinema`.
2. On the Pi:
   ```bash
   sudo apt install -y git
   git clone https://github.com/ReelForge-stream/BackseatCinema.git
   cd BackseatCinema && sudo ./setup.sh
   ```
   The first time it asks for ReelForge's address on your home network (for example `http://192.168.1.20:8096`, so downloads
   don't go out to the internet and back), your home Wi-Fi name, and the API key (typed hidden, stored in
   `/etc/backseat/reelforge.key`, readable only by the player). Then the screen switches to the show picker.
3. Pair two headphones to each Bluetooth transmitter (with their own pair buttons) and plug both transmitters into the Pi.

**Update:** `sudo backseat-update` (a `git pull`, then setup again). Settings and downloaded shows are kept.

Setup options: `--dvd-css` also installs libdvdcss, which most store-bought DVDs need (whether that's legal depends on where you
live); `--no-kiosk` leaves the screen alone, for trying the sync on a Pi you use for other things.

What setup does: installs the packages (mpv, cage, Chromium, PipeWire), makes a `backseat` user with no password, copies the
app to `/opt/backseat`, sets up the sound and the player, turns off any desktop sign-in screen, and starts
`backseat-kiosk` (the screen) and `backseat-sync.timer`.

## On the screen

- **Who's picking?** With two or more kids on the player, it starts here: each kid's star in their Family Hub colour,
  how many shows they picked, and *Everyone's shows* for watching together. Tapping a star shows that kid's own picks
  (*My picks*, *Shows*, *Movies*, or *Everyone's*); coloured dots on each poster show who picked it. *Not Ava?* goes back.
  Names and colours come from Family Hub through ReelForge (1.1.4 or newer); until then kids show as "Kid 1", "Kid 2".
- **Taking turns:** when an episode or movie plays to the end, the next kid gets *Your turn to pick!*, or everyone can
  watch the next episode together (which uses up nobody's turn). With turns on, episodes play one at a time; tapping ✕
  partway doesn't pass the turn. Grown-ups → *Take turns: On/Off* (off: episodes play on, as before).
- **Picking:** tap a show or movie. A show opens its episodes with one big button: *Play* or *Keep watching · Episode N*.
  Episodes play on into the next one.
- **Watching:** tap the picture to pause; the ✕ at the top goes back to the picker. Shows resume where they stopped.
- **DVD:** put a disc in the USB drive and a *Play the DVD* button appears.
- **Grown-ups:** hold the 🔒 for 3 seconds: headphones, the loudest the headphones can go, *Sync now* and storage.
- **Headphones** (Grown-ups → *Set up headphones*): each transmitter, plugged in or not, with its two headphones
  (colour stickers: A = Red and Blue, B = Green and Yellow).
  - *Play test sound* plays a chime on that transmitter only; kids tap *I hear it* on their headphone. The Pi sees the
    transmitters but never the headphones paired to them, so this is how a silent headphone is found.
  - *Pair a headphone*: five steps with pictures of which light should flash, ending with a chime to check.
  - *Fix a sound problem*: silent, no sound, crackling, lip sync, too quiet, transmitter missing; with *Restart sound*
    (PipeWire) and *Restart Pi* buttons where they help.
  - *Lip-sync check*: a circle flashes with a beep; nudge until they land together, then *Save*. Bluetooth headphones lag,
    so sound plays early (180 ms to start). Check it again with a real show.

Logs: `journalctl -u backseat-kiosk -f` (screen and player) and `journalctl -u backseat-sync -f`.
With a keyboard plugged in, Ctrl+Alt+F2 gives a console.

**Sound:** setup adds a PipeWire output called `backseat_headphones` that plays to every USB audio device at once (the two
transmitters), and makes it the default output so the lip-sync beep goes there too. If a headphone is silent, start with
Grown-ups → *Set up headphones*; from a console, `wpctl status` should show both transmitters under *Sinks*.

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
| `playback.hwdec` | `auto-safe` | mpv hardware decoding |
| `playback.audio_device` | `pipewire/backseat_headphones` | Where the sound goes |
| `playback.dvd_device` | `/dev/sr0` | The DVD drive |
| `playback.transmitters` | `2` | Bluetooth transmitters the headphones screen expects |
| `playback.web_port` | `8770` | The show picker's port (on the Pi only) |

Lip sync and the volume cap are set on the screen (grown-ups) and kept in `/srv/backseat/media/settings.json`.

## Development

```bash
python3 -m unittest discover -s tests -t .   # runs against a fake ReelForge, no Pi needed
```
