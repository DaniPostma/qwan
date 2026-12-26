# A20 Report — Run 2 qbin v2 Tensor Viewer TUI

## Scope

Delivered the qbin v2 tensor descriptor parser, full-screen Textual tensor
viewer, and plain Rich inspection CLI entirely under
`cli/src/commands/inspect/tensors/`. No sibling packages (including
`cli/src/commands/inspect/model/`) were modified. The authoritative format
reference was `docs/spec/qbin-v2.md`; older provisional tensor codec layouts
were not used where they conflict with the spec.

## Shipped files

| File | Purpose |
|---|---|
| `cli/src/commands/inspect/tensors/__init__.py` | Public API re-exports; lazy `TensorInspectorApp`/`run_tui` so plain/Rich imports never import Textual. |
| `cli/src/commands/inspect/tensors/__main__.py` | `python -m commands.inspect.tensors` entry point. |
| `cli/src/commands/inspect/tensors/errors.py` | `QbinError` (stable machine codes, section/offset), `TensorSelectionError`, plain error renderer, `KNOWN_ERROR_CODES`. |
| `cli/src/commands/inspect/tensors/crc.py` | Table-driven CRC32C (Castagnoli `0x82F63B78`) and CRC32 (IEEE, `zlib.crc32` with table fallback), test-vector helper. |
| `cli/src/commands/inspect/tensors/dtype.py` | Dtype table (f32/f16/i8/i4/i32/u8), layout/quant flags, row/column-major linear indexing, raw decoding, dequantization, raw bit/hex element extraction, scale validation. |
| `cli/src/commands/inspect/tensors/qbin.py` | Complete little-endian qbin v2 header/footer/directory/string-pool/metadata/tensor-directory/tensor-data parser and validator; dataclasses `Header`, `Footer`, `SectionEntry`, `StringPool`, `MetaValue`, `TensorDescriptor`, `TensorView`, `QbinFile`. |
| `cli/src/commands/inspect/tensors/stats.py` | Streaming stats with NaN/Inf separation, bounded sample budgets, histograms + text bars, sparklines, cool-to-warm heatmap palette and 2D matrix preview, sample/bit/hex rows, JSON/CSV export, tensor comparison. |
| `cli/src/commands/inspect/tensors/render.py` | Plain Rich tables/panels for overview, header/footer, sections, metadata, tensor list/detail, stats, histogram, color heatmap, samples, bits, hexdump, comparison, and structured error panels; graceful no-Rich fallbacks. |
| `cli/src/commands/inspect/tensors/app.py` | Textual `TensorInspectorApp` with searchable/filterable tensor table, detail panels, slice/sample/hex paging, bits/hex toggles, compare, JSON/CSV export, reload, and key bindings. |
| `cli/src/commands/inspect/tensors/cli.py` | Argparse CLI for overview, sections, header/footer, metadata, list/filter, tensor detail/inspection, compare, export, JSON output, and `--tui`. |

## Parser and validation coverage

Implemented explicit `struct.Struct` layouts with compile-time size assertions:

- 128-byte header, 64-byte directory entries, 64-byte footer.
- 40-byte `StringPoolHeader`, 16-byte `StringEntry`.
- 32-byte `MetaRec`.
- 32-byte `TensorDirHeader`, 128-byte `TensorDesc`.

Validation includes:

- magic, version 2.0, header size, section count limit, known header flags,
  required LE + ZERO_COPY_CLEAN flags, checksum algorithm, reserved zeros,
  feature-bit range, directory size/offset, first-section alignment, file size
  and footer placement;
- header/footer/directory CRCs (unless `--no-crc`), file CRC, per-known-section
  CRC32C and CRC32, per-tensor data CRC32C, string-entry CRC32C hashes;
- sorted non-overlapping section payloads in bounds below footer, alignment
  (`max(64, alignment)`), zero outer gaps, footer = `align64(last_section_end)`;
- required Meta (1) and Strings (2), paired TensorDirectory (32) and
  TensorData (33), known section kinds/payload versions, unknown required
  sections rejected;
- string pool ID 0 empty, strictly ascending unique byte strings, offsets in
  `data_size`, non-overlapping string data, CRC hashes;
- metadata record size, sorted unique keys, reserved zeros, value type decoding
  (`u64`, `i64`, `f64`, `bool`, string ID, bytes file-offset range);
- tensor count/descriptor size, dtype/layout/rank, dims > 0 for rank and zero
  beyond rank, element-count limit, unique non-empty names, tied flag rejected,
  dtype/scheme compatibility, quant group/axis/scale-count rules, scale
  positive-normal f32 validation, zero-point ranges, i4 trailing high-nibble
  zero, expected data byte-size formula, 64-byte region alignment, containment,
  global non-overlap and zero padding across all TensorData regions, and data
  CRC32C.

Tensor names are sorted-checked with a warning (deterministic-build rule, not a
hard rejection). `--no-crc` skips heavy checksum verification (header, file,
directory, section, string-hash, tensor payload); structural field checks still
run. `--no-gaps` skips zero-padding checks.

## Public API highlights

```python
from commands.inspect.tensors import (
    load_qbin, parse_qbin_bytes, parse_qbin_file, QbinFile,
    QbinError, TensorSelectionError,
    tensor_stats, tensor_histogram, sparkline,
    heatmap_preview, heatmap_color, gradient_char,
    export_tensor_json, export_tensor_csv, compare_tensors,
)
```

- `load_qbin(path_or_bytes, verify_crc=True, verify_gaps=True)`
- `QbinFile.from_bytes(...)`, `QbinFile.from_file(...)`
- `QbinFile.search_tensors(query, dtype, quant, min_rank, max_rank)`
- `QbinFile.resolve_tensor(name_or_index)`
- `TensorView.samples(start, count)` (dequantized floats for f32/f16/i8/i4;
  ints for i32/u8), `.raw_bits(index)`, `.raw_bytes(start, count)`
- `tensor_stats(view, start=0, count=None, max_elements=50_000)`; budget `0`
  means full scan. (`TensorInspectorApp` defaults to a 20k stats budget.)
- Heatmap palette stops: `#1e3a8a → #0891b2 → #22c55e → #eab308 → #dc2626`;
  NaN gray; ±Inf use distinct colors. ASCII fallback uses ` ░▒▓█`.

## CLI usage

```bash
python -m commands.inspect.tensors model.qbin
python -m commands.inspect.tensors model.qbin --overview --json
python -m commands.inspect.tensors model.qbin --sections
python -m commands.inspect.tensors model.qbin --header
python -m commands.inspect.tensors model.qbin --metadata --json
python -m commands.inspect.tensors model.qbin --list
python -m commands.inspect.tensors model.qbin --list --query weight --dtype i4 --quant per-group
python -m commands.inspect.tensors model.qbin --tensor weight.lm_head --samples 32
python -m commands.inspect.tensors model.qbin --index 3 --bits --hex-offset 0x40 --hex-length 64
python -m commands.inspect.tensors model.qbin --tensor w --slice 2 --max-rows 16 --max-cols 32 --bins 24
python -m commands.inspect.tensors model.qbin --compare 0 3 --tolerance 1e-5
python -m commands.inspect.tensors model.qbin --compare a b --compare-file other.qbin
python -m commands.inspect.tensors model.qbin --tensor w --export-json out.json
python -m commands.inspect.tensors model.qbin --tensor w --export-csv out.csv --start 100 --samples 1000
python -m commands.inspect.tensors model.qbin --tui
python -m commands.inspect.tensors model.qbin --no-crc
```

Default view prints the overview then tensor list. Detail mode prints
descriptor info, statistics, sparkline, histogram, heatmap, samples, and
optional bits/hexdump. Invalid selections/slices/ranges produce structured
errors with nonzero exit codes.

### Textual TUI key bindings

| Key | Action |
|---|---|
| `q` | Quit |
| `f` | Focus search |
| `a` / `d` | Previous / next leading-dimension slice |
| `w` / `s` | Previous / next sample page |
| `p` / `n` | Previous / next hexdump page |
| `b` | Toggle raw bits panel |
| `x` | Toggle hexdump panel |
| `c` | Focus compare input |
| `e` | Export selected tensor as JSON |
| `r` | Reload file |

The TUI also provides dtype/quant Select filters, Compare / Export JSON /
Export CSV buttons, and in-app error panels for load/selection/compare/export
failures. Hex pages default to 128 bytes; sample pages default to 12 elements.

## Verification statement

Per Run 2 swarm hard rules, no compile, build, run, test, check, lint, or git
command was executed, and the implementation was not imported at runtime.
Verification was limited to careful source inspection, static cross-checking of
every struct format and field offset against `docs/spec/qbin-v2.md`, checking
imports/exports and function call signatures across modules, and reviewing
bounds checks and control flow manually. No test pass is claimed.

## Open items / integration notes

1. Parent `cli/src/commands/inspect/__init__.py` and `commands/__init__.py` are
   outside this agent's ownership and were not created; the package relies on
   Python namespace packages (or parent wiring by the CLI owner). The intended
   command name is `inspect tensors <file>`.
2. Other qbin sections (tokenizer, graph, index, patterns, reasoning) are
   section-level validated (directory kind/version/bounds/CRC) but their inner
   payload schemas are not decoded by this tensor-focused viewer; files with
   those sections should still open as long as section-level checks pass.
3. Full validation of feature-group presence beyond Meta/Strings/Tensors is
   left to the broader qbin validator/CLI integration.
4. Runtime behavior of the Textual widgets under the project's pinned Textual
   version, and Rich rendering in a real terminal, still need a smoke test by
   the integrator once running commands is permitted.
