#pragma once

#include "../types.hpp"
#include "clipping.hpp"

#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

namespace qwan::train::optim {

// Coalesces duplicate indices by summing values and emits a deterministic
// index-sorted gradient. Non-finite values are dropped (or counted if requested).
SparseGradient coalesce_sparse_gradient(const SparseGradient& grad,
                                        uint64_t* dropped_nonfinite = nullptr);

void validate_sparse_gradient(const SparseGradient& grad, std::size_t param_size);

// Converts a sparse gradient into a dense buffer of size `param_size`.
std::vector<float> sparse_to_dense(const SparseGradient& grad, std::size_t param_size);

// Keeps the largest `k` magnitudes (deterministic tie-break by lower index).
// Values below min_abs are dropped. Useful for sparse updates on weak CPUs.
SparseGradient sparsify_topk(const std::vector<float>& dense, std::size_t k,
                             float min_abs = 0.0f);

// Keeps entries whose absolute value is >= threshold, sorted by index.
SparseGradient sparsify_threshold(const std::vector<float>& dense, float threshold);

// Sparse gradient accumulator (e.g. embedding rows accumulated across
// microbatches). Entries are summed per index; `to_gradient` returns a
// sorted, deduplicated SparseGradient.
class SparseGradientAccumulator {
public:
    void clear();
    bool empty() const { return entries_.empty(); }
    std::size_t num_unique_indices() const { return entries_.size(); }
    void add(uint32_t index, float value);
    void add(const SparseGradient& grad);
    void scale(float factor);

    // Adds directly into sparse_grads[slot] by coalescing and merging.
    SparseGradient to_gradient() const;
    const std::unordered_map<uint32_t, double>& raw() const { return entries_; }

private:
    std::unordered_map<uint32_t, double> entries_;
};

struct SparseAdamWConfig {
    float lr = 1.0e-3f;
    float beta1 = 0.9f;
    float beta2 = 0.999f;
    float eps = 1.0e-8f;
    float weight_decay = 0.0f;
    bool decoupled_weight_decay = true;
    bool lazy_moments = true;  // exact lazy moment decay for zero-gradient steps
    GradientClipConfig clip;   // applied to dense gradients only
};

bool validate_sparse_adamw_config(const SparseAdamWConfig& cfg,
                                  std::string* error = nullptr);

struct SparseAdamWParamState {
    std::string name;
    uint64_t size = 0;
    std::vector<float> m;
    std::vector<float> v;
    // Step index at which m/v were last updated for each element (uint32
    // saturating). Only used when lazy_moments is true.
    std::vector<uint32_t> last_step;
};

struct SparseAdamWStats {
    uint64_t step = 0;
    uint64_t sparse_touched = 0;
    uint64_t dense_updated = 0;
    uint64_t nonfinite_dropped = 0;
    double dense_grad_norm = 0.0;
    bool clipped = false;
};

// AdamW with lazy sparse updates. Dense gradients update every element.
// When a SparseGradient is provided for a parameter, only its coalesced
// touched indices update m/v; decoupled weight decay still decays the whole
// parameter (matching the dense AdamW semantics for weight decay).
class SparseAdamWOptimizer {
public:
    explicit SparseAdamWOptimizer(SparseAdamWConfig cfg = SparseAdamWConfig{});

    const SparseAdamWConfig& config() const { return cfg_; }
    void set_config(const SparseAdamWConfig& cfg);
    void set_lr(float lr);
    uint64_t step_count() const { return step_count_; }
    void set_step_count(uint64_t step);
    void reset_state();

    void step(std::vector<Parameter>& params);
    void step(std::vector<Parameter>& params, const std::vector<SparseGradient>& sparse_grads);

    const std::vector<SparseAdamWParamState>& states() const { return state_; }
    const SparseAdamWStats& last_stats() const { return stats_; }

    bool restore_state(const std::vector<SparseAdamWParamState>& states,
                       std::string* error = nullptr);

private:
    SparseAdamWConfig cfg_;
    uint64_t step_count_ = 0;
    std::vector<SparseAdamWParamState> state_;
    SparseAdamWStats stats_;

    void ensure_state(const std::vector<Parameter>& params);
    void update_dense_element(Parameter& p, SparseAdamWParamState& st, std::size_t j,
                              uint64_t t, double bc1, double bc2);
    void update_sparse_element(Parameter& p, SparseAdamWParamState& st, std::size_t j, float g,
                               uint64_t t, double bc1, double bc2);
};

}  // namespace qwan::train::optim
