#include "bandwidth.hpp"
#include "packing.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

namespace qwan {
namespace quant {
namespace {

bool checked_mul_u64(uint64_t a, uint64_t b, uint64_t& out) {
    if (a == 0 || b == 0) {
        out = 0;
        return true;
    }
    if (a > std::numeric_limits<uint64_t>::max() / b) return false;
    out = a * b;
    return true;
}

bool checked_add_u64(uint64_t a, uint64_t b, uint64_t& out) {
    if (a > std::numeric_limits<uint64_t>::max() - b) return false;
    out = a + b;
    return true;
}

Status quantized_bytes(const CodecSpec& spec, int64_t rows, int64_t cols,
                       WeightLayout layout, uint64_t& out) {
    TensorLayout tl;
    Status s = compute_tensor_layout(spec, rows, cols, tl);
    if (!s.ok()) return s;
    int64_t payload = 0;
    s = layout_payload_bytes(spec, rows, cols, layout, payload);
    if (!s.ok()) return s;
    int64_t total = 0;
    if (!checked_add_i64(payload, tl.scale_bytes, total) ||
        !checked_add_i64(total, tl.zero_point_bytes, total)) {
        return Status::error(StatusCode::Overflow, "tensor byte count overflow");
    }
    out = static_cast<uint64_t>(total);
    return Status::success();
}

Status add_size(uint64_t& accum, uint64_t value) {
    uint64_t next = 0;
    if (!checked_add_u64(accum, value, next)) {
        return Status::error(StatusCode::Overflow, "model byte total overflow");
    }
    accum = next;
    return Status::success();
}

}  // namespace

double ideal_token_rate(uint64_t bytes_per_token, double bandwidth_gbps) {
    if (bytes_per_token == 0 || !(bandwidth_gbps > 0.0) ||
        !std::isfinite(bandwidth_gbps)) {
        return 0.0;
    }
    return (bandwidth_gbps * 1e9) / static_cast<double>(bytes_per_token);
}

Status account_codec(const CodecSpec& spec, int64_t rows, int64_t cols,
                     WeightLayout layout, CodecBandwidth& out) {
    out = CodecBandwidth{};
    out.spec = spec;
    out.rows = rows;
    out.cols = cols;
    out.layout = layout;
    TensorLayout tl;
    Status s = compute_tensor_layout(spec, rows, cols, tl);
    if (!s.ok()) return s;
    int64_t payload = 0;
    s = layout_payload_bytes(spec, rows, cols, layout, payload);
    if (!s.ok()) return s;
    int64_t slots = 0;
    s = packed_slot_count(spec, rows, cols, layout, slots);
    if (!s.ok()) return s;
    int64_t elems = 0;
    if (!checked_mul_i64(rows, cols, elems)) {
        return Status::error(StatusCode::Overflow, "element count overflow");
    }
    int64_t total = 0;
    if (!checked_add_i64(payload, tl.scale_bytes, total) ||
        !checked_add_i64(total, tl.zero_point_bytes, total)) {
        return Status::error(StatusCode::Overflow, "tensor byte count overflow");
    }
    out.elements = static_cast<uint64_t>(elems);
    out.payload_bytes = static_cast<uint64_t>(payload);
    out.scales_bytes = static_cast<uint64_t>(tl.scale_bytes);
    out.zero_points_bytes = static_cast<uint64_t>(tl.zero_point_bytes);
    out.total_bytes = static_cast<uint64_t>(total);
    out.padding_slots = static_cast<uint64_t>(slots > elems ? (slots - elems) : 0);
    const CodecTraits traits = codec_traits(spec);
    out.raw_bits_per_param = static_cast<double>(traits.storage_bits);
    if (elems <= 0) return Status::success();
    out.effective_bits_per_param =
        static_cast<double>(total) * 8.0 / static_cast<double>(elems);
    out.metadata_bits_per_param =
        out.effective_bits_per_param - out.raw_bits_per_param;
    const double f32_bytes = static_cast<double>(elems) * 4.0;
    out.compression_ratio_vs_f32 =
        total > 0 ? (f32_bytes / static_cast<double>(total)) : 0.0;
    out.saved_percent_vs_f32 =
        (1.0 - static_cast<double>(total) / f32_bytes) * 100.0;
    out.saved_percent_vs_f16 =
        (1.0 - static_cast<double>(total) * 8.0 /
                   (static_cast<double>(elems) * 16.0)) *
        100.0;
    return Status::success();
}

Status account_codec(const CodecSpec& spec, int64_t rows, int64_t cols,
                     CodecBandwidth& out) {
    return account_codec(spec, rows, cols, WeightLayout::Sequential, out);
}

Status model_bandwidth_report(const ModelShape& shape,
                              const ModelBandwidthConfig& config,
                              ModelBandwidthReport& out) {
    if (shape.layers < 0 || shape.hidden < 0 || shape.ffn < 0 ||
        shape.heads < 0 || shape.kv_heads < 0 || shape.head_dim < 0 ||
        shape.vocab < 0 || config.context < 0) {
        return Status::error(StatusCode::InvalidArgument,
                             "negative model shape or context");
    }
    Status s = validate_codec_spec(config.weight_spec);
    if (!s.ok()) return s;
    if (config.quantize_lm_head) {
        s = validate_codec_spec(config.head_spec);
        if (!s.ok()) return s;
    }
    if (config.kv_bits != 4 && config.kv_bits != 8 &&
        config.kv_bits != 16 && config.kv_bits != 32) {
        return Status::error(StatusCode::Unsupported,
                             "kv_bits must be 4, 8, 16 or 32");
    }
    if (config.head_float_bits != 16 && config.head_float_bits != 32) {
        return Status::error(StatusCode::InvalidArgument,
                             "head_float_bits must be 16 or 32");
    }
    if (!config.keep_norms_f32 && config.norm_bits != 16 &&
        config.norm_bits != 32) {
        return Status::error(StatusCode::InvalidArgument,
                             "norm_bits must be 16 or 32");
    }
    if (!(config.wall_bandwidth_gbps >= 0.0) ||
        !std::isfinite(config.wall_bandwidth_gbps)) {
        return Status::error(StatusCode::InvalidArgument,
                             "wall_bandwidth_gbps must be finite and >= 0");
    }

    out = ModelBandwidthReport{};
    const int64_t hidden = shape.hidden;
    const int64_t ffn = shape.ffn;
    const int64_t heads = shape.heads;
    const int64_t kv_heads = shape.kv_heads;
    const int64_t head_dim = shape.head_dim;
    const int64_t layers = shape.layers;

    int64_t attn_dim = 0;
    int64_t kv_dim = 0;
    int64_t hidden_attn = 0;
    int64_t hidden_ffn = 0;
    if (!checked_mul_i64(heads, head_dim, attn_dim) ||
        !checked_mul_i64(kv_heads, head_dim, kv_dim) ||
        !checked_mul_i64(hidden, attn_dim, hidden_attn) ||
        !checked_mul_i64(hidden, ffn, hidden_ffn)) {
        return Status::error(StatusCode::Overflow,
                             "model projection dimension overflow");
    }
    int64_t kv_hidden = 0;
    if (!checked_mul_i64(kv_dim, hidden, kv_hidden)) {
        return Status::error(StatusCode::Overflow, "kv projection overflow");
    }

    int64_t attention_params_i = 0;
    {
        int64_t qo = 0;
        int64_t kv_two = 0;
        if (!checked_mul_i64(hidden_attn, 2, qo) ||
            !checked_mul_i64(kv_hidden, 2, kv_two) ||
            !checked_add_i64(qo, kv_two, attention_params_i)) {
            return Status::error(StatusCode::Overflow,
                                 "attention parameter count overflow");
        }
    }
    int64_t mlp_params_i = 0;
    if (!checked_mul_i64(hidden_ffn, 3, mlp_params_i)) {
        return Status::error(StatusCode::Overflow,
                             "mlp parameter count overflow");
    }
    int64_t norm_params_i = 0;
    if (!checked_mul_i64(hidden, 2, norm_params_i)) {
        return Status::error(StatusCode::Overflow,
                             "norm parameter count overflow");
    }
    int64_t layer_params_i = 0;
    if (!checked_add_i64(attention_params_i, mlp_params_i, layer_params_i) ||
        !checked_add_i64(layer_params_i, norm_params_i, layer_params_i)) {
        return Status::error(StatusCode::Overflow,
                             "layer parameter count overflow");
    }

    // Attention projection byte accounting: Q, K, V, O.
    uint64_t attn_bytes = 0;
    uint64_t bytes_tmp = 0;
    s = quantized_bytes(config.weight_spec, attn_dim, hidden,
                        config.weight_layout, bytes_tmp);
    if (!s.ok()) return s;
    s = add_size(attn_bytes, bytes_tmp);
    if (!s.ok()) return s;
    s = quantized_bytes(config.weight_spec, kv_dim, hidden,
                        config.weight_layout, bytes_tmp);
    if (!s.ok()) return s;
    s = add_size(attn_bytes, bytes_tmp);
    if (!s.ok()) return s;
    s = add_size(attn_bytes, bytes_tmp);
    if (!s.ok()) return s;
    s = quantized_bytes(config.weight_spec, hidden, attn_dim,
                        config.weight_layout, bytes_tmp);
    if (!s.ok()) return s;
    s = add_size(attn_bytes, bytes_tmp);
    if (!s.ok()) return s;

    // MLP gate/up [ffn, hidden] and down [hidden, ffn].
    uint64_t mlp_bytes = 0;
    s = quantized_bytes(config.weight_spec, ffn, hidden,
                        config.weight_layout, bytes_tmp);
    if (!s.ok()) return s;
    s = add_size(mlp_bytes, bytes_tmp);
    if (!s.ok()) return s;
    s = add_size(mlp_bytes, bytes_tmp);
    if (!s.ok()) return s;
    s = quantized_bytes(config.weight_spec, hidden, ffn,
                        config.weight_layout, bytes_tmp);
    if (!s.ok()) return s;
    s = add_size(mlp_bytes, bytes_tmp);
    if (!s.ok()) return s;

    const uint64_t norm_bits = config.keep_norms_f32 ? 32u : config.norm_bits;
    uint64_t norm_bytes = 0;
    {
        uint64_t bits_total = 0;
        if (!checked_mul_u64(static_cast<uint64_t>(norm_params_i), norm_bits,
                             bits_total)) {
            return Status::error(StatusCode::Overflow, "norm byte overflow");
        }
        norm_bytes = (bits_total + 7u) / 8u;
    }

    uint64_t layer_bytes = 0;
    if (!checked_add_u64(attn_bytes, mlp_bytes, layer_bytes) ||
        !checked_add_u64(layer_bytes, norm_bytes, layer_bytes)) {
        return Status::error(StatusCode::Overflow, "layer byte total overflow");
    }

    uint64_t all_layer_bytes = 0;
    uint64_t all_layer_params = 0;
    if (!checked_mul_u64(layer_bytes, static_cast<uint64_t>(layers),
                         all_layer_bytes) ||
        !checked_mul_u64(static_cast<uint64_t>(layer_params_i),
                         static_cast<uint64_t>(layers), all_layer_params)) {
        return Status::error(StatusCode::Overflow, "all-layer total overflow");
    }

    uint64_t head_params = 0;
    {
        uint64_t v = static_cast<uint64_t>(shape.vocab);
        uint64_t h = static_cast<uint64_t>(hidden);
        if (!checked_mul_u64(v, h, head_params)) {
            return Status::error(StatusCode::Overflow, "head param overflow");
        }
    }
    uint64_t head_bytes = 0;
    if (config.quantize_lm_head) {
        s = quantized_bytes(config.head_spec, shape.vocab, hidden,
                            config.head_layout, head_bytes);
        if (!s.ok()) return s;
    } else {
        uint64_t bits = 0;
        if (!checked_mul_u64(head_params, config.head_float_bits, bits)) {
            return Status::error(StatusCode::Overflow, "head byte overflow");
        }
        head_bytes = (bits + 7u) / 8u;
    }

    uint64_t weight_bytes_per_token = 0;
    if (!checked_add_u64(all_layer_bytes, head_bytes, weight_bytes_per_token)) {
        return Status::error(StatusCode::Overflow, "weight byte total overflow");
    }

    // KV cache accounting.
    uint64_t kv_bits_per_layer = 0;
    {
        uint64_t dims = 0;
        uint64_t two = 2;
        if (!checked_mul_u64(static_cast<uint64_t>(kv_heads),
                             static_cast<uint64_t>(head_dim), dims) ||
            !checked_mul_u64(dims, two, dims) ||
            !checked_mul_u64(dims, config.kv_bits, kv_bits_per_layer)) {
            return Status::error(StatusCode::Overflow, "kv bit count overflow");
        }
    }
    const uint64_t kv_bytes_per_layer = (kv_bits_per_layer + 7u) / 8u;
    uint64_t kv_bytes_token = 0;
    {
        uint64_t per_ctx = 0;
        if (!checked_mul_u64(kv_bytes_per_layer, static_cast<uint64_t>(layers),
                             per_ctx) ||
            !checked_mul_u64(per_ctx, static_cast<uint64_t>(config.context),
                             kv_bytes_token)) {
            return Status::error(StatusCode::Overflow, "kv byte total overflow");
        }
    }

    uint64_t total_bytes = 0;
    if (!checked_add_u64(weight_bytes_per_token, kv_bytes_token, total_bytes) ||
        !checked_add_u64(total_bytes, config.activation_bytes_per_token,
                         total_bytes) ||
        !checked_add_u64(total_bytes, config.extra_bytes_per_token, total_bytes)) {
        return Status::error(StatusCode::Overflow, "token byte total overflow");
    }

    // f32 / f16 baselines.
    uint64_t total_weight_params = 0;
    if (!checked_add_u64(all_layer_params, head_params, total_weight_params)) {
        return Status::error(StatusCode::Overflow, "weight param overflow");
    }
    uint64_t f32_weights = 0;
    uint64_t f32_kv = 0;
    uint64_t f16_weights = 0;
    uint64_t f16_kv = 0;
    {
        if (!checked_mul_u64(total_weight_params, 4u, f32_weights) ||
            !checked_mul_u64(total_weight_params, 2u, f16_weights)) {
            return Status::error(StatusCode::Overflow, "baseline weight overflow");
        }
        uint64_t kv_layer_bits = 0;
        uint64_t kv_all_bits = 0;
        // f32: 2 * kv_heads * head_dim * 32 bits.
        if (!checked_mul_u64(static_cast<uint64_t>(kv_heads),
                             static_cast<uint64_t>(head_dim), kv_layer_bits) ||
            !checked_mul_u64(kv_layer_bits, 2u, kv_layer_bits) ||
            !checked_mul_u64(kv_layer_bits, 32u, kv_layer_bits) ||
            !checked_mul_u64(kv_layer_bits, static_cast<uint64_t>(layers),
                             kv_all_bits) ||
            !checked_mul_u64(kv_all_bits, static_cast<uint64_t>(config.context),
                             kv_all_bits)) {
            return Status::error(StatusCode::Overflow, "baseline kv overflow");
        }
        f32_kv = (kv_all_bits + 7u) / 8u;
        uint64_t kv_elems = 0;
        uint64_t kv16_bits = 0;
        if (!checked_mul_u64(static_cast<uint64_t>(kv_heads),
                             static_cast<uint64_t>(head_dim), kv_elems) ||
            !checked_mul_u64(kv_elems, 2u, kv_elems) ||
            !checked_mul_u64(kv_elems, static_cast<uint64_t>(layers),
                             kv_elems) ||
            !checked_mul_u64(kv_elems, static_cast<uint64_t>(config.context),
                             kv_elems) ||
            !checked_mul_u64(kv_elems, 16u, kv16_bits)) {
            return Status::error(StatusCode::Overflow, "baseline kv overflow");
        }
        f16_kv = (kv16_bits + 7u) / 8u;
    }
    uint64_t f32_total = 0;
    uint64_t f16_total = 0;
    if (!checked_add_u64(f32_weights, f32_kv, f32_total) ||
        !checked_add_u64(f32_total, config.activation_bytes_per_token, f32_total) ||
        !checked_add_u64(f32_total, config.extra_bytes_per_token, f32_total) ||
        !checked_add_u64(f16_weights, f16_kv, f16_total) ||
        !checked_add_u64(f16_total, config.activation_bytes_per_token, f16_total) ||
        !checked_add_u64(f16_total, config.extra_bytes_per_token, f16_total)) {
        return Status::error(StatusCode::Overflow, "baseline total overflow");
    }

    out.attention_params_per_layer =
        static_cast<uint64_t>(attention_params_i);
    out.mlp_params_per_layer = static_cast<uint64_t>(mlp_params_i);
    out.norm_params_per_layer = static_cast<uint64_t>(norm_params_i);
    out.params_per_layer = static_cast<uint64_t>(layer_params_i);
    out.attention_bytes_per_layer = attn_bytes;
    out.mlp_bytes_per_layer = mlp_bytes;
    out.norm_bytes_per_layer = norm_bytes;
    out.weight_bytes_per_layer = layer_bytes;
    out.all_layer_params = all_layer_params;
    out.all_layer_bytes = all_layer_bytes;
    out.head_params = head_params;
    out.head_bytes = head_bytes;
    out.weight_bytes_per_token = weight_bytes_per_token;
    out.kv_bytes_per_token_per_layer = kv_bytes_per_layer;
    out.kv_bytes_per_token = kv_bytes_token;
    out.activation_bytes_per_token = config.activation_bytes_per_token;
    out.extra_bytes_per_token = config.extra_bytes_per_token;
    out.total_bytes_per_token = total_bytes;
    out.f32_baseline_weight_bytes_per_token = f32_weights;
    out.f32_baseline_kv_bytes_per_token = f32_kv;
    out.f32_baseline_total_bytes_per_token = f32_total;
    out.f16_baseline_total_bytes_per_token = f16_total;
    out.bytes_saved_per_token_vs_f32 =
        f32_total > total_bytes ? (f32_total - total_bytes) : 0;
    if (f32_weights > 0) {
        out.saved_percent_weights_vs_f32 =
            (1.0 - static_cast<double>(weight_bytes_per_token) /
                       static_cast<double>(f32_weights)) *
            100.0;
    }
    if (f32_total > 0) {
        out.saved_percent_total_vs_f32 =
            (1.0 - static_cast<double>(total_bytes) /
                       static_cast<double>(f32_total)) *
            100.0;
    }
    if (f16_total > 0) {
        out.saved_percent_total_vs_f16 =
            (1.0 - static_cast<double>(total_bytes) /
                       static_cast<double>(f16_total)) *
            100.0;
    }
    if (total_weight_params > 0) {
        out.average_weight_bits_per_param =
            static_cast<double>(weight_bytes_per_token) * 8.0 /
            static_cast<double>(total_weight_params);
    }
    out.ideal_tok_s_at_wall = ideal_token_rate(total_bytes,
                                               config.wall_bandwidth_gbps);
    out.ideal_tok_s_at_30_gbps = ideal_token_rate(total_bytes, 30.0);
    out.ideal_tok_s_at_20_gbps = ideal_token_rate(total_bytes, 20.0);
    return Status::success();
}

}  // namespace quant
}  // namespace qwan
