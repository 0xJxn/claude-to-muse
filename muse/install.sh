#!/usr/bin/env bash
# Muse VM one-shot install. Usage: bash muse/install.sh /path/to/muse.env
# Installs into the current folder (use a durable one, e.g. ~/workspace/claude-to-muse).
set -euo pipefail
cd "$(dirname "$0")/.."
ENV_SRC="${1:?usage: bash muse/install.sh /path/to/muse.env}"
install -m 600 "$ENV_SRC" .env && shred -u "$ENV_SRC" 2>/dev/null || rm -f "$ENV_SRC"
mkdir -p queue/{inbox,doing,done,blocked,outbox,sent,leases,files}
python3 -m py_compile lib/bridgelib.py muse/*.py
python3 -c "import sys;sys.path.insert(0,'lib');from bridgelib import *;load_env();print('health:',BridgeClient(token='').request('GET','/health'))"
python3 muse/poll_remote.py poll
UNIT=/etc/systemd/system/muse-poller.service
if command -v systemctl >/dev/null && [ -w /etc/systemd/system ] || sudo -n true 2>/dev/null; then
  sed "s#/home/USER/workspace/claude-muse-bridge-v2#$PWD#" systemd/muse-poller-system.service | sudo tee $UNIT >/dev/null
  if [ -n "${HTTPS_PROXY:-}" ]; then  # systemd does not inherit the runtime proxy; keep it in a private drop-in
    sudo mkdir -p $UNIT.d && printf '[Service]\nEnvironment=HTTPS_PROXY=%s\n' "$HTTPS_PROXY" | sudo tee $UNIT.d/proxy.conf >/dev/null && sudo chmod 600 $UNIT.d/proxy.conf
  fi
  sudo systemctl daemon-reload && sudo systemctl enable --now muse-poller.service && systemctl is-active muse-poller.service
else
  echo "systemd not available: run 'python3 muse/poll_remote.py loop' with your scheduler (single instance)."
fi
