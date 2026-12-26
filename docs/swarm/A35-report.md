# A35 Report — Run 3: Project Wizard / First-Open Filetree

Owner: A35 (Run 3). Wrote only `cli/src/project/`,
`cli/src/commands/wizard/`, and this report. No compile, build, run, test,
check, lint, or git command was executed. Verification was limited to static
source inspection and read-only inspection of the checked-in schema/docs.

## What shipped

A complete first-open project wizard and project model for QWAN:

- Creates the canonical project filetree: `qwan.json`, `corpus/`, `models/`,
  `adapters/`, `traces/`, `indexes/`, `logs/`, plus optional `README.md` and
  `.qwan/project.json`.
- Generates a full `qwan.json` from `schema/qwan.schema.json` defaults merged
  with identity/workspace fields, a template/preset knob diff, and repeatable
  `--knob PATH=VALUE` overrides; validates the result against the schema
  before writing.
- Ships templates/presets `chat`, `rag`, `train`, and `agent`, with aliases
  and deterministic knob diffs relative to schema defaults. All template knob
  paths were checked against the checked-in schema; all template knob paths
  are also present in the embedded fallback schema.
- Supports create/auto/open/reopen, nearest-root discovery, schema validation
  (`--check`), layout repair (`--repair-layout`), conservative migration
  (`--migrate`), dry-run planning, collision handling, atomic writes, and
  rollback.
- Provides plain, Rich, and JSON output modes, plus optional Textual and
  line-prompt interactive flows. Rich/Textual are imported lazily; the package
  imports cleanly without either dependency.

### File inventory

| File | Purpose |
|---|---|
| `cli/src/project/errors.py` | `ProjectError` hierarchy (`UsageError`, `TemplateError`, `ValidationError`, `ProjectNotFoundError`, `PathNotFoundError`, `ProjectConflictError`, `ProjectIOError`, `ProjectPermissionError`, `ProjectIntegrityError`, `UnsupportedSchemaVersionError`, `MigrationError`, `TuiUnavailableError`) and exit-code constants. |
| `cli/src/project/schema.py` | Schema discovery (`QWAN_SCHEMA_PATH`, explicit `--schema`, repo/cwd ancestry), `SettingsSchema`, `KnobSpec`, `KnobDiff`, `ValidationIssue`, flattened defaults, validation, knob apply/diff helpers, and embedded fallback schema. |
| `cli/src/project/templates.py` | `TemplateInfo`, `TEMPLATES`, `TEMPLATE_IDS`, `TEMPLATE_ALIASES`, `LAYOUT_DIRECTORIES`, canonicalization, listing, and text description helpers. |
| `cli/src/project/io.py` | UTF-8/byte reads, atomic `mkstemp` + `fsync` + `os.replace` writes, safe directory creation, relative-path validation, and root containment checks. |
| `cli/src/project/layout.py` | Project markers/constants, `ProjectPaths`, `resolve_project_paths`, `find_project_root`, `discover_projects`, `missing_layout_directories`, and `safe_project_path`. |
| `cli/src/project/create.py` | `ProjectCreationOptions`, `ProjectPlan`, `PlannedFile`, `PlannedDirectory`, `CreationResult`, config building, JSON/README/metadata rendering, planning/collision checks, transactional execution/rollback, and `create_project`. |
| `cli/src/project/lifecycle.py` | `Project`, `open_project`, `reopen_project`, `discover_project`, `discover_project_roots`, strict JSON parsing, schema-version checks, `migrate_config`, metadata loading, layout validation, and atomic layout repair. |
| `cli/src/project/__init__.py` | Public re-exports for the entire project package. |
| `cli/src/commands/wizard/flow.py` | `FirstOpenOptions`, `FirstOpenOutcome`, `first_open`, `validate_only`, dry-run migration preview, layout repair, and first-open decision logic. |
| `cli/src/commands/wizard/cli.py` | Argparse surface, output/JSON envelope emission, flag-conflict checks, interactive/TUI dispatch, exit mapping, standalone parser, and integration hooks. |
| `cli/src/commands/wizard/render.py` | Lazy-Rich and plain renderers for templates, outcomes, warnings, errors, and cancellation. |
| `cli/src/commands/wizard/prompts.py` | Plain line-oriented fallback prompts on stdin/stderr. |
| `cli/src/commands/wizard/tui.py` | Lazy Textual full-screen wizard collecting path, template, identity, README/metadata, and create/open actions. |
| `cli/src/commands/wizard/__init__.py` | Command-package exports plus convenient project API re-exports. |
| `cli/src/commands/wizard/__main__.py` | `python -m commands.wizard` entry point. |

## Project model and behavior

### Generated file layout

At the project root:

```text
qwan.json                # full schema-validated configuration
README.md                # optional, default on (--no-readme disables)
.qwan/project.json       # optional metadata, default on (--no-metadata disables)
corpus/                  # canonical default data folder
models/                  # canonical default model folder
adapters/
traces/
indexes/
logs/
```

The generated `project.workspace.data_dir` is `corpus` and
`project.workspace.models_dir` is `models`. Custom `--knob` overrides for
those two workspace knobs are validated as safe relative subdirectories; their
target folders are created in addition to the canonical layout. Absolute paths,
`..` traversal, `.` aliases, and symlinked path components are refused.

### Templates / presets and knob diffs

| Preset | Aliases include | Focus / representative knob diffs |
|---|---|---|
| `chat` | `assistant`, `conversation` | Compact 12-layer / 1024-hidden decoder, `inference.limits.max_new_tokens=512`, concise system prompt, tools disabled, low reasoning verbosity, traces off. |
| `rag` | `retrieval`, `search`, `qa` | 16-layer / 1024-hidden long-context (16384) preset, low temperature (`0.2`), citation-required CoT, retrieval tooling, trace capture into `traces/`, structured persona formatting. |
| `train` | `training`, `lm`, `language-model`, `pretrain` | 24-layer / 2048-hidden training preset, 10 epochs / 50000 steps / batch 16, dataset `corpus`, seq length 4096, checkpoints `models/checkpoints`, traces enabled. |
| `agent` | `tool-agent`, `tools`, `autonomous` | 32-layer / 2048-hidden long-context (32768) agent, sandboxed process tools, bounded tool rounds (16), reasoning budget 4096, adapter LoRA enabled, trace capture, offline serving. |

Template aliases are normalized case-insensitively and accept underscores or
hyphens. Listing is available with `--list-templates` / `--list-presets`.

### Creation, conflict, and safety rules

- `plan_project` computes the full write plan without writing. Dry-run returns
  that plan and a dry-run `CreationResult`.
- Existing initialized projects fail with exit 5 unless `--force`; auto mode
  reopens them instead. Existing non-empty non-project directories fail unless
  `--force`; `--force` preserves unrelated existing content and warns.
- Existing files are backed up before overwrite and restored on rollback;
  newly created files/directories are removed on rollback.
- File writes are atomic; directories and files reject symlink targets where
  applicable; workspace/custom directory paths are checked for traversal and
  symlink ancestors.
- Duplicate JSON object keys in an existing `qwan.json` are rejected.
- Schema versions supported: `2.0.0`, `2.1.0`, `3.0.0` (current `3.0.0`).
  Missing knobs in older configs can be filled from current defaults by
  `--migrate`; unknown/invalid keys are rejected rather than dropped. Newer
  or malformed versions fail with integrity/version errors (exit 8).
- `--check` is validate-only and is wired to reject/ignore migration or repair
  writes (CLI rejects conflicting `--check` + `--migrate`/`--repair-layout`
  with usage exit 2; the programmatic flow also suppresses writes).
- Missing standard folders are reported as warnings; `--repair-layout` creates
  them (or previews them under `--dry-run`) with preflight conflict/symlink
  checks.

### CLI contract

Primary command: `qwan wizard`; alias: `qwan project`.

Key flags: optional positional `PATH`, `-t/--template/--preset`, `--name`,
`--description`, `--author`, `--license`, `--open`/`--create`, `-f/--force`,
`-n/--dry-run`, `--migrate`, `--repair-layout`, `--check/--validate-only`,
`--readme/--no-readme`, `--metadata/--no-metadata`, repeatable
`--knob PATH=VALUE`, `--schema PATH`, `--cwd DIR`, `--list-templates`/
`--list-presets`, `--json`, `--plain`, `--format auto|human|rich|plain|json`,
`--no-color`, `--color auto|always|never`, `-q/--quiet`, `--no-input`, `-y/--yes`,
`--tui`/`--no-tui`.

Output behavior:

- Default/auto: Rich when stdout is a TTY and Rich is available; otherwise
  stable plain text. `--plain` and `--format plain` force plain output.
- `--json` / `--format json`: one JSON envelope on stdout with
  `schema_version: "1.0"`, `ok`, `status`, `command: "wizard"`, `data`,
  `diagnostics`, `error`, and `meta`.
- Flag conflicts (`--json` vs `--plain`, `--tui` vs JSON/plain, `--check` vs
  mutating lifecycle flags, etc.) return usage exit 2.
- Exit codes: 0 success, 1 internal/IO failure, 2 usage/flag conflict, 3
  project/config validation or not found, 4 explicit path missing, 5 conflict,
  6 permission, 8 integrity/schema version/migration, 9 cancelled, 12 TUI
  unavailable.
- Interactive behavior: explicit `--tui` requires a TTY and Textual (otherwise
  exit 12). In auto mode on a TTY, new projects use Textual when available,
  else line prompts; existing projects reopen without prompting. `--json`,
  `--plain`, `--no-input`, `--yes`, `--dry-run`, `--check`, and non-TTY streams
  suppress prompts.

## Integration contracts

### Main command dispatcher / launcher

```python
from commands import wizard

parsers = wizard.register(subparsers)  # adds "wizard" with alias "project"
# parsers == {"wizard": <argparse.ArgumentParser>}
```

- `register_parser(subparsers, command="wizard", aliases=())`,
  `add_parser(...)`, and `add_command_parser(...)` are also available.
- The parser sets `func=run_from_namespace`, `wizard_handler=run_from_namespace`,
  and `wizard_command="wizard"`. Dispatchers can call `args.func(args)` and use
  the returned integer exit code.
- `run_from_namespace(args, stdin=None, stdout=None, stderr=None)` supports
  injected streams for embedding/tests.
- `build_parser()`, `run(argv_or_namespace)`, and `main(argv)` support
  standalone use; `python -m commands.wizard` works with `cli/src` on
  `PYTHONPATH`. Console-script wiring can target `commands.wizard.cli:main`.
- Programmatic API: `first_open(FirstOpenOptions(...)) -> FirstOpenOutcome`,
  `validate_only(...)`, `render_outcome(...)`, `emit_json_envelope(...)`, plus
  all `project` re-exports from `commands.wizard`.

### A38 (project/workspace layer)

Use the sibling `project` package as the canonical project state/layout API:
`find_project_root`, `discover_projects`, `discover_project_roots`,
`open_project`, `reopen_project`, `discover_project`, `Project`,
`ProjectPaths`, `resolve_project_paths`, `repair_layout_dirs`,
`migrate_config`, and schema helpers. Project identity is marked by
`<root>/qwan.json`; metadata lives at `<root>/.qwan/project.json`; standard
folders are `corpus`, `models`, `adapters`, `traces`, `indexes`, `logs`.
`Project.to_dict(include_config, include_diffs, include_metadata)` provides a
serializable snapshot for workspace/session layers.

### A39 (Studio settings view)

The wizard uses the same master schema and canonical project file:
`<root>/qwan.json`. A39 can consume `SettingsSchema` / `load_schema` from
`project` for flattened `knobs` metadata (`path`, `type`, `default`, bounds,
enum, tags), `defaults()`, `validate()`, and `diff_from_defaults()`. The
generated `qwan.json` is a complete defaults-plus-overrides document valid for
the Run 3 schema; A39 edits should preserve schema validity and the
`project.identity`/`project.workspace` keys. Template identity is mirrored in
`.qwan/project.json` (`template`) and `project.lineage.tags`.

### A36 (UI/component layer)

Importing `project` or `commands.wizard` does not require Textual/Rich.
`render.py` exposes `render_templates`, `render_outcome`, `render_error`,
`render_cancelled`, and `rich_available`; `tui.py` exposes `tui_available` and
`run_tui`. A UI shell can embed the output renderers or launch the Textual app
through `run_tui(FirstOpenOptions(...), execute=...)`, or provide its own
front end over `first_open`/`plan_project` without depending on wizard
widgets.

### A40 (commands/examples/integration consumers)

Use `register`/`run`/`main` for CLI integration, or `plan_project`,
`execute_plan`, `create_project`, `open_project`, and `first_open` for
programmatic flows. `FirstOpenOutcome.to_dict()` exposes stable JSON-ready
data (`action`, `ok`, `root`, `template`, `project`/`creation`/`plan`,
`next_steps`, `warnings`, `repaired_dirs`, `would_repair_dirs`), and the CLI
envelope matches the CLI JSON contract for scripted use.

## Verification and limitations

- Per Run 3 hard rules, no code was compiled, built, run, tested, linted, or
  exercised through git.
- Verification was static review plus read-only checks of the checked-in schema
  for template paths and knob constraints.
- `schema/qwan.schema.json` was treated as read-only; the embedded fallback
  schema is only used if the repository schema cannot be located and emits a
  warning in generated output.
- End-to-end execution, Python version compatibility checks, Rich/Textual
  rendering, migration fixtures, and filesystem rollback scenarios remain for
  CI/release verification once execution is permitted.
