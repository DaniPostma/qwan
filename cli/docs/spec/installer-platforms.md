# Installer Platform Matrix Specification

**Owner:** A01  
**Status:** published  
**Companion to:** [`installer-spec.md`](installer-spec.md)

## 1. Matrix

| OS family | Detected `os` | Arch | Artifact arch | Tier | Shells | Support status |
|---|---|---|---|---|---|---|
| Linux glibc | `linux` | `x86_64` | `amd64` | 1 | sh/bash/zsh/fish | Fully supported, primary target. |
| Linux glibc | `linux` | `aarch64`, `arm64` | `arm64` | 1 | sh/bash/zsh/fish | Fully supported. |
| Linux musl (Alpine etc.) | `linux` | `x86_64` / `aarch64` | `amd64` / `arm64` | 2 | sh/ash | Supported with `-musl` artifact; explicit `--libc musl` if detection is ambiguous. |
| macOS Intel | `darwin` | `x86_64` | `amd64` | 1 | sh/bash/zsh/fish | Fully supported. |
| macOS Apple Silicon | `darwin` | `arm64` | `arm64` | 1 | sh/bash/zsh/fish | Fully supported. |
| WSL 1/2 | `linux` (inside distro) | same as Linux | `amd64` / `arm64` | 1 | distro shells | Install inside the Linux filesystem; PATH edits apply to Linux shell only. |
| Windows native | `windows` | `AMD64` | `amd64` | 2 | PowerShell 5+/pwsh, cmd | `install.ps1`/`install.cmd` fallback; no bash installer. |
| FreeBSD | `freebsd` | `amd64` | `amd64` | 2 | sh/bash/zsh | Best effort; uses Linux-compatible POSIX sh flow and BSD tools (`sha256`). |
| Anything else | — | — | — | — | — | Fail with exit 14 and supported-matrix hint; never build from source. |

`armv7`/`i686`/`riscv64`/`ppc64le` are **not** in the published matrix in
this version: installers detect them and fail with exit 14 listing supported
targets. Adding a platform requires publishing prebuilt artifacts first.

## 2. Detection algorithm (POSIX installer)

```sh
os="$(uname -s | tr '[:upper:]' '[:lower:]')"
case "$os" in
  linux*|gnu/linux) os="linux" ;;
  darwin*)           os="darwin" ;;
  freebsd*)          os="freebsd" ;;
  msys*|mingw*|cygwin*|windows*) os="windows" ;;
  *) unsupported_platform "unsupported OS: $(uname -s)" ;;
esac

arch_raw="$(uname -m)"
case "$arch_raw" in
  x86_64|amd64|x64) arch="amd64" ;;
  aarch64|arm64|armv8*) arch="arm64" ;;
  *) unsupported_platform "unsupported architecture: $arch_raw" ;;
esac
```

Environment overrides for cross-install/testing only:
`QWAN_OS`, `QWAN_ARCH`, `QWAN_LIBC` (documented as advanced; if they disagree
with `uname`, a warning is printed and the override is used, except the
installer refuses to run a non-native artifact unless `--force-platform` is
also passed).

macOS Rosetta note: if the shell runs under Rosetta 2 on Apple Silicon,
`uname -m` reports `x86_64`; the installer honors it and installs the amd64
artifact (which runs under Rosetta) unless `QWAN_ARCH=arm64` is set. It does
not attempt to guess hardware via `sysctl` because the selected shell/runtime
architecture must match the artifact.

## 3. Linux libc detection

1. If `QWAN_LIBC` is set, use it (`glibc` or `musl`).
2. Else probe in order:
   - `ldd --version 2>&1` output containing `musl` -> `musl`;
   - presence of `/lib/ld-musl-*.so.1` -> `musl`;
   - `getconf GNU_LIBC_VERSION` succeeds -> `glibc`;
   - default `glibc` with a warning if undetectable.
3. Artifact selection: `linux-<arch>-musl.tar.gz` for musl (if published),
   otherwise `linux-<arch>.tar.gz` (glibc). If the required artifact is not
   published for the detected target, exit 14 (`E_PLATFORM_UNSUPPORTED`) with
   the detected tuple in the message. The installer never attempts to run a
   glibc artifact on musl silently.

## 4. WSL-specific behaviour

- Inside WSL, `uname -s` is `linux`, so the Linux artifact and POSIX sh flow
  are used. Do not attempt to modify Windows `%PATH%` or PowerShell profiles
  from inside WSL unless the user explicitly passes
  `--windows-interop-path` (off by default; may be unsupported on WSL1).
- Detect WSL via `WSL_DISTRO_NAME`/`WSL_INTEROP` or `grep -qi microsoft
  /proc/version`; report `wsl: true` in `qwan-studio --doctor` output and
  `install.json` metadata.
- If the current directory is under `/mnt/c/...`, warn that installing into
  a Windows-mounted filesystem loses Unix execute permissions unless mount
  options include `metadata`; recommend the default Linux `$HOME/.local`
  prefix. The installer does not force a different prefix.
- Shim shebang `#!/bin/sh` works inside WSL. Scripts use LF endings (enforced
  by `.gitattributes` at release packaging); CRLF is rejected by the
  integrity path scan.
- Linux GUI clipboard / Textual terminal features depend on the WSL terminal
  (Windows Terminal recommended); `--doctor` reports TTY capability but does
  not block installation.
- Uninstall inside WSL removes only Linux-side files and Linux rc markers.

## 5. macOS-specific behaviour

- Default prefix `~/.local`; `/usr/local` only when explicitly requested or
  running as root, and `/usr/local/bin` permission failure falls back with
  exit 6 hint (never auto-sudo).
- Checksum tool preference: `shasum -a 256` then `openssl dgst -sha256`.
- `readlink -f` is absent on older macOS; scripts MUST use the portable
  symlink loop implemented in the shim (see `installer-entrypoint.md`).
- Gatekeeper: downloaded `.tar.gz` is not quarantined by `curl`; extracted
  scripts carry no embedded Mach-O binaries in tier 1, so no notarization
  prompt is expected. If a bundled native helper is later added, it must be
  signed and notarized in release engineering, never ad-hoc signed at install
  time.
- Shell rc files: zsh is default (`~/.zshrc`); bash `~/.bashrc`/`~/.profile`
  are edited only if they exist or `--shell bash` is passed; fish config only
  if fish is installed/detected.
- macOS default shell may be zsh; the installer detects the login shell via
  `$SHELL` and shell presence to choose default PATH edits when `--shell` is
  not provided. Completions: bash and zsh install under
  `${XDG_DATA_HOME:-~/.local/share}/qwan/completions` plus shell-specific
  autoload paths where conventional; fish under
  `${XDG_CONFIG_HOME:-~/.config}/fish/completions/qwan-studio.fish`.

## 6. Windows native (tier 2)

- Entry points:
  `irm https://raw.githubusercontent.com/DaniPostma/qwan/main/cli/scripts/install/install.ps1 | iex`
  and the `install.cmd` wrapper. Both implement the same layout/security/idempotency
  rules; download via `Invoke-WebRequest` with TLS 1.2+, SHA-256 via
  `Get-FileHash -Algorithm SHA256`, signature via `gpg`/`gpgv` if present
  (otherwise `--no-signature` policy applies as in `installer-security.md`).
- Default prefix `%LOCALAPPDATA%\Programs\qwan`; `bin\qwan.cmd`,
  `bin\qwan.ps1`, `bin\qwan-studio.cmd`, and `bin\qwan-studio.ps1` are
  written. `current.txt` replaces symlink.
- PATH integration uses the user `Path` environment variable via
  `[Environment]::SetEnvironmentVariable(..., 'User')` (idempotent: only
  appended when absent) and updates the PowerShell profile block for the
  current session; `--no-path` skips both. No admin rights required; machine
  scope only with `--scope machine` and elevation.
- Completions: `qwan-studio.ps1` installed to
  `~/.config/powershell/completions/qwan-studio.ps1` (PowerShell 7) and
  `Documents\PowerShell\completions\` plus Windows PowerShell 5.1 profile
  path when detected; profile dot-sources it under a QWAN marker.
- WSL is **not** treated as Windows native; see §4.
- Windows tier 2 may rely on a system Python 3.10+ or the payload's bundled
  runtime; no compiler is required either way. Both `qwan.cmd` and
  `qwan-studio.cmd` select the bundled runtime if present, then `py -3`, then
  `python`.

## 7. FreeBSD (tier 2)

- Uses `install.sh` with POSIX `sh`; checksum tool preference `sha256 -q` /
  `shasum -a 256` / `openssl dgst -sha256`.
- `readlink -f` works on supported FreeBSD versions, but the portable shim
  loop is used regardless.
- Prefix default `~/.local`; `/usr/local` only as root.
- No native FreeBSD executable helpers are bundled; the Python payload must
  run with the system Python 3.10+.

## 8. Shell and tool requirements

Required tools for the POSIX installer: `sh`, `uname`, `mkdir`, `mktemp`,
`tar` (gzip support), `curl` or `wget`, a SHA-256 tool, `mv`, `chmod`, `rm`,
`sed`/`awk` for marker edits. `gpg`/`gpgv` is required for signature
verification unless a valid cached key and tool exist or the user explicitly
passes `--no-signature`. If `curl`/`wget` is missing the installer exits 7
with a tool-specific hint and does not attempt a Python-based download (the
bootstrap must work before Python is assumed). Python 3.10+ is required at
runtime; its absence is detected during install (path probe / `--python`)
and reported with exit 14 hint if no compatible interpreter is found, but
this check does not block writing files if `--skip-python-check` is used by
image builders.
