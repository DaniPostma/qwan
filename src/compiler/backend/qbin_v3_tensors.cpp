#include "qbin_v3_tensors.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <map>
#include <set>

#include "checksum.hpp"
#include "tensor_placer.hpp"

namespace qwan {
namespace compiler {
namespace backend {

namespace {

std::uint64_t dimProduct(const std::uint64_t* dims, std::uint8_t begin,
                         std::uint8_t end) {
    std::uint64_t p = 1;
    for (std::uint8_t i = begin; i < end; ++i) {
        if (dims[i] == 0) return 0;
        if (p > std::numeric_limits<std::uint64_t>::max() / dims[i]) return 0;
        p *= dims[i];
    }
    return p;
}

bool dtypeQuantRange(std::uint16_t dtype, std::int64_t& qmin,
                     std::int64_t& qmax) {
    switch (dtype) {
        case kV3DtypeI2: qmin = -2; qmax = 1; return true;
        case kV3DtypeI3: qmin = -4; qmax = 3; return true;
        case kV3DtypeI4: qmin = -8; qmax = 7; return true;
        case kV3DtypeI8: qmin = -128; qmax = 127; return true;
        case kV3DtypeI16: qmin = -32768; qmax = 32767; return true;
        default: return false;
    }
}

std::uint32_t scaleWidth(std::uint8_t format) {
    switch (format) {
        case kV3ScaleF32: return 4;
        case kV3ScaleF16: return 2;
        case kV3ScaleE8M0: return 1;
        default: return 0;
    }
}

std::uint32_t zeroWidth(std::uint8_t format) {
    switch (format) {
        case kV3ZeroI8: return 1;
        case kV3ZeroI16: return 2;
        case kV3ZeroI32: return 4;
        case kV3ZeroF16: return 2;
        default: return 0;
    }
}

bool zeroRepresentable(std::uint8_t format, std::int64_t v) {
    switch (format) {
        case kV3ZeroI8: return v >= -128 && v <= 127;
        case kV3ZeroI16: return v >= -32768 && v <= 32767;
        case kV3ZeroI32: return v >= std::numeric_limits<std::int32_t>::min() &&
                              v <= std::numeric_limits<std::int32_t>::max();
        case kV3ZeroF16: return false;
        default: return false;
    }
}

bool computeQuantCounts(const V3Tensor& t, std::uint64_t elems,
                        std::uint64_t& scale_count, bool& nonzero) {
    scale_count = 0;
    nonzero = false;
    const std::uint8_t scheme = t.quant_scheme;
    if (scheme == kV3QuantNone) return true;
    if (!dtypeQuantizable(t.dtype)) return false;
    const std::uint8_t rank = static_cast<std::uint8_t>(t.shape.size());
    const std::uint64_t last = t.shape.empty() ? 0 : t.shape.back();
    switch (scheme) {
        case kV3QuantPerTensorAffine:
        case kV3QuantPerTensorSymmetric:
            if (t.quant_axis != 0) return false;
            scale_count = 1;
            return true;
        case kV3QuantPerChannelAffine:
        case kV3QuantPerChannelSymmetric:
            if (t.quant_axis >= rank) return false;
            scale_count = t.shape[t.quant_axis];
            return scale_count != 0;
        case kV3QuantPerExpertAffine:
            if (t.quant_axis != 0) return false;
            scale_count = t.shape[0];
            return scale_count != 0;
        case kV3QuantPerGroupAffine:
        case kV3QuantBlockFP:
        case kV3QuantPerGroupSymmetric: {
            if (scheme == kV3QuantBlockFP &&
                t.dtype != kV3DtypeI8 && t.dtype != kV3DtypeI16) {
                return false;
            }
            if (t.quant_axis != static_cast<std::uint8_t>(rank - 1)) return false;
            if (!isPowerOfTwo64(t.quant_group_size) ||
                t.quant_group_size < 2 || t.quant_group_size > 4096) {
                return false;
            }
            const std::uint64_t rows =
                rank <= 1 ? 1 : dimProduct(t.shape.data(), 0, rank - 1);
            if (rows == 0) return false;
            const std::uint64_t groups_per_row =
                (last + t.quant_group_size - 1) / t.quant_group_size;
            std::uint64_t count = 0;
            if (!checkedMul64(rows, groups_per_row, count)) return false;
            if (count > UINT32_MAX) return false;
            scale_count = count;
            (void)elems;
            return true;
        }
        default:
            return false;
    }
}

std::uint64_t scaleIndexOf(std::uint64_t linear, const V3Tensor& t,
                           std::uint32_t groups_per_row) {
    const std::uint8_t rank = static_cast<std::uint8_t>(t.shape.size());
    const std::uint64_t last = t.shape.back();
    switch (t.quant_scheme) {
        case kV3QuantPerTensorAffine:
        case kV3QuantPerTensorSymmetric:
            return 0;
        case kV3QuantPerChannelAffine:
        case kV3QuantPerChannelSymmetric: {
            std::uint64_t inner = 1;
            for (std::uint8_t i = static_cast<std::uint8_t>(t.quant_axis + 1);
                 i < rank; ++i) {
                inner *= t.shape[i];
            }
            return (linear / inner) % t.shape[t.quant_axis];
        }
        case kV3QuantPerExpertAffine: {
            const std::uint64_t inner =
                rank <= 1 ? 1 : dimProduct(t.shape.data(), 1, rank);
            return inner == 0 ? 0 : linear / inner;
        }
        case kV3QuantPerGroupAffine:
        case kV3QuantBlockFP:
        case kV3QuantPerGroupSymmetric: {
            const std::uint64_t row = linear / last;
            const std::uint64_t col = linear % last;
            return row * groups_per_row + col / t.quant_group_size;
        }
        default:
            return 0;
    }
}

float f16ToFloat(std::uint16_t h) {
    const std::uint32_t sign = (static_cast<std::uint32_t>(h) & 0x8000u) << 16;
    std::uint32_t exp = (h >> 10) & 0x1Fu;
    std::uint32_t mant = h & 0x3FFu;
    std::uint32_t bits = 0;
    if (exp == 0) {
        if (mant == 0) {
            bits = sign;
        } else {
            exp = 1;
            while ((mant & 0x400u) == 0) {
                mant <<= 1;
                --exp;
            }
            mant &= 0x3FFu;
            bits = sign | ((exp + 127 - 15) << 23) | (mant << 13);
        }
    } else if (exp == 31) {
        bits = sign | 0x7F800000u | (mant << 13);
    } else {
        bits = sign | ((exp + 127 - 15) << 23) | (mant << 13);
    }
    float f = 0.0f;
    std::memcpy(&f, &bits, sizeof(f));
    return f;
}

std::uint8_t floatToE8M0(double v, bool& ok) {
    ok = false;
    if (!(v > 0.0) || !std::isfinite(v)) return 0;
    const double l = std::log2(v);
    long e = std::lround(l);
    if (e < 0) e = 0;
    if (e > 254) e = 254;
    ok = true;
    return static_cast<std::uint8_t>(e + 127);
}

double e8m0ToDouble(std::uint8_t b) {
    return std::ldexp(1.0, static_cast<int>(b) - 127);
}

std::uint16_t floatToBf16(float v) {
    std::uint32_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    const std::uint32_t lsb = (bits >> 16) & 1u;
    bits += 0x7FFFu + lsb;
    return static_cast<std::uint16_t>(bits >> 16);
}

std::uint8_t floatToF8(float v, bool e4m3) {
    std::uint32_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    const std::uint8_t sign = static_cast<std::uint8_t>((bits >> 24) & 0x80u);
    const std::uint32_t exp32 = (bits >> 23) & 0xFFu;
    const std::uint32_t mant32 = bits & 0x7FFFFFu;
    if (exp32 == 0xFFu) {
        if (mant32 != 0) return static_cast<std::uint8_t>(sign | (e4m3 ? 0x7Fu : 0x7Fu));
        return static_cast<std::uint8_t>(sign | (e4m3 ? 0x7Fu : 0x7Cu));
    }
    const double av = std::fabs(static_cast<double>(v));
    if (av == 0.0) return sign;
    const int bias = e4m3 ? 7 : 15;
    const int mant_bits = e4m3 ? 3 : 2;
    const int emax = e4m3 ? 8 : 15;
    int e = static_cast<int>(std::floor(std::log2(av)));
    if (e < -bias) {
        // Subnormal: round to nearest multiple of 2^(-bias - mant_bits).
        const double step = std::ldexp(1.0, -bias - mant_bits);
        long m = std::lround(av / step);
        const long max_sub = (1L << mant_bits) - 1;
        const std::uint8_t mant = static_cast<std::uint8_t>(
            std::max(0L, std::min(max_sub, m)));
        return static_cast<std::uint8_t>(sign | mant);
    }
    if (e > emax) {
        return static_cast<std::uint8_t>(
            sign | (e4m3 ? 0x7Eu : 0x7Bu)); // saturate to max finite
    }
    const double norm = av / std::ldexp(1.0, e); // [1,2)
    long m = std::lround((norm - 1.0) * (1L << mant_bits));
    if (m == (1L << mant_bits)) {
        m = 0;
        ++e;
    }
    if (e > emax) {
        return static_cast<std::uint8_t>(sign | (e4m3 ? 0x7Eu : 0x7Bu));
    }
    std::uint32_t exp_field = static_cast<std::uint32_t>(e + bias);
    if (e4m3 && exp_field == 15 && m == 7) --m;
    const std::uint8_t out_mant = static_cast<std::uint8_t>(m);
    return static_cast<std::uint8_t>(sign |
        ((exp_field << mant_bits) & 0x7Fu) | out_mant);
}

std::uint32_t readLe32At(const std::uint8_t* p) {
    return static_cast<std::uint32_t>(p[0]) |
           (static_cast<std::uint32_t>(p[1]) << 8) |
           (static_cast<std::uint32_t>(p[2]) << 16) |
           (static_cast<std::uint32_t>(p[3]) << 24);
}

void appendU64Bytes(std::vector<std::uint8_t>& out, std::uint64_t v) {
    for (int i = 0; i < 8; ++i) {
        out.push_back(static_cast<std::uint8_t>((v >> (8 * i)) & 0xFFu));
    }
}

void writeU64At(std::vector<std::uint8_t>& out, std::size_t off,
                std::uint64_t v) {
    for (int i = 0; i < 8; ++i) {
        out[off + static_cast<std::size_t>(i)] =
            static_cast<std::uint8_t>((v >> (8 * i)) & 0xFFu);
    }
}

void writeU32At(std::vector<std::uint8_t>& out, std::size_t off,
                std::uint32_t v) {
    out[off] = static_cast<std::uint8_t>(v & 0xFFu);
    out[off + 1] = static_cast<std::uint8_t>((v >> 8) & 0xFFu);
    out[off + 2] = static_cast<std::uint8_t>((v >> 16) & 0xFFu);
    out[off + 3] = static_cast<std::uint8_t>((v >> 24) & 0xFFu);
}

// Pack a contiguous sequence of `count` logical elements starting at `start`.
bool packRange(std::uint16_t dtype, const std::vector<float>& values,
               const std::vector<std::int32_t>& qvals,
               std::uint64_t start, std::uint64_t count,
               std::vector<std::uint8_t>& out) {
    out.clear();
    const bool useQ = !qvals.empty();
    auto valueAt = [&](std::uint64_t i) -> double {
        return static_cast<double>(values[static_cast<std::size_t>(i)]);
    };
    auto qAt = [&](std::uint64_t i) -> std::int32_t {
        return qvals[static_cast<std::size_t>(i)];
    };
    switch (dtype) {
        case kV3DtypeF32: {
            out.reserve(static_cast<std::size_t>(count) * 4u);
            for (std::uint64_t i = 0; i < count; ++i) {
                float f = values[static_cast<std::size_t>(start + i)];
                std::uint32_t bits = 0;
                std::memcpy(&bits, &f, sizeof(bits));
                detail::appendU32(out, bits);
            }
            return true;
        }
        case kV3DtypeF16: {
            out.reserve(static_cast<std::size_t>(count) * 2u);
            for (std::uint64_t i = 0; i < count; ++i) {
                detail::appendU16(out,
                    floatToHalf(values[static_cast<std::size_t>(start + i)]));
            }
            return true;
        }
        case kV3DtypeBF16: {
            out.reserve(static_cast<std::size_t>(count) * 2u);
            for (std::uint64_t i = 0; i < count; ++i) {
                detail::appendU16(out,
                    floatToBf16(values[static_cast<std::size_t>(start + i)]));
            }
            return true;
        }
        case kV3DtypeF8E4M3:
        case kV3DtypeF8E5M2: {
            const bool e4m3 = dtype == kV3DtypeF8E4M3;
            out.reserve(static_cast<std::size_t>(count));
            for (std::uint64_t i = 0; i < count; ++i) {
                out.push_back(floatToF8(
                    values[static_cast<std::size_t>(start + i)], e4m3));
            }
            return true;
        }
        case kV3DtypeI32: {
            out.reserve(static_cast<std::size_t>(count) * 4u);
            for (std::uint64_t i = 0; i < count; ++i) {
                const double r = useQ ? static_cast<double>(qAt(start + i))
                                      : roundHalfEven(valueAt(start + i));
                std::int32_t v = static_cast<std::int32_t>(r);
                detail::appendU32(out, static_cast<std::uint32_t>(v));
            }
            return true;
        }
        case kV3DtypeU32: {
            out.reserve(static_cast<std::size_t>(count) * 4u);
            for (std::uint64_t i = 0; i < count; ++i) {
                double r = useQ ? static_cast<double>(qAt(start + i) & 0xFFFFFFFF)
                                : roundHalfEven(valueAt(start + i));
                if (!useQ) {
                    if (r < 0.0) r = 0.0;
                    if (r > 4294967295.0) r = 4294967295.0;
                }
                detail::appendU32(out, static_cast<std::uint32_t>(r));
            }
            return true;
        }
        case kV3DtypeI64: {
            out.reserve(static_cast<std::size_t>(count) * 8u);
            for (std::uint64_t i = 0; i < count; ++i) {
                const std::int64_t v = static_cast<std::int64_t>(
                    useQ ? qAt(start + i) : roundHalfEven(valueAt(start + i)));
                appendU64Bytes(out, static_cast<std::uint64_t>(v));
            }
            return true;
        }
        case kV3DtypeU64: {
            out.reserve(static_cast<std::size_t>(count) * 8u);
            for (std::uint64_t i = 0; i < count; ++i) {
                const std::uint64_t v = static_cast<std::uint64_t>(
                    useQ ? qAt(start + i) : roundHalfEven(valueAt(start + i)));
                appendU64Bytes(out, v);
            }
            return true;
        }
        case kV3DtypeI16:
        case kV3DtypeU16: {
            out.reserve(static_cast<std::size_t>(count) * 2u);
            for (std::uint64_t i = 0; i < count; ++i) {
                std::int64_t v = useQ ? static_cast<std::int64_t>(qAt(start + i))
                                      : static_cast<std::int64_t>(roundHalfEven(valueAt(start + i)));
                if (dtype == kV3DtypeI16) {
                    if (v < -32768) v = -32768;
                    if (v > 32767) v = 32767;
                } else {
                    if (v < 0) v = 0;
                    if (v > 65535) v = 65535;
                }
                detail::appendU16(out, static_cast<std::uint16_t>(v));
            }
            return true;
        }
        case kV3DtypeI8:
        case kV3DtypeU8: {
            out.reserve(static_cast<std::size_t>(count));
            for (std::uint64_t i = 0; i < count; ++i) {
                std::int64_t v = useQ ? static_cast<std::int64_t>(qAt(start + i))
                                      : static_cast<std::int64_t>(roundHalfEven(valueAt(start + i)));
                if (dtype == kV3DtypeI8) {
                    if (v < -128) v = -128;
                    if (v > 127) v = 127;
                    out.push_back(static_cast<std::uint8_t>(
                        static_cast<std::uint8_t>(v) & 0xFFu));
                } else {
                    if (v < 0) v = 0;
                    if (v > 255) v = 255;
                    out.push_back(static_cast<std::uint8_t>(v));
                }
            }
            return true;
        }
        case kV3DtypeI4:
        case kV3DtypeU4: {
            out.assign(static_cast<std::size_t>((count + 1) / 2), 0);
            for (std::uint64_t i = 0; i < count; ++i) {
                std::int64_t v = useQ ? static_cast<std::int64_t>(qAt(start + i))
                                      : static_cast<std::int64_t>(roundHalfEven(valueAt(start + i)));
                const std::int64_t lo = dtype == kV3DtypeI4 ? -8 : 0;
                const std::int64_t hi = dtype == kV3DtypeI4 ? 7 : 15;
                if (v < lo) v = lo;
                if (v > hi) v = hi;
                const std::uint8_t nib = static_cast<std::uint8_t>(v & 0xF);
                if ((i & 1u) == 0) {
                    out[static_cast<std::size_t>(i / 2)] |= nib;
                } else {
                    out[static_cast<std::size_t>(i / 2)] |=
                        static_cast<std::uint8_t>(nib << 4);
                }
            }
            return true;
        }
        case kV3DtypeI2:
        case kV3DtypeU2: {
            out.assign(static_cast<std::size_t>((count + 3) / 4), 0);
            for (std::uint64_t i = 0; i < count; ++i) {
                std::int64_t v = useQ ? static_cast<std::int64_t>(qAt(start + i))
                                      : static_cast<std::int64_t>(roundHalfEven(valueAt(start + i)));
                const std::int64_t lo = dtype == kV3DtypeI2 ? -2 : 0;
                const std::int64_t hi = dtype == kV3DtypeI2 ? 1 : 3;
                if (v < lo) v = lo;
                if (v > hi) v = hi;
                const std::uint8_t u = static_cast<std::uint8_t>(v & 0x3);
                out[static_cast<std::size_t>(i / 4)] |=
                    static_cast<std::uint8_t>(u << (2 * (i % 4)));
            }
            return true;
        }
        case kV3DtypeI3:
        case kV3DtypeU3: {
            out.assign(static_cast<std::size_t>((3 * count + 7) / 8), 0);
            for (std::uint64_t i = 0; i < count; ++i) {
                std::int64_t v = useQ ? static_cast<std::int64_t>(qAt(start + i))
                                      : static_cast<std::int64_t>(roundHalfEven(valueAt(start + i)));
                const std::int64_t lo = dtype == kV3DtypeI3 ? -4 : 0;
                const std::int64_t hi = dtype == kV3DtypeI3 ? 3 : 7;
                if (v < lo) v = lo;
                if (v > hi) v = hi;
                const std::uint32_t u = static_cast<std::uint32_t>(v & 0x7);
                const std::uint64_t bitpos = 3 * i;
                const std::size_t byte = static_cast<std::size_t>(bitpos / 8);
                const std::uint32_t shift = static_cast<std::uint32_t>(bitpos % 8);
                out[byte] |= static_cast<std::uint8_t>((u << shift) & 0xFFu);
                if (shift > 5) {
                    if (byte + 1 < out.size()) {
                        out[byte + 1] |=
                            static_cast<std::uint8_t>((u >> (8 - shift)) & 0xFFu);
                    }
                }
            }
            return true;
        }
        default:
            return false;
    }
}

bool decodeExplicitScales(const PlacedV3Tensor& t, std::uint32_t count,
                          std::vector<double>& scales, Diagnostics& diag) {
    scales.assign(count, 1.0);
    const std::uint32_t width = scaleWidth(t.scale_format);
    if (width == 0) {
        diag.error("bad_quant", "tensor '" + t.name +
                   "' has invalid scale_format", 32);
        return false;
    }
    if (!t.explicit_scale_bytes.empty()) {
        if (t.explicit_scale_bytes.size() !=
            static_cast<std::size_t>(count) * width) {
            diag.error("bad_quant", "tensor '" + t.name +
                       "' explicit_scale_bytes size mismatch", 32);
            return false;
        }
        for (std::uint32_t i = 0; i < count; ++i) {
            const std::uint8_t* p =
                t.explicit_scale_bytes.data() + static_cast<std::size_t>(i) * width;
            double v = 0.0;
            if (t.scale_format == kV3ScaleF32) {
                const std::uint32_t bits = readLe32At(p);
                float f = 0.0f;
                std::memcpy(&f, &bits, sizeof(f));
                v = static_cast<double>(f);
            } else if (t.scale_format == kV3ScaleF16) {
                std::uint16_t h = static_cast<std::uint16_t>(p[0]) |
                    (static_cast<std::uint16_t>(p[1]) << 8);
                v = static_cast<double>(f16ToFloat(h));
            } else {
                if (p[0] == 255) {
                    diag.error("bad_quant", "tensor '" + t.name +
                               "' has invalid e8m0 byte 255", 32);
                    return false;
                }
                v = e8m0ToDouble(p[0]);
            }
            if (!(v > 0.0) || !std::isfinite(v)) {
                diag.error("bad_quant", "tensor '" + t.name +
                           "' has non-positive/non-finite scale", 32);
                return false;
            }
            scales[i] = v;
        }
        return true;
    }
    if (!t.explicit_scales.empty()) {
        if (t.explicit_scales.size() != count) {
            diag.error("bad_quant", "tensor '" + t.name +
                       "' explicit_scales count mismatch", 32);
            return false;
        }
        for (std::uint32_t i = 0; i < count; ++i) {
            const float s = t.explicit_scales[i];
            if (!(s > 0.0f) || !std::isfinite(s)) {
                diag.error("bad_quant", "tensor '" + t.name +
                           "' has non-positive/non-finite scale", 32);
                return false;
            }
            scales[i] = static_cast<double>(s);
        }
        return true;
    }
    return false; // caller computes auto scales
}

bool decodeExplicitZeros(const PlacedV3Tensor& t, std::uint32_t count,
                         std::vector<std::int32_t>& zeros, Diagnostics& diag) {
    zeros.assign(count, 0);
    const std::uint32_t width = zeroWidth(t.zero_format);
    if (width == 0) {
        diag.error("bad_quant", "tensor '" + t.name +
                   "' has invalid zero_format", 32);
        return false;
    }
    if (!t.explicit_zero_bytes.empty()) {
        if (t.explicit_zero_bytes.size() !=
            static_cast<std::size_t>(count) * width) {
            diag.error("bad_quant", "tensor '" + t.name +
                       "' explicit_zero_bytes size mismatch", 32);
            return false;
        }
        for (std::uint32_t i = 0; i < count; ++i) {
            const std::uint8_t* p =
                t.explicit_zero_bytes.data() + static_cast<std::size_t>(i) * width;
            std::int32_t v = 0;
            switch (t.zero_format) {
                case kV3ZeroI8:
                    v = static_cast<std::int8_t>(p[0]);
                    break;
                case kV3ZeroI16:
                    v = static_cast<std::int16_t>(
                        static_cast<std::uint16_t>(p[0]) |
                        (static_cast<std::uint16_t>(p[1]) << 8));
                    break;
                case kV3ZeroI32:
                    v = static_cast<std::int32_t>(readLe32At(p));
                    break;
                default:
                    diag.error("bad_quant", "tensor '" + t.name +
                               "' unsupported zero_format", 32);
                    return false;
            }
            zeros[i] = v;
        }
        return true;
    }
    if (!t.explicit_zero_points.empty()) {
        if (t.explicit_zero_points.size() != count) {
            diag.error("bad_quant", "tensor '" + t.name +
                       "' explicit_zero_points count mismatch", 32);
            return false;
        }
        for (std::uint32_t i = 0; i < count; ++i) {
            zeros[i] = t.explicit_zero_points[i];
        }
        return true;
    }
    return false;
}

bool encodeScaleBytes(const PlacedV3Tensor& t, const std::vector<double>& scales,
                      std::uint32_t count, std::vector<std::uint8_t>& out,
                      Diagnostics& diag) {
    out.clear();
    const std::uint32_t width = scaleWidth(t.scale_format);
    out.reserve(static_cast<std::size_t>(count) * width);
    for (std::uint32_t i = 0; i < count; ++i) {
        const double s = scales[i];
        if (!(s > 0.0) || !std::isfinite(s)) {
            diag.error("bad_quant", "tensor '" + t.name +
                       "' has non-positive/non-finite scale", 32);
            return false;
        }
        if (t.scale_format == kV3ScaleF32) {
            const float f = static_cast<float>(s);
            if (!(f > 0.0f) || !std::isfinite(f)) {
                diag.error("bad_quant", "tensor '" + t.name +
                           "' f32 scale out of normal range", 32);
                return false;
            }
            std::uint32_t bits = 0;
            std::memcpy(&bits, &f, sizeof(bits));
            detail::appendU32(out, bits);
        } else if (t.scale_format == kV3ScaleF16) {
            const float f = static_cast<float>(s);
            const std::uint16_t h = floatToHalf(f);
            const std::uint16_t exp = (h >> 10) & 0x1Fu;
            if (exp == 0 || exp == 31) {
                diag.error("bad_quant", "tensor '" + t.name +
                           "' f16 scale not normal positive", 32);
                return false;
            }
            detail::appendU16(out, h);
        } else if (t.scale_format == kV3ScaleE8M0) {
            bool ok = false;
            const std::uint8_t e = floatToE8M0(s, ok);
            if (!ok) {
                diag.error("bad_quant", "tensor '" + t.name +
                           "' e8m0 scale invalid", 32);
                return false;
            }
            out.push_back(e);
        } else {
            diag.error("bad_quant", "tensor '" + t.name +
                       "' invalid scale_format", 32);
            return false;
        }
    }
    return true;
}

bool encodeZeroBytes(const PlacedV3Tensor& t, const std::vector<std::int32_t>& zeros,
                     std::uint32_t count, std::vector<std::uint8_t>& out,
                     Diagnostics& diag) {
    out.clear();
    const std::uint32_t width = zeroWidth(t.zero_format);
    out.reserve(static_cast<std::size_t>(count) * width);
    for (std::uint32_t i = 0; i < count; ++i) {
        const std::int32_t z = zeros[i];
        if (!zeroRepresentable(t.zero_format, z)) {
            diag.error("bad_quant", "tensor '" + t.name +
                       "' zero point does not fit zero_format", 32);
            return false;
        }
        if (t.zero_format == kV3ZeroI8) {
            out.push_back(static_cast<std::uint8_t>(
                static_cast<std::uint8_t>(static_cast<std::int8_t>(z))));
        } else if (t.zero_format == kV3ZeroI16) {
            const std::uint16_t u =
                static_cast<std::uint16_t>(static_cast<std::int16_t>(z));
            detail::appendU16(out, u);
        } else if (t.zero_format == kV3ZeroI32) {
            detail::appendU32(out, static_cast<std::uint32_t>(z));
        } else {
            diag.error("bad_quant", "tensor '" + t.name +
                       "' unsupported zero_format", 32);
            return false;
        }
    }
    return true;
}

std::string dtypeNameV3(std::uint16_t dtype) {
    for (std::uint16_t d = 1; d <= 19; ++d) {
        if (d == dtype) {
            switch (dtype) {
                case kV3DtypeF32: return "f32";
                case kV3DtypeF16: return "f16";
                case kV3DtypeI8: return "i8";
                case kV3DtypeI4: return "i4";
                case kV3DtypeI32: return "i32";
                case kV3DtypeU8: return "u8";
                case kV3DtypeBF16: return "bf16";
                case kV3DtypeI16: return "i16";
                case kV3DtypeU16: return "u16";
                case kV3DtypeU32: return "u32";
                case kV3DtypeI64: return "i64";
                case kV3DtypeU64: return "u64";
                case kV3DtypeF8E4M3: return "f8_e4m3";
                case kV3DtypeF8E5M2: return "f8_e5m2";
                case kV3DtypeI2: return "i2";
                case kV3DtypeI3: return "i3";
                case kV3DtypeU2: return "u2";
                case kV3DtypeU3: return "u3";
                case kV3DtypeU4: return "u4";
                default: break;
            }
        }
    }
    return "unknown";
}

} // namespace

double effectiveTensorBitsPerParam(const V3Tensor& tensor) {
    std::uint64_t elems = 1;
    for (std::uint64_t d : tensor.shape) {
        if (d == 0 || !checkedMul64(elems, d, elems)) return 0.0;
    }
    if (elems == 0) return 0.0;
    std::uint64_t bits = 0;
    if (!checkedMul64(elems, dtypeBits(tensor.dtype), bits)) return 0.0;
    std::uint64_t sc = 0;
    bool nz = false;
    if (tensor.quant_scheme != kV3QuantNone &&
        computeQuantCounts(tensor, elems, sc, nz)) {
        bits += sc * scaleWidth(tensor.scale_format) * 8ull;
        if (nz) bits += sc * zeroWidth(tensor.zero_format) * 8ull;
    }
    return static_cast<double>(bits) / static_cast<double>(elems);
}

bool buildV3TensorDirectoryPayload(const std::vector<PlacedV3Tensor>& tensors,
                                   std::vector<std::uint8_t>& payload,
                                   Diagnostics& diagnostics) {
    payload.clear();
    if (tensors.size() > 0x1000000u) {
        diagnostics.error("limit_exceeded", "tensor count exceeds 2^24", 32);
        return false;
    }
    std::vector<std::uint8_t> table;
    table.reserve(tensors.size() * kV3TensorDescSize);
    for (std::size_t idx = 0; idx < tensors.size(); ++idx) {
        const PlacedV3Tensor& t = tensors[idx];
        detail::appendU32(table, t.name_str);
        detail::appendU16(table, t.dtype);
        detail::appendU16(table, t.layout);
        table.push_back(t.rank);
        table.push_back(t.quant_scheme);
        table.push_back(t.quant_axis);
        table.push_back(t.storage_flags);
        detail::appendU32(table, t.quant_group_size);
        table.push_back(t.scale_format);
        table.push_back(t.zero_format);
        detail::appendU16(table, t.codec_flags);
        detail::appendU32(table, t.tensor_id);
        detail::appendU32(table, t.data_section);
        detail::appendU32(table, t.scales_section);
        detail::appendU32(table, t.zero_points_section);
        detail::appendU32(table, t.sparse_entry);
        for (int i = 0; i < 8; ++i) detail::appendU64(table, t.dims[i]);
        detail::appendU64(table, t.data_offset);
        detail::appendU64(table, t.data_size);
        detail::appendU64(table, t.scales_offset);
        detail::appendU64(table, t.scales_size);
        detail::appendU64(table, t.zero_points_offset);
        detail::appendU64(table, t.zero_points_size);
        detail::appendU64(table, t.storage_stride);
        detail::appendU32(table, t.bandwidth_class);
        detail::appendU32(table, t.prefetch_priority);
        detail::appendU32(table, t.min_chunk_bytes);
        detail::appendU32(table, t.max_chunk_bytes);
        detail::appendU64(table, t.stream_order);
        detail::appendU32(table, t.data_crc32c);
        detail::appendU32(table, t.scales_crc32c);
        detail::appendU32(table, t.zp_crc32c);
        detail::appendU32(table, t.expert_id);
        detail::appendU32(table, t.moe_layer_id);
        detail::appendU32(table, 0); // reserved0
        for (int i = 0; i < 6; ++i) detail::appendU64(table, 0);
    }
    const std::uint32_t table_crc = crc32c(table.data(), table.size());
    payload.reserve(kV3TensorDirHeaderSize + table.size());
    payload.insert(payload.end(), {'Q', 'T', 'E', 'N'});
    detail::appendU16(payload, 2); // version
    detail::appendU16(payload, 1); // flags: LE
    detail::appendU32(payload, static_cast<std::uint32_t>(tensors.size()));
    detail::appendU32(payload, kV3TensorDescSize);
    detail::appendU32(payload, 0); // header_crc placeholder
    detail::appendU32(payload, table_crc);
    detail::appendU64(payload, 0);
    detail::appendU64(payload, 0);
    detail::appendU64(payload, 0);
    const std::uint32_t header_crc = crc32c(payload.data(), payload.size());
    writeU32At(payload, 16, header_crc);
    payload.insert(payload.end(), table.begin(), table.end());
    return true;
}

bool placeV3Tensors(const std::vector<V3Tensor>& tensors,
                    std::uint32_t sparse_count,
                    std::uint32_t default_alignment,
                    Diagnostics& diagnostics, StringInterner& interner,
                    V3TensorPlacementOutput& out) {
    out = V3TensorPlacementOutput();
    if (!interner.finalized()) {
        diagnostics.error("internal", "string interner must be finalized", 32);
        return false;
    }
    if (!isPowerOfTwo64(default_alignment) ||
        default_alignment < kQbinV3MinAlignment ||
        default_alignment > kQbinV3MaxAlignment) {
        diagnostics.error("bad_alignment", "invalid default tensor alignment", 32);
        return false;
    }
    if (tensors.size() > 0x1000000u) {
        diagnostics.error("limit_exceeded", "tensor count exceeds 2^24", 32);
        return false;
    }

    // Validate names and sort deterministically by ascending name bytes.
    std::vector<const V3Tensor*> ordered;
    ordered.reserve(tensors.size());
    std::set<std::string> names;
    for (const V3Tensor& t : tensors) {
        if (t.name.empty()) {
            diagnostics.error("bad_tensor", "tensor name must be non-empty", 32);
            return false;
        }
        if (!names.insert(t.name).second) {
            diagnostics.error("bad_tensor",
                              "duplicate tensor name '" + t.name + "'", 32);
            return false;
        }
    }
    for (const V3Tensor& t : tensors) ordered.push_back(&t);
    std::sort(ordered.begin(), ordered.end(),
              [](const V3Tensor* a, const V3Tensor* b) {
                  return bytesLess(a->name, b->name);
              });

    std::vector<std::uint8_t> data_payload;
    std::uint64_t cursor = 0;
    auto appendAligned = [&](const std::vector<std::uint8_t>& bytes,
                             std::uint64_t& offset, bool must_nonempty,
                             const V3Tensor& t) -> bool {
        if (bytes.empty()) {
            offset = 0;
            return !must_nonempty;
        }
        std::uint64_t aligned = 0;
        if (!alignUpChecked(cursor, kQbinV3MinAlignment, aligned)) {
            diagnostics.error("limit_exceeded", "tensor data layout overflow", 32);
            return false;
        }
        if (aligned > kQbinV3MaxSectionSize ||
            bytes.size() > kQbinV3MaxSectionSize - aligned) {
            diagnostics.error("limit_exceeded", "tensor data section too large", 33);
            return false;
        }
        data_payload.resize(static_cast<std::size_t>(aligned), 0);
        offset = aligned;
        data_payload.insert(data_payload.end(), bytes.begin(), bytes.end());
        cursor = aligned + bytes.size();
        (void)t;
        return true;
    };

    std::vector<PlacedV3Tensor> placed;
    placed.reserve(ordered.size());

    for (std::size_t idx = 0; idx < ordered.size(); ++idx) {
        const V3Tensor& ts = *ordered[idx];
        PlacedV3Tensor p;
        p.name = ts.name;
        p.name_str = interner.idOf(ts.name);
        if (p.name_str == UINT32_MAX) {
            diagnostics.error("bad_tensor", "tensor name not interned", 32);
            return false;
        }
        p.tensor_id = static_cast<std::uint32_t>(idx);
        p.dtype = ts.dtype;
        p.layout = ts.layout;
        p.quant_scheme = ts.quant_scheme;
        p.quant_axis = ts.quant_axis;
        p.storage_flags = ts.storage_flags;
        p.quant_group_size = ts.quant_group_size;
        p.scale_format = ts.scale_format;
        p.zero_format = ts.zero_format;
        p.codec_flags = ts.codec_flags;
        p.sparse_entry = ts.sparse_entry;
        p.bandwidth_class = ts.bandwidth_class;
        p.prefetch_priority = ts.prefetch_priority;
        p.min_chunk_bytes = ts.min_chunk_bytes;
        p.max_chunk_bytes = ts.max_chunk_bytes;
        p.stream_order = ts.stream_order;
        p.expert_id = ts.expert_id;
        p.moe_layer_id = ts.moe_layer_id;
        p.storage_stride = ts.storage_stride;
        p.explicit_scales = ts.explicit_scales;
        p.explicit_zero_points = ts.explicit_zero_points;
        p.explicit_scale_bytes = ts.explicit_scale_bytes;
        p.explicit_zero_bytes = ts.explicit_zero_bytes;

        if (dtypeBits(p.dtype) == 0) {
            diagnostics.error("bad_tensor", "tensor '" + ts.name +
                              "' has unsupported dtype", 32);
            return false;
        }
        if (ts.layout > 1) {
            diagnostics.error("bad_tensor", "tensor '" + ts.name +
                              "' has invalid layout", 32);
            return false;
        }
        if (ts.shape.empty() || ts.shape.size() > 8) {
            diagnostics.error("bad_tensor", "tensor '" + ts.name +
                              "' rank must be 1..8", 32);
            return false;
        }
        p.rank = static_cast<std::uint8_t>(ts.shape.size());
        std::uint64_t elems = 1;
        for (std::uint8_t i = 0; i < p.rank; ++i) {
            if (ts.shape[i] == 0) {
                diagnostics.error("bad_tensor", "tensor '" + ts.name +
                                  "' has zero dimension", 32);
                return false;
            }
            if (!checkedMul64(elems, ts.shape[i], elems) ||
                elems > kQbinV3MaxTensorElements) {
                diagnostics.error("limit_exceeded", "tensor '" + ts.name +
                                  "' element count overflow", 32);
                return false;
            }
            p.dims[i] = ts.shape[i];
        }
        p.elem_count = elems;
        p.bandwidth_class = ts.bandwidth_class <= 31 ? ts.bandwidth_class : 0;

        const bool sparse_view =
            (p.storage_flags & kV3TensorFlagSparseView) != 0;
        if (sparse_view) {
            if (p.sparse_entry == UINT32_MAX || p.sparse_entry >= sparse_count) {
                diagnostics.error("bad_sparse", "tensor '" + ts.name +
                                  "' sparse_entry out of range", 32);
                return false;
            }
            p.data_section = 0;
            p.data_offset = 0;
            p.data_size = 0;
            p.data_crc32c = 0;
        } else {
            p.data_section = 33;
            if (p.sparse_entry != UINT32_MAX) {
                diagnostics.error("bad_sparse", "tensor '" + ts.name +
                                  "' has sparse_entry without sparse_view flag",
                                  32);
                return false;
            }
        }
        if ((p.storage_flags & kV3TensorFlagTied) != 0) {
            diagnostics.error("bad_tensor", "tensor '" + ts.name +
                              "' tied tensors must not emit bytes in v3.0", 32);
            return false;
        }

        // Quantization scheme validation and normalization.
        if (p.quant_scheme > kV3QuantPerTensorSymmetric) {
            diagnostics.error("bad_quant", "tensor '" + ts.name +
                              "' uses reserved quant_scheme", 32);
            return false;
        }
        if ((p.codec_flags & ~kV3CodecFlagKnownMask) != 0) {
            diagnostics.error("bad_codec", "tensor '" + ts.name +
                              "' codec_flags has reserved bits", 32);
            return false;
        }
        if (p.quant_scheme == kV3QuantNone) {
            if (p.scale_format != kV3ScaleF32 || p.zero_format != kV3ZeroNone ||
                p.quant_group_size != 0) {
                diagnostics.error("bad_quant", "tensor '" + ts.name +
                                  "' quant data present for scheme none", 32);
                return false;
            }
            if (!ts.values.empty() && !ts.raw_data.empty()) {
                // raw_data takes precedence; values ignored.
            }
            p.codec_flags &= ~static_cast<std::uint16_t>(0x000Fu);
            p.scale_format = kV3ScaleF32;
            p.zero_format = kV3ZeroNone;
            p.scale_count = 0;
            p.zero_count = 0;
        } else {
            if (!dtypeIsQuantizable(p.dtype) &&
                !(p.quant_scheme == kV3QuantBlockFP &&
                  (p.dtype == kV3DtypeI8 || p.dtype == kV3DtypeI16))) {
                diagnostics.error("bad_quant", "tensor '" + ts.name +
                                  "' dtype/scheme combination invalid", 32);
                return false;
            }
            if (!dtypeIsQuantizable(p.dtype)) {
                diagnostics.error("bad_quant", "tensor '" + ts.name +
                                  "' dtype not quantizable", 32);
                return false;
            }
            if (p.quant_axis > p.rank) {
                diagnostics.error("bad_quant", "tensor '" + ts.name +
                                  "' quant_axis out of range", 32);
                return false;
            }
            std::uint64_t sc = 0;
            bool nz = false;
            if (!computeQuantCounts(
                    [&]() {
                        V3Tensor tmp = ts;
                        tmp.shape = ts.shape;
                        tmp.quant_scheme = p.quant_scheme;
                        tmp.quant_axis = p.quant_axis;
                        tmp.quant_group_size = p.quant_group_size;
                        return tmp;
                    }(),
                    elems, sc, nz)) {
                diagnostics.error("bad_quant", "tensor '" + ts.name +
                                  "' invalid group/axis/scheme combination", 32);
                return false;
            }
            p.scale_count = static_cast<std::uint32_t>(sc);

            const bool affine =
                p.quant_scheme == kV3QuantPerTensorAffine ||
                p.quant_scheme == kV3QuantPerChannelAffine ||
                p.quant_scheme == kV3QuantPerGroupAffine ||
                p.quant_scheme == kV3QuantPerExpertAffine;
            const bool symmetric =
                p.quant_scheme == kV3QuantPerGroupSymmetric ||
                p.quant_scheme == kV3QuantPerChannelSymmetric ||
                p.quant_scheme == kV3QuantPerTensorSymmetric;

            if (affine) {
                if (p.scale_format != kV3ScaleF32 &&
                    p.scale_format != kV3ScaleF16) {
                    diagnostics.error("bad_quant", "tensor '" + ts.name +
                                      "' invalid affine scale_format", 32);
                    return false;
                }
                if (p.zero_format == kV3ZeroNone) {
                    p.zero_format = p.dtype == kV3DtypeI16
                                        ? kV3ZeroI16 : kV3ZeroI8;
                    p.storage_flags |= kV3TensorFlagHasZeroPoints;
                }
                if (p.zero_format != kV3ZeroI8 &&
                    p.zero_format != kV3ZeroI16 &&
                    p.zero_format != kV3ZeroI32) {
                    diagnostics.error("bad_quant", "tensor '" + ts.name +
                                      "' affine scheme requires i8/i16/i32 zero_format",
                                      32);
                    return false;
                }
                if ((p.storage_flags & kV3TensorFlagHasZeroPoints) == 0) {
                    diagnostics.error("bad_quant", "tensor '" + ts.name +
                                      "' affine scheme requires has_zero_points",
                                      32);
                    return false;
                }
                p.codec_flags &= ~kV3CodecFlagSymmetric;
                p.zero_count = p.scale_count;
                p.codec_flags &= ~kV3CodecFlagPerExpert;
                if (p.quant_scheme == kV3QuantPerExpertAffine)
                    p.codec_flags |= kV3CodecFlagPerExpert;
            } else if (symmetric) {
                if (p.scale_format != kV3ScaleF32 &&
                    p.scale_format != kV3ScaleF16) {
                    diagnostics.error("bad_quant", "tensor '" + ts.name +
                                      "' invalid symmetric scale_format", 32);
                    return false;
                }
                if (p.zero_format != kV3ZeroNone ||
                    (p.storage_flags & kV3TensorFlagHasZeroPoints) != 0 ||
                    !ts.explicit_zero_points.empty() ||
                    !ts.explicit_zero_bytes.empty()) {
                    diagnostics.error("bad_quant", "tensor '" + ts.name +
                                      "' symmetric scheme must not carry zero points",
                                      32);
                    return false;
                }
                p.zero_format = kV3ZeroNone;
                p.zero_count = 0;
                p.codec_flags |= kV3CodecFlagSymmetric;
                p.codec_flags &= ~(kV3CodecFlagBlockFP |
                                   kV3CodecFlagPerExpert);
            } else { // block_fp
                if (p.scale_format > kV3ScaleE8M0) {
                    diagnostics.error("bad_quant", "tensor '" + ts.name +
                                      "' invalid block_fp scale_format", 32);
                    return false;
                }
                p.codec_flags |= kV3CodecFlagBlockFP;
                const bool has_zp =
                    (p.storage_flags & kV3TensorFlagHasZeroPoints) != 0;
                if (p.zero_format == kV3ZeroNone) {
                    if (has_zp || !ts.explicit_zero_points.empty() ||
                        !ts.explicit_zero_bytes.empty()) {
                        diagnostics.error("bad_quant", "tensor '" + ts.name +
                                          "' block_fp zero_format/flag mismatch",
                                          32);
                        return false;
                    }
                    p.zero_count = 0;
                    p.codec_flags |= kV3CodecFlagSymmetric;
                } else {
                    if (p.zero_format != kV3ZeroI8 &&
                        p.zero_format != kV3ZeroI16 &&
                        p.zero_format != kV3ZeroI32) {
                        diagnostics.error("bad_quant", "tensor '" + ts.name +
                                          "' block_fp invalid zero_format", 32);
                        return false;
                    }
                    if (!has_zp) {
                        diagnostics.error("bad_quant", "tensor '" + ts.name +
                                          "' block_fp zero points require flag", 32);
                        return false;
                    }
                    p.zero_count = p.scale_count;
                    p.codec_flags &= ~kV3CodecFlagSymmetric;
                }
            }
        }

        // Storage stride validation.
        if (p.storage_stride != 0) {
            if (p.layout != 0 || p.rank < 2) {
                diagnostics.error("bad_tensor", "tensor '" + ts.name +
                                  "' storage_stride invalid for layout/rank", 32);
                return false;
            }
            if (p.storage_stride % 64 != 0) {
                diagnostics.error("bad_tensor", "tensor '" + ts.name +
                                  "' storage_stride must be multiple of 64", 32);
                return false;
            }
            if ((p.codec_flags & kV3CodecFlagRowStridePadded) == 0) {
                diagnostics.error("bad_codec", "tensor '" + ts.name +
                                  "' row_stride_padded codec flag missing", 32);
                return false;
            }
            const std::uint64_t row_elems = p.dims[p.rank - 1];
            const std::uint64_t rows = elems / row_elems;
            std::uint64_t row_bits = 0;
            if (!checkedMul64(row_elems, dtypeBits(p.dtype), row_bits)) {
                diagnostics.error("limit_exceeded", "tensor '" + ts.name +
                                  "' row bit count overflow", 32);
                return false;
            }
            const std::uint64_t min_row_bytes = (row_bits + 7u) / 8u;
            if (p.storage_stride < min_row_bytes) {
                diagnostics.error("bad_tensor", "tensor '" + ts.name +
                                  "' storage_stride smaller than row bytes", 32);
                return false;
            }
            std::uint64_t expected = 0;
            if (!checkedMul64(rows, p.storage_stride, expected) ||
                expected > kQbinV3MaxSectionSize) {
                diagnostics.error("limit_exceeded", "tensor '" + ts.name +
                                  "' strided data size overflow", 32);
                return false;
            }
            (void)expected;
        } else if ((p.codec_flags & kV3CodecFlagRowStridePadded) != 0) {
            diagnostics.error("bad_codec", "tensor '" + ts.name +
                              "' row_stride_padded set without storage_stride",
                              32);
            return false;
        }

        // Build data bytes.
        std::vector<std::uint8_t> data_bytes;
        if (sparse_view) {
            // No dense payload; scales/zero points may still be stored in 33.
        } else if (!ts.raw_data.empty()) {
            std::uint64_t expected_linear = 0;
            if (!dtypeStorageBytes(p.dtype, elems, expected_linear)) {
                diagnostics.error("limit_exceeded", "tensor '" + ts.name +
                                  "' data size overflow", 32);
                return false;
            }
            std::uint64_t expected = expected_linear;
            if (p.storage_stride != 0) {
                const std::uint64_t rows = elems / p.dims[p.rank - 1];
                if (!checkedMul64(rows, p.storage_stride, expected)) {
                    diagnostics.error("limit_exceeded", "tensor '" + ts.name +
                                      "' data size overflow", 32);
                    return false;
                }
            }
            if (ts.raw_data.size() != expected) {
                diagnostics.error("bad_tensor", "tensor '" + ts.name +
                                  "' raw_data size " +
                                  std::to_string(ts.raw_data.size()) +
                                  " does not match expected " +
                                  std::to_string(expected), 32);
                return false;
            }
            data_bytes = ts.raw_data;
            if (ts.quant_scheme != kV3QuantNone) {
                std::vector<double> scales;
                std::vector<std::int32_t> zeros;
                if (!decodeExplicitScales(p, p.scale_count, scales, diagnostics)) {
                    if (diagnostics.hasErrors()) return false;
                    diagnostics.error("bad_quant", "tensor '" + ts.name +
                                      "' raw quantized data requires explicit scales",
                                      32);
                    return false;
                }
                if (p.zero_count != 0 &&
                    !decodeExplicitZeros(p, p.zero_count, zeros, diagnostics)) {
                    if (diagnostics.hasErrors()) return false;
                    diagnostics.error("bad_quant", "tensor '" + ts.name +
                                      "' affine raw data requires explicit zero points",
                                      32);
                    return false;
                }
                std::vector<std::uint8_t> scale_bytes;
                if (!encodeScaleBytes(p, scales, p.scale_count, scale_bytes,
                                      diagnostics)) return false;
                std::vector<std::uint8_t> zero_bytes;
                if (p.zero_count != 0 &&
                    !encodeZeroBytes(p, zeros, p.zero_count, zero_bytes,
                                     diagnostics)) return false;
                // Validate zero range vs storage dtype.
                if (p.zero_count != 0) {
                    std::int64_t qmin = 0, qmax = 0;
                    dtypeQuantRange(p.dtype, qmin, qmax);
                    for (std::int32_t z : zeros) {
                        if (z < qmin || z > qmax ||
                            !zeroRepresentable(p.zero_format, z)) {
                            diagnostics.error("bad_quant", "tensor '" + ts.name +
                                              "' zero point out of range", 32);
                            return false;
                        }
                    }
                }
                p.scales_size = scale_bytes.size();
                p.zero_points_size = zero_bytes.size();
                // Encode padded into buffers via outputs below.
                p.scales_crc32c = crc32c(scale_bytes.data(), scale_bytes.size());
                p.zp_crc32c = zero_bytes.empty() ? 0
                    : crc32c(zero_bytes.data(), zero_bytes.size());
                // Attach bytes via temporary maps keyed by tensor index.
                // We store them directly after data placement.
                // (Handled in the common placement step using local vectors.)
                // To keep this branch simple, re-enter placement with data.
                // We place immediately below using helper lambdas.
                // Store in side vectors.
                // -- fall through using local scale_bytes/zero_bytes.
                std::uint64_t data_off = 0;
                if (!appendAligned(data_bytes, data_off, true, ts)) return false;
                p.data_offset = data_off;
                p.data_size = data_bytes.size();
                p.data_crc32c = crc32c(data_bytes.data(), data_bytes.size());
                std::uint64_t scale_off = 0;
                if (!appendAligned(scale_bytes, scale_off, false, ts)) return false;
                p.scales_offset = scale_off;
                std::uint64_t zero_off = 0;
                if (!appendAligned(zero_bytes, zero_off, false, ts)) return false;
                p.zero_points_offset = zero_off;
                if (p.scales_size != 0) p.scales_section = 33;
                if (p.zero_points_size != 0) p.zero_points_section = 33;
                p.scales_offset = scale_off;
                p.zero_points_offset = zero_off;
                p.data_offset = data_off;
                p.data_section = 33;
                placed.push_back(p);
                continue;
            }
        } else {
            if (ts.values.size() != elems) {
                diagnostics.error("bad_tensor", "tensor '" + ts.name +
                                  "' value count " +
                                  std::to_string(ts.values.size()) +
                                  " does not match element count " +
                                  std::to_string(elems), 32);
                return false;
            }
            if (ts.quant_scheme == kV3QuantNone) {
                if (p.storage_stride == 0) {
                    if (!packRange(p.dtype, ts.values, {}, 0, elems,
                                   data_bytes)) {
                        diagnostics.error("bad_tensor", "tensor '" + ts.name +
                                          "' cannot pack values as dtype", 32);
                        return false;
                    }
                } else {
                    const std::uint64_t row_elems = p.dims[p.rank - 1];
                    const std::uint64_t rows = elems / row_elems;
                    data_bytes.reserve(static_cast<std::size_t>(
                        rows * p.storage_stride));
                    for (std::uint64_t r = 0; r < rows; ++r) {
                        std::vector<std::uint8_t> row_bytes;
                        if (!packRange(p.dtype, ts.values, {},
                                       r * row_elems, row_elems, row_bytes)) {
                            diagnostics.error("bad_tensor", "tensor '" + ts.name +
                                              "' cannot pack row values", 32);
                            return false;
                        }
                        if (row_bytes.size() > p.storage_stride) {
                            diagnostics.error("bad_tensor", "tensor '" + ts.name +
                                              "' row exceeds storage_stride", 32);
                            return false;
                        }
                        data_bytes.insert(data_bytes.end(), row_bytes.begin(),
                                          row_bytes.end());
                        data_bytes.resize(
                            data_bytes.size() +
                                static_cast<std::size_t>(p.storage_stride -
                                                         row_bytes.size()), 0);
                    }
                }
                std::uint64_t expected_size = 0;
                if (p.storage_stride != 0) {
                    const std::uint64_t rows = elems / p.dims[p.rank - 1];
                    checkedMul64(rows, p.storage_stride, expected_size);
                } else {
                    dtypeStorageBytes(p.dtype, elems, expected_size);
                }
                if (data_bytes.size() != expected_size) {
                    diagnostics.error("internal", "tensor '" + ts.name +
                                      "' packed size mismatch", 32);
                    return false;
                }
            } else {
                // Quantize values and collect scales/zero points.
                std::vector<double> scales;
                bool have_scales = decodeExplicitScales(
                    p, p.scale_count, scales, diagnostics);
                if (!have_scales && diagnostics.hasErrors()) return false;
                std::vector<std::int32_t> zeros;
                bool have_zeros = true;
                if (p.zero_count != 0) {
                    have_zeros = decodeExplicitZeros(
                        p, p.zero_count, zeros, diagnostics);
                    if (!have_zeros && diagnostics.hasErrors()) return false;
                }
                const std::uint64_t rows =
                    p.rank <= 1 ? 1 : dimProduct(p.dims, 0, p.rank - 1);
                const std::uint64_t last = p.dims[p.rank - 1];
                const std::uint32_t groups_per_row =
                    (p.quant_scheme == kV3QuantPerGroupAffine ||
                     p.quant_scheme == kV3QuantBlockFP ||
                     p.quant_scheme == kV3QuantPerGroupSymmetric)
                    ? static_cast<std::uint32_t>(
                          (last + p.quant_group_size - 1) / p.quant_group_size)
                    : 0;
                (void)rows;
                const bool symmetric =
                    p.quant_scheme == kV3QuantPerGroupSymmetric ||
                    p.quant_scheme == kV3QuantPerChannelSymmetric ||
                    p.quant_scheme == kV3QuantPerTensorSymmetric ||
                    (p.quant_scheme == kV3QuantBlockFP && p.zero_count == 0);
                if (!have_scales) {
                    std::vector<double> mn(p.scale_count, 0.0);
                    std::vector<double> mx(p.scale_count, 0.0);
                    std::vector<bool> seen(p.scale_count, false);
                    for (std::uint64_t i = 0; i < elems; ++i) {
                        const std::uint64_t si = scaleIndexOf(
                            i, ts, groups_per_row);
                        if (si >= p.scale_count) {
                            diagnostics.error("bad_quant", "tensor '" + ts.name +
                                              "' scale index overflow", 32);
                            return false;
                        }
                        const double x = ts.values[static_cast<std::size_t>(i)];
                        if (!std::isfinite(x)) {
                            diagnostics.error("bad_tensor", "tensor '" + ts.name +
                                              "' contains non-finite value", 32);
                            return false;
                        }
                        if (!seen[si]) {
                            mn[si] = mx[si] = x;
                            seen[si] = true;
                        } else {
                            mn[si] = std::min(mn[si], x);
                            mx[si] = std::max(mx[si], x);
                        }
                    }
                    scales.assign(p.scale_count, 1.0);
                    std::int64_t qmin = 0, qmax = 0;
                    dtypeQuantRange(p.dtype, qmin, qmax);
                    const double qmin_s = static_cast<double>(qmin + 1);
                    const double qmax_s = static_cast<double>(qmax);
                    for (std::uint32_t si = 0; si < p.scale_count; ++si) {
                        double scale = 1.0;
                        if (symmetric) {
                            const double amax = std::max(std::fabs(mn[si]),
                                                         std::fabs(mx[si]));
                            scale = qmax_s > 0.0 ? amax / qmax_s : 1.0;
                        } else {
                            const double range = mx[si] - mn[si];
                            scale = (qmax - qmin) > 0
                                ? range / static_cast<double>(qmax - qmin)
                                : 1.0;
                        }
                        if (!(scale > 0.0) || !std::isfinite(scale)) scale = 1.0;
                        scales[si] = scale;
                    }
                    if (p.scale_format == kV3ScaleE8M0) {
                        for (double& s : scales) {
                            bool ok = false;
                            const std::uint8_t e = floatToE8M0(s, ok);
                            (void)e;
                            // Round up to the next power of two so the block
                            // scale does not underflow.
                            const double l = std::log2(s);
                            long ex = static_cast<long>(std::ceil(l - 1e-12));
                            if (ex > 254) ex = 254;
                            s = std::ldexp(1.0, static_cast<int>(ex));
                            if (!ok && ex < 0) s = 1.0;
                        }
                    }
                    if (!symmetric && p.zero_count != 0) {
                        zeros.assign(p.zero_count, 0);
                        for (std::uint32_t si = 0; si < p.scale_count; ++si) {
                            const double q = roundHalfEven(
                                mn[si] / scales[si]);
                            double z = static_cast<double>(qmin) - q;
                            if (z < static_cast<double>(qmin))
                                z = static_cast<double>(qmin);
                            if (z > static_cast<double>(qmax))
                                z = static_cast<double>(qmax);
                            zeros[si] = static_cast<std::int32_t>(z);
                        }
                    }
                } else if (p.zero_count != 0 && !have_zeros) {
                    // Explicit scales without zero points: derive zeros from
                    // the data range so the affine mapping stays valid.
                    zeros.assign(p.zero_count, 0);
                    std::int64_t qmin_d = 0, qmax_d = 0;
                    dtypeQuantRange(p.dtype, qmin_d, qmax_d);
                    std::vector<double> mnz(p.scale_count, 0.0);
                    std::vector<bool> seenz(p.scale_count, false);
                    for (std::uint64_t i = 0; i < elems; ++i) {
                        const std::uint64_t si = scaleIndexOf(
                            i, ts, groups_per_row);
                        if (si >= p.scale_count) continue;
                        const double x = ts.values[static_cast<std::size_t>(i)];
                        if (!std::isfinite(x)) {
                            diagnostics.error("bad_tensor", "tensor '" + ts.name +
                                              "' contains non-finite value", 32);
                            return false;
                        }
                        if (!seenz[si]) { mnz[si] = x; seenz[si] = true; }
                        else if (x < mnz[si]) { mnz[si] = x; }
                    }
                    for (std::uint32_t si = 0; si < p.scale_count; ++si) {
                        if (!seenz[si]) continue;
                        const double sc = scales[si];
                        if (!(sc > 0.0) || !std::isfinite(sc)) continue;
                        double z = static_cast<double>(qmin_d) -
                                   roundHalfEven(mnz[si] / sc);
                        if (z < static_cast<double>(qmin_d)) z = qmin_d;
                        if (z > static_cast<double>(qmax_d)) z = qmax_d;
                        zeros[si] = static_cast<std::int32_t>(z);
                    }
                }
                if (p.zero_count != 0) {
                    std::int64_t qmin = 0, qmax = 0;
                    dtypeQuantRange(p.dtype, qmin, qmax);
                    for (std::int32_t z : zeros) {
                        if (z < qmin || z > qmax ||
                            !zeroRepresentable(p.zero_format, z)) {
                            diagnostics.error("bad_quant", "tensor '" + ts.name +
                                              "' zero point out of range", 32);
                            return false;
                        }
                    }
                }
                std::vector<std::int32_t> qvals;
                qvals.resize(static_cast<std::size_t>(elems));
                std::int64_t qmin = 0, qmax = 0;
                dtypeQuantRange(p.dtype, qmin, qmax);
                const double qmin_s = static_cast<double>(qmin + 1);
                const double qmax_s = static_cast<double>(qmax);
                for (std::uint64_t i = 0; i < elems; ++i) {
                    const std::uint64_t si = scaleIndexOf(
                        i, ts, groups_per_row);
                    if (si >= scales.size()) {
                        diagnostics.error("bad_quant", "tensor '" + ts.name +
                                          "' scale index overflow", 32);
                        return false;
                    }
                    const double x = ts.values[static_cast<std::size_t>(i)];
                    double q = 0.0;
                    if (symmetric) {
                        q = roundHalfEven(x / scales[si]);
                        if (q < qmin_s) q = qmin_s;
                        if (q > qmax_s) q = qmax_s;
                    } else {
                        const double zp = zeros.empty() ? 0.0 : zeros[si];
                        q = roundHalfEven(x / scales[si]) + zp;
                        if (q < static_cast<double>(qmin)) q = qmin;
                        if (q > static_cast<double>(qmax)) q = qmax;
                    }
                    qvals[static_cast<std::size_t>(i)] =
                        static_cast<std::int32_t>(q);
                }
                // Pack data.
                if (p.storage_stride == 0) {
                    if (!packRange(p.dtype, ts.values, qvals, 0, elems,
                                   data_bytes)) {
                        diagnostics.error("bad_tensor", "tensor '" + ts.name +
                                          "' cannot pack quantized values", 32);
                        return false;
                    }
                } else {
                    const std::uint64_t row_elems = p.dims[p.rank - 1];
                    const std::uint64_t row_count = elems / row_elems;
                    data_bytes.reserve(static_cast<std::size_t>(
                        row_count * p.storage_stride));
                    for (std::uint64_t r = 0; r < row_count; ++r) {
                        std::vector<std::uint8_t> row_bytes;
                        if (!packRange(p.dtype, ts.values, qvals,
                                       r * row_elems, row_elems, row_bytes)) {
                            diagnostics.error("bad_tensor", "tensor '" + ts.name +
                                              "' cannot pack quantized row", 32);
                            return false;
                        }
                        if (row_bytes.size() > p.storage_stride) {
                            diagnostics.error("bad_tensor", "tensor '" + ts.name +
                                              "' row exceeds storage_stride", 32);
                            return false;
                        }
                        data_bytes.insert(data_bytes.end(), row_bytes.begin(),
                                          row_bytes.end());
                        data_bytes.resize(
                            data_bytes.size() +
                                static_cast<std::size_t>(p.storage_stride -
                                                         row_bytes.size()), 0);
                    }
                }
                std::vector<std::uint8_t> scale_bytes;
                if (!encodeScaleBytes(p, scales, p.scale_count, scale_bytes,
                                      diagnostics)) return false;
                std::vector<std::uint8_t> zero_bytes;
                if (p.zero_count != 0 &&
                    !encodeZeroBytes(p, zeros, p.zero_count, zero_bytes,
                                     diagnostics)) return false;
                p.scales_size = scale_bytes.size();
                p.zero_points_size = zero_bytes.size();
                std::uint64_t data_off = 0;
                if (!appendAligned(data_bytes, data_off, true, ts)) return false;
                p.data_offset = data_off;
                p.data_size = data_bytes.size();
                p.data_crc32c = crc32c(data_bytes.data(), data_bytes.size());
                std::uint64_t scale_off = 0;
                if (!appendAligned(scale_bytes, scale_off, false, ts)) return false;
                p.scales_offset = scale_off;
                p.scales_crc32c = p.scales_size == 0 ? 0
                    : crc32c(scale_bytes.data(), scale_bytes.size());
                std::uint64_t zero_off = 0;
                if (!appendAligned(zero_bytes, zero_off, false, ts)) return false;
                p.zero_points_offset = zero_off;
                p.zp_crc32c = p.zero_points_size == 0 ? 0
                    : crc32c(zero_bytes.data(), zero_bytes.size());
                if (p.scale_count != 0) p.scales_section = 33;
                if (p.zero_count != 0) p.zero_points_section = 33;
                placed.push_back(p);
                continue;
            }
        }

        // Common placement for dense scheme-none and sparse-view tensors
        // (scales absent for scheme none).
        if (!sparse_view) {
            std::uint64_t data_off = 0;
            if (!appendAligned(data_bytes, data_off, true, ts)) return false;
            p.data_offset = data_off;
            p.data_size = data_bytes.size();
            p.data_crc32c = crc32c(data_bytes.data(), data_bytes.size());
        }
        // Sparse views may still carry explicit scale/zp? Scheme must be none
        // in v3 sparse views; reject quantized sparse views to keep spec simple.
        if (sparse_view && p.quant_scheme != kV3QuantNone) {
            diagnostics.error("bad_quant", "tensor '" + ts.name +
                              "' sparse_view must use quant_scheme none", 32);
            return false;
        }
        p.scales_section = p.scale_count == 0 ? 0 : 33;
        p.zero_points_section = p.zero_count == 0 ? 0 : 33;
        placed.push_back(p);
    }

    std::vector<std::uint8_t> dir_payload;
    if (!buildV3TensorDirectoryPayload(placed, dir_payload, diagnostics)) {
        return false;
    }
    out.dir_payload = std::move(dir_payload);
    out.data_payload = std::move(data_payload);
    out.tensors = std::move(placed);
    out.manifest_tensors.reserve(out.tensors.size());
    for (const PlacedV3Tensor& t : out.tensors) {
        TensorManifestEntry me;
        me.name = t.name;
        me.dtype = dtypeNameV3(t.dtype);
        me.quant_scheme = t.quant_scheme;
        me.elem_count = t.elem_count;
        me.shape.assign(t.dims, t.dims + t.rank);
        me.data_offset = t.data_offset;
        me.data_size = t.data_size;
        me.data_crc32c = t.data_crc32c;
        me.scale_count = t.scale_count;
        me.zero_point_count = t.zero_count;
        out.manifest_tensors.push_back(me);
    }
    return true;
}

} // namespace backend
} // namespace compiler
} // namespace qwan
