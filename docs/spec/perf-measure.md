# QWAN Performance Measurement Methodology

Status: **normative specification** (written, not executed) (Run 3).
Companion to `perf-budget.md`, `perf-stack.md`, `perf-kernels.md`, and
`perf-api.md`.

This document defines how QWAN performance is measured, what must be reported,
and when a claim is valid. It is a methodology specification: **no benchmark
was run, no timing was collected, and no numeric result is claimed here.**
Results produced under this methodology are measurements and MUST be
distinguishable from analytical budgets and from synthetic/demo workloads.

Normative keywords: **MUST**, **MUST NOT**, **SHOULD**, **SHOULD NOT**, **MAY**.

Authorities:

- `qbin-v2.md` — bank identity, checksums, tensor/quant metadata.
- `neural-ir.md` §8 — correctness tolerance for optimized kernels.
- `perf-budget.md` — hardware envelope, worksheet, acceptance gates.
- `cli-stack.md` §11 and `cli-commands.md` §11.2 — CLI budgets and
  `qwan bench` command contract.
- `cli-output.md` — human/plain/JSON output contracts.

---

## 1. Principles

1. **Measure, do not infer.** Analytical values from `perf-budget.md` are
   labeled `modeled` or `analytical`; they can never be reported as
   `measured`. Only the harness output with retained raw samples is measured.
2. **One variable at a time.** Model bank (CRC32C), quantization, weights,
   tokenizer, seed, context, batch, concurrency, threads, BACKEND, ISA
   selection, compiler/build flags, and environment are recorded for every
   run; comparisons change only the intended variable.
3. **Warm and steady state are separated.** Cold load, first-token/TTFT, and
   steady-state decode are reported separately; setup is excluded from decode
   timing and included/identified in end-to-end timing.
4. **All samples are retained.** Raw per-iteration/per-token samples are kept
   in the report (or referenced by a content digest) so summaries can be
   audited. Outliers are not silently dropped.
5. **Token classes are separated.** Neural prefill, neural decode, accepted
   speculative tokens, draft-rejected tokens, prefix-cache hits, retrieval/
   pattern answers, and latent/internal steps are counted separately.
6. **Synthetic is never model performance.** The demo/local synthetic
   workloads in `cli/src/commands/bench/suites.py` carry the
   `demo-local-synthetic` backend label; they validate harness plumbing only
   and MUST NOT appear as a model/hardware benchmark or be mixed with native
   measurements.
7. **Honest failure.** Failed, skipped, timed-out, thermal-throttled, or
   memory-swapping runs are reported with status and cause; they are not
   dropped or extrapolated.

---

## 2. Metric definitions

All latency metrics are in milliseconds (ms) unless stated; throughput is in
tokens per second (tok/s); bytes are decimal or binary as labeled (MiB = 2^20).

### 2.1 Request and token classes

| Term | Definition |
|---|---|
| `prompt_tokens` | Token IDs fed to prefill, including chat template/specials, excluding padding. |
| `output_tokens` | New token IDs emitted by the model (including EOS if emitted and counted in the stream; the report states whether EOS is counted). |
| `prefill_tokens` | Prompt tokens processed in prefill (chunked prefill sums chunks). |
| `decode_tokens` | Output tokens produced by autoregressive decode in the measured window, excluding cached/retrieval answers. For a window of `N` emitted tokens after the first, there are `N-1` inter-token intervals. |
| `draft_proposed` | Speculative draft tokens proposed (not output tokens). |
| `draft_accepted` | Draft tokens accepted by verification (included in `output_tokens`; rejected tokens excluded). |
| `cached_tokens` | Output tokens served without neural decode from an exact/prefix cache (reported separately). |
| `retrieval_tokens` | Tokens/answers produced by retrieval/pattern path without running the neural graph (separate class). |
| `latent_steps` | Internal latent-reasoning iterations not emitted as tokens (separate counter). |

### 2.2 Throughput

```text
prefill_tok_per_s = prefill_tokens / prefill_seconds
decode_tok_per_s  = decode_tokens / decode_window_seconds
                    where decode_window_seconds is the elapsed time between
                    the first emitted token boundary and the last in the
                    measured steady-state window (excludes TTFT and prefill)
e2e_tok_per_s     = output_tokens / end_to_end_seconds
                    end_to_end_seconds = request_accept -> last token observed
aggregate_tok_per_s = sum(decode_tokens over all requests in steady window)
                      / steady_window_seconds
```

- For single-request reporting, **both** `decode_tok_per_s` (steady-state) and
  `e2e_tok_per_s` MUST be reported; a headline "tok/s" without specifying which
  is ambiguous and SHOULD be rejected.
- `prefill_tok_per_s` is the total prompt tokens divided by prefill duration;
  with chunked prefill under batching it is reported per request and in
  aggregate as prompt tokens processed per second.
- For **aggregate**, the report MUST state concurrency `N_requests`, number of
  active batch slots, arrival pattern (closed-loop N concurrent vs open-loop
  rate), steady-state window start/end, and token class breakdown. Tokens from
  cached/retrieval paths MUST be excluded from `aggregate_tok_per_s` or shown
  in a clearly separate field; default is exclude.
- Effective tokens per speculative verify pass:

```text
acceptance_rate = draft_accepted / draft_proposed          (if proposed > 0)
mean_tokens_per_verify = (verified_steps + draft_accepted) / verified_steps
```

  where `verified_steps` counts target verification steps. `acceptance_rate`
  is undefined/null when speculation is off.

### 2.3 Latency

| Metric | Definition |
|---|---|
| `TTFT_ms` | Time from request acceptance timestamp to the first output token being available to the consumer. Report `engine_ttft_ms` (from execution start after tokenization) and `e2e_ttft_ms` (from request accept including tokenization/queueing) when both exist; at minimum `e2e_ttft_ms`. |
| `ITL_ms` | Inter-token latency: elapsed time between consecutive emitted output tokens during decode. For a decode of `N` output tokens, there are `N-1` ITL samples (exclude the first-token boundary from ITL, or include it as TTFT; state the choice, default exclude). |
| `latency_ms` | Per-request end-to-end latency (accept -> last token) for non-streaming or completed streaming requests. |
| `prefill_ms` | Duration of prompt processing (prefill), separately from TTFT queue and tokenization. |
| `p50`, `p90`, `p95`, `p99` | Percentiles of the sample set using the linear-interpolation definition in §5.1. |
| `throughput_window` | For aggregate tests, the steady-state interval after warmup/drain exclusion; MUST be ≥30 s per `perf-budget.md` G2b or report the shorter window. |

Latency percentiles MUST be computed over samples (per-request latency, TTFT,
or per-token ITL) and labeled with the sample count and which metric they
describe. A p95 TTFT is not a p95 ITL.

### 2.4 Bandwidth and active parameters

```text
active_param_count = sum of parameter elements whose stored weights are read
                     (or expressed as coefficients with non-zero weights) by
                     the executed graph for one token, after MoE routing and
                     early exit, excluding non-weight metadata
total_param_count  = all parameters stored in the bank
```

- `active_param_count` MUST be reported alongside `total_param_count` and the
  accounting basis: `declared` (from perf metadata/compiler), `derived` (from
  executed graph trace + tensor descriptors), or `estimated` (documented
  heuristic). Declared and derived MAY be compared; discrepancies >5% MUST be
  explained.
- `bytes_per_token` (a.k.a. bandwidth bytes/token):

```text
modeled_bytes_per_token = (active_weight_bytes + kv_bytes_read
                           + activation_bytes_read_written + other_reads)
                          / tokens_counted
```

  Every term is reported in a breakdown. `modeled` means computed from the
  executed shape/quant/KV/context accounting; `measured` means obtained from
  hardware/firmware counters or an OS-visible accounting source. When only one
  is available, label it; do not present modeled as measured.
- `achieved_bandwidth_gbs = bytes_transferred / seconds` for the measured
  window; report as `modeled` if derived from `bytes_per_token`, or `measured`
  if from a counter, and state which. Effective DRAM utilization is
  `achieved_bandwidth_gbs / B_wall` where `B_wall` is documented.
- `kv_bytes_per_token` and `kv_capacity_bytes` MUST be reported separately from
  weight bytes, with context length, KV dtype/compression, layers, KV heads,
  and batch/concurrency.
- Optional hardware counters (Linux `perf` events such as cycles,
  instructions, cache misses, or platform energy counters) are best-effort and
  NOT required for portability; if collected, name the event source and record
  permission/failure. `qwan` MUST NOT require elevated privileges to run.

### 2.5 Cache and speculative metrics

| Metric | Formula / note |
|---|---|
| `prefix_cache_hit_tokens` / `prefix_cache_total_tokens` | Tokens whose prefill KV was reused from prefix cache; report count and ratio. |
| `prefix_cache_hit_ratio` | `prefix_cache_hit_tokens / prefix_cache_total_prompt_tokens`; also report per-request hit/miss counts. |
| `retrieval_hit_ratio` | Fraction of requests answered/grounded via retrieval or pattern path (report definition). |
| `acceptance_rate` | `draft_accepted / draft_proposed` (§2.2). |
| `mean_tokens_per_verify` | (§2.2). |
| `draft_rejected_tokens` | Proposed minus accepted; excluded from output and decode counts. |
| `fallback_count` | Count of kernel/backend/profile downgrades during the run (`perf-api.md` counters). |

### 2.6 Memory

| Metric | Definition | Source examples |
|---|---|---|
| `rss_peak_bytes` | Peak resident set size of the QWAN runtime process during the run | `/proc/self/status` `VmHWM` (Linux), `getrusage` `ru_maxrss` (fallback), platform equivalent |
| `rss_baseline_bytes` | RSS before first request (after model load) | `/proc/self/status` `VmRSS` |
| `mmap_resident_bytes` | Resident pages of the memory-mapped `.qbin` (approximate; distinguish shared/private) | `/proc/self/smaps_rollup` `Rss`/`Shared_Clean` or platform equivalent |
| `kv_allocated_bytes` / `kv_used_bytes` | KV cache capacity vs active token storage | runtime allocator counters |
| `workspace_peak_bytes` | Activation arena/workspace high-water mark | runtime memory planner |
| `model_bytes_on_disk` / `model_bytes_resident` | Bank file size vs bytes resident (warm) | file stat + mmap residency |
| `swap_in_bytes` / major page faults (Linux) | Any non-zero indicates memory pressure; run invalid if sustained | `/proc/self/stat`, `/proc/vmstat` (system) |
| `shared_gpu_bytes` | iGPU/shared memory carve-out if offload used | platform/backend query, optional |

If a source is unavailable, the field is `null` with a reason string; it is not
estimated silently. System-level memory (`MemAvailable`, swap use) SHOULD be
snapshotted before/after the run.

### 2.7 Thermal, clock, and energy

| Metric | Definition | Source (best effort, degrade gracefully) |
|---|---|---|
| `cpu_temp_c` samples | Package/core temperature during run at sampling interval | Linux thermal zones `/sys/class/thermal/thermal_zone*/temp`, `hwmon` `temp*_input`; Windows/macOS platform equivalents if available |
| `cpu_freq_mhz` samples | Effective CPU frequency (all cores average or per-core) | Linux `cpufreq` `/sys/devices/system/cpu/cpu*/cpufreq/scaling_cur_freq`; `cpuinfo` fallback |
| `throttle_events` | Count/ratio of samples with thermal/power throttling flags or frequency below threshold | Linux `thermal_throttle` counters, `scaling_cur_freq` vs max, platform tools if present |
| `package_power_w` | Package power samples, if exposed | Linux RAPL `/sys/class/powercap/intel-rapl:*/energy_uj` deltas or `powercap`; unavailable on many AMD systems |
| `energy_j` | Integrated energy over the measurement window = sum of RAPL domain energy deltas (or battery delta if configured and documented) | derived; label source and domain |
| `governor` / `power_profile` | CPU frequency governor and platform power mode | `/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor`, OS power mode |
| `on_ac_power` / battery percent | Power source state | `/sys/class/power_supply/*/online`, `capacity`; optional on other OS |
| `ambient_temp_c` | Optional, if measured by the tester | manual/sensor; mark as optional |

Sampling interval: 100 ms default (configurable 50–1000 ms); samples are
retained in the report or by digest. If no sensor is available, the report
records `null` and a capability note; the run is still valid but cannot claim
thermal-throttle-free status without frequency evidence.

---

## 3. Benchmark harness contract

### 3.1 Surfaces

Two layers exist and MUST agree on metrics and labels:

1. **`qwan bench` (CLI, Python/Wrapper):** user-facing runner specified in
   `cli-commands.md` §11.2 and the benchmarking guide. It invokes the native
   runtime benchmark adapter (or a pure-Python synthetic workload, clearly
   labeled `demo-local-synthetic`), collects samples/host metadata, computes
   statistics, compares baselines, and persists `qwan-bench-v1` reports. It
   MUST NOT invent native numbers or emit `measured` from a synthetic path.
2. **Native perf harness (`perf-api.md` §10):** C++ runtime entry point (for
   example an option on the native `qwan-run` binary or a dedicated
   `qwan-bench-native` built from `src/runtime/perf/`) that loads the bank,
   runs warmup/measured cases, records counters, and emits the measurement
   JSON/JSONL consumed by `qwan bench`. It MUST be a real model execution, not
   a stub, and MUST expose the same case parameters as the CLI.

The harness protocol between CLI and native adapter MUST be
non-interactive, deterministic for a fixed seed, and parseable without
Rich/Textual. Required capabilities:

| Capability | Contract |
|---|---|
| `open(bank_path, strict_validation)` | Validate/load bank; record CRC32C, size, sections, quant summary, loader mode, load time. Must fail with diagnostic on invalid bank. |
| `inspect_perf(bank_path)` | Read optional `perf.descriptor` metadata (`perf-api.md`) and tensor/graph summary; may return `declared` active params, quant, layer/KV shape. Absence is not an error. |
| `run_case(case_spec) -> case_result` | Execute one benchmark case (prompts, decode length, batch/concurrency, threads, seed, warmup/iterations, flags) and return raw samples, counters, token classes, environment/capability snapshot, status. |
| `stream_events` (optional) | Emit progress/streaming token timing events; final result remains the authority. |
| `capabilities` | Report ISA flags, kernel/backend set, optional extensions, and fallback availability (`perf-kernels.md`). |
| `cancel` | Clean cancellation on signal; partial run is marked interrupted/invalid. |

### 3.2 Case specification

A benchmark case is fully determined by:

```text
case_id, bank_identity (path, file size, file CRC32C, graph hash if present),
suite (latency|throughput|prefill|decode|aggregate|retrieval|compile),
model profile (declared), quantization/extension config,
prompts (exact token IDs or deterministic prompt generator corpus + digest),
prompt_tokens, output_tokens, context_target,
iterations, warmup_iterations, warmup_tokens,
seed (base), sampling (greedy default; or temperature/top-p + seed),
threads, batch_size, concurrency, arrival_pattern,
streaming (bool), prefix_cache (off/cold/warm), kv_config,
backend/device hint, kernel_hint/profile (optional),
collect (counters, memory, thermal, energy flags),
synthetic (bool, must be false for model measurements),
label/notes
```

Rules:

- **No hidden defaults:** every parameter affecting timing is recorded even if
  defaulted; the report shows effective values.
- **Deterministic inputs:** prompts are generated from a fixed corpus or seeded
  deterministic generator and identified by SHA-256/CRC32C digest. Model-bench
  prompt corpora MUST be fixed, versioned, and free of external downloads
  (no network fetch during benchmark).
- **Deterministic weights:** the bank is immutable and identified by its file
  CRC32C (and `qbin` header/footer checks); any recompilation changes identity.
- **Iteration semantics:** each iteration is a complete request or a timed
  slice specified by suite; decode timing starts at the first token boundary
  and ends at the last measured token or window boundary as defined in §2.2.
  The harness records whether tokenization, model load, queue wait, and
  detokenization are included in each metric.

### 3.3 Suites

| Suite | Cases | Primary metrics |
|---|---|---|
| `latency` | Single request, fixed prompt/decode, warm vs cold | TTFT, ITL p50/p95, E2E latency p50/p95, decode/e2e tok/s |
| `throughput` | Sweep batch size / concurrency / threads / context | decode tok/s, e2e tok/s, aggregate tok/s, per-token bytes, memory |
| `prefill` | Prompt length sweep, optional chunking | prefill tok/s, TTFT, peak RSS/workspace |
| `decode` | Fixed prompt, long decode, context targets | decode tok/s, ITL distribution, KV bytes/token, thermal/clock drift |
| `aggregate` | ≥32 concurrent closed-loop requests, steady window | aggregate neural decode tok/s, TTFT p95, ITL p95, token classes, memory/thermal |
| `speculative` | Speculation on/off, draft length sweep | acceptance rate, tokens/verify, decode tok/s, correctness parity |
| `retrieval` | Index query workload (`top_k` sweep) | retrieval latency p50/p95, hit ratio, bytes read; separate from neural decode |
| `compile` | `.qms` -> `.qbin` compile time | wall time, peak RSS (requires native compiler; separate process, excluded from inference numbers) |

The CLI `qwan bench` may keep its existing `latency|throughput|compile|retrieval|all`
names; `decode`, `aggregate`, `prefill`, and `speculative` are equivalent
case groups or sub-suites and MUST map cleanly in the report's `suite` field.
Unknown/unsupported cases are reported as `skipped` with reason, never
silently converted to another suite.

### 3.4 Determinism and seeds

- Default base seed is `0` (matching `qwan bench --seed` default).
- Derive a per-case seed deterministically as in the existing CLI harness:
  `blake2b("<base_seed>:<suite>:<case_id>", digest_size=8)` interpreted
  unsigned (equivalently stable hash); document any other derivation.
- Prompt tokens, random sampling draws, stochastic dropout (must be disabled
  in inference), and any deterministic synthetic data use the per-case seed.
- **Greedy decoding is the default** for performance and correctness
  comparison (`sampling = greedy`). If sampling is tested, record temperature,
  top-k/top-p, and seed; outputs are compared only for equality where seeds and
  arithmetic match, otherwise correctness is validated through token-level
  distributions/logits or documented tolerances.
- Kernel reduction order may differ across ISA/thread count within
  `neural-ir.md` §8 tolerance; correctness parity checks use that tolerance,
  and exact-argmax parity is required where quantization/inference semantics
  are exact (for example speculative decode greedy verification against target
  greedy decode under the same seed/config).
- Model inference MUST be deterministic on the same binary/hardware/threads/
  batch composition; if batch composition changes reduction order, record
  tolerance-compatible differences and avoid byte-for-byte output claims across
  different batch shapes.

### 3.5 Execution protocol

1. **System preparation:** close competing workloads; record uptime, load
   average before/after, power source, governor/profile, ambient/thermal
   baseline. For acceptance gates use AC power + performance governor
   (`perf-budget.md`). A `balanced`/battery run is allowed only as a labeled
   separate scenario.
2. **Artifact validation:** verify bank checksum/identity; record file size,
   sections, quant summary, optional perf descriptor, graph hash, runtime
   version/build flags.
3. **Capability snapshot:** call `capabilities`; record ISA flags, kernels
   selected, backends available, extension negotiation, fallback rung.
4. **Load / cold pass (optional, reported):** measure model load and first
   request separately; label cold vs warm. Warm page cache (`mmap` pages
   touched) before steady-state timing; record that warmup warmed the mapping.
5. **Warmup:** run the exact case configuration before timing. Minimums:
   - `warmup_iterations ≥ 2` and `warmup_tokens ≥ 32` for single-request decode;
   - at least one full prompt+decode cycle per distinct case configuration
     (batch/concurrency/threads/backend/context/quant/speculation) before its
     timed iterations;
   - for aggregate/concurrency cases, warm up with ≥ the target concurrency
     for ≥2 s and drain, or mark results as including ramp-up (not preferred);
   - warmup samples are excluded from reported statistics and kept/counted in
     metadata.
6. **Measurement:**
   - latency/decode/single-request: at least 10 measured iterations or 20,000
     decode tokens per point (whichever is larger); for p95 claims, at least
     100 latency samples or bootstrap CI reported; default CLI `--iterations`
     is 10–20, specification minimum for a headline p95 is 100 samples unless
     the report says p95 is estimate-only.
   - aggregate: steady-state window per `perf-budget.md` G2b (≥30 s),
     concurrency ≥32 for the 30k gate; closed-loop clients with independent
     seeds/ids; record request start/end times.
   - each measured sample records start/end monotonic timestamps, token
     timestamps (for ITL/TTFT), token counts/classes, and any fallback flags.
7. **Cooldown/thermal:** start the measured window after warmup/cooldown only
   if baseline temperature/clock is within the documented band; sample
   thermal/frequency throughout. If throttling occurs, record samples and
   decide PASS/FAIL/CONDITIONAL per `perf-budget.md` gates; do not discard.
8. **Post-run:** record peak RSS, swap/page faults, system load, energy,
   clock/temp summary, and status (`ok|failed|cancelled|invalid`). Persist raw
   samples and the full report; compute derivative summaries only from raw
   samples.

### 3.6 Correctness gate inside measurement

Every performance run MUST verify correctness before its timings are accepted:

- Reference execution for the same inputs (native reference path, or the
  implementation's documented reference mode) compared under
  `neural-ir.md` §8 tolerance; strict mode (`1e-6` relative) for kernels that
  claim strict determinism.
- Spot-check `N` prompts (at least the first/last measured and one seeded
  random sample per case) with output token parity where exact; if
  `QWAN`-style loss/tolerance is applicable, record it. At minimum, token
  outputs for greedy decode MUST match the reference path for the same config
  unless a documented tolerance-level nondeterminism exists; mismatches fail
  the run.
- Quantization/extension quality checks are a model-evaluation concern; they
  MUST be recorded before enabling a lossy profile by default, even if not run
  inside every performance iteration.

---

## 4. Environment and build reporting

The report MUST include a complete environment block. Every field is required
unless marked optional; `null` requires a reason string.

### 4.1 Hardware

- CPU vendor, brand/model string, family/model/stepping, base/boost/sustained
  frequency, physical cores, logical threads, cache sizes (L1/L2/L3).
- ISA/capability flags actually detected: `sse2`, `sse4_1`, `sse4_2`, `avx`,
  `avx2`, `fma`, `avx512f` (advisory), `avx512_vnni` (advisory), `neon`,
  `asimd`, plus runtime-selected kernel ISA/backend.
- RAM total, available, configuration (channels, speed/MT/s if readable),
  swap total/used; shared memory/iGPU carve-out if known.
- iGPU/GPU (if used): vendor, model, driver/API version, shared-memory size;
  `none` if not used. GPU is optional and never required.
- Storage type for cold-load notes (SSD/HDD/eMMC), optional.

### 4.2 Software

- OS name, version, kernel/ABI; distribution (Linux); architecture.
- Compiler name/version and C++ standard/flags (`-O2`/`-O3`, `-march`,
  LTO, sanitizers, assertions), build type, linkage, pthread/runtime versions.
- QWAN version/build string (from `VERSION` and build info), git commit if
  available (optional; must not be fabricated — use `unknown` if unavailable),
  build ID.
- Python version and CLI version for `qwan bench` wrapper; native harness
  version/protocol version.
- Bank identity: path, size, CRC32C, format version, tensor/quant summary,
  optional perf descriptor version/hash, tokenizer fingerprint, graph hash if
  present.

### 4.3 Run configuration

- Case parameters (§3.2), thread count, affinity/CPU set, batch/concurrency,
  arrival pattern, context, prompt/output lengths, sampling/seed, warmup.
- Governor, power mode, AC/battery, background load, temperature at start.
- Enabled extensions/profiles and any fallback/downgrade events.
- Harness version and raw-sample digest.

---

## 5. Statistical method

### 5.1 Summaries

For each non-empty sample vector `x[0..n-1]` (sorted ascending `y`):

- `count n`, `min`, `max`, `mean` (arithmetic; note fsum/compensated sum for
  float stability), `stdev` (unbiased sample standard deviation, `n-1`; `0`
  when `n < 2`), `median` = p50, `p90`, `p95`, `p99`.
- Percentile definition: linear interpolation on sorted values with
  `rank = (p/100)*(n-1)`, `lo=floor(rank)`, `hi=ceil(rank)`,
  `value = y[lo]*(1-(rank-lo)) + y[hi]*(rank-lo)`. This matches the existing
  CLI `LatencyStats` behavior and MUST be used in both native and CLI
  summaries. No other percentile definition may be mixed into the same report
  without labeling it.
- Throughput is computed from total tokens / total seconds over the window
  (ratio of sums), not as the mean of per-iteration rates; per-request rates
  may be reported as distribution too.
- Percentiles for ITL/TTFT/latency use the raw per-token/per-request samples;
  do not compute p95 from per-iteration averages.
- Round only for display; preserve full precision in JSON samples/summaries
  (or document rounding digits; existing CLI rounds summaries to 6 decimals).

### 5.2 Uncertainty and repetitions

- Report `n` and `stdev` (or coefficient of variation `CV = stdev/mean`) for
  every summary. If `CV > 0.05` on decode tok/s or latency p50, the run is
  noisy; investigate (frequency/thermal/background) and report both runs
  rather than hiding variance.
- **Confidence intervals:** for headline gates, report a 95% bootstrap CI for
  p50 and p95 latency/ITL and for mean decode tok/s. Use a deterministic
  bootstrap seed (for example derive from base seed + case id), `B ≥ 2000`
  resamples (default 10,000 for final claims), percentile bootstrap. If
  bootstrap is unavailable in a minimal harness, report stdev and the number of
  samples and mark CIs `not_computed`.
- **Repetitions:** run each reported configuration in at least two independent
  process invocations (or clearly label single-invocation exploratory results).
  Report each invocation and the combined summary; do not average across
  thermal states without reporting the drift.
- **Outliers:** report all samples. Do not trim or winsorize silently. If a
  documented outlier rule is applied for a secondary summary, show the
  untrimmed result as the primary result and state the rule and excluded
  count.
- **Comparisons (A/B):** compare matched cases on the same host/bank/seed;
  report absolute and relative difference with CIs/uncertainty, and the raw
  sample counts. A relative change within the combined noise band is not a
  regression/improvement claim.
- **No p-hacking:** predeclare the primary metric for a gate (single-request
  decode tok/s p50; aggregate decode tok/s; latency p95; bytes/token), and
  report all collected metrics even if unfavorable.

### 5.3 Drift and invalidation

A run MUST be marked `invalid` (not a measurement claim) if:

- bank checksum/validation failed, correctness gate failed, or output was
  produced by a synthetic/demo path but labeled as model decode;
- competing load was not controlled as declared, swap thrashing occurred
  after warmup, or the process was OOM-killed/interrupted;
- thermal throttling drove sustained frequency below the declared floor and
  the report did not classify the result as throttled/conditional per
  `perf-budget.md`;
- required environment fields or raw samples are missing.

A throttled but honest run can be `conditional` with full samples and clock
evidence; it is not silently discarded.

---

## 6. Acceptance gates

These operationalize `perf-budget.md` §5 with measurement requirements.

| Gate | Applies to | Pass condition | Evidence required |
|---|---|---|---|
| **M0 Correctness** | every measured case | Output within `neural-ir.md` §8 tolerance / exact where required; greedy parity where specified | reference comparison summary, seed, config, mismatch count (0) |
| **M1 Validity** | every report | All required environment, seed, raw-sample, token-class, memory, and thermal/clock fields present or `null` with reason; synthetic clearly separated | complete `qwan-bench-v1` report, raw samples/digest |
| **M2 Warmup/determinism** | every case | Warmup minimums met; same-config runs deterministic within tolerance; seed derivation recorded | warmup counts, repeat-run diff |
| **M3 Budget consistency** | budget/optimization claims | Modeled `bytes_per_token`, active params, and compute reconcile with measured throughput/bandwidth within 30% (or deviation explained); modeled vs measured labels correct | worksheet + counters + report |
| **M4 Single-request 1000 tok/s** | `perf-budget.md` G1 | p50 steady-state decode ≥1000 tok/s, p95 ITL consistent, ≥2 warmup, ≥10 requests or ≥20k tokens, AC/performance, thermal documented; else CONDITIONAL/FAIL per G1 | full latency/decode report, achieved GB/s and GFLOP/s, thermal samples |
| **M5 Aggregate 30k tok/s** | `perf-budget.md` G2 | ≥30,000 neural decode tok/s over ≥30 s steady window with ≥32 concurrent requests, zero errors/timeouts, token classes separate, correctness pass, memory/thermal within envelope | aggregate report, per-request timings, token class breakdown, worksheet, environment |
| **M6 Regression** | optimization changes | Matched-config comparison shows no significant regression outside uncertainty for primary metrics, or regression explained/accepted | baseline + candidate reports, same host/bank/seed |
| **M7 Reporting** | published claim | Report includes every field in §7 and no unlabeled synthetic/analytical value is presented as measured | report template completeness check |

Gate outcomes: `PASS`, `CONDITIONAL` (only where `perf-budget.md` allows, with
gap/bottleneck stated), `FAIL`, `INCONCLUSIVE` (missing/invalid evidence).
A claim MUST cite gate outcomes; a PASS for M4/M5 also requires M0–M3 and M7.
Measured-vs-modeled concurrency: if only a `modeled` value exists, it can
satisfy budget-form gates but never M4/M5 measured pas.

---

## 7. Reporting template

### 7.1 JSON (`qwan-bench-v1` + perf block)

`qwan bench` already emits a `qwan-bench-v1` envelope with `schema`,
`qwan_version`, `created_unix`, `model`, `environment`, `config`, `results`,
and `backend_label`/`synthetic` metadata (see `cli/src/commands/bench/models.py`
and the benchmarking guide). Performance reports MUST extend it with the
following fields without breaking existing readers. Values below are typed
placeholders filled by the harness; no sample result is claimed.

```json
{
  "schema": "qwan-bench-v1",
  "report_version": 1,
  "qwan_version": "<string>",
  "native_harness_version": "<string>",
  "created_unix": 0,
  "backend_label": "<string, e.g. qwan-native>",
  "synthetic": false,
  "label": "<free text>",
  "model": {
    "path": "<path>",
    "size_bytes": 0,
    "file_crc32c": "<8 hex>",
    "format_version": "2.0",
    "sections": 0,
    "tokenizer_fingerprint": "<string|null>",
    "graph_hash": "<string|null>",
    "quantization_summary": "<string>",
    "quant_per_tensor": {},
    "perf_descriptor_version": "<string|null>",
    "total_param_count": 0,
    "declared_active_param_count": 0
  },
  "environment": {
    "os": "<string>",
    "kernel": "<string>",
    "arch": "<string>",
    "cpu": {
      "vendor": "<string>",
      "model": "<string>",
      "family": 0, "model_id": 0, "stepping": 0,
      "physical_cores": 0, "logical_threads": 0,
      "base_mhz": 0, "max_mhz": 0,
      "cache_l1_bytes": 0, "cache_l2_bytes": 0, "cache_l3_bytes": 0,
      "isa_flags": ["sse2", "avx2", "fma"],
      "governor": "<string|null>",
      "power_mode": "<string|null>",
      "on_ac_power": null
    },
    "memory": {
      "total_bytes": 0, "available_bytes": 0,
      "swap_total_bytes": 0, "swap_used_bytes": 0,
      "channels": null, "speed_mts": null
    },
    "igpu": {
      "present": false, "vendor": null, "model": null,
      "driver": null, "backend_api": null, "used": false,
      "shared_memory_bytes": null
    },
    "compiler": {
      "name": "<string>", "version": "<string>",
      "flags": "<string>", "build_type": "<string>"
    },
    "python_version": "<string|null>",
    "cli_version": "<string|null>",
    "build_commit": "<string|null, never fabricated>",
    "raw": {}
  },
  "config": {
    "suite": "latency|throughput|prefill|decode|aggregate|speculative|retrieval|compile",
    "iterations": 0,
    "warmup_iterations": 0,
    "warmup_tokens": 0,
    "seed": 0,
    "sampling": "greedy",
    "temperature": 0.0, "top_p": 1.0, "top_k": 0,
    "threads": 0,
    "batch_size": 0,
    "concurrency": 0,
    "arrival_pattern": "closed_loop",
    "context_target": 0,
    "prompt_tokens": 0,
    "output_tokens": 0,
    "prefix_cache": "off|cold|warm",
    "kv": {"dtype": "<string>", "layout": "<string>", "compression": "<string>"},
    "profile": "<string>",
    "extensions": [],
    "collect": {"memory": true, "thermal": true, "energy": false, "counters": false}
  },
  "perf": {
    "gate_results": {
      "M0_correctness": "PASS|FAIL|INCONCLUSIVE",
      "M1_validity": "PASS|FAIL|INCONCLUSIVE",
      "M2_warmup_determinism": "PASS|FAIL|INCONCLUSIVE",
      "M3_budget_consistency": "PASS|CONDITIONAL|FAIL|INCONCLUSIVE|NOT_APPLICABLE",
      "M4_single_1000": "PASS|CONDITIONAL|FAIL|INCONCLUSIVE|NOT_TESTED",
      "M5_aggregate_30k": "PASS|CONDITIONAL|FAIL|INCONCLUSIVE|NOT_TESTED",
      "M6_regression": "PASS|FAIL|INCONCLUSIVE|NOT_APPLICABLE",
      "M7_reporting": "PASS|FAIL"
    },
    "correctness": {
      "gate": "reference",
      "max_abs_error": null,
      "max_rel_error": null,
      "mismatched_tokens": null,
      "status": "<string>"
    },
    "bottleneck": "<bandwidth|compute|kv|scheduling|thermal|unknown>",
    "fallback_rung": "<string>",
    "fallbacks": [{"component": "<string>", "reason": "<string>"}],
    "accounting": {
      "active_param_count": 0,
      "active_param_basis": "declared|derived|estimated",
      "total_param_count": 0,
      "effective_weight_bits": 0.0,
      "kv_bits": 0,
      "context_tokens": 0,
      "modeled_bytes_per_token": 0,
      "measured_bytes_per_token": null,
      "modeled_breakdown": {
        "weights": 0, "kv_read": 0, "activations": 0, "other": 0
      },
      "achieved_bandwidth_gbs": null,
      "achieved_bandwidth_basis": "modeled|measured|none",
      "achieved_gflops": null,
      "b_wall_gbs": 40.0,
      "efficiency_vs_wall": null
    },
    "tokens": {
      "prefill_tokens": 0,
      "decode_tokens": 0,
      "output_tokens": 0,
      "cached_tokens": 0,
      "retrieval_tokens": 0,
      "draft_proposed": 0,
      "draft_accepted": 0,
      "draft_rejected": 0,
      "latent_steps": 0
    },
    "throughput": {
      "prefill_tok_per_s": null,
      "decode_tok_per_s_p50": null,
      "decode_tok_per_s_p95": null,
      "e2e_tok_per_s_p50": null,
      "aggregate_decode_tok_per_s": null,
      "steady_window_seconds": null,
      "acceptance_rate": null,
      "mean_tokens_per_verify": null
    },
    "latency_ms": {
      "ttft": {"count": 0, "min": null, "max": null, "mean": null, "median": null,
                "p50": null, "p90": null, "p95": null, "p99": null, "stdev": null,
                "ci95_p50": [null, null], "ci95_p95": [null, null]},
      "itl":  {"count": 0, "min": null, "max": null, "mean": null, "median": null,
                "p50": null, "p90": null, "p95": null, "p99": null, "stdev": null,
                "ci95_p50": [null, null], "ci95_p95": [null, null]},
      "e2e":  {"count": 0, "min": null, "max": null, "mean": null, "median": null,
                "p50": null, "p90": null, "p95": null, "p99": null, "stdev": null,
                "ci95_p50": [null, null], "ci95_p95": [null, null]}
    },
    "memory": {
      "rss_baseline_bytes": null,
      "rss_peak_bytes": null,
      "mmap_resident_bytes": null,
      "kv_allocated_bytes": null,
      "kv_used_bytes": null,
      "workspace_peak_bytes": null,
      "model_bytes_on_disk": null,
      "swap_in_bytes": null,
      "sources": {}
    },
    "thermal": {
      "sample_interval_ms": 100,
      "cpu_temp_c": {"min": null, "mean": null, "max": null, "samples": []},
      "cpu_freq_mhz": {"min": null, "mean": null, "max": null, "samples": []},
      "throttle_events": null,
      "package_power_w": {"min": null, "mean": null, "max": null, "samples": []},
      "energy_j": null,
      "throttled": null,
      "sensors_available": false
    },
    "cache": {
      "prefix_cache_hit_tokens": 0,
      "prefix_cache_total_tokens": 0,
      "prefix_cache_hit_ratio": null,
      "retrieval_hit_ratio": null
    },
    "raw_sample_digest": "<sha256>",
    "notes": "<string>"
  },
  "results": [
    {
      "suite": "<string>",
      "parameters": {},
      "warmup": {"iterations": 0, "tokens": 0},
      "samples_ms": [],
      "samples_tok_per_s": [],
      "samples_per_token": [],
      "stats": {"min": null, "mean": null, "median": null, "p50": null,
                "p90": null, "p95": null, "p99": null, "max": null,
                "stdev": null, "count": 0},
      "status": "ok|failed|skipped|cancelled|invalid",
      "reason": null
    }
  ]
}
```

Notes on compatibility:

- Existing `qwan-bench-v1` readers ignore unknown fields; the `perf` object is
  additive. Fields left `null` are unknown/unavailable, not zero.
- The existing `model`/`environment`/`config`/`results` shapes remain valid;
  the `perf` block is required for performance claims and gates.
- If the CLI writes the report in Markdown/HTML, the same fields MUST be
  present (tables may omit empty arrays but MUST reveal missing/`null` fields
  and source notes).

### 7.2 Markdown summary template (human-readable)

```markdown
# QWAN Performance Report — <model name> (<bank CRC32C>)

Status: <measured|modeled|synthetic (not model performance)|invalid>
Date: <UTC>    Harness: <name/version>    QWAN: <version/build>

## Verdict
- Gate M0 correctness: <...>
- Gate M4 single-request 1000 tok/s: <PASS|CONDITIONAL|FAIL|INCONCLUSIVE|NOT_TESTED>
- Gate M5 aggregate 30k tok/s: <...>
- Bottleneck: <bandwidth|compute|kv|scheduling|thermal|unknown>

## Configuration
| Field | Value |
| ... | ... |   (model/quant/profile/extensions, prompt/decode/context, batch/concurrency, threads, seed, warmup/iterations)

## Environment
| Field | Value |
| ... | ... |   (CPU/ISA, RAM, iGPU used, OS/kernel, compiler/flags, governor/AC, build)

## Results (measured)
| Metric | p50 | p95 | n | stdev | 95% CI |
| ... | ... | ... | ... | ... | ... |

## Accounting
| Quantity | Modeled | Measured | Basis |
| ... | ... | ... | ... |

## Memory and Thermal
...

## Evidence
- Raw sample digest: <sha256>
- Report JSON path: <path>
- Correctness comparison: <summary>
- Notes / deviations / fallbacks: <text; no omissions>
```

### 7.3 Publication rules

- A public performance claim MUST link the report JSON (or its exact digest and
  location), name the gate results, and state whether values are measured or
  modeled.
- **Never** publish a headline tok/s without: model identity/CRC, quantization
  and effective bits, active/total params, context length, batch/concurrency,
  thread count, hardware, and whether the path is neural decode.
- Synthetic/demo numbers retain the `demo-local-synthetic` label wherever
  displayed; they MUST NOT be placed in the same table as measured model
  results without explicit separation and warning.
- Analytical budget examples in `perf-budget.md` retain their `analytical`
  label; they are not measurements.
- Corrections to a published report are new reports referencing the superseded
  one; original raw samples/reports are not edited in place.

---

## 8. Compliance and maintenance

- A harness that cannot collect a required field MUST emit `null` plus a
  reason; it MUST NOT fabricate sensor data or substitute modeled values under
  a `measured` label.
- Changes to percentile definition, seed derivation, warmup minimums, gate
  thresholds, or report schema are normative and require updates to this
  document and the companion perf specs, plus version notes in the swarm
  report.
- Verification of this specification is by inspection only during swarm work;
  actual benchmark execution is a human/CI integration activity governed by
  the repo rules and is not claimed by the swarm.
