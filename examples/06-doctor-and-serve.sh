#!/usr/bin/env bash
# 06 — Diagnose the local install, then exercise the local HTTP server.
#
# Run from anywhere:
#   bash examples/06-doctor-and-serve.sh
#
# The server is started on 127.0.0.1:8765 in the background, queried with curl,
# and stopped on exit. Nothing leaves the machine.

set -euo pipefail

EXAMPLES="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEMO_DIR="${DEMO_DIR:-$EXAMPLES/.demo-run}"
PROJECT="$DEMO_DIR/serve-demo"
PORT="${QWAN_DEMO_PORT:-8765}"
HOST="127.0.0.1"
LOG="$DEMO_DIR/serve.log"

export QWAN_HOME="$DEMO_DIR/qwan-home"
mkdir -p "$DEMO_DIR" "$QWAN_HOME"
rm -rf "$PROJECT"
mkdir -p "$PROJECT"
cp -R "$EXAMPLES/demo-workspace/." "$PROJECT/"
cd "$PROJECT"

echo "== 1. Doctor: check Python, config, runtime, and model directories =="
qwan doctor --plain

echo
echo "== 2. Compile the bank to serve =="
qwan compile model.qms --out compiled/tiny-story.qbin
BANK="$PROJECT/compiled/tiny-story.qbin"

echo
echo "== 3. Start the local server on $HOST:$PORT =="
qwan serve --model "$BANK" --host "$HOST" --port "$PORT" >"$LOG" 2>&1 &
SERVER_PID=$!
cleanup() {
  if kill -0 "$SERVER_PID" 2>/dev/null; then
    kill "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

# Wait for the socket to accept HTTP requests.
BASE="http://$HOST:$PORT"
for _ in $(seq 1 50); do
  if curl --silent --fail "$BASE/v1/health" >/dev/null 2>&1; then
    break
  fi
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    echo "Server exited before becoming ready. Log:" >&2
    cat "$LOG" >&2
    exit 1
  fi
  sleep 0.2
done

echo "Server log:"
sed -n '1,12p' "$LOG"

echo
echo "== 4. GET /v1/health =="
curl --silent --fail "$BASE/v1/health"
echo

echo
echo "== 5. GET /v1/models =="
curl --silent --fail "$BASE/v1/models"
echo

echo
echo "== 6. POST /v1/chat/completions =="
curl --silent --fail \
  -X POST "$BASE/v1/chat/completions" \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "tiny-story",
    "messages": [
      {"role": "system", "content": "Answer in one short sentence."},
      {"role": "user", "content": "What is the lantern keeper story about?"}
    ],
    "max_tokens": 64,
    "temperature": 0.2
  }'
echo

echo
echo "== 7. Stop the server =="
cleanup
trap - EXIT

cat <<EOF

Run the server in the foreground instead:
  cd "$PROJECT"
  qwan serve --model "$BANK" --host $HOST --port $PORT

Then from another terminal:
  curl $BASE/v1/health
  curl $BASE/v1/models
EOF
