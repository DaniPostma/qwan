# A08 Report — Kernel Fusion / SIMD / iGPU Offload (Run 3)

## Scope

Implemented a self-contained C++17 kernel layer under `src/runtime/kernels/`
using only the standard library and conditionally compiled portable SIMD
intrinsics. No compile/build/run/test/lint or git commands were executed, and
no files outside `src/runtime/kernels/` and this report were modified. There
are no TODO stubs.

## Files

| File | Contents |
|---|---|
| `common.hpp` | `Status`, overflow/alignment helpers, activation functions + derivatives, element metadata, 64-byte `AlignedBuffer`. |
| `simd.hpp` / `simd.cpp` | Runtime-dispatched SIMD abstraction: AVX2+FMA-capable path (x86 target attribute, `QWAN_NO_AVX2` opt-out), NEON path (`QWAN_NO_NEON` opt-out), always-available scalar fallback. Dot/AXPY/scale/sum/max-abs, row layer/RMS norm, activation + backward, softmax; `probe_simd`, `active_simd_level`, `force_simd_level` test override. |
| `layout.hpp` / `layout.cpp` | Cache-line-aware tile-blocked matrix (`BlockedMatrix`, 64-byte aligned, zero-padded edge tiles), K-panel weight layout (`KPanelLayout`, pack/unpack f32 and i8), L2-budgeted GEMM tile selection, alignment helpers. |
| `fused_kernels.hpp` / `fused_kernels.cpp` | Fused linear `Y = act/norm(A·Wᵀ + bias + residual)` supporting bias, residual, LayerNorm/RMSNorm (before or after activation), ReLU/GELU/SiLU/Tanh/Sigmoid, row-blocking so each weight row is shared by a row block, plus K-panel variant. Quantized fusion hooks (`QuantWeightDesc` int8/int4/int4-group, row dequantizer, per-row epilogue hook, `quant_fused_matmul`) and traffic estimator. |
| `attention_fused.hpp` / `attention_fused.cpp` | Fused attention forward (online softmax, 64-key score tile, never materializes `[B,H,Tq,Tk]`), GQA/MQA, causal + `q_offset` cache offset + sliding window, additive mask broadcast. Fused backward recomputes softmax in passes and accumulates dQ/dK/dV deterministically without storing probabilities. |
| `offload.hpp` / `offload.cpp` | iGPU offload abstraction: `OffloadBackend` interface, `OffloadCapabilities`, `ShaderDescriptor` + binding/access descriptors + push constants, backend registry/factories, `OffloadContext` buffer lifecycle/upload/download/dispatch, `CpuFallbackBackend` executing registered CPU shader callbacks, `decide_offload` bandwidth/FLOP/transfer model, fused-linear shader builder. |
| `planner.hpp` / `planner.cpp` | Bandwidth-aware kernel planning: candidate comparison of scalar/unfused, SIMD-blocked, fused blocked, fused quantized and offload plans; memory vs compute time, tile selection from cache geometry, fusion bytes-saved accounting, attention tile planning with KV-bit compression accounting. |
| `qbin_fused.hpp` / `qbin_fused.cpp` | qbin v3 section 156 (`FusedKernels`) metadata: exact 48-byte header + 128-byte `FusedKernelDesc` records, explicit little-endian encode/decode, validation (magic/version/size/alignment/enum ranges/unique IDs/hash), descriptor builders for fused linear and attention, FNV-1a descriptor hash, bandwidth-saved aggregation. |
| `kernels.hpp` | Umbrella include. |

## Bandwidth savings (analytical, not measured)

The planner and metadata use the same byte accounting:

- **Fused linear epilogue**: an unfused matmul→norm/activation chain writes the
  `M×N` f32 intermediate and reads it back once (plus a separate activation/norm
  pass). Fusing the epilogue removes `2·M·N·4` bytes (`unfused_epilogue_extra_bytes`).
  For a single-token Model A FFN (`d=768, f=2048`), gate+up+down remove
  `2·(2048+2048+768)·4 = 38,912 B` per token per layer; over 12 layers this is
  ≈0.467 MB/token, roughly 0.75% of the 62.56 MB/token 5-bit weight+head traffic
  (≈0.93% of the 50.05 MB/token raw int4 stream). It also removes full-tensor
  intermediate/workspace allocation pressure.
- **Fused attention**: forward avoids materializing `[B,H,Tq,Tk]` logits and
  probabilities; accounting charges a conservative 16 B/score saved forward
  (32 B/score backward). For Model A decode at `C=2048` (`H=12, Tq=1`):
  `12·1·2048·16 = 393,216 B` per layer, ≈4.72 MB/token over 12 layers
  (≈7.5% of the 62.56 MB/token 5-bit budget). At `C=128` the saving is
  ≈0.295 MB/token. Backward for `B=1,H=8,Tq=128,Tk=512,D=64` avoids
  `8·128·512·32 = 16.78 MB` of score/dS traffic per call relative to stored
  probabilities.
- **Quantized weight stream**: int4 group `g=64` with our metadata convention
  (`8 B` per group = 1 extra bit/param) is 5.0 effective bits/param versus
  32-bit f32. For a `768×768` projection: 2.359 MB f32 → 0.369 MB packed+meta
  (−84.4%). On-the-fly dequantization never materializes the f32 matrix.
- **Offload decision**: `plan_matmul` only selects an iGPU backend when the
  estimated device time (compute/bandwidth + explicit transfer bytes over link
  bandwidth) beats the CPU estimate by >10%, and the working set fits device
  buffers.

## Key API contracts

- **SIMD dispatch**: `probe_simd()` reports compiled and best usable level;
  `active_simd_level()` is cached and thread-safe, override with
  `force_simd_level`/`clear_simd_override`. AVX2 functions use
  `__attribute__((target("avx2")))` so the TU does not need `-mavx2`; results are
  deterministic per level (accumulation order differs between scalar/NEON/AVX2).
- **Fused linear**: `fused_linear_forward(p, cfg)` and
  `fused_linear_forward_paneled(p, cfg, w_panels, layout)`. `row_block` shares
  each weight row across rows; norm runs in-place on the row after accumulation
  so the only full `M×N` output is the final tensor. Order: bias → residual →
  (norm→act if `BeforeActivation`, else act→norm).
- **Quantized fusion**: `QuantFusionHooks::dequantize_row` replaces the built-in
  int8/int4/group dequantizer (e.g. SIMD unpack); `epilogue_row` can quantize
  the fused output for the next layer. Built-in dequant is deterministic scalar.
- **Fused attention**: tensors use `{data,sb,st,sh,sd}` element strides with
  `sd==1`; forward/backward validate shapes, GQA divisibility, overflow-safe
  ranges and zero all gradients before accumulation. Mask values ≤ −1e30, NaN,
  or ±inf block a key; fully blocked rows produce zero output/gradients.
- **Offload**: `OffloadContext::create_default()` selects
  `$QWAN_OFFLOAD_BACKEND` or the first registered factory that constructs,
  otherwise `CpuFallbackBackend`. CPU fallback executes shader descriptors by
  name through `register_shader`; unknown shader names return
  `StatusCode::Unsupported`. `ShaderDescriptor` validation enforces non-zero
  workgroups/dispatch, ≤64 bindings, unique binding indices, ≤128 push-constant
  bytes, and no offset+size overflow.
- **qbin v3 metadata**: section 156 payload is `48 + 128·kernel_count` bytes;
  `encode_fused_kernels` finalizes defaults/hashes and validates;
  `decode_fused_kernels` rejects bad magic/version/size/count, unknown enums,
  duplicate IDs, non-power-of-two alignment outside `[64, 2^20]`, bad tile
  dimensions, reserved fields != 0, hash mismatch, and sorted-flag violations.
  Attention descriptors overload `m=batch·heads`, `n=seq_q`, `k=seq_k`,
  `group_size=head_dim`; matmul descriptors use `m,n,k` directly.

## Integration notes

1. **Build wiring** (outside owned paths): root `CMakeLists.txt` currently globs
   `src/runtime/dense/*.cpp`, `ops/*.cpp`, `attention/*.cpp`, `loader/*.cpp`.
   Add `${CMAKE_CURRENT_SOURCE_DIR}/src/runtime/kernels/*.cpp` to the runtime
   source list; no third-party libraries or extra link flags are needed.
2. **Existing runtime**: the kernels namespace is standalone (`qwan::kernels`)
   to avoid conflicting with `qwan::dense` / `qwan::runtime::attention` types.
   Adapters should copy/convert tensor views (`data`, strides) and map
   `dense::Activation` to `ActivationKind`. `fused_linear_forward_paneled`
   consumes weights packed with `pack_kpanels_f32` from the loader/mmap view;
   quantized weights can be fed directly from qbin packed spans.
3. **qbin writer/reader**: emit section 156 with `record_size=128`,
   `payload_version=1`, 64-byte section alignment, `count=kernel_count` and set
   header flag `FUSED_PLANS` (bit 7) when present. Use
   `FusedKernelTable`/`encode_fused_kernels`; decoded tables feed planner hints
   and `FusedKernelDesc::bandwidth_saved_bytes` for report accounting.
4. **SIMD build controls**: default builds auto-detect AVX2/NEON at runtime; use
   `-DQWAN_NO_AVX2` or `-DQWAN_NO_NEON` for baseline/portable builds. `probe_simd()`
   populates `HardwareProfile::simd` in `make_hardware_profile`.
5. **Offload backend plug-in**: register a factory with
   `register_offload_backend_factory("igpu", factory)`; implement
   `OffloadBackend` (create/destroy/write/read/dispatch/flush). For CPU-only
   tests, register callback functions on `CpuFallbackBackend` for
   `kShaderFusedLinear`, `kShaderFusedAttentionFwd`, `kShaderFusedAttentionBwd`,
   `kShaderQuantMatMul`. `decide_offload` expects real capability numbers; do
   not report offload unless a non-CPU backend reports `supports_compute_shaders`
   with non-zero bandwidth/FLOPs.
6. **Threading**: kernels are single-threaded deterministic building blocks;
   parallelism belongs to the scheduler/planner (`HardwareProfile::threads`
   affects compute-time estimates only). Attention gradients are accumulated in
   a fixed `(b, head, q, k)` order.

## Caveats

- Per task hard rules, nothing was compiled, executed, or benchmarked. Correctness
  and performance numbers above are analytical from the implementation's byte
  formulas, not measurements; QA must compile and run tolerance tests before
  claims.
- Fast paths are not hand-tuned assembly: AVX2/NEON vectorize dot/AXPY/scale/
  sum/max-abs, while norm/activation/softmax outer loops remain scalar and are
  auto-vectorization candidates. Attention forward/backward use SIMD dot/AXPY
  per head row with scalar tiling.
- The fused linear kernel's current `row_block` cap is 64; for prefill with
  large `M`, set `cfg.row_block` near the planner's `block_m` (clamped) to
  approach the planner's weight-read-once assumption.
- `qbin-v3.md` does not specify field layouts inside sections 155–157; the
  48/128-byte record sizes and field semantics defined here are this run's
  proposal and must stay synchronized with the qbin writer/reader implementers.
