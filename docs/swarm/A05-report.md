# A05 Report — Speculative Decoding (Run 3)

Scope: `src/runtime/spec/` plus this report. This supersedes the Run 2
Design Motion report previously at this path.

All code is C++17 standard library only. No compile, build, run, test, check,
lint, or git command was executed (swarm rule); verification was by inspection.
No files outside the owned paths were written.

## Shipped files

| File | Contents |
|---|---|
| `spec_types.hpp` | `TokenId`, `Candidate`, `DraftStep`, `DraftRequest`, `DraftResponse`, `ProposalNode`, `ProposalTree`, `TreeBuildConfig`, `SpecConfig`, `AcceptanceMode`. |
| `rng.hpp` / `rng.cpp` | Deterministic `Xoshiro256StarStar`, SplitMix64 seeding, stream derivation (`derive_stream`/`mix_stream`), `RandomSource` base, `HookRandomSource`, `RngProvider`, `DeterministicRngProvider`, `CallbackRngProvider`. |
| `sampling.hpp` / `sampling.cpp` | Candidate normalization/merging, temperature/top-k/top-p filtering, dense/candidate sampling, positive residual `max(0,p-q)`, argmax, expected tokens/pass formula. |
| `proposal.hpp` / `proposal.cpp` | Proposal tree construction from linear steps or explicit tree, chain builder, normalization, validation, pruning by depth/node/branching budget. |
| `draft_model.hpp` / `draft_model.cpp` | `DraftModel` protocol (single + batch), `CallbackDraftModel`, `SelfSpeculationSource`, `CallbackSelfSpeculationSource`, `FallbackDraftModel` with health tracking and draft-head/early-exit fallback. |
| `verification.hpp` / `verification.cpp` | Target verification batch API (`TargetVerifier`, `CallbackTargetVerifier`), `AcceptanceSampler` (Leviathan, multinomial, greedy), per-step trace, `AcceptanceStats` (acceptance/rejection/tokens-per-pass/histograms). |
| `adaptive.hpp` / `adaptive.cpp` | `AdaptiveDraftConfig`, `AdaptiveDraftLengthController` (EMA acceptance, warmup, hysteresis, min/max clamp, error backoff). |
| `recovery.hpp` / `recovery.cpp` | `KvRollbackPort`, `RecoveryRequest`, `RecoveryResult`, `RecoveryManager` (commit/truncate KV to base+emitted, rollback to base on failure, discarded draft accounting). |
| `training.hpp` / `training.cpp` | `DraftTrainingCollector`, `DraftTrainingSample`/`Batch`, `DraftTrainingHook`, `CallbackDraftTrainingHook`, `DraftTrainingHookSet`, dense/candidate distillation loss (CE/KL/entropy/top-1 agreement). |
| `decoder.hpp` / `decoder.cpp` | `SpeculativeDecoder` orchestrator: single/batch step, draft batching, self-speculation fallback, target-only degradation, adaptive length, stats, recovery, training capture/hooks. |
| `spec.hpp` | Umbrella include for the whole module. |

## Protocol and contracts

- **Draft model protocol** (`DraftModel`): `vocab_size()`, `propose(request,
  response, error)`, and default `propose_batch(...)`. A response either fills
  `steps` (linear conditional distributions) or sets `has_tree=true` and fills
  a `ProposalTree`. `DraftRequest` carries request/slot, optional prefix,
  start position, max tokens, tree budget, temperature/top-k/top-p, greedy,
  EOS, allowed-token mask, and RNG seed/stream.
- **Candidate distributions**: `DraftStep::candidates` and
  `ProposalNode::draft_next` are normalized over their candidate support. A
  top-k list therefore defines q as the renormalized truncated draft
  distribution; rejection sampling remains exact with respect to that q.
- **Proposal tree**: node 0 is a virtual root (`token = kInvalidToken`,
  depth 0). Each node stores its token, parent, depth, conditional draft
  probability, cumulative path probability, child ids, and the conditional
  next-token distribution at that context. `build_proposal_tree` accepts
  linear responses or explicit trees, prunes to `max_depth`/`max_nodes`/
  `max_branching`, and validates parent/child/distribution consistency.
- **Verification batch API** (`TargetVerifier`): `verify_batch(request,
  response, error)` receives one `VerificationItem` per request containing the
  proposal tree and returns `VerificationItemOutput` with one
  `TargetNodeOutput` per context node: node 0 is the root/prefix context, node
  id > 0 is the context ending in that proposal node's token. Outputs may be
  raw logits (temperature/top-k/top-p applied by the sampler) or final
  normalized probabilities (`has_probs=true`). `allowed_mask` is applied to
  target probabilities.
- **Acceptance sampling**:
  - `Leviathan`: sample `x ~ q`; accept with `min(1, p(x)/q(x))`; on rejection
    sample from normalized `max(0, p-q)`.
  - `Multinomial`: draw independent `x ~ q` and `y ~ p`; accept when `x == y`,
    otherwise emit `y` and stop. Output distribution is exactly `p`; acceptance
    rate is the collision probability `sum_x q(x)p(x)`.
  - `Greedy`: accept a proposal child equal to `argmax(p)`, otherwise emit
    `argmax(p)`.
  - Accepted leaf paths emit a target bonus token from the leaf's target
    distribution. EOS and `max_new_tokens` stop emission immediately.
- **Stats**: `AcceptanceStats` records passes, proposed/accepted draft tokens,
  emitted tokens, rejected passes, bonus/replacement counts, direct fallbacks,
  verification errors, and proposed/accepted histograms. Derived:
  `acceptance_rate()`, `mean_accepted_drafts()`, `tokens_per_pass()`,
  `rejection_rate()`.
- **Adaptive draft length**: EMA of observed `accepted/proposed`; increases by
  `increase_step` when EMA >= target, decreases by `decrease_step` when EMA <
  target - `decrease_threshold`; warmup and minimum passes between changes;
  `observe_error()` backs off on verification failure. Clamped to
  `[min_tokens, max_tokens]`; `min_tokens = 0` allows target-only operation.
- **Self-speculation fallback**: `FallbackDraftModel` tries the external draft
  model while healthy, then `SelfSpeculationSource::draft_head` and/or
  `early_exit` according to `SelfSpeculationMode` (`Auto`, `DraftHead`,
  `EarlyExit`, `Disabled`). Repeated external failures disable it. The decoder
  also implements the same fallback directly and degrades to an empty-tree
  target-only verification pass if both draft paths fail.
- **Rejection/recovery**: `RecoveryManager::apply` commits
  `base_position + emitted.size()` tokens and calls `KvRollbackPort::
  truncate_kv(slot, keep_length)` to discard rejected/unused speculative KV.
  `rollback_to_base` restores the pre-step position on verification failure.
  `RecoveryResult` reports committed position, discarded draft count/tokens,
  and fallback flag.
- **Training hooks**: `DraftTrainingCollector` captures accepted, rejected,
  and optionally bonus steps with draft token/prob, emitted token/target prob,
  depth, context node, and target top-k. `DraftTrainingHookSet` dispatches
  batches to host hooks; `compute_distillation_loss` and
  `compute_candidate_distillation_loss` provide CE/KL/entropy/top-1 agreement
  for draft distillation.
- **Deterministic RNG hooks**: each request gets a stream derived from
  `(rng_seed, request_id, start_position, rng_stream)`; the default provider is
  deterministic xoshiro256**. Hosts can inject `CallbackRngProvider` or
  `HookRandomSource` while preserving replayable seeds.

## Expected speedup and bandwidth contribution (analytical, not measured)

From `docs/spec/perf-budget.md` §4.2, a verification pass reads target weights
once and emits `E[T]` tokens. For a linear draft of length `k` with i.i.d.
per-token acceptance probability `alpha`:

```text
E[T] = (1 - alpha^(k+1)) / (1 - alpha)          (including target bonus token)
effective target-pass speedup ~= E[T] / (1 + c_draft)
effective weight bytes/token ~= B_weights / E[T]
```

where `c_draft` is draft cost in target-pass equivalents. Examples:

| alpha | k | E[T] | weight bytes/token vs baseline | speedup with c_draft=0.2 |
|---:|---:|---:|---:|---:|
| 0.6 | 4 | 2.306 | 0.434x | 1.92x |
| 0.7 | 4 | 2.773 | 0.361x | 2.31x |
| 0.8 | 4 | 3.362 | 0.297x | 2.80x |
| 0.9 | 4 | 4.095 | 0.244x | 3.41x |
| 0.8 | 2 | 2.440 | 0.410x | 2.03x |

For the Model B reference in `perf-budget.md` (17.70 MB weights + 4.19 MB KV
+ 0.05 MB activations = 21.94 MB/token at C=1024, 28.32M active params), at
`alpha=0.8, k=4` and amortized KV reads, the target pass bytes/token fall from
21.94 MB to about 6.53 MB (weights 5.27 + KV 1.25 + activations 0.015), a
~3.36x reduction in target bandwidth per emitted token. With `c_draft=0.2`,
the modeled memory-bound gain is ~2.8x (about 3.5k tok/s from the 1,277 tok/s
baseline at `B_wall=40 GB/s, eta=0.70`), before compute limits.

**Compute caveat:** verification computes `k+1` token positions per pass, so
compute per emitted token scales by `(k+1)/E[T]`. For `alpha=0.8, k=4` that is
`5/3.36 = 1.49x` more target FLOPs per emitted token. Model B is already near
the CPU planning compute band in `perf-budget.md`; speculative decoding is
therefore primarily a **bandwidth amortization** win for bandwidth-bound
decode (small active params, low-bit weights, or iGPU-assisted compute), and
can be slower than baseline when acceptance is low or compute-bound. The
adaptive controller targets `alpha=0.7` and backs off toward `k=1`/`0` to
avoid wasted verification compute; `c_draft` should be kept small (draft head
or early exit) for the best net gain.

## Integration notes

- **CMake/build:** `CMakeLists.txt` currently globs `src/runtime/dense`,
  `ops`, `attention`, `loader`, and `train` into the `qwan` library, while
  `qwan_run` recursively globs all `src/runtime/*.cpp`. Add
  `src/runtime/spec/*.cpp` to `QWAN_LIB_SOURCES` (or link the spec sources
  into the runtime target) so library consumers can use the module; this file
  is outside A05 ownership and was not edited.
- **Runtime adapter:** implement `TargetVerifier::verify_batch` over the
  target `GraphExecutor`/KV cache, running prefix + tree nodes with a tree
  attention mask and returning logits/probs for root and each node. Implement
  `KvRollbackPort::truncate_kv` over `attention::KvCache` (or the runtime
  sequence manager) to trim speculative tokens after each pass.
- **Draft adapter:** wrap a small draft model or n-gram table in
  `DraftModel`/`CallbackDraftModel`; for self-speculation implement
  `SelfSpeculationSource::draft_head` (target hidden state -> draft lm head)
  and/or `early_exit` (intermediate layer logits) via
  `CallbackSelfSpeculationSource`.
- **Scheduler:** call `SpeculativeDecoder::step_batch` once per scheduler step
  with all active requests; it batches draft proposals and target
  verification. Use `DecodeStepResult::emitted_tokens` as the only tokens
  counted as neural decode; rejected draft tokens are never counted.
- **Training:** attach a `DraftTrainingCollector` and `DraftTrainingHook` to
  periodically distill the draft from target top-k traces; enable
  `SpecConfig::capture_training` to populate trace top-k.
- **Determinism:** pass fixed `rng_seed`/`rng_stream` per request; use
  `DeterministicRngProvider` (default) or a replayable `CallbackRngProvider`.

## Assumptions / open items

- `docs/spec/perf-budget.md` was present; `perf-stack.md`, `perf-measure.md`,
  `perf-kernels.md`, and `perf-api.md` were not present in `docs/spec/` at
  implementation time. APIs follow the perf-budget worksheet terminology
  (`spec_tokens_pass`, `B_step`, `tokens_step`, `exit_layers`).
- Target verification is expected to return a distribution for the root and
  every materialized proposal node; missing nodes are reported as errors and
  trigger rollback. The module does not own model execution or KV storage.
- Draft distributions are normalized over their candidate support; callers
  wanting full-vocabulary q should return full candidate lists. Top-k lists are
  treated as renormalized truncated q, which preserves exact target sampling.
- No tests/builds were run per swarm rules; runtime validation is deferred to
  integration/CI.
