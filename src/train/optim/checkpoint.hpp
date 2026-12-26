#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <utility>
#include <vector>

namespace qwan::train::optim {

// Gradient checkpointing (activation recomputation) for memory-constrained
// training on 4-8 GB machines. Layers are grouped into segments; only the input
// activation at each segment boundary is saved during forward. During backward
// each segment is recomputed, trading roughly one extra forward pass for much
// lower activation memory.
struct CheckpointConfig {
    // Layers per segment. 0 selects an automatic segment size (typically
    // sqrt(num_layers) or the memory-budget optimum).
    uint32_t segment_size = 0;
    // Hard cap on number of segments (0 = unlimited). Helps avoid tiny
    // segments when the memory budget is tight.
    uint32_t max_segments = 0;
    // Optional activation memory budget in bytes (0 = ignore). When set, the
    // planner prefers the segment size minimizing peak memory and reports
    // whether the budget can be met.
    uint64_t memory_budget_bytes = 0;
};

struct CheckpointPlan {
    // Half-open layer ranges [begin, end), one per segment.
    std::vector<std::pair<uint32_t, uint32_t>> segments;
    uint32_t segment_size = 1;
    uint32_t num_segments = 0;
    uint64_t estimated_saved_bytes = 0;
    uint64_t estimated_peak_bytes = 0;
    uint64_t recompute_layer_forwards = 0;  // extra layer forward calls in backward
    bool within_memory_budget = true;
    bool valid = false;
};

CheckpointPlan build_checkpoint_plan(std::size_t num_layers,
                                     uint64_t activation_bytes_hint,
                                     const CheckpointConfig& cfg);

// Layer callbacks used by run_checkpointed_forward_backward.
// forward(layer, x, y): writes activation y for layer given input x.
// backward(layer, x, y, grad_y, grad_x): accumulates parameter gradients (via
// caller capture) and writes dL/dx. Return false to abort.
using LayerForwardFn =
    std::function<bool(std::size_t layer, const std::vector<float>& x, std::vector<float>& y)>;
using LayerBackwardFn = std::function<bool(std::size_t layer, const std::vector<float>& x,
                                           const std::vector<float>& y,
                                           const std::vector<float>& grad_y,
                                           std::vector<float>& grad_x)>;

struct CheckpointStats {
    bool ok = false;
    uint32_t num_layers = 0;
    uint32_t num_segments = 0;
    uint64_t layer_forwards = 0;       // total forward callback invocations
    uint64_t layer_backwards = 0;      // total backward callback invocations
    uint64_t recomputed_forwards = 0;  // forward invocations during backward
    uint64_t saved_bytes = 0;
    uint64_t peak_bytes_estimate = 0;
};

// Runs forward over the layer stack, then backward with segment recomputation.
// `input` is the activation entering layer 0; `grad_output` is dL/dy for the
// final layer output; `grad_input` receives dL/dx for the input (resized).
// `final_output` (optional) receives the final forward activation. `cfg` is
// taken from CheckpointConfig. `activation_bytes_hint` is derived from the
// runtime activation width if input is non-empty.
bool run_checkpointed_forward_backward(std::size_t num_layers, const CheckpointConfig& cfg,
                                       const LayerForwardFn& forward,
                                       const LayerBackwardFn& backward,
                                       const std::vector<float>& input,
                                       const std::vector<float>& grad_output,
                                       std::vector<float>& grad_input,
                                       std::vector<float>* final_output = nullptr,
                                       CheckpointStats* stats = nullptr);

// Convenience one-shot planner + runner result summary for reporting.
struct CheckpointDecision {
    CheckpointPlan plan;
    double memory_reduction_vs_full = 0.0;  // approximate ratio full/checkpointed
};

CheckpointDecision choose_checkpoint_config(std::size_t num_layers,
                                           uint64_t activation_bytes_hint,
                                           const CheckpointConfig& cfg);

}  // namespace qwan::train::optim
