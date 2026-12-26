#!/usr/bin/env bash
# 04 — Run a scripted chat session, then show how to continue interactively.
#
# Run from anywhere:
#   bash examples/04-chat-session.sh
#
# The script pins the deterministic echo backend with --backend echo so the
# transcript is stable even when the compiled model is still untrained. The
# Textual UI is used by default on an interactive terminal; --plain is used
# here so the session can be captured and replayed in CI.

set -euo pipefail

EXAMPLES="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEMO_DIR="${DEMO_DIR:-$EXAMPLES/.demo-run}"
PROJECT="$DEMO_DIR/chat-demo"
STORE="$DEMO_DIR/chat-store"

export QWAN_HOME="$DEMO_DIR/qwan-home"
mkdir -p "$DEMO_DIR" "$QWAN_HOME" "$STORE"
rm -rf "$PROJECT"
mkdir -p "$PROJECT"
cp -R "$EXAMPLES/demo-workspace/." "$PROJECT/"
cd "$PROJECT"

echo "== 1. Compile the demo model =="
qwan compile model.qms --out compiled/tiny-story.qbin

echo
echo "== 2. Scripted plain-text chat session =="
qwan chat \
  --model compiled/tiny-story.qbin \
  --backend echo \
  --plain \
  --no-save \
  --store "$STORE" <<'EOF'
/help
Tell me about the lantern keeper in two sentences.
/stats
/clear
Write a short greeting for a new user of QWAN.
/quit
EOF

echo
echo "== 3. One-shot prompt (qwan run) =="
qwan run \
  --model compiled/tiny-story.qbin \
  --backend echo \
  --plain \
  --no-banner \
  "Summarize the demo workspace in one sentence."

cat <<EOF

Interactive session (Textual UI when available, plain fallback otherwise):
  cd "$PROJECT"
  qwan chat --model compiled/tiny-story.qbin --store "$STORE"

Useful slash commands inside chat:
  /help                 list commands
  /model <name|path>    switch the active model label
  /system <text>        show or set the system prompt
  /temp 0.5             set sampling temperature
  /stats                show context, token, and speed statistics
  /clear                clear the conversation (keeps system prompt)
  /save [title]         save the session
  /sessions             list saved sessions
  /load <id|title>      load a saved session
  /export notes.md      export the transcript as Markdown or JSON
  /quit                 leave chat

Resume the most recent saved session:
  qwan chat --model compiled/tiny-story.qbin --continue
EOF
