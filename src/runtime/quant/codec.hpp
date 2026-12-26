// QWAN runtime quantization codecs: int2/int3/int4/int8 and block-fp with
// per-tensor / per-channel / per-group scales and zero points.
//
// Values are encoded as signed low-bit codes:
//   q = clamp(round_half_even(x / scale) + zp, qmin, qmax)
//   x = (q - zp) * scale
// Symmetric schemes use zp = 0, no zero-point array, and q in [-qmax, qmax];
// asymmetric schemes use the full signed low-bit range and store integer zp.
// BlockFp uses shared block scales with zp = 0 (symmetric sign/exponent form).
//
// Canonical tensor payload: logical rows each start at a 4-byte aligned byte
// stride; bit packing is little-endian (bit 0 is the least-significant bit of
// the first payload byte). Packed kernel layouts are handled by packing.hpp.
#pragma once

#include "quant_types.hpp"

#include <cstddef>
#include <cstdint>
#include <vector>

namespace qwan {
namespace quant {

// ---------------------------------------------------------------------------
// Traits / layout
// ---------------------------------------------------------------------------

// Validates codec spec; returns InvalidCodec with a diagnostic on failure.
Status validate_codec_spec(const CodecSpec& spec);

// Rounds a positive finite scale to the spec's stored scale format and returns
// the decoded value. Fails if the scale overflows the representation.
Status round_scale_for_storage(const CodecSpec& spec, float scale, float& out);

// Returns traits for a valid spec (or zeroed/unknown traits for an invalid
// spec; callers should validate first).
CodecTraits codec_traits(const CodecSpec& spec);

struct TensorLayout {
    int64_t rows = 0;
    int64_t cols = 0;
    int64_t groups_per_row = 0;
    int64_t group_count = 0;
    int64_t row_payload_stride = 0;  // bytes, multiple of 4
    int64_t payload_bytes = 0;
    int64_t scale_count = 0;
    int64_t zero_point_count = 0;
    int64_t scale_bytes = 0;
    int64_t zero_point_bytes = 0;
    int64_t total_bytes = 0;
};

// Computes byte counts and group counts for a canonical tensor. Validates the
// spec and rejects negative dimensions / arithmetic overflow.
Status compute_tensor_layout(const CodecSpec& spec, int64_t rows, int64_t cols,
                             TensorLayout& out);

// Total payload bytes for a packed kernel layout (Interleaved/Tiled pad the
// code bitstream to block edges; scales and zero points are unchanged).
Status layout_payload_bytes(const CodecSpec& spec, int64_t rows, int64_t cols,
                            WeightLayout layout, int64_t& out_bytes);

struct GroupRange {
    int64_t row = 0;        // valid for PerChannel / PerGroup; -1 for PerTensor
    int64_t col_begin = 0;
    int64_t col_end = 0;
};

// Maps a linear group index to its tensor region. PerTensor addresses the
// whole tensor (row = -1).
Status group_range(const CodecSpec& spec, int64_t rows, int64_t cols,
                   int64_t group_index, GroupRange& out);

// Returns the linear group index owning element (row, col).
Status group_index_for(const CodecSpec& spec, int64_t rows, int64_t cols,
                       int64_t row, int64_t col, int64_t& out);

// ---------------------------------------------------------------------------
// Scale / zero-point array codecs
// ---------------------------------------------------------------------------

Status encode_scales(const CodecSpec& spec, const std::vector<float>& scales,
                     std::vector<uint8_t>& out);
Status decode_scales(const CodecSpec& spec, const uint8_t* data, size_t size,
                     int64_t count, std::vector<float>& out);

Status encode_zero_points(const CodecSpec& spec,
                          const std::vector<int32_t>& zero_points,
                          std::vector<uint8_t>& out);
Status decode_zero_points(const CodecSpec& spec, const uint8_t* data,
                          size_t size, int64_t count,
                          std::vector<int32_t>& out);

// Validates decoded params against a codec spec and group count. Symmetric
// specs require empty zero_points; asymmetric specs require matching counts.
Status validate_quant_params(const CodecSpec& spec, int64_t group_count,
                             const QuantizationParams& params);

// ---------------------------------------------------------------------------
// Parameter estimation (min-max) and quantize / dequantize
// ---------------------------------------------------------------------------

// Computes scale and zero point per group with min-max range estimation.
// Non-finite inputs are treated as 0 during range scans and encoding. Empty or
// all-zero groups receive scale = 1 and zp = 0.
Status compute_quant_params(const CodecSpec& spec, int64_t rows, int64_t cols,
                            const float* src, QuantizationParams& out);

// Quantizes a row-major f32 tensor [rows, cols] into a canonical payload with
// min-max derived params. `nonfinite_as_zero` follows the qbin convention.
Status quantize_tensor(const float* src, int64_t rows, int64_t cols,
                       const CodecSpec& spec, QuantizedTensor& out);

// Quantizes with caller-supplied params (e.g. from calibration). Values are
// clamped to the codec range.
Status quantize_tensor_with_params(const float* src, int64_t rows, int64_t cols,
                                   const CodecSpec& spec,
                                   const QuantizationParams& params,
                                   QuantizedTensor& out,
                                   float* max_abs_error = nullptr);

// Dequantizes a canonical tensor into a contiguous row-major f32 buffer of
// rows * cols elements.
Status dequantize_tensor(const QuantizedTensor& src, float* out);

// ---------------------------------------------------------------------------
// Logical matrix references (canonical or packed layout)
// ---------------------------------------------------------------------------

// Non-owning view over either a canonical QuantizedTensor or a PackedWeight.
// `layout` determines how codes are addressed in `payload`.
struct QuantizedMatrixRef {
    CodecSpec spec;
    int64_t rows = 0;
    int64_t cols = 0;
    WeightLayout layout = WeightLayout::Sequential;
    const uint8_t* payload = nullptr;
    size_t payload_size = 0;
    const uint8_t* scales = nullptr;
    size_t scales_size = 0;
    const uint8_t* zero_points = nullptr;
    size_t zero_points_size = 0;
};

QuantizedMatrixRef make_ref(const QuantizedTensor& t);
Status validate_ref(const QuantizedMatrixRef& ref);

// Reads the raw signed code at a logical (row, col) index, handling all
// layouts. Useful for scalar/fallback paths and packing conversions.
Status code_at(const QuantizedMatrixRef& ref, int64_t row, int64_t col,
               int32_t& out_code);

// Dequantizes any QuantizedMatrixRef into a contiguous row-major f32 buffer.
Status dequantize_ref(const QuantizedMatrixRef& ref, float* out);

// Reads a decoded scale / zero point for a linear group index.
Status read_group_params(const QuantizedMatrixRef& ref, int64_t group_index,
                         float& scale, int32_t& zero_point);

// ---------------------------------------------------------------------------
// Activation quantization (symmetric per-row int8)
// ---------------------------------------------------------------------------

// Quantizes row-major f32 [rows, cols] to symmetric per-row int8 with
// scale = maxabs(row) / 127 (scale = 1 for all-zero rows).
Status quantize_activation_int8(const float* src, int64_t rows, int64_t cols,
                                QuantizedActivation& out);

// Dequantizes a QuantizedActivation to contiguous f32 [rows, cols].
Status dequantize_activation_int8(const QuantizedActivation& src, float* out);

// ---------------------------------------------------------------------------
// Codec registry summary (used by plans, bandwidth accounting and reports)
// ---------------------------------------------------------------------------

struct CodecDescriptor {
    CodecId id = CodecId::Int8;
    const char* name = "int8";
    uint8_t storage_bits = 8;
    uint8_t code_bits = 8;
    int32_t qmin = -127;
    int32_t qmax = 127;
    bool supports_asymmetric = true;
    bool supports_granularity[3] = {true, true, true};
};

CodecDescriptor describe_codec(const CodecSpec& spec);

}  // namespace quant
}  // namespace qwan
