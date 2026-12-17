#!/usr/bin/env bash
# Backseat Cinema setup for a Raspberry Pi 5 with Raspberry Pi OS (64-bit). Installs everything:
#   - the show picker on the screen (cage + Chromium, full screen at boot, touch)
#   - the player (mpv with big touch controls), hardware HEVC decoding, the USB DVD drive
#   - sound to both Bluetooth transmitters at once (PipeWire), with a lip-sync offset and a volume cap
#   - the Car Trip sync with ReelForge (every 2 minutes on home Wi-Fi)
#
# First time:     git clone https://github.com/ReelForge-stream/BackseatCinema.git
#                 cd BackseatCinema && sudo ./setup.sh
# Update later:   sudo backseat-update        (git pull, then this script again)
#
# Run it again any time: it updates the code and keeps your settings and downloaded shows.
# Options:
#   --dvd-css     also install libdvdcss, which most store-bought DVDs need (whether that's legal depends on where you live)
#   --no-kiosk    don't take over the screen (for trying the sync on a Pi you use for other things)
set -euo pipefail

APP_DIR=/opt/backseat
CONF_DIR=/etc/backseat
MEDIA_ROOT=/srv/backseat
USER_NAME=backseat
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UOSC_URL=https://github.com/tomasklaen/uosc/releases/latest/download/uosc.zip

DVD_CSS=0
KIOSK=1
for a in "$@"; do
  case "$a" in
    --dvd-css) DVD_CSS=1 ;;
    --no-kiosk) KIOSK=0 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "Unknown option: $a (try --help)" >&2; exit 1 ;;
  esac
done

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
warn() { printf '\033[33m! %s\033[0m\n' "$*"; }

if [[ $EUID -ne 0 ]]; then
  echo "Run with sudo: sudo ./setup.sh" >&2
  exit 1
fi
[[ "$(uname -m)" == "aarch64" ]] || warn "This is meant for 64-bit Raspberry Pi OS on a Pi 5 (found $(uname -m)). Continuing anyway."

# ---------- Packages ----------
say "Installing packages (this takes a while the first time)"
apt-get update -qq
BROWSER_PKG=chromium
apt-cache show chromium >/dev/null 2>&1 || BROWSER_PKG=chromium-browser
apt-get install -y -qq \
  python3 wireless-tools udev unzip curl sudo \
  mpv cage "$BROWSER_PKG" fonts-noto-color-emoji \
  pipewire pipewire-pulse wireplumber pulseaudio-utils >/dev/null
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
for g in video render input audio cdrom; do
  getent group "$g" >/dev/null && usermod -aG "$g" "$USER_NAME"
done
install -d -o "$USER_NAME" -g "$USER_NAME" -m 755 "$MEDIA_ROOT" "$MEDIA_ROOT/media"
HOME_DIR="$(getent passwd "$USER_NAME" | cut -d: -f6)"
install -d -o "$USER_NAME" -g "$USER_NAME" "$HOME_DIR/.config"
loginctl enable-linger "$USER_NAME"  # keeps its sound server running

# ---------- The app ----------
say "Copying Backseat Cinema to $APP_DIR"
install -d -m 755 "$APP_DIR" "$CONF_DIR"
rm -rf "${APP_DIR:?}/backseat" "${APP_DIR:?}/bin"
cp -r "$SRC/backseat" "$SRC/bin" "$APP_DIR/"
find "$APP_DIR" -name '__pycache__' -prune -exec rm -rf {} +
chmod 755 "$APP_DIR/bin/"*
echo "$SRC" > "$CONF_DIR/source"
cat > /usr/local/bin/backseat-update <<'UPD'
#!/usr/bin/env bash
# Update Backseat Cinema: pull the latest code where it was cloned, then run setup again.
set -euo pipefail
[[ $EUID -eq 0 ]] || exec sudo "$0" "$@"
SRC="$(cat /etc/backseat/source)"
OWNER="$(stat -c %U "$SRC")"
sudo -u "$OWNER" git -C "$SRC" pull --ff-only
exec "$SRC/setup.sh" "$@"
UPD
chmod 755 /usr/local/bin/backseat-update

# ---------- Settings ----------
if [[ ! -f "$CONF_DIR/backseat.toml" ]]; then
  say "Settings"
  echo "ReelForge's address ON YOUR HOME NETWORK, so downloads go straight there (not the public address)."
  read -rp "ReelForge address (for example http://192.168.1.20:8096): " url
  read -rp "Home Wi-Fi name to sync on (leave blank to sync on any network): " ssid
  # Python writes the values, so quotes or symbols in a Wi-Fi name can't break the file.
  BS_URL="$url" BS_SSID="$ssid" python3 - "$SRC/config/backseat.example.toml" > "$CONF_DIR/backseat.toml" <<'PY'
import json, os, re, sys
text = open(sys.argv[1], encoding="utf-8").read()
url = os.environ["BS_URL"].strip().rstrip("/")
ssid = os.environ["BS_SSID"].strip()
text = re.sub(r"(?m)^url = .*$", lambda m: "url = " + json.dumps(url), text)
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

# ---------- The player: mpv with big touch controls ----------
say "Setting up the player"
MPV_DIR="$HOME_DIR/.config/mpv"
install -d -o "$USER_NAME" -g "$USER_NAME" "$MPV_DIR" "$MPV_DIR/script-opts" "$MPV_DIR/scripts"
install -o "$USER_NAME" -g "$USER_NAME" -m 644 "$SRC/config/mpv/mpv.conf" "$SRC/config/mpv/input.conf" "$MPV_DIR/"
install -o "$USER_NAME" -g "$USER_NAME" -m 644 "$SRC/config/mpv/uosc.conf" "$MPV_DIR/script-opts/uosc.conf"
if [[ ! -d "$MPV_DIR/scripts/uosc" ]]; then
  tmp="$(mktemp -d)"
  if curl -fsSL "$UOSC_URL" -o "$tmp/uosc.zip" && unzip -q -o "$tmp/uosc.zip" -d "$tmp/uosc"; then
    cp -r "$tmp/uosc/"* "$MPV_DIR/"
    chown -R "$USER_NAME:$USER_NAME" "$MPV_DIR"
    echo "Installed uosc (touch controls)."
  else
    warn "Couldn't download uosc. The player uses mpv's own controls instead; run setup again when online."
  fi
  rm -rf "$tmp"
fi
if [[ ! -d "$MPV_DIR/scripts/uosc" ]]; then
  # No uosc: turn mpv's built-in controls back on, bigger.
  sed -i 's/^osc=no/osc=yes/' "$MPV_DIR/mpv.conf"
  printf 'scalefullscreen=2.5\nhidetimeout=2500\n' > "$MPV_DIR/script-opts/osc.conf"
  chown "$USER_NAME:$USER_NAME" "$MPV_DIR/script-opts/osc.conf"
fi

# ---------- Restart button ----------
# The headphones screen's "Restart Pi" button: the backseat user may run exactly this one command as root.
SUDOERS=/etc/sudoers.d/backseat
printf '%s ALL=(root) NOPASSWD: /usr/bin/systemctl reboot\n' "$USER_NAME" > "$SUDOERS.tmp"
chmod 440 "$SUDOERS.tmp"
if visudo -cf "$SUDOERS.tmp" >/dev/null; then mv "$SUDOERS.tmp" "$SUDOERS"; else rm -f "$SUDOERS.tmp"; warn "Couldn't add the Restart Pi permission."; fi

# ---------- Services ----------
say "Installing services"
install -m 644 "$SRC/systemd/backseat-sync.service" "$SRC/systemd/backseat-sync.timer" /etc/systemd/system/
install -m 644 "$SRC/systemd/backseat-kiosk.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now backseat-sync.timer >/dev/null

if [[ $KIOSK -eq 1 ]]; then
  # The screen is the show picker: no desktop, no sign-in screen.
  if systemctl is-enabled display-manager.service &>/dev/null; then
    warn "Turning off the desktop sign-in screen: this Pi now boots straight into Backseat Cinema."
    systemctl disable display-manager.service >/dev/null 2>&1 || true
  fi
  systemctl set-default graphical.target >/dev/null
  systemctl enable backseat-kiosk.service >/dev/null
  systemctl restart backseat-kiosk.service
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
  Shows:             synced from ReelForge every 2 minutes on home Wi-Fi.
                     Log: journalctl -u backseat-sync -f
  Screen log:        journalctl -u backseat-kiosk -f
  Settings:          $CONF_DIR/backseat.toml
  Update:            sudo backseat-update
EOF
[[ $DVD_CSS -eq 1 ]] || echo "  DVDs:              home-made DVDs play now; most store-bought ones need: sudo ./setup.sh --dvd-css"
