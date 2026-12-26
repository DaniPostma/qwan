# QWAN CLI — Keybindings, Focus, Mouse, and Help

Status: **normative** for Run 2. Owner: A01. Applies to the Textual TUI
(`cli-stack.md`); non-TUI commands are non-interactive except documented line
mode in `cli-commands.md`. Visual component styles are in `cli-theme.md`.

Principle: **every action is reachable by keyboard and by the command palette;
no action is mouse-only; no essential binding exists only in vim mode.**

---

## 1. Key notation and layers

Notation used in this document and in `CommandSpec`/keymap metadata:

- `Ctrl-K`, `Ctrl-\`, `Alt-1`, `Shift-Tab`, `F1`, `F8`, `Enter`, `Esc`, `Tab`,
  `Space`, `Backspace`, `Delete`, `PageUp`, `PageDown`, `Home`, `End`, arrows
  `←/→/↑/↓` (names `left/right/up/down`).
- Printable characters are written literally: `?`, `:`, `/`, `[`, `]`, `g`,
  `G`, `i`, `y`. Case matters for letters.
- Chords are two keys separated by one space: `g h`, `g g`. Prefix keys are
  never bound to a standalone action in the same scope (except documented
  `g g` difference between default and vim).
- Config keys use canonical lowercase form: `"ctrl+k"`, `"shift+tab"`,
  `"alt+1"`, `"g h"`, `"?"`, `"G"`.

Resolution layers for a key event (highest first):

1. **Modal scope** (confirm, input prompt, palette, help, notifications) —
   traps all input while open.
2. **Text-entry capture** — when focus is in a text field, printable keys and
   editing keys belong to the field; only global exceptions (`Ctrl-K`, `F1`,
   `Ctrl-Q`, `Ctrl-C` semantics, `Esc`) pass through.
3. **Screen scope** (`[keys.screens.<screen>]`) — screen-specific overrides.
4. **Mode scope** — `vim.normal`, `vim.visual`, `vim.insert` (insert is text
   entry), or `default`.
5. **Global scope** (`[keys.global]`) — works in every non-modal mode,
   including inside text input for the reserved exceptions.
6. Built-in bindings act as the defaults of the above layers.

There is no "typing mode" switch for default users: fields accept text
immediately on focus. In vim mode fields enter Insert automatically on focus
(click/Tab/`i`) and return to Normal on `Esc`.

---

## 2. Global bindings

"Both" means default mode and vim Normal mode; unless noted, the binding is
inactive while a text input owns typing or a modal is open.

| Action id | Keys | Scope / behavior |
|---|---|---|
| `palette.open` | `Ctrl-K` | **Protected.** Opens/toggles the command palette in search mode. Works in text inputs, vim Normal/Visual/Insert, and screens. Pressing `Ctrl-K` while the palette is open closes it. Disabled while another modal (confirm/input/help) is open. |
| `palette.command` | `:` | Outside a text input: opens the palette in command mode (input prefixed `:`). In default mode and vim Normal/Visual. Inside a text field, `:` inserts a colon. |
| `help.open` | `?`, `F1` | `?` works outside text inputs in both modes; `F1` works everywhere except an active modal (modals show their own hint footer). Opens help overlay (Section 8). |
| `app.quit` | `Ctrl-Q` | Quits the TUI from anywhere (text inputs included). If a job/training run is active, opens a confirm modal first (`Leave while a job is running?`), defaulting to Cancel. |
| `app.quit_or_close` | `q` | Not in text inputs or modals. Closes the current overlay/search first; otherwise performs `app.quit` (with running-job confirm). In vim Insert, `q` types. |
| `app.interrupt` | `Ctrl-C` | Context-sensitive, see §2.1. |
| `overlay.cancel` | `Esc` | Closes the active modal/overlay/search bar; if none, clears pending chord, leaves vim Insert/Visual to Normal, or returns focus from a detail widget to its list/pane. Never quits the app. In default mode inside a text input, first Esc blurs/returns focus to the pane. |
| `focus.next` / `focus.prev` | `Tab` / `Shift-Tab` | Next/previous focusable widget in the current scope; wraps inside modals; in a pane, cycles widgets and then moves to next region via the order in §6. |
| `focus.region.next` / `focus.region.prev` | `F6` / `Shift-F6` | Jump to next/previous focus region (Sidebar → Main → Context → Topbar). If terminal cannot report `Shift-F6`, use `F6` only; palette action `Focus: Previous region` is always available. |
| `sidebar.toggle` | `Ctrl-B` | Expand/collapse sidebar (or overlay sidebar at compact widths). Mirrors studio. If focus was inside a hidden sidebar, focus moves to Main. |
| `context.toggle` | `Ctrl-\` | Show/hide right context panel. Mirrors studio's context-panel shortcut. |
| `theme.cycle` | `F2` | Cycle built-in + trusted plugin themes for this session, instantly; toast or status shows theme name. Not persisted. |
| `notifications.toggle` | `F8` | Toggle notification history overlay (errors, warnings, info, toasts log). |
| `screen.refresh` | `Ctrl-R` | Re-query/reload the current screen's data through its service; preserves focus and selected ID when possible; never discards unsaved input without confirm. |
| `screen.redraw` | `Ctrl-L` | Force a repaint (terminal corruption recovery). No data reload, no focus change. |
| `search.next` / `search.prev` | `n` / `N` | Only when a search is active outside text inputs; next/previous match in the current list/table. |
| `tabs.prev` / `tabs.next` | `[` / `]`, `Ctrl-PageUp` / `Ctrl-PageDown` | Switch tabs in the active pane when it has tabs; otherwise no-op. Screens are reached via sidebar, `Alt-n`, chords, or palette. |

Protected bindings that cannot be unbound or remapped away: `Ctrl-K`
(palette), `Ctrl-Q` (quit), `Ctrl-C` (interrupt), `Esc` (modal cancel),
`Tab`/`Shift-Tab` (at least focus movement must remain available; alternate
keys may be added, not removed), and focus-visible rendering. Other bindings
may be overridden in config (§9), but every unbound action remains reachable
through the palette.

### 2.1 `Ctrl-C` semantics

1. **Modal open:** cancels/closes the modal immediately (same as `Esc`; for a
   destructive confirm, cancels, never confirms). Does not quit.
2. **Active cancellable operation** (build compiles, training run, chat
   generation, run generation, test job spawned by a panel): sends one
   graceful cancellation request to that operation. Status explains
   `Cancelling…`. For training, one press requests checkpoint-and-stop; a
   second press while still cancelling force-terminates the native trainer
   (run recorded as cancelled/failed honestly). For chat, generation stops and
   the session stays open with partial text.
3. **Idle shell:** first press arms quit; status bar shows `Press Ctrl-C again
   to quit` for 1.5 s; second press within 1.5 s performs `app.quit`. Any other
   key or elapsed timeout disarms. In vim Insert/Visual, `Ctrl-C` follows the
   same three rules; use `Esc` to leave Insert/Visual. This avoids accidental
   exits during editing.
4. **Non-TUI commands:** `Ctrl-C` maps to exit 9 (cancelled) per
   `cli-commands.md`; in line-mode `chat`, it cancels the current turn, and
   `Ctrl-D` exits.

### 2.2 Screen navigation

Screens in studio: `home`, `compiler`, `train`, `inspect`, `run`, `chat`,
`plugins`, plus `doctor` (dashboard opened from doctor view/palette).

| Screen | Alt | Chord | Palette name |
|---|---|---|---|
| Home | `Alt-1` | `g h` | `Go: Home` |
| Compiler | `Alt-2` | `g c` | `Go: Compiler` |
| Train | `Alt-3` | `g t` | `Go: Train` |
| Inspect | `Alt-4` | `g i` | `Go: Inspect` |
| Run | `Alt-5` | `g r` | `Go: Run` |
| Chat | `Alt-6` | `g m` | `Go: Chat` |
| Plugins | `Alt-7` | `g p` | `Go: Plugins` |
| Doctor | — | `g d` | `Go: Doctor` |

- `Alt-n` digits are the top row `1..7`. Terminals that intercept `Alt-n`
  can still use chords and the palette.
- Navigation is disabled inside text inputs (Alt/chords would type or be
  swallowed) and inside modals; it works in vim Normal/Visual and default mode.
- `g` is a chord prefix in both modes: after pressing `g` (outside text input)
  the status bar shows `g …`; the next key within `chord_timeout_ms` (default
  800 ms) selects a chord. `Esc` cancels; timeout cancels silently; an invalid
  second key cancels the chord without executing that second key (optional
  soft bell), preventing accidental actions after a mistyped chord.
- `g g`: in **default mode** it navigates to Home (`nav.home`); in **vim Normal
  mode** it scrolls/selects the top of the current list/page (`list.top`).
  Non-vim top-of-list is `Home` / `Ctrl-Home`; vim Home screen is `g h`/`Alt-1`.
- All screen navigation confirms before leaving a screen with unsaved text
  edits (e.g. compiler spec draft) via the standard confirm modal.

---

## 3. Default mode bindings (non-vim)

Default mode uses arrows and named keys. It is fully usable without learning
vim keys.

| Context | Keys | Action |
|---|---|---|
| Lists/tables | `↑` / `↓` | Move selection one row. Single-letter vim keys (`j`/`k`/`h`/`l`) are not bound in default mode. |
| Lists/tables | `PageUp` / `PageDown` | Page up/down |
| Lists/tables | `Home` / `Ctrl-Home`, `End` / `Ctrl-End` | First / last row |
| Lists/tables | `Enter` | Open/activate selected item |
| Lists/tables | `Space` | Toggle multi-select of focused row (screens with selection) |
| Trees | `←` / `→` | Collapse/go to parent / expand/open |
| Lists/tables | `/` | Open search/filter field for the pane |
| Lists/tables | `n` / `N` | Next / previous search match (after closing search field) |
| Lists/tables | `Esc` | Clear search (if active), else return focus to pane header |
| Tabs | `Tab` to tab bar, `←/→`, `Enter`; or `[` / `]` | Switch tabs |
| Text inputs | printable keys, `Backspace`, `Delete`, arrows, `Home/End`, `Ctrl-A`/`Ctrl-E`, `Ctrl-U`, `Ctrl-W` | Standard line editing; `Enter` submits single-line or inserts newline in multiline (`Shift-Enter` inserts newline in composer; see chat) |
| Text inputs | `Esc` | Leave field (return focus to pane) |
| Split panes | Tab to divider, `←/→` or `↑/↓` | Resize by 2 cells; `Shift`+arrow = 8 cells; `Enter` toggles collapse if collapsible |
| Buttons | `Tab`/`Shift-Tab`, `Enter` or `Space` | Focus and activate |
| Checkboxes | `Space` | Toggle when focused |

`j`/`k`/`h`/`l` are **not** bound in default mode, except as characters typed
in text inputs. Default users also have chords (`g h`, …), `?`, `F1`, `F2`,
`F6`, `F8`, `Ctrl-K`, `Ctrl-B`, `Ctrl-\`, `Ctrl-R`, `Ctrl-L`, `Ctrl-Q`, `Ctrl-C`.

---

## 4. Vim mode bindings

Enabled by `ui.keymap = "vim"` or `QWAN_KEYMAP=vim` (no CLI flag; profile is
fixed for the session). Modes: **Normal** (default on non-text focus),
**Insert** (text fields only), **Visual** (row range selection), and the
palette command line (`:`).

### 4.1 Normal mode

| Keys | Action id | Meaning |
|---|---|---|
| `j` / `k` | `list.down` / `list.up` | Next / previous row |
| `h` / `l` | `tree.collapse` / `tree.expand` | Collapse/go to parent; expand/open selected item (trees, lists where l = open) |
| `←` / `→` / `↑` / `↓` | `list.left/right/up/down` | Same navigation/expand semantics for arrow users |
| `Ctrl-D` / `Ctrl-U` | `list.half_page_down` / `list.half_page_up` | Half page down/up |
| `Ctrl-F` / `Ctrl-B` | `list.page_down` / (none; `Ctrl-B` is global `sidebar.toggle`) | `Ctrl-F` pages down. Page up is `PageUp`, `Ctrl-U` (half page), or palette `List: Page up`; `Ctrl-B` retains its default global sidebar-toggle binding. |
| `gg` / `G` | `list.top` / `list.bottom` | First / last row of the current list/page |
| `0` / `$` | `row.home` / `row.end` | First/last cell in horizontally scrollable tables (no-op if all columns fit) |
| `/` | `search.open` | Open pane search/filter |
| `n` / `N` | `search.next` / `search.prev` | Next / previous match |
| `v` | `visual.toggle` | Enter Visual mode on focused list/table row |
| `Space` | `selection.toggle` | Toggle selection of focused row (Normal or Visual) |
| `y` | `selection.copy` | Copy selected rows (or focused row) to internal clipboard; toast `Copied N rows`; only with a selection/focused data row |
| `Enter` / `l` | `list.open` | Open/activate selected item (in trees `l` expands, `Enter` activates) |
| `i` / `a` | `edit.enter_insert` | Focus the nearest text field on the screen if present and enter Insert; if none, status `Nothing to edit here` (no error modal) |
| `:` | `palette.command` | Open command palette prefixed `:` |
| `Ctrl-K` | `palette.open` | Command palette (search mode) |
| `?` / `F1` | `help.open` | Help overlay |
| `q` / `Ctrl-Q` | `app.quit_or_close` / `app.quit` | Quit (with running-job confirm) |
| `Esc` | `overlay.cancel` | Leave Visual mode; clear chord; otherwise no-op at idle |
| `Ctrl-R` / `Ctrl-L` | `screen.refresh` / `screen.redraw` | Refresh / repaint |
| `g h`, `g c`, … | `nav.*` | Screen navigation chords (§2.2) |

**Conflict resolution for `Ctrl-B`:** studio parity requires `Ctrl-B` =
toggle sidebar in both profiles. In vim Normal mode, page-up is bound to
`Ctrl-U` in practice; `Ctrl-B` keeps the default global sidebar-toggle binding
in both modes (users may explicitly remap it through `[keys]`). Vim page-up
is available as `PageUp` and palette `List: Page up`. `Ctrl-F` page-down stays
bound (no sidebar conflict). Document this in the help overlay.

**No destructive vim verbs:** `d`, `x`, `dd`, `D`, `c`, `C`, `p`, `P`, `u`,
`Ctrl-R` redo, macros, marks, and counts (`3j`) are intentionally not bound in
v1. Deleting artifacts, cancelling jobs, or quitting discarding state happens
only through buttons, palette actions, or confirmed commands. `Ctrl-R` is
refresh, not redo. This prevents terminal-editing accidents from deleting
models.

### 4.2 Insert mode

- Entered automatically when a text field gains focus (click, Tab, or
  `i`/`a` from Normal). A visible `INSERT` badge appears in the status bar
  while vim mode is active; default mode shows no badge.
- Printable keys, `Backspace`, `Delete`, arrows, `Home/End`, `Ctrl-A/E/U/W`
  edit text normally. `Esc` returns to Normal and keeps focus on the field
  (further `Esc` moves focus back to the pane/list). `Enter` submits or
  inserts newline per field contract (chat: `Enter` sends, `Shift-Enter`/
  `Alt-Enter` newline; composer hint states it).
- `Ctrl-K` opens palette (closes the insert session's chord state, keeps
  field text when palette closes and restores focus to the field in Insert);
  `F1` opens help; `Ctrl-Q` quits with confirm; `Ctrl-C` follows §2.1 and does
  not exit Insert by itself.

### 4.3 Visual mode

- Pressing `v` in Normal mode on a selectable list/table starts Visual mode
  at the focused row; status badge `VISUAL`. `j/k`/arrows extend the range;
  `Space` toggles individual rows; `y` copies the selected rows (id, name, and
  visible summary fields as tab-separated text) to the internal clipboard and
  returns to Normal with a toast; `v` or `Esc` leaves Visual mode without
  copying; `Enter` opens the focused row and leaves Visual mode.
- Nothing in Visual mode deletes/modifies data. Copy uses the internal
  clipboard (shown in a small toast; v1 does not bind paste from the internal
  clipboard—use terminal paste). Terminal-native selection remains Shift+drag /
  terminal copy; `y` copy does not use OSC52 in v1.
- In screens without row selection, `v` shows status `Nothing to select here`.

### 4.4 Command line / `:`

- `:` opens the palette with the input prefilled with `:`; typed text is
  filtered against command titles/ids like a search query (for example
  `:theme`, `:compile`, `:q`). `:q` + Enter maps to `app.quit_or_close`
  (running jobs still require confirmation; `:q!` is not a bypass and falls
  back to normal quit confirmation). `:help` maps to `help.open`, `:w` has no
  file-editing meaning and shows no match.
- `Ctrl-K` opens the same palette in search mode (no prefix). In default mode
  `:` also opens the palette in command mode; `:` typed in a field remains a
  literal colon.

---

## 5. Non-vim fallback matrix

Every vim Normal/Visual binding has a default-mode route (key or palette).
No action is vim-only.

| Vim binding | Action | Default-mode route |
|---|---|---|
| `j` / `k` | Down / up | `↓` / `↑` |
| `h` / `l` | Collapse / expand-open | `←` / `→` |
| `gg` / `G` | Top / bottom | `Home` or `Ctrl-Home` / `End` or `Ctrl-End` |
| `Ctrl-D` / `Ctrl-U` | Half page | `Ctrl-D` / `Ctrl-U` are also accepted in default; primary `PageDown`/`PageUp` |
| `Ctrl-F` / `PageUp` | Page | `PageDown` / `PageUp` |
| `/` | Search | `/` |
| `n` / `N` | Next/prev match | `n` / `N` (outside text inputs) |
| `v` + `j/k` + `y` | Range select + copy | `Space` toggles rows (where selection exists); palette `Copy selected rows` (and terminal Shift+drag) |
| `i` / `a` | Focus nearest text field | `Tab` to field, or click it |
| `:` | Command palette | `:` or `Ctrl-K` |
| `Enter`/`l` | Open selected | `Enter` |
| `Esc` | Leave mode/overlay | `Esc` |
| `q` / `Ctrl-Q` | Quit | `q` / `Ctrl-Q` |
| `g …` chords | Navigate | Same chords + `Alt-1..7` + palette |

Default mode additionally shows `?` help and includes every action in the
palette. Copying tables/rows in default mode uses palette `Copy: Selected rows`
or terminal-native selection; there is no single-key copy to avoid accidental
`y` while navigating.

---

## 6. Focus model

- **One focus owner.** The focus stack is: `modal` (if any) → `search bar` (if
  open) → `active widget` → `pane` → `region`. Only the bottom of the stack
  receives key events; a visible focus ring always marks the active widget
  (`focus.ring` border/underline plus bold). Focused pane border/title uses
  `border.accent`; unfocused panes use `border.subtle`.
- **Regions** in tab order per screen: Top bar controls (palette trigger; no
  hidden actions) → Sidebar → Main pane(s) → Context panel (if visible) →
  Key-hints/status (not focusable). `Tab`/`Shift-Tab` move through focusable
  widgets across the whole screen in that region order and wrap at the ends;
  `F6`/`Shift-F6` jump region-to-region preserving the last focused widget in
  each region ("focus memory" per screen and per tab).
- **Panes:** a screen may have multiple panes (e.g. Train: run summary, chart,
  checkpoints, logs). Within a pane, `Tab` cycles its widgets; after the last
  widget, focus moves to the next region/pane. Clicking a pane focuses the
  clicked widget (or its list) and updates the active pane outline.
- **Modal focus trap:** opening a modal saves the exact previous focus owner;
  `Tab`/`Shift-Tab` cycle only within the modal; background key/mouse input is
  blocked; closing restores focus to that owner if still mounted, else the
  owning pane's first focusable widget, else Main. Background async events can
  update data/toasts but never steal focus or auto-open a modal.
- **Screen switch:** each screen remembers its last focus and selections;
  returning restores them unless the referenced item disappeared (then focus
  the nearest surviving row, else the pane header). Screen navigation closes
  transient search bars and clears pending chords; it is ignored while a modal
  is open, so a modal never survives a screen switch.
- **Collapse/hide:** hiding the sidebar/context panel containing focus moves
  focus to the Main pane. Collapsing a pane moves focus to its header/expand
  affordance. Resizing never drops focus.
- **Vim focus:** focus movement (Tab/F6/click) is independent of vim mode;
  clicking or Tabbing into a text field switches to Insert; leaving to a
  non-text widget switches to Normal (Visual ends).
- **Disabled widgets** are skipped by Tab and never retain focus.
- **Focus visibility in low tiers:** ASCII uses `>`/`[ ]` markers plus
  reverse/bold; 16-color adds underline/bold on the focus ring so it is not
  hue-only. Focus ring must never be removed with `outline: none` without an
  equivalent visible state.

---

## 7. Mouse events

Mouse capture is enabled by default in the TUI (Textual mouse support). It is
disabled when `ui.mouse = false` (all mouse events ignored; terminal-native
selection works normally; keyboard/palette remain complete). In screen-reader
mode mouse still works if enabled but no action depends on it.

| Event | Target | Behavior |
|---|---|---|
| Left click | Button | Focus + activate (single click). |
| Left click | Checkbox / switch | Focus + toggle. |
| Left click | Tab | Focus tab bar + switch tab. |
| Left click | Sidebar/nav item or list/table row | Focus region/widget + select row. Does not trigger destructive or navigation side effects. |
| Double click (≤ 400 ms) | List/table/tree row | Activate primary action (`Enter`) on the row; on a tree expand/collapse arrow single click toggles. |
| Left click | Tree twisty (`▸`/`▾`) | Toggle expand/collapse without changing selection beyond focusing row. |
| Left click | Split handle (divider) + drag | Resize adjacent panes; release commits; double-click resets to default split if supported. Minimum sizes enforced. |
| Drag | Scrollbar thumb or track | Scroll pane; clicking track pages toward pointer. |
| Wheel | Scrollable pane under pointer | Scroll 3 rows per notch (Page keys for larger jumps). Does not move focus away from a text field; scrolls hovered pane; if pointer is outside panes, scrolls the active pane. |
| Hover | Rows, buttons, tabs, links, toasts | Visual hover only (`bg.hover`); never mutates data, never opens menus. Hover on palette row selects row. |
| Left click | Palette result row | Selects and runs the command (single click), closes palette, restores/forwards focus per command. |
| Left click | Help topic/link | Follows link/selects topic; scroll wheel scrolls. |
| Left click | Toast | Activates its action if one exists; otherwise dismisses info/success toasts. Error toasts are not dismissed by body click (use action or notifications overlay); click `x`/Dismiss if shown. |
| Left click | Scrim outside modal | Palette/help/notifications: closes (cancel). Confirm/input modals: ignored (prevents accidental dismissal/confirmation by misclick). |
| Left click | Modal button | Focus + activate (destructive button still requires its own click; no double-click confirmation). |
| Right click / middle click / back-forward buttons | Any | Not bound in v1; ignored so terminal paste/context behavior is not conflicted. |
| Shift+drag | Anywhere | Left to the terminal's native selection/copy when terminal supports overriding app capture; not guaranteed across terminals. TUI provides keyboard selection/copy. |

No hover-only tooltip is required to understand a control; tooltips (if
implemented) appear after 500 ms and never cover the focused control. Mouse
events are ignored while a modal is open except within the modal/scrim rules.
Drag selection in tables uses keyboard (`Space` / vim `v`), not mouse range
drag, to avoid conflicting with scrollbars.

---

## 8. Help overlay

- Opened with `?` (outside text input) or `F1` (any non-modal context), or
  palette `Help: Keyboard shortcuts`, or `qwan help` outside TUI for CLI docs.
- Presentation: modal-style overlay (width `min(88, cols-4)`, height
  `min(rows-4, 28)`; full-screen at `<72` cols). Header `Help` with close `[Esc]`.
  Tabs (switch with `[`/`]` or Left/Right when tab bar focused, or `1..5` while
  not typing): **Overview**, **Navigation**, **Screen**, **Commands**,
  **Mouse & Keys**.
  - Overview: current screen name, active keymap (`default` or `vim`), one-line
    summary, top 6 actions for the current screen with effective keys.
  - Navigation: screen shortcuts (`Alt-1..7`, chords) and global bindings.
  - Screen: actions scoped to the current screen, with effective keys/hints.
  - Commands: searchable read-only list of palette command titles and their
    effective keys, grouped; help does not execute commands (`Enter` only
    focuses/expands the selected entry). Use the palette or `[Run]` outside
    help to invoke commands.
  - Mouse & Keys: mouse gesture table and keymap source summary (`ui.keymap`,
    `QWAN_KEYMAP`, config file path).
- Inside help: `/` filters actions/topics (case-insensitive substring; vim
  normal `j/k`/`gg/G` work as list navigation, plus arrows/PageUp/PageDown);
  `Esc`, `?`, or `F1` closes; focus returns to the prior widget. Help never
  opens another modal. Vim Normal keys apply to help navigation, but no edits
  or data mutations are possible.
- ASCII/16-color: same structure with ASCII borders and no reliance on color
  for tab/selection/focus; key chips render `[Ctrl-K]`.
- Accessibility: help is the canonical discoverability surface; every
  binding/hint shown is computed from the live keymap so remaps/unbinds are
  reflected, not hardcoded.

---

## 9. Keymap configuration

Select profile with `ui.keymap` or `QWAN_KEYMAP` (flag precedence per
`cli-precedence.md`; no dedicated CLI flag). Overrides live under `[keys]` in
any config layer (system → user → project → project-local; maps merge so a
project can override a single key without repeating the table).

```toml
[keys]
chord_timeout_ms = 800     # 200..3000; default 800
confirm_y = true           # enable y/n shortcuts only in non-destructive confirm modals

[keys.global]
"ctrl+k" = "palette.open"  # protected; rebinding or `"none"` fails validation (exit 3)
"f2" = "theme.cycle"

[keys.default]
"/" = "search.open"
"g h" = "nav.home"
"r" = "screen.refresh"     # example: add an alias, does not remove ctrl+r

[keys.vim.normal]
"ctrl+f" = "list.page_down"
"g g" = "list.top"
"q" = "none"               # unbind optional action (use :q / Ctrl-Q / palette)

[keys.vim.visual]
"y" = "selection.copy"

[keys.screens.doctor]
"r" = "doctor.recheck"
"p" = "doctor.toggle_watch"
"f" = "doctor.fix_safe"

[keys.screens.train]
"l" = "train.focus_logs"
"c" = "train.focus_checkpoints"
```

### 9.1 Schema

- `[keys]`: `chord_timeout_ms` int `200..3000`; `confirm_y` bool.
- `[keys.global]`, `[keys.default]`, `[keys.vim.normal]`, `[keys.vim.visual]`:
  map **key → action id**; key strings use canonical grammar
  (`mod+...+key` or printable char; `shift+` only for named keys like
  `shift+tab`; chords are two tokens separated by one space). Action id is a
  registered action (`palette.open`, `list.down`, `nav.home`, …) or `"none"`
  to unbind.
- `[keys.vim.insert]` is not configurable (text entry).
- `[keys.screens.<name>]` with `<name>` ∈ `home`, `compiler`, `train`,
  `inspect`, `run`, `chat`, `plugins`, `doctor`: same map; overrides layer 3
  at higher priority than modes/global.
- Modal bindings (confirm/input/palette/help) are fixed/protected so
  accessibility and cancellation semantics cannot be broken by config. No
  `[keys.modal.*]` sections in v1; unknown keys in `[keys]` are config errors.
- Unknown built-in action id → exit 3 (`E_CONFIG_INVALID`) with table/key and
  nearest matches. Plugin action ids `plugin:<plugin-id>:<action>` are allowed
  even when that plugin is currently disabled/untrusted; such a binding emits a
  `warning` diagnostic and is ignored until the plugin is trusted and loaded.
- Keys may map to one action per scope; duplicate mapping for the same
  canonical key in the same scope is exit 3. The same action may have multiple
  keys. Higher layers override a key's action; `"none"` unbinds it from that
  scope downward (a screen/default binding cannot resurrect a globally
  unbound protected key; optional keys can be rebound at a higher-priority
  scope as normal).
- Protected keys (`ctrl+k`, `ctrl+q`, `ctrl+c`, `esc`, `tab`, `shift+tab`) are
  validated before dispatch: attempting to bind them to another action or
  `"none"` in a config layer is exit 3 (`E_CONFIG_KEY_PROTECTED`) with a hint
  naming the protected action. Additional keys for the same protected action
  are allowed.
- Screen-specific action ids `doctor.recheck`, `doctor.toggle_watch`,
  `doctor.fix_safe`, `train.focus_logs`, `train.focus_checkpoints` exist only
  in their screen scope; referencing them in global/default/vim scopes is
  exit 3. Unknown screen name in `[keys.screens.<name>]` is exit 3 (plugin
  screens register namespaced screen keys through their manifest/API; see
  `cli-plugins.md`).
- Keymap config is validated during config validation (`qwan config validate`,
  TUI startup). Invalid keymap does not launch a half-working TUI: startup
  fails with exit 3 (or `doctor`/`config validate` reports it). `--no-config`
  gives built-in defaults.
- Hints and help dynamically resolve effective keys for the active screen and
  profile; if an action is unbound and has no key, hints omit it (it remains
  in palette), or show `palette` if it is a required hint.
- Plugin-contributed keybindings are registered by plugin id; a plugin cannot
  bind protected keys or override built-in screen/default/global keys unless
  the user explicitly configures the binding in `[keys.*]` to the plugin
  action. Plugin registrations add only to a plugin-specific namespace scope
  and cannot remove built-in bindings.

### 9.2 Default-mode and vim action catalog (for implementers)

Navigation/focus: `palette.open`, `palette.command`, `help.open`, `app.quit`,
`app.quit_or_close`, `app.interrupt`, `overlay.cancel`, `focus.next`,
`focus.prev`, `focus.region.next`, `focus.region.prev`, `sidebar.toggle`,
`context.toggle`, `theme.cycle`, `notifications.toggle`, `screen.refresh`,
`screen.redraw`, `tabs.prev`, `tabs.next`, `nav.home`, `nav.compiler`,
`nav.train`, `nav.inspect`, `nav.run`, `nav.chat`, `nav.plugins`, `nav.doctor`.

Lists/trees: `list.up`, `list.down`, `list.left`, `list.right`, `list.half_page_up`,
`list.half_page_down`, `list.page_up`, `list.page_down`, `list.top`,
`list.bottom`, `row.home`, `row.end`, `tree.collapse`, `tree.expand`,
`list.open`, `selection.toggle`, `selection.copy`, `visual.toggle`,
`search.open`, `search.next`, `search.prev`, `search.clear`, `edit.enter_insert`.

Screens: `doctor.recheck`, `doctor.toggle_watch`, `doctor.fix_safe`,
`train.focus_logs`, `train.focus_checkpoints`, plus palette-only actions
(compile/run/inspect/chat send etc.) that need no default keybinding. Plugins
add `plugin:<plugin-id>:<action>`.
