// QWAN runtime quantization: quantize-aware matmul with fused dequantization.
//
// B is a quantized weight matrix [N, K] (transpose_b = true, the natural
// linear weight layout) or [K, N] (transpose_b = false). A and C are row-major
// f32 [M, K] and [M, N]. Dequantization, scale/zero-point application, bias
// addition and activation are fused into one pass over the packed weights.
//
// Two activation paths are provided:
//   * f32 activations: dequantize each weight value in-register and FMA.
//   * int8 activations (per-row symmetric scales): group-wise integer dot
//     products with int64 accumulation, then scale/zp correction in float.
// Sequential, interleaved and tiled packed weight layouts are all supported;
// the sequential transpose path is specialised per bit width.
#pragma once

#include "codec.hpp"

#include <cstdint>

namespace qwan {
namespace quant {

struct QuantMatMulOptions {
    bool transpose_b = true;
    int num_threads = 1;  // <= 0 uses hardware_concurrency, capped by tasks
    ActivationKind activation = ActivationKind::None;
};

// C[M,N] = activation(A[M,K] @ op(B) + bias[optional N]).
Status quant_matmul_f32(const float* a, int64_t m, int64_t k,
                        const QuantizedMatrixRef& b, int64_t n,
                        const float* bias, float* c,
                        const QuantMatMulOptions& opts = QuantMatMulOptions{});

// Convenience GEMV wrapper (m = 1).
Status quant_gemv_f32(const float* x, int64_t k, const QuantizedMatrixRef& weight,
                      int64_t out_dim, const float* bias, float* out,
                      ActivationKind activation = ActivationKind::None,
                      int num_threads = 1);

// Convenience linear wrapper: weight is [out_dim, in_dim] (transpose_b true).
Status quant_linear_f32(const float* x, int64_t rows, int64_t in_dim,
                        const QuantizedMatrixRef& weight, int64_t out_dim,
                        const float* bias, float* out,
                        ActivationKind activation = ActivationKind::None,
                        int num_threads = 1);

// int8 activation x quantized weight -> f32 output.
//   a: int8 [M, K] with per-row scales
//   B: quantized [N, K] if transpose_b else [K, N]
//   out: f32 [M, N] = activation(dot(a, B) + bias)
Status quant_matmul_int8_activation_f32(const QuantizedActivation& a,
                                        const QuantizedMatrixRef& b, int64_t n,
                                        const float* bias, float* out,
                                        const QuantMatMulOptions& opts =
                                            QuantMatMulOptions{});

// Convenience int8 linear wrapper for weight [out_dim, in_dim].
Status quant_linear_int8_activation_f32(const QuantizedActivation& a,
                                        const QuantizedMatrixRef& weight,
                                        int64_t out_dim, const float* bias,
                                        float* out,
                                        ActivationKind activation =
                                            ActivationKind::None,
                                        int num_threads = 1);

}  // namespace quant
}  // namespace qwan
