#!/usr/bin/env bash
# 02 — Compile sample .qms models and inspect the resulting qbin v2 banks.
#
# Run from anywhere:
#   bash examples/02-compile-model.sh
#   bash examples/02-compile-model.sh /tmp/qwan-banks
#
# The optional first argument is the output directory (default:
# examples/.demo-out).

set -euo pipefail

EXAMPLES="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-$EXAMPLES/.demo-out}"
export QWAN_HOME="${DEMO_DIR:-$EXAMPLES/.demo-run}/qwan-home"
mkdir -p "$OUT_DIR" "$QWAN_HOME"

echo "== 1. Compile a minimal inline-weight MLP =="
qwan compile "$EXAMPLES/models/tiny-mlp.qms" --out "$OUT_DIR/tiny-mlp.qbin"

echo
echo "== 2. Compile a dense classifier =="
qwan compile "$EXAMPLES/models/tiny-classifier.qms" --out "$OUT_DIR/tiny-classifier.qbin"

echo
echo "== 3. Compile a byte-level token embedder =="
qwan compile "$EXAMPLES/models/tiny-embedder.qms" --out "$OUT_DIR/tiny-embedder.qbin"

echo
echo "== 4. Inspect the compiled MLP model =="
qwan inspect model "$OUT_DIR/tiny-mlp.qbin"

echo
echo "== 5. Inspect the MLP tensors =="
qwan inspect tensors "$OUT_DIR/tiny-mlp.qbin"

echo
echo "== 6. Inspect the classifier model =="
qwan inspect model "$OUT_DIR/tiny-classifier.qbin"

echo
echo "== 7. Show the tensor table for the embedder =="
qwan inspect tensors "$OUT_DIR/tiny-embedder.qbin"

echo
echo "Compiled banks:"
ls -lh "$OUT_DIR"/*.qbin

cat <<EOF

Interactive equivalents:
  qwan studio --workspace "$EXAMPLES"
  qwan inspect model --tui "$OUT_DIR/tiny-mlp.qbin"
EOF
