# A36 Report — Searchable Settings Browser (Run 3)

Owner: A36. Writes were confined to `cli/src/studio/settings/ui/` and this
report. The historical `cli/src/studio/settings/ui.py` file was left untouched
and is loaded lazily for Run 2 compatibility.

**Verification:** No build, compile, run, test, check, lint, or git command was
executed. Verification was limited to static inspection of the written files
and the surrounding Studio integration points.

## Files shipped

| File | Purpose |
|---|---|
| `cli/src/studio/settings/ui/knobs.py` | Schema-driven knob catalogue. Loads `schema/qwan.schema.json` (JSON Schema 2020-12, 37 sections / 185 groups / 1110 leaves at the time of writing), tolerates evolving nested properties, resolves local `$ref`/`allOf`/`oneOf`/`anyOf`, flattens to dotted keys, and models `KnobField`, `KnobGroup`, `KnobSection`, `KnobPreset`, `KnobProfile`, `KnobCatalog`. Includes coercion/validation (toggle, select, integer, number, text, array, JSON), bounds/enum/pattern/length/item checks, hints, choices, Studio preference schema adapter (`catalog_from_studio_schema`), catalogue merge and built-in fallback. |
| `cli/src/studio/settings/ui/search.py` | Search index with precomputed lowercase haystacks over key/label/section/group/tags/choices/description, substring/AND-token relevance ranking, fuzzy subsequence fallback kept below substring hits, cached results, injectable debouncer/schedulers (`Debouncer`, `ThreadingScheduler`, `ManualScheduler`). |
| `cli/src/studio/settings/ui/controller.py` | Textual-independent `SettingsBrowserController`: pending vs saved overrides, invalid raw-value tracking, dirty/changed/diff views, validation diagnostics, reset/revert/discard/save, profile switch/preset apply, JSON export/import, favorites/recent, debounced search/filter state, subsystem impact and live `PreviewState`. Also `KnobView`, `ChangeRecord`, `PreviewState`, outcome/result records and flatten/nest helpers. |
| `cli/src/studio/settings/ui/render.py` | Plain and Rich-markup renderers for status, filters, result lists, knob help/detail, diffs, validation errors, live preview/subsystem impacts and complete browser views. Rich is optional; plain rendering is stdlib-only. |
| `cli/src/studio/settings/ui/widgets.py` | Optional Textual UI: `SettingsBrowserWorkspace`, embeddable `SettingsView`/`StudioView`, `SettingsScreen`, standalone `SettingsApp`, import/export `JsonTransferDialog`, `SETTINGS_CSS`, `TEXTUAL_AVAILABLE`, and factory aliases. Includes debounced search input, section/group/tag sidebars, favorites/recent/dirty/invalid filters, paged result list, schema-driven per-knob controls, profile/preset switch selectors, live detail/diagnostics/diff/preview panes, save/discard/reset/revert/favorite actions and keyboard bindings. |
| `cli/src/studio/settings/ui/legacy.py` | Lazy loader for the untouched `studio/settings/ui.py`, imported as `studio.settings._legacy_ui` with `__package__ = "studio.settings"` so legacy relative imports keep working. Maps legacy UI symbol names on demand. |
| `cli/src/studio/settings/ui/__init__.py` | Public package API combining the pure model/search/controller/render layers and the optional Textual UI; re-exports browser aliases, factories, CSS/availability flags, and lazily resolves Run 2 legacy names. |

## Public APIs

### Pure model, validation and persistence (no Textual/Rich required)

- Catalogue: `load_qwan_schema`, `catalog_from_json_schema`, `load_catalog`,
  `catalog_from_studio_schema`, `merge_catalogs`, `fallback_catalog`,
  `default_schema_path`, `resolve_schema_path`, plus `KnobCatalog`,
  `KnobField`, `KnobKind`, `KnobSection`, `KnobGroup`, `KnobPreset`,
  `KnobProfile`.
- Validation: `KnobField.coerce`, `KnobField.validate`,
  `KnobField.hint_text`, `KnobField.choices`, `KnobField.input_text`,
  `KnobSchemaError`, `KnobValidationError`.
- Search/debounce: `SearchIndex`, `SearchResult`, `Debouncer`,
  `ThreadingScheduler`, `ManualScheduler`, `TimerHandle`.
- Controller: `SettingsBrowserController` exposes pending/saved values,
  `set_pending`, `reset_knob`/`reset_section`/`reset_all`, `revert_knob`,
  `discard_changes`, `save`, `reload_from_disk`, `diff_from_defaults`,
  `diff_from_saved`, `validation_errors`, `validate_all`, `apply_profile`,
  `switch_profile`, `clear_profile`, `apply_preset`, `document`,
  `export_json_text`, `export_json`, `import_json_text`, `import_json_file`,
  `select`, `select_next`, `ensure_selected`, favorites/recent helpers,
  query/section/group/tag/flag filters and `preview`.
- Render fallback: `render_browser_plain`, `render_results_plain`,
  `render_knob_plain`, `render_knob_help_plain`, `render_diff_plain`,
  `render_errors_plain`, `render_preview_plain`, `render_status_plain`,
  `render_filters_plain`, Rich-markup variants and
  `SettingsBrowserRenderer` / `print_browser_rich`.

### Textual layer (optional)

- `SettingsView` / `StudioView`: embeddable widget for `create_view(context)`
  and the Studio optional view loader. Accepts `context`, optional `manager`
  (path fallback), optional `controller`, `catalog`, schema/settings/prefs
  paths. Reads `context.workspace` (or `context.state.workspace`) to resolve
  `.qwan/qwan.json` with root `qwan.json` fallback. Exposes `refresh_data()`.
- `SettingsScreen`: reusable full-screen wrapper with header/footer and
  delegated workspace actions.
- `SettingsApp`: standalone Textual application; accepts a controller or
  workspace/manager compatibility arguments.
- `SettingsBrowser` / `SettingsBrowserWorkspace`: lower-level reusable body.
- `JsonTransferDialog`: modal path-based JSON import/export dialog.
- Factories: `create_view`, `build_view`, `make_view`,
  `create_studio_view`; aliases `StudioView`, `studio_view`.
- When Textual is unavailable, importing the package still succeeds and
  `TEXTUAL_AVAILABLE` is `False`; widget construction/factory calls raise a
  clear `RuntimeError` and callers use the plain/Rich renderers instead.

## A34 / A39 / A40 integration contract

- **A34 master schema / settings spec:** the loader consumes
  `schema/qwan.schema.json` directly; no alternate defaults are invented.
  Presets (`x-qwan-presets`) and profiles (`x-qwan-profiles`, including
  `extends`) come from schema annotations. Pending edits are compared with
  schema defaults; saves write only non-default overrides and preserve unknown
  keys already present in the file. Validation failures prevent save, diff
  export and import from applying partial changes. The Run 3
  `docs/spec/settings.md` canonical `.qwan/qwan.json` path is used for
  embedded Studio views, with root `qwan.json` fallback; headless defaults can
  still use `QWAN_SETTINGS_PATH` or the current directory.
- **A34 Run 2 legacy UI:** `SettingRow`, `KeymapCard`, `ConfigDialog`,
  `KeymapEditorScreen` and the old `SettingsWorkspace` remain importable
  through lazy re-export from the untouched `ui.py`. New `SettingsView`,
  `SettingsScreen`, and `SettingsApp` are the browser implementations. Legacy
  `manager`, `context`, `embedded`, `target_scope`, and `on_theme_preview`
  keyword shapes are accepted where relevant.
- **A39/A30 view loader:** `studio.settings.ui` exports `create_view`,
  `build_view`, `make_view`, `create_studio_view` plus `StudioView`; factories
  return a Textual widget suitable for `ViewHost`. `context.notify` receives
  user-visible messages when present; absent optional context methods are
  ignored safely. `refresh_data()` refreshes browser state without discarding
  pending edits. A39 itself remains the README owner; this report records the
  view-loader contract implemented for the Studio integration.
- **A40 examples / casts:** the browser can be launched through
  `SettingsApp` / `SettingsScreen` for interactive captures or rendered
  headlessly with `render_browser_plain`/`render_browser_rich` and
  `SettingsBrowserController`. No changes were made outside the owned files.

## UX notes

- **Search:** debounced input (default 60 ms) indexes key, label, section,
  group, tags, enum choices and description. Multi-token queries use AND
  matching; fuzzy subsequence matches key/label/tags and never outrank
  substring hits. Large catalogues are paged in the Textual list (30 results
  per page) rather than mounting 1000+ rows.
- **Navigation tree:** Sidebar lists sections with counts, groups for the
  active section, and tag filters with active markers; selecting a tag toggles
  it. Favorites, recent, dirty and invalid flag filters are available as
  buttons with active indicators and a clear-filters action.
- **Per-knob editor:** Right pane shows label/key, description, example,
  constraints, tags, default/pending/saved values and validation errors. The
  control is chosen from schema kind: checkbox for toggles, Select for enums,
  Input for numeric/text/array/JSON values, with live validation, reset to
  default, revert to saved, and favorite toggle.
- **Comparison and preview:** Result rows mark dirty/invalid/changed state;
  the detail pane updates live diffs from saved/defaults and subsystem impact
  preview as values are edited. Profile and preset selectors apply values into
  pending state without writing disk.
- **Persistence:** Save is atomic JSON write; Discard returns pending to saved;
  Revert restores the selected saved value; import/export dialogs operate on
  JSON files and validate before staging. Favorites/recent/preferences persist
  only when a prefs path is supplied (`QWAN_SETTINGS_UI_STATE` or explicit
  argument).
- **Keyboard shortcuts (Textual):** `Ctrl+S` save, `Ctrl+F` focus search,
  `Ctrl+Z` discard, `Ctrl+R` reset selected knob, `Ctrl+Shift+R` reset all,
  `F5` revert selected, `Ctrl+T` toggle favorite, `Ctrl+I` import JSON,
  `Ctrl+E` export JSON, `Ctrl+N` next knob, `Ctrl+P` previous knob, `Esc`
  close dialog/screen.

## Known limits / verification notes

- No interactive Textual session, Rich output, schema validation pass, JSON
  write, or Python syntax/import execution was performed under the swarm
  rules. Textual CSS selectors/widget APIs, `Select` option behavior,
  `ListView` event attributes, modal callbacks, and the legacy lazy loader
  should be smoke-tested in a permitted runtime.
- The browser edits JSON (`qwan.json`); TOML conversion/import remains the
  responsibility of the older settings manager/CLI bridge. Legacy keymap UI
  is preserved only through the untouched old module and is not reimplemented
  in the new browser.
- Hidden/invalid raw edits are kept for diagnostics and block save/export but
  are not written; unknown keys in imported JSON are ignored with warnings,
  while unknown keys already present in the saved file are preserved on save.
- Versioned schema additions (new kinds, unusual combinators, or deeply nested
  groups) are handled tolerantly by the loader, but new widget-specific kinds
  may need renderer/editor extensions during integration.
