# QWAN CLI — Locked Stack

Status: **normative, locked for Run 2**. Owner: A01 (CLI Architect / Spec).
Scope: the `qwan` command-line product under `cli/`. This document is the
architecture authority for every other `docs/spec/cli-*.md` file and for the
Run 2 module ownership map in `docs/spec/cli-layout.md`.

> **LOCKED STACK:** Python **>=3.10**, **Textual** (TUI framework) with
> **Rich** (terminal renderer), packaged with `pyproject.toml` and
> `[project.scripts]` console entry points. A stdlib plain-text renderer is
> always available as a zero-UI-dependency fallback. No other runtime or
> build-time third-party dependency is allowed.

The choice is not open for per-agent substitution. A command, widget, or
plugin must not add Click, Typer, argparse extensions, prompt_toolkit, urwid,
Blessed, npyscreen, PyInquirer, questionary, yaspin, halo, colorama, pydantic,
PyYAML, requests, httpx, numpy, or a Node/web TUI stack. If a requirement seems
to need one of those, implement it on the standard library plus Textual/Rich,
or raise the gap in `docs/swarm/coordination.md`.

---

## 1. Why this stack

| Requirement | How Python + Textual + Rich satisfies it |
|---|---|
| Rich, responsive TUI fast | Textual provides screens, docked layouts, tabs, data tables, trees, inputs, modals, command palette primitives, CSS, focus and mouse handling without building a widget toolkit from zero. |
| One product, three contracts | Commands return typed results. Rich renders the human surface, a stdlib renderer renders `--plain`, and a serializer renders `--json`. The TUI calls the same command/service layer; it never re-implements business logic. |
| Local-first, no service dependency | Everything runs in one process unless a native tool (`qwan-compile`, `qwan-run`, trainer) is invoked as an explicit subprocess. Textual and Rich make no network calls. |
| Plugin extensibility | Plugins are ordinary Python packages using the public `qwan_cli.plugins.api` surface. Textual `Widget`/`Screen` subclasses and Rich renderables can be registered without a second language/runtime. |
| Conservative footprint | Two UI libraries, both pure Python. Packaging uses the standard `venv` + `pip` flow. The fallback path renders useful output even when Textual/Rich cannot be imported. |
| Swarm parallelism | Clear Python package boundaries let 40+ agents own disjoint files under `cli/src/qwan_cli`. |

Rejected alternatives: Go/Rust + Bubble Tea/Ratatui (best raw startup and single
binary, but slower rich-widget iteration and a second language stack for a
swarm that is otherwise C++ and Python); Node + Ink/OpenTUI (adds a JS
toolchain and npm dependency surface); Python + Click/Questionary/Rich alone
(good non-interactive CLI, but no credible full-screen app framework without
hand-rolling focus, layout, mouse, and modal machinery).

---

## 2. Runtime and toolchain requirements

- **Python:** `>=3.10`. Code must remain valid on CPython 3.10 and newer.
  - Use `from __future__ import annotations` in modules with modern hints.
  - Do not use 3.11+ only syntax or stdlib (`tomllib`, `typing.Self`,
    `StrEnum`, `ExceptionGroup`, PEP 695 generics) without the documented
    fallback. Use `class X(str, Enum)` instead of `StrEnum`.
  - Use `tomllib` on 3.11+; on 3.10 use `tomli` if installed, otherwise the
    restricted stdlib config reader in `config/fallback_toml.py` (only for
    QWAN config grammar, not general TOML).
- **Operating systems:** Linux, macOS, Windows 10+ terminals. POSIX is the
  primary interactive target; Windows paths, `%APPDATA%`/`%LOCALAPPDATA%`, ANSI
  enablement, and console code pages are first-class requirements.
- **Native QWAN tools:** optional at CLI install time, required by commands
  that use them (`compile`, `train`, `run`, `chat`, `inspect`, `bench`).
  Resolved in order: explicit flag/path, project config, user config, system
  config, `PATH`, then QWAN-managed install root. `doctor` diagnoses them.
- **Terminal:** ANSI-capable UTF-8 terminal for the full TUI. Degrades to
  256-color, 16-color, or ASCII/monochrome tiers (Section 7).

---

## 3. Packaging and entry points

`cli/pyproject.toml` uses the standard `src` layout:

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "qwan-cli"
version = "2.0.0"                  # single source: qwan_cli/version.py at runtime
description = "QWAN command line and terminal studio"
requires-python = ">=3.10"
dependencies = [
  "textual>=1.0,<4.0",
  "rich>=13.7,<15.0",
  "tomli>=2.0.1; python_version < '3.11'",
]

[project.scripts]
qwan = "qwan_cli.main:main"
qwan-tui = "qwan_cli.main:tui_main"

[tool.setuptools.packages.find]
where = ["src"]
```

Package data (`qwan_cli/data/themes/*.toml`, `templates/`, `schemas/`) is
declared in `[tool.setuptools.package-data]`. The version string in
`qwan_cli/version.py` is the runtime authority; `qwan version` reports CLI
version, Python version, platform, OS build, schema version, installed native
tool versions, and Textual/Rich versions (or "unavailable").

Entry points:

| Entry | Behavior |
|---|---|
| `qwan ...` | Primary CLI (`qwan_cli.main:main`). Returns an integer exit code and calls `sys.exit` only at the outermost boundary. |
| `qwan-tui` | Shorthand for `qwan studio` (`qwan_cli.main:tui_main`). |
| `python -m qwan_cli ...` | Equivalent to `qwan`; `__main__.py` must not double-print tracebacks or bypass exit-code mapping. |

`main.py` is thin: construct the runtime context, dispatch, and translate
exceptions to the exit-code/error contract. It must not import `textual` or
`rich` at module import time; those imports are lazy and only occur in the
selected viewer layer.

Optional zero-dependency fallback: `pip install --no-deps qwan-cli` (or a
damaged environment where Textual/Rich fail to import) must still run every
non-interactive command and `run`/`chat` line mode through the stdlib plain
renderer. `qwan --plain`, `--color never`, `NO_COLOR`, non-TTY stdout, and
`TERM=dumb` never require the TUI stack to be importable.

---

## 4. Dependency policy

### Allowed

| Dependency | Use | Notes |
|---|---|---|
| Python stdlib | Everything not explicitly delegated | `argparse`-free custom parser is allowed; `tomllib` on 3.11+, `zipfile`/`tarfile`, `json`, `dataclasses`, `enum`, `subprocess`, `sqlite3` only if needed (prefer JSON/JSONL job records), `shutil`, `signal`, `threading`, `asyncio`. |
| `textual` | Full-screen TUI, widgets, focus, CSS, mouse, screens | Lazy import only in `qwan_cli.tui.*` and TUI view modules. No Textual plugins/add-ons. |
| `rich` | Human tables, boxes, progress, markdown-ish code, syntax, tracebacks in human mode | Lazy import in `qwan_cli.output.rich_*`; never required for JSON/plain/fallback. |
| `tomli` | TOML reader on Python 3.10 only | Conditional environment marker. `tomllib` on 3.11+. Fallback reader is used if both are absent. |
| Build tooling | `setuptools` at build time | Not a runtime import. No npm, C compiler, or generated assets required for the CLI package. |

### Forbidden

- Any third-party CLI framework: Click, Typer, docopt, Cleo, argparse
  extensions/add-ons.
- Any alternative TUI/terminal toolkit: prompt_toolkit, urwid, Blessed, asciimatics,
  textual-plugins/third-party widget packs.
- Any schema/config library: pydantic, marshmallow, attrs as runtime
  dependency, PyYAML, python-dotenv, platformdirs.
- Any HTTP/network client: requests, httpx, urllib3, websockets (the local
  `serve` bridge uses stdlib `http.server`/`asyncio` or the minimal server
  surface in the standard library; outgoing network is forbidden).
- Any external AI/model/inference runtime or SDK, hosted API client, embedded
  model, remote telemetry, analytics, crash uploader, or auto-update service
  that phones home.
- Any package that shells out to the above or vendors them under `cli/`.
- `numpy`, `scipy`, `pandas`, `torch`, `onnxruntime`, `llama-cpp`, etc. Numeric
  kernels belong to the native QWAN runtime, never the CLI.

If a wheel is unavailable for the user's platform, the package itself still
installs with `--no-deps`; the plain fallback remains usable. Textual/Rich are
required by default installation.

---

## 5. Core principles

1. **One engine, three surfaces.** Commands and services produce typed results
   (`CommandResult`, `Diagnostic`, `Event`). Human, plain, JSON, and TUI
   renderers only format results. No service prints directly.
2. **Non-interactive by default.** Every command completes without prompts when
   `--yes`, `--no-input`, or JSON/plain mode is used, unless destructive
   confirmation is impossible; then it fails with a usage/confirmation error
   (never hangs waiting for input).
3. **Offline and local-first.** No hidden network access, telemetry, or remote
   fetch. `serve` binds loopback by default. Plugins must declare network
   permission; the built-ins make no outbound calls.
4. **Honest output.** Never fabricate compile progress, benchmark numbers,
   success states, or backend capabilities. Unsupported native operations fail
   with `E_BACKEND_UNSUPPORTED`/exit 7 and a concrete remediation hint.
5. **Deterministic by default.** Stable sort orders, stable JSON key order per
   schema, no localized timestamps in machine output, no random IDs in golden
   text. IDs are ULID-like sortable or content/time-derived and documented.
6. **Atomic and recoverable.** Writes that replace user files, artifacts, config,
   or checkpoints use temp-file + fsync + rename; interrupted operations leave
   the prior state intact. Long jobs write resumable records under `.qwan/`.
7. **Fail with structured errors.** Every error has a stable code, message,
   optional detail, hint, severity, and exit class. Tracebacks only at
   `--debug` or in `--log-file`.
8. **Accessible by construction.** No state is conveyed by color alone; every
   icon has a text label and ASCII fallback; all actions reachable by keyboard
   and command palette; reduced-motion mode; screen-reader linear mode.
9. **Plugins are guests.** Built-ins never import a plugin implicitly. Plugin
   failures are isolated to that plugin and never corrupt core output.
10. **No placeholders.** Production modules must not ship TODO stubs or raise
    `NotImplementedError` for advertised commands. If a backend capability is
    absent, the CLI reports it explicitly rather than pretending.

---

## 6. Module layout (summary)

Authoritative per-agent ownership and export lists live in
`docs/spec/cli-layout.md`; this is the shape every agent must follow.

```text
cli/
  pyproject.toml
  README.md
  src/qwan_cli/
    __init__.py  __main__.py  main.py  version.py
    core/          context, errors, exit codes, result/event models, atomic I/O
    config/        schema, loader, precedence, profiles, writer, explain, fallback_toml
    platform/      OS paths, process runner, locks, signals, jobs, terminal probe
    cli/           tokenizer/parser, command registry, dispatch, aliases, help
    output/        mode/capabilities, plain renderer, human renderer, JSON envelopes,
                   Rich tables/progress/boxes, diagnostics, logging, fallback
    tui/           Textual app/screens, theme, keymap, focus, widgets, overlays
    backends/      registry/protocol + compiler, runtime/chat, trainer, inspector,
                   doctor, bench, serve adapters
    commands/      one module per command group; registers CommandSpec objects
    views/         Textual screens for studio, doctor, train, inspect, chat/run
    plugins/       manifest, discovery, trust, lifecycle, API, permissions, isolation
    completions/   bash/zsh/fish/powershell generators
    data/          themes, templates, JSON schemas (package data)
    testing/       static fixture harness/helpers only (not run by swarm agents)
```

Import direction is strictly one-way: `commands/views/plugins` → `backends/`
→ `core/`/`platform/`; `views/` → `tui/`; `commands/` → `output/`/`backends/`.
`core/` imports stdlib only. `tui/` and `output/rich_*` are never imported by
`core/`, `config/`, `backends/`, `output/plain`, or `output/json`. `output/`
imports `core/` and stdlib only at module import time; Textual/Rich imports are
function-local or confined to `output/rich_*` and `tui/*`.

---

## 7. Terminal capability tiers

Detection runs once in `platform/terminal.py` from flags, env, stream
TTY-ness, and `TERM`/`COLORTERM`; the resolved profile is frozen in the runtime
context. Color depth and glyph set are *separate* internal axes, but map to
four public tiers:

| Tier | Color/depth | Glyphs | Typical detection | Rendering |
|---|---|---|---|---|
| `truecolor` | 24-bit RGB SGR (`38;2;r;g;b`) | Unicode box drawing + icon set | `COLORTERM=truecolor` or `24bit`, and color allowed | Full palette, gradients (horizontal/vertical bars only; no per-cell animation excess), Rich styles, Textual theme. |
| `256` | xterm 256 (`38;5;n`) | Unicode | `TERM` contains `256color` or color allowed on a modern terminal without `COLORTERM` | Nearest 256-color token map from `cli-theme.md`. |
| `16` | Standard/bright ANSI 16 | Unicode | TTY with a usable `TERM` not marked `dumb`; legacy consoles | Semantic 16-color fallback map; bold/bright for emphasis. |
| `ascii` | No color unless explicitly forced; mono-first | ASCII only (`+ - | > = #`) | `TERM=dumb`, non-TTY, `--ascii`, `QWAN_ASCII=1`, Windows legacy console without ANSI | Stdlib fallback or Rich plain; no box-drawing, no Unicode icons, no cursor-motion animation. |

Rules:

- `--ascii` / `QWAN_ASCII=1` forces ASCII glyphs but does not reduce color
  depth by itself; `TERM=dumb` forces both ASCII glyphs and no color unless
  `--color always`/`FORCE_COLOR` explicitly overrides color.
- `NO_COLOR`/`--color never` removes color but keeps Unicode glyph tier.
- Truecolor gradients are limited to progress/header rules; reduced-motion
  and 16-color tiers replace gradients with solid accent blocks.
- The resolved tier, mode, width, and TTY status are available to plugins via
  `ctx.terminal`; plugins must not probe `/dev/tty` directly.
- Width breakpoints: `<60` narrow, `60–99` standard, `100–139` comfortable,
  `>=140` wide. Height `<20` disables chrome-heavy TUI layouts.

---

## 8. Commands, views, widgets, and themes: plug-in points

- **Commands** are `CommandSpec` objects registered in the registry
  (`cli/registry.py`). A spec owns name, aliases, summary, group, arguments,
  flags, handler, examples, output kind, and TUI metadata. Built-ins are
  registered explicitly in a deterministic order; plugin commands use the same
  spec and dispatch path (see `cli-plugins.md`).
- **Views** are Textual screens/mountables registered in `views/` or by a
  plugin (`ViewSpec`). Each view receives a `ViewContext` (runtime services,
  output sinks, theme, keymap, focus API) and returns/owns a Textual widget
  tree. Views never call `print`, never construct a second `App`, and never
  mutate config outside service APIs.
- **Widgets** live in `tui/widgets/` and `tui/overlays/`. They are
  presentation-only, accept plain data + callbacks, emit typed messages, and
  degrade in ASCII/plain fallback. Plugin widgets subclass the public base or
  compose built-ins.
- **Themes** are `ThemeSpec` data (palette tokens + fallback maps + glyph set),
  selected via config/flag, and applied by setting Textual CSS variables and
  Rich styles from tokens. No view hardcodes hex colors. Built-ins live in
  `qwan_cli/data/themes/`.
- **Providers/backends** are registered in the backend registry by kind
  (`compiler`, `runtime`, `trainer`, `inspector`, `doctor`, `bench`) and id
  (`native` built-in). Plugins may add ids; selecting a non-built-in provider
  requires explicit config and permissions.

Detailed contracts: `cli-commands.md`, `cli-output.md`, `cli-theme.md`,
`cli-keybinds.md`, `cli-plugins.md`, `cli-layout.md`.

---

## 9. Fallback plain renderer

`qwan_cli/output/fallback.py` (and `output/plain.py`) is implemented with the
standard library only: no Rich imports, no ANSI when color is disallowed, no
cursor-addressing, no spinners, no animations. It is always available.

Selection order:

1. `--plain` / `QWAN_PLAIN=1` or `output.mode = "plain"`.
2. `--json` / `output.mode = "json"` (separate serializer, also stdlib).
3. Missing/broken Textual or Rich import (`ImportError`, `OSError`), or
   `TERM=dumb`, non-TTY without `--interactive`, or `--no-tui`.
4. Otherwise human Rich/TUI path.

Behavior when degraded:

| Capability | Degraded behavior |
|---|---|
| Non-interactive commands | Identical data, rendered as stable `key: value`/TSV blocks; exit codes unchanged. |
| `run`, `chat` | `run` stays one-shot; `chat` uses a line-oriented REPL (`qwan> `) with `/help`, `/clear`, `/quit`; `--json` emits the same NDJSON events. |
| `studio`, `inspect --tui`, `train --tui`, `doctor --watch` | Fail with `E_TUI_UNAVAILABLE` (exit 12) unless `--plain`/`--no-tui` was given, in which case print the equivalent static summary and exit 0. Explicit `--tui` with unavailable stack is always exit 12, never a broken half-screen. |
| `serve` | Unaffected (no TUI dependency). |
| Progress | Milestone lines on stderr (`[1/4] parse …`) instead of animated bars. |

The TUI stack is an enhancement, never a prerequisite for automation.

---

## 10. Native backend boundary

The CLI never imports C++ code. It uses subprocess adapters in
`qwan_cli/backends/`:

- **Compiler:** `qwan-compile` (spec/dataset/tokenizer → `.qbin` v2), with a
  normalized invocation:
  `qwan-compile --input <spec.qms> [--dataset <dir>] [--tokenizer <path>] --out <file> [--quantization fp32|int8|int4] [--alignment <n>] [--threads <n>] [--no-index] [--no-patterns] [--check] [--emit-events ndjson]`.
  The adapter also supports the legacy-compatible `--dataset`/`--out` pair;
  spec input defaults to the project spec or positional argument. If a native
  build lacks a requested flag, report `E_BACKEND_UNSUPPORTED`; never drop a
  flag silently.
- **Runtime/chat/trainer:** `qwan-run` and the trainer are addressed through
  documented subcommands/flags owned by the native adapters; the CLI emits and
  consumes NDJSON events (`--events ndjson`) for progress, diagnostics,
  tokens, and final results. Exact native flag gaps are an integration item
  tracked in `docs/swarm/coordination.md`, not a reason for the CLI to fake
  output.
- **Studio bridge compatibility:** `qwan serve` exposes the A19 bridge
  protocol v1 (`/api/compile`, NDJSON/SSE) and may add `/api/run`,
  `/api/inspect`, `/api/doctor`. It loops back to the same adapters; no logic
  is duplicated in the HTTP layer.
- Subprocesses always use argument arrays (never `shell=True`), controlled
  env (no secret leakage), cwd = project root, captured stderr parsed as
  diagnostics/logs, timeouts/cancellation forwarded as signals, and UTF-8
  decoding with replacement. Version/capability probes are cached per process.

---

## 11. Performance budgets

These are **targets to measure during integration**, not claims. Budgets
apply on a reference laptop (4-core x86-64, SSD, Python 3.11+, warm page
cache). Measurement method is recorded by the integrator; no agent may claim
these are met without a reproducible measurement.

| Scenario | p50 target | p95 target | Notes |
|---|---|---|---|
| `qwan --version` / `qwan version --json` | ≤ 90 ms | ≤ 180 ms | Lazy imports; no Rich/Textual import. |
| `qwan --help` / `qwan help compile` | ≤ 140 ms | ≤ 260 ms | Registry metadata only; no backend probes. |
| Plain/JSON command overhead before first output | ≤ 60 ms | ≤ 120 ms | Excludes native work and Python interpreter start (~25–50 ms). |
| First TUI frame (`qwan studio`, 100×30) | ≤ 350 ms | ≤ 700 ms | Measured from process spawn; Textual/Rich lazy-imported. |
| TUI input-to-paint on local selection/scroll | ≤ 33 ms | ≤ 80 ms | At 10k-row table virtualized. |
| Streaming token display latency | ≤ 50 ms per batch | ≤ 120 ms | Coalesce native token events into ≤ 30 fps paints. |
| Idle TUI memory (RSS) | ≤ 90 MB | ≤ 140 MB | One process, no embedded browser/server. |
| Plain/JSON command memory (small model metadata) | ≤ 40 MB | ≤ 70 MB | Large tensor data must be streamed/paged, not loaded wholesale. |
| Job event write overhead | ≤ 1 ms/event | ≤ 5 ms/event | Buffered append-only JSONL, fsync at checkpoints only. |
| Graceful Ctrl-C cancel to exit | ≤ 300 ms | ≤ 1 s | Forward signal, flush job record, restore terminal. |

Hard rules: TUI updates are coalesced and rate-limited (≤ 30 frames/s for
streaming data, ≤ 10 updates/s for progress); no full tensor or multi-MB file
is loaded solely to render a summary; tables over 2,000 rows use lazy/virtual
data sources; startup must not scan plugin directories beyond stat/read of
manifests; `qwan --version` and `--help` never probe native binaries on the
hot path unless `--verbose` is requested.

---

## 12. Testing-free development workflow (swarm rule)

Swarm agents are forbidden from compiling, building, running, testing,
checking, linting, or invoking git. The CLI is therefore built **static-first**:

1. **Spec first.** Implement against the eight `cli-*.md` specs, not against
   guesses. If an interface is ambiguous, read `cli-layout.md`; if still
   ambiguous, record the decision in the agent report for A01/A20 rather than
   inventing a private contract.
2. **Design by types.** Define dataclasses, `Protocol`s, `Enum`s, and
   `TypedDict`s in `core/`/contracts modules before handlers. Keep functions
   pure where possible; isolate I/O in services/adapters.
3. **Import discipline by inspection.** Check every module's import block
   against the allowed dependency list and import-direction rules. No agent may
   add an import from a forbidden library "temporarily".
4. **Hand-trace paths.** Walk the code mentally for success, empty result,
   validation error, backend missing, cancellation, non-TTY, `--json`,
   `--plain`, ASCII/16-color, and narrow terminal cases. Include these checks
   in the agent report.
5. **No execution claims.** Reports state what was written and what was
   verified by inspection only. Never write "tests pass", "builds cleanly", or
   paste fabricated command output. Performance numbers remain targets until
   integration measures them.
6. **Fixtures are data, not executed tests.** A44 may add JSON fixture files
   and a harness skeleton under `cli/src/qwan_cli/testing/` for the
   integrator's later use, but no agent runs them in this pass. Test code must
   not be imported by production modules.
7. **Integrator verification (later, outside swarm rules).** After all agents
   land, integration may install the package in a clean venv on 3.10 and a
   current Python, run plain/JSON smoke commands, launch the TUI in a pty, and
   measure the budgets in Section 11. Failures are fixed by the owning agent
   or the integrator with a recorded ownership note.

Definition of done for any CLI module: typed public surface, documented
errors, deterministic behavior, no forbidden imports, no `TODO`/placeholder,
ASCII/plain fallback path where rendered, and a report entry with owned files
and inspection notes.
