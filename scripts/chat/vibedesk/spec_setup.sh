#!/bin/bash
# Runs ON THE VPS. Adds a default "Vibe desk" model spec to the chat: 9router's free DeepSeek model, the Strategy
# research prompt, and the vibedesk + openbb tools switched on automatically. Rolls back if LibreChat rejects it.
# The block is also saved to /opt/librechat-secrets/modelspec.yaml so deploy_chat.command keeps it. Safe to re-run.
set -u
LC=/opt/librechat; SAVE=/opt/librechat-secrets/modelspec.yaml
say() { echo "   $*"; }
die() { echo "STOP: $*"; exit 1; }
cd "$LC" || die "No $LC"
PROMPT_JSON=$(docker exec chat-mongodb mongosh --quiet LibreChat --eval 'const p=db.presets.findOne({title:"Strategy research"}); print(JSON.stringify((p&&p.promptPrefix)||""))' 2>/dev/null | tail -1)
[ -n "$PROMPT_JSON" ] && [ "$PROMPT_JSON" != '""' ] || die "Couldn't read the Strategy research prompt."
say "Prompt read (${#PROMPT_JSON} chars)."
cat > "$SAVE" <<YAML
modelSpecs:
  prioritize: true
  list:
    - name: "vibe-desk"
      label: "Vibe desk"
      default: true
      description: "Your signal board, VT engine and research tools (paper only)"
      mcpServers: ["vibedesk", "openbb"]
      preset:
        endpoint: "9router"
        model: "oc/deepseek-v4.1-flash-free"
        modelLabel: "Vibe desk"
        temperature: 0.3
        promptPrefix: ${PROMPT_JSON}
YAML
chmod 600 "$SAVE"
cp -p librechat.yaml librechat.yaml.bak-spec
python3 - "$SAVE" <<'PY' || die "Couldn't edit librechat.yaml."
import re, sys
block = open(sys.argv[1]).read()
p = "librechat.yaml"; s = open(p).read()
s = re.sub(r"(?m)^modelSpecs:\n(?:[ \t]+[^\n]*\n|\n)*", "", s)  # drop an older copy of ours
s = s.replace("\nendpoints:", "\n" + block + "endpoints:", 1)
open(p, "w").write(s)
PY
docker compose up -d --force-recreate api </dev/null >/dev/null 2>&1 || die "LibreChat didn't restart."
for i in $(seq 1 40); do c=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3080/); [ "$c" = 200 ] && break; sleep 3; done
sleep 8
L="$(docker logs --since 2m LibreChat 2>&1)"
if [ "$c" != 200 ] || echo "$L" | grep -qiE 'invalid custom config|config validation|zod'; then
  echo "$L" | grep -iE 'invalid|validation|zod' | head -5 | sed 's/^/   log: /'
  cp -p librechat.yaml.bak-spec librechat.yaml; rm -f "$SAVE"
  docker compose up -d --force-recreate api >/dev/null 2>&1
  die "LibreChat rejected the model spec; old config restored."
fi
echo "$L" | grep -iE 'mcp\]\[(vibedesk|openbb)\].*(Initialized|refreshed)' | tail -4 | sed 's/^/   log: /'
spec=$(curl -s http://127.0.0.1:3080/api/config | python3 -c 'import sys,json; d=json.load(sys.stdin); print("modelSpecs in config:", bool(d.get("modelSpecs")))' 2>/dev/null)
say "${spec:-config check skipped}"
echo DONE
