# A12 — Run 4: Studio Glyph/Icon Set + Typography

Owner: A12 (Run 4). Claimed paths written (only):  
`cli/src/studio/design/glyphs/`, `cli/src/studio/design/type/`, and this report
(`docs/swarm/A12-report.md`, Run 4; supersedes the Run 3 one-pass report that
previously occupied this path).

No compile, build, run, test, check, lint, or third-party AI dependency was
used; verification was by static inspection only. Python 3.10+ stdlib only.
No TODO stubs. Committed in 14 `A12:` commits before this report.

## Shipped files

### `cli/src/studio/design/glyphs/`

| File | Responsibility |
| --- | --- |
| `unicode_width.py` | Self-contained UAX #11 width tables: wide/fullwidth, ambiguous, zero-width/combining, emoji, regional indicators, modifiers; `split_clusters` (combining/VS/emoji-modifier/ZWJ/flag/keycap clustering), `char_width`, `cluster_width`, `text_width`, `iter_cells`, `display_slice`, `truncate_text`, `pad_text`, `width_table`, predicates (`is_combining`, `is_wide`, `is_ambiguous`, `is_emoji`, `is_private_use`, …). |
| `catalog.py` | `Glyph(name, category, unicode, ascii, nerd, description, ambiguous)` catalog; ~250 entries in `box`, `arrows`, `status`, `brand`, `charts`, `retrieval`, `ui`; aliases; `resolve_name`, `get_glyph`, maps (`unicode_map`, `ascii_fallback_map`, `nerd_font_map`, `char_to_ascii_map`, `char_to_nerd_map`), `validate_catalog`. |
| `capabilities.py` | `TerminalCapabilities`, `detect_capabilities(environ, mode, stream, is_tty)`, `normalize_mode`, `color_mode`, `terminal_size`. Detects UTF-8/locale, `TERM`, color depth, `NO_COLOR`/`FORCE_COLOR`, ambiguous width, reduced motion, emoji support, and opt-in Nerd Font. |
| `glyphset.py` | `GlyphSet` mode-aware resolver + `glyph`/`g`/`entry`/`sequence`; `BoxChars` and `BOX_STYLES`; `box` (title/padding/alignment/truncation), `separator`, `progress_bar`, `sparkline`, `bar_chart_row`, `shade`, brand helpers (`brand_wordmark`, `brand_mark`, `wordmark_block`, `emblem`), `sanitize_to_ascii`, `get_glyphset`, `default_glyphset`, `render_brand`, QWAN wordmark/emblem constants. |
| `__init__.py` | Complete package exports (`glyph`, `icon`, `brand_lines`, maps, width and capability helpers). |
| `README.md` | Catalog overview, modes/fallback rules, width semantics, integration notes. |

### `cli/src/studio/design/type/`

| File | Responsibility |
| --- | --- |
| `scale.py` | Browser type scale mirroring `studio/src/design/tokens.ts` (`2xs`–`4xl`, weights 400–700, leading 1.2/1.4/1.6, spacing), `size_rem`/`size_px`/`size_css`, `spacing_px`, `line_height_px`, `type_scale_css_vars`, and 16 terminal `TypeRole`s (`TYPE_ROLES`): `brand`, `screen_title`, `section_heading`, `subsection_heading`, `eyebrow`, `label`, `body`, `secondary`, `caption`, `mono`, `code_header`, `table_header`, `numeric`, `key_cap`, `status`, `hint`; `get_role`, `role_names`, `roles_with_emphasis`, `apply_transform`. |
| `fonts.py` | `FontStack`, `FontDetection`; `resolve_font_stack(kind, environ, available)`, `detect_fonts(environ, scan, use_fc_list, platform)`, `discover_font_families`, `font_directories`, `css_font_family`, `quote_family`, `terminal_font_stack`, `is_monospace_family`; env overrides `QWAN_FONT_SANS`/`QWAN_FONT_MONO`/`QWAN_TERMINAL_FONT`. |
| `text.py` | Cell-aware `wrap`/`wrap_text`, `truncate` (`right`/`left`/`middle`), `truncate_right/left/middle`, `ellipsize`, `pad`/`pad_left/right/center`, `fit`, `justify`, `indent`, `dedent`, `expand_tabs`, `center_in_width`, `normalize_newlines`. |
| `markup.py` | `strip_ansi`, `strip_control`, `sanitize_inline`, `escape_markup`, `unescape_markup`, `strip_markup`, `has_markup`, `plain_text`/`visible_text`, `visible_width`, `safe_format`, `safe_join`, `escape_braces`, `inline_code`, `heading_markup`, `truncate_plain`. |
| `headings.py` | `ansi_wrap` (SGR emphasis only), `apply_role`, `heading_lines`, `render_heading` (levels 1–4), `render_section`, `render_eyebrow`, `render_status`, `render_key_cap`, `code_lines`, `code_block`, `format_numeric`, `table_header`, `parse_heading_level`. |
| `__init__.py` | Complete package exports. |
| `README.md` | Scale/role rules, font fallback rules, text layout rules, markup-safety contract, integration notes. |

## Glyph catalog summary

- **Box drawing** (`box`): light, rounded (`╭╮╰╯`, Studio default), heavy,
  double, mixed, dashed, plus ASCII box style (`+ - |`, heavy `+ = |`).
- **Arrows** (`arrows`): cardinal/diagonal arrows, double arrows, exchange,
  cycle, return, enter (`⏎`), chevrons, triangles, prompt caret, tab/outdent.
- **Status** (`status`): `success`/`check` `✓` (`+`), `error`/`cross` `✕` (`x`),
  `warning` `!`, `info` `i`, `running` `●` (`*`), `queued` `○` (`o`), `idle`
  `•` (`.`), `skipped` `–` (`-`), `blocked` `⊘`, dots/star/clock/lock/flag,
  `spinner_static` `…` (`...`), `ellipsis` `…` (`...`), `plus`/`minus`/`close`.
- **Brand** (`brand`): `brand_diamond` `◆`/`*`, `brand_diamond_outline` `◇`,
  `brand_signal` `◈`, `brand_dot` `●`, `brand_wordmark` `◆ QWAN`/`* QWAN`,
  `brand_mark` `▞`/`Q`, emblem rows (matches `docs/assets/brand/qwan-glyphs.txt`),
  plus 5-row `QWAN_WORDMARK_BLOCK` / ASCII fallback.
- **Charts** (`charts`): full/eighth blocks, sparkline levels 1–8 (`▁▂▃▄▅▆▇█`
  / `_ . - + #`), shades (`░▒▓` / `. : #`), series markers (`● ◆ ▲ ■ × +`),
  axis/tick/line/candle/trend/gauge/histogram glyphs, braille base.
- **Retrieval / neural motifs** (`retrieval`): search/query, document, chunk,
  index, vector, embedding, dimension, cosine, similarity, top-k, rank, rerank,
  recall, threshold, hybrid fusion, evidence, context window, memory, KV cache,
  token/sequence, node/active node, layer, weights, tensor, attention/head,
  edge/directed/dashed, graph, router, merge, signal, threshold/gate,
  quantized, projection, activation, embedding space.
- **UI** (`ui`): home, file, folder, settings, terminal, copy, edit, save,
  trash, link, download, upload, play/stop/pause, refresh, eye/eye-off, lock,
  key, menu, more, connect, active/inactive markers.

Aliases cover common names (`ok`, `pass`, `fail`, `warn`, `search`, `graph`,
`node`, `token`, `home`, `file`, `play`, …).

## Fallback rules

1. Mode precedence: explicit `mode` → `QWAN_GLYPH_MODE` / `QWAN_GLYPHS` → ASCII
   if UTF-8 unsupported or `TERM=dumb` → `nerd` if opted in → `unicode`.
2. Nerd Font is opt-in only: `QWAN_NERD_FONT=1`/`QWAN_NERD_FONTS=1`, a `nerd`
   hint in `QWAN_TERMINAL_FONT`/`TERM_PROGRAM`, or explicit `mode="nerd"`.
   Entries without a Nerd variant use their Unicode glyph.
3. Every glyph has a printable-ASCII fallback; `GlyphSet.downgrade` /
   `sanitize_to_ascii` replace known glyphs, strip ANSI, drop combining/zero
   width residue, and replace unknown non-ASCII clusters with `?`.
4. Status is always paired with a word (`✓ ok`, `✕ fail`, `! warn`,
   `● running`); color and glyph never carry meaning alone.
5. Width: ambiguous = 1 by default, configurable with
   `QWAN_AMBIGUOUS_WIDTH=2` or `EAST_ASIAN_WIDTH=ambiguous`; wide/fullwidth
   and emoji/ZWJ/flag/keycap clusters = 2; combining/VS/control = 0.
6. Type roles never hardcode colors: `tone` is a semantic token for the theme
   layer; ANSI helpers emit only reset/bold/dim/italic/underline/reverse.
7. Text helpers measure display cells, so ASCII/Unicode switches do not shift
   layout (`GlyphSet.box` truncates/pads in cells).

## Integration notes

- Import as `from studio.design.glyphs import GlyphSet, glyph` and
  `from studio.design.type import wrap, truncate, render_heading, safe_format` when
  `cli/src` is on `sys.path` (top-level implicit namespace packages per Run 2
  layout). No parent `__init__.py` was added outside owned paths; `studio` /
  `studio.design` resolve as namespace packages.
- New views should resolve glyphs via `GlyphSet` (or `glyph(name, mode)`) and
  roles via `TYPE_ROLES`/`apply_role`; do not embed Unicode literals directly.
- For Rich/Textual output pass `ansi=False` and let the theme apply colors, or
  use `GlyphSet`/role emphasis; interpolate untrusted values with
  `sanitize_inline` + `escape_markup`, `safe_format`, or `safe_join`.
- Browser/studio surfaces can inject `type_scale_css_vars()` and
  `detect_fonts().css_variables()` as CSS custom properties; font stacks close
  with `sans-serif`/`monospace`.
- No build-file edits were required (Python packages); no files outside the
  claimed paths were modified.

## Limitations

- Not executed/tested per swarm rules; integrators should run their own unit
  checks (catalog validation, width edge cases, wrap/truncate cuts, markup
  escaping).
- Width tables are a curated Unicode range subset (version-agnostic) covering
  common scripts, combining marks, emoji and East Asian wide ranges; newest
  Unicode additions may fall back to width 1 until the tables are refreshed.
- Emoji capability detection is heuristic (`QWAN_EMOJI=0/1` override);
  default glyph/catalog output avoids emoji entirely.
- Font discovery reads filenames and optional `fc-list` output only; it does
  not parse font metadata, so unusual filenames may be missed. Unknown env
  overrides stay at the head of the CSS stack for browser resolution.
- `wrap`/`truncate` operate on plain text; styled strings should be stripped
  (`plain_text`) or truncated before styling. `truncate_middle` splits ends
  evenly in cells and may drop a combining mark at the cut.
- `sanitize_to_ascii` maps unknown non-ASCII clusters to `?` rather than
  transliterating; ASCII mode should prefer the catalog fallbacks.
