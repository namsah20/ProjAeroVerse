#!/bin/sh
# Share the chat from this machine over HTTPS, at no cost: the image of deploy/Dockerfile,
# listening on this machine only, behind a Cloudflare quick tunnel (no account needed).
# Works while this machine is on and awake; the link changes each time it is started.
#
#   deploy/share.sh         start, and print the link to give out
#   deploy/share.sh stop    stop the tunnel and the app
#
# Needs Docker (Docker Desktop or Colima), cloudflared, the database built with
# `make data ingest marts`, and the key in .env. See docs/deploy.md.
set -eu

IMAGE=aeroverse-public
NAME=aeroverse-share
PORT=8765
STATE=cache/public
LOG="$STATE/tunnel.log"
PIDS="$STATE/share.pids"

cd "$(dirname "$0")/.."

stop() {
    if [ -f "$PIDS" ]; then
        # The tunnel, and what keeps the machine awake.
        kill $(cat "$PIDS") 2>/dev/null || true
        rm -f "$PIDS"
    fi
    docker rm -f "$NAME" >/dev/null 2>&1 || true
}

if [ "${1:-}" = "stop" ]; then
    stop
    echo "Stopped: the link no longer works."
    exit 0
fi

command -v cloudflared >/dev/null || { echo "Install cloudflared first (brew install cloudflared)." >&2; exit 1; }
docker info >/dev/null 2>&1 || { echo "Start Docker first (Docker Desktop, or: colima start)." >&2; exit 1; }
[ -f data/aeroverse.duckdb ] || { echo "No database: run make data ingest marts first." >&2; exit 1; }
grep -q '^GEMINI_API_KEY=..' .env 2>/dev/null || echo "No key in .env: only answers already stored will work." >&2

stop
mkdir -p "$STATE"
if ! docker image inspect "$IMAGE" >/dev/null 2>&1 || [ "${REBUILD:-}" = 1 ]; then
    echo "Building the image (a few minutes the first time)..."
    docker build -q -f deploy/Dockerfile -t "$IMAGE" . >/dev/null
fi

# The tunnel first: its random name is the public name the app must serve.
: > "$LOG"
nohup cloudflared tunnel --no-autoupdate --url "http://localhost:$PORT" > "$LOG" 2>&1 &
TUNNEL=$!
HOST=""
for _ in $(seq 60); do
    HOST=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' "$LOG" | head -1 | sed 's|https://||') || true
    [ -n "$HOST" ] && break
    sleep 1
done
if [ -z "$HOST" ]; then
    kill "$TUNNEL" 2>/dev/null || true
    echo "The tunnel did not start; see $LOG." >&2
    exit 1
fi
# Keep the machine awake while the tunnel runs.
caffeinate -ims -w "$TUNNEL" >/dev/null 2>&1 &
echo "$TUNNEL $!" > "$PIDS"

# The same restrictions as deploy/compose.yaml, as this machine's user so the cache stays yours.
docker run -d --name "$NAME" --restart unless-stopped \
    --user "$(id -u):$(id -g)" --read-only --tmpfs /tmp --cap-drop ALL \
    --security-opt no-new-privileges:true \
    -p "127.0.0.1:$PORT:$PORT" \
    --env-file .env -e AEROVERSE_PUBLIC_HOST="$HOST" \
    -v "$PWD/data:/app/data:ro" -v "$PWD/cache:/app/cache" \
    "$IMAGE" >/dev/null

for _ in $(seq 60); do
    LINK=$(docker logs "$NAME" 2>&1 | grep -o "https://$HOST/api/session?token=[A-Za-z0-9_-]*" | tail -1) || true
    [ -n "$LINK" ] && break
    sleep 1
done
[ -n "$LINK" ] || { echo "The app did not start; see: docker logs $NAME" >&2; exit 1; }
echo "AeroVerse is online while this machine is on and awake. Give out this link:"
echo "$LINK"
