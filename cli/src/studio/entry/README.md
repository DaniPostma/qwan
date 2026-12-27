# `studio.entry` — Global `qwan-studio` Entry Point

Stdlib-only entry point package invoked by the global `qwan-studio` shim
(`cli/scripts/install/shim/qwan-studio`) via `python -m studio.entry`:

```sh
qwan-studio                      # open full-screen Studio TUI
qwan-studio ./my-project         # open a project
qwan-studio --project ./my-project
qwan-studio --version | --help
qwan-studio --doctor [--json]
qwan-studio --update [--dry-run] [--yes]
qwan-studio --uninstall [--keep-state]
qwan-studio __complete --shell bash -- <words...>
```

The primary global CLI command is **`qwan`** (shim
`cli/scripts/install/shim/qwan`, invoking `python -m qwan_cli`). It exposes
`qwan --help`, `qwan --version`, `qwan doctor`, `qwan update`, `qwan
uninstall`, and all CLI subcommands; `qwan studio` opens Studio through the
main dispatcher. Both commands are installed together by the installer and
share the same payload, PATH entry, and completion setup.

## Modules

| Module | Responsibility |
|---|---|
| `cli.py` | Route dispatch (`studio`, `help`, `version`, `doctor`, `update`, `uninstall`, `__complete`), error envelopes, exit codes. |
| `parser.py` | Stdlib `argparse` wrapper, route alias/flag splitting, conflict diagnostics. |
| `projects.py` | Project path/name resolution (paths, `.qms`/`.qbin`, recents, `QWAN_PROJECT_DIRS`); completion candidates. |
| `tui.py` | Lazy full-screen TUI launch via `studio.shell`; JSON overview and plain fallback. |
| `doctor.py` | Built-in diagnostics: Python, shell/UI modules, lifecycle, completions for both commands, PATH for `qwan` and `qwan-studio`, project state. |
| `lifecycle_bridge.py` | Delegation to `studio.lifecycle` plus `qwan update`/`uninstall` and installer script fallbacks. |
| `completions.py` | Dynamic TSV completion callback and generator functions for Studio scripts; names for both command completion sets. |
| `errors.py`, `version.py` | Exit codes/error model and version resolution. |

## Behaviour notes

- Importing this package or running `--help`/`--version`/`--doctor` never
  imports Textual or Rich eagerly.
- `--project PATH` and a positional project are mutually exclusive
  (`E_FLAG_CONFLICT`, exit 2); lifecycle routes reject project arguments.
- `--doctor` exits with the first error's code (e.g. 7/14) or 0 with warnings;
  missing completions or shims are warnings unless a shim is not executable.
- Specs: `cli/docs/spec/installer-entrypoint.md`,
  `cli/docs/spec/installer-spec.md`, and companions.
