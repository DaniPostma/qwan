#pragma once

#include "types.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::distill {

// Lowercase, '-'/'_' -> '.', collapse duplicate dots, strip common wrappers
// ("module.", "model.", "transformer.", "encoder.", "decoder.") repeatedly.
std::string normalize_layer_name(const std::string& name);

// Extract the last decimal integer group from a layer name (e.g.
// "blocks.3.attn" -> 3). Returns false when no digits are present.
bool parse_layer_index(const std::string& name, uint32_t* index);

// Resolve a mapping entry for a student/teacher layer name. Exact normalized
// matches win; otherwise a unique suffix match (teacher "layer.0" matches
// entry "blocks.0") is accepted. Returns nullptr when unmapped.
const LayerMapEntry* find_layer_map(const LayerMapping& mapping,
                                    const std::string& teacher_name,
                                    const std::string& student_name);

// Deterministic hint schedule. Starts at 0 when warmup_steps > 0, ramps
// linearly to base at step == warmup_steps, stays flat, then (if
// decay_start > 0) linearly decays to 0 over decay_steps. step is 0-based.
float hint_weight_at_step(const DistillationConfig& cfg, float base_weight,
                          uint64_t step);

// Deterministic dense linear projection for feature hints when teacher and
// student hidden sizes differ. Matrix entries are Gaussian(0, 1/sqrt(in)) from
// SplitMix64 seeded by (seed, in_dim, out_dim). Identity when in_dim==out_dim.
// Construction fails if in_dim*out_dim exceeds max_elements (default 16M).
struct FeatureProjector {
    uint32_t in_dim = 0;
    uint32_t out_dim = 0;
    uint64_t seed = 0;
    std::vector<float> matrix;  // out_dim * in_dim row-major; empty = identity

    static bool create(uint32_t in_dim, uint32_t out_dim, uint64_t seed,
                       FeatureProjector& out, std::size_t max_elements = 16u * 1024u * 1024u,
                       std::string* error = nullptr);

    // Projects rows x in_dim input into rows x out_dim (overwrites out).
    bool project(const float* in, std::size_t rows, float* out,
                 std::string* error = nullptr) const;
};

// Feature distillation hints.

// MSE hint: loss = 0.5 * mean_over_elements((s - t)^2);
// grad = (s - t) / count (0.5 cancels factor 2). When accumulate is true the
// gradient is added, otherwise grad_student is overwritten.
bool feature_mse_loss_grad(const float* student, const float* teacher,
                           std::size_t count, float* grad_student,
                           double* mean_loss = nullptr, bool accumulate = false,
                           std::string* error = nullptr);

// Cosine hint over rows x dim: loss = mean_rows(1 - cos(s, t)).
// Rows where either norm is ~0 contribute 0 loss and gradient.
bool feature_cosine_loss_grad(const float* student, const float* teacher,
                              std::size_t rows, std::size_t dim,
                              float* grad_student, double* mean_loss = nullptr,
                              uint32_t* used_rows = nullptr,
                              bool accumulate = false,
                              std::string* error = nullptr);

// Attention hint between student pre-softmax attention logits [rows, cols]
// and teacher attention probabilities [rows, cols] (row-normalized; invalid
// rows skipped via valid_rows).
// Loss = 0.5 * mean_valid_rows sum_cols (softmax(s) - p_t)^2.
// Gradient is taken through the row softmax.
bool attention_mse_loss_grad(const float* student_logits,
                             const float* teacher_probs,
                             std::size_t rows, std::size_t cols,
                             const std::vector<uint8_t>* valid_rows,
                             float* grad_logits,
                             double* mean_loss = nullptr,
                             uint64_t* used_rows = nullptr,
                             bool accumulate = false,
                             std::string* error = nullptr);

// Attention KL hint computed by filtering student attention logits through the
// same temperature-scaled KD divergence: T^2 * mean KL(p_t || p_s) where
// p_s = softmax(student_logits / T) and p_t = teacher_probs (already softmax).
// Gradient wrt student logits is T * (p_s - p_t), matching kd.*.
bool attention_kl_loss_grad(const float* student_logits,
                            const float* teacher_probs,
                            std::size_t rows, std::size_t cols,
                            const std::vector<uint8_t>* valid_rows,
                            float temperature, float* grad_logits,
                            double* mean_loss = nullptr,
                            uint64_t* used_rows = nullptr,
                            bool accumulate = false,
                            std::string* error = nullptr);

}  // namespace qwan::train::distill
