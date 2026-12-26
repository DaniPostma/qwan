# A06 Report — QBIN Graph Store

## Scope delivered

All files are under `src/qbin/graph/` (C++17 standard library only, no
third-party code, no build/compile/test commands were run):

- `op_registry.hpp/.cpp`
- `attributes.hpp/.cpp`
- `graph_ir.hpp/.cpp`
- `graph_codec.hpp/.cpp`
- `docs/swarm/A06-report.md` (this report)

`include/qbin/` was not present in the repo at implementation time, and
`docs/spec/qbin-v2.md` currently ends at section 10 (`APPEND MARKER`), so the
graph section payload details (sections 48–52) were defined locally and are
documented below as assumptions. The layout keeps the v2 conventions: little
endian, fixed records with no implicit padding, CRC32C + IEEE CRC32,
deterministic ordering, and zero-copy read descriptors.

---

## 1. Public API summary

### `attributes.hpp/.cpp`

- `ByteSpan`: C++17 non-owning read-only byte view (`data`, `size`, `subspan`).
- `AttrType`: `I64`, `F64`, `String`, `Bool`, `IntList`, `FloatList`, `Bytes`
  with `attr_type_name` / `attr_type_from_name`.
- `AttributeValue`: typed value with `make_i64`, `make_f64`, `make_string`,
  `make_bool`, `make_int_list`, `make_float_list`, `make_bytes`; equality and
  `attribute_value_is_valid`.
- `NamedAttribute { name, value }`.
- Packed deterministic encoding:
  - `append_uvarint` / `read_uvarint` (canonical unsigned LEB128, max 10
    bytes, rejects overlong encodings and overflow);
  - `append_ivarint` / `read_ivarint` (ZigZag + uvarint);
  - `append_attr_value`, `encode_attr_value`, `decode_attr_value`,
    `decode_attr_value_exact`.
  - Wire format: 1-byte type tag then:
    - `I64`: ZigZag varint
    - `F64`: 8-byte little-endian binary64
    - `String` / `Bytes`: uvarint length + bytes
    - `Bool`: uvarint `0`/`1` (values >1 rejected)
    - `IntList`: uvarint count + count ZigZag varints
    - `FloatList`: uvarint count + count little-endian binary64
  - Decoder checks bounds, canonical varints, bool range, list count against
    remaining bytes, and rejects trailing bytes in `decode_attr_value_exact`.

### `op_registry.hpp/.cpp`

- Built-in IDs 1–23: `matmul(1)`, `linear(2)`, `embedding(3)`,
  `layernorm(4)`, `rmsnorm(5)`, `relu(6)`, `gelu(7)`, `silu(8)`,
  `softmax(9)`, `attention(10)`, `cross_entropy(11)`, `mse(12)`, `add(13)`,
  `mul(14)`, `reshape(15)`, `transpose(16)`, `concat(17)`, `cast(18)`,
  `quantize(19)`, `dequantize(20)`, `const(21)`, `input(22)`, `output(23)`.
- `OpDesc { id, name, min_arity, max_arity, attrs }`.
- `AttrSchema { name, type, required, has_default, default_value }`.
- Built-in schemas include optional defaults (for example `layernorm.eps`,
  `attention.causal`, `softmax.axis`, `reshape.shape` required, etc.).
- `OpRegistry`:
  - `with_builtins()`, `register_builtins()`, `empty()`;
  - `find(id)`, `find(name)`, `find_id(name)`, `name_of(id)`;
  - `ops()`, `sorted_ops()`;
  - `register_op` collision checks: id 0 reserved, built-in IDs/names
    reserved, custom IDs must be `>= 1000` (and not `UINT32_MAX`), duplicate
    id/name rejected, arity range and attribute schema validated (unique
    non-empty names, valid types, default type match, required attributes
    cannot declare defaults);
  - `register_custom(...)` auto-assigns from 1000 upward;
  - `register_custom_with_id(...)` for decoding op tables;
  - `validate_node_attributes(op, attrs)` rejects unknown/duplicate/wrong-type
    attributes and missing required attributes.

### `graph_ir.hpp/.cpp`

- `NodeId = EdgeId = uint32_t`; `kInvalidNodeId`, `kInvalidEdgeId`,
  `kGraphAttributeOwner = 0xFFFFFFFF`, `kMetadataOwner = 0xFFFFFFFE`.
- `DType` (`Unknown`, `F32`, `F16`, `BF16`, `I32`, `I64`, `U8`, `Bool`,
  `U32`, `F64`) and `TensorType { dtype, shape }`.
- `Node { id, op, name, input_edges, outputs (TensorType list), attributes,
  flags }`.
- `Edge { id, src_node, src_port, dst_node, dst_port, flags }`.
- `SubgraphRef { id, node, entry, name, flags }`.
- `Graph { flags, nodes, edges, inputs, outputs, attributes, metadata,
  subgraphs }`.
- Helpers: `find_node`, `find_edge`.
- Validation / topology:
  - `graph_validate_structure`: unique node/edge ids, reserved id checks,
    non-zero op id, valid dtype and dims (`>= -1`), duplicate/dangling edge
    checks, node `input_edges` consistency when populated, graph input/output
    node existence and uniqueness, attribute name/value validation, subgraph
    reference checks.
  - `graph_has_cycle` (structural error => false + error; cycle => true).
  - `graph_topological_sort`: deterministic Kahn order, ties by ascending
    `NodeId`; false on cycle or structural error.
  - `graph_validate`: structure + acyclicity.
  - `graph_validate_with_ops`: structure + op existence + incoming-edge arity
    against `min_arity..max_arity` + attribute schema validation + acyclicity.

### `graph_codec.hpp/.cpp`

- CRC helpers `crc32c` and `crc32_ieee` (bitwise reflected implementations;
  empty input returns 0).
- Disk descriptors (documentation / zero-copy record shapes):
  `GraphMetaDisk` (32 B), `NodeRecordDisk` (56 B), `EdgeRecordDisk` (24 B),
  `AttrRecordDisk` (40 B), `SubgraphRecordDisk` (24 B).
- `GraphSectionPayload { id, payload_version, bytes, crc32c, crc32 }`.
- `EncodedGraphSections = std::array<GraphSectionPayload, 5>` (IDs 48–52).
- Encode:
  - `encode_graph_sections(graph, registry, out, error)` produces the five
    section payloads with CRC fields populated;
  - `encode_graph_bundle(graph, registry, bytes, error)` and alias
    `encode_graph(...)` produce one self-contained deterministic bundle.
- Zero-copy views:
  - `GraphSectionsView::parse(array<ByteSpan,5>, view, error)` parses
    sections in order `[48,49,50,51,52]` and exposes `ByteSpan` subviews
    (`aux`, `attr_blobs`, `string_offsets`, `string_data`, `op_table`,
    `subgraph_table`) plus record accessors and string/raw attribute span
    accessors;
  - `attr_i64_view` / `attr_f64_view` return typed pointers into mapped bytes
    when host is little-endian and alignment/type checks pass;
  - `GraphBundleView::parse(span, view, error)` validates header, header CRC,
    body CRC, section alignment/order/padding and per-section CRC, then parses
    the section view.
- Decode:
  - `decode_graph_sections(sections, graph, registry, error)`;
  - `decode_graph_bundle(span, graph, registry, error)`;
  - `decode_graph(vector<uint8_t>, ...)` convenience overload.
- Decoder validates op table bounds/collisions, node/edge/attr IDs and
  references, string pool contiguity/pool membership, output shapes, attribute
  extents/alignment/types, node attribute ranges/coverage, graph input/output
  node IDs, subgraph records, and finishes with `graph_validate_with_ops`.

---

## 2. Graph binary layout (assumed sections 48–52, v2 conventions)

`GraphMeta` (section 48, 32 bytes, little-endian u32 fields):

| off | field |
|---:|---|
| 0 | `format_version` = 1 |
| 4 | `flags` (graph flags) |
| 8 | `node_count` |
| 12 | `edge_count` |
| 16 | `attr_count` |
| 20 | `attr_data_size` (size of section 52 payload) |
| 24 | `op_count` (entries in op table) |
| 28 | `subgraph_count` |

`GraphNodes` (section 49, `node_count * 56` bytes). Each record:

| off | field |
|---:|---|
| 0 | `id` |
| 4 | `op_id` |
| 8 | `name_off` (relative to string data) |
| 12 | `name_len` |
| 16 | `input_edge_off` (relative to aux region) |
| 20 | `input_edge_count` |
| 24 | `output_off` (relative to aux region, 8-aligned) |
| 28 | `output_count` |
| 32 | `attr_first` (index into GraphAttrs) |
| 36 | `attr_count` |
| 40 | `flags` |
| 44–55 | reserved zero |

`GraphEdges` (section 50, `edge_count * 24` bytes):
`id, src_node, src_port, dst_node, dst_port, flags` (all u32).

`GraphAttrs` (section 51, `attr_count * 40` bytes):
`owner_node, name_off, name_len, type, elem_count, data_off, data_len, flags,
reserved0, reserved1` (all u32). `owner_node` is a node id,
`kGraphAttributeOwner` for graph attributes, or `kMetadataOwner` for metadata.

`GraphAttrData` (section 52): 128-byte extension header followed by regions:

Extension header fields (u32, offsets relative to section 52 payload):

| off | field |
|---:|---|
| 0 | magic `"QGRA2\0\0\0"` |
| 8 | `header_size` = 128 |
| 12 | flags (reserved 0) |
| 16 | `total_size` |
| 20 | `string_count` |
| 24/28 | `aux_off` / `aux_size` |
| 32/36 | `attr_blob_off` / `attr_blob_size` |
| 40/44 | `str_offsets_off` / `str_offsets_size` |
| 48/52 | `str_data_off` / `str_data_size` |
| 56/60 | `op_off` / `op_size` |
| 64/68 | `subgraph_off` / `subgraph_size` |
| 72/76 | `graph_input_off` / `graph_input_count` (relative to aux) |
| 80/84 | `graph_output_off` / `graph_output_count` (relative to aux) |
| 88–127 | reserved zero |

Regions, in deterministic order, all 8-byte aligned where nonzero:

1. **aux**: per-node incoming edge-id arrays (`u32[]`, edge ids sorted
   ascending), per-node output descriptor arrays (`u32 dtype, u32 rank,
   i64 dims[rank]`), then graph input node-id array and graph output node-id
   array. All offsets inside aux are byte offsets from aux start.
2. **attr_blobs**: raw attribute payloads, each 8-aligned; `data_off` in
   `GraphAttrs` is relative to section 52 start. Scalars/lists are little-endian
   raw (`i64`/`f64` 8 bytes, `bool` 1 byte, int/float lists `8*elem_count`,
   `bytes` raw bytes). String attributes store `data_off`/`data_len` into the
   string data region and are pooled.
3. **string_offsets**: `string_count` pairs `(u32 off, u32 len)` relative to
   string data; entries are contiguous and sorted lexicographically by string
   (deduplicated pool, includes empty string if referenced).
4. **string_data**: concatenated string bytes.
5. **op_table**: `u32 count` then entries sorted by ascending op id:
   `u32 id, u16 min_arity, u16 max_arity, u32 name_len + name bytes,
   u32 attr_schema_count`, each schema:
   `u32 name_len + name, u8 type, u8 required, u8 has_default, u8 reserved=0`,
   optional packed `AttributeValue` default. Includes all ops in the supplied
   registry (built-ins + custom).
6. **subgraph_table**: `u32 count` then sorted-by-id records of 24 bytes:
   `u32 id, node, entry, flags, name_off, name_len`.

### Deterministic ordering

- Nodes serialized by ascending `id`.
- Edges serialized by ascending `id`; per-node input edge lists sorted by edge
  id.
- Attributes sorted by `(owner_node, name)`; node `attr_first`/`attr_count`
  point into this sorted table.
- Subgraphs sorted by `id`.
- String pool deduplicated/sorted lexicographically.
- Op table sorted by `id`.
- Graph `inputs`/`outputs` arrays preserve caller order (they are graph
  signature ports); all validation is independent of vector ordering.

### Bundle container (`encode_graph_bundle`)

Header 192 bytes, little-endian:

- 0: magic `"QGRPH2\0\0"`
- 8: `version_major` u16 = 2, 10: `version_minor` u16 = 0
- 12: `header_size` = 192, 16: flags = 0, 20: section_count = 5,
  24: reserved0 = 0, 28: `header_crc32c` (CRC32C over header with field zero)
- 32: `total_size` u64, 40: `body_crc32c` (CRC32C over bytes `[192, total_size)`),
  44: reserved1 = 0
- 48 + i*24 for i in 0..4: `offset` u64, `size` u64, `crc32c` u32,
  `payload_version` u32 (=1), corresponding to sections 48..52.
- 168–191: reserved zero.

Section payloads start at 64-byte aligned offsets; padding and tail padding
are zero. Reader validates magic/version/header CRC/body CRC/section CRCs,
bounds, ordering, alignment, and zero padding before exposing sections.

---

## 3. Integration notes

### A09 (Compiler IR + Passes)

- Build graphs with `qbin::graph::Graph`, `Node`, `Edge`, `SubgraphRef`,
  `NamedAttribute` / `AttributeValue`.
- Use `OpRegistry::with_builtins()` and `register_custom(...)` for lowering
  ops; express multi-input nodes via `Edge`s (ports in `src_port`/`dst_port`),
  and op parameters as typed node attributes matching `AttrSchema`.
- `Node.input_edges` is optional when constructing: if populated it must match
  incoming edges derived from `Graph::edges`; if empty the encoder derives
  incoming edge ids from edges.
- Before serialization call `graph_validate_with_ops(graph, registry, &err)`
  (strict DAG + arity + schema) and `graph_topological_sort` when an execution
  order is needed. Use `graph_has_cycle` for diagnostics.

### A10 (Compiler Backend)

- Serialize the graph via `encode_graph_sections(graph, registry, sections)`
  and emit payloads as qbin sections 48 (GraphMeta), 49 (GraphNodes),
  50 (GraphEdges), 51 (GraphAttrs), 52 (GraphAttrData).
- Each `GraphSectionPayload` carries `id`, `payload_version = 1`, `bytes`,
  `crc32c`, and `crc32` ready for the qbin directory entries (section kind 5
  = Graph per spec section 7). Counts for directory entries:
  node_count, edge_count, attr_count, op metadata in GraphMeta, and section 52
  is blob (`count = 0`).
- For a single-file graph artifact / test fixture use `encode_graph_bundle`
  (or `encode_graph`) and `GraphBundleView` / `decode_graph_bundle`.
- Deterministic output: same graph + registry produces byte-identical bytes.

### A14 (Loader + Scheduler)

- After mapping a qbin file and locating sections 48–52, form
  `std::array<ByteSpan,5>` in ID order and call
  `GraphSectionsView::parse(...)` for zero-copy inspection (no copies of node,
  edge, attr, string, op-table or subgraph tables; string/raw attribute spans
  and typed `i64`/`f64` views point into the mapped bytes).
- For execution, call `decode_graph_sections(...)` / `decode_graph_bundle(...)`
  to obtain an owned `Graph` and populated `OpRegistry`; decoded graph is
  validated (DAG, arity, attribute schema). Use `graph_topological_sort` for
  scheduling.
- Attribute raw arrays are 8-byte aligned within section 52; section payloads
  themselves should be mapped at their 64-byte-aligned file offsets. On
  big-endian hosts the typed zero-copy views return false; use the decoded
  owned `Graph` (endian-safe manual readers).

### Header placement note

Because `include/qbin/` did not exist and A06 is restricted to
`src/qbin/graph/` + this report, headers live in `src/qbin/graph/` with
relative includes (`"attributes.hpp"`, `"graph_ir.hpp"`, etc.). For consumers
compiled with only `-Iinclude`, A02/A20 should mirror/expose these headers
under `include/qbin/graph/` (or add `-Isrc/qbin`); internal source paths use
`#include "attributes.hpp"` within the module.

---

## 4. Assumptions and limitations

- Spec sections beyond section 10 (including graph section detailed layouts /
  section 15 alignment text) were absent; the 48–52 layouts, 56-byte node /
  24-byte edge / 40-byte attr records, 128-byte GraphAttrData extension header,
  and bundle container are A06-defined and documented above.
- Attribute raw blobs are 8-byte aligned and stored little-endian for
  zero-copy scalar/list access; packed type-tagged encoding in
  `attributes.hpp` is used for op schema defaults and standalone values.
- Graph IDs are explicit `uint32_t`; node IDs must be `< 0xFFFFFFFE` because
  `0xFFFFFFFE`/`0xFFFFFFFF` are reserved attribute-owner sentinels. Edge ID
  `UINT32_MAX` is invalid.
- Full graph validation (`graph_validate`, `graph_validate_with_ops`, codec
  encode/decode) requires a DAG; structural validation and cycle detection are
  available separately (`graph_validate_structure`, `graph_has_cycle`,
  `graph_topological_sort`).
- No build, compile, test, lint, or git command was executed per swarm rules.
