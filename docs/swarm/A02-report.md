# A02 — Quantization Engine Report — Run 3

Status: implemented by inspection only. Per swarm rules, **no compile, build,
run, test, check, lint, or git command was executed**. All code is C++17 using
the standard library and `<thread>` only; no third-party or external AI
dependencies were used, and there are no TODO/stub bodies. The engine lives
entirely under `src/runtime/quant/` (files owned for A02) and exposes the
`qwan::quant` namespace plus the `quant.hpp` umbrella header. A design overview
is also in `src/runtime/quant/README.md`.

## 1. Shipped files

| file | lines | contents |
|---|---:|---|
| `src/runtime/quant/quant.hpp` | 31 | Umbrella header, module map, `engine_version() == "a02-quant-1.0"`. |
| `src/runtime/quant/quant_types.hpp` | 456 | `StatusCode`/`Status`, codec/layout/activation enums, `CodecSpec`, budget profiles, `QuantizedTensor`/`QuantizationParams`/`QuantizedActivation`, checked arithmetic, half-even rounding, packed-bit read/write, f16/bf16/E8M0 conversions, scalar activation helpers. |
| `src/runtime/quant/codec.hpp/.cpp` | 191 / 1193 | Spec/trait validation, layout sizing, scale/zero-point array codecs, min-max parameter estimation, quantize/dequantize tensor, packed-layout scalar access, int8 activation quantization. |
| `src/runtime/quant/packing.hpp/.cpp` | 55 / 226 | `PackedWeight`; Sequential, Interleaved (4x8) and Tiled (8x8) pack/unpack/convert; validation and padding-slot accounting. |
| `src/runtime/quant/calibration.hpp/.cpp` | 111 / 388 | `CalibrationConfig`/`CalibrationMethod`; MinMax, Percentile and deterministic reservoir MSE calibration; streaming `CalibrationObserver`; one-shot/group calibration APIs. |
| `src/runtime/quant/plan.hpp/.cpp` | 171 / 435 | Mixed-precision rules, glob matching, role defaults, sensitive-layer FP16, minimum bit-width floors, per-tensor byte planning and model summaries. |
| `src/runtime/quant/matmul.hpp/.cpp` | 68 / 557 | Fused quantize-aware f32 matmul/GEMV/linear, int8-activation matmul/linear, per-bit-width sequential transpose fast paths, generic packed/transposed fallback, threaded output-task partition. |
| `src/runtime/quant/bandwidth.hpp/.cpp` | 116 / 435 | Exact per-codec/layout byte accounting, effective/raw/metadata bits/param, savings vs f32/f16, model-level bandwidth worksheet and analytical ideal token rates. |
| `src/runtime/quant/README.md` | — | Unit-test-free design documentation for codecs, layouts, calibration, plans, matmul, bandwidth and usage. |

Total implementation headers/sources: 4,433 lines before this README/report.

## 2. Contracts and behavior

### Codecs and numeric semantics

- Supported codecs: `int2`, `int3`, `int4`, `int8`, and `block_fp` with
  `mantissa_bits` in `[2, 6]`.
- Canonical quantization/dequantization:

  ```text
  q = clamp(round_half_even(x / scale) + zp, qmin, qmax)
  x = (q - zp) * scale
  ```

- Signed two's-complement codes packed LSB-first. Symmetric schemes use `zp =
  0`, store no zero-point array, and restrict codes to `[-(2^(b-1)-1),
  +(2^(b-1)-1)]`. Asymmetric schemes use the full signed range `[-2^(b-1),
  2^(b-1)-1]` and store integer zero points. `BlockFp` is symmetric-only and
  uses its `mantissa_bits` as the signed code width plus a shared scale.
- Scale formats: `F32`, `F16`, `BF16`, `E8M0`. `E8M0` is only valid for
  `BlockFp`; decoding is `2^(e-127)` for `e in [0, 254]`, encoding is
  smallest representable power of two `>=` the positive scale, and values
  above `2^127` are rejected. F16/BF16 scales that underflow clamp to the
  minimum subnormal; overflow/non-finite scales fail. Quantization uses the
  decoded stored scale.
- Zero-point formats: `None`, `I8`, `I16`, `I32`; asymmetric specs require a
  non-`None` storage format. Zero points are validated against both the
  storage width and the codec's `[qmin, qmax]` range on encode, validate and
  decode.
- Granularity: `PerTensor`, `PerChannel` (one group per row), `PerGroup` with
  power-of-two `group_size` in `[16, 4096]`.
- Non-finite inputs are treated as `0.0f` during parameter estimation and
  quantization. Empty or all-zero groups get `scale = 1`, `zp = 0`.
- Canonical payload: row-major rows, each row starting at a 4-byte aligned
  `row_payload_stride`; scales/zero points are contiguous arrays in row-major
  group order.
- Packed weights:
  - `Sequential`: canonical bitstream (byte copy; preserves row padding).
  - `Interleaved`: 4-row x 8-column blocks, column-major inside each block;
    slot `((r/4)*ceil(cols/8) + c/8)*32 + (c%8)*4 + r%4`.
  - `Tiled`: 8-row x 8-column tiles, row-major inside each tile; slot
    `((r/8)*ceil(cols/8) + c/8)*64 + (r%8)*8 + c%8`.
  - Block padding slots are zero-filled and excluded from logical access;
    payload sizes are rounded to block/4-byte boundaries. Scales/zero points
    remain in canonical group order.

### Calibration

- `CalibrationMethod::MinMax` scans exact per-group min/max.
- `Percentile` clips symmetric `|x|` or asymmetric tails with deterministic
  order statistics at `percentile in (0.5, 1.0]`.
- `MSE` uses a bounded deterministic per-group reservoir (cap default 1024,
  first-fill then keyed replacement) and a deterministic grid search over
  clipping bounds minimizing quantization MSE under the codec's half-even
  formula.
- `CalibrationObserver` is streaming and shape-stable: `reset(spec, rows,
  cols, config)`, repeated `observe(data, rows, cols)` samples, and
  `finalize(QuantizationParams&)` without mutating payloads. `calibrate_tensor`
  is the one-shot helper; `calibrate_group` accepts explicit statistics or a
  sample array. Validation covers percentile, candidate count and reservoir
  cap bounds.

### Mixed-precision planning

Resolution precedence for `(name, role)`:

1. Explicit matching `MixedPrecisionRule`s (glob `*`/`?`, optional role);
   higher `priority` wins, later rules win equal-priority ties.
2. Matching `sensitive_layer_patterns` → `F16`.
3. Role defaults: `Embedding`/`LmHead` → `F16` when enabled; `Norm` → `F32`
   when `skip_norm_layers`; all others → `default_spec` (default int4 g=64
   symmetric F16).
4. `min_layer_bits` entries `<pattern>:<bits>` with bits in
   `{2,3,4,8,16,32}` raise a target only when its nominal width is below the
   floor; the largest matching floor wins. Quantized floors switch the codec
   width while preserving granularity/group size (E8M0 converts to F16 for
   non-block codecs and asymmetric specs ensure zero-point storage); 16 maps
   to F16 and 32 to F32.

`plan_tensor` computes exact payload/scale/zero-point bytes, total bytes and
padding slots (with overflow checks); `estimate_model` sums tensor bytes and
parameters, computes effective bits/param and savings vs f32/f16 baselines.
`set_config`/`add_rule` validate atomically and leave the previous config
unchanged on error.

### Matmul

- `quant_matmul_f32(a, m, k, b_ref, n, bias, c, opts)` computes
  `C[M,N] = activation(A[M,K] @ op(B) + bias[N])`, supporting
  `transpose_b=true` (`B[N,K]`) and `false` (`B[K,N]`), canonical or packed B,
  and activations `None`/`ReLU`/`GELU`/`SiLU`.
- Sequential `transpose_b=true` uses per-bit-width templated fast paths for
  bits `2,3,4,5,6,8`, fusing dequant, scale/zero-point application, dot
  accumulation, optional bias and activation. Other packed layouts and
  non-transposed B use the generic packed-layout path.
- `quant_matmul_int8_activation_f32` accepts symmetric per-row int8
  activations (`scale = row_maxabs/127`, scale 1 for all-zero rows). Each
  weight group computes int64 `sum(qa*qb)` and `sum(qa)`, applies
  `(sum_qa_qb - zp*sum_qa) * weight_scale`, then multiplies by the activation
  row scale before bias/activation; packed and non-transposed layouts fall
  back to the generic double-accumulation path.
- Work is split over `m*n` output tasks; `num_threads <= 0` uses hardware
  concurrency, capped by task count. Inputs/shapes/null pointers are validated
  before dereferencing; overflow checks guard element counts.
- Convenience wrappers: `quant_gemv_f32`, `quant_linear_f32`,
  `quant_linear_int8_activation_f32`.

### Bandwidth accounting

`account_codec` computes exact bytes and bits/param from codec/layout sizing,
including padding slots, savings and compression ratio versus f32/f16.
`model_bandwidth_report` implements the dense SwiGLU/GQA accounting from
`docs/spec/perf-budget.md`: QO (`2*H*(heads*D)`), KV projections
(`2*H*(kv_heads*D)`), MLP (`3*H*ffn`), two norms per layer (`2*H`), LM head
(`vocab*H`), optional quantized/float head and norm precision, KV cache reads
(`2*L*kv_heads*D*C*kv_bits`), and activation/extra-byte allowances. It reports
f32 and f16 baselines and savings. `ideal_token_rate` is
`bandwidth_gbps * 1e9 / bytes_per_token`, an analytical ceiling only.

## 3. Payload bandwidth table

Effective bits/param include scale and zero-point metadata. Group-codec rows
are independent of matrix shape; per-channel rows assume a 512x512 matrix;
per-tensor values assume a large matrix and are shown with `~` (metadata is
negligible). Savings are vs f32 (32 bits) and f16 (16 bits), from the exact
accounting formulas in `codec.cpp`/`bandwidth.cpp`.

| codec / profile | effective bits/param | saved vs f32 | saved vs f16 |
|---|---:|---:|---:|
| int8 per-tensor sym F16 | ~8.00 | 75.00% | 50.00% |
| int8 per-channel sym F16 (512x512) | 8.03125 | 74.90% | 49.80% |
| int8 g=64 sym F16 | 8.25 | 74.22% | 48.44% |
| int4 g=64 sym F16 | 4.25 | 86.72% | 73.44% |
| int4 g=128 sym F16 | 4.125 | 87.11% | 74.22% |
| int4 per-channel sym F16 (512x512) | 4.03125 | 87.40% | 74.80% |
| int4 g=64 asym F16 + I32 zp | 4.75 | 85.16% | 70.31% |
| int4 g=64 asym F16 + I8 zp | 4.375 | 86.33% | 72.66% |
| int3 g=64 sym F16 | 3.25 | 89.84% | 79.69% |
| int2 g=64 sym F16 | 2.25 | 92.97% | 85.94% |
| int2 g=64 asym F16 + I32 zp | 2.75 | 91.41% | 82.81% |
| block-fp m=4 g=16 E8M0 | 4.50 | 85.94% | 71.88% |
| block-fp m=4 g=16 F16 | 5.00 | 84.38% | 68.75% |
| block-fp m=3 g=32 E8M0 | 3.25 | 89.84% | 79.69% |
| block-fp m=4 g=64 E8M0 | 4.125 | 87.11% | 74.22% |
| block-fp m=2 g=64 E8M0 | 2.125 | 93.36% | 86.73% |

## 4. Model B bandwidth worksheet (analytical)

Shape: `L=8`, `H=512`, `ffn=1536`, `heads=8`, `kv_heads=2`, `D=64`,
`vocab=8192`. Weights and LM head use `int4 g=64 sym F16`; norms are f32;
KV cache is f16; declared context `C=2048`; activation/extra bytes = 0.
Values below are byte arithmetic from `model_bandwidth_report`, not measured
traffic.

| item | bytes per token / total |
|---|---:|
| attention weights per layer (Q, K, V, O) | 348,160 |
| MLP weights per layer (gate, up, down) | 1,253,376 |
| norms per layer (f32, 1,024 params) | 4,096 |
| layer weights total | 1,605,632 |
| all 8 layers | 12,845,056 |
| LM head (quantized) | 2,228,224 |
| weights + head per token | 15,073,280 |
| KV cache reads per token at C=2048 | 8,388,608 |
| total bytes per token | 23,461,888 |
| f32 weight baseline | 113,278,976 |
| f32 KV baseline | 16,777,216 |
| f32 total baseline | 130,056,192 |
| f16 total baseline | 65,028,096 |

Derived savings: weights vs f32 ≈ **86.69%**; total traffic vs f32 ≈
**81.96%**; total traffic vs f16 ≈ **63.92%**. Analytical ideal token-rate
ceilings (η=1, ignoring kernel/thermal overhead) are **~1704.9 tok/s at
40 GB/s**, **~1278.7 tok/s at 30 GB/s**, and **~852.4 tok/s at 20 GB/s**.
These are ceilings only and MUST NOT be reported as achieved or measured
throughput.

## 5. Integration notes

### 5.1 qbin v3 (`docs/spec/qbin-v3.md`)

The engine is standalone; the qbin writer/reader integration is still an
integrator task. Mapping guidance:

- **Descriptors (sections 32/33, payload_version 2):**
  - Internal `CodecId::Int2` → dtype `15` (`i2`), `Int3` → `16` (`i3`),
    `Int4` → `4` (`i4`), `Int8` → `3` (`i8`). Do not store the internal enum
    value in the `dtype` field.
  - Choose `quant_scheme`: symmetric PerTensor/PerChannel/PerGroup → `8`/`7`/
    `6`; asymmetric → `1`/`2`/`3` with `zero_format` `1/2/3` for I8/I16/I32
    and `storage_flags` bit2 set. `BlockFp` → scheme `5` (`block_fp`) with
    `codec_flags` bit1 set; stock qbin v3 allows i8/i16 storage for scheme 5,
    so dense m-bit (`m=2..6`) QWAN payloads need either unpacking to signed
    i8/i16 at serialization or an agreed qbin extension carrying the codec id,
    mantissa bits and packed-slot layout. Unknown codec ids/layouts MUST
    surface the stable qbin error `bad_codec`.
  - `scale_format`: internal F32→`0`, F16→`1`, E8M0→`2` (E8M0 only with
    scheme 5). BF16 has no stock qbin v3 `scale_format` code; convert to
    f32/f16 or carry it in the extension metadata. `zero_format` maps
    None→`0`, I8→`1`, I16→`2`, I32→`3`; symmetric schemes require
    `zero_format=0`, `storage_flags` bit2 clear and zero sizes.
  - `quant_axis`/`quant_group_size`: PerGroup uses `quant_axis=rank-1` and
    `group_size` (QWAN range `[16,4096]` is a valid subset of v3's `[2,4096]`);
    PerChannel uses the row axis (for 2D `[rows, cols]`, axis `0`); PerTensor
    uses axis `0` with count 1.
- **Regions, alignment, CRCs:** serialize payload, scales and zero points as
  separate read-only regions in section 33 (or permitted blob section),
  each starting at a **64-byte aligned** offset. Set exact sizes
  (`scale_count * scale_width`, `zero_count * zero_width`, payload bytes),
  populate `data_crc32c`, `scales_crc32c`, `zp_crc32c` with CRC32C over the
  exact bytes (0 when absent), and zero all inter-region padding.
- **Row padding caveat:** QWAN canonical sequential rows are 4-byte aligned.
  qbin v3 `storage_stride != 0` requires a multiple of 64 (and
  `row_stride_padded` bit3). Writers must either repack to dense linear
  (`storage_stride=0`, preferred when on-wire compatible) or pad rows to a
  64-byte multiple and declare it; do not copy the 4-byte QWAN stride into
  `storage_stride`. The first/last padding bytes/unused bits must be zero.
- **Weight layouts (section 154):** section 154 (`TensorLayoutHeader` +
  `LayoutChunkRec`) describes physical chunk ordering/offsets and per-chunk
  CRC32C; it has no 4x8/8x8 block-layout enum field. Use section 154 to
  describe chunked/reordered spans for a chosen layout, and carry
  `WeightLayout` (`Sequential`/`Interleaved`/`Tiled`) plus any block-fp
  mantissa metadata in the agreed runtime/QWAN extension metadata (for
  `Sequential`, dense qbin packing is directly usable; for Interleaved/Tiled,
  either store canonical dense payload and pack in kernels after mmap, or
  declare the packed slot layout in the extension and verify it against the
  descriptor).
- **Bandwidth hints (section 153):** populate `BandwidthHeader` and
  `BandwidthHintRec` (classes `1..31`) using `account_codec` effective
  bytes/param and tensor sizes, and set descriptor `bandwidth_class`
  /`prefetch_priority`/`stream_order`/chunk limits from `model_bandwidth_report`
  expectations. Only set the `measured` flag when values actually come from
  measured hardware; engine ceilings are analytical. Hints must agree with
  descriptors and layout sections.
- **Loader contract:** keep qbin v3 §8.2 zero-copy behavior: loader exposes
  mapped payload/scales/zero-points byte spans and never dequantizes. Kernels
  construct a non-owning `QuantizedMatrixRef` (or decode arrays with
  `decode_scales`/`decode_zero_points`) directly over those spans; packing or
  dequantization happens in the kernel/worker. Validate all offsets,
  products, reserved fields and CRCs per v3 before exposing bytes.
- **v2 compatibility:** v2 compatibility stays limited to existing f32/f16/
  i8/i4 layouts; int2/int3/block-fp and extension metadata are v3-only.
  Unknown/unsupported codec metadata in v3 must fail with `bad_codec`.

### 5.2 Kernels

- Use `quant_linear_f32`/`quant_matmul_f32`/`quant_gemv_f32` for f32
  activations and `quantize_activation_int8` +
  `quant_linear_int8_activation_f32`/`quant_matmul_int8_activation_f32` for
  per-row int8 activations. Both take a `QuantizedMatrixRef` pointing at
  mapped or cached regions; `WeightLayout` selects sequential fast path vs
  generic packed path.
- Reference/fallback ladder is complete for Sequential, Interleaved, Tiled
  and both `transpose_b` values. The sequential transpose fast path is
  templated per bit width (2,3,4,5,6,8) and still scalar C++17 (no hand SIMD
  intrinsics); hand-tuned SIMD kernels should reuse the traits/layout/validation
  and call the same APIs or wrap these helpers.
- All matmul paths fuse dequantization/scale/zero-point, optional bias and
  activation, and parallelise over `m*n` output tasks via `std::thread`.
  Callers should pass an appropriate `num_threads` to avoid oversubscription
  with an external thread pool. CMake already links `Threads::Threads` and the
  Makefile already uses `-pthread`.
- Error handling: propagate `Status`/`StatusCode` (shape, codec, layout,
  buffer, overflow, numerical) into kernel diagnostics; do not silently accept
  malformed scale/zero-point buffers (validated on `validate_ref`/decode).

### 5.3 Compiler

- Build `MixedPrecisionConfig` from compiler policy, collect
  `TensorDescriptor`s (name, role, rows, cols, requested layout), and call
  `MixedPrecisionPlan::plan_tensor` (or `estimate_model`) to obtain exact
  target specs and byte budgets. Map compiler layer names/roles via
  `LayerRole`/`parse_layer_role`.
- For calibrated quantization, feed calibration batches through
  `CalibrationObserver` (shape-stable) with `MinMax`/`Percentile`/`MSE`, then
  call `quantize_tensor_with_params`; for min-max-only use
  `quantize_tensor`. Select packing via `pack_weight` (`Sequential` default,
  `Tiled`/`Interleaved` for kernel layouts) and preserve returned padding
  metadata for size accounting.
- Use `account_codec`/`model_bandwidth_report` for budget reports and
  section 153 hints, and keep analytical ceilings clearly labeled as such.

### 5.4 Build integration (root files not owned by A02)

The current repository build files do **not** glob `src/runtime/quant/*.cpp`:

- `CMakeLists.txt`: add
  `"${CMAKE_CURRENT_SOURCE_DIR}/src/runtime/quant/*.cpp"` to the
  `QWAN_LIB_SOURCES` glob. Also note `QWAN_RUN_SOURCES` recursively globs
  `src/runtime/*.cpp`; once `qwan_run` exists, ensure `/quant/` sources are
  excluded from that target (they belong in the static library) to avoid
  compiling/linking duplicate objects.
- `Makefile`: add `src/runtime/quant/*.cpp` to `LIB_SRCS` (the `RUN_SRCS`
  glob only picks runtime main/cli/bridge sources, so no change is needed
  there unless new entry points are added).
- C++17 is already configured; `std::thread` requires the existing
  `Threads::Threads` / `-pthread` link flags.

## 6. Verification and caveats

- **No build, execution, or tests were run**, so compile/link behavior and
  runtime results are unverified; review was by source inspection only.
  Integration should compile all `src/runtime/quant/*.cpp` in a real build and
  add tests for codec round trips, edge scales/zero points, layout conversion,
  calibration determinism, plan precedence, matmul correctness across paths,
  bandwidth formulas and qbin v3 descriptor mapping.
- `BlockFp` in this engine is a shared-scale signed-mantissa codec per the
  agreed Run 3 contract; it is not an IEEE-style per-element exponent format
  and stock qbin v3's scheme 5 storage dtypes require the serialization
  mapping/extension described in §5.1.
- The matmul fast paths are scalar C++17, not architecture-specific SIMD
  kernels; no throughput claims are made here. Only the analytical bandwidth
  table/Model B worksheet is provided, with ideal ceilings explicitly marked
  as non-measured.
- No unresolved TODOs or stub implementations remain in the owned files.
