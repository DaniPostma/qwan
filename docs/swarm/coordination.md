# QWAN Swarm — Coordination Ledger

Owner: A44 (Run 2 Integration Captain). Run 1 was coordinated by A20; its
record is preserved below.

## Rules

1. A01 spec lands first; Run 2 dependent agents implement against
   `docs/spec/cli-*.md`.
2. No agent edits another agent's claimed paths. Record cross-cutting requests
   or conflicts here.
3. No agent compiles, builds, runs, tests, checks, or lints (swarm rule).
4. Commit prefix is `A<NN>: <imperative summary>`.
5. No external AI/model/inference dependencies or hosted APIs are allowed in
   code, docs, comments, URLs, or build files; all model behavior must be
   self-based and in-repo. Negative statements ("no external AI") are fine.
6. No agent touches Run 1 core paths (`include/qbin/`, `src/`, `studio/`,
   root C++ build files) in Run 2 without an explicit coordination note.

## Stack Gate (Run 2)

- **Gate:** A01 must publish `docs/spec/cli-stack.md` before Run 2
  implementation work begins in design/shell/commands/studio/platform.
- `cli-stack.md` is authoritative for: Python version floor, dependency
  pinning and allowed third-party packages, TUI framework/API expectations,
  module/import layout, error/diagnostic formats, config paths, and command
  result contracts.
- **Provisional defaults used in this ledger until the gate clears:**
  - Python 3.11+; source root `cli/src/`; entry package `qwan_cli` with
    `qwan = qwan_cli.main:main`.
  - TUI stack: Textual (interactive) + Rich (console/fallback), stdlib for
    CLI parsing where practical.
  - No external AI/model/inference dependencies or network-hosted model calls.
- If any agent needs a deviation from `cli-stack.md`, add it to the Conflict
  Queue below; A44 resolves or escalates.
- **Gate status:** PENDING — `docs/spec/cli-stack.md` not present at time of
  Run 2 kickoff.

## Shared Conventions (Run 2)

- **Python package/module path:** source root `cli/src/`; `qwan_cli` entry
  package at `cli/src/qwan_cli/` (`__init__.py`, `main.py`) is reserved to
  A44/integrator until claimed. Feature packages use their claimed paths under
  `cli/src/` (`design/`, `shell/`, `commands/`, `studio/`, `platform/`) and
  are imported from the `cli/src` root. `pyproject.toml` is owned by A44 (see
  Conflict Queue).
- **TUI stack:** Textual + Rich. Design tokens/themes/widgets must not hardcode
  colors or glyphs; shell components consume `design` tokens. Non-TUI and CI
  paths must degrade to plain Rich/plain text.
- **No external AI:** no model downloads, hosted inference, telemetry, or
  network-backed AI features. The CLI drives local `qwan`/qbin artifacts and
  the local runtime only.
- **No builds/tests:** swarm agents must not compile, build, run, test, check,
  or lint. CI workflows are authored as YAML only and are not executed by the
  swarm. Agents verify by reading their own files.
- **Agent reports:** each agent writes `docs/swarm/A<NN>-report.md` describing
  shipped files, contracts exposed, and open items.
- **Path ownership:** see `docs/swarm/claims.md`. A17 owns
  `cli/src/commands/train/` excluding `tui/`; A18 owns `tui/` exclusively.
- **Local artifacts:** `cli/.qwan/`, `cli/.pytest_cache/`, and
  `cli/session.qstate.weights` are ignored local state; do not commit or
  delete them as part of Run 2 work.

## Run 2 Wave Plan

| Wave | Agents | Scope |
|------|--------|-------|
| Wave 0 | A01, A44 | Publish `docs/spec/cli-*.md` (stack gate first), claims, coordination, root plumbing, CI/release YAML |
| Wave 1 | A02–A08, A37 | Design tokens, widgets, layout, motion, input, themes, glyphs; platform layer |
| Wave 2 | A09–A14 | Shell palette, toasts, splash, help, errors, completion |
| Wave 3 | A15–A22 | Commands: init, compile, train (+TUI), chat, inspect tensors/model, doctor |
| Wave 4 | A23–A30 | Commands: install, update, serve, bench, config, models, pack, studio |
| Wave 5 | A31–A43 | Studio graph/explorer/train/settings; install/uninstall scripts; packaging; README; examples; docs/assets; product docs; site |
| Wave 6 | A44, A45 | Integration review, QA docs, conflict resolution, final report |

### Dependency Order

1. A01 (`cli-stack.md` + command specs) — gates all implementation waves.
2. A02 tokens -> A03 widgets, A04 layout, A05 motion, A06 input, A07 themes,
   A08 glyphs.
3. A02–A08 -> A09–A14 shell components.
4. A09–A14 + A37 -> A15–A30 command modules and A31–A34 studio views.
5. A30 + A31–A34 -> A36 packaging and A35/A38 install/uninstall scripts.
6. A15–A34 + A37 -> A39–A43 docs/examples/site and A45 QA.
7. A44 integrates, resolves conflicts, emits final report; A45 records QA
   checklist and known gaps.

## Run 1 Wave Log (historical, A20)

- Wave 0: A20 bootstrap (claims, coordination, legacy audit).
- Wave 1: A01 specs + A20 baseline docs. Legacy purge + README/ROADMAP/docs/
  build rewrite landed; `docs/spec/` specs landed by A01.
- Wave 2: A02–A07 qbin format/io/index/tensors/graph/tokenizer.
- Wave 3: A08–A13 compiler frontend/IR/backend and runtime kernels.
- Wave 4: A14–A17 runtime loader, training, studio shell/views.
- Wave 5: A18–A20 studio views/bridge, bridge, final integration.
- Run 1 reports remain in `docs/swarm/A01-report.md` … `A20-report.md` (where
  present); Run 2 agents write their own reports in the same directory.
- Run 1 legacy-purge notes: v1 headers/sources, old Python TUI studio,
  experimental app, old docs/examples, and external-AI references were removed;
  local ignored dirs remain on disk and untracked.
- Run 1 build handoff: root `Makefile`/`CMakeLists.txt` discover `src/qbin/**`,
  `src/tokenizer/**`, `src/compiler/**`, `src/runtime/**`, `src/train/**`, and
  `include/qbin/**`. No Run 2 agent should alter those build files.

## Conflict Queue

| ID | Item | Owner / Proposed resolution | Status |
|----|------|-----------------------------|--------|
| C1 | `docs/spec/cli-stack.md` not yet published; blocks stack-dependent imports/deps | A01 publishes first; A44 updates ledger on landing | open — gate |
| C2 | `pyproject.toml` (root vs `cli/pyproject.toml`) and console entry point `qwan` | A44 reserves `pyproject.toml`; entry `qwan = qwan_cli.main:main`; depends on C1 | open — reserved A44 |
| C3 | `cli/src/qwan_cli/__init__.py` and `main.py` not in any Run 2 agent claim | Integrator owns and wires command dispatch; A44 will not create until C1/C2 settle | open — integrator |
| C4 | `cli/src/commands/train/` parent vs `tui/` child overlap (A17/A18) | A18 exclusive on `tui/`; A17 must not edit `tui/` | resolved by claims note |
| C5 | `README.md` Run 2 CLI documentation | A39 owns; A44 must not edit README, only point A39 here | resolved — note only |
| C6 | `ROADMAP.md` root updated by A44; `docs/ROADMAP.md` pointer left intact | A44 owns root; A42 must not duplicate/modify root | resolved |
| C7 | `docs/` product docs (A42) vs `docs/spec/` (A01) and `docs/swarm/` (A44/A45) | A42 excludes `docs/spec/`, `docs/swarm/`; assets under A41 `docs/assets/` | resolved by claims |
| C8 | CI/release workflows authored but not executed by swarm | A44 owns `.github/`; humans/CI validate after integration | open — validation deferred |
| C9 | Dependencies/versions for Textual/Rich and packaging metadata must match A01 stack spec | A44/A36 reconcile after C1; no hardcoded versions in agent code | open — blocked on C1 |
| C10 | `docs/swarm/labels.md` taxonomy vs `.github/labels.yml` and GitHub label sync | A44 owns both; keep descriptions/colors in sync | resolved — A44 |

## Notes

- **Run 2 boundary:** Run 2 adds the Python CLI product (`cli/`), install and
  packaging assets, docs/site/examples, and root repository plumbing. The Run 1
  C++ core and `studio/` tree are frozen unless integration explicitly reopens
  them.
- **README handoff:** A39 should document the `qwan` CLI commands, TUI stack,
  install paths, and honest status. A44 did not edit `README.md`.
- **Packaging handoff:** A36 should consume `docs/spec/cli-stack.md` and the
  A44-reserved `pyproject.toml` contract; entry point remains
  `qwan = qwan_cli.main:main`.
- **Docs handoff:** A42 owns product docs excluding `docs/spec/` and
  `docs/swarm/`; A41 owns `docs/assets/`; A43 owns `site/`.
- **No cross-agent blockers recorded yet beyond the stack gate (C1) and its
  dependents.**
