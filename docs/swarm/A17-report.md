# A17 — Latent Reasoning Engine (Run 3)

**Owner:** A17
**Owned paths:** `src/reasoning/latent/`, `docs/swarm/A17-report.md`
**Deliverable status:** complete (headers + implementations, no TODO/FIXME stubs,
C++17 standard library only).
**Note:** this report replaces the Run 2 A17 `qwan train` CLI report in this
slot; Run 2 train command files were not modified by this pass.

> Verification note: per swarm hard rules this agent did **not** compile,
> build, run, test, check, lint, or run git commands. Verification was by
> manual inspection of every file (shapes, control flow, accounting, and
> cross-header contracts). No runtime result is claimed.

## Shipped files

| File | Responsibility |
| --- | --- |
| `src/reasoning/latent/latent_types.hpp` | Status/halt-reason enums, `LatentConfig` (thought budget, halting/fast-path, token-space cost model, cache config), `LatentWeights`/`Matrix`, `LatentState`, `ThoughtState`, request/result types, `AccountingStats`, cache/trace/hook record types. |
| `src/reasoning/latent/latent_hooks.hpp` | Dependency-free `FastWeightHook` and `TraceCacheHook` interfaces plus `std::function`-backed `FunctionFastWeightHook` / `FunctionTraceCacheHook` adapters. |
| `src/reasoning/latent/latent_reasoner.hpp` / `.cpp` | Vector-space inner loop: init, iterative recurrent attention/FFN blocks, adaptive halting and fast path, readout, cache integration, hook orchestration, compute/bandwidth accounting. |
| `src/reasoning/latent/thought_cache.hpp` / `.cpp` | Thread-safe bounded thought cache: exact content-hash lookup then embedding cosine-similarity reuse, LRU eviction, byte/entry limits, hit/eviction stats. |
| `src/reasoning/latent/thought_state.hpp` / `.cpp` | Deterministic little-endian binary serialization/deserialization of `ThoughtState` with magic/version/shape validation and CRC-32, plus binary file save/load. |
| `src/reasoning/latent/latent.hpp` | Umbrella header for integrators. |

## Latent inner loop (no tokens)

`LatentReasoner::reason(ReasonRequest, ReasonResult)` runs entirely in float32
vector space; no tokenizer, sampler, or token emission is called.

1. **Query identity** — `query_hash` is caller-supplied or computed with
   deterministic FNV-1a 64 over the embedding’s float bits
   (`hash_embedding`).
2. **Reuse** — internal `ThoughtCache` lookup (hash then embedding cosine
   similarity, isolated by config+weights fingerprint), then optional external
   `TraceCacheHook` lookup. Both short-circuit with 0 thought steps.
3. **Latent state init** — input embedding is projected through optional
   `init_proj [dim, input_dim]` + `init_bias`, or copied when `init_proj` is
   empty and `input_dim == dim`. The state is `[slots, dim]` (broadcast from
   the initial vector across slots), enabling multi-slot latent attention.
4. **Thought steps** — up to the budget (`request.thought_budget` override,
   else `config.max_thought_steps`; `0` is legal). Each step applies
   `recurrent_blocks` residual blocks:
   - weightless RMSNorm (`rms_eps`) per slot;
   - multi-head self-attention across latent slots (`heads` divides `dim`,
     Q/K/V `[dim,dim]`, scaled dot-product + stable softmax, output projection
     `Wo`);
   - residual step `h += step_size * attn_out`;
   - RMSNorm + SiLU FFN (`w1 [hidden,dim]`, `w2 [dim,hidden]`) residual update.
   Weights are supplied through `LatentWeights`; missing blocks are
   deterministically seeded (SplitMix64, Xavier-like scale) from `config.seed`.
5. **Readout** — pooling mode `MeanPool` (default), `LastSlot`, or `FirstSlot`,
   then optional `readout_proj [readout_dim, dim]` + `readout_bias` (identity
   copy when empty and `readout_dim == dim`).
6. **Results** — `ReasonResult` contains final latent state, readout,
   steps/halt reason/difficulty/last relative delta, cache/fast-path flags,
   accounting, and a populated `ThoughtState`.

The loop is deterministic for fixed inputs, config, and weights (no RNG in the
inner loop; deterministic hash/similarity/cache ordering).

## Thought budget, adaptive halting, fast-path skip

- **Thought budget knob:** `LatentConfig::max_thought_steps` plus per-request
  `ReasonRequest::thought_budget` (`-1` uses config; `0` forces zero steps).
- **Difficulty:** `norm(pool(latent)) / (norm + difficulty_scale)`; 0 is easy.
- **Fast path (0 steps):** before any thought step, a query halts as
  `HaltReason::FastPath` if the halting head (when present) gives probability
  `>= halt_threshold`, or if `difficulty <= fast_path_threshold`. The decision
  can be forced with `fast_path_override` (1 = force fast path, 2 = force full
  reasoning). Fast path still performs init + readout and populates cache.
- **Adaptive halting during steps:** after each step (`step >= min_steps`),
  stop with `Converged` when relative latent change
  `||h_new - h_old|| / (||h_old|| + 1e-6) <= convergence_eps`, or with
  `HaltingHead` when a linear halting head `sigmoid(w·pool(h) + b)` reaches
  `halt_threshold`. Otherwise the loop stops at `StepBudget`.
- Other stop reasons: `Cancelled` (optional callback polled before each step),
  `CacheHit`, `TraceCacheHit`. `budget_steps` and `budget_unused` are recorded.

## Thought state serialization

`serialize_thought_state` / `deserialize_thought_state` (and binary file
`save_thought_state` / `load_thought_state`) encode query hash, config
fingerprint, dim/slots, steps, halt reason, difficulty, last delta, flattened
latent state, readout, and a trailing CRC-32/IEEE. Magic `"QWLT"`, format
version `1`, little-endian fixed-width fields, exact header size 60 bytes.
Deserialization validates magic, version, `dim*slots == latent_count`,
halt-reason range, exact payload length, and CRC; failures return
`Status::CorruptData` / `IoError` and leave `out` untouched.

## Thought cache

- Keys: `query_hash` (+ config/weights fingerprint), with optional embedding
  for similarity reuse.
- **Hash path:** exact `(query_hash, config_hash)` match wins, LRU updated.
- **Embedding path:** when enabled, scans same-config entries with matching
  `embedding_dim`, computes cosine similarity, accepts the highest
  `>= similarity_threshold`; returns `CacheLookupInfo` with hit kind, entries
  scanned, bytes compared, MACs, similarity.
- Bounded by `max_entries` and `max_bytes`; LRU eviction is deterministic;
  duplicate keys update in place; oversized entries are rejected and counted.
- Thread-safe via `std::mutex`; engine clears cache on initialize /
  `set_weights` so stale dimensions/weights cannot be reused.
- Cache hits return the cached latent state + readout with 0 thought steps and
  use the cached entry’s original step count as the token-space counterfactual
  baseline for savings accounting.

## Fast-weights and trace-cache integration hooks

**`FastWeightHook`** (pointer set on the engine, no link-time dependency on a
fast-weight store):
- `begin_query(HookQueryInfo, HookAccounting&)` — once before the step loop
  (only when steps will run).
- `before_step(LatentState&, HookStepInfo, HookAccounting&)` — may mutate the
  latent state in place (e.g. apply a low-rank fast-weight delta).
- `after_step(const LatentState&, HookStepInfo, HookAccounting&)` — observe
  updated state / update fast weights.
- `end_query(HookQueryInfo, const HookAccounting&)` — cleanup.
Hook-reported `bytes_read`, `bytes_written`, `macs`, `flops` are added into
the request accounting. `FunctionFastWeightHook` wraps lambdas/callables.

**`TraceCacheHook`**:
- `lookup(HookQueryInfo, TraceRecord&, bool& found, HookAccounting&)` runs
  before init; an accepted hit must match `dim`, `slots`, latent length
  (`dim*slots`), and readout length, and short-circuits with 0 steps
  (`HaltReason::TraceCacheHit`).
- `store(const TraceRecord&, HookAccounting&)` receives completed traces
  (including fast-path/budget-0 results). Hook failures surface as
  `Status::HookError`.

`FunctionTraceCacheHook` adapts callables. Both hooks are optional; either can
be used independently of the internal `ThoughtCache`.

## Compute / bandwidth accounting

`AccountingStats` reports per-request:

- `thought_steps`, `budget_steps`, `budget_unused`, `halting_checks`;
- compute: `matmul_macs`, `elementwise_flops`, `hook_macs`, `hook_flops`,
  `total_flops() = 2*matmul_macs + elementwise_flops + 2*hook_macs +
  hook_flops` (`cache_lookup_macs` reported separately);
- bandwidth: `latent_weight_bytes_read`, `latent_state_bytes_read`,
  `latent_state_bytes_written`, `input_embedding_bytes_read`,
  `hook_bytes_read/written`, `cache_lookup_bytes`, `latent_bytes()` total;
- token-space comparison: `token_space_baseline_steps`,
  `token_space_tokens`, `token_space_bytes`, `tokens_emitted` (always 0 for
  the latent path), `bytes_saved`, `bandwidth_ratio`;
- flags: `cache_hit`, `trace_cache_hit`, `fast_path`.

### How it saves bandwidth vs token-space CoT

Token-space chain-of-thought must (a) emit tokens autoregressively and (b)
re-read model weights and growing KV context for every emitted token, plus
decode/attention overhead. The latent engine emits **zero tokens**; each
thought step only reads its recurrent-block weights and the small latent state
`[slots, dim]`, and the context never grows with emitted tokens.

Per thought step, with `D=dim`, `F=hidden_dim`, `S=slots`, `B=recurrent_blocks`:

- latent block weights read = `B * (4*D^2 + 2*F*D) * 4` bytes;
- latent MACs = `B * (4*D^2*S + 2*S^2*D + 2*F*D*S)` (attention + FFN);
- latent state traffic is `O(B*S*D)` floats, independent of sequence length;
- plus optional halting-head / hook / cache lookup bytes.

Counterfactual token-space CoT cost configured by
`TokenSpaceCostModel` (caller supplies the target token model’s measured
per-token traffic; no numbers are hardcoded/fabricated):

```
tokens = baseline_steps * tokens_per_thought_step
token_space_bytes = tokens * (weight_bytes_per_token + kv_bytes_per_token)
                  + baseline_steps * fixed_bytes_per_step
bytes_saved = max(0, token_space_bytes - latent_bytes)
bandwidth_ratio = latent_bytes / token_space_bytes   (0 if baseline unset)
```

`baseline_steps` is the executed thought-step count (for cache/trace hits it
is the original cached step count). If the token model’s per-token traffic is
set, the savings and ratio are filled automatically; with the default zero
cost model the baseline is reported as 0 rather than inventing a figure. Easy
queries on the fast path execute 0 thought steps (no latent loop, no tokens,
no KV growth); cache hits skip init/loop/readout compute entirely.

## Integration notes

- **Fast weights (A16/adapters/run 3 runtime):** implement `FastWeightHook`
  (or wrap a lambda via `FunctionFastWeightHook`) and call
  `engine.set_fast_weight_hook(&hook)`. Apply fast-weight transforms in
  `before_step`; feed observed deltas back to the fast-weight store in
  `after_step`; report touched bytes/MACs through `HookAccounting` so
  `latent_bytes()` stays accurate. The hook receives `HookStepInfo` with the
  1-based step, total budget, dim/slots, and block count.
- **Trace cache:** attach `TraceCacheHook` with `set_trace_cache_hook(&hook)`.
  Lookups run after the internal thought cache and before latent init; stored
  traces contain query hash, embedding, latent state, readout, steps, halt
  reason, and difficulty. Keep external trace keys compatible with
  `hash_embedding` / `query_hash` if cross-sharing with the internal cache.
- **No tokenizer dependency:** input is an embedding pointer/width; an
  upstream intent/embedding stage supplies it, and a downstream composer
  consumes `ReasonResult::readout` or `ThoughtState::readout`. `ThoughtState`
  can be persisted with `save_thought_state` and replayed/audited later.
- **Build wiring:** root `CMakeLists.txt` currently globs explicit source
  directories and does not list `src/reasoning/latent/`; the integrator should
  add `${CMAKE_CURRENT_SOURCE_DIR}/src/reasoning/latent/*.cpp` to
  `QWAN_LIB_SOURCES` (or a separate static target). No root/shared files were
  modified by A17 per ownership rules.
- **Cache configuration:** `LatentConfig::cache` controls entry/byte caps and
  similarity threshold; disable with `use_thought_cache=false` or
  `cache.enabled=false`. Similarity reuse compares raw `input_dim` embeddings
  via cosine similarity and only across entries with the same
  config+weights fingerprint.
- **Defaults:** `dim=64`, `slots=1`, `hidden=2*dim`, `heads=1`,
  `max_thought_steps=8`, `recurrent_blocks=1`, fast-path threshold 0.15,
  halting threshold 0.85, convergence eps 1e-3. All are configuration knobs.
