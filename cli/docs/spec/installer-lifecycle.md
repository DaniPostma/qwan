# Installer Lifecycle Specification

**Owner:** A01  
**Status:** published  
**Companion to:** [`installer-spec.md`](installer-spec.md)

## 1. Operations

| Operation | Trigger | Effect |
|---|---|---|
| Fresh install | `install.sh` (no existing `install.json` or `qwan`/`qwan-studio` shims) | Verifies artifact, installs immutable version payload, links `current`, installs both `qwan` and `qwan-studio` shims, optional PATH/completions, writes `install.json`. |
| Idempotent reinstall | Same version + same prefix + same artifact digest | No network if cached/offline; files with matching digests untouched; PATH/completions verified and repaired without duplication; `install.json` timestamp unchanged when nothing changed; exit 0. |
| Upgrade | Newer version or `--update`/`--channel` | Stages new version beside old, verifies, switches `current` + shim atomically, records `previous_version`, retains previous version directory for rollback. |
| Downgrade | `install.sh --version <older>` | Allowed with explicit `--version`; treated as an upgrade to the requested version, retaining one previous version. `--channel` resolution never auto-downgrades. |
| Repair | `install.sh --repair` or `qwan-studio --doctor` hints | Reinstalls shim/completions/PATH markers from the active version without re-downloading; recreates a broken `current` link. |
| Uninstall | `install.sh --uninstall`, `qwan uninstall`, or `qwan-studio --uninstall` | Removes both shims (`qwan`, `qwan-studio`), payload versions, `current`, install manifest, marked PATH blocks, QWAN-installed completions, and runtime state (unless `--keep-state`); preserves projects/config. |
| Rollback | `install.sh --rollback` | Switches `current` and shim back to `previous_version` if its immutable directory exists and passes manifest verification. |

## 2. Locking and concurrency

All mutating operations acquire an exclusive lock at
`<prefix>/share/qwan/install.json.lock` (mkdir-based atomic lock on POSIX;
exclusive file handle on Windows) before touching any shared path.

- Lock file contains the installing pid, operation, and timestamp.
- If a lock exists held by a live process, wait up to `QWAN_INSTALL_LOCK_TIMEOUT`
  seconds (default 30) then fail with exit 5 (`E_LOCKED`) and hint to retry.
- Stale locks from dead pids are broken with a warning; locks older than one
  hour are always considered stale.
- Lock is released in an EXIT/INT/TERM trap. A crash leaves at most a stale
  lock and a `.staging-*` directory; the next run cleans stale staging
  directories older than 24 hours under the lock.

## 3. Atomicity contract

Filesystem mutations follow this order so a failure at any point leaves a
usable installation (or a cleanly repairable one):

1. Download + verify into private temp dir (no prefix writes yet).
2. Extract + validate into `<prefix>/share/qwan/versions/.staging-<v>.<pid>`.
3. Persist staged payload: `mv` staging to `versions/<v>` (same filesystem;
   if `versions/<v>` already exists with identical manifest, discard staging).
4. Write new shims to `<prefix>/bin/.qwan.tmp.<pid>` and
   `<prefix>/bin/.qwan-studio.tmp.<pid>` with mode 0755 and `mv` each over
   `<prefix>/bin/qwan` and `<prefix>/bin/qwan-studio`.
5. Atomically replace `current`: create `current.tmp.<pid>` symlink to
   `versions/<v>` (relative), then `mv -Tf`/rename over `current` on POSIX.
   On Windows write `current.txt.tmp` then move over `current.txt`.
6. Install/refresh completions and PATH blocks (idempotent operations; each
   uses temp-file + rename and backs up the rc file once to
   `<rcfile>.qwan-backup` if no backup exists).
7. Write `install.json` last via `install.json.tmp` + rename. It is the
   commit record: a run that fails before step 7 leaves older `install.json`
   pointing at the previous version while `current` already serves the new
   payload; `--repair` reconciles by reading `current`'s `VERSION`. To avoid
   that window, step 7 writes a `pending` marker before step 5 and clears it
   after; a detected pending marker on next run is reconciled automatically.

If step 4 or 5 fails, the old `current`/shim remain valid. Rollback of a
successful upgrade restores the prior version without network access.

## 4. Idempotency rules

An install invocation is idempotent when re-run with identical inputs:

- **Artifact cache:** if `${XDG_CACHE_HOME:-~/.cache}/qwan/downloads/<artifact>`
  exists and its SHA-256 matches the expected digest, reuse it (no download);
  with `--offline`, fail with exit 10 only when no valid cached artifact
  exists.
- **Version directory:** if `versions/<v>/manifest.json` has the same sha256
  and manifest digest, do not re-extract; verify file digests (fast path:
  manifest self-digest and a `.verified` stamp containing the artifact SHA-256).
- **Shims:** compare bytes (or recorded digest) for both `qwan` and
  `qwan-studio`; write only if different.
- **Completions:** compare content per destination file; write only if
  different and preserve custom files not matching QWAN's generated header.
- **PATH:** marker algorithm from `installer-path.md` replaces or leaves the
  block; never appends a duplicate.
- **State:** `install.json` `installed_at` is preserved on reinstall;
  `updated_at` changes only when a mutation occurred.
- **Exit code:** second run with everything present exits 0 and reports
  `already installed; no changes`.

## 5. Upgrade policy

- Default channel `stable` resolves `https://qwan.dev/releases/stable/manifest.json`
  (or `QWAN_RELEASE_BASE_URL`). `--version X.Y.Z` pins a version.
- Before upgrading, the installer checks Python runtime compatibility from
  the new manifest (`python.min`); an incompatible runtime fails with exit 14
  before download.
- The old version directory is retained for rollback; at most two versions
  are retained by default (`--keep-versions N`, default 2; `0` removes all but
  active which disables rollback). Pruning occurs only after successful
  activation and never removes the active or `previous_version` directory.
- `qwan-studio --update` shows the planned action and requires `--yes` (or
  interactive confirmation on a TTY) to apply; `--dry-run` always prints only
  the plan. Non-interactive stdin without `--yes` exits 2 with a hint, so
  scripts cannot mutate an installation accidentally.

## 6. Uninstall policy

`install.sh --uninstall [--keep-state] [--dry-run] [--yes] [--force]`
or `qwan-studio --uninstall`:

1. Acquire lock.
2. Read `install.json` to locate shim, rc files, completion destinations and
   version directories. If `install.json` is missing, fall back to the
   standard prefix/rc/completion locations inferred from `--prefix`/env,
   removing only QWAN-marked shims/blocks/files.
3. Refuse to remove files at `<prefix>/bin/qwan` or
   `<prefix>/bin/qwan-studio` that lack the QWAN shim marker unless `--force`
   (protects unrelated user binaries).
4. Remove marked PATH blocks (idempotent, per `installer-path.md` §6).
5. Remove completion files installed by QWAN (and only if their content
   carries the QWAN generated header or matches the shipped static file).
6. Remove `current`/`current.txt`, all `versions/*`, `install.json`,
   lockfile, and transient temp files.
7. If `--keep-state` is absent, remove state directory
   `${XDG_STATE_HOME:-~/.local/state}/qwan` and cache downloads under
   `${XDG_CACHE_HOME:-~/.cache}/qwan`; preserve user config unless
   `--purge-config` is passed.
8. Remove empty `<prefix>/share/qwan` and `<prefix>/bin` directories only if
   empty. Never remove `<prefix>` itself.
9. Print summary of removed items. Exit 0 even if some items were already
   absent (idempotent uninstall); report errors for actual permission
   failures with exit 6 and continue removing what is possible (partial
   state reported with exit 11 if anything failed but cleanup continued).

## 7. Dry-run contract

`--dry-run` performs read-only detection and prints a deterministic,
line-oriented action list:

```
plan: install qwan-studio 2.0.0
  source: https://qwan.dev/releases/2.0.0/qwan-studio-2.0.0-linux-amd64.tar.gz
  verify: sha256 <hex>, signature required
  prefix: /home/user/.local
  payload: extract to /home/user/.local/share/qwan/versions/2.0.0
  shim: write /home/user/.local/bin/qwan (mode 0755)
  shim: write /home/user/.local/bin/qwan-studio (mode 0755)
  path: add block to /home/user/.bashrc
  completions: install bash, zsh, fish, powershell
```

Dry-run MUST NOT create directories, lockfiles, downloads, backups, or
modify rc files/config/state. It MAY read existing files and probe
directories/tools. If `--dry-run` is combined with an unpinned remote URL it
MAY resolve the manifest over the network but MUST NOT download the artifact
unless `--verify-download` is also passed.

## 8. Signals and cancellation

On SIGINT/SIGTERM the installer removes the temp download directory and lock,
leaves any completed prior version intact, and exits 130 (SIGINT) or 143
(SIGTERM mapped to 130 with `E_CANCELLED` in JSON mode). Staging directories
are cleaned on next run. No partial `install.json` is left because it is
written by rename.
