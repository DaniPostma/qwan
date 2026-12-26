#!/usr/bin/env bash
# 03 — Train the demo workspace model and inspect the result.
#
# Run from anywhere:
#   bash examples/03-train-demo.sh
#
# Training runs non-interactively (--no-tui), uses the tiny story corpus in
# examples/demo-workspace/data/train.txt, and writes under
# examples/.demo-run/train-demo/.

set -euo pipefail

EXAMPLES="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEMO_DIR="${DEMO_DIR:-$EXAMPLES/.demo-run}"
PROJECT="$DEMO_DIR/train-demo"

export QWAN_HOME="$DEMO_DIR/qwan-home"
mkdir -p "$DEMO_DIR" "$QWAN_HOME"
rm -rf "$PROJECT"
mkdir -p "$PROJECT"
cp -R "$EXAMPLES/demo-workspace/." "$PROJECT/"
cd "$PROJECT"

echo "== 1. Compile the initial model bank =="
qwan compile model.qms --out compiled/tiny-story.qbin

echo
echo "== 2. Check configuration and environment =="
qwan doctor --plain

echo
echo "== 3. Train for two epochs on the tiny story corpus =="
# qwan.toml supplies [train] defaults; explicit flags override them.
# Remove --no-tui on an interactive terminal to watch the Textual trainer.
qwan train model.qms \
  --dataset data/train.txt \
  --epochs 2 \
  --batch-size 4 \
  --seed 7 \
  --checkpoint-dir checkpoints \
  --no-tui

echo
echo "== 4. Inspect the compiled bank =="
qwan inspect model compiled/tiny-story.qbin

echo
echo "== 5. Checkpoints written =="
if compgen -G "checkpoints/*" > /dev/null; then
  ls -lh checkpoints/
  for checkpoint in checkpoints/*.qbin; do
    [ -e "$checkpoint" ] || continue
    echo
    echo "-- inspecting $checkpoint --"
    qwan inspect model "$checkpoint"
  done
else
  echo "No checkpoint files were written to checkpoints/."
fi

cat <<EOF

Training workspace:
  $PROJECT

Interactive trainer:
  cd "$PROJECT"
  qwan train model.qms --dataset data/train.txt --epochs 2 --batch-size 4

Chat with the compiled bank:
  qwan chat --model "$PROJECT/compiled/tiny-story.qbin" --plain
EOF
