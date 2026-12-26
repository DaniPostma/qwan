# A41 — README VISUALS (Run 2)

## Scope

Shipped static visual assets for README/site use under `docs/assets/` and this report. No source, runtime, or build files were modified.

Constraints honored:

- Writes limited to `docs/assets/` and `docs/swarm/A41-report.md`.
- No compile/build/run of the application, no tests, no checks/lints, no `git` commands.
- No third-party AI used.
- No TODO stubs; all assets are complete static files.
- Illustrative design mockups are explicitly labelled and are not presented as runtime captures.

## Shipped inventory

Under `docs/assets/`: **62 files** (61 visual/reference assets + `README.md`). Plus `docs/swarm/A41-report.md`.

### Brand — 4 files

- `docs/assets/brand/qwan-mark.svg` — emblem tile.
- `docs/assets/brand/qwan-lockup-dark.svg` — horizontal lockup for dark surfaces.
- `docs/assets/brand/qwan-lockup-light.svg` — horizontal lockup for light surfaces.
- `docs/assets/brand/qwan-glyphs.txt` — Unicode/ASCII glyph and wordmark references.

### Palette — 1 file

- `docs/assets/palette/qwan-palette.svg` — dark-lab and light-lab surfaces, accents/text/signals, and graph node color swatches with hex values.

### Diagrams — 6 files

- `docs/assets/diagrams/architecture.svg` / `.txt`
- `docs/assets/diagrams/qbin-v2-layout.svg` / `.txt`
- `docs/assets/diagrams/workflow.svg` / `.txt`

### TUI mockups — 40 files

Ten screens × two widths (`wide` 120×36, `compact` 80×24) × two formats (`.ansi`, `.txt`):

- `studio-home`
- `graph-viewer`
- `train-dashboard`
- `chat-repl`
- `doctor`
- `inspect-model`
- `inspect-tensor`
- `compile-live`
- `settings`
- `command-palette`

Each appears as `docs/assets/tui/<screen>-wide.ansi`, `<screen>-wide.txt`, `<screen>-compact.ansi`, `<screen>-compact.txt`.

### Casts — 10 files

- `docs/assets/casts/<screen>.cast`, one per screen listed above.

### Index/usage guide — 1 file

- `docs/assets/README.md` — asset map, README/site usage snippets, viewing notes, width guidance, mockup caveats.

## Asset contracts

- **TUI layout:** wide assets are exactly 120 columns × 36 rows; compact assets are exactly 80 columns × 24 rows. `.txt` and `.ansi` share the same cell layout.
- **ANSI format:** truecolor 24-bit foreground/background (`38;2;r;g;b` / `48;2;r;g;b`), bold where shown, reset at each line end. Colors use the palette values listed below.
- **Plain text format:** UTF-8 monospace text with no escape sequences; ASCII/Unicode box-drawing characters are preserved.
- **Casts:** asciicast v2 JSON header followed by one output event (`[0.0, "o", ...]`). Header title marks each file as a static design mockup, not a runtime capture. No timing/animation is claimed.
- **SVG files:** static, self-contained SVG with `role="img"`, `<title>`, and `<desc>`; no external fonts, scripts, or network dependencies. Brand/palette/diagram SVGs use the palette values from `studio/src/design/tokens.css`.
- **Mockup labelling:** every TUI footer/header includes a `mockup` marker; `chat-repl` shows `DEMO BACKEND` / `DEMO` echo-backend content; `train-dashboard` shows `DEMO DATA` and states that curves are synthetic. No asset claims native inference, measured benchmark numbers, or a recorded runtime session.
- **Diagram facts:** `qbin-v2-layout` reflects `docs/spec/qbin-v2.md` (header 128 B, directory N×64 B at 128, 64-byte-aligned section payloads, footer 64 B, section IDs/groups 1–2, 16–19, 32–33, 48–52, 64–70, 80–84, 96–103, feature bits 0–7). `architecture` and `workflow` reflect `docs/spec/architecture.md` and landed Run 2 CLI/compiler/doctor/chat/inspect/train behavior.

## Palette/source basis

- Surfaces/accents/text/signals from `studio/src/design/tokens.css`.
- Key values used: canvas `#080c12`, surface `#0f1620`, raised `#131c28`, elevated `#182331`, border `#223044`, text `#e8eef6`, muted `#9aa9bd`, mint `#57e3c2`, sky `#62b6ff`, green `#47df9a`, amber `#f6be5c`, coral `#ff6f7f`, violet `#b49cff`, pink `#ff8fab`, orange `#ff9e64`.
- Screen content mirrors landed Run 2 facts (Studio tabs/shortcuts, 19 doctor checks, compile stages, inspect Layers/Tensors views, chat slash commands/modes and explicit demo backend, train dashboard demo data/checkpoints), while remaining illustrative mockups.

## Verification and limitations

- The only executable thing used was a temporary deterministic Python asset generator for the static TUI/ANSI/cast text files. It asserted 20 ANSI/TXT pairs at the target dimensions (120×36 and 80×24) and generated 10 casts. That temporary generator was **deleted** before finishing; no generator/build script remains in `docs/assets/`.
- TUI `.txt` outputs were inspected as text for layout/overflow and regenerated after fixes (including compact graph rows, inspect-model footer/border overlap, compact inspector footer, and palette backdrop dimming).
- No application code was compiled, built, started, or tested; no test suite, type check, linter, or formatter was run; no `git` command was run.
- SVGs were authored against token/spec values and reviewed as source, but were not opened in a browser or headless SVG renderer in this environment.
- `.cast` files are static single-frame snapshots, not terminal recordings.
- The parent README/site was not wired to these assets (outside allowed write scope).

## Open items / follow-ups

1. **README/site wiring:** embed the SVG diagrams/brand assets and link or render the TUI mockups where desired; adjust paths for the site base URL.
2. **Final CLI theme tokens:** Run 2 CLI design tokens had not landed under a dedicated CLI token source at authoring time; assets use the Studio tokens from `studio/src/design/tokens.css`. If final CLI theme values differ, regenerate the palette sheet and ANSI TUI cells together.
3. **Runtime captures:** replace static TUI mockups (and single-frame casts) with real captures when a capture pipeline is available, preserving file names/contracts or updating consumers together.
4. **Spec drift:** if `docs/spec/qbin-v2.md`, `docs/spec/architecture.md`, or Run 2 CLI defaults change, update the corresponding diagrams/TUI text and re-check counts/labels.

## Final file list

- `docs/assets/README.md`
- `docs/assets/brand/{qwan-mark.svg,qwan-lockup-dark.svg,qwan-lockup-light.svg,qwan-glyphs.txt}`
- `docs/assets/palette/qwan-palette.svg`
- `docs/assets/diagrams/{architecture,qbin-v2-layout,workflow}.{svg,txt}`
- `docs/assets/tui/{studio-home,graph-viewer,train-dashboard,chat-repl,doctor,inspect-model,inspect-tensor,compile-live,settings,command-palette}-{wide,compact}.{ansi,txt}`
- `docs/assets/casts/{studio-home,graph-viewer,train-dashboard,chat-repl,doctor,inspect-model,inspect-tensor,compile-live,settings,command-palette}.cast`
- `docs/swarm/A41-report.md`
