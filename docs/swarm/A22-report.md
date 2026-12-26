# A22 Report — Command: Doctor (`qwan doctor`)

Owner: A22. Claimed paths: `cli/src/commands/doctor/`,
`docs/swarm/A22-report.md`.

Verification: per swarm rules no compile/build/run/test/check/lint/git command
was executed. All verification was limited to file inspection and careful
manual review; the package has not been syntax-checked by an interpreter.

## Files shipped

All code lives under `cli/src/commands/doctor/` and uses only the Python
standard library at import time; Rich and Textual are optional runtime
dependencies imported lazily.

| File | Purpose |
|---|---|
| `__init__.py` | Public package exports (`main`, `run`, `build_parser`, `add_parser`, `dispatch`, `run_doctor`, `export_report`, `DoctorEngine`, `CheckRegistry`, `get_registry`, `register_check`, `run_tui`, renderers, models, exit codes). |
| `models.py` | Dependency-free contracts: `Severity` (pass/warn/fail/skip with rank + precedence), `FixSafety`, `FixStatus`, `FixSuggestion`, `FixResult`, `CheckResult`, `CheckSpec`, `ConfigFileInfo`, `ConfigState`, `DoctorOptions`, `CheckContext`, `DoctorReport`, `base_context`, `exit_code_for_severity`, JSON-safe conversion, exit-code constants. |
| `registry.py` | Check registry/framework: `CheckRegistry` (register, decorator, filter by ids/exclude/categories/tags, dedupe/ordering, summary), singleton `get_registry`/`reset_registry`, `register_check` decorator, return-value normalization, sub-result aggregation by severity precedence, `DoctorEngine` runner with crash isolation and progress callbacks, `resolve_precedence`. |
| `config.py` | Config discovery + precedence (explicit/env `QWAN_CONFIG` > cwd project files > repo files > user XDG config), TOML parsing via stdlib `tomllib` (or optional `tomli`), nested merge with origin tracking, env-override mapping, conflict detection, known-key tables, env validators (`bool`, ints, log level, quant, paths). |
| `paths.py` | Repo-root discovery, version read, PATH splitting/dedup, executable lookup, size/stat helpers. |
| `crc.py` | Pure-Python CRC32C (Castagnoli, reflected `0x82F63B78`) + streaming/file variants and spec test-vector self-test. |
| `qbin_probe.py` | Read-only qbin v2 structural validator: magic/version/header fields/flags/reserved fields, size/footer/layout invariants, header/directory/footer CRC32C, directory entry alignment/overlap/bounds/ids/flags/payload version, unknown required sections, zero-padding warning; optional deep mode verifies full-file CRC32C and all section CRC32C via mmap/streaming. |
| `fixer.py` | Fix planner/applier: dry-run by default (safe fixes become `planned`), only `safe` operations apply when `apply=True`, manual fixes always `skipped`; supports narrow ops `mkdir`, `chmod` (never adds group/other write), `write_file` (create-if-absent only, 0600), optional allowed-root confinement, per-fix failure isolation. |
| `runner.py` | `run_doctor(...)` orchestration (engine run + optional fix planning/apply) and `export_report(report, path, fmt)` with extension inference for text/json/markdown. |
| `render.py` | Plain-text renderer, Markdown export renderer, Rich renderer (panels/tables, severity colors), glyph detection (UTF-8 vs ASCII fallback), `print_report`. |
| `tui.py` | Full Textual dashboard: header/subtitle, ProgressBar, live spinner animation, DataTable of check results, RichLog stream, live notify, bindings (`r` rerun, `f` apply safe fixes, `q` quit); graceful placeholder/RuntimeError when Textual is missing. |
| `cli.py` | Argument parser (`build_parser`, `add_parser` for parent integration) and dispatch: `--check`/positional/`--exclude`/`--category`/`--tag`, `--list-checks`, `--json`/`--format`/`--output`, `--fix`/`--apply`/`--dry-run`, `--strict`, `--tui`/`--no-tui`/`--plain`/`--no-color`, `--network`/`--no-network`, `--deep-qbin`, `--qbin`, `--model-dir`, `--timeout`, `--config`, `-q`, `-v`, `--version`; resolution of defaults from env/config; Rich progress/status spinner for non-TUI text output; plain/stderr fallback; stdout export; usage errors return 64. |
| `checks/common.py` | Result/fix factory helpers (`make_result`, `skip_result`, `safe_fix`, `manual_fix`, `worst_severity`). |
| `checks/__init__.py` | `register_builtin_checks(registry)` registers all 19 built-in checks with deterministic order, category, tags, descriptions. |
| `checks/python_env.py` | `python.version` (fail <3.10, warn 3.10, pass >=3.11, non-CPython warn), `deps.rich`, `deps.textual`, `deps.toml` (availability + version + install suggestions). |
| `checks/terminal.py` | `terminal.capabilities`: TTY detection, TERM/COLORTERM, NO_COLOR/FORCE_COLOR, encoding/unicode, color/truecolor, size, glyph mode; skip on non-TTY. |
| `checks/configuration.py` | `config.files` (existence/parse/unknown keys/conflicts/env overrides/default creation suggestion), `config.permissions` (readability, world/group writable, user config writability, directory mode; safe chmod fixes), `env.vars` (known QWAN_* validation, unknown keys, path existence, NO_COLOR/FORCE_COLOR/TERM conflicts, HOME mkdir fix). |
| `checks/native.py` | `binaries.native` (`qwan-compile`/`qwan-run` required, `qwan-train` optional; ordered search QWAN_BIN_DIR > PATH > config prefix/dir > repo build/bin/root/cli-bin > user-local > system; exec bit, ELF/PE/script, size, optional `--version` probe with timeout), `models.dirs` (search precedence, readability, recursive bounded scan, qbin/file counts, safe mkdir fixes for conventional dirs). |
| `checks/qbin.py` | `qbin.integrity`: discovers explicit `--qbin` paths/dirs, configured compiled dirs, repo `compiled/`, `config/compiled`, model dirs (dedup, bounded); validates each via `qbin_probe`; fail on invalid/missing explicit, skip when none found, manual rebuild fixes. |
| `checks/install.py` | `install.health` (repo layout, cli/src, pyproject, headers, libqwan.a, qwan.pc, studio, distribution metadata, `qwan` console script), `path.environment` (empty/missing/duplicate PATH entries, qwan executable resolution), `disk.space` (cwd/repo/home/tmp/config-parent/model dirs; fail <512 MiB, warn <2 GiB, writability), `network.optional` (skip by default; opt-in loopback resolution + ephemeral 127.0.0.1 TCP bind/connect, non-loopback endpoints never probed, offline aware). |
| `checks/precedence.py` | `precedence.binary` (shadowed qwan binaries across sources, installed vs source tree note), `precedence.config` (layer order, cross-file conflicts, env shadowing, parser availability), `precedence.env` (NO_COLOR/FORCE_COLOR/TERM, offline vs network, QWAN_CONFIG expiry, thread override note). |
| `checks/selfcheck.py` | `doctor.framework`: registry non-empty/unique, CRC32C self-test vector, severity precedence sanity, report schema round-trip shape. |

## Check inventory (19)

Ordered by execution order:

1. `python.version` — runtime
2. `deps.rich` — dependencies
3. `deps.textual` — dependencies
4. `deps.toml` — dependencies
5. `terminal.capabilities` — terminal
6. `config.files` — configuration
7. `config.permissions` — configuration
8. `env.vars` — configuration
9. `binaries.native` — native
10. `models.dirs` — models
11. `qbin.integrity` — models
12. `install.health` — install
13. `path.environment` — install
14. `disk.space` — resources
15. `network.optional` — network
16. `precedence.binary` — precedence
17. `precedence.config` — precedence
18. `precedence.env` — precedence
19. `doctor.framework` — framework

## Severity and precedence contract

- Result severities: `pass`, `warn`, `fail`, `skip`.
- Overall severity uses precedence `fail > warn > pass > skip`; `skip` is
  informational and never masks a pass/warn/fail. Aggregated multi-result
  checks use the same rule.
- Deterministic check ordering is `(order, id)`. Registry rejects duplicate
  ids; check exceptions are caught and turned into a `fail` result with the
  exception text rather than aborting the run.
- Fix ordering follows report/check order; duplicates by fix id are collapsed.
- `--strict` makes warnings affect the exit code.

## Exit code semantics

| Code | Meaning |
|---:|---|
| 0 | No failures; warnings allowed unless `--strict`. |
| 1 | One or more checks reported `fail`. |
| 2 | `--strict` active and at least one `warn` (no `fail`). |
| 3 | Internal doctor error (e.g. explicit `--tui` failure). |
| 64 | Command-line usage error (`DoctorUsageError`). |

`--help`/`--version` return 0.

## CLI behavior summary

- Output formats: `--json` / `--format json`, `--format markdown`,
  `--format text` (default). `--output PATH` exports the report; format is
  taken from `--json`/`--format` or inferred from extension (`.json`, `.md`,
  `.txt`); `--output -` writes the report to stdout once.
- Fixes: `--fix` plans only (dry-run, default); `--apply` implies fix and
  applies only `safe` operations (`mkdir`, `chmod` tightening, create-if-absent
  config file). Manual suggestions are always skipped; `--apply --dry-run`
  is rejected as a usage error. Report records `fix_results` and `fix_mode`.
- Interactive: auto-TUI on a TTY with text format and no output redirection
  when Textual is importable; `--tui` forces it, `--no-tui`/`--plain`/`--json`/
  `--quiet` disable it. Non-TUI interactive text uses a Rich status spinner and
  Rich table output; `--plain`, non-TTY, or missing Rich fall back to plain
  text. `--no-color` / `NO_COLOR` disable color.
- Optional network checks are off by default (reported as `skip`); `--network`
  or `QWAN_DOCTOR_NETWORK=1` enables loopback-only probes. No hosted
  model/inference/network services are contacted.
- `--deep-qbin` enables full-file and section CRC32C verification (can be slow
  for multi-hundred-MiB banks); default validates header/directory/footer and
  structural layout.
- Programmatic integration: `from commands.doctor import add_parser, main` or
  call `main(argv)`; `run_doctor(...)` returns a serializable `DoctorReport`
  (`to_dict`, `to_json`, `to_text`, `to_markdown`) with `exit_code` property.
- Report JSON schema: `qwan.doctor.report.v1` with metadata, summary,
  precedence block, checks (details/data/fixes), fixes, fix_results.

## Integration notes / open items

1. `docs/spec/cli-stack.md` was not present during this run; implementation
   follows the provisional stack defaults (Python source root `cli/src`,
   Textual + Rich optional, stdlib-first, no external AI/network inference)
   and the task floor Python 3.10+ (warn recommending 3.11+).
2. No sibling CLI packages (`qwan_cli`, design/shell/platform) existed at the
   time of writing, so this package is self-contained and imports nothing
   outside `commands.doctor`; integrator can expose it as `qwan doctor` via
   `add_parser` or `main`.
3. Fix operations never delete files, never overwrite existing config, never
   loosen permissions, and require explicit `--apply` or the TUI `f` key.
4. qbin probe validates documented v2 byte layout; it is a diagnostic reader
   only and does not replace the native loader's semantic validation.
5. Textual APIs were not runtime-tested (swarm no-run rule); a plain Rich and
   plain-text fallback exists if the TUI fails to import or start.
6. `env.vars` / config validation intentionally treat `QWAN_*` as the env
   namespace; any future env vars should be added to `ENV_SPECS` in
   `config.py` to avoid unknown-variable warnings.
