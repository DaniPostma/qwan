#include "common.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace qwan::train::optim {

ParameterLayout make_layout(const std::vector<Parameter>& params) {
    ParameterLayout layout;
    layout.offsets.reserve(params.size());
    layout.sizes.reserve(params.size());
    uint64_t off = 0;
    for (const Parameter& p : params) {
        layout.offsets.push_back(off);
        layout.sizes.push_back(static_cast<uint64_t>(p.values.size()));
        off += static_cast<uint64_t>(p.values.size());
        if (off < static_cast<uint64_t>(p.values.size())) {
            throw std::overflow_error("optim: parameter layout overflows uint64");
        }
    }
    layout.total = off;
    return layout;
}

bool validate_params(const std::vector<Parameter>& params, std::string* error) {
    for (const Parameter& p : params) {
        if (p.grad.size() != p.values.size()) {
            if (error) {
                *error = "optim: parameter '" + p.name + "' gradient size mismatch";
            }
            return false;
        }
    }
    if (error) {
        error->clear();
    }
    return true;
}

std::vector<float> flatten_values(const std::vector<Parameter>& params,
                                  const ParameterLayout& layout) {
    std::vector<float> out(static_cast<std::size_t>(layout.total));
    for (std::size_t i = 0; i < params.size(); ++i) {
        const std::size_t off = static_cast<std::size_t>(layout.offsets[i]);
        const std::size_t n = static_cast<std::size_t>(layout.sizes[i]);
        if (n == 0) {
            continue;
        }
        std::copy(params[i].values.begin(), params[i].values.end(), out.begin() + off);
    }
    return out;
}

std::vector<float> flatten_grads(const std::vector<Parameter>& params,
                                 const ParameterLayout& layout) {
    std::vector<float> out(static_cast<std::size_t>(layout.total), 0.0f);
    flatten_grads_into(params, layout, out);
    return out;
}

void flatten_grads_into(const std::vector<Parameter>& params, const ParameterLayout& layout,
                        std::vector<float>& out) {
    if (out.size() != static_cast<std::size_t>(layout.total)) {
        out.assign(static_cast<std::size_t>(layout.total), 0.0f);
    }
    for (std::size_t i = 0; i < params.size(); ++i) {
        const std::size_t off = static_cast<std::size_t>(layout.offsets[i]);
        const std::size_t n = static_cast<std::size_t>(layout.sizes[i]);
        if (n == 0) {
            continue;
        }
        std::copy(params[i].grad.begin(), params[i].grad.end(), out.begin() + off);
    }
}

void unflatten_values(std::vector<Parameter>& params, const ParameterLayout& layout,
                      const std::vector<float>& flat) {
    if (flat.size() != static_cast<std::size_t>(layout.total)) {
        throw std::invalid_argument("optim: flat value buffer size mismatch");
    }
    for (std::size_t i = 0; i < params.size(); ++i) {
        const std::size_t off = static_cast<std::size_t>(layout.offsets[i]);
        const std::size_t n = static_cast<std::size_t>(layout.sizes[i]);
        if (n == 0) {
            continue;
        }
        std::copy(flat.begin() + off, flat.begin() + off + n, params[i].values.begin());
    }
}

void unflatten_grads(std::vector<Parameter>& params, const ParameterLayout& layout,
                     const std::vector<float>& flat_grad) {
    if (flat_grad.size() != static_cast<std::size_t>(layout.total)) {
        throw std::invalid_argument("optim: flat gradient buffer size mismatch");
    }
    for (std::size_t i = 0; i < params.size(); ++i) {
        const std::size_t off = static_cast<std::size_t>(layout.offsets[i]);
        const std::size_t n = static_cast<std::size_t>(layout.sizes[i]);
        if (n == 0) {
            continue;
        }
        if (params[i].grad.size() != n) {
            params[i].grad.assign(n, 0.0f);
        }
        std::copy(flat_grad.begin() + off, flat_grad.begin() + off + n,
                  params[i].grad.begin());
    }
}

void zero_grads(std::vector<Parameter>& params) {
    for (Parameter& p : params) {
        if (p.grad.size() != p.values.size()) {
            p.grad.assign(p.values.size(), 0.0f);
        } else {
            std::fill(p.grad.begin(), p.grad.end(), 0.0f);
        }
    }
}

void add_scaled_update(std::vector<Parameter>& params, const ParameterLayout& layout,
                       const std::vector<float>& delta, float scale) {
    if (delta.size() != static_cast<std::size_t>(layout.total)) {
        throw std::invalid_argument("optim: update buffer size mismatch");
    }
    for (std::size_t i = 0; i < params.size(); ++i) {
        const std::size_t off = static_cast<std::size_t>(layout.offsets[i]);
        const std::size_t n = static_cast<std::size_t>(layout.sizes[i]);
        for (std::size_t j = 0; j < n; ++j) {
            const double v = static_cast<double>(params[i].values[j]) +
                             static_cast<double>(scale) * static_cast<double>(delta[off + j]);
            params[i].values[j] = static_cast<float>(v);
        }
    }
}

bool all_finite(const std::vector<float>& v, uint64_t* nonfinite_count) {
    uint64_t bad = 0;
    for (float x : v) {
        if (!is_finite_f(x)) {
            ++bad;
        }
    }
    if (nonfinite_count) {
        *nonfinite_count = bad;
    }
    return bad == 0;
}

bool params_all_finite(const std::vector<Parameter>& params, uint64_t* nonfinite_count) {
    uint64_t bad = 0;
    for (const Parameter& p : params) {
        for (float x : p.values) {
            if (!is_finite_f(x)) {
                ++bad;
            }
        }
    }
    if (nonfinite_count) {
        *nonfinite_count = bad;
    }
    return bad == 0;
}

bool grads_all_finite(const std::vector<Parameter>& params, uint64_t* nonfinite_count) {
    uint64_t bad = 0;
    for (const Parameter& p : params) {
        for (float x : p.grad) {
            if (!is_finite_f(x)) {
                ++bad;
            }
        }
    }
    if (nonfinite_count) {
        *nonfinite_count = bad;
    }
    return bad == 0;
}

uint64_t sanitize_nonfinite(std::vector<float>& v, float replacement) {
    if (!is_finite_f(replacement)) {
        replacement = 0.0f;
    }
    uint64_t replaced = 0;
    for (float& x : v) {
        if (!is_finite_f(x)) {
            x = replacement;
            ++replaced;
        }
    }
    return replaced;
}

uint64_t sanitize_nonfinite_grads(std::vector<Parameter>& params, float replacement) {
    uint64_t replaced = 0;
    for (Parameter& p : params) {
        if (p.grad.size() != p.values.size()) {
            p.grad.assign(p.values.size(), 0.0f);
        }
        replaced += sanitize_nonfinite(p.grad, replacement);
    }
    return replaced;
}

double safe_sqrt(double x) {
    if (!(x > 0.0) || !is_finite_d(x)) {
        return 0.0;
    }
    return std::sqrt(x);
}

double safe_rsqrt(double x) {
    if (!(x > 0.0) || !is_finite_d(x)) {
        return 0.0;
    }
    return 1.0 / std::sqrt(x);
}

double safe_div(double num, double den, double eps) {
    if (std::fabs(den) <= eps || !is_finite_d(den)) {
        return 0.0;
    }
    const double r = num / den;
    return is_finite_d(r) ? r : 0.0;
}

float clamp_f(float v, float lo, float hi) {
    if (v < lo) {
        return lo;
    }
    if (v > hi) {
        return hi;
    }
    return v;
}

double l2_norm(const float* data, std::size_t n) {
    if (data == nullptr || n == 0) {
        return 0.0;
    }
    return stable_l2_norm(data, n);
}

double l2_norm(const std::vector<float>& v) { return l2_norm(v.data(), v.size()); }

double stable_l2_norm(const float* data, std::size_t n) {
    if (data == nullptr || n == 0) {
        return 0.0;
    }
    // Scale-aware accumulation prevents overflow/underflow for large or tiny
    // gradients without allocating.
    double scale = 0.0;
    double ssq = 1.0;
    bool any = false;
    for (std::size_t i = 0; i < n; ++i) {
        const double x = std::fabs(static_cast<double>(data[i]));
        if (!is_finite_d(x)) {
            continue;
        }
        if (x == 0.0) {
            continue;
        }
        any = true;
        if (scale < x) {
            const double r = scale / x;
            ssq = 1.0 + ssq * r * r;
            scale = x;
        } else {
            const double r = x / scale;
            ssq += r * r;
        }
    }
    if (!any) {
        return 0.0;
    }
    return scale * std::sqrt(ssq);
}

double pow_int(double base, uint64_t exponent) {
    double result = 1.0;
    double b = base;
    uint64_t e = exponent;
    while (e > 0) {
        if (e & 1ULL) {
            result *= b;
        }
        e >>= 1ULL;
        if (e > 0) {
            b *= b;
        }
        if (!is_finite_d(result)) {
            return 0.0;
        }
    }
    return result;
}

}  // namespace qwan::train::optim
