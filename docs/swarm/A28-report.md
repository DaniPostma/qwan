# A28 Report — Run 3: qbin v3 Compiler Backend / Codegen

Owner: A28 (Run 3). Scope: complete qbin v3 backend codegen under
`src/compiler/backend/` and this report. Normative reference:
`docs/spec/qbin-v3.md` §§1–26.

No compile, build, run, test, check, lint, or git command was executed during
this run. Verification was limited to manual inspection of the written files.
No existing v2 backend files were modified.

## Files written

| File | Contents |
|---|---|
| `src/compiler/backend/qbin_v3_types.hpp/.cpp` | v3 container/section constants, section ID/kind/name/payload-version tables, header/section flags, feature bits, dtype/quant enums, record sizes, overflow/alignment helpers, dtype formulas. |
| `src/compiler/backend/qbin_v3_model.hpp` | Complete v3 input/build/manifest structs: `V3EmitterModel`, `V3Tensor`, `V3SparseTensor`, `V3MoEConfig`/tables, graph extras, adapter/fused/kernel/offload descriptors, streaming/bandwidth/layout configs, `V3BuildOptions`, `V3BuildCounts`, `V3BudgetSummary`, `V3BuildManifest`, `V3EmitOutput`, `V3BuildResult`. |
| `src/compiler/backend/qbin_v3_tensors.hpp/.cpp` | Dtypes 1–19 and quant schemes 0–8; dense/raw/quantized/sparse-view/tied tensor packing; sections 32/33 pv2 (`TensorDirHeaderV3` 48 B + 256 B descriptors, header/table/region CRC32C); `placeV3Tensors`, `buildV3TensorDirectoryPayload`, `effectiveTensorBitsPerParam`. |
| `src/compiler/backend/sparse_moe.hpp/.cpp` | Sparse sections 34–36 (COO/CSR/CSC/BLOCK_COO, canonical/sorted validation, region CRCs) and MoE sections 40–43 (config, layer/expert tables, expert tensor map), synthesis and validation helpers; `emitV3Sparse`, `emitV3MoE`. |
| `src/compiler/backend/streaming_layout.hpp/.cpp` | Sections 152 (streaming plan), 153 (bandwidth hints), 154 (tensor layout) emission/validation/synthesis; `emitV3StreamingPlan`, `emitV3BandwidthHints`, `emitV3TensorLayout`, `computeV3BandwidthBudget`. |
| `src/compiler/backend/fused_kernel_codegen.hpp/.cpp` | Sections 155 (kernel selection hints), 156 (fused kernels), 157 (offload map) emission/validation; deterministic `synthesizeV3FusedKernels`. |
| `src/compiler/backend/adapter_emitter.hpp/.cpp` | Adapter preparation (`prepareV3Adapters`) and emission (`emitV3Adapters`) for sections 136/137/138 (`QADC` config 64 B, 128 B descriptors, 64 B-aligned data regions, per-region CRCs, target tensor checks, prepare/placed hooks). |
| `src/compiler/backend/qbin_v3_graph.hpp/.cpp` | Graph sections 48–52 serialization: `GraphMetaV3` 64 B, `GraphNodeV3` 96 B, v2-compatible edge/attr/attr-data records, topological ordering, `collectGraphStringsV3`, `serializeGraphV3`, auxiliary validation for external sections 53/54. |
| `src/compiler/backend/qbin_v3_emitter.hpp/.cpp` | Full IR/model-to-qbin-v3 emitter: section assembly and directory layout, header/footer/file/header/directory/section CRCs, SectionGraph (section 5), manifest JSON/build ID/budget, atomic output writes, optional self-validation, `emitQbinV3`, `compileV3`/`buildV3`. |
| `src/compiler/backend/qbin_v3_validate.hpp/.cpp` | Ordered v3 validator following §5.3, `V3ValidationSummary`, `validateQbinV3`, SHA-256 checking of `IntegrityManifest` records, SectionGraph DAG/required-edge checks, and non-executing dimensional/count/checksum `roundTripCheckV3`. |

Reused unchanged: `backend.hpp/.cpp` (`Diagnostics`), `emitter_model.hpp`
(`EmitterMetaEntry`, `EmitterGraph`, `StringInterner`, `RawSection`),
`checksum.hpp/.cpp`, and the existing v2 backend.

## Public APIs

```cpp
namespace qwan::compiler::backend {

// Emitter / manifest
std::string manifestV3ToJson(const V3BuildManifest&, bool include_build_id = true);
std::string computeBuildIdV3(const V3BuildManifest&);
void finalizeManifestV3(V3BuildManifest&);
bool emitQbinV3(const V3EmitterModel&, const V3BuildOptions&,
                Diagnostics&, V3EmitOutput&);
V3BuildResult compileV3(const V3EmitterModel&, const V3BuildOptions&);
V3BuildResult compileV3(const V3EmitterModel&, const V3BuildOptions&,
                        std::vector<std::uint8_t>& out_bytes);
V3BuildResult compileV3(const V3EmitterModel&);
inline V3BuildResult buildV3(const V3EmitterModel&, const V3BuildOptions&);

// Validator / round trip
bool validateQbinV3(const std::vector<std::uint8_t>&, Diagnostics&);
bool validateQbinV3(const std::vector<std::uint8_t>&, Diagnostics&,
                    V3ValidationSummary&);
V3RoundTripReport roundTripCheckV3(const std::vector<std::uint8_t>&);
V3RoundTripReport roundTripCheckV3(const std::vector<std::uint8_t>&, Diagnostics&);

// Stage helpers
bool placeV3Tensors(...);
bool buildV3TensorDirectoryPayload(...);
bool emitV3Sparse(...);
bool emitV3MoE(...);
bool emitV3StreamingPlan(...);
bool emitV3BandwidthHints(...);
bool emitV3TensorLayout(...);
bool emitV3KernelHints(...);
bool emitV3FusedKernels(...);
bool synthesizeV3FusedKernels(...);
bool emitV3OffloadMap(...);
bool prepareV3Adapters(...);
bool emitV3Adapters(...);
void collectGraphStringsV3(...);
bool serializeGraphV3(...);
V3BandwidthBudget computeV3BandwidthBudget(...);

}
```

## Emission format

- **Container**: 128 B header (`QWBIN3\0\0`, version 3.0, checksum alg 1,
  directory at 128), 64 B directory entries sorted by ascending payload
  offset/id, 64 B footer (`QWFTR3\0\0` / `QEND3\0\0\0`). Header, directory,
  footer, each section, and the file prefix through the footer all carry
  CRC32C (and per-section CRC32 where required by the spec). Payloads are
  aligned to `max(64, section_alignment)` with zero padding; payloads are
  limited to `2^46-1`, files to `2^48-1`, section count to 8192, and string
  entries to `2^24-1`.
- **Header flags**: required `LE | ZERO_COPY_CLEAN | HAS_SECTION_GRAPH` are
  always emitted; `STRICT_CHECKSUMS` and (by default) `DETERMINISTIC` are set;
  `STREAMING_PLAN` iff section 152 is emitted; `FUSED_PLANS` iff section 156
  is emitted. `SIGNED` is not emitted because signature verification is not
  implemented.
- **Sections emitted by the assembler**: metadata (1), strings (2), optional
  ModelConfig (3, 128 B `QMCF`), optional ModelSpec (4, 32 B header `QMSP` +
  UTF-8 content), tensor directory/data (32/33 pv2), sparse (34–36), MoE
  (40–43), graph (48–52; 48/49 pv2, 50–52 pv1), adapters (136–138), streaming
  plan/bandwidth hints/tensor layout (152–154), kernel hints/fused
  kernels/offload map (155–157), and SectionGraph (5, pv1). Caller-provided
  raw sections are preserved after validation; raw sections 6 and 7 are
  rejected by the emitter.
- **SectionGraph**: contains nodes for all emitted directory sections,
  including itself (with zero dependencies), sorted by section ID. Edges are
  sorted by `(dst, relation)` per source, encode structural dependencies,
  reject self-edges, and are checked for acyclicity. Emitted `ref_count` is 0.
- **Determinism**: string interning is finalized before graph/adapter stage
  emission; tensor names, adapters, sections, and synthesized descriptors are
  ordered deterministically. `created_unix` defaults to 0 unless explicitly
  supplied. Build IDs and manifest JSON are computed from the finalized
  manifest data.
- **Output**: optional atomic file writes for the qbin and manifest JSON;
  optional self-validation runs the v3 validator on the produced bytes.

## Compile-time budget report

`V3BuildManifest::budget` is populated from
`computeV3BandwidthBudget(model, placed_tensors)` and reports:

- total and active parameter counts;
- total weight bytes, weight bytes per generated token, KV bytes per token
  (compile-time f16 baseline at context length scaling factor 0), shared-expert
  bytes, head bytes, and total bytes per token;
- per-layer weight/KV/total byte estimates (sorted by layer ID);
- class-indexed weight and total bytes-per-token arrays for bandwidth classes
  0–31.

The estimate is explicitly analytical (not a runtime measurement). Expert
weights with `kV3TensorFlagMoEWeight` are scaled by the routed top-k fraction
when applicable; shared experts remain fully active. The manifest JSON exposes
these fields alongside section/tensor counts and checksums. Byte values and
formula assumptions are documented in `streaming_layout.hpp/.cpp`.

## Bandwidth contribution

- Tensor descriptors carry bandwidth class, prefetch priority, min/max chunk
  sizes, stream order, and quantization/scale metadata; section 153 emits
  bandwidth-hint records for classes referenced by the model.
- Section 154 emits per-tensor layout chunks with section/offset/size/CRC
  metadata; section 152 emits an ordered streaming plan honoring
  `V3StreamingConfig` memory/in-flight/queue constraints when synthesis is
  enabled.
- `computeV3BandwidthBudget` provides the compile-time traffic estimate used
  to inform streaming/offload planning and to report per-class bandwidth
  demand. No runtime performance claims are made.

## Integration notes

- Existing v2 compiler code remains untouched. Consumers include the existing
  backend headers alongside the v3 headers; all v3 public symbols live in
  `qwan::compiler::backend` with `V3`/`*V3` names to avoid v2 collisions.
- `V3EmitterModel` is the direct input API. No separate IR adapter
  (`qbin_v3_ir.hpp/.cpp`) was created within this run's hard-stop scope.
- Existing v2 `GraphMeta`/nodes are not emitted for v3; `serializeGraphV3`
  handles the v3 graph payloads. Custom ops are rejected by the graph
  serializer; raw sections 53/54 are accepted as auxiliary payloads and their
  string references are left for validation/consumers.
- The emitter's optional `self_validate` path invokes `validateQbinV3`, so
  `qbin_v3_validate.cpp` must be linked in builds using the emitter.
- Adapter hooks (`V3AdapterEmissionHooks`) run in two phases: `prepare` before
  layout/emission and `placed` once each adapter's section-138 region is fixed.
- HEADER `SIGNED` / section 7 are intentionally unsupported in both emitter
  and validator until signature verification exists; section 6
  `IntegrityManifest` can be verified by the validator when present, but the
  emitter does not synthesize it and rejects it as a raw section.

## Verification limitations

- No compilation, linking, execution, unit/integration tests, lint, or git
  checks were run per the task's hard rules. Compile-time/API/layout correctness
  was established only by source inspection against `docs/spec/qbin-v3.md`.
- The validator covers emitted container invariants, directory bounds/order/
  alignment, all checksums, strings, ModelConfig/ModelSpec/tokenizer basics,
  tensor pv2 descriptors/regions/quant metadata, sparse/MoE, graph 48–52,
  adapters, streaming/bandwidth/layout, execution descriptors, SectionGraph,
  and existing IntegrityManifest SHA-256 records.
- Validator gaps/limitations: pv1 tensor-directory validation is limited to
  header/size/count checks (deep v3 checks target the emitted pv2 layout);
  unknown non-known section IDs `>= 256` are checked for directory/CRC/bounds
  only; tokenizer validation covers structural counts and CRC linkage rather
  than full vocabulary/merge semantic validation; signatures are rejected
  rather than verified.
- Files were checked for completeness and contain no `TODO`, `FIXME`,
  `stub`, or `not implemented` markers at the time of writing, but this is not
  a substitute for a compiler build.
