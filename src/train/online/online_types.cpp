#include "online_types.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace qwan::train::online {

namespace {

bool finite_d(double v) { return std::isfinite(v) != 0; }
bool finite_f(float v) { return std::isfinite(static_cast<double>(v)) != 0; }

bool set_fail(std::string* error, const std::string& msg) {
    if (error) {
        *error = msg;
    }
    return false;
}

double weighted_loss_from_example(LossKind kind, const OnlineExample& ex,
                                  const float* logits, std::size_t dim,
                                  std::vector<double>* grad_row) {
    if (kind == LossKind::MSE) {
        double loss = 0.0;
        for (std::size_t d = 0; d < dim; ++d) {
            const double diff = static_cast<double>(logits[d]) -
                                static_cast<double>(ex.target[d]);
            loss += 0.5 * diff * diff;
            if (grad_row) {
                (*grad_row)[d] = diff;
            }
        }
        return loss;
    }

    // Cross-entropy against a target distribution.
    double max_logit = -std::numeric_limits<double>::infinity();
    for (std::size_t d = 0; d < dim; ++d) {
        const double v = static_cast<double>(logits[d]);
        if (v > max_logit) {
            max_logit = v;
        }
    }
    if (!finite_d(max_logit)) {
        return 0.0;
    }
    std::vector<double> probs(dim, 0.0);
    double denom = 0.0;
    for (std::size_t d = 0; d < dim; ++d) {
        probs[d] = std::exp(static_cast<double>(logits[d]) - max_logit);
        denom += probs[d];
    }
    if (!(denom > 0.0) || !finite_d(denom)) {
        return 0.0;
    }
    double loss = 0.0;
    for (std::size_t d = 0; d < dim; ++d) {
        probs[d] /= denom;
        const double t = static_cast<double>(ex.target[d]);
        if (t > 0.0) {
            const double p = probs[d] > 0.0 ? probs[d] : 1.0e-300;
            loss -= t * std::log(p);
        }
        if (grad_row) {
            (*grad_row)[d] = probs[d] - t;
        }
    }
    return loss;
}

}  // namespace

bool validate_online_example(const OnlineExample& ex, std::string* error) {
    if (ex.input.empty()) {
        return set_fail(error, "online example: input must be non-empty");
    }
    if (ex.target.empty()) {
        return set_fail(error, "online example: target must be non-empty");
    }
    if (!finite_f(ex.weight) || ex.weight <= 0.0f) {
        return set_fail(error, "online example: weight must be finite and > 0");
    }
    if (!finite_f(ex.loss_estimate) || ex.loss_estimate < 0.0f) {
        return set_fail(error, "online example: loss_estimate must be finite and >= 0");
    }
    if (!finite_f(ex.priority) || ex.priority < 0.0f) {
        return set_fail(error, "online example: priority must be finite and >= 0");
    }
    for (float v : ex.input) {
        if (!finite_f(v)) {
            return set_fail(error, "online example: input contains non-finite value");
        }
    }
    for (float v : ex.target) {
        if (!finite_f(v)) {
            return set_fail(error, "online example: target contains non-finite value");
        }
    }
    return true;
}

bool validate_replay_config(const ReplayConfig& cfg, std::string* error) {
    if (cfg.strategy != ReplayStrategy::Reservoir &&
        cfg.strategy != ReplayStrategy::Priority &&
        cfg.strategy != ReplayStrategy::Stratified) {
        return set_fail(error, "replay: unknown strategy");
    }
    if (cfg.capacity == 0) {
        return set_fail(error, "replay: capacity must be > 0");
    }
    if (!finite_d(cfg.priority_alpha) || cfg.priority_alpha < 0.0) {
        return set_fail(error, "replay: priority_alpha must be finite and >= 0");
    }
    if (!finite_d(cfg.priority_beta) || cfg.priority_beta < 0.0) {
        return set_fail(error, "replay: priority_beta must be finite and >= 0");
    }
    if (!finite_d(cfg.priority_eps) || cfg.priority_eps <= 0.0) {
        return set_fail(error, "replay: priority_eps must be finite and > 0");
    }
    if (!finite_d(cfg.max_priority) || cfg.max_priority <= 0.0) {
        return set_fail(error, "replay: max_priority must be finite and > 0");
    }
    return true;
}

bool validate_fisher_config(const FisherConfig& cfg, std::string* error) {
    if (!finite_d(cfg.decay) || cfg.decay <= 0.0 || cfg.decay > 1.0) {
        return set_fail(error, "fisher: decay must be in (0, 1]");
    }
    if (!finite_d(cfg.ewc_lambda) || cfg.ewc_lambda < 0.0) {
        return set_fail(error, "fisher: ewc_lambda must be finite and >= 0");
    }
    if (!finite_d(cfg.eps) || cfg.eps <= 0.0) {
        return set_fail(error, "fisher: eps must be finite and > 0");
    }
    if (!finite_d(cfg.max_fisher) || cfg.max_fisher <= 0.0) {
        return set_fail(error, "fisher: max_fisher must be finite and > 0");
    }
    return true;
}

bool validate_lora_config(const LoRAConfig& cfg, std::string* error) {
    if (cfg.rank == 0) {
        return set_fail(error, "lora: rank must be > 0");
    }
    if (!finite_f(cfg.alpha) || cfg.alpha <= 0.0f) {
        return set_fail(error, "lora: alpha must be finite and > 0");
    }
    if (!finite_f(cfg.l2) || cfg.l2 < 0.0f) {
        return set_fail(error, "lora: l2 must be finite and >= 0");
    }
    if (!finite_f(cfg.lr_scale) || cfg.lr_scale < 0.0f) {
        return set_fail(error, "lora: lr_scale must be finite and >= 0");
    }
    for (const auto& kv : cfg.shapes) {
        if (kv.second.first == 0 || kv.second.second == 0) {
            return set_fail(error, "lora: shape rows and cols must be > 0");
        }
    }
    return true;
}

bool validate_plasticity_config(const PlasticityConfig& cfg, std::string* error) {
    if (!finite_d(cfg.min_lr_factor) || !finite_d(cfg.max_lr_factor) ||
        cfg.min_lr_factor <= 0.0 || cfg.max_lr_factor < cfg.min_lr_factor) {
        return set_fail(error, "plasticity: require 0 < min_lr_factor <= max_lr_factor");
    }
    if (!finite_d(cfg.drift_boost) || cfg.drift_boost < 1.0) {
        return set_fail(error, "plasticity: drift_boost must be >= 1");
    }
    if (!finite_d(cfg.conflict_damp) || cfg.conflict_damp <= 0.0 ||
        cfg.conflict_damp > 1.0) {
        return set_fail(error, "plasticity: conflict_damp must be in (0, 1]");
    }
    if (!finite_d(cfg.loss_spike_damp) || cfg.loss_spike_damp <= 0.0 ||
        cfg.loss_spike_damp > 1.0) {
        return set_fail(error, "plasticity: loss_spike_damp must be in (0, 1]");
    }
    if (!finite_d(cfg.improvement_boost) || cfg.improvement_boost < 1.0) {
        return set_fail(error, "plasticity: improvement_boost must be >= 1");
    }
    if (!finite_d(cfg.improvement_target) || cfg.improvement_target < 0.0) {
        return set_fail(error, "plasticity: improvement_target must be >= 0");
    }
    if (!finite_d(cfg.return_rate) || cfg.return_rate < 0.0 || cfg.return_rate >= 1.0) {
        return set_fail(error, "plasticity: return_rate must be in [0, 1)");
    }
    if (!finite_d(cfg.loss_ema_decay) || cfg.loss_ema_decay <= 0.0 ||
        cfg.loss_ema_decay >= 1.0) {
        return set_fail(error, "plasticity: loss_ema_decay must be in (0, 1)");
    }
    return true;
}

bool validate_online_config(const OnlineConfig& cfg, std::string* error) {
    if (cfg.loss != LossKind::MSE && cfg.loss != LossKind::CrossEntropy) {
        return set_fail(error, "online: unknown loss kind");
    }
    if (cfg.batch_size == 0) {
        return set_fail(error, "online: batch_size must be > 0");
    }
    if (!validate_replay_config(cfg.replay, error)) {
        return false;
    }
    if (!validate_fisher_config(cfg.fisher, error)) {
        return false;
    }
    if (!validate_lora_config(cfg.lora, error)) {
        return false;
    }
    if (!validate_plasticity_config(cfg.plasticity, error)) {
        return false;
    }
    if (!finite_d(cfg.distillation_weight) || cfg.distillation_weight < 0.0) {
        return set_fail(error, "online: distillation_weight must be finite and >= 0");
    }
    if (!finite_d(cfg.distillation_temperature) || cfg.distillation_temperature <= 0.0) {
        return set_fail(error, "online: distillation_temperature must be finite and > 0");
    }
    if (!validate_optimizer_config(cfg.optimizer, error)) {
        return set_fail(error, std::string("online: ") + (error ? *error : "optimizer"));
    }
    if (!validate_lr_schedule(cfg.schedule, error)) {
        return set_fail(error, std::string("online: ") + (error ? *error : "schedule"));
    }
    if (cfg.drift.min_samples < 2) {
        return set_fail(error, "online: drift.min_samples must be >= 2");
    }
    if (cfg.drift.window < cfg.drift.min_samples) {
        return set_fail(error, "online: drift.window must be >= drift.min_samples");
    }
    if (!finite_d(cfg.drift.loss_rel_threshold) || cfg.drift.loss_rel_threshold <= 0.0) {
        return set_fail(error, "online: drift.loss_rel_threshold must be > 0");
    }
    if (!finite_d(cfg.drift.loss_z_threshold) || cfg.drift.loss_z_threshold <= 0.0) {
        return set_fail(error, "online: drift.loss_z_threshold must be > 0");
    }
    if (!finite_d(cfg.drift.feature_threshold) || cfg.drift.feature_threshold <= 0.0) {
        return set_fail(error, "online: drift.feature_threshold must be > 0");
    }
    if (!finite_d(cfg.drift.feature_l2_threshold) || cfg.drift.feature_l2_threshold <= 0.0) {
        return set_fail(error, "online: drift.feature_l2_threshold must be > 0");
    }
    if (!finite_d(cfg.drift.feature_max_norm) || cfg.drift.feature_max_norm <= 0.0) {
        return set_fail(error, "online: drift.feature_max_norm must be > 0");
    }
    if (!finite_d(cfg.drift.conflict_cosine_threshold) ||
        cfg.drift.conflict_cosine_threshold < -1.0 ||
        cfg.drift.conflict_cosine_threshold > 1.0) {
        return set_fail(error, "online: drift.conflict_cosine_threshold must be in [-1, 1]");
    }
    if (!finite_d(cfg.drift.conflict_loss_ratio) || cfg.drift.conflict_loss_ratio <= 1.0) {
        return set_fail(error, "online: drift.conflict_loss_ratio must be > 1");
    }
    return true;
}

bool batch_loss_and_grad(LossKind kind, const std::vector<OnlineExample>& batch,
                         const std::vector<float>& logits, std::size_t dim,
                         std::vector<float>& grad_out, double* loss_out,
                         std::string* error) {
    if (batch.empty()) {
        if (loss_out) {
            *loss_out = 0.0;
        }
        grad_out.assign(logits.size(), 0.0f);
        return true;
    }
    if (dim == 0) {
        return set_fail(error, "online loss: zero output dimension");
    }
    if (logits.size() != batch.size() * dim) {
        return set_fail(error, "online loss: logits size mismatch");
    }
    double weight_sum = 0.0;
    for (const auto& ex : batch) {
        if (ex.target.size() != dim) {
            return set_fail(error, "online loss: target dimension mismatch");
        }
        if (!finite_f(ex.weight) || ex.weight <= 0.0f) {
            return set_fail(error, "online loss: invalid example weight");
        }
        weight_sum += static_cast<double>(ex.weight);
    }
    if (!(weight_sum > 0.0) || !finite_d(weight_sum)) {
        return set_fail(error, "online loss: weight sum invalid");
    }
    grad_out.assign(logits.size(), 0.0f);
    std::vector<double> grad_row(dim, 0.0);
    double total = 0.0;
    for (std::size_t i = 0; i < batch.size(); ++i) {
        const float* row = logits.data() + i * dim;
        std::fill(grad_row.begin(), grad_row.end(), 0.0);
        const double loss_i = weighted_loss_from_example(kind, batch[i], row, dim, &grad_row);
        const double scale = static_cast<double>(batch[i].weight) / weight_sum;
        total += scale * loss_i;
        float* grow = grad_out.data() + i * dim;
        for (std::size_t d = 0; d < dim; ++d) {
            grow[d] = static_cast<float>(scale * grad_row[d]);
        }
    }
    if (!finite_d(total)) {
        return set_fail(error, "online loss: non-finite loss");
    }
    if (loss_out) {
        *loss_out = total;
    }
    return true;
}

bool batch_eval_loss(LossKind kind, const std::vector<OnlineExample>& batch,
                     const std::vector<float>& logits, std::size_t dim,
                     double* loss_out, std::vector<double>* per_example,
                     std::string* error) {
    if (batch.empty()) {
        if (loss_out) {
            *loss_out = 0.0;
        }
        if (per_example) {
            per_example->clear();
        }
        return true;
    }
    if (dim == 0) {
        return set_fail(error, "online eval: zero output dimension");
    }
    if (logits.size() != batch.size() * dim) {
        return set_fail(error, "online eval: logits size mismatch");
    }
    double weight_sum = 0.0;
    for (const auto& ex : batch) {
        if (ex.target.size() != dim) {
            return set_fail(error, "online eval: target dimension mismatch");
        }
        if (!finite_f(ex.weight) || ex.weight <= 0.0f) {
            return set_fail(error, "online eval: invalid example weight");
        }
        weight_sum += static_cast<double>(ex.weight);
    }
    if (!(weight_sum > 0.0) || !finite_d(weight_sum)) {
        return set_fail(error, "online eval: weight sum invalid");
    }
    if (per_example) {
        per_example->assign(batch.size(), 0.0);
    }
    double total = 0.0;
    for (std::size_t i = 0; i < batch.size(); ++i) {
        const float* row = logits.data() + i * dim;
        const double loss_i = weighted_loss_from_example(kind, batch[i], row, dim, nullptr);
        const double scale = static_cast<double>(batch[i].weight) / weight_sum;
        total += scale * loss_i;
        if (per_example) {
            (*per_example)[i] = loss_i;
        }
    }
    if (!finite_d(total)) {
        return set_fail(error, "online eval: non-finite loss");
    }
    if (loss_out) {
        *loss_out = total;
    }
    return true;
}

}  // namespace qwan::train::online
