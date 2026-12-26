#pragma once

#include "checkpoint_bridge.hpp"
#include "grad_accum.hpp"
#include "lr_schedule.hpp"
#include "optimizer.hpp"
#include "self_supervised.hpp"
#include "types.hpp"

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace qwan::train {

enum class ObjectiveKind : uint32_t {
    MLM = 0,
    Causal = 1,
};

struct TrainerConfig {
    ObjectiveKind objective = ObjectiveKind::MLM;
    uint32_t vocab_size = 0;
    MLMConfig mlm;
    CausalConfig causal;
    uint64_t seed = 0;  // drives shuffling and masking; grad noise uses grad_accum.seed
    uint32_t max_epochs = 1;
    uint32_t batch_size = 8;
    uint32_t max_seq_len = 0;  // 0 = longest sequence in each batch
    bool shuffle = true;
    bool drop_last = false;
    bool evaluate_each_epoch = true;
    uint32_t log_every = 1;  // optimizer steps between train log records
    uint32_t early_stop_patience = 0;  // 0 disables early stopping
    double early_stop_min_delta = 0.0;
    bool keep_history = false;  // retain per-step LogRecords and epoch stats
    uint32_t checkpoint_every_steps = 0;
    uint32_t checkpoint_every_epochs = 0;
    std::string checkpoint_path;
    GradAccumConfig grad_accum;
    OptimizerConfig optimizer;
    LRScheduleConfig schedule;
};

bool validate_trainer_config(const TrainerConfig& cfg, std::string* error = nullptr);

// Callback integration surface. `forward` receives a collated token batch and
// fills logits [batch*seq*vocab] (float, row-major). `backward` receives
// grad_logits of the same shape and must write the microbatch gradient into
// the bound parameters' `grad` arrays (existing grads are zeroed before each
// microbatch). `set_mode` is optional and toggles train/eval mode.
struct ModelHooks {
    std::function<bool(const TokenBatch&, std::vector<float>&)> forward;
    std::function<bool(const std::vector<float>&)> backward;
    std::function<void(bool training)> set_mode;
};

struct CheckpointHooks {
    std::function<bool(const CheckpointState&, const std::string&, std::string*)> save;
    std::function<bool(CheckpointState&, const std::string&, std::string*)> load;
};

struct LogRecord {
    uint64_t step = 0;  // optimizer step count after the update (or current count for eval)
    uint32_t epoch = 0;
    double loss = 0.0;      // token-weighted mean loss of the optimizer step
    double eval_loss = 0.0; // set for eval records
    float lr = 0.0f;        // learning rate used for the step
    uint64_t valid_tokens = 0;
    bool is_eval = false;
};

struct EpochStats {
    uint32_t epoch = 0;
    uint64_t steps = 0;
    uint64_t micro_batches = 0;
    uint64_t valid_tokens = 0;
    double mean_loss = 0.0;
    double eval_loss = 0.0;
    bool has_eval = false;
    bool early_stopped = false;
};

class Trainer {
public:
    struct MicrobatchResult {
        double loss = 0.0;
        uint64_t valid_tokens = 0;
        bool stepped = false;
    };

    Trainer(TrainerConfig config, ModelHooks hooks, std::vector<Parameter>& parameters);
    Trainer(const Trainer&) = delete;
    Trainer& operator=(const Trainer&) = delete;

    void set_train_data(std::vector<std::vector<int32_t>> sequences);
    void set_eval_data(std::vector<std::vector<int32_t>> sequences);
    void set_logger(std::function<void(const LogRecord&)> logger);
    void set_checkpoint_hooks(CheckpointHooks hooks);

    // Runs epochs from next_epoch() up to max_epochs, handling evaluation,
    // early stopping, epoch logging and periodic checkpoints.
    bool train(std::string* error = nullptr);

    // Trains one epoch immediately. Does not run evaluation or increment
    // next_epoch(); use train() for the full orchestrated loop.
    bool train_epoch(uint32_t epoch, EpochStats* out_stats = nullptr,
                     std::string* error = nullptr);

    // Evaluates on eval_data() without gradient updates. Returns the
    // token-weighted mean cross-entropy loss.
    bool evaluate(double* out_loss, std::string* error = nullptr);

    // Forward/backward/loss for one collated microbatch. Accumulates into the
    // grad accumulator and performs an optimizer step when the accumulation
    // boundary is reached (emitting the log record). Check errors via *error.
    MicrobatchResult train_microbatch(const TokenBatch& batch, std::string* error = nullptr);

    // Forces a step from partially accumulated microbatch gradients, if any.
    bool flush_gradients(bool* stepped = nullptr, std::string* error = nullptr);

    CheckpointState export_checkpoint() const;
    bool import_checkpoint(const CheckpointState& state, std::string* error = nullptr);
    bool save_checkpoint(const std::string& path, std::string* error = nullptr);
    bool resume_from_checkpoint(const std::string& path, std::string* error = nullptr);

    uint64_t step_count() const { return optimizer_.step_count(); }
    uint64_t next_epoch() const { return next_epoch_; }
    double last_train_loss() const { return last_train_loss_; }
    double last_eval_loss() const { return last_eval_loss_; }
    bool early_stopped() const { return early_stopped_; }
    uint32_t early_stop_wait() const { return early_stop_wait_; }
    double best_eval_loss() const { return best_eval_loss_; }
    void reset_early_stopping();
    const std::vector<EpochStats>& history() const { return history_; }
    const std::vector<LogRecord>& log_history() const { return log_history_; }
    const TrainerConfig& config() const { return config_; }
    Optimizer& optimizer() { return optimizer_; }
    const Optimizer& optimizer() const { return optimizer_; }
    GradAccumulator& accumulator() { return accumulator_; }
    const GradAccumulator& accumulator() const { return accumulator_; }
    LRScheduler& scheduler() { return scheduler_; }
    const LRScheduler& scheduler() const { return scheduler_; }
    const std::vector<Parameter>& parameters() const { return *params_; }

private:
    TrainerConfig config_;
    ModelHooks hooks_;
    CheckpointHooks checkpoint_hooks_;
    std::vector<Parameter>* params_ = nullptr;
    Optimizer optimizer_;
    LRScheduler scheduler_;
    GradAccumulator accumulator_;
    std::function<void(const LogRecord&)> logger_;
    std::vector<std::vector<int32_t>> train_data_;
    std::vector<std::vector<int32_t>> eval_data_;
    std::vector<EpochStats> history_;
    std::vector<LogRecord> log_history_;

    uint64_t next_epoch_ = 0;
    uint32_t current_epoch_ = 0;
    bool in_epoch_ = false;
    bool early_stopped_ = false;
    uint32_t early_stop_wait_ = 0;
    double best_eval_loss_ = 0.0;
    bool has_best_eval_ = false;
    double last_train_loss_ = 0.0;
    double last_eval_loss_ = 0.0;
    float last_step_lr_ = 0.0f;

    double pending_nll_sum_ = 0.0;
    double pending_micro_loss_sum_ = 0.0;
    uint64_t pending_tokens_ = 0;
    uint64_t pending_micro_count_ = 0;

    TokenBatch collate_subset(const std::vector<std::vector<int32_t>>& subset, uint64_t seed,
                              uint64_t step) const;
    void set_mode(bool training) const;
    bool finalize_and_step_internal(bool force, std::string* error);
    void emit_pending_train_record();
    void emit_record(const LogRecord& rec, bool force);
    bool has_checkpoint_sink() const;
    void zero_all_grads();
    void clear_pending();
};

}  // namespace qwan::train
