#include "meta.hpp"

#include <cmath>
#include <limits>
#include <utility>

namespace qwan::train::fewshot {

namespace {

bool finite_vector(const std::vector<float>& v) {
    for (float x : v) {
        if (!std::isfinite(x)) return false;
    }
    return true;
}

struct ChargePlan {
    uint64_t forward_calls = 0;
    uint64_t backward_calls = 0;
    uint64_t gradient_steps = 0;
    uint64_t parameter_updates = 0;
};

bool precheck_budget(const BudgetTracker* budget, const ChargePlan& plan, std::string* error) {
    if (budget == nullptr) return true;
    BudgetUsage d;
    d.forward_calls = plan.forward_calls;
    d.backward_calls = plan.backward_calls;
    d.gradient_steps = plan.gradient_steps;
    d.parameter_updates = plan.parameter_updates;
    if (!budget->can_afford(d)) {
        if (error) *error = "few-shot budget exhausted during meta-learning";
        return false;
    }
    return true;
}

void apply_charge(BudgetTracker* budget, const ChargePlan& plan) {
    if (budget == nullptr) return;
    std::string ignored;
    if (plan.forward_calls) budget->charge_forward(plan.forward_calls, &ignored);
    if (plan.backward_calls) budget->charge_backward(plan.backward_calls, &ignored);
    if (plan.gradient_steps) budget->charge_gradient_step(plan.gradient_steps, &ignored);
    if (plan.parameter_updates) budget->charge_parameter_updates(plan.parameter_updates, &ignored);
}

}  // namespace

bool validate_maml_config(const MAMLConfig& cfg, std::string* error) {
    if (!std::isfinite(cfg.inner.lr) || cfg.inner.lr <= 0.0f) {
        if (error) *error = "MAML inner.lr must be finite and > 0";
        return false;
    }
    if (!std::isfinite(cfg.outer_lr) || cfg.outer_lr <= 0.0f) {
        if (error) *error = "MAML outer_lr must be finite and > 0";
        return false;
    }
    if (!std::isfinite(cfg.meta_weight_decay) || cfg.meta_weight_decay < 0.0f) {
        if (error) *error = "MAML meta_weight_decay must be finite and >= 0";
        return false;
    }
    return true;
}

MAMLLearner::MAMLLearner(std::vector<float> initial_params, MAMLConfig config)
    : params_(std::move(initial_params)), config_(config) {}

bool MAMLLearner::valid(std::string* error) const {
    if (params_.empty()) {
        if (error) *error = "MAML meta-parameters are empty";
        return false;
    }
    if (!finite_vector(params_)) {
        if (error) *error = "MAML meta-parameters contain non-finite value";
        return false;
    }
    return validate_maml_config(config_, error);
}

void MAMLLearner::set_params(const std::vector<float> initial_params) {
    params_ = std::move(initial_params);
}

bool MAMLLearner::inner_adapt(const Episode& episode,
                              uint64_t task_id,
                              const TaskLossGradFn& fn,
                              TaskAdaptation* info,
                              BudgetTracker* budget,
                              std::string* error) const {
    if (!valid(error)) return false;
    if (!fn) {
        if (error) *error = "MAML inner_adapt requires a loss/grad callback";
        return false;
    }
    if (episode.support.empty()) {
        if (error) *error = "MAML inner_adapt episode has empty support split";
        return false;
    }

    TaskAdaptation out;
    out.task_id = task_id;
    out.initial_params = params_;
    std::vector<float> theta = params_;

    double support_before = 0.0;
    for (uint32_t step = 0; step < config_.inner.steps; ++step) {
        ChargePlan plan;
        plan.forward_calls = 1;
        plan.backward_calls = 1;
        if (!precheck_budget(budget, plan, error)) return false;
        double loss = 0.0;
        std::vector<float> grad;
        if (!fn(theta, episode, false, &loss, grad, error)) return false;
        if (!std::isfinite(loss) || grad.size() != theta.size() || !finite_vector(grad)) {
            if (error) *error = "MAML support loss/grad callback returned invalid result";
            return false;
        }
        if (step == 0) support_before = loss;
        apply_charge(budget, plan);
        const double lr = static_cast<double>(config_.inner.lr);
        for (std::size_t i = 0; i < theta.size(); ++i) {
            theta[i] = static_cast<float>(static_cast<double>(theta[i]) -
                                          lr * static_cast<double>(grad[i]));
        }
        if (!finite_vector(theta)) {
            if (error) *error = "MAML inner adaptation diverged to non-finite parameters";
            return false;
        }
    }

    ChargePlan support_after_plan;
    support_after_plan.forward_calls = 1;
    support_after_plan.backward_calls = 1;
    if (!precheck_budget(budget, support_after_plan, error)) return false;
    double support_after = 0.0;
    std::vector<float> support_grad;
    if (!fn(theta, episode, false, &support_after, support_grad, error)) return false;
    if (!std::isfinite(support_after) || support_grad.size() != theta.size() ||
        !finite_vector(support_grad)) {
        if (error) *error = "MAML support-after callback returned invalid result";
        return false;
    }
    apply_charge(budget, support_after_plan);

    out.adapted_params = std::move(theta);
    out.support_loss_before = support_before;
    out.support_loss_after = support_after;
    out.inner_steps_done = config_.inner.steps;
    if (info != nullptr) *info = std::move(out);
    return true;
}

bool MAMLLearner::meta_step(const std::vector<Episode>& batch,
                            const TaskLossGradFn& fn,
                            const TaskHvpFn& hvp,
                            MetaStepResult* result,
                            BudgetTracker* budget,
                            std::string* error) {
    if (!valid(error)) return false;
    if (!fn) {
        if (error) *error = "MAML meta_step requires a loss/grad callback";
        return false;
    }
    if (batch.empty()) {
        if (error) *error = "MAML meta_step batch is empty";
        return false;
    }
    if (!config_.first_order && config_.inner.steps > 0 && !hvp) {
        if (error) *error = "exact MAML requires a Hessian-vector product hook";
        return false;
    }
    for (const auto& ep : batch) {
        if (ep.support.empty() || ep.query.empty()) {
            if (error) *error = "MAML meta_step episode needs support and query splits";
            return false;
        }
    }

    const double lr = static_cast<double>(config_.inner.lr);
    std::vector<double> outer_grad(params_.size(), 0.0);
    MetaStepResult res;
    res.tasks = batch.size();
    res.task_results.reserve(batch.size());
    double sum_query_loss = 0.0;
    double sum_before = 0.0;
    double sum_after = 0.0;

    for (std::size_t t = 0; t < batch.size(); ++t) {
        const Episode& ep = batch[t];
        TaskAdaptation info;
        info.task_id = t;
        info.initial_params = params_;
        std::vector<float> theta = params_;
        std::vector<std::vector<float>> inner_states;
        inner_states.reserve(config_.inner.steps);
        double support_before = 0.0;

        // Inner loop: record theta_j before each step for exact MAML reverse.
        for (uint32_t step = 0; step < config_.inner.steps; ++step) {
            ChargePlan plan;
            plan.forward_calls = 1;
            plan.backward_calls = 1;
            plan.gradient_steps = 1;
            plan.parameter_updates = 1;
            if (!precheck_budget(budget, plan, error)) return false;
            inner_states.push_back(theta);
            double loss = 0.0;
            std::vector<float> grad;
            if (!fn(theta, ep, false, &loss, grad, error)) return false;
            if (!std::isfinite(loss) || grad.size() != theta.size() || !finite_vector(grad)) {
                if (error) *error = "MAML support loss/grad callback returned invalid result";
                return false;
            }
            if (step == 0) support_before = loss;
            apply_charge(budget, plan);
            for (std::size_t i = 0; i < theta.size(); ++i) {
                theta[i] = static_cast<float>(static_cast<double>(theta[i]) -
                                              lr * static_cast<double>(grad[i]));
            }
            if (!finite_vector(theta)) {
                if (error) *error = "MAML inner adaptation diverged to non-finite parameters";
                return false;
            }
        }

        // Support loss after adaptation (also reports for zero-step inner loop).
        ChargePlan after_plan;
        after_plan.forward_calls = 1;
        after_plan.backward_calls = 1;
        if (!precheck_budget(budget, after_plan, error)) return false;
        double support_after = 0.0;
        std::vector<float> tmp_grad;
        if (!fn(theta, ep, false, &support_after, tmp_grad, error)) return false;
        if (!std::isfinite(support_after) || tmp_grad.size() != theta.size() ||
            !finite_vector(tmp_grad)) {
            if (error) *error = "MAML support-after callback returned invalid result";
            return false;
        }
        apply_charge(budget, after_plan);
        if (config_.inner.steps == 0) support_before = support_after;

        // Query loss and gradient at the adapted parameters.
        ChargePlan query_plan;
        query_plan.forward_calls = 1;
        query_plan.backward_calls = 1;
        if (!precheck_budget(budget, query_plan, error)) return false;
        double query_loss = 0.0;
        std::vector<float> query_grad;
        if (!fn(theta, ep, true, &query_loss, query_grad, error)) return false;
        if (!std::isfinite(query_loss) || query_grad.size() != theta.size() ||
            !finite_vector(query_grad)) {
            if (error) *error = "MAML query loss/grad callback returned invalid result";
            return false;
        }
        apply_charge(budget, query_plan);

        std::vector<float> effective_grad = query_grad;
        if (!config_.first_order && config_.inner.steps > 0) {
            // Exact MAML: backpropagate through inner SGD steps using
            //   g_j = g_{j+1} - lr * H_support(theta_j) * g_{j+1}.
            for (uint32_t rev = config_.inner.steps; rev > 0; --rev) {
                const std::size_t j = rev - 1;
                ChargePlan hvp_plan;
                hvp_plan.backward_calls = 1;
                if (!precheck_budget(budget, hvp_plan, error)) return false;
                std::vector<float> hv;
                if (!hvp(inner_states[j], ep, effective_grad, hv, error)) return false;
                if (hv.size() != effective_grad.size() || !finite_vector(hv)) {
                    if (error) *error = "MAML HVP callback returned invalid result";
                    return false;
                }
                apply_charge(budget, hvp_plan);
                for (std::size_t i = 0; i < effective_grad.size(); ++i) {
                    const double updated = static_cast<double>(effective_grad[i]) -
                                           lr * static_cast<double>(hv[i]);
                    effective_grad[i] = static_cast<float>(updated);
                }
                if (!finite_vector(effective_grad)) {
                    if (error) *error = "MAML exact outer gradient became non-finite";
                    return false;
                }
            }
        }

        for (std::size_t i = 0; i < outer_grad.size(); ++i) {
            outer_grad[i] += static_cast<double>(effective_grad[i]);
        }

        info.adapted_params = theta;
        info.support_loss_before = support_before;
        info.support_loss_after = support_after;
        info.query_loss = query_loss;
        info.inner_steps_done = config_.inner.steps;
        sum_query_loss += query_loss;
        sum_before += support_before;
        sum_after += support_after;
        res.task_results.push_back(std::move(info));
    }

    const double inv_tasks = 1.0 / static_cast<double>(batch.size());
    for (std::size_t i = 0; i < params_.size(); ++i) {
        outer_grad[i] = outer_grad[i] * inv_tasks +
                        static_cast<double>(config_.meta_weight_decay) *
                            static_cast<double>(params_[i]);
    }
    double grad_sq = 0.0;
    for (double g : outer_grad) grad_sq += g * g;
    res.outer_grad_norm = std::sqrt(grad_sq);
    res.meta_loss = sum_query_loss * inv_tasks;
    res.mean_support_loss_before = sum_before * inv_tasks;
    res.mean_support_loss_after = sum_after * inv_tasks;

    ChargePlan outer_plan;
    outer_plan.gradient_steps = 1;
    outer_plan.parameter_updates = 1;
    if (!precheck_budget(budget, outer_plan, error)) return false;
    apply_charge(budget, outer_plan);
    const double meta_lr = static_cast<double>(config_.outer_lr);
    for (std::size_t i = 0; i < params_.size(); ++i) {
        params_[i] = static_cast<float>(static_cast<double>(params_[i]) -
                                        meta_lr * outer_grad[i]);
    }
    if (!finite_vector(params_)) {
        if (error) *error = "MAML meta-parameters became non-finite after update";
        return false;
    }
    ++outer_steps_;
    res.outer_step = outer_steps_;
    if (result != nullptr) *result = std::move(res);
    return true;
}

}  // namespace qwan::train::fewshot
