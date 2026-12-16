#!/usr/bin/env bash
# Backseat Cinema installer for Raspberry Pi OS (64-bit) on a Raspberry Pi 5.
#
#   git clone https://github.com/ReelForge-stream/BackseatCinema.git
#   cd BackseatCinema && sudo ./install.sh
#
# Safe to run again: it updates the code and keeps your settings and downloaded shows.
# This version installs the Car Trip sync. The show picker and player are added in later releases.
set -euo pipefail

APP_DIR=/opt/backseat
CONF_DIR=/etc/backseat
MEDIA_ROOT=/srv/backseat
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }

if [[ $EUID -ne 0 ]]; then
  echo "Run with sudo: sudo ./install.sh" >&2
  exit 1
fi

if [[ "$(uname -m)" != "aarch64" ]]; then
  echo "Warning: this is meant for 64-bit Raspberry Pi OS on a Pi 5 (found $(uname -m)). Continuing anyway."
fi

say "Installing packages"
apt-get update -qq
apt-get install -y -qq python3 wireless-tools >/dev/null
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
  || { echo "Python 3.11 or newer is needed (Raspberry Pi OS Bookworm or later)." >&2; exit 1; }

say "Creating the backseat user and folders"
id backseat &>/dev/null || useradd --system --home-dir "$MEDIA_ROOT" --shell /usr/sbin/nologin backseat
install -d -m 755 "$APP_DIR" "$CONF_DIR"
install -d -o backseat -g backseat -m 755 "$MEDIA_ROOT" "$MEDIA_ROOT/media"

say "Copying Backseat Cinema to $APP_DIR"
rm -rf "$APP_DIR/backseat"
cp -r "$SRC/backseat" "$APP_DIR/"
find "$APP_DIR" -name '__pycache__' -prune -exec rm -rf {} +

if [[ ! -f "$CONF_DIR/backseat.toml" ]]; then
  say "Settings"
  read -rp "ReelForge address (for example http://192.168.1.20:8096 or your NetBird name): " url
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
  echo "Keeping existing $CONF_DIR/backseat.toml"
fi

if [[ ! -s "$CONF_DIR/reelforge.key" ]]; then
  say "ReelForge API key"
  echo "In ReelForge: Server settings → API Keys → + → name it \"Backseat Cinema\", then paste the key here."
  read -rsp "API key (hidden): " key; echo
  install -m 600 -o backseat -g backseat /dev/null "$CONF_DIR/reelforge.key"
  printf '%s\n' "$key" > "$CONF_DIR/reelforge.key"
fi

say "Installing the sync timer"
install -m 644 "$SRC/systemd/backseat-sync.service" "$SRC/systemd/backseat-sync.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now backseat-sync.timer

say "Done"
cat <<EOF
The Pi now checks ReelForge every 10 minutes for the kids' Car Trip picks.
  Sync now:        sudo systemctl start backseat-sync
  Watch the log:   journalctl -u backseat-sync -f
  Shows go to:     $MEDIA_ROOT/media
  Settings:        $CONF_DIR/backseat.toml

Reaching ReelForge away from home: install NetBird and join your network
(https://docs.netbird.io/how-to/installation), then use the NetBird name as the address.
EOF
