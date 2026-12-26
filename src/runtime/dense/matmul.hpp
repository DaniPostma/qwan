// QWAN runtime dense kernels: f32 GEMM / GEMV.
#pragma once

#include "types.hpp"

namespace qwan {
namespace dense {

// General matrix multiply:
//   C = alpha * op(A) * op(B) + beta * C
//
// op(A) is [..., M, K], op(B) is [..., K, N], C is [..., M, N].
// If transpose_a is false, A is stored with shape [..., M, K]; if true it is
// stored as [..., K, M]. Likewise for transpose_b / B.
// Leading batch dimensions are broadcast following NumPy rules. Arbitrary
// non-negative strides are supported on all operands. C must have exactly the
// broadcast result shape. C must not alias A or B.
//
// num_threads <= 0 selects the hardware concurrency (clamped to a small
// deterministic cap); 1 runs sequentially. Parallelism splits disjoint
// (batch, row-block) tasks, so each output element has a fixed accumulation
// order and results are bitwise deterministic across thread counts.
struct GemmOptions {
    float alpha = 1.0f;
    float beta = 0.0f;
    bool transpose_a = false;
    bool transpose_b = false;
    int num_threads = 1;
    bool allow_fast_path = true;
};

Status gemm(const ConstTensorView& a, const ConstTensorView& b,
            const TensorView& c, const GemmOptions& opts = GemmOptions{});

inline Status matmul(const ConstTensorView& a, const ConstTensorView& b,
                     const TensorView& c, float alpha = 1.0f, float beta = 0.0f,
                     bool transpose_a = false, bool transpose_b = false,
                     int num_threads = 1) {
    GemmOptions opts;
    opts.alpha = alpha;
    opts.beta = beta;
    opts.transpose_a = transpose_a;
    opts.transpose_b = transpose_b;
    opts.num_threads = num_threads;
    return gemm(a, b, c, opts);
}

// Batched GEMM convenience wrapper (same semantics as gemm with batch dims).
Status batched_gemm(const ConstTensorView& a, const ConstTensorView& b,
                    const TensorView& c, const GemmOptions& opts = GemmOptions{});

// Matrix-vector product:
//   y = alpha * op(A) * x + beta * y
// A is [M, K] (or [K, M] when transpose_a is true); x is [K]; y is [M].
Status gemv(const ConstTensorView& a, const ConstTensorView& x,
            const TensorView& y, float alpha = 1.0f, float beta = 0.0f,
            bool transpose_a = false, int num_threads = 1);

}  // namespace dense
}  // namespace qwan
