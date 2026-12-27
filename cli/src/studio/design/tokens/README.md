# Studio Design Tokens (`studio.design.tokens`)

Pure-Python (stdlib only) design-token package for QWAN Studio: browser,
Textual TUI and plain-terminal views share one vocabulary. Rich/Textual are
never imported; exports are strings/maps ready to hand to those libraries.

```python
from studio.design.tokens import (
    ColorTier, Density, get_theme, theme_from_env,
    state_glyph, progress_bar, quantize, contrast_ratio,
    css_variables, render_css, textual_variables, render_textual_css,
    rich_style, rich_styles, gradient_rule, validate_all,
)

theme = get_theme("dark", density="comfortable", tier=ColorTier.ANSI256)
theme.color("accent")            # Color (quantised)
theme.state("error")            # StateColor(fg, bg, tokens, label)
theme.interaction_state("focus") # InteractionState(fg/bg/border tokens, glyph)
theme.interaction_colors("focus")# resolved {fg, bg, border} Colors
theme.retrieval("graph")        # category Color
theme.shadow_css("md")          # CSS shadow for this theme
theme.css_variables()           # --qw-* names without '--'
theme.textual_variables()       # $qwan-* names without '$'
```

## Modules

| module | contents |
|---|---|
| `color.py` | `Color` (hex/rgb/rgba/named, alpha compositing, WCAG contrast, `hex`/`css`), `ColorTier` (`truecolor`/`ansi256`/`ansi16`/`monochrome`), `quantize`, `contrast_ratio`, `ensure_contrast`, `detect_color_tier`. |
| `palette.py` | Raw ramps (`ink`, `paper`, `mint`, `sky`, `violet`, `amber`, `rose`, `coral`, `orange`, `emerald`, `slate`); `ThemeName` (`dark`, `light`, `high-contrast`, `mono`); semantic tables per theme; retrieval categories; state/status-bar/focus colours; gradients (`signal`, `progress`, `retrieval`); aliases. |
| `states.py` | Interaction-state token map: `INTERACTION_STATES`, `interaction_state(name)`, `interaction_state_colors(name, theme)`, `InteractionState` (fg/bg/border tokens, glyph, ASCII marker, focus/interactive flags). Covers `default`, `hover`, `focus`, `active`, `selected`, `disabled`, `loading`, `error`, `empty`. |
| `typography.py` | `TYPE_SCALE` (`display` … `brand`, rem/px, weights, line heights, tracking), font stacks, `TERMINAL_ROLES` (brand, title, eyebrow, body, code, keycap …). |
| `scales.py` | `SPACING_PX`/`SPACING_NAMED` (4/8/12/16/24/32/48/64), radii, shadows/elevation, z-layers, `Density` (`compact`/`comfortable`) metrics (px + terminal cells), layout geometry. |
| `motion.py` | `DURATION_MS` (`instant 60`, `fast 120`, `base 180`, `slow 280`, `slower 450`), `EASINGS` with cubic-bezier evaluator, component recipes, `TRANSITIONS` primitives (`fade`, `slide`, `pop`, `expand`), toast dwell times, reduced-motion detection. |
| `themes.py` | `Theme`, `ThemeManager`, env detection (`QWAN_THEME`, `QWAN_DENSITY`, `QWAN_COLOR`), dotted `token_value` access, interaction-state accessors and `token_catalog`. |
| `glyphs.py` | State glyphs with words/ASCII, component glyphs/icons, rounded/ASCII boxes, spinners, progress bars, retrieval glyphs. |
| `export.py` | `TerminalStyle`/Rich style strings, ANSI sequences, `--qw-*` CSS variables/stylesheet (includes browser `tokens.css` aliases), `$qwan-*` Textual variables/stylesheet, gradient CSS/cells/rules. |
| `assets.py` | Loads the canonical JSON token mirrors (`load_token_json`, `load_all_tokens`, `token_json_path`), rebuilds them from live tables (`snapshot_tokens`) and reports drift (`validate_json_assets`). |
| `validation.py` | `validate_all`, `validate_theme`, `assert_valid`, per-area `check_*` functions (including `check_assets` for JSON mirror parity) and `ValidationReport`. |
| `*.json` | Canonical JSON mirrors of `colors`, `type-scale`, `spacing`, `radius`, `elevation`, `motion`, `density` and `states` for tooling/docs/browser parity; validated against the Python tables. |

## Semantic colour tokens

Each theme defines every role in `SEMANTIC_TOKENS`:

- **Surfaces:** `background`, `background_alt`, `surface`, `surface_raised`,
  `elevated`, `inset`, `hover`, `active`, `overlay`, `scrim`, `glass`,
  `topbar_bg`.
- **Borders:** `border_subtle`, `border`, `border_strong`, `border_accent`.
- **Ink:** `text`, `text_muted`, `text_subtle`, `text_inverse`,
  `text_on_accent`, `link`.
- **Accent:** `accent`, `accent_hover`, `accent_pressed`, `accent_contrast`,
  `accent_soft`, `accent_border`, `accent_glow`.
- **Signals:** `neutral`, `neutral_soft`, `info`, `info_soft`, `success`,
  `success_soft`, `warning`, `warning_soft`, `error`, `error_soft`.
- **Status bar:** `status_bg`, `status_fg`, `status_muted`, `status_ok`,
  `status_warn`, `status_error`, `status_info`, `status_idle`.
- **Focus/selection:** `focus`, `focus_ring`, `focus_soft`, `selection`,
  `selection_bg`, `scrollbar_track`, `scrollbar_thumb`,
  `scrollbar_thumb_hover`.
- **Code:** `code_bg`, `code_bg_header`, `code_border`, `code_text`,
  `code_muted`, `code_keyword`, `code_string`, `code_number`, `code_comment`.
- **Graph/viz:** `graph_canvas`, `graph_grid`, `graph_edge`,
  `graph_edge_active`, `graph_selection`, `node_input`, `node_op`,
  `node_weights`, `node_attention`, `node_activation`, `node_output`,
  `node_control`, `node_const`, `viz_series2`, `viz_axis`.
- **Retrieval categories:** `retrieval_neural`, `retrieval_trace`,
  `retrieval_graph`, `retrieval_index` plus `*_soft` fills.
- **Elevation:** `shadow`.

Aliases such as `warn`→`warning`, `danger`→`error`, `bg`→`background`,
`primary`→`accent`, `text_primary`→`text`, kebab-case, and `BG_CANVAS`-style
names are normalised by `normalize_token`.

## Theming and tiers

- `ThemeName`: `dark` (default), `light`, `high-contrast`, `mono`.
- `Density`: `compact`, `comfortable` (default).
- `ColorTier`: `truecolor`, `ansi256`, `ansi16`, `monochrome`. Translucent
  roles composite over the resolved surface before quantisation; transparent
  roles (`scrollbar_track`) stay transparent.
- `get_theme(name, density, tier)` builds a `Theme`; `theme_from_env()` reads
  `QWAN_THEME`/`QWAN_STUDIO_THEME`, `QWAN_DENSITY` and `QWAN_COLOR`.
- `ThemeManager` holds the active theme and notifies subscribers on change.

## Scales at a glance

| scale | values |
|---|---|
| spacing | 4 px grid: 0, 4, 8, 12, 16, 20, 24, 28, 32, 40, 48, 64, 80. T-shirt: `xs=4`, `sm=8`, `md=16`, `lg=24`, `xl=32`, `2xl=48`, `3xl=64`. Terminal cells: 0–4. |
| typography | `2xs 11px` … `4xl clamp(36px, 4vw, 52px)`; terminal roles carry tone + attrs only. |
| radius | `none 0`, `xs 4`, `sm 6`, `md 8`, `lg 12`, `xl 16`, `2xl 22`, `full/pill 999` px. |
| elevation | `xs`, `sm`, `md`, `lg`, `glow`; themes high-contrast/mono emit no shadow and fall back to borders/scrim (`elevation_hint`). |
| motion | `instant 60`, `fast 120`, `base 180`, `slow 280`, `slower 450` ms; easings `standard`, `out`, `in`, `spring` (browser only), `linear`, `none`; reduced motion → 0 ms. |
| density | `compact`: tighter padding/control heights and 75 % scaled spacing; `comfortable`: studio defaults. |

## CSS / Textual / Rich export

- `css_variables(theme, tier, density)` returns keys like `qw-accent`,
  `qw-bg-canvas`, `qw-space-4`, `qw-radius-md`, `qw-shadow-md`,
  `qw-dur-fast`, `qw-ease-out`, `qw-retrieval-neural`, `qw-status-bg`.
  `render_css` wraps these in `:root[data-theme="…"]` blocks plus optional
  reduced-motion media query and base rules.
- `textual_variables` / `render_textual_css` produce `$qwan-*` variables,
  standard Textual aliases (`primary`, `surface`, `error`, `footer-key-*` …),
  and optional base widget rules. `textual_declaration_block` emits the bare
  `$name: value;` lines.
- `terminal_style` / `rich_style` / `rich_styles` / `state_style` /
  `terminal_role_style` / `text_style` produce Rich style strings or
  `TerminalStyle` objects (`.rich_style()`, `.textual_style()`,
  `.ansi_prefix(tier)`, `.apply(text, tier)`).
- `gradient_rule` / `gradient_cells` / `gradient_css` implement the three
  documented gradient uses. Truecolor samples stops; 256 snaps cells; 16 and
  monochrome collapse to a solid accent; reduced motion collapses too.

## JSON mirrors

Python modules remain the runtime source of truth; the JSON files beside them
mirror the tables for tooling, documentation generators and browser parity:

| file | schema | mirror of |
|---|---|---|
| `colors.json` | `qwan.studio.tokens.colors/1` | raw ramps + complete semantic palette per theme |
| `type-scale.json` | `qwan.studio.tokens.type-scale/1` | font stacks, sizes, roles, terminal roles |
| `spacing.json` | `qwan.studio.tokens.spacing/1` | spacing grid/named/cells, breakpoints, z-layers, layout metrics |
| `radius.json` | `qwan.studio.tokens.radius/1` | radii scale and aliases |
| `elevation.json` | `qwan.studio.tokens.elevation/1` | shadow tokens, per-theme RGB/alpha, terminal hints |
| `motion.json` | `qwan.studio.tokens.motion/1` | durations, easings, component recipes, transition primitives, dwell/cadence |
| `density.json` | `qwan.studio.tokens.density/1` | compact/comfortable px + terminal-cell metrics |
| `states.json` | `qwan.studio.tokens.states/1` | runtime states, status-bar keys, retrieval categories, interaction states |

```python
from studio.design.tokens import (
    load_token_json, snapshot_tokens, validate_json_assets, token_json_path,
)

spacing = load_token_json("spacing")          # or "spacing.json"
payload = snapshot_tokens()                   # rebuild all 8 mirrors from Python
assert validate_json_assets() == []           # drift report (empty = clean)
```

`check_assets()` is part of `validate_all()` / `validate_theme()`, so any
mismatch between a JSON mirror and the Python tables is a validation error.
JSON colours use `#rrggbb` for opaque values and `rgba(r, g, b, a)` for
translucent roles, matching `Color.css`.

## Validation

`validate_all()` runs palette, theme completeness/contrast, typography, scale,
motion (including transition primitives), gradient, glyph, tier, export and
JSON-mirror asset checks. `assert_valid()` raises `ValueError` with formatted
errors. `validate_theme(name)` validates a single theme plus shared scales and
assets. Warnings indicate values below recommended Studio targets but valid;
errors indicate broken invariants.

## Integration notes

- Import path: `cli/src` on `PYTHONPATH` (namespace package
  `studio.design.tokens`; no `studio/design/__init__.py` is required).
- Browser `studio/src/design/tokens.css` and this package intentionally stay
  independent sources; `css_variables()` exposes compatible `--qw-*` names and
  the same dark/light values. Theme names `high-contrast` and `mono` are
  terminal-oriented additions.
- Do not hard-code hex values or durations in views; resolve through
  `Theme`/`semantic_css_value`/`textual_variables` so theme switches need no
  re-layout.
