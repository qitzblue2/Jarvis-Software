#!/usr/bin/env bash
# Stop J.A.R.V.I.S. services. Data is kept (Docker volumes are not deleted).
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/scripts/lib.sh"
cd "$ROOT"
say "Stopping containers…"
compose stop
[[ -f data/vision/status.json ]] && ./jarvis vision stop >/dev/null 2>&1 || true
ok "Stopped. Your data is safe. Start again with ./start.sh"
echo "${D}(Ollama is a system service and keeps running: sudo systemctl stop ollama)${N}"
