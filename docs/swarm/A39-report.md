# A39 Report — Studio Settings View (Run 3)

Owner: A39. Wrote only under `cli/src/studio/views/settings/` and this report.
No compile, build, run, test, check, lint, or git command was executed;
verification was limited to static review of the authored files and existing
read-only reference files.

## What shipped

A complete, schema-driven Studio settings view package built around
`schema/qwan.schema.json`, with Textual + Rich UI, plain-text fallback, a
standalone CLI/app, and a defensive A36 UI adapter.

| File | Purpose |
|------|---------|
| `cli/src/studio/views/settings/knobs.py` | Framework-free schema loader/model. Loads `schema/qwan.schema.json` plus optional chunk files, builds indexed `KnobSchema`/`KnobSection`/`KnobGroup`/`Knob`/`Overlay` objects, validates and coerces every schema type (boolean, integer, number, string, enum, array, object), tracks bounds/patterns/items, and exposes search/tag/defaults indexing. Reports declared-vs-loaded count warnings. |
| `cli/src/studio/views/settings/fileio.py` | Atomic file IO, JSON/TOML serialisation, Python 3.10 TOML fallback parser, dotted-key get/set/remove and document flattening. |
| `cli/src/studio/views/settings/store.py` | Layered `SettingsStore` and `OverlayStore`. Precedence `cli > env > project > user > system > profile > preset > default`; pending/invalid/dirty/reset/revert/discard state; save; import/export; profile/preset activate/apply/persist/import/export; live-apply callbacks and change events; layer diagnostics. |
| `cli/src/studio/views/settings/impact.py` | `ImpactAnalyzer` with section/key rules for current and declared future sections, subsystem aggregation, restart hints, cross-knob dependency hints, related-knob lookup and `ImpactReport` serialisation. |
| `cli/src/studio/views/settings/navigation.py` | `SettingsViewModel` (section/group/knob selection, search/tag filters, breadcrumbs, movement, dirty summary, snapshot) and `UnsavedChangeGuard` (save/discard/cancel resolution). |
| `cli/src/studio/views/settings/a36.py` | Defensive `A36Adapter` / `detect_a36_adapter()` probing optional A36 UI hooks/components, with built-in Rich-markup fallbacks and legacy A34 `ui.py` detection/ignore. |
| `cli/src/studio/views/settings/render.py` | Plain-text renderers (header, tree, knob line/detail, section/search, impact, profiles, presets, full view) and lazy Rich renderer that degrades to plain text when Rich is absent. |
| `cli/src/studio/views/settings/view.py` | Optional Textual UI: `KnobRow`, `ConfirmDialog`, `ImportExportScreen`, `ProfilesScreen`, `PresetsScreen`, reusable `SettingsStudioView`, `SettingsStudioScreen`, standalone `SettingsStudioApp`, A30-style factories/aliases, unsaved-change guard, live preview/apply, profile/preset switching, import/export, reset/revert/save/discard. Imports cleanly without Textual; factories raise a clear fallback message. |
| `cli/src/studio/views/settings/app.py` | Standalone CLI (`python -m studio.views.settings`) with argparse, headless action flags, JSON snapshot builder, plain/Rich output, and TTY-only Textual launch. |
| `cli/src/studio/views/settings/__main__.py` | `python -m studio.views.settings` entry point. |
| `cli/src/studio/views/settings/__init__.py` | Public package API. Core modules export eagerly; Textual view symbols and app helpers resolve lazily via `__getattr__`, so importing works without Textual/Rich. |

## Public APIs

### Schema (`knobs.py`)
`load_knob_schema(path=None)`, `default_schema_path()`,
`build_knob_schema(document, path=None)`, `Knob`, `KnobSection`, `KnobGroup`,
`KnobSchema`, `Overlay`, `KnobError`, `KnobNotFoundError`,
`KnobValidationError`, `humanize_name`.

### Store (`store.py`)
`SettingsStore(schema=None, paths=None, *, env=None, cli_overrides=None,
target_scope="user", workspace=None, active_profile=None, active_preset=None,
use_default_profile=True, schema_path=None)`,
`SettingsPaths.discover(...)`, `OverlayStore`, result records
`SaveResult`, `ImportResult`, `ExportResult`, `OverlayApplyResult`,
`ChangeEvent`, `ValueResolution`, `LayerValue`.

Key methods: `pending_value`, `set_pending`, `set_value`, `is_dirty`,
`dirty_field_keys`, `dirty_sections`, `revert_knob`, `revert_section`,
`revert_all`, `reset_knob`, `reset_section`, `reset_all`, `discard_changes`,
`validation_errors`, `validate_all`, `layer_summary`, `layer_warnings`,
`subscribe`, `set_live_apply`, `apply_pending_live`, `set_active_profile`,
`set_active_preset`, `apply_profile_to_pending`, `apply_preset`,
`create_profile_from_pending`, `create_preset_from_pending`, `save`, `reload`,
`export_document`, `export_text`, `export_to_file`, `import_file`,
`import_text`, `import_payload`, `describe`.

### View model / impact / rendering
`SettingsViewModel` and `UnsavedChangeGuard` from `navigation.py`;
`ImpactAnalyzer`, `ImpactReport`, `SubsystemImpact`, `DependencyHint`,
`SECTION_RULES`, `KEY_RULES` from `impact.py`;
`render_settings_plain`, `render_rich`, `render_knob_detail_plain`,
`render_knob_line`, `render_impact_plain`, `render_profiles_plain`,
`render_presets_plain`, `render_tree_plain`, `source_badge` from `render.py`.

### Textual / CLI
`SettingsStudioView`, `SettingsStudioScreen`, `SettingsStudioApp`,
`create_view`, `build_view`, `make_view`, `create_studio_view`, `mount`,
`StudioView`/`studio_view` aliases, `ProfilesScreen`, `PresetsScreen`,
`ImportExportScreen`, `ConfirmDialog`, `KnobRow`, `VIEW_CSS`,
`TEXTUAL_AVAILABLE`.

`app.py` exposes `main(argv=None)`, `run(argv=None)`, `build_parser()`,
`build_snapshot(...)`. CLI supports `--workspace`, `--scope`, `--schema`,
`--plain`, `--json`, `--tui`, `--section`, `--group`, `--knob`, `--search`,
`--tag`, `--limit`, `--layers`, `--hints`, `--impact`/`--no-impact`,
`--profiles`, `--presets`, `--paths`, `--list-sections`, `--profile`,
`--preset`, `--apply-profile`, `--apply-preset`, `--set KEY=VALUE`,
`--reset-section`, `--reset-all`, `--save`, `--import`, `--replace`,
`--export`, `--export-format`, `--export-mode`, `--export-profile`,
`--export-preset`, `--import-profile`, `--import-preset`, `--version`.

## Integration contracts

### With A34 (`cli/src/studio/settings/`)
- A34 remains the Run 2 settings manager/UI and is not modified. This package
  consumes the same master schema and layered-config concepts but has its own
  `SettingsStore` so the Run 3 view can expose 1000+ schema knobs directly.
- A34-style factory names (`create_view`, `build_view`, `make_view`,
  `create_studio_view`, `StudioView`, `studio_view`) are provided for host
  loaders. Passing an A34 `SettingsManager` as `manager=` is accepted for
  signature compatibility; because its API differs from `SettingsStore`, the
  factory resolves a fresh Run 3 `SettingsStore` from `context.workspace` /
  `context.state.workspace` unless a `SettingsStore` instance is supplied.
- Paths intentionally use the Run 3 project/user/system convention
  (`<workspace>/qwan.json`, `$XDG_CONFIG_HOME/qwan/qwan.json`,
  `/etc/qwan/qwan.json`, overlays under `<user_parent>/studio/`). Hosts that
  need A34 paths can pass an explicit `SettingsPaths`.

### With A36 (optional UI package)
- At implementation time `cli/src/studio/settings/ui/` (the expected Run 3
  A36 component package) and `docs/spec/settings.md` were absent; only the
  Run 2 single-module A34 `ui.py` existed. `a36.py` therefore probes
  defensively and never imports/mutates the legacy A34 module.
- Probes: `studio.settings.ui`, `studio.settings.ui.components`,
  `studio.settings.ui.widgets`, `studio.views.ui`; injected providers via
  `detect_a36_adapter(provider)`.
- Optional hooks honoured: `badge_markup(text, tone)`,
  `status_markup(text, tone)`, `dirty_markup(count, errors)`,
  `settings_css()`/`css()`/`SETTINGS_CSS`, `get_components()`.
- Optional component names: `SectionTree`, `KnobForm`, `FormField`,
  `StatusBar`, `Breadcrumbs`, `Badge`, `TagFilter`, `ImpactPanel`,
  `ProfileEditor`, `ConfirmDialog`, `DirtyIndicator`, `SearchBar`, `KnobList`,
  `SettingsPanel`.
- If A36 is absent, exposes no recognised hooks/components, or is actually the
  legacy A34 module, the view uses built-in Textual primitives and fallback
  Rich markup. `A36Adapter.describe()` reports availability, source, reason,
  hooks, components, warnings and legacy detection.

### With A37 / Studio shell
- `create_view(context=None, manager=None, ...)` and `mount(host,
  context=None, ...)` match A30/A37 view-loader expectations. `mount` returns
  the mounted widget for sync hosts or the awaitable for async hosts.
- `SettingsStudioView` reads `context.workspace` (or `context.state.workspace`)
  for default paths, calls optional `context.notify(message, tone)` and
  `context.set_theme("dark"|"light")` for theme knobs, and accepts
  `on_live_apply(key, value, knob, store)` / `on_theme_preview(value)` hooks.
- `SettingsStudioScreen` and `SettingsStudioApp` are reusable full-screen /
  standalone hosts; `SettingsStudioApp` is used by the standalone CLI.

### With A40 (examples/docs/casts)
- A40 can drive the plain/JSON surfaces without Textual:
  `python -m studio.views.settings --plain`, `--json --list-sections`, and
  scripted `--set ... --save` / `--export` commands. Casts should use
  `--plain` or the illustrative Textual layout; no runtime verification of
  Textual rendering was performed in this pass.

## Schema note

`schema/qwan.schema.json` currently declares `x-qwan-knob-count: 1110` and
`37 sections` in its description, but the checked-in file contains 24 loaded
sections / 720 knobs (23 sections plus an empty `__CHUNK__` placeholder).
`knobs.py` loads the document dynamically, merges discovered chunk files if
present, ignores `__*` placeholders, and surfaces the mismatch in
`schema.warnings` and in the plain header / JSON snapshot. No schema file was
modified.

Built-in profiles/presets from the schema reference some knobs or enum values
not present in the currently loaded schema. Applying an overlay skips unknown
keys with warnings and aborts atomically if any known value fails validation;
pending/overlay state is not partially mutated on validation errors.

## Visual and interaction rationale

- **1000+ knob scale:** the view never mounts all knobs at once. The sidebar
  shows a section/group tree; the center shows only the selected group or
  filtered search results (default cap 250 with an explicit "showing first N"
  note). Tags provide a second navigation axis.
- **Layered clarity:** each knob row shows its effective source badge
  (DEFAULT/SYSTEM/USER/PROJECT/PROFILE/PRESET/ENV/CLI), dirty marker (`*`),
  validation marker (`!`), lock state for CLI/ENV-managed knobs, constraints,
  tags and inline errors. The detail pane shows the full highest-first layer
  stack, environment variable names, dependency hints, related knobs and
  affected subsystems.
- **Safe editing:** edits stage into a pending copy; live preview/apply hooks
  update the host without writing disk. Dirty state and validation errors are
  visible in the header/status, save is disabled while errors exist, and
  navigation/activation/import actions route through the unsaved-change guard
  (save / discard / cancel).
- **Impact before save:** the impact pane lists affected subsystems, severity,
  restart requirements, dependency hints and error/dirty counts for the
  current selection and all pending changes.
- **Profiles/presets:** modals list built-in and custom overlays, allow editing
  values with schema coercion, creating from pending, delete/reset of custom
  overrides, import/export, apply-to-pending and activate-layer semantics.
- **Fallback:** without Textual, the CLI and `render_settings_plain()` provide
  the full browsing/inspection/action surface; without Rich, Rich rendering
  degrades to plain text. Colors follow the source/tone mapping in
  `SOURCE_STYLES`/`TONE_STYLES` with `$primary`/`$surface`/`$error` theme
  variables in CSS.

## Verification limitations

- Per swarm rules, no Python interpreter, compiler, linter, test runner,
  build, or git command was run. Syntax, imports, Textual CSS/API behaviour,
  Rich rendering, TOML fallback parsing, file IO and CLI argument handling were
  reviewed statically only.
- Textual version compatibility (`Select`, `ListView.clear()`, `Tree` node
  data, modal callbacks, worker scheduling) and Rich markup escaping should be
  smoke-tested during integration when execution is permitted.
- The A36 package was absent; adapter probing paths are contract-based and
  untested against a live A36 package.
- The schema mismatch (declared 1110/37 vs loaded 720/24) is intentionally
  reported rather than patched; hosts may supply additional schema chunks via
  `--schema` or `QWAN_SETTINGS_SCHEMA`/`QWAN_SCHEMA_PATH`.
