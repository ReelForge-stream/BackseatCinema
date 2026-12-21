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
| Player (mpv with our own big touch controls, one PipeWire output to both Bluetooth transmitters, lip-sync offset, volume cap) | ✅ this release |
| DVD playback (mpv + libdvdnav; libdvdcss optional) | ✅ this release |
| One-command setup and update (`setup.sh`, `backseat-update`) | ✅ this release |
| ReelForge Car Trip API | ✅ ReelForge 1.1.3 |
| FamilyHub "Road Trip" page for the kids' buddy screens | ✅ FamilyHub |
| On the road: phone hotspot downloads within a daily limit, shows that play while they download, Wi-Fi on the car screen | ✅ |
| Keep watching after a stop; read-only system (`--read-only`); NetBird for help from anywhere | ✅ |

Everything here is tested against fakes (no Pi needed); the first run on real hardware is the real test, so check the
screen, the sound on every headphone and a DVD before the first long drive.

## How the sync works

Every 2 minutes (and 1 minute after boot) `backseat-sync`:

1. checks where the Pi is: home Wi-Fi (`home_ssids`, or set on the screen) gets everything; a phone hotspot only this
   trip's picks within the day's phone-data limit, or nothing if phone data isn't allowed;
2. asks ReelForge for the Car Trip manifest: every ready copy with its size and SHA-256;
3. deletes shows no kid has picked any more, which frees space first;
4. downloads new shows in the order the kids picked them (a season's episodes in order), resuming any download the car drove away from, and checks every file's SHA-256 before it goes live;
5. writes `library.json` (what the show picker will read) and posters;
6. tells ReelForge what's on the player, so FamilyHub can show "in the car" next to each pick.

It never fills the drive past `min_free_gb`. It uses only Python's standard library, so there's nothing to `pip install`.

The copies are 720p HEVC (8-bit Main), which the Pi 5's CPU plays easily, at about 0.75 GB an hour. Each kid can pick 45 hours (set in ReelForge),
so three kids' full picks come to about 100 GB, on the USB M.2 drive (`setup.sh --data-disk`).

## Install

On the Pi, with 64-bit Raspberry Pi OS (Bookworm or newer, Lite is fine) on a 128 GB microSD card (A2/U3, e.g. SanDisk
Extreme); the system and the shows share it. Setup turns off the swap file and caps the log to spare the card:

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
  Names and colours come from Family Hub through ReelForge (1.1.5 or newer); until then kids show as "Kid 1", "Kid 2".
- **Taking turns:** when an episode or movie plays to the end, the next kid gets *Your turn to pick!*, or everyone can
  watch the next episode together (which uses up nobody's turn). With turns on, episodes play one at a time; tapping ✕
  partway doesn't pass the turn. Grown-ups → *Take turns: On/Off* (off: episodes play on, as before).
- **Picking:** tap a show or movie. A show opens its episodes with one big button: *Play* or *Keep watching · Episode N*.
  Episodes play on into the next one.
- **Watching:** tap the show and big buttons come up (they hide after 5 seconds): **Exit** top left (it asks "Stop the show?" first, so a bump can't end it), play/pause, back and forward 10 seconds, the timeline (tap to jump), volume, Episodes and the next episode. Shows resume where they stopped.
- **After a stop:** when the car comes back on, the screen asks *Keep watching Rocket Pups?* (anything watched in the
  last 6 hours that isn't finished). One tap carries on, for the kid who picked it.
- **Shows still coming:** everything the kids picked is on the screen even if it isn't downloaded yet. *Watch now* or
  *Coming · 45%* plays while it comes down; *Ready at home* waits for home Wi-Fi (no internet, or not enough phone data
  left today). A show ReelForge is still converting doesn't show until it's ready.
- **Games** (🎲): turn-based family games for the touch screen, played with no internet: tap who's playing (plus
  robots), and an *It's Milo's turn!* cover passes the screen between kids. Every move is saved; finished games go
  to the family's game site when the car is online. Pair once in Grown-ups → *Car games*. See
  [docs/CAR_GAMES.md](docs/CAR_GAMES.md).
- **DVD:** put a disc in the USB drive and a *Play the DVD* button appears.
- **Screen brightness:** the ☀ next to ↻ (no holding, kids can use it): five steps, plus *Night drive* and *Sunny day*.
  In a show, tap the show and then the ☀: each tap is the next step. How it dims depends on the screen: one with its
  own backlight, or an HDMI monitor that takes DDC/CI commands (`sudo ddcutil detect` says), really changes its
  brightness; any other screen gets a dark layer over the picture, which dims but can't go brighter.
- **Restarting:** hold the ↻ next to the 🔒 for 5 seconds (the show stops and its spot is saved).
- **Starting up:** our own boot animation instead of the Raspberry Pi logos (`config/plymouth`; remake the frames with
  `tools/boot-logo/make_boot_logo.py`), handing over straight to the picker.
- **Turning off:** hold the ⏻ next to the 🔒 for 5 seconds. The show stops (where they were is saved), the Pi shuts down
  cleanly, and the screen says when it's safe to unplug.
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
- **Sound mixer** (Grown-ups → *Open the mixer*): extra gain for quiet shows and quiet headphones, 0 to +30 dB in
  5 dB steps.
  - *Show sound* (input) boosts the show itself for every headphone, through a limiter (ffmpeg's alimiter in mpv) so
    loud scenes don't crackle.
  - *Transmitter A, B* (outputs) boost one transmitter's pair: PipeWire turns that sound card up past 100%. 0 dB here
    is 100%, which is louder than a freshly plugged-in transmitter (WirePlumber starts new ones at 40%).
  - A side panel adds them up per headphone colour. *Loudest allowed* still caps everything.

## On the road: Wi-Fi and phone data

The player decides by itself, so nobody has to think about it:

- **Home Wi-Fi** (the driveway): downloads everything, through ReelForge's home address.
- **Any other network** (a phone hotspot): only this trip's picks, next-up first, within the day's phone-data limit
  (2 GB to start; about 0.75 GB per hour of show), through ReelForge's away address (`away_url`, e.g.
  `https://home.reelforge.stream`). The phone hotspot is marked *metered*, so the Pi uses it gently.
- **No network:** everything on the player still plays.

**Grown-ups → Wi-Fi settings:** saved networks (tap *Home Wi-Fi* / *Phone hotspot* to change which is which, *Forget*),
*Add a network* with a big on-screen keyboard, and for phone hotspots: finish downloads *Never*, *Ask first* (Grown-ups →
*Allow phone data for this trip*, for 12 hours) or *Automatically*; *Play a show that isn't downloaded yet*; the daily
limit and today's meter.

A show that plays before it's downloaded comes down once: the player plays the part already on the Pi while the rest
arrives (`/stream/<id>.mp4` on the Pi waits for bytes that haven't come yet). If the signal drops for 90 seconds it
stops, and the show resumes from there later.

## Power cuts, updates and remote help

**Read-only protection.** The Pi loses power whenever the car turns off, which can corrupt its system over time. With
read-only protection, the system can't change at all while it runs; anything written goes to memory and is gone at
the next start. Shows, settings and Wi-Fi networks added on the screen live on their own drive, which stays writable.

1. Give the shows their own drive: an M.2 drive in a USB enclosure (or a USB flash drive) straight into a blue
   USB 3 port, not the hub; the powered hub takes the other blue port for the DVD drive and touch, the transmitters
   the black ones. `sudo ./setup.sh --data-disk /dev/sda` (check the name with `lsblk`;
   **erases that drive**, and asks you to type ERASE). The SD card then only holds the system, read-only. If the drive
   isn't plugged in at start, nothing downloads and the screen says the shows are asleep, so nothing lands on the card.
2. `sudo ./setup.sh --read-only`, then `sudo reboot`. Turn it off with `sudo ./setup.sh --writable` and a restart.

With protection on, `sudo backseat-update` turns it off, restarts, updates, turns it back on and restarts again (a few
minutes; keep the Pi on home Wi-Fi). What happened goes in `/srv/backseat/update.log`.

**NetBird.** Setup asks the first time whether to join your NetBird network (or run it with `--netbird`): it asks for the
management address (default `https://vpn.hardynetworks.net`) and a setup key, typed hidden and not saved. Then you can
SSH in and run `sudo backseat-update` from anywhere the car has internet.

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
| `sync.home_ssids` | `[]` | Home Wi-Fi: everything downloads here; other networks count as phone hotspots. Empty: every network is home |
| `sync.min_free_gb` | `5` | Space always left free |
| `playback.hwdec` | `no` | mpv video decoding. `no` = the CPU (plays 720p easily). The Pi's HEVC hardware (`auto-safe`, `drm`) showed a blue screen with sound under the kiosk |
| `playback.audio_device` | `pipewire/backseat_headphones` | Where the sound goes |
| `playback.dvd_device` | `/dev/sr0` | The DVD drive |
| `playback.transmitters` | `2` | Bluetooth transmitters the headphones screen expects |
| `reelforge.away_url` | empty | ReelForge from anywhere (https), for phone hotspots; empty = home only |
| `playback.web_port` | `8770` | The show picker's port (on the Pi only) |
| `games.url` | empty | The family game site, filled in when you pair (Grown-ups → *Car games*); see [docs/CAR_GAMES.md](docs/CAR_GAMES.md) |

Lip sync and the volume cap are set on the screen (grown-ups) and kept in `/srv/backseat/media/settings.json`.

## Development

```bash
python3 -m unittest discover -s tests -t .   # runs against a fake ReelForge, no Pi needed
```
