#!/usr/bin/env bash
# Install the JARVIS satellite on a Raspberry Pi (64-bit Raspberry Pi OS / Debian / Ubuntu).
# Everything goes into this folder. It asks before every system change and never touches
# firewall, boot, disk or network settings.
set -euo pipefail
USER="${USER:-$(id -un)}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"
G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; C=$'\e[36m'; N=$'\e[0m'
say() { echo "${C}▸${N} $*"; }; ok() { echo "${G}✓${N} $*"; }; warn() { echo "${Y}⚠${N} $*"; }
err() { echo "${R}✗${N} $*" >&2; }
ask() {  # ask "question" y|n
  local def=$2 a; local hint="[Y/n]"; [[ $def == n ]] && hint="[y/N]"
  if [[ ! -t 0 ]]; then [[ $def == y ]]; return; fi
  read -r -p "$1 $hint " a; a="${a:-$def}"; [[ ${a,,} == y* ]]
}

echo "J.A.R.V.I.S. satellite installer: microphone + speaker for one room."
echo
ARCH="$(uname -m)"
case "$ARCH" in
  aarch64|x86_64) ok "CPU: $ARCH" ;;
  armv7l|armv6l) warn "32-bit OS ($ARCH): the wake word needs 64-bit Raspberry Pi OS (onnxruntime has no 32-bit wheels)."
                 warn "It will still work with push-to-talk. For 'Hey Jarvis', reinstall the Pi with the 64-bit OS." ;;
  *) warn "Untested CPU type: $ARCH" ;;
esac
PY="$(command -v python3 || true)"
[[ -n $PY ]] || { err "python3 not found. Install it: sudo apt install python3"; exit 1; }
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' || { err "Python 3.9+ needed"; exit 1; }
ok "Python: $("$PY" --version)"

# --- system packages (asks first) ---
NEED=()
"$PY" -c 'import venv, ensurepip' 2>/dev/null || NEED+=(python3-venv)
ldconfig -p 2>/dev/null | grep -q libportaudio || NEED+=(libportaudio2)
if (( ${#NEED[@]} )); then
  echo "Needed system packages: ${NEED[*]} (audio library + Python environments)"
  if command -v apt-get >/dev/null && ask "Install them now with: sudo apt-get install -y ${NEED[*]} ?" y; then
    sudo apt-get update && sudo apt-get install -y "${NEED[@]}"
  else
    warn "Skipped. Install them yourself, then run this script again."; exit 1
  fi
fi

# --- python environment ---
if [[ ! -x .venv/bin/python ]]; then
  say "Creating Python environment in $HERE/.venv"
  "$PY" -m venv .venv
fi
say "Installing Python packages (a few minutes on a Pi)…"
.venv/bin/pip install --quiet --upgrade pip
WAKE=1
if ! .venv/bin/pip install --quiet -r requirements.txt; then
  warn "Full install failed (probably no onnxruntime for this CPU). Installing without the wake word…"
  .venv/bin/pip install --quiet "websockets>=13,<17" "numpy>=1.24,<3" "sounddevice>=0.4.7,<1"
  WAKE=0
fi
[[ $WAKE == 1 ]] && .venv/bin/pip install --quiet --no-deps "openwakeword==0.6.0"
ok "Packages installed."

# --- audio check ---
echo
say "Audio devices on this Pi:"
.venv/bin/python -c 'import sounddevice as sd; print(sd.query_devices())' || warn "Couldn't list audio devices."
echo "  (If the default isn't your mic/speaker, add --input N --output N to the service below.)"

# --- pairing file ---
echo
if [[ -f satellite.json ]]; then
  chmod 600 satellite.json
  ok "satellite.json found ($(.venv/bin/python -c 'import json;c=json.load(open("satellite.json"));print(c["id"], "->", ", ".join(c["servers"]))'))"
else
  warn "No satellite.json yet. On the JARVIS server run:"
  echo "      ./jarvis satellites pair kitchen --host <server-address>"
  echo "  then copy the file it prints into $HERE/  (e.g. with scp), and run this installer again."
fi

# --- test hint ---
echo
echo "Test it:  $HERE/.venv/bin/python $HERE/jarvis_satellite.py --text \"what time is it\""
echo "Run it:   $HERE/.venv/bin/python $HERE/jarvis_satellite.py      (Enter = push-to-talk, q = quit)"

# --- auto-start (asks first) ---
echo
if command -v systemctl >/dev/null && ask "Start the satellite automatically at boot (systemd user service)?" y; then
  UNIT_DIR="$HOME/.config/systemd/user"
  mkdir -p "$UNIT_DIR"
  sed -e "s|@DIR@|$HERE|g" jarvis-satellite.service > "$UNIT_DIR/jarvis-satellite.service"
  if ! loginctl show-user "$USER" -p Linger 2>/dev/null | grep -q yes; then
    echo "To run without anyone logged in, systemd needs 'linger' for user $USER."
    if ask "Run: sudo loginctl enable-linger $USER ?" y; then sudo loginctl enable-linger "$USER"; fi
  fi
  systemctl --user daemon-reload
  systemctl --user enable jarvis-satellite.service
  if [[ -f satellite.json ]]; then systemctl --user restart jarvis-satellite.service; ok "Running. Logs: journalctl --user -u jarvis-satellite -f"
  else ok "Enabled; it starts once satellite.json is here: systemctl --user start jarvis-satellite"; fi
  echo "  Stop: systemctl --user stop jarvis-satellite    Disable: systemctl --user disable jarvis-satellite"
fi
ok "Done."
