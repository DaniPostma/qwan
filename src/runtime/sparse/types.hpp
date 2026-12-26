// QWAN runtime sparsity/MoE module: shared aliases and small helpers.
// C++17 standard library only. No external dependencies.
#pragma once

#include <cstddef>
#include <cstdint>
#include <cmath>
#include <limits>
#include <string>
#include <utility>
#include <vector>

#include "../dense/types.hpp"

namespace qwan {
namespace sparse {

// Reuse the dense runtime view/status vocabulary so callers can mix dense and
// sparse kernels without converting buffers.
using dense::ConstTensorView;
using dense::DType;
using dense::Shape;
using dense::Status;
using dense::StatusCode;
using dense::Strides;
using dense::TensorView;
using dense::make_f32_view;
using dense::make_view;

inline ConstTensorView as_const(const TensorView& v) {
    ConstTensorView c;
    c.data = v.data;
    c.dtype = v.dtype;
    c.shape = v.shape;
    c.strides = v.strides;
    return c;
}

inline Status invalid_argument(const std::string& msg) {
    return Status::error(StatusCode::InvalidArgument, msg);
}

inline Status shape_mismatch(const std::string& msg) {
    return Status::error(StatusCode::ShapeMismatch, msg);
}

inline Status dtype_mismatch(const std::string& msg) {
    return Status::error(StatusCode::DTypeMismatch, msg);
}

inline Status out_of_bounds(const std::string& msg) {
    return Status::error(StatusCode::OutOfBounds, msg);
}

// Validate an f32 view and require a specific rank.
inline Status check_f32_rank(const ConstTensorView& v, int64_t rank,
                             const char* name) {
    Status s = dense::check_view(v, name);
    if (!s.ok()) return s;
    if (static_cast<int64_t>(v.shape.size()) != rank) {
        return invalid_argument(std::string(name) + ": expected rank " +
                                std::to_string(rank));
    }
    return dense::require_f32(v, name);
}

inline Status check_f32_rank(const TensorView& v, int64_t rank,
                             const char* name) {
    return check_f32_rank(as_const(v), rank, name);
}

// Return true when every value is finite.
inline bool all_finite(const float* p, int64_t n) {
    for (int64_t i = 0; i < n; ++i) {
        if (!std::isfinite(p[i])) return false;
    }
    return true;
}

// Deterministic 64-bit SplitMix64 generator used for reproducible gating
// noise. It intentionally has no global state.
class SplitMix64 {
public:
    explicit SplitMix64(uint64_t seed = 0) : state_(seed) {}

    uint64_t next_u64() {
        uint64_t z = (state_ += 0x9E3779B97F4A7C15ULL);
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
        return z ^ (z >> 31);
    }

    // Uniform in [0, 1) with 53 bits of precision.
    double next_unit() {
        const uint64_t r = next_u64() >> 11;
        return static_cast<double>(r) * (1.0 / 9007199254740992.0);
    }

private:
    uint64_t state_ = 0;
};

inline uint64_t splitmix64_hash(uint64_t x) {
    SplitMix64 rng(x);
    return rng.next_u64();
}

// Deterministic Box-Muller normal sample from a uniform pair. Avoids zero.
inline void deterministic_normal_pair(uint64_t token, uint64_t expert,
                                      uint64_t seed, float& z0, float& z1) {
    const uint64_t base = seed ^ (token * 0x9E3779B97F4A7C15ULL) ^
                          (expert * 0xD1B54A32D192ED03ULL);
    SplitMix64 rng(base);
    double u1 = rng.next_unit();
    if (u1 < 1e-12) u1 = 1e-12;
    const double u2 = rng.next_unit();
    const double r = std::sqrt(-2.0 * std::log(u1));
    const double theta = 6.28318530717958647692 * u2;
    z0 = static_cast<float>(r * std::cos(theta));
    z1 = static_cast<float>(r * std::sin(theta));
}

// Handy row-pointer helper for contiguous row-major f32 matrices.
inline float* row_ptr(float* data, int64_t row, int64_t cols) {
    return data + row * cols;
}
inline const float* row_ptr(const float* data, int64_t row, int64_t cols) {
    return data + row * cols;
}

}  // namespace sparse
}  // namespace qwan
