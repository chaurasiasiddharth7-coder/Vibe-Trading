#!/usr/bin/env bash
# Runs ON THE VPS (Ubuntu 24.04) as root. Installs the paper engine to /opt/vt_engine.
# Paper only: the package contains no order-placing code.
set -euo pipefail
APP=/opt/vt_engine
SRC="$(cd "$(dirname "$0")" && pwd)"
PORT="${VT_PORT:-8787}"

echo "==> Installing system packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3-venv python3-pip rsync >/dev/null

echo "==> Copying files to $APP"
mkdir -p "$APP"
rsync -a --exclude data --exclude www --exclude .env "$SRC"/ "$APP"/
mkdir -p "$APP/data" "$APP/www"

echo "==> Python environment"
python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q --upgrade pip
"$APP/venv/bin/pip" install -q -r "$APP/requirements.txt"

if [ ! -f "$APP/.env" ]; then
  KEY=$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')
  cat > "$APP/.env" <<EOF
VT_KEY=$KEY
VT_PORT=$PORT
VT_DATA=$APP/data
VT_WWW=$APP/www
VT_STATE=$APP/data/state.json
# Optional: Zerodha Kite for data (no orders). Add your key and secret, then run the daily login.
# KITE_API_KEY=
# KITE_API_SECRET=
EOF
  chmod 600 "$APP/.env"
fi
set -a; . "$APP/.env"; set +a

echo "==> Web server (systemd: vt-web)"
cat > /etc/systemd/system/vt-web.service <<EOF
[Unit]
Description=Vibe-Trading paper report and screener API
After=network-online.target
[Service]
EnvironmentFile=$APP/.env
WorkingDirectory=$APP
ExecStart=$APP/venv/bin/python $APP/server.py
Restart=always
User=root
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now vt-web >/dev/null
systemctl restart vt-web

echo "==> Daily schedule (16:15 IST Mon-Fri; ORB check 16:30 IST; times follow the server clock, which runs on India time)"
cat > /etc/cron.d/vt_engine <<EOF
SHELL=/bin/bash
15 16 * * 1-5 root cd $APP && set -a && . ./.env && set +a && ./venv/bin/python run_daily.py >> data/daily.log 2>&1
30 16 * * 1-5 root cd $APP && set -a && . ./.env && set +a && ./venv/bin/python intraday_orb.py >> data/orb.log 2>&1
EOF
chmod 644 /etc/cron.d/vt_engine

if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then ufw allow "$PORT"/tcp >/dev/null; fi

echo "==> First run: replaying the last 60 sessions to seed the paper book"
cd "$APP"
[ -f data/state.json ] && ARG="" || ARG="--backfill 60"
./venv/bin/python run_daily.py $ARG
./venv/bin/python intraday_orb.py || echo "(ORB check failed; it will retry tomorrow)"

IP=$(curl -s -4 ifconfig.me || hostname -I | awk '{print $1}')
echo
echo "================================================================"
echo " Paper engine installed. Reports: http://$IP:$PORT/?key=$VT_KEY"
echo " Screener API:   http://$IP:$PORT/api/rank/index.json?key=$VT_KEY"
echo " ORB test:       http://$IP:$PORT/orb.html?key=$VT_KEY"
echo " Runs daily at 16:15 IST. Live trading: not possible (no order code)."
echo "================================================================"
