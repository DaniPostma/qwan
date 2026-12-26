# A30 Report — Command: Studio (full-screen TUI launcher)

Owner: A30. Owned paths written: `cli/src/commands/studio/`, `docs/swarm/A30-report.md`.
No compile, build, run, test, check, lint, or git command was executed in this
pass. Verification was limited to file inspection and manual review.

## What shipped

`qwan studio` is the product front door: a full-screen Textual shell with
Rich fallbacks, session restore, a tab system, optional integration of the
A31–A34 studio view packages, and a non-TTY overview.

| File | Purpose |
|------|---------|
| `cli/src/commands/studio/constants.py` | App name/version fallback, tab IDs/labels/shortcuts/descriptions, model file suffixes, recent limit, shared shortcut table. |
| `cli/src/commands/studio/discovery.py` | Pure filesystem (no Textual/Rich) discovery of optional view modules under `cli/src/studio/` and local model artifacts (`.qbin`, `.qms`, `.weights`, `.qstate`, `.qpack`). Handles missing files and corrupt state gracefully. |
| `cli/src/commands/studio/state.py` | `StudioState` / `RecentEntry` / `StudioStateStore`: loads/saves `$QWAN_HOME/studio-state.json` (default `~/.qwan/studio-state.json`) atomically (temp file + fsync + replace), normalizes fields, clamps recent list, falls back to defaults on corrupt JSON with `load_error`. |
| `cli/src/commands/studio/themes.py` | Dark/light theme metadata shared by the Textual shell (via `App.dark`) and the Rich/plain fallback. |
| `cli/src/commands/studio/fallback.py` | `build_overview()` snapshot, plain-text renderer, Rich renderer (panels/tables/clickable folder links), JSON serialization. Used for non-TTY, `--no-tui`, `--overview`, `--plain`, `--json`, and Textual-missing degradation. |
| `cli/src/commands/studio/views.py` | `StudioContext` handed to optional views; built-in `HomeView` (workspace snapshot, quick actions, recent work list, module status matrix); built-in `BuiltinSettingsView` (theme/sidebar/clear-recent/copy-state + A34 notice); `PlaceholderCard` ("module not yet installed" + expected module/path/link/CLI hint + Check again/Copy path); `ErrorCard` (import/entry failures surfaced verbatim + Retry); `ViewHost` async loader. |
| `cli/src/commands/studio/overlays.py` | `CommandPalette` modal (`Ctrl+P`): fuzzy token filtering over tabs/actions/recent work, keyboard + mouse selection; `ModelPicker` modal (`Ctrl+O`): searches discovered artifacts, accepts typed paths, offers clear-selection; `HelpScreen` shortcut reference. |
| `cli/src/commands/studio/tui.py` | `StudioApp`, `MainScreen`, `TopBar` (brand/breadcrumbs/context/buttons), `Sidebar` (clickable/keyboard nav), `StatusBar`, `ToastArea`/`ToastItem`, `SplashScreen`, full Textual CSS, keybindings, focus, theme toggle, tab switching, model/recent actions, command dispatch. |
| `cli/src/commands/studio/cli.py` | `build_parser()`, `run_studio(argv=None, stream=None)`, `main()`; TTY detection, `--tui`/`--no-tui`/`--overview`/`--plain`/`--json`, workspace/model/tab/theme overrides, splash control, Textual ImportError degrade. Workspace must exist (exit code 2 otherwise). |
| `cli/src/commands/studio/__init__.py` | Public exports (`run_studio`, `main`, state store, overview helpers); lazily exposes `StudioApp`/`MainScreen`/`SplashScreen` so importing the package never imports Textual. |
| `cli/src/commands/studio/__main__.py` | `python -m commands.studio` entry. |

## Feature coverage

- **Full-screen Textual app + top bar/breadcrumbs/status:** `TopBar` shows
  brand, current tab description breadcrumb, workspace/model context badges,
  Palette/Models/Theme/Help buttons; `StatusBar` shows contextual tone-colored
  messages and key hints.
- **Sidebar navigation + tabs:** Home, Models, Graph, Train, Inspect,
  Compiler/Jobs, Settings (`1`–`7`, clickable sidebar `ListView`), active tab
  persisted in state.
- **Session restore:** workspace (falls back to cwd if missing), active tab,
  theme, sidebar visibility, selected model, and recent work list restored from
  `$QWAN_HOME/studio-state.json`; saved on each mutation and on unmount.
- **Quick actions:** Home grid (palette, model picker, Compile/Jobs, Train,
  Inspect, Theme, Refresh) plus top-bar buttons and palette actions.
- **Model picker overlay:** scans workspace, `models/`, `compiled/`, and
  `$QWAN_HOME/models` (depth 2, deterministic, no network), lists recent models
  even if missing, filters as you type, accepts an existing path typed in the
  input, marks missing files, supports clear selection.
- **Recent work list:** Home list from persisted recents with kind/path/time ago
  and missing marker; click/Enter opens workspace, selects model, or switches
  to the stored tab; clear via action palette / built-in Settings.
- **Command palette integration:** `Ctrl+P` opens the app palette listing all
  tabs, theme toggle, model picker, refresh, sidebar toggle, copy workspace,
  clear recent/model, help, quit, and recent work entries. `StudioApp`
  additionally exposes `palette_commands()` and `execute_command(id)` for shell
  palette/integrator reuse.
- **Splash boot:** `SplashScreen` with brand, version/theme, workspace name,
  staged status text, auto-dismiss (~0.9s), skip via Enter/Space/Esc; disable
  with `--no-splash` or `QWAN_STUDIO_NO_SPLASH`/`QWAN_NO_SPLASH`.
- **Theme toggle:** `Ctrl+T`, top-bar Theme button, Home quick action, Settings
  buttons, or palette command; updates `App.dark` plus persisted `theme`,
  refreshes chrome/views, and reports in the status/toast area.
- **Toast/status area:** capped (4) bottom-right toasts with info/success/
  warning/error styling, auto-dismiss timer, plus persistent status line.
- **Optional A31–A34 view loading with honest placeholders:**
  - Graph → `studio.graph` (`cli/src/studio/graph/`)
  - Models / Inspect → `studio.explorer` (`cli/src/studio/explorer/`) then
    `studio.models` / `studio.inspect`
  - Train → `studio.train` (`cli/src/studio/train/`)
  - Settings → `studio.settings` (`cli/src/studio/settings/`); when absent, a
    real built-in Settings view handles core settings and shows an explicit
    A34 "not yet installed" notice with path/link.
  - Compiler/Jobs → `studio.compiler` then `studio.jobs`; absent → placeholder
    card with CLI fallback hint.
  - Missing modules render "`<Tab>` view module not yet installed" with expected
    module/path, `file://` folder link, CLI hint, and Check again/Copy path
    actions. Modules that exist but fail to import/instantiate/render show an
    `ErrorCard` with the exception, retry, and link. No fake view content is
    rendered for missing modules.
- **Keyboard + mouse:** `1`–`7`, `Ctrl+P`, `Ctrl+O`, `Ctrl+T`, `Ctrl+B`,
  `Ctrl+R`, `?`/`F1`, `Ctrl+Q`, `Esc`; clickable sidebar/list rows, buttons,
  pickers, palette rows; Up/Down/PageUp/PageDown navigation in overlays.
- **Non-TTY fallback:** when stdin/stdout is not a TTY (or `--no-tui` /
  `--overview` / `--json`, or Textual import fails), prints a plain overview
  (or Rich panels on a TTY) showing workspace, model, theme, active tab, state
  file, per-tab module status/paths, recent work, and shortcuts. `--json`
  emits a machine-readable snapshot without writing state.

## Optional view module contract (A31–A34 / integrators)

Modules are imported lazily from `cli/src` with the `studio` package prefix.
A module may expose any one of:

1. `mount(host, context)` — sync or async; may populate `host` (a Textual
   `Container`) and return a widget, or return `None` after populating it.
   `mount(host)` and `mount(context)` are also detected by signature/name.
2. `create_view(context)` / `build_view(context)` / `make_view(context)` /
   `create_studio_view(context)` — return a Textual `Widget`.
3. A Textual `Widget` subclass exported as `StudioView`, `View`, or `Panel`,
   or any exported class whose name ends in `View`/`Panel`.

`StudioContext` exposes: `app`, `store`, `state`, `tab`, `workspace`, `theme`,
`model`, `recent`, `notify(message, tone)`, `set_status(message, tone)`,
`open_tab(tab)`, `set_theme(theme)`, `add_recent(path, title, kind)`,
`refresh()`, and `as_dict()`. Values are read from shared `StudioStateStore`,
so views can mutate/persist through it.

## Public entry points for integration

```python
from commands.studio import main, run_studio, StudioStateStore, build_overview
from commands.studio.tui import StudioApp

# A44 integrator wiring: qwan studio -> commands.studio.main(argv)
exit_code = run_studio(["--workspace", ".", "--tab", "graph"])
```

CLI options: `-w/--workspace PATH`, `-m/--model PATH`, `-t/--tab
{home,models,graph,train,inspect,compiler,settings}`, `--theme {dark,light}`,
`--no-splash`, `--tui`, `--no-tui`/`--overview`, `--plain`, `--json`,
`--version`, `--help`.

Environment: `QWAN_HOME` (state directory), `QWAN_STUDIO_NO_SPLASH` /
`QWAN_NO_SPLASH` (skip splash).

## Open items / integration notes

1. `docs/spec/cli-stack.md` and `docs/spec/cli-*.md` were not present at the
   time of this pass; implementation followed the Run 2 ledger's provisional
   conventions (Python 3.10+ union annotations with `from __future__ import
   annotations`, source root `cli/src/`, Textual + Rich, stdlib otherwise).
   Reconcile Textual/Rich version pins during A44/A36 integration.
2. Entry wiring remains reserved to A44 (`qwan = qwan_cli.main:main`); A30
   exports `main(argv)`/`run_studio(argv)` for `commands.studio`.
3. Textual CSS uses built-in `$surface/$panel/$primary/$success/$warning/$error`
   variables and `App.dark` for theming; no external design-token import is
   required. If A02–A08 tokens are wired later, the CSS can be mapped without
   changing widget contracts.
4. Optional view modules were not yet present under `cli/src/studio/` during
   this pass, so their integration was validated by inspection against the
   loader contract above rather than by loading real modules. Placeholder and
   error paths are the intended behavior until those modules land.
5. Command palette is implemented as the studio's own overlay integrated with
   all studio actions/tabs/recents (Textual's built-in palette is disabled to
   avoid key conflicts). `palette_commands()`/`execute_command()` are exposed
   if A09's shell palette registry is later wired in.
6. Because no execution was permitted, runtime behavior (Textual API/CSS
   parsing, Rich rendering, file writes) was not exercised; review during QA.
