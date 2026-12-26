// Fused linear kernels: matmul + bias + residual + norm + activation, plus
// quantized-weight fusion hooks.
//
// Layouts:
//   A        [M, K] row-major (a_ld >= K)
//   W        [N, K] row-major output-major weights (w_ld >= K), C = A * W^T
//   bias     [N] optional
//   gamma/beta [N] optional norm parameters
//   residual [M, N] optional (residual_ld >= N)
//   out      [M, N] row-major (out_ld >= N)
//
// Fused epilogue order for each output row:
//   sum = A @ W^T + bias
//   if add_residual: sum += residual_scale * residual
//   if norm == BeforeActivation: norm(sum); activation(sum)
//   else:                        activation(sum); norm(sum)
//
// The kernel writes only the final output matrix: bias/norm/activation do not
// round-trip through DRAM. Weights are passed once per row block (row_block
// rows share each weight row read).
#pragma once

#include <cstddef>
#include <cstdint>

#include "common.hpp"
#include "layout.hpp"

namespace qwan {
namespace kernels {

enum class NormKind : uint8_t {
    None = 0,
    LayerNorm = 1,
    RmsNorm = 2,
};

enum class NormPlacement : uint8_t {
    BeforeActivation = 0,
    AfterActivation = 1,
};

struct FusedLinearConfig {
    ActivationKind activation = ActivationKind::None;
    NormKind norm = NormKind::None;
    NormPlacement norm_placement = NormPlacement::AfterActivation;
    float norm_eps = 1e-5f;
    bool add_residual = false;
    float residual_scale = 1.0f;
    // Rows processed together so each weight row is consumed once per block.
    int64_t row_block = 4;
    size_t cache_line_bytes = kDefaultCacheLineBytes;
};

struct FusedLinearParams {
    const float* a = nullptr;
    int64_t a_ld = 0;
    const float* w = nullptr;
    int64_t w_ld = 0;
    const float* bias = nullptr;
    const float* gamma = nullptr;
    const float* beta = nullptr;
    const float* residual = nullptr;
    int64_t residual_ld = 0;
    float* out = nullptr;
    int64_t out_ld = 0;
    int64_t m = 0;
    int64_t k = 0;
    int64_t n = 0;
};

Status validate_fused_linear(const FusedLinearParams& p,
                             const FusedLinearConfig& cfg,
                             std::string* error = nullptr);

// Dense f32 fused linear forward.
Status fused_linear_forward(const FusedLinearParams& p,
                            const FusedLinearConfig& cfg);

// Same fused linear forward using weights pre-packed in K-panel layout
// (see layout.hpp). `panel_layout` must describe W[N, K] as packed by
// pack_kpanels_f32. p.w / p.w_ld are ignored.
Status fused_linear_forward_paneled(const FusedLinearParams& p,
                                    const FusedLinearConfig& cfg,
                                    const float* w_panels,
                                    const KPanelLayout& panel_layout);

// Standalone fused row epilogue over `rows` rows of width `cols`. Reads from
// `in` (stride in_ld) and writes `out` (stride out_ld); in-place (in == out,
// in_ld == out_ld) is supported. Applies norm/activation with the same
// placement semantics as fused_linear_forward (no matmul/bias/residual).
Status fused_norm_activation_rows(const float* in, int64_t in_ld, float* out,
                                  int64_t out_ld, int64_t rows, int64_t cols,
                                  NormKind norm, ActivationKind activation,
                                  NormPlacement placement, const float* gamma,
                                  const float* beta, float eps);

// ---------------------------------------------------------------------------
// Quantized weight fusion hooks
// ---------------------------------------------------------------------------

enum class QuantFormat : uint8_t {
    Int8 = 0,        // signed int8, one byte per element
    Int4 = 1,        // signed int4 two's complement, packed low nibble first
    Int4Group = 2,   // signed int4 packed with group scales/zero points
};

struct QuantWeightDesc {
    const void* data = nullptr;
    QuantFormat format = QuantFormat::Int4Group;
    int64_t rows = 0;  // N (output features)
    int64_t cols = 0;  // K (input features)
    // Bytes per packed row; 0 selects ceil(cols/2) for int4, cols for int8.
    int64_t row_stride_bytes = 0;
    // Quantization group size along K; 0 means one group per row (cols).
    int64_t group_size = 0;
    // scales/zero_points have rows * groups_per_row entries. zero_points may
    // be null (all zero). Value = (q - zero_point) * scale.
    const float* scales = nullptr;
    const float* zero_points = nullptr;
};

int64_t quant_groups_per_row(const QuantWeightDesc& w);
size_t quant_scale_count(const QuantWeightDesc& w);
size_t quant_packed_row_bytes(const QuantWeightDesc& w);
uint64_t quant_weight_payload_bytes(const QuantWeightDesc& w);
uint64_t quant_weight_metadata_bytes(const QuantWeightDesc& w);

Status validate_quant_weight(const QuantWeightDesc& w, std::string* error = nullptr);

// Built-in row dequantizer used when no custom hook is supplied. Dequantizes
// columns [k_begin, k_begin + k_count) of weight row `row` into dst[0..k_count).
// Deterministic scalar arithmetic (bitwise stable across SIMD levels).
Status quant_dequantize_row(const QuantWeightDesc& w, int64_t row,
                            int64_t k_begin, int64_t k_count, float* dst);

struct QuantFusionHooks {
    // Optional custom dequantizer (e.g. AVX2/NEON int4 unpack or f16/bf16
    // weights). When null, quant_dequantize_row is used.
    Status (*dequantize_row)(const QuantWeightDesc& w, int64_t row,
                             int64_t k_begin, int64_t k_count, float* dst,
                             void* user) = nullptr;
    // Optional epilogue transform applied after the standard fused epilogue
    // (e.g. activation quantization to int8 for the next fused layer).
    Status (*epilogue_row)(float* row, int64_t n,
                           const FusedLinearConfig& cfg, void* user) = nullptr;
    void* user = nullptr;
};

struct QuantFusedMatMulParams {
    const float* a = nullptr;
    int64_t a_ld = 0;
    const float* bias = nullptr;
    const float* gamma = nullptr;
    const float* beta = nullptr;
    const float* residual = nullptr;
    int64_t residual_ld = 0;
    float* out = nullptr;
    int64_t out_ld = 0;
    int64_t m = 0;
};

// Quantized-weight fused matmul: dequantizes weight rows on the fly in K
// chunks, accumulates in f32, applies bias/residual/norm/activation in one
// pass, and never materializes a full f32 weight matrix. Each packed weight
// row is read once per row_block of rows.
Status quant_fused_matmul(const QuantFusedMatMulParams& p,
                          const QuantWeightDesc& w,
                          const FusedLinearConfig& cfg,
                          const QuantFusionHooks* hooks = nullptr);

// Bandwidth estimate for a quantized vs f32 linear (bytes moved from DRAM for
// the dominant weight stream plus activation traffic). Used by the planner and
// report accounting.
struct LinearTrafficEstimate {
    uint64_t weight_bytes = 0;
    uint64_t activation_read_bytes = 0;
    uint64_t activation_write_bytes = 0;
    uint64_t intermediate_bytes_avoided = 0;
    uint64_t total_bytes = 0;
};

LinearTrafficEstimate estimate_linear_traffic(int64_t m, int64_t n, int64_t k,
                                              ElementType weight_type,
                                              uint32_t weight_bits,
                                              bool fused_epilogue);

}  // namespace kernels
}  // namespace qwan
