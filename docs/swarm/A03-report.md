# A03 Report — Run 2 QWAN Widget Library

Status: implemented under `cli/src/design/widgets/` (Python 3.10+, Textual +
Rich). This run delivered the full A03 widget catalog requested for Run 2:
box, panel, table, tree, list, input, select/multiselect, progress, spinner,
sparkline, bar-chart, gauge, key-value, code-block, diff, toast, modal, tabs,
and split-pane.

Verification note: per swarm task constraints **no compile, build, run, test,
check, lint, or git commands were executed**. Verification was static only:
file reads, greps against the installed Textual 8.2.8 sources, and an AST-only
pass (parse only, no imports/execution of project code) to cross-check
`__all__` exports. Runtime behavior has not been smoke-tested.

## Files (all under `cli/src/design/widgets/`)

| File | Public API / role |
|---|---|
| `__init__.py` | Re-exports the complete public API and theme/token helpers; exports `List` as an alias of `ListRenderable`. |
| `theme.py` | Token/glyph bridge: `token`, `color`, `style`, `has_token_provider`, `glyph`, `glyphs`, `glyph_mode`, `spinner_names`, `spinner_spec`, `progress_chars`, `spark_levels`, `bar_levels`, `box_chars`, `normalize_box_style`, `text_width`, `truncate`, `pad`, `fit`, `blend`, `tint`, `hex_to_rgb`, `severity_color`, `severity_icon`, `reset_caches`. Constants `FALLBACK_TOKENS`, `BOX_STYLES`, `SPINNER_NAMES`. Lazy token/glyph caches; resolves `design.tokens` semantic maps (`semantic_map`/`theme_semantic` via `as_dict()`) and `design.glyphs`/`design.glyphs.spinners`/`design.glyphs.unicode_width`; documented fallbacks when peers are absent. |
| `base.py` | `RichWidget`, `AnimatedWidget`, `state_lines`, `state_text`, `dim_if_disabled`, `surface_style`, `DEFAULT_LOADING_TEXT`, `DEFAULT_EMPTY_TEXT`. Shared reactive `loading`/`empty`, disabled/focus refresh, managed animation timer. |
| `box.py` | `Box` (Rich renderable) and `BoxWidget`; `coerce_content`, `PaddingLike`. Border styles, title/subtitle/footer, plain-vs-markup content, loading/empty/disabled/focus states. |
| `panel.py` | `Panel`, `PanelWidget`; titled section card with description, icon/badge/status/severity variants, collapsible header, `Toggled` message, keyboard/mouse collapse toggle, loading/empty/disabled states. |
| `table.py` | `Column`, `TableModel`, `TableLayout`, `Table`, `TableWidget`, `normalize_columns`, `compute_table_layout`, `column_at_x`, `render_table_lines`. Sortable (asc/desc/clear), filterable, selectable (single/multi/checkbox), cursor navigation, click hit-testing, loading/empty/disabled states. Nested messages: `RowSelected`, `RowActivated`, `SelectionChanged`, `SortChanged`, `FilterChanged`. |
| `tree.py` | `TreeItem`, `TreeRow`, `TreeModel`, `Tree`, `TreeWidget`, `coerce_tree_item`, `normalize_roots`, `render_tree_lines`. Expand/collapse, filtering, path-based selection, click/keyboard navigation; nested messages `NodeSelected`, `NodeActivated`, `NodeToggled`, `FilterChanged`. |
| `list.py` | `ListItem`, `ListModel`, `ListRenderable`, `ListWidget`, `coerce_list_item`, `normalize_list_items`, `render_list_lines`. Selection (single/multi), filtering, cursor, click/keyboard, states; messages `ItemSelected`, `ItemActivated`, `SelectionChanged`, `FilterChanged`. |
| `input.py` | Validation helpers (`FieldValidation`, `FieldValidator`, `required`, `min_length`, `max_length`, `length_between`, `pattern`, `email`, `integer`, `number`, `one_of`, `custom`, `validate_value`), `InputView`, `InputWidget`. Wraps Textual `Input`; forwards `Changed`/`Submitted`/`Blurred` as nested messages, adds `ValidationChanged`, validation message area, password mask, compact mode, loading/empty/disabled states. |
| `select.py` | `SelectOption`, `normalize_options`, `SelectView`, `MultiSelectView`, `SelectWidget`, `MultiSelectWidget`. Select wraps Textual `Select` (disabled options filtered; `NULL` normalized to `None`; `Changed` message). Multi-select wraps `SelectionList` plus optional filter `Input`; visible selection merging preserves off-screen picks; messages `SelectedChanged`, `FilterChanged`. |
| `progress.py` | Easing functions (`ease_linear`, `ease_in_quad`, `ease_out_quad`, `ease_in_out_quad`, `ease_out_cubic`, `ease_out_quint`, `ease_in_out_cubic`, `smoothstep`), `EASINGS`, `resolve_easing`, `Progress`, `ProgressWidget`, `EasingFunction`. Determinate eased transitions + indeterminate sliding segment, cancellation/timer sync, loading/empty/disabled/focus. |
| `spinner.py` | `Spinner`, `SpinnerWidget`, `default_frames`, `spinner_interval`, `normalize_frames`, `spinner_names_available`, `DEFAULT_SPINNER_PRESET`. Preset/custom frames, start/stop/set_preset/set_frames, interval timer restart, empty/disabled handling. |
| `charts.py` | `Sparkline`/`SparklineWidget`, `BarChart`/`BarChartWidget`, `Gauge`/`GaugeWidget`. Sparkline vertical/horizontal data with min/max gradient, values/last label; bar charts with labels/values, vertical/horizontal layouts, gap control; gauge with zones, needle, min/max, eased value transitions. Loading/empty/disabled/focus covered. |
| `keyvalue.py` | `KeyValueItem`, `coerce_key_value_item`, `normalize_kv_items`, `KeyValue`, `KeyValueWidget`. Horizontal/vertical layouts, key alignment/width, separator/formatting, statuses/descriptions, dynamic set/get/remove/clear, loading/empty/disabled. |
| `code.py` | `Token`, `style_for_kind`, `normalize_language`, `tokenize_lines`, `CodeBlock`, `CodeBlockWidget`. Self-contained regex lexer (python/json/javascript/shell/generic; context reclassification of def/class names), line numbers, highlighted lines, max-height/scroll window, loading/empty/disabled. Widget supports up/down/page/home/end scrolling, mouse wheel, `n` line numbers, `c` copy to clipboard with `Copied` message, `ScrollChanged`. |
| `diff.py` | `DiffLine`, `DiffHunk`, `intraline_ranges`, `annotate_intraline`, `parse_unified_diff`, `make_unified_diff`, `build_diff`, `Diff`, `DiffWidget`. Unified and side-by-side modes, hunk headers/file labels, line-number pairs, intra-line change ranges; widget `t` mode toggle, scroll keys/wheel, `ModeChanged`/`ScrollChanged`, loading/empty/disabled. |
| `toast.py` | `ToastItem`, `ToastAction`, `ToastDismissed` (Textual `Message` subclasses usable as dataclasses), `Toast`, `ToastStack`, `ToastWidget`, `ToastHost`. Single toast card with severity icon/title/message/action/countdown/close; focusable widget with timer pause/resume, action/enter, escape/close-click dismiss; host enforces `max_visible` by dismissing oldest, supports `notify`/`show`/`dismiss`/`clear`. |
| `modal.py` | `ModalButton`, `normalize_buttons`, `Modal`, `ModalWidget`, `ModalScreen`. Renderable dialog with title/subtitle/body/right-aligned button row and focused-button highlight; focusable widget with left/right/tab/up/down focus movement, enter/space activate, escape dismiss, click hit-testing, disabled button skipping, loading/empty/disabled. `ModalScreen` subclasses Textual `ModalScreen[Optional[str]]`, mounts the `ModalWidget`, and dismisses with the selected button value or `None`; nested `ActionSelected`/`Dismissed` messages. |
| `tabs.py` | `TabItem`, `normalize_tabs`, `TabsView`, `TabsWidget`. Tab bar with icon/badge, active highlight, disabled/hidden tabs; optional content panel; keyboard left/right/home/end/enter/space; mouse tab-bar spans; `TabChanged`/`TabActivated`; add/remove/set/activate APIs; loading/empty/disabled states. |
| `splitpane.py` | `normalize_orientation`, `SplitPane`, `SplitPaneWidget`. Rich renderable using `rich.table.Table.grid` ratio columns with box-drawing divider (horizontal/vertical, optional divider); widget composes two panes + draggable `_SplitHandle` + state overlay, keyboard resize arrows, mouse drag with capture, clamping/min/max, ratio/orientation APIs, `RatioChanged`/`OrientationChanged`, loading/empty/disabled states. |

## Shared behavior

- Every live widget accepts `loading`, `empty`, `disabled` (plus state
  labels/text where relevant) and inherits `set_loading`, `set_empty`,
  `clear_states`, `is_busy`, `render_state` from `RichWidget`.
- Stateful/animating widgets inherit `AnimatedWidget` and run a single
  managed interval timer that only starts when mounted and needed, and stops on
  unmount or when the state disables animation.
- Pure Rich renderables are independent of Textual and usable for docs,
  snapshots and plain consoles; widget wrappers expose Textual APIs, bindings
  and messages.

## Theming and fallbacks

- `theme.token(name, default=None)` resolves colours/styles through
  `design.tokens` when importable. It checks callable resolvers, semantic
  tables (`semantic_map`/`theme_semantic` via `as_dict()`), mapping registries
  and direct attributes, follows semantic aliases (e.g. `primary`→`accent`,
  `muted`→`text_muted`, `selection`, `focus`), caches successful resolutions,
  and falls back to the built-in Catppuccin-like palette in `FALLBACK_TOKENS`
  (including `accent`, `text_muted`, etc.) when peers are unavailable or a
  name is unknown. `reset_caches()` clears token/glyph caches.
- `theme.glyph`/`glyphs` prefer `design.glyphs` (`GlyphSet`,
  `design.glyphs.spinners`, `unicode_width`) and degrade to built-in Unicode or
  ASCII glyph tables; ASCII mode can be forced via peer/environment detection.
  Spinner frames/intervals, progress characters, sparkline/bar levels and box
  borders all route through this bridge.
- Widget CSS uses Textual variables (`$text`, `$text-muted`, `$primary`,
  `$background`, `$surface`, `$error`, `$success`, `$border`, etc.) with
  literal defaults where the variable is optional, so themes can be applied by
  the host app without changing widget code.

## Integration notes

- Import directly from `design.widgets` (all names listed above plus the
  `List` alias). `ListRenderable` remains available under its explicit name.
- Widgets wrap standard Textual widgets (`Input`, `Select`, `SelectionList`,
  `Static`, `ModalScreen`) rather than reimplementing their editing/focus
  primitives, while pure renderables remain available for standalone use.
- Child Textual events in `InputWidget`, `SelectWidget`, `MultiSelectWidget`
  are stopped at the wrapper and re-emitted as nested `Message` classes with a
  `control` property back to the wrapper, so host apps can use
  `@on(Widget.Changed)` selectors.
- Modal screens return `Optional[str]` via `ModalScreen.dismiss(value)`.
  Toast actions bubble as `ToastAction`; toast dismissal posts
  `ToastDismissed` and the host unmounts the toast.

## Assumptions / open items

- API behavior was designed against Textual 8.2.8 (installed reference) and
  Python 3.10+ syntax; other Textual versions may differ slightly in internal
  widget CSS or child event names.
- Click/hit-test coordinates, especially for modal button rows and split-pane
  dragging, are approximate geometry calculations from widget size/region and
  could need visual fine-tuning once the host shell mounts the widgets.
- Peer `design.tokens`/`design.glyphs` packages were present during inspection
  and their public names were matched; if those peers change signatures, the
  guarded fallbacks keep widgets rendering, though semantic colours may revert
  to fallback values.
- Shell/app integration (global bindings, theme switching, queueing/overlays)
  is intentionally left to the consuming application; these widgets expose
  APIs/messages rather than imposing app-level policies.
