#include "activations.hpp"

#include <cmath>

namespace qwan {
namespace ops {
namespace {

constexpr float kInvSqrt2 = 0.70710678118654752440f;
constexpr float kInvSqrt2Pi = 0.39894228040143267794f;
constexpr float kSqrt2OverPi = 0.79788456080286535588f;
constexpr float kGeluTanhCoeff = 0.044715f;

inline Status check_unary(TensorView x, MutableTensorView y) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    s = validate_view(y);
    if (s != Status::Ok) return s;
    if (x.shape != y.shape) return Status::ShapeMismatch;
    return Status::Ok;
}

inline Status check_unary_bwd(TensorView x, TensorView go, MutableTensorView gx) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    s = validate_view(go);
    if (s != Status::Ok) return s;
    s = validate_view(gx);
    if (s != Status::Ok) return s;
    if (x.shape != go.shape || x.shape != gx.shape) return Status::ShapeMismatch;
    return Status::Ok;
}

inline float stable_sigmoid(float x) {
    if (x >= 0.0f) {
        const float e = std::exp(-x);
        return 1.0f / (1.0f + e);
    }
    const float e = std::exp(x);
    return e / (1.0f + e);
}

inline float stable_gelu_tanh(float x) {
    // Clamp the polynomial argument evaluation domain to avoid x^3 overflow;
    // beyond |x| > 10 the tanh saturates to +/-1 in f32 anyway.
    const float xc = x > 10.0f ? 10.0f : (x < -10.0f ? -10.0f : x);
    const float u = kSqrt2OverPi * (xc + kGeluTanhCoeff * xc * xc * xc);
    const float t = std::tanh(u);
    return 0.5f * x * (1.0f + t);
}

inline float gelu_deriv(float x) {
    const float cdf = 0.5f * (1.0f + std::erf(x * kInvSqrt2));
    // exp(-0.5*x^2) may underflow to 0 for large |x|; that is desired.
    const float pdf_term = x * kInvSqrt2Pi * std::exp(-0.5f * x * x);
    return cdf + pdf_term;
}

inline float gelu_tanh_deriv(float x) {
    const float xc = x > 10.0f ? 10.0f : (x < -10.0f ? -10.0f : x);
    const float x2 = xc * xc;
    const float u = kSqrt2OverPi * (xc + kGeluTanhCoeff * xc * x2);
    const float t = std::tanh(u);
    const float sech2 = 1.0f - t * t;  // non-negative in f32 even when saturated
    const float du_dx = kSqrt2OverPi * (1.0f + 3.0f * kGeluTanhCoeff * x2);
    return 0.5f * (1.0f + t) + 0.5f * x * sech2 * du_dx;
}

}  // namespace

float sigmoid_scalar(float x) { return stable_sigmoid(x); }

float gelu_scalar(float x) {
    return 0.5f * x * (1.0f + std::erf(x * kInvSqrt2));
}

float gelu_tanh_scalar(float x) { return stable_gelu_tanh(x); }

float silu_scalar(float x) { return x * stable_sigmoid(x); }

float softplus_scalar(float x, float beta) {
    if (!(beta > 0.0f) || !std::isfinite(beta)) return std::nanf("");
    const float z = beta * x;
    if (z > 0.0f) {
        return x + std::log1p(std::exp(-z)) / beta;
    }
    return std::log1p(std::exp(z)) / beta;
}

Status relu_forward(TensorView x, MutableTensorView y) {
    Status s = check_unary(x, y);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        const float v = x.data[i];
        y.data[i] = v > 0.0f ? v : 0.0f;
    }
    return Status::Ok;
}

Status relu_backward(TensorView x, TensorView grad_out, MutableTensorView grad_x) {
    Status s = check_unary_bwd(x, grad_out, grad_x);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        const float xv = x.data[i];
        const float g = grad_out.data[i];
        grad_x.data[i] = xv > 0.0f ? g : 0.0f;
    }
    return Status::Ok;
}

Status relu_inplace(MutableTensorView x) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    for (std::size_t i = 0; i < x.numel(); ++i) {
        const float v = x.data[i];
        x.data[i] = v > 0.0f ? v : 0.0f;
    }
    return Status::Ok;
}

Status leaky_relu_forward(TensorView x, MutableTensorView y, float alpha) {
    Status s = check_unary(x, y);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        const float v = x.data[i];
        y.data[i] = v >= 0.0f ? v : alpha * v;
    }
    return Status::Ok;
}

Status leaky_relu_backward(TensorView x, TensorView grad_out,
                           MutableTensorView grad_x, float alpha) {
    Status s = check_unary_bwd(x, grad_out, grad_x);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        const float xv = x.data[i];
        const float g = grad_out.data[i];
        grad_x.data[i] = xv >= 0.0f ? g : alpha * g;
    }
    return Status::Ok;
}

Status leaky_relu_inplace(MutableTensorView x, float alpha) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    for (std::size_t i = 0; i < x.numel(); ++i) {
        const float v = x.data[i];
        x.data[i] = v >= 0.0f ? v : alpha * v;
    }
    return Status::Ok;
}

Status gelu_forward(TensorView x, MutableTensorView y) {
    Status s = check_unary(x, y);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        const float v = x.data[i];
        y.data[i] = 0.5f * v * (1.0f + std::erf(v * kInvSqrt2));
    }
    return Status::Ok;
}

Status gelu_backward(TensorView x, TensorView grad_out, MutableTensorView grad_x) {
    Status s = check_unary_bwd(x, grad_out, grad_x);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        const float xv = x.data[i];
        const float g = grad_out.data[i];
        grad_x.data[i] = g * gelu_deriv(xv);
    }
    return Status::Ok;
}

Status gelu_inplace(MutableTensorView x) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    for (std::size_t i = 0; i < x.numel(); ++i) {
        const float v = x.data[i];
        x.data[i] = 0.5f * v * (1.0f + std::erf(v * kInvSqrt2));
    }
    return Status::Ok;
}

Status gelu_tanh_forward(TensorView x, MutableTensorView y) {
    Status s = check_unary(x, y);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        y.data[i] = stable_gelu_tanh(x.data[i]);
    }
    return Status::Ok;
}

Status gelu_tanh_backward(TensorView x, TensorView grad_out,
                          MutableTensorView grad_x) {
    Status s = check_unary_bwd(x, grad_out, grad_x);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        grad_x.data[i] = grad_out.data[i] * gelu_tanh_deriv(x.data[i]);
    }
    return Status::Ok;
}

Status gelu_tanh_inplace(MutableTensorView x) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    for (std::size_t i = 0; i < x.numel(); ++i) {
        const float v = x.data[i];
        x.data[i] = stable_gelu_tanh(v);
    }
    return Status::Ok;
}

Status silu_forward(TensorView x, MutableTensorView y) {
    Status s = check_unary(x, y);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        const float v = x.data[i];
        y.data[i] = v * stable_sigmoid(v);
    }
    return Status::Ok;
}

Status silu_backward(TensorView x, TensorView grad_out, MutableTensorView grad_x) {
    Status s = check_unary_bwd(x, grad_out, grad_x);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        const float xv = x.data[i];
        const float sig = stable_sigmoid(xv);
        const float g = grad_out.data[i];
        // sig * (1 + x * (1 - sig)); saturates safely for large |x|.
        grad_x.data[i] = g * sig * (1.0f + xv * (1.0f - sig));
    }
    return Status::Ok;
}

Status silu_inplace(MutableTensorView x) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    for (std::size_t i = 0; i < x.numel(); ++i) {
        const float v = x.data[i];
        x.data[i] = v * stable_sigmoid(v);
    }
    return Status::Ok;
}

Status sigmoid_forward(TensorView x, MutableTensorView y) {
    Status s = check_unary(x, y);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        y.data[i] = stable_sigmoid(x.data[i]);
    }
    return Status::Ok;
}

Status sigmoid_backward(TensorView x, TensorView grad_out, MutableTensorView grad_x) {
    Status s = check_unary_bwd(x, grad_out, grad_x);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        const float sig = stable_sigmoid(x.data[i]);
        grad_x.data[i] = grad_out.data[i] * sig * (1.0f - sig);
    }
    return Status::Ok;
}

Status sigmoid_inplace(MutableTensorView x) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    for (std::size_t i = 0; i < x.numel(); ++i) {
        x.data[i] = stable_sigmoid(x.data[i]);
    }
    return Status::Ok;
}

Status tanh_forward(TensorView x, MutableTensorView y) {
    Status s = check_unary(x, y);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        y.data[i] = std::tanh(x.data[i]);
    }
    return Status::Ok;
}

Status tanh_backward(TensorView x, TensorView grad_out, MutableTensorView grad_x) {
    Status s = check_unary_bwd(x, grad_out, grad_x);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        const float t = std::tanh(x.data[i]);
        const float sech2 = 1.0f - t * t;
        grad_x.data[i] = grad_out.data[i] * (sech2 > 0.0f ? sech2 : 0.0f);
    }
    return Status::Ok;
}

Status tanh_inplace(MutableTensorView x) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    for (std::size_t i = 0; i < x.numel(); ++i) {
        x.data[i] = std::tanh(x.data[i]);
    }
    return Status::Ok;
}

Status softplus_forward(TensorView x, MutableTensorView y, float beta) {
    if (!(beta > 0.0f) || !std::isfinite(beta)) return Status::InvalidArgument;
    Status s = check_unary(x, y);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        const float xv = x.data[i];
        const float z = beta * xv;
        if (z > 0.0f) {
            y.data[i] = xv + std::log1p(std::exp(-z)) / beta;
        } else {
            y.data[i] = std::log1p(std::exp(z)) / beta;
        }
    }
    return Status::Ok;
}

Status softplus_backward(TensorView x, TensorView grad_out,
                         MutableTensorView grad_x, float beta) {
    if (!(beta > 0.0f) || !std::isfinite(beta)) return Status::InvalidArgument;
    Status s = check_unary_bwd(x, grad_out, grad_x);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        const float g = grad_out.data[i];
        // d/dx softplus(beta*x)/beta = sigmoid(beta*x)
        grad_x.data[i] = g * stable_sigmoid(beta * x.data[i]);
    }
    return Status::Ok;
}

Status softplus_inplace(MutableTensorView x, float beta) {
    if (!(beta > 0.0f) || !std::isfinite(beta)) return Status::InvalidArgument;
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    for (std::size_t i = 0; i < x.numel(); ++i) {
        const float xv = x.data[i];
        const float z = beta * xv;
        if (z > 0.0f) {
            x.data[i] = xv + std::log1p(std::exp(-z)) / beta;
        } else {
            x.data[i] = std::log1p(std::exp(z)) / beta;
        }
    }
    return Status::Ok;
}

}  // namespace ops
}  // namespace qwan
