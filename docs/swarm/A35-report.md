# A35 Report — Installer Scripts (`curl | sh`)

Owner: A35 (Run 2). Paths written: `scripts/install/` and this report only.
Per swarm rules, no compile, build, run, test, check, lint, or git command was
executed; verification is by inspection only.

## Shipped files

- `scripts/install/install.sh` — canonical POSIX `sh` installer entry
  (`#!/bin/sh`), executable. Also runs under bash/zsh-POSIX mode and when piped
  to `sh`. Self-contained (no sibling files required after download).
- `scripts/install/install.bash` — bash launcher (`#!/usr/bin/env bash`,
  `set -euo pipefail`) that validates bash and executes `install.sh` under
  bash with the same arguments; canonical option/env behavior lives in
  `install.sh`.
- `scripts/install/README.md` — user/operator documentation: usage, options,
  environment overrides, rc PATH handling, release archive contract, checksum
  formats, manifest format, platform support.
- `docs/swarm/A35-report.md` — this report.

## Delivered behavior

### Platform and paths

- Detects Linux/Darwin from `uname -s` and x86_64/aarch64 from `uname -m`;
  rejects unsupported systems before making changes. `QWAN_OS`/`QWAN_ARCH`
  overrides are validated and documented for packaging/debug use.
- Defaults:
  - executables: `$HOME/.local/bin` (`--dir`, `QWAN_BIN_DIR`)
  - data/payload and manifest: `$HOME/.local/share/qwan`
    (`--data-dir`, `QWAN_DATA_DIR`)
  - config directory: `${XDG_CONFIG_HOME:-$HOME/.config}/qwan`
    (`--config-dir`, `QWAN_CONFIG_DIR`)
- Paths are expanded/normalized to absolute paths; `/` is refused as an
  install directory.

### Release fetch abstraction and checksum verification

- Release base default: `https://github.com/qwan/qwan/releases/download/vVER`
  (the assumed GitHub repository path already used by A44 repo plumbing);
  override with `--release-url` or `QWAN_RELEASE_URL` (HTTP(S), `file://`, or
  local directory). No hardcoded fake/placeholder download endpoints elsewhere.
- Archive URL: `<release-base>/qwan-VER-OS-ARCH.tar.gz`; override with
  `--artifact-url`/`QWAN_ARTIFACT_URL` (direct URL or local path) or
  `--asset`/`QWAN_ASSET_NAME`.
- Downloaders: `curl` or `wget` (auto-detected or forced via
  `QWAN_DOWNLOADER`). Local paths and `file://` URLs are supported for
  staging/offline installs.
- SHA-256 always verified before extraction (mismatch exits status 3):
  - direct digest via `--sha256` or `QWAN_SHA256`;
  - checksum file via `--checksum-url`/`QWAN_CHECKSUMS_URL`, defaulting to
    `<release-base>/SHA256SUMS` (or alongside a direct artifact URL/local path).
  - Handles standard `digest  filename`, `digest *filename`, single bare
    digest, and basic BSD `SHA256 (file) = digest` lines.
  - Tool detection: `sha256sum`, `shasum -a 256`, `openssl dgst -sha256`,
    `sha256`.
- Archive listing is checked for absolute paths and `..` traversal before
  extraction into a private `mktemp -d` directory.

### Archive contract and install/verify

- Expects executable `qwan` at archive root or `bin/qwan` (single top-level
  wrapper directory also accepted). Optional `qwan-compile` and `qwan-run` are
  installed to the bin dir when present.
- Optional payload trees `share/`, `lib/`, `libexec/`, `include/`, `python/`
  are copied under the data directory.
- Config directory is created if missing (existing contents untouched).
- Backups are taken before replacing executables, payload trees, the manifest,
  or shell rc files; a trap rolls back on failure and removes temp files.
- Verifies the installed command by executing `"$BIN_DIR/qwan" --version`
  (zero exit status and non-empty output), then reports version/output.

### Options

Implemented: `--version [VER]` (no arg prints installer/default release;
value/`--version=VER` selects target release), `--dir`, `--data-dir`,
`--config-dir`, `--release-url`, `--artifact-url`, `--asset`,
`--checksum-url`, `--sha256`, `--no-modify-path`, `--yes`/`-y` (accepted,
installer never prompts), `--dry-run`/`-n`, `--uninstall`, `--upgrade`/
`--update`, `--verbose`/`-v`, `--debug`, `--help`/`-h`.
Environment: `QWAN_VERSION`, `QWAN_RELEASE_URL`, `QWAN_ARTIFACT_URL`,
`QWAN_ASSET_NAME`, `QWAN_CHECKSUMS_URL`, `QWAN_SHA256`, `QWAN_BIN_DIR`,
`QWAN_DATA_DIR`, `QWAN_CONFIG_DIR`, `QWAN_NO_MODIFY_PATH`,
`QWAN_DOWNLOADER`, `QWAN_OS`, `QWAN_ARCH`.

- `--dry-run` prints platform, target dirs, release/checksum source, existing
  install status, PATH plan (or manifest removal plan for `--uninstall`) and
  makes no filesystem changes beyond a temp dir that is cleaned up.
- `--debug` implies verbose and enables shell tracing.

### PATH handling

- If `BIN_DIR` is already on `PATH`, no rc edit is made.
- Otherwise (unless `--no-modify-path`), writes an idempotent marked block
  (`# >>> qwan initialize >>>` … `# <<< qwan initialize <<<`) into applicable
  rc files:
  - bash: existing `~/.bashrc`, else `~/.bash_profile` on macOS if present,
    else `~/.bashrc` when `SHELL` is bash;
  - zsh: existing `~/.zshrc`, else `~/.zshrc` when `SHELL` is zsh;
  - fish: `$XDG_CONFIG_HOME/fish/config.fish` (or `~/.config/...`) if it
    exists, `fish` is installed, or `SHELL` is fish.
- Blocks guard against duplicate PATH entries and quote/escape paths for the
  target shell. Existing rc contents and symlinks are preserved by writing
  through the file after backup.
- Always prints PATH/export instructions if the bin dir is not currently on
  PATH; `--no-modify-path` forces instruction-only mode.
- `--uninstall` removes only the marked block (and deletes installer-created
  rc files only if they are left empty).

### Upgrade/update path

- Running the installer over an existing manifest backs up replaced paths,
  installs new files, updates the manifest, verifies the new command, then
  removes stale manifest-listed files/trees not present in the new manifest
  and old managed PATH blocks from rc files no longer targeted (for example
  after changing `--dir`). Reports `Upgraded X -> Y` or `Reinstalled Y`.
- On failure/verification error, restored files/manifest/rc files via backup
  rollback and created empty dirs are pruned.

### Install manifest and `--uninstall`

- Writes `$DATA_DIR/install-manifest` (tab-separated, versioned
  `# qwan-install-manifest v1`) with installer/version/platform, dirs,
  `created_config_dir`, installed `file`/`tree` entries, and `rc`/
  `rc_created` entries.
- `--uninstall` is self-contained in `install.sh` (does not require
  `scripts/uninstall/` from A38). Reads the manifest, refuses manifest paths
  outside recorded bin/data/config dirs or equal to those dirs, checks for
  `..`, removes only recorded files/trees, strips managed rc blocks, removes
  empty installer-created rc files and the manifest, and only `rmdir`s empty
  directories (never deleting non-empty user config/data). Without a manifest
  it falls back to removing known `qwan`/`qwan-compile`/`qwan-run` launchers in
  the bin dir and managed PATH blocks, leaving data/config untouched.
- `--uninstall --dry-run` is supported through the dry-run plan.

## Contracts exposed / coordination notes

- **A36/A44 release packaging:** default archive name expected by install.sh is
  `qwan-VER-OS-ARCH.tar.gz` (e.g. `qwan-2.0.0-linux-x86_64.tar.gz`) with an
  executable `qwan` (plus optional core binaries/payloads). The current
  `.github/workflows/release.yml` (A44) builds staging artifacts named
  `qwan-core-vX-...` and does not yet include the Python `qwan` executable;
  align release asset naming/layout with A36, or callers can override with
  `--asset qwan-core-v2.0.0-...` / `QWAN_ASSET_NAME` and `--release-url`.
  Checksums should be published as `SHA256SUMS` for default verification
  (or callers can pass `--sha256`/`--checksum-url`).
- **A38 uninstall:** `scripts/uninstall/` was empty at inspection time.
  `install.sh --uninstall` intentionally uses the manifest format above and
  removes only recorded paths; if A38 wants a standalone uninstaller to share
  this manifest, the format is documented in `scripts/install/README.md`.
- **Release URL provenance:** documented default repo path `qwan/qwan` matches
  A44's assumed GitHub path; override `QWAN_RELEASE_URL` for canonical remote,
  fork, mirror, or local staging.
- **Archives must not contain external AI/model runtimes**; installer only
  fetches the configured release artifacts and performs no telemetry or hosted
  AI calls.

## Open items / verification

- All verification is inspection-only per swarm rule. End-to-end checks that
  humans/CI should run after integration: `sh -n`/`bash -n`, dry-run output,
  local staging install with `QWAN_RELEASE_URL`/`QWAN_ARTIFACT_URL` +
  `QWAN_SHA256`/`SHA256SUMS`, wrong-checksum failure (exit 3), rollback on
  verification failure, PATH rc edits for bash/zsh/fish, upgrade from a prior
  manifest, and `--uninstall` cleanup.
- Final release workflow needs to publish an archive matching the installer
  default or document the required `QWAN_ASSET_NAME`/`QWAN_RELEASE_URL`
  override.
