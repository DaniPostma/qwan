#pragma once

// Elementwise activation kernels with forward/backward and in-place variants.
// All functions operate on f32 TensorView / MutableTensorView (same shape).
// Outputs and gradients may alias inputs on an element-by-element basis.

#include "tensor_ops.hpp"

namespace qwan {
namespace ops {

// ReLU: y = max(x, 0); dx = grad_out * (x > 0).
Status relu_forward(TensorView x, MutableTensorView y);
Status relu_backward(TensorView x, TensorView grad_out, MutableTensorView grad_x);
Status relu_inplace(MutableTensorView x);

// Leaky ReLU: y = x >= 0 ? x : alpha * x.
Status leaky_relu_forward(TensorView x, MutableTensorView y, float alpha = 0.01f);
Status leaky_relu_backward(TensorView x, TensorView grad_out,
                           MutableTensorView grad_x, float alpha = 0.01f);
Status leaky_relu_inplace(MutableTensorView x, float alpha = 0.01f);

// Exact GELU: y = 0.5 * x * (1 + erf(x / sqrt(2))).
Status gelu_forward(TensorView x, MutableTensorView y);
Status gelu_backward(TensorView x, TensorView grad_out, MutableTensorView grad_x);
Status gelu_inplace(MutableTensorView x);

// Tanh-approximation GELU:
// y = 0.5 * x * (1 + tanh(sqrt(2/pi) * (x + 0.044715 * x^3))).
Status gelu_tanh_forward(TensorView x, MutableTensorView y);
Status gelu_tanh_backward(TensorView x, TensorView grad_out,
                          MutableTensorView grad_x);
Status gelu_tanh_inplace(MutableTensorView x);

// SiLU / Swish: y = x * sigmoid(x).
Status silu_forward(TensorView x, MutableTensorView y);
Status silu_backward(TensorView x, TensorView grad_out, MutableTensorView grad_x);
Status silu_inplace(MutableTensorView x);

// Logistic sigmoid.
Status sigmoid_forward(TensorView x, MutableTensorView y);
Status sigmoid_backward(TensorView x, TensorView grad_out, MutableTensorView grad_x);
Status sigmoid_inplace(MutableTensorView x);

// Hyperbolic tangent.
Status tanh_forward(TensorView x, MutableTensorView y);
Status tanh_backward(TensorView x, TensorView grad_out, MutableTensorView grad_x);
Status tanh_inplace(MutableTensorView x);

// Softplus with inverse temperature beta > 0:
// y = log(1 + exp(beta * x)) / beta, computed stably.
Status softplus_forward(TensorView x, MutableTensorView y, float beta = 1.0f);
Status softplus_backward(TensorView x, TensorView grad_out,
                         MutableTensorView grad_x, float beta = 1.0f);
Status softplus_inplace(MutableTensorView x, float beta = 1.0f);

// Scalar helpers shared with other ops.
float sigmoid_scalar(float x);
float gelu_scalar(float x);
float gelu_tanh_scalar(float x);
float silu_scalar(float x);
float softplus_scalar(float x, float beta = 1.0f);

}  // namespace ops
}  // namespace qwan
