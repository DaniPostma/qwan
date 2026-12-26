# A40 Report — Studio Onboarding / First-Run Flow (Run 3)

Owner: A40. Wrote only under `cli/src/studio/onboarding/` and this report.
No compile, build, run, test, check, lint, or git command was executed;
verification was limited to reading repo sources/docs and manually re-reading
every authored file. No third-party AI was used and there are no TODO stubs.

## What shipped

A complete first-run onboarding package for QWAN Studio:

`splash → project wizard → preset pick → knob diff review → ready-to-go`

It ships as a standalone TUI/CLI, a headless controller usable without
Textual, reusable screens reachable through `qwan studio`'s optional view
loader contract, and plain/Rich fallbacks for non-TTY, `--plain`/`--json`, or
hosts without Textual.

| File | Purpose |
|---|---|
| `models.py` | Pure-stdlib value models and validation: `KnobSpec`, `KnobChange`/`diff_knobs`, `Preset`, `ProjectDraft`, `OnboardingProfile`, `OnboardingState`, `CreationOutcome`, `QuickAction`, `OnboardingResult`, `DocLink`, `HelpSection`; step metadata; project/model-name/directory/relative-path validation; `slugify`, `derive_model_name`, `normalize_template`, knob coercion/validation helpers. |
| `catalog.py` | Curated onboarding knob catalog, schema-leaf inspection of `schema/qwan.schema.json`, presets (`local-assistant`, `tiny-lab`, `retrieval-notes`, `classifier`, `edge-embedder`, `blank`), grouped knob paths, enum detection, `why_1000_knobs()` help sections, docs links, `qwan_json_example()`, and `catalog_stats()`. |
| `state.py` | `OnboardingPaths`, atomic `OnboardingStore` persistence, completion marker writing compatible with `shell.splash.context`, `reopen()`/`reset()`, `nest_knobs()`, and atomic `write_qwan_json()` with existing-file deep merge. |
| `adapters.py` | Defensive `InitAdapter` handoff to the landed project-wizard package `commands.init` (maps drafts to init options/scaffold calls, normalizes results), plus a complete local fallback scaffold when the package cannot be imported. |
| `workflow.py` | UI-agnostic `OnboardingFlow` controller: step navigation/validation, draft editing, preset selection, knob set/toggle/cycle/reset, knob-review skip, project creation, `qwan.json` write, profile persistence, quick actions, skip/cancel/reopen/reset, snapshots. |
| `theme.py` | Semantic palettes (`DARK`, `LIGHT`, `MONO`, `ANSI`) and `resolve_palette()` matching the CLI dark "lab" tokens. |
| `render.py` | Plain-text and optional Rich renderers for every screen, help modal content, examples, presets, status, and ready summary; `print_screen()`; `RICH_AVAILABLE`. |
| `ui.py` | Optional Textual UI (import-guarded): reusable `SplashStep`, `ProjectStep`, `PresetStep`, `KnobsStep`, `ReadyStep`, `WhyKnobsScreen` modal, embeddable `OnboardingWorkspace`/`OnboardingView`, full-screen `OnboardingScreen`/`OnboardingApp`, `ONBOARDING_CSS`, keyboard handling, clipboard/status helpers, and studio-loader factories (`mount`, `create_view`, `build_view`, `make_view`, `create_studio_view`, `StudioView`/`studio_view`). |
| `app.py` | Standalone argparse CLI: TUI launch with plain/Rich fallback, flags for project/template/dataset/checkpoint/train/git/force/dry-run, `--preset`, repeatable `--set PATH=VALUE`, `--skip-knobs`, `--yes`, `--skip`, `--reset`, `--rerun`, `--status`, `--why-knobs`, `--examples`, `--list-presets`, `--theme`, `--width`, `--plain`, `--json`, `--tui`, `--version`; exit codes 0/1/2/130. |
| `__init__.py` | Public core exports and lazy Textual exports through `__getattr__`, so importing `studio.onboarding` works without Textual/Rich. |
| `__main__.py` | `python -m studio.onboarding` entry point. |
| `README.md` | Usage, state/marker paths, overrides, and embedding notes. |

## Screen flow and feature coverage

1. **Splash** — welcome, cost/benefit explanation of the broad `qwan.json`
   schema, "Why 1000 knobs?" help (`?`/F1 or `--why-knobs`), docs links,
   example document, `Skip setup` (`s`/button/`--skip`), and keyboard-first
   start/continue.
2. **Project wizard** — name, target directory, template
   (`language-model`, `classifier`, `embedding`, `blank` with aliases),
   `.qms` model identifier, description, dataset/checkpoint hints, include-train,
   git-init, overwrite, and dry-run options. Validation mirrors init rules and
   reports field errors inline/plain.
3. **Preset pick** — six curated starting points with badges, descriptions,
   and highlights; selecting one fills the template and knob draft while
   preserving project identity fields. `Skip knob review` keeps preset values.
4. **Knob diff review** — shows the curated ~35 high-signal knobs grouped by
   project/model/quantization/inference/training/tools/personality, diffed
   against schema defaults. Every reviewed value is shown and written
   explicitly to `qwan.json`; edits, boolean toggles, enum cycling, reset to
   preset/default, and skip are supported. Copy explains that other schema
   knobs retain defaults rather than claiming the file only lists diffs.
5. **Ready-to-go** — project directory, template, preset, changed-knob count,
   `qwan.json` path, creating adapter, git status, warnings, and quick actions
   (compile, train where applicable, open studio, doctor, docs), with copy,
   re-run/reset, finish/quit, and dry-run outcome wording.

Shared behavior: back navigation (disabled once a project is created),
visited-step rail, progress text, status/error bar, plain/Rich mirrors of all
copy, `--json` snapshots, and keyboard shortcuts (Enter/Next, Esc/Back, `?`/F1
help, `s` skip, `q` quit, ready `c` copy, `r` re-run/reset).

## Persistence and `qwan.json`

- State file: `${XDG_CONFIG_HOME:-~/.config}/qwan/studio/onboarding.json`,
  written atomically (temp file + fsync + replace, mode 0600).
- Marker file: mirrors `shell/splash/context.py`: `$QWAN_HOME/onboarding-complete`;
  if `QWAN_CONFIG_DIR` is set explicitly, `<that>/onboarding-complete`; otherwise
  `${XDG_STATE_HOME:-${XDG_CONFIG_HOME:-~/.config}}/qwan/onboarding-complete`.
  This lets the splash and studio agree that first-run setup was completed or
  skipped. A marker-only install is treated as completed on load.
- Overrides: `QWAN_ONBOARDING_STATE`, `QWAN_ONBOARDING_MARKER`,
  `QWAN_CONFIG_DIR`, `QWAN_ONBOARDING_THEME` (also accepts `QWAN_THEME`).
- Completion persists profile defaults (preset, project name/directory,
  template, all reviewed knobs, skip-review flag, `qwan.json` path), completion
  timestamps, run count, and whether the "why knobs" help was seen.
- Re-run: `--rerun` removes the completion marker and clears completion/skip
  flags while retaining the saved profile as editable defaults for a fresh
  pass (`OnboardingStore.reopen()` / `OnboardingFlow.rerun_onboarding()`).
- Reset: `--reset` (and the TUI reset action) removes state file and marker
  and starts from a clean default draft.
- Project creation goes through `InitAdapter`, then `write_qwan_json()` writes
  schema-shaped nested `qwan.json` into the created project directory with all
  reviewed/draft knobs (merged over any existing JSON object). Onboarding
  metadata is kept out of `qwan.json`.

## Schema honesty

`schema/qwan.schema.json` describes itself as 37 sections / 1110 knobs, but the
bundled snapshot inspected at authoring time contained 25 sections / 720 leaf
knobs plus an empty `__CHUNK__` placeholder. `catalog_stats()` dynamically
reports both the documented totals and the bundled snapshot counts, and the
help/plain/TUI copy cites both so onboarding does not overstate the local file
while still explaining the documented ~1000-knob scope.

## Integration notes (actual landed packages)

- **Project wizard (`cli/src/commands/init/`, A15 in Run 2):** the prompt's
  "project wizard" is actually `commands.init`, not A35. `InitAdapter` imports
  it defensively (`commands.init` first, then prefixed fallbacks), accepts its
  options/scaffold structures, maps `ProjectDraft` fields, and normalizes
  files/git/compiled/spec paths. If import or construction fails it falls back
  to a complete minimal local scaffold instead of breaking first run.
- **Studio shell (`cli/src/commands/studio/`, A30):** `ViewHost`'s optional
  loader looks for `mount`/`mount_view`, `create_view`/`build_view`/
  `make_view`/`create_studio_view`, or `StudioView`/`View`/`Panel`. `ui.py`
  exposes all of these, with `mount(host, context)` returning an
  `OnboardingView` widget for the loader to mount. Note A30's current
  `discovery.py` `VIEW_SPECS` has no onboarding tab entry, so wiring a tab
  requires an integrator change outside this task's allowed paths; the
  package/loader contract is ready for it.
- **Splash (`cli/src/shell/splash/`):** marker discovery and env precedence in
  `state.py` were aligned with `shell/splash/context.py` (`QWAN_HOME`,
  `XDG_STATE_HOME`/`XDG_CONFIG_HOME`, default `~/.config/qwan`), so completion
  or skip suppresses the splash's first-run hint.
- **A35 (install scripts):** no runtime import. The package works from a
  checkout or installed CLI; `catalog.py` falls back to static metadata if the
  repo's `schema/qwan.schema.json` is not shipped in an install.
- **A36 (packaging):** imports stay stdlib-only at module load; Textual and
  Rich are optional/lazy. `python -m studio.onboarding` and
  `studio.onboarding.app.main` are the intended entry points for launchers.
- **A37 (Studio shell redesign, `cli/src/studio/shell/`):** no direct import
  (avoids coupling and circular shell dependencies), but onboarding's palette
  and step vocabulary are consistent with the shell's `OnboardingStep`/
  `DEFAULT_ONBOARDING_STEPS` concepts. A37 owns its own shell state under
  `$XDG_STATE_HOME/qwan/studio/shell.json`; onboarding's config/state path is
  separate (`.../qwan/studio/onboarding.json`) to avoid clobbering it.
- **A38 (uninstaller):** no code dependency. State and marker live under
  standard QWAN config/state locations already covered by uninstall discovery
  patterns; `qwan.json` lives in user project directories, not install state.
- **A39 (Studio settings view, `cli/src/studio/views/settings/`):** no direct
  import. Settings owns full-schema editing/layered configuration; onboarding
  intentionally reviews only a curated high-signal subset and explains the
  remaining knobs via help/docs links. Both read the same schema snapshot and
  render through the shared palette spec without conflicting paths.

## Visual rationale

The onboarding UI follows `docs/spec/cli-theme.md`: deep blue-black canvas
(`#080c12`), restrained raised surfaces, a single mint-teal accent (`#57e3c2`)
for progress/primary action, muted blue-gray secondary text, and semantic
info/success/warning/danger colors. Every state is carried by words and glyphs
as well as color, corners are rounded rather than boxed-nested, spacing groups
related fields, and motion is minimal feedback only. Plain output drops color
entirely and uses `[x]/[>]/[-]/[ ]` markers; Rich and Textual share the same
copy and token structure. Light/mono/ANSI palettes preserve legibility for
different terminals.

## Verification limitations

Only static inspection was performed: reading repo sources/specs/reports and
re-reading the authored files. No import, syntax compilation, unit test,
snapshot render, Textual mount, CLI invocation, packaging build, or lint was
executed. Therefore runtime behavior (especially Textual widget events,
`commands.init` adapter calls against the live package, and Rich layout
rendering) is unverified by execution and should be exercised by the
integrator's normal test run.
