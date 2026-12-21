#!/usr/bin/env bash
# Back up J.A.R.V.I.S.: database dump + data/ + config/ + .env  ->  backups/jarvis-<time>.tar.gz
#   ./backup.sh                 (models/voices are skipped - they can be re-downloaded)
#   ./backup.sh --with-models
# The archive contains your secrets (.env) - it is created with permissions 600. Keep it safe.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/scripts/lib.sh"
cd "$ROOT"
WITH_MODELS=0; LABEL=""
while [[ $# -gt 0 ]]; do
  case "$1" in --with-models) WITH_MODELS=1 ;; --label) LABEL="-${2//[^a-z0-9-]/}"; shift ;; esac; shift
done
STAMP="$(date +%Y%m%d-%H%M%S)"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
mkdir -p backups && chmod 700 backups
if compose ps --services --status running 2>/dev/null | grep -qx postgres; then
  say "Dumping PostgreSQL…"
  compose exec -T postgres pg_dump -U jarvis -d jarvis --format=custom > "$TMP/jarvis.pgdump"
  ok "database dumped ($(du -h "$TMP/jarvis.pgdump" | cut -f1))"
else
  warn "PostgreSQL isn't running - backing up files only (start it with ./start.sh for a DB dump)."
fi
EXCLUDES=(--exclude=data/backups)
[[ $WITH_MODELS == 0 ]] && EXCLUDES+=(--exclude=data/models --exclude=data/voices --exclude=data/voice_training)
OUT="backups/jarvis-$STAMP$LABEL.tar.gz"
n=1; while [[ -e "$OUT" ]]; do OUT="backups/jarvis-$STAMP$LABEL-$n.tar.gz"; n=$((n + 1)); done  # never overwrite
umask 077
ITEMS=(data config); [[ -f .env ]] && ITEMS+=(.env)
tar -czf "$OUT" "${EXCLUDES[@]}" "${ITEMS[@]}" -C "$TMP" .
chmod 600 "$OUT"
ok "Backup written: $OUT ($(du -h "$OUT" | cut -f1))"
echo "${D}Copy it off this machine (e.g. scp) for real protection. Restore: ./restore.sh $OUT${N}"
