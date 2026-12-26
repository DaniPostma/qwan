// QWAN runtime dense kernels: shared tensor view types and helpers.
// C++17 standard library only. No external dependencies.
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>
#include <string>
#include <utility>
#include <vector>

namespace qwan {
namespace dense {

// ---------------------------------------------------------------------------
// Status
// ---------------------------------------------------------------------------

enum class StatusCode : uint8_t {
    Ok = 0,
    InvalidArgument,
    ShapeMismatch,
    DTypeMismatch,
    OutOfBounds,
    NotImplemented,
};

struct Status {
    StatusCode code = StatusCode::Ok;
    std::string message;

    bool ok() const { return code == StatusCode::Ok; }
    explicit operator bool() const { return ok(); }

    static Status success() { return Status{}; }
    static Status error(StatusCode c, std::string msg) {
        Status s;
        s.code = c;
        s.message = std::move(msg);
        return s;
    }
};

// ---------------------------------------------------------------------------
// Shape / stride helpers
// ---------------------------------------------------------------------------

using Shape = std::vector<int64_t>;
using Strides = std::vector<int64_t>;

inline int64_t numel(const Shape& shape) {
    int64_t n = 1;
    for (int64_t d : shape) {
        if (d < 0) return 0;
        if (d == 0) return 0;
        if (n > std::numeric_limits<int64_t>::max() / d) return 0;
        n *= d;
    }
    return n;
}

inline bool checked_numel(const Shape& shape, int64_t& out) {
    int64_t n = 1;
    for (int64_t d : shape) {
        if (d < 0) return false;
        if (d == 0) {
            out = 0;
            return true;
        }
        if (n > std::numeric_limits<int64_t>::max() / d) return false;
        n *= d;
    }
    out = n;
    return true;
}

inline Shape compute_strides(const Shape& shape) {
    Strides s(shape.size(), 1);
    int64_t running = 1;
    for (size_t i = shape.size(); i-- > 0;) {
        s[i] = running;
        running *= (shape[i] > 0 ? shape[i] : 1);
    }
    return s;
}

inline bool is_contiguous_shape(const Shape& shape, const Strides& strides) {
    if (shape.size() != strides.size()) return false;
    int64_t expected = 1;
    for (size_t i = shape.size(); i-- > 0;) {
        if (shape[i] == 0) continue;
        if (shape[i] != 1 && strides[i] != expected) return false;
        expected *= shape[i];
    }
    return true;
}

inline int64_t unravel_offset(int64_t flat, const Shape& shape, const Strides& strides) {
    int64_t offset = 0;
    for (size_t d = shape.size(); d-- > 0;) {
        if (shape[d] <= 0) continue;
        int64_t idx = flat % shape[d];
        flat /= shape[d];
        offset += idx * strides[d];
    }
    return offset;
}

inline Strides expand_strides(const Strides& strides, const Shape& from_shape,
                              const Shape& to_shape) {
    Strides out(to_shape.size(), 0);
    const size_t rank = to_shape.size();
    const size_t offset = rank - from_shape.size();
    for (size_t i = 0; i < from_shape.size(); ++i) {
        const size_t ti = i + offset;
        if (from_shape[i] == 1 && to_shape[ti] != 1) {
            out[ti] = 0;
        } else {
            out[ti] = strides[i];
        }
    }
    return out;
}

inline Status broadcast_shapes(const Shape& a, const Shape& b, Shape& out) {
    const size_t rank = a.size() > b.size() ? a.size() : b.size();
    out.assign(rank, 1);
    for (size_t i = 0; i < rank; ++i) {
        const size_t shift_a = rank - a.size();
        const size_t shift_b = rank - b.size();
        const int64_t da = i >= shift_a ? a[i - shift_a] : 1;
        const int64_t db = i >= shift_b ? b[i - shift_b] : 1;
        if (da < 0 || db < 0) {
            return Status::error(StatusCode::InvalidArgument,
                                 "broadcast_shapes: negative dimension");
        }
        if (da == db) {
            out[i] = da;
        } else if (da == 1) {
            out[i] = db;
        } else if (db == 1) {
            out[i] = da;
        } else {
            return Status::error(StatusCode::ShapeMismatch,
                                 "broadcast_shapes: incompatible dimensions");
        }
    }
    return Status::success();
}

// ---------------------------------------------------------------------------
// DType
// ---------------------------------------------------------------------------

enum class DType : uint8_t {
    F32 = 0,
    I32,
    I64,
    I8,
    U8,
    I4, // bit-packed; used only by quantized table descriptors, not byte views
};

inline size_t dtype_size(DType dt) {
    switch (dt) {
        case DType::F32: return 4;
        case DType::I32: return 4;
        case DType::I64: return 8;
        case DType::I8: return 1;
        case DType::U8: return 1;
        case DType::I4: return 1; // byte-addressed packed storage; 2 values/byte
    }
    return 0;
}

inline const char* dtype_name(DType dt) {
    switch (dt) {
        case DType::F32: return "f32";
        case DType::I32: return "i32";
        case DType::I64: return "i64";
        case DType::I8: return "i8";
        case DType::U8: return "u8";
        case DType::I4: return "i4";
    }
    return "unknown";
}

// Signed 4-bit packing helpers: low nibble holds element 0, high nibble
// holds element 1. Values are two's-complement in [-8, 7].
inline int8_t unpack_signed_int4(uint8_t byte, int element_in_byte) {
    const uint8_t nib = element_in_byte ? uint8_t(byte >> 4) : uint8_t(byte & 0x0F);
    return nib >= 8 ? int8_t(int(nib) - 16) : int8_t(nib);
}

inline uint8_t pack_signed_int4_pair(int8_t low, int8_t high) {
    const uint8_t lo = uint8_t(low) & 0x0F;
    const uint8_t hi = uint8_t(high) & 0x0F;
    return uint8_t(lo | (hi << 4));
}

// ---------------------------------------------------------------------------
// Tensor views (non-owning)
// ---------------------------------------------------------------------------

struct TensorView {
    void* data = nullptr;
    DType dtype = DType::F32;
    Shape shape;
    Strides strides;

    TensorView() = default;

    template <typename T>
    T* data_as() const {
        return static_cast<T*>(data);
    }

    int64_t rank() const { return static_cast<int64_t>(shape.size()); }
    int64_t size(int64_t dim) const {
        const int64_t r = rank();
        if (dim < 0) dim += r;
        return (dim >= 0 && dim < r) ? shape[static_cast<size_t>(dim)] : 0;
    }
    int64_t stride(int64_t dim) const {
        const int64_t r = rank();
        if (dim < 0) dim += r;
        return (dim >= 0 && dim < r) ? strides[static_cast<size_t>(dim)] : 0;
    }
    bool empty() const { return numel(shape) == 0; }
};

struct ConstTensorView {
    const void* data = nullptr;
    DType dtype = DType::F32;
    Shape shape;
    Strides strides;

    ConstTensorView() = default;

    template <typename T>
    const T* data_as() const {
        return static_cast<const T*>(data);
    }

    int64_t rank() const { return static_cast<int64_t>(shape.size()); }
    int64_t size(int64_t dim) const {
        const int64_t r = rank();
        if (dim < 0) dim += r;
        return (dim >= 0 && dim < r) ? shape[static_cast<size_t>(dim)] : 0;
    }
    int64_t stride(int64_t dim) const {
        const int64_t r = rank();
        if (dim < 0) dim += r;
        return (dim >= 0 && dim < r) ? strides[static_cast<size_t>(dim)] : 0;
    }
    bool empty() const { return numel(shape) == 0; }
};

inline TensorView make_view(void* data, DType dtype, Shape shape, Strides strides) {
    TensorView v;
    v.data = data;
    v.dtype = dtype;
    v.shape = std::move(shape);
    v.strides = std::move(strides);
    return v;
}

inline TensorView make_view(void* data, DType dtype, const Shape& shape) {
    return make_view(data, dtype, shape, compute_strides(shape));
}

inline ConstTensorView make_view(const void* data, DType dtype, Shape shape,
                                 Strides strides) {
    ConstTensorView v;
    v.data = data;
    v.dtype = dtype;
    v.shape = std::move(shape);
    v.strides = std::move(strides);
    return v;
}

inline ConstTensorView make_view(const void* data, DType dtype, const Shape& shape) {
    return make_view(data, dtype, shape, compute_strides(shape));
}

inline TensorView make_f32_view(float* data, const Shape& shape) {
    return make_view(data, DType::F32, shape);
}

inline TensorView make_f32_view(float* data, const Shape& shape, const Strides& strides) {
    return make_view(data, DType::F32, shape, strides);
}

inline ConstTensorView make_f32_view(const float* data, const Shape& shape) {
    return make_view(static_cast<const void*>(data), DType::F32, shape);
}

inline ConstTensorView make_f32_view(const float* data, const Shape& shape,
                                     const Strides& strides) {
    return make_view(static_cast<const void*>(data), DType::F32, shape, strides);
}

inline bool is_contiguous(const TensorView& v) {
    return is_contiguous_shape(v.shape, v.strides);
}

inline bool is_contiguous(const ConstTensorView& v) {
    return is_contiguous_shape(v.shape, v.strides);
}

inline Status check_view(const ConstTensorView& v, const char* name) {
    if (v.shape.size() != v.strides.size()) {
        return Status::error(StatusCode::InvalidArgument,
                             std::string(name) + ": shape/stride rank mismatch");
    }
    for (int64_t d : v.shape) {
        if (d < 0) {
            return Status::error(StatusCode::InvalidArgument,
                                 std::string(name) + ": negative dimension");
        }
    }
    for (int64_t s : v.strides) {
        if (s < 0) {
            return Status::error(StatusCode::InvalidArgument,
                                 std::string(name) + ": negative stride is not supported");
        }
    }
    if (numel(v.shape) > 0 && v.data == nullptr) {
        return Status::error(StatusCode::InvalidArgument,
                             std::string(name) + ": null data pointer");
    }
    return Status::success();
}

inline Status check_view(const TensorView& v, const char* name) {
    return check_view(ConstTensorView{v.data, v.dtype, v.shape, v.strides}, name);
}

inline Status require_f32(const ConstTensorView& v, const char* name) {
    if (v.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             std::string(name) + ": expected f32, got " +
                                 dtype_name(v.dtype));
    }
    return Status::success();
}

// Copy helpers for f32 views with arbitrary strides.
inline void copy_strided_to_contiguous_f32(const ConstTensorView& src, float* dst) {
    const int64_t n = numel(src.shape);
    const float* sp = src.data_as<float>();
    for (int64_t i = 0; i < n; ++i) {
        dst[i] = sp[unravel_offset(i, src.shape, src.strides)];
    }
}

inline void copy_contiguous_to_strided_f32(const float* src, const TensorView& dst) {
    const int64_t n = numel(dst.shape);
    float* dp = dst.data_as<float>();
    for (int64_t i = 0; i < n; ++i) {
        dp[unravel_offset(i, dst.shape, dst.strides)] = src[i];
    }
}

inline int64_t flat_offset(const Shape& shape, const Strides& strides,
                           const std::vector<int64_t>& indices) {
    int64_t off = 0;
    for (size_t i = 0; i < shape.size(); ++i) {
        off += indices[i] * strides[i];
    }
    return off;
}

}  // namespace dense
}  // namespace qwan
