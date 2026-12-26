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

