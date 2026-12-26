#pragma once

// Layer budget configuration and enforcement for early exit.
//
// The budget bounds executable depth by layer count (min/max) and optionally
// by bytes of weight traffic per decode step (per-layer weights + lm_head +
// final norm + activation/fixed workspace). Configuration can be built in code
// or parsed from a simple key=value text format (see parse_layer_budget_config).

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "types.hpp"

namespace qwan {
namespace runtime {
namespace earlyexit {

struct LayerBudgetConfig {
    int total_layers = 0;
    int min_exit_layer = 0;
    int max_exit_layer = -1;  // -1 resolves to total_layers - 1
    uint64_t layer_bytes = 0;  // uniform per-layer weight bytes
    std::vector<uint64_t> layer_bytes_override;  // optional [total_layers]
    uint64_t lm_head_bytes = 0;
    uint64_t final_norm_bytes = 0;
    uint64_t activation_bytes = 0;  // fixed per-step workspace traffic
    uint64_t max_step_bytes = 0;    // 0 = unlimited
    bool clamp_to_budget = true;

    Status validate() const;
};

// Parses a simple key=value text configuration:
//   total_layers=8
//   min_exit_layer=2
//   max_exit_layer=7
//   layer_bytes=2097152
//   lm_head_bytes=5242880
//   final_norm_bytes=2048
//   activation_bytes=65536
//   max_step_bytes=0
//   layer_bytes_override=1048576,1572864,2097152
// Blank lines and '#' comments are ignored. Unknown keys are errors.
Status parse_layer_budget_config(const std::string& text,
                                 LayerBudgetConfig& out, std::string& error);

class LayerBudget {
public:
    LayerBudget() = default;

    Status initialize(const LayerBudgetConfig& config);
    bool initialized() const { return initialized_; }
    const LayerBudgetConfig& config() const { return config_; }

    int total_layers() const { return config_.total_layers; }
    int min_exit_layer() const { return config_.min_exit_layer; }
    int max_exit_layer() const { return resolved_max_layer_; }

    // Per-layer weight bytes (override entry if provided, otherwise uniform).
    uint64_t layer_bytes(int layer) const;

    // Weight + fixed bytes for executing layers [0, exit_layer] inclusive.
    uint64_t bytes_for_depth(int exit_layer) const;
    uint64_t baseline_bytes() const;
    uint64_t saved_bytes_for_depth(int exit_layer) const;

    // Deepest exit layer whose step bytes fit in `byte_budget`. Returns -1 if
    // even the minimum required depth cannot fit (and enforce_min == false), or
    // min_exit_layer when enforce_min == true. Result never exceeds
    // max_exit_layer.
    int max_affordable_exit_layer(uint64_t byte_budget,
                                  bool enforce_min = true) const;

    // Budget-limited layer using config().max_step_bytes (max_exit_layer when
    // unlimited). Never violates min_exit_layer.
    int budget_limited_exit_layer() const;

    bool within_budget(int exit_layer) const;

    // Clamps to [min_exit_layer, max_exit_layer]; negative layer maps to
    // max_exit_layer. If enforce_budget, also applies budget_limited_exit_layer
    // and clamp_to_budget.
    int clamp_exit_layer(int exit_layer, bool enforce_budget = false) const;

    // Expected executed depth (in layers, i.e. exit_layer + 1) given a
    // distribution over exit layers; empty or zero-mass returns max depth.
    double expected_depth(const std::vector<double>& exit_probabilities) const;

private:
    bool initialized_ = false;
    LayerBudgetConfig config_;
    int resolved_max_layer_ = 0;
    uint64_t fixed_bytes_ = 0;
};

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
