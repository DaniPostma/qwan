# QWAN Training Methods

Status: normative, Run 3 schema `training.methods.v1`.
Authority for the thesis, budgets, and acceptance language is
[`training-thesis.md`](training-thesis.md). Formats and lifecycle are in
[`training-adapters.md`](training-adapters.md); the one-pass workflow is in
[`training-onepass.md`](training-onepass.md); C++ interfaces are in
[`training-api.md`](training-api.md).

Every method below is a contract over the shared C++ API. All methods:

- receive a read-only base binding and a `Budget` (wall seconds, FLOPs estimate,
  memory, tokens, steps) and use the shared `BudgetMeter`;
- use `qwan::train::SplitMix64` or a seed derived from the job seed through
  `SplitMix64::mix`; no standard-library distribution or address-derived seed;
- compute parameter gradients in `f32` per `neural-ir.md` section 9; f16/i8/i4
  base tensors are promoted for forward/backward where a gradient needs them,
  and quantized base weights never receive gradients;
- never mutate the base; write only their declared artifact through an
  atomic commit (section 9);
- emit progress hooks and a budget report (`training-api.md`); and
- fail explicitly when the budget cannot cover a method's minimum viable
  work. A method MUST NOT silently switch to another method; the orchestrator
  may choose a documented fallback during planning and record it in the
  manifest.

Method identifiers are stable strings:

`ADAPTER_LORA`, `FAST_WEIGHT_TTT`, `ONEPASS_COMPILE`, `RETRIEVAL_LEARN`,
`DISTILL_TINY`, `FEWSHOT_GRAD`, `SECOND_ORDER_HF`.

---

## 0. Common parameterization

### 0.1 Selected linear nodes and low-rank deltas

Let a target graph node be a `LINEAR` node (`op 5`) with input width `d_in` and
output width `d_out`, weight tensor `W` shaped `[d_out, d_in]` (row-major in
the canonical qbin layout), optional bias `b` shaped `[d_out]`, and semantics
from `neural-ir.md`:

```text
y_base = x W^T + b
DeltaW = scale * B A,   A in R^{r x d_in}, B in R^{d_out x r}
y      = x (W + DeltaW)^T + b + delta_b
       = y_base + scale * (x A^T) B^T + delta_b
scale  = alpha / r
```

- `W` is frozen. If `W` is quantized, kernels dequantize per qbin scale and
  zero-point rules for computation only; the mapped tensor bytes are never
  modified.
- Default `r = 8`, permitted `1..32`; `alpha` default `r` (so `scale = 1`),
  permitted `0.0625..4 * r`; `delta_b` is optional, default disabled.
- Additional optional vectors `delta_norm_weight` may be trained only for
  `RMSNORM`/`LAYERNORM` weight/bias inputs named in the adapter target list.
  They are stored as float vectors in the same adapter record.
- Default target selection is deterministic and bounded: rank all `LINEAR`
  nodes by decreasing topological depth from the output (output-adjacent
  first), prefer same-width projection nodes over wider MLP nodes, then add
  nodes in stable node-name order until the trainable-parameter cap (2% of
  base non-embedding weights, section 2.4 of the thesis) would be exceeded.
  An explicit `targets` list of node names overrides selection and MUST name
  existing `LINEAR` nodes; unknown/unsupported targets are validation errors.
- Initialization deterministically derives a per-target seed from
  `(job_seed, target_name, "A")` and `(job_seed, target_name, "B")`.
  `A ~ N(0, 1/sqrt(d_in))` using Box-Muller from `SplitMix64`; `B = 0`; bias
  and norm deltas are zero. Therefore step 0 has exactly zero delta.

### 0.2 Common training loop elements

- Losses come from the base graph's forward pass: `CROSS_ENTROPY` (with
  `ignore_index` and reduction as in the graph) or `MSE`. Methods that support
  masked/self-supervised data use the Run 1 `MLM` or causal shifted objective
  from `src/train/self_supervised.hpp`; no new objective semantics are invented
  in this document.
- Each microbatch's gradients are accumulated in `f32` with valid-token or
  valid-example weighting. Global L2 gradient clipping default `max_grad_norm
  = 1.0`; elementwise clip default off. The RNG for masking/noise is seeded
  per `(job_seed, step, microbatch)` and is independent of wall-clock time.
- Evaluations run under the same tokenizer and deterministic split assignment.
  Split membership is a pure function of content hash and split salt, never
  random at run time.
- Unless stated otherwise, optimizer defaults are AdamW: `lr = 5e-4` for
  adapters/few-shot/distillation, `beta1 = 0.9`, `beta2 = 0.999`, `eps =
  1e-8`, `weight_decay = 0.0`, gradient clip `1.0`. Learning-rate schedules
  are the Run 1 schedules; default `Constant` for tiny budgets and `Cosine`
  with `warmup_steps = ceil(0.1 * planned_steps)` when a deterministic step
  horizon is declared.
- Early stopping (when eval data exists) checks every `eval_every_steps`
  (default `max(1, min(50, planned_steps / 4))`) and stops after patience 2
  evaluations without improvement greater than `min_delta = 0.002` relative
  to the best validation loss. No evaluation result is fabricated when no
  eval split is available; in that case the report labels `val_loss = null`.

### 0.3 Minimum viable data

Numbers are method defaults and may be lowered by explicit config only with
`allow_tiny_data=true` recorded in the manifest. They are not quality claims.

| method | minimum data | recommended |
|---|---|---|
| `ADAPTER_LORA` | 1 batch with >= 32 valid tokens/examples | >= 256 valid tokens or 32 labeled examples |
| `FAST_WEIGHT_TTT` | >= 64 tokens in session | >= 512 tokens / a stream |
| `ONEPASS_COMPILE` | >= 1 readable source with >= 1 non-empty document | >= 16 KiB text |
| `RETRIEVAL_LEARN` | existing index + >= 8 query/relevance pairs or >= 32 documents for pseudo-queries | >= 64 labeled queries |
| `DISTILL_TINY` | >= 1 batch >= 64 valid tokens and a local teacher | >= 2,000 tokens or 64 teacher-scored examples |
| `FEWSHOT_GRAD` | k >= 1 labeled example | 4..32 examples |
| `SECOND_ORDER_HF` | same data as the wrapped parameter method, >= 4 trainable scalars | wrapped adapter/few-shot with <= 100k trainable params |

Zero valid tokens, empty examples, or all-ignored labels are validation
errors, not zero-loss successes.

---

## 1. `ADAPTER_LORA` — low-rank persistent adapters

### 1.1 Purpose and inputs

Trains low-rank deltas (section 0.1) on a frozen base for personalization,
format/task specialization, or a compact knowledge-behavior adapter.

Required inputs: base binding, `AdapterConfig`, data split (token sequences
with optional labels or masked spans), budget, seed. Optional: initial adapter
to continue (must match base fingerprint and target shapes), eval split.

### 1.2 Algorithm

1. Validate base fingerprint, target nodes, tensor shapes, rank/alpha, and
   parameter cap. Materialize adapter parameter buffers `A_l`, `B_l` (`f32`),
   optional bias/norm deltas, gradient buffers, and optimizer state.
2. For each deterministic batch/example selected from the split:
   - run base graph with adapter terms active (`y` formula above);
   - compute loss from graph loss op; backward through loss and adapter
     branches only; do not allocate/store gradients for frozen base tensors;
   - accumulate microbatch gradients; step on accumulation boundary.
3. Optimizer step: clip as configured, update adapter parameters, apply
   schedule; early stop per 0.2. Base weights remain untouched; activation
   gradient through the frozen prefix is not needed unless a selected target
   is earlier than another selected target (then backprop through the base
   path up to the earliest selected target is required, and the cost model
   uses `f = depth_of_earliest_target / L`).
4. After training, run the evaluation harness on base and adapted variants
   with adapters enabled/disabled. Only if quality and guard gates pass (or
   explicit `degraded_ok` retrieval rule applies; adapters are never committed
   as degraded) serialize `QADP` with method `ADAPTER_LORA`.

### 1.3 Memory and compute budget

For `N_adp = sum_l (r * d_in,l + r * d_out,l) + optional vector sizes`:

- persistent adapter payload (f32, before optional f16/i8 storage) = `4 *
  N_adp` bytes; f16 = `2 * N_adp`; sparse/quantized storage optional per
  `training-adapters.md`.
- training state = parameters `4 N_adp` + gradients `4 N_adp` + AdamW moments
  `8 N_adp` = `16 N_adp` bytes, plus activations.
- activation working set is bounded by microbatch `b`, sequence `T`, model
  width `d`, layers backpropagated `L_b`: approximate `4 * b * T * L_b * d *
  K` bytes with `K` in `{2,3,4}` for saved linear/norm/attention intermediates;
  implementations SHOULD use activation checkpointing when the estimate
  exceeds the state limit. The metered peak RSS is authoritative.
- compute estimate: `steps * B * T * (F_fwd + F_bwd(f)) + 6 * N_adp * steps`
  from thesis section 3.2; `F_fwd` is paid on the full base; `f` is the
  deepest required gradient path as above.
- default cap example (`B0`, `d=256`, 6 layers, rank 8, `q/k/v/o` on the
  last two blocks): `N_adp = 4 projections x 2 blocks x (8*256 + 8*256) =
  32,768` parameters, below the 2% cap of 94,400. All six layers of
  `q/k/v/o` would be `98,304`, so the planner stops at the cap.

### 1.4 Failure modes and required handling

| failure | detection | required behavior |
|---|---|---|
| base/fingerprint mismatch | canonical fingerprint differs | fail `BASE_MISMATCH`, no artifact |
| target node missing or not `LINEAR` | validation against graph/tensor directory | fail `INVALID_TARGET` |
| shape/rank incompatible | `W` shape does not match `d_out,d_in` | fail `SHAPE_MISMATCH` |
| parameter cap exceeded | planner count vs cap | fail `PARAM_LIMIT` (or require batch-mode override) |
| divergence / NaN | non-finite loss, grad norm, or parameter after step | abort stage, restore last good/internal snapshot, fail `NUMERICAL_DIVERGENCE`; never commit |
| overfit / guard regression | guarded eval fails while train loss falls | reject artifact, report train-vs-heldout gap |
| target selection too early | gradient path cost estimate exceeds budget | reject plan or reduce origins before starting; do not silently drop selected layers after training |
| deadline | meter check before microbatch | stop; if no validated adapter, fail `BUDGET_EXCEEDED` |

### 1.5 Artifact

One `QADP` record with kind `ADAPTER_LORA`, base fingerprint, target specs,
rank/alpha, tensors, optional vectors, metadata (step count, seed, data
digests, budget report digest), and integrity fields. Stacking/merge rules are
in `training-adapters.md`.

---

## 2. `FAST_WEIGHT_TTT` — fast weights and test-time training

### 2.1 Purpose and semantics

Fast weights are **session state**, not a persistent model change. They add a
small writable low-rank branch on selected linear nodes and update it from
self-supervised prediction on the incoming stream (test-time training). A
snapshot may be persisted as a non-active `QFWP` for diagnostics or resume;
activating it requires conversion/consolidation through an admitted adapter
path (section 2.5).

### 2.2 State and forward rule

For each selected target `l`, keep `A_t` (`r x d_in`) and `B_t`
(`d_out x r`) initialized deterministically: `A_t = A_init` from seed, `B_t =
0`. The effective branch is the same low-rank form as section 0.1 with
`scale = alpha/r`. `A_init` is per-target and session-seed derived; it is not
trainable by inner updates until the first update. Optional `state_norm_cap =
4.0` (Frobenius norm per matrix, configurable 0.1..32).

State is scoped by `(session_id, base_fingerprint)`. A new session MUST start
from the initial state or a restored snapshot with the exact same base
fingerprint and target schema. Concurrent sessions MUST NOT share mutable
fast-weight matrices; each has its own copy or immutable snapshot + private
copy-on-write state.

### 2.3 Algorithm

1. `reset(state)`: initialize `A_t,B_t`, update counter `u=0`, clear recent
   segment buffer.
2. Observe stream tokens in segments of `S` tokens (default `S = 32`, allowed
   `8..128`). For each complete segment `x_{1:S}`:
   - run forward on the base plus current fast branch, producing next-token
     logits for positions `1..S-1` (or MLM masks derived from the session
     seed for non-causal use);
   - compute self-supervised loss `L_ttt` only over the segment's valid
     targets (same cross-entropy/MSE op semantics);
   - backpropagate only to `A_t,B_t`; clip gradient norm to `1.0`;
   - update once per segment with SGD (no momentum): `A_t <- decay*A_t -
     lr_ttt*g_A`, `B_t <- decay*B_t - lr_ttt*g_B`, then clamp each matrix to
     `state_norm_cap` by global scaling if needed. Defaults `lr_ttt = 0.01`,
     `decay = 0.99`, permitted ranges lr `[1e-4, 0.1]`, decay `[0.9, 0.999]`.
   - increment `u`; apply the updated state to subsequent tokens.
3. On an incomplete final segment, either run no update or update on the
   available positions according to `partial_segment_update` (default false).
   Never read tokens from the future of the stream: an update from segment `j`
   may influence only segments `> j`.
4. Session logging records `L_before`, `L_after`, `u`, drift `||A_t,B_t||`,
   reset count, and timing. If `L_ttt` is non-finite or state norm exceeds cap
   after clamp, reset the session state and emit a warning; repeated resets
   beyond 3 abort the job (`FAST_WEIGHT_UNSTABLE`).

A snapshot (`QTRAIN1` package with primary payload `FAST_WEIGHT`, body magic
`QFWP`) stores `A_t,B_t`, target schema, base fingerprint, `u`, session seed,
update count, clamp config, and digest. It does not contain gradients,
optimizer buffers, or raw stream tokens by default.

### 2.4 Memory and compute budget

- state params `N_fw = sum_l 2*r*(d_in+d_out)`; state + gradients = `8 N_fw`
  bytes; no Adam moments in the default SGD-TTT mode. Optional Adam mode uses
  `16 N_fw` total and MUST be explicitly requested.
- default state cap 8 MiB; for `r=4`, `d=256`, 4 projection nodes, `N_fw ~=
  8,192` params = 32 KiB; well below cap. A config exceeding cap fails
  `STATE_LIMIT`.
- compute per segment = base forward `S * F_fwd` (already required to serve
  the session) + fast-branch forward/backward `~ S * 4 N_fw` + one update.
  TTT therefore adds small overhead to serving; offline stream training
  charges `tokens * F_fwd` and does not need full base backprop.
- updates `u` are O(tokens/S). In the reference budget, a 512-token session
  at `B0` costs `~512 * 12.6 MFLOP = 6.5 GFLOP` forward plus `<0.1 GFLOP` fast
  updates, fitting in `1 s` at 12 GFLOP/s planning throughput.

### 2.5 Consolidation, composition, and limits

- Fast weights may sit **on top of** a persistent adapter set. Evaluation
  order: base + persistent adapters + session fast weights. The same target
  node may have both; deltas add. Ordering is fixed by manifest.
- A `QFWP` snapshot is never automatically loaded as a model adapter. To make
  its effect persistent, run an explicit `FREEZE_FAST_WEIGHT` commit:
  convert `(A_t,B_t)` to a `QADP` kind `ADAPTER_LORA` at the same target/rank
  (scale normalized so `scale*B_t*A_t` is preserved; if `r` exceeds 32,
  truncate by a documented SVD-free deterministic rule or reject), then run
  the normal adapter evaluation and registry commit. This conversion is a
  separate job/stage and counts against its own budget; a snapshot without
  passed evaluation is not activatable.
- `reset` is mandatory on session boundary, user switch, or base change.

### 2.6 Failure modes

| failure | detection | handling |
|---|---|---|
| cross-user contamination | same session state reused after user switch | forbidden by session key; API rejects reuse; reset mandatory |
| state drift/forgetting | loss worsens over segments or norm at cap for > 3 updates | decay/clamp; reset after threshold; report drift; no persistence claim |
| update on future tokens | segment used before update timestamp ordering check | reject implementation as contract violation; log error |
| non-finite gradient/state | finite check after backward/update | reset state, warn; abort after repeated |
| state too large | `N_fw` over cap or snapshot size over limit | fail `STATE_LIMIT` |
| snapshot base mismatch | fingerprint/target schema differ | fail `BASE_MISMATCH`; do not partially load |
| latency spike | p95 update > 50 ms or over budget | disable updates for remaining budget and report `fast_weight_suspended`; session forward continues base-only |

---

## 3. `ONEPASS_COMPILE` — one-pass knowledge compilation

### 3.1 Purpose and inputs

Turns one streamed file, directory, or corpus record stream into a knowledge
delta (and optionally a low-rank adapter) without re-reading source bytes.
The full pipeline, curriculum, early stopping, scoring, and CLI contract are
normative in [`training-onepass.md`](training-onepass.md). This section states
the method-level contract.

### 3.2 Contract summary

- Input: a local `CorpusSource` implementing the read-once cursor protocol;
  no network; each record has stable source ID, offset range, content hash,
  and bytes. Deduplicate by content hash in first-seen order.
- Stages: validate/sniff -> normalize/chunk -> extract/index -> pseudo-example
  stream -> optional `ADAPTER_LORA` (frozen base) -> validation -> compile
  knowledge delta (`training-adapters.md`) and/or adapter -> evaluate.
- Curriculum: a bounded lookahead window only; no second pass and no source
  rewind. When the input is a non-seekable pipe, only stream order is allowed.
- Gradients: accumulation across pseudo-examples; default microbatch 4
  examples, accumulation until >= 256 valid tokens or deadline check; average
  by valid tokens; optimizer AdamW, lr `5e-4`, clip `1.0`.
- Early stopping: deterministic validation reserve (default 1/16 of records
  by hash) evaluated at most every 2,048 tokens or 250 ms; patience 2 checks,
  relative `min_delta = 0.002`; always also bounded by wall/token/step budget.
  Reserve records are never trained on.
- Quality scoring: per `training-onepass.md` section 7; retrieval knowledge
  quality and adapter loss are reported separately; an adapter is only emitted
  if its gate passes, otherwise result is retrieval-only `degraded_ok` if
  allowed and guards pass.
- Output: knowledge delta with doc/term/posting/pattern/rule records and
  provenance, optional `QADP` kind `ADAPTER_LORA`, manifest and budget report.
  No adapter is required for corpus knowledge to be useful.

### 3.3 Memory and compute budget

- Streaming index memory uses the overflow-safe qbin tables: doc content is
  held as bytes up to `--max-doc-bytes` (default 2 MiB per job, spill to a
  temporary file beyond it), terms/postings built with bounded hash tables.
  Peak RSS above base MUST stay under the configured state limit; the meter
  samples RSS or uses allocator accounting (source labeled).
- Read once: bytes read <= source length; disk write of spill/temp kept under
  `max_spill_bytes` (default 256 MiB) and deleted on success/failure.
- Compute: extraction/index estimated from thesis section 3.1 at `0.75 MB/s`
  planning; tokenize at `2 Mtokens/s`; optional adapter uses `F_step` from
  section 1.3 over selected pseudo-examples. If knowledge index alone exceeds
  budget, reduce admitted bytes by deterministic prefix: stop at the byte cap
  and mark `truncated=true` with the last consumed source offset. Do not read
  ahead solely to learn total source size; a stat/size check declared before
  reading is metadata, not source consumption.
- Failure: unreadable source, invalid path, duplicate-only corpus, zero
  extractable docs, index table limits, spill I/O error, adapter gate failure,
  deadline. Details in `training-onepass.md`.

---

## 4. `RETRIEVAL_LEARN` — retrieval-augmented learning

### 4.1 Purpose and scope

Learns a small, persisted retrieval calibration from supplied qrels or
unsupervised pseudo-queries against the base/additional BM25 index. It does not
train the base and does not claim to inject facts absent from the index.
Default parameters are a bounded sparse **term boost** table and optional
`k1`,`b` calibration; an optional query projection adapter is allowed only if
the runtime exposes an embedding/rerank path (capability bit `retrieval_rerank`).

### 4.2 Algorithm

1. Require a readable index (sections 64-70) or compile one first with
   `ONEPASS_COMPILE`. Verify tokenizer fingerprint matches the base.
2. Build query set `Q`: labeled `(query_tokens, relevant_doc_ids)` if supplied;
   otherwise deterministic pseudo-queries from documents: select seed term(s)
   by document TF-IDF rank and form a short token sequence under the same
   tokenizer. Record provenance `pseudo_query=true`; pseudo-qrels are weaker
   evidence and MUST be labeled as such.
3. Score candidates with the BM25 formula of `qbin-v2.md` section 15.1 using
   `k1,b`. For each query compute candidate docs from the union of postings for
   query terms plus deterministic hard negatives (next-ranked non-relevant
   docs, capped 8).
4. Train sparse boosts `u[t]` (one scalar per selected term `t`, max 4,096
   terms) and optionally `(k1,b)` with pairwise logistic loss:
   `L = mean log(1 + exp(-(s_pos - s_neg))) + lambda * ||u||^2`, where
   `s_d = BM25(q,d;k1,b) + sum_{t in q cap doc} u[t] * idf(t)`.
   Optimize by deterministic full-batch gradient/coordinate steps (AdamW or
   exact line search); default 40 steps, lr `0.05`, `lambda = 1e-3`. Clip
   boosts to `[-2, 2]` (configurable `max_boost`), `k1` to `[0.2, 4.0]`, `b`
   to `[0, 1]`, and validate the index config after any change.
5. Evaluate on held-out queries and index split with the harness. Report
   recall@k, MRR@k, nDCG@k, and downstream grounded-answer/citation precision.
   Pseudo-query training MUST include a held-out document/query split and
   guard query set; no pseudo-random leakage across splits by content hash.

### 4.3 Memory, data, and budget

- term boosts: at most 4,096 x (4-byte value + 4-byte token string id/hash) ~=
  32 KiB; query/candidate temporaries bounded by `max_candidates=64` and
  `max_query_terms=32` per query.
- compute dominated by BM25 scoring over candidate docs; estimated as
  `queries * (candidate_docs * avg_postings_work)` plus index build if any.
  No base forward/backward required for sparse calibration.
- data: at least 8 query/relevance pairs or 32 documents for pseudo-queries;
  qrels file format JSONL `{query, relevant_doc_ids[], split}`; doc IDs resolved
  through section 70 map. Unknown doc IDs fail validation.
- artifact: `QADP` kind `RETRIEVAL_SPARSE` with sparse boost pairs sorted by
  term string ID, optional `k1_b` values, index fingerprint, and split digest.
  Runtime hook adds boosts to retrieval scores before ranking; if the runtime
  lacks the `retrieval_boost` capability, the artifact is inactive and MUST
  NOT be reported as improving answers.

### 4.4 Failure modes

| failure | handling |
|---|---|
| no index / tokenizer mismatch | validation error; run `ONEPASS_COMPILE` first or fix base |
| qrels IDs absent / duplicate docs | validation error with IDs listed (bounded) |
| no positive or negative candidates | skip query; if none usable, fail `INSUFFICIENT_DATA` |
| boost overfit / held-out recall falls | clip/L2, reject quality gate, never commit |
| index changed after artifact | fingerprint mismatch; reject binding until re-evaluated |
| capability absent at runtime | bind returns `UNSUPPORTED_CAPABILITY`; artifact stays registered but inactive |

---

## 5. `DISTILL_TINY` — distillation to a tiny active model

### 5.1 Teacher and student contract

- **Teacher:** by default the local base itself, optionally with a retrieval
  context and/or a local `teacher.qbin` explicitly supplied by path. Any
  teacher MUST be a local qbin artifact validated on the same machine; external
  models/APIs/network are prohibited. If the teacher tokenizer differs from the
  base/student tokenizer, validation fails `TOKENIZER_MISMATCH`; no implicit
  vocabulary mapping is allowed.
- **Student:** default is a low-rank `ADAPTER_LORA` delta on the frozen base
  (the "tiny active model" is the active adapted path; its trainable state is
  bounded). The second mode, `student=qbin_template`, creates a tiny student
  graph from a supplied local pretrained template and trains it under the same
  frozen-budget contract. A from-scratch student template without pretrained
  initialization is permitted only with `--allow-scratch-student` and is then
  labeled `instant=false` because its quality cannot be supported by a
  seconds claim.

### 5.2 Objective

For each valid position with teacher distribution `p_T`, hard label `y`, and
student logits `z_S`:

```text
p_S = softmax(z_S / tau)
L_ce = CE(z_S, y)                         (0 if no hard label)
L_kd = tau^2 * KL(p_T^tau || p_S^tau)
L    = lambda_ce * L_ce + lambda_kd * L_kd
```

Defaults: `tau = 2.0`, `lambda_ce = 0.2`, `lambda_kd = 1.0`. Use full-vocabulary
KL when `vocab_size <= 32768` and batch logits fit memory. For larger vocab or
tight memory use exact top-k reconstruction: teacher returns top-k indices and
logits plus full log-sum-exp; student probabilities on those indices plus
`p_tail = 1 - sum_topk p_S`; `L_kd` is KL over top-k distribution with the
residual mass bucket. `k` default 32, minimum 8; the teacher tail probability
is computed from the residual. A top-k report MUST include `kd_mode="topk"` and
`topk_k`; it MUST NOT be described as full KL unless `p_tail` is handled as
above.

Teacher forward pass cost is charged to the budget. When teacher = base with
retrieval context, retrieval must be deterministic per example and its context
tokens count in sequence length; no access to held-out targets.

### 5.3 Algorithm

1. Stream examples from the corpus/selected split; tokenize once; reserve
   validation split by content hash. For each example, run teacher (with
   configured retrieval context if any), obtain top-k/lse or full logits;
   cache teacher targets only within a bounded cache (default 64 MiB or one
   batch, whichever is smaller).
2. Run student forward/backward on same inputs; compute `L`; accumulate and
   step. For student=`qbin_template`, all student float tensors in the declared
   template are trainable only if within the parameter cap; otherwise only
   the output/selected layers are trainable or the plan is rejected.
3. Early stop on validation KD/CE loss as in section 0.2; stop if teacher
   quality guards fail or teacher outputs are non-finite.
4. Evaluate student as standalone active model and as delta, with base and
   teacher baselines; run guard set; KD loss improvement alone is insufficient
   for acceptance without task evidence.

### 5.4 Memory and compute budget

- teacher forward: one forward pass per example at `F_fwd(teacher)`; student
  forward/backward at student cost; total default `examples * (F_fwd_T +
  F_step_S)`.
- logits memory: `b * T * V * 4` bytes for full mode; planner rejects full mode
  if this exceeds `--logit-cache-mb` (default 64 MiB) and uses top-k. Top-k
  memory `b * T * k * 8` bytes plus indices.
- adapter student state same as section 1.3; template student state is bounded
  by `--max-trainable-params` default 250,000 (or 2% of template, whichever
  smaller) and optimizer cap 64 MiB.

### 5.5 Failure modes

- teacher/student tokenizer mismatch -> `TOKENIZER_MISMATCH`;
- external or missing teacher path -> validation error; never fall back to an
  external model;
- teacher logits non-finite or top-k indices out of range -> abort;
- teacher/student collapse (student predicts uniform / teacher tail NaN) ->
  reject and report diagnostics;
- student exceeds parameter/state cap -> `PARAM_LIMIT`;
- KD loss improves while held-out task/guards fail -> `quality_gate_failed`;
- teacher forward too slow for remaining budget -> planner rejects or reduces
  examples and reports `budget_infeasible` / `truncated`; no partial student
  commit without evaluation.

---

## 6. `FEWSHOT_GRAD` — few-shot / one-shot gradient steps

### 6.1 Contract

Given `k` labeled examples (`k=1` is one-shot, `2..64` few-shot) in a task
format (token sequences with per-token labels, or prompt/response pairs with
loss mask on response), train a fresh `ADAPTER_LORA` on the support set with
a small fixed number of inner gradient steps. The adapter is then evaluated on
a **separate** held-out query set; support-set fit is never reported as
generalization.

### 6.2 Algorithm

1. Validate examples (same tokenizer, non-empty labels, no empty support);
   build deterministic support order (source order by default; shuffle only
   with explicit seed and `shuffle=true`).
2. Initialize fresh adapter per section 0; defaults: rank `<= 8`, targets last
   block's projection nodes (or explicit), `lr=5e-4`, AdamW, `grad_accum =
   max(1, ceil(k / microbatch))`, `max_inner_steps = clamp(4*k, 1, 16)` for
   `k<=4`, otherwise `min(32, 2*k)`. One-shot default: 4 optimizer steps over
   the single example; each step is charged.
3. For each inner step, compute masked loss, clip `1.0`, step. No base
   parameter updates. If `k>=2`, optionally hold out one support example for
   internal early stopping only when `k>=4`; otherwise no internal validation.
4. Persist `QADP` kind `ADAPTER_FEWSHOT` with support digests/count and (only
   with explicit `--store-provenance`) example provenance; raw example text is
   NOT stored by default. Evaluate on held-out set; apply quality gates and
   guard set. One-shot results carry `n_support=1` and `statistical_power=
   insufficient` in reports; they may pass a configured task gate but MUST NOT
   be described as reliable generalization.

### 6.3 Budget and failure modes

- compute `<= steps * (k/P) * (F_fwd + F_bwd(f))`; state same as section 1.3
  (tiny). Planner refuses if minimum `steps=1` over the support exceeds budget.
- one-shot/noisy labels, prompt-format mismatch, all labels ignored, support
  too large to fit, adapter overfits (train loss down, heldout none), missing
  labels -> validation/quality failure. Never "fix" by tuning on the held-out
  set; that leaks evaluation and is forbidden.

---

## 7. `SECOND_ORDER_HF` — Hessian-free / second-order optimizer

### 7.1 Position in the catalog

`SECOND_ORDER_HF` is a **parameter-method modifier** that can wrap
`ADAPTER_LORA`, `FEWSHOT_GRAD`, or `DISTILL_TINY` (adapter student). Chosen
as a standalone method, it implies `ADAPTER_LORA` with the shared
self-supervised objective and MUST say so in the manifest.

### 7.2 Algorithm: Gauss-Newton Hessian-free

Let `theta` be the trainable adapter/student parameter vector of length `N`
(`N <= 100,000` default, hard cap 250,000) and `L(theta; batch)` the mean
loss. At each outer iteration:

1. Compute loss and gradient `g = grad L(theta)` using the standard backward
   path. Maintain a deterministic batch cursor; use the same examples as the
   wrapped method would at that step.
2. Define `H = J^T J + damping * I` where `J` is the Jacobian of the model
   output residuals on the current batch; if the implementation uses a
   Hessian (not Gauss-Newton), it MUST document `hvp_objective` and handle
   indefinite curvature. Default `damping = 1e-2`, permitted `1e-6..1e2`.
3. Solve `H p = -g` by truncated conjugate gradient: `cg_iters` default 4,
   max 12; relative residual tolerance `0.1`; stop on non-positive curvature
   for non-GN Hessians (use steepest descent fallback). Each iteration invokes
   the HVP callback once.
4. HVP contract: `hvp(theta, v, out, stats)` returns deterministic
   `(H v)` for the configured damping. Reference `hvp_mode="pearlmutter"`
   computes forward directional derivative of the gradient. A fallback
   `hvp_mode="central_fd"` may use
   `(grad(theta + eps*v) - grad(theta - eps*v)) / (2 eps)` with
   `eps = 1e-6 * (1 + ||theta||) / max(1, ||v||)`; it MUST be recorded, costs
   two gradient passes per HVP, and is a research-quality fallback rather than
   a claim of exact second-order behavior.
5. Candidate step: `p` clipped to `max_step_norm` (default `0.1 *
   sqrt(N)`, permitted `1e-3..10 * sqrt(N)`). Backtracking line search with
   `alpha in {1, 1/2, 1/4, 1/8}` evaluating `L(theta + alpha*p)`; accept the
   first Armijo decrease `L_new <= L_old + c * alpha * g^T p` with `c=1e-4`.
6. If no candidate decreases loss or products are non-finite: reject step,
   increase damping `x10` (max 3 times); if still failing and
   `fallback_optimizer` is configured, take one AdamW step with the same
   gradient and record `fallback_steps += 1`; otherwise fail
   `SECOND_ORDER_STALLED`. Never update with a non-finite candidate.
7. Early stop on validation loss as in section 0.2; report inner CG stats
   (`cg_iters`, residual, curvature breakdown), HVP count, line-search
   evaluations, fallback count, and effective FLOPs.

### 7.3 Budget

- outer step reference cost: `1` gradient + `cg_iters` HVPs (Pearlmutter HVP
  is roughly one forward-over-reverse pass, estimate `2 * F_step`; central-FD
  is `4 * F_step` per HVP) + up to 4 loss-only forward evaluations. Planner
  uses a conservative `2.5 * (1 + cg_iters) * F_step` per outer step and
  refuses if even 1 outer step with `cg_iters >= 1` cannot fit.
- memory: parameters/gradients/optimizer states as wrapped method plus CG
  vectors (`4` vectors of `N` f32 = `16N` bytes) and HVP workspace; no explicit
  dense Hessian (`N^2` memory is forbidden). Default total extra cap 16 MiB.
- eligibility check: `N > 100,000` -> plan rejection unless explicit
  `allow_large_hf` and `batch_adaptation`; if Hessian workspace exceeds cap,
  reject rather than allocate.

### 7.4 Failure modes

| failure | handling |
|---|---|
| `N` too large / workspace cap | reject plan `PARAM_LIMIT`, or fall back to configured first-order optimizer with manifest flag |
| HVP non-deterministic/finite failure | abort outer step; damping retry then fail `NUMERICAL_DIVERGENCE` |
| indefinite curvature / CG breakdown | fallback steepest descent or AdamW if enabled; record |
| line search fails repeatedly | damping retries/fallback; after limit fail `SECOND_ORDER_STALLED` |
| budget consumed by HVP passes | meter stops before next outer step; commit only if validated result already exists, else `BUDGET_EXCEEDED` |
| reported speedup ignores HVP/line-search cost | contract violation: reports MUST include all passes and FLOPs |

H6 (second-order advantage) remains a research hypothesis until the equal-FLOP
harness establishes it.

---

## 8. Choosing a method (decision procedure)

The orchestrator selects in this order and records why alternatives were
rejected:

1. **Labeled tiny support set (`k <= 64`) for a task/format change:** choose
   `FEWSHOT_GRAD` (parameterized as `ADAPTER_LORA`). Add `SECOND_ORDER_HF`
   only if `N <= 100k` and at least 2 outer steps fit the estimated budget;
   otherwise first-order.
2. **Raw corpus/file and the user wants it "known"/searchable:** choose
   `ONEPASS_COMPILE`. If only retrieval/index fits the budget, emit the
   knowledge delta (retrieval-only). If pseudo-examples and budget permit,
   add `ADAPTER_LORA`; if qrels exist, attach `RETRIEVAL_LEARN`; use
   `DISTILL_TINY` when the corpus provides teacher-scored examples and the
   chosen active model is a small/adaptable student.
3. **Corpus already indexed, only ranking/query quality is poor:** choose
   `RETRIEVAL_LEARN` (requires qrels or document pseudo-queries).
4. **Session/task stream with no persistent artifact requested:** choose
   `FAST_WEIGHT_TTT`; never auto-commit a snapshot. Offer conversion only as
   a separate step.
5. **Unlabeled domain text and a desire to compress/specialize into a small
   active delta:** choose `DISTILL_TINY` with adapter student (default) or
   supplied template if the budget can cover it.
6. **Persistent behavior/personalization adapter on a base:** choose
   `ADAPTER_LORA`.
7. If two methods compete for the same target/shape and budget, prefer the
   one with the lower estimated cost whose minimum viable plan fits; if both
   fit, use the composition matrix, not an implicit tie-break.

---

## 9. Composition matrix

`Y` = composable in one job/stage graph (order given); `C` = composable only
with an explicit conversion/commit stage and separate evaluation; `N` = not
composable in one job (must be separate jobs and merged/evaluated afterward).

| first \ added | `ADAPTER_LORA` | `FAST_WEIGHT_TTT` | `ONEPASS_COMPILE` | `RETRIEVAL_LEARN` | `DISTILL_TINY` | `FEWSHOT_GRAD` | `SECOND_ORDER_HF` |
|---|---|---|---|---|---|---|---|
| `ADAPTER_LORA` | N (stack via merge, see adapters) | Y (runtime stack) | N (index compile is separate stage; can share source) | Y (after index exists; adds retrieval hook) | Y (as student parameterization) | Y (few-shot is adapter parameterization + steps) | Y (optimizer modifier) |
| `FAST_WEIGHT_TTT` | C (`FREEZE_FAST_WEIGHT` -> QADP + eval) | N (one state per session; reset) | N | C (retrieval adapter can sit beside session) | C (distill snapshot to adapter) | N | Y (only as online fast-weight optimizer; rare, budget-checked) |
| `ONEPASS_COMPILE` | Y (pseudo-examples -> adapter) | C (session stream after compile; no persistence) | N (one pass already consumed) | Y (if qrels supplied; index produced first) | Y (provides docs/pseudo-examples; teacher context) | N (labels absent unless supplied sidecar) | Y (for optional adapter stage) |
| `RETRIEVAL_LEARN` | Y (both in manifest; retrieval boosts + delta) | Y (retrieval score + session state) | Y (requires index first; order: compile -> learn) | N (one retrieval adapter per job) | Y (teacher context uses calibrated retrieval) | Y (support context can retrieve first) | N (sparse calibration is not HVP target by default) |
| `DISTILL_TINY` | Y (adapter is default student) | N (student state is persistent candidate) | Y (compile/index first, then distill) | Y (retrieval context for teacher/student) | N | Y (few-shot KD support optional) | Y (student adapter optimizer) |
| `FEWSHOT_GRAD` | Y (same parameters; one training pass) | Y (fast weights on top after support adapt) | Y (index first if retrieval context used) | Y (retrieval context first) | Y (few-shot support as extra CE examples) | N (one support training stage) | Y (optimizer modifier) |
| `SECOND_ORDER_HF` | Y (wraps) | Y (wraps TTT updates; only N <= cap) | Y (wraps adapter stage only) | N | Y (wraps student/adapter) | Y (wraps) | N (single optimizer choice) |

### 9.1 Ordering rules

1. Base validation/fingerprint is always first.
2. `ONEPASS_COMPILE` knowledge extraction/indexing precedes any method that
   consumes its documents, pseudo-examples, or retrieval context.
3. `RETRIEVAL_LEARN` runs after the index it calibrates exists and before
   methods that evaluate with retrieval context.
4. `DISTILL_TINY`/`FEWSHOT_GRAD`/`ADAPTER_LORA` parameter training runs after
   data generation and before final evaluation.
5. `FAST_WEIGHT_TTT` updates happen at runtime/session after persistent
   adapters are bound; its snapshot conversion (`FREEZE_FAST_WEIGHT`) is a
   separate job/stage after an explicit reset and before adapter evaluation.
6. One stage may not train the same parameter tensor twice in the same job
   except via gradient accumulation; multiple adapters are combined only by
   explicit post-training stacking/merge (adapters spec).

### 9.2 Budget composition

The budget is shared across stages, not reset per stage. The orchestrator
allocates in topological order and reserves validation/commit time first.
Minimum viable estimates for each planned stage MUST fit simultaneously;
otherwise reject the plan and report the infeasible stage. If a later optional
stage cannot fit, it is skipped with `optional_stage_skipped` in the manifest,
and the result is degraded only if the required artifact remains useful and
evaluation passes. A required stage cannot be skipped.

### 9.3 Conflict rules

- Two stages writing different parameter targets may coexist; writing the
  same `(target, tensor)` requires either disjoint layers or explicit
  stacking/merge after training, never concurrent optimizer updates.
- A `DISTILL_TINY` teacher may not be the student currently being updated in
  the same stage (self-distillation must fix the teacher snapshot/version or
  use base+retrieval, not a moving student) to avoid feedback loops.
- `RETRIEVAL_LEARN` modifies index scoring; `DISTILL_TINY` teacher context
  must record whether it saw calibrated or uncalibrated retrieval scores.
- `SECOND_ORDER_HF` and AdamW/SGD are mutually exclusive for one parameter
  group in one step; fallback transitions are counted and reported.

---

## 10. Evaluation metrics and harness specification

### 10.1 Harness inputs

The local harness consumes JSONL/JSON files (no service call):

`eval_manifest.v1`:

```json
{
  "schema": "qwan.eval.manifest.v1",
  "eval_id": "string",
  "base": {"path": "base.qbin", "fingerprint": "...", "format": "2.0|3.x"},
  "artifacts": [{"id": "adapted", "path": "a.qadp", "kind": "adapter"}],
  "splits": [
    {"name": "target", "path": "target.jsonl", "split_salt": "..."},
    {"name": "guard", "path": "guard.jsonl", "split_salt": "..."}
  ],
  "tasks": ["language_nll", "grounded_answer", "classification"],
  "metrics": {"bootstrap_resamples": 1000, "seed": 0, "confidence": 0.95},
  "hardware_profile": {"name": "LAPTOP_100USD_R0", "source": "estimated|measured"}
}
```

Example record (`eval_record.v1`): `id` (stable string), `split` (`target`,
`guard`, `ablation`), `task` (`language_nll`, `grounded_answer`,
`classification`, `retrieval`, `personalization`, `reasoning`),
`input` (text or token IDs + tokenizer fingerprint), `target` (label/text/
token IDs), `relevant_doc_ids` (optional), `source` provenance, `should_abstain`
(optional). Held-out records MUST NOT appear in any training split; the
harness checks overlap by content hash/ID and fails `DATA_LEAKAGE`.

### 10.2 Required metrics

- **Base language:** token-level NLL (nats/token), perplexity, token accuracy
  where available, format-valid rate, plus a small fixed rubric if configured.
  Report token counts and valid positions; pad/ignore positions excluded.
- **Retrieval knowledge:** recall@k (`k` in `{1,5,10}` configurable),
  MRR@k, nDCG@k from ranked doc IDs; grounded answer exact/contains/format
  score against target; citation precision/recall (claims→source doc match by
  external ID); out-of-corpus abstention accuracy; coverage (fraction of target
  queries with at least one relevant doc in index).
- **Personalization:** paired win/tie/loss vs base, target accuracy/F1 or
  task score, mean paired delta, guard regression; per-user breakdown if
  user IDs are present. Report n and paired bootstrap CI.
- **Reasoning:** task correctness (exact match / verified proof or answer
  according to task metadata), abstention accuracy, calibration ECE.
- **Operational:** wall time p50/p95 for adaptation and for query, peak RSS
  above base, artifact bytes, tokens/steps processed, stop reason, budget
  overrun. Measured only; estimates labeled estimated.
- **Model sanity:** tensor finite check, effective-weight digest, adapter
  active flag, base immutability digest, determinism check for fixed-horizon
  runs.

Metric formulas:

- `NLL = -sum_i log p_i(y_i) / N_valid` (per-token, natural log).
- `accuracy = correct / N`; `F1` macro or micro as declared per task.
- `Recall@k = |relevant ∩ topk| / |relevant|`.
- `MRR@k = mean(1 / rank_first_relevant)` over queries with relevant in top-k
  (0 otherwise; queries with no relevant docs are excluded and counted).
- `nDCG@k` with binary relevance: `DCG = sum_i rel_i / log2(i+1)`,
  `IDCG` sorted relevance; divide by IDCG.
- `ECE = sum_b (n_b/N) * |acc_b - conf_b|` with 10 equal-mass or equal-width
  bins (declared; default 10 equal-width).
- Paired bootstrap: resample query/example indices with replacement 1000
  times using seed 0 / task-local deterministic RNG; report mean, 2.5/97.5
  percentiles. For n < 30 mark `insufficient_sample`; do not claim CI.

### 10.3 Comparisons and ablations

For every evaluation, the harness produces variants that fit the budget:

1. `base`: base with adapters/knowledge disabled.
2. `adapted`: the committed artifact set.
3. `ablation_*`: when full ablation is too expensive for the instant job, at
   least `retrieval_only` and `adapter_only` are run offline/next, and the
   report names that they were not run in the instant path. When adapter and
   retrieval are both present and cheap enough, both ablations MUST run in
   the job's evaluation stage.
4. `guard`: always evaluated for base and adapted on the same records.

The report MUST include all variants' raw metrics, not only deltas. Claims
about personalization vs retrieval vs reasoning are made only from the
corresponding ablation.

Default gate thresholds (configurable, recorded in the report): adapter,
few-shot, distillation and second-order NLL/task gains require `min_gain =
0.01` nats/token on language NLL or `min_gain = 0.02` absolute accuracy/F1
on the declared task, whichever metric the task config names as primary;
`RETRIEVAL_LEARN` requires `recall@5` or `MRR@5` gain >= `0.02`; knowledge
compilation requires grounded-answer accuracy gain >= `0.02` with citation
precision >= `0.95` and no loss of abstention accuracy > `1.0` percentage
point. Guard regression caps are those of thesis section 6.2; for NLL the
default is `<= 0.02` nats/token. If the held-out sample has fewer than 30
items, the gate reports `insufficient_evidence` and cannot pass as `ok`.

### 10.4 Report schema

`eval_report.v1` (JSON; stable ordering for arrays where possible):

```json
{
  "schema": "qwan.eval.report.v1",
  "eval_id": "...",
  "job_id": "...",
  "base": {"fingerprint": "...", "format": "..."},
  "artifact_digests": {"...": "sha256-hex"},
  "variants": {
    "base": {"metrics": {}, "n": {}, "ci": {}},
    "adapted": {"metrics": {}, "n": {}, "ci": {}}
  },
  "claims": {
    "language": {"delta": 0.0, "ci": [0.0, 0.0], "status": "measured|insufficient"},
    "retrieval": {"delta": 0.0, "ci": [0.0, 0.0], "status": "..."},
    "personalization": {"delta": 0.0, "ci": [0.0, 0.0], "status": "..."},
    "reasoning": {"delta": 0.0, "ci": [0.0, 0.0], "status": "..."}
  },
  "gates": {"quality_pass": false, "guard_pass": true, "reasons": []},
  "resources": {"wall_s": {"source": "measured", "p50": 0.0, "p95": 0.0},
                "peak_rss_bytes": 0, "artifact_bytes": 0},
  "ablation_status": {"retrieval_only": "not_run", "adapter_only": "not_run"},
  "hypotheses": [{"id": "H1", "status": "unverified"}]
}
```

Reports are deterministic for metric computation given inputs/seed, except
explicitly measured timing fields; timing is excluded when computing a report
digest for reproducible artifacts, or labeled non-deterministic. A report with
missing required splits/metrics is invalid.

### 10.5 Harness procedures

`qwan eval --manifest eval.json --out report.json` (or C++ `EvaluationHarness`)
runs the local pipeline:

1. Validate schema, paths, base fingerprint, artifact digests, split hashes,
   no train/eval overlap, tokenizer compatibility, and supported metrics.
2. Run base variant; run each artifact variant with active hooks; check no
   unintended network/process access.
3. Run ablations within configured budget or mark not-run with reason.
4. Compute paired statistics and gates; write report atomically.
5. Exit 0 only if manifest valid and all **required** evaluations ran (even
   if quality gate fails; gate failure is in the report and affects train
   commit, not report generation). Invalid inputs exit 4/non-zero.

Synthetic/demo fixtures MUST carry `"synthetic": true` and are not admissible
as evidence for H1-H8 or product claims.

---

## 11. Checkpoint, resume, and rollback semantics

1. **Active artifact transaction.** Training produces artifacts in a job
   temporary directory on the same filesystem as the registry target. Commit
   is: validate temp artifact, fsync file (best effort), atomically rename
   into content-addressed store, then atomically replace the registry active
   pointer (atomic temp+rename), then fsync directory best effort. Readers
   snapshot the pointer; they never observe partial bytes.
2. **Base immutable.** Jobs never open base files for write. On failure or
   rollback, base and previous active artifacts remain usable. A manifest
   records the base fingerprint and source digests for every artifact.
3. **Internal job checkpoints.** For budgets >= 10 s or explicit
   `--checkpoint-every-seconds`, the trainer MAY save a `QJOB` package
   (`training-adapters.md` section 5) at stage boundaries and periodic safe
   points. A job checkpoint contains job config, stage, completed step, RNG
   state, optimizer state for trainable params, partial adapter tensors,
   source cursor/content hash for one-pass, budget consumed, and artifact
   hashes. It does NOT make the job active. Resume requires identical base
   fingerprint, schema, config hash, and compatible toolchain; otherwise
   reject. Checkpoints are written atomically and temp files are removed on
   startup if stale (age/owner marker checked; never delete an active registry
   entry).
4. **Rollback.** Registry stores previous active generation/artifact ID per
   scope. `rollback(scope)` atomically restores the previous pointer if its
   artifact still validates and its base fingerprint matches the base used
   for binding; otherwise fail `ROLLBACK_UNAVAILABLE` with reason. Rollback
   never deletes the failed/newer artifact automatically; garbage collection
   is explicit and only removes unreferenced, non-probationary artifacts.
5. **Crash recovery.** Registry loader validates the pointer and referenced
   artifact at startup. If pointer is corrupt/missing, it falls back to the
   last known good pointer recorded in a backup slot or reports `REGISTRY_CORRUPT`
   without activating an unverified file. Temporary files with job prefix are
   ignored and may be cleaned only if their job is not marked active.
6. **Legacy checkpoints.** Run 1 full-training checkpoints using qbin v2
   extension sections 256-259 keep their semantics and are not reused as
   instant adapter/job checkpoints. Instant artifacts use QTRAIN1 packages
   and, where projection applies, existing qbin v3 sections 120-127
   (training state), 136-138 (adapters) and 144-146 (fast weights); no new
   qbin section IDs are allocated, so both may coexist in one file without ID
   collision (see `training-adapters.md`).
7. **Deterministic vs timed runs.** A resumed fixed-horizon run reproduces
   the same result as an uninterrupted run if RNG/optimizer/data cursor states
   are restored exactly. A wall-clock-budgeted checkpoint resume may differ in
   step count and is labeled `timed_resume=true`; it must not be advertised as
   byte-identical to an uninterrupted run.
