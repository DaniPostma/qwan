# A33 — INSTANT-TRAIN ORCHESTRATOR (Run 3)

## Scope and hard constraints

A33 implements the Run 3 "train on this corpus in N seconds" orchestrator in
`src/train/pipeline/`. It is a self-contained C++17 standard-library component:
there is no third-party code, no external model/runtime dependency, and no
compile-time dependency on the sibling Run 3 modules or the scrape pipeline.
All integration with concrete trainers, evaluators, scrape/ingest engines and
native artifact codecs goes through explicit callback seams.

The module was written under the Run 3 rules: no compile/build/run/test/check/
lint commands and no git operations were executed. Verification is therefore
limited to manual consistency review (see "Verification limitations").

`docs/spec/training-*.md` and `docs/spec/settings.md` were not present in the
tree when this work was done. Interfaces were derived from the existing Run 2
and Run 3 headers, the scrape pipeline, qbin index/wire code and Run 2
TUI feed parsers, which were read read-only.

## Files owned / changed

Only the following files were authored or replaced:

- `src/train/pipeline/types.hpp`, `src/train/pipeline/types.cpp`
  — status/error envelope, pipeline/task/strategy/stage enums and parsers,
  task/corpus/hardware profiles, budget/usage, cancellation token, steady and
  manual clocks, small summary helpers.
- `src/train/pipeline/util.hpp`, `src/train/pipeline/util.cpp`
  — CRC32C/CRC32, hex and token-safe encodings, deterministic JSON/double
  formatting and parsing, overflow-safe arithmetic, line/workspace path helpers,
  atomic file writes (temp + rename), deterministic ASCII-lower tokenizer,
  token-count estimator and little-endian readers/writers.
- `src/train/pipeline/events.hpp`, `src/train/pipeline/events.cpp`
  — TUI-compatible `train.run` / `train.metric` / `train.status` /
  `train.checkpoint` / `train.log` event bus, callback and JSONL sinks,
  deterministic timestamps, metric aliases and nested payloads.
- `src/train/pipeline/budget.hpp`, `src/train/pipeline/budget.cpp`
  — deterministic budget resolution, integer basis-point stage allocation,
  structural validation, step/token estimation and atomic budget accounting
  with per-stage clocks/peaks.
- `src/train/pipeline/strategy.hpp`, `src/train/pipeline/strategy.cpp`
  — deterministic integer scoring/ranking of all five strategies
  (Adapter, FastWeight, Distill, Retrieval, OnePass), forced-strategy override,
  task inference, hyper-parameter derivation and plan construction.
- `src/train/pipeline/evaluation.hpp`, `src/train/pipeline/evaluation.cpp`
  — evaluation request/result/status contract, `EvalHarness` and callback
  harness, evaluation policy enforcement, event emission, metric summary and
  streaming mean/variance accumulator.
- `src/train/pipeline/export.hpp`, `src/train/pipeline/export.cpp`
  — deterministic BM25 `RetrievalIndex` build/search/binary serialize/
  deserialize, artifact envelope codec, metadata/manifest builders, shipping
  with optional native payload hooks, atomic artifact writes and artifact load.
- `src/train/pipeline/state.hpp`, `src/train/pipeline/state.cpp`
  — serializable `PipelineState` (plan, hyper-parameters, stage records,
  usage, corpus stats, metrics, artifacts, documents/chunks, native payload
  blobs, manifest path) with trailing CRC32C and atomic save/load.
- `src/train/pipeline/pipeline.hpp`, `src/train/pipeline/pipeline.cpp`
  — five-stage orchestrator (`Scrape -> Ingest -> Adapt -> Evaluate -> Ship`),
  local deterministic corpus preflight/discovery, default handlers, resume,
  cancellation, event wiring, budget charging, autosave and completion summary.
- `docs/swarm/A33-report.md` — this report (replaced the Run 2 Studio TUI A33
  report).

No files outside `src/train/pipeline/` and this report were modified.
`CMakeLists.txt` already globs `src/train/*.cpp` and needed no edit.

## Infrastructure vs research hypothesis

### Implemented infrastructure (deterministic engineering)

- Strategy selection is a deterministic integer score in `[0, 1000]` built from
  `task_fit`, `corpus_fit`, `supervision_fit`, `budget_fit`, `hardware_fit` and
  `data_efficiency`, with explicit tie-breaking by strategy enum order. All
  five strategies are ranked and reported with rationale/confidence. Callers
  can force a strategy with `StrategyRequest::has_forced_strategy`.
- Budget planning treats `Budget` zero fields as "derive deterministically":
  wall time defaults to 60 s, memory/bandwidth/tokens/steps derive from the
  hardware/corpus/strategy profile. Wall and bandwidth are apportioned across
  stages with integer basis-point tables; retrieval forces step/token training
  budgets to zero. Accounting is atomic and tracks elapsed time, steps, tokens,
  bandwidth and peak memory against global limits.
- A run is resumable. State is line-oriented text with hex-encoded strings/
  blobs, deterministic doubles, an explicit end marker and a trailing CRC32C.
  Saves are atomic. Resume validates `run_id` and a FNV-style input signature
  (overridable with `allow_resume_mismatch`), resets non-`Done` stages to
  `Pending`, skips completed stages and continues from saved corpus/stage
  state. Stage completion autosaves by default.
- Cancellation is cooperative via `CancelToken::request_cancel()`, checked
  before stages and around evaluation; cancelled/failed runs persist state and
  emit terminal status/run events.
- Stages are pluggable via `StageHandlers`. Built-in defaults cover local
  deterministic file/directory/inline preflight, whitespace chunking with
  overlap, retrieval-index compilation (Retrieval strategy), evaluation
  contract dispatch and artifact shipping. Missing handler support fails
  explicitly rather than silently claiming success.
- Evaluation never pretends to have run tests. With no `EvalHarness`, the
  contract yields `EvalStatus::NotRun` and `eval_executed=0`; policies can
  require execution or metrics and convert non-compliance into `EvalFailed`.
  Metrics are finite-checked and policy-checked (loss/accuracy/quality target).
- Export writes deterministic, self-describing artifact envelopes (`QWA33ART`
  magic, version, kind, payload length, payload CRC32C) for `model.qbin`,
  `adapter.qadapter`, `checkpoint.ckpt`, `retrieval.qidx`, plus a canonical
  `manifest.json` (`qwan.train.pipeline.ship.v1`). Writes are atomic; hooks can
  inject native payload bytes. `RetrievalIndex` provides a standalone
  deterministic BM25 build/search/serialize/deserialize format.
- Events are JSONL with schema `qwan.train.event.v1` and the stable Run 2 event
  types. Metric payloads include both canonical names and TUI/log-parser aliases
  without duplicate JSON keys; deterministic timestamps are supported for
  reproducible feeds.

### Research hypotheses / non-claims

- The scoring weights, basis-point stage fractions, memory caps, token-rate
  multipliers, token-count heuristic (`estimate_token_count`) and step-size
  formulas are deterministic engineering priors, not empirically validated
  learning-quality predictions. They are research hypotheses about how a
  budgeted instant-train run should behave and are expected to be tuned against
  real corpora and benchmarks.
- Choosing a strategy from a `TaskProfile`/`CorpusStats` description is a
  heuristic; it does not establish that the selected strategy will meet a
  quality target. Only a real evaluation harness and real sibling trainers can
  establish quality.
- Built-in archive payloads are metadata envelopes, not full native qbin v3
  model containers, adapter weights or trained tensors. Native codecs and
  training must be connected through handler/hook seams before artifacts are
  usable by downstream runtimes.
- Default local "scrape"/"ingest" behavior treats input files as plain text and
  uses a whitespace/punctuation token estimator; it is not a substitute for the
  full Run 2 scrape pipeline on HTML/PDF/network sources.

## Key public APIs (namespace `qwan::train::pipeline`)

- `Pipeline`, `PipelineConfig`, `StageHandlers`, `StageContext`, `StageOutputs`,
  `RunResult` (`pipeline.hpp`) — construct with a config, optionally attach
  `handlers`, `eval_harness`, `ship_hooks`, `clock`; call `run()`; inspect
  `state()`, `plan()`, `events()` and `cancel_token()`.
- `StrategyPlanner` (`strategy.hpp`) — `score`, `plan`, `infer_task`,
  `validate_request`, `derive_hyperparameters`, `describe_score`;
  `StrategyRequest`, `StrategyPlan`, `StrategyHyperparameters`.
- `BudgetAllocator`, `BudgetAccount`, `BudgetPlan`, `StageAllocation`
  (`budget.hpp`) — `resolve`, `allocate`, `validate`, `estimate_steps`,
  `charge`, `can_afford`, remaining/utilization queries.
- `EvaluationContract`, `EvalHarness`, `CallbackEvalHarness`, `EvalPolicy`,
  `MetricAccumulator` (`evaluation.hpp`) — `run`, `apply_policy`,
  `validate_request`, `validate_result`, `emit_events`, `summarize`.
- `RetrievalIndex`, `ArtifactCodec`, `Exporter`, `ShipConfig`, `ShipInput`,
  `ShipHooks`, `ShipResult`, `ShippedArtifact` (`export.hpp`) — index
  `build/search/serialize/deserialize`, envelope `encode/decode`, `ship`,
  `load_artifact`, metadata/manifest builders.
- `PipelineState`, `PipelineDocument`, `PipelineChunk`, `StageRecord`,
  `ArtifactRecord` (`state.hpp`) — `serialize/parse/save/load`,
  `reset_for_resume`, per-stage access.
- `EventBus`, `JsonlEventSink`, `CallbackSink`, `Event` (`events.hpp`) —
  emit/format TUI-compatible events; `CancelToken`, `Clock`, `SteadyClock`,
  `ManualClock`, `HardwareProfile`, `TaskProfile`, `CorpusStats`, `Budget`
  (`types.hpp`).

## Default run behavior

- Inputs: `PipelineConfig::input_paths` (files/directories, deterministically
  sorted; recursive by default) plus `inline_documents`. Files can be capped by
  `max_file_bytes` and truncated or skipped (`skip_large_files`); hidden entries
  are skipped unless `include_hidden`. `max_documents` limits corpus size.
- Outputs/state default under `workspace_dir` (`qwan_train_output`):
  `state.qstate`, optional `events.jsonl` (`write_events`), and artifacts under
  `workspace_dir/artifacts` unless `ship.output_dir` is set. Shipping can be
  disabled with `enable_ship=false`; shipping writes only selected artifacts.
- Fresh runs select a strategy unless forced. The default Adapt handler builds
  a retrieval index only for Retrieval; for other strategies it returns
  `StatusCode::Unsupported` until `StageHandlers::adapt` is supplied (or the
  caller forces Retrieval).
- Default evaluation emits metrics and `eval_executed`; with no harness the run
  still succeeds (`NotRun`) unless `EvalPolicy::require_execution` is set.

## Integration notes (read-only sibling seams)

- **Run 3 adapters / fastweights / fewshot / distill / onepass / online
  (`src/train/adapters`, `src/train/fastweights`, `src/train/fewshot`,
  `src/train/distill`, `src/train/onepass`, `src/train/online`)**: provide
  `StageHandlers::adapt` (and optionally `evaluate`/`ship`) to translate the
  chosen `StrategyPlan` hyper-parameters into each module's configuration, run
  the trainer within `StageContext::allocation`/`BudgetAccount`, and return
  native payload bytes plus metrics. The orchestrator has no compile-time
  dependency on those headers and can be wired by an adapter translation unit.
- **Scrape pipeline (`src/scrape/pipeline`)**: replace `handlers.scrape` /
  `handlers.ingest` to feed real scraped documents/chunks into
  `StageOutputs::documents` / `chunks` (with `has_documents`/`has_chunks` set),
  and optionally corpus stats with `has_corpus`. Built-in defaults cover local
  plain-text corpora only.
- **qbin wire/index (`src/qbin/index`, `src/qbin/adapters/wire.hpp`)**:
  convert `StrategyPlan::hyper` and payloads into native qbin v3/adapters via
  `ShipHooks` or stage payload fields (`qbin_payload`, `adapter_payload`,
  `checkpoint_payload`, `retrieval_index_payload`). `RetrievalIndex` is
  intentionally self-contained so the default retrieval path works without
  those codecs; a bridge can map its documents/postings to/from qbin index
  types.
- **Run 2 TUI feed parsers (`cli/src/commands/train/log_parser.py`,
  `cli/src/studio/train/adapters.py`, `cli/src/commands/train/tui/store.py`)**:
  consume `events.jsonl` emitted by `write_events=true`. Events use the stable
  `train.*` types, sequence/timestamp fields, flat payload fields plus nested
  checkpoint/config payloads, and metric aliases (`loss`, `train_loss`,
  `val_loss`, `eval_loss`, `lr`, `learning_rate`, `grad_norm`,
  `tokens_per_sec`) matching existing feed conventions.

## Verification limitations

- Per Run 3 instructions, no compiler, build system, test suite, linter or git
  command was invoked. Compile correctness, linking, runtime behavior and edge
  cases were reviewed manually only.
- In particular, ABI/API compatibility with sibling modules and actual TUI
  parser behavior have not been empirically exercised; they are documented as
  seams and conventions for integration.
- Deterministic scoring/budget heuristics and the BM25/index formats are
  implemented and internally consistent by inspection, but have not been
  benchmarked or validated against quality/performance targets.
