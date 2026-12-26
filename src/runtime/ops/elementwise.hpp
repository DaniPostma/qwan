#pragma once

// Elementwise kernels with NumPy-style broadcasting for binary forward ops,
// gradient reduction for broadcast binary backward ops, scalar helpers,
// bias add, clamp, in-place variants, and f32/f16/i32 cast helpers.

#include "tensor_ops.hpp"

namespace qwan {
namespace ops {

// Binary forward ops (broadcast a.shape with b.shape -> y.shape).
Status add_forward(TensorView a, TensorView b, MutableTensorView y);
Status sub_forward(TensorView a, TensorView b, MutableTensorView y);
Status mul_forward(TensorView a, TensorView b, MutableTensorView y);
Status div_forward(TensorView a, TensorView b, MutableTensorView y);

// Binary backward ops. grad_a must have a.shape, grad_b must have b.shape;
// broadcast axes are reduced by summation in ascending output-flat order.
// add/sub infer input shapes from grad_a/grad_b; mul/div require original a/b
// values. grad outputs must not alias grad_out or (for broadcast cases) each
// other; same-shape outputs may alias grad_out element-wise.
Status add_backward(TensorView grad_out, MutableTensorView grad_a,
                    MutableTensorView grad_b);
Status sub_backward(TensorView grad_out, MutableTensorView grad_a,
                    MutableTensorView grad_b);
Status mul_backward(TensorView a, TensorView b, TensorView grad_out,
                    MutableTensorView grad_a, MutableTensorView grad_b);
Status div_backward(TensorView a, TensorView b, TensorView grad_out,
                    MutableTensorView grad_a, MutableTensorView grad_b);

// In-place binary ops: result shape must equal a.shape; b must broadcast to it.
Status add_inplace(MutableTensorView a, TensorView b);
Status sub_inplace(MutableTensorView a, TensorView b);
Status mul_inplace(MutableTensorView a, TensorView b);
Status div_inplace(MutableTensorView a, TensorView b);

// Unary helpers.
Status neg_forward(TensorView x, MutableTensorView y);
Status neg_backward(TensorView grad_out, MutableTensorView grad_x);
Status neg_inplace(MutableTensorView x);

Status scale_forward(TensorView x, MutableTensorView y, float alpha = 1.0f);
Status scale_backward(TensorView grad_out, MutableTensorView grad_x,
                      float alpha = 1.0f);
Status scale_inplace(MutableTensorView x, float alpha = 1.0f);

// add_bias: y = x + bias broadcast along the last dimension.
// bias.numel() must equal x.shape[rank-1].
Status add_bias_forward(TensorView x, TensorView bias, MutableTensorView y);
Status add_bias_backward(TensorView grad_out, MutableTensorView grad_x,
                         MutableTensorView grad_bias);
Status add_bias_inplace(MutableTensorView x, TensorView bias);

// Clamp: y = min(max(x, min_val), max_val); boundary subgradient is 1
// (inclusive interval [min_val, max_val]).
Status clamp_forward(TensorView x, MutableTensorView y,
                     float min_val, float max_val);
Status clamp_backward(TensorView x, TensorView grad_out,
                      MutableTensorView grad_x,
                      float min_val, float max_val);
Status clamp_inplace(MutableTensorView x, float min_val, float max_val);

// Scalar cast helpers (round-to-nearest-even f16, saturating trunc f32->i32).
uint32_t float_to_bits(float x);
float bits_to_float(uint32_t bits);
uint16_t float_to_fp16(float x);
float fp16_to_float(uint16_t h);
int32_t float_to_int32(float x);

// Tensor cast helpers. `out`/`in` arrays are raw buffers sized to x.numel().
Status cast_f32_to_f16(TensorView x, uint16_t* out);
Status cast_f16_to_f32(const uint16_t* in, MutableTensorView y);
Status cast_f32_to_i32(TensorView x, int32_t* out);
Status cast_i32_to_f32(const int32_t* in, MutableTensorView y);

}  // namespace ops
}  // namespace qwan
