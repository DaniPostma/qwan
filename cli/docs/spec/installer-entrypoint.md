# Global `qwan` & `qwan-studio` Shim & Entrypoint Specification

**Owner:** A01  
**Status:** published  
**Companion to:** [`installer-spec.md`](installer-spec.md)

## 1. Shim files

| File | Platform | Role |
|---|---|---|
| `cli/scripts/install/shim/qwan` | POSIX sh (Linux/macOS/WSL/FreeBSD) | Primary CLI shim: resolves payload, selects Python 3.10+, execs `python -m qwan_cli`. |
| `cli/scripts/install/shim/qwan.ps1` | PowerShell 5+/7 (Windows/POSIX) | PowerShell primary CLI shim, invokes `python -m qwan_cli`. |
| `cli/scripts/install/shim/qwan.cmd` | cmd.exe (Windows) | Thin batch wrapper delegating to `qwan.ps1` or Python. |
| `cli/scripts/install/shim/qwan-studio` | POSIX sh (Linux/macOS/WSL/FreeBSD) | Studio TUI shim: resolves payload, selects Python 3.10+, execs `python -m studio.entry`. |
| `cli/scripts/install/shim/qwan-studio.ps1` | PowerShell 5+/7 (Windows/POSIX) | Same resolution in PowerShell, invokes `python -m studio.entry`. |
| `cli/scripts/install/shim/qwan-studio.cmd` | cmd.exe (Windows) | Thin batch wrapper delegating to `qwan-studio.ps1` or Python. |
| `cli/scripts/install/shim/path.sh` | sh/bash/zsh | Idempotent PATH block helper (`--install/--remove/--check/--print/--dry-run`). |
| `cli/scripts/install/shim/path.fish` | fish | Sourceable PATH helper and rc install/remove. |
| `cli/scripts/install/shim/path.ps1` | PowerShell | Profile PATH block helper. |
| `cli/scripts/install/shim/completions/*` | four shells | Static completion scripts (see `installer-completions.md`). |
| `cli/scripts/install/shim/install-completions.sh` | POSIX sh | Copies/removes completions idempotently. |

Installed `qwan` shim contains marker comment
`# QWAN_SHIM (managed by qwan installer)`; the `qwan-studio` shim contains
`# QWAN_STUDIO_SHIM (managed by qwan installer)` (PowerShell uses the same
marker text in comments). The installer uses these markers so upgrade and
uninstall can identify its files and refuse to overwrite unrelated binaries.

## 2. POSIX shim resolution

Both `qwan` and `qwan-studio` are POSIX `sh` scripts (`#!/bin/sh`, `set -eu`)
that MUST work when invoked through any symlink or copied into `<prefix>/bin`.
Each shim differs only in its marker and module target: `qwan` execs
`python -m qwan_cli "$@"` (primary full CLI), while `qwan-studio` execs
`python -m studio.entry "$@"` (Studio TUI entry).

Resolution order for the payload (`CLI_SRC`):

1. `$QWAN_CLI_SRC` if set and contains `studio/entry/__init__.py`;
2. `$QWAN_HOME/cli/src` (source/dev override) if valid;
3. `<shim-real-dir>/../share/qwan/current/cli/src` — installed layout when
   shim is `<prefix>/bin/qwan-studio` (also check
   `<shim-real-dir>/../lib/qwan/current/cli/src` for legacy FHS);
4. if `$QWAN_PREFIX` is set: `$QWAN_PREFIX/share/qwan/current/cli/src`;
5. source checkout relative to the shim script:
   `<shim-real-dir>/../../../src` (from
   `cli/scripts/install/shim/qwan-studio` to `cli/src`);
6. an already-importable `studio.entry` on `PYTHONPATH` (no path override).

The shim resolves its own real path portably: a `readlink` loop tolerating
symlinks (up to 40 iterations) with `CDPATH= cd -- "$(dirname -- "$path")"`
fallback; `readlink -f` is not assumed (absent on older macOS). If resolution
fails, the shim emits a clear error and exit 4 (`E_PAYLOAD_NOT_FOUND`) rather
than a shell traceback.

If no payload is found:

```
qwan: cannot locate QWAN payload (set QWAN_CLI_SRC or reinstall)
  hint: reinstall with the QWAN installer, or set QWAN_CLI_SRC to cli/src
```

(`qwan-studio` prints the same with its own name.)

Exit code 4.

## 3. Python selection

Order:

1. `$QWAN_STUDIO_PYTHON` (also honors `$QWAN_PYTHON` as installer alias);
2. `<prefix>/share/qwan/current/venv/bin/python3` or `<prefix>/share/qwan/venv/bin/python3`
   if the payload bundles a prebuilt venv (Windows `venv\Scripts\python.exe`);
3. `python3` on `PATH`;
4. `python` on `PATH` only if `python3` is absent and its major/minor is ≥3.10.

The shim does not compile or install anything. When the chosen interpreter is
older than 3.10, the shim exits 14 with a hint to install Python 3.10+ or
reinstall with `--python`. If no interpreter exists, exit 7 or 14 with
`E_NO_PYTHON` and install hint. Checking version is done with a short
`"$python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)'`
invocation (no files written; `PYTHONDONTWRITEBYTECODE=1` set for probes).

Execution:

```sh
PYTHONDONTWRITEBYTECODE="${PYTHONDONTWRITEBYTECODE-}"
PYTHONPATH="$CLI_SRC${CLI_VENDOR:+:$CLI_VENDOR}${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONPATH
exec "$python" -m qwan_cli "$@"          # qwan shim
exec "$python" -m studio.entry "$@"      # qwan-studio shim
```

If the payload contains `cli/vendor` (prebuilt bundled dependencies), it is
prepended after `cli/src` so Rich/Textual resolve from the payload. `exec`
preserves signals and exit codes; the shim adds no extra wrapper process.

## 4. PowerShell / cmd shims

`qwan.ps1` and `qwan-studio.ps1` mirror the resolution order using
`$env:QWAN_CLI_SRC`, `$env:QWAN_HOME`,
`$PSScriptRoot\..\share\qwan\current\cli\src` (and `current.txt` fallback),
`$env:QWAN_PREFIX`, and source checkout `$PSScriptRoot\..\..\..\src`; Python
selected from `$env:QWAN_STUDIO_PYTHON`/`$env:QWAN_PYTHON`, bundled
`venv\Scripts\python.exe`, `py -3`, `python`. Each sets `$env:PYTHONPATH`
for the child process only and invokes `& $python -m studio.entry @args`
(`qwan.ps1` uses `-m qwan_cli`); it preserves `$LASTEXITCODE` and exits with
it. `qwan.cmd`/`qwan-studio.cmd` try bundled Python, `py -3`, `python`, then
delegate to their PowerShell shim if present, passing all arguments (`%*`)
and exit code unchanged.

## 5. Entrypoint routes for `qwan` (primary CLI)

The `qwan` shim launches `python -m qwan_cli`, the full CLI documented in
`cli/README.md`. Global command coverage:

| Shape | Behavior |
|---|---|
| `qwan --help`, `qwan -h` | CLI help catalog/usage; exit 0. |
| `qwan --version`, `qwan -V` | Prints runtime version (`2.0.0`) and metadata; `--json` supported. |
| `qwan doctor` / `qwan diag` | Full CLI diagnostics (install, config, toolchain); supports `--json`/`--plain`. |
| `qwan update` / `qwan upgrade` | Self-update through CLI update command (dry-run/flags per update docs); delegates to installer payload/manifest flow. |
| `qwan uninstall` | Uninstalls CLI/global commands; delegates to installer/lifecycle removing both `qwan` and `qwan-studio`. |
| `qwan install ...` | Project/dependency install flow (distinct from installing the CLI itself). |
| `qwan studio ...` / `qwan tui` | Opens Studio through the CLI dispatcher. |
| `qwan init`, `compile`, `train`, `run`, `chat`, `inspect`, `serve`, `bench`, `config`, `models`, `pack`, `unpack`, `completions`, ... | All existing CLI commands and aliases remain unchanged. |

`qwan` inherits the CLI's exit-code/JSON/human error behavior from
`cli/src/qwan_cli/main.py` (including `E_TUI_UNAVAILABLE` exit 12 when UI
pairs are missing for TUI commands). Installer-side health checks (`qwan
--doctor`) should surface missing shims/completions/PATH for both commands.
`qwan completions` continues to generate completion scripts; the installer's
static `qwan.*` scripts match that format and call `qwan completions
__complete`.

## 6. Entrypoint routes for `qwan-studio`

Implemented in `cli/src/studio/entry/` (stdlib-only at import time; Textual
and Rich imported lazily only when opening the full-screen TUI).

### 6.1 Argument parsing

- Route aliases as first token: `help`, `version`, `doctor`, `update`,
  `uninstall`.
- Route flags anywhere before `--`: `--help`/`-h`, `--version`/`-V`,
  `--doctor`, `--update`, `--uninstall`.
- `--project PATH`/`-p PATH` (or `--project=PATH`) selects a project; a
  single positional PROJECT is also accepted; combining both is
  `E_FLAG_CONFLICT` exit 2.
- Lifecycle routes split argv at the route token: tokens after
  `--doctor`/`--update`/`--uninstall` pass unchanged to the lifecycle handler
  (except `--doctor` also recognizes `--json` and `--project/-p`). This
  permits `--update --channel beta --dry-run`.
- Conflicting route flags (`--doctor --update`, `--help --version`), unknown
  arguments, and `--plain`+`--rich`/`--json` conflicts exit 2 with
  `E_FLAG_CONFLICT`/`E_USAGE`.
- `--json` implies non-interactive overview for the studio route; `--plain`,
  `--rich`, `--no-tui`/`--overview`, `--no-color`, `--ascii`, `--theme`,
  `--model`, `--screen`, `--keys`, `--no-onboarding` are forwarded to the
  Studio shell.

### 6.2 Route behaviour

| Route | Behaviour |
|---|---|
| `studio` (default) | Resolve project if provided; launch full-screen TUI via `studio.shell.cli.main` with `--project`, `--model`, `--theme`, etc. When stdin/stdout is not a TTY, Textual/Rich/shell is missing, or `--plain`/`--no-tui`/`--json` is given, render a one-shot frame/overview/fallback instead. Never emits a raw Python traceback (unless `QWAN_DEBUG=1`). |
| `--project PATH` / `PROJECT` | Resolution order: explicit path (`./`, `../`, `~/`, `/`, contains separator), existing file/dir, recent-project name from Studio state, bare name in `QWAN_PROJECT_DIRS` and cwd matching project marker/name. Model files `.qms`/`.qbin` resolve to parent directory + model selection. Missing path exits 4 `E_PROJECT_NOT_FOUND`; non-directory path exits 4 `E_PROJECT_NOT_A_DIRECTORY`. No project mutation. |
| `--version` | `qwan-studio <version>` on stdout exit 0; `--json` emits envelope `command: "qwan-studio version"` with `version` and `python`. Version precedence: `QWAN_STUDIO_VERSION`, `qwan_cli.version.__version__`, repo `VERSION`, installed metadata, fallback `2.0.0`. |
| `--help` | Parser help printed to stdout exit 0, listing routes, options, env vars, exit codes. |
| `--doctor` | Delegates to `studio.lifecycle` if it exposes a handler; otherwise built-in stdlib checks: Python ≥3.10, entry version, `studio.shell` importability, Textual/Rich availability (warnings), `qwan_cli` and lifecycle importability, completion scripts presence, `qwan-studio` on PATH/executable, and project config/model presence when a project is resolved. Text output has `[ok]/[warn]/[fail]` lines and summary; `--json` emits envelope with `checks[]` and `project`. Exit code is first error's code (e.g. 7/14), 0 with warnings. |
| `--update` | Delegate to `studio.lifecycle` update handler (supports `run_action`, `dispatch`, `handle_action`, `update`, `run_update`); else run `qwan update <args>`; else locate installer `install.sh` (`QWAN_INSTALLER`, `QWAN_REPO_ROOT`, repo root, `QWAN_DATA_DIR`) and run `sh install.sh --update <args>`. Missing backend exits 7 with hints. `QWAN_STUDIO_TIMEOUT` bounds subprocess runtime (timeout -> exit 9). |
| `--uninstall` | Delegate to lifecycle uninstall; else `qwan uninstall`; else `scripts/uninstall/uninstall.sh`; else `install.sh --uninstall`. Preserves project/config per lifecycle spec; missing backend exits 7 with hints. |

Lifecycle delegation maps handlers by inspecting their signatures and passing
any accepted subset of `request`, `action`, `project`, `argv`, `args`,
`options`, `json_mode`, `interactive`, `dry_run`, `stream`, `out`, `err`.
Return values `None`, `int`, `bool`, object with `exit_code`/`ok`, or
`(exit_code, message)` are normalized. `NotImplementedError`/missing module
falls through to the fallback chain.

### 6.3 TUI launch

`launch_studio` builds shell tokens:

```
--project <resolved path> --model <spec> --theme <name> [--plain|--rich]
[--no-color] [--ascii] [--screen <name>] [--keys <keys>] [--no-onboarding]
```

`--no-tui`/`--overview` without `--rich` maps to shell `--plain` (one-shot
frame); `--json` emits the entry overview envelope without importing UI code.
The TUI path calls `studio.shell.cli.main`, which opens the full-screen
Textual app on a TTY and degrades to Rich/plain snapshots otherwise. Any
exception in the UI path is caught and rendered as the plain fallback unless
`QWAN_DEBUG=1`; `KeyboardInterrupt` maps to exit 130 `E_INTERRUPTED`.
`QWAN_STUDIO_TIMEOUT` applies to lifecycle subprocesses, not to the
interactive TUI.

## 7. JSON envelopes and errors

Success envelopes use the QWAN CLI shape:

```json
{"schema_version":"1.0","ok":true,"status":"ok","command":"qwan-studio version","data":{...},"diagnostics":[],"error":null}
```

Errors emit the same envelope with `ok:false`, `status:"error"`, and
`error:{code,message,exit_code,hints?,detail?}` on stdout when `--json` was
requested (anywhere before `--` or before a lifecycle route); otherwise
stderr line `qwan-studio: error [CODE]: message` plus indented `hint:` lines.
Exit codes: 0 OK, 1 failed/internal, 2 usage/conflict, 3 config, 4 not found,
5 conflict/locked, 6 permission, 7 backend/lifecycle missing, 8 integrity,
9 cancelled/timeout, 12 TUI unavailable, 14 platform/Python, 130 interrupted.
`QWAN_DEBUG=1` adds tracebacks/detail.

## 8. Environment variables

| Variable | Consumer | Effect |
|---|---|---|
| `QWAN_CLI_SRC` | shim | Explicit `cli/src` payload directory. |
| `QWAN_HOME` | shim | Source/install home containing `cli/src`. |
| `QWAN_PREFIX` | shim/PATH | Install prefix for payload discovery. |
| `QWAN_STUDIO_PYTHON`, `QWAN_PYTHON` | shim | Python 3.10+ interpreter. |
| `QWAN_STUDIO_VERSION` | version | Force reported version (diagnostics/dev only). |
| `QWAN_PROJECT_DIRS` | project resolution/completions | `os.pathsep`-separated extra project search roots. |
| `QWAN_STUDIO_STATE_DIR` | projects/completions | Override Studio shell state directory. |
| `QWAN_COMPLETIONS_DIR` | doctor | Explicit completion directory to check. |
| `QWAN_DATA_DIR`, `QWAN_STATE_DIR` | doctor/lifecycle | XDG overrides shared with installer. |
| `QWAN_INSTALLER`, `QWAN_UNINSTALLER`, `QWAN_REPO_ROOT` | lifecycle fallback | Explicit script paths. |
| `QWAN_STUDIO_TIMEOUT` | lifecycle subprocess | Timeout seconds. |
| `QWAN_DEBUG` | errors/doctor | Tracebacks and detailed error output. |
| `NO_COLOR`, `TERM=dumb` | shell rendering | Disable color. |

## 9. `python -m qwan_cli`, `python -m studio.entry`, and console scripts

`python -m qwan_cli` runs the primary CLI and raises `SystemExit(code)`.
`python -m studio.entry` executes `studio.entry.__main__` -> `cli.main()`
and raises `SystemExit(code)`. `studio.entry.main(argv)` accepts an explicit
argument list and returns an int for embedding/tests. The global `qwan` shim
execs `python -m qwan_cli`; the `qwan-studio` shim execs
`python -m studio.entry`. No setuptools console script is required for the
global commands (packaging may also expose `qwan`/`qwan-tui`).
