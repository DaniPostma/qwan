#include "second_order.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace qwan::train::optim {

namespace {

double dot(const std::vector<double>& a, const std::vector<double>& b) {
    double s = 0.0;
    const std::size_t n = std::min(a.size(), b.size());
    for (std::size_t i = 0; i < n; ++i) {
        s += a[i] * b[i];
    }
    return s;
}

bool cholesky_decompose(const std::vector<double>& a, std::size_t n, double damping,
                        std::vector<double>& l) {
    l.assign(n * n, 0.0);
    for (std::size_t i = 0; i < n; ++i) {
        for (std::size_t j = 0; j <= i; ++j) {
            double sum = a[i * n + j];
            if (i == j) {
                sum += damping;
            }
            for (std::size_t k = 0; k < j; ++k) {
                sum -= l[i * n + k] * l[j * n + k];
            }
            if (i == j) {
                if (!(sum > 0.0) || !is_finite_d(sum)) {
                    return false;
                }
                l[i * n + j] = std::sqrt(sum);
            } else {
                const double denom = l[j * n + j];
                if (!(std::fabs(denom) > 0.0)) {
                    return false;
                }
                l[i * n + j] = sum / denom;
            }
        }
    }
    return true;
}

bool cholesky_solve(const std::vector<double>& l, std::size_t n, const std::vector<double>& rhs,
                    std::vector<double>& x) {
    if (rhs.size() != n) {
        return false;
    }
    x.assign(n, 0.0);
    // Forward substitution: L y = rhs.
    for (std::size_t i = 0; i < n; ++i) {
        double sum = rhs[i];
        for (std::size_t k = 0; k < i; ++k) {
            sum -= l[i * n + k] * x[k];
        }
        const double diag = l[i * n + i];
        if (!(std::fabs(diag) > 0.0)) {
            return false;
        }
        x[i] = sum / diag;
    }
    // Back substitution: L^T x = y.
    for (std::size_t i = n; i > 0; --i) {
        const std::size_t ii = i - 1;
        double sum = x[ii];
        for (std::size_t k = ii + 1; k < n; ++k) {
            sum -= l[k * n + ii] * x[k];
        }
        const double diag = l[ii * n + ii];
        if (!(std::fabs(diag) > 0.0)) {
            return false;
        }
        x[ii] = sum / diag;
    }
    for (double v : x) {
        if (!is_finite_d(v)) {
            return false;
        }
    }
    return true;
}

bool all_finite(const std::vector<double>& v) {
    for (double x : v) {
        if (!is_finite_d(x)) {
            return false;
        }
    }
    return true;
}

}  // namespace

bool validate_cg_config(const CGConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    if (cfg.max_iters == 0) {
        return fail("cg: max_iters must be >= 1");
    }
    if (!is_finite_f(cfg.tolerance) || cfg.tolerance <= 0.0f) {
        return fail("cg: tolerance must be finite and > 0");
    }
    if (!is_finite_f(cfg.damping) || cfg.damping < 0.0f) {
        return fail("cg: damping must be finite and >= 0");
    }
    if (error) {
        error->clear();
    }
    return true;
}

bool conjugate_gradient(const HvpFunction& hvp, const std::vector<float>& b,
                        const std::vector<float>& diagonal_precond, const CGConfig& cfg,
                        CGResult* result) {
    std::string err;
    if (!validate_cg_config(cfg, &err)) {
        throw std::invalid_argument(err);
    }
    CGResult res;
    res.ok = false;
    const std::size_t n = b.size();
    res.x.assign(n, 0.0f);
    if (n == 0) {
        res.ok = true;
        res.converged = true;
        if (result) {
            *result = res;
        }
        return true;
    }
    if (!hvp) {
        if (result) {
            *result = res;
        }
        return false;
    }
    for (float v : b) {
        if (!is_finite_f(v)) {
            if (result) {
                *result = res;
            }
            return false;
        }
    }
    res.ok = true;
    const double damp = static_cast<double>(cfg.damping);
    std::vector<double> r(n), p(n), z(n), ap(n), x(n, 0.0);
    double norm_b_sq = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        r[i] = static_cast<double>(b[i]);
        norm_b_sq += r[i] * r[i];
    }
    const double norm_b = std::sqrt(norm_b_sq);
    if (!(norm_b > 0.0) || !is_finite_d(norm_b)) {
        res.ok = true;
        res.converged = true;
        res.residual_norm = 0.0;
        res.relative_residual = 0.0;
        if (result) {
            *result = res;
        }
        return true;
    }
    const bool use_diag = (diagonal_precond.size() == n);
    auto apply_precond = [&](const std::vector<double>& src, std::vector<double>& dst) {
        dst.assign(n, 0.0);
        if (use_diag) {
            for (std::size_t i = 0; i < n; ++i) {
                double m = static_cast<double>(diagonal_precond[i]);
                if (!is_finite_d(m) || m <= 0.0) {
                    m = 1.0;
                }
                double denom = m + damp;
                if (!(denom > 0.0) || !is_finite_d(denom)) {
                    denom = 1.0;
                }
                dst[i] = src[i] / denom;
            }
        } else {
            dst = src;
        }
    };
    apply_precond(r, z);
    p = z;
    double rz = dot(r, z);
    if (!(rz > 0.0) || !is_finite_d(rz)) {
        p = r;
        z = r;
        rz = dot(r, z);
        if (!(rz > 0.0)) {
            res.ok = true;
            res.residual_norm = norm_b;
            res.relative_residual = 1.0;
            if (result) {
                *result = res;
            }
            return true;
        }
    }

    double residual_norm = norm_b;
    double rel = 1.0;
    uint32_t iters = 0;
    for (uint32_t k = 0; k < cfg.max_iters; ++k) {
        std::vector<float> p_f(n);
        for (std::size_t i = 0; i < n; ++i) {
            p_f[i] = static_cast<float>(p[i]);
        }
        std::vector<float> ap_f;
        ++res.hvp_calls;
        if (!hvp(p_f, ap_f) || ap_f.size() != n) {
            res.ok = false;
            break;
        }
        for (std::size_t i = 0; i < n; ++i) {
            if (!is_finite_f(ap_f[i])) {
                res.ok = false;
                break;
            }
            ap[i] = static_cast<double>(ap_f[i]) + damp * p[i];
        }
        if (!res.ok) {
            break;
        }
        const double pAp = dot(p, ap);
        if (!(pAp > 0.0) || !is_finite_d(pAp)) {
            res.nonpositive_curvature = true;
            break;
        }
        const double alpha = rz / pAp;
        if (!is_finite_d(alpha)) {
            res.ok = false;
            break;
        }
        for (std::size_t i = 0; i < n; ++i) {
            x[i] += alpha * p[i];
            r[i] -= alpha * ap[i];
        }
        iters = k + 1;
        double rnorm_sq = 0.0;
        for (double v : r) {
            rnorm_sq += v * v;
        }
        residual_norm = std::sqrt(rnorm_sq);
        rel = residual_norm / norm_b;
        if (!is_finite_d(rel)) {
            res.ok = false;
            break;
        }
        if (rel <= static_cast<double>(cfg.tolerance)) {
            res.converged = true;
            break;
        }
        apply_precond(r, z);
        const double rz_new = dot(r, z);
        if (!(rz_new > 0.0) || !is_finite_d(rz_new)) {
            break;
        }
        const double beta = rz_new / rz;
        if (!is_finite_d(beta)) {
            res.ok = false;
            break;
        }
        for (std::size_t i = 0; i < n; ++i) {
            p[i] = z[i] + beta * p[i];
        }
        rz = rz_new;
    }
    if (res.ok) {
        if (all_finite(x)) {
            for (std::size_t i = 0; i < n; ++i) {
                res.x[i] = static_cast<float>(x[i]);
            }
        } else {
            res.ok = false;
        }
    }
    res.iterations = iters;
    res.residual_norm = residual_norm;
    res.relative_residual = rel;
    if (!res.ok) {
        // Return zero update so callers can safely fall back.
        res.x.assign(n, 0.0f);
    }
    if (result) {
        *result = res;
    }
    return res.ok;
}

HvpFunction make_finite_difference_hvp(
    const std::function<bool(const std::vector<float>&, std::vector<float>&)>& grad_fn,
    const std::vector<float>& params_flat, float epsilon, std::size_t max_elements) {
    return [grad_fn, params_flat, epsilon, max_elements](
               const std::vector<float>& direction, std::vector<float>& out) -> bool {
        if (!grad_fn) {
            return false;
        }
        const std::size_t n = params_flat.size();
        if (direction.size() != n || n == 0) {
            return false;
        }
        if (max_elements > 0 && n > max_elements) {
            return false;
        }
        if (!is_finite_f(epsilon) || epsilon <= 0.0f) {
            return false;
        }
        std::vector<float> plus(n);
        std::vector<float> minus(n);
        bool any_nonzero = false;
        for (std::size_t i = 0; i < n; ++i) {
            if (!is_finite_f(direction[i])) {
                return false;
            }
            const double step = static_cast<double>(epsilon) *
                                static_cast<double>(direction[i]);
            if (!is_finite_d(step)) {
                return false;
            }
            if (direction[i] != 0.0f) {
                any_nonzero = true;
            }
            plus[i] = static_cast<float>(static_cast<double>(params_flat[i]) + step);
            minus[i] = static_cast<float>(static_cast<double>(params_flat[i]) - step);
        }
        if (!any_nonzero) {
            out.assign(n, 0.0f);
            return true;
        }
        std::vector<float> gplus;
        std::vector<float> gminus;
        if (!grad_fn(plus, gplus) || !grad_fn(minus, gminus)) {
            return false;
        }
        if (gplus.size() != n || gminus.size() != n) {
            return false;
        }
        out.assign(n, 0.0f);
        const double inv = 1.0 / (2.0 * static_cast<double>(epsilon));
        for (std::size_t i = 0; i < n; ++i) {
            const double diff =
                static_cast<double>(gplus[i]) - static_cast<double>(gminus[i]);
            const double hv = diff * inv;
            if (!is_finite_d(hv)) {
                return false;
            }
            out[i] = static_cast<float>(hv);
        }
        return true;
    };
}

bool validate_hessian_free_config(const HessianFreeConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    if (!is_finite_f(cfg.lr) || cfg.lr < 0.0f) {
        return fail("hessian-free: lr must be finite and >= 0");
    }
    if (!is_finite_f(cfg.damping) || cfg.damping <= 0.0f) {
        return fail("hessian-free: damping must be finite and > 0");
    }
    if (!is_finite_f(cfg.min_damping) || cfg.min_damping <= 0.0f) {
        return fail("hessian-free: min_damping must be finite and > 0");
    }
    if (!is_finite_f(cfg.max_damping) || cfg.max_damping < cfg.min_damping) {
        return fail("hessian-free: max_damping must be finite and >= min_damping");
    }
    if (!is_finite_f(cfg.max_step_norm) || cfg.max_step_norm < 0.0f) {
        return fail("hessian-free: max_step_norm must be finite and >= 0");
    }
    if (cfg.cg_max_iters == 0) {
        return fail("hessian-free: cg_max_iters must be >= 1");
    }
    if (!is_finite_f(cfg.cg_tolerance) || cfg.cg_tolerance <= 0.0f) {
        return fail("hessian-free: cg_tolerance must be finite and > 0");
    }
    if (!is_finite_f(cfg.damping_inc) || cfg.damping_inc < 1.0f) {
        return fail("hessian-free: damping_inc must be finite and >= 1");
    }
    if (!is_finite_f(cfg.damping_dec) || cfg.damping_dec <= 0.0f || cfg.damping_dec > 1.0f) {
        return fail("hessian-free: damping_dec must be in (0, 1]");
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

HessianFreeOptimizer::HessianFreeOptimizer(HessianFreeConfig cfg) : cfg_(cfg) {
    std::string err;
    if (!validate_hessian_free_config(cfg_, &err)) {
        throw std::invalid_argument(err);
    }
    damping_ = clamp_f(cfg_.damping, cfg_.min_damping, cfg_.max_damping);
}

void HessianFreeOptimizer::set_config(const HessianFreeConfig& cfg) {
    std::string err;
    if (!validate_hessian_free_config(cfg, &err)) {
        throw std::invalid_argument(err);
    }
    cfg_ = cfg;
    damping_ = clamp_f(cfg_.damping, cfg_.min_damping, cfg_.max_damping);
}

void HessianFreeOptimizer::set_lr(float lr) {
    if (!is_finite_f(lr) || lr < 0.0f) {
        throw std::invalid_argument("hessian-free: lr must be finite and >= 0");
    }
    cfg_.lr = lr;
}

void HessianFreeOptimizer::set_step_count(uint64_t step) { step_count_ = step; }

void HessianFreeOptimizer::reset_state() {
    step_count_ = 0;
    damping_ = clamp_f(cfg_.damping, cfg_.min_damping, cfg_.max_damping);
    stats_ = HessianFreeStats{};
}

bool HessianFreeOptimizer::step(std::vector<Parameter>& params, const HvpFunction& hvp,
                                const std::vector<float>& diagonal_precond,
                                HessianFreeStats* stats) {
    std::string err;
    if (!validate_hessian_free_config(cfg_, &err)) {
        throw std::invalid_argument(err);
    }
    if (!validate_params(params, &err)) {
        throw std::invalid_argument(err);
    }
    HessianFreeStats out;
    out.step = step_count_ + 1;
    out.damping_used = damping_;

    ClipResult clip_res;
    if (!clip_gradients(params, cfg_.clip, &clip_res)) {
        out.grad_norm = clip_res.pre_norm;
        if (stats) {
            *stats = out;
        }
        return false;
    }
    ParameterLayout layout = make_layout(params);
    const std::size_t total = static_cast<std::size_t>(layout.total);
    if (total == 0) {
        out.step_applied = true;
        if (stats) {
            *stats = out;
        }
        return true;
    }
    if (!diagonal_precond.empty() && diagonal_precond.size() != total) {
        throw std::invalid_argument("hessian-free: diagonal preconditioner size mismatch");
    }
    std::vector<float> grad = flatten_grads(params, layout);
    const double grad_norm = l2_norm(grad);
    out.grad_norm = grad_norm;
    if (!(grad_norm > 0.0) || !is_finite_d(grad_norm)) {
        // Nothing to do on a zero gradient; do not advance the step counter.
        if (stats) {
            *stats = out;
        }
        return true;
    }
    std::vector<float> rhs(total);
    for (std::size_t i = 0; i < total; ++i) {
        rhs[i] = -grad[i];
    }
    CGConfig cg_cfg;
    cg_cfg.max_iters = cfg_.cg_max_iters;
    cg_cfg.tolerance = cfg_.cg_tolerance;
    cg_cfg.damping = damping_;
    CGResult cg;
    bool cg_ok = conjugate_gradient(hvp, rhs, diagonal_precond, cg_cfg, &cg);
    out.hvp_calls = cg.hvp_calls;
    out.cg_iterations = cg.iterations;
    out.cg_relative_residual = cg.relative_residual;
    out.converged = cg.converged;
    if (cg.nonpositive_curvature) {
        ++out.nonpositive_events;
    }

    std::vector<float> delta(total, 0.0f);
    bool fallback = false;
    if (!cg_ok || cg.nonpositive_curvature) {
        if (!cfg_.fallback_to_gradient) {
            if (cfg_.adaptive_damping) {
                damping_ =
                    clamp_f(damping_ * cfg_.damping_inc, cfg_.min_damping, cfg_.max_damping);
            }
            if (stats) {
                *stats = out;
            }
            return false;
        }
        fallback = true;
    }
    if (fallback) {
        out.used_fallback = true;
        for (std::size_t i = 0; i < total; ++i) {
            delta[i] = static_cast<float>(static_cast<double>(cfg_.lr) *
                                          static_cast<double>(rhs[i]));
        }
    } else {
        for (std::size_t i = 0; i < total; ++i) {
            delta[i] = static_cast<float>(static_cast<double>(cfg_.lr) *
                                          static_cast<double>(cg.x[i]));
        }
    }
    double step_norm = l2_norm(delta);
    if (cfg_.max_step_norm > 0.0f && step_norm > static_cast<double>(cfg_.max_step_norm) &&
        step_norm > 0.0) {
        const double s = static_cast<double>(cfg_.max_step_norm) / step_norm;
        for (float& d : delta) {
            d = static_cast<float>(static_cast<double>(d) * s);
        }
        step_norm = static_cast<double>(cfg_.max_step_norm);
    }
    for (float d : delta) {
        if (!is_finite_f(d)) {
            out.step_applied = false;
            if (stats) {
                *stats = out;
            }
            return false;
        }
    }
    // Apply update.
    for (std::size_t i = 0; i < params.size(); ++i) {
        const std::size_t off = static_cast<std::size_t>(layout.offsets[i]);
        const std::size_t n = static_cast<std::size_t>(layout.sizes[i]);
        for (std::size_t j = 0; j < n; ++j) {
            const double v = static_cast<double>(params[i].values[j]) +
                             static_cast<double>(delta[off + j]);
            if (!is_finite_d(v)) {
                out.step_applied = false;
                if (stats) {
                    *stats = out;
                }
                return false;
            }
            params[i].values[j] = static_cast<float>(v);
        }
    }
    if (fallback) {
        ++out.fallback_steps;
    }
    // Adapt damping based on CG behaviour.
    if (cfg_.adaptive_damping) {
        if (fallback || cg.nonpositive_curvature || !cg.converged) {
            damping_ = clamp_f(damping_ * cfg_.damping_inc, cfg_.min_damping, cfg_.max_damping);
        } else {
            damping_ = clamp_f(damping_ * cfg_.damping_dec, cfg_.min_damping, cfg_.max_damping);
        }
    }
    ++step_count_;
    out.step = step_count_;
    out.step_norm = step_norm;
    out.step_applied = true;
    stats_ = out;
    if (stats) {
        *stats = out;
    }
    return true;
}

bool validate_kfac_config(const KFACConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    if (cfg.mode != KFACMode::Diagonal && cfg.mode != KFACMode::Block) {
        return fail("kfac: unknown mode");
    }
    if (!is_finite_f(cfg.damping) || cfg.damping < 0.0f) {
        return fail("kfac: damping must be finite and >= 0");
    }
    if (cfg.use_ema) {
        if (!is_finite_f(cfg.ema_decay) || cfg.ema_decay <= 0.0f || cfg.ema_decay >= 1.0f) {
            return fail("kfac: ema_decay must be in (0, 1)");
        }
    }
    if (error) {
        error->clear();
    }
    return true;
}

KFACLayer::KFACLayer(const KFACConfig& cfg, std::size_t in_dim, std::size_t out_dim)
    : cfg_(cfg), in_dim_(in_dim), out_dim_(out_dim) {
    std::string err;
    if (!validate_kfac_config(cfg_, &err)) {
        throw std::invalid_argument(err);
    }
    init_storage();
}

std::size_t KFACLayer::block_size() const {
    return cfg_.block_size == 0 ? 1 : static_cast<std::size_t>(cfg_.block_size);
}

std::size_t KFACLayer::num_blocks(std::size_t dim) const {
    const std::size_t bs = block_size();
    return (dim + bs - 1) / bs;
}

std::vector<std::pair<std::size_t, std::size_t>> KFACLayer::block_ranges(
    std::size_t dim) const {
    std::vector<std::pair<std::size_t, std::size_t>> ranges;
    const std::size_t bs = block_size();
    for (std::size_t start = 0; start < dim; start += bs) {
        ranges.emplace_back(start, std::min(dim, start + bs));
    }
    return ranges;
}

void KFACLayer::init_storage() {
    a_diag_.clear();
    g_diag_.clear();
    a_blocks_.clear();
    g_blocks_.clear();
    if (cfg_.mode == KFACMode::Diagonal) {
        a_diag_.assign(in_dim_, 0.0);
        g_diag_.assign(out_dim_, 0.0);
    } else {
        const auto ar = block_ranges(in_dim_);
        a_blocks_.resize(ar.size());
        for (std::size_t i = 0; i < ar.size(); ++i) {
            const std::size_t len = ar[i].second - ar[i].first;
            a_blocks_[i].assign(len * len, 0.0);
        }
        const auto gr = block_ranges(out_dim_);
        g_blocks_.resize(gr.size());
        for (std::size_t i = 0; i < gr.size(); ++i) {
            const std::size_t len = gr[i].second - gr[i].first;
            g_blocks_[i].assign(len * len, 0.0);
        }
    }
}

void KFACLayer::reset() {
    a_count_ = 0;
    g_count_ = 0;
    has_external_factors_ = false;
    init_storage();
}

bool KFACLayer::accumulate_activations(std::size_t batch, const float* activations) {
    if (batch == 0 || activations == nullptr) {
        return false;
    }
    if (in_dim_ == 0) {
        return true;
    }
    const double decay = static_cast<double>(cfg_.ema_decay);
    const double inv_batch = 1.0 / static_cast<double>(batch);
    if (cfg_.mode == KFACMode::Diagonal) {
        std::vector<double> batch_sum(in_dim_, 0.0);
        for (std::size_t b = 0; b < batch; ++b) {
            const float* x = activations + b * in_dim_;
            for (std::size_t i = 0; i < in_dim_; ++i) {
                const double v = static_cast<double>(x[i]);
                batch_sum[i] += v * v;
            }
        }
        if (!cfg_.use_ema) {
            for (std::size_t i = 0; i < in_dim_; ++i) {
                a_diag_[i] += batch_sum[i];
            }
        } else if (a_count_ == 0) {
            for (std::size_t i = 0; i < in_dim_; ++i) {
                a_diag_[i] = batch_sum[i] * inv_batch;
            }
        } else {
            for (std::size_t i = 0; i < in_dim_; ++i) {
                const double bavg = batch_sum[i] * inv_batch;
                a_diag_[i] = decay * a_diag_[i] + (1.0 - decay) * bavg;
            }
        }
        a_count_ += batch;
        return true;
    }

    const auto ranges = block_ranges(in_dim_);
    if (ranges.size() != a_blocks_.size()) {
        return false;
    }
    std::vector<std::vector<double>> batch_blocks(ranges.size());
    for (std::size_t r = 0; r < ranges.size(); ++r) {
        const std::size_t len = ranges[r].second - ranges[r].first;
        batch_blocks[r].assign(len * len, 0.0);
    }
    for (std::size_t b = 0; b < batch; ++b) {
        const float* x = activations + b * in_dim_;
        for (std::size_t r = 0; r < ranges.size(); ++r) {
            const std::size_t r0 = ranges[r].first;
            const std::size_t len = ranges[r].second - ranges[r].first;
            double* blk = batch_blocks[r].data();
            for (std::size_t i = 0; i < len; ++i) {
                const double xi = static_cast<double>(x[r0 + i]);
                for (std::size_t j = 0; j < len; ++j) {
                    blk[i * len + j] += xi * static_cast<double>(x[r0 + j]);
                }
            }
        }
    }
    for (std::size_t r = 0; r < ranges.size(); ++r) {
        std::vector<double>& dst = a_blocks_[r];
        const std::vector<double>& src = batch_blocks[r];
        if (!cfg_.use_ema) {
            for (std::size_t k = 0; k < dst.size(); ++k) {
                dst[k] += src[k];
            }
        } else if (a_count_ == 0) {
            for (std::size_t k = 0; k < dst.size(); ++k) {
                dst[k] = src[k] * inv_batch;
            }
        } else {
            for (std::size_t k = 0; k < dst.size(); ++k) {
                dst[k] = decay * dst[k] + (1.0 - decay) * (src[k] * inv_batch);
            }
        }
    }
    a_count_ += batch;
    return true;
}

bool KFACLayer::accumulate_output_grads(std::size_t batch, const float* output_grads) {
    if (batch == 0 || output_grads == nullptr) {
        return false;
    }
    if (out_dim_ == 0) {
        return true;
    }
    const double decay = static_cast<double>(cfg_.ema_decay);
    const double inv_batch = 1.0 / static_cast<double>(batch);
    if (cfg_.mode == KFACMode::Diagonal) {
        std::vector<double> batch_sum(out_dim_, 0.0);
        for (std::size_t b = 0; b < batch; ++b) {
            const float* g = output_grads + b * out_dim_;
            for (std::size_t i = 0; i < out_dim_; ++i) {
                const double v = static_cast<double>(g[i]);
                batch_sum[i] += v * v;
            }
        }
        if (!cfg_.use_ema) {
            for (std::size_t i = 0; i < out_dim_; ++i) {
                g_diag_[i] += batch_sum[i];
            }
        } else if (g_count_ == 0) {
            for (std::size_t i = 0; i < out_dim_; ++i) {
                g_diag_[i] = batch_sum[i] * inv_batch;
            }
        } else {
            for (std::size_t i = 0; i < out_dim_; ++i) {
                const double bavg = batch_sum[i] * inv_batch;
                g_diag_[i] = decay * g_diag_[i] + (1.0 - decay) * bavg;
            }
        }
        g_count_ += batch;
        return true;
    }

    const auto ranges = block_ranges(out_dim_);
    if (ranges.size() != g_blocks_.size()) {
        return false;
    }
    std::vector<std::vector<double>> batch_blocks(ranges.size());
    for (std::size_t r = 0; r < ranges.size(); ++r) {
        const std::size_t len = ranges[r].second - ranges[r].first;
        batch_blocks[r].assign(len * len, 0.0);
    }
    for (std::size_t b = 0; b < batch; ++b) {
        const float* g = output_grads + b * out_dim_;
        for (std::size_t r = 0; r < ranges.size(); ++r) {
            const std::size_t r0 = ranges[r].first;
            const std::size_t len = ranges[r].second - ranges[r].first;
            double* blk = batch_blocks[r].data();
            for (std::size_t i = 0; i < len; ++i) {
                const double gi = static_cast<double>(g[r0 + i]);
                for (std::size_t j = 0; j < len; ++j) {
                    blk[i * len + j] += gi * static_cast<double>(g[r0 + j]);
                }
            }
        }
    }
    for (std::size_t r = 0; r < ranges.size(); ++r) {
        std::vector<double>& dst = g_blocks_[r];
        const std::vector<double>& src = batch_blocks[r];
        if (!cfg_.use_ema) {
            for (std::size_t k = 0; k < dst.size(); ++k) {
                dst[k] += src[k];
            }
        } else if (g_count_ == 0) {
            for (std::size_t k = 0; k < dst.size(); ++k) {
                dst[k] = src[k] * inv_batch;
            }
        } else {
            for (std::size_t k = 0; k < dst.size(); ++k) {
                dst[k] = decay * dst[k] + (1.0 - decay) * (src[k] * inv_batch);
            }
        }
    }
    g_count_ += batch;
    return true;
}

bool KFACLayer::accumulate(std::size_t batch, const float* activations,
                           const float* output_grads) {
    if (batch == 0 || activations == nullptr || output_grads == nullptr) {
        return false;
    }
    if (!accumulate_activations(batch, activations)) {
        return false;
    }
    if (!accumulate_output_grads(batch, output_grads)) {
        return false;
    }
    return true;
}

bool KFACLayer::set_factors(const std::vector<float>& a_cov, const std::vector<float>& g_cov) {
    if (a_cov.size() != in_dim_ * in_dim_ || g_cov.size() != out_dim_ * out_dim_) {
        return false;
    }
    for (float v : a_cov) {
        if (!is_finite_f(v)) {
            return false;
        }
    }
    for (float v : g_cov) {
        if (!is_finite_f(v)) {
            return false;
        }
    }
    init_storage();
    has_external_factors_ = true;
    if (cfg_.mode == KFACMode::Diagonal) {
        for (std::size_t i = 0; i < in_dim_; ++i) {
            a_diag_[i] = static_cast<double>(a_cov[i * in_dim_ + i]);
        }
        for (std::size_t i = 0; i < out_dim_; ++i) {
            g_diag_[i] = static_cast<double>(g_cov[i * out_dim_ + i]);
        }
    } else {
        const auto ar = block_ranges(in_dim_);
        for (std::size_t r = 0; r < ar.size(); ++r) {
            const std::size_t r0 = ar[r].first;
            const std::size_t len = ar[r].second - ar[r].first;
            std::vector<double>& dst = a_blocks_[r];
            for (std::size_t i = 0; i < len; ++i) {
                for (std::size_t j = 0; j < len; ++j) {
                    dst[i * len + j] =
                        static_cast<double>(a_cov[(r0 + i) * in_dim_ + (r0 + j)]);
                }
            }
        }
        const auto gr = block_ranges(out_dim_);
        for (std::size_t r = 0; r < gr.size(); ++r) {
            const std::size_t r0 = gr[r].first;
            const std::size_t len = gr[r].second - gr[r].first;
            std::vector<double>& dst = g_blocks_[r];
            for (std::size_t i = 0; i < len; ++i) {
                for (std::size_t j = 0; j < len; ++j) {
                    dst[i * len + j] =
                        static_cast<double>(g_cov[(r0 + i) * out_dim_ + (r0 + j)]);
                }
            }
        }
    }
    a_count_ = 1;
    g_count_ = 1;
    return true;
}

bool KFACLayer::has_factors() const {
    return (a_count_ > 0 && g_count_ > 0) || (has_external_factors_ && a_count_ > 0);
}

bool KFACLayer::precondition(const float* grad, std::size_t out_dim, std::size_t in_dim,
                             std::vector<float>& update) const {
    if (grad == nullptr || out_dim != out_dim_ || in_dim != in_dim_) {
        return false;
    }
    if (!has_factors() || in_dim_ == 0 || out_dim_ == 0) {
        return false;
    }
    const std::size_t n = out_dim_ * in_dim_;
    update.assign(n, 0.0f);
    if (cfg_.mode == KFACMode::Diagonal) {
        const double a_scale = cfg_.use_ema ? 1.0 : (a_count_ > 0 ? 1.0 / double(a_count_) : 0.0);
        const double g_scale = cfg_.use_ema ? 1.0 : (g_count_ > 0 ? 1.0 / double(g_count_) : 0.0);
        const double damp = static_cast<double>(cfg_.damping);
        for (std::size_t i = 0; i < out_dim_; ++i) {
            const double gv = std::max(g_diag_[i] * g_scale + damp, 1.0e-12);
            for (std::size_t j = 0; j < in_dim_; ++j) {
                const double av = std::max(a_diag_[j] * a_scale + damp, 1.0e-12);
                const double v = static_cast<double>(grad[i * in_dim_ + j]) / (gv * av);
                if (!is_finite_d(v)) {
                    return false;
                }
                update[i * in_dim_ + j] = static_cast<float>(v);
            }
        }
        return true;
    }

    const auto ar = block_ranges(in_dim_);
    const auto gr = block_ranges(out_dim_);
    if (ar.size() != a_blocks_.size() || gr.size() != g_blocks_.size()) {
        return false;
    }
    const double a_scale = cfg_.use_ema ? 1.0 : (a_count_ > 0 ? 1.0 / double(a_count_) : 0.0);
    const double g_scale = cfg_.use_ema ? 1.0 : (g_count_ > 0 ? 1.0 / double(g_count_) : 0.0);
    const double damp = static_cast<double>(cfg_.damping);

    std::vector<std::vector<double>> a_L(ar.size());
    for (std::size_t r = 0; r < ar.size(); ++r) {
        const std::size_t len = ar[r].second - ar[r].first;
        std::vector<double> scaled(a_blocks_[r].size());
        for (std::size_t k = 0; k < scaled.size(); ++k) {
            scaled[k] = a_blocks_[r][k] * a_scale;
        }
        if (!cholesky_decompose(scaled, len, damp, a_L[r])) {
            return false;
        }
    }
    std::vector<std::vector<double>> g_L(gr.size());
    for (std::size_t r = 0; r < gr.size(); ++r) {
        const std::size_t len = gr[r].second - gr[r].first;
        std::vector<double> scaled(g_blocks_[r].size());
        for (std::size_t k = 0; k < scaled.size(); ++k) {
            scaled[k] = g_blocks_[r][k] * g_scale;
        }
        if (!cholesky_decompose(scaled, len, damp, g_L[r])) {
            return false;
        }
    }

    // Left multiplication by G^{-1}: solve G * tmp = grad column-wise.
    std::vector<double> tmp(n, 0.0);
    std::vector<double> rhs;
    std::vector<double> sol;
    for (std::size_t j = 0; j < in_dim_; ++j) {
        for (std::size_t r = 0; r < gr.size(); ++r) {
            const std::size_t r0 = gr[r].first;
            const std::size_t len = gr[r].second - gr[r].first;
            rhs.resize(len);
            for (std::size_t k = 0; k < len; ++k) {
                rhs[k] = static_cast<double>(grad[(r0 + k) * in_dim_ + j]);
            }
            if (!cholesky_solve(g_L[r], len, rhs, sol)) {
                return false;
            }
            for (std::size_t k = 0; k < len; ++k) {
                tmp[(r0 + k) * in_dim_ + j] = sol[k];
            }
        }
    }
    // Right multiplication by A^{-1}: solve A * out_row = tmp_row row-wise.
    for (std::size_t i = 0; i < out_dim_; ++i) {
        for (std::size_t r = 0; r < ar.size(); ++r) {
            const std::size_t r0 = ar[r].first;
            const std::size_t len = ar[r].second - ar[r].first;
            rhs.resize(len);
            for (std::size_t k = 0; k < len; ++k) {
                rhs[k] = tmp[i * in_dim_ + (r0 + k)];
            }
            if (!cholesky_solve(a_L[r], len, rhs, sol)) {
                return false;
            }
            for (std::size_t k = 0; k < len; ++k) {
                const double v = sol[k];
                if (!is_finite_d(v)) {
                    return false;
                }
                update[i * in_dim_ + (r0 + k)] = static_cast<float>(v);
            }
        }
    }
    return true;
}

bool KFACLayer::precondition_grad(std::vector<float>& weight_grad, std::size_t out_dim,
                                  std::size_t in_dim) const {
    std::vector<float> update;
    if (!precondition(weight_grad.data(), out_dim, in_dim, update)) {
        return false;
    }
    weight_grad.swap(update);
    return true;
}

uint64_t KFACLayer::state_bytes() const {
    uint64_t doubles = a_diag_.size() + g_diag_.size();
    for (const auto& b : a_blocks_) {
        doubles += b.size();
    }
    for (const auto& b : g_blocks_) {
        doubles += b.size();
    }
    return doubles * sizeof(double);
}

bool apply_kfac_natural_gradients(const std::vector<KFACLayer*>& layers,
                                  std::vector<std::vector<float>*>& weight_grads) {
    if (layers.size() != weight_grads.size()) {
        return false;
    }
    for (std::size_t i = 0; i < layers.size(); ++i) {
        if (layers[i] == nullptr || weight_grads[i] == nullptr) {
            return false;
        }
        const KFACLayer& layer = *layers[i];
        std::vector<float>& grad = *weight_grads[i];
        if (grad.size() != layer.out_dim() * layer.in_dim()) {
            return false;
        }
        std::vector<float> update;
        if (!layer.precondition(grad.data(), layer.out_dim(), layer.in_dim(), update)) {
            return false;
        }
        grad.swap(update);
    }
    return true;
}

}  // namespace qwan::train::optim
