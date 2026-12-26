#include "tensor_v3.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <sstream>

namespace qbin {
namespace tensors {
namespace v3 {

namespace {

bool read_bits_le(const uint8_t* data, uint64_t data_size, uint64_t bitpos,
                  uint32_t bits, uint64_t& out) noexcept {
    if (bits == 0 || bits > 64) return false;
    if (bitpos > data_size * 8 || bits > data_size * 8 - bitpos) return false;
    out = 0;
    if ((bits & 7u) == 0 && (bitpos & 7u) == 0) {
        const uint64_t bytepos = bitpos / 8;
        for (uint32_t k = 0; k < bits / 8; ++k) {
            out |= static_cast<uint64_t>(data[bytepos + k]) << (8 * k);
        }
        return true;
    }
    for (uint32_t k = 0; k < bits; ++k) {
        const uint64_t b = bitpos + k;
        const uint64_t bit = (data[b / 8] >> (b & 7u)) & 1u;
        out |= bit << k;
    }
    return true;
}

int64_t sign_extend(uint64_t raw, uint32_t bits) noexcept {
    if (bits >= 64) return static_cast<int64_t>(raw);
    const uint64_t sign = 1ull << (bits - 1);
    if (raw & sign) {
        const uint64_t mask = (1ull << bits) - 1ull;
        raw |= ~mask;
    }
    return static_cast<int64_t>(raw);
}

uint64_t row_major_channel(const TensorDescV3& d, uint64_t elems,
                           uint64_t row_major_index,
                           const TensorLayoutV3& layout) noexcept {
    const uint8_t sf = d.quant_scheme;
    if (sf == quant_scheme::kPerTensorAffine || sf == quant_scheme::kPerTensorSymmetric)
        return 0;
    if (sf == quant_scheme::kPerChannelAffine || sf == quant_scheme::kPerChannelSymmetric) {
        uint64_t stride_axis = 1;
        for (uint8_t k = static_cast<uint8_t>(d.quant_axis + 1); k < d.rank; ++k)
            stride_axis *= d.dims[k];
        return (row_major_index / stride_axis) % d.dims[d.quant_axis];
    }
    if (sf == quant_scheme::kPerExpertAffine) {
        const uint64_t per = elems / d.dims[0];
        return row_major_index / per;
    }
    // Per-group / block-fp schemes: contiguous groups along the last axis.
    const uint64_t cols = layout.row_elems;
    const uint64_t row = row_major_index / cols;
    const uint64_t col = row_major_index % cols;
    return row * layout.groups_per_row + col / d.quant_group_size;
}

}  // namespace

V3Status validate_quant_values(const TensorDescV3& d, const TensorLayoutV3& layout,
                               const uint8_t* scales, uint64_t scales_size,
                               const uint8_t* zero_points, uint64_t zero_points_size) {
    if (!layout.has_scales) {
        if (scales_size != 0 || zero_points_size != 0)
            return V3Status::error("bad_quant", "unexpected quant arrays for unquantized scheme");
        return V3Status::ok();
    }
    uint32_t sw = 0, zw = 0;
    if (!scale_width_for_format(d.scale_format, sw))
        return V3Status::error("bad_quant", "invalid scale_format");
    uint64_t expected_ss = 0;
    if (!checked_mul(layout.scale_count, sw, expected_ss) || expected_ss != scales_size ||
        expected_ss != layout.scales_size)
        return V3Status::error("bad_quant", "scales_size does not match scale_count * width");
    if (scales_size > 0 && !scales)
        return V3Status::error("bad_quant", "null scale array");
    for (uint64_t i = 0; i < layout.scale_count; ++i) {
        const uint8_t* p = scales + i * sw;
        switch (d.scale_format) {
            case scale_format::kF32: {
                const uint32_t bits = rd32(p);
                const uint32_t exp = (bits >> 23) & 0xFFu;
                if ((bits & 0x80000000u) != 0 || exp == 0 || exp == 0xFFu)
                    return V3Status::error("bad_quant", "f32 scale must be finite positive normal");
                break;
            }
            case scale_format::kF16: {
                const uint16_t bits = rd16(p);
                const uint16_t exp = (bits >> 10) & 0x1Fu;
                if ((bits & 0x8000u) != 0 || exp == 0 || exp == 0x1Fu)
                    return V3Status::error("bad_quant", "f16 scale must be finite positive normal");
                break;
            }
            case scale_format::kE8M0:
                if (p[0] == 255)
                    return V3Status::error("bad_quant", "e8m0 scale byte 255 is invalid");
                break;
            default:
                return V3Status::error("bad_quant", "invalid scale format");
        }
    }
    if (!layout.has_zero_points) {
        if (zero_points_size != 0)
            return V3Status::error("bad_quant", "unexpected zero point array");
        return V3Status::ok();
    }
    if (!zero_width_for_format(d.zero_format, zw) || d.zero_format == zero_format::kF16)
        return V3Status::error("bad_quant", "invalid zero_format");
    uint64_t expected_zs = 0;
    if (!checked_mul(layout.zero_count, zw, expected_zs) || expected_zs != zero_points_size ||
        expected_zs != layout.zero_points_size || layout.zero_count != layout.scale_count)
        return V3Status::error("bad_quant", "zero_points_size does not match count * width");
    if (zero_points_size > 0 && !zero_points)
        return V3Status::error("bad_quant", "null zero point array");
    const int32_t qmin = dtype_qmin(d.dtype), qmax = dtype_qmax(d.dtype);
    for (uint64_t i = 0; i < layout.zero_count; ++i) {
        const int32_t v = decode_zero_point_value(d.zero_format, zero_points + i * zw);
        if (qmax == 0 || v < qmin || v > qmax)
            return V3Status::error("bad_quant", "zero point outside storage dtype range");
        if (d.zero_format == zero_format::kI8 && (v < -128 || v > 127))
            return V3Status::error("bad_quant", "zero point not representable in i8");
        if (d.zero_format == zero_format::kI16 && (v < -32768 || v > 32767))
            return V3Status::error("bad_quant", "zero point not representable in i16");
    }
    return V3Status::ok();
}

// ---------------------------------------------------------------------------
// Builder: pack / quantize f32 source into a tensor record
// ---------------------------------------------------------------------------

V3Status quantize_f32_to_record(const std::vector<uint64_t>& shape,
                                uint16_t dtype, uint8_t scheme, uint8_t axis,
                                uint32_t group_size, uint8_t scale_fmt, uint8_t zero_fmt,
                                uint8_t storage_flags, uint32_t name_str,
                                const float* src, uint64_t src_count,
                                TensorRecordV3& rec) {
    rec = TensorRecordV3();
    if (shape.empty() || shape.size() > 8)
        return V3Status::error("bad_tensor", "shape rank must be 1..8");
    TensorDescV3& d = rec.desc;
    d.name_str = name_str;
    d.dtype = dtype;
    d.layout = 0;
    d.rank = static_cast<uint8_t>(shape.size());
    for (size_t i = 0; i < shape.size(); ++i) d.dims[i] = shape[i];
    d.quant_scheme = scheme;
    d.quant_axis = axis;
    d.quant_group_size = group_size;
    d.scale_format = scale_fmt;
    d.zero_format = zero_fmt;
    d.storage_flags = static_cast<uint8_t>(storage_flags & storage_flag::kKnownMask);
    d.sparse_entry = 0xFFFFFFFFu;
    d.prefetch_priority = 0xFFFFFFFFu;
    d.stream_order = 0xFFFFFFFFFFFFFFFFull;
    d.expert_id = 0xFFFFFFFFu;
    d.moe_layer_id = 0xFFFFFFFFu;
    d.codec_flags = 0;
    if (scheme == quant_scheme::kPerExpertAffine) d.codec_flags |= codec_flag::kPerExpert;
    if (scheme == quant_scheme::kBlockFp) d.codec_flags |= codec_flag::kBlockFp;
    if (scheme >= quant_scheme::kPerGroupSymmetric && scheme <= quant_scheme::kPerTensorSymmetric)
        d.codec_flags |= codec_flag::kSymmetric;
    if (scheme == quant_scheme::kNone) {
        d.scale_format = 0;
        d.zero_format = 0;
        d.quant_group_size = 0;
        d.quant_axis = 0;
        d.storage_flags &= static_cast<uint8_t>(~storage_flag::kHasZeroPoints);
    } else if (scheme >= quant_scheme::kPerGroupSymmetric &&
               scheme <= quant_scheme::kPerTensorSymmetric) {
        d.storage_flags &= static_cast<uint8_t>(~storage_flag::kHasZeroPoints);
    } else if (scheme == quant_scheme::kBlockFp) {
        if (zero_fmt == zero_format::kNone)
            d.storage_flags &= static_cast<uint8_t>(~storage_flag::kHasZeroPoints);
        else
            d.storage_flags |= storage_flag::kHasZeroPoints;
    } else {
        d.storage_flags |= storage_flag::kHasZeroPoints;
    }

    TensorLayoutV3 layout;
    V3Status st = compute_tensor_layout(d, layout, 2);
    if (!st) return st;
    if (src_count != layout.elems)
        return V3Status::error("bad_tensor", "source element count does not match shape");
    if (layout.elems > 0 && !src)
        return V3Status::error("bad_tensor", "null source values");

    if (scheme == quant_scheme::kNone) {
        uint32_t bits = 0;
        bool is_float = false, is_signed = false;
        const char* dname = nullptr;
        dtype_info(dtype, bits, is_float, is_signed, dname);
        if (is_float) {
            if (bits == 32 && (dtype == static_cast<uint16_t>(DTypeCode::kF32))) {
                rec.data.resize(static_cast<size_t>(layout.elems) * 4);
                for (uint64_t i = 0; i < layout.elems; ++i)
                    wr_f32(rec.data.data() + i * 4, src[i]);
            } else if (dtype == static_cast<uint16_t>(DTypeCode::kF16)) {
                rec.data.resize(static_cast<size_t>(layout.elems) * 2);
                for (uint64_t i = 0; i < layout.elems; ++i)
                    wr16(rec.data.data() + i * 2, f32_to_f16(src[i]));
            } else if (dtype == static_cast<uint16_t>(DTypeCode::kBF16)) {
                rec.data.resize(static_cast<size_t>(layout.elems) * 2);
                for (uint64_t i = 0; i < layout.elems; ++i)
                    wr16(rec.data.data() + i * 2, f32_to_bf16(src[i]));
            } else if (dtype == static_cast<uint16_t>(DTypeCode::kF8E4M3)) {
                rec.data.resize(static_cast<size_t>(layout.elems));
                for (uint64_t i = 0; i < layout.elems; ++i)
                    rec.data[i] = f32_to_f8_e4m3(src[i]);
            } else if (dtype == static_cast<uint16_t>(DTypeCode::kF8E5M2)) {
                rec.data.resize(static_cast<size_t>(layout.elems));
                for (uint64_t i = 0; i < layout.elems; ++i)
                    rec.data[i] = f32_to_f8_e5m2(src[i]);
            } else {
                return V3Status::error("bad_codec", "unsupported float dtype for raw pack");
            }
        } else {
            int32_t lo = 0, hi = 0;
            switch (dtype) {
                case static_cast<uint16_t>(DTypeCode::kI2): lo = -2; hi = 1; break;
                case static_cast<uint16_t>(DTypeCode::kI3): lo = -4; hi = 3; break;
                case static_cast<uint16_t>(DTypeCode::kI4): lo = -8; hi = 7; break;
                case static_cast<uint16_t>(DTypeCode::kI8): lo = -128; hi = 127; break;
                case static_cast<uint16_t>(DTypeCode::kI16): lo = -32768; hi = 32767; break;
                case static_cast<uint16_t>(DTypeCode::kU2): lo = 0; hi = 3; break;
                case static_cast<uint16_t>(DTypeCode::kU3): lo = 0; hi = 7; break;
                case static_cast<uint16_t>(DTypeCode::kU4): lo = 0; hi = 15; break;
                case static_cast<uint16_t>(DTypeCode::kU8): lo = 0; hi = 255; break;
                case static_cast<uint16_t>(DTypeCode::kU16): lo = 0; hi = 65535; break;
                case static_cast<uint16_t>(DTypeCode::kI32):
                case static_cast<uint16_t>(DTypeCode::kI64):
                    lo = std::numeric_limits<int32_t>::min();
                    hi = std::numeric_limits<int32_t>::max();
                    break;
                case static_cast<uint16_t>(DTypeCode::kU32):
                case static_cast<uint16_t>(DTypeCode::kU64):
                    lo = 0;
                    hi = std::numeric_limits<int32_t>::max();
                    break;
                default:
                    return V3Status::error("bad_codec", "unsupported integer dtype for raw pack");
            }
            std::vector<int32_t> vals(static_cast<size_t>(layout.elems), 0);
            for (uint64_t i = 0; i < layout.elems; ++i) {
                double x = std::isfinite(src[i]) ? static_cast<double>(src[i]) : 0.0;
                double r = round_half_even(x);
                if (r < lo) r = lo;
                if (r > hi) r = hi;
                vals[static_cast<size_t>(i)] = static_cast<int32_t>(r);
            }
            st = pack_integer_values(dtype, vals.data(), layout.elems, rec.data);
            if (!st) return st;
        }
        return V3Status::ok();
    }

    // Quantized schemes 1..8.
    bool symmetric_mode = false;
    if (scheme >= quant_scheme::kPerGroupSymmetric &&
        scheme <= quant_scheme::kPerTensorSymmetric)
        symmetric_mode = true;
    else if (scheme == quant_scheme::kBlockFp && zero_fmt == zero_format::kNone)
        symmetric_mode = true;

    const uint64_t count = layout.scale_count;
    const bool has_zp = layout.has_zero_points;
    std::vector<double> minv(static_cast<size_t>(count), 0.0);
    std::vector<double> maxv(static_cast<size_t>(count), 0.0);
    std::vector<uint8_t> seen(static_cast<size_t>(count), 0);
    for (uint64_t i = 0; i < layout.elems; ++i) {
        const uint64_t ch = row_major_channel(d, layout.elems, i, layout);
        if (ch >= count) return V3Status::error("bad_quant", "internal group index overflow");
        const double x = std::isfinite(src[i]) ? static_cast<double>(src[i]) : 0.0;
        if (!seen[static_cast<size_t>(ch)]) {
            minv[static_cast<size_t>(ch)] = x;
            maxv[static_cast<size_t>(ch)] = x;
            seen[static_cast<size_t>(ch)] = 1;
        } else {
            if (x < minv[static_cast<size_t>(ch)]) minv[static_cast<size_t>(ch)] = x;
            if (x > maxv[static_cast<size_t>(ch)]) maxv[static_cast<size_t>(ch)] = x;
        }
    }
    const int32_t qmin = dtype_qmin(dtype);
    const int32_t qmax = dtype_qmax(dtype);
    std::vector<double> scales(static_cast<size_t>(count), 1.0);
    std::vector<int32_t> zps(static_cast<size_t>(count), 0);
    for (uint64_t g = 0; g < count; ++g) {
        const double lo = seen[static_cast<size_t>(g)] ? minv[static_cast<size_t>(g)] : 0.0;
        const double hi = seen[static_cast<size_t>(g)] ? maxv[static_cast<size_t>(g)] : 0.0;
        if (symmetric_mode) {
            const double maxabs = std::max(std::fabs(lo), std::fabs(hi));
            double scale = 1.0;
            if (maxabs > 0.0) {
                const double target = maxabs / static_cast<double>(qmax);
                if (scale_fmt == scale_format::kE8M0) {
                    int e = 0;
                    const double m = std::frexp(target, &e);
                    int exp2 = (m <= 0.5) ? (e - 1) : e;  // ceil(log2(target))
                    if (exp2 < -127) exp2 = -127;
                    if (exp2 > 127) exp2 = 127;
                    scale = std::ldexp(1.0, exp2);
                } else {
                    scale = target;
                }
            }
            if (!(scale > 0.0) || !std::isfinite(scale)) scale = 1.0;
            scales[static_cast<size_t>(g)] = scale;
            zps[static_cast<size_t>(g)] = 0;
        } else {
            const double range = hi - lo;
            double scale = (range > 0.0 && std::isfinite(range))
                               ? range / static_cast<double>(qmax - qmin)
                               : 1.0;
            if (!(scale > 0.0) || !std::isfinite(scale)) scale = 1.0;
            double zpd = round_half_even(static_cast<double>(qmin) - lo / scale);
            double zlo = qmin, zhi = qmax;
            if (zero_fmt == zero_format::kI8) {
                zlo = std::max(zlo, -128.0);
                zhi = std::min(zhi, 127.0);
            } else if (zero_fmt == zero_format::kI16) {
                zlo = std::max(zlo, -32768.0);
                zhi = std::min(zhi, 32767.0);
            }
            if (zpd < zlo) zpd = zlo;
            if (zpd > zhi) zpd = zhi;
            scales[static_cast<size_t>(g)] = scale;
            zps[static_cast<size_t>(g)] = static_cast<int32_t>(zpd);
        }
    }
    st = encode_scales_array(scales, scale_fmt, rec.scales);
    if (!st) return st;
    if (has_zp) {
        st = encode_zero_points_array(zps, zero_fmt, rec.zero_points);
        if (!st) return st;
    }

    std::vector<int32_t> qvals(static_cast<size_t>(layout.elems), 0);
    const int32_t lo_q = symmetric_mode ? (qmin + 1) : qmin;
    const int32_t hi_q = qmax;
    for (uint64_t i = 0; i < layout.elems; ++i) {
        const uint64_t ch = row_major_channel(d, layout.elems, i, layout);
        const double scale = scales[static_cast<size_t>(ch)];
        const double x = std::isfinite(src[i]) ? static_cast<double>(src[i]) : 0.0;
        double q = round_half_even(x / scale);
        if (has_zp) q += static_cast<double>(zps[static_cast<size_t>(ch)]);
        if (q < lo_q) q = lo_q;
        if (q > hi_q) q = hi_q;
        qvals[static_cast<size_t>(i)] = static_cast<int32_t>(q);
    }
    st = pack_integer_values(dtype, qvals.data(), layout.elems, rec.data);
    if (!st) return st;
    return V3Status::ok();
}

// ---------------------------------------------------------------------------
// Dequantize / convert to row-major f32
// ---------------------------------------------------------------------------

V3Status dequantize_record_to_f32(const TensorDescV3& desc,
                                  const uint8_t* data, uint64_t data_size,
                                  const uint8_t* scales, uint64_t scales_size,
                                  const uint8_t* zero_points, uint64_t zero_points_size,
                                  std::vector<float>& out) {
    const uint32_t pv = desc.upgraded_from_v2 ? 1u : 2u;
    V3Status st = validate_tensor_descriptor(desc, pv, true);
    if (!st) return st;
    TensorLayoutV3 layout;
    st = compute_tensor_layout(desc, layout, pv);
    if (!st) return st;
    if ((desc.storage_flags & storage_flag::kSparseView) != 0 || desc.data_size == 0)
        return V3Status::error("bad_sparse", "sparse tensor must be read through sparse views");
    if (data_size != desc.data_size || scales_size != desc.scales_size ||
        zero_points_size != desc.zero_points_size)
        return V3Status::error("bad_tensor", "payload buffer sizes do not match descriptor");
    if (data_size > 0 && !data)
        return V3Status::error("bad_tensor", "null tensor data");
    st = validate_quant_values(desc, layout, scales, scales_size, zero_points, zero_points_size);
    if (!st) return st;

    std::vector<double> scale_vals;
    std::vector<int32_t> zp_vals;
    if (layout.has_scales) {
        st = decode_scales_array(scales, scales_size, desc.scale_format, layout.scale_count,
                                 scale_vals, true);
        if (!st) return st;
    }
    if (layout.has_zero_points) {
        st = decode_zero_points_array(zero_points, zero_points_size, desc.zero_format,
                                      layout.zero_count, zp_vals, desc.dtype, true);
        if (!st) return st;
    }

    uint32_t bits = 0;
    bool is_float = false, is_signed = false;
    const char* dname = nullptr;
    if (!dtype_info(desc.dtype, bits, is_float, is_signed, dname))
        return V3Status::error("bad_tensor", "invalid dtype");

    std::array<uint64_t, 8> rm_stride{};
    rm_stride[desc.rank - 1] = 1;
    for (size_t k = desc.rank - 1; k > 0; --k)
        rm_stride[k - 1] = rm_stride[k] * desc.dims[k];

    out.assign(static_cast<size_t>(layout.elems), 0.0f);
    for (uint64_t s = 0; s < layout.elems; ++s) {
        uint64_t i = s;
        if (desc.layout == 1) {
            // Map column-major storage linear index to row-major linear index.
            uint64_t rem = s;
            i = 0;
            for (uint8_t k = 0; k < desc.rank; ++k) {
                const uint64_t coord = rem % desc.dims[k];
                rem /= desc.dims[k];
                i += coord * rm_stride[k];
            }
        }
        uint64_t bitpos = 0;
        if (desc.layout == 0 && desc.storage_stride != 0) {
            const uint64_t row = s / layout.row_elems;
            const uint64_t col = s % layout.row_elems;
            bitpos = row * desc.storage_stride * 8 + col * bits;
        } else {
            bitpos = s * bits;
        }
        uint64_t raw = 0;
        if (!read_bits_le(data, data_size, bitpos, bits, raw))
            return V3Status::error("bad_codec", "tensor element read past data region");

        double value = 0.0;
        if (desc.quant_scheme != quant_scheme::kNone) {
            const int64_t q = is_signed ? sign_extend(raw, bits) : static_cast<int64_t>(raw);
            const uint64_t ch = row_major_channel(desc, layout.elems, i, layout);
            if (ch >= scale_vals.size())
                return V3Status::error("bad_quant", "quant channel index out of range");
            const int64_t zp = layout.has_zero_points ? zp_vals[ch] : 0;
            value = static_cast<double>(q - zp) * scale_vals[ch];
        } else if (is_float) {
            if (desc.dtype == static_cast<uint16_t>(DTypeCode::kF32)) {
                const uint32_t u = static_cast<uint32_t>(raw);
                float f;
                std::memcpy(&f, &u, sizeof(f));
                value = f;
            } else if (desc.dtype == static_cast<uint16_t>(DTypeCode::kF16)) {
                value = f16_to_f32(static_cast<uint16_t>(raw));
            } else if (desc.dtype == static_cast<uint16_t>(DTypeCode::kBF16)) {
                value = bf16_to_f32(static_cast<uint16_t>(raw));
            } else if (desc.dtype == static_cast<uint16_t>(DTypeCode::kF8E4M3)) {
                value = f8_e4m3_to_f32(static_cast<uint8_t>(raw));
            } else if (desc.dtype == static_cast<uint16_t>(DTypeCode::kF8E5M2)) {
                value = f8_e5m2_to_f32(static_cast<uint8_t>(raw));
            }
        } else {
            value = static_cast<double>(is_signed ? sign_extend(raw, bits)
                                                  : static_cast<int64_t>(raw));
        }
        out[static_cast<size_t>(i)] = static_cast<float>(value);
    }
    return V3Status::ok();
}

const char* quant_scheme_name(uint8_t scheme) noexcept {
    switch (scheme) {
        case quant_scheme::kNone: return "none";
        case quant_scheme::kPerTensorAffine: return "per_tensor_affine";
        case quant_scheme::kPerChannelAffine: return "per_channel_affine";
        case quant_scheme::kPerGroupAffine: return "per_group_affine";
        case quant_scheme::kPerExpertAffine: return "per_expert_affine";
        case quant_scheme::kBlockFp: return "block_fp";
        case quant_scheme::kPerGroupSymmetric: return "per_group_symmetric";
        case quant_scheme::kPerChannelSymmetric: return "per_channel_symmetric";
        case quant_scheme::kPerTensorSymmetric: return "per_tensor_symmetric";
        default: return "unknown";
    }
}

std::string describe_tensor(const TensorDescV3& d) {
    std::ostringstream os;
    uint32_t bits = 0;
    bool isf = false, iss = false;
    const char* nm = nullptr;
    dtype_info(d.dtype, bits, isf, iss, nm);
    os << "tensor[" << d.tensor_id << "] name_str=" << d.name_str << " dtype="
       << (nm ? nm : "?") << " shape=[";
    for (uint8_t i = 0; i < d.rank; ++i) {
        if (i) os << ",";
        os << d.dims[i];
    }
    os << "] layout=" << (d.layout == 0 ? "row" : "col")
       << " scheme=" << quant_scheme_name(d.quant_scheme)
       << " flags=0x" << std::hex << static_cast<unsigned>(d.storage_flags)
       << " codec=0x" << d.codec_flags << std::dec
       << " data(sec=" << d.data_section << ",off=" << d.data_offset
       << ",size=" << d.data_size << ")"
       << " scales(sec=" << d.scales_section << ",off=" << d.scales_offset
       << ",size=" << d.scales_size << ")"
       << " zp(sec=" << d.zero_points_section << ",off=" << d.zero_points_offset
       << ",size=" << d.zero_points_size << ")"
       << " stride=" << d.storage_stride << " bw=" << d.bandwidth_class
       << " prio=" << d.prefetch_priority
       << " chunk=[" << d.min_chunk_bytes << "," << d.max_chunk_bytes << "]"
       << " stream_order=" << d.stream_order;
    if (d.sparse_entry != 0xFFFFFFFFu) os << " sparse_entry=" << d.sparse_entry;
    if (d.expert_id != 0xFFFFFFFFu) os << " expert=" << d.expert_id << " layer=" << d.moe_layer_id;
    return os.str();
}

V3Status TensorViewV3::dequantize_to_f32(std::vector<float>& out) const {
    if (!valid) return V3Status::error("bad_tensor", "invalid tensor view");
    return dequantize_record_to_f32(desc, data, data_size, scales, scales_size,
                                    zero_points, zero_points_size, out);
}

}  // namespace v3
}  // namespace tensors
}  // namespace qbin
