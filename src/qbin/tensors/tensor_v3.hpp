#pragma once

// QWAN qbin v3 tensor descriptors, layout formulas, packed integer codecs,
// per-group scales / zero points and builder helpers.
//
// Normative layout: docs/spec/qbin-v3.md section 11 for sections 32/33.
// All records are little-endian with no implicit padding.

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "qbin_v3.hpp"

namespace qbin {
namespace tensors {
namespace v3 {

constexpr uint16_t kTensorDirHeaderSizeV3 = 48;
constexpr uint16_t kTensorDescSizeV3 = 256;
constexpr uint16_t kTensorDirHeaderSizeV2 = 32;
constexpr uint16_t kTensorDescSizeV2 = 128;
constexpr uint8_t kTensorVersionV3 = 2;
constexpr uint8_t kTensorDirFlagLe = 1u;
constexpr uint32_t kTensorDefaultMinChunk = 65536;
constexpr uint32_t kTensorDefaultMaxChunk = 4194304;

namespace storage_flag {
constexpr uint8_t kConstant = 1u << 0;
constexpr uint8_t kTrainable = 1u << 1;
constexpr uint8_t kHasZeroPoints = 1u << 2;
constexpr uint8_t kTied = 1u << 3;
constexpr uint8_t kSparseView = 1u << 4;
constexpr uint8_t kMoeWeight = 1u << 5;
constexpr uint8_t kFastWeight = 1u << 6;
constexpr uint8_t kAdapterWeight = 1u << 7;
constexpr uint8_t kKnownMask = 0xFFu;
}  // namespace storage_flag

namespace codec_flag {
constexpr uint16_t kSymmetric = 1u << 0;
constexpr uint16_t kBlockFp = 1u << 1;
constexpr uint16_t kPerExpert = 1u << 2;
constexpr uint16_t kRowStridePadded = 1u << 3;
constexpr uint16_t kRawInteger = 1u << 4;
constexpr uint16_t kKnownMask = 0x001Fu;
}  // namespace codec_flag

namespace quant_scheme {
constexpr uint8_t kNone = 0;
constexpr uint8_t kPerTensorAffine = 1;
constexpr uint8_t kPerChannelAffine = 2;
constexpr uint8_t kPerGroupAffine = 3;
constexpr uint8_t kPerExpertAffine = 4;
constexpr uint8_t kBlockFp = 5;
constexpr uint8_t kPerGroupSymmetric = 6;
constexpr uint8_t kPerChannelSymmetric = 7;
constexpr uint8_t kPerTensorSymmetric = 8;
constexpr uint8_t kMaxValid = 8;
}  // namespace quant_scheme

namespace scale_format {
constexpr uint8_t kF32 = 0;
constexpr uint8_t kF16 = 1;
constexpr uint8_t kE8M0 = 2;
}  // namespace scale_format

namespace zero_format {
constexpr uint8_t kNone = 0;
constexpr uint8_t kI8 = 1;
constexpr uint8_t kI16 = 2;
constexpr uint8_t kI32 = 3;
constexpr uint8_t kF16 = 4;
}  // namespace zero_format

// Decoded in-memory form of the 256-byte TensorDescV3 record.
struct TensorDescV3 {
    uint32_t name_str = 0;
    uint16_t dtype = 0;
    uint16_t layout = 0;
    uint8_t rank = 0;
    uint8_t quant_scheme = 0;
    uint8_t quant_axis = 0;
    uint8_t storage_flags = 0;
    uint32_t quant_group_size = 0;
    uint8_t scale_format = 0;
    uint8_t zero_format = 0;
    uint16_t codec_flags = 0;
    uint32_t tensor_id = 0;
    uint32_t data_section = 0;
    uint32_t scales_section = 0;
    uint32_t zero_points_section = 0;
    uint32_t sparse_entry = 0xFFFFFFFFu;
    uint64_t dims[8] = {0, 0, 0, 0, 0, 0, 0, 0};
    uint64_t data_offset = 0;
    uint64_t data_size = 0;
    uint64_t scales_offset = 0;
    uint64_t scales_size = 0;
    uint64_t zero_points_offset = 0;
    uint64_t zero_points_size = 0;
    uint64_t storage_stride = 0;
    uint32_t bandwidth_class = 0;
    uint32_t prefetch_priority = 0xFFFFFFFFu;
    uint32_t min_chunk_bytes = 0;
    uint32_t max_chunk_bytes = 0;
    uint64_t stream_order = 0xFFFFFFFFFFFFFFFFull;
    uint32_t data_crc32c = 0;
    uint32_t scales_crc32c = 0;
    uint32_t zp_crc32c = 0;
    uint32_t expert_id = 0xFFFFFFFFu;
    uint32_t moe_layer_id = 0xFFFFFFFFu;

    // Host-side annotation used when a v2 descriptor was upgraded for
    // compatibility; never serialized into a v3 descriptor.
    bool upgraded_from_v2 = false;
    uint32_t v2_scale_count = 0;
    uint32_t v2_zero_count = 0;
};

struct TensorLayoutV3 {
    uint64_t elems = 0;
    uint64_t rows = 0;
    uint64_t row_elems = 0;
    uint64_t groups_per_row = 0;
    uint64_t scale_count = 0;
    uint64_t zero_count = 0;
    uint64_t data_size = 0;
    uint64_t scales_size = 0;
    uint64_t zero_points_size = 0;
    uint32_t scale_width = 0;
    uint32_t zero_width = 0;
    uint32_t bits = 0;
    bool has_scales = false;
    bool has_zero_points = false;
};

// ---------------------------------------------------------------------------
// Descriptor encode / decode
// ---------------------------------------------------------------------------

void encode_tensor_desc_v3(const TensorDescV3& d, uint8_t* rec) noexcept;
bool decode_tensor_desc_v3(const uint8_t* rec, TensorDescV3& d) noexcept;

// ---------------------------------------------------------------------------
// Layout / validation
// ---------------------------------------------------------------------------

uint64_t dtype_element_bytes(uint16_t dtype, uint64_t elems, bool& ok) noexcept;
int32_t dtype_qmin(uint16_t dtype) noexcept;
int32_t dtype_qmax(uint16_t dtype) noexcept;
uint64_t dtype_numel_from_dims(const uint64_t* dims, uint8_t rank, bool& ok) noexcept;

// Computes counts and exact payload sizes. payload_version 2 = v3 rules;
// payload_version 1 = v2 compatibility rules (group size 16..1024, f32 scales,
// i32 zero points, row-padded int4 data).
V3Status compute_tensor_layout(const TensorDescV3& d, TensorLayoutV3& out,
                               uint32_t payload_version = 2);

// Metadata and exact size / alignment validation. Does not look at other
// sections. `data_size` may be 0 for sparse_view descriptors (bit4).
V3Status validate_tensor_descriptor(const TensorDescV3& d,
                                    uint32_t payload_version = 2,
                                    bool check_data_size = true);

// Validate scales (finite positive normal, e8m0 != 255) and zero points
// (range + representability in zero_format).
V3Status validate_quant_values(const TensorDescV3& d, const TensorLayoutV3& layout,
                               const uint8_t* scales, uint64_t scales_size,
                               const uint8_t* zero_points, uint64_t zero_points_size);

// ---------------------------------------------------------------------------
// Packed integer codecs (section 11.3)
// ---------------------------------------------------------------------------

void pack_i4_values(const int32_t* values, uint64_t count, uint8_t* out) noexcept;
void unpack_i4_values(const uint8_t* data, uint64_t count, int32_t* out) noexcept;
void pack_u4_values(const int32_t* values, uint64_t count, uint8_t* out) noexcept;
void unpack_u4_values(const uint8_t* data, uint64_t count, int32_t* out) noexcept;
void pack_i2_values(const int32_t* values, uint64_t count, uint8_t* out) noexcept;
void unpack_i2_values(const uint8_t* data, uint64_t count, int32_t* out) noexcept;
void pack_u2_values(const int32_t* values, uint64_t count, uint8_t* out) noexcept;
void unpack_u2_values(const uint8_t* data, uint64_t count, int32_t* out) noexcept;
void pack_i3_values(const int32_t* values, uint64_t count, uint8_t* out) noexcept;
void unpack_i3_values(const uint8_t* data, uint64_t count, int32_t* out) noexcept;
void pack_u3_values(const int32_t* values, uint64_t count, uint8_t* out) noexcept;
void unpack_u3_values(const uint8_t* data, uint64_t count, int32_t* out) noexcept;

V3Status pack_integer_values(uint16_t dtype, const int32_t* values, uint64_t count,
                             std::vector<uint8_t>& out);
V3Status unpack_integer_values(uint16_t dtype, const uint8_t* data, uint64_t count,
                               std::vector<int32_t>& out);

// ---------------------------------------------------------------------------
// Scale / zero-point array codecs (section 11.4)
// ---------------------------------------------------------------------------

bool scale_width_for_format(uint8_t fmt, uint32_t& width) noexcept;
bool zero_width_for_format(uint8_t fmt, uint32_t& width) noexcept;

double decode_scale_value(uint8_t fmt, const uint8_t* p) noexcept;
bool encode_scale_value(uint8_t fmt, double value, uint8_t* out) noexcept;
int32_t decode_zero_point_value(uint8_t fmt, const uint8_t* p) noexcept;
void encode_zero_point_value(uint8_t fmt, int32_t value, uint8_t* out) noexcept;

V3Status encode_scales_array(const std::vector<double>& scales, uint8_t fmt,
                             std::vector<uint8_t>& out);
V3Status decode_scales_array(const uint8_t* data, uint64_t size, uint8_t fmt,
                             uint64_t count, std::vector<double>& out,
                             bool require_positive = true);
V3Status encode_zero_points_array(const std::vector<int32_t>& zps, uint8_t fmt,
                                  std::vector<uint8_t>& out);
V3Status decode_zero_points_array(const uint8_t* data, uint64_t size, uint8_t fmt,
                                  uint64_t count, std::vector<int32_t>& out,
                                  uint16_t storage_dtype, bool range_check = true);

// Encodes an e8m0 byte for a positive scale; byte 255 is never emitted.
bool encode_e8m0_scale(double value, uint8_t& out) noexcept;

// ---------------------------------------------------------------------------
// Tensor directory / data builders (sections 32/33)
// ---------------------------------------------------------------------------

struct TensorRecordV3 {
    TensorDescV3 desc;
    std::vector<uint8_t> data;
    std::vector<uint8_t> scales;
    std::vector<uint8_t> zero_points;
    std::string name;  // optional, used only for diagnostics
};

// Sort records by descriptor name_str (string pool IDs are lexicographic),
// assign tensor_id = index, pack data/scales/zero_points into a 64-byte
// aligned data section, fill offsets/sizes/CRCs and emit the 48-byte header +
// 256-byte descriptor table. Sparse descriptors with empty data keep
// data_section = 0 and data_size = 0.
V3Status encode_tensor_bundle(std::vector<TensorRecordV3>& records,
                              std::vector<uint8_t>& directory_payload,
                              std::vector<uint8_t>& data_payload,
                              uint32_t data_section_id = section_id::kTensorData,
                              uint64_t alignment = 64);

// Decode and validate a TensorDirectory payload. Accepts v3 payload_version 2
// and v2 payload_version 1 (converted to TensorDescV3 with upgraded_from_v2).
V3Status decode_tensor_directory(const uint8_t* payload, size_t size,
                                 uint32_t payload_version,
                                 std::vector<TensorDescV3>& descriptors);

// Validate region alignment / containment / non-overlap of descriptors inside
// the referenced data/scales/zero-point sections using prepared spans:
// lookup(section_id) returns pointer+size for a section, or false if absent.
using SectionSpanLookup = bool (*)(void* ctx, uint32_t section_id,
                                   const uint8_t*& data, uint64_t& size);
V3Status validate_tensor_regions(const std::vector<TensorDescV3>& descriptors,
                                 uint64_t alignment, void* ctx,
                                 SectionSpanLookup lookup, bool deep_crc = false);

// ---------------------------------------------------------------------------
// Generic builder: quantize / pack f32 source into a tensor record
// ---------------------------------------------------------------------------

// Packs `src` (row-major f32, shape numel elements) into `rec`. A scheme of 0
// performs a raw dtype conversion. Quantized schemes compute per-tensor,
// per-channel, per-group, per-expert or block-fp scales / zero points.
V3Status quantize_f32_to_record(const std::vector<uint64_t>& shape,
                                uint16_t dtype, uint8_t quant_scheme_code,
                                uint8_t quant_axis, uint32_t quant_group_size,
                                uint8_t scale_format_code, uint8_t zero_format_code,
                                uint8_t storage_flags, uint32_t name_str,
                                const float* src, uint64_t src_count,
                                TensorRecordV3& rec);

// Dequantizes / converts a tensor record's data into row-major f32. `rec`
// must pass descriptor validation; data/scales/zero_points buffers are read
// directly (zero-copy inputs to arithmetic).
V3Status dequantize_record_to_f32(const TensorDescV3& desc,
                                  const uint8_t* data, uint64_t data_size,
                                  const uint8_t* scales, uint64_t scales_size,
                                  const uint8_t* zero_points, uint64_t zero_points_size,
                                  std::vector<float>& out);

// Introspection helpers.
const char* quant_scheme_name(uint8_t scheme) noexcept;
std::string describe_tensor(const TensorDescV3& d);

// Zero-copy accessor over mapped tensor regions.
struct TensorViewV3 {
    TensorDescV3 desc;
    const uint8_t* data = nullptr;
    uint64_t data_size = 0;
    const uint8_t* scales = nullptr;
    uint64_t scales_size = 0;
    const uint8_t* zero_points = nullptr;
    uint64_t zero_points_size = 0;
    bool valid = false;

    V3Status dequantize_to_f32(std::vector<float>& out) const;
};

}  // namespace v3
}  // namespace tensors
}  // namespace qbin
