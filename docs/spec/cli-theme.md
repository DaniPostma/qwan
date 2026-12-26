# QWAN CLI — Visual Design, Theme, and Motion

Status: **normative** for Run 2. Owner: A01. Uses the locked stack in
`cli-stack.md` (Textual + Rich), the rendering rules in `cli-output.md`, and
the bindings in `cli-keybinds.md`. The dark "lab" palette mirrors the rebuilt
studio design tokens (`studio/src/design/tokens.css`) so the CLI/TUI and the
browser studio read as one product.

---

## 1. Design identity

- **Mood:** calm, technical instrument panel. Deep blue-black canvas, one
  luminous mint-teal accent, restrained semantic colors, no neon glows, no
  wallpapers, no emoji, no decorative ASCII art.
- **Every state is legible in words and glyphs.** Color accelerates reading;
  it never carries meaning alone.
- **Density with air:** dense data tables, but 1-cell clear gutters and a
  single accent lead the eye. Avoid nested boxes and "dashboard of boxes".
- **Rounded, not bubbly:** 1-cell rounded corners (`╭╮╰╯`) on boxes, panels,
  modals, toasts, and input fields. No double-line borders, no thick frames,
  no bevels. Inside a box, use spacing and light horizontal rules instead of
  more boxes.
- **Motion is feedback, never decoration:** short fades/slides only for
  overlays and panes; no bouncing, no parallax, no random sparkle, no
  full-screen flashing. Reduced-motion collapses all timing to 0 ms.
- **Terminal-native typography:** terminal monospace only. Hierarchy comes from
  weight, color, spacing, case for tiny labels, and structure; sizes/pixels do
  not exist. No external fonts are downloaded.
- **Fallbacks are designed, not degraded afterthoughts:** every screen has an
  80×24 layout, a `< 72`-column single-pane layout, a 16-color form, and an
  ASCII form.

Themes: `qwan-dark` (default, full spec below), `qwan-light` (daylight lab),
`qwan-high-contrast` (accessibility), `qwan-mono` (no-color bold/reverse).
Theme data lives in `qwan_cli/data/themes/*.toml` (A16/A43); views consume
semantic tokens only.

---

## 2. Palette — `qwan-dark` (default)

Tokens are named semantically. Truecolor hex is the source of truth; every
token has a curated 256-color index and a 16-color ANSI fallback.

### 2.1 Surfaces, lines, ink

| Token | Truecolor | 256 | 16-color fallback |
|---|---|---|---|
| `bg.canvas` | `#080c12` | 232 | default background |
| `bg.canvas_alt` | `#0b111a` | 233 | default background |
| `bg.surface` | `#0f1620` | 234 | default background |
| `bg.raised` | `#131c28` | 235 | default background + bold border |
| `bg.elevated` | `#182331` | 236 | default background |
| `bg.inset` | `#0a1018` | 232 | default background |
| `bg.hover` | `#16222f` (blend of `#94b4d6` 8% over surface) | 235 | reverse video (text keeps fg) |
| `bg.active` | `#12322f` (accent 12% over surface) | 23 | reverse/underline + selected marker |
| `bg.overlay` | `#03060a` at 74% (Textual: dim background / solid `#05080d` where alpha unsupported) | 232 | default background, modal centered + border |
| `border.subtle` | `#1c2836` | 237 | bright black (90) |
| `border.default` | `#2a394a` | 239 | bright black (90) |
| `border.strong` | `#465b73` | 240 | bright black (90) bold |
| `border.accent` | `#2f7f72` (accent 42% over border) | 30/66 | cyan (36) bold |
| `text.primary` | `#e8eef6` | 255 | bright white (97) |
| `text.muted` | `#9aa9bd` | 247 | white (37) |
| `text.subtle` | `#6f7f94` | 244 | bright black (90) |
| `text.inverse` | `#06110f` | 16 | black (30) on accent bg |
| `text.on_accent` | `#05201a` | 16 | black (30) on accent bg |
| `focus.ring` | `#7cefd6` | 122 | bright cyan (96) bold |
| `selection.bg` | `#17413d` (accent 26% over surface) | 23 | reverse video + `›`/`>` marker |
| `scrollbar.thumb` | `#3a4c60` | 240 | bright black (90) |

Contrast targets in truecolor: `text.primary` on `bg.surface` ≥ 12:1;
`text.muted` ≥ 6:1; `text.subtle` ≥ 3.5:1 and only for non-essential
captions/disabled hints; never the only text for actionable controls. Use
`text.muted`, not `text.subtle`, for metadata that matters.

### 2.2 Semantic signal colors

| Token | Truecolor | 256 | 16-color fallback | Use |
|---|---|---|---|---|
| `accent` | `#57e3c2` | 80 | bright cyan (96) bold | Primary actions, active nav, brand, focus accents, success-adjacent highlights (not success status) |
| `accent.hover` | `#72eed1` | 86 | bright cyan (96) bold | Hovered primary control, selected row text accent |
| `accent.pressed` | `#3cc9a9` | 73 | cyan (36) | Pressed/active primary |
| `accent.soft` | `#143733` (12% overlay) | 23 | reverse video | Tonal backgrounds (nav active, selected palette row, progress track fill) |
| `info` | `#62b6ff` | 75 | bright blue (94) | Informational states, links, running/active jobs |
| `success` | `#47df9a` | 78 | bright green (92) | Completed/healthy/passed |
| `warning` | `#f6be5c` | 215 | bright yellow (93) | Warnings, degraded, fixable, cancelling |
| `danger` | `#ff6f7f` | 204 | bright red (91) | Errors, destructive actions, failed checks |
| `neutral` | `#9aa9bd` | 247 | white (37) | Idle/neutral status text |
| `neutral.soft` | `#1a2633` | 236 | reverse video | Neutral badges/tracks |

Semantic color is never applied to long body text; it colors the glyph, badge
border, short label, bar, or selected affordance. Error body text stays
`text.primary`; only the `✕ error[CODE]` lead is danger.

### 2.3 Code and syntax tokens

| Token | Truecolor | 256 | 16 fallback |
|---|---|---|---|
| `code.bg` | `#070c12` | 232 | default bg |
| `code.header` | `#0c131d` | 233 | default bg + bold |
| `code.text` | `#c9d5e4` | 253 | white (37) |
| `code.muted` | `#6f8198` | 244 | bright black (90) |
| `code.keyword` | `#ff9ac2` | 211 | bright magenta (95) |
| `code.string` | `#9be7b4` | 121 | bright green (92) |
| `code.number` | `#f6be5c` | 215 | bright yellow (93) |
| `code.comment` | `#67788e` | 242 | bright black (90) italic |

Code blocks are not a separate floating card unless inside a modal: inset
background, one-cell left padding, a header row with title and copy hint; no
right border needed.

### 2.4 Data visualization (graphs, curves, tensor classes)

| Token | Truecolor | 256 | 16 fallback | Use |
|---|---|---|---|---|
| `viz.input` | `#5eb8ff` | 75 | bright blue (94) | INPUT nodes |
| `viz.op` | `#b49cff` | 141 | bright magenta (95) | Ops / generic |
| `viz.weights` | `#f7c15c` | 215 | bright yellow (93) | Weights/tensors |
| `viz.attention` | `#ff8fab` | 211 | bright red/magenta (91/95) | Attention |
| `viz.activation` | `#57e3c2` | 80 | bright cyan (96) | Activations / accent curve |
| `viz.output` | `#ff9e64` | 209 | bright red (91) | OUTPUT nodes |
| `viz.control` | `#94a3b8` | 247 | white (37) | Control/const/other |
| `viz.const` | `#4dd4c6` | 79 | cyan (36) | CONST nodes |
| `viz.grid` | `#1c2836` | 237 | bright black (90) | Chart grid |
| `viz.axis` | `#2a394a` | 239 | bright black (90) | Axes/ticks |
| `viz.series2` | `#b49cff` | 141 | bright magenta (95) | Secondary metric series |

Charts additionally differentiate series with markers/line patterns (Unicode
`●`, `◆`, `▲`; ASCII `o`, `*`, `^`) and labels, never color alone.

### 2.5 Gradients

Only three places may use gradients: the 1-row accent rule under the top bar
(when height allows), the progress fill on truecolor, and the brand glyph
"signal dot" on truecolor while a job is running. No gradient body text, no
rainbow charts, no animated background.

- **Signal gradient:** 3 stops, left → right in sRGB:
  `#57e3c2` (0%) → `#62b6ff` (55%) → `#b49cff` (100%). Used by the top-bar
  rule and brand signal accent.
- **Progress gradient:** `accent` `#57e3c2` → `info` `#62b6ff`; track
  `#16222f` (256: 235, 16: reverse/bright-black `░` ASCII).
- **256-color fallback:** quantize each cell to the nearest of
  `{80, 75, 141}` (signal) or `{80, 75}` (progress) using the 256 palette;
  implementers may precompute a 16-step strip. No more than 3 color bands are
  noticeable; do not dither.
- **16-color fallback:** solid `accent` (mint) fill/rule, with every third cell
  `info` blue for a subtle band only if the rule or bar is ≥ 24 cells; simplest
  and preferred: solid bright cyan (96) with `=` / `━` glyphs (`=` in ASCII).
- **ASCII:** rule is `=` repeated; progress is `[####------] 42%` (or
  `[##########]` with no track when color is off).
- **Reduced motion / no-color:** gradient collapses to solid `accent`;
  running brand dot becomes a static `●` (not pulsing); a sweep animation is
  never allowed under reduced motion.

---

## 3. Additional built-in themes

Themes override tokens; every view uses tokens so switching requires no
re-layout. Unknown token in a plugin theme is inherited from `qwan-dark`
(plugin themes must declare a complete palette or explicitly inherit `base`).

### 3.1 `qwan-light`

| Token | Truecolor | 256 | 16 fallback |
|---|---|---|---|
| `bg.canvas` | `#eef2f6` | 255 | default bg |
| `bg.canvas_alt` | `#e7edf3` | 254 | default bg |
| `bg.surface` | `#ffffff` | 231 | default bg |
| `bg.raised` | `#f7f9fc` | 255 | default bg |
| `bg.elevated` | `#ffffff` | 231 | default bg |
| `bg.inset` | `#eef2f7` | 255 | default bg |
| `border.default` | `#c5d0dc` | 251 | bright black (90) |
| `border.strong` | `#8fa1b5` | 247 | bright black (90) bold |
| `text.primary` | `#12202f` | 235 | black (30) |
| `text.muted` | `#4f6176` | 240 | bright black (90) |
| `text.subtle` | `#718197` | 244 | bright black (90) |
| `accent` | `#078672` | 29 | green (32) bold |
| `accent.hover` | `#0a9a83` | 36 | green (32) bold |
| `accent.pressed` | `#066c5c` | 29 | green (32) |
| `accent.soft` | `#d9efeb` | 194 | reverse video |
| `info` | `#1668c7` | 26 | blue (34) |
| `success` | `#0f8a5f` | 29 | green (32) |
| `warning` | `#a8620a` | 130 | yellow (33) |
| `danger` | `#c72f45` | 161 | red (31) |
| `focus.ring` | `#078672` | 29 | green (32) bold |
| `selection.bg` | `#cdeae4` | 195 | reverse video + marker |
| `text.on_accent` | `#ffffff` | 231 | white (97) on green (42) bg |

Gradients on light theme are never used (brand rule is solid `accent`); charts
use light-specific viz colors from the studio light tokens (`#1b7fd0`,
`#6b4fd8`, `#a86b08`, `#c73b74`, `#078672`, `#c2521a`). High-contrast and mono
themes have no gradients.

### 3.2 `qwan-high-contrast`

16-color-first, truecolor aliases: canvas `#000000`, surface `#000000`,
elevated `#0a0a0a`, text `#ffffff` (bold), muted `#e6e6e6`, border `#ffffff`,
accent `#ffff00`, info `#00ffff`, success `#00ff00`, warning `#ffff00`,
danger `#ff5555`, focus `#00ffff` reverse. All borders single-line rounded
only on UTF-8; status changes always include words; no dim styles; no
gradients; no animation.

### 3.3 `qwan-mono`

No color at all (`--color never` semantics): bold, reverse, underline, and
glyphs only. Same layout as dark/light. Charts use markers and line styles;
status uses `✓ ! ✕ ● ○` (ASCII `+ ! x * o`).

---

## 4. Typography, icons, and ASCII fallbacks

### 4.1 Type roles

Terminal cells only; "typography" is style hierarchy. No font downloads; no
italic dependence (italics optional if terminal supports, always paired with
another cue). Line length for prose ≤ 100 cells; wrap on word boundaries.

| Role | Style | Examples |
|---|---|---|
| Brand | `accent` bold, preceded by `◆` | `◆ QWAN` |
| Screen title | `text.primary` bold; sentence case | `Training run` |
| Section heading | `text.primary` bold + 1 blank row above | `Checks`, `Recent artifacts` |
| Eyebrow/label | `text.muted` uppercase + short label, letter spacing by spaces only in brand marks (not body) | `WORKSPACE`, `RUNNING` |
| Body | `text.primary` | messages, descriptions |
| Secondary | `text.muted` | metadata, timestamps, hints |
| Caption/disabled | `text.subtle` (only non-essential) | counts, disabled controls |
| Mono/code/data | `code.text` on `code.bg` or default bg; identifiers use `accent` sparingly | hashes, paths, IDs |
| Table header | `text.muted` bold, uppercase optional | `NAME  KIND  SIZE` |
| Numeric | right-aligned, same mono; unit in `text.muted` | `1.24 MiB`, `42.1 tok/s` |
| Key cap | reverse/raised bg + bold, 1-cell padding | ` Ctrl-K ` |

Use sentence case for labels and buttons; uppercase only for tiny eyebrow/
status labels and table headers. No emoji, no full-width glyphs, no Nerd Font
private-use code points.

### 4.2 Icon set (narrow-width Unicode + ASCII fallback)

| Meaning | Unicode | ASCII | Notes |
|---|---|---|---|
| Brand / signal | `◆` | `*` | Brand and active job dot |
| Success / passed | `✓` | `+` (or `ok`) | Always with word in status cells |
| Error / failed | `✕` | `x` | `error[...]` text carries meaning |
| Warning | `▲` or `!` | `!` | `!` preferred inside dense tables |
| Info | `i` | `i` | In badges/callouts |
| Running / active | `●` | `*` | Color accent/info when active; no blink |
| Queued | `○` | `o` | Hollow circle |
| Idle | `•` | `.` | |
| Cancelled / skipped | `⊘` or `–` | `-` | Use `-` in tables |
| Selected / current | `›` `▌` | `>` | Left bar 1 cell in Unicode; `>` replaces it in ASCII |
| Collapsed / expandable | `▸` | `>` | |
| Expanded | `▾` | `v` | |
| Breadcrumb separator | `›` | `>` | |
| Tree branch | `├─` `└─` `│` | `|-` `\-` `|` | Only in trees/inspector |
| Spinner | `⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏` | `|/-\` | Static `…`/`...` reduced motion |
| Arrow up/down | `↑` `↓` | `^` `v` | Key hints use words in ASCII |
| Arrow right / enter | `→` `⏎` | `->` `Enter` | |
| Lock / restricted | text `read-only` | `read-only` | No padlock emoji |
| Bullet / list | `•` | `-` | |
| Ellipsis | `…` | `...` | Truncation |
| Prompt caret | `›` | `>` | Inputs use `› ` Unicode, `> ` ASCII |
| External / open | `↗` | `[open]` | Avoid uncommon glyphs in ASCII |

Never rely on a glyph alone for status: `✓ ok`, `✕ fail`, `! warn`, `● running`,
`○ queued`, `• idle`, `- skipped`. In tables, the word may live in an adjacent
column.

### 4.3 ASCII structural replacements

| Unicode structure | ASCII |
|---|---|
| `╭─ Title ─────────╮` | `+-- Title ---------+` |
| `│ content          │` | `| content          |` |
| `╰──────────────────╯` | `+------------------+` |
| `├──` `└──` tree | `|--` `\--` |
| `━━━━` heavy rule / gradient | `====` |
| `────` light rule | `----` |
| Progress `━` filled, `─` track | `#` filled, `-` track |
| Selected left bar `▌` | `>` marker (+ reverse if color) |
| Divider `│` | `|` |
| Key chips ` Ctrl-K ` | `[Ctrl-K]` |
| Tab active underline | `^^^^` or `----` under label (use `^^^^` to distinguish) |

Box width and layout are computed from display cells (wide-character-aware,
`unicodedata.east_asian_width`; zero-width combining marks attach to the
previous cell). In ASCII mode, every box-drawing/icon glyph is replaced before
width calculation; layout must not shift.

---

## 5. Spacing and layout metrics

Unit = 1 terminal cell. Scale: `0, 1, 2, 3, 4` (no 0.5 cells).

| Metric | Value |
|---|---|
| Screen gutter | 1 cell each side at 60–99 cols; 2 cells at ≥100; 0 at <60 (full-bleed panels) |
| Panel padding | 1 cell horizontal, 1 blank row top/bottom for modal/card content; tables: 0 vertical inside, 1 horizontal |
| Section gap | 1 blank row; 2 blank rows only after hero/header |
| Top bar | 2 rows total incl. 1-row gradient rule (1 row in `<72` cols and ASCII/short terminals) |
| Sidebar | 26 cells expanded (`24–32`), 4 cells icon rail when narrow (with labels hidden but tooltips/help names), hidden single-pane `<60` cols |
| Right context panel | 34 cells (32–40); collapses first when width `<110`; TUI toggled with `Ctrl-\` |
| Status bar | 1 row, docked bottom |
| Key-hint row | 1 row above status bar in screen content; hidden in modals (modal footer takes over) |
| Breadcrumb bar | 1 row below top bar, gutter aligned |
| Tabs | 1 row labels + 1 row underline/marker |
| Modal | width `min(72, cols-4)` for confirm/input; `min(88, cols-4)` for help; max height `rows-4`; centered, 1-cell clear border |
| Palette | width `min(84, cols-4)`; anchored 2 rows below top bar; height up to 60% (min 8 rows) |
| Toast | width `min(38, cols-12)`, top-right, 1-cell gap from edges; max 4 visible |
| Minimum supported | 80×24 comfortable; 60×20 compact; works down to 48×16 in single-pane/ASCII mode. Below 48×16 print a centered resize message inside TUI. |
| Focusable hit target | full row (list/table/nav) or ≥ 3 cells tall button/input; never tiny single-char hit areas |

Responsive breakpoints (same as `cli-stack.md` §7): wide `≥140`, comfortable
`100–139` (default three-pane: sidebar 26 + main + context 34), standard
`80–99` (sidebar + main, context as overlay), compact `60–79` (single pane,
tabs/nav palette; sidebar hidden or 3-cell rail), narrow `<60` (single pane,
no chrome except title and status; key hints collapse to `? help`).

---

## 6. Motion and easing

Durations mirror studio design tokens (`dur-instant 60`, `fast 120`, `base
180`, `slow 280`, `slower 450` ms) with terminal-appropriate caps.

| Motion | Duration | Easing | Notes |
|---|---|---|---|
| Focus ring/marker change | 60 ms | none (instant color) | No animated focus trails |
| Tab underline / hover background | 120 ms | ease-out | Optional; instant if 16-color |
| Sidebar/context panel slide/resize | 180 ms | ease-in-out | Width animation, content clipped; no reflow thrash |
| Modal open | 160 ms | ease-out (`cubic-bezier(0.16,1,0.3,1)`) | Fade scrim, 2-cell upward settle (no scale) |
| Modal close | 100 ms | ease-in (`cubic-bezier(0.5,0,0.75,0)`) | Esc reverses instantly from current frame |
| Palette open / close | 120 ms / 60 ms | ease-out / ease-in | Opacity/one-row settle only |
| Toast enter | 160 ms | ease-out | Slide 4 cells from right + fade; dwell 4000 ms; exit 160 ms ease-in |
| Error toast | 160 ms enter | ease-out | Dwell until dismissed (no auto-dismiss) |
| Running signal dot | 1200 ms loop | ease-in-out sinusoidal | Opacity/color blend only (no bounce); static under reduced motion |
| Spinner | 100 ms/frame (8–10 fps) | stepped | Static `…` under reduced motion |
| Progress refresh | 100 ms (10 Hz) | linear fill | Only when percent changed; reduced motion stage/2 s updates |
| Streaming repaint (TUI) | coalesce ≤ 33 ms (30 Hz) | none | Text appears as data arrives; no typewriter effect when reduced motion |
| Tree expand/collapse | 120 ms | ease-out | Height clip; instant in ASCII/reduced motion |
| Toast max stack | 4 | — | Oldest dismisses when a fifth arrives |

Easing implementation: cubic-bezier curves are sampled (linear/ease-out/ease-in
lookup tables at 30 fps) by a small animator in `tui/app.py`; if a widget
cannot animate smoothly it must use instant state changes rather than a
low-fps stutter. No spring/overshoot easing anywhere in the CLI (palette
"spring" from the browser studio is intentionally not used in terminal).

**Reduced motion** (`--no-motion`, `QWAN_NO_MOTION=1`, `ui.motion=false`,
`TERM=dumb`, `CI`, screen-reader mode): every duration above becomes **0 ms**;
slides/fades/pulses/typewriter are disabled; state changes swap in one frame;
spinner uses static `…`; progress updates only on stage changes or every 2 s;
dwell for auto-dismiss toasts still applies (content is not motion). Motion
never gates input: pressing Esc/Enter during an animation acts immediately.

Frame budget: target 30 fps only while a motion/stream is active; idle TUI
repaints only on events/cursor blink (cursor blink can be disabled by reduced
motion or terminal). No decorative continuous animation may keep the app
awake; the signal dot pulse is the only idle decorative loop, stops after 3
loops, and re-triggers only on status changes to avoid constant repaint.

---

## 7. Component visual specifications

All interactive components implement states: default, hover (mouse; optional
in terminal), focus-visible, selected/active, pressed, disabled, loading,
error. Focus is always visible (`focus.ring` border or reverse/bold) and
never color-only; selected rows also get `›`/`>`.

### 7.1 Top bar

- 2 rows: content row + 1-row bottom rule (gradient in truecolor while jobs
  run/attached; otherwise solid `border.subtle`; ASCII `=` or `-`). At `<72`
  columns content row only, no rule.
- Content: left brand `◆ QWAN` (`accent` bold; ASCII `* QWAN`), then project
  slug in `text.primary` and profile chip `dev` only if profile active
  (`text.muted`, bracketed). Center region left empty or shows current screen
  title on narrow single-pane. Right: command palette trigger `Ctrl-K` key
  chip + label `Commands` (ASCII `[Ctrl-K] Commands`), theme/status chips only
  if space allows (drop label first, then chip).
- Height 1 + rule; background `bg.canvas_alt`; no logo ASCII art, no huge
  banner. On brand new/uninitialized project: project chip reads
  `no project` with `!` and `qwan init` hint appears in main empty state, not
  as a topbar modal.

### 7.2 Sidebar

- Background `bg.canvas_alt`, 1-cell right border `border.subtle`; width 26.
- Content top to bottom with 1-cell horizontal padding:
  - workspace/project switcher block: eyebrow `WORKSPACE`, project name bold,
    model target line muted truncated middle. If no project: `No project` +
    `qwan init` hint.
  - nav group with items `Home`, `Compiler`, `Train`, `Inspect`, `Run`,
    `Chat`, `Plugins`; each row: 1-cell icon/rail + label; optional right
    badge count (e.g. running jobs count as `● 1` in info).
  - recent group: up to 5 recently used models/runs, small muted caption.
  - footer: qwan version muted, tiny health indicator `! 2 checks` only when
    doctor last known warnings/failures exist in session (not persisted as
    truth).
- Active row: `accent.soft` background, `accent` left 1-cell bar `▌` (ASCII
  `>`), bold label, `text.primary`; inactive rows `text.muted`, hover
  `bg.hover`; disabled items are dimmed, and unavailable features are omitted
  rather than advertised.
- Collapsed rail (60–99 cols toggle or `Ctrl-B`): 4 cells wide, icons only
  with tooltips/labels in help overlay; active bar remains; no badges except a
  dot for running jobs. Collapsed state persisted in studio UI state.
- Sidebar itself focusable as a region with Up/Down/Home/End/Enter; Tab moves
  to next region. Selection follows focus.

### 7.3 Tabs

- Row of labels separated by 2-cell gap, optional leading icon; inactive
  `text.muted`; hover `bg.hover`; active `text.primary` bold + 2-cell-wide
  `accent` underline row (`━━` Unicode, `^^` ASCII; uses gradient only if
  entire tab bar is wide and truecolor, not per tab).
- Keyboard: focus tabs with Tab, switch with Left/Right (or `[`/`]` screen
  bindings); no scroll animation, overflow shows `‹`/`›` or `[<] [>]` chevrons
  with counts; long labels truncate with `…`, full label in tooltip/help.
- Tabs are inset in the pane title row when possible; no box around every tab.
  Badge counts use muted semibold, e.g. `Tensors 128` (no pill background
  unless active/attention). Error/warning dot `!` before label if the tab
  contains diagnostics; text remains readable without color.

### 7.4 Split panes

- Dividers are 1-cell `border.subtle` (`│`, ASCII `|`); hover/focus drag makes
  it `accent`; active pane has a 1-cell `border.accent` outline/title accent
  (subtle, not a bright box around everything). Inactive pane border
  `border.subtle`.
- Resizing by mouse drag on divider or keyboard when divider focused
  (`←/→` or `↑/↓` step 2 cells; Shift = 8 cells; Enter toggles collapse if
  pane collapsible). Min sizes: sidebar 20, context 28, main 40 columns; rows
  ≥ 8 for stacked panes. Below min width, pane collapses to a tab/overlay
  instead of squishing.
- Pane titles: 1-row header inside the pane (not always boxed): title bold,
  optional eyebrow/caption right-aligned muted; actions right-aligned as text
  buttons `[Open]` or ghost `…` menu. Content scrolls inside pane; never
  nested scroll traps (only the focused pane scrolls with wheel unless hover
  routing is enabled; lock: wheel scrolls pane under pointer, PageUp/Down
  scrolls focused pane).
- Collapsed panes show a 1-cell rail with icon + count, expandable via click/
  keybinding; state persisted per screen.

### 7.5 Modals

- One modal at a time; palette and help are modal variants. Scrim dims/blocks
  background; focus is trapped; background receives no keys or mouse. Esc
  closes (cancel); Enter activates focused button (confirm only if the
  focused button is confirm; destructive dialogs default focus to Cancel).
- Frame: rounded border `border.strong` (danger dialogs `danger`; confirm
  destructive title includes `!`), background `bg.elevated`; title inset on
  top border `╭─ Delete 3 artifacts? ─────╮`; optional eyebrow; body padded 1×2;
  footer row right-aligned with 1-cell gaps and right padding: secondary
  `[Cancel]` (default focus for destructive), primary `[Delete]` accent bg
  or danger bg for destructive; buttons are `[ Label ]` with bold label,
  focus ring. Footer left shows key hints if room (`Enter confirm · Esc
  cancel`), hidden under 64 cols (buttons carry labels).
- Input modals: label above field, rounded 1-cell input border, placeholder
  muted, error text danger below; never rely on red border alone (`!` + text).
- Max body height rows-8; long bodies scroll inside modal with a visible
  scrollbar and `▲`/`▼` overflow hints; no gradients.
- Modals never open from background async events; they queue behind an active
  modal and surface as toasts/status instead.

### 7.6 Toasts

- Stack top-right under the top bar, newest at top; max 4, older auto-dismiss
  when the fifth arrives. Width `min(38, cols-12)`; rounded border in tone
  color; background `bg.raised`; 1-cell padding; tone glyph + bold title
  (e.g. `✓ Compile complete`), body up to 2 wrapped lines, optional single
  action hint (`[Enter] Open`).
- Informational/success: dwell 4000 ms (timer pauses while a modal is open,
  because modal focus is trapped, and resumes on close), exit 160 ms. Warning:
  dwell 6000 ms. Error: dwell until dismissed (`Esc` in toast focus or
  `x`/click), never auto-vanish; this does not block work.
- Toasts do not steal focus. `F8` toggles the notification history overlay
  (see `cli-keybinds.md`); clicking a toast activates its action, and keyboard
  users reach actions via palette `Notifications: Open latest` and command
  history.
- `title` optional; body uses `text.primary`; link/action accent underline.
  In plain/line fallback, toasts become single stderr lines
  `info: ...`/`warning: ...`/`error: ...` without dwell.

### 7.7 Status bar

- Docked bottom, 1 row, background `bg.canvas_alt`, top rule
  `border.subtle`. Left cluster: state dot + word (`● running`,
  `✓ ready`, `! warning`, `✕ error`, `○ idle`) in semantic color, then
  separator `│` and context summary (`compile model.qms → 42%`,
  `run tr-… · step 120`, `inspect model.qbin`). Transient status messages
  replace the context summary for 4 s then revert; errors remain until
  cleared/resolved.
- Right cluster: project/profile shorthand, terminal tier or `theme` name in
  `<140` cols only, then `? help` + `Ctrl-K commands` key hints if room;
  drop in order: theme → profile → help label, keep `Ctrl-K` and state word.
- Narrow (<72): single left cluster, state word + shortest context, no right
  cluster.
- No live clock (distraction/nondeterminism); elapsed job timers update at
  1 Hz only while a job is running, rendered `mm:ss` (paused in reduced motion
  updates every 5 s). Progress may appear as compact `━━━── 42%` in wide mode
  when no modal is open.

### 7.8 Breadcrumbs

- 1 row under top bar, `bg.canvas`, padded to screen gutter; segments
  `Workspace › Project › Model › Screen`, separated by `›` (ASCII `>`), each
  muted except last (bold text.primary). Home root omitted when no project.
  Truncate from the left/middle: when width < needed, drop earliest middle
  segments to `…` (keep first and last two). No wrapping. Long model names
  truncate middle with `…` and full name in a tooltip/context panel.
- Breadcrumbs are context, not primary navigation; clicking a segment
  navigates if it corresponds to a screen (optional mouse), keyboard uses
  palette/sidebar. Hidden at `<72` columns.

### 7.9 Command palette

- Opened by `Ctrl-K` (default and vim modes) or `:` (command mode; prefix `:`
  shown in the input). Floating modal variant: no heavy border; rounded
  `border.accent`, `bg.elevated`, anchored 2 rows below top bar centered,
  width `min(84, cols-4)`, height `min(18, floor(rows*0.6))` incl. input and
  footer.
- Structure top to bottom: input row `› ` or `: ` + Textual `Input` with
  placeholder `Search commands, screens, models, actions…`; optional scope
  chip right (`All` and `Commands` only in v1; `:` forces `Commands`);
  separator; grouped result list; footer key hints
  `↑↓ move  Enter run  Tab complete  Esc close` (ASCII arrows as words).
- Results grouped in order: `Recent` (session, max 3), `Screen`, `Project`,
  `Build`, `Run`, `Inspect`, `Plugins`, `Help`. Group headers are tiny muted
  uppercase, not selectable. Row: optional icon (2 cols), title bold (match
  highlighted with accent underline or bold accent), subtitle muted truncated
  right, key hint right-aligned in muted. Selected row: `accent.soft` bg +
  left `▌` bar (ASCII `>`) + title accent/bold. Hover marks the row as
  selected immediately; no settle delay or selection animation.
- Empty query shows recent + most useful actions; no matches shows centered
  `No commands match "…"` + hint `Try a screen name, action, or 'help'`;
  loading none (commands are local/synchronous metadata). Result count capped
  visibly with `… and N more` footer; list virtualized over 1,000+ entries.
- Enter runs the highlighted action and closes; Tab fills the input with the
  highlighted command name if offered; Esc closes and restores previous
  focus. The palette never opens while another modal is active; a command
  requiring confirmation closes the palette first, then opens the confirm
  modal.
- ASCII rendering: `+` border, `> ` input prompt, `>` row marker, `..`
  ellipsis. 16-color: selection uses reverse + `>` plus accent-soft best
  effort.

### 7.10 Key hints

- One row, docked at the bottom of screen content above status bar; right-
  aligned if screen has a primary action, otherwise left-aligned. Key chip:
  raised bg or reverse, bold, 1-cell padding (` Ctrl-K `); ASCII `[Ctrl-K]`;
  label muted; pairs separated by ` · ` (ASCII ` | `); max width = pane width
  minus 2. Example: `Tab focus · Enter open · / search · ? help · Ctrl-K
  commands`.
- Screen-specific hints are declared in the screen's keymap metadata, never
  hardcoded strings; hint order = most useful 3–5 bindings, with hidden
  overflow under `?`. On `<72` cols show only `? help` and `Ctrl-K
  commands`; in modals the modal footer replaces this row. In `vim` mode hints
  show vim keys (`j/k move`, `/ search`, `: command`), in default mode arrow
  keys (`↑↓ move`).
- Hints never wrap; overflow truncates from the right with `…`; critical hints
  (`? help`, cancel/close) are never truncated.

### 7.11 Empty, loading, error, and edge states

- **Empty states:** centered within pane, glyph `○` (ASCII `o`) muted, short
  title bold (e.g. `No checkpoints yet`), one sentence guidance, optional
  primary action hint (`qwan train --checkpoint-every 100` or a clickable
  button for in-TUI actions). Not a sad-face illustration.
- **Loading states:** skeleton rows are not used (no shimmer); use spinner +
  `Loading tensors…` for >150 ms waits, or a static `Loading…` if reduced
  motion. Preserve previous content with a subtle top-right spinner while
  refreshing (no full-screen blanking).
- **Error panels (in-TUI):** rounded danger border, `✕` + bold headline,
  detail text wrap, hint, actions `[Retry]` (if retryable) `[Copy details]`
  `[Open logs]`; plugin/widget errors are contained to their pane and do not
  crash the shell. Tracebacks are written to the log view, not the panel, with
  a `View log` action.
- **Long content:** horizontal overflow uses `…` with full value in detail
  pane/help; no wrapping of IDs/hashes unless in detail pane.

---

## 8. Screen mockups

Mockups show the 100–120 column comfortable layout in `qwan-dark` (Unicode).
In ASCII tier every glyph follows §4.3; in 16-color tier colors follow §2; at
`<72` columns sidebars/right panes collapse per §5 and `cli-keybinds.md`. Text
in mockups is illustrative; real labels follow component specs.

### 8.1 Studio home (`qwan studio`)

```text
◆ QWAN  assistant                         [Ctrl-K Commands]   profile: dev
════════════════════════════════════════════════════════════════════════════
 WORKSPACE             │ Home                                         ? help
 › Home                │  Good afternoon. Ready when you are.
   Compiler            │
   Train               │  ┌─ Project ─────────────────────────────────────┐
   Inspect             │  │  assistant · model.qms                        │
   Run                 │  │  spec model.qms   out compiled/assistant.qbin │
   Chat                │  │  ✓ compiled 2m ago   128 tensors · 23 nodes   │
   Plugins             │  │  [ Compile ]  [ Train ]  [ Inspect ]  [ Chat ] │
                       │  └───────────────────────────────────────────────┘
 RECENT                │
   assistant.qbin      │  ┌─ Pipeline ───────────────────┐  ┌─ Activity ────┐
   tr-261226-a1f2      │  │ ✓ Parse → ✓ Lower → ✓ Write  │  │ ✓ Compile     │
                       │  │ ● Ready for training         │  │   success 2m  │
                       │  └──────────────────────────────┘  │ • Run         │
 v2.0.0  ! 2 checks    │                                    └───────────────┘
───────────────────────┴──────────────────────────────────────────────────────
● ready  inspect assistant.qbin                     ? help · Ctrl-K commands
```

ASCII:

```text
* QWAN  assistant                         [Ctrl-K Commands]   profile: dev
============================================================================
 WORKSPACE             | Home
 > Home                |  Good afternoon. Ready when you are.
   Compiler            |  +-- Project -------------------------------------+
   Train               |  |  assistant - model.qms                        |
   ...                 |  |  [ Compile ]  [ Train ]  [ Inspect ]          |
                       |  +-----------------------------------------------+
 RECENT                |  +-- Pipeline -----------------------------------+
   assistant.qbin      |  | + Parse -> + Lower -> + Write                 |
 v2.0.0  ! 2 checks    |  +-----------------------------------------------+
-----------------------+-----------------------------------------------------
* ready  inspect assistant.qbin                     ? help | Ctrl-K commands
```

### 8.2 Doctor (`qwan doctor --watch`)

```text
◆ QWAN  assistant                         [Ctrl-K Commands]   profile: dev
────────────────────────────────────────────────────────────────────────────
 Inspect › Doctor › Watch                                      last 2s ago
────────────────────────────────────────────────────────────────────────────
  Health  ! 2 warnings                        12 checks · 9 ok · 2 warn
             ! 1 attention needed              [ Re-check ]  [ Pause ]

 ┌─ Checks ───────────────────────────────┐ ┌─ Detail ────────────────────┐
 │ ✓ config.load        ok                │ │ ! toolchain.runtime         │
 │ ✓ config.values      ok                │ │   qwan-run not found on PATH│
 │ ✓ terminal.color     truecolor/unicode │ │   and no managed toolchain  │
 │ ✓ toolchain.compiler qwan-compile 2.0  │ │   is installed.             │
 │ ! toolchain.runtime  missing           │ │                             │
 │ ! plugins.trust      1 changed digest  │ │   hint: qwan install --from │
 │ ✓ artifact.current   assistant.qbin    │ │         ./build             │
 │ ✓ locks.stale        none              │ │                             │
 │ ✓ serve.port         8787 free         │ │   [ Install ]  [ Ignore ]   │
 └────────────────────────────────────────┘ └─────────────────────────────┘

  Ctrl-R re-check   / filter   ? help   Ctrl-K commands
────────────────────────────────────────────────────────────────────────────
! warning  toolchain.runtime missing                                         watch 2s
```

### 8.3 Train (`qwan train --tui`)

```text
◆ QWAN  assistant                         [Ctrl-K Commands]   profile: dev
────────────────────────────────────────────────────────────────────────────
 Train › tr-261226-a1f2 › running                            epoch 2 / 5
────────────────────────────────────────────────────────────────────────────
 ┌─ Run ─────────────────────────────────────────┐ ┌─ Checkpoints ─────────┐
 │ RUNNING ●  step 1,240 / 3,000   elapsed 04:12 │ │ ✓ ckpt-1000   2m ago  │
 │ loss 0.842 ↓   lr 3.0e-4   tok/s 1,284        │ │ ✓ ckpt-0800   3m ago  │
 │ ████████████████████░░░░░░░░░░░░░░ 41%        │ │   ckpt-0600   4m ago  │
 └───────────────────────────────────────────────┘ └───────────────────────┘

 ┌─ Loss ────────────────────────────────────────┐ ┌─ Logs ────────────────┐
 │ 1.8 ┤●                                        │ │ 04:10 step 1200 loss   │
 │ 1.4 ┤ ●●                                      │ │      0.842 lr 3e-4    │
 │ 1.0 ┤   ●●●●                                  │ │ 04:11 saved ckpt-1000 │
 │ 0.8 ┤       ●●●●●●●●                          │ │ 04:12 evaluating…      │
 │     └─────────────────────────────── step      │ │                       │
 └───────────────────────────────────────────────┘ └───────────────────────┘

  Ctrl-C cancel run (checkpoint & stop)   Tab focus panes   ? help
────────────────────────────────────────────────────────────────────────────
● running  train tr-261226-a1f2 · step 1240/3000                     04:12
```

### 8.4 Inspect (`qwan inspect --tui`)

```text
◆ QWAN  assistant                         [Ctrl-K Commands]   profile: dev
────────────────────────────────────────────────────────────────────────────
 Inspect › assistant.qbin › Tensors                       qbin v2 · 4.2 MiB
────────────────────────────────────────────────────────────────────────────
  Overview   Sections   Tensors   Graph   Tokenizer   Index
  ────────   ────────   ^^^^^^^   ─────   ─────────   ─────
 ┌─ Tensors (128) ───────────────────────────┐ ┌─ Detail: layer.0.attn.wq ──┐
 │ NAME                    DTYPE  SHAPE      │ │ dtype   f32               │
 │ › layer.0.attn.wq        f32    [768,768] │ │ shape   [768, 768]        │
 │   layer.0.attn.wk        f32    [768,768] │ │ size    2.25 MiB          │
 │   layer.0.attn.wv        f32    [768,768] │ │ layout  row-major         │
 │   layer.0.mlp.up         i8     [3072,768]│ │ quant   per-channel i8    │
 │   layer.1.attn.wq        i8     [768,768] │ │ scale   f32 · axis 0      │
 │   token_embeddings       f32    [151k,768]│ │                           │
 │                                           │ │ [ Preview ]  [ Open graph ]│
 └───────────────────────────────────────────┘ └───────────────────────────┘

  / filter tensors   Enter preview   Tab focus   ? help   Ctrl-K commands
────────────────────────────────────────────────────────────────────────────
● ready  inspect assistant.qbin · 128 tensors · 23 nodes   ? help · Ctrl-K
```

### 8.5 Chat (`qwan chat`)

```text
◆ QWAN  assistant · chat-261226-9c1e      [Ctrl-K Commands]   profile: dev
────────────────────────────────────────────────────────────────────────────
 Chat › chat-261226-9c1e                                    ● generating…
────────────────────────────────────────────────────────────────────────────
  ┌─ Session ───────────┐ ┌─ Conversation ─────────────────────────────────┐
  │ MODEL  assistant    │ │ you  › Summarize the training run status.     │
  │ TURNS  4            │ │                                                 │
  │ TOKENS 1,284        │ │ assistant ▌ The run is at step 1,240 of 3,000  │
  │                     │ │           (41%), loss 0.842, checkpoint saved  │
  │ Sessions            │ │           at step 1,000.                        │
  │ › chat-261226-9c1e  │ │                                                 │
  │   chat-261225-77ab  │ │ you  › What should I do next?                   │
  │                     │ │                                                 │
  │ /new  /model        │ │ assistant ▌ Let it finish epoch 2 before       │
  │ /help               │ │           adjusting the learning rate▌          │
  └─────────────────────┘ └────────────────────────────────────────────────┘
                            ┌─ Message ─────────────────────────────────────┐
                            │ › ask about the run…                           │
                            └───────────────────────────────────────────────┘
  Enter send   Ctrl-C stop generation   Esc clear/close   Ctrl-K commands   ? help
────────────────────────────────────────────────────────────────────────────
● generating  chat-261226-9c1e · 42 tok/s                         Esc stop
```

Chat is a first-class screen; at `<100` columns the Session pane collapses to
a header line and the conversation takes the full width. The composer always
retains 3 rows (input field + hint + border) and stays docked above the
key-hint row. Streaming assistant text appends with a cursor `▌` (static `|` in
reduced motion/ASCII; no blinking when reduced motion is set).

---

## 9. Theme contract for implementers

- `tui/theme.py` and `qwan_cli/data/themes/<name>.toml` define `ThemeSpec`:
  `name`, `base` (optional), `mode:"dark"|"light"`, `palette` (all semantic
  tokens with `hex`, `x256`, `ansi16`), `glyphs` (unicode/ascii maps),
  `durations_ms`, and `gradients`. Token names are exactly those used in this
  document.
- `apply_theme(app, spec, terminal)` sets Textual CSS variables (generated
  from tokens) and a Rich `Theme`/style map. Views use token names
  (`$accent`, `var(--qw-accent)`, or style objects) and never raw hex/rgb or
  ANSI numbers. A lint-by-inspection rule for reviewers: no `#[0-9a-fA-F]{6}`
  or `\x1b[` outside `output/style.py`, `tui/theme.py`, and theme data/tests.
- 16-color/ASCII tiers select the token's fallback fields, not ad-hoc
  approximations. If a plugin theme omits a fallback, inherit from its `base`
  (default `qwan-dark`) and validate all required tokens at registration;
  invalid theme → plugin error, not a half-styled app.
- Unknown theme name at startup: exit 3 with available theme names (or plugin
  theme if installed/trusted); no silent fallback to dark.
- Color schemes selected by `--theme` > `QWAN_THEME` > config `ui.theme` >
  `qwan-dark`; `--color never`/`NO_COLOR` suppresses actual color while
  keeping the layout/theme's glyphs and weights (effectively mono behavior).
- Theme switching in TUI (`F2` cycles built-ins + trusted plugin themes;
  `--theme` selection is session-only unless `qwan config set ui.theme` is
  used) reapplies immediately with no motion. In-TUI theme cycling is
  session-only and not persisted; persistent selection is config/flag, avoiding
  surprising next-launch changes.
- Accessibility acceptance: every screen must render in ASCII/no-color with
  no lost information; all states readable as words; minimum target 80×24 and
  compact 60×20 single-pane; reduced motion zero-duration.
- Screen mockups are design references, not snapshots to pixel-compare; TUI
  layout tests (integrator, later) assert presence of labels/columns and
  border character sets per tier, not exact spacing beyond the metrics here.
