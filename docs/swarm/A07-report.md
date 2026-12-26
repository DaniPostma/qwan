# A07 Report — Run 4: Studio Design Tokens

Status: complete. Owned paths: `cli/src/studio/design/tokens/` and this report.
Per swarm rules no compile, build, run, test, check, or lint was executed;
verification was limited to source inspection and cross-checking against
`docs/spec/cli-theme.md`, `studio/src/design/tokens.css`, and
`studio/src/design/tokens.ts`. `docs/spec/studio-design.md` was not present, so
the package was built defensively from those sources and the Run 2/3 reference
tokens under `cli/src/design/tokens/` (read-only, not modified). This report
replaces the prior Run 3 A07 scheduler report at this path.

## Shipped files

| file | contents |
|---|---|
| `__init__.py` | Re-exports every public symbol from all modules; `TOKEN_API_VERSION = "1.0"`, `__version__ = "1.0.0"`. Namespace package under `studio.design` (no `studio/design/__init__.py` created). |
| `color.py` | Immutable `Color` (hex/rgb/rgba/named parsing, alpha compositing, CSS output, WCAG relative luminance and contrast), `ColorTier` (`truecolor`/`ansi256`/`ansi16`/`monochrome`), `quantize`, `contrast_ratio`, `ensure_contrast`, `detect_color_tier`, ANSI-256/16 palettes and SGR helpers. |
| `palette.py` | Raw 4-step-labelled ramps (`ink`, `paper`, `mint`, `sky`, `violet`, `amber`, `rose`, `coral`, `orange`, `emerald`, `slate`); `ThemeName` (`dark`, `light`, `high-contrast`, `mono`); complete semantic token table per theme; state, status-bar, focus/selection, code, graph/viz, retrieval-category palettes; three gradients (`signal`, `progress`, `retrieval`); aliases and normalisation. |
| `typography.py` | Browser `TYPE_SCALE` (`2xs`…`4xl`, brand/display roles) with rem/px sizes, weights, line heights and tracking; font stacks; terminal text roles (`brand`, `screen_title`, `section_heading`, `eyebrow`, `body`, `secondary`, `caption`, `code`, `table_header`, `numeric`, `keycap`) with tone and attributes. |
| `scales.py` | Spacing on a 4 px grid (`0,4,8,12,16,20,24,28,32,40,48,64,80`) with t-shirt aliases (`xs=4`, `sm=8`, `md=16`, `lg=24`, `xl=32`, `2xl=48`, `3xl=64`) and terminal-cell steps; radii (`none`…`full`); elevation shadows + terminal elevation hints; z-index layers; compact/comfortable density metrics and layout geometry. |
| `motion.py` | Durations (`instant 60`, `fast 120`, `base 180`, `slow 280`, `slower 450` ms), cubic-bezier easings (`standard`, `out`, `in`, `spring`, `linear`, `none`) with evaluator, component recipes, toast dwell times (errors never auto-dismiss), reduced-motion collapse to 0 ms. |
| `themes.py` | `Theme`, `ThemeManager` with change notification, `get_theme`, `get_theme_manager`, `list_themes`, env detection (`QWAN_THEME`/`QWAN_STUDIO_THEME`, `QWAN_DENSITY`, `QWAN_COLOR`), dotted `token_value`, `token_catalog`. |
| `glyphs.py` | `STATE_GLYPHS` with Unicode + ASCII forms, labels, tones and attributes; component glyphs/icons; rounded and ASCII box-drawing sets; Unicode/ASCII spinners; progress bars; retrieval category glyphs. |
| `export.py` | `TerminalStyle` and ANSI/Rich style builders (`rich_style`, `rich_styles`, `terminal_style`, `state_style`, `terminal_role_style`, `text_style`); `--qw-*` CSS variables and stylesheets with browser-compatible aliases; `$qwan-*` Textual variables/stylesheets with standard Textual aliases; gradient CSS, cells, and rules with tier fallbacks. |
| `validation.py` | `ValidationReport`/`ValidationIssue`, `validate_all`, `validate_theme`, `assert_valid`, and per-area checks: palette, themes/contrast, typography, scales, motion, gradients, glyphs, tiers, exports. |
| `README.md` | Usage, module map, semantic token groups, scales, export and validation documentation. |

## Requirements mapping

- Semantic + raw colours: raw ramps in `palette.py`; semantic groups cover
  surfaces, borders, ink, accent, signals, status bar, focus/selection,
  scrollbar, code, graph/viz, retrieval categories, elevation.
- Type scale: browser rem/px scale plus terminal roles.
- Spacing: 4 px grid with required 4/8/16/24/32 aliases and terminal cells.
- Radius, elevation, motion timings: complete scales with per-theme shadow
  behaviour and reduced-motion policy.
- State colours: state order (`idle`, `queued`, `running`, `success`,
  `warning`, `error`, `cancelled`, `skipped`, `disabled`, `selected`) with fg/bg
  tokens, labels and glyphs.
- Compact/comfortable densities: separate px and terminal-cell metrics; density
  exposed in CSS/Textual exports and `Theme`.
- Theme variants: `dark`, `light`, `high-contrast`, `mono`.
- Pure Python: standard library only; Rich and Textual are never imported.
- Truecolor/256/16 fallbacks: `ColorTier`, quantisation with surface
  compositing, transparent-role preservation, monochrome attribute map.
- Contrast helpers, validation, CSS/Textual/Rich exports, gradients, glyph maps,
  and full `__init__` exports are all present.

## Commits

12 `A07:` commits were made for this run, all staging only the owned files:

1. `738b18f` color core with contrast and ANSI quantisation
2. `4d6e7dc` raw/semantic palettes, state/status/retrieval maps, gradients
3. `dc5eea5` typography scale and terminal text roles
4. `0e95369` spacing, radius, elevation, density and layout scales
5. `95abf8c` motion timings, easings and reduced-motion policy
6. `682399d` unified Theme, manager, env detection and token catalog
7. `13d6a7f` state, component and border glyph maps with ASCII fallbacks
8. `eadc94c` z-index layer scale
9. `2472d89` CSS, Textual, Rich exports and gradient helpers
10. `d557757` token validation checks
11. `d9cffdd` package exports and refinements
12. `9d61195` package documentation

## Integration notes and limitations

- Import as `studio.design.tokens` with `cli/src` on `PYTHONPATH`. Views should
  resolve semantic roles or CSS/Textual variables rather than hard-coding hex,
  sizes, durations, or glyphs.
- The browser `studio/src/design/tokens.css` and `studio/src/design/tokens.ts`
  remain independent sources and were not regenerated; the Python package
  exposes compatible `--qw-*` names and matching dark/light values via
  `css_variables()` / `render_css()`. `high-contrast` and `mono` are
  Python/terminal-side additions.
- No runtime execution was permitted, so behaviour is validated only by the
  pure-Python `validation.py` checks when consumers run them, plus source
  inspection during authoring. Visual rendering in a real terminal, Textual app,
  or browser was not performed.
- Validation checks encode contrast floors and recommended Studio targets;
  consumers should run `validate_all()`/`assert_valid()` in their own test or CI
  environment rather than relying on authoring-time execution.
