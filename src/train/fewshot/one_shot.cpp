#include "one_shot.hpp"

#include "../types.hpp"

#include <cmath>
#include <limits>

namespace qwan::train::fewshot {

namespace {

bool finite_vector(const std::vector<float>& v) {
    for (float x : v) {
        if (!std::isfinite(x)) return false;
    }
    return true;
}

bool charge_step(BudgetTracker* budget, std::string* error) {
    if (budget == nullptr) return true;
    BudgetUsage delta;
    delta.forward_calls = 1;
    delta.backward_calls = 1;
    delta.gradient_steps = 1;
    delta.parameter_updates = 1;
    if (!budget->can_afford(delta)) {
        if (error) *error = "few-shot budget exhausted for one-shot step";
        return false;
    }
    std::string local;
    bool ok = budget->charge_forward(1, &local) && budget->charge_backward(1, &local) &&
              budget->charge_gradient_step(1, &local) &&
              budget->charge_parameter_updates(1, &local);
    if (!ok && error) *error = local;
    return ok;
}

}  // namespace

bool validate_fast_weight_config(const FastWeightConfig& cfg, std::string* error) {
    if (cfg.input_dim == 0 || cfg.output_dim == 0) {
        if (error) *error = "fast-weight input_dim and output_dim must be >= 1";
        return false;
    }
    if (!std::isfinite(cfg.learning_rate) || cfg.learning_rate <= 0.0f) {
        if (error) *error = "fast-weight learning_rate must be finite and > 0";
        return false;
    }
    if (!std::isfinite(cfg.weight_decay) || cfg.weight_decay < 0.0f) {
        if (error) *error = "fast-weight weight_decay must be finite and >= 0";
        return false;
    }
    if (!std::isfinite(cfg.init_scale) || cfg.init_scale < 0.0f) {
        if (error) *error = "fast-weight init_scale must be finite and >= 0";
        return false;
    }
    return true;
}

bool FastWeightState::valid() const {
    return input_dim > 0 && output_dim > 0 &&
           weights.size() == static_cast<std::size_t>(input_dim) * output_dim &&
           bias.size() == output_dim && finite_vector(weights) && finite_vector(bias);
}

FastWeightState init_fast_weights(const FastWeightConfig& cfg, std::string* error) {
    FastWeightState state;
    if (!validate_fast_weight_config(cfg, error)) return state;
    state.input_dim = cfg.input_dim;
    state.output_dim = cfg.output_dim;
    const std::size_t wcount = static_cast<std::size_t>(cfg.input_dim) * cfg.output_dim;
    state.weights.assign(wcount, 0.0f);
    state.bias.assign(cfg.output_dim, 0.0f);
    if (!cfg.zero_init && cfg.init_scale > 0.0f) {
        SplitMix64 rng(SplitMix64::mix(cfg.seed, 0x1F57ULL));
        for (float& w : state.weights) w = rng.next_gaussian() * cfg.init_scale;
        for (float& b : state.bias) b = rng.next_gaussian() * cfg.init_scale;
    }
    return state;
}

bool fast_weight_predict(const FastWeightState& state,
                         const std::vector<float>& x,
                         std::vector<float>& y,
                         std::string* error) {
    y.clear();
    if (!state.valid()) {
        if (error) *error = "fast-weight state is invalid";
        return false;
    }
    if (x.size() != state.input_dim) {
        if (error) *error = "fast-weight input dimension mismatch";
        return false;
    }
    if (!finite_vector(x)) {
        if (error) *error = "fast-weight input contains non-finite value";
        return false;
    }
    y.assign(state.output_dim, 0.0f);
    for (uint32_t o = 0; o < state.output_dim; ++o) {
        const float* row = &state.weights[static_cast<std::size_t>(o) * state.input_dim];
        double sum = static_cast<double>(state.bias[o]);
        for (uint32_t i = 0; i < state.input_dim; ++i) {
            sum += static_cast<double>(row[i]) * static_cast<double>(x[i]);
        }
        y[o] = static_cast<float>(sum);
    }
    return true;
}

bool fast_weight_step(FastWeightState& state,
                      const std::vector<float>& x,
                      const std::vector<float>& target,
                      const FastWeightConfig& cfg,
                      BudgetTracker* budget,
                      std::string* error) {
    if (!validate_fast_weight_config(cfg, error)) return false;
    if (!state.valid()) {
        if (error) *error = "fast-weight state is invalid";
        return false;
    }
    if (state.input_dim != cfg.input_dim || state.output_dim != cfg.output_dim) {
        if (error) *error = "fast-weight state does not match config dimensions";
        return false;
    }
    if (x.size() != state.input_dim || target.size() != state.output_dim) {
        if (error) *error = "fast-weight step input/target dimension mismatch";
        return false;
    }
    if (!finite_vector(x) || !finite_vector(target)) {
        if (error) *error = "fast-weight step received non-finite value";
        return false;
    }
    if (!charge_step(budget, error)) return false;

    std::vector<float> pred;
    if (!fast_weight_predict(state, x, pred, error)) return false;
    const double lr = static_cast<double>(cfg.learning_rate);
    const double decay = 1.0 - lr * static_cast<double>(cfg.weight_decay);
    for (uint32_t o = 0; o < state.output_dim; ++o) {
        const double err = static_cast<double>(target[o]) - static_cast<double>(pred[o]);
        if (!std::isfinite(err)) {
            if (error) *error = "fast-weight error became non-finite";
            return false;
        }
        float* row = &state.weights[static_cast<std::size_t>(o) * state.input_dim];
        for (uint32_t i = 0; i < state.input_dim; ++i) {
            const double updated = static_cast<double>(row[i]) * decay +
                                   lr * err * static_cast<double>(x[i]);
            row[i] = static_cast<float>(updated);
        }
        state.bias[o] = static_cast<float>(static_cast<double>(state.bias[o]) * decay +
                                           lr * err);
    }
    return true;
}

bool fast_weight_mse(const FastWeightState& state,
                     const std::vector<std::vector<float>>& inputs,
                     const std::vector<std::vector<float>>& targets,
                     double* out_mse,
                     std::string* error) {
    if (out_mse == nullptr) {
        if (error) *error = "fast_weight_mse output pointer is null";
        return false;
    }
    *out_mse = 0.0;
    if (inputs.empty() || inputs.size() != targets.size()) {
        if (error) *error = "fast_weight_mse inputs/targets are empty or mismatched";
        return false;
    }
    double total = 0.0;
    std::size_t count = 0;
    for (std::size_t n = 0; n < inputs.size(); ++n) {
        if (targets[n].size() != state.output_dim) {
            if (error) *error = "fast_weight_mse target dimension mismatch";
            return false;
        }
        std::vector<float> pred;
        if (!fast_weight_predict(state, inputs[n], pred, error)) return false;
        for (uint32_t o = 0; o < state.output_dim; ++o) {
            const double diff = static_cast<double>(pred[o]) - static_cast<double>(targets[n][o]);
            total += diff * diff;
            ++count;
        }
    }
    if (count == 0) {
        if (error) *error = "fast_weight_mse has no elements";
        return false;
    }
    *out_mse = total / static_cast<double>(count);
    return true;
}

bool validate_lora_config(const LoRAConfig& cfg, std::string* error) {
    if (cfg.in_dim == 0 || cfg.out_dim == 0 || cfg.rank == 0) {
        if (error) *error = "LoRA in_dim, out_dim and rank must be >= 1";
        return false;
    }
    if (!std::isfinite(cfg.alpha) || cfg.alpha <= 0.0f) {
        if (error) *error = "LoRA alpha must be finite and > 0";
        return false;
    }
    if (!std::isfinite(cfg.init_std) || cfg.init_std < 0.0f) {
        if (error) *error = "LoRA init_std must be finite and >= 0";
        return false;
    }
    if (!std::isfinite(cfg.weight_decay) || cfg.weight_decay < 0.0f) {
        if (error) *error = "LoRA weight_decay must be finite and >= 0";
        return false;
    }
    return true;
}

bool LoRAAdapter::valid() const {
    return in_dim > 0 && out_dim > 0 && rank > 0 &&
           A.size() == static_cast<std::size_t>(rank) * in_dim &&
           B.size() == static_cast<std::size_t>(out_dim) * rank &&
           finite_vector(A) && finite_vector(B) && std::isfinite(alpha);
}

LoRAAdapter init_lora(const LoRAConfig& cfg, std::string* error) {
    LoRAAdapter adapter;
    if (!validate_lora_config(cfg, error)) return adapter;
    adapter.in_dim = cfg.in_dim;
    adapter.out_dim = cfg.out_dim;
    adapter.rank = cfg.rank;
    adapter.alpha = cfg.alpha;
    adapter.A.assign(static_cast<std::size_t>(cfg.rank) * cfg.in_dim, 0.0f);
    adapter.B.assign(static_cast<std::size_t>(cfg.out_dim) * cfg.rank, 0.0f);
    SplitMix64 rng_a(SplitMix64::mix(cfg.seed, 0xA11ULL));
    for (float& a : adapter.A) a = rng_a.next_gaussian() * cfg.init_std;
    if (!cfg.init_b_zero) {
        SplitMix64 rng_b(SplitMix64::mix(cfg.seed, 0xB22ULL));
        for (float& b : adapter.B) b = rng_b.next_gaussian() * cfg.init_std;
    }
    return adapter;
}

bool lora_forward_delta(const LoRAAdapter& adapter,
                        const std::vector<float>& x,
                        std::vector<float>& delta,
                        std::string* error) {
    delta.clear();
    if (!adapter.valid()) {
        if (error) *error = "LoRA adapter is invalid";
        return false;
    }
    if (x.size() != adapter.in_dim) {
        if (error) *error = "LoRA input dimension mismatch";
        return false;
    }
    if (!finite_vector(x)) {
        if (error) *error = "LoRA input contains non-finite value";
        return false;
    }
    std::vector<double> z(adapter.rank, 0.0);
    for (uint32_t r = 0; r < adapter.rank; ++r) {
        const float* row = &adapter.A[static_cast<std::size_t>(r) * adapter.in_dim];
        double sum = 0.0;
        for (uint32_t i = 0; i < adapter.in_dim; ++i) {
            sum += static_cast<double>(row[i]) * static_cast<double>(x[i]);
        }
        z[r] = sum;
    }
    delta.assign(adapter.out_dim, 0.0f);
    const double scale = static_cast<double>(adapter.scale());
    for (uint32_t o = 0; o < adapter.out_dim; ++o) {
        const float* row = &adapter.B[static_cast<std::size_t>(o) * adapter.rank];
        double sum = 0.0;
        for (uint32_t r = 0; r < adapter.rank; ++r) {
            sum += static_cast<double>(row[r]) * z[r];
        }
        delta[o] = static_cast<float>(scale * sum);
    }
    return true;
}

bool lora_accumulate_grad(const LoRAAdapter& adapter,
                          const std::vector<float>& x,
                          const std::vector<float>& grad_delta,
                          std::vector<float>& grad_A,
                          std::vector<float>& grad_B,
                          std::string* error) {
    if (!adapter.valid()) {
        if (error) *error = "LoRA adapter is invalid";
        return false;
    }
    if (x.size() != adapter.in_dim || grad_delta.size() != adapter.out_dim) {
        if (error) *error = "LoRA gradient dimension mismatch";
        return false;
    }
    if (!finite_vector(x) || !finite_vector(grad_delta)) {
        if (error) *error = "LoRA gradient received non-finite value";
        return false;
    }
    if (grad_A.size() != adapter.A.size() || grad_B.size() != adapter.B.size()) {
        if (error) *error = "LoRA gradient buffer size mismatch";
        return false;
    }
    const double scale = static_cast<double>(adapter.scale());
    std::vector<double> z(adapter.rank, 0.0);
    for (uint32_t r = 0; r < adapter.rank; ++r) {
        const float* row = &adapter.A[static_cast<std::size_t>(r) * adapter.in_dim];
        double sum = 0.0;
        for (uint32_t i = 0; i < adapter.in_dim; ++i) {
            sum += static_cast<double>(row[i]) * static_cast<double>(x[i]);
        }
        z[r] = sum;
    }
    // grad_B[o, r] += scale * grad_delta[o] * z[r]
    for (uint32_t o = 0; o < adapter.out_dim; ++o) {
        for (uint32_t r = 0; r < adapter.rank; ++r) {
            const std::size_t idx = static_cast<std::size_t>(o) * adapter.rank + r;
            grad_B[idx] = static_cast<float>(static_cast<double>(grad_B[idx]) +
                                             scale * static_cast<double>(grad_delta[o]) * z[r]);
        }
    }
    // grad_z[r] = scale * sum_o B[o, r] * grad_delta[o]
    std::vector<double> grad_z(adapter.rank, 0.0);
    for (uint32_t o = 0; o < adapter.out_dim; ++o) {
        for (uint32_t r = 0; r < adapter.rank; ++r) {
            const std::size_t idx = static_cast<std::size_t>(o) * adapter.rank + r;
            grad_z[r] += scale * static_cast<double>(adapter.B[idx]) *
                         static_cast<double>(grad_delta[o]);
        }
    }
    // grad_A[r, i] += grad_z[r] * x[i]
    for (uint32_t r = 0; r < adapter.rank; ++r) {
        for (uint32_t i = 0; i < adapter.in_dim; ++i) {
            const std::size_t idx = static_cast<std::size_t>(r) * adapter.in_dim + i;
            grad_A[idx] = static_cast<float>(static_cast<double>(grad_A[idx]) +
                                             grad_z[r] * static_cast<double>(x[i]));
        }
    }
    return true;
}

bool lora_one_shot_step(LoRAAdapter& adapter,
                        const std::vector<float>& x,
                        const std::vector<float>& grad_delta,
                        float learning_rate,
                        float weight_decay,
                        BudgetTracker* budget,
                        std::string* error) {
    if (!adapter.valid()) {
        if (error) *error = "LoRA adapter is invalid";
        return false;
    }
    if (!std::isfinite(learning_rate) || learning_rate <= 0.0f) {
        if (error) *error = "LoRA learning_rate must be finite and > 0";
        return false;
    }
    if (weight_decay < 0.0f) weight_decay = 0.0f;
    if (!std::isfinite(weight_decay)) {
        if (error) *error = "LoRA weight_decay must be finite";
        return false;
    }
    std::vector<float> grad_A(adapter.A.size(), 0.0f);
    std::vector<float> grad_B(adapter.B.size(), 0.0f);
    if (!lora_accumulate_grad(adapter, x, grad_delta, grad_A, grad_B, error)) return false;
    if (!charge_step(budget, error)) return false;
    const double lr = static_cast<double>(learning_rate);
    const double wd = static_cast<double>(weight_decay);
    for (std::size_t i = 0; i < adapter.A.size(); ++i) {
        const double updated = static_cast<double>(adapter.A[i]) -
                               lr * (static_cast<double>(grad_A[i]) + wd * static_cast<double>(adapter.A[i]));
        adapter.A[i] = static_cast<float>(updated);
    }
    for (std::size_t i = 0; i < adapter.B.size(); ++i) {
        const double updated = static_cast<double>(adapter.B[i]) -
                               lr * (static_cast<double>(grad_B[i]) + wd * static_cast<double>(adapter.B[i]));
        adapter.B[i] = static_cast<float>(updated);
    }
    return true;
}

bool lora_merge_into(const LoRAAdapter& adapter,
                     std::vector<float>& base_weights,
                     std::string* error) {
    if (!adapter.valid()) {
        if (error) *error = "LoRA adapter is invalid";
        return false;
    }
    const std::size_t expected = static_cast<std::size_t>(adapter.out_dim) * adapter.in_dim;
    if (base_weights.size() != expected) {
        if (error) *error = "LoRA merge base weight size mismatch";
        return false;
    }
    if (!finite_vector(base_weights)) {
        if (error) *error = "LoRA merge base weights contain non-finite value";
        return false;
    }
    const double scale = static_cast<double>(adapter.scale());
    for (uint32_t o = 0; o < adapter.out_dim; ++o) {
        for (uint32_t i = 0; i < adapter.in_dim; ++i) {
            double sum = 0.0;
            for (uint32_t r = 0; r < adapter.rank; ++r) {
                const double b = static_cast<double>(adapter.B[static_cast<std::size_t>(o) * adapter.rank + r]);
                const double a = static_cast<double>(adapter.A[static_cast<std::size_t>(r) * adapter.in_dim + i]);
                sum += b * a;
            }
            const std::size_t idx = static_cast<std::size_t>(o) * adapter.in_dim + i;
            base_weights[idx] = static_cast<float>(static_cast<double>(base_weights[idx]) + scale * sum);
        }
    }
    return true;
}

bool lora_support_deltas(const LoRAAdapter& adapter,
                         const std::vector<std::vector<float>>& support_embeddings,
                         std::vector<std::vector<float>>& deltas,
                         std::string* error) {
    deltas.clear();
    deltas.reserve(support_embeddings.size());
    for (const auto& emb : support_embeddings) {
        std::vector<float> d;
        if (!lora_forward_delta(adapter, emb, d, error)) {
            deltas.clear();
            return false;
        }
        deltas.push_back(std::move(d));
    }
    return true;
}

}  // namespace qwan::train::fewshot
