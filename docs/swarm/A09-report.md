# A09 Report — Compiler IR + Passes

## Scope

Implemented a self-contained C++17 neural IR and deterministic pass pipeline
under `src/compiler/ir/` using only the standard library. No build/compile/test
commands, git commands, or third-party dependencies were used. `docs/spec/` was
not present during implementation, and A06/A08 headers were unavailable, so
the IR is self-contained and exposes a callback/struct adapter for A08/A19 and
emits through a hook for A10.

## Files

| File | Contents |
|------|----------|
| `ir.hpp` / `ir.cpp` | `ValueId`/`NodeId`, `DType`, `TensorType` (dtype, shape with `-1` dynamic dims, device), typed `AttrValue`/`AttrMap`, `IRNode`, `IRValue`, `IRGraph`, `SourceLoc`, `Diagnostic`, `ConstantPool`, op registry, shape/dtype helpers. |
| `lowering.hpp` / `lowering.cpp` | `LoweringInput` (`TensorDecl`/`OpDecl`/`GraphNodeDecl`/`EdgeDecl`), `ModuleBridge` callback adapter, `lower_module`/`lower_from_bridge`, shape/dtype inference, lowering diagnostics. |
| `constant_folding.hpp` / `constant_folding.cpp` | Safe small-tensor f32/i64 constant folding for `add/sub/mul/div/neg/reshape/transpose/permute/cast`. |
| `op_fusion.hpp` / `op_fusion.cpp` | `matmul+add(bias) -> linear`, `linear+relu/gelu/silu -> fused_linear_activation`, norm scale/bias constant folding, attention candidate detection, fusion metadata. |
| `layout.hpp` / `layout.cpp` | Weight/activation layout assignment, packed-weight hints, placement/alignment annotations, liveness-based activation slot reuse memory plan. |
| `verify.hpp` / `verify.cpp` | Full IR verifier with structured diagnostics: ids, registry, arity, attributes, inferred types/shapes, constants, topological order/cycles, I/O contract, producer consistency. |
| `serialize.hpp` / `serialize.cpp` | Deterministic JSON-like text dump, deterministic binary container `QIR1` pack/unpack, and qbin emission hook/callback for A10. |

## Core IR (`ir.hpp`)

Namespace: `qwan::ir`.

- `DType`: `UNKNOWN`, `F32`, `F16`, `BF16`, `I64`, `I32`, `I16`, `I8`, `U8`,
  `BOOL`. `TensorType` holds `dtype`, `shape` (`-1` = dynamic) and `device`
  (default `"cpu"`); `numel()`/`byte_size()` return `-1`/`0` when unresolved.
- Constants are stored in `ConstantPool` as raw little-endian, row-major bytes
  with `TensorType` metadata and 64-byte default alignment. `intern()` dedupes
  identical payloads deterministically.
- `IRValue`: id, type, name, `is_constant`/`constant_id`, `producer` node,
  source location, attrs (used by layout for placement/plan annotations).
- `IRNode`: id, op name, inputs, outputs, attrs, name, source loc, flags
  (`kNodePure`, `kNodeFused`, `kNodeSideEffect`, `kNodeStateful`).
- `IRGraph`: values/nodes indexed by id (id == index), `inputs`, `outputs`,
  sorted string `metadata`, `constants`. Helpers: `add_value`, `add_node`,
  `toposort` (Kahn, ties by node id), `reorder_topological`, `replace_uses`,
  `remove_nodes` (compacts node ids, clears orphaned producers), `validate`.
- Op registry covers elementwise/binary/unary ops, `matmul`, `linear`,
  `fused_linear_activation`, `embedding`, `layernorm`, `rmsnorm`, `attention`,
  `scaled_dot_product_attention`, `transpose`/`permute`, `reshape`, `cast`,
  `concat`, `split`, `slice`, `gather`, reductions, `argmax`, `batch_norm`,
  `where`, `pad`, `unsqueeze`, `squeeze`, `flatten`, `constant`, `input`,
  `output`, and common activations.

## Lowering (`lowering.hpp/.cpp`)

- `LoweringInput` contains `tensors`, ordered `ops`, optional generic
  `nodes` + `edges` (edges fill ordered input slots), explicit graph
  `inputs`/`outputs` names, `metadata`, and `module_name`.
- `ModuleBridge` is a set of optional `std::function` callbacks for A08
  AST-lite structures; `adapt_bridge()` converts it to `LoweringInput` and
  `lower_from_bridge()` lowers directly.
- `lower_module()`:
  1. interns tensor declarations with initial data as constants; declared
     parameters without data become graph inputs if undefined;
  2. lowers ops in declaration order; `input`/`output` ops are treated as
     graph input/output declarations (no residual node);
  3. synthesizes names for unnamed ops/outputs, resolves or creates implicit
     values (dynamic rank-2 `f32` fallback, warning diagnostic);
  4. runs shape/dtype inference per node and merges/checks declared output
     types (diagnostics `E_TYPE_MISMATCH`, etc.);
  5. resolves the input/output contract (explicit names or inferred dangling
     values) and enforces all undefined non-constant values are graph inputs.
- Inference is exposed as `infer_node_types`, `infer_output_types`, and
  `infer_op_types`. It handles broadcasting, dtype promotion, matmul batching,
  linear `weight_layout` (`out_in` default, `in_out` for `x @ W`), embeddings,
  norms, attention shapes, reshape `-1` resolution, transpose permutations,
  concat/split/slice/gather/reduce/pad/squeeze/unsqueeze/flatten shapes and
  attribute validation.
- `LoweringResult` carries `graph` and ordered `diagnostics`; `ok()` is true
  when no error-severity diagnostics exist.

## Constant folding (`constant_folding.hpp/.cpp`)

`fold_constants(graph, FoldOptions)` repeatedly folds the first foldable node
in deterministic topological order. Supported single-output pure ops:
`add`, `sub`, `mul`, `div`, `neg`, `reshape`, `transpose`, `permute`, `cast`
with static `f32` or `i64` operands. Limits default to 4096 elements and 1 MiB.
Unsafe cases (dynamic shapes, unsupported dtypes, division by zero, integer
`INT64_MIN / -1`, out-of-range f32->i64 casts, oversized tensors) are skipped
without changing the node. Results are interned into `ConstantPool`; the output
value is marked constant and the node removed. `FoldStats` reports folded
nodes, created constants, and info diagnostics.

## Fusion (`op_fusion.hpp/.cpp`)

`fuse_graph(graph, FusionOptions)` is deterministic and preserves validity:

1. `matmul + add(bias) -> linear` (weight layout set to `in_out`, bias as third
   input; requires rank-2 matmul output/weight and broadcastable bias).
2. `linear + relu|gelu|silu -> fused_linear_activation` (single consumer,
   non-output intermediate).
3. `layernorm/rmsnorm + constant mul(scale) + constant add(bias)` folding when
   statically eligible: appends scalar/per-last-dim constant values as norm
   parameters and removes the scale/bias nodes.
4. Optional attention pattern detection (records candidate count only; no
   rewrite).

Fused nodes carry `fused_from` plus op-specific attrs (`activation`,
`weight_layout`, `folded_scale`, `folded_bias`). Counts are stored in
`graph.metadata`: `fusion.matmul_add`, `fusion.linear_activation`,
`fusion.norm_scale_bias`, `fusion.attention_candidates`, `fusion.total`.

## Layout (`layout.hpp/.cpp`)

`assign_layout(graph, LayoutOptions)` deterministically annotates every value:

- Classifies constants, declared parameters, and weight operands of
  `linear`/`fused_linear_activation`/`matmul`/`embedding`/norm ops as weights;
  everything else is activation.
- Weight layout: `packed_row_major` for static rank >= 2 weights with at least
  `pack_min_elements` (default 256), else `row_major` (user `layout` attr
  overrides). Weights get sequential aligned offsets in the weight region.
- Activation liveness intervals come from topological node positions; graph
  inputs start at 0, outputs live to end. Live values are greedily colored into
  reusable slots (first free slot with `last_end < start`, deterministic order
  by start/end/id). Slots are laid out larger-first with aligned offsets.
- Value attrs written: `layout`, `device`, `region`, `alignment`, `offset`,
  `size_bytes`, `slot`, `packed`. Graph metadata written:
  `layout.plan.weights_bytes`, `layout.plan.activation_base`,
  `layout.plan.activation_bytes`, `layout.plan.peak_bytes`,
  `layout.plan.slots`, `layout.plan.alignment`, `layout.device`.

## Verification (`verify.hpp/.cpp`)

`verify_graph(graph, VerifyOptions)` returns `VerifyResult` with ordered
`Diagnostic`s (`severity`, `code`, `message`, `node`, `value`, `loc`), `ok()`,
`error_count()`, and `report()`.

Checks include: sequential ids; valid/static dtype info; shape dims >= -1;
constant references/type/byte-count; op registry membership and arity;
attribute presence/type/range/permutation validators; inferred output
type/shape agreement; duplicate producers and stale producer fields; constant
values not produced; node inputs defined by input/constant/producer; graph
input/output existence, uniqueness, definitions, and constants not listed as
inputs; acyclic topological order (producer before consumer); optional orphan
warnings. Notable codes: `E_OP`, `E_ARITY`, `E_ATTR*`, `E_SHAPE`, `E_DTYPE`,
`E_TYPE_MISMATCH`, `E_TOPO`, `E_CYCLE`, `E_CONST_*`, `E_INPUT_*`,
`E_OUTPUT_*`, `E_PRODUCER`, `E_DUP_*`, `W_OUTPUT_EMPTY`.

## Serialization + A10 emission hook (`serialize.hpp/.cpp`)

- `dump_text(graph, SerializeOptions)` emits a stable pretty JSON-like document
  with sorted attrs/metadata, types, graph inputs/outputs, constants (optional
  bounded hex payload), values, and nodes.
- `pack_binary(graph)` / `unpack_binary(...)` implement little-endian
  container `QIR1` (magic, version, metadata, in/out ids, constants with raw
  bytes, values, nodes, typed attrs). Unpacking bounds-checks lengths and
  rejects bad magic/version/truncation/trailing bytes.
- A10 integration: implement `QbinEmitHook::emit_ir(const IRGraph&,
  const QbinEmitInfo&, std::string*)` (or use `QbinEmitCallback`) and call
  `emit_to_qbin_hook` / `emit_to_qbin_callback`. `QbinEmitInfo` exposes
  `ir_version = 1` and `graph_name` (from `metadata["module.name"]`). The hook
  receives the final annotated graph: nodes map to GraphNodes/Edges/Attrs,
  values + constant pool map to tensors, and `layout` value attrs/metadata
  provide placement and memory-plan hints.

## Recommended pipeline order

```text
lower_module / lower_from_bridge
  -> verify_graph (fail on errors)
  -> fold_constants
  -> fuse_graph
  -> verify_graph
  -> assign_layout
  -> verify_graph
  -> pack_binary / dump_text / emit_to_qbin_hook
```

Passes are deterministic and preserve graph validity; diagnostics from lowering
and verification should be surfaced with `format_diagnostics` or
`VerifyResult::report()`.

## Integration notes for A10 / A19

- Include headers via relative path from `src/compiler/backend/` (for example
  `#include "../ir/ir.hpp"`) or add `src/compiler/ir` to include paths; all IR
  translation units are picked up by the existing Makefile/CMake globs.
- A08/A19 adapters can populate `LoweringInput` directly or supply
  `ModuleBridge` callbacks. Callback nulls are treated as empty vectors.
- Node ops with explicit output names should declare them in `OpDecl::outputs`;
  inferred outputs are supported for single-output ops and `split` via attrs.
- For qbin v2 emission, tensor payloads are already row-major little-endian
  raw bytes in `ConstantPool`; layout offsets/alignments are hints in value
  attrs and `layout.plan.*` metadata.
- No external AI/model/runtime dependencies are referenced anywhere in this
  module.
