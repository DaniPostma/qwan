# A10 Report — Fast Weights / Test-Time Training (Run 3)

Status: implementation complete (infrastructure + documented research
hypothesis). Per swarm rules no compile, build, run, test, check, lint, or git
command was executed; verification was by inspection only. All code lives
under `src/train/fastweights/` plus this report. No TODO stubs, no external AI
or hosted dependencies, C++17 standard library only.

This Run 3 file supersedes the Run 2 shell-toast A10 report at the same path.

## Delivered files

| File | Purpose |
|---|---|
| `fastweight_types.hpp/.cpp` | Enums (kind/rule/write-head/read-head/reset-policy/mode/binding flags), `FastWeightConfig`, `FastWeightEntryConfig` (+ `inherit_defaults` resolution), validation (`bad_fast_weight*` codes), deterministic SplitMix64, CRC32C/CRC32, name hash, memory/compute/stats/result structs |
| `fastweight_memory.hpp/.cpp` | `FastWeightEntry`: flat deterministic parameter layout for linear associative memory, low-rank adapter delta, and 2-layer tanh MLP; read heads (linear/gated/normalized), write heads (linear/gated/normalized), delta/SGD-with-momentum/MLP backprop inference-time step, decay, L2 grad/param norm bound, deterministic reset, per-entry accounting and FLOP estimates, `FastWeightBundle` snapshot |
| `fastweight_store.hpp/.cpp` | `FastWeightStore`: entry lifecycle, session/turn/KV/latent reset policies, ephemeral vs persisted lifetime, per-entry/per-store memory limits, per-step compute budget, hooks, stats/accounting, `snapshot`/`restore`/`validate_bundle`/`prune_ephemeral` |
| `fastweight_hooks.hpp/.cpp` | `FastWeightKvBridge` (layer→entry bindings, KV append→write, query→read, KV reset forwarding) and `FastWeightLatentAdapter` (latent modulation read, transition write, hidden modulation, latent reset) |
| `fastweight_qbin_v3.hpp/.cpp` | qbin v3 codec for sections 144/145/146 (config 64 B, directory 160 B/entry, aligned data blob), CRC/determinism/bounds/overlap/reserved-field validation |
| `fastweight.hpp` | Umbrella include |

## Infrastructure vs research hypothesis

**Implemented infrastructure (deterministic, testable contract):**

- Explicit storage/update kinds: `LinearAssociative` outer-product memory
  (`M[key,value] + bias`), `AdapterDelta` low-rank `A[key,rank] * B[rank,value]`,
  and `MlpAssociative` small 2-layer `key -> hidden -> value` network.
- Inference-time gradient step with zero third-party math:
  - `UpdateRule::Delta`: residual `target - prediction`, closed-form outer
    product (linear) or low-rank gradient step (adapter), optional leak/decay.
  - `UpdateRule::Sgd`: same gradients with configurable momentum and
    optional `norm_bound` projection.
  - `UpdateRule::Mlp`: forward cache + backpropagation through the tanh MLP
    (`W1/b1/W2/b2`), optional momentum/decay.
- Read heads (linear, query-gated scalar sigmoid learned by SGD, L2-normalized
  query), write heads (linear, key-gated scalar sigmoid learned by SGD,
  L2-normalized key), temperature, weight scale, per-entry LR/decay/momentum.
- Ephemeral vs persisted modes: `Ephemeral` blocks are reset at session end
  and excluded from qbin serialization unless explicitly included; `Persisted`
  blocks survive sessions and serialize by default.
- Per-session reset policies: `Manual`, `OnSessionStart`, `OnSessionEnd`,
  `OnTurnEnd`, `OnKvReset` (per-layer or all), `OnLatentReset`,
  `OnWriteLimit` (reset when `write_count >= reset_after_writes`).
- Write/read heads, hooks (`on_before/after_read`, `on_before/after_write`,
  `on_reset`, session begin/end), KV and latent-reasoning bridges.
- Memory/compute accounting: per-entry and store totals split into parameter /
  momentum / metadata / persisted / ephemeral bytes, peak bytes, read/write/
  reset call and FLOP counters, per-inference-step FLOP budget enforcement.
- qbin v3 section encoding/decoding with stable deterministic layout.

**Research hypotheses (deliberately not claimed as proven):**

- That online delta-rule / adapter-delta / small-MLP updates improve latent
  reasoning accuracy, long-context recall, or KV compression quality on QWAN
  models. The code provides the mechanism and knobs, not an empirical result.
- That per-layer KV→fast-weight write-through and latent-transition writes are
  the best association geometry. Defaults are neutral; the integration points
  (`FastWeightKvBridge`, `FastWeightLatentAdapter`, hooks) allow alternative
  write heads, decay schedules, and candidate selection without changing the
  core.
- That gated heads and the chosen gate auxiliary LR (0.1×LR) are stable across
  scales; `norm_bound`, decay, and low LR exist as guard rails, but tuning
  belongs to the runtime/research driver.

## Configuration knobs (`FastWeightConfig`)

`enabled`, defaults: `default_mode`, `default_reset_policy`, `default_rule`,
`default_write_head`, `default_read_head`, `default_lr`, `default_decay`,
`default_momentum`, `default_temperature`, `default_gate_bias`,
`default_norm_bound`, `default_hidden_dim`, `default_rank`,
`default_layer_index`, `default_reset_after_writes`; limits:
`max_entries`, `max_key_dim`, `max_value_dim`, `max_hidden_dim`, `max_rank`,
`max_lr`, `min_temperature`, `max_decay`, `max_memory_bytes`,
`max_compute_ops_per_step`; behavior: `serialize_ephemeral`,
`strict_validation`, `reset_ephemeral_on_session_end`,
`require_valid_entries_on_restore`.

`FastWeightEntryConfig` carries name, kind, rule, heads, reset policy, dims
(`key_dim`, `value_dim`, `hidden_dim`, `rank`), layer index, binding flags,
reset-after-writes, mode, frozen, per-entry memory cap, lr/decay/momentum/
temperature/gate_bias/norm_bound/weight_scale, and `inherit_defaults`.
With `inherit_defaults=true`, scalar defaults above come from the global config
(MLP kind forces `UpdateRule::Mlp`; non-MLP coerces inherited MLP to Delta).
Non-inheriting callers use the entry values directly; zero `lr`/`decay` fields
are treated as inherit-sentinels and filled from global defaults.

## Public API summary

```cpp
using namespace qwan::train::fastweights;
FastWeightStore store(cfg);
store.set_hooks(hooks);
uint32_t id = 0;
store.add_entry(ecfg, &id, &err);

store.begin_session(session_id);
store.begin_turn();
store.begin_inference_step();
auto r = store.read(id, key.data(), key.size(), out.data(), out.size());
auto w = store.write(id, key.data(), key.size(), target.data(), target.size());
store.end_turn();
store.end_session();

FastWeightKvBridge kv(&store);
kv.bind_layer(layer, id);
kv.on_kv_append(layer, k.data(), k.size(), v.data(), v.size());
kv.on_kv_reset(layer);

FastWeightLatentAdapter latent(&store);
latent.bind_entry(id);
latent.modulate_hidden(latent_state.data(), latent_state.size(),
                       hidden.data(), hidden.size(), 0.25f);
latent.write_transition(pre.data(), pre.size(), post.data(), post.size());

FastWeightSectionSet sections;
encode_store(store, sections, {}, &err);
decode_into_store(sections, target_store, {}, &err);

MemoryAccounting mem = store.memory_accounting();
ComputeAccounting cmp = store.compute_accounting();
```

## qbin v3 fast-weight sections (IDs 144/145/146)

Section constants: ID 144 config, 145 directory, 146 data; kind 14; payload
version 1; alignment 64 (decoder also accepts any power-of-two alignment in
`[64, 2^20]`); directory count = entry count; data count = 0 with BLOB flag.
The codec returns complete section payloads plus directory metadata/CRCs; the
outer qbin container is owned by the qbin writer/loader integrators.

**144 `FastWeightConfigRec` (64 B, little-endian):**
`0 version=1`, `4 flags` (default persisted, serialize ephemeral, strict,
reset ephemeral on session end), `8 entry_count`, `12 max_entries`,
`16 default_rule`, `20 default_write_head`, `24 default_read_head`,
`28 default_reset_policy`, `32 lr`, `36 decay`, `40 momentum`,
`44 temperature`, `48 gate_bias`, `52 norm_bound`, `56 default_hidden_dim`,
`60 default_rank` (all enums/dims u32, floats f32). Runtime-only limits use
`FastWeightDecodeOptions::base_config` (or the destination store's config via
`decode_into_store`).

**145 `FastWeightRec` (160 B per entry):**
`0 name_hash`, `4 kind`, `8 rule`, `12 write_head`, `16 read_head`,
`20 reset_policy`, `24 key_dim`, `28 value_dim`, `32 layer_index`,
`36 reset_after_writes`, `40 binding_flags`, `44 flags` (persisted/frozen/
name-in-blob), `48 hidden_dim`, `52 rank`, `56 data_offset` (u64, section
relative, 64-aligned), `64 data_bytes` (u64), `72 max_memory_bytes` (u64),
`80 step_count`, `88 write_count`, `96 read_count`, `104 generation`,
`112 lr`, `116 decay`, `120 momentum`, `124 temperature`, `128 gate_bias`,
`132 norm_bound`, `136 weight_scale`, `140 reserved0=0`,
`144 data_crc32c` (u64, CRC32C of entry blob, high 32 bits zero),
`152 reserved1=0`.

**146 `FastWeightData`:** each entry region is 64-byte aligned and starts with
a 16-byte blob header: `magic "FWD1"`, `version=1`, `flags` (velocity present,
name present), `name_len`; padded UTF-8 name bytes (8-byte pad); then
`parameter_count` f32 values in layout order
`[main][aux][bias][hidden_bias][gate][read_gate]`, then velocity f32 values if
momentum is enabled. Decoder enforces exact sizes, finite floats, per-entry and
section CRCs, name hash, non-overlap, in-bounds offsets, aligned starts, enum
ranges, reserved-zero fields, and validates the resulting bundle against
limits. Encoding is deterministic (no timestamps/pointers).

## Memory and compute accounting

- `FastWeightStore::memory_accounting()` aggregates per-entry parameter bytes,
  momentum bytes (velocity allocated only when momentum > 0), metadata
  estimate, persisted vs ephemeral parameter bytes, and peak total bytes;
  `add_entry` enforces per-entry and global `max_memory_bytes`.
- FLOP estimates per read/write are derived from kind/heads/dims (e.g. linear
  read ≈ `2*k*v + v`; adapter ≈ `2*k*r + 2*r*v + v`; MLP includes hidden
  forward costs; writes add gradient-update costs). `max_compute_ops_per_step`
  is enforced against `step_flops_`, reset by `begin_inference_step()`,
  `begin_session()`, and `begin_turn()`. Budget rejections increment
  `stats().budget_rejections` and `compute_accounting().rejected_calls`.
- `stats()` exposes read/write/reset counts, session/turn counters, FLOP
  totals, last op sizes, last error norm, last entry ids, session state.

## Integration notes

- **Build wiring:** all sources are header+`.cpp` under
  `src/train/fastweights/`. The Makefile already includes `src/train/*/*.cpp`;
  CMake uses `GLOB_RECURSE` under `src/train/*.cpp` and should pick these up
  on reconfigure (`CONFIGURE_DEPENDS`). If the integrator's build omits nested
  train dirs, add `src/train/fastweights/*.cpp` to the library source list
  (no build files were edited by A10).
- **Latent reasoning:** bind an ephemeral or persisted block via
  `FastWeightLatentAdapter`; call `modulate_hidden` to add a read modulation
  to the reasoning hidden state, `write_transition(pre, post)` to store a
  test-time association, and `reset()`/`store.notify_latent_reset()` at
  reasoning-segment boundaries. `ResetPolicy::OnLatentReset` blocks clear on
  that boundary. Use `BindingFlag::BindLatent` as metadata for the runtime.
- **KV cache:** bind a block per layer via `FastWeightKvBridge::bind_layer`;
  route KV append/query through `on_kv_append`/`read_layer`; forward cache
  resets through `on_kv_reset(layer)` so `OnKvReset` blocks clear with the KV
  cache (per-layer matching uses the entry's `layer_index`, with `kNoLayer`
  matching all layers). The bridge stores no KV layout assumptions, so the
  runtime can pass key/value views of any head projection that matches the
  block dims.
- **Session lifecycle:** driver calls `begin_session`/`end_session` around a
  conversation/request lifetime and `begin_turn`/`end_turn` per decode step or
  turn. Ephemeral blocks clear at session end (controlled by
  `reset_ephemeral_on_session_end`); persisted blocks remain and can be
  snapshotted with `encode_store`.
- **Serialization:** qbin writer emits sections 144/145/146 from
  `FastWeightSectionSet`; loader validates with `decode_fastweight_sections`
  and installs via `decode_into_store`. Pass a `FastWeightDecodeOptions` with
  the runtime's limits (`base_config`) if destination limits differ from the
  64-byte record's stored fields.
- **Frozen/budgeted blocks:** `ecfg.frozen` rejects writes with
  `fast_weight_frozen`; disabled stores reject reads/writes with
  `fast_weight_disabled`; budget exhaustion returns `fast_weight_budget`;
  dimension errors return `bad_fast_weight_dim`.
