#!/usr/bin/env bash
# Restore a backup made by ./backup.sh.   ./restore.sh backups/jarvis-YYYYmmdd-HHMMSS.tar.gz
# A safety backup of the current state is made first.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/scripts/lib.sh"
cd "$ROOT"
FILE="${1:-}"
[[ -f "$FILE" ]] || { err "usage: ./restore.sh <backup.tar.gz>"; ls -1t backups/*.tar.gz 2>/dev/null | head -5; exit 1; }
tar -tzf "$FILE" >/dev/null || { err "not a valid archive"; exit 1; }
if tar -tzf "$FILE" | grep -qE '(^/|\.\./)'; then err "archive contains unsafe paths - refusing"; exit 1; fi
echo "This replaces data/, config/ and .env with the contents of $FILE."
ask "Continue? (a safety backup of the current state is made first)" n || exit 1
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
tar -xzf "$FILE" -C "$TMP"          # unpack first, so the safety backup can never affect it
./backup.sh --label pre-restore
for d in data config; do [[ -d "$TMP/$d" ]] && { rm -rf "${ROOT:?}/$d.restore-old"; [[ -d $d ]] && mv "$d" "$d.restore-old"; mv "$TMP/$d" "$d"; }; done
[[ -f "$TMP/.env" ]] && { cp "$TMP/.env" .env; chmod 600 .env; }
ok "Files restored (previous copies kept as *.restore-old until you delete them)."
if [[ -f "$TMP/jarvis.pgdump" ]]; then
  say "Restoring database…"
  compose up -d --wait postgres
  compose exec -T postgres pg_restore -U jarvis -d jarvis --clean --if-exists < "$TMP/jarvis.pgdump"
  ok "Database restored."
fi
compose restart mosquitto >/dev/null 2>&1 || true
ok "Restore complete. Run ./doctor.sh to verify."
