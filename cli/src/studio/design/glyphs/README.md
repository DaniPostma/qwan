# Studio glyphs — `studio.design.glyphs`

Pure-stdlib glyph/icon set for the Studio shell, TUI screens, and generated
docs/diagrams. No third-party packages, no emoji in the default Unicode set,
no Nerd Font code points unless explicitly opted in.

## Modules

| Module | Responsibility |
| --- | --- |
| `catalog.py` | `Glyph` entries with `unicode` / `ascii` / `nerd` variants across categories `box`, `arrows`, `status`, `brand`, `charts`, `retrieval`, `ui`; aliases; validation. |
| `unicode_width.py` | UAX #11 table (wide/fullwidth, ambiguous, zero-width/combining), emoji/ZWJ/flag/keycap clustering, `char_width`, `cluster_width`, `text_width`, `display_slice`, `truncate_text`, `pad_text`, `width_table`. |
| `capabilities.py` | `TerminalCapabilities`, `detect_capabilities`, `normalize_mode`, `color_mode`, `terminal_size`. |
| `glyphset.py` | `GlyphSet`, `BoxChars`, `BOX_STYLES`, boxes, separators, progress bars, sparklines, bars, shades, brand marks, ASCII sanitizer. |
| `__init__.py` | Package exports (`glyph`, `icon`, `GlyphSet`, maps, width helpers). |

## Modes and fallback rules

- `unicode` — default narrow-width Unicode glyphs; requires UTF-8 locale and
  non-`dumb` terminal.
- `ascii` — pure printable ASCII fallback; selected when the locale cannot
  encode UTF-8, `TERM=dumb`, or `QWAN_GLYPH_MODE=ascii`.
- `nerd` — opt-in only via `QWAN_NERD_FONT=1` (or `QWAN_TERMINAL_FONT` /
  `TERM_PROGRAM` containing `nerd`, or explicit `mode="nerd"`). Entries with a
  Nerd Font variant render it; the rest fall back to Unicode.
- Precedence: explicit `mode` argument → `QWAN_GLYPH_MODE` / `QWAN_GLYPHS` →
  ASCII if UTF-8 unsupported → `nerd` if opted in → `unicode`.
- Every status glyph is paired with a word in UI (`✓ ok`, `✕ fail`, `! warn`,
  `● running`, `○ queued`, `• idle`, `- skipped`). Color is never the only cue.
- `sanitize_to_ascii` replaces known glyphs using `char_to_ascii_map()`, strips
  ANSI escapes, drops zero-width/combining residue, and replaces unknown
  non-ASCII clusters with `?`.
- Width: East Asian Ambiguous defaults to 1; set `QWAN_AMBIGUOUS_WIDTH=2` or
  `EAST_ASIAN_WIDTH=ambiguous` for CJK terminals. Emoji bases, VS16 sequences,
  ZWJ sequences, keycaps and regional-indicator flags are 2 cells; combining
  marks and variation selectors are 0.

## Box styles

`light`, `rounded` (Studio default), `heavy`, `double`, `mixed`, `dashed`,
plus `ascii` (rounded/light → `+-|`, heavy → `+=|`). `GlyphSet.box` is
cell-width aware and truncates lines to fit, so layout does not shift when
switching to ASCII.

## Chart and retrieval helpers

- `progress_bar(ratio, width)` → `[####------] 42%` in ASCII or fractional
  block fill in Unicode.
- `sparkline(values)` → `▁▂▃▄▅▆▇█` (ASCII `_ . - + #`), `bar_chart_row`,
  `shade`.
- Retrieval/neural motif names: `retrieval_search`, `retrieval_query`,
  `retrieval_document`, `retrieval_chunk`, `retrieval_index`,
  `retrieval_embedding`, `retrieval_vector`, `retrieval_cosine`,
  `retrieval_similarity`, `retrieval_topk`, `retrieval_rank`,
  `retrieval_rerank`, `retrieval_recall`, `retrieval_threshold`,
  `retrieval_hybrid`, `retrieval_evidence`, `retrieval_context`,
  `retrieval_memory`, `retrieval_kv_cache`, `retrieval_token`,
  `neural_node`, `neural_layer`, `neural_weights`, `neural_tensor`,
  `neural_attention`, `neural_edge`, `neural_graph`, `neural_router`,
  `neural_merge`, `neural_signal`, `neural_threshold`, `neural_quantized`,
  `neural_projection`, `neural_activation`, `neural_embedding_space`.
- Brand: `brand_wordmark` (`◆ QWAN` / `* QWAN`), `brand_mark`, `brand_diamond`,
  `brand_signal`, `render_brand("compact" | "block" | "emblem")`.

## Integration notes

- Import as `from studio.design.glyphs import GlyphSet` when `cli/src` is on
  `sys.path` (the CLI layout uses top-level implicit namespace packages).
- Boxes/separators compute width in display cells; never `len()` a string when
  aligning layout.
- Do not hardcode escaped glyph literals in new views: resolve through
  `GlyphSet` (or `glyph(name, mode)`) so ASCII mode stays complete.
