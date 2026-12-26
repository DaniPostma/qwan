# A05 Report — Studio Lifecycle: Doctor, Update, Uninstall (Run 4)

Scope: `cli/src/studio/lifecycle/` plus this report and the A05 entry in
`docs/swarm/claims.md`. This supersedes the Run 3 speculative-decoding report
that previously occupied `docs/swarm/A05-report.md`.

Verification was by static inspection only. Per the swarm rules no compile,
build, run, test, check, or lint command was executed during implementation.
The package is standard-library only at import time; Rich and Textual are
optional, lazily imported presentation layers.

## Shipped package

| File | Responsibility |
|---|---|
| `__init__.py` | Stable package exports and A03 dispatch aliases (`run_action`, `dispatch`, `handle_action`, `handle`, `run_doctor`, `run_update`, `run_uninstall`, `run_version`, `run_rollback`, `main`). |
| `__main__.py` | `python -m studio.lifecycle <action> [options]` entry point. |
| `models.py` | Shared value objects: `Status`, `CheckResult`, `HealthReport`, `InstallManifest`, `ManifestFile`, `VersionDecision`, `ArtifactInfo`, `UpdateOptions`/plan/result, `UninstallPlan`/result, `RollbackState`, `LifecycleError`, action kinds/statuses, exit-code constants, and report schema. |
| `paths.py` | Environment-injectable QWAN/XDG path discovery, manifest/completion/rc/model/studio-asset candidates, safe containment/reachability helpers, protected-path checks, size helpers, and environment booleans. |
| `version.py` | Version parsing/comparison, channel normalization and ordering, downgrade/equal/force decisions, platform detection, local version discovery, artifact naming helpers. |
| `manifest.py` | Install-manifest parsers (tab v2 and JSON), manifest discovery, SHA-256 helpers, SHA256SUMS parsing, safe tar member validation/extraction, artifact-root detection, and temporary directory helper. |
| `rollback.py` | `RollbackManager`: versioned `versions/<id>` installs, atomic `current` symlink/pointer (`current.json` fallback), backups, bounded history state, lock files, promotion, activation, rollback, and path/state inspection. |
| `report.py` | Plain text, Markdown, Rich, and JSON report renderers; atomic report export for health, update, and uninstall results. |
| `doctor.py` | Extensible check registry, full-stack checks grouped as installer, runtime, studio, config, completions, path, models, and indexes; selector filtering; safe exception isolation; `run_doctor()` returning `HealthReport`. |
| `health.py` | Stable doctor JSON payloads, spec check-id aliases, interval validation, safe automatic fixes, status counts/exit mapping, plain check rendering, watch snapshot envelopes, and injectable watch loop. |
| `update.py` | Staged update/version-check/changelog/info/rollback engine with checksum verification, verification hooks, archive safety checks, staged-copy re-verification, and atomic promotion. |
| `uninstall.py` | Manifest-driven uninstall planner/executor with known-location fallback, marker-block removal, protected-path guards, dry-run, confirmation flow, keep-config/keep-data policy, and reporting. |
| `tui.py` | Optional Rich dashboard, Textual doctor app, ASCII fallback, capability detection, and explicit unavailable/fallback behavior. |
| `installer.py` | A03 installer-compatible layout resolution, v2 tab manifest formatting/writing, manifest construction from installed files, installed-manifest loading, verification helper, shell PATH marker blocks, and machine-readable hook contract. |
| `integration.py` | A03 bridge invocation normalization (`LifecycleInvocation`), action aliases, stream/env/json/interactive/dry-run resolution, fallback command construction, route flags, and integration contract. |
| `cli.py` | Argparse-based lifecycle CLI for `doctor`, `update`, `uninstall`, `version`, and `rollback`, with JSON/plain/Markdown output, report export, error payloads, and documented exit-code mapping. |

## Command surface

The commands are reachable through the A03 `qwan-studio` route flags
(`--doctor`, `--update`, `--uninstall`), the lifecycle package CLI, or
`python -m studio.lifecycle`.

### `doctor`

- Options: positional check selectors plus repeatable `--check`, `--exclude`,
  `--group`, `--verbose`, `--strict`, `--fix`, `--watch`, `--interval`,
  `--tui`, `--list-checks`, `--format {text,json,markdown}`, `--report/-o`,
  `--json`, `--plain`, `--quiet`, and `--project/-p`.
- Checks (22): `installer.manifest`, `installer.layout`,
  `installer.command`, `runtime.python`, `runtime.executables`,
  `runtime.toolchain`, `studio.assets`, `studio.state`, `studio.settings`,
  `studio.onboarding`, `config.files`, `config.permissions`, `config.env`,
  `completions.files`, `completions.shell_rc`, `path.environment`,
  `path.writable`, `models.directories`, `models.artifacts`,
  `indexes.files`, `indexes.studio_db`, `indexes.cache`.
- Spec check ids such as `config.load`, `paths.home`, `python.version`,
  `deps.textual`, `toolchain.*`, and `plugins.*` are mapped through aliases;
  group names select every check in that group; prefixes are supported.
  Unknown selectors produce warnings and a usage exit.
- `--fix` is limited to safe actions: create missing QWAN state/studio/log/cache
  directories and remove stale QWAN temp/staging files and dead lock files older
  than 24 hours (plus explicit `.qwan-tmp-*` entries in the workspace). It never
  edits config, specs, models, artifacts, or plugins.
- `--watch` validates `0.5..60.0` seconds (default `2.0`), emits line snapshots
  or NDJSON snapshots in JSON mode, and stays alive across transient check
  errors.
- `--tui` is rejected with `--json`/`--plain`, uses Textual when available, and
  returns the documented unavailable exit code when it cannot run. Non-TUI
  output uses Rich only on an interactive TTY and otherwise falls back to plain
  text/Markdown.

### `update`

- Options include `--from`/positional source, `--check`, `--channel`,
  `--version`, `--dry-run`, `--rollback`, `--to`, `--info`, `--changelog`,
  `--force`, `--allow-downgrade`, `--offline`, `--root`, `--state-file`,
  `--expected-sha256`/`--sha256`, `--checksum-file`, `--timeout`,
  `--local-version`, and `--component` (only `all` is accepted).
- Sources may be a local directory, archive, local release-feed JSON, or URL.
  Offline mode forbids network resolution.
- Version decision covers channels, equality, downgrade refusal (unless
  allowed/forced), content-digest comparison when version metadata is absent,
  and dry-run/check/info/changelog plans that make no changes.
- Artifact verification supports `SHA256SUMS`, an explicit checksum file,
  explicit digest, per-file size/hash manifests, safe tar traversal and symlink
  checks, registered/manual verification hooks, and a post-copy staged digest
  comparison before promotion.
- Updates stage into the managed toolchain root and activate atomically via
  `versions/<id>` and the `current` pointer. The engine never compiles, builds,
  or executes toolchain contents.

### `uninstall`

- Manifest discovery reads tab v2/JSON manifests from explicit paths and known
  QWAN locations, with fallback to known command, completion, shell-rc, studio,
  config, toolchain, cache, and state locations.
- Plan actions cover manifest-declared files/trees, global commands/shims,
  completions, QWAN shell marker blocks, studio assets, optional config purge,
  and optional data/toolchain/cache/state purge.
- Defaults preserve config (`--keep-config`) and remove data/studio/toolchain
  payloads unless `--keep-data` is passed. `--purge-config` and
  `--purge-data`/`--purge` are explicit opt-ins. `--dry-run`, `--yes`/`--force`,
  `--no-input`, `--manifest`, `--command`, `--all-toolchain`, and repeatable
  `--component` (only `all`) are supported.
- Safety checks reject protected system/home/project paths, paths outside
  managed roots, symlink traversal, and model data under the QWAN home; manifest
  entries targeting protected locations are skipped or refused and reported.
- Shell rc edits remove only QWAN marker-delimited blocks and preserve surrounding
  user content. Destructive non-interactive runs require `--yes`; cancellation
  maps to exit 9, missing confirmation to exit 2.
- The Python package itself is never removed; output explains the package
  removal hint where applicable.

### `version` and `rollback`

- `version` reports local version, Python/platform details, detected OS/arch,
  optional UI availability, toolchain path/current/previous installs, rollback
  state, and installed manifest metadata (`--short`, `--native`, JSON, export).
- `rollback` activates the previous or explicitly requested install id through
  `RollbackManager`, returns an `UpdateResult`-compatible payload, supports
  `--root`/`--state-file`, and emits JSON/text/export output.

## Structured APIs

- CLI wrappers return process exit codes (`int`) and accept request/options
  objects, argv, injected env/streams, and bridge keywords. `run_action` returns
  the shared dispatch result; the action-specific package helpers (`run_doctor`,
  etc.) return exit codes.
- Library APIs return structured objects for embedding:
  `doctor.run_doctor()` → `HealthReport`; `update.update_toolchain()` →
  `UpdateResult`; `uninstall.build_uninstall_plan()` → `UninstallPlan`,
  `uninstall.execute_uninstall_plan()` → `UninstallResult`, and
  `uninstall.uninstall()` → `(plan, result)`; `rollback.RollbackManager`
  exposes activation/rollback/state methods; `version` exposes parsing,
  comparison, channel, and detection helpers.
- Reports and results provide `to_dict()` payloads with stable schemas
  (`qwan.studio.lifecycle.v1` and command-specific payload/error envelopes).
- Exit codes: `0` ok, `1` failure/strict warning, `2` usage/confirmation,
  `3` source error, `4` not found, `5` conflict/downgrade, `6` permission,
  `7` backend, `8` integrity, `9` cancelled, and `12` TUI unavailable.

## A03 integration

- `installer.py` mirrors the shell installer's v2 tab manifest and layout
  contract (`bin_dir`, `data_dir`, `config_dir`, state/cache/log paths,
  toolchain root, component list, route flags, PATH block markers).
- `integration.py` accepts the keyword shapes used by
  `studio.entry.lifecycle_bridge` (`request`, `options`, `argv`/`args`,
  `project`/`project_path`, `json_mode`, `interactive`, `dry_run`, `env`,
  `stream`/`out`/`stdout`, `err`/`stderr`), normalizes them, and preserves
  bridge JSON mode across every command including errors.
- Package-level dispatch functions match the bridge's candidate names; the
  existing A03 bridge and entry files were read only and not modified.
- `__main__.py` provides a standalone fallback command path.

## Static verification and limitations

- Inspected module definitions, cross-module imports, CLI dispatch, bridge
  compatibility, report serialization, path guards, update verification flow,
  uninstall planning semantics, and optional UI fallback paths.
- No runtime execution, unit tests, type checking, linting, formatting checks,
  compilation, or interactive TUI launch was performed in this pass, so runtime
  behavior remains to be exercised by the integration/QA stage.
- Network download, real installer manifests, and Textual/Rich installations
  were not exercised; code paths are structured for dependency injection and
  conservative fallback.
- A03 entry/installer files and other agents' uncommitted work were not modified
  or committed. Only `cli/src/studio/lifecycle/`, this report, and the A05 claims
  entry are owned changes.
