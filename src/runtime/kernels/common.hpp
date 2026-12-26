// QWAN runtime kernels: common types and small utilities.
// C++17 standard library only. No external dependencies.
#pragma once

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <new>
#include <string>
#include <utility>
#include <vector>

namespace qwan {
namespace kernels {

enum class StatusCode : uint8_t {
    Ok = 0,
    InvalidArgument,
    OutOfBounds,
    ShapeMismatch,
    Unsupported,
    RuntimeError,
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

inline bool checked_mul(int64_t a, int64_t b, int64_t& out) {
    if (a < 0 || b < 0) return false;
    if (a != 0 && b > std::numeric_limits<int64_t>::max() / a) return false;
    out = a * b;
    return true;
}

inline bool checked_add(int64_t a, int64_t b, int64_t& out) {
    if (a > std::numeric_limits<int64_t>::max() - b) return false;
    if (a < std::numeric_limits<int64_t>::min() - b) return false;
    out = a + b;
    return true;
}

inline uint64_t align_up_u64(uint64_t value, uint64_t alignment) {
    if (alignment == 0) return value;
    const uint64_t rem = value % alignment;
    return rem == 0 ? value : value + (alignment - rem);
}

inline size_t align_up_size(size_t value, size_t alignment) {
    if (alignment == 0) return value;
    return static_cast<size_t>(align_up_u64(value, alignment));
}

inline bool is_power_of_two(uint64_t v) {
    return v != 0 && (v & (v - 1)) == 0;
}

// Activation kinds shared by fused linear, norm and metadata layers.
enum class ActivationKind : uint8_t {
    None = 0,
    Relu = 1,
    Gelu = 2,
    Silu = 3,
    Tanh = 4,
    Sigmoid = 5,
};

inline float activation_scalar(ActivationKind kind, float x) {
    switch (kind) {
        case ActivationKind::None:
            return x;
        case ActivationKind::Relu:
            return x > 0.0f ? x : 0.0f;
        case ActivationKind::Gelu: {
            // Exact GELU: 0.5 * x * (1 + erf(x / sqrt(2))).
            const float kInvSqrt2 = 0.70710678118654752440f;
            return 0.5f * x * (1.0f + std::erf(x * kInvSqrt2));
        }
        case ActivationKind::Silu: {
            const float s = 1.0f / (1.0f + std::exp(-x));
            return x * s;
        }
        case ActivationKind::Tanh:
            return std::tanh(x);
        case ActivationKind::Sigmoid:
            return 1.0f / (1.0f + std::exp(-x));
    }
    return x;
}

// First derivative of activation d(out)/dx evaluated at pre-activation `x`.
inline float activation_grad_scalar(ActivationKind kind, float x) {
    switch (kind) {
        case ActivationKind::None:
            return 1.0f;
        case ActivationKind::Relu:
            return x > 0.0f ? 1.0f : 0.0f;
        case ActivationKind::Gelu: {
            const float kInvSqrt2 = 0.70710678118654752440f;
            const float cdf = 0.5f * (1.0f + std::erf(x * kInvSqrt2));
            const float pdf = 0.39894228040143267794f *
                              std::exp(-0.5f * x * x);
            return cdf + x * pdf;
        }
        case ActivationKind::Silu: {
            const float s = 1.0f / (1.0f + std::exp(-x));
            return s + x * s * (1.0f - s);
        }
        case ActivationKind::Tanh: {
            const float t = std::tanh(x);
            return 1.0f - t * t;
        }
        case ActivationKind::Sigmoid: {
            const float s = 1.0f / (1.0f + std::exp(-x));
            return s * (1.0f - s);
        }
    }
    return 1.0f;
}

enum class ElementType : uint8_t {
    F32 = 0,
    F16 = 1,
    I8 = 2,
    I4 = 3,
};

inline size_t element_type_bytes(ElementType t) {
    switch (t) {
        case ElementType::F32:
            return 4;
        case ElementType::F16:
            return 2;
        case ElementType::I8:
            return 1;
        case ElementType::I4:
            return 0;  // sub-byte; use element_type_bits
    }
    return 0;
}

inline size_t element_type_bits(ElementType t) {
    switch (t) {
        case ElementType::F32:
            return 32;
        case ElementType::F16:
            return 16;
        case ElementType::I8:
            return 8;
        case ElementType::I4:
            return 4;
    }
    return 0;
}

// 64-byte aligned owning byte buffer. Used for cache-friendly workspaces and
// offload staging. Allocation is new[] with explicit alignment in C++17.
class AlignedBuffer {
public:
    AlignedBuffer() = default;
    ~AlignedBuffer() { reset(); }

    AlignedBuffer(const AlignedBuffer&) = delete;
    AlignedBuffer& operator=(const AlignedBuffer&) = delete;

    AlignedBuffer(AlignedBuffer&& other) noexcept
        : data_(other.data_), size_(other.size_), alignment_(other.alignment_) {
        other.data_ = nullptr;
        other.size_ = 0;
    }

    AlignedBuffer& operator=(AlignedBuffer&& other) noexcept {
        if (this != &other) {
            reset();
            data_ = other.data_;
            size_ = other.size_;
            alignment_ = other.alignment_;
            other.data_ = nullptr;
            other.size_ = 0;
        }
        return *this;
    }

    Status allocate(size_t bytes, size_t alignment = 64) {
        reset();
        if (alignment == 0 || !is_power_of_two(alignment) || alignment < alignof(void*)) {
            return Status::error(StatusCode::InvalidArgument,
                                 "alignment must be a power of two >= sizeof(void*)");
        }
        if (bytes == 0) bytes = 1;
        // new[] with explicit alignment is C++17; guard old libstdc++ by
        // over-allocating when the compiler does not provide aligned new.
#if defined(__cpp_aligned_new)
        data_ = static_cast<uint8_t*>(::operator new(bytes, std::align_val_t(alignment)));
#else
        void* raw = ::operator new(bytes + alignment - 1 + sizeof(void*));
        uintptr_t base = reinterpret_cast<uintptr_t>(raw) + sizeof(void*);
        uintptr_t aligned = (base + alignment - 1) & ~(uintptr_t(alignment) - 1);
        reinterpret_cast<void**>(aligned)[-1] = raw;
        data_ = reinterpret_cast<uint8_t*>(aligned);
        alignment_ = alignment | 0x8000000000000000ull;
        size_ = bytes;
        return Status::success();
#endif
        size_ = bytes;
        alignment_ = alignment;
        return Status::success();
    }

    void reset() {
        if (!data_) return;
#if defined(__cpp_aligned_new)
        ::operator delete(data_, std::align_val_t(alignment_));
#else
        if (alignment_ & 0x8000000000000000ull) {
            void* raw = reinterpret_cast<void**>(data_)[-1];
            ::operator delete(raw);
        } else {
            ::operator delete(data_);
        }
#endif
        data_ = nullptr;
        size_ = 0;
        alignment_ = 0;
    }

    uint8_t* data() { return data_; }
    const uint8_t* data() const { return data_; }
    size_t size() const { return size_; }
    bool empty() const { return data_ == nullptr || size_ == 0; }

    float* as_f32() { return reinterpret_cast<float*>(data_); }
    const float* as_f32() const { return reinterpret_cast<const float*>(data_); }

private:
    uint8_t* data_ = nullptr;
    size_t size_ = 0;
    size_t alignment_ = 0;
};

}  // namespace kernels
}  // namespace qwan
