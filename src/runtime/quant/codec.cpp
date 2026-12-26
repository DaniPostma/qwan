#include "codec.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>

namespace qwan {
namespace quant {
namespace {

inline uint16_t read_u16_le(const uint8_t* p) {
    return static_cast<uint16_t>(static_cast<uint16_t>(p[0]) |
                                 (static_cast<uint16_t>(p[1]) << 8));
}

inline void write_u16_le(uint8_t* p, uint16_t v) {
    p[0] = static_cast<uint8_t>(v & 0xFFu);
    p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
}

inline uint32_t read_u32_le(const uint8_t* p) {
    return static_cast<uint32_t>(p[0]) |
           (static_cast<uint32_t>(p[1]) << 8) |
           (static_cast<uint32_t>(p[2]) << 16) |
           (static_cast<uint32_t>(p[3]) << 24);
}

inline void write_u32_le(uint8_t* p, uint32_t v) {
    p[0] = static_cast<uint8_t>(v & 0xFFu);
    p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
    p[2] = static_cast<uint8_t>((v >> 16) & 0xFFu);
    p[3] = static_cast<uint8_t>((v >> 24) & 0xFFu);
}

inline uint32_t float_to_bits(float f) {
    uint32_t bits = 0;
    std::memcpy(&bits, &f, sizeof(bits));
    return bits;
}

inline float bits_to_float(uint32_t bits) {
    float f = 0.0f;
    std::memcpy(&f, &bits, sizeof(f));
    return f;
}

inline bool is_power_of_two(uint32_t v) {
    return v != 0 && (v & (v - 1u)) == 0;
}

inline uint8_t codec_code_bits(const CodecSpec& spec) {
    switch (spec.codec) {
        case CodecId::Int2: return 2;
        case CodecId::Int3: return 3;
        case CodecId::Int4: return 4;
        case CodecId::Int8: return 8;
        case CodecId::BlockFp: return spec.block_fp.mantissa_bits;
    }
    return 0;
}

inline int32_t zp_storage_min(ZeroPointFormat f) {
    switch (f) {
        case ZeroPointFormat::I8: return -128;
        case ZeroPointFormat::I16: return -32768;
        case ZeroPointFormat::I32:
        case ZeroPointFormat::None: return std::numeric_limits<int32_t>::min();
    }
    return std::numeric_limits<int32_t>::min();
}

inline int32_t zp_storage_max(ZeroPointFormat f) {
    switch (f) {
        case ZeroPointFormat::I8: return 127;
        case ZeroPointFormat::I16: return 32767;
        case ZeroPointFormat::I32:
        case ZeroPointFormat::None: return std::numeric_limits<int32_t>::max();
    }
    return std::numeric_limits<int32_t>::max();
}

// Rounds a positive float scale to the stored representation and returns the
// decoded value. Returns false if the scale cannot be represented (overflow or
// non-finite).
bool round_scale_to_storage(ScaleFormat fmt, float scale, float& out) {
    if (!(scale > 0.0f) || !std::isfinite(scale)) return false;
    switch (fmt) {
        case ScaleFormat::F32:
            out = scale;
            return true;
        case ScaleFormat::F16: {
            uint16_t bits = f32_to_f16(scale);
            if ((bits & 0x7C00u) == 0x7C00u) return false;
            if ((bits & 0x7FFFu) == 0) bits = 1;  // clamp underflow to min subnormal
            out = f16_to_f32(bits);
            return out > 0.0f && std::isfinite(out);
        }
        case ScaleFormat::BF16: {
            uint16_t bits = f32_to_bf16(scale);
            if ((bits & 0x7F80u) == 0x7F80u) return false;
            if ((bits & 0x7FFFu) == 0) bits = 1;
            out = bf16_to_f32(bits);
            return out > 0.0f && std::isfinite(out);
        }
        case ScaleFormat::E8M0: {
            if (scale > std::ldexp(1.0f, 127)) return false;
            const uint8_t e = f32_to_e8m0_ceil(scale);
            out = e8m0_to_f32(e);
            return out > 0.0f && std::isfinite(out) && out >= scale;
        }
    }
    return false;
}

inline int64_t packed_row_stride(const CodecSpec& spec, int64_t cols) {
    const uint8_t bits = codec_code_bits(spec);
    if (cols <= 0) return 0;
    int64_t total_bits = 0;
    if (!checked_mul_i64(cols, bits, total_bits)) return -1;
    int64_t bytes = (total_bits + 7) / 8;
    int64_t aligned = 0;
    if (!align_up_i64(bytes, kPackedRowAlign, aligned)) return -1;
    return aligned;
}

inline int64_t packed_slot_index(WeightLayout layout, int64_t row, int64_t col,
                                 int64_t cols) {
    switch (layout) {
        case WeightLayout::Sequential:
            return row * cols + col;
        case WeightLayout::Interleaved: {
            const int64_t col_blocks = ceil_div_i64(cols, 8);
            return ((row / 4) * col_blocks + (col / 8)) * 32 + (col % 8) * 4 + (row % 4);
        }
        case WeightLayout::Tiled: {
            const int64_t col_blocks = ceil_div_i64(cols, 8);
            return ((row / 8) * col_blocks + (col / 8)) * 64 + (row % 8) * 8 + (col % 8);
        }
    }
    return 0;
}

}  // namespace

// ---------------------------------------------------------------------------
// Float format conversions
// ---------------------------------------------------------------------------

float f16_to_f32(uint16_t h) {
    const uint32_t sign = static_cast<uint32_t>(h & 0x8000u) << 16;
    const uint32_t exp = (h >> 10) & 0x1Fu;
    uint32_t mant = h & 0x3FFu;
    uint32_t out_bits = 0;
    if (exp == 0) {
        if (mant == 0) {
            out_bits = sign;
        } else {
            int32_t e = -14;
            while ((mant & 0x400u) == 0) {
                mant <<= 1;
                --e;
            }
            mant &= 0x3FFu;
            out_bits = sign | (static_cast<uint32_t>(e + 127) << 23) | (mant << 13);
        }
    } else if (exp == 31) {
        out_bits = sign | 0x7F800000u;
        if (mant != 0) out_bits |= 0x00400000u | (mant << 13);
    } else {
        // Adjust exponent bias: f16 bias 15, f32 bias 127.
        out_bits = sign | ((exp + 112u) << 23) | (mant << 13);
    }
    return bits_to_float(out_bits);
}

uint16_t f32_to_f16(float f) {
    const uint32_t bits = float_to_bits(f);
    const uint32_t sign = (bits >> 16) & 0x8000u;
    const uint32_t exp = (bits >> 23) & 0xFFu;
    const uint32_t mant = bits & 0x7FFFFFu;
    if (exp == 255u) {
        if (mant == 0) return static_cast<uint16_t>(sign | 0x7C00u);
        uint32_t nan_mant = 0x0200u | (mant >> 13);
        if (nan_mant == 0x0200u) nan_mant |= 1u;
        return static_cast<uint16_t>(sign | 0x7C00u | nan_mant);
    }
    const int32_t new_exp = static_cast<int32_t>(exp) - 127 + 15;
    if (new_exp >= 31) {
        return static_cast<uint16_t>(sign | 0x7C00u);
    }
    if (new_exp > 0) {
        uint32_t m10 = mant >> 13;
        const uint32_t rem = mant & 0x1FFFu;
        if (rem > 0x1000u || (rem == 0x1000u && (m10 & 1u) != 0)) {
            m10 += 1u;
            if (m10 == 0x400u) {
                m10 = 0;
                if (new_exp + 1 >= 31) {
                    return static_cast<uint16_t>(sign | 0x7C00u);
                }
                return static_cast<uint16_t>(
                    sign | (static_cast<uint32_t>(new_exp + 1) << 10) | m10);
            }
        }
        return static_cast<uint16_t>(sign | (static_cast<uint32_t>(new_exp) << 10) | m10);
    }
    if (new_exp < -10) {
        return static_cast<uint16_t>(sign);
    }
    // Subnormal: value = (2^23 + mant) * 2^(new_exp - 14) * 2^-24.
    const uint64_t full = 0x800000ull | static_cast<uint64_t>(mant);
    const unsigned shift = static_cast<unsigned>(14 - new_exp);
    uint64_t m = full >> shift;
    const uint64_t rem = full & ((1ull << shift) - 1ull);
    const uint64_t half = 1ull << (shift - 1u);
    if (rem > half || (rem == half && (m & 1ull) != 0)) m += 1ull;
    if (m >= 0x400ull) {
        return static_cast<uint16_t>(sign | (1u << 10));
    }
    return static_cast<uint16_t>(sign | static_cast<uint16_t>(m));
}

float bf16_to_f32(uint16_t b) {
    return bits_to_float(static_cast<uint32_t>(b) << 16);
}

uint16_t f32_to_bf16(float f) {
    const uint32_t bits = float_to_bits(f);
    if (((bits >> 23) & 0xFFu) == 255u && (bits & 0x7FFFFFu) != 0) {
        return static_cast<uint16_t>((bits >> 16) | 0x0040u);
    }
    const uint32_t rounding_bias = 0x7FFFu + ((bits >> 16) & 1u);
    return static_cast<uint16_t>((bits + rounding_bias) >> 16);
}

float e8m0_to_f32(uint8_t e) {
    if (e > 254u) return std::numeric_limits<float>::quiet_NaN();
    return std::ldexp(1.0f, static_cast<int>(e) - 127);
}

uint8_t f32_to_e8m0_ceil(float scale) {
    if (!(scale > 0.0f) || !std::isfinite(scale)) return 254u;
    if (scale <= std::ldexp(1.0f, -127)) return 0u;
    int exp = 0;
    const float m = std::frexp(scale, &exp);  // scale = m * 2^exp, m in [0.5,1)
    int ceil_log2 = (m == 0.5f) ? (exp - 1) : exp;
    int biased = ceil_log2 + 127;
    if (biased < 0) biased = 0;
    if (biased > 254) biased = 254;
    return static_cast<uint8_t>(biased);
}

// ---------------------------------------------------------------------------
// Spec validation and traits
// ---------------------------------------------------------------------------

Status validate_codec_spec(const CodecSpec& spec) {
    switch (spec.codec) {
        case CodecId::Int2:
        case CodecId::Int3:
        case CodecId::Int4:
        case CodecId::Int8:
            break;
        case CodecId::BlockFp:
            if (spec.block_fp.mantissa_bits < 2 || spec.block_fp.mantissa_bits > 6) {
                return Status::error(StatusCode::InvalidCodec,
                                     "block-fp mantissa_bits must be in [2, 6]");
            }
            if (!spec.symmetric) {
                return Status::error(StatusCode::InvalidCodec,
                                     "block-fp is symmetric; asymmetric zero points are unsupported");
            }
            break;
        default:
            return Status::error(StatusCode::InvalidCodec, "unknown codec id");
    }
    if (spec.scale_format == ScaleFormat::E8M0 && spec.codec != CodecId::BlockFp) {
        return Status::error(StatusCode::InvalidCodec,
                             "E8M0 scale format is only valid for block-fp");
    }
    if (spec.zero_point_format == ZeroPointFormat::None && !spec.symmetric) {
        return Status::error(StatusCode::InvalidCodec,
                             "asymmetric codec requires a zero-point storage format");
    }
    switch (spec.granularity) {
        case Granularity::PerTensor:
        case Granularity::PerChannel:
            break;
        case Granularity::PerGroup:
            if (spec.group_size < kMinGroupSize || spec.group_size > kMaxGroupSize ||
                !is_power_of_two(spec.group_size)) {
                return Status::error(StatusCode::InvalidCodec,
                                     "group_size must be a power of two in [16, 4096]");
            }
            break;
        default:
            return Status::error(StatusCode::InvalidCodec, "unknown granularity");
    }
    return Status::success();
}

Status round_scale_for_storage(const CodecSpec& spec, float scale, float& out) {
    Status s = validate_codec_spec(spec);
    if (!s.ok()) return s;
    if (!round_scale_to_storage(spec.scale_format, scale, out)) {
        return Status::error(StatusCode::Numerical,
                             "scale cannot be represented in scale format");
    }
    return Status::success();
}

CodecTraits codec_traits(const CodecSpec& spec) {
    CodecTraits t;
    t.name = codec_id_name(spec.codec);
    t.block_fp = (spec.codec == CodecId::BlockFp);
    t.symmetric_only = t.block_fp;
    uint8_t bits = codec_code_bits(spec);
    t.storage_bits = bits;
    if (spec.codec == CodecId::BlockFp || spec.symmetric) {
        if (bits == 0) bits = 8;
        const int32_t qmax = static_cast<int32_t>((uint32_t(1) << (bits - 1)) - 1u);
        t.qmax = qmax;
        t.qmin = -qmax;
    } else {
        if (bits == 0) bits = 8;
        t.qmax = static_cast<int32_t>((uint32_t(1) << (bits - 1)) - 1u);
        t.qmin = -static_cast<int32_t>(uint32_t(1) << (bits - 1));
    }
    return t;
}

CodecDescriptor describe_codec(const CodecSpec& spec) {
    CodecDescriptor d;
    d.id = spec.codec;
    d.name = codec_id_name(spec.codec);
    const CodecTraits t = codec_traits(spec);
    d.storage_bits = t.storage_bits;
    d.code_bits = codec_code_bits(spec);
    d.qmin = t.qmin;
    d.qmax = t.qmax;
    d.supports_asymmetric = !t.symmetric_only;
    d.supports_granularity[0] = true;
    d.supports_granularity[1] = true;
    d.supports_granularity[2] = true;
    return d;
}

// ---------------------------------------------------------------------------
// Layout
// ---------------------------------------------------------------------------

Status compute_tensor_layout(const CodecSpec& spec, int64_t rows, int64_t cols,
                             TensorLayout& out) {
    Status s = validate_codec_spec(spec);
    if (!s.ok()) return s;
    if (rows < 0 || cols < 0) {
        return Status::error(StatusCode::InvalidArgument, "negative tensor dimension");
    }
    out = TensorLayout{};
    out.rows = rows;
    out.cols = cols;
    const int64_t stride = packed_row_stride(spec, cols);
    if (stride < 0) {
        return Status::error(StatusCode::Overflow, "row payload stride overflow");
    }
    out.row_payload_stride = stride;
    if (!checked_mul_i64(rows, stride, out.payload_bytes)) {
        return Status::error(StatusCode::Overflow, "payload byte count overflow");
    }
    const bool empty = (rows == 0 || cols == 0);
    if (empty) {
        out.groups_per_row = 0;
        out.group_count = 0;
    } else if (spec.granularity == Granularity::PerTensor) {
        out.groups_per_row = 1;
        out.group_count = 1;
    } else if (spec.granularity == Granularity::PerChannel) {
        out.groups_per_row = 1;
        out.group_count = rows;
    } else {
        out.groups_per_row = ceil_div_i64(cols, spec.group_size);
        if (!checked_mul_i64(rows, out.groups_per_row, out.group_count)) {
            return Status::error(StatusCode::Overflow, "group count overflow");
        }
    }
    out.scale_count = out.group_count;
    out.zero_point_count = spec.symmetric ? 0 : out.group_count;
    int64_t scale_b = 0;
    const int64_t scale_size = static_cast<int64_t>(scale_format_bytes(spec.scale_format));
    if (!checked_mul_i64(out.scale_count, scale_size, scale_b)) {
        return Status::error(StatusCode::Overflow, "scale byte count overflow");
    }
    out.scale_bytes = scale_b;
    int64_t zp_b = 0;
    const int64_t zp_size = static_cast<int64_t>(zero_point_format_bytes(spec.zero_point_format));
    if (!checked_mul_i64(out.zero_point_count, zp_size, zp_b)) {
        return Status::error(StatusCode::Overflow, "zero-point byte count overflow");
    }
    out.zero_point_bytes = zp_b;
    int64_t total = 0;
    if (!checked_add_i64(out.payload_bytes, out.scale_bytes, total) ||
        !checked_add_i64(total, out.zero_point_bytes, total)) {
        return Status::error(StatusCode::Overflow, "total byte count overflow");
    }
    out.total_bytes = total;
    return Status::success();
}

Status layout_payload_bytes(const CodecSpec& spec, int64_t rows, int64_t cols,
                            WeightLayout layout, int64_t& out_bytes) {
    TensorLayout base;
    Status s = compute_tensor_layout(spec, rows, cols, base);
    if (!s.ok()) return s;
    if (layout == WeightLayout::Sequential) {
        out_bytes = base.payload_bytes;
        return Status::success();
    }
    if (layout != WeightLayout::Interleaved && layout != WeightLayout::Tiled) {
        return Status::error(StatusCode::InvalidLayout, "unknown weight layout");
    }
    const int64_t block = (layout == WeightLayout::Interleaved) ? 4 : 8;
    int64_t aligned_rows = 0;
    int64_t aligned_cols = 0;
    if (!align_up_i64(rows, block, aligned_rows) ||
        !align_up_i64(cols, 8, aligned_cols)) {
        return Status::error(StatusCode::Overflow, "layout alignment overflow");
    }
    int64_t slots = 0;
    if (!checked_mul_i64(aligned_rows, aligned_cols, slots)) {
        return Status::error(StatusCode::Overflow, "layout slot count overflow");
    }
    const int64_t bits = static_cast<int64_t>(codec_code_bits(spec));
    int64_t total_bits = 0;
    if (!checked_mul_i64(slots, bits, total_bits)) {
        return Status::error(StatusCode::Overflow, "layout bit count overflow");
    }
    int64_t bytes = (total_bits + 7) / 8;
    if (!align_up_i64(bytes, kPackedRowAlign, bytes)) {
        return Status::error(StatusCode::Overflow, "layout byte alignment overflow");
    }
    out_bytes = bytes;
    return Status::success();
}

Status group_range(const CodecSpec& spec, int64_t rows, int64_t cols,
                   int64_t group_index, GroupRange& out) {
    TensorLayout layout;
    Status s = compute_tensor_layout(spec, rows, cols, layout);
    if (!s.ok()) return s;
    if (group_index < 0 || group_index >= layout.group_count) {
        return Status::error(StatusCode::OutOfRange, "group index out of range");
    }
    out.col_begin = 0;
    out.col_end = cols;
    if (spec.granularity == Granularity::PerTensor) {
        out.row = -1;
        out.col_begin = 0;
        out.col_end = cols;
    } else if (spec.granularity == Granularity::PerChannel) {
        out.row = group_index;
        out.col_begin = 0;
        out.col_end = cols;
    } else {
        const int64_t gpr = layout.groups_per_row;
        const int64_t row = group_index / gpr;
        const int64_t slot = group_index % gpr;
        const int64_t begin = slot * static_cast<int64_t>(spec.group_size);
        const int64_t end = std::min<int64_t>(
            begin + static_cast<int64_t>(spec.group_size), cols);
        out.row = row;
        out.col_begin = begin;
        out.col_end = end;
    }
    return Status::success();
}

Status group_index_for(const CodecSpec& spec, int64_t rows, int64_t cols,
                       int64_t row, int64_t col, int64_t& out) {
    TensorLayout layout;
    Status s = compute_tensor_layout(spec, rows, cols, layout);
    if (!s.ok()) return s;
    if (row < 0 || row >= rows || col < 0 || col >= cols) {
        return Status::error(StatusCode::OutOfRange, "element index out of range");
    }
    if (spec.granularity == Granularity::PerTensor) {
        out = 0;
    } else if (spec.granularity == Granularity::PerChannel) {
        out = row;
    } else {
        out = row * layout.groups_per_row + col / static_cast<int64_t>(spec.group_size);
    }
    return Status::success();
}

// ---------------------------------------------------------------------------
// Scale and zero-point codecs
// ---------------------------------------------------------------------------

Status encode_scales(const CodecSpec& spec, const std::vector<float>& scales,
                     std::vector<uint8_t>& out) {
    Status s = validate_codec_spec(spec);
    if (!s.ok()) return s;
    const size_t elem = scale_format_bytes(spec.scale_format);
    if (elem == 0 || scales.size() > std::numeric_limits<size_t>::max() / elem) {
        return Status::error(StatusCode::Overflow, "scale buffer size overflow");
    }
    out.assign(scales.size() * elem, 0);
    for (size_t i = 0; i < scales.size(); ++i) {
        const float v = scales[i];
        if (!(v > 0.0f) || !std::isfinite(v)) {
            return Status::error(StatusCode::Numerical,
                                 "scale must be positive and finite");
        }
        uint8_t* p = out.data() + i * elem;
        switch (spec.scale_format) {
            case ScaleFormat::F32:
                write_u32_le(p, float_to_bits(v));
                break;
            case ScaleFormat::F16:
                write_u16_le(p, f32_to_f16(v));
                break;
            case ScaleFormat::BF16:
                write_u16_le(p, f32_to_bf16(v));
                break;
            case ScaleFormat::E8M0:
                if (v > std::ldexp(1.0f, 127)) {
                    return Status::error(StatusCode::OutOfRange,
                                         "scale exceeds E8M0 maximum");
                }
                p[0] = f32_to_e8m0_ceil(v);
                break;
        }
    }
    return Status::success();
}

Status decode_scales(const CodecSpec& spec, const uint8_t* data, size_t size,
                     int64_t count, std::vector<float>& out) {
    Status s = validate_codec_spec(spec);
    if (!s.ok()) return s;
    if (count < 0) {
        return Status::error(StatusCode::InvalidArgument, "negative scale count");
    }
    const size_t elem = scale_format_bytes(spec.scale_format);
    const uint64_t need = static_cast<uint64_t>(count) * elem;
    if (need > size) {
        return Status::error(StatusCode::BufferTooSmall, "scale buffer too small");
    }
    if (count > 0 && data == nullptr) {
        return Status::error(StatusCode::InvalidArgument, "null scale buffer");
    }
    out.resize(static_cast<size_t>(count));
    for (int64_t i = 0; i < count; ++i) {
        const uint8_t* p = data + static_cast<size_t>(i) * elem;
        float v = 0.0f;
        switch (spec.scale_format) {
            case ScaleFormat::F32:
                v = bits_to_float(read_u32_le(p));
                break;
            case ScaleFormat::F16:
                v = f16_to_f32(read_u16_le(p));
                break;
            case ScaleFormat::BF16:
                v = bf16_to_f32(read_u16_le(p));
                break;
            case ScaleFormat::E8M0:
                v = e8m0_to_f32(p[0]);
                break;
        }
        if (!(v > 0.0f) || !std::isfinite(v)) {
            return Status::error(StatusCode::Numerical,
                                 "decoded scale is not positive finite");
        }
        out[static_cast<size_t>(i)] = v;
    }
    return Status::success();
}

Status encode_zero_points(const CodecSpec& spec,
                          const std::vector<int32_t>& zero_points,
                          std::vector<uint8_t>& out) {
    Status s = validate_codec_spec(spec);
    if (!s.ok()) return s;
    if (spec.symmetric) {
        if (!zero_points.empty()) {
            return Status::error(StatusCode::InvalidArgument,
                                 "symmetric codec must not store zero points");
        }
        out.clear();
        return Status::success();
    }
    const size_t elem = zero_point_format_bytes(spec.zero_point_format);
    if (elem == 0) {
        return Status::error(StatusCode::InvalidCodec,
                             "asymmetric codec requires zero-point storage format");
    }
    const int32_t lo = zp_storage_min(spec.zero_point_format);
    const int32_t hi = zp_storage_max(spec.zero_point_format);
    const CodecTraits traits = codec_traits(spec);
    const int32_t range_lo = std::max(lo, traits.qmin);
    const int32_t range_hi = std::min(hi, traits.qmax);
    if (zero_points.size() > std::numeric_limits<size_t>::max() / elem) {
        return Status::error(StatusCode::Overflow,
                             "zero-point buffer size overflow");
    }
    out.assign(zero_points.size() * elem, 0);
    for (size_t i = 0; i < zero_points.size(); ++i) {
        const int32_t zp = zero_points[i];
        if (zp < range_lo || zp > range_hi) {
            return Status::error(StatusCode::OutOfRange,
                                 "zero point does not fit codec/storage range");
        }
        uint8_t* p = out.data() + i * elem;
        switch (spec.zero_point_format) {
            case ZeroPointFormat::I8:
                p[0] = static_cast<uint8_t>(static_cast<int8_t>(zp));
                break;
            case ZeroPointFormat::I16:
                write_u16_le(p, static_cast<uint16_t>(static_cast<int16_t>(zp)));
                break;
            case ZeroPointFormat::I32:
                write_u32_le(p, static_cast<uint32_t>(zp));
                break;
            case ZeroPointFormat::None:
                break;
        }
    }
    return Status::success();
}

Status decode_zero_points(const CodecSpec& spec, const uint8_t* data,
                          size_t size, int64_t count,
                          std::vector<int32_t>& out) {
    Status s = validate_codec_spec(spec);
    if (!s.ok()) return s;
    if (spec.symmetric) {
        if (count != 0) {
            return Status::error(StatusCode::InvalidArgument,
                                 "symmetric codec has no zero points");
        }
        out.clear();
        return Status::success();
    }
    if (count < 0) {
        return Status::error(StatusCode::InvalidArgument, "negative zero-point count");
    }
    const size_t elem = zero_point_format_bytes(spec.zero_point_format);
    const uint64_t need = static_cast<uint64_t>(count) * elem;
    if (need > size) {
        return Status::error(StatusCode::BufferTooSmall,
                             "zero-point buffer too small");
    }
    if (count > 0 && data == nullptr) {
        return Status::error(StatusCode::InvalidArgument, "null zero-point buffer");
    }
    const CodecTraits traits = codec_traits(spec);
    out.resize(static_cast<size_t>(count));
    for (int64_t i = 0; i < count; ++i) {
        const uint8_t* p = data + static_cast<size_t>(i) * elem;
        int32_t v = 0;
        switch (spec.zero_point_format) {
            case ZeroPointFormat::I8:
                v = static_cast<int8_t>(p[0]);
                break;
            case ZeroPointFormat::I16:
                v = static_cast<int16_t>(read_u16_le(p));
                break;
            case ZeroPointFormat::I32:
                v = static_cast<int32_t>(read_u32_le(p));
                break;
            case ZeroPointFormat::None:
                break;
        }
        if ((v < zp_storage_min(spec.zero_point_format) ||
             v > zp_storage_max(spec.zero_point_format) ||
             v < traits.qmin || v > traits.qmax)) {
            return Status::error(StatusCode::OutOfRange,
                                 "decoded zero point outside codec range");
        }
        out[static_cast<size_t>(i)] = v;
    }
    return Status::success();
}

Status validate_quant_params(const CodecSpec& spec, int64_t group_count,
                             const QuantizationParams& params) {
    Status s = validate_codec_spec(spec);
    if (!s.ok()) return s;
    if (group_count < 0 ||
        static_cast<int64_t>(params.scales.size()) != group_count) {
        return Status::error(StatusCode::ShapeMismatch,
                             "scale count does not match group count");
    }
    for (float v : params.scales) {
        if (!(v > 0.0f) || !std::isfinite(v)) {
            return Status::error(StatusCode::Numerical,
                                 "scale must be positive and finite");
        }
    }
    if (spec.symmetric) {
        if (!params.zero_points.empty()) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "symmetric codec must not supply zero points");
        }
        return Status::success();
    }
    if (static_cast<int64_t>(params.zero_points.size()) != group_count) {
        return Status::error(StatusCode::ShapeMismatch,
                             "zero-point count does not match group count");
    }
    const int32_t lo = zp_storage_min(spec.zero_point_format);
    const int32_t hi = zp_storage_max(spec.zero_point_format);
    const CodecTraits traits = codec_traits(spec);
    for (int32_t zp : params.zero_points) {
        if (zp < lo || zp > hi || zp < traits.qmin || zp > traits.qmax) {
            return Status::error(StatusCode::OutOfRange,
                                 "zero point does not fit codec/storage range");
        }
    }
    return Status::success();
}

// ---------------------------------------------------------------------------
// Min-max parameter estimation
// ---------------------------------------------------------------------------

Status compute_quant_params(const CodecSpec& spec, int64_t rows, int64_t cols,
                            const float* src, QuantizationParams& out) {
    TensorLayout layout;
    Status s = compute_tensor_layout(spec, rows, cols, layout);
    if (!s.ok()) return s;
    if (rows > 0 && cols > 0 && src == nullptr) {
        return Status::error(StatusCode::InvalidArgument, "null source buffer");
    }
    const CodecTraits traits = codec_traits(spec);
    out = QuantizationParams{};
    out.scales.resize(static_cast<size_t>(layout.group_count), 1.0f);
    if (!spec.symmetric) {
        out.zero_points.resize(static_cast<size_t>(layout.group_count), 0);
    }
    if (layout.group_count == 0) return Status::success();

    for (int64_t g = 0; g < layout.group_count; ++g) {
        GroupRange range;
        s = group_range(spec, rows, cols, g, range);
        if (!s.ok()) return s;
        const int64_t r0 = (range.row < 0) ? 0 : range.row;
        const int64_t r1 = (range.row < 0) ? rows : range.row + 1;
        float minv = std::numeric_limits<float>::infinity();
        float maxv = -std::numeric_limits<float>::infinity();
        bool any = false;
        for (int64_t r = r0; r < r1; ++r) {
            const float* rowp = src + r * cols;
            for (int64_t c = range.col_begin; c < range.col_end; ++c) {
                float v = rowp[c];
                if (!std::isfinite(v)) v = 0.0f;
                if (v < minv) minv = v;
                if (v > maxv) maxv = v;
                any = true;
            }
        }
        if (!any) {
            minv = 0.0f;
            maxv = 0.0f;
        }
        float scale = 1.0f;
        int32_t zp = 0;
        if (spec.symmetric || spec.codec == CodecId::BlockFp) {
            const float max_abs = std::max(std::fabs(minv), std::fabs(maxv));
            if (max_abs > 0.0f && std::isfinite(max_abs) && traits.qmax > 0) {
                scale = max_abs / static_cast<float>(traits.qmax);
            }
        } else {
            const float rmin = std::min(0.0f, minv);
            const float rmax = std::max(0.0f, maxv);
            const float range = rmax - rmin;
            if (range > 0.0f && std::isfinite(range)) {
                const int32_t span = traits.qmax - traits.qmin;
                scale = range / static_cast<float>(span);
                if (scale > 0.0f && std::isfinite(scale)) {
                    const float zp_f =
                        static_cast<float>(traits.qmin) - round_half_even(rmin / scale);
                    float zpc = zp_f;
                    if (zpc < static_cast<float>(traits.qmin)) zpc = static_cast<float>(traits.qmin);
                    if (zpc > static_cast<float>(traits.qmax)) zpc = static_cast<float>(traits.qmax);
                    zp = static_cast<int32_t>(round_half_even(zpc));
                }
            }
        }
        float rounded_scale = scale;
        if (!round_scale_to_storage(spec.scale_format, scale, rounded_scale)) {
            return Status::error(StatusCode::Numerical,
                                 "scale cannot be represented in scale format");
        }
        out.scales[static_cast<size_t>(g)] = rounded_scale;
        if (!spec.symmetric) {
            out.zero_points[static_cast<size_t>(g)] = zp;
        }
    }
    return Status::success();
}

// ---------------------------------------------------------------------------
// Quantize / dequantize
// ---------------------------------------------------------------------------

Status quantize_tensor_with_params(const float* src, int64_t rows, int64_t cols,
                                   const CodecSpec& spec,
                                   const QuantizationParams& params,
                                   QuantizedTensor& out,
                                   float* max_abs_error) {
    TensorLayout layout;
    Status s = compute_tensor_layout(spec, rows, cols, layout);
    if (!s.ok()) return s;
    s = validate_quant_params(spec, layout.group_count, params);
    if (!s.ok()) return s;
    if (layout.payload_bytes > 0 && src == nullptr) {
        return Status::error(StatusCode::InvalidArgument, "null source buffer");
    }
    out.spec = spec;
    out.rows = rows;
    out.cols = cols;
    out.payload.assign(static_cast<size_t>(layout.payload_bytes), 0);
    s = encode_scales(spec, params.scales, out.scales);
    if (!s.ok()) return s;
    s = encode_zero_points(spec, params.zero_points, out.zero_points);
    if (!s.ok()) return s;
    // Quantize against the exact stored (possibly rounded) scale and zp values.
    std::vector<float> stored_scales;
    s = decode_scales(spec, out.scales.data(), out.scales.size(),
                      layout.scale_count, stored_scales);
    if (!s.ok()) return s;
    std::vector<int32_t> stored_zps;
    if (!spec.symmetric) {
        s = decode_zero_points(spec, out.zero_points.data(), out.zero_points.size(),
                               layout.zero_point_count, stored_zps);
        if (!s.ok()) return s;
    }
    if (rows == 0 || cols == 0) {
        if (max_abs_error != nullptr) *max_abs_error = 0.0f;
        return Status::success();
    }
    const uint8_t bits = codec_code_bits(spec);
    const CodecTraits traits = codec_traits(spec);
    const int64_t gpr = layout.groups_per_row;
    float max_err = 0.0f;
    for (int64_t r = 0; r < rows; ++r) {
        uint8_t* rowptr = out.payload.data() + static_cast<size_t>(r * layout.row_payload_stride);
        const float* src_row = src + r * cols;
        for (int64_t gslot = 0; gslot < gpr; ++gslot) {
            int64_t gidx = 0;
            int64_t cb = 0;
            int64_t ce = cols;
            if (spec.granularity == Granularity::PerTensor) {
                gidx = 0;
                cb = 0;
                ce = cols;
            } else if (spec.granularity == Granularity::PerChannel) {
                gidx = r;
                cb = 0;
                ce = cols;
            } else {
                gidx = r * gpr + gslot;
                cb = gslot * static_cast<int64_t>(spec.group_size);
                ce = std::min<int64_t>(
                    cb + static_cast<int64_t>(spec.group_size), cols);
            }
            const float scale = stored_scales[static_cast<size_t>(gidx)];
            const int32_t zp = spec.symmetric ? 0 : stored_zps[static_cast<size_t>(gidx)];
            for (int64_t c = cb; c < ce; ++c) {
                float x = src_row[c];
                if (!std::isfinite(x)) x = 0.0f;
                const float qr = x / scale;
                float qf = 0.0f;
                if (!std::isfinite(qr)) {
                    qf = qr < 0.0f ? static_cast<float>(traits.qmin)
                                   : static_cast<float>(traits.qmax);
                } else {
                    qf = round_half_even(qr);
                    if (!spec.symmetric) qf += static_cast<float>(zp);
                }
                int32_t q = 0;
                if (qf <= static_cast<float>(traits.qmin)) {
                    q = traits.qmin;
                } else if (qf >= static_cast<float>(traits.qmax)) {
                    q = traits.qmax;
                } else {
                    q = static_cast<int32_t>(qf);
                }
                const uint32_t raw = encode_twos_complement(q, bits);
                write_packed_bits(rowptr, static_cast<uint64_t>(c) * bits, bits, raw);
                if (max_abs_error != nullptr) {
                    const float xhat =
                        static_cast<float>(q - (spec.symmetric ? 0 : zp)) * scale;
                    const float err = std::fabs(x - xhat);
                    if (err > max_err) max_err = err;
                }
            }
        }
    }
    if (max_abs_error != nullptr) *max_abs_error = max_err;
    return Status::success();
}

Status quantize_tensor(const float* src, int64_t rows, int64_t cols,
                       const CodecSpec& spec, QuantizedTensor& out) {
    QuantizationParams params;
    Status s = compute_quant_params(spec, rows, cols, src, params);
    if (!s.ok()) return s;
    return quantize_tensor_with_params(src, rows, cols, spec, params, out, nullptr);
}

QuantizedMatrixRef make_ref(const QuantizedTensor& t) {
    QuantizedMatrixRef ref;
    ref.spec = t.spec;
    ref.rows = t.rows;
    ref.cols = t.cols;
    ref.layout = WeightLayout::Sequential;
    ref.payload = t.payload.data();
    ref.payload_size = t.payload.size();
    ref.scales = t.scales.data();
    ref.scales_size = t.scales.size();
    ref.zero_points = t.zero_points.data();
    ref.zero_points_size = t.zero_points.size();
    return ref;
}

Status validate_ref(const QuantizedMatrixRef& ref) {
    TensorLayout layout;
    Status s = compute_tensor_layout(ref.spec, ref.rows, ref.cols, layout);
    if (!s.ok()) return s;
    int64_t need_payload = 0;
    s = layout_payload_bytes(ref.spec, ref.rows, ref.cols, ref.layout, need_payload);
    if (!s.ok()) return s;
    if (ref.payload_size != static_cast<size_t>(need_payload)) {
        return Status::error(StatusCode::BufferTooSmall,
                             "payload size does not match codec/layout");
    }
    if (ref.scales_size != static_cast<size_t>(layout.scale_bytes)) {
        return Status::error(StatusCode::BufferTooSmall,
                             "scale buffer size does not match layout");
    }
    if (ref.zero_points_size != static_cast<size_t>(layout.zero_point_bytes)) {
        return Status::error(StatusCode::BufferTooSmall,
                             "zero-point buffer size does not match layout");
    }
    if (need_payload > 0 && ref.payload == nullptr) {
        return Status::error(StatusCode::InvalidArgument, "null payload");
    }
    if (layout.scale_bytes > 0 && ref.scales == nullptr) {
        return Status::error(StatusCode::InvalidArgument, "null scales");
    }
    if (layout.zero_point_bytes > 0 && ref.zero_points == nullptr) {
        return Status::error(StatusCode::InvalidArgument, "null zero points");
    }
    return Status::success();
}

Status code_at(const QuantizedMatrixRef& ref, int64_t row, int64_t col,
               int32_t& out_code) {
    Status s = validate_ref(ref);
    if (!s.ok()) return s;
    if (row < 0 || row >= ref.rows || col < 0 || col >= ref.cols) {
        return Status::error(StatusCode::OutOfRange, "element index out of range");
    }
    const uint8_t bits = codec_code_bits(ref.spec);
    uint64_t bit_offset = 0;
    if (ref.layout == WeightLayout::Sequential) {
        const int64_t stride = packed_row_stride(ref.spec, ref.cols);
        bit_offset = (static_cast<uint64_t>(row) * static_cast<uint64_t>(stride)) * 8u +
                     static_cast<uint64_t>(col) * bits;
    } else {
        const int64_t slot = packed_slot_index(ref.layout, row, col, ref.cols);
        bit_offset = static_cast<uint64_t>(slot) * bits;
    }
    const uint32_t raw = read_packed_bits(ref.payload, bit_offset, bits);
    out_code = sign_extend_bits(raw, bits);
    return Status::success();
}

Status read_group_params(const QuantizedMatrixRef& ref, int64_t group_index,
                         float& scale, int32_t& zero_point) {
    TensorLayout layout;
    Status s = compute_tensor_layout(ref.spec, ref.rows, ref.cols, layout);
    if (!s.ok()) return s;
    if (group_index < 0 || group_index >= layout.group_count) {
        return Status::error(StatusCode::OutOfRange, "group index out of range");
    }
    const size_t sb = scale_format_bytes(ref.spec.scale_format);
    std::vector<float> sv;
    s = decode_scales(ref.spec,
                      ref.scales + static_cast<size_t>(group_index) * sb,
                      sb, 1, sv);
    if (!s.ok()) return s;
    scale = sv[0];
    zero_point = 0;
    if (!ref.spec.symmetric) {
        const size_t zb = zero_point_format_bytes(ref.spec.zero_point_format);
        std::vector<int32_t> zv;
        s = decode_zero_points(ref.spec,
                               ref.zero_points + static_cast<size_t>(group_index) * zb,
                               zb, 1, zv);
        if (!s.ok()) return s;
        zero_point = zv[0];
    }
    return Status::success();
}

Status dequantize_ref(const QuantizedMatrixRef& ref, float* out) {
    Status s = validate_ref(ref);
    if (!s.ok()) return s;
    TensorLayout layout;
    s = compute_tensor_layout(ref.spec, ref.rows, ref.cols, layout);
    if (!s.ok()) return s;
    if (ref.rows == 0 || ref.cols == 0) return Status::success();
    if (out == nullptr) {
        return Status::error(StatusCode::InvalidArgument, "null output buffer");
    }
    std::vector<float> scales;
    s = decode_scales(ref.spec, ref.scales, ref.scales_size,
                      layout.scale_count, scales);
    if (!s.ok()) return s;
    std::vector<int32_t> zps;
    if (!ref.spec.symmetric) {
        s = decode_zero_points(ref.spec, ref.zero_points, ref.zero_points_size,
                               layout.zero_point_count, zps);
        if (!s.ok()) return s;
    }
    const uint8_t bits = codec_code_bits(ref.spec);
    const int64_t gpr = layout.groups_per_row;
    if (ref.layout == WeightLayout::Sequential) {
        const int64_t stride = packed_row_stride(ref.spec, ref.cols);
        for (int64_t r = 0; r < ref.rows; ++r) {
            const uint8_t* rowptr =
                ref.payload + static_cast<size_t>(r * stride);
            float* out_row = out + r * ref.cols;
            for (int64_t gslot = 0; gslot < gpr; ++gslot) {
                int64_t gidx = 0;
                int64_t cb = 0;
                int64_t ce = ref.cols;
                if (ref.spec.granularity == Granularity::PerTensor) {
                    gidx = 0;
                    cb = 0;
                    ce = ref.cols;
                } else if (ref.spec.granularity == Granularity::PerChannel) {
                    gidx = r;
                    cb = 0;
                    ce = ref.cols;
                } else {
                    gidx = r * gpr + gslot;
                    cb = gslot * static_cast<int64_t>(ref.spec.group_size);
                    ce = std::min<int64_t>(
                        cb + static_cast<int64_t>(ref.spec.group_size), ref.cols);
                }
                const float scale = scales[static_cast<size_t>(gidx)];
                const int32_t zp =
                    ref.spec.symmetric ? 0 : zps[static_cast<size_t>(gidx)];
                const float zp_f = static_cast<float>(zp);
                for (int64_t c = cb; c < ce; ++c) {
                    const uint32_t raw = read_packed_bits(
                        rowptr, static_cast<uint64_t>(c) * bits, bits);
                    const int32_t q = sign_extend_bits(raw, bits);
                    out_row[c] =
                        (static_cast<float>(q) - zp_f) * scale;
                }
            }
        }
        return Status::success();
    }
    // Packed kernel layouts: decode each logical element through its slot.
    for (int64_t r = 0; r < ref.rows; ++r) {
        float* out_row = out + r * ref.cols;
        for (int64_t gslot = 0; gslot < gpr; ++gslot) {
            int64_t gidx = 0;
            int64_t cb = 0;
            int64_t ce = ref.cols;
            if (ref.spec.granularity == Granularity::PerTensor) {
                gidx = 0;
                cb = 0;
                ce = ref.cols;
            } else if (ref.spec.granularity == Granularity::PerChannel) {
                gidx = r;
                cb = 0;
                ce = ref.cols;
            } else {
                gidx = r * gpr + gslot;
                cb = gslot * static_cast<int64_t>(ref.spec.group_size);
                ce = std::min<int64_t>(
                    cb + static_cast<int64_t>(ref.spec.group_size), ref.cols);
            }
            const float scale = scales[static_cast<size_t>(gidx)];
            const int32_t zp =
                ref.spec.symmetric ? 0 : zps[static_cast<size_t>(gidx)];
            const float zp_f = static_cast<float>(zp);
            for (int64_t c = cb; c < ce; ++c) {
                const int64_t slot = packed_slot_index(ref.layout, r, c, ref.cols);
                const uint64_t bit_offset = static_cast<uint64_t>(slot) * bits;
                const uint32_t raw = read_packed_bits(ref.payload, bit_offset, bits);
                const int32_t q = sign_extend_bits(raw, bits);
                out_row[c] = (static_cast<float>(q) - zp_f) * scale;
            }
        }
    }
    return Status::success();
}

Status dequantize_tensor(const QuantizedTensor& src, float* out) {
    return dequantize_ref(make_ref(src), out);
}

// ---------------------------------------------------------------------------
// Activation quantization
// ---------------------------------------------------------------------------

Status quantize_activation_int8(const float* src, int64_t rows, int64_t cols,
                                QuantizedActivation& out) {
    if (rows < 0 || cols < 0) {
        return Status::error(StatusCode::InvalidArgument, "negative activation shape");
    }
    if (rows > 0 && cols > 0 && src == nullptr) {
        return Status::error(StatusCode::InvalidArgument, "null activation source");
    }
    out = QuantizedActivation{};
    out.rows = rows;
    out.cols = cols;
    int64_t n = 0;
    if (!checked_mul_i64(rows, cols, n) ||
        static_cast<uint64_t>(n) > std::numeric_limits<size_t>::max()) {
        return Status::error(StatusCode::Overflow, "activation size overflow");
    }
    out.data.assign(static_cast<size_t>(n), 0);
    out.row_scales.assign(static_cast<size_t>(rows), 1.0f);
    if (rows == 0 || cols == 0) return Status::success();
    for (int64_t r = 0; r < rows; ++r) {
        const float* rowp = src + r * cols;
        float max_abs = 0.0f;
        for (int64_t c = 0; c < cols; ++c) {
            float v = rowp[c];
            if (!std::isfinite(v)) v = 0.0f;
            const float a = std::fabs(v);
            if (a > max_abs) max_abs = a;
        }
        const float scale = max_abs > 0.0f ? (max_abs / 127.0f) : 1.0f;
        out.row_scales[static_cast<size_t>(r)] = scale;
        int8_t* dst = out.data.data() + r * cols;
        for (int64_t c = 0; c < cols; ++c) {
            float v = rowp[c];
            if (!std::isfinite(v)) v = 0.0f;
            float qf = round_half_even(v / scale);
            if (qf < -127.0f) qf = -127.0f;
            if (qf > 127.0f) qf = 127.0f;
            dst[c] = static_cast<int8_t>(qf);
        }
    }
    return Status::success();
}

Status dequantize_activation_int8(const QuantizedActivation& src, float* out) {
    if (src.rows < 0 || src.cols < 0) {
        return Status::error(StatusCode::InvalidArgument, "negative activation shape");
    }
    int64_t n = 0;
    if (!checked_mul_i64(src.rows, src.cols, n) ||
        static_cast<uint64_t>(n) > std::numeric_limits<size_t>::max()) {
        return Status::error(StatusCode::Overflow, "activation size overflow");
    }
    if (src.data.size() != static_cast<size_t>(n) ||
        src.row_scales.size() != static_cast<size_t>(src.rows)) {
        return Status::error(StatusCode::ShapeMismatch,
                             "activation buffers do not match shape");
    }
    if (n > 0 && out == nullptr) {
        return Status::error(StatusCode::InvalidArgument, "null activation output");
    }
    for (int64_t r = 0; r < src.rows; ++r) {
        const float scale = src.row_scales[static_cast<size_t>(r)];
        if (!(scale > 0.0f) || !std::isfinite(scale)) {
            return Status::error(StatusCode::Numerical,
                                 "activation row scale must be positive finite");
        }
        if (src.cols == 0) continue;
        const int8_t* rowp = src.data.data() + r * src.cols;
        float* outp = out + r * src.cols;
        for (int64_t c = 0; c < src.cols; ++c) {
            outp[c] = static_cast<float>(rowp[c]) * scale;
        }
    }
    return Status::success();
}

}  // namespace quant
}  // namespace qwan
