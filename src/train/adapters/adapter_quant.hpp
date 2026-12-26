// QWAN training adapters (A11): quant-aware merge/unmerge into base weights.
// Uses the runtime dense quantized matrix descriptor (int8/int4, symmetric).
#pragma once

#include "adapter.hpp"

#include "../../runtime/dense/quant_dense.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qwan {
namespace train {
namespace adapters {

// Owning storage matching qwan::dense::QuantMatrix. Row-major [rows, cols].
struct OwnedQuantMatrix {
    dense::QuantFormat format = dense::QuantFormat::Int8;
    dense::QuantGranularity granularity = dense::QuantGranularity::PerRow;
    uint64_t rows = 0;
    uint64_t cols = 0;
    std::vector<uint8_t> data;
    std::vector<float> scales;
    std::vector<float> zero_points;

    void clear();
    dense::QuantMatrix view() const;
};

float quant_dequant_at(const dense::QuantMatrix& m, uint64_t r, uint64_t c);
bool validate_quant_matrix(const dense::QuantMatrix& m, std::string* error = nullptr);

bool dequantize_matrix_to_f32(const dense::QuantMatrix& m,
                              std::vector<float>& out,
                              std::string* error = nullptr);
bool quantize_f32_to_matrix(const float* src, uint64_t rows, uint64_t cols,
                            dense::QuantFormat format,
                            dense::QuantGranularity granularity,
                            OwnedQuantMatrix& out,
                            std::string* error = nullptr);

// Add (merge) or subtract (unmerge) the weighted adapter stack delta to a
// dense row-major f32 weight [out_features, in_features].
// Sequential composition applies the residual chain in entry order.
bool merge_stack_into_f32(const AdapterStack& stack, const std::string& module,
                          const float* base_weight, uint64_t in_features,
                          uint64_t out_features, float stack_scale,
                          std::vector<float>& out_weight,
                          std::string* error = nullptr);
bool unmerge_stack_from_f32(const AdapterStack& stack, const std::string& module,
                            const float* merged_weight, uint64_t in_features,
                            uint64_t out_features, float stack_scale,
                            std::vector<float>& out_weight,
                            std::string* error = nullptr);

// Quant-aware merge: dequantize base, apply adapter delta, requantize with the
// requested format/granularity (symmetric zero point 0). Unmerge dequantizes
// the merged matrix, subtracts the delta, and requantizes. Requantization is
// lossy for quantized bases; use f32 helpers when exact round-trips matter.
bool merge_stack_into_quantized(const AdapterStack& stack,
                                const std::string& module,
                                const dense::QuantMatrix& base,
                                dense::QuantFormat format,
                                dense::QuantGranularity granularity,
                                float stack_scale, OwnedQuantMatrix& out,
                                std::string* error = nullptr);
bool unmerge_stack_from_quantized(const AdapterStack& stack,
                                  const std::string& module,
                                  const dense::QuantMatrix& merged,
                                  dense::QuantFormat format,
                                  dense::QuantGranularity granularity,
                                  float stack_scale, OwnedQuantMatrix& out,
                                  std::string* error = nullptr);

}  // namespace adapters
}  // namespace train
}  // namespace qwan
