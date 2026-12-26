# A10 Report — Compiler Backend / qbin v2 Emitter

Status: implementation complete (code only; per swarm rules no compiler,
build, test, lint, or git command was run). All files live under
`src/compiler/backend/` plus this report.

## Files delivered

| File | Purpose |
|---|---|
| `backend.hpp` / `backend.cpp` | Public API: `BuildOptions`, `BuildManifest`, `BuildResult`, `Diagnostics`, `compile(...)`, atomic file write, section name/kind registry |
| `emitter_model.hpp` | Documented internal IR hand-off model: `EmitterModel`, `EmitterGraph`, `EmitterTensor`, metadata, attrs, raw passthrough sections, `StringInterner`, op-code enum |
| `qbin_emitter.hpp` / `qbin_emitter.cpp` | Full qbin v2 assembler: header, directory, footer, string pool, meta, tensor/graph sections, passthrough groups, two-pass layout, all checksums, manifest fill |
| `tensor_placer.hpp` / `tensor_placer.cpp` | Dtype/quant resolution, f32/f16/i8/i4/i32/u8 encoding, f32/f16 helpers, symmetric quantizer with per-tensor/per-channel/per-group scales + mandatory i32 zero points, round-half-even, 64-byte block packing, optional constant dedup, 128-byte descriptor fields |
| `graph_serializer.hpp` / `graph_serializer.cpp` | Deterministic topological sort (name tie-break), edge sort by `(dst_node, dst_slot)`, per-node attr sort by key bytes, attr array packing in section 52, GraphMeta/Nodes/Edges/Attrs emission, op registry (codes 1..23 from `neural-ir.md`) |
| `checksum.hpp` / `checksum.cpp` | Self-contained reflected CRC32C and IEEE CRC32 tables, incremental classes, range helpers, FNV-1a 64 |
| `manifest.hpp` / `manifest.cpp` | Stable no-dependency JSON writer (fixed key order, 2-space indent, trailing newline), deterministic `build_id` |

## Public API (`backend.hpp` + `qbin_emitter.hpp`)

```cpp
qwan::compiler::backend::BuildResult
compile(const EmitterModel& model, const BuildOptions& options);
compile(const EmitterModel& model);                     // in-memory default
compile(const EmitterModel& model, const BuildOptions&, std::vector<uint8_t>& out);
bool emitQbin(const EmitterModel&, const BuildOptions&, Diagnostics&, EmitOutput&);
```

`BuildOptions`: `output_path`, `alignment` (32 or 64), `determinism`,
`dedup_constants`, `quantization` (F32/Int8/Int4), `granularity`
(PerTensor/PerChannel/PerGroup), `include_tokenizer`, `include_index`,
`include_patterns`, `include_reasoning`, `write_file`, `created_unix`,
`force_created_unix`, `manifest_path`.

`BuildResult`: `ok`, `diagnostics`, `bytes`, `manifest`, `output_path`,
`error()`. `Diagnostics` carries severity/code/message/section ID and
`format()`.

### IR hand-off (`EmitterModel`)

A09 lowers its IR into:

- `metadata`: key + `MetaValue` (`U64/I64/F64/Bool/String/Bytes`).
- `tensors`: `EmitterTensor` with name, shape, `dtype` (`Auto` or
  F32/F16/I8/I4/I32/U8), layout, flags, master f32 `values` or pre-encoded
  `raw_data`, quant scheme (`Auto/None/PerTensor/PerChannel/PerGroup`),
  `quant_axis`, `group_size`, optional explicit scales/zero points.
- `graph`: `EmitterGraph` with `EmitterNode`s (name, `OpCode`, output count,
  attrs) and `EmitterEdge`s (indices into `nodes` in caller order, source/dest
  slots). `EmitterAttr` covers all stored attribute types 0..9
  (`u64/i64/f64/bool/string/tensor/u64[]/i64[]/f64[]/u32[]`).
- Passthrough raw payload groups: `tokenizer_sections` (16–19),
  `index_sections` (64–70), `pattern_sections` (80/82/83/84),
  `reasoning_sections` (96–103). Payload bytes are emitted verbatim with
  caller-supplied counts/flags.

A09 only needs to populate the structs; no other header is required.

## Emission pipeline

1. Validate options; determine `created_unix` (0 for deterministic builds).
2. Merge metadata with defaults: `format.version="2.0"` (validated),
   `compiler.name`, `compiler.version`, `build.created_unix`; sort by key
   bytes; reject duplicates.
3. Collect all strings into `StringInterner` (metadata keys/strings/bytes,
   tensor names, node names, attr keys/string values), sort unique raw bytes,
   assign IDs with ID 0 = `""`.
4. Serialize generated sections:
   - Meta (with placeholder offsets for `bytes` values),
   - Strings (`QSTR` header, 16-byte entries, `data_off = align8(40+16*c)`),
   - TensorDirectory + TensorData (if any tensors),
   - Graph sections 48–52 (if graph present),
   - passthrough raw groups in allowed ID ranges.
5. Sort sections by ascending section ID; duplicate IDs / unknown IDs / size
   limits rejected.
6. Two-pass layout: `first_section_offset = align64(128 + 64*N)`; every
   section offset aligned to `max(64, entry.alignment)`; footer at
   `align64(end)`; `file_size = footer_offset + 64`.
7. Patch Meta `bytes` `value_a` to absolute file offsets inside the String
   pool data blob now that the Strings section offset is known.
8. Compute per-section CRC32C and CRC32 over exact payload bytes, build the
   64-byte directory entries, directory CRC, feature bits.
9. Build header (128 bytes) with header CRC over bytes with field 28 zeroed.
10. Assemble `[0, footer_offset)` zero-filled, compute `file_crc32c` over that
    range, build footer with `footer_crc32c` over bytes 0..63 with field 36
    zeroed, append footer.
11. Populate `BuildManifest` (sections, tensors, counts, checksums, sizes),
    compute `build_id = hex(FNV-1a-64(canonical manifest JSON without
    build_id, mixed with file_crc32c))`, return bytes.

Optional atomic write: temp file `path + ".tmp"` then `std::rename`; manifest
JSON written similarly when `manifest_path` is set.

## On-disk section map (matches `docs/spec/qbin-v2.md`)

| ID | Name | Kind | Count | Notes |
|---:|---|---:|---|---|
| 1 | Meta | 1 | records | 32-byte `MetaRec[]`, sorted keys, bytes are absolute offsets into Strings data |
| 2 | Strings | 2 | entries | `QSTR` 40 B + 16 B entries + aligned data, ID 0 = `""` |
| 16–19 | Tokenizer* | 3 | caller | passthrough (`include_tokenizer`) |
| 32 | TensorDirectory | 4 | tensor count | `QTEN` 32 B + 128 B descriptors, sorted by name |
| 33 | TensorData | 4 | 0 (BLOB) | 64-byte aligned data/scale/zero-point blocks |
| 48 | GraphMeta | 5 | 1 | `QGRF`, topologically-sorted flag |
| 49 | GraphNodes | 5 | nodes | 64 B `GraphNode[]`, topo order |
| 50 | GraphEdges | 5 | edges | 32 B `GraphEdge[]`, sorted `(dst_node, dst_slot)` |
| 51 | GraphAttrs | 5 | attrs | 32 B `GraphAttrRec[]`, per-node key-sorted |
| 52 | GraphAttrData | 5 | 0 (BLOB) | 8/4-byte aligned attribute arrays |
| 64–70 | Index* | 6 | caller | passthrough (`include_index`) |
| 80/82/83/84 | Patterns/Aliases/Pins/Cues | 7 | caller | passthrough (`include_patterns`) |
| 96–103 | Reasoning group | 8 | caller | passthrough (`include_reasoning`) |

Tensor packing: data, scales (f32), and zero points (i32) each start on a
64-byte boundary inside section 33 per spec 9.2/13.1. Quantization is
symmetric by default (`zero_point = 0`, `scale = max_abs / qmax`, qmax 127
for i8 and 7 for i4; zero range maps to scale 1.0); explicit scales/zero
points can be supplied. `i4` uses low nibble = even linear index, high
nibble = odd; odd tail high nibble is 0. Rounding is explicit round-half-even.

Graph serialization: nodes topologically sorted with deterministic name
tie-break; input edges contiguous per node; duplicate `(dst,dst)` rejected;
cycles rejected; requires at least one INPUT and one OUTPUT; node names must
be unique and must not collide with tensor names; attr keys unique per node
and sorted by raw bytes; zero-length array attributes rejected.

## Determinism notes

- Deterministic mode (default) forces `created_unix = 0`, sets header
  `DETERMINISTIC_BUILD`, and uses all canonical ordering rules from spec §23
  (string IDs sorted raw bytes, tensor descriptors sorted by name, nodes
  topological with name tie-break, edges by dst/slot, attrs by key, sections
  ascending ID, all padding/reserved zero).
- All CRCs are computed over final payloads; header/footer directory/file
  CRCs are ordered without circular dependency (directory CRC -> header CRC
  -> file CRC -> footer CRC).
- `dedup_constants` is off by default to keep tensor regions strictly
  non-overlapping for validators; when enabled identical dtype/data/scales/
  zeros blocks share section-33 offsets.
- `build_id` is reproducible from the manifest and file CRC.

## Deviations / notes for integrators

- **Section alignment**: `BuildOptions::alignment` accepts 32 or 64, but the
  spec requires every directory entry alignment >= 64 and every tensor
  data/scale/zero block on a 64-byte boundary, so emitted alignment is always
  64 (requested 32 is accepted for API compatibility, clamped on disk).
- **`quant_group_size`**: the spec table gives the descriptor field 1 byte
  but describes values 16..1024. Power-of-two group sizes up to 128 are
  emitted; larger values fail with a diagnostic instead of truncating.
- **Passthrough CRC fields**: TokenizerConfig `vocab_crc32c`, IndexConfig
  fields referencing section sizes/CRCs, and doc/postings offsets are owned
  by the producing modules (A07/A04); the backend emits payloads verbatim.
  The caller must ensure those fields match the payloads they provide.
- **Subgraphs**: v2.0 stores exactly one executable graph; there is no
  subgraph section in the spec. Subgraph structure should be flattened or
  encoded via op attributes before hand-off.
- **Value/shape metadata** is carried by the graph op attributes defined in
  `neural-ir.md` (`dtype`, `shape`, `tensor`, etc.); there is no separate
  value table section in v2.0.

## Integration notes

- **A09 (IR/passes)**: construct `EmitterModel`; map op names to `OpCode`
  (`opCodeFromName`/`opName` provided), translate IR attrs to `EmitterAttr`
  values, and either supply raw tokenizer/index/pattern payloads or leave
  groups empty. Edges use caller-order node indices; serializer remaps.
- **A14 (loader/scheduler)**: consume `compile()` bytes directly or read the
  written `.qbin`. Header/directory/footer offsets and checksums follow the
  spec exactly; loader validation should pass on emitted files (Meta contains
  `format.version="2.0"`, Strings includes empty ID 0, tensors sorted,
  graph topologically sorted with contiguous incoming edges and sorted attrs).
- **A19 (studio compiler bridge)**: call `compile(model, options)` with
  `output_path` set, or inspect `BuildResult::manifest` / `manifestToJson()`
  for section maps, counts, tensor summaries, and deterministic `build_id`.
  Diagnostics are available via `diagnostics.entries()` / `format()`; no
  exceptions are thrown by the backend API.
