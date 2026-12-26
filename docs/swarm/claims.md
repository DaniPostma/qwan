# QWAN Swarm — Path Claims

Maintained by the Run 2 Integration Captain (A44). All paths below are
exclusive to the listed agent. Cross-path edits require a note in
`docs/swarm/coordination.md`.

## Run 1 (historical)

Run 1 delivered the self-based engine (`qbin` v2, compiler, runtime, training,
studio) and the baseline specifications. This section is kept for the record;
Run 1 paths are no longer active claims for Run 2 agents.

| Agent | Role | Owned paths | Wave | Status |
|-------|------|-------------|------|--------|
| A01 | Architect / Spec | `docs/spec/` | 1 | done — specs landed |
| A02 | Qbin Format Core | `include/qbin/`, `src/qbin/format/` | 2 | done |
| A03 | Qbin Writer + Reader | `src/qbin/io/` | 2 | done |
| A04 | Qbin Index Layer | `src/qbin/index/` | 2 | done |
| A05 | Qbin Tensor Store | `src/qbin/tensors/` | 2 | done |
| A06 | Qbin Graph Store | `src/qbin/graph/` | 2 | done |
| A07 | Tokenizer | `src/tokenizer/` | 2 | done |
| A08 | Compiler Frontend | `src/compiler/frontend/` | 3 | done |
| A09 | Compiler IR + Passes | `src/compiler/ir/` | 3 | done |
| A10 | Compiler Backend | `src/compiler/backend/` | 3 | done |
| A11 | Runtime Dense | `src/runtime/dense/` | 3 | done |
| A12 | Runtime Ops | `src/runtime/ops/` | 3 | done |
| A13 | Runtime Attention | `src/runtime/attention/` | 3 | done |
| A14 | Runtime Loader + Scheduler | `src/runtime/loader/` | 4 | done |
| A15 | Training | `src/train/` | 4 | done |
| A16 | Studio Design System + Shell | `studio/src/design/`, `studio/src/shell/`, `studio/index.html`, `studio/src/main.ts` | 4 | done |
| A17 | Studio Graph / Model View | `studio/src/views/graph/` | 4 | done |
| A18 | Studio Train + Inspect | `studio/src/views/train/`, `studio/src/views/inspect/` | 4 | done |
| A19 | Studio Compiler Bridge | `studio/src/compiler-bridge/` | 5 | done |
| A20 | Integration Captain | `docs/` (except `docs/spec/`, `docs/swarm/A01-report.md`), `README.md`, `ROADMAP.md`, `docs/swarm/coordination.md`, `docs/swarm/claims.md`, `docs/swarm/A20-report.md`, root build files, legacy v1 purge | 0/1/5 | done — legacy purge + docs/build rewrite landed |

### Run 1 shared conventions

- Agent reports: `docs/swarm/A<NN>-report.md` (written by that agent).
- C++ standard: C++17 + pthreads, no third-party AI or inference runtime
  dependencies.
- Qbin v2 specification authority: `docs/spec/qbin-v2.md`.
- Neural IR authority: `docs/spec/neural-ir.md`.
- Model spec language authority: `docs/spec/model-spec-language.md`.
- Tokenizer authority: `docs/spec/tokenizer.md`.
- Public headers live under `include/qbin/`; install layout places them in
  `$(PREFIX)/include/qbin/`.

## Run 2 — CLI Product Build-Out

Run 2 builds the `qwan` Python CLI product, its Textual/Rich TUI design system
and shell, all command modules, the CLI studio, install/packaging scripts,
documentation, examples, site, and QA docs. Paths are exclusive to the listed
agent for the duration of Run 2.

| Agent | Role | Owned paths | Wave | Status |
|-------|------|-------------|------|--------|
| A01 | CLI Spec (Foundation) | `docs/spec/cli-*.md` | 0 | done — specs landed; stack gate cleared |
| A02 | Design Tokens | `cli/src/design/tokens/` | 1 | done — landed |
| A03 | Design Widgets | `cli/src/design/widgets/` | 1 | done — landed |
| A04 | Design Layout | `cli/src/design/layout/` | 1 | done — landed |
| A05 | Design Motion | `cli/src/design/motion/` | 1 | done — landed |
| A06 | Design Input | `cli/src/design/input/` | 1 | done — landed |
| A07 | Design Themes | `cli/src/design/themes/` | 1 | done — landed |
| A08 | Design Glyphs | `cli/src/design/glyphs/` | 1 | done — landed |
| A09 | Shell Palette | `cli/src/shell/palette/` | 2 | done — landed |
| A10 | Shell Toasts | `cli/src/shell/toasts/` | 2 | done — landed |
| A11 | Shell Splash | `cli/src/shell/splash/` | 2 | done — landed |
| A12 | Shell Help | `cli/src/shell/help/` | 2 | done — landed; catalog missing six command pages (augmented by A44 at runtime) |
| A13 | Shell Errors | `cli/src/shell/errors/` | 2 | done — landed |
| A14 | Shell Complete | `cli/src/shell/complete/` | 2 | done — landed; direct-shell/`--install` adapter in A44 `main.py` |
| A15 | Command: Init | `cli/src/commands/init/` | 3 | done — landed (also owns `commands/wizard/`) |
| A16 | Command: Compile | `cli/src/commands/compile/` | 3 | done — landed |
| A17 | Command: Train (non-TUI) | `cli/src/commands/train/` (excluding `tui/`) | 3 | done — landed |
| A18 | Command: Train TUI | `cli/src/commands/train/tui/` | 3 | done — landed |
| A19 | Command: Chat | `cli/src/commands/chat/` | 3 | done — landed (`run`/`chat` entry functions) |
| A20 | Command: Inspect Tensors | `cli/src/commands/inspect/tensors/` | 3 | done — landed |
| A21 | Command: Inspect Model | `cli/src/commands/inspect/model/` | 3 | done — landed |
| A22 | Command: Doctor | `cli/src/commands/doctor/` | 3 | done — landed |
| A23 | Command: Install | `cli/src/commands/install/` | 4 | done — landed |
| A24 | Command: Update | `cli/src/commands/update/` | 4 | done — landed |
| A25 | Command: Serve | `cli/src/commands/serve/` | 4 | done — landed |
| A26 | Command: Bench | `cli/src/commands/bench/` | 4 | done — landed |
| A27 | Command: Config | `cli/src/commands/config/` | 4 | done — landed |
| A28 | Command: Models | `cli/src/commands/models/` | 4 | done — landed (`models` plus top-level `ls`/`info`/`rm` wiring) |
| A29 | Command: Pack | `cli/src/commands/pack/` | 4 | done — landed |
| A30 | Command: Studio | `cli/src/commands/studio/` | 4 | done — landed |
| A31 | Studio: Graph | `cli/src/studio/graph/` | 5 | done — landed |
| A32 | Studio: Explorer | `cli/src/studio/explorer/` | 5 | done — landed |
| A33 | Studio: Train | `cli/src/studio/train/` | 5 | done — landed |
| A34 | Studio: Settings | `cli/src/studio/settings/` | 5 | done — landed |
| A35 | Install Scripts | `scripts/install/` | 5 | done — landed |
| A36 | Packaging | `packaging/` | 5 | done — assets landed; CI/packaging reconciliation pending |
| A37 | Platform Layer | `cli/src/platform/` | 1 | done — landed |
| A38 | Uninstall | `scripts/uninstall/`, `cli/src/commands/uninstall/` | 5 | done — landed |
| A39 | README | `README.md` | 5 | done — landed |
| A40 | Examples | `examples/` | 5 | done — landed |
| A41 | Docs Assets | `docs/assets/` | 5 | done — landed |
| A42 | Docs (product) | `docs/` (excluding `docs/spec/`, `docs/swarm/`) | 5 | done — product docs landed |
| A43 | Site | `site/` | 5 | not landed — no `site/` tree or A43 report in checkout |
| A44 | Integration Captain | `docs/swarm/claims.md`, `docs/swarm/coordination.md`, `docs/swarm/A44-report.md`, `docs/swarm/labels.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `SUPPORT.md`, `ROADMAP.md`, `.github/`, `.editorconfig`; reserved shared: `cli/pyproject.toml`, `cli/README.md`, `cli/src/qwan_cli/__init__.py`, `cli/src/qwan_cli/version.py`, `cli/src/qwan_cli/__main__.py`, `cli/src/qwan_cli/main.py` | 0/6 | done — composition shim, packaging metadata, CLI README, and ledger reconciliation landed |
| A45 | QA Docs | `docs/swarm/qa.md` | 6 | done — QA docs landed |

### Run 2 shared conventions

- Agent reports: `docs/swarm/A<NN>-report.md` (written by that agent; included
  in that agent's implicit report path even where the table lists only module
  paths).
- Spec authority: `docs/spec/cli-*.md`, with `docs/spec/cli-stack.md` (A01)
  published first and binding on all Run 2 implementation agents.
- Python source root: `cli/src/`. The landed composition shim is
  `cli/src/qwan_cli/` (`__init__.py`, `version.py`, `__main__.py`, `main.py`),
  owned by A44. Console scripts: `qwan = qwan_cli.main:main` and
  `qwan-tui = qwan_cli.main:tui_main`.
- **Layout deviation from `docs/spec/cli-layout.md`:** the spec sketched a
  nested `qwan_cli/` subtree; the implementation agents actually landed
  top-level feature packages under `cli/src/` — `design/`, `shell/`,
  `commands/`, `studio/`, `platform/`, plus the additionally landed
  `project/` package (`cli/src/project/`, outside the placeholder spec tree and
  original claims). These packages are installed as implicit namespace
  packages by `cli/pyproject.toml`; `qwan_cli` is only the composition shim
  and entry-point package. The spec was not modified; this deviation is
  recorded in `docs/swarm/coordination.md`.
- Packaging metadata lives at `cli/pyproject.toml` (A44), with `cli/README.md`
  (A44) documenting the actual layout. There is no root `pyproject.toml`.
- Because `cli/src/platform/` shares the stdlib module name `platform`,
  `qwan_cli` appends (not prepends) `cli/src` to `sys.path` and avoids
  importing stdlib `platform`; editable-install path hooks remain a documented
  shadowing risk (see `docs/swarm/coordination.md`).
- TUI stack: Textual for interactive screens/widgets, Rich for console output
  and non-TUI fallbacks; no other third-party UI framework without an A01
  stack-spec update.
- No external AI/model/inference services, SDKs, or hosted APIs anywhere; all
  behavior must be local and self-contained.
- No agent compiles, builds, runs, tests, checks, or lints during swarm passes;
  verification is by inspection and review (see `docs/swarm/coordination.md`).
- A17 owns `cli/src/commands/train/` excluding `cli/src/commands/train/tui/`;
  A18 owns `cli/src/commands/train/tui/` exclusively.
- Shared/root files not listed above are coordinated through A44 and recorded
  in the conflict queue in `docs/swarm/coordination.md`.

## Run 4 — Studio Design System / Ship-Grade Vertical

Run 4 upgrades the Studio terminal experience into a premium, accessible,
retrieval-first workbench. Run 3 Studio code lives in `cli/src/studio/` and is
owned by its Run 3 agents; Run 4 design authority is A06 and widget/screen
implementation authority is assigned in the Run 4 dispatch.

| Agent | Role | Owned paths | Status |
|-------|------|-------------|--------|
| A06 | Studio Design Architect / Spec | `docs/spec/studio-design.md`, `docs/swarm/A06-report.md` | done — normative design spec (§1–§13) and report published; 14 `A06:` commits |
| A13 | Studio App Shell | `cli/src/studio/shell/app/`, `docs/swarm/A13-report.md`, claims entry in `docs/swarm/claims.md` | in progress — Run 4 app shell implementation |
| A49 | Visual QA / Gate Reviewer | gate evidence under its assigned paths | assigned by Run 4 dispatch |
| A50 | Integration / Ship Gate | gate evidence under its assigned paths | assigned by Run 4 dispatch |
| A14 | Studio Command Palette | `cli/src/studio/shell/palette/`, `docs/swarm/A14-report.md` | done — Run 4 Ctrl-K palette package landed |

### Run 4 conventions

- `docs/spec/studio-design.md` is normative for Run 4 Studio work and is
  published before A08 widgets and Run 4 screen integrations are implemented.
- The Run 4 design spec supersedes the Run 3 Studio shell's local visual
  approximations only where it says so explicitly; `docs/spec/cli-theme.md`,
  `cli-keybinds.md`, `cli-layout.md`, and `cli-output.md` remain authoritative
  for non-Studio CLI behavior and are referenced, not silently rewritten.
- The A06 claim permits edits only to `docs/spec/studio-design.md`,
  `docs/swarm/A06-report.md`, and this Run 4 claim block. No Run 4 agent
  compiles, builds, runs, tests, checks, or lints during the design pass;
  verification is by inspection, static reasoning, and the executable gate
  checklists in the spec.

## Run 4 — Installer Specification

Run 4 defines the normative installer contract for shipping the QWAN
workbench as a prebuilt, verifiable global `qwan-studio` command.

| Agent | Role | Owned paths | Wave | Status |
|-------|------|-------------|------|--------|
| A01 | Installer Architect / Spec | `docs/spec/installer-*.md`, `docs/swarm/A01-report.md`, claims entry in `docs/swarm/claims.md` | 0 | done — `installer-spec.md`, `installer-platforms.md`, `installer-artifacts.md`, `installer-testing.md` landed; report at `docs/swarm/A01-report.md` |

### Run 4 shared conventions

- `docs/spec/installer-spec.md` is the authority; `installer-platforms.md`,
  `installer-artifacts.md`, and `installer-testing.md` elaborate it and must
  not contradict it.
- Installer and update paths never compile, build, run package managers, or
  fetch source code. They install prebuilt, checksum- and signature-verified
  artifacts only.
- No external AI/model/inference dependency, hosted API, telemetry, or
  network-fetched model is permitted.
- The installer-facing command is `qwan-studio`; with no arguments on an
  interactive TTY it opens the full-screen Studio TUI. Subcommands include
  `--help`, `doctor`, `update`, and `project`.
- Swarm agents do not compile, build, run, test, check, or lint during this
  specification pass; verification is by inspection only.

## Run 4 — Notification / Toast System

| Agent | Role | Owned paths | Status |
|-------|------|-------------|--------|
| A15 | Notification / Toast System | `cli/src/studio/shell/toasts/`, `docs/swarm/A15-report.md` | claimed — implementing toast queue, severities, stacking, auto-dismiss, actions, history, persistent notifications, notification center, opt-in sound hooks, keyboard/mouse, empty/loading/error/help states, plain/16-color fallback |

### Run 4 A15 conventions

- `cli/src/studio/shell/toasts/` is self-contained: standard library only at
  import time; Rich/Textual remain lazy optional layers. It may import the
  existing Run 3 shell theme/glyph/canvas/models modules read-only but MUST NOT
  edit them.
- Existing Run 3 `cli/src/studio/shell/notifications.py` remains owned by its
  Run 3 agent; the A15 package provides the new Run 4 notification system and
  integration contract without modifying that file.
- No agent compiles, builds, runs, tests, checks, or lints during this pass;
  verification is by inspection only.

## Run 4 — Modal / Overlay System

| Agent | Role | Owned paths | Status |
|-------|------|-------------|--------|
| A16 | Modal / Overlay System | `cli/src/studio/shell/modals/`, `docs/swarm/A16-report.md` | claimed — implementing modal stack, overlay manager, focus trap, escape semantics, confirm/prompt dialogs, wizard shell, sheet/drawer patterns, best-effort backdrop, keyboard/mouse, empty/loading/error states, inline help, plain/16-color fallback |

### Run 4 A16 conventions

- `cli/src/studio/shell/modals/` is self-contained: standard library only at
  import time; Rich/Textual remain lazy optional layers. It may import the
  existing Run 3 shell models/theme/glyph modules read-only but MUST NOT edit
  them.
- Existing Run 3 `cli/src/studio/shell/modals.py` remains owned by its Run 3
  agent; the package preserves its public API (`ModalSpec`, `ModalState`,
  `ModalButton`, `ModalOutcome`, `ModalManager`, `confirm_spec`, `input_spec`,
  `help_spec`, `notifications_spec`, `onboarding_spec`, `error_spec`) so
  existing callers continue to work without edits.
- No agent compiles, builds, runs, tests, checks, or lints during this pass;
  verification is by inspection only.

## Run 4 — Help / Inline Docs System

| Agent | Role | Owned paths | Status |
|-------|------|-------------|--------|
| A17 | Help / Inline Docs System | `cli/src/studio/shell/help/`, `docs/swarm/A17-report.md` | claimed — implementing context help overlay, inline hints, tooltips, topics, man-page export, docs links, command/widget help, searchable help index, what-is-this mode, keyboard/mouse, empty/loading/error states, plain/16-color fallback, retrieval network help topics |

### Run 4 A17 conventions

- `cli/src/studio/shell/help/` is self-contained: standard library only at import
  time; Rich/Textual remain lazy optional layers. It may import the existing Run 3
  shell theme/glyph/canvas/models/registry modules read-only but MUST NOT edit
  them.
- The package shadows the Run 3 `cli/src/studio/shell/help.py` module and preserves
  its public API (`HelpEntry`, `HelpModel`, `HelpSection`, `HelpState`,
  `HelpController`, `CANONICAL_HELP`) so existing callers continue to work without
  edits.
- No agent compiles, builds, runs, tests, checks, or lints during this pass;
  verification is by inspection only.

## Run 4 — Chat / Run View

| Agent | Role | Owned paths | Status |
|-------|------|-------------|--------|
| A38 | Chat / Run View | `cli/src/studio/views/chat/`, `docs/swarm/A38-report.md` | claimed — implementing interactive chat/run view: prompt toolbar, streaming render, token stats, history, multi-session, save/load, slash commands, inline retrieval preview, tool call rendering, reasoning visibility toggle, personality indicator, keyboard+mouse, empty/loading/error/help states, plain/16-color fallback |

### Run 4 A38 conventions

- `cli/src/studio/views/chat/` is self-contained: standard library only at
  import time; Rich/Textual remain lazy optional layers. It may import the
  existing Run 3 shell/design modules read-only but MUST NOT edit them.
- The view is local-only: no external AI service, hosted API, network call,
  telemetry, or remote model fetch. Pluggable local backends are injected;
  the standalone demo backend is explicitly labeled as local echo/demo.
- No agent compiles, builds, runs, tests, checks, or lints during this pass;
  verification is by inspection only.

## Run 4 — Error / Diagnostics UX

| Agent | Role | Owned paths | Status |
|-------|------|-------------|--------|
| A18 | Error / Diagnostics UX | `cli/src/studio/shell/errors/`, `docs/swarm/A18-report.md` | claimed — implementing structured error model, error codes/registry, pretty error boxes, stack frames, did-you-mean suggestions, local docs links, diagnostic export/redaction, per-view error boundary, error/diagnostics center states, keyboard/mouse, plain/16-color fallback |

### Run 4 A18 conventions

- `cli/src/studio/shell/errors/` is self-contained: standard library only at
  import time; Rich/Textual remain lazy optional layers. It may import the
  existing Run 3 shell theme/glyph/canvas/models/layout modules read-only but
  MUST NOT edit them.
- This Run 4 report supersedes the Run 3 A18 report that previously occupied
  `docs/swarm/A18-report.md`; other Run 3 files remain owned by their agents
  and are not modified.
- No external AI, network help URLs, telemetry, or remote model calls; docs
  links resolve to local repository docs paths and `qwan help` topics.
- No agent compiles, builds, runs, tests, checks, or lints during this pass;
  verification is by inspection only.

## Run 4 — Hybrid Search UI (Retrieval Hero)

| Agent | Role | Owned paths | Status |
|-------|------|-------------|--------|
| A23 | Hybrid Search UI (Retrieval Hero) | `cli/src/studio/views/retrieval/search/`, `docs/swarm/A23-report.md` | in progress — implementing lexical + neural side-by-side search, score breakdown, rank fusion controls, filters/facets, query builder, live results, result detail pane, saved queries, keyboard+mouse, empty/loading/error/help states, plain/16-color fallback |

### Run 4 A23 conventions

- `cli/src/studio/views/retrieval/search/` is self-contained: standard library only at import time; Rich/Textual remain lazy optional layers. It reads the Run 4 shell app retrieval snapshot models, shell canvas/theme/glyph modules, and design tokens read-only and MUST NOT edit them.
- Hybrid search renders lexical and neural result lanes side by side with a fused ranking lane; every score exposes raw/normalized/weight/availability components and never turns unavailable components into zero.
- All search data comes from an injected local search service or explicit deterministic fixture marked `DEMO DATA`; no network, telemetry, model download, or third-party AI dependency.
- No agent compiles, builds, runs, tests, checks, or lints during this pass; verification is by inspection only.

## Run 4 — Similarity / Neighbor Explorer (A28)

| Agent | Role | Owned paths | Status |
|-------|------|-------------|--------|
| A28 | Similarity / Neighbor Explorer | `cli/src/studio/views/retrieval/similarity/`, `docs/swarm/A28-report.md`, claims entry in `docs/swarm/claims.md` | in progress — query-by-example, nearest neighbors, distance distribution, cluster map, index-version drift, anomaly highlighting, keyboard+mouse, empty/loading/error/help states, plain/16-color fallback, live chart visuals |

### Run 4 A28 conventions

- `cli/src/studio/views/retrieval/similarity/` is self-contained: standard library only at import time; Rich/Textual remain lazy optional layers. It reads design tokens, glyphs, widgets, and shell models read-only and MUST NOT edit them.
- All data is local and deterministic: explicit JSON/JSONL index files, injected local service, or fixtures marked `DEMO DATA`; no network, telemetry, remote model, or third-party AI dependency.
- Similarity, anomaly, cluster, and drift values are computed locally from index vectors and labeled with their method; unavailable or empty data is never coerced to a plausible zero.
- `docs/swarm/A28-report.md` is rewritten for the Run 4 similarity explorer, superseding the Run 3 A28 compiler-backend report that previously occupied that path.
- No agent compiles, builds, runs, tests, checks, or lints during this pass; verification is by inspection only.

## Run 4 — Studio Lifecycle: Doctor, Update, Uninstall (A05)

| Agent | Role | Owned paths | Status |
|-------|------|-------------|--------|
| A05 | Studio Lifecycle | `cli/src/studio/lifecycle/`, `docs/swarm/A05-report.md` | complete — landed `qwan-studio` doctor/update/uninstall lifecycle, version checks, rollback, health reports, optional Rich/Textual diagnostics, structured APIs, and A03 entry/installer integration hooks |

### Run 4 A05 conventions

- `cli/src/studio/lifecycle/` is self-contained and standard-library only at
  import time; Rich and Textual remain lazy optional layers. It does not modify
  or depend on the older `cli/src/commands/update/`, `uninstall/`, or `doctor/`
  packages.
- `doctor` supports the 22 grouped full-stack checks, spec check-id aliases,
  selectors, `--fix` limited to safe directory/stale-temp/lock cleanup,
  `--watch`, strict mode, JSON/Markdown/plain export, and optional TUI fallback
  with documented exit codes.
- `update` verifies artifacts through SHA256SUMS, explicit SHA-256, safe tar
  validation, and registered verification hooks; it stages into the managed
  toolchain tree and activates atomically via `versions/<id>` plus the `current`
  pointer. It never compiles, builds, or executes toolchain contents.
- `uninstall` is manifest-driven with known-location fallback, protected-path
  guards, shell marker-block-only removal, dry-run, explicit confirmation,
  config-preserving default behavior, and preservation of the Python package
  and model/project paths.
- A03 integration hooks mirror the shell installer's v2 tab manifest and route
  flags, expose the bridge's dispatch function names, normalize bridge
  invocation keywords/streams/JSON mode, and provide `python -m studio.lifecycle`.
- `docs/swarm/A05-report.md` is rewritten for this Run 4 lifecycle package,
  superseding the Run 3 speculative-decoding report that previously occupied
  that path.
- No agent compiles, builds, runs, tests, checks, or lints during this pass;
  verification is by inspection only.
