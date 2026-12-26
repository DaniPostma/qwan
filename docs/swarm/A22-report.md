# A22 Report — Run 3: QWAN qbin v3 Binary Specification

Owner: A22. Claimed paths: `docs/spec/qbin-v3.md`, `docs/swarm/A22-report.md`.

Verification: per swarm rules no compile/build/run/test/check/lint/git command
was executed. All verification was file inspection and manual consistency
review; the spec has not been machine-validated.

## Files shipped

| File | Purpose |
|---|---|
| `docs/spec/qbin-v3.md` | Complete QWAN qbin v3 (`QWBIN3`) binary specification: v2-shaped container with v3 magic/version/flags, section graph, tensor v3/codecs, sparse/MoE, graph v3/op registry/subgraphs, caches, instant-train, adapters, fast weights, streaming/layout, kernel/fused/offload descriptors, integrity/signing, version negotiation/migration, limits, worked examples, determinism, cross-doc compatibility. |
| `docs/swarm/A22-report.md` | This Run 3 report (replaces the earlier Run 2 doctor report). |

`qbin-v3.md` outline:

1. Conventions, terminology, errors
2. File layout (128-byte header, 64-byte directory entries, 64-byte footer, 64-byte alignment)
3. Header (magic `QWBIN3\0\0`, version 3.0, flags bits 0–7, feature bits 0–18)
4. Footer (magic `QWFTR3\0\0`, end magic `QEND3\0\0\0`)
5. Checksums (CRC32C/CRC32/SHA-256 coverage and validation order)
6. Directory, kinds 1–18, full v3 section ID allocation table
7. Varints and unchanged v2 string pool
8. Alignment, mmap-first zero-copy and normative streaming contract
9. ModelConfig, ModelSpec, TokenizerCompat, IndexBinding, BuildProvenance, MigrationHints
10. Required SectionGraph (section 5): nodes/edges/refs, relations, closure rules
11. TensorDirectory v3 (`TensorDescV3` 256 B), dtypes 1–19, packed i2/i3/i4/u2/u3/u4, quant schemes 0–8, scales/zero points, block-fp, stride/layout
12. Sparse blocks (COO/CSR/CSC/BLOCK_COO)
13. MoE config/layer/expert tables and tensor map
14. Graph v3 (`GraphMetaV3` 64 B, `GraphNodeV3` 96 B), OpRegistry, Subgraphs
15. Trace, reasoning cache, KV cache (paged/non-paged, quantized)
16. Instant-train: state, checkpoint directory/data, optimizer state, deltas, rollback, history
17. Adapters (config, directory, embedded target records, LoRA/QLoRA/prefix/control/embedding)
18. Fast weights (config, directory, data)
19. StreamingPlan, BandwidthHints, TensorLayout
20. KernelSelectionHints, FusedKernels, OffloadMap (iGPU metadata)
21. IntegrityManifest (SHA-256) and Signatures (ed25519/P-256/RSA-PSS) hooks
22. Version negotiation, v2/v3 mixed payload compatibility, v2→v3 migration, downgrade rules
23. Validation limits and stable error codes
24. Worked byte/layout examples (container, packed dtypes, quant/block-fp, sparse, section graph, KV stride, LoRA, streaming)
25. Determinism and canonical ordering rules
26. Cross-document compatibility with neural-ir/tokenizer/model-spec and implementation checklist

## Key decisions

- Container geometry stays v2-shaped: 128-byte header, 64-byte directory entries,
  64-byte footer/alignment, directory sorted by ascending payload offset. v3
  changes magic (`QWBIN3\0\0`, `QWFTR3\0\0`, `QEND3\0\0\0`), version 3.0,
  flag bits (`LE`, `ZERO_COPY_CLEAN`, `STRICT_CHECKSUMS`, `DETERMINISTIC_BUILD`,
  `HAS_SECTION_GRAPH`, `SIGNED`, `STREAMING_PLAN`, `FUSED_PLANS`), and feature
  bits 8–18. `HAS_SECTION_GRAPH` is mandatory in v3; section 5 is required.
- Section kinds extended to 1–18; section count raised to 8192. Allocated IDs:
  1–8, 16–20, 32–36, 40–43, 48–54, 64–71, 80–84, 96–103, 104–127, 136–146,
  152–157. Other v3.0 IDs are reserved; experimental extensions remain 256+.
- v3 reader accepts v2 magic/files and v2 payload_version=1 for unchanged
  sections plus IDs 32/33/48/49; v3 files use pv2 for the upgraded tensor and
  graph records. pv1 pairs are validated with v2 rules and cannot use v3-only
  features.
- Tensor records are 256-byte `TensorDescV3` with per-region data/scales/zp
  section + offset + size + CRC, sparse/MoE/streaming/bandwidth fields;
  `TensorDirHeaderV3` is 48 B. Dtypes 1–19 include i2/i3/u2/u3/u4/f8/bf16.
  Quant schemes 0–8 cover affine per-tensor/channel/group/expert, block-fp,
  and symmetric variants; scale formats f32/f16/e8m0 and zero-point formats
  none/i8/i16/i32. Packing and dequant formulas are normative and kernels do
  all quantization work.
- Streaming is normative, not just metadata: resident chunks bounded by
  queue depth and `max_memory_bytes`; no loader may materialize all weights;
  entry ordering by `(priority, stream_order, tensor_id)` with required first
  token/prefetch/skippable flags. Bandwidth classes 1–31 are referenced by
  tensor/stream/offload records; TensorLayout supports reordered or duplicated
  chunk partitions with per-chunk CRCs.
- Integrity hooks are two-layer: existing container/section CRC32C+CRC32 plus
  optional SHA-256 IntegrityManifest (ranges cannot cover sections 6/7 to
  avoid circularity) and optional Signatures (manifest or header+directory
  anchor binding; whole-file `target_kind=2` reserved in v3.0).
- Migration from v2 is deterministic, lossless-or-fail: copy unchanged sections
  byte-for-byte, upgrade 32/33/48/49 pv1 records to pv2 with documented field
  mapping, add SectionGraph (section 5) with valid dependency edges, optionally
  emit MigrationHints; never fabricate metadata/signatures. Downgrade only
  when no v3-only feature is present.

## Consistency checks performed (inspection only)

- Verified all fixed record tables sum to their declared byte sizes and have
  no internal padding: 64-byte records for configs/hints, 96-byte
  StreamEntry/AdapterTarget/ManifestEntry/GraphNodeV3, 128-byte
  AdapterDesc/FusedKernelDesc, 160-byte FastWeightRec, 256-byte TensorDescV3.
- Fixed the section 6 table entry for `OptimizerStateRec` to 112 B to match
  §16.4.
- Checked cross-references across sections (section IDs vs document section
  numbers), header flag couplings, payload versions, offset alignment rules,
  and reserve/CRC coverage.
- Removed drafting artifacts, ambiguous questions, and contradictory wording
  found during inspection.

## Integration notes for implementers

- **A23 (format core / reader-writer):** implement magic/version dispatch
  first (v3 vs v2 compatibility), strict header/footer/directory ordering and
  alignment checks, SectionGraph closure/DAG validation (iterative), and the
  documented validation order in §5.3. Keep dispatch by `(section_id,
  payload_version)`; pv1 tensor/graph layouts remain supported.
- **A24 (index/tokenizer):** tokenizer sections 16–19 and index sections
  64–70 keep v2 layouts; use TokenizerCompat (20) and IndexBinding (71) for
  fingerprint/CRC/count bindings. IndexBinding expects TokenizerCompat
  fingerprint and model config CRC when present. No tokenizer payload layout
  changes in v3.
- **A25 (tensors/quantization):** implement dtype codes 1–19 and packing per
  §11.3, quant schemes/semantics per §11.4, `TensorDescV3` offsets/CRCs, sparse
  descriptors (34–36) and tensor-view linkage, and MoE tensor fields. Use
  `scale_format=0/1/2` and `zero_format=0..3` consistently; migrated v2 zero
  points map to `zero_format=3` (i32). Do not dequantize in loader code.
- **A27 (runtime/streaming/execution):** enforce §8 and §19 streaming budgets/
  order; consume TensorLayout/StreamingPlan/BandwidthHints; execute fused
  kernel slices only after validating contiguous graph node slices and
  `covered_node_count`; treat kernel hints as advisory unless bit0 required;
  apply offload metadata ranges/budgets/alignment. Ensure no full-weight heap
  materialization.
- **A28 (training/runtime caches):** implement training sections 120–127 with
  exact 112-byte `OptimizerStateRec`, delta chains/step consistency, rollback
  continuity and history; adapters 136–138 with target table embedded in
  section 138; fast weights 144–146 applied by `(step_id, entry_id)`; trace/
  reasoning/KV cache sections 104–113 per §15 (KV page stride and CRC over raw
  bytes). Cross-check model fingerprint/CRC bindings where present.

- **Shared constraints:** only little-endian in-place mmap interpretation; no
  recursion in validation; overflow-checked arithmetic before any offset/size
  exposure; zero padding/reserved fields; writer canonical ordering per §25;
  signed files must reject on invalid/unverified signatures rather than
  silently proceed.
