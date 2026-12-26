#pragma once

#include "budget.hpp"
#include "codec.hpp"
#include "distillation.hpp"
#include "drift.hpp"
#include "fisher_ewc.hpp"
#include "lora.hpp"
#include "online_types.hpp"
#include "plasticity.hpp"
#include "replay_buffer.hpp"
#include "snapshot.hpp"

#include "../optimizer.hpp"
#include "../types.hpp"

#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <vector>

namespace qwan::train::online {

struct RollbackEvent {
    uint32_t from_version = 0;
    uint32_t to_version = 0;
    uint64_t step = 0;
    std::string reason;
    bool automatic = false;
};

struct StepReport {
    uint64_t step = 0;  // optimizer step count after the update
    double total_loss = 0.0;
    double task_loss = 0.0;
    double replay_loss = 0.0;
    double distill_loss = 0.0;
    double ewc_penalty = 0.0;
    double grad_norm = 0.0;
    float lr = 0.0f;
    bool drifted = false;
    bool conflict = false;
    bool rolled_back = false;
    uint32_t rollback_version = 0;
    bool skipped_budget = false;
    BudgetStatus budget_status = BudgetStatus::Ok;
    uint64_t new_examples = 0;
    uint64_t replay_samples = 0;
    uint64_t param_updates = 0;
    uint32_t active_version = 0;
    bool lora_active = false;
    uint32_t active_task = 0;
};

// Model integration hooks. All parameter vectors are in the learner's
// Parameter layout (values/grad aligned by name). Forward fills logits with
// shape [batch.size() * dim] in batch order, where dim is the target dimension
// of each example. Backward receives dL/dlogits of the same shape and must
// write gradients into params[i].grad (the learner zeroes and sizes grads
// before calling). Optional loss_grad overrides the built-in MSE/CE loss.
struct OnlineHooks {
    std::function<bool(const std::vector<OnlineExample>& batch,
                       const std::vector<Parameter>& params,
                       std::vector<float>& logits, std::string* error)>
        forward;
    std::function<bool(const std::vector<OnlineExample>& batch,
                       const std::vector<float>& grad_logits,
                       std::vector<Parameter>& params, std::string* error)>
        backward;
    // Optional custom task objective: fills weighted mean loss and dL/dlogits.
    std::function<bool(const std::vector<OnlineExample>& batch,
                       const std::vector<float>& logits, std::size_t dim,
                       double* loss_out, std::vector<float>& grad_logits,
                       std::string* error)>
        loss_grad;
    DistillationHooks distillation;
    std::function<void(const DriftSignal&)> on_drift;
    std::function<void(const ConflictSignal&)> on_conflict;
    std::function<void(const RollbackEvent&)> on_rollback;
    std::function<void(const WeightSnapshot&)> on_snapshot;
    std::function<void(const StepReport&)> on_step;
    std::function<void(const BudgetStatus&)> on_budget_exhausted;
};

// Continual/online adaptation loop:
//   observe/stream -> replay sampling -> forward -> built-in/custom loss ->
//   self-distillation -> backward -> drift/conflict detection -> Fisher/EWC
//   penalty -> optimizer or LoRA-isolated update -> budget/plasticity update
//   -> optional auto snapshot / rollback -> session persistence.
// Notes:
//   * Fisher/EWC is anchored to the initial parameters on construction (and
//     re-anchored on rollback), so EWC-lite is active by default when enabled.
//   * batch_size is validated/serialized as configuration metadata; adapt_step
//     processes the provided batch plus replay_batch_size replay samples.
//   * Direct accessors (replay_buffer(), snapshots(), budget(), etc.) expose
//     components for inspection/custom use; mutations through them bypass the
//     learner's integrated budget/retention bookkeeping.
class OnlineLearner {
public:
    OnlineLearner(OnlineConfig config, OnlineHooks hooks,
                  std::vector<Parameter>& parameters);
    OnlineLearner(const OnlineLearner&) = delete;
    OnlineLearner& operator=(const OnlineLearner&) = delete;

    bool ok() const { return ok_; }
    const std::string& init_error() const { return init_error_; }

    const OnlineConfig& config() const { return cfg_; }
    OnlineHooks& hooks() { return hooks_; }
    const OnlineHooks& hooks() const { return hooks_; }
    void set_hooks(OnlineHooks hooks) { hooks_ = std::move(hooks); }

    std::vector<Parameter>& parameters() { return *params_; }
    const std::vector<Parameter>& parameters() const { return *params_; }
    Optimizer& optimizer() { return optimizer_; }
    const Optimizer& optimizer() const { return optimizer_; }
    PlasticityController& plasticity() { return plasticity_; }
    const PlasticityController& plasticity() const { return plasticity_; }
    ReplayBuffer& replay_buffer() { return replay_; }
    const ReplayBuffer& replay_buffer() const { return replay_; }
    FisherEwc& fisher() { return fisher_; }
    const FisherEwc& fisher() const { return fisher_; }
    LoRAManager& lora() { return lora_; }
    const LoRAManager& lora() const { return lora_; }
    SnapshotManager& snapshots() { return snapshots_; }
    const SnapshotManager& snapshots() const { return snapshots_; }
    DriftMonitor& drift_monitor() { return drift_; }
    const DriftMonitor& drift_monitor() const { return drift_; }
    ConflictDetector& conflict_detector() { return conflict_; }
    const ConflictDetector& conflict_detector() const { return conflict_; }
    SelfDistiller& distiller() { return distiller_; }
    const SelfDistiller& distiller() const { return distiller_; }
    BudgetAccountant& budget() { return budget_; }
    const BudgetAccountant& budget() const { return budget_; }

    uint64_t step() const { return optimizer_.step_count(); }
    uint64_t next_example_id() const { return next_example_id_; }
    uint32_t last_task_id() const { return last_task_id_; }

    // Validates and records an example into the replay buffer (when enabled)
    // and budget. Assigns example.id when zero. Does not adapt.
    bool observe(const OnlineExample& example, std::string* error = nullptr);

    // Convenience online loop step: observe(example) then adapt_step({example}).
    bool stream_step(const OnlineExample& example, StepReport* report = nullptr,
                     std::string* error = nullptr);

    // Runs adaptation on `new_examples` plus a replay batch from the buffer.
    // `new_examples` are not inserted into the buffer here (use observe or
    // stream_step for that). Examples with id == 0 receive fresh ids on the
    // local copies. Returns false with *error on hook/shape/budget failures.
    bool adapt_step(const std::vector<OnlineExample>& new_examples,
                    StepReport* report = nullptr, std::string* error = nullptr);

    // Continual stream convenience: calls stream_step for each example in
    // order, stopping at the first failure.
    bool run_stream(const std::vector<OnlineExample>& stream,
                    std::vector<StepReport>* reports = nullptr,
                    std::string* error = nullptr);

    // Forward-only weighted loss on examples using the current parameters.
    bool evaluate(const std::vector<OnlineExample>& examples, double* mean_loss,
                  std::string* error = nullptr);

    // Captures teacher logits for examples into the self-distiller. Uses
    // hooks.distillation.teacher_forward when configured, otherwise the
    // learner's current forward pass. Existing anchors are overwritten.
    // adapt_step() only captures missing anchors, so anchors remain detached
    // across steps unless refreshed through this method.
    bool capture_teacher_logits(const std::vector<OnlineExample>& examples,
                                std::string* error = nullptr);

    // Creates a manual versioned weight snapshot. Checks the snapshot byte
    // budget before mutating state and invokes on_snapshot.
    bool snapshot(const std::string& label, uint32_t* version_out = nullptr,
                  std::string* error = nullptr, bool pinned = false,
                  const std::map<std::string, std::string>& metadata = {});

    // Restores a snapshot version into live parameters, resets optimizer
    // moments, re-anchors EWC, updates plasticity, and emits on_rollback.
    // When LoRA is enabled, restored weights bake in any active delta and
    // adapters are reset so future isolation starts from the restored base.
    bool rollback(uint32_t version, StepReport* report = nullptr,
                  std::string* error = nullptr);

    // Saves the current weights as a pinned snapshot and writes a qbin-v2
    // checkpoint through CheckpointBridge.
    bool save_checkpoint(const std::string& path,
                         const std::string& label = "checkpoint",
                         std::string* error = nullptr);
    // Loads a qbin-v2 checkpoint, imports it as a snapshot version, and
    // restores it into live parameters.
    bool load_checkpoint(const std::string& path, std::string* error = nullptr);

    // Session persistence: full learner state (config, parameters, optimizer,
    // replay, Fisher/EWC anchor, LoRA adapters, snapshots, drift/conflict
    // state, distiller anchors, plasticity, budget counters). Atomic file write
    // with a checksummed QWSE envelope.
    bool save_session(const std::string& path, std::string* error = nullptr) const;
    bool load_session(const std::string& path, std::string* error = nullptr);
    std::vector<uint8_t> serialize_session() const;
    bool deserialize_session(const std::vector<uint8_t>& bytes,
                             std::string* error = nullptr);

private:
    OnlineConfig cfg_;
    OnlineHooks hooks_;
    std::vector<Parameter>* params_ = nullptr;
    bool ok_ = false;
    std::string init_error_;

    Optimizer optimizer_;
    PlasticityController plasticity_;
    ReplayBuffer replay_;
    FisherEwc fisher_;
    LoRAManager lora_;
    SnapshotManager snapshots_;
    DriftMonitor drift_;
    ConflictDetector conflict_;
    SelfDistiller distiller_;
    BudgetAccountant budget_;

    uint64_t next_example_id_ = 1;
    uint32_t last_task_id_ = 0;
    uint64_t lora_seed_ = 0;

    bool require_ok(std::string* error) const;
    static bool set_fail(std::string* error, const std::string& msg);
    bool notify_budget(BudgetStatus status, StepReport* report, std::string* error);

    uint64_t replay_memory_estimate() const;
    uint64_t total_memory_estimate() const;
    uint64_t snapshot_size_estimate() const;
    uint64_t snapshot_size_estimate(
        const std::string& label,
        const std::map<std::string, std::string>& metadata) const;
    uint64_t estimate_update_elements() const;
    uint64_t active_lora_update_elements() const;
    void refresh_memory_budget();

    bool validate_batch(const std::vector<OnlineExample>& batch, std::size_t& dim,
                        std::string* error) const;
    bool forward_batch(const std::vector<OnlineExample>& batch, std::size_t dim,
                       std::vector<float>& logits, std::string* error);
    bool ensure_teacher_anchors(const std::vector<OnlineExample>& batch,
                                const std::vector<float>& logits, std::size_t dim,
                                std::string* error);
    bool compute_distill_grad(const std::vector<OnlineExample>& batch,
                              const std::vector<float>& logits, std::size_t dim,
                              std::vector<float>& grad_logits, double& distill_loss,
                              std::string* error);
    bool create_snapshot_internal(const std::string& label, bool auto_generated,
                                  bool pinned,
                                  const std::map<std::string, std::string>& metadata,
                                  uint32_t* version_out, std::string* error);
    void emit_step(const StepReport& report);
    void emit_rollback(const RollbackEvent& event);
    void emit_drift(const DriftSignal& signal);
    void emit_conflict(const ConflictSignal& signal);
    void emit_snapshot(const WeightSnapshot& snapshot);
    void emit_budget(BudgetStatus status);

    void write_config(ByteWriter& out) const;
    static bool read_config(ByteReader& in, OnlineConfig& cfg);
};

}  // namespace qwan::train::online
