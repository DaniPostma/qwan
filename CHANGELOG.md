# Changelog

All notable changes to QWAN are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Status notes are honest: this repository has not been built or tested
end-to-end by the swarm; entries describe source and documentation changes.

## [Unreleased]

### Added — Run 2 (CLI product build-out)

- Run 2 path claims and coordination ledger for agents A01–A45.
- Repository plumbing: `CHANGELOG.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`
  (Contributor Covenant 2.1), `SECURITY.md`, `SUPPORT.md`, `ROADMAP.md`,
  `.editorconfig`, issue/PR templates, label taxonomy, and CI/release workflow
  definitions.
- Run 2 delivery tracks (claimed, landing in waves):
  - `docs/spec/cli-*.md` CLI stack, command, and design specifications.
  - `cli/src/design/` tokens, widgets, layout, motion, input, themes, glyphs.
  - `cli/src/shell/` palette, toasts, splash, help, errors, completion.
  - `cli/src/commands/` init, compile, train (non-TUI and TUI), chat, inspect
    tensors/model, doctor, install, update, serve, bench, config, models, pack,
    studio, uninstall.
  - `cli/src/studio/` graph, explorer, train, settings views.
  - `cli/src/platform/` platform abstraction and `scripts/install/`,
    `scripts/uninstall/`, `packaging/`.
  - `README.md` update, `examples/`, `docs/` product docs, `docs/assets/`,
    `site/`, and `docs/swarm/qa.md`.

### Changed — Run 2

- Root `ROADMAP.md` extended with the Run 2 CLI product milestones and
  release-readiness gates.
- CI and release workflows authored for lint, type-check, test, core build,
  and packaging jobs (written as YAML, not run by the swarm).

## [2.0.0] - 2026-12-26

### Added — Run 1 (self-based engine rebuild)

- Rebuilt QWAN around a self-contained, self-based architecture with no
  external AI/model/inference runtime dependency.
- `qbin` v2 container specification and implementation layers:
  - Format core, CRC32C/CRC32 checksums, varints, mmap helpers, and section
    directory validation.
  - Writer/reader, inverted index layer, tensor store, and graph store.
- Self-based tokenizer (BPE/unigram tables, trainer, encode/decode contracts).
- Declarative model-spec language, neural IR, compiler frontend/passes/backend
  emitting `qbin` v2.
- C++17 runtime kernels (dense, ops, attention), mmap loader, and scheduler.
- Local training loop and checkpoint handoff.
- Rebuilt static TypeScript/HTML studio with design system, shell, graph,
  train/inspect views, and compiler bridge.
- Authoritative specs under `docs/spec/`: `qbin-v2.md`, `neural-ir.md`,
  `model-spec-language.md`, `tokenizer.md`, `architecture.md`, and
  `migration-v1-to-v2.md`.
- Root build scaffold (`Makefile`, `CMakeLists.txt`, `qwan.pc.in`, CMake
  package config), `README.md`, `ROADMAP.md`, architecture/dependency/structure
  docs, and Run 1 swarm reports.

### Removed — Run 1

- Legacy v1 headers, runtime, compiler/bridge tools, experimental app, old
  Python TUI studio, stale docs/examples, and all references to external
  AI/model dependencies.

### Notes

- Swarm agents did not compile, build, run, or test; end-to-end verification
  remains a release gate.
