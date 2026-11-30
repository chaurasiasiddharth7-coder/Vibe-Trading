#!/bin/bash
# Double-click: saves your Kite API key + secret on the VPS (/opt/vt_engine/.env) and does today's Kite login.
HOST="root@2.25.236.103"
echo "Vibe-Trading: add Kite API key (data only, no orders)"
echo
read -r  -p "Kite API key: " KEY
read -rs -p "Kite API secret (hidden as you type): " SECRET; echo
if [ -z "$KEY" ] || [ -z "$SECRET" ]; then echo "Key or secret empty, nothing changed."; read -n1 -s; exit 1; fi

cd "$(dirname "$0")"
scp -q ../set_kite.py "$HOST":/opt/vt_engine/set_kite.py || { echo "Could not reach the VPS."; read -n1 -s; exit 1; }
printf '%s\n%s\n' "$KEY" "$SECRET" | ssh "$HOST" 'python3 /opt/vt_engine/set_kite.py' || { echo "Saving failed."; read -n1 -s; exit 1; }
echo
echo "Now today's Kite login:"
ssh "$HOST" 'cd /opt/vt_engine && set -a && . ./.env && set +a && ./venv/bin/python kite_login.py'
echo
echo "Open that link, log in to Zerodha. The page you land on won't load - that's fine."
echo "Copy the value after 'request_token=' from its address bar (up to the next '&')."
read -r -p "request_token: " TOKEN
ssh "$HOST" "cd /opt/vt_engine && set -a && . ./.env && set +a && ./venv/bin/python kite_login.py '$(printf %s "$TOKEN" | tr -cd 'A-Za-z0-9')'"
echo
read -n 1 -s -r -p "Done. Press any key to close."
