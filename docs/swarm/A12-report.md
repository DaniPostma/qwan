# A12 Report — Runtime Ops (Activation / Norm / Loss)

Owner: A12. Path: `src/runtime/ops/` (plus this report).
Constraint compliance: C++17 standard library only; no third-party or external
runtime dependencies; no build/run/test/lint commands executed (swarm R1–R3).
`docs/spec/neural-ir.md` was not present at implementation time, so all
headers are self-contained around `TensorView` / `MutableTensorView` f32
views. No TODO stubs.

## Files

- `tensor_ops.hpp` — `Status`, `Shape` (rank <= 8, scalar = rank 0 numel 1),
  `TensorView`, `MutableTensorView`, validation helpers, axis normalization,
  NumPy-style broadcast shape/strides/offset helpers.
- `activations.hpp/.cpp`
- `norm.hpp/.cpp`
- `softmax.hpp/.cpp`
- `loss.hpp/.cpp`
- `elementwise.hpp/.cpp`

Namespace: `qwan::ops`. All headers include each other relatively from the
same directory (`#include "tensor_ops.hpp"`).

## API Summary

### Tensor views (`tensor_ops.hpp`)
- `enum class Status { Ok, InvalidArgument, ShapeMismatch, SizeMismatch, OutOfRange, Overflow, Unsupported }`
  with `status_message(Status)`.
- `Shape(initializer_list)`, `Shape(n)`, `Shape::scalar()`, `numel()`, `rank`.
- `TensorView{const float* data; Shape shape}`, `MutableTensorView{float* data; Shape shape}`;
  constructors from pointer + `Shape`, `size_t` (1D), or initializer list.
  `MutableTensorView::view()` converts to read-only.
- Optional operands/params use a default-constructed view (`data == nullptr`).
- Overloads validate shape rank and non-null data for non-empty views.

### Activations (`activations.hpp`)
Forward/backward/in-place for: `relu`, `leaky_relu(alpha=0.01)`,
`gelu` (exact erf), `gelu_tanh` (tanh approximation), `silu`/swish, `sigmoid`,
`tanh`, `softplus(beta=1)`. Naming: `<op>_forward(x, y)`,
`<op>_backward(x, grad_out, grad_x, ...)`, `<op>_inplace(x, ...)`.
Scalar helpers: `sigmoid_scalar`, `gelu_scalar`, `gelu_tanh_scalar`,
`silu_scalar`, `softplus_scalar`.

### Normalization (`norm.hpp`)
`layernorm_forward/backward`, `rmsnorm_forward/backward`,
`batch_norm_forward/backward` (training mode, batch statistics).
- Axis defaults: LayerNorm/RMSNorm `-1` (last), BatchNorm `1` (channel).
- `gamma`/`beta` optional (default view = no scale/offset); when present numel
  must equal `x.shape[axis]`.
- Backward takes `MutableTensorView* grad_gamma = nullptr`,
  `grad_beta = nullptr`; when supplied they are zeroed then accumulated over
  all outer/inner slices.
- LayerNorm/RMSNorm backward recomputes mean/var/rstd from `x` (no saved stats
  required), so forward/backward need only the original input.
- BatchNorm forward optionally writes per-channel `mean_out`, `inv_std_out`.
- LayerNorm and RMSNorm support arbitrary axis, covering 1D, 2D and batched
  shapes via `outer = prod(dims before axis)`, `inner = prod(dims after axis)`.

### Softmax (`softmax.hpp`)
`softmax_forward`, `log_softmax_forward`, `softmax_backward`,
`log_softmax_backward`, plus additive-mask variants
`softmax_masked_forward`, `log_softmax_masked_forward`.
- Params: `axis = -1`, `temperature = 1.0f` (must be finite and > 0).
- Mask is additive (`z = x/temperature + mask`); use `-INFINITY` to mask.
  Supported mask shapes: scalar, same shape, right-aligned broadcastable, or
  1D length `x.shape[axis]` applied along the chosen axis.
- `softmax_backward` is the Jacobian-vector product
  `dx = y * (grad_out - sum_j grad_out_j * y_j)` given forward probabilities.

### Loss (`loss.hpp`)
`enum class Reduction { Mean, Sum, None }`.
- Soft-target cross entropy:
  `cross_entropy_forward/backward(logits, targets, ...)` over last dim C with
  arbitrary leading batch dims, `label_smoothing` in `[0,1]`.
- Class-index cross entropy:
  `cross_entropy_indices_forward/backward(logits, targets, ..., ignore_index=-100)`;
  targets are integral labels stored as f32, shape = logits minus last dim.
- `mse_forward/backward`, `l1_forward/backward` with same reduction modes.
- Output contract: forward takes `MutableTensorView loss_out`; for Mean/Sum its
  numel must be 1 and a scalar is written; for None its numel must equal the
  per-element/per-row count (N for MSE/L1, batch rows for cross entropy).

### Elementwise (`elementwise.hpp`)
- Broadcast binary forward: `add_forward`, `sub_forward`, `mul_forward`,
  `div_forward`.
- Broadcast-aware backward (`add_backward`, `sub_backward`, `mul_backward`,
  `div_backward`); `add`/`sub` infer input shapes from `grad_a`/`grad_b`;
  `mul`/`div` take original `a`, `b`. Broadcast axes are summed.
- In-place binary: `add_inplace`, `sub_inplace`, `mul_inplace`, `div_inplace`
  (result shape must equal `a.shape`; `b` broadcasts to it).
- `neg_forward/backward/inplace`, `scale_forward/backward/inplace(alpha)`,
  `add_bias_forward/backward/inplace` (bias along last dim),
  `clamp_forward/backward/inplace(min, max)`.
- Cast helpers: `float_to_fp16`, `fp16_to_float`, `float_to_bits`,
  `bits_to_float`, `float_to_int32`; tensor casts `cast_f32_to_f16`,
  `cast_f16_to_f32`, `cast_f32_to_i32`, `cast_i32_to_f32`.

## Math / Numerical Stability Notes

- Activations:
  - GELU exact uses `0.5*x*(1+erf(x/sqrt(2)))` and derivative
    `0.5*(1+erf(x/sqrt(2))) + x/sqrt(2*pi)*exp(-x^2/2)`.
  - GELU tanh uses `0.5*x*(1+tanh(sqrt(2/pi)*(x+0.044715*x^3)))`; the
    polynomial argument is evaluated with `x` clamped to `[-10, 10]` to avoid
    `x^3` overflow while tanh is already saturated in f32. Derivative uses
    `sech^2 = 1 - tanh^2` clamped non-negative.
  - Sigmoid uses the sign-split stable form (`exp(-x)` for `x>=0`, `exp(x)`
    for `x<0`); SiLU and softplus derivatives reuse it.
  - Softplus uses `max(x,0) + log1p(exp(-|beta*x|))/beta`.
- Norm:
  - Two-pass mean then variance (`sum((x-mean)^2)/N`, clamped >= 0) rather than
    `E[x^2]-E[x]^2`; `inv_std/rstd = 1/sqrt(var+eps)`.
  - Reductions are sequential in ascending `(outer, inner, axis)` order using
    double accumulators; no threading, no reassociation, so deterministic.
  - LayerNorm backward:
    `dx = inv_std/M * (M*dxhat - sum(dxhat) - xhat*sum(dxhat*xhat))`,
    `dxhat = grad_out*gamma`; `dgamma += grad_out*xhat`, `dbeta += grad_out`.
  - RMSNorm backward:
    `dx = rstd*(grad_out*gamma - xhat*mean(grad_out*gamma*xhat))`;
    `dgamma += grad_out*xhat`.
  - BatchNorm backward uses the standard batch-statistics formula per channel
    with `count = outer*inner`; ignored (`eps`) floor avoids zero division.
- Softmax:
  - Max subtraction in scaled logit space; exp/sum in double, output cast f32.
  - All `-inf` slice: softmax writes 0, log-softmax writes `-inf` (no NaN).
  - `+inf` entries are handled by distributing mass uniformly over the `+inf`
    entries; log-softmax writes `-log(count)` for those and `-inf` for others.
  - Masked entries with `-inf` get probability 0 and log-prob `-inf`.
  - `log_softmax_backward` recovers probabilities as `exp(y)` (`exp(-inf)=0`).
- Loss:
  - Cross entropy uses per-row max-subtracted log-sum-exp in double.
    `log_softmax_i = (z_i - max) - log(sum exp(z - max))`.
  - Label smoothing: `q = (1-eps)*target + eps/C` (soft targets) or
    `q = (1-eps)*onehot(label) + eps/C` (indices).
    Backward: `softmax * sum(q) - q`; indices `sum(q)=1`, mean divides by
    non-ignored valid sample count; all-ignored gives zero loss/gradient.
  - A row with non-finite max (all `-inf`/NaN) returns `InvalidArgument` rather
    than producing NaN; non-finite/invalid index labels also error.
  - MSE/L1 accumulate in double; MSE grad `2*(x-target)/N` for mean, 2 for
    sum/none; L1 grad `sign(x-target)` with sign(0)=0.
- Elementwise:
  - Broadcast indices computed from right-aligned strides; binary backward
    reductions accumulate in double when an input was broadcast, then cast.
  - Division follows IEEE f32 semantics (division by zero yields inf/NaN);
    no implicit epsilon is inserted.
  - Clamp derivative is 1 on the inclusive `[min,max]` interval, 0 outside;
    NaN bounds or `min > max` return `InvalidArgument`.
  - FP16 conversion implements round-to-nearest-even, subnormals, Inf/NaN
    payload preservation; f32->i32 truncates toward zero with NaN->0 and
    saturation to int32 bounds.

## Aliasing / In-Place Contract

- Unary/binary same-shape forward and activation backward kernels read source
  elements before writing the same index, so output/grad may alias input at
  matching indices.
- In-place variants (`*_inplace`) mutate the first argument only.
- Binary broadcast backward outputs must not alias `grad_out` or each other in
  broadcast cases; same-shape outputs may alias `grad_out` element-wise.
- Elementwise broadcast in-place assumes `b` does not overlap `a` unless it is
  an identical same-shape view.

## Integration Notes

- **Build:** `.cpp` files in `src/runtime/ops/` are picked up by existing CMake
  and Makefile globs. Headers are local to `src/runtime/ops/`; include with a
  path relative to that directory or add `src/runtime/ops` to include dirs.
  Public `include/qbin/` headers were not touched (owned by A02).
- **A13 (attention):** use `softmax_masked_forward` with additive mask
  (`0`/`-inf`) and `temperature = 1/sqrt(d_k)` scaled into logits or passed as
  temperature; 4D `[B,H,T,T]` masks broadcast via right-aligned strides.
  `softmax_backward` consumes forward probabilities (`y`) and `grad_out`.
- **A14 (loader/executor):** check every `Status` (`status_message` for
  diagnostics). IR op attributes map directly to `axis`, `eps`, `alpha`,
  `beta`, `temperature`, `label_smoothing`, `ignore_index`, `reduction`.
  Optional gamma/beta/mask/params are default-constructed views (`data ==
  nullptr`); scalar constants can be wrapped as rank-0 views. All kernels are
  single-threaded deterministic; no hidden allocations except per-row
  softmax/CE scratch and BatchNorm channel stats.
- **A15 (training):** LayerNorm/RMSNorm backward only needs `x`, `grad_out`,
  optional `gamma`, and optional `dgamma`/`dbeta` buffers (zeroed internally);
  accumulate optimizer gradients after each call. Cross-entropy backward
  recomputes log-softmax from logits (no saved output needed). Use
  `Reduction::Mean` for normalized mini-batch losses or `Sum` with an external
  scale. `log_softmax_backward` is available if training applies log-softmax
  outside the fused CE loss.
- No cross-agent files or coordination ledger were edited. Per swarm rules no
  compilation or tests were run; static inspection only.
