#!/usr/bin/env bash
# Start J.A.R.V.I.S.: MQTT broker (+ PostgreSQL if you use it), then the brain in the background.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/scripts/lib.sh"
cd "$ROOT"
[[ -f .env ]] || { err "No .env - run ./install.sh first."; exit 1; }
[[ -f config/mosquitto/passwd ]] || ./jarvis devices init-broker

SERVICES=(mosquitto)
DB_URL="$(env_get DATABASE_URL)"
[[ "$DB_URL" == postgresql* ]] && SERVICES+=(postgres)
if have docker; then
  say "Starting ${SERVICES[*]}…"
  if compose up -d --wait "${SERVICES[@]}"; then ok "Containers are up."
  else warn "Containers failed to start (docker compose logs). Devices/database may be offline."; fi
else
  warn "Docker isn't installed: no MQTT broker, so ESP32 devices won't work. The brain still runs."
fi

OLLAMA_URL="$(env_get OLLAMA_URL)"; OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:11434}"
MODEL="$(env_get JARVIS_MODEL)"; MODEL="${MODEL:-granite4:7b-a1b-h}"
if curl -fsS --max-time 3 "$OLLAMA_URL/api/tags" -o /tmp/.jarvis-tags 2>/dev/null; then
  if grep -q "\"${MODEL}\"" /tmp/.jarvis-tags; then ok "Ollama is running with $MODEL"
  else warn "Ollama is running but $MODEL isn't downloaded: ollama pull $MODEL"; fi
  rm -f /tmp/.jarvis-tags
else warn "Ollama isn't responding at $OLLAMA_URL (sudo systemctl start ollama). Chat answers will fail."; fi

PIDFILE=logs/jarvis.pid
mkdir -p logs
if [[ -f $PIDFILE ]] && kill -0 "$(cat $PIDFILE)" 2>/dev/null; then
  ok "The JARVIS brain is already running (pid $(cat $PIDFILE)). Restart: ./stop.sh && ./start.sh"
else
  say "Starting the JARVIS brain…"
  nohup ./jarvis serve >> logs/jarvis.log 2>&1 &
  echo $! > $PIDFILE
  HOST="$(env_get JARVIS_API_HOST)"; HOST="${HOST:-127.0.0.1}"; [[ $HOST == 0.0.0.0 ]] && HOST=127.0.0.1
  PORT="$(env_get JARVIS_API_PORT)"; PORT="${PORT:-8000}"
  SCHEME=http; [[ "$(env_get JARVIS_API_TLS)" == true ]] && SCHEME=https
  for _ in $(seq 1 60); do
    curl -kfsS --max-time 2 "$SCHEME://$HOST:$PORT/api/health" >/dev/null 2>&1 && break
    kill -0 "$(cat $PIDFILE)" 2>/dev/null || break
    sleep 1
  done
  if curl -kfsS --max-time 2 "$SCHEME://$HOST:$PORT/api/health" >/dev/null 2>&1; then
    ok "JARVIS brain is up (pid $(cat $PIDFILE)). Log: logs/jarvis.log"
  else
    err "The brain didn't start. Last lines of logs/jarvis.log:"; tail -n 15 logs/jarvis.log >&2; rm -f $PIDFILE; exit 1
  fi
fi

API_HOST="$(env_get JARVIS_API_HOST)"; API_HOST="${API_HOST:-127.0.0.1}"
PORT="$(env_get JARVIS_API_PORT)"; PORT="${PORT:-8000}"
SAT_BIND="$(env_get SATELLITE_BIND)"; SAT_BIND="${SAT_BIND:-127.0.0.1}"
SAT_PORT="$(env_get SATELLITE_PORT)"; SAT_PORT="${SAT_PORT:-7443}"
echo
echo "  Talk to JARVIS:"
echo "    in this terminal:   ./jarvis chat"
if [[ $API_HOST == 127.0.0.1 || $API_HOST == localhost ]]; then
  echo "    in your browser:    from your PC run   ssh -L $PORT:127.0.0.1:$PORT $(whoami)@$(hostname -I 2>/dev/null | awk '{print $1}')"
  echo "                        then open          http://127.0.0.1:$PORT"
elif [[ "$(env_get JARVIS_API_TLS)" == true ]]; then
  echo "    desktop app:        ./jarvis app code   (paste the code into the app on your laptop)"
  echo "    in your browser:    https://$(hostname -I 2>/dev/null | awk '{print $1}'):$PORT  (certificate warning is expected)"
else
  echo "    in your browser:    http://$(hostname -I 2>/dev/null | awk '{print $1}'):$PORT"
fi
if [[ $SAT_BIND == 127.0.0.1 ]]; then
  echo "    Raspberry Pi link:  off for the network (SATELLITE_BIND=127.0.0.1). See docs/SATELLITE.md"
else
  echo "    Raspberry Pi link:  listening on port $SAT_PORT (TLS). Pair a Pi: ./jarvis satellites pair kitchen"
fi
