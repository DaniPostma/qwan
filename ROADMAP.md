# QWAN Roadmap

This roadmap tracks the evolution from the legacy v1 prototype to the
self-contained QWAN 2.x product: a local engine (`qbin` v2, compiler, runtime,
tokenizer, training, studio) plus the `qwan` command-line workbench.

Status notes are deliberately conservative: a milestone is only marked done
when its code, docs, and tests are actually present and verified. Swarm passes
do not compile, build, run, or test; verification is a separate release gate.

## Design goals

1. **Self-contained**: one repository owns tokenizer, compiler, runtime,
   training, studio, and CLI. No external model, hosted AI, or inference
   runtime is required.
2. **Single artifact**: a model is a `qbin` v2 file the C++ runtime can open
   directly, with no dataset directory or server process required for local
   execution.
3. **Inspectable**: the declarative model spec, neural IR, tensor/graph stores,
   qbin layout, and CLI diagnostics are explicit and documented.
4. **Portable core**: C++17 and pthreads only for the engine; the studio is
   static TypeScript/HTML; the CLI targets Python 3.11+ with Textual + Rich for
   the interactive TUI and Rich/plain output fallbacks.
5. **Honest status**: no claims of tested throughput, parity, or completeness
   until measurements and end-to-end tests exist.

## Program tracks

| Track | Scope | Status |
| --- | --- | --- |
| Run 1 — Engine | `qbin` v2 format, tokenizer, compiler, runtime, training, studio, `docs/spec/` engine specs | run 1 source/docs landed; end-to-end build/test verification pending |
| Run 2 — CLI product | `qwan` CLI (`cli/`), TUI design system/shell, commands, CLI studio, install/packaging, README/docs/examples/site, QA | claimed in waves; stack gate `docs/spec/cli-stack.md` pending |

Run 1 agents A01–A20 built the engine; Run 2 agents A01–A45 build the CLI
product. Path ownership is in `docs/swarm/claims.md`; live dependencies,
stack gate, and conflicts are in `docs/swarm/coordination.md`.

## Run 1 milestones (engine)

### M1 — Foundation and purge
- Remove legacy v1 C++ headers/runtime/compiler/bridge, old Python TUI studio,
  experimental app, stale docs, and all external-AI references.
- Rewrite root build files for the planned source tree.
- Publish authoritative specs for `qbin` v2, neural IR, model spec language,
  tokenizer, architecture, and migration.
- **Status**: done (specs, purge, and build/doc scaffold landed; no build run).

### M2 — Data and tokenizer
- Implement `qbin` v2 writer/reader and section indexes.
- Implement tensor and graph stores.
- Implement self-based tokenizer (vocabulary, encode, decode, trainer hooks).
- **Status**: Run 1 sources landed; verification pending.

### M3 — Compiler pipeline
- Parse the declarative model spec.
- Lower to neural IR and run deterministic passes.
- Emit `qbin` v2 through the backend.
- **Status**: Run 1 sources landed; verification pending.

### M4 — Runtime execution
- Implement dense, elementwise/ops, and attention kernels.
- Implement mmap loader and execution scheduler.
- Provide `qwan-run` bridge/CLI.
- **Status**: Run 1 sources landed; verification pending.

### M5 — Training and studio
- Implement local training loop writing data the compiler consumes.
- Build studio shell, graph/model view, train/inspect views, and compiler
  bridge in static TypeScript/HTML.
- **Status**: Run 1 sources landed; verification pending.

## Run 2 milestones (CLI product)

### M6 — CLI specification and stack gate
- Publish `docs/spec/cli-stack.md` first: Python/package layout, TUI stack,
  dependency policy, config/state paths, error/diagnostic contracts.
- Publish command specs (`docs/spec/cli-*.md`) for every `qwan` subcommand and
  studio view.
- **Status**: claimed by A01; stack gate pending.

### M7 — Design system and shell
- Design tokens, widgets, layout, motion, input, themes, and glyphs under
  `cli/src/design/`.
- Palette, toasts, splash, help, errors, and completion under `cli/src/shell/`.
- Platform abstraction under `cli/src/platform/`.
- **Status**: claimed by A02–A14, A37; blocked on M6 stack gate.

### M8 — Commands and CLI studio
- Commands: `init`, `compile`, `train` (non-TUI + TUI), `chat`, `inspect`
  (tensors/model), `doctor`, `install`, `update`, `serve`, `bench`, `config`,
  `models`, `pack`, `studio`, `uninstall`.
- Studio views: graph, explorer, train, settings.
- Entry package `qwan_cli` and dispatch wired by the integrator.
- **Status**: claimed by A15–A34; blocked on M6/M7.

### M9 — Packaging, installation, and docs
- Install/uninstall scripts, packaging assets, and release workflow.
- README, product docs, docs assets, examples, and project site.
- **Status**: claimed by A35–A43; blocked on stack/command contracts.

### M10 — Verification and release readiness
- Build the C++ core cleanly with C++17 + pthreads only.
- Run CLI lint/type/test jobs and packaging checks in CI.
- Add smoke and end-to-end tests covering compile -> load -> run -> train and
  key CLI flows.
- Record only measured, reproducible results in docs.
- **Status**: pending; swarm has not run builds or tests. CI YAML is authored
  but unexecuted.

## Explicit non-goals

- No hosted inference service, no external model weights, and no third-party
  AI or inference runtime.
- No promise of compatibility with legacy v1 `.qbin` files; `qbin` v2 is a new
  format.
- No performance or accuracy claims until benchmarks are actually run and
  documented.
- No cloud-only or account-gated workflows in the CLI.

## Release gates for 2.x

1. `docs/spec/` complete and consistent with implemented module paths.
2. Clean C++ core build and CLI test/type/lint run with recorded output.
3. End-to-end artifact round-trip (spec -> compile -> `qbin` -> run -> train).
4. No external AI/model dependency or checked-in binary/weight/dataset.
5. Repository docs, changelog, security/support/contribution plumbing green.
