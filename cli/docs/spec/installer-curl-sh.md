# `curl | sh` Installer Flow Specification

**Owner:** A01  
**Status:** published  
**Companion to:** [`installer-spec.md`](installer-spec.md)

## 1. Invocation

```sh
curl -fsSL https://qwan.dev/install.sh | sh
curl -fsSL https://qwan.dev/install.sh | sh -s -- --version 2.0.0
curl -fsSL https://qwan.dev/install.sh | sh -s -- --prefix "$HOME/.local" --no-path
```

- The bootstrap script MUST be POSIX `sh` (no bash arrays, `[[`, `pipefail`,
  process substitution, or `local` outside functions; `local` in functions is
  tolerated on dash but avoid where possible). It MUST run under `dash`,
  `sh` (macOS `/bin/sh`), busybox `ash`, and `bash --posix`.
- When the script is piped, `$0` is the shell (`sh`), not a script path; the
  installer MUST NOT rely on `$0` being a readable script. Helper files are
  embedded in the single `install.sh` rather than fetched separately.
- The script supports being saved and run locally (`sh install.sh`) with
  identical behaviour. In that case it may print a reminder that reading the
  script before running is good practice.
- No interactive prompts are required unless `--yes` is absent for a
  destructive confirm on uninstall/update; by default a fresh install is
  non-interactive and safe.

## 2. Flags

| Flag | Argument | Meaning |
|---|---|---|
| `--version VER` | version | Install/upgrade to `VER` (also prints installer version when used alone? No — `--installer-version` prints installer version; `--version` selects product version in `install.sh`, see note below). |
| `--channel NAME` | stable/dev | Release channel (default `stable`); `dev` permits unsigned/dev artifacts per `installer-security.md`. |
| `--prefix PATH` | path | Install root (default `~/.local`, `/usr/local` as root). |
| `--no-path` | — | Do not modify shell rc files or user PATH. |
| `--shell NAME` | bash/zsh/fish/powershell | Restrict PATH/completion edits to one shell. |
| `--no-completions` | — | Skip completion installation. |
| `--completions` | — | Force completion installation even if shell detection is uncertain. |
| `--dry-run` | — | Print the action plan; make no writes, no lock, no downloads unless `--verify-download`. |
| `--yes`, `-y` | — | Assume yes for confirmations; required for non-interactive update/uninstall. |
| `--force` | — | Overwrite QWAN-managed conflicts and reinstalled same-version payloads; never removes unrelated files. |
| `--force-platform` | — | Allow a cross-target artifact (testing only; warns). |
| `--artifact PATH` | path | Install a pre-downloaded local archive (still checksum/signature verified; enables air-gapped install). |
| `--sha256 HEX` | hex | Pin expected artifact digest (mandatory for remote URL when no release manifest is used). |
| `--no-signature` | — | Skip OpenPGP verification (SHA-256 still mandatory; warning recorded). |
| `--allow-unsigned` | — | Permit an unsigned dev/local artifact declared unsigned by manifest. |
| `--insecure` | — | Dev only: allow HTTP and skip signature (never skips SHA-256); requires `--channel dev` or `--artifact`. |
| `--offline` | — | Use only cached/local artifact; never access the network. |
| `--libc LIBC` | glibc/musl | Override Linux libc detection. |
| `--python PATH` | path | Python 3.10+ interpreter to record/use for the shim. |
| `--skip-python-check` | — | Do not fail when no Python is currently found (image builders). |
| `--update` | — | Upgrade an existing install to the latest (or `--version`). |
| `--rollback` | — | Switch back to the previous version on disk. |
| `--repair` | — | Repair shim/completions/PATH from the active version without downloading. |
| `--uninstall` | — | Remove installation, PATH blocks, completions, state (per `installer-lifecycle.md`). |
| `--keep-state` | — | With `--uninstall`, preserve `${XDG_STATE_HOME}/qwan`. |
| `--purge-config` | — | With `--uninstall`, also remove user config file. |
| `--installer-version` | — | Print installer script version and exit 0 (the existing spec's `--version` installer-version behavior is retained as this unambiguous alias; `install.sh --version` selects the QWAN product version when installing, and prints installer version only outside an install action? To avoid ambiguity: `--version` always prints installer version when no install context, and is an alias for `--product-version` when installing. See §2.1). |
| `--product-version VER` | version | Explicit alias for product version selection, never ambiguous. |
| `--help`, `-h` | — | Print usage and exit 0. |
| `--quiet`, `-q` | — | Suppress progress except errors and final summary. |
| `--verbose`, `-v` | — | Trace commands/decisions to stderr (secrets never printed). |
| `--json` | — | Emit machine-readable result envelope on stdout (progress on stderr). |

Unknown flags exit 2 with usage hint.

### 2.1 `--version` disambiguation

The summary in old notes used `--version` for both installer version and
product version. Normative resolution:

- `install.sh --version` (no other install action and not piped into an
  install context) prints `qwan-installer <installer-version>` and exits 0.
- To select a product version, use `--product-version VER` (preferred) or
  positional `--version=VER` / `--version VER` when combined with `--update`
  or when `VER` matches `^[0-9]+\.[0-9]+\.[0-9]+`. If ambiguous, the
  installer treats an argument that parses as semver as the product version
  and prints a notice; `--product-version` is always unambiguous. The
  installer's version banner is always printed in the plan/summary.

## 3. Environment variables

| Variable | Effect |
|---|---|
| `QWAN_VERSION` | Default product version (same as `--product-version`). |
| `QWAN_CHANNEL` | Default channel. |
| `QWAN_PREFIX` | Default prefix. |
| `QWAN_RELEASE_BASE_URL` | Base URL for releases (default `https://qwan.dev/releases`). |
| `QWAN_INSTALLER_URL` | Unused by `install.sh` itself; consumed by `qwan-studio --update` fallback. |
| `QWAN_ARTIFACT` | Local artifact path (same as `--artifact`). |
| `QWAN_SHA256` | Expected digest (same as `--sha256`). |
| `QWAN_NO_PATH=1` | Same as `--no-path`. |
| `QWAN_NO_SIGNATURE=1` | Same as `--no-signature` (checksum still enforced). |
| `QWAN_OFFLINE=1` | Same as `--offline`. |
| `QWAN_YES=1` | Same as `--yes`. |
| `QWAN_PYTHON` | Python interpreter for runtime/shim. |
| `QWAN_INSTALL_LOCK_TIMEOUT` | Lock wait seconds (default 30). |
| `QWAN_DEBUG=1` | Verbose diagnostics/stack traces where applicable. |

CLI flags override environment variables.

## 4. Flow

1. **Parse & validate flags**; establish `umask 022` for installed files and
   `077` for temp download dir. Detect `--version` alone/help early.
2. **Platform detect** (`installer-platforms.md`): OS, arch, libc, WSL flag;
   resolve prefix and user home (under sudo, use `SUDO_USER`'s home for
   user-level config/rc files when appropriate and warn).
3. **Preflight**: check required tools (curl/wget, tar, sha256 tool, awk/sed,
   gpg); check prefix writability; check existing install/lock; detect
   existing shim/PATH conflicts. Missing Python is reported unless skipped;
   no compilation is attempted.
4. **Resolve target**: explicit version/artifact or fetch channel manifest
   (`manifest.json` + signature/checksums). Resolve `latest` to concrete
   version. Verify manifest signature when present.
5. **Download** (unless dry-run/cached/offline): artifact + `.sha256` + `.sig`
   to private temp/cache dir. Enforce maximum size and HTTPS.
6. **Verify** checksum then signature (`installer-security.md`). Abort with
   exit 8 on failure and remove temp files.
7. **Scan & extract** into staging under `<prefix>/share/qwan/versions/`;
   validate `manifest.json` file list/digests.
8. **Activate**: move staging to `versions/<version>`, write shim atomically,
   swap `current` (or `current.txt`), update `install.json`.
9. **PATH**: unless `--no-path`, edit detected/selected shell rc files with
   marker block, record `path_edits` in `install.json`; print how to reload
   current shell. `--dry-run` lists edits without writing.
10. **Completions**: unless `--no-completions`, install static completion
    scripts for detected shells (or forced `--completions`) per
    `installer-completions.md`; record destinations.
11. **Post-install**: verify shim executable and run a non-interactive smoke
    check only when safe (`"$prefix/bin/qwan-studio" --version` with timeout;
    skip when `--skip-python-check` or no Python). Smoke-check failure does
    not roll back files but reports a warning/error per case.
12. **Summary**: print installed version, prefix, active path, shell reload
    hint, and `qwan-studio --help` hint. In `--json` mode emit one envelope
    with `ok`, `version`, `prefix`, `shim`, `path_edits`, `completions`,
    `signature`, `changed`.

For `--uninstall`: steps parse → platform/prefix/lock → read manifest → dry
plan or confirm → remove PATH blocks, completions, shim, payload, state
(unless keep) → summary. Does not require network, checksum, or signature.

## 5. Progress output

Human progress is line-oriented to stderr or stdout and degrades when not a
TTY (no ANSI unless `--color`/TTY and `NO_COLOR` unset):

```
==> Resolving qwan-studio 2.0.0 for linux amd64 (glibc)
==> Downloading qwan-studio-2.0.0-linux-amd64.tar.gz (12.3 MiB)
==> Verifying SHA-256 ... ok
==> Verifying signature ... ok
==> Extracting to /home/user/.local/share/qwan/versions/2.0.0
==> Installing shim /home/user/.local/bin/qwan-studio
==> Updating PATH in /home/user/.bashrc
==> Installing completions for bash, zsh, fish, powershell
Installed qwan-studio 2.0.0 to /home/user/.local
Run 'qwan-studio --help' or 'qwan-studio' to open Studio.
```

`--quiet` suppresses `==>` lines but never errors or the final one-line
summary. Colors are disabled by `NO_COLOR`, `TERM=dumb`, or `--no-color`.

## 6. Exit codes and error messages

Exit codes follow the QWAN contract: 0 success/no-op, 1 generic failure,
2 usage/flag error, 3 config/malformed state, 4 not found (artifact/version),
5 conflict/locked, 6 permission, 7 missing backend tool, 8 checksum/signature/
integrity, 9 cancelled/timeout, 10 transport/network, 11 partial uninstall or
post-install cleanup failure, 14 unsupported platform/runtime, 130
interrupted.

Error lines are single-line on stderr prefixed `qwan-install: error:` with a
hint line `  hint: ...`, plus JSON envelope when `--json` was requested.
Representative errors:

- `E_PLATFORM_UNSUPPORTED` (14): unsupported OS/arch or missing artifact.
- `E_CHECKSUM_MISMATCH` (8): SHA-256 mismatch; expected/actual reported.
- `E_SIGNATURE_INVALID` / `E_SIGNATURE_UNVERIFIABLE` (8).
- `E_ARCHIVE_UNSAFE` (8): path traversal/symlink escape/oversize archive.
- `E_PREFIX_NOT_WRITABLE` (6): prefix/permission failure.
- `E_PATH_CONFLICT` (5): non-QWAN `qwan-studio` earlier on PATH.
- `E_LOCKED` (5): another install/update/uninstall holds the lock.
- `E_TRANSPORT` (10): download failure after retries; curl/wget exit code
  mapped and included.
- `E_NO_PYTHON` (14): no Python 3.10+ found and not skipped.
- `E_OFFLINE_MISS` (10): offline with no verified cached artifact.

## 7. Safety properties

- `curl | sh` never invokes `sudo` implicitly or elevates privileges; root
  installs only happen when the user already invoked the installer as root
  or passed a root-writable prefix.
- No shell `eval` of downloaded content; no execution of anything before
  checksum + signature verification.
- Temporary directory cleaned on EXIT/INT/TERM; `--verbose` output does not
  print secret tokens (there are none) and does not leak full environment.
- The script never overwrites `/usr/local/bin` unrelated binaries and never
  edits rc files outside the documented shell files + user `--rc-file` (an
  optional explicit rc-file override for advanced users, recorded in
  `install.json`).
