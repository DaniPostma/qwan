# QWAN Swarm — Coordination Ledger

Owner: A20 (Integration Captain).

## Rules

1. A01 spec lands first; dependent agents implement against `docs/spec/`.
2. No agent edits another agent's claimed paths. Record cross-cutting requests
   or conflicts here.
3. No agent compiles, builds, runs, tests, checks, or lints (swarm R1–R3).
4. Commit prefix is `A<NN>: <imperative summary>`.
5. No external AI/model/inference dependencies are allowed in code, docs,
   comments, URLs, or build files; all model behavior must be self-based and
   in-repo.

## Dependency Order

1. A01 (spec) — published before dependent implementation.
2. A02 (format core) — consumed by A03, A05, A06, A10, A14.
3. A03 (io) — consumed by A04, A05, A06, A10, A14.
4. A05/A06 (tensor/graph stores) — consumed by A09, A10, A14.
5. A07 (tokenizer) — consumed by A08, A10, A15.
6. A08 -> A09 -> A10 (compiler pipeline) — consumed by A19.
7. A11/A12/A13 (runtime kernels) — consumed by A14, A15.
8. A14 (loader/executor) -> A15 (training).
9. A16 (studio shell) -> A17/A18/A19 views/bridge.
10. A20 integrates, purges legacy, updates docs, emits final report.

## Wave Log

- Wave 0: A20 bootstrap (claims, coordination, legacy audit).
- Wave 1: A01 + A20 baseline docs. **A20 legacy purge + README/ROADMAP/docs/build
  rewrite landed this pass.** A01 `docs/spec/` still pending at time of pass.
- Wave 2: A02, A03, A04, A05, A06, A07 — claimed, pending implementation.
- Wave 3: A08, A09, A10, A11, A12, A13 — claimed, pending implementation.
- Wave 4: A14, A15, A16, A17 — claimed, pending implementation.
- Wave 5: A18, A19, A20 final integration — pending.

## Notes

- **Legacy purge (A20, this pass):** removed the v1 headers (`include/qwan/`),
  v1 runtime/compiler/bridge sources, old Python TUI studio (`cli/src/qwan_studio`,
  `cli/tests`, `cli/schemas`, `cli/data`, `cli/pyproject.toml`,
  `cli/SHARED_CONTEXT.md`), experimental `apps/qwan-llm/`, old examples/tests,
  obsolete v1 docs and legacy external-gateway config, and all external-AI
  references/dependency patterns. Local ignored dirs
  (`dataset/`, `models/`, `third_party/`, `compiled/`, `build/`, caches, etc.)
  were left untouched on disk.
- **Build handoff:** root `Makefile` / `CMakeLists.txt` discover sources over
  the planned module paths; `qwan-compile` expects a compiler entry point
  (`src/compiler/main.cpp` or `src/compiler/*_main.cpp`, including nested
  `*/main.cpp`), and `qwan-run` expects `src/runtime/main.cpp`,
  `src/runtime/*_main.cpp`, `src/runtime/*/main.cpp`, or
  `src/runtime/{cli,bridge}/*.cpp`. If agents choose different entry names,
  ping A20 to adjust build globs.
- **Install/handoff:** public headers are expected under `include/qbin/`;
  build files install this directory to `$(PREFIX)/include/qbin/`. The
  `qbin` target assumes `qwan-compile --dataset <dir> --out <file>`; adjust
  with A10/A14 if the spec fixes different flags.
- **Docs authority:** new docs reference `docs/spec/` for format/IR/spec/tokenizer
  authority. A01 can land those without conflicting with A20 docs.
- No cross-agent blockers recorded yet beyond the pending specs/sources above.
