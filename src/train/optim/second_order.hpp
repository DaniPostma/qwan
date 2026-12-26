#pragma once

#include "../types.hpp"
#include "clipping.hpp"
#include "common.hpp"

#include <cstdint>
#include <functional>
#include <string>
#include <utility>
#include <vector>

namespace qwan::train::optim {

// ---------------------------------------------------------------------------
// Hessian-free optimizer with matrix-free conjugate gradient (CG).
// ---------------------------------------------------------------------------

// Applies the Hessian (or Gauss-Newton / damped curvature) to `direction`,
// writing H * direction into `out`. Returns false if the product failed.
using HvpFunction =
    std::function<bool(const std::vector<float>& direction, std::vector<float>& out)>;

struct CGConfig {
    uint32_t max_iters = 20;
    float tolerance = 1.0e-4f;  // relative residual target ||r|| / ||b||
    float damping = 1.0e-2f;    // added to curvature: A v = (H + damping I) v
};

struct CGResult {
    std::vector<float> x;
    uint32_t iterations = 0;
    double residual_norm = 0.0;
    double relative_residual = 0.0;
    bool converged = false;
    bool nonpositive_curvature = false;
    bool ok = true;
    uint64_t hvp_calls = 0;
};

bool validate_cg_config(const CGConfig& cfg, std::string* error = nullptr);

// Preconditioned conjugate gradient solving (H + damping I) x = b. If
// `diagonal_precond` has b.size() positive entries, it is used as the diagonal
// preconditioner M (z_i = r_i / (M_i + damping)). Stops early on negative or
// zero curvature and reports `nonpositive_curvature` while keeping the best
// iterate. Deterministic; uses double accumulators for dot products.
bool conjugate_gradient(const HvpFunction& hvp, const std::vector<float>& b,
                        const std::vector<float>& diagonal_precond, const CGConfig& cfg,
                        CGResult* result);

// Builds an HVP by central finite differences of a gradient callback. Each call
// invokes `grad_fn` twice (2x backward cost). Intended for tiny models where a
// true second-order backward is unavailable.
HvpFunction make_finite_difference_hvp(
    const std::function<bool(const std::vector<float>&, std::vector<float>&)>& grad_fn,
    const std::vector<float>& params_flat, float epsilon = 1.0e-3f,
    std::size_t max_elements = 1000000);

struct HessianFreeConfig {
    float lr = 1.0f;             // multiplier on the CG/trust-region step
    float damping = 1.0e-2f;     // initial Levenberg-Marquardt damping
    float min_damping = 1.0e-4f;
    float max_damping = 10.0f;
    float max_step_norm = 0.0f;  // 0 disables trust-region norm cap
    uint32_t cg_max_iters = 20;
    float cg_tolerance = 1.0e-4f;
    bool use_diagonal_preconditioner = true;
    bool adaptive_damping = true;
    float damping_inc = 2.0f;
    float damping_dec = 0.7f;
    bool fallback_to_gradient = true;
    GradientClipConfig clip;
};

struct HessianFreeStats {
    uint64_t step = 0;
    uint64_t hvp_calls = 0;
    uint64_t nonpositive_events = 0;
    uint64_t fallback_steps = 0;
    double grad_norm = 0.0;
    double step_norm = 0.0;
    double cg_relative_residual = 0.0;
    uint32_t cg_iterations = 0;
    float damping_used = 0.0f;
    bool converged = false;
    bool used_fallback = false;
    bool step_applied = false;
};

bool validate_hessian_free_config(const HessianFreeConfig& cfg, std::string* error = nullptr);

class HessianFreeOptimizer {
public:
    explicit HessianFreeOptimizer(HessianFreeConfig cfg = HessianFreeConfig{});

    const HessianFreeConfig& config() const { return cfg_; }
    void set_config(const HessianFreeConfig& cfg);
    void set_lr(float lr);
    uint64_t step_count() const { return step_count_; }
    void set_step_count(uint64_t step);
    void reset_state();

    // Computes a Hessian-free step for the flattened parameters. `params[i].grad`
    // must hold the gradient. `diagonal_precond` may be empty or match the
    // total parameter count (e.g. Gauss-Newton diagonal / Adam second moment
    // sqrt). The conjugate gradient solve uses the current damping; damping is
    // adapted after the step.
    bool step(std::vector<Parameter>& params, const HvpFunction& hvp,
              const std::vector<float>& diagonal_precond = {},
              HessianFreeStats* stats = nullptr);

    float damping() const { return damping_; }
    const HessianFreeStats& last_stats() const { return stats_; }

private:
    HessianFreeConfig cfg_;
    uint64_t step_count_ = 0;
    float damping_ = 1.0e-2f;
    HessianFreeStats stats_;
};

// ---------------------------------------------------------------------------
// K-FAC-lite: layer-wise Kronecker-factored curvature approximations using
// diagonal factors or block-diagonal factors (block size configurable).
// ---------------------------------------------------------------------------

enum class KFACMode : uint32_t {
    Diagonal = 0,
    Block = 1,
};

struct KFACConfig {
    KFACMode mode = KFACMode::Block;
    uint32_t block_size = 16;   // <= 0 handled as 1
    float damping = 1.0e-3f;    // Tikhonov damping added to both factors
    bool use_ema = false;       // exponential moving average of factors
    float ema_decay = 0.95f;    // if use_ema
};

bool validate_kfac_config(const KFACConfig& cfg, std::string* error = nullptr);

// Layer convention: y = x W^T, weight W is [out_dim, in_dim] row-major.
// A ~ E[x x^T] (in_dim x in_dim), G ~ E[gy gy^T] (out_dim x out_dim).
// The natural-gradient preconditioned update is
//     updates = (G + damping I)^{-1} * grad_W * (A + damping I)^{-1}.
class KFACLayer {
public:
    KFACLayer(const KFACConfig& cfg, std::size_t in_dim, std::size_t out_dim);

    const KFACConfig& config() const { return cfg_; }
    std::size_t in_dim() const { return in_dim_; }
    std::size_t out_dim() const { return out_dim_; }
    uint64_t activation_samples() const { return a_count_; }
    uint64_t grad_samples() const { return g_count_; }

    bool accumulate(std::size_t batch, const float* activations,
                    const float* output_grads);
    bool accumulate_activations(std::size_t batch, const float* activations);
    bool accumulate_output_grads(std::size_t batch, const float* output_grads);

    // Directly install factors (already averaged covariances, row-major square
    // matrices of size in_dim*in_dim / out_dim*out_dim). Mainly for callers
    // that compute factors externally or for deterministic testing.
    bool set_factors(const std::vector<float>& a_cov, const std::vector<float>& g_cov);

    // Whether both factors have at least one sample (or were set).
    bool has_factors() const;

    // Computes preconditioned natural gradient update. `grad` is [out_dim, in_dim]
    // row-major; `update` is resized to out_dim*in_dim. Returns false if factors
    // are missing or dimensions mismatch.
    bool precondition(const float* grad, std::size_t out_dim, std::size_t in_dim,
                      std::vector<float>& update) const;

    // Convenience version operating on a flat Parameter gradient; replaces
    // `weight_grad.grad` with the preconditioned natural gradient.
    bool precondition_grad(std::vector<float>& weight_grad, std::size_t out_dim,
                           std::size_t in_dim) const;

    void reset();
    uint64_t state_bytes() const;

private:
    KFACConfig cfg_;
    std::size_t in_dim_ = 0;
    std::size_t out_dim_ = 0;
    uint64_t a_count_ = 0;
    uint64_t g_count_ = 0;
    bool has_external_factors_ = false;

    // Diagonal mode.
    std::vector<double> a_diag_;
    std::vector<double> g_diag_;
    // Block mode.
    std::vector<std::vector<double>> a_blocks_;
    std::vector<std::vector<double>> g_blocks_;

    std::size_t num_blocks(std::size_t dim) const;
    std::size_t block_size() const;
    std::vector<std::pair<std::size_t, std::size_t>> block_ranges(std::size_t dim) const;
    void init_storage();
};

// Computes K-FAC natural gradient over a list of layers and matching weight
// gradient buffers. Layers whose out*in does not match the corresponding grad
// size are skipped (returns false). Does not modify weights.
bool apply_kfac_natural_gradients(const std::vector<KFACLayer*>& layers,
                                  std::vector<std::vector<float>*>& weight_grads);

}  // namespace qwan::train::optim
