# A08 Report — Design Glyphs / Icon Set (Run 2)

## Scope

Delivered a self-contained Python glyph/icon package for the QWAN CLI under
`cli/src/design/glyphs/`. It provides the custom glyph catalog, ASCII fallback
for every glyph, opt-in nerd-font mappings, Unicode width tables, terminal
capability detection, sanitization, rendering helpers with gradients, a QWAN
brand mark, spinner frames, progress blocks and sparklines.

Constraints respected: only files under `cli/src/design/glyphs/` and this report
were written. No compile/build/run/test/check/lint or git commands were
executed, and there are no TODO stubs.

## Files

| File | Contents |
|------|----------|
| `__init__.py` | Public API re-exports, `glyph()`/`icon()`/`get_glyphset()`/`all_glyphs()` convenience functions, `__version__`. |
| `catalog.py` | `Glyph` dataclass and 284 catalog entries across 13 categories; `GLYPHS`, `ALIASES`, `get_glyph`, `glyph_names`, `glyphs_in_category`, `ascii_fallback_map`, `unicode_map`, `nerd_font_map`, `char_to_ascii_map`, `char_to_nerd_map`, `validate_catalog`. |
| `unicode_width.py` | East Asian Wide/Fullwidth ranges, Ambiguous ranges (box drawing, blocks, arrows, geometric shapes, symbols), zero-width/combining ranges; `char_width`, `text_width`, `display_slice`, `truncate_text`, `truncate_ansi`, `pad_text`, `width_table`, `is_wide`, `is_ambiguous`, `is_private_use`. |
| `capabilities.py` | `TerminalCapabilities`, `detect_capabilities`, `normalize_mode`, `color_mode`, `terminal_size`; env handling for `QWAN_GLYPH_MODE`/`QWAN_GLYPHS`, `QWAN_NERD_FONT`, `NO_COLOR`, `FORCE_COLOR`, `COLORTERM`, `TERM`, `LANG`/`LC_*`, `QWAN_AMBIGUOUS_WIDTH`. |
| `glyphset.py` | `GlyphSet` mode-aware lookup, `BoxChars`, `box_chars`, `box()` renderer, horizontal/vertical separators, `progress_bar`, `sparkline`, `partial_block`, `block_bar`, `default_glyphset`. |
| `gradient.py` | `parse_color` (hex/named/rgb), `rgb_to_256`, `rgb_to_16`, `color_at`, `sample_palette`, `gradient_text`, `gradient_blocks`, `to_rich_text`, `GRADIENT_PRESETS`, `fg_escape`, `RESET`. |
| `logo.py` | QWAN 5-row block-letter wordmark, emblem, compact/tiny variants, ASCII equivalents, `render_logo`, `render_logo_mark`, `render_wordmark`, `logo_lines`, `logo_plain`. |
| `spinners.py` | `SpinnerSpec`, `SPINNERS` (16 named spinners), `get_spinner`, `spinner_frames`, `spinner_frame`, `spinner_interval`, `spinner_sequence`. |
| `progress.py` | Standalone `progress_bar`, `sparkline`, `sparkline_samples`, `density_ramp`, eighth blocks, quadrant blocks, shade/sparkline/ramp tables. |
| `sanitizer.py` | `sanitize_text`, `sanitize`, `strip_unavailable`, `sanitize_glyph`, `sanitize_lines`, `to_ascii`, `strip_ansi`; preserves SGR when color is enabled, strips SGR when disabled. |
| `render.py` | `render_glyph`, `render_label`, `render_status`, `render_spinner`, `render_progress`, `render_sparkline`, `render_box`, `render_separator`, `render_banner`, stateful `Renderer`, `STATUS_GLYPHS`. |

## Glyph catalog

Categories and representative entries (284 canonical entries, aliases resolved
on lookup):

- **box** — light, rounded corners, heavy, double, mixed light/heavy; all
  corners, tees and crosses (`box_tl`, `box_rounded_tl`, `box_heavy_cross`, …).
- **arrows** — cardinals, diagonals, fat/double, return/cycle/exchange,
  chevrons, small triangles, prompt caret.
- **status** — `check`, `cross`, `warn`, `info`, `question`, success/error
  dots, pending/running/blocked, star/heart/fire/lightning/clock/lock/shield/
  bell/eye/wifi/signal/battery/bug/flag, plus/minus/close/ellipsis.
- **files** — file variants, folder/open folder, symlink, trash, save, copy,
  edit, download/upload, link, attachment.
- **git** — `git`, branch, merge, commit, pull/push, PR, diff, tag, stash,
  compare, conflict.
- **hardware** — chip, cpu, gpu, memory, disk, database, server, cloud,
  terminal, keyboard, monitor, network, plug, temperature, fan.
- **graph** — node/filled node, edge variants, graph, tensor, matrix, vector,
  layer, branch/merge, input/output, weight, gradient, loss, optimizer,
  checkpoint.
- **control** — play/stop/pause/record, skip/seek, volume, refresh/sync.
- **ui** — search, palette, settings/gear, menu, home, user/users, external,
  filter/sort, list/grid/table, bookmark/tag, calendar/mail/message/chat,
  help, history, command, QWAN mark.
- **bullet** — filled/open/square/triangle/arrow/diamond/check/cross/star/
  ring bullets.
- **separator** — vertical, light/heavy/double/dashed/dotted/wave, arrow,
  bullet, slash, diamond, dashed/dotted vertical.
- **blocks** — eighth blocks, shades, half blocks, quadrants, sparkline levels
  1–8, progress full/empty.
- **spinner** — braille, line, arc, dots, circle, toggle, box, clock glyphs.

Every entry carries a non-empty printable-ASCII fallback; `validate_catalog()`
checks this invariant plus PUA nerd-mapping shape and alias targets.

### Modes

- **unicode** (default when UTF-8/locale and TERM are usable): Unicode glyphs.
- **ascii** (fallback when not UTF-8, `TERM=dumb`, or explicit): pure ASCII
  glyphs (`+ - |`, `->`, `[v]`, `[d]`, `#`, etc.).
- **nerd** (opt-in only via `QWAN_NERD_FONT=1`, `QWAN_GLYPH_MODE=nerd`, or
  explicit mode): private-use nerd glyphs where mapped, Unicode otherwise.

`GlyphSet().glyph(name)`, `glyph(name, mode)`, and
`render_label(name, text, mode)` all honor the resolved mode. Terminal
capability detection and sanitization never turn on nerd fonts implicitly.

## Key contracts / usage

```python
from design.glyphs import GlyphSet, Renderer, render_status, render_logo

gs = GlyphSet()                          # auto-detect mode/capabilities
gs.glyph("check")                        # ✓ / v / nerd
gs.glyph("folder")                       # 📁 / [d] / nerd
gs.separator(40, "double")               # ═════...
gs.separator(40, "line", label="Sections")

box = gs.box(["hello", "world"], style="rounded", title="QWAN", width=30)
bar = gs.progress_bar(0.62, width=20, style="block", show_percent=True)
spark = gs.sparkline([1, 4, 2, 8, 5], width=20, palette="qwan")

r = Renderer(gs, palette="qwan")
print(r.status("success", "compiled"))
print(r.logo("full"))
print(r.label("git_branch", "main"))
print(render_logo(mode=gs.mode, palette="qwan", shade=False))

# Sanitizer: downgrade/strip glyphs and ANSI per terminal capability
from design.glyphs import sanitize_text, strip_unavailable, to_ascii
plain = sanitize_text("✓ done \uf07b", mode="ascii")   # "v done [d]"
clean = strip_unavailable("✓ \uf07b", mode="unicode")  # "✓ "
ascii_only = to_ascii("→ ● ⚠")
```

### Boxes and separators

`BOX_STYLES = ("light", "rounded", "heavy", "double", "mixed", "dashed",
"ascii")`. `GlyphSet.box(lines, width=None, style="rounded", title=None,
padding=1, align="left")` returns a list of border lines, fits/truncates
content using cell widths, centers titles of the form `─ title ─`, and
degrades to `+ - | =` in ASCII mode. `separator(width, style, label=None)`
supports `line/heavy/double/dashed/dotted/wave/arrow/bullet/diamond/ascii/
equals/dots/star/space`; multi-cell patterns (arrow/bullet/diamond) are
truncated to the exact requested cell width.

### Progress and sparklines

- `progress_bar(ratio, width, style="block"|"shade"|"solid"|"line"|"ascii",
  show_percent=False, palette=None)` — eighth-block partial fill in Unicode,
  `#`/`.` or `=`/`-` in ASCII; optional gradient when capabilities allow color.
- `sparkline(values, width=None, min_value=None, max_value=None,
  palette=None)` — levels `▁▂▃▄▅▆▇█`, ASCII `_.-~+*#`, linear resampling.
- `sparkline_samples(values, buckets)` and `density_ramp(text)` helpers in
  `progress.py`; `block_bar(ratio, height)` vertical meters on `GlyphSet`.

### Spinners

16 spinners: `braille` (default), `dots`, `line`, `arc`, `circle`, `toggle`,
`box`, `bounce`, `grow`, `pulse`, `arrow`, `clock`, `moon`, `weather`,
`grow_ascii`, `pipe`. Each has `frames`, `ascii_frames`, `nerd_frames`
(optional), `interval_ms`. `spinner_frame(name, tick, mode)` wraps by frame
count; `render_spinner` applies optional gradient.

### Brand mark and gradient

- `QWAN_LOGO_BLOCK` / `QWAN_LOGO_ASCII`: 23×5 block/ASCII wordmark rows.
- `QWAN_LOGO_MARK_BLOCK` / `_ASCII`: 6×4 emblem.
- Variants: `full`, `mark`, `compact` (`◆ QWAN` / `* QWAN` / nerd glyph),
  `tiny`.
- `render_logo(mode, palette="qwan", color_mode=None, variant="full",
  bold=True, shade=False, capabilities=None)` returns a plain string when
  color is disabled or ANSI-styled gradient text otherwise; `shade=True`
  replaces block fills with the ` ░▒▓█` density ramp.
- Simple gradient helper: `gradient_text(text, palette, mode="truecolor"|
  "256"|"16"|"none", bold=False, skip_spaces=True)` and alias
  `render_gradient`; `gradient_blocks(text, palette, mode, ramp=...)`;
  `to_rich_text(...)` returns `rich.text.Text` with per-character spans (or
  ANSI text if Rich is unavailable).
- Presets: `qwan`, `aurora`, `sunset`, `fire`, `ocean`, `forest`, `mono`,
  `rainbow`; arbitrary palette = sequence of `#rgb`, `#rrggbb`, named colors,
  RGB tuples or `rgb(r,g,b)` strings.

### Width and sanitizer behavior

- `char_width` returns 0 for combining/format/control characters, 2 for
  Wide/Fullwidth, and 1 (or 2 when `ambiguous_width=2`) for Ambiguous chars.
- `text_width`, `truncate_text`, `truncate_ansi`, `pad_text` and
  `display_slice` use the same table; ANSI-aware truncation preserves SGR
  sequences.
- `sanitize_text(text, capabilities=None, mode=None, fallback="replace",
  preserve_ansi=True, upgrade_nerd=False)`: maps known glyphs to ASCII when
  Unicode is unavailable, removes PUA nerd glyphs when nerd fonts are off,
  drops other control characters, strips ANSI when color is disabled. Unknown
  non-ASCII fallback: `replace` (`?`), `remove`, `space`, or `keep`.
- `strip_unavailable(...)` removes unsupported glyphs instead of replacing
  them.

## Integration notes

- Package import root is `cli/src`, so consumers import
  `from design.glyphs import ...`. No imports from A02–A07 modules are
  required, which keeps Wave 1 glyph work independent of token/theme names.
  Palettes can be passed explicitly by shell components from theme tokens.
- `design.glyphs` currently has no dependency on Textual; Rich is imported
  lazily and only inside `to_rich_text` (and gracefully falls back).
- `Renderer` accepts a shared `GlyphSet`; shell components should construct
  one `GlyphSet()` per process and pass it down to keep capability decisions
  consistent.
- ANSI colors are only emitted when capabilities report color enabled; when
  `NO_COLOR` or non-TTY without `FORCE_COLOR`, `color_mode` is `none` and all
  render helpers return plain text.

## Open items / caveats

- Width tables are a compact hand-maintained subset of UAX #11 (covering all
  glyphs in this catalog, ASCII, common CJK/emoji ranges and combining marks),
  not the full Unicode database. Unlisted symbols default to width 1.
- Spinner/status palette defaults are generic brand gradients, not theme
  tokens; A03/A07/shell components should pass theme-derived palettes where
  strict token compliance is required.
- Nerd-font codepoints follow common Nerd Fonts v3 mappings (Font Awesome /
  Devicons / Octicons ranges) but cannot be visually verified in this
  environment; because nerd mode falls back to Unicode for unmapped entries,
  institutions without those fonts degrade safely.
- Per swarm rules, no runtime execution or lint pass was performed; files were
  verified by reading only. Integration QA (A44/A45) should import
  `design.glyphs` and run `validate_catalog()` once the package is executed.

## Run 1 note

This file previously documented the Run 1 compiler frontend (A08). That work
lives under `src/compiler/frontend/` and is unchanged by this Run 2 task; this
report now describes the Run 2 design-glyphs deliverable claimed for A08.
