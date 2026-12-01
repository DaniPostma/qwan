#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."

make -s compiler
out="${TMPDIR:-/tmp}/qwan-smoke.qbin"
./build/qwan-compile --dataset dataset --no-expanded --no-corpus --no-code \
    --limit 25 --out "$out" >/dev/null 2>&1

test -s "$out"

echo "smoke: ok"
