#include "confidence_head.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <utility>

namespace qwan {
namespace runtime {
namespace earlyexit {

namespace {

struct XorShift32 {
    uint32_t state;

    explicit XorShift32(uint32_t seed)
        : state(seed == 0 ? 0x9e3779b9u : seed) {}

    uint32_t next() {
        uint32_t x = state;
        x ^= x << 13;
        x ^= x >> 17;
        x ^= x << 5;
        state = x;
        return x;
    }

    // Uniform in (0, 1).
    float uniform() {
        const uint32_t v = next() >> 8;  // 24 bits
        return (static_cast<float>(v) + 0.5f) * (1.0f / 16777216.0f);
    }

    float normal() {
        float u1 = uniform();
        float u2 = uniform();
        const float two_pi = 6.28318530717958647692f;
        return std::sqrt(-2.0f * std::log(u1)) * std::cos(two_pi * u2);
    }
};

float stable_max_probability(const float* logits, std::size_t n,
                             float temperature) {
    if (logits == nullptr || n == 0) return -1.0f;
    if (!(temperature > 0.0f) || !is_finite_float(temperature)) {
        temperature = 1.0f;
    }
    float max_v = -std::numeric_limits<float>::infinity();
    for (std::size_t i = 0; i < n; ++i) {
        float v = logits[i];
        if (v != v) return -1.0f;  // NaN
        if (v > max_v) max_v = v;
    }
    if (!std::isfinite(max_v)) {
        return 0.0f;
    }
    double denom = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        double d = std::exp(static_cast<double>((logits[i] - max_v) / temperature));
        denom += d;
    }
    if (!(denom > 0.0) || !std::isfinite(denom)) return -1.0f;
    return static_cast<float>(1.0 / denom);
}

}  // namespace

Status HeadConfig::validate() const {
    if (input_dim == 0 || output_dim == 0) return Status::InvalidArgument;
    if (kind == HeadKind::MLP && hidden_dim == 0) return Status::InvalidArgument;
    if (kind != HeadKind::Linear && kind != HeadKind::MLP)
        return Status::InvalidArgument;
    return Status::Ok;
}

uint64_t HeadConfig::parameter_count() const {
    uint64_t count = 0;
    if (kind == HeadKind::MLP) {
        count += static_cast<uint64_t>(hidden_dim) * input_dim;
        if (bias) count += hidden_dim;
        count += static_cast<uint64_t>(output_dim) * hidden_dim;
        if (bias) count += output_dim;
    } else {
        count += static_cast<uint64_t>(output_dim) * input_dim;
        if (bias) count += output_dim;
    }
    return count;
}

bool HeadWeights::matches(const HeadConfig& cfg) const {
    if (cfg.validate() != Status::Ok) return false;
    if (cfg.kind == HeadKind::MLP) {
        if (w1.size() != static_cast<std::size_t>(cfg.hidden_dim) * cfg.input_dim)
            return false;
        if (w2.size() != static_cast<std::size_t>(cfg.output_dim) * cfg.hidden_dim)
            return false;
        if (cfg.bias) {
            if (b1.size() != cfg.hidden_dim) return false;
            if (b2.size() != cfg.output_dim) return false;
        } else if (!b1.empty() || !b2.empty()) {
            return false;
        }
    } else {
        if (w1.size() != static_cast<std::size_t>(cfg.output_dim) * cfg.input_dim)
            return false;
        if (cfg.bias) {
            if (b1.size() != cfg.output_dim) return false;
        } else if (!b1.empty()) {
            return false;
        }
        if (!w2.empty() || !b2.empty()) return false;
    }
    return true;
}

Status ConfidenceHead::initialize(const HeadConfig& cfg) {
    Status st = cfg.validate();
    if (st != Status::Ok) return st;

    HeadWeights w;
    if (cfg.kind == HeadKind::MLP) {
        w.w1.assign(static_cast<std::size_t>(cfg.hidden_dim) * cfg.input_dim, 0.0f);
        w.w2.assign(static_cast<std::size_t>(cfg.output_dim) * cfg.hidden_dim, 0.0f);
        if (cfg.bias) {
            w.b1.assign(cfg.hidden_dim, 0.0f);
            w.b2.assign(cfg.output_dim, 0.0f);
        }
    } else {
        w.w1.assign(static_cast<std::size_t>(cfg.output_dim) * cfg.input_dim, 0.0f);
        if (cfg.bias) w.b1.assign(cfg.output_dim, 0.0f);
    }
    config_ = cfg;
    weights_ = std::move(w);
    initialized_ = true;
    return Status::Ok;
}

Status ConfidenceHead::initialize_deterministic(const HeadConfig& cfg,
                                               uint32_t seed,
                                               float scale_multiplier) {
    Status st = initialize(cfg);
    if (st != Status::Ok) return st;
    if (seed == 0) return Status::Ok;  // zero init requested

    XorShift32 rng(seed);
    float mult = scale_multiplier;
    if (!(mult > 0.0f) || !is_finite_float(mult)) mult = 1.0f;

    if (cfg.kind == HeadKind::MLP) {
        float scale1 = mult / std::sqrt(static_cast<float>(cfg.input_dim));
        for (float& v : weights_.w1) v = rng.normal() * scale1;
        float scale2 = mult / std::sqrt(static_cast<float>(cfg.hidden_dim));
        for (float& v : weights_.w2) v = rng.normal() * scale2;
    } else {
        float scale = mult / std::sqrt(static_cast<float>(cfg.input_dim));
        for (float& v : weights_.w1) v = rng.normal() * scale;
    }
    return Status::Ok;
}

Status ConfidenceHead::set_weights(const HeadConfig& cfg,
                                   const HeadWeights& weights) {
    Status st = cfg.validate();
    if (st != Status::Ok) return st;
    if (!weights.matches(cfg)) return Status::ShapeMismatch;
    config_ = cfg;
    weights_ = weights;
    initialized_ = true;
    return Status::Ok;
}

Status ConfidenceHead::forward(const float* input, std::size_t input_dim,
                               float* logits, std::size_t output_dim,
                               std::vector<float>* hidden_out) const {
    return forward_detailed(input, input_dim, logits, output_dim, nullptr,
                            hidden_out);
}

Status ConfidenceHead::forward_detailed(const float* input,
                                        std::size_t input_dim, float* logits,
                                        std::size_t output_dim,
                                        std::vector<float>* hidden_pre,
                                        std::vector<float>* hidden_post) const {
    if (!initialized_) return Status::InvalidState;
    if (input == nullptr || logits == nullptr) return Status::InvalidArgument;
    if (input_dim != config_.input_dim || output_dim != config_.output_dim)
        return Status::ShapeMismatch;
    if (!weights_.matches(config_)) return Status::InvalidState;

    if (config_.kind == HeadKind::Linear) {
        const std::size_t out = config_.output_dim;
        const std::size_t in = config_.input_dim;
        for (std::size_t o = 0; o < out; ++o) {
            double acc = config_.bias ? static_cast<double>(weights_.b1[o]) : 0.0;
            const float* row = weights_.w1.data() + o * in;
            for (std::size_t i = 0; i < in; ++i) {
                acc += static_cast<double>(row[i]) * static_cast<double>(input[i]);
            }
            logits[o] = static_cast<float>(acc);
        }
        return Status::Ok;
    }

    // MLP forward.
    const std::size_t hidden = config_.hidden_dim;
    const std::size_t in = config_.input_dim;
    const std::size_t out = config_.output_dim;
    std::vector<float> local_pre;
    std::vector<float> local_post;
    if (hidden_pre == nullptr) hidden_pre = &local_pre;
    if (hidden_post == nullptr) hidden_post = &local_post;
    hidden_pre->resize(hidden);
    hidden_post->resize(hidden);

    for (std::size_t h = 0; h < hidden; ++h) {
        double acc = config_.bias ? static_cast<double>(weights_.b1[h]) : 0.0;
        const float* row = weights_.w1.data() + h * in;
        for (std::size_t i = 0; i < in; ++i) {
            acc += static_cast<double>(row[i]) * static_cast<double>(input[i]);
        }
        float pre = static_cast<float>(acc);
        (*hidden_pre)[h] = pre;
        (*hidden_post)[h] = activation_apply(config_.activation, pre);
    }

    for (std::size_t o = 0; o < out; ++o) {
        double acc = config_.bias ? static_cast<double>(weights_.b2[o]) : 0.0;
        const float* row = weights_.w2.data() + o * hidden;
        for (std::size_t h = 0; h < hidden; ++h) {
            acc += static_cast<double>(row[h]) *
                   static_cast<double>((*hidden_post)[h]);
        }
        logits[o] = static_cast<float>(acc);
    }
    return Status::Ok;
}

float ConfidenceHead::confidence(const float* input, std::size_t input_dim,
                                 float temperature) const {
    if (!initialized_) return -1.0f;
    if (input_dim != config_.input_dim) return -1.0f;
    std::vector<float> logits(config_.output_dim);
    if (forward(input, input_dim, logits.data(), logits.size()) != Status::Ok)
        return -1.0f;
    return stable_max_probability(logits.data(), logits.size(), temperature);
}

int ConfidenceHead::argmax(const float* input, std::size_t input_dim) const {
    if (!initialized_) return -1;
    if (input_dim != config_.input_dim) return -1;
    std::vector<float> logits(config_.output_dim);
    if (forward(input, input_dim, logits.data(), logits.size()) != Status::Ok)
        return -1;
    int best = -1;
    float best_v = -std::numeric_limits<float>::infinity();
    for (std::size_t i = 0; i < logits.size(); ++i) {
        if (logits[i] > best_v) {
            best_v = logits[i];
            best = static_cast<int>(i);
        }
    }
    return best;
}

PerLayerExitHeads::PerLayerExitHeads(int num_layers) {
    if (num_layers > 0) {
        heads_.resize(static_cast<std::size_t>(num_layers));
        present_.assign(static_cast<std::size_t>(num_layers), 0);
    }
}

Status PerLayerExitHeads::init(int num_layers) {
    if (num_layers <= 0) return Status::InvalidArgument;
    heads_.assign(static_cast<std::size_t>(num_layers), ConfidenceHead());
    present_.assign(static_cast<std::size_t>(num_layers), 0);
    return Status::Ok;
}

Status PerLayerExitHeads::add_head(int layer, const HeadConfig& cfg,
                                   uint32_t seed) {
    if (layer < 0 || layer >= static_cast<int>(heads_.size()))
        return Status::OutOfRange;
    ConfidenceHead h;
    Status st = h.initialize_deterministic(cfg, seed);
    if (st != Status::Ok) return st;
    heads_[static_cast<std::size_t>(layer)] = std::move(h);
    present_[static_cast<std::size_t>(layer)] = 1;
    return Status::Ok;
}

Status PerLayerExitHeads::set_head(int layer, const HeadConfig& cfg,
                                   const HeadWeights& weights) {
    if (layer < 0 || layer >= static_cast<int>(heads_.size()))
        return Status::OutOfRange;
    ConfidenceHead h;
    Status st = h.set_weights(cfg, weights);
    if (st != Status::Ok) return st;
    heads_[static_cast<std::size_t>(layer)] = std::move(h);
    present_[static_cast<std::size_t>(layer)] = 1;
    return Status::Ok;
}

bool PerLayerExitHeads::has_head(int layer) const {
    if (layer < 0 || layer >= static_cast<int>(present_.size())) return false;
    return present_[static_cast<std::size_t>(layer)] != 0;
}

const ConfidenceHead* PerLayerExitHeads::head(int layer) const {
    if (!has_head(layer)) return nullptr;
    return &heads_[static_cast<std::size_t>(layer)];
}

ConfidenceHead* PerLayerExitHeads::mutable_head(int layer) {
    if (!has_head(layer)) return nullptr;
    return &heads_[static_cast<std::size_t>(layer)];
}

Status PerLayerExitHeads::forward(int layer, const float* input,
                                  std::size_t input_dim, float* logits,
                                  std::size_t output_dim,
                                  std::vector<float>* hidden_out) const {
    const ConfidenceHead* h = head(layer);
    if (h == nullptr) return Status::Unsupported;
    return h->forward(input, input_dim, logits, output_dim, hidden_out);
}

float PerLayerExitHeads::confidence(int layer, const float* input,
                                    std::size_t input_dim,
                                    float temperature) const {
    const ConfidenceHead* h = head(layer);
    if (h == nullptr) return -1.0f;
    return h->confidence(input, input_dim, temperature);
}

std::vector<int> PerLayerExitHeads::head_layers() const {
    std::vector<int> out;
    for (int i = 0; i < static_cast<int>(present_.size()); ++i) {
        if (present_[static_cast<std::size_t>(i)] != 0) out.push_back(i);
    }
    return out;
}

uint64_t PerLayerExitHeads::total_parameter_count() const {
    uint64_t total = 0;
    for (int i = 0; i < static_cast<int>(present_.size()); ++i) {
        if (present_[static_cast<std::size_t>(i)] != 0) {
            total += heads_[static_cast<std::size_t>(i)].config().parameter_count();
        }
    }
    return total;
}

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
