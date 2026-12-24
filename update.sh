#!/usr/bin/env bash
# Safe update: backup -> git pull (fast-forward only) -> reinstall Python deps -> pull pinned images -> restart.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/scripts/lib.sh"
cd "$ROOT"
[[ -n "$(git status --porcelain --untracked-files=no)" ]] && { err "You have local code changes - commit or stash them first."; exit 1; }
./backup.sh
say "Fetching updates…"
git pull --ff-only
EXTRAS="dev"
.venv/bin/python -c "import piper_tts" 2>/dev/null && EXTRAS+=",voice,audio-io"
.venv/bin/python -c "import cv2" 2>/dev/null && EXTRAS+=",vision"
.venv/bin/pip install -e "backend[$EXTRAS]"
[[ "$EXTRAS" == *voice* ]] && .venv/bin/pip install --no-deps "openwakeword==0.6.0"
./jarvis secrets init >/dev/null
./jarvis devices init-broker >/dev/null
if docker compose version >/dev/null 2>&1; then compose pull || warn "Couldn't pull container images."; fi
if [[ -f logs/jarvis.pid ]] && kill -0 "$(cat logs/jarvis.pid)" 2>/dev/null; then
  say "Restarting JARVIS with the new version…"
  ./stop.sh && ./start.sh
fi
ok "Updated. Run ./doctor.sh to check. To undo: git checkout <previous commit> && ./restore.sh <backup>"
