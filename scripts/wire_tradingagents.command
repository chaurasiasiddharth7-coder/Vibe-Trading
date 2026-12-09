#!/bin/bash
# One double-click: connects the desk's TradingAgents experiment to the chat's 9router (free model). Safe to re-run.
cd "$(dirname "$0")/.." || exit 1
H="$(cat scripts/.deploy_host)"; LOG="logs/wire_tradingagents-$(date +%F-%H%M).log"
ssh "$H" 'cat > /tmp/ta_wire.sh' < scripts/chat/ta_wire.sh && ssh "$H" 'bash /tmp/ta_wire.sh; rc=$?; rm -f /tmp/ta_wire.sh; exit $rc' 2>&1 | tee "$LOG"
read -r -p "Done. Press Enter to close."
