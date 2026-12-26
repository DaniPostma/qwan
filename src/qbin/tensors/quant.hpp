#pragma once

// Quantization for per-tensor / per-channel symmetric and asymmetric int8 and
// packed int4 tensors. All symbols live in namespace qbin::tensors.
//
// Integer storage:
//   * int8: signed two's complement, full range [-128, 127].
//   * int4: signed two's complement nibble, full range [-8, 7].
// Symmetric schemes use the symmetric sub-range [-127, 127] / [-7, 7] with a
// zero point of 0, so positive and negative full scale are symmetric.
// Asymmetric schemes use the full range and store an int8 zero point.
//
// Quantization formula:
//   int8/int4 asymmetric: q = clamp(round_even(x / scale) + zp, qmin, qmax)
//   int8/int4 symmetric:  q = clamp(round_even(x / scale), -qmax, qmax)
//   dequantize:           x = (q - zp) * scale
// Asymmetric ranges include 0 in [min, max] so exact zero is representable.
// Non-finite input values are treated as 0 during range scans and encoding.
//
// Packed int4 layout:
//   * two elements per byte: low nibble = even logical index, high nibble =
//     odd logical index; each nibble is signed two's complement.
//   * logical rows are slices of the innermost dimension. Each packed row
//     starts at a 4-byte aligned stride; padding bytes are zero.
//   * per-channel quantization may use any valid axis; elements are addressed
//     in row-major logical order and grouped by channel index.

#include <cstddef>
#include <cstdint>
#include <optional>
#include <string_view>
#include <vector>

#include "dtype.hpp"

namespace qbin::tensors {

enum class QuantScheme : uint8_t {
    NONE = 0,
    INT8_PER_TENSOR_SYM = 1,
    INT8_PER_TENSOR_ASYM = 2,
    INT8_PER_CHANNEL_SYM = 3,
    INT8_PER_CHANNEL_ASYM = 4,
    INT4_PER_TENSOR_SYM = 5,
    INT4_PER_TENSOR_ASYM = 6,
    INT4_PER_CHANNEL_SYM = 7,
    INT4_PER_CHANNEL_ASYM = 8,
};

inline const char* quant_scheme_name(QuantScheme scheme) noexcept {
    switch (scheme) {
        case QuantScheme::NONE: return "none";
        case QuantScheme::INT8_PER_TENSOR_SYM: return "int8_per_tensor_sym";
        case QuantScheme::INT8_PER_TENSOR_ASYM: return "int8_per_tensor_asym";
        case QuantScheme::INT8_PER_CHANNEL_SYM: return "int8_per_channel_sym";
        case QuantScheme::INT8_PER_CHANNEL_ASYM: return "int8_per_channel_asym";
        case QuantScheme::INT4_PER_TENSOR_SYM: return "int4_per_tensor_sym";
        case QuantScheme::INT4_PER_TENSOR_ASYM: return "int4_per_tensor_asym";
        case QuantScheme::INT4_PER_CHANNEL_SYM: return "int4_per_channel_sym";
        case QuantScheme::INT4_PER_CHANNEL_ASYM: return "int4_per_channel_asym";
    }
    return "unknown";
}

inline std::optional<QuantScheme> parse_quant_scheme(std::string_view text) noexcept {
    if (text == "none" || text == "NONE") return QuantScheme::NONE;
    if (text == "int8_per_tensor_sym") return QuantScheme::INT8_PER_TENSOR_SYM;
    if (text == "int8_per_tensor_asym") return QuantScheme::INT8_PER_TENSOR_ASYM;
    if (text == "int8_per_channel_sym") return QuantScheme::INT8_PER_CHANNEL_SYM;
    if (text == "int8_per_channel_asym") return QuantScheme::INT8_PER_CHANNEL_ASYM;
    if (text == "int4_per_tensor_sym") return QuantScheme::INT4_PER_TENSOR_SYM;
    if (text == "int4_per_tensor_asym") return QuantScheme::INT4_PER_TENSOR_ASYM;
    if (text == "int4_per_channel_sym") return QuantScheme::INT4_PER_CHANNEL_SYM;
    if (text == "int4_per_channel_asym") return QuantScheme::INT4_PER_CHANNEL_ASYM;
    return std::nullopt;
}

inline bool scheme_is_quantized(QuantScheme scheme) noexcept {
    return scheme != QuantScheme::NONE;
}

inline bool scheme_is_asymmetric(QuantScheme scheme) noexcept {
    switch (scheme) {
        case QuantScheme::INT8_PER_TENSOR_ASYM:
        case QuantScheme::INT8_PER_CHANNEL_ASYM:
        case QuantScheme::INT4_PER_TENSOR_ASYM:
        case QuantScheme::INT4_PER_CHANNEL_ASYM:
            return true;
        default:
            return false;
    }
}

inline bool scheme_is_per_channel(QuantScheme scheme) noexcept {
    switch (scheme) {
        case QuantScheme::INT8_PER_CHANNEL_SYM:
        case QuantScheme::INT8_PER_CHANNEL_ASYM:
        case QuantScheme::INT4_PER_CHANNEL_SYM:
        case QuantScheme::INT4_PER_CHANNEL_ASYM:
            return true;
        default:
            return false;
    }
}

inline bool scheme_is_int4(QuantScheme scheme) noexcept {
    switch (scheme) {
        case QuantScheme::INT4_PER_TENSOR_SYM:
        case QuantScheme::INT4_PER_TENSOR_ASYM:
        case QuantScheme::INT4_PER_CHANNEL_SYM:
        case QuantScheme::INT4_PER_CHANNEL_ASYM:
            return true;
        default:
            return false;
    }
}

inline DType scheme_storage_dtype(QuantScheme scheme) noexcept {
    if (!scheme_is_quantized(scheme)) return DType::F32;
    return scheme_is_int4(scheme) ? DType::I4 : DType::I8;
}

inline int32_t scheme_qmin(QuantScheme scheme) noexcept {
    if (scheme_is_int4(scheme)) return scheme_is_asymmetric(scheme) ? -8 : -7;
    return scheme_is_asymmetric(scheme) ? -128 : -127;
}

inline int32_t scheme_qmax(QuantScheme scheme) noexcept {
    if (scheme_is_int4(scheme)) return 7;
    return 127;
}

struct QuantParams {
    QuantScheme scheme = QuantScheme::NONE;
    uint32_t axis = 0;              // used when scheme is per-channel
    std::vector<float> scales;      // one per tensor or per channel
    std::vector<int8_t> zero_points; // empty (symmetric) or one per scale
};

struct QuantizeResult {
    QuantParams params;
    std::vector<uint8_t> data;      // packed quantized payload
};

// Number of scale / zero-point entries for a scheme on a shape.
uint64_t quant_param_count(QuantScheme scheme, const Shape& shape, uint32_t axis = 0);

// Validate params against a shape (scale count, zero-point values, axis).
void validate_quant_params(const QuantParams& params, const Shape& shape);

// Compute scales/zero points from source values along `axis`.
QuantParams compute_quant_params(const float* src, const Shape& shape,
                                 QuantScheme scheme, uint32_t axis = 0);

// Quantize an entire row-major tensor. `src` must hold shape.numel() floats.
QuantizeResult quantize_tensor(const float* src, const Shape& shape,
                               QuantScheme scheme, uint32_t axis = 0);

// Dequantize a packed quantized tensor back to row-major f32.
std::vector<float> dequantize_tensor(const uint8_t* data, size_t data_size,
                                     const Shape& shape, const QuantParams& params);

// Single-row helpers for kernels / kernels' fallbacks. `symmetric` selects
// the [-127,127]/[-7,7] range instead of the full asymmetric range.
void quantize_row_int8(const float* src, size_t count, int8_t* dst, float scale,
                       int8_t zero_point, bool symmetric = true);
void dequantize_row_int8(const int8_t* src, size_t count, float* dst, float scale,
                         int8_t zero_point);

void quantize_row_int4(const float* src, size_t count, uint8_t* dst,
                       size_t dst_stride, float scale, int8_t zero_point,
                       bool symmetric = true);
void dequantize_row_int4(const uint8_t* src, size_t src_stride, size_t count,
                         float* dst, float scale, int8_t zero_point);

// Nibble helpers (signed two's complement).
inline int8_t sign_extend_int4(uint8_t nibble) noexcept {
    const uint8_t n = static_cast<uint8_t>(nibble & 0x0Fu);
    return static_cast<int8_t>(static_cast<int>(n) - ((n & 0x08u) ? 16 : 0));
}

inline uint8_t int4_to_nibble(int8_t value) noexcept {
    return static_cast<uint8_t>(static_cast<int>(value) & 0x0F);
}

// Scale-array encoding helpers (little-endian, fp32 or IEEE binary16).
std::vector<uint8_t> encode_scales_f32(const std::vector<float>& scales);
std::vector<uint8_t> encode_scales_f16(const std::vector<float>& scales);
std::vector<float> decode_scales_f32(const uint8_t* data, size_t count);
std::vector<float> decode_scales_f16(const uint8_t* data, size_t count);

}  // namespace qbin::tensors
