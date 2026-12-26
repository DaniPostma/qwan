#pragma once

#include "budget.hpp"
#include "episode.hpp"

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace qwan::train::fewshot {

struct InnerLoopConfig {
    uint32_t steps = 1;  // gradient steps on the support split; 1 = one-shot
    float lr = 0.1f;     // inner-loop SGD learning rate, > 0
};

struct MAMLConfig {
    InnerLoopConfig inner;
    float outer_lr = 0.1f;
    float meta_weight_decay = 0.0f;  // L2 on meta-parameters
    bool first_order = true;         // first-order MAML (FOMAML) when true
};

bool validate_maml_config(const MAMLConfig& cfg, std::string* error = nullptr);

// Model hooks for the MAML-style meta loop. The callback evaluates the
// episode split (`query_split == false` = support, true = query) at a flat
// parameter vector, returning scalar loss and gradient with the same layout
// as the meta-parameters. Passing vectors by const reference keeps the
// interface independent of any concrete tensor/autodiff implementation.
using TaskLossGradFn = std::function<bool(const std::vector<float>& params,
                                         const Episode& episode,
                                         bool query_split,
                                         double* loss,
                                         std::vector<float>& grad,
                                         std::string* error)>;

// Optional Hessian-vector product hook used for exact (second-order) MAML:
//   hvp = d/dparams (grad_support(params) . vector)
// Only invoked when MAMLConfig::first_order is false and inner.steps > 0.
using TaskHvpFn = std::function<bool(const std::vector<float>& params,
                                     const Episode& episode,
                                     const std::vector<float>& vector,
                                     std::vector<float>& hvp,
                                     std::string* error)>;

struct TaskAdaptation {
    uint64_t task_id = 0;
    std::vector<float> initial_params;
    std::vector<float> adapted_params;
    double support_loss_before = 0.0;
    double support_loss_after = 0.0;
    double query_loss = 0.0;
    uint32_t inner_steps_done = 0;
};

struct MetaStepResult {
    double meta_loss = 0.0;  // mean query loss across the meta batch
    double mean_support_loss_before = 0.0;
    double mean_support_loss_after = 0.0;
    double outer_grad_norm = 0.0;
    uint64_t tasks = 0;
    uint64_t outer_step = 0;  // 1-based outer step count after this update
    std::vector<TaskAdaptation> task_results;
};

// MAML-like meta-learner owning a flat meta-parameter vector. Inner adaptation
// unrolls `inner.steps` plain SGD steps on the support split. Outer updates
// can be first-order (FOMAML: use the query gradient at the adapted point) or
// exact MAML (reverse-mode unrolling via the supplied Hessian-vector product
// hook, requiring TaskHvpFn). All work can be charged to a BudgetTracker.
class MAMLLearner {
public:
    MAMLLearner(std::vector<float> initial_params, MAMLConfig config = MAMLConfig{});

    bool valid(std::string* error = nullptr) const;
    const MAMLConfig& config() const { return config_; }
    void set_config(const MAMLConfig& cfg) { config_ = cfg; }

    const std::vector<float>& params() const { return params_; }
    void set_params(const std::vector<float> initial_params);
    uint64_t outer_steps() const { return outer_steps_; }

    // Adapts a copy of the meta-parameters to one episode's support split.
    // When `info` is non-null it is filled with before/after support losses and
    // intermediate parameters. Does not modify meta-parameters.
    bool inner_adapt(const Episode& episode,
                     uint64_t task_id,
                     const TaskLossGradFn& fn,
                     TaskAdaptation* info = nullptr,
                     BudgetTracker* budget = nullptr,
                     std::string* error = nullptr) const;

    // Performs one outer meta-update over `batch`. If any task fails or the
    // budget is exhausted, meta-parameters are left unchanged and false is
    // returned. `hvp` is only required for exact MAML; pass an empty function
    // for FOMAML.
    bool meta_step(const std::vector<Episode>& batch,
                   const TaskLossGradFn& fn,
                   const TaskHvpFn& hvp,
                   MetaStepResult* result = nullptr,
                   BudgetTracker* budget = nullptr,
                   std::string* error = nullptr);

private:
    std::vector<float> params_;
    MAMLConfig config_;
    uint64_t outer_steps_ = 0;
};

}  // namespace qwan::train::fewshot
