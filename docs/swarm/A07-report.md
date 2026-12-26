# A07 Report — Design Themes (Run 2, CLI)

Status: complete. All code lives under `cli/src/design/themes/`; this report is
`docs/swarm/A07-report.md`. Per swarm rules no compile, build, run, test,
check, lint, or git command was executed. Verification was limited to source
inspection and cross-file consistency review. No third-party imports are
required at module import time; Rich is imported lazily only when a Rich
`Theme`/`Style` object is requested.

## Shipped files

| file | contents |
|---|---|
| `__init__.py` | Public API re-exports and `__version__` (`"1.0.0"`). |
| `color.py` | Immutable `Color` (hex 3/4/6/8, `rgb()`, `rgba()`, `hsl()`, named colours, RGB tuples), alpha compositing, mixing, WCAG relative luminance and contrast ratio, redmean distance, XTerm 16/256 palettes, nearest-index quantisation, `ColorMode` (`truecolor` / `256` / `16`). |
| `tokens.py` | Canonical semantic token vocabulary (`TOKEN_SPECS`, 74 tokens), groups, aliases, A02-style extraction/mapping (`map_semantic_tokens`, `extract_token_mapping`, `canonical_token_name`). |
| `builtin.py` | Complete data for 5 built-in themes: `default-dark`, `default-light`, `high-contrast`, `nord`, `solarized-light` (all 74 canonical tokens each). |
| `theme.py` | `Theme` value object with normalisation, alias lookup, mapping access, quantization (`quantized_tokens`/`quantized_color`), contrast helpers, serialisation (`to_dict`), `with_tokens`, `theme_from_mapping` A02 bridge. |
| `validation.py` | `Severity`, `ValidationIssue`, `ValidationReport`, `ThemeValidationError`, WCAG contrast rules, truecolor + 256/16 fallback contrast checks, raw-data validation (`validate_theme`, `validate_theme_data`, `assert_valid_theme`). |
| `loader.py` | Stdlib JSON loader, TOML-ish parser (tables, dotted keys, strings, arrays, inline tables, comments), inheritance (`extends`), `ThemeRegistry`, `ThemeLoader`, custom-theme discovery, `load_theme_file`/`load_theme`, `load_theme_string`, `parse_theme_data`, `discover_theme_files`, `load_discovered_themes`. |
| `quantize.py` | Theme/token/palette quantisation wrappers, `palette_for_mode`, `palette_index`, `format_terminal_color` (SGR foreground sequences), re-exports of colour tables. |
| `css.py` | CSS custom-property generator (`--qw-*`), multi-theme stylesheet, Textual TCSS variable/rule generator (`$primary` etc. + `$qw-*`), Rich style strings, lazy Rich `Theme`/`Style` builders and `apply_rich_theme`. |
| `manager.py` | `ThemeManager` / `ActiveThemeManager`, terminal capability detection (`detect_color_mode`), active theme switching/cycling/light-dark toggle, listeners, global accessors (`get_theme_manager`, `get_active_theme`, `set_active_theme`, `get_color`, `active_css_variables`, …). |

This report replaces the Run 1 A07 tokenizer report at the same path for Run 2.

## Built-in themes

| name | label | mode | aliases |
|---|---|---|---|
| `default-dark` | QWAN Dark | dark | `default`, `dark`, `qwan-dark`, `qwan` |
| `default-light` | QWAN Light | light | `light`, `qwan-light` |
| `high-contrast` | High Contrast | dark | `hc`, `contrast`, `high_contrast`, `accessible` |
| `nord` | Nord | dark | `nord-dark`, `arctic` |
| `solarized-light` | Solarized Light | light | `solarized`, `solar`, `paper` |

`default-dark` / `default-light` mirror the Studio design system palette
(minus browser-only shadows); `high-contrast` uses pure black/white with
yellow accent and black accent foreground; `nord` and `solarized-light` are the
two bonus themes.

## Semantic token vocabulary (74 tokens)

Groups: `surface` (12), `border` (4), `text` (7), `accent` (7), `status` (13),
`code` (13), `graph` (13), `interactive` (5).

- Surfaces: `bg.canvas`, `bg.canvas-alt`, `bg.surface`, `bg.surface-raised`,
  `bg.elevated`, `bg.inset`, `bg.hover`, `bg.active`, `bg.overlay`, `bg.scrim`,
  `bg.topbar`, `bg.glass`
- Borders: `border.subtle`, `border.default`, `border.strong`, `border.accent`
- Text: `text.primary`, `text.muted`, `text.subtle`, `text.inverse`,
  `text.on-accent`, `text.link`, `text.disabled`
- Accent: `accent.default`, `accent.hover`, `accent.pressed`,
  `accent.contrast`, `accent.soft`, `accent.border`, `accent.glow`
- Status: `info.default/soft/border`, `success.default/soft/border`,
  `warning.default/soft/border`, `danger.default/soft/border`, `neutral.soft`
- Code: `code.bg`, `code.bg-header`, `code.border`, `code.text`, `code.muted`,
  `code.keyword`, `code.string`, `code.number`, `code.comment`,
  `code.function`, `code.type`, `code.operator`, `code.variable`
- Graph: `graph.canvas`, `graph.grid`, `graph.edge`, `graph.edge-active`,
  `graph.selection`, `graph.node-input/op/weights/attention/activation/output/control/const`
- Interactive: `focus.ring`, `selection.bg`, `scrollbar.track`,
  `scrollbar.thumb`, `scrollbar.thumb-hover`

All are required for a complete theme; extra custom tokens are preserved
under their normalised dotted name and included in generated CSS/Rich/Textual
output.

### A02 compatibility

A02 (`cli/src/design/tokens/`) had not landed when this package was written,
so mapping is adapter-based rather than a hard import:

- `canonical_token_name(name)` normalises camelCase, `_`, `-`, `/`, spaces,
  prefixes (`color.`, `theme.`, `qw.`, `semantic.`, `token.`) and common
  synonyms into canonical tokens. Examples: `surface-canvas` → `bg.canvas`,
  `foreground`/`fg`/`ink` → `text.primary`, `primary` → `accent.default`,
  `error`/`danger` → `danger.default`, `syntax.keyword` → `code.keyword`,
  `graph.node.input` → `graph.node-input`, `focus-ring` → `focus.ring`.
- `map_semantic_tokens(source)` accepts flat mappings, nested mappings
  (`{"bg": {"canvas": "#..."}}`), mappings of `Color` values, wrappers with a
  `tokens`/`colors`/`semantic` key, sequences of `{name, value}` mappings, and
  dataclass-like token objects exposing `.name`/`.token`/`.key` and
  `.value`/`.color`/`.hex`.
- `theme_from_mapping(name, tokens, mode=...)` creates a `Theme` directly from
  an A02 token map.
- If A02's final names differ, adding aliases in `TOKEN_ALIASES`
  (`tokens.py`) is the single place to update; theme files and built-ins are
  all authored in canonical names.

## Theme file format and discovery

JSON (`.json`) or TOML-ish (`.toml`, `.tml`, `.conf`, `.theme`) files. Example:

```json
{
  "name": "midnight-teal",
  "label": "Midnight Teal",
  "mode": "dark",
  "extends": "default-dark",
  "aliases": ["teal"],
  "tokens": {
    "accent.default": "#5eead4",
    "text.on-accent": "#042f2e"
  }
}
```

```toml
# TOML-ish custom theme inheriting default-light
name = "paper-rose"
mode = "light"
extends = "default-light"

[tokens]
"accent.default" = "#b4235a"
"text.on-accent" = "#ffffff"
"accent.hover" = "#c83a70"
```

Behaviour:

- Missing metadata name falls back to the filename stem. Missing `mode`
  inherits the base theme's appearance; otherwise defaults to `dark`.
- `extends` / `base` may reference any built-in or another discovered custom
  theme; `"extends": "none"` (or `null`) disables the implicit base. With no
  explicit `extends`, themes inherit `default-dark` or `default-light` by mode
  and only need to override tokens.
- TOML-ish parser supports `#` comments, `[table]` / dotted table headers,
  dotted and quoted keys, double/single/triple-ish strings with basic escapes,
  booleans, numbers, arrays, inline tables, and multi-line arrays/inline
  tables. It rejects array-of-tables syntax, unterminated strings/arrays and
  non-mapping token tables with `ThemeLoadError` (path/line/code context).
- Unknown base themes, missing required tokens (`require_complete=True`),
  invalid colour syntax and invalid modes raise `ThemeLoadError` with `code`
  (`unknown-base`, `missing-token`, `invalid-tokens`, `invalid-mode`,
  `parse-error`, `not-found`, …).

Discovery order (increasing precedence):

1. `$XDG_CONFIG_HOME/qwan/themes` (default `~/.config/qwan/themes`)
2. `~/.qwan/themes`
3. `$XDG_DATA_HOME/qwan/themes` (default `~/.local/share/qwan/themes`)
4. `<cwd>/.qwan/themes`
5. entries in `$QWAN_THEME_DIRS` / `$QWAN_THEME_PATH` / `$QWAN_THEME_DIR`
   (`os.pathsep` separated)

Files are sorted deterministically; a custom theme with the same name as a
built-in overrides it in the registry, and `reload_custom()` restores the
built-in if the custom file disappears. Dependencies between custom themes
(theme A extends theme B) are resolved with retry passes; failures are
collected in `registry.errors` instead of aborting the whole scan.

## Contrast validation

`validate_theme(theme, min_contrast=4.5, large_contrast=3.0,
check_quantized=True, unknown_tokens="warning")` returns a `ValidationReport`:

- Errors: missing required tokens, invalid metadata/colours, missing
  name/mode, identical foreground/background pairs, critical contrast failures
  (`text.primary` on canvas/surfaces, `text.muted` on panels, `text.on-accent`
  and `accent.contrast` on accent, `code.text` on code background,
  `focus.ring` on panel), and 16/256 fallback collapse of critical pairs.
- Warnings: unknown tokens, non-critical contrast (`text.subtle`, links,
  status signals, accent on canvas, muted on canvas), and contrast loss after
  256-/16-colour quantisation.
- `contrast_ratio()` / `wcag_level()` helpers expose raw WCAG math; contrast
  calculation flattens alpha tokens over the base background before ratio
  computation.
- `validate_theme_data(raw_mapping)` validates unresolved raw JSON/TOML-ish
  data (syntax, completeness, duplicate alias mappings, contrast when all
  required tokens are present) without needing a registry.
- `assert_valid_theme()` raises `ThemeValidationError` on errors.

## Colour modes and fallback generation

`ColorMode` = `truecolor`, `256` (`ansi256`), `16` (`ansi16`); `ColorMode.parse`
accepts common spellings (`24bit`, `rgb`, `8bit`, `4bit`, `basic`, `tty`, …).

- Truecolor: CSS carries `rgba()`/hex; terminal/Rich flatten alpha over the
  base background to `#rrggbb`.
- 256-colour: nearest entry of the XTerm 256 palette (16 ANSI + 6×6×6 cube +
  24 greys), weighted redmean distance.
- 16-colour: nearest ANSI 16 palette entry.
- `Theme.quantized_tokens(mode, flatten=True)` applies the conversion per
  token (translucent tokens composited over `bg.canvas`).
- `format_terminal_color()` emits SGR sequences: `38;2;r;g;b`, `38;5;N`, or
  30–37 / 90–97 for basic/bright ANSI-16.

## Generated styles

- `css_variables(theme, mode=..., prefix="qw", flatten=False,
  include_meta=False)` → `{"--qw-bg-canvas": "#080c12", ...}`. Alpha is kept as
  `rgba(...)` in truecolor CSS unless `flatten=True`.
- `render_css_variables` → `:root[data-theme="name"] { ... }` block (also
  `color-scheme`, `--qw-theme-name`, `--qw-theme-mode`, `--qw-color-mode`).
- `render_theme_stylesheet(themes)` → multiple theme blocks plus default
  `:root` block for the first theme.
- `textual_css_variables` / `textual_variables` → mapping of Textual built-in
  variables (`$primary`, `$surface`, `$background`, `$foreground`, `$panel`,
  `$boost`, `$success`, `$warning`, `$error`, `$border`, `$focus`,
  `$scrollbar*`, `$footer-*`, `$input-*`, `$table-*`, `$toast-*`, …) plus
  `$qw-*` variables for all semantic tokens.
- `render_textual_css` → variable declaration block plus base `Screen` rule
  (`background: $background; color: $foreground;`), optional extra rules.
- `rich_styles` → dict of ~47 named Rich style strings (`qw.title`,
  `qw.header`, `qw.code.keyword`, `qw.node.*`, `qw.diff.*`, …) using `#hex`
  in truecolor or `color(N)` in fallback modes; `rich_theme` /
  `rich_style_objects` / `apply_rich_theme` construct/apply real Rich objects
  lazily.
- `Theme` also exposes convenience methods `.css_variables()`, `.render_css()`,
  `.textual_css()`, `.rich_styles()`, `.validate()`.

## Active theme manager

- `ThemeManager(registry=None, theme=None, mode=None, env=None,
  auto_discover=True, theme_dirs=None)`:
  - `active_theme` / `theme`, `active_name`, `set_theme()` / `use()`,
    `get_theme()`, `available(mode=...)`, `themes()`
  - `cycle(delta)`, `next_theme()`, `previous_theme()`, `toggle_light_dark()`
  - `mode` / `set_mode()`; `mode=None` or `"auto"` re-detects from env on each
    access
  - `color(token, mode=None, flatten=True)` quantises the active token;
    `get_token_color()` returns raw alpha-preserving value; `tokens()` returns
    the full quantised map
  - `css_variables()`, `render_css()`, `textual_variables()`, `textual_css()`,
    `rich_styles()`, `rich_theme()`, `apply_rich_theme(console)`
  - `register(theme)`, `load_file(path, activate=False)`,
    `load_string(..., activate=False)`, `reload()`
  - `subscribe(callback)` / `add_listener`, `unsubscribe` /
    `remove_listener`; callbacks receive the manager after theme/mode changes
  - `snapshot()` → `{theme, label, mode, color_mode}`
- `detect_color_mode(env=None)` precedence: `QWAN_COLOR_MODE` /
  `QWAN_COLOR_DEPTH` explicit value → `NO_COLOR` (16-colour safe) →
  `COLORTERM` (`truecolor`/`24bit`) → `TERM` (`*256color` → 256;
  `xterm`/`screen`/`tmux`/`rxvt`/`vt100`/`linux`/`ansi` → 16;
  `dumb`/unknown → 16). Default when unset is 16-colour safe.
- Module-level singleton helpers: `get_theme_manager(refresh=False)`,
  `reset_theme_manager()`, `get_active_theme()`, `set_active_theme(name)`,
  `get_theme(name=None)`, `get_color(token)`, `list_themes(mode=None)`,
  `active_css_variables()`, `subscribe_theme(callback)`.

## Usage sketch

```python
from design.themes import (
    ThemeManager, get_theme_manager, get_color,
    rich_styles, render_textual_css,
)

mgr = ThemeManager(mode="truecolor")
mgr.set_theme("high-contrast")            # built-in or alias
mgr.set_theme("nord")
mgr.toggle_light_dark()                   # default-light
mgr.cycle(1)
token_color = mgr.color("accent.default") # Color quantised for mgr.mode

# Custom theme (JSON or TOML-ish) from a user directory or explicit path:
theme = mgr.load_file("~/.config/qwan/themes/midnight-teal.toml",
                      activate=True)
assert "midnight-teal" in mgr.available()

# Styles for consumers:
css_props = mgr.css_variables()           # dict of --qw-* properties
tcss = render_textual_css(mgr.active_theme, mode=mgr.mode)
styles = rich_styles(mgr.active_theme, mode=mgr.mode)
```

Custom theme example (TOML-ish):

```toml
name = "midnight-teal"
mode = "dark"
extends = "default-dark"
aliases = ["teal"]

[tokens]
"accent.default" = "#5eead4"
"accent.hover" = "#7ff0e0"
"accent.pressed" = "#3fd4bd"
"accent.contrast" = "#042f2e"
"text.on-accent" = "#042f2e"
```

## Open items / notes for integrator

1. **A02 token names:** not present at implementation time. The canonical
   vocabulary and alias table cover the Studio design-system names and
   common token conventions; if A02 lands with new names, add entries in
   `TOKEN_ALIASES` (or pass its mapping through `map_semantic_tokens` /
   `theme_from_mapping`) rather than rewriting built-ins.
2. **Textual variable injection:** `render_textual_css` emits TCSS variable
   declarations (`$name: value;`) plus base rules, matching Textual's design
   token substitution. If the pinned Textual version expects variables via
   `App.CSS`/`Theme` instead of `.tcss` declarations, the mapping
   (`TEXTUAL_TOKEN_MAP` / `textual_css_variables`) is reusable directly.
3. **No Rich/Textual import cost:** `rich_theme`, `rich_style_objects` and
   `apply_rich_theme` import Rich lazily and raise `ImportError` if Rich is
   unavailable; string/CSS generators work with stdlib only.
4. **Alpha in terminals:** terminal/CSS/Rich generators flatten translucent
   overlays over `bg.canvas` by default (`flatten=True` for Textual/Rich,
   `flatten=False` optional for CSS to preserve `rgba()`); this is intentional
   because terminals and Rich do not alpha-composite against arbitrary
   widgets. Consumers wanting browser-native transparency should use
   `css_variables(..., flatten=False)`.
5. **Validation thresholds:** defaults are WCAG AA (`4.5:1` normal, `3:1`
   large/non-text); pass `min_contrast=7.0` for AAA when desired. Border
   alphas in Studio's palette are deliberately decorative and are not
   enforced at 3:1.
6. **Distribution:** discovery reads standard XDG/home/project paths and
   environment overrides; no files are written outside the package by this
   module (no auto-creation of user directories).
