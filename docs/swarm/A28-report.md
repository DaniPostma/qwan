# A28 Report — Model Registry Commands (`qwan ls / info / rm` and models)

Owner: A28 (Run 2, Wave 4). Claimed path: `cli/src/commands/models/` plus this
report. No compile, build, run, test, check, lint, or git command was executed;
verification was by file inspection and manual review only.

## Shipped files

| File | Purpose |
|---|---|
| `cli/src/commands/models/types.py` | Dataclasses (`ModelRecord`, `QbinInfo`, `CommandResult`), exception hierarchy (`RegistryError`, `ModelNotFoundError`, `ModelExistsError`, `ModelValidationError`, `TrashError`), default root resolution, tag normalization, JSON atomic writes, size/time formatting, ID sanitization, SHA-256 helper. |
| `cli/src/commands/models/qbin_meta.py` | Read-only `.qbin` v2 inspector: validates header magic/version/alignment bounds, parses section directory, `QSTR` string pool, section 1 `MetaRec` records (u64/i64/f64/bool/string/bytes), section groups, tensor/graph/tokenizer/index counts, and structured errors/warnings. Never raises on malformed input. |
| `cli/src/commands/models/registry.py` | `ModelRegistry`: model directory and loose `.qbin` discovery, metadata sidecar loading/merging (`metadata.json`, `model.json`, `qwan.json`, `<qbin>.json`, `<qbin>.metadata.json`), index.json read/rebuild, tag preservation/updates, lookup by id/name/relative path/absolute path, filtering (search, include/exclude tags, validity, kind), sorting (`name`, `id`, `size`, `modified`, `created`, `tags`, `format`, `status`), trash listing. |
| `cli/src/commands/models/operations.py` | Import (`.qbin`, manifest `.json`, zip/dir bundle, model directory; safe zip extraction; optional replace-to-trash; metadata sidecar written), export (`dir`, `.zip`, qbin+manifest, manifest schema `qwan.model.bundle/1` with SHA-256/file list/qbin list/tags), safe remove (confirmation, `--yes`, `--dry-run`, `--permanent`, soft delete to `.trash/<id>/payload` + `trash.json`), restore/undo, purge/empty, tag add/remove/set. |
| `cli/src/commands/models/output.py` | Rich renderers for `ls`, `info` detail panes (overview, tags, sidecar metadata, embedded qbin metadata, qbin facts, section directory, validation errors/warnings), import/export/remove/restore/tag/trash/index/error output; plain-text fallbacks when Rich is unavailable; column parser. |
| `cli/src/commands/models/cli.py` | Argparse tree for `ls`, `info`, `rm`, `import`, `export`, `tag add/remove/set/list`, `trash list/restore/purge/empty`, `index show/rebuild`, `browse`/`tui`; `main`/`run`; `build_parser`; `register(subparsers)` for integrator dispatch; uniform JSON success/error envelopes. |
| `cli/src/commands/models/tui.py` | Textual browser `ModelsBrowserApp`: searchable, tag-filterable model list (`DataTable`), Rich detail pane (metadata, embedded qbin metadata, qbin facts/sections, validation), tag add/remove against the selected model, reload, key bindings (`q`, `r`, `/`, `t`, `a`), inline status bar. Import-safe fallback when Textual is absent. |
| `cli/src/commands/models/__init__.py` | Package barrel and convenient helpers: `ls`, `info`, `rm`, `tag_add`, `tag_remove`, `import_model`, `export_model`, `list_trash`, `restore_model`, `purge_trash`, `browse`, `run_browser`, `inspect_qbin`, `ModelRegistry`, renderers, results/errors. |

## Registry layout and contracts

Root precedence: `--root` / `ModelRegistry(root)` → `$QWAN_MODELS_DIR` →
`$QWAN_HOME/models` → `~/.qwan/models`.

```text
<root>/
  index.json                  schema 1, generator qwan-models, updated_at, models{}
  .trash/<trash-id>/
    trash.json                model_id, name, tags, metadata, payload_names, deleted_at
    payload/                  original directory or loose qbin + sibling sidecars
  <model-id>/                 model directory containing .qbin and sidecars
    model.qbin                preferred primary when present
    metadata.json             canonical sidecar written by import / recognized on scan
  <model-id>.qbin             optional loose qbin file
```

- A directory is a model when it contains at least one `.qbin` (hidden files
  and hidden directories are ignored). A loose `.qbin` at the root is also a
  model; directories win if a loose file and directory share an id.
- Primary qbin: sidecar `qbin`/`primary_qbin` field if it names a discovered
  file, else `model.qbin`, else first sorted qbin.
- Embedded metadata comes from qbin section 1; sidecar metadata is kept
  separate and merged on import. `name` falls back through sidecar →
  embedded `model.name` → id.
- Tags are stored in `index.json`; sidecar `tags` seed new/changed models and
  tag mutations rewrite the index. `index.json` also records sizes, dates,
  format version, validity, qbin path, SHA-256 and summary metadata.
- Every command supports global `--json` / `-j` (accepted before or after the
  subcommand), `--root`, `--no-color`. Success output has `ok: true`; failures
  emit `{"ok": false, "error": {"code", "message"}}` and exit code 1 (usage
  errors exit 2, interrupt 130).
- `ls` supports positional search, repeatable `--tag` / `--exclude-tag`,
  `--sort`, `--reverse`, `--columns` (or `all`), `--valid-only`, `--kind`,
  `--hash`, `--refresh`, `--all-tags`.
- `info` supports lookup by id, case-insensitive id, ambiguous-safe display
  name, relative path, or path inside the registry, and renders embedded +
  sidecar metadata, tags, qbin facts and section directory.
- `rm` is safe by default: interactive confirmation (non-TTY without `--yes`
  refuses), `--dry-run`, soft delete into `.trash`, printed undo hint; restore
  with `qwan trash restore [trash-id]` (latest when omitted) restores files and
  tags. `--permanent` deletes directly after confirmation. `--replace`/`--force`
  on import moves the previous model to trash first.
- `import` accepts a `.qbin` (plus sibling sidecars), a manifest JSON pointing
  at a qbin, a directory bundle, or a zip bundle; qbin validity is enforced
  unless `--no-strict`. Zip extraction rejects absolute paths and `..`.
- `export` produces a directory with qbin(s) + `metadata.json` + `manifest.json`
  (default), a `.zip` bundle, or `--format qbin` (qbin file plus
  `<dest>.manifest.json`). Manifest includes id/name/version/metadata/tags,
  primary qbin, qbin list with sizes/SHA-256/format versions, and file hashes.
- `browse`/`tui` launches the Textual browser; `--json` is rejected there.

## Integration notes

- Entry package `qwan_cli.main` can call `build_parser()` for a standalone
  `qwan models ...` parser or `register(subparsers)` under its existing
  subparsers; alternatively invoke `commands.models.main(argv, root=...)`
  directly for a `qwan ls / info / rm` command surface.
- Rich and Textual are imported optionally; without Rich, all non-interactive
  commands degrade to plain text. Without Textual, `browse` raises a clear
  runtime error.
- `docs/spec/cli-stack.md` was not present during the pass; code avoids version
  pins and external model/network dependencies, using stdlib + Rich/Textual
  only. No files outside `cli/src/commands/models/` and this report were
  touched.

## Open items

1. Default root and JSON envelope shape should be reconciled with
   `docs/spec/cli-stack.md` / A44 config paths when the stack gate lands.
2. Full qbin payload checksum validation is intentionally out of scope for the
   registry view; `inspect_qbin` validates structure and metadata, while deep
   validation remains A03/A15 inspect functionality.
3. The swarming rules forbid execution; a human/integrator should run the
   commands and the Textual browser in the release validation gate.
