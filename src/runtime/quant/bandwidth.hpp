// QWAN runtime quantization: codec and model bandwidth accounting.
//
// All values are deterministic byte arithmetic from the codec layouts. The
// model worksheet follows docs/spec/perf-budget.md section 3 (SwiGLU dense
// transformer layer + LM head + KV cache). Ideal token rates are analytical
// ceilings at a stated wall bandwidth with eta = 1; they are never measured
// claims and must not be reported as achieved throughput.
#pragma once

#include "codec.hpp"

#include <cstdint>
#include <string>

namespace qwan {
namespace quant {

struct CodecBandwidth {
    CodecSpec spec;
    int64_t rows = 0;
    int64_t cols = 0;
    WeightLayout layout = WeightLayout::Sequential;
    uint64_t elements = 0;
    uint64_t payload_bytes = 0;
    uint64_t scales_bytes = 0;
    uint64_t zero_points_bytes = 0;
    uint64_t total_bytes = 0;
    uint64_t padding_slots = 0;
    double raw_bits_per_param = 0.0;
    double metadata_bits_per_param = 0.0;
    double effective_bits_per_param = 0.0;
    double compression_ratio_vs_f32 = 0.0;
    double saved_percent_vs_f32 = 0.0;
    double saved_percent_vs_f16 = 0.0;
};

// Exact byte accounting for a quantized tensor in the given layout.
Status account_codec(const CodecSpec& spec, int64_t rows, int64_t cols,
                     WeightLayout layout, CodecBandwidth& out);

// Convenience wrapper for canonical sequential layout.
Status account_codec(const CodecSpec& spec, int64_t rows, int64_t cols,
                     CodecBandwidth& out);

struct ModelShape {
    std::string name;
    int64_t layers = 8;
    int64_t hidden = 512;
    int64_t ffn = 1536;
    int64_t heads = 8;
    int64_t kv_heads = 2;
    int64_t head_dim = 64;
    int64_t vocab = 8192;
};

struct ModelBandwidthConfig {
    CodecSpec weight_spec = int4_per_group_sym(64);
    WeightLayout weight_layout = WeightLayout::Sequential;
    bool quantize_lm_head = true;
    CodecSpec head_spec = int4_per_group_sym(64);
    WeightLayout head_layout = WeightLayout::Sequential;
    uint8_t head_float_bits = 16;  // 16 or 32 when quantize_lm_head is false
    bool keep_norms_f32 = true;
    uint8_t norm_bits = 32;  // used when keep_norms_f32 is false (16 or 32)
    uint8_t kv_bits = 16;    // 4, 8, 16 or 32
    int64_t context = 0;     // cached context tokens read per decode step
    uint64_t activation_bytes_per_token = 0;  // caller budget (residual/workspace)
    uint64_t extra_bytes_per_token = 0;       // other per-token traffic
    double wall_bandwidth_gbps = 40.0;  // analytical ceiling input
};

struct ModelBandwidthReport {
    uint64_t attention_params_per_layer = 0;
    uint64_t mlp_params_per_layer = 0;
    uint64_t norm_params_per_layer = 0;
    uint64_t params_per_layer = 0;
    uint64_t attention_bytes_per_layer = 0;
    uint64_t mlp_bytes_per_layer = 0;
    uint64_t norm_bytes_per_layer = 0;
    uint64_t weight_bytes_per_layer = 0;
    uint64_t all_layer_params = 0;
    uint64_t all_layer_bytes = 0;
    uint64_t head_params = 0;
    uint64_t head_bytes = 0;
    uint64_t weight_bytes_per_token = 0;
    uint64_t kv_bytes_per_token_per_layer = 0;
    uint64_t kv_bytes_per_token = 0;
    uint64_t activation_bytes_per_token = 0;
    uint64_t extra_bytes_per_token = 0;
    uint64_t total_bytes_per_token = 0;
    uint64_t f32_baseline_weight_bytes_per_token = 0;
    uint64_t f32_baseline_kv_bytes_per_token = 0;
    uint64_t f32_baseline_total_bytes_per_token = 0;
    uint64_t f16_baseline_total_bytes_per_token = 0;
    uint64_t bytes_saved_per_token_vs_f32 = 0;
    double saved_percent_weights_vs_f32 = 0.0;
    double saved_percent_total_vs_f32 = 0.0;
    double saved_percent_total_vs_f16 = 0.0;
    double average_weight_bits_per_param = 0.0;
    double ideal_tok_s_at_wall = 0.0;
    double ideal_tok_s_at_30_gbps = 0.0;
    double ideal_tok_s_at_20_gbps = 0.0;
};

// Fills a model-level bandwidth worksheet. Validates shapes/config; rejects
// unsupported kv_bits, zero/negative dimensions and arithmetic overflow.
Status model_bandwidth_report(const ModelShape& shape,
                              const ModelBandwidthConfig& config,
                              ModelBandwidthReport& out);

// Analytical token-rate ceiling: bandwidth_gbps * 1e9 / bytes_per_token.
// Returns 0 when bytes_per_token == 0 or bandwidth <= 0.
double ideal_token_rate(uint64_t bytes_per_token, double bandwidth_gbps);

}  // namespace quant
}  // namespace qwan
