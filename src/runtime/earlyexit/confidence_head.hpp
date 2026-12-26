#pragma once

// Per-layer confidence / exit heads. A head maps the residual-stream hidden
// state at a layer to either a scalar confidence logit or a class/vocabulary
// logit vector. Two architectures are supported:
//
//   Linear: logits = W1 * x + b1                        W1: [out, in]
//   MLP:    h      = act(W1 * x + b1)                   W1: [hidden, in]
//           logits = W2 * h + b2                        W2: [out, hidden]
//
// All weights are contiguous row-major float32, matching the runtime ops
// conventions in src/runtime/ops and src/runtime/attention.

#include <cstddef>
#include <cstdint>
#include <vector>

#include "types.hpp"

namespace qwan {
namespace runtime {
namespace earlyexit {

enum class HeadKind : int {
    Linear = 0,
    MLP = 1,
};

struct HeadConfig {
    HeadKind kind = HeadKind::Linear;
    uint32_t input_dim = 0;
    uint32_t hidden_dim = 0;  // MLP only
    uint32_t output_dim = 1;
    Activation activation = Activation::ReLU;  // MLP hidden activation
    bool bias = true;

    Status validate() const;
    uint64_t parameter_count() const;
};

inline bool operator==(const HeadConfig& a, const HeadConfig& b) {
    return a.kind == b.kind && a.input_dim == b.input_dim &&
           a.hidden_dim == b.hidden_dim && a.output_dim == b.output_dim &&
           a.activation == b.activation && a.bias == b.bias;
}

inline bool operator!=(const HeadConfig& a, const HeadConfig& b) {
    return !(a == b);
}

struct HeadWeights {
    std::vector<float> w1;  // [output_dim, input_dim] linear; [hidden, input] MLP
    std::vector<float> b1;  // [output_dim] linear; [hidden] MLP (empty if !bias)
    std::vector<float> w2;  // MLP only: [output_dim, hidden]
    std::vector<float> b2;  // MLP only: [output_dim] (empty if !bias)

    bool matches(const HeadConfig& cfg) const;
};

class ConfidenceHead {
public:
    ConfidenceHead() = default;
    explicit ConfidenceHead(const HeadConfig& cfg) : config_(cfg) {}

    // Allocates zero-initialized weights matching the config.
    Status initialize(const HeadConfig& cfg);

    // Deterministic small random initialization using a local xorshift32 and
    // Box-Muller normal samples; no global RNG state is touched. The scale is
    // 1/sqrt(fan_in) for linear/first-MLP layers and 1/sqrt(hidden) for W2.
    Status initialize_deterministic(const HeadConfig& cfg, uint32_t seed,
                                    float scale_multiplier = 1.0f);

    // Installs externally supplied weights after validating shapes.
    Status set_weights(const HeadConfig& cfg, const HeadWeights& weights);

    const HeadConfig& config() const { return config_; }
    const HeadWeights& weights() const { return weights_; }
    HeadWeights& mutable_weights() { return weights_; }
    bool initialized() const { return initialized_; }

    // Forward pass with explicit runtime dimensions. `logits` must hold at
    // least config().output_dim floats. If hidden_out is non-null it receives
    // the MLP post-activation vector (length hidden_dim), or is untouched for
    // linear heads.
    Status forward(const float* input, std::size_t input_dim, float* logits,
                   std::size_t output_dim,
                   std::vector<float>* hidden_out = nullptr) const;

    // Detailed forward pass used by training: returns both pre-activation
    // (`hidden_pre`) and post-activation (`hidden_post`) MLP vectors.
    Status forward_detailed(const float* input, std::size_t input_dim,
                            float* logits, std::size_t output_dim,
                            std::vector<float>* hidden_pre,
                            std::vector<float>* hidden_post) const;

    // Convenience: forward plus softmax max probability. On error returns a
    // negative value (e.g. -1.0f) and leaves the head reusable.
    float confidence(const float* input, std::size_t input_dim,
                     float temperature = 1.0f) const;

    // Convenience: compute logits and return argmax index (or -1 on error).
    int argmax(const float* input, std::size_t input_dim) const;

private:
    HeadConfig config_;
    HeadWeights weights_;
    bool initialized_ = false;
};

// Collection of optional per-layer heads. Layers without a head return
// Status::Unsupported from forward/confidence and can never trigger a
// confidence-based exit (the policy treats them as non-exitable unless forced).
class PerLayerExitHeads {
public:
    PerLayerExitHeads() = default;
    explicit PerLayerExitHeads(int num_layers);

    Status init(int num_layers);
    int num_layers() const { return static_cast<int>(heads_.size()); }

    // Adds/replaces the head for `layer`. Validates the config and allocates
    // deterministic weights from `seed` (seed 0 => zero-initialized).
    Status add_head(int layer, const HeadConfig& cfg, uint32_t seed = 0);

    // Installs a head with explicit weights.
    Status set_head(int layer, const HeadConfig& cfg, const HeadWeights& weights);

    bool has_head(int layer) const;
    const ConfidenceHead* head(int layer) const;
    ConfidenceHead* mutable_head(int layer);

    Status forward(int layer, const float* input, std::size_t input_dim,
                   float* logits, std::size_t output_dim,
                   std::vector<float>* hidden_out = nullptr) const;

    float confidence(int layer, const float* input, std::size_t input_dim,
                     float temperature = 1.0f) const;

    std::vector<int> head_layers() const;
    uint64_t total_parameter_count() const;

private:
    std::vector<ConfidenceHead> heads_;
    std::vector<uint8_t> present_;
};

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
