# A23 Report — Command: Install (`cli/src/commands/install/`)

Owner: A23 (Run 2, Wave 4). All work is confined to
`cli/src/commands/install/` and this report. Per swarm rules, no compile,
build, run, test, check, lint, or git command was executed during this pass;
verification was by inspection only.

## Shipped files

| File | Responsibility |
|---|---|
| `__init__.py` | Public API surface for the installer package (models, registry, paths, resolver, artifacts, planning, execution, verification, progress, CLI entry points). |
| `models.py` | Dataclasses for `Component`, `ArtifactSpec`, `Dependency`, `InstallPlan`, `ComponentPlan`, `ArtifactAction`, `InstallManifest`, `InstalledComponent`, `FileRecord`, `ExecutionResult`, `VerificationReport`, `Resolution`, error hierarchy with stable codes/exit codes, and JSON normalisation. |
| `registry.py` | Ordered `ComponentRegistry` and the seven built-in components: `runtime`, `cli`, `studio`, `completions`, `docs`, `sample-models`, `native-tools`. Declares versions, dependencies, conflicts, platform filters, artifact kinds/candidates/destinations, optional artifacts, and generated launcher/completion/sample README content. |
| `paths.py` | Platform detection (`PlatformInfo`) and deterministic `PlatformPaths` derived from platform + `QWAN_*`/XDG environment + `--prefix`/`--state-dir`; template token map and `default_source_root()`. |
| `resolver.py` | SemVer parser/comparator and constraint parser (`>=`, `>`, `<=`, `<`, `==`, `!=`, `~=`, `^`, wildcards, `*`); deterministic dependency-first topological resolution with cycle, conflict, platform, unknown-component and version-mismatch diagnostics, optional dependency handling and `--no-deps`. |
| `artifacts.py` | Artifact abstraction (`ArtifactSource`, `LocalArtifactSource`, `MappingArtifactSource`), generated payload handling, local file/tree/archive resolution with `.sha256` sidecar support, optional URL-base fallback via stdlib `urllib`, checksum verifier protocol + `Sha256Verifier` + `ChecksumHookManager` hooks, safe tree copy and zip/tar extraction rejecting traversal/symlinks/special files. |
| `state.py` | `InstallManifest` JSON persistence with atomic write/fsync/rename, manifest cloning/snapshot helpers, and best-effort `InstallLock` process lock. |
| `planner.py` | Side-effect-free `build_install_plan` and `build_uninstall_plan`: resolution, installed-state action selection (`install`/`upgrade`/`replace`/`skip`/`remove`), artifact resolution, path safety/collision checks, optional artifact handling, modified-file guards, dependent protection/cascade ordering, size estimates and plan issues/warnings. |
| `executor.py` | Transactional `execute_plan` for install and uninstall: lock, staging, checksum verification before commit, backup journal, atomic file replacement, manifest save per component, safety checks for prefix/symlink paths, directory pruning, full rollback of files + manifest on failure, backup retention via `--keep-backups`. |
| `verify.py` | Checksum-based `verify_installation` / `verify_from_store` against manifest records; reports per-component status, missing/modified/symlink/unreadable files, and prefix mismatch. |
| `progress.py` | `ProgressEvent`/`ProgressReporter`, `NullProgress`, `PlainProgress`, Rich `RichProgress`, Textual `TextualProgressApp` + `TextualProgressReporter`, `choose_reporter`, `run_with_textual_progress`; lazy optional imports with plain/Rich fallbacks. |
| `cli.py` | `qwan install` argparse parser (`build_parser`, `add_install_parser`, `register`), command dispatch, dry-run default / `--apply`, `--verify`, `--uninstall`, `--list`, `--installed`, component selection, JSON output, human text output, exit codes, post-install hints. |

## Component registry

| Component | Default | Dependencies | Artifacts |
|---|---|---|---|
| `runtime` | no | — | `build/libqwan.a` → `lib/libqwan.a`; `include/qbin` → `include/qbin` |
| `native-tools` | no | `runtime >= 2.0.0` | `qwan-compile` → `bin/qwan-compile{exe}`; `qwan-run` → `bin/qwan-run{exe}` |
| `cli` | yes | `runtime >= 2.0.0`; optional `native-tools >= 2.0.0` | `cli/src` → `lib/qwan/cli/src`; generated POSIX `bin/qwan` / Windows `bin/qwan.cmd` launchers |
| `studio` | no | `cli >= 2.0.0` | `studio` → `share/qwan/studio` |
| `completions` | yes | `cli >= 2.0.0` | generated bash, zsh, fish and PowerShell completion files |
| `docs` | yes | — | `docs` → `share/qwan/docs` (excludes `swarm`); optional `README.md` |
| `sample-models` | no | `runtime >= 2.0.0` | optional local sample-bank tree + generated `README.md` (no model downloads or hosted services) |

Default selection is `cli`, `completions`, `docs`, plus resolved `runtime`.
Dependency versions use `>=2.0.0`; pass `--all` to select every
platform-compatible component and `--include-optional` to pull optional deps.

## Contracts exposed

```python
from commands.install import (
    build_registry, ComponentRegistry,
    PlatformPaths, detect_platform,
    resolve, parse_constraint, parse_version,
    LocalArtifactSource, MappingArtifactSource,
    ChecksumHookManager, ChecksumPolicy,
    build_install_plan, build_uninstall_plan,
    execute_plan, verify_installation,
    ManifestStore, InstallManifest,
    choose_reporter, RichProgress, TextualProgressApp,
    run, main, build_parser, add_install_parser,
)
```

CLI usage (entry point remains owned by integrator/A44):

```sh
qwan install                         # dry-run default plan
qwan install cli --apply             # install cli + runtime
qwan install --all --json            # machine-readable full plan
qwan install --verify [COMPONENT...] # checksum verification
qwan install --uninstall studio --apply
qwan install --all --uninstall --cascade --apply
qwan install --list                  # registry listing
qwan install --installed             # manifest listing
```

Exit codes: `0` success/dry-run OK, `1` verification/operation failure,
`2` usage/plan/resolution error, `3` checksum error, `4` rollback failure.
`--apply` performs transactions; without it no filesystem/state mutations occur.
Artifact source defaults to the repository root via `default_source_root()`;
`--source`, `QWAN_SOURCE_ROOT`, `--url-base`/`QWAN_URL_BASE` and repeatable
`--checksum-sha256 COMPONENT:ARTIFACT=HEX` overrides are supported. Checksum
policy defaults to `verify-if-present`; `require` and `off` are also accepted.

Integration note: command modules under `cli/src/` are imported from the
`cli/src` root. `cli/src/commands/install/__init__.py` exists, while the parent
`commands` namespace relies on Python 3 implicit namespace packages because
A23 may only write inside its claimed directory.

## Open items / notes for integrator

1. Root `qwan` CLI dispatch (A44-reserved `qwan_cli/main.py` or equivalent)
   must wire the `install` subcommand to `commands.install.add_install_parser`
   or call `commands.install.main(argv)`.
2. Built artifacts (`build/libqwan.a`, `build/qwan-compile`, `build/qwan-run`)
   are not present in a clean checkout until the C++ build is run; dry-run
   plans will correctly report `artifact-missing` until those outputs exist.
   `--source` may point at an equivalent staging directory.
3. `docs/spec/cli-stack.md` was not present at implementation time; the
   module follows the provisional ledger conventions (Python 3.10+ compatible
   typing, stdlib-only core with optional Textual/Rich imports, no external
   AI/model dependencies). If the published stack spec changes module import
   paths or adds pinning requirements, A44 should reconcile package metadata.
4. Optional `sample-models` only installs local qbin v2 files if an examples
   source tree exists; it never fetches model data.
5. No end-to-end apply/rollback test was run in this pass (swarm rule).
   Human/CI validation should exercise dry-run, apply, verify, uninstall and
   forced failure rollback with a synthetic build output directory.
