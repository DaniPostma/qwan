# A23 — QBIN Tensor Store v3 (Run 3)

## Scope

Implemented the Run 3 qbin v3 tensor-store deliverables under
`src/qbin/tensors/`:

- Common v3 primitives, constants, section IDs/kinds, string pool view,
  CRC32C, endian helpers, dtype conversion, and feature masks.
- Tensor descriptors, layout formulas, region validation, packed integer
  codecs, scale/zero-point codecs, quantization/dequantization schemes 0–8,
  tensor bundles, and zero-copy `TensorViewV3` access.
- Sparse tensor storage (§12), MoE configuration/layer/expert/tensor-map
  tables (§13), sparse bundles/COO packing, and validation links.
- Streaming plans, bandwidth-aware hints and accounting, tensor layouts,
  bounded streaming reader, and synthesis options (§19/§20).
- Full v3 container mapping and validation (`StoreV3`), including header,
  footer, directory, section CRCs, padding, section graph DAG/refs, string
  pool, tensor/sparse/MoE/streaming/layout validation, cross-feature checks,
  and payload quantization checks.
- Integration adapters/builders for deterministic string pools, section
  blobs, container assembly/file writing, A24 resolver/dequant hooks, and
  A25 streaming chunk export.

No v2 tensor files were modified.

## Files

- `src/qbin/tensors/qbin_v3.hpp` / `.cpp`
- `src/qbin/tensors/tensor_v3.hpp` / `.cpp`
- `src/qbin/tensors/tensor_pack_v3.cpp`
- `src/qbin/tensors/tensor_quant_v3.cpp`
- `src/qbin/tensors/sparse_moe_v3.hpp` / `.cpp`
- `src/qbin/tensors/stream_v3.hpp` / `.cpp`
- `src/qbin/tensors/store_v3.hpp` / `.cpp`
- `src/qbin/tensors/adapters_v3.hpp` / `.cpp`

## API and format summary

### Containers and validation

`StoreV3::open(path, options)` maps the file read-only and validates:

- v3 header/footer magic, sizes, version, flags, feature bits, reserved
  fields, CRC32C values, file size, and footer alignment.
- Directory size/order/alignment/non-overlap, known section IDs/kinds,
  payload versions, reserved flags, compressed-section rejection, and zero
  padding gaps.
- All section CRC32C and CRC32 values during open (non-lazy validation).
- Section 5 graph decode, contiguous node edge slices, sorted unique edges
  and refs, dependency DAG acyclicity, edge/ref target constraints, and
  fixed-count ref bounds.
- Required Sections 2 and 5, header flag agreement for streaming/fused
  plans, and signature-section presence when `SIGNED` is set.
- Tensor directory regions, sparse descriptors/blobs, MoE tensor links,
  bandwidth-hint references, streaming-plan MoE references, layout chunks
  against storage sections, and quantized payload values when enabled.
- Sparse-view descriptors and v2/v3 mixed-payload pair rules.

### Zero-copy access

`TensorViewV3` exposes mapped spans for data, scales, and zero points without
copying tensor contents. `SparseBlobViewV3` exposes sparse index/value spans
directly from the mapping. `StoreV3` also provides tensor lookup by ID/name,
string access, sparse views, streaming reader binding, effective plan lookup,
and bandwidth summaries.

### Builders

`adapters_v3` provides:

- Deterministic string-pool construction (empty string ID 0, deduplication,
  unsigned-byte sorting).
- `build_container_v3` / `write_container_file_v3` with aligned section
  placement, zero padding, header/footer CRCs, directory CRCs, and feature
  flags; missing empty Strings and minimal SectionGraph are added by default.
- Section builders for tensors, sparse data, MoE tables, streaming plans,
  bandwidth hints, and tensor layouts.
- `extract_section_blobs_v3` for repack/import workflows.

## Streaming and bandwidth accounting

Streaming plans are encoded against the tensor directory and decoded with
bounds/count checks. The bounded `StreamingWeightReader` serves chunk windows
according to the plan and memory limit. Bandwidth hints are decoded and
cross-checked against tensor bandwidth-class references. Effective plans can
be explicit sections or synthesized from tensor metadata, and
`summarize_bandwidth` computes accounting from the selected plan.

## Integration notes

- **A24:** Use `make_store_tensor_resolver_v3(store)` for tensor ID/name and
  view callbacks, and `default_dequant_kernel_v3()` or a custom
  `DequantKernelV3` with `invoke_dequant_kernel_v3`.
- **A25:** Use `StoreV3::bind_streaming_reader` or
  `export_streaming_chunks_v3(store, options, use_explicit_plan, sink,
  stats)` to stream chunks to a sink without materializing whole tensors.
- **A27/A28:** Use `build_container_v3` or section builders to produce v3
  containers, then write atomically with `write_container_file_v3`.
- CMake already globs `src/qbin/*.cpp` recursively, so the new translation
  units are picked up without CMake edits.

## Verification status and limitations

- Per Run 3 instructions, no build, run, test, lint, or git operations were
  performed. The new translation units have therefore not been compiled in
  this environment.
- Deep parsing/validation is implemented for tensor, sparse, MoE,
  streaming/bandwidth/layout, graph, and string sections. Other non-tensor
  sections (for example tokenizer/index/cache/adapters/fast-weight sections)
  are handled at the container/directory/CRC level rather than semantically
  parsed by this store.
- Signature cryptography is not verified; only the presence relationship
  between the `SIGNED` header flag and Section 7 is enforced.
- Streaming layout validation checks layout/chunk consistency; detailed
  layer/expert hint semantics beyond current MoE reference checks remain
  dependent on producer-side correctness.
