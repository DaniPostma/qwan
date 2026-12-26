# A27 Report — `qwan config` Command

Status: **complete by implementation**. No compile, build, run, test, check,
lint, or git command was executed; verification was by file review only.
All writes are inside `cli/src/commands/config/` and this report.

## Shipped files

| File | Purpose |
| --- | --- |
| `__init__.py` | Package barrel and public API (`run`, `main`, `add_config_parser`, `register`, loader/schema/IO/operations/output/TUI helpers). |
| `errors.py` | Structured `Diagnostic` records and stable `QWAN_CFG_*` error codes; `ConfigError`, `ConfigValidationError`, `ConfigParseError`, `ConfigIOError`, `ConfigKeyError`, `ConfigTuiError`. |
| `schema.py` | Schema registry (`ConfigSchema`, `FieldSpec`, `SectionSpec`) with the built-in QWAN schema (~80 keys across 12 sections), types (`string`, `path`, `bool`, `int`, `float`, `enum`, `list`, `dict`), defaults, choices, min/max, length, regex pattern, nullable/empty handling, env mapping with explicit aliases, env map introspection, key normalization, unknown-key `difflib` suggestions, JSON-friendly schema metadata. |
| `paths.py` | Layer model (`env`, `project`, `user`, `system`, `default`) and path discovery: project search upward (`qwan.toml`, `qwan.json`, `.qwan/config.toml`, `.qwan/config.json`, stopping at repo root), XDG/APPDATA user path, `/etc/qwan`/PROGRAMDATA system path, `--config`/`QWAN_CONFIG` explicit project-layer override, explicit scope targets, format inference. |
| `_toml.py` | Self-contained TOML fallback parser (used only when neither `tomllib` nor `tomli` exists, i.e. Python 3.10 without tomli), deterministic TOML writer with inline-table support for dict fields, and comment-preserving surgical `toml_set_value` / `toml_unset_value` / `toml_find_value` (handles dotted/quoted keys, arrays, inline tables, multiline strings, trailing comments). |
| `io.py` | TOML/JSON document read/parse/flatten (`ConfigDocument`, profiles extraction, structural diagnostics), canonical nested rendering, atomic save (`mkstemp` same dir + `fchmod` + flush + `fsync` + `os.replace` + directory fsync), targeted set/unset preserving TOML comments, batch `apply_key_changes` for TUI atomic save, JSON pruning. |
| `layered.py` | `ConfigLoader` resolving levels with precedence env → project → user → system → default, profile overlay resolution, active-profile selection (`--profile`, `QWAN_PROFILE`, stored `profile`, default), provenance `Contribution`/`ResolvedValue` with full traces, per-layer snapshots, read/validate diagnostics, `sources_report()`. |
| `operations.py` | Backends: `get_value`, `list_values` (filters prefix/section/modified/source/profile/trace), `list_profiles`, `set_value`, `unset_value`, `validate_config`, `diff_configs` (layers/effective/profiles), `edit_target`, `schema_info`. |
| `output.py` | `OutputView` and renderers for `get`, `list`, `profiles`, `validate`, `diff`, `set`/`unset`, `sources`, `schema` in JSON (consistent `ok` envelope), plain text (column tables, optional headers), and Rich (tables/panels, color policy `auto/always/never`, `NO_COLOR`, graceful plain fallback when Rich is absent). Errors render as JSON/plain/Rich with diagnostics. |
| `tui.py` | Custom Textual `ConfigEditorApp` + `DiffView` widget: key list, schema hints (type/default/choices/limits/env/description/effective source), value input validated live with the same schema coercions, diagnostics panel (file + loader + draft errors), pending diff view (`~`, `+`, `-`, `!`), Apply/Unset/Save/Revert/Show diff/Quit, guarded quit for unsaved changes, atomic batch save preserving comments, revert, profile-table editing. Import is guarded so CLI works without Textual. |
| `cli.py` | `argparse` tree for `get`, `list`/`ls`, `set`, `unset`, `validate`, `diff`, `sources`/`source`/`show`, `profiles`, `schema`, `edit`; global options usable before or after the subcommand (`--config`, `--profile`, `--format`/`--json`/`--plain`/`--rich`, `--color`/`--no-color`, `--width`, `--no-header`, `--cwd`, `--non-interactive`); scope flags (`--user`, `--project`/`--local`, `--system`, `--file`); external editor fallback (`--external`/`--editor`, `--editor-command`, `$VISUAL`/`$EDITOR`, validates after edit); `--print-path`; `run()`/`main()`. |

## Public contracts

```python
from commands.config import run, main, add_config_parser, register

# Standalone (argv excludes the leading "config"):
exit_code = run(["get", "chat.temperature", "--json"])
exit_code = run(["set", "train.learning_rate", "0.0005", "--project"])

# Attach to a parent argparse subparsers object:
parser = add_config_parser(subparsers)   # alias: register
```

`run(argv=None, *, env=None, cwd=None, stdout=None, stderr=None, stdin=None)`
returns a process exit code (0 success, 1 runtime/invalid-config/validate
failure, 2 schema/usage validation errors, 130 interrupt). It never calls
`sys.exit`.

Python API also exports `ConfigLoader`, `ConfigSchema`/`DEFAULT_SCHEMA`,
`discover_paths`, `read_config_document`, `apply_key_changes`, all operations
functions, `OutputView`/`emit`/`emit_error`, `run_editor`/`tui_available`, and
all diagnostic types.

## Behavior summary

- **Layering & precedence:** env > project > user > system > default; within a
  file layer, active profile overrides beat that layer's base values. Every
  `get`/`list`/`sources` result includes source layer, origin (path/env var),
  modified/default flag, profile-override marker, and an optional full trace
  with invalid contributions shown.
- **Schema/validation:** unknown keys rejected with suggestions; every value
  coerced/validated (bool/int/float/enum/list/dict, bounds, lengths, pattern,
  path NUL checks); env values validated with env var diagnostics; all files,
  all profile tables (active + inactive for `validate`), and active resolution
  are validated with structured `QWAN_CFG_*` diagnostics (TOML/JSON parse
  errors include line/column; unknown tables flatten to unknown keys; invalid
  profile names and profile-table `profile` overrides are diagnosed).
- **Profiles:** store active profile in base `profile` key (env `QWAN_PROFILE`
  or `--profile` selects without rewriting it); profile overrides stored in
  TOML `[profiles.<name>.<section>]` tables or JSON `profiles.<name>.<section>`
  (also accepts dotted-key forms on read); `set/unset --profile NAME` writes
  that profile table; `edit --profile NAME` edits it; `list --profile NAME`
  and `diff --profile-from/--profile-to` resolve arbitrary profiles;
  `profiles` lists profiles across layers.
- **IO/comments/atomicity:** TOML edits are surgical line/span replacements so
  comments and layout survive `set`/`unset`/TUI save; JSON preserves key order
  and pretty-prints; explicit `values_order` is respected when rendering;
  setting a nullable key (e.g. `profile`) to null/empty clears it in TOML
  (TOML has no null literal) and stores null in JSON; all writes are atomic
  with fsync and cleanup on failure. Reads tolerate BOM and report invalid
  UTF-8/JSON/TOML cleanly.
- **Commands:** `get`, `set`, `unset`, `list` (filters), `validate` (non-zero
  exit when invalid), `diff` (default→effective, any layer/effective/profile
  pair, missing shown as `(unset)`), `sources` (paths, existence, precedence
  ranks, layer keys, effective provenance), `profiles`, `schema`, `edit`
  (Textual editor; external editor fallback; path print). `edit` supports
  `--user/--project/--system/--file` and profile overrides; if Textual is
  missing it emits `QWAN_CFG_TUI_UNAVAILABLE` unless an external editor
  fallback is available/requested.

## Integration notes / open items

- `docs/spec/cli-*.md` was not present during implementation; code follows the
  coordination ledger's provisional conventions (Python 3.10+ syntax, stdlib
  core, optional Textual + Rich, `cli/src` source root, package importable as
  `commands.config`). If A01's binding stack spec differs (paths, exit codes,
  JSON envelope, command names), only `cli.py`/`output.py` adapters should
  need adjustment.
- Integrator wiring: dispatch `qwan config ...` to `commands.config.run()`, or
  register `add_config_parser(subparsers)` for help/completion and call
  `run()` on the remaining argv. The command does not import `qwan_cli` or any
  sibling command package.
- Rich/Textual are optional at runtime; TUI depends on Textual widgets used
  (`App`, `ComposeResult`, `Header`, `Footer`, `ListView`/`ListItem`,
  `Input`, `Button`, `Static`, `Label`, `Horizontal`, `Vertical`). No runtime
  verification was possible under swarm rules, so a human/CI pass should
  exercise TUI event names against the pinned Textual version and run the
  unit/CLI test matrix once the stack gate clears.
- `ConfigLoader` provides `_validate_raw_values` used by `cli._run_external_edit`;
  named with a leading underscore but stable within the package.
- No external AI/model/inference/sdk calls anywhere; no network access; all
  behavior is local filesystem + stdlib (+ optional Textual/Rich for display).
