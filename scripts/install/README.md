# QWAN installer scripts

Owner: A35 (`scripts/install/`). Uninstall script ownership remains with A38
(`scripts/uninstall/`); `install.sh --uninstall` is a self-contained,
manifest-driven removal helper that only touches paths recorded by this
installer (and managed PATH blocks between QWAN markers).

## Files

| File | Purpose |
| --- | --- |
| `install.sh` | Canonical POSIX `sh` installer and `--uninstall` helper. Works under `sh`, `dash`, `ash`, `bash`, or `zsh` in POSIX mode, and when piped to `sh`. |
| `install.bash` | Bash launcher that executes `install.sh` under `bash` with the same arguments. |
| `README.md` | This document: options, environment, release artifact contract, checksum and manifest formats. |

## Usage

From a checkout:

```sh
sh scripts/install/install.sh --dry-run
sh scripts/install/install.sh
bash scripts/install/install.bash --version 2.0.0
```

From a release download (the URL below is the documented default base; set
`QWAN_RELEASE_URL` for a mirror or local staging directory):

```sh
curl -fsSL "$QWAN_RELEASE_URL/install.sh" | sh
# or, if the release base is configured:
curl -fsSL "${QWAN_RELEASE_URL:-https://github.com/qwan/qwan/releases/download/v2.0.0}/install.sh" | sh
```

Defaults:

- Executable directory: `$HOME/.local/bin` (`--dir` / `QWAN_BIN_DIR`).
- Shared data/payload directory: `$HOME/.local/share/qwan`
  (`--data-dir` / `QWAN_DATA_DIR`).
- Config directory: `${XDG_CONFIG_HOME:-$HOME/.config}/qwan`
  (`--config-dir` / `QWAN_CONFIG_DIR`).
- Target release: `2.0.0` (the checkout `VERSION` when run from a checkout,
  or `--version VER` / `QWAN_VERSION`).
- Release base: `https://github.com/qwan/qwan/releases/download/vVER`
  (`--release-url` / `QWAN_RELEASE_URL`). This is the assumed GitHub
  repository path; override it for forks, mirrors, or air-gapped staging.
- Archive asset: `qwan-VER-OS-ARCH.tar.gz`, where OS is `linux` or `darwin`
  and ARCH is `x86_64` or `aarch64` (`--asset` / `QWAN_ASSET_NAME`).
- Checksum file: `<release-base>/SHA256SUMS` (`--checksum-url` /
  `QWAN_CHECKSUMS_URL`), or a direct digest via `--sha256` / `QWAN_SHA256`.

## Options

- `--version` (no value) prints the installer version and default release;
  `--version VER` or `--version=VER` selects the release version to install.
- `--dir DIR`, `--data-dir DIR`, `--config-dir DIR` override install paths.
- `--release-url URL`, `--artifact-url URL`, `--asset NAME`,
  `--checksum-url URL`, `--sha256 HEX` control release fetch and checksum
  verification.
- `--no-modify-path` skips shell rc edits and prints the `export PATH=...`
  instruction instead.
- `--yes` / `-y` accepts non-interactive operation (the installer never
  prompts; the flag is accepted for automation and package managers).
- `--dry-run` / `-n` prints the install or uninstall plan without downloading
  or modifying anything.
- `--uninstall` reads the install manifest, removes only manifest-listed files
  and payload trees inside managed directories, removes the managed PATH block
  from shell rc files, and prunes empty install directories.
- `--upgrade` / `--update` aliases the default behavior; running the installer
  over an existing manifest upgrades/reinstalls in place, backs up replaced
  paths for rollback, and removes stale files from the previous manifest after
  verification succeeds.
- `--verbose` / `-v`, `--debug`, `--help` / `-h`.

## Shell rc PATH handling

Unless `--no-modify-path` is given (or the bin directory is already on
`PATH`), the installer appends an idempotent marked block to the applicable
files:

- bash: existing `~/.bashrc`, or existing `~/.bash_profile` on macOS, else
  `~/.bashrc` when running under bash;
- zsh: existing `~/.zshrc`, else `~/.zshrc` when running under zsh;
- fish: `config/fish/config.fish` under `$XDG_CONFIG_HOME` or `~/.config` when
  it exists, when `fish` is installed, or when running under fish.

Blocks are delimited by `# >>> qwan initialize >>>` and
`# <<< qwan initialize <<<` and only prepend the install bin directory when
it is not already present. Existing rc contents are preserved.

## Release artifact contract

The downloaded `.tar.gz` must contain an executable `qwan` at archive root or
at `bin/qwan` (a single top-level directory wrapping the tree is also
accepted). Optional contents:

- `bin/qwan-compile`, `bin/qwan-run` (or root-level equivalents) installed to
  the bin directory;
- top-level `share/`, `lib/`, `libexec/`, `include/`, `python/` directories
  copied into the data directory.

Checksum handling:

- SHA-256 is always verified before extraction; mismatch exits with status 3.
- Tool detection order: `sha256sum`, `shasum -a 256`, `openssl dgst -sha256`,
  `sha256`.
- `SHA256SUMS` supports standard `digest  filename`, `digest *filename`, and
  single bare-digest lines, plus basic BSD `SHA256 (file) = digest` lines.
- Downloads use `curl` or `wget` (override with `QWAN_DOWNLOADER=curl|wget`).
  `file://` URLs and local paths are accepted for staging/offline installs.
- The archive is inspected for absolute paths and `..` traversal before
  extraction. All work occurs in a private `mktemp -d` directory with a
  cleanup/rollback trap.

After copying files, the installer runs the installed absolute path with
`--version` and requires a zero exit status and non-empty output. Replaced
files and shell rc files are backed up and restored if installation or
verification fails.

## Install manifest

Written to `$DATA_DIR/install-manifest` (tab-separated, versioned):

```text
# qwan-install-manifest v1
manifest_version	1
installer_version	1.0.0
version	2.0.0
os	linux
arch	x86_64
bin_dir	/home/user/.local/bin
data_dir	/home/user/.local/share/qwan
config_dir	/home/user/.config/qwan
created_config_dir	0
file	/home/user/.local/bin/qwan
file	/home/user/.local/bin/qwan-compile
tree	/home/user/.local/share/qwan/share
rc	/home/user/.bashrc
```

The manifest is the source of truth for `--uninstall`; removal is refused for
manifest paths outside the recorded bin/data/config directories and for
directories themselves. User config files are never deleted; only empty
directories are pruned.

## Platform

Linux and macOS on `x86_64` or `aarch64` (detected with `uname -s` and
`uname -m`; `QWAN_OS` / `QWAN_ARCH` can override for packaging tests).
Unsupported systems fail with a clear message before any changes are made.
