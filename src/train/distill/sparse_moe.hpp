#pragma once

#include "types.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train::distill {

// ---------------------------------------------------------------------------
// Sparse-aware distillation
// ---------------------------------------------------------------------------

struct SparseSupportRow {
    uint32_t row = 0;
    std::vector<uint32_t> indices;  // ascending vocabulary indices
    std::vector<float> teacher_probs;  // normalized over indices (T-scaled)
    double mass = 0.0;  // original teacher probability mass captured (T=1)
};

// Builds a deterministic support per valid row from teacher logits using
// cfg.sparse_top_k (top-k logits) or cfg.sparse_prob_threshold (softmax prob
// >= threshold). If neither is set, the full vocabulary is used. Empty
// supports fall back to the argmax so every valid row contributes.
bool build_sparse_support(const float* teacher_logits, std::size_t rows,
                          std::size_t vocab,
                          const std::vector<uint8_t>* valid_rows,
                          const DistillationConfig& cfg,
                          std::vector<SparseSupportRow>& out,
                          std::string* error = nullptr);

struct SparseKDStats {
    double kd_loss = 0.0;          // mean restricted T^2 KL over valid rows
    double support_mass = 0.0;     // mean captured teacher mass (T=1)
    uint64_t valid_rows = 0;
    uint64_t active_entries = 0;   // teacher support entries across rows
    uint64_t total_vocab_entries = 0;  // valid_rows * vocab
};

// Restricted temperature KD. For each valid row, both student and teacher
// distributions are restricted to the deterministic support and renormalized
// before computing T^2 * KL(p_t^S || p_s^S). The gradient is dense-buffer
// compliant (all elements are zeroed in overwrite mode, then only support
// indices receive T * (p_s^S - p_t^S) / valid_rows; accumulate adds only those
// support entries). This yields sparse non-zero gradient work while keeping
// the KD objective mathematically well-defined.
bool sparse_kd_loss_grad(const float* student_logits,
                         const float* teacher_logits,
                         std::size_t rows, std::size_t vocab,
                         const std::vector<uint8_t>* valid_rows,
                         const DistillationConfig& cfg,
                         float* grad_logits, SparseKDStats* stats = nullptr,
                         bool accumulate = false,
                         std::string* error = nullptr);

// Deterministic magnitude pruning mask. Keeps ceil(count * keep_ratio)
// entries with largest |value| (ties by smaller index). keep_ratio == 0 keeps
// all entries; keep_ratio >= 1 keeps all. Returns number of kept entries.
std::size_t build_magnitude_mask(const float* values, std::size_t count,
                                 float keep_ratio, std::vector<uint8_t>& mask);

// Applies a sparsity mask to gradients in place (mask[i] == 0 -> 0). Returns
// number of non-zero mask entries retained.
std::size_t apply_sparsity_mask(float* grad, std::size_t count,
                                const std::vector<uint8_t>& mask);

// Sparse parameter distillation: projects a dense student gradient onto the
// student sparsity mask and optionally scales retained entries. Useful when a
// sparse student is trained against a dense teacher.
bool sparse_parameter_kd_grad(const float* student_values,
                              const float* teacher_values,
                              std::size_t count, const std::vector<uint8_t>& mask,
                              float scale, float* grad_values,
                              double* masked_mse = nullptr,
                              bool accumulate = false,
                              std::string* error = nullptr);

// ---------------------------------------------------------------------------
// Mixture-of-Experts routing, load balancing and distillation
// ---------------------------------------------------------------------------

struct MoEConfig {
    uint32_t num_experts = 0;
    uint32_t top_k = 1;
    uint32_t capacity_per_expert = 0;  // 0 = unlimited
    float aux_loss_weight = 0.01f;     // Switch-style load-balance loss weight
    float z_loss_weight = 0.0f;        // router logsumexp^2 regularizer weight
    float gate_temperature = 1.0f;     // router softmax temperature
    bool normalize_gates = true;       // renormalize selected top-k gates
    uint64_t seed = 0;
};

bool validate_moe_config(const MoEConfig& cfg, std::string* error = nullptr);

struct MoERoute {
    uint32_t tokens = 0;
    uint32_t experts = 0;
    uint32_t top_k = 0;
    // assignments[t * top_k + k] = expert or kDroppedExpert when overflowed.
    std::vector<uint32_t> assignments;
    std::vector<float> weights;       // gate weights (0 for dropped slots)
    std::vector<float> router_probs;  // tokens * experts (T-scaled softmax)
    std::vector<uint32_t> token_counts;  // routed slots per expert
    std::vector<uint32_t> dropped_per_expert;
    uint32_t dropped_tokens = 0;  // token slots dropped by capacity
    uint32_t routed_tokens = 0;

    static constexpr uint32_t kDroppedExpert = 0xFFFFFFFFu;
};

// Deterministic token-choice top-k routing with optional per-expert capacity
// (ties resolved by lower token index then lower expert index). Gates are
// computed from softmax(router_logits / gate_temperature). Router gradients
// are intentionally not derived from gate weights in expert KD (detached
// gates); load balancing and z-loss train the router.
bool route_tokens(const float* router_logits, uint32_t tokens,
                  const MoEConfig& cfg, MoERoute& out,
                  std::string* error = nullptr);

// Switch-style auxiliary load balancing loss plus optional router z-loss:
//   balance = E * sum_e f_e * P_e
//   z = mean_t (logsumexp(logits_t))^2
//   total = aux_loss_weight * balance + z_loss_weight * z
// f_e is the detached fraction of routed slots assigned to expert e (slot
// count normalized by tokens * top_k); P_e = mean_t softmax(logits_t)[e].
// Gradients are written wrt router_logits (overwrite unless accumulate).
bool moe_load_balance_loss_grad(const float* router_logits, uint32_t tokens,
                                const MoERoute& route, const MoEConfig& cfg,
                                float* grad_router_logits,
                                double* balance_loss = nullptr,
                                double* z_loss = nullptr,
                                bool accumulate = false,
                                std::string* error = nullptr);

struct MoEKDStats {
    double kd_loss = 0.0;
    double aux_loss = 0.0;
    double total_loss = 0.0;
    uint64_t routed_slots = 0;
    uint32_t dropped_slots = 0;
    std::vector<double> expert_load;  // fraction of routed slots per expert
};

// Expert-routed distillation against a dense teacher. `student_expert_logits`
// has shape [tokens, experts, vocab] (row-major), teacher logits [tokens,
// vocab], router logits [tokens, experts]. For each not-dropped top-k slot the
// expert's logits receive temperature KD against the teacher row, weighted by
// its normalized gate weight and averaged over routed slots. Gradients:
//   grad_expert_logits: overwrite/accumulate as requested.
//   grad_router_logits: receives load-balance/z-loss gradients scaled by
//     cfg.moe_aux_weight (and/or distill cfg.moe_aux_weight if larger) when
//     provided; zeroed in overwrite mode.
bool moe_distill_loss_grad(const float* student_expert_logits,
                           const float* teacher_logits,
                           const float* router_logits, uint32_t tokens,
                           uint32_t experts, uint32_t vocab,
                           const std::vector<uint8_t>* valid_rows,
                           const DistillationConfig& dcfg,
                           const MoEConfig& mcfg,
                           float* grad_expert_logits,
                           float* grad_router_logits,
                           MoEKDStats* stats = nullptr,
                           bool accumulate = false,
                           std::string* error = nullptr);

}  // namespace qwan::train::distill
