# A14 — Sub-Second Optimization (Run 3)

Scope: `src/train/optim/**` and this report only. No compile, build, run, test,
check, lint, or git command was executed. C++17 standard library only; no
third-party AI/network dependencies; no TODO stubs. `docs/spec/training-*.md`
was not present in the checkout, so the existing `src/train/types.hpp`
(`Parameter`, `SparseGradient`, `SplitMix64`) and the existing training stack
were used as the interface contract. This report supersedes the prior Run 2
A14 text at this shared path per Run 3 path ownership.

## Shipped files

All code is in `namespace qwan::train::optim`, distinct from the existing
`qwan::train::Optimizer`, and includes `../types.hpp` read-only.

| file | contents |
|---|---|
| `src/train/optim/optim.hpp` | Umbrella header re-exporting the full toolkit. |
| `src/train/optim/common.hpp/.cpp` | Flat-parameter layout (`make_layout`, flatten/unflatten values & grads, zero, scaled updates), finite checks/sanitizers, overflow-safe scaled L2 norm, `safe_sqrt`/`safe_rsqrt`/`safe_div`/`pow_int`, `OptimizerStats`. |
| `src/train/optim/precision.hpp/.cpp` | BF16 and IEEE FP16 emulation with nearest-even / truncate / stochastic rounding, BF16 pack/unpack, emulated low-precision matvec (FP32 accumulate), `MixedPrecisionConfig`, `LossScaler` (dynamic loss scaling, unscale, overflow skip), `MasterWeights` (FP32 master + low-precision compute sync), memory estimator. |
| `src/train/optim/clipping.hpp/.cpp` | Global L2 norm clipping, elementwise value clipping, AGC-style adaptive per-parameter unit clipping (skips bias/norm names by default), non-finite sanitization/counting, raw flat-gradient clipping helpers, `ClipResult`. |
| `src/train/optim/schedules.hpp/.cpp` | `SecondsBudgetSchedule`: Constant, WarmupCosine, WarmupLinear, OneCycle (with optional momentum cycle), WarmupInverseSqrt, WarmupPolynomial; linear warmup with non-zero first update; `steps_for_seconds`; `configure_time_budget`; `replan_remaining_time` for deadline-driven decay; `lr_at_elapsed` / `momentum_at`. |
| `src/train/optim/adam_variants.hpp/.cpp` | Unified adam-variant optimizer with state snapshot/restore: AdamW, CautiousAdamW (sign-agreement mask, optional mask-mean normalization), Lion (sign momentum with weight decay), AdafactorLite (diagonal, contiguous block-diagonal, or rank-1 row/col factored 2D second moment; optional momentum; RMS update clipping). Gradient clipping integrated before update. |
| `src/train/optim/sparse.hpp/.cpp` | Sparse utilities: deterministic coalesce/dedup, validation, dense conversion, top-k and threshold sparsification, `SparseGradientAccumulator`; `SparseAdamWOptimizer` with lazy moment decay for sparse parameters (exact for skipped zero-gradient steps), dense clipping on dense params, decoupled weight decay semantics matching dense AdamW. |
| `src/train/optim/checkpoint.hpp/.cpp` | Gradient checkpointing: `build_checkpoint_plan` (explicit segment size, sqrt heuristic, or memory-budget optimum), `CheckpointDecision` memory-reduction ratio, `run_checkpointed_forward_backward` with boundary-only saving, segment recomputation, callback-driven layer forward/backward, stats (forwards, recomputed forwards, saved/peak bytes). |
| `src/train/optim/second_order.hpp/.cpp` | Matrix-free Hessian-free optimizer: `HvpFunction`, preconditioned `conjugate_gradient` with damping and non-positive-curvature detection, central-difference HVP helper from a gradient callback, `HessianFreeOptimizer` with Levenberg-Marquardt damping adaptation, trust-region step-norm cap, gradient fallback, clipping, stats. K-FAC-lite: `KFACLayer` accumulating input/second-moment factors and output-gradient factors (diagonal or block-diagonal), Cholesky solves for `(G + λI)^{-1} grad (A + λI)^{-1}`, EMA or cumulative factors, external factor injection, `apply_kfac_natural_gradients`. |

## Key contracts

- **Optimizer API shape:** `step(std::vector<Parameter>&)` with gradients in
  `Parameter::grad`; `AdamVariantOptimizer` and `HessianFreeOptimizer` expose
  `last_stats()`, `set_lr`, `set_step_count`, `reset_state`; Adam variant and
  sparse AdamW support `restore_state` with validation.
- **Precision pipeline:** `MasterWeights mo` from initial params →
  `mo.sync_compute_from_master(compute, precision, mode, rng)` → forward /
  backward on compute params → `mo.sync_master_grads_from_compute(compute)` →
  `LossScaler::unscale_grads(mo.master())` → if finite, `optimizer.step(mo.master())`
  → `LossScaler::update(found_nonfinite)`. Loss scaler skips the step on
  overflow and backs off; replay is caller-owned (re-run backward or skip).
- **AdafactorLite:** `cfg.shapes[i] = {rows, cols}` enables rank-1 factored
  statistics for a 2D flat parameter (row-major, rows*cols == size); invalid
  or missing shape hints fall back to block or diagonal storage. State size
  drops from O(n) second moments to O(n/block_size) or O(rows+cols).
- **Sparse:** `SparseAdamWOptimizer::step(params, sparse_grads)` treats a
  non-empty sparse gradient as replacing the dense update for that parameter.
  Sparse values are assumed already scaled/unclipped (same convention as the
  existing `Optimizer`). Caller can build them with `sparsify_topk`,
  `SparseGradientAccumulator`, or `coalesce_sparse_gradient`.
- **Checkpointing:** `run_checkpointed_forward_backward` takes layer callbacks
  `forward(layer, x, y)` and `backward(layer, x, y, gy, gx)`; the layer stack
  is split into segments, only segment-boundary inputs are saved, and each
  segment is recomputed during reverse traversal. `CheckpointStats` reports
  exact callback counts and analytical memory estimates.
- **Hessian-free:** `HessianFreeOptimizer::step(params, hvp, diag_precond)` solves
  `(H + λI)p = -g` by PCG (`lr` scales the step; `max_step_norm` caps it).
  Non-positive curvature or HVP failure falls back to a scaled `-g` step when
  `fallback_to_gradient` is true. Use `make_finite_difference_hvp` with a
  gradient callback for models without double backward (2 gradient evals per
  HVP; capped by `max_elements`).
- **K-FAC-lite:** layer convention `y = x W^T`, `W` row-major `[out, in]`.
  Accumulate per microbatch with `accumulate(batch, activations, output_grads)`
  (or separate factor calls), then call `precondition_grad(weight_grad, out, in)`
  or `apply_kfac_natural_gradients` to replace raw weight gradients with the
  natural gradient before an AdamW/Lion step. `set_factors` accepts precomputed
  averaged covariances.

## Numerical stability and correctness safeguards

- All optimizers use FP64 accumulation where cancellation matters (bias
  correction powers, variance denominators, gradient norms, K-FAC factors and
  Cholesky solves, CG dot products); stored state remains FP32 (K-FAC factors
  are double internally for conditioning).
- Bias corrections use integer repeated squaring (`pow_int`) and guard
  denominators with `eps`; zero/negative second moments cannot divide by zero.
- Non-finite gradients are counted and sanitized (clipping, sparse coalesce,
  Adafactor/all variants); optional `reject_nonfinite` causes clipping to return
  false so callers skip the step.
- Clipping uses scale-aware L2 accumulation to avoid overflow/underflow;
  sparse AdamW clips dense gradients only and rejects adaptive mode explicitly.
- CG halts on non-positive curvature and returns zero update on HVP failure;
  Hessian-free adapts damping upward on fallback/non-convergence and downward
  on convergence.
- K-FAC Cholesky decomposition adds damping and fails closed on non-PD blocks.
- Loss scaler detects non-finite gradients after unscaling and backs off scale;
  `scale_loss` refuses values that overflow when scaled.

## Compute and memory budget

Per parameter element (persistent training state; gradient and compute weights
allocated by the existing training loop):

| method | persistent state | notes |
|---|---|---|
| AdamW / CautiousAdamW | `m` + `v` = 8 B/elem | FP32; plus `scratch_` transient 4 B/elem during step |
| Lion | `m` = 4 B/elem | transient 0 (in-place update) |
| AdafactorLite diagonal | `v` (+ `m` if momentum) = 4–8 B/elem | |
| AdafactorLite block (`B=64`) | ~`n/B * 4` B/elem + optional `m` | ~0.06 B/elem second moment; near-free for large matrices |
| AdafactorLite factored 2D | `(rows+cols)*4` B/param | e.g. 512×512: 4 KB vs 1 MB diagonal |
| SparseAdamW | `m` + `v` + `last_step` = 12 B/elem | lazy sparse path still stores dense per-element state; sparse grads only touch `nnz` moment entries plus full scan if decoupled weight decay > 0 |
| Hessian-free CG workspace | ~5×FP64 + ~3×FP32 vectors ≈ 52 B/elem transient | plus one HVP call per CG iteration |

Mixed-precision full training (from `estimate_mixed_precision_memory`):
FP32 master 4 B + BF16 compute 2 B + FP32 grad 4 B + optimizer states
(2 tensors: 8 B) = **18 B/param** (vs 20 B/param without mixed compute);
`1M params ≈ 18 MB`, `10M ≈ 180 MB`, `100M ≈ 1.8 GB` excluding activations.
BF16/FP16 packing halves frozen/checkpointed weight and activation storage.

Checkpointing memory: for `L` layers, activation bytes `A`, segment size `S`,
`ceil(L/S)` saved boundaries: saved bytes `= ceil(L/S)*A`; peak estimate
`= saved + 2*S*A` (working buffers while recomputing one segment). With the
default sqrt heuristic (`S≈sqrt(L)`), saved memory scales as `sqrt(L)*A`
instead of `L*A`. For `L=24`, `A=64 KB`: full activation stack ~3 MB; default
checkpoint saved ~320 KB, peak ~960 KB. Compute cost is one extra forward pass
per step (roughly `+33%` of forward+backward if fwd≈bwd), regardless of segment
count; each layer forward is called twice total.

Compute complexity:
- AdamW / Cautious / Lion / Adafactor-lite: `O(N)` per step, memory-bandwidth
  bound (~10–20 FLOPs/element; on the reference 2019 laptop class with
  ~10–20 GB/s effective streaming, a 1M-parameter step moves on the order of
  10–25 MB including params/grad/state, i.e. ~1–2.5 ms theoretical memory time;
  measured numbers require the perf measurement process, not claimed here).
- SparseAdamW: `O(nnz)` when `weight_decay == 0`; decoupled weight decay scans
  the full parameter (`O(N)`) by design (matches dense AdamW semantics).
- Hessian-free: `O(cg_iters * HVP cost)`; `cg_iters` default 20, tune down to
  5–10 for seconds budgets or tiny models. Finite-difference HVP costs 2 extra
  gradient evals per CG iteration, so reserve it for small models under
  `max_elements`.
- K-FAC-lite: factor accumulation is `O(batch * B * (in+out))` in block mode
  (diagonal mode is `O(batch * (in+out))`); preconditioning per layer is
  `O(B * in * out + (in+out) * B²)` for block Cholesky solves; state bytes
  `8 * Σ(in*B + out*B)` for block mode (~`128*(in+out)` B at `B=16`, e.g.
  ~1 MB for 512×512 vs ~4 MB full double covariances; diagonal mode
  `8*(in+out)` B = ~8 KB for 512×512). Choose `B=8–32` on weak CPUs.

## Integration notes

- **Build discovery caveat:** root `CMakeLists.txt` currently globs
  `src/train/*.cpp` non-recursively, so `src/train/optim/*.cpp` will not be
  compiled automatically. Integrator must either add
  `${CMAKE_CURRENT_SOURCE_DIR}/src/train/optim/*.cpp` to `QWAN_LIB_SOURCES`,
  or include/compile these `.cpp` files through an owned `src/train` source.
  No root build files were edited by A14. Headers include `../types.hpp`
  relative to `src/train/optim`, so either include `src/train/optim/optim.hpp`
  by path or add `src/train` to the target include directories.
- **Existing training loop:** `TrainerConfig`/`training_loop.cpp` still use the
  pre-existing `Optimizer`; no behavior changes were made there. Wire new
  optimizers by constructing e.g. `AdamVariantOptimizer` from the desired
  variant config, calling `set_lr(schedule.lr_at(step))` each step, and passing
  `parameters` after backward. Use `SecondsBudgetSchedule::configure_time_budget`
  from CLI `train --seconds` style budgets (estimate steps/sec from a warmup
  step) and `replan_remaining_time` at epoch/log boundaries so cosine/one-cycle
  decays finish on the deadline. `EpochStats`/checkpoint format can serialize
  `states()` verbatim (`name`, `size`, `m`, `v`, plus Adafactor `row/col`,
  `block_size`, `adafactor_step`) and restore via `restore_state`.
- **Gradient clipping:** replace/augment existing `OptimizerConfig::max_grad_norm`
  handling with `GradientClipConfig`; `AdamVariantOptimizer`/`HessianFreeOptimizer`
  apply it internally. If keeping the existing `Optimizer`, `clip_gradients`
  helper can be called before its `step` (note existing optimizer would clip
  again if its own config is nonzero; set its fields to 0).
- **Sparse embeddings:** map each embedding table parameter to a `Parameter`
  and supply `SparseGradient` per table; use `SparseGradientAccumulator` across
  microbatches then `coalesce_sparse_gradient`; scale by `1/accum_steps` first
  if needed since sparse values are not clipped.
- **Checkpointing with the backprop hooks:** expose each model layer as the
  two callbacks and pass token/batch activation vectors; gradient accumulation
  works because `run_checkpointed_forward_backward` only handles activations,
  while parameter grads are accumulated by the backward callback. Set
  `CheckpointConfig::memory_budget_bytes` from the remaining RAM after
  weights/optimizer state (use `estimate_mixed_precision_memory` and the
  `state_bytes()`/`estimated_state_bytes()` helpers). `CheckpointDecision` gives
  the expected memory reduction for logging.
- **Second-order on weak hardware:** Hessian-free requires an HVP callback;
  true HVP needs a second-order backward in the model backend, otherwise use
  `make_finite_difference_hvp` with a flat-parameter gradient wrapper. On the
  reference laptop use it only for small models (say < 1M params), CG iters
  5–10, and keep `fallback_to_gradient=true`; K-FAC-lite is the cheaper
  large-model approximation: capture `x` and `gy` for linear layers, round-robin
  accumulate factors per microbatch, call `precondition_grad` before an
  AdamW/Lion update (optionally combine with `SecondsBudgetSchedule`).
  For very tight memory use K-FAC diagonal mode (diagonal factors only) or
  AdafactorLite block/factored.
- **Mixed precision:** use `MasterWeights` + `LossScaler` around the existing
  forward/backward; `quantize_vector`/`pack_bf16` for frozen weights or
  checkpoint storage; `low_precision_matvec` is a correctness reference for
  emulated BF16/FP16 GEMM (not a SIMD kernel). On hardware without BF16/FP16
  ISA this saves storage/bandwidth while arithmetic remains FP32.
- **Defaults tuned for seconds budgets:** CautiousAdamW or AdamW with
  `WarmupCosine` (5–10% warmup via `warmup_ratio`), `peak_lr ≈ 1e-3–3e-3` for
  small models; `OneCycle` with `pct_start=0.25–0.3`, `div_factor=10–25`,
  `final_div_factor=1e3–1e4`; Lion at `lr≈1e-4–3e-4`, `beta1=0.9, beta2=0.99`;
  AdafactorLite at `lr≈1e-3`, `beta2=0.999`, `block_size=64`,
  `clip_threshold=1.0`.

## Open items / verification notes

- No runtime validation was performed due to the swarm no-compile rule; code
  was verified by reading. Integrator/CI should smoke-test: BF16/FP16
  round-trips and special values (NaN/Inf, subnormals, overflow boundary),
  LossScaler overflow skip, each Adam variant vs a tiny quadratic, sparse vs
  dense AdamW equivalence on zero untouched gradients, schedule endpoints and
  time replanning, checkpointed vs non-checkpointed gradients on a 3-layer
  MLP, CG on a small SPD matrix and negative-curvature detection, and
  K-FAC block precondition on a tiny linear layer.
- SparseAdamW always applies decoupled weight decay to the full tensor when
  `weight_decay > 0` (matching dense AdamW semantics); non-decoupled L2 in
  sparse mode is applied only to touched entries and documented as a
  limitation. `last_step` is uint32-saturating, sufficient for sub-second /
  short-budget training; very long runs (> 4.29e9 steps) should reset state
  or switch to dense AdamW.
- `HessianFreeOptimizer` finite-difference HVP allocates two full parameter
  copies per call; keep `max_elements` small and prefer a true HVP backend when
  available.
- K-FAC factors are stored as doubles internally for stable Cholesky; the state
  footprint reported is for doubles. A float storage variant can be added if
  memory pressure dominates.
- `docs/spec/training-*.md` and training-loop integration (e.g. a unified
  optimizer factory or CLI flag) were outside owned paths; the package is
  drop-in at the `Parameter` level and requires only the CMake glob addition
  (or inclusion from `src/train`) noted above.
