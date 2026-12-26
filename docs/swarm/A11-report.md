# A11 — Runtime Dense Report

Owner: A11 (RUNTIME: MATMUL / DENSE)
Paths: `src/runtime/dense/`, `docs/swarm/A11-report.md`

Self-contained C++17 standard-library runtime dense kernels. No third-party
libraries, no BLAS, no OpenMP, no build or tooling assumptions beyond
`-std=c++17` and pthreads for `std::thread`. All public symbols live in
namespace `qwan::dense`.

## Files

| File | Purpose |
|------|---------|
| `types.hpp` | `Status`/`StatusCode`, `Shape`/`Strides` helpers, `DType`, `TensorView`/`ConstTensorView`, layout/copy/broadcast helpers |
| `matmul.hpp/.cpp` | f32 GEMM/GEMV/batched GEMM with tiling, transpose flags, alpha/beta, broadcasting, naive fallback, optional deterministic threads |
| `linear.hpp/.cpp` | Affine linear `x @ W^T + b`, fused activation (none/relu/gelu/silu), forward + backward (`dX`, `dW`, `dB`) |
| `embedding.hpp/.cpp` | Token-id lookup (i32/i64 ids), optional scale/padding skip, scatter-add backward, quantized int8/int4 table dequant lookup |
| `quant_dense.hpp/.cpp` | int8/int4 quantized matrices with per-tensor/per-row/per-column scales + zero points, dequant-on-the-fly tiled matmul, fused bias/activation, int8 activation path |
| `batching.hpp/.cpp` | Concat/split, variable-length sequence pad/pack/unpack, batch descriptor, padding and causal masks |

No source files outside these paths were modified.

## Layout conventions

- Tensors are non-owning views: `data` pointer, `DType`, `shape`, `strides`.
- `strides` are in **elements**, not bytes. Row-major contiguous strides are
  produced by `compute_strides(shape)`.
- Leading batch dimensions are allowed on GEMM and linear/embedding inputs;
  arbitrary non-negative strides are supported everywhere.
- Scalar-like shapes use rank 1 for GEMV vectors; GEMM requires rank >= 2.
- `DType::F32`, `I32`, `I64`, `I8`, `U8` are byte-addressable. `I4` is reserved
  for packed quantized descriptors (two signed two's-complement nibbles per
  byte, low nibble element 0); it is not used by generic `TensorView` copies.
- Integer ids for embedding are `I32` or `I64`; outputs are `F32`.

## matmul.hpp / matmul.cpp

Main API:

```cpp
struct GemmOptions {
    float alpha = 1.0f, beta = 0.0f;
    bool transpose_a = false, transpose_b = false;
    int num_threads = 1;       // <=0 => hardware_concurrency
    bool allow_fast_path = true;
};
Status gemm(const ConstTensorView& A, const ConstTensorView& B,
            const TensorView& C, const GemmOptions& opts = {});
Status matmul(A, B, C, alpha, beta, transA, transB, num_threads);
Status batched_gemm(A, B, C, opts);   // rank >= 3 check
Status gemv(A, x, y, alpha, beta, transpose_a, num_threads);
```

Semantics: `C = alpha * op(A) * op(B) + beta * C`, where logical `op(A)` is
`[..., M, K]`, `op(B)` is `[..., K, N]`, and `C` is `[..., M, N]`. If
`transpose_a` is set, stored A is `[..., K, M]`; if `transpose_b` is set,
stored B is `[..., N, K]` (the linear-weight convention). Leading batch
dimensions broadcast NumPy-style using stride expansion (`stride 0` for a
size-1 axis); C must have the exact broadcast shape. C must not alias A or B.

Algorithm notes:

- Tiled path: pack an A tile (`rows x BK`, alpha folded in) and a B tile
  (`BK x BN`) into cache-friendly contiguous scratch, then run an outer-product
  micro-loop. Block sizes: row tile 32, N tile 64, K tile 64.
- Small workloads (`M*N*K <= 16384`) and `allow_fast_path == false` use an
  explicit naive triple-loop fallback that still supports arbitrary strides,
  transpose flags, alpha/beta and batching.
- `beta == 0` writes zeros before accumulation (no read of C); `K == 0` or
  `alpha == 0` still applies the `beta * C` initialization.
- Parallelism splits disjoint `(batch, row-block)` tasks across `std::thread`;
  each output element has a fixed K accumulation order, so results are
  deterministic and thread-count independent. Default is sequential
  (`num_threads = 1`).
- `gemv` handles strided `A`, `x`, `y`, transpose-A, alpha/beta, and
  optionally parallelizes over output rows.

## linear.hpp / linear.cpp

```cpp
enum class Activation { None, ReLU, GELU, SiLU };
float activation_forward(float x, Activation act);
float activation_backward(float pre, Activation act);

Status linear_forward(x, weight, bias, out,
                      Activation act = None, int num_threads = 1,
                      TensorView* pre_activation_out = nullptr);
Status linear_backward(x, weight, grad_out, pre_activation, act,
                       grad_x, grad_w, TensorView* grad_b = nullptr,
                       int num_threads = 1);
Status linear_backward_data(weight, grad_out, pre_activation, act, grad_x, threads);
Status linear_backward_weight(x, grad_out, pre_activation, act, grad_w, grad_b, threads);
```

- Weight layout is `[out_features, in_features]`; forward computes
  `x @ W^T + b` using `gemm(..., transpose_b=true)`. Bias is optional
  (`nullptr`).
- `x` may be rank 1 or higher. Non-contiguous rank > 2 inputs/outputs are
  flattened through a temporary internally; contiguous and rank <= 2 views are
  used directly with arbitrary strides.
- Fused activation is applied as a separate epilogue pass over the strided
  output (bias -> optional saved pre-activation copy -> activation). If
  training needs the pre-activation for GELU/SiLU backward, pass a non-null
  `pre_activation_out`; otherwise pass an empty view to backward when
  `activation == None`.
- Backward:
  - Builds `dZ = grad_out * act'(pre_activation)` (contiguous `[M, N]`).
  - `grad_x = dZ @ W` via GEMM, scattered into the caller's strided `grad_x`.
  - `grad_w = dZ^T @ x_flat` via GEMM with `transpose_a=true`; writes directly
    into arbitrary-strided `grad_w`.
  - `grad_b = sum_rows(dZ)` when `grad_b != nullptr` (overwrites, deterministic).
- GELU is the exact `erf` formulation; SiLU uses numerically stable sigmoid.

## embedding.hpp / embedding.cpp

```cpp
Status embedding_forward(ids, table, out, float scale = 1.0f,
                         int64_t padding_id = -1, bool skip_padding = false);
Status embedding_backward(ids, grad_out, grad_table, float scale = 1.0f,
                          int64_t padding_id = -1, bool skip_padding = false);
Status embedding_forward_quantized(ids, QuantEmbeddingTable, out,
                                   float scale = 1.0f, padding_id, skip_padding);
```

- `table` is f32 `[vocab, dim]`; `out` has shape `ids.shape + [dim]`; ids may
  have any rank >= 1 and either `I32` or `I64`.
- Bounds are checked against `[0, vocab)`; out-of-range ids return
  `StatusCode::OutOfBounds`. If `skip_padding` and `id == padding_id`, forward
  writes zeros and backward skips the token (padding id is checked before
  bounds, so it may be outside the table range).
- Forward multiplies by optional `scale`; backward accumulates
  `scale * grad_out` into `grad_table` with scatter-add semantics (does not
  zero `grad_table`). Duplicate ids accumulate.
- Quantized embedding descriptor: `QuantEmbeddingTable { data, vocab, dim,
  int4, scales, zero_points, row_stride_bytes }`. Int8 is signed bytes; int4
  is signed packed nibbles (low nibble element 0), each row byte-aligned.
  Dequant is `(q - zero_point[row]) * scale[row]`; null scales/zero_points mean
  1/0. `quant_embedding_lookup` decodes a single element; the forward path
  dequantizes rows on the fly into `out`.

## quant_dense.hpp / quant_dense.cpp

```cpp
struct QuantMatrix {
    const void* data; QuantFormat format; QuantGranularity granularity;
    int64_t rows, cols; const float* scales; const float* zero_points;
};
struct QuantMatMulOptions { bool transpose_b = true; int num_threads = 1;
                            Activation activation = Activation::None; };

Status validate_quant_matrix(const QuantMatrix&, std::string* err = nullptr);
int32_t quant_raw_value(const QuantMatrix&, int64_t r, int64_t c);
float quant_matrix_value(const QuantMatrix&, int64_t r, int64_t c);
Status dequantize_matrix(const QuantMatrix&, const TensorView& out, int threads = 1);

Status quant_matmul_f32(A_f32, B_quant, bias, C_f32, opts);
Status quant_linear_forward(x_f32, weight_quant, bias, out, act, threads);

Status quantize_activation_int8(x_f32, q_out_i8, scales_out_f32);
Status validate_quantized_activation(const QuantizedActivation&, std::string* err = nullptr);
Status quant_matmul_int8_f32(QuantizedActivation, B_quant, bias, out_f32, opts);
```

Conventions:

- `QuantMatrix` is row-major contiguous `[rows, cols]`; int8 is one signed
  byte, int4 is two signed nibbles per byte (low nibble first, row-aligned).
- Granularity: `PerTensor` = 1 scale, `PerRow` = `rows` scales,
  `PerColumn` = `cols` scales. `zero_points` may be null (treated as 0).
  Dequantized value is `(q - zero_point) * scale`.
- `quant_matmul_f32`: f32 A `[..., M, K]` (arbitrary strides), quantized B
  stored `[N, K]` when `transpose_b=true` (linear weights / per-row channel
  scales) or `[K, N]` when false; C f32 `[..., M, N]`, exact leading shape
  match. Bias optional `[N]`. Fused bias and activation are applied in the
  epilogue.
- Main f32 path uses dequant-on-the-fly tiling: row tiles 32, N tiles 64,
  K tiles 64; each tile decodes the quantized B elements into scratch f32,
  accumulates in f32, and applies bias/activation once per output element.
  Threads split disjoint row tiles; deterministic. `K == 0` yields bias/act.
- `quant_linear_forward`: convenience wrapper for `x @ W^T + b` with
  `weight.rows = out_features`, `weight.cols = in_features`; supports rank 1+.
- `quantize_activation_int8`: symmetric per-row int8 quantization (`scale =
  max(abs(row))/127`, `q` clamped to `[-127, 127]`, q_out contiguous i8 with
  x shape, scales f32 `[rows]`).
- `quant_matmul_int8_f32`: saturating free exact integer dot products (int64
  accumulator) when the weight scale/zero point is constant along K
  (PerTensor, or PerRow with `transpose_b`, or PerColumn without
  `transpose_b`). Computes `sx * sw * (sum(xq*qw) - zw * sum(xq))`, then adds
  bias and activation. For granularities varying along K (PerColumn with
  transpose_b or PerRow without), falls back to an f32 dequant-on-the-fly
  accumulation path. Output is rank-2 f32 `[M, N]` with arbitrary strides.

## batching.hpp / batching.cpp

```cpp
struct BatchDescriptor {
    int64_t batch_size, max_length, total_tokens, width;
    std::vector<int64_t> lengths;  // size batch_size
    std::vector<int64_t> offsets;  // prefix sums, size batch_size + 1
};
Status make_batch_descriptor(lengths, width, out);
Status concat_batches(parts, axis, out);
Status split_batch(input, axis, sizes, outs);
Status pad_sequences_f32(sequences, padded_out, pad_value = 0, desc = nullptr);
Status pad_sequences_ids(sequences, padded_out, pad_id = 0, desc = nullptr);
Status pack_sequences(sequences, packed_out, desc = nullptr);
Status unpack_sequences(packed, lengths, outs);
Status build_padding_mask(lengths, max_length, mask_out);
Status build_causal_mask(length, mask_out);
Status build_causal_additive_mask(length, mask_out, neg_inf = -1e30f);
```

- Generic `copy_region` supports arbitrary strides and mixed layouts by
  element-size copy; concat/split/pack/unpack are dtype-agnostic over
  F32/I32/I64/I8/U8.
- Sequences: `[L_i, trailing...]`; padding produces `[B, max_L, trailing...]`
  filled with pad value and copies each sequence into `[b, 0:L_i, ...]`.
  `pack_sequences` produces `[sum L_i, trailing...]` along axis 0 and fills
  descriptor offsets. `unpack_sequences` uses the same layout.
- `BatchDescriptor::width` is the trailing element count per token (1 for
  plain id streams). For padded sequences `max_length` is set to the padded
  capacity (`padded_out.shape[1]`); for packed/unpadded descriptors it is the
  actual longest sequence. `offsets` is always the packed prefix sum.
- Masks are written into preallocated strided views; multiplicative masks
  accept F32/I32/I8/U8 with 1 valid / 0 masked. Causal mask is 1 where
  `col <= row`. Additive causal mask is f32 with `0` allowed and `neg_inf`
  masked (for softmax logits).

## Integration notes

### A13 (Runtime Attention)

- Use `gemm` for Q/K/V projections, attention score GEMMs (`Q @ K^T` with
  `transpose_b=true`), and output projection; leading batch dims broadcast
  naturally, transpose flags avoid copying K.
- `gemv` is available for single-token decoding steps.
- Masks: `build_padding_mask` yields multiplicative `[B, T]` masks;
  `build_causal_mask` yields `[T, T]` multiplicative masks; use
  `build_causal_additive_mask` if attention logits are masked additively
  before softmax. `pad_sequences_f32` / `pad_sequences_ids` build padded
  `[B, T, ...]` batches and descriptors for ragged inputs.
- Attention softmax and scaling remain A12/A13 responsibilities; this module
  only supplies dense GEMM and batching/mask helpers.

### A14 (Runtime Loader / Scheduler)

- Loader can wrap loaded tensor bank buffers directly as `ConstTensorView` /
  `TensorView` with `make_view(ptr, dtype, shape, strides)`; no copies are
  required when buffers are row-major contiguous.
- Linear weights from qbin should be viewed `[out_features, in_features]` for
  `linear_forward` and `quant_linear_forward`; transposed storage can instead
  be passed to `gemm` with `transpose_b` set appropriately.
- Quantized tensors can be materialized for inspection via
  `dequantize_matrix`, or consumed directly by `quant_linear_forward` /
  `quant_matmul_f32`. Quantized embedding tables use
  `embedding_forward_quantized`.
- Thread count is caller-controlled (`num_threads = 1` default, `<= 0` auto).
  Scheduler can pin to 1 for deterministic single-thread execution or pass a
  bounded thread budget per op.
- All ops return `Status`; callers should propagate `code` and `message`.

### A15 (Training)

- `linear_forward(..., pre_activation_out)` saves pre-activation z for GELU and
  SiLU backward; pass it to `linear_backward(..., pre_activation, ...)`.
  `grad_b` is optional; `grad_x`, `grad_w`, `grad_b` are overwritten.
- For weight-tied embeddings, `embedding_backward(ids, grad_out, grad_table)`
  accumulates into an existing (possibly shared) gradient table; zero the
  table before accumulating across microbatches if required.
- Variable-length training batches: use `pack_sequences` for packed token
  streams and `unpack_sequences` / `pad_sequences_*` for padded layouts;
  padding token gradients are skipped via `embedding_backward(...,
  skip_padding=true, padding_id=...)`.
- `linear_backward_data` and `linear_backward_weight` are provided for
  split backward passes or gradient checkpointing.
- `quant_matmul_f32` with `QuantMatrix` supports evaluation of quantized
  weights; `quantize_activation_int8` + `quant_matmul_int8_f32` provide an
  optional int8 activation path. Backward for quantized layers is not provided
  as a fused kernel; training can use the f32 linear backward or dequantize
  weights via `dequantize_matrix` and use `linear_backward`.
- Bias gradient `grad_b` is summed in input order deterministically.
