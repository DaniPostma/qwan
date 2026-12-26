#include "kd.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace qwan::train::distill {

namespace {

constexpr double kNegInf = -std::numeric_limits<double>::infinity();

bool finite_positive(float v) { return std::isfinite(v) && v > 0.0f; }

// Fills out with softmax((x - max)/T). Returns max logit sum log denom for
// entropy computation. All arithmetic uses double for stability.
double softmax_row_internal(const float* logits, std::size_t n, double temperature,
                            float* out) {
    double max_v = -std::numeric_limits<double>::infinity();
    for (std::size_t i = 0; i < n; ++i) {
        double v = static_cast<double>(logits[i]);
        if (std::isnan(v)) v = 0.0;
        if (max_v == kNegInf || v > max_v) max_v = v;
    }
    const double inv_t = 1.0 / temperature;
    double sum = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        double v = static_cast<double>(logits[i]);
        if (std::isnan(v)) v = max_v;
        double e = std::exp((v - max_v) * inv_t);
        out[i] = static_cast<float>(e);
        sum += e;
    }
    if (!(sum > 0.0) || !std::isfinite(sum)) {
        // Degenerate inputs: uniform fallback keeps output usable.
        float u = n > 0 ? 1.0f / static_cast<float>(n) : 0.0f;
        for (std::size_t i = 0; i < n; ++i) out[i] = u;
        return 0.0;
    }
    const double inv_sum = 1.0 / sum;
    for (std::size_t i = 0; i < n; ++i) {
        out[i] = static_cast<float>(static_cast<double>(out[i]) * inv_sum);
    }
    return max_v + temperature * std::log(sum);
}

}  // namespace

bool softmax_row(const float* logits, std::size_t n, float temperature,
                 float* out, std::string* error) {
    if (n == 0) {
        if (error) *error = "softmax_row: empty vector";
        return false;
    }
    if (!logits || !out) {
        if (error) *error = "softmax_row: null buffer";
        return false;
    }
    if (!finite_positive(temperature)) {
        if (error) *error = "softmax_row: temperature must be finite and > 0";
        return false;
    }
    for (std::size_t i = 0; i < n; ++i) {
        if (!std::isfinite(logits[i])) {
            if (error) *error = "softmax_row: non-finite logit";
            return false;
        }
    }
    softmax_row_internal(logits, n, static_cast<double>(temperature), out);
    return true;
}

bool kd_row_grad(const float* student_row, const float* teacher_row,
                 std::size_t vocab, float temperature, float* grad_row,
                 KDRowStats* stats, bool accumulate, std::string* error) {
    if (vocab == 0) {
        if (error) *error = "kd_row_grad: empty vocabulary";
        return false;
    }
    if (!student_row || !teacher_row) {
        if (error) *error = "kd_row_grad: null row";
        return false;
    }
    if (!finite_positive(temperature)) {
        if (error) *error = "kd_row_grad: temperature must be finite and > 0";
        return false;
    }
    for (std::size_t i = 0; i < vocab; ++i) {
        if (!std::isfinite(student_row[i]) || !std::isfinite(teacher_row[i])) {
            if (error) *error = "kd_row_grad: non-finite logit";
            return false;
        }
    }
    const double t = static_cast<double>(temperature);
    std::vector<float> ps(vocab), pt(vocab);
    double lse_s = softmax_row_internal(student_row, vocab, t, ps.data());
    double lse_t = softmax_row_internal(teacher_row, vocab, t, pt.data());
    double kl = 0.0;
    double h_t = 0.0;
    double h_s = 0.0;
    double ce = 0.0;
    for (std::size_t i = 0; i < vocab; ++i) {
        double pti = static_cast<double>(pt[i]);
        double psi = static_cast<double>(ps[i]);
        if (pti > 0.0) {
            double log_pt = std::log(pti);
            double log_ps = std::log(std::max(psi, 1.0e-300));
            kl += pti * (log_pt - log_ps);
            h_t -= pti * log_pt;
            ce -= pti * log_ps;
        }
        if (psi > 0.0) {
            h_s -= psi * std::log(psi);
        }
    }
    if (kl < 0.0 && kl > -1.0e-7) kl = 0.0;
    double loss = t * t * kl;
    if (stats) {
        stats->loss = loss;
        stats->teacher_entropy = h_t;
        stats->student_entropy = h_s;
        stats->cross_entropy = ce;
    }
    if (grad_row) {
        if (!accumulate) {
            for (std::size_t i = 0; i < vocab; ++i) grad_row[i] = 0.0f;
        }
        const float t32 = static_cast<float>(temperature);
        for (std::size_t i = 0; i < vocab; ++i) {
            float g = t32 * (ps[i] - pt[i]);
            if (accumulate) {
                grad_row[i] += g;
            } else {
                grad_row[i] = g;
            }
        }
    }
    (void)lse_s;
    (void)lse_t;
    return true;
}

bool kd_loss_grad(const float* student_logits, const float* teacher_logits,
                  std::size_t rows, std::size_t vocab,
                  const std::vector<uint8_t>* valid_rows,
                  const DistillationConfig& cfg, float* grad_logits,
                  KDBatchStats* stats, bool accumulate_override,
                  std::string* error) {
    if (!validate_distillation_config(cfg, error)) return false;
    if (rows == 0 || vocab == 0) {
        if (error) *error = "kd_loss_grad: empty batch";
        return false;
    }
    if (!student_logits || !teacher_logits) {
        if (error) *error = "kd_loss_grad: null logits";
        return false;
    }
    if (valid_rows && !valid_rows->empty() && valid_rows->size() != rows) {
        if (error) *error = "kd_loss_grad: valid_rows size mismatch";
        return false;
    }
    if (rows > std::numeric_limits<std::size_t>::max() / vocab) {
        if (error) *error = "kd_loss_grad: shape overflow";
        return false;
    }
    const bool accum = accumulate_override || cfg.accumulate_grads;
    const std::size_t total = rows * vocab;
    if (grad_logits && !accum) {
        std::fill(grad_logits, grad_logits + total, 0.0f);
    }
    std::uint64_t valid = 0;
    for (std::size_t r = 0; r < rows; ++r) {
        if (valid_rows && !valid_rows->empty() && (*valid_rows)[r] == 0) continue;
        ++valid;
    }
    KDBatchStats local;
    if (valid == 0) {
        if (stats) *stats = local;
        return true;
    }
    const double t = static_cast<double>(cfg.temperature);
    const float inv = 1.0f / static_cast<float>(valid);
    const float t32 = cfg.temperature;
    std::vector<float> ps(vocab), pt(vocab);
    double sum_kl = 0.0, sum_ht = 0.0, sum_hs = 0.0, sum_ce = 0.0;
    for (std::size_t r = 0; r < rows; ++r) {
        if (valid_rows && !valid_rows->empty() && (*valid_rows)[r] == 0) continue;
        const float* sr = student_logits + r * vocab;
        const float* tr = teacher_logits + r * vocab;
        for (std::size_t i = 0; i < vocab; ++i) {
            if (!std::isfinite(sr[i]) || !std::isfinite(tr[i])) {
                if (error) *error = "kd_loss_grad: non-finite logit";
                return false;
            }
        }
        softmax_row_internal(sr, vocab, t, ps.data());
        softmax_row_internal(tr, vocab, t, pt.data());
        double kl = 0.0, ht = 0.0, hs = 0.0, ce = 0.0;
        for (std::size_t i = 0; i < vocab; ++i) {
            double pti = static_cast<double>(pt[i]);
            double psi = static_cast<double>(ps[i]);
            if (pti > 0.0) {
                double log_pt = std::log(pti);
                double log_ps = std::log(std::max(psi, 1.0e-300));
                kl += pti * (log_pt - log_ps);
                ht -= pti * log_pt;
                ce -= pti * log_ps;
            }
            if (psi > 0.0) hs -= psi * std::log(psi);
        }
        if (kl < 0.0 && kl > -1.0e-7) kl = 0.0;
        sum_kl += t * t * kl;
        sum_ht += ht;
        sum_hs += hs;
        sum_ce += ce;
        if (grad_logits) {
            float* gr = grad_logits + r * vocab;
            for (std::size_t i = 0; i < vocab; ++i) {
                float g = t32 * (ps[i] - pt[i]) * inv;
                if (accum) {
                    gr[i] += g;
                } else {
                    gr[i] = g;
                }
            }
        }
    }
    local.kd_loss = sum_kl / static_cast<double>(valid);
    local.teacher_entropy = sum_ht / static_cast<double>(valid);
    local.student_entropy = sum_hs / static_cast<double>(valid);
    local.cross_entropy = sum_ce / static_cast<double>(valid);
    local.valid_rows = valid;
    if (stats) *stats = local;
    return true;
}

bool hard_ce_loss_grad(const float* student_logits, std::size_t rows,
                       std::size_t vocab, const int32_t* labels,
                       int32_t ignore_index,
                       const std::vector<uint8_t>* valid_rows,
                       float* grad_logits, double* mean_loss,
                       uint64_t* valid_count, bool accumulate,
                       std::string* error) {
    if (rows == 0 || vocab == 0) {
        if (error) *error = "hard_ce_loss_grad: empty batch";
        return false;
    }
    if (!student_logits || !labels) {
        if (error) *error = "hard_ce_loss_grad: null input";
        return false;
    }
    if (valid_rows && !valid_rows->empty() && valid_rows->size() != rows) {
        if (error) *error = "hard_ce_loss_grad: valid_rows size mismatch";
        return false;
    }
    if (rows > std::numeric_limits<std::size_t>::max() / vocab) {
        if (error) *error = "hard_ce_loss_grad: shape overflow";
        return false;
    }
    // Validate eligible rows, labels and logits before touching gradients.
    std::vector<uint8_t> active(rows, 0);
    std::uint64_t count = 0;
    for (std::size_t r = 0; r < rows; ++r) {
        if (valid_rows && !valid_rows->empty() && (*valid_rows)[r] == 0) continue;
        int32_t y = labels[r];
        if (y == ignore_index) continue;
        if (y < 0 || static_cast<std::size_t>(y) >= vocab) {
            if (error) *error = "hard_ce_loss_grad: label out of range";
            return false;
        }
        const float* sr = student_logits + r * vocab;
        for (std::size_t i = 0; i < vocab; ++i) {
            if (!std::isfinite(sr[i])) {
                if (error) *error = "hard_ce_loss_grad: non-finite logit";
                return false;
            }
        }
        active[r] = 1;
        ++count;
    }
    const std::size_t total = rows * vocab;
    if (grad_logits && !accumulate) {
        std::fill(grad_logits, grad_logits + total, 0.0f);
    }
    std::vector<float> probs(vocab);
    double loss_sum = 0.0;
    if (count > 0) {
        const float inv = 1.0f / static_cast<float>(count);
        for (std::size_t r = 0; r < rows; ++r) {
            if (!active[r]) continue;
            const float* sr = student_logits + r * vocab;
            const int32_t y = labels[r];
            softmax_row_internal(sr, vocab, 1.0, probs.data());
            double p = std::max(static_cast<double>(probs[static_cast<std::size_t>(y)]),
                                1.0e-300);
            loss_sum += -std::log(p);
            if (grad_logits) {
                float* gr = grad_logits + r * vocab;
                for (std::size_t i = 0; i < vocab; ++i) {
                    float g = probs[i] * inv;
                    if (accumulate) {
                        gr[i] += g;
                    } else {
                        gr[i] = g;
                    }
                }
                float yi = (probs[static_cast<std::size_t>(y)] - 1.0f) * inv;
                if (accumulate) {
                    gr[static_cast<std::size_t>(y)] += yi;
                } else {
                    gr[static_cast<std::size_t>(y)] = yi;
                }
            }
        }
    }
    if (mean_loss) *mean_loss = count > 0 ? loss_sum / static_cast<double>(count) : 0.0;
    if (valid_count) *valid_count = count;
    return true;
}

bool objective_loss_grad(const float* student_logits,
                         const float* teacher_logits,
                         std::size_t rows, std::size_t vocab,
                         const int32_t* labels, int32_t ignore_index,
                         const std::vector<uint8_t>* valid_rows,
                         float kd_scale, float hard_scale,
                         const DistillationConfig& cfg, float* grad_logits,
                         ObjectiveStats* stats, bool accumulate,
                         std::string* error) {
    if (!validate_distillation_config(cfg, error)) return false;
    if (!std::isfinite(kd_scale) || kd_scale < 0.0f || !std::isfinite(hard_scale) ||
        hard_scale < 0.0f) {
        if (error) *error = "objective_loss_grad: negative or non-finite scale";
        return false;
    }
    if (rows == 0 || vocab == 0) {
        if (error) *error = "objective_loss_grad: empty batch";
        return false;
    }
    const std::size_t total = rows * vocab;
    std::vector<float> kd_grad, hard_grad;
    if (grad_logits) {
        kd_grad.assign(total, 0.0f);
        hard_grad.assign(total, 0.0f);
    }
    KDBatchStats ks;
    if (kd_scale > 0.0f && teacher_logits) {
        if (!kd_loss_grad(student_logits, teacher_logits, rows, vocab, valid_rows,
                          cfg, grad_logits ? kd_grad.data() : nullptr, &ks, false,
                          error)) {
            return false;
        }
    } else if (kd_scale > 0.0f && !teacher_logits) {
        if (error) *error = "objective_loss_grad: missing teacher logits";
        return false;
    }
    double hard_loss = 0.0;
    uint64_t hard_valid = 0;
    if (hard_scale > 0.0f) {
        if (!labels) {
            if (error) *error = "objective_loss_grad: missing labels for hard loss";
            return false;
        }
        if (!hard_ce_loss_grad(student_logits, rows, vocab, labels, ignore_index,
                               valid_rows, grad_logits ? hard_grad.data() : nullptr,
                               &hard_loss, &hard_valid, false, error)) {
            return false;
        }
    }
    if (grad_logits) {
        if (!accumulate && !cfg.accumulate_grads) {
            std::fill(grad_logits, grad_logits + total, 0.0f);
        }
        const float ks32 = kd_scale;
        const float hs32 = hard_scale;
        for (std::size_t i = 0; i < total; ++i) {
            float g = kd_grad[i] * ks32 + hard_grad[i] * hs32;
            if (accumulate || cfg.accumulate_grads) {
                grad_logits[i] += g;
            } else {
                grad_logits[i] = g;
            }
        }
    }
    if (stats) {
        stats->kd_loss = ks.kd_loss;
        stats->hard_loss = hard_loss;
        stats->total_loss =
            static_cast<double>(kd_scale) * ks.kd_loss +
            static_cast<double>(hard_scale) * hard_loss;
        stats->teacher_entropy = ks.teacher_entropy;
        stats->student_entropy = ks.student_entropy;
        stats->valid_rows = hard_scale > 0.0f ? hard_valid : ks.valid_rows;
    }
    return true;
}

}  // namespace qwan::train::distill
