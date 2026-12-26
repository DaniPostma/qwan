#include "adam_variants.hpp"
#include "clipping.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace qwan::train::optim {

namespace {

uint64_t adafactor_blocks(std::size_t n, uint32_t block_size) {
    if (block_size == 0) {
        return 0;
    }
    return (static_cast<uint64_t>(n) + block_size - 1) / block_size;
}

}  // namespace

bool validate_adam_variant_config(const AdamVariantConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    switch (cfg.variant) {
        case OptimizerVariant::AdamW:
        case OptimizerVariant::CautiousAdamW:
        case OptimizerVariant::Lion:
        case OptimizerVariant::AdafactorLite:
            break;
        default:
            return fail("adam-variant: unknown optimizer variant");
    }
    if (!is_finite_f(cfg.lr) || cfg.lr < 0.0f) {
        return fail("adam-variant: lr must be finite and >= 0");
    }
    if (!is_finite_f(cfg.beta1) || cfg.beta1 < 0.0f || cfg.beta1 >= 1.0f) {
        return fail("adam-variant: beta1 must be in [0, 1)");
    }
    if (!is_finite_f(cfg.beta2) || cfg.beta2 < 0.0f || cfg.beta2 >= 1.0f) {
        return fail("adam-variant: beta2 must be in [0, 1)");
    }
    if (!is_finite_f(cfg.eps) || cfg.eps <= 0.0f) {
        return fail("adam-variant: eps must be finite and > 0");
    }
    if (!is_finite_f(cfg.weight_decay) || cfg.weight_decay < 0.0f) {
        return fail("adam-variant: weight_decay must be finite and >= 0");
    }
    if (cfg.variant == OptimizerVariant::CautiousAdamW) {
        if (!is_finite_f(cfg.cautious_min_mask_mean) || cfg.cautious_min_mask_mean <= 0.0f ||
            cfg.cautious_min_mask_mean > 1.0f) {
            return fail("adam-variant: cautious_min_mask_mean must be in (0, 1]");
        }
    }
    if (cfg.variant == OptimizerVariant::AdafactorLite) {
        if (cfg.adafactor_mode != SecondMomentMode::Diagonal &&
            cfg.adafactor_mode != SecondMomentMode::Block &&
            cfg.adafactor_mode != SecondMomentMode::Factored2D) {
            return fail("adam-variant: unknown adafactor second-moment mode");
        }
        if (cfg.adafactor_mode == SecondMomentMode::Block && cfg.block_size == 0) {
            return fail("adam-variant: block_size must be >= 1");
        }
        if (!is_finite_f(cfg.adafactor_clip_threshold) || cfg.adafactor_clip_threshold < 0.0f) {
            return fail("adam-variant: adafactor_clip_threshold must be finite and >= 0");
        }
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

AdamVariantOptimizer::AdamVariantOptimizer(AdamVariantConfig cfg) : cfg_(cfg) {
    std::string err;
    if (!validate_adam_variant_config(cfg_, &err)) {
        throw std::invalid_argument(err);
    }
}

void AdamVariantOptimizer::set_config(const AdamVariantConfig& cfg) {
    std::string err;
    if (!validate_adam_variant_config(cfg, &err)) {
        throw std::invalid_argument(err);
    }
    cfg_ = cfg;
}

void AdamVariantOptimizer::set_lr(float lr) {
    if (!is_finite_f(lr) || lr < 0.0f) {
        throw std::invalid_argument("adam-variant: lr must be finite and >= 0");
    }
    cfg_.lr = lr;
}

void AdamVariantOptimizer::set_step_count(uint64_t step) { step_count_ = step; }

void AdamVariantOptimizer::reset_state() {
    state_.clear();
    step_count_ = 0;
    stats_ = OptimizerStats{};
}

void AdamVariantOptimizer::ensure_state(const std::vector<Parameter>& params) {
    if (state_.size() != params.size()) {
        state_.resize(params.size());
    }
    for (std::size_t i = 0; i < params.size(); ++i) {
        const Parameter& p = params[i];
        const std::size_t n = p.values.size();
        VariantParamState& st = state_[i];
        bool need_reset = (st.name != p.name || st.size != n);
        if (!need_reset) {
            switch (cfg_.variant) {
                case OptimizerVariant::AdamW:
                case OptimizerVariant::CautiousAdamW:
                    need_reset = (st.m.size() != n || st.v.size() != n);
                    break;
                case OptimizerVariant::Lion:
                    need_reset = (st.m.size() != n);
                    break;
                case OptimizerVariant::AdafactorLite: {
                    if (cfg_.adafactor_use_momentum && st.m.size() != n) {
                        need_reset = true;
                    }
                    if (cfg_.adafactor_mode == SecondMomentMode::Diagonal && st.v.size() != n) {
                        need_reset = true;
                    }
                    if (cfg_.adafactor_mode == SecondMomentMode::Block) {
                        const uint64_t nb = adafactor_blocks(n, cfg_.block_size);
                        if (st.v.size() != nb || st.block_size != cfg_.block_size) {
                            need_reset = true;
                        }
                    }
                    if (cfg_.adafactor_mode == SecondMomentMode::Factored2D) {
                        uint64_t rows = 0;
                        uint64_t cols = 0;
                        if (i < cfg_.shapes.size()) {
                            rows = cfg_.shapes[i].first;
                            cols = cfg_.shapes[i].second;
                        }
                        const bool valid =
                            rows > 0 && cols > 0 && rows * cols == n && n > 0;
                        if (valid) {
                            if (st.rows != rows || st.cols != cols ||
                                st.row.size() != rows || st.col.size() != cols) {
                                need_reset = true;
                            }
                        } else {
                            const uint64_t nb = adafactor_blocks(n, cfg_.block_size);
                            if (st.rows != 0 || st.cols != 0 || st.v.size() != nb ||
                                st.block_size != cfg_.block_size) {
                                need_reset = true;
                            }
                        }
                    }
                    break;
                }
            }
        }
        if (!need_reset) {
            continue;
        }
        st = VariantParamState{};
        st.name = p.name;
        st.size = static_cast<uint64_t>(n);
        switch (cfg_.variant) {
            case OptimizerVariant::AdamW:
            case OptimizerVariant::CautiousAdamW:
                st.m.assign(n, 0.0f);
                st.v.assign(n, 0.0f);
                break;
            case OptimizerVariant::Lion:
                st.m.assign(n, 0.0f);
                break;
            case OptimizerVariant::AdafactorLite: {
                if (cfg_.adafactor_use_momentum) {
                    st.m.assign(n, 0.0f);
                }
                st.block_size = cfg_.block_size;
                if (cfg_.adafactor_mode == SecondMomentMode::Diagonal) {
                    st.v.assign(n, 0.0f);
                } else if (cfg_.adafactor_mode == SecondMomentMode::Block) {
                    st.v.assign(static_cast<std::size_t>(adafactor_blocks(n, cfg_.block_size)),
                                0.0f);
                } else {
                    // Factored2D: use shape hint when valid; otherwise fall back
                    // to block statistics.
                    uint64_t rows = 0;
                    uint64_t cols = 0;
                    if (i < cfg_.shapes.size()) {
                        rows = cfg_.shapes[i].first;
                        cols = cfg_.shapes[i].second;
                    }
                    if (rows > 0 && cols > 0 && rows * cols == n && n > 0) {
                        st.rows = rows;
                        st.cols = cols;
                        st.row.assign(static_cast<std::size_t>(rows), 0.0f);
                        st.col.assign(static_cast<std::size_t>(cols), 0.0f);
                    } else {
                        st.block_size = cfg_.block_size;
                        st.v.assign(static_cast<std::size_t>(adafactor_blocks(n, cfg_.block_size)),
                                    0.0f);
                    }
                }
                break;
            }
        }
    }
}

void AdamVariantOptimizer::step_adam(Parameter& p, VariantParamState& st, bool cautious,
                                     uint64_t t) {
    const std::size_t n = p.values.size();
    scratch_.resize(n);
    const double lr = static_cast<double>(cfg_.lr);
    const double wd = static_cast<double>(cfg_.weight_decay);
    const double b1 = static_cast<double>(cfg_.beta1);
    const double b2 = static_cast<double>(cfg_.beta2);
    const double bc1 = 1.0 - pow_int(b1, t);
    const double bc2 = 1.0 - pow_int(b2, t);
    const double eps = static_cast<double>(cfg_.eps);

    double mask_sum = 0.0;
    for (std::size_t j = 0; j < n; ++j) {
        const double g = static_cast<double>(p.grad[j]);
        const double m = b1 * static_cast<double>(st.m[j]) + (1.0 - b1) * g;
        const double v = b2 * static_cast<double>(st.v[j]) + (1.0 - b2) * g * g;
        st.m[j] = static_cast<float>(m);
        st.v[j] = static_cast<float>(v);
        const double mhat = m / bc1;
        const double vhat = std::max(v / bc2, 0.0);
        const double u = mhat / (std::sqrt(vhat) + eps);
        if (cautious) {
            const bool agree = (u * g) > 0.0;
            if (agree) {
                scratch_[j] = static_cast<float>(u);
                mask_sum += 1.0;
            } else {
                scratch_[j] = 0.0f;
            }
        } else {
            scratch_[j] = static_cast<float>(u);
        }
    }
    double mask_scale = 1.0;
    if (cautious && cfg_.cautious_normalize && n > 0) {
        const double mean_mask = mask_sum / static_cast<double>(n);
        mask_scale = 1.0 / std::max(mean_mask, static_cast<double>(cfg_.cautious_min_mask_mean));
    }
    double update_sq = 0.0;
    for (std::size_t j = 0; j < n; ++j) {
        double val = static_cast<double>(p.values[j]);
        if (wd != 0.0) {
            val *= (1.0 - lr * wd);
        }
        const double du = static_cast<double>(scratch_[j]) * mask_scale;
        val -= lr * du;
        p.values[j] = static_cast<float>(val);
        update_sq += du * du;
    }
    stats_.update_norm += update_sq;
}

void AdamVariantOptimizer::step_lion(Parameter& p, VariantParamState& st) {
    const std::size_t n = p.values.size();
    const double lr = static_cast<double>(cfg_.lr);
    const double wd = static_cast<double>(cfg_.weight_decay);
    const double b1 = static_cast<double>(cfg_.beta1);
    const double b2 = static_cast<double>(cfg_.beta2);
    double update_sq = 0.0;
    for (std::size_t j = 0; j < n; ++j) {
        const double g = static_cast<double>(p.grad[j]);
        double c = b1 * static_cast<double>(st.m[j]) + (1.0 - b1) * g;
        // Sign update; weight decay folded into the update as in Lion.
        const double sign_c = (c > 0.0) ? 1.0 : ((c < 0.0) ? -1.0 : 0.0);
        const double val = static_cast<double>(p.values[j]);
        const double du = sign_c + wd * val;
        p.values[j] = static_cast<float>(val - lr * du);
        update_sq += du * du;
        st.m[j] = static_cast<float>(b2 * static_cast<double>(st.m[j]) + (1.0 - b2) * g);
    }
    stats_.update_norm += update_sq;
}

void AdamVariantOptimizer::step_adafactor(Parameter& p, VariantParamState& st,
                                         std::size_t param_index) {
    (void)param_index;
    const std::size_t n = p.values.size();
    if (n == 0) {
        return;
    }
    const double lr = static_cast<double>(cfg_.lr);
    const double wd = static_cast<double>(cfg_.weight_decay);
    const double b2 = static_cast<double>(cfg_.beta2);
    const double eps = static_cast<double>(cfg_.eps);
    const uint64_t t = st.adafactor_step + 1;
    st.adafactor_step = t;
    const double bc2 = 1.0 - pow_int(b2, t);

    scratch_.assign(n, 0.0f);
    // Update second-moment statistics and form numerator (gradient or momentum).
    std::vector<float> numerator(n, 0.0f);
    for (std::size_t j = 0; j < n; ++j) {
        const double g = static_cast<double>(p.grad[j]);
        if (cfg_.adafactor_use_momentum) {
            const double b1 = static_cast<double>(cfg_.beta1);
            const double m = b1 * static_cast<double>(st.m[j]) + (1.0 - b1) * g;
            st.m[j] = static_cast<float>(m);
            numerator[j] = static_cast<float>(m);
        } else {
            numerator[j] = static_cast<float>(g);
        }
    }

    const bool factored = (st.rows > 0 && st.cols > 0 && st.row.size() == st.rows &&
                           st.col.size() == st.cols &&
                           static_cast<std::size_t>(st.rows * st.cols) == n);
    if (factored) {
        const std::size_t R = static_cast<std::size_t>(st.rows);
        const std::size_t C = static_cast<std::size_t>(st.cols);
        std::vector<double> rsum(R, 0.0);
        std::vector<double> csum(C, 0.0);
        for (std::size_t i = 0; i < R; ++i) {
            const std::size_t base = i * C;
            for (std::size_t j = 0; j < C; ++j) {
                const double g = static_cast<double>(p.grad[base + j]);
                const double sq = g * g;
                rsum[i] += sq;
                csum[j] += sq;
            }
        }
        double rmean = 0.0;
        for (std::size_t i = 0; i < R; ++i) {
            const double update = rsum[i] / static_cast<double>(C);
            const double r = b2 * static_cast<double>(st.row[i]) + (1.0 - b2) * update;
            st.row[i] = static_cast<float>(r);
            rmean += r;
        }
        for (std::size_t j = 0; j < C; ++j) {
            const double update = csum[j] / static_cast<double>(R);
            const double c = b2 * static_cast<double>(st.col[j]) + (1.0 - b2) * update;
            st.col[j] = static_cast<float>(c);
        }
        rmean = rmean / static_cast<double>(R);
        if (!(rmean > 0.0) || !is_finite_d(rmean)) {
            rmean = 1.0;
        }
        for (std::size_t i = 0; i < R; ++i) {
            const double r = static_cast<double>(st.row[i]);
            const std::size_t base = i * C;
            for (std::size_t j = 0; j < C; ++j) {
                const double c = static_cast<double>(st.col[j]);
                const double vhat = std::max(r * c / rmean, 0.0) / bc2;
                const double num = static_cast<double>(numerator[base + j]);
                scratch_[base + j] =
                    static_cast<float>(num / (std::sqrt(vhat) + eps));
            }
        }
    } else if (cfg_.adafactor_mode == SecondMomentMode::Diagonal) {
        if (st.v.size() != n) {
            st.v.assign(n, 0.0f);
        }
        for (std::size_t j = 0; j < n; ++j) {
            const double g = static_cast<double>(p.grad[j]);
            const double v = b2 * static_cast<double>(st.v[j]) + (1.0 - b2) * g * g;
            st.v[j] = static_cast<float>(v);
            const double vhat = std::max(v / bc2, 0.0);
            scratch_[j] = static_cast<float>(static_cast<double>(numerator[j]) /
                                             (std::sqrt(vhat) + eps));
        }
    } else {
        // Block-diagonal approximation: one second-moment scalar per block.
        const uint32_t bs = st.block_size ? st.block_size : cfg_.block_size;
        const std::size_t nb = static_cast<std::size_t>(adafactor_blocks(n, bs));
        if (st.v.size() != nb) {
            st.v.assign(nb, 0.0f);
        }
        for (std::size_t b = 0; b < nb; ++b) {
            const std::size_t begin = b * bs;
            const std::size_t end = std::min(n, begin + bs);
            double sq_mean = 0.0;
            for (std::size_t j = begin; j < end; ++j) {
                const double g = static_cast<double>(p.grad[j]);
                sq_mean += g * g;
            }
            sq_mean /= static_cast<double>(std::max<std::size_t>(1, end - begin));
            const double v = b2 * static_cast<double>(st.v[b]) + (1.0 - b2) * sq_mean;
            st.v[b] = static_cast<float>(v);
            const double vhat = std::max(v / bc2, 0.0);
            const double denom = std::sqrt(vhat) + eps;
            for (std::size_t j = begin; j < end; ++j) {
                scratch_[j] = static_cast<float>(static_cast<double>(numerator[j]) / denom);
            }
        }
    }

    // Adafactor update clipping by RMS.
    if (cfg_.adafactor_clip_threshold > 0.0f) {
        double ssq = 0.0;
        for (float u : scratch_) {
            ssq += static_cast<double>(u) * static_cast<double>(u);
        }
        const double rms = std::sqrt(ssq / static_cast<double>(n));
        const double limit = static_cast<double>(cfg_.adafactor_clip_threshold);
        if (rms > limit && rms > 0.0) {
            const double s = limit / rms;
            for (float& u : scratch_) {
                u = static_cast<float>(static_cast<double>(u) * s);
            }
        }
    }

    double update_sq = 0.0;
    for (std::size_t j = 0; j < n; ++j) {
        double val = static_cast<double>(p.values[j]);
        if (wd != 0.0) {
            val *= (1.0 - lr * wd);
        }
        const double du = static_cast<double>(scratch_[j]);
        p.values[j] = static_cast<float>(val - lr * du);
        update_sq += du * du;
    }
    stats_.update_norm += update_sq;
}

void AdamVariantOptimizer::step(std::vector<Parameter>& params) {
    std::string err;
    if (!validate_adam_variant_config(cfg_, &err)) {
        throw std::invalid_argument(err);
    }
    for (const Parameter& p : params) {
        if (p.grad.size() != p.values.size()) {
            throw std::invalid_argument("adam-variant: gradient size mismatch");
        }
    }
    ensure_state(params);
    stats_ = OptimizerStats{};
    stats_.step = step_count_ + 1;

    ClipResult clip_res;
    if (!clip_gradients(params, cfg_.clip, &clip_res)) {
        // reject_nonfinite requested and non-finite gradients found.
        stats_.nonfinite_grads = clip_res.nonfinite_count;
        stats_.skipped_steps = 1;
        stats_.step_applied = false;
        return;
    }
    stats_.nonfinite_grads = clip_res.nonfinite_count;
    stats_.grad_norm = clip_res.pre_norm;
    stats_.clipped = clip_res.clipped_by_value || clip_res.clipped_by_norm ||
                     clip_res.clipped_by_adaptive;

    const uint64_t t = step_count_ + 1;
    for (std::size_t i = 0; i < params.size(); ++i) {
        Parameter& p = params[i];
        VariantParamState& st = state_[i];
        switch (cfg_.variant) {
            case OptimizerVariant::AdamW:
                step_adam(p, st, false, t);
                break;
            case OptimizerVariant::CautiousAdamW:
                step_adam(p, st, true, t);
                break;
            case OptimizerVariant::Lion:
                step_lion(p, st);
                break;
            case OptimizerVariant::AdafactorLite:
                step_adafactor(p, st, i);
                break;
        }
    }
    stats_.update_norm = std::sqrt(stats_.update_norm);
    step_count_ = t;
    stats_.step = t;
    stats_.step_applied = true;
}

bool AdamVariantOptimizer::restore_state(const std::vector<VariantParamState>& states,
                                         std::string* error) {
    auto check_values = [&](const std::vector<float>& buf, const char* what) {
        for (float x : buf) {
            if (!is_finite_f(x)) {
                if (error) {
                    *error = std::string("adam-variant: non-finite ") + what + " value";
                }
                return false;
            }
        }
        return true;
    };
    for (const VariantParamState& st : states) {
        if (!check_values(st.m, "m")) {
            return false;
        }
        if (!check_values(st.v, "v")) {
            return false;
        }
        if (!check_values(st.row, "row")) {
            return false;
        }
        if (!check_values(st.col, "col")) {
            return false;
        }
        for (float x : st.v) {
            if (x < 0.0f) {
                if (error) {
                    *error = "adam-variant: negative second-moment value";
                }
                return false;
            }
        }
        for (float x : st.row) {
            if (x < 0.0f) {
                if (error) {
                    *error = "adam-variant: invalid row factor";
                }
                return false;
            }
        }
        for (float x : st.col) {
            if (x < 0.0f) {
                if (error) {
                    *error = "adam-variant: invalid col factor";
                }
                return false;
            }
        }
        const std::size_t n = static_cast<std::size_t>(st.size);
        if (cfg_.variant == OptimizerVariant::AdafactorLite) {
            if (!st.m.empty() && st.m.size() != n) {
                if (error) {
                    *error = "adam-variant: m buffer size mismatch";
                }
                return false;
            }
            // v may be diagonal (n), block (< n) or empty (factored 2D).
            if (!st.v.empty() && st.v.size() > n) {
                if (error) {
                    *error = "adam-variant: v buffer size mismatch";
                }
                return false;
            }
            if (!st.row.empty() && st.rows != 0 && st.row.size() != st.rows) {
                if (error) {
                    *error = "adam-variant: row factor size mismatch";
                }
                return false;
            }
            if (!st.col.empty() && st.cols != 0 && st.col.size() != st.cols) {
                if (error) {
                    *error = "adam-variant: col factor size mismatch";
                }
                return false;
            }
        } else {
            if (!st.m.empty() && st.m.size() != n) {
                if (error) {
                    *error = "adam-variant: m buffer size mismatch";
                }
                return false;
            }
            if (!st.v.empty() && st.v.size() != n) {
                if (error) {
                    *error = "adam-variant: v buffer size mismatch";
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

uint64_t AdamVariantOptimizer::estimated_state_bytes() const {
    // Estimate from currently tracked parameters.
    uint64_t bytes = 0;
    for (const VariantParamState& st : state_) {
        bytes += (st.m.size() + st.v.size() + st.row.size() + st.col.size()) * sizeof(float);
    }
    return bytes;
}

}  // namespace qwan::train::optim
