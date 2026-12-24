#!/usr/bin/env bash
# J.A.R.V.I.S. guided installer.
#   ./install.sh                 interactive (asks before every change)
#   ./install.sh --dry-run       show what would happen, change nothing
#   ./install.sh --mode demo     preselect a mode (home | development | headless | demo)
#   JARVIS_ASSUME_YES=1 ./install.sh --mode home < /dev/null   unattended, accepts the defaults shown
# Never formats disks, edits boot config, network interfaces or firewall rules, and never
# overwrites your .env (only fills in missing secrets). Log: logs/install-<time>.log
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/scripts/lib.sh"
cd "$ROOT"

MODE=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --mode) MODE="${2:-}"; shift ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) err "unknown option $1"; exit 1 ;;
  esac
  shift
done
export DRY_RUN

mkdir -p logs
LOG="logs/install-$(date +%Y%m%d-%H%M%S).log"
exec > >(tee -a "$LOG") 2>&1
echo "${B}${C}J.A.R.V.I.S. installer${N} $( [[ $DRY_RUN == 1 ]] && echo "${Y}(dry run - nothing will be changed)${N}")"
echo "${D}log: $LOG${N}"

# ---------------- 1. detect ----------------
say "Checking this machine…"
OS_ID="unknown"; OS_VER="?"; OS_NAME="unknown"
if [[ -r /etc/os-release ]]; then
  OS_ID="$(. /etc/os-release; echo "${ID:-unknown}")"
  OS_VER="$(. /etc/os-release; echo "${VERSION_ID:-?}")"
  OS_NAME="$(. /etc/os-release; echo "${PRETTY_NAME:-unknown}")"
fi
ARCH="$(uname -m)"
RAM_GB="$(awk '/MemTotal/ {printf "%.1f", $2/1048576}' /proc/meminfo 2>/dev/null || echo "?")"
DISK_FREE_GB="$(df -Pk "$ROOT" | awk 'NR==2 {printf "%d", $4/1048576}')"
GPU="none"; have nvidia-smi && GPU="$(nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>/dev/null | head -1 || echo "driver error")"
PY="$(command -v python3 || true)"; PYV="$($PY -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null || echo none)"
DOCKER="no"; have docker && DOCKER="$(docker --version | cut -d' ' -f3 | tr -d ,)"
COMPOSE="no"; docker compose version >/dev/null 2>&1 && COMPOSE="$(docker compose version --short 2>/dev/null)"
OLLAMA="not installed"; have ollama && OLLAMA="installed"
curl -fsS --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1 && OLLAMA="running"
ports=""; for p in 8000 5432 1883 11434; do port_in_use "$p" && ports+="$p "; done

cat <<SUMMARY

  OS            $OS_NAME ($ARCH)
  Python        $PYV
  RAM           ${RAM_GB} GB          Free disk  ${DISK_FREE_GB} GB
  GPU           $GPU
  Docker        $DOCKER   Compose $COMPOSE
  Ollama        $OLLAMA
  Ports in use  ${ports:-none}

SUMMARY

SUPPORTED=0
[[ "$OS_ID" == "ubuntu" && ( "$OS_VER" == "24.04" || "$OS_VER" == "22.04" ) ]] && SUPPORTED=1
[[ "$OS_ID" == "debian" && ( "$OS_VER" == "12" || "$OS_VER" == "13" ) ]] && SUPPORTED=1
if [[ $SUPPORTED == 0 ]]; then
  warn "This OS isn't a tested target (Ubuntu 24.04/22.04, Debian 12/13). Continuing, but package steps may fail."
fi
[[ "$DISK_FREE_GB" -lt 20 ]] && warn "Less than 20 GB free - models alone need 10-25 GB."
[[ "$GPU" == "none" ]] && warn "No NVIDIA GPU detected. Everything works on CPU, just slower. Driver help: docs/INSTALL.md#gpu"

# ---------------- 2. mode ----------------
if [[ -z "$MODE" ]]; then
  echo "Which mode?"
  echo "  1) Home server  - PostgreSQL, MQTT, Ollama, voice/vision optional  ${G}(recommended)${N}"
  echo "  2) Development  - no GPU needed, simulated devices"
  echo "  3) Headless     - like home server; mic/speakers on other devices"
  echo "  4) Safe demo    - simulated actions only, no camera/mic recording"
  choice="1"; [[ -t 0 ]] && read -r -p "Choose [1]: " choice
  case "${choice:-1}" in 2) MODE=development ;; 3) MODE=headless ;; 4) MODE=demo ;; *) MODE=home ;; esac
fi
case "$MODE" in home|development|headless|demo) ;; *) err "invalid mode '$MODE'"; exit 1 ;; esac
ok "Mode: $MODE"

# ---------------- 3. system packages ----------------
APT_PKGS=()
[[ "$PYV" == "none" ]] && APT_PKGS+=(python3)
$PY -c 'import venv, ensurepip' >/dev/null 2>&1 || APT_PKGS+=(python3-venv python3-pip)
have curl || APT_PKGS+=(curl)
have git || APT_PKGS+=(git)
WANT_VOICE=0; WANT_VISION=0
if [[ "$MODE" != "demo" ]]; then
  ask "Install voice support (speech-to-text, text-to-speech, wake word)? ~1.5 GB" y && WANT_VOICE=1
  ask "Install optional camera/vision support? (stays disabled until you enable it) ~150 MB" n && WANT_VISION=1
fi
[[ $WANT_VOICE == 1 ]] && ! ldconfig -p 2>/dev/null | grep -q libportaudio && APT_PKGS+=(libportaudio2)
if [[ "$MODE" != "development" && "$COMPOSE" == "no" ]]; then
  APT_PKGS+=(docker.io docker-compose-v2)
fi
if [[ ${#APT_PKGS[@]} -gt 0 ]]; then
  if [[ "$OS_ID" == "ubuntu" || "$OS_ID" == "debian" ]]; then
    echo "System packages needed: ${APT_PKGS[*]}"
    if ask "Install them with sudo apt?" y; then
      run sudo apt-get update
      run sudo apt-get install -y "${APT_PKGS[@]}"
      if [[ " ${APT_PKGS[*]} " == *" docker.io "* ]]; then
        if ask "Allow your user to run Docker without sudo (adds you to the 'docker' group)?" y; then
          run sudo usermod -aG docker "$USER"
          warn "Log out and back in (or run 'newgrp docker') for the group change to apply."
        fi
      fi
    else
      warn "Skipped. Install manually: sudo apt install ${APT_PKGS[*]}"
    fi
  else
    warn "Please install: ${APT_PKGS[*]}"
  fi
fi

# ---------------- 4. python environment ----------------
if [[ ! -x .venv/bin/python ]]; then
  ask "Create the Python environment in $ROOT/.venv?" y && run "${PY:-python3}" -m venv .venv
fi
EXTRAS="dev"
[[ $WANT_VOICE == 1 ]] && EXTRAS+=",voice,audio-io"
[[ $WANT_VISION == 1 ]] && EXTRAS+=",vision"
if [[ -x .venv/bin/python || $DRY_RUN == 1 ]]; then
  say "Installing JARVIS Python packages ($EXTRAS)…"
  run .venv/bin/pip install --upgrade pip
  run .venv/bin/pip install -e "backend[$EXTRAS]"
  if [[ $WANT_VOICE == 1 ]]; then
    # openWakeWord pins tflite-runtime, which has no wheels for Python 3.12+. We use its ONNX backend.
    run .venv/bin/pip install --no-deps "openwakeword==0.6.0"
  fi
fi

# ---------------- 5. configuration ----------------
if [[ -f .env ]]; then
  ok ".env exists - keeping it (only missing secrets will be added)."
else
  run cp .env.example .env
  run chmod 600 .env
fi
run ./jarvis secrets init
if [[ $DRY_RUN == 0 ]]; then
  .venv/bin/python - "$MODE" <<'PY'
import sys
sys.path.insert(0, "backend")
from app.core.envfile import EnvFile
EnvFile().update({"JARVIS_MODE": sys.argv[1]})
PY
fi
run ./jarvis devices init-broker
mkdir -p data logs

# ---------------- 6. containers ----------------
if [[ "$MODE" != "development" ]] && docker compose version >/dev/null 2>&1; then
  if ask "Download the PostgreSQL and Mosquitto containers now? (~250 MB)" y; then
    run docker compose pull || warn "Pull failed - is the Docker daemon running and are you in the docker group?"
  fi
fi

# ---------------- 7. Ollama + model ----------------
if [[ "$MODE" != "demo" ]]; then
  if ! have ollama; then
    echo "Ollama runs the local AI model. Official installer: curl -fsSL https://ollama.com/install.sh | sh"
    echo "${D}(It creates an 'ollama' system service that listens on 127.0.0.1:11434 only.)${N}"
    if ask "Run the official Ollama installer now?" y; then
      if [[ $DRY_RUN == 1 ]]; then echo "[dry-run] curl -fsSL https://ollama.com/install.sh | sh"
      else curl -fsSL https://ollama.com/install.sh -o /tmp/ollama-install.sh && sh /tmp/ollama-install.sh; rm -f /tmp/ollama-install.sh; fi
    fi
  fi
  MODEL="$(env_get JARVIS_MODEL)"; MODEL="${MODEL:-granite4:7b-a1b-h}"
  REC="granite4:7b-a1b-h"
  if [[ "$MODEL" != "$REC" ]]; then
    echo "Your chat model is $MODEL. Recommended for CPU servers: $REC (4.2 GB, ~15 words/s on a 6-core CPU)."
    if ask "Switch to $REC?" y; then
      MODEL="$REC"
      [[ $DRY_RUN == 1 ]] || .venv/bin/python -c "import sys; sys.path.insert(0,'backend'); from app.core.envfile import EnvFile; EnvFile().update({'JARVIS_MODEL': '$REC'})"
    fi
  fi
  if have ollama && ask "Download the chat model $MODEL now? (~4-5 GB, can take a while)" y; then
    run ollama pull "$MODEL" || warn "Model download failed - retry later with: ollama pull $MODEL"
  fi
fi

# ---------------- 8. optional model downloads ----------------
if [[ $WANT_VOICE == 1 ]] && ask "Download the default voice + speech-to-text model now? (~200 MB)" y; then
  VOICE="$(env_get VOICE_NAME)"; VOICE="${VOICE:-en_GB-northern_english_male-medium}"
  run ./jarvis voice download "$VOICE"
  run ./jarvis voice roundtrip "JARVIS voice check complete."   # also downloads the speech-to-text model
fi
if [[ $WANT_VISION == 1 ]] && ask "Download the YOLOX-nano detection model? (4 MB)" y; then
  run ./jarvis vision download-model yolox_nano
fi

# ---------------- 9. brain: your name, web login, Raspberry Pi link ----------------
if [[ $DRY_RUN == 0 && -t 0 ]]; then
  echo
  say "Personal settings (press Enter to skip any)"
  read -r -p "  What should JARVIS call you? " UNAME || true
  read -r -p "  Your city for weather, e.g. Amsterdam,NL: " ULOC || true
  SAT_BIND="$(env_get SATELLITE_BIND)"; SAT_BIND="${SAT_BIND:-127.0.0.1}"
  echo "  Raspberry Pi speakers/microphones connect to this server on port 7443 (encrypted, one secret per Pi)."
  if ask "  Will Raspberry Pis connect to this server? (opens the link on all network interfaces)" y; then
    SAT_BIND=0.0.0.0
    echo "  ${D}If this server has a firewall (ufw, or a VPS provider panel), allow TCP 7443 yourself - this installer never changes firewalls.${N}"
  fi
  .venv/bin/python - "$UNAME" "$ULOC" "$SAT_BIND" <<'PY'
import sys
sys.path.insert(0, "backend")
from app.core.envfile import EnvFile
name, loc, bind = sys.argv[1:4]
upd = {"SATELLITE_BIND": bind}
if name.strip():
    upd["JARVIS_USER_NAME"] = name.strip()
if loc.strip():
    upd["JARVIS_LOCATION"] = loc.strip()
EnvFile().update(upd)
PY
  if ask "  Create your login for the JARVIS web page now?" y; then
    read -r -p "  Username: " WUSER || true
    [[ -n "${WUSER:-}" ]] && { ./jarvis admin create "$WUSER" || warn "Skipped - later: ./jarvis admin create NAME"; }
  fi
fi

# ---------------- 10. done ----------------
echo
ok "Install finished. Next steps:"
cat <<NEXT
  ./doctor.sh                         check everything
  ./start.sh                          start JARVIS (brain, web page, Pi link, MQTT broker)
  ./jarvis chat                       talk to JARVIS in the terminal
  ./jarvis satellites pair kitchen    connect a Raspberry Pi (see docs/SATELLITE.md)
  ./jarvis keys                       (optional) add API keys - nothing needs one
  ./jarvis devices pair demo --type esp32_status_panel
NEXT
[[ "$GPU" == "none" ]] && echo "  GPU drivers: see docs/INSTALL.md#gpu (needs a reboot - not done automatically)"
echo "${D}Full log: $LOG${N}"
