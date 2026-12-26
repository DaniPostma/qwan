#include "batch_exit.hpp"

#include <algorithm>
#include <utility>

namespace qwan {
namespace runtime {
namespace earlyexit {

Status BatchExitConfig::validate() const {
    if (total_layers <= 0 || max_batch <= 0) return Status::InvalidArgument;
    if (min_exit_layer < 0 || min_exit_layer >= total_layers)
        return Status::InvalidArgument;
    if (max_exit_layer != -1 &&
        (max_exit_layer < min_exit_layer || max_exit_layer >= total_layers))
        return Status::InvalidArgument;
    if (forced_exit_layer != -1 &&
        (forced_exit_layer < min_exit_layer ||
         forced_exit_layer >= total_layers))
        return Status::InvalidArgument;
    return Status::Ok;
}

int BatchExitPlan::active_slots_at(int layer) const {
    if (layer < 0 ||
        layer >= static_cast<int>(active_slots_per_layer.size()))
        return -1;
    return static_cast<int>(active_slots_per_layer[
        static_cast<std::size_t>(layer)].size());
}

bool BatchExitPlan::decided(int slot) const {
    return slot >= 0 && slot < static_cast<int>(exit_layers.size());
}

int BatchExitCoordinator::resolved_max_layer() const {
    return config_.max_exit_layer == -1 ? config_.total_layers - 1
                                        : config_.max_exit_layer;
}

int BatchExitCoordinator::effective_max_layer(const LayerBudget* budget) const {
    int max_layer = resolved_max_layer();
    if (config_.forced_exit_layer >= 0) {
        max_layer = std::min(max_layer, config_.forced_exit_layer);
    }
    if (budget != nullptr && budget->initialized()) {
        int limited = budget->budget_limited_exit_layer();
        if (limited >= 0) max_layer = std::min(max_layer, limited);
    }
    if (max_layer < config_.min_exit_layer) {
        max_layer = config_.min_exit_layer;
    }
    return max_layer;
}

int BatchExitCoordinator::effective_min_layer(const ExitPolicy& policy,
                                              const LayerBudget* budget) const {
    int min_layer = config_.min_exit_layer;
    min_layer = std::max(min_layer, policy.config().min_exit_layer);
    if (budget != nullptr && budget->initialized()) {
        min_layer = std::max(min_layer, budget->min_exit_layer());
    }
    return min_layer;
}

Status BatchExitCoordinator::initialize(const BatchExitConfig& cfg) {
    Status st = cfg.validate();
    if (st != Status::Ok) return st;
    config_ = cfg;
    reset();
    initialized_ = true;
    return Status::Ok;
}

BatchExitPlan BatchExitCoordinator::plan_for(
    const std::vector<int>& exit_layers) const {
    BatchExitPlan plan;
    if (!initialized_) return plan;
    plan.num_slots = static_cast<int>(exit_layers.size());
    if (exit_layers.empty()) return plan;

    const int min_layer = config_.min_exit_layer;
    const int max_layer = resolved_max_layer();
    plan.exit_layers.resize(exit_layers.size());
    int min_depth = max_layer;
    int max_depth = min_layer;
    for (std::size_t i = 0; i < exit_layers.size(); ++i) {
        int l = exit_layers[i] < 0 ? max_layer : exit_layers[i];
        l = std::max(min_layer, std::min(max_layer, l));
        plan.exit_layers[i] = l;
        min_depth = std::min(min_depth, l);
        max_depth = std::max(max_depth, l);
    }
    plan.min_depth = min_depth;
    plan.max_depth = max_depth;
    plan.mixed_depths = min_depth != max_depth;
    plan.active_slots_per_layer.resize(static_cast<std::size_t>(max_depth + 1));
    plan.execution_count_per_layer.assign(
        static_cast<std::size_t>(max_depth + 1), 0);
    for (int layer = 0; layer <= max_depth; ++layer) {
        std::vector<int>& active =
            plan.active_slots_per_layer[static_cast<std::size_t>(layer)];
        for (int slot = 0; slot < plan.num_slots; ++slot) {
            if (plan.exit_layers[static_cast<std::size_t>(slot)] >= layer) {
                active.push_back(slot);
            }
        }
        plan.execution_count_per_layer[static_cast<std::size_t>(layer)] =
            static_cast<int>(active.size());
    }
    for (int l : plan.exit_layers) {
        plan.total_slot_layer_executions +=
            static_cast<uint64_t>(l + 1);
    }
    plan.weight_layer_passes = static_cast<uint64_t>(max_depth + 1);
    return plan;
}

BatchExitPlan BatchExitCoordinator::plan_from_decisions(
    const std::vector<ExitDecision>& decisions,
    const std::vector<int>& fallback_layers) const {
    std::vector<int> layers;
    layers.reserve(decisions.size());
    for (std::size_t i = 0; i < decisions.size(); ++i) {
        if (decisions[i].should_exit) {
            layers.push_back(decisions[i].layer);
        } else if (i < fallback_layers.size()) {
            layers.push_back(fallback_layers[i]);
        } else {
            layers.push_back(-1);
        }
    }
    if (layers.empty()) return plan_for(fallback_layers);
    return plan_for(layers);
}

Status BatchExitCoordinator::begin_batch(int num_slots) {
    if (!initialized_) return Status::InvalidState;
    if (num_slots <= 0 || num_slots > config_.max_batch)
        return Status::InvalidArgument;
    num_slots_ = num_slots;
    active_.resize(static_cast<std::size_t>(num_slots));
    for (int i = 0; i < num_slots; ++i) active_[static_cast<std::size_t>(i)] = i;
    is_active_.assign(static_cast<std::size_t>(num_slots), 1);
    exit_layer_.assign(static_cast<std::size_t>(num_slots), -1);
    fixed_exit_.assign(static_cast<std::size_t>(num_slots), -1);
    return Status::Ok;
}

int BatchExitCoordinator::active_count() const {
    return static_cast<int>(active_.size());
}

bool BatchExitCoordinator::slot_active(int slot) const {
    if (slot < 0 || slot >= static_cast<int>(is_active_.size())) return false;
    return is_active_[static_cast<std::size_t>(slot)] != 0;
}

Status BatchExitCoordinator::set_forced_exit_layer(int slot, int layer) {
    if (!initialized_ || num_slots_ <= 0) return Status::InvalidState;
    if (slot < 0 || slot >= num_slots_) return Status::OutOfRange;
    const int min_layer = config_.min_exit_layer;
    const int max_layer = resolved_max_layer();
    int l = layer < 0 ? max_layer : layer;
    l = std::max(min_layer, std::min(max_layer, l));
    fixed_exit_[static_cast<std::size_t>(slot)] = l;
    return Status::Ok;
}

Status BatchExitCoordinator::evaluate_layer(
    int layer, const std::vector<std::vector<float>>& logits_by_slot,
    const ExitPolicy& policy, const CalibrationPipeline* calibration,
    const LayerBudget* budget, std::vector<ExitDecision>& decisions_out,
    std::vector<int>& next_active_slots, uint64_t token) {
    if (!initialized_ || num_slots_ <= 0) return Status::InvalidState;
    if (layer < 0 || layer >= config_.total_layers)
        return Status::OutOfRange;

    decisions_out.assign(static_cast<std::size_t>(num_slots_), ExitDecision{});
    for (int slot = 0; slot < num_slots_; ++slot) {
        ExitDecision& d = decisions_out[static_cast<std::size_t>(slot)];
        d.layer = layer;
        d.slot = slot;
        d.token = token;
    }
    next_active_slots.clear();

    // Validate every active slot has logits before mutating any state.
    for (int slot = 0; slot < num_slots_; ++slot) {
        if (!is_active_[static_cast<std::size_t>(slot)]) continue;
        if (slot >= static_cast<int>(logits_by_slot.size()) ||
            logits_by_slot[static_cast<std::size_t>(slot)].empty()) {
            return Status::InvalidArgument;
        }
    }

    int max_allowed = effective_max_layer(budget);
    int min_allowed = effective_min_layer(policy, budget);
    if (min_allowed > max_allowed) min_allowed = max_allowed;
    if (max_allowed > config_.total_layers - 1)
        max_allowed = config_.total_layers - 1;

    std::vector<uint8_t> new_active = is_active_;
    std::vector<int> new_exit = exit_layer_;
    std::vector<int> next_active;
    next_active.reserve(active_.size());

    for (int slot = 0; slot < num_slots_; ++slot) {
        if (!is_active_[static_cast<std::size_t>(slot)]) continue;
        const std::vector<float>& logits =
            logits_by_slot[static_cast<std::size_t>(slot)];
        ExitEvaluation ev = policy.evaluate(layer, logits.data(), logits.size(),
                                            calibration, slot, token);
        if (ev.status != Status::Ok) return ev.status;
        ExitDecision d = ev.decision;

        if (layer < min_allowed) {
            d.should_exit = false;
            d.reason = ExitReason::MinLayer;
        }

        bool forced = false;
        if (layer >= max_allowed) forced = true;
        if (layer >= config_.total_layers - 1) forced = true;
        int fixed = fixed_exit_[static_cast<std::size_t>(slot)];
        if (fixed >= 0 && layer >= fixed) forced = true;

        if (forced) {
            d.should_exit = true;
            d.reason = ExitReason::MaxLayer;
            if (d.threshold <= 0.0f) {
                d.threshold = policy.config().confidence_threshold;
            }
        }
        if (d.should_exit && layer < min_allowed) {
            d.should_exit = false;
            d.reason = ExitReason::MinLayer;
        }

        decisions_out[static_cast<std::size_t>(slot)] = d;
        if (d.should_exit) {
            new_active[static_cast<std::size_t>(slot)] = 0;
            new_exit[static_cast<std::size_t>(slot)] = layer;
        } else {
            next_active.push_back(slot);
        }
    }

    active_ = next_active;
    is_active_ = std::move(new_active);
    exit_layer_ = std::move(new_exit);
    next_active_slots = active_;
    return Status::Ok;
}

BatchExitPlan BatchExitCoordinator::current_plan() const {
    if (!initialized_ || num_slots_ <= 0) return BatchExitPlan{};
    std::vector<int> layers(static_cast<std::size_t>(num_slots_), -1);
    const int max_layer = resolved_max_layer();
    for (int slot = 0; slot < num_slots_; ++slot) {
        int l = exit_layer_[static_cast<std::size_t>(slot)];
        if (l < 0) {
            int fixed = fixed_exit_[static_cast<std::size_t>(slot)];
            l = fixed >= 0 ? fixed : max_layer;
        }
        layers[static_cast<std::size_t>(slot)] = l;
    }
    return plan_for(layers);
}

void BatchExitCoordinator::reset() {
    num_slots_ = 0;
    active_.clear();
    is_active_.clear();
    exit_layer_.clear();
    fixed_exit_.clear();
}

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
