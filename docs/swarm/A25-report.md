# A25 — Run 3 qbin v3 adapters, fast weights, trace, checkpoints and integrity

## Scope and rules

Run 3 A25 adds C++17, standard-library-only codecs and helpers under
`src/qbin/adapters/` and `src/qbin/checkpoints/`, following the normative
`docs/spec/qbin-v3.md` (expanded v3 layout). No code outside those trees and
this report was changed. No compile/build, test, lint, or git command was run;
verification is static review only.

## Files delivered

### Shared wire/dtype layer

- `src/qbin/adapters/wire.hpp`
  - Section IDs and kinds, little-endian load/store including `f64`, checked
    arithmetic (`checked_add`, `checked_mul`, `align_up`), `ByteView`,
    `ByteWriter`, `ByteReader`, reserved-zero helpers.
  - Dtype code helpers and packed byte sizing (section 11.3).
  - CRC32C (Castagnoli `0x82F63B78`) and CRC32 (IEEE `0xEDB88320`), reflected,
    init/final XOR `0xFFFFFFFF`.
  - `EncodedSection`, `RawSection`, section conversion/find helpers.
- `src/qbin/adapters/payload.hpp`, `payload.cpp`
  - f16/bf16 conversion, `finite_f32/f32`.
  - Shape/quant layout calculation and scale/zero-point validation per sections
    11.3–11.4, integer dtype ranges, packed dtype sizing.
- `src/qbin/adapters/integrity.hpp`, `integrity.cpp`
  - Section 21 manifest (`QIMH` 48-byte header + 96-byte sorted entries),
    SHA-256, full-section/subrange conflict rejection, offset/size/alignment/CRC
    validation.
  - Section 21 signatures (`QSIG` 64-byte header, keys, signatures, blobs),
    key/signature encoding validation (ed25519, P-256, RSA SPKI DER >= 2048-bit,
    custom), binding digest, signature target messages, trust policy and real
    verifier dispatch. Verification never returns `kVerified` unless a concrete
    verifier accepted the signature against trusted keys; no crypto is
    fabricated.

### Adapters (sections 136–138)

- `src/qbin/adapters/adapter_format.hpp`, `adapter_format.cpp`
  - `AdapterConfigRec` (64 B, magic `QADC`), `AdapterDesc` (128 B, dense
    `adapter_id`, kind 13), embedded `AdapterTargetRec` (96 B) tables in section
    138 sorted by `tensor_id`.
  - Builder packs aligned A/B/scales/zp regions with CRC validation; decoder
    validates bounds, overlaps, zero padding, CRCs, quant metadata/payloads,
    target geometry when a tensor resolver is supplied.
  - Active custom adapters are rejected with `unsupported_feature`.

### Fast weights (sections 144–146)

- `src/qbin/adapters/fast_weight_format.hpp`, `fast_weight_format.cpp`
  - `FastWeightConfigRec` (64 B, magic `QFWC`), `FastWeightRec` (160 B), section
    146 optional only when `entry_count == 0`.
  - Sorted unique `(tensor_id, step_id)` validation, region alignment,
    non-overlap, zero-padding, CRCs, per-expert metadata, optional tensor/MoE
    resolver validation.
  - Runtime A10 enums are intentionally not wire fields; bridge mapping is
    documented in the header/report.

### Trace (sections 104–106)

- `src/qbin/adapters/trace_format.hpp`, `trace_format.cpp`
  - `TraceConfigRec` (`QTRC` 64 B), `TraceEventRec` 64 B, 64-byte aligned
    non-overlapping event slices with per-slice CRC.
  - `TraceRecorder`, `TraceSink`, `CallbackTraceSink`, and generic
    `record_cache_event` hook bridge usable by A21/A16.
  - Validates sequence/timestamp ordering, slice bounds/CRC, tensor capture mode
    and optional tensor existence.

### Instant-training checkpoints (sections 120–127)

- `src/qbin/checkpoints/checkpoint_format.hpp`, `checkpoint_format.cpp`
  - Record codecs/validators:
    - `TrainStateRec` 128 B magic `QTRN` (section 120);
    - `CheckpointTensorRec` 64 B (section 121);
    - `OptimizerStateRec` 112 B (section 123);
    - `DeltaRec` 64 B (section 124);
    - `RollbackRec` 64 B (section 126);
    - `TrainHistoryRec` 32 B (section 127).
  - `build_checkpoint_sections`: packs sections 122/125 regions at 64-byte
    alignment, fills state counts/sizes/CRCs/flags/RNG offset, sorts directories
    into canonical order, validates cross-references.
  - `decode_checkpoint_sections`: validates presence flags against section
    presence, record counts/sizes, directory CRC, ordering/uniqueness, region
    bounds/alignment/overlap/zero padding/CRC, quant layout when resolver is
    supplied, delta chains per tensor, rollback DAG/parent/slice/rollbackable
    deltas/checkpoint refs, history ordering/tokens, optional `model_hash`.
  - Presence rules: bit0 ↔ 123, bit1 ↔ 121+122, bit2 ↔ 124+125, bit3 ↔ 126;
    `rng_state_offset` occupies the tail of section 122 with at least 16 bytes.
  - Quantized checkpoint payload supports scales plus optional appended affine
    zero points in the single scales region, validated against section 11.4.
  - Optimizer payload offsets are forbidden to be zero when present (0 is the
    absence sentinel); builder preserves this by offsetting the first optimizer
    region.
- `src/qbin/checkpoints/instant_train.hpp`, `instant_train.cpp`
  - Dense tensor element read/write for all v3 dtypes including packed
    2/3/4-bit types and f8 e4m3/e5m2; validates storage sizes and packed unused
    tail bits.
  - `apply_delta_in_place` / `apply_delta_inverse_in_place` for `replace`,
    `value_replace`, `add`, `scale`, `lora_patch` (explicit `LoraPatchInfo`,
    A row-major `rank × in_dim` then B row-major `out_dim × rank`),
    `optimizer_reset`, sparse dense-payload handling and explicit rejection of
    sparse-template-only changes without a sparse table.
  - `create_delta_from_difference` for dense replace/add/scale deltas.
  - Rollback snapshot/capture/restore and `apply_rollback_segment` with
    checkpoint restore path or reverse inverse-delta path and explicit providers
    for original target bytes/original optimizer buffers/lora metadata.
  - `update_train_state_progress` and `append_train_history` enforce monotonic
    progress and history constraints.

## Infrastructure vs hypothesis

Infrastructure (implemented and statically specified):

- Byte-exact record serialization/parsing and validation for sections 104–106,
  120–127, 136–138, and manifest/signature headers per `qbin-v3.md`.
- Checked arithmetic, alignment, CRC32C/CRC32, SHA-256, canonical ordering,
  presence-flag consistency and cross-section reference validation.
- Explicit signing/verification interfaces with no fabricated cryptographic
  acceptance.
- In-memory dense delta math, rollback snapshots and state progress helpers.

Hypothesis / caller-dependent (not claimed as end-to-end verified):

- Container writer/reader integration (absolute section offsets, directory CRC,
  payload versions) is outside A25; `RawSection` does not carry
  `payload_version`, so codecs delegate payload-version checks to the container
  layer.
- Optional tensor/sparse/MoE resolvers are contracts supplied by callers; when
  omitted, shape-dependent checks are skipped as documented.
- `lora_patch` rank/dimensions are not encoded in `DeltaRec`; callers must
  supply `LoraPatchInfo`.
- Rollback `state_crc32c` is structurally checked but historical TrainState
  bytes are not available in a bundle; only explicit snapshots restore state.
- Real signature verification depends on host-provided verifier
  implementations/trust anchors; A25 supplies interfaces and dispatch, not a
  compiled cryptographic backend.

## Integration notes

- **A11 adapters**: A11's `src/train/adapters/adapter_format.*` uses an earlier
  divergent custom v3 layout with extra fields/ordering. It was not modified;
  use the normative `src/qbin/adapters/adapter_format.*` for v3 files and adapt
  or bridge A11 runtime records at the boundary.
- **A12/A10 fast weights**: bridge runtime optimizer/MoE enums to the wire
  fields in `fast_weight_format.hpp`; do not serialize A10 internal enums.
- **A16 teacher cache/trace**: `src/train/distill/teacher_cache.*` has an older
  divergent trace layout. Use `src/qbin/adapters/trace_format.*` and the
  `record_cache_event` bridge instead of emitting legacy trace bytes.
- **A21 runtime trace/KV**: A21 can supply a `CallbackTraceSink` or implement
  `TraceSink`; events capture tensor IDs only under capture modes/flag rules.
- **A28 integration**: wire `build_checkpoint_sections` /
  `decode_checkpoint_sections` into container assembly and use
  `instant_train` helpers for delta apply/rollback. Keep section counts, blob
  flags and presence bits in sync with `TrainStateRec`.

## Verification limitations

Per task constraints, no compiler, test runner, linter, or git command was
executed. All code is written for C++17 standard library only and reviewed
statically; syntax/API/behavioral defects may still exist until a normal build
and test pass is performed by the integration owner.
