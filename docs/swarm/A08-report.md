# A08 Report — Run 4 Studio Widget Library

## Scope and constraints

Implemented the complete Run 4 A08 studio widget library under
`cli/src/studio/design/widgets/` with all 24 requested widget families, the
shared theme/state/binding/Textual-adapter foundation, live-data hooks,
accessibility metadata, responsive layouts, optional Rich/Textual integration
and plain fallbacks.

Only owned paths were modified:

- `cli/src/studio/design/widgets/`
- `docs/swarm/A08-report.md`

No compile, build, run, test, lint or third-party AI tooling was used;
verification was by source writing, review and static text inspection. There
are no TODO stubs or unimplemented widget paths. `cli/src/studio/design/tokens/`
and `docs/swarm/claims.md` were not modified (the latter is outside the owned
paths for this task); this report records the completed claim.

Reference inputs were `docs/spec/cli-theme.md`, the Run 2 widgets under
`cli/src/design/widgets/` and the Run 4 tokens under
`cli/src/studio/design/tokens/`. `docs/spec/studio-design.md` was not present,
so the widget library follows the Run 4 token files, the CLI theme spec, the
widget brief and defensive token fallbacks.

## Files

| File | Contents |
|---|---|
| `theme.py` | `ThemeResolver`, token/theme normalisation, palette and token lookup with safe fallbacks, colour tiers (`truecolor`, `ansi256`, `ansi16`, `monochrome`), colour conversion helpers, Unicode/ASCII glyph sets, frame styles, motion and environment detection, display-width/truncate/pad/wrap helpers. |
| `base.py` | `Line`, `Widget`, semantic-state model, accessibility (`describe`, `aria`), keyboard/mouse dispatch, live bindings, Rich/plain rendering and Textual conversion hooks. |
| `binding.py` | `DataBinding`, `BindingHub`, `BindingRecord`, `Subscriber`, `subscribe` for observer callables, subscriptions and live-data replacement. |
| `adapters.py` | `TextualWidgetAdapter`, `adapt`, `make_textual_adapter`, `CORE_CSS_TOKENS`, `css_variables`, `theme_stylesheet`; real Textual adapter when Textual is installed and standalone fallback adapter otherwise. |
| `box.py` | `Box`, `BoxWidget`: state-aware framed container with title/footer, padding, tone, collapsible mode and compact narrow fallback. |
| `panel.py` | `Panel`, `PanelWidget`: `Box`-derived titled section with eyebrow, caption, footer and selectable actions. |
| `card.py` | `Card`, `CardWidget`: summary tile with title, body, meta, badge, selected state and primary action. |
| `table.py` | `Column`, `Table`, `TableWidget`, `normalize_columns`: selectable/sortable data table with column priorities, responsive visibility, scrolling and live rows. |
| `tree.py` | `TreeNode`, `Tree`, `TreeWidget`, `coerce_tree_node`, `flatten_tree`: expandable hierarchy with guides, badges, scrolling and live data. |
| `list.py` | `ListItem`, `ListWidget`, `List`, `coerce_list_item`: single/multi-select list with filtering, scrolling, keyboard and mouse selection. |
| `input.py` | `Input`, `InputWidget`, `FieldValidation`, `ValidatorResult`, `required`, `min_length`, `max_length`, `pattern`, `one_of`: editable text field with cursor, validation, errors and states. |
| `select.py` | `SelectOption`, `Select`, `SelectWidget`, `normalize_options`, shared `_DropdownBase`: dropdown with typeahead, groups, scrolling and validation. |
| `multiselect.py` | `MultiSelect`, `MultiSelectWidget`, `MultiSelectOption`: checkbox dropdown with multiple values, min/max constraints and live updates. |
| `progress.py` | `Progress`, `ProgressWidget`: determinate and indeterminate progress with keyboard/mouse adjustment, `tick` and reduced-motion handling. |
| `spinner.py` | `Spinner`, `SpinnerWidget`: stepped activity indicator with `tick`, pause/toggle, static reduced-motion glyph and custom frames. |
| `sparkline.py` | `Sparkline`, `SparklineWidget`, `normalize_spark_values`: numeric trend sparkline with moving window, glyph scaling and cursor inspection. |
| `bar_chart.py` | `BarItem`, `BarChart`, `BarChartWidget`, `normalize_bars`: horizontal bars with text values, responsive label dropping, selection and scrolling. |
| `gauge.py` | `GaugeThreshold`, `Gauge`, `GaugeWidget`, `normalize_thresholds`: bounded meter with threshold tokens, pointer/drag/keyboard editing and text readout. |
| `key_value.py` | `KeyValueItem`, `KeyValueEntry`, `KeyValue`, `KeyValueWidget`, `normalize_entries`: definition list with aligned pairs, wrapping, narrow stacking, selection and activation hooks. |
| `code_block.py` | `CodeBlock`, `CodeBlockWidget`, `Token`, `resolve_language`, `tokenize_code_line`, `highlight_code_line`: dependency-free syntax highlighting, line selection, highlighting and scrolling. |
| `diff.py` | `DiffLine`, `Diff`, `DiffWidget`, `parse_unified_diff`, `build_unified_diff`, `make_diff`: unified diff parse/build and semantic add/delete/context viewer. |
| `toast.py` | `Toast`, `ToastWidget`, `ToastStack`, `ToastStackWidget`, `ToastHost`: transient notifications, tones, actions, manual/timeout dismissal, hover pause, pausing and reduced-motion freeze. |
| `modal.py` | `ModalButton`, `Modal`, `ModalWidget`, `ModalScreen`, `normalize_modal_buttons`: framed dialog with focus-trapped button cycle, Escape/close control, actions and open/close lifecycle. |
| `tabs.py` | `TabItem`, `Tabs`, `TabsWidget`, `normalize_tabs`: selectable tab strip with overflow window/arrows, closable/disabled tabs and content panel. |
| `split_pane.py` | `Pane`, `SplitPane`, `SplitPaneWidget`, `normalize_panes`: horizontal/vertical two-pane split with draggable divider, keyboard resize, collapse/expand and responsive stacking. |
| `_state_support.py` | `StateAction`, `normalize_actions`, `build_actions`, `render_action_rows`, `action_style`, `first_enabled`, `invoke_callback`, `wrap_state_text` and focus-highlight helper shared by state presentation widgets. |
| `empty_state.py` | `EmptyState`, `EmptyStateWidget`: responsive empty presentation with icon, title, message and selectable actions; defaults to `empty`. |
| `loading_state.py` | `LoadingState`, `LoadingStateWidget`: busy presentation with spinner, indeterminate/determinate progress, percent readout, tick animation and actions; defaults to `loading`. |
| `error_state.py` | `ErrorState`, `ErrorStateWidget`: error presentation with icon, title, message, code/details, retry and actions; defaults to `error`. |
| `__init__.py` | Public package exports for every module's `__all__` widgets, records, adapters, theme helpers and state helpers. |

## Core architecture

### Rendering model

Widgets render to `Line` objects containing styled text spans. The same render
tree produces:

- plain text via `render_plain(width, height=...)`, with no Rich dependency;
- Rich content via `render_rich(width)` using `Text`/`Group` when Rich is
  available, and plain text otherwise;
- Textual content through `TextualWidgetAdapter` when Textual is installed or
  its standalone fallback adapter otherwise.

No widget performs I/O or hard-codes palette colours/glyphs. Text markers,
brackets, percentages, labels and roles carry meaning without relying on
colour alone.

### Theme and token resolution

`ThemeResolver` is constructed through `resolve_theme(...)` and supports
`truecolor`, `ansi256`, `ansi16` and `monochrome` tiers. Colours are resolved
from semantic tokens with defensive lookup through the Run 4
`studio.design.tokens` package, then `design.tokens`, then the resolver's
internal dark/light/high-contrast fallbacks. Theme names are normalised, and
resolver instances can be derived for another theme/tier/density/motion mode.

The resolver supplies semantic colour styles, frame characters
(rounded/square/heavy/double/ASCII), spinner frames, sparkline levels, status
glyphs and their ASCII equivalents, display width, truncation, padding and
wrapping. `env_reduced_motion()` checks motion environment/CI/screen-reader
signals; `env_ascii_glyphs()` checks explicit ASCII mode and output encoding.
Colour conversion helpers (`parse_hex`, `rgb_to_hex`, `rgb_to_ansi256`,
`rgb_to_ansi16`) support tier fallback and the adapter's CSS variable/style
generation.

### State model

Every widget inherits `Widget` and exposes all eight semantic states:
`default`, `hover`, `focus`, `active`, `disabled`, `loading`, `error` and
`empty`. State precedence is:

`disabled > loading > error > empty > active > focus > hover > default`.

All states are reachable through `set_state` and targeted setters such as
`focus`, `blur`, `set_loading`, `set_error`, `clear_error`, `set_empty`,
`set_disabled` and `clear_states`. Rendering resolves state-specific tokens,
borders, backgrounds, selected markers and focus indicators. `Box`, `Panel`,
`Card`, `Table`, `Tree`, `List`, inputs/dropdowns, progress/spinner, charts,
gauges, key/value, code/diff, toast, modal, tabs and split panes all implement
state-aware rendering in addition to their widget-specific visual language.

`EmptyState`, `LoadingState` and `ErrorState` default their semantic flags to
`empty`, `loading` and `error` respectively so they open on their dedicated
presentation, while still supporting the other states. Their custom renderers
draw the dedicated icon/title/message/action layout for those semantic states.
Focus remains visibly indicated over those default semantic states through a
textual focus marker, focus-styled title and focus style on the selected action;
the semantic `state` property still follows the precedence above.

### Accessibility and interaction

`Widget` provides an accessible label fallback (`accessible_label`), a
human-readable `describe()` summary and an `aria()` dictionary. Widgets enrich
`aria()` with roles such as `dialog`, `tablist`, `progressbar`, `status`,
`alert`, `group` and `region`, plus selected index/labels, bounds, ratios,
orientation, expanded/collapsed, disabled and busy metadata where applicable.

All widgets support keyboard and mouse interaction:

- Arrow keys navigate/select; Home/End jump; PageUp/PageDown page; Enter/Space
  activate or submit; Escape cancels/closes/dismisses; Tab/Shift+Tab participate
  in focus/action cycling where the widget owns a composite control.
- Character keys provide typeahead in selects/multiselects and direct edit or
  shortcut operations in gauges, diffs, tabs and split panes.
- Mouse hover/move updates hover highlights, click selects/activates, press and
  release drive active state, and drag resizes/divides split panes or gauges.
- Disabled widgets reject activation/edit events while retaining state-aware
  rendering. Selected rows, actions, tabs, options and diff/table changes use
  text markers and semantic styling.

### Live data binding

`Widget.bind(binding, emit_immediately=True)` accepts observer callables,
iterables or binding objects and tracks `BindingRecord` subscriptions.
`BindingHub`, `DataBinding`, `subscribe` and `BindingRecord` support reusable
observable stores and unsubscribe/close cleanup. Every data-driven widget
exposes `set_data(...)` (plus widget-specific setters) and normalises mappings,
sequences, records or scalar payloads without needing a UI event loop.

Callbacks are tolerant of narrower signatures via the `_state_support`
helpers/base emitters: `on_change`, `on_select`, `on_activate`, `on_submit`,
`on_action`, `on_close`, `on_resize`, `on_collapse`, `on_dismiss`, `on_tick`
and validator callbacks are supported.

### Textual adapters

`adapt(widget)` / `make_textual_adapter(widget)` create a real Textual widget
subclass when Textual is importable, or a standalone fallback adapter with the
same API otherwise. Adapters forward focus/blur, hover/leave, keys, clicks and
render requests to the wrapped widget, keep `can_focus` in sync, expose
plain rendering, and expose `css_variables` plus `theme_stylesheet` generated
from the resolver's tokens.

## Widget catalog and responsive behavior

| Widget | Public exports | Key behavior |
|---|---|---|
| Box | `Box`, `BoxWidget` | Framed container; title/footer inset, padding, tone, collapse/expand; falls back to compact content-only rendering at very narrow widths. |
| Panel | `Panel`, `PanelWidget` | Titled section with eyebrow, caption, footer and keyboard/mouse action rows; wraps/truncates and compacts to narrow layout. |
| Card | `Card`, `CardWidget` | Compact summary tile with badge/meta/selection and primary action; compact single-column layout below its threshold. |
| Table | `Column`, `Table`, `TableWidget`, `normalize_columns` | Selectable rows, sorting, column priorities and responsive column dropping/truncation, scrolling and live rows. |
| Tree | `TreeNode`, `Tree`, `TreeWidget`, `coerce_tree_node`, `flatten_tree` | Expand/collapse hierarchy with guides, badges, disabled nodes, scrolling, keyboard/mouse navigation and live roots. |
| List | `ListItem`, `ListWidget`, `List`, `coerce_list_item` | Single/multi selection, filtering, disabled items, scroll window, keyboard/mouse selection and live items. |
| Input | `Input`, `InputWidget`, `FieldValidation`, `ValidatorResult`, validators | Editable value with cursor, validation errors, clear/set value, submit/change callbacks and state-aware rendering. |
| Select | `SelectOption`, `Select`, `SelectWidget`, `normalize_options` | Dropdown with groups, disabled options, typeahead, option scrolling, selection/submit callbacks and validation. |
| MultiSelect | `MultiSelect`, `MultiSelectWidget`, `MultiSelectOption` | Checkbox dropdown; Space toggles, Enter confirms, min/max selected validation, clear/selected value APIs and summary text. |
| Progress | `Progress`, `ProgressWidget` | Determinate/indeterminate bar, keyboard/mouse adjustment, tick animation and static reduced-motion rendering. |
| Spinner | `Spinner`, `SpinnerWidget` | Tick-driven frames, custom frames, toggle active/pause and static reduced-motion glyph. |
| Sparkline | `Sparkline`, `SparklineWidget`, `normalize_spark_values` | Scaled spark glyphs, moving sample window, cursor inspection by keyboard/mouse, text value readout and live samples. |
| BarChart | `BarItem`, `BarChart`, `BarChartWidget`, `normalize_bars` | Horizontal bars with text values, selection, scrolling, responsive label dropping and live bar data. |
| Gauge | `GaugeThreshold`, `Gauge`, `GaugeWidget`, `normalize_thresholds` | Bounded scalar meter with threshold zones, text readout, direct edit via keys/click/drag and live value/bounds. |
| KeyValue | `KeyValueItem`, `KeyValueEntry`, `KeyValue`, `KeyValueWidget`, `normalize_entries` | Aligned key/value rows on wide terminals, stacked wrapped pairs when narrow, scrolling/selection and copy hook. |
| CodeBlock | `CodeBlock`, `CodeBlockWidget`, `Token`, helpers | Dependency-free tokenizer/highlighter for common languages, line numbers/selection, highlighted lines, scrolling and live source/language. |
| Diff | `DiffLine`, `Diff`, `DiffWidget`, parsing/building helpers | Unified diff parser/builder, add/delete/context semantic styling, stats, line gutters, change navigation and scrolling. |
| Toast | `Toast`, `ToastWidget`, `ToastStack`, `ToastStackWidget`, `ToastHost` | Tone-aware transient notifications, actions, hover/pause, tick-driven timeout, dismissal callbacks, stack navigation/scrolling and live toast replacement. |
| Modal | `ModalButton`, `Modal`, `ModalWidget`, `ModalScreen`, `normalize_modal_buttons` | Framed dialog, focus-trapped/cycling buttons, Tab/Shift+Tab, Escape/close control, click activation, button disabled states and open/close lifecycle. |
| Tabs | `TabItem`, `Tabs`, `TabsWidget`, `normalize_tabs` | Selectable tabs with overflow window/arrows, badges, disabled/closable tabs, close callbacks, content panel and live tabs/active selection. |
| SplitPane | `Pane`, `SplitPane`, `SplitPaneWidget`, `normalize_panes` | Horizontal/vertical split, draggable/clickable divider, keyboard ratio resize and clamp, pane collapse/expand, responsive stacking below `stack_below` and natural vertical height. |
| EmptyState | `EmptyState`, `EmptyStateWidget` | Centered icon/title/message/actions on wide terminals; left-aligned stacked layout below `compact_below`; defaults to `empty`. |
| LoadingState | `LoadingState`, `LoadingStateWidget` | Spinner + title/message + determinate/indeterminate progress and optional cancel/actions; tick-driven; defaults to `loading` and freezes spinner under reduced motion. |
| ErrorState | `ErrorState`, `ErrorStateWidget` | Error icon/title/message/code/details and Retry/other actions; responsive centered/stacked layout; defaults to `error`; supports retry shortcut. |

The package `__init__.py` exports every public name from the module `__all__`
declarations, including record dataclasses, normalisers, validators, theme and
state helpers, adapter functions and all widget aliases.

## Reduced-motion and timer behavior

All animation is host-driven through `tick(dt_ms)`; there are no wall-clock
timers or background tasks.

- `Progress.tick`: advances only when indeterminate/loading and motion is
  allowed; static under reduced motion.
- `Spinner.tick`: advances frames only when active, enabled and motion is
  allowed; renders a static glyph under reduced motion.
- `LoadingState.tick`: advances spinner phase/frames only when not disabled,
  not error/empty and motion is allowed; uses a static spinner fallback under
  reduced motion.
- `Toast.tick`: pauses while hovered or explicitly paused, freezes under
  reduced motion (hosts can still dismiss manually), and invokes dismissal
  exactly once when the countdown expires.
- `ToastStack.tick`: ticks each contained toast, honors hover-paused toasts and
  clamps selection/scroll after removals.

## Integration notes

1. Import widgets and helpers from `studio.design.widgets` or individual
   modules such as `studio.design.widgets.table`.
2. Render with `widget.render_plain(width)` for dependency-free output or
   `widget.render_rich(width)` for Rich output; use `widget.render_lines(width)`
   when composing line-level layouts.
3. Bind live data with `widget.bind(source)` and/or call `widget.set_data(...)`;
   hosts provide `on_change`, `on_select`, `on_activate`, `on_action`,
   `on_submit`, `on_close` and validator callbacks.
4. Forward events with `handle_key(...)` and
   `handle_mouse(row, col, button, action)`; hosts drive animation with
   `tick(dt_ms)`.
5. For Textual apps, wrap a widget with `adapt(widget)` and use
   `theme_stylesheet(widget)`/`css_variables(widget)` for theme CSS values. The
   same adapter API works when Textual is absent.
6. Pass a theme name, `ThemeResolver`, tier, density, ASCII and reduced-motion
   options to widget construction, or use `set_theme(...)` /
   `set_reduced_motion(...)`. Token resolution degrades safely while sibling
   Run 4 token modules are still landing.

## Verification and limitations

- No execution environment was used for build/compile/run/test/lint checks by
  instruction; correctness was checked by code review, export cross-checking
  against every module `__all__`, and source-level inspection of event paths,
  state dispatch and rendering fallbacks.
- `docs/spec/studio-design.md` was unavailable; `cli-theme.md`, the existing
  design widgets and the Run 4 tokens were the available references.
- The Run 4 token package was still evolving during implementation, hence the
  defensive resolver with internal fallbacks rather than hard token imports.
- Widgets intentionally do not perform filesystem/network/clipboard I/O; host
  callbacks handle copy, persistence, navigation and external side effects.
- `Toast`/`Spinner`/`Progress`/`LoadingState` require host-called `tick(dt_ms)`
  for animated behavior; no implicit timers are spawned.
- `cli/src/studio/design/tokens/` and `docs/swarm/claims.md` were not edited;
  the completed A08 claim is recorded in this owned report.

## Own A08 commits

Implementation commits (20 before this report commit):

1. `1915b78` — A08: add studio widget theme, state base, bindings, and adapters
2. `17c4bfd` — A08: add box, panel, and card widgets with stateful frames
3. `a0cc5fd` — A08: add table, tree, and list widgets with navigation and live data
4. `e6b5973` — A08: add input, select, and multiselect form widgets with validation
5. `c674b95` — A08: add progress and spinner widgets with motion fallbacks
6. `91b3a76` — A08: add sparkline widget with cursor inspection and live samples
7. `c8f6ff2` — A08: add bar chart widget with responsive labels and live data
8. `00e2dd1` — A08: add threshold-aware gauge widget with pointer interaction
9. `b3f0999` — A08: add key-value widget with responsive pairs and selection
10. `4943f4b` — A08: add code block widget with dependency-free highlighting
11. `1ad9d4f` — A08: add diff widget with unified parsing and change navigation
12. `579df27` — A08: add toast and host with timers, pause, and actions
13. `737d0e8` — A08: add modal dialog with focus-trapped actions and close paths
14. `ee04fb7` — A08: add tabs widget with overflow window and closeable panels
15. `20fbde2` — A08: add resizable split pane with drag, collapse, and responsive layout
16. `50aa10a` — A08: add shared state actions and empty-state widget
17. `b56eef3` — A08: add loading-state widget with spinner, progress, and actions
18. `eee6821` — A08: add error-state widget with details, code, and retry
19. `3ff1215` — A08: export all studio widgets and helpers from package
20. `5705d5d` — A08: freeze toast timers under reduced motion

This report is committed as the final A08 commit.
