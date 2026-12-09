#!/bin/bash
# One double-click: gives your chat (chat.fairscoreguide.com) read-only tools over AlphaDesk and the VT engine.
cd "$(dirname "$0")/.." || exit 1
H="$(cat scripts/.deploy_host)"; LOG="logs/deploy_vibedesk-$(date +%F-%H%M).log"
ssh "$H" 'cat > /tmp/vibedesk_server.py' < scripts/chat/vibedesk/server.py \
 && ssh "$H" 'cat > /tmp/vibedesk_setup.sh' < scripts/chat/vibedesk/vibedesk_setup.sh \
 && ssh "$H" 'bash /tmp/vibedesk_setup.sh; rc=$?; rm -f /tmp/vibedesk_setup.sh; exit $rc' 2>&1 | tee "$LOG"
read -r -p "Done. Press Enter to close."
