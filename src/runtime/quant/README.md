# QWAN Runtime Quantization Engine (`qwan::quant`)

Design overview for the Run 3 A02 quantization engine. This directory is
self-contained C++17 using the standard library and `<thread>` only. No unit
tests, build, or execution are performed here; the integration contract is in
`docs/swarm/A02-report.md`.

## Module map

| files | responsibility |
|---|---|
| `quant_types.hpp` | `Status`/`StatusCode`, enums (`CodecId`, `ScaleFormat`, `ZeroPointFormat`, `Granularity`, `WeightLayout`, `ActivationKind`), `CodecSpec`, profiles, tensor containers, checked arithmetic, half-even rounding, packed-bit helpers, f16/bf16/E8M0 conversions, scalar activations. |
| `codec.hpp/.cpp` | Spec validation, trait/layout computation, scale and zero-point array codecs, parameter validation, min-max parameter estimation, tensor quantize/dequantize, activation int8 quantize/dequantize, scalar code access for packed layouts. |
| `packing.hpp/.cpp` | `PackedWeight` for `Sequential`, `Interleaved` (4x8) and `Tiled` (8x8) layouts, packing, unpacking, layout conversion, padding-slot accounting. |
| `calibration.hpp/.cpp` | Streaming `CalibrationObserver` plus one-shot/group helpers for `MinMax`, `Percentile` and deterministic reservoir-based `MSE`. |
| `plan.hpp/.cpp` | Layer-role glob rules, sensitive patterns, minimum bit-width floors, per-layer `PlanTarget` resolution and model byte/baseline summaries. |
| `matmul.hpp/.cpp` | Quantize-aware f32 matmul/GEMV/linear, int8-activation matmul/linear, fused dequant + scale/zero-point + bias + activation, sequential transpose fast paths per bit width and generic packed fallback. |
| `bandwidth.hpp/.cpp` | Exact per-codec byte/bits accounting with savings versus f32/f16 and analytical model bandwidth worksheet (weights, LM head, KV, activation/extra bytes, ideal token-rate ceilings). |
| `quant.hpp` | Umbrella header and `engine_version()` (`"a02-quant-1.0"`). |

All public symbols are in `qwan::quant`. Errors are returned as `Status` with
a `StatusCode` and diagnostic string; no exceptions or global state are used.

## Codec semantics

Codecs: `Int2`, `Int3`, `Int4`, `Int8` and `BlockFp` (`mantissa_bits` 2..6).
Values are signed two's-complement low-bit codes packed LSB-first:

```text
q = clamp(round_half_even(x / scale) + zp, qmin, qmax)
x = (q - zp) * scale
```

- Symmetric schemes require `zp = 0`, store no zero-point array, and use
  `qmin = -qmax`, `qmax = 2^(bits-1) - 1` (e.g. int4 `[-7, 7]`, int8
  `[-127, 127]`).
- Asymmetric schemes use the full signed range `[-2^(bits-1), 2^(bits-1)-1]`
  and require an explicit zero-point format (`I8`, `I16`, `I32`) and one zero
  point per group, constrained to both the codec range and storage range.
- `BlockFp` is symmetric-only; its stored code has `mantissa_bits` bits and
  uses a per-group shared scale. `ScaleFormat::E8M0` is valid only for
  `BlockFp`, decodes `2^(e - 127)` for `e in [0, 254]`, and encodes the
  smallest representable exponent whose scale is `>=` the requested positive
  scale (values above `2^127` are rejected).
- Scale formats: `F32`, `F16`, `BF16`, `E8M0`. Scales are always positive
  finite; encoding rounds through the selected format and quantization uses
  the exact stored (decoded) scale. F16/BF16 underflow clamps to the minimum
  subnormal rather than zero. Zero point format `None` is only legal when
  symmetric. Granularity is `PerTensor`, `PerChannel` (one group per row), or
  `PerGroup` with `group_size` a power of two in `[16, 4096]`.
- Non-finite source values are treated as `0.0f` during parameter scans and
  quantization, matching the qbin convention. Empty/all-zero groups get
  `scale = 1` and `zp = 0`.
- `compute_quant_params` performs min-max estimation (symmetric max-abs or
  asymmetric zero-inclusive range). `quantize_tensor_with_params` accepts
  calibrated parameters, validates them, encodes scale/zp arrays and writes
  codes using the decoded stored parameters. `max_abs_error` is available
  for diagnostics.

## Canonical layout and packed weights

Canonical `QuantizedTensor` payload is row-major per logical row, bit-packed
LSB-first, with each row starting at a 4-byte aligned `row_payload_stride`.
Scales and zero points are separate byte arrays one entry per group in
row-major group order.

`PackedWeight` reuses the same codes in kernel layouts:

- `Sequential`: canonical bitstream (byte-identical copy).
- `Interleaved`: padded 4-row x 8-column blocks, column-major inside a block:
  slot index `((row/4)*ceil(cols/8) + col/8)*32 + (col%8)*4 + row%4`.
- `Tiled`: padded 8-row x 8-column tiles, row-major inside a tile:
  slot index `((row/8)*ceil(cols/8) + col/8)*64 + (row%8)*8 + col%8`.

Padding slots are zero-filled and excluded from logical addressing. Packed
layouts pad the bitstream to whole block edges (then 4 bytes), while scales
and zero points stay in canonical group order. `pack_weight`,
`unpack_weight`, `convert_weight_layout`, `validate_packed_weight` and
`make_ref(const PackedWeight&)` convert or view these representations.

## Calibration

- **MinMax**: exact per-group min/max over every observed element.
- **Percentile**: clip symmetric `|x|` or asymmetric tails at a percentile in
  `(0.5, 1.0]` (sorted order-statistic selection).
- **MSE**: deterministic bounded per-group reservoir (first `cap` samples plus
  deterministic replacement), then grid search over clipping bounds; uses
  half-even quantization and exact MSE evaluation.

`CalibrationObserver` is streaming: `reset(spec, rows, cols, config)`,
`observe(data, rows, cols)` for repeated same-shape samples, and `finalize`
returning `QuantizationParams`. Observation only updates statistics; payloads
are produced later by `quantize_tensor_with_params`.

## Mixed-precision plans

`MixedPrecisionPlan` resolves a tensor name and `LayerRole` to either a
floating target (`F32`, `F16`, `BF16`) or a quantized `CodecSpec`. Precedence:

1. Explicit `MixedPrecisionRule`s matching name glob (`*`, `?`) and optional
   role; higher `priority` wins, later rules win ties.
2. `sensitive_layer_patterns` -> `F16`.
3. Role defaults: `Embedding`/`LmHead` -> `F16` (config flags), `Norm` -> `F32`
   (config flag), all other roles -> `default_spec`.
4. `min_layer_bits` entries (`<pattern>:<bits>`, bits in {2,3,4,8,16,32})
   raise a target only if its nominal width is below the floor; a quantized
   floor maps to the matching integer codec preserving layout/granularity
   (converting E8M0 to F16 and ensuring asymmetric zero-point storage), and
   floors 16/32 map to F16/F32. The largest matching floor wins.

`plan_tensor` computes exact payload, scale, zero-point, total bytes and
padding slots for one descriptor; `estimate_model` sums tensors and reports
effective bits/param plus savings against f32/f16 baselines. Plan validation
is atomic: a failed `set_config`/`add_rule` leaves the previous config intact.

## Quantize-aware matmul

- `quant_matmul_f32`: `C[M,N] = activation(A[M,K] @ op(B) + bias[N])`, with
  `B` quantized and `A`/`C` f32 row-major. Supports `transpose_b=true`
  (`B[N,K]`) and `transpose_b=false` (`B[K,N]`). Weights are decoded via
  `QuantizedMatrixRef` from canonical or any packed layout.
- Sequential `transpose_b=true` uses templated per-bit-width fast paths
  (2,3,4,5,6,8) that fuse scale, zero-point, dot product, bias and activation.
  All other layouts/shapes use the generic packed-layout path. `BlockFp`
  mantissa widths 2..6 are covered by the templates; bit widths outside the
  template list (no valid codec other than future extensions) fall back.
- `quant_matmul_int8_activation_f32` takes a per-row symmetric int8
  `QuantizedActivation`; groups compute int64 `sum(qa*qb)` and `sum(qa)`,
  apply `(sum_qa_qb - zp*sum_qa) * weight_scale` per group, then multiply by
  the activation row scale and add bias/activation. Generic paths handle
  packed layouts and non-transposed B.
- Work is parallelised over `m*n` output tasks using `std::thread`, capped by
  task count and configurable `num_threads` (`<= 0` uses hardware
  concurrency). All shapes, null buffers and numeric outputs are checked.
- `quant_gemv_f32`, `quant_linear_f32` and
  `quant_linear_int8_activation_f32` are convenience wrappers.

## Bandwidth accounting

`account_codec` reports exact payload/scales/zero-points/total bytes, padding
slots, raw/effective/metadata bits per parameter and savings vs f32/f16 for a
shape and layout. `model_bandwidth_report` uses the dense SwiGLU/GQA layer
formula from `docs/spec/perf-budget.md`: QO (`2*H*(heads*D)`), KV
(`2*H*(kv_heads*D)`), MLP (`3*H*ffn`), two norms (`2*H`), LM head
(`vocab*H`), KV traffic (`2*L*kv_heads*D*C*kv_bits`), optional
activation/extra bytes and f32/f16 baselines. `ideal_token_rate` is an
analytical ceiling `bandwidth_gbps*1e9 / bytes_per_token`; reported ideal
token rates are not measured throughput claims.

## Usage sketch

```cpp
#include "quant.hpp"

using namespace qwan::quant;

CodecSpec spec = int4_per_group_sym(64);   // int4, g=64, F16 scale
QuantizationParams params;
CalibrationObserver obs;
obs.reset(spec, rows, cols, CalibrationConfig{CalibrationMethod::Percentile});
obs.observe(samples_a, rows, cols);
obs.observe(samples_b, rows, cols);
obs.finalize(params);

QuantizedTensor q;
quantize_tensor_with_params(weights, rows, cols, spec, params, q);

PackedWeight packed;
pack_weight(q, WeightLayout::Tiled, packed);

QuantizedMatrixRef ref = make_ref(packed);
quant_gemv_f32(x, cols, ref, rows, bias, out, ActivationKind::SiLU);
```

## Verification status

Authored by inspection only under swarm rules: no compile, build, run, test,
lint, check, or git commands were executed. There are no TODO/stub bodies and
no dependencies outside the C++17 standard library.
