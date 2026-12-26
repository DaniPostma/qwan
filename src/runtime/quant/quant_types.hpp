// QWAN runtime quantization engine: shared value types, codec descriptors and
// small numeric helpers. C++17 standard library only, no external deps.
#pragma once

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <string>
#include <utility>
#include <vector>

namespace qwan {
namespace quant {

// ---------------------------------------------------------------------------
// Status
// ---------------------------------------------------------------------------

enum class StatusCode : uint8_t {
    Ok = 0,
    InvalidArgument,
    Unsupported,
    OutOfRange,
    Overflow,
    ShapeMismatch,
    BufferTooSmall,
    InvalidCodec,
    InvalidLayout,
    NotFound,
    Numerical,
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

inline const char* status_code_name(StatusCode c) {
    switch (c) {
        case StatusCode::Ok: return "ok";
        case StatusCode::InvalidArgument: return "invalid_argument";
        case StatusCode::Unsupported: return "unsupported";
        case StatusCode::OutOfRange: return "out_of_range";
        case StatusCode::Overflow: return "overflow";
        case StatusCode::ShapeMismatch: return "shape_mismatch";
        case StatusCode::BufferTooSmall: return "buffer_too_small";
        case StatusCode::InvalidCodec: return "invalid_codec";
        case StatusCode::InvalidLayout: return "invalid_layout";
        case StatusCode::NotFound: return "not_found";
        case StatusCode::Numerical: return "numerical";
    }
    return "unknown";
}

// ---------------------------------------------------------------------------
// Codec descriptors
// ---------------------------------------------------------------------------

// Packed integer codecs use signed two's-complement codes. Symmetric schemes
// restrict the code range to [-(2^(b-1)-1), +(2^(b-1)-1)] and store no zero
// point; asymmetric schemes use the full two's-complement range
// [-(2^(b-1)), +(2^(b-1)-1)] with a stored integer zero point.
enum class CodecId : uint8_t {
    Int2 = 0,
    Int3 = 1,
    Int4 = 2,
    Int8 = 3,
    BlockFp = 4,
};

enum class ScaleFormat : uint8_t {
    F32 = 0,
    F16 = 1,
    BF16 = 2,
    // Shared 8-bit exponent (E8M0-style): scale = 2^(e - 127), e in [0, 254].
    // Permitted only for BlockFp codecs.
    E8M0 = 3,
};

enum class ZeroPointFormat : uint8_t {
    None = 0,
    I8 = 1,
    I16 = 2,
    I32 = 3,
};

enum class Granularity : uint8_t {
    PerTensor = 0,
    PerChannel = 1,  // one group per row (output channel)
    PerGroup = 2,    // groups of `group_size` along the innermost (K) axis
};

enum class WeightLayout : uint8_t {
    Sequential = 0,   // canonical row-major packed rows, 4-byte aligned rows
    Interleaved = 1,  // 4x8 blocks, column-major inside each block (SIMD GEMV)
    Tiled = 2,        // 8x8 tiles, row-major inside each tile (GEMM tiling)
};

enum class ActivationKind : uint8_t {
    None = 0,
    ReLU = 1,
    GELU = 2,
    SiLU = 3,
};

struct BlockFpSpec {
    // Number of signed two's-complement mantissa code bits per value. The
    // symmetric code range is [-(2^(m-1)-1), +(2^(m-1)-1)].
    uint8_t mantissa_bits = 4;
};

struct CodecSpec {
    CodecId codec = CodecId::Int8;
    bool symmetric = true;
    Granularity granularity = Granularity::PerGroup;
    uint32_t group_size = 64;  // used when granularity == PerGroup
    ScaleFormat scale_format = ScaleFormat::F16;
    ZeroPointFormat zero_point_format = ZeroPointFormat::I32;
    BlockFpSpec block_fp{};
};

// Budget-oriented canonical profiles. These are templates; callers may modify
// any field and must call validate_codec_spec().
inline CodecSpec int8_per_group_sym(uint32_t group_size = 64) {
    CodecSpec s;
    s.codec = CodecId::Int8;
    s.symmetric = true;
    s.granularity = Granularity::PerGroup;
    s.group_size = group_size;
    s.scale_format = ScaleFormat::F16;
    s.zero_point_format = ZeroPointFormat::None;
    return s;
}

inline CodecSpec int4_per_group_sym(uint32_t group_size = 64) {
    CodecSpec s = int8_per_group_sym(group_size);
    s.codec = CodecId::Int4;
    return s;
}

inline CodecSpec int3_per_group_sym(uint32_t group_size = 64) {
    CodecSpec s = int8_per_group_sym(group_size);
    s.codec = CodecId::Int3;
    return s;
}

inline CodecSpec int2_per_group_sym(uint32_t group_size = 64) {
    CodecSpec s = int8_per_group_sym(group_size);
    s.codec = CodecId::Int2;
    return s;
}

inline CodecSpec block_fp_profile(uint8_t mantissa_bits = 4,
                                  uint32_t group_size = 16,
                                  ScaleFormat scale_format = ScaleFormat::E8M0) {
    CodecSpec s;
    s.codec = CodecId::BlockFp;
    s.symmetric = true;
    s.granularity = Granularity::PerGroup;
    s.group_size = group_size;
    s.scale_format = scale_format;
    s.zero_point_format = ZeroPointFormat::None;
    s.block_fp.mantissa_bits = mantissa_bits;
    return s;
}

struct CodecTraits {
    const char* name = "unknown";
    uint8_t storage_bits = 0;  // raw bits per stored value
    int32_t qmin = 0;
    int32_t qmax = 0;
    bool block_fp = false;
    bool symmetric_only = false;
};

inline const char* codec_id_name(CodecId id) {
    switch (id) {
        case CodecId::Int2: return "int2";
        case CodecId::Int3: return "int3";
        case CodecId::Int4: return "int4";
        case CodecId::Int8: return "int8";
        case CodecId::BlockFp: return "block_fp";
    }
    return "unknown";
}

inline const char* scale_format_name(ScaleFormat f) {
    switch (f) {
        case ScaleFormat::F32: return "f32";
        case ScaleFormat::F16: return "f16";
        case ScaleFormat::BF16: return "bf16";
        case ScaleFormat::E8M0: return "e8m0";
    }
    return "unknown";
}

inline const char* zero_point_format_name(ZeroPointFormat f) {
    switch (f) {
        case ZeroPointFormat::None: return "none";
        case ZeroPointFormat::I8: return "i8";
        case ZeroPointFormat::I16: return "i16";
        case ZeroPointFormat::I32: return "i32";
    }
    return "unknown";
}

inline const char* granularity_name(Granularity g) {
    switch (g) {
        case Granularity::PerTensor: return "per_tensor";
        case Granularity::PerChannel: return "per_channel";
        case Granularity::PerGroup: return "per_group";
    }
    return "unknown";
}

inline const char* weight_layout_name(WeightLayout l) {
    switch (l) {
        case WeightLayout::Sequential: return "sequential";
        case WeightLayout::Interleaved: return "interleaved";
        case WeightLayout::Tiled: return "tiled";
    }
    return "unknown";
}

inline const char* activation_name(ActivationKind a) {
    switch (a) {
        case ActivationKind::None: return "none";
        case ActivationKind::ReLU: return "relu";
        case ActivationKind::GELU: return "gelu";
        case ActivationKind::SiLU: return "silu";
    }
    return "unknown";
}

inline constexpr uint32_t kMinGroupSize = 16;
inline constexpr uint32_t kMaxGroupSize = 4096;
inline constexpr int64_t kPackedRowAlign = 4;

// ---------------------------------------------------------------------------
// Quantized tensor containers
// ---------------------------------------------------------------------------

// Canonical in-memory representation. `payload` is always laid out with
// WeightLayout::Sequential semantics: each logical row starts at
// `row_payload_stride` bytes and values are bit-packed LSB-first. Packed kernel
// layouts live in PackedWeight (packing.hpp).
struct QuantizedTensor {
    CodecSpec spec;
    int64_t rows = 0;
    int64_t cols = 0;
    std::vector<uint8_t> payload;
    std::vector<uint8_t> scales;       // encoded per spec.scale_format
    std::vector<uint8_t> zero_points;  // empty when spec.symmetric
};

struct QuantizationParams {
    // Decoded float scales and integer zero points, one entry per group.
    std::vector<float> scales;
    std::vector<int32_t> zero_points;  // empty for symmetric schemes
};

struct QuantizedActivation {
    int64_t rows = 0;
    int64_t cols = 0;
    std::vector<int8_t> data;  // row-major [rows, cols]
    std::vector<float> row_scales;  // one positive finite scale per row
};

// ---------------------------------------------------------------------------
// Validated numeric helpers
// ---------------------------------------------------------------------------

inline bool checked_mul_i64(int64_t a, int64_t b, int64_t& out) {
    if (a < 0 || b < 0) return false;
    if (a == 0 || b == 0) {
        out = 0;
        return true;
    }
    if (a > std::numeric_limits<int64_t>::max() / b) return false;
    out = a * b;
    return true;
}

inline bool checked_add_i64(int64_t a, int64_t b, int64_t& out) {
    if (a < 0 || b < 0) return false;
    if (a > std::numeric_limits<int64_t>::max() - b) return false;
    out = a + b;
    return true;
}

inline bool align_up_i64(int64_t value, int64_t alignment, int64_t& out) {
    if (value < 0 || alignment <= 0) return false;
    const int64_t rem = value % alignment;
    if (rem == 0) {
        out = value;
        return true;
    }
    const int64_t pad = alignment - rem;
    return checked_add_i64(value, pad, out);
}

inline int64_t ceil_div_i64(int64_t a, int64_t b) {
    if (b <= 0) return 0;
    if (a <= 0) return 0;
    return a / b + ((a % b) != 0 ? 1 : 0);
}

inline size_t scale_format_bytes(ScaleFormat f) {
    switch (f) {
        case ScaleFormat::F32: return 4;
        case ScaleFormat::F16: return 2;
        case ScaleFormat::BF16: return 2;
        case ScaleFormat::E8M0: return 1;
    }
    return 0;
}

inline size_t zero_point_format_bytes(ZeroPointFormat f) {
    switch (f) {
        case ZeroPointFormat::None: return 0;
        case ZeroPointFormat::I8: return 1;
        case ZeroPointFormat::I16: return 2;
        case ZeroPointFormat::I32: return 4;
    }
    return 0;
}

// Round-to-nearest, ties-to-even, matching IEEE-754 default rounding and the
// qbin quantization convention.
inline float round_half_even(float x) {
    if (!std::isfinite(x)) return 0.0f;
    const float a = std::fabs(x);
    if (a >= 8388608.0f) return x;  // already integral in f32
    const float fl = std::floor(a);
    const float frac = a - fl;
    float r;
    if (frac > 0.5f) {
        r = fl + 1.0f;
    } else if (frac < 0.5f) {
        r = fl;
    } else {
        const bool fl_odd = (static_cast<int64_t>(fl) & 1) != 0;
        r = fl_odd ? fl + 1.0f : fl;
    }
    return x < 0.0f ? -r : r;
}

inline float clampf(float v, float lo, float hi) {
    if (!(v == v)) return v;  // NaN propagates
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

// Conditional add/sub to avoid the compiler assuming no signed overflow.
inline int32_t sign_extend_bits(uint32_t raw, uint8_t bits) {
    if (bits == 0 || bits >= 32) return static_cast<int32_t>(raw);
    const uint32_t sign_bit = uint32_t(1) << (bits - 1);
    const uint32_t mask = (uint32_t(1) << bits) - 1u;
    const uint32_t v = raw & mask;
    if (v & sign_bit) {
        return static_cast<int32_t>(v | ~mask);
    }
    return static_cast<int32_t>(v);
}

inline uint32_t encode_twos_complement(int32_t value, uint8_t bits) {
    const uint32_t mask = (bits >= 32) ? 0xFFFFFFFFu : ((uint32_t(1) << bits) - 1u);
    return static_cast<uint32_t>(value) & mask;
}

inline uint32_t read_packed_bits(const uint8_t* base, uint64_t bit_offset,
                                 uint8_t bits) {
    // bits <= 8 and byte shift <= 7, so at most two bytes are touched.
    const uint64_t byte_index = bit_offset >> 3;
    const unsigned shift = static_cast<unsigned>(bit_offset & 7u);
    uint32_t v = base[byte_index];
    if (bits + shift > 8u) {
        v |= uint32_t(base[byte_index + 1]) << 8;
    }
    const uint32_t mask = (uint32_t(1) << bits) - 1u;
    return (v >> shift) & mask;
}

inline void write_packed_bits(uint8_t* base, uint64_t bit_offset,
                              uint8_t bits, uint32_t raw) {
    const uint32_t value_mask = (uint32_t(1) << bits) - 1u;
    const uint32_t value = raw & value_mask;
    const uint64_t byte_index = bit_offset >> 3;
    const unsigned shift = static_cast<unsigned>(bit_offset & 7u);
    const unsigned used_low = 8u - shift;
    const uint32_t low_mask = (uint32_t(1) << (used_low < bits ? used_low : bits)) - 1u;
    base[byte_index] = static_cast<uint8_t>(
        (base[byte_index] & ~(low_mask << shift)) | ((value & low_mask) << shift));
    if (bits + shift > 8u) {
        const unsigned high_bits = bits + shift - 8u;
        const uint32_t high_mask = (uint32_t(1) << high_bits) - 1u;
        base[byte_index + 1] = static_cast<uint8_t>(
            (base[byte_index + 1] & ~high_mask) | ((value >> used_low) & high_mask));
    }
}

// IEEE-754 binary16 / bfloat16 and shared-exponent conversions.
float f16_to_f32(uint16_t h);
uint16_t f32_to_f16(float f);
float bf16_to_f32(uint16_t b);
uint16_t f32_to_bf16(float f);

// E8M0 shared exponent: decode is 2^(e - 127), encode returns the smallest
// exponent byte in [0, 254] whose scale is >= `scale`. Non-finite values clamp.
float e8m0_to_f32(uint8_t e);
uint8_t f32_to_e8m0_ceil(float scale);

// ---------------------------------------------------------------------------
// Inline activation helpers (mirror src/runtime/ops/activations.cpp)
// ---------------------------------------------------------------------------

inline float sigmoid_stable(float x) {
    if (x >= 0.0f) {
        const float e = std::exp(-x);
        return 1.0f / (1.0f + e);
    }
    const float e = std::exp(x);
    return e / (1.0f + e);
}

inline float apply_activation_scalar(float x, ActivationKind kind) {
    switch (kind) {
        case ActivationKind::None:
            return x;
        case ActivationKind::ReLU:
            return x > 0.0f ? x : 0.0f;
        case ActivationKind::GELU:
            return 0.5f * x *
                   (1.0f + std::erf(x * 0.70710678118654752440f));
        case ActivationKind::SiLU:
            return x * sigmoid_stable(x);
    }
    return x;
}

}  // namespace quant
}  // namespace qwan
