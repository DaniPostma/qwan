# A06 Report — Design Input / Keybind System (Run 2)

## Scope delivered

Owned paths only:

- `cli/src/design/input/keys.py`
- `cli/src/design/input/chords.py`
- `cli/src/design/input/keymap.py`
- `cli/src/design/input/defaults.py`
- `cli/src/design/input/config.py`
- `cli/src/design/input/hints.py`
- `cli/src/design/input/mouse.py`
- `cli/src/design/input/focus.py`
- `cli/src/design/input/adapter.py`
- `cli/src/design/input/__init__.py`
- `docs/swarm/A06-report.md` (this report)

No compile/build/run/test/check/lint commands were executed (swarm rule).
Verification was by inspection and static reading. Textual and Rich are imported
lazily so the package imports cleanly in non-TUI/CI contexts; there are no
external AI/network dependencies.

> Historical note: this path previously held the Run 1 A06 graph-store report;
> Run 2 reassigns A06 to the CLI design input subsystem per `claims.md`.

---

## Module contracts

### `keys.py` — key event model

- `Modifiers(IntFlag)`: `CTRL`, `ALT`, `SHIFT`, `META` with aliases
  `CONTROL`, `OPTION`, `CMD`, `COMMAND`, `SUPER`, `WIN`.
- `KeyEvent(key, modifiers, printable, repeat)` frozen dataclass:
  - canonical key names (letters lower-case; upper-case letters auto-add
    `SHIFT`; `return -> enter`, `escape -> esc`, `spacebar -> space`,
    `page_up -> pageup`, `f1..f24`, etc.);
  - `printable` derived when omitted (`g` → `"g"`, `Shift-G` → `"G"`,
    `space` → `" "`, Ctrl/Meta chords → `""`);
  - `repeat >= 0` integer (0 = initial press, >0 = auto-repeat count);
  - constructors `from_char`, `named`, `from_mapping`; helpers `to_dict`,
    `matches` (with optional punctuation-SHIFT folding), `with_modifiers`,
    `add_modifiers`, `without_modifiers`; properties `ctrl/alt/shift/meta`,
    `is_printable`, `is_repeat`, `character`, `text`, `signature`.
- `normalize_key_name`, `modifier_for_name`, `parse_modifier_string`,
  `is_printable_key`, `KeyNameError`.

### `chords.py` — chord parsing and serialization

- `Chord(steps)` immutable chord; one or more `KeyEvent` steps; equality/hash
  by key/modifier signature; `is_sequence`, `first`, `last`, `steps`,
  `matches_event`, `matches`, `starts_with`, `serialize`, `Chord.parse`.
- `parse_chord` / `try_parse_chord` / `parse_chord_list`:
  - accepts `Ctrl-K`, `Ctrl+K`, `Cmd+K` (Meta/Cmd), `Alt+1`, `Shift-Tab`,
    `?`, `Space`, `PageUp`, `F3`, `Ctrl-Shift-P`, quoted tokens;
  - whitespace separates sequence steps: `g g`, `Ctrl+X Ctrl+S`;
  - bare upper-case letter adds SHIFT (`G` == Shift+G); upper-case after
    Ctrl/Alt/Cmd is spelling only (`Ctrl-G` == Ctrl+g);
  - leading modifier words are consumed greedily with `+` or `-` separators,
    and literal `-`/`+` keys are supported (`Ctrl+-`, `Ctrl-+`).
- `serialize_chord` canonical output matches prompt examples:
  `Ctrl-K`, `Cmd-K`, `Alt-1`, `g g`, `Ctrl-X Ctrl-S`, `G`, `Shift-Tab`,
  `Ctrl-Shift-P`; modifier order Ctrl, Alt, Shift, Cmd.
- Helpers: `chord_from_event`, `chord_from_events`, `event_from_chord`,
  `is_prefix_chord`, `ChordParseError`.

### `keymap.py` — registry, scopes/modes, resolution, conflicts

- `Mode(str, Enum)`: `DEFAULT`, `VIM_NORMAL` (`vim.normal`), `VIM_INSERT`,
  `VIM_VISUAL`, `VIM_COMMAND`; `Mode.coerce` accepts aliases
  (`vim`, `normal`, `insert`, `visual`, `command`, underscores/hyphens).
- `Scope`: well-known string constants (`global`, `default`, `vim.normal`,
  `vim.insert`, `vim.visual`, `vim.command`, `dialog`, `palette`, `search`,
  `input`, `help`, `list`, `tree`, `graph`, `table`, `train`, `chat`,
  `inspect`, `settings`); custom scopes are plain strings.
- `KeyContext(scopes, mode)` with `active_scopes()` order: caller scope stack
  (most specific first) → mode scope → `global`.
- `Binding(action, chord, scope, description, mode, hidden, priority,
  allow_repeat, group)`:
  - accepts `Chord`, `KeyEvent`, or chord string; `to_dict`/`from_dict`;
  - `key` property returns serialized chord.
- `KeymapRegistry`:
  - `register` (duplicate detection/replace), `bind`, `unbind`,
    `remove_action`, `clear`, `copy`;
  - `scopes`, `bindings`, `bindings_for_action`, `active_bindings`;
  - `resolve_chord`, `resolve_sequence` → `Resolution(status, binding,
    pending, candidates, consumed)` with statuses `MATCH`, `PREFIX`,
    `NO_MATCH`; precedence: priority, scope specificity, mode specificity,
    registration order;
  - `possible_continuations(prefix, ctx)` for sequence-aware hints;
  - `find_conflicts(include_shadowed=True)` → `Conflict` list:
    - `DUPLICATE` error: same chord in same scope+mode;
    - `PREFIX` warning: single key is prefix of a multi-key chord in same
      scope+mode;
    - `SHADOWED` warning: explicit mode shadows wildcard, or non-global scope
      shadows global (when precedence allows);
  - `validate(raise_on_error=True)` raises `KeymapConflictError` on errors;
    `format_conflicts` renders diagnostics.
- `KeySequenceResolver(registry, context, timeout=1.5, clock=None)`:
  - stateful `feed(event, context=None, now=None)` handling multi-key
    prefixes, fallback exact binding during `PREFIX`, repeat rejection for
    `allow_repeat=False`, timeout expiry, and fresh-start retry on failed
    sequence extension;
  - `flush(now=None, force=False)` emits fallback exact match or no-match on
    timeout; `reset`, `pending`, `pending_chord`, `candidates`, `set_context`.
- Errors: `KeymapError`, `KeymapConflictError`.

### `defaults.py` — default-mode + Vim-mode bindings

- `build_default_keymap(include_vim=True, include_contexts=True)` and
  `build_vim_keymap(...)` register all built-ins. Default mode is arrow/F-key
  driven; Vim mode is modal. Both coexist in one registry and are selected by
  `KeyContext.mode`.

Global (mode-independent): `Ctrl-Q` quit, `Ctrl-C` cancel, `F1` help,
`Ctrl-P` palette, `Ctrl-Shift-P` command line, `Tab`/`Shift-Tab` focus
next/prev, `Escape` back, `Ctrl-Shift-C` copy/yank, `Delete` delete,
`Ctrl-V` paste, `Ctrl-Shift-W` change, `Ctrl-Z`/`Ctrl-Y` undo/redo.

Default scope: arrows, `Home`/`End`, `PageUp`/`PageDown`, `Alt-Left/Right`
back/forward, `Enter` open, `Space` toggle, `Ctrl-F` and `/` search, `F3` /
`Shift-F3` next/prev match, `:` command line, `?` help, `Ctrl-R` refresh,
`Ctrl-A` select all, `Ctrl-B` sidebar, `Ctrl-J` inspector, `Ctrl-N` /
`Ctrl-Shift-N` next/prev panel.

Vim scopes:

- `vim.normal`: `j/k/h/l`, `g g` top, `G` bottom, `Ctrl-D/U` page down/up,
  `Ctrl-F/B` page down/up, `w/b` next/prev, `Space` toggle, `/`, `n/N`,
  `:`, `?`, `i` insert, `a` append, `v` visual, `V` visual-line, `y` yank,
  `d` delete, `x` delete char, `p` paste after, `u`/`Ctrl-R` undo/redo.
- `vim.insert`: `Escape` normal mode, `Enter` submit, `Alt-Enter` newline,
  `Tab` complete, `Backspace`/`Delete`/`Ctrl-H`/`Ctrl-W`/`Ctrl-U`/`Ctrl-K`,
  `Ctrl-V` paste.
- `vim.visual`: `Escape`/`v` normal, `V` visual-line, `j/k/h/l`, `g g`/`G`,
  `y/d/x/c/p`, `u`/`Ctrl-R`, `/`, `:`.
- `vim.command`: `Escape` normal, `Enter` execute, `Backspace`/`Ctrl-H`,
  `Tab` complete, `Up/Down` history, `Ctrl-U` clear line.

Context scopes: `dialog`, `search`, `palette`, `help`, `list`, `tree` (default
+ Vim normal), `train` (default + Vim normal), `graph` zoom (`+`/`=`, `-`,
`0`), `chat` history, `input` (default + Vim insert text-editing bindings).

Non-Vim fallbacks: `NON_VIM_FALLBACKS` maps every Vim-only action to its
default-mode/context chord(s), e.g. `nav.down -> Down`,
`nav.top -> Home`, `nav.bottom -> End`, `search.open -> Ctrl-F, /`,
`edit.yank -> Ctrl-Shift-C`, `edit.delete -> Delete`, `edit.paste -> Ctrl-V`,
`edit.undo -> Ctrl-Z`, `train.pause_resume -> Space`,
`view.zoom_in -> +`. `fallback_chords_for(action)` exposes the mapping;
`active_hint_bindings(registry, context)` returns precedence-ordered active
bindings for hint bars.

### `config.py` — keymap config loading

- Formats: JSON (stdlib), TOML (`tomllib` on Python 3.11+, optional `tomli`
  fallback; clear `KeymapConfigError` on Python 3.10 without `tomli`), and
  in-memory mappings.
- Schema supports:
  - `mode = "vim" ...`;
  - `[bindings]` chord → action mapping (global, all modes);
  - `[[bindings]]` long form with `chord`/`key`/`keys`, `action`, `scope`,
    `description`, `mode`, `hidden`, `priority`, `allow_repeat`, `group`;
  - `[scopes.<name>]` scope-specific bindings;
  - `[modes."vim.normal"]` mode-specific bindings;
  - `[unbind]` / `unbind = [...]` (chord list, `Chord@scope` shorthand, or
    mapping with `scope`/`mode`);
  - `disabled_actions` / `disable_actions`.
- API: `parse_keymap_config`, `load_keymap_json`, `load_keymap_toml`,
  `load_keymap_text`, `load_keymap_file`, `load_keymap`, `apply_keymap_config`,
  `default_keymap_path` (honours `QWAN_KEYMAP`, `XDG_CONFIG_HOME`),
  `KeymapConfig` (`apply`, `merge`), `KeymapLoadResult(registry, mode,
  config)`, `UnbindSpec`, `KeymapConfigError`.
- Application order: copy base keymap (or build default) → remove disabled
  actions → unbind entries → register config bindings with replace semantics.

### `hints.py` — TUI key hints and inline help

- `KeyHint(chord, description, action, scope, group, mode, hidden)`,
  `collect_key_hints(registry, context, scopes, mode, include_hidden,
  dedupe_chords)`, `active_hint_bindings` (from defaults).
- Formatting: `format_key_label` (`plain`, `bracket`, `braces`,
  `parentheses`, `colon`), `format_key_hint` (configurable template),
  `format_key_hints`, `truncate_hints` (width aware, keeps complete items and
  appends `+N` overflow, ellipsis for no-fit), `format_hint_bar(registry,
  context, width=...)` one-line footer, `format_inline_help`.
- `InlineHelpModel(registry, context, include_hidden, page_size, max_width)`:
  - visibility (`show`/`hide`/`toggle`), filter text (`set_filter`,
    `filtered_sections`), grouping by binding group/scope, action dedupe;
  - paging (`page_count`, `next_page`, `previous_page`);
  - `render_lines`, `render_text`, `render_rich` (lazy `rich.text.Text`,
    bold headers, no hardcoded colors), `render_rich` safe for console
    fallback;
  - `handle_key(event)` for help overlay navigation returning action ids
    (`help.close`, `help.page_up`, `help.page_down`, `help.top`,
    `help.bottom`, `help.scroll_up`, `help.scroll_down`) or `None`.
- `HelpSection(title, hints)`.

### `mouse.py` — mouse events, regions, hit testing

- `MouseButton` (`left`, `right`, `middle`, `none`; accepts 1/2/3),
  `MouseAction` (`press`, `release`, `click`, `double_click`, `right_click`,
  `drag`, `move`, `scroll_up`, `scroll_down`).
- `MouseEvent(action, x, y, button, modifiers, delta_x, delta_y, click_count,
  region_id)` in non-negative screen cell coordinates:
  - factories `press`, `release`, `click`, `double_click`, `right_click`,
    `drag`, `move`, `scroll`, `scroll_up`, `scroll_down`;
  - properties `position`, `is_click`, `is_double_click`, `is_right_click`,
    `is_drag`, `is_scroll`, `is_press`, `is_release`, `is_move`,
    `scroll_amount`;
  - helpers `relative_to(rect)`, `inside(rect)`, `with_region`,
    `to_mapping`/`from_mapping`. Scroll sign: positive `delta_y` = down.
- `Rect(x, y, width, height)` half-open cells: `left/right/top/bottom`,
  `center`, `area`, `contains`, `contains_point`, `contains_rect`,
  `intersects`, `intersection`, `inset`, `expand`, `translate`, `clamp`,
  `to_local`, `from_edges`, `to_tuple`, tuple `in` support.
- `Region(id, rect, z, enabled, accepts_mouse, metadata)` and `RegionMap`:
  - add/remove/clear/get, `update_region` (Rect or tuple), `move_region`,
    `set_enabled`, top-down ordering by `(z, insertion order)`;
  - `hit_test(x, y, accept=...)`, `hit_test_point`, `hit_test_event` (honours
    explicit `region_id` and drag capture), `hit_path` (all regions under a
    point), `capture`/`release_capture`/`captured_id`, `annotate(event)`.
- `GestureConfig(double_click_seconds=0.4, click_distance=1,
  drag_threshold=1)` and `MouseGestureRecognizer(config, region_map, clock)`:
  - `feed(raw_event)` plus convenience `press`/`move`/`release`/`click`/
    `scroll`; synthesizes `CLICK`, `DOUBLE_CLICK`, `RIGHT_CLICK`, `DRAG`
    (with per-step deltas), `SCROLL_UP/DOWN`, suppress click after drag;
  - optional region map annotates events and holds capture across drags;
  - `reset()`.

### `focus.py` — focus model/stack and traversal

- `Direction` (`up/down/left/right` with aliases).
- `FocusNode(id, focusable, disabled, label, group, rect, metadata)` with
  `can_focus`; `ForceChange(previous, current, reason, layer_id)`.
- `FocusLayer(id, items, current, modal, trap, return_focus)`.
- `FocusManager(nodes, wrap=True, autofocus=True, on_change=None,
  rect_provider=None)`:
  - node add/update/remove/enable/disable/set_rect, `nodes()`, `get`,
    `focusables`; auto-focus first focusable.
  - focus state: `current_id`, `current`, `focus(node_id)`, `blur()`;
  - traversal: `focus_next`, `focus_previous`/`focus_prev`, `focus_first`,
    `focus_last`, `handle_tab(shift=...)`, wrap/clamp behavior,
    `focus_next_group`, `focus_direction` (geometric center scoring with
    linear fallback when rects unavailable or current unfocused),
    `handle_action` for `focus.next/prev/first/last`, `nav.next/prev`, and
    directional `nav.*`/`focus.*`;
  - modal layers: `push_layer(layer_id, nodes, modal=True, trap=True,
    focus=None)` saves return focus, `pop_layer` restores previous focus or
    first focusable, `layers`, `layer(id)`, `active_layer`; root layer cannot
    be popped; removing a focused node chooses the next/previous focusable and
    emits a change;
  - listeners: `add_listener`/`on_change` return unsubscribe; all changes emit
    `FocusChange` with reason (`focus`, `next`, `previous`, `first`, `last`,
    `direction`, `group_next`, `layer_push`, `layer_pop`, `remove`,
    `disabled`, `blur`).

### `adapter.py` — Textual adapter

- Key translation:
  - `textual_key_to_design`, `key_event_from_textual(event_or_key,
    character, repeat)` accept Textual Key events or strings (`ctrl+k`,
    `ctrl+shift+p`, `shift+tab`, `question_mark`, `G`, `space`, ...), map
    symbol aliases, strip control-character printable payloads from
    Ctrl+letters, and capture repeat counts.
  - `design_key_to_textual`, `key_event_to_textual`,
    `chord_to_textual_keys`.
  - `binding_to_textual_kwargs(binding)` → dict (`key`, `action`,
    `description`, `show`), raising `ValueError` for multi-step sequences
    (Textual `Binding` supports single key steps only).
  - `binding_to_textual_binding(binding)` lazily imports
    `textual.binding.Binding` and constructs it.
- `TextualKeybindingAdapter(registry, context, timeout=1.5,
  include_sequences=False, clock=None)`:
  - context/mode updates: `set_context`, `set_mode`, `add_scope`,
    `remove_scope`;
  - binding export: `binding_kwargs`, `textual_bindings` (lazy Textual import),
    `binding_map`, `sequence_bindings`, `active_bindings`;
  - event handling: `to_key_event`, `from_key_event`, `resolve` (stateful
    sequence resolution), `flush`, `pending`, `reset_sequence`, `dispatch`
    (resolves and invokes target action via `dispatch_design_action`);
  - `hint_bar(width=...)` delegates to `format_hint_bar`.
- `dispatch_design_action(target, action)` resolution order:
  `run_design_action(action)`, method named by replacing `.`/`-` with `_`,
  then `action_<name>`.
- Mouse: `mouse_action_from_textual(event)` classifies Textual mouse events
  (`MouseDown`, `MouseUp`, `MouseClick`, `MouseMove`, `MouseDrag`,
  `MouseScrollUp/Down`, `MouseDoubleClick`/chain >= 2) and
  `mouse_event_from_textual(event, x=None, y=None, action=None)` translates
  coordinates (explicit > `screen_x`/`screen_y` > `x`/`y`), buttons
  (1/2/3 → left/middle/right), modifiers, deltas and click count.

### `__init__.py`

Re-exports the complete public API (`__all__` lists keys, chords, keymap,
defaults, config, hints, mouse, focus, adapter symbols).

---

## Integration notes / caveats

- **No tests/builds run** per swarm rules; consumers should import from
  `design.input` once `cli/src` is on `sys.path`.
- **Textual version drift:** adapter imports `textual.binding.Binding` lazily
  and passes the minimal stable kwargs (`key`, `action`, `description`,
  `show`); all other integration can use plain kwargs dicts from
  `binding_kwargs` without importing Textual.
- **Sequences in Textual:** Textual `Binding` cannot express multi-key
  chords; the adapter exports single-step bindings natively and routes
  sequences through `KeySequenceResolver` (`resolve`/`dispatch`/`flush`).
- **TOML on Python 3.10:** `tomllib` is 3.11+; users on 3.10 need optional
  `tomli` or JSON configs. No third-party dependency is required for JSON.
- **Color/glyph policy:** hints/inline help use plain Unicode ellipsis and
  Rich bold/underline only (no hardcoded colors or theme tokens), leaving
  palette/theme application to the shell consuming the design tokens.
- **Default keymap precedence:** context scopes (e.g. `input`, `palette`,
  `help`) intentionally override global chords such as `Tab`/`Escape`; conflict
  detection reports these as `SHADOWED` warnings, never errors. Within a
  scope+mode, duplicate chords raise `KeymapConflictError` at build time.
- **Entry-point wiring:** none attempted; `qwan_cli` / shell agents can build
  the registry with `build_default_keymap()` or `load_keymap(path)` and pass
  `KeyContext(scopes=(...), mode=...)` to the resolver/hints/focus helpers.

## Open items

- None blocking this subsystem. Future work outside this path may add
  Textual widget-level key forwarding and a keymap editor in settings
  (A34/A44) using the exported config/conflict APIs.
