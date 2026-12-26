# A24 Report — `qwan update` Self-Update

## Scope

Implemented the complete self-update subsystem under
`cli/src/commands/update/` with no changes outside the claimed path and this
report. Per swarm rules, no compile, build, run, test, check, lint, or git
command was executed; verification was limited to inspection and manual
review.

## Shipped files

| File | Purpose |
| --- | --- |
| `cli/src/commands/update/__init__.py` | Public package API: CLI entry points, SemVer/channel helpers, manifest/feed models, cache, installer, verification, progress sinks, and errors. |
| `cli/src/commands/update/__main__.py` | `python -m commands.update` entry point. |
| `cli/src/commands/update/errors.py` | Error hierarchy (`UpdateError` and subclasses) with stable machine `code` and process `exit_code` values. |
| `cli/src/commands/update/semver.py` | SemVer 2.0.0 parser/comparator (prerelease precedence, build metadata) and channel rules for `stable` / `beta` / `nightly` (with aliases `dev`/`canary` → `nightly`). |
| `cli/src/commands/update/models.py` | Dataclasses for `Asset`, `AssetSignature`, `Release`, `UpdateManifest`, `ManifestSignature`, `ManifestFetch`, `UpdatePlan`, `CheckResult`, `UpdateResult`, `RollbackResult`, `InstallState`, `VerificationReport`; platform/arch normalization and asset matching; archive format inference; manifest signing payload. |
| `cli/src/commands/update/manifest.py` | Manifest feed abstraction (`ManifestFeed` protocol; `LocalManifestFeed`, `HttpManifestFeed`, `StaticManifestFeed`, `CallableManifestFeed`, `feed_from_location`) plus tolerant strict manifest parsing. |
| `cli/src/commands/update/verify.py` | Checksum verification (SHA-256/SHA-512, size check, declared-checksum requirement) and pure-Python Ed25519 verification (RFC 8032) with XML-free JSON `TrustStore`, manifest-level signature policy (`required_signatures`, trusted key ids), and asset-level detached signatures. No third-party crypto dependency. |
| `cli/src/commands/update/cache.py` | Offline cache: per-channel manifest cache with TTL/freshness/stale age tracking, content-addressed artifact cache keyed by SHA-256/SHA-512, atomic writes, temp files, cleanup, and cache stats. |
| `cli/src/commands/update/util.py` | Canonical JSON, atomic file writes with fsync, hashing, safe filename reduction, tree removal, and cross-process `FileLock` with stale-lock reclamation. |
| `cli/src/commands/update/installer.py` | `InstallLayout` (`<root>/versions/<ver>`, `<root>/current` symlink, staging/backups, state and lock files), `StateStore`, staged download/extraction/verification, safe tar/zip extraction (path traversal, absolute paths, symlinks, special files, member count/byte limits), atomic symlink activation, state recording, safe failure recovery, pruning, and rollback. |
| `cli/src/commands/update/progress.py` | `ProgressEvent`/`ProgressSink`; plain line progress; Rich progress (spinner, bar, bytes, speed, ETA); quiet sink; Textual `TextualUpdateApp` with animated spinner/progress/log worker app; auto-selection helper. |
| `cli/src/commands/update/output.py` | Rich/plain rendering for check results, update plans, changelog previews, update results, rollback results, version display, and confirmation prompts (non-interactive fails closed). |
| `cli/src/commands/update/cli.py` | Full CLI: argument parsing/registration, version detection, channel resolution, cached/offline manifest resolution with stale fallback, release/asset selection, changelog aggregation, check/dry-run/confirm/install/rollback flows, Rich/Textual/plain/JSON output routing, exit codes, and error handling. |

## CLI contract

Supports:

- `--check` — report current/target/status without download or install.
- `--channel {stable,beta,nightly}` — filter releases; resolves from flag,
  `QWAN_UPDATE_CHANNEL`, install state, then `stable`.
- `--version [VERSION]` — with a version, select that exact release
  (explicit downgrade allowed with confirmation/`--yes`); with no value, print
  the local version (and channel/install root in `--json`).
- `--dry-run` — resolve/verify the plan and show plan + changelog without
  downloading or mutating the install root.
- `--yes` / `-y` — skip confirmation (required for non-interactive installs
  and rollbacks).
- `--rollback` — atomically switch `current` back to the recorded previous
  version; supports `--dry-run`.
- `--changelog` — preview aggregated changelog for the target release and exit
  without installing.
- `--offline` — use cached manifests/artifacts only (or a local/in-memory
  manifest feed); missing cache entries fail with `offline_cache_miss`.
- `--feed` / `--manifest-url` / `--manifest` — manifest location (local path,
  `file://`, `http://`, `https://`); defaults to `QWAN_UPDATE_FEED` then
  `<install-root>/update-manifest.json` (or `release-manifest.json`).
- `--trusted-keys FILE`, `--require-signature`, `--require-asset-signature` —
  verification policy controls; trusted keys also loaded from
  `QWAN_UPDATE_TRUSTED_KEYS` (path or inline JSON),
  `<install-root>/trusted-keys.json`, and
  `${XDG_CONFIG_HOME:-~/.config}/qwan/trusted-keys.json`.
- `--install-root DIR`, `--cache-dir DIR`, `--cache-ttl SECONDS`,
  `--refresh`, `--timeout SECONDS`, `--force`.
- `--tui` / `--no-tui` — Textual progress view when available and attached to a
  terminal; otherwise falls back to Rich/plain with a warning.
- `--json` — single machine-readable JSON object on stdout for check, plan,
  install, rollback, and errors.
- `--plain`, `--quiet` / `-q`, `--local-version VERSION` (integration/test
  override).

Public integration entry points: `run(argv, ...)`, `main(argv)`,
`execute(namespace, ...)`, `run_from_namespace(namespace, ...)`,
`add_arguments(parser)`, `register(subparsers)`, `build_parser()`. Import
layout follows the provisional stack convention: `cli/src` root, feature
package `commands.update`.

Exit codes: `0` success / up to date / check complete; `1` manifest/generic;
`2` usage or confirmation required; `3` feed unavailable / offline cache miss;
`4` checksum or signature failure; `5` download/install/lock; `6` rollback
error; `130` keyboard interrupt/cancelled.

## Manifest schema (schema = 1)

```json
{
  "schema": 1,
  "generated_at": "2026-12-26T00:00:00Z",
  "required_signatures": 1,
  "releases": [
    {
      "version": "2.1.0",
      "channel": "stable",
      "published_at": "2026-12-26",
      "changelog": "Release notes markdown/text",
      "notes": "Optional alias",
      "yanked": false,
      "minimum_version": "2.0.0",
      "maximum_version": null,
      "assets": [
        {
          "name": "qwan-2.1.0-linux-x86_64.tar.gz",
          "url": "qwan-2.1.0-linux-x86_64.tar.gz",
          "platform": "linux",
          "arch": "x86_64",
          "kind": "archive",
          "format": "tar.gz",
          "size": 12345,
          "sha256": "…64 hex…",
          "sha512": "…128 hex…",
          "signature": {
            "algorithm": "ed25519",
            "key_id": "release-2026",
            "signature": "base64-or-hex"
          }
        }
      ]
    }
  ],
  "signatures": [
    {
      "key_id": "release-2026",
      "algorithm": "ed25519",
      "signature": "base64-or-hex-over-canonical-json-without-signatures"
    }
  ]
}
```

- Asset URLs may be relative to the manifest location (HTTP URL join or local
  file sibling resolution).
- Asset `kind` is `archive` or `file`; archives support `tar`, `tar.gz`,
  `tar.xz`, `tar.bz2`, and `zip`.
- `platform` accepts `linux`, `macos`/`darwin`, `windows`, or empty/`any`;
  `arch` accepts `x86_64`/`amd64`/`x64`, `arm64`/`aarch64`, `x86`, or
  empty/`any`. Exact matches win over generic assets.
- Manifest channels: `stable` sees final releases; `beta` additionally sees
  alpha/beta/rc/pre prereleases; `nightly` sees all. Release entries labelled
  `nightly`/`beta` are hidden from stricter channels. Yanked releases are
  skipped unless selected explicitly with `--force`.

## Verification model

- **Checksums (always required by default):** every installable asset must
  declare at least one of `sha256` / `sha512`; all declared digests and the
  declared byte `size` are checked by streaming. Cached artifacts are re-verified
  on every use; a corrupt cached copy is removed and re-downloaded when online,
  and fails closed when offline.
- **Manifest signatures:** signed over the canonical JSON of the manifest with
  `signatures` removed. If signatures are present, at least
  `max(1, required_signatures)` distinct trusted key ids must verify; a
  signature attributed to a trusted key that fails verification is a hard
  failure (tamper signal). Signed manifests with no configured trust store are
  rejected. Unsigned manifests are accepted unless `--require-signature` (or
  env `QWAN_UPDATE_REQUIRE_SIGNATURE`) is set.
- **Asset signatures:** optional detached Ed25519 signatures over raw artifact
  bytes; verified against `signature.key_id` or any trusted key when omitted.
  If an asset is signed but no trust store is configured it is rejected.
- **Crypto implementation:** pure-Python RFC 8032 Ed25519 verification in
  `verify.py` (`ed25519_verify`, `ed25519_public_key_from_seed`), supporting
  hex/base64 keys and signatures. No signing keys are shipped; `TrustStore`
  reads JSON key files or inline env JSON.
- Checksum verification does not read more than streaming chunks; asset
  signature verification reads the artifact bytes (documented model).

## Staged install / atomic swap / rollback

- Install root defaults to `$QWAN_INSTALL_ROOT`, `$QWAN_HOME`, or `~/.qwan`.
- Artifacts download into `<cache>/tmp`-adjacent temp files and atomically move
  into the content-addressed cache only after complete transfer; incomplete
  files are removed.
- Archives are extracted into `<root>/staging/stage-<ver>-<token>/payload`
  with path traversal, absolute path, symlink/hardlink/special-file rejection,
  member-count limit (`20000`), and extraction-size limit (`2 GiB` default).
  Single wrapper directories (e.g. `qwan-2.0.0/`) are stripped heuristically.
- The staged tree is moved into `<root>/versions/<version>/` and annotated
  with `.qwan-install.json`; a previously existing directory for the same
  version is moved aside as `.old-…` until success.
- Activation creates a temporary sibling symlink and `os.replace`s it onto
  `<root>/current` (atomic on POSIX), fsyncs the root directory, then atomically
  writes `<root>/install-state.json` with current/previous version, targets,
  asset, checksums, channel, history (last 50 entries), and timestamp.
- **Failure recovery:** any failure before the swap leaves `current` and state
  untouched and removes staging/new version dirs; a failure writing state after
  the swap restores the previous `current` symlink (or removes a fresh
  `current` link) and removes the uncommitted version directory; a failed
  forced-replacement restores the old version directory; download failures
  remove `.part` files. Cross-process `FileLock` prevents concurrent
  installs/rollbacks with stale-lock reclamation.
- **Rollback:** validates the recorded previous target exists, atomically
  switches `current`, swaps current/previous in state (recording
  `rolled_back_from` and history), and restores the previous symlink if state
  persistence fails. Missing previous target/state fails with `rollback_error`.
- Version detection checks explicit `--local-version`, `QWAN_VERSION`, state
  file, `<current>/VERSION`, `<root>/VERSION`, source checkout `VERSION`, then
  installed package metadata, defaulting to `0.0.0`.

## Offline/cache behavior

- Manifest cache: `<cache>/manifests/<channel>.json` + `.meta.json`; fresh
  within `--cache-ttl` (default 21600s) is used without network.
- Online fetch failures fall back to a cached manifest with a warning; cached
  manifests older than 30 days are discarded. `--refresh` bypasses a fresh
  cached manifest and re-fetches.
- `--offline` never performs network access: uses cached manifest (warning if
  stale) or a local `file`/in-memory feed; artifacts must exist cached and pass
  verification, otherwise fails with `offline_cache_miss` or verification error.
- Artifact cache: `<cache>/artifacts/<digest-key>/<safe-name>`; corrupted
  cache entries are evicted online (fail closed offline).

## TUI / Rich output

- Plain progress is line-based with optional terminal coloring and throttled
  percent bars (CI/pipe friendly).
- Rich progress uses `rich.progress.Progress` with spinner, description,
  bar, task percent, download bytes column, transfer speed, and ETA; final
  results, check tables, plan panels, rollback panels, and changelogs render
  through Rich `Panel`/`Table`.
- Textual progress (`--tui`) runs the install/rollback operation in a
  background worker thread, marshals `ProgressEvent`s via `call_from_thread`,
  shows an animated spinner for indeterminate stages, updates a progress bar
  with totals, writes a rolling log, and falls back gracefully to Rich/plain
  when Textual is absent or stdout/stdin is not a TTY.
- `--json` uses a quiet sink and emits a single JSON document to stdout;
  warnings/errors in JSON mode are carried in `warnings`/`error` fields.

## Integration notes

- No imports from other Run 2 packages are required; the package is
  self-contained and only uses the standard library plus optional lazy imports
  of `rich` and `textual`. This lets A44 wire dispatch before/without sibling
  packages landing.
- Suggested dispatch wiring in `cli/src/qwan_cli/main.py`:
  create an `update` subparser and call `add_arguments(subparser)` with
  `handler=run_from_namespace`, or call `commands.update.run(argv)` directly.
- `UpdateManifest.from_dict` expects `schema` (or `schema_version`) = `1`.
  Signatures cover canonical JSON of the manifest with `signatures` removed;
  use `util.canonical_json_bytes` to reproduce the exact payload.
- A future shared platform layer (A37) can replace `default_install_root` /
  `default_cache_dir`; currently env variables `QWAN_INSTALL_ROOT`,
  `QWAN_HOME`, `QWAN_CACHE_DIR`, and `QWAN_UPDATE_*` provide overrides.

## Open items

- Stack gate `docs/spec/cli-stack.md` was not present during this pass; the
  package follows the provisional Python 3.10+ / `cli/src` / Textual+Rich
  conventions from the coordination ledger. If the final stack contract
  changes package layout or pinned Rich/Textual APIs, adjust imports/lazy UI
  calls accordingly.
- No end-to-end build/test/CLI smoke was run by the swarm; release QA should
  exercise: local HTTP feed + signed/unsigned manifests, checksum mismatch,
  offline cache hit/miss, tar/zip extraction limits, symlink swap, failed state
  write recovery, and rollback on Linux/macOS/Windows.
- Ed25519 signing tooling for release producers is intentionally out of scope
  (client only verifies); release CI can generate manifests and signatures
  against the canonical payload contract above.
- Asset signature verification reads the whole artifact to verify; very large
  artifacts could be streamed through a prehashed signature scheme in a future
  manifest schema.
