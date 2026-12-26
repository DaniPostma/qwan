#pragma once

// QWAN tensor store - element types and shapes.
//
// Self-contained module (does not depend on include/qbin/) so it can be built
// before the public format headers land. All symbols live in namespace
// qbin::tensors.

#include <array>
#include <cstddef>
#include <cstdint>
#include <initializer_list>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace qbin::tensors {

constexpr uint8_t kMaxRank = 8;

enum class DType : uint8_t {
    F32 = 0,
    F16 = 1,
    I8 = 2,
    U8 = 3,
    I4 = 4,
    U4 = 5,
};

inline const char* dtype_name(DType dtype) noexcept {
    switch (dtype) {
        case DType::F32: return "f32";
        case DType::F16: return "f16";
        case DType::I8: return "i8";
        case DType::U8: return "u8";
        case DType::I4: return "i4";
        case DType::U4: return "u4";
    }
    return "unknown";
}

inline std::optional<DType> parse_dtype(std::string_view text) noexcept {
    if (text == "f32" || text == "F32" || text == "float32") return DType::F32;
    if (text == "f16" || text == "F16" || text == "float16" || text == "fp16") {
        return DType::F16;
    }
    if (text == "i8" || text == "I8" || text == "int8") return DType::I8;
    if (text == "u8" || text == "U8" || text == "uint8") return DType::U8;
    if (text == "i4" || text == "I4" || text == "int4") return DType::I4;
    if (text == "u4" || text == "U4" || text == "uint4") return DType::U4;
    return std::nullopt;
}

// Bit width of one logical element. Four-bit types are sub-byte and packed
// two elements per byte (see quant.hpp / tensor.hpp).
inline uint32_t dtype_bits(DType dtype) noexcept {
    switch (dtype) {
        case DType::F32: return 32;
        case DType::F16: return 16;
        case DType::I8: return 8;
        case DType::U8: return 8;
        case DType::I4: return 4;
        case DType::U4: return 4;
    }
    return 0;
}

// Storage bytes per element rounded up (i4/u4 return 1). Use dtype_bits() for
// packed size calculations.
inline uint32_t dtype_size(DType dtype) noexcept {
    const uint32_t bits = dtype_bits(dtype);
    return (bits + 7u) / 8u;
}

inline bool dtype_is_float(DType dtype) noexcept {
    return dtype == DType::F32 || dtype == DType::F16;
}

inline bool dtype_is_signed(DType dtype) noexcept {
    return dtype == DType::I8 || dtype == DType::I4;
}

inline bool dtype_is_subbyte(DType dtype) noexcept {
    return dtype == DType::I4 || dtype == DType::U4;
}

// ---------------------------------------------------------------------------
// Checked arithmetic / alignment helpers (portable C++17, no builtins).
// ---------------------------------------------------------------------------

inline uint64_t checked_add_u64(uint64_t a, uint64_t b, const char* what) {
    if (b > std::numeric_limits<uint64_t>::max() - a) {
        throw std::overflow_error(std::string(what ? what : "u64 add") + ": overflow");
    }
    return a + b;
}

inline uint64_t checked_mul_u64(uint64_t a, uint64_t b, const char* what) {
    if (a != 0 && b > std::numeric_limits<uint64_t>::max() / a) {
        throw std::overflow_error(std::string(what ? what : "u64 mul") + ": overflow");
    }
    return a * b;
}

inline bool is_power_of_two_u64(uint64_t v) noexcept {
    return v != 0 && (v & (v - 1)) == 0;
}

inline uint64_t align_up_u64(uint64_t value, uint64_t alignment) {
    if (!is_power_of_two_u64(alignment)) {
        throw std::invalid_argument("alignment must be a nonzero power of two");
    }
    const uint64_t mask = alignment - 1;
    if (value > std::numeric_limits<uint64_t>::max() - mask) {
        throw std::overflow_error("align_up: overflow");
    }
    return (value + mask) & ~mask;
}

inline uint64_t align_up_checked(uint64_t value, uint64_t alignment, const char* what) {
    if (!is_power_of_two_u64(alignment)) {
        throw std::invalid_argument(std::string(what ? what : "align") +
                                    ": alignment must be a nonzero power of two");
    }
    return align_up_u64(value, alignment);
}

// ---------------------------------------------------------------------------
// Shape: up to 8 dimensions, row-major strides, checked products.
// ---------------------------------------------------------------------------

class Shape {
public:
    Shape() = default;

    explicit Shape(std::initializer_list<uint64_t> dims) {
        if (dims.size() > kMaxRank) {
            throw std::invalid_argument("Shape: rank exceeds 8");
        }
        rank_ = static_cast<uint8_t>(dims.size());
        size_t i = 0;
        for (uint64_t d : dims) dims_[i++] = d;
    }

    Shape(const uint64_t* dims, size_t count) {
        if (!dims && count != 0) {
            throw std::invalid_argument("Shape: null dims pointer");
        }
        if (count > kMaxRank) {
            throw std::invalid_argument("Shape: rank exceeds 8");
        }
        rank_ = static_cast<uint8_t>(count);
        for (size_t i = 0; i < count; ++i) dims_[i] = dims[i];
    }

    static Shape from_dims(const std::vector<uint64_t>& dims) {
        if (dims.size() > kMaxRank) {
            throw std::invalid_argument("Shape: rank exceeds 8");
        }
        return Shape(dims.data(), dims.size());
    }

    static Shape scalar() { return Shape(); }

    uint8_t rank() const noexcept { return rank_; }

    const std::array<uint64_t, kMaxRank>& dims() const noexcept { return dims_; }

    uint64_t dim(size_t axis) const {
        if (axis >= rank_) throw std::out_of_range("Shape::dim: axis out of range");
        return dims_[axis];
    }

    uint64_t operator[](size_t axis) const { return dim(axis); }

    bool is_scalar() const noexcept { return rank_ == 0; }

    // Total element count with overflow checks. An empty dimension yields 0;
    // a scalar (rank 0) has 1 element.
    uint64_t numel() const {
        uint64_t total = 1;
        for (uint8_t i = 0; i < rank_; ++i) {
            total = checked_mul_u64(total, dims_[i], "Shape::numel");
        }
        return total;
    }

    // Row-major (C-order) strides. Entries beyond rank are zero. Throws on
    // overflow. Note that if an inner dimension is 0, inner strides are 0.
    std::array<uint64_t, kMaxRank> strides() const {
        std::array<uint64_t, kMaxRank> out{};
        if (rank_ == 0) return out;
        out[rank_ - 1] = 1;
        for (size_t i = rank_; i-- > 1;) {
            out[i - 1] = checked_mul_u64(out[i], dims_[i], "Shape::strides");
        }
        return out;
    }

    uint64_t stride(size_t axis) const {
        if (axis >= rank_) throw std::out_of_range("Shape::stride: axis out of range");
        uint64_t stride = 1;
        for (size_t i = axis + 1; i < rank_; ++i) {
            stride = checked_mul_u64(stride, dims_[i], "Shape::stride");
        }
        return stride;
    }

    bool empty() const {
        return numel() == 0;
    }

    bool operator==(const Shape& other) const noexcept {
        if (rank_ != other.rank_) return false;
        for (uint8_t i = 0; i < rank_; ++i) {
            if (dims_[i] != other.dims_[i]) return false;
        }
        return true;
    }

    bool operator!=(const Shape& other) const noexcept { return !(*this == other); }

private:
    uint8_t rank_ = 0;
    std::array<uint64_t, kMaxRank> dims_{};
};

// Packed four-bit geometry. Nibble order: low nibble is the even logical
// element, high nibble is the odd logical element. "Rows" are slices of the
// innermost dimension (rank == 0 is treated as one row of one element); each
// row starts at a 4-byte aligned stride and padding bytes are zero.
constexpr uint64_t kInt4RowStrideAlignment = 4;

inline uint64_t int4_packed_row_bytes(uint64_t row_elements) {
    if (row_elements == 0) return 0;
    const uint64_t bytes = checked_add_u64((row_elements / 2), (row_elements % 2),
                                           "int4_packed_row_bytes");
    return align_up_u64(bytes, kInt4RowStrideAlignment);
}

inline uint64_t int4_packed_row_bytes_unpadded(uint64_t row_elements) {
    return (row_elements / 2) + (row_elements % 2);
}

inline uint64_t packed_int4_data_size(const Shape& shape) {
    const uint64_t total = shape.numel();
    if (total == 0) return 0;
    const uint64_t row_elements = (shape.rank() == 0) ? 1 : shape.dim(shape.rank() - 1);
    const uint64_t rows = checked_mul_u64(total, 1, "packed_int4_data_size");
    // rows = total / row_elements; row_elements > 0 because total > 0.
    const uint64_t row_count = rows / row_elements;
    const uint64_t stride = int4_packed_row_bytes(row_elements);
    return checked_mul_u64(row_count, stride, "packed_int4_data_size");
}

// Raw storage size in bytes for a dtype/shape without quantization.
inline uint64_t raw_dtype_data_size(DType dtype, const Shape& shape) {
    if (dtype == DType::I4 || dtype == DType::U4) {
        return packed_int4_data_size(shape);
    }
    return checked_mul_u64(shape.numel(), dtype_size(dtype), "raw_dtype_data_size");
}

}  // namespace qbin::tensors
