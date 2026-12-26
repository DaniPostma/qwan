#pragma once

// QWAN A06 (Run 3) shared early-exit runtime types.
// C++17 standard library only. No external dependencies, no allocation owned
// by the runtime except through explicit standard containers.

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>

namespace qwan {
namespace runtime {
namespace earlyexit {

enum class Status : int {
    Ok = 0,
    InvalidArgument = 1,
    ShapeMismatch = 2,
    OutOfMemory = 3,
    Unsupported = 4,
    InvalidState = 5,
    OutOfRange = 6,
};

inline const char* status_string(Status s) {
    switch (s) {
        case Status::Ok: return "ok";
        case Status::InvalidArgument: return "invalid argument";
        case Status::ShapeMismatch: return "shape mismatch";
        case Status::OutOfMemory: return "out of memory";
        case Status::Unsupported: return "unsupported";
        case Status::InvalidState: return "invalid state";
        case Status::OutOfRange: return "out of range";
    }
    return "unknown status";
}

inline bool is_ok(Status s) { return s == Status::Ok; }

enum class Activation : int {
    Identity = 0,
    ReLU = 1,
    Tanh = 2,
    Sigmoid = 3,
    GELU = 4,
};

inline float activation_apply(Activation a, float x) {
    switch (a) {
        case Activation::Identity: return x;
        case Activation::ReLU: return x > 0.0f ? x : 0.0f;
        case Activation::Tanh: return std::tanh(x);
        case Activation::Sigmoid: {
            if (x >= 0.0f) {
                float e = std::exp(-x);
                return 1.0f / (1.0f + e);
            }
            float e = std::exp(x);
            return e / (1.0f + e);
        }
        case Activation::GELU: {
            // tanh approximation (Hendrycks-Gimpel), deterministic.
            const float kAlpha = 0.7978845608028654f;
            const float kBeta = 0.044715f;
            float inner = kAlpha * (x + kBeta * x * x * x);
            return 0.5f * x * (1.0f + std::tanh(inner));
        }
    }
    return x;
}

// Derivative of activation with respect to its pre-activation input.
inline float activation_derivative(Activation a, float x) {
    switch (a) {
        case Activation::Identity: return 1.0f;
        case Activation::ReLU: return x > 0.0f ? 1.0f : 0.0f;
        case Activation::Tanh: {
            float t = std::tanh(x);
            return 1.0f - t * t;
        }
        case Activation::Sigmoid: {
            float s = activation_apply(Activation::Sigmoid, x);
            return s * (1.0f - s);
        }
        case Activation::GELU: {
            const float kAlpha = 0.7978845608028654f;
            const float kBeta = 0.044715f;
            float x2 = x * x;
            float inner = kAlpha * (x + kBeta * x * x * x);
            float t = std::tanh(inner);
            float sech2 = 1.0f - t * t;
            float dinner = kAlpha * (1.0f + 3.0f * kBeta * x2);
            return 0.5f * (1.0f + t) + 0.5f * x * sech2 * dinner;
        }
    }
    return 1.0f;
}

inline float clamp01(float v) {
    if (!(v == v)) return 0.0f;  // NaN
    if (v < 0.0f) return 0.0f;
    if (v > 1.0f) return 1.0f;
    return v;
}

inline bool is_finite_float(float v) {
    return std::isfinite(static_cast<double>(v)) != 0;
}

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
