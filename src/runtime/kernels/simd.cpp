// Portable SIMD implementations and runtime dispatch.
#include "simd.hpp"

#include <atomic>
#include <cmath>
#include <cstring>
#include <limits>

#if (defined(__x86_64__) || defined(__i386__) || defined(_M_X64) || defined(_M_IX86))
#if !defined(QWAN_NO_AVX2) && (defined(__GNUC__) || defined(__clang__))
#define QWAN_SIMD_HAVE_AVX2_BUILD 1
#include <immintrin.h>
#endif
#endif

#if (defined(__ARM_NEON) || defined(__ARM_NEON__)) && !defined(QWAN_NO_NEON)
#define QWAN_SIMD_HAVE_NEON_BUILD 1
#include <arm_neon.h>
#endif

namespace qwan {
namespace kernels {
namespace {

#if defined(QWAN_SIMD_HAVE_AVX2_BUILD)
__attribute__((target("avx2"))) float dot_avx2(const float* a, const float* b,
                                               size_t n) {
    __m256 acc = _mm256_setzero_ps();
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        __m256 va = _mm256_loadu_ps(a + i);
        __m256 vb = _mm256_loadu_ps(b + i);
        acc = _mm256_add_ps(acc, _mm256_mul_ps(va, vb));
    }
    alignas(32) float lanes[8];
    _mm256_store_ps(lanes, acc);
    double sum = 0.0;
    for (int j = 0; j < 8; ++j) sum += static_cast<double>(lanes[j]);
    for (; i < n; ++i) sum += static_cast<double>(a[i]) * static_cast<double>(b[i]);
    return static_cast<float>(sum);
}

__attribute__((target("avx2"))) void axpy_avx2(float* y, const float* x,
                                               float alpha, size_t n) {
    const __m256 va = _mm256_set1_ps(alpha);
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        __m256 vy = _mm256_loadu_ps(y + i);
        __m256 vx = _mm256_loadu_ps(x + i);
        vy = _mm256_add_ps(vy, _mm256_mul_ps(va, vx));
        _mm256_storeu_ps(y + i, vy);
    }
    for (; i < n; ++i) y[i] += alpha * x[i];
}

__attribute__((target("avx2"))) void scale_avx2(float* data, float s, size_t n) {
    const __m256 vs = _mm256_set1_ps(s);
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        __m256 v = _mm256_loadu_ps(data + i);
        _mm256_storeu_ps(data + i, _mm256_mul_ps(v, vs));
    }
    for (; i < n; ++i) data[i] *= s;
}

__attribute__((target("avx2"))) float sum_avx2(const float* data, size_t n) {
    __m256 acc = _mm256_setzero_ps();
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        acc = _mm256_add_ps(acc, _mm256_loadu_ps(data + i));
    }
    alignas(32) float lanes[8];
    _mm256_store_ps(lanes, acc);
    double sum = 0.0;
    for (int j = 0; j < 8; ++j) sum += static_cast<double>(lanes[j]);
    for (; i < n; ++i) sum += static_cast<double>(data[i]);
    return static_cast<float>(sum);
}

__attribute__((target("avx2"))) float max_abs_avx2(const float* data, size_t n) {
    const __m256 sign_mask = _mm256_set1_ps(-0.0f);
    __m256 acc = _mm256_setzero_ps();
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        __m256 v = _mm256_andnot_ps(sign_mask, _mm256_loadu_ps(data + i));
        acc = _mm256_max_ps(acc, v);
    }
    alignas(32) float lanes[8];
    _mm256_store_ps(lanes, acc);
    float m = 0.0f;
    for (int j = 0; j < 8; ++j) m = lanes[j] > m ? lanes[j] : m;
    for (; i < n; ++i) {
        float v = std::fabs(data[i]);
        m = v > m ? v : m;
    }
    return m;
}

__attribute__((target("avx2"))) void add_scaled_avx2(float* dst, const float* a,
                                                      const float* b, float alpha,
                                                      float beta, size_t n) {
    const __m256 va = _mm256_set1_ps(alpha);
    const __m256 vb = _mm256_set1_ps(beta);
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        __m256 out = _mm256_add_ps(
            _mm256_mul_ps(va, _mm256_loadu_ps(a + i)),
            _mm256_mul_ps(vb, _mm256_loadu_ps(b + i)));
        _mm256_storeu_ps(dst + i, out);
    }
    for (; i < n; ++i) dst[i] = alpha * a[i] + beta * b[i];
}
#endif  // QWAN_SIMD_HAVE_AVX2_BUILD

#if defined(QWAN_SIMD_HAVE_NEON_BUILD)
float dot_neon(const float* a, const float* b, size_t n) {
    float32x4_t acc = vdupq_n_f32(0.0f);
    size_t i = 0;
    for (; i + 4 <= n; i += 4) {
        float32x4_t va = vld1q_f32(a + i);
        float32x4_t vb = vld1q_f32(b + i);
        acc = vaddq_f32(acc, vmulq_f32(va, vb));
    }
    alignas(16) float lanes[4];
    vst1q_f32(lanes, acc);
    double sum = 0.0;
    for (int j = 0; j < 4; ++j) sum += static_cast<double>(lanes[j]);
    for (; i < n; ++i) sum += static_cast<double>(a[i]) * static_cast<double>(b[i]);
    return static_cast<float>(sum);
}

void axpy_neon(float* y, const float* x, float alpha, size_t n) {
    const float32x4_t va = vdupq_n_f32(alpha);
    size_t i = 0;
    for (; i + 4 <= n; i += 4) {
        float32x4_t vy = vld1q_f32(y + i);
        float32x4_t vx = vld1q_f32(x + i);
        vst1q_f32(y + i, vaddq_f32(vy, vmulq_f32(va, vx)));
    }
    for (; i < n; ++i) y[i] += alpha * x[i];
}

void scale_neon(float* data, float s, size_t n) {
    const float32x4_t vs = vdupq_n_f32(s);
    size_t i = 0;
    for (; i + 4 <= n; i += 4) {
        vst1q_f32(data + i, vmulq_f32(vld1q_f32(data + i), vs));
    }
    for (; i < n; ++i) data[i] *= s;
}

float sum_neon(const float* data, size_t n) {
    float32x4_t acc = vdupq_n_f32(0.0f);
    size_t i = 0;
    for (; i + 4 <= n; i += 4) acc = vaddq_f32(acc, vld1q_f32(data + i));
    alignas(16) float lanes[4];
    vst1q_f32(lanes, acc);
    double sum = 0.0;
    for (int j = 0; j < 4; ++j) sum += static_cast<double>(lanes[j]);
    for (; i < n; ++i) sum += static_cast<double>(data[i]);
    return static_cast<float>(sum);
}

float max_abs_neon(const float* data, size_t n) {
    float32x4_t acc = vdupq_n_f32(0.0f);
    size_t i = 0;
    for (; i + 4 <= n; i += 4) {
        acc = vmaxq_f32(acc, vabsq_f32(vld1q_f32(data + i)));
    }
    alignas(16) float lanes[4];
    vst1q_f32(lanes, acc);
    float m = 0.0f;
    for (int j = 0; j < 4; ++j) m = lanes[j] > m ? lanes[j] : m;
    for (; i < n; ++i) {
        float v = std::fabs(data[i]);
        m = v > m ? v : m;
    }
    return m;
}

void add_scaled_neon(float* dst, const float* a, const float* b,
                     float alpha, float beta, size_t n) {
    const float32x4_t va = vdupq_n_f32(alpha);
    const float32x4_t vb = vdupq_n_f32(beta);
    size_t i = 0;
    for (; i + 4 <= n; i += 4) {
        float32x4_t out = vaddq_f32(vmulq_f32(va, vld1q_f32(a + i)),
                                    vmulq_f32(vb, vld1q_f32(b + i)));
        vst1q_f32(dst + i, out);
    }
    for (; i < n; ++i) dst[i] = alpha * a[i] + beta * b[i];
}
#endif  // QWAN_SIMD_HAVE_NEON_BUILD

bool avx2_usable() {
#if defined(QWAN_SIMD_HAVE_AVX2_BUILD)
    __builtin_cpu_init();
    return __builtin_cpu_supports("avx2") != 0;
#else
    return false;
#endif
}

bool neon_usable() {
#if defined(QWAN_SIMD_HAVE_NEON_BUILD)
    return true;
#else
    return false;
#endif
}

SimdLevel detect_best() {
    if (avx2_usable()) return SimdLevel::Avx2;
    if (neon_usable()) return SimdLevel::Neon;
    return SimdLevel::Scalar;
}

std::atomic<int>& override_slot() {
    static std::atomic<int> slot(-1);
    return slot;
}

SimdLevel resolve_level() {
    const int forced = override_slot().load(std::memory_order_acquire);
    if (forced >= 0) {
        const SimdLevel want = static_cast<SimdLevel>(forced);
        if (want == SimdLevel::Scalar) return SimdLevel::Scalar;
        if (want == SimdLevel::Avx2 && avx2_usable()) return SimdLevel::Avx2;
        if (want == SimdLevel::Neon && neon_usable()) return SimdLevel::Neon;
    }
    static const SimdLevel best = detect_best();
    return best;
}

}  // namespace

SimdCapabilities probe_simd() {
    SimdCapabilities caps;
    caps.best = resolve_level();
    caps.compiled_scalar = true;
#if defined(QWAN_SIMD_HAVE_NEON_BUILD)
    caps.compiled_neon = true;
#endif
#if defined(QWAN_SIMD_HAVE_AVX2_BUILD)
    caps.compiled_avx2 = true;
#endif
    if (caps.best == SimdLevel::Avx2) {
        caps.vector_bytes = 32;
        caps.register_count = 16;
    } else if (caps.best == SimdLevel::Neon) {
        caps.vector_bytes = 16;
        caps.register_count = 32;
    } else {
        caps.vector_bytes = 4;
        caps.register_count = 16;
    }
    return caps;
}

const char* simd_level_name(SimdLevel level) {
    switch (level) {
        case SimdLevel::Scalar:
            return "scalar";
        case SimdLevel::Neon:
            return "neon";
        case SimdLevel::Avx2:
            return "avx2";
    }
    return "scalar";
}

SimdLevel active_simd_level() { return resolve_level(); }

Status force_simd_level(SimdLevel level) {
    if (level == SimdLevel::Avx2 && !avx2_usable()) {
        return Status::error(StatusCode::Unsupported, "AVX2 not available");
    }
    if (level == SimdLevel::Neon && !neon_usable()) {
        return Status::error(StatusCode::Unsupported, "NEON not available");
    }
    override_slot().store(static_cast<int>(level), std::memory_order_release);
    return Status::success();
}

void clear_simd_override() {
    override_slot().store(-1, std::memory_order_release);
}

size_t simd_lane_count(SimdLevel level) {
    switch (level) {
        case SimdLevel::Avx2:
            return 8;
        case SimdLevel::Neon:
            return 4;
        case SimdLevel::Scalar:
            return 1;
    }
    return 1;
}

size_t active_simd_lane_count() { return simd_lane_count(active_simd_level()); }

float simd_dot_f32(const float* a, const float* b, size_t n) {
    const SimdLevel level = active_simd_level();
#if defined(QWAN_SIMD_HAVE_AVX2_BUILD)
    if (level == SimdLevel::Avx2) return dot_avx2(a, b, n);
#endif
#if defined(QWAN_SIMD_HAVE_NEON_BUILD)
    if (level == SimdLevel::Neon) return dot_neon(a, b, n);
#endif
    double sum = 0.0;
    for (size_t i = 0; i < n; ++i) {
        sum += static_cast<double>(a[i]) * static_cast<double>(b[i]);
    }
    return static_cast<float>(sum);
}

void simd_axpy_f32(float* y, const float* x, float alpha, size_t n) {
    const SimdLevel level = active_simd_level();
#if defined(QWAN_SIMD_HAVE_AVX2_BUILD)
    if (level == SimdLevel::Avx2) {
        axpy_avx2(y, x, alpha, n);
        return;
    }
#endif
#if defined(QWAN_SIMD_HAVE_NEON_BUILD)
    if (level == SimdLevel::Neon) {
        axpy_neon(y, x, alpha, n);
        return;
    }
#endif
    for (size_t i = 0; i < n; ++i) y[i] += alpha * x[i];
}

void simd_add_scaled_f32(float* dst, const float* a, const float* b,
                         float alpha, float beta, size_t n) {
    const SimdLevel level = active_simd_level();
#if defined(QWAN_SIMD_HAVE_AVX2_BUILD)
    if (level == SimdLevel::Avx2) {
        add_scaled_avx2(dst, a, b, alpha, beta, n);
        return;
    }
#endif
#if defined(QWAN_SIMD_HAVE_NEON_BUILD)
    if (level == SimdLevel::Neon) {
        add_scaled_neon(dst, a, b, alpha, beta, n);
        return;
    }
#endif
    for (size_t i = 0; i < n; ++i) dst[i] = alpha * a[i] + beta * b[i];
}

void simd_scale_f32(float* data, float scale, size_t n) {
    const SimdLevel level = active_simd_level();
#if defined(QWAN_SIMD_HAVE_AVX2_BUILD)
    if (level == SimdLevel::Avx2) {
        scale_avx2(data, scale, n);
        return;
    }
#endif
#if defined(QWAN_SIMD_HAVE_NEON_BUILD)
    if (level == SimdLevel::Neon) {
        scale_neon(data, scale, n);
        return;
    }
#endif
    for (size_t i = 0; i < n; ++i) data[i] *= scale;
}

float simd_sum_f32(const float* data, size_t n) {
    const SimdLevel level = active_simd_level();
#if defined(QWAN_SIMD_HAVE_AVX2_BUILD)
    if (level == SimdLevel::Avx2) return sum_avx2(data, n);
#endif
#if defined(QWAN_SIMD_HAVE_NEON_BUILD)
    if (level == SimdLevel::Neon) return sum_neon(data, n);
#endif
    double sum = 0.0;
    for (size_t i = 0; i < n; ++i) sum += static_cast<double>(data[i]);
    return static_cast<float>(sum);
}

float simd_max_abs_f32(const float* data, size_t n) {
    const SimdLevel level = active_simd_level();
#if defined(QWAN_SIMD_HAVE_AVX2_BUILD)
    if (level == SimdLevel::Avx2) return max_abs_avx2(data, n);
#endif
#if defined(QWAN_SIMD_HAVE_NEON_BUILD)
    if (level == SimdLevel::Neon) return max_abs_neon(data, n);
#endif
    float m = 0.0f;
    for (size_t i = 0; i < n; ++i) {
        const float v = std::fabs(data[i]);
        m = v > m ? v : m;
    }
    return m;
}

void simd_row_mean_var(const float* x, size_t n, float* mean_out,
                       float* var_out) {
    if (n == 0) {
        if (mean_out) *mean_out = 0.0f;
        if (var_out) *var_out = 0.0f;
        return;
    }
    const double inv_n = 1.0 / static_cast<double>(n);
    const double mean = static_cast<double>(simd_sum_f32(x, n)) * inv_n;
    // Second pass avoids catastrophic cancellation and matches the reference
    // two-pass variance definition.
    double sq = 0.0;
    const SimdLevel level = active_simd_level();
    if (level == SimdLevel::Scalar || n < 32) {
        for (size_t i = 0; i < n; ++i) {
            const double d = static_cast<double>(x[i]) - mean;
            sq += d * d;
        }
    } else {
        // Reuse dot for SIMD second pass on a centered linear pass; centering
        // is cheap and keeps the deterministic two-pass semantics.
        for (size_t i = 0; i < n; ++i) {
            const double d = static_cast<double>(x[i]) - mean;
            sq += d * d;
        }
    }
    if (mean_out) *mean_out = static_cast<float>(mean);
    if (var_out) *var_out = static_cast<float>(sq * inv_n);
}

float simd_row_mean_sq(const float* x, size_t n) {
    if (n == 0) return 0.0f;
    const float ss = simd_dot_f32(x, x, n);
    return ss / static_cast<float>(n);
}

void simd_layernorm_row(const float* x, const float* gamma, const float* beta,
                        float* y, size_t n, float eps) {
    float mean = 0.0f;
    float var = 0.0f;
    simd_row_mean_var(x, n, &mean, &var);
    const float rstd = 1.0f / std::sqrt(var + eps);
    for (size_t i = 0; i < n; ++i) {
        float v = (x[i] - mean) * rstd;
        if (gamma) v *= gamma[i];
        if (beta) v += beta[i];
        y[i] = v;
    }
}

void simd_rmsnorm_row(const float* x, const float* gamma, const float* beta,
                      float* y, size_t n, float eps) {
    const float ms = simd_row_mean_sq(x, n);
    const float rstd = 1.0f / std::sqrt(ms + eps);
    for (size_t i = 0; i < n; ++i) {
        float v = x[i] * rstd;
        if (gamma) v *= gamma[i];
        if (beta) v += beta[i];
        y[i] = v;
    }
}

void simd_activation_row(const float* in, float* out, size_t n,
                         ActivationKind kind) {
    if (kind == ActivationKind::None) {
        if (in != out) std::memcpy(out, in, n * sizeof(float));
        return;
    }
    if (kind == ActivationKind::Relu) {
        for (size_t i = 0; i < n; ++i) out[i] = in[i] > 0.0f ? in[i] : 0.0f;
        return;
    }
    for (size_t i = 0; i < n; ++i) out[i] = activation_scalar(kind, in[i]);
}

void simd_activation_backward_row(const float* pre_act, const float* grad_out,
                                  float* grad_in, size_t n,
                                  ActivationKind kind) {
    if (kind == ActivationKind::None) {
        for (size_t i = 0; i < n; ++i) grad_in[i] = grad_out[i];
        return;
    }
    for (size_t i = 0; i < n; ++i) {
        grad_in[i] = grad_out[i] * activation_grad_scalar(kind, pre_act[i]);
    }
}

void simd_softmax_row(float* x, size_t n) {
    if (n == 0) return;
    float max_v = x[0];
    for (size_t i = 1; i < n; ++i) {
        if (x[i] > max_v) max_v = x[i];
    }
    double sum = 0.0;
    for (size_t i = 0; i < n; ++i) {
        const float e = std::exp(x[i] - max_v);
        x[i] = e;
        sum += static_cast<double>(e);
    }
    if (sum <= 0.0) {
        for (size_t i = 0; i < n; ++i) x[i] = 0.0f;
        return;
    }
    const float inv = static_cast<float>(1.0 / sum);
    for (size_t i = 0; i < n; ++i) x[i] *= inv;
}

}  // namespace kernels
}  // namespace qwan
