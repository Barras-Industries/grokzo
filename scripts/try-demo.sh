#!/usr/bin/env bash
# Try Grokzo with invented data. Needs only Docker: no Monzo account, no domain, no Cloudflare account.
#
#   scripts/try-demo.sh           # demo + temporary public HTTPS URL (so Grok can reach it)
#   scripts/try-demo.sh --local   # demo on http://localhost:8000 only (curl, MCP Inspector); GROKZO_DEMO_PORT changes the port
#   scripts/try-demo.sh --stop    # remove the demo containers
#
# The public mode uses a Cloudflare "quick tunnel": a random https://<words>.trycloudflare.com address that lasts
# until you stop it. It serves invented data only, and every MCP request still needs the token printed below.
set -euo pipefail
cd "$(dirname "$0")/.."

NET=grokzo-demo
APP=grokzo-demo
TUN=grokzo-demo-tunnel
CLOUDFLARED=cloudflare/cloudflared:2026.10.0
MODE=${1:-public}
PORT=${GROKZO_DEMO_PORT:-8000}

stop() { docker rm -f "$APP" "$TUN" >/dev/null 2>&1 || true; docker network rm "$NET" >/dev/null 2>&1 || true; }
if [ "$MODE" = "--stop" ]; then stop; echo "Grokzo demo stopped."; exit 0; fi
command -v docker >/dev/null || { echo "Docker is required: https://docs.docker.com/get-docker/" >&2; exit 1; }

stop
echo "Building Grokzo (first run takes a minute)..."
docker build -q -t grokzo:local . >/dev/null
docker network create "$NET" >/dev/null

if [ "$MODE" = "--local" ]; then
  URL=http://localhost:$PORT
else
  echo "Opening a temporary public HTTPS tunnel..."
  docker run -d --name "$TUN" --network "$NET" "$CLOUDFLARED" tunnel --no-autoupdate --url "http://$APP:8000" >/dev/null
  URL=""
  for _ in $(seq 1 30); do
    URL=$(docker logs "$TUN" 2>&1 | grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' | head -1 || true)
    [ -n "$URL" ] && break
    sleep 1
  done
  [ -n "$URL" ] || { echo "Could not open a tunnel; try --local" >&2; stop; exit 1; }
fi

SECRETS=$(docker run --rm grokzo:local grokzo gen-secrets)
TOKEN=$(echo "$SECRETS" | sed -n 's/^GROKZO_STATIC_TOKENS=//p')
PASS=$(echo "$SECRETS" | sed -n 's/^GROKZO_OWNER_PASSWORD=//p')
ENVFILE=$(mktemp)
chmod 600 "$ENVFILE"
{
  echo "$SECRETS"
  echo "GROKZO_PUBLIC_URL=$URL"
  echo "GROKZO_DEMO=1"
  [ "$MODE" = "--local" ] || echo "GROKZO_CLIENT_IP_HEADER=cf-connecting-ip"
} > "$ENVFILE"
PORTS=()
[ "$MODE" = "--local" ] && PORTS=(-p "127.0.0.1:$PORT:8000")
docker run -d --name "$APP" --network "$NET" --env-file "$ENVFILE" "${PORTS[@]}" \
  --read-only --tmpfs /tmp --tmpfs /data:uid=10001 --cap-drop ALL --security-opt no-new-privileges:true \
  grokzo:local >/dev/null
rm -f "$ENVFILE"

printf "Waiting for Grokzo"
for _ in $(seq 1 60); do
  if curl -fsS -m 5 "$URL/healthz" >/dev/null 2>&1; then break; fi
  printf "."; sleep 2
done
echo

cat <<EOF

Grokzo demo is running with invented data (no bank connected).

  Website       $URL
  MCP endpoint  $URL/mcp
  Token         $TOKEN
  Passphrase    $PASS   (only needed if Grok asks you to sign in to Grokzo)

$(if [ "$MODE" = "--local" ]; then
  echo "Grok cannot reach localhost. To try it with Grok, run scripts/try-demo.sh without --local."
else
  echo "Connect Grok:"
  echo "  - Grok Bot: \"Add this MCP server: $URL/mcp\" and give it the token when it asks."
  echo "  - grok.com: Connectors > New Connector > Custom > $URL/mcp, sign in with the passphrase, approve."
  echo "  Then ask: \"What did I spend yesterday?\""
fi)

Test without Grok:
  curl -s $URL/mcp -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \\
    -H 'Accept: application/json, text/event-stream' \\
    -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_balance","arguments":{}}}'

Stop it:  scripts/try-demo.sh --stop
EOF
