// QWAN training adapters (A11): fast adapter training from data with
// microbatching, gradient accumulation, local AdamW/SGD, and optimizer hooks.
#pragma once

#include "adapter_linear.hpp"

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace qwan {
namespace train {
namespace adapters {

enum class AdapterOptimizerKind : uint32_t {
    SGD = 0,
    Adam = 1,
    AdamW = 2,
};

struct AdapterTrainConfig {
    std::string module_name;       // target module in the stack to train/apply
    uint32_t micro_batch_size = 8;
    uint32_t grad_accum_steps = 1;
    uint32_t epochs = 1;
    bool shuffle = true;
    uint64_t seed = 0;
    bool average_microbatches = true;

    AdapterOptimizerKind optimizer = AdapterOptimizerKind::AdamW;
    float lr = 5.0e-3f;
    float momentum = 0.9f;
    float weight_decay = 0.0f;
    bool decouple_weight_decay = false;
    float beta1 = 0.9f;
    float beta2 = 0.999f;
    float eps = 1.0e-8f;
    float grad_clip_norm = 0.0f;
    float grad_clip_value = 0.0f;

    uint32_t log_every_steps = 1;
    uint32_t max_steps = 0;            // 0 = unlimited
    double time_budget_seconds = 0.0;  // <= 0 = unlimited; checked between microbatches
};

bool validate_adapter_train_config(const AdapterTrainConfig& cfg,
                                   std::string* error = nullptr);

struct AdapterTrainStats {
    uint64_t steps = 0;
    uint64_t microbatches = 0;
    uint64_t examples_seen = 0;
    uint32_t epochs_completed = 0;
    double mean_loss = 0.0;
    double last_epoch_loss = 0.0;
    double last_loss = 0.0;
    double elapsed_seconds = 0.0;
    double examples_per_second = 0.0;
    bool time_budget_hit = false;
    bool max_steps_hit = false;
};

struct AdapterTrainBatchView {
    uint64_t epoch = 0;
    uint64_t step = 0;
    uint64_t microbatch = 0;
    uint32_t batch_size = 0;
    uint32_t sample_offset = 0;
    uint32_t sample_count = 0;
    uint64_t total_examples = 0;
    uint64_t in_features = 0;
    uint64_t out_features = 0;
    const float* input = nullptr;   // [batch_size, in_features] row-major
    const float* target = nullptr;  // [batch_size, out_features] row-major
};

// Optional integration hooks. Leave forward/loss_grad/backward all empty to
// use the built-in fused-linear MSE objective with `base`. If any of the three
// is supplied, all three must be supplied. optimizer_step replaces the local
// SGD/Adam/AdamW update; gradients are already averaged/clipped and are zeroed
// by the trainer after the hook returns.
struct AdapterTrainHooks {
    std::function<bool(const AdapterTrainBatchView&, std::vector<float>& output,
                       std::string*)>
        forward;
    std::function<bool(const AdapterTrainBatchView&, const std::vector<float>& output,
                       double& loss, std::vector<float>& grad_output, std::string*)>
        loss_grad;
    std::function<bool(const AdapterTrainBatchView&, const std::vector<float>& grad_output,
                       std::string*)>
        backward;
    std::function<bool(uint64_t step, float lr, AdapterStack& stack,
                       const AdapterTrainConfig& cfg, std::string*)>
        optimizer_step;
    std::function<void(const AdapterTrainStats&)> on_step;
    std::function<void(uint32_t epoch, double epoch_loss)> on_epoch;
};

// Built-in MSE loss: mean((output - target)^2) over batch_size * out_features,
// with grad_output = 2 * (output - target) / count.
bool mse_loss_and_grad(const AdapterTrainBatchView& view,
                       const std::vector<float>& output, double& loss,
                       std::vector<float>& grad_output,
                       std::string* error = nullptr);

class AdapterTrainer {
public:
    AdapterTrainer(AdapterTrainConfig config, AdapterStack stack,
                   LinearBaseView base = LinearBaseView{},
                   AdapterTrainHooks hooks = AdapterTrainHooks{});

    bool set_data(const std::vector<AdapterTrainExample>& examples,
                  std::string* error = nullptr);
    const std::vector<AdapterTrainExample>& data() const { return data_; }
    uint64_t in_features() const { return in_features_; }
    uint64_t out_features() const { return out_features_; }

    // Trains in-place on the adapters referenced by the stack. Resets adapter
    // gradients at the start and after each completed update. Honors
    // max_steps/time_budget_seconds and reports them via stats.
    bool train(AdapterTrainStats* out_stats = nullptr,
               std::string* error = nullptr);

    // Exposes the active adapter stack (same pointers as constructor input).
    AdapterStack& stack() { return stack_; }
    const AdapterStack& stack() const { return stack_; }

private:
    struct ParamRef {
        float* value = nullptr;
        float* grad = nullptr;
        uint64_t size = 0;
    };
    struct ParamState {
        std::vector<float> m;
        std::vector<float> v;
    };

    AdapterTrainConfig config_;
    AdapterStack stack_;
    LinearBaseView base_;
    AdapterTrainHooks hooks_;
    std::vector<AdapterTrainExample> data_;
    uint64_t in_features_ = 0;
    uint64_t out_features_ = 0;
    bool data_set_ = false;
    bool use_builtin_ = true;
    std::vector<ParamRef> params_;
    std::vector<ParamState> local_states_;
    uint64_t local_step_count_ = 0;

    void build_param_refs();
    void zero_all_grads();
    bool local_update(uint64_t step, float lr, std::string* error);
    bool clip_gradients(std::string* error);
};

}  // namespace adapters
}  // namespace train
}  // namespace qwan
