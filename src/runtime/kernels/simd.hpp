// Portable SIMD abstraction for QWAN runtime kernels.
//
// Compile-time paths:
//   - AVX2 + FMA on x86/x86_64 (intrinsics compiled with a target attribute so
//     the translation unit does not need -mavx2; disabled by QWAN_NO_AVX2).
//   - NEON on ARM/AArch64 (disabled by QWAN_NO_NEON).
//   - Portable scalar fallback always available.
//
// Runtime dispatch picks the best usable path once per process and can be
// overridden for testing/diagnostics with force_simd_level(). Function results
// are deterministic for a fixed dispatch level; accumulation order differs
// between SIMD widths, as noted per function.
#pragma once

#include <cstddef>
#include <cstdint>

#include "common.hpp"

namespace qwan {
namespace kernels {

enum class SimdLevel : uint8_t {
    Scalar = 0,
    Neon = 1,
    Avx2 = 2,
};

struct SimdCapabilities {
    SimdLevel best = SimdLevel::Scalar;
    bool compiled_scalar = true;
    bool compiled_neon = false;
    bool compiled_avx2 = false;
    bool compiled_fma = false;
    uint32_t vector_bytes = 16;
    uint32_t register_count = 8;
    uint32_t cache_line_bytes = 64;
};

// Compile-time and runtime capability probing.
SimdCapabilities probe_simd();
const char* simd_level_name(SimdLevel level);

// Active level (cached; override with force_simd_level). Passing Scalar or an
// unavailable level clamps to the best compiled level.
SimdLevel active_simd_level();
Status force_simd_level(SimdLevel level);
void clear_simd_override();

// Width in floats of the active level (4 for NEON, 8 for AVX2, scalar step 1).
size_t simd_lane_count(SimdLevel level);
size_t active_simd_lane_count();

// Core contiguous vector kernels. All accept unaligned pointers.
float simd_dot_f32(const float* a, const float* b, size_t n);
void simd_axpy_f32(float* y, const float* x, float alpha, size_t n);
void simd_add_scaled_f32(float* dst, const float* a, const float* b,
                         float alpha, float beta, size_t n);
void simd_scale_f32(float* data, float scale, size_t n);
float simd_sum_f32(const float* data, size_t n);
float simd_max_abs_f32(const float* data, size_t n);

// Row-wise reductions used by fused normalization kernels.
void simd_row_mean_var(const float* x, size_t n, float* mean_out,
                       float* var_out);
float simd_row_mean_sq(const float* x, size_t n);

// Normalization: y = (x - mean) * rstd * gamma + beta, or RMSNorm variant.
// gamma and beta may be null. Deterministic double accumulators in the
// scalar reduction; SIMD paths use ordered vector partial sums reduced to
// double before finalizing in the scalar-compatible order.
void simd_layernorm_row(const float* x, const float* gamma, const float* beta,
                        float* y, size_t n, float eps);
void simd_rmsnorm_row(const float* x, const float* gamma, const float* beta,
                      float* y, size_t n, float eps);

void simd_activation_row(const float* in, float* out, size_t n,
                         ActivationKind kind);
void simd_activation_backward_row(const float* pre_act, const float* grad_out,
                                  float* grad_in, size_t n,
                                  ActivationKind kind);

// Numerically stable in-place softmax over contiguous logits.
void simd_softmax_row(float* x, size_t n);

}  // namespace kernels
}  // namespace qwan
