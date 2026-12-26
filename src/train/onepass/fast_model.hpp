#pragma once

// A12 (Run 3) — Compact flat-parameter context model used for one-pass
// knowledge compilation.
//
// The model is a bag-of-context linear predictor:
//   h = mean(E[context_tokens])               (embedding_dim)
//   logits = h * P + bias                     (vocab_size)
// with parameters embed [V*D], proj [D*V], bias [V]. It is intentionally small
// and deterministic so a corpus can be compiled in a single pass with purely
// stdlib linear algebra; the research hypothesis is that this associative
// context->token map captures enough keyword/next-token structure to act as a
// compiled fast-weight memory (see docs/swarm/A12-report.md).

#include "types.hpp"

#include <cstdint>
#include <string>
#include <utility>
#include <vector>

namespace qwan::train::onepass {

bool validate_fast_model_config(const FastModelConfig& cfg, std::string* error = nullptr);

class FastWeightModel {
public:
    FastWeightModel() = default;

    bool initialize(const FastModelConfig& cfg, std::string* error = nullptr);
    bool initialized() const { return initialized_; }
    const FastModelConfig& config() const { return cfg_; }

    const std::vector<Parameter>& parameters() const { return params_; }
    std::vector<Parameter>& parameters() { return params_; }

    void zero_grads();

    // Fills logits [rows * vocab] from contexts. Rows with no usable context
    // yield the bias vector.
    bool forward_logits(const std::vector<PredictionRow>& rows, std::vector<float>& logits,
                        std::string* error = nullptr) const;

    // Computes mean cross-entropy and gradients. When accumulate_grads is
    // false existing parameter gradients are overwritten; otherwise gradients
    // are added.
    bool loss_and_grad(const std::vector<PredictionRow>& rows, bool accumulate_grads,
                       double* out_loss, uint64_t* out_valid_rows,
                       std::string* error = nullptr);

    // Top-k next tokens with softmax probabilities for a context.
    bool predict_topk(const std::vector<int32_t>& context, uint32_t k,
                      std::vector<std::pair<int32_t, float>>& out,
                      std::string* error = nullptr) const;

    // Copies values (not gradients) from a compatible model.
    bool copy_values_from(const FastWeightModel& other, std::string* error = nullptr);
    bool all_finite() const;

private:
    FastModelConfig cfg_;
    bool initialized_ = false;
    std::vector<Parameter> params_;

    bool check_context_rows(const std::vector<PredictionRow>& rows,
                            std::string* error) const;
};

}  // namespace qwan::train::onepass
