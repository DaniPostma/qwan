# Run 3 A24 — QBIN GRAPH / KERNEL STORE Report

## Scope and constraints
Implemented the qbin v3 neural graph encoding, fused-kernel/offload descriptors,
section graph helpers, and kernel store using C++17 standard library only.
No build, test, lint, or git commands were run; verification is manual review
against `docs/spec/qbin-v3.md`, `docs/spec/qbin-v2.md`,
`docs/spec/neural-ir.md`, and `docs/spec/perf-kernels.md`.

## Files
- `src/qbin/graph/graph_ir.hpp` — extended existing `Node` (source-compatible
  defaults) with `tensor_ref`, `subgraph_id`, `kernel_hint_index`
  (`0xFFFFFFFF` = none).
- `src/qbin/graph/graph_v3.hpp` / `.cpp` — graph v3 constants, records,
  StringTable/StringPool, canonicalization, validation, sections 48–54,
  op ID mapping, topology helpers.
- `src/qbin/graph/section_graph_v3.hpp` / `.cpp` — section 5 `SectionGraph`
  encode/decode/validation, required closure, deterministic topological order.
- `src/qbin/kernels/fused_kernels.hpp` / `.cpp` — sections 155–157:
  `KernelSelectionHints`, `FusedKernels`, `OffloadMap`, validation, FNV-1a
  fingerprint/pattern helpers, bandwidth estimate.
- `src/qbin/kernels/kernel_store.hpp` / `.cpp` — deterministic kernel registry,
  selection with stored hints, section storage/encode/apply/validate,
  compatibility and version negotiation helpers.
- `docs/swarm/A24-report.md` — this report.

Existing Run 1 graph files and `qbin::graph::crc32c` were left intact.

## Graph v3 formats (sections 48–54)
All payloads are little-endian explicit-offset records; strings are 32-bit IDs
into section 2 StringPool (`StringTable` ID 0 always `""`, sorted unique).
- Section 48 `GraphMetaV3` pv2, 64 B, magic `QGRF`; flags bit0 topo, bit1
  dynamic shapes, bit2 op registry present, bit3 subgraphs present, bit4
  section refs. pv1 decodes v2 32 B meta.
- Section 49 `GraphNodeV3` pv2, 96 B nodes; pv1 decodes v2 64 B nodes.
- Section 50 `GraphEdge` 32 B; sorted by
  `(dst_node, dst_slot, src_node, src_slot)` with contiguous destination slots.
- Section 51 `GraphAttrRec` 32 B + section 52 attribute data blob.
  Mapped types: I64→1, F64→2, Bool→3, String→4, IntList→7, FloatList→8.
  `AttrType::Bytes`, graph-level attrs/metadata, and empty list attributes are
  rejected.
- Section 53 `OpRegistry` header 48 B `QOPR` + `OpDescRec` 64 B +
  zero padding + `AttrSchemaRec` 32 B. Only custom ops (ID ≥ 1000) emitted;
  decoder starts from built-ins and enforces registry rules.
- Section 54 `Subgraphs` header 16 B `QSGB` + `SubgraphRec` 32 B sorted by ID;
  contiguous node slices derived from existing `SubgraphRef` ranges.

Canonicalization deterministically topological-sorts nodes (tie-break by old
node ID, then name), assigns IDs `0..N-1`, rebuilds sorted edges and derives
inputs/outputs from INPUT/OUTPUT nodes. Graph validation requires at least one
INPUT and OUTPUT node and enforces `src_node < dst_node`.

Existing in-memory op IDs differ from qbin-v3 spec IDs. Conversion helpers
`qbin_v3_op_id_from_graph` / `graph_op_id_from_qbin_v3` map built-ins
(spec INPUT=1, OUTPUT=2, CONST=3, MATMUL=4 … DEQUANTIZE=23); custom IDs ≥ 1000
are preserved, reserved 24..999 rejected.

## Section 5 SectionGraph
Header 48 B magic `QSGR`, pv1, flag bit0 complete; node records 24 B, edge
records 16 B, reference records 24 B. Relations 1..11, reference kinds 1..9.
Encoder computes aligned offsets (`nodes_off=48`, `edges_off=align8(48+n*24)`,
`refs_off=align8(edges_off+e*16)`). Validation rejects self/cyclic edges,
invalid sort/uniqueness, and unresolved references unless complete flag rules
allow optional targets. Closure and topological-order helpers are provided.

## Fused kernels and iGPU offload metadata (sections 155–157)
- Section 155 `KernelSelectionHints` (magic `QKSH`, pv1, 48 B header + 64 B
  records), sorted unique by `(priority, op_id, key_str, tensor_id)`. Validates
  op registry membership, node-kind/op agreement, backend ID, flags,
  occupancy ≤ 100, string IDs, tensor bounds when supplied, and conflicting
  required hints.
- Section 156 `FusedKernels` (magic `QFKS`, pv1, 48 B header + 128 B
  descriptors), dense `kernel_id == index`, non-overlapping contiguous node
  slices, `covered_node_count` equal to total covered nodes, 64-byte-aligned
  workspace, batch bounds, valid op/backend/kind/strings. Helpers compute FNV-1a
  descriptor fingerprint, op-slice pattern ID, and bandwidth estimates.
- Section 157 `OffloadMap` (magic `QOFL`, pv1, 48 B header + 64 B records),
  sorted unique by `(tensor_id, layer_id, expert_id, data_offset)`, dense
  `entry_id`, residency 0..4, alignment power-of-two in [64, 2^20], 64-byte
  aligned offsets, tensor-size-aware bounds/non-overlap, total resolved bytes
  for device/unified/disk-stream residency, and device budget checks.

## Kernel store
`KernelEntry` carries stable string `kernel_id`, qbin-v3 `op_id`, `BackendId`,
fusion kind, precision/backend feature bits (`I8`, `I4`, `Fp8`, `Bf16`, `Igpu`,
`Deterministic`, `Reference`, `Portable`), deterministic/fallback flags,
priority, batch bounds, workspace, tiling/workgroup/occupancy, kernel/payload
versions, and bandwidth metadata. Validation enforces feature/flag coherence,
64-byte workspace alignment, occupancy ≤ 100, and finite non-negative bandwidth.

`KernelStore` maintains sorted registry entries with deterministic
`find_by_op` / `find_by_backend` / `find_by_op_and_backend` ordering by
`(priority, kernel_id)`. Selection filters by op, features, determinism, batch
bounds, and fallback policy; applies stored section-155 hints (including
required hints, preferred hints, strict-preferred policy, fallback-allowed
flags, key constraints for kernel/variant/backend/tiles/workgroup/occupancy,
and unknown-key forward compatibility); ranks deterministically by fallback
status, preferred backend, priority, and kernel ID; and returns rationale and
applied-hint pointer. Setters canonicalize and validate sections 155–157 before
committing. `apply_section_payload` and `encode_section` round-trip canonical
payloads; `validate_all` rechecks stored sections against supplied string,
registry, tensor-size, and graph-node metadata. Compatibility helpers cover
kernel entries, section payload version negotiation (sections 155–157 support
pv1), and offload entry capability/device requirements.

`make_kernel_entry_from_fused` converts a section-156 descriptor into a
`KernelEntry`, mapping supported-precision flag bits and composing a stable
kernel ID from name/variant/arch.

## Integration notes and verification limitations
- Graph encode/decode uses caller-supplied StringTable IDs; graph decode
  reconstructs node output `TensorType` placeholders because v3 GraphNode only
  stores `output_count`. Callers needing shapes should retain tensor metadata
  separately.
- Graph decode cannot fully validate cross-section references (`tensor_ref`
  against tensor directory, `kernel_hint_index` bounds vs section 155 count,
  subgraph entry-node topology rules) without external metadata; these are
  intentionally left to higher-level validation.
- Section 53 decoder accepts built-in op records with name validation but does
  not perform full built-in schema comparison.
- StringPool decode requires canonical sorted/unique/contiguous string data;
  unexpected gaps are rejected to keep deterministic round-trips.
- Section 156 covered coverage is enforced as the sum of descriptor node counts
  with non-overlap validation; callers must still ensure graph slice semantics
  match the fused op as required by the spec.
- Callers remain responsible for computing directory/container CRC32C/CRC32
  values; graph helpers expose CRC32C/CRC32 utilities.
- No compilation or execution verification was possible under the run rules;
  all checks are manual inspection only.
