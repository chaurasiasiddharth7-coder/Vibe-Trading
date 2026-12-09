#!/bin/bash
# One double-click: new chats open as "Vibe desk" with your desk + research tools already switched on.
cd "$(dirname "$0")/.." || exit 1
H="$(cat scripts/.deploy_host)"; LOG="logs/deploy_spec-$(date +%F-%H%M).log"
ssh "$H" 'cat > /tmp/spec_setup.sh' < scripts/chat/vibedesk/spec_setup.sh \
 && ssh "$H" 'bash /tmp/spec_setup.sh; rc=$?; rm -f /tmp/spec_setup.sh; exit $rc' 2>&1 | tee "$LOG"
read -r -p "Done. Press Enter to close."
