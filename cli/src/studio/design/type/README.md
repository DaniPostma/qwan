# Studio typography — `studio.design.type`

Pure-stdlib typography and text layout for Studio/TUI views. Cell measurements
come from `studio.design.glyphs.unicode_width`; no fonts are downloaded and no
semantic colors are hardcoded.

## Modules

| Module | Responsibility |
| --- | --- |
| `scale.py` | Browser type scale (`2xs`…`4xl`, weights 400–700, leading 1.2/1.4/1.6, spacing), `size_rem`/`size_px`/`size_css`, `line_height_px`, `type_scale_css_vars`, and 16 terminal `TYPE_ROLES` (`brand`, `screen_title`, `section_heading`, `eyebrow`, `body`, `secondary`, `caption`, `mono`, `code_header`, `table_header`, `numeric`, `key_cap`, `status`, `hint`, …). |
| `fonts.py` | `FontStack`, `FontDetection`, `detect_fonts`, `resolve_font_stack`, `discover_font_families`, `font_directories`, `css_font_family`, `quote_family`, `terminal_font_stack`, `is_monospace_family`. |
| `text.py` | Cell-aware `wrap`/`wrap_text`, `truncate` (`right`/`left`/`middle`), `ellipsize`, `pad*`, `fit`, `justify`, `indent`/`dedent`, `expand_tabs`, `center_in_width`. |
| `markup.py` | `strip_ansi`, `sanitize_inline`, `escape_markup`, `unescape_markup`, `strip_markup`, `plain_text`, `visible_width`, `safe_format`, `safe_join`, `inline_code`, `heading_markup`, `truncate_plain`. |
| `headings.py` | `apply_role`, `heading_lines`, `render_heading`, `render_section`, `render_eyebrow`, `render_status`, `render_key_cap`, `code_lines`, `code_block`, `format_numeric`, `table_header`, `ansi_wrap`. |
| `__init__.py` | Re-exports the full public API. |

## Behaviour and rules

### Type scale and roles

- Browser sizes mirror `studio/src/design/tokens.ts`: `2xs .6875rem`, `xs
  .75rem`, `sm .8125rem`, `base .875rem`, `md .9375rem`, `lg 1.0625rem`, `xl
  1.25rem`, `2xl 1.5rem`, `3xl 2rem`, `4xl clamp(2.25rem, 4vw, 3.25rem)`.
- Terminal typography is cell-based: hierarchy from weight/emphasis, tone
  token, spacing and structure. No pixel sizes, no downloaded fonts, no emoji.
- Roles carry a semantic `tone` (resolved by the theme layer), `emphasis`
  attributes (`bold`, `dim`, `italic`, `underline`, `reverse`), optional
  uppercase/sentence transform, gap rows, optional glyph prefix and max prose
  width (100 cells). Status is always glyph + word.
- `render_heading` levels: 1 screen title, 2 section heading (1 blank row
  above by default), 3 subsection heading, 4 label. Output is plain text unless
  `ansi=True`, in which case only SGR emphasis codes are added.

### Font detection / fallback

- Env overrides: `QWAN_FONT_SANS`, `QWAN_FONT_MONO`, `QWAN_TERMINAL_FONT`.
- Stacks keep requested/default families first, then any locally matched
  family, then generic `sans-serif`/`monospace` last. Generic families are
  never quoted.
- Local discovery reads font directories by filename (no binary parsing);
  `use_fc_list=True` optionally queries `fc-list` when present. Failures are
  swallowed and fall back to defaults.
- Nerd-font detection is informational only; glyph mode opt-in lives in
  `studio.design.glyphs.capabilities`.

### Text layout

- Width is measured in display cells: CJK/wide and emoji clusters = 2,
  combining/variation selectors = 0, ambiguous = 1 unless configured.
- `wrap` honours explicit newlines and blank lines, applies
  `initial_indent`/`subsequent_indent`, hard-breaks overlong words, and with
  `max_lines` truncates the final line with an ellipsis. `ascii_ellipsis=True`
  yields `...`.
- `truncate` modes: `right` keeps head, `left` keeps tail (logs/paths), `middle`
  keeps both ends (paths/hashes/model ids). `pad`/`fit` always return exactly
  the requested cell width.
- `wrap`/`truncate` expect plain text. For styled strings, strip with
  `plain_text` or escape untrusted values first (see below).

### Inline markup safety

- Untrusted values (paths, prompts, model ids, logs) must pass through
  `sanitize_inline` (strips ANSI/control chars, flattens newlines) and
  `escape_markup` (`[` → `\[`) before interpolation into Rich/Textual markup.
- `safe_format(template, *args, missing="", escape=True, **kwargs)` formats
  with sanitised/escaped values and never raises on missing keys or bad format
  specs. The template is trusted; values are not.
- `safe_join` sanitises each element; `inline_code` chooses a backtick fence
  longer than any run in the content; `visible_width` measures styled text
  after stripping ANSI and markup; `heading_markup` escapes then wraps.

## Integration notes

- Import from `studio.design.type`; it depends only on the sibling
  `studio.design.glyphs` package.
- Views should resolve role names through `TYPE_ROLES`/`apply_role` instead of
  hardcoding emphasis so theme and no-color modes stay consistent.
- For browser surfaces, `type_scale_css_vars()` and `FontDetection.css_variables()`
  return ready-to-inject CSS custom properties.
- ANSI helpers emit only `0` (reset), `1`, `2`, `3`, `4`, `7` SGR codes; color
  output is the theme layer's responsibility.
