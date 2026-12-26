# A32 Report — Model Explorer TUI (`studio.explorer`)

Owner: A32 (Run 2). Owned paths written: `cli/src/studio/explorer/`,
`docs/swarm/A32-report.md`. No compile, build, run, test, check, lint, or git
command was executed against project code in this pass. Verification was limited
to file inspection and read-only dependency API inspection (Textual 8.2.8
signatures in site-packages). Runtime behavior in a real terminal was not
exercised and should be covered during QA.

## What shipped

A self-contained qbin v2 model explorer for QWAN Studio: a pure-stdlib binary
reader, Rich renderables, A↔B comparison, Markdown/JSON report export, a
standalone Textual app/CLI, a reusable `ExplorerScreen`, and an embeddable
`ExplorerView` factory that plugs into A30's studio view loader.

| File | Purpose |
|------|---------|
| `cli/src/studio/explorer/qbin_reader.py` | Pure-Python qbin v2 reader using `mmap` read-only access. Parses/validates header, footer, directory, string pool, metadata, tensors (dtypes/layout/quant/dims/data regions/names), graph (meta/nodes/attrs/edges), and optional TokenizerConfig/IndexConfig summaries. Provides section/tensor/string byte access, hex dumps, tensor statistics/histograms, grouped tensor names, and search. |
| `cli/src/studio/explorer/compare.py` | `compare_readers(a, b, include_stats=...)` producing `BankComparison` with header/section/metadata/tensor/graph/string diffs (`FieldChange`, `SectionDiff`, `TensorDiff`, `MetaDiff`). |
| `cli/src/studio/explorer/render.py` | Rich renderables (Panels/Tables/Text) for overview, sections, metadata, strings, tensors/stats/histograms, tensor groups, graph overview/nodes/edges, tokenizer, index, comparison views, hex preview, structured errors with hints, help, and status line. No Textual dependency. |
| `cli/src/studio/explorer/report.py` | `build_report`, `report_to_json`, `report_to_markdown`, `write_report` (format auto-detected from `.json`, else Markdown). Includes sections, metadata, strings sample, tensors (optional stats), graph, tokenizer/index configs, checksum status, and optional comparison. |
| `cli/src/studio/explorer/screen.py` | `_ExplorerContent` shared UI logic + reusable `ExplorerScreen(_ExplorerContent, Screen)` with tree navigation, detail pane, hex preview paging, search/jump, optional compare input, report export, reload, and graceful error/empty states. |
| `cli/src/studio/explorer/view.py` | `ExplorerView(_ExplorerContent, Vertical)` embeddable widget (no Header/Footer, no `q` binding, `close_mode="none"`) and `create_view(context)` factory for A30's `ViewHost`. Resolves `context.model`, or discovers a workspace `.qbin` when no model is selected. `refresh_data()` reacts to model changes / reloads. |
| `cli/src/studio/explorer/app.py` | `ExplorerApp(App)` standalone Textual application pushing `ExplorerScreen(..., standalone=True, close_mode="exit")`. |
| `cli/src/studio/explorer/cli.py` | `build_parser()` / `main(argv)` CLI: positional bank path, `--compare`, `--export FILE`, `--format markdown|json`, `--plain`, `--no-stats`, `--samples N`, `--no-verify`, `--version`. Non-TTY (or `--plain`) prints a Markdown report instead of starting Textual; `--export` writes a report headlessly. |
| `cli/src/studio/explorer/__main__.py` | `python -m studio.explorer` entry point. |
| `cli/src/studio/explorer/__init__.py` | Public exports; reader/compare/report symbols import with stdlib only; Textual-dependent symbols (`ExplorerScreen`, `ExplorerView`, `create_view`, `ExplorerApp`, `main`) are lazily resolved via module `__getattr__`. |

## Reader contract and validation (`qbin_reader.py`)

- **Stable errors:** `QbinError(code, message, section_id=None, offset=None)` with
  stable string codes (`bad_magic`, `legacy_v1`, `truncated`, `io_error`,
  `bad_header_crc`, `bad_footer`, `bad_file_crc`, `bad_directory_crc`,
  `bad_section_crc`, `bad_section_bounds`, `section_overlap`,
  `misaligned_section`, `duplicate_section`, `unknown_required_section`,
  `bad_directory`, `bad_record_size`, `bad_string_pool`, `bad_meta`,
  `bad_tensor`, `bad_quant`, `bad_graph`, `bad_attr`, `bad_tokenizer`,
  `bad_index`, `unsupported_feature`, `unsupported_version`, `limit_exceeded`).
- **Defaults:** `QbinReader(path, verify_checksums=True,
  verify_tensor_data=False, strict=True)`. Header/footer/directory/file/section
  CRC32C checks are verified by default (`--no-verify` skips checksum checks but
  structural validation still runs). Per-tensor data CRC32C validation is
  opt-in via `verify_tensor_data=True` because it hashes every tensor payload.
  `strict=True` accepts qbin 2.0 only; reserved flags/features/versions fail
  explicitly.
- **Safety limits:** section count (4096), alignment (≤1 MiB), defensive bounds
  checks on every region/slice, and bounded stats sampling (default 16,384
  elements, configurable) so malformed/huge files fail cleanly instead of
  copying payloads wholesale.
- **Tensor stats:** min/max/abs-max/mean/std, zeros, NaN/Inf counts, scale
  min/max for quantized tensors, and a fixed-bin histogram; reports clearly mark
  when values are sampled/dequantized. i4 packed values are decoded as
  low-nibble-even. Stats are cached per tensor.
- **Search:** substring/prefix matching across sections, metadata, tensors,
  graph nodes, edges (prefix `edge:` or `graph:`), and string pool, with optional
  prefixes `tensor:`, `meta:`, `section:`, `string:`, `node:`, `edge:`, `graph:`;
  ranked, bounded results (`SearchHit(kind, key, label, score, detail)`).
- **Hex:** section-aware offsets; `section_hex`/`tensor_hex` return paged lines
  with absolute offsets, and `hex_dump`/`hex_dump_lines` helpers are exported.

## TUI / reusable screen

`ExplorerScreen(path=None, *, compare_path=None, standalone=False,
show_chrome=True, verify_checksums=True, stats_samples=16384,
close_mode=None, export_path=None)`:

- **Tree:** Overview, Sections (each section + Hex preview child), Metadata,
  Strings (bucketed, capped at 1000 tree entries; full data remains searchable),
  Tensors grouped by layer/name prefix (with Summary), Graph (summary, nodes up
  to 1000, edges up to 500), Tokenizer, Retrieval Index, and optional Compare
  branch. Large lists cap tree rows and direct users to search.
- **Detail + hex panes:** selecting a node updates the Rich detail panel and a
  paged hex preview (512 bytes/page) for sections, section sub-nodes, strings,
  and tensors. `z`/`x` page previous/next with status feedback and clamping.
- **Search/jump:** `s`/`/` focuses search; Enter searches and selects the match,
  pressing Enter again cycles hits; expands ancestors and scrolls/selects the
  tree node when it is materialized, otherwise still opens the detail view.
- **Compare:** `c` focuses the compare-path input; Enter loads bank B (or clears
  comparison if empty), builds comparison diff nodes, and updates status. Failed
  compare loads are shown as a structured error while keeping bank A usable.
- **Export:** `e` writes `<bank>.report.md` (or `export_path`, which may end in
  `.json`) using the same report builder and current comparison.
- **Reload:** `r` re-opens the current bank and compare bank from disk.
- **Close:** `q` pops the screen by default, exits the app when
  `standalone=True`, does nothing for `close_mode="none"`, or follows explicit
  `close_mode="pop"|"exit"|"none"`. `ExplorerView` omits the `q` binding so the
  studio shell keeps its own quit handling.
- **Lifecycle:** readers are closed on reload and on `on_unmount`; missing/corrupt
  files render structured error panels instead of tracebacks; no model shows a
  helpful placeholder.
- **Public methods:** `load_path(path, compare_path=None)` / `set_path`,
  `set_compare_path(path)`, `reload()` (safe before or after mount).

## A30 studio integration

`cli/src/studio/explorer/__init__.py` exposes `create_view(context)`. A30's
`commands/studio/views.py` probes mount names, then factory names
(`create_view` etc.), then widget classes; `create_view` returns an
`ExplorerView` widget (`Vertical` subclass) suitable for mounting inside
`ViewHost`. It:

- uses `context.model` when set (even if missing, so the user sees a clear
  load error rather than a stale/unrelated bank);
- otherwise uses A30's `discover_models(workspace, recent)` if importable, then
  falls back to a deterministic workspace `.qbin` scan;
- implements `refresh_data()`: reloads when the selected model changes, clears
  to placeholder when selection is cleared, and re-reads the same bank when
  refreshed; mounts with `show_chrome=False` and `close_mode="none"`.

`ExplorerScreen` can also be pushed onto any Textual app via
`app.push_screen(ExplorerScreen(path, standalone=False, show_chrome=False))`.

## Standalone usage

```bash
python -m studio.explorer path/to/model.qbin
python -m studio.explorer path/to/model.qbin --compare old.qbin
python -m studio.explorer path/to/model.qbin --export out.md
python -m studio.explorer path/to/model.qbin --compare old.qbin --export diff.json
python -m studio.explorer path/to/model.qbin --plain --no-stats
```

`ExplorerApp(path, compare_path=..., export_path=...)` is the programmatic app
entry. In `--export` and non-TTY/`--plain` paths the CLI never imports Textual's
app; it reports reader errors as `error [code]: ...` on stderr with exit code 1.

## Review fixes applied before handoff

- Replaced `@on` decorators with naming-convention handlers
  (`on_tree_node_selected`, `on_input_submitted`) because Textual's metaclass
  only scans concrete class dictionaries, not non-DOMNode mixins.
- Explicitly copied `DEFAULT_CSS`/`BINDINGS` on `ExplorerScreen` and
  `ExplorerView`/`DEFAULT_CSS` on the widget so Textual collects them from the
  concrete DOMNode subclass.
- Confirmed against Textual 8.2.8 that `TreeNode.add`/`add_leaf`,
  `Tree.clear`/`select_node`/`scroll_to_node`, `TreeNode.label` setter,
  `TreeNode.expand`, `Input.Submitted`, `Tree.NodeSelected`, `is_mounted`, and
  `VerticalScroll.scroll_home/scroll_end` have the signatures used.
- Reset cached search results on reload so repeating the same query re-searches
  the newly loaded bank.
- Close mmap/file handles on unmount and handle model clear/change/missing paths
  in `ExplorerView.refresh_data()`/`_resolve_context_path()`.
- Added error hints for directory/section structural codes and corrected help
  text for export/close key behavior.

## Limitations / open items

1. **No runtime verification:** No build/test/lint/run was permitted, so actual
   terminal rendering, Textual CSS parsing, event dispatch, file writes, and
   qbin fixtures were not exercised. API compatibility was checked only by
   reading installed Textual 8.2.8 source/signatures.
2. **Checksum policy:** full header/footer/directory/file/section CRC32C checks
   run by default. Per-tensor data CRC verification is opt-in
   (`verify_tensor_data=True`; not exposed as a TUI toggle, available on
   `QbinReader`). `--no-verify` keeps structural validation but skips checksums.
3. **Parser scope:** tokenizer/index sections are summarized from their config
   records; vocab/merge/score/posting payloads are shown via section metadata
   and hex preview rather than fully decoded. Pattern/reasoning tables are listed
   as sections and previewable as bytes.
4. **Tree caps:** very large string/graph lists are capped in the navigation
   tree (1000 strings, 1000 nodes, 500 edges) for responsiveness; search and
   detail views still reach beyond the tree cap when selected/rendered.
5. **Comparison identity:** `BankComparison.identical` ignores `created_unix`
   and `file_size` header differences (semantic identity), while header change
   entries and `total_differences` still report them.
6. **Dependency pins:** implementation targets Python 3.10+ and current
   Textual + Rich APIs (verified against Textual 8.2.8); older Textual releases
   may lack some methods/properties used here. Reconcile with the project's
   eventual dependency pin during integration.
7. **CLI entry wiring:** module entry is `python -m studio.explorer`; linking a
   top-level `qwan explore` command is left to the CLI integrator (A44).
