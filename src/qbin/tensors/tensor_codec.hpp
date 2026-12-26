#pragma once

// Tensor section codec: deterministic encoding of a collection of TensorBlock
// descriptors plus aligned payloads into one byte buffer, and validated
// decoding from a byte span. All symbols live in namespace qbin::tensors.
//
// Binary layout (all integers little-endian, offsets section-relative):
//
//   Header (80 bytes)
//     0   magic "QWTNS2\0\0"
//     8   u16 version_major (1)
//     10  u16 version_minor (0)
//     12  u32 header_size (80)
//     16  u32 flags (bit0 LE, must be 1)
//     20  u32 alignment (power of two >= 32; default 64)
//     24  u64 section_size
//     32  u64 meta_offset
//     40  u64 meta_size
//     48  u64 table_offset
//     56  u64 table_size
//     64  u32 tensor_count
//     68  u32 header_crc32c (over header with this field zero)
//     72  u32 meta_crc32c
//     76  u32 table_crc32c
//
//   Metadata region at meta_offset:
//     for each tensor in ascending id order:
//       uvarint name_len + name bytes
//
//   Descriptor table at table_offset: tensor_count * 144 bytes, ascending id:
//     0   u32 id
//     4   u8  dtype
//     5   u8  quantization scheme
//     6   u8  quant_axis
//     7   u8  rank
//     8   u32 flags
//     12  u32 alignment
//     16  u64 data_offset
//     24  u64 data_size
//     32  u64 scales_offset
//     40  u64 scales_size
//     48  u64 zero_points_offset
//     56  u64 zero_points_size
//     64  u64 name_offset (section-relative to name bytes)
//     72  u32 name_len
//     76  u32 data_crc32c (over data_size bytes)
//     80  u64 dims[8]
//
//   Payload region: for each tensor in ascending id order, data, scales and
//   zero_points blocks, each starting on an aligned offset. Unused padding
//   bytes are zero.

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "tensor.hpp"

namespace qbin::tensors {

constexpr uint32_t kTensorSectionVersionMajor = 1;
constexpr uint32_t kTensorSectionVersionMinor = 0;
constexpr uint32_t kTensorSectionHeaderSize = 80;
constexpr uint32_t kTensorSectionDescriptorSize = 144;
constexpr uint32_t kTensorSectionFlagLittleEndian = 1u << 0;
constexpr uint32_t kTensorSectionDefaultAlignment = 64;

struct TensorInput {
    TensorBlock desc;
    const uint8_t* data = nullptr;
    const uint8_t* scales = nullptr;
    const uint8_t* zero_points = nullptr;
};

struct DecodedTensorSection {
    uint32_t version_major = 0;
    uint32_t version_minor = 0;
    uint32_t flags = 0;
    uint32_t alignment = 0;
    std::vector<TensorBlock> blocks;
    std::vector<TensorView> views;

    const TensorBlock* find_block(uint32_t id) const noexcept;
    const TensorView* find_view(uint32_t id) const noexcept;
};

// Canonical unsigned LEB128 (see docs/spec/qbin-v2.md section 8).
void append_uvarint(std::vector<uint8_t>& out, uint64_t value);
bool read_uvarint(const uint8_t*& cursor, const uint8_t* end, uint64_t& value) noexcept;

// Encode tensors sorted deterministically by id. `alignment` must be a power
// of two >= 32 (64 recommended for v2). Descriptor offsets and data CRCs in
// the input descriptors are recomputed and ignored; descriptor sizes may be
// zero (auto-filled from the layout) or must equal the expected sizes.
std::vector<uint8_t> encode_tensor_section(const std::vector<TensorInput>& inputs,
                                           uint32_t alignment = kTensorSectionDefaultAlignment);
std::vector<uint8_t> encode_tensor_section(const std::vector<Tensor>& tensors,
                                           uint32_t alignment = kTensorSectionDefaultAlignment);

// Validate and decode a tensor section. Views reference `data` and remain
// valid only while the caller's buffer lives. Returns false and fills `error`
// on any structural, checksum, ordering, alignment or layout violation.
bool decode_tensor_section(const uint8_t* data,
                           size_t size,
                           DecodedTensorSection& out,
                           std::string* error = nullptr);
bool decode_tensor_section(const std::vector<uint8_t>& buffer,
                           DecodedTensorSection& out,
                           std::string* error = nullptr);

}  // namespace qbin::tensors
