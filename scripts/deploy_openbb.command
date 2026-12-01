#!/bin/bash
# One double-click: OpenBB as a research data source in your chat (chat.fairscoreguide.com).
# No keys needed. Safe to run again. Log saved under logs/.
set -u
cd "$(dirname "$0")/.." || exit 1
MAIN="$(pwd)"
H="$(cat "$MAIN/scripts/.deploy_host" 2>/dev/null)"
LOG="$MAIN/logs/deploy_openbb-$(date +%F-%H%M).log"
mkdir -p "$MAIN/logs"
fail() { echo; echo "Stopped: $1"; read -r -p "Press Enter to close."; exit 1; }
[ -n "$H" ] || fail "no server login yet. Run deploy_all.command once first."

echo "== Checking the server answers (ssh $H)"
ssh -o BatchMode=yes -o ConnectTimeout=10 "$H" true || fail "can't sign in to $H without a password."

echo "== Installing / updating OpenBB on the server (first run takes a few minutes)"
ssh "$H" 'cat > /tmp/openbb_setup.sh' < "$MAIN/scripts/chat/openbb_setup.sh" || fail "couldn't copy the setup script."
ssh "$H" 'bash /tmp/openbb_setup.sh; rc=$?; rm -f /tmp/openbb_setup.sh; exit $rc' 2>&1 | tee "$LOG"
[ "${PIPESTATUS[0]}" -eq 0 ] || fail "server setup stopped (see above, saved in $LOG)."
echo
echo "Done. Log: $LOG"
read -r -p "Press Enter to close."
