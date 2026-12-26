# QWAN Installer — Platforms, Paths, and Package-Manager Parity

Status: **normative, Run 4**. Owner: A01 (Installer Architect / Spec).
Elaborates [`installer-spec.md`](installer-spec.md); any conflict resolves in
favor of `installer-spec.md`. This document defines OS/architecture/libc
detection, shell and PATH integration on each platform, WSL and macOS
behavior, Windows boundaries, terminal/filesystem gates, and the parity
contract for OS package managers and containers.

---

## 1. Platform detection

### 1.1 Canonical vocabularies

The installer and artifacts use these lowercase tokens:

| Dimension | Canonical values | Accepted aliases on input/override |
|---|---|---|
| OS | `linux`, `macos` | uname: `Linux` → `linux`, `Darwin` → `macos`; override aliases: `darwin`, `osx`, `mac` → `macos` |
| Arch | `x86_64`, `arm64` | uname/machine: `x86_64`, `amd64`, `x64` → `x86_64`; `aarch64`, `arm64`, `armv8` → `arm64` |
| Channel | `stable`, `beta` | case-insensitive; no others |
| Artifact ext | `tar.gz` | required for shell installer in v2 |

Unsupported values fail with exit `14` and a message naming the detected
value, e.g. `unsupported architecture: riscv64 (supported: x86_64, arm64)`.
The installer MUST NOT map 32-bit x86 (`i386`/`i686`), `armv7l`, `s390x`,
`ppc64le`, `riscv64`, or unknown values to a supported artifact.

### 1.2 Shell detection algorithm

The POSIX `sh` installer MUST implement the following logic (equivalent shell
code is normative):

```text
raw_os   = uname -s
raw_arch = uname -m
case raw_os in
  Linux)  os = linux ;;
  Darwin) os = macos ;;
  *)      fail 14 "unsupported operating system: $raw_os" ;;
esac
case raw_arch in
  x86_64|amd64|x64)      arch = x86_64 ;;
  aarch64|arm64|armv8)   arch = arm64 ;;
  *)                     fail 14 "unsupported architecture: $raw_arch" ;;
esac
```

Override rules:

- `QWAN_OS` and `QWAN_ARCH` (and the long-form CLI options `--os`/`--arch`
  only when documented for staging/test; they are not required on the public
  installer) replace the detected values after validating against the same
  canonical vocabulary/aliases. They are intended for packaging tests and
  offline staging; they MUST NOT bypass artifact extraction, checksum,
  signature, manifest, or launcher-probe checks.
- `uname` is required. If `uname` is missing or fails, exit `14`/`1` with a
  clear message; do not guess from `$HOSTTYPE`.
- Environment values with whitespace/empty/invalid tokens fail usage or
  platform validation (`2` for malformed user option, `14` for unsupported
  value).

### 1.3 Linux flavor and libc checks

The standard Linux artifact is built against glibc and declares its minimum
glibc in payload/manifest metadata. Detection order:

1. If `/etc/alpine-release` exists or `ldd --version` output names musl
   (`musl libc`) without glibc, classify as `musl` and fail `14` with
   guidance:
   `standard QWAN Linux artifacts require glibc; use a published musl
   artifact or your distribution package if available`.
2. Determine glibc version via `getconf GNU_LIBC_VERSION` or the first
   version token from `ldd --version` when it reports GNU libc. Compare with
   the artifact's declared minimum using numeric version comparison. Unknown
   libc/version fails closed (`14`) unless the artifact manifest explicitly
   declares it portable to that runtime; never assume compatibility.
3. Parse `/etc/os-release` (if present) only for diagnostics and messages,
   not for support gating. Do not depend on `lsb_release`.
4. Linux kernel requirements are declared as a practical support floor (v2
   target: kernel 4.14+ with standard `/proc`, `epoll`, `mmap`, and
   `openat`); old kernels or missing required facilities fail `14` or are
   reported by `qwan-studio doctor`. The installer does not require systemd,
   dbus, X11, Wayland, or network at runtime.

### 1.4 WSL detection

- WSL2 exposes a Linux kernel and normal glibc userspace. It is treated as
  `linux` with the same artifact and checks. Diagnostics MAY mention WSL
  when `WSL_INTEROP` is set or `/proc/version` contains `Microsoft`/`WSL`.
- WSL1 has different syscall/symlink/exec behavior and is unsupported. If
  `/proc/version` contains `Microsoft` or `WSL` and `WSL_INTEROP` is absent
  and `/proc/sys/fs/binfmt_misc/WSLInterop` is absent, treat as suspected
  WSL1 and fail `14` with `upgrade to WSL2` guidance unless a future
  documented override exists. Do not claim support based only on `uname`.
- Install prefix on `/mnt/<drive>` (Windows filesystem mount) MUST be
  refused with exit `14` when it would place `$LIB_DIR` or `$BIN_DIR` there:
  no reliable symlink/exec semantics and poor I/O. Detect by testing the
  filesystem type (`stat -f -c %T` where available or `/proc/mounts`) and by
  rejecting `/mnt/[a-z]` paths; recommend a prefix under the Linux home
  directory.
- The installer MUST NOT modify Windows `PATH`, registry, PowerShell
  profiles, or invoke `cmd.exe`/`powershell.exe`. WSL users invoke
  `qwan-studio` inside the Linux shell. If Linux `$BIN_DIR` is not on Linux
  `PATH`, only the Linux shell rc files are updated.

### 1.5 macOS detection and Rosetta

- macOS support floor: macOS 12 (Monterey) or newer on `x86_64` and `arm64`.
  Version is read via `sw_vers -productVersion` when available; lower
  versions fail `14`. Missing `sw_vers` does not fail detection unless the
  artifact's minimum-OS metadata cannot be verified; in that case fail
  closed `14`.
- On Apple Silicon, a shell running under Rosetta may report `uname -m` as
  `x86_64`. Detect translation with
  `sysctl -in sysctl.proc_translated` (or
  `sysctl -n hw.optional.arm64` for native capability) per the release
  matrix:
  - If `sysctl -in sysctl.proc_translated` returns `1` and the host supports
    arm64, prefer `arm64` for the artifact when `QWAN_ARCH`/`--arch` is not
    explicitly set, and print an informational line. This gives the user the
    native Studio/CLI payload even from a Rosetta terminal.
  - If the host is Intel, select `x86_64`.
  - If `sysctl` is unavailable, use `uname -m` and rely on the staged
    launcher probe to catch incompatibility; explicit `--arch` is available
    for staging overrides.
- macOS launchers must be valid Mach-O executables or POSIX scripts with
  Unix line endings and executable modes; package artifacts for `x86_64`
  and `arm64` are separate per the matrix. Do not ship a fat/universal claim
  unless the artifact manifest and digest cover it.
- Quarantine: browser downloads may set `com.apple.quarantine`. The installer
  itself does not strip quarantine attributes silently. If execution is
  blocked by Gatekeeper, fail the probe with exit `8` and a message explaining
  `xattr -d com.apple.quarantine <artifact>` as a user-controlled remedy and
  that release notarization status is documented per release. `curl`-fetched
  artifacts generally avoid quarantine; do not weaken Gatekeeper globally.
- macOS shell rc handling follows `installer-spec.md` §6.3: prefer existing
  `~/.zshrc` for zsh (default login shell), `~/.bash_profile` for bash login
  shells when present, otherwise `~/.bashrc` for interactive bash; never
  create `.bash_profile` when not needed. `ZDOTDIR` is respected for zsh.

### 1.6 Filesystem and mount checks

Before activation, verify for `$LIB_DIR`, `$BIN_DIR`, and staging:

- Writable by the current user or fail `6`.
- Supports symbolic links: create/remove a temp symlink in `$LIB_DIR` during
  preflight (under lock) or verify with a private probe; failure → `14`.
- Supports executable bits on the target filesystem (no noexec mount for
  `$BIN_DIR`/`$LIB_DIR`): test via mount options where available or let the
  staged probe fail; fail before activation with `14`/`8` and remediation.
- `$LIB_DIR` and staging on the same device (`stat -c %d` / `stat -f %d`);
  otherwise fail `1`/`6`.
- Reject prefixes under `/proc`, `/sys`, `/dev`, `/run` (unless documented
  runtime path explicitly permitted by platform policy; not for installs),
  and filesystems mounted read-only. Reject world-writable unowned roots.
- Do not require case-sensitive filesystems; reject case-colliding managed
  paths (for example `Qwan` vs `qwan`).
- Disk space: artifact plus unpacked size plus margin must fit; do not
  delete user files to make room.

### 1.7 Detection test vectors

| `uname -s` | `uname -m` | Extra | Expected |
|---|---|---|---|
| Linux | x86_64 | glibc ≥ floor | `linux-x86_64` |
| Linux | aarch64 | glibc ≥ floor | `linux-arm64` |
| Linux | x86_64 | WSL2 `/proc/version` microsoft, `WSL_INTEROP` set | `linux-x86_64` (WSL2) |
| Linux | x86_64 | `/proc/version` microsoft, no interop marker | exit 14 WSL1 guidance |
| Linux | x86_64 | `/etc/alpine-release` | exit 14 musl guidance |
| Linux | aarch64 | prefix `/mnt/c/Users/...` | exit 14 Windows filesystem refusal |
| Linux | i686 | — | exit 14 unsupported arch |
| Linux | riscv64 | — | exit 14 unsupported arch |
| Darwin | arm64 | `sysctl.proc_translated=0` | `macos-arm64` |
| Darwin | x86_64 | `sysctl.proc_translated=1`, arm64 capable | `macos-arm64` preference, informational note |
| Darwin | x86_64 | Intel | `macos-x86_64` |
| Darwin | arm64 | macOS 11 | exit 14 minimum macOS |
| MINGW64_NT | x86_64 | Git Bash | exit 14 native Windows unsupported |
| CYGWIN_NT | x86_64 | Cygwin | exit 14 native Windows unsupported |
| FreeBSD | amd64 | — | exit 14 unsupported OS |
| Linux | x86_64 | `QWAN_ARCH=arm64` (override) | chooses arm64 artifact then probe fails unless emulation matches; manifest/metadata must match |

---

## 2. Path matrix and shell integration

### 2.1 Effective paths

| Platform | Prefix default | Bin | Lib (payload) | Share | Config | Data | State | Cache |
|---|---|---|---|---|---|---|---|---|
| Linux (user) | `$HOME/.local` | `$PREFIX/bin` | `$PREFIX/lib/qwan` | `$PREFIX/share/qwan` | `$XDG_CONFIG_HOME/qwan` (`~/.config/qwan`) | `$XDG_DATA_HOME/qwan` (`~/.local/share/qwan`) | `$XDG_STATE_HOME/qwan` (`~/.local/state/qwan`) | `$XDG_CACHE_HOME/qwan` (`~/.cache/qwan`) |
| macOS (user) | `$HOME/.local` | `$PREFIX/bin` | `$PREFIX/lib/qwan` | `$PREFIX/share/qwan` | `$XDG_CONFIG_HOME/qwan` (`~/.config/qwan`) | `$XDG_DATA_HOME/qwan` (`~/.local/share/qwan`) | `$XDG_STATE_HOME/qwan` (`~/.local/state/qwan`) | `$XDG_CACHE_HOME/qwan` (`~/.cache/qwan`) |
| WSL2 | Linux rows | Linux rows | Linux rows | Linux rows | Linux rows | Linux rows | Linux rows | Linux rows |
| Linux/system prefix | `/usr/local` (explicit) | `$PREFIX/bin` | `$PREFIX/lib/qwan` | `$PREFIX/share/qwan` | `/etc/qwan` for admin layer, user config XDG | user XDG data | user XDG state | user XDG cache |
| Package manager | distro-owned | `/usr/bin` or store | `/usr/lib/qwan` or store | `/usr/share/...` | XDG user config; `/etc/qwan` admin | XDG user data | XDG user state | XDG user cache |

Notes:

- XDG vars are honored only when absolute; if a variable is relative or
  empty, fall back to the `$HOME` default and warn. Tilde expansion applies
  to explicit installer flags, not to arbitrary environment values used by
  the runtime.
- `--data-dir`/`--config-dir`/`--state-dir`/`--cache-dir` explicitly override
  defaults for the installed session and are recorded in the ownership
  manifest so uninstall knows which dirs the installer created; product code
  reads those locations through its own configuration/precedence rules.
- macOS does not have an XDG standard, but QWAN uses the XDG env vars with
  Linux-style fallbacks for consistency with the CLI platform layer; do not
  scatter files into `~/Library` unless a future platform spec migrates both
  installer and CLI together.
- System prefix installs never write user rc files unless the user explicitly
  requests it; system-wide `/etc/profile.d` edits are out of scope for the
  shell installer. Package managers place binaries on `PATH` via standard
  distribution paths and do not edit rc files.

### 2.2 Shell RC targets and completion locations

| Shell | RC target (user installer) | PATH block syntax | Completion loading | Package-manager completion path |
|---|---|---|---|---|
| bash | `~/.bashrc`; on macOS prefer existing `~/.bash_profile` if login bash uses it; create `.bashrc` only if running bash and none exist | POSIX `case` guard prepending `$BIN_DIR` | managed `qwan completions` block sourcing `$PREFIX/share/qwan/completions/qwan-studio.bash` and `qwan.bash`; optionally install into `$XDG_DATA_HOME/bash-completion/completions/` when that dir exists | `/usr/share/bash-completion/completions/qwan-studio`, `.../qwan` |
| zsh | `${ZDOTDIR:-$HOME}/.zshrc` | POSIX `case` guard | managed block adds `$PREFIX/share/qwan/completions` to `fpath` and ensures `_qwan-studio`/`_qwan` autoload without re-running compinit destructively | `/usr/share/zsh/site-functions/_qwan-studio`, `_qwan` (or vendor-completions) |
| fish | `${XDG_CONFIG_HOME:-$HOME/.config}/fish/config.fish` | `if not contains -- ...; set -gx PATH ... $PATH; end` | copy/link `qwan-studio.fish`, `qwan.fish` to `${XDG_CONFIG_HOME:-$HOME/.config}/fish/completions/` (auto-loaded); optional managed source block only if user-specified rc | `/usr/share/fish/vendor_completions.d/qwan-studio.fish`, `qwan.fish` |
| sh/dash/ksh/unknown | none by default (only explicit `--rc-file PATH`) | print `export PATH=...` instruction | print how to source completion script; no auto edit | none standard |
| PowerShell | not touched by shell installer (WSL boundary) | n/a | n/a | package-manager-specific only if supported later |

Block markers are fixed:

```text
# >>> qwan initialize >>>
...
# <<< qwan initialize <<<
```

and

```text
# >>> qwan completions >>>
...
# <<< qwan completions <<<
```

Rules:

- Only one block of each kind per rc file. Blocks preserve user content
  outside markers byte-for-byte. Do not add a blank line if unnecessary;
  when appending, ensure a single separating newline before the block and
  retain any existing final newline.
- Quoting must handle spaces, single quotes, `$`, backticks, and backslashes
  in `$BIN_DIR`/paths. POSIX paths are single-quoted with `'` escaped as
  `'\''`; double-quote inside the `case` pattern needs escaping; fish uses
  fish single-quote escaping (`\\` and `\'`).
- If the managed block exists but was user-modified beyond recognition (no
  matching end marker or ambiguous nested markers), fail with exit `8`/`2`
  and report the file; do not corrupt the rc file. Offer `--no-modify-path`
  plus instructions.
- If `$BIN_DIR` is already on `PATH`, no PATH block is needed; still remove a
  stale managed block during cleanup if the installer previously added one.
- Writing through a symlinked rc file preserves the symlink target; make
  backups in transaction staging; restore on rollback.
- `--rc-file PATH` may be repeated and overrides auto-detection. It must be
  an existing writable file or a path under `$HOME`/`$XDG_CONFIG_HOME`; never
  write arbitrary system files without explicit root intent.
- Package-manager completion paths use the distributor's standard directories
  and unique names (`qwan-studio`, `qwan`, `_qwan-studio`, `_qwan`,
  `qwan-studio.fish`, `qwan.fish`). Do not overwrite another package's files.

### 2.3 System-prefix and container behavior

- With `--prefix /usr/local` as root, require explicit flag (not implicit
  root default), allow `--no-modify-path` and `--no-completions`; install
  launchers under `/usr/local/bin` and payload under `/usr/local/lib/qwan`,
  shared assets under `/usr/local/share/qwan`.
- Containers should run the installer as root with explicit `--prefix
  /usr/local --no-modify-path --no-completions` or install via Dockerfile
  copy of prebuilt artifacts; no shell rc writes in image builds. Package
  layers should remove cache/staging artifacts before final image layer.
- Unprivileged container users install under `$HOME/.local`; if `$HOME` is
  missing or root-owned unwritable, fail `6` with guidance to set a writable
  prefix.

---

## 3. Supported platform matrix

| Target | Artifact | Tier | Required behavior |
|---|---|---|---|
| Linux x86_64 glibc ≥ 2.28, kernel ≥ 4.14 | `qwan-studio-<v>-linux-x86_64.tar.gz` | 1 | Full install/update/uninstall/TUI/subcommands/completions |
| Linux arm64 glibc ≥ 2.28, kernel ≥ 4.14 | `qwan-studio-<v>-linux-arm64.tar.gz` | 1 | Same |
| WSL2 Linux x86_64/arm64 | Linux artifacts | 1 | Same, with `/mnt/*` prefix refusal and Linux-only integration |
| macOS 12+ x86_64 | `qwan-studio-<v>-macos-x86_64.tar.gz` | 1 | Same; Gatekeeper/quarantine diagnostics; zsh/bash rc rules |
| macOS 12+ arm64 | `qwan-studio-<v>-macos-arm64.tar.gz` | 1 | Same; Rosetta preference rule |
| Linux musl | none by default | Unsupported | Exit 14 unless a separately published musl artifact is explicitly named and its manifest matches |
| WSL1 / Termux / Android / BSD / 32-bit / unsupported CPU | none | Unsupported | Exit 14 early, no partial mutation |
| Native Windows (cmd/PowerShell/Git Bash/MSYS/Cygwin) | none in v2 | Out of scope | Clear unsupported message; no PowerShell script, MSI, or shim claims in v2 |
| Package managers (Linux/macOS) | distro artifacts | Supported via recipe | Command/completion/man parity; no rc edits; no compile at install |

A future Windows-native installer (PowerShell/winget/MSI) must be specified
in a separate revision with its own layout, signature, and TUI boundary. The
CLI stack's Windows path support does not imply the Unix installer works in
Git Bash; users on Windows must use WSL2 or a native package once specified.

---

## 4. Package-manager parity

All package managers MUST deliver the same runtime contract as the shell
installer:

- Install an executable named `qwan-studio` on `PATH` that runs the bundled
  application as a single entry point; `qwan` remains available; `qwan-tui`
  is recommended compatibility alias where packaging makes it easy.
- Install `qwan-studio` bash/zsh/fish completion assets and manual pages in
  the distributor's standard locations.
- Use the prebuilt Python/bundled application payload; no compiler, pip,
  npm, cargo, or dependency resolution in post-install/post-transaction
  scripts. Build-time packagers may build from source in the packaging
  pipeline (see `packaging/README.md`) but the installed result must be
  prebuilt and immutable; **install-time** scripts must only link/copy/
  generate wrappers.
- Never edit user shell rc files, never install into a user's `~/.local`,
  never write an installer ownership manifest or `current` symlink layout in
  `/usr`. The package manager owns files and removal.
- Use the same XDG config/data/state/cache paths at runtime. Package removal
  preserves user config, data, models, and projects.
- Support the same `qwan-studio` subcommand contract (`--help`, `doctor`,
  `update`, `project`). For package-manager installs, `update` reports that
  the installation is package-managed and MUST NOT overwrite distributor
  files; it may check for a newer packaged version and print the package
  manager command, or fail with a clear `E_PACKAGE_MANAGED` message and exit
  `5`/`7` per CLI docs. It must not silently self-replace under `/usr`.
- Do not bundle or download models; no telemetry; no hosted AI dependencies.

### 4.1 Per-ecosystem requirements

| Manager | Files to deliver | Command parity | Completion/man parity | Update/removal behavior |
|---|---|---|---|---|
| **Homebrew** (`packaging/Formula/qwan.rb`) | Formula builds/installs the Python app in a virtualenv from pinned resources; console script `qwan-studio` plus `qwan`; wrapper/alias for `qwan-tui` optional | `qwan-studio` must be a console entry point or wrapper in `bin/`, not only `qwan studio` | `bash_completion.install`, `zsh_completion.install`, `fish_completion.install` for both `qwan-studio` and `qwan`; `man1.install` both pages | `brew uninstall` preserves `~/.config/qwan`, `~/.local/share/qwan`, projects; `qwan-studio update` reports brew-managed; no rc edits |
| **AUR** (`packaging/aur/PKGBUILD`, `.SRCINFO`) | Install wheel with `python -m installer --destdir`; must include `usr/bin/qwan-studio` and `usr/bin/qwan` plus `qwan-tui` if provided | Both commands present | `/usr/share/bash-completion/completions/{qwan-studio,qwan}`, `/usr/share/zsh/site-functions/{_qwan-studio,_qwan}`, `/usr/share/fish/vendor_completions.d/{qwan-studio,qwan}.fish`, man pages | `pacman -R` leaves XDG user data; `update` reports package-managed; source checksum in PKGBUILD non-SKIP at release |
| **Docker** (`packaging/Dockerfile`) | Multi-stage builds prebuilt wheels; runtime installs offline from `/wheels`, includes `qwan-studio` and `qwan` in PATH; non-root `qwan` user | `ENTRYPOINT ["qwan-studio"]` with default `CMD ["--help"]` (non-TTY default must not launch TUI; user overrides for interactive TTY e.g. `docker run -it ... qwan-studio`) | Completions and man pages installed under `/usr/share/...` for interactive use; labels include version/revision | Container removal preserves mounted user data; no rc edits; update reports container/package-managed; image labels/digests recorded |
| **Nix** (`packaging/nix/flake.nix`, `package.nix`) | `buildPythonApplication` exposes `bin/qwan-studio`, `bin/qwan`, optional `qwan-tui`; `apps.<system>.qwan-studio`/default point to `qwan-studio` | Both entry points; `wrapProgram` if needed for runtime paths; `pythonImportsCheck` includes entry modules | `installManPage` both pages; `installShellCompletion --cmd qwan-studio` and `--cmd qwan`; completion generation/static assets must be deterministic | Nix store immutable; `qwan-studio update` reports Nix-managed and suggests `nix profile upgrade`/flake update; no rc edits by package |
| **Debian/Ubuntu** (`packaging/debian/`) | `Architecture: all`; `qwan.install` maps `usr/bin/qwan-studio` and `usr/bin/qwan`; deps include python3-textual/rich; no postinst network/build | Both commands | `/usr/share/bash-completion/completions/{qwan-studio,qwan}`, zsh site-functions, fish vendor completions, man pages; `lintian` clean | `apt remove` preserves user config/data/models; `qwan-studio update` reports apt-managed; no rc edits |
| **RPM** (`packaging/rpm/qwan.spec`) | `noarch`; `%pyproject_install`; `%files` includes `%{_bindir}/qwan-studio` and `%{_bindir}/qwan`; deps python3-textual/rich | Both commands | Standard `%{_datadir}` completion paths and man pages for both commands | `dnf remove`/`rpm -e` preserves user data; update reports package-managed; no rc edits |

### 4.2 Shared packaging assets

The canonical completion and manual sources live in one place in the
repository and are installed by every package recipe; avoid per-recipe
rewrites that drift:

```text
packaging/completions/qwan-studio.bash
packaging/completions/qwan-studio.zsh
packaging/completions/qwan-studio.fish
packaging/completions/qwan.bash
packaging/completions/qwan.zsh
packaging/completions/qwan.fish
packaging/man/qwan-studio.1
packaging/man/qwan.1
```

Names inside completion files must match the installed command
(`qwan-studio`, not only `qwan`). Static completion files must not call the
binary at shell startup.

### 4.3 Release artifact parity and checksums

- The shell-installer artifact and package-manager packages MUST be built
  from the same tagged source revision and expose the same app version and
  `qwan-studio --version` output. The bundled application contents must be
  equivalent; distribution wrappers may differ only in launcher path and
  dependency packaging mandated by the platform.
- Every downloadable source/archive/binary package records SHA-256 in its
  recipe or release manifest; `SKIP`/placeholder checksums are release
  blockers, not accepted release state. Package metadata version must match
  root `VERSION`; release tag `v<version>`.
- Package managers may resolve Python runtime dependencies from their own
  package sets, but the installed `qwan-studio` must not require network or
  runtime package resolution. Building wheels from source in the packaging
  pipeline is allowed; installing/building source at user install time is
  not.
- Release checklist must verify for every manager: `qwan-studio --version`,
  `qwan-studio --help`, `qwan --version`, completion loading, man page
  availability, no rc edits during install, user data preserved on removal,
  and `qwan-studio update` package-managed behavior.
- Current repository packaging recipes predate this specification (they ship
  `qwan` only, reference an absent root `pyproject.toml`, and use inconsistent
  Python floors/license claims). They are **not conformant** until updated
  under the ownership of the packaging/integration agents; this document
  defines the target contract without modifying them in the spec pass.

---

## 5. Platform failure diagnostics

Every platform rejection must state:

```text
error: <what was detected>
  supported shell-installer targets: linux-x86_64, linux-arm64,
    macos-x86_64, macos-arm64 (Linux glibc >= 2.28, macOS >= 12)
  <specific remediation: upgrade OS, use WSL2, use package manager, select
   supported prefix/filesystem>
```

Diagnostic text MUST NOT suggest compiling from source as a supported
fallback for the installer. It may mention that an operator can build an
artifact on a supported build host per project docs, but the installer will
not do so.
