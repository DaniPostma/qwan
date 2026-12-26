# QWAN Neural IR Specification

Status: normative, version 2.0.
Audience: A05 (tensor store), A06 (graph store), A09 (compiler IR and passes),
A10 (backend), A11–A13 (runtime kernels), A14 (loader/scheduler), A15 (train).

This document defines the typed dataflow graph that a v2 `.qbin` stores and
that the QWAN runtime executes. It is the semantic counterpart to the byte
layouts in `qbin-v2.md`: byte offsets and record sizes come from `qbin-v2.md`,
while op behavior, types, attributes, shapes, layout, and training semantics
come from here.

Two representations share one op set:

1. **Compiler IR** — in memory, before serialization. Supports symbolic
   dimensions, constant folding, shape inference, and optional backward
   construction.
2. **Stored graph** — serialized in sections 48–52 of a `.qbin`. Nodes are
   topologically sorted; tensor constants live in the tensor directory;
   dimensions may contain `0` meaning "dynamic, bound at runtime".

Both use the same op codes, attribute names, and reference semantics. Any pass
in the compiler MUST preserve the reference semantics defined here.

---

## 1. Conventions

- All arithmetic is little-endian only because values are stored little-endian;
  numeric semantics are independent of byte order.
- Reference execution uses IEEE 754 binary32 (`f32`) arithmetic unless stated
  otherwise. Inputs of type `f16`, `i8`, or `i4` are converted/dequantized to
  `f32` for compute, unless an op is explicitly defined on integers.
- Reference accumulation order is fixed (left-to-right over reduction
  indices); no reassociation, no fast-math, and no fused multiply-add in the
  reference definition. Optimized kernels MAY use FMA/vectorized accumulation
  only if their results satisfy the tolerance policy in section 8.
- A **value** is a tensor with a dtype, shape, and (if quantized) a scale and
  zero-point parameterization. Edges carry values from producer output slots
  to consumer input slots.
- Rank is 1..8. Scalars are represented as rank-1 tensors of shape `[1]`; a
  rank-0 tensor is not used in v2.0.
- Symbolic dimensions in the compiler are named symbols (`B`, `S`, `H`, ...)
  or integer expressions over them. A stored graph replaces symbolic input
  dimensions with `0`; internal dimensions are still inferred from ops and
  attributes. `0` is never a valid runtime dimension after input binding.
- Shape arithmetic is checked with `u64` overflow detection. Any negative,
  zero (runtime), or overflowing dimension is a validation/execution error.

---

## 2. Tensor types and shapes

### 2.1 Dtypes

| code | name | bytes | notes |
|---:|---|---:|---|
| 1 | `f32` | 4 | IEEE 754 binary32 |
| 2 | `f16` | 2 | IEEE 754 binary16; convert to f32 for math |
| 3 | `i8` | 1 | signed 8-bit quantized values |
| 4 | `i4` | 0.5 | signed 4-bit quantized values, packed two per byte |
| 5 | `i32` | 4 | used for indices, targets, masks, integer shapes |
| 6 | `u8` | 1 | byte data, masks, raw values |

Dtype code 0 and codes 7..255 are invalid. Integer tensors (`i32`, `i8`,
`i4`, `u8`) are not implicitly promoted in elementwise arithmetic; use `CAST`.

### 2.2 Quantized tensors

A quantized tensor has dtype `i8` or `i4` plus:

- `scheme`: `per_tensor`, `per_channel(axis)`, or `per_group(axis=rank-1,
  group_size)`;
- `scales`: f32 values, count = number of quantization channels;
- `zero_points`: i32 values in the dtype's range, same count as scales.

Quantization: `q = clamp(round_half_even(x / scale) + zero_point)` where
`round_half_even` rounds ties to the nearest even integer. Dequantization:
`x = (q - zero_point) * scale`.

Channel index for a linear element index:

- `per_tensor`: 0.
- `per_channel(axis)`: `index[axis]` under the declared layout.
- `per_group(axis=rank-1)`: `floor(index[rank-1] / group_size)`.

Weight matrices are conventionally stored as `[out_features, in_features]`
with `per_channel(axis=0)`, giving one scale per output row.

### 2.3 Shapes and broadcasting

Ranked shapes are tuples of positive integers (`u64`). Elementwise ops use
NumPy-style broadcasting:

1. Align shapes from the right; the shorter rank is left-padded with 1.
2. Each dimension pair must be equal or one of them must be 1.
3. Result dimension is the non-1 dimension (or 1).
4. Broadcast strides are 0 along expanded dimensions.

No broadcasting is allowed for `MATMUL`, `LINEAR`, `EMBEDDING`, `RESHAPE`,
`TRANSPOSE`, `CONCAT`, or `ATTENTION` unless explicitly stated.

### 2.4 Layout conventions

- Activations are row-major with the feature dimension innermost:
  - token embeddings: `[B, S, H]`;
  - 2D matrices: `[M, K]` (rows by columns);
  - attention scores: `[B, heads, S, S_kv]`.
- Linear weight matrices are `[out_features, in_features]` and computed as
  `y = x @ W^T + b`. Bias shape is `[out_features]`.
- Embedding tables are `[vocab_size, dim]`, indexed by `[B, S]` integer ids
  to produce `[B, S, dim]`.
- Normalization parameters (`gamma`, `beta`, `weight`) have shape
  `[normalized_dim]` where normalized dimensions are the `axis..rank-1` dims.
- `CONCAT` concatenates along a positive/negative axis after normalizing the
  axis to `0..rank-1`. All other dimensions must match.
- A stored tensor may declare column-major layout; kernels must interpret it
  correctly. Compiler-generated tensors SHOULD be row-major. Runtime graph
  values produced by ops are always row-major unless an attribute explicitly
  says otherwise (none in v2.0).

### 2.5 Symbolic shapes

The compiler IR supports symbolic expressions:

```text
dim  ::= integer >= 1 | symbol | dim ("+"|"-"|"*"|"/") dim | "(" dim ")"
```

Only integer-valued expressions are valid. Division truncates toward zero and
must not divide by zero. The concrete graph builder evaluates every expression
at compile time for constant tensors and keeps symbolic dimensions only for
graph inputs/wires. When serializing, a dynamic input dimension is written as
`0`; the runtime binds it from the supplied input tensor and checks all
propagated dimensions match.

---

## 3. Graph model

A graph is a directed acyclic dataflow graph:

- **Node**: an operation instance with a unique name, an op code, one or more
  output slots, input slots connected by edges, and typed attributes.
- **Edge**: a connection from `(src_node, src_slot)` to `(dst_node, dst_slot)`.
- **Input node** (`OP_INPUT`): one output value; attributes `dtype` and
  `shape`; name is the exported graph input name.
- **Output node** (`OP_OUTPUT`): one input, zero outputs; name is the exported
  graph output name.
- **Constant node** (`OP_CONST`): one output; attribute `tensor` names a
  tensor ID in the tensor directory. The tensor is immutable and constant.
- At least one `INPUT` and one `OUTPUT` node are required in a stored graph.
- The graph is acyclic. Stored nodes are topologically sorted and every edge
  satisfies `src_node < dst_node`.

Execution order is node index order in the stored graph. The scheduler MAY
execute independent nodes in parallel or reorder within data dependencies as
long as observable results are identical (including floating-point results
within the tolerance policy). Values are dead after their last consumer; a
scheduler MAY reuse buffers.

### 3.1 Node and attribute representation

Each op declares its allowed input/output arity, output slots, attribute
schema, dtype/shape constraints, and backward rules. Unknown attribute keys
are invalid. Required attributes without defaults must be present. Attributes
not listed in the op table are rejected at load/compile time.

Attribute names and value types used by the op set:

| name | value type | used by |
|---|---|---|
| `dtype` | u64 dtype code or string name | `INPUT`, `CAST`, `QUANTIZE` |
| `shape` | u32[] runtime dims (`0` = dynamic) | `INPUT` |
| `tensor` | u64 tensor ID | `CONST` |
| `transpose_a`, `transpose_b` | bool | `MATMUL` |
| `has_bias` | bool | `LINEAR` |
| `vocab_size`, `dim` | u64 | `EMBEDDING` |
| `padding_idx` | i64 (`-1` = none) | `EMBEDDING` |
| `axis` | i64 | `LAYERNORM`, `RMSNORM`, `SOFTMAX`, `CONCAT` |
| `eps` | f64 | `LAYERNORM`, `RMSNORM` |
| `approximate` | string `"none"` or `"tanh"` | `GELU` |
| `num_heads`, `num_kv_heads`, `head_dim` | u64 | `ATTENTION` |
| `scale` | f64 (`0` = auto) | `ATTENTION` |
| `causal` | bool | `ATTENTION` |
| `reduction` | string `"mean"`, `"sum"`, `"none"` | `CROSS_ENTROPY`, `MSE` |
| `ignore_index` | i64 | `CROSS_ENTROPY` |
| `perm` | i64[] or u32[] | `TRANSPOSE` |
| `shape` (reshape target) | i64[] `-1` once | `RESHAPE` |
| `scheme` | string `"per_tensor"`, `"per_channel"`, `"per_group"` | `QUANTIZE` |
| `group_size` | u64 | `QUANTIZE` with per-group |

In stored graphs, `dtype` and `quantize` string enums are serialized as their
canonical strings or numeric codes as specified in the op table; the parser
accepts both where the attribute table allows.

### 3.2 Op codes

These numeric codes are stored in `GraphNode.op` (u16):

| code | op | code | op |
|---:|---|---:|---|
| 0 | `NONE` (invalid) | 12 | `SOFTMAX` |
| 1 | `INPUT` | 13 | `ATTENTION` |
| 2 | `OUTPUT` | 14 | `CROSS_ENTROPY` |
| 3 | `CONST` | 15 | `MSE` |
| 4 | `MATMUL` | 16 | `ADD` |
| 5 | `LINEAR` | 17 | `MUL` |
| 6 | `EMBEDDING` | 18 | `RESHAPE` |
| 7 | `LAYERNORM` | 19 | `TRANSPOSE` |
| 8 | `RMSNORM` | 20 | `CONCAT` |
| 9 | `RELU` | 21 | `CAST` |
| 10 | `GELU` | 22 | `QUANTIZE` |
| 11 | `SILU` | 23 | `DEQUANTIZE` |

Codes 24..65535 are reserved. Op code 0 is invalid on disk.

---

## 4. Op reference semantics

Notation: `x`, `y`, ... are inputs; `out` is the result. Shapes are written
in row-major convention. Unless an op says otherwise, all tensor inputs must
be dense, non-quantized float tensors (`f32` or `f16`) of matching dtype;
mixing dtypes requires `CAST`. Quantized weights are accepted only by
`LINEAR` and `EMBEDDING` (with explicit dequantization semantics) and the
`DEQUANTIZE` op. `f16` inputs are converted to `f32` before math and the
result is cast back to `f16` with round-to-nearest-even if the output dtype
is `f16`.

### 4.1 `INPUT` (1) and `OUTPUT` (2)

`INPUT`:

- Inputs: none. Outputs: 1.
- Attributes: `dtype` (required, dtype code/name), `shape` (required, array
  of non-negative integers; `0` = dynamic at runtime).
- Semantics: yields the value supplied for the graph input of the same name.
- Validation: shape rank 1..8; no incoming edges; name unique among nodes.

`OUTPUT`:

- Inputs: 1 (slot 0). Outputs: 0.
- Attributes: none.
- Semantics: marks its input as an exported graph output with the node's
  name. Validation: exactly one incoming edge, no outgoing edges.

### 4.2 `CONST` (3)

- Inputs: none. Outputs: 1.
- Attributes: `tensor` (required, tensor ID).
- Semantics: yields the referenced tensor. The tensor's dtype and shape are
  the output type. Quantized constants are allowed if the tensor has scales
  and zero points; consumers must explicitly dequantize or be a supported
  quantized weight consumer.
- Validation: tensor ID exists; constant tensor values are immutable; names
  unique.

### 4.3 `MATMUL` (4)

- Inputs: `A` (slot 0), `B` (slot 1). Outputs: 1.
- Attributes: `transpose_a` (bool, default false), `transpose_b` (bool,
  default false).
- Shapes:
  - `A` has shape `[..., M, K]` (rank 2 in v2.0; higher ranks are rejected),
    `B` has shape `[..., K, N]` (rank 2).
  - If `transpose_a`, `A` is logically `[K, M]` before multiplication; if
    `transpose_b`, `B` is logically `[N, K]`. Effective shapes must have
    matching inner dimension.
  - Output `[M, N]`.
- Dtype: both inputs same dtype (`f32` or `f16`); output same dtype.
- Semantics: `out[i, j] = sum_{k=0..K-1} A'[i, k] * B'[k, j]` accumulated in
  `f32` in increasing `k`.
- Backward: `dA' = dOut @ B'^T`, `dB' = A'^T @ dOut`; undo transposes.

### 4.4 `LINEAR` (5)

- Inputs: `x` (slot 0), `weight` (slot 1), `bias` (slot 2, only if
  `has_bias`). Outputs: 1.
- Attributes: `has_bias` (bool, default true).
- Weight/bias:
  - `weight` is a constant tensor of dtype `f32`, `f16`, `i8`, or `i4`.
  - If float, shape is `[out_features, in_features]`.
  - If quantized, the same logical shape `[out_features, in_features]`;
    dequantization uses the tensor's own scales and zero points. The kernel
    MUST apply dequantization per logical weight value before accumulation.
  - `bias`, when present, is a float constant of shape `[out_features]`
    (same float dtype as `x` or `f32`; cast to compute dtype).
- Input `x` shape `[..., in_features]` (rank >= 2, last dim equals
  `in_features`). Output shape `[..., out_features]`.
- Semantics: `y = x @ W^T + b` (if bias present), accumulation in `f32` over
  `in_features` in increasing index order. Quantized weights are dequantized
  element-wise (`(q - zp) * scale`) before multiplication in the reference
  definition; implementations MAY fuse integer multiply-add but must match
  within tolerance.
- Backward: `dx = dY @ W`; `dW = dY^T @ x`; `db = sum over batch dims of dY`;
  quantized weights receive no gradient (scales/zero-points are constants).

### 4.5 `EMBEDDING` (6)

- Inputs: `indices` (slot 0), `table` (slot 1, constant). Outputs: 1.
- Attributes: `vocab_size` (u64 required), `dim` (u64 required),
  `padding_idx` (i64, default `-1`).
- `indices`: dtype `i32` (or `i64`? v2 supports `i32` only), shape `[...]`
  any rank `>= 1`; output shape `[...] , dim` (insert `dim` last).
- `table`: constant shape `[vocab_size, dim]`, dtype `f32`, `f16`, `i8`, or
  `i4` (quantized tables dequantize per row or per channel).
- Each index MUST be in `[0, vocab_size)` (after ignoring `padding_idx`).
  If an index equals `padding_idx` and `padding_idx >= 0`, output row is all
  zeros. Out-of-range indices are a runtime error (no silent clamp).
- Backward: scatter-add `dOut` rows into `dTable` at each index; padding
  rows get no gradient. Quantized tables are not trained.

### 4.6 `LAYERNORM` (7)

- Inputs: `x` (slot 0), `gamma` (slot 1, optional? required for v2), `beta`
  (slot 2, required for v2). Outputs: 1.
- Attributes: `axis` (i64, default `-1`), `eps` (f64, default `1e-5`).
- `axis` is normalized to `0..rank-1`. Normalized shape is
  `x.shape[axis..rank-1]`; `gamma` and `beta` shapes must equal that suffix.
- Semantics: for each position over the normalized axes, compute mean `mu`
  and variance `var = mean((x - mu)^2)` in `f32` (biased, divide by N);
  `out = ((x - mu) / sqrt(var + eps)) * gamma + beta`. Epsilon is added
  before square root. Accumulation is over the normalized elements in
  row-major order.
- Backward: standard layer-norm gradient; `dgamma = sum(dOut * xhat)`,
  `dbeta = sum(dOut)`, `dx = (1 / N) * inv_std * (N*dOut*gamma -
  sum(dOut*gamma) - xhat * sum(dOut*gamma*xhat))` with `xhat` the normalized
  pre-affine value and `inv_std = 1/sqrt(var + eps)`.

### 4.7 `RMSNORM` (8)

- Inputs: `x` (slot 0), `weight` (slot 1). Outputs: 1.
- Attributes: `axis` (i64, default `-1`), `eps` (f64, default `1e-5`).
- Normalized shape is `x.shape[axis..rank-1]`; `weight` has that shape.
- Semantics: `rms = sqrt(mean(x^2) + eps)`, `out = (x / rms) * weight`.
  No mean subtraction; accumulate `x^2` in `f32` over normalized elements.
- Backward: `dweight = sum(dOut * x / rms)`,
  `dx = (dOut * weight) / rms - x * (sum(dOut * weight * x) / (N * rms^3))`.

### 4.8 Activations: `RELU` (9), `GELU` (10), `SILU` (11)

- Inputs: 1. Outputs: 1. Same shape and dtype as input.
- `RELU`: `out = max(x, 0)`; NaN propagates (`max(NaN, 0)` returns NaN).
- `GELU`: attribute `approximate` (`"none"` default exact erf form;
  `"tanh"` tanh approximation).
  - exact: `0.5 * x * (1 + erf(x / sqrt(2)))`
  - tanh: `0.5 * x * (1 + tanh(sqrt(2/pi) * (x + 0.044715 * x^3)))`
  - `erf`, `tanh`, `sqrt` are evaluated in `f32` using the platform's IEEE
    math functions in the reference; tolerance policy applies.
- `SILU` (swish with beta=1): `x * sigmoid(x)` where
  `sigmoid(x) = 1 / (1 + exp(-x))`; numerically stable formulation required
  for large negative/positive inputs.
- Backward:
  - ReLU: `dOut` where `x > 0`, else 0 (at exactly 0, gradient 0).
  - GELU exact derivative and tanh approximate derivative; formula is the
    analytic derivative of the chosen approximation.
  - SiLU: `dOut * (sigmoid(x) * (1 + x * (1 - sigmoid(x))))`.

### 4.9 `SOFTMAX` (12)

- Inputs: 1. Outputs: 1. Attribute: `axis` (i64, default `-1`), normalized
  to `0..rank-1`.
- Semantics: along `axis`, for each slice: `m = max_i x_i`, `e_i =
  exp(x_i - m)`, `out_i = e_i / sum_j e_j`. Max subtraction is mandatory for
  numerical stability. NaN input yields NaN output.
- Backward: for each slice `dx_i = y_i * (dOut_i - sum_j dOut_j * y_j)`.

### 4.10 `ATTENTION` (13)

- Inputs: `q` (slot 0), `k` (slot 1), `v` (slot 2), `mask` (slot 3,
  optional; presence is signaled by arity 4). Outputs: 1.
- Attributes:
  - `num_heads` (u64 required, > 0);
  - `num_kv_heads` (u64, default 0 means equal to `num_heads`; must divide
    `num_heads` or equal it; grouped-query attention repeats each KV head
    `num_heads / num_kv_heads` times);
  - `head_dim` (u64 required, > 0);
  - `scale` (f64, default 0 means `1/sqrt(head_dim)`);
  - `causal` (bool, default false).
- Shapes:
  - `q`: `[B, S_q, H]` where `H = num_heads * head_dim`.
  - `k`, `v`: `[B, S_kv, H_kv]` where `H_kv = num_kv_heads * head_dim`.
  - `mask` if present: broadcastable to `[B, num_heads, S_q, S_kv]` with
    dtype `f32`; values are additive (typically `0` or `-inf`). A boolean mask
    is not supported in v2.0; use `CAST` + arithmetic before attention.
  - Output: `[B, S_q, H]`.
- Semantics per batch `b`, query position `i`, head `h`:
  1. Split `q` into heads `[S_q, head_dim]` and `k`/`v` into KV heads; map
     query head `h` to KV head `h / (num_heads / num_kv_heads)` and repeat
     as needed.
  2. `scores[j] = scale * dot(q_i, k_j)` with dot accumulated in `f32` over
     `head_dim`.
  3. If `causal` and `S_q == S_kv`, set `scores[j] = -inf` for `j > i`.
     If `causal` and `S_q != S_kv`, align the diagonal to the bottom-right:
     mask `j > i + (S_kv - S_q)`; if `S_kv < S_q`, rows with no valid key are
     rejected at validation.
  4. If `mask` is present, add `mask[b, h, i, j]` (after broadcasting) to
     `scores[j]`.
  5. `probs = softmax(scores)` (stable max subtraction). Any row that is
     entirely `-inf` is invalid (yields NaN); validator/runtime MUST reject
     all-masked rows when detectable, and kernels propagate NaN consistently.
  6. `out_i = sum_j probs[j] * v_j`, accumulated in `f32`.
- Backward: standard attention backward through matmul, scale, mask, softmax,
  and weighted sum; masked positions receive zero gradient; KV heads sum
  gradients from their assigned query heads. The causal mask applies in both
  directions.

---

### 4.11 Losses: `CROSS_ENTROPY` (14) and `MSE` (15)

`CROSS_ENTROPY`:

- Inputs: `logits` (slot 0, `[N, C]`, rank 2, float dtype), `targets`
  (slot 1, `[N]`, dtype `i32`). Outputs: 1.
- Attributes: `ignore_index` (i64, default `-1`), `reduction` (string,
  default `"mean"`; one of `"mean"`, `"sum"`, `"none"`).
- Semantics: for each row `i`, if `targets[i] == ignore_index`, row loss is
  0 and excluded from mean denominator; otherwise `log_softmax` computed
  stably (`lse = max + log(sum(exp(x - max)))`, `loss_i = lse -
  logits[i, targets[i]]`). Targets outside `[0, C)` (other than
  `ignore_index`) are a runtime error.
- `"none"`: output shape `[N]`, dtype float. `"sum"`: scalar shape `[1]` sum
  of all row losses. `"mean"`: scalar shape `[1]`, sum divided by number of
  non-ignored rows; if all rows are ignored, output `0`.
- Backward: `dlogits[i, j] = (softmax(logits[i])[j] - 1_{j == target}) *
  dLoss_i` scaled by `1/count` for mean, 0 for ignored rows; `dtargets = 0`.

`MSE`:

- Inputs: `pred` (slot 0), `target` (slot 1); shapes and float dtype MUST
  match exactly (no broadcasting). Outputs: 1.
- Attributes: `reduction` (`"mean"` default, `"sum"`, `"none"`).
- Semantics: `diff = pred - target`, `sq = diff * diff`.
  - `"none"`: output same shape as inputs.
  - `"sum"`: scalar shape `[1]`, sum over all elements in row-major order.
  - `"mean"`: scalar shape `[1]`, sum divided by element count `prod(shape)`.
- Backward: `dpred = 2 * diff * dLoss / count` (for mean), `dtarget =
  -dpred`; scale corresponds to reduction.

### 4.12 Elementwise: `ADD` (16), `MUL` (17)

- Inputs: 2 (`a`, `b`). Outputs: 1.
- No attributes. Both inputs must have the same float dtype (`f32` or
  `f16`); shape broadcasting applies per section 2.3.
- Semantics: elementwise `a + b` and `a * b` in `f32`, rounded to output
  dtype. NaN/Inf propagate per IEEE 754.
- Backward:
  - `ADD`: `da = reduce_broadcast(dOut, a.shape)`, `db =
    reduce_broadcast(dOut, b.shape)`.
  - `MUL`: `da = reduce_broadcast(dOut * b, a.shape)`, `db =
    reduce_broadcast(dOut * a, b.shape)`.
  - `reduce_broadcast` sums over dimensions that were expanded or missing.

### 4.13 Shape ops: `RESHAPE` (18), `TRANSPOSE` (19), `CONCAT` (20)

`RESHAPE`:

- Inputs: 1. Outputs: 1.
- Attribute: `shape` (i64 array, required; length 1..8). At most one `-1`
  wildcard; other entries must be >= 1 (0 is invalid in an attribute).
- Semantics: logical reinterpretation of row-major data; element count must
  match. The `-1` dimension is computed as `total / known_product` and must
  be exact. Data is not reordered.
- Backward: reshape gradient to input shape.

`TRANSPOSE`:

- Inputs: 1. Outputs: 1.
- Attribute: `perm` (u32 array, required; a permutation of `0..rank-1`).
  If omitted in source specs, the default is to reverse all axes, but stored
  graphs MUST store `perm` explicitly.
- Semantics: `out[d0, ..., d_{r-1}] = in[index]` where `out` axis `i`
  comes from input axis `perm[i]`. Equivalent: output shape `[in.shape[perm[0]],
  ..., in.shape[perm[r-1]]]` and output element at `o` equals input element
  at `i` with `i[perm[k]] = o[k]`.
- Backward: transpose with inverse permutation.

`CONCAT`:

- Inputs: 2 or more (variadic, `>= 1`; 1 input is identity but SHOULD be
  elided by the frontend). Outputs: 1.
- Attribute: `axis` (i64, required; normalized to `0..rank-1`). All inputs
  must have the same rank and matching dimensions on all axes except `axis`.
  Inputs may have different dtype? No — all inputs must have the same dtype.
- Semantics: concatenate along `axis` in input-slot order.
- Backward: split `dOut` along `axis` into slices matching each input's
  extent; each input receives its slice.

### 4.14 `CAST` (21)

- Inputs: 1. Outputs: 1.
- Attribute: `dtype` (required; target dtype code or one of `f32`, `f16`,
  `i32`, `u8`; casting to/from `i8`/`i4` is only via `QUANTIZE` /
  `DEQUANTIZE`).
- Semantics: numeric conversion with round-to-nearest-even for float to
  integer and integer to lower precision; saturation is NOT implicit for
  float->integer (out-of-range is invalid/NaN behavior? defined: clamp is
  not applied; the reference uses C++ conversion with pre-check and reports a
  runtime error if the value is outside the target range or NaN). Float
  narrowing (`f32 -> f16`) uses IEEE round-to-nearest-even; overflow produces
  `Inf`. Integer widening is exact; integer narrowing is checked in-range
  (runtime error otherwise). `f16 -> f32` is exact. No change in shape or
  layout (result is row-major).
- Backward: cast gradient back to source dtype with the same conversion
  rules; gradients are not defined for non-differentiable integer targets.

### 4.15 `QUANTIZE` (22) and `DEQUANTIZE` (23)

`QUANTIZE`:

- Inputs: `x` (slot 0, float `[d0, ..., d_{r-1}]`). Outputs: 3:
  0 = quantized tensor `q` (dtype `i8` or `i4`), 1 = scales (f32 array),
  2 = zero points (i32 array).
- Attributes: `dtype` (required, `i8` or `i4`), `scheme` (required,
  `"per_tensor"`, `"per_channel"`, or `"per_group"`), `axis` (i64, default
  `-1`, required meaning for per-channel/per-group), `group_size` (u64,
  default 0; required > 0 for per_group, power of two 16..1024).
- Shapes: for per-channel/per-group, `axis` normalizes to `0..r-1`; outputs
  scales/zero-points are rank-1 tensors of shape `[C]` where `C` is the
  number of channels defined in section 2.2. Per-tensor scales/zero-points
  have shape `[1]`.
- Reference quantization scheme (affine, asymmetric):
  - For each channel, `xmin = min(x)`, `xmax = max(x)` over channel
    elements.
  - For `i8`: `qmin = -128`, `qmax = 127`. For `i4`: `qmin = -8`, `qmax = 7`.
  - If `xmax == xmin`, set `scale = 1.0`, `zero_point = clamp(round(-xmin),
    qmin, qmax)` (or 0 if all zeros).
  - Otherwise `scale = (xmax - xmin) / (qmax - qmin)`; `zero_point =
    clamp(round_half_even(qmin - xmin / scale), qmin, qmax)`.
  - Compute `q = clamp(round_half_even(x / scale) + zero_point, qmin, qmax)`.
    `scale` is f32. This deterministic recipe is the reference; a trainer or
    compiler MAY supply externally computed scales/zero-points on tensors, in
    which case `QUANTIZE` with the same parameters is not required to match
    min/max calibration exactly, but must follow the `q` formula.
- Backward (training): straight-through estimator through `q`: `dx = dOut`
  for values inside the representable range, 0 outside; gradient to scales
  and zero-points is stopped (zero), and scale/zero-point outputs are treated
  as constants for graph training in v2.0.

`DEQUANTIZE`:

- Inputs: `q` (slot 0), `scales` (slot 1), `zero_points` (slot 2). Outputs:
  1 float tensor `x`.
- Attributes: `dtype` (required, matching `q`'s dtype `i8` or `i4`),
  `scheme`, `axis`, `group_size` with the same semantics as `QUANTIZE`.
- Semantics: `x = (q - zero_point) * scale` per channel in `f32`, output
  shape equals `q.shape`. Output dtype is `f32` (no implicit `f16`; add
  `CAST` if needed).
- Backward: `dq = dOut * scale` (treated as float gradient; only used in
  training graphs, not for inference).

---

## 5. Validation and shape inference

Before a graph is accepted (by the compiler before serialization, and by the
runtime at load), the validator performs:

1. **Op/attr check**: op code recognized; attribute keys allowed; required
   attrs present; attr value types correct; unknown attrs rejected; booleans
   are 0/1; numeric ranges valid (`eps > 0` and finite, `scale > 0` or 0,
   `head_dim > 0`, etc.).
2. **Arity/slot check**: number of incoming edges equals fixed arity, or is
   `>= 1` for `CONCAT`; each input slot has exactly one edge; producer
   `src_slot < output_count`; `OUTPUT` has exactly one input and zero outputs;
   `INPUT` and `CONST` have no inputs and one output.
3. **Dtype check**: per-op dtype rules above; `f16` and `f32` do not mix in
   elementwise/matmul ops; `ADD`/`MUL` require equal dtype; `ATTENTION`
   inputs are float; `CROSS_ENTROPY` logits float and targets `i32`;
   `EMBEDDING` indices `i32`; `DEQUANTIZE` scales `f32` and zero-points
   `i32` (constant tensors may store these types); `CAST` allowed conversions.
4. **Shape inference**: propagate shapes in topological order. Symbolic
   dimensions are unified (`B` must resolve consistently across inputs and
   ops). `RESHAPE` resolves `-1`; `CONCAT` checks matching dims; `MATMUL`
   checks inner dimensions; broadcasting checked for elementwise and mask.
   Rank must remain 1..8 and every concrete dimension > 0 (stored graph:
   dynamic `0` allowed on `INPUT`, propagated as a symbolic/dynamic dim and
   bound before execution).
5. **Quantization check**: quantized tensors have valid scheme/axis/group
   size, scale count, zero-point count, positive finite scales, in-range zero
   points; `LINEAR`/`EMBEDDING` quantized weight shapes match logical dims;
   `DEQUANTIZE` attrs match the quantized tensor's metadata.
6. **Topology check**: all nodes reachable from some `INPUT`? Not mandatory
   (dead nodes allowed but SHOULD be pruned by the compiler); every node
   reachable to an `OUTPUT` for a minimal graph. No cycles; nodes sorted in
   topological order on disk.
7. **Constant check**: `CONST` tensor IDs valid; tensor shapes/dtypes match
   uses. A `CONST` feeding a quantized consumer must carry quant metadata.
8. **Output check**: at least one `INPUT` and one `OUTPUT`; exported names
   unique across inputs and outputs of the model (and SHOULD not collide with
   internal node names).

Graphs produced by the backend MUST already satisfy all checks. The runtime
MUST re-run structural/type/shape checks sufficient to reject malformed files
before executing; full shape inference with dynamic inputs runs at bind time.

---

## 6. Constant folding

Constant folding is a compiler pass (A09/A10) over subgraphs whose inputs are
all `CONST` (or literals) and whose op is foldable. Rules:

- **Foldable ops**: `ADD`, `MUL`, `RESHAPE`, `TRANSPOSE`, `CONCAT`, `CAST`,
  `RELU`, `GELU`, `SILU`, `SOFTMAX` (on constants), `MATMUL`, `LINEAR` on
  float/quantized constants (using the reference kernels), `LAYERNORM`,
  `RMSNORM` on constants, `QUANTIZE`/`DEQUANTIZE` on constants, `EMBEDDING`
  only when the entire resulting table is enumerated by constant indices (not
  usually useful; disabled by default), and shape/layout ops generally.
- **Never fold**: `INPUT`, `OUTPUT`, ops with any dynamic dimension, ops
  whose inputs are not all constant, loss ops used by a training graph (fold
  only if the user marks constants and not part of a trainable path), and
  anything larger than the folding budget.
- **Determinism**: folding uses the exact reference semantics of section 4
  and rounds results back to the declared dtype. It MUST NOT change graph
  observable outputs beyond the tolerance policy. Folded results are stored
  as deduplicated constant tensors; identical byte content and metadata reuse
  the same tensor ID; names follow deterministic naming (`fold_<hash>` or
  node name).
- **Budget**: default maximum folded tensor size is 1 MiB per tensor and
  4 MiB total per compile unless the user overrides it. Folded constants are
  subject to the same finite-value checks.
- **Algebraic simplification** (optional, semantics-preserving): `x + 0 ->
  x`, `x * 1 -> x`, identity `RESHAPE` to same shape, identity `TRANSPOSE`
  with `perm = [0..r-1]`, `CONCAT` of one input, double `CAST` that is
  lossless. Do not drop NaN/Inf-affecting identities (`x * 0` is not 0 for
  NaN/Inf; `x + 0` may change `-0.0` sign, so only simplify when the spec
  permits and signed-zero behavior is not observable; conservative default:
  only identity reshape/transpose/concat/cast).

Constant folding MUST preserve attribute semantics: folding a quantized
`LINEAR` must keep dequantization equivalent; folding `GELU` must use the
stored `approximate` mode; folding never folds across a dynamic shape.

---

## 7. Fusion opportunities

Fusion is an execution-plan optimization; the stored graph keeps canonical
ops unless the compiler emits a documented fused node in a future version.
In v2.0, runtime kernels MAY recognize the following patterns and execute
fused implementations as long as results satisfy section 8 and backward
(section 9) matches. Compiler passes SHOULD mark or keep the pattern intact
(do not insert materializing ops between fusable neighbors).

1. **Linear + bias + activation**:
   `LINEAR(x, W, b) -> {RELU|GELU|SILU}`. Fused kernel computes matmul,
   adds bias once per output feature, applies activation without writing the
   pre-activation. Legality: single consumer of the linear output (or the
   other consumers only read the same tensor; fusion still materializes if
   needed), matching dtype, no debug probe.
2. **Quantized linear**: `LINEAR(x, W_quant, b)` with per-channel/per-group
   metadata: fuse dequantization into the multiply-accumulate loop (scale
   applied after accumulation per output row for per-channel/per-row weights;
   per-group requires group-wise scale application). Quantized weight values
   and zero points come from the tensor descriptor.
3. **Linear without bias**: `LINEAR(x, W, has_bias=false)` folds to matmul
   with transpose; kernels may choose either path.
4. **Residual + norm**: `ADD(x, y) -> LAYERNORM|RMSNORM`. Fuse the add into
   the normalization statistics pass; legality requires the add result have a
   single consumer; the add must use identical shapes (no broadcasting).
5. **Attention block**: `MATMUL(q, k^T) -> scale -> mask/causal -> SOFTMAX
   -> MATMUL(..., v)`. When expressed with canonical ops, the runtime MAY
   recognize the pattern and use a fused attention kernel (A13); the
   `ATTENTION` op is already the fused canonical form when the graph author
   uses it. Fused attention must match reference for masking, GQA head
   mapping, scale, and accumulation order/tolerance.
6. **Softmax + cross entropy**: `CROSS_ENTROPY` already fuses log-softmax
   and NLL; do not split it into `SOFTMAX` + manual log. If the compiler sees
   `SOFTMAX` followed by `MUL` with a one-hot target and reduction, it MAY
   replace with `CROSS_ENTROPY` only if targets are integer `i32` and
   `ignore_index` semantics are preserved exactly; otherwise leave intact.
7. **Embedding + scale**: `EMBEDDING` followed by `MUL` by a scalar constant
   (e.g. `sqrt(dim)`) can fuse row gather + scale. Legality: scalar constant
   broadcast, same dtype, single consumer.
8. **Elementwise chains**: `ADD`/`MUL` sequences with broadcast-compatible
   shapes can fuse into one elementwise loop if no intermediate is exported
   or consumed elsewhere; evaluate in the exact expression order defined by
   the graph's topological order.
9. **Cast + quantize / dequantize + cast**: fuse casts into quantization
   conversion while preserving rounding modes; only if the intermediate is
   not exported.

Fusion MUST NOT: reorder reductions, change rounding, alter NaN/Inf
propagation, skip gradient-producing nodes in training graphs unless the
fused op has the same backward, or fuse across graph outputs that the user
observes unless the reference value is reproduced within tolerance.

---

## 8. Execution semantics and tolerance

- **Reference execution**: evaluate nodes in stored index order on dense
  `f32` working tensors; convert `f16` inputs to `f32`; dequantize quantized
  operands to `f32` before math; perform each op as defined; round `f16`
  outputs to binary16; accumulate in increasing index order. This is the
  semantic definition.
- **Determinism**: for `f32` graphs the runtime SHOULD produce bit-identical
  results across runs on the same binary and hardware. Across hardware,
  vectorized/FMA kernels may differ. Validation uses the following tolerance:
  - `f32` elementwise/reduction/matmul outputs: absolute error `<= 1e-5 *
    max(1, |ref|)` or relative `<= 1e-4`, whichever is larger, for typical
    hidden sizes up to 4096 (accumulation order differences).
  - `f16` outputs: matches the `f16` rounding of the reference or within one
    `f16` ULP.
  - exact ops (shape, cast within range, integer indices, argmax selection,
    quantization integer `q` with fixed scales/zero points, loss when using
    reference scale) MUST match exactly.
  - kernels that claim strict determinism mode must match the reference
    within `1e-6` relative; tests record both.
- **NaN/Inf**: IEEE 754 rules apply; exp/softmax/log must avoid spurious
  overflow/NaN via the stable formulations above. A NaN produced from finite
  inputs is a kernel bug except where the mathematical result is undefined
  (for example an all-`-inf` attention row, which validation should reject).
- **Zero-size**: runtime dimensions must be > 0. Empty batches/sequences are
  rejected at bind time.
- **Memory**: intermediates may be allocated from a scratch arena; values
  must remain bitwise identical to the reference regardless of buffer reuse.
  Peak memory planning is a runtime concern, not a format requirement.
- **Dynamic shapes**: bind input shapes before execution; unify dynamic dims
  across all inputs and ops; if two inputs share a symbolic dim (`0` in the
  stored graph is not named, but shape inference may constrain equality only
  through ops), runtime propagates dimensions through ops and errors on
  mismatch.

---

## 9. Backward semantics notes

Training (A15) builds backward graphs from the same op set. Unless an op is
marked non-differentiable, each op's backward definitions are:

| op | gradient summary |
|---|---|
| `INPUT` | leaf; gradient is received from consumers |
| `CONST` | no gradient (tensors are immutable; trainable tensors use a separate parameter binding in training graphs) |
| `OUTPUT` | seed gradient 1 for loss output |
| `MATMUL` | `dA = dY @ B^T`, `dB = A^T @ dY` (transpose flags respected) |
| `LINEAR` | `dx = dY @ W`; `dW = dY^T @ x`; `db = sum(dY)` over leading dims; quantized W has no gradient |
| `EMBEDDING` | scatter-add `dY` into table rows; padding rows zero; duplicate indices accumulate |
| `LAYERNORM` | standard formula in 4.6; gamma/beta gradients sum over batch/non-normalized dims |
| `RMSNORM` | formula in 4.7 |
| `RELU` | mask `x > 0` |
| `GELU` | analytic derivative, matching `approximate` mode |
| `SILU` | `sig * (1 + x*(1-sig))` |
| `SOFTMAX` | `y * (dY - sum(dY*y))` along axis |
| `ATTENTION` | backprop through Q/K/V projections (score, softmax, weighted sum), GQA accumulation, mask/causal application |
| `CROSS_ENTROPY` | `(softmax - onehot) * scale`; ignored rows zero; `targets` non-differentiable |
| `MSE` | `2*(pred-target)/N` scaled by reduction |
| `ADD` / `MUL` | section 4.12 with broadcast reduction |
| `RESHAPE` | reshape gradient to input shape |
| `TRANSPOSE` | inverse permutation |
| `CONCAT` | slice `dY` along axis |
| `CAST` | cast gradient to source dtype (float-to-float); undefined/zero for integer paths |
| `QUANTIZE` | straight-through estimator on `q` inside representable range; scales/zero-points stopped |
| `DEQUANTIZE` | `dq = dY * scale` (used only for training simulation) |

Gradient accumulation for a value with multiple consumers sums the incoming
gradients in consumer-node order. Losses may be summed when multiple losses
are used; the training pass defines loss scaling. Gradients are computed in
`f32` even if the forward graph used `f16` (weights/activations are promoted
for the backward pass), then cast back when updating `f16` parameters.
Quantized weights are inference artifacts; training produces float weights
and a post-training quantization step produces `i8`/`i4` tensors using the
`QUANTIZE` reference scheme or calibrated scales. Backward graphs are not
serialized in `.qbin` v2.0; the stored graph is forward-only.

---

## 10. Compiler and runtime boundaries

- A09/A10 build the graph using the compiler IR, run validation, constant
  folding, optional shape specialization, and serialization. The backend
  emits tensor descriptors and graph tables exactly per `qbin-v2.md`.
- A14 loads the graph, validates/recomputes shape metadata, binds inputs,
  and schedules nodes. It does not perform constant folding at runtime; it
  may fuse kernels as described in section 7.
- A11–A13 implement reference and optimized kernels for the op codes above.
- A15 consumes the forward graph plus training declarations to build
  backward passes and update trainable float tensors; it never mutates a
  loaded `.qbin` in place. It emits new tensors/graphs or checkpoints through
  the writer.
- Any op added in a future version uses a new code and, if required for
  correctness, a new section payload version or `REQUIRED` feature bit. In
  v2.0 any unknown op code in a loaded graph is a validation error.

