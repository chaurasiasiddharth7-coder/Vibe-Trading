#!/bin/bash
# Runs ON THE VPS (deploy_openbb.command copies it up). Adds OpenBB (the open-source data platform, from PyPI,
# made by the OpenBB team) as a research tool in the chat (chat.fairscoreguide.com), through OpenBB's MCP
# server. No API keys: prices, company profiles, financials, estimates, earnings calendar and news come from
# Yahoo Finance (NSE symbols end in .NS, e.g. RELIANCE.NS); Fama-French factor data from Ken French's site.
# Paper research only: nothing here can place an order. Safe to re-run.
set -u
DIR=/opt/openbb
LC=/opt/librechat
NAME=openbb-mcp
say() { echo "   $*"; }
die() { echo "STOP: $*"; exit 1; }

NET="$(docker inspect LibreChat -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' 2>/dev/null | awk '{print $1}')"
[ -n "$NET" ] || die "LibreChat isn't running; run deploy_chat.command first."
mkdir -p "$DIR/home"

echo "== OpenBB image (pinned versions from PyPI)"
cat > "$DIR/Dockerfile" <<'DOCKER'
FROM python:3.12-slim
ENV PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1
RUN pip install --no-cache-dir \
      openbb-core==2.0.1 openbb-mcp-server==2.0.1 \
      openbb-yfinance==2.1.0 openbb-equity==2.0.0 openbb-news==2.0.0 openbb-famafrench==2.0.0 \
 && useradd -m -u 1000 obb \
 && python -c "import openbb_core.api.rest_api"
USER obb
WORKDIR /home/obb
# Only the research categories; the server's site-packages are read-only to the obb user, so its
# install_skill tool can't write anything.
CMD ["openbb-mcp", "--host", "0.0.0.0", "--port", "8001", "--allowed-categories", "equity,news,famafrench"]
DOCKER
docker build -q -t openbb-mcp:local "$DIR" >/dev/null || die "Couldn't build the OpenBB image (see: docker build $DIR)."
say "Built."

echo "== OpenBB container (inside the chat's network only, no public port)"
docker rm -f "$NAME" >/dev/null 2>&1 || true
chown -R 1000:1000 "$DIR/home"
docker run -d --name "$NAME" --restart unless-stopped --network "$NET" \
  --read-only --tmpfs /tmp:size=64m -v "$DIR/home:/home/obb" \
  --memory 768m --cpus 0.5 --security-opt no-new-privileges \
  openbb-mcp:local >/dev/null || die "OpenBB didn't start."
ok=""
for i in $(seq 1 40); do
  code=$(docker exec LibreChat sh -c "wget -q -S -O /dev/null --header='Content-Type: application/json' --header='Accept: application/json, text/event-stream' --post-data='{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-03-26\",\"capabilities\":{},\"clientInfo\":{\"name\":\"check\",\"version\":\"1\"}}}' http://$NAME:8001/mcp 2>&1 | grep -c '200 OK'" 2>/dev/null)
  [ "${code:-0}" -ge 1 ] && { ok=1; break; }
  sleep 3
done
[ -n "$ok" ] && say "Answering inside the chat network." || die "OpenBB isn't answering (docker logs $NAME | tail -40)."
touch "$DIR/enabled"   # deploy_chat.command keeps OpenBB in the chat config when it rewrites it

echo "== Adding OpenBB to the chat"
cd "$LC" || die "No $LC"
python3 - <<'PY' || die "Couldn't edit librechat.yaml."
p = "librechat.yaml"
s = open(p).read()
block = """mcpServers:
  openbb:
    type: streamable-http
    url: http://openbb-mcp:8001/mcp
    timeout: 120000
    serverInstructions: true
"""
if "mcpServers:" not in s:
    # Above "endpoints:", so later appends to the endpoints list (9router) still land in that list.
    s = s.replace("\nendpoints:", "\n" + block + "endpoints:", 1) if "\nendpoints:" in s else s + "\n" + block
    open(p, "w").write(s)
PY
VER="$(docker exec LibreChat node -p "require('/app/package.json').version" 2>/dev/null)"
say "LibreChat ${VER:-version unknown}"
restart() {
  docker compose up -d --force-recreate api </dev/null >/dev/null 2>&1 || die "LibreChat didn't restart."
  for i in $(seq 1 40); do c=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3080/); [ "$c" = 200 ] && break; sleep 3; done
  [ "$c" = 200 ] || die "LibreChat didn't come back (docker compose logs api | tail -40)."
  sleep 8
}
restart
LOGS="$(docker logs --since 3m LibreChat 2>&1)"
if echo "$LOGS" | grep -qiE 'openbb.*(not allowed|blocked|ssrf|private)|(not allowed|blocked|ssrf).*openbb'; then
  say "This LibreChat blocks internal addresses for MCP; allowing just openbb-mcp."
  python3 - <<'PY'
p = "librechat.yaml"
s = open(p).read()
if "mcpSettings:" not in s:
    s = s.replace("mcpServers:", 'mcpSettings:\n  allowedDomains:\n    - "openbb-mcp"\nmcpServers:', 1)
    open(p, "w").write(s)
PY
  touch "$DIR/allow_domain"   # remembered for when deploy_chat.command rewrites the config
  restart
  LOGS="$(docker logs --since 3m LibreChat 2>&1)"
fi
if echo "$LOGS" | grep -qiE 'invalid custom config|config validation'; then
  die "LibreChat rejected the config; nothing else changed. Log: docker logs LibreChat | grep -i config"
fi
echo "$LOGS" | grep -i 'mcp' | grep -i 'openbb' | tail -4 | sed 's/^/   log: /'
say "Done. In the chat, choose OpenBB under MCP servers (or add it to an agent) to research with live data."
