#pragma once

// Normalization kernels: LayerNorm, RMSNorm, and training-mode BatchNorm.
// Normalization happens along an arbitrary axis (default: last axis).
// Reductions are sequential in ascending axis/outer/inner order with double
// accumulators, giving deterministic results independent of threading.
// Optional gamma/beta are represented by a default-constructed TensorView
// (data == nullptr); mean_out/inv_std_out and gradient pointers are optional.

#include "tensor_ops.hpp"

namespace qwan {
namespace ops {

// LayerNorm over `axis`:
//   mean = E[x], var = E[(x-mean)^2], inv_std = 1/sqrt(var+eps)
//   y = (x-mean)*inv_std * gamma + beta
// gamma/beta, when present, have numel == x.shape[axis].
Status layernorm_forward(TensorView x, TensorView gamma, TensorView beta,
                         MutableTensorView y, int axis = -1,
                         float eps = 1e-5f);

// Backward computes grad_x and optionally accumulates grad_gamma/grad_beta.
// grad_gamma/grad_beta are zeroed before accumulation.
Status layernorm_backward(TensorView x, TensorView grad_out, TensorView gamma,
                          MutableTensorView grad_x,
                          MutableTensorView* grad_gamma = nullptr,
                          MutableTensorView* grad_beta = nullptr,
                          int axis = -1, float eps = 1e-5f);

// RMSNorm over `axis`:
//   rstd = 1/sqrt(E[x^2] + eps), y = x * rstd * gamma (+ beta)
Status rmsnorm_forward(TensorView x, TensorView gamma, TensorView beta,
                       MutableTensorView y, int axis = -1,
                       float eps = 1e-6f);

Status rmsnorm_backward(TensorView x, TensorView grad_out, TensorView gamma,
                        MutableTensorView grad_x,
                        MutableTensorView* grad_gamma = nullptr,
                        MutableTensorView* grad_beta = nullptr,
                        int axis = -1, float eps = 1e-6f);

// Training-mode BatchNorm using batch statistics along `axis` (default 1):
// stats are reduced over every dimension except `axis`. For a 2D [N, C]
// tensor this reduces over N per channel; for [N, C, ...] it reduces over N
// and the trailing spatial dims. gamma/beta/mean/inv_std have numel C.
Status batch_norm_forward(TensorView x, TensorView gamma, TensorView beta,
                          MutableTensorView y,
                          MutableTensorView mean_out = MutableTensorView(),
                          MutableTensorView inv_std_out = MutableTensorView(),
                          int axis = 1, float eps = 1e-5f);

Status batch_norm_backward(TensorView x, TensorView grad_out, TensorView gamma,
                           MutableTensorView grad_x,
                           MutableTensorView* grad_gamma = nullptr,
                           MutableTensorView* grad_beta = nullptr,
                           int axis = 1, float eps = 1e-5f);

}  // namespace ops
}  // namespace qwan
