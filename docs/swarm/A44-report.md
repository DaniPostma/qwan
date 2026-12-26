# A44 Report — Integration Captain (Run 2 Final Integration)

Owner: A44 (Run 2 Integration Captain). No compile, build, run, test, check,
lint, or git command was executed in this pass; verification was by file
inspection only. `README.md`, `docs/spec/`, and other agents' paths were not
modified.

## Final integration summary

### Composition and entry points (A44-owned)

- `cli/src/qwan_cli/__init__.py` — lightweight package shim exposing
  `__version__`. Appends `cli/src` to `sys.path` only when sibling feature
  package directories exist and the path is not already present, keeping the
  standard library ahead of the project's `platform` package for source-tree
  execution. Documents the shadowing risk; A37's `platform/__init__.py` was
  not touched.
- `cli/src/qwan_cli/version.py` — runtime authority for `__version__`
  (`2.0.0`), `SCHEMA_VERSION` (`1.0`), `PLUGIN_API_VERSION` (`1`),
  `PACKAGE_NAME` (`qwan-cli`), and `CLI_NAME` (`qwan`).
- `cli/src/qwan_cli/__main__.py` — `python -m qwan_cli` entry point calling
  `main()` with a single `SystemExit`.
- `cli/src/qwan_cli/main.py` — stdlib-only at import time; lazy-imports all
  feature packages. Implements global option parsing, JSON/plain/human modes,
  error envelopes and ASCII boxes, command dispatch, help/version/completions
  composition, `plugins` unavailability, `main()`, and `tui_main()`.
- `cli/pyproject.toml` — setuptools `src` layout; name `qwan-cli`; version
  `2.0.0`; `requires-python >=3.10`; runtime dependencies only
  `textual>=1.0,<4.0` and `rich>=13.7,<15.0`; console scripts
  `qwan = qwan_cli.main:main` and `qwan-tui = qwan_cli.main:tui_main`; package
  discovery includes `qwan_cli*`, `design*`, `shell*`, `commands*`, `studio*`,
  `platform*`, and `project*` as namespace-aware packages. There is no root
  `pyproject.toml`.
- `cli/README.md` — entry points, actual landed layout and deviation from the
  spec placeholder tree, command wiring and aliases, development install,
  output/error behavior, and known deviations/limitations.

### Global behavior in `main.py`

- Global flags: `-h`/`--help`, `-V`/`--version`, `--json`, `--plain`,
  `--no-color`. Flags are accepted before the command and in the command's
  argument stream before `--`. `--json` and `--plain` conflict exits 2 with
  `E_FLAG_CONFLICT`.
- Bare invocation: TTY without flags dispatches `studio`; bare `--json` is a
  usage error; bare `--plain`/`--no-color` renders help. `NO_COLOR` is set
  and restored for plain/no-color invocations.
- Output modes: JSON envelope with `schema_version`, `ok`, `status`,
  `command`, `data`, `diagnostics`, `error`, `meta`, sorted keys, UTF-8
  (`ensure_ascii=false`); JSON errors go to stdout. Plain/stderr errors use
  `error:`/`hint:`/`detail:` lines. Human errors render an ASCII box on a TTY.
- Error mapping: `E_USAGE` (2) with command/flag suggestions; missing
  `textual`/`rich` -> `E_TUI_UNAVAILABLE` (12) with install hints; `plugins`
  -> `E_BACKEND_UNAVAILABLE` (7); other missing modules/runtime -> exit 1;
  `KeyboardInterrupt` -> `E_INTERRUPTED` (130); normalized `SystemExit`;
  `BrokenPipeError` -> 0.

### Packaging and ledgers

- `docs/swarm/claims.md` — Run 2 statuses reconciled to actual landed paths
  (landed/done except A43, which has no `site/` tree or report). A44 ownership
  updated to `cli/pyproject.toml`, `cli/README.md`, and
  `cli/src/qwan_cli/{__init__,version,__main__,main}.py`. Records the layout
  deviation and platform/namespace note.
- `docs/swarm/coordination.md` — stack gate marked cleared; C1/C2/C3/C9
  resolved; C11–C14 added (layout deviation, platform shadowing, CI/packaging
  mismatch, landed-vs-spec command gaps); full Run 2 integration
  reconciliation section added before `## Notes`.
- Prior Run 2 plumbing remains in place: root docs (`CHANGELOG.md`,
  `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `SUPPORT.md`,
  `ROADMAP.md`), `.editorconfig`, `.github/` templates/workflows/labels, and
  `docs/swarm/labels.md`.

## Landed layout deviation (documented, spec untouched)

Actual top-level implicit namespace packages under `cli/src/` are `design`,
`shell`, `commands` (including `commands/inspect`, `commands/wizard`,
`commands/train/tui`), `studio`, and `platform`, plus the newly discovered
`project` package. This differs from the nested `qwan_cli/` placeholder tree
sketched in `docs/spec/cli-layout.md`. `qwan_cli` is only the composition shim
and entry package. The deviation is recorded in
`docs/swarm/coordination.md`; `docs/spec/` was not rewritten.

## Wired command map

| Command / alias | Wiring in `main.py` | Notes |
|---|---|---|
| `init`, `new` | `commands.init.cli.main([invoked, ...])` | Subcommand parser accepts both names. `--json` rejected with `E_USAGE`; plain injects `--non-interactive`. |
| `compile` (`build`, `c`) | `commands.compile.cli.main(tokens)` | Injects `--json` or `--no-tui` when applicable. |
| `train` (`fit`) | `commands.train.cli.main(tokens)` | Injects `--json`, or `--no-tui` plus `--log-format plain`. |
| `run` (`infer`, `predict`) | `commands.chat.cli.run_main(tokens, prog=...)` | `--json` rejected; plain injects `--plain --no-color`. |
| `chat` (`repl`) | `commands.chat.cli.chat_main(tokens, prog=...)` | Same mode handling as `run`. |
| `inspect` | `inspect model` -> `commands.inspect.model.main`; `inspect tensors` -> `commands.inspect.tensors.cli.main` | No target prints usage (stderr, exit 2) or JSON usage error; help routes through the help registry; `model --json` rejected; `tensors` accepts `--json`. |
| `doctor` (`diag`) | `commands.doctor.cli.main(tokens)` | Injects `--json`, `--plain --no-color`, or `--no-color`. |
| `install` (`add`) | `commands.install.cli.main(tokens)` | Injects `--json` and/or `--no-color`. |
| `update` (`upgrade`) | `commands.update.cli.main(tokens)` | Injects `--json` or `--plain`. |
| `serve` (`server`) | `commands.serve.cli.main(tokens)` | Injects `--json` or `--plain` (landed parser treats them as log-format selectors). |
| `bench` (`benchmark`) | `commands.bench.cli.main([subcommand, ...])` | Known subcommands: `run`, `compare`, `history`, `export`, `suites`; injects `--format json`/`--format plain`; missing/unknown subcommand with `--json` is a JSON usage error. |
| `config` (`cfg`) | `commands.config.cli.main(tokens)` | Injects `--json` or `--plain --no-color`; landed parser requires a subcommand. |
| `ls` (`list`), `info`, `rm` (`remove`, `del`) | `models_cli.main([canonical, *tokens])` | Prepends the models subcommand name; injects `--json`/`--no-color`; `--plain` mapped to `--no-color`. |
| `models` | `commands.models.cli.main(tokens, prog=...)` | Full subcommand surface, same mode flag injection. |
| `pack` (`bundle`) | `commands.pack.cli.pack_main([subcommand, ...])` | Recognizes `create`, `list`/`ls`, `inspect`, `verify`/`check`, `view`/`show`, `extract`, `sign`; defaults missing subcommand to `create`; injects `--json` and, for `create`/`view`/`show`, `--plain`. |
| `unpack` (`extract`) | `commands.pack.cli.unpack_main(tokens)` | Injects `--json`. |
| `studio` (`ui`, `tui`) | `commands.studio.cli.main(tokens)` | Plain maps to `--plain --no-tui`; JSON passes `--json`. Subviews `settings`, `explorer`, `train`, `graph` route to `studio.settings.app.main`, `studio.explorer.cli.main`, `studio.train.app.main`, `studio.graph.__main__.main`; subview help routes through the help registry (avoids eager Textual import for help). |
| `uninstall` | `commands.uninstall.cli.main(tokens)` | Injects `--json`. |
| `help` (`?`) | `_do_help` using `shell.help` registry/exporters | Supports overview, command/topic targets, `--all`, `--topics`, `--width`, `--format` (`rich`, `plain`, `markdown`, `html`, `roff` aliases), JSON structured pages; augments missing catalog pages (`run`, `ls`, `info`, `rm`, `unpack`, `plugins`) at runtime; normalizes aliases; unknown target exits 2 with suggestions; fallback text/JSON if the help package cannot import. |
| `version` | `_do_version` (stdlib-only) | Runtime/package/schema/plugin-API versions, Python, OS (`os.uname`/`sys.platform`), terminal tier, Rich/Textual availability, optional `--native` binary probe; JSON envelope; human text includes `2.0.0`; avoids importing `platform`. |
| `completions` (`completion`) | `shell.complete.installer.run_completions_command` via adapter | Adapts direct shell names (`bash`, `sh`, `bourn`, `bourne`, `zsh`, `fish`, `powershell`, `pwsh`, `ps`, `ps1`) to `script`; `--install` maps to `init`; normalizes shell aliases; rejects `--json` except help. |
| `plugins` (`plugin`) | Recognized; handler raises `E_BACKEND_UNAVAILABLE` (7) | No plugin backend package landed. `plugins --help` returns the registered help page; other invocations explain the missing backend and point at `docs/spec/cli-plugins.md`. |

`tui_main` prepends `studio` to its arguments and delegates to `main`.

## Known risks and gaps

1. **Layout deviation**: top-level feature packages under `cli/src/` plus the
   unplanned `project` package differ from the spec placeholder tree. The spec
   was intentionally left untouched; packaging and docs record the actual
   layout.
2. **`platform` shadowing**: `cli/src/platform/__init__.py` shares the stdlib
   module name. `qwan_cli` appends `cli/src` and `qwan version` avoids stdlib
   `platform`, but editable-install path hooks could still put `cli/src`
   before stdlib; internal code must not rely on `import platform` returning
   the stdlib module.
3. **No plugin backend**: `qwan plugins` is recognized but unavailable (exit
   7). Plugin loading/lifecycle UI is absent.
4. **JSON envelope not uniform across commands**: adapters inject `--json`
   where landed parsers accept it, but several command modules emit their own
   JSON shape or reject JSON (`init`/`new`, `run`, `chat`, `inspect model`,
   `completions`). `serve` uses `--json`/`--plain` as log-format aliases.
   Underlying argparse failures can exit via `SystemExit` after writing text
   to stderr rather than through the integration JSON error envelope.
5. **Mode-flag gaps**: landed parsers lack some `--plain`/`--no-color` flags
   (`inspect tensors`, `unpack`, `models`, etc.); the adapter mitigates where
   possible (`NO_COLOR` environment for plain/no-color, mapped flags) and
   documents the rest.
6. **Studio train eager import**: `studio.train.app` imports `textual.app.App`
   at module import time. Non-help `qwan studio train` without Textual exits
   12 with an install hint; help is routed through `shell.help` to avoid the
   import.
7. **`tomli` omission**: the stack spec lists conditional `tomli` for Python
   3.10, but `cli/pyproject.toml` keeps runtime dependencies to Rich and
   Textual only. The landed config TOML helper falls back to a stdlib subset
   parser when `tomllib`/`tomli` are absent.
8. **Help catalog gaps**: `shell.help` lacks pages/aliases for several landed
   commands; `main.py` registers minimal specs for `run`, `ls`, `info`, `rm`,
   `unpack`, and `plugins` at runtime. Runtime command parsers remain the
   source of truth for flags.
9. **CI and packaging mismatch (C13)**: `.github/workflows/ci.yml` assumes a
   root `pip install -e ".[dev]"` with ruff/mypy/pytest extras, but no root
   `pyproject.toml` exists and `cli/pyproject.toml` defines no dev extras.
   `packaging/README.md` still assumes package name `qwan`, Python 3.11+, and
   root metadata. The workflow/release YAML and packaging assets are
   unexecuted and need human reconciliation.
10. **Missing A43 site**: no `site/` tree or `docs/swarm/A43-report.md` exists
    in the checkout; claims mark A43 not landed.
11. **No execution verification**: nothing was installed, imported, compiled,
    tested, linted, or built during the swarm pass. All wiring above is from
    inspection against the landed module APIs.

## QA handoff

QA/release should run the following in a real environment (not by the swarm):

1. Create a clean venv on Python 3.10 and 3.11+; run
   `python -m pip install -e cli`; verify `qwan --version`, `qwan version
   --json --native`, `qwan-tui --help`, `python -m qwan_cli --help`.
2. Smoke every wired command and alias with `--help`; then run `qwan help`,
   `qwan help --all`, `qwan help --topics`, `qwan help help --json`,
   `qwan help studio settings --json`, and representative `--format` exports.
3. Verify global parsing: `--json --plain` conflict -> exit 2
   `E_FLAG_CONFLICT`; unknown command/option -> exit 2 `E_USAGE` with
   suggestions; bare `--json` error; bare `--plain` help; bare TTY launch
   routes to studio; unknown `help` target suggestions.
4. Exercise `qwan plugins` (expect exit 7 `E_BACKEND_UNAVAILABLE`, JSON and
   human), `qwan plugins --help`, `qwan inspect` with no target, and
   `qwan inspect model --help` / `qwan inspect tensors --help`.
5. Test missing-dependency behavior by uninstalling `textual`/`rich` from a
   throwaway venv where possible: confirm `qwan --help`/`version`/JSON paths
   still work and UI-requiring commands report `E_TUI_UNAVAILABLE` (12) with
   hints instead of tracebacks.
6. Run `python -m pytest`/ruff/mypy per each package's own tooling and
   reconcile `.github/workflows/ci.yml` and `packaging/` metadata (C13) with
   `cli/pyproject.toml` (Python floor, package discovery, dev extras, CI
   install path). Validate workflow/issue-form YAML with a YAML parser.
7. Check editable-install import behavior for `platform` shadowing and run
   end-to-end command tests (init/compile/train/chat/inspect/doctor/config/
   models/pack/studio/bench/serve/update/install/uninstall/completions) in a
   temporary workspace.
8. Confirm ignored local artifacts (`cli/session.qstate.weights`,
   `cli/src/.qwan/`, `cli/.qwan/`, `.pytest_cache/`) remain untracked and no
   build/test artifacts are committed; sweep for external AI references and
   leftover placeholders. Confirm the missing A43 `site/` decision is recorded
   before release.
