#pragma once

#include "../types.hpp"

#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan::train::distill {

// ---------------------------------------------------------------------------
// Shared configuration / result records for teacher -> student distillation.
// Everything here is plain data; computation lives in kd.*, hints.*,
// sparse_moe.*, teacher_cache.*, tradeoff.*, pipeline.* and distill.*.
// ---------------------------------------------------------------------------

enum class QuantBits : uint32_t {
    F32 = 32,
    INT8 = 8,
    INT4 = 4,
};

struct DistillationConfig {
    float temperature = 2.0f;       // KD softmax temperature (must be > 0)
    float kd_weight = 1.0f;         // weight of temperature-scaled KL(T || S)
    float hard_weight = 0.0f;       // weight of hard-label CE (0 = pure KD)
    float attention_weight = 1.0f;  // base attention hint weight
    float feature_weight = 1.0f;    // base feature hint weight
    bool use_cosine_feature = false;// cosine feature loss instead of MSE
    uint32_t hint_warmup_steps = 0; // linear ramp in [0, warmup_steps]
    uint32_t hint_decay_start = 0;  // start step of linear decay (0 = never)
    uint32_t hint_decay_steps = 0;  // decay duration; weight reaches 0 at end
    bool accumulate_grads = false;  // overwrite (false) vs add (true)
    bool normalize_by_tokens = true;// mean over valid rows
    uint64_t seed = 0;              // deterministic sampling / projections
    // Optional sparse KD overrides. When sparse.enabled is false the full
    // vocabulary distribution is used.
    uint32_t sparse_top_k = 0;      // >0: KD restricted to top-k teacher logits
    float sparse_prob_threshold = 0.0f; // >0: teacher prob threshold support
    float sparse_keep_ratio = 0.0f; // >0: parameter pruning/keep ratio
    float moe_aux_weight = 0.0f;    // load-balancing loss weight (MoE only)
};

bool validate_distillation_config(const DistillationConfig& cfg,
                                  std::string* error = nullptr);

// One mapping row between a teacher layer and a student layer. Names are
// normalized (lowercase, '-' -> '.', common prefix stripped) for lookup; see
// hints.hpp for layer_mapping helpers.
struct LayerMapEntry {
    std::string teacher;
    std::string student;
    bool use_attention = true;
    bool use_features = true;
    float attention_scale = 1.0f;
    float feature_scale = 1.0f;
};

struct LayerMapping {
    std::vector<LayerMapEntry> entries;

    bool empty() const { return entries.empty(); }

    // Deterministic mapping for auto-generated configs: evenly samples teacher
    // layers for each student layer using integer floor arithmetic.
    static LayerMapping uniform(const std::string& teacher_prefix,
                                uint32_t teacher_layers,
                                const std::string& student_prefix,
                                uint32_t student_layers);
};

// Per-row feature hint tensor. `rows * cols` values in row-major order.
struct FeatureMap {
    uint32_t layer_id = 0;
    uint32_t rows = 0;
    uint32_t cols = 0;
    std::vector<float> values;
};

// Attention probabilities or logits for one layer/head. For attention hints
// values are teacher probabilities [rows, cols] (rows softmax-normalized).
struct AttentionMap {
    uint32_t layer_id = 0;
    uint32_t head = 0;
    uint32_t rows = 0;
    uint32_t cols = 0;
    std::vector<float> values;
};

struct FeatureGradient {
    uint32_t layer_id = 0;
    uint32_t rows = 0;
    uint32_t cols = 0;
    std::vector<float> values;
};

struct AttentionGradient {
    uint32_t layer_id = 0;
    uint32_t head = 0;
    uint32_t rows = 0;
    uint32_t cols = 0;
    std::vector<float> values;
};

// Complete student output for one batch. Every map is aligned with input
// rows/tokens in row-major order.
struct StudentOutput {
    uint32_t rows = 0;
    uint32_t vocab = 0;
    std::vector<float> logits;  // rows * vocab
    std::vector<FeatureMap> features;
    // Attention logits: the student hooks provide pre-softmax scores; the
    // hint loss performs a numerically stable row-wise softmax.
    std::vector<AttentionMap> attentions;
};

struct StudentGradients {
    std::vector<float> logits;  // rows * vocab
    std::vector<FeatureGradient> features;
    std::vector<AttentionGradient> attentions;
};

// Model adapter used by the Distiller. `forward` receives flattened input
// token ids [batch * seq_len], labels [batch * seq_len] (may be empty) and a
// boolean train/eval flag. `backward` receives accumulated gradients for the
// same rows/shape produced by the matching forward call.
struct StudentHooks {
    uint32_t batch_size = 0;
    uint32_t seq_len = 0;
    std::function<bool(const std::vector<int32_t>& input_ids,
                       const std::vector<int32_t>& labels, bool training,
                       StudentOutput& out, std::string* error)> forward;
    std::function<bool(const StudentGradients& grads, std::string* error)> backward;
};

// A cached teacher record for offline distillation (A21 compatible, see
// teacher_cache.hpp). Labels: -100 / ignore_index marks masked positions.
struct TraceRecord {
    uint64_t sample_id = 0;
    uint64_t step = 0;
    uint32_t rows = 0;   // token positions (batch * seq_len)
    uint32_t vocab = 0;
    std::vector<int32_t> input_ids;
    std::vector<int32_t> labels;
    std::vector<uint8_t> valid_rows; // optional; empty = all valid
    std::vector<float> teacher_logits; // rows * vocab
    std::vector<FeatureMap> teacher_features;
    std::vector<AttentionMap> teacher_attentions;

    bool row_valid(uint32_t r) const {
        return valid_rows.empty() ? r < rows : (r < valid_rows.size() && valid_rows[r] != 0);
    }
};

// Step-level training statistics. All losses are unweighted means unless
// noted; `total_loss` is the weighted objective passed to backward().
struct DistillStepStats {
    uint64_t step = 0;
    uint32_t samples = 0;
    uint64_t tokens = 0;
    double total_loss = 0.0;
    double kd_loss = 0.0;
    double hard_loss = 0.0;
    double attention_loss = 0.0;
    double feature_loss = 0.0;
    double moe_aux_loss = 0.0;
    double teacher_entropy = 0.0;
    uint64_t flops = 0;
    uint64_t trace_bytes = 0;
    uint32_t dropped_expert_tokens = 0;
    std::vector<double> expert_load;
};

struct DistillSummary {
    uint64_t steps = 0;
    uint64_t samples = 0;
    uint64_t tokens = 0;
    uint64_t flops = 0;
    uint64_t trace_bytes = 0;
    double mean_kd_loss = 0.0;
    double mean_hard_loss = 0.0;
    double mean_feature_loss = 0.0;
    double mean_attention_loss = 0.0;
    double mean_moe_aux_loss = 0.0;
    double mean_total_loss = 0.0;
    std::vector<double> loss_history; // total loss per optimizer call
};

struct BudgetConfig {
    uint64_t max_tokens = 0;      // 0 = unlimited
    uint64_t max_samples = 0;     // 0 = unlimited
    uint64_t max_steps = 0;       // 0 = unlimited
    uint64_t max_flops = 0;       // 0 = unlimited
    uint64_t max_trace_bytes = 0; // 0 = unlimited
};

bool validate_budget_config(const BudgetConfig& cfg, std::string* error = nullptr);

struct BudgetSnapshot {
    uint64_t tokens = 0;
    uint64_t samples = 0;
    uint64_t steps = 0;
    uint64_t flops = 0;
    uint64_t trace_bytes = 0;
    uint64_t remaining_tokens = 0;
    uint64_t remaining_samples = 0;
    uint64_t remaining_steps = 0;
    uint64_t remaining_flops = 0;
    uint64_t remaining_trace_bytes = 0;
    bool exhausted = false;
};

// Deterministic budget accounting. Saturating arithmetic avoids overflow.
class BudgetTracker {
public:
    BudgetTracker() = default;
    explicit BudgetTracker(BudgetConfig config) : config_(config) {}

    const BudgetConfig& config() const { return config_; }
    void set_config(const BudgetConfig& config) { config_ = config; }

    bool can_consume(uint64_t tokens, uint64_t samples, uint64_t flops,
                     uint64_t trace_bytes, uint64_t steps = 0) const;
    bool consume(uint64_t tokens, uint64_t samples, uint64_t flops,
                 uint64_t trace_bytes, uint64_t steps = 0);
    void reset();

    uint64_t tokens() const { return tokens_; }
    uint64_t samples() const { return samples_; }
    uint64_t steps() const { return steps_; }
    uint64_t flops() const { return flops_; }
    uint64_t trace_bytes() const { return trace_bytes_; }
    bool exhausted() const;
    BudgetSnapshot snapshot() const;

private:
    BudgetConfig config_;
    uint64_t tokens_ = 0;
    uint64_t samples_ = 0;
    uint64_t steps_ = 0;
    uint64_t flops_ = 0;
    uint64_t trace_bytes_ = 0;
};

// Rough analytic FLOP estimate for one distillation step: student forward +
// backward (6 * active_params per token), KD/CE vocabulary projection
// (4 * vocab per token) and hint projection overhead.
uint64_t estimate_distill_flops(uint64_t active_params, uint64_t tokens,
                                uint64_t vocab, bool attention_hints,
                                bool feature_hints);

// JSON helpers shared by reports (stable key ordering, 2-space indent).
std::string json_escape(const std::string& in);
std::string format_double(double v, int precision = 6);

}  // namespace qwan::train::distill
