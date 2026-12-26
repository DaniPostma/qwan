#pragma once

// Self-contained tensor view helpers for the QWAN runtime ops module.
// C++17 standard library only. No allocation is owned by views; callers own
// the underlying f32 buffers.

#include <array>
#include <cstddef>
#include <cstdint>
#include <initializer_list>

namespace qwan {
namespace ops {

enum class Status : int {
    Ok = 0,
    InvalidArgument,
    ShapeMismatch,
    SizeMismatch,
    OutOfRange,
    Overflow,
    Unsupported,
};

inline const char* status_message(Status s) {
    switch (s) {
        case Status::Ok: return "ok";
        case Status::InvalidArgument: return "invalid argument";
        case Status::ShapeMismatch: return "shape mismatch";
        case Status::SizeMismatch: return "size mismatch";
        case Status::OutOfRange: return "out of range";
        case Status::Overflow: return "overflow";
        case Status::Unsupported: return "unsupported";
    }
    return "unknown status";
}

struct Shape {
    static constexpr int kMaxRank = 8;
    std::array<std::size_t, static_cast<std::size_t>(kMaxRank)> dims{};
    int rank = 0;

    Shape() = default;

    Shape(std::initializer_list<std::size_t> list) {
        rank = 0;
        for (std::size_t d : list) {
            if (rank >= kMaxRank) break;
            dims[static_cast<std::size_t>(rank++)] = d;
        }
    }

    explicit Shape(std::size_t n) {
        dims.fill(0);
        dims[0] = n;
        rank = 1;
    }

    static Shape scalar() {
        Shape s;
        s.rank = 0;
        return s;
    }

    bool valid() const {
        return rank >= 0 && rank <= kMaxRank;
    }

    std::size_t numel() const {
        if (!valid()) return 0;
        if (rank == 0) return 1;
        std::size_t n = 1;
        for (int i = 0; i < rank; ++i) {
            n *= dims[static_cast<std::size_t>(i)];
        }
        return n;
    }

    std::size_t operator[](int i) const {
        return dims[static_cast<std::size_t>(i)];
    }

    std::size_t& operator[](int i) {
        return dims[static_cast<std::size_t>(i)];
    }
};

inline bool operator==(const Shape& a, const Shape& b) {
    if (a.rank != b.rank) return false;
    for (int i = 0; i < a.rank; ++i) {
        if (a.dims[static_cast<std::size_t>(i)] !=
            b.dims[static_cast<std::size_t>(i)]) {
            return false;
        }
    }
    return true;
}

inline bool operator!=(const Shape& a, const Shape& b) {
    return !(a == b);
}

struct TensorView {
    const float* data = nullptr;
    Shape shape{};

    TensorView() = default;
    TensorView(const float* d, const Shape& s) : data(d), shape(s) {}
    TensorView(const float* d, std::size_t n) : data(d), shape(n) {}
    TensorView(const float* d, std::initializer_list<std::size_t> s)
        : data(d), shape(s) {}

    std::size_t numel() const { return shape.numel(); }
    int rank() const { return shape.rank; }
    const float* ptr() const { return data; }
};

struct MutableTensorView {
    float* data = nullptr;
    Shape shape{};

    MutableTensorView() = default;
    MutableTensorView(float* d, const Shape& s) : data(d), shape(s) {}
    MutableTensorView(float* d, std::size_t n) : data(d), shape(n) {}
    MutableTensorView(float* d, std::initializer_list<std::size_t> s)
        : data(d), shape(s) {}

    std::size_t numel() const { return shape.numel(); }
    int rank() const { return shape.rank; }
    float* ptr() const { return data; }
    TensorView view() const { return TensorView(data, shape); }
};

inline Status validate_view(TensorView v) {
    if (!v.shape.valid()) return Status::InvalidArgument;
    if (v.numel() > 0 && v.data == nullptr) return Status::InvalidArgument;
    return Status::Ok;
}

inline Status validate_view(MutableTensorView v) {
    if (!v.shape.valid()) return Status::InvalidArgument;
    if (v.numel() > 0 && v.data == nullptr) return Status::InvalidArgument;
    return Status::Ok;
}

inline Status require_same_shape(TensorView a, TensorView b) {
    if (a.shape != b.shape) return Status::ShapeMismatch;
    return Status::Ok;
}

inline Status require_equal_numel(TensorView a, TensorView b) {
    if (a.numel() != b.numel()) return Status::SizeMismatch;
    return Status::Ok;
}

// Normalize a possibly negative axis into [0, rank). Scalar (rank 0) has no
// valid axis and yields InvalidArgument.
inline Status normalize_axis(const Shape& s, int axis, int& out) {
    if (!s.valid() || s.rank <= 0) return Status::InvalidArgument;
    if (axis < 0) axis += s.rank;
    if (axis < 0 || axis >= s.rank) return Status::OutOfRange;
    out = axis;
    return Status::Ok;
}

// NumPy-style right-aligned broadcasting of two shapes.
inline Status broadcast_shapes(const Shape& a, const Shape& b, Shape& out) {
    if (!a.valid() || !b.valid()) return Status::InvalidArgument;
    const int rank = a.rank > b.rank ? a.rank : b.rank;
    if (rank > Shape::kMaxRank) return Status::InvalidArgument;
    Shape r;
    r.rank = rank;
    for (int i = 0; i < rank; ++i) {
        const int ia = i - (rank - a.rank);
        const int ib = i - (rank - b.rank);
        const std::size_t da = ia >= 0 ? a.dims[static_cast<std::size_t>(ia)] : 1;
        const std::size_t db = ib >= 0 ? b.dims[static_cast<std::size_t>(ib)] : 1;
        if (da == db) {
            r.dims[static_cast<std::size_t>(i)] = da;
        } else if (da == 1) {
            r.dims[static_cast<std::size_t>(i)] = db;
        } else if (db == 1) {
            r.dims[static_cast<std::size_t>(i)] = da;
        } else {
            return Status::ShapeMismatch;
        }
    }
    out = r;
    return Status::Ok;
}

// Compute the element stride of `in` along each dimension of `out`, where
// `in` is broadcastable to `out` (right aligned, size-1 dims have stride 0).
inline Status broadcast_strides(
    const Shape& in, const Shape& out,
    std::array<std::size_t, static_cast<std::size_t>(Shape::kMaxRank)>& strides) {
    if (!in.valid() || !out.valid()) return Status::InvalidArgument;
    if (in.rank > out.rank) return Status::ShapeMismatch;
    strides.fill(0);
    const int offset = out.rank - in.rank;
    for (int i = 0; i < out.rank; ++i) {
        const std::size_t od = out.dims[static_cast<std::size_t>(i)];
        const int ii = i - offset;
        if (ii < 0) {
            strides[static_cast<std::size_t>(i)] = 0;
            continue;
        }
        const std::size_t id = in.dims[static_cast<std::size_t>(ii)];
        if (id == od) {
            if (id == 1) {
                strides[static_cast<std::size_t>(i)] = 0;
            } else {
                std::size_t stride = 1;
                for (int j = ii + 1; j < in.rank; ++j) {
                    stride *= in.dims[static_cast<std::size_t>(j)];
                }
                strides[static_cast<std::size_t>(i)] = stride;
            }
        } else if (id == 1) {
            strides[static_cast<std::size_t>(i)] = 0;
        } else {
            return Status::ShapeMismatch;
        }
    }
    return Status::Ok;
}

// Convert a flat index in `out` to an element offset in an input described by
// broadcast_strides(in, out).
inline std::size_t broadcast_offset(
    std::size_t flat, const Shape& out,
    const std::array<std::size_t, static_cast<std::size_t>(Shape::kMaxRank)>& strides) {
    std::size_t off = 0;
    for (int i = out.rank - 1; i >= 0; --i) {
        const std::size_t d = out.dims[static_cast<std::size_t>(i)];
        const std::size_t idx = flat % d;
        flat /= d;
        off += idx * strides[static_cast<std::size_t>(i)];
    }
    return off;
}

inline std::size_t shape_prefix_numel(const Shape& s, int end) {
    // Product of dimensions [0, end).
    if (end <= 0) return 1;
    if (end > s.rank) end = s.rank;
    std::size_t n = 1;
    for (int i = 0; i < end; ++i) {
        n *= s.dims[static_cast<std::size_t>(i)];
    }
    return n;
}

inline std::size_t shape_suffix_numel(const Shape& s, int begin) {
    // Product of dimensions [begin, rank).
    if (begin >= s.rank) return 1;
    if (begin < 0) begin = 0;
    std::size_t n = 1;
    for (int i = begin; i < s.rank; ++i) {
        n *= s.dims[static_cast<std::size_t>(i)];
    }
    return n;
}

}  // namespace ops
}  // namespace qwan
