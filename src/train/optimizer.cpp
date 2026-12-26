#include "optimizer.hpp"

#include <cmath>
#include <limits>
#include <stdexcept>
#include <utility>

namespace qwan::train {

namespace {

bool is_finite(float v) {
    return std::isfinite(static_cast<double>(v)) != 0;
}

}  // namespace

bool validate_optimizer_config(const OptimizerConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };

    if (cfg.type != OptimizerType::SGD && cfg.type != OptimizerType::Adam &&
        cfg.type != OptimizerType::AdamW) {
        return fail("optimizer: unknown optimizer type");
    }
    if (!is_finite(cfg.lr) || cfg.lr < 0.0f) {
        return fail("optimizer: lr must be finite and >= 0");
    }
    if (!is_finite(cfg.momentum) || cfg.momentum < 0.0f || cfg.momentum >= 1.0f) {
        return fail("optimizer: momentum must be in [0, 1)");
    }
    if (cfg.nesterov && cfg.momentum <= 0.0f) {
        return fail("optimizer: nesterov requires momentum > 0");
    }
    if (!is_finite(cfg.weight_decay) || cfg.weight_decay < 0.0f) {
        return fail("optimizer: weight_decay must be finite and >= 0");
    }
    if (!is_finite(cfg.beta1) || cfg.beta1 < 0.0f || cfg.beta1 >= 1.0f) {
        return fail("optimizer: beta1 must be in [0, 1)");
    }
    if (!is_finite(cfg.beta2) || cfg.beta2 < 0.0f || cfg.beta2 >= 1.0f) {
        return fail("optimizer: beta2 must be in [0, 1)");
    }
    if (!is_finite(cfg.eps) || cfg.eps <= 0.0f) {
        return fail("optimizer: eps must be finite and > 0");
    }
    if (!is_finite(cfg.max_grad_norm) || cfg.max_grad_norm < 0.0f) {
        return fail("optimizer: max_grad_norm must be finite and >= 0");
    }
    if (!is_finite(cfg.max_grad_value) || cfg.max_grad_value < 0.0f) {
        return fail("optimizer: max_grad_value must be finite and >= 0");
    }
    if (error) {
        error->clear();
    }
    return true;
}

Optimizer::Optimizer(OptimizerConfig config) : cfg_(config) {
    std::string err;
    if (!validate_optimizer_config(cfg_, &err)) {
        throw std::invalid_argument(err);
    }
}

void Optimizer::set_config(const OptimizerConfig& cfg) {
    std::string err;
    if (!validate_optimizer_config(cfg, &err)) {
        throw std::invalid_argument(err);
    }
    cfg_ = cfg;
}

void Optimizer::set_lr(float lr) {
    if (!is_finite(lr) || lr < 0.0f) {
        throw std::invalid_argument("optimizer: lr must be finite and >= 0");
    }
    cfg_.lr = lr;
}

void Optimizer::set_step_count(uint64_t step) { step_count_ = step; }

void Optimizer::reset_state() { reset_state(true); }

void Optimizer::reset_state(bool reset_step_counter) {
    state_.clear();
    if (reset_step_counter) {
        step_count_ = 0;
    }
}

void Optimizer::validate_sparse(const SparseGradient& sg, std::size_t n) {
    if (sg.indices.size() != sg.values.size()) {
        throw std::invalid_argument("optimizer: sparse gradient index/value size mismatch");
    }
    for (std::size_t k = 0; k < sg.indices.size(); ++k) {
        if (static_cast<std::size_t>(sg.indices[k]) >= n) {
            throw std::out_of_range("optimizer: sparse gradient index out of range");
        }
        if (!is_finite(sg.values[k])) {
            throw std::invalid_argument("optimizer: non-finite sparse gradient value");
        }
    }
}

void Optimizer::ensure_state(const std::vector<Parameter>& params) {
    const std::size_t nparams = params.size();
    const bool sgd = (cfg_.type == OptimizerType::SGD);
    const bool want_m = sgd ? (cfg_.momentum != 0.0f) : true;
    const bool want_v = !sgd;

    if (state_.size() != nparams) {
        state_.resize(nparams);
    }
    for (std::size_t i = 0; i < nparams; ++i) {
        const Parameter& p = params[i];
        const std::size_t n = p.values.size();
        OptimizerParamState& st = state_[i];
        const bool match = (st.size == n) && (st.name == p.name);
        if (!match) {
            st.name = p.name;
            st.size = n;
            st.m.assign(want_m ? n : 0, 0.0f);
            st.v.assign(want_v ? n : 0, 0.0f);
            continue;
        }
        if (want_m) {
            if (st.m.size() != n) {
                st.m.assign(n, 0.0f);
            }
        } else if (!st.m.empty()) {
            st.m.clear();
        }
        if (want_v) {
            if (st.v.size() != n) {
                st.v.assign(n, 0.0f);
            }
        } else if (!st.v.empty()) {
            st.v.clear();
        }
    }
}

void Optimizer::update_element(float& p, float* m, float* v, float g, double bc1, double bc2,
                               bool apply_decoupled_decay) const {
    const bool decoupled =
        (cfg_.type == OptimizerType::AdamW) || cfg_.decouple_weight_decay;

    if (decoupled && apply_decoupled_decay && cfg_.weight_decay != 0.0f) {
        p -= cfg_.lr * cfg_.weight_decay * p;
    }

    float geff = g;
    if (!decoupled && cfg_.weight_decay != 0.0f) {
        geff += cfg_.weight_decay * p;
    }

    if (cfg_.type == OptimizerType::SGD) {
        float eff = geff;
        if (m != nullptr) {
            *m = cfg_.momentum * (*m) + geff;
            eff = cfg_.nesterov ? (geff + cfg_.momentum * (*m)) : (*m);
        }
        p -= cfg_.lr * eff;
    } else {
        // Adam / AdamW. bc1 and bc2 are precomputed bias-correction factors at
        // the current global step t (never zero for finite t >= 1).
        *m = cfg_.beta1 * (*m) + (1.0f - cfg_.beta1) * geff;
        *v = cfg_.beta2 * (*v) + (1.0f - cfg_.beta2) * geff * geff;
        const double mhat = static_cast<double>(*m) / bc1;
        const double vhat = static_cast<double>(*v) / bc2;
        const double denom = std::sqrt(vhat) + static_cast<double>(cfg_.eps);
        p -= static_cast<float>(static_cast<double>(cfg_.lr) * mhat / denom);
    }
}

double Optimizer::clip_gradients(std::vector<Parameter>& params, float max_grad_norm,
                                 float max_grad_value) {
    if (!is_finite(max_grad_norm) || max_grad_norm < 0.0f ||
        !is_finite(max_grad_value) || max_grad_value < 0.0f) {
        throw std::invalid_argument("optimizer: invalid gradient clipping bound");
    }
    for (Parameter& p : params) {
        if (p.grad.size() != p.values.size()) {
            throw std::invalid_argument("optimizer: gradient size does not match parameter size");
        }
    }
    if (max_grad_value > 0.0f) {
        for (Parameter& p : params) {
            for (float& g : p.grad) {
                if (g > max_grad_value) {
                    g = max_grad_value;
                } else if (g < -max_grad_value) {
                    g = -max_grad_value;
                }
            }
        }
    }
    double sum_sq = 0.0;
    for (const Parameter& p : params) {
        for (float g : p.grad) {
            const double gd = static_cast<double>(g);
            sum_sq += gd * gd;
        }
    }
    const double norm = std::sqrt(sum_sq);
    if (max_grad_norm > 0.0f && norm > static_cast<double>(max_grad_norm) && norm > 0.0) {
        const double scale = static_cast<double>(max_grad_norm) / norm;
        for (Parameter& p : params) {
            for (float& g : p.grad) {
                g = static_cast<float>(static_cast<double>(g) * scale);
            }
        }
    }
    return norm;
}

void Optimizer::step(std::vector<Parameter>& params) {
    std::string err;
    if (!validate_optimizer_config(cfg_, &err)) {
        throw std::invalid_argument(err);
    }
    for (const Parameter& p : params) {
        if (p.grad.size() != p.values.size()) {
            throw std::invalid_argument("optimizer: gradient size does not match parameter size");
        }
    }
    ensure_state(params);
    clip_gradients(params, cfg_.max_grad_norm, cfg_.max_grad_value);

    const uint64_t t = step_count_ + 1;
    double bc1 = 1.0;
    double bc2 = 1.0;
    if (cfg_.type != OptimizerType::SGD) {
        bc1 = 1.0 - std::pow(static_cast<double>(cfg_.beta1), static_cast<double>(t));
        bc2 = 1.0 - std::pow(static_cast<double>(cfg_.beta2), static_cast<double>(t));
    }
    const bool sgd = (cfg_.type == OptimizerType::SGD);
    for (std::size_t i = 0; i < params.size(); ++i) {
        Parameter& p = params[i];
        OptimizerParamState& st = state_[i];
        if (sgd) {
            float* m = (cfg_.momentum != 0.0f) ? st.m.data() : nullptr;
            float* v = nullptr;
            for (std::size_t j = 0; j < p.values.size(); ++j) {
                update_element(p.values[j], m ? &m[j] : nullptr, v, p.grad[j], bc1, bc2, true);
            }
        } else {
            for (std::size_t j = 0; j < p.values.size(); ++j) {
                update_element(p.values[j], &st.m[j], &st.v[j], p.grad[j], bc1, bc2, true);
            }
        }
    }
    step_count_ = t;
}

void Optimizer::step(std::vector<Parameter>& params,
                     const std::vector<SparseGradient>& sparse_grads) {
    std::string err;
    if (!validate_optimizer_config(cfg_, &err)) {
        throw std::invalid_argument(err);
    }
    if (sparse_grads.size() > params.size()) {
        throw std::invalid_argument("optimizer: more sparse gradients than parameters");
    }
    for (std::size_t i = 0; i < params.size(); ++i) {
        Parameter& p = params[i];
        if (p.grad.size() != p.values.size()) {
            throw std::invalid_argument("optimizer: gradient size does not match parameter size");
        }
        if (i < sparse_grads.size() && !sparse_grads[i].empty()) {
            validate_sparse(sparse_grads[i], p.values.size());
        }
    }
    ensure_state(params);
    clip_gradients(params, cfg_.max_grad_norm, cfg_.max_grad_value);

    const uint64_t t = step_count_ + 1;
    double bc1 = 1.0;
    double bc2 = 1.0;
    if (cfg_.type != OptimizerType::SGD) {
        bc1 = 1.0 - std::pow(static_cast<double>(cfg_.beta1), static_cast<double>(t));
        bc2 = 1.0 - std::pow(static_cast<double>(cfg_.beta2), static_cast<double>(t));
    }
    const bool decoupled =
        (cfg_.type == OptimizerType::AdamW) || cfg_.decouple_weight_decay;
    const bool sgd = (cfg_.type == OptimizerType::SGD);
    for (std::size_t i = 0; i < params.size(); ++i) {
        Parameter& p = params[i];
        OptimizerParamState& st = state_[i];
        const SparseGradient* sg =
            (i < sparse_grads.size() && !sparse_grads[i].empty()) ? &sparse_grads[i] : nullptr;
        if (sg == nullptr) {
            if (sgd) {
                float* m = (cfg_.momentum != 0.0f) ? st.m.data() : nullptr;
                for (std::size_t j = 0; j < p.values.size(); ++j) {
                    update_element(p.values[j], m ? &m[j] : nullptr, nullptr, p.grad[j], bc1,
                                   bc2, true);
                }
            } else {
                for (std::size_t j = 0; j < p.values.size(); ++j) {
                    update_element(p.values[j], &st.m[j], &st.v[j], p.grad[j], bc1, bc2, true);
                }
            }
            continue;
        }
        // Decoupled weight decay applies to every element of the parameter,
        // including elements not present in the sparse gradient.
        if (decoupled && cfg_.weight_decay != 0.0f) {
            const float decay = cfg_.lr * cfg_.weight_decay;
            for (float& val : p.values) {
                val -= decay * val;
            }
        }
        for (std::size_t k = 0; k < sg->indices.size(); ++k) {
            const std::size_t idx = static_cast<std::size_t>(sg->indices[k]);
            const float g = sg->values[k];
            if (sgd) {
                float* m = (cfg_.momentum != 0.0f) ? st.m.data() : nullptr;
                update_element(p.values[idx], m ? &m[idx] : nullptr, nullptr, g, bc1, bc2, false);
            } else {
                update_element(p.values[idx], &st.m[idx], &st.v[idx], g, bc1, bc2, false);
            }
        }
    }
    step_count_ = t;
}

bool Optimizer::restore_state(const std::vector<OptimizerParamState>& in_states,
                              std::string* error) {
    for (const OptimizerParamState& st : in_states) {
        if (st.m.size() != 0 && st.m.size() != st.size) {
            if (error) {
                *error = "optimizer state: m buffer size mismatch";
            }
            return false;
        }
        if (st.v.size() != 0 && st.v.size() != st.size) {
            if (error) {
                *error = "optimizer state: v buffer size mismatch";
            }
            return false;
        }
        for (float x : st.m) {
            if (!is_finite(x)) {
                if (error) {
                    *error = "optimizer state: non-finite moment value";
                }
                return false;
            }
        }
        for (float x : st.v) {
            if (!is_finite(x) || x < 0.0f) {
                if (error) {
                    *error = "optimizer state: invalid second moment value";
                }
                return false;
            }
        }
    }
    state_ = in_states;
    if (error) {
        error->clear();
    }
    return true;
}

}  // namespace qwan::train
