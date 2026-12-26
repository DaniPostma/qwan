#!/usr/bin/env bash
# 01 — Quickstart: inspect the environment, compile a model, run one prompt.
#
# Run from anywhere:
#   bash examples/01-quickstart.sh
#
# The script copies the demo workspace into examples/.demo-run/quickstart so
# compiled artifacts and local state stay out of the source tree.

set -euo pipefail

EXAMPLES="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEMO_DIR="${DEMO_DIR:-$EXAMPLES/.demo-run}"
PROJECT="$DEMO_DIR/quickstart"

export QWAN_HOME="$DEMO_DIR/qwan-home"
mkdir -p "$DEMO_DIR" "$QWAN_HOME"
rm -rf "$PROJECT"
mkdir -p "$PROJECT"

echo "== 1. Check the installed CLI =="
qwan --version

echo
echo "== 2. Check the local environment =="
qwan doctor --plain

echo
echo "== 3. Create a project from the demo workspace =="
cp -R "$EXAMPLES/demo-workspace/." "$PROJECT/"
cd "$PROJECT"
find . -maxdepth 2 -type f | sort

echo
echo "== 4. Compile the declarative spec into one qbin v2 bank =="
qwan compile model.qms --out compiled/quickstart.qbin
ls -lh compiled/quickstart.qbin

echo
echo "== 5. Run one prompt (deterministic local echo backend) =="
# Use --backend echo for an untrained demo model; omit it once a model has
# been trained or a local runtime is available.
qwan run \
  --model compiled/quickstart.qbin \
  --backend echo \
  --plain \
  --no-banner \
  "Give me the first line of a harbor story."

echo
echo "== Next steps =="
cat <<EOF
Interactive chat:
  cd "$PROJECT"
  qwan chat --model compiled/quickstart.qbin --plain

Train the tiny model:
  bash "$EXAMPLES/03-train-demo.sh"

Project files:
  $PROJECT/model.qms
  $PROJECT/qwan.toml
  $PROJECT/compiled/quickstart.qbin
EOF
