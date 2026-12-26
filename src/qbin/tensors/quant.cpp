#include "quant.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <stdexcept>

#include "half.hpp"

namespace qbin::tensors {
namespace {

// Deterministic round-to-nearest, ties to even. Inputs are clamped to a safe
// integer range before conversion.
int64_t round_nearest_even(double v) noexcept {
    if (!(v == v)) return 0;
    constexpr double kLimit = 9007199254740992.0;  // 2^53
    if (v >= kLimit) return static_cast<int64_t>(kLimit);
    if (v <= -kLimit) return -static_cast<int64_t>(kLimit);
    const double f = std::floor(v);
    const double diff = v - f;
    const int64_t fi = static_cast<int64_t>(f);
    if (diff > 0.5) return fi + 1;
    if (diff < 0.5) return fi;
    return (fi % 2 == 0) ? fi : fi + 1;
}

double finite_or_zero(float v) noexcept {
    return std::isfinite(v) ? static_cast<double>(v) : 0.0;
}

float checked_scale(float scale) {
    if (!(scale > 0.0f) || !std::isfinite(scale)) {
        throw std::invalid_argument("quantization scale must be finite and positive");
    }
    return scale;
}

uint64_t range_product(const Shape& shape, size_t begin, size_t end) {
    uint64_t p = 1;
    for (size_t i = begin; i < end; ++i) {
        p = checked_mul_u64(p, shape.dim(i), "quant: dimension product");
    }
    return p;
}

void write_u16_le(std::vector<uint8_t>& out, uint16_t v) {
    out.push_back(static_cast<uint8_t>(v & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
}

void write_u32_le(std::vector<uint8_t>& out, uint32_t v) {
    out.push_back(static_cast<uint8_t>(v & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 16) & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 24) & 0xFFu));
}

uint16_t read_u16_le(const uint8_t* p) noexcept {
    return static_cast<uint16_t>(static_cast<uint16_t>(p[0]) |
                                 (static_cast<uint16_t>(p[1]) << 8));
}

uint32_t read_u32_le(const uint8_t* p) noexcept {
    return static_cast<uint32_t>(p[0]) |
           (static_cast<uint32_t>(p[1]) << 8) |
           (static_cast<uint32_t>(p[2]) << 16) |
           (static_cast<uint32_t>(p[3]) << 24);
}

}  // namespace

uint64_t quant_param_count(QuantScheme scheme, const Shape& shape, uint32_t axis) {
    if (!scheme_is_quantized(scheme)) return 0;
    if (scheme_is_per_channel(scheme)) {
        if (axis >= shape.rank()) {
            throw std::invalid_argument("quant: per-channel axis out of range");
        }
        return shape.dim(axis);
    }
    if (axis != 0) {
        throw std::invalid_argument("quant: axis must be 0 for per-tensor scheme");
    }
    return 1;
}

void validate_quant_params(const QuantParams& params, const Shape& shape) {
    if (params.scheme == QuantScheme::NONE) {
        if (!params.scales.empty() || !params.zero_points.empty() || params.axis != 0) {
            throw std::invalid_argument("quant: NONE scheme must have no params");
        }
        return;
    }
    const uint64_t count = quant_param_count(params.scheme, shape, params.axis);
    if (params.scales.size() != count) {
        throw std::invalid_argument("quant: scale count does not match scheme/shape");
    }
    for (float s : params.scales) {
        if (!(s > 0.0f) || !std::isfinite(s)) {
            throw std::invalid_argument("quant: scale must be finite and positive");
        }
    }
    const bool asym = scheme_is_asymmetric(params.scheme);
    if (asym) {
        if (params.zero_points.size() != count) {
            throw std::invalid_argument("quant: zero point count mismatch");
        }
        const int32_t qmin = scheme_qmin(params.scheme);
        const int32_t qmax = scheme_qmax(params.scheme);
        for (int8_t z : params.zero_points) {
            if (static_cast<int32_t>(z) < qmin || static_cast<int32_t>(z) > qmax) {
                throw std::invalid_argument("quant: zero point out of range");
            }
        }
    } else if (!params.zero_points.empty()) {
        if (params.zero_points.size() != count) {
            throw std::invalid_argument("quant: symmetric zero point count mismatch");
        }
        for (int8_t z : params.zero_points) {
            if (z != 0) {
                throw std::invalid_argument("quant: symmetric zero point must be 0");
            }
        }
    }
}

QuantParams compute_quant_params(const float* src, const Shape& shape,
                                 QuantScheme scheme, uint32_t axis) {
    if (!scheme_is_quantized(scheme)) {
        throw std::invalid_argument("compute_quant_params: scheme is not quantized");
    }
    const uint64_t total = shape.numel();
    if (total != 0 && !src) {
        throw std::invalid_argument("compute_quant_params: null source");
    }
    const bool per_channel = scheme_is_per_channel(scheme);
    const bool asym = scheme_is_asymmetric(scheme);
    const int32_t qmin = scheme_qmin(scheme);
    const int32_t qmax = scheme_qmax(scheme);

    QuantParams params;
    params.scheme = scheme;
    params.axis = per_channel ? axis : 0;
    const uint64_t count = quant_param_count(scheme, shape, params.axis);
    params.scales.assign(static_cast<size_t>(count), 1.0f);
    if (asym) {
        params.zero_points.assign(static_cast<size_t>(count), 0);
    }
    if (total == 0 || count == 0) return params;

    uint64_t outer_count = 1;
    uint64_t axis_dim = 1;
    uint64_t inner_count = 1;
    if (per_channel) {
        axis_dim = shape.dim(axis);
        outer_count = range_product(shape, 0, axis);
        inner_count = range_product(shape, static_cast<size_t>(axis) + 1, shape.rank());
        if (axis_dim == 0 || inner_count == 0) return params;
    }

    for (uint64_t c = 0; c < count; ++c) {
        double minv = 0.0;
        double maxv = 0.0;
        double max_abs = 0.0;
        if (per_channel) {
            for (uint64_t o = 0; o < outer_count; ++o) {
                const uint64_t base = (o * axis_dim + c) * inner_count;
                for (uint64_t i = 0; i < inner_count; ++i) {
                    const double v = finite_or_zero(src[base + i]);
                    if (v < minv) minv = v;
                    if (v > maxv) maxv = v;
                    const double a = std::fabs(v);
                    if (a > max_abs) max_abs = a;
                }
            }
        } else {
            for (uint64_t i = 0; i < total; ++i) {
                const double v = finite_or_zero(src[i]);
                if (v < minv) minv = v;
                if (v > maxv) maxv = v;
                const double a = std::fabs(v);
                if (a > max_abs) max_abs = a;
            }
        }

        float scale = 1.0f;
        int8_t zp = 0;
        if (asym) {
            const double range = maxv - minv;
            const double denom = static_cast<double>(qmax - qmin);
            double sd = range / denom;
            if (!(sd > 0.0) || !std::isfinite(sd)) sd = 1.0;
            float sf = static_cast<float>(sd);
            if (!(sf > 0.0f) || !std::isfinite(sf)) sf = 1.0f;
            scale = sf;
            const double zpd = static_cast<double>(qmin) - minv / static_cast<double>(scale);
            int64_t zi = round_nearest_even(zpd);
            if (zi < qmin) zi = qmin;
            if (zi > qmax) zi = qmax;
            zp = static_cast<int8_t>(zi);
        } else {
            const double sd = max_abs / static_cast<double>(qmax);
            float sf = static_cast<float>(sd);
            if (!(sf > 0.0f) || !std::isfinite(sf)) sf = 1.0f;
            scale = sf;
            zp = 0;
        }
        params.scales[static_cast<size_t>(c)] = scale;
        if (asym) params.zero_points[static_cast<size_t>(c)] = zp;
    }
    return params;
}

QuantizeResult quantize_tensor(const float* src, const Shape& shape,
                               QuantScheme scheme, uint32_t axis) {
    if (!scheme_is_quantized(scheme)) {
        throw std::invalid_argument("quantize_tensor: scheme is not quantized");
    }
    const uint64_t total = shape.numel();
    if (total != 0 && !src) {
        throw std::invalid_argument("quantize_tensor: null source");
    }

    QuantizeResult result;
    result.params = compute_quant_params(src, shape, scheme, axis);

    const bool int4 = scheme_is_int4(scheme);
    const bool asym = scheme_is_asymmetric(scheme);
    const int32_t qmin = scheme_qmin(scheme);
    const int32_t qmax = scheme_qmax(scheme);
    const bool per_channel = scheme_is_per_channel(scheme);

    uint64_t inner_count = 1;
    uint64_t axis_dim = 1;
    if (per_channel) {
        axis_dim = shape.dim(axis);
        inner_count = range_product(shape, static_cast<size_t>(axis) + 1, shape.rank());
    }

    const uint64_t out_size = int4 ? packed_int4_data_size(shape) : total;
    if (out_size > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        throw std::overflow_error("quantize_tensor: payload too large");
    }
    result.data.assign(static_cast<size_t>(out_size), 0);
    if (total == 0) return result;

    const uint64_t row_elements =
        (shape.rank() == 0) ? 1 : shape.dim(static_cast<size_t>(shape.rank()) - 1);
    const uint64_t row_stride = int4 ? int4_packed_row_bytes(row_elements) : 0;

    for (uint64_t i = 0; i < total; ++i) {
        uint64_t channel = 0;
        if (per_channel) {
            channel = (i / inner_count) % axis_dim;
        }
        const float scale = result.params.scales[static_cast<size_t>(channel)];
        const int32_t zp = asym ? static_cast<int32_t>(
                                      result.params.zero_points[static_cast<size_t>(channel)])
                                : 0;
        const double v = finite_or_zero(src[i]);
        int64_t q = round_nearest_even(v / static_cast<double>(scale)) +
                    static_cast<int64_t>(zp);
        if (q < qmin) q = qmin;
        if (q > qmax) q = qmax;

        if (int4) {
            const uint64_t row = i / row_elements;
            const uint64_t col = i % row_elements;
            const uint64_t byte_index = row * row_stride + (col / 2);
            const uint8_t nib = static_cast<uint8_t>(static_cast<int>(q) & 0x0F);
            if ((col & 1u) == 0) {
                result.data[static_cast<size_t>(byte_index)] =
                    static_cast<uint8_t>((result.data[static_cast<size_t>(byte_index)] & 0xF0u) | nib);
            } else {
                result.data[static_cast<size_t>(byte_index)] =
                    static_cast<uint8_t>((result.data[static_cast<size_t>(byte_index)] & 0x0Fu) |
                                         (nib << 4));
            }
        } else {
            result.data[static_cast<size_t>(i)] =
                static_cast<uint8_t>(static_cast<int>(q) & 0xFF);
        }
    }
    return result;
}

std::vector<float> dequantize_tensor(const uint8_t* data, size_t data_size,
                                     const Shape& shape, const QuantParams& params) {
    if (!scheme_is_quantized(params.scheme)) {
        throw std::invalid_argument("dequantize_tensor: scheme is not quantized");
    }
    validate_quant_params(params, shape);
    const uint64_t total = shape.numel();
    const bool int4 = scheme_is_int4(params.scheme);
    const bool asym = scheme_is_asymmetric(params.scheme);
    const bool per_channel = scheme_is_per_channel(params.scheme);
    const uint64_t expected = int4 ? packed_int4_data_size(shape) : total;
    if (expected != static_cast<uint64_t>(data_size)) {
        throw std::invalid_argument("dequantize_tensor: payload size mismatch");
    }
    if (total != 0 && !data) {
        throw std::invalid_argument("dequantize_tensor: null payload");
    }
    if (total > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        throw std::overflow_error("dequantize_tensor: output too large");
    }
    std::vector<float> out(static_cast<size_t>(total), 0.0f);
    if (total == 0) return out;

    uint64_t inner_count = 1;
    uint64_t axis_dim = 1;
    if (per_channel) {
        axis_dim = shape.dim(params.axis);
        inner_count = range_product(shape, static_cast<size_t>(params.axis) + 1, shape.rank());
    }
    const uint64_t row_elements =
        (shape.rank() == 0) ? 1 : shape.dim(static_cast<size_t>(shape.rank()) - 1);
    const uint64_t row_stride = int4 ? int4_packed_row_bytes(row_elements) : 0;

    for (uint64_t i = 0; i < total; ++i) {
        uint64_t channel = 0;
        if (per_channel) {
            channel = (i / inner_count) % axis_dim;
        }
        const float scale = params.scales[static_cast<size_t>(channel)];
        const int32_t zp =
            asym ? static_cast<int32_t>(params.zero_points[static_cast<size_t>(channel)]) : 0;
        int32_t q = 0;
        if (int4) {
            const uint64_t row = i / row_elements;
            const uint64_t col = i % row_elements;
            const uint64_t byte_index = row * row_stride + (col / 2);
            const uint8_t byte = data[static_cast<size_t>(byte_index)];
            const uint8_t nib = static_cast<uint8_t>((col & 1u) == 0 ? (byte & 0x0Fu) : (byte >> 4));
            q = static_cast<int32_t>(sign_extend_int4(nib));
        } else {
            const uint8_t raw = data[static_cast<size_t>(i)];
            q = static_cast<int32_t>(raw >= 128u ? static_cast<int>(raw) - 256
                                                 : static_cast<int>(raw));
        }
        const double x = (static_cast<double>(q) - static_cast<double>(zp)) *
                         static_cast<double>(scale);
        out[static_cast<size_t>(i)] = static_cast<float>(x);
    }
    return out;
}

void quantize_row_int8(const float* src, size_t count, int8_t* dst, float scale,
                       int8_t zero_point, bool symmetric) {
    checked_scale(scale);
    if (count != 0 && (!src || !dst)) {
        throw std::invalid_argument("quantize_row_int8: null buffer");
    }
    const int32_t qmin = symmetric ? -127 : -128;
    const int32_t qmax = 127;
    for (size_t i = 0; i < count; ++i) {
        const double v = finite_or_zero(src[i]);
        int64_t q = round_nearest_even(v / static_cast<double>(scale)) + zero_point;
        if (q < qmin) q = qmin;
        if (q > qmax) q = qmax;
        dst[i] = static_cast<int8_t>(static_cast<int>(q));
    }
}

void dequantize_row_int8(const int8_t* src, size_t count, float* dst, float scale,
                         int8_t zero_point) {
    checked_scale(scale);
    if (count != 0 && (!src || !dst)) {
        throw std::invalid_argument("dequantize_row_int8: null buffer");
    }
    for (size_t i = 0; i < count; ++i) {
        const double x = (static_cast<double>(src[i]) - static_cast<double>(zero_point)) *
                         static_cast<double>(scale);
        dst[i] = static_cast<float>(x);
    }
}

void quantize_row_int4(const float* src, size_t count, uint8_t* dst,
                       size_t dst_stride, float scale, int8_t zero_point,
                       bool symmetric) {
    checked_scale(scale);
    const size_t needed = count / 2 + count % 2;
    if (dst_stride < needed) {
        throw std::invalid_argument("quantize_row_int4: destination stride too small");
    }
    if (dst_stride != 0 && !dst) {
        throw std::invalid_argument("quantize_row_int4: null destination");
    }
    if (count != 0 && !src) {
        throw std::invalid_argument("quantize_row_int4: null source");
    }
    if (dst && dst_stride != 0) std::memset(dst, 0, dst_stride);
    const int32_t qmin = symmetric ? -7 : -8;
    const int32_t qmax = 7;
    for (size_t i = 0; i < count; ++i) {
        const double v = finite_or_zero(src[i]);
        int64_t q = round_nearest_even(v / static_cast<double>(scale)) + zero_point;
        if (q < qmin) q = qmin;
        if (q > qmax) q = qmax;
        const uint8_t nib = static_cast<uint8_t>(static_cast<int>(q) & 0x0F);
        const size_t bi = i / 2;
        if ((i & 1u) == 0) {
            dst[bi] = static_cast<uint8_t>((dst[bi] & 0xF0u) | nib);
        } else {
            dst[bi] = static_cast<uint8_t>((dst[bi] & 0x0Fu) | (nib << 4));
        }
    }
}

void dequantize_row_int4(const uint8_t* src, size_t src_stride, size_t count,
                         float* dst, float scale, int8_t zero_point) {
    checked_scale(scale);
    const size_t needed = count / 2 + count % 2;
    if (src_stride < needed) {
        throw std::invalid_argument("dequantize_row_int4: source stride too small");
    }
    if (count != 0 && (!src || !dst)) {
        throw std::invalid_argument("dequantize_row_int4: null buffer");
    }
    for (size_t i = 0; i < count; ++i) {
        const uint8_t byte = src[i / 2];
        const uint8_t nib = static_cast<uint8_t>((i & 1u) == 0 ? (byte & 0x0Fu) : (byte >> 4));
        const int32_t q = static_cast<int32_t>(sign_extend_int4(nib));
        const double x = (static_cast<double>(q) - static_cast<double>(zero_point)) *
                         static_cast<double>(scale);
        dst[i] = static_cast<float>(x);
    }
}

std::vector<uint8_t> encode_scales_f32(const std::vector<float>& scales) {
    std::vector<uint8_t> out;
    out.reserve(scales.size() * 4);
    for (float s : scales) {
        uint32_t bits = 0;
        std::memcpy(&bits, &s, sizeof(bits));
        write_u32_le(out, bits);
    }
    return out;
}

std::vector<uint8_t> encode_scales_f16(const std::vector<float>& scales) {
    std::vector<uint8_t> out;
    out.reserve(scales.size() * 2);
    for (float s : scales) {
        write_u16_le(out, float_to_f16_bits(s));
    }
    return out;
}

std::vector<float> decode_scales_f32(const uint8_t* data, size_t count) {
    if (count != 0 && !data) {
        throw std::invalid_argument("decode_scales_f32: null data");
    }
    std::vector<float> out(count);
    for (size_t i = 0; i < count; ++i) {
        const uint32_t bits = read_u32_le(data + i * 4);
        float s = 0.0f;
        std::memcpy(&s, &bits, sizeof(s));
        out[i] = s;
    }
    return out;
}

std::vector<float> decode_scales_f16(const uint8_t* data, size_t count) {
    if (count != 0 && !data) {
        throw std::invalid_argument("decode_scales_f16: null data");
    }
    std::vector<float> out(count);
    for (size_t i = 0; i < count; ++i) {
        out[i] = f16_bits_to_float(read_u16_le(data + i * 2));
    }
    return out;
}

}  // namespace qbin::tensors
