# QWAN CLI (`qwan-cli`)

Local-first command line workbench for **RBNN — Retrieval-Based Neural
Network** projects, model artifacts, and the Textual studio. QWAN's RBNN
architecture combines a tiny neural core, a live neural retrieval index,
reasoning over retrieved context, seconds-scale instant-training adapters, and
tool use — aiming for frontier-class utility on the worst consumer hardware at
hundreds to thousands of tokens per second. The CLI drives local files and
local native helpers only; it does not download models, call hosted inference,
or send telemetry.

RBNN is a new architecture class, not an LLM with retrieval bolted on. Its
long-term target is to rival and surpass the practical intelligence of the
best cloud AI systems while running entirely on a cheap local machine — no
rented intelligence, no datacenter in the loop.

## Entry points

| Entry point | Equivalent | Notes |
|---|---|---|
| `qwan ...` | `python -m qwan_cli ...` | Primary CLI; returns an integer exit code. |
| `qwan-tui ...` | `qwan studio ...` | Textual studio shorthand. |
| `python -m qwan_cli ...` | `qwan ...` | Module entry point; no double traceback/exit handling. |

Global flags: `-h`/`--help`, `-V`/`--version`, `--json`, `--plain`,
`--no-color`. `--json` and `--plain` are mutually exclusive (exit 2,
`E_FLAG_CONFLICT`). JSON and plain output work without Rich/Textual installed;
human rendering degrades to plain text when the UI dependencies are absent or
stdout is not a TTY.

## Landed source layout

The package layout that actually landed in this checkout is:

```
cli/
  pyproject.toml
  README.md
  src/
    qwan_cli/          composition shim and entry point (__init__, version, __main__, main)
    commands/          command implementations (init, compile, train, chat, inspect, doctor,
                       install, update, serve, bench, config, models, pack, studio, uninstall,
                       wizard; train/tui is the train TUI)
    design/            design tokens, themes, glyphs, widgets, layout, motion, input
    shell/             palette, toasts, splash, help, errors, completions
    studio/            graph, explorer, train, settings, shell, onboarding, views
    platform/          platform paths/terminal/environment helpers
    project/           project schema, templates, creation and lifecycle helpers
```

This differs from the placeholder tree in `docs/spec/cli-layout.md`, which
sketched feature modules under a nested `qwan_cli/` subtree. The specification
was not rewritten; see `docs/swarm/coordination.md` for the reconciliation
record. In this layout:

- Feature packages are top-level packages beside `qwan_cli` and are installed
  as implicit namespace packages by `cli/pyproject.toml`.
- `qwan_cli` is the thin composition shim: `version.py` holds the runtime
  version/schema/plugin-API constants, `__init__.py` appends `cli/src` to
  `sys.path` only when sibling feature packages are present, and `main.py`
  lazily imports and dispatches command packages.
- `platform/` shares its name with the Python standard library `platform`
  module. `qwan_cli` appends its source root rather than prepending it, but
  editable-install path hooks can still put `cli/src` early on `sys.path`.
  Internal code should not import the stdlib `platform` module by that name;
  `qwan version` uses `sys.platform`/`os.uname()` directly.

### Command wiring

`qwan_cli.main` wires every landed command package through lazy imports:

`init`/`new`, `compile`, `train`, `run`, `chat`, `inspect` (`model` and
`tensors`), `doctor`, `install`, `update`, `serve`, `bench`, `config`,
`ls`/`info`/`rm`, `models`, `pack`, `unpack`, `studio` (including `settings`,
`explorer`, `train`, `graph` subviews), `uninstall`, `version`, `help`, and
`completions`.

Aliases include `build`/`c` -> `compile`, `fit` -> `train`, `infer`/`predict`
-> `run`, `repl` -> `chat`, `i` -> `inspect`, `diag` -> `doctor`, `add` ->
`install`, `upgrade` -> `update`, `server` -> `serve`, `benchmark` -> `bench`,
`cfg` -> `config`, `list` -> `ls`, `remove`/`del` -> `rm`, `bundle` -> `pack`,
`extract` -> `unpack`, `ui`/`tui` -> `studio`, `plugin` -> `plugins`, `?` ->
`help`, and `completion` -> `completions`.

`plugins` is recognized but unavailable in this checkout: no
`commands/plugins` package landed. Invoking it reports
`E_BACKEND_UNAVAILABLE` with exit code 7 and points to
`docs/spec/cli-plugins.md`.

`inspect` requires a target (`model` or `tensors`); `inspect` with no target
prints a short usage listing. `studio` subviews route to their standalone
entry modules (`studio.settings`, `studio.explorer`, `studio.train`,
`studio.graph`).

## Development installation

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e cli
qwan --version
qwan --help
```

Runtime dependencies are limited to `rich>=13.7,<15.0` and
`textual>=1.0,<4.0`. Python 3.10 or newer is required.

Packaging metadata lives only in `cli/pyproject.toml`; there is no root
`pyproject.toml` in this checkout. `cli/src/qwan_cli/version.py` is the runtime
version authority (`2.0.0`), matching the static project version.

## Output and error behavior

- JSON envelope keys: `schema_version`, `ok`, `status`, `command`, `data`,
  `diagnostics`, `error`, and `meta` (`qwan_version`, `elapsed_ms`, `mode`,
  `profile`). JSON is written to stdout with sorted keys and
  `ensure_ascii=false`.
- Error objects carry `code`, `message`, `exit_code`, `retryable`, `hints`,
  and optional `hint`/`detail`.
- Human-mode errors render as a plain ASCII box on a TTY and as plain
  `error:`/`hint:`/`detail:` lines otherwise. Plain-mode errors are always
  line-oriented on stderr.
- Missing `textual`/`rich` imports map to `E_TUI_UNAVAILABLE` (exit 12) with
  install hints; unknown commands exit 2 with did-you-mean suggestions.

## Known deviations and limitations

- **`tomli` omitted:** `docs/spec/cli-stack.md` lists conditional
  `tomli>=2.0.1` for Python 3.10, but `cli/pyproject.toml` keeps runtime
  dependencies to Rich and Textual only. The landed config module has a
  stdlib fallback TOML reader when `tomllib`/`tomli` are unavailable.
- **Help catalog augmentation:** the landed `shell.help` catalog does not
  define `run`, `ls`, `info`, `rm`, `unpack`, or `plugins`. `qwan help`
  registers minimal metadata for those names at runtime; runtime parsers
  remain the source of truth for flags.
- **Command JSON shapes:** several command modules emit their own JSON shape
  rather than the integration envelope. `init`, `new`, `run`, `chat`, and the
  JSON-less `inspect model` path clearly reject `--json` with exit 2. `serve`
  treats `--json`/`--plain` as log-format selectors in its landed parser, and
  the dispatcher forwards the requested mode flag. `completions` rejects JSON
  except for help output.
- **Packaging/CI mismatch:** `.github/workflows/ci.yml` currently assumes a
  root `pip install -e ".[dev]"` with ruff/mypy/pytest extras, which is not
  provided by this `cli/pyproject.toml`; packaging also still carries older
  assumed package-name/Python-floor notes. Treat that workflow as unvalidated
  until packaging is reconciled.
- **Studio train import:** `studio.train.app` imports `textual.app.App` at
  module import time, so `qwan studio train` without Textual exits 12 with the
  missing-dependency hint.
- **No verification commands were run by the swarm:** this checkout was
  assembled and reviewed by inspection only. Run installation, CLI smoke
  tests, and the test suite in a real environment before release.
