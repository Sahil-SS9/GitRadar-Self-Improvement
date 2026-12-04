#!/usr/bin/env bash
# gitradar-weekly.sh — shell wrapper for weekly mode
# Runs the full re-evaluation scan: re-scans cached repos and flags those with
# new pushes. Extra arguments (for example --settings PATH) go to the script.
set -euo pipefail
# Disabled-staging guard: with DRY_RUN=1 say so and stop before anything runs.
if [ "${DRY_RUN:-0}" = "1" ]; then echo "[DRY_RUN] $(basename "$0")"; exit 0; fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$SCRIPT_DIR/gitradar-discover.py" --mode weekly "$@"
