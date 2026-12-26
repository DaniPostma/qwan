# A37 Report — Studio Shell Redesign (Run 3)

Owner: A37. Wrote only inside `cli/src/studio/shell/` and this report.
No compile, build, run, test, check, lint, or git command was executed; all
verification was manual source inspection. Python floor is 3.10+; the package
uses the standard library only at import time and loads Rich/Textual lazily.

## What shipped

A complete, standalone Studio terminal shell package with a Textual
front-end, a Rich snapshot renderer, a plain-text fallback, a headless
controller, and a standalone CLI (`python -m studio.shell`).

| File | Purpose |
|---|---|
| `models.py` | Pure value models: `Breakpoint`, `Tone`, `StatusState`, `Region`, `ScreenKind`, `Rect`, `BreadcrumbSegment`, `TabSpec`, `ViewSpec`, `ActionSpec`, `RecentProject`, `OnboardingStep`/`DEFAULT_ONBOARDING_STEPS`, `LayoutState`, `SessionState`, `ShellStatus`, `TopBarState`, `SidebarItem`/`SidebarState`, `KeyHint`, `ShellSnapshot`. All models support dict round-trips where persisted. |
| `glyphs.py` | Cell-width helpers (`char_width`, `text_width`, `truncate`, `truncate_middle`, `truncate_left`, `wrap`, `pad`), Unicode/ASCII box drawing (`BoxChars`, `ShellGlyphs`), glyph vocabulary, gradient rules, progress bars, spinner, keycap and hint formatting. |
| `theme.py` | Built-in themes (`qwan-dark`, `qwan-light`, `qwan-high-contrast`, `qwan-mono`), optional shared `design.tokens` blending with standalone fallbacks, `ShellTheme`, `ThemeManager`, `StyleResolver`, `ShellStyle`, `ColorTier`, ANSI-16 mapping, colour-tier detection, motion policy (`MotionConfig`, `resolve_motion`, `resolve_reduced_motion`) and ASCII glyph detection (`resolve_glyph_mode`). All colour literals live here. |
| `state.py` | Defensive JSON persistence at `$XDG_STATE_HOME/qwan/studio/shell.json` (or `QWAN_STUDIO_STATE_DIR`/`~/.local/state/...`), atomic temp-file + `os.replace` writes, layout/tab/theme/keymap preferences, recents (pin/remove/limit/sidebar slice), onboarding progress, reset helpers. |
| `registry.py` | `ViewRegistry` (built-in Home/Compiler/Train/Inspect/Run/Chat/Plugins/Doctor views, plugin namespacing, resolution, ordering), `CommandRegistry` (palette actions, command registration, plugin unregistration, view-navigation actions, fallback search), and `ShellViewContext` — the callback/state bridge for screens, widgets, plugins, and headless use. |
| `layout.py` | Responsive `LayoutPlan` geometry for wide/comfortable/standard/compact/narrow/too-small terminals, gutters, top bar, breadcrumbs, sidebar/rail, main pane, tabs (2 rows), context panel, key hints, status bar, and overlay rectangles (`palette_geometry`, `modal_geometry`, `modal_body_geometry`, `toast_rect`, `toast_width`). |
| `canvas.py` | Fixed-size cell `Canvas` with wide-character accounting, clipping, fills, styled lines/segments, boxes, scrim, plain output and lazy Rich `Text` output. |
| `palette.py` | `PaletteEntry`/`PaletteMatch`/`PaletteGroup`/`PaletteState`, `PaletteModel` (fuzzy filtering, grouped display order, recents, selection, group jumps, Tab completion), `PaletteController` (registry sync, command aliases, execution, error containment), `PaletteHook`, and optional legacy `shell.palette` adapter (`palette_commands_from_legacy`). |
| `notifications.py` | `Toast`/`ToastConfig`/`ToastManager`: stack limit, dedupe, sticky errors, warning/info dwell, injectable monotonic clock, modal pause/resume, history, progress updates, plain fallback, optional legacy bridge. |
| `modals.py` | `ModalButton`/`ModalSpec`/`ModalState`/`ModalOutcome`, `ModalManager` (single active modal, queue, focus trap, input cursor editing, validation, scrolling), and spec builders for confirm, input, help, notifications, onboarding, and error dialogs. Destructive confirms focus Cancel by default. |
| `help.py` | Canonical keybinding table from `docs/spec/cli-keybinds.md`, `HelpModel` merging registry actions with canonical bindings, grouped searchable sections, and `HelpController` with filter, selection, and detail pane. |
| `components.py` | Canvas renderers for top bar, breadcrumbs, sidebar/rail, tabs, key hints, status bar, toasts, modal (confirm/input/error/onboarding), palette, help, notification history, main content, context panel, resize message, and `render_snapshot`/`RenderKit`. |
| `screens.py` | Headless `ShellEngine` (state, registries, theme, layout, palette, help, modals, toasts, key dispatch, status, recent projects, onboarding, quit confirmation, snapshot/render helpers) plus workspace view templates and recent-projects screen content. |
| `app.py` | Optional Textual front-end (`ShellFrame`, `ShellScreen`, `ShellApp`, `create_app`, `run_textual`, `normalize_key`). Textual imports are guarded; without Textual the module still imports and placeholders raise a clear error. |
| `cli.py` | Standalone `argparse` CLI: `--theme`, `--list-themes`, `--plain`, `--rich`, `--ascii`, `--no-color`, `--color`, `--no-motion`, `--width`, `--height`, `--project`, `--model`, `--profile`, `--state-path`, `--no-state`, `--reset-state`, `--reset-onboarding`, `--no-onboarding`, `--screen`, `--keys`, `--version`. Auto mode launches Textual only for an interactive TTY; otherwise it prints one Rich/plain frame. |
| `__main__.py` | `python -m studio.shell` entry point. |
| `__init__.py` | Public exports, `__version__ = "3.0.0"`, `create_engine`, and lazy `__getattr__` resolution for Textual/CLI symbols so importing the package never requires Textual or Rich. |

## Public API and integration contracts

### Engine and rendering

```python
from studio.shell import ShellEngine, render_snapshot

engine = ShellEngine(
    theme_name=None,          # falls back to persisted state, QWAN_THEME, qwan-dark
    ascii_mode=None,          # None auto-detects from env/TERM/encoding
    no_color=False,
    force_color=None,         # auto | truecolor | 256 | 16 | none
    no_motion=None,
    store=None,               # StateStore or custom compatible store
    width=100, height=30,
    project_name="", project_path="", model_target="",
    profile="dev", version="", health_warning="",
    auto_onboarding=True,
    env=None,
)

snapshot = engine.build_snapshot(width, height)   # ShellSnapshot (headless)
canvas = engine.render_canvas(width, height)      # Canvas
plain = engine.render_plain(width, height)        # str
rich = engine.render_rich(width, height)          # rich.text.Text (lazy import)
handled = engine.handle_key("Ctrl-K")             # bool: needs redraw
engine.tick(now=monotonic_seconds)                # advances toast timers
```

- `render_snapshot(snapshot, theme=..., resolver=..., glyphs=..., plan=...)`
  renders any `ShellSnapshot` without an engine or Textual.
- `Canvas.to_plain()` and `Canvas.to_rich()` share the same cell buffer.
- `ShellSnapshot` carries top bar, breadcrumbs, sidebar, tabs, main/context
  lines, key hints, status, toasts, modal, overlay, focus region, theme, and
  screen kind; consumers may build snapshots directly.

### Registries and context (A38/A39/A40 and launcher)

```python
from studio.shell import (
    ViewRegistry, CommandRegistry, ShellViewContext,
    ViewSpec, ActionSpec, Tone, RecentProject,
)

views = ViewRegistry()                     # built-ins included by default
views.register(
    ViewSpec(
        id="workspace",
        title="Workspace",
        icon="project",
        group="Project",
        description="Project workspace",
        order=15,
        keywords=("project", "files"),
        factory=lambda ctx: ["your lines here"],   # or a renderer owned by the view
    ),
    plugin="a38",
)

commands = CommandRegistry(views)
commands.register_command(
    "project.open",
    "Open project",
    callback=lambda ctx: ...,
    group="Project",
    keys=("Ctrl-O",),
    plugin="a38",
)

ctx = ShellViewContext(
    store=engine.store,
    views=views,
    commands=commands,
    themes=engine.themes,
    motion=engine.motion,
    style=engine.resolver,
)
```

Key contracts:

- **Views** are identified by `qualified_id` (`id` or `plugin.id`). Register
  with `ViewRegistry.register` / `register_view`; remove with `unregister` /
  `unregister_plugin`. `factory(ctx)` may return a string or iterable of lines
  (rendered by `build_view_lines`), or consumers can render custom content by
  keying off `view.id` in their own screen layer.
- **Actions** registered via `CommandRegistry.register` /
  `register_command` appear in the command palette and help overlay. Callbacks
  may accept zero arguments or one `ShellViewContext`; exceptions raised by
  callbacks are contained by `PaletteController` and surfaced as error toasts.
  Built-in actions (`palette.open`, `help.open`, `theme.cycle`, `sidebar.toggle`,
  `context.toggle`, `notifications.toggle`, `screen.refresh`, `screen.redraw`,
  `app.quit`, `onboarding.restart`) work without callbacks.
- **`ShellViewContext`** exposes `navigate(view_id)`, `set_status(...)`,
  `notify(title, body, tone=..., dwell_ms=..., action_label=...)`,
  `open_palette(prefix=...)`, `open_help()`, `open_modal(kind, **kwargs)`,
  `confirm(...)`, `prompt(...)`, `cycle_theme()`, `toggle_sidebar()`,
  `toggle_context()`, `invoke(action_id)`, `breadcrumbs()`, and `quit()`.
  Integration callbacks (`on_navigate`, `on_status`, `on_toast`, `on_modal`,
  `on_palette`, `on_help`, `on_quit`, `on_theme_change`, `on_redraw`) are all
  optional, so plugins and headless tests can construct a context without a
  running Textual app.
- **Status**: `engine.set_status(state=..., context=..., transient=...,
  progress=..., elapsed_seconds=..., tone=...)`; `StatusState` is
  `ready|running|warning|error|idle|loading|cancelled` and always pairs a
  glyph/word with colour.
- **Notifications**: `engine.toasts.push/info/success/warning/error(...)`,
  `dismiss`, `clear`, `history`, `activate`, `pause`/`resume`, `tick`.
- **Modals**: `engine.confirm(...)`, `engine.prompt(...)`,
  `engine.open_modal("error"|"onboarding"|"confirm"|"input"|ModalSpec, ...)`;
  outcomes are returned by `ModalManager` and dispatched by the engine.
- **Themes**: `engine.themes.register(ShellTheme(...), select=False)`,
  `select(name)`, `cycle(step)`, `THEMES`, `list_themes()`, `resolve_theme()`.
  `ShellTheme.tokens` is the complete semantic palette; `with_overrides(**kw)`
  supports plugin palettes. `ShellTheme.textual_variables()` yields
  `qwan-*` CSS variables.
- **Persistence**: `StateStore(path=None, env=None, autosave=False)` with
  `load/save/maybe_save/reset`, `record_recent/remove_recent/clear_recents/
  toggle_pin_recent/recent_projects/sidebar_recents`, onboarding helpers,
  layout/tab/theme setters. `StateStore.state` is a `SessionState`; writes are
  atomic and corrupt files fall back to defaults with `last_error` set.
- **State location**: `$QWAN_STUDIO_STATE_DIR/shell.json` if set, else
  `$XDG_STATE_HOME/qwan/studio/shell.json`, else
  `~/.local/state/qwan/studio/shell.json`. `--no-state` uses an in-memory
  store that never touches disk.

### Integration notes for A38 / A39 / A40

- **A38 (project/workspace layer)**: register project/workspace views and
  project actions on the shared registries; use `RecentProject` +
  `StateStore.record_recent` for recents and `ShellViewContext.navigate` for
  transitions. Supply `project_name`, `project_path`, and `model_target` to
  `ShellEngine` so top bar, breadcrumbs, sidebar, status bar, and context
  panel populate automatically. Open the recent-projects launcher with
  `engine.show_recent()` (or `--screen recent`).
- **A39 (runtime/training/chat layer)**: register runtime views/actions and
  drive status with `StatusState.RUNNING`/`progress`/`elapsed_seconds`; running
  state changes the top-bar rule and status cluster, and quitting prompts for
  confirmation while `StatusState.RUNNING`. Use `ToastManager` for
  progress/error feedback (`update_progress`, sticky errors) and `engine.prompt`
  / `engine.confirm` for destructive or input flows. `PaletteController` and
  `HelpModel` automatically include newly registered actions.
- **A40 (inspect/plugins layer)**: register inspect/plugin views with
  `plugin="..."` namespacing and clean up with `unregister_plugin`; plugin
  failures are contained to their view/action. Register plugin themes via
  `ThemeManager.register`. Use `ViewSpec.factory` for lightweight line output
  or render through `Canvas`/`render_snapshot` for full custom content.
- **Main launcher**: embed with `ShellEngine` + `render_plain`/`render_rich`
  for one-shot output, or call `studio.shell.cli.main(argv)` /
  `python -m studio.shell`; for Textual use
  `from studio.shell import create_app, run_textual` (lazy, guarded). Pass
  `env`, `store`, `project_name`, `project_path`, `model_target`, `profile`,
  `version`, and `health_warning` to reflect launcher context. For a custom
  loop, call `engine.handle_key(key)` and redraw when it returns `True`.
- **Textual fallback**: `studio.shell.app.TEXTUAL_AVAILABLE` reports whether
  Textual imported; `run_textual` returns `False` when unavailable and the CLI
  then falls back to Rich (if importable) or plain text. `--plain` guarantees
  ANSI-free output; `--no-color` / `NO_COLOR` / `TERM=dumb` select monochrome
  styling while retaining glyphs/words.

## Visual and UX rationale

- **Calm lab identity**: deep blue-black surfaces, mint-teal accent, semantic
  signal colours, and a single accent rule under the top bar. The dark theme
  is the default; light, high-contrast, and monochrome themes preserve the
  same semantic roles and hierarchy.
- **Meaning is never colour-only**: status states pair glyph + word; toasts
  and modal errors use icons/text; active navigation uses a left bar plus
  weight/background; focus uses border/accent and text; disabled items use
  dimming and the `unavailable` wording in palette errors. Monochrome tier
  removes colour while retaining bold/dim/underline and glyph cues.
- **Responsive density**: layout follows `docs/spec/cli-theme.md` breakpoints
  (wide/comfortable/standard/compact/narrow/too-small). The context panel is
  the first to collapse (overlay on narrower widths), the sidebar drops to an
  icon rail and then hides, tabs reserve two rows (labels + underline), and
  below 48×16 the shell shows a centered resize message instead of broken
  chrome. Wide-character cells are width-accounted in the canvas.
- **Keyboard-first with palette reachability**: global bindings follow
  `docs/spec/cli-keybinds.md` (`Ctrl-K`, `:`, `?`/`F1`, `F2`, `Ctrl-B`,
  `Ctrl-\`, `F8`, `Ctrl-R`, `Ctrl-L`, `Ctrl-Q`, `[`/`]`, `Alt-1..7`,
  `g` chords, recent-list `p`/`x`/`n`). The palette groups Recent first then
  follows the canonical group order; selection indexes the flattened rendered
  order; Tab completes; command mode supports aliases and `go <view>`.
- **Modals and toasts**: one modal at a time with a focus trap and queue.
  Destructive confirms focus Cancel; input modals validate before submit and
  show errors in text; onboarding is a four-step modal with skip/next and
  persists completion. Toasts stack top-right below chrome, pause while a
  modal is open, never auto-dismiss errors, and retain session history
  (`F8`).
- **Motion and accessibility**: reduced motion is resolved from flags,
  `QWAN_REDUCED_MOTION`/related env vars, CI, and `TERM=dumb`; durations
  collapse to zero while content dwell remains. ASCII glyph mode has a
  complete fallback table; colour tiers down-map to ANSI-16 or monochrome.
- **Persistence and first run**: theme, keymap, motion, layout (sidebar/
  context visibility and widths, active view/tab, split ratio), tabs, recents,
  and onboarding state survive restarts; corrupt state is ignored safely.
  First-run onboarding appears automatically only in interactive launches or
  explicit `--screen onboarding`, not in scripted one-shot output.

## Standalone CLI quick reference

```sh
python -m studio.shell --list-themes
python -m studio.shell --plain --width 100 --height 30
python -m studio.shell --rich --theme qwan-light --screen home
python -m studio.shell --screen palette --keys "Ctrl-K,t,r"
python -m studio.shell --screen recent --no-state
python -m studio.shell --screen help --ascii --no-color
python -m studio.shell --project ./workspace --model model.qms --profile dev
```

`--plain`/`--rich`, `--screen`, `--keys`, or non-TTY stdio always render a
single frame; only an interactive TTY with no one-shot flag attempts Textual.

## Verification limitations

Per the run rules, no compile, build, run, test, check, lint, or git command
was executed. Verification was limited to manual inspection of the authored
files, cross-checking imports and `__all__` entries, reviewing layout/overlay
math and key dispatch paths, and comparing tokens/bindings against the
read-only specs (`docs/spec/cli-theme.md`, `cli-keybinds.md`, `cli-layout.md`)
and existing `design`/`shell` APIs. Runtime behaviour in a real terminal, with
and without Rich/Textual installed, and actual Textual CSS/event-loop
integration remain unverified until a permitted execution pass.
