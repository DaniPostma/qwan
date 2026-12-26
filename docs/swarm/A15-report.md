# A15 Report — Training / Self-Supervision

## Scope and assumptions

Owned paths written: `src/train/**` and this report only. No build, compile,
test, check, lint, or git command was run (swarm rules). All code is C++17
standard library only, no third-party dependencies, no TODO stubs.

`docs/spec/neural-ir.md`, `docs/spec/tokenizer.md`, and A14 runtime headers
were not present when this pass ran, so the training stack is self-contained:
parameters are flat `std::vector<float>` records (`Parameter { name, values,
grad }`), and integration with A14/model execution is callback-based. The
checkpoint bridge follows the available `docs/spec/qbin-v2.md` byte layout.

## Files

- `src/train/types.hpp` — `Parameter`, `SparseGradient`, deterministic
  `SplitMix64` PRNG (uniform, unbiased index, Box-Muller Gaussian, sub-seed
  mixing).
- `src/train/checksum.hpp` — CRC32C (Castagnoli) and CRC32 (IEEE) matching
  qbin v2 section 5 (test vectors `0xE3069283` / `0xCBF43926`).
- `src/train/optimizer.hpp/.cpp` — SGD (momentum, Nesterov, L2 weight decay),
  Adam, AdamW, optional sparse gradients, clipping, state reset/snapshot/restore.
- `src/train/lr_schedule.hpp/.cpp` — schedules and validation.
- `src/train/grad_accum.hpp/.cpp` — gradient accumulator.
- `src/train/self_supervised.hpp/.cpp` — MLM objective, causal masked-shift
  objective, cross-entropy forward/backward, collation/batching.
- `src/train/training_loop.hpp/.cpp` — `Trainer` and callback hooks.
- `src/train/checkpoint_bridge.hpp/.cpp` — deterministic qbin-compatible
  checkpoint container + inner section bundle.

## Optimizer equations

`OptimizerConfig` selects `SGD`, `Adam`, or `AdamW`; global step counter `t`
starts at 0 and increments once per `step()` call (bias correction uses the new
value `t = 1, 2, ...`). `set_step_count` and `reset_state` are explicit.

Notation: `p` parameter, `g` gradient, `lr`, `wd = weight_decay`,
`mu = momentum`, `b1 = beta1`, `b2 = beta2`, `eps`.

- Weight decay: for SGD/Adam, `g_eff = g + wd * p` (L2). For AdamW, or when
  `decouple_weight_decay = true`, decay is decoupled:
  `p <- p - lr * wd * p`, then the update uses the raw `g`.
- SGD:
  - no momentum: `p <- p - lr * g_eff`
  - momentum: `m <- mu * m + g_eff`; `eff = m`
  - Nesterov: `m <- mu * m + g_eff`; `eff = g_eff + mu * m`;
    `p <- p - lr * eff`.
- Adam / AdamW:
  - `m <- b1 * m + (1 - b1) * g_eff`
  - `v <- b2 * v + (1 - b2) * g_eff^2`
  - `m_hat = m / (1 - b1^t)`, `v_hat = v / (1 - b2^t)`
  - `p <- p - lr * m_hat / (sqrt(v_hat) + eps)`
- Sparse gradients (`step(params, sparse_grads)`): a non-empty
  `SparseGradient` replaces the dense gradient for that parameter; only listed
  indices update `p`, `m`, `v` (decoupled decay still applies to every element
  of that parameter). Duplicate indices in a sparse gradient update
  sequentially; index bounds and finite values are validated. Dense gradients
  are clipped; sparse values are not clipped (caller scales beforehand).
- Clipping (`Optimizer::clip_gradients`, also applied at the start of `step`):
  elementwise clamp to `[-max_grad_value, max_grad_value]` when
  `max_grad_value > 0`, then global L2 norm rescale to `max_grad_norm` when
  `max_grad_norm > 0`. Return value is the global norm after value clamp and
  before norm rescale (double accumulation).
- Per-parameter buffers live in `OptimizerParamState { name, size, m, v }`;
  `snapshot_state()` / `restore_state()` validate buffer sizes and reject
  non-finite moments (and negative `v`). State is keyed positionally by
  parameter index and reset if name/size changes. SGD with momentum 0 keeps an
  empty `m`; Adam/AdamW keep `m` and `v` of length `size`.

## Learning-rate schedules

`LRScheduler::value_at(step)` is pure/deterministic, where `step` is the
0-based optimizer step index (completed updates). Warmup (when
`warmup_steps > 0`) ramps linearly as
`base_lr * (step + 1) / warmup_steps` for `step < warmup_steps` (non-zero first
step, reaches `base_lr` at `step = warmup_steps - 1`). Post-warmup formulas use
`min_lr` as floor and are clamped to `[min_lr, base_lr]`.

- `Constant`: `base_lr`.
- `LinearWarmupDecay`: warmup, then linear from `base_lr` to `min_lr` over
  `total_steps - warmup_steps`.
- `Cosine`: warmup, then
  `min_lr + 0.5*(base_lr-min_lr)*(1 + cos(pi * progress))`.
- `CosineWarmRestarts`: optional warmup, then cycles of length
  `restart_period * restart_mult^i` from `base_lr` to `cycle_min_lr`
  (period multiplier 1 is handled as equal fixed cycles).
- `StepDecay`: warmup, then `base_lr * decay_rate^floor((step-warmup)/decay_steps)`.
- `InverseSqrt`: warmup, then `base_lr * t^(-power)` with `t = step - warmup + 1`
  (default `power = 0.5` gives `base_lr / sqrt(t)`).

`validate_lr_schedule` checks finite/nonnegative rates, `min_lr <= base_lr`,
`total_steps >= 1` for linear/cosine, `decay_steps >= 1` and
`decay_rate in (0,1]` for step decay, `restart_period >= 1`,
`restart_mult >= 1`, `cycle_min_lr <= base_lr` for warm restarts, and
`power > 0` for inverse sqrt.

## Gradient accumulator

`GradAccumulator` owns per-tensor buffers registered with
`bind(params)` or `bind(names, sizes)` and lazily binds on first
`accumulate_all` when empty.

- `accumulate(i, grad, count, scale)` / `accumulate_all(params, scale)` adds
  `grad * scale * loss_scale`; `accumulate_all` increments the microbatch count
  by 1 (for manual per-tensor use call `end_microbatch()`).
- `at_step_boundary()` is `micro_steps >= accumulation_steps`.
- `finalize(params, force)` requires the boundary unless `force`, writes
  `grad = buffer * (average ? 1/micro_steps : 1)` plus optional i.i.d. Gaussian
  `grad_noise_std` per scalar from the deterministic PRNG, updates per-tensor
  bookkeeping (`accumulate_calls`, `last_step_calls`, `total_accumulate_calls`,
  `last_l2_norm`, `last_max_abs`, `touched`), zeros buffers and resets
  `micro_steps`. Returns true only when gradients were written.
- `zero()` clears buffers/micro count/per-step bookkeeping; `reset()` also
  resets total counters and reseeds noise to `grad_accum.seed`. RNG state and
  noise draw counter are exposed for checkpoint determinism.

## Self-supervised objectives

### MLM

`MLMConfig { vocab_size, mask_token_id, pad_token_id, ignore_index,
mask_prob, seed, protect_pad, ensure_at_least_one_mask, protected_token_ids }`.

- `mask_mlm_example(tokens, cfg, seed, optional explicit_positions)`:
  eligible positions exclude pad (when `protect_pad`) and
  `protected_token_ids`. With explicit positions, out-of-range throws,
  duplicates are removed/sorted, ineligible positions are skipped. Otherwise
  each eligible position is selected if `u < mask_prob`; if none selected and
  `ensure_at_least_one_mask`, one candidate is chosen uniformly using an extra
  draw.
- Deterministic seed use: selection draws from a `SplitMix64(seed)` stream; a
  separate `SplitMix64(mix(seed, 0x5245504C414345))` stream drives replacement
  for selected positions in ascending order.
- 80/10/10 replacement per selected position: `r < 0.8` -> `mask_token_id`
  (`MaskPolicy::Mask`), `r < 0.9` -> uniform vocab token in `[0, vocab_size)`
  (`Random`), else original token kept (`Keep`). `labels[pos]` is the original
  token for selected positions; all other labels are `ignore_index`.
- `collate_mlm_batch(sequences, cfg, seed, step, max_len)`: per-sample mask
  seed is `mix(mix(seed, cfg.seed), mix(sample_index, step))`; truncates to
  `max_len` when nonzero; pads with `pad_token_id`, label `ignore_index`,
  attention 0. `seq_len` is `max_len` when given, otherwise longest sequence.
  Attention is 1 only for in-sequence non-pad tokens.

### Causal / next-token

`masked_shift(tokens, cfg, input_ids, labels)` sets input to `tokens[0..T-2]`
and labels to `tokens[1..T-1]`, replacing targets equal to `ignore_index` (or
`pad_token_id` when `ignore_pad_targets`) with `ignore_index`.
`collate_causal_batch(sequences, cfg, max_len)` caps shifted positions per
sample at `max_len`, pads with `pad_token_id` / `ignore_index` / mask 0, and
`causal_loss_grad` enforces `vocab == cfg.vocab_size`.

### Cross-entropy and batching

`cross_entropy_loss_grad(logits, rows, vocab, labels, ignore_index,
grad_logits, accumulate_grad)` computes numerically stable softmax
cross-entropy (max-subtracted, double accumulation) averaged over valid
(non-ignored) rows. Gradient is `(softmax - onehot) / valid_tokens`; rows with
`ignore_index` contribute neither loss nor gradient. Out-of-range labels throw
`std::invalid_argument`; zero valid rows yields loss 0 and zeroed gradients in
overwrite mode. When `grad_logits == nullptr`, only the loss is computed.

`shuffle_indices(indices, seed)` is deterministic Fisher-Yates.
`make_batches(n, batch_size, shuffle, seed, drop_last)` returns deterministic
index chunks and throws on `batch_size == 0`.

## Trainer and integration with A14

`TrainerConfig` selects `ObjectiveKind::MLM` or `Causal`, seed, epochs, batch
size, sequence cap, shuffle/drop_last, log cadence, early stopping, history,
periodic checkpointing, and embeds `GradAccumConfig`, `OptimizerConfig`,
`LRScheduleConfig`. `vocab_size` is synchronised with the active objective;
mismatched nonzero vocab values are rejected. `config.seed` drives shuffling,
masking and eval masks; `grad_accum.seed` drives noise.

`ModelHooks` is the A14/model boundary:

- `forward(const TokenBatch&, std::vector<float>& logits)` fills
  `[batch*seq*vocab]` row-major logits.
- `backward(const std::vector<float>& grad_logits)` writes the microbatch
  gradient into the bound `Parameter::grad` arrays (Trainer zeroes grads before
  each microbatch; existing grads are therefore zero on entry).
- optional `set_mode(bool training)` toggles train/eval.

`Trainer` owns optimizer/scheduler/accumulator and refers to external
parameters (`std::vector<Parameter>&`). Per optimizer step it sets
`lr = scheduler.value_at(optimizer.step_count())`, finalizes/averages
microbatches, optimizes (including clipping), logs a token-weighted mean loss
record, and updates the step counter. `train()` runs epochs from `next_epoch()`
to `max_epochs`, evaluates when `evaluate_each_epoch && !eval_data.empty()`,
tracks best eval loss with `early_stop_min_delta` / `early_stop_patience`, and
saves periodic checkpoints. `train_epoch`, `train_microbatch`, `flush_gradients`
and `evaluate` are also exposed separately. Partial accumulation at epoch end is
forced into one final step so epochs end on an optimizer boundary.

Checkpoint hooks (`CheckpointHooks { save, load }`) override default
`CheckpointBridge` file I/O when supplied. `export_checkpoint` /
`import_checkpoint` snapshot parameters (values only), optimizer config/states,
schedule config, step, next epoch, early-stop state, and gradient-noise RNG
state/draw count. Resume validates count/size/names positionally (parameter
order must match because optimizer state is positional), restores configs and
step, rebinds the accumulator, and resumes at the saved next epoch. Periodic
checkpointing mid-epoch records the current epoch so resume replays that epoch
from its start with restored weights/optimizer state. `train()` also saves on
early stop when a sink exists.

A14 integration note: map A14 tensor storage to `Parameter` views (name +
values + grad) or copy in/out around `forward`/`backward` hooks; the trainer
needs no A14 headers. Because A14 headers were absent, no direct A14 include is
used and no `include/qbin/` changes were made.

## Checkpoint bridge format

`CheckpointBridge::serialize` emits a full qbin-v2-layout stream:

- 128-byte header: magic `QWBIN2\0\0`, version 2.0, `header_size=128`,
  flags `0x0F` (LE, ZERO_COPY_CLEAN, STRICT_CHECKSUMS, DETERMINISTIC_BUILD),
  checksum alg 1 (CRC32C), `directory_offset=128`, `directory_size=4*64`,
  `created_unix=0`, `feature_bits=0`, `first_section_offset=align64(128+dir)`,
  header CRC32C with field zeroed, reserved fields zero.
- 64-byte directory entries, sorted by offset (ascending section IDs), kind 1
  (Metadata), flags `REQUIRED|BLOB = 3`, alignment 64, payload version 1,
  payload CRC32C and CRC32. Gaps are zero-padded to 64-byte alignment.
- Sections (payload version 1 each):
  - 256 Metadata: version, `step`, `epoch`, sorted metadata key/value strings.
  - 257 Optimizer: `OptimizerConfig`, step-state count, per-state name, size,
    `m` and `v` buffers (validated sizes/finite values).
  - 258 Schedule: full `LRScheduleConfig`.
  - 259 Parameters: named `float` parameter values.
- 64-byte footer: magic `QWFTR2\0\0`, copies of directory/file metadata,
  `file_crc32c` over `[0, footer_offset)`, `footer_crc32c` with field zeroed,
  end magic `QEND2\0\0\0`.

`deserialize` validates every magic/version/flag/reserved field, header,
directory, footer, file and section CRCs, alignment/ordering/non-overlap/zero
padding, payload versions, required-section presence, unknown required section
rejection, and exact payload consumption. No timestamps or host pointers are
emitted, so equal `CheckpointState` produces byte-identical output.

`serialize_section_payload` / `deserialize_section_payload` provide a
self-contained inner bundle (magic `QWCKPT1\0`, version 1.0, four 24-byte
section entries with size/CRC32C/CRC32 table followed by concatenated payloads
and a trailing CRC32C) for embedding the checkpoint in an existing qbin
extension section; it reuses the same section encoders/decoders.

## Open items / integration notes

1. `docs/spec/neural-ir.md`, `docs/spec/tokenizer.md`, A14 headers and
   `include/qbin/` were not present; APIs use the self-contained
   `Parameter`/`TokenBatch` shapes documented above.
2. No end-to-end compile/test was performed per swarm rules; integration
   should verify build discovery (`src/train/**` wildcard already planned in
   root build files) and any A14 tensor-to-`Parameter` adapter.
3. Trainer resume assumes stable parameter ordering and names across
   checkpoints; changing parameter order requires remapping before
   `import_checkpoint`.
