#!/usr/bin/env bash
# Start J.A.R.V.I.S. services (database + MQTT broker) and check Ollama.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/scripts/lib.sh"
cd "$ROOT"
[[ -f .env ]] || { err "No .env - run ./install.sh first."; exit 1; }
[[ -f config/mosquitto/passwd ]] || ./jarvis devices init-broker
say "Starting PostgreSQL and Mosquitto…"
compose up -d --wait postgres mosquitto || { err "Containers failed to start. See: docker compose logs"; exit 1; }
ok "Database and MQTT broker are up."
OLLAMA_URL="$(env_get OLLAMA_URL)"; OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:11434}"
if curl -fsS --max-time 3 "$OLLAMA_URL/api/tags" >/dev/null; then ok "Ollama is running at $OLLAMA_URL"
else warn "Ollama isn't responding at $OLLAMA_URL (sudo systemctl start ollama)"; fi
echo
echo "Running now: $(compose ps --services --status running | tr '\n' ' ')"
echo "The web dashboard arrives with the next build phase. Until then use ./jarvis --help"
