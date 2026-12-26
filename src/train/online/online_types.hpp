#pragma once

#include "../lr_schedule.hpp"
#include "../optimizer.hpp"
#include "../types.hpp"

#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <utility>
#include <vector>

namespace qwan::train::online {

// ---------------------------------------------------------------------------
// Online example
// ---------------------------------------------------------------------------

// A single adaptation example. `input` is a flat feature/embedding vector;
// `target` is either a real-valued target (LossKind::MSE) or a class
// distribution/one-hot vector (LossKind::CrossEntropy). `task_id` and
// `domain_id` identify the task/domain for stratified replay and per-task
// isolation; `id == 0` asks the learner to allocate an id on observe().
struct OnlineExample {
    uint64_t id = 0;
    std::vector<float> input;
    std::vector<float> target;
    uint32_t task_id = 0;
    uint32_t domain_id = 0;
    uint64_t timestamp = 0;
    float weight = 1.0f;
    float loss_estimate = 0.0f;
    float priority = 1.0f;
    uint32_t seen_count = 0;
};

enum class LossKind : uint32_t {
    MSE = 0,
    CrossEntropy = 1,
};

enum class ReplayStrategy : uint32_t {
    Reservoir = 0,
    Priority = 1,
    Stratified = 2,
};

struct ReplayConfig {
    ReplayStrategy strategy = ReplayStrategy::Reservoir;
    std::size_t capacity = 1024;
    // Priority replay parameters.
    double priority_alpha = 0.6;
    double priority_beta = 0.4;
    double priority_eps = 1.0e-5;
    double max_priority = 1.0e6;
    // Stratified replay: when true strata are task ids, otherwise domain ids.
    bool stratify_by_task = false;
    std::size_t max_per_stratum = 0;  // 0 disables the per-stratum cap
};

struct ReplayStats {
    std::size_t size = 0;
    std::size_t capacity = 0;
    uint64_t additions = 0;
    uint64_t evictions = 0;
    uint64_t draws = 0;
    std::size_t strata = 0;
    double mean_priority = 0.0;
    double max_priority = 0.0;
    std::map<uint32_t, std::size_t> counts_by_task;
    std::map<uint32_t, std::size_t> counts_by_domain;
};

struct FisherConfig {
    // EMA decay for the diagonal Fisher estimate. 1.0 = cumulative sum.
    double decay = 0.99;
    double ewc_lambda = 10.0;
    double eps = 1.0e-8;
    double max_fisher = 1.0e6;
    bool normalize = false;  // divide Fisher by number of updates
};

struct LoRAConfig {
    uint32_t rank = 4;
    float alpha = 8.0f;
    float l2 = 1.0e-4f;
    float lr_scale = 1.0f;
    // LoRA isolation currently always keeps base gradients/weights frozen
    // during adapter updates; `false` is accepted and serialized for forward
    // compatibility but still performs isolated updates.
    bool isolate_base = true;
    std::vector<std::string> target_params;  // empty = all parameters
    // Optional explicit matrix shapes (rows, cols) for target parameters.
    // Parameters without an entry are treated as (size, 1) column vectors,
    // which limits them to rank 1.
    std::map<std::string, std::pair<uint64_t, uint64_t>> shapes;
};

struct SnapshotConfig {
    std::size_t max_snapshots = 16;  // 0 = unlimited
    std::size_t max_total_bytes = 0;  // 0 = unlimited
    bool auto_snapshot_before_rollback = true;
};

struct DriftConfig {
    std::size_t min_samples = 16;
    std::size_t window = 64;
    double loss_rel_threshold = 0.25;
    double loss_z_threshold = 4.0;
    double feature_threshold = 0.75;
    double feature_l2_threshold = 0.5;
    double feature_max_norm = 64.0;  // pre-normalization guard
    uint32_t cooldown_steps = 4;
    double conflict_cosine_threshold = -0.25;
    double conflict_loss_ratio = 1.5;
};

struct PlasticityConfig {
    bool enabled = true;
    double min_lr_factor = 0.1;
    double max_lr_factor = 4.0;
    double drift_boost = 1.5;
    double conflict_damp = 0.75;
    double loss_spike_damp = 0.8;
    double improvement_boost = 1.05;
    double improvement_target = 0.005;
    double return_rate = 0.05;
    double loss_ema_decay = 0.9;
};

struct BudgetConfig {
    uint64_t max_steps = 0;            // optimizer steps; 0 = unlimited
    uint64_t max_examples_seen = 0;
    uint64_t max_param_updates = 0;   // scalar parameter updates
    uint64_t max_replay_draws = 0;
    uint64_t max_tokens = 0;          // sum of input+target element counts
    uint64_t max_snapshot_bytes = 0;
    uint64_t max_memory_bytes = 0;    // peak snapshot+replay footprint
};

struct BudgetUsage {
    uint64_t steps = 0;
    uint64_t examples_seen = 0;
    uint64_t param_updates = 0;
    uint64_t replay_draws = 0;
    uint64_t tokens = 0;
    uint64_t snapshot_bytes_written = 0;
    uint64_t snapshot_bytes_current = 0;
    uint64_t peak_memory_bytes = 0;
};

enum class BudgetStatus : uint32_t {
    Ok = 0,
    StepLimit = 1,
    ExampleLimit = 2,
    ParamUpdateLimit = 3,
    ReplayDrawLimit = 4,
    TokenLimit = 5,
    SnapshotBytesLimit = 6,
    MemoryLimit = 7,
};

struct OnlineConfig {
    LossKind loss = LossKind::MSE;
    uint32_t batch_size = 8;
    uint32_t replay_batch_size = 8;
    bool add_to_replay = true;
    bool auto_replay_update = true;
    ReplayConfig replay;
    FisherConfig fisher;
    bool enable_fisher = true;
    bool enable_ewc = true;
    bool enable_lora = false;
    LoRAConfig lora;
    SnapshotConfig snapshot;
    DriftConfig drift;
    bool enable_drift = true;
    PlasticityConfig plasticity;
    BudgetConfig budget;
    double distillation_weight = 0.0;
    double distillation_temperature = 2.0;
    bool auto_rollback_on_conflict = false;
    uint64_t auto_snapshot_every_steps = 0;
    uint64_t seed = 0;
    OptimizerConfig optimizer;
    LRScheduleConfig schedule;
};

// ---------------------------------------------------------------------------
// Config/example validation and built-in losses
// ---------------------------------------------------------------------------

bool validate_online_example(const OnlineExample& ex, std::string* error = nullptr);
bool validate_online_config(const OnlineConfig& cfg, std::string* error = nullptr);
bool validate_replay_config(const ReplayConfig& cfg, std::string* error = nullptr);
bool validate_fisher_config(const FisherConfig& cfg, std::string* error = nullptr);
bool validate_lora_config(const LoRAConfig& cfg, std::string* error = nullptr);
bool validate_plasticity_config(const PlasticityConfig& cfg, std::string* error = nullptr);

// Computes weighted mean loss and (when grad_out is non-null) the gradient
// with respect to logits flattened [num_examples * dim]. `rows` is the target
// dimension of each example (all examples must share it). For MSE
// loss_i = 0.5 * sum_d (logit_d - target_d)^2. For CrossEntropy target is a
// class distribution (one-hot accepted). Loss is normalized by sum of weights.
// Returns false and sets *error on shape/validation errors.
bool batch_loss_and_grad(LossKind kind, const std::vector<OnlineExample>& batch,
                         const std::vector<float>& logits, std::size_t dim,
                         std::vector<float>& grad_out, double* loss_out,
                         std::string* error = nullptr);

// Same as above but does not fill gradients (evaluation path).
bool batch_eval_loss(LossKind kind, const std::vector<OnlineExample>& batch,
                     const std::vector<float>& logits, std::size_t dim,
                     double* loss_out, std::vector<double>* per_example = nullptr,
                     std::string* error = nullptr);

}  // namespace qwan::train::online
