# A13 — Online / Continual Adaptation (Run 3)

## Scope

Implemented the C++17 online/continual-learning subsystem under
`src/train/online/` and replaced the stale Run 2 shell-errors report in this
file. The subsystem is stdlib-only and reuses the existing training
infrastructure (`types.hpp`, `optimizer.hpp`, `lr_schedule.hpp`,
`checksum.hpp`, `checkpoint_bridge.hpp`). Per task rules, no build, test,
lint, or git operation was run.

## Shipped files

| File | Responsibility |
| --- | --- |
| `codec.hpp` | Deterministic little-endian `ByteWriter` / `ByteReader`, CRC32C envelope helpers, atomic file helpers (`QWSE`/`QWSN` envelopes). |
| `online_types.hpp/.cpp` | `OnlineExample`, `LossKind`, replay/Fisher/LoRA/snapshot/drift/plasticity/budget/online configs, validation, built-in weighted MSE and cross-entropy loss/gradient. |
| `replay_buffer.hpp/.cpp` | Deterministic reservoir, prioritized (proportional with importance weights + priorities), and stratified replay; budget-aware sampling seeds via `SplitMix64`; serialization. |
| `fisher_ewc.hpp/.cpp` | Online diagonal Fisher EMA/cumulative estimator, anchor capture, EWC-lite quadratic penalty and penalty-gradient accumulation, anchor distance, serialization. |
| `lora.hpp/.cpp` | Per-task low-rank adapter creation/activation/deactivation/merge, gradient projection into adapter factors, base-gradient freezing (isolation), adapter persistence. |
| `drift.hpp/.cpp` | Sliding-window loss-shift detector (relative change + Welch-style z), feature baseline shift detector (z-score / normalized L2), gradient-cosine + loss-spike conflict detector, cooldown/baseline reset, serialization. |
| `plasticity.hpp/.cpp` | LR schedule wrapper plus multiplicative plasticity factor reacting to drift, conflict, loss spikes, EWC penalty, improvement, LoRA activity, and rollback; bounded factor and serialization. |
| `budget.hpp/.cpp` | `BudgetAccountant` for steps, examples, tokens, replay draws, parameter updates, cumulative snapshot bytes, and peak memory; remaining/status/reporting and serialization. |
| `distillation.hpp/.cpp` | Self-distillation KL objective with temperature/weight, detached teacher-logit anchors keyed by example id, hooks for teacher forward/custom objective, serialization. |
| `snapshot.hpp/.cpp` | Versioned immutable weight snapshots, CRC32C verification, transactional retention eviction (`max_snapshots`/`max_total_bytes`), pinning, restore/rollback, `QWSN` store persistence, qbin-v2 `CheckpointBridge` save/load with `online.*` metadata. |
| `online_loop.hpp/.cpp` | `OnlineLearner` orchestration: observe/stream/adapt loop, replay + custom/built-in losses + distillation + Fisher/EWC + optimizer or LoRA updates, drift/conflict/rollback hooks, auto snapshots, budget accounting, session persistence (`QWSE`). |

## Public contracts (highlights)

- **Configuration/validation:** `validate_online_config` validates all nested
  subsystem configs (including `drift.feature_max_norm`), optimizer and LR
  schedule configs; invalid configs leave `OnlineLearner::ok()` false with an
  `init_error()`.
- **Losses:** `batch_loss_and_grad` / `batch_eval_loss` implement weighted-mean
  MSE and cross-entropy over flattened logits `[N * dim]`, with shape, finite,
  and weight validation.
- **Replay:** `ReplayBuffer::add`, `sample(count, step)`, `update_priorities`,
  `stats`, plus serialization. Priority sampling returns importance weights;
  stratified sampling round-robins across task/domain strata.
- **Fisher/EWC:** `accumulate_fisher`, `anchor`, `penalty`,
  `accumulate_penalty_grad`, `anchor_distance`; `OnlineLearner` anchors to
  initial weights at construction and re-anchors on rollback so EWC-lite is
  active by default when enabled.
- **LoRA isolation:** `LoRAManager` creates adapters per task, applies/removes
  low-rank deltas to base parameters while active, projects gradients into
  `A`/`B`, and freezes base gradients. `OnlineLearner` uses LoRA updates
  instead of the full-parameter optimizer step when `enable_lora` is set.
- **Snapshots/rollback:** `snapshot(label, ...)`, `rollback(version, ...)`,
  `save_checkpoint` / `load_checkpoint`; snapshots are checksummed, pin-able,
  retained transactionally, and emitted through `on_snapshot` / `on_rollback`.
- **Persistence:** `save_session` / `load_session` serialize config,
  parameters, optimizer state, replay, Fisher/EWC anchor, LoRA adapters,
  snapshots, drift/conflict state, distiller anchors, plasticity and budget in
  a checksummed `QWSE` envelope. Loading commits transactionally after full
  decode/validation.
- **Hooks/events:** forward/backward hosts provide the model adapter;
  optional custom loss, distillation teacher/objective hooks, and
  drift/conflict/rollback/snapshot/step/budget callbacks are provided.

## Infrastructure vs research hypotheses

**Implementation infrastructure (deterministic, directly enforceable):**
- Binary codecs, envelopes, CRC32C integrity, atomic file writes.
- Config/example/state validation and error propagation.
- Budget accounting and pre-action `can_*` checks for steps, examples/tokens,
  replay draws, parameter updates, snapshot bytes, and peak memory.
- Versioned snapshot store, retention eviction, rollback, qbin-v2 checkpoint
  metadata round-trip, and full session serialization.
- Optimizer/scheduler reuse, Fisher/EWC quadratic math, distillation KL math,
  and LoRA low-rank projection math.

**Research hypotheses / heuristic policies (exposed and tunable, not claimed
as validated benchmark improvements):**
- Replay strategy choice (reservoir vs prioritized vs stratified) and
  priority exponents/importance weighting.
- Drift thresholds and windows (loss split z/relative change, feature z/L2);
  these are heuristic detectors, not statistically calibrated tests.
- Conflict detection via gradient cosine and per-task loss EMA ratio.
- Plasticity LR modulation rules (drift boost, conflict/spike damping,
  improvement boost, return rate).
- Self-distillation anchor retention and teacher-logit choice.
- LoRA isolation/rank/shape choices and rollback-on-conflict policy.

## Integration notes

- `Makefile` / `CMakeLists.txt` glob `src/train/*/*.cpp`; the new files are
  picked up without build-file edits.
- Model integration is via `OnlineHooks::forward` and `backward` operating on
  `std::vector<Parameter>` values/gradients. The learner zeroes and sizes
  gradients before calling `backward`, validates output shapes/finiteness, and
  never tolerates non-finite parameters/gradients in steps.
- `adapt_step` processes the supplied new examples plus up to
  `replay_batch_size` replay samples (clamped by replay-draw budget and
  `max_replay_draws`); `new_examples` are not inserted into replay by
  `adapt_step` itself (use `observe`/`stream_step`).
- `stream_step` observes an example then adapts on it; the replay draw skips
  examples with the same example id to avoid double weighting in one batch.
- When `enable_lora` is true, the learner increments the optimizer step counter
  for accounting/reporting and updates only adapter parameters; base weights
  remain frozen. On rollback, restored weights become the new base and all
  adapters are reset.
- `save_checkpoint` creates a pinned snapshot and writes the qbin-v2 checkpoint.
  `load_checkpoint` verifies parameter compatibility, imports the snapshot
  (subject to configured snapshot retention limits), and rolls back to it.
- Hooks are not serialized in sessions; forward/backward/custom hooks must be
  reattached by the host after `load_session`/construction.

## Known limitations / open items

- **No compilation/tests executed** (hard rule): correctness was verified by
  static inspection only; build/test validation remains for integration.
- `LoRAConfig::isolate_base == false` is accepted/serialized but isolation is
  always enforced (base weights stay frozen during LoRA updates).
- `OnlineConfig::batch_size` is validated and serialized for configuration
  completeness, but `adapt_step` does not chunk by it; it uses the passed
  batch plus `replay_batch_size`.
- For `DistillationHooks::custom_objective`, returned loss/gradient are scaled
  only by example-weight mean; they are not further multiplied by
  `distillation_weight` or temperature (the hook owns any such scaling). The
  built-in KL path uses the configured weight/temperature.
- Direct accessors (`replay_buffer()`, `snapshots()`, `budget()`, etc.) permit
  inspection or advanced custom mutation, but mutations through them bypass
  the learner's integrated budget/rollback accounting.
- `load_checkpoint` imports a snapshot through normal retention rules, so an
  older snapshot may be evicted if retention limits are tight; the imported
  snapshot is pinned because it was saved as pinned.
- Automatic rollback on conflict restores the active snapshot and resets
  optimizer/LoRA/Fisher anchor, but does not undo budget counters or replay
  buffer state from the conflicting step.
- Fisher is a diagonal squared-gradient approximation (optionally EMA/decay),
  not the full empirical Fisher; drift/conflict/plasticity policies are
  heuristics requiring empirical tuning on target tasks.
