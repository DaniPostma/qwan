#pragma once

// Softmax / log-softmax with max subtraction, temperature scaling, arbitrary
// axis, additive mask support (use -INFINITY for masked positions), and
// stable all-masked handling (softmax -> 0, log-softmax -> -inf).
// Mask broadcasting: scalar, full same-shape mask, NumPy-style right-aligned
// broadcast, or a 1D mask of length x.shape[axis] applied along `axis`.

#include "tensor_ops.hpp"

namespace qwan {
namespace ops {

Status softmax_forward(TensorView x, MutableTensorView y,
                       int axis = -1, float temperature = 1.0f);

Status log_softmax_forward(TensorView x, MutableTensorView y,
                           int axis = -1, float temperature = 1.0f);

// Additive mask variants: z = x / temperature + mask.
Status softmax_masked_forward(TensorView x, TensorView additive_mask,
                              MutableTensorView y,
                              int axis = -1, float temperature = 1.0f);

Status log_softmax_masked_forward(TensorView x, TensorView additive_mask,
                                  MutableTensorView y,
                                  int axis = -1, float temperature = 1.0f);

// Jacobian-vector product: dx = y * (grad_out - sum_j grad_out_j * y_j).
Status softmax_backward(TensorView y, TensorView grad_out,
                        MutableTensorView grad_x, int axis = -1);

// log_softmax backward: dx = grad_out - softmax(x) * sum(grad_out), where `y`
// is the forward log_softmax output (softmax is recovered as exp(y)).
Status log_softmax_backward(TensorView y, TensorView grad_out,
                            MutableTensorView grad_x, int axis = -1);

}  // namespace ops
}  // namespace qwan
