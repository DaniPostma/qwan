#include "adapter_train.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <limits>
#include <numeric>
#include <set>
#include <utility>

namespace qwan {
namespace train {
namespace adapters {

namespace {

bool set_err(std::string* error, const std::string& msg) {
    if (error) *error = msg;
    return false;
}

bool finite_f(float v) { return std::isfinite(static_cast<double>(v)) != 0; }

bool finite_d(double v) { return std::isfinite(v) != 0; }

}  // namespace

bool validate_adapter_train_config(const AdapterTrainConfig& cfg,
                                   std::string* error) {
    if (cfg.module_name.empty()) {
        return set_err(error, "adapter train: module_name must be non-empty");
    }
    if (cfg.micro_batch_size == 0) {
        return set_err(error, "adapter train: micro_batch_size must be >= 1");
    }
    if (cfg.grad_accum_steps == 0) {
        return set_err(error, "adapter train: grad_accum_steps must be >= 1");
    }
    if (cfg.epochs == 0) {
        return set_err(error, "adapter train: epochs must be >= 1");
    }
    if (cfg.log_every_steps == 0) {
        return set_err(error, "adapter train: log_every_steps must be >= 1");
    }
    if (cfg.optimizer != AdapterOptimizerKind::SGD &&
        cfg.optimizer != AdapterOptimizerKind::Adam &&
        cfg.optimizer != AdapterOptimizerKind::AdamW) {
        return set_err(error, "adapter train: unknown optimizer kind");
    }
    if (!finite_f(cfg.lr) || cfg.lr < 0.0f) {
        return set_err(error, "adapter train: lr must be finite and >= 0");
    }
    if (!finite_f(cfg.momentum) || cfg.momentum < 0.0f || cfg.momentum >= 1.0f) {
        return set_err(error, "adapter train: momentum must be in [0, 1)");
    }
    if (!finite_f(cfg.weight_decay) || cfg.weight_decay < 0.0f) {
        return set_err(error, "adapter train: weight_decay must be finite and >= 0");
    }
    if (!finite_f(cfg.beta1) || cfg.beta1 < 0.0f || cfg.beta1 >= 1.0f) {
        return set_err(error, "adapter train: beta1 must be in [0, 1)");
    }
    if (!finite_f(cfg.beta2) || cfg.beta2 < 0.0f || cfg.beta2 >= 1.0f) {
        return set_err(error, "adapter train: beta2 must be in [0, 1)");
    }
    if (!finite_f(cfg.eps) || cfg.eps <= 0.0f) {
        return set_err(error, "adapter train: eps must be finite and > 0");
    }
    if (!finite_f(cfg.grad_clip_norm) || cfg.grad_clip_norm < 0.0f) {
        return set_err(error, "adapter train: grad_clip_norm must be finite and >= 0");
    }
    if (!finite_f(cfg.grad_clip_value) || cfg.grad_clip_value < 0.0f) {
        return set_err(error, "adapter train: grad_clip_value must be finite and >= 0");
    }
    if (!finite_d(cfg.time_budget_seconds)) {
        return set_err(error, "adapter train: time_budget_seconds must be finite");
    }
    if (error) error->clear();
    return true;
}

bool mse_loss_and_grad(const AdapterTrainBatchView& view,
                       const std::vector<float>& output, double& loss,
                       std::vector<float>& grad_output, std::string* error) {
    if (view.batch_size == 0 || view.out_features == 0) {
        return set_err(error, "adapter train: empty batch in mse_loss_and_grad");
    }
    uint64_t count = 0;
    if (view.out_features > std::numeric_limits<uint64_t>::max() / view.batch_size) {
        return set_err(error, "adapter train: loss size overflow");
    }
    count = static_cast<uint64_t>(view.batch_size) * view.out_features;
    if (view.target == nullptr || output.size() != count) {
        return set_err(error, "adapter train: mse target/output size mismatch");
    }
    double sum = 0.0;
    for (uint64_t i = 0; i < count; ++i) {
        const double o = static_cast<double>(output[i]);
        const double t = static_cast<double>(view.target[i]);
        if (!finite_f(output[i]) || !finite_f(view.target[i])) {
            return set_err(error, "adapter train: non-finite value in mse loss");
        }
        const double d = o - t;
        sum += d * d;
    }
    loss = sum / static_cast<double>(count);
    grad_output.resize(static_cast<std::size_t>(count));
    const double factor = 2.0 / static_cast<double>(count);
    for (uint64_t i = 0; i < count; ++i) {
        grad_output[static_cast<std::size_t>(i)] = static_cast<float>(
            factor * (static_cast<double>(output[i]) -
                      static_cast<double>(view.target[i])));
    }
    if (error) error->clear();
    return true;
}

AdapterTrainer::AdapterTrainer(AdapterTrainConfig config, AdapterStack stack,
                               LinearBaseView base, AdapterTrainHooks hooks)
    : config_(std::move(config)),
      stack_(std::move(stack)),
      base_(base),
      hooks_(std::move(hooks)) {}

bool AdapterTrainer::set_data(const std::vector<AdapterTrainExample>& examples,
                              std::string* error) {
    data_.clear();
    data_set_ = false;
    in_features_ = 0;
    out_features_ = 0;
    if (examples.empty()) {
        return set_err(error, "adapter train: dataset must be non-empty");
    }
    in_features_ = examples[0].input.size();
    out_features_ = examples[0].target.size();
    if (in_features_ == 0 || out_features_ == 0) {
        return set_err(error, "adapter train: example input/target must be non-empty");
    }
    for (std::size_t i = 0; i < examples.size(); ++i) {
        const AdapterTrainExample& ex = examples[i];
        if (ex.input.size() != in_features_ || ex.target.size() != out_features_) {
            return set_err(error, "adapter train: inconsistent example dimensions");
        }
        for (float v : ex.input) {
            if (!finite_f(v)) {
                return set_err(error, "adapter train: non-finite input value");
            }
        }
        for (float v : ex.target) {
            if (!finite_f(v)) {
                return set_err(error, "adapter train: non-finite target value");
            }
        }
    }
    data_ = examples;
    data_set_ = true;
    if (error) error->clear();
    return true;
}

void AdapterTrainer::build_param_refs() {
    params_.clear();
    for (AdapterApplication& app : stack_.entries) {
        if (app.adapter == nullptr) continue;
        Adapter& ad = *app.adapter;
        for (AdapterTarget& t : ad.targets()) {
            params_.push_back(ParamRef{t.a.data(), t.grad_a.data(),
                                       static_cast<uint64_t>(t.a.size())});
            params_.push_back(ParamRef{t.b.data(), t.grad_b.data(),
                                       static_cast<uint64_t>(t.b.size())});
        }
    }
}

void AdapterTrainer::zero_all_grads() {
    for (ParamRef& p : params_) {
        if (p.grad != nullptr && p.size > 0) {
            std::fill(p.grad, p.grad + p.size, 0.0f);
        }
    }
    for (AdapterApplication& app : stack_.entries) {
        if (app.adapter != nullptr) app.adapter->zero_grad();
    }
}

bool AdapterTrainer::clip_gradients(std::string* error) {
    double norm_sq = 0.0;
    for (const ParamRef& p : params_) {
        if (p.grad == nullptr) continue;
        for (uint64_t i = 0; i < p.size; ++i) {
            float& g = p.grad[i];
            if (!finite_f(g)) {
                return set_err(error,
                               "adapter train: non-finite gradient encountered");
            }
            if (config_.grad_clip_value > 0.0f) {
                if (g > config_.grad_clip_value) g = config_.grad_clip_value;
                if (g < -config_.grad_clip_value) g = -config_.grad_clip_value;
            }
            norm_sq += static_cast<double>(g) * static_cast<double>(g);
        }
    }
    if (config_.grad_clip_norm > 0.0f) {
        const double norm = std::sqrt(norm_sq);
        if (norm > static_cast<double>(config_.grad_clip_norm) && norm > 0.0) {
            const float scale =
                static_cast<float>(static_cast<double>(config_.grad_clip_norm) / norm);
            for (ParamRef& p : params_) {
                if (p.grad == nullptr) continue;
                for (uint64_t i = 0; i < p.size; ++i) p.grad[i] *= scale;
            }
        }
    }
    return true;
}

bool AdapterTrainer::local_update(uint64_t step, float lr, std::string* error) {
    if (local_states_.size() != params_.size()) {
        return set_err(error, "adapter train: local optimizer state mismatch");
    }
    const uint64_t t = local_step_count_ + 1;
    (void)step;
    const bool adam = config_.optimizer != AdapterOptimizerKind::SGD;
    const bool decouple =
        config_.optimizer == AdapterOptimizerKind::AdamW ||
        config_.decouple_weight_decay;
    double bc1 = 1.0, bc2 = 1.0;
    if (adam) {
        bc1 = 1.0 - std::pow(static_cast<double>(config_.beta1),
                             static_cast<double>(t));
        bc2 = 1.0 - std::pow(static_cast<double>(config_.beta2),
                             static_cast<double>(t));
        if (bc1 <= 0.0 || bc2 <= 0.0) {
            return set_err(error, "adapter train: invalid bias correction");
        }
    }
    const double wd = static_cast<double>(config_.weight_decay);
    const double lrd = static_cast<double>(lr);
    for (std::size_t pi = 0; pi < params_.size(); ++pi) {
        ParamRef& p = params_[pi];
        if (p.value == nullptr || p.grad == nullptr) {
            return set_err(error, "adapter train: null local parameter pointer");
        }
        ParamState& st = local_states_[pi];
        if (st.m.size() != p.size) st.m.assign(static_cast<std::size_t>(p.size), 0.0f);
        if (st.v.size() != p.size) st.v.assign(static_cast<std::size_t>(p.size), 0.0f);
        for (uint64_t j = 0; j < p.size; ++j) {
            double val = static_cast<double>(p.value[j]);
            double g = static_cast<double>(p.grad[j]);
            if (!adam) {
                if (config_.weight_decay > 0.0f && !config_.decouple_weight_decay) {
                    g += wd * val;
                }
                if (config_.momentum > 0.0f) {
                    const double v =
                        static_cast<double>(config_.momentum) *
                            static_cast<double>(st.m[j]) +
                        g;
                    st.m[j] = static_cast<float>(v);
                    g = v;
                }
                val -= lrd * g;
                if (config_.weight_decay > 0.0f &&
                    config_.decouple_weight_decay) {
                    val -= lrd * wd * val;
                }
            } else {
                if (config_.weight_decay > 0.0f && !decouple) {
                    g += wd * val;
                }
                const double m =
                    static_cast<double>(config_.beta1) * st.m[j] +
                    (1.0 - static_cast<double>(config_.beta1)) * g;
                const double v =
                    static_cast<double>(config_.beta2) * st.v[j] +
                    (1.0 - static_cast<double>(config_.beta2)) * g * g;
                st.m[j] = static_cast<float>(m);
                st.v[j] = static_cast<float>(v);
                const double mhat = m / bc1;
                const double vhat = v / bc2;
                val -= lrd * mhat /
                       (std::sqrt(vhat > 0.0 ? vhat : 0.0) +
                        static_cast<double>(config_.eps));
                if (config_.weight_decay > 0.0f && decouple) {
                    val -= lrd * wd * val;
                }
            }
            if (!finite_d(val)) {
                return set_err(error, "adapter train: parameter became non-finite");
            }
            p.value[j] = static_cast<float>(val);
        }
    }
    ++local_step_count_;
    if (error) error->clear();
    return true;
}

bool AdapterTrainer::train(AdapterTrainStats* out_stats, std::string* error) {
    AdapterTrainStats stats;
    if (!validate_adapter_train_config(config_, error)) return false;
    if (!data_set_ || data_.empty()) {
        return set_err(error, "adapter train: no dataset configured");
    }
    const bool has_any_hook = hooks_.forward || hooks_.loss_grad || hooks_.backward;
    const bool has_all_hook =
        hooks_.forward && hooks_.loss_grad && hooks_.backward;
    if (has_any_hook && !has_all_hook) {
        return set_err(error,
                       "adapter train: forward, loss_grad, and backward hooks "
                       "must all be provided together");
    }
    use_builtin_ = !has_all_hook;

    if (stack_.entries.empty()) {
        return set_err(error, "adapter train: adapter stack is empty");
    }
    bool any_target = false;
    std::set<Adapter*> seen_adapters;
    for (AdapterApplication& app : stack_.entries) {
        if (app.adapter == nullptr) {
            return set_err(error, "adapter train: null adapter in stack");
        }
        if (!finite_f(app.weight)) {
            return set_err(error, "adapter train: non-finite stack weight");
        }
        seen_adapters.insert(app.adapter);
        const AdapterTarget* t = app.adapter->find_target_ptr(config_.module_name);
        if (t != nullptr) {
            if (t->in_features != in_features_ || t->out_features != out_features_) {
                return set_err(error,
                               "adapter train: target shape does not match dataset");
            }
            any_target = true;
        }
    }
    if (!any_target) {
        return set_err(error, "adapter train: no stack adapter targets module '" +
                                  config_.module_name + "'");
    }
    if (use_builtin_) {
        if (!validate_linear_base(base_, error)) return false;
        if (base_.in_features != in_features_ ||
            base_.out_features != out_features_) {
            return set_err(error,
                           "adapter train: base linear shape does not match dataset");
        }
    }

    build_param_refs();
    if (params_.empty()) {
        return set_err(error, "adapter train: stack has no trainable parameters");
    }
    if (local_states_.size() != params_.size()) {
        local_states_.clear();
        local_states_.resize(params_.size());
    }
    for (std::size_t i = 0; i < params_.size(); ++i) {
        ParamState& st = local_states_[i];
        if (st.m.size() != params_[i].size) {
            st.m.assign(static_cast<std::size_t>(params_[i].size), 0.0f);
        }
        if (st.v.size() != params_[i].size) {
            st.v.assign(static_cast<std::size_t>(params_[i].size), 0.0f);
        }
    }
    zero_all_grads();

    const auto start_time = std::chrono::steady_clock::now();
    auto elapsed_seconds = [&]() -> double {
        const auto now = std::chrono::steady_clock::now();
        return std::chrono::duration<double>(now - start_time).count();
    };

    uint32_t accum_micro = 0;
    double accum_loss_weighted = 0.0;
    double accum_weight = 0.0;
    double total_loss_weighted = 0.0;
    double total_weight = 0.0;
    bool stop_all = false;
    const uint64_t total_examples = static_cast<uint64_t>(data_.size());
    const uint64_t in_dim = in_features_;
    const uint64_t out_dim = out_features_;
    if (in_dim > 0 &&
        total_examples > std::numeric_limits<uint64_t>::max() / in_dim) {
        return set_err(error, "adapter train: dataset feature size overflow");
    }
    if (out_dim > 0 &&
        total_examples > std::numeric_limits<uint64_t>::max() / out_dim) {
        return set_err(error, "adapter train: dataset target size overflow");
    }

    auto perform_update = [&](std::string* err) -> bool {
        if (accum_micro == 0) return true;
        if (config_.average_microbatches && accum_micro > 1) {
            const float inv = 1.0f / static_cast<float>(accum_micro);
            for (ParamRef& p : params_) {
                if (p.grad == nullptr) continue;
                for (uint64_t i = 0; i < p.size; ++i) p.grad[i] *= inv;
            }
        }
        if (!clip_gradients(err)) return false;
        const uint64_t next_step = stats.steps + 1;
        if (hooks_.optimizer_step) {
            if (!hooks_.optimizer_step(next_step, config_.lr, stack_, config_, err)) {
                return false;
            }
        } else {
            if (!local_update(next_step, config_.lr, err)) return false;
        }
        zero_all_grads();
        if (accum_weight > 0.0) {
            total_loss_weighted += accum_loss_weighted;
            total_weight += accum_weight;
            stats.mean_loss = total_loss_weighted / total_weight;
        }
        accum_micro = 0;
        accum_loss_weighted = 0.0;
        accum_weight = 0.0;
        stats.steps = next_step;
        if (config_.max_steps != 0 && stats.steps >= config_.max_steps) {
            stats.max_steps_hit = true;
            stop_all = true;
        }
        if (hooks_.on_step &&
            stats.steps % static_cast<uint64_t>(config_.log_every_steps) == 0) {
            hooks_.on_step(stats);
        }
        if (config_.time_budget_seconds > 0.0 &&
            elapsed_seconds() >= config_.time_budget_seconds) {
            stats.time_budget_hit = true;
            stop_all = true;
        }
        return true;
    };

    for (uint32_t epoch = 0; epoch < config_.epochs && !stop_all; ++epoch) {
        std::vector<uint32_t> order(data_.size());
        std::iota(order.begin(), order.end(), 0u);
        if (config_.shuffle) {
            SplitMix64 rng(SplitMix64::mix(config_.seed, epoch));
            for (std::size_t i = order.size(); i-- > 1;) {
                const uint64_t j = rng.uniform_below(i + 1);
                std::swap(order[i], order[static_cast<std::size_t>(j)]);
            }
        }
        double epoch_loss_weighted = 0.0;
        double epoch_weight = 0.0;
        uint64_t epoch_examples = 0;
        for (uint64_t start = 0; start < total_examples; start += config_.micro_batch_size) {
            if (config_.time_budget_seconds > 0.0 &&
                elapsed_seconds() >= config_.time_budget_seconds) {
                stats.time_budget_hit = true;
                stop_all = true;
                break;
            }
            const uint32_t mb = static_cast<uint32_t>(
                std::min<uint64_t>(config_.micro_batch_size, total_examples - start));
            std::vector<float> flat_in(static_cast<std::size_t>(mb * in_dim));
            std::vector<float> flat_tgt(static_cast<std::size_t>(mb * out_dim));
            for (uint32_t j = 0; j < mb; ++j) {
                const AdapterTrainExample& ex =
                    data_[order[static_cast<std::size_t>(start + j)]];
                std::copy(ex.input.begin(), ex.input.end(),
                          flat_in.begin() + static_cast<std::ptrdiff_t>(j * in_dim));
                std::copy(ex.target.begin(), ex.target.end(),
                          flat_tgt.begin() + static_cast<std::ptrdiff_t>(j * out_dim));
            }
            AdapterTrainBatchView view;
            view.epoch = epoch;
            view.step = stats.steps + 1;
            view.microbatch = stats.microbatches;
            view.batch_size = mb;
            view.sample_offset = static_cast<uint32_t>(start);
            view.sample_count = mb;
            view.total_examples = total_examples;
            view.in_features = in_dim;
            view.out_features = out_dim;
            view.input = flat_in.data();
            view.target = flat_tgt.data();

            std::string local_err;
            std::vector<float> output;
            std::vector<float> grad_output;
            double loss = 0.0;
            FusedLinearContext ctx;
            FusedLinearOptions fopts;
            fopts.activation = dense::Activation::None;
            fopts.save_pre_activation = true;
            fopts.stack_scale = 1.0f;
            if (use_builtin_) {
                output.resize(static_cast<std::size_t>(mb * out_dim));
                if (!fused_linear_forward(base_, stack_, config_.module_name,
                                          flat_in.data(), mb, output.data(), &ctx,
                                          fopts, &local_err)) {
                    if (error) *error = "adapter train: " + local_err;
                    return false;
                }
                if (!mse_loss_and_grad(view, output, loss, grad_output,
                                       &local_err)) {
                    if (error) *error = "adapter train: " + local_err;
                    return false;
                }
                if (!fused_linear_backward(base_, stack_, config_.module_name,
                                           flat_in.data(), mb, grad_output.data(),
                                           nullptr, nullptr, nullptr, &ctx, fopts,
                                           &local_err)) {
                    if (error) *error = "adapter train: " + local_err;
                    return false;
                }
            } else {
                if (!hooks_.forward(view, output, &local_err)) {
                    if (error) *error = "adapter train: forward hook failed: " + local_err;
                    return false;
                }
                if (!hooks_.loss_grad(view, output, loss, grad_output, &local_err)) {
                    if (error) *error = "adapter train: loss hook failed: " + local_err;
                    return false;
                }
                if (grad_output.size() != output.size()) {
                    return set_err(error,
                                   "adapter train: loss hook grad_output size mismatch");
                }
                if (!hooks_.backward(view, grad_output, &local_err)) {
                    if (error) *error = "adapter train: backward hook failed: " + local_err;
                    return false;
                }
            }
            if (!finite_d(loss)) {
                return set_err(error, "adapter train: non-finite loss");
            }
            stats.last_loss = loss;
            stats.microbatches++;
            stats.examples_seen += mb;
            epoch_examples += mb;
            accum_micro++;
            accum_loss_weighted += loss * static_cast<double>(mb);
            accum_weight += static_cast<double>(mb);
            epoch_loss_weighted += loss * static_cast<double>(mb);
            epoch_weight += static_cast<double>(mb);

            if (accum_micro >= config_.grad_accum_steps) {
                if (!perform_update(error)) return false;
            }
            if (stop_all) break;
        }
        if (accum_micro > 0) {
            if (!perform_update(error)) return false;
        }
        stats.last_epoch_loss =
            epoch_weight > 0.0 ? epoch_loss_weighted / epoch_weight : 0.0;
        if (epoch_examples == total_examples) {
            stats.epochs_completed++;
            if (hooks_.on_epoch) hooks_.on_epoch(epoch, stats.last_epoch_loss);
        }
    }

    const double elapsed = elapsed_seconds();
    stats.elapsed_seconds = elapsed;
    stats.examples_per_second =
        elapsed > 0.0 ? static_cast<double>(stats.examples_seen) / elapsed : 0.0;

    // Track cumulative training steps in adapter metadata.
    if (stats.steps > 0) {
        for (Adapter* ad : seen_adapters) {
            AdapterMetadata meta = ad->metadata();
            if (meta.trained_steps >
                std::numeric_limits<uint64_t>::max() - stats.steps) {
                meta.trained_steps = std::numeric_limits<uint64_t>::max();
            } else {
                meta.trained_steps += stats.steps;
            }
            ad->set_metadata(meta, nullptr);
        }
    }
    if (out_stats) *out_stats = stats;
    if (error) error->clear();
    return true;
}

}  // namespace adapters
}  // namespace train
}  // namespace qwan
