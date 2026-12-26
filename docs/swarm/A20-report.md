# A20 Report — Integration Captain (Legacy Purge + Docs/Build Rewrite)

## What shipped

- Rewrote `README.md` for the self-based QWAN architecture: qbin v2, neural IR,
  declarative compiler, C++ runtime, self-based tokenizer/training, and rebuilt
  studio. Status is explicitly honest: swarm build-out, no end-to-end build or
  test claimed.
- Created root `ROADMAP.md` with design goals, wave plan, milestones, and
  explicit non-goals. Kept `docs/ROADMAP.md` as a pointer to the root roadmap.
- Added `docs/ARCHITECTURE.md` describing components, data flow, and design
  invariants (self-contained, C++17 + pthreads only, no external inference
  runtime/model dependency).
- Rewrote `docs/DEPENDENCY.md` and `docs/STRUCTURE.md` for the new tree, install
  layout (`include/qbin/`, `qwan-compile`, `qwan-run`, `libqwan.a`), and build
  targets.
- Rewrote root `Makefile` and `CMakeLists.txt`:
  - C++17 + pthreads only; removed all legacy runtime/dependency references.
  - Wildcard discovery over `src/qbin/**`, `src/tokenizer/**`,
    `src/compiler/{frontend,ir,backend}/**`,
    `src/runtime/{dense,ops,attention,loader}/**`, and `src/train/**`.
  - Builds `build/libqwan.a`, `build/qwan-compile`, `build/qwan-run`.
  - Targets: `all`, `lib`, `compiler`, `run`, `qbin`, `test`, `clean`,
    `install-sys`, `uninstall-sys`, `example`.
- Updated `qwan.pc.in` (description + `-pthread`), `cmake/qwanConfig.cmake.in`
  (`Threads::Threads` instead of legacy link deps), `VERSION` to `2.0.0`, and
  `.gitignore` (removed external-model file patterns, added studio ignores).
- Updated `docs/swarm/claims.md` and `docs/swarm/coordination.md` with wave
  status, handoff notes, and legacy-purge record.

## Removals

- Legacy v1 headers: `include/qwan/` (all files).
- Legacy v1 C++ sources: `src/qwan_runtime.cpp`, `src/qwan_neural.cpp`.
- Legacy compiler/bridge/verifier tools: `tools/qwan_compile.cpp`,
  `tools/qwan_compile_cli.cpp`, `tools/qwan_engine_bridge.cpp`,
  `tools/verify_witness.py`.
- Experimental app: `apps/qwan-llm/`.
- Old Python TUI studio: `cli/src/qwan_studio/`, `cli/tests/`, `cli/schemas/`,
  `cli/data/`, `cli/pyproject.toml`, `cli/SHARED_CONTEXT.md` (empty
  `cli/docs/` removed as well).
- Old examples/tests: `examples/embed.cpp`, `examples/consumer/`,
  `tests/gen_diversity.sh`, `tests/smoke.sh`.
- Obsolete v1 docs: `docs/QBIN_FORMAT.md` and the old external-gateway doc.
- Legacy external-gateway example config under `config/`.
- All external-AI model/runtime references and dependency patterns were removed
  from code, build files, docs, comments, and ignores; names are intentionally
  not reproduced here in line with the no-external-AI rule.
- Ignored/local untracked directories (`dataset/`, `models/`, `third_party/`,
  `compiled/`, `build/`, `cli/.qwan`, caches, local notes/journal, etc.) were
  left untouched.

## Verification

- Per swarm rules, no compiler, build system, test, check, linter, or git
  command was run. Verification was limited to file inspection and writes.
- A grep sweep was used after edits to check for remaining legacy/external-AI
  strings in tracked-ish paths; re-run during final integration (see open
  items).

## Open items / integrator notes

1. `docs/spec/` was not present during this pass; README/ROADMAP/ARCHITECTURE
   reference it as the design authority. Confirm it lands before final review.
2. New source modules (`include/qbin/`, `src/qbin/`, `src/tokenizer/`,
   `src/compiler/`, `src/runtime/`, `src/train/`, `studio/`) are still being
   produced by A02–A19. Build files are scaffolding until they land.
3. Entry-point names assumed by build globs:
   - `qwan-compile`: `src/compiler/main.cpp`, `src/compiler/*_main.cpp`, or
     nested `src/compiler/*/main.cpp`.
   - `qwan-run`: `src/runtime/main.cpp`, `src/runtime/*_main.cpp`,
     `src/runtime/*/main.cpp`, or `src/runtime/{cli,bridge}/*.cpp`.
   Adjust globs if agents choose other locations.
4. `qbin`/`compile_smoke` assume `qwan-compile --dataset <dir> --out <file>`;
   update if A10/A14 fix different CLI flags.
5. CMake warns if library sources are absent, but `add_library` still requires
   at least one source file; configure will succeed only once A02–A15 sources
   exist.
6. `examples/` and `tests/` are currently empty/absent; `make example` and
   `make test` no-op cleanly until integration adds real files.
7. Local ignored `third_party/`/`models/` directories may still exist on disk
   from the old setup; ensure they remain untracked and are not packaged.
8. Final integration pass should run a plain string sweep across the repo
   (excluding ignored local dirs) and confirm zero external-AI references after
   all agents finish.
