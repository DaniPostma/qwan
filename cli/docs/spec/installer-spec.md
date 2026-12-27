# QWAN Installer & Global Command Spec

**Owner:** A01  
**Status:** published  
**Path:** `cli/docs/spec/installer-spec.md`  
**Scope:** All installer + `qwan-studio` global command wiring lives inside `cli/`. Scripts are written but **never run** in this run.

## 0. Normative language and document map

The key words **MUST**, **MUST NOT**, **SHOULD**, and **MAY** are used as in
RFC 2119. Every installer surface is **prebuilt and downloaded**; the
installer **MUST NOT** compile Python, C, Rust, or native extensions on the
user's machine (`installer-artifacts.md` §3). Scripts are authoring-only in
this run: they are never executed, compiled, tested, checked, or linted by the
swarm.

This master document is split into focused companion specifications. Each
companion is normative for its area; this file is the index and contract
summary.

| Document | Area |
|---|---|
| [`installer-layout.md`](installer-layout.md) | Prefix resolution, install tree, runtime/config/state locations, manifest, ownership rules. |
| [`installer-path.md`](installer-path.md) | PATH integration algorithm, rc-file markers, shell coverage, `--no-path`. |
| [`installer-artifacts.md`](installer-artifacts.md) | Prebuilt tarball naming/layout, release manifest, no-compile rule. |
| [`installer-security.md`](installer-security.md) | SHA-256 checksum and OpenPGP signature verification, bypass policy, extraction safety. |
| [`installer-lifecycle.md`](installer-lifecycle.md) | Fresh install, idempotent reinstall, upgrade, rollback, uninstall, locking. |
| [`installer-platforms.md`](installer-platforms.md) | Linux/macOS/WSL/Windows platform and architecture matrix, detection, fallbacks. |
| [`installer-curl-sh.md`](installer-curl-sh.md) | `curl | sh` entry flow, flags, environment variables, exit codes, failure handling. |
| [`installer-completions.md`](installer-completions.md) | bash/zsh/fish/PowerShell completions, install locations, dynamic callback protocol. |
| [`installer-entrypoint.md`](installer-entrypoint.md) | Global `qwan` and `qwan-studio` shim resolution and CLI/TUI route semantics. |
| [`installer-ux.md`](installer-ux.md) | Brew/rustup-style installer UX: banner, progress, colors, summary card, quiet/CI modes. |

## 1. Layout summary

Two global commands are installed together: **`qwan`** (primary full CLI) and
**`qwan-studio`** (full-screen Studio TUI launcher).

```
<prefix>/bin/qwan                            # executable shim for full CLI (primary command)
<prefix>/bin/qwan-studio                     # executable shim for Studio TUI
<prefix>/share/qwan/versions/<version>/      # immutable extracted release payload
<prefix>/share/qwan/current -> versions/<v>  # atomic active-release symlink (POSIX)
<prefix>/share/qwan/install.json             # installer state/manifest (written atomically)
<prefix>/share/qwan/completions/             # fallback copy of static completion scripts
```

Default `<prefix>` is `~/.local` for normal users and `/usr/local` when running
as root. `--prefix <path>` overrides both. Per-user runtime locations follow
XDG on POSIX and `%LOCALAPPDATA%` on Windows; see `installer-layout.md`.

Per-user config (`~/.config/qwan/studio.toml`, optional system
`/etc/qwan/qwan.conf`) and state (`~/.local/state/qwan/`) are **outside**
`<prefix>/share/qwan/versions` and are never overwritten by upgrades. Full
tree, permissions and ownership are specified in `installer-layout.md`.

## 2. PATH summary

- Preferred binary directories, in probe order: `~/.local/bin`, `~/.bin`,
  `/usr/local/bin`; `<prefix>/bin` is authoritative for the installed shims
  (`qwan` and `qwan-studio`). One PATH entry exposes both commands.
- PATH modification is **opt-in per shell rc file** and is always enclosed in
  markers `# >>> qwan-studio >>>` / `# <<< qwan-studio <<<` so that reruns
  replace rather than duplicate lines.
- Supported shells: bash (`~/.bashrc`, `~/.profile`), zsh (`~/.zshrc`,
  `~/.zprofile`), fish (`~/.config/fish/config.fish`), and PowerShell
  (`$PROFILE`). WSL treats the Linux side as Linux and optionally warns that
  Windows interop paths are not modified.
- `--no-path` skips every rc-file write. Existing rc files are backed up once
  before first edit. The exact awk/sh idempotent algorithm is in
  `installer-path.md`.

## 3. Prebuilt artifact summary

- One compressed tarball per release and target:
  `qwan-studio-<version>-<os>-<arch>.tar.gz` (plus `.zip` for Windows tier 2).
- `<os>` ∈ `linux`, `darwin`, `windows`, `freebsd`; `<arch>` ∈ `amd64`,
  `arm64` (mapping from `uname -m`/`PROCESSOR_ARCHITECTURE` in
  `installer-platforms.md`).
- Tarball root contains `qwan` and `qwan-studio` shims (plus `.ps1`/`.cmd`),
  `cli/src/` Python source tree (or bundled frozen launcher), `VERSION`,
  `manifest.json`, `LICENSE`, `README.md`.
  It MUST contain all runtime assets; installation MUST NOT invoke a compiler.
- Integrity: detached `SHA-256` file `*.tar.gz.sha256` and detached GPG
  signature `*.tar.gz.sig` over the tarball, plus the same digest in
  `SHA256SUMS` and `manifest.json`. Verification is mandatory; signature is
  verified when `gpg` is available and fails closed on a present-but-invalid
  signature. Details in `installer-artifacts.md`.

## 4. Platform summary

| OS | Arch | Tier | Installer path |
|---|---|---|---|
| Linux (glibc) | amd64 | 1 | `install.sh` / `curl \| sh` |
| Linux (glibc) | arm64 | 1 | `install.sh` / `curl \| sh` |
| Linux (musl) | amd64/arm64 | 2 | `install.sh`, explicit `--libc musl` |
| macOS (darwin) | amd64 | 1 | `install.sh` / `curl \| sh` |
| macOS (darwin) | arm64 | 1 | `install.sh` / `curl \| sh` |
| WSL2 (Linux distro) | amd64/arm64 | 1 (as Linux) | `curl \| sh` inside WSL |
| Windows native | amd64 | 2 | `install.ps1` fallback |
| FreeBSD | amd64 | 2 | `install.sh` best-effort |

Exact detection, libc probing, unsupported-platform behaviour and WSL rules
are in `installer-platforms.md`.

## 5. `curl | sh` summary

```sh
curl -fsSL https://raw.githubusercontent.com/DaniPostma/qwan/main/cli/scripts/install/install.sh | sh
```

Release artifacts are fetched from GitHub Releases
(`https://github.com/DaniPostma/qwan/releases`); the installer source of truth
is `cli/scripts/install/install.sh` on `main`. The `qwan.dev` vanity URL MAY
redirect to the same script but is not required.

- POSIX `sh` compatible; no bashisms in the bootstrap path.
- `curl | sh` supports arguments through `sh -s -- <flags>`; all documented
  flags and environment overrides are in `installer-curl-sh.md`.
- Verifies SHA-256 before extracting, verifies signature when available,
  extracts to a temporary directory under the prefix, then atomically swaps
  the `current` link and shim.
- Installs completions for bash, zsh, fish, PowerShell when the target shell
  config directory exists or `--completions` is requested; `--no-completions`
  skips them.
- `--dry-run`, `--force`, `--version`, `--prefix`, `--no-path`,
  `--uninstall`, `--keep-state`, `--channel` and `--yes` are supported.
- Prints a brew/rustup-style summary card with installed version and hints
  for `qwan --help`, `qwan init`, and `qwan-studio` on success (see
  `installer-ux.md`).
- Exit codes follow the QWAN CLI contract: 0 ok, 1 generic, 2 usage, 3 config,
  4 not found, 5 conflict, 6 permission, 7 backend, 8 integrity, 9 cancelled,
  10 transport, 11 partial, 14 platform.

## 6. Global command summary (`qwan` + `qwan-studio`)

Two shims live in `cli/scripts/install/shim/`:

- **`qwan`** — primary global command; delegates to `qwan_cli.main` via
  `python -m qwan_cli` and exposes the complete CLI (`init`, `compile`,
  `train`, `run`, `chat`, `inspect`, `doctor`, `install`, `update`, `serve`,
  `bench`, `config`, `models`, `pack`, `unpack`, `studio`, `uninstall`,
  `version`, `help`, `completions`, ...). `qwan --help`, `qwan --version`,
  `qwan doctor`, `qwan update`, and `qwan uninstall` are first-class routes.
- **`qwan-studio`** — Studio launcher; delegates to the stdlib-only package
  `cli/src/studio/entry/` via `python -m studio.entry`.

Both shims use the same payload/Python resolution logic, PATH entry,
completion installation, integrity checks, and lifecycle scripts.

| Shape | Behavior |
|---|---|
| `qwan ...` | Full QWAN CLI (primary command); all documented subcommands and aliases. |
| `qwan --help`, `qwan --version` | Standard CLI help/version. |
| `qwan doctor`, `qwan update`, `qwan uninstall` | Existing CLI doctor/update/uninstall commands (and lifecycle shims delegate to them). |
| `qwan studio ...` | Opens the Studio TUI through the main CLI dispatcher. |
| `qwan-studio` | Opens full-screen Textual Studio TUI on the restored/default project; plain overview fallback when no TTY or UI stack is missing. |
| `qwan-studio <project>` | Resolves a path, config file, model file, recent name, or bare name under cwd/`QWAN_PROJECT_DIRS`; opens it in the TUI. |
| `qwan-studio --project PATH` / `-p PATH` | Same as positional project; combines with neither a positional project nor lifecycle routes. |
| `qwan-studio --help` / `-h` | Prints help from the stdlib parser and exits 0. |
| `qwan-studio --version` / `-V` | Prints `qwan-studio <version>` and exits 0 (`--json` yields envelope). |
| `qwan-studio --doctor` / `doctor` | Full environment/PATH/completions/project diagnostics (text or `--json`). |
| `qwan-studio --update` / `update` | Delegates to `studio.lifecycle` update handler, else `qwan update`, else `install.sh`; dry-run by default when invoked interactively by lifecycle. |
| `qwan-studio --uninstall` / `uninstall` | Delegates to lifecycle uninstall, else `qwan uninstall`, else installer `--uninstall`; removes shim, completions, PATH block, payload, optionally state. |

Detailed argument-splitting rules, env vars (`QWAN_STUDIO_PYTHON`,
`QWAN_CLI_SRC`, `QWAN_HOME`, `QWAN_STUDIO_STATE_DIR`, `QWAN_PROJECT_DIRS`,
`QWAN_DEBUG`), JSON envelopes and fallback order live in
`installer-entrypoint.md`.

## 7. Completions summary

Static scripts are shipped in `cli/scripts/install/shim/completions/` for
both commands:

- `qwan.bash`, `_qwan`, `qwan.fish`, `qwan.ps1` — primary CLI completions;
  invoke `qwan completions __complete --shell <shell> -- <words...>`.
- `qwan-studio.bash`, `_qwan-studio`, `qwan-studio.fish`, `qwan-studio.ps1`
  — Studio entry completions; invoke
  `qwan-studio __complete --shell <shell> -- <words...>`.

All eight consume TSV records `value<TAB>description<TAB>kind`. Completion
install locations and removal rules are in `installer-completions.md`.

## 8. Idempotency and no-compile rules

- Running the installer twice with the same version and prefix MUST be a
  no-op for files whose content already matches (including both `qwan` and
  `qwan-studio` shims), MUST NOT duplicate PATH blocks or completion entries,
  and MUST NOT require network access when `--offline` is passed with a valid
  cached artifact.
- Running install for a newer version stages the new payload beside the old
  one and swaps `current` atomically; a failed verification leaves the old
  version active and exits with integrity/platform/transport error.
- Uninstall removes both shims (`qwan`, `qwan-studio`), the completion
  scripts installed by QWAN, the marked PATH blocks, the payload and (unless
  `--keep-state`) runtime state; it leaves user projects and unrelated config
  untouched.
- No installer step may invoke `pip install`, `build`, `make`, `setuptools`,
  `cargo`, or any compiler. Python bytecode caching at runtime is normal and
  not an installer build step.

## 9. Rules

- No builds, no tests, no checks in this run.
- No third-party AI in any installer code, docs, or examples.
- All files under `cli/scripts/install/` are authoring-only in this run.
- Uninstall must remove the global `qwan` and `qwan-studio` commands and
  leave no orphaned PATH entries.
