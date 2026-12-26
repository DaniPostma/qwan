# QWAN Instant Training Thesis

Status: normative, Run 3 schema `training.thesis.v1`.
Audience: training, runtime/loader, qbin v3, CLI/TUI, evaluation, and integration agents.

This document defines what **instant training** means in QWAN, what it does
not claim, how it divides work between a fixed base model and a bounded
adaptation, and how a seconds-scale result is accepted or rejected. Companion
specifications are authoritative for their own areas:

- [`training-methods.md`](training-methods.md): per-method algorithms,
  contracts, budgets, failure modes, composition, and evaluation harness.
- [`training-adapters.md`](training-adapters.md): persisted formats, qbin
  extension sections, stacking, registry, lifecycle, integrity, and qbin v3
  compatibility.
- [`training-onepass.md`](training-onepass.md): the one-pass corpus compiler
  and the "train on this file in N seconds" workflow.
- [`training-api.md`](training-api.md): shared C++ interfaces, budget
  accounting, runtime integration, and progress hooks.

Normative keywords are MUST, MUST NOT, SHOULD, SHOULD NOT, and MAY. Numeric
budgets in this document are planning constraints, not benchmark results.
No agent in the swarm compiles, builds, runs, tests, checks, or lints; every
performance statement remains a hypothesis until measured on named hardware.

---

## 1. Definitions

### 1.1 Base model

A **base model** is a compiled, immutable model bank (`.qbin`, qbin v2.0 or
a qbin v3 file that provides the required semantic projection) containing
tokenizer tables, tensors, graph, and optional retrieval/pattern/reasoning
sections. It is produced once by a separate base-training or import process.
The base has a canonical `BaseFingerprint` (section 6); every adaptation names
exactly one fingerprint.

An instant-training job MUST treat the base as read-only. It MUST NOT modify
base tensors, base tokenizer tables, or base graph sections in place. A job
may materialize a new derived bank or adapter artifact through the writer
path, atomically, after validation.

### 1.2 Adaptation

An **adaptation** is a bounded, reproducible overlay on a base:

- a low-rank adapter (`QADP`), optional norm/bias vectors, or adapter stack;
- a session fast-weight state (`QFWP`) with explicit reset semantics;
- a knowledge delta (retrieval documents, terms/postings, patterns, rules,
  evidence links) compiled from a supplied corpus;
- a small distilled delta or tiny active student produced under the method's
  contract;
- a composition of the above with an ordered manifest.

An adaptation parameter/token/state budget MUST be declared before compute
starts and MUST be enforced by the shared budget meter. If the requested
budget cannot produce a valid artifact under the selected method, the job
MUST fail with `BUDGET_INFEASIBLE` or `BUDGET_EXCEEDED` and publish nothing.

### 1.3 Instant training

**Instant training** is: given a pre-existing base `B`, a local data source
`D`, and a wall-clock budget `T` (seconds), produce within `T` either

1. a validated artifact `A` whose only learned changes are an adaptation of
   `B`, or
2. a validated knowledge delta/index for `B`, or
3. an explicit structured failure (budget, validation, insufficient data, or
   quality gate), with no partial activation.

Instant training is **not** full pretraining, not full fine-tuning of all base
parameters, not a hosted call, not a download, and not a claim that a small
base acquires new reasoning ability in seconds. Full training of a base or a
from-scratch student remains the Run 1 training path and is outside the
seconds budget.

### 1.4 Jobs and activation

A **job** is one invocation with a `job_id` (deterministic content ID or
caller-supplied ID), a base fingerprint, a method plan, a budget, a seed, and
data provenance. A job has stages `plan -> bind -> read/compile -> adapt ->
evaluate -> commit`. Only `commit` may make an artifact active; a cancelled,
failed, or over-budget job leaves the previously active artifact unchanged.

---

## 2. Base versus adaptation split

### 2.1 What belongs to the base

The base owns all expensive, broadly reusable capability:

- tokenizer and vocabulary (including byte fallback);
- dense/quantized transformer or dense/classifier parameters;
- forward graph and op semantics;
- base retrieval index, pattern tables, and reasoning sections, when present;
- base language competence and whatever reasoning the base was trained or
  compiled to perform.

A base fingerprint captures identity, not trust. Trust and activation are
registry policy (see `training-adapters.md`).

### 2.2 What an instant job may change

An instant job may write only:

- **Adapters:** low-rank deltas `DeltaW = (alpha/r) B A` on selected linear
  graph nodes, optional trainable bias/norm vectors for named nodes, and
  metadata (layer selection, rank, scales, provenance).
- **Fast weights:** per-session low-rank state `(A_t, B_t)` kept in RAM,
  bounded by decay/clip, optionally snapshotted as a non-active `QFWP` file.
- **Knowledge:** new or replacement documents, postings, symbols/edges/rules,
  and provenance in a versioned knowledge delta, compiled from the supplied
  corpus without re-reading it.
- **Distilled delta/student:** a bounded adapter delta, or a tiny student
  initialized from a supplied pretrained template and trained only within the
  distillation contract and budget.
- **Metadata/manifest:** job record, budget report, evaluation report, and
  registry entries.

### 2.3 What an instant job must never do

- Update every float tensor of the base (`full_finetune` is not an instant
  method; it is rejected when `--budget-seconds` is set).
- Mutate a loaded `.qbin` mapping or overwrite a base file in place.
- Persist fast weights as active without passing through adapter commit and
  evaluation.
- Add an external model, hosted API, downloaded weight, or network call.
- Turn a failed quality gate into a "success" by omitting the gate from the
  report.
- Claim measured latency from the planning cost model.

### 2.4 Parameter and memory split rules

For base parameter count `N_base` (non-embedding transformer weights, or all
trainable-slot weights for a dense model), a default instant job MUST satisfy:

| constraint | default hard limit |
|---|---:|
| trainable adapter parameters `N_adp` | `min(2% * N_base, 1,000,000)` |
| single-adapter rank | `1..32` |
| adapter state + gradients + optimizer f32 buffers | `<= 64 MiB` for `N_adp <= 1M` |
| fast-weight state | `<= 8 MiB` per active session, reset on session end |
| retained knowledge delta | `<=` budgeted output size; default `<= 25%` of base file or 64 MiB, whichever is larger |
| peak resident memory above mapped base | `<= min(256 MiB, 20% of available RAM)` by default |
| default active compute budget | `5 s` (configurable `0.5..60 s`; values above 60 s are batch mode, not instant) |

The `--max-trainable-params`, `--max-state-mb`, and `--budget-seconds` flags
can lower these limits. Raising a hard limit requires an explicit
`--allow-large-adaptation` flag recorded in the manifest; the result is then
labeled `instant=false` / `batch_adaptation` and is not evidence for the
seconds-scale thesis. The 5 s default and limits apply to the reference
laptop in section 3; they are hypotheses and acceptance envelopes, not
measured performance.

---

## 3. Reference laptop and seconds-budget math

### 3.1 Reference hardware for planning

`LAPTOP_100USD_R0` is a conservative $100-class used laptop profile:

- 4 physical x86-64 cores at 1.8 GHz, AVX2 + FMA, integrated graphics unused;
- 8 GiB RAM, local SSD, no discrete GPU, no network required;
- operating system and runtime overhead leave at least 1 core for UI/I/O
  when requested.

Planning constants, deliberately below typical peak:

| resource | planning value `U` | meaning |
|---|---:|---|
| f32 GEMM throughput | 12 GFLOP/s | effective aggregate compute for dense kernels |
| memory bandwidth | 12 GB/s | effective streaming/dequant bandwidth |
| sequential read | 200 MB/s | conservative local corpus read |
| sequential write | 100 MB/s | checkpoint/adapter/index write |
| tokenizer throughput | 2 Mtokens/s | byte-level encode including normalization |
| BM25/index build | 0.75 MB corpus/s | conservative compile+posting build CPU budget |

Measured wall time on a named machine overrides these constants only when a
report includes the hardware profile, kernel revision, corpus bytes, and
`source:"measured"`. Dry-run and preflight estimates MUST be labeled
`source:"estimated"`.

### 3.2 Cost model

For a token length `T`, `L` layers, hidden size `d`, and per-layer
non-embedding parameter count `N_layer`:

```text
N_base          = L * N_layer
F_fwd(tok)      ~= 2 * N_base + 4 * L * T * d      (FLOPs; attention + linear)
F_bwd(tok, f)   ~= 6 * N_base * f + 4 * L * T * d  (f = fraction of layers needing input grads)
F_step(tok, f)  ~= F_fwd + F_bwd + 4 * N_adp
F_total         = tokens * F_step + steps * 6 * N_adp   (optimizer/update overhead)
```

`F_total <= budget_seconds * U_flops * efficiency`, with default
`efficiency = 0.8` for the planner. `f = 1` for full backprop through the
base; `f = adapted_layers / L` for frozen-prefix adaptation, with at least the
output head and adapted layers counted. Actual kernels, cache misses,
padding, dequantization, and OS scheduling can make this estimate optimistic;
the planner reserves 40% of the wall budget for overhead and validation (next
section) rather than spending it all on FLOPs.

### 3.3 Wall-clock decomposition

Every job reserves time before adaptation compute:

```text
T_total = T_open + T_read_tokenize + T_index + T_adapt + T_eval + T_write + T_slack
```

Default fractions for a `5 s` budget: `T_open <= 0.2 s`,
`T_read_tokenize <= 0.8 s`, `T_index <= 0.8 s`, `T_eval <= 0.6 s`,
`T_write <= 0.3 s`, `T_slack >= 0.2 s`; the remainder (`<= 2.1 s`) is
available for gradient/adaptation compute. For a larger index, the planner
reduces adaptation tokens or rejects with `BUDGET_INFEASIBLE`; it MUST NOT
silently exceed the deadline. The budget meter measures steady-clock
elapsed time from job start, including index build and validation. Pause
semantics are defined in `training-api.md`.

### 3.4 Worked planning examples

Reference model `B0`: 6 layers, `d=256`, FFN `1024`, 4 heads, vocab `4096`,
context `512`; `N_layer = 0.786 M`, `N_base = 4.72 M`, embedding table
`1.05 M`. At `f16` the bank is roughly 12 MB of tensor payload; at `i8`,
roughly 6 MB.

At `T=512`, `F_fwd ~= 9.44 + 3.15 = 12.6 MFLOP/token`.

| case | `f` | `F_step/token` (approx) | tokens in 4 s compute at 12 GFLOP/s x 0.8 |
|---|---:|---:|---:|
| full base backprop | 1.0 | 50.5 MFLOP | ~760 |
| last 2/6 layers adapter | 0.333 | 30.4 MFLOP | ~1,260 |
| last 2/6 layers, adapter only after frozen prefix (no embed grad) | 0.333 | 27.0 MFLOP | ~1,420 |

Reference model `B1`: 12 layers, `d=384`, FFN `1536`, 4 heads, vocab `8192`,
context `512`; `N_layer = 1.77 M`, `N_base = 21.2 M`, embedding `3.15 M`.
`F_fwd ~= 42.4 + 9.4 = 51.8 MFLOP/token`. Adapter on the last 2 layers
(`f=0.167`) is roughly `51.8 + 21.2 + 3.15 = 76 MFLOP/token`, giving about
`500` tokens in 4 s at the same planning constants. These numbers show why
seconds-scale adaptation is a small-data, low-rank regime: a 1 MB corpus
cannot be trained over in full. The planner MUST cap the selected tokens and
report how many segments were skipped or held out.

Knowledge compilation is cheaper than gradient compute: a 2 MB text corpus
at `0.75 MB/s` is about `2.7 s` on `LAPTOP_100USD_R0`, already most of a 5 s
budget. The compiler therefore streams, caps by bytes, and may emit only a
retrieval knowledge delta when the adapter path cannot fit. That trade-off
MUST be visible in the plan and result rather than hidden.

---

## 4. Adaptation method families

The per-method algorithms and contracts are normative in
[`training-methods.md`](training-methods.md). Their roles in the thesis are:

| family | method ID | persisted shape | what it can plausibly add | what it cannot establish by itself |
|---|---|---|---|---|
| fast weights / test-time training | `FAST_WEIGHT_TTT` | session `QFWP` (optional snapshot) | short-context adaptation, task/domain priming inside a session | durable knowledge or general reasoning; persists only via explicit commit path |
| LoRA-style adapters | `ADAPTER_LORA` | `QADP` low-rank `A/B` (+ optional bias/norm) | personalization, style/format, small task specialization | broad new factual knowledge; large distribution shift |
| one-pass knowledge compilation | `ONEPASS_COMPILE` | knowledge delta + optional adapter | retrieval of supplied documents, patterns, and supported rules | weights-only knowledge, facts absent from the corpus |
| retrieval-augmented learning | `RETRIEVAL_LEARN` | index + retrieval adapter/calibration | grounded answers from supplied corpus, relevance routing | reasoning beyond what retrieval/verifier can use |
| distillation to tiny active model | `DISTILL_TINY` | student delta/student bank | compression of teacher behavior into a smaller active path | new capability not in teacher/data; full pretraining quality |
| few-shot / one-shot gradient steps | `FEWSHOT_GRAD` | `QADP` from k examples | rapid task/format adaptation from a handful of labeled examples | reliable knowledge injection from 1-5 examples; statistical certainty |
| Hessian-free / second-order | `SECOND_ORDER_HF` | optimizer modifier producing `QADP` | possibly faster convergence on small adapter subspaces | a license to skip evaluation; large-scale second-order training |

A plan MUST choose a primary method plus compatible modifiers and MUST record
the choice, alternatives rejected, and budget reason. "Distillation" and
"adapter" are not synonyms: distillation defines a teacher/student objective
and data source; adapter defines where the trainable delta lives. They compose
when a distilled delta is stored as an adapter, as specified in the
composition matrix.

---

## 5. Infrastructure versus research hypothesis

This separation is mandatory in specs, API docs, manifests, reports, and TUI
copy. An **I** item is determinism, format, enforcement, or measurement
machinery required for honest operation. An **H** item is an empirical claim
that MUST carry an experiment ID and status (`unverified`, `supported`,
`refuted`) and MUST NOT appear as a product guarantee until measured by the
evaluation harness.

### 5.1 Infrastructure (I)

| ID | claim | where enforced |
|---|---|---|
| I1 | Base banks are immutable during instant jobs; new artifacts are opened/validated read-only. | API binding, writer atomicity, checkpoint/rollback rules |
| I2 | Adapter/fast-weight/knowledge payloads have deterministic bytes, CRCs, explicit versions, and base fingerprints. | `training-adapters.md` |
| I3 | Every job has a finite wall/compute/memory/token budget and a structured stop reason. | budget meter, planner, CLI exit code `8` |
| I4 | Failed, cancelled, or over-budget jobs never activate a partial artifact. | transaction/commit protocol |
| I5 | One-pass compilation reads each source byte/window at most once and deduplicates by content hash. | `training-onepass.md` |
| I6 | Deterministic mode (fixed seed and step/token limits) yields identical artifact bytes on the same build/toolchain, excluding wall-clock-derived metadata. | seeded RNG, canonical ordering, timestamps excluded |
| I7 | Time-budgeted mode records timing-dependent step count and is explicitly not claimed byte-identical across machines or runs. | manifest `stop_reason`, `deterministic=false` |
| I8 | Evaluation reports separate language, retrieval, personalization, and reasoning factors and include the base/no-adapt baseline. | evaluation harness |
| I9 | No network, hosted API, or external model dependency exists in any instant path. | source/API/CLI contract |
| I10 | Progress events expose phase, budget, and quality metrics without blocking the training thread. | progress hook contract |
| I11 | Rollback restores a prior active pointer and leaves base/previous artifacts intact. | registry lifecycle |
| I12 | No CRC is presented as cryptographic authenticity; signing is a separate optional verifier contract. | integrity section |

### 5.2 Research hypotheses (H)

| ID | hypothesis to test | falsifier / required evidence |
|---|---|---|
| H1 | A `<= 5 s` adapter on a tiny local base measurably beats the unadapted base on a held-out personalization/task set. | `H1` experiment: paired held-out gain with confidence interval > 0 on >= 3 seeds and >= 2 domains; otherwise refuted for that setup. |
| H2 | Freezing the base and training `<2%` low-rank parameters recovers most of the gain of full fine-tuning on narrow tasks. | compare `ADAPTER_LORA` vs matched-budget full fine-tune and vs no-adapt on same splits; report gap, not just adapter gain. |
| H3 | Fast weights improve short-context task performance enough to justify online updates. | A/B with identical base/context, fast weights disabled vs enabled, plus drift/forgetting and latency cost; no gain over reset baseline refutes. |
| H4 | One-pass retrieval/rule compilation supplies useful new knowledge within seconds for corpora of at least X KB (X chosen by eval, not assumed). | held-out questions answerable only from corpus; retrieval grounded-answer accuracy and citation precision; corpus-size curve flattens or fails. |
| H5 | Distillation to a tiny student improves quality per byte/latency over the same base adapter at equal budget. | Pareto plot quality vs active bytes and vs wall time; a dominated point refutes the claimed efficiency. |
| H6 | Second-order Hessian-free steps reduce the number of examples/steps needed for adapter convergence versus AdamW at equal FLOPs. | equal-FLOP and equal-step comparisons, convergence curves, divergence rate; speedup must survive FLOP accounting. |
| H7 | One-pass curriculum ordering improves final quality versus stream order at equal budget. | fixed seed/corpus/budget A/B; no significant paired gain refutes default-on curriculum. |
| H8 | A seconds-scale adaptation can improve a reasoning benchmark without hurting language/retrieval guard metrics. | reasoning benchmark with proof/answer checks and guard regression bounds; improvement claimed only on tasks whose evidence can be traced. |

An implementation can ship I1-I12 without proving any H item. Documentation
MUST NOT phrase H1-H8 as facts until the corresponding experiment report is
attached. The swarm's authored specs and code are infrastructure; they do not
provide empirical support for H1-H8.

---

## 6. Honest quality-claim decomposition

A single "accuracy" number hides which component changed. QWAN reports a
quality vector and an attribution table. For a query set `Q` with task labels
where available, decompose observed adapted-system score `S(A o B; Q)`:

```text
S_total(A o B) = S_language(B)
               + Delta_retrieval(K, B)
               + Delta_adapter(A_p, B)
               + Delta_task(A_t, B)
               + Delta_reasoning(B, R)
               + interaction_error
```

This is bookkeeping for claims, not an assertion that terms are additive.
Interactions can be negative (retrieval context can distract a tiny model;
an adapter can overfit and damage guard metrics). Attribution MUST be measured
by ablation, not inferred by adding component numbers.

### 6.1 Four claim channels

| channel | primary source | required metrics | claim allowed |
|---|---|---|---|
| base language competence | base only | next-token NLL/perplexity on held-out language set; format/grammar validity; fluency rubric | "base language score is X on set Y"; never credited to instant adaptation unless measured delta |
| retrieval knowledge | supplied corpus/index (+ optional retrieval adapter) | recall@k, MRR/nDCG, grounded answer accuracy, citation/source precision, abstention on out-of-corpus questions | "answers on corpus-covered questions improve" with citations and coverage |
| adapter personalization | adaptation examples/feedback | held-out per-user/task gain, win/tie/loss vs base, drift/regression on guard set, adapter size | "personalization delta is +X on held-out set Y" |
| reasoning intelligence | base graph/reasoner/rules; maybe a distilled delta | proof/answer correctness on reasoning suite, calibration/abstention, out-of-distribution suite | only the measured delta; instant training is not claimed to create new reasoning |

### 6.2 Guard metrics

Every adaptation evaluation MUST include a **guard set** representative of
base behavior that the adaptation is not meant to change. Default minimum:
language NLL on a fixed local slice, retrieval-only factual set, refusal /
abstention calibration, and empty/ambiguous-input behavior. A result is
`quality_gate = pass` only if all of the following hold, with exact thresholds
supplied in the evaluation config and recorded in the report:

1. Primary metric on the target held-out split improves over the no-adapt
   baseline by at least `min_gain` (method-specific default in
   `training-methods.md`) with paired bootstrap confidence interval not
   crossing zero when the split has at least 30 items;
2. Guard metrics do not regress beyond `max_guard_regression` (default
   `<= 1.0` percentage point for accuracy/F1, `<= 0.02` nats/token for NLL,
   `<= 0.03` ECE for calibration);
3. No NaN/Inf parameters or outputs, no structural validation failure, and no
   source/citation integrity failure;
4. Latency/RSS/artifact-size limits are met, and the budget report is complete;
5. Enough held-out items exist to make the claim; otherwise the result is
   `insufficient_evidence`, not a pass.

A `degraded` result may publish a retrieval-only or base-equivalent artifact
ONLY when it still passes guard checks and the manifest marks the omitted
adapter stage and reason. It MUST NOT be reported as a successful adapter
quality gain.

### 6.3 Reporting rules

- Report raw numerator/denominator for every rate; no metric without its
  split, sample count, and token count.
- Report base, adapted, and ablation variants on the same splits. If an
  ablation is too expensive to run inside the seconds budget, run it offline
  in the harness and label it as such.
- Report wall-clock median and p95, CPU time, peak RSS, artifact bytes, token
  count, steps, and hardware profile separately from quality.
- Do not call a model "better" when only training loss improved; report
  held-out task metrics and guard results.
- Do not claim "instant" for a run whose active wall time exceeded the
  declared budget or whose result is `batch_adaptation`.

---

## 7. Acceptance criteria for seconds-scale adaptation

A job is an **accepted seconds-scale adaptation** only when all applicable
criteria hold. The evaluator records each as a boolean with evidence.

### 7.1 Budget and resource acceptance

| ID | criterion |
|---|---|
| AC-B1 | `--budget-seconds` is in `[0.5, 60]`; default `5.0`; job wall time from start to commit (excluding explicit TUI pause, recorded separately) is `<= budget_seconds + 0.25 s` tolerance for final atomic rename/fsync. |
| AC-B2 | The job stops before beginning any microbatch or index block whose conservative cost estimate cannot fit the remaining deadline, unless the block is non-preemptible and its measured overrun is recorded; in no case may it commit after the hard deadline. |
| AC-B3 | Trainable parameters and optimizer state satisfy section 2.4 limits unless `batch_adaptation` is explicitly set. |
| AC-B4 | Peak RSS above mapped base `<=` configured limit, measured or estimated with source labeled. |
| AC-B5 | Artifact size and knowledge-delta size are reported and within configured limits. |
| AC-B6 | No network socket, hosted API, external model, or subprocess download is used. |

### 7.2 Correctness and lifecycle acceptance

| ID | criterion |
|---|---|
| AC-C1 | Base fingerprint, format version, tensor/graph references, shapes, dtypes, and quantization parameters validate before and after artifact creation. |
| AC-C2 | Base file bytes and mtime are unchanged; artifact is written to a temporary path and committed atomically. |
| AC-C3 | The artifact can be loaded and unloaded independently; the base still runs unchanged with the adapter disabled. |
| AC-C4 | Cancellation (SIGINT/API cancel) stops within 250 ms at a safe boundary, leaves no active artifact, and cleans temporary files; a previously active artifact remains active. |
| AC-C5 | Re-running with the same deterministic-mode inputs (same base, corpus bytes, seed, step/token horizon, toolchain) produces identical semantic artifact bytes; timestamps/job ids that are informational are excluded or bounded by the deterministic mode. |
| AC-C6 | A time-budgeted run records `deterministic=false`, the actual step count, and stop reason; it is not compared byte-for-byte across machines. |
| AC-C7 | Rollback to the prior active artifact succeeds using only registry metadata and intact prior bytes. |

### 7.3 Quality and honesty acceptance

| ID | criterion |
|---|---|
| AC-Q1 | A no-adapt/base baseline and at least one ablation are recorded (or an explicit `baseline_exceeded_budget` reason with offline results referenced). |
| AC-Q2 | Primary target metric and all guard metrics are reported with sample counts and confidence intervals where applicable. |
| AC-Q3 | Target improvement meets the configured `min_gain`; guards meet regression caps; otherwise result status is `insufficient_evidence` or `quality_gate_failed`, never `ok` with a quality claim. |
| AC-Q4 | The report separates language, retrieval, personalization, and reasoning channels per section 6 and does not attribute base capability to the adaptation. |
| AC-Q5 | If the adapter stage is skipped or degraded, the manifest and result expose it; no silent fallback is allowed. |
| AC-Q6 | Any hypothesis claim cites an experiment ID and status; unverified hypotheses are labeled unverified. |

### 7.4 Failure semantics

| condition | required result | commit? |
|---|---|---|
| invalid base, corpus, or config | `validation_error`, exit 4 | no |
| budget cannot fit minimum viable plan | `budget_infeasible`, exit 8 | no |
| deadline reached before validation | `budget_exceeded`, exit 8 | no (unless a previously validated retrieval-only degraded result is explicitly finalized within deadline per method) |
| quality gate fails | `quality_gate_failed`, exit 7 (or structured `ok=false` for API) | no unless `--allow-degraded-retrieval` and retrieval-only guard pass |
| cancel / interrupt | `cancelled`, exit 130 | no |
| success / degraded accepted | `ok` / `degraded_ok`, exit 0 | yes, atomically |

`degraded_ok` is a non-default policy chosen at plan time. It may commit only
a retrieval-only knowledge delta (or base-equivalent metadata) after guard
evaluation; it MUST NOT commit an unvalidated adapter or fast-weight state.

---

## 8. Operating boundaries and non-goals

- Seconds-scale work is small-corpus/adaptation scale. A 100 MB corpus cannot
  be indexed and trained inside 5 s on `LAPTOP_100USD_R0`; the planner reports
  that and offers a longer batch job or a subset.
- One-pass does not imply information-theoretic omniscience: facts absent from
  the corpus cannot be learned from retrieval, and rules not supported by the
  corpus/pipeline are not emitted.
- Fast weights are session state, not a second base model; they do not survive
  a process restart unless snapshotted, and snapshots are not active until an
  explicit adapter/commit path accepts them.
- Deterministic outputs require fixed horizons. A wall-clock stop is
  inherently timing-dependent; the spec reports this instead of promising
  impossible cross-machine byte identity.
- Evaluations on synthetic/demo data are labeled as such and never count as
  evidence for H1-H8.
