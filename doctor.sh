#!/usr/bin/env bash
# Read-only health check. ./doctor.sh [--json]
exec "$(dirname "${BASH_SOURCE[0]}")/jarvis" doctor "$@"
