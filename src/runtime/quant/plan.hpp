// QWAN runtime quantization: mixed-precision per-layer plans.
//
// Resolves a tensor/layer (name + semantic role) to either a quantized codec
// descriptor or a floating storage precision (f32/f16/bf16). Pattern rules can
// override any default; sensitive patterns and minimum bit-width floors are
// applied deterministically so plans are reproducible across compiler runs.
#pragma once

#include "codec.hpp"

#include <cstdint>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace qwan {
namespace quant {

enum class LayerRole : uint8_t {
    Unknown = 0,
    Embedding,
    LmHead,
    Norm,
    Linear,
    Attention,
    FFN,
    Router,
    Other,
};

enum class TensorPrecision : uint8_t {
    Quantized = 0,
    F32 = 1,
    F16 = 2,
    BF16 = 3,
};

const char* layer_role_name(LayerRole role);
const char* tensor_precision_name(TensorPrecision p);
bool parse_layer_role(std::string_view text, LayerRole& out);

struct PlanTarget {
    TensorPrecision precision = TensorPrecision::Quantized;
    CodecSpec spec{};

    static PlanTarget quantized(const CodecSpec& s) {
        PlanTarget t;
        t.precision = TensorPrecision::Quantized;
        t.spec = s;
        return t;
    }
    static PlanTarget f32() {
        PlanTarget t;
        t.precision = TensorPrecision::F32;
        return t;
    }
    static PlanTarget f16() {
        PlanTarget t;
        t.precision = TensorPrecision::F16;
        return t;
    }
    static PlanTarget bf16() {
        PlanTarget t;
        t.precision = TensorPrecision::BF16;
        return t;
    }

    bool is_quantized() const { return precision == TensorPrecision::Quantized; }
    // Storage bits excluding quantization metadata for floats / raw codes.
    uint32_t nominal_bits() const;
};

struct MixedPrecisionRule {
    std::string pattern;  // glob ('*', '?'); empty matches all names
    LayerRole role = LayerRole::Unknown;  // Unknown matches all roles
    PlanTarget target;
    int priority = 0;  // higher wins; later rules win equal priority
};

struct MixedPrecisionConfig {
    CodecSpec default_spec = int4_per_group_sym(64);
    bool keep_embeddings_fp16 = true;
    bool keep_lm_head_fp16 = true;
    bool skip_norm_layers = true;  // keep norms in f32
    std::vector<std::string> sensitive_layer_patterns;
    // Entries as "<glob-pattern>:<min-bits>"; bits in {2,3,4,8,16,32}.
    std::vector<std::string> min_layer_bits;
    std::vector<MixedPrecisionRule> rules;
};

struct TensorDescriptor {
    std::string name;
    LayerRole role = LayerRole::Unknown;
    int64_t rows = 0;
    int64_t cols = 0;
    WeightLayout layout = WeightLayout::Sequential;
};

struct PlannedTensor {
    std::string name;
    LayerRole role = LayerRole::Unknown;
    int64_t rows = 0;
    int64_t cols = 0;
    PlanTarget target;
    WeightLayout layout = WeightLayout::Sequential;
    uint64_t bytes = 0;
    uint64_t payload_bytes = 0;
    uint64_t scale_bytes = 0;
    uint64_t zero_point_bytes = 0;
    uint64_t padding_slots = 0;
};

struct PlanByteSummary {
    uint64_t tensor_count = 0;
    uint64_t quantized_count = 0;
    uint64_t float_count = 0;
    uint64_t total_bytes = 0;
    uint64_t quantized_bytes = 0;
    uint64_t float_bytes = 0;
    uint64_t params = 0;
    uint64_t f32_baseline_bytes = 0;
    uint64_t f16_baseline_bytes = 0;
    double average_bits_per_param = 0.0;
    double saved_percent_vs_f32 = 0.0;
    double saved_percent_vs_f16 = 0.0;
    std::vector<PlannedTensor> tensors;
};

class MixedPrecisionPlan {
public:
    MixedPrecisionPlan() = default;
    explicit MixedPrecisionPlan(MixedPrecisionConfig config);

    // Validates default spec, rules, min-bit entries and patterns. On failure
    // the previous configuration is left unchanged.
    Status set_config(MixedPrecisionConfig config);
    const MixedPrecisionConfig& config() const { return config_; }

    // Appends a rule (validated via set_config validation rules).
    Status add_rule(MixedPrecisionRule rule);

    // Resolves the effective target for a tensor name/role.
    Status resolve(const std::string& name, LayerRole role,
                   PlanTarget& out) const;

    // Resolves and computes exact stored bytes for one tensor.
    Status plan_tensor(const TensorDescriptor& t, PlannedTensor& out) const;

    // Plans and sums a whole model tensor list.
    Status estimate_model(const std::vector<TensorDescriptor>& tensors,
                          PlanByteSummary& out) const;

    // Glob matching supporting '*' (any run) and '?' (one byte).
    static bool glob_match(std::string_view pattern, std::string_view text);

    // Parses "<pattern>:<bits>". Returns Unsupported for unsupported widths.
    static Status parse_min_layer_bits(std::string_view entry,
                                       std::string& pattern, uint32_t& bits);

    // Converts a bit-width floor into a target based on a base quantized spec.
    static Status target_for_bits(const CodecSpec& base, uint32_t bits,
                                  PlanTarget& out);

private:
    bool matches_name_rule(std::string_view name, std::string_view pattern) const;
    MixedPrecisionConfig config_{};
};

}  // namespace quant
}  // namespace qwan
