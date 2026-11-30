#!/bin/bash
# Double-click each morning before 9:00 to refresh the Kite login on the VPS.
HOST="root@2.25.236.103"
ssh "$HOST" 'cd /opt/vt_engine && set -a && . ./.env && set +a && ./venv/bin/python kite_login.py'
echo "Open the link, log in, copy the value after 'request_token=' from the address bar."
read -r -p "request_token: " TOKEN
ssh "$HOST" "cd /opt/vt_engine && set -a && . ./.env && set +a && ./venv/bin/python kite_login.py '$(printf %s "$TOKEN" | tr -cd 'A-Za-z0-9')'"
read -n 1 -s -r -p "Done. Press any key to close."
