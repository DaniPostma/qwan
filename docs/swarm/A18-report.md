# A18 Report — Run 3 CoT / Scratchpad + Modes Engine (C++17)

Owner: A18 (Run 3). Paths written:
`src/reasoning/cot/` and `docs/swarm/A18-report.md`.
No build, compile, run, test, lint, check, or git command was executed; all
verification was manual inspection against C++17, the existing headers in
this directory, and `schema/qwan.schema.json`.

## Shipped files

| File | Purpose |
|------|---------|
| `types.hpp` / `types.cpp` | Shared enums (`Mode`, `ThoughtKind`, `ReasoningStyle`, `PromptMode`, `Verbosity`, `TraceFormat`, `TraceLevel`, `OutputFilter`, `StopReason`), parse/name helpers, `ThoughtStep` / `StructuredThought` values and JSON step codec, deterministic FNV-1a / 128-bit digests, text normalization/clipping helpers, default byte-based token estimator. |
| `seed.hpp` / `seed.cpp` | SplitMix64 `DeterministicRng`, `derive_seed`, `derive_request_seed`, deterministic temperature/top-p sampling (ties to lowest index). |
| `config.hpp` / `config.cpp` | `CotConfig` mirroring schema defaults for `cot_modes.*` and `reasoning_latent.*`; typed `KnobValue` / dotted-path `KnobMap`; `config_to_knobs`, transactional `apply_knob(s)`, `parse_knob_lines`, `knobs_to_text`, `effective_token_budget` (honors context-token ratio cap). |
| `budget.hpp` / `budget.cpp` | `BudgetLimits::from_config`, `BudgetTracker` with step/token/char/depth/time limits, min-step enforcement, convergence patience early stop, repetition-ratio early stop, rollback, injectable clock. |
| `scratchpad.hpp` / `scratchpad.cpp` | Bounded `Scratchpad` with stable ids, parent/branch/depth, revisions, snapshots, branch fork/create, token/char/entry/depth caps, importance-aware trimming that protects Final/Synthesize/root Plan, repetition ratio and stats. |
| `formatter.hpp` / `formatter.cpp` | `MonologueFormatter`: structured thought rendering as freeform/numbered/bullets/XML/JSON/table; public vs internal monologue views; private/secret/PII redaction; hidden-instruction line stripping; output sanitization filters; max-char truncation. |
| `compression.hpp` / `compression.cpp` | Deterministic `TraceCompressor`: dedup, importance/confidence/recency selection, excerpts, protected final/synthesis/root-plan retention, extractive summary, stable trace digest, JSON/text output. |
| `mode.hpp` / `mode.cpp` | `ModePolicy` defaults for `fast` / `think` / `agentic` / `creative`; `ModePolicyTable`; `ModeController` with switch history/cycle; base+policy+override resolution; `mode_policy_to_knobs`, `mode_to_knobs`, `resolve_mode_config`. |
| `trace.hpp` / `trace.cpp` | `TraceRecord` / `TraceEvent` with stable `finalize_id`, JSON/text views, estimated byte size, deterministic checksummed binary trace codec (`QCOT`). |
| `trace_cache.hpp` / `trace_cache.cpp` | A21 integration surface: deterministic `TraceCacheKey` + `make_trace_cache_key`, abstract `TraceCache`, bounded LRU `MemoryTraceCache` (entry/byte/TTL limits, stats), `CallbackTraceCache`, `QCAC` key+trace binary bundle codec. |
| `latent.hpp` / `latent.cpp` | A17 hooks: `DistillationOptions::from_config`, `DistillationSample`, `LatentDistillationSink`, callback/encoder hooks, `TraceLatentDistiller` with deterministic feature-hash encoder, weighted trace combination, ponder cost weights, JSON sample output. |
| `engine.hpp` / `engine.cpp` | Orchestration: `GenerationRequest`, `StepContext`, `StepProposal`, `StepProvider`, deterministic scaffold provider, `CotResult`, `CotEngine` (run provider branches under budget, process pre-generated thoughts, mode resolution/switching, cache lookup/store, trace emission, compression, distillation, early stop/recovery). |
| `cot.hpp` | Umbrella include for the complete public API. |

All code is C++17 standard library only and under namespace
`qwan::reasoning::cot`. Headers use local quoted includes and depend only on
each other; there is no dependency on runtime tensors, tokenizer classes or
third-party libraries.

## Public API sketch

```cpp
#include "reasoning/cot/cot.hpp"
using namespace qwan::reasoning::cot;

CotEngine engine;
engine.set_mode(Mode::Think, "default");
engine.set_token_counter([](const std::string& s) { return my_tokenize(s); });
engine.set_trace_cache(std::make_shared<MemoryTraceCache>());
engine.distiller()->add_callback([](const DistillationSample& sample) {
    // fold sample.trace_latent / sample.step_targets into A17 training state
    return true;
});

GenerationRequest req;
req.prompt = "Explain why the sky is blue.";
req.model_id = "qwan-tiny";
req.overrides["cot_modes.control.early_stop"] = KnobValue::from_bool(true);

CotResult res = engine.run(req);            // provider-driven path
CotResult res2 = engine.process_thought(req, prebuilt_thought, "42"); // executor path
```

Real runtimes inject a `StepProvider` via `set_step_provider`; the default
provider is a deterministic scaffold (plan → analyze → verify/critique → final)
used for dry runs and tests. The engine without a tokenizer uses
`default_token_counter` (UTF-8 bytes / 4, at least one token for non-empty
text).

## Mode and settings-knob mapping

Mode policies resolve into the same `CotConfig` and dotted schema paths used
by settings/CLI, so a mode switch and a manual override share one
representation (`config_to_knobs` / `apply_knobs`).

| Mode | Prompt/style | Steps / depth | Branches | Reasoning tokens / chars / time | Latent | Traces/show work | Verification | Safety filter | Cache / distill |
|------|--------------|---------------|----------|----------------------------------|--------|------------------|----------------|---------------|-----------------|
| `fast` | direct, style `off`, minimal | 1 / 1 | 1 | 256 / 2048 / 5s | off | summary, no work | numeric only | basic | cache on, distill off |
| `think` | step-by-step, style `hybrid`, medium | 12 / 4 | 1 | 2048 / 16384 / 30s | 8 steps | steps, answer-only | citations off, checks on | basic | cache on, distill on |
| `agentic` | reflexion, style `explicit`, high | 24 / 8 | 1 | 4096 / 32768 / 120s | 16 steps | steps, show work | citations required, all checks | basic | cache on, distill on |
| `creative` | socratic, style `self_consistency`, high | 16 / 6 | 3 | 4096 / 32768 / 60s | 8 steps | steps, show work | checks except numeric/unit | none | cache on, distill on |

Canonical knob paths include:

- `cot_modes.prompting.default_mode`, `.max_steps`, `.time_limit_ms`
- `cot_modes.formats.format`, `.show_work`, `.show_answer_only`, `.max_chars`
- `cot_modes.control.branch_count`, `.self_critique`, `.critique_rounds`,
  `.early_stop`, `.confidence_threshold`, `.convergence_confidence`,
  `.convergence_epsilon`, `.convergence_patience`, `.max_depth`
- `cot_modes.verification.*` and `cot_modes.safety.*`
- `reasoning_latent.budget.enabled`, `.max_reasoning_tokens`,
  `.max_latent_steps`, `.token_budget_ratio`, `.time_budget_ms`, `.early_stop`,
  `.context_tokens`
- `reasoning_latent.mode.style`, `.verbosity`, `.temp_reasoning`,
  `.top_p_reasoning`, `.min_steps`, `.max_depth`
- `reasoning_latent.traces.*`, `reasoning_latent.latent.*`,
  `reasoning_latent.verification.*`
- `cot_modes.internal.mode`, `.min_steps`, `.max_steps`, `.seed`,
  `.cache_enabled`, `.distill_enabled`

`ModeController::resolve` and `resolve_mode_config` apply base config + mode
policy + request knob overrides transactionally (unknown or invalid knob paths
leave the config untouched and return an error). Request-level
`GenerationRequest::mode_override` is ephemeral; `set_mode` changes the
controller's persistent current mode and records a deterministic switch event.

## Budget limits, early stop and recovery

`BudgetTracker` is seeded from `BudgetLimits::from_config`:

- step cap: min of `cot_modes.internal.max_steps` and
  `cot_modes.prompting.max_steps`; optional min-step enforcement
  (`enforce_min_steps`) gates convergence early stop.
- token cap: `effective_token_budget` = `max_reasoning_tokens`, additionally
  capped by `floor(context_tokens * token_budget_ratio)` when
  `context_tokens > 0`.
- char cap: `cot_modes.formats.max_chars`; depth cap: `max_depth`; time cap:
  min of prompting `time_limit_ms` and budget `time_budget_ms`.
- early stop: convergence when confidence >= `convergence_confidence` and
  delta <= `convergence_epsilon` for `convergence_patience` stable steps after
  `min_steps`; repetition stop when scratchpad 3-gram repeated ratio exceeds
  `safety.max_repetition_ratio`; both can be disabled through config/knobs.
- stop reasons cover `Completed`, `MaxSteps`, `MaxTokens`, `MaxChars`,
  `MaxDepth`, `TimeLimit`, `Converged`, `RepeatedOutput`, `ProviderStopped`,
  `CacheHit`, `Error`, etc.

When a budget stop or provider stop occurs before an explicit final, the
engine recovers an answer from the last active step of the selected branch
(or the configured direct fallback) and appends a synthetic Final step so the
trace and formatter still have a complete structured answer. The scratchpad
independently bounds retained entries/chars/tokens and trims low-importance
steps while keeping final/synthesis/root-plan context.

## A17 distillation and A21 cache integration

- **A17 hooks:** `CotEngine::distiller()` exposes `TraceLatentDistiller`.
  A17 can register `LatentDistillationSink` objects or callbacks, replace the
  deterministic feature-hash encoder with a model-backed encoder, and receive
  `DistillationSample` values containing per-step `LatentTarget`s (hash
  encoding, confidence/kind weights, ponder cost), a weighted `trace_latent`,
  `recurrent_state_dtype`, `ponder_loss_weight`, and trace metadata. Samples
  are emitted when `distill_enabled` and request `distill` are true; cache hits
  are skipped unless `distill_on_cache_hit` is enabled. `DistillationOptions`
  is re-derived from the resolved request config (latent dim, max latent steps,
  ponder weight, seed) when `configure_distiller` is on.
- **A21 cache:** `TraceCache` is an abstract lookup/store/erase interface.
  `make_trace_cache_key` hashes model id, mode, style, effective seed,
  step/depth/branch/temperature/budget/format/safety knobs and normalized
  prompt. `MemoryTraceCache` is a deterministic bounded LRU with optional TTL;
  `CallbackTraceCache` adapts external stores; `serialize_cache_entry` /
  `deserialize_cache_entry` produce a `QCAC` key+trace payload for qbin-v3
  ReasoningCache sections. `CotEngine` consults cache before running the
  provider, returns cached traces with `StopReason::CacheHit` and
  `cache_hit=true`, and stores final traces when cache is enabled.
- **Trace emission:** traces are always available on `CotResult::trace`
  (binary/JSON/text serializable) and capped by `max_trace_bytes`; trace prompt
  redaction follows `traces.redact_traces` plus safety settings. `emit_traces`
  and `save_trace_dir` are carried in config/trace metadata but this module
  performs no filesystem I/O (the integrator/runtime owns persistence).

## Determinism

- Request seed = `derive_request_seed(config.seed, prompt, mode, request.seed)`.
- Branch seed = `derive_seed(seed, branch+1)`; step seeds derive from branch
  seed and step index unless supplied by the provider.
- Branch selection uses final-answer availability, confidence, answer support
  count and lowest branch index as deterministic tie-breaks.
- Cache keys, compression digest, trace id, binary serialization and feature
  hashing use fixed FNV-1a/SplitMix64 arithmetic with no ABI/randomized-hash
  dependence; identical request/config inputs replay identically.

## Compute and bandwidth tradeoffs

- **Fast mode** minimizes compute and visible bandwidth (one direct step,
  256 reasoning tokens, 2 KiB output cap, no latent distillation), at the cost
  of no explicit verification or self-consistency.
- **Think mode** trades moderate compute for visible/structured reasoning
  (up to 12 steps, 2 KiB reasoning tokens) and hybrid latent distillation;
  scratchpad char/token caps and convergence/repetition early stops bound
  worst-case memory and decode work.
- **Agentic mode** raises step/depth/token/time budgets and requires
  citations/verification; higher compute and trace size are accepted for tool
  use and repair loops.
- **Creative mode** uses 3 self-consistency branches, multiplying provider
  compute roughly 3× (bounded by shared global budget and per-branch max
  steps), while answer-support selection improves diversity/agreement.
- **Scratchpad trimming and trace compression** trade a small amount of
  reasoning detail for bounded memory/storage: raw steps stay in the engine,
  while retained output and cached traces use importance-ranked excerpts and
  summaries. `max_chars`/`max_trace_bytes` cap host-to-client bandwidth.
- **Trace cache** trades cache memory/storage for avoiding repeated provider
  compute and token bandwidth on identical deterministic requests; cache
  lookup is keyed by all output-affecting knobs. Binary trace/cache bundles
  reduce persistence overhead versus JSON.
- **Latent distillation** adds encoder compute for A17 sample generation but
  produces compact latent targets (`latent_dim`, capped `max_latent_steps`)
  instead of requiring full visible monologue replay in training.
- No benchmarks were run under the swarm rules; the above are structural
  tradeoffs from configured caps, not measured timings/byte counts.

## Integration notes / known limits

- The repository root `CMakeLists.txt` currently globs only existing source
  directories and does **not** include `src/reasoning/`. The integrator must
  add `src/reasoning/cot/*.cpp` (e.g. a library/target or glob) and expose
  `src/` (or `src/reasoning/cot/`) as an include directory. That file was not
  edited because it is outside A18 ownership.
- No filesystem persistence, tokenizer loading, runtime model invocation or
  third-party AI calls are included; runtime integration supplies
  `StepProvider`, optional `TokenCounter`, optional `ClockFn`, and optional
  A21 cache/A17 sinks.
- No build/compile/run/test/lint verification was possible under the hard
  rules; review focused on header/API consistency and C++17 stdlib usage.
- Only `src/reasoning/cot/**` and this report were written or modified.
