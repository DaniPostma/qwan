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
- **Gate status:** CLEARED — `docs/spec/cli-stack.md` is present and all
  implementation waves landed against it; A44 reconciled the actual layout
  deviations below.

## Shared Conventions (Run 2)

- **Python package/module path:** source root `cli/src/`. The landed entry
  package is `cli/src/qwan_cli/` (`__init__.py`, `version.py`, `__main__.py`,
  `main.py`), owned by A44 as the composition shim and console entry
  (`qwan = qwan_cli.main:main`, `qwan-tui = qwan_cli.main:tui_main`). Feature
  packages are top-level packages under `cli/src/`: `design/`, `shell/`,
  `commands/`, `studio/`, `platform/`, and the additionally landed `project/`.
  Packaging metadata is `cli/pyproject.toml` (owned by A44), with
  `cli/README.md`; there is no root `pyproject.toml`. See the integration
  reconciliation section below for the deviation from A01's placeholder
  `qwan_cli/` subtree.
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
| C1 | `docs/spec/cli-stack.md` not yet published; blocks stack-dependent imports/deps | A01 publishes first; A44 updates ledger on landing | resolved — `cli-stack.md` landed; gate cleared |
| C2 | `pyproject.toml` (root vs `cli/pyproject.toml`) and console entry point `qwan` | A44 owns `cli/pyproject.toml`; no root `pyproject.toml`; scripts `qwan = qwan_cli.main:main` and `qwan-tui = qwan_cli.main:tui_main` | resolved — A44 landed `cli/pyproject.toml` and `cli/README.md` |
| C3 | `cli/src/qwan_cli/__init__.py` and `main.py` not in any Run 2 agent claim | Integrator owns and wires command dispatch; A44 creates composition shim | resolved — A44 landed `qwan_cli/{__init__,version,__main__,main}.py` |
| C4 | `cli/src/commands/train/` parent vs `tui/` child overlap (A17/A18) | A18 exclusive on `tui/`; A17 must not edit `tui/` | resolved by claims note |
| C5 | `README.md` Run 2 CLI documentation | A39 owns; A44 must not edit README, only point A39 here | resolved — note only |
| C6 | `ROADMAP.md` root updated by A44; `docs/ROADMAP.md` pointer left intact | A44 owns root; A42 must not duplicate/modify root | resolved |
| C7 | `docs/` product docs (A42) vs `docs/spec/` (A01) and `docs/swarm/` (A44/A45) | A42 excludes `docs/spec/`, `docs/swarm/`; assets under A41 `docs/assets/` | resolved by claims |
| C8 | CI/release workflows authored but not executed by swarm | A44 owns `.github/`; humans/CI validate after integration | open — validation deferred |
| C9 | Dependencies/versions for Textual/Rich and packaging metadata must match A01 stack spec | A44/A36 reconcile after C1; no hardcoded versions in agent code | resolved — `requires-python >=3.10`, `textual>=1.0,<4.0`, `rich>=13.7,<15.0`; `tomli` intentionally omitted (deviation recorded below) |
| C10 | `docs/swarm/labels.md` taxonomy vs `.github/labels.yml` and GitHub label sync | A44 owns both; keep descriptions/colors in sync | resolved — A44 |
| C11 | A01 `cli-layout.md` placeholder `qwan_cli/` subtree vs actual landed top-level packages under `cli/src/` and newly landed `project/` | A44 records deviation in coordination/claims and packaging; does not edit `docs/spec/` | resolved — documented in integration reconciliation below |
| C12 | `cli/src/platform/` shadows stdlib `platform` when `cli/src` precedes stdlib on `sys.path` | A44 appends path in `qwan_cli/__init__.py`, avoids stdlib `platform` imports, documents editable-install risk; A37 file untouched | mitigated — residual editable-install risk documented |
| C13 | CI workflow and packaging assumptions: `.github/workflows/ci.yml` runs root `pip install -e ".[dev]"` with ruff/mypy/pytest on Python 3.11/3.12, but no root `pyproject.toml`/dev extras exist; `packaging/README.md` assumes package `qwan`, Python 3.11+ and root pyproject | A44 does not rewrite other agents' paths; CI/packaging validation deferred and listed as QA/release gate | open — human/CI follow-up |
| C14 | Landed command APIs vs A01 CLI specs (JSON/plain flag gaps, completions surface, help catalog gaps, serve log-format collision, studio train eager Textual import) | A44 adapters bridge where possible and document remaining incompatibilities; no spec edits | partially mitigated — gaps listed in integration reconciliation below |

## Run 2 Integration Reconciliation (A44)

All statements below are from read-only inspection; no compile/build/run/test/
check/lint or git command was executed by the swarm.

### Layout deviation (A01 `cli-layout.md`)

- A01's `docs/spec/cli-layout.md` placeholders put feature modules under a
  nested `cli/src/qwan_cli/` subtree. The implementation actually landed
  top-level packages under `cli/src/`: `design/`, `shell/`, `commands/`,
  `studio/`, `platform/`, plus a newly discovered `project/` package
  (`__init__`, `create`, `errors`, `io`, `layout`, `lifecycle`, `schema`,
  `templates`). `commands/` also contains `commands/wizard/` and
  `commands/train/tui/`.
- `cli/src/qwan_cli/` is therefore the composition shim/entry package only
  (`__init__.py`, `version.py`, `__main__.py`, `main.py`). `cli/pyproject.toml`
  discovers and installs `qwan_cli*`, `design*`, `shell*`, `commands*`,
  `studio*`, `platform*`, and `project*` as namespace-aware packages.
- `docs/spec/cli-layout.md` and `docs/spec/cli-stack.md` were not edited.
- `project/` is outside the original placeholder spec tree and was not listed
  in the agent rows; it is recorded here, included in packaging discovery, and
  left untouched.

### Platform shadowing risk

- `cli/src/platform/__init__.py` carries the same import name as the Python
  standard library `platform` module. Its docstring warns that it must never
  import stdlib `platform` due to recursion when `cli/src` precedes stdlib.
- `qwan_cli/__init__.py` appends the `cli/src` root to `sys.path` only when
  sibling feature package directories exist and only if not already present,
  keeping stdlib ahead for direct source-tree execution. Editable-install
  path hooks/finders can still place `cli/src` before stdlib; `qwan_cli` and
  `qwan version` avoid importing stdlib `platform` (using `sys.platform`,
  `os.uname()` and environment probes). A37's `platform/__init__.py` was not
  edited.

### Landed-vs-spec gaps and API mismatches handled by adapters

- **Missing plugin package:** no `cli/src/commands/plugins/` or
  `qwan_cli/plugins/` package landed. `qwan plugins` is recognized and exits 7
  with `E_BACKEND_UNAVAILABLE` plus a pointer to `docs/spec/cli-plugins.md`.
- **Completions surface:** `shell.complete.run_completions_command` supports
  `init` (installs by default), `script`/`generate`, `refresh`, and hidden
  `__complete`; it has no `--install` flag or JSON mode, and its shell
  normalizer lacks `bourne`. `main.py` adapts direct shell tokens
  (`bash/sh/bourn/bourne/zsh/fish/powershell/pwsh/ps/ps1`) to `script`, maps
  `--install` to `init`, normalizes aliases, rejects JSON except help, and
  reports missing `--install` shell as usage error.
- **Help catalog gaps:** the landed `shell.help` catalog omits command pages
  for `run`, `ls`, `info`, `rm`, `unpack`, and `plugins` (aliases outside
  `init/new` are also sparse). `qwan help` augments those six command specs at
  runtime and normalizes runtime aliases before resolution; unknown targets
  exit 2 with registry/difflib suggestions.
- **JSON compatibility gaps:** adapters inject `--json` where landed parsers
  accept it. `init`/`new`, `run`, `chat`, and `inspect model` reject `--json`
  with a clear `E_USAGE`; `serve` treats `--json`/`--plain` as `--log-format`
  aliases in its parser; `completions` rejects JSON except help; `pack` root
  does not accept `--json`/`--plain` (the adapter inserts them after the
  resolved subcommand, defaulting to `create`); `unpack` accepts only `--json`.
  Command-emitted JSON uses each module's own shape rather than the
  integration envelope.
- **Flag/plain gaps:** `inspect model` has `--plain` but no JSON;
  `inspect tensors` has `--json` but no plain/no-color; `models` supports
  `--json`/`--no-color` but no `--plain`; `pack` supports `--plain` only on
  `create`/`view`/`show`; `compile` and `train` use `--no-tui` for plain and
  no `--no-color`; `doctor`/`config` support `--plain`/`--no-color`;
  `install` supports `--no-color` only; `update` supports `--plain` only;
  `uninstall` supports `--json` only. `studio` plain maps to `--plain
  --no-tui`; its `train` subview has `--plain`; `graph` maps plain to
  `--ascii`. `textual` absence during `studio.train.app` import maps to
  `E_TUI_UNAVAILABLE` (exit 12).
- **Parser quirks:** `commands.config.cli` requires a subcommand; `pack_main`
  defaults a missing subcommand to `create`; `commands.bench.cli` parses args
  itself and returns 2 for a missing subcommand (the adapter emits a JSON usage
  error for `--json`); `commands.serve.main` and `commands.update.main` accept
  specific flag sets that the adapter mirrors.
- **Dependency deviation:** although `docs/spec/cli-stack.md` lists conditional
  `tomli>=2.0.1` for Python 3.10, `cli/pyproject.toml` declares only
  `textual>=1.0,<4.0` and `rich>=13.7,<15.0`. The landed config TOML helper
  prefers `tomllib`/`tomli` when present and falls back to a stdlib TOML
  reader; this keeps the runtime dependency set to Rich/Textual only.
- **Packaging/CI mismatch:** `.github/workflows/ci.yml` installs from the repo
  root with `pip install -e ".[dev]"` and runs ruff/mypy/pytest on Python
  3.11/3.12; there is no root `pyproject.toml` or dev extra, while
  `cli/pyproject.toml` targets Python >=3.10 and has no test/lint extras.
  `packaging/README.md` still assumes package name `qwan`, Python 3.11+, and a
  root pyproject. Validation is deferred to humans/CI (see C8/C13).
- **Missing A43 site tree:** no `site/` directory or `A43-report.md` is present
  in the checkout; claims mark A43 not landed.

## Notes

- **Run 2 boundary:** Run 2 adds the Python CLI product (`cli/`), install and
  packaging assets, docs/site/examples, and root repository plumbing. The Run 1
  C++ core and `studio/` tree are frozen unless integration explicitly reopens
  them.
- **README handoff:** A39 should document the `qwan` CLI commands, TUI stack,
  install paths, and honest status. A44 did not edit `README.md`.
- **Packaging handoff:** A44 landed `cli/pyproject.toml` with the
  `qwan = qwan_cli.main:main` / `qwan-tui = qwan_cli.main:tui_main` scripts;
  remaining packaging/CI mismatch follow-up is tracked as C13.
- **Docs handoff:** A42 owns product docs excluding `docs/spec/` and
  `docs/swarm/`; A41 owns `docs/assets/`; A43 owns `site/` (A43 not landed in
  this checkout).
- **Integration run complete:** stack gate and C1–C3/C9 resolved; no open
  technical blockers remain for the landed code. C13 (CI/packaging follow-up)
  and C14 (landed-vs-spec API gaps) remain documented, and all execution
  verification is deferred to QA/release as listed in `A44-report.md`.
