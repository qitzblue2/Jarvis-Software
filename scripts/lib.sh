# Shared helpers for J.A.R.V.I.S. shell scripts. Sourced, not executed.
# shellcheck shell=bash
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export JARVIS_ROOT="$ROOT"
DRY_RUN="${DRY_RUN:-0}"
if [[ -t 1 ]]; then C=$'\033[36m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; B=$'\033[1m'; D=$'\033[2m'; N=$'\033[0m'
else C=""; G=""; Y=""; R=""; B=""; D=""; N=""; fi

say()  { echo "${C}▸${N} $*"; }
ok()   { echo "${G}✓${N} $*"; }
warn() { echo "${Y}⚠${N} $*"; }
err()  { echo "${R}✗${N} $*" >&2; }

# run <cmd...>: executes, or only prints in dry-run mode. Never uses eval.
run() {
  if [[ "$DRY_RUN" == "1" ]]; then echo "${D}[dry-run]${N} $*"; return 0; fi
  echo "${D}\$ $*${N}"
  "$@"
}

# ask "question" [default y|n] -> returns 0 for yes
ask() {
  local q="$1" def="${2:-y}" ans hint="[Y/n]"
  [[ "$def" == "n" ]] && hint="[y/N]"
  if [[ ! -t 0 ]]; then
    # No terminal: never change the system silently. JARVIS_ASSUME_YES=1 accepts the defaults.
    if [[ "${JARVIS_ASSUME_YES:-0}" == "1" ]]; then echo "? $q -> $def (JARVIS_ASSUME_YES)"; [[ "$def" == "y" ]]; return; fi
    echo "? $q -> no (no terminal; set JARVIS_ASSUME_YES=1 to accept defaults)"; return 1
  fi
  read -r -p "$(echo -e "${B}?${N} $q $hint ") " ans || ans=""
  ans="${ans:-$def}"
  [[ "$ans" =~ ^[Yy] ]]
}

have() { command -v "$1" >/dev/null 2>&1; }

compose() {
  if docker compose version >/dev/null 2>&1; then docker compose "$@"
  elif have docker-compose; then docker-compose "$@"
  else err "Docker Compose not found"; return 1; fi
}

port_in_use() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

env_get() {  # env_get KEY -> value from .env (no eval)
  [[ -f "$ROOT/.env" ]] || return 0
  { grep -E "^$1=" "$ROOT/.env" || true; } | tail -1 | cut -d= -f2- | sed -e 's/[[:space:]]\{1,\}#.*//' -e 's/[[:space:]]*$//' -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//"
}
