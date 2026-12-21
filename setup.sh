#!/usr/bin/env bash
# Backseat Cinema setup for a Raspberry Pi 5 with Raspberry Pi OS (64-bit). Installs everything:
#   - the show picker on the screen (cage + Chromium, full screen at boot, touch), after our boot animation
#   - the player (mpv with big touch controls), hardware HEVC decoding, the USB DVD drive
#   - sound to both Bluetooth transmitters at once (PipeWire), with a lip-sync offset and a volume cap
#   - the Car Trip sync with ReelForge (every 2 minutes; on a phone hotspot within a daily data limit)
#   - Wi-Fi the car screen can change (Grown-ups → Wi-Fi), and optionally NetBird for help from anywhere
#
# First time:     git clone https://github.com/ReelForge-stream/BackseatCinema.git
#                 cd BackseatCinema && sudo ./setup.sh
# Update later:   sudo backseat-update        (git pull, then this script again)
#
# Run it again any time: it updates the code and keeps your settings and downloaded shows.
# Options:
#   --dvd-css          also install libdvdcss, which most store-bought DVDs need (whether that's legal depends on where you live)
#   --no-kiosk         don't take over the screen (for trying the sync on a Pi you use for other things)
#   --netbird          join your NetBird network (asked the first time anyway); --no-netbird never asks
#   --data-disk DEV    ERASE a USB drive (e.g. /dev/sda: an M.2 drive in a USB enclosure) and keep the shows on it
#   --read-only        protect the system from the car cutting power (needs the shows on their own drive or partition)
#   --writable         turn that protection off again
set -euo pipefail

APP_DIR=/opt/backseat
CONF_DIR=/etc/backseat
MEDIA_ROOT=/srv/backseat
USER_NAME=backseat
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

DVD_CSS=0
KIOSK=1
NETBIRD=ask
DATA_DISK=""
DATA_PARTITION='type=L'  # sfdisk script for the shows drive (tests/test_setup.py runs it on a disk image)
READ_ONLY=""
AFTER_UPDATE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dvd-css) DVD_CSS=1 ;;
    --no-kiosk) KIOSK=0 ;;
    --netbird) NETBIRD=yes ;;
    --no-netbird) NETBIRD=no ;;
    --data-disk) DATA_DISK="${2:-}"; shift ;;
    --read-only) READ_ONLY=on ;;
    --writable) READ_ONLY=off ;;
    --after-update) AFTER_UPDATE=1; NETBIRD=no ;;  # from backseat-update: no questions
    -h|--help) sed -n '2,26p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1 (try --help)" >&2; exit 1 ;;
  esac
  shift
done
INTERACTIVE=0
[[ -t 0 && $AFTER_UPDATE -eq 0 ]] && INTERACTIVE=1

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
warn() { printf '\033[33m! %s\033[0m\n' "$*"; }

if [[ $EUID -ne 0 ]]; then
  echo "Run with sudo: sudo ./setup.sh" >&2
  exit 1
fi
[[ "$(uname -m)" == "aarch64" ]] || warn "This is meant for 64-bit Raspberry Pi OS on a Pi 5 (found $(uname -m)). Continuing anyway."

overlay_on() { [[ "$(findmnt -n -o FSTYPE /)" == "overlay" ]]; }
if overlay_on; then
  if [[ "$READ_ONLY" == "off" ]]; then
    raspi-config nonint disable_overlayfs
    say "Read-only protection is off after the next restart: sudo reboot"
    exit 0
  fi
  echo "Read-only protection is on, so changes here would vanish at the next restart." >&2
  echo "To update: sudo backseat-update (it handles it). To change setup: sudo ./setup.sh --writable, restart, then run setup." >&2
  exit 1
fi

# ---------- Packages ----------
say "Installing packages (this takes a while the first time)"
apt-get update -qq
BROWSER_PKG=chromium
apt-cache show chromium >/dev/null 2>&1 || BROWSER_PKG=chromium-browser
apt-get install -y -qq \
  python3 wireless-tools network-manager udev unzip curl sudo git rsync \
  mpv cage "$BROWSER_PKG" fonts-noto-color-emoji \
  pipewire pipewire-pulse wireplumber pulseaudio-utils ddcutil >/dev/null
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
  || { echo "Python 3.11 or newer is needed (Raspberry Pi OS Bookworm or later)." >&2; exit 1; }
PW_VERSION="$(pipewire --version 2>/dev/null | sed -n 's/.*libpipewire \([0-9.]*\).*/\1/p' | head -n 1)"
if [[ -n "$PW_VERSION" ]] && ! printf '0.3.68\n%s\n' "$PW_VERSION" | sort -V -C; then
  warn "PipeWire $PW_VERSION is too old to send sound to both transmitters at once (needs 0.3.68+). Update Raspberry Pi OS."
fi

if [[ $DVD_CSS -eq 1 ]]; then
  say "Installing libdvdcss (for store-bought DVDs)"
  echo "libdvd-pkg libdvd-pkg/build boolean true" | debconf-set-selections
  echo "libdvd-pkg libdvd-pkg/first-install note" | debconf-set-selections
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq libdvd-pkg >/dev/null
  DEBIAN_FRONTEND=noninteractive dpkg-reconfigure -f noninteractive libdvd-pkg >/dev/null
fi

# ---------- The backseat user ----------
say "Setting up the $USER_NAME user"
if ! id "$USER_NAME" &>/dev/null; then
  useradd --system --create-home --home-dir "$MEDIA_ROOT" --shell /bin/bash "$USER_NAME"
  passwd -l "$USER_NAME" >/dev/null  # no password: nobody signs in as it
else
  usermod --shell /bin/bash "$USER_NAME"  # older installs used nologin; the screen session needs a shell
fi
getent group i2c >/dev/null || groupadd --system i2c  # /dev/i2c-*: HDMI monitor brightness (ddcutil)
for g in video render input audio cdrom i2c; do
  getent group "$g" >/dev/null && usermod -aG "$g" "$USER_NAME"
done
install -d -o "$USER_NAME" -g "$USER_NAME" -m 755 "$MEDIA_ROOT" "$MEDIA_ROOT/media"
HOME_DIR="$(getent passwd "$USER_NAME" | cut -d: -f6)"
install -d -o "$USER_NAME" -g "$USER_NAME" "$HOME_DIR/.config"
loginctl enable-linger "$USER_NAME"  # keeps its sound server running

# ---------- A drive of its own for the shows (--data-disk) ----------
if [[ -n "$DATA_DISK" ]]; then
  say "Setting up $DATA_DISK for the shows"
  [[ -b "$DATA_DISK" && "$(lsblk -no TYPE "$DATA_DISK" | head -n 1)" == "disk" ]] || { echo "$DATA_DISK isn't a whole drive (try lsblk)." >&2; exit 1; }
  root_disk="/dev/$(lsblk -no PKNAME "$(findmnt -n -o SOURCE /)")"
  [[ "$(readlink -f "$DATA_DISK")" != "$(readlink -f "$root_disk")" ]] || { echo "$DATA_DISK holds the system itself; pick another drive." >&2; exit 1; }
  if lsblk -no MOUNTPOINT "$DATA_DISK" | grep -q .; then echo "Something on $DATA_DISK is in use (mounted). Unmount it first." >&2; exit 1; fi
  lsblk -o NAME,SIZE,MODEL "$DATA_DISK"
  read -rp "Everything on $DATA_DISK will be ERASED. Type ERASE to go on: " ok
  [[ "$ok" == "ERASE" ]] || { echo "Stopped; nothing changed."; exit 1; }
  systemctl stop backseat-kiosk.service backseat-sync.timer backseat-sync.service 2>/dev/null || true
  # Old partitions' signatures first (a drive from a Windows PC has NTFS and EFI ones), then the drive's own.
  for old in $(lsblk -lnpo NAME,TYPE "$DATA_DISK" | awk '$2 == "part" { print $1 }'); do wipefs -a "$old" >/dev/null 2>&1 || true; done
  wipefs -a "$DATA_DISK" >/dev/null
  # One partition over the whole drive. GPT wants "L" (Linux filesystem); the old MBR code 83 is "Invalid argument".
  # --wipe-partitions: the new partition starts where Windows' boot partition was; clear its leftover signature.
  echo "$DATA_PARTITION" | sfdisk -q --wipe-partitions always --label gpt "$DATA_DISK"
  udevadm settle
  part="$(lsblk -lnpo NAME,TYPE "$DATA_DISK" | awk '$2 == "part" { print $1; exit }')"
  echo "Formatting $part. Clearing a big SSD over USB can take a few minutes; it shows when it's done."
  mkfs.ext4 -F -L backseat-data "$part"
  tmpmnt="$(mktemp -d)"
  mount "$part" "$tmpmnt"
  # What's there already: settings, and any shows downloaded to the SD card (can be many GB).
  echo "Moving $(du -sh "$MEDIA_ROOT" 2>/dev/null | cut -f1) already on the SD card to the drive..."
  rsync -a --info=progress2 --no-inc-recursive "$MEDIA_ROOT/" "$tmpmnt/"
  umount "$tmpmnt"
  rmdir "$tmpmnt"
  sed -i '\| /srv/backseat |d' /etc/fstab
  echo "LABEL=backseat-data $MEDIA_ROOT ext4 defaults,noatime,nofail,commit=10 0 2" >> /etc/fstab
  systemctl daemon-reload
  mount "$MEDIA_ROOT"
  echo "The shows now live on $DATA_DISK."
fi

# ---------- The app ----------
say "Copying Backseat Cinema to $APP_DIR"
install -d -m 755 "$APP_DIR" "$CONF_DIR"
rm -rf "${APP_DIR:?}/backseat" "${APP_DIR:?}/bin"
cp -r "$SRC/backseat" "$SRC/bin" "$APP_DIR/"
find "$APP_DIR" -name '__pycache__' -prune -exec rm -rf {} +
chmod 755 "$APP_DIR/bin/"*
echo "$SRC" > "$CONF_DIR/source"
install -m 755 "$SRC/bin/backseat-update" /usr/local/bin/backseat-update

# ---------- Settings ----------
if [[ ! -f "$CONF_DIR/backseat.toml" ]]; then
  say "Settings"
  echo "ReelForge's address ON YOUR HOME NETWORK, so downloads go straight there (not the public address)."
  read -rp "ReelForge address (for example http://192.168.1.20:8096): " url
  read -rp "Home Wi-Fi name to sync on (leave blank to sync on any network): " ssid
  echo "ReelForge's address from anywhere, for downloads on a phone hotspot (https only)."
  read -rp "Away address (for example https://home.reelforge.stream, blank for home only): " away
  # Python writes the values, so quotes or symbols in a Wi-Fi name can't break the file.
  BS_URL="$url" BS_SSID="$ssid" BS_AWAY="$away" python3 - "$SRC/config/backseat.example.toml" > "$CONF_DIR/backseat.toml" <<'PY'
import json, os, re, sys
text = open(sys.argv[1], encoding="utf-8").read()
url = os.environ["BS_URL"].strip().rstrip("/")
ssid = os.environ["BS_SSID"].strip()
away = os.environ["BS_AWAY"].strip().rstrip("/")
text = re.sub(r"(?m)^url = .*$", lambda m: "url = " + json.dumps(url), text)
text = re.sub(r"(?m)^away_url = .*$", lambda m: "away_url = " + json.dumps(away), text)
text = re.sub(r"(?m)^home_ssids = .*$", lambda m: "home_ssids = " + json.dumps([ssid] if ssid else []), text)
sys.stdout.write(text)
PY
  chmod 644 "$CONF_DIR/backseat.toml"
else
  echo "Keeping your settings in $CONF_DIR/backseat.toml"
  # Settings files from before the player: add the [playback] section.
  if ! grep -q '^\[playback\]' "$CONF_DIR/backseat.toml"; then
    sed -n '/^\[playback\]/,$p' "$SRC/config/backseat.example.toml" | { echo; cat; } >> "$CONF_DIR/backseat.toml"
    echo "Added the [playback] settings."
  fi
  # Settings files from before phone hotspots: ask once for ReelForge's away address.
  if ! grep -q '^away_url' "$CONF_DIR/backseat.toml"; then
    away=""
    if [[ $INTERACTIVE -eq 1 ]]; then
      echo "New: downloads on a phone hotspot need ReelForge's address from anywhere (https only)."
      read -rp "Away address (for example https://home.reelforge.stream, blank for home only): " away
    fi
    BS_AWAY="$away" python3 - "$CONF_DIR/backseat.toml" <<'PY'
import json, os, re, sys
p = sys.argv[1]
text = open(p, encoding="utf-8").read()
line = "away_url = " + json.dumps(os.environ["BS_AWAY"].strip().rstrip("/"))
text = re.sub(r"(?m)^(url = .*)$", lambda m: m.group(1) + "\n" + line, text, count=1)
open(p, "w", encoding="utf-8").write(text)
PY
  fi
fi

# Shows on their own drive: the player won't download or play without it (so nothing lands on the SD card).
if findmnt -n "$MEDIA_ROOT" >/dev/null && ! grep -q '^require_data_disk' "$CONF_DIR/backseat.toml"; then
  sed -i 's|^\(media_dir = .*\)$|\1\nrequire_data_disk = true|' "$CONF_DIR/backseat.toml"
fi

if [[ ! -s "$CONF_DIR/reelforge.key" ]]; then
  say "ReelForge API key"
  echo "In ReelForge: Server settings → API Keys → + → name it \"Backseat Cinema\", then paste the key here."
  read -rsp "API key (hidden): " key; echo
  install -m 600 -o "$USER_NAME" -g "$USER_NAME" /dev/null "$CONF_DIR/reelforge.key"
  printf '%s\n' "$key" > "$CONF_DIR/reelforge.key"
fi

# ---------- Sound: every Bluetooth transmitter at once ----------
say "Setting up sound for the headphones"
install -D -o "$USER_NAME" -g "$USER_NAME" -m 644 "$SRC/config/pipewire/backseat-headphones.conf" \
  "$HOME_DIR/.config/pipewire/pipewire.conf.d/backseat-headphones.conf"
# Keep the transmitters awake with no headphones on: their outputs never close (WirePlumber 0.5 reads the .conf,
# 0.4 on Bookworm the .lua), and USB power saving never switches them off.
install -D -o "$USER_NAME" -g "$USER_NAME" -m 644 "$SRC/config/wireplumber/51-backseat-awake.conf" \
  "$HOME_DIR/.config/wireplumber/wireplumber.conf.d/51-backseat-awake.conf"
install -D -o "$USER_NAME" -g "$USER_NAME" -m 644 "$SRC/config/wireplumber/51-backseat-awake.lua" \
  "$HOME_DIR/.config/wireplumber/main.lua.d/51-backseat-awake.lua"
chown -R "$USER_NAME:$USER_NAME" "$HOME_DIR/.config/wireplumber"
install -m 644 "$SRC/config/udev/50-backseat-usb-audio.rules" /etc/udev/rules.d/50-backseat-usb-audio.rules
udevadm control --reload-rules
udevadm trigger --subsystem-match=usb --action=add || true

# ---------- Screen brightness (the sun button) ----------
# HDMI monitors that take brightness commands (DDC/CI) are reached through /dev/i2c-*: load i2c-dev at boot; the
# i2c group (above) may use it. A screen with its own backlight (DSI) gets a udev rule. Neither: the picture dims.
say "Setting up screen brightness"
echo i2c-dev > /etc/modules-load.d/backseat-brightness.conf
modprobe i2c-dev 2>/dev/null || true
install -m 644 "$SRC/config/udev/51-backseat-backlight.rules" /etc/udev/rules.d/51-backseat-backlight.rules
udevadm control --reload-rules
udevadm trigger --subsystem-match=backlight --action=add || true

# ---------- The player: mpv with big touch controls ----------
say "Setting up the player"
MPV_DIR="$HOME_DIR/.config/mpv"
install -d -o "$USER_NAME" -g "$USER_NAME" "$MPV_DIR" "$MPV_DIR/script-opts" "$MPV_DIR/scripts"
install -o "$USER_NAME" -g "$USER_NAME" -m 644 "$SRC/config/mpv/mpv.conf" "$SRC/config/mpv/input.conf" "$MPV_DIR/"
# Our own big touch controls (Exit, play/pause, ±10 s, timeline, volume, next episode). They replace uosc, which
# earlier versions downloaded: take it out, or both would draw.
install -o "$USER_NAME" -g "$USER_NAME" -m 644 "$SRC/config/mpv/scripts/backseat-controls.lua" "$MPV_DIR/scripts/backseat-controls.lua"
rm -rf "$MPV_DIR/scripts/uosc" "$MPV_DIR/script-opts/uosc.conf" "$MPV_DIR/script-opts/osc.conf" "$MPV_DIR/fonts/uosc_icons.otf" "$MPV_DIR/fonts/uosc_textures.ttf"
sed -i 's/^osc=yes/osc=no/' "$MPV_DIR/mpv.conf"

# ---------- Restart and power buttons ----------
# The headphones screen's "Restart Pi" and the ⏻ next to the lock: the backseat user may run exactly these two
# commands as root.
SUDOERS=/etc/sudoers.d/backseat
printf '%s ALL=(root) NOPASSWD: /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff\n' "$USER_NAME" > "$SUDOERS.tmp"
chmod 440 "$SUDOERS.tmp"
if visudo -cf "$SUDOERS.tmp" >/dev/null; then mv "$SUDOERS.tmp" "$SUDOERS"; else rm -f "$SUDOERS.tmp"; warn "Couldn't add the Restart Pi and power-off permission."; fi

# ---------- Go easy on the SD card ----------
# Everything runs from a microSD card, which wears with every write: no swap file (8 GB of memory is plenty)
# and a cap on the system log.
if systemctl list-unit-files dphys-swapfile.service >/dev/null 2>&1 && systemctl is-enabled dphys-swapfile.service >/dev/null 2>&1; then
  dphys-swapfile swapoff >/dev/null 2>&1 || true
  systemctl disable --now dphys-swapfile.service >/dev/null 2>&1 || true
  echo "Turned off the swap file (saves the SD card)."
fi
install -d /etc/systemd/journald.conf.d
printf '[Journal]\nSystemMaxUse=100M\n' > /etc/systemd/journald.conf.d/backseat.conf
systemctl restart systemd-journald 2>/dev/null || true

# ---------- Wi-Fi from the car screen ----------
# Grown-ups → Wi-Fi joins, adds and forgets networks through NetworkManager, as the backseat user.
install -m 644 "$SRC/config/polkit/50-backseat-wifi.rules" /etc/polkit-1/rules.d/50-backseat-wifi.rules

# ---------- NetBird: reach the Pi from anywhere it has internet ----------
if [[ "$NETBIRD" == "ask" ]]; then
  NETBIRD=no
  if [[ $INTERACTIVE -eq 1 ]] && ! command -v netbird >/dev/null; then
    read -rp "Join your NetBird network, to reach this Pi from anywhere? [Y/n] " yn
    [[ "$yn" =~ ^[Nn] ]] || NETBIRD=yes
  fi
fi
if [[ "$NETBIRD" == "yes" ]]; then
  say "NetBird"
  if ! command -v netbird >/dev/null; then
    curl -fsSL https://pkgs.netbird.io/debian/public.key | gpg --dearmor --yes --output /usr/share/keyrings/netbird-archive-keyring.gpg
    echo 'deb [signed-by=/usr/share/keyrings/netbird-archive-keyring.gpg] https://pkgs.netbird.io/debian stable main' > /etc/apt/sources.list.d/netbird.list
    apt-get update -qq
    apt-get install -y -qq netbird >/dev/null
  fi
  netbird service install >/dev/null 2>&1 || true
  netbird service start >/dev/null 2>&1 || true
  read -rp "NetBird management address [https://vpn.hardynetworks.net]: " mgmt
  mgmt="${mgmt:-https://vpn.hardynetworks.net}"
  echo "In NetBird: Setup Keys → Create Setup Key, then paste it here (it isn't saved)."
  read -rsp "Setup key (hidden): " nbkey; echo
  if [[ -n "$nbkey" ]] && netbird up --management-url "$mgmt" --setup-key "$nbkey"; then
    echo "Joined NetBird as $(hostname). It shows up in your NetBird dashboard."
  else
    warn "Didn't join NetBird. Run setup again with --netbird to try again."
  fi
  unset nbkey
fi

# ---------- Read-only protection: the car cutting power can't harm the system ----------
if [[ "$READ_ONLY" == "on" ]]; then
  say "Read-only protection"
  if ! findmnt -n "$MEDIA_ROOT" >/dev/null; then
    warn "Not turned on: the shows live on the system drive, and read-only mode would wipe them at every restart."
    warn "Give them a drive of their own first: a USB flash drive or SSD in the free blue USB port, then"
    warn "sudo ./setup.sh --data-disk /dev/sda (check the name with lsblk), then sudo ./setup.sh --read-only."
  else
    # Wi-Fi networks added on the car screen are kept on the shows' drive, where they survive restarts.
    install -d -m 700 "$MEDIA_ROOT/network"
    cp -an /etc/NetworkManager/system-connections/. "$MEDIA_ROOT/network/" 2>/dev/null || true
    chmod 600 "$MEDIA_ROOT/network/"* 2>/dev/null || true
    printf '[keyfile]\npath=%s/network\n' "$MEDIA_ROOT" > /etc/NetworkManager/conf.d/backseat.conf
    raspi-config nonint enable_overlayfs
    echo "On after the next restart (sudo reboot). Updates: sudo backseat-update handles it."
  fi
elif [[ "$READ_ONLY" == "off" ]]; then
  raspi-config nonint disable_overlayfs
  echo "Read-only protection is off after the next restart."
fi

# ---------- Services ----------
say "Installing services"
install -m 644 "$SRC/systemd/backseat-sync.service" "$SRC/systemd/backseat-sync.timer" /etc/systemd/system/
install -m 644 "$SRC/systemd/backseat-kiosk.service" "$SRC/systemd/backseat-update-resume.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now backseat-sync.timer >/dev/null
systemctl enable backseat-update-resume.service >/dev/null  # does nothing unless an update is waiting

if [[ $KIOSK -eq 1 ]]; then
  # ---------- Boot screen ----------
  # Our animation instead of the Raspberry Pi logos: a Plymouth theme (config/plymouth), no rainbow square, no
  # raspberries, no blinking cursor. The kiosk service tells Plymouth to step aside, keeping its last frame up until
  # the picker draws, so it's one smooth hand-off.
  say "Boot animation"
  apt-get install -y -qq plymouth >/dev/null
  THEME_DIR=/usr/share/plymouth/themes/backseat
  rm -rf "$THEME_DIR"
  install -d "$THEME_DIR"
  install -m 644 "$SRC/config/plymouth/backseat.plymouth" "$SRC/config/plymouth/backseat.script" "$SRC"/config/plymouth/backseat/*.png "$THEME_DIR/"
  # The theme lives in the boot image (initramfs), so it's rebuilt whenever the frames change.
  if command -v plymouth-set-default-theme >/dev/null; then
    plymouth-set-default-theme backseat
  else
    install -d /etc/plymouth
    printf '[Daemon]\nTheme=backseat\nShowDelay=0\n' > /etc/plymouth/plymouthd.conf
  fi
  update-initramfs -u >/dev/null 2>&1 || warn "Couldn't rebuild the boot image; the boot animation shows after the next kernel update."
  BOOT_FW=/boot/firmware; [[ -d $BOOT_FW ]] || BOOT_FW=/boot
  if [[ -f $BOOT_FW/cmdline.txt ]]; then
    CMDLINE="$(head -n 1 "$BOOT_FW/cmdline.txt")"
    for opt in quiet splash plymouth.ignore-serial-consoles logo.nologo vt.global_cursor_default=0; do
      [[ " $CMDLINE " == *" $opt "* ]] || CMDLINE="$CMDLINE $opt"
    done
    printf '%s\n' "$CMDLINE" > "$BOOT_FW/cmdline.txt"
  fi
  if [[ -f $BOOT_FW/config.txt ]] && ! grep -q '^disable_splash=1' "$BOOT_FW/config.txt"; then
    printf '\n# Backseat Cinema: no rainbow square at power-on (our boot animation follows)\ndisable_splash=1\n' >> "$BOOT_FW/config.txt"
  fi

  # The screen is the show picker: no desktop, no sign-in screen.
  if systemctl is-enabled display-manager.service &>/dev/null; then
    warn "Turning off the desktop sign-in screen: this Pi now boots straight into Backseat Cinema."
    systemctl disable display-manager.service >/dev/null 2>&1 || true
  fi
  systemctl set-default graphical.target >/dev/null
  systemctl enable backseat-kiosk.service >/dev/null
  [[ $AFTER_UPDATE -eq 1 ]] || systemctl restart backseat-kiosk.service
else
  systemctl disable --now backseat-kiosk.service >/dev/null 2>&1 || true
fi

say "Done"
cat <<EOF
Backseat Cinema is installed.
  The screen:        the show picker starts at boot. Hold the 🔒 for 3 seconds for the grown-ups screen
                     (headphones, lip sync, loudest volume, Sync now).
  Headphones:        plug both Bluetooth transmitters into the black USB ports, then Grown-ups → Set up
                     headphones walks you through pairing and testing each one. Sound goes to all of them.
  Shows:             synced from ReelForge every 2 minutes on home Wi-Fi; on a phone hotspot, this trip's
                     picks within 2 GB a day (Grown-ups → Wi-Fi to change).
                     Log: journalctl -u backseat-sync -f
  Screen log:        journalctl -u backseat-kiosk -f
  Settings:          $CONF_DIR/backseat.toml
  Update:            sudo backseat-update
EOF
[[ $DVD_CSS -eq 1 ]] || echo "  DVDs:              home-made DVDs play now; most store-bought ones need: sudo ./setup.sh --dvd-css"
if [[ "$READ_ONLY" != "on" ]] && ! findmnt -n "$MEDIA_ROOT" >/dev/null; then
  echo "  Power cuts:        to protect the system, give the shows their own drive, then use --read-only (see README)"
fi
