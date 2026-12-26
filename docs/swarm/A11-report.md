# A11 Report — Training Adapters (LoRA-Style, Run 3)

Owner: A11 (Run 3). Owned paths written: `src/train/adapters/` and this
report only. No compile, build, run, test, check, lint, or git command was
executed. C++17 standard library only (plus the existing in-repo training
`types.hpp`/`checksum.hpp` and runtime dense quant/activation descriptors).
No TODO stubs remain.

## Shipped files

| File | Purpose |
|------|---------|
| `src/train/adapters/adapter_types.hpp/.cpp` | Shared constants, qbin v3 section IDs 136–138, metadata/target specs, init config, memory usage, budget, example type, tag join/split, metadata validation. |
| `src/train/adapters/adapter.hpp/.cpp` | `Adapter` storage: shared rank/alpha/scale per adapter, multiple `AdapterTarget` projections, A `[rank,in]` / B `[out,rank]`, deterministic Kaiming init + zero-B, forward delta, A/B backward (with optional `grad_x` and application weight), param export/import to `qwan::train::Parameter`, memory accounting. Also `AdapterStack` / `AdapterApplication` / `AdapterComposition`. |
| `src/train/adapters/adapter_format.hpp/.cpp` | Concrete byte layouts for qbin v3 sections 136 `AdapterConfigRec` (64 B), 137 `AdapterDesc[count]` (128 B) + `TargetDesc` (64 B in data blob), 138 `AdapterData` blob; deterministic encode/decode with CRC32C validation of payload, string blob, target table, every A/B matrix, zero-padding checks, overlap/bounds checks. Also `.qadapter` artifact bundle (header + three section payloads). |
| `src/train/adapters/adapter_quant.hpp/.cpp` | Quant-aware merge/unmerge: f32 merge/unmerge and int8/int4 symmetric per-tensor/per-row/per-column quantized merge/unmerge (`OwnedQuantMatrix`, `dense::QuantMatrix` view), dequant/quantize helpers, sequential square-layer merge. |
| `src/train/adapters/adapter_linear.hpp/.cpp` | Fused adapter-aware linear: `LinearBaseView` (f32 or `dense::QuantMatrix` base, optional bias), `fused_linear_forward`/`fused_linear_backward` with activation, additive/stacked weighted multi-adapter application, sequential residual composition (square layers), base `grad_x`/`grad_w`/`grad_bias`, `AdapterAwareLinear` wrapper, scratch-byte estimate. |
| `src/train/adapters/adapter_train.hpp/.cpp` | `AdapterTrainer`: microbatching, gradient accumulation/averaging, deterministic shuffling, local SGD/Adam/AdamW, gradient value/norm clipping, optional external optimizer and forward/loss/backward hooks, time-budget and max-step stops, elapsed/throughput stats, built-in fused-linear MSE data objective, metadata step accounting. |
| `src/train/adapters/adapter_registry.hpp/.cpp` | `AdapterRegistry` load (artifact file, bytes, section set) / list / find / remove / enable; atomic batch loads; unique id/name; weighted name selection and select-all; memory accounting, `check_adapter_budget`, `within_budget`. |
| `src/train/adapters/adapters.hpp` | Umbrella public header. |

## Adapter representation and math

For target `module` with `W` of shape `[out, in]`:

```
z = x @ W^T + b
delta = (alpha / rank) * (x @ A^T) @ B^T
y = z + sum_i (stack_scale * w_i) * delta_i     (Additive / Stacked)
y = (I + ...) residual chain applied in order    (Sequential, square only)
out = activation(y)
```

- `A` is `[rank, in_features]`, `B` is `[out_features, rank]`, both row-major
  f32. Default init: `A ~ KaimingNormal(gain=sqrt(2)/sqrt(fan_in))`,
  `B = 0` (so initial delta is exactly zero). Kaiming uniform is also
  supported. Per-target RNG seed is `SplitMix64::mix(cfg.seed, fnv1a(module))`.
- Backward accumulates weighted `grad_A`/`grad_B` into each target and
  optionally `grad_x`, `grad_bias`, and f32 base `grad_w`; quantized bases
  support `grad_x` only. Sequential backward replays forward inputs and
  backprops through the residual chain.
- Merge/unmerge into f32 base: `merge_stack_into_f32` /
  `unmerge_stack_from_f32`. Quant-aware: `merge_stack_into_quantized` /
  `unmerge_stack_from_quantized` dequantize the base, apply/subtract the stack
  delta, and requantize into the requested int8/int4 format and granularity
  (symmetric zero point 0). Sequential merges into f32 work for square layers;
  sequential unmerge is rejected (remove in reverse order against direct base
  weights).

## qbin v3 adapter section payload format (payload_version 1, kind 13)

`docs/spec/qbin-v3.md` allocates IDs 136–138, record sizes 64/128 and the
`bad_adapter` error code, but does not yet specify field layouts. This module
defines a deterministic concrete layout; the integrator should fold these
tables into the spec or treat them as the adapter section payload schema.

All integers little-endian, f32 IEEE-754 binary32, strings UTF-8 bytes.

### Section 136 `AdapterConfig` (64 B, count 1)

| off | size | field |
|---:|---:|---|
| 0 | 4 | `payload_version = 1` |
| 4 | 4 | `record_bytes = 64` |
| 8 | 4 | `adapter_count` (must equal directory count) |
| 12 | 4 | `max_rank` (informational) |
| 16 | 4 | `first_alpha` (informational) |
| 20 | 4 | `flags = 0` |
| 24 | 8 | `data_size` (must equal section 138 byte size) |
| 32 | 4 | `data_crc32c` over entire section 138 payload |
| 36 | 4 | `string_blob_offset` (64) |
| 40 | 4 | `string_blob_size` |
| 44 | 4 | `string_blob_crc32c` |
| 48 | 4 | `target_table_offset` |
| 52 | 4 | `target_table_count` |
| 56 | 8 | `total_parameters` (sum of all A+B element counts) |

### Section 137 `AdapterDirectory` (`AdapterDesc[count]`, 128 B each)

| off | size | field |
|---:|---:|---|
| 0 | 4 | `payload_version = 1` |
| 4 | 4 | `record_bytes = 128` |
| 8 | 4 | `adapter_id` (nonzero, unique) |
| 12 | 4 | `kind = 0` (LoRA) |
| 16 | 4 | `flags` (bit 0 = enabled; others zero) |
| 20/24 | 4/4 | `name` offset/len into string blob |
| 28/32 | 4/4 | `description` offset/len |
| 36/40 | 4/4 | `tags` offset/len (newline-joined) |
| 44/48 | 4/4 | `base_model` offset/len |
| 52/56 | 4/4 | `dataset` offset/len |
| 60 | 4 | `target_count` |
| 64 | 4 | `target_offset` (absolute in section 138, 64-aligned) |
| 68 | 4 | `rank` |
| 72 | 4 | `alpha` f32 |
| 76 | 4 | `dropout` f32 (validated in `[0,1)`; metadata hint, not applied by fused inference) |
| 80 | 8 | `param_count` |
| 88 | 8 | `trained_steps` |
| 96 | 8 | `created_unix` |
| 104 | 8 | `tensor_bytes` |
| 112 | 8 | reserved 0 |
| 120 | 8 | reserved 0 |

### Section 138 `AdapterData` blob

Header 64 B at offset 0: magic `"QAD1"` (0x31444151), version 1, header
bytes 64, string blob offset/size, target table offset/count, target record
bytes 64, tensor blob offset/size (u64), string/target/tensor CRC32C,
reserved 0. Then: raw string blob; zero-pad to 64; `TargetDesc[total]`
(64 B each); zero-pad to 64; tensor blob. Tensor regions are A then B per
target, each 64-byte aligned with zero padding between.

`TargetDesc` (64 B): `payload_version = 1`, `record_bytes = 64`,
`module` offset/len, `in_features`, `out_features`, `rank`, `flags = 0`,
`alpha` f32, `scale` f32, `a_offset` (u32, 64-aligned), `b_offset` (u32,
64-aligned), `a_crc32c`, `b_crc32c`, reserved u64 0. Matrix byte sizes are
`rank * in * 4` and `out * rank * 4`. Offsets are u32, so a single data blob
is limited to < 4 GiB.

Decode verifies all header/config cross-fields, CRCs, alignment, bounds,
non-overlapping target/tensor intervals, string slices, edge cases, finite
values, duplicate modules, alpha/scale consistency, and aggregate counts.
`AdapterSectionSet` returns the three payloads for embedding by a v3 writer
(directory flags: 136/137 can be REQUIRED; 138 BLOB; payload_version 1;
counts 1, adapter_count, 0; section IDs 136/137/138; kind 13).

`.qadapter` artifact: 64-byte header (`"QWADAPT3"`, version 1, 3 sections,
adapter_count, three payload sizes + CRC32C) followed by config || directory
|| data. Written atomically via temp sibling + rename.

## Training contract

- `AdapterTrainer` accepts `AdapterTrainConfig`, an `AdapterStack`, an optional
  `LinearBaseView`, and optional `AdapterTrainHooks`. With empty hooks it runs
  the built-in fused-linear MSE objective on `set_data` examples of
  `(input[in], target[out])` (module selected by `config.module_name`).
- Hook mode: supply `forward`, `loss_grad`, and `backward` together; hooks
  operate on `AdapterTrainBatchView` (epoch/step/microbatch counters, sample
  range, batch shapes, flat input/target pointers). `optimizer_step` replaces
  the local optimizer; gradients handed to it are already microbatch-averaged
  (when enabled) and clipped, and are zeroed after the hook returns.
- Local optimizer: SGD (momentum), Adam, AdamW; decoupled weight decay;
  value and global-norm clipping; bias correction tied to local update count.
- Stops cleanly on `max_steps` or `time_budget_seconds`; `AdapterTrainStats`
  reports steps/microbatches/examples/epochs, weighted mean and last losses,
  elapsed seconds, examples/second, and stop flags. Every trained adapter's
  `metadata.trained_steps` is incremented by its completed steps.
- Adapters in `AdapterStack` are mutated in place; gradients are reset at
  start and after each update. `export_parameters`/`import_parameters` bridge
  to the existing `qwan::train::Optimizer`/checkpoint path when needed.

## Memory and budget accounting

- `Adapter::memory_usage` reports parameter bytes (A+B f32), gradient bytes
  (grad_A+grad_B f32), metadata string bytes, serialized descriptor estimate
  (128 + 64 per target), and optional scratch bytes.
- `AdapterRegistry::memory_usage(extra_scratch)` aggregates all adapters;
  `AdapterBudget` limits total bytes, parameter bytes, adapter count, target
  count, and rank (0 = unlimited). Enforced by `check_adapter_budget` and
  `AdapterRegistry::within_budget`.
- `fused_linear_scratch_bytes` estimates transient forward/backward buffers
  (pre-activation/base output, per-entry delta, sequential replay inputs,
  residual grad buffers), returning 0 on overflow.

## Infrastructure vs research hypothesis

**Infrastructure delivered and self-contained:** low-rank parameter storage,
deterministic init, fused forward/backward, weighted additive/stacked and
sequential composition, quant-aware merge/unmerge, section/artifact codecs
with integrity checks, registry lifecycle/selection, training loop with
microbatching/accumulation/local+hook optimizers and time budget, memory/budget
accounting, adapter-aware inference wrapper. All are deterministic and
dependency-light.

**Research hypotheses (not empirically evaluated here, per no-build/run
rule):**
1. Short low-rank adaptation runs (seconds on small data) achieve useful task
   gains relative to the frozen quantized base.
2. Additive/sequential stacking of independently trained adapters composes
   without destructive interference at the tested weights; merge then unmerge
   round-trips preserve base quality within quantization noise.
3. Quant-aware requantization after merge retains acceptable accuracy versus
   keeping adapters unmerged.
These need future measured experiments; this module provides the hooks,
kernel paths, and statistics to run them.

## Integration notes

- `src/train/adapters/` is auto-discovered by the existing Makefile
  (`src/train/*/*.cpp`) and CMake `GLOB_RECURSE` over `src/train`; no root
  build file was modified. The module includes existing
  `src/train/types.hpp`, `src/train/checksum.hpp`, and runtime dense headers
  (`../../runtime/dense/linear.hpp`, `quant_dense.hpp`); activation math uses
  `qwan::dense::activation_forward/backward` from the existing dense module,
  while quantized dequant/requant/merge math is local to this module.
- For qbin v3 writers: call `encode_adapter_sections(adapters, set, &err)` and
  emit section 136 (count 1), 137 (count `adapter_count`), 138 (count 0, BLOB)
  with kind 13, payload_version 1, plus `feature_bits` bit 12. Reading does
  not require StringPool section 2 because adapter strings live in the 138
  blob; if the spec later binds metadata strings to section 2, the offsets in
  `AdapterDesc`/`TargetDesc` are the mapping points.
- For runtime inference: construct `AdapterStack` from
  `AdapterRegistry::select`/`select_names`/`select_all`, wrap each target
  projection in `AdapterAwareLinear`, and call forward with optional
  `FusedLinearContext`. `LinearBaseView` accepts either f32 weights or the
  runtime `dense::QuantMatrix`; adapter deltas fuse into the same pass and
  keep the base untouched for unmerge.
- For training UI/commands: build examples, call `AdapterTrainer::set_data`
  then `train(&stats, &err)`; display `stats.elapsed_seconds`,
  `examples_per_second`, losses and stop flags; save through
  `AdapterRegistry::save_file` after setting metadata (name/base_model/dataset/
  created_unix) as desired. `AdapterTrainHooks::on_step`/`on_epoch` can feed
  progress dashboards.
- Registry selection returns non-owning pointers; an `AdapterStack` stays valid
  until the registry entry is removed/cleared (map nodes are stable across
  inserts). `remove`/`clear` invalidate pointers to those adapters.

## Open items / limitations

- qbin v3 spec needs the concrete 136/137/138 record tables above either
  merged into `docs/spec/qbin-v3.md` (owned by spec author) or referenced from
  it; until then this module is the format source of truth.
- 32-bit offsets in descriptors limit one AdapterData section to < 4 GiB.
- Quantized merge is symmetric (zero point 0) and re-derives scales; it does
  not preserve original scales or support asymmetric zero points.
- Sequential composition requires square projections and has no quantized or
  f32 unmerge; use additive/stacked for unmerge round-trips.
- `dropout` is stored/validated metadata only; fused inference/training kernels
  do not apply dropout (trainers/hooks may regularize externally).
- No empirical tests/benchmarks were executed in this swarm run; numeric and
  schema behavior should be validated by the integrator/CI once allowed.
