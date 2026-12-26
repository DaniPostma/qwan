# A09 Report — Run 3 Instant Training Specifications

Status: authored/normative. This report supersedes the Run 2 shell-palette A09
report that previously occupied this path. Per swarm rules, no
compile/build/run/test/check/lint or git command was run; verification was by
reading the authored files and cross-checking section references.

## Shipped files

| File | Scope |
|---|---|
| `docs/spec/training-thesis.md` | Normative foundation: base/adaptation/instant-training definitions, immutable base rules, reference laptop and seconds-budget math, infrastructure (I1-I12) versus research hypotheses (H1-H8), honest quality-claim decomposition, acceptance and non-goals. |
| `docs/spec/training-methods.md` | Seven method contracts (`ADAPTER_LORA`, `FAST_WEIGHT_TTT`, `ONEPASS_COMPILE`, `RETRIEVAL_LEARN`, `DISTILL_TINY`, `FEWSHOT_GRAD`, `SECOND_ORDER_HF`), common parameterization, selection procedure, composition matrix, evaluation metrics/gates, checkpoint/rollback semantics. |
| `docs/spec/training-adapters.md` | Byte-level `QTRAIN1` package format and payloads: `QADP` (kind 1), `QFWP` (kind 2), `QKND` (kind 3), `QJOB` (kind 4), provenance/evaluation/signature kinds 5-7; `BaseFingerprint`, registry/lifecycle/rollback, qbin v3 projection rules. |
| `docs/spec/training-onepass.md` | One-pass read-once cursor, dedup/chunking/provenance, seconds-budget planner and stage leases, QKND compilation, bounded curriculum/pseudo-examples/optional adapter, quality gates and degraded policy, `qwan train --instant` CLI/NDJSON/exit/cancel contract, acceptance checklist OP1-OP10. |
| `docs/spec/training-api.md` | Public `include/qwan/training/*.hpp` contracts for base/budget/workspace, codecs/registry/signatures/projection, one-pass compiler, graph hooks and all methods, composition/selection, instant trainer, online sessions, evaluation harness, Run 1/qbin bridges, progress hooks and NDJSON/TUI mapping. |
| `docs/swarm/A09-report.md` | This Run 3 completion report. |

## Key normative decisions

- "Instant training" means bounded seconds-scale adaptation or knowledge
  delta on an immutable base, never full pretraining. Default budget is 5 s
  (permitted 0.5-60 s), 2% parameter cap, 8 MiB fast-weight state cap.
- Reference laptop `LAPTOP_100USD_R0` constants (4 cores @1.8 GHz AVX2,
  8 GiB, 12 GFLOP/s, 12 GB/s, 200 MB/s read, 100 MB/s write, 2 Mtok/s
  tokenizer, 0.75 MB/s index build) are explicitly labelled planning
  estimates, not measured claims.
- Method identifiers are exactly: `ADAPTER_LORA`, `FAST_WEIGHT_TTT`,
  `ONEPASS_COMPILE`, `RETRIEVAL_LEARN`, `DISTILL_TINY`, `FEWSHOT_GRAD`,
  `SECOND_ORDER_HF`.
- qbin v3 compatibility: `docs/spec/qbin-v3.md` already owns training
  sections 120-127, adapters 136-138, fast weights 144-146 and reserves
  158-255/unlisted IDs. No new qbin section IDs are allocated (an earlier
  512-range idea is withdrawn). Canonical instant artifacts are standalone
  `QTRAIN1` files; qbin v3 embedding uses only strict projection onto the
  existing sections and fails rather than silently dropping unrepresentable
  fields.
- `BaseFingerprint` is SHA-256 over normalized semantic base sections with
  string IDs resolved, excluding metadata/integrity/training/adapters/hints.
- Fast-weight snapshots (`QFWP`) are session-only, never auto-activate, and
  require an explicit freeze conversion to `QADP` plus evaluation/commit.
- Signatures use payload kind 7 matching qbin-v3 algorithms; CRC32C/CRC32 are
  integrity checks only and never authenticity.
- Instant outcomes/exit codes: 0 `ok`/`degraded_ok`, 2 usage, 3 config,
  4 validation/base mismatch, 5 conflict, 6 IO, 7 quality gate/insufficient
  evidence, 8 budget, 130 cancel (SIGTERM 143). `degraded_ok` is allowed only
  for a validated retrieval-only artifact with passing guards when the
  adapter stage is skipped/failed and policy opts in. Non-instant `qwan train`
  retains the Run 2 mapping.
- Progress hooks must be non-blocking; `JsonlProgressSink` uses a bounded
  queue/dedicated writer, and the Python `QueueFeed`/`TrainEvent` mapping
  preserves existing TUI kinds while `--json`/`--ndjson` carries the exact
  instant schemas and one terminal envelope.

## Integration notes

- Run 1 primitives (`SplitMix64`, `Optimizer`, `LRScheduler`,
  `GradAccumulator`, `CheckpointBridge` v2 sections 256-259) remain
  source-compatible and are reached only through `bridges.hpp`; legacy v2
  checkpoints require explicit offline import and never become active instant
  artifacts automatically.
- Existing internal Run 3 modules under `src/train/` may back the public API
  but are implementation details; they must be adjusted to the normative
  public contracts rather than exposing their private types.
- CLI/Studio layers own parsing, rendering, signals and NDJSON/TUI bridging;
  they do not reimplement selection, budget, artifact or gate semantics.

## Open items / hypotheses

All H1-H8 remain unverified. No benchmark, quality improvement, speedup or
byte-identical timing claim is established by these documents. Implementers
must add measured evidence with equal-FLOP/held-out protocols before making
product claims. No build, test or runtime verification was performed for this
Run 3 A09 deliverable.
