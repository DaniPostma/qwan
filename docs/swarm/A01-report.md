# A01 Report — Performance Architecture / Spec (Run 3)

Owner: A01 (PERF ARCHITECT / SPEC). Scope: Run 3 performance specification set
under `docs/spec/perf-*.md` and this report.

## Verification and constraints

- **Inspection-only.** No compile, build, run, test, check, lint, or git
  command was executed in this pass. All verification was by reading existing
  repository files and the newly written specs.
- **Writes limited to:** `docs/spec/perf-budget.md`,
  `docs/spec/perf-stack.md`, `docs/spec/perf-measure.md`,
  `docs/spec/perf-kernels.md`, `docs/spec/perf-api.md`, and this report
  (overwriting the previous Run 2 A01 report). No source, header, CLI, config,
  build, or other agent path was modified.
- **No third-party AI / external inference dependency** was added. Specs
  restate the existing no-external-inference constraint and introduce no
  network-fetched models, runtime SDKs, or hosted calls.
- **No stub or placeholder handlers.** All specs are complete
  normative documents; no runtime code was authored for them in this pass.
- **No measurements claimed.** Every numeric throughput/efficiency example is
  an analytical design value labeled as such; measured claims are explicitly
  deferred to `perf-measure.md` execution by humans/CI.

## Shipped specifications

| File | Contents |
|---|---|
| `docs/spec/perf-budget.md` | $100-class 2019 dual-core i3/Ryzen3 laptop envelope (AVX2, UHD620/Vega8 1–2 TFLOPS FP16 class, 4–8 GB shared, ~30–40 GB/s wall, thermal/battery/no VRAM); derivation `tok/s = bandwidth / (active_params × bits/8)`; 1000 tok/s at 40 GB/s ⇒ 40 MB/token ⇒ 80M active params at 4-bit / 160M at 2-bit (plus 3-bit, 8-bit, 16-bit rows); active-parameter allowance table; compute ceiling and KV accounting; per-layer parameter/bandwidth accounting tables for reference Models A/B/C/D; context-sweep decode tables; budget worksheet equations and worked example; acceptance gates G0–G3 for 1000 tok/s single request and 30,000 tok/s aggregate; honest limitations. |
| `docs/spec/perf-stack.md` | Technique catalog T1–T17 (int8, int4, int2/3, block-fp, sparsity/MoE, early exit, speculative decode, paged KV, KV compression, prefix cache, continuous batching, fusion/SIMD, iGPU offload, retrieval vs weights, latent reasoning, int8 activation path); baseline-vs-extension rules tied to qbin v2.0/neural-ir; full compatibility/composition matrix with synergy/conflict markers and normative explanations; recommended profiles P0 baseline, P1 1000 tok/s, P2 30k aggregate, P3 quality-first; ordered fallback ladder; composition evaluation procedure. |
| `docs/spec/perf-measure.md` | Written measurement methodology (not executed): metric definitions (prefill/decode/e2e/aggregate tok/s, TTFT, ITL, p50/p90/p95/p99, bytes/token, active params, cache hits, acceptance rate, tokens per verify, memory, thermal/energy); token-class separation; deterministic seed derivation; warmup and iteration minimums; hardware/OS/compiler/bank environment reporting; statistical method (linear-interpolation percentiles matching CLI `LatencyStats`, stdev/CV, bootstrap 95% CIs, repetitions, outlier/invalidation rules); harness contract for `qwan bench` + native perf adapter; correctness gate; acceptance gates M0–M7; complete `qwan-bench-v1` JSON extension and Markdown publication template. |
| `docs/spec/perf-kernels.md` | CPU feature matrix (portable scalar, SSE2/SSE4, AVX2+FMA reference fast path, advisory AVX-512/VNNI, NEON, advisory SVE) with dispatch requirements and overflow/tail/f16 rules; layout constraints from qbin v2.0 (int4 nibble packing, 64-byte alignment, row-stride caveats), runtime repacking, cache blocking guidelines; fusion recipes R1–R7 (linear+bias+act, residual add+norm, quantized matmul dequant/zero-point handling, attention forward/backward with GQA/online softmax/paged KV/compressed KV, MoE dispatch, elementwise/norm/softmax/cast combinations, legality checklist); kernel-selection hint precedence and `KernelHints`; optional iGPU compute-backend abstraction, descriptors, limited-data rules, dispatch/fallback; bandwidth-aware roofline dispatch rules; ordered fallback and error semantics. |
| `docs/spec/perf-api.md` | Shared C++17 contracts in `qwan::perf`: status/identifiers; quantization profiles including baseline i8/i4 exact mapping and extension formats (`Int3`, `Int2`, `BlockFP`), byte layout, validation/dequant/quant helpers; sparse and MoE routing/execution/accounting; KV cache extension (`KvCacheExt`, paged/compressed config, rollback/truncate/fork, prefix cache key/stats) layered over existing `KvCache`; speculative decode (`DraftProvider`, `SpeculativeDecoder`, equivalence/KV/metrics rules); early-exit controller; request-level `EngineScheduler` continuous batching contracts; kernel/backend contracts (`CpuFeatures`, `KernelHints`, `KernelCapability`, `KernelProvider`, `KernelSelector`, `ComputeBackend`, `ComputeKernelDesc`, capability snapshot); deterministic `perf.descriptor` TLV in qbin `Meta` and compiler→qbin→runtime→report flow; runtime-derived fallback metadata; `ExecutionTrace`, counters, report builder, native harness; Run 1/Run 2 integration boundary tables, compatibility/versioning, conformance requirements. |
| `docs/swarm/A01-report.md` | This report. |

## Key decisions

1. **Design wall fixed at 40 GB/s with explicit efficiency `eta`.** The 1000
   tok/s derivation is stated as an ideal ceiling (`B_token = 40 MB/token`);
   acceptance reporting separates budget-form gates from measured gates and
   requires effective bits (metadata included), active params, context, and
   efficiency basis. Realistic sustained bandwidth and thermal throttling are
   called out rather than assumed away.
2. **KV and compute are first-class second gates.** The budget spec adds KV
   read traffic (linear in layers/context/concurrency) and a compute ceiling
   (~35–60 GFLOP/s CPU planning band, int8/int4/int8-dot caveats). The 1000
   tok/s reference profile (Model B, ~28.3M active params at int4 g=64, context
   ≤1024) fits memory and compute; the 30k aggregate gate is explicitly
   restricted to a declared micro-model profile (~3–4M active CPU-only, higher
   with iGPU offload) because 80M active params at 30k tok/s would require
   ~4.8 TFLOP/s, beyond this hardware class.
3. **qbin v2.0 baseline is never broken.** Baseline formats/ops/cache stay
   f32/f16/i8/i4 + 23 canonical ops + contiguous f32 KV. int2/int3/block-fp,
   MoE, early exit, spec decode, paged/compressed KV, prefix cache, continuous
   batching, and iGPU offload are capability-negotiated extensions with
   documented fallbacks. Baseline int4 accounting uses qbin's mandatory
   scale+zero-point metadata (g=64 ⇒ 5.0 effective bits; g=128 ⇒ 4.5).
4. **Advisory perf metadata lives in `Meta`.** `perf.descriptor` is a
   deterministic, sorted, CRC-protected TLV blob stored as an optional
   `bytes` `Meta` value (unknown `Meta` keys are ignored by v2.0 readers).
   It is advisory only; tensor/graph descriptors remain authoritative. No new
   mandatory section IDs are claimed; future extension sections require a
   `qbin-v2.md` revision.
5. **Measurement matches existing CLI bench contracts.** The report schema is
   an additive `perf` block on `qwan-bench-v1`; percentiles match the existing
   `LatencyStats` linear interpolation; seed derivation matches the existing
   `blake2b(base_seed:suite:case_id)` scheme; `demo-local-synthetic` remains
   prohibited from being presented as model measurement.
6. **Fallback is always safe and observable.** Every optimization has a
   canonical/reference fallback; no partial-write reuse; fallbacks and
   downgrades are counted and reported with kernel/backend ids; selection is
   deterministic for fixed capabilities/hints/shapes.
7. **No fabricated performance or device support.** Spec templates fill
   fields with `null` + reasons when sensors/backends are absent; no GPU
   requirement is introduced; outputs are labeled `measured`, `analytical`,
   or `synthetic`.

## Integration notes

- **Run 1 engine paths (not modified):** the perf interfaces are designed as
  additive adapters over existing `qwan::runtime`, `qwan::dense`,
  `qwan::runtime::attention::KvCache`, `qwan::runtime::loader`, and
  `qbin::tensors` contracts. Suggested landing paths are `include/qwan/perf/`,
  `src/runtime/perf/`; owner agents must add them outside Run 2's frozen Run 1
  core rules or via a recorded integration authorization.
- **Run 2 CLI paths (not modified):** `cli/src/commands/bench/*` should consume
  the native perf JSON (`qwan-bench-v1` + additive `perf` block) and keep its
  existing synthetic suite labeled `demo-local-synthetic`; native capability
  gaps must return backend-unsupported diagnostics, never demo numbers.
  `qwan doctor` can surface capability/extension availability read-only.
- **Compiler/qbin writer:** may optionally emit `perf.descriptor`; must be
  byte-deterministic and never change required feature bits or canonical graph
  ops. Absence must remain a valid bank.
- **Reference models in specs are analytical shapes**, not trained artifacts;
  benchmark fixtures should construct explicit tiny models (or a declared
  configured model) and record identity/CRC in reports.
- **Cross-spec consistency:** `perf-budget.md` defines hardware/worksheet/gates;
  `perf-stack.md` maps techniques to profiles/fallbacks; `perf-kernels.md`
  defines execution recipes; `perf-api.md` gives C++/metadata contracts;
  `perf-measure.md` defines validation/reporting. Threshold changes require
  coordinated updates across all five.

## Open risks

1. **Unmeasured targets.** No code was built or benchmarked, so all 1000/30k
   numbers are analytical and the reference kernel/Run 1 runtime performance
   is unknown. The 1000 tok/s gate is tight (Model B needs ~72 GFLOP/s effective
   and ≥~0.69 memory efficiency at 30 GB/s wall including overhead); 30k
   aggregate is compute-bound at the edge even for the micro-profile and likely
   needs iGPU/int8 dot or an even smaller active set.
2. **qbin v2.0 lacks first-class int2/int3/block-fp, MoE, early-exit, paged/
   compressed KV, prefix cache, and request scheduler.** They are specified as
   extensions with fallbacks, not as available baseline features. Implementing
   them requires format/runtime ownership decisions and a `qbin-v2.md` revision
   for any on-disk representation beyond `Meta` advisory bytes.
3. **Optional iGPU backends are platform-specific and not implemented or
   validated here.** Dynamic loading, UMA sharing, driver availability,
   determinism across devices, thermal contention, and packaging policy remain
   open integration items. iGPU does not add bandwidth and may not help decode.
4. **KV bandwidth at scale.** The spec shows 30k aggregate with context ≥512
   can exceed 40 GB/s from KV alone; real deployments need short/compressed KV
   and/or much smaller profiles. This may make 30k aggregate unrealistic for
   general long-context chat on the reference laptop.
5. **Thermal/battery and sensor portability.** Sysfs/RAPL availability varies
   across Linux kernels and AMD systems; Windows/macOS capture paths are
   specified only in the abstract (platform equivalents) and may report
   `null`. Acceptance requires thermal/clock evidence; missing sensors limit
   claims rather than being faked.
6. **Metadata encoding details.** The `perf.descriptor` TLV is specified in
   `perf-api.md`; the qbin reader's treatment of unknown `Meta` keys (ignore)
   and the 64 KB/Meta string-pool bounds need implementation tests. If an
   integrator prefers a future non-required section, `qbin-v2.md` must assign
   the ID and update validation.
7. **Benchmark fixture availability.** Real model banks of the Model B/C shapes
   are not present/verified in the repo; actual native harness implementation
   and a human/CI measurement pass are required before any target is claimed.
8. **Cross-agent ownership.** `perf-api.md` touches future interfaces across
   compiler, runtime kernels, loader/executor, CLI bench, and packaging. The
   integrator must assign implementation ownership and update `claims.md` /
   `coordination.md`; Run 3 A01 did not edit those ledgers.
