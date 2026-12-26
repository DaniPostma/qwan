#include "plan.hpp"
#include "packing.hpp"

#include <algorithm>
#include <cctype>
#include <limits>

namespace qwan {
namespace quant {
namespace {

std::string to_lower_ascii(std::string_view text) {
    std::string out(text.begin(), text.end());
    for (char& c : out) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return out;
}

std::string trim_ascii(std::string_view text) {
    size_t b = 0;
    size_t e = text.size();
    while (b < e && std::isspace(static_cast<unsigned char>(text[b]))) ++b;
    while (e > b && std::isspace(static_cast<unsigned char>(text[e - 1]))) --e;
    return std::string(text.substr(b, e - b));
}

bool all_digits(std::string_view s) {
    if (s.empty()) return false;
    for (char c : s) {
        if (c < '0' || c > '9') return false;
    }
    return true;
}

bool is_name_pattern_match(std::string_view name, std::string_view pattern) {
    if (pattern.empty()) return true;
    const bool has_wild = pattern.find('*') != std::string_view::npos ||
                          pattern.find('?') != std::string_view::npos;
    if (!has_wild) {
        if (all_digits(pattern)) {
            std::string needle = "layers.";
            needle.append(pattern.data(), pattern.size());
            if (name.find(needle) != std::string_view::npos) return true;
            std::string alt = "layer.";
            alt.append(pattern.data(), pattern.size());
            if (name == alt) return true;
            return name == pattern;
        }
        return name.find(pattern) != std::string_view::npos;
    }
    return MixedPrecisionPlan::glob_match(pattern, name);
}

}  // namespace

const char* layer_role_name(LayerRole role) {
    switch (role) {
        case LayerRole::Unknown: return "unknown";
        case LayerRole::Embedding: return "embedding";
        case LayerRole::LmHead: return "lm_head";
        case LayerRole::Norm: return "norm";
        case LayerRole::Linear: return "linear";
        case LayerRole::Attention: return "attention";
        case LayerRole::FFN: return "ffn";
        case LayerRole::Router: return "router";
        case LayerRole::Other: return "other";
    }
    return "unknown";
}

const char* tensor_precision_name(TensorPrecision p) {
    switch (p) {
        case TensorPrecision::Quantized: return "quantized";
        case TensorPrecision::F32: return "f32";
        case TensorPrecision::F16: return "f16";
        case TensorPrecision::BF16: return "bf16";
    }
    return "unknown";
}

bool parse_layer_role(std::string_view text, LayerRole& out) {
    const std::string s = to_lower_ascii(trim_ascii(text));
    if (s == "embedding" || s == "embed" || s == "embed_tokens" ||
        s == "wte" || s == "tok_embeddings") {
        out = LayerRole::Embedding;
    } else if (s == "lm_head" || s == "lmhead" || s == "head" ||
               s == "output" || s == "output_head" || s == "classifier") {
        out = LayerRole::LmHead;
    } else if (s == "norm" || s == "rmsnorm" || s == "rms_norm" ||
               s == "layernorm" || s == "layer_norm" || s == "ln") {
        out = LayerRole::Norm;
    } else if (s == "linear" || s == "proj" || s == "projection") {
        out = LayerRole::Linear;
    } else if (s == "attention" || s == "attn" || s == "self_attn") {
        out = LayerRole::Attention;
    } else if (s == "ffn" || s == "mlp" || s == "feedforward" ||
               s == "feed_forward") {
        out = LayerRole::FFN;
    } else if (s == "router" || s == "gate" || s == "routing") {
        out = LayerRole::Router;
    } else if (s == "other") {
        out = LayerRole::Other;
    } else if (s == "unknown") {
        out = LayerRole::Unknown;
    } else {
        return false;
    }
    return true;
}

uint32_t PlanTarget::nominal_bits() const {
    switch (precision) {
        case TensorPrecision::Quantized:
            return static_cast<uint32_t>(codec_traits(spec).storage_bits);
        case TensorPrecision::F32:
            return 32;
        case TensorPrecision::F16:
        case TensorPrecision::BF16:
            return 16;
    }
    return 0;
}

bool MixedPrecisionPlan::glob_match(std::string_view pattern,
                                    std::string_view text) {
    size_t pi = 0;
    size_t ti = 0;
    size_t star = std::string_view::npos;
    size_t star_text = 0;
    while (ti < text.size()) {
        if (pi < pattern.size() &&
            (pattern[pi] == '?' || pattern[pi] == text[ti])) {
            ++pi;
            ++ti;
        } else if (pi < pattern.size() && pattern[pi] == '*') {
            star = pi++;
            star_text = ti;
        } else if (star != std::string_view::npos) {
            pi = star + 1;
            ti = ++star_text;
        } else {
            return false;
        }
    }
    while (pi < pattern.size() && pattern[pi] == '*') ++pi;
    return pi == pattern.size();
}

Status MixedPrecisionPlan::parse_min_layer_bits(std::string_view entry,
                                                std::string& pattern,
                                                uint32_t& bits) {
    const std::string trimmed = trim_ascii(entry);
    const size_t colon = trimmed.rfind(':');
    if (colon == std::string::npos || colon == 0 || colon + 1 >= trimmed.size()) {
        return Status::error(StatusCode::InvalidArgument,
                             "min_layer_bits entry must be <pattern>:<bits>");
    }
    pattern = trim_ascii(std::string_view(trimmed).substr(0, colon));
    const std::string bits_text = trim_ascii(std::string_view(trimmed).substr(colon + 1));
    if (pattern.empty() || !all_digits(bits_text)) {
        return Status::error(StatusCode::InvalidArgument,
                             "min_layer_bits pattern or bit width is malformed");
    }
    uint32_t value = 0;
    try {
        size_t consumed = 0;
        const unsigned long parsed = std::stoul(bits_text, &consumed, 10);
        if (consumed != bits_text.size() || parsed > 32ul) {
            return Status::error(StatusCode::OutOfRange,
                                 "min_layer_bits width out of range");
        }
        value = static_cast<uint32_t>(parsed);
    } catch (...) {
        return Status::error(StatusCode::InvalidArgument,
                             "min_layer_bits width is not numeric");
    }
    if (value != 2 && value != 3 && value != 4 && value != 8 &&
        value != 16 && value != 32) {
        return Status::error(StatusCode::Unsupported,
                             "min_layer_bits width must be 2,3,4,8,16 or 32");
    }
    bits = value;
    return Status::success();
}

Status MixedPrecisionPlan::target_for_bits(const CodecSpec& base, uint32_t bits,
                                           PlanTarget& out) {
    if (bits == 32) {
        out = PlanTarget::f32();
        return Status::success();
    }
    if (bits == 16) {
        out = PlanTarget::f16();
        return Status::success();
    }
    if (bits != 2 && bits != 3 && bits != 4 && bits != 8) {
        return Status::error(StatusCode::Unsupported,
                             "unsupported target bit width");
    }
    CodecSpec spec = base;
    switch (bits) {
        case 2: spec.codec = CodecId::Int2; break;
        case 3: spec.codec = CodecId::Int3; break;
        case 4: spec.codec = CodecId::Int4; break;
        case 8: spec.codec = CodecId::Int8; break;
        default: break;
    }
    if (spec.scale_format == ScaleFormat::E8M0) {
        spec.scale_format = ScaleFormat::F16;
    }
    if (!spec.symmetric && spec.zero_point_format == ZeroPointFormat::None) {
        spec.zero_point_format = ZeroPointFormat::I32;
    }
    Status s = validate_codec_spec(spec);
    if (!s.ok()) return s;
    out = PlanTarget::quantized(spec);
    return Status::success();
}

Status MixedPrecisionPlan::set_config(MixedPrecisionConfig config) {
    Status s = validate_codec_spec(config.default_spec);
    if (!s.ok()) return s;
    for (const std::string& entry : config.min_layer_bits) {
        std::string pattern;
        uint32_t bits = 0;
        s = parse_min_layer_bits(entry, pattern, bits);
        if (!s.ok()) return s;
    }
    for (const MixedPrecisionRule& rule : config.rules) {
        if (rule.target.precision > TensorPrecision::BF16) {
            return Status::error(StatusCode::InvalidArgument,
                                 "rule has unknown tensor precision");
        }
        if (rule.target.is_quantized()) {
            s = validate_codec_spec(rule.target.spec);
            if (!s.ok()) return s;
        }
    }
    config_ = std::move(config);
    return Status::success();
}

Status MixedPrecisionPlan::add_rule(MixedPrecisionRule rule) {
    MixedPrecisionConfig next = config_;
    next.rules.push_back(std::move(rule));
    return set_config(std::move(next));
}

Status MixedPrecisionPlan::resolve(const std::string& name, LayerRole role,
                                   PlanTarget& out) const {
    const MixedPrecisionRule* best = nullptr;
    for (const MixedPrecisionRule& rule : config_.rules) {
        if (rule.role != LayerRole::Unknown && rule.role != role) continue;
        if (!is_name_pattern_match(name, rule.pattern)) continue;
        if (best == nullptr || rule.priority >= best->priority) {
            best = &rule;
        }
    }
    PlanTarget target;
    if (best != nullptr) {
        target = best->target;
    } else {
        bool sensitive = false;
        for (const std::string& pattern : config_.sensitive_layer_patterns) {
            if (is_name_pattern_match(name, pattern)) {
                sensitive = true;
                break;
            }
        }
        if (sensitive) {
            target = PlanTarget::f16();
        } else if (role == LayerRole::Embedding && config_.keep_embeddings_fp16) {
            target = PlanTarget::f16();
        } else if (role == LayerRole::LmHead && config_.keep_lm_head_fp16) {
            target = PlanTarget::f16();
        } else if (role == LayerRole::Norm && config_.skip_norm_layers) {
            target = PlanTarget::f32();
        } else {
            target = PlanTarget::quantized(config_.default_spec);
        }
    }

    // Apply minimum bit-width floors (largest effective floor wins).
    for (const std::string& entry : config_.min_layer_bits) {
        std::string pattern;
        uint32_t bits = 0;
        Status s = parse_min_layer_bits(entry, pattern, bits);
        if (!s.ok()) return s;
        if (!is_name_pattern_match(name, pattern)) continue;
        const uint32_t current = target.nominal_bits();
        if (current >= bits) continue;
        const CodecSpec base = target.is_quantized() ? target.spec
                                                     : config_.default_spec;
        PlanTarget raised;
        s = target_for_bits(base, bits, raised);
        if (!s.ok()) return s;
        target = raised;
    }

    if (target.is_quantized()) {
        Status s = validate_codec_spec(target.spec);
        if (!s.ok()) return s;
    }
    out = target;
    return Status::success();
}

Status MixedPrecisionPlan::plan_tensor(const TensorDescriptor& t,
                                       PlannedTensor& out) const {
    if (t.rows < 0 || t.cols < 0) {
        return Status::error(StatusCode::InvalidArgument,
                             "negative tensor dimensions in plan");
    }
    PlanTarget target;
    Status s = resolve(t.name, t.role, target);
    if (!s.ok()) return s;

    out = PlannedTensor{};
    out.name = t.name;
    out.role = t.role;
    out.rows = t.rows;
    out.cols = t.cols;
    out.target = target;
    out.layout = t.layout;

    int64_t numel = 0;
    if (!checked_mul_i64(t.rows, t.cols, numel)) {
        return Status::error(StatusCode::Overflow, "tensor element count overflow");
    }
    if (target.is_quantized()) {
        TensorLayout layout;
        s = compute_tensor_layout(target.spec, t.rows, t.cols, layout);
        if (!s.ok()) return s;
        int64_t payload_bytes = 0;
        s = layout_payload_bytes(target.spec, t.rows, t.cols, t.layout,
                                 payload_bytes);
        if (!s.ok()) return s;
        int64_t slots = 0;
        s = packed_slot_count(target.spec, t.rows, t.cols, t.layout, slots);
        if (!s.ok()) return s;
        int64_t logical_slots = 0;
        if (!checked_mul_i64(t.rows, t.cols, logical_slots)) {
            return Status::error(StatusCode::Overflow, "slot count overflow");
        }
        int64_t pad = slots >= logical_slots ? (slots - logical_slots) : 0;
        int64_t total = 0;
        if (!checked_add_i64(payload_bytes, layout.scale_bytes, total) ||
            !checked_add_i64(total, layout.zero_point_bytes, total)) {
            return Status::error(StatusCode::Overflow,
                                 "planned tensor byte count overflow");
        }
        out.payload_bytes = static_cast<uint64_t>(payload_bytes);
        out.scale_bytes = static_cast<uint64_t>(layout.scale_bytes);
        out.zero_point_bytes = static_cast<uint64_t>(layout.zero_point_bytes);
        out.bytes = static_cast<uint64_t>(total);
        out.padding_slots = static_cast<uint64_t>(pad);
    } else {
        int64_t elem_bytes = (target.precision == TensorPrecision::F32) ? 4 : 2;
        int64_t total = 0;
        if (!checked_mul_i64(numel, elem_bytes, total)) {
            return Status::error(StatusCode::Overflow,
                                 "planned float tensor byte count overflow");
        }
        out.payload_bytes = static_cast<uint64_t>(total);
        out.scale_bytes = 0;
        out.zero_point_bytes = 0;
        out.bytes = static_cast<uint64_t>(total);
        out.padding_slots = 0;
    }
    return Status::success();
}

Status MixedPrecisionPlan::estimate_model(
    const std::vector<TensorDescriptor>& tensors, PlanByteSummary& out) const {
    out = PlanByteSummary{};
    out.tensors.reserve(tensors.size());
    for (const TensorDescriptor& t : tensors) {
        PlannedTensor pt;
        Status s = plan_tensor(t, pt);
        if (!s.ok()) return s;
        int64_t numel = 0;
        if (!checked_mul_i64(t.rows, t.cols, numel)) {
            return Status::error(StatusCode::Overflow,
                                 "tensor element count overflow");
        }
        const uint64_t add_bytes = pt.bytes;
        const uint64_t add_params = static_cast<uint64_t>(numel);
        if (out.total_bytes > std::numeric_limits<uint64_t>::max() - add_bytes ||
            out.params > std::numeric_limits<uint64_t>::max() - add_params) {
            return Status::error(StatusCode::Overflow,
                                 "model plan byte/param total overflow");
        }
        out.total_bytes += add_bytes;
        out.params += add_params;
        out.tensor_count += 1;
        if (pt.target.is_quantized()) {
            out.quantized_count += 1;
            out.quantized_bytes += add_bytes;
        } else {
            out.float_count += 1;
            out.float_bytes += add_bytes;
        }
        out.tensors.push_back(std::move(pt));
    }
    if (out.params > 0) {
        if (out.params > std::numeric_limits<uint64_t>::max() / 4ull) {
            out.f32_baseline_bytes = 0;
            out.f16_baseline_bytes = 0;
            return Status::error(StatusCode::Overflow,
                                 "plan baseline byte count overflow");
        }
        out.f32_baseline_bytes = out.params * 4ull;
        out.f16_baseline_bytes = out.params * 2ull;
        out.average_bits_per_param =
            static_cast<double>(out.total_bytes) * 8.0 /
            static_cast<double>(out.params);
        if (out.f32_baseline_bytes > 0) {
            out.saved_percent_vs_f32 =
                (1.0 - static_cast<double>(out.total_bytes) /
                           static_cast<double>(out.f32_baseline_bytes)) *
                100.0;
        }
        if (out.f16_baseline_bytes > 0) {
            out.saved_percent_vs_f16 =
                (1.0 - static_cast<double>(out.total_bytes) /
                           static_cast<double>(out.f16_baseline_bytes)) *
                100.0;
        }
    }
    return Status::success();
}

}  // namespace quant
}  // namespace qwan
