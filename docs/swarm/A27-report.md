# A27 Report — Run 3 Compiler IR + Passes v2

Status: **complete by implementation**. Per the swarm hard rules, no
compile, build, run, test, check, lint, or git command was executed; verification
was by manual file review only. All writes are inside `src/compiler/ir/` and
this report. No third-party code or AI SDK was used; the implementation is
C++17 stdlib only and reuses the Run 1 IR primitives.

## Shipped files

| File | Purpose |
| --- | --- |
| `ir_v2.hpp` / `ir_v2.cpp` | Graph IR v2 types (`GraphV2`, `Subgraph`), v2 op registry, quantization scheme codes 0–8, shape/dtype inference for all Run 1 + v2 ops, subgraph call-graph ordering, structural/type/attribute/subgraph validation, invariant checks, deterministic topological reorder, dead-node removal, node labels and metadata key helpers. |
| `bandwidth.hpp` / `bandwidth.cpp` | Per-node and whole-graph bandwidth/budget analysis: effective quant bits, sparsity storage/density, MoE active fractions, early-exit execution probabilities, activation/KV traffic, FLOPs, modeled token throughput, compute/budget/memory feasibility, per-node bandwidth attrs and stable summary. |
| `pass_manager.hpp` / `pass_manager.cpp` | Deterministic `Pass`/`PassContext`/`PassResult`/`PassBundle`/`PassManager` framework; canonical ordering by `(stage, priority, name, insertion order)`, pre/post validation, exception capture, diagnostics/metrics, bandwidth metadata application and backend metadata assembly. |
| `passes.hpp` / `passes.cpp` | Six concrete passes, their configs/plans/collectors, deterministic textual plans in graph metadata, quantization/layout plan calculators, and `make_standard_pass_manager`. |
| `qbin_v3_emit.hpp` / `qbin_v3_emit.cpp` | Serialization-free qbin v3 emission hook (`QbinV3EmitInfo`, `QbinV3Emission`, `QbinV3EmitHook`, callback adapter, `build_qbin_v3_emission`, `emit_qbin_v3`, `emit_qbin_v3_callback`). |

Existing Run 1 files under `src/compiler/ir/` are reused read-only and were not
modified.

## Public API summary

- **Graph/subgraph model:** `qwan::ir::v2::GraphV2` contains `root` (`IRGraph`),
  flat named `subgraphs` (`Subgraph { id, name, graph, attrs, loc }`), and
  graph attrs. `add_subgraph`/`find_subgraph*`, `wrap_graph`, `root_graph`.
  `subgraph_call` nodes resolve a callee by string attr `subgraph`; call cycles
  and signature mismatches are diagnosed. `subgraph_evaluation_order` returns
  callees before callers.
- **Op registry:** v2 additions: `quantize`, `dequantize`, `cross_entropy`,
  `mse`, `fused_add_norm`, `fused_attention`, `moe_router`, `moe_expert_gemm`,
  `moe_combine`, `moe_layer`, `sparse_matmul`, `sparse_linear`,
  `early_exit_gate`, `early_exit_return`, `subgraph_call`. Run 1 ops remain
  available through `find_op`/`infer_op_types`.
- **Inference/validation:** `infer_node_types_v2`,
  `infer_graph_types_v2` (callee-first order), `validate_graph_v2` with
  `ValidateOptions`, `ValidationResult::{ok,error_count,report}`, and
  `check_graph_v2_invariants`. Validation covers value/node IDs, graph IO refs,
  constants, op arity/outputs, producer links, cycle detection, subgraph calls,
  MoE/quantize/sparse attrs and type compatibility; deterministic diagnostics
  use stable `E_*`/`W_*` codes.
- **Quantization scheme enum:** `QuantScheme` values 0–8 match qbin v3
  section 11.4: `none`, per-tensor/channel/group/expert affine, block-fp,
  per-group/channel/tensor symmetric. Helpers expose names, validity, zero-point
  requirement, group-scheme classification and default bits.
- **Mutations:** `reorder_all_topological`, `remove_dead_nodes` (pure unflagged
  nodes only), plus reused Run 1 `add_value`, `add_node`, `replace_uses`,
  `remove_nodes`.
- **Pass manager:** add passes with `add_pass`/`add_passes`,
  `set_context`, `ordered_pass_names`, `run(GraphV2&)`. `PassContext` controls
  pre-validation, post-pass invariant checks, stop-on-error, bandwidth analysis,
  metadata application and `BandwidthConfig`. `PassBundle` records each pass
  (stage/priority/ok/changed/summary/errors/warnings/diagnostics/metrics), the
  bandwidth analysis, backend metadata, and summary counters.
- **qbin hook:** `QbinV3Emission` carries the graph pointer, structured
  quant-layout-fusion-early-exit plans, bandwidth analysis, selected metadata
  and diagnostics. `emit_qbin_v3`/`emit_qbin_v3_callback` reject failed bundles
  and dispatch to a backend hook/callback; `build_qbin_v3_emission` rebuilds
  plans from graph attrs after serialization even without the original bundle.

## Pass pipeline (deterministic order)

The standard manager adds passes in canonical stage order; `PassManager`
re-sorts by `(stage, priority, name, insertion order)` regardless of add order.

| Stage | Pass | Behavior and outputs |
| ---: | --- | --- |
| 10 | `MoERoutingPass` (`moe_routing`) | Validates MoE expert/top-k metadata, annotates `moe.*` router config and active fraction on expert weights, classifies router/shared/expert weights, writes `moe.plan` + MoE metadata/metrics. |
| 20 | `SparsityPass` (`sparsity`) | Inspects constant weight payloads for exact zeros and 2:4/block eligibility, computes density/storage ratio/index width, rejects patterns that save less than `min_bytes_saved_ratio`, annotates values and consumers (`sparse.*`), and optionally rewrites `linear`/`matmul` to `sparse_linear`/`sparse_matmul` with canonical `pattern`/`density`/`block_shape` attrs. Writes `sparse.plan` metadata/metrics. |
| 30 | `KernelFusionPass` (`kernel_fusion`) | Iteratively fuses matmul+add into `linear` (`linear_bias`), linear+activation into `fused_linear_activation`, and add/relu-add+norm into `fused_add_norm`; refreshes value producers and removes dead nodes; records dequant-in-loop and attention-block hints; assigns deterministic kernel IDs and writes `fusion.plan`. |
| 40 | `EarlyExitPlacementPass` (`early_exit_placement`) | Resolves configured anchors by name/ID in topological order, validates thresholds/probabilities/ambiguity, inserts `early_exit_gate` nodes (hidden + boolean exit output) for configured points, or annotates existing gates when `points` is empty. Writes `exit.*`/`early_exit.*` attrs and downstream `early_exit.exec_probability`, computes survival/expected depth, and emits `early_exit.plan`. Runs before quant/layout so inserted values are planned and laid out. |
| 50 | `QuantizationPlanPass` (`quantization_plan`) | Validates group size/formats/bits, computes per-weight plan (scheme codes, bits, group size, axis, symmetric/affine zero-point formats, scale bits, dense vs quant bytes, effective bits, quantized/float counts), annotates values/consumers with `quant.*`, writes `quant.plan` metadata/metrics. Weight overrides can come from existing value attrs, per-op scheme/bit maps, and norm/embedding/lm-head float rules. Sub-4-bit requires `allow_sub_4bit`. |
| 60 | `LayoutPass` (`layout`) | Computes aligned weight region (using quantized byte sizes when planned), activation region with liveness-based slot reuse, device/layout code (`row_major=0`, `column_major=1`), packed/constant/dynamic flags, bandwidth class and prefetch order. Annotates every value with `layout.*` and writes `layout.plan`, size and slot metadata/metrics. |

Collectors `collect_quant_plan`, `collect_layout_plan`,
`collect_fusion_plan`, `collect_early_exit_plan` reconstruct deterministic
sorted plans from value/node attrs. Plans are also stored in
`graph.root.metadata` (`moe.plan`, `sparse.plan`, `fusion.plan`,
`early_exit.plan`, `quant.plan`, `layout.plan`), so they survive graph
serialization and are exposed to backend emitters through
`PassBundle::backend_metadata`.

## Determinism, diagnostics, invariants

- Pass order is fully stable: `(stage, priority, name, insertion index)` with
  insertion index as final tie-break. Plan lists, diagnostics and scans iterate
  nodes/values in ID or sorted order, and subgraph ordering uses a sorted ready
  set.
- Each pass returns structured `Diagnostic`s plus metrics; `PassManager`
  captures `std::exception`/unknown exceptions as `E_PASS_EXCEPTION`, records
  pass metadata under `pass.<name>.*`, validates the graph before running and
  (by default) after every pass via `check_graph_v2_invariants`, and can stop
  early on errors.
- Passes re-annotate nodes/values only with namespaced attrs (`moe.*`,
  `sparse.*`, `fusion.*`, `exit.*`/`early_exit.*`, `quant.*`, `layout.*`,
  `bandwidth.*`) and keep graph structure SSA-valid after fusion/early-exit
  rewrites.

## Bandwidth and budget accounting

`analyze_bandwidth(graph, BandwidthConfig)` is read-only and deterministic:

- **Weights:** unique weight/parameter values are charged once to their first
  consumer in topological order. Parameters come from inferred value shapes;
  dense bytes use the value's raw dtype bits. Effective bits come from
  `quant.effective_bits` when present, otherwise derived from scheme/bits/group
  with scale/zero-point overhead (affine f32 scale+zero, group amortization,
  symmetric scales, block-fp). MoE active fraction, sparse density/storage
  ratio, and early-exit execution probability multiply weight traffic; a
  present zero factor correctly yields zero traffic. Constant/parameter outputs
  are not double-counted as activation writes.
- **Activations:** unique non-weight output values are charged write+read bytes
  (`2 * byte_size`), with a configurable workspace override or fallback when no
  estimate exists.
- **KV cache:** `batch * context * layers * 2 (K+V) * num_kv_heads * head_dim *
  kv_bits/8`, with layers inferred from config/model metadata or attention node
  count.
- **Per-node/FLOPs/throughput:** compute-heavy ops get `2 * active_params`
  FLOPs; attention estimate adds `4 * context * heads * head_dim` per attention
  node per token when configured. Throughput uses
  `effective_gbs = wall_gbs * efficiency`,
  `step_bytes = weight + activation + kv`,
  `tokens_per_second = effective_gbs*1e9/step_bytes * tokens_per_step`.
  Required GFLOP/s, compute headroom/feasibility, budget feasibility and memory
  working-set feasibility (dense weights + KV + activations against optional
  memory cap × safety factor) are reported.
- **Outputs:** per-node `bandwidth.*` attrs and graph metadata
  (`bandwidth.summary`, params, bytes, throughput, required_gflops,
  feasibility flags, savings, inferred_layers) plus a stable
  `bandwidth_summary()` line. The manager copies key summary values and plans
  into `PassBundle::backend_metadata` for the qbin v3 hook.

## qbin v3 integration notes

- Scheme codes 0–8 align with qbin v3 section 11.4; layout codes 0/1 align with
  section 11.5; `LayoutEntry` carries alignment/offset/size/slot/device and
  prefetch/bandwidth classes for section 19.3 `TensorLayout` and section 153
  bandwidth hints.
- The emission bundle provides structured data intended for: graph/subgraph
  sections (section 5 / 14), tensor quantization descriptors (section 11),
  sparse metadata (section 12), MoE tables (section 13), streaming bandwidth
  and layout plans (section 19), and kernel/fusion/early-exit hints (section
  20 / 14). Exact file offsets, checksums, varint/string-pool encoding, and
  byte-level section records remain owned by the backend writer (A25/A28 or the
  qbin v3 serializer implementing `QbinV3EmitHook`); the IR layer deliberately
  does not serialize bytes.
- `emit_qbin_v3*` refuses to dispatch when the pass bundle is not `ok`, builds
  the structured emission, rebuilds plans from attrs, and propagates callback
  errors. A backend can also call `build_qbin_v3_emission` directly after
  deserialization.
- Compiler consumers include `ir_v2.hpp`, `bandwidth.hpp`,
  `pass_manager.hpp`, `passes.hpp`, and `qbin_v3_emit.hpp` under
  `qwan::ir::v2`; base primitives remain in `qwan::ir`.

## Verification limitations

- No compiler, linker, unit test, fuzz test, sanitizer, lint, static analyzer,
  runtime execution, or git command was run under the swarm rules. Therefore
  compile-time diagnostics, template/overload resolution, and runtime behavior
  are unverified by execution.
- Manual review covered the new files and the reused Run 1 header signatures
  (`ir.hpp`, `lowering.hpp`) for includes, arity, attribute helpers, type
  inference calls, producer/ID maintenance after fusion and early-exit
  insertion, and pass-manager validation flow. Remaining risk is primarily
  compiler/library compatibility and subtle graph-shape edge cases that only
  tests can confirm.
- A human/CI pass should compile the `src/compiler/ir/` sources with the
  project's C++17 flags and run integration tests for: v2 op inference/type
  conflicts, subgraph cycles/order, each pass on representative graphs
  (including reruns and invalid configs), post-pass invariant checks, and qbin
  v3 hook dispatch with both success and failure bundles.
