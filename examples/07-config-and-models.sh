#!/usr/bin/env bash
# 07 — Read/write configuration, then import and manage local model banks.
#
# Run from anywhere:
#   bash examples/07-config-and-models.sh
#
# All state is redirected into examples/.demo-run/ (project config, XDG user
# config, QWAN_HOME, and the model registry) so the example never edits your
# real profile, the checked-in examples/qwan.toml, or the repository.

set -euo pipefail

EXAMPLES="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEMO_DIR="${DEMO_DIR:-$EXAMPLES/.demo-run}"
WORK="$DEMO_DIR/config-and-models"
PROJECT="$WORK/project"
MODELS_DIR="$WORK/models"
HOME_DIR="$WORK/home"
XDG_CONFIG="$WORK/xdg-config"

rm -rf "$WORK"
mkdir -p "$PROJECT" "$MODELS_DIR" "$HOME_DIR" "$XDG_CONFIG"

# The project config is a copy of the pure, schema-valid sample qwan.toml.
cp "$EXAMPLES/qwan.toml" "$PROJECT/qwan.toml"

export QWAN_HOME="$HOME_DIR"
export QWAN_MODELS_DIR="$MODELS_DIR"
export XDG_CONFIG_HOME="$XDG_CONFIG"
unset QWAN_CONFIG 2>/dev/null || true
cd "$PROJECT"

echo "== 1. Show config file locations and effective values =="
qwan config path
qwan config list --show-origin

echo
echo "== 2. Read individual values =="
qwan config get train.epochs
qwan config get train.batch_size
qwan config get chat.temperature
qwan config get serve.port
qwan config get paths.models_dir

echo
echo "== 3. Change values in the project copy only =="
qwan config set train.epochs 3 --project .
qwan config set train.batch_size 8 --project .
qwan config set chat.temperature 0.5 --project .
qwan config set serve.port 8766 --project .
qwan config set general.output plain --project .

qwan config get train.epochs
qwan config get chat.temperature
qwan config get serve.port
qwan config get general.output
grep -E '^(epochs|batch_size|temperature|port|output) =' qwan.toml || true

echo
echo "== 4. Validate the project config against the schema =="
qwan config validate --project .

echo
echo "== 5. List models in the isolated registry (empty) =="
qwan models ls

echo
echo "== 6. Compile two banks and import them into the local registry =="
qwan compile "$EXAMPLES/models/tiny-mlp.qms" --out "$WORK/tiny-mlp.qbin"
qwan compile "$EXAMPLES/models/tiny-classifier.qms" --out "$WORK/tiny-classifier.qbin"

qwan models import "$WORK/tiny-mlp.qbin" --name tiny-mlp
qwan models import "$WORK/tiny-classifier.qbin" --name tiny-classifier

echo
echo "== 7. Inventory, inspect metadata, and tag =="
qwan models ls
qwan models info tiny-mlp
qwan models info tiny-classifier
qwan models tag add tiny-mlp demo
qwan models ls --tag demo

echo
echo "== 8. Export a model bundle and list what was written =="
qwan models export tiny-mlp "$WORK/exports/tiny-mlp"
find "$WORK" -maxdepth 4 -type f | sort

cat <<EOF

Registry root:   $MODELS_DIR
Project config:  $PROJECT/qwan.toml

Useful variants (with the same isolated environment):
  qwan config unset train.seed --project .
  qwan config validate --project .
  qwan models ls --json
  qwan models trash list
  qwan models rm tiny-classifier --yes
  qwan models trash restore tiny-classifier
  qwan models browse
EOF
