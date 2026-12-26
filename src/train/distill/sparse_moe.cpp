#include "sparse_moe.hpp"

#include "kd.hpp"
#include "sampling.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <numeric>

namespace qwan::train::distill {

namespace {

bool softmax_temp(const float* logits, std::size_t n, double temperature,
                  float* out) {
    if (n == 0 || !logits || !out) return false;
    double max_v = -std::numeric_limits<double>::infinity();
    for (std::size_t i = 0; i < n; ++i) {
        double v = static_cast<double>(logits[i]);
        if (!std::isfinite(v)) return false;
        if (v > max_v) max_v = v;
    }
    double sum = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        double e = std::exp((static_cast<double>(logits[i]) - max_v) / temperature);
        out[i] = static_cast<float>(e);
        sum += e;
    }
    if (!(sum > 0.0) || !std::isfinite(sum)) return false;
    const float inv = static_cast<float>(1.0 / sum);
    for (std::size_t i = 0; i < n; ++i) out[i] *= inv;
    return true;
}

}  // namespace

bool build_sparse_support(const float* teacher_logits, std::size_t rows,
                          std::size_t vocab,
                          const std::vector<uint8_t>* valid_rows,
                          const DistillationConfig& cfg,
                          std::vector<SparseSupportRow>& out,
                          std::string* error) {
    if (!validate_distillation_config(cfg, error)) return false;
    if (rows == 0 || vocab == 0 || !teacher_logits) {
        if (error) *error = "build_sparse_support: invalid shape or null logits";
        return false;
    }
    if (valid_rows && !valid_rows->empty() && valid_rows->size() != rows) {
        if (error) *error = "build_sparse_support: valid_rows size mismatch";
        return false;
    }
    out.clear();
    const double t = static_cast<double>(cfg.temperature);
    const bool empty_mask = valid_rows && !valid_rows->empty();
    std::vector<float> probs(vocab);
    for (std::size_t r = 0; r < rows; ++r) {
        if (empty_mask && (*valid_rows)[r] == 0) continue;
        const float* tr = teacher_logits + r * vocab;
        for (std::size_t i = 0; i < vocab; ++i) {
            if (!std::isfinite(tr[i])) {
                if (error) *error = "build_sparse_support: non-finite teacher logit";
                return false;
            }
        }
        // Full T=1 probabilities for reported mass, T-scaled logits for the
        // restricted teacher distribution.
        if (!softmax_temp(tr, vocab, 1.0, probs.data())) {
            if (error) *error = "build_sparse_support: teacher softmax failed";
            return false;
        }
        std::vector<uint32_t> idx;
        if (cfg.sparse_top_k > 0) {
            idx = top_k_indices(tr, vocab, cfg.sparse_top_k);
        } else if (cfg.sparse_prob_threshold > 0.0f) {
            for (std::size_t i = 0; i < vocab; ++i) {
                if (probs[i] >= cfg.sparse_prob_threshold) {
                    idx.push_back(static_cast<uint32_t>(i));
                }
            }
        } else {
            idx.resize(vocab);
            for (std::size_t i = 0; i < vocab; ++i) idx[i] = static_cast<uint32_t>(i);
        }
        if (idx.empty()) {
            // Guaranteed fallback: argmax teacher logit (lowest index on tie).
            uint32_t best = 0;
            for (std::size_t i = 1; i < vocab; ++i) {
                if (tr[i] > tr[best]) best = static_cast<uint32_t>(i);
            }
            idx.push_back(best);
        }
        std::sort(idx.begin(), idx.end());
        SparseSupportRow row;
        row.row = static_cast<uint32_t>(r);
        row.indices = idx;
        row.teacher_probs.resize(idx.size());
        double mass = 0.0;
        for (std::size_t j = 0; j < idx.size(); ++j) {
            float lp = tr[idx[j]] / cfg.temperature;
            row.teacher_probs[j] = lp;  // temporarily store T-scaled logits
            mass += probs[idx[j]];
        }
        row.mass = mass;
        // Softmax over support from stored scaled logits.
        double max_v = -std::numeric_limits<double>::infinity();
        for (float v : row.teacher_probs) max_v = std::max(max_v, static_cast<double>(v));
        double sum = 0.0;
        for (float& v : row.teacher_probs) {
            double e = std::exp(static_cast<double>(v) - max_v);
            v = static_cast<float>(e);
            sum += e;
        }
        if (!(sum > 0.0) || !std::isfinite(sum)) {
            if (error) *error = "build_sparse_support: support softmax failed";
            return false;
        }
        const float inv = static_cast<float>(1.0 / sum);
        for (float& v : row.teacher_probs) v *= inv;
        (void)t;
        out.push_back(std::move(row));
    }
    return true;
}

bool sparse_kd_loss_grad(const float* student_logits,
                         const float* teacher_logits,
                         std::size_t rows, std::size_t vocab,
                         const std::vector<uint8_t>* valid_rows,
                         const DistillationConfig& cfg,
                         float* grad_logits, SparseKDStats* stats,
                         bool accumulate, std::string* error) {
    if (!validate_distillation_config(cfg, error)) return false;
    if (rows == 0 || vocab == 0 || !student_logits || !teacher_logits) {
        if (error) *error = "sparse_kd_loss_grad: invalid shape or null logits";
        return false;
    }
    if (rows > std::numeric_limits<std::size_t>::max() / vocab) {
        if (error) *error = "sparse_kd_loss_grad: shape overflow";
        return false;
    }
    std::vector<SparseSupportRow> support;
    if (!build_sparse_support(teacher_logits, rows, vocab, valid_rows, cfg,
                              support, error)) {
        return false;
    }
    const std::size_t total = rows * vocab;
    if (grad_logits && !accumulate) {
        std::fill(grad_logits, grad_logits + total, 0.0f);
    }
    SparseKDStats local;
    local.valid_rows = support.size();
    local.total_vocab_entries = static_cast<uint64_t>(support.size()) * vocab;
    if (support.empty()) {
        if (stats) *stats = local;
        return true;
    }
    const float inv_valid = 1.0f / static_cast<float>(support.size());
    const float t32 = cfg.temperature;
    const double t = static_cast<double>(cfg.temperature);
    double loss_sum = 0.0;
    double mass_sum = 0.0;
    for (const auto& sup : support) {
        const std::size_t n = sup.indices.size();
        const float* sr = student_logits + static_cast<std::size_t>(sup.row) * vocab;
        std::vector<float> slogits(n);
        for (std::size_t j = 0; j < n; ++j) {
            float v = sr[sup.indices[j]];
            if (!std::isfinite(v)) {
                if (error) *error = "sparse_kd_loss_grad: non-finite student logit";
                return false;
            }
            slogits[j] = v;
        }
        std::vector<float> ps(n);
        if (!softmax_temp(slogits.data(), n, t, ps.data())) {
            if (error) *error = "sparse_kd_loss_grad: student softmax failed";
            return false;
        }
        double kl = 0.0;
        for (std::size_t j = 0; j < n; ++j) {
            double pti = static_cast<double>(sup.teacher_probs[j]);
            if (pti > 0.0) {
                double psi = std::max(static_cast<double>(ps[j]), 1.0e-300);
                kl += pti * (std::log(pti) - std::log(psi));
            }
        }
        if (kl < 0.0 && kl > -1.0e-7) kl = 0.0;
        loss_sum += t * t * kl;
        mass_sum += sup.mass;
        local.active_entries += n;
        if (grad_logits) {
            float* gr = grad_logits + static_cast<std::size_t>(sup.row) * vocab;
            for (std::size_t j = 0; j < n; ++j) {
                float g = t32 * (ps[j] - sup.teacher_probs[j]) * inv_valid;
                if (accumulate) {
                    gr[sup.indices[j]] += g;
                } else {
                    gr[sup.indices[j]] = g;
                }
            }
        }
    }
    local.kd_loss = loss_sum / static_cast<double>(support.size());
    local.support_mass = mass_sum / static_cast<double>(support.size());
    if (stats) *stats = local;
    return true;
}

std::size_t build_magnitude_mask(const float* values, std::size_t count,
                                 float keep_ratio, std::vector<uint8_t>& mask) {
    mask.assign(count, 0);
    if (count == 0 || !values) return 0;
    if (!std::isfinite(keep_ratio) || keep_ratio >= 1.0f) {
        std::fill(mask.begin(), mask.end(), static_cast<uint8_t>(1));
        return count;
    }
    if (keep_ratio <= 0.0f) {
        std::fill(mask.begin(), mask.end(), static_cast<uint8_t>(1));
        return count;
    }
    std::size_t keep = static_cast<std::size_t>(
        std::ceil(static_cast<double>(keep_ratio) * static_cast<double>(count)));
    if (keep == 0) keep = 1;
    if (keep > count) keep = count;
    std::vector<uint32_t> idx(count);
    for (std::size_t i = 0; i < count; ++i) idx[i] = static_cast<uint32_t>(i);
    auto cmp = [&](uint32_t a, uint32_t b) {
        float va = std::fabs(values[a]);
        float vb = std::fabs(values[b]);
        if (va != vb) return va > vb;
        return a < b;
    };
    std::partial_sort(idx.begin(), idx.begin() + static_cast<std::ptrdiff_t>(keep),
                      idx.end(), cmp);
    for (std::size_t i = 0; i < keep; ++i) mask[idx[i]] = 1;
    return keep;
}

std::size_t apply_sparsity_mask(float* grad, std::size_t count,
                                const std::vector<uint8_t>& mask) {
    if (!grad) return 0;
    std::size_t retained = 0;
    for (std::size_t i = 0; i < count; ++i) {
        if (i < mask.size() && mask[i] != 0) {
            ++retained;
        } else {
            grad[i] = 0.0f;
        }
    }
    return retained;
}

bool sparse_parameter_kd_grad(const float* student_values,
                              const float* teacher_values,
                              std::size_t count, const std::vector<uint8_t>& mask,
                              float scale, float* grad_values,
                              double* masked_mse, bool accumulate,
                              std::string* error) {
    if (count == 0) {
        if (error) *error = "sparse_parameter_kd_grad: empty tensor";
        return false;
    }
    if (!student_values || !teacher_values) {
        if (error) *error = "sparse_parameter_kd_grad: null tensor";
        return false;
    }
    if (mask.size() != count) {
        if (error) *error = "sparse_parameter_kd_grad: mask size mismatch";
        return false;
    }
    if (!std::isfinite(scale)) {
        if (error) *error = "sparse_parameter_kd_grad: non-finite scale";
        return false;
    }
    if (grad_values && !accumulate) {
        std::fill(grad_values, grad_values + count, 0.0f);
    }
    std::size_t kept = 0;
    double mse_sum = 0.0;
    for (std::size_t i = 0; i < count; ++i) {
        if (!std::isfinite(student_values[i]) || !std::isfinite(teacher_values[i])) {
            if (error) *error = "sparse_parameter_kd_grad: non-finite value";
            return false;
        }
        if (mask[i] == 0) continue;
        ++kept;
        double d = static_cast<double>(student_values[i]) -
                   static_cast<double>(teacher_values[i]);
        mse_sum += d * d;
        if (grad_values) {
            float g = static_cast<float>(d) * scale;
            if (accumulate) {
                grad_values[i] += g;
            } else {
                grad_values[i] = g;
            }
        }
    }
    if (masked_mse) *masked_mse = kept > 0 ? mse_sum / static_cast<double>(kept) : 0.0;
    return true;
}

bool validate_moe_config(const MoEConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return false;
    };
    if (cfg.num_experts == 0) return fail("num_experts must be > 0");
    if (cfg.top_k == 0 || cfg.top_k > cfg.num_experts) {
        return fail("top_k must be in [1, num_experts]");
    }
    if (!std::isfinite(cfg.aux_loss_weight) || cfg.aux_loss_weight < 0.0f ||
        !std::isfinite(cfg.z_loss_weight) || cfg.z_loss_weight < 0.0f) {
        return fail("aux/z loss weights must be finite and >= 0");
    }
    if (!std::isfinite(cfg.gate_temperature) || cfg.gate_temperature <= 0.0f) {
        return fail("gate_temperature must be finite and > 0");
    }
    return true;
}

bool route_tokens(const float* router_logits, uint32_t tokens,
                  const MoEConfig& cfg, MoERoute& out,
                  std::string* error) {
    if (!validate_moe_config(cfg, error)) return false;
    if (!router_logits && tokens > 0) {
        if (error) *error = "route_tokens: null router logits";
        return false;
    }
    out = MoERoute();
    out.tokens = tokens;
    out.experts = cfg.num_experts;
    out.top_k = cfg.top_k;
    out.assignments.assign(static_cast<std::size_t>(tokens) * cfg.top_k,
                           MoERoute::kDroppedExpert);
    out.weights.assign(static_cast<std::size_t>(tokens) * cfg.top_k, 0.0f);
    out.router_probs.assign(static_cast<std::size_t>(tokens) * cfg.num_experts, 0.0f);
    out.token_counts.assign(cfg.num_experts, 0);
    out.dropped_per_expert.assign(cfg.num_experts, 0);
    if (tokens == 0) return true;

    const double temp = static_cast<double>(cfg.gate_temperature);
    std::vector<std::vector<uint32_t>> candidates(cfg.num_experts);
    // First pass: compute probs and top-k candidate lists per token.
    for (uint32_t t = 0; t < tokens; ++t) {
        const float* row = router_logits + static_cast<std::size_t>(t) * cfg.num_experts;
        float* probs = out.router_probs.data() +
                       static_cast<std::size_t>(t) * cfg.num_experts;
        if (!softmax_temp(row, cfg.num_experts, temp, probs)) {
            if (error) *error = "route_tokens: router softmax failed";
            return false;
        }
        std::vector<uint32_t> idx(cfg.num_experts);
        for (uint32_t e = 0; e < cfg.num_experts; ++e) idx[e] = e;
        auto cmp = [&](uint32_t a, uint32_t b) {
            if (probs[a] != probs[b]) return probs[a] > probs[b];
            return a < b;
        };
        std::partial_sort(idx.begin(), idx.begin() + cfg.top_k, idx.end(), cmp);
        double wsum = 0.0;
        for (uint32_t k = 0; k < cfg.top_k; ++k) {
            wsum += probs[idx[k]];
            candidates[idx[k]].push_back(t);
        }
        if (cfg.normalize_gates && wsum > 0.0) {
            for (uint32_t k = 0; k < cfg.top_k; ++k) {
                out.weights[static_cast<std::size_t>(t) * cfg.top_k + k] =
                    static_cast<float>(probs[idx[k]] / wsum);
                out.assignments[static_cast<std::size_t>(t) * cfg.top_k + k] = idx[k];
            }
        } else {
            for (uint32_t k = 0; k < cfg.top_k; ++k) {
                out.weights[static_cast<std::size_t>(t) * cfg.top_k + k] = probs[idx[k]];
                out.assignments[static_cast<std::size_t>(t) * cfg.top_k + k] = idx[k];
            }
        }
    }
    if (cfg.capacity_per_expert > 0) {
        // Capacity enforcement: each expert's candidate tokens are ordered by
        // (gate probability descending, token ascending) so routing is
        // deterministic and independent of candidate insertion order.
        for (uint32_t e = 0; e < cfg.num_experts; ++e) {
            auto& cand = candidates[e];
            auto cmp = [&](uint32_t ta, uint32_t tb) {
                float pa = out.router_probs[static_cast<std::size_t>(ta) * cfg.num_experts + e];
                float pb = out.router_probs[static_cast<std::size_t>(tb) * cfg.num_experts + e];
                if (pa != pb) return pa > pb;
                return ta < tb;
            };
            std::sort(cand.begin(), cand.end(), cmp);
            if (cand.size() > cfg.capacity_per_expert) {
                const std::size_t drop_start = cfg.capacity_per_expert;
                out.dropped_per_expert[e] =
                    static_cast<uint32_t>(cand.size() - drop_start);
                for (std::size_t ci = drop_start; ci < cand.size(); ++ci) {
                    uint32_t t = cand[ci];
                    for (uint32_t k = 0; k < cfg.top_k; ++k) {
                        std::size_t slot = static_cast<std::size_t>(t) * cfg.top_k + k;
                        if (out.assignments[slot] == e) {
                            out.assignments[slot] = MoERoute::kDroppedExpert;
                            out.weights[slot] = 0.0f;
                            ++out.dropped_tokens;
                            break;
                        }
                    }
                }
                cand.resize(drop_start);
            }
        }
    }
    for (uint32_t e = 0; e < cfg.num_experts; ++e) {
        uint32_t cnt = 0;
        for (uint32_t t = 0; t < tokens; ++t) {
            for (uint32_t k = 0; k < cfg.top_k; ++k) {
                if (out.assignments[static_cast<std::size_t>(t) * cfg.top_k + k] == e) {
                    ++cnt;
                }
            }
        }
        out.token_counts[e] = cnt;
        out.routed_tokens += cnt;
    }
    return true;
}

bool moe_load_balance_loss_grad(const float* router_logits, uint32_t tokens,
                                const MoERoute& route, const MoEConfig& cfg,
                                float* grad_router_logits,
                                double* balance_loss, double* z_loss,
                                bool accumulate, std::string* error) {
    if (!validate_moe_config(cfg, error)) return false;
    if (tokens == 0) {
        if (balance_loss) *balance_loss = 0.0;
        if (z_loss) *z_loss = 0.0;
        if (grad_router_logits && !accumulate) {
            std::fill(grad_router_logits, grad_router_logits + 0, 0.0f);
        }
        return true;
    }
    if (!router_logits) {
        if (error) *error = "moe_load_balance_loss_grad: null router logits";
        return false;
    }
    if (route.tokens != tokens || route.experts != cfg.num_experts ||
        route.router_probs.size() != static_cast<std::size_t>(tokens) * cfg.num_experts ||
        route.token_counts.size() != cfg.num_experts) {
        if (error) *error = "moe_load_balance_loss_grad: route shape mismatch";
        return false;
    }
    const std::size_t ne = cfg.num_experts;
    const std::size_t n = static_cast<std::size_t>(tokens);
    if (grad_router_logits && !accumulate) {
        std::fill(grad_router_logits, grad_router_logits + n * ne, 0.0f);
    }
    const double slots_denom = static_cast<double>(tokens) * cfg.top_k;
    std::vector<double> f(ne, 0.0);
    for (std::size_t e = 0; e < ne; ++e) {
        f[e] = static_cast<double>(route.token_counts[e]) / slots_denom;
    }
    // P_e = mean_t probs[t, e]; compute balance loss and per-token terms.
    double balance = 0.0;
    double z = 0.0;
    std::vector<double> zlse(n, 0.0);
    for (std::size_t t = 0; t < n; ++t) {
        const float* row = router_logits + t * ne;
        double max_v = -std::numeric_limits<double>::infinity();
        for (std::size_t e = 0; e < ne; ++e) {
            if (!std::isfinite(row[e])) {
                if (error) *error = "moe_load_balance_loss_grad: non-finite logit";
                return false;
            }
            max_v = std::max(max_v, static_cast<double>(row[e]));
        }
        double sum = 0.0;
        for (std::size_t e = 0; e < ne; ++e) {
            sum += std::exp(static_cast<double>(row[e]) - max_v);
        }
        double lse = max_v + std::log(sum);
        zlse[t] = lse;
        z += lse * lse;
        double dot = 0.0;
        for (std::size_t e = 0; e < ne; ++e) {
            double pe = route.router_probs[t * ne + e];
            dot += f[e] * pe;
        }
        balance += dot;
    }
    balance *= static_cast<double>(cfg.num_experts) / static_cast<double>(tokens);
    z /= static_cast<double>(tokens);
    if (balance_loss) *balance_loss = balance;
    if (z_loss) *z_loss = z;
    if (grad_router_logits) {
        for (std::size_t t = 0; t < n; ++t) {
            const float* probs = route.router_probs.data() + t * ne;
            double dot = 0.0;
            for (std::size_t e = 0; e < ne; ++e) dot += f[e] * probs[e];
            double common = 2.0 * zlse[t] * cfg.z_loss_weight / static_cast<double>(tokens);
            for (std::size_t e = 0; e < ne; ++e) {
                double gb = cfg.aux_loss_weight * static_cast<double>(cfg.num_experts) /
                            static_cast<double>(tokens) *
                            static_cast<double>(probs[e]) * (f[e] - dot);
                double gz = common * static_cast<double>(probs[e]);
                float g = static_cast<float>(gb + gz);
                if (accumulate) {
                    grad_router_logits[t * ne + e] += g;
                } else {
                    grad_router_logits[t * ne + e] = g;
                }
            }
        }
    }
    return true;
}

bool moe_distill_loss_grad(const float* student_expert_logits,
                           const float* teacher_logits,
                           const float* router_logits, uint32_t tokens,
                           uint32_t experts, uint32_t vocab,
                           const std::vector<uint8_t>* valid_rows,
                           const DistillationConfig& dcfg,
                           const MoEConfig& mcfg,
                           float* grad_expert_logits,
                           float* grad_router_logits,
                           MoEKDStats* stats, bool accumulate,
                           std::string* error) {
    if (!validate_distillation_config(dcfg, error)) return false;
    if (!validate_moe_config(mcfg, error)) return false;
    if (mcfg.num_experts != experts) {
        if (error) *error = "moe_distill_loss_grad: expert count mismatch";
        return false;
    }
    if (tokens == 0 || experts == 0 || vocab == 0) {
        if (error) *error = "moe_distill_loss_grad: empty dimensions";
        return false;
    }
    if (!student_expert_logits || !teacher_logits || !router_logits) {
        if (error) *error = "moe_distill_loss_grad: null tensor";
        return false;
    }
    if (valid_rows && !valid_rows->empty() && valid_rows->size() != tokens) {
        if (error) *error = "moe_distill_loss_grad: valid_rows size mismatch";
        return false;
    }
    MoERoute route;
    if (!route_tokens(router_logits, tokens, mcfg, route, error)) return false;
    const std::size_t nv = static_cast<std::size_t>(tokens) * experts * vocab;
    MoEKDStats local;
    local.dropped_slots = route.dropped_tokens;
    local.expert_load.assign(experts, 0.0);
    double kd_sum = 0.0;
    std::vector<float> row_grad(vocab);
    std::vector<float> final_grad(nv, 0.0f);
    for (uint32_t t = 0; t < tokens; ++t) {
        if (valid_rows && !valid_rows->empty() && (*valid_rows)[t] == 0) continue;
        const float* tr = teacher_logits + static_cast<std::size_t>(t) * vocab;
        for (uint32_t k = 0; k < mcfg.top_k; ++k) {
            const std::size_t slot = static_cast<std::size_t>(t) * mcfg.top_k + k;
            uint32_t e = route.assignments[slot];
            if (e == MoERoute::kDroppedExpert) continue;
            float w = route.weights[slot];
            const float* sr = student_expert_logits +
                              (static_cast<std::size_t>(t) * experts + e) * vocab;
            KDRowStats row_stats;
            if (!kd_row_grad(sr, tr, vocab, dcfg.temperature, row_grad.data(),
                             &row_stats, false, error)) {
                return false;
            }
            kd_sum += static_cast<double>(w) * row_stats.loss;
            ++local.routed_slots;
            local.expert_load[e] += 1.0;
        }
    }
    const float inv_slots =
        local.routed_slots > 0 ? 1.0f / static_cast<float>(local.routed_slots) : 0.0f;
    // Compute gradients once with the final routed-slot denominator.
    if (grad_expert_logits) {
        for (uint32_t t = 0; t < tokens; ++t) {
            if (valid_rows && !valid_rows->empty() && (*valid_rows)[t] == 0) continue;
            const float* tr = teacher_logits + static_cast<std::size_t>(t) * vocab;
            for (uint32_t k = 0; k < mcfg.top_k; ++k) {
                const std::size_t slot_idx =
                    static_cast<std::size_t>(t) * mcfg.top_k + k;
                uint32_t e = route.assignments[slot_idx];
                if (e == MoERoute::kDroppedExpert) continue;
                float w = route.weights[slot_idx] * inv_slots;
                const float* sr = student_expert_logits +
                                  (static_cast<std::size_t>(t) * experts + e) * vocab;
                if (!kd_row_grad(sr, tr, vocab, dcfg.temperature, row_grad.data(),
                                 nullptr, false, error)) {
                    return false;
                }
                float* gr = final_grad.data() +
                            (static_cast<std::size_t>(t) * experts + e) * vocab;
                for (std::size_t i = 0; i < vocab; ++i) gr[i] += row_grad[i] * w;
            }
        }
        if (accumulate) {
            for (std::size_t i = 0; i < nv; ++i) grad_expert_logits[i] += final_grad[i];
        } else {
            std::copy(final_grad.begin(), final_grad.end(), grad_expert_logits);
        }
    }
    local.kd_loss = local.routed_slots > 0
                        ? kd_sum / static_cast<double>(local.routed_slots)
                        : 0.0;
    double balance = 0.0, zloss = 0.0;
    const float aux_weight =
        std::max(mcfg.aux_loss_weight, dcfg.moe_aux_weight);
    MoEConfig balance_cfg = mcfg;
    balance_cfg.aux_loss_weight = aux_weight;
    if (grad_router_logits || aux_weight > 0.0f || mcfg.z_loss_weight > 0.0f) {
        if (!moe_load_balance_loss_grad(router_logits, tokens, route,
                                        balance_cfg, grad_router_logits,
                                        &balance, &zloss, accumulate, error)) {
            return false;
        }
    }
    local.aux_loss = aux_weight * balance + mcfg.z_loss_weight * zloss;
    local.total_loss = local.kd_loss + local.aux_loss;
    if (local.routed_slots > 0) {
        for (uint32_t e = 0; e < experts; ++e) {
            local.expert_load[e] /= static_cast<double>(local.routed_slots);
        }
    }
    if (stats) *stats = local;
    return true;
}

}  // namespace qwan::train::distill
