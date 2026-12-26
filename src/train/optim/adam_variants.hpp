#pragma once

#include "../types.hpp"
#include "clipping.hpp"
#include "common.hpp"

#include <cstdint>
#include <string>
#include <utility>
#include <vector>

namespace qwan::train::optim {

// AdamW family variants:
//   - AdamW: standard decoupled weight decay, bias-corrected moments
//   - CautiousAdamW: AdamW with sign-agreement masking (cautious optimizers)
//   - Lion: sign-based momentum optimizer (beta1 interpolates, beta2 momentum)
//   - AdafactorLite: memory-light second-moment approximation using either
//     diagonal, block-diagonal, or rank-1 2D factored statistics.
enum class OptimizerVariant : uint32_t {
    AdamW = 0,
    CautiousAdamW = 1,
    Lion = 2,
    AdafactorLite = 3,
};

enum class SecondMomentMode : uint32_t {
    Diagonal = 0,
    Block = 1,       // contiguous blocks of `block_size` elements
    Factored2D = 2,  // rank-1 row/col factors for 2D parameters (with shape hint)
};

struct AdamVariantConfig {
    OptimizerVariant variant = OptimizerVariant::AdamW;
    float lr = 3.0e-4f;
    float beta1 = 0.9f;
    float beta2 = 0.999f;
    float eps = 1.0e-8f;
    float weight_decay = 0.0f;

    // Cautious AdamW: mask update where update * grad <= 0, optionally rescale
    // by 1/mean(mask). Mask mean is floored at cautious_min_mask_mean.
    bool cautious_normalize = true;
    float cautious_min_mask_mean = 0.05f;

    // Adafactor-lite settings.
    SecondMomentMode adafactor_mode = SecondMomentMode::Block;
    uint32_t block_size = 64;
    bool adafactor_use_momentum = false;
    float adafactor_clip_threshold = 1.0f;  // RMS update clip; 0 disables
    // Optional (rows, cols) hints per parameter index for Factored2D. Entries
    // with rows*cols != parameter size fall back to Block/Diagonal.
    std::vector<std::pair<uint64_t, uint64_t>> shapes;

    // Global gradient clipping applied before the update.
    GradientClipConfig clip;
};

bool validate_adam_variant_config(const AdamVariantConfig& cfg,
                                  std::string* error = nullptr);

struct VariantParamState {
    std::string name;
    uint64_t size = 0;
    // First moment (AdamW/Cautious/Lion/optional Adafactor momentum).
    std::vector<float> m;
    // Second moment (AdamW/Cautious diagonal or Adafactor diagonal/block).
    std::vector<float> v;
    // Adafactor rank-1 factors.
    std::vector<float> row;
    std::vector<float> col;
    uint64_t rows = 0;
    uint64_t cols = 0;
    uint32_t block_size = 0;
    uint64_t adafactor_step = 0;
};

class AdamVariantOptimizer {
public:
    explicit AdamVariantOptimizer(AdamVariantConfig cfg = AdamVariantConfig{});

    const AdamVariantConfig& config() const { return cfg_; }
    void set_config(const AdamVariantConfig& cfg);
    void set_lr(float lr);
    uint64_t step_count() const { return step_count_; }
    void set_step_count(uint64_t step);
    void reset_state();

    // Runs one dense optimizer step over all parameters. Gradient clipping
    // (cfg.clip) is applied to params[i].grad in place first.
    void step(std::vector<Parameter>& params);

    const std::vector<VariantParamState>& states() const { return state_; }
    const OptimizerStats& last_stats() const { return stats_; }
    bool restore_state(const std::vector<VariantParamState>& states,
                       std::string* error = nullptr);

    // Approximate persistent state bytes for a parameter count (planning aid).
    uint64_t estimated_state_bytes() const;

private:
    AdamVariantConfig cfg_;
    uint64_t step_count_ = 0;
    std::vector<VariantParamState> state_;
    OptimizerStats stats_;
    std::vector<float> scratch_;

    void ensure_state(const std::vector<Parameter>& params);
    void step_adam(Parameter& p, VariantParamState& st, bool cautious, uint64_t t);
    void step_lion(Parameter& p, VariantParamState& st);
    void step_adafactor(Parameter& p, VariantParamState& st, std::size_t param_index);
};

}  // namespace qwan::train::optim
