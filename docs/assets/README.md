# QWAN visual assets

Static visual assets for the QWAN README, docs, and project site.

> **Illustrative design mockups.** The TUI assets below are static design mockups drawn from landed Run 2 UI conventions and design tokens. They are **not runtime captures** and are not screenshots of a running application. Demo/sample content is labelled where relevant (`DEMO DATA`, `DEMO BACKEND`, status/footer `mockup`).

Everything here is a static file. There is no build step, generated bundle, or runtime dependency.

## Asset map

### Brand — `brand/`

| File | Use |
| --- | --- |
| `qwan-mark.svg` | Emblem tile / avatar / compact logo |
| `qwan-lockup-dark.svg` | Horizontal lockup for dark backgrounds |
| `qwan-lockup-light.svg` | Horizontal lockup for light backgrounds |
| `qwan-glyphs.txt` | Plain-text Unicode/ASCII glyph and wordmark references |

Use the dark lockup on dark surfaces and the light lockup on light surfaces. Prefer the SVG files; keep the glyph text file for terminals and plain-text mirroring.

### Palette — `palette/`

- `qwan-palette.svg` — swatches for dark-lab and light-lab surfaces, accents, text, semantic signals, and graph node colors, with hex values.

Values follow the Studio design tokens in `studio/src/design/tokens.css`. If CLI theme tokens change, update this swatch sheet and the TUI assets together.

### Diagrams — `diagrams/`

Each diagram is available as scalable SVG for rendered docs/site use and as plain ASCII text for terminals and plain Markdown.

| Topic | SVG | Plain text |
| --- | --- | --- |
| Architecture: authoring → compiler pipeline → qbin sections → local mmap runtime | `diagrams/architecture.svg` | `diagrams/architecture.txt` |
| qbin v2 on-disk layout: header, directory, aligned sections, footer, section IDs, tensor payloads | `diagrams/qbin-v2-layout.svg` | `diagrams/qbin-v2-layout.txt` |
| Workflow: init → author → compile → validate → optional train/recompile → run locally | `diagrams/workflow.svg` | `diagrams/workflow.txt` |

Byte-level facts follow `docs/spec/qbin-v2.md` and `docs/spec/architecture.md`; the diagrams are illustrative summaries, not substitutes for those specs.

### TUI mockups — `tui/`

Ten screens, each in two terminal widths and two formats:

- **Wide:** `120 × 36` — `<screen>-wide.ansi`, `<screen>-wide.txt`
- **Compact:** `80 × 24` — `<screen>-compact.ansi`, `<screen>-compact.txt`

| Screen | Description |
| --- | --- |
| `studio-home` | Studio home overview, quick actions, workspace summary, modules, recent work |
| `graph-viewer` | Studio graph explorer, selected node inspector, attributes and edges |
| `train-dashboard` | Training dashboard with synthetic `DEMO DATA` curves, config, checkpoints, log |
| `chat-repl` | Chat REPL with slash-command help and clearly labelled `DEMO BACKEND` echo reply |
| `doctor` | `qwan doctor` check table (19 checks), progress, log, PASS/WARN/SKIP summary |
| `inspect-model` | Model Explorer on the Layers view: graph nodes, edges, selected node detail |
| `inspect-tensor` | Model Explorer on the Tensors view: tensor table, dtype/shape, stats, histogram, preview |
| `compile-live` | `qwan compile` live pipeline stages, diagnostics, logs |
| `settings` | Studio settings: theme, sidebar, recent work, workspace/state info |
| `command-palette` | Command palette overlay over a dimmed Studio home backdrop |

Formats:

- **`.ansi`** — truecolor 24-bit ANSI text using the QWAN palette (foreground/background colors and bold). Best viewed in a terminal with truecolor support.
- **`.txt`** — plain-text companion with the same layout, no escape sequences. Useful in diffs, plain docs, and terminals without color.
- **`.cast`** — in `casts/`, one asciicast v2 file per screen. Each is a **single-frame static snapshot** of that screen's wide ANSI layout, with a title marking it as a design mockup. These are not recordings of a live TUI session.

The thin space/marker choices are intentional for 80- and 120-column output; open the matching width variant rather than reflowing the other one.

## Using these assets

### In the repository README

SVGs can be embedded directly (paths are relative to the repository root):

```markdown
![QWAN architecture](docs/assets/diagrams/architecture.svg)

![QWAN logo](docs/assets/brand/qwan-lockup-dark.svg)
```

For GitHub/plain Markdown where an ANSI file is not rendered as an image, link to the ANSI/TXT asset or include the ASCII diagram in a fenced code block:

````markdown
```text
docs/assets/diagrams/workflow.txt
```
````

Example fenced inclusion by copying the text file's contents into the README keeps diagrams readable in plain-text renderers. Link the SVG when rendering is supported.

### On the docs site or landing page

Copy or serve the static files and reference them with relative URLs. From a docs page under `docs/`, the paths are:

```html
<img src="assets/diagrams/architecture.svg" alt="QWAN v2 architecture" width="100%">
<img src="assets/tui/inspect-tensor-wide.ansi" alt="QWAN Model Explorer tensor mockup">
```

If the site uses a different base path, adjust `/assets/...` accordingly. For TUI visuals on a web page, prefer a rendered image produced by your site pipeline or an ANSI renderer; raw `.ansi` files are terminal-oriented text. The `.txt` files are safe fallbacks and the `.svg` files scale cleanly at any size.

### Viewing TUI assets locally

```sh
# truecolor ANSI mockup
less -R docs/assets/tui/studio-home-wide.ansi
cat docs/assets/tui/inspect-tensor-compact.ansi

# plain-text fallback (same layout, no color)
less docs/assets/tui/train-dashboard-wide.txt
```

For `.cast` files, use any asciicast v2–compatible player or a text editor. Because each cast has one output frame at time `0.0`, playback shows a static mockup frame rather than an animation.

### Width guidance

| Context | Recommended assets |
| --- | --- |
| README hero / desktop docs / site overview | SVG brand lockup and diagrams; `*-wide` TUI mockups (`120 × 36`) |
| Narrow docs column / mobile fallback / 80-column docs | `*-compact` TUI mockups (`80 × 24`); SVG diagrams scaled down |
| Plain terminal, email, or no-color docs | `*.txt` TUI files, `diagrams/*.txt`, `brand/qwan-glyphs.txt` |
| Slide decks or terminal recordings | SVG diagrams and brand files; wide `.ansi` or `.cast` references, clearly labelled as mockups |

The `.txt` ASCII diagrams are unwrapped monospace text; give them a viewer wide enough for the full line rather than hard-wrapping them. Use the SVG versions when space is constrained.

## Caveats and maintenance

- Do not present these assets as real benchmark output, training output, or native inference. Chat and train mockups explicitly show demo labels; the echo chat backend does not run a native runtime.
- If a real runtime capture pipeline lands, keep the existing file names/contracts or update consumers together, and replace the mockup status markers only for genuinely captured content.
- To update an asset, edit the static file directly (or re-render from a real capture process) and keep the wide/compact dimensions and plain-text companion in sync.
- Source references used while authoring: `studio/src/design/tokens.css`, `docs/spec/qbin-v2.md`, `docs/spec/architecture.md`, and landed Run 2 CLI/Studio/compile/doctor/chat/inspect/train modules.
