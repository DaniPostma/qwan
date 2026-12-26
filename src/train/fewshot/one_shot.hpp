#pragma once

#include "budget.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::fewshot {

// Linear fast-weight layer trained by one (or a few) delta-rule gradient steps
// directly on the episode support split. Weights are row-major
// [output_dim * input_dim] plus a bias vector [output_dim].
struct FastWeightConfig {
    uint32_t input_dim = 0;
    uint32_t output_dim = 0;
    float learning_rate = 0.1f;
    float weight_decay = 0.0f;
    float init_scale = 0.0f;
    uint64_t seed = 0;
    bool zero_init = true;  // when false, sample N(0, init_scale^2)
};

bool validate_fast_weight_config(const FastWeightConfig& cfg, std::string* error = nullptr);

struct FastWeightState {
    uint32_t input_dim = 0;
    uint32_t output_dim = 0;
    std::vector<float> weights;  // [output_dim * input_dim]
    std::vector<float> bias;     // [output_dim]

    bool valid() const;
    std::size_t param_count() const { return weights.size() + bias.size(); }
};

FastWeightState init_fast_weights(const FastWeightConfig& cfg, std::string* error = nullptr);

bool fast_weight_predict(const FastWeightState& state,
                         const std::vector<float>& x,
                         std::vector<float>& y,
                         std::string* error = nullptr);

// Delta-rule step: err = target - predict(x);
//   W <- W - lr * wd * W + lr * err * x^T
//   b <- b - lr * wd * b + lr * err
// When `budget` is non-null charges one forward, one backward, one gradient
// step and one parameter update before mutating state.
bool fast_weight_step(FastWeightState& state,
                      const std::vector<float>& x,
                      const std::vector<float>& target,
                      const FastWeightConfig& cfg,
                      BudgetTracker* budget = nullptr,
                      std::string* error = nullptr);

// Mean squared prediction error over a list of (x, target) pairs. Charging is
// left to the caller (prototype/adapter evaluation accounts for it).
bool fast_weight_mse(const FastWeightState& state,
                     const std::vector<std::vector<float>>& inputs,
                     const std::vector<std::vector<float>>& targets,
                     double* out_mse,
                     std::string* error = nullptr);

// Low-rank adapter (LoRA-style) initialisation and one-shot updates.
//   delta(x) = scale * B * (A * x), scale = alpha / rank
// A is [rank * in_dim] row-major, B is [out_dim * rank] row-major.
struct LoRAConfig {
    uint32_t in_dim = 0;
    uint32_t out_dim = 0;
    uint32_t rank = 4;
    float alpha = 1.0f;
    float init_std = 0.01f;
    float weight_decay = 0.0f;
    uint64_t seed = 0;
    bool init_b_zero = true;
};

bool validate_lora_config(const LoRAConfig& cfg, std::string* error = nullptr);

struct LoRAAdapter {
    uint32_t in_dim = 0;
    uint32_t out_dim = 0;
    uint32_t rank = 0;
    float alpha = 1.0f;
    std::vector<float> A;  // [rank * in_dim]
    std::vector<float> B;  // [out_dim * rank]

    bool valid() const;
    float scale() const {
        return rank == 0 ? 0.0f : alpha / static_cast<float>(rank);
    }
    std::size_t param_count() const { return A.size() + B.size(); }
};

// Deterministic init: A ~ N(0, init_std^2) seeded from cfg.seed; B zeros when
// init_b_zero, otherwise N(0, init_std^2) from a derived stream.
LoRAAdapter init_lora(const LoRAConfig& cfg, std::string* error = nullptr);

bool lora_forward_delta(const LoRAAdapter& adapter,
                        const std::vector<float>& x,
                        std::vector<float>& delta,
                        std::string* error = nullptr);

// Accumulates gradients of a loss L w.r.t. the adapter delta into grad_A and
// grad_B (which must be sized to match A/B; values are added, not overwritten).
// `grad_delta` is dL/d(delta) in [out_dim].
bool lora_accumulate_grad(const LoRAAdapter& adapter,
                          const std::vector<float>& x,
                          const std::vector<float>& grad_delta,
                          std::vector<float>& grad_A,
                          std::vector<float>& grad_B,
                          std::string* error = nullptr);

// One-shot gradient step on A and B:
//   A <- A - lr * (grad_A + wd * A)
//   B <- B - lr * (grad_B + wd * B)
// `grad_delta` is dL/d(delta); compatibility lr/wd default to adapter config's
// weight_decay when weight_decay < 0.
bool lora_one_shot_step(LoRAAdapter& adapter,
                        const std::vector<float>& x,
                        const std::vector<float>& grad_delta,
                        float learning_rate,
                        float weight_decay = -1.0f,
                        BudgetTracker* budget = nullptr,
                        std::string* error = nullptr);

// Adds scale * B*A into a base weight matrix [out_dim * in_dim] row-major.
bool lora_merge_into(const LoRAAdapter& adapter,
                     std::vector<float>& base_weights,
                     std::string* error = nullptr);

// Maps an episode's support examples through a LoRA adapter: returns
// delta(x) for each support embedding, or fails when embeddings are absent.
bool lora_support_deltas(const LoRAAdapter& adapter,
                         const std::vector<std::vector<float>>& support_embeddings,
                         std::vector<std::vector<float>>& deltas,
                         std::string* error = nullptr);

}  // namespace qwan::train::fewshot
