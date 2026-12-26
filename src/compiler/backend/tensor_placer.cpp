#include "tensor_placer.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <map>
#include <set>

#include "checksum.hpp"

namespace qwan {
namespace compiler {
namespace backend {

bool bytesLess(const std::string& a, const std::string& b) {
    const std::size_t n = std::min(a.size(), b.size());
    if (n != 0) {
        const int cmp = std::memcmp(a.data(), b.data(), n);
        if (cmp != 0) return cmp < 0;
    }
    return a.size() < b.size();
}

double roundHalfEven(double value) {
    const double f = std::floor(value);
    const double diff = value - f;
    if (diff > 0.5) return f + 1.0;
    if (diff < 0.5) return f;
    // Exact tie: choose the even neighbour.
    const double half = f * 0.5;
    if (std::floor(half) == half) return f;
    return f + 1.0;
}

std::uint16_t floatToHalf(float value) {
    std::uint32_t bits = 0;
    std::memcpy(&bits, &value, sizeof(bits));
    const std::uint32_t sign = (bits >> 16) & 0x8000u;
    const std::uint32_t exp = (bits >> 23) & 0xFFu;
    const std::uint32_t mant = bits & 0x7FFFFFu;

    if (exp == 0xFFu) {
        // Inf or NaN.
        if (mant == 0) return static_cast<std::uint16_t>(sign | 0x7C00u);
        std::uint16_t payload = static_cast<std::uint16_t>(mant >> 13);
        if (payload == 0) payload = 1;
        return static_cast<std::uint16_t>(sign | 0x7C00u | payload);
    }

    const int unbiased = static_cast<int>(exp) - 127;
    if (unbiased > 15) {
        return static_cast<std::uint16_t>(sign | 0x7C00u); // overflow -> inf
    }
    if (unbiased < -24) {
        return static_cast<std::uint16_t>(sign); // underflow -> zero
    }

    if (unbiased < -14) {
        // Subnormal half.
        const std::uint32_t full = mant | 0x800000u;
        const int shift = (-14 - unbiased) + 13; // 14..24
        std::uint32_t half = full >> shift;
        const std::uint32_t rem = full & ((1u << shift) - 1u);
        const std::uint32_t halfway = 1u << (shift - 1);
        if (rem > halfway || (rem == halfway && (half & 1u))) {
            ++half;
        }
        return static_cast<std::uint16_t>(sign | half);
    }

    const std::uint32_t half_exp = static_cast<std::uint32_t>(unbiased + 15);
    std::uint32_t half_mant = mant >> 13;
    const std::uint32_t rem = mant & 0x1FFFu;
    if (rem > 0x1000u || (rem == 0x1000u && (half_mant & 1u))) {
        ++half_mant;
        if (half_mant == 0x400u) {
            half_mant = 0;
            return static_cast<std::uint16_t>(sign | ((half_exp + 1) << 10));
        }
    }
    return static_cast<std::uint16_t>(sign | (half_exp << 10) | half_mant);
}

namespace {

struct ResolvedTensor {
    const EmitterTensor* src = nullptr;
    std::uint16_t dtype = 1;
    std::uint16_t layout = 0;
    std::uint8_t rank = 0;
    std::uint8_t quant_scheme = 0;
    std::uint8_t quant_axis = 0;
    std::uint8_t quant_group_size = 0;
    std::uint8_t flags = 0;
    std::uint64_t dims[8] = {0, 0, 0, 0, 0, 0, 0, 0};
    std::uint64_t elem_count = 0;
    std::size_t ordered_index = 0;
};

std::uint64_t productDims(const std::vector<std::uint64_t>& shape, bool& overflow) {
    std::uint64_t p = 1;
    overflow = false;
    for (std::uint64_t d : shape) {
        if (d == 0) {
            overflow = true;
            return 0;
        }
        if (p > (std::numeric_limits<std::uint64_t>::max() / d)) {
            overflow = true;
            return 0;
        }
        p *= d;
    }
    return p;
}

std::uint64_t expectedDataSize(std::uint16_t dtype, std::uint64_t elems) {
    switch (dtype) {
        case 1: return elems * 4u;              // f32
        case 2: return elems * 2u;              // f16
        case 3: return elems;                   // i8
        case 4: return (elems + 1u) / 2u;       // i4
        case 5: return elems * 4u;              // i32
        case 6: return elems;                   // u8
        default: return 0;
    }
}

const char* dtypeName(std::uint16_t dtype) {
    switch (dtype) {
        case 1: return "f32";
        case 2: return "f16";
        case 3: return "i8";
        case 4: return "i4";
        case 5: return "i32";
        case 6: return "u8";
        default: return "unknown";
    }
}

bool isQuantDtype(std::uint16_t dtype) { return dtype == 3 || dtype == 4; }

// Channel index for per-channel or per-group quantization.
std::uint64_t channelOf(std::uint64_t linear, std::uint8_t scheme,
                        std::uint8_t axis, const std::uint64_t dims[8],
                        std::uint8_t rank, std::uint16_t layout,
                        std::uint32_t group_size) {
    if (scheme == 1) return 0;
    std::uint64_t inner = 1;
    std::uint64_t coordinate = 0;
    if (layout == 0) {
        // Row-major: last dimension contiguous.
        for (std::uint8_t i = static_cast<std::uint8_t>(axis + 1); i < rank; ++i) {
            inner *= dims[i];
        }
        coordinate = (linear / inner) % dims[axis];
    } else {
        // Column-major: first dimension contiguous.
        inner = 1;
        for (std::uint8_t i = 0; i < axis; ++i) {
            inner *= dims[i];
        }
        coordinate = (linear / inner) % dims[axis];
    }
    if (scheme == 2) return coordinate;
    // Per-group (axis == rank - 1).
    return coordinate / static_cast<std::uint64_t>(group_size);
}

bool encodeFloatPayload(const EmitterTensor& t, std::uint16_t dtype,
                        std::uint64_t elems, std::vector<std::uint8_t>& out,
                        Diagnostics& diag) {
    const std::string& name = t.name;
    switch (dtype) {
        case 1: { // f32
            if (t.values.size() != elems) {
                diag.error("bad_tensor",
                           "tensor '" + name + "' f32 value count " +
                               std::to_string(t.values.size()) +
                               " does not match element count " +
                               std::to_string(elems),
                           32);
                return false;
            }
            out.reserve(static_cast<std::size_t>(elems) * 4u);
            for (float v : t.values) {
                std::uint32_t bits = 0;
                std::memcpy(&bits, &v, sizeof(bits));
                detail::appendU32(out, bits);
            }
            return true;
        }
        case 2: { // f16
            if (t.values.size() != elems) {
                diag.error("bad_tensor",
                           "tensor '" + name + "' f16 value count mismatch", 32);
                return false;
            }
            out.reserve(static_cast<std::size_t>(elems) * 2u);
            for (float v : t.values) {
                detail::appendU16(out, floatToHalf(v));
            }
            return true;
        }
        case 5: { // i32 (master values rounded)
            if (t.values.size() != elems) {
                diag.error("bad_tensor",
                           "tensor '" + name + "' i32 value count mismatch", 32);
                return false;
            }
            out.reserve(static_cast<std::size_t>(elems) * 4u);
            for (float v : t.values) {
                const double r = roundHalfEven(static_cast<double>(v));
                std::int32_t iv = static_cast<std::int32_t>(r);
                detail::appendU32(out, static_cast<std::uint32_t>(iv));
            }
            return true;
        }
        case 6: { // u8
            if (t.values.size() != elems) {
                diag.error("bad_tensor",
                           "tensor '" + name + "' u8 value count mismatch", 32);
                return false;
            }
            out.reserve(static_cast<std::size_t>(elems));
            for (float v : t.values) {
                double r = roundHalfEven(static_cast<double>(v));
                if (r < 0.0) r = 0.0;
                if (r > 255.0) r = 255.0;
                out.push_back(static_cast<std::uint8_t>(r));
            }
            return true;
        }
        default:
            return false;
    }
}

bool quantizeTensor(const EmitterTensor& t, const ResolvedTensor& rt,
                    const BuildOptions& options, std::vector<std::uint8_t>& data_out,
                    std::vector<std::uint8_t>& scales_out,
                    std::vector<std::uint8_t>& zeros_out, Diagnostics& diag) {
    const std::string& name = t.name;
    const std::uint64_t elems = rt.elem_count;
    const std::uint16_t dtype = rt.dtype;
    const std::uint8_t scheme = rt.quant_scheme;
    const std::uint8_t axis = rt.quant_axis;

    std::uint32_t scale_count = 1;
    if (scheme == 2) {
        scale_count = static_cast<std::uint32_t>(rt.dims[axis]);
    } else if (scheme == 3) {
        const std::uint64_t last = rt.dims[rt.rank - 1];
        const std::uint64_t gs = rt.quant_group_size;
        scale_count = static_cast<std::uint32_t>((last + gs - 1) / gs);
    }
    if (scale_count == 0) {
        diag.error("bad_quant", "tensor '" + name + "' has zero scale count", 32);
        return false;
    }

    // Resolve scales.
    std::vector<float> scales;
    if (!t.explicit_scales.empty()) {
        if (t.explicit_scales.size() != scale_count) {
            diag.error("bad_quant",
                       "tensor '" + name + "' explicit scale count " +
                           std::to_string(t.explicit_scales.size()) +
                           " does not match expected " +
                           std::to_string(scale_count),
                       32);
            return false;
        }
        scales = t.explicit_scales;
        for (float s : scales) {
            if (!(s > 0.0f) || !std::isfinite(s)) {
                diag.error("bad_quant",
                           "tensor '" + name + "' has non-positive or non-finite scale",
                           32);
                return false;
            }
        }
    } else if (!t.raw_data.empty()) {
        diag.error("bad_quant",
                   "tensor '" + name +
                       "' provides raw quantized data without explicit scales",
                   32);
        return false;
    } else {
        scales.assign(scale_count, 1.0f);
        if (t.values.size() != elems) {
            diag.error("bad_tensor",
                       "tensor '" + name + "' value count mismatch for quantization",
                       32);
            return false;
        }
        const double qmax = (dtype == 4) ? 7.0 : 127.0;
        std::vector<double> absmax(scale_count, 0.0);
        for (std::uint64_t i = 0; i < elems; ++i) {
            const float v = t.values[static_cast<std::size_t>(i)];
            if (!std::isfinite(v)) {
                diag.error("bad_quant",
                           "tensor '" + name + "' contains non-finite value", 32);
                return false;
            }
            const std::uint64_t ch =
                channelOf(i, scheme, axis, rt.dims, rt.rank, rt.layout,
                          rt.quant_group_size);
            if (ch >= scale_count) continue;
            const double a = std::fabs(static_cast<double>(v));
            if (a > absmax[static_cast<std::size_t>(ch)]) {
                absmax[static_cast<std::size_t>(ch)] = a;
            }
        }
        for (std::uint32_t c = 0; c < scale_count; ++c) {
            float s = 1.0f;
            if (absmax[c] > 0.0) {
                const double raw = absmax[c] / qmax;
                s = static_cast<float>(raw);
                if (!(s > 0.0f) || !std::isfinite(s)) s = 1.0f;
                const float min_normal = std::numeric_limits<float>::min();
                if (s < min_normal) s = min_normal;
            }
            scales[c] = s;
        }
    }

    // Resolve zero points (mandatory for i8/i4).
    std::vector<std::int32_t> zeros;
    const std::int32_t zmin = (dtype == 4) ? -8 : -128;
    const std::int32_t zmax = (dtype == 4) ? 7 : 127;
    if (!t.explicit_zero_points.empty()) {
        if (t.explicit_zero_points.size() != scale_count) {
            diag.error("bad_quant",
                       "tensor '" + name + "' explicit zero-point count mismatch",
                       32);
            return false;
        }
        zeros = t.explicit_zero_points;
    } else if (!t.raw_data.empty()) {
        zeros.assign(scale_count, 0);
    } else {
        zeros.assign(scale_count, 0);
    }
    for (std::int32_t z : zeros) {
        if (z < zmin || z > zmax) {
            diag.error("bad_quant",
                       "tensor '" + name + "' zero point out of range", 32);
            return false;
        }
    }

    // Encode element payload.
    if (!t.raw_data.empty()) {
        const std::uint64_t expect = expectedDataSize(dtype, elems);
        if (t.raw_data.size() != expect) {
            diag.error("bad_tensor",
                       "tensor '" + name + "' raw payload size " +
                           std::to_string(t.raw_data.size()) +
                           " does not match expected " + std::to_string(expect),
                       32);
            return false;
        }
        data_out = t.raw_data;
    } else {
        if (t.values.size() != elems) {
            diag.error("bad_tensor",
                       "tensor '" + name + "' value count mismatch", 32);
            return false;
        }
        const std::int32_t qmin = (dtype == 4) ? -8 : -128;
        const std::int32_t qmax = (dtype == 4) ? 7 : 127;
        if (dtype == 3) {
            data_out.reserve(static_cast<std::size_t>(elems));
            for (std::uint64_t i = 0; i < elems; ++i) {
                const std::uint64_t ch =
                    channelOf(i, scheme, axis, rt.dims, rt.rank, rt.layout,
                              rt.quant_group_size);
                const float s = scales[ch];
                const std::int32_t zp = zeros[ch];
                const double qd =
                    roundHalfEven(static_cast<double>(t.values[static_cast<std::size_t>(i)]) /
                                  static_cast<double>(s)) +
                    static_cast<double>(zp);
                std::int32_t q = static_cast<std::int32_t>(qd);
                if (q < qmin) q = qmin;
                if (q > qmax) q = qmax;
                data_out.push_back(static_cast<std::uint8_t>(
                    static_cast<std::uint8_t>(q) & 0xFFu));
            }
        } else { // i4
            data_out.assign(static_cast<std::size_t>((elems + 1u) / 2u), 0);
            for (std::uint64_t i = 0; i < elems; ++i) {
                const std::uint64_t ch =
                    channelOf(i, scheme, axis, rt.dims, rt.rank, rt.layout,
                              rt.quant_group_size);
                const float s = scales[ch];
                const std::int32_t zp = zeros[ch];
                const double qd =
                    roundHalfEven(static_cast<double>(t.values[static_cast<std::size_t>(i)]) /
                                  static_cast<double>(s)) +
                    static_cast<double>(zp);
                std::int32_t q = static_cast<std::int32_t>(qd);
                if (q < qmin) q = qmin;
                if (q > qmax) q = qmax;
                const std::uint8_t nib = static_cast<std::uint8_t>(q & 0x0F);
                const std::size_t byte_i = static_cast<std::size_t>(i / 2u);
                if ((i & 1u) == 0) {
                    data_out[byte_i] = static_cast<std::uint8_t>(
                        (data_out[byte_i] & 0xF0u) | nib);
                } else {
                    data_out[byte_i] = static_cast<std::uint8_t>(
                        (data_out[byte_i] & 0x0Fu) | (nib << 4));
                }
            }
        }
    }

    // Encode scales and zero points little-endian.
    scales_out.clear();
    scales_out.reserve(scales.size() * 4u);
    for (float s : scales) {
        std::uint32_t bits = 0;
        std::memcpy(&bits, &s, sizeof(bits));
        detail::appendU32(scales_out, bits);
    }
    zeros_out.clear();
    zeros_out.reserve(zeros.size() * 4u);
    for (std::int32_t z : zeros) {
        detail::appendU32(zeros_out, static_cast<std::uint32_t>(z));
    }
    (void)options;
    return true;
}

} // namespace

bool placeTensors(const std::vector<EmitterTensor>& tensors,
                  const BuildOptions& options, Diagnostics& diagnostics,
                  TensorPlacementOutput& out) {
    out = TensorPlacementOutput();

    if (tensors.size() > 0x1000000u) {
        diagnostics.error("limit_exceeded", "tensor count exceeds 2^24", 32);
        return false;
    }

    // Sort indices by tensor name (unsigned bytes).
    std::vector<std::size_t> order(tensors.size());
    for (std::size_t i = 0; i < order.size(); ++i) order[i] = i;
    std::sort(order.begin(), order.end(), [&](std::size_t a, std::size_t b) {
        return bytesLess(tensors[a].name, tensors[b].name);
    });

    // Validate names: non-empty and unique.
    for (std::size_t i = 0; i < order.size(); ++i) {
        const EmitterTensor& t = tensors[order[i]];
        if (t.name.empty()) {
            diagnostics.error("bad_tensor", "tensor name must be non-empty", 32);
            return false;
        }
        if (t.name.size() >= (1u << 24)) {
            diagnostics.error("limit_exceeded", "tensor name too long", 32);
            return false;
        }
        if (i > 0 && t.name == tensors[order[i - 1]].name) {
            diagnostics.error("bad_tensor",
                              "duplicate tensor name '" + t.name + "'", 32);
            return false;
        }
    }

    struct Prepared {
        ResolvedTensor rt;
        std::vector<std::uint8_t> data;
        std::vector<std::uint8_t> scales;
        std::vector<std::uint8_t> zeros;
        std::uint32_t scale_count = 0;
        std::uint32_t zero_count = 0;
        std::uint32_t data_crc = 0;
    };

    std::vector<Prepared> prepared;
    prepared.reserve(order.size());

    for (std::size_t idx : order) {
        const EmitterTensor& t = tensors[idx];
        Prepared p;
        p.rt.src = &t;
        p.rt.ordered_index = prepared.size();

        // Resolve dtype.
        if (t.dtype == TensorDtype::Auto) {
            switch (options.quantization) {
                case Quantization::F32: p.rt.dtype = 1; break;
                case Quantization::Int8: p.rt.dtype = 3; break;
                case Quantization::Int4: p.rt.dtype = 4; break;
            }
        } else {
            p.rt.dtype = static_cast<std::uint16_t>(t.dtype);
        }
        if (p.rt.dtype < 1 || p.rt.dtype > 6) {
            diagnostics.error("bad_tensor",
                              "tensor '" + t.name + "' has invalid dtype", 32);
            return false;
        }
        p.rt.layout = t.layout == 0 ? 0 : (t.layout == 1 ? 1 : 255);
        if (p.rt.layout == 255) {
            diagnostics.error("bad_tensor",
                              "tensor '" + t.name + "' invalid layout", 32);
            return false;
        }

        // Validate shape.
        if (t.shape.empty() || t.shape.size() > 8) {
            diagnostics.error("bad_tensor",
                              "tensor '" + t.name + "' rank must be 1..8", 32);
            return false;
        }
        p.rt.rank = static_cast<std::uint8_t>(t.shape.size());
        bool ovf = false;
        const std::uint64_t elems = productDims(t.shape, ovf);
        if (ovf || elems == 0) {
            diagnostics.error("bad_tensor",
                              "tensor '" + t.name + "' has zero or overflowing dims",
                              32);
            return false;
        }
        if (elems > (1ull << 48)) {
            diagnostics.error("limit_exceeded",
                              "tensor '" + t.name + "' element count exceeds 2^48",
                              32);
            return false;
        }
        p.rt.elem_count = elems;
        for (std::size_t d = 0; d < t.shape.size(); ++d) {
            if (t.shape[d] == 0 ||
                t.shape[d] > (std::numeric_limits<std::uint64_t>::max() >> 1)) {
                diagnostics.error("bad_tensor",
                                  "tensor '" + t.name + "' has invalid dim", 32);
                return false;
            }
            if (d >= 8) break;
            p.rt.dims[d] = t.shape[d];
        }

        // Resolve quantization scheme.
        const bool quant_dtype = isQuantDtype(p.rt.dtype);
        if (!quant_dtype) {
            if (t.quant != QuantScheme::Auto && t.quant != QuantScheme::None) {
                diagnostics.error("bad_quant",
                                  "tensor '" + t.name +
                                      "' non-quantized dtype cannot carry a quant scheme",
                                  32);
                return false;
            }
            p.rt.quant_scheme = 0;
            p.rt.quant_axis = 0;
            p.rt.quant_group_size = 0;
        } else {
            QuantScheme scheme = t.quant;
            if (scheme == QuantScheme::Auto) {
                switch (options.granularity) {
                    case QuantGranularity::PerTensor: scheme = QuantScheme::PerTensor; break;
                    case QuantGranularity::PerChannel: scheme = QuantScheme::PerChannel; break;
                    case QuantGranularity::PerGroup: scheme = QuantScheme::PerGroup; break;
                }
            }
            if (scheme == QuantScheme::None || scheme == QuantScheme::Auto) {
                diagnostics.error("bad_quant",
                                  "tensor '" + t.name +
                                      "' quantized dtype requires per-tensor/channel/group scheme",
                                  32);
                return false;
            }
            p.rt.quant_scheme = static_cast<std::uint8_t>(scheme);
            if (scheme == QuantScheme::PerTensor) {
                p.rt.quant_axis = 0;
                p.rt.quant_group_size = 0;
            } else if (scheme == QuantScheme::PerChannel) {
                if (t.quant_axis >= p.rt.rank) {
                    diagnostics.error("bad_quant",
                                      "tensor '" + t.name + "' quant axis out of range",
                                      32);
                    return false;
                }
                p.rt.quant_axis = static_cast<std::uint8_t>(t.quant_axis);
                p.rt.quant_group_size = 0;
            } else { // PerGroup
                p.rt.quant_axis = static_cast<std::uint8_t>(p.rt.rank - 1);
                const std::uint32_t gs = t.group_size;
                const bool pow2 = gs != 0 && (gs & (gs - 1)) == 0;
                if (!pow2 || gs < 16 || gs > 1024) {
                    diagnostics.error("bad_quant",
                                      "tensor '" + t.name +
                                          "' group_size must be power of two in 16..1024",
                                      32);
                    return false;
                }
                p.rt.quant_group_size = static_cast<std::uint8_t>(gs <= 255 ? gs : 0);
                // quant_group_size field is u8; spec allows up to 1024, so
                // larger group sizes cannot be represented in v2.0 descriptors.
                if (gs > 255) {
                    diagnostics.error("bad_quant",
                                      "tensor '" + t.name +
                                          "' group_size exceeds v2.0 u8 field capacity",
                                      32);
                    return false;
                }
            }
        }
        p.rt.flags = static_cast<std::uint8_t>(t.flags & 0x03u);

        // Encode data + quant parameters.
        const std::uint64_t expect_size = expectedDataSize(p.rt.dtype, elems);
        if (!quant_dtype) {
            if (!t.raw_data.empty()) {
                if (t.raw_data.size() != expect_size) {
                    diagnostics.error("bad_tensor",
                                      "tensor '" + t.name +
                                          "' raw payload size mismatch",
                                      32);
                    return false;
                }
                p.data = t.raw_data;
            } else if (!encodeFloatPayload(t, p.rt.dtype, elems, p.data,
                                           diagnostics)) {
                return false;
            }
            p.scale_count = 0;
            p.zero_count = 0;
        } else {
            if (!quantizeTensor(t, p.rt, options, p.data, p.scales, p.zeros,
                                diagnostics)) {
                return false;
            }
            p.scale_count = static_cast<std::uint32_t>(p.scales.size() / 4u);
            p.zero_count = static_cast<std::uint32_t>(p.zeros.size() / 4u);
            if (p.scale_count != p.zero_count) {
                diagnostics.error("bad_quant",
                                  "tensor '" + t.name +
                                      "' scale count must equal zero point count",
                                  32);
                return false;
            }
            p.rt.flags = static_cast<std::uint8_t>(p.rt.flags | 0x04u);
        }
        if (p.data.size() != expect_size) {
            diagnostics.error("bad_tensor",
                              "tensor '" + t.name + "' encoded size mismatch", 32);
            return false;
        }
        p.data_crc = crc32c(p.data.data(), p.data.size());
        prepared.push_back(std::move(p));
    }

    // Pack section 33 payload. All offsets are section-relative and every
    // region starts on a 64-byte boundary (qbin v2 sections 9.2 and 13.1).
    std::vector<std::uint8_t>& payload = out.data_payload;
    const std::uint64_t align = 64;

    struct Key {
        std::uint16_t dtype;
        std::vector<std::uint8_t> data;
        std::vector<std::uint8_t> scales;
        std::vector<std::uint8_t> zeros;
        bool operator<(const Key& o) const {
            if (dtype != o.dtype) return dtype < o.dtype;
            if (data != o.data) return data < o.data;
            if (scales != o.scales) return scales < o.scales;
            return zeros < o.zeros;
        }
    };
    std::map<Key, PlacedTensor> dedup_map;

    for (Prepared& p : prepared) {
        PlacedTensor pt;
        pt.name = p.rt.src->name;
        pt.dtype = p.rt.dtype;
        pt.layout = p.rt.layout;
        pt.rank = p.rt.rank;
        pt.quant_scheme = p.rt.quant_scheme;
        pt.quant_axis = p.rt.quant_axis;
        pt.flags = p.rt.flags;
        pt.quant_group_size = p.rt.quant_group_size;
        for (int i = 0; i < 8; ++i) pt.dims[i] = p.rt.dims[i];
        pt.elem_count = p.rt.elem_count;
        pt.scale_count = p.scale_count;
        pt.zero_point_count = p.zero_count;

        bool reused = false;
        if (options.dedup_constants) {
            Key key;
            key.dtype = p.rt.dtype;
            key.data = p.data;
            key.scales = p.scales;
            key.zeros = p.zeros;
            auto it = dedup_map.find(key);
            if (it != dedup_map.end()) {
                const PlacedTensor& prev = it->second;
                pt.data_offset = prev.data_offset;
                pt.data_size = prev.data_size;
                pt.scales_offset = prev.scales_offset;
                pt.zero_points_offset = prev.zero_points_offset;
                pt.scale_count = prev.scale_count;
                pt.zero_point_count = prev.zero_point_count;
                reused = true;
            }
        }

        if (!reused) {
            detail::padTo(payload, align);
            pt.data_offset = payload.size();
            payload.insert(payload.end(), p.data.begin(), p.data.end());
            pt.data_size = p.data.size();
            if (p.scale_count > 0) {
                detail::padTo(payload, align);
                pt.scales_offset = payload.size();
                payload.insert(payload.end(), p.scales.begin(), p.scales.end());
            } else {
                pt.scales_offset = 0;
            }
            if (p.zero_count > 0) {
                detail::padTo(payload, align);
                pt.zero_points_offset = payload.size();
                payload.insert(payload.end(), p.zeros.begin(), p.zeros.end());
            } else {
                pt.zero_points_offset = 0;
            }
            if (options.dedup_constants) {
                Key key;
                key.dtype = p.rt.dtype;
                key.data = p.data;
                key.scales = p.scales;
                key.zeros = p.zeros;
                dedup_map.emplace(std::move(key), pt);
            }
        }
        pt.data_crc32c = p.data_crc;

        TensorManifestEntry me;
        me.name = pt.name;
        me.dtype = dtypeName(pt.dtype);
        me.quant_scheme = pt.quant_scheme;
        me.elem_count = pt.elem_count;
        me.shape.assign(pt.dims, pt.dims + pt.rank);
        me.data_offset = pt.data_offset;
        me.data_size = pt.data_size;
        me.data_crc32c = pt.data_crc32c;
        me.scale_count = pt.scale_count;
        me.zero_point_count = pt.zero_point_count;
        out.manifest_tensors.push_back(std::move(me));
        out.tensors.push_back(std::move(pt));
    }

    return true;
}

} // namespace backend
} // namespace compiler
} // namespace qwan
