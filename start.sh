#!/usr/bin/env bash
# Starts bridge (8765) and dashboard (8766). Ctrl+C stops both.
set -euo pipefail
cd "$(dirname "$0")"
[ -f .env ] || python3 setup.py pc
python3 server/bridge_server.py & B=$!
trap 'kill $B 2>/dev/null' EXIT
sleep 1
python3 dashboard/server.py
