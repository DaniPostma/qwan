#pragma once

// Loss kernels with reduction mean/sum/none and numerical stability.
// Reduction::Mean and Reduction::Sum write a single scalar to loss_out
// (loss_out.numel() must be 1). Reduction::None writes one value per element
// (MSE/L1) or per sample/row (cross entropy). All functions return Status.

#include "tensor_ops.hpp"

namespace qwan {
namespace ops {

enum class Reduction : int {
    Mean = 0,
    Sum = 1,
    None = 2,
};

// Cross entropy over the last axis (classes C), supporting arbitrary leading
// batch dimensions. `targets` are soft targets / probabilities with the same
// shape as `logits`. label_smoothing in [0, 1]:
//   q = (1 - eps) * targets + eps / C
//   loss = -sum_i q_i * log_softmax(logits)_i
// gradient wrt logits = qsum * softmax(logits) - q, scaled by reduction.
Status cross_entropy_forward(TensorView logits, TensorView targets,
                             MutableTensorView loss_out,
                             Reduction reduction = Reduction::Mean,
                             float label_smoothing = 0.0f);

Status cross_entropy_backward(TensorView logits, TensorView targets,
                              MutableTensorView grad_logits,
                              Reduction reduction = Reduction::Mean,
                              float label_smoothing = 0.0f);

// Class-index cross entropy. `targets` holds integer class labels stored as
// f32 and has shape equal to logits without the trailing class dimension
// (scalar for a 1D logits row). Samples whose label equals ignore_index (or
// equals ignore_index as float) are ignored in loss and gradient and excluded
// from the Mean denominator. Non-integral labels or labels outside [0, C) that
// are not ignore_index return InvalidArgument.
Status cross_entropy_indices_forward(TensorView logits, TensorView targets,
                                     MutableTensorView loss_out,
                                     Reduction reduction = Reduction::Mean,
                                     float label_smoothing = 0.0f,
                                     int ignore_index = -100);

Status cross_entropy_indices_backward(TensorView logits, TensorView targets,
                                      MutableTensorView grad_logits,
                                      Reduction reduction = Reduction::Mean,
                                      float label_smoothing = 0.0f,
                                      int ignore_index = -100);

// Mean squared error: (x - target)^2.
Status mse_forward(TensorView x, TensorView target, MutableTensorView loss_out,
                   Reduction reduction = Reduction::Mean);
Status mse_backward(TensorView x, TensorView target, MutableTensorView grad_x,
                    Reduction reduction = Reduction::Mean);

// Mean absolute error: |x - target|.
Status l1_forward(TensorView x, TensorView target, MutableTensorView loss_out,
                  Reduction reduction = Reduction::Mean);
Status l1_backward(TensorView x, TensorView target, MutableTensorView grad_x,
                   Reduction reduction = Reduction::Mean);

}  // namespace ops
}  // namespace qwan
