// QWAN runtime dense kernels: affine linear layer + fused activation.
#pragma once

#include "matmul.hpp"
#include "types.hpp"

namespace qwan {
namespace dense {

enum class Activation : uint8_t {
    None = 0,
    ReLU,
    GELU,
    SiLU,
};

inline const char* activation_name(Activation act) {
    switch (act) {
        case Activation::None: return "none";
        case Activation::ReLU: return "relu";
        case Activation::GELU: return "gelu";
        case Activation::SiLU: return "silu";
    }
    return "unknown";
}

float activation_forward(float x, Activation act);
float activation_backward(float pre_activation, Activation act);

// Forward affine layer:
//   y = activation(x @ W^T + b)
//   x: [..., in_features] (rank >= 1)
//   weight: [out_features, in_features] f32, arbitrary strides
//   bias: optional [out_features] f32 (nullptr for no bias)
//   out: shape x.shape with last dimension replaced by out_features
// If pre_activation_out is non-null, the post-bias pre-activation tensor
// z = x @ W^T + b is also stored there (same shape as out) for backward use.
Status linear_forward(const ConstTensorView& x, const ConstTensorView& weight,
                      const float* bias, const TensorView& out,
                      Activation activation = Activation::None,
                      int num_threads = 1,
                      TensorView* pre_activation_out = nullptr);

// Backward for the affine layer.
//   grad_out: dL/dy, same shape as forward output
//   pre_activation: z saved from forward (required when activation != None;
//                   pass an empty view otherwise)
// Computes:
//   dZ = grad_out * activation'(pre_activation)
//   grad_x = dZ @ W                    (same shape as x)
//   grad_w = dZ^T @ x_flat            (shape [out_features, in_features])
//   grad_b = sum_rows(dZ)             (shape [out_features], if non-null)
Status linear_backward(const ConstTensorView& x, const ConstTensorView& weight,
                       const ConstTensorView& grad_out,
                       const ConstTensorView& pre_activation,
                       Activation activation, const TensorView& grad_x,
                       const TensorView& grad_w,
                       TensorView* grad_b = nullptr, int num_threads = 1);

// Convenience backward-data / backward-weight entry points.
Status linear_backward_data(const ConstTensorView& weight,
                            const ConstTensorView& grad_out,
                            const ConstTensorView& pre_activation,
                            Activation activation, const TensorView& grad_x,
                            int num_threads = 1);
Status linear_backward_weight(const ConstTensorView& x,
                              const ConstTensorView& grad_out,
                              const ConstTensorView& pre_activation,
                              Activation activation, const TensorView& grad_w,
                              TensorView* grad_b = nullptr,
                              int num_threads = 1);

}  // namespace dense
}  // namespace qwan
