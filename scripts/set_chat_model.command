#!/bin/bash
# One double-click: your "Strategy research" chat preset now uses 9router's free DeepSeek model.
cd "$(dirname "$0")/.." || exit 1
H="$(cat scripts/.deploy_host)"; LOG="logs/set_chat_model-$(date +%F-%H%M).log"
ssh "$H" 'cat > /tmp/preset_model.sh' < scripts/chat/preset_model.sh && ssh "$H" 'bash /tmp/preset_model.sh; rc=$?; rm -f /tmp/preset_model.sh; exit $rc' 2>&1 | tee "$LOG"
read -r -p "Done. Press Enter to close."
