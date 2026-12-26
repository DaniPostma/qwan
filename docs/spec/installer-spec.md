# QWAN Installer Specification

Status: **normative, Run 4**. Owner: A01 (Installer Architect / Spec).
Authority: this document is the top-level contract for installing, upgrading,
verifying, and removing the QWAN workbench. The companion documents
[`installer-platforms.md`](installer-platforms.md),
[`installer-artifacts.md`](installer-artifacts.md), and
[`installer-testing.md`](installer-testing.md) elaborate this contract and
must not contradict it. Where an existing implementation, packaging recipe, or
product document differs, this specification is the migration target and the
difference is tracked in the A01 Run 4 report.

The keywords MUST, MUST NOT, REQUIRED, SHALL, SHALL NOT, SHOULD, SHOULD NOT,
MAY, and OPTIONAL are interpreted as described in RFC 2119 / RFC 8174.

---

## 1. Scope, users, and non-goals

### 1.1 What the installer delivers

The installer delivers one user-facing command, `qwan-studio`, plus its
compatibility command `qwan` and the assets needed for an offline-capable,
full-screen terminal workbench:

- `qwan-studio` with **no arguments** opens the full-screen Studio TUI on an
  interactive terminal.
- `qwan-studio --help` prints the stable command identity, usage, subcommands,
  environment variables, and exit codes.
- `qwan-studio doctor` runs the local environment diagnostics.
- `qwan-studio update` checks for, verifies, activates, or rolls back a
  prebuilt QWAN release.
- `qwan-studio project` opens or manages the current project through the
  project front door.
- The `qwan` compatibility command remains available for scripted commands.
- Shell completions for `qwan-studio` and `qwan`, a manual page, and the
  license/notice files present in the artifact.

`qwan-studio` is the product's global entry point. It MUST be placed on
`PATH` by every supported install method unless the user explicitly disables
path or shell integration. It MUST resolve its implementation relative to its
own installed location, never from an unrelated current-working-directory
package tree, `PYTHONPATH`, or a globally installed Python module.

### 1.2 Who invokes the installer

The installer is used by:

1. End users running the one-line bootstrap (`curl … | sh`) or a downloaded
   `install.sh`.
2. Users pinning or staging a release with explicit `--version`, artifact URL,
   checksum, and trust-key options.
3. Automation and containers with non-interactive flags.
4. Release CI staging a local artifact for smoke validation.

OS package managers (Homebrew, AUR, Docker, Nix, Debian, RPM) do not invoke
the shell installer; they MUST deliver the same command contract and asset
layout parity defined in [`installer-platforms.md`](installer-platforms.md).

### 1.3 Non-goals and hard exclusions

The installer and updater MUST NOT:

- **Compile, build, or generate code or bytecode-derived native assets.**
  They MUST NOT run a C/C++ compiler, linker, `make`, `cmake`, `cargo`, `go
  build`, `node` bundler, `pip install`, `python -m build`, `npm`, `nix
  build`, or any equivalent build step. Building is exclusively a release
  pipeline activity performed before publication on trusted build hosts.
- **Fetch source code or install dependencies from a language package index.**
  No PyPI, npm, GitHub source archive, or package manager invocation happens
  at install time. The release artifact already contains the complete
  prebuilt application and its bundled runtime dependencies.
- **Ensure native engine binaries.** `qwan-compile`, `qwan-run`, and
  `qwan-train` are optional separately built components discovered at runtime
  by `qwan-studio doctor`. The installer does not build them. A release MAY
  carry prebuilt native components in the same signed artifact, and if
  present they are installed and verified like any other payload file.
- **Download models, weights, datasets, plugins, or hosted AI services.** QWAN
  remains local-first: no external AI/model/inference SDK, hosted endpoint,
  telemetry, or automatic model download is permitted.
- **Require root, sudo, or system-wide modification for a normal user
  install.** Privilege escalation is never automatic.
- **Mutate user projects, model registries, or user-authored config** during
  install, upgrade, or uninstall unless the user invokes a separate product
  command that explicitly owns that operation.
- **Support partial or best-effort verification.** An artifact whose checksum
  or required signature fails MUST NOT be extracted into the installation
  tree or executed.

---

## 2. Invariants

These invariants bind every script, binary, package recipe, and test derived
from this specification.

| ID | Invariant |
|---|---|
| INV-1 | **Prebuilt only.** Install and update copy or activate prebuilt files. No compiler, build tool, package manager, or dependency resolver runs. |
| INV-2 | **Verify before trust.** The artifact digest is verified before extraction; the payload manifest is verified before activation; the installed entry point is probed before commit. |
| INV-3 | **Signature policy is explicit.** Network installs verify a signature against a pinned trust key by default. Checksum verification can never be disabled. |
| INV-4 | **Transactional activation.** Activation changes one atomic pointer (`current`) and stable launchers; any failure before commit restores the prior state. |
| INV-5 | **Idempotent convergence.** Re-running the same install with the same options and artifact produces no duplicate files, PATH blocks, manifests, or versions. |
| INV-6 | **Reversible by default.** Users can roll back to the previous version while it is retained and can uninstall without deleting user config, models, projects, or unrelated files. |
| INV-7 | **Own only what you record.** Every created or modified path is recorded with its ownership kind and checksum; removal refuses unrecorded paths, traversal, and unmanaged symlinks. |
| INV-8 | **Local and deterministic.** No hidden network calls, telemetry, host-specific timestamps in payload decisions, locale-dependent sorting, or nondeterministic artifact contents. |
| INV-9 | **Honest failures.** Missing platform artifacts, unsupported libc/terminal, failed signatures, and non-interactive confirmation gaps fail with a stable code and remediation, never a silent fallback to source builds. |
| INV-10 | **Least privilege.** User installs never require root; root/system installs require explicit intent; files are created with safe modes and a restrictive temporary umask. |

---

## 3. `qwan-studio` command contract

The installer's job is to make the following command contract available on
`PATH`. The command is the Studio front door; it MUST NOT require the user to
type `qwan studio`.

### 3.1 Invocation summary

```text
qwan-studio [OPTIONS] [PATH]
qwan-studio --help | -h
qwan-studio --version
qwan-studio doctor [DOCTOR_OPTIONS]
qwan-studio update [UPDATE_OPTIONS]
qwan-studio project [PROJECT_OPTIONS]
```

Required behavior:

| Invocation | Behavior |
|---|---|
| `qwan-studio` (no arguments) | On an interactive TTY (stdin and stdout are TTYs) with Textual available, clears to the alternate screen and opens the full-screen Studio TUI. Normal quit returns `0` and restores the terminal. No network access occurs on launch. |
| `qwan-studio PATH` | Optional positional path is treated as a project or workspace path for the Studio session; invalid path fails with exit `4` (`NOT_FOUND`) before entering the alternate screen. |
| `qwan-studio --help`, `-h` | Prints usage, subcommands, options, relevant environment variables, and exit-code summary to stdout; exits `0`. Must work without a TTY, without Textual, and without a project. |
| `qwan-studio --version` | Prints `qwan-studio <semver>` plus the installed artifact version/commit line when available; exits `0`. Must not import Textual or open a TUI. |
| `qwan-studio doctor …` | Delegates to the `qwan doctor` diagnostics with argv preserved and exit status translated per the CLI exit table. Must support `--plain`, `--json`, `--no-color`, `--no-network` (default), `--no-tui`, and check selection. Never edits files unless `doctor --apply` is explicitly used. |
| `qwan-studio update …` | Delegates to the verified app-update flow: `--check`, `--dry-run`, `--version VER`, `--channel stable|beta`, `--rollback`, `--offline`, `--force`, `--allow-downgrade`, `--require-signature`, `--trusted-keys FILE`, `--json`, `--plain`. Update is prebuilt-only and uses the same transaction/verification rules as this spec. |
| `qwan-studio project …` | Opens the project front door for the current or given directory. With no subcommand it opens the Studio project view on a TTY; non-interactive or `--plain`/`--json` mode prints the project snapshot/creation summary. Existing project lifecycle flags from the project front door (`--init`, `--template`, `--check`, `--repair-layout`, `--migrate`, `--dry-run`, `--json`, `--plain`) are accepted and documented by `qwan-studio project --help`. |
| `qwan-studio <unknown>` | Usage error on stderr, exit `2`, with `qwan-studio --help` hint. |

The `--help`, `doctor`, `update`, and `project` subcommands MUST NOT require
Textual. They MUST work from a minimal terminal, CI, SSH, and read-only home
where applicable. They MUST NOT trigger a shell-out to a separate `qwan`
binary that could resolve to an unrelated installation; delegation happens
inside the same bundled application entry point.

### 3.2 Terminal and headless rules for the default action

- Full-screen TUI entry requires both stdin and stdout to be TTYs and
  `TERM` not equal to `dumb` unless `--tui` is explicitly forced.
- If stdin or stdout is not a TTY, the default action MUST NOT hang or emit
  raw alternate-screen escape codes. It exits `12` (`TUI_UNAVAILABLE`) with a
  one-line diagnostic on stderr and hints:
  `run 'qwan-studio --help'`, `run 'qwan-studio project --plain'`, or
  `run 'qwan-studio doctor --plain'`.
- If Textual or Rich is missing or fails to import, the default interactive
  action exits `12` with a diagnosis naming the missing dependency and the
  same plain-mode hints. The installer MUST ship these dependencies in the
  prebuilt artifact, so this is a damaged-installation state, not an expected
  install-time choice.
- On normal exit the terminal is restored. `SIGINT` while idle exits `130`
  after restoring the terminal; a graceful in-app cancel may exit `9` per the
  CLI contract. `SIGTERM` performs best-effort terminal restoration.
- `NO_COLOR` and `TERM=dumb` reduce styling for non-full-screen output; the
  full-screen TUI explicitly handles reduced-color/ASCII tiers per
  `docs/spec/cli-stack.md`.
- `QWAN_STUDIO_NO_SPLASH=1` or `QWAN_NO_SPLASH=1` suppresses the splash.
- `QWAN_STUDIO_COMMAND` MAY override the executable name used in internal
  hints, but MUST NOT cause execution of an external binary.

### 3.3 Compatibility commands

- `qwan` MUST remain installed and provide the existing CLI command surface
  (`qwan studio`, `qwan doctor`, `qwan update`, `qwan uninstall`,
  `qwan completions`, project/init commands, and the rest of the CLI).
- `qwan-tui` SHOULD remain installed as a compatibility alias equivalent to
  `qwan-studio` on TTY and `qwan studio` otherwise. New documentation MUST use
  `qwan-studio`.
- The installer's verification step MUST check `qwan-studio --version` and
  `qwan-studio --help`; it MUST also check that `qwan --version` resolves
  inside the same installed payload version.
- `qwan-studio` MUST NOT be a shell script that locates `qwan` via `PATH`.
  Its launcher resolves the bundled entry point from its own real path.

### 3.4 Exit codes

The installer scripts and `qwan-studio` use the CLI exit-code table from
`docs/spec/cli-commands.md`:

| Code | Meaning in installer/update context |
|---:|---|
| 0 | Success, up to date (`--check`), or dry-run plan produced. |
| 1 | Operation failed after starting (unexpected I/O error, verification probe failure, partial post-commit warning escalated by strict mode). |
| 2 | Usage error, unsupported flag combination, or confirmation required in non-interactive mode. |
| 3 | Missing or invalid QWAN configuration where configuration is required. |
| 4 | Requested artifact, version, release, rollback target, or path not found. |
| 5 | Conflict: busy lock, existing incompatible install, version older than current without `--allow-downgrade`, or a path that is not installer-managed. |
| 6 | Permission denied or read-only location. |
| 7 | Bundled runtime/backend unavailable or incompatible after install; optional native tool missing when explicitly required. |
| 8 | Integrity failure: checksum, signature, manifest, archive traversal, or payload mismatch. |
| 9 | Operation cancelled by the user before commit. |
| 10 | Transport failure: download, TLS, DNS, timeout, or offline cache miss. |
| 11 | Partial multi-item result (used only where a documented batch operation reports per-item status). |
| 12 | TUI unavailable: no TTY, Textual/Rich missing, or terminal unsupported. |
| 14 | Unsupported platform, architecture, libc, or filesystem semantics. |
| 130 / 128+N | Interrupted by signal after cleanup. |

Integrity failures MUST always be `8` and MUST leave the prior installation
untouched. A missing release asset is `4`; a forbidden unauthenticated
transport is `2` when caused by a forbidden flag and `10` when the transport
itself fails. Warnings do not change a successful exit code unless `--strict`
is specified.

---

## 4. Filesystem layout

### 4.1 Directory model

The installer separates immutable application payloads from user data and
configuration. This keeps uninstall and upgrade safe and lets user models and
projects survive every installer operation.

| Role | Default path | Override | Contents |
|---|---|---|---|
| Prefix | `$HOME/.local` | `--prefix DIR`, `QWAN_PREFIX` | Base for managed binaries, libraries, and shared assets. |
| Bin dir | `$PREFIX/bin` | `--bin-dir DIR`, `QWAN_BIN_DIR` | `qwan-studio`, `qwan`, `qwan-tui` launchers (usually relative symlinks into `current`). |
| Library root | `$PREFIX/lib/qwan` | derived from prefix; `QWAN_LIB_DIR` for staging/tests | Versioned immutable payloads, `current` pointer, transaction staging, installer manifest/state, lock. |
| Shared assets | `$PREFIX/share/qwan` | derived from prefix | Static completions, man pages, notices/readme shipped with the app. |
| User config | `${XDG_CONFIG_HOME:-$HOME/.config}/qwan` | `--config-dir`, `QWAN_CONFIG_DIR` | User `qwan.json`, settings, non-secret preferences. |
| User data | `${XDG_DATA_HOME:-$HOME/.local/share}/qwan` | `--data-dir`, `QWAN_DATA_DIR` | Model registry, installed toolchains, user-managed artifacts, completion loaders. |
| User state | `${XDG_STATE_HOME:-$HOME/.local/state}/qwan` | `--state-dir`, `QWAN_STATE_DIR` | Session UI state, logs, update state/history pointers. |
| User cache | `${XDG_CACHE_HOME:-$HOME/.cache}/qwan` | `--cache-dir`, `QWAN_CACHE_DIR` | Downloaded release cache, update manifests, transient extraction cache. |

Notes:

- `$HOME/.local/share/qwan` is both the default user-data dir and the legacy
  v1 installer data dir. Version 2 keeps that path for user data and moves
  immutable payloads to `$PREFIX/lib/qwan` so data and installation can be
  independently preserved or removed.
- For a system prefix such as `/usr/local` or `/usr`, `LIB_DIR` and
  `SHARE_DIR` follow the prefix. Package managers use their native
  `/usr/lib/qwan` or store paths and MUST expose the same command names and
  read the same XDG config/data/state/cache locations at runtime.
- The installer MUST refuse `PREFIX=/` and any prefix that resolves to `$HOME`
  itself for managed removal safety. A system prefix requires explicit
  `--prefix` and appropriate write permission.
- Paths MUST be canonicalized to absolute paths without trailing slash for
  manifest storage. User-provided `~` is expanded once. Relative paths are
  resolved against the caller's current directory only for explicit path
  options; default paths under `$HOME` are absolute.
- Environment overrides used by the installer are listed in
  [`installer-platforms.md`](installer-platforms.md). Runtime product
  environment overrides (`QWAN_CONFIG`, `QWAN_DATA_DIR`, etc.) remain owned by
  the CLI/platform specs; the installer MUST record the effective dirs in its
  manifest so uninstall removes only what it installed.

### 4.2 Installed tree

```text
$PREFIX/
  bin/
    qwan-studio -> ../lib/qwan/current/bin/qwan-studio
    qwan        -> ../lib/qwan/current/bin/qwan
    qwan-tui    -> ../lib/qwan/current/bin/qwan-tui
  lib/qwan/
    current -> versions/2.0.0                 # atomic activation pointer
    versions/
      2.0.0/
        bin/qwan-studio                       # executable launcher
        bin/qwan
        bin/qwan-tui
        libexec/qwan/                         # bundled runtime and app files
        share/qwan/completions/               # canonical completion sources
        share/qwan/man/man1/qwan-studio.1
        share/qwan/man/man1/qwan.1
        share/qwan/notices/                   # shipped licenses/notices
        manifest.json                         # artifact content manifest
    staging/<txid>/                           # private, same filesystem
    backups/<txid>/                           # rollback backups during transaction
    install-manifest.json                     # what the installer owns/records
    state.json                                # current/previous version, digests, channel, install options
    .lock/                                    # directory lock with owner metadata
  share/qwan/
    completions/                              # optional copy of canonical completion assets
    man/man1/
    doc/qwan/
```

`current` MUST be a relative symlink so the prefix can be relocated or
mounted at a different absolute path without dangling inside the tree.
Per-file symlinks inside a payload are not permitted; payload files are
regular files with normalized modes.

If symlink creation is unsupported on a filesystem, the installer MUST fail
with exit `14` and a clear message rather than silently switching to a
copy-based launcher that breaks atomic upgrade. Package managers that own
`/usr/bin` may install regular wrapper scripts that locate the package store
installed path, but the shell installer contract requires the relative
symlink layout above.

### 4.3 Launcher requirements

`versions/<ver>/bin/qwan-studio` is a prebuilt executable or small POSIX
launcher shipped in the artifact. It MUST:

- Resolve its payload root from its own path with symlinks resolved
  (`readlink`/`realpath` semantics), never from the caller's `cwd`.
- Locate the bundled runtime under `../libexec/qwan` (relative to the
  version directory) and execute it with the bundled app.
- Not mutate `PYTHONPATH` globally or require the user to activate a virtual
  environment. It may set a private, process-local environment restricted to
  its payload root and user-writable cache directories.
- Work when invoked through `$PREFIX/bin/qwan-studio`, through `current`, or
  by absolute path to the versioned launcher.
- Propagate the child's exit code and signals; handle `exec` without leaving
  an extra shell process when possible.
- Not source user rc files, not write to the install tree at runtime, and not
  check for updates automatically on startup.

### 4.4 Ownership record

The installer's ownership record (`$LIB_DIR/install-manifest.json`, schema in
[`installer-artifacts.md`](installer-artifacts.md)) is the sole authority for
what may be replaced, rolled back, or removed. It records:

- schema and installer versions, artifact version, platform/arch, artifact
  filename, size, SHA-256, signature key id/fingerprint, and source URL with
  credentials stripped;
- effective prefix, bin, lib, share, config, data, state, and cache dirs;
- installed version directory, digest, payload file list (path, bytes,
  SHA-256, mode), launcher symlinks and their targets;
- every shell rc file modified, whether it was created by the installer, and
  the exact managed block identifier;
- completion asset paths installed and, if applicable, shell rc blocks;
- transaction id and commit timestamp (UTC, informational only).

The manifest MUST NOT contain secrets, bearer tokens, embedded URL
credentials, or private keys. URL query strings are redacted to scheme, host,
and path in the recorded source label.

---

## 5. Release artifact, checksum, and signature contract

### 5.1 Canonical artifact

Every release MUST publish per-platform prebuilt tar archives named:

```text
qwan-studio-<version>-<os>-<arch>.tar.gz
```

- `<version>` is the exact release semantic version without a leading `v`
  (`2.0.0`, `2.1.0-rc.1`).
- `<os>` is `linux` or `macos`.
- `<arch>` is `x86_64` or `arm64`.
- Archives are gzip-compressed POSIX/ustar-compatible tar files with one
  top-level directory named after the artifact stem. No absolute paths, `..`
  components, device files, setuid/setgid bits, hard links, or symlinks
  escaping the archive root are permitted. Symlinks inside a payload are
  rejected by the installer extraction policy; the artifact carries regular
  files only.
- Artifact contents MUST be deterministic for a given source revision and
  toolchain: sorted entries, normalized modes (`0755` executable, `0644`
  other files, `0755` directories), fixed mtime (`SOURCE_DATE_EPOCH` or
  release mtime), normalized owner/group (`0:0` in archive metadata), and no
  timestamps/random IDs in generated metadata.

The complete required content, manifest JSON schema, release manifest,
signing formats, and package-manager mappings are normative in
[`installer-artifacts.md`](installer-artifacts.md). At minimum the archive
contains the relocatable payload tree from Section 4.2, a payload
`manifest.json`, completion assets for bash/zsh/fish, manual pages, and any
license/notice files required for redistribution.

### 5.2 Prebuilt rule

The archive is produced only by the release pipeline on trusted build hosts.
The installer MUST NOT synthesize, rebuild, patch binaries, install Python
packages, or run package manager hooks to complete missing artifact content.
If an artifact lacks a required launcher, bundled runtime, or declared file,
the installer rejects it with exit `8` (integrity) or `14` (platform
incompatibility) and leaves the existing installation intact. There is no
source-build fallback.

### 5.3 Checksum contract

- SHA-256 is REQUIRED for every published artifact and for every file listed
  in the payload `manifest.json`.
- The release publishes `SHA256SUMS` in the release base alongside the
  artifact and bootstrap script. Lines are canonical lowercase
  `<64-hex><two spaces><filename>`, sorted by filename, with LF endings.
  CRLF, duplicate filenames, comments other than `#` lines, malformed digests,
  and path-bearing names are rejected for new releases; the installer's
  compatibility parser MAY accept legacy `digest *filename` and BSD
  `SHA256 (file) = digest` formats but MUST normalize and validate the digest
  and exact base filename.
- The artifact filename in the checksum entry MUST equal the artifact's base
  filename selected for the detected platform; directory prefixes or `./`
  are stripped before comparison but traversal-bearing paths are rejected.
- A user may pin the digest directly with `--sha256 HEX` or `QWAN_SHA256`.
  A directly supplied digest MUST be a 64-hex SHA-256 and is checked even if
  the checksum file is also available. Conflicting values between pinned
  digest and checksum/signature input fail with exit `8`.
- The installer MUST compute the digest over the exact downloaded bytes
  before extraction. Streaming verification into extraction is allowed only
  if extraction is entirely inside private staging and no file is activated
  until the full digest matches; the reference flow verifies the completed
  file first.
- Hash tool selection MUST use available SHA-256 implementations
  (`sha256sum`, `shasum -a 256`, `openssl dgst -sha256`, `sha256`) and fail
  with exit `1`/`8` if none is available or the tool output is malformed.
  Tools MUST not be downloaded by the installer.

### 5.4 Signature and trust hooks

- Release checksum files MUST carry a detached Ed25519 signature
  (`SHA256SUMS.sig`, format in `installer-artifacts.md`). The signature is
  over the exact bytes of `SHA256SUMS`; it is verified against trusted public
  keys before the signed checksum entry is used.
- The installer ships with at least one pinned release public-key fingerprint
  for the official channel, or fetches it through the same signed bootstrap
  distribution in a way documented by the release (for example a signed
  installer script with embedded key). Key selection is by key id/fingerprint
  and MAY include multiple active keys for rotation.
- Default policy:
  - Official HTTPS `curl | sh` and `--version` installs MUST verify the
    checksum-file signature with a pinned/trusted key. Missing, unknown,
    expired, or invalid signatures fail with exit `8` unless the user
    explicitly selects a local/offline override.
  - `--trusted-keys FILE` / `QWAN_TRUSTED_KEYS` supplies an Ed25519 public-key
    file or JSON trust store using the format in `installer-artifacts.md`.
    Multiple keys MAY be supplied; at least one trusted key must verify the
    checksum signature.
  - `--require-signature` forces the default strict policy and makes absence
    of a signature an error even for local paths.
  - `--no-signature` is an explicit, high-visibility opt-out for air-gapped
    staging or mirrored artifacts. It MUST still verify SHA-256, MUST print a
    warning to stderr naming the unsigned artifact, and MUST NOT be implied by
    any other flag. It is never allowed for an official network default.
- Signing keys are never bundled into the artifact or installed client.
  Verification uses public keys only. Revocation/rotation is handled by
  publishing a new signed key set and installer script; old keys are retired
  in a release note and trust-store update.
- Signature availability MUST NOT break offline local installs that pass an
  explicit trusted key or `--no-signature` with a pinned digest. The exact
  trust algorithm and canonical key encoding live in
  [`installer-artifacts.md`](installer-artifacts.md).

### 5.5 Verification order

The reference flow MUST perform checks in this order and stop at the first
failure:

1. Parse flags/environment and reject conflicting or unsafe combinations.
2. Detect platform, architecture, libc/terminal constraints, and validate the
   target prefix and writable directories.
3. Acquire the install lock (unless pure `--dry-run`).
4. Resolve release/version/artifact URL and checksum source without executing
   anything from the artifact.
5. Download artifact, checksum file, and signature into a private temporary
   directory (`mktemp -d`, mode `0700`, cleaned by trap).
6. Verify SHA-256 of the artifact against the user-pinned digest and/or the
   selected checksum entry.
7. Verify the checksum signature against the trusted key set (unless policy
   explicitly allowed an unsigned local override).
8. Extract into private staging after archive-member safety checks; reject
   unsafe entries, oversize archives, or count/size limit violations.
9. Validate payload `manifest.json`, verify every listed payload file digest
   and size, reject unlisted extra files, and normalize modes.
10. Check compatibility metadata (minimum OS, bundled runtime, required
    files/features) before touching the active tree.
11. Install the version tree into `$LIB_DIR/versions/<version>`, then verify
    `qwan-studio --version` and `qwan-studio --help` from the staged launcher.
12. Atomically activate `current`, update launchers, PATH/completion blocks,
    and ownership manifest; commit transaction.
13. Clean up temporary/staging data and prune obsolete versions per policy.

Failure before step 12 MUST restore every modified path and leave the prior
installation fully functional. Failure at the commit boundary MUST be
recoverable from the transaction journal so the next invocation reports and
repairs a consistent state.

---

## 6. Bootstrap (`curl | sh`), PATH, and shell integration

### 6.1 Bootstrap flow

The canonical bootstrap is a POSIX `sh` script published in the release
assets (and mirrored with the release). It supports `sh`, `dash`, `ash`, and
`bash` in POSIX mode; it MUST NOT rely on `bash` arrays, `[[`, process
substitution, or other non-POSIX features.

```sh
curl -fsSL https://example.invalid/qwan/install.sh | sh
curl -fsSL https://example.invalid/qwan/install.sh | sh -s -- --version 2.0.0
wget -qO- https://example.invalid/qwan/install.sh | sh -s -- --no-modify-path
```

Requirements:

- `-fsSL` behavior for `curl` and `-qO-` for `wget` are documented; the
  installer itself MUST NOT require a specific downloader if a local
  artifact/`file://` URL is used. When downloading, it chooses `curl` then
  `wget` (overridable by `QWAN_DOWNLOADER=curl|wget`) and MUST enforce TLS
  verification and redirect limits. `--insecure`/`-k`, HTTP for
  non-loopback release bases, and arbitrary post-download scripts are not
  permitted.
- Because stdin is occupied by the script when piped, the installer MUST NOT
  read interactive confirmation from stdin. Child commands inherit stdin
  redirected from `/dev/null`. `--yes` is accepted and is the default for a
  normal install (installing software the user explicitly requested does not
  prompt). Destructive operations such as uninstall require `--yes` in
  non-interactive contexts and fail with exit `2` otherwise.
- The script MUST be safe to run from a checkout via `sh scripts/install/install.sh`
  or `bash scripts/install/install.sh`, with the same options and environment
  behavior. `install.bash` remains a thin strict-mode launcher and MUST NOT
  diverge in behavior.
- The script MUST NOT `cd` into the caller's directory or assume a checkout;
  all defaults come from environment, flags, and its embedded release
  defaults. It MUST work when invoked with a relative path or through a pipe.
- The script's own integrity MAY be verified out-of-band by release notes or
  a detached signature, but the script is bootstrap glue only: the artifact
  and its checksum/signature are always verified independent of the script's
  delivery path. The script MUST NOT execute any file downloaded before
  checksum/signature verification.
- All temporary files live in a private `mktemp -d` directory (mode `0700`)
  under `${TMPDIR:-/tmp}`, with `umask 077` while staged. Cleanup via
  `trap` on EXIT/INT/TERM/HUP; signals exit `130`/`143`/`129` respectively.
  Never write to a world-writable shared filename or leave backup files in
  the prefix on success.
- Defaults for the current release are embedded in the script: the release
  repository base URL, channel (`stable`), default pinned version, release
  public key(s), artifact name template, and checksum filename
  (`SHA256SUMS`). A new release updates these values together.
- Download timeouts, bounded retries (for transient transport errors only),
  and a maximum artifact size MUST be enforced. HTTP error pages are never
  treated as artifacts; digest/signature verification catches any unexpected
  body.
- `--dry-run` performs no network access and no filesystem mutation; it
  prints the resolved platform, version, artifact URL, checksum source,
  install dirs, existing installation, and planned PATH/completion actions.
  Dry-run exits `0` for a valid plan even if the remote asset is absent. It
  MUST also work with `--uninstall --dry-run` and `--update --dry-run`.
- HTTPS is REQUIRED for network installs except loopback test mirrors.
  `file://` URLs and absolute/relative local paths are allowed for offline
  staging and MUST still pass checksum verification (and signature unless
  explicitly overridden). URL credentials are rejected; authorization
  headers are not accepted by the installer CLI.

### 6.2 Platform detection summary

Exact detection rules and test vectors are normative in
[`installer-platforms.md`](installer-platforms.md). The shell installer MUST
derive:

- OS from `uname -s`: `Linux` → `linux`, `Darwin` → `macos`. WSL2 reports
  `Linux` and is accepted as Linux; WSL1, Android/Termux, native Windows
  shells, and unknown kernels fail with exit `14` before any mutation.
- Architecture from `uname -m`: `x86_64`/`amd64` → `x86_64`,
  `aarch64`/`arm64` → `arm64`. 32-bit x86, armv7, big-endian, and unknown
  architectures fail with exit `14`. macOS Rosetta detection follows the
  platform document and prefers a native arm64 artifact when the host is
  capable, with `QWAN_ARCH`/`--arch` available only as an explicit staging
  override that must still match the artifact and launcher probe.
- Linux libc/flavor checks reject musl-only environments unless a musl
  artifact variant is explicitly published and selected; the standard
  artifact targets glibc per the platform matrix. The artifact
  `manifest.json` declares minimum OS/libc/runtime requirements and the
  installer checks them before activation.
- Detection overrides `QWAN_OS` and `QWAN_ARCH` exist for packaging tests and
  offline staging; they MUST NOT bypass compatibility verification of the
  extracted artifact or signature/checksum checks.

### 6.3 PATH handling

The installer MUST make `qwan-studio` invokable by name in new interactive
shells unless `--no-modify-path` / `QWAN_NO_MODIFY_PATH=1` is set or
`$BIN_DIR` is already reachable on the current `PATH`.

- Detection: split `PATH` on `:` without globbing; consider `$BIN_DIR` present
  only on an exact component match after removing trailing slashes. A
  relative PATH component does not count as a match.
- Supported shells and rc targets:
  - bash: existing `~/.bashrc`; if running on macOS and `~/.bash_profile`
    exists, prefer/update `~/.bash_profile` as well when it is the login
    startup file; if neither exists and the invoking shell is bash, create
    `~/.bashrc`.
  - zsh: `${ZDOTDIR:-$HOME}/.zshrc`; create only when zsh is the invoking
    shell or the file already exists.
  - fish: `${XDG_CONFIG_HOME:-$HOME/.config}/fish/config.fish`; update when
    the file exists, fish is installed, or the invoking shell is fish.
  - Other POSIX shells (`sh`, `dash`, `ksh`): do not guess an rc file; print
    the `export PATH=...` instruction unless `--rc-file PATH` is explicitly
    supplied.
- Managed block: exactly one block delimited by
  `# >>> qwan initialize >>>` and `# <<< qwan initialize <<<`. The block
  prepends `$BIN_DIR` only if it is absent:
  - POSIX shells use `case ":${PATH}:" in *":<quoted>:"*) ;; *)
    PATH="<quoted>:${PATH}"; export PATH ;; esac` with shell-safe quoting.
  - fish uses `if not contains -- '<dir>' $PATH; set -gx PATH '<dir>' $PATH;
    end`.
- Idempotency: re-running replaces the existing managed block in place and
  leaves all bytes outside the block unchanged. If the block is already
  equivalent, no write occurs. Never append a second block; never rely on
  line numbers.
- Safety: preserve file mode, ownership, and symlink target (write through
  the existing file, never replace a user's symlink with a regular file in a
  way that loses its target). Make a backup in the transaction staging dir
  before modifying, restore on rollback, and verify the written content.
  Never touch rc files when `--no-modify-path` is set. Never edit system-wide
  `/etc/profile*`. If an rc file exists but is unreadable/unwritable, fail
  with exit `6` before activation and name the file (or, only when
  `--no-modify-path` is requested, skip it).
- Uninstall removes only the managed block (and removes an installer-created
  rc file only if it is now empty); it MUST preserve user content and other
  tools' blocks.
- The installer prints a hint to open a new shell or run
  `export PATH="$BIN_DIR:$PATH"` after modifying rc files. It cannot update
  the parent shell's PATH.

### 6.4 Shell completions

Completions are shipped as prebuilt static assets in the artifact and
installed without generating or invoking the binary at shell startup.

- Canonical sources: `share/qwan/completions/qwan-studio.{bash,zsh,fish}` and
  corresponding `qwan.{bash,zsh,fish}` scripts. Bash and zsh scripts must be
  valid for their target shells; fish uses `complete -c qwan-studio ...`
  declarations. Each script covers the top-level command, `--help`,
  `--version`, `doctor`, `update`, `project`, and common flags/subcommands
  from the public CLI spec without invoking network or expensive work.
- Install locations:
  - Package-manager installs use the standard system paths documented in
    [`installer-platforms.md`](installer-platforms.md)
    (`/usr/share/bash-completion/completions/`,
    `/usr/share/zsh/site-functions/` or vendor completions,
    `/usr/share/fish/vendor_completions.d/`).
  - User installs copy canonical assets under
    `$PREFIX/share/qwan/completions/` and, when shell integration is enabled,
    load them from one managed completion block per rc file delimited by
    `# >>> qwan completions >>>` / `# <<< qwan completions <<<`:
    - bash: `. "$PREFIX/share/qwan/completions/qwan-studio.bash"` and
      `qwan.bash`, guarded by file-readable check; this is used because
      `$PREFIX/share` is not automatically scanned by all bash-completion
      installations. If the standard user bash-completion directory exists
      under `$XDG_DATA_HOME/bash-completion/completions/`, the installer MAY
      additionally link/copy assets there and record the files.
    - zsh: prepend `$PREFIX/share/qwan/completions` (containing `_qwan-studio`
      and `_qwan`) to `fpath` inside the managed block, then `autoload -Uz
      compinit` only if not already initialized, or rely on the user's
      existing compinit without reinitializing it.
    - fish: copy or link `qwan-studio.fish` and `qwan.fish` into
      `${XDG_CONFIG_HOME:-$HOME/.config}/fish/completions/` (fish
      auto-loads); record installed files so uninstall removes only
      installer-created links/files and preserves user-edited files.
- The completion block is idempotent, independent of the PATH block, removed
  by uninstall, and suppressed by `--no-modify-path`/`--no-completions`.
- Completion scripts MUST NOT contain absolute build-machine paths or call
  the CLI at shell startup to print a dynamic script. Dynamic completion
  helper modes, if any, are invoked only during actual completion and must
  remain local and fast.
- Completion assets are verified as part of the artifact manifest like all
  other files. Missing completion assets in an artifact are a packaging
  defect (warning if optional, integrity failure if declared in manifest).

---

## 7. Options, version pinning, and idempotency

### 7.1 Installer option surface

The shell installer and the product update command share names and semantics
where they overlap. Required install-time options:

| Option | Environment | Meaning |
|---|---|---|
| `--prefix DIR` | `QWAN_PREFIX` | Install prefix; default `$HOME/.local`. |
| `--bin-dir DIR` | `QWAN_BIN_DIR` | Executable dir; default `$PREFIX/bin`. |
| `--data-dir DIR` | `QWAN_DATA_DIR` | User data dir; default XDG data `qwan`. |
| `--config-dir DIR` | `QWAN_CONFIG_DIR` | User config dir; default XDG config `qwan`. |
| `--state-dir DIR` | `QWAN_STATE_DIR` | User state dir; default XDG state `qwan`. |
| `--cache-dir DIR` | `QWAN_CACHE_DIR` | User cache dir; default XDG cache `qwan`. |
| `--version VER` | `QWAN_VERSION` | Exact release version to install. Without a value, prints the installer version and exits 0. `latest` resolves once via the signed release manifest. |
| `--channel stable\|beta` | `QWAN_CHANNEL` | Release channel; default `stable`. Cannot combine with an exact `--version` except to validate channel eligibility. |
| `--release-url URL` | `QWAN_RELEASE_URL` | Release base (HTTPS or local directory/`file://`). |
| `--artifact-url URL\|PATH` | `QWAN_ARTIFACT_URL` | Exact artifact source; overrides computed name/base. |
| `--asset NAME` | `QWAN_ASSET_NAME` | Artifact base filename under release base. |
| `--checksum-url URL\|PATH` | `QWAN_CHECKSUMS_URL` | Checksum file source; default `<release-base>/SHA256SUMS`. |
| `--sha256 HEX` | `QWAN_SHA256` | Pinned artifact SHA-256. |
| `--trusted-keys FILE` | `QWAN_TRUSTED_KEYS` | Public-key trust store for signature verification. |
| `--require-signature` | `QWAN_REQUIRE_SIGNATURE=1` | Require valid signature even for local artifacts. |
| `--no-signature` | `QWAN_NO_SIGNATURE=1` | Explicit unsigned local override; checksum still required. |
| `--no-modify-path` | `QWAN_NO_MODIFY_PATH=1` | Skip shell rc PATH edits; print instructions. |
| `--no-completions` | `QWAN_NO_COMPLETIONS=1` | Do not install/activate completion integration. |
| `--rc-file PATH` | `QWAN_RC_FILE` | Explicit rc file target (repeatable); overrides shell detection. |
| `--upgrade`, `--update` | — | Upgrade/reinstall existing install (default behavior when an install exists). |
| `--force` | — | Repair/replace an existing version even if files were modified; verify first. |
| `--allow-downgrade` | — | Permit installing an older version than the active one. |
| `--rollback` | — | Activate the previously installed version; no download. |
| `--dry-run`, `-n` | — | Print plan; zero filesystem/network mutation. |
| `--uninstall` | — | Remove installer-owned installation per Section 9. |
| `--yes`, `-y` | — | Non-interactive confirmation acceptance where needed. |
| `--verbose`, `-v` / `--debug` | — | Human diagnostics; never prints secrets; debug may trace shell commands. |
| `--json` | — | Machine-readable plan/result for automation where supported. |
| `--help`, `-h` | — | Usage. |

`--version` with no value printing installer version is a compatibility
behavior; automation selecting a release MUST use `--version=VER` or pass a
value to avoid ambiguity.

Rules:

- CLI flags override environment variables; explicit directory flags
  override derived defaults. Environment values are parsed strictly: an empty
  value is treated as unset unless the option is a path where empty is a
  usage error. Boolean environment values accept `1/0/true/false` only.
- `--no-signature` and `--require-signature` are mutually exclusive (exit 2).
- `--rollback` with `--version`/`--artifact-url`/`--sha256` is a usage error
  (exit 2). `--rollback` only activates a locally retained verified version.
- Unknown options, missing option values, empty paths, relative system
  prefixes, and conflicting options fail with exit 2 before any mutation.
- Secrets are never accepted as flags or persisted. URLs containing userinfo
  are rejected; query strings in recorded source metadata are redacted.

### 7.2 Version selection and pinning

- A normal install selects a **specific immutable version**. The bootstrap
  script embeds a default release version and trust keys; absent
  `--version`/`QWAN_VERSION`, the installer installs that exact default and
  records both version and artifact SHA-256 in the manifest/state.
- `--version latest` (or `--channel beta` with latest resolution) queries the
  signed release manifest once, resolves to an exact version plus artifact
  digest, and records that resolved version; it MUST reject unsigned or
  ambiguous channel pointers. Resolution is never repeated mid-install.
- Version syntax is SemVer 2.0 excluding build metadata as an ordering key:
  `MAJOR.MINOR.PATCH` with optional `-prerelease`. Leading `v` is accepted on
  input and stripped. Wildcards/ranges are not accepted for pinning.
- `--channel` membership is checked against the signed release manifest. An
  exact version not present in the channel or with no artifact for the
  detected platform fails with exit `4`, not a fallback to another version.
- Upgrade/downgrade ordering uses SemVer precedence. Equal version with equal
  digest is an idempotent reinstall/no-op; equal version with a different
  digest is an integrity/conflict failure unless `--force` is given and the
  new digest is explicitly verified. Downgrade requires
  `--allow-downgrade` and is recorded in state history.
- Version directories are immutable after commit. Reinstalling a version
  with a different digest MUST use `--force` to replace its directory
  through a new staged transaction; without `--force` it fails before
  activation.
- State records the exact requested selector (`2.0.0`, `latest`), resolved
  version, channel, artifact digest, key fingerprint, and timestamp. The
  resolved fields are authoritative for rollback and uninstall.

### 7.3 Idempotency

A repeated invocation with identical effective options, target version,
artifact digest, and PATH/completion choices MUST converge:

- If the active version, digest, launchers, completion assets, manifest, and
  managed rc blocks already match, the installer performs no writes to the
  payload/configuration (except an optional informational state refresh) and
  exits `0` with a message such as `qwan-studio 2.0.0 is already installed`.
- Reproduced files are byte-identical and permission-identical. No duplicate
  version directories, staging dirs, backups, PATH blocks, completion blocks,
  manifest entries, or completions files are created.
- Replaced shell rc blocks are updated in place using marker matching; files
  with unchanged content are not rewritten (preserving mtime).
- If installed files for the active version were modified or deleted, a
  normal rerun detects the drift before activation and fails with exit `8`
  unless `--force` repairs/reinstalls from the verified artifact. It MUST NOT
  silently treat modified files as healthy.
- A no-op reinstall MUST still confirm the launcher resolves within the
  managed version directory and that ownership manifest/state are consistent.
  If state is missing but a valid managed current version exists, the
  installer reconstructs state from payload manifest + symlink inspection
  only if integrity checks pass; otherwise it requires `--force` and backs up
  the unknown state.
- Concurrent installers are serialized by the lock in Section 8.1; a second
  process that cannot acquire the lock fails with exit `5` (busy) rather than
  corrupting state.

---

## 8. Transactions, upgrade path, and rollback

### 8.1 Locking and concurrency

- All mutating operations on a prefix acquire an exclusive lock at
  `$LIB_DIR/.lock/` using atomic `mkdir` plus an owner file containing PID,
  transaction id, UTC start time, and command kind. `flock` MAY be used in
  addition but not instead of a portable lock.
- Lock acquisition retries briefly (for example up to 2 seconds) and then
  fails with exit `5` naming the owner PID and lock path. A lock whose owner
  PID no longer exists and whose age exceeds a conservative stale threshold
  MAY be broken only if the transaction journal shows no active state; if
  uncertain, fail safely and tell the user how to inspect it.
- `doctor` is read-only and does not require the lock. `update --check`,
  `--dry-run`, and `qwan-studio --version/--help` do not acquire the
  mutation lock.
- The lock is released on normal exit and via trap on error/signal. Locks
  never reside in `/tmp` for a prefix; two different prefixes have
  independent locks.

### 8.2 Transaction journal and staging

- Every mutation runs inside a transaction id (`UTC timestamp + random hex`
  or ULID-like sortable id) recorded in
  `$LIB_DIR/staging/<txid>/journal.json` before the first write outside
  temporary staging.
- Staging MUST be on the same filesystem as the versions directory so
  directory renames are atomic. If `$LIB_DIR/staging` cannot be created or is
  on a different device, fail with exit `6`/`1` before touching active
  paths.
- Journal phases: `prepared` → `staged` → `verified` → `activating` →
  `committed` (or `rolling_back` → `rolled_back`). Each phase records the
  backup paths and target paths in deterministic order.
- Before replacing any existing file, symlink, `current` pointer, launcher,
  manifest, state, or rc file, copy/record it in
  `$LIB_DIR/backups/<txid>/` with its mode and symlink target (do not follow
  symlinks when copying). New paths are recorded as absent.
- Activation steps are ordered from least to most critical:
  1. place the new immutable `versions/<version>` directory;
  2. verify staged `qwan-studio` via its staged launcher (`--version`,
     `--help`) with stdin closed and no network;
  3. atomically switch `current` using `ln -s` to a temporary symlink in
     `$LIB_DIR` followed by `mv -Tf`/`rename` (fallback: create temp link and
     `mv`, never `ln -sfn` directly over an existing target);
  4. ensure stable `bin` launchers point to `current/bin/...` (create or
     repair only managed paths);
  5. update completion assets/blocks;
  6. update rc PATH blocks;
  7. write new `install-manifest.json` and `state.json` atomically
     (temp file in same directory + fsync + rename), `install-manifest.json`
     last as commit marker;
  8. mark journal `committed`.
- Before step 3, existing installation is untouched. If any step fails, run
  reverse-order restore from backups, remove newly created version
  directory and empty created dirs, and leave old `install-manifest.json` /
  `current` intact. Return a non-zero code with the failure category.
- If the process is killed mid-transaction, the next mutating invocation (or
  `doctor` detection) reads the journal: phases before `activating` clean
  staging; phases during `activating` restore backups or if already
  `committed` finish cleanup. Recovery is idempotent and never deletes a
  committed version. `--dry-run` and read-only commands never recover by
  mutating; they report the pending transaction and remediation.
- After commit, cleanup removes staging/backups for the transaction and
  prunes old versions per retention, but only after the new manifest is
  durable. Cleanup failures are warnings, not rollback triggers.

### 8.3 Upgrade path

Upgrade is the default when any installer-managed installation exists at the
prefix:

1. Read `install-manifest.json` and `state.json`; validate schema and paths.
   If they are corrupt, fail with exit `8` and suggest `--force` or explicit
   uninstall with backup.
2. Compare target SemVer with current: same version + same digest is
   idempotent no-op; newer proceeds; older requires `--allow-downgrade`.
3. Fetch/verify/stage the new version as in Section 5.5. Old version remains
   active throughout download and staging.
4. Install new version directory (same version replacement requires `--force`
   and still validates before swap).
5. Atomically switch `current`; retain the previous version directory and
   record it as `previous` in `state.json` for rollback. Default retention is
   current plus at least one previous version; if multiple older versions
   exist, prune versions older than the retained set except `previous`.
6. Update launchers/completions/PATH only if their desired content changed;
   apply new ownership manifest atomically.
7. Print previous → new version and rollback hint
   (`qwan-studio update --rollback`). Running `qwan-studio` processes are not
   restarted; the new command takes effect for new invocations. A running
   process continues with its already-mapped version tree, which must remain
   until no lock/retention rule allows removal.

The update command (`qwan-studio update`) MUST use the same lock, artifact
verification, staged payload layout, atomic `current` switch, state, and
rollback semantics as the shell installer. It MUST NOT maintain a second
incompatible install root or silently replace a shell-installer-managed
installation with a different layout. `--check` is read-only, reports
current/available/downgrade/up-to-date, and exits `0` when comparison succeeds
even if an update is available. `--offline` uses only verified cached
artifacts/signed manifests and fails `10` on cache miss.

#### Legacy v1 installer migration

A legacy v1 install is detected by a valid
`$DATA_DIR/install-manifest` (tab-separated `# qwan-install-manifest v1`)
and/or `$BIN_DIR/qwan` pointing to installed files without the v2
`$LIB_DIR` layout. Upgrade MUST:

- Back up the legacy manifest, rc files, and replaced launchers before
  changes; never assume the v1 manifest's paths are safe without checking
  containment under the current/legacy bin/data/config roots.
- Install the v2 versioned payload and `qwan-studio` command; verify staged
  commands before switching.
- Remove only legacy installer-managed `qwan`, optional `qwan-compile`/
  `qwan-run` launchers and payload directories that are recorded in the
  v1 manifest, are not part of the new installation, and are not user data.
  Preserve config, models, and unrelated files in the legacy data dir.
- Migrate the rc PATH block markers in place (same `qwan initialize`
  markers) without duplicating them; keep completion blocks managed.
- Write v2 manifest/state recording migration source and legacy paths
  cleaned. On failure before commit, restore legacy launchers/rc/manifest so
  the old installation still works. A downgrade/compat path back to v1 is not
  promised after a successful v2 migration; rollback is to the previous v2
  version plus reinstall of v1 artifact if needed.

### 8.4 Rollback semantics

- `qwan-studio update --rollback` and `install.sh --rollback` activate the
  version recorded as `previous` in state. The target version directory MUST
  still exist and pass payload manifest digest verification before
  activation; rollback never downloads and never compiles.
- Activation uses the same locked transaction and atomic `current` swap. On
  success, current and previous are swapped (so rolling back twice returns
  to the newer version if both remain). Exit `4` if no previous version
  exists; exit `8` if its files are corrupt; exit `5` if busy.
- Rollback restores the previous launchers via the stable `current` symlink;
  if rc/completion blocks differ between versions, regenerate them from the
  active version's shipped assets (recorded in manifest). User rc content
  outside managed blocks is never changed.
- A failed upgrade before commit is automatically rolled back; no user
  action is required beyond reading the error. A crash requiring journal
  recovery is resolved on the next mutating command; `--rollback` can also
  trigger recovery first.
- Uninstall is not undoable by rollback; after uninstall, reinstall the
  desired version from its pinned artifact digest if needed. Removed files
  are retained in the private transaction backup only until uninstall
  commits, then deleted.

### 8.5 Signals and interruption

- `INT`, `TERM`, and `HUP` traps set a cancel flag, refuse to start new
  phases, run rollback/cleanup, and exit `130`/`143`/`129` respectively.
  Before activation begins, rollback is just staging cleanup. During
  activation, rollback restores prior state and removes new artifacts.
- A second signal during rollback forces immediate exit without claiming
  success; the journal remains for next-run recovery. Never print success
  after an interrupted commit unless the commit marker was durably written.
- Child processes spawned for verification are waited on and killed; no
  background daemon is left behind by the installer.

---

## 9. Uninstall and reversibility

### 9.1 Entry points

Uninstall is available through:

```sh
sh install.sh --uninstall [--yes] [--dry-run]
qwan uninstall [--yes] ...            # product CLI; managed toolchains/state
qwan-studio update --uninstall        # convenience alias for the installer removal flow
scripts/uninstall/uninstall.sh ...
```

The shell `--uninstall` flow and `qwan-studio update --uninstall` MUST share
the ownership manifest and removal rules in this section. `qwan uninstall`
remains the CLI command for managed toolchain/model components; its `--purge`
extension removes QWAN-owned user config/state/cache per its CLI contract but
MUST still never remove project files. Package-manager installs are removed by
the package manager, not by a bundled uninstaller; their post-remove scripts
must not delete user config/data/models.

### 9.2 Default removal semantics

Default uninstall removes only installer-owned artifacts:

- `$LIB_DIR/versions/<all managed versions>` and `$LIB_DIR/current`;
- stable launchers in `$BIN_DIR` that are recorded as managed and still point
  to the managed `current/bin/...` target;
- installer-created completion assets and completion blocks;
- the managed `qwan initialize` PATH block in recorded rc files (plus common
  rc locations where the exact managed block marker is present); remove an
  rc file only if it was created by the installer and is now empty;
- transaction staging/backups and lock files belonging to the installer;
- `$LIB_DIR/install-manifest.json` and `$LIB_DIR/state.json` last;
- empty installer-created directories (`$LIB_DIR`, `$SHARE_DIR/qwan`, and
  their parents only if they were recorded as created and are empty). Never
  `rmdir` a non-empty directory and never remove `$HOME`, `$HOME/.local`, or a
  user prefix root.

Default uninstall **preserves**:

- `$CONFIG_DIR` and all user configuration;
- `$DATA_DIR` including models, registry, adapters, datasets, toolchains, and
  user artifacts;
- `$STATE_DIR`/`$CACHE_DIR` unless explicitly purged (session state and
  downloaded caches may be removed only with flags);
- all project directories, `.qwan/` project state, and arbitrary user files;
- unrelated binaries, completions, and rc content.

Explicit purge flags:

- `--purge-config` removes the installer-known config dir contents only if it
  is inside the recorded QWAN config location and not a symlink escape;
  default keeps config.
- `--purge-cache` removes the installer-known QWAN cache directory.
- `--purge-data` is the only way to remove user models/registry/data and
  requires explicit confirmation plus a warning; it MUST never remove
  project files outside the QWAN data dir.
- `--purge` is accepted as the CLI compatibility alias where documented; for
  the shell installer define its exact scope in `--help` and never let it
  imply project deletion. If ambiguous, require the specific purge flags.

### 9.3 Manifest-driven safety

- The ownership manifest is the source of truth. Every path to remove MUST be
  within a recorded managed root (`bin`, `lib`, `share`, recorded rc files,
  or explicitly purged config/cache/data dirs), MUST be recorded with its
  kind, and MUST not be a directory itself unless recorded as an
  installer-created empty directory.
- Before removal, re-check symlinks: if a recorded launcher path no longer
  points to the managed target (the user replaced it with their own file or a
  different tool), skip it with a warning and preserve the user file. If a
  recorded tree contains symlinks, refuse to follow them; remove the link
  itself only if installed by the installer and recorded.
- Path traversal (`..`), relative paths in the manifest, duplicate entries,
  or paths outside the recorded roots are rejected as integrity errors
  (exit `8`) and nothing is removed. The manifest parser MUST not execute
  shell code; JSON only for v2.
- If no valid manifest exists:
  - `--dry-run` reports what could be detected;
  - without `--yes`/confirmation behave as non-interactive failure;
  - with explicit `--yes --force` remove only known launcher paths that are
    exact symlinks to `$LIB_DIR/current/bin/...`, known completion files
    created by this installer under canonical completion dirs, and exact
    managed rc blocks; never delete version trees found without a manifest,
    and list leftover paths for manual removal. Without `--force`, exit `4`
    or `5` with explanation rather than guessing.
- A missing/unreadable rc file on removal is a warning (continue with rest);
  a file that is unreadable due to permissions is reported, not silently
  overwritten.

### 9.4 Confirmation, dry-run, and reporting

- Uninstall is destructive and requires confirmation. On a TTY the prompt
  lists the install root/version, rc files to edit, and states that config,
  models, projects, and user data are preserved. Default answer is No.
- In non-interactive mode (`stdin` not a TTY, `--json`, or `--no-input`),
  `--yes` (or `--force` where documented) is REQUIRED; otherwise exit `2`
  with `E_CONFIRMATION_REQUIRED` and a hint to use `--dry-run` or `--yes`.
- `--dry-run` prints every path/block that would be removed, sizes when
  available, and preserved categories; it performs zero writes and requires no
  confirmation.
- On success print removed version(s) and preserved directories, and remind
  the user to restart their shell/hash table. With `--json`, emit a stable
  result object `{ok, command:"uninstall", data:{removed:[{path,kind}],
  preserved:[...], rc_updated:[...], dry_run, package_hint}}` and keep prompts
  on stderr.
- Removal is performed in reverse activation order with a journal: first
  managed rc/completion blocks (so shells stop loading removed assets), then
  stable launchers, then `current`, then version directories, then
  manifest/state last. Any failure before manifest removal attempts to restore
  removed user-edited rc files/launchers from transaction backup when safe;
  integrity invariants win over restoration if a path was linked to external
  data.
- Reversibility after successful uninstall is by reinstalling the same pinned
  artifact (same version/digest); user data/config/models survive and are
  rediscovered by the new installation. No hidden backup of removed payload
  remains outside private temp cleanup.

---

## 10. Permissions, safety, and dry-run requirements

### 10.1 Privilege and path safety

- Default user install MUST succeed without root and MUST NOT invoke `sudo`,
  `su`, `doas`, `pkexec`, or request credentials. If effective UID is `0`,
  the installer requires an explicit system intent (`--prefix /usr/local` or
  `--prefix /usr` or `--system`) and refuses an ambiguous root invocation
  into `/root/.local` or `/`. Containers running as root may pass
  `--prefix /usr/local` (or an explicit container prefix) plus
  `--no-modify-path` as needed.
- Prefix and managed directory validation rejects `/`, an empty path, `$HOME`
  itself, a path whose managed `bin`/`lib`/`share`/config/data/state/cache
  component would collide with a non-directory, and explicit paths containing
  NUL/newlines. Existing symlink components may be resolved for user XDG
  directories only after verifying the final root is stable; managed
  `$LIB_DIR` itself MUST NOT be a symlink at install start (a symlink there
  could redirect transaction writes). `current` is the only managed symlink
  allowed at that level.
- Never write through an untrusted world-writable parent in a way that allows
  symlink races: create staging with `mktemp -d`, use `mkdir -p` with explicit
  mode checks, use atomic temp+rename for file writes and symlink swaps, and
  re-check ownership/mode before activation. Refuse to use an existing
  world-writable install root owned by another user.
- Write check before mutation: verify target directories/files are writable
  by the current user (or fail `6` naming the path). Preflight free space
  requirement (artifact size + unpacked payload size with a safety margin)
  using available mechanism; if unavailable, continue and let extraction
  fail safely. Do not perform destructive cleanup to make space.
- File modes: installed directories `0755`, regular files `0644`, executable
  launchers and executables `0755`, private temp/staging/staging backups
  `0700`/`0600`, user config/state/cache dirs `0700` when created, user data
  dir `0755`. Strip setuid/setgid/sticky and group/other write bits from
  extracted payload files regardless of archive metadata. Installed files
  are owned by the invoking user. For system installs, do not `chown` to
  another user unless explicitly run by a package manager; preserve current
  ownership.

### 10.2 Archive and content safety

- Extract only into private staging after listing archive members. Reject:
  absolute paths, `..` path components, empty names, names with NUL/newline,
  symlinks/hardlinks/device nodes/FIFOs, duplicate entries, directory entries
  with unsafe modes, and paths escaping the top-level directory prefix.
- Enforce limits: maximum entry count (e.g. 20,000), maximum individual file
  size (512 MiB), maximum total uncompressed size declared in manifest and
  observed (e.g. 2 GiB) unless overridden by a verified manifest; reject
  oversized archives and compression bombs with exit `8` before exhausting
  disk. Streaming tar extraction MUST check each member before writing.
- Never execute scripts, post-install hooks, package manager commands, or
  binaries from the archive except the verified launcher probe from the
  staged `bin/qwan-studio` after full digest/manifest validation. That probe
  runs with a clean environment (`PATH` restricted, no inherited
  `PYTHONPATH`/`PYTHONHOME`, stdin `/dev/null`, no network requirement) and
  only `--version`/`--help`.
- Environment hardening for shell commands: quote all variables with
  positional parameter expansion/printf, never `eval` downloaded content,
  never use unquoted globbing for removal, set `IFS` carefully in loops over
  paths that may contain spaces/globs, handle paths with spaces and leading
  `-` (use `--` for commands that support it), and never rely on `local` in
  POSIX `sh`.
- Downloaded content is untrusted input: checksum and signature validation
  happen before trust; error output escapes control characters and never
  prints secrets or full credential-bearing URLs.

### 10.3 Dry-run contract

`--dry-run` MUST:

- perform argument validation, platform detection, existing-install
  inspection (read-only), manifest reading, and default path resolution;
- print a human plan (and JSON when `--json` is supported) containing:
  installer version, action (`install`, `upgrade`, `rollback`, `uninstall`),
  platform/arch, target version or version selector, release/artifact source,
  expected checksum/signature source, existing version, each destination
  directory, files/launchers/completions/manifest to write, rc files and
  blocks that would be updated, and whether PATH changes are skipped;
- not create directories, locks, temp files outside ordinary process
  behavior, manifests, rc edits, network connections, or downloads. It MUST
  return `0` for a syntactically/semantically valid plan even if a remote
  asset cannot be reached; it MUST return `2` for invalid flags/conflicts and
  `14` for an unsupported platform;
- be safe for uninstall, upgrade, and rollback as well as fresh install; for
  rollback it validates that a previous version and valid local files exist
  without mutating state; for uninstall it reports paths to remove and
  preserved dirs without confirming or deleting.

### 10.4 Logging and output

- Human output stages go to stderr when stdout may carry machine output
  (`--json`), and normal human install/update output may use stdout; errors
  and warnings go to stderr. `--quiet` suppresses non-error progress but not
  final result on success unless documented. `--debug` adds trace lines but
  never prints environment dumps that could contain secrets.
- Messages name the exact failed step and path, suggest remediation, and use
  the exit codes in Section 3.4. Never claim success if verification or
  activation did not commit; never echo "installed" before the manifest
  commit and launcher probe succeed.
- Locale-independent output: timestamps UTC ISO-8601, sizes in bytes plus
  human suffix only in human text, booleans `true`/`false` in JSON, paths
  verbatim (escaped for JSON), stable sorting by path.

---

## 11. Platform matrix and boundaries

Detailed detection rules, filesystem checks, shell integration edge cases,
WSL/Rosetta behavior, and package-manager parity are normative in
[`installer-platforms.md`](installer-platforms.md). The supported matrix for
the shell installer and `qwan-studio` artifacts is:

| Platform | Supported architectures | Status | Notes |
|---|---|---|---|
| Linux (glibc, kernel ≥ 4.14 class) | `x86_64`, `arm64` | **Tier 1 supported** | Prebuilt per-arch artifacts; glibc floor declared in artifact/manifest; systemd not required. |
| WSL2 (Ubuntu/Debian/etc.) | `x86_64`, `arm64` | **Tier 1 supported as Linux** | Install inside Linux filesystem (`$HOME` under `/home`), not `/mnt/c`; no automatic Windows PATH/terminal integration. |
| macOS ≥ 12 | `x86_64`, `arm64` | **Tier 1 supported** | Per-arch artifacts; Rosetta shell prefers native arch when host supports it, with explicit override; no notarization guarantee claims until release pipeline signs/notarizes; Gatekeeper quarantine handling documented. |
| Linux musl (Alpine et al.) | any | Unsupported by standard artifact | Fail exit `14` with guidance to use a matching musl artifact if published or native package; never copy glibc artifact and hope. |
| WSL1 | — | Unsupported | Detect and fail `14`; upgrade to WSL2. |
| Termux/Android | — | Unsupported | Fail `14`; no fake support. |
| Native Windows (cmd/PowerShell/Git Bash) | — | **Out of scope for shell installer** | No `curl | sh` contract; PowerShell/MSI/winget packaging may be specified separately in a future revision. Git Bash/MSYS/Cygwin are not Linux and fail `14`. |
| Containers (Linux) | `x86_64`, `arm64` | Supported with explicit prefix | Run as root with `--prefix /usr/local`, use `--no-modify-path`; no host shell rc integration. |
| Package-manager targets (Homebrew, AUR, Docker, Nix, Debian/Ubuntu, RPM) | per recipe | Supported distributions | Must expose `qwan-studio` and parity assets per `installer-platforms.md`; package managers own install roots and removal. |

Rules:

- A platform/arch combination without a published artifact fails with exit
  `14` and a message naming the platform, architecture, and available
  artifacts. It MUST NOT attempt to build from source, run pip, or install a
  different architecture's artifact.
- Architecture must match the process that will execute the launcher. For
  macOS under Rosetta (`sysctl.proc_translated == 1`), the installer follows
  the native preference rule in `installer-platforms.md`; if an explicit
  `--arch`/`QWAN_ARCH` is supplied it must match the artifact and payload
  compatibility checks. The launcher probe catches remaining architecture
  mismatches with exit `8`/`14` before activation.
- WSL detection is advisory for messaging/prefix checks only; WSL2 uses the
  normal Linux artifact and Linux compatibility detection. Installer must not
  rewrite Windows PATH or invoke `cmd.exe`/PowerShell.
- macOS quarantine: a downloaded artifact may carry `com.apple.quarantine`
  from the browser/downloader; the installer does not run `xattr -d` by
  default, but `doctor` reports blocked execution and docs explain
  Gatekeeper handling. `curl` downloads typically do not set quarantine;
  local browser downloads do.
- Filesystem requirements: symlink support and executable permission bits are
  required (`$HOME` on a noexec mount or FAT/NTFS mount without symlinks
  fails validation with exit `14`/`6` and suggests a supported prefix).
  `$LIB_DIR` and staging must be on the same filesystem.
- Case-insensitive filesystems are allowed but the installer does not create
  paths differing only by case. Paths containing newlines/NUL are rejected.
- Terminal requirements: full-screen TUI requires a POSIX PTY or compatible
  terminal with UTF-8/ANSI (or declared ASCII/reduced tier). Headless and
  subcommands work over pipes; default `qwan-studio` without TTY exits `12`.

### 11.1 Package-manager parity

Package recipes are alternate distributors, not alternate products. Each
MUST install `qwan-studio` (or a wrapper/symlink to the same bundled entry
point), the `qwan` command, `qwan-tui` compatibility alias where practical,
completions, and manual pages; MUST NOT run compilers or dependency
resolvers in post-install scripts; MUST NOT edit user rc files or install
into a user's `~/.local`; and MUST write no installer ownership manifest.
Runtime config/data/state/cache paths remain the same XDG/platform paths so a
user switching distribution methods keeps projects/models/config. Package
removal leaves user data/projects intact. Exact path mappings and per
ecosystem obligations are in [`installer-platforms.md`](installer-platforms.md).

---

## 12. Failure and rollback semantics

Failure handling is a normative part of the contract, not an implementation
detail. Every failure class below defines the required user-visible result,
exit code, and state guarantee.

| Failure point | Exit | State after failure | Required message content |
|---|---:|---|---|
| Invalid flag/env combine | 2 | No mutation, no lock needed | Flag conflict and `--help` hint |
| Unsupported OS/arch/libc/noexec/no-symlink | 14 | No mutation | Detected platform + supported matrix / remediation |
| Permission denied/read-only target | 6 | No mutation or full rollback | Path and required permission/prefix suggestion |
| Prefix busy / stale lock | 5 | No mutation; existing install untouched | Lock path, owner PID, stale-lock guidance |
| Download/TLS/DNS/timeout/checksum file unavailable | 10 | No mutation; temp cleaned | URL category (secrets redacted) and retry/offline hint |
| Checksum mismatch | 8 | No mutation; downloaded bytes discarded; prior install works | Expected/actual digest, artifact name |
| Signature missing/invalid/untrusted (strict) | 8 | No mutation | Key id/fingerprint policy and how to supply trusted key; no artifact execution |
| Archive malformed/unsafe/oversize | 8 | No mutation; staging cleaned | Member/path or limit violated |
| Payload manifest/file mismatch/missing/extra | 8 | No mutation; staging cleaned | File path and expected/actual digest/size |
| Staged launcher probe fails | 8 (or 14 for exec format/platform) | No activation; staging cleaned; prior works | Probe command, exit code, stderr excerpt, platform hint |
| Existing version with different digest without `--force` | 5 | No mutation | Existing/requested digest and `--force` guidance |
| Downgrade without `--allow-downgrade` | 5 | No mutation | Current/target versions and explicit flag |
| Write failure during activation before commit | 1 or 6 | Full reverse restore from backup; old install works | Failed step/path and "rolled back" confirmation |
| Crash/interrupt during activation | 130/143/129 or next run | Journal-driven recovery restores old state; never half-active | Recovery action performed/pending |
| Post-commit cleanup warning | 0 with warning | New install committed; stray temp/staging may remain | Warning and safe cleanup command; no false failure |
| Uninstall non-interactive without `--yes` | 2 | No mutation | Confirmation requirement and `--dry-run` suggestion |
| Uninstall manifest integrity violation | 8 | No mutation | Offending path/reason, no partial deletion |
| Rollback target missing/corrupt | 4 / 8 | Active version unchanged; state untouched | Missing file or digest failure |
| `qwan-studio` no TTY/missing Textual | 12 | No install change; terminal not left in alt screen | Explicit `--help`/`project --plain`/`doctor --plain` hints |

Additional requirements:

- Rollback MUST be attempted on any failure after the first persistent
  mutation (version directory materialization, backup creation, rc edit,
  launcher change, `current` swap). If restoration itself fails, keep the
  journal and backups, print a clear recovery command and paths, and exit
  non-zero; never delete the backups or claim the old install is intact
  unless restoration succeeded.
- Errors during preflight/verification never modify the live install. Errors
  during activation restore every recorded target in reverse order,
  including restoring symlink targets (not copied contents), file modes,
  manifest/state bytes, and rc files. Remove newly created empty directories
  only if they were created by this transaction.
- Idempotent retry: after any failed pre-commit attempt, rerunning the same
  command succeeds without manual cleanup except for genuinely stale locks
  or permission fixes. After an interrupted commit recovered on next run,
  rerun reports the consistent state and proceeds normally.
- No partial success claims: if the new version is not active and verified,
  output MUST NOT say "installed", "updated", or "upgraded". If cleanup after
  a committed upgrade warns, the install is valid and the warning is separate.
- A failed upgrade leaves `state.json` naming the prior current version and
  allows immediate `qwan-studio` use. A failed rollback leaves the active
  version and previous pointer unchanged.
- Update cache corruption is non-fatal to a fresh network install (redownload
  or fail transport `10`); cached artifacts are verified again before every
  activation and never trusted because they were previously downloaded.

---

## 13. Contract summary and conformance

Conformance requirements and the release test matrix are normative in
[`installer-testing.md`](installer-testing.md). At minimum, every installer
implementation (shell, product update flow, and package recipes) MUST
demonstrate:

1. `qwan-studio` with no args opens the full-screen Studio TUI on a TTY and
   exits `12` without corrupting the terminal in headless environments.
2. `qwan-studio --help`, `--version`, `doctor`, `update`, and `project`
   behave per Section 3, including exit codes and delegation within the same
   bundled payload.
3. Prebuilt-only operation: no compiler/build tool/package manager/pip/npm
   invocation exists on any install/update path.
4. Checksum is always verified; signature is verified under the default
   network policy and strict/trusted-key paths; all failures are exit `8`
   with no activation.
5. Install is idempotent, upgrade retains a verified rollback target, and
   rollback/uninstall are manifest-driven and reversible for user data.
6. PATH and completion blocks are marker-managed, idempotent, shell-correct,
   and removable without touching user content.
7. Dry-run performs no mutation or network access and reports a complete plan.
8. Platform detection and artifact selection reject unsupported combinations
   with exit `14`, including WSL1, native Windows shells, musl, and wrong
   architectures.
9. Permissions and archive safety reject traversal, symlinks, setuid, huge
   payloads, root-without-intent, and unmanaged paths before activation.
10. Package-manager recipes deliver command, completion, and man-page parity
    without rc edits, user-prefix installs, or post-install compilation.








