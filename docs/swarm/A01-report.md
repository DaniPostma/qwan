# A01 Run 4 Report — Installer Specification

Status: **complete**. Owner: A01 (Installer Architect / Spec). Run 4.

This report records the installer architecture and specification delivered
for Run 4. The work was documentation-only: no compilers, builds, package
managers, tests, checks, or linters were executed, and verification was by
inspection and static reasoning. No source, header, script, or packaging
file was modified. All edits are confined to owned paths:
`docs/spec/installer-*.md`, `docs/swarm/A01-report.md`, and the Run 4
section of `docs/swarm/claims.md`.

---

## 1. Delivered documents

| Document | Contents |
|---|---|
| `docs/spec/installer-spec.md` | Top-level normative contract: scope/non-goals, invariants, `qwan-studio` command contract and exit codes, filesystem layout and ownership manifest, prebuilt tar.gz artifact rules, SHA-256 and Ed25519 policy, verification order, POSIX `curl \| sh` bootstrap flow, platform detection summary, PATH block and completion integration, option/env surface, version pinning, idempotency, locking and transactional activation, upgrade path and legacy v1 migration, rollback, signals, uninstall/reversibility/purge policy, privilege and archive safety, dry-run and logging, supported platform matrix, package-manager parity summary, failure/state matrix, and conformance summary. |
| `docs/spec/installer-platforms.md` | Canonical OS/arch/channel vocabularies, shell detection algorithm, Linux glibc/musl checks, WSL1/WSL2 handling, macOS floor and Rosetta rules, quarantine behavior, filesystem/mount gates, detection test vectors, path matrix, shell rc and completion targets with marker/quoting rules, container/system-prefix behavior, supported platform matrix, and per-ecosystem package-manager parity requirements (Homebrew, AUR, Docker, Nix, Debian/Ubuntu, RPM). |
| `docs/spec/installer-artifacts.md` | Release asset set, archive layout and deterministic tar/gzip rules, payload `manifest.json` canonical JSON schema and validation algorithm, canonical `SHA256SUMS` format, Ed25519 key/signature envelope and trust-store formats, verification procedures, signed `qwan-release.json` channel manifest schema and update cache rules, package-manager asset mappings, and provenance/license/reproducibility release gate. |
| `docs/spec/installer-testing.md` | Future conformance suite architecture (isolated fixtures, synthetic prebuilt payloads, no-internet local server), normative test IDs and cases (`CR`, `LY`, `NC`, `SG`, `AS`, `BS`, `OP/ID`, `SH`, `TX`, `UN`, `PL`, `PM`), failure-injection techniques, output/no-mutation assertions, release qualification checklist `C-01`–`C-16`, and conformance evidence format. No tests were run in this pass. |

The main spec explicitly mirrors the existing CLI exit-code table in
`docs/spec/cli-commands.md` and the Python/Textual/Rich and entrypoint
constraints in `docs/spec/cli-stack.md`.

---

## 2. Key architectural decisions

### 2.1 Product front door

- The installed global command is `qwan-studio`. With no arguments on an
  interactive TTY it opens the full-screen Studio TUI; `--help`, `--version`,
  `doctor`, `update`, and `project` are first-class subcommands. `qwan`
  remains as the compatibility CLI, and `qwan-tui` is an alias where
  practical.
- `qwan-studio` resolves its bundled payload from its own real path and
  never shells out to a separately located `qwan`, never requires
  `PYTHONPATH`/an activated virtualenv, and never depends on a project tree
  in the current directory.
- Headless/non-TTY default invocation exits `12` with plain-mode hints and
  emits no alternate-screen escape codes. Missing Textual/Rich in an
  installed payload is treated as a damaged install, not an expected mode.
- Full precedence for exit codes is unified with the CLI table: integrity
  failures always `8`; unsupported platform `14`; transport `10`; permission
  `6`; busy/conflict `5`; usage/forbidden flags `2`; TUI unavailable `12`;
  signals `130`/`128+N`.

### 2.2 Layout and ownership

- Default user prefix is `$HOME/.local`; stable launchers are relative
  symlinks under `$PREFIX/bin` pointing to `../lib/qwan/current/bin/...`.
- Immutable payloads live under `$PREFIX/lib/qwan/versions/<version>`; the
  sole active pointer is the relative `current` symlink. Staging, backups,
  lock, `install-manifest.json`, and `state.json` live under `$LIB_DIR`.
- Shared completion/man/notice assets live under `$PREFIX/share/qwan`.
- User config/data/state/cache follow XDG defaults under `$HOME`; legacy
  `$HOME/.local/share/qwan` is retained as the user data dir so data and
  installation can be preserved/removed independently.
- `$LIB_DIR/install-manifest.json` is the sole authority for upgrade,
  rollback, and uninstall. Every managed path, rc edit/block, launcher
  target, completion file, artifact digest, and signature key fingerprint is
  recorded. Manifest JSON contains no secrets; URL credentials are rejected
  and query strings redacted.
- Installed payload files are regular files only (no payload symlinks);
  extraction rejects symlinks/hardlinks/devices/traversal/duplicates and
  normalizes modes.

### 2.3 Prebuilt-only rule

- Release artifacts are per-platform tar.gz files
  `qwan-studio-<version>-<os>-<arch>.tar.gz` produced only on trusted release
  build hosts.
- Installer and update paths never compile, link, run package managers,
  install pip/npm packages, fetch source archives, or synthesize missing
  artifact content. Missing required content is rejection (`8`/`14`), not a
  source-build fallback.
- Optional native components (`qwan-compile`, `qwan-run`, `qwan-train`) are
  not built by the installer; if shipped prebuilt in an artifact they are
  verified like any other payload file.
- Model/weights downloads, telemetry, hosted AI endpoints, and external
  model SDK dependencies are excluded.

### 2.4 Integrity and trust

- SHA-256 is mandatory for every artifact and every payload file listed in
  `manifest.json`; it cannot be disabled. Streaming verification is allowed
  only in private staging before activation.
- Canonical `SHA256SUMS` lines are lowercase 64-hex, two spaces, basename,
  sorted LF-terminated. Compatibility parsing for legacy `*`/BSD forms is
  bounded and basename-validated.
- Detached Ed25519 signatures use a canonical JSON envelope
  (`SHA256SUMS.sig`, `qwan-release.json.sig`, optional `install.sh.sig`) over
  exact file bytes; keys are identified by full SHA-256 fingerprint of the
  raw 32-byte public key. The trust store schema is fixed in
  `installer-artifacts.md` and is compatible with the existing pure-Python
  RFC 8032 verifier vocabulary in `cli/src/commands/update/verify.py`.
- Default network installs require a valid signature from a pinned trust
  key. `--trusted-keys` adds/selects explicit keys; `--require-signature`
  enforces strict even for local files; `--no-signature` is an explicit,
  warned local/offline override that still enforces SHA-256 and is rejected
  for official network defaults.
- `qwan-release.json` signs channel membership/latest resolution and asset
  digests/sizes; cached uptime artifacts/manifests are re-verified before
  every use. Verification order is fixed: parse/validate → platform/path
  checks → lock (unless dry-run) → resolve sources → download private temp →
  SHA-256 → signature → safe extract to staging → payload manifest/files →
  compatibility → staged probe → atomic activation → cleanup.

### 2.5 Transactions, upgrade, rollback, legacy migration

- Mutations take a directory lock at `$LIB_DIR/.lock/` (mkdir + owner
  metadata; optional `flock` supplement). Busy lock fails `5`; stale locks
  are only broken conservatively with inactive journal.
- Journal phases (`prepared`, `staged`, `verified`, `activating`, `committed`
  or `rolling_back`/`rolled_back`) plus same-filesystem private staging and
  backups under `$LIB_DIR/{staging,backups}/<txid>/`. Existing files/symlinks
  are backed up without following symlinks.
- Activation order is version dir → staged launcher probe → atomic `current`
  symlink swap via temp link + rename (never `ln -sfn` through the target) →
  stable launchers → completions → rc blocks → atomic manifest/state writes
  with manifest last as commit marker. Failures before commit restore reverse
  order and leave prior install working; crashed transactions are recovered
  idempotently on the next mutating command or reported by `doctor`.
- Upgrade defaults when a managed install exists; same version + same digest
  is an idempotent no-op, same version + different digest requires `--force`
  after full verification, downgrade requires `--allow-downgrade`. Previous
  version is retained for rollback; cleanup is post-commit and non-fatal.
- Legacy v1 installs are detected by the old manifest and migrated in a
  backed-up transaction: install v2 payload/`qwan-studio`, remove only
  recorded legacy-managed files that are not user data, migrate rc markers in
  place, preserve config/models/projects, record migration source/cleaned
  paths, and restore v1 on pre-commit failure. Rollback is specified only
  among v2 versions (v1 reinstall requires its original artifact).
- Rollback activates the recorded `previous` version with no download,
  verifies its manifest/digests first, swaps `current`, and swaps
  current/previous in state. Missing target `4`, corrupt target `8`, busy `5`.

### 2.6 Uninstall and reversibility

- Default removal is manifest-driven and removes only installer-owned
  versions/current/managed launcher symlinks/completion assets+blocks/managed
  rc blocks/staging/backups/lock/manifest/state, with strict containment,
  symlink non-following, and refusal to remove non-empty or unrecorded paths.
- User config, data (models/registry/toolchains), state/cache defaults,
  projects (`.qwan/`), and unrelated rc/bin/completion content survive
  default uninstall. Explicit `--purge-config`, `--purge-cache`,
  `--purge-data` (and documented CLI alias) are separated; no purge flag may
  remove project files outside the known QWAN dirs.
- Non-interactive uninstall requires `--yes` (else `2`); TTY prompt defaults
  No and states what is preserved; `--uninstall --dry-run` performs zero
  writes and needs no confirmation.
- Package-manager removal is owned by the package manager and must similarly
  preserve user config/data/projects; package post-remove scripts may not
  delete them.

### 2.7 PATH and completions

- PATH is only modified when `$BIN_DIR` is not already an exact absolute
  component on `PATH` and `--no-modify-path` is not set. RC targets follow
  shell detection: bash `~/.bashrc` (and macOS existing login
  `~/.bash_profile` preference), zsh `${ZDOTDIR:-$HOME}/.zshrc`, fish
  `${XDG_CONFIG_HOME:-$HOME/.config}/fish/config.fish`; unsupported shells
  get printed `export PATH` instructions only unless `--rc-file` is explicit.
- Managed blocks have fixed markers
  `# >>> qwan initialize >>>` / `# <<< qwan initialize <<<` and
  `# >>> qwan completions >>>` / `# <<< qwan completions <<<`, are replaced
  in place with byte-exact preservation of outside content, and preserve
  symlinks/modes. Re-runs do not rewrite unchanged files; malformed/ambiguous
  blocks fail safely rather than corrupting rc files.
- Completions are prebuilt static assets for bash/zsh/fish for both
  `qwan-studio` and `qwan`; user installs stage canonical copies under
  `$PREFIX/share/qwan/completions` and load them through managed blocks or
  fish auto-load files; package managers install to standard system paths.
- `--no-modify-path`/`--no-completions` suppress edits; container/system
  prefix installs do not touch host user rc files or `/etc/profile*`.

### 2.8 Platform matrix and package-manager parity

- Tier 1: Linux glibc (x86_64/arm64), WSL2 as Linux (with Linux-filesystem
  prefix requirement and no Windows PATH/terminal modifications), macOS 12+
  (x86_64/arm64, Rosetta prefers native arm64 with explicit override and
  manifest/probe checks).
- Unsupported, failing `14` before mutation: Linux musl standard artifact,
  WSL1, Termux/Android, BSD/other OS, 32-bit/other architectures, native
  Windows shells (cmd/PowerShell/Git Bash/MSYS/Cygwin). No Windows-native
  installer is claimed in this revision; it requires a future separate spec.
- Filesystem gates require symlink + executable-bit support, same-filesystem
  staging, writable prefix, and no unsafe/system mount prefixes. Containers
  run explicitly as root with `--prefix /usr/local` and no rc integration, or
  as unprivileged users under `$HOME/.local`.
- Package managers (Homebrew, AUR, Docker, Nix, Debian/Ubuntu, RPM) must
  deliver command (`qwan-studio`, `qwan`), completion and man-page parity,
  use standard store/system paths without installer ownership manifests or rc
  edits, avoid post-install compilation/dependency resolution, preserve user
  data on removal, and make `qwan-studio update` report package-managed
  status instead of overwriting distributor files.

---

## 3. Integration notes for downstream owners

| Owner area | Required follow-up |
|---|---|
| Installer/script implementers | Replace the current v1 `scripts/install/install.sh` behavior with the v2 lazy-layout, `qwan-studio` bootstrap, signature/checksum policy, lock/journal transaction, manifest, dry-run, rollback, and manifest-driven uninstall contract. Add/align `scripts/install/README.md` and `scripts/uninstall/uninstall.sh` with the new entry points and exit codes. |
| Product update flow (`cli/src/commands/update/`) | Align `verify.py` trust-store/signature files and `models.py`/release manifest handling with `installer-artifacts.md`; ensure update uses the shell installer's install root/lock/state/rollback semantics rather than a second incompatible layout; add package-managed detection (`E_PACKAGE_MANAGED`) and exit mapping. Existing pure-Python Ed25519 verification matches the required algorithm family and is the intended reference. |
| Studio/CLI entry point owners | Provide the `qwan-studio` entry point/front door contract with no-arg TUI on TTY, exit `12` headless/Textual-missing behavior, `--help`/`--version` without Textual, and same-payload delegation for `doctor`/`update`/`project`. Existing `qwan studio`, `qwan-tui`, doctor/project behavior in `cli/src/commands/` is the base to wrap, not a separate binary to shell out to. |
| Packaging owners | Update all recipes (`packaging/Formula/qwan.rb`, `packaging/aur/`, `packaging/Dockerfile`, `packaging/nix/`, `packaging/debian/`, `packaging/rpm/`) and `packaging/README.md` for `qwan-studio` + `qwan` parity, canonical completion/man asset paths, no rc edits, no install-time builds, non-placeholder checksums, license/notices, and package-managed update behavior. Current recipes predate this spec and are not conformant: they expose only `qwan`, reference an absent root path/build metadata in places, use `SKIP` in AUR, and have inconsistent release assumptions. |
| Release/CI owners | Generate deterministic per-platform tar.gz artifacts with payload `manifest.json`, canonical `SHA256SUMS`, Ed25519 `SHA256SUMS.sig`, and signed `qwan-release.json`; embed pinned official public keys in the bootstrap script; publish license/notice/SBOM material; execute the `installer-testing.md` matrix before release. |
| CLI spec/docs owners | Keep `docs/spec/cli-commands.md` and `docs/spec/cli-stack.md` synchronized if `qwan-studio` command details or exit conditions evolve. Package-manager `E_PACKAGE_MANAGED` needs a stable documented exit mapping in the CLI table. |
| QA/verification owners | Implement the test harness, fixtures, PTY/headless tests, fault-injection shims, platform/WSL/macOS runners, and package parity jobs defined in `installer-testing.md`; collect the `C-01`–`C-16` evidence record. |
| Docs/site owners | Use `qwan-studio` as the primary installed command in install/quickstart docs, include `curl \| sh` pins and trust-key/offline guidance, and link platform limitations (WSL2, macOS 12+, no native Windows shell installer). |

---

## 4. Open risks and unresolved integration points

1. **Existing implementation gap.** `scripts/install/install.sh` and the
   packaging recipes in the tree are v1/baseline artifacts and do not yet
   satisfy this spec. This pass deliberately did not edit them (owned paths
   constrain A01 to docs). Release qualification must not treat the presence
   of the scripts as implementation of this version.
2. **`qwan-studio` executable does not yet exist in the CLI source baseline
   inspected.** The product contract is specified; the CLI/Studio owner must
   add the entry point/launcher wiring and verify headless/PTY behavior.
3. **Root project metadata/packaging references.** Existing packaging README
   notes `pyproject.toml`/version/license metadata may not exist at the
   expected root locations. Packaging parity depends on those landing so
   every recipe builds the same tagged source and emits `qwan-studio`.
4. **Release signing operations.** The trust store, envelope, rotation, and
   revocation formats are specified, but actual key custody, signing
   infrastructure, and release-key publication are operational decisions
   outside this documentation pass. Losing keys or publishing unsigned
   defaults would block network installs; the policy intentionally fails
   closed.
5. **Package-managed `update` exit mapping.** The spec calls for
   `E_PACKAGE_MANAGED` with package-manager guidance and a `5`/`7` exit in
   the CLI table sense, but the existing CLI table does not define a unique
   dedicated code. The CLI owner should pin this in `cli-commands.md` and
   product output contracts consistently across all package managers.
6. **Filesystem/fallback edge cases.** Relative `current` symlink layout and
   same-filesystem staging are required for atomic swaps; filesystems
   without symlink/exec support fail `14`/`6` rather than degrading. Some
   exotic container/network filesystem environments may be unable to use a
   user prefix; docs must point affected users to a native package or a
   suitable local filesystem.
7. **Legacy v1 migration coverage.** Migration rules are specified, but the
   exact contents of every historical v1 install variant must be validated
   against `scripts/install/install.sh`'s emitted manifest when
   implementation begins; unknown/unrecorded files must remain untouched and
   may require manual cleanup rather than guessing.
8. **macOS Gatekeeper/notarization.** The installer does not silently strip
   quarantine or bypass Gatekeeper; release notarization/signing status must
   be documented by release owners so the probe-failure guidance is accurate.
9. **Windows native packaging.** Out of scope for Run 4. `qwan-studio` in
   native Windows shells is explicitly unsupported by this Unix installer;
   any future PowerShell/MSI/winget path needs a separate normative spec
   covering layout, signing, TUI, and update behavior.
10. **Test suite not executed.** All examples/test IDs are specifications for
    future CI; no pass/fail evidence exists yet. Release conformance remains
    unproven until the `installer-testing.md` suite runs in real Linux/macOS
    (and WSL2 where available) environments.

---

## 5. Verification performed in this pass

- Read-only inspection of existing CLI specs (`cli-commands.md`,
  `cli-stack.md`), current v1 installer/scripts README, packaging files, and
  existing update verification/models code to align vocabulary and exit codes.
- Static inspection of all delivered `docs/spec/installer-*.md` files for
  consistency of layout, markers, exit codes, artifact names, manifest
  schemas, and cross-references.
- No builds, tests, checks, linters, or third-party AI services were used.
  No files outside the owned documentation paths were modified, and no
  source/packaging changes were made.
