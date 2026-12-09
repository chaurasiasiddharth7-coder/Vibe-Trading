#!/bin/bash
# Runs ON THE VPS (wire_tradingagents.command copies it up). Gives the desk's TradingAgents service a model
# through the chat's 9router: makes a "tradingagents" router key, writes /opt/9router-secrets/ta.env,
# joins 9router to the desk's Docker network and restarts only the tradingagents container. Safe to re-run.
set -u
SECRETS=/opt/9router-secrets; PORT=20129
MODEL="${TA_MODEL:-oc/deepseek-v4.1-flash-free}"
say() { echo "   $*"; }
die() { echo "STOP: $*"; exit 1; }
docker ps --format '{{.Names}}' | grep -qx 9router || die "9router isn't running; run deploy_router.command first."
PW="$(cat "$SECRETS/password" 2>/dev/null)"; [ -n "$PW" ] || die "No router password in $SECRETS/password."

echo "== Router key for TradingAgents"
if [ ! -s "$SECRETS/ta_key" ]; then
  TOK=$(curl -s -D - -o /dev/null -H 'Content-Type: application/json' -d "{\"password\":\"$PW\"}" \
        "http://127.0.0.1:$PORT/api/auth/login" | tr -d '\r' | sed -n 's/^[Ss]et-[Cc]ookie: auth_token=\([^;]*\).*/\1/p' | head -1)
  [ -n "$TOK" ] || die "Couldn't sign in to 9router."
  k=$(curl -s -X POST -H "Cookie: auth_token=$TOK" -H 'Content-Type: application/json' -d '{"name":"tradingagents"}' \
        "http://127.0.0.1:$PORT/api/keys" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("key",""))' 2>/dev/null)
  [ -n "$k" ] || die "Couldn't create the key."
  (umask 077; printf '%s' "$k" > "$SECRETS/ta_key"); say "Created."
else
  say "Already there."
fi

echo "== Checking the model answers ($MODEL)"
ans=$(curl -s -m 90 -H "Authorization: Bearer $(cat "$SECRETS/ta_key")" -H 'Content-Type: application/json' \
      -d "{\"model\":\"$MODEL\",\"messages\":[{\"role\":\"user\",\"content\":\"Reply with the word ready.\"}],\"max_tokens\":20}" \
      "http://127.0.0.1:$PORT/v1/chat/completions" | python3 -c 'import sys,json; d=json.load(sys.stdin); print((d.get("choices") or [{}])[0].get("message",{}).get("content","") or d.get("error"))' 2>&1)
say "Model says: ${ans:0:80}"

echo "== Settings file for TradingAgents"
(umask 077; printf 'TRADINGAGENTS_BASE_URL=http://9router:20128/v1\nTRADINGAGENTS_MODEL=%s\nTRADINGAGENTS_MODEL_API_KEY=%s\n' \
  "$MODEL" "$(cat "$SECRETS/ta_key")" > "$SECRETS/ta.env")
say "Written ($SECRETS/ta.env, readable by root only)."

echo "== Network"
NET=$(docker inspect alphadesk-tradingagents-1 -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' 2>/dev/null | awk '{print $1}')
[ -n "$NET" ] || die "The tradingagents container isn't there; run deploy_all.command first."
docker network connect "$NET" 9router 2>/dev/null && say "9router joined $NET." || say "9router already on $NET."

echo "== Restarting TradingAgents only"
cd /opt/vibe-trading/deploy/alphadesk || die "No desk folder."
docker compose up -d --no-deps --force-recreate tradingagents </dev/null >/dev/null 2>&1 || die "Restart failed (docker compose logs tradingagents)."
sleep 6
h=$(docker exec alphadesk-alphadesk-api-1 python -c "import urllib.request;print(urllib.request.urlopen('http://tradingagents:8790/health',timeout=10).read().decode())" 2>&1 | tail -1)
say "TradingAgents health from the desk: $h"
echo "DONE"
