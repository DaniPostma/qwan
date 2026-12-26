# QWAN Roadmap

This roadmap tracks the rebuild from the legacy v1 retrieval prototype to the
self-based QWAN architecture. Status notes are deliberately conservative: a
milestone is only marked done when its code, docs, and tests are actually
present.

## Design goals

1. **Self-contained**: one repository owns tokenizer, compiler, runtime,
   training, and studio. No external model or inference runtime is required.
2. **Single artifact**: a model is a qbin v2 file that the C++ runtime can open
   directly, with no dataset directory or server process.
3. **Inspectable**: the declarative model spec, neural IR, tensor/graph stores,
   and qbin layout are explicit and documented.
4. **Portable core**: C++17 and pthreads only; the studio is static
   TypeScript/HTML with no checked-in build dependency.
5. **Honest status**: no claims of tested throughput, parity, or completeness
   until measurements and end-to-end tests exist.

## Wave plan

| Wave | Scope | Status |
| --- | --- | --- |
| Wave 0 | Bootstrap claims, coordination ledger, legacy audit | done by A20 |
| Wave 1 | Architecture specs (`docs/spec/`) and baseline docs/build scaffold | specs pending; legacy purge + docs/build rewrite done by A20 |
| Wave 2 | qbin v2 format core, IO, index, tensor store, graph store, tokenizer | claimed, implementation pending |
| Wave 3 | Compiler frontend, neural IR/passes, backend, runtime kernels | claimed, implementation pending |
| Wave 4 | Runtime loader/scheduler, training loop, studio shell/views | claimed, implementation pending |
| Wave 5 | Studio compiler bridge, final integration, end-to-end verification | claimed, pending |

Agents and path ownership are listed in `docs/swarm/claims.md`; live
dependencies and handoff notes are in `docs/swarm/coordination.md`.

## Milestones

### M1 — Foundation and purge
- Remove legacy v1 C++ headers/runtime/compiler/bridge, old Python TUI studio,
  experimental app, stale docs, and all external-AI references.
- Rewrite root build files for the planned source tree.
- Publish authoritative specs for qbin v2, neural IR, model spec language, and
  tokenizer.
- **Status**: purge and build/doc scaffold done; specs still to land.

### M2 — Data and tokenizer
- Implement qbin v2 writer/reader and section indexes.
- Implement tensor and graph stores.
- Implement self-based tokenizer (vocabulary, encode, decode).
- **Status**: pending source agents.

### M3 — Compiler pipeline
- Parse the declarative model spec.
- Lower to neural IR and run deterministic passes.
- Emit qbin v2 through the backend.
- **Status**: pending source agents.

### M4 — Runtime execution
- Implement dense, elementwise/ops, and attention kernels.
- Implement mmap loader and execution scheduler.
- Provide `qwan-run` bridge/CLI.
- **Status**: pending source agents.

### M5 — Training and studio
- Implement local training loop writing data the compiler consumes.
- Rebuild studio shell, graph/model view, train/inspect views, and compiler
  bridge in TypeScript/HTML.
- **Status**: pending source agents.

### M6 — Integration verification
- Compile all targets cleanly with standard C++17 + pthreads only.
- Add smoke and end-to-end tests covering compile -> load -> run -> train.
- Record only measured, reproducible results in docs.
- **Status**: pending; no end-to-end build or tests have been run yet.

## Explicit non-goals

- No hosted inference service, no external model weights, and no third-party
  inference runtime.
- No promise of compatibility with legacy v1 `.qbin` files; qbin v2 is a new
  format.
- No performance or accuracy claims until benchmarks are actually run and
  documented.
