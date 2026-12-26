# A38 Report — Studio Project View (Run 3)

Owner: A38 (Run 3). Paths written: `cli/src/studio/views/project/` and this
report only. Per swarm rules, no compile, build, run, test, check, lint, or
git command was executed; verification is by inspection only.

## Shipped files

| File | Purpose |
|---|---|
| `cli/src/studio/views/project/__init__.py` | Public package API; model, discovery, rendering and state exports are eager (stdlib-only), while Textual view symbols and `main` resolve lazily so importing works without Textual/Rich. |
| `cli/src/studio/views/project/__main__.py` | `python -m studio.views.project` entry point delegating to `app.main`. |
| `cli/src/studio/views/project/models.py` | Framework-independent dataclasses and helpers: `ProjectStatus`, `JobState`, `FileNode`, `FileSignature`, `ConfigFieldSummary`, `ConfigSummary`, `CorpusStats`, `DatasetSummary`, `ModelEntry`, `AdapterEntry`, `TraceEntry`, `IndexStatus`, `JobStatus`, `ActivityEntry`, `ProjectRoot`, `ProjectSnapshot`, plus size/time/normalization helpers. |
| `cli/src/studio/views/project/config.py` | Offline `qwan.json` loader/editor (`QwanJsonDocument`, `load_project_config`, `apply_config_edit`), restricted Python 3.10-compatible TOML fallback for legacy `qwan.toml`, literal parsing, best-effort schema validation, atomic save. |
| `cli/src/studio/views/project/watcher.py` | Portable polling file watcher (`PollingFileWatcher`, `make_watcher`, `WatchEvent`, `FileWatcher`, `diff_signatures`) with ignore rules, depth/entry bounds and no background thread. |
| `cli/src/studio/views/project/discovery.py` | Root discovery (`discover_project_root`) and defensive snapshot gathering: bounded filetree, corpus stats, model/artifact registry, adapters, traces, index status, job records and recent activity (`build_project_snapshot` and collectors). |
| `cli/src/studio/views/project/hooks.py` | `JobStatusHooks`, `JobTransition` and `WatchHooks` callback registries with listener fault isolation for live job/file events. |
| `cli/src/studio/views/project/actions.py` | Declarative `QuickAction`/`CommandContract` definitions (`build_quick_actions`) and safe no-shell subprocess execution (`CommandRunner.run_sync`, `spawn`, `latest_jobs`) writing `.qwan/jobs/*.json` and `.qwan/logs/*.log` records. |
| `cli/src/studio/views/project/state.py` | `ProjectViewModel` observable store: refresh, polling watcher integration, job/activity hooks, quick-action execution, `qwan.json` edits, safe file previews, log reading, view-request routing (`ActionOutcome`, `FilePreview`). |
| `cli/src/studio/views/project/render.py` | Deterministic plain renderer (`render_project_plain`), Rich fallback (`render_project_rich`), machine JSON payload (`render_project_json`, `build_project_payload`) and escaped markup panel helpers for Textual. |
| `cli/src/studio/views/project/view.py` | Optional/lazy Textual UI: `ProjectHomeView` embeddable widget, `ProjectHomeScreen`, `ProjectHomeApp`, `ActionPromptScreen`, `create_view`/`build_view`/`make_view`/`create_studio_view`, `StudioView`; graceful fallback when Textual is absent. |
| `cli/src/studio/views/project/app.py` | Standalone argparse CLI (`build_parser`, `main`) with positional/`--project` root, `--plain`, `--json`, `--width`, `--ascii`, `--no-color`, `--no-watch`, `--poll-interval`, `--version`; TTY launches Textual, otherwise Rich/plain fallback. |

## Delivered behavior

### Root discovery and states

- Explicit root (positional, `--project`, or in-model `root`) disables upward
  discovery and honors `QWAN_PROJECT` precedence documented in
  `docs/spec/cli-commands.md`; otherwise discovery walks up from the start
  directory (`QWAN_WORKSPACE` or cwd) looking for `qwan.json`, `qwan.toml`,
  `model.qms` or `.qwan`.
- Snapshot status models `ready`, `uninitialized` (existing directory without a
  project marker), `missing` (explicit root absent) and `error` (invalid config
  or discovery errors). Each state has explicit plain/markup messaging rather
  than fabricated panels; missing roots still produce a valid snapshot object.
- Discovery is read-only and bounded (tree depth/entries, model/adapter/trace/
  job/activity caps) and degrades permission/parse failures into warnings.

### Project home panels

- **Filetree browser:** bounded tree, per-file size, directory grouping,
  filter input, tree selection and safe bounded file preview (binary detection,
  root-escape protection, truncation indicators).
- **`qwan.json` viewer/editor summary:** path, format (JSON or legacy TOML),
  validity/schema check state, identity fields, section counts, flattened
  field list, warnings/errors and inline edit/unset through
  `ProjectViewModel.edit_config` using atomic `QwanJsonDocument.save`.
- **Corpus stats:** configured/discovered roots, file/byte/text/line/word/token
  estimates, per-extension counts and per-dataset summaries, all derived from
  local files only.
- **Model / adapter / trace lists:** workspace and registry artifacts with
  kind, relative path, size, modification time, validity/status and errors.
- **Index status:** model index, artifact registry and corpus index presence,
  counts, update timestamps, staleness and actionable `Reindex` quick action.
- **Live jobs and recent activity:** job records from `.qwan/jobs/*.json` and
  `.qwan/runs/*.json` normalized into active/terminal states, combined with
  in-session spawned jobs and watcher/job activity events.
- **Quick actions:** New model, Import model, Open corpus, Compile, Run, Train,
  Reindex, Refresh, Open settings, Edit `qwan.json`, Terminal and Logs.
- **Drawers/modals:** bottom drawer for logs, terminal/command job detail and
  config editing summary; modal prompt for actions needing input with empty
  input validation.
- **Live updates:** `PollingFileWatcher` driven by a Textual timer plus
  `JobStatusHooks`/`WatchHooks` listener callbacks; no watchdog dependency and
  no watcher background thread.

### Command contracts

Quick-action command contracts are declarative argv tuples and never use a
shell. Default `qwan` executable resolution honors `QWAN_BIN`. Contracts use
the documented CLI shapes:

- `qwan new model NAME`
- `qwan models import SOURCE`
- `qwan compile SPEC --tui`
- `qwan run --tui`
- `qwan train SPEC --tui --dataset DATA`
- `qwan models index rebuild --json`

Internal/navigation actions (`refresh`, `open_settings`, `edit_config`,
`open_terminal`, `open_logs`, `open_corpus`) use internal/view/navigate kinds
rather than fabricated shell commands. Interactive/TUI command contracts first
offer themselves to a host `request_view`/`run_command` hook; standalone falls
back to `CommandRunner.spawn` with job/log records and daemon finalization.
Synchronous execution is available through `execute_action(..., sync=True)`.

### Rendering and CLI

- `render_project_plain` is stdlib-only and deterministic (suitable for CI,
  non-TTY, `--plain` and `--no-color`), uses optional ASCII tree glyphs, and
  returns all sections without Rich/Textual.
- `render_project_rich` uses Rich tables/panels when available and falls back
  to the plain renderer otherwise.
- `render_project_json`/`build_project_payload` emit the snapshot plus quick
  action contracts and recent activity under schema
  `qwan.studio.project-snapshot/1`.
- Standalone exit codes: `0` success (including uninitialized state),
  `3` snapshot/config error state, `4` explicit root missing/not a directory,
  `130` keyboard interrupt. TUI unavailability or runtime failure degrades to
  the fallback renderer with a stderr warning.

## Integration notes

- **A35 (Studio host / project):** `create_view(context)` returns the
  embeddable `ProjectHomeView`; it reads `context.workspace` when no explicit
  root is provided and calls `context.notify`,
  `context.open_tab("settings")`, `context.request_view`,
  `context.run_command`/`handle_command`/`run_action` when present.
  `refresh_data()` lets the host rescan on workspace/model changes.
- **A36 (packaging):** package is pure Python modules under `cli/src/studio/`
  with no required package data; optional Textual/Rich are probed at runtime so
  environments without them still expose discovery, state and renderers.
  Packaging only needs to ship the tree and optional Textual/Rich extras.
- **A37 (platform):** uses portable stdlib paths, atomic same-directory
  temp-file replaces for `qwan.json` and job records, no shell invocation,
  `PATH`-independent `QWAN_BIN` override, `QWAN_PROJECT` cwd propagation, and
  start-new-session subprocess spawning where POSIX. The package is
  self-contained rather than importing `platform` modules because that module
  name shadows the Python stdlib in this source layout.
- **A39 (front door / docs):** entry point is
  `PYTHONPATH=cli/src python -m studio.views.project [PATH]` plus
  `--plain`, `--json`, `--width`, `--ascii`, `--no-color`, `--no-watch`,
  `--poll-interval`, `--version`. Front-door docs can list the quick-action
  command contracts above and reference `ProjectHomeView` / `create_view` for
  the Studio home tab.

## Visual rationale

- Three-pane layout matches the project mental model: files and preview on the
  left, project health/configuration/assets/jobs in the center, quick actions
  on the right. The most frequent scanning task (what changed / what is ready)
  stays visible without drilling into other tabs.
- Status colors are semantic and sparse: green ready/completed, yellow
  uninitialized/stale/queued, red invalid/error/failed, cyan selection/metadata,
  dim secondary paths/metrics. Plain/ASCII modes remain fully readable without
  color or Unicode glyphs.
- Panels show real discovered counts and explicit empty states ("none
  discovered", "No jobs recorded") instead of placeholder or demo data.
- Watcher and job notifications update the existing panels in place; drawers
  keep command output and log context one keystroke away (`l`/`o`, `Esc` to
  close) without stealing the main workspace.

## Verification limitations

- No build, run, import, compile, test, lint, check or git command was executed
  on this machine, per the Run 3 swarm rule. Syntax, imports and Textual API
  usage were verified by manual inspection against existing patterns in
  `cli/src/studio/settings/ui.py`, `cli/src/studio/explorer/view.py` and
  `cli/src/commands/studio/views.py`.
- Runtime behavior of the Textual widget tree, modal callback flow, Rich
  rendering and live watcher timing has not been exercised in a running
  terminal; these require an environment with Textual and Rich installed.
- Discovery/state/action/report behavior was inspected against
  `docs/spec/cli-commands.md`, `schema/qwan.schema.json` and
  `cli/src/commands/models/cli.py`, but not run against real project fixtures.
- No external/hosted AI or network calls were added; all parsing, discovery,
  rendering and command launching are local.
