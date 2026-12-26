# A15 Report — Command: Init (`qwan init` / `qwan new`)

Run 2 / Wave 3. This replaces the historical Run 1 A15 report (training) at
the same path, per the Run 2 shared report convention.

## Scope

Owned paths written:

- `cli/src/commands/init/__init__.py`
- `cli/src/commands/init/models.py`
- `cli/src/commands/init/validation.py`
- `cli/src/commands/init/templates.py`
- `cli/src/commands/init/scaffold.py`
- `cli/src/commands/init/cli.py`
- `cli/src/commands/init/wizard.py`
- `docs/swarm/A15-report.md`

No build, compile, run, test, check, lint, or git command was executed. No
files outside the owned paths were touched. `docs/spec/cli-*.md` (A01 stack
gate) was not present when this module was written, so the package is
self-contained and relies only on the standard library plus Rich/Textual as
required by the Run 2 provisional stack. No external AI/model/inference
dependencies or network calls are used anywhere (git init is a local optional
subprocess).

## Files and responsibilities

| File | Contents |
|---|---|
| `models.py` | Dataclasses (`TemplateInfo`, `ModelSettings`, `InitOptions`, `ResolvedProject`, `PlannedFile`, `InitResult`), template catalogue/aliases, error types (`InitError`, `ValidationError`, `ScaffoldError`), defaults. No I/O or third-party imports. |
| `validation.py` | Project/model name validation and derivation, QMS reserved-keyword checks, Windows reserved device names, numeric bounds (`vocab_size` >= 268, dims, epochs, batch, seed, lr), single-line description validation, relative local dataset/checkpoint path validation (rejects URLs, absolute paths, `~`, backslashes, `..`, control chars), target resolution (cwd/name/`--dir`), non-empty directory guard unless `--force`, `resolve_project()`. |
| `templates.py` | Deterministic generators for `model.qms` (four templates), `qwan.toml`, `README.md`, `docs/README.md`, `docs/dataset.md`, `data/README.md`, `.gitignore`. QMS and TOML string escaping; tokenizer blocks keep `vocab_size == 268 + merge_count`. |
| `scaffold.py` | `plan_project()` (validate + compute file actions create/overwrite without writes), `write_plan()` (atomic temp-file + `os.replace` writes, directory tracking, dry-run reporting, progress callback), `execute_init()`, `_git_init()` (optional `git init --quiet`, detects existing `.git`, reports missing/failed git as an error), `plan_summary()`. |
| `cli.py` | `argparse` interface for `init` and `new`, registration hook `register()`/`register_commands()` + `add_command_parser()`, standalone `build_parser()`/`main()`, `namespace_to_options()`, `run_from_namespace()`, Rich output (summary table, planned files, created files, warnings, errors panel, next steps) with plain-text fallback when Rich is absent. |
| `wizard.py` | Full-screen Textual `InitWizardApp`: 5 steps (Project → Template → Model → Options → Review), live stepper, step `ProgressBar`, template-specific field visibility (language-model/classifier/embedding/blank), per-step validation with an error box, review of planned files + dataset hints, write progress bar, final summary/error panel, Back/Next/Create/Finish/Cancel. |
| `__init__.py` | Public exports; lazy `run_wizard()` wrapper so Textual is never imported by non-interactive commands. |

## Command interface

Registered subcommands (both attach `func=run_from_namespace` and
`init_command`):

```text
qwan init [NAME] [--name NAME] [-d/--dir PATH] [-t/--template TEMPLATE]
          [--model-name IDENT] [--description TEXT]
          [--vocab-size N] [--dim N] [--layers N] [--seq-len N]
          [--num-classes N] [--embedding-dim N] [--feature-dim N]
          [--hidden-dim N] [--epochs N] [--batch-size N] [--lr FLOAT]
          [--seed N]
          [--dataset REL_PATH] [--checkpoint REL_PATH] [--train|--no-train]
          [--git|--no-git] [--force] [--dry-run]
          [--non-interactive] [--wizard]

qwan new ...   # same options; requires NAME or --dir (no implicit cwd target)
```

Semantics:

- `qwan init NAME` → `./NAME`; `qwan init` (no name/dir) → current directory
  (requires `--force` if non-empty). `--dir PATH` overrides location; name
  defaults from the directory basename when valid.
- Templates: `language-model` (aliases `lm`, `llm`, `text`), `classifier`
  (`classification`, `classify`), `embedding` (`embeddings`, `embed`),
  `blank` (`minimal`, `empty`).
- `--dry-run` validates and prints planned create/overwrite actions + file
  sizes without touching disk (and reports `would_initialize` for `--git`).
- `--non-interactive` never launches the wizard, even on a TTY. On an
  interactive TTY without `--non-interactive`/`--dry-run`, the Textual wizard
  launches; `--wizard` forces it. `--wizard` + `--non-interactive` is a usage
  error (exit 2).
- `--force` allows writing into a non-empty directory and reports
  `overwrite` for existing generated files; files not in the plan are never
  deleted or modified.
- `--git` runs `git init --quiet` after files are written; an existing `.git`
  is reported as `already_initialized`; missing git/failed init is an error
  while leaving written files in place.
- Exit codes: `0` success, `1` scaffold/git/unexpected failure, `2` usage or
  validation error, `130` wizard cancelled.
- Validation errors are collected and printed together (Rich error panel or
  plain lines) without a traceback.

## Integration contract for A44 / `qwan_cli.main`

```python
from commands import init as init_cmd  # with cli/src on sys.path
init_cmd.register(subparsers)          # attaches "init" and "new"
# both parsers set args.func = run_from_namespace; call:
code = args.func(args)                 # returns int exit code
```

Also available: `init_cmd.add_command_parser(subparsers, "init")`,
`init_cmd.build_parser()`, `init_cmd.main(argv)`,
`init_cmd.execute_init(InitOptions)`, `init_cmd.plan_project(...)`,
`init_cmd.write_plan(...)`, `init_cmd.resolve_project(...)`, and
`init_cmd.run_wizard(...)` (lazy Textual import). The package uses relative
imports only, so it works as `commands.init` (namespace package under
`cli/src/commands/` without requiring `commands/__init__.py`).

## Generated project layout

```text
<project>/
├── model.qms        # qms 2.0 spec for the chosen template
├── qwan.toml        # schema = 1 project/config/train defaults
├── README.md        # files, next steps, template notes
├── .gitignore       # compiled/, *.qbin, out/, data/*, .qwan/, Python/editor files
├── docs/
│   ├── README.md
│   └── dataset.md   # template-specific record-layout guide
└── data/
    └── README.md    # template-specific dataset hints
```

Template spec generation:

- `language-model`: tokenizer block + `token_embed`, `rms_w`, residual
  `rmsnorm`/`linear`/`add` blocks (controlled by `--layers`), output head,
  `cross_entropy` loss, optional `train` block (`adamw`, dataset/checkpoint).
- `classifier`: tokenizer block + two-layer dense MLP
  (`linear` → `gelu` → `linear`) with `cross_entropy` over integer targets and
  optional `train` block.
- `embedding`: tokenizer block + embedding table + RMSNorm, output
  `embeddings`; inference-only (no train block).
- `blank`: minimal numeric `linear` graph with no tokenizer/training plan.

All templates declare valid `qms 2.0` models with `zeros()`/`ones()` tensor
placeholders, unique tensor/input/node/output names, and consistent
`vocab_size`/`tokenizer.dim`/`embedding.dim` attributes.

## Open items / notes

1. A01 `docs/spec/cli-*.md` (especially `cli-stack.md`) was absent; CLI flag
   names, exit codes, config schema `qwan.toml`, and `qwan.toml` key layout
   are proposals that A44 may reconcile with the stack/command specs and
   other commands (`config`, `compile`, `train`). All defaults live in
   `models.py` / `cli.py` for easy adjustment.
2. `qwan.toml` is generated without `tomllib` parsing so the module stays
   compatible with Python 3.10+; keys use deliberate `[project]`, `[paths]`,
   `[model]`, `[dataset]`, `[train]` tables.
3. Textual wizard API is written against current Textual (`Select.Changed`,
   `ProgressBar.update`, `Button.Pressed`, `$text-muted`/`$primary`/`$error`
   theme variables). It has not been run in a terminal per swarm rules; QA
   should smoke-test the five steps and Cancel/Finish paths.
4. LM/classifier templates include a `train` block pointing at
   `data/train.bin` by default; use `--no-train` when compiling before data
   exists if the compiler enforces dataset presence at compile time.
5. Rich is treated as optional at runtime with a plain-text fallback; Textual
   is imported only when the wizard is actually launched, with a clear error
   suggesting `--non-interactive` if it is missing.
