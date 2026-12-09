#!/bin/bash
# Read-only: what is using port 20128 on the server (9router's port)? Changes nothing. Output -> logs/router_port_check.txt
cd "$(dirname "$0")/.." || exit 1
H="$(cat scripts/.deploy_host)"
ssh "$H" 'echo "== pid 794"; ps -p 794 -o pid,user,lstart,cmd --no-headers | cut -c1-250; echo "== cwd"; readlink /proc/794/cwd; echo "== parent"; ps -o ppid= -p 794 | xargs -I{} ps -p {} -o pid,cmd --no-headers | cut -c1-200; echo "== unit"; cat /proc/794/cgroup 2>/dev/null | tail -1; echo "== free ports"; for p in 20129 20130 20138; do ss -ltn | grep -q ":$p\b" && echo "$p used" || echo "$p free"; done' > logs/router_port_check.txt 2>&1
cat logs/router_port_check.txt
read -r -p "Done. Press Enter to close."
