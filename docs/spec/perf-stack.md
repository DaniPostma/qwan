# QWAN Performance Stack — Technique Composition

Status: **normative specification** (Run 3). Companion to `perf-budget.md`,
`perf-measure.md`, `perf-kernels.md`, and `perf-api.md`.

This document defines the optimization techniques QWAN may compose, the
synergies and conflicts between them, the recommended baseline stack, and the
fallback ladder. **No technique in this document is claimed as implemented,
measured, or enabled by default** unless it is part of the qbin v2.0 baseline
described in `qbin-v2.md` and `neural-ir.md`. Every performance claim requires
`perf-measure.md` evidence.

Normative keywords: **MUST**, **MUST NOT**, **SHOULD**, **SHOULD NOT**, **MAY**.

## 1. Baseline versus extensions

QWAN v2.0 format/runtime baseline (`qbin-v2.md`, `neural-ir.md`):

- Tensor dtypes: `f32`, `f16`, `i8`, `i4`, `i32`, `u8`.
- Quantization: affine per-tensor, per-channel, or per-group for `i8`/`i4`
  with `f32` scales and `i32` zero points; group size 16–1024 power of two.
- Ops: the 23 canonical ops, including `LINEAR`, `ATTENTION`, `QUANTIZE` /
  `DEQUANTIZE`, with documented fusion opportunities (`neural-ir.md` §7).
- Runtime: single-process C++17 + pthreads, graph execution via
  `qwan::runtime`, KV cache via `qwan::runtime::attention::KvCache` (f32,
  contiguous, per-layer/slot), dense/ops/attention kernels (`src/runtime/`).
- Serving/benchmarking surfaces: CLI and `qwan bench` (`cli-stack.md`,
  `cli-commands.md`), with no synthetic result ever labeled as a real model
  measurement.

Everything beyond this baseline is an **extension**. An extension:

- MUST be capability-negotiated (`perf-api.md`), never required to load or run
  a v2.0 `.qbin`;
- MUST have a documented fallback that produces semantics within the
  `neural-ir.md` §8 tolerance;
- MUST report whether it was active in execution metadata;
- MUST NOT alter the deterministic bytes of an existing `.qbin` unless the
  compiler explicitly emits the extension and the format change is versioned
  (unknown optional metadata MUST be ignored by older readers where the format
  allows it).

## 2. Technique catalog

Each technique has an ID, mechanism, primary budget effect, cost, quality
risk, baseline status, and fallback. "Bytes/token" effects refer to the
worksheet in `perf-budget.md`.

### T1 — int8 quantization (qbin v2.0 baseline)

- **Supported forms:** per-tensor, per-channel, per-group `i8`; symmetric or
  asymmetric; zero points mandatory for `i8`.
- **Effect:** 4× smaller than f32, 2× smaller than f16; effective 8.1–9.0 bits
  per parameter with metadata. Keeps high accuracy. Has integer dot-product
  kernels (`quant_matmul_int8_f32`) and int8 activation path.
- **Cost:** dequantization or int8 dot with wider accumulation; scales and zero
  points add cache traffic; may need calibration for quality.
- **Quality risk:** low; must validate against reference tolerance and task
  quality.
- **Fallback:** f16/f32 dense kernels.
- **Baseline:** YES (format + runtime kernels).

### T2 — int4 quantization (qbin v2.0 baseline)

- **Supported forms:** per-tensor, per-channel, per-group `i4` with group size
  16–1024 (power of two); packed two per byte, low nibble = even index; 4-byte
  aligned packed rows.
- **Effect:** 8× smaller than f32, 2× smaller than int8. With group 64:
  effective 5.0 bits/param; group 128: 4.5 bits/param. Primary lever for the
  1000 tok/s single-request budget.
- **Cost:** nibble unpack + scale/zero-point application per group; group size
  trades metadata bytes against scale granularity and kernel complexity.
- **Quality risk:** medium; per-group is usually safer than per-tensor/
  per-channel for small models; must validate.
- **Fallback:** int8 same granularity, or f16.
- **Baseline:** YES (format + `quant_dense` kernels).

### T3 — int3/int2 packing (extension)

- **Mechanism:** packed 3-bit or 2-bit weights, symmetric or affine, with group
  metadata (same power-of-two group convention); sign/magnitude or two's
  complement as defined by the extension profile.
- **Effect:** 2.67× (3-bit) / 4× (2-bit) smaller than int8; effective ~4.0 bits
  (int3 g=64) and ~3.0 bits (int2 g=64) with 8-bit scale+zero per 64 unless a
  smaller metadata format is declared. Enables ~107M / ~160M ideal active
  params at 1000 tok/s (40 GB/s wall).
- **Cost:** bit extraction is more expensive than nibble unpack; kernel
  availability limited; peak throughput may be lower than int4 despite fewer
  bytes. Needs fallback to int4 if unpack cost exceeds bandwidth gain.
- **Quality risk:** high for small models; requires per-group scales and
  evaluation. MUST report quality delta, not only speed.
- **Fallback:** int4 (preferred) then int8 then f16.
- **Baseline:** NO — extension requiring new tensor dtype/scheme encoding or a
  profiled representation; must not corrupt v2.0 descriptors.

### T4 — block floating point (extension)

- **Mechanism:** low-bit mantissa blocks (for example FP4/FP6-like or
  int2/int3 with shared exponent) with per-block scales encoded in a
  deterministic layout; block size/shape fixed by profile (for example 16/32/64
  elements along K).
- **Effect:** similar byte savings to T3 with improved dynamic range; metadata
  bytes per block (`b_eff = mantissa_bits + exponent_bits / block_size`).
- **Cost:** exponent alignment per block; conversion cost; representation must
  be decoded identically across SIMD/igpu paths within tolerance.
- **Quality risk:** medium–high; block size interacts with kernel vector width.
- **Fallback:** int4 per-group g=64/g=128.
- **Baseline:** NO — extension; define a profile ID and profile metadata in the
  perf descriptor (`perf-api.md`).

### T5 — sparsity and MoE active parameters

- **Unstructured/structured sparsity (extension):** pruned weights with mask
  (2:4 or block-sparse). CPU AVX2 lacks hardware 2:4 acceleration; gains come
  only from skipping whole blocks or smaller storage, not from sparse dot
  instructions. Mask + index overhead MUST be counted. Fallback dense.
- **Mixture-of-Experts (MoE):** dense router selects top-k experts per token;
  only routed experts' weights are read. Active params per token =
  shared/expert-common + router + sum(top-k expert params). Total model
  params can be much larger while bytes/token stay near a dense model of the
  active size. Requires token routing, permutation, expert batching, and
  deterministic combine (see `perf-kernels.md` R5).
- **Effect:** reduces `P_active_token` directly (bytes and FLOPs per token).
  For batched/multi-token decode, each token may route differently, so weight
  reads are no longer simply amortized across the batch; group tokens by expert
  to recover reuse.
- **Cost:** router overhead, load imbalance (a hot expert caps throughput),
  expert weights residency (total params may exceed RAM), all-to-all-like
  scatter/gather in memory, variable active set breaks static scheduling.
- **Quality risk:** routing quality and expert collapse; expert dropping/
  capacity policy changes outputs; MUST be deterministic for a fixed seed.
- **Fallback:** dense layer (all experts averaged/merged is a model change, not
  a runtime fallback; runtime fallback is a declared dense model).
- **Baseline:** NO for the runtime graph (v2.0 has no MoE op); storage/compiler
  extension required.

### T6 — early exit / adaptive depth (extension)

- **Mechanism:** per-layer exit classifiers or confidence thresholds let
  easy tokens stop before the final layer. `exit_layers` ≤ `L`; skipped layers
  do not read weights (`P_active_token` drops with executed depth).
- **Effect:** lowers bytes/token and FLOPs for tokens that exit early; output
  distribution changes by design (quality must be validated). Works well with
  continuous batching only if per-sequence exit depths are tracked; a mixed
  batch executes to the max depth used in that step unless sequences are grouped
  by depth or processed with masked paths.
- **Cost:** classifier compute/parameters, training/calibration, branchy
  control flow, batch divergence, and interaction with speculative decoding
  (each draft/verify token may exit differently — verification MUST apply the
  target policy consistently).
- **Quality risk:** medium–high; exit thresholds are quality knobs and MUST be
  reported with the latency result.
- **Fallback:** full depth execution (threshold disabled).
- **Baseline:** NO; requires graph segmentation/extension and runtime support.

### T7 — speculative decoding (extension)

- **Mechanism:** a draft source (smaller draft model, self-speculative head,
  n-gram lookup, or token-tree draft) proposes `k` tokens; the target model
  verifies them in one (or few) forward pass(es), accepting a prefix according
  to the sampling rule. Effective tokens per target weight pass =
  `1 + accepted_tokens`. KV cache MUST support rollback/commit for rejected
  suffixes (`perf-api.md` §6).
- **Effect:** amortizes target weight reads and attention over accepted tokens;
  raises single-request tok/s when `acceptance_rate` is high and draft cost is
  small. Aggregate effect is smaller under batching where weights are already
  shared across requests; it can still reduce per-token target compute if
  multiple tokens are verified in a GEMM-like pass.
- **Cost:** draft compute/memory (if model-based), verification compute for
  rejected tokens, KV copy/rollback, scheduling complexity. Acceptance is
  input-dependent; MUST report `acceptance_rate = accepted_draft_tokens /
  proposed_draft_tokens` and `mean_tokens_per_verify`.
- **Quality risk:** none if implemented exactly (target distribution preserved
  for greedy/seed-controlled sampling within exact/tolerance rules); bugs can
  silently change outputs, so speculative outputs MUST match baseline greedy
  outputs exactly for the same seed and target KV state.
- **Fallback:** disable speculation (`max_draft = 0`); run normal decode.
- **Baseline:** NO.

### T8 — paged KV cache (extension to runtime allocator)

- **Mechanism:** KV storage divided into fixed-size pages (for example 16 or 32
  tokens) per layer/head; page table maps sequence positions to physical
  pages; pages allocated on demand and shared copy-on-write for prefix reuse.
- **Effect:** removes over-allocation and fragmentation, enables continuous
  batching with variable lengths, prefix sharing, and rollback for speculative
  decode. Bandwidth per token is unchanged for dense attention (still reads
  all valid K/V), but capacity efficiency improves and block-local access can
  improve cache behavior if pages are contiguous per sequence. `bytes/token`
  accounting MUST include only valid positions, not capacity padding.
- **Cost:** indirection in attention kernel, page-table metadata, allocator
  bookkeeping, block-size tail waste, more complex eviction.
- **Quality risk:** none if masks/positions are correct; position and mask bugs
  are high-impact.
- **Fallback:** contiguous `KvCache` (`src/runtime/attention/kv_cache.hpp`) with
  over-allocation; default v2.0 path.
- **Baseline:** NO (existing KV cache is contiguous f32 with per-slot lengths).

### T9 — KV cache compression (extension)

- **Mechanism:** store K/V in int8 or int4 (per-token/per-channel scales) or
  other block format; dequantize in attention kernel or compute dot in integer
  domain. Reduces `B_kv_step` and KV memory capacity linearly: int8 = 50%,
  int4 = 25% of f16 traffic. Also scales with context — the dominant cost at
  long context.
- **Cost:** quantization/dequantization overhead in attention, accuracy loss in
  long-context attention, interaction with rotation/outlier handling if any,
  more complex kernels. Per-channel/per-head scales are strongly preferred to
  per-tensor for K/V.
- **Quality risk:** medium; MUST validate long-context and retrieval quality.
- **Fallback:** f16 KV (then f32 baseline); compress only if configured.
- **Baseline:** NO (baseline KV is f32; f16 KV is a straightforward runtime
  option only if declared).

### T10 — prefix caching / prompt cache (extension)

- **Mechanism:** reuse computed KV for shared prompt prefixes (system prompts,
  conversation history, repeated queries) keyed by token IDs, model/bank
  identity, KV format/compression config, and seed/position semantics; paged
  KV with refcounts and LRU eviction.
- **Effect:** reduces **TTFT/prefill** compute and bytes for repeated prefixes;
  does not reduce steady-state decode bytes/token except by making the prompt
  shorter to prefill. If used to skip output generation entirely (exact response
  cache), skipped tokens MUST be classified as cache hits, not neural decode.
- **Cost:** hashing/KV memory, eviction policy, correctness risks if key omits
  normalization/quantization/position/seed, cache pollution.
- **Quality risk:** none when prefix match is exact token-prefix and KV state
  is isomorphic; otherwise invalid. MUST disable across incompatible KV
  compression/dtype/position encodings.
- **Fallback:** recompute prefill; no prefix cache.
- **Baseline:** NO.

### T11 — continuous batching and request scheduling

- **Mechanism:** admission and iteration-level scheduling: prefill chunks and
  decode steps interleaved across requests; batch slots share weight reads per
  step; chunked prefill limits TTFT interference; fairness/priority and
  cancellation.
- **Effect:** aggregate weight bandwidth per token drops roughly by factor
  `N_batch` (plus KV growth with total active tokens), enabling aggregate
  throughput far above single-request tok/s. Does not reduce FLOPs per token;
  makes compute and KV the aggregate ceilings. At batch 1 it is neutral.
- **Cost:** larger working set for KV/activations, more compute per step,
  scheduling latency, potential head-of-line blocking, padding/tail waste if
  lengths differ (mitigate with paged KV and ragged batches).
- **Quality risk:** none for independent requests if deterministic per-request
  seeds/state are preserved; batch-dependent floating-point accumulation order
  may move within `neural-ir.md` §8 tolerance.
- **Fallback:** single-request sequential execution.
- **Baseline:** PARTIAL/NO for request-level continuous batching
  (`qwan::runtime` scheduler schedules graph nodes, not HTTP requests); an
  extension in the serving/engine layer (`perf-api.md` §8).

### T12 — kernel fusion and graph execution optimization

- **Mechanism:** execute legal `neural-ir.md` §7 patterns as fused kernels:
  linear+bias+activation, quantized linear dequant-in-loop, add+norm, attention
  block, elementwise chains, cast+quantize, embedding+scale, softmax+CE.
  Also memory-plan reuse and wave scheduling to keep intermediates in cache.
- **Effect:** removes intermediate DRAM writes/reads and launch overhead;
  largest relative gain for elementwise/norm/activation chains and small
  matmuls; does not reduce weight bytes (the dominant decode term) except by
  avoiding redundant reads. Combined with SIMD and bandwidth-aware dispatch.
- **Cost:** more kernel variants, maintenance, another correctness surface.
- **Quality risk:** none if the fused result stays within `neural-ir.md` §8
  tolerance and rounding/NaN rules hold; fusion MUST NOT reorder reductions or
  change quantization semantics.
- **Fallback:** canonical per-op kernels.
- **Baseline:** YES as optional runtime fusions permitted by `neural-ir.md` §7;
  stored graph remains canonical in v2.0.

### T13 — SIMD/ISA dispatch (baseline runtime capability)

- **Mechanism:** runtime-selected kernels for scalar, SSE2/SSE4, AVX2+FMA,
  AVX-512 (advisory), and ARM NEON; vectorized dot products, nibble unpack,
  online softmax, norm reductions. Defined in `perf-kernels.md`.
- **Effect:** moves compute toward the platform compute ceiling; critical for
  int8/int4 dot and attention. Does not change bytes/token.
- **Cost:** multiple code paths, testing burden, alignment/peeling logic, AVX-512
  frequency effects.
- **Quality risk:** none within tolerance; accumulation order differences are
  allowed only by §8 tolerance, and strict mode (`1e-6`) must be supported.
- **Fallback:** scalar reference kernels (always available).
- **Baseline:** YES as a runtime design requirement; implementation status is
  a Run 1 engine matter (not verified here).

### T14 — iGPU / heterogeneous offload (extension)

- **Mechanism:** offload large GEMMs/prefill, attention blocks, or whole
  dense layers to the integrated GPU through a backend abstraction; weights and
  KV live in shared DRAM (no VRAM) unless small enough to stay resident in
  shared cache. Synchronous or pipelined with CPU.
- **Effect:** adds FP16/int8 compute throughput (analytic 0.4–2 TFLOPS peak,
  effective fraction lower) but **does not add bandwidth**. Only beneficial
  when the operation is compute-bound (prefill, batched GEMM, high active
  params with few bytes) or when it overlaps CPU work without DRAM contention.
  For decode GEMV on a UMA laptop, transfer/sync overhead and shared DRAM
  contention can make iGPU slower than AVX2.
- **Cost:** driver/runtime API (dynamic loading, optional backends), kernel
  implementations, memory sharing/sync, determinism across devices, thermal
  budget shared with CPU, failure handling.
- **Quality risk:** numerical differences within tolerance; different math
  order/rounding; MUST pass the same tolerance gate.
- **Fallback:** CPU backend transparently; no API failure may crash inference.
- **Baseline:** NO; the core requires only C++17 + pthreads and no GPU.
  Optional backend contract is in `perf-kernels.md` §6 and `perf-api.md` §9.

### T15 — retrieval and weights (hybrid answer path)

- **Mechanism:** use the `.qbin` BM25 index/patterns/aliases/evidence layers
  for grounded retrieval or direct pattern answers; use a smaller model for
  the remaining decode. Retrieval does not shrink the neural model on its own,
  but avoids neural decode for answered/abstained/pattern-matched queries.
- **Effect:** can deliver very high apparent throughput on retrieval-covered
  traffic with near-zero neural bytes; reduces the required model size for
  knowledge-heavy tasks. For tokens actually generated by the model, only the
  neural path counts toward decode metrics. TTFT is dominated by retrieval and
  prefill, not decode.
- **Cost:** index memory and query latency, retrieval quality, citation and
  grounding logic, model context length (retrieved text increases prompt
  length/prefill and KV), more complex evaluation.
- **Quality risk:** retrieval/grounding errors; abstention policy; missing the
  evidence. MUST be evaluated separately from model quality.
- **Fallback:** pure neural decode path.
- **Baseline:** retrieval index and query are in v2.0 (`qbin-v2.md` §15,
  `src/qbin/index/`); hybrid serving policy is an extension. Reporting MUST
  separate retrieval tokens/answers from neural decode tokens.

### T16 — latent reasoning / adaptive computation (extension)

- **Mechanism:** perform extra internal computation steps in latent space
  (recurrent loops over hidden state, adaptive iteration count, latent
  deliberation) before emitting a token, or compress reasoning into fewer
  emitted tokens. Reduces **emitted** tokens per answer, not necessarily total
  compute; if loops run per emitted token, bytes/FLOPs per token rise.
- **Effect:** can improve quality per emitted token or reduce decode steps;
  MUST be accounted as compute steps in the workload. It does not reduce weight
  reads below one pass per iteration unless weights stay in cache/locality; on
  a 4–8 MB L3 laptop, repeated loops over the same small weights may gain
  cache hits, whereas large models do not.
- **Cost:** more FLOPs, latency per token, training/calibration, harder
  batching, non-standard graph execution beyond v2.0 ops.
- **Quality risk:** high/unproven; MUST report quality and tokens-per-answer,
  not just token rate.
- **Fallback:** standard layer forward pass.
- **Baseline:** NO.

### T17 — quantization-aware activation/attention kernels (extension)

- **Mechanism:** int8 dynamic activation quantization feeding int8×int8 dot
  for linear layers (the existing `quantized_activation`/`quant_matmul_int8_f32`
  in `src/runtime/dense/quant_dense.hpp` already exposes an int8-activation
  path). Reduces activation conversion cost but weights still dominate decode.
- **Effect:** improves compute throughput for prefill/batched decode; decode
  bandwidth unchanged except activation bytes are smaller/negligible.
- **Cost:** outlier handling, extra quantize/dequantize pass, accuracy.
- **Quality risk:** low–medium; calibrated activation scales preferred.
- **Fallback:** f32 activations with dequantized weights.
- **Baseline:** PARTIAL (API exists in dense kernels; semantics governed by
  `neural-ir.md` §8).

## 3. Composition matrix

Symbols: **++** strong synergy (combined benefit), **+** compatible/neutral
positive, **~** conditional (compatible with care or tuning), **×** conflict /
must not be composed blindly, **?** requires measurement/extension design.

Rows/columns are the main composable techniques. The diagonal is not repeated.

| | vs T2 int4 | T3 int2/3 | T5 MoE | T6 early exit | T7 spec decode | T8/9 paged+KV comp | T10 prefix | T11 batching | T12/13 fusion+SIMD | T14 iGPU | T15 retrieval | T16 latent |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **T1 int8** | + (baseline rung; int8 fallback for harder tensors) | ~ (per-layer mixed precision allowed if descriptor per tensor) | + (experts can be int8) | + | + (draft int4, target int8) | + (KV int8 independent) | + | + | ++ (int8 dot path) | + | + | ~ |
| **T2 int4** | — | ~ (extension replaces format; fallback to int4) | + (experts int4) | + | ++ (int4 target amortization) | + | + | + (weight amortization) | ++ (unpack+dot fusion) | ~ (unpack on CPU, GEMM on GPU) | + | ~ |
| **T3 int2/3** | ~ | — | ~ (per-expert format) | + | ++ (fewer bytes per verified token) | + | + | + | ? (unpack cost may erase gain) | ~ (needs backend support) | + | ~ |
| **T4 block-fp** | ~ | ~ | ~ | + | ++ | + | + | + | ? | ~ (FP16-friendly on GPU) | + | ~ |
| **T5 MoE** | + | ~ | — | ~ (depth and routing interact) | ~ (draft/target routing divergence; verify exact target route) | + (expert KV separate) | ~ (prefix must include routing state? only hidden/KV per layer enough) | ~ (expert load imbalance across batch) | ++ (grouped expert GEMM) | + (expert GEMM compute-bound) | + | ~ |
| **T6 early exit** | + | + | ~ | — | ~ (draft and target must agree on exit policy; verify uses target) | + | + | ~ (mixed exit depths diverge; group by depth) | + | ~ | + | ~ |
| **T7 spec decode** | + | ++ | ~ | ~ | — | ++ (paged KV rollback; KV comp compatible if rollback copies blocks) | + | ~ (less gain when batching already amortizes; verification compute scales) | ++ (multi-token verify GEMM) | + | + (retrieval drafts/answers can seed) | ~ |
| **T8 paged KV** | + | + | + | + | ++ (needs COW/rollback) | — | ++ (prefix sharing via pages) | ++ (variable lengths, no over-allocation) | + | + | + | + |
| **T9 KV compression** | + | + | + | + | ~ (rejected suffix rollback must restore compressed blocks) | ++ with T8 | ~ (prefix key includes KV format) | + (KV bandwidth dominates high batch/context) | + (dequant in attention) |  | + (long retrieved context) | ~ |
| **T10 prefix cache** | + | + | + | + | + (accepts shared prefix KV) | ++ | — | + (prefix sharing across batch) | + | + | + | + |
| **T11 continuous batching** | + | + | ~ (route imbalance) | ~ (depth divergence) | ~ (verification compute; scheduling) | ++ (KV capacity/bandwidth dominates) | + | — | + (bigger GEMMs) | ++ (amortizes GPU launch/sync) | + | ~ |
| **T12/13 fusion+SIMD** | ++ | + | ++ | + | ++ | + | + | + | — | ~ (separate kernel implementation) | + | + |
| **T14 iGPU offload** | ~ | ~ | + | ~ | ~ | ~ | + | ++ (batched GEMM compute-bound) | ~ (must mirror kernels/tolerance) | — | + | ~ |
| **T15 retrieval** | + | + | + | + | + | + (retrieved context grows KV; KV comp helps) | + (shared system prompts) | + | + | + | — | + |
| **T16 latent reasoning** | + | + | ~ | ~ | ~ | ~ (loops reuse KV shape but add steps) | + | ~ | + | ? | + | — |

### 3.1 Key conflict and synergy explanations (normative)

1. **Quantization × kernel path (T1/T2/T3 × T12/T13/T14):** a storage format is
   only useful if a kernel can consume it at bandwidth speed. int2/int3 without
   an unpack-efficient AVX2/int8 path can be slower than int4 despite fewer
   bytes. Every quantization profile MUST declare a kernel capability mapping
   (`perf-kernels.md` §5) and a fallback bit width.
2. **Speculative decode × KV cache (T7 × T8/T9):** proposals append candidate
   KV; rejection requires restoring the KV length (and any compressed blocks)
   to the accepted prefix. Paged KV with copy-on-write/rollback is the clean
   mechanism. With contiguous KV, only truncation at token boundaries is safe;
   compressed KV blocks that straddle the accepted boundary MUST be
   re-encoded or copied. Acceptance rate MUST be reported.
3. **Speculative decode × batching (T7 × T11):** continuous batching already
   amortizes weight reads across requests, so the bandwidth benefit of
   speculation shrinks at high batch; verification adds compute proportionally
   to proposed tokens. Use speculation primarily for low-concurrency /
   latency-sensitive paths, or when the draft cost is negligible.
4. **MoE × batching (T5 × T11):** tokens in a batch route to different
   experts, so weight reads are not fully shared. Grouping tokens by expert
   recovers GEMM reuse but introduces permutation/gather/scatter overhead and
   load imbalance; hot experts become the aggregate bottleneck. Capacity
   reservations and deterministic token drops/overflow policy MUST be
   explicit.
5. **Early exit × batching/speculation (T6 × T11/T7):** mixed exit depth in a
   batch causes divergence; either bucket by depth or execute to the max depth
   and waste work. Speculative verification MUST apply the target's exit
   policy to candidate tokens; a draft that exits earlier is only a proposal.
6. **KV compression × prefix cache × paged KV (T9 × T10 × T8):** all three are
   compatible and synergistic at long context/high concurrency, but the cache
   key MUST include bank identity, model/position semantics, KV layout, block
   size, compression format, quantization parameters, and relevant seed/config.
   Mixing incompatible KV representations is a correctness bug.
7. **iGPU offload × bandwidth bound (T14 × decode):** offload does not create
   bandwidth on UMA hardware. It may help prefill or batched compute-bound GEMM
   but can hurt decode via synchronization and DRAM contention. Offload policy
   MUST be measurement-driven with a CPU fallback and explicit device-id in
   reports.
8. **Retrieval / latent reasoning × throughput accounting (T15/T16):** these
   change what a "token" costs or what counts as a token. Reports MUST separate
   neural decode tokens, prompt/prefill tokens, retrieval answers, cached
   tokens, draft-rejected tokens, and latent-internal steps. Counting
   retrieval-served answers as 30k tok/s neural decode is prohibited.
9. **Quantization × quality (all T1–T4):** performance budgets push toward
   lower bits, but quality is a gate. `perf-measure.md` requires the correctness
   gate and any task-level quality check before a lower-bit profile may be the
   default; per-layer mixed precision (harder tensors at int8/f16) is
   preferable to global bit reduction.
10. **Fusion × format (T12 × qbin):** stored graph remains canonical in v2.0;
    fusion is runtime-recognized. A fused kernel MUST preserve `neural-ir.md`
    §8 rounding/reduction rules and MUST fall back to canonical ops if a shape
    or dtype does not match.

## 4. Recommended baseline stack and profiles

The stack is selected by profile; profiles are configuration/extension
compositions, not new format versions. A runtime MUST always be able to run
the v2.0 baseline P0.

### 4.1 P0 — baseline portable stack (default, v2.0 only)

- Dense canonical graph; int8/int4 weights as emitted in `.qbin` (per-group
  g=64 preferred for int4; per-channel/per-group for int8).
- Scalar/SSE2 fallback with AVX2+FMA fast path when available; fused
  linear+bias+activation and add+norm where legal; online-softmax attention.
- Contiguous f32 KV cache (existing `KvCache`); single-request decode; graph
  execution with existing executor/scheduler.
- No extension required; works with any v2.0 bank.
- **Use when:** portability, correctness baseline, fallback for all profiles.

### 4.2 P1 — 1000 tok/s single-request profile

Reference composition (subject to `perf-budget.md` gates, not a guarantee):

- Model shape ≤ ~28–50M active parameters (Model B class), int4 per-group
  g=64 (or g=128 where quality permits), reduced vocabulary/head where quality
  permits, GQA.
- Fused quantized GEMV + activation; AVX2+FMA kernels; online-softmax attention
  with GQA K/V reuse; 14–20 MB weights/token budget.
- Context target ≤1024–2048; optionally KV int8 (extension) for longer context.
- Single request, greedy/seed-controlled, 1–2 threads; no iGPU dependency.
- Optional T7 speculative decode only if a cheap draft is available and
  measured acceptance raises effective tok/s; otherwise off.
- **Fallback:** int8 weights, smaller context, then P0 (throughput degrades
  honestly and is reported).

### 4.3 P2 — 30,000 tok/s aggregate profile

Reference composition (subject to `perf-budget.md` §5.3 gates):

- Micro-model profile: ≤ ~3–4M active params CPU-only (Model C class) or
  ≤ ~10–20M with iGPU compute offload; int4 g=64 or int3/int2 with quality
  validation; potentially retrieval/pattern fast path for covered requests
  (reported separately).
- Continuous batching with ≥32 concurrent requests; paged KV; KV int8/int4
  (extension) and/or very short context (≤128–512) with deep GQA/small layers;
  prefix cache for shared system prompts.
- Fused/grouped kernels; bandwidth-aware dispatch; iGPU offload only for
  compute-bound prefill/batched GEMM with CPU fallback.
- **Fallback:** reduce concurrency, raise context/precision, or fall back to
  P1 sequential service; report achieved aggregate and bottleneck.

### 4.4 P3 — quality-first profile

- Larger dense model (up to available RAM/bandwidth, e.g. Model A/D class)
  with int4 g=64/int8 mixed layers, speculation for latency, KV compression
  for long context, prefix cache, retrieval for knowledge. Explicitly trades
  single-request tok/s for quality; should not be advertised against the
  1000 tok/s gate.

### 4.5 Profile selection rules

1. Start from P0 capability set actually detected at runtime (ISA, optional
   extensions, backend availability).
2. Apply requested profile only if all required extensions are negotiated and
   validated; otherwise downgrade one capability at a time and record the
   downgrade in the execution/report metadata.
3. Never enable a lossy extension (T3/T4/T6/T9/T16) by default without explicit
   configuration or a validated model profile; never hide a downgrade.
4. All profiles MUST pass the correctness gate and emit the same perf counters
   (`perf-api.md`) so results are comparable.

## 5. Fallback ladder

Ordered from most aggressive to always-available. A failure at any rung logs
the reason and continues; inference MUST NOT abort because an optional
optimization is unavailable.

| Rung | Stack | Trigger to drop to next |
|---:|---|---|
| 1 | Profile extensions (MoE/early exit/spec decode + KV comp + paged + iGPU) | Unsupported extension, validation failure, memory pressure, accuracy gate failure |
| 2 | int2/int3/block-fp quantized kernels | No kernel for ISA/format, throughput not better than int4, quality gate failure |
| 3 | int4 per-group fused SIMD (+ KV int8) | Kernel unavailable or error; fallback to int8 |
| 4 | int8/int4 canonical ops, contiguous KV | Fusion pattern mismatch/tolerance failure; disabled by config |
| 5 | f16/f32 reference kernels, contiguous f32 KV | Always available; must produce reference-compatible output |
| 6 | Retrieval/pattern-only answer or explicit abstention | Model cannot load/execute; reported as non-neural token class |

Fallback rules:

- A fallback MUST preserve `neural-ir.md` §8 semantics to the extent required
  for the output to be valid; if a lossy technique is skipped, output may even
  improve in accuracy (allowed), but must still be reported as the rung used.
- Errors in optimized kernels MUST be detected and fall back only when the
  operation is not partially mutated; otherwise execution fails cleanly
  (`perf-api.md` status codes), never returns silently corrupted output.
- Performance reports MUST include the rung/profile/kernel set and any
  downgrades that occurred during the run.

## 6. Composition evaluation procedure

Before adopting a composition for a declared profile:

1. Write the budget worksheet per `perf-budget.md` for each rung and for the
   composed stack; verify byte, compute, and memory gates.
2. Check the compatibility matrix for every pair; resolve **~** pairs with an
   explicit policy and **×** pairs by removing one technique.
3. Implement/validate kernels and fallbacks (`perf-kernels.md`,
   `perf-api.md`); verify correctness against the reference tolerance.
4. Measure per `perf-measure.md` with the full stack and with each major
   technique ablated (at least quantization, fusion/SIMD, KV change, batching,
   speculative) to attribute gains and detect regressions.
5. Record the chosen profile, fallbacks, quality checks, and raw samples. Do
   not combine incompatible or unmeasured claims into a headline number.
