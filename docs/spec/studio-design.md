# QWAN Studio — Design System and Experience Specification

Status: **normative for Run 4** · Owner: **A06 (Design Architect / Spec)** ·
Applies to: `qwan studio`, every Studio TUI screen, overlay, widget, theme,
theme preview, onboarding flow, and the Studio-facing command/installer
surfaces described here.

This document is the Run 4 source of truth for Studio's visual language,
interaction model, widget state contracts, motion, theming, accessibility,
the neural-retrieval hero experience, and the executable visual-bar gates.
`docs/spec/cli-theme.md`, `docs/spec/cli-keybinds.md`,
`docs/spec/cli-layout.md`, and `docs/spec/cli-output.md` remain normative for
the wider CLI; this spec extends and reconciles them for Studio. Where a Run 3
Studio shell approximation conflicts with a token, metric, or state rule here,
this spec wins and the legacy token/name is carried as an alias until
migrated.

Conformance keywords **MUST**, **MUST NOT**, **SHOULD**, **MAY** are used in
the RFC 2119 sense. A **MUST** is a A49/A50 gate failure if unmet. A **SHOULD**
requires a recorded waiver in `docs/swarm/A06-report.md` or the implementing
agent's report.

---

## 1. Design principles — Anthropic warmth, NVIDIA density, Google structure

Studio is a **premium enterprise TUI**: an instrument you trust with local
knowledge, model runs, and irreversible filesystem operations. It must feel
calm to read, dense when working, structured when navigating, and honest in
every state. The target is not "a TUI with borders"; it is the terminal
equivalent of a flagship developer product.

### 1.1 Three influences, one product

| Influence | What Studio takes | What Studio rejects |
|---|---|---|
| **Anthropic — warm minimal** | Calm, low-chroma surfaces; generous prose rhythm; plain-language copy; a single purposeful accent; human tone in onboarding and errors ("What happened" before "Stack trace"); safety through clarity; whitespace used as structure. | Decorative illustration, chatty mascots, exclamation-heavy errors, dark-mode neon, hidden destructive actions. |
| **NVIDIA — dense technical** | Instrument-grade telemetry; tabular numerals; precise units; live truth with timestamps; compact multi-pane layouts; consistent metric hierarchy; explicit status words alongside color; high information-per-cell without visual noise; "system console" trust. | Wall-of-numbers dashboards, flickering gauges, blinking alerts, unlabelled sparklines, density that harms readability. |
| **Google — structured cards/material** | Semantic surface levels; card geometry for grouped tasks; clear elevation and scrims; 8-pt spacing rhythm; stateful components (default/hover/focus/active/disabled/loading/error); responsive breakpoints; accessible-by-default semantics; progressive disclosure. | Floating-card soup, nested boxes inside boxes, fake shadows in terminal cells, Material-demo playfulness, icon-only controls with no accessible name. |

### 1.2 Non-negotiable design principles

1. **Calm canvas, one lead accent.** Surfaces are quiet; the mint-teal accent
   is reserved for primary action, current location, focus, and live signal.
   No decorative gradients, glow, wallpaper, emoji, or ASCII-art banners.
2. **Dense, not crowded.** Data is compact (tables, meters, logs) while prose
   has air. One-cell gutters, aligned columns, 4/8 rhythm, no nested card
   frames. Every added border must earn its cells.
3. **Every state speaks.** Default, hover, focus, active, selected, disabled,
   loading, error, empty, and stale states are explicit in words, glyphs, and
   (where available) color. Color accelerates; it never carries meaning alone.
4. **The network is the hero.** Studio is a neural retrieval engine, not a
   generic model dashboard. Every screen makes the retrieval network — ingest,
   corpus, index, query, candidates, scores, RAG, explain — visible,
   explainable, and controllable at a glance and in depth (Section 9).
5. **Truth over polish.** Never fabricate metrics, percentages, model outputs,
   or benchmark results. Label demo/mock/estimated/stale data in place. A
   loading or unavailable state is always preferable to a plausible lie.
6. **Keyboard-first, palette-complete, mouse-equal.** Every action is reachable
   by keyboard, visible in the command palette, and wired to mouse with the
   same guardrails. No action is mouse-only or vim-only.
7. **Safety is visible.** Destructive actions are labeled with consequences,
   default to Cancel, state whether they are reversible, and never activate
   from a stray chord or hover.
8. **Structure before ornament.** Hierarchy comes from typography, spacing,
   surface level, and alignment — not boxes, borders, or color.
9. **Local and offline by default.** Studio never implies cloud sync,
   telemetry, hosted inference, or network AI. Network-related copy says
   "local" unless a user-configured local endpoint is explicitly shown.
10. **Accessible at the lowest tier.** Truecolor is the richest tier, not the
    required tier. Every screen is complete and understandable in 16-color,
    monochrome, ASCII, reduced motion, and screen-reader mode, and at the
    48×16 floor (with 80×24 and 120×36 as design targets).
11. **Responsive with intent.** Panes collapse in a fixed, predictable order;
    the primary task of the screen is always the last thing to disappear.
12. **Motion is feedback, never decoration.** Motion confirms causality
    (open/close, focus, progress) and yields immediately to reduced motion and
    input. No looping decoration except the bounded live signal.

### 1.3 Screen-level promise

Every Studio screen MUST answer, at the level of detail appropriate to that
screen: **Where am I? What is the current project/model/index? What is running
now? What can I do next? What just changed and why?** The retrieval dimensions
of those questions are specified in Section 9. A screen that cannot answer
these in its header, status bar, context panel, or empty state fails the
design bar.

### 1.4 Anti-patterns (automatic gate failure)

- Hardcoded hex/ANSI colors outside theme modules; raw Unicode box characters
  outside glyph modules.
- Emoji, Nerd Font private-use glyphs, full-width glyphs in chrome, or emoticon
  illustrations.
- Nested boxes three levels deep; double-line borders; thick frames; boxed
  tabs; bevels; fake terminal shadows.
- Color-only selection, focus, error, or status. Blinking text. Auto-scrolling
  logs that steal reading position. Modals opened by background events.
- Unlabeled numeric columns, unlabeled charts, "N/A" used instead of an
  explanation, or silent empty panes.
- A "loading" spinner that never resolves into a timeout, retry, or concrete
  error within documented budgets.
- Screens that hide index health, candidate provenance, or destructive ingest
  consequences.

---

## 2. Semantic design tokens

All Studio styling MUST consume semantic tokens. Components, screens, and
plugins MUST NOT contain literal color values, raw ANSI numbers, or raw glyph
box characters. Tokens are defined once in the token source (Run 4:
`studio.shell.theme` + `design.tokens` bridge; values below are canonical) and
resolved per output tier.

### 2.1 Token naming grammar

```text
qw.<domain>.<role>[.<variant>][.<state>]
```

- **domain**: `surface`, `ink`, `border`, `accent`, `signal`, `state`,
  `focus`, `selection`, `overlay`, `viz`, `retrieval`, `code`, `space`,
  `type`, `radius`, `elevation`, `motion`, `glyph`, `size`.
- **role**: what it means, never where it is used (`text.muted`, not
  `sidebar-gray`).
- **variant**: tonal step or semantic family (`signal.danger`, `surface.raised`).
- **state**: `default`, `hover`, `focus`, `active`, `selected`, `disabled`,
  `loading`, `error`, `warning`, `success`, `readonly`, `stale`.
- Legacy names (`background`, `surface`, `accent_soft`, `error`, `focus_ring`,
  `border_subtle`, `text_primary`, `code_bg`, …) are **aliases** resolved to
  the canonical token map. New code MUST use canonical names; migration is
  mechanical and MUST NOT introduce a third vocabulary.
- CSS/Textual variables: `--qw-<domain>-<role>-<variant>` (kebab case);
  Python constants: `Token.SURFACE_RAISED`, `STATE_ERROR`, etc. Theme files use
  the dotted canonical name under `[palette]`.

### 2.2 Color tokens — `qwan-dark` (default, canonical)

Truecolor hex is the source of truth. Every color token MUST carry a curated
256-index and a 16-color ANSI fallback. 16-color fallbacks MUST preserve
figure/ground contrast and never rely on hue alone.

#### Surfaces, ink, lines, focus

| Token | Truecolor | 256 | 16-color fallback | Use |
|---|---|---|---|---|
| `surface.canvas` | `#080c12` | 232 | default background | App canvas, scrollback behind panes |
| `surface.canvas_alt` | `#0b111a` | 233 | default background | Top bar, sidebar, status bar |
| `surface.default` | `#0f1620` | 234 | default background | Default pane/card surface |
| `surface.raised` | `#131c28` | 235 | default bg + bold border | Cards, toasts, popovers |
| `surface.elevated` | `#182331` | 236 | default background | Modals, palette |
| `surface.inset` | `#0a1018` | 232 | default background | Code blocks, wells, log streams |
| `surface.hover` | `#16222f` | 235 | reverse video (text keeps fg) | Hover rows/controls |
| `surface.active` | `#12322f` | 23 | reverse + marker | Pressed/selected container |
| `surface.selected` | `#17413d` | 23 | reverse + `›`/`>` marker | Selected row/cell |
| `surface.overlay` | `#03060a` @ 74% | 232 | default bg; centered modal border | Scrim behind modals |
| `ink.strong` | `#e8eef6` | 255 | bright white (97) | Primary text, values |
| `ink.default` | `#c9d5e4` | 253 | white (37) | Body text in dense data |
| `ink.muted` | `#9aa9bd` | 247 | white (37) | Metadata, secondary labels |
| `ink.subtle` | `#6f7f94` | 244 | bright black (90) | Non-essential captions only |
| `ink.disabled` | `#55657a` | 240 | bright black (90) dim | Disabled labels (paired with "disabled") |
| `ink.inverse` | `#06110f` | 16 | black (30) on accent | Text on accent fill |
| `ink.on_accent` | `#05201a` | 16 | black (30) on accent | Text/icon on accent |
| `border.subtle` | `#1c2836` | 237 | bright black (90) | Dividers, inactive pane border |
| `border.default` | `#2a394a` | 239 | bright black (90) | Default boxes, inputs |
| `border.strong` | `#465b73` | 240 | bright black (90) bold | Modals, emphasized frame |
| `border.accent` | `#2f7f72` | 30/66 | cyan (36) bold | Focused pane, active tab rule |
| `border.danger` | `#8c3540` | 88 | bright red (91) | Error frame (paired with `✕`) |
| `focus.ring` | `#7cefd6` | 122 | bright cyan (96) bold | Focus-visible ring/marker |
| `selection.bg` | `#17413d` | 23 | reverse video + marker | Text/row selection background |
| `scrollbar.thumb` | `#3a4c60` | 240 | bright black (90) | Scrollbar thumb |
| `scrollbar.thumb_hover` | `#526a84` | 60 | bright black (90) bold | Hovered/active thumb |

#### Accent and semantic signals

| Token | Truecolor | 256 | 16-color fallback | Use |
|---|---|---|---|---|
| `accent.default` | `#57e3c2` | 80 | bright cyan (96) bold | Brand, primary action, active nav |
| `accent.hover` | `#72eed1` | 86 | bright cyan (96) bold | Hovered accent control |
| `accent.pressed` | `#3cc9a9` | 73 | cyan (36) | Pressed accent control |
| `accent.soft` | `#143733` | 23 | reverse video | Tonal active/selected background |
| `accent.border` | `#2f7f72` | 30/66 | cyan (36) bold | Active pane/tab border |
| `signal.info` | `#62b6ff` | 75 | bright blue (94) | Running jobs, links, informational |
| `signal.success` | `#47df9a` | 78 | bright green (92) | Passed, healthy, completed |
| `signal.warning` | `#f6be5c` | 215 | bright yellow (93) | Warning, degraded, stale, fixable |
| `signal.danger` | `#ff6f7f` | 204 | bright red (91) | Error, destructive, failed |
| `signal.neutral` | `#9aa9bd` | 247 | white (37) | Idle/neutral status |
| `signal.neutral_soft` | `#1a2633` | 236 | reverse video | Neutral badges/tracks |
| `signal.info_soft` | `#12283f` | 17 | reverse video | Info tonal fill |
| `signal.success_soft` | `#123326` | 22 | reverse video | Success tonal fill |
| `signal.warning_soft` | `#3a2a12` | 58 | reverse video | Warning tonal fill |
| `signal.danger_soft` | `#3a1720` | 52 | reverse video | Error tonal fill |

Semantic color MUST NOT color long body text. Error body text stays
`ink.strong`; only the `✕ error[CODE]` lead uses `signal.danger`. Status
always pairs a glyph and a word (`✓ passed`, `✕ failed`, `! warning`,
`● running`, `○ queued`, `• idle`, `- skipped`).

#### State tokens (component state → resolved colors)

| State | Foreground | Background | Border | Non-color cue |
|---|---|---|---|---|
| `state.default` | `ink.default` | `surface.default` | `border.default` | none |
| `state.hover` | `ink.strong` | `surface.hover` | `border.strong` | subtle row fill |
| `state.focus` | `ink.strong` | `surface.default` | `focus.ring` | 1-cell ring + bold; `▸`/`>` marker in ASCII |
| `state.active` | `ink.on_accent` | `accent.pressed` | `accent.border` | inverted fill + pressed glyph |
| `state.selected` | `ink.strong` | `surface.selected` | `border.accent` | left bar `▌`/`>` |
| `state.disabled` | `ink.disabled` | `surface.inset` | `border.subtle` | `(disabled)` label/help; tab-skipped |
| `state.loading` | `signal.info` | `surface.default` | `border.default` | spinner/static `…` + verb |
| `state.error` | `signal.danger` | `signal.danger_soft` | `border.danger` | `✕` + text |
| `state.warning` | `signal.warning` | `signal.warning_soft` | `border.default` | `!` + text |
| `state.success` | `signal.success` | `signal.success_soft` | `border.default` | `✓` + text |
| `state.readonly` | `ink.muted` | `surface.inset` | `border.subtle` | `read-only` label |
| `state.stale` | `signal.warning` | `surface.default` | `border.default` | `stale` badge + `age` |
| `state.empty` | `ink.muted` | `surface.default` | `border.subtle` | `○` + guidance |
| `state.offline` | `signal.neutral` | `surface.inset` | `border.subtle` | `offline`/`local only` label |

State precedence when several apply: `disabled` > `error` > `loading` >
`focus` > `selected` > `active` > `hover` > `stale` > `default`. Focus MUST
remain visible even on selected/active rows (ring or marker); error takes
priority over focus styling only for the error border, never for removing the
focus marker.

#### Code & syntax tokens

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
| `code.added` | `#47df9a` | 78 | bright green (92) |
| `code.removed` | `#ff6f7f` | 204 | bright red (91) |

#### Data visualization tokens

| Token | Truecolor | 256 | 16 fallback | Use |
|---|---|---|---|---|
| `viz.input` | `#5eb8ff` | 75 | bright blue (94) | Input/corpus/doc nodes |
| `viz.op` | `#b49cff` | 141 | bright magenta (95) | Transform/op nodes |
| `viz.weights` | `#f7c15c` | 215 | bright yellow (93) | Weights/tensors |
| `viz.attention` | `#ff8fab` | 211 | bright red/magenta | Attention/rerank |
| `viz.activation` | `#57e3c2` | 80 | bright cyan (96) | Activation/primary series |
| `viz.output` | `#ff9e64` | 209 | bright red (91) | Output/answer nodes |
| `viz.control` | `#94a3b8` | 247 | white (37) | Control/const/other |
| `viz.const` | `#4dd4c6` | 79 | cyan (36) | Const nodes |
| `viz.grid` | `#1c2836` | 237 | bright black (90) | Chart grid |
| `viz.axis` | `#2a394a` | 239 | bright black (90) | Axes/ticks |
| `viz.series2` | `#b49cff` | 141 | bright magenta (95) | Secondary series |
| `viz.series3` | `#5eb8ff` | 75 | bright blue (94) | Tertiary series |
| `viz.lexical` | `#62b6ff` | 75 | bright blue (94) | Lexical score component |
| `viz.semantic` | `#b49cff` | 141 | bright magenta (95) | Semantic/embedding score component |
| `viz.fusion` | `#57e3c2` | 80 | bright cyan (96) | Fusion/combined score |
| `viz.rerank` | `#ff8fab` | 211 | bright red/magenta | Reranker adjustment |
| `viz.negative` | `#ff6f7f` | 204 | bright red (91) | Penalty/contradiction/unsupported |

Charts MUST differentiate series with markers/patterns/labels (`● ◆ ▲`; ASCII
`o * ^`), never color alone. Positive/negative values carry `+`/`-` and words
where relevant (`supported`, `unsupported`, `contradicted`).

#### Retrieval hero tokens (new in Run 4)

| Token | Truecolor | 256 | 16 fallback | Use |
|---|---|---|---|---|
| `retrieval.source` | `#4f8fc4` | 67 | blue (34) | Source/connector nodes |
| `retrieval.ingest` | `#62b6ff` | 75 | bright blue (94) | Ingest queue/active ingest |
| `retrieval.chunk` | `#8fb8e8` | 110 | bright blue (94) | Chunk/doc segments |
| `retrieval.index` | `#57e3c2` | 80 | bright cyan (96) | Index healthy/live |
| `retrieval.index_stale` | `#f6be5c` | 215 | bright yellow (93) | Index stale/rebuilding |
| `retrieval.query` | `#e8eef6` | 255 | bright white (97) | Query node/input |
| `retrieval.candidate` | `#b49cff` | 141 | bright magenta (95) | Candidate nodes/rows |
| `retrieval.score` | `#7cefd6` | 122 | bright cyan (96) | Score bars/values |
| `retrieval.rag` | `#ff9e64` | 209 | bright red (91) | Grounded answer/context |
| `retrieval.citation` | `#47df9a` | 78 | bright green (92) | Verified citation |
| `retrieval.unsupported` | `#ff6f7f` | 204 | bright red (91) | Unsupported claim/uncited |
| `retrieval.trace` | `#94a3b8` | 247 | white (37) | Trace/explain edges |
| `retrieval.edge` | `#2a394a` | 239 | bright black (90) | Network graph edges |
| `retrieval.edge_live` | `#57e3c2` | 80 | bright cyan (96) | Live flow edge (motion optional) |

The retrieval palette is semantic, not decorative: each token corresponds to a
pipeline stage or evidence state and is paired with a label/icon everywhere it
carries meaning.

#### Gradients (strict allow-list)

Only three surfaces may use a gradient, and only on truecolor: the 1-row rule
under the top bar while a job/ingest is running, the progress fill, and the
brand signal dot while live. Gradient stops: `#57e3c2` → `#62b6ff` → `#b49cff`
(signal), `#57e3c2` → `#62b6ff` (progress). 256-color quantizes to the nearest
of `{80, 75, 141}` without dithering; 16-color and mono collapse to solid
`accent` with `=` glyphs. Light, high-contrast, mono, reduced-motion, and ASCII
tiers MUST NOT render gradients. No gradient body text, chart backgrounds, or
animated canvas.

### 2.3 Typography tokens (terminal-native type scale)

Terminals are cell grids; "type scale" is a **role scale** of weight, case,
color, spacing, and structure. No external fonts are downloaded. Browser/mirror
surfaces MAY map the same roles to the web scale in parentheses.

| Token | Style | Case / spacing | Cell role & use (web mirror) |
|---|---|---|---|
| `type.brand` | bold, accent | uppercase wordmark, 1 space | Top bar `◆ QWAN` (20/700) |
| `type.display` | bold, ink.strong | sentence case | Home hero greeting/screen title (24/700) |
| `type.title` | bold, ink.strong | sentence case | Screen title, modal title (18/700) |
| `type.section` | bold, ink.strong | sentence case, 1 blank row above | Section headings/card titles (15/650) |
| `type.eyebrow` | bold, ink.muted | UPPERCASE | Tiny labels, table group headers (11/600, +0.06em) |
| `type.body` | regular, ink.strong | sentence case, wrap ≤100 cells | Paragraphs, messages, descriptions (14/400) |
| `type.body_secondary` | regular, ink.muted | sentence case | Metadata, hints, secondary descriptions (13/400) |
| `type.caption` | regular, ink.subtle | sentence case | Non-essential counts/captions only (12/400) |
| `type.mono` | code.text on code.bg | as written | Code, JSON, paths, IDs, hashes (13/400 mono) |
| `type.table_header` | bold, ink.muted | UPPERCASE | Table column labels (11/600) |
| `type.numeric` | mono, ink.strong | right-aligned, tabular; unit ink.muted | Metrics, sizes, percentages, scores (13/400 tabular) |
| `type.keycap` | reverse/raised, bold | literal key | ` Ctrl-K ` → `[Ctrl-K]` in ASCII (12/600 mono) |
| `type.link` | accent underline | sentence case | Inline links/actions (14/400) |
| `type.error_lead` | bold, signal.danger | `✕ error[E_CODE]` | Error lead only; body stays body |
| `type.metric_lg` | bold, ink.strong | right-aligned tabular | Hero/KPI numbers (28/700) |

Rules: sentence case for labels, buttons, headings, and body; uppercase only
for eyebrows/table headers/status words; no italics as the sole emphasis (pair
with word or weight); no emoji; no full-width glyphs; line length ≤100 cells
for prose; numeric values in columns align on the decimal/right edge; units are
muted and separated by one space; timestamps are ISO-8601 local or explicit
`UTC`, with relative age in muted parentheses when space allows. Truncation
uses `…`/`...`, middle truncation for paths and hashes.

### 2.4 Spacing tokens (4/8/16/24/32 rhythm)

Design space is expressed in a 4-unit logical scale and projected to terminal
cells for TUI and pixels for any web mirror. One terminal cell equals 4 logical
units horizontally in the TUI projection (nominal 8 px wide), using only whole
cells; vertical rhythm additionally uses whole rows.

| Token | Logical / web px | TUI cells | Typical use |
|---|---|---|---|
| `space.0` | 0 | 0 | Flush edges |
| `space.1` | 4 | 1 | Icon-to-label, keycap padding, table cell inset, inner control padding |
| `space.2` | 8 | 2 | Control padding, tab gaps, gutter at 80–99 cols, list row separation |
| `space.3` | 12 | 3 | Form label-to-input, compact card padding |
| `space.4` | 16 | 4 | Card padding, section inner spacing, gutter at ≥100 cols |
| `space.5` | 20 | 5 | Dense multi-column card gap (optional) |
| `space.6` | 24 | 6 | Pane padding, section gap, hero margins |
| `space.8` | 32 | 8 | Empty-state block padding, onboarding step spacing |

Rules: horizontal padding MUST use whole cells from the scale; the 1-cell-gutter
rule is `space.1`. Section gaps default to 1 blank row (`space.2` vertically)
with 2 blank rows (`space.4`) only after a hero/header. Screen gutter is 1 cell
at 60–99 cols, 2 cells at ≥100, 0 below 60 (full-bleed). Panes/cards use 1 cell
horizontal (`space.1`) minimum; comfortable layouts use 2 (`space.2`). Modal
body padding is 1 cell vertical × 2 cells horizontal. Tables use 0 vertical
padding inside rows and 1 cell horizontal cell padding; keycap chips use one
space each side. No half-cell spacing exists.

### 2.5 Radius tokens

Terminal cells cannot curve continuously; radius is a character vocabulary with
explicit CSS mirrors.

| Token | TUI glyphs | Web CSS | Use |
|---|---|---|---|
| `radius.none` | `┌┐└┘─│` (ASCII `+-|`) | 0 | Data tables, grids, inline code, hard divisions |
| `radius.sm` | 1-cell rounded `╭╮╰╯` | 2 px | Buttons, inputs, chips, cards, panes |
| `radius.md` | 1-cell rounded | 4 px | Modals, palette, toasts, popovers |
| `radius.lg` | 1-cell rounded, 1-cell clear inset | 8 px | Onboarding hero card, no double frames |
| `radius.full` | pill via `( label )` / rounded chip | 999 px | Status badges/segmented controls (optional) |

No double-line borders, no thick frames, no bevels. Rounded corners MUST be
replaced with ASCII `+ - |` in ASCII mode before width calculation. Radius
never changes layout geometry; a box's outer width is identical in every tier.

### 2.6 Elevation and z-layer tokens

| Token | Surface | Border | Scrim | Z | Use |
|---|---|---|---|---|---|
| `elevation.0` | `surface.canvas` | none | none | 0 | App background, pane gaps |
| `elevation.1` | `surface.default` | `border.subtle` | none | 1 | Main panes, inline cards |
| `elevation.2` | `surface.raised` | `border.default` | none | 2 | Context cards, sticky headers, sidebar |
| `elevation.3` | `surface.elevated` | `border.strong` | none | 3 | Popovers, tooltips, drawer overlays |
| `elevation.4` | `surface.elevated` | `border.strong`/`accent` | `surface.overlay` 74% | 4 | Modals, palette, help |
| `elevation.5` | `surface.raised` | tone border | none | 5 | Toasts above content; never above modal scrim focus |

Terminal elevation is expressed by surface luminance step + border strength +
scrim, never by fake drop shadows. A shadow token (`surface.shadow`) may exist
only for CSS mirror output. Nested elevation >2 within the same pane is a gate
failure (no card-in-card-in-card).

### 2.7 Size, grid, and breakpoint tokens

| Token | Value | Notes |
|---|---|---|
| `size.min_width` / `size.min_height` | 48 / 16 | Below this render centered resize message |
| `size.compact` | 60×20 | Minimum comfortable compact target |
| `size.standard` | 80×24 | Primary acceptance target |
| `size.comfortable` | 100×30 | Default 3-pane layout target |
| `size.wide` | 120×36 / ≥140 | Showcase target; widest layout |
| `size.sidebar` | 26 (20–32) | Expanded sidebar columns |
| `size.rail` | 4 | Collapsed icon rail |
| `size.context` | 34 (28–40) | Right context panel |
| `size.main_min` | 40 | Main pane floor; collapse rail/sidebar/context first |
| `size.pane_min_height` | 8 | Stacked pane minimum |
| `size.touch_target` | full row or ≥3 rows tall | Mouse/click target floor |

Breakpoints: `wide ≥140`, `comfortable 100–139`, `standard 80–99`,
`compact 60–79`, `narrow 48–59`, `too_small <48 cols or <16 rows`.

### 2.8 Density modes

Density changes vertical rhythm, not legibility or token meaning. It is chosen
by `ui.density = comfortable|compact|dense|auto` (default `auto`), plus optional
per-screen override; `auto` picks `comfortable` at ≥100×30, `compact` at 80–99
or <30 rows, `dense` at ≥160 cols with ≥45 rows when the user has enabled it,
else never auto-dense. User explicit choice always wins and persists per user
profile.

| Token | comfortable | compact | dense |
|---|---|---|---|
| Table row height | 1 row + 1 blank separator every 8 rows | 1 row (no blanks) | 1 row, header sticky |
| List/tree row gap | 0 (blank via group headers) | 0 | 0 |
| Card padding | 1 row × 2 cells | 1 row × 1 cell | 0–1 row × 1 cell |
| Section gap | 1 blank row | 1 blank row (0 in dense lists) | 0 blank row + header rule |
| Keyhint labels | full labels + keys | keys + short labels | keys only + `?` |
| Charts | axis labels + legend | axis ticks + compact legend | sparkline/trimmed axis |
| Status bar | state + context + right cluster | state + context | state + trunc context |
| Sidebar | full labels + recent group | labels, no recent | rail by default (labels on hover/focus) |
| Metadata | secondary lines allowed | inline metadata | metadata in detail/drawer only |

Density MUST NOT reduce font/role below `type.caption`, remove focus cues,
truncate error/hint copy, hide required retrieval controls, or collapse the
keyboard hint for Help/Cancel/Quit. Dense mode never targets widths below 100
columns.

### 2.9 Color tier resolution and fallback

Resolution precedence (highest first): explicit `--color=never|16|256|truecolor`
/ session `--no-color` → `NO_COLOR` (any non-empty) → `COLORTERM`/`TERM`
capability probe → terminal profile → `qwan-dark` truecolor default for human
TTY. `FORCE_COLOR` may raise capability (`1`→16, `2`→256, `3`→truecolor) for
tests/CI only. `TERM=dumb`, non-TTY human output, `--plain`/`--json`, and
`CI` without `FORCE_COLOR` select monochrome/plain presentation. ASCII mode is
independent of color tier and resolves from `--ascii`, `QWAN_GLYPH_MODE`,
`LANG`/`LC_*` UTF-8 support, `TERM=dumb|linux`, or `--plain`.

| Tier | Behavior |
|---|---|
| **Truecolor** | Use hex tokens; gradients on allow-listed surfaces only. |
| **256** | Use each token's curated `x256` index; gradients quantized to allowed stops; no dithering. |
| **16** | Use each token's `ansi16`/semantic fallback; gradients solid; bold/reverse/underline carry hierarchy; borders use bold where needed. |
| **Mono** | No color codes at all; bold/reverse/underline + glyphs + words; charts use markers/patterns; selection uses `›` marker and reverse. |

Fallbacks MUST be defined in token data, not computed ad hoc in widgets. If a
custom theme omits a fallback, inherit from its `base` (default `qwan-dark`) and
validate at registration; an invalid theme is rejected as a whole rather than
half-applied. Token-switching (`F2`) must not require layout reflow and must
preserve focus, scroll position, and selection.

### 2.10 Token contract for implementers

```python
@dataclass(frozen=True)
class ColorToken:
    hex: str                      # canonical truecolor
    x256: int                     # 0..255
    ansi16: str                   # named ANSI style / semantic fallback
    contrast_on: tuple[str, ...] = ()  # tokens this may be text on, validated

@dataclass(frozen=True)
class ThemeTokens:
    name: str
    mode: Literal["dark", "light", "high-contrast", "mono"]
    palette: Mapping[str, ColorToken]       # canonical dotted keys
    spacing: Mapping[str, int]              # cells
    radii: Mapping[str, str]
    type_roles: Mapping[str, TypeRole]
    motion_ms: Mapping[str, int]
    glyphs: Mapping[str, str]               # semantic glyph name -> unicode
    gradients: tuple[GradientSpec, ...]
```

Rules: (1) components accept a resolver/theme object, never a raw color;
(2) unknown token lookup fails closed to the theme's `ink.default` and emits a
diagnostic in dev/doctor, never a raw hex; (3) the theme loader rejects missing
required tokens, invalid hex, out-of-range 256 indexes, duplicate names, and
contrast pairs below Section 11 thresholds; (4) token names are part of the
public plugin API major version and follow the naming grammar in §2.1.

---

## 3. Typography, iconography, glyphs, and ASCII fallback

### 3.1 Cell typography rules

- Studio is terminal-native monospace. Hierarchy is conveyed by weight,
  uppercase eyebrows, indentation, spacing rows, surface fill, and alignment.
  No external fonts, italics as sole cue, emoji, or Nerd Font private-use glyphs.
- Every line in a pane MUST be measured in display cells with a width-aware
  function (`unicodedata.east_asian_width`; combining/zero-width marks attach to
  the previous cell; wide cells occupy 2). Layout MUST NOT use `len()` for
  display geometry.
- Prose wraps on word boundaries at `min(pane_width - padding, 100)` cells.
  Identifiers, paths, hashes, and URLs truncate in the middle with `…` and
  expose the full value in the detail pane/help/tooltip; they MUST NOT be
  hard-wrapped mid-token in tables.
- Numbers: right-aligned, tabular, thousands separators in human display
  (`1,240`, `1.24 MiB`), raw numeric precision preserved in JSON. Units are
  `ink.muted` and separated by one space. Fixed-width numeric cells prevent
  jitter under live updates; changing a digit MUST NOT reflow neighboring
  columns.
- Time: elapsed timers `mm:ss` (or `h:mm:ss` ≥1 h), refreshed at 1 Hz while
  running only; wall timestamps ISO-8601 (`2026-12-26T14:03:08Z`) or explicit
  local with offset. Never display a live clock in chrome. Relative ages show
  `2m ago` and turn into `stale` state when past the freshness threshold.
- Text-entry fields show a visible caret; stream cursors use `▌` (ASCII `|`)
  and stop blinking under reduced motion. Truncation uses `…` (ASCII `...`).
- Key caps render as ` Ctrl-K ` (reverse/raised, one-cell pad) in Unicode and
  `[Ctrl-K]` in ASCII. Arrow names are `↑ ↓ ← →` (ASCII `Up Down Left Right`
  in prose, `^ v` only in compact diagrams), Enter `⏎` (ASCII `Enter`), Esc
  always spelled `Esc`.
- Brand mark is `◆ QWAN` (`* QWAN` ASCII), accent bold. No ASCII-art logos in
  chrome. A single-row accent rule may carry the signal gradient while live.

### 3.2 Semantic glyph table

Glyph semantic names are tokenized (`glyph.<name>`) so ASCII/Unicode/custom
glyph sets switch atomically. Every status glyph MUST be accompanied by a word
in the same visual cell or an adjacent column; a glyph alone is never the
message.

| Semantic name | Unicode (default) | ASCII fallback | Notes |
|---|---|---|---|
| `glyph.brand` | `◆` | `*` | Brand/signal |
| `glyph.success` | `✓` | `+` | Always with `ok`/`passed`/`done` |
| `glyph.error` | `✕` | `x` | Always with `error[CODE]`/`failed` |
| `glyph.warning` | `▲` or `!` | `!` | `!` preferred in dense tables |
| `glyph.info` | `i` | `i` | Badge/callout |
| `glyph.running` | `●` | `*` | Static when reduced motion; no blink |
| `glyph.queued` | `○` | `o` | Pending/queued |
| `glyph.idle` | `•` | `.` | Idle/neutral |
| `glyph.cancelled` | `⊘` or `–` | `-` | Use `-` in tables |
| `glyph.selected` | `›` and left bar `▌` | `>` | Selection row marker |
| `glyph.collapsed` | `▸` | `>` | Tree twisty |
| `glyph.expanded` | `▾` | `v` | Tree twisty |
| `glyph.chevron` | `›` | `>` | Breadcrumb separator |
| `glyph.tree_branch` | `├─ └─ │` | `|-- \-- |` | Trees only |
| `glyph.spinner` | `⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏` | `|/-\` | Static `…`/`...` reduced motion |
| `glyph.arrow_up` | `↑` | `^` | `Up` in prose |
| `glyph.arrow_down` | `↓` | `v` | `Down` in prose |
| `glyph.arrow_left` | `←` | `<` | `Left` in prose |
| `glyph.arrow_right` | `→` | `>` | `Right` in prose |
| `glyph.enter` | `⏎` | `Enter` | Key hints |
| `glyph.bullet` | `•` | `-` | Lists |
| `glyph.ellipsis` | `…` | `...` | Truncation |
| `glyph.prompt` | `›` | `>` | Input caret prefix |
| `glyph.external` | `↗` | `[open]` | External/open |
| `glyph.refresh` | `↻` | `r` | Refresh action |
| `glyph.index` | `◈` | `#` | Index station |
| `glyph.ingest` | `⇣` | `v` | Ingest station |
| `glyph.query` | `⌕` | `?` | Query station |
| `glyph.candidate` | `◇` | `-` | Candidate station |
| `glyph.score` | `▰` | `=` | Score bars (filled `▰`, track `▱`; ASCII `#`/`-`) |
| `glyph.rag` | `✦` | `*` | Grounded answer station |
| `glyph.explain` | `⌘` | `:` | Explain/trace station (use sparingly) |
| `glyph.citation` | `†` | `^` | Citation marker; paired with `[n]` |
| `glyph.stale` | `◷` | `!` | Stale badge, paired with `stale` |
| `glyph.lock` | text `read-only` | text `read-only` | Never a padlock emoji |

For retrieval stations prefer the ASCII-safe `[I]`, `[Q]`, `[C]`, `[R]`, `[E]`
station labels when space is tight or in ASCII mode; glyph and label are chosen
by the widget so both keyboard hints and screen readers get the word.

### 3.3 Iconography

- Studio uses **one-weight line/geometric glyphs** from the table above in the
  sidebar rail, tabs, empty states, and tooltips. Icons are optional decoration
  on text-labeled controls; icon-only controls MUST have an accessible name and
  a tooltip/help description, and the rail MUST expand label on focus/help.
- Icons never encode a status without a word. The same concept uses the same
  glyph across screens (running is always `●`, error always `✕`).
- The retrieval network node shapes are semantic: source `□`/`[S]`, ingest
  `⇣`/`[I]`, chunk `▪`/`[c]`, index `◈`/`[#]`, query `⌕`/`[?]`, candidate
  `◇`/`[C]`, score `▰`/`=`, RAG `✦`/`[R]`, explain `⌂`/`[E]`. Shape and label
  distinguish node types without color.
- No emoji, no country flags, no brand logos other than QWAN's, no decorative
  pictograms.

### 3.4 ASCII and structural fallback

| Unicode structure | ASCII fallback |
|---|---|
| `╭─ Title ─────────╮` | `+-- Title ---------+` |
| `│ content │` | `| content |` |
| `╰─────────────────╯` | `+------------------+` |
| `├──` `└──` tree | `|--` `\--` |
| `━━━━` heavy rule/gradient | `====` |
| `────` light rule | `----` |
| progress `━` filled / `─` track | `#` filled / `-` track, e.g. `[####------] 40%` |
| selected bar `▌` | `>` marker (+ reverse if color) |
| divider `│` | `|` |
| key chip ` Ctrl-K ` | `[Ctrl-K]` |
| active tab underline `^^^` | `^^^` (keep `^` underline in ASCII) |
| spinner braille | `|/-\` then static `...` reduced motion |
| citations `[1]` | `[1]` (unchanged) |

ASCII is selected before any string is laid out: the glyph resolver returns the
ASCII glyph set, then width-aware layout runs. Box widths, column boundaries,
pane splits, and truncation MUST be identical between Unicode and ASCII except
where an ASCII glyph is wider than its Unicode counterpart; in that case the
layout budget accounts for the resolved glyph width. Every screen MUST pass a
"no lost information" check in ASCII+mono.

### 3.5 Fallback selection matrix

| Condition | Color tier | Glyph set | Motion |
|---|---|---|---|
| `--color` explicit | specified | auto/flag | auto/flag |
| `NO_COLOR` set or `--no-color` | mono | auto | unchanged |
| `TERM=dumb`/non-TTY plain | mono | ASCII | reduced |
| `--plain` / `--json` | none | ASCII | none (no UI) |
| `LANG` not UTF-8 or `--ascii` | unchanged | ASCII | unchanged |
| reduced motion flag/env/CI/screen-reader | unchanged | unchanged | 0 ms/static |
| screen-reader mode | unchanged or mono if requested | Unicode if UTF-8, else ASCII | reduced |

Tier and glyph selection are resolved once at startup and re-resolved on
terminal resize/configuration change; widgets never probe env directly.

---

## 4. Layout, responsive behavior, focus, and input parity

### 4.1 Chrome anatomy (top to bottom)

1. **Top bar** — 2 rows at ≥72 cols (brand `◆ QWAN`, workspace/project slug,
   profile chip when active, centered screen title only in single-pane modes,
   right cluster `[Ctrl-K] Commands` and optional theme/density chips) + 1-row
   rule (gradient only while a job/ingest runs on truecolor; else
   `border.subtle`). 1 row without rule at <72 cols. No logo art.
2. **Retrieval spine** — optional 1-row persistent network strip below the
   breadcrumb (or integrated into context panel at narrow widths): station
   labels and live counts, e.g. `INGEST 3 queued · INDEX 1,240 chunks (fresh) ·
   QUERY 4 recent · CANDIDATES 8 · RAG ✓ grounded`. At <100 cols it compresses
   to `◈ index 1,240 · ⌕ query · ◇ 8 · ✦ grounded`; at <72 it collapses into
   the status bar context and is reachable via palette/focus (`r`/`g e`).
   It is mandatory on Home, Retrieval/Query, Chat, Run, and Inspect; optional
   but recommended elsewhere (Section 9 defines the full matrix).
3. **Breadcrumbs** — 1 row at ≥72 cols, `Workspace › Project › Model › Screen`,
   middle-elided, last segment bold; hidden <72.
4. **Body** — sidebar/rail, main pane (may contain tabs + split panes), context
   panel. Panes are separated by 1-cell dividers; content scrolls inside panes.
5. **Key-hint row** — 1 row docked above status bar; hints derived from the
   live keymap, most useful 3–5 actions, never wrapping; hidden in modals
   (modal footer replaces it). At <72 only `? help` and `Ctrl-K commands`,
   or the current modal's cancel/confirm keys.
6. **Status bar** — 1 row docked bottom: left state glyph+word (`● running`,
   `✓ ready`, `! warning`, `✕ error`, `○ idle`, `… loading`, `- cancelled`),
   context summary (e.g. `index 1,240 chunks · query 42 ms`), transient
   messages (4 s, errors sticky until resolved), right cluster profile/theme
   and `? help · Ctrl-K`; drop order: theme → profile → help label → context
   detail; never drop state word or Ctrl-K. No live clock. Elapsed timers 1 Hz
   while running only.

All screen layout is computed by a pure layout function from
`(cols, rows, breakpoint, density, sidebar_state, context_state, pane_state)`;
renderers consume the geometry. Widgets MUST NOT perform ad hoc absolute
positioning outside their allocated rectangle. Overlays are positioned by the
overlay layer, not by child widgets.

### 4.2 Responsive layout rules

| Breakpoint | Width / height | Sidebar | Context panel | Main | Retrieval spine | Chrome |
|---|---|---|---|---|---|---|
| **Wide** | ≥140 cols | Expanded 26 (20–32), resizable; collapsed rail 4 retained | Docked 34 (28–40), resizable | ≥40, remaining | Full station labels + counts | All chrome; 2-cell gutter |
| **Comfortable** | 100–139 | Expanded 26 unless user collapsed | Docked 34 if width ≥110 and main stays ≥40, else overlay | ≥40 | Full until <120, then compact labels | All chrome; 2-cell gutter |
| **Standard** | 80–99 | Expanded ≤26 (or rail if user collapsed) | Overlay drawer (not docked); first to collapse | ≥40 | Compact counts | 1-cell gutter, tabs visible, hints full |
| **Compact** | 60–79 | Icon rail 4 (labels on focus/tooltip/palette) | Overlay only | ≥40 | Compressed into status/context or hidden (available via palette) | 1-cell gutter, breadcrumbs hidden, hints ≥ `? help` + palette |
| **Narrow** | 48–59 | Hidden; palette/sidebar overlay via `Ctrl-B` | Overlay only | full width | Represented by status context chip only; full view via palette | Full-bleed, title + status; key hints collapse |
| **Too small** | <48 cols or <16 rows | Hidden | Hidden | Centered `Terminal too small (W×H). Resize to at least 48×16.` | Hidden | No broken chrome; resize message only |

Collapse order as width shrinks: (1) context panel → overlay, (2) sidebar →
rail, (3) breadcrumbs hidden, (4) sidebar hidden, (5) retrieval spine
compressed then moved to status/palette, (6) gutter 2→1→0, (7) top-bar rule
removed at <72, (8) key hints reduced. The **primary task pane never collapses
or hides**; secondary panes become drawers/tabs. On width increase, reverse
order restores persisted user state, not forced defaults. Height shrinks:
stacked panes collapse below 8 rows in reverse priority order (secondary log →
checkpoints → context; primary run/query/table stays); retrieval spine
drops first, then breadcrumbs, then key hints (keep status row). Resize never
drops focus, discards input, or closes a modal; if the focused pane collapses,
focus moves to the primary pane's first focusable widget or header and the
persisted focus target is remembered for re-expand.

### 4.3 Screen layout templates

| Screen | Primary pane | Secondary panes | Context panel content | Minimum content retained at narrow |
|---|---|---|---|---|
| **Home / Workspace** | Retrieval network hero + next actions | Project card, pipeline/activity card | Selected station detail / index health | Hero headline + primary action + status |
| **Retrieval / Query** (new) | Query composer/result answer | Candidates table, score breakdown, explain trace | Selected candidate document/citation | Answer + top candidate + rerun |
| **Ingest / Corpus** (new or Retrieval tab) | Ingest queue / source list | Corpus stats + chunk preview | Source config/errors/retry | Queue state + add source |
| **Index** (Retrieval tab/Inspect) | Index health + sections | Document/chunk browser | Index build log/rebuild controls | Health + rebuild |
| **Compiler** | Pipeline stages + diagnostics | Spec/source summary, build log | Selected diagnostic | Stage status + error lead |
| **Train** | Run summary/metrics + loss chart | Checkpoints, logs, config | Selected metric/checkpoint detail | Run status + cancel |
| **Inspect / Explorer** | Area tabs (Overview, Sections, Tensors, Graph, Tokenizer, Index) + table/tree | Detail pane | Selection actions/preview | Area label + table + detail drawer |
| **Graph** | Node/edge canvas | Node inspector + edge list | Selected node properties | Node list + inspector drawer |
| **Run** | Prompt composer + output stream | Parameters/model summary | Retrieval context/citations | Composer + output |
| **Chat** | Conversation stream + composer | Session list (collapses to header <100) | Retrieval/citations/grounding | Conversation + composer |
| **Doctor** | Checks list/table | Detail + safe fix | Check evidence/hint | Check summary + retry |
| **Settings** | Section/group tree + search | Knob result list + detail | Impact/layers/live preview | Search + knob detail |
| **Plugins** | Plugin list + trust state | Detail/permissions | Manifest/digest/actions | List + detail drawer |
| **Onboarding** | Step card (narrow single column) | Step rail / preview | Contextual help, presets | Current step + primary action |

Every screen declares its panes, collapse priorities, default split ratio,
minimum sizes, persistence key, focus order, key hints, and retrieval spine
mode in its `ViewSpec`/layout metadata. Screen implementations MUST NOT
hardcode widths that bypass the layout plan.

### 4.4 Split panes

- Dividers are 1 cell (`border.subtle`, focused/hovered/dragged `accent`),
  full-height/full-width between adjacent panes. Horizontal splits (stacked
  rows) use a 1-row `─` divider; vertical splits use `│`/`|`.
- Every split is declarative: `SplitPane` children with weights, min width/row
  constraints, collapse policy, persistence key. The layout engine allocates
  integer cells using largest-remainder rounding; no child may drop below its
  min (sidebar 20, context 28, main 40; stacked panes ≥8 rows) — instead the
  lowest-priority pane collapses to a tab/rail/overlay.
- Resize by keyboard: focus divider via `Tab`/`Shift-Tab` or palette
  `Pane: Focus divider`, then `←/→` or `↑/↓` moves the divider 2 cells (Shift
  = 8 cells), `Home/End` snaps to min/max, `Enter` toggles collapse when
  collapsible, `Esc` returns focus to the pane. Resize by mouse: hover shows
  resize cursor/border accent; drag moves live and commits on release;
  double-click resets to the screen's default ratio; minimums enforced during
  drag. A divider is a focusable control with `aria_label` ("Resize sidebar,
  width 26 cells, range 20 to 32") and announces new width/collapse changes.
- Split ratios, collapsed state, and active pane persist per screen/user
  profile (with `--no-state` disabling persistence). Resizing never drops
  focus; if a focused child collapses, focus moves to the pane header/expand
  affordance, and restoring re-focuses the remembered child if still present.
- Nested split panes are allowed at most depth 2 (main split into primary +
  secondary; secondary may stack two panes). No three-level nested boxes.
- Scrolling: only the focused pane scrolls with PageUp/PageDown/Space; wheel
  scrolls the pane under the pointer (unless `ui.mouse=false`). Scrollbars show
  position and support thumb drag/track page; content never traps both axes
  without keyboard escape. Each pane preserves independent scroll offset.

### 4.5 Focus model

- **One focus owner** at a time. Focus stack, highest first: `modal` (scrim
  overlay, palette, help, notifications, confirm, input, onboarding overlay) →
  `search/filter bar` → `active widget` → `pane` → `region`. Only the top owner
  receives key input; background updates may change data/toasts but never steal
  focus or open a modal.
- **Regions** per screen in tab order: Topbar (palette trigger; only
  controls that exist) → Retrieval spine (when interactive; station nodes
  focusable by Left/Right, Enter opens station) → Sidebar → Primary pane →
  Secondary pane(s) in layout order → Context panel (if visible) →
  Key-hints/status (not focusable). `Tab`/`Shift-Tab` traverse focusable
  widgets screen-wide in that order and wrap; `F6`/`Shift-F6` jump region to
  region with per-region focus memory. Within multi-widget panes, `Tab` cycles
  pane controls then exits to the next pane/region.
- **Focus-visible**: every focused control renders `focus.ring` (1-cell border
  or underline) plus a non-color cue (bold label and/or `▸` marker); pure
  color change is insufficient. `focus.ring` MUST be visible on selected rows
  and active button fills. Focus indication MUST NOT be removed.
- **Click focus**: clicking a pane focuses it and the clicked widget/row;
  clicking empty pane background focuses the pane's primary list/table/header,
  never nothing. Hover never moves focus (except palette rows, where hover sets
  selection by spec).
- **Modal trap**: opening a modal saves the exact focus owner; Tab/Down/Up
  wrap inside; mouse and keys outside the modal (including scrim) are blocked
  for confirm/input and cancel palette/help/notifications; closing restores the
  saved focus owner if mounted, else the owning pane's first focusable control,
  else main. Destructive confirm defaults focus to Cancel.
- **Screen switch**: saves focus + selections + scroll per screen; returning
  restores them if the item still exists, else nearest surviving row, else
  pane header. Transient search bars close and pending chords cancel on
  navigation. Navigation is ignored while a modal is open; no modal survives a
  screen switch.
- **Disabled widgets** are skipped by Tab and never retain focus; their help
  text explains why (`disabled: index rebuild in progress`). Read-only widgets
  remain focusable for copying but do not accept edits.
- **Focus when content unmounts**: fall back to nearest sibling, then pane
  header, then main; emit a status change only if the fallback is non-obvious.
- **Vim focus**: focus movement is independent of vim mode; clicking/Tabbing
  into a text field enters Insert; leaving to a non-text widget returns to
  Normal (ending Visual). Focus ring/selection remain visible in every mode.

### 4.6 Keyboard model and default/vim parity

Studio follows `docs/spec/cli-keybinds.md` for key notation, resolution
layers, protected keys, chords, and mode rules; the Studio additions and
clarifications below are normative for Studio.

**Resolution order**: modal scope → text-entry capture (printable/editing keys
go to field; only `Ctrl-K`, `F1`, `Ctrl-Q`, `Ctrl-C`, `Esc` reserved) → screen
scope → mode scope (`default` or `vim.normal`/`vim.visual`; insert is text
entry) → global scope → built-in defaults. `?` opens help outside text inputs;
`: ` opens command palette in command mode outside inputs; `Ctrl-K` is
protected and always opens/toggles the command palette even in text entry and
all vim modes. No action is vim-only; every binding maps to a default-mode key
or palette action.

**Global Studio bindings** (both modes unless noted):

| Action | Keys | Behavior |
|---|---|---|
| Command palette | `Ctrl-K` | Search palette; closes if already open; disabled behind another modal |
| Command mode | `:` | Palette prefixed `:`; literal colon inside inputs |
| Help | `?`, `F1` | `/` focus, `1..5`-style tabs via sidebar; closes and restores focus |
| Quit / close | `Ctrl-Q`, `q` (outside inputs) | Confirm if job/ingest/training active; default Cancel |
| Interrupt/cancel | `Ctrl-C` | Modal → close; running job/ingest/query/generation → graceful cancel (training: checkpoint-and-stop, second press force-terminates); idle → arm quit (`Press Ctrl-C again to quit`, 1.5 s) |
| Cancel/back | `Esc` | Close overlay/search, leave Visual/Insert, return focus from detail to list; never quits |
| Focus next/prev | `Tab` / `Shift-Tab` | Widget focus order |
| Focus region next/prev | `F6` / `Shift-F6` | Region jumps with focus memory |
| Sidebar toggle | `Ctrl-B` | Expand/collapse/hidden overlay; focus moves to main if hidden |
| Context toggle | `Ctrl-\` | Show/hide context panel; overlay at compact |
| Theme cycle | `F2` | Session-only cycle through built-in + trusted themes; toast/status names theme |
| Density cycle | `Ctrl-Y` (new, non-destructive) | Cycle comfortable/compact/dense; status names density; ignored if config-locked; palette `View: Density` also works |
| Notifications | `F8` | History overlay (errors/warnings/toasts) |
| Refresh | `Ctrl-R` | Re-query current screen service; preserves selection/focus; no discard unsaved |
| Redraw | `Ctrl-L` | Repaint only (corruption recovery) |
| Search next/prev | `n` / `N` | When a pane search is active outside input |
| Tabs prev/next | `[` / `]`, `Ctrl-PageUp/Down` | Active tabbed pane only |
| Pane divider focus | palette `Pane: Focus divider` + Tab traversal | Divider focusable; arrows resize (2 cells; Shift 8), Enter collapse |
| Retrieval stations | `g r` etc. / palette | See below; station strip focusable via F6 |

**Screen navigation**: `Alt-1..9` top row digits and `g` chords, plus palette
`Go: <screen>`. Studio maps `Alt-1` Home, `Alt-2` Compiler, `Alt-3` Train,
`Alt-4` Inspect, `Alt-5` Run, `Alt-6` Chat, `Alt-7` Plugins, `Alt-8` Retrieval,
`Alt-9` Settings, plus `g d` Doctor, `g i` Ingest, `g q` Query, `g x` Index
(available from palette where Alt digits are intercepted). `g` is a chord
prefix in both modes with 800 ms timeout, cancel on Esc, invalid second key
does not execute. `g g` = Home in default; `list.top` in vim Normal. Studio
extends `[keys.screens.<screen>]` names with `home`, `compiler`, `train`,
`inspect`, `run`, `chat`, `plugins`, `doctor`, `retrieval`, `ingest`, `index`,
`settings` (validated through the same keymap schema).

**Default mode (non-vim)**: arrows/PageUp/PageDown/Home/End move lists/tables;
Enter activates; Space toggles selection/checkbox; Left/Right collapse/expand
trees; `/` opens pane search; Esc clears/returns focus; Tab focuses tabs/buttons;
text fields use standard line editing (`Ctrl-A/E/U/W`, arrows, Home/End); split
dividers resize with arrows; `j/k/h/l` are NOT bound in default mode.

**Vim mode** (`ui.keymap=vim`/`QWAN_KEYMAP=vim`, session-fixed): Normal mode
`j/k` move, `h/l` tree collapse/expand-open, arrows mirror, `Ctrl-D/U` half page,
`Ctrl-F` page down, `gg/G` top/bottom, `0/$` row home/end, `/` search, `n/N`
matches, `v` Visual, `Space` selection, `y` copy selected rows to internal
clipboard, `Enter`/`l` open, `i/a` enter nearest input, `:` command palette,
`q` quit-or-close, Esc cancel. `Ctrl-B` remains sidebar toggle (documented
conflict; page-up via `PageUp`/`Ctrl-U`/palette). Insert mode is auto-entered on
text focus, shows an `INSERT` status badge, and Esc returns to Normal preserving
field focus. Visual mode supports range extension and copy only — no destructive
verbs (`d`, `x`, `dd`, `D`, `c`, `C`, `p`, `P`, undo/macros/marks/counts are
intentionally unbound; `Ctrl-R` is refresh, not redo). Copying uses the internal
clipboard with a toast (`Copied N rows`); terminal-native selection remains
available with Shift+drag.

**Default-mode fallback for every vim binding**: `j/k`→`↓/↑`, `h/l`→`←/→`,
`gg/G`→`Home/End`, half-page→`PageDown/PageUp`, `/`→`/`, `n/N`→`n/N`, Visual
copy→`Space` selection + palette `Copy: Selected rows`, `i/a`→Tab/click field,
`:`→`:`/`Ctrl-K`, open→Enter, quit→`q`/`Ctrl-Q`. Help and key hints are
computed from the effective keymap and never hardcode labels that contradict a
remap.

### 4.7 Mouse model (parity with keyboard)

Mouse capture is on by default when the terminal supports it and
`ui.mouse=true`; `ui.mouse=false` ignores all mouse events and leaves
keyboard/palette fully complete and terminal-native selection intact.

| Event | Target | Behavior (keyboard-equivalent in parentheses) |
|---|---|---|
| Left click | Button/checkbox/switch/tab/link/strip station | Focus + activate/toggle exactly like Enter/Space on that control |
| Left click | Row/list/tree item | Focus region/widget + select row; does not navigate or destroy (arrows) |
| Double-click (≤400 ms) | Row/tree item | Activate primary action like Enter; tree twisty single-click toggles expand only |
| Left click | Tree twisty | Toggle expand/collapse |
| Left click + drag | Split divider | Live resize adjacent panes; release commits; double-click resets default; min sizes enforced (divider arrows) |
| Left click + drag | Scrollbar thumb/track | Drag thumb / page toward click; keyboard PageUp/Down equivalent |
| Wheel (1 notch = 3 rows) | Pane under pointer | Scroll hovered pane without moving focus from text input; outside panes scrolls active pane |
| Hover | Any interactive control/row | Visual hover state only; never mutates data, opens menus, or steals focus; palette rows are the documented exception (hover selects row for fast click) |
| Left click | Palette result | Select + run, close palette, restore/forward focus per command |
| Left click | Toast | Trigger action if present; otherwise dismiss info/success (not errors unless explicit dismiss) |
| Left click | Scrim outside modal | Cancel for palette/help/notifications; ignored for confirm/input |
| Left click | Modal button | Focus + activate; destructive button still requires its own deliberate click |
| Right/middle/back/forward click | Anywhere | Unbound/ignored in v1 (never conflicts with terminal paste or context menus) |
| Shift+drag | Anywhere | Pass to terminal native selection where supported; internal copy via keys/palette |
| Drag on data rows | Tables/lists | Not range-select in v1; selection uses Space/vim `v`/Shift+click where explicitly supported, avoiding scrollbar conflict |

Every pointer action MUST have a keyboard route and palette entry. Hover-only
tooltips are supplementary: appear after 500 ms near a control without covering
its focus ring, never contain sole instructions, and never open for disabled
controls without explaining the disabled reason. Click targets are the full
row/control (at least 3 cells tall for standalone buttons); no tiny 1-cell hit
areas. Mouse events are blocked outside an open modal.

### 4.8 Studio screen shortcuts (defaults, derived into hints/help)

| Screen/context | Keys (default; vim Normal where different noted) | Action |
|---|---|---|
| Retrieval / Query | `/` focus query, `Ctrl-Enter` run query (also `Enter` in single-line query), `e` explain selected candidate, `c` toggle citations, `o` open source doc, `r` rerun, `d` toggle debug scores | Query/explain/citation controls (vim: same keys outside text; `/` opens query) |
| Ingest | `a` add source, `p` pause/resume queue, `Enter` inspect item, `x` cancel selected queued item (with confirm if destructive), `r` retry failed | Queue controls; destructive always confirmed |
| Index | `b` rebuild index (confirm), `v` verify integrity, `s` toggle stale-only filter, `/` filter | Index controls |
| Train | `Ctrl-C` checkpoint-and-stop, `l` focus logs, `c` focus checkpoints, `Tab` panes | Matches existing Train spec |
| Doctor | `Ctrl-R`/`r` recheck, `p` toggle watch, `f` safe fix (confirm if mutation), `/` filter | Matches Doctor spec |
| Settings | `/` search, `Enter` edit/select, `s` save, `d` diff, `u` revert, `Tab` panes, `Esc` discard guard | Unsaved-change guard mandatory |
| Plugins | `Enter` detail, `e` enable/disable (confirm), `d` doctor/recheck, `/` filter | Trust/digest confirmations |
| Any table | `s` sort cycle (where columns sortable), `f` filter, `Space` select, `y` copy (vim) / palette copy | Sort/filter indicated in headers |
| Any pane | `Ctrl-R` refresh, `Ctrl-L` redraw, `F6` region | Global |

Conflicts between a screen key and text entry always resolve to text entry;
screen hints reflect this. Every screen-specific action MUST also be a palette
command with a stable action id and appear in help. Destructive screen actions
(cancel queued ingest, delete plugin, reset index, discard changes) always use
a confirm modal defaulting to Cancel, except where a documented non-destructive
toggle is reversible with undo/toast.

---

## 5. Widget inventory and required states (A08 contract)

### 5.1 Widget contract

Every A08 widget is a reusable, view-agnostic unit that consumes semantic tokens
and typed props, never reads config files, spawns processes, or calls backends
directly. Views pass data and callbacks. Each widget MUST expose:

```python
class WidgetState(str, Enum):
    DEFAULT="default"; HOVER="hover"; FOCUS="focus"; ACTIVE="active"
    SELECTED="selected"; DISABLED="disabled"; LOADING="loading"
    ERROR="error"; EMPTY="empty"; READONLY="readonly"; STALE="stale"

@dataclass(frozen=True)
class WidgetSpec:
    id: str                          # stable kebab id, e.g. "retrieval.candidate-table"
    role: str                        # "button" | "table" | "dialog" | ...
    label: str                       # visible/accessible name
    description: str                 # accessible summary/what it shows
    states: frozenset[WidgetState]   # states this widget supports
    keyboard: tuple[KeyBinding, ...]
    mouse: tuple[MouseBinding, ...]
    actions: tuple[ActionSpec, ...]  # palette/command parity
    tokens: tuple[str, ...]          # semantic tokens consumed (no raw values)

class StudioWidget(Protocol):
    def apply_theme(self, theme: ThemeTokens, tier: ColorTier, glyphs: GlyphSet) -> None: ...
    def set_state(self, state: WidgetState, *, reason: str | None = None) -> None: ...
    def accessible_summary(self) -> str: ...  # never color-only; includes counts/state words
    def on_view_enter(self) -> None: ...
    def on_view_leave(self) -> None: ...
```

Rules: (1) **No literal colors/glyphs** outside theme/glyph modules; (2) all
interactive widgets implement `DEFAULT/HOVER/FOCUS/ACTIVE/DISABLED` (plus
`READONLY` for inputs, `LOADING/ERROR/EMPTY` where data-backed) and expose a
visible or accessible state change for each; (3) every pointer binding has a
keyboard binding or palette action; (4) disabled widgets are skipped by Tab and
never focusable; (5) widgets clip safely at any allocated rectangle, including
width 0/height 0 (render nothing, no crash); (6) data updates preserve focus,
selection, and scroll unless the selected item disappeared; (7) errors are
contained to the widget pane with details logged, never raised into the shell;
(8) all user-facing labels use sentence case and all durations/counts format
deterministically; (9) widget chrome colors are never the only carrier of
selection/error/focus; (10) `Textual` imports stay lazy inside optional UI
modules so core view-model/widget sources remain importable without Textual or
Rich and tests can assert state without a terminal.

State requirement codes used below:
**D**=default · **H**=hover · **F**=focus-visible · **A**=active/selected ·
**P**=pressed/flash · **X**=disabled · **L**=loading · **E**=error ·
**M**=empty · **R**=read-only · **S**=stale. A widget listed with a code MUST
render a distinct, documented visual + accessible form for that state;
"hover" may be a no-op only where explicitly marked "—".

### 5.2 Shell, navigation, and overlay widgets

| Widget (A08 id) | Required states | Contract highlights |
|---|---|---|
| **WorkspaceFrame** (`shell.workspace-frame`) | D, F, L, E, M | Owns layout regions, focus ring routing, resize floor, skeleton shell while loading, contained fatal-error panel, no-project empty state. Never blocks input during motion. |
| **TopBar** (`shell.top-bar`) | D, H, F, A, X, L, S | Brand/project/profile/commands; rule gradient only live truecolor; `running`/`stale`/`offline` states; commands trigger focusable; X hides unavailable controls; L shows live job indicator. |
| **RetrievalSpine** (`shell.retrieval-spine`) | D, H, F, A, X, L, E, M, S | Station strip with ingest/index/query/candidates/RAG/explain nodes; current station A; F per-node + Enter; X when a stage is unavailable (label `disabled`); L active ingest/index; E failed stage with `!`; M `No index yet`; S stale badge + age. Must degrade to compact/status chip at narrow widths. |
| **Sidebar** (`shell.sidebar`) | D, H, F, A, X, M | Nav groups, recent list, footer health; A row `accent.soft` + `▌` bar + bold; F ring; X unavailable item omitted or explained; M no recents/no project guidance; keyboard Up/Down/Home/End/Enter; collapsed rail variant shares states. |
| **IconRail** (`shell.icon-rail`) | D, H, F, A, X, L | 4-cell rail; labels on focus/tooltip/help; running badge dot + count; F expands label; L spinner replaces icon for bootstrapping view. |
| **Breadcrumbs** (`shell.breadcrumbs`) | D, H, F, A, X, M | Segments, last bold; H/F only if clickable (optional); A current; X overlong segments truncated middle; M omitted; hidden <72 handled by layout not widget error. |
| **TabBar** (`shell.tab-bar`) | D, H, F, A, X, L, E, M | Active underline + bold; F ring; badges counts; error `!` before label; L spinner while tab data loads; M no tabs hidden; overflow `‹ ›` with counts; keyboard Left/Right/Enter, `[`/`]`. |
| **SplitPane** (`shell.split-pane`) | D, H, F, A, X, L, E | Children + divider; divider H/F/A (drag/resize) visible; F divider keyboard arrows; X min-size lock (explains reason); L child skeleton only in loading child; E contained child error; preserves focus across resize. |
| **PaneHeader** (`shell.pane-header`) | D, H, F, A, X, L, E, S | Title/eyebrow/actions; F ring on header actions; X disabled action explains; L inline spinner without blanking; E `!` diagnostic count; S stale timestamp; text buttons `[Open]`/ghost `…`. |
| **ContextPanel** (`shell.context-panel`) | D, H, F, A, X, L, E, M, S | Key-value detail, actions; empty state when nothing selected; loading skeleton only within panel; stale badge; overlay variant traps focus as popover/modal when opened at narrow widths. |
| **StatusBar** (`shell.status-bar`) | D, H, F, A, X, L, E, S | State glyph+word, context, transient message, right cluster; error sticky until resolved; L `… loading`; X no right cluster at narrow; never focusable except optional click on state to open notifications (with keyboard F8 route). |
| **KeyHintBar** (`shell.key-hint-bar`) | D, H, F, A, X, L, M | Derived from live keymap; X hides unavailable actions; M renders only `? help`; no wrap; keycap H; F not focusable (hints only); loading never shown (instant). |
| **Divider** (`shell.divider`) | D, H, F, A, X | 1-cell line; H/F/A accent; keyboard resize; X locked (fixed split) shows no resize affordance/help explains. |
| **Scrollbar** (`shell.scrollbar`) | D, H, F, A, X | Thumb/track; H/F brighten; A dragging; X hidden/disabled when content fits. |
| **ModalFrame** (`overlay.modal`) | D, H, F, A, X, L, E | Scrim + centered frame + focus trap; one modal at a time; E error border; L busy action disables confirm; X unavailable action; Esc cancels; focus restored. |
| **ConfirmDialog** (`overlay.confirm`) | D, H, F, A, P, X, L, E | Destructive defaults focus to Cancel; P on activation with busy guard; X while action running; L `Working…`; E inline error with retry/cancel; consequence text required. |
| **InputDialog** (`overlay.input`) | D, H, F, A, X, L, E, M | Label + input + validation error below; E `!` + text (not red border alone); X disables submit with reason; L validation/submit; M placeholder/guidance. |
| **CommandPalette** (`overlay.palette`) | D, H, F, A, X, L, E, M | Input, grouped results (Recent, Screen, Project, Build, Retrieval, Run, Inspect, Plugins, Help), key hints, scope chip; H selects row; F input; A selected row + `▌`; X disabled command shows reason; L local metadata (usually instant, spinner if plugin registry loads); E callback error as toast, palette stays usable; M no matches copy + hint. Virtualized ≥1,000 entries. |
| **HelpOverlay** (`overlay.help`) | D, H, F, A, X, M | Tabs Overview/Navigation/Screen/Commands/Mouse & Keys, live keymap; F filter; M no matches; X unbound actions show palette route. |
| **NotificationCenter** (`overlay.notifications`) | D, H, F, A, X, M | History list with timestamps, severity glyph+word, dismiss/clear; F selection; M "No notifications"; errors distinguishable from info without color. |
| **ToastStack / Toast** (`overlay.toast`) | D, H, F, A, X, L, E, S | Stack max 4, newest top; E sticky until dismissed, no auto-vanish; L progress update in place; S warning dwell; H pauses? (dwell pauses while modal open, not hover); A action hint; keyboard reach via F8/palette; no focus steal. |
| **Tooltip / Popover** (`overlay.tooltip`) | D, H, F, X, E | Appears after 500 ms; never covers focused control; dismiss on Esc/move/click-away; X absent for disabled unless reason; E never used for errors (use banner/panel); not focus-trapping. |
| **OnboardingStepper** (`onboarding.stepper`) | D, H, F, A, X, L, E | Step rail with visited/current/upcoming, Back disabled after creation, Next busy L, validation E inline, X skip when not allowed; keyboard Back/Next/skip/help. |

### 5.3 Input and action widgets

| Widget (A08 id) | Required states | Contract highlights |
|---|---|---|
| **Button** (`input.button`) | D, H, F, A, P, X, L, E | Label + optional icon; primary/secondary/ghost/danger variants; P pressed fill; X explains why; L replaces label with `Working…` + static spinner under reduced motion; E triggers error banner/dialog, not color-only border; Enter/Space activate; click parity. |
| **IconButton** (`input.icon-button`) | D, H, F, A, P, X, L | Mandatory accessible name + tooltip; ≥3-cell hit target; same semantics as Button. |
| **ToggleSwitch** (`input.toggle`) | D, H, F, A, P, X, L, E, R | On/off text (`on`/`off`) + glyph, never color alone; Space toggles; R shows read-only; E validation message; L pending apply with revert on failure. |
| **Checkbox** (`input.checkbox`) | D, H, F, A, P, X, L, E, R | `[x]`/`[ ]` (`✓` optional) + label; Space toggles; indeterminate state for partial selection (A + `-`); X skips Tab. |
| **RadioGroup** (`input.radio-group`) | D, H, F, A, X, L, E | Arrow-key roving tabindex; selected marker `◉`/`○` (ASCII `(*)`/`( )`) + bold label; fieldset label/description. |
| **SegmentedControl** (`input.segmented`) | D, H, F, A, P, X, L | Active segment filled + bold + `^`/underline in ASCII; Left/Right moves; X segment disabled with reason. |
| **Select / Dropdown** (`input.select`) | D, H, F, A, X, L, E, M, R | Shows current value and chevron `▾`; opens searchable list popover; E invalid selection reason; M "No options"; keyboard type-ahead/Enter/Esc; click parity. |
| **TextInput** (`input.text`) | D, H, F, A, X, L, E, R | Single-line; label above, placeholder muted, helper text, error below; cursor visible; R copyable not editable; L pending validation indicator; E `!` + message; Esc leaves field; protected globals pass through. |
| **TextArea / Composer** (`input.textarea`) | D, H, F, A, X, L, E, R | Multi-line/chat composer; `Enter` contract per field (chat sends, Shift-Enter newline), hint states it; grows to max rows then scrolls; E submission error without losing draft; L shows sending with cancel route; R transcript view. |
| **SearchField** (`input.search`) | D, H, F, A, X, L, E, M | `/` focus; clear `×` with keyboard (`Ctrl-U`/Esc); result count; L debounce spinner; E query syntax hint; M `No matches for "…"` + filter reset hint; Esc clears/returns focus. |
| **NumberInput / Stepper** (`input.number`) | D, H, F, A, P, X, L, E, R | `− value +` or text; bounds/step/unit shown; invalid E inline; X at bound; keyboard Up/Down step, Shift×10; R muted. |
| **Slider** (`input.slider`) | D, H, F, A, P, X, L, E, R | Value text + track; Left/Right/Home/End; E out-of-range/constraint message; R no handle interaction. |
| **PathPicker / FilePicker** (`input.path`) | D, H, F, A, X, L, E, M, R | Path text + browse action; validates existence/type; E permission/missing with hint; M directory empty; L scanning with cancel; never web/cloud upload copy; local-only paths. |
| **KeybindingRecorder** (`input.key-recorder`) | D, H, F, A, P, X, L, E | Records canonical chord; conflict E with conflicting action and replace/cancel; protected-key X explains cannot rebind; Esc cancels recording; L waiting-for-key state `Press keys…`. |
| **TagChips / FilterChips** (`input.chips`) | D, H, F, A, P, X, M | Removable `×` with Delete/Backspace; toggle filters A; M no active filters; overflow `+N`; accessible "Filter: status = running, remove". |
| **TrustCard / PermissionList** (`input.trust-card`) | D, H, F, A, X, L, E, R | Plugin/ingest permissions with explicit grant list; R digest/version; E digest mismatch; A selection of scope; no hidden acceptance; explicit confirm for grants. |

### 5.4 Data display widgets

| Widget (A08 id) | Required states | Contract highlights |
|---|---|---|
| **DataTable** (`data.table`) | H, F, A, P, X, L, E, M, S | Virtualized rows; sticky header; sortable columns with `▲/▼` indicator; H row; F row ring; A/selected row `▌` + fill; X unavailable row (dim + reason via detail); L skeleton rows only on first load, refresh keeps content; E row-level `!` + detail; M column-aware empty state; S stale badge; copy row/selected; numeric right-align; horizontal scroll with `0/$` + ellipsis. |
| **VirtualList / ListView** (`data.list`) | H, F, A, X, L, E, M, S | Row selection, multi-select Space, grouped headers, overflow counts; same state treatment as table; selected item preserved across refresh where id survives. |
| **TreeView** (`data.tree`) | H, F, A, X, L, E, M, S | Expanded/collapsed twisties `▾/▸`; F row; A selection; X disabled nodes skipped; L lazy-loading children spinner; E failed load inline `!` + retry; M empty branch guidance; full branch keys `├─/└─` only. |
| **KeyValue / PropertyList** (`data.key-value`) | H, F, A, X, L, E, M, S, R | Label/value rows aligned; copy value action; E missing value `— (unavailable)` with reason; L skeleton values; R read-only obvious; long values truncate middle with detail. |
| **CodeBlock / JSONViewer** (`data.code`) | H, F, A, X, L, E, M, R | Line numbers optional, syntax tokens, copy button with success toast, wrap toggle; E invalid JSON with line/col; L streaming content; R selection/copy only; M "No content"; long lines horizontal scroll or wrap indicator. |
| **DiffView** (`data.diff`) | H, F, A, X, L, E, M | Added `+`/removed `-` line prefixes and dim colors; E parse/unsupported diff; M identical copy; collapse unchanged hunks; readonly by default. |
| **LogStream** (`data.logs`) | H, F, A, X, L, E, M, S | Monospace lines with timestamps/level glyph+word; follow-tail toggle clearly indicated (pauses on user scroll, never steals reading position); F pane; E error lines marked; L live tail; M "No log output yet"; filter `/`; copy; bounded buffer indicator. |
| **ActivityFeed / Timeline** (`data.activity`) | H, F, A, X, L, E, M, S | Chronological entries with glyph+verb+object+time; A selecting marks detail; M "No activity yet"; L pending entry; E failed entry; S stale/older group. |
| **MetricTile / KPI** (`data.metric`) | D, H, F, A, X, L, E, M, S | Label, big numeric, unit, delta/trend with directional glyph+word, optional sparkline; E failed metric shows `unavailable` + reason; L skeleton; M `—` with explanation; S stale timestamp; never color-only delta. |
| **Badge / StatusPill** (`data.badge`) | D, H, F, A, X, L, E, S | Glyph + word always; tones; X `disabled` explicit; L spinner/word; S `stale`; no color-only; accessible name includes state. |
| **ProgressBar / Meter** (`data.progress`) | D, H, F, A, X, L, E, M, S | Track + fill, label `42%` or `1,240 / 3,000`, optional stage text; indeterminate uses spinner/static `…`; E failed stage `✕`; X paused; reduced motion stage updates; ASCII `[####----] 42%`. |
| **Sparkline** (`data.sparkline`) | D, H, F, A, X, L, E, M, S | Inline trend with marker/last value; M "no data"; E gap markers; requires text summary accessible (`loss 0.84, down 12%`). |
| **LineChart** (`data.line-chart`) | D, H, F, A, X, L, E, M, S | Axes, units, legend with series markers; F crosshair/point selection; A selected point; E missing/failed series labeled; M no series guidance; S stale data; ASCII fallback with markers + labels. |
| **BarChart / Histogram** (`data.bar-chart`) | D, H, F, A, X, L, E, M, S | Bars labeled with value/unit; A selected bar detail; E invalid/empty bins message; M no data; marker patterns in mono; no rainbow. |
| **Heatmap** (`data.heatmap`) | D, H, F, A, X, L, E, M, S | Cell values accessible via H/F detail and text legend scale; never color-only (symbol/density/pattern or bracketed value); M no data; L computing grid. |
| **Gauge** (`data.gauge`) | D, H, F, A, X, L, E, M, S | Numeric value + unit + threshold wording (`ok`, `warning`, `over limit`); E sensor unavailable; never needle-only. |
| **GraphCanvas** (`data.graph`) | D, H, F, A, X, L, E, M, S | Spatial node/edge canvas + list fallback for keyboard/screen reader; H/F/A node; E parse/render error with list fallback; M no nodes guidance; L layout progress; S stale layout; zoom/pan keyboard (`+/-`, arrows), reset, details in inspector. |
| **NodeInspector** (`data.node-inspector`) | D, H, F, A, X, L, E, M | Shows selected node props/edges; actions focus/expand; M "Select a node"; E missing properties; L details; long values scroll. |
| **EmptyState** (`feedback.empty`) | D, F, A, H, L, E | Glyph `○`, title, one-sentence guidance, primary action hint/button; H/F on actions; L variant not shown (use skeletons/loading); E not used (use ErrorPanel). |
| **Skeleton** (`feedback.skeleton`) | D, L, S | Static placeholder rows/shapes only when no prior content; never shimmer under reduced motion; not used for >2 s without a status message; replaced atomically when content arrives; accessible `loading` label. |
| **ErrorPanel** (`feedback.error`) | D, H, F, A, X, E, L, M | `✕ error[CODE]` lead, plain headline, wrapped detail, hint, actions Retry/Copy details/Open logs (Retry L while running, X when non-retryable); contained to pane; traceback in logs not panel; E is its primary state. |
| **Banner / Callout** (`feedback.banner`) | D, H, F, A, X, L, E, S | Info/success/warning/error inline callout with glyph+word; dismiss X only for dismissible; actionable link; S stale notice. |

### 5.5 Neural-retrieval hero widgets

| Widget (A08 id) | Required states | Contract highlights |
|---|---|---|
| **RetrievalNetworkHero** (`retrieval.network-hero`) | D, H, F, A, X, L, E, M, S, R | Large network graph of the retrieval pipeline (source → ingest → chunk → index → query → candidates → score → RAG → explain); H node previews, F/Enter selects station, A current node, X disabled stage labeled, L live activity (optional motion, static under reduced motion), E failed stage `!` + reason, M no index onboarding action, S stale index badge/age; text/list fallback with identical information; full keyboard traversal of stations. |
| **StationNode** (`retrieval.station`) | D, H, F, A, X, L, E, M, S | Semantic shape/glyph + stage label + count/health; F ring + label; A selected; L active spinner/static; E `✕`; M `0` + "not built yet"; S `stale`; accessible name/role includes stage, count, state. |
| **NetworkEdge** (`retrieval.edge`) | D, H, F, A, X, L, E | Directional connector with label when focused (e.g. `8 chunks → index`); A live flow (motion optional); X inactive; E broken/error edge marked `!`; never color-only. |
| **QueryComposer** (`retrieval.query-composer`) | D, H, F, A, P, X, L, E, R | Query input + scope selector (index/corpus/model) + run/cancel; `/` focus, Enter runs (Ctrl-Enter always runs), Esc blurs; X no index (`Build index` CTA); L `Querying…` with cancel; E backend/empty-index error with code; R shows last query in detail views; history accessible via Up/Down or palette. |
| **QueryHistoryList** (`retrieval.query-history`) | D, H, F, A, X, L, E, M, S | Recent queries with timestamp/latency/result count; A selected; M "No queries yet" guidance; S stale index context badge; E failed query marked `✕` with retry; delete/clear with confirm. |
| **CandidateTable** (`retrieval.candidate-table`) | H, F, A, P, X, L, E, M, S | Rank, document/chunk id, score, breakdown sparkbar, source path, evidence state; H previews, F row, A selected opens detail/citation; X filtered-out row reason; L searching skeleton only on first load; E candidate load error with retry; M no candidates with query-fix guidance; S stale index warning; sort by score/rank; copy citation; multi-select for compare. |
| **ScoreBreakdown** (`retrieval.score-breakdown`) | D, H, F, A, X, L, E, M, S | Stacked/segmented bar + table of lexical/semantic/fusion/rerank contributions, raw vs normalized values, weights, and delta; legend labels + patterns; E missing component labeled `unavailable`, not zero-filled silently; M "Select a candidate"; S index/embedding version mismatch warning; accessible numeric summary. |
| **ScoreBar** (`retrieval.score-bar`) | D, H, F, A, X, L, E, M | Inline bar with label, value 0–1/0–100 and component markers; includes text value always; E out-of-range/missing shows `—`; M no score; reduced motion no fill animation. |
| **PipelineTrace** (`retrieval.trace`) | D, H, F, A, X, L, E, M, S | Stage timeline: query normalize → lexical search → semantic search → fusion → rerank → context pack → answer; each stage with duration, in/out counts, parameters, warnings, and expandable raw events; F stage expands, A selected; E failed stage; L running with current stage; M no trace; S trace from old index labeled. |
| **CitationList / CitationCard** (`retrieval.citation`) | D, H, F, A, X, L, E, M, S | Numbered `[n]`, source path + chunk span, snippet, verified badge `✓ cited`; A opens document at span; E citation cannot resolve `✕`; X source removed (still shows stored snippet); M "No citations — answer is ungrounded" warning; S source changed since indexing. |
| **DocumentPreview** (`retrieval.document`) | D, H, F, A, X, L, E, M, R | Source viewer with highlighted cited span, line/chunk numbers, metadata, open-in-editor action; R read-only; L fetch/parse; E missing/binary/unsupported with reason; M empty document. |
| **IngestQueue** (`retrieval.ingest-queue`) | D, H, F, A, P, X, L, E, M, S | Source rows with status (`queued/running/done/failed/skipped`), progress, chunk counts, retries; H/F/A rows; P pause/resume; X cancel disabled while committing; L live progress; E failed item with error + retry; M "Nothing queued" + add-source CTA; S stale source (changed on disk); destructive removal confirmed. |
| **IndexHealthCard** (`retrieval.index-health`) | D, H, F, A, X, L, E, M, S | Index name/version, chunk/doc counts, embedding model, freshness timestamp, size, build status, verify/rebuild controls; E corrupt/verify failed with code + safe action; M no index with build CTA; S stale warning + age; L rebuilding progress; X rebuild disabled when no corpus. |
| **GroundingBadge** (`retrieval.grounding`) | D, H, F, A, X, L, E, M, S | `✓ grounded (3 citations)`, `! partial (1 unsupported)`, `✕ ungrounded`, `… checking`; never color-only; tooltip/detail lists claims; E grounding check failed separately from `ungrounded`. |
| **EvidencePanel** (`retrieval.evidence`) | D, H, F, A, X, L, E, M, S | Per-claim support: claim text, supporting citations, contradiction/unsupported labels, confidence wording ("high/medium/low" not just %), link to source span; E evidence retrieval failed; M no claims. |
| **RetrievalSettingsStrip** (`retrieval.settings-strip`) | D, H, F, A, X, L, E, R, S | Compact current retrieval config summary (top-k, hybrid weights, reranker on/off, embedding model, index path) with "Edit" action; R read-only summary; E invalid config with link; S restart-required badge. |
| **FeedbackControl** (`retrieval.feedback`) | D, H, F, A, P, X, L, E, S | Mark candidate/answer helpful/useful/irrelevant with reason; writes only local adaptation/feedback record, never sent to network; L saving; E failed save with retry; X unavailable in read-only/demo mode; confirms what changed locally. |

### 5.6 Uniform state behavior rules

1. **Loading**: no full-screen blanking on refresh. First load may show
   skeletons (static, no shimmer) or `Loading…` after 150 ms; refresh keeps
   prior content with an inline top-right spinner/static `…`. Any operation
   exceeding 5 s MUST show a progress stage or elapsed time + cancel route;
   exceeding 30 s MUST show a still-working notice with backend log link.
2. **Error**: errors always carry a code (`E_*` or backend code), plain
   headline, consequence, and next action. Inline validation errors appear
   below the field and in a summary if multiple. Error state never replaces
   focusable recovery actions with dead text; Retry only when retryable.
3. **Empty**: distinguish "no data yet" (onboarding action), "no matches"
   (filter reset), "no selection" (pick an item), and "unavailable" (reason).
   Empty state is an invitation to act, never a blank rectangle or sad face.
4. **Disabled**: never focusable; label stays readable; an adjacent/detail
   explanation states why (`disabled: no model selected`). Hover/tooltip may
   show the reason without being the only path.
5. **Stale**: any data derived from an index/model/config snapshot shows age
   and a `stale` marker once beyond its freshness threshold; actions that
   depend on stale data warn before destructive commits (e.g. rebuild).
6. **Selection & focus coexist**: selection is persistent row identity;
   focus is transient keyboard position. A selected row scrolled offscreen
   retains a header count (`1 selected`); focus moving elsewhere does not
   clear selection. Bulk actions act on selection, single actions on focus
   when no selection exists, and the target count is always shown in the
   confirm/action label (`Delete 3 artifacts`).
7. **Optimistic vs confirmed**: UI may show pending edit state distinct from
   saved (`*` dirty, `saving…`, `saved` toast) but MUST NOT claim success
   before the service confirms. Failed saves preserve the user's input.
8. **Widget error containment**: a widget exception is caught at pane
   boundary, logged with component id, replaced by `ErrorPanel` with Retry
   and Copy details; shell chrome and other panes remain interactive.
9. **Determinism**: same props/state/theme/tier/size produce identical
   rendered cells. No timestamps except injected clock, no random ids in
   display, no unordered set iteration in visible lists.
10. **No hidden state**: every actionable widget state (loading/error/empty/
    disabled/stale/read-only) is reachable through explicit props for static
    review and fixture rendering; tests/fixtures can render any state without
    a live backend.

### 5.7 State coverage gate (A49/A50)

Every widget listed in §5.2–5.5 MUST be represented in the widget gallery
fixture in every required state, at 80×24 and 120×36, in `qwan-dark`,
`qwan-light`, `qwan-high-contrast`, and `qwan-mono`, with ASCII counterparts
for structural widgets. The gallery is the canonical visual gate artifact and
must not require network, Textual, or a live project to render. Missing
widget IDs or states are gate failures (see Section 13).

---

## 6. Motion specification

### 6.1 Motion principles

- **Feedback, not decoration.** Motion explains where a surface came from,
  what changed, or that work is live. Nothing moves to look impressive.
- **Interruptible and non-blocking.** Input is processed immediately during
  every transition. `Esc`/`Enter` during an animation takes effect on the
  current frame and reverses from the current state — no waiting for an
  in-flight animation to finish, no queued key delay.
- **60 fps budget, 33 ms text floor.** Studio's animation/repaint scheduler
  targets 60 Hz (16.7 ms frame budget) for visual transitions and focus/drag
  feedback when the terminal and multiplexer keep up. Streaming text, logs,
  and progress coalesce to a 33 ms (30 Hz) floor to bound terminal writes and
  avoid flicker. Progress percentage refreshes at 10 Hz. Idle Studio repaints
  only on events; no continuous background animation keeps the app awake.
- **Degrade, don't stutter.** If more than two frames miss the budget, the
  animator drops to the next simpler step (skip intermediate frames, then
  collapse to instant) for that transition; it never runs a visibly low-fps
  tween. On terminals known to be slow/serial (`TERM=dumb`, CI, SSH heuristic
  opt-in), motion is disabled by default.
- **One thing at a time.** At most two animated regions are in flight
  (e.g. modal + toast); at most one looping indeterminate indicator per pane.
  No parallax, bounce, spring/overshoot, typewriter, random sparkle, or
  full-screen flashing. No animation may obscure text or move the focused
  control under the pointer.
- **Content outranks motion.** Loading text, errors, and cached content remain
  readable during any transition; opacity/dim is never applied to body text.
  State changes (error, success, stale) are immediate and never animated in.

### 6.2 Duration and easing tokens

| Token | ms | Easing | Use |
|---|---|---|---|
| `motion.instant` | 0 (60 ms nominal, collapsed under reduced motion) | none | Focus ring/marker, text change, state color, error/success |
| `motion.fast` | 120 | ease-out | Hover fill (optional), tab underline, tree expand/collapse, chip toggle |
| `motion.base` | 180 | ease-in-out | Sidebar/context/rail slide-resize, drawer reveal |
| `motion.modal_in` | 160 | ease-out (`cubic-bezier(0.16,1,0.3,1)`) | Modal/palette scrim fade + 2-cell upward settle |
| `motion.modal_out` | 100 | ease-in (`cubic-bezier(0.5,0,0.75,0)`) | Modal close; Esc reverses from current frame |
| `motion.palette_in` | 120 | ease-out | Palette open (settle 1 row, scrim) |
| `motion.palette_out` | 60 | ease-in | Palette close |
| `motion.toast_in` | 160 | ease-out | Slide 4 cells from right + fade |
| `motion.toast_out` | 160 | ease-in | Fade/slide out |
| `motion.spinner_frame` | 100 | stepped | Spinner frame cadence (~10 fps) |
| `motion.signal_loop` | 1200 | sinusoidal ease-in-out | Running signal dot/edge, max 3 loops then stop; static under reduced motion |
| `motion.skeleton_sheen` | 900 | linear | Optional single-highlight skeleton sheen, max 2 loops only truecolor non-reduced |
| `motion.toast_dwell_info` | 4000 | — | Info/success dwell (content timing, not motion) |
| `motion.toast_dwell_warning` | 6000 | — | Warning dwell |
| `motion.toast_dwell_error` | ∞ | — | Errors persist until dismissed |

Easing implementation uses precomputed lookup tables for the cubic-bezier
curves sampled at ≤60 Hz; no spring, elastic, or overshoot curves. Reduced
motion maps every duration token to **0 ms** and collapses all transforms to
the final state in one frame; dwell timers are content and still apply.

### 6.3 Frame budget (60 fps)

Per active frame, measured on the reference terminal profile (80×24 and
120×36, truecolor, Textual driver):

| Phase | Budget | Rule |
|---|---|---|
| Input/event handling | ≤2 ms | Priority queue; input events handled before paint |
| State/data diff | ≤2 ms | Only changed widgets re-render; memoize static rows |
| Layout | ≤2 ms | Pure integer cell math, no string measurement outside cached cells |
| Draw/paint | ≤6 ms | Dirty-region updates where supported; avoid full-frame re-render |
| Terminal encode/write | ≤4 ms | Coalesce cell runs; cap bytes per frame (~32 KiB soft budget at 120×36) |
| Headroom | ≥0.7 ms (16.7 total) | Scheduler logs overruns in debug log, never user UI |

Rules: a 60 Hz animation loop is active only while an animation/progress is
running; after completion the scheduler goes idle. Drag-resize re-layout is
throttled to ≤30 fps during pointer movement and commits full layout on
release (input remains responsive). If terminal write backpressure occurs,
drop intermediate visual frames (never input events) and show the newest
state. Full-frame redraws are reserved for resize, theme switch, `Ctrl-L`, or
recovery; theme switch itself paints once with no transition.

### 6.4 Transition specification

| Surface | Enter | Exit | Notes |
|---|---|---|---|
| Modal / confirm / input | 160 ms fade scrim + 2-cell upward settle, ease-out | 100 ms ease-in; Esc instant reverse | No scale; background dimmed only; focus not shown until settled? Focus ring visible from first frame. |
| Command palette | 120 ms ease-out, 1-row settle | 60 ms ease-in | Hover selection instant, no settle animation; Esc instant. |
| Help / notifications | Same as modal; mobile/narrow full-bleed instant | 100 ms | Tabs switch instant or 120 ms underline only. |
| Sidebar expand/collapse | 180 ms ease-in-out width slide; labels clipped, rail icons remain | same | Content reflows once at end for layout stability; no text reflow animation. |
| Context panel / drawer | 180 ms slide over main; scrim 120 ms if overlay | 120 ms | Never resizes main during overlay reveal (avoids reflow thrash). |
| Toast | 160 ms slide 4 cells from right + fade | 160 ms; info/success auto-dismiss; error sticky | Newest on top; max 4; stack shifts 120 ms or instant in compact. |
| Tree expand/collapse | 120 ms height clip | 120 ms | ASCII/reduced motion instant. |
| Tab switch | Content instant; optional 120 ms underline slide | n/a | Content never slides horizontally (labels don't jump under pointer). |
| Focus change | Instant (0 ms after optional 60 ms nominal) | n/a | Ring/underline appears on key/click immediately; no animated focus trails. |
| Hover | 120 ms background ease-out optional in truecolor | 60 ms | Instant in 16-color/ASCII/reduced motion. |
| Progress fill | 100 ms linear per ≤10% change; only when value changed | n/a | Indeterminate uses spinner, not fake increasing progress. |
| Streaming text | Appended as data arrives; coalesce ≤33 ms | n/a | Cursor `▌` static in reduced motion/ASCII; no typewriter effect. |
| Theme switch | Instant full repaint, focus/scroll/selection preserved | n/a | No fade between themes. |
| Onboarding step | 160 ms horizontal/vertical 2-cell settle on Next, Back reverses | n/a | Input not blocked; steps remain keyboard-focusable from first frame. |

### 6.5 Loading, skeleton, and shimmer policy

- **Data-first**: keep previous content visible during refresh; show an inline
  spinner + `Refreshing…`/`Loading…` after 150 ms. Never blank the pane on
  refresh.
- **Skeleton**: only for first load when the final layout shape is known
  (table rows, cards, hero tiles). Skeletons are static dim block glyphs
  (`░`/ASCII `.` or spaces on `surface.inset`) matching final row heights;
  never a moving fake chart. A skeleton may show a single subtle highlight
  sheen only on truecolor, non-reduced-motion, non-screen-reader runs, after
  150 ms of wait, moving once across the block for at most 2 loops (900 ms per
  loop), then becoming static. No shimmer in tables/logs, ASCII, 16-color,
  reduced motion, or when real content is partially available.
- **Spinner**: braille spinner at ~10 fps Unicode; ASCII `|/-\`, then static
  `…` under reduced motion; always paired with a verb/object (`Loading
  tensors…`). Spinner stops when operation ends; replaced by error/success.
- **Skeleton accessibility**: announces `Loading <thing>` via accessible label
  and status; never announces every shimmer frame.
- **Progress**: determinate bars show numeric `%`/counts; indeterminate shows
  spinner, not a fake bar. Reduced motion updates progress on stage change or
  at most every 2 s and any numeric text still updates at ≤1 Hz.
- **Long-running**: after 5 s show elapsed/current stage; after 30 s show
  "Still working" + cancel + logs hint; never silently hang.

### 6.6 Reduced motion

Resolution (any true → reduced): explicit `--no-motion`/`--reduced-motion`,
config `ui.motion=false` / `ui.reduced_motion=true`, env
`QWAN_NO_MOTION=1`/`QWAN_REDUCED_MOTION=1`/`QWAN_REDUCE_MOTION=1`, `TERM=dumb`,
`CI` (unless overridden), screen-reader mode, or OS accessibility hint passed
by launcher. Under reduced motion: every transition duration is 0; no slide,
fade, pulse, shimmer, typewriter, or animated focus; spinners become static
`…`; progress updates on stage change/2 s; live network edges are static
(with a `live` label and last-updated timestamp); cursor blink stops; toast
dwell still applies and errors remain sticky. Toggling reduced motion takes
effect immediately with no restart and no replay of missed animations.

### 6.7 Motion accessibility and verification

- Never flash more than 3 times/second anywhere; no full-screen strobe.
- Motion never conveys the only signal for state (a `running` word and static
  glyph must remain if animations are frozen).
- A49/A50 verify by static review: every declared animation references a
  duration/easing token; no ad-hoc sleeps; reduced-motion paths map to 0 ms;
  frame budget instrumentation exists in debug mode; no infinite loops except
  the bounded signal (max 3) and active spinner (stops on completion).

---

## 7. Theme specification

### 7.1 Built-in themes

Studio ships four built-in themes. `qwan-dark` is the default for human TTY
sessions when no preference is set. All built-ins define every canonical
token in §2.2 with truecolor, 256-color, and 16-color fallbacks; missing-token
inheritance is an error for built-ins.

| Theme | Mode | Intent | Color behavior | Motion/gradients |
|---|---|---|---|---|
| `qwan-dark` | dark | Calm lab default | Deep blue-black surfaces, mint-teal accent, semantic signals, retrieval palette | Gradients allow-listed; motion enabled unless reduced |
| `qwan-light` | light | Daylight paper | Light surfaces, deep teal accent, dark ink, light-specific viz/retrieval values | No gradients; chart series use light-specific colors |
| `qwan-high-contrast` | high-contrast | Low-vision / low-light accessibility | Black canvas/surface, pure white bold text, yellow accent, cyan info, green success, red danger; white borders; focus ring white reverse | No gradients, no animation, no dim styles; 16-color-first |
| `qwan-mono` | mono | No-color terminals / capture | No color at all: bold/reverse/underline + glyphs only | No gradients; markers/patterns for charts; motion honors reduced-motion rules |

Legacy names from earlier Studio iterations MUST normalize as aliases:
`dark`/`midnight`→`qwan-dark`, `light`/`dawn`→`qwan-light`,
`high-contrast`/`contrast`→`qwan-high-contrast`, `mono`/`monochrome`→
`qwan-mono`. Unknown theme keys are rejected (no silent fallback).

### 7.2 `qwan-light` token overrides

Tokens not listed inherit the dark values' structural role with the light
values below (all required tokens must be defined; this table is the canonical
light override set).

| Token | Truecolor | 256 | 16 fallback |
|---|---|---|---|
| `surface.canvas` | `#eef2f6` | 255 | default bg |
| `surface.canvas_alt` | `#e7edf3` | 254 | default bg |
| `surface.default` | `#ffffff` | 231 | default bg |
| `surface.raised` | `#f7f9fc` | 255 | default bg |
| `surface.elevated` | `#ffffff` | 231 | default bg |
| `surface.inset` | `#eef2f7` | 255 | default bg |
| `surface.hover` | `#e6eef8` | 255 | reverse video |
| `surface.active` | `#d7f2ec` | 195 | reverse + marker |
| `surface.selected` | `#cdeae4` | 195 | reverse + marker |
| `surface.overlay` | `#182331` @ 40% | 236 | modal border; default bg |
| `ink.strong` | `#12202f` | 235 | black (30) |
| `ink.default` | `#1e3044` | 235 | black (30) |
| `ink.muted` | `#4f6176` | 240 | bright black (90) |
| `ink.subtle` | `#718197` | 244 | bright black (90) |
| `ink.disabled` | `#8b99aa` | 248 | bright black (90) bold |
| `ink.inverse` | `#ffffff` | 231 | white (97) on green |
| `ink.on_accent` | `#ffffff` | 231 | white (97) on green |
| `border.subtle` | `#dbe4ef` | 254 | bright black (90) |
| `border.default` | `#c5d0dc` | 251 | bright black (90) |
| `border.strong` | `#8fa1b5` | 247 | bright black (90) bold |
| `border.accent` | `#078672` | 29 | green (32) bold |
| `focus.ring` | `#078672` | 29 | green (32) bold |
| `selection.bg` | `#cdeae4` | 195 | reverse + marker |
| `accent.default` | `#078672` | 29 | green (32) bold |
| `accent.hover` | `#0a9a83` | 36 | green (32) bold |
| `accent.pressed` | `#066c5c` | 29 | green (32) |
| `accent.soft` | `#d9efeb` | 194 | reverse video |
| `signal.info` | `#1668c7` | 26 | blue (34) |
| `signal.success` | `#0f8a5f` | 29 | green (32) |
| `signal.warning` | `#a8620a` | 130 | yellow (33) |
| `signal.danger` | `#c72f45` | 161 | red (31) |
| `signal.info_soft` | `#e0efff` | 189 | reverse video |
| `signal.success_soft` | `#dff5e9` | 194 | reverse video |
| `signal.warning_soft` | `#fff1d6` | 230 | reverse video |
| `signal.danger_soft` | `#ffe2e7` | 224 | reverse video |
| `code.bg` | `#f1f5fb` | 255 | default bg |
| `code.text` | `#1c2b3d` | 235 | black (30) |
| `code.muted` | `#6a7c91` | 243 | bright black (90) |
| `code.keyword` | `#8a2a86` | 127 | magenta (35) |
| `code.string` | `#1d6b3a` | 28 | green (32) |
| `code.number` | `#9a5a04` | 130 | yellow (33) |
| `viz.input` / `viz.series3` | `#1b7fd0` | 32 | blue (34) |
| `viz.op` / `viz.series2` | `#6b4fd8` | 62 | magenta (35) |
| `viz.weights` | `#a86b08` | 136 | yellow (33) |
| `viz.attention` | `#c73b74` | 161 | magenta (35) |
| `viz.activation` | `#078672` | 29 | green (32) |
| `viz.output` | `#c2521a` | 166 | red (31) |
| `viz.lexical` | `#1b7fd0` | 32 | blue (34) |
| `viz.semantic` | `#6b4fd8` | 62 | magenta (35) |
| `viz.fusion` | `#078672` | 29 | green (32) |
| `viz.rerank` | `#c73b74` | 161 | magenta (35) |
| `viz.negative` | `#c72f45` | 161 | red (31) |
| `retrieval.source` | `#2a6fa3` | 25 | blue (34) |
| `retrieval.ingest` | `#1668c7` | 26 | blue (34) |
| `retrieval.chunk` | `#4d7ea8` | 67 | blue (34) |
| `retrieval.index` | `#078672` | 29 | green (32) |
| `retrieval.index_stale` | `#a8620a` | 130 | yellow (33) |
| `retrieval.query` | `#12202f` | 235 | black (30) |
| `retrieval.candidate` | `#6b4fd8` | 62 | magenta (35) |
| `retrieval.score` | `#078672` | 29 | green (32) |
| `retrieval.rag` | `#c2521a` | 166 | red (31) |
| `retrieval.citation` | `#0f8a5f` | 29 | green (32) |
| `retrieval.unsupported` | `#c72f45` | 161 | red (31) |
| `retrieval.trace` | `#4f6176` | 240 | bright black (90) |

Gradients are never rendered in light theme; the top-bar rule is solid accent.

### 7.3 `qwan-high-contrast` and `qwan-mono`

**High contrast** (16-color-first, truecolor aliases): canvas/surface
`#000000`, raised/elevated `#0a0a0a`/`#0d0d0d`, text `#ffffff` bold, muted
`#e6e6e6`, subtle `#b8b8b8`, borders `#ffffff` (subtle `#8a8a8a`), accent
`#ffff00`, info `#00ffff`, success `#00ff00`, warning `#ffff00`, danger
`#ff5555`, focus ring `#00ffff` reverse + `▸` marker, selection reverse video
+ `>` marker. No dim styles, no gradients, no animation, no low-contrast tonal
fills (soft fills use `#1a1a1a`/reverse). Status always includes words; charts
use markers and line patterns. Every contrast target in §11 must be ≥7:1 for
body text and ≥4.5:1 for secondary/large text; focus/interactive ≥4.5:1
against adjacent surfaces.

**Mono** (no-color semantics, compatible with `--color=never`/`NO_COLOR`):
zero SGR color codes. Hierarchy uses bold, reverse, underline, and glyphs.
`accent`-equivalent = bold + `▌`/`>`; selected = reverse + marker; error =
bold `✕` + word; status uses `✓ ! ✕ ● ○ •` (ASCII `+ ! x * o .`) plus words.
Charts use markers/line patterns; progress uses `[####----] 42%`. Mono keeps
the same layout as dark/light; theme switch from color to mono never moves
elements.

### 7.4 Custom themes

Custom themes are local-only TOML files; no remote theme download and no
telemetry. Discovery locations (lowest to highest priority for same name):
packaged built-ins (read-only; names reserved), trusted plugin themes
(registered via plugin API and manifest permission `themes`), user themes
`$XDG_CONFIG_HOME/qwan/themes/*.toml`, project themes
`<project>/.qwan/themes/*.toml`. Duplicate names across user/project/plugin:
project overrides user, user overrides plugin; built-in names MUST NOT be
redefined (validation error naming the reserved name). A loaded theme is
validated as a whole; invalid themes are listed as errors in Settings/doctor
and never half-applied.

```toml
schema = "qwan-studio-theme/1"
name = "acme-lab"                 # required, slug ^[a-z0-9][a-z0-9-]{1,39}$
label = "Acme Lab"
mode = "dark"                     # dark | light | high-contrast | mono
base = "qwan-dark"                # required inheritance for omitted tokens
description = "Local team palette"
author = "local"                  # optional free text, never a URL requirement
applies_to = "user"               # informational: user | project | plugin

[palette]
# Every interactive-critical token should be overridden for a complete theme;
# omitted tokens inherit from `base`. Each entry is either a full triple:
"surface.canvas" = { hex = "#0b0d10", x256 = 233, ansi16 = "default" }
"accent.default" = { hex = "#7fd4ff", x256 = 117, ansi16 = "bright_cyan" }
# or a hex string (fallbacks derived from base then validated):
"ink.muted" = "#9fb0c4"

[motion]
# Optional bounded overrides; omitted = base. 0..450 ms; reduced motion still
# collapses to 0 regardless of theme value.
fast = 120
base = 180

[glyphs]
# Optional semantic overrides; must be single-cell or declared-width strings
# with a non-empty ASCII fallback table entry; no Nerd Font private-use glyphs.
brand = "◆"
```

Validation rules (all mandatory): `schema` exact match, unique slug name, mode
valid, `base` must exist and not cycle, `applies_to` informational, token names
must be canonical (unknown token = error with nearest match), `hex` `#rrggbb`
lowercase, `x256` 0..255, `ansi16` from the supported named ANSI set, text on
each used surface meets contrast thresholds in §11, focus/accent distinguish
from danger by hue+luminance+glyph, gradients only on allow-listed surfaces and
valid stop count (2–3), durations within range and non-negative, glyph
overrides ASCII-safe and no private-use/emoji. Theme files >64 KiB are
rejected. Error reporting: `E_THEME_INVALID` with file, token/key, expected vs
actual, and nearest valid name; invalid theme never changes the active theme.

### 7.5 Theme resolution, switching, and persistence

Precedence for the active theme at launch: `--theme NAME` > `QWAN_THEME` >
project config `ui.theme` > user config `ui.theme` > `qwan-dark` (or
`qwan-light` if `ui.theme = "auto"` and the terminal reports light background,
otherwise `qwan-dark`). Persisted Studio shell state MAY remember the last
session theme only as a cache; it MUST NOT override explicit config/env/flag.
An unknown theme name exits with code 3 (`E_CONFIG_INVALID`) naming the
available themes (built-in + trusted plugin/custom) and never silently falls
back.

`F2` cycles built-in + trusted plugin/custom themes for the **session only**
(built-ins in canonical order then custom/plugin alphabetically); a toast/status
names the new theme. It is not persisted to config. To persist, use
`qwan config set ui.theme <name>` or Settings save. Theme switches repaint
immediately with no motion, preserve focus/selection/scroll, and require no
re-layout; widgets consume tokens so no hardcoded color survives the switch.
`--color never`/`NO_COLOR` suppress actual color while keeping the active
theme's glyphs/weights/layout (effectively mono presentation), and `--ascii`
switches glyph set independent of theme.

### 7.6 Live preview

Settings → Appearance and onboarding theme/preset steps MUST provide live
preview before commit:

- **Preview scope**: a representative preview panel (top bar, sidebar row,
  status bar, table row, score bar, error/success/warning toasts, primary
  button, focused input, retrieval hero strip) updates immediately with the
  candidate theme/tier/density. Optionally a "Preview full Studio" mode may
  apply to the whole shell temporarily with a persistent banner `Previewing
  <theme> · Esc to revert · Enter to apply`.
- **No side effects before confirm**: preview never writes config, state,
  plugin trust, or project files. Edits to individual token fields preview in
  the panel; validation errors appear inline and block Apply while previewing
  the last valid state.
- **Commit/Cancel**: explicit `Apply` (or Enter in preview mode) persists to
  the chosen scope through the normal config writer (atomic; reports
  restart-required if any runtime key needs it); `Esc`/`Cancel`/navigating away
  with unsaved changes reverts preview after the standard unsaved-change
  confirm. Preview state is discarded on modal close or crash (never written
  to disk).
- **Accessibility**: preview changes announce the theme name and contrast
  status via status/accessible label; preview respects reduced-motion (no
  transition anyway); preview must render in the current tier fallback table
  so 16-color users see the actual fallback, not a truecolor approximation.
- **Onboarding**: preset/theme choice may preview the shell look in the Ready
  step summary; skipping preview never blocks onboarding. Choosing a theme in
  onboarding writes `ui.theme` to project config only if the user did not pick
  "keep default".

---

## 8. Empty, loading, error, and help standards

### 8.1 Voice and copy rules

Studio's voice is calm, direct, and specific — Anthropic-warm without
cuteness, NVIDIA-precise without jargon dumps. Rules:

- Sentence case for labels, headings, buttons, toasts, and empty states. No
  exclamation marks. No anthropomorphizing the app ("Oops!", "I think…").
- Lead with the **fact**, then the **cause** if known, then the **next action**.
  Active voice, present tense, second person only when instructing
  ("Add a corpus folder to build an index").
- Always name the concrete object: file path, model name, index name, project,
  command. Prefer `index "notes"` over `the index`.
- Explain what a term means the first time in onboarding/help: qbin, corpus,
  chunk, embedding, hybrid retrieval, RAG, adapter, trace.
- Never blame the user ("Invalid input") — state the requirement and the
  received value when safe ("Top-k must be between 1 and 50 (got 100)").
- Local/offline truth: say "local index", "on this machine", "no network
  request leaves this app" only where true. Never imply cloud sync or hosted
  AI. Demo/mock data is labeled `DEMO DATA` in the same visual region and never
  presented as measured output.
- Numbers: use thousands separators in human text; show units with one space;
  percentages with `%`; times with explicit zone or relative age. When an
  estimate is shown, label it `estimated` and keep exact figures in detail.
- Avoid unqualified "failed" without a subject; use `✕ Index rebuild failed
  (E_INDEX_LOCKED)`.

### 8.2 Empty states

Every pane that can have zero items MUST define an empty state. Anatomy,
centered in the pane (or left-aligned in a table body if narrow):

1. Muted glyph `○` (ASCII `o`) or a semantic station glyph at `ink.muted`.
2. Bold sentence-case title naming what is absent (`No index yet`,
   `No candidates matched`, `No checkpoints saved`).
3. One or two sentences of guidance: why it is empty and what to do next.
4. One primary action (button or exact command hint with keycap), optionally a
   secondary link (`Learn about indexing` → local help topic). Actions are
   focusable and keyboard-activatable; no dead decorative art.

Empty-state taxonomy (must not be conflated):

| Kind | Example title | Guidance pattern |
|---|---|---|
| First-run / nothing created | `No project open` | `Run qwan init to create qwan.json and folders.` + `[ Initialize project ]` |
| Nothing built yet | `No index yet` | `Add sources to the corpus, then build an index to search locally.` + `[ Ingest sources ]` |
| No results | `No candidates matched "foo"` | `Try a shorter query, widen scope to the full corpus, or check the active filters.` + `[ Clear filters ]` |
| Nothing selected | `Select a candidate` | `Choose a row to inspect its score breakdown, source passage, and citations.` |
| Feature not applicable | `No adapters in this project` | `Training can save an adapter to adapters/.` + `[ Open Train ]` |
| Plugin/extension absent | `No plugins installed` | `Plugins are local packages that can add views or themes.` + `[ Open plugins folder ]` |
| Disabled by state | `Index unavailable` | Explain dependency (`Compile a model first` / `Add a model artifact`) + primary CTA. |

Empty states MUST NOT use sad-face illustrations, exclamation marks, fake
placeholder rows that look like real data, or zero-value charts presented as
data. A pane with zero rows shows the empty state, not a bare header.

### 8.3 Loading states

- No full-screen spinner on a running app. Initial app boot may show a single
  centered brand + `Loading workspace…` with a bounded timeout and error
  recovery.
- Pane-level loads: preserve the previous content when refreshing; show an
  inline spinner + verb/object (`Refreshing index health…`, `Loading
  tensors…`) in the pane header after 150 ms. First load with known shape may
  show static skeleton rows (§6.5); unknown shape shows centered spinner +
  label.
- Long operations (compile, train, ingest, index rebuild, query over large
  corpus, benchmark): show stage name, determinate progress when known
  (percent + counts), elapsed time (1 Hz), and a **Cancel** action. Cancel is
  Ctrl-C and a visible button in the pane; cancellation is honest (status
  `cancelling…`, terminal state `cancelled`, partial artifacts labeled).
- Loading must resolve: every async operation has a timeout/error path, a
  terminal success/error/cancel state, and a max spinner duration before the
  "Still working" banner (5 s stage detail; 30 s still-working notice + log
  link).
- Never show a progress bar that animates without real progress. If exact
  progress is unknown, use indeterminate spinner + counts processed.
- Optimistic UI is allowed only for local reversible toggles with rollback on
  failure; destructive/irreversible operations show explicit `Working…` and
  disable repeat activation.

### 8.4 Error states

Every error presents: **(1) code**, **(2) plain headline**, **(3) what
happened**, **(4) consequence/current state**, **(5) next action**, and
**`[Copy details]`** where technical detail exists.

- **Inline field validation**: message under the field with `!` glyph and
  `signal.danger` text; field border may use `border.danger` as a secondary
  cue, never the only cue. Input remains editable; submit disabled with reason
  or enabled to show all errors on submit; focus moves to first invalid field
  with an announced summary.
- **Pane error panel**: `ErrorPanel` with `✕ error[E_CODE]` lead, wrapped
  detail, hint, actions `[Retry]` (only if retryable), `[Copy details]`,
  `[Open logs]`; plugin/widget errors are contained to their pane. Tracebacks
  live in logs, never in the panel; `--debug`/log view may show them.
- **Toast errors**: transient/background failures use sticky error toasts
  (with code, one-line message, optional action), never auto-dismiss; they
  enter notification history (`F8`); modal-blocking errors use a modal only for
  user-initiated actions that cannot proceed, never from background events.
- **Backend/native failures**: map to stable `E_BACKEND_*` codes, show the
  command/tool name, exit code if available, log path, and retry only if
  idempotent; never print raw stack trace as primary copy. Missing
  binary/toolchain shows actionable local install hint (`qwan install
  --from …` / installer guidance) rather than "unexpected error".
- **Integrity errors** (qbin checksum/malformed index): `✕ error[E_INTEGRITY]`
  with artifact path, expected/actual short hash, and safe action `Verify
  artifact`; never offer "ignore and continue" silently for integrity.
- **Permission/disk errors**: state path, operation, and whether partial
  writes were prevented (atomic write contract); offer `Choose another
  location`/`Open logs` as appropriate.
- **Cancellation** is not an error panel: status `cancelled`, affected pane
  returns to its prior content, partial results clearly labeled and kept per
  the operation contract.
- **Offline/unavailable**: if an optional local service is down, show
  `offline`/`not running` with `Start`/retry guidance; no automatic network
  fallback.
- Error copy never includes raw user secrets; redact paths/keys per redaction
  policy and offer copy details with the same redaction note where relevant.

### 8.5 Help and discoverability

Help is a first-class surface with three tiers:

1. **Inline** — one-line helper text under inputs, placeholder examples (not
   labels), key hints row derived from live keymap, status-bar hints, empty
   state guidance, and contextual descriptions in detail panes.
2. **Contextual** — `?`/`F1` help overlay (§5.2) with tabs Overview,
   Navigation, Screen, Commands, Mouse & Keys; every screen contributes its
   screen-specific actions from live metadata. Help is searchable (`/`),
   keyboard-navigable, and never executes destructive actions. It reflects
   remapped/unbound keys, plugin actions, and active keymap (`default`/`vim`).
3. **Deep** — local docs links (`qwan help …`, docs paths) and the onboarding
   "Why so many knobs?" explainer. Links open local docs/help topics or show
   the exact path; no dead external URLs, no hosted AI help.

Help content requirements: each screen has a one-line summary, 3–5 key hints
present in the hint row, every action has a palette entry with description and
effective keys, every error code has a help topic mapping, and every widget
with non-obvious behavior documents its keys in the help overlay and
`accessible_summary`. Tooltip-only discovery is never the sole route.

### 8.6 Confirmations, notifications, and status messages

- Destructive confirmations state object + count + consequence + reversibility
  (`Delete 3 adapters? This removes adapters/foo. This cannot be undone.`),
  default focus Cancel, danger button label verb (`Delete 3 adapters`), Esc/Ctrl-C
  cancel. Non-destructive confirmation may default to primary.
- Confirmation by typing is reserved for catastrophic actions (e.g. purge all
  project data), never routine deletes.
- Success feedback is a concise toast/status (`✓ Index built · 1,240 chunks in
  1.8 s`) and updated state, not a modal. Errors are never silently swallowed.
- Toast max 4; newest top; errors sticky; warning 6 s; info/success 4 s; dwell
  pauses while a modal is open; no toast steals focus. Every toast has a
  keyboard route via notification center/palette.
- Status bar transient message lasts 4 s then reverts to context summary;
  errors persist until resolved/dismissed. Text always states the current
  state, not just the last command.

### 8.7 Standard microcopy examples (normative style reference)

| Situation | Good copy | Avoid |
|---|---|---|
| No index | `No index yet` / `Add sources, then build the local index to enable search.` | `Nothing here!` |
| Index stale | `Index is stale · built 2h ago · 4 sources changed` / `[Rebuild index]` | `Warning: index old` |
| Query empty | `No candidates matched "alpha beta"` / `Filters: corpus=docs, model=local-q4.` / `[Clear filters]` | `No results` |
| Query error | `✕ error[E_BACKEND_INDEX] Query could not run` / `The index file is unreadable (checksum mismatch).` / `[Verify index] [Copy details]` | `Something went wrong` |
| RAG ungrounded | `Answer is not grounded` / `No citation supported 2 of 3 claims. Review sources before using this answer.` | `Hallucination detected` |
| Ingest running | `Ingesting 12 of 48 documents · 3 failed` / `[Pause] [View failures]` | `Working…` |
| Disabled action | `Rebuild disabled while index is building` | `Disabled` |
| Onboarding | `Everything stays on this machine. You can change these settings later.` | `Unlock the power of AI!` |
| Quit during job | `Leave while training is running?` / `The run will be cancelled and the latest checkpoint kept.` / `[Stay] [Cancel run and leave]` | `Are you sure?` |

---

## 9. Neural retrieval network hero UX

Studio's identity is a **local neural retrieval network**, not a generic model
dashboard. Every screen must make the retrieval pipeline visible as a living
system, and the Home and Query surfaces must make it the visual and functional
hero. The network is both a navigational map and an honest instrument: it shows
real counts, real states, real scores, and real provenance from local services;
it never animates fabricated activity.

### 9.1 Pipeline vocabulary and station order

The canonical pipeline has nine stations in fixed left-to-right (wide) /
top-to-bottom (narrow) order:

```text
source ─▶ ingest ─▶ chunk ─▶ index ─▶ query ─▶ candidates ─▶ score ─▶ RAG ─▶ explain
  [S]       [I]      [c]      [#]      [Q]        [C]          [=]      [R]      [E]
```

- **source** — configured local folders/files/connectors feeding the corpus.
- **ingest** — active/queued/failed ingestion work and queue controls.
- **chunk** — produced document segments (count, size distribution, preview).
- **index** — built local index(es), freshness, integrity, embedding model.
- **query** — the user's query input/composer and recent queries.
- **candidates** — retrieved passages ranked by the active retrieval mode.
- **score** — decomposed relevance (lexical, semantic, fusion, rerank).
- **RAG** — grounded answer generation using selected candidates (optional
  stage; `disabled`/`off` when no generator/model is configured).
- **explain** — trace, citations, evidence, version/reproducibility detail, and
  feedback.

Terminology is normative in UI copy: **source**, **ingest**, **chunk**,
**index**, **query**, **candidate**, **score**, **RAG**, **explain**,
**grounded**, **citation**, **stale**, **trace**. Earlier synonyms (`corpus`
may label the aggregate of sources+chunks; `search`, `result`, `context`,
`answer`) may appear in secondary copy only and MUST map to one of these
stations.

Each station has a stable id (`source`, `ingest`, `chunk`, `index`, `query`,
`candidates`, `score`, `rag`, `explain`), a stable token
(`retrieval.<station>` from §2.2), a shape/glyph (`stem` from §3.2/§3.3), and a
palette action `Retrieval: Go to <station>`. Station ids are part of the view
model and URL-like deep-link contract (`qwan studio --screen retrieval
--station index`).

### 9.2 Station contract

Every station, whether rendered as a large hero node, a spine chip, a list row,
or a trace stage, exposes the same semantic payload. Missing data is `None`
with an explicit availability state — never coerced to `0`, `false`, or an
empty list that looks like measured zero.

| Station | Glyph Unicode / ASCII | Token | Primary metrics (visible) | States it can show | Enter/primary action |
|---|---|---|---|---|---|
| source | `□` / `[S]` | `retrieval.source` | source count, last scan, path count, changed files | default, focus, active, empty, error, stale | Open Ingest/Corpus source list (`g i`) |
| ingest | `⇣` / `[I]` | `retrieval.ingest` | queued / running / done / failed counts, current doc, rate, ETA if real | default, focus, active, loading, error, empty, disabled | Open Ingest queue; pause/resume; add source |
| chunk | `▪` / `[c]` | `retrieval.chunk` | chunk count, doc count, avg/median size, stale chunks | default, focus, active, loading, empty, stale, error | Open Index → Chunks tab, selected chunk preview |
| index | `◈` / `[#]` | `retrieval.index` | index name, chunk count, embedding model, built age, size, integrity | default, focus, active, loading, error, empty, stale, disabled | Open Index health; verify; rebuild (confirm) |
| query | `⌕` / `[Q]` | `retrieval.query` | last query, latency, recent count, active scope | default, focus, active, loading, error, empty, readonly | Focus Query composer (`g q` or `/`) |
| candidates | `◇` / `[C]` | `retrieval.candidate` | candidate count, top score, top-k, filters | default, focus, active, loading, error, empty, stale | Open candidates list / focus top candidate |
| score | `▰` / `[=]` | `retrieval.score` | score range, active mode (`lexical`, `semantic`, `hybrid`, `hybrid+rerank`), weights source | default, focus, active, error (unavailable component), empty, stale | Open ScoreBreakdown for selected candidate |
| RAG | `✦` / `[R]` | `retrieval.rag` | grounding state (`grounded`/`partial`/`ungrounded`/`off`), citation count, generator model | default, focus, active, loading, error, empty, disabled, stale | Open answer/context; toggle citations |
| explain | `⌂` / `[E]` | `retrieval.trace` | trace availability, stage count, total query ms, index/model versions | default, focus, active, loading, error, empty, stale | Open PipelineTrace for latest query |

Station **availability** is explicit: `available`, `empty` (stage exists but
has no data/build yet), `disabled` (stage not configured/enabled), `stale`
(data from an older index/model/config snapshot), `error` (stage failed),
`loading` (work in progress), `unavailable` (service cannot report metrics —
show `— (unavailable)` with reason). The hero, spine, and station detail MUST
use the same availability enum so a station never looks healthy in one place
and broken in another.

### 9.3 Hero surfaces

#### 9.3.1 Home — large retrieval network hero

Home is the product front door and the network's showcase. Layout on `Wide`
and `Comfortable` (≥100 cols):

```text
╭─ Home ────────────────────────────────────────────── Project: atlas · profile: local ─╮
│                                                                                        │
│  NEURAL RETRIEVAL NETWORK                                          1,240 chunks · 84 docs │
│                                                                                        │
│   □ source ──▶ ⇣ ingest ──▶ ▪ chunk ──▶ ◈ index ──▶ ⌕ query                           │
│   12 sources    3 running   1,240       fresh        4 recent                         │
│                 ▰▰▱▱ 42%    84 docs     built 2m ago                                   │
│                                                       │                                │
│                                                       ▼                                │
│   ✦ RAG ◀── ▰ score ◀── ◇ candidates ◀────────────────┘   ⌂ explain                    │
│   ✓ grounded   hybrid+rerank   8 of 1,240     trace ready · 3 stages · 42 ms          │
│   3 citations   lexical .38 · sem .71 · rerank +.12                                    │
│                                                                                        │
│  [ Run a query ]  [ Add sources ]  [ Rebuild index ]         Last activity 2m ago       │
│                                                                                        │
│  Next best actions                                                                      │
│  • Review 1 failed ingest item (permission denied)      → open Ingest                  │
│  • Verify index after corpus change                     → open Index                   │
╰────────────────────────────────────────────────────────────────────────────────────────╯
```

At `Standard` (80–99) the network renders as two compact rows of stations
(sources→index, query→explain) with counts below each; at `Compact`/`Narrow`
(48–79) the large graph collapses to a **station list** of 9 rows (glyph,
station name, primary metric, state word), scrolling within the pane, with
selection and Enter navigation preserved. The ASCII mode uses `+--+` frames,
`->` arrows, `[S] [I] ...` labels, and `[####----] 42%` bars. Reduced motion
freezes edge flow and keeps a `live` label; the graph never disappears.

Hero content rules:

- Headline block always shows the **most important network truth in one
  sentence** above the graph, generated from station states: e.g. `Index is
  ready · 1,240 chunks from 84 documents · last built 2m ago`, or `No index
  yet · add sources to begin`, or `Index is stale · 4 sources changed since
  build`.
- Every station shows at least: name, state glyph/word, and one real metric or
  an explicit state (`not built yet`, `disabled`, `unavailable`).
- Active/error/stale stations float their specific next action in the hero
  footer (e.g. `Review 1 failed ingest item`), max 2 recommended actions plus
  the 3 primary actions (`Run a query`, `Add sources`, `Rebuild index`).
- The hero is fully focusable: `Tab`/arrow keys walk stations in pipeline
  order (wrapping), Enter opens the station, `o` opens the focused station's
  primary action, `?` shows hero keys. Hovering previews the station card;
  click selects and activates on second click or Enter.
- The graph is deterministic for identical snapshot: node positions stable,
  no random particle drift, no unlabeled edges. Edge labels appear on focus or
  when space allows (`8 candidates`, `3 citations`).
- The hero has an accessible textual equivalent (`aria_label`/summary) that
  lists every station with its state and metrics in reading order, and
  `GraphCanvas` always ships the station-list fallback (§9.8).

If no project is open, the hero is not shown as an empty graph; Home shows the
no-project empty state with `Initialize project` / `Open project` and an
explanation of what the network will show. If the project has no index yet, the
hero renders the network in `empty` states with a single clear onboarding CTA
(`Add sources`, then `Build index`), not a fake demo graph.

#### 9.3.2 Persistent retrieval spine (every screen)

The **RetrievalSpine** (`shell.retrieval-spine`, §4.1) is a 1-row summary of
the same stations, always derived from the same snapshot as the hero:

```text
[S] 12 sources  [I] 3 running  [c] 1,240  [#] index fresh  [Q] query  [C] 8  [=] .71  [R] grounded 3  [E] trace
```

- At 100–119 cols: compact labels + counts (`sources 12 · ingest 3 · chunks
  1,240 · index fresh · candidates 8 · grounded 3`).
- At 60–99: icon + one count/health per stage, current station highlighted,
  truncates right-to-left with `+N` overflow; still focusable and navigable
  with Left/Right + Enter.
- At 48–59: collapses to a single status chip in the status bar context
  (`◈ index fresh · 1,240 chunks` or the highest-severity station: `! index
  stale · rebuild`), with palette/deep-link access to every station.
- Active station is always marked with `▌`/`>` plus bold, never color alone.
  A failed stage shows `✕`/`x` + word; stale shows `!` + `stale`.
- Spine is read-only summary; clicking/selecting a station navigates or opens
  that station's screen/panel. It never starts jobs directly.

#### 9.3.3 Retrieval / Query screen — the working hero

The Query screen is the operational heart of the network. At ≥100 cols:

```text
╭─ Retrieval › Query ──────────────────────────────── index: atlas-v3 · hybrid+rerank ─╮
│ ⌕ Query  What changed in the indexing pipeline?                     [Run ⏎] [Clear]   │
│          scope: atlas-v3 · top 8 · rerank on · filters: none                          │
├──────────────────────────────────────────────┬───────────────────────────────────────┤
│ ◇ Candidates (8 of 1,240)  sort: score ▼     │ ⌂ Explain · candidate 2 of 8          │
│ ▌2  docs/indexing.md#L40-L58  0.84           │ score 0.84                            │
│     ▰▰▰▰▰▰▰▰▱▱ lex .38 · sem .71 · rerank +.12 │ lexical  .38  ▰▰▰▰▱▱▱▱▱▱  0.38          │
│     ✓ cited · passage about chunk boundaries │ semantic .71  ▰▰▰▰▰▰▰▱▱▱  0.71          │
│ 3  docs/ingest.md#L12-L30     0.79           │ fusion   .65  ▰▰▰▰▰▰▱▱▱▱  0.65          │
│     ▰▰▰▰▰▰▰▰▱▱ ✓ cited                       │ rerank   +.12 ▰▰▱▱▱▱▱▱▱▱  +0.12          │
│ 4  notes/design.md#L88-L104   0.61           │ weights: lex .35 · sem .65 · rr 1.0      │
│     ▰▰▰▰▰▰▱▱▱▱ unsupported                   │ provenance: index atlas-v3 · emb bge-m3  │
│                                               │ built 2m ago · query 42 ms · trace [E]  │
├──────────────────────────────────────────────┴───────────────────────────────────────┤
│ ✦ Grounded answer  ✓ grounded (3 citations)                                          │
│ Indexing extracts chunks at heading boundaries, then embeds each chunk [1].          │
│ Boundary-aware chunking preserved section context [2]; see also [3].                 │
│ Evidence: 2 claims supported · 0 unsupported · [Open citations] [Copy answer]         │
╰───────────────────────────────────────────────────────────────────────────────────────╯
```

Layout priorities at narrower widths: `Narrow`/`Compact` stacks Query
composer → answer/grounding → candidates list → explain/score drawer (focus
opens detail; Back returns). The Query screen MUST always expose: composer,
scope + retrieval settings summary, candidate list (or empty state), selected
candidate score breakdown, grounding badge, citation access, trace access, and
rerun/cancel. It MUST NOT hide the score breakdown behind a mode the keyboard
cannot reach; `e` toggles explain, `d` toggles debug score detail, `c` toggles
citations.

While a query is running, prior results remain visible but dimmed only via a
small inline indicator (never body-text dimming): `Querying… · 42 ms` with
Cancel; if a new query supersedes an old one, the old results are labeled
`results for "previous query"` until replaced. Never show stale results as if
they answered the new query.

### 9.4 Per-screen retrieval visibility matrix

Legend: **Hero** = full `RetrievalNetworkHero`; **Spine** = persistent
retrieval spine; **Panel** = retrieval section/widget in context panel or
secondary pane; **Link** = retrieval status/stations accessible via palette or
a labeled link; **—** = not required.

| Screen | Large hero | Spine | Retrieval content required | Minimum at narrow | Retrieval actions available |
|---|---|---|---|---|---|
| Home / Workspace | ✓ | ✓ | Hero + next actions + recent queries/ingest | Hero station list + primary actions | Query, add source, rebuild, open any station |
| Retrieval / Query | Working hero (query+network) | ✓ | Composer, candidates, score, RAG, explain, citations | Stacked query/answer/list + detail drawer | Run/cancel/rerun, explain, citations, copy, feedback, open source |
| Ingest / Corpus | — | ✓ | IngestQueue, source list, corpus/chunk stats, chunk preview, failures | Queue state + add source + failure detail | Add source, pause/resume, cancel queued, retry failed, inspect chunk, rebuild |
| Index | — | ✓ | IndexHealthCard, index list, chunks/docs browser, integrity, build controls | Index health + rebuild/verify | Verify, rebuild (confirm), inspect chunk, filter stale |
| Chat | — | ✓ | Grounded answer/citations per turn, retrieval scope selector, open trace | Citations list + grounding badge + rerun retriever | Toggle retrieval, open source, copy citation, explain turn |
| Run | — | ✓ | Retrieval context panel: top candidates, grounding badge, trace link, RAG toggle | Context strip + top candidate + trace link | Toggle retrieval, inspect context, open trace, rerun with/without RAG |
| Inspect / Explorer | — | ✓ | Index tab: IndexHealthCard, chunk/document browser, embedding metadata, score preview | Index summary + table/detail drawer | Open chunk, verify index, jump to Query with chunk as context |
| Graph | — | ✓ | Retrieval network graph mode/lens: pipeline topology, node counts, edge health; list fallback | Network list + inspector | Open station, highlight failed/stale, zoom/reset, inspect node |
| Compiler | — | Optional | Output summary states whether retrieval artifacts (chunks/embeddings/index) were produced/failed; link to Index | One-line index artifact status + link | Open Index, retry embedding compile step |
| Train | — | Optional | Run context shows retrieval/RAG attachment when training from grounded data; otherwise `retrieval not used` | One-line context note | Open retrieval settings |
| Doctor | — | Optional | Retrieval health checks: index integrity, embedding model present, ingest queue, stale sources, RAG generator status | Check list includes retrieval group | Run check, safe fix (confirm if mutating), open Index/Ingest |
| Settings | — | Optional | Retrieval section: top-k, hybrid weights, reranker, embedding model, index path, RAG generator, citations display; `RetrievalSettingsStrip` preview | Searchable retrieval knobs + current effective summary | Edit/save/revert, test query, reset defaults |
| Plugins | — | — | Plugin detail shows retrieval permissions/capabilities (sources, embedders, rerankers, generators) and trust state | Permission capability list | Enable/disable (confirm), inspect manifest/digest |
| Onboarding | — | — | Retrieval preset + explanation of source→index→query→answer; ready summary shows chosen retrieval defaults | One-line retrieval setup summary | Choose preset, edit top-k/RAG, skip optional theme preview |
| Notifications / overlays | — | — | Retrieval job events (ingest complete/failed, index built/stale) carry station + action link | Toast/notification row + open station | Open Ingest/Index/Query |

Any screen listed with **Panel**/**Hero** MUST populate the same station state
model from the shared retrieval snapshot; a screen MUST NOT maintain a
divergent copy of index health. If the retrieval service is unavailable, the
spine shows `[E] retrieval unavailable · see Doctor` and every screen's
retrieval widget renders an explicit unavailable error state with retry/doctor
link — never fabricated zeros.

### 9.5 Explainability requirements

Explainability is not an afterthought panel; it is a required view of every
retrieval result. Studio MUST be able to answer, for any answer or candidate:

1. **What was asked, and against what?** Exact normalized query, active
   scope/filters, index name/version, embedding model/version, reranker
   model/version, top-k, hybrid weights, generated-query settings if any.
2. **Which candidates were considered, and why ranked?** Ranked list with
   raw and normalized scores per component (`lexical`, `semantic`, `fusion`,
   `rerank`), component values, weights, and missing-component flags. If a
   component was unavailable (e.g. no reranker), show `unavailable (not
   configured)` — never invent 0.0 and never silently omit. If only fused
   scores are available from a backend, mark the decomposition `partial` and
   list which components are known vs unknown.
3. **Where did each passage come from?** Provenance: source path (relative to
   project when possible), document id, chunk id, char/line span, chunk
   index/offset, content hash prefix, and snippet. `DocumentPreview` opens the
   passage highlighted; missing/changed files are labeled (`source changed
   since indexing`, `source missing`) rather than failing silently.
4. **How did the answer become grounded?** Per-claim mapping claim → citation
   numbers → candidate/chunk span; support status for each claim (`supported`,
   `unsupported`, `contradicted`, `not checked`); overall `GroundingBadge`.
   Unsupported claims are visible inline, not hidden in a debug mode. If RAG is
   off, the UI says `RAG is off · showing candidates only` and does not show a
   grounding badge that implies an answer.
5. **What happened at each stage?** `PipelineTrace` lists stages (query
   normalize → lexical search → semantic search → fusion → rerank → context
   pack → answer) with duration, input/output counts, parameters, warnings,
   errors, and expandable raw events (sanitized, local-only). Stages skipped or
   not configured say `skipped (disabled)`, not 0 ms silently.
6. **Is this reproducible?** Show a **retrieval record** summary: index
   checksum/id, model ids, config snapshot hash, query normalization params,
   timestamp, and sorted tie-break rule. Provide `Copy retrieval record` (JSON)
   and `Export trace` (local file) from the Explain view and palette. Ties are
   broken deterministically (score desc, then stable document id, chunk offset)
   and the rule is stated. If nondeterministic backend behavior exists, label
   it (`rank order may vary`).

Explain views never expose hidden chain-of-thought or model internals the
backend does not provide; they expose only observable inputs, scores, spans,
evidence status, timings, versions, and configuration — the "why" Studio can
honestly verify.

### 9.6 Controllability by stage

Every stage has first-class, keyboard-accessible controls (and matching mouse
controls/palette commands). Controls that mutate local artifacts require
confirmation and show scope/counts.

| Stage | Controls | Where | Confirm/guardrails |
|---|---|---|---|
| source | Add source (local path/picker), remove source (keeps existing chunks until reindex? state clearly), rescan source, open source folder, inspect changed files | Ingest/Corpus, palette, Onboarding | Remove confirms and states whether index stays stale until rebuild; no network picker |
| ingest | Start/pause/resume queue, retry failed, cancel queued item, clear completed, inspect failure reason, adjust chunking preset? (via Settings link) | IngestQueue, status/toast, palette | Cancel running item is graceful and labeled; failed items retain error + partial state; retry preserves idempotency |
| chunk | Browse/filter chunks, preview chunk span, open source passage, filter outliers, inspect chunking config | Index → Chunks, hero station, palette | Chunk edits are never in place — changing chunking requires rebuild (confirm + estimate) |
| index | Build index (choose sources, chunking, embedding model), verify integrity, rebuild (confirm, states cost/staleness), rename/select active index, delete index (destructive confirm + count), export index metadata | IndexHealthCard, Doctor, palette, spine action | Build/rebuild disables conflicting actions, shows progress/cancel; delete states index name + chunks and cannot be undone; verify reports checksum/sections |
| query | Type query, run/cancel, rerun, clear, choose scope/index, adjust top-k/weights via quick controls (session or Settings with scope choice), history select/delete | QueryComposer, RetrievalSettingsStrip, palette | Changing weights marks results `settings changed · rerun`; never auto-runs expensive queries on each keystroke; cancel keeps prior results |
| candidates | Sort, filter, select/multi-select, open passage, copy citation/path, compare scores, request RAG on selected subset | CandidateTable, context panel, palette | Actions state target count; generating answer from subset shows scope (`RAG over 3 selected candidates`) |
| score | Inspect decomposition, toggle debug raw scores, toggle component visibility, copy score breakdown, learn weights source; change weights only through settings flow with preview/rerun notice | ScoreBreakdown, debug toggle `d` | Weights shown with source (default/project/user); applying changes requires save/revert; never edit a displayed score here |
| RAG | Toggle RAG on/off for current/next query, choose generator model locally if configured, regenerate answer, stop generation, copy answer, open citations | Query screen, Run/Chat context, Settings | Regenerate states what changes (new generation, same evidence); generation cancel keeps partial labeled `partial answer (cancelled)`; RAG off is clearly stated |
| explain | Open trace, expands stage details, open source span, copy retrieval record, export trace, mark feedback (helpful/useful/irrelevant + reason), view grounding claims | PipelineTrace, EvidencePanel, FeedbackControl, palette | Feedback is local-only and states where it was stored; no automatic network send |

Global guarantees: every mutating action is in the command palette with stable
id; all inputs are local paths/artifacts; long-running actions have progress +
cancel; changing settings never silently mutates an existing index (rebuild
diff is explicit); and every stage's state can be refreshed with `Ctrl-R`
preserving focus/selection.

### 9.7 End-to-end workflows (normative flows)

1. **First successful query (cold start)** — Onboarding or Home shows `No
   index yet`. User adds a source → sees ingest queue progress → chunk count
   appears → index builds with progress and cancel → hero updates `index
   fresh` → Query screen prefilled hint examples; running a query shows
   candidates and scores; `e` opens explain; citations open the source span.
2. **Explain a low-confidence answer** — Query results show `! partial` or
   `✕ ungrounded`; user selects the grounding badge/EvidencePanel, sees the
   unsupported claim, opens the candidate score breakdown, checks component
   contributions and trace, adjusts top-k or rerank via settings link (with
   rerun notice), reruns, and sees the new grounding state. The previous query
   stays in history with its own recorded evidence.
3. **Fix stale index** — Anywhere the spine/hero shows `! index stale · 4
   sources changed`; Index screen lists changed sources and rebuild estimate;
   rebuild requires confirm, shows progress + cancel, and invalidates in-flight
   query results with a clear `index rebuilt · rerun query` notice.
4. **Recover failed ingest** — Failed item shows error code/reason and a
   `Retry` action; retry only re-processes failed items; success updates
   counts and clears the failed badge; persistent failure offers `Copy
   details` and `Open logs`.
5. **Local feedback** — User marks a candidate/answer helpful or irrelevant
   with a reason; UI confirms `Saved locally to …` and never contacts a
   network service; feedback does not covertly change the index or model.
6. **Inspect provenance of a citation** — `[2]` opens `DocumentPreview` at the
   cited span; if the source changed since indexing, preview shows both the
   indexed snippet and current file state with `stale` labeling and a rebuild
   action.

Every workflow must be completable with keyboard only, with mouse only (except
text entry), and in mono/ASCII/reduced-motion at 80×24. Each ends in an
explicit state (success with counts/duration, error with code+action, or
cancelled with preserved state).

### 9.8 Accessibility and degradation of the hero

- **Keyboard**: stations are a roving-focus list/graph; arrows/`Tab` move,
  Home/End jump to first/last station, Enter opens, `o` primary action, `e`
  explain, `?` hero help. Focus ring + label always visible; no focus trapped
  in canvas coordinates.
- **Screen reader / accessible summary**: `RetrievalNetworkHero` exposes a
  single accessible name (`Neural retrieval network: 12 sources, ingest 3
  running, 1,240 chunks, index fresh built 2m ago, …`) plus per-station roles
  and status announcements on meaningful state changes (index built/stale,
  ingest done/failed, query complete). Status announcements are throttled (no
  per-percent spam; percent at most every 2 s via accessible text). State
  changes are announced even under reduced motion.
- **List fallback**: every graph/hero has an equivalent linear station list
  with identical metrics/actions toggled by `L`/palette `Retrieval: Toggle
  list view`, auto-selected for screen-reader mode, `--plain`-like capture,
  terminals narrower than 60 cols, and on `GraphCanvas` render errors.
- **ASCII / mono**: all station labels, edges, counts, and state words survive
  with `[S] [I] [c] [#] [Q] [C] [=] [R] [E]`; arrows become `->`; bars use
  `[####----]`; no information lives only in color or in a Unicode box shape.
- **Color independence**: every station state carries glyph + word; score
  components labeled with text values; grounding carries `✓/!/✕` + word;
  citations carry numbers.
- **Reduced motion**: network edges static with `live`/`idle` state text,
  running indicator static `● running`, no flowing pulses; progress updates on
  stage change; graph remains identical in layout.
- **Size**: at 48×16, Query screen shows composer + answer/grounding summary
  + candidate list access; Home shows station list scrollable with primary
  action; no hero text overlaps or truncates state words.

### 9.9 Data and service contracts

The retrieval screen layer consumes a typed, local, side-effect-free view
model; services are injected so views render from fixtures in galleries and
gates.

```python
class Availability(str, Enum):
    AVAILABLE = "available"; EMPTY = "empty"; DISABLED = "disabled"
    STALE = "stale"; ERROR = "error"; LOADING = "loading"
    UNAVAILABLE = "unavailable"

@dataclass(frozen=True)
class StationSnapshot:
    id: str                      # source|ingest|chunk|index|query|candidates|score|rag|explain
    availability: Availability
    metrics: Mapping[str, float | int | str | None]   # None = unavailable, never fake 0
    headline: str                # sentence-case truthful summary, no color
    state_word: str              # e.g. "fresh", "stale", "3 failed", "grounded"
    age_s: int | None            # seconds since data time, for stale/fresh labels
    primary_action: ActionSpec | None
    error: ErrorInfo | None      # code, headline, detail, retryable
    aria_label: str

@dataclass(frozen=True)
class RetrievalSnapshot:
    generated_at: str            # ISO-8601
    index_id: str | None
    index_version: str | None
    embedding_model: str | None
    reranker_model: str | None
    generator_model: str | None
    rag_enabled: bool
    stale_reasons: tuple[str, ...]
    stations: Mapping[str, StationSnapshot]
    recent_queries: tuple[QueryRecord, ...]

@dataclass(frozen=True)
class ScoreComponent:
    name: Literal["lexical", "semantic", "fusion", "rerank"]
    raw: float | None
    normalized: float | None
    weight: float | None
    available: bool
    note: str | None

@dataclass(frozen=True)
class Candidate:
    rank: int
    document_id: str
    chunk_id: str
    source_path: str
    span: tuple[int, int]
    snippet: str
    score: float
    components: tuple[ScoreComponent, ...]
    cited: bool
    evidence: Literal["supported", "unsupported", "contradicted", "not_checked"]
    stale: bool

@dataclass(frozen=True)
class GroundingClaim:
    text: str
    citation_numbers: tuple[int, ...]
    status: Literal["supported", "unsupported", "contradicted", "not_checked"]

@dataclass(frozen=True)
class QueryRecord:
    query_id: str                # stable local id, not random per render
    query: str
    scope: str
    top_k: int
    latency_ms: int | None
    answer: str | None
    grounding: Literal["grounded", "partial", "ungrounded", "off", "check_failed"]
    claims: tuple[GroundingClaim, ...]
    candidates: tuple[Candidate, ...]
    trace: tuple[TraceStage, ...]
    record_hash: str | None      # retrieval record for reproducibility
    stale: bool

class RetrievalService(Protocol):
    def snapshot(self) -> RetrievalSnapshot: ...
    def query(self, text: str, scope: QueryOptions) -> QueryRecord: ...
    def run_query_async(self, text: str, scope: QueryOptions) -> QueryHandle: ...
    def cancel_query(self, handle: QueryHandle) -> None: ...
    def rerun(self, query_id: str, overrides: QueryOptions | None = None) -> QueryHandle: ...
    def explain(self, query_id: str, candidate_id: str) -> ExplainView: ...
    def add_sources(self, paths: Sequence[Path]) -> JobHandle: ...
    def ingest_action(self, action: IngestAction, target: str | None = None) -> JobHandle: ...
    def rebuild_index(self, options: IndexOptions) -> JobHandle: ...
    def verify_index(self) -> VerifyResult: ...
    def feedback(self, query_id: str, target: str, verdict: str, reason: str | None) -> FeedbackResult: ...
    def export_trace(self, query_id: str, dest: Path) -> Path: ...
    def subscribe(self, callback: Callable[[RetrievalSnapshot], None]) -> Unsubscribe: ...
```

Contract rules:

- `snapshot()` is cheap and cacheable; views render never block on IO; async
  updates call subscribers on the UI loop without stealing focus.
- Every `None`/missing metric has a matching `unavailable`/`disabled`/error
  rationale in `headline`/`note`; widgets MUST NOT format `None` as `0`.
- `stale_reasons` is the single source of staleness; hero/spine/Query/Index
  all derive `stale` from it.
- Query results from an older `index_id` are tagged `stale` and cannot be
  presented as fresh.
- `QueryHandle` supports cancellation; a cancelled query yields a terminal
  state, not an error toast.
- Error objects carry stable codes and plain copy; services never return raw
  tracebacks for display.
- All services are local: no network fetch, no telemetry, no automatic upload
  of queries, feedback, traces, or documents.

### 9.10 Metric semantics (anti-lying rules)

- Counts are exact local counts at `generated_at`; if a count is an estimate
  (e.g. rebuild ETA), it is worded `estimated`.
- Score values label their scale (`0.84` normalized, raw values marked `raw`).
  Bars always accompany numeric values; bar length never substitutes for the
  number and must not imply cross-query comparability without labels.
- Latency is measured wall-clock for the query service and labeled
  `query 42 ms`; breakdown durations may sum to less than wall time and the
  trace labels what it measures.
- Grounding labels are derived from the evidence mapping; `not_checked` is
  distinct from `supported` and from failure. An answer with retrieval off has
  no grounding badge.
- Demo/fixture data in galleries/marketing is stamped `DEMO DATA`; live Studio
  never renders fixture values unless a demo mode is explicitly enabled and
  labeled.

### 9.11 Hero acceptance checklist (A49/A50)

A retrieval hero passes only if: all nine stations exist with truthful state
and metrics; Home and Query satisfy the layout rules at 48×16 through 120×36;
every station is keyboard- and mouse-operable; scores show decompositions or
explicit partial/unavailable flags; citations resolve to source spans; grounding
distinguishes supported/unsupported/failed/off; trace exposes stages,
timings, versions, and reproducible record; staleness propagates from one
source; ASCII/mono/reduced-motion/screen-reader list fallback preserve all
information and actions; and no fabricated/mock/zero-filled metric appears for
unavailable data. Missing any of these fails the §13 gate.

---

## 10. Global commands, palette, installer, and onboarding expectations

This section defines the Studio-facing experience of commands, installation,
and first-run setup. `docs/spec/cli-commands.md`, `docs/spec/installer-spec.md`,
`docs/spec/installer-platforms.md`, and `docs/spec/installer-artifacts.md`
remain normative for non-UI contracts (artifact format, checksums, signatures,
transactions, shell completions, exit codes). Where this section describes
Studio surfaces, it binds Studio UI and extends the `qwan studio` route list
for Run 4.

### 10.1 Entry points and route contract

- **Front doors**: `qwan-studio` is the installed Studio entry point
  (`installer-spec.md` §3); `qwan studio [TARGET]` and bare `qwan` on a TTY
  MUST reach the same Studio shell with the same screens, routes, and state;
  `qwan-tui` is a compatibility alias. Studio MUST NOT present different
  capabilities depending on which front door launched it.
- **Non-TTY and plain mode**: Studio never emits alternate-screen escapes when
  stdin/stdout are not TTYs or `--plain`/`--no-tui` is passed; it prints a
  deterministic plain summary with hints (and exits 12 when interactive mode
  is requested without a TTY per `cli-commands.md` §12.1 and
  `installer-spec.md` §3.2). `--json` with interactive Studio is a usage
  conflict (exit 2); JSON output is available on the dedicated read-only
  commands (`doctor --json`, project snapshot, etc.).
- **Run 4 `qwan studio` routes**: `--route` (alias `--screen` where the CLI
  already accepts it) MUST accept:

  | Route | Screen | Notes |
  |---|---|---|
  | `home` | Home / Workspace | Default; large retrieval network hero |
  | `retrieval`, `query` | Retrieval / Query | Query screen; `--station` selects a station panel |
  | `ingest`, `corpus` | Ingest / Corpus | Ingest queue and sources |
  | `index` | Index | Index health/chunks |
  | `compiler` | Compiler | Pipeline stages/diagnostics |
  | `train` | Train | Training runs |
  | `inspect`, `explorer` | Inspect / Explorer | Overview, Sections, Tensors, Graph, Tokenizer, Index |
  | `run` | Run | Prompt/run playground |
  | `chat` | Chat | Grounded chat with citations |
  | `doctor` | Doctor | Local diagnostics (same engine as `qwan doctor`) |
  | `settings` | Settings | Knob search + live preview |
  | `plugins` | Plugins | Plugin trust/manager |
  | `onboarding` | Onboarding | Explicit rerun of setup |

  Legacy route spellings from `cli-commands.md` §12.1 remain valid and map as
  before (`inspect` stays `inspect`; `plugins` stays `plugins`). Unknown routes
  are a usage error (exit 2) listing valid routes; no silent fallback.
- **Additional Studio flags** (all reflected in `qwan studio --help` and
  `qwan-studio --help`, which must work without Textual):
  `--station STATION` (deep-link to `source|ingest|chunk|index|query|
  candidates|score|rag|explain`, implies `retrieval` if no route given;
  unknown station exits 2), `--theme NAME`, `--density
  comfortable|compact|dense|auto`, `--color auto|never|16|256|truecolor`,
  `--ascii`, `--no-motion`/`--reduced-motion`, `--no-state` (do not read or
  write shell state; equivalent to `--no-restore` for state reads),
  `--screen-reader` (accessible linear mode + reduced motion), and
  `--print-route` (non-interactive: print resolved route/screen metadata and
  exit 0; no TTY required). Conflicting `--theme` flags or invalid values fail
  with exit 2 and list accepted values.
- **Startup rules**: opening Studio never auto-runs compile, train, ingest,
  index build, query, or network calls. On a missing model/route target the
  screen opens with an explicit empty/error state and next action; explicit
  `--model`/`--spec` missing exits 4 per `cli-commands.md`.
- **Shell integration**: installed shell completions MUST include Studio
  routes/station names; completion text is generated from the same schema
  constants as `--help` and the palette so they cannot drift and so completion
  does not import Textual.

### 10.2 Command palette contract

The palette (`Ctrl-K` / `:`) is the single searchable index of every Studio
action, including actions that also have keys, buttons, or menus.

- **Entry schema** (shared with keymap/help fixtures):
  `{id, title, group, description, keys:[...], keywords:[...], enabled:
  bool, disabled_reason, route, destructive: bool, confirm: template|null,
  execute}`. IDs are stable kebab ids (`retrieval.rebuild-index`,
  `query.run`, `view.density`, `go.retrieval`) and never change for wording
  edits; aliases may be added for old IDs during migration.
- **Groups** (in order): `Recent`, `Go`, `Retrieval`, `Project`, `Compile`,
  `Train`, `Inspect`, `Run`, `Chat`, `Plugins`, `Settings`, `View`, `Help`.
  A command appears once per matching group; `Go` entries come from route
  schema; `Recent` shows the last 5 successfully run commands.
- **Search**: prefix-filter on title/aliases/keywords with fuzzy fallback;
  case-insensitive; diacritic-insensitive; grouped results; match highlights
  use `accent`/bold, not color alone. Empty query shows Recent + Go + Help.
  Results with disabled commands are shown only when queried or when relevant,
  with a visible reason and not executable.
- **Keyboard**: type to filter, Up/Down (hover also selects), PageUp/PageDown,
  Enter runs, Tab cycles scope chip if present, Esc closes and restores focus,
  Ctrl-K toggles closed. `Ctrl-U` clears query. Shortcut hints appear in both
  keycap and plain-ASCII forms.
- **Execution safety**: destructive commands show their confirmation dialog
  before executing; the palette itself never performs a destructive action
  directly. Commands that need arguments open the relevant screen/input dialog
  prefilled and focus the required field. Running a command closes the palette
  and moves focus to the resulting screen/control; failures surface as a
  sticky error toast with code, keep the app responsive, and log details.
- **Truth**: disabled reasons (`disabled: no project open`, `disabled: query
  running`), effective keys after remap, and current scope are shown; no
  command exists only in a menu/hint/key without a palette entry. Palette
  stays usable when a background job updates state; entries refresh
  enablement without closing or moving selection.
- Palette input is a text-entry field: printable keys and editing keys edit
  the query; `Ctrl-K`, `F1`, `Ctrl-Q`, `Ctrl-C`, and `Esc` retain their
  global meanings. Palette is not available behind another modal.

### 10.3 `qwan` / `qwan-studio` command parity and help

- Every CLI command that maps to a Studio operation (test query, build index,
  ingest status, doctor, project info, plugins) names the equivalent Studio
  route/palette command in its `--help` epilogue or plain output hints, and
  every Studio action that writes files has a documented CLI equivalent when
  one exists. Where a CLI flag has no Studio control yet, Studio's empty/help
  copy states the exact `qwan …` command; it MUST NOT silently omit it.
- All Studio error hints reference real commands and real flags validated
  against `cli-commands.md`. Hints show `qwan-studio` for Studio entry and
  `qwan` for CLI commands, using `QWAN_STUDIO_COMMAND` only as the installer
  spec allows; no hard-coded external binary execution.
- Local-only guarantee is stated consistently in `--help`, first-run
  onboarding, Settings, and About: no network AI, no telemetry, no automatic
  model downloads; optional local endpoints are explicit user configuration.

### 10.4 Installer and update experience

Studio does not ship its own installer; it inherits `installer-spec.md`.
Studio-facing expectations:

1. **Prebuilt, offline-capable, no build**: installation runs no compiler,
   package manager, or dependency resolver and never downloads AI models;
   `--release-url`/`--artifact-url` accept local paths/`file://` for offline
   installs; checksum verification is never optional and network installs
   verify signatures per spec. Integrity failure exits 8 with the previous
   installation untouched.
2. **Atomic, idempotent, reversible**: staging + single-pointer activation;
   interruption preserves the previous working install; re-running the same
   install is a no-op; uninstall/rollback never delete user projects, config,
   models, indexes, or Studio state.
3. **Post-install verification**: the installer verifies the launcher and
   probes `qwan-studio --version` and `qwan-studio --help` inside the installed
   payload, and confirms `qwan --version` resolves to the same version tree
   (`installer-spec.md` §3.3). Studio's own first launch performs a lightweight
   read-only self-check (state directory writable, theme/config parseable,
   Textual available) and routes any failure to Doctor with a clear code, not a
   crash. `qwan doctor` includes a **Studio** group (terminal color/ASCII
   capability, Textual/Rich availability, state/config paths and permissions,
   theme validation, retrieval backend/index status, local tool availability)
   and supports `--plain`, `--json`, `--no-color`, `--no-network` (default),
   `--no-tui`, and safe recheck.
4. **No hidden mutation at launch**: `qwan studio` never installs plugins,
   changes rc files, rewrites config, or runs updates. Update is an explicit
   `qwan update`/`qwan-studio update` action with dry-run/plan output.
5. **Installer messaging**: progress and errors follow §8 voice: state the
   phase, verified hash/signature outcome, target prefix, and next action;
   never print ANSI art or network marketing copy; secrets never echoed.
6. **PATH/completion failures** are warnings with exact remediation and do not
   discard a verified install; `--strict` may escalate per installer spec.
7. **Uninstall** reports exactly what will be removed (installer-owned files,
   launchers, completions, managed rc blocks) and what will be kept (user
   config/state/projects/indexes/models), requires confirmation or `--yes`,
   and is idempotent.

### 10.5 Onboarding flow (first run and explicit rerun)

Onboarding runs automatically on first interactive Studio launch when no
project is open and the completion marker is absent, or when the user invokes
`qwan studio --route onboarding` / palette `Help: Run setup again`. It is a
full-screen step flow (not a chain of modals), keyboard-first, skippable where
safe, and never traps focus.

**Steps** (each has an eyebrow `Step N of 6`, title, one-paragraph plain
explanation, controls, and `[Back] [Next]`; progress shown textually and as a
step rail):

1. **Welcome / truth** — what QWAN Studio is (local retrieval + model
   workbench), what stays on the machine, what onboarding will and will not
   change. Primary `Get started`; secondary `Open existing project`;
   `Skip setup` available (keeps read-only/empty Home with a persistent
   `Finish setup` affordance). Explains `Esc` exits without creating files.
2. **Project** — detect existing project (`qwan.json`, git root, cwd) and let
   the user choose it, initialize a new one (name + folder; preview of files
   to create), or open a different folder. Validation inline; existing project
   shown with path and status; no silent overwrite. Initializing calls the
   same project creation service as `qwan init`, handles existing files via
   explicit merge/repair choice, and reports the created paths.
3. **Preset / use case** — choose a starting configuration with plain
   descriptions and visible effects:
   - **Retrieval-first (recommended)**: local index of chosen sources, hybrid
     search, RAG off unless a local generator is configured; shows top-k 8,
     hybrid weights, chunking preset, embedding model availability.
   - **Model workbench**: compiler/train defaults, retrieval available but not
     primary.
   - **Custom / start minimal**: only project scaffolding; all knobs default.
   Preset selection shows exactly which config keys will be written; no preset
   downloads models or data. If no sources exist, the retrieval preset offers
   `Add a folder later` or adds the chosen folder now.
4. **Retrieval setup** (shown for retrieval preset, optional otherwise) —
   pick source folder(s) (local path picker, skip allowed), review generated
   retrieval settings (top-k, hybrid weights, reranker availability, RAG
   generator `off` by default), choose whether to build the index now or later
   (`Build after setup` default off until sources exist; if on, shows it runs
   locally and can be cancelled). If embedding/index backend unavailable, show
   `Index unavailable (reason)` with `Skip and open Studio` — never claim it
   will work.
5. **Theme & density** — choose theme (`qwan-dark` default, `qwan-light`,
   `qwan-high-contrast`, `qwan-mono`, or trusted custom), density (`auto` or
   explicit), motion (`on`/`reduced`), ASCII toggle, with live preview panel
   (Settings §7.6 rules, no writes until finish). Defaults favor accessibility:
   reduced motion if detected, color tier auto, ASCII auto when locale/TERM
   does not support UTF-8. `Keep defaults` skips writing `ui.*` overrides.
6. **Ready / trust summary** — plain summary of what will change and what
   will not: project path + files, config keys/values to write, sources added,
   index build queued (if chosen), theme/density persistence, and explicit
   `It stays local: no network requests are made` when true. Actions:
   `[Finish]` (`F`/Enter on primary), `[Back]`. On finish: write project config
   atomically (and nothing beyond chosen scope), create onboarding completion
   marker, apply theme/density in session, navigate to the chosen next screen
   (Home for retrieval preset; Compiler/Train for workbench; Query if index
   built), then show success toast with counts. If any write fails, stay on
   Ready with inline error + retry; no partial silent success.

**Presets — normative values** (written only to the selected project config;
unset keys inherit user/default config):

| Key | Retrieval-first | Model workbench | Custom/minimal |
|---|---|---|---|
| `project.template` | `retrieval` | `workbench` | `minimal` |
| `retrieval.top_k` | `8` | `8` (default unused) | omit (default) |
| `retrieval.mode` | `hybrid` | omit | omit |
| `retrieval.rag` | `false` unless local generator configured | `false` | omit |
| `retrieval.sources` | chosen folders (if any) | omit | omit |
| `retrieval.index_dir` | `.qwan/index` (default, shown) | omit | omit |
| `ui.theme` | omitted unless explicitly chosen | same | same |
| `ui.density` | omitted unless explicitly chosen | same | same |

All keys above shown in the onboarding summary/help must have a help string
and stable schema entry; this table does not authorize inventing keys not in
the config schema — if a named key is not yet in the active schema, the
implementing agent maps it to the canonical existing key and records the
mapping in its report.

**State, resume, skip, rerun**:

- Onboarding progress is stored at
  `$XDG_STATE_HOME/qwan/studio/onboarding.json` (platform state dir via
  lifecycle paths; respects `--state-dir`/`XDG_STATE_HOME`/`--no-state`) with
  `{schema:1, completed, skipped, current_step, selected_project,
  created_paths, pending_config, started_at, updated_at}`. Writes are atomic
  (temp + rename) and contain no secrets.
- First run is marked complete (`completed: true`) only after `Finish`
  succeeds (or after the user explicitly chooses `Skip setup`; a `skipped`
  flag distinguishes skipped from completed so Home shows `Finish setup`).
  Abandoning with Esc saves progress; next interactive launch resumes at the
  same step (with Back always allowed) unless `--no-restore`/`--no-state`. A
  malformed marker is ignored with a diagnostic (re-run onboarding) and never
  blocks Studio launch.
- `Skip setup` is available on every step before writes except after a
  project-creating action has already been committed (Back to fix is still
  offered); skipping never deletes anything already created by the user.
- Re-running setup (`--route onboarding` or palette) prefills current values,
  clearly says `Existing project · review and update`, never removes files or
  config keys the user didn't change, and updates the marker only on Finish.
  Back after project creation is disabled (with reason), matching project
  side effects.
- Onboarding is fully keyboard-navigable (Tab/Shift-Tab, arrows, Enter,
  Backspace, Esc with confirm only if writes are pending), works in ASCII/mono/
  reduced motion, exposes accessible names/roles for each field and step
  status (`Step 3 of 6: Preset`), honors terminal resize down to 48×16 (step
  content scrolls; footer actions remain visible), and performs no network
  access — onboarding is fully local and never uses network AI.

### 10.6 About / version / help surfaces

- Top bar/Help About shows `qwan-studio <version>`, bundle/version if known,
  active theme/density/color tier/ASCII/motion state, state/config paths, and
  a copyable `qwan doctor --plain` hint. Version strings come from the same
  source as `--version`; palette `Help: About` is read-only.
- Help `Commands` tab renders the palette schema (titles, effective keys,
  descriptions, disabled reasons) so docs never drift; `qwan-studio --help`
  and in-app shortcuts come from the same route/keymap definitions.

---

## 11. Accessibility requirements

Studio targets WCAG 2.2 **AA** behavior for terminal TUIs, with **AAA**
contrast on primary text where the token palette allows, and it is complete
without color, motion, or a pointing device. Minimum supported viewport is
48×16; 80×24 is the primary acceptance target. This section defines the
thresholds referenced by §2.10 and §7.3.

### 11.1 Contrast thresholds (normative for theme validation and gates)

Contrast is computed from the theme's truecolor luminance (WCAG relative
luminance); for 256-color and 16-color outputs the builder validates the
nearest palette color actually rendered, never the truecolor source when the
tier substitutes a different value. Gradients are evaluated at both end stops
against the text placed on them (no body text sits on gradients).

| Pair | Minimum | Target | Notes |
|---|---|---|---|
| Primary/body text (`ink.strong`, `ink.default`, `ink.muted`) on `surface.canvas`, `surface.default`, `surface.raised`, `surface.elevated` | ≥4.5:1 | ≥7:1 | `muted` is secondary but must still meet 4.5:1 for metadata that conveys required info |
| `ink.subtle` on same surfaces | ≥3:1 | ≥4.5:1 | Non-essential captions only; MUST NOT carry required status/error/help |
| Text on `accent`/`signal.*_soft`/selected/active/error fills (`ink.on_accent`, `ink.strong`, `ink.inverse`) | ≥4.5:1 | ≥7:1 | `ink.on_accent` on `accent.default` must pass; selected text stays readable when focus ring overlaps |
| Status/semantic foregrounds (`signal.info/success/warning/danger`, `accent.default`) on canvas/default/raised | ≥4.5:1 | ≥7:1 | Always paired with glyph+word regardless |
| Focus indicator (`focus.ring`) against adjacent surface and against the focused control's own fill | ≥3:1 | ≥4.5:1 | Must remain visible on selected/active/error fills (ring + bold/marker) |
| Interactive component boundaries (`border.default`, input/button/checkbox edges) and non-text graphic indicators needed to understand state (chart lines, selection bars, progress fills, retrieval nodes/edges) | ≥3:1 | ≥4.5:1 | Decorative dividers excluded |
| Disabled text/control (`ink.disabled`) | exempt from 4.5:1 | ≥3:1 recommended | Inactive controls only; MUST retain readable label + `(disabled)`/reason context |
| `qwan-high-contrast` | primary/body ≥7:1, secondary/large ≥4.5:1, focus/interactive ≥4.5:1 | — | High-contrast theme fails validation below these values |
| `qwan-light` | same as dark defaults | — | Overrides in §7.2 validated with the same rules; focus ring `#078672` on `#ffffff`/`#f7f9fc` exceeds 3:1 |

Additional contrast rules: never place text directly over a pattern/gradient/
chart fill; modal scrim darkens content behind but modal text sits on
`surface.elevated` and is validated against it; syntax colors are validated on
`code.bg` for ≥4.5:1 where they carry code semantics (comments may be 3:1
non-essential but must not be the only place a value appears); `qwan-mono`
requires no contrast beyond foreground/background terminal defaults but MUST
preserve structure/readability. Theme validation errors are
`E_THEME_CONTRAST` with token pair, computed ratios, and required threshold;
a theme with a failing required pair is rejected (never auto-darkened).

### 11.2 Keyboard-only operation

- Every function is operable through keyboard alone: navigation, forms,
  palette, filter/search, tabs, dividers, scrollbars, graph stations, hero
  actions, policy confirmations, onboarding, theme/density selection, live
  preview apply/revert, notifications, dialogs, help, onboarding skip/back,
  and error retry/copy. There is no keyboard trap; `Tab`/`Shift-Tab` and
  `Esc` exits are documented and tested in every container.
- Focus order follows visual reading order (§4.5); modal focus is trapped with
  escape and restored on close; disabled controls are skipped with reasons
  discoverable in the same pane; screen changes restore sensible focus;
  content unmount fallback is predictable.
- **Focus visible** is always present (ring + non-color cue); no `outline:
  none` equivalent exists. Resizing/collapsing the focused pane moves focus to
  a defined target rather than losing it.
- Keyboard shortcuts are never the only access route: every key action has a
  palette entry and a help listing with current effective binding; remapped
  keys update all hints/help. Bare-letter shortcuts never fire while text
  entry is focused except protected globals (§4.6).
- Vim mode is optional; all vim actions have default-mode and palette
  equivalents; entering/leaving vim is session-explicit and cannot strand a
  user in Normal mode without a visible mode label and help.
- Columns/tables remain operable without horizontal pointer dragging: keyboard
  horizontal scroll, wrap toggle, and detail views expose truncated content.

### 11.3 Screen-reader and assistive-technology semantics

Studio's Textual layer MUST attach accessible metadata to every interactive and
meaningful display element, and the non-Textual view models MUST carry the same
strings for linear/plain output.

| Requirement | Contract |
|---|---|
| Accessible name | `aria_label` on every control: visible label first; icon-only controls get a name from their spec (e.g. `Refresh index health`); decorative glyphs are excluded from the name. |
| Role | `aria_role` matches behavior: `button`, `checkbox`, `radio`, `switch`, `tab`, `tablist`, `textbox`, `searchbox`, `list`, `listitem`, `table`, `row`, `columnheader`, `tree`, `treeitem`, `dialog`, `alertdialog`, `status`, `alert`, `progressbar`, `slider`, `spinbutton`, `link`, `separator`. |
| Description/state | Accessible description gives purpose/units/range (`top-k, 1 to 50, currently 8`); state includes checked/expanded/selected/disabled/stale/loading/error in words; `aria-live` used for status/toasts/errors, not for every cell update. |
| Summaries | Data widgets expose `accessible_summary()`: tables announce name, row/column count, sort, selection count; charts announce title, series, units, min/max/latest, missing points; progress announces percent/count/stage/indeterminate; hero/spine announce all stations with counts/states. |
| Live announcements | Announce: screen change (title + primary state), job/ingest/index transitions (started/completed/failed/stale), query completion (count/latency/grounding), error toasts (code + headline), save/apply success/failure, modal open/close and initial focus. Throttle high-frequency progress to at most once per 2 s in accessible text; never announce every spinner/shimmer frame. |
| Tables/lists/trees | Expose row/column headers and position (`row 3 of 8`, `column 2 of 5`); selection state separate from focus; expandable nodes include expanded/collapsed. Provide the linear list fallback for `GraphCanvas`/`RetrievalNetworkHero` (`L`/palette) and default to it in `--screen-reader` mode. |
| Dialogs/overlays | Dialog role + label from title, description of consequence; initial focus on first input (or Cancel for destructive); Esc cancels; focus returns to trigger; background marked inert/blocked. Alerts use alert role for errors that need immediate attention; toasts also enter notification history. |
| Form errors | Field gets invalid state + error message in accessible description; error summary is focusable and links fields; focus moves to first invalid field after submit. |
| Text alternatives | No information conveyed only by glyph, color, chart shape, or spatial graph position. Decorative glyphs ignored; required semantic glyphs paired with words in accessible name/summary. |
| Screen-reader mode | `--screen-reader` (or `ui.screen_reader=true`) forces linear list fallback for graphs/hero, announces changes, disables decorative motion, prefers ASCII when the environment lacks UTF-8, and keeps dense mode off unless explicitly requested. |

### 11.4 Motion, flashing, and time limits

- No content flashes more than 3 times per second; no full-screen strobe.
  Running indicators pulse/step ≤1.2 s cycles and stop after 3 loops; static
  glyph/word remains.
- Reduced motion (§6.6) is honored automatically from flag/config/env/OS hint
  and toggles live without restart; all state info and controls remain when
  motion is off.
- Time limits: no transient UI (toast, hint, undo window) is the sole access
  path to an action; toasts enter notification history; status messages remain
  in logs/notifications. Error toasts never auto-dismiss. Default info/success
  dwell 4 s and warning 6 s are content timers; users can retrieve all content
  in NotificationCenter. If a timeout/cancellation deadline exists on an
  operation, it is shown in words with remaining time and can be extended or
  restarted where the backend allows; no auto-submit or silent session expiry.
- Focus never moves automatically due to timers/background events; only
  explicit user action changes focus.

### 11.5 Color, shape, and visual independence

- Color is never the only cue: status always glyph + word; focus always
  ring/marker + weight; selection always marker/reverse + fill; errors always
  `✕ error[CODE]` + text; chart series use marker/pattern/legend labels;
  heatmaps include patterns or values in accessible detail; links underlined
  where not otherwise obvious; disabled paired with reason/`(disabled)`.
- All screens render completely in `qwan-mono`, 16-color fallback,
  `NO_COLOR`, and ASCII; tests inspect the resolved cell output for text
  presence, not just color codes.
- Density/compact/narrow modes never remove state words, focus cues, error
  text, or required actions; truncation never removes the error code or state
  word (truncate middle on paths/hashes; wrap prose; state labels have
  priority).
- Line spacing/row rhythm follows §2.4; body prose wraps ≤100 cells; no
  terminal blink attributes are emitted by Studio.

### 11.6 Pointer and target requirements

- Every pointer action has a keyboard and palette equivalent (§4.7).
- Click targets are full row/control height, at least 3 rows for standalone
  buttons; no glyph-only 1-cell hit target. Hover never exposes unique info or
  mutates state; tooltips have keyboard-reachable equivalents (Help/detail/
  palette description) and 500 ms delay.
- Drag interactions (dividers, scrollbars) have keyboard alternatives and
  commit/cancel behavior; double-click activation always has Enter.
- Mouse capture can be disabled (`ui.mouse=false` / `--no-mouse`), restoring
  native terminal selection with no loss of function.

### 11.7 Forms, dialogs, and error recovery

- Every field has a persistent visible label (placeholder is not a label),
  helper text where format/units matter, visible caret, and inline error.
- Required/optional/read-only/disabled states are written in text; constraints
  shown before submission; validation happens on blur/submit and never
  clears entered data.
- Destructive confirmations default to Cancel, state consequence and
  reversibility, and do not use timed auto-confirm. Typing-to-confirm only for
  catastrophic actions and never pre-filled.
- Error messages follow §8.4 and identify the field/object, cause, and fix;
  the user can always copy details and retry/return without losing work.
- Saved state: unsaved changes guard covers navigation, close, Esc, and quit;
  saving failures preserve input and focus.

### 11.8 Data visualization and tables

- Every chart has a title, units, and textual summary/table equivalent
  (accessible summary or toggleable data table); axes have labels and ticks;
  series are distinguishable without color; missing/estimated/stale data is
  labeled rather than interpolated silently.
- Tables have semantic headers, sort indicators with direction words in
  accessible text, row counts, and keyboard cell/row navigation; numeric
  alignment is consistent; truncated cells expose full values in detail/copy.
- Color-only heatmaps/graphs fail the gate.
- Retrieval-specific displays follow §9.5/§9.8: score decomposition numeric
  values alongside bars, grounding badge with textual claim status, trace
  stages with durations in text, and hero/spine linear equivalents.

### 11.9 Help, documentation, and error prevention

- Help is reachable via `?`/`F1` on every screen and via palette; help
  includes keys, commands, mouse alternatives, and screen summary, reflecting
  active keymap/theme mode.
- Onboarding/help define domain terms on first use (qbin, chunk, embedding,
  hybrid retrieval, RAG, trace) in plain language; help never depends on
  external URLs or network AI.
- Confirmation before destructive actions, reversible operations where
  practical, safe defaults, and explicit scope/count labels prevent errors.
  Undo or clear recovery paths are labeled where offered.

### 11.10 Accessibility verification and waivers

- A49/A50 verify by static inspection of fixture outputs (resolved cells at
  each tier/theme/size), widget specs/metadata, and keymap/palette parity
  checks — no build/test commands are required for the spec gate. Evidence
  records ratio calculations for every text/surface token pair in `qwan-dark`,
  `qwan-light`, `qwan-high-contrast`, and for 256/16 fallback outputs, and
  lists keyboard/palette/mouse parity for every interactive widget id.
- Any SHOULD-level deviation (e.g. target contrast below target but above
  minimum, or a missing optional aria description) requires a written waiver
  in the implementing agent's report naming the item, reason, and follow-up
  owner. MUST-level items have no waiver.
- Accessibility regressions are functional failures: a screen that only works
  at ≥100 cols, only in truecolor, only with a mouse, or only with motion is
  not accepted as "polish follow-up".

---

## 12. Implementation, integration, and change-control contracts

### 12.1 Module boundaries and ownership

| Area | Owner (Run 4) | May depend on | Must not |
|---|---|---|---|
| Design spec (`docs/spec/studio-design.md`) | A06 | CLI specs, `design/` contracts | Contain implementation code |
| Semantic tokens / theme loader / glyph resolver / motion constants | Design system modules (`cli/src/design/**`, `studio/design/**`) | stdlib, schema constants | Import Textual/Rich at module import; read app config directly |
| A08 widget library (`WidgetState`, `WidgetSpec`, `StudioWidget`, concrete widgets) | A08 widget owner | Theme/glyph/motion interfaces, view models | Read config files, spawn jobs, call retrieval/training backends, contain literal colors/glyphs |
| Views/screens (Home, Retrieval, Ingest, Index, Chat, Run, Train, Inspect, Graph, Compiler, Doctor, Settings, Plugins, Onboarding) | Screen owners per dispatch | A08 widgets, services, pure helpers | Duplicate token values; bypass layout plan; directly write project files without service |
| Services (retrieval, ingest, index, project, settings, plugins, doctor) | Service owners | Core libraries | Emit UI escapes; assume terminal; initiate network AI |
| CLI entry/launcher (`qwan`, `qwan-studio`) | Entry/install owners | Route schema, keymap schema, command schema | Require Textual for `--help`/`--version`/plain routes |

Import rule: core view models, token/theme/glyph modules, widget specs, and
palette/keymap schemas MUST be importable without Textual or Rich. Textual
imports stay inside the rendering adapter modules; this keeps `--plain`,
`--help`, `--version`, static gates, and widget-state tests terminal-free.

### 12.2 Token and glyph migration contract

- Canonical tokens are the dotted names in §2.1–§2.2; legacy Run 3 names are
  resolved through a single alias table (`background`→`surface.default`,
  `text_primary`→`ink.strong`, `error`→`signal.danger`,
  `focus_ring`→`focus.ring`, `accent_soft`→`accent.soft`,
  `border_subtle`→`border.subtle`, `code_bg`→`code.bg`, etc.). New code MUST
  use canonical names; alias resolution emits a one-time dev diagnostic and
  no second token vocabulary is added.
- Raw hex, ANSI codes, box-drawing/braille/arrow literals, and key labels MUST
  appear only in token/theme/glyph/keymap definition modules. A static gate
  scans all other Studio modules and fixtures for `#[0-9a-fA-F]{6}`, `\x1b[`,
  and glyph literal ranges; matches fail except in allow-listed definitions.
- Themes are registered through one resolver returning an immutable
  `ThemeTokens` plus resolved tier + glyph set; widgets receive that object
  through `apply_theme`. Unknown token names fail closed to `ink.default` and
  add a doctor diagnostic; unknown theme names fail startup with exit 3 naming
  available themes (§7.5).
- Custom theme schema version is `qwan-studio-theme/1`; any breaking change
  to required tokens/fields bumps the schema and keeps a loader for the prior
  version for at least one release. Built-in names are reserved.
- Glyph names and ASCII mappings are closed sets; adding a glyph requires a
  one-cell Unicode glyph (or documented width), an ASCII fallback, and a
  semantic use. Private-use/emoji glyphs are rejected at validation.

### 12.3 Shared runtime interfaces

```python
@dataclass(frozen=True)
class LayoutPlan:
    cols: int; rows: int
    breakpoint: Breakpoint
    density: Density
    regions: Mapping[str, Rect]          # topbar, spine, breadcrumbs, sidebar, main, context, hints, status
    panes: tuple[PanePlan, ...]          # id, rect, min_w, min_h, collapsed, scrollable, focus_order
    overlays: tuple[Rect, ...]           # empty unless overlay open; scrim rect separate

def plan_layout(cols: int, rows: int, screen: ViewSpec, state: UiState) -> LayoutPlan: ...
```

Rules: pure function, deterministic integer cells, no terminal query; every
rendered rectangle comes from `LayoutPlan`; `ViewSpec` declares screens/panes,
collapse priorities, min sizes, retrieval-spine mode, focus order, key hints,
palette action ids, and persistence keys. Renderers MUST NOT compute alternate
geometry. Widget ids are stable kebab ids from §5; `WidgetSpec.states` must be
a subset of defined `WidgetState` and each state must have a gallery fixture.

Shared event/notification contract:

```python
@dataclass(frozen=True)
class UiEvent:
    kind: Literal["job.started","job.progress","job.finished","job.failed",
                  "job.cancelled","index.stale","ingest.failed","theme.changed",
                  "toast","error","status"]
    source: str                  # component/service id
    severity: Literal["info","success","warning","error"]
    message: str                 # plain sentence-case, no raw traceback
    code: str | None             # E_* when error
    target: tuple[str, str] | None   # (route, focus hint)
    progress: tuple[float | None, str | None] | None
```

Events are queued to the UI loop, coalesced for progress (≤10 Hz visual, ≤0.5 Hz
accessible text), never steal focus, never open modals, and always land in
NotificationCenter. Errors remain sticky until dismissed/resolved. Job handles
expose `cancel()`; cancellation is idempotent and results in a terminal
`cancelled` event. UI components never call blocking job methods on the render
loop; long work runs via the service's job/async interface.

### 12.4 State, configuration, and persistence

| Path (platform-resolved) | Contains | Written by | Rules |
|---|---|---|---|
| `$XDG_CONFIG_HOME/qwan/config.toml` | user defaults (`ui.theme`, `ui.density`, `ui.keymap`, `ui.motion`, etc.) | `qwan config set`, Settings save | atomic write; no UI-only ephemeral state |
| `<project>/qwan.json` (or project config) | project config incl. retrieval/UI overrides per schema | `qwan init`, onboarding Finish, Settings | atomic write; never overwritten silently; schema-validated |
| `$XDG_CONFIG_HOME/qwan/themes/*.toml` | user custom themes | user/ Settings theme editor | validated as whole; no remote fetch |
| `$XDG_STATE_HOME/qwan/studio/studio.json` (shell state) | non-sensitive route, focus, pane sizes, density/theme session cache, last target id | Studio shell | atomic; ignored with `--no-state`/`--no-restore`; never secrets |
| `$XDG_STATE_HOME/qwan/studio/onboarding.json` | onboarding progress/completion marker (§10.5) | Onboarding flow | atomic; no secrets; safe on malformed input |
| `$XDG_STATE_HOME/qwan/studio/gallery/` (dev/fixtures optional) | gate snapshot artifacts when requested by QA | QA tooling | not shipped user data |
| `$XDG_CACHE_HOME/qwan/...` | rebuildable caches only | services | deletable at any time without data loss |

Rules: state (machine/session UI preferences) is never mixed into project
files; config is never written by mere preview or navigation; every write is
atomic (temp file in target dir + `os.replace`) with schema validation before
rename; permission failures produce `E_PERMISSION`/exit 6 copy with path and
remediation; no config/state write occurs under `--no-state` (config still
reads). Secret values are never written to state or logs.

### 12.5 Gallery and fixture contract

The visual gate consumes a deterministic fixture set that does not require a
live backend, project, network, or Textual:

1. `GalleryManifest` enumerates every widget id in §5.2–5.5 and every
   `ViewSpec` screen, with each required state, and asserts uniqueness and
   completeness against the schema/constants (not a hand-maintained second
   list).
2. `WidgetFixture`: `{widget_id, state, props, size:{cols,rows}, theme,
   tier, glyph_mode, density, reduced_motion, expected_accessible_name,
   expected_keyboard_actions, expected_mouse_actions, expected_palette_ids}`.
   Fixtures cover every widget/state at 80×24 and 120×36 in all four themes
   and mono/ASCII counterparts; data-display/retrieval widgets also include
   loading/error/empty/stale/read-only where declared.
3. `ScreenFixture`: deterministic `RetrievalSnapshot`/view models + UI state
   (focus target, split sizes, scroll, modal presence, selection), rendered
   for each screen at 48×16, 60×20, 80×24, 100×30, 120×36 in each theme/tier,
   plus ASCII/mono and reduced-motion variants. Fixtures include at least:
   cold start (no project), empty project, healthy index, stale index, ingest
   running with partial failure, query with grounded answer, query partial/
   ungrounded, query error, RAG off, modal confirm, palette, help, toast
   error, onboarding steps.
4. `CellSnapshot`: resolved text grid + style roles (semantic token names per
   cell, never raw hex) + layout plan + focus/selection order + accessible
   summary. Gates compare invariants/expectations, not brittle pixel art;
   artifacts stored under QA-owned evidence paths with manifest hash.
5. `ExpectedContract`: per capture, required visible strings (state words,
   codes, counts, units), forbidden strings (TODO, lorem, raw tracebacks,
   fake metrics, "undefined"/"None"), required focus marker, required action
   labels/palette ids, contrast pairs used, and motion declarations. Fixture
   builders use the same schema constants as production.

### 12.6 Cross-spec authority and change control

- Hierarchy on conflict: `studio-design.md` (Run 4 Studio UI) >
  `cli-theme.md`/`cli-keybinds.md`/`cli-layout.md`/`cli-output.md` (general
  CLI) > Run 3 Studio implementation/reports. `installer-spec.md`/
  `cli-commands.md` govern non-UI command/installer contracts; §10 extends
  their Studio-facing routes/UX and MUST stay aligned with their exit codes
  and flags.
- Amendments to this spec are made by A06 edits to `docs/spec/studio-design.md`
  with an `A06:` commit and a note in `docs/swarm/A06-report.md` describing
  what changed and which sections/agents are affected. Downstream agents
  requiring a deviation record it in their report with the exact section and
  reason; A49/A50 reject unrecorded deviations.
- Naming/API stability: widget ids, route names, station ids, palette action
  ids, theme schema name, token names, and state enum values are versioned
  public contracts. Renames require an alias/deprecation path; removals require
  a spec amendment.
- Run 4 agents MUST NOT introduce network AI, telemetry, model auto-downloads,
  build-time fetches, or hidden external endpoints anywhere in Studio surfaces.
- Verification for the design pass is by inspection and static reasoning;
  runtime/build/test commands are forbidden for A06. Gate execution belongs to
  A49/A50 and uses the checklist in §13.

---

## 13. Executable visual-bar checklist (A49 / A50 gates)

This is the pass/fail bar for Run 4 Studio. Every check below is binary:
**PASS** only with the stated evidence artifact; otherwise **FAIL** unless it
is a strictly SHOULD-level sub-clause with a recorded waiver. A single FAIL on
any **MUST** check blocks the gate.

### 13.1 Execution model and evidence contract

- **A49 (Visual QA Gate)** evaluates the widget gallery, nine-screen matrix,
  typography/glyph/theme/motion/retrieval-widget/empty-error-help visual
  checks, and contrast reports. **A50 (Integration / Ship Gate)** evaluates the
  full checklist against integrated code and evidence and makes the final
  PASS/BLOCK decision. A50 MUST NOT pass a run with an unresolved A49 FAIL.
- **Methods** (no hidden heuristics): static source scans for forbidden
  literals/stubs/network usage; fixture-driven rendering via the approved
  deterministic fixture renderer from §12.5 (must not require a live backend,
  project, network, Textual for core captures, or real time); inspection of
  resolved cell snapshots, semantic style roles, layout plans, accessible
  summaries, and keymap/palette manifests. Gate execution is the only stage
  where runtime fixture rendering may be used; A06 does not run it.
- **Evidence bundle** stored at QA-owned path
  `docs/swarm/evidence/A49-<run>/` and `docs/swarm/evidence/A50-<run>/` (or
  paths assigned by Run 4 dispatch):

```text
manifest.json          # schema, git commit, fixture manifest hash, tool version, timestamp
raw-literal-scan.txt   # static scan results (allowed definition paths listed)
contrast-report.json   # every text/surface pair per theme × tier with ratios & thresholds
keymap-parity.json     # actions/widgets with keyboard, palette, mouse bindings
captures/              # CellSnapshot JSON per fixture (see §12.5)
results.json           # per-VB result rows: {id, status, evidence[], note}
waivers.md             # SHOULD-level waivers only (empty if none)
signoff.md             # template in §13.5
```

Every `results.json` row MUST cite one or more existing relative evidence
paths. Missing capture, unparseable snapshot, stale commit, or self-reported
pass without artifact is FAIL.

### 13.2 Required fixture matrix

Define fixture runs by the following axes. Full cartesian products are not
required beyond what each check names; every listed cell is mandatory.

| Axis | Values | Required coverage |
|---|---|---|
| Sizes | `48×16`, `60×20`, `80×24`, `100×30`, `120×36` | All screens at all five sizes in `qwan-dark`/truecolor/Unicode/motion-on. |
| Themes | `qwan-dark`, `qwan-light`, `qwan-high-contrast`, `qwan-mono` | All screens at `80×24` and `120×36`; all widget-gallery items at `80×24` and `120×36`. |
| Color tiers | truecolor, 256, 16, mono | All screens at `80×24` in dark (truecolor/256/16); `high-contrast` must pass at 16 and truecolor; `qwan-mono` captured at mono; every color token fallback validated in `contrast-report.json`. |
| Glyph modes | Unicode, ASCII | All screens at `80×24` and `48×16` in ASCII/dark/mono and ASCII/dark/truecolor; all structural widgets (frames, trees, tabs, progress, tables, retrieval hero/station/spine, charts) in ASCII. |
| Motion | on, reduced | All screens/widgets with motion declarations at `80×24` in both; reduced capture MUST be identical to final static state with zero in-flight motion. |
| Density | comfortable, compact, dense | All screens at `120×36` comfortable + compact; dense at `120×36` for Home, Retrieval, Index, Ingest, Train, Inspect, Settings, Doctor (cannot be selected below 100 cols). |
| Screen states | cold/no-project, empty project, healthy index, stale index, ingest running+failed item, query grounded, query partial, query ungrounded, query error, RAG off, modal/confirm, palette, help, onboarding steps | One capture each at `80×24` dark + `48×16` dark; grounded/stale/ingest at `120×36`. |
| Widget gallery | All ids in §5.2–5.5 × every required state listed for that widget | 80×24 and 120×36 in all four themes; ASCII for every widget using structural glyphs. |
| Retrieval fixtures | Station states: available, empty, disabled, stale, error, loading, unavailable; candidate scores full decomposition + partial + unavailable component; grounding grounded/partial/ungrounded/check_failed/off; trace complete/partial/error; source changed/missing | As part of screen states and widget gallery. |

All fixture captures MUST be deterministic: same fixture + manifest hash yields
byte-identical CellSnapshot JSON after normalizing timestamps/paths explicitly
injected by the fixture.

### 13.3 Checklist

#### A. Foundations, tokens, typography, glyphs

| ID | Requirement | Pass predicate | Evidence |
|---|---|---|---|
| VB-001 | No raw style literals | Static scan finds zero hex colors, raw ANSI escapes (`\x1b[`), or box/braille/arrow glyph literals outside allow-listed token/theme/glyph/keymap definition modules; every non-definition Studio file imports semantic tokens/resolvers. | `raw-literal-scan.txt` |
| VB-002 | Canonical token taxonomy | Token definition contains every canonical token in §2.2–§2.7 in grammar `qw.<domain>.<role>[.<variant>]`; legacy aliases resolve to canonical names; no second vocabulary in code/fixtures/themes. | token manifest + scan |
| VB-003 | Complete multi-tier fallbacks | Every color token defines truecolor, curated `x256`, and `ansi16` fallback; widget renders in truecolor/256/16/mono use only resolver output; `TERM=dumb`/`NO_COLOR`/`--color` precedence matches §2.9. | `contrast-report.json` + tier captures |
| VB-004 | State tokens & precedence | State resolution follows `disabled > error > loading > focus > selected > active > hover > stale > default`; every state has a non-color cue (glyph, word, weight, marker, reverse). | gallery state captures |
| VB-005 | Spacing rhythm | Layout/renders use only spacing scale cells (0,1,2,3,4,5,6,8) and declared gutter/breakpoint rules; no arbitrary padding in widgets outside allocated rect; 1-cell gutters/dividers; density padding table honored. | layout plans + snapshot inspection |
| VB-006 | Radius/elevation discipline | Corners use single-line rounded or square ASCII per radius token; no double-line/thick borders/bevels/fake shadows; elevation >2 nesting never exceeds depth 2 on any screen. | screen captures + source inspection |
| VB-007 | Density modes | comfortable/compact/dense differences match §2.8; density never reduces type below `type.caption`, never hides focus/errors/required retrieval controls/key hints/Ctrl-K; width <100 never uses dense; `Ctrl-Y`/config override behaves as specified. | density captures + keymap manifest |
| VB-008 | No forbidden ornament | Zero emoji, Nerd Font/PUA glyphs, full-width chrome glyphs, ASCII-art logos, blinking attributes, decorative illustration; brand is `◆ QWAN` / `* QWAN`. | scan + captures |
| VB-009 | Typography roles & copy | Headings/eyebrows/body/table/numeric/mono/keycap roles from §2.3 are used; sentence case for labels/actions/headings; uppercase only eyebrows/table headers/status words; numbers right-aligned with units muted and fixed width; timestamps ISO-8601/relative age as specified; prose wraps ≤100; no truncation hides state words/error codes. | captures + source inspection |
| VB-010 | Honest data | No fabricated metrics/scores/percentages; demo/fixture data labeled `DEMO DATA`; unavailable/unknown values show `— (unavailable)` or explicit state, never silent 0; estimated values labeled `estimated`. | retrieval/screen captures + source |
| VB-011 | Semantic glyph table | All semantic glyphs in §3.2 resolve from the glyph module with Unicode + ASCII entries; glyphs never carry meaning without an adjacent or same-cell word for status; running never blinks. | glyph manifest + captures |
| VB-012 | ASCII structural equivalence | In ASCII mode, all boxes/trees/dividers/progress/tabs/spinners/keycaps/selection markers use the §3.4 mappings; layout geometry/widths equal Unicode geometry except declared width adjustments; no information lost. | ASCII captures + layout plans |
| VB-013 | Display-cell width math | Layout/wrapping/truncation use display-cell width (wide CJK = 2, combining/zero-width attach); no `len()`-based geometry; fixture includes a wide/combining-char string in table/cell/input and does not overflow. | fixture capture + source scan |
| VB-014 | Keycap and caret conventions | Key caps render ` Ctrl-K ` / `[Ctrl-K]`; arrows/Enter/Esc labels match §3.1; caret `▌`/`|` visible in inputs; no caret blink under reduced motion. | input captures + ASCII capture |

#### B. Layout, responsive behavior, focus, input parity

| ID | Requirement | Pass predicate | Evidence |
|---|---|---|---|
| VB-015 | Chrome anatomy | Every screen renders top bar, optional rule, retrieval spine per §9.4, breadcrumbs, body panes, key-hint row (unless modal replaces it), status bar with state glyph+word at sizes where specified; status bar never shows live clock. | screen captures |
| VB-016 | Breakpoint table | Layouts at wide/comfortable/standard/compact/narrow match §4.2 sidebar/context/spine/chrome/gutter rules; width ranges behave at boundaries 48/60/80/100/120/140 (test adjacent cols 47/48/59/60/79/80/99/100/139/140). | layout plans + captures |
| VB-017 | Collapse order & primary pane | Context collapses first, then sidebar→rail, breadcrumbs, sidebar hide, spine compress→status/palette, gutters, rule, hints; primary task pane is never hidden/collapsed at ≥48×16; reverse expansion restores persisted user state. | captures across sizes + layout plans |
| VB-018 | Too-small handling | At cols <48 or rows <16, render only centered `Terminal too small (W×H). Resize to at least 48×16.`; no broken chrome, crash, or stray focus ring; recovers on resize with state preserved. | 47×16/40×12/48×15/48×16 captures |
| VB-019 | Split panes & dividers | Dividers are 1 cell; min sizes enforced (sidebar ≥20, context ≥28, main ≥40, stacked panes ≥8 rows); violation collapses lowest-priority pane as specified; resize never drops focus or closes modal; persisted ratios restored. | layout plans + capture states |
| VB-020 | Divider interaction | Keyboard divider focus + arrows (2 cells; Shift 8), Home/End, Enter collapse, Esc return; mouse drag live + double-click reset; divider is focusable with aria label including width/range; mouse blocked/greyed appropriately during drag. | keymap/mouse manifest + captures |
| VB-021 | Focus ownership & modal trap | One focus owner; modal stack saves/restores focus; background updates never open modals/steal focus; destructive confirm defaults focus Cancel; outside-modal keys/pointer blocked; closing restores saved focus or defined fallback. | focus/event fixtures |
| VB-022 | Focus visible & disabled behavior | Focus ring + non-color cue visible on all focused controls including selected/active/error rows and ASCII/mono; disabled widgets skipped by Tab, never focusable, reason discoverable; read-only focusable copy-only. | gallery captures + focus manifest |
| VB-023 | Focus restore & screen state | Per-screen focus/selection/scroll restored when item exists, nearest surviving row otherwise; screen switch closes transient search/pending chord; no modal survives navigation; collapse-focus fallback defined. | interaction fixtures |
| VB-024 | Keymap resolution & protected keys | Resolution order modal → text-entry → screen → mode → global holds; text inputs accept printable/editing keys, reserve only Ctrl-K/F1/Ctrl-Q/Ctrl-C/Esc; Ctrl-K opens/toggles palette everywhere including inputs and vim insert/normal; chords timeout 800 ms/Esc cancel/invalid no-op. | `keymap-parity.json` + keymap tests (static manifest) |
| VB-025 | Default/vim parity, no destructive vim verbs | All default bindings and vim Normal/Visual/Insert rules in §4.6 implemented; every vim-only action has default-mode and palette equivalent; `d/x/dd/D/c/C/p/P` and undo/macros/marks/counts unbound; Ctrl-B documented conflict; hints/help derive from effective keymap and never contradict remap. | `keymap-parity.json` + help capture |
| VB-026 | Mouse parity & safety | Every pointer event in §4.7 has behavior equivalent to a keyboard/palette action; hover never focuses/mutates (palette hover exception only); wheel scrolls hovered pane; right/middle click unbound; Shift+drag native; `ui.mouse=false` ignores all mouse and keyboard/palette remain complete; hit targets full row/control ≥3 rows. | mouse manifest + captures |
| VB-027 | Screen shortcuts & palette parity | Every screen shortcut in §4.8 is registered, displayed in hints/help when active, and has a palette action; destructive screen shortcuts open Cancel-default confirm; text-entry wins over screen keys. | `keymap-parity.json` |
| VB-028 | ViewSpec layout contract | Every screen declares panes, collapse priorities, min sizes, default ratios, persistence key, focus order, hints, retrieval spine mode, palette ids via `ViewSpec`; no widget positions panes with ad-hoc absolute layout; `LayoutPlan` drives all rects. | ViewSpec manifest + source scan |
| VB-029 | Scroll independence | Focused pane scrolls with PageUp/Down/Space; panes preserve independent scroll offsets; long content has keyboard reach (horizontal/vertical/wrap/a11y detail) with no two-axis keyboard trap. | interaction fixtures + captures |

#### C. Widget inventory and state coverage (A08)

| ID | Requirement | Pass predicate | Evidence |
|---|---|---|---|
| VB-030 | Widget protocol contract | `WidgetState`, `WidgetSpec`, `StudioWidget` match §5.1 (stable ids, roles, labels, descriptions, states, keyboard, mouse, actions, tokens, apply_theme, set_state, accessible_summary, view enter/leave); core files import without Textual/Rich; widgets read no config/spawn no backend jobs. | source contract files + import scan |
| VB-031 | Shell/navigation/overlay widgets | Every widget in §5.2 exists with every listed state-code rendered distinctly and accessibly: WorkspaceFrame, TopBar, RetrievalSpine, Sidebar, IconRail, Breadcrumbs, TabBar, SplitPane, PaneHeader, ContextPanel, StatusBar, KeyHintBar, Divider, Scrollbar, ModalFrame, ConfirmDialog, InputDialog, CommandPalette, HelpOverlay, NotificationCenter, ToastStack/Toast, Tooltip/Popover, OnboardingStepper. | gallery captures for all states |
| VB-032 | Input/action widgets | Every widget in §5.3 exists with listed states: Button, IconButton, ToggleSwitch, Checkbox, RadioGroup, SegmentedControl, Select, TextInput, TextArea/Composer, SearchField, NumberInput/Stepper, Slider, PathPicker, KeybindingRecorder, TagChips, TrustCard/PermissionList. | gallery captures |
| VB-033 | Data display widgets | Every widget in §5.4 exists with listed states: DataTable, VirtualList/ListView, TreeView, KeyValue, CodeBlock/JSONViewer, DiffView, LogStream, ActivityFeed, MetricTile, Badge, ProgressBar, Sparkline, LineChart, BarChart, Heatmap, Gauge, GraphCanvas, NodeInspector, EmptyState, Skeleton, ErrorPanel, Banner. | gallery captures |
| VB-034 | Retrieval hero widgets | Every widget in §5.5 exists with listed states: RetrievalNetworkHero, StationNode, NetworkEdge, QueryComposer, QueryHistoryList, CandidateTable, ScoreBreakdown, ScoreBar, PipelineTrace, CitationList/CitationCard, DocumentPreview, IngestQueue, IndexHealthCard, GroundingBadge, EvidencePanel, RetrievalSettingsStrip, FeedbackControl. | gallery captures |
| VB-035 | Uniform widget behavior | Loading preserves prior content (skeleton first load only); error carries code/headline/next action; empty taxonomy distinct; disabled unfocusable with reason; stale shows age; selection persists separately from focus; pending vs saved distinct (no early success); widget errors contained to pane with ErrorPanel/Retry/Copy; deterministic rendering for same inputs; every state fixture-reachable via explicit props. | state fixtures + source |
| VB-036 | Gallery completeness | `GalleryManifest` enumerates exactly the widget ids from §5.2–5.5 and every required state; every entry maps to ≥1 capture per §13.2; missing id/state or extra unmanifested widget id fails. | manifest diff report |
| VB-037 | Widget safety at edges | Widgets render safely at width/height 0 allocated rects (nothing, no exception), clip free-form strings, preserve focus/selection on data update unless item vanished, and surface row/scroll info cleanly. | edge-size captures + fixtures |

#### D. Motion

| ID | Requirement | Pass predicate | Evidence |
|---|---|---|---|
| VB-038 | Duration/easing tokens | Every declared animation/transition references `motion.*` tokens and allowed easings from §6.2; no ad-hoc sleeps, spring/overshoot/typewriter/parallax; dwell timers separate from motion. | source scan + motion manifest |
| VB-039 | Frame budget & scheduler | Motion spec includes 60 Hz target (16.7 ms), phase budgets (input≤2, diff≤2, layout≤2, paint≤6, write≤4, headroom), 30 Hz streaming coalescing, 10 Hz progress, idle no-repaint, drag ≤30 fps commit, debuggable overrun instrumentation; source shows scheduler active only while needed. | architecture/static source review |
| VB-040 | Reduced motion complete | Flag `--no-motion`/`--reduced-motion`, config, env vars, TERM=dumb, CI, screen-reader, launcher hint all resolve to reduced; all durations 0, no slide/fade/pulse/shimmer/typewriter/blink; spinners static `…`; progress updates stage-change/2 s; live toggle takes effect immediately without restart/replay; dwell still applies. | reduced captures + source |
| VB-041 | Loading/skeleton/shimmer policy | Skeletons only first load with known shape, static by default; sheen only truecolor + non-reduced + non-screen-reader, after 150 ms, ≤2 loops (900 ms each), absent in tables/logs/ASCII/16-color/partial content; no fake moving progress; spinner ~10 fps with verb/object; long op shows stage at 5 s and still-working+cancel+logs at 30 s. | captions/source + motion captures |
| VB-042 | Bounded loops & interruption | Only bounded signal loop (max 3) and active spinner loop when work is running; every transition interruptible with input processed immediately; Esc/Enter during modal/animation acts current frame; at most 2 animated regions, 1 spinner per pane; frame-miss fallback collapses motion. | source review + interaction fixture |
| VB-043 | Flash/accessibility motion | No region flashes >3 times/s (all fixtures verified by frame timeline metadata); no full-screen flashing; motion is never the sole state cue; focus never moves under animation; theme switch instant/no replay. | motion manifest + captures |

#### E. Themes, contrast, and preview

| ID | Requirement | Pass predicate | Evidence |
|---|---|---|---|
| VB-044 | Four built-in themes | `qwan-dark`, `qwan-light`, `qwan-high-contrast`, `qwan-mono` each define all required canonical tokens/spacing/radii/type/motion/glyph values; dark matches §2.2; light matches §7.2 overrides with no gradients; HC/Mono match §7.3. | theme dumps + validation report |
| VB-045 | Aliases & unknown handling | Legacy names normalize per §7.1; unknown theme exits 3 (`E_CONFIG_INVALID`) listing available themes with no silent fallback; built-in names cannot be overridden by custom/plugin themes. | CLI fixture + theme loader source |
| VB-046 | High-contrast & mono behavior | HC: black canvas, pure white bold, yellow accent, white borders, no dim/gradients/animation, 16-color-first, thresholds in §11.1. Mono: zero SGR color codes, hierarchy via bold/reverse/underline/glyphs/markers, layout identical to color themes. | tier captures + SGR scan |
| VB-047 | Custom theme schema | TOML schema `qwan-studio-theme/1` validated as a whole: required fields, slug, mode, non-cyclic existing `base`, canonical token names, valid hex/x256/ansi16, contrast pairs, glyph ASCII/width/PUA checks, duration bounds, ≤64 KiB; errors `E_THEME_INVALID`/`E_THEME_CONTRAST` name file/key/expected/actual/nearest; invalid theme never changes active theme; precedence built-in<plugin<user<project per §7.4/§7.5. | validation fixtures + source |
| VB-048 | Active theme precedence & F2 | Precedence `--theme` > `QWAN_THEME` > project `ui.theme` > user `ui.theme` > default/`auto`; `F2` cycles built-ins+trusted custom for session only with named status/toast and no config write; Settings/`qwan config set` persist. Cache in shell state never overrides explicit config/env/flag. | precedence fixture + config write audit |
| VB-049 | Theme switch integrity | Switching theme/tier/ASCII repaints immediately with no motion/reflow; focus, selection, scroll preserved; every themed widget consumes resolver tokens so no stale color survives any switch. | before/after capture pairs (styles differ, layout identical) |
| VB-050 | Live preview | Settings/onboarding preview panel (top bar, sidebar, status, table row, score bar, status toasts, primary button, focused input, retrieval strip) updates immediately for candidate theme/tier/density; preview in actual current tier fallbacks; zero disk writes/plugin trust changes/state changes before Apply; validation errors inline blocking Apply; Apply persists atomically with restart-required signal; Esc/Cancel/navigation reverts with unsaved-change confirm; full-Studio preview mode shows banner and Esc reverts; preview discarded on close/crash. | preview fixture trace + write audit + captures |
| VB-051 | Contrast thresholds | `contrast-report.json` validates every pair in §11.1 for each theme × tier: body/primary ≥4.5:1 (target ≥7:1), subtle ≥3:1 non-essential only, text on accent/soft/selection ≥4.5:1, signal text ≥4.5:1, focus ring ≥3:1 against adjacent surfaces/fills, interactive boundaries/graph marks ≥3:1; HC meets ≥7 body/≥4.5 secondary+focus; light/dark failures rejected. No text over gradient/pattern; code tokens ≥4.5 on code.bg except non-essential comments ≥3:1. | `contrast-report.json` |

#### F. Neural retrieval network hero

| ID | Requirement | Pass predicate | Evidence |
|---|---|---|---|
| VB-052 | Station vocabulary | Nine stations `source, ingest, chunk, index, query, candidates, score, rag, explain` exist in fixed order with labels, glyph/ASCII, token, deep-link/station id, and shared snapshot source across hero/spine/screens; terminology matches §9.1. | snapshot/schema manifest |
| VB-053 | Station contract | Every station exposes availability enum (`available/empty/disabled/stale/error/loading/unavailable`), truthful headline, metric(s) or explicit unavailable, state word, age where applicable, primary action, error code when failed, aria label; identical availability in hero/spine/detail; no `None` coerced to 0/false/empty. | retrieval snapshot fixtures |
| VB-054 | Home large hero | At ≥100 cols Home shows headline truth sentence, 9-station network graph with truthful metrics at each, 2 recommended actions max + primary actions `Run a query / Add sources / Rebuild index`; stations keyboard-focusable in order with hover preview/click behavior; deterministic layout; no random particle/edge labels hidden; empty/no-project variants use proper empty state not fake graph. | Home captures (5 sizes/themes) |
| VB-055 | Spine behavior | Persistent spine matches §9.4 matrix; compact/compressed/status-chip degradation at 100/60/48 cols; active station marked `▌`/`>` + bold; failed/stale states show `✕`/`!` + word; focusable station navigation via Left/Right+Enter and palette; read-only (never starts jobs); unavailable service shows explicit error/doctor link. | spine captures across screens/sizes |
| VB-056 | Query working hero | At ≥100 cols Query screen shows composer+scope/settings summary, candidates table with rank/id/score/breakdown/state, selected score breakdown with labeled components+weights+provenance+versions+latency, grounding badge, grounded answer with citations, evidence line, and trace access; at narrow widths stacked composer/answer/list/drawer preserves all actions/access; running query keeps prior results labeled/indeterminate with cancel; superseded results labeled with old query. | Query captures at all sizes/themes/states |
| VB-057 | Per-screen visibility matrix | Every screen row in §9.4 provides required hero/spine/panel content and minimum narrow representation; all screens derive station state from shared snapshot; unavailable retrieval shows explicit error/doctor link not zeros; Chat/Run contextual citations/grounding present; Inspect Index/Graph lens; Doctor retrieval checks; Settings retrieval knobs; Plugins permissions; Onboarding preset; notifications link stations. | per-screen + per-state captures |
| VB-058 | Score explainability | ScoreBreakdown shows lexical/semantic/fusion/rerank raw+normalized values, weights+source, labeled bars with numeric values; unavailable component shown `unavailable (not configured)` not 0; partial decomposition marked `partial` with known/unknown listed; values have consistent scale labels; sorting deterministic with stated tie-break. | score fixtures/captures |
| VB-059 | Provenance & citations | Each candidate/citation exposes source path, document id, chunk id, span, hash prefix, snippet; DocumentPreview opens cited span highlighted and handles missing/changed source with `stale` label; `[n]` citations numbered and resolvable; copy path/citation available; no dead/blank preview. | retrieval fixtures + captures |
| VB-060 | Grounding & evidence | GroundingBadge distinguishes `grounded`, `partial`, `ungrounded`, `check_failed`, `off` with glyph+word; EvidencePanel maps each claim to citation numbers and `supported/unsupported/contradicted/not_checked`; unsupported claims visible inline; RAG off never displays grounding badge as if answer generated; answer cancellation labeled partial. | grounding fixtures/captures |
| VB-061 | Pipeline trace | PipelineTrace lists stages normalize→lexical→semantic→fusion→rerank→context pack→answer with duration, input/output counts, parameters, skipped/disabled markers, warnings/errors, expandable raw events; errors carry code; trace from old index labeled stale; stage failure isolated. | trace fixtures/captures |
| VB-062 | Reproducibility record | Explain/Query provide retrievable record summary (index id/version, embedding/reranker/generator model ids, config snapshot hash, normalized query/scope, timestamp, tie-break rule) with Copy record JSON + local Export trace; deterministic ordering documented; nondeterminism labeled if present. | fixture + source/export manifest |
| VB-063 | Stage controls | Every stage control in §9.6 exists with keyboard+mouse+palette parity: source add/remove/rescan; ingest start/pause/resume/retry/cancel/clear/inspect; chunk browse/preview; index build/verify/rebuild/delete/export; query run/cancel/rerun/scope/history; candidate sort/filter/select/copy; RAG toggle/regenerate/stop/partial; explain trace/feedback. Mutations require confirm w/ scope+count; no silent index mutation from settings; rerun-after-settings change notice visible; refresh preserves focus/selection. | capability manifest + interaction captures |
| VB-064 | Workflows & hero accessibility | Six workflows §9.7 are completable keyboard-only and mouse-only (except text entry) under 80×24 in mono/reduced; hero exposes single accessible summary + per-station roles and throttled live announcements; list fallback `L`/palette auto in screen-reader/narrow(<60)/render-error and contains identical metrics/actions; ASCII edges `->`, bars `[####----]`; reduced motion freezes edges with `live`/`idle` text; no overlaps at 48×16. | workflow captures + accessible summaries |
| VB-065 | Data contracts & anti-lying | View models implement §9.9 types/protocol semantics (snapshot/query/explain/jobs/feedback/export/subscribe, cancellation terminal, no UI blocking IO, None never faked, staleness single-sourced); metric rules §9.10 hold (counts at timestamp, estimated labeled, latency/score scale labels, demo stamps, retrieval-off no badge, no fixture data in live UI). | schema/source review + captures |

#### G. Empty, loading, error, help, and notifications

| ID | Requirement | Pass predicate | Evidence |
|---|---|---|---|
| VB-066 | Voice & microcopy | Copy follows §8.1/§8.7: sentence case, no exclamation, fact→cause→action, concrete object names, no blame, no unqualified "failed", local/offline claims only where true, no "Oops"/lorem/TODO. | capture copy audit |
| VB-067 | Empty states | Every empty-capable pane has taxonomy-correct title, guidance, primary action/hint, semantic glyph; no blank pane/sad face/fake rows/zero charts as data; no-results includes query/filters and reset; no-index has build CTA; no-project has init/open. | screen state captures |
| VB-068 | Loading states | No full-screen spinner during running-app refresh; previous content retained on refresh with inline spinner+verb after 150 ms; first-load skeleton/spinner per §6.5; long ops show stage/determinate progress/elapsed/cancel; Cancel honest (`cancelling…`→`cancelled`, partial labeled); no fake progress; 5 s/30 s escalation. | loading fixtures/captures |
| VB-069 | Error anatomy & containment | Every error shows code + plain headline + what happened + consequence + next action + Copy details where technical; inline validation under field with `!`; pane ErrorPanel has Retry only if retryable/Open logs; plugin/widget errors contained; tracebacks only in logs; cancellation not error; sticky error toast/notification; integrity/permission/offline specifics per §8.4; no secrets in copy. | error fixtures/captures |
| VB-070 | Confirmations & notifications | Destructive confirms state object+count+consequence+reversibility, default Cancel, verb button label, typing-confirm only catastrophic; success is toast/status not modal; toasts max 4 newest top, error sticky, warning 6 s, info/success 4 s, dwell pauses in modal, no focus steal, reachable via F8/palette; status transient 4 s/errors persist; every toast reachable and readable. | notification fixtures + captures |
| VB-071 | Help & discoverability | Help overlay reachable `?`/F1/palette on every screen with tabs Overview/Navigation/Screen/Commands/Mouse & Keys, searchable, live effective keymap/keybinding remap reflected, screen summary + 3–5 key hints present, every action has palette entry+description+effective keys, error code has help topic, tooltip never sole route, deep help is local/offline; Commands tab renders palette schema. | help captures + `keymap-parity.json` |
| VB-072 | Palette contract | Palette matches §10.2: entry schema fields/stable ids, group order, search/filter/highlight non-color, empty query Recent+Go+Help, disabled commands show reason and don't execute, destructive commands confirm before action, argument commands open prefilled input, errors become sticky toast/log, stays usable on background updates without moving selection, virtualized ≥1,000 entries, input keeps protected keys. | palette fixtures/captures |

#### H. Commands, installer, onboarding, persistence

| ID | Requirement | Pass predicate | Evidence |
|---|---|---|---|
| VB-073 | `qwan-studio` / `qwan studio` parity | `qwan-studio`, `qwan studio`, TTY `qwan` open identical Studio routes/capabilities; `qwan-tui` alias matches; `--help`/`--version` work without Textual/TTY; non-TTY/plain prints plain summary/hints and never alternate-screen codes, exit 12 when interactive requested; no startup auto-compile/train/ingest/query/network; explicit missing `--model`/`--spec` exits 4. | CLI contract fixtures + help output |
| VB-074 | Studio routes & flags | All `--route`/`--screen` entries in §10.1 (including retrieval/query/ingest/corpus/index/doctor/settings/onboarding and legacy spellings) resolve correctly; `--station` validates and implies retrieval; unknown station/route exits 2 listing valid values; flags `--theme --density --color --ascii --no-motion/--reduced-motion --no-state --screen-reader --print-route` exist, documented, validated, conflict-handled; completions share route/station schema. | route manifest + CLI/help fixtures |
| VB-075 | CLI/Studio parity hints | Every Studio empty/error/help hint with a CLI equivalent names a real command/flag validated against `cli-commands.md`; Studio write actions have documented CLI equivalents where they exist; `QWAN_STUDIO_COMMAND` used only as installer spec allows; no external busybox shell-out; no network AI/telemetry across Studio/CLI surfaces. | help/error copy fixtures + static scan |
| VB-076 | Installer contract | Install/update satisfies `installer-spec.md` invariants: prebuilt only, no compiler/package-index/model/network-AI downloads, offline `--artifact-url`/`--release-url` local paths, checksum never disabled/signature policy, verify-before-extract, atomic single-pointer activation with rollback on any failure, idempotent rerun/no duplicate dirs/rc/completions, integrity failure exit 8 leaves prior install untouched, no root for normal install, completion/PATH semantics, uninstall and rollback reversible. | installer static/spec conformance artifacts |
| VB-077 | Post-install, doctor, no launch mutation | Installer probes `qwan-studio --version`/`--help` in installed payload and `qwan --version` same version tree; first-run read-only self-check routes failures to Doctor not crash; Doctor includes Studio group (TUI stack, color/ASCII capability, config/state perms, theme validation, retrieval backend/index, local tools) with `--plain/--json/--no-color/--no-network/--no-tui`; `qwan studio` launch writes nothing except allowed shell state and never installs plugins/config/updates. | installer/doctor/launch audit |
| VB-078 | Uninstall/update messaging | Uninstall lists exactly installer-owned removals and preserved user config/state/projects/indexes/models, requires confirmation or `--yes`, idempotent; update is explicit with dry-run/plan, installer copy follows §8 voice, no ANSI art/marketing/secrets, PATH/completion warnings give exact remediation and don't discard verified install. | policy text audit + fixtures |
| VB-079 | Onboarding flow | Six steps in order (Welcome/truth, Project, Preset incl. retrieval-first, Retrieval setup, Theme/density with live preview, Ready/trust summary) with specified controls/back/skip; no silent overwrite; preset writes only listed keys/scopes; project init delegates to same service as `qwan init`; retrieval preset RAG off default, no downloads/backend claims when unavailable; finish writes atomically + marker + applies session + navigates + success counts; write failure stays on Ready with inline retry; fully keyboard/ASCII/mono/reduced at 48×16; no modal trap; local-only no network. | onboarding fixtures/captures + write audit |
| VB-080 | Onboarding state & rerun | Progress persisted at state-dir `studio/onboarding.json` schema 1 with atomic writes, no secrets; completed only after Finish (or explicit Skip with skipped flag), abandonment saves/resumes unless `--no-restore/--no-state`, malformed marker ignored with diagnostic and never blocks launch; `Skip setup` rules; rerun prefills, says `Existing project · review and update`, never removes unchanged keys/files, Back disabled after project creation with reason. | state fixtures + source |
| VB-081 | Persistence & secrets separation | State vs config paths per §12.4; project config never mutated by navigation/preview; theme/density live preview no writes; atomic temp+replace writes; permission errors produce `E_PERMISSION`/exit 6 with remediation; `--no-state` writes nothing; shell state contains no secrets; shell state cache never overrides explicit config/env/flag. | write audit + fixtures |
| VB-082 | About/version/help parity | About shows `qwan-studio <version>` from same source as `--version`, active theme/density/tier/ASCII/motion, state/config paths, copyable doctor hint; Help Commands tab and `--help` derive from shared route/keymap/palette schemas (no hand-copied divergence). | metadata comparison + capture |

#### I. Accessibility and integrity

| ID | Requirement | Pass predicate | Evidence |
|---|---|---|---|
| VB-083 | Keyboard-only & focus | Every function in §11.2 operable keyboard-only with no trap at 48×16–120×36; focus order reading order; `Tab`/`Shift-Tab`/`F6`/modal trap/restore per §4.5; focus-visible cues always drawn; no bare-letter screen shortcut fires in text entry except protected globals; vim optional never strands user; horizontal detail/wrap access. | keyboard traversal fixtures + focus captures |
| VB-084 | Screen-reader semantics | Every interactive/meaningful element has accessible name (`aria_label`), role, description/state in words; summaries for tables/charts/progress/hero/spine; live announcements for screen/job/query/error/save/modal throttled ≤0.5 Hz text/2 s progress with no per-frame spam; dialogs label+describe+focus restore; errors invalid+summary+focus first invalid; screen-reader mode linear fallback/AI reduced motion; plain `--no-state`/`--plain` output retains information without exclusive graphic/color channel. | accessible-summary manifest + fixture output |
| VB-085 | Data viz/table accessibility | Every chart has title/units/summary or toggleable table; axes labeled; series markers/patterns/labels; missing/estimated/stale labeled; tables semantic headers, sort words, row counts, keyboard navigation, full-value detail/copy; retrieval score/trace/grounding numeric text equivalents present; color-only heatmaps/graphs fail. | chart/table fixture captures + summaries |
| VB-086 | Forms, targets, timing | Fields have visible labels, helper text, caret, inline error, preserved data; disabled/read-only text; destructive default Cancel/no timed auto-confirm; pointer targets full row or ≥3 rows; hover supplementary only; reduced-motion no motion dependency; no flashing >3/s; time-limited UI never sole access path (toasts in history, errors sticky, deadlines shown/extendable/restartable). | forms/interaction fixtures + motion timeline |
| VB-087 | Tier/theme/ASCII completeness | Every screen fully comprehensible in 16-color, mono, ASCII, `NO_COLOR`, `qwan-high-contrast`, reduced motion at 48×16 and 80×24; state words present when colors removed; status/selection/error/focus/chart markers survive; layout geometry stable across themes. | complete tier/theme/ASCII capture matrix |
| VB-088 | Accessibility waivers | No MUST-level waiver exists; every SHOULD-level deviation recorded in `waivers.md` with item, reason, and follow-up owner; no waiving keyboard/mouse parity, contrast minimums, color-independence, motion-off, or 48×16 completeness. | `waivers.md` + `results.json` |
| VB-089 | No stubs/placeholders | Static scan finds no `TODO`, `FIXME`, `XXX`, lorem, "coming soon", empty handlers/key actions, placeholder-only screens, dead buttons, stub palette entries, or hardcoded fake datasets in shipped Studio UI; widget states/docs are complete (no TODO in spec, code, fixtures). | static scan + source review |
| VB-090 | No network AI/telemetry | Static scan/audit confirms no third-party AI SDKs/endpoints, hosted inference, telemetry/analytics, automatic model/theme/plugin download, or remote help URL in Studio UI; optional local endpoints only explicit config; feedback/query/trace/export stays local. | static scan + dependency manifest |
| VB-091 | Authority & change control | Conflicts resolved in order §12.6; Run 4 Studio behavior conforms to `studio-design.md` and non-UI contracts to `installer-spec.md`/`cli-commands.md`; deviations recorded with section/reason; aliases only for legacy names; no second token/widget/theme vocabulary; stable public ids follow contract. | conflict/alias audit |
| VB-092 | Import laziness & non-TUI paths | Core view models/widget specs/tokens/glyph/keymap schemas import without Textual/Rich; `--help`, `--version`, `--plain`, `doctor --plain/--json`, palette/help/commands schema generation, and fixture snapshots work without Textual or a TTY; missing Textual exits 12 with diagnosis for interactive mode. | import/CLI static checks |
| VB-093 | Deterministic fixture reproducibility | Re-running fixture capture on same commit yields identical CellSnapshot JSON and `manifest.json` fixture hash (after documented timestamp/path injection normalization); no unordered-set/random ids/wall-clock in rendered output; fixture renderer needs no live backend/network. | rerun hash comparison |
| VB-094 | Evidence completeness | Evidence bundle contains `manifest.json` (commit + fixture manifest hash + tool version), `results.json`, every cited capture/artifact, empty or justified `waivers.md`, and `signoff.md`; all cited paths exist; no stale commit; A49 approval present for A50. | bundle validation + signoff |
| VB-095 | Cross-screen consistency | Same widget/state/component renders consistently (tokens, labels, spacing, glyphs) across screens except documented layout-only differences; station/spine/index health consistent everywhere; global status/key hints derived from live state; focus/selection persistence keys do not collide; screen titles/breadcrumbs match route schema. | cross-screen comparison |
| VB-096 | No regressions to non-Studio CLI | Studio spec changes do not alter non-Studio CLI output/exit contracts (`docs/spec/cli-*.md`); shared design tokens bridge preserves existing CLI theme/color behavior and `--plain`/JSON outputs; installer/CLI entry points keep documented exit code table. | cross-spec checklist + CLI output fixtures |
| VB-097 | Real-data truth in screens | Screen fixtures verify honest states: cold/no-project does not fake graph; RAG off no badge; stale index age/`stale` badge in hero/spine/Index/Query; failed ingest item code+retry; empty query filters+reset; progress percent/count real; no `N/A`/`None`/`undefined`/raw tracebacks; demo/mock labeled. | screen state captures |
| VB-098 | Visual polish bar | No clipped/overlapping text, stray border artifacts, orphaned controls, misaligned numeric columns, truncated state words/codes, unlabeled graphs/charts, or asymmetric pane spacing at any required size/theme; primary action and current station visually lead without decoration; hierarchy comes from typography/spacing/surface per §1. | visual review of all captures |
| VB-099 | Retrieval-first narrative | Home/Query/Help/Onboarding tell one coherent local retrieval story: onboarding sets retrieval defaults, Home hero leads with network truth + next actions, Query explains candidate→score→grounding→trace, empty/error states guide back to ingest/index, Doctor/Settings/Plugins cover retrieval dependencies/permissions. | narrative review + captures |
| VB-100 | Gate record complete | `signoff.md` records gate name (A49/A50), commit SHA, fixture manifest hash, execution date, environment/method, pass/fail/waived counts, each FAIL ID with blocking rationale, each waiver ID + owner, accessibility sign-off, retrieval sign-off, and final decision (`PASS` only if zero unresolved FAIL). | `signoff.md` |

### 13.4 Gate decision rules

1. A49/A50 produce `results.json` with one row per VB-001…VB-100:
   `{"id":"VB-001","status":"PASS|FAIL|WAIVED|N/A","evidence":["..."],"note":"..."}`.
   `N/A` is allowed only for a check with no applicable artifact and must cite
   why; MUST-level checks in §13 are otherwise PASS/FAIL. `WAIVED` is allowed
   only for SHOULD sub-clauses and must appear in `waivers.md` with owner and
   follow-up.
2. Any FAIL on a MUST item blocks the gate. Any missing evidence path blocks
   the gate. Any stale manifest commit blocks the gate.
3. A50 PASS requires: A49 PASS recorded for the same commit/fixture manifest
   hash, zero open FAIL, zero MUST-level waivers, complete evidence bundle,
   and both accessibility and retrieval sign-offs.
4. Gate re-runs after fixes use a new `<run>` evidence directory and preserve
   the prior run; no artifacts are overwritten in place.
5. Waivers expire; a waived SHOULD item must have an owner and target
   milestone in `waivers.md` and is re-checked at the next gate run.

### 13.5 Sign-off template (`signoff.md`)

```markdown
# Studio Visual Bar Sign-off

- Gate: A49 Visual QA | A50 Integration/Ship
- Commit: <full git sha>
- Fixture manifest hash: <sha256>
- Run directory: docs/swarm/evidence/<gate>-<run>/
- Date (UTC): <ISO-8601>
- Executor / reviewer: <agent / role>
- Method: static inspection + deterministic fixture renderer (no network/TUI backend)
- Tool/fixture version: <version>

## Summary
- Checks: 100 total · <n> PASS · <n> FAIL · <n> WAIVED · <n> N/A
- Blocking failures: <VB-ids or none>
- Waivers: <VB-ids with owner or none>

## Required sign-offs
- Accessibility (§11): PASS / FAIL  — evidence: contrast-report.json, keyboard/a11y fixtures
- Retrieval hero (§9): PASS / FAIL  — evidence: retrieval fixtures at all required sizes
- Layout/responsive (§4): PASS / FAIL
- Motion (§6): PASS / FAIL
- Themes/contrast (§7, §11.1): PASS / FAIL
- Widget inventory/states (§5): PASS / FAIL
- Commands/installer/onboarding (§10): PASS / FAIL
- Evidence completeness (§13.1): PASS / FAIL

## Decision
- A49: PASS | BLOCK
- A50: PASS | BLOCK
- Conditions: <none or exact follow-ups>
```

A gate without this record, or with a PASS containing any unresolved FAIL or
missing evidence, is invalid and blocks Run 4 delivery.










