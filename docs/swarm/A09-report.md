# A09 Report — Shell Command Palette (Run 2)

Status: implemented. All files live under `cli/src/shell/palette/` plus this
report. Per swarm rules no compile/build/run/test/check/lint/git command was
run; verification was by reading the authored files. No TODO stubs, no
external AI/model/network dependencies.

> Run 1's A09 report (Compiler IR + Passes) previously occupied this path.
> Run 2 A09 owns the path per `docs/swarm/claims.md`; this report supersedes it.

## Shipped files

| File | Contents |
|------|----------|
| `__init__.py` | Public exports, `__version__`, package map. |
| `models.py` | `ParamSpec`, `Command`, `PreviewContent`, `CommandContext`, `Highlight`, `CommandMatch`, `DidYouMean`, `SearchResult`, `CommandResult`, `PaletteOutcome`, `ArgumentParseResult`, typed errors (`ArgumentError`, `ConfirmationRequired`, `ExecutionVeto`). Stdlib only. |
| `fuzzy.py` | Fuzzy search engine: Unicode/diacritic normalization with original-index maps, exact-substring fast path, O(m·n) optimal subsequence DP with word-boundary/camelCase/prefix/consecutive bonuses, multi-token AND search, `#tag`/`@category`/`tag:`/`cat:`/`is:`/`-exclude` filters, highlight spans, bounded Damerau-Levenshtein typo tolerance, did-you-mean suggestions, score-boost callback. |
| `history.py` | `CommandHistory` / `HistoryEntry`: recent ring, decayed frecency (half-life, recent window, success-ratio reliability), bounded ranking boost, JSON persistence with atomic temp-file replace, injectable clock, optional autosave. |
| `registry.py` | `CommandRegistry`: thread-safe register/replace/unregister, aliases, categories/tags enumeration, decorator registration from callables (`command_from_callable`), plugin lifecycle (`register_plugin`, `PluginHandle`, `plugin_command`, atomic rollback, local entry-point discovery group `qwan.palette_plugins`), change subscribers, history-aware `search()`, recent commands. |
| `dispatch.py` | `parse_arguments` (positional/option/flag specs, `--name=value`, `--`, choices/type coercion, close-match option hints), `HookRegistry` (`before_execute`, `after_execute`, `on_error`, `on_cancel`; priority/once, sync/async, veto, error isolation), `CommandDispatcher` async execution with confirmation gate, timeout, structured `CommandResult`, history recording, sync helper. |
| `preview.py` | `build_preview` / `build_preview_async`: default metadata preview, safe `{placeholder}` string previews, mapping/callable/async providers, `PreviewContent` normalization, Rich renderable pass-through, exception containment, plain formatter. |
| `controller.py` | `PaletteController` / `PaletteState`: UI-agnostic query/category/selection/preview state, exact `command + args` handling, wrapping/page/home/end navigation, category cycling, preview toggle, confirmation state, async `accept()` outcome. Shared by widget and renderer. |
| `theme.py` | Defensive design adapters: `PaletteTheme` from `design.tokens`/`design.themes`/`design.glyphs` with palette fallback + ASCII/Unicode glyph sets; `resolve_motion` reading explicit flags, context, env vars (`QWAN_REDUCED_MOTION`, `NO_MOTION`, `QWAN_NO_MOTION`, `QWAN_MOTION`, `QWAN_MOTION_DURATION_MS`) and `design.motion`, with fallback `MotionConfig`. |
| `bindings.py` | Canonical `PALETTE_BINDINGS` table, footer formatter, Textual `Binding` builders including app-level Ctrl-K / `:` opener bindings. |
| `render.py` | Non-interactive fallback: Rich-styled row/preview builders with highlight clipping, `PaletteRenderer.snapshot()` / `build_rich_text()` / `render()`, `render_palette()` convenience; clean plain-text output when Rich is absent. |
| `widget.py` | `CommandPaletteModal(ModalScreen)` with compose layout, CSS from theme, debounced input, windowed result list, preview pane, category bar, confirmation line, status/spinner, footer; key actions; async preview and async command dispatch; callback/outcome handling; open/close fade+slide animation honoring reduced motion; `palette_app_bindings`, `build_palette_app`, `open_command_palette`. Importable without Textual (raises only on construction). |
| `launcher.py` | `launch_palette` selects interactive Textual host app (Ctrl-K / `:` bindings) or non-interactive Rich/plain snapshot fallback (`QWAN_NO_TUI`, `CI`, non-TTY, missing Textual); optional `execute_selected` in fallback. |

## Key bindings

| Key | Action |
|-----|--------|
| `Up` / `Ctrl-P`, `Down` / `Ctrl-N` | Move selection (wrapping) |
| `PgUp` / `PgDn` | Page results |
| `Home` / `End` | First / last result |
| `Enter` | Run selected command; first Enter arms confirmation for dangerous commands, second Enter executes |
| `Esc` | Cancel confirmation, otherwise close (disabled while running) |
| `Tab` | Toggle preview pane |
| `Ctrl-Left` / `Ctrl-Right` | Cycle category filter (`All` + registry categories) |
| `Ctrl-K`, `colon` / `:` | App-level open bindings via `palette_app_bindings()` / `textual_open_bindings()` |

`textual_palette_bindings()` marks screen bindings priority so arrow/Enter/Tab
keys are captured while the `Input` is focused.

## Query syntax

- Free tokens: fuzzy subsequence across command name, title, aliases, tags,
  category, description, keybinding, usage and plugin/source. Every text token
  must match (AND); best field per token contributes score and highlights.
- `#tag`, `tag:foo` / `tags:foo`: require tag.
- `@Category`, `cat:Foo` / `category:Foo`: category filter.
- `is:dangerous`, `is:plugin`, `is:confirm`, `is:enabled`, `is:hidden`,
  `is:key` flags; `key:...` / `binding:...` / `source:...` / `plugin:...`.
- `-term`: exclude commands matching term.
- `command.name args...`: if the first token resolves to a command/alias, the
  remainder is treated as raw command arguments and the preview shows them.

## Execution / integration

```python
from shell.palette import (
    Command, ParamSpec, CommandRegistry, CommandDispatcher, CommandHistory,
    CommandContext, CommandPaletteModal, launch_palette, PaletteRenderer,
    palette_app_bindings, resolve_theme,
)

registry = CommandRegistry(history=CommandHistory("~/.config/qwan/palette.json"))
dispatcher = CommandDispatcher(registry)
dispatcher.hooks.on_before(lambda ev: ...)      # sync or async; may raise ExecutionVeto

@registry.command("model.inspect", category="Model", tags=("inspect",),
                  aliases=("inspect",), keybinding="i")
async def inspect_model(name: str, context: CommandContext):
    return f"inspecting {name}"

handle = registry.register_plugin(
    "acme",
    [Command(name="acme.deploy", title="Deploy", category="Acme",
             params=(ParamSpec("target", required=True),),
             handler=deploy, dangerous=True)],
    name="Acme Plugin", version="1.0",
)
```

- Interactive: `outcome = launch_palette(registry, dispatcher=dispatcher,
  context=CommandContext(...))` returns `PaletteOutcome` (selected command,
  argument tokens, raw query, `CommandResult`, executed flag), or `None`.
- Embedding in an existing Textual app: add
  `BINDINGS = palette_app_bindings()` (or `textual_open_bindings()`) and push
  `open_command_palette(app, registry, dispatcher=dispatcher, ...)` /
  `CommandPaletteModal(...)`; screen dismisses with `PaletteOutcome`.
- Non-interactive: `launch_palette(..., interactive=False)` or
  `PaletteRenderer(registry).render(query)` / `render_palette(registry, query)`
  prints a styled snapshot with Rich when available and plain text otherwise.
  `launch_palette(..., interactive=False, execute_selected=True)` executes the
  selected command synchronously and returns an outcome.
- Hooks receive `ExecutionEvent` (`hook`, `command`, `arguments`,
  `raw_arguments`, `context`, `timestamp`, `result`, `error`, `phase`).
  `on_after` runs for executed commands incl. failures; `on_error` covers
  resolve/argument/confirm/execution errors; `on_cancel` covers confirmation
  rejection and task cancellation. `ExecutionVeto` from a before hook aborts
  with `phase="hooks"`. Hook exceptions other than veto are isolated.
- Handler invocation: context params named `context`/`ctx`/`palette_context`
  (or annotated `CommandContext`) receive `CommandContext.with_arguments(...)`;
  other parameters bind by `ParamSpec.name`, extras go to `*args`; unsupported
  extra positionals raise `ArgumentError`. Sync handlers run on the event loop
  by default (safe for UI actions); pass `sync_in_thread=True` to dispatch sync
  handlers with `asyncio.to_thread`. Async handlers and awaitable return values
  are awaited. `timeout` is supported via `asyncio.wait_for` (for threaded sync
  handlers/async handlers).

## Theming, animation and reduced motion

- Palette consumes `design.tokens`/`design.themes`/`design.glyphs` through
  defensive reflection with prefix/suffix token matching and a complete
  fallback dark theme; no design module is required for the package to import.
- `PaletteTheme.textual_css()` generates the modal stylesheet from resolved
  colors (no hardcoded colors in widget CSS). ASCII glyph fallback triggers on
  `QWAN_ASCII=1` or a non-UTF-8 stdout encoding.
- Open/close animations are Python timer-driven opacity + 2-cell offset fades
  (no CSS transition dependency), and the running spinner is timer-driven.
  Reduced motion disables all timers/animation, sets durations to 0, and does
  not emit motion; it is detected from explicit arg, `CommandContext`,
  environment, or `design.motion`. Footer notes reduced-motion when active.

## Assumptions / open items

- `design.*` Run 2 packages and `docs/spec/cli-stack.md` were not present when
  authored; adapters introspect speculative module/attribute names and fall
  back cleanly. Exact token names can be mapped by adding to
  `_TOKEN_CANDIDATES` / `_GLYPH_KEYS` in `theme.py` once A02–A08 land.
- Per-instance custom `PaletteTheme` colors update Rich text and are applied to
  the host app CSS in `launch_palette`; the embedded `CommandPaletteModal`
  uses `resolve_theme()` for its `DEFAULT_CSS` unless the host app supplies CSS
  from `theme.textual_css()`. Passing a custom theme into an embedded modal
  affects Rich text styling; add app CSS for full color override.
- `colon` / `:` app-level open bindings are provided as separate Binding
  entries; if a Textual version rejects one key name it is skipped in the
  guard. Apps may also wire `on_key` for `:` if their key event differs.
- Category filtering is exact (case-insensitive) on category names; tags are
  lowercase exact matches.
- `preview.py` async providers are awaited by the widget via
  `build_preview_async`; the sync builder returns a loading placeholder and
  never leaks an un-awaited coroutine.
