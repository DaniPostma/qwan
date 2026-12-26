# A07 Report — Run 3: Continuous Batching / Scheduler

Status: complete. Owned paths: `src/runtime/scheduler/` and this report.
Per swarm rules no compile, build, run, test, check, lint, or git command was
executed; verification was limited to source inspection and cross-checking the
contracts against `docs/spec/perf-budget.md` and the existing
`src/runtime/attention/kv_cache.*` / `loader/scheduler.*` interfaces. This
report replaces the prior Run 2 A07 Design Themes report at this path.

## Shipped files

| file | contents |
|---|---|
| `scheduler_types.hpp` | `PriorityClass` (`Interactive`/`Normal`/`Batch`/`Background` + parse/name), `RequestState`, `FinishReason` (incl. deadline/context-limit), `PreemptMode`, `BatchPhase`, `Request`, `SchedulerConfig`, `ModelProfile` (+ `model_c_profile()`), deterministic `effective_priority()` with integer aging, deadline/timeout predicates. |
| `request_queue.hpp/.cpp` | Waiting queue keyed by id; deterministic order `(effective_priority, arrival_seq, id)`; aging promotion; `collect_expired()` for deadline/per-request timeout; snapshots and lookup. No clock inside the queue. |
| `kv_slots.hpp/.cpp` | `KvSlotSnapshot`, abstract `KvHooks`, concrete `KvCacheHooks` adapter over `attention::KvCache`, and `KvSlotPool` (lowest-free-slot allocation, growth/reservation, append accounting, eviction/reset, host snapshot/restore swap accounting). Works with null hooks for dry-run planning. |
| `accounting.hpp/.cpp` | `AggregateBudgetInputs`/`AggregateBudgetResult` and `evaluate_aggregate_budget()` implementing perf-budget §4.2 equations with bandwidth/KV-share/compute-memory gates; `model_c_30k_inputs()`; deterministic `LatencySummary` percentiles (nearest-rank p50/p95/p99). |
| `batch_scheduler.hpp/.cpp` | `BatchScheduler` continuous-batching engine: submit/cancel/cancel_all, `make_step()` admission + chunked prefill/decode token-step batch, preemption/eviction/recompute/swap, `commit_step()` outcome accounting and finish handling, KV hook integration, per-step analytical bandwidth accounting, metrics/stats, finished-request history. |
| `scheduler.hpp` | Umbrella include for the module. |

Module namespace is `qwan::runtime::scheduling` to avoid colliding with the
existing graph-execution `qwan::runtime::Scheduler` in `loader/scheduler.hpp`.

## Request queue and priority/fairness contract

- `Request` fields: caller-supplied `priority`, `priority_bias`, `prompt_tokens`,
  `max_new_tokens`, `token_budget`, `max_context_tokens`, absolute
  `deadline_ms`, relative `timeout_ms`, `client_id`, `allow_preempt`,
  `allow_chunked_prefill`, `tag`; scheduler assigns monotonic `id`,
  `arrival_seq`, `arrival_ms`, normalized budgets and KV position counters.
- Ordering is deterministic: lower `effective_priority` first, then earlier
  `arrival_seq`, then lower `id`. Aging subtracts `aging_step` per complete
  `aging_interval_ms` since `queued_at_ms` (waiting/preempted) or admission
  (active), clamped to `[priority_floor, priority_ceiling]`. This prevents
  starvation of Batch/Background requests without affecting equal-priority
  FIFO determinism.
- `token_budget == 0` derives from `max_new_tokens`; `max_new_tokens == 0`
  derives from `SchedulerConfig::default_max_new_tokens`. Effective output cap
  is `min(token_budget, max_new_tokens)`; prompt must be >= 1 token and fit
  `max_context_tokens`/`kv_tokens_per_slot`.
- Waiting requests advance only when the caller supplies `now_ms`; there are no
  wall-clock calls, RNGs, floating-point comparisons in scheduling decisions,
  or unordered-container iteration in any ordering path.

## Continuous batching lifecycle

1. `make_step(now_ms)`:
   - Enforces global `total_token_budget` if configured, then expires waiting
     and active requests by deadline/per-request timeout, releases their KV
     slots, and records them in `StepPlan::finished_ids`.
   - Admits from `RequestQueue` while `active.size() < max_running_requests`
     and a KV slot is free; under slot pressure preempts a strictly
     lower-priority preemptable active request before retrying. Swap snapshots
     are restored first if present; failed restore falls back to recompute.
   - Orders active requests by `(effective_priority, decode-before-prefill
     within equal priority (configurable), arrival_seq, id)`.
   - Forms one token-step batch up to `max_batch_size` sequence entries and
     `max_batched_tokens` compute tokens. Prefill entries are chunked to
     `max_prefill_chunk_tokens` (unless chunked prefill is disabled or the
     request disallows it on its first prompt), bounded by step budget,
     context limit, and KV watermark. The chunk that completes prefill marks
     `prefill_complete` and `produces_token` (1 output). Decode entries reserve
     up to `max_decode_tokens_per_request` tokens (default 1) and produce that
     many outputs unless outcomes report otherwise.
   - Enforces the KV watermark `floor(kv_slots * kv_tokens_per_slot *
     kv_watermark)`: preempts lower-priority active requests first; if no victim
     exists, a chunked prefill shrinks its chunk to fit remaining watermark
     headroom, otherwise the candidate is deferred to a later step. The step
     loop rechecks context limits and output budgets and can finish requests
     with `ContextLimit` / `TokenBudget` while planning.
   - Grows the per-slot KV capacity and records `tokens_used` via hooks at plan
     time so resident-token projections match the produced batch.
   - Each `BatchEntry` exposes `request_id`, `arrival_seq`, `client_id`,
     `priority`, `priority_key`, `phase`, `kv_slot`, `token_start`,
     `token_count`, `prefill_complete`, `produces_token`,
     `planned_output_tokens`, `kv_tokens_before/after`,
     `attention_read_tokens`, and `context_tokens` — sufficient for an engine
     to run paged/contiguous attention on the exact slot/token ranges.
2. Engine executes the plan externally.
3. `commit_step(StepExecution)`:
   - Matches outcomes by `request_id` (missing outcomes default to the plan's
     planned output count; duplicate outcome ids keep the first).
   - Applies `produced_tokens` clamped to remaining request and global token
     budgets, records TTFT / inter-token latency samples and per-class generated
     tokens, transitions completed prefills to Decode, honors
     EOS/`finished` and engine errors, and enforces token/context limits.
   - Releases KV slots and swap snapshots for finished/cancelled requests and
     records `CommitReport` ids.
   - Clears the in-flight plan. `make_step()` returns `valid == false` if
     called again before commit; empty plans are non-blocking and may be
     committed as no-ops.

### Preemption / eviction / recompute-swap

`PreemptMode::Recompute` (default): release/evict the victim's KV slot,
reset `computed_tokens = 0`, set `prefill_target = prompt_tokens +
generated_tokens`, requeue as `Preempted`, and later re-prefill that context
(tracked by `recompute_tokens`). `PreemptMode::Swap`: snapshot the slot's KV
state to host memory via `KvHooks::snapshot_slot`, release the slot, requeue,
and restore into a newly acquired slot on admission via `restore_slot`; if
restore fails, counts `swap_restore_failures` and falls back to recompute.
`PreemptMode::Reject`: never preempt; admission/watermark pressure defers.
Victims are `allow_preempt` active requests selected by worst effective
priority, prefill-before-decode, newest arrival_seq, then highest id
(deterministic). `KvSlotPool` also supports explicit `release(slot, evict)` and
`reset()` for slot eviction on completion/cancellation.

### Cancellation / deadlines / timeouts

- `cancel(id, now_ms, report)` removes waiting requests immediately; active
  requests not in an in-flight plan finish immediately; active requests present
  in the in-flight plan set `cancel_requested`/`cancel_pending_` and finish as
  `Cancelled` during `commit_step` (engine work for that step is not counted as
  generated output). `cancel_all` cancels all waiting and non-in-flight active
  requests deterministically by id, deferring in-flight entries the same way.
- Deadline (`now >= deadline_ms`) and timeout (`now - arrival_ms >= timeout_ms`)
  expire waiting and active requests in `make_step`, release KV, and count
  separately (`timed_out`, `deadlines_expired`). If both are true, deadline
  takes precedence.

## KV cache slot integration hooks

`KvCacheHooks` adapts an initialized `attention::KvCache` (requires
`max_batch >= kv_slots`):

- `reset_slot(slot)` -> `KvCache::reset_slot`.
- `ensure_capacity(slot, tokens)` -> `KvCache::reserve(tokens)` (global per-slot
  capacity growth; existing live data is preserved by `KvCache::reserve`).
- `capacity(slot)` -> `KvCache::capacity()`.
- `snapshot_slot()` copies each layer's live `keys_for`/`values_for` rows
  `[layer_length, Hkv, Dhead]` into a `KvSlotSnapshot`.
- `restore_slot()` resets the slot, reserves `token_count`, and appends each
  layer back through `KvCache::append` with shape `[T, Hkv, Dhead]`.

To use a different KV store, implement `KvHooks` and pass it to
`BatchScheduler::initialize(&hooks)`. Passing `nullptr` keeps logical slots
only (useful for planning/accounting tests without attention memory).

## Throughput / bandwidth accounting

`StepPlan` carries analytical accounting when `SchedulerConfig::model.usable()`
(default `model_c_profile()`):

- Weight bytes are read **once per batch step**:
  `B_weights_step = P_active * b_w / 8`, then amortized over the step's
  `planned_output_tokens` (prefill completion tokens + decode tokens).
- KV read bytes sum `attention_read_tokens * kv_bytes_per_token` across
  entries where `kv_bytes_per_token = L * 2 * H_kv * D_head * (b_kv / 8)`.
- Activation bytes = `total_compute_tokens * activation_bytes_per_token`
  (or a direct per-step value in aggregate math).
- `modeled_tok_per_s = (B_wall * eta / B_step) * planned_output_tokens`, and
  `required_gflops` derives from `2 * P_active * total_compute_tokens` plus
  `4 * L * H * D_head * sum(token_count * attention_read_tokens)`, divided by
  the modeled step time. Stats accumulate weight/KV/activation/modeled bytes,
  modeled output tokens, and a bytes-weighted average modeled tok/s.
- This directly expresses the batching win: adding concurrent decode requests
  leaves `B_weights_step` fixed and raises `tokens_step`, while adding
  `N_batch * C * KV_model_token` of KV traffic and memory; the scheduler caps
  batch token budget, batch size, KV watermark, and preempts to stay within
  the configured concurrency envelope.

## 30k aggregate math (`evaluate_aggregate_budget`)

Implements `docs/spec/perf-budget.md` §4.2/§5.3 G2a checks with
`model_c_30k_inputs()` defaults (Model C: `P_active = 3.28M`, `b_w = 5`,
`b_kv = 16`, `L = 4`, `query_heads = 4`, `kv_heads = 1`, `head_dim = 64`;
`C = 256`, `N_batch = 8`,
`N_requests = 32`, `B_wall = 40 GB/s`, `eta = 0.70`, `compute = 300 GFLOP/s`,
4 GiB with 0.85 safety factor):

- `KV_model_token = 4 * 2 * 1 * 64 * 2 = 1,024 B/token`.
- `B_weights = 3,280,000 * 5/8 = 2,050,000 B`.
- `B_kv = 8 * 256 * 1,024 = 2,097,152 B`.
- `tokens_step = 8`; `B_act = 8 * 20,000 = 160,000 B`.
- `B_step = 4,307,152 B`; `B_eff = 28 GB/s`.
- `modeled_tok_per_s = (28e9 / 4,307,152) * 8 ≈ 52,006 tok/s` (>= 30,000 pass).
- `kv_fraction = 2,097,152 / 4,307,152 ≈ 48.7%` (<= 50% pass).
- `flops/token = 2*3.28M + 4*4*4*64*256 = 7,608,576`;
  `required = 30,000 * 7,608,576 ≈ 228.26 GFLOP/s`; at 300 GFLOP/s headroom
  ≈ 31.4% (>= 10% pass). At the CPU-only 80 GFLOP/s planning value this
  profile fails compute (228 GFLOP/s required), matching the spec warning that
  Model C at 30k needs iGPU offload or smaller active count/lower context.
- Working set: `2,100,000 + 32 * 256 * 1,024 + 200,000 = 10,688,608 B`
  (~10.2 MiB) <= 4 GiB * 0.85 (pass).

All values above are analytical budget arithmetic, not measurements. Context
length is the dominant KV constraint: at `C = 512`, `N_batch = 8` yields
`B_kv = 4.19 MB`, pushing KV share above 50% and reducing modeled throughput;
the evaluator reports per-gate booleans so a claim can attribute failure
(`kv_share`, `compute`, `bandwidth`, `memory`) honestly.

`SchedulerMetrics` reports measured `generated_tokens`, per-phase tokens,
batch/token maxima, KV resident/reserved/utilisation, latency summaries
(TTFT, inter-token, wait, E2E), and measured total/decode tok/s over the
active step span, separate from modeled values.

## Integration notes / open items

1. **CMake ownership:** `CMakeLists.txt` currently lists runtime source globs
   per subdirectory for `QWAN_LIB_SOURCES` (`dense`, `ops`, `attention`,
   `loader`); it does not yet include `src/runtime/scheduler/*.cpp`. The
   `QWAN_RUN_SOURCES` glob (`src/runtime/*.cpp`, recursive) would pull
   scheduler sources into the `qwan-run` executable only. Integrator should add
   `${CMAKE_CURRENT_SOURCE_DIR}/src/runtime/scheduler/*.cpp` to
   `QWAN_LIB_SOURCES` and exclude scheduler objects from `QWAN_RUN_SOURCES`
   (via a `list(FILTER ... EXCLUDE REGEX "/scheduler/")`) so the module is in
   the static library without duplicate compilation in the run target.
2. **Attention/KV caller:** initialize `attention::KvCache` with
   `max_batch >= config.kv_slots` and `initial_capacity` >= first prefill
   chunk; wrap it in `KvCacheHooks`, call
   `BatchScheduler::initialize(&hooks)`. Engine must append KV for the tokens
   in each `BatchEntry` (`token_start .. token_start+token_count`) into
   `entry.kv_slot` before/while producing its outputs; the scheduler tracks
   lengths/reservations and snapshot/restore.
3. **Token storage:** the scheduler is token-id agnostic (int32 ids are only
   carried in optional `EntryOutcome::tokens`). The serving engine owns output
   buffers/tokenizer state; for recompute it must retain
   `prompt_tokens + generated_tokens` token ids so a preempted request can be
   re-prefilled. Swap restores KV without tokens but recompute fallback needs
   the token history.
4. **Step contract:** callers must commit every plan with work before the next
   `make_step`; empty plans are committable no-ops. If engine execution is
   asynchronous, cancellation before commit defers to the commit report.
5. **Time source:** all latency/deadline/aging behavior depends on the
   caller's monotonic integer millisecond clock; nothing reads the system clock.
   Modeled bandwidth accounting is planning-only and must not be reported as
   measured tok/s per perf-budget §5.
