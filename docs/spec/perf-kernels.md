# QWAN Performance Kernels — ISA, Fusion, Layout, and Dispatch

Status: **normative specification** (Run 3). Companion to `perf-budget.md`,
`perf-stack.md`, `perf-measure.md`, and `perf-api.md`.

This document defines the kernel execution model for QWAN's native C++17 +
pthreads runtime and optional heterogeneous backends: CPU feature matrix and
dispatch, iGPU abstraction, fused kernel recipes, memory layout/blocking,
kernel-selection hints, bandwidth-aware dispatch, and fallback rules.
**Implementation is not claimed; the core requires only C++17 + pthreads and
must not require a GPU or external runtime.**

Normative keywords: **MUST**, **MUST NOT**, **SHOULD**, **SHOULD NOT**, **MAY**.

Authorities:

- `neural-ir.md` §7–§8: fusion legality, reference semantics, tolerance,
  determinism.
- `qbin-v2.md` §13: tensor dtypes, quantization metadata, 64-byte alignment.
- `src/runtime/dense/*`, `src/runtime/ops/*`, `src/runtime/attention/*`,
  `src/runtime/loader/*`: existing Run 1 kernel/view contracts; this spec
  defines how optimized kernels plug in without changing stored graphs.
- `perf-api.md`: C++ interface contracts named here.

---

## 1. Kernel execution model

1. **Canonical graph, optimized kernels.** Stored graphs remain canonical
   (`neural-ir.md` §7). Optimized/fused kernels are execution-plan choices.
   Any mismatch in shape/dtype/quantization or failed legality check falls back
   to canonical kernels.
2. **Reference first.** Every optimized kernel MUST have a reference/scalar
   implementation or an accessible reference path with the same math order
   rules; validation compares under `neural-ir.md` §8. Determinism mode
   (`1e-6` relative) MUST be selectable.
3. **No illegal instructions.** ISA-specific code MUST be reached only after
   runtime feature detection (and OS state checks for x86 YMM/ZMM state).
   Scalar/portable code MUST always exist and MUST NOT be compiled out.
4. **No silent approximation.** Kernel selection MUST NOT choose a lower
   precision or approximate activation without an explicit model/profile
   configuration and reporting. Fallback MUST preserve semantics within
   tolerance; a failed optimized kernel must not leave partial outputs that are
   then read as valid.
5. **Counters.** Every kernel path reports kernel id, thread count, backend,
   bytes modeled/measured (if available), and fallback count (`perf-api.md`).
6. **No external dependencies.** CPU kernels use the C++ standard library and
   pthreads (or C++17 threading primitives). Platform APIs for optional iGPU
   backends are loaded dynamically and are never required at build or run time.

---

## 2. CPU feature matrix

Detection API (`perf-api.md` §9): `detect_cpu_features()` returns the union of
compile-time-capable and runtime-enabled features. x86 detection uses CPUID
plus OSXSAVE/XGETBV checks for AVX/AVX-512 state; ARM uses platform aux-vector
queries or compile-time target checks with safe fallbacks. Detection failures
degrade to the conservative baseline, never crash.

| Tier | ISA / features | Required baseline? | Math paths | int4 unpack / int8 dot | f16 conversion | Notes / priority |
|---|---|---|---|---|---|---|
| 0 | Portable C++ scalar | **YES** (always compiled and reachable) | f32 reference; f16 via software half conversion; all ops | scalar nibble unpack, int accumulate | software (`half.hpp`) | Correctness fallback; slow but deterministic. Priority last. |
| 1 | x86-64 SSE2 | x86-64 baseline | f32 vector add/mul/FMA-less; SSE2 reductions | limited; scalar dot may beat | software or SSE2 table | Required x86-64 floor; SSE4.1/4.2 improve blend/insert/rounding but are not guaranteed on all x86-64? SSE4.1/4.2 are common but MUST be feature-checked. Treat SSE2 as the strict x86-64 architectural baseline. |
| 2 | SSE4.1 / SSE4.2 | Optional tier | `roundps`, `blendvps`, `pmaddwd` | int16 intermediate dot; packed compare | software | Use when present and preferred over scalar; AVX2 supersedes. |
| 3 | **AVX2 + FMA3** | **Reference fast path for 2019 target** | 8-wide f32 FMA; horizontal reductions; `__m256`; norm/softmax/activation | nibble unpack via shifts/masks + `vpmaddubsw`/`vpmaddwd`/`vpmullw` + widen to int32/f32; int8 dot blocks | f16→f32 via `vhalf`/F16C if present else software LUT/bit math | Primary target. Kernel selection prefers this when detected. FMA must be checked separately from AVX2. |
| 4 | AVX-512F/BW/DQ/VL (advisory) | Optional, advisory only | 16-wide f32; masked tails; may downclock; only if beneficial by measured/heuristic cost | wider int8 dot; no VNNI assumption (VNNI is separate advisory bit) | F16C/BF16 not assumed | MUST be runtime-gated and MAY be disabled by default/profile or when thermal/clock penalty is detected. NEVER required for performance claims. |
| 5 | AVX-512 VNNI (advisory) | No | int8 dot `vpdpbusd`/`vpdpwssd` | can accelerate int8; not on 2019 i3/Ryzen3 | n/a | Advisory only; must not be assumed in budget. |
| 6 | ARM NEON (AArch64/ARMv8) | Optional target | 4-wide f32; `vfma`; vector reductions | widen int8/int16 dot; nibble unpack | F16 conversion only if FP16 vector available; else software | Prioritize on ARM; scalar fallback on ARMv7/no-NEON. NEON baseline feature detection via HWCAP. |
| 7 | ARM SVE / dotprod (advisory) | No | variable-length vectors, dotprod | optional | optional | Advisory; graceful fallback to NEON/scalar. |

### 2.1 Dispatch requirements

- Kernel IDs are stable strings (for example `dense.linear.f32.avx2`,
  `dense.quant_matmul.i4g64.avx2`, `attention.decode.f32.avx2`). Selection
  records the chosen ID in the trace/report.
- Compile-time flags MAY enable ISA compilation units (for example
  target-attributed functions or per-file compiler flags). If the project
  cannot compile multiple ISA variants, runtime MUST at least select a portable
  AVX2-scratch implementation compiled for the baseline or use compiler
  function multiversioning; the build MUST NOT emit AVX2 instructions on a
  path reachable without detection.
- Tail handling: masked/scalar peel loops MUST handle arbitrary `M/N/K`
  including non-multiples of vector width and group size 16/32/64/128/256/512/
  1024. No out-of-bounds reads past tensor extents (64-byte alignment padding is
  not guaranteed for activation/view buffers).
- Accumulation: f32 accumulation in a documented order; SIMD reassociation is
  allowed only within `neural-ir.md` §8 tolerance. Strict mode must use the
  reference-order or verified-strict kernel. Integer dot products must not
  overflow intermediate widths: use 32-bit (or wider) accumulators and bounds
  checks for max element count/group size.
- f16: inputs round-trip according to `neural-ir.md` (convert to f32 for math,
  round f16 output where required). Do not use approximate f16 matmul unless
  explicitly configured and tolerance-validated.

---

## 3. Layout and cache blocking

### 3.1 Canonical storage constraints (from qbin v2.0)

- Weights stored row-major `[out_features, in_features]` for `LINEAR` (logical
  shape in descriptors; descriptor `layout` can be column-major but v2 writers
  SHOULD use row-major; kernels MUST support both or fall back to a reference
  path/gather).
- Activations `[B, S, H]` row-major f32/f16; attention `[B, heads, S, S_kv]`
  for materialized reference, or views for fused kernels.
- `i4`: two signed nibbles per byte, low nibble = even linear index; packed row
  stride aligned to 4 bytes in the qbin descriptor (`qbin-v2.md` §13,
  `src/qbin/tensors/quant.hpp`). Group scales and zero points are stored in
  separate arrays inside section 33 (64-byte aligned at region starts).
- `i8`: one byte per element; per-channel/per-group scales/zero points arrays.
- Data regions in the bank are 64-byte aligned at section/region starts; row
  strides within a region are only guaranteed per format rules (i4 rows 4-byte
  aligned; i8 rows element-packed). Kernels MUST NOT assume 64-byte row stride
  unless they use a runtime-repacked buffer.

### 3.2 Runtime packing/repack policy

- For bandwidth-bound decode, reading the bank layout directly is preferred
  when it is already vector-friendly (i8 contiguous rows; i4 contiguous nibbles
  with group metadata interleaved per row). Optional one-time runtime repack
  (on load, cached per model) MAY produce a kernel-optimal layout:
  - Group block layout for `i4`: for each row block `[row_block, K_group]`
    store packed nibbles for `g` values (g/2 bytes) followed by `f32 scale`,
    `i32 zero_point` (or structure-of-arrays per tensor for long contiguous
    access). This keeps one scale group in cache alongside its nibbles.
  - Pre-transpose/blocked K panels for GEMM (`k_tile × n_tile` or `n_tile ×
    k_tile` as needed) only for prefill/batched paths where reuse justifies
    the extra copy; decode GEMV should stream rows without a large copy.
  - Repack MUST preserve values exactly (dequantized equivalence or identical
    integer+scale semantics) and record extra memory in `perf-measure.md`.
- Allocate reusable workspaces once (per thread/arena) and reuse across steps;
  do not allocate per-token in the hot loop.
- Alignment: 64-byte alignment for vector buffers and weight panels; use 64-byte
  cache-line padding on shared/thread workspaces to avoid false sharing. Row
  buffers SHOULD be padded to a multiple of 64 bytes *in scratch*, not in the
  mmapped bank.
- Input views may be arbitrary strides/expanded (broadcast stride 0); kernels
  MUST either handle strides or make a contiguous scratch copy. Fast paths
  should detect contiguous last dimensions.

### 3.3 Blocking guidelines (not magic constants)

Cache sizes vary; the kernel selector should use detected L1/L2/L3 and the
actual shape. Recommended starting points for AVX2:

| Kernel | Register blocking (per thread) | K-block / loop | Reasoning |
|---|---|---|---|
| Decode GEMV `M=1` f32/int8/int4 | N=4..8 rows × vector width (8 f32 or 16/32 int8) | K in L1-resident chunks (e.g. 256–1024 elements), group-aligned | Each weight read once; minimize loop overhead; 4–8 output rows give independent accumulators and hide latency |
| Prefill/small-batch GEMM | M=4..6 × N=4..8 f32 accumulators (AVX2 has 16 YMM regs) | K-tile 128–256, pack A panels if reused across N | Reuse A across N tiles; pack B only if it improves contiguous streaming |
| Quantized int4 GEMV | N=4..8 rows; unpack g=64 group into registers/scratch | K-group loop aligned to group size | Scales apply per group; avoid re-reading scale/zero for each element; vector nibble unpack 64 values = 32 bytes |
| Quantized GEMM | M=4 × N=4..6; group-aligned K | Pack B panels per group; reuse unpacked weight tile across M | Amortizes unpack and metadata across prompt tokens |
| Attention prefill | Query block 4–16 tokens × head dim vectorized; online softmax per block | KV blocks of 64–256 tokens | Keep scores in registers/L1; GQA reuse K/V across head groups |
| Attention decode | Query=1 × all heads; KV streamed per head/group | KV block 32–128 tokens; dequantize per block | Bandwidth bound; online softmax avoids materializing logits; reuse K/V across GQA query heads |
| Norm/activation | Process full row with 8-wide AVX2, 2–4 independent accumulators | full row in one/two passes | Two-pass RMSNorm/variance vs one-pass Welford; keep deterministic order rules |

Threading: decode GEMV at `M=1` has limited parallel efficiency because it is
bandwidth-bound; threading across output rows can help only until the memory
system saturates (typically 2–4 threads on the reference). Avoid oversubscribing
beyond physical cores; bind threads if the platform supports it. Prefill/GEMM
benefits from parallelizing M/N tiles. Thread partitioning MUST be deterministic
for a fixed thread count and must not change results beyond tolerance; each
output element should be reduced by one thread in a fixed order to avoid
nondeterministic atomic reductions. If split-K is used, use a deterministic
reduction tree and report the difference.

---

## 4. Fusion recipes

All recipes are execution-plan fusions over canonical graphs. Legality rules
come from `neural-ir.md` §7; fused kernels MUST preserve reference semantics
within §8 tolerance and provide a canonical fallback. A fused kernel MAY
materialize an intermediate if a graph output or another consumer needs it.

### R1 — Linear + bias + activation (`matmul+norm+act` family)

**Pattern:** `LINEAR(x, W, b) -> {RELU|GELU|SILU}` where the linear output has
a single consumer (or extra consumers only read the same value and the fused
kernel writes it out). Also covers `MATMUL` without bias.

**Recipe:**
1. Tile `M×N` output as in §3.3; loop over K, accumulate in f32 (or int32 for
   quantized dot then scale).
2. Epilogue per output row/element: add bias once per output feature; apply the
   activation in registers/scratch before writing.
3. If the post-activation output is a graph output or has extra consumers,
   write both the fused result and (if requested) the pre-activation value;
   otherwise skip the pre-activation write.
4. GELU MUST match the exact `neural-ir.md` definition (including
   `approximate` mode); use the same constant/tanh/exact form as reference;
   SiLU `x*sigmoid(x)`; ReLU `max(0,x)` with NaN propagation per reference.

**Memory effect:** removes one full `M×N` write+read of the pre-activation
tensor; for decode `M=1`, saves `N` elements per layer (small vs weights but
removes launch/loop overhead). For prefill, activation traffic reduction is
significant.

**Correctness:** fused accumulation order may differ from separate ops; check
`neural-ir.md` §8 tolerance; strict mode uses reference ordering. Fused kernel
MUST fall back if shapes/dtypes/activations are unsupported or if `W` requires a
generic path.

### R2 — Residual add + normalization (`matmul+norm+act` chain)

**Pattern:** `ADD(x, y) -> LAYERNORM|RMSNORM` where `ADD` has a single consumer
and identical shapes (no broadcast). Optionally the norm output feeds an
activation or quantize; keep recipes separate if semantics require.

**Recipe:**
1. Pass 1 over hidden row: compute `z = x + y` in registers (load x,y once),
   accumulate mean/variance (LayerNorm) or sum of squares (RMSNorm) in f32 in
   deterministic order; optionally write `z` if it is also a graph output or
   needed elsewhere.
2. Pass 2: normalize with gamma/beta (LayerNorm) or gamma (RMSNorm), apply
   epsilon exactly as reference. If a single-pass Welford/online variant is
   used, verify tolerance and determinism mode; default two-pass for exact
   match with reference accumulation.
3. Fuse a following elementwise activation/scale if legal.

**Memory effect:** eliminates intermediate add tensor read for statistics and
write/read of z when not exported; norm reads x+y once and writes normalized
output.

**Legality:** add must not broadcast and must have identical shapes (per
`neural-ir.md` §7). LayerNorm/RMSNorm formulas and reduction order per
`neural-ir.md`; fallback to `add` then `norm`.

### R3 — Quantized matmul (`LINEAR` with quantized weight)

**Pattern:** `LINEAR(x, W_quant, b)` (and fused with activation from R1) where
`W_quant` is `i8`/`i4` with per-tensor/per-channel/per-group scales and zero
points, and `x` is f32/f16 (or int8 activation path where declared).

**Dequantization semantics (must match `qbin-v2.md`/`neural-ir.md`):**
`w = (q - zp) * scale`.

**Typical kernels:**
- **f32 activation × quantized weight (dequant-in-loop):** for each output
  element accumulate `sum_k x[k] * ((q[k] - zp[k]) * scale[k])`. For per-row
  weight (scale/zp constant along K), accumulate `sum q[k]*x[k]` and `sum x[k]`
  and apply `scale*(acc - zp*sum_x)` after K, minimizing per-element ops; for
  per-group, apply scale/zp per group (group size g) and accumulate into f32;
  for per-tensor, apply once after K. Keep grouping alignment (K divisible by
  group or handle partial last group exactly).
- **int8 activation × quantized weight (int8 dot path):** existing
  `quantized_activation` + `quant_matmul_int8_f32` semantics: activation
  symmetric per-row int8 (scale = max_abs/127), output f32; dequantize result
  using activation row scale and weight scale/zp appropriately. If weight
  granularity varies along K, either dequantize in loop to f32 or accumulate per
  group in integer/f32 as valid; do not lose zero-point offset. The int8 path
  is preferred for prefill/batched compute-bound, and optional for decode when
  bandwidth dominates.
- **int4 unpack:** load packed bytes, sign-extend nibbles (low even, high odd),
  widen to int16/int32; use `vpmaddubsw`-style dot only with proven no-overflow
  ranges (int4×int8 fits easily; validate accumulator width across K); group
  scales applied without re-reading metadata per element.

**Bias/activation:** apply after scaling, before activation; for int8 dot with
activation output, output can remain f32 unless a quantized consumer requires
quantization.

**Determinism/tolerance:** group-wise accumulation order is fixed per kernel
variant; tests compare to reference within §8 tolerance. Weight zero-point
offset arithmetic can be exact in integer domain; verify no overflow for large K
and per-tensor offsets.

**Fallback:** if int8 activation path unavailable or activation scales absent,
dequantize weights to f32 scratch (or on-the-fly f32 multiply) using the
existing `quant_linear_forward` semantics; if metadata invalid, fail validation
(capability error), never silently treat as dense float.

### R4 — Attention forward (prefill and decode) and backward

**Forward canonical semantics (`neural-ir.md`):** scaled dot-product attention
with GQA head mapping, causal mask optional, additive/key-padding mask,
`scale = 1/sqrt(head_dim)` unless specified, stable softmax, dropout
deterministic hash keyed by `(seed, slot, head, i, j)` only when enabled;
attention over cached KV (`kv_cache_attention_forward` signature:
`cfg, cache, layer, slot, q_current, out, key_padding, attn_weights_out`).
GQA: query head `h` maps to KV head `h / group_size` (verify against existing
`AttentionConfig::group_size()` / reference implementation; group mapping must
match reference exactly).

**Fused forward recipe (online softmax):**
1. For each query block (prefill: 4–16 queries; decode: 1 query × heads) and
   KV blocks of 64–256 tokens:
   - Load Q block once per head; load K/V block (dequantize if compressed KV).
   - Compute scores `s_ij = scale * dot(q_i, k_j) + mask_ij` (additive mask or
     blocked causal/padding; blocked positions get `-inf`).
   - Online softmax update: maintain `m_i` (max), `l_i` (sum exp), `acc_i`
     (weighted V). For each block: `m_new = max(m, max_j s)`;
     `alpha = exp(m - m_new)`; `p = exp(s - m_new)`; `l_new = alpha*l +
     sum p`; `acc_new = alpha*acc + p @ V`; then `acc/l` at end.
   - Accumulate dot products and weighted V in f32 deterministic per-head
     order; exp as reference-compatible stable exp (tolerance allowed).
2. If `attn_weights_out` is requested (training/inspection/backward), write
   normalized post-mask/post-dropout probabilities `[H,Tq,Tk]`; if only forward
   inference, avoid the materialization.
3. Decode fast path: `Tq=1`; skip causal mask check for full prefix; process
   cached K/V directly in its memory layout (contiguous or paged blocks);
   reuse K/V register loads across GQA query heads when group size >1.
4. Causal prefill: skip KV blocks entirely beyond query block positions; within
   the diagonal block apply per-element mask.

**Masking/edge rules:** all-blocked rows (where reference defines result, e.g.
empty key mask) MUST match reference NaN/error rules (validation normally
rejects invalid configurations); exact `-inf`/NaN semantics per `neural-ir.md`
§8. Dropout: deterministic hash must match reference implementation bit-for-bit
or within tolerance where specified; hash key includes slot/head/query/key as in
existing `attention_types.hpp`; dropout is disabled (0) for inference/bench.

**Backward recipe (`neural-ir.md` §9, training only; not serialized in v2.0):**
- Recompute attention probabilities in blocks (or consume saved probs if
  provided by the training graph) to avoid storing the `[H,Tq,Tk]` matrix for
  long sequences where possible; if a graph exposes probabilities, consume them.
- Standard backward:
  `dV = P^T @ dO`; `dP = dO @ V^T`; softmax backward
  `dS = P * (dP - sum_j(P*dP))`; apply mask (zero blocked), scale by `scale`;
  `dQ = dS @ K`; `dK = dS^T @ Q`; accumulate GQA K/V gradients across query
  heads in deterministic head order; apply dropout mask derivative (zero
  dropped entries) for training when dropout > 0.
- GQA gradient accumulation: each KV head receives sums of gradients from its
  assigned query heads; summation order must match reference or satisfy
  tolerance. Causal mask ensures blocked positions contribute zero.
- Fused backward kernels MUST fall back to canonical op-sequence backward if
  unsupported shapes/masks/dropout or for strict mode.

**Memory effect:** online-softmax forward avoids writing/reading `[H,Tq,Tk]`
logits; decode avoids `O(C)` logits scratch and reduces KV reads to one pass per
K and V. Backward recomputation trades FLOPs for memory; allowed only when
training graph semantics/tolerance hold.

**Fallback:** canonical reference attention (materialized scores/softmax) from
`src/runtime/attention/`; if KV compression/paging is unsupported, use
contiguous f32 cache; if GQA changes, reference path must still implement the
same mapping.

### R5 — MoE dispatch (extension)

**Pattern:** `ROUTER(hidden) -> top-k experts -> weighted combine` over a MoE
layer (not a v2.0 canonical op; extension).

**Recipe (CPU-friendly deterministic dispatch):**
1. Router GEMM produces logits `[T, E]` for `T` tokens (here `T = batch ×
   sequence`, decode `T = N_batch`); select top-k experts by score with stable
   tie-break (lower expert index first unless model spec defines otherwise);
   normalize weights per spec (e.g. softmax over selected logits); apply
   capacity factor/drop policy if enabled and record drops.
2. Build routing list `(expert_id, token_index, slot_in_topk, weight)` sorted
   by `(expert_id, token_index, slot_in_topk)` deterministically.
3. For each expert with a non-empty token set:
   - Gather token row(s) into a contiguous `[T_e, d]` buffer (or index inside
     expert GEMM for small `T_e`).
   - Run the expert's gate/up/down fused GEMMs with M=`T_e`; accumulate
     `expert_out * weight` into a per-token output accumulator in a fixed order
     (for example by slot order `0..k-1` or expert order declared by reference).
4. Combine into `[T, d]` output in original token order; add shared-expert
   contribution if defined; apply residual/activation per layer spec.
5. Avoid atomics for deterministic results; use per-token accumulation or
   ordered tile reductions. Drop empty experts without touching their weights
   (active-param accounting counts only touched experts).
6. Deep expert load imbalance: cap/partition expert work; fallback does not exist
   for an MoE model except a declared dense representation. If extension is
   unavailable, the model MUST NOT be loaded as if dense (no silent dense
   approximation).

**Fallback:** canonical dense `LINEAR` only for models that actually declare a
dense layer; MoE requires runtime capability and returns unsupported otherwise.

### R6 — Elementwise, norm, softmax, and cast/quantize chains

- **Elementwise chains:** fuse legal chains of `ADD`/`MUL` (broadcast-compatible,
  no exported intermediate) into a single pass evaluating in exact graph order;
  per `neural-ir.md` §7.8. Loop over contiguous spans, vectorize; handle
  broadcast strides (scalar stride 0 fast path) and tails; NaN/Inf semantics
  per IEEE.
- **Norm:** LayerNorm/RMSNorm over last axis as described in R2; fused
  `add+norm` when legal; keep `eps`, gamma/beta, reduction order exact/tolerant.
- **Softmax:** last-axis stable max-subtract-exp-sum-divide; fuse with
  cross-entropy only through canonical `CROSS_ENTROPY` op or the legal pattern
  in §7.6; do not split `CROSS_ENTROPY` into manual log-softmax+NLL.
- **Embedding + scale:** row gather + scalar multiply fused when scalar
  constant broadcast and single consumer; quantized embedding tables
  dequantize per row/channel (`neural-ir.md` §4.7); padding/index bounds
  validated (invalid index is an error, not garbage).
- **Cast + quantize/dequantize:** fuse conversion into quantization rounding
  while preserving round-half-even and clamp order (`qbin-v2.md` quantization
  `q = clamp(round_half_even(x/scale) + zp, qmin, qmax)`); do not change
  rounding or double-round.

### R7 — Kernel fusion legality checklist

Before dispatching any fused recipe, verify:

- exact pattern match in the stored graph and no fusable-neighbor materializing
  ops introduced by the compiler (`neural-ir.md` §7);
- intermediate has single consumer, or the kernel can materialize it for extra
  consumers/outputs (materialize path must produce bit/tolerance-equivalent
  values);
- dtypes/shapes/quant metadata supported; no broadcasting for R2; mask/dropout
  semantics supported for R4;
- no debug probe/output requires the intermediate unless written;
- backward path (training) matches for fused forward or the fused kernel is
  forward-only and not used in training graphs;
- strict determinism mode either selects a verified-strict fused kernel or
  falls back to canonical ops.

If any check fails: dispatch canonical ops. Log fusion fallback in counters
(`perf-api.md`); do not fail the request.

---

## 5. Kernel-selection hints

`KernelHints` (`perf-api.md`) carries advisory metadata supplied by compiler
perf descriptor, CLI profile, or runtime heuristics. Precedence (highest
first):

1. explicit user/profile override (for example `--kernel-profile`, benchmark
   fixed kernel) — MUST fail with a clear error if unavailable, or fall back
   only when `allow_fallback` is true;
2. compiler/qbin perf descriptor per-node/per-tensor hints (`perf-api.md`
   §10), validated against the actual tensor/graph;
3. runtime cost model using detected capabilities, shapes, memory pressure,
   and measured/estimated bandwidth;
4. conservative fallback (canonical portable kernel).

Hint fields (normative names in `perf-api.md`): `preferred_kernel_id`,
`preferred_backend` (`cpu|igpu|auto`), `quant_profile`, `fusion_policy`
(`auto|on|off`), `thread_count`, `work_partition`, `cache_policy`, `precision`
(`exact|tolerant`), `allow_fallback`, `deterministic_mode`, `bandwidth_budget_hint`.

Rules:

- Hints are advisory except explicit overrides and correctness settings
  (`deterministic_mode`, `precision`); a hint MUST NEVER violate semantics or
  require an unsupported capability silently. If a hint cannot be honored and
  `allow_fallback` is true, record a fallback event; if false, return a
  capability error.
- Compiler-emitted hints MUST be derived from the graph/tensor/quant metadata
  deterministically; malformed or stale hints (wrong tensor shape/node id) are
  ignored with a diagnostic/counter, not trusted.
- Selected kernel and rationale (hint source, cost-model choice, fallback) are
  recorded per node in the execution trace for reproducibility.

---

## 6. iGPU / heterogeneous backend abstraction

**Optionality:** the core runtime MUST fully function with only the CPU
backend. An iGPU backend is an optional shared library/plugin or
dynamically-loaded platform API (for example Vulkan/Direct3D/Metal/OpenCL-class
APIs as available on the host) and MUST NOT be a build or run requirement.
Backend code MUST NOT introduce external inference runtimes or model
dependencies.

### 6.1 Abstractions (see `perf-api.md` §9 for exact signatures)

- **ComputeBackend:** identity (`cpu`, `igpu`), capability query, buffer
  allocation/free, upload/download (or shared-memory map), compile/load of
  kernels/descriptors, submit/execute, synchronize/event query, error/status,
  device info (vendor/model/driver/API, shared memory bytes, limits).
- **Buffer:** device or shared-memory handle with size, alignment, usage flags
  (read/write/constant/KV), ownership and lifetime; on UMA, shared buffers map
  the same physical DRAM (no copy) when supported; else explicit upload/
  download is accounted in bytes.
- **ComputeKernelDesc (shader/compute descriptor):** stable `kernel_id`, entry
  point / source or precompiled blob identifier (embedded/offline compiled per
  backend; no runtime network download), workgroup/local size hints, binding
  layout (buffers/textures/spec constants), required features, precision
  contract, fallback CPU kernel id. Descriptors MUST be data-driven and
  inspectable; no arbitrary host code execution from a `.qbin` bank (bank
  metadata may select a known kernel id only, never load code).
- **Command/Event:** submit list of kernel launches with argument bindings;
  completion event/fence for synchronization and pipelining; cancellation.
- **Memory model:** weights/KV may be uploaded once and kept resident if device
  memory is available (UMA carve-out or driver allocation); otherwise streamed
  per call. Account for transfer bytes separately in `perf-measure.md`.
- **Failure model:** any device detection, creation, allocation, compile,
  submission, timeout, or result-validation failure marks the backend
  unavailable for that op/run and falls back to CPU from a clean state; never
  return partially written outputs. Backend watchdog/timeouts MUST be
  configurable and cancellation-safe.

### 6.2 Dispatch policy

- Use a backend only when (a) the required kernel id is supported and validated
  (correctness spot check or prevalidated kernel), and (b) the cost model
  predicts it beats the CPU path for the operation including transfer/sync and
  shared-bandwidth contention.
- Compute-bound candidates: prefill/batched GEMM, large attention blocks (if
  supported), training forward/backward for large matrices.
- Memory-bound candidates (decode GEMV at batch 1): default CPU unless measured
  on that exact class of device shows a benefit; avoid per-token host↔device
  copies of weights.
- Do not run CPU and iGPU heavy DRAM streams concurrently unless a measured
  overlap benefit exists; UMA contention can reduce both.
- Determinism: same binary/backend/config must be deterministic; cross-backend
  differences must satisfy `neural-ir.md` §8 and be reported with device id.
- Thermal/power: shared package budget; reducing CPU governor because iGPU is
  active is a measurement concern; report both device usage and temperature.

### 6.3 CPU fallback rules for iGPU

1. Query capabilities once at initialization; cache a capability record.
2. Select per-kernel with CPU fallback descriptor; if a kernel id is not
   supported or compilation fails, choose the CPU kernel for that op (record
   fallback).
3. If device loss/error occurs asynchronously, mark backend failed, synchronize/
   clean up, and retry the current operation on CPU only if the kernel has not
   produced externally visible output; otherwise fail the request cleanly with
   a status error and no silent wrong result.
4. Results from accelerated kernels must pass the same correctness gate; a
   backend that fails validation is disabled for the run/report.

---

## 7. Bandwidth-aware dispatch

### 7.1 Roofline decision

For an operation with `FLOPs` and minimum bytes `Bytes`:

```text
arithmetic_intensity = FLOPs / Bytes
machine_balance      = effective_compute_flops / effective_bandwidth_bytes_per_s
```

- If `arithmetic_intensity < machine_balance`: **memory-bound**; prioritize
  fewer bytes (lower-bit weights, fused reads, KV compression), contiguous
  streaming, prefetch friendly ordering, and avoid compute-heavy packing.
- If `>= machine_balance`: **compute-bound**; prioritize vector/int dot width,
  register blocking, thread parallelism (including iGPU if beneficial), and
  avoid over-reading metadata.
- Compute-bound vs memory-bound classification uses the detected/reported path
  capability, not just peak specs. Decode GEMV at batch 1 has intensity
  `≈ 2 FLOP / (b_eff/8 bytes)` (e.g. ~3.2 FLOP/B at 5 bits), far below the
  laptop's CPU balance; prefill GEMM at large M raises intensity and can
  become compute-bound.

### 7.2 Dispatch rules

1. **Batch-aware path choice:** at `M=1` (decode) select GEMV with direct
   streaming of weights and minimal scratch; at `M ≥ threshold` (prefill or
   batched decode) select GEMM blocking/reuse and int8 activation path when
   valid. Threshold is a cost-model parameter tuned by benchmark, not fixed
   magic; it MUST be exposed/configurable and reported.
2. **Quantized path selection:** choose the kernel matching the tensor's actual
   dtype/scheme/group size/layout; avoid runtime dequantization to f32 scratch
   for large weights unless it enables a faster compute path with measured
   benefit (cost includes scratch write+read).
3. **KV/context-aware attention:** for long contexts and compressed KV, use
   block-streaming online softmax to avoid logits memory; for tiny contexts
   where overhead dominates, allow reference/simple path; always account KV
   bytes. Choose block size based on KV layout/cache; paged KV reads pages
   through page table without copying whole sequences.
4. **Fusion choice:** prefer fusion when it removes DRAM traffic without
   increasing register spills or hurting vectorization; benchmark/select via
   cost model (for example fused R1 vs separate when activation output is also
   needed). Keep legality check first.
5. **Thread selection:** default physical core count (not SMT logical count) for
   bandwidth-bound decode; allow explicit thread hints; bounded by graph
   parallelism; avoid thread oversubscription with concurrent requests
   (scheduler coordinates a single thread pool or partitions work).
6. **Memory-pressure aware:** if RSS/working set approaches the configured
   share of system RAM, reduce concurrency/prefix-cache/KV capacity or fall back
   to smaller KV/quant profiles rather than thrashing; never silently swap.
7. **Thermal/DVFS aware (advisory):** if platform exposes sustained clock drop,
   report; do not change numerical results or silently change precision. A
   profile MAY choose a cheaper backend/ISA under a thermal budget if the
   selection is reported.
8. **iGPU offload threshold:** require predicted speedup including transfer/
   sync and shared-bandwidth contention; keep weights resident across calls;
   otherwise stay on CPU.

All selection outcomes MUST be observable via kernel trace/counters and
reproducible given the same hints/capabilities/shapes.

---

## 8. Fallback and error rules

Priority order for every kernel/op:

1. requested/explicit kernel (if available and validated);
2. optimized CPU kernel for detected ISA and tensor/quant metadata;
3. portable vectorized canonical kernel (SSE2/NEON or scalar-vector);
4. scalar reference implementation.

A GPU/iGPU backend, when present, sits alongside tiers 1–2 only if selected by
the cost model and validated; otherwise its fallback is the CPU chain above.

Rules:

- **Unsupported is an error or a documented fallback, never silent garbage.**
  If a tensor/quant scheme/Hint requires a kernel that does not exist, return a
  status error when fallback is disallowed; otherwise use the reference path
  and increment `fallback_count` with a reason string.
- **Validation before execution:** check shapes, ranks, element counts, dtype,
  quant scheme/axis/group size, scales/zero-point counts, strides, alignment,
  and workspace sizes before dispatch. Invalid metadata is a validation error
  (`neural-ir.md` §5), not an opportunity to reinterpret memory.
- **Partial-write safety:** if an optimized kernel fails mid-computation, the
  executor MUST treat that node as failed; it MUST NOT expose partially written
  output buffers to consumers. If fallback is attempted after a failure, use a
  clean/separate output buffer (or guarantee atomic success status before any
  visible write) so no stale/partial value is read.
- **No approximation fallback:** falling back changes performance, not math
  semantics. An approximate activation/quantization path is only used when
  explicitly configured and validated as its own model behavior.
- **Determinism mode:** if strict determinism is requested, only kernels
  verified against the strict tolerance (`1e-6` relative) may run; otherwise
  fall back to the scalar/reference kernel.
- **Diagnostics:** each fallback logs kernel id, op/node id, tensor shapes/
  dtype/quant summary, reason code, and whether explicit override forced an
  error; the report includes aggregate fallback counts and rung.

### 8.1 Error/status codes (aligned with `perf-api.md`)

`Ok`, `Unsupported`, `InvalidArgument`, `ShapeMismatch`, `DTypeMismatch`,
`OutOfBounds`, `OutOfMemory`, `KernelFailed`, `BackendUnavailable`,
`Timeout`, `Cancelled`, `ValidationFailed`. Mapping to existing namespace
statuses (`qwan::dense::Status`, `qwan::runtime::attention::Status`,
`qbench::Status`) is adapter-level: status failures propagate as false/error
strings in existing executor interfaces (`KernelFn` returns bool + error
string).

### 8.2 Compliance

- Every kernel entry point MUST be thread-safe for distinct inputs/outputs and
  must document shared workspace requirements; registry signatures follow the
  existing `qwan::runtime::KernelRegistry` model (register/lookup by op name)
  and the extended kernel-id capability layer in `perf-api.md`.
- Kernel selection and fallback MUST be deterministic for a fixed capability
  set, hints, shapes, and thread count.
- Benchmarks MUST report the actual selected kernels/ISA/backends, not just
  compile-time flags.
