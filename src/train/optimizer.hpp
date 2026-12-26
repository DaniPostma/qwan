#pragma once

#include "types.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train {

enum class OptimizerType : uint32_t {
    SGD = 0,
    Adam = 1,
    AdamW = 2,
};

struct OptimizerConfig {
    OptimizerType type = OptimizerType::AdamW;
    float lr = 3.0e-4f;
    float momentum = 0.9f;      // SGD only
    bool nesterov = false;      // SGD only
    float weight_decay = 0.0f;  // L2 for SGD/Adam, decoupled for AdamW
    float beta1 = 0.9f;
    float beta2 = 0.999f;
    float eps = 1.0e-8f;
    float max_grad_norm = 0.0f;   // 0 disables global norm clipping
    float max_grad_value = 0.0f;  // 0 disables elementwise value clipping
    // When true, weight decay is applied as decoupled decay (p -= lr*wd*p)
    // even for SGD/Adam. AdamW always behaves as decoupled regardless.
    bool decouple_weight_decay = false;
};

bool validate_optimizer_config(const OptimizerConfig& cfg, std::string* error = nullptr);

struct OptimizerParamState {
    std::string name;
    uint64_t size = 0;
    std::vector<float> m;  // momentum (SGD) or first moment (Adam/AdamW)
    std::vector<float> v;  // second moment (Adam/AdamW)
};

class Optimizer {
public:
    explicit Optimizer(OptimizerConfig config = OptimizerConfig{});

    const OptimizerConfig& config() const { return cfg_; }
    void set_config(const OptimizerConfig& cfg);
    void set_lr(float lr);

    uint64_t step_count() const { return step_count_; }
    void set_step_count(uint64_t step);

    // Clears all per-parameter moment buffers and resets the step counter.
    void reset_state();
    void reset_state(bool reset_step_counter);

    // Full dense update over all parameters. Applies configured gradient
    // clipping first, then increments the step counter by one (bias correction
    // uses the new counter value t = 1, 2, ...).
    void step(std::vector<Parameter>& params);

    // Sparse-aware update. If sparse_grads[i] is non-empty it replaces the
    // dense gradient of params[i] for that update and only touched indices are
    // updated. Dense gradients are still clipped by the configured clipping;
    // sparse values are not clipped (callers may scale them beforehand).
    // A short sparse_grads vector leaves trailing parameters dense.
    void step(std::vector<Parameter>& params, const std::vector<SparseGradient>& sparse_grads);

    // In-place clipping: elementwise clamp to [-max_grad_value, max_grad_value]
    // first (when max_grad_value > 0), then rescale all gradients so the global
    // L2 norm is at most max_grad_norm (when max_grad_norm > 0). Returns the
    // global L2 norm measured after value clamping and before norm rescaling.
    static double clip_gradients(std::vector<Parameter>& params, float max_grad_norm,
                                 float max_grad_value);

    const std::vector<OptimizerParamState>& states() const { return state_; }
    std::vector<OptimizerParamState> snapshot_state() const { return state_; }

    // Validates and installs optimizer state (does not modify step_count).
    // Each state must have m/v buffers either empty or of size `size`.
    bool restore_state(const std::vector<OptimizerParamState>& in_states,
                       std::string* error = nullptr);

private:
    OptimizerConfig cfg_;
    uint64_t step_count_ = 0;
    std::vector<OptimizerParamState> state_;

    void ensure_state(const std::vector<Parameter>& params);
    void update_dense(Parameter& p, OptimizerParamState& st, uint64_t t);
    void update_sparse(Parameter& p, OptimizerParamState& st, uint64_t t,
                       const SparseGradient& sg);
    void update_element(float& p, float* m, float* v, float g, double bc1, double bc2,
                        bool apply_decoupled_decay) const;
    static void validate_sparse(const SparseGradient& sg, std::size_t n);
};

}  // namespace qwan::train
