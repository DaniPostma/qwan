# QWAN Global Shim Assets

Authoring-only assets owned by A01. Nothing here is executed, compiled, or
tested during the swarm run. See `cli/docs/spec/installer-*.md` for the full
normative specification.

## Commands

Both global commands are installed to `<prefix>/bin` by the QWAN installer:

- `qwan` — primary full CLI (`python -m qwan_cli`), routes `--help`,
  `--version`, `doctor`, `update`, `uninstall`, and every CLI subcommand.
- `qwan-studio` — Studio launcher (`python -m studio.entry`), opens the
  full-screen TUI and handles `--project`, `--version`, `--help`, `--doctor`,
  `--update`, `--uninstall`.

## Files

| Path | Purpose |
|---|---|
| `qwan`, `qwan-studio` | POSIX sh shims with payload/Python resolution and `QWAN_*` markers. |
| `qwan.ps1`, `qwan-studio.ps1` | PowerShell shims with the same resolution order. |
| `qwan.cmd`, `qwan-studio.cmd` | Windows cmd.exe wrappers. |
| `path.sh`, `path.fish`, `path.ps1` | Idempotent PATH block helpers with `# >>> qwan-studio >>>` markers. |
| `completions/*` | Static bash, zsh, fish, PowerShell completions for both commands. |
| `completions/install-completions.sh` | Copies/removes both command completions idempotently. |

## Manual use (not run in this swarm)

- Open a project directly: `qwan-studio --project ./my-project` or
  `qwan-studio ./my-project`.
- Diagnostics: `qwan-studio --doctor --json` and `qwan doctor`.
- Source the PATH helper in a shell session:
  `. cli/scripts/install/shim/path.sh && qwan_studio_path_init "$HOME/.local"`
- Preview PATH rc changes:
  `sh cli/scripts/install/shim/path.sh --shell bash --install --dry-run`
- Preview completions install:
  `sh cli/scripts/install/shim/completions/install-completions.sh --dry-run`

## Environment overrides

`QWAN_CLI_SRC` (payload `cli/src`), `QWAN_HOME`, `QWAN_PREFIX`,
`QWAN_STUDIO_PYTHON`/`QWAN_PYTHON`, `QWAN_PROJECT_DIRS`,
`QWAN_STUDIO_STATE_DIR`, `QWAN_COMPLETIONS_DIR`, `QWAN_DEBUG=1`.

## Developer checkout

Running `cli/scripts/install/shim/qwan --help` (or `qwan-studio --help`) from
a source checkout resolves `cli/src` relative to the shim; no environment
variables are required.
