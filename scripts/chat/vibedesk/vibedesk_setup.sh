#!/bin/bash
# Runs ON THE VPS (deploy_vibedesk.command copies it and server.py up). Gives the chat read-only tools over the
# desk: AlphaDesk's signal board, suggestions, strategies, paper trades, intraday/BTST, TradingAgents, plus the VT
# engine's published files (positions, rankings, run log). Paper only: no tool can place or change anything.
# Safe to re-run.
set -u
DIR=/opt/vibedesk; LC=/opt/librechat; NAME=vibedesk-mcp
say() { echo "   $*"; }
die() { echo "STOP: $*"; exit 1; }
[ -f /tmp/vibedesk_server.py ] || die "server.py wasn't copied up."
LNET="$(docker inspect LibreChat -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' 2>/dev/null | awk '{print $1}')"
[ -n "$LNET" ] || die "LibreChat isn't running."
DNET="$(docker inspect alphadesk-alphadesk-api-1 -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' 2>/dev/null | awk '{print $1}')"
[ -n "$DNET" ] || die "The desk (alphadesk-api) isn't running."
mkdir -p "$DIR" && chmod 700 "$DIR"
mv /tmp/vibedesk_server.py "$DIR/server.py"

echo "== Desk access key (read from the desk's own settings, never printed)"
KEY="$(sed -n 's/^API_AUTH_KEY=//p' /opt/vibe-trading/deploy/alphadesk/.env | tail -1 | tr -d '"'"'"'\r')"
[ -n "$KEY" ] || die "No API_AUTH_KEY in the desk's .env."
(umask 077; printf 'DESK_URL=http://alphadesk-api:8899\nDESK_KEY=%s\nVT_DIR=/vt/api\nVT_LOG=/vt/daily.log\n' "$KEY" > "$DIR/env")
say "Saved to $DIR/env (root only)."

echo "== Image"
cat > "$DIR/Dockerfile" <<'DOCKER'
FROM python:3.12-slim
ENV PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir mcp==1.30.0 httpx==0.28.1
COPY server.py /app/server.py
WORKDIR /app
CMD ["python", "/app/server.py"]
DOCKER
docker build -q -t vibedesk-mcp:local "$DIR" >/dev/null || die "Build failed (docker build $DIR)."
say "Built."

echo "== Container (chat network + desk network, no public port, read-only)"
VTAPI=/opt/vt_engine/www/api; VTLOG=/opt/vt_engine/data/daily.log
MOUNTS=()
[ -d "$VTAPI" ] && MOUNTS+=(-v "$VTAPI:/vt/api:ro") || say "No $VTAPI: VT tools will say so."
[ -f "$VTLOG" ] && MOUNTS+=(-v "$VTLOG:/vt/daily.log:ro")
docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --name "$NAME" --restart unless-stopped --network "$LNET" --env-file "$DIR/env" \
  --read-only --tmpfs /tmp:size=32m --memory 256m --cpus 0.3 --security-opt no-new-privileges \
  "${MOUNTS[@]}" vibedesk-mcp:local >/dev/null || die "Container didn't start."
docker network connect "$DNET" "$NAME" 2>/dev/null || true
sleep 4
code=$(docker exec LibreChat sh -c "wget -q -S -O /dev/null --header='Content-Type: application/json' --header='Accept: application/json, text/event-stream' --post-data='{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-03-26\",\"capabilities\":{},\"clientInfo\":{\"name\":\"check\",\"version\":\"1\"}}}' http://$NAME:8002/mcp 2>&1 | grep -c '200 OK'" 2>/dev/null)
[ "${code:-0}" -ge 1 ] && say "Answering inside the chat network." || die "Not answering (docker logs $NAME)."
# a real call through to the desk
t=$(docker exec "$NAME" python -c "import server,json; print(server.signal_board('core','LONG',3)[:300])" 2>&1 | tail -1)
say "Desk check: ${t:0:200}"
touch "$DIR/enabled"

echo "== Adding the tools to the chat"
cd "$LC" || die "No $LC"
cp -p librechat.yaml "librechat.yaml.bak-vibedesk"
python3 - <<'PY' || die "Couldn't edit librechat.yaml."
p = "librechat.yaml"; s = open(p).read()
if "  vibedesk:" not in s:
    block = "  vibedesk:\n    type: streamable-http\n    url: http://vibedesk-mcp:8002/mcp\n    timeout: 120000\n    serverInstructions: true\n"
    if "mcpServers:\n" in s:
        s = s.replace("mcpServers:\n", "mcpServers:\n" + block, 1)
    else:
        s = s.replace("\nendpoints:", "\nmcpServers:\n" + block + "endpoints:", 1)
if "mcpSettings:" in s and '"vibedesk-mcp"' not in s:
    s = s.replace("  allowedDomains:\n", '  allowedDomains:\n    - "vibedesk-mcp"\n', 1)
open(p, "w").write(s)
PY
docker compose up -d --force-recreate api </dev/null >/dev/null 2>&1 || die "LibreChat didn't restart."
for i in $(seq 1 40); do c=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3080/); [ "$c" = 200 ] && break; sleep 3; done
[ "$c" = 200 ] || { cp -p librechat.yaml.bak-vibedesk librechat.yaml; docker compose up -d --force-recreate api >/dev/null 2>&1; die "LibreChat didn't come back; old config restored."; }
sleep 8
L="$(docker logs --since 2m LibreChat 2>&1)"
if echo "$L" | grep -qiE 'invalid custom config|config validation'; then
  cp -p librechat.yaml.bak-vibedesk librechat.yaml; docker compose up -d --force-recreate api >/dev/null 2>&1
  die "LibreChat rejected the config; old config restored."
fi
echo "$L" | grep -i 'mcp' | grep -i 'vibedesk' | tail -3 | sed 's/^/   log: /'

echo "== Teaching the Strategy research preset about the tools"
docker exec chat-mongodb mongosh --quiet LibreChat --eval '
const q={title:"Strategy research"}; const p=db.presets.findOne(q);
if(p){ const add="\n\nYOUR DESK TOOLS (MCP server vibedesk, read-only, paper only): signal_board / find_on_board / list_universes for the AlphaDesk board; desk_suggestions and desk_brief for ideas and context; strategies, strategy_detail, strategy_health, scorecard for which strategies work; paper_trades, intraday_watchlist, btst_today for current paper activity; chart_signals and quotes for one stock; tradingagents_experiment for the TradingAgents study; vt_positions, vt_files, vt_read, vt_run_log for the VT engine (STRAT_xx). Use them before answering anything about today, never guess numbers, name the tool you used, and flag unproven strategies. For company data and news use the openbb tools (NSE symbols end in .NS).";
  if(!(p.promptPrefix||"").includes("YOUR DESK TOOLS")){ db.presets.updateOne(q,{$set:{promptPrefix:(p.promptPrefix||"")+add}}); print("preset updated"); } else print("preset already has it"); }
else print("no Strategy research preset");' 2>&1 | grep -v -i warning
echo DONE
