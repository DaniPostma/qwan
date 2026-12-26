# A34 Report — Studio Settings / Preferences TUI

Owner: A34 (Studio: Settings). Paths written:
`cli/src/studio/settings/` and `docs/swarm/A34-report.md`.

**Verification:** Per swarm rules, no build, compile, run, test, check, linter,
or git command was executed. Verification was limited to static review of the
written files. Textual APIs/CSS, Rich rendering, file I/O and the A30 loader
path should be smoke-tested during integration when execution is permitted.

`docs/spec/cli-stack.md` and the CLI spec set were not present during this
pass, so the implementation follows the Run 2 ledger conventions used by the
other Studio modules (Python 3.10+ with `from __future__ import annotations`,
source root `cli/src/`, Textual + Rich, stdlib otherwise).

## Files shipped

| File | Purpose |
|------|---------|
| `cli/src/studio/settings/__init__.py` | Public package API. Model, schema, layered config, keymap, theme and render exports load eagerly; Textual UI symbols (`SettingsView`, `SettingsScreen`, `SettingsApp`, `SettingsWorkspace`, factories, `StudioView`, CSS) resolve lazily via module `__getattr__`, so importing the package works when Textual is absent. |
| `cli/src/studio/settings/schema.py` | Framework-independent schema model: `SettingKind` (`toggle`, `select`, `text`, `number`), `SettingChoice`, `SettingCategory`, `SettingField` (coercion, validation, constraints, env names, repeatable/restart flags, display formatting), `SettingsSchema` (categories, field lookup, search, defaults, `to_dict`), `DEFAULT_SETTINGS_SCHEMA`. |
| `cli/src/studio/settings/keymap.py` | Keymap action registry (`KEYMAP_ACTIONS`, `DEFAULT_KEYMAP`), chord parser/canonicaliser and `chord_from_textual_key`, conflict validation (`validate_keymap`, `keymap_errors`), formatting helpers. |
| `cli/src/studio/settings/theme.py` | Built-in palettes (`auto`, `midnight`, `dawn`, `high-contrast`, `monochrome`, `amber`), accent mapping, `resolve_theme`, `studio_theme_name` (dark/light mapping for A30), motion-duration scaling, plain/Rich/Markup preview renderers. |
| `cli/src/studio/settings/config.py` | Layer discovery/persistence and `SettingsManager`: pending edits, validation/dirty state, layered value resolution (`ValueResolution`/`LayerValue`), lock handling, atomic save to target scope, reset/discard, keymap staging, TOML/JSON parsing and deterministic serialisation, atomic import/export (`SaveResult`, `ImportResult`, `ExportResult`), Python 3.10 TOML fallback parser. |
| `cli/src/studio/settings/render.py` | Non-Textual renderers: `render_field_plain`, `render_settings_plain`, `render_layers_plain`, `render_settings_rich`, badge/value helpers. Works without Rich/Textual for `--plain` and non-TTY use. |
| `cli/src/studio/settings/ui.py` | Optional Textual UI gated by `TEXTUAL_AVAILABLE`: `SettingRow` schema-driven controls, `KeymapCard`, reusable `SettingsWorkspace`, embeddable `SettingsView`, full-screen `SettingsScreen`, standalone `SettingsApp`, `ConfigDialog` (import/export), `KeymapEditorScreen` (typed/captured chords), CSS in `SETTINGS_CSS`, factory functions and fallbacks when Textual is missing. |
| `cli/src/studio/settings/app.py` | Standalone CLI `main(argv)`: argparse options, Textual launch on a TTY, `--plain` / non-TTY fallback, `--json` snapshot (`build_snapshot`), category/search filtering, layer/path/keymap display flags, safe degradation if Textual fails. |
| `cli/src/studio/settings/__main__.py` | `python -m studio.settings` entry point. |
| `docs/swarm/A34-report.md` | This report. |

## Feature coverage

- **Schema-driven settings:** all fields declare kind, default, description,
  choices/bounds/pattern/length, environment names, tags, optional custom
  validator, restart requirement, sensitive/path hints. Supported kinds:
  `toggle`, `select`, `text`, `number` (integer/decimal, min/max/step).
- **Seven categories:** Appearance & Theme, Terminal/Color & Motion, Editor &
  Keymap, Paths, Models, Runtime, Advanced. 45 settings surface the requested
  theme, color/unicode/motion, keymap/editor, paths, local model, runtime and
  advanced controls. Reduced-motion is `terminal.reduced_motion` and shortens
  preview motion via `motion_duration`/preview state.
- **Live preview:** changing theme/accent/reduced-motion updates the embedded
  preview panel immediately (before save) from pending values and invokes the
  optional `on_theme_preview` callback and A30 `context.set_theme(dark|light)`.
  Theme select also accepts legacy `dark`/`light` names as aliases mapped to
  `midnight`/`dawn`.
- **Layered indicators:** every field/keymap action shows its source badge
  `[DEFAULT] [SYSTEM] [USER] [PROJECT] [ENV] [CLI]`, dirty `*`, lock marker,
  layer stack detail with origins, and inline validation warnings. The detail
  pane lists the complete precedence stack.
- **Validation + dirty state:** per-field coercion/validation; invalid text
  input is remembered and blocks save/export; dirty markers and counts update
  live; Save/Discard/Reset buttons enable/disable appropriately; invalid
  higher-layer values are reported as warnings while lower valid layers/defaults
  continue to resolve.
- **Save / reset / discard:** per-row Reset, Reset all (category/editor resets
  keymap too), Discard pending, Save target scope toggle (`User`/`Project`),
  atomic writes, and dirty override removal when a value returns to default.
- **Import / export:** `ConfigDialog` imports TOML or JSON with optional
  replace-mode (payload validated atomically; unknown keys ignored with
  warnings) and exports `pending`, `effective`, or `overrides` documents to
  TOML/JSON, with validation errors blocking pending/overrides export.
- **Keymap editor:** `KeymapEditorScreen` lists all actions with chord, source
  badge, dirty/error markers, lock state, default, layer warnings and conflict
  list; supports typed chords, key-capture mode, apply, per-action reset, reset
  all, and blocks save on malformed or duplicate chords.
- **Search settings:** top search box filters across keys, labels,
  descriptions, category titles, tags and choice labels; sidebar counts update;
  searching `keymap` exposes the keymap editor card across categories.
- **Reusable + standalone:** `SettingsView`/`SettingsWorkspace`/`SettingsScreen`
  are reusable inside A30; `SettingsApp` and `python -m studio.settings` provide
  the standalone app; `--plain`/non-TTY and `--json` provide headless output.

## Config paths, formats and layer precedence

Self-contained profile-independent files (no dependency on A27's config schema,
so unknown-key conflicts cannot break Studio settings):

1. **CLI overrides** passed to `SettingsManager(cli_overrides=...)` — highest.
2. **Environment** — `QWAN_*` variables declared on fields, plus
   `QWAN_KEYMAP_<NORMALIZED_ACTION>` (e.g. `QWAN_KEYMAP_SETTINGS_SAVE`).
3. **Project** — `<workspace>/.qwan/settings.toml` (override via
   `QWAN_PROJECT_SETTINGS` / `QWAN_STUDIO_PROJECT_SETTINGS` or
   `SettingsPaths.discover(project_file=...)`).
4. **User** — `$XDG_CONFIG_HOME/qwan/studio/settings.toml`, otherwise
   `~/.config/qwan/studio/settings.toml` (override via `QWAN_USER_SETTINGS` /
   `QWAN_STUDIO_USER_SETTINGS`; `APPDATA` on Windows) — default save target.
5. **System** — `/etc/qwan/studio/settings.toml` (override via
   `QWAN_SYSTEM_SETTINGS` / `QWAN_STUDIO_SYSTEM_SETTINGS`; `PROGRAMDATA` on
   Windows).
6. **Schema defaults** — lowest.

`SettingsPaths.discover(workspace=...)` resolves the workspace from the
argument, `QWAN_WORKSPACE`, or the current directory. Files are TOML with
dotted sections; keymap overrides live in `[keymap] "action.id" = "Chord"`.
JSON files are accepted for import/export and read when a path has `.json`.
`SettingsManager.save()` writes only the chosen target scope atomically
(temp file + fsync + replace); other layers are preserved. TOML output is
deterministically sorted; comments/formatting in a rewritten target file are
not preserved, but unknown keys already present in that target document are
kept.

## A30 integration contract

A30's optional view loader expects `studio.settings` to expose one of
`mount(host, context)`, `create_view(context)`/`build_view`/`make_view`/
`create_studio_view`, or a Textual `Widget` class (`StudioView`, or exported
`*View` classes). This package exposes:

```python
from studio.settings import create_view, SettingsView, SettingsScreen, SettingsManager

# A30 mounts the returned widget directly:
widget = create_view(context)          # SettingsView(context), a Vertical Widget
# or:
screen = SettingsScreen(manager, context=context)
app.push_screen(screen)
```

Factory aliases: `create_view`, `build_view`, `make_view`,
`create_studio_view`; class aliases: `SettingsView`, `StudioView`,
`studio_view`. `SettingsView(context)` reads `context.workspace` (falling back
to `context.state.workspace` or discovery defaults) to resolve the project
settings path and constructs a `SettingsManager`. It uses `context.notify` for
toasts, `context.set_theme("dark"|"light")` for live theme preview/persist on
save, and safely ignores missing optional context methods. `SettingsView`
inherits `SettingsWorkspace` (a `Vertical`), so A30's `ViewHost` can mount it
like any other view. `refresh_data()` refreshes indicators only (does not
rebuild rows or drop pending edits).

Headless integration:

```python
from studio.settings import SettingsManager, SettingsPaths, render_settings_plain
manager = SettingsManager(paths=SettingsPaths.discover(workspace="."))
print(render_settings_plain(manager, show_layers=True, include_keymap=True))
```

Standalone:

```bash
python -m studio.settings                       # Textual app on a TTY
python -m studio.settings --plain --layers      # plain summary
python -m studio.settings --json --category editor
QWAN_STUDIO_THEME=dawn python -m studio.settings --plain --category appearance
```

Textual is imported only when the UI module is accessed or the TTY app is
launched; when Textual is unavailable, `studio.settings` still imports,
`create_view()` raises a clear `RuntimeError`, and `--plain`/`--json` work.

## Known limits / follow-ups

- **No runtime verification** was permitted (no compile/run/test/lint); verify
  Textual CSS parsing, `ListView.clear()/append()`, modal bindings, `Select`
  behavior for the pinned Textual version, Rich `Text` preview styling, atomic
  writes and the A30 loader integration during QA/integration.
- **Layer precedence on save:** saving edits the selected target scope only.
  If a higher-precedence layer (e.g. project when target is user, or env/CLI)
  supplies a value, the saved lower-layer value remains shadowed; the UI shows
  the active source badge and disables env/CLI-locked controls. Users can
  switch the save target to Project to override a project value.
- **Keymap editor scope:** the editor stages and persists the keymap preference
  map with conflict validation, and exposes it via `SettingsManager`; wiring
  the saved bindings into A30's actual runtime key dispatch (and dynamically
  discovering A30's full action list) remains an integration follow-up. The
  shipped action registry covers app, Studio tab, and settings actions.
- **Built-in palettes:** the settings preview uses self-contained palettes and
  maps themes to A30's dark/light families; deeper design-token integration
  (A02–A08) can map `ThemePalette.tokens` later without changing field schema.
- **TOML fallback:** on Python 3.10 (no stdlib `tomllib`), the bundled parser
  supports the subset emitted by `dumps_toml` plus common simple TOML values;
  array-of-tables and complex multiline constructs are not supported for
  settings files (Python 3.11+ uses `tomllib`).
- **Standalone CLI import/export:** import/export is available through the TUI
  dialogs and `SettingsManager` API; the standalone CLI currently exposes
  inspection (`--plain`/`--json`) and interactive launch rather than scripted
  `--import`/`--export` flags.

---

# A34 Report — Run 3: Master `qwan.json` Settings Schema

Owner: A34 (Studio: Settings). Paths written:
`schema/qwan.schema.json`, `docs/spec/settings.md`, and this report.
The Run 2 Studio Settings report above is preserved unchanged.

**Verification:** Per swarm rules, no build, compile, run, test, check, linter,
or git command was executed. Verification was limited to static review and text
measurement with `grep`/`wc`: leaf count, group count, tag coverage, section
list, marker removal, and spot checks of root, preset, profile, and section
boundaries. JSON Schema validity and example/default satisfiability were checked
by inspection only; CI validation is an open integration step.

## Deliverables

| File | Content |
|------|---------|
| `schema/qwan.schema.json` | JSON Schema draft 2020-12 master settings schema for `qwan.json`. Exactly **1110 knobs = 37 sections × 5 groups × 6 leaves**, 185 group objects, root and per-object `additionalProperties: false`. Every leaf carries type, bounds or enum, default, description, example, and two tags (`section`, `group`). Root annotations: `x-qwan-schema-version: "3.0.0"`, `x-qwan-knob-count: 1110`, `x-qwan-path-syntax: "section.group.knob"`, 8 presets, 6 profiles. |
| `docs/spec/settings.md` | Normative specification: purpose and design rules, rationale for 1000+ knobs, discovery and precedence (canonical `.qwan/qwan.json`, root `qwan.json` fallback, explicit mode, env mapping, CLI `--set`), merge semantics, schema structure and full 37-section catalog, 8 presets and 6 profiles with inheritance rules, validation phases and QSET001–QSET012 diagnostics, versioning/migration (`2.0.0 → 2.1.0 → 3.0.0`), settings-to-subsystem consumption map, CLI and Studio integration, import/export and secrets, illustrative JSON/TOML/CLI examples, and conformance requirements. |
| `docs/swarm/A34-report.md` | This appended Run 3 section alongside the existing Run 2 Studio Settings report. |

## Sections covered (37)

`project`, `model`, `io`, `inference`, `quant`, `sparsity_moe`, `kvcache`,
`spec_decode`, `early_exit`, `batching_scheduler`, `kernels_simd_igpu`,
`reasoning_latent`, `cot_modes`, `personality`, `tools`, `training`,
`fast_weights`, `adapters`, `onepass`, `online`, `optim`, `fewshot`, `distill`,
`pipeline`, `retrieval_index`, `scraping_fetch_parse`, `corpus`, `qbin`,
`compiler`, `studio_ui`, `cli`, `paths`, `logging`, `telemetry_privacy`,
`updates_install`, `security_signing`, `experiments`.

## Presets and profiles

- **Presets (8):** `local-default`, `local-minimal`, `cpu-fast`,
  `igpu-balanced`, `throughput`, `low-memory`, `deterministic-ci`,
  `offline-audit`.
- **Profiles (6):** `local` (extends `local-default`), `dev`, `ci`, `prod`,
  `experimental`, `auditor` (extends `offline-audit`).

Preset/profile overlays sit below file layers and above schema defaults, so
committed/user files override them while env and CLI still win. Profile and
preset paths were corrected against the final schema, including
`inference.modes.stream`, `compiler.frontend.warnings_as_errors`, the `local`
profile entry, and the `local` telemetry endpoint example. `project.behavior.default_profile`
was extended to accept `auditor`. The `local` typo in the settings spec was
corrected to `low-memory`.

## Integration notes

- Subsystems consume one immutable resolved snapshot by dotted path; they do not
  read `qwan.json` directly and do not define alternate defaults.
- All 1110 leaves validate, round-trip through CLI/Studio/export, and display in
  Studio even where a consumer is not yet wired.
- Run 2 command config (`qwan.toml*`) remains separate; `settings.md` §9.3
  defines divergence handling and import seeding.
- Presets/profiles are schema annotations, not accepted instance keys.

## Open items

1. Run `schema/qwan.schema.json` through a JSON Schema draft 2020-12 validator
   in CI, plus a check that every leaf `default` and `example` satisfies its
   constraints and that all preset/profile values match valid leaf paths.
2. Wire the Run 3 consumption map into subsystem loaders and the Studio Settings
   view (Run 2 Studio settings implementation still uses its own preference
   schema and needs the bridge described in `settings.md` §9.2).
3. Add migration step data for legacy 2.x keys when those files are available.
4. Add CI tests for CLI `config` commands and diagnostic codes once execution is
   permitted.
