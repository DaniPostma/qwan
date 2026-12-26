#include "tensor.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <limits>
#include <stdexcept>
#include <utility>

#include "half.hpp"

namespace qbin::tensors {
namespace {

constexpr uint32_t kCrc32cPoly = 0x82F63B78u;

const std::array<uint32_t, 256>& crc32c_table() noexcept {
    static const std::array<uint32_t, 256> table = [] {
        std::array<uint32_t, 256> t{};
        for (uint32_t i = 0; i < 256; ++i) {
            uint32_t c = i;
            for (int k = 0; k < 8; ++k) {
                c = (c & 1u) ? (kCrc32cPoly ^ (c >> 1)) : (c >> 1);
            }
            t[i] = c;
        }
        return t;
    }();
    return table;
}

bool set_error(std::string* error, const std::string& message) {
    if (error) *error = message;
    return false;
}

uint16_t load_u16_le(const uint8_t* p) noexcept {
    return static_cast<uint16_t>(static_cast<uint16_t>(p[0]) |
                                 (static_cast<uint16_t>(p[1]) << 8));
}

uint32_t load_u32_le(const uint8_t* p) noexcept {
    return static_cast<uint32_t>(p[0]) |
           (static_cast<uint32_t>(p[1]) << 8) |
           (static_cast<uint32_t>(p[2]) << 16) |
           (static_cast<uint32_t>(p[3]) << 24);
}

float load_f32_le(const uint8_t* p) noexcept {
    const uint32_t bits = load_u32_le(p);
    float value = 0.0f;
    std::memcpy(&value, &bits, sizeof(value));
    return value;
}

int32_t load_i8(const uint8_t* p) noexcept {
    const uint8_t raw = *p;
    return raw >= 128u ? static_cast<int32_t>(raw) - 256 : static_cast<int32_t>(raw);
}

uint64_t shape_row_elements(const Shape& shape) noexcept {
    return shape.rank() == 0 ? 1 : shape.dim(static_cast<size_t>(shape.rank()) - 1);
}

uint64_t product_range(const Shape& shape, size_t begin, size_t end) {
    uint64_t p = 1;
    for (size_t i = begin; i < end; ++i) {
        p = checked_mul_u64(p, shape.dim(i), "tensor: dimension product");
    }
    return p;
}

void check_bounds(uint64_t index, uint64_t count, const char* what) {
    if (index >= count) {
        throw std::out_of_range(std::string(what ? what : "TensorView") + ": index out of range");
    }
}

void require_dtype(DType actual, DType expected, const char* what) {
    if (actual != expected) {
        throw std::logic_error(std::string(what ? what : "TensorView") + ": dtype mismatch");
    }
}

float raw_value_at(DType dtype, const uint8_t* data, const Shape& shape,
                   uint64_t index) {
    switch (dtype) {
        case DType::F32:
            return load_f32_le(data + index * 4);
        case DType::F16:
            return f16_bits_to_float(load_u16_le(data + index * 2));
        case DType::I8:
            return static_cast<float>(load_i8(data + index));
        case DType::U8:
            return static_cast<float>(data[index]);
        case DType::I4:
        case DType::U4: {
            const uint64_t row_elements = shape_row_elements(shape);
            const uint64_t row_stride = int4_packed_row_bytes(row_elements);
            const uint64_t row = index / row_elements;
            const uint64_t col = index % row_elements;
            const uint8_t byte = data[row * row_stride + col / 2];
            const uint8_t nib = static_cast<uint8_t>((col & 1u) == 0 ? (byte & 0x0Fu) : (byte >> 4));
            if (dtype == DType::I4) {
                return static_cast<float>(sign_extend_int4(nib));
            }
            return static_cast<float>(nib);
        }
    }
    return 0.0f;
}

}  // namespace

uint32_t crc32c(const uint8_t* data, size_t size) noexcept {
    if (!data || size == 0) return 0;
    const auto& table = crc32c_table();
    uint32_t crc = 0xFFFFFFFFu;
    for (size_t i = 0; i < size; ++i) {
        crc = table[(crc ^ data[i]) & 0xFFu] ^ (crc >> 8);
    }
    return crc ^ 0xFFFFFFFFu;
}

bool validate_tensor_metadata(const TensorBlock& block, std::string* error) {
    if (static_cast<uint8_t>(block.dtype) > static_cast<uint8_t>(DType::U4)) {
        return set_error(error, "invalid dtype");
    }
    if (static_cast<uint8_t>(block.scheme) > static_cast<uint8_t>(QuantScheme::INT4_PER_CHANNEL_ASYM)) {
        return set_error(error, "invalid quantization scheme");
    }
    if ((block.flags & ~static_cast<uint32_t>(kTensorFlagAll)) != 0) {
        return set_error(error, "unknown tensor flags");
    }
    if (!is_power_of_two_u64(block.alignment) ||
        block.alignment < kTensorMinAlignment) {
        return set_error(error, "tensor alignment must be a power of two >= 32");
    }
    if (block.name.size() > static_cast<size_t>(std::numeric_limits<uint32_t>::max())) {
        return set_error(error, "tensor name too long");
    }
    if (block.scheme == QuantScheme::NONE) {
        if ((block.flags & kTensorFlagF16Scales) != 0) {
            return set_error(error, "F16_SCALES flag is invalid without quantization");
        }
        if (block.quant_axis != 0) {
            return set_error(error, "quant_axis must be 0 for unquantized tensors");
        }
    } else {
        if (block.dtype != scheme_storage_dtype(block.scheme)) {
            return set_error(error, "dtype does not match quantization scheme");
        }
        if (scheme_is_per_channel(block.scheme)) {
            if (block.shape.rank() == 0 || block.quant_axis >= block.shape.rank()) {
                return set_error(error, "per-channel quantization axis out of range");
            }
        } else if (block.quant_axis != 0) {
            return set_error(error, "quant_axis must be 0 for per-tensor quantization");
        }
    }
    try {
        (void)block.shape.numel();
    } catch (const std::exception& e) {
        return set_error(error, std::string("shape overflow: ") + e.what());
    }
    return true;
}

bool compute_tensor_payload_layout(const TensorBlock& block,
                                   TensorPayloadLayout& out,
                                   std::string* error) {
    if (!validate_tensor_metadata(block, error)) return false;
    try {
        TensorPayloadLayout layout;
        layout.numel = block.shape.numel();
        if (block.scheme == QuantScheme::NONE) {
            layout.param_count = 0;
            layout.data_size = raw_dtype_data_size(block.dtype, block.shape);
            layout.scales_size = 0;
            layout.zero_points_size = 0;
        } else {
            layout.param_count = quant_param_count(block.scheme, block.shape, block.quant_axis);
            layout.data_size = scheme_is_int4(block.scheme)
                                   ? packed_int4_data_size(block.shape)
                                   : layout.numel;
            const uint64_t scale_bytes =
                (block.flags & kTensorFlagF16Scales) ? 2u : 4u;
            layout.scales_size =
                checked_mul_u64(layout.param_count, scale_bytes, "tensor scales size");
            layout.zero_points_size = scheme_is_asymmetric(block.scheme)
                                          ? layout.param_count
                                          : 0;
        }
        out = layout;
        return true;
    } catch (const std::exception& e) {
        return set_error(error, std::string("payload layout overflow: ") + e.what());
    }
}

bool validate_tensor_block(const TensorBlock& block, std::string* error) {
    TensorPayloadLayout layout;
    if (!compute_tensor_payload_layout(block, layout, error)) return false;
    if (block.data_size != layout.data_size) {
        return set_error(error, "data_size does not match tensor layout");
    }
    if (block.scales_size != layout.scales_size) {
        return set_error(error, "scales_size does not match tensor layout");
    }
    if (block.zero_points_size != layout.zero_points_size) {
        return set_error(error, "zero_points_size does not match tensor layout");
    }
    auto check_region = [&](uint64_t offset, uint64_t size, const char* name) -> bool {
        if (size == 0) {
            if (offset != 0) {
                return set_error(error, std::string(name) + "_offset must be 0 when size is 0");
            }
            return true;
        }
        if ((offset % block.alignment) != 0) {
            return set_error(error, std::string(name) + "_offset is not aligned");
        }
        if (size > std::numeric_limits<uint64_t>::max() - offset) {
            return set_error(error, std::string(name) + " range overflows");
        }
        return true;
    };
    if (!check_region(block.data_offset, block.data_size, "data")) return false;
    if (!check_region(block.scales_offset, block.scales_size, "scales")) return false;
    if (!check_region(block.zero_points_offset, block.zero_points_size, "zero_points")) return false;
    return true;
}

// ---------------------------------------------------------------------------
// TensorView
// ---------------------------------------------------------------------------

bool TensorView::create(const TensorBlock& block,
                        const uint8_t* section_base,
                        size_t section_size,
                        TensorView& out,
                        std::string* error) {
    out = TensorView();
    if (!validate_tensor_block(block, error)) return false;
    if (section_size != 0 && !section_base) {
        return set_error(error, "null section base");
    }
    auto bind_region = [&](uint64_t offset, uint64_t size, const char* name,
                           const uint8_t*& ptr) -> bool {
        if (size == 0) {
            ptr = nullptr;
            return true;
        }
        if (offset > static_cast<uint64_t>(section_size) ||
            size > static_cast<uint64_t>(section_size) - offset) {
            return set_error(error, std::string(name) + " payload out of section bounds");
        }
        ptr = section_base + static_cast<size_t>(offset);
        return true;
    };
    const uint8_t* data_ptr = nullptr;
    const uint8_t* scales_ptr = nullptr;
    const uint8_t* zp_ptr = nullptr;
    if (!bind_region(block.data_offset, block.data_size, "data", data_ptr)) return false;
    if (!bind_region(block.scales_offset, block.scales_size, "scales", scales_ptr)) return false;
    if (!bind_region(block.zero_points_offset, block.zero_points_size, "zero_points", zp_ptr)) {
        return false;
    }
    TensorPayloadLayout layout;
    if (!compute_tensor_payload_layout(block, layout, error)) return false;

    out.block_ = block;
    out.section_base_ = section_base;
    out.section_size_ = section_size;
    out.data_ = data_ptr;
    out.scales_ = scales_ptr;
    out.zero_points_ = zp_ptr;
    out.numel_ = layout.numel;
    out.param_count_ = layout.param_count;
    out.valid_ = true;
    return true;
}

float TensorView::f32_at(uint64_t flat_index) const {
    require_dtype(block_.dtype, DType::F32, "f32_at");
    check_bounds(flat_index, numel_, "TensorView::f32_at");
    return load_f32_le(data_ + flat_index * 4);
}

uint16_t TensorView::f16_bits_at(uint64_t flat_index) const {
    require_dtype(block_.dtype, DType::F16, "f16_bits_at");
    check_bounds(flat_index, numel_, "TensorView::f16_bits_at");
    return load_u16_le(data_ + flat_index * 2);
}

float TensorView::f16_at(uint64_t flat_index) const {
    return f16_bits_to_float(f16_bits_at(flat_index));
}

int8_t TensorView::i8_at(uint64_t flat_index) const {
    require_dtype(block_.dtype, DType::I8, "i8_at");
    check_bounds(flat_index, numel_, "TensorView::i8_at");
    return static_cast<int8_t>(load_i8(data_ + flat_index));
}

uint8_t TensorView::u8_at(uint64_t flat_index) const {
    require_dtype(block_.dtype, DType::U8, "u8_at");
    check_bounds(flat_index, numel_, "TensorView::u8_at");
    return data_[flat_index];
}

int8_t TensorView::i4_at(uint64_t flat_index) const {
    require_dtype(block_.dtype, DType::I4, "i4_at");
    check_bounds(flat_index, numel_, "TensorView::i4_at");
    const uint64_t row_elements = shape_row_elements(block_.shape);
    const uint64_t row_stride = int4_packed_row_bytes(row_elements);
    const uint64_t row = flat_index / row_elements;
    const uint64_t col = flat_index % row_elements;
    const uint8_t byte = data_[row * row_stride + col / 2];
    const uint8_t nib = static_cast<uint8_t>((col & 1u) == 0 ? (byte & 0x0Fu) : (byte >> 4));
    return sign_extend_int4(nib);
}

uint8_t TensorView::u4_at(uint64_t flat_index) const {
    require_dtype(block_.dtype, DType::U4, "u4_at");
    check_bounds(flat_index, numel_, "TensorView::u4_at");
    const uint64_t row_elements = shape_row_elements(block_.shape);
    const uint64_t row_stride = int4_packed_row_bytes(row_elements);
    const uint64_t row = flat_index / row_elements;
    const uint64_t col = flat_index % row_elements;
    const uint8_t byte = data_[row * row_stride + col / 2];
    return static_cast<uint8_t>((col & 1u) == 0 ? (byte & 0x0Fu) : (byte >> 4));
}

float TensorView::raw_at(uint64_t flat_index) const {
    check_bounds(flat_index, numel_, "TensorView::raw_at");
    switch (block_.dtype) {
        case DType::F32: return f32_at(flat_index);
        case DType::F16: return f16_at(flat_index);
        case DType::I8: return static_cast<float>(i8_at(flat_index));
        case DType::U8: return static_cast<float>(u8_at(flat_index));
        case DType::I4: return static_cast<float>(i4_at(flat_index));
        case DType::U4: return static_cast<float>(u4_at(flat_index));
    }
    return 0.0f;
}

uint64_t TensorView::channel_for(uint64_t flat_index) const {
    if (!scheme_is_per_channel(block_.scheme)) return 0;
    const uint32_t axis = block_.quant_axis;
    const uint64_t inner = product_range(block_.shape, static_cast<size_t>(axis) + 1,
                                         block_.shape.rank());
    const uint64_t axis_dim = block_.shape.dim(axis);
    return (flat_index / inner) % axis_dim;
}

float TensorView::scale_at(uint64_t channel) const {
    if (channel >= param_count_) {
        throw std::out_of_range("TensorView::scale_at: channel out of range");
    }
    if (!scales_) {
        throw std::logic_error("TensorView: missing scales payload");
    }
    if ((block_.flags & kTensorFlagF16Scales) != 0) {
        return f16_bits_to_float(load_u16_le(scales_ + channel * 2));
    }
    return load_f32_le(scales_ + channel * 4);
}

int32_t TensorView::zero_point_at(uint64_t channel) const {
    if (!scheme_is_asymmetric(block_.scheme)) return 0;
    if (channel >= param_count_) {
        throw std::out_of_range("TensorView::zero_point_at: channel out of range");
    }
    if (!zero_points_) {
        throw std::logic_error("TensorView: missing zero_points payload");
    }
    return load_i8(zero_points_ + channel);
}

float TensorView::at(uint64_t flat_index) const {
    check_bounds(flat_index, numel_, "TensorView::at");
    if (block_.scheme == QuantScheme::NONE) return raw_at(flat_index);
    const uint64_t channel = channel_for(flat_index);
    const int32_t q = scheme_is_int4(block_.scheme)
                          ? static_cast<int32_t>(i4_at(flat_index))
                          : static_cast<int32_t>(i8_at(flat_index));
    const double x = (static_cast<double>(q) - static_cast<double>(zero_point_at(channel))) *
                     static_cast<double>(scale_at(channel));
    return static_cast<float>(x);
}

uint64_t TensorView::flat_index(const uint64_t* coords, size_t coord_count) const {
    if (coord_count != static_cast<size_t>(block_.shape.rank())) {
        throw std::out_of_range("TensorView::flat_index: coordinate rank mismatch");
    }
    if (coord_count != 0 && !coords) {
        throw std::invalid_argument("TensorView::flat_index: null coords");
    }
    uint64_t index = 0;
    for (size_t axis = 0; axis < coord_count; ++axis) {
        const uint64_t dim = block_.shape.dim(axis);
        if (coords[axis] >= dim) {
            throw std::out_of_range("TensorView::flat_index: coordinate out of range");
        }
        index = index * dim + coords[axis];
    }
    return index;
}

float TensorView::at_coords(const uint64_t* coords, size_t coord_count) const {
    return at(flat_index(coords, coord_count));
}

float TensorView::at_coords(std::initializer_list<uint64_t> coords) const {
    return at_coords(coords.begin(), static_cast<size_t>(coords.size()));
}

void TensorView::dequantize_to_f32(float* dst, uint64_t count) const {
    if (count > numel_) {
        throw std::out_of_range("TensorView::dequantize_to_f32: count exceeds numel");
    }
    if (count != 0 && !dst) {
        throw std::invalid_argument("TensorView::dequantize_to_f32: null destination");
    }
    for (uint64_t i = 0; i < count; ++i) {
        dst[i] = at(i);
    }
}

std::vector<float> TensorView::dequantize_to_f32_vector() const {
    if (numel_ > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        throw std::overflow_error("TensorView::dequantize_to_f32_vector: too large");
    }
    std::vector<float> out(static_cast<size_t>(numel_));
    dequantize_to_f32(out.data(), numel_);
    return out;
}

uint32_t TensorView::compute_checksum() const {
    if (!data_ || block_.data_size == 0) return 0;
    if (checksum_hook_) {
        return checksum_hook_(data_, static_cast<size_t>(block_.data_size));
    }
    return crc32c(data_, static_cast<size_t>(block_.data_size));
}

bool TensorView::checksum_matches() const {
    return compute_checksum() == block_.data_crc32c;
}

// ---------------------------------------------------------------------------
// Owned Tensor
// ---------------------------------------------------------------------------

Tensor::Tensor(std::string name,
               uint32_t id,
               DType dtype,
               const Shape& shape,
               QuantScheme scheme,
               uint32_t quant_axis,
               uint32_t flags,
               uint32_t alignment,
               std::vector<uint8_t> data,
               std::vector<uint8_t> scales,
               std::vector<uint8_t> zero_points)
    : name_(std::move(name)),
      id_(id),
      dtype_(dtype),
      shape_(shape),
      scheme_(scheme),
      quant_axis_(quant_axis),
      flags_(flags),
      alignment_(alignment),
      data_(std::move(data)),
      scales_(std::move(scales)),
      zero_points_(std::move(zero_points)) {
    data_crc32c_ = crc32c(data_.empty() ? nullptr : data_.data(), data_.size());
    validate_owned();
}

void Tensor::validate_owned() const {
    TensorBlock block;
    block.id = id_;
    block.name = name_;
    block.dtype = dtype_;
    block.shape = shape_;
    block.scheme = scheme_;
    block.quant_axis = quant_axis_;
    block.flags = flags_;
    block.alignment = alignment_;
    std::string error;
    if (!validate_tensor_metadata(block, &error)) {
        throw std::invalid_argument("Tensor: " + error);
    }
    TensorPayloadLayout layout;
    if (!compute_tensor_payload_layout(block, layout, &error)) {
        throw std::invalid_argument("Tensor: " + error);
    }
    if (data_.size() != layout.data_size) {
        throw std::invalid_argument("Tensor: data size does not match layout");
    }
    if (scales_.size() != layout.scales_size) {
        throw std::invalid_argument("Tensor: scales size does not match layout");
    }
    if (zero_points_.size() != layout.zero_points_size) {
        throw std::invalid_argument("Tensor: zero_points size does not match layout");
    }
    if (scheme_ != QuantScheme::NONE) {
        std::vector<float> scales =
            (flags_ & kTensorFlagF16Scales)
                ? decode_scales_f16(scales_.empty() ? nullptr : scales_.data(),
                                    static_cast<size_t>(layout.param_count))
                : decode_scales_f32(scales_.empty() ? nullptr : scales_.data(),
                                    static_cast<size_t>(layout.param_count));
        for (float s : scales) {
            if (!(s > 0.0f) || !std::isfinite(s)) {
                throw std::invalid_argument("Tensor: invalid scale value");
            }
        }
        if (scheme_is_asymmetric(scheme_)) {
            const int32_t qmin = scheme_qmin(scheme_);
            const int32_t qmax = scheme_qmax(scheme_);
            for (size_t i = 0; i < zero_points_.size(); ++i) {
                const int32_t z = load_i8(zero_points_.data() + i);
                if (z < qmin || z > qmax) {
                    throw std::invalid_argument("Tensor: zero point out of range");
                }
            }
        }
    }
}

Tensor Tensor::make_f32(const std::string& name, uint32_t id, const Shape& shape,
                       const float* data) {
    const uint64_t total = shape.numel();
    if (total != 0 && !data) throw std::invalid_argument("Tensor::make_f32: null data");
    if (total > static_cast<uint64_t>(std::numeric_limits<size_t>::max()) / 4u) {
        throw std::overflow_error("Tensor::make_f32: too large");
    }
    std::vector<uint8_t> bytes(static_cast<size_t>(total) * 4u);
    for (uint64_t i = 0; i < total; ++i) {
        uint32_t bits = 0;
        std::memcpy(&bits, data + i, sizeof(bits));
        uint8_t* p = bytes.data() + static_cast<size_t>(i) * 4u;
        p[0] = static_cast<uint8_t>(bits & 0xFFu);
        p[1] = static_cast<uint8_t>((bits >> 8) & 0xFFu);
        p[2] = static_cast<uint8_t>((bits >> 16) & 0xFFu);
        p[3] = static_cast<uint8_t>((bits >> 24) & 0xFFu);
    }
    return Tensor(name, id, DType::F32, shape, QuantScheme::NONE, 0, 0,
                  static_cast<uint32_t>(kTensorDefaultAlignment), std::move(bytes));
}

Tensor Tensor::make_f16(const std::string& name, uint32_t id, const Shape& shape,
                        const uint16_t* bits) {
    const uint64_t total = shape.numel();
    if (total != 0 && !bits) throw std::invalid_argument("Tensor::make_f16: null data");
    if (total > static_cast<uint64_t>(std::numeric_limits<size_t>::max()) / 2u) {
        throw std::overflow_error("Tensor::make_f16: too large");
    }
    std::vector<uint8_t> bytes(static_cast<size_t>(total) * 2u);
    for (uint64_t i = 0; i < total; ++i) {
        uint8_t* p = bytes.data() + static_cast<size_t>(i) * 2u;
        p[0] = static_cast<uint8_t>(bits[i] & 0xFFu);
        p[1] = static_cast<uint8_t>((bits[i] >> 8) & 0xFFu);
    }
    return Tensor(name, id, DType::F16, shape, QuantScheme::NONE, 0, 0,
                  static_cast<uint32_t>(kTensorDefaultAlignment), std::move(bytes));
}

Tensor Tensor::make_f16_from_f32(const std::string& name, uint32_t id,
                                 const Shape& shape, const float* data) {
    const uint64_t total = shape.numel();
    if (total != 0 && !data) {
        throw std::invalid_argument("Tensor::make_f16_from_f32: null data");
    }
    if (total > static_cast<uint64_t>(std::numeric_limits<size_t>::max()) / 2u) {
        throw std::overflow_error("Tensor::make_f16_from_f32: too large");
    }
    std::vector<uint8_t> bytes(static_cast<size_t>(total) * 2u);
    for (uint64_t i = 0; i < total; ++i) {
        const uint16_t half = float_to_f16_bits(data[i]);
        uint8_t* p = bytes.data() + static_cast<size_t>(i) * 2u;
        p[0] = static_cast<uint8_t>(half & 0xFFu);
        p[1] = static_cast<uint8_t>((half >> 8) & 0xFFu);
    }
    return Tensor(name, id, DType::F16, shape, QuantScheme::NONE, 0, 0,
                  static_cast<uint32_t>(kTensorDefaultAlignment), std::move(bytes));
}

Tensor Tensor::make_i8(const std::string& name, uint32_t id, const Shape& shape,
                       const int8_t* data) {
    const uint64_t total = shape.numel();
    if (total != 0 && !data) throw std::invalid_argument("Tensor::make_i8: null data");
    if (total > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        throw std::overflow_error("Tensor::make_i8: too large");
    }
    std::vector<uint8_t> bytes(static_cast<size_t>(total));
    for (uint64_t i = 0; i < total; ++i) {
        bytes[static_cast<size_t>(i)] = static_cast<uint8_t>(static_cast<int>(data[i]) & 0xFF);
    }
    return Tensor(name, id, DType::I8, shape, QuantScheme::NONE, 0, 0,
                  static_cast<uint32_t>(kTensorDefaultAlignment), std::move(bytes));
}

Tensor Tensor::make_u8(const std::string& name, uint32_t id, const Shape& shape,
                       const uint8_t* data) {
    const uint64_t total = shape.numel();
    if (total != 0 && !data) throw std::invalid_argument("Tensor::make_u8: null data");
    if (total > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        throw std::overflow_error("Tensor::make_u8: too large");
    }
    std::vector<uint8_t> bytes;
    if (total != 0) {
        bytes.assign(data, data + static_cast<size_t>(total));
    }
    return Tensor(name, id, DType::U8, shape, QuantScheme::NONE, 0, 0,
                  static_cast<uint32_t>(kTensorDefaultAlignment), std::move(bytes));
}

Tensor Tensor::make_quantized(const std::string& name, uint32_t id,
                              const Shape& shape, const float* data,
                              QuantScheme scheme, uint32_t axis,
                              bool f16_scales) {
    if (!scheme_is_quantized(scheme)) {
        throw std::invalid_argument("Tensor::make_quantized: scheme is not quantized");
    }
    QuantizeResult result = quantize_tensor(data, shape, scheme, axis);
    const DType dtype = scheme_storage_dtype(scheme);
    std::vector<uint8_t> scales =
        f16_scales ? encode_scales_f16(result.params.scales)
                   : encode_scales_f32(result.params.scales);
    std::vector<uint8_t> zero_points;
    if (scheme_is_asymmetric(scheme)) {
        zero_points.reserve(result.params.zero_points.size());
        for (int8_t z : result.params.zero_points) {
            zero_points.push_back(static_cast<uint8_t>(static_cast<int>(z) & 0xFF));
        }
    }
    const uint32_t flags = f16_scales ? static_cast<uint32_t>(kTensorFlagF16Scales) : 0u;
    const uint32_t quant_axis =
        scheme_is_per_channel(scheme) ? axis : 0u;
    return Tensor(name, id, dtype, shape, scheme, quant_axis, flags,
                  static_cast<uint32_t>(kTensorDefaultAlignment),
                  std::move(result.data), std::move(scales), std::move(zero_points));
}

TensorBlock Tensor::descriptor() const {
    TensorBlock block;
    block.id = id_;
    block.name = name_;
    block.dtype = dtype_;
    block.shape = shape_;
    block.scheme = scheme_;
    block.quant_axis = quant_axis_;
    block.flags = flags_;
    block.alignment = alignment_;
    TensorPayloadLayout layout;
    std::string error;
    if (!compute_tensor_payload_layout(block, layout, &error)) {
        throw std::logic_error("Tensor::descriptor: " + error);
    }
    block.data_size = layout.data_size;
    block.scales_size = layout.scales_size;
    block.zero_points_size = layout.zero_points_size;
    block.data_crc32c = data_crc32c_;
    return block;
}

std::vector<float> Tensor::dequantize_to_f32() const {
    TensorBlock block = descriptor();
    TensorPayloadLayout layout;
    std::string error;
    if (!compute_tensor_payload_layout(block, layout, &error)) {
        throw std::logic_error("Tensor::dequantize_to_f32: " + error);
    }
    if (layout.numel > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        throw std::overflow_error("Tensor::dequantize_to_f32: too large");
    }
    std::vector<float> out(static_cast<size_t>(layout.numel), 0.0f);
    if (layout.numel == 0) return out;

    if (scheme_ == QuantScheme::NONE) {
        for (uint64_t i = 0; i < layout.numel; ++i) {
            out[static_cast<size_t>(i)] =
                raw_value_at(dtype_, data_.data(), shape_, i);
        }
        return out;
    }

    std::vector<float> scales =
        (flags_ & kTensorFlagF16Scales)
            ? decode_scales_f16(scales_.data(), static_cast<size_t>(layout.param_count))
            : decode_scales_f32(scales_.data(), static_cast<size_t>(layout.param_count));
    std::vector<int32_t> zero_points;
    const bool asym = scheme_is_asymmetric(scheme_);
    if (asym) {
        zero_points.resize(static_cast<size_t>(layout.param_count));
        for (size_t c = 0; c < zero_points.size(); ++c) {
            zero_points[c] = load_i8(zero_points_.data() + c);
        }
    }
    const bool int4 = scheme_is_int4(scheme_);
    const bool per_channel = scheme_is_per_channel(scheme_);
    uint64_t inner = 1;
    uint64_t axis_dim = 1;
    if (per_channel) {
        axis_dim = shape_.dim(quant_axis_);
        inner = product_range(shape_, static_cast<size_t>(quant_axis_) + 1, shape_.rank());
    }
    const uint64_t row_elements = shape_row_elements(shape_);
    const uint64_t row_stride = int4 ? int4_packed_row_bytes(row_elements) : 0;

    for (uint64_t i = 0; i < layout.numel; ++i) {
        uint64_t channel = 0;
        if (per_channel) channel = (i / inner) % axis_dim;
        int32_t q = 0;
        if (int4) {
            const uint64_t row = i / row_elements;
            const uint64_t col = i % row_elements;
            const uint8_t byte = data_[static_cast<size_t>(row * row_stride + col / 2)];
            const uint8_t nib = static_cast<uint8_t>((col & 1u) == 0 ? (byte & 0x0Fu) : (byte >> 4));
            q = static_cast<int32_t>(sign_extend_int4(nib));
        } else {
            q = load_i8(data_.data() + static_cast<size_t>(i));
        }
        const int32_t zp = asym ? zero_points[static_cast<size_t>(channel)] : 0;
        const double x = (static_cast<double>(q) - static_cast<double>(zp)) *
                         static_cast<double>(scales[static_cast<size_t>(channel)]);
        out[static_cast<size_t>(i)] = static_cast<float>(x);
    }
    return out;
}

}  // namespace qbin::tensors
