#pragma once

// Tensor descriptor, zero-copy read-only view and owned build-time tensor.
// All symbols live in namespace qbin::tensors.
//
// TensorBlock is the descriptor stored in the tensor section (see
// tensor_codec.hpp for the wire layout). Offsets are section-relative byte
// offsets into the tensor section payload; data/scales/zero_points payloads
// are independently aligned to `alignment` bytes.

#include <cstddef>
#include <cstdint>
#include <functional>
#include <initializer_list>
#include <string>
#include <vector>

#include "dtype.hpp"
#include "quant.hpp"

namespace qbin::tensors {

constexpr uint64_t kTensorDefaultAlignment = 64;
constexpr uint64_t kTensorMinAlignment = 32;

enum TensorFlags : uint32_t {
    kTensorFlagNone = 0,
    kTensorFlagF16Scales = 1u << 0,  // scales stored as IEEE binary16, else f32
    kTensorFlagAll = kTensorFlagF16Scales,
};

struct TensorBlock {
    uint32_t id = 0;
    std::string name;
    DType dtype = DType::F32;
    Shape shape;
    QuantScheme scheme = QuantScheme::NONE;
    uint32_t quant_axis = 0;
    uint32_t flags = 0;
    uint32_t alignment = static_cast<uint32_t>(kTensorDefaultAlignment);
    uint64_t data_offset = 0;
    uint64_t data_size = 0;
    uint64_t scales_offset = 0;
    uint64_t scales_size = 0;
    uint64_t zero_points_offset = 0;
    uint64_t zero_points_size = 0;
    uint32_t data_crc32c = 0;
};

struct TensorPayloadLayout {
    uint64_t numel = 0;
    uint64_t param_count = 0;
    uint64_t data_size = 0;
    uint64_t scales_size = 0;
    uint64_t zero_points_size = 0;
};

// CRC32C (Castagnoli, reflected poly 0x82F63B78), init/final xor 0xFFFFFFFF.
uint32_t crc32c(const uint8_t* data, size_t size) noexcept;

// Metadata checks: dtype/scheme compatibility, flags, axis, alignment, shape
// overflow and name length. Does not inspect offsets/sizes.
bool validate_tensor_metadata(const TensorBlock& block, std::string* error = nullptr);

// Compute expected payload sizes from dtype/shape/scheme/flags. Returns false
// and fills `error` when metadata is invalid.
bool compute_tensor_payload_layout(const TensorBlock& block,
                                   TensorPayloadLayout& out,
                                   std::string* error = nullptr);

// Metadata + exact sizes match expected layout + offsets are aligned and
// do not overflow. Zero-sized payloads must have offset 0.
bool validate_tensor_block(const TensorBlock& block, std::string* error = nullptr);

// Read-only, zero-copy view over a tensor whose bytes live in a section
// buffer. The caller keeps the backing buffer alive for the view's lifetime.
class TensorView {
public:
    using ChecksumHook = std::function<uint32_t(const uint8_t*, size_t)>;

    TensorView() = default;

    static bool create(const TensorBlock& block,
                       const uint8_t* section_base,
                       size_t section_size,
                       TensorView& out,
                       std::string* error = nullptr);

    bool valid() const noexcept { return valid_; }

    const TensorBlock& block() const noexcept { return block_; }
    uint32_t id() const noexcept { return block_.id; }
    const std::string& name() const noexcept { return block_.name; }
    DType dtype() const noexcept { return block_.dtype; }
    const Shape& shape() const noexcept { return block_.shape; }
    QuantScheme scheme() const noexcept { return block_.scheme; }
    uint64_t numel() const noexcept { return numel_; }

    const uint8_t* data() const noexcept { return data_; }
    uint64_t data_size() const noexcept { return block_.data_size; }
    const uint8_t* scales() const noexcept { return scales_; }
    const uint8_t* zero_points() const noexcept { return zero_points_; }

    bool in_bounds(uint64_t flat_index) const noexcept { return flat_index < numel_; }

    // Flat-indexed access. Typed accessors require the matching storage dtype
    // and throw std::out_of_range/std::logic_error on violation.
    float f32_at(uint64_t flat_index) const;
    float f16_at(uint64_t flat_index) const;
    uint16_t f16_bits_at(uint64_t flat_index) const;
    int8_t i8_at(uint64_t flat_index) const;
    uint8_t u8_at(uint64_t flat_index) const;
    int8_t i4_at(uint64_t flat_index) const;
    uint8_t u4_at(uint64_t flat_index) const;

    // Raw scalar converted to float without dequantization.
    float raw_at(uint64_t flat_index) const;
    // Logical element: dequantized when scheme != NONE, else raw_at.
    float at(uint64_t flat_index) const;
    float operator[](uint64_t flat_index) const { return at(flat_index); }

    uint64_t flat_index(const uint64_t* coords, size_t coord_count) const;
    float at_coords(const uint64_t* coords, size_t coord_count) const;
    float at_coords(std::initializer_list<uint64_t> coords) const;

    void dequantize_to_f32(float* dst, uint64_t count) const;
    void dequantize_to_f32(float* dst) const { dequantize_to_f32(dst, numel_); }
    std::vector<float> dequantize_to_f32_vector() const;

    // Checksum hook. When unset, the built-in CRC32C is used.
    void set_checksum_hook(ChecksumHook hook) { checksum_hook_ = std::move(hook); }
    uint32_t compute_checksum() const;
    bool checksum_matches() const;

private:
    float scale_at(uint64_t channel) const;
    int32_t zero_point_at(uint64_t channel) const;
    uint64_t channel_for(uint64_t flat_index) const;

    TensorBlock block_;
    const uint8_t* section_base_ = nullptr;
    size_t section_size_ = 0;
    const uint8_t* data_ = nullptr;
    const uint8_t* scales_ = nullptr;
    const uint8_t* zero_points_ = nullptr;
    uint64_t numel_ = 0;
    uint64_t param_count_ = 0;
    bool valid_ = false;
    ChecksumHook checksum_hook_;
};

// Owned tensor used by the compiler / build pipeline before encoding.
class Tensor {
public:
    Tensor() = default;

    Tensor(std::string name,
           uint32_t id,
           DType dtype,
           const Shape& shape,
           QuantScheme scheme = QuantScheme::NONE,
           uint32_t quant_axis = 0,
           uint32_t flags = 0,
           uint32_t alignment = static_cast<uint32_t>(kTensorDefaultAlignment),
           std::vector<uint8_t> data = {},
           std::vector<uint8_t> scales = {},
           std::vector<uint8_t> zero_points = {});

    static Tensor make_f32(const std::string& name, uint32_t id, const Shape& shape,
                           const float* data);
    static Tensor make_f16(const std::string& name, uint32_t id, const Shape& shape,
                           const uint16_t* bits);
    static Tensor make_f16_from_f32(const std::string& name, uint32_t id,
                                    const Shape& shape, const float* data);
    static Tensor make_i8(const std::string& name, uint32_t id, const Shape& shape,
                          const int8_t* data);
    static Tensor make_u8(const std::string& name, uint32_t id, const Shape& shape,
                          const uint8_t* data);
    static Tensor make_quantized(const std::string& name, uint32_t id,
                                 const Shape& shape, const float* data,
                                 QuantScheme scheme, uint32_t axis = 0,
                                 bool f16_scales = false);

    const std::string& name() const noexcept { return name_; }
    uint32_t id() const noexcept { return id_; }
    DType dtype() const noexcept { return dtype_; }
    const Shape& shape() const noexcept { return shape_; }
    QuantScheme scheme() const noexcept { return scheme_; }
    uint32_t quant_axis() const noexcept { return quant_axis_; }
    uint32_t flags() const noexcept { return flags_; }
    uint32_t alignment() const noexcept { return alignment_; }
    const std::vector<uint8_t>& data() const noexcept { return data_; }
    const std::vector<uint8_t>& scales() const noexcept { return scales_; }
    const std::vector<uint8_t>& zero_points() const noexcept { return zero_points_; }
    uint32_t data_crc32c() const noexcept { return data_crc32c_; }

    // Descriptor with zero offsets and expected payload sizes filled in.
    TensorBlock descriptor() const;

    // Dequantize (or convert raw dtype) to row-major f32.
    std::vector<float> dequantize_to_f32() const;

private:
    void validate_owned() const;

    std::string name_;
    uint32_t id_ = 0;
    DType dtype_ = DType::F32;
    Shape shape_;
    QuantScheme scheme_ = QuantScheme::NONE;
    uint32_t quant_axis_ = 0;
    uint32_t flags_ = 0;
    uint32_t alignment_ = static_cast<uint32_t>(kTensorDefaultAlignment);
    std::vector<uint8_t> data_;
    std::vector<uint8_t> scales_;
    std::vector<uint8_t> zero_points_;
    uint32_t data_crc32c_ = 0;
};

}  // namespace qbin::tensors
