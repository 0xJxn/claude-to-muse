#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
echo "Abra o link de login impresso abaixo. Ctrl+C para parar."
exec python3 dashboard/server.py
