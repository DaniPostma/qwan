#!/usr/bin/env bash
# Generative diversity + throughput check (qbin v1.1, Step 5).
#
# Five fresh chats, each sending "hello" ten times with a shared -- within
# that chat -- session.qstate. Verifies:
#   * replies are sampled, not a fixed 1..10 replay;
#   * a repeated prompt in one chat changes context (repeat_streak path);
#   * aggregate generation throughput exceeds 50k tokens/sec.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODEL="${QWAN_MODEL:-$ROOT/compiled/qwan.qbin}"
EMBED="${QWAN_EMBED:-$ROOT/build/embed}"
TMP="$(mktemp -d /tmp/opencode/qwan-gen.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

if [[ ! -x "$EMBED" ]]; then
  echo "gen: missing $EMBED (run: make example)" >&2
  exit 1
fi
if [[ ! -f "$MODEL" ]]; then
  echo "gen: missing model $MODEL (run: qwan-studio compile)" >&2
  exit 1
fi

fail=0
total_tokens=0
total_ms=0

for chat in 1 2 3 4 5; do
  state="$TMP/chat-$chat.qstate"
  rm -f "$state"
  declare -a replies=()
  for turn in $(seq 1 10); do
    out="$(QWAN_STATE="$state" "$EMBED" "$MODEL" "hello" --trace 2>"$TMP/err")"
    replies+=("$out")
    trace="$(tail -n 40 "$TMP/err" | grep -m1 'gen tokens=' || true)"
    if [[ -n "$trace" ]]; then
      t="$(sed -n 's/.*gen tokens=\([0-9]*\).*/\1/p' <<<"$trace")"
      ms="$(sed -n 's/.*gen_ms=\([0-9.]*\).*/\1/p' <<<"$trace")"
      total_tokens=$((total_tokens + ${t:-0}))
      total_ms="$(awk -v a="$total_ms" -v b="${ms:-0}" 'BEGIN{printf "%.3f", a+b}')"
    else
      echo "gen: chat $chat turn $turn produced no generation trace" >&2
      fail=1
    fi
  done

  unique="$(printf '%s\n' "${replies[@]}" | sort -u | wc -l | tr -d ' ')"
  echo "chat $chat: ${unique}/10 unique replies"
  printf '  %s\n' "${replies[@]}" | sed 's/^/    /'

  if [[ "$unique" -lt 5 ]]; then
    echo "gen: chat $chat too repetitive (unique=$unique < 5)" >&2
    fail=1
  fi
  # A fixed 1..10 rotation would produce a stable first reply across chats;
  # cheap check: not all five chats may share the same first answer.
  printf '%s' "${replies[0]}" >"$TMP/first-$chat"
done

# Not a fixed order: the five first replies must not all be identical.
first_unique="$(for f in "$TMP"/first-*; do cat "$f"; echo; done | sort -u | wc -l | tr -d ' ')"
echo "first-reply diversity across chats: $first_unique/5"
if [[ "$first_unique" -lt 2 ]]; then
  echo "gen: fixed first reply across all chats (looks like a canned replay)" >&2
  fail=1
fi

tps="$(awk -v t="$total_tokens" -v ms="$total_ms" 'BEGIN{ if (ms>0) printf "%.0f", t*1000/ms; else print 0 }')"
echo "generated tokens: $total_tokens in ${total_ms}ms => ${tps} tokens/sec"
if [[ "${tps:-0}" -lt 50000 ]]; then
  echo "gen: throughput $tps tok/s below 50k target" >&2
  fail=1
fi

if [[ "$fail" -ne 0 ]]; then
  echo "gen: FAIL" >&2
  exit 1
fi
echo "gen: ok"
