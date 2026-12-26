# A06 Report — Early Exit / Draft Heads (Run 3)

> Supersedes the Run 2 CLI design-input report previously at this path; Run 3
> assigns A06 to the runtime early-exit / draft-head subsystem. No compile,
> build, run, test, check, lint, or git command was executed (swarm rule).
> Verification was by inspection and static reading. C++17 standard library
> only; no third-party AI or network dependencies; no TODO stubs.

## Owned paths delivered

- `src/runtime/earlyexit/types.hpp`
- `src/runtime/earlyexit/confidence_head.hpp` / `.cpp`
- `src/runtime/earlyexit/calibration.hpp` / `.cpp`
- `src/runtime/earlyexit/exit_policy.hpp` / `.cpp`
- `src/runtime/earlyexit/layer_budget.hpp` / `.cpp`
- `src/runtime/earlyexit/bandwidth.hpp` / `.cpp`
- `src/runtime/earlyexit/batch_exit.hpp` / `.cpp`
- `src/runtime/earlyexit/self_speculation.hpp` / `.cpp`
- `src/runtime/earlyexit/training_hooks.hpp` / `.cpp`
- `src/runtime/earlyexit/earlyexit.hpp` (umbrella include)
- `src/runtime/earlyexit/README.md`
- `docs/swarm/A06-report.md` (this report)

## Module contracts

### `types.hpp`

- `Status` (`Ok`, `InvalidArgument`, `ShapeMismatch`, `OutOfMemory`,
  `Unsupported`, `InvalidState`, `OutOfRange`) + `status_string` / `is_ok`.
- `Activation` (`Identity`, `ReLU`, `Tanh`, `Sigmoid`, `GELU`) with
  deterministic `activation_apply` and `activation_derivative` (GELU uses the
  tanh approximation).

### `confidence_head.hpp/.cpp` — per-layer confidence / exit heads

- `HeadConfig`: `HeadKind::Linear` or `HeadKind::MLP`, `input_dim`,
  `hidden_dim`, `output_dim`, `activation`, `bias`; validates shapes and
  counts parameters.
- `HeadWeights`: contiguous row-major `w1/b1/w2/b2` matching runtime
  conventions (`w1 [out,in]` linear or `[hidden,in]` first MLP layer; `w2
  [out,hidden]`).
- `ConfidenceHead`:
  - `initialize` (zeros), `initialize_deterministic` (local xorshift32 +
    Box-Muller, fan-in scaled; seed 0 = zeros), `set_weights` validated;
  - `forward` / `forward_detailed` (linear or MLP with pre/post hidden cache
    for training), `confidence` (stable max softmax with temperature), `argmax`.
- `PerLayerExitHeads`: one optional head per layer; `add_head`,
  `set_head`, `has_head`, `head`/`mutable_head`, `forward`, `confidence`,
  `head_layers`, `total_parameter_count`. Missing head returns
  `Status::Unsupported` / confidence `-1`.

### `calibration.hpp/.cpp` — temperature / Platt / conformal

- `TemperatureCalibrator`: deterministic coarse scan over `T in [0.05, 20]`
  plus golden-section refinement minimizing mean NLL + `l2 * log(T)^2`;
  `scale_logits`, `confidence`, `nll`.
- `PlattCalibrator`: `sigmoid(a*score + b)` fitted with damped Newton
  iterations + L2; `apply`, `log_loss`.
- `ConformalCalibrator`: split-conformal nonconformity threshold at
  `alpha in (0,1)`, finite-sample p-values, `accept_score` /
  `accept_confidence`; default score = `1 - confidence`. Unfitted conformal
  accepts by default so an uncalibrated pipeline is fail-open; callers may
  gate on `ready()`.
- `CalibrationPipeline`: config-controlled staging
  (temperature -> Platt -> conformal), `fit_temperature`, `fit_platt`,
  `fit_conformal(_scores)`, `fit_all`, `temperature_confidence`,
  `calibrate_confidence`, `conformal_accept`, `reset`.

### `exit_policy.hpp/.cpp` — gating and decisions

- `compute_exit_scores` / `compute_softmax_probabilities`: stable softmax,
  confidence (max prob), natural-log entropy, top1-top2 margin, top logits,
  class count.
- `ExitMethod`: `Threshold`, `Entropy`, `Margin`, `Combined` (confidence AND
  optional entropy AND optional margin gates), `Conformal` (fitted conformal
  gate, fallback to confidence threshold).
- `ExitPolicyConfig`: thresholds, `normalize_entropy` (entropy / log(n)),
  `check_entropy` / `check_margin`, `min_exit_layer`, `max_exit_layer`
  (`-1` unbounded), `force_exit_at_max`.
- `ExitPolicy`: `evaluate` (returns `ExitEvaluation` with status/scores/
  calibrated confidence/decision), `decide`, `evaluate_scores`, `forced`,
  `gate_met`. Layer bounds produce `ExitReason::MinLayer` suppression and
  `MaxLayer` forced exit; invalid logits return a non-exit `NoHead` decision /
  non-Ok evaluation status.
- `ExitDecision`: `should_exit`, layer, slot, token, reason, raw/calibrated
  confidence, entropy, margin, effective threshold.

### `layer_budget.hpp/.cpp` — layer budget config

- `LayerBudgetConfig`: total/min/max layers, uniform `layer_bytes`, optional
  per-layer override vector, `lm_head_bytes`, `final_norm_bytes`,
  `activation_bytes`, `max_step_bytes`, `clamp_to_budget`.
- `parse_layer_budget_config`: simple `key=value` text parser with comments,
  strict uint/int/boolean/list validation and unknown-key errors.
- `LayerBudget`: `bytes_for_depth`, `baseline_bytes`,
  `saved_bytes_for_depth`, `max_affordable_exit_layer`,
  `budget_limited_exit_layer`, `within_budget`, `clamp_exit_layer`,
  `expected_depth` from an exit-depth distribution.

### `bandwidth.hpp/.cpp` — bandwidth saved accounting

- `BandwidthModelConfig`: per-layer weights (uniform or override), lm_head,
  final norm, KV bytes per layer per token (`kv_bytes_per_layer_for` derives
  `context * 2 * Hkv * Dhead * b_kv / 8`), fixed activation bytes, KV/lm-head
  toggles.
- `BandwidthAccountant`:
  - `compute_step` / `compute_single` compute actual vs baseline without
    state mutation;
  - `account_batch` accounts mixed-depth batches: weights are streamed once
    to `max(exit_layers)` while KV is summed per slot to its own exit depth;
  - `BandwidthReport`: byte totals and weight/KV/activation breakdowns, saved
    bytes/fraction/percent, exit-layer histogram, per-layer active-step counts,
    average weight/slot depth, effective speedup, per-token bytes.

### `batch_exit.hpp/.cpp` — batch-aware mixed-depth exit

- `BatchExitConfig`: max batch, total layers, min/max/forced exit layer,
  `allow_mixed_depths`.
- `BatchExitPlan`: per-slot normalized exit layers, `mixed_depths`,
  `active_slots_per_layer`, `execution_count_per_layer`,
  `total_slot_layer_executions`, `weight_layer_passes`.
- `BatchExitCoordinator`:
  - stateless `plan_for` / `plan_from_decisions`;
  - stateful `begin_batch`, `set_forced_exit_layer`, `evaluate_layer`,
    `current_plan`, `reset`;
  - `evaluate_layer` takes per-slot logits for currently active slots, applies
    `ExitPolicy` + optional `CalibrationPipeline`, enforces coordinator min/max
    bounds, per-slot forced exits, and `LayerBudget` byte caps, returns
    per-slot `ExitDecision`s and next active slots. Inactive slots may pass
    empty logits; active slots missing logits return `InvalidArgument` before
    any state mutation. Validation happens before mutating slot state.

### `self_speculation.hpp/.cpp` — self-speculation hooks

- `SelfSpeculationConfig`: enabled, mode (`Disabled`/`EarlyExitDraft`/
  `FullDepthDraft`), confidence/margin minimums, min draft layer, max draft
  tokens, adaptive length controls.
- `DraftProposal`, `VerificationResult` (common-prefix acceptance, rejected,
  bonus token, committed tokens), `SelfSpeculationStats` (acceptance rate,
  rejection rate, tokens per verify pass).
- `SelfSpeculationHooks`: `should_speculate`, `build_draft`,
  `on_draft`, `on_verification`, `on_exit`.
- `SelfSpeculationController`: eligibility gating, adaptive draft length based
  on rolling acceptance, custom drafter hook or deterministic default single
  greedy argmax proposal, `record_verification` (prefix acceptance + bonus),
  `observe_exit`.

### `training_hooks.hpp/.cpp` — training / calibration hooks

- `TrainConfig`: LR, weight decay, momentum, global gradient-norm clip, epochs,
  batch size, loss selector (`Auto`/`MSE`/`BCE`/`CrossEntropy`).
- `ExitHeadTrainer`: labeled/logit/confidence sample accumulation; deterministic
  SGD-with-momentum training of Linear or MLP `ConfidenceHead` for a target
  layer, with full backprop through the hidden activation, weight decay,
  gradient clipping, and initial/final loss stats.
- `ExitTrainingRecorder`: runtime `observe_layer_output`, `observe_decision`,
  `record_sample` with `ExitTrainingHooks` callbacks.
- `CalibrationCollector`: accumulates labeled logits and binary confidence /
  acceptance observations; fits temperature, Platt, conformal, or the enabled
  `CalibrationPipeline` stages; supports `CalibrationHooks`.

## Bandwidth saved % (analytical, Model B reference from perf-budget.md)

Reference shape: `d=512, f=1536, L=8, H=8, Hkv=2, Dhead=64, V=8192`,
`b_w=5.0 bits`, `b_kv=16`, `C=1024`, `N_batch=1`, active params `28,320,256`.

Derived per-step traffic used by `BandwidthAccountant`:

- per-layer weights: `P_layer=3,015,680 * 5/8 = 1,884,800 B`
- lm_head + final_norm: `4,194,304*5/8 + 512*5/8 = 2,621,760 B`
- KV per layer per token: `1024 * 2 * 2 * 64 * (16/8) = 524,288 B`
- activation fixed: `65,536 B`

Baseline full-depth per step:
`17,700,160 (weights total) + 4,194,304 (KV) + 65,536 = 21,960,000 B`.

Example exit-depth distribution: 25% exit at layer 3 (4 layers), 50% at layer
5 (6 layers), 25% at layer 7 (8 layers):

| Depth | Weight bytes | KV bytes | Activation | Total |
|---|---:|---:|---:|---:|
| 4 layers | 10,160,960 | 2,097,152 | 65,536 | 12,323,648 |
| 6 layers | 13,930,560 | 3,145,728 | 65,536 | 17,141,824 |
| 8 layers | 17,700,160 | 4,194,304 | 65,536 | 21,960,000 |

Expected actual bytes = `17,141,824 B`; saved = `4,818,176 B`:

- **Bandwidth saved = 21.94%** (weight saved 3,769,600 B = 21.30% of weight
  traffic; KV saved 1,048,576 B = 25.00% of KV traffic);
- effective byte speedup `21,960,000 / 17,141,824 = 1.281x`;
- expected average exit depth 6.0 layers of 8.

Mixed-depth batch example (4 slots exiting at layers `{3,5,7,7}`): weights
still stream to layer 7 (no weight savings because one slot is full depth),
per-slot KV layers = `4+6+8+8=26` vs baseline `32`; KV saved 3,145,728 B;
total saved 3,145,728 B of 34,542,912 B baseline = **9.11%**. This illustrates
why `account_batch` credits weight savings by max active depth and KV savings
per slot rather than treating every request independently.

## Integration notes

- **Build registration required (outside owned paths):** `CMakeLists.txt`
  currently globs `src/runtime/{dense,ops,attention,loader}/*.cpp` and
  `Makefile` lists `src/runtime/{dense,ops,attention,loader}/*.cpp`; neither
  includes `src/runtime/earlyexit/*.cpp`. The integrator should add
  `"${CMAKE_CURRENT_SOURCE_DIR}/src/runtime/earlyexit/*.cpp"` to
  `QWAN_LIB_SOURCES` and `src/runtime/earlyexit/*.cpp` to `LIB_SRCS` (or compile
  the module objects explicitly). Headers use local includes, so consumers
  either add `src/runtime/earlyexit` to include paths or include via the
  `earlyexit.hpp` umbrella with the repo root on the include path.
- **Executor integration:** after each transformer layer's hidden state, call
  `PerLayerExitHeads::forward(layer, hidden, d, logits, out_dim)` if
  `has_head(layer)`. Feed active slots' logits to
  `BatchExitCoordinator::evaluate_layer`; remove exited slots from subsequent
  layer weight/KV work. Pass the resulting per-slot exit depths to
  `BandwidthAccountant::account_batch` for accounting/reporting.
- **Policy/calibration wiring:** pass the same `CalibrationPipeline` instance
  to `ExitPolicy::evaluate` (via coordinator) and gate on
  `conformal_calibrator().ready()` if deterministic coverage is required;
  otherwise `ExitMethod::Conformal` falls back to the confidence threshold.
- **Scheduler mixed depths:** `BatchExitPlan.active_slots_per_layer` gives the
  exact slot sets per layer for the scheduler; `weight_layer_passes` bounds
  weight streaming while exited slots skip both layer compute and that layer's
  KV reads for the slot.
- **Self-speculation:** install `SelfSpeculationHooks.build_draft` to supply
  multi-token drafts from a draft pass; without it the controller emits a
  single greedy argmax token and still enforces confidence/margin/layer gates
  and adaptive length. Verification commits the accepted draft prefix plus at
  most one bonus token.
- **Draft heads / training:** confidence heads are tiny (`parameter_count`
  exposed) and can be trained offline from hidden states captured by
  `ExitTrainingRecorder`; `ExitHeadTrainer` supports MSE on full logits, BCE on
  scalar confidence, and cross-entropy on class labels.
- **No `std::optional`/exceptions in API:** all fallible operations return
  `Status`; layers/slots are 0-based; `max_exit_layer == -1` means total_layers
  - 1 (or unbounded in `ExitPolicyConfig`). Sentinel `-1` for exit depth maps
  to full depth in planners/accounting.

## Caveats / open items

- Nothing was compiled or executed per swarm rules; integrators should compile
  the module after adding it to the build glob and run their own unit checks.
- `ConformalCalibrator::fit` caps the quantile index at `n` when
  `ceil((n+1)(1-alpha)) > n` (small-sample boundary) rather than returning an
  infinite threshold; this keeps the runtime fail-safe but slightly weakens
  the finite-sample guarantee for very small calibration sets. Use larger
  calibration sets for strict coverage.
- `CalibrationCollector::fit_pipeline` requires either labeled logit rows or
  aligned confidence/acceptance pairs; mixed partial collectors return
  `InvalidArgument`.
