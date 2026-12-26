#pragma once

#include "types.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::distill {

struct KDRowStats {
    double loss = 0.0;              // T^2 * KL(p_t || p_s) for this row
    double teacher_entropy = 0.0;   // entropy of p_t (nats)
    double student_entropy = 0.0;   // entropy of p_s (nats)
    double cross_entropy = 0.0;     // -sum p_t log p_s
};

struct KDBatchStats {
    double kd_loss = 0.0;           // mean T^2 KL over valid rows
    double teacher_entropy = 0.0;
    double student_entropy = 0.0;
    double cross_entropy = 0.0;
    uint64_t valid_rows = 0;
};

// Numerically stable row softmax with optional positive temperature:
// out[i] = exp((x[i] - max)/T) / sum_j exp((x[j] - max)/T).
// Returns false on non-finite input, temperature <= 0 or size mismatch.
bool softmax_row(const float* logits, std::size_t n, float temperature,
                 float* out, std::string* error = nullptr);

// Temperature-scaled knowledge-distillation KL divergence and gradient.
// Loss per row is T^2 * KL(p_t || p_s) where p_t = softmax(t/T),
// p_s = softmax(s/T). The gradient wrt student logits s is
// T * (p_s - p_t), matching the T^2 scaling convention (Hinton et al.).
// If grad_logits is null no gradient is written. `accumulate` adds into an
// existing buffer instead of overwriting it (overwrite zeroes all elements,
// including invalid rows). Rows marked valid_rows[r] == 0 contribute neither
// loss nor gradient.
bool kd_loss_grad(const float* student_logits, const float* teacher_logits,
                  std::size_t rows, std::size_t vocab,
                  const std::vector<uint8_t>* valid_rows,
                  const DistillationConfig& cfg, float* grad_logits,
                  KDBatchStats* stats = nullptr,
                  bool accumulate_override = false,
                  std::string* error = nullptr);

// Single-row version; writes grad_row of size vocab when non-null.
bool kd_row_grad(const float* student_row, const float* teacher_row,
                 std::size_t vocab, float temperature, float* grad_row,
                 KDRowStats* stats = nullptr, bool accumulate = false,
                 std::string* error = nullptr);

// Hard-label cross entropy over logits at T=1:
// loss = mean_{valid}(-log softmax(s)[label]); grad = (p - onehot)/valid.
// Rows whose label == ignore_index or valid_rows[r] == 0 are skipped.
// Labels must otherwise lie in [0, vocab); out-of-range labels return false.
bool hard_ce_loss_grad(const float* student_logits, std::size_t rows,
                       std::size_t vocab, const int32_t* labels,
                       int32_t ignore_index,
                       const std::vector<uint8_t>* valid_rows,
                       float* grad_logits, double* mean_loss = nullptr,
                       uint64_t* valid_count = nullptr,
                       bool accumulate = false,
                       std::string* error = nullptr);

// Weighted combination of KD and hard CE gradients. Separate scales allow
// scheduling (e.g. ramp KD from 0 to kd_weight). When both weights are zero
// output gradients are zeroed in overwrite mode.
struct ObjectiveStats {
    double kd_loss = 0.0;
    double hard_loss = 0.0;
    double total_loss = 0.0;
    double teacher_entropy = 0.0;
    double student_entropy = 0.0;
    uint64_t valid_rows = 0;
};

bool objective_loss_grad(const float* student_logits,
                         const float* teacher_logits,
                         std::size_t rows, std::size_t vocab,
                         const int32_t* labels, int32_t ignore_index,
                         const std::vector<uint8_t>* valid_rows,
                         float kd_scale, float hard_scale,
                         const DistillationConfig& cfg, float* grad_logits,
                         ObjectiveStats* stats = nullptr,
                         bool accumulate = false,
                         std::string* error = nullptr);

}  // namespace qwan::train::distill
