#include "fastweight_memory.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <utility>

namespace qwan::train::fastweights {

namespace {

bool fail(FastWeightError* err, const char* code, const std::string& msg) {
    if (err != nullptr) {
        err->code = code;
        err->message = msg;
    }
    return false;
}

inline float sigmoid(float x) {
    if (x >= 0.0f) {
        const float z = std::exp(-x);
        return 1.0f / (1.0f + z);
    }
    const float z = std::exp(x);
    return z / (1.0f + z);
}

inline bool all_finite(const std::vector<float>& v) {
    for (float x : v) {
        if (!std::isfinite(x)) {
            return false;
        }
    }
    return true;
}

float l2_norm(const float* p, std::size_t n) {
    double sum = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        const double x = static_cast<double>(p[i]);
        sum += x * x;
    }
    return static_cast<float>(std::sqrt(sum));
}

bool normalize(const float* in, std::size_t n, std::vector<float>& out) {
    const float norm = l2_norm(in, n);
    out.assign(n, 0.0f);
    if (!(norm > 1.0e-12f) || !std::isfinite(norm)) {
        return false;
    }
    const float inv = 1.0f / norm;
    for (std::size_t i = 0; i < n; ++i) {
        out[i] = in[i] * inv;
    }
    return true;
}

}  // namespace

FastWeightEntry::FastWeightEntry(FastWeightEntryConfig config) : cfg_(std::move(config)) {
    initialized_ = false;
}

uint64_t FastWeightEntry::init_seed() const {
    uint64_t seed = static_cast<uint64_t>(fastweight_name_hash(cfg_.name));
    seed ^= static_cast<uint64_t>(cfg_.key_dim) * 0x9E3779B97F4A7C15ull;
    seed ^= static_cast<uint64_t>(cfg_.value_dim) << 17;
    seed ^= static_cast<uint64_t>(cfg_.hidden_dim) << 33;
    seed ^= static_cast<uint64_t>(cfg_.kind) * 0xBF58476D1CE4E5B9ull;
    return seed == 0 ? 0x123456789ABCDEF0ull : seed;
}

std::size_t FastWeightEntry::main_count() const {
    const std::size_t k = cfg_.key_dim;
    const std::size_t v = cfg_.value_dim;
    switch (cfg_.kind) {
        case FastWeightKind::LinearAssociative:
            return k * v;
        case FastWeightKind::AdapterDelta:
            return k * static_cast<std::size_t>(cfg_.rank);
        case FastWeightKind::MlpAssociative:
            return k * static_cast<std::size_t>(cfg_.hidden_dim);
    }
    return 0;
}

std::size_t FastWeightEntry::aux_count() const {
    const std::size_t v = cfg_.value_dim;
    switch (cfg_.kind) {
        case FastWeightKind::LinearAssociative:
            return 0;
        case FastWeightKind::AdapterDelta:
            return static_cast<std::size_t>(cfg_.rank) * v;
        case FastWeightKind::MlpAssociative:
            return static_cast<std::size_t>(cfg_.hidden_dim) * v;
    }
    return 0;
}

std::size_t FastWeightEntry::bias_count() const { return cfg_.value_dim; }

std::size_t FastWeightEntry::hidden_bias_count() const {
    return cfg_.kind == FastWeightKind::MlpAssociative
               ? static_cast<std::size_t>(cfg_.hidden_dim)
               : 0;
}

std::size_t FastWeightEntry::gate_count() const {
    return cfg_.write_head == WriteHead::Gated ? cfg_.key_dim : 0;
}

std::size_t FastWeightEntry::read_gate_count() const {
    return cfg_.read_head == ReadHead::Gated ? cfg_.key_dim : 0;
}

std::size_t FastWeightEntry::parameter_count() const {
    return main_count() + aux_count() + bias_count() + hidden_bias_count() +
           gate_count() + read_gate_count();
}

std::size_t FastWeightEntry::velocity_count() const {
    return cfg_.momentum > 0.0f ? parameter_count() : 0;
}

void FastWeightEntry::init_mlp_params(float limit) {
    FastWeightRng rng(init_seed());
    const std::size_t main_n = main_count();
    const std::size_t aux_n = aux_count();
    for (std::size_t i = 0; i < main_n; ++i) {
        params_[i] = rng.next_float(-limit, limit);
    }
    for (std::size_t i = 0; i < aux_n; ++i) {
        params_[main_n + i] = rng.next_float(-limit, limit);
    }
}

bool FastWeightEntry::initialize(FastWeightError* error) {
    const std::size_t total = parameter_count();
    if (total == 0 || total > (std::numeric_limits<std::size_t>::max() / sizeof(float)) / 2) {
        return fail(error, "bad_fast_weight_entry", "invalid parameter layout");
    }
    params_.assign(total, 0.0f);
    velocity_.assign(velocity_count(), 0.0f);
    if (cfg_.kind == FastWeightKind::MlpAssociative) {
        const float limit = static_cast<float>(1.0 / std::sqrt(
            static_cast<double>(std::max<std::size_t>(1, main_count() /
                                                        std::max<std::size_t>(1, cfg_.key_dim)))));
        init_mlp_params(limit);
    }
    initialized_ = true;
    if (!all_finite(params_)) {
        initialized_ = false;
        return fail(error, "bad_fast_weight_entry", "non-finite initial parameters");
    }
    return true;
}

bool FastWeightEntry::check_dimensions(const float* key, std::size_t key_len, float* out,
                                       std::size_t out_len,
                                       FastWeightError* error) const {
    if (!initialized_) {
        return fail(error, "bad_fast_weight_state", "entry is not initialized");
    }
    if (key == nullptr || out == nullptr) {
        return fail(error, "bad_fast_weight_arg", "null key or output pointer");
    }
    if (key_len != cfg_.key_dim) {
        return fail(error, "bad_fast_weight_dim", "key dimension mismatch");
    }
    if (out_len != cfg_.value_dim) {
        return fail(error, "bad_fast_weight_dim", "output dimension mismatch");
    }
    return true;
}

float FastWeightEntry::read_gate_value(const float* key) const {
    if (cfg_.read_head != ReadHead::Gated || gate_count() == 0) {
        return 1.0f;
    }
    const std::size_t offset = main_count() + aux_count() + bias_count() + hidden_bias_count() +
                               gate_count();
    double dot = 0.0;
    for (std::size_t i = 0; i < cfg_.key_dim; ++i) {
        dot += static_cast<double>(key[i]) * static_cast<double>(params_[offset + i]);
    }
    return sigmoid(static_cast<float>(dot) + cfg_.gate_bias);
}

float FastWeightEntry::write_gate_value(const float* key) const {
    if (cfg_.write_head != WriteHead::Gated || gate_count() == 0) {
        return 1.0f;
    }
    const std::size_t offset = main_count() + aux_count() + bias_count() + hidden_bias_count();
    double dot = 0.0;
    for (std::size_t i = 0; i < cfg_.key_dim; ++i) {
        dot += static_cast<double>(key[i]) * static_cast<double>(params_[offset + i]);
    }
    return sigmoid(static_cast<float>(dot) + cfg_.gate_bias);
}

bool FastWeightEntry::read_raw(const float* key, std::size_t key_len, float* out,
                               std::size_t out_len, FastWeightError* error) const {
    if (!check_dimensions(key, key_len, out, out_len, error)) {
        return false;
    }
    const std::size_t k = cfg_.key_dim;
    const std::size_t v = cfg_.value_dim;

    std::vector<float> key_buf;
    const float* q = key;
    if (cfg_.read_head == ReadHead::Normalized) {
        if (normalize(key, k, key_buf)) {
            q = key_buf.data();
        } else {
            q = key_buf.data();  // zero vector
        }
    }

    const std::size_t main_n = main_count();
    const std::size_t aux_n = aux_count();
    const std::size_t bias_off = main_n + aux_n;
    const std::size_t hidden_bias_off = bias_off + bias_count();

    for (std::size_t j = 0; j < v; ++j) {
        out[j] = 0.0f;
    }

    switch (cfg_.kind) {
        case FastWeightKind::LinearAssociative: {
            const float* M = params_.data();
            for (std::size_t i = 0; i < k; ++i) {
                const float qi = q[i];
                const float* row = M + i * v;
                for (std::size_t j = 0; j < v; ++j) {
                    out[j] += qi * row[j];
                }
            }
            break;
        }
        case FastWeightKind::AdapterDelta: {
            const std::size_t r = cfg_.rank;
            std::vector<float> tmp(r, 0.0f);
            const float* A = params_.data();
            for (std::size_t i = 0; i < k; ++i) {
                const float qi = q[i];
                const float* row = A + i * r;
                for (std::size_t a = 0; a < r; ++a) {
                    tmp[a] += qi * row[a];
                }
            }
            const float* B = params_.data() + main_n;
            for (std::size_t a = 0; a < r; ++a) {
                const float ta = tmp[a];
                const float* row = B + a * v;
                for (std::size_t j = 0; j < v; ++j) {
                    out[j] += ta * row[j];
                }
            }
            break;
        }
        case FastWeightKind::MlpAssociative: {
            const std::size_t h = cfg_.hidden_dim;
            std::vector<float> hidden(h, 0.0f);
            const float* W1 = params_.data();
            for (std::size_t a = 0; a < h; ++a) {
                double sum = static_cast<double>(params_[hidden_bias_off + a]);
                for (std::size_t i = 0; i < k; ++i) {
                    sum += static_cast<double>(q[i]) * static_cast<double>(W1[i * h + a]);
                }
                hidden[a] = std::tanh(static_cast<float>(sum));
            }
            const float* W2 = params_.data() + main_n;
            for (std::size_t a = 0; a < h; ++a) {
                const float ha = hidden[a];
                const float* row = W2 + a * v;
                for (std::size_t j = 0; j < v; ++j) {
                    out[j] += ha * row[j];
                }
            }
            break;
        }
    }

    const float scale = cfg_.weight_scale;
    for (std::size_t j = 0; j < v; ++j) {
        const float val = (out[j] + params_[bias_off + j]) * scale;
        if (!std::isfinite(val)) {
            return fail(error, "bad_fast_weight_numeric", "non-finite read result");
        }
        out[j] = val;
    }
    return true;
}

bool FastWeightEntry::read_effective(const float* key, std::size_t key_len, float* out,
                                     std::size_t out_len, FastWeightError* error) const {
    if (!read_raw(key, key_len, out, out_len, error)) {
        return false;
    }
    const float gate = read_gate_value(key);
    const float inv_temp = 1.0f / cfg_.temperature;
    for (std::size_t j = 0; j < out_len; ++j) {
        out[j] = out[j] * gate * inv_temp;
        if (!std::isfinite(out[j])) {
            return fail(error, "bad_fast_weight_numeric", "non-finite effective read");
        }
    }
    return true;
}

void FastWeightEntry::apply_update_slice(std::size_t offset, std::size_t count,
                                         const std::vector<float>& grads, float lr,
                                         bool momentum, float decay, bool clip_norm) {
    const float keep = 1.0f - lr * decay;
    for (std::size_t i = 0; i < count; ++i) {
        float g = grads[i];
        if (!std::isfinite(g)) {
            g = 0.0f;
        }
        if (momentum) {
            const float v = cfg_.momentum * velocity_[offset + i] + g;
            velocity_[offset + i] = v;
            params_[offset + i] = params_[offset + i] * keep + lr * v;
        } else {
            params_[offset + i] = params_[offset + i] * keep + lr * g;
        }
    }
    (void)clip_norm;
}

void FastWeightEntry::clip_parameter_norm() {
    if (!(cfg_.norm_bound > 0.0f)) {
        return;
    }
    const float bound = cfg_.norm_bound;
    // Clip only learned weight banks (not read/write gate vectors) to keep
    // the associative geometry stable; gates are bounded by sigmoid anyway.
    const std::size_t learn_n = main_count() + aux_count() + bias_count() + hidden_bias_count();
    if (learn_n == 0) {
        return;
    }
    const float norm = l2_norm(params_.data(), learn_n);
    if (norm > bound && norm > 0.0f) {
        const float scale = bound / norm;
        for (std::size_t i = 0; i < learn_n; ++i) {
            params_[i] *= scale;
        }
        if (!velocity_.empty()) {
            for (std::size_t i = 0; i < learn_n; ++i) {
                velocity_[i] *= scale;
            }
        }
    }
}

bool FastWeightEntry::write_step(const float* key, std::size_t key_len, const float* target,
                                 std::size_t target_len, FastWeightError* error) {
    if (!initialized_) {
        return fail(error, "bad_fast_weight_state", "entry is not initialized");
    }
    if (key == nullptr || target == nullptr) {
        return fail(error, "bad_fast_weight_arg", "null key or target pointer");
    }
    if (key_len != cfg_.key_dim || target_len != cfg_.value_dim) {
        return fail(error, "bad_fast_weight_dim", "write dimension mismatch");
    }

    const std::size_t k = cfg_.key_dim;
    const std::size_t v = cfg_.value_dim;
    const std::size_t main_n = main_count();
    const std::size_t aux_n = aux_count();
    const std::size_t bias_off = main_n + aux_n;
    const std::size_t hidden_bias_off = bias_off + bias_count();
    const std::size_t gate_off = hidden_bias_off + hidden_bias_count();
    const std::size_t read_gate_off = gate_off + gate_count();

    // Prediction (raw + effective heads/temperature) and cached hidden state.
    std::vector<float> raw(v, 0.0f);
    if (!read_raw(key, key_len, raw.data(), v, error)) {
        return false;
    }
    const float write_gate = write_gate_value(key);
    const float read_gate = read_gate_value(key);
    const float inv_temp = 1.0f / cfg_.temperature;
    const float post_gain = cfg_.weight_scale * read_gate * inv_temp;

    std::vector<float> pred(v, 0.0f);
    std::vector<float> error_v(v, 0.0f);
    double err_sq = 0.0;
    for (std::size_t j = 0; j < v; ++j) {
        pred[j] = raw[j] * read_gate * inv_temp;
        error_v[j] = target[j] - pred[j];
        err_sq += static_cast<double>(error_v[j]) * static_cast<double>(error_v[j]);
    }
    const float error_norm = static_cast<float>(std::sqrt(err_sq));
    if (!std::isfinite(error_norm)) {
        return fail(error, "bad_fast_weight_numeric", "non-finite write error");
    }
    last_error_norm_ = error_norm;
    last_loss_ = static_cast<float>(0.5 * err_sq);

    const bool use_momentum = (cfg_.rule == UpdateRule::Sgd || cfg_.rule == UpdateRule::Mlp) &&
                              cfg_.momentum > 0.0f;
    if (use_momentum && velocity_.size() != params_.size()) {
        velocity_.assign(params_.size(), 0.0f);
    }

    // Key used for the write head.
    std::vector<float> key_buf;
    const float* wkey = key;
    if (cfg_.write_head == WriteHead::Normalized) {
        if (normalize(key, k, key_buf)) {
            wkey = key_buf.data();
        } else {
            wkey = key_buf.data();
        }
    }

    const float eff_lr = cfg_.lr * (cfg_.write_head == WriteHead::Gated ? write_gate : 1.0f);
    if (eff_lr > 0.0f) {
        switch (cfg_.kind) {
            case FastWeightKind::LinearAssociative: {
                std::vector<float> grad_main(main_n, 0.0f);
                std::vector<float> grad_bias(v, 0.0f);
                for (std::size_t i = 0; i < k; ++i) {
                    const float wi = wkey[i];
                    const size_t base = i * v;
                    for (std::size_t j = 0; j < v; ++j) {
                        const float g = error_v[j] * post_gain;
                        grad_main[base + j] = wi * g;
                    }
                }
                for (std::size_t j = 0; j < v; ++j) {
                    grad_bias[j] = error_v[j] * post_gain;
                }
                apply_update_slice(0, main_n, grad_main, eff_lr, use_momentum,
                                   cfg_.decay, false);
                apply_update_slice(bias_off, v, grad_bias, eff_lr, use_momentum,
                                   cfg_.decay, false);
                break;
            }
            case FastWeightKind::AdapterDelta: {
                const std::size_t r = cfg_.rank;
                std::vector<float> tmp(r, 0.0f);
                const float* A = params_.data();
                for (std::size_t i = 0; i < k; ++i) {
                    const float wi = wkey[i];
                    const float* row = A + i * r;
                    for (std::size_t a = 0; a < r; ++a) {
                        tmp[a] += wi * row[a];
                    }
                }
                const float* B = params_.data() + main_n;
                std::vector<float> grad_main(main_n, 0.0f);
                std::vector<float> grad_aux(aux_n, 0.0f);
                std::vector<float> grad_bias(v, 0.0f);
                std::vector<float> gs(r, 0.0f);
                for (std::size_t a = 0; a < r; ++a) {
                    double sum = 0.0;
                    const float* brow = B + a * v;
                    for (std::size_t j = 0; j < v; ++j) {
                        sum += static_cast<double>(brow[j]) *
                               (static_cast<double>(error_v[j]) * post_gain);
                    }
                    gs[a] = static_cast<float>(sum);
                }
                for (std::size_t i = 0; i < k; ++i) {
                    const float wi = wkey[i];
                    const size_t base = i * r;
                    for (std::size_t a = 0; a < r; ++a) {
                        grad_main[base + a] = wi * gs[a];
                    }
                }
                for (std::size_t a = 0; a < r; ++a) {
                    const float ta = tmp[a];
                    const size_t base = a * v;
                    for (std::size_t j = 0; j < v; ++j) {
                        grad_aux[base + j] = ta * error_v[j] * post_gain;
                    }
                }
                for (std::size_t j = 0; j < v; ++j) {
                    grad_bias[j] = error_v[j] * post_gain;
                }
                apply_update_slice(0, main_n, grad_main, eff_lr, use_momentum,
                                   cfg_.decay, false);
                apply_update_slice(main_n, aux_n, grad_aux, eff_lr, use_momentum,
                                   cfg_.decay, false);
                apply_update_slice(bias_off, v, grad_bias, eff_lr, use_momentum,
                                   cfg_.decay, false);
                break;
            }
            case FastWeightKind::MlpAssociative: {
                const std::size_t h = cfg_.hidden_dim;
                std::vector<float> hidden(h, 0.0f);
                const float* W1 = params_.data();
                for (std::size_t a = 0; a < h; ++a) {
                    double sum = static_cast<double>(params_[hidden_bias_off + a]);
                    for (std::size_t i = 0; i < k; ++i) {
                        sum += static_cast<double>(wkey[i]) *
                               static_cast<double>(W1[i * h + a]);
                    }
                    hidden[a] = std::tanh(static_cast<float>(sum));
                }
                const float* W2 = params_.data() + main_n;
                std::vector<float> g_out(v, 0.0f);
                for (std::size_t j = 0; j < v; ++j) {
                    g_out[j] = error_v[j] * post_gain;
                }
                std::vector<float> grad_main(main_n, 0.0f);
                std::vector<float> grad_aux(aux_n, 0.0f);
                std::vector<float> grad_bias(v, 0.0f);
                std::vector<float> grad_hb(h, 0.0f);
                for (std::size_t a = 0; a < h; ++a) {
                    const float ha = hidden[a];
                    const float* w2row = W2 + a * v;
                    double sum = 0.0;
                    for (std::size_t j = 0; j < v; ++j) {
                        sum += static_cast<double>(w2row[j]) *
                               static_cast<double>(g_out[j]);
                        grad_aux[a * v + j] = ha * g_out[j];
                    }
                    const float dh = static_cast<float>(sum) * (1.0f - ha * ha);
                    grad_hb[a] = dh;
                    for (std::size_t i = 0; i < k; ++i) {
                        grad_main[i * h + a] = wkey[i] * dh;
                    }
                }
                for (std::size_t j = 0; j < v; ++j) {
                    grad_bias[j] = g_out[j];
                }
                apply_update_slice(0, main_n, grad_main, eff_lr, use_momentum,
                                   cfg_.decay, false);
                apply_update_slice(main_n, aux_n, grad_aux, eff_lr, use_momentum,
                                   cfg_.decay, false);
                apply_update_slice(bias_off, v, grad_bias, eff_lr, use_momentum,
                                   cfg_.decay, false);
                apply_update_slice(hidden_bias_off, h, grad_hb, eff_lr, use_momentum,
                                   cfg_.decay, false);
                break;
            }
        }

        // Write-head gate parameter update (small auxiliary learning rate to
        // keep the scalar gate well-conditioned).
        if (cfg_.write_head == WriteHead::Gated && gate_count() == k) {
            double evidence = 0.0;
            for (std::size_t j = 0; j < v; ++j) {
                evidence += static_cast<double>(error_v[j]) * static_cast<double>(raw[j]);
            }
            const float dgate = write_gate * (1.0f - write_gate) * static_cast<float>(evidence);
            const float gate_lr = 0.1f * cfg_.lr;
            for (std::size_t i = 0; i < k; ++i) {
                params_[gate_off + i] += gate_lr * dgate * key[i];
            }
        }
        // Read-head gate parameter update through the effective read output.
        if (cfg_.read_head == ReadHead::Gated && read_gate_count() == k) {
            double evidence = 0.0;
            for (std::size_t j = 0; j < v; ++j) {
                evidence += static_cast<double>(error_v[j]) *
                            static_cast<double>(raw[j] * inv_temp);
            }
            const float dgate = read_gate * (1.0f - read_gate) * static_cast<float>(evidence);
            const float gate_lr = 0.1f * cfg_.lr;
            for (std::size_t i = 0; i < k; ++i) {
                params_[read_gate_off + i] += gate_lr * dgate * key[i];
            }
        }
    }

    clip_parameter_norm();
    if (!all_finite(params_)) {
        return fail(error, "bad_fast_weight_numeric", "non-finite parameters after update");
    }
    ++step_count_;
    ++write_count_;
    return true;
}

void FastWeightEntry::reset() {
    ++generation_;
    step_count_ = 0;
    write_count_ = 0;
    read_count_ = 0;
    if (!initialized_) {
        return;
    }
    params_.assign(parameter_count(), 0.0f);
    velocity_.assign(velocity_count(), 0.0f);
    if (cfg_.kind == FastWeightKind::MlpAssociative) {
        const float limit = static_cast<float>(1.0 / std::sqrt(
            static_cast<double>(std::max<std::size_t>(
                1, main_count() / std::max<std::size_t>(1, cfg_.key_dim)))));
        init_mlp_params(limit);
    }
}

bool FastWeightEntry::clone_params_from(const FastWeightEntry& other,
                                        FastWeightError* error) {
    if (other.cfg_.key_dim != cfg_.key_dim || other.cfg_.value_dim != cfg_.value_dim ||
        other.cfg_.hidden_dim != cfg_.hidden_dim || other.cfg_.rank != cfg_.rank ||
        other.cfg_.kind != cfg_.kind || other.cfg_.write_head != cfg_.write_head ||
        other.cfg_.read_head != cfg_.read_head) {
        return fail(error, "bad_fast_weight_restore", "entry layout mismatch");
    }
    if (other.params_.size() != params_.size()) {
        return fail(error, "bad_fast_weight_restore", "parameter count mismatch");
    }
    params_ = other.params_;
    velocity_ = other.velocity_;
    if (velocity_.size() != velocity_count()) {
        velocity_.assign(velocity_count(), 0.0f);
    }
    step_count_ = other.step_count_;
    write_count_ = other.write_count_;
    read_count_ = other.read_count_;
    generation_ = other.generation_;
    initialized_ = true;
    return true;
}

uint64_t FastWeightEntry::estimate_read_flops() const {
    const uint64_t k = cfg_.key_dim;
    const uint64_t v = cfg_.value_dim;
    uint64_t ops = 0;
    switch (cfg_.kind) {
        case FastWeightKind::LinearAssociative:
            ops = 2 * k * v + v;
            break;
        case FastWeightKind::AdapterDelta:
            ops = 2 * k * static_cast<uint64_t>(cfg_.rank) +
                  2 * static_cast<uint64_t>(cfg_.rank) * v + v;
            break;
        case FastWeightKind::MlpAssociative: {
            const uint64_t h = cfg_.hidden_dim;
            ops = 2 * k * h + 8 * h + 2 * h * v + v;
            break;
        }
    }
    if (cfg_.read_head == ReadHead::Normalized) {
        ops += 3 * k;
    }
    if (cfg_.read_head == ReadHead::Gated) {
        ops += 2 * k;
    }
    return ops;
}

uint64_t FastWeightEntry::estimate_write_flops() const {
    const uint64_t k = cfg_.key_dim;
    const uint64_t v = cfg_.value_dim;
    uint64_t ops = estimate_read_flops();  // forward prediction
    switch (cfg_.kind) {
        case FastWeightKind::LinearAssociative:
            ops += 4 * k * v + 4 * v;
            break;
        case FastWeightKind::AdapterDelta: {
            const uint64_t r = cfg_.rank;
            ops += 4 * k * r + 6 * static_cast<uint64_t>(r) * v + 4 * v;
            break;
        }
        case FastWeightKind::MlpAssociative: {
            const uint64_t h = cfg_.hidden_dim;
            ops += 6 * k * h + 8 * h + 6 * h * v + 4 * v;
            break;
        }
    }
    if (cfg_.write_head == WriteHead::Normalized) {
        ops += 3 * k;
    }
    if (cfg_.write_head == WriteHead::Gated) {
        ops += 2 * k + 4 * v;
    }
    if (cfg_.read_head == ReadHead::Gated) {
        ops += 4 * v;
    }
    return ops;
}

uint64_t FastWeightEntry::estimate_reset_ops() const {
    return static_cast<uint64_t>(parameter_count() + velocity_count());
}

uint64_t FastWeightEntry::parameter_bytes() const {
    return static_cast<uint64_t>(params_.size()) * sizeof(float);
}

uint64_t FastWeightEntry::momentum_bytes() const {
    return static_cast<uint64_t>(velocity_.size()) * sizeof(float);
}

MemoryAccounting FastWeightEntry::memory_accounting() const {
    MemoryAccounting a;
    a.parameter_bytes = parameter_bytes();
    a.momentum_bytes = momentum_bytes();
    a.metadata_bytes = static_cast<uint64_t>(sizeof(FastWeightEntry)) +
                       static_cast<uint64_t>(cfg_.name.capacity());
    if (cfg_.mode == FastWeightMode::Persisted) {
        a.persisted_parameter_bytes = a.parameter_bytes + a.momentum_bytes;
    } else {
        a.ephemeral_parameter_bytes = a.parameter_bytes + a.momentum_bytes;
    }
    a.peak_total_bytes = a.total_bytes();
    return a;
}

}  // namespace qwan::train::fastweights
