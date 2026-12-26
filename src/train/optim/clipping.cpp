#include "clipping.hpp"
#include "common.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace qwan::train::optim {

namespace {

bool looks_like_bias_or_norm(const std::string& name) {
    auto contains = [&](const char* needle) {
        return name.find(needle) != std::string::npos;
    };
    return contains("bias") || contains("norm") || contains("ln_") || contains("bn_");
}

double param_norm(const Parameter& p) { return stable_l2_norm(p.values.data(), p.values.size()); }

}  // namespace

bool validate_clip_config(const GradientClipConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    if (!is_finite_f(cfg.max_global_norm) || cfg.max_global_norm < 0.0f) {
        return fail("clip: max_global_norm must be finite and >= 0");
    }
    if (!is_finite_f(cfg.max_value) || cfg.max_value < 0.0f) {
        return fail("clip: max_value must be finite and >= 0");
    }
    if (cfg.adaptive) {
        if (!is_finite_f(cfg.adaptive_clip_factor) || cfg.adaptive_clip_factor <= 0.0f) {
            return fail("clip: adaptive_clip_factor must be finite and > 0");
        }
        if (!is_finite_f(cfg.adaptive_min_norm) || cfg.adaptive_min_norm <= 0.0f) {
            return fail("clip: adaptive_min_norm must be finite and > 0");
        }
    }
    if (error) {
        error->clear();
    }
    return true;
}

void clip_values(float* data, std::size_t n, float max_value, bool* clipped) {
    bool any = false;
    if (data == nullptr || max_value <= 0.0f) {
        if (clipped) {
            *clipped = false;
        }
        return;
    }
    for (std::size_t i = 0; i < n; ++i) {
        const float g = data[i];
        if (g > max_value) {
            data[i] = max_value;
            any = true;
        } else if (g < -max_value) {
            data[i] = -max_value;
            any = true;
        }
    }
    if (clipped) {
        *clipped = any;
    }
}

double global_l2_norm(const float* data, std::size_t n) {
    return stable_l2_norm(data, n);
}

double global_l2_norm(const std::vector<float>& v) { return global_l2_norm(v.data(), v.size()); }

double global_norm_scale(double norm, float max_global_norm) {
    if (!(max_global_norm > 0.0f) || !(norm > static_cast<double>(max_global_norm))) {
        return 1.0;
    }
    if (!is_finite_d(norm)) {
        return 0.0;
    }
    return static_cast<double>(max_global_norm) / norm;
}

double clip_flat_gradient(std::vector<float>& grads, float max_global_norm, float max_value) {
    bool dummy = false;
    clip_values(grads.data(), grads.size(), max_value, &dummy);
    const double norm = global_l2_norm(grads);
    const double scale = global_norm_scale(norm, max_global_norm);
    if (scale < 1.0) {
        for (float& g : grads) {
            g = static_cast<float>(static_cast<double>(g) * scale);
        }
    }
    return norm * scale;
}

bool adaptive_clip_parameter(const Parameter& p, float clip_factor, float min_norm,
                             float* scale_out) {
    if (scale_out) {
        *scale_out = 1.0f;
    }
    if (clip_factor <= 0.0f || p.values.empty()) {
        return false;
    }
    const double p_norm = param_norm(p);
    const double g_norm = stable_l2_norm(p.grad.data(), p.grad.size());
    if (!(g_norm > 0.0) || !is_finite_d(g_norm)) {
        return false;
    }
    const double limit =
        static_cast<double>(clip_factor) * std::max(p_norm, static_cast<double>(min_norm));
    if (!(g_norm > limit) || !(limit > 0.0)) {
        return false;
    }
    const double s = limit / g_norm;
    if (scale_out) {
        *scale_out = static_cast<float>(s);
    }
    return true;
}

bool clip_gradients(std::vector<Parameter>& params, const GradientClipConfig& cfg,
                    ClipResult* result) {
    std::string err;
    if (!validate_clip_config(cfg, &err)) {
        throw std::invalid_argument(err);
    }
    for (const Parameter& p : params) {
        if (p.grad.size() != p.values.size()) {
            throw std::invalid_argument("clip: gradient size does not match parameter size");
        }
    }

    ClipResult res;
    // 1. Sanitize and/or count non-finite values.
    for (Parameter& p : params) {
        for (float& g : p.grad) {
            if (!is_finite_f(g)) {
                ++res.nonfinite_count;
                if (cfg.sanitize_nonfinite) {
                    g = 0.0f;
                }
            }
        }
    }

    // 2. Adaptive per-parameter unit clipping (AGC).
    if (cfg.adaptive) {
        for (const Parameter& p : params) {
            if (p.grad.empty()) {
                continue;
            }
            if (cfg.adaptive_skip_bias_layernorm && looks_like_bias_or_norm(p.name)) {
                continue;
            }
            float s = 1.0f;
            if (adaptive_clip_parameter(p, cfg.adaptive_clip_factor, cfg.adaptive_min_norm, &s) &&
                s < 1.0f) {
                for (float& g : p.grad) {
                    g = static_cast<float>(static_cast<double>(g) * s);
                }
                ++res.adaptive_clipped_params;
                res.clipped_by_adaptive = true;
            }
        }
    }

    // 3. Elementwise value clipping.
    if (cfg.max_value > 0.0f) {
        bool any = false;
        for (Parameter& p : params) {
            bool local = false;
            clip_values(p.grad.data(), p.grad.size(), cfg.max_value, &local);
            any = any || local;
        }
        res.clipped_by_value = any;
    }

    // 4. Global L2 norm rescaling (scaled accumulation).
    double sum_sq = 0.0;
    double scale = 0.0;
    bool any_nonzero = false;
    for (const Parameter& p : params) {
        for (float g : p.grad) {
            const double a = std::fabs(static_cast<double>(g));
            if (!is_finite_d(a) || a == 0.0) {
                continue;
            }
            any_nonzero = true;
            if (scale < a) {
                const double r = scale / a;
                sum_sq = 1.0 + sum_sq * r * r;
                scale = a;
            } else {
                const double r = a / scale;
                sum_sq += r * r;
            }
        }
    }
    res.pre_norm = any_nonzero ? scale * std::sqrt(sum_sq) : 0.0;
    double post_scale = global_norm_scale(res.pre_norm, cfg.max_global_norm);
    if (post_scale < 1.0) {
        res.clipped_by_norm = true;
        for (Parameter& p : params) {
            for (float& g : p.grad) {
                g = static_cast<float>(static_cast<double>(g) * post_scale);
            }
        }
    }
    res.post_norm = res.pre_norm * post_scale;
    res.ok = cfg.reject_nonfinite ? (res.nonfinite_count == 0) : true;

    if (result) {
        *result = res;
    }
    return res.ok;
}

}  // namespace qwan::train::optim
