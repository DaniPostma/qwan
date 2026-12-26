#include "tensor_v3.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <map>

namespace qbin {
namespace tensors {
namespace v3 {

// ---------------------------------------------------------------------------
// Packed integer codecs (section 11.3)
// ---------------------------------------------------------------------------

void pack_i4_values(const int32_t* values, uint64_t count, uint8_t* out) noexcept {
    const uint64_t bytes = (count + 1) / 2;
    std::memset(out, 0, bytes);
    for (uint64_t i = 0; i < count; ++i) {
        const uint8_t nib = static_cast<uint8_t>(values[i] & 0x0F);
        out[i >> 1] |= static_cast<uint8_t>(nib << ((i & 1u) * 4u));
    }
}

void unpack_i4_values(const uint8_t* data, uint64_t count, int32_t* out) noexcept {
    for (uint64_t i = 0; i < count; ++i) {
        const uint8_t nib = (data[i >> 1] >> ((i & 1u) * 4u)) & 0x0Fu;
        out[i] = (nib & 0x08u) ? static_cast<int32_t>(nib) - 16 : static_cast<int32_t>(nib);
    }
}

void pack_u4_values(const int32_t* values, uint64_t count, uint8_t* out) noexcept {
    const uint64_t bytes = (count + 1) / 2;
    std::memset(out, 0, bytes);
    for (uint64_t i = 0; i < count; ++i) {
        const uint8_t nib = static_cast<uint8_t>(values[i] & 0x0F);
        out[i >> 1] |= static_cast<uint8_t>(nib << ((i & 1u) * 4u));
    }
}

void unpack_u4_values(const uint8_t* data, uint64_t count, int32_t* out) noexcept {
    for (uint64_t i = 0; i < count; ++i) {
        out[i] = static_cast<int32_t>((data[i >> 1] >> ((i & 1u) * 4u)) & 0x0Fu);
    }
}

void pack_i2_values(const int32_t* values, uint64_t count, uint8_t* out) noexcept {
    const uint64_t bytes = (count + 3) / 4;
    std::memset(out, 0, bytes);
    for (uint64_t i = 0; i < count; ++i) {
        const uint8_t v = static_cast<uint8_t>(values[i] & 0x03);
        out[i >> 2] |= static_cast<uint8_t>(v << ((i & 3u) * 2u));
    }
}

void unpack_i2_values(const uint8_t* data, uint64_t count, int32_t* out) noexcept {
    for (uint64_t i = 0; i < count; ++i) {
        const uint8_t v = (data[i >> 2] >> ((i & 3u) * 2u)) & 0x03u;
        out[i] = (v & 0x02u) ? static_cast<int32_t>(v) - 4 : static_cast<int32_t>(v);
    }
}

void pack_u2_values(const int32_t* values, uint64_t count, uint8_t* out) noexcept {
    const uint64_t bytes = (count + 3) / 4;
    std::memset(out, 0, bytes);
    for (uint64_t i = 0; i < count; ++i) {
        const uint8_t v = static_cast<uint8_t>(values[i] & 0x03);
        out[i >> 2] |= static_cast<uint8_t>(v << ((i & 3u) * 2u));
    }
}

void unpack_u2_values(const uint8_t* data, uint64_t count, int32_t* out) noexcept {
    for (uint64_t i = 0; i < count; ++i) {
        out[i] = static_cast<int32_t>((data[i >> 2] >> ((i & 3u) * 2u)) & 0x03u);
    }
}

namespace {

void pack_bits3(const int32_t* values, uint64_t count, uint8_t* out) noexcept {
    const uint64_t bytes = (3 * count + 7) / 8;
    std::memset(out, 0, bytes);
    for (uint64_t i = 0; i < count; ++i) {
        const uint8_t v = static_cast<uint8_t>(values[i] & 0x07);
        const uint64_t bit = 3 * i;
        for (uint32_t k = 0; k < 3; ++k) {
            if ((v >> k) & 1u) {
                const uint64_t b = bit + k;
                out[b >> 3] |= static_cast<uint8_t>(1u << (b & 7u));
            }
        }
    }
}

void unpack_bits3(const uint8_t* data, uint64_t count, int32_t* out, bool is_signed) noexcept {
    for (uint64_t i = 0; i < count; ++i) {
        const uint64_t bit = 3 * i;
        int32_t v = 0;
        for (uint32_t k = 0; k < 3; ++k) {
            const uint64_t b = bit + k;
            v |= static_cast<int32_t>((data[b >> 3] >> (b & 7u)) & 1u) << k;
        }
        if (is_signed && (v & 4)) v -= 8;
        out[i] = v;
    }
}

}  // namespace

void pack_i3_values(const int32_t* values, uint64_t count, uint8_t* out) noexcept {
    pack_bits3(values, count, out);
}

void unpack_i3_values(const uint8_t* data, uint64_t count, int32_t* out) noexcept {
    unpack_bits3(data, count, out, true);
}

void pack_u3_values(const int32_t* values, uint64_t count, uint8_t* out) noexcept {
    pack_bits3(values, count, out);
}

void unpack_u3_values(const uint8_t* data, uint64_t count, int32_t* out) noexcept {
    unpack_bits3(data, count, out, false);
}

V3Status pack_integer_values(uint16_t dtype, const int32_t* values, uint64_t count,
                             std::vector<uint8_t>& out) {
    if (count > 0 && !values) return V3Status::error("bad_codec", "null value source");
    bool ok = false;
    const uint64_t bytes = dtype_element_bytes(dtype, count, ok);
    if (!ok) return V3Status::error("bad_codec", "not an integer dtype or size overflow");
    out.assign(bytes, 0);
    uint8_t* p = out.empty() ? nullptr : out.data();
    auto check_range = [&](int32_t v, int32_t lo, int32_t hi) -> bool {
        return v >= lo && v <= hi;
    };
    switch (dtype) {
        case static_cast<uint16_t>(DTypeCode::kI2):
            for (uint64_t i = 0; i < count; ++i)
                if (!check_range(values[i], -2, 1)) return V3Status::error("bad_codec", "i2 value out of range");
            pack_i2_values(values, count, p);
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kU2):
            for (uint64_t i = 0; i < count; ++i)
                if (!check_range(values[i], 0, 3)) return V3Status::error("bad_codec", "u2 value out of range");
            pack_u2_values(values, count, p);
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kI3):
            for (uint64_t i = 0; i < count; ++i)
                if (!check_range(values[i], -4, 3)) return V3Status::error("bad_codec", "i3 value out of range");
            pack_i3_values(values, count, p);
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kU3):
            for (uint64_t i = 0; i < count; ++i)
                if (!check_range(values[i], 0, 7)) return V3Status::error("bad_codec", "u3 value out of range");
            pack_u3_values(values, count, p);
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kI4):
            for (uint64_t i = 0; i < count; ++i)
                if (!check_range(values[i], -8, 7)) return V3Status::error("bad_codec", "i4 value out of range");
            pack_i4_values(values, count, p);
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kU4):
            for (uint64_t i = 0; i < count; ++i)
                if (!check_range(values[i], 0, 15)) return V3Status::error("bad_codec", "u4 value out of range");
            pack_u4_values(values, count, p);
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kI8):
            for (uint64_t i = 0; i < count; ++i) {
                if (!check_range(values[i], -128, 127)) return V3Status::error("bad_codec", "i8 value out of range");
                out[i] = static_cast<uint8_t>(static_cast<int8_t>(values[i]));
            }
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kU8):
            for (uint64_t i = 0; i < count; ++i) {
                if (!check_range(values[i], 0, 255)) return V3Status::error("bad_codec", "u8 value out of range");
                out[i] = static_cast<uint8_t>(values[i]);
            }
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kI16):
            for (uint64_t i = 0; i < count; ++i) {
                if (!check_range(values[i], -32768, 32767)) return V3Status::error("bad_codec", "i16 value out of range");
                wr_i16(p + i * 2, static_cast<int16_t>(values[i]));
            }
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kU16):
            for (uint64_t i = 0; i < count; ++i) {
                if (!check_range(values[i], 0, 65535)) return V3Status::error("bad_codec", "u16 value out of range");
                wr16(p + i * 2, static_cast<uint16_t>(values[i]));
            }
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kI32):
            for (uint64_t i = 0; i < count; ++i) wr_i32(p + i * 4, values[i]);
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kU32):
            for (uint64_t i = 0; i < count; ++i) {
                if (values[i] < 0) return V3Status::error("bad_codec", "u32 value out of range");
                wr32(p + i * 4, static_cast<uint32_t>(values[i]));
            }
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kI64):
        case static_cast<uint16_t>(DTypeCode::kU64):
            for (uint64_t i = 0; i < count; ++i) {
                if (dtype == static_cast<uint16_t>(DTypeCode::kU64) && values[i] < 0)
                    return V3Status::error("bad_codec", "u64 value out of range");
                wr_i64(p + i * 8, static_cast<int64_t>(values[i]));
            }
            return V3Status::ok();
        default:
            return V3Status::error("bad_codec", "not an integer dtype");
    }
}

V3Status unpack_integer_values(uint16_t dtype, const uint8_t* data, uint64_t count,
                               std::vector<int32_t>& out) {
    bool ok = false;
    const uint64_t bytes = dtype_element_bytes(dtype, count, ok);
    if (!ok) return V3Status::error("bad_codec", "not an integer dtype or size overflow");
    if (bytes > 0 && !data) return V3Status::error("bad_codec", "null integer payload");
    out.assign(static_cast<size_t>(count), 0);
    switch (dtype) {
        case static_cast<uint16_t>(DTypeCode::kI2): unpack_i2_values(data, count, out.data()); return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kU2): unpack_u2_values(data, count, out.data()); return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kI3): unpack_i3_values(data, count, out.data()); return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kU3): unpack_u3_values(data, count, out.data()); return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kI4): unpack_i4_values(data, count, out.data()); return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kU4): unpack_u4_values(data, count, out.data()); return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kI8):
            for (uint64_t i = 0; i < count; ++i) out[i] = static_cast<int8_t>(data[i]);
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kU8):
            for (uint64_t i = 0; i < count; ++i) out[i] = data[i];
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kI16):
            for (uint64_t i = 0; i < count; ++i) out[i] = rd_i16(data + i * 2);
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kU16):
            for (uint64_t i = 0; i < count; ++i) out[i] = rd16(data + i * 2);
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kI32):
            for (uint64_t i = 0; i < count; ++i) out[i] = rd_i32(data + i * 4);
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kU32):
            for (uint64_t i = 0; i < count; ++i) {
                const uint32_t v = rd32(data + i * 4);
                if (v > 0x7FFFFFFFu) return V3Status::error("bad_codec", "u32 value exceeds int32 range");
                out[i] = static_cast<int32_t>(v);
            }
            return V3Status::ok();
        case static_cast<uint16_t>(DTypeCode::kI64):
        case static_cast<uint16_t>(DTypeCode::kU64):
            for (uint64_t i = 0; i < count; ++i) {
                const int64_t v = rd_i64(data + i * 8);
                if (v < std::numeric_limits<int32_t>::min() ||
                    v > std::numeric_limits<int32_t>::max())
                    return V3Status::error("bad_codec", "64-bit value exceeds int32 range");
                out[i] = static_cast<int32_t>(v);
            }
            return V3Status::ok();
        default:
            return V3Status::error("bad_codec", "not an integer dtype");
    }
}

// ---------------------------------------------------------------------------
// Scale / zero-point array codecs (section 11.4)
// ---------------------------------------------------------------------------

double decode_scale_value(uint8_t fmt, const uint8_t* p) noexcept {
    switch (fmt) {
        case scale_format::kF32: return static_cast<double>(rd_f32(p));
        case scale_format::kF16: return static_cast<double>(f16_to_f32(rd16(p)));
        case scale_format::kE8M0: return std::ldexp(1.0, static_cast<int>(p[0]) - 127);
        default: return 0.0;
    }
}

bool encode_e8m0_scale(double value, uint8_t& out) noexcept {
    if (!(value > 0.0) || !std::isfinite(value)) return false;
    int e = 0;
    const double m = std::frexp(value, &e);  // value = m * 2^e, m in [0.5, 1)
    int exp2 = (m >= 0.75) ? e : (e - 1);
    if (exp2 < -127 || exp2 > 127) return false;
    out = static_cast<uint8_t>(exp2 + 127);
    return out != 255;
}

bool encode_scale_value(uint8_t fmt, double value, uint8_t* out) noexcept {
    if (!std::isfinite(value) || !(value > 0.0)) return false;
    switch (fmt) {
        case scale_format::kF32: {
            const float f = static_cast<float>(value);
            if (!std::isfinite(f) || !(f > 0.0f)) return false;
            wr_f32(out, f);
            return true;
        }
        case scale_format::kF16: {
            const uint16_t h = f32_to_f16(static_cast<float>(value));
            if ((h & 0x7C00u) == 0x7C00u || h == 0) return false;
            wr16(out, h);
            return true;
        }
        case scale_format::kE8M0:
            return encode_e8m0_scale(value, out[0]);
        default:
            return false;
    }
}

int32_t decode_zero_point_value(uint8_t fmt, const uint8_t* p) noexcept {
    switch (fmt) {
        case zero_format::kI8: {
            int8_t v;
            std::memcpy(&v, p, 1);
            return v;
        }
        case zero_format::kI16: return rd_i16(p);
        case zero_format::kI32: return rd_i32(p);
        default: return 0;
    }
}

void encode_zero_point_value(uint8_t fmt, int32_t value, uint8_t* out) noexcept {
    switch (fmt) {
        case zero_format::kI8: {
            const int8_t v = static_cast<int8_t>(value);
            std::memcpy(out, &v, 1);
            break;
        }
        case zero_format::kI16: wr_i16(out, static_cast<int16_t>(value)); break;
        case zero_format::kI32: wr_i32(out, value); break;
        default: break;
    }
}

V3Status encode_scales_array(const std::vector<double>& scales, uint8_t fmt,
                             std::vector<uint8_t>& out) {
    uint32_t width = 0;
    if (!scale_width_for_format(fmt, width))
        return V3Status::error("bad_quant", "invalid scale format");
    uint64_t bytes = 0;
    if (!checked_mul(scales.size(), width, bytes) || bytes > (1ull << 31))
        return V3Status::error("bad_quant", "scale array too large");
    out.assign(static_cast<size_t>(bytes), 0);
    for (size_t i = 0; i < scales.size(); ++i) {
        if (!encode_scale_value(fmt, scales[i], out.data() + i * width))
            return V3Status::error("bad_quant", "invalid scale value (must be finite positive normal)");
    }
    return V3Status::ok();
}

V3Status decode_scales_array(const uint8_t* data, uint64_t size, uint8_t fmt,
                             uint64_t count, std::vector<double>& out,
                             bool require_positive) {
    uint32_t width = 0;
    if (!scale_width_for_format(fmt, width))
        return V3Status::error("bad_quant", "invalid scale format");
    uint64_t expected = 0;
    if (!checked_mul(count, width, expected) || expected != size)
        return V3Status::error("bad_quant", "scale array size mismatch");
    if (size > 0 && !data) return V3Status::error("bad_quant", "null scale data");
    out.assign(static_cast<size_t>(count), 0.0);
    for (uint64_t i = 0; i < count; ++i) {
        const uint8_t* p = data + i * width;
        if (fmt == scale_format::kE8M0 && p[0] == 255)
            return V3Status::error("bad_quant", "e8m0 byte 255 is invalid");
        const double v = decode_scale_value(fmt, p);
        if (require_positive && (!(v > 0.0) || !std::isfinite(v)))
            return V3Status::error("bad_quant", "scale must be finite positive");
        out[static_cast<size_t>(i)] = v;
    }
    return V3Status::ok();
}

V3Status encode_zero_points_array(const std::vector<int32_t>& zps, uint8_t fmt,
                                  std::vector<uint8_t>& out) {
    uint32_t width = 0;
    if (!zero_width_for_format(fmt, width) || fmt == zero_format::kNone ||
        fmt == zero_format::kF16)
        return V3Status::error("bad_quant", "invalid zero point format");
    uint64_t bytes = 0;
    if (!checked_mul(zps.size(), width, bytes) || bytes > (1ull << 31))
        return V3Status::error("bad_quant", "zero point array too large");
    out.assign(static_cast<size_t>(bytes), 0);
    for (size_t i = 0; i < zps.size(); ++i) {
        const int32_t v = zps[i];
        if (fmt == zero_format::kI8 && (v < -128 || v > 127))
            return V3Status::error("bad_quant", "zero point does not fit i8");
        if (fmt == zero_format::kI16 && (v < -32768 || v > 32767))
            return V3Status::error("bad_quant", "zero point does not fit i16");
        encode_zero_point_value(fmt, v, out.data() + i * width);
    }
    return V3Status::ok();
}

V3Status decode_zero_points_array(const uint8_t* data, uint64_t size, uint8_t fmt,
                                  uint64_t count, std::vector<int32_t>& out,
                                  uint16_t storage_dtype, bool range_check) {
    uint32_t width = 0;
    if (!zero_width_for_format(fmt, width) || fmt == zero_format::kNone ||
        fmt == zero_format::kF16)
        return V3Status::error("bad_quant", "invalid zero point format");
    uint64_t expected = 0;
    if (!checked_mul(count, width, expected) || expected != size)
        return V3Status::error("bad_quant", "zero point array size mismatch");
    if (size > 0 && !data) return V3Status::error("bad_quant", "null zero point data");
    out.assign(static_cast<size_t>(count), 0);
    const int32_t qmin = dtype_qmin(storage_dtype);
    const int32_t qmax = dtype_qmax(storage_dtype);
    for (uint64_t i = 0; i < count; ++i) {
        const int32_t v = decode_zero_point_value(fmt, data + i * width);
        if (range_check && qmax != 0 && (v < qmin || v > qmax))
            return V3Status::error("bad_quant", "zero point outside storage dtype range");
        out[static_cast<size_t>(i)] = v;
    }
    return V3Status::ok();
}

// ---------------------------------------------------------------------------
// Tensor directory (section 32, payload_version 2) encode / decode
// ---------------------------------------------------------------------------

namespace {

bool append_aligned(std::vector<uint8_t>& blob, const void* src, uint64_t size,
                    uint64_t alignment, uint64_t& off) {
    if (!is_power_of_two(alignment) || alignment < 64) return false;
    const uint64_t cur = blob.size();
    uint64_t padded = 0;
    if (!checked_align_up(cur, alignment, padded)) return false;
    if (padded > std::numeric_limits<size_t>::max()) return false;
    blob.resize(static_cast<size_t>(padded), 0);
    off = padded;
    const uint8_t* p = static_cast<const uint8_t*>(src);
    if (size > 0) {
        if (!p) return false;
        if (size > std::numeric_limits<size_t>::max() - blob.size()) return false;
        blob.insert(blob.end(), p, p + static_cast<size_t>(size));
    }
    return true;
}

}  // namespace

V3Status encode_tensor_bundle(std::vector<TensorRecordV3>& records,
                              std::vector<uint8_t>& directory_payload,
                              std::vector<uint8_t>& data_payload,
                              uint32_t data_section_id, uint64_t alignment) {
    if (!is_power_of_two(alignment) || alignment < 64 || alignment > kMaxAlignment)
        return V3Status::error("bad_tensor", "alignment must be a power of two in [64, 2^20]");
    if (records.size() > 0xFFFFFFFFull)
        return V3Status::error("bad_tensor", "too many tensor descriptors");
    std::stable_sort(records.begin(), records.end(),
                     [](const TensorRecordV3& a, const TensorRecordV3& b) {
                         return a.desc.name_str < b.desc.name_str;
                     });
    for (size_t i = 1; i < records.size(); ++i) {
        if (records[i].desc.name_str == records[i - 1].desc.name_str)
            return V3Status::error("bad_tensor", "duplicate tensor name string ID");
    }
    data_payload.clear();
    for (size_t idx = 0; idx < records.size(); ++idx) {
        TensorRecordV3& rec = records[idx];
        TensorDescV3& d = rec.desc;
        d.tensor_id = static_cast<uint32_t>(idx);
        TensorLayoutV3 layout;
        V3Status st = compute_tensor_layout(d, layout, 2);
        if (!st) return st;
        const bool sparse = (d.storage_flags & storage_flag::kSparseView) != 0;

        if (sparse && rec.data.empty()) {
            d.data_section = 0;
            d.data_offset = 0;
            d.data_size = 0;
            d.data_crc32c = 0;
        } else {
            if (rec.data.size() != layout.data_size)
                return V3Status::error("bad_tensor",
                                       "tensor data buffer size does not match dtype/shape formula");
            if (layout.data_size == 0) {
                d.data_section = 0;
                d.data_offset = 0;
                d.data_size = 0;
                d.data_crc32c = 0;
            } else {
                uint64_t off = 0;
                if (!append_aligned(data_payload, rec.data.data(), rec.data.size(), alignment, off))
                    return V3Status::error("bad_tensor", "failed to allocate tensor data region");
                d.data_section = data_section_id;
                d.data_offset = off;
                d.data_size = rec.data.size();
                d.data_crc32c = crc32c(rec.data.data(), rec.data.size());
            }
        }
        if (layout.has_scales) {
            if (rec.scales.size() != layout.scales_size)
                return V3Status::error("bad_quant", "scales buffer size mismatch");
            uint64_t off = 0;
            if (!append_aligned(data_payload, rec.scales.data(), rec.scales.size(), alignment, off))
                return V3Status::error("bad_quant", "failed to allocate scales region");
            d.scales_section = data_section_id;
            d.scales_offset = off;
            d.scales_size = rec.scales.size();
            d.scales_crc32c = crc32c(rec.scales.data(), rec.scales.size());
        } else {
            if (!rec.scales.empty())
                return V3Status::error("bad_quant", "scales supplied for unquantized tensor");
            d.scales_section = 0;
            d.scales_offset = 0;
            d.scales_size = 0;
            d.scales_crc32c = 0;
        }
        if (layout.has_zero_points) {
            if (rec.zero_points.size() != layout.zero_points_size)
                return V3Status::error("bad_quant", "zero points buffer size mismatch");
            uint64_t off = 0;
            if (!append_aligned(data_payload, rec.zero_points.data(), rec.zero_points.size(),
                                alignment, off))
                return V3Status::error("bad_quant", "failed to allocate zero point region");
            d.zero_points_section = data_section_id;
            d.zero_points_offset = off;
            d.zero_points_size = rec.zero_points.size();
            d.zp_crc32c = crc32c(rec.zero_points.data(), rec.zero_points.size());
        } else {
            if (!rec.zero_points.empty())
                return V3Status::error("bad_quant", "zero points supplied for scheme without them");
            d.zero_points_section = 0;
            d.zero_points_offset = 0;
            d.zero_points_size = 0;
            d.zp_crc32c = 0;
        }
        st = validate_quant_values(d, layout, rec.scales.data(), rec.scales.size(),
                                   rec.zero_points.data(), rec.zero_points.size());
        if (!st) return st;
        st = validate_tensor_descriptor(d, 2, true);
        if (!st) return st;
    }

    const uint64_t table_bytes = records.size() * static_cast<uint64_t>(kTensorDescSizeV3);
    uint64_t total = 0;
    if (!checked_add(kTensorDirHeaderSizeV3, table_bytes, total) ||
        total > std::numeric_limits<size_t>::max())
        return V3Status::error("bad_tensor", "tensor directory too large");
    directory_payload.assign(static_cast<size_t>(total), 0);
    uint8_t* hdr = directory_payload.data();
    wr32(hdr + 0, kMagicTensorDir);
    wr16(hdr + 4, kTensorVersionV3);
    wr16(hdr + 6, kTensorDirFlagLe);
    wr32(hdr + 8, static_cast<uint32_t>(records.size()));
    wr32(hdr + 12, kTensorDescSizeV3);
    // bytes 16..19 (header_crc32c) and 20..23 (table_crc32c) start zero.
    uint8_t* table = hdr + kTensorDirHeaderSizeV3;
    for (size_t i = 0; i < records.size(); ++i) {
        encode_tensor_desc_v3(records[i].desc, table + i * kTensorDescSizeV3);
    }
    wr32(hdr + 20, crc32c(table, static_cast<size_t>(table_bytes)));
    // Header CRC covers the full 48-byte header with field 16..19 zeroed.
    uint8_t hcopy[kTensorDirHeaderSizeV3];
    std::memcpy(hcopy, hdr, kTensorDirHeaderSizeV3);
    std::memset(hcopy + 16, 0, 4);
    wr32(hdr + 16, crc32c(hcopy, kTensorDirHeaderSizeV3));
    return V3Status::ok();
}

V3Status decode_tensor_directory(const uint8_t* payload, size_t size,
                                 uint32_t payload_version,
                                 std::vector<TensorDescV3>& descriptors) {
    descriptors.clear();
    if (!payload) return V3Status::error("bad_tensor", "null tensor directory payload");
    if (payload_version != 1 && payload_version != 2)
        return V3Status::error("unsupported_feature", "unsupported tensor directory payload version");

    if (payload_version == 2) {
        if (size < kTensorDirHeaderSizeV3)
            return V3Status::error("bad_tensor", "tensor directory header truncated");
        if (rd32(payload + 0) != kMagicTensorDir)
            return V3Status::error("bad_tensor", "tensor directory magic mismatch");
        if (rd16(payload + 4) != kTensorVersionV3)
            return V3Status::error("bad_tensor", "tensor directory version mismatch");
        if (rd16(payload + 6) != kTensorDirFlagLe)
            return V3Status::error("bad_tensor", "tensor directory flags must be LE=1");
        const uint32_t count = rd32(payload + 8);
        if (rd32(payload + 12) != kTensorDescSizeV3)
            return V3Status::error("bad_tensor", "descriptor_size must be 256");
        if (rd64(payload + 24) != 0 || rd64(payload + 32) != 0 || rd64(payload + 40) != 0)
            return V3Status::error("bad_tensor", "tensor directory reserved fields nonzero");
        uint8_t hcopy[kTensorDirHeaderSizeV3];
        std::memcpy(hcopy, payload, kTensorDirHeaderSizeV3);
        const uint32_t stored_hcrc = rd32(hcopy + 16);
        std::memset(hcopy + 16, 0, 4);
        if (crc32c(hcopy, kTensorDirHeaderSizeV3) != stored_hcrc)
            return V3Status::error("bad_integrity", "tensor directory header CRC32C mismatch");
        uint64_t table_bytes = 0;
        if (!checked_mul(count, static_cast<uint64_t>(kTensorDescSizeV3), table_bytes))
            return V3Status::error("bad_tensor", "tensor descriptor table overflow");
        uint64_t table_end = 0;
        if (!checked_add(kTensorDirHeaderSizeV3, table_bytes, table_end) || table_end > size)
            return V3Status::error("bad_tensor", "tensor descriptor table out of bounds");
        if (crc32c(payload + kTensorDirHeaderSizeV3, static_cast<size_t>(table_bytes)) !=
            rd32(payload + 20))
            return V3Status::error("bad_integrity", "tensor descriptor table CRC32C mismatch");
        for (uint64_t i = table_end; i < size; ++i) {
            if (payload[i] != 0)
                return V3Status::error("bad_tensor", "nonzero tensor directory trailing padding");
        }
        descriptors.reserve(count);
        uint32_t prev_name = 0;
        for (uint32_t i = 0; i < count; ++i) {
            const uint8_t* rec = payload + kTensorDirHeaderSizeV3 +
                                 static_cast<uint64_t>(i) * kTensorDescSizeV3;
            TensorDescV3 d;
            if (!decode_tensor_desc_v3(rec, d))
                return V3Status::error("bad_tensor", "reserved descriptor bytes nonzero");
            if (d.tensor_id != i)
                return V3Status::error("bad_tensor", "tensor_id must equal descriptor index");
            if (i > 0 && d.name_str <= prev_name)
                return V3Status::error("bad_tensor", "tensor descriptors must be strictly sorted by name");
            prev_name = d.name_str;
            V3Status st = validate_tensor_descriptor(d, 2, true);
            if (!st) return st;
            descriptors.push_back(d);
        }
        return V3Status::ok();
    }

    // v2 compatibility: TensorDirHeader 32 bytes + TensorDesc 128 bytes.
    if (size < kTensorDirHeaderSizeV2)
        return V3Status::error("bad_tensor", "v2 tensor directory header truncated");
    if (rd32(payload + 0) != kMagicTensorDir)
        return V3Status::error("bad_tensor", "v2 tensor directory magic mismatch");
    if (rd16(payload + 4) != 1)
        return V3Status::error("bad_tensor", "v2 tensor directory version must be 1");
    if (rd16(payload + 6) != 0)
        return V3Status::error("bad_tensor", "v2 tensor directory flags must be 0");
    const uint32_t count = rd32(payload + 8);
    if (rd32(payload + 12) != kTensorDescSizeV2)
        return V3Status::error("bad_tensor", "v2 descriptor_size must be 128");
    if (rd64(payload + 24) != 0)
        return V3Status::error("bad_tensor", "v2 tensor directory reserved nonzero");
    uint64_t table_bytes = 0;
    if (!checked_mul(count, static_cast<uint64_t>(kTensorDescSizeV2), table_bytes))
        return V3Status::error("bad_tensor", "v2 descriptor table overflow");
    uint64_t table_end = 0;
    if (!checked_add(kTensorDirHeaderSizeV2, table_bytes, table_end) || table_end > size)
        return V3Status::error("bad_tensor", "v2 descriptor table out of bounds");
    descriptors.reserve(count);
    uint32_t prev_name = 0;
    for (uint32_t i = 0; i < count; ++i) {
        const uint8_t* r = payload + kTensorDirHeaderSizeV2 +
                           static_cast<uint64_t>(i) * kTensorDescSizeV2;
        if (r[13] != 0 || r[14] != 0 || r[15] != 0 || rd32(r + 124) != 0)
            return V3Status::error("bad_tensor", "v2 descriptor reserved bytes nonzero");
        TensorDescV3 d;
        d.name_str = rd32(r + 0);
        d.dtype = rd16(r + 4);
        d.layout = rd16(r + 6);
        d.rank = r[8];
        d.quant_scheme = r[9];
        d.quant_axis = r[10];
        const uint8_t v2flags = r[11];
        d.storage_flags = v2flags & 0x0Fu;
        d.quant_group_size = r[12];
        for (int k = 0; k < 8; ++k) d.dims[k] = rd64(r + 16 + k * 8);
        d.data_offset = rd64(r + 80);
        d.data_size = rd64(r + 88);
        d.scales_offset = rd64(r + 96);
        d.zero_points_offset = rd64(r + 104);
        const uint32_t scale_count = rd32(r + 112);
        const uint32_t zp_count = rd32(r + 116);
        d.data_crc32c = rd32(r + 120);
        d.scale_format = scale_format::kF32;
        d.zero_format = (v2flags & storage_flag::kHasZeroPoints) ? zero_format::kI32
                                                                 : zero_format::kNone;
        d.tensor_id = i;
        d.bandwidth_class = 0;
        d.prefetch_priority = 0xFFFFFFFFu;
        d.min_chunk_bytes = 0;
        d.max_chunk_bytes = 0;
        d.stream_order = 0xFFFFFFFFFFFFFFFFull;
        d.expert_id = 0xFFFFFFFFu;
        d.moe_layer_id = 0xFFFFFFFFu;
        d.sparse_entry = 0xFFFFFFFFu;
        d.codec_flags = 0;
        uint64_t scales_size = 0, zp_size = 0;
        if (!checked_mul(scale_count, 4ull, scales_size) ||
            !checked_mul(zp_count, 4ull, zp_size))
            return V3Status::error("bad_tensor", "v2 quant region size overflow");
        d.scales_size = scales_size;
        d.zero_points_size = zp_size;
        d.data_section = d.data_size > 0 ? section_id::kTensorData : 0;
        d.scales_section = scales_size > 0 ? section_id::kTensorData : 0;
        d.zero_points_section = zp_size > 0 ? section_id::kTensorData : 0;
        d.upgraded_from_v2 = true;
        d.v2_scale_count = scale_count;
        d.v2_zero_count = zp_count;
        if (i > 0 && d.name_str <= prev_name)
            return V3Status::error("bad_tensor", "v2 tensor descriptors not sorted by name");
        prev_name = d.name_str;
        V3Status st = validate_tensor_descriptor(d, 1, true);
        if (!st) return st;
        descriptors.push_back(d);
    }
    return V3Status::ok();
}

// ---------------------------------------------------------------------------
// Region containment / overlap / CRC validation (section 11.1)
// ---------------------------------------------------------------------------

V3Status validate_tensor_regions(const std::vector<TensorDescV3>& descriptors,
                                 uint64_t alignment, void* ctx,
                                 SectionSpanLookup lookup, bool deep_crc) {
    (void)alignment;
    if (!lookup) return V3Status::error("bad_adapter", "section lookup callback missing");
    struct Region {
        uint32_t section;
        uint64_t offset;
        uint64_t size;
        uint32_t desc_index;
        uint8_t kind;  // 0 data, 1 scales, 2 zero points
        uint32_t crc;
        bool crc_optional;
    };
    std::map<uint32_t, std::vector<Region>> by_section;
    auto add_region = [&](const TensorDescV3& d, uint32_t idx, uint32_t sec, uint64_t off,
                          uint64_t sz, uint8_t kind, uint32_t crc, bool opt, V3Status& st) {
        if (sz == 0) return;
        if (sec == 0) {
            st = V3Status::error("bad_tensor", "non-empty tensor region references section 0");
            return;
        }
        const uint8_t* base = nullptr;
        uint64_t ssize = 0;
        if (!lookup(ctx, sec, base, ssize) || !base) {
            st = V3Status::error("bad_tensor", "tensor region references absent section");
            return;
        }
        uint64_t end = 0;
        if (!checked_add(off, sz, end) || end > ssize) {
            st = V3Status::error("bad_tensor", "tensor region out of section bounds");
            return;
        }
        by_section[sec].push_back(Region{sec, off, sz, idx, kind, crc, opt});
    };
    for (size_t i = 0; i < descriptors.size(); ++i) {
        const TensorDescV3& d = descriptors[i];
        V3Status st = validate_tensor_descriptor(d, d.upgraded_from_v2 ? 1 : 2, true);
        if (!st) return st;
        st = V3Status::ok();
        add_region(d, static_cast<uint32_t>(i), d.data_section, d.data_offset, d.data_size,
                   0, d.data_crc32c, false, st);
        if (!st) return st;
        add_region(d, static_cast<uint32_t>(i), d.scales_section, d.scales_offset, d.scales_size,
                   1, d.scales_crc32c, d.upgraded_from_v2, st);
        if (!st) return st;
        add_region(d, static_cast<uint32_t>(i), d.zero_points_section, d.zero_points_offset,
                   d.zero_points_size, 2, d.zp_crc32c, d.upgraded_from_v2, st);
        if (!st) return st;
    }
    for (auto& kv : by_section) {
        auto& regs = kv.second;
        std::sort(regs.begin(), regs.end(), [](const Region& a, const Region& b) {
            if (a.offset != b.offset) return a.offset < b.offset;
            return a.size < b.size;
        });
        uint64_t prev_end = 0;
        bool have_prev = false;
        for (const Region& r : regs) {
            if (have_prev && r.offset < prev_end)
                return V3Status::error("bad_tensor", "tensor regions overlap within section");
            uint64_t end = 0;
            if (!checked_add(r.offset, r.size, end))
                return V3Status::error("bad_tensor", "tensor region overflow");
            prev_end = end;
            have_prev = true;
        }
        if (deep_crc) {
            const uint8_t* base = nullptr;
            uint64_t ssize = 0;
            if (!lookup(ctx, kv.first, base, ssize) || !base)
                return V3Status::error("bad_tensor", "referenced tensor section vanished");
            for (const Region& r : regs) {
                const uint32_t actual = crc32c(base + r.offset, static_cast<size_t>(r.size));
                if (!(r.crc_optional && r.crc == 0) && actual != r.crc)
                    return V3Status::error("bad_integrity", "tensor region CRC32C mismatch");
            }
            uint64_t cursor = 0;
            for (const Region& r : regs) {
                for (uint64_t p = cursor; p < r.offset; ++p) {
                    if (base[p] != 0)
                        return V3Status::error("bad_tensor", "nonzero padding between tensor regions");
                }
                cursor = r.offset + r.size;
            }
            for (uint64_t p = cursor; p < ssize; ++p) {
                if (base[p] != 0)
                    return V3Status::error("bad_tensor", "nonzero trailing padding in tensor data section");
            }
        }
    }
    return V3Status::ok();
}

}  // namespace v3
}  // namespace tensors
}  // namespace qbin
