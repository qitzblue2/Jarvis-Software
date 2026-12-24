#!/usr/bin/env bash
# Stop J.A.R.V.I.S. Data is kept (Docker volumes and data/ are not deleted).
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/scripts/lib.sh"
cd "$ROOT"
PIDFILE=logs/jarvis.pid
if [[ -f $PIDFILE ]] && kill -0 "$(cat $PIDFILE)" 2>/dev/null; then
  say "Stopping the JARVIS brain…"
  PID="$(cat $PIDFILE)"
  kill "$PID"
  for _ in $(seq 1 20); do kill -0 "$PID" 2>/dev/null || break; sleep 0.5; done
  if kill -0 "$PID" 2>/dev/null; then kill -9 "$PID" 2>/dev/null || true; fi
fi
rm -f $PIDFILE
if have docker; then say "Stopping containers…"; compose stop || true; fi
if [[ -f data/vision/status.json ]]; then ./jarvis vision stop >/dev/null 2>&1 || true; fi
ok "Stopped. Your data is safe. Start again with ./start.sh"
echo "${D}(Ollama is a system service and keeps running: sudo systemctl stop ollama)${N}"
