# A15 Report — Few-Shot / One-Shot Learning (`src/train/fewshot/`)

Run 3 / Wave 3 (training track). This replaces the Run 2 A15 CLI-init report at
the same path, per the shared report convention.

No compile, build, run, test, check, lint, or git command was executed. No files
outside the owned paths (`src/train/fewshot/**`, this report) were modified.
`docs/spec/training-*.md` was not present, so the module is self-contained and
follows the existing `src/train/` conventions (`qwan::train` flat float
parameters, deterministic `SplitMix64`). C++17 standard library only; no
third-party code or external AI/model/inference dependencies. No TODO stubs.

## Files

| File | Responsibility |
|---|---|
| `budget.hpp/.cpp` | `BudgetLimits`, `BudgetUsage`, `BudgetTracker`. Deterministic counters for episodes, examples, context tokens, forward/backward calls, gradient steps, parameter updates, and abstract compute units. Atomic charge operations + bundle charge, `can_afford`, `within_budget`, `exhausted`, `utilization`; 0 limit = unlimited. |
| `episode.hpp/.cpp` | `LabeledExample`, `EpisodeConfig`, `ContextSpan`, `Episode`, `EpisodicContextBuilder`. Deterministic SplitMix64 class sampling without replacement, per-class shot/query sampling, in-context serialization (BOS/class markers/tokens/separator) with token labels + spans, `max_context_tokens` enforcement, pool validation/summarization, and optional budget bundle charge. |
| `prototype.hpp/.cpp` | `Prototype`, `PrototypeMemory` (running-mean add, EMA update, support build, weighted merge, remove, reorder, static mean), `DistanceMetric`, `PrototypeClassifierConfig`, raw scoring (cosine / euclidean, optional L2 normalization), temperature-scaled logits, stable softmax, per-item and batched classification with confidence. |
| `one_shot.hpp/.cpp` | `FastWeightConfig`/`FastWeightState` with deterministic init, predict, delta-rule one-shot step, MSE; `LoRAConfig`/`LoRAAdapter` with deterministic A/B init, forward delta, analytic gradient accumulation, one-shot gradient step, base-weight merge, support deltas. One-shot steps charge forward/backward/gradient/parameter-update counters when a budget is supplied. |
| `meta.hpp/.cpp` | `MAMLConfig`, `InnerLoopConfig`, `TaskLossGradFn`, `TaskHvpFn`, `TaskAdaptation`, `MetaStepResult`, `MAMLLearner`. Inner support SGD loop (1 step = one-shot), FOMAML outer update, and exact MAML reverse unrolling via the HVP hook; weighted meta-batch averaging, meta weight decay, budget charging, atomic meta-parameter updates on failure. |
| `adapter.hpp/.cpp` | `AdapterConfig`, `FewShotAdapter`, `init_fewshot_adapter` (per-layer derived LoRA seeds), `prepare_adapter_for_episode` (prototype rebuild from support + optional fast-weight head reset/training), `classify_with_adapter`, `classify_episode` (`EpisodePredictions` accuracy + NLL). |
| `eval.hpp/.cpp` | `EvalHarnessSpec`, `EvalPlan`, `build_eval_plan` (deterministic non-executing cost model matching runtime charges), `EpisodeMetrics`, `EvalReport`, `aggregate_episode_metrics`, `run_evaluation` (local prototype/fast-weight evaluation over example pools with budget enforcement). |
| `fewshot.hpp` | Umbrella header exporting all components. |

Namespace: `qwan::train::fewshot`. Depends only on `../types.hpp` (`SplitMix64`)
and the standard library. CMake's existing `GLOB_RECURSE src/train/*.cpp`
picks up the new `.cpp` files without touching build files.

## Public contracts

### Episode / in-context learning
- `EpisodicContextBuilder(cfg).build_episode(pool, episode_index, out, budget, error)`
  produces `ways` classes, `shots` support and `queries_per_class` query
  examples, plus `context_tokens`/`context_token_labels`/`spans`. Same seed +
  index + pool yields byte-identical episodes.
- Class markers: support `class_token_base + local_idx`, query
  `class_token_base + query_token_offset + local_idx`; optional BOS; example
  separator after every example. `max_context_tokens` fails closed.

### Prototype classification
- `PrototypeMemory::build_from_support(episode)` emits prototypes in
  `episode.class_ids` order.
- `PrototypeClassifierConfig{metric=Cosine|Euclidean, temperature>0,
  normalize_embeddings}`. Raw score = cosine similarity or negative euclidean
  distance; logits = raw / temperature; stable softmax; ties pick earliest
  prototype. Zero-norm cosine returns score 0.

### One-shot / fast-weight / LoRA
- `init_fast_weights` zero-inits (default) or Gaussian N(0, init_scale^2)
  deterministic from seed; `fast_weight_step` applies
  `W <- (1-lr*wd)W + lr*err*x^T`, `b <- (1-lr*wd)b + lr*err`.
- `init_lora` initializes A ~ N(0, init_std^2), B zero (default) or Gaussian;
  `lora_forward_delta = (alpha/rank) * B*(A*x)`; `lora_accumulate_grad` and
  `lora_one_shot_step` implement analytic B/A gradients and SGD(+decay);
  `lora_merge_into` folds scale*B*A into caller weights.

### Meta-learning interface
- `TaskLossGradFn(params, episode, query_split, &loss, &grad, &error)` is the
  only model dependency; `TaskHvpFn(params, episode, vector, &hvp, &error)` is
  required only for exact MAML (`first_order=false`, `inner.steps>0`).
- `MAMLLearner::inner_adapt` adapts a copy; `meta_step(batch, fn, hvp, ...)`
  reproduces one-shot/MAML outer updates, returning per-task support/query
  losses and adapted parameters. Failures/budget exhaustion leave meta
  parameters unchanged.

### Evaluation harness
- `validate_eval_spec` validates configs without I/O.
- `build_eval_plan(spec, pool, plan)` enumerates deterministic episodes and
  reports episodes/support/query/context tokens/forward/backward/gradient/
  parameter-update/compute totals; fails if the plan exceeds `spec.budget`
  while still returning the plan for inspection.
- `run_evaluation(spec, pool, report)` executes the local prototype/fast-weight
  path with a fresh `BudgetTracker`, returning query-weighted accuracy and NLL
  plus optional per-episode metrics and final usage.

## Budget accounting contract
`run_evaluation` charges exactly the `EvalPlan` counters:
- `EpisodicContextBuilder`: 1 episode, all support+query examples, context
  token count per episode (bundle charge).
- `prepare_adapter_for_episode` with fast weights: per support example 1
  forward, 1 backward, 1 gradient step, 1 parameter update (via
  `fast_weight_step`).
- `classify_with_adapter`: per query 1 forward + `ways * embedding_dim`
  compute units.
- MAML: per inner step 1 forward/backward/gradient/parameter-update; support
  and query loss/grad 1 forward + 1 backward; exact-MAML HVP 1 backward;
  outer update 1 gradient step + 1 parameter update.
All charges are pre-checked with `can_afford` before expensive work; integer
overflow and non-finite compute deltas are rejected.

## Infrastructure vs research hypothesis

**Infrastructure (deterministic, self-contained, implemented):** episode
sampling/serialization, prototype memory/classifier math, fast-weight and LoRA
mechanics, MAML inner/outer orchestration with exact reverse via HVP callback,
adapter initialization/preparation/classification, evaluation spec/plan/runner,
budget accounting. All randomness uses `SplitMix64`; all failure paths return
`false` with an error string and do not partially mutate primary state.

**Research hypothesis (not claimed as validated):** that prototype memory,
one-shot fast-weight/LoRA adaptation, or MAML-style meta-updates improve
few-shot accuracy on real QWAN tasks. No benchmark numbers, convergence claims,
or default hyperparameters are asserted as tuned; the module provides the
mechanism and deterministic accounting so future experiments are reproducible.
Model-specific forward/backward/autodiff must be supplied via hooks
(`TaskLossGradFn`/`TaskHvpFn`) or a text-embedding/encoder adapter; the runtime
kernels are not wired here.

## Integration notes
1. Callers build `LabeledExample` pools from local encoded examples (embedding
   + optional token ids) and use `EpisodicContextBuilder` for both in-context
   prompts and prototype episodes.
2. `FewShotAdapter` LoRA layers can be merged into base float parameters via
   `lora_merge_into`; per-episode prototype/fast-head state is rebuilt by
   `prepare_adapter_for_episode` without touching base/LoRA parameters.
3. For meta-training on the QWAN graph/runtime, implement `TaskLossGradFn` over
   `train::Parameter` flat vectors and optionally `TaskHvpFn` (or leave
   `first_order=true`). Pair with `Optimizer` externally if AdamW outer updates
   are desired; `MAMLLearner` currently applies plain SGD outer updates with
   optional L2.
4. `EvalHarnessSpec` is intended to be serialized/consumed by the `qwan train`
   few-shot command/TUI (A17/A18) and documented in training guides; it
   performs no network or external-model access.
5. No specs/headers outside owned paths were changed. Integration agents should
   add includes under `src/train/fewshot/fewshot.hpp` when wiring CLI commands.
