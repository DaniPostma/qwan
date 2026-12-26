#pragma once

// Batch-aware early exit orchestration.
//
// Handles mixed exit depths within one decode/verify step: each slot exits
// independently at its own layer, later layers run only the still-active slots,
// and layer-budget/exit-depth bounds are enforced uniformly. The generated
// BatchExitPlan lists per-layer active slot sets and execution counts for the
// executor/scheduler.

#include <cstddef>
#include <cstdint>
#include <vector>

#include "exit_policy.hpp"
#include "layer_budget.hpp"
#include "types.hpp"

namespace qwan {
namespace runtime {
namespace earlyexit {

struct BatchExitConfig {
    int max_batch = 1;
    int total_layers = 0;
    int min_exit_layer = 0;
    int max_exit_layer = -1;     // -1 -> total_layers - 1
    int forced_exit_layer = -1;  // optional >=0 per-batch cap
    bool allow_mixed_depths = true;

    Status validate() const;
};

struct BatchExitPlan {
    int num_slots = 0;
    int min_depth = -1;
    int max_depth = -1;
    bool mixed_depths = false;
    std::vector<int> exit_layers;  // normalized, one per slot
    std::vector<std::vector<int>> active_slots_per_layer;
    std::vector<int> execution_count_per_layer;
    uint64_t total_slot_layer_executions = 0;
    uint64_t weight_layer_passes = 0;  // max_depth + 1

    // -1 for out-of-range layer or no active slots.
    int active_slots_at(int layer) const;
    bool decided(int slot) const;
};

class BatchExitCoordinator {
public:
    BatchExitCoordinator() = default;
    explicit BatchExitCoordinator(const BatchExitConfig& cfg) {
        initialize(cfg);
    }

    Status initialize(const BatchExitConfig& cfg);
    const BatchExitConfig& config() const { return config_; }
    bool initialized() const { return initialized_; }

    // Stateless planning from explicit per-slot exit layers. -1 means the
    // configured maximum depth. Layers are clamped into [min, max].
    BatchExitPlan plan_for(const std::vector<int>& exit_layers) const;

    // Per-decision planning: slots with should_exit use decision.layer,
    // otherwise fall back to `fallback_layers` (or max depth if shorter).
    BatchExitPlan plan_from_decisions(
        const std::vector<ExitDecision>& decisions,
        const std::vector<int>& fallback_layers = {}) const;

    // ---- Stateful batch execution -------------------------------------
    Status begin_batch(int num_slots);
    int num_slots() const { return num_slots_; }
    int active_count() const;
    bool slot_active(int slot) const;
    const std::vector<int>& exit_layers() const { return exit_layer_; }
    const std::vector<int>& active_slots() const { return active_; }

    // Forces a slot to exit no later than `layer`; clamped to bounds.
    Status set_forced_exit_layer(int slot, int layer);

    // Evaluates all currently active slots at `layer`. `logits_by_slot` is
    // indexed by slot; inactive slots may have empty vectors. Active slots
    // must supply non-empty logits. decisions_out is resized to num_slots()
    // (inactive slots carry layer/slot only, should_exit=false). Returns the
    // next layer's active slot list via next_active_slots.
    Status evaluate_layer(int layer,
                          const std::vector<std::vector<float>>& logits_by_slot,
                          const ExitPolicy& policy,
                          const CalibrationPipeline* calibration,
                          const LayerBudget* budget,
                          std::vector<ExitDecision>& decisions_out,
                          std::vector<int>& next_active_slots,
                          uint64_t token = 0);

    // Plan reflecting decisions made so far; still-active slots use max depth.
    BatchExitPlan current_plan() const;

    void reset();

private:
    int resolved_max_layer() const;
    int effective_max_layer(const LayerBudget* budget) const;
    int effective_min_layer(const ExitPolicy& policy,
                            const LayerBudget* budget) const;

    bool initialized_ = false;
    BatchExitConfig config_;
    int num_slots_ = 0;
    std::vector<int> active_;       // slot indices; being active
    std::vector<uint8_t> is_active_;
    std::vector<int> exit_layer_;   // -1 until exited
    std::vector<int> fixed_exit_;   // -1 unless caller forced a layer
};

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
