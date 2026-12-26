#include "sparse.hpp"
#include "common.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace qwan::train::optim {

SparseGradient coalesce_sparse_gradient(const SparseGradient& grad, uint64_t* dropped_nonfinite) {
    uint64_t dropped = 0;
    if (grad.indices.size() != grad.values.size()) {
        throw std::invalid_argument("sparse-optim: gradient index/value size mismatch");
    }
    std::vector<std::pair<uint32_t, double>> entries;
    entries.reserve(grad.indices.size());
    for (std::size_t i = 0; i < grad.indices.size(); ++i) {
        const float v = grad.values[i];
        if (!is_finite_f(v)) {
            ++dropped;
            continue;
        }
        if (v == 0.0f) {
            continue;
        }
        entries.emplace_back(grad.indices[i], static_cast<double>(v));
    }
    if (dropped_nonfinite) {
        *dropped_nonfinite = dropped;
    }
    std::sort(entries.begin(), entries.end(),
              [](const std::pair<uint32_t, double>& a, const std::pair<uint32_t, double>& b) {
                  return a.first < b.first;
              });
    SparseGradient out;
    out.indices.reserve(entries.size());
    out.values.reserve(entries.size());
    for (std::size_t i = 0; i < entries.size();) {
        const uint32_t idx = entries[i].first;
        double sum = entries[i].second;
        std::size_t j = i + 1;
        while (j < entries.size() && entries[j].first == idx) {
            sum += entries[j].second;
            ++j;
        }
        if (is_finite_d(sum) && sum != 0.0) {
            out.indices.push_back(idx);
            out.values.push_back(static_cast<float>(sum));
        }
        i = j;
    }
    return out;
}

void validate_sparse_gradient(const SparseGradient& grad, std::size_t param_size) {
    if (grad.indices.size() != grad.values.size()) {
        throw std::invalid_argument("sparse-optim: gradient index/value size mismatch");
    }
    for (std::size_t i = 0; i < grad.indices.size(); ++i) {
        if (static_cast<std::size_t>(grad.indices[i]) >= param_size) {
            throw std::out_of_range("sparse-optim: sparse index out of range");
        }
    }
}

std::vector<float> sparse_to_dense(const SparseGradient& grad, std::size_t param_size) {
    std::vector<float> dense(param_size, 0.0f);
    const SparseGradient c = coalesce_sparse_gradient(grad);
    for (std::size_t i = 0; i < c.indices.size(); ++i) {
        if (static_cast<std::size_t>(c.indices[i]) < param_size) {
            dense[c.indices[i]] = c.values[i];
        }
    }
    return dense;
}

SparseGradient sparsify_topk(const std::vector<float>& dense, std::size_t k, float min_abs) {
    SparseGradient out;
    if (k == 0 || dense.empty()) {
        return out;
    }
    std::vector<std::pair<float, uint32_t>> entries;
    entries.reserve(dense.size());
    const float abs_threshold = std::fabs(min_abs);
    for (std::size_t i = 0; i < dense.size(); ++i) {
        const float v = dense[i];
        if (!is_finite_f(v)) {
            continue;
        }
        const float a = std::fabs(v);
        if (a <= abs_threshold || a == 0.0f) {
            continue;
        }
        entries.emplace_back(a, static_cast<uint32_t>(i));
    }
    if (entries.size() > k) {
        std::partial_sort(entries.begin(), entries.begin() + static_cast<std::ptrdiff_t>(k),
                          entries.end(),
                          [](const std::pair<float, uint32_t>& a,
                             const std::pair<float, uint32_t>& b) {
                              if (a.first != b.first) {
                                  return a.first > b.first;
                              }
                              return a.second < b.second;
                          });
        entries.resize(k);
    }
    std::vector<std::pair<uint32_t, float>> selected;
    selected.reserve(entries.size());
    for (const auto& e : entries) {
        selected.emplace_back(e.second, dense[e.second]);
    }
    std::sort(selected.begin(), selected.end(),
              [](const std::pair<uint32_t, float>& a, const std::pair<uint32_t, float>& b) {
                  return a.first < b.first;
              });
    out.indices.reserve(selected.size());
    out.values.reserve(selected.size());
    for (const auto& s : selected) {
        out.indices.push_back(s.first);
        out.values.push_back(s.second);
    }
    return out;
}

SparseGradient sparsify_threshold(const std::vector<float>& dense, float threshold) {
    SparseGradient out;
    const float t = std::fabs(threshold);
    for (std::size_t i = 0; i < dense.size(); ++i) {
        const float v = dense[i];
        if (!is_finite_f(v) || std::fabs(v) < t || v == 0.0f) {
            continue;
        }
        out.indices.push_back(static_cast<uint32_t>(i));
        out.values.push_back(v);
    }
    return out;
}

void SparseGradientAccumulator::clear() { entries_.clear(); }

void SparseGradientAccumulator::add(uint32_t index, float value) {
    if (!is_finite_f(value) || value == 0.0f) {
        return;
    }
    entries_[index] += static_cast<double>(value);
}

void SparseGradientAccumulator::add(const SparseGradient& grad) {
    if (grad.indices.size() != grad.values.size()) {
        throw std::invalid_argument("sparse-accum: gradient index/value size mismatch");
    }
    for (std::size_t i = 0; i < grad.indices.size(); ++i) {
        add(grad.indices[i], grad.values[i]);
    }
}

void SparseGradientAccumulator::scale(float factor) {
    if (!is_finite_f(factor)) {
        return;
    }
    for (auto& kv : entries_) {
        kv.second *= static_cast<double>(factor);
    }
}

SparseGradient SparseGradientAccumulator::to_gradient() const {
    std::vector<uint32_t> idx;
    idx.reserve(entries_.size());
    for (const auto& kv : entries_) {
        if (kv.second != 0.0 && is_finite_d(kv.second)) {
            idx.push_back(kv.first);
        }
    }
    std::sort(idx.begin(), idx.end());
    SparseGradient out;
    out.indices.reserve(idx.size());
    out.values.reserve(idx.size());
    for (uint32_t i : idx) {
        out.indices.push_back(i);
        out.values.push_back(static_cast<float>(entries_.at(i)));
    }
    return out;
}

bool validate_sparse_adamw_config(const SparseAdamWConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    if (!is_finite_f(cfg.lr) || cfg.lr < 0.0f) {
        return fail("sparse-adamw: lr must be finite and >= 0");
    }
    if (!is_finite_f(cfg.beta1) || cfg.beta1 < 0.0f || cfg.beta1 >= 1.0f) {
        return fail("sparse-adamw: beta1 must be in [0, 1)");
    }
    if (!is_finite_f(cfg.beta2) || cfg.beta2 < 0.0f || cfg.beta2 >= 1.0f) {
        return fail("sparse-adamw: beta2 must be in [0, 1)");
    }
    if (!is_finite_f(cfg.eps) || cfg.eps <= 0.0f) {
        return fail("sparse-adamw: eps must be finite and > 0");
    }
    if (!is_finite_f(cfg.weight_decay) || cfg.weight_decay < 0.0f) {
        return fail("sparse-adamw: weight_decay must be finite and >= 0");
    }
    if (cfg_.clip.adaptive) {
        return fail("sparse-adamw: adaptive gradient clipping is not supported");
    }
    std::string clip_err;
    if (!validate_clip_config(cfg.clip, &clip_err)) {
        return fail(clip_err.c_str());
    }
    if (error) {
        error->clear();
    }
    return true;
}

SparseAdamWOptimizer::SparseAdamWOptimizer(SparseAdamWConfig cfg) : cfg_(cfg) {
    std::string err;
    if (!validate_sparse_adamw_config(cfg_, &err)) {
        throw std::invalid_argument(err);
    }
}

void SparseAdamWOptimizer::set_config(const SparseAdamWConfig& cfg) {
    std::string err;
    if (!validate_sparse_adamw_config(cfg, &err)) {
        throw std::invalid_argument(err);
    }
    cfg_ = cfg;
}

void SparseAdamWOptimizer::set_lr(float lr) {
    if (!is_finite_f(lr) || lr < 0.0f) {
        throw std::invalid_argument("sparse-adamw: lr must be finite and >= 0");
    }
    cfg_.lr = lr;
}

void SparseAdamWOptimizer::set_step_count(uint64_t step) { step_count_ = step; }

void SparseAdamWOptimizer::reset_state() {
    state_.clear();
    step_count_ = 0;
    stats_ = SparseAdamWStats{};
}

void SparseAdamWOptimizer::ensure_state(const std::vector<Parameter>& params) {
    if (state_.size() != params.size()) {
        state_.resize(params.size());
    }
    for (std::size_t i = 0; i < params.size(); ++i) {
        const Parameter& p = params[i];
        SparseAdamWParamState& st = state_[i];
        const std::size_t n = p.values.size();
        if (st.name != p.name || st.size != n || st.m.size() != n || st.v.size() != n ||
            (cfg_.lazy_moments && st.last_step.size() != n)) {
            st.name = p.name;
            st.size = static_cast<uint64_t>(n);
            st.m.assign(n, 0.0f);
            st.v.assign(n, 0.0f);
            if (cfg_.lazy_moments) {
                st.last_step.assign(n, 0u);
            } else {
                st.last_step.clear();
            }
        }
    }
}

void SparseAdamWOptimizer::update_dense_element(Parameter& p, SparseAdamWParamState& st,
                                               std::size_t j, uint64_t t, double bc1,
                                               double bc2) {
    const double lr = static_cast<double>(cfg_.lr);
    const double wd = static_cast<double>(cfg_.weight_decay);
    float& val = p.values[j];
    const float g = p.grad[j];
    if (!is_finite_f(g)) {
        return;
    }
    if (cfg_.decoupled_weight_decay && wd != 0.0) {
        val = static_cast<float>(static_cast<double>(val) * (1.0 - lr * wd));
    }
    double geff = static_cast<double>(g);
    if (!cfg_.decoupled_weight_decay && wd != 0.0) {
        geff += wd * static_cast<double>(val);
    }
    double m = static_cast<double>(st.m[j]);
    double v = static_cast<double>(st.v[j]);
    if (cfg_.lazy_moments) {
        const uint32_t last = st.last_step[j];
        const uint64_t gap = (last == 0) ? 0 : (t - static_cast<uint64_t>(last));
        if (gap > 0) {
            m *= pow_int(static_cast<double>(cfg_.beta1), gap);
            v *= pow_int(static_cast<double>(cfg_.beta2), gap);
        }
        st.last_step[j] = static_cast<uint32_t>(
            t > 0xFFFFFFFFULL ? 0xFFFFFFFFULL : t);
    }
    m = static_cast<double>(cfg_.beta1) * m + (1.0 - cfg_.beta1) * geff;
    v = static_cast<double>(cfg_.beta2) * v + (1.0 - cfg_.beta2) * geff * geff;
    st.m[j] = static_cast<float>(m);
    st.v[j] = static_cast<float>(v);
    const double mhat = m / bc1;
    const double vhat = v / bc2;
    const double denom = std::sqrt(std::max(vhat, 0.0)) + static_cast<double>(cfg_.eps);
    val = static_cast<float>(static_cast<double>(val) - lr * mhat / denom);
}

void SparseAdamWOptimizer::update_sparse_element(Parameter& p, SparseAdamWParamState& st,
                                                std::size_t j, float g, uint64_t t,
                                                double bc1, double bc2) {
    const double lr = static_cast<double>(cfg_.lr);
    double m = static_cast<double>(st.m[j]);
    double v = static_cast<double>(st.v[j]);
    if (cfg_.lazy_moments) {
        const uint32_t last = st.last_step[j];
        const uint64_t gap = (last == 0) ? 0 : (t - static_cast<uint64_t>(last));
        if (gap > 0) {
            m *= pow_int(static_cast<double>(cfg_.beta1), gap);
            v *= pow_int(static_cast<double>(cfg_.beta2), gap);
        }
        st.last_step[j] = static_cast<uint32_t>(
            t > 0xFFFFFFFFULL ? 0xFFFFFFFFULL : t);
    }
    const double geff = static_cast<double>(g);
    m = static_cast<double>(cfg_.beta1) * m + (1.0 - cfg_.beta1) * geff;
    v = static_cast<double>(cfg_.beta2) * v + (1.0 - cfg_.beta2) * geff * geff;
    st.m[j] = static_cast<float>(m);
    st.v[j] = static_cast<float>(v);
    const double mhat = m / bc1;
    const double vhat = v / bc2;
    const double denom = std::sqrt(std::max(vhat, 0.0)) + static_cast<double>(cfg_.eps);
    p.values[j] = static_cast<float>(static_cast<double>(p.values[j]) - lr * mhat / denom);
}

void SparseAdamWOptimizer::step(std::vector<Parameter>& params) {
    static const std::vector<SparseGradient> empty;
    step(params, empty);
}

void SparseAdamWOptimizer::step(std::vector<Parameter>& params,
                                const std::vector<SparseGradient>& sparse_grads) {
    std::string err;
    if (!validate_sparse_adamw_config(cfg_, &err)) {
        throw std::invalid_argument(err);
    }
    if (sparse_grads.size() > params.size()) {
        throw std::invalid_argument("sparse-adamw: more sparse gradients than parameters");
    }
    for (std::size_t i = 0; i < params.size(); ++i) {
        Parameter& p = params[i];
        if (p.grad.size() != p.values.size()) {
            throw std::invalid_argument("sparse-adamw: gradient size mismatch");
        }
        if (i < sparse_grads.size() && !sparse_grads[i].empty()) {
            validate_sparse_gradient(sparse_grads[i], p.values.size());
        }
    }
    ensure_state(params);

    stats_ = SparseAdamWStats{};
    stats_.step = step_count_ + 1;

    // Clip dense gradients only (sparse gradients are caller-scaled).
    bool has_dense = false;
    for (std::size_t i = 0; i < params.size(); ++i) {
        const bool is_sparse = (i < sparse_grads.size() && !sparse_grads[i].empty());
        if (!is_sparse && !params[i].grad.empty()) {
            has_dense = true;
            break;
        }
    }
    if (has_dense) {
        // Sanitize non-finite dense values and count them.
        for (std::size_t i = 0; i < params.size(); ++i) {
            const bool is_sparse = (i < sparse_grads.size() && !sparse_grads[i].empty());
            if (is_sparse) {
                continue;
            }
            for (float& g : params[i].grad) {
                if (!is_finite_f(g)) {
                    ++stats_.nonfinite_dropped;
                    g = 0.0f;
                }
            }
        }
        if (cfg_.clip.max_value > 0.0f) {
            bool clipped = false;
            for (std::size_t i = 0; i < params.size(); ++i) {
                const bool is_sparse = (i < sparse_grads.size() && !sparse_grads[i].empty());
                if (is_sparse) {
                    continue;
                }
                bool local = false;
                clip_values(params[i].grad.data(), params[i].grad.size(), cfg_.clip.max_value,
                            &local);
                clipped = clipped || local;
            }
            stats_.clipped = stats_.clipped || clipped;
        }
        // Stable scaled global norm accumulation over dense grads only.
        double scale = 0.0;
        double ssq = 1.0;
        bool any = false;
        for (std::size_t i = 0; i < params.size(); ++i) {
            const bool is_sparse = (i < sparse_grads.size() && !sparse_grads[i].empty());
            if (is_sparse) {
                continue;
            }
            for (float g : params[i].grad) {
                const double a = std::fabs(static_cast<double>(g));
                if (!is_finite_d(a) || a == 0.0) {
                    continue;
                }
                any = true;
                if (scale < a) {
                    const double r = scale / a;
                    ssq = 1.0 + ssq * r * r;
                    scale = a;
                } else {
                    const double r = a / scale;
                    ssq += r * r;
                }
            }
        }
        stats_.dense_grad_norm = any ? scale * std::sqrt(ssq) : 0.0;
        double norm_scale = 1.0;
        if (cfg_.clip.max_global_norm > 0.0f &&
            stats_.dense_grad_norm > static_cast<double>(cfg_.clip.max_global_norm) &&
            stats_.dense_grad_norm > 0.0) {
            norm_scale = static_cast<double>(cfg_.clip.max_global_norm) / stats_.dense_grad_norm;
            stats_.clipped = true;
        }
        // Adaptive clipping is not applied here (unit-wise dense pass); keep it
        // documented as unsupported for sparse mixtures.
        if (norm_scale < 1.0) {
            for (std::size_t i = 0; i < params.size(); ++i) {
                const bool is_sparse = (i < sparse_grads.size() && !sparse_grads[i].empty());
                if (is_sparse) {
                    continue;
                }
                for (float& g : params[i].grad) {
                    g = static_cast<float>(static_cast<double>(g) * norm_scale);
                }
            }
        }
    } else if (cfg_.clip.max_value > 0.0f) {
        // still clamp dense grad buffers if any exist (none touched above)
    }

    const uint64_t t = step_count_ + 1;
    const double bc1 = 1.0 - pow_int(static_cast<double>(cfg_.beta1), t);
    const double bc2 = 1.0 - pow_int(static_cast<double>(cfg_.beta2), t);
    for (std::size_t i = 0; i < params.size(); ++i) {
        Parameter& p = params[i];
        SparseAdamWParamState& st = state_[i];
        const bool is_sparse = (i < sparse_grads.size() && !sparse_grads[i].empty());
        if (!is_sparse) {
            for (std::size_t j = 0; j < p.values.size(); ++j) {
                update_dense_element(p, st, j, t, bc1, bc2);
            }
            stats_.dense_updated += static_cast<uint64_t>(p.values.size());
        } else {
            const SparseGradient sg =
                coalesce_sparse_gradient(sparse_grads[i], &stats_.nonfinite_dropped);
            // Decoupled weight decay over the whole tensor (consistent with
            // dense AdamW behaviour), then sparse moment update.
            if (cfg_.decoupled_weight_decay && cfg_.weight_decay != 0.0f) {
                const double decay = static_cast<double>(cfg_.lr) *
                                     static_cast<double>(cfg_.weight_decay);
                for (float& val : p.values) {
                    val = static_cast<float>(static_cast<double>(val) * (1.0 - decay));
                }
            }
            for (std::size_t k = 0; k < sg.indices.size(); ++k) {
                const std::size_t j = static_cast<std::size_t>(sg.indices[k]);
                float g = sg.values[k];
                if (!cfg_.decoupled_weight_decay && cfg_.weight_decay != 0.0f) {
                    // L2 weight decay enters the gradient; for sparse tensors
                    // this applies to touched entries only (documented limitation).
                    g = static_cast<float>(
                        static_cast<double>(g) +
                        static_cast<double>(cfg_.weight_decay) *
                            static_cast<double>(p.values[j]));
                }
                update_sparse_element(p, st, j, g, t, bc1, bc2);
            }
            stats_.sparse_touched += static_cast<uint64_t>(sg.indices.size());
        }
    }
    step_count_ = t;
    stats_.step = t;
}

bool SparseAdamWOptimizer::restore_state(const std::vector<SparseAdamWParamState>& states,
                                         std::string* error) {
    for (const SparseAdamWParamState& st : states) {
        if (st.m.size() != 0 && st.m.size() != st.size) {
            if (error) {
                *error = "sparse-adamw: m buffer size mismatch";
            }
            return false;
        }
        if (st.v.size() != 0 && st.v.size() != st.size) {
            if (error) {
                *error = "sparse-adamw: v buffer size mismatch";
            }
            return false;
        }
        if (!st.last_step.empty() && st.last_step.size() != st.size) {
            if (error) {
                *error = "sparse-adamw: last_step buffer size mismatch";
            }
            return false;
        }
        if (cfg_.lazy_moments && st.last_step.size() != st.size) {
            if (error) {
                *error = "sparse-adamw: last_step buffer required for lazy moments";
            }
            return false;
        }
        for (float x : st.m) {
            if (!is_finite_f(x)) {
                if (error) {
                    *error = "sparse-adamw: non-finite m value";
                }
                return false;
            }
        }
        for (float x : st.v) {
            if (!is_finite_f(x) || x < 0.0f) {
                if (error) {
                    *error = "sparse-adamw: invalid v value";
                }
                return false;
            }
        }
    }
    state_ = states;
    if (error) {
        error->clear();
    }
    return true;
}

}  // namespace qwan::train::optim
