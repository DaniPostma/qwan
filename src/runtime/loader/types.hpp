// QWAN A14 runtime shared value types (C++17, standard library only).
#pragma once

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>
#include <string>
#include <vector>

namespace qwan {
namespace runtime {

// Read-only byte span. May point into a read-only mmap or owned buffers.
struct ByteSpan {
    const uint8_t* data = nullptr;
    uint64_t size = 0;

    bool empty() const { return size == 0; }
    const uint8_t* begin() const { return data; }
    const uint8_t* end() const { return data + size; }
    ByteSpan sub(uint64_t off, uint64_t len) const {
        if (off > size || len > size - off) return ByteSpan{};
        return ByteSpan{data + off, len};
    }
};

// On-disk codes follow docs/spec/neural-ir.md section 2.1 (1..6). Codes
// 7..11 are runtime-only extensions and are never accepted by the qbin loader.
enum class DType : uint32_t {
    Unknown = 0,
    F32 = 1,
    F16 = 2,
    I8 = 3,
    I4 = 4,
    I32 = 5,
    U8 = 6,
    BF16 = 7,
    U32 = 8,
    I64 = 9,
    U64 = 10,
    F64 = 11,
};

inline const char* dtype_name(DType dt) {
    switch (dt) {
        case DType::F32: return "f32";
        case DType::F16: return "f16";
        case DType::I8: return "i8";
        case DType::I4: return "i4";
        case DType::I32: return "i32";
        case DType::U8: return "u8";
        case DType::BF16: return "bf16";
        case DType::U32: return "u32";
        case DType::I64: return "i64";
        case DType::U64: return "u64";
        case DType::F64: return "f64";
        default: return "unknown";
    }
}

inline bool dtype_is_on_disk(DType dt) {
    return dt == DType::F32 || dt == DType::F16 || dt == DType::I8 ||
           dt == DType::I4 || dt == DType::I32 || dt == DType::U8;
}

inline bool parse_dtype(const std::string& s, DType& out) {
    if (s == "f32" || s == "float" || s == "float32") out = DType::F32;
    else if (s == "f16" || s == "float16" || s == "half") out = DType::F16;
    else if (s == "bf16" || s == "bfloat16") out = DType::BF16;
    else if (s == "i8" || s == "int8") out = DType::I8;
    else if (s == "u8" || s == "uint8") out = DType::U8;
    else if (s == "i4" || s == "int4") out = DType::I4;
    else if (s == "i32" || s == "int32") out = DType::I32;
    else if (s == "u32" || s == "uint32") out = DType::U32;
    else if (s == "i64" || s == "int64") out = DType::I64;
    else if (s == "u64" || s == "uint64") out = DType::U64;
    else if (s == "f64" || s == "double" || s == "float64") out = DType::F64;
    else return false;
    return true;
}

inline uint32_t dtype_storage_bits(DType dt) {
    switch (dt) {
        case DType::F32: case DType::I32: case DType::U32: return 32;
        case DType::F16: case DType::BF16: return 16;
        case DType::I8: case DType::U8: return 8;
        case DType::I4: return 4;
        case DType::I64: case DType::U64: case DType::F64: return 64;
        default: return 0;
    }
}

// Returns 0 for packed sub-byte dtypes (use dtype_storage_bytes instead).
inline uint32_t dtype_element_bytes(DType dt) {
    switch (dt) {
        case DType::F32: case DType::I32: case DType::U32: return 4;
        case DType::F16: case DType::BF16: return 2;
        case DType::I8: case DType::U8: return 1;
        case DType::I64: case DType::U64: case DType::F64: return 8;
        default: return 0;
    }
}

// Exact packed storage size for `numel` elements. Returns false on overflow.
inline bool dtype_storage_bytes(DType dt, uint64_t numel, uint64_t& bytes) {
    if (dt == DType::Unknown) return false;
    if (dt == DType::I4) {
        if (numel > UINT64_MAX - 1) return false;
        bytes = (numel + 1) / 2;
        return true;
    }
    uint32_t eb = dtype_element_bytes(dt);
    if (eb == 0) return false;
    if (numel > UINT64_MAX / eb) return false;
    bytes = numel * eb;
    return true;
}

inline bool dtype_is_float(DType dt) {
    return dt == DType::F32 || dt == DType::F16 || dt == DType::BF16 || dt == DType::F64;
}

inline bool dtype_is_integer(DType dt) {
    return dt == DType::I8 || dt == DType::U8 || dt == DType::I4 ||
           dt == DType::I32 || dt == DType::U32 || dt == DType::I64 || dt == DType::U64;
}

enum class QuantScheme : uint32_t {
    None = 0,
    PerTensor = 1,
    PerChannel = 2,
    PerGroup = 3,
};

inline const char* quant_scheme_name(QuantScheme s) {
    switch (s) {
        case QuantScheme::PerTensor: return "per_tensor";
        case QuantScheme::PerChannel: return "per_channel";
        case QuantScheme::PerGroup: return "per_group";
        default: return "none";
    }
}

inline bool parse_quant_scheme(const std::string& s, QuantScheme& out) {
    if (s.empty() || s == "none" || s == "f32") { out = QuantScheme::None; return true; }
    if (s == "per_tensor" || s == "tensor") { out = QuantScheme::PerTensor; return true; }
    if (s == "per_channel" || s == "channel") { out = QuantScheme::PerChannel; return true; }
    if (s == "per_group" || s == "group") { out = QuantScheme::PerGroup; return true; }
    return false;
}

struct QuantParams {
    QuantScheme scheme = QuantScheme::None;
    uint32_t axis = 0;
    uint32_t group_size = 0;
    uint32_t bits = 0;
    // Scales and zero points are stored host-endian as f32 after load. Zero
    // points carry exact signed integer values within the dtype range.
    std::vector<float> scales;
    std::vector<float> zero_points;

    bool empty() const { return scheme == QuantScheme::None && scales.empty(); }
};

// Round to nearest, ties to even. Exact for the binary double values used by
// the runtime/checkpoint helpers.
inline double round_half_even_double(double x) {
    if (!std::isfinite(x)) return x;
    if (x >= 4503599627370496.0 || x <= -4503599627370496.0) return x;
    double fl = std::floor(x);
    double frac = x - fl;
    if (frac < 0.5) return fl;
    if (frac > 0.5) return fl + 1.0;
    // Exactly halfway: choose the even candidate.
    double lower = fl;
    double upper = fl + 1.0;
    double half = lower / 2.0;
    if (std::floor(half) == half) return lower;
    return upper;
}

// Host f32 -> IEEE binary16 bits, round-to-nearest-even, overflow -> Inf.
inline uint16_t f32_to_f16_bits(float value) {
    uint32_t x = 0;
    std::memcpy(&x, &value, 4);
    uint32_t sign = (x >> 16) & 0x8000u;
    uint32_t exp = (x >> 23) & 0xFFu;
    uint32_t mant = x & 0x7FFFFFu;
    if (exp == 0xFFu) {
        if (mant == 0) return (uint16_t)(sign | 0x7C00u);
        uint16_t payload = (uint16_t)(0x0200u | (mant >> 13));
        if (payload == 0x0200u) payload = 0x0201u;
        return (uint16_t)(sign | 0x7C00u | payload);
    }
    int32_t e = (int32_t)exp - 127 + 15;
    if (e >= 31) return (uint16_t)(sign | 0x7C00u);
    if (e <= 0) {
        if (e < -10) return (uint16_t)sign;
        mant |= 0x800000u;
        uint32_t shift = (uint32_t)(14 - e);
        if (shift >= 32) return (uint16_t)sign;
        uint32_t half = mant >> shift;
        uint32_t rem = mant & ((shift == 0) ? 0u : ((1u << shift) - 1u));
        if (shift > 0) {
            uint32_t mid = 1u << (shift - 1);
            if (rem > mid || (rem == mid && (half & 1u))) ++half;
        }
        return (uint16_t)(sign | half);
    }
    uint32_t half_mant = mant >> 13;
    uint32_t rem = mant & 0x1FFFu;
    if (rem > 0x1000u || (rem == 0x1000u && (half_mant & 1u))) {
        ++half_mant;
        if (half_mant == 0x400u) {
            half_mant = 0;
            ++e;
            if (e >= 31) return (uint16_t)(sign | 0x7C00u);
        }
    }
    return (uint16_t)(sign | ((uint32_t)e << 10) | half_mant);
}

inline float f16_bits_to_f32(uint16_t h) {
    uint32_t sign = ((uint32_t)h & 0x8000u) << 16;
    uint32_t exp = (h >> 10) & 0x1Fu;
    uint32_t mant = h & 0x3FFu;
    uint32_t x;
    if (exp == 0) {
        if (mant == 0) {
            x = sign;
        } else {
            exp = 1;
            while ((mant & 0x400u) == 0) { mant <<= 1; --exp; }
            mant &= 0x3FFu;
            x = sign | ((exp + 127 - 15) << 23) | (mant << 13);
        }
    } else if (exp == 31) {
        x = sign | 0x7F800000u | (mant << 13);
    } else {
        x = sign | ((exp + 127 - 15) << 23) | (mant << 13);
    }
    float out;
    std::memcpy(&out, &x, 4);
    return out;
}

inline uint16_t f32_to_bf16_bits(float value) {
    uint32_t x;
    std::memcpy(&x, &value, 4);
    if ((x & 0x7FFFFFFFu) > 0x7F800000u) {
        return (uint16_t)((x >> 16) | 0x0040u);
    }
    uint32_t lsb = (x >> 16) & 1u;
    uint32_t rounding_bias = 0x7FFFu + lsb;
    return (uint16_t)((x + rounding_bias) >> 16);
}

inline float bf16_bits_to_f32(uint16_t b) {
    uint32_t x = (uint32_t)b << 16;
    float out;
    std::memcpy(&out, &x, 4);
    return out;
}

} // namespace runtime
} // namespace qwan
