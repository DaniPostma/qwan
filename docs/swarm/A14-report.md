# A14 Report — Runtime Weight Loader, Memory Planner, Scheduler, Executor, Checkpoint

Owner: A14. Paths written: `src/runtime/loader/**` and this report only.
No compile/build/run/test/check/lint/git commands were run. C++17, standard
library + POSIX (`mmap`, `open`, `fsync`, `rename`). No third-party deps.

## Files and status

| File | Role | Status |
|---|---|---|
| `types.hpp` | Shared value types (`ByteSpan`, `DType`, `QuantParams`, f16/bf16 conversion, dtype sizing) | complete |
| `loader.hpp/.cpp` | qbin-v2 `MappedFile`, `Loader`, `RuntimeModel`, header/directory/footer/section validation, Meta/Strings/Tensor/Graph/Tokenizer/Index parsing | complete |
| `format_internal.hpp` | Container constants, LE readers/writers, CRC32C/CRC32 IEEE, fallback record layout constants | complete |
| `memory_planner.hpp/.cpp` | Interval-based activation `MemoryPlanner` and bump/free-list `Arena` | complete |
| `scheduler.hpp/.cpp` | `KernelRegistry`, topological `Scheduler::build/execute`, `ExecutionReport` | complete |
| `executor.hpp/.cpp` | `BuiltinKernels`, `GraphExecutor` bindings/lifecycle/run | complete (fixed `bind_output_owned` allocation order) |
| `executor_internal.hpp` | Kernel/infer internals and attr/broadcast helpers | complete |
| `executor_infer.cpp`, `executor_kernels.cpp`, `executor_kernels_ops.cpp` | Shape/dtype inference and built-in kernel implementations | complete |
| `checkpoint.hpp` + **new `checkpoint.cpp`** | Checkpoint save/load/validate and tensor constructors | declarations were previously unimplemented; now implemented |

## Loader API (`loader.hpp`)

- `Loader::load(path, LoadOptions, shared_ptr<RuntimeModel>& out, LoadError&)`
  and in-place overload; model/path/options replaced only on success.
- `reload`, `validate_only`, `model()`, `model_shared()`, `path()`, `options()`,
  `probe_version` / `probe_qbin_version`.
- `LoadOptions`: checksum/tensor-CRC/file-CRC/zero-gap toggles, version minor
  forward option, graph validation, require-tensors/graph/tokenizer flags,
  unknown section policy.
- `RuntimeModel`: owns `shared_ptr<MappedFile>`; exposes zero-copy spans for
  strings, tensors (data/scales/zero points), graph, tokenizer, index handles,
  plus lookup helpers (`find_section`, `section_span`, `find_tensor`,
  `find_meta`, `string_span`, `string_copy`).
- Validation covers magic/header/footer/end magic, CRC32C header/directory/
  footer/file, section alignment/order/non-overlap/CRCs, zero gaps, sparse
  section parsing, duplicate tensor ids/names, shapes/numel/storage sizes,
  tensor data CRC, graph edges/attrs/node ids, tokenizer/index structural
  checks.

Note: `loader.cpp` currently parses a **fallback layout** for semantic
sections (documented below), not the exact record layout in the full
`docs/spec/qbin-v2.md`: e.g. 32-byte `QSTR` header, `"QTNS"` 32-byte
TensorDirectory header with 128-byte descriptor fields at different offsets,
and positional-offset Meta records. Checkpoint output matches the loader's
parser so save→load round-trips.

## Op dispatch (`scheduler.hpp`, `executor*`)

- `KernelRegistry`: thread-safe `register_kernel`, `unregister_kernel`,
  `add_alias`, `has`, `lookup` (returns functor copy under shared lock),
  `names` (sorted), `size`, `clear`.
- `Scheduler::validate_topological`, `build(graph, ScheduleOptions, ...)`,
  `build(graph, KernelRegistry, ...)` and `execute(...)`.
  - Dependencies derive from explicit `GraphEdge`s plus producer→consumer
    inference via tensor ids; duplicate producers, self-dependencies, unknown
    nodes and cycles are rejected.
  - Deterministic Kahn order (smallest node index ready), deterministic levels,
    optional wave splitting, per-node estimated work from `work`/`flops`/`cost`
    attrs or `default_node_work`, optional greedy load-balance thread
    assignment.
  - `execute` validates the schedule, resolves bindings via `BindingResolver`,
    dispatches registered kernels, runs waves sequentially or on worker
    threads, fills `ExecutionReport` (`nodes_executed/failed/skipped`, waves,
    failed node, deterministic executed node IDs) and honors `stop_on_error`.
- Built-in kernels registered by `BuiltinKernels::register_all` (all names in
  `builtin_op_names()`): embedding, linear/dense/fully_connected,
  matmul/bmm/batch_matmul, attention variants, layernorm/layer_norm,
  rmsnorm/rms_norm, softmax/log_softmax, unary activations/math (relu, gelu,
  silu/swish, sigmoid, tanh, exp, log, sqrt, abs, leaky_relu, elu, softplus,
  clip, activation, identity/noop/dropout, neg, square), binary/scalar ops,
  bias/residual add, transpose, reshape/flatten, concat, slice, gather, cast,
  quantize/dequantize, cross-entropy/nll loss, mse/l1 loss, mean/sum, rope.
  `canonical_op` maps aliases to canonical dispatch implementations and
  `executor_infer.cpp` infers output dtype/shape in topological order (with
  explicit `out_shape`/`out_dtype` override support).

## Memory planning (`memory_planner.hpp/.cpp`)

- `MemoryPlanner::plan(SlotRequest[], MemoryPlan&, error)`:
  - Validates power-of-two alignments; normalizes `last_use >= first_use`.
  - Sorts requests deterministically by `(first_use, id)`, releases intervals
    strictly before each new `first_use`, best-fit allocates from coalesced
    free blocks (when `reuse=true`) or bumps.
  - Produces per-slot offsets/alignment/liveness/reuse metadata, peak live
    bytes, requested/saved bytes, reuse events, activation region size rounded
    to base alignment, workspace region offset/size (`workspace_size` +
    `extra_bytes`), total arena size and optional `fixed_arena_size` check.
  - Deterministic `MemoryPlan::report()` text.
- `Arena`: single allocation in `init` with aligned `operator new`, bump + best-
  fit free-list (pre-reserved vector), `allocate`, `free`, `reset`, bounds-
  checked `ptr`/`ptr_at`, move-only, peak/active accounting. Hot path does not
  allocate heap for the backing store.
- `GraphExecutor::prepare_from_model` infers all node output metadata, plans
  liveness for produced tensors (graph outputs pinned live through end of
  run), allocates the arena once, and maps planned slots onto execution
  tensors each `run`.

## Checkpoint I/O (`checkpoint.hpp/.cpp`)

- `save_checkpoint(path, CheckpointData, CheckpointOptions, LoadError&)`:
  validates data, sorts tensors by name and metadata keys by unsigned bytes,
  builds a deterministic qbin-v2-compatible file (Meta id 1, Strings id 2,
  TensorDirectory id 32, TensorData id 33) using the loader's fallback record
  schemas; pads all regions/offsets to 64 bytes with zeros; emits CRC32C and
  IEEE CRC32 for every section and file/header/directory/footer checksums;
  writes temp sibling + optional `fsync` + atomic `rename`.
  - `step` is stored as Meta key `"step"` (decimal u64); other metadata entries
    are preserved sorted. Quant tensors store scales/zero-points as f32 arrays
    in TensorData at 64-byte-aligned offsets; per-tensor data CRC32C recorded.
  - `created_unix` defaults to 0 for byte-deterministic output.
- `load_checkpoint(path, CheckpointData& out, CheckpointOptions, LoadError&)`:
  maps/parses via `Loader::load` with option toggles, extracts metadata and
  `"step"`, copies tensor payloads into owned vectors, sorts tensors by name,
  validates result via `validate_checkpoint`.
- `validate_checkpoint(data, error)`: non-empty unique tensor names, valid
  dtypes/rank ≤ 8/32-bit dims, exact storage-size match (I4 packed ceil(n/2)),
  valid quant scheme/counts/positive finite scales/integer in-range zero
  points.
- `make_f32_tensor`: validates shape/numel and finite values, writes LE f32
  bytes.
- `make_quantized_tensor`: supports I8/U8/I4, per-tensor/per-channel(axis 0)/
  per-group; computes min-max affine scales and integer zero points when
  arrays are omitted (or validates supplied ones); uses
  `round_half_even` (q = clamp(round(x/scale)+zp)) and packs I4 low nibble =
  even index, high nibble = odd (final high nibble 0).

## Known fallback wire layout (must match `loader.cpp` + `checkpoint.cpp`)

- Strings (id 2): 32-byte header `"QSTR"` (`version=1`, `hsize=32`, `count`,
  `data_off`, `data_size`, `flags`, 2 reserved u32); 16-byte entries
  (`off` absolute section offset, `len`, `crc32c hash`, reserved); sorted unique
  strings including empty string; data region within section.
- Meta (id 1): array of 32-byte records (`key_off, key_len, val_off, val_len,
  type, flags, reserved2 u32`), offsets into Strings section.
- TensorDirectory (id 32): 32-byte header `"QTNS"` (`version=1`, `hsize=32`,
  `tensor_count`, `desc_size=128`, `data_section_id=33`, `flags`, reserved u64)
  followed by 128-byte descriptors (`id, name_off, name_len, dtype, rank,
  qscheme, group_size, flags, data_off/size, numel, scales_off/size,
  zp_off/size, data_crc32c, reserved, dims u32[8]`).
- TensorData (id 33): raw blob with 64-byte-aligned per-tensor data (2 bytes per
  f32/i32, etc.), scales and zero-points; gaps zero-filled.

## Integration notes

### A15 (Training)

- `src/train/checkpoint_bridge.hpp/.cpp` uses its own extension sections
  (IDs 256–259, kind 1) for trainer state/optimizer/schedule/parameters. That
  container is independent of `runtime::save_checkpoint`; do not mix section
  IDs or expect `runtime::load_checkpoint` to parse trainer sections.
- To move trained weights into runtime checkpoints, convert A15 `Parameter`
  records to `CheckpointTensor` (`make_f32_tensor` or
  `make_quantized_tensor`) and call `save_checkpoint`; A15 `CheckpointState`
  metadata/step map maps directly to `CheckpointData::metadata/step`.
- Runtime tensors are stored with loader dtype codes; BF16/U32/I64/U64/F64 are
  runtime-only extension codes and are not accepted by the on-disk qbin dtype
  range policy in the full spec (loader currently accepts up to F64).

### A19 (Studio Compiler Bridge) / A02–A10 pipeline

- Compiler-emitted qbin files are expected to satisfy the same header/
  directory/footer alignment, zero-gap, checksum and section-ID rules checked
  by `probe_qbin_version`/`Loader::load` (manifest section offsets/sizes/CRCs
  mirror these fields).
- Important reconciliation item: the compiler/format modules use the
  `docs/spec/qbin-v2.md` record layouts (`StringPoolHeader` 40 bytes, Meta
  fields `key_str/value_type/value_a`, TensorDesc with `name_str/dtype/layout
  at 0..15`, etc.), whereas `loader.cpp` currently parses the fallback layouts
  above. Models produced by the compiler will fail semantic section parsing
  until one side is aligned; the loader/checkpoint pair are mutually
  consistent today.
- `GraphExecutor` op names/aliases accept the IR op vocabulary; graphs without
  explicit `out_shape`/`out_dtype` attrs rely on `executor_infer.cpp` coverage
  (unknown ops need explicit output metadata attrs).

## Open items

1. Reconcile fallback semantic section layouts with the normative
   `docs/spec/qbin-v2.md` record layouts (Strings 40-byte header, Meta value
   types, TensorDesc offsets/axis, Graph nodes/edges/attrs); update loader and
   checkpoint together when A02/A03 canonical layout is selected.
2. Checkpoint TensorDesc has no field to persist `QuantParams::axis`; runtime
   `per_channel` is normalized to axis 0 and loaded axis defaults to 0.
3. Scheduler parallel `stop_on_error` cannot cancel already-running sibling
   nodes in the same wave; it stops subsequent waves only.
4. `KernelRegistry::add_alias` snapshots the target functor at alias creation;
   replacing the target later does not update existing aliases.
5. No build/test execution was allowed in this pass; compile-level verification
   (especially the new `checkpoint.cpp`) remains for the integration build.
