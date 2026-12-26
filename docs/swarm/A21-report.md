# A21 Report — `qwan inspect model` (Model Explorer TUI)

## Scope

Owned paths only:

- `cli/src/commands/inspect/model/`
- `docs/swarm/A21-report.md`

No files under `cli/src/commands/inspect/tensors/` or any other agent path were touched. Per swarm rules, no build, compile, run, test, lint, or git command was executed; verification was by file inspection.

## Shipped files

| File | Purpose |
|---|---|
| `__init__.py` | Public API (`main`, `run_model_explorer`, `load_model`, `demo_model`, `build_parser`) and argparse CLI. TUI by default on a TTY, Rich report on `--no-tui`/`--rich`/`--plain`/non-TTY. |
| `errors.py` | `QBinError` with stable machine code + message + section/offset context, `QBinIOError`, `ActivationError`. |
| `formats.py` | Pure-Python CRC32C (Castagnoli) and CRC32 (IEEE) tables, f16 decoder, dtype/layout/quant names, stats, histogram, heatmap grid + ramp, hex dump, number/byte formatting. |
| `qbin.py` | Defensive qbin v2 parser/validator per `docs/spec/qbin-v2.md`: header (CRC32C), footer (CRC, end magic, optional file CRC), directory (CRC, kinds, IDs, flags, alignment, bounds, overlap, ordering), section CRC32C/CRC32, string pool (magic, sorted unique entries, hash32, data bounds), metadata values (u64/i64/f64/bool/string/bytes), tensor directory (descriptor fields, dtype/dims/quant validation, data CRC32C), tensor decoding incl. f32/f16/i32/u8/i8/i4 and per-tensor/per-channel/per-group dequantization, histogram sampling, graph meta/nodes/edges/attributes/attr data arrays, lookup/search/summary helpers. |
| `demo.py` | Deterministic in-memory demo model (`qwan-demo-tiny`): transformer-like graph (29 nodes, edges, typed attributes), 11 tensors including f32, int8 per-tensor, int4 per-group tensors, metadata, string pool, synthetic qbin sections with real payloads/digests for section previews. Deterministic demo activation generator seeded from node names. |
| `activation.py` | Activation sources: JSON sample files (`values`/`data`/`shape`, nested arrays, single or multiple activations), plain-text numeric sample files with optional `shape:` header, tensor-value samples, and deterministic per-node demo activations. Catalog, stats, heatmap, metadata rows. |
| `views.py` | Pure text view helpers: graph tree entries + ASCII tree, node/edge/section/tensor detail rows, histogram bars + stats, activation/overview/meta/search rows, tensor preview+stats bundle. |
| `rich_view.py` | Plain Rich mode (`run_rich_inspect`, `--plain` text fallback, minimal fallback if Rich is unavailable): overview, metadata, section directory + selected section hex preview, graph tree + layers + node/edge inspector, tensor details + weight histogram + decoded preview, activation stats/heatmap, search results. |
| `app.py` | Textual `ModelExplorerApp` + `run_textual`: header/footer, global search bar, split-pane tabs — Graph (tree | inspector), Layers (nodes table + edges table | node/edge detail with attributes and edges), Tensors (table | details + histogram + stats + decoded preview), Sections (table | kind/offset/size/alignment/CRC + hex preview), Activations (catalog | shape/stats/colored heatmap/sample values), Search (hits + Enter/row jump). Key bindings `q`, `/`, `r`, `1`–`6`; graceful fallback to Rich when Textual is unavailable. |

## Contracts exposed

- `main(argv: list[str] | None = None) -> int`
- `run_model_explorer(path=None, *, demo=False, tui=None, plain=False, tab=None, tensor=None, node=None, section=None, activation=None, activation_file=None, activation_tensor=None, query=None, histogram_bins=24, width=None, verify_section_crcs=True, verify_file_crc=True, doc=None) -> int`
- `load_model(path) -> QBinDocument`, `demo_model() -> QBinDocument`
- CLI flags: positional `.qbin` path (optional; omitted = demo), `--demo`, `--no-tui`/`--rich`, `--tui`, `--plain`, `--tab`, `--tensor`, `--node`, `--section`, `--activation`, `--activation-file`/`--activation-data`, `--activation-tensor`, `--query`/`-q`, `--histogram-bins`, `--width`, `--no-verify-file-crc`, `--no-verify-section-crc`.
- Exit codes: `0` success, `1` qbin/IO error (stable code printed), `2` activation file error, `130` keyboard interrupt.

## Notable behavior / robustness

- Malformed files fail with `QBinError` codes from the spec (`bad_magic`, `unsupported_version`, `truncated`, `bad_header_crc`, `bad_footer`, `bad_file_crc`, `bad_directory_crc`, `bad_section_crc`, `bad_section_bounds`, `section_overlap`, `misaligned_section`, `duplicate_section`, `unknown_required_section`, `limit_exceeded`, `bad_string_pool`, `bad_meta`, `bad_tensor`, `bad_quant`, `bad_graph`, `bad_attr`, `bad_string_id`, etc.).
- Legacy v1/v1.1 magic explicitly rejected with migration pointer.
- TUI selection/decoding errors are contained so one bad tensor does not crash the app; detail pane shows the error.
- Activation preview supports user-provided JSON/text sample data, tensor-derived samples, and deterministic demo data (no network, no external model/inference services).
- Weight histograms downsample large tensors deterministically (default cap 250,000 values) and report `sampled / total`.

## Open items / integration notes

- Parent `inspect` command package/entry wiring belongs to the integrator (`qwan_cli.main` is reserved); this module is self-contained and importable as `commands.inspect.model` from `cli/src`.
- The parser is read-only and intentionally viewer-oriented: it validates all section CRCs and structural tables plus tensor data CRC32C, but does not re-validate index/posting internals or every semantic graph shape rule beyond structural checks; unsupported section payload versions are rejected.
- No external dependencies beyond Textual/Rich are imported; Rich and Textual imports degrade to plain output when absent.
