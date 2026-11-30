#!/usr/bin/env bash
# Run on your Mac:  bash ~/vt_mvp/vt_engine/deploy.sh            (defaults to root@2.25.236.103)
#                   bash ~/vt_mvp/vt_engine/deploy.sh root@my-host
# Copies the engine to your Hostinger VPS over SSH and installs it. You'll be asked for your SSH password
# unless your key is already set up.
set -euo pipefail
HOST="${1:-root@2.25.236.103}"
HERE="$(cd "$(dirname "$0")" && pwd)"
echo "Copying to $HOST ..."
ssh -o StrictHostKeyChecking=accept-new "$HOST" "mkdir -p /tmp/vt_engine_src"
rsync -az --delete --exclude data --exclude www --exclude .env "$HERE"/ "$HOST":/tmp/vt_engine_src/ 2>/dev/null \
  || scp -rq "$HERE"/* "$HOST":/tmp/vt_engine_src/
echo "Installing (takes 2-4 minutes) ..."
ssh "$HOST" "bash /tmp/vt_engine_src/install.sh"
