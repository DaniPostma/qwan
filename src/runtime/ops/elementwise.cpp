#include "elementwise.hpp"

#include <cmath>
#include <cstring>
#include <limits>
#include <vector>

namespace qwan {
namespace ops {
namespace {

enum class BwdKind { Add, Sub, Mul, Div };

struct BroadcastBinary {
    Shape out;
    std::array<std::size_t, static_cast<std::size_t>(Shape::kMaxRank)> sa{};
    std::array<std::size_t, static_cast<std::size_t>(Shape::kMaxRank)> sb{};
};

Status prepare_binary_forward(TensorView a, TensorView b, MutableTensorView y,
                              BroadcastBinary& bb) {
    Status s = validate_view(a);
    if (s != Status::Ok) return s;
    s = validate_view(b);
    if (s != Status::Ok) return s;
    s = validate_view(y);
    if (s != Status::Ok) return s;
    s = broadcast_shapes(a.shape, b.shape, bb.out);
    if (s != Status::Ok) return s;
    if (y.shape != bb.out) return Status::ShapeMismatch;
    s = broadcast_strides(a.shape, bb.out, bb.sa);
    if (s != Status::Ok) return s;
    return broadcast_strides(b.shape, bb.out, bb.sb);
}

template <typename Fn>
Status binary_forward_impl(TensorView a, TensorView b, MutableTensorView y,
                           Fn fn) {
    BroadcastBinary bb;
    Status s = prepare_binary_forward(a, b, y, bb);
    if (s != Status::Ok) return s;
    const std::size_t n = bb.out.numel();
    if (n == 0) return Status::Ok;
    const bool same_a = a.shape == bb.out;
    const bool same_b = b.shape == bb.out;
    for (std::size_t i = 0; i < n; ++i) {
        const std::size_t ia =
            same_a ? i : broadcast_offset(i, bb.out, bb.sa);
        const std::size_t ib =
            same_b ? i : broadcast_offset(i, bb.out, bb.sb);
        y.data[i] = fn(a.data[ia], b.data[ib]);
    }
    return Status::Ok;
}

Status binary_backward_impl(BwdKind kind, const Shape& a_shape,
                            const float* a_data, const Shape& b_shape,
                            const float* b_data, TensorView grad_out,
                            MutableTensorView grad_a, MutableTensorView grad_b) {
    Status s = validate_view(grad_out);
    if (s != Status::Ok) return s;
    s = validate_view(grad_a);
    if (s != Status::Ok) return s;
    s = validate_view(grad_b);
    if (s != Status::Ok) return s;
    if (grad_a.shape != a_shape || grad_b.shape != b_shape) {
        return Status::ShapeMismatch;
    }
    Shape out;
    s = broadcast_shapes(a_shape, b_shape, out);
    if (s != Status::Ok) return s;
    if (grad_out.shape != out) return Status::ShapeMismatch;
    const std::size_t n = out.numel();
    if (n == 0) return Status::Ok;
    std::array<std::size_t, static_cast<std::size_t>(Shape::kMaxRank)> sa{};
    std::array<std::size_t, static_cast<std::size_t>(Shape::kMaxRank)> sb{};
    s = broadcast_strides(a_shape, out, sa);
    if (s != Status::Ok) return s;
    s = broadcast_strides(b_shape, out, sb);
    if (s != Status::Ok) return s;

    const bool same_a = a_shape == out;
    const bool same_b = b_shape == out;
    if (same_a && same_b) {
        for (std::size_t i = 0; i < n; ++i) {
            const float g = grad_out.data[i];
            const float av = (a_data != nullptr) ? a_data[i] : 0.0f;
            const float bv = (b_data != nullptr) ? b_data[i] : 0.0f;
            float da = 0.0f;
            float db = 0.0f;
            switch (kind) {
                case BwdKind::Add:
                    da = g;
                    db = g;
                    break;
                case BwdKind::Sub:
                    da = g;
                    db = -g;
                    break;
                case BwdKind::Mul:
                    da = g * bv;
                    db = g * av;
                    break;
                case BwdKind::Div:
                    if (b_data != nullptr) {
                        da = g / bv;
                        db = static_cast<float>(
                            -static_cast<double>(g) *
                            static_cast<double>(av) /
                            static_cast<double>(bv) /
                            static_cast<double>(bv));
                    }
                    break;
            }
            grad_a.data[i] = da;
            grad_b.data[i] = db;
        }
        return Status::Ok;
    }

    std::vector<double> da;
    std::vector<double> db;
    if (!same_a) da.assign(a_shape.numel(), 0.0);
    if (!same_b) db.assign(b_shape.numel(), 0.0);
    for (std::size_t i = 0; i < n; ++i) {
        const std::size_t ia = same_a ? i : broadcast_offset(i, out, sa);
        const std::size_t ib = same_b ? i : broadcast_offset(i, out, sb);
        const float g = grad_out.data[i];
        const float av = (a_data != nullptr) ? a_data[ia] : 0.0f;
        const float bv = (b_data != nullptr) ? b_data[ib] : 0.0f;
        double va = 0.0;
        double vb = 0.0;
        switch (kind) {
            case BwdKind::Add:
                va = static_cast<double>(g);
                vb = static_cast<double>(g);
                break;
            case BwdKind::Sub:
                va = static_cast<double>(g);
                vb = -static_cast<double>(g);
                break;
            case BwdKind::Mul:
                va = static_cast<double>(g) * static_cast<double>(bv);
                vb = static_cast<double>(g) * static_cast<double>(av);
                break;
            case BwdKind::Div:
                if (b_data != nullptr) {
                    va = static_cast<double>(g) / static_cast<double>(bv);
                    vb = -static_cast<double>(g) *
                         static_cast<double>(av) /
                         static_cast<double>(bv) /
                         static_cast<double>(bv);
                }
                break;
        }
        if (same_a) {
            grad_a.data[ia] = static_cast<float>(va);
        } else {
            da[ia] += va;
        }
        if (same_b) {
            grad_b.data[ib] = static_cast<float>(vb);
        } else {
            db[ib] += vb;
        }
    }
    if (!same_a) {
        for (std::size_t i = 0; i < da.size(); ++i) {
            grad_a.data[i] = static_cast<float>(da[i]);
        }
    }
    if (!same_b) {
        for (std::size_t i = 0; i < db.size(); ++i) {
            grad_b.data[i] = static_cast<float>(db[i]);
        }
    }
    return Status::Ok;
}

template <typename Fn>
Status unary_forward_impl(TensorView x, MutableTensorView y, Fn fn) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    s = validate_view(y);
    if (s != Status::Ok) return s;
    if (x.shape != y.shape) return Status::ShapeMismatch;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) {
        const float v = x.data[i];
        y.data[i] = fn(v);
    }
    return Status::Ok;
}

}  // namespace

Status add_forward(TensorView a, TensorView b, MutableTensorView y) {
    return binary_forward_impl(a, b, y, [](float x, float z) { return x + z; });
}

Status sub_forward(TensorView a, TensorView b, MutableTensorView y) {
    return binary_forward_impl(a, b, y, [](float x, float z) { return x - z; });
}

Status mul_forward(TensorView a, TensorView b, MutableTensorView y) {
    return binary_forward_impl(a, b, y, [](float x, float z) { return x * z; });
}

Status div_forward(TensorView a, TensorView b, MutableTensorView y) {
    return binary_forward_impl(a, b, y, [](float x, float z) { return x / z; });
}

Status add_backward(TensorView grad_out, MutableTensorView grad_a,
                    MutableTensorView grad_b) {
    return binary_backward_impl(BwdKind::Add, grad_a.shape, nullptr,
                                grad_b.shape, nullptr, grad_out, grad_a, grad_b);
}

Status sub_backward(TensorView grad_out, MutableTensorView grad_a,
                    MutableTensorView grad_b) {
    return binary_backward_impl(BwdKind::Sub, grad_a.shape, nullptr,
                                grad_b.shape, nullptr, grad_out, grad_a, grad_b);
}

Status mul_backward(TensorView a, TensorView b, TensorView grad_out,
                    MutableTensorView grad_a, MutableTensorView grad_b) {
    Status s = validate_view(a);
    if (s != Status::Ok) return s;
    s = validate_view(b);
    if (s != Status::Ok) return s;
    if (grad_a.shape != a.shape || grad_b.shape != b.shape) {
        return Status::ShapeMismatch;
    }
    return binary_backward_impl(BwdKind::Mul, a.shape, a.data, b.shape, b.data,
                                grad_out, grad_a, grad_b);
}

Status div_backward(TensorView a, TensorView b, TensorView grad_out,
                    MutableTensorView grad_a, MutableTensorView grad_b) {
    Status s = validate_view(a);
    if (s != Status::Ok) return s;
    s = validate_view(b);
    if (s != Status::Ok) return s;
    if (grad_a.shape != a.shape || grad_b.shape != b.shape) {
        return Status::ShapeMismatch;
    }
    return binary_backward_impl(BwdKind::Div, a.shape, a.data, b.shape, b.data,
                                grad_out, grad_a, grad_b);
}

Status add_inplace(MutableTensorView a, TensorView b) {
    Status s = validate_view(a);
    if (s != Status::Ok) return s;
    s = validate_view(b);
    if (s != Status::Ok) return s;
    std::array<std::size_t, static_cast<std::size_t>(Shape::kMaxRank)> sb{};
    s = broadcast_strides(b.shape, a.shape, sb);
    if (s != Status::Ok) return s;
    const std::size_t n = a.numel();
    const bool same = (a.shape == b.shape);
    for (std::size_t i = 0; i < n; ++i) {
        const std::size_t ib = same ? i : broadcast_offset(i, a.shape, sb);
        const float av = a.data[i];
        const float bv = b.data[ib];
        a.data[i] = av + bv;
    }
    return Status::Ok;
}

Status sub_inplace(MutableTensorView a, TensorView b) {
    Status s = validate_view(a);
    if (s != Status::Ok) return s;
    s = validate_view(b);
    if (s != Status::Ok) return s;
    std::array<std::size_t, static_cast<std::size_t>(Shape::kMaxRank)> sb{};
    s = broadcast_strides(b.shape, a.shape, sb);
    if (s != Status::Ok) return s;
    const std::size_t n = a.numel();
    const bool same = (a.shape == b.shape);
    for (std::size_t i = 0; i < n; ++i) {
        const std::size_t ib = same ? i : broadcast_offset(i, a.shape, sb);
        const float av = a.data[i];
        const float bv = b.data[ib];
        a.data[i] = av - bv;
    }
    return Status::Ok;
}

Status mul_inplace(MutableTensorView a, TensorView b) {
    Status s = validate_view(a);
    if (s != Status::Ok) return s;
    s = validate_view(b);
    if (s != Status::Ok) return s;
    std::array<std::size_t, static_cast<std::size_t>(Shape::kMaxRank)> sb{};
    s = broadcast_strides(b.shape, a.shape, sb);
    if (s != Status::Ok) return s;
    const std::size_t n = a.numel();
    const bool same = (a.shape == b.shape);
    for (std::size_t i = 0; i < n; ++i) {
        const std::size_t ib = same ? i : broadcast_offset(i, a.shape, sb);
        const float av = a.data[i];
        const float bv = b.data[ib];
        a.data[i] = av * bv;
    }
    return Status::Ok;
}

Status div_inplace(MutableTensorView a, TensorView b) {
    Status s = validate_view(a);
    if (s != Status::Ok) return s;
    s = validate_view(b);
    if (s != Status::Ok) return s;
    std::array<std::size_t, static_cast<std::size_t>(Shape::kMaxRank)> sb{};
    s = broadcast_strides(b.shape, a.shape, sb);
    if (s != Status::Ok) return s;
    const std::size_t n = a.numel();
    const bool same = (a.shape == b.shape);
    for (std::size_t i = 0; i < n; ++i) {
        const std::size_t ib = same ? i : broadcast_offset(i, a.shape, sb);
        const float av = a.data[i];
        const float bv = b.data[ib];
        a.data[i] = av / bv;
    }
    return Status::Ok;
}

Status neg_forward(TensorView x, MutableTensorView y) {
    return unary_forward_impl(x, y, [](float v) { return -v; });
}

Status neg_backward(TensorView grad_out, MutableTensorView grad_x) {
    return unary_forward_impl(grad_out, grad_x, [](float v) { return -v; });
}

Status neg_inplace(MutableTensorView x) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) x.data[i] = -x.data[i];
    return Status::Ok;
}

Status scale_forward(TensorView x, MutableTensorView y, float alpha) {
    return unary_forward_impl(x, y, [alpha](float v) { return v * alpha; });
}

Status scale_backward(TensorView grad_out, MutableTensorView grad_x,
                      float alpha) {
    return unary_forward_impl(grad_out, grad_x,
                              [alpha](float v) { return v * alpha; });
}

Status scale_inplace(MutableTensorView x, float alpha) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    const std::size_t n = x.numel();
    for (std::size_t i = 0; i < n; ++i) x.data[i] *= alpha;
    return Status::Ok;
}

Status add_bias_forward(TensorView x, TensorView bias, MutableTensorView y) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    s = validate_view(bias);
    if (s != Status::Ok) return s;
    s = validate_view(y);
    if (s != Status::Ok) return s;
    if (x.shape != y.shape) return Status::ShapeMismatch;
    if (x.rank() < 1) return Status::InvalidArgument;
    const std::size_t D = x.shape.dims[static_cast<std::size_t>(x.rank() - 1)];
    if (bias.numel() != D) return Status::ShapeMismatch;
    if (x.numel() == 0) return Status::Ok;
    for (std::size_t i = 0; i < x.numel(); ++i) {
        y.data[i] = x.data[i] + bias.data[i % D];
    }
    return Status::Ok;
}

Status add_bias_backward(TensorView grad_out, MutableTensorView grad_x,
                         MutableTensorView grad_bias) {
    Status s = validate_view(grad_out);
    if (s != Status::Ok) return s;
    s = validate_view(grad_x);
    if (s != Status::Ok) return s;
    s = validate_view(grad_bias);
    if (s != Status::Ok) return s;
    if (grad_out.shape != grad_x.shape) return Status::ShapeMismatch;
    if (grad_out.rank() < 1) return Status::InvalidArgument;
    const std::size_t D =
        grad_out.shape.dims[static_cast<std::size_t>(grad_out.rank() - 1)];
    if (grad_bias.numel() != D) return Status::ShapeMismatch;
    if (grad_out.numel() == 0) return Status::Ok;
    std::vector<double> acc(D, 0.0);
    for (std::size_t i = 0; i < grad_out.numel(); ++i) {
        const float g = grad_out.data[i];
        grad_x.data[i] = g;
        acc[i % D] += static_cast<double>(g);
    }
    for (std::size_t d = 0; d < D; ++d) {
        grad_bias.data[d] = static_cast<float>(acc[d]);
    }
    return Status::Ok;
}

Status add_bias_inplace(MutableTensorView x, TensorView bias) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    s = validate_view(bias);
    if (s != Status::Ok) return s;
    if (x.rank() < 1) return Status::InvalidArgument;
    const std::size_t D = x.shape.dims[static_cast<std::size_t>(x.rank() - 1)];
    if (bias.numel() != D) return Status::ShapeMismatch;
    if (x.numel() == 0) return Status::Ok;
    for (std::size_t i = 0; i < x.numel(); ++i) {
        x.data[i] = x.data[i] + bias.data[i % D];
    }
    return Status::Ok;
}

Status clamp_forward(TensorView x, MutableTensorView y,
                     float min_val, float max_val) {
    if (std::isnan(min_val) || std::isnan(max_val) || min_val > max_val) {
        return Status::InvalidArgument;
    }
    return unary_forward_impl(x, y, [min_val, max_val](float v) {
        if (v < min_val) v = min_val;
        if (v > max_val) v = max_val;
        return v;
    });
}

Status clamp_backward(TensorView x, TensorView grad_out,
                      MutableTensorView grad_x,
                      float min_val, float max_val) {
    if (std::isnan(min_val) || std::isnan(max_val) || min_val > max_val) {
        return Status::InvalidArgument;
    }
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    s = validate_view(grad_out);
    if (s != Status::Ok) return s;
    s = validate_view(grad_x);
    if (s != Status::Ok) return s;
    if (x.shape != grad_out.shape || x.shape != grad_x.shape) {
        return Status::ShapeMismatch;
    }
    for (std::size_t i = 0; i < x.numel(); ++i) {
        const float xv = x.data[i];
        const float g = grad_out.data[i];
        const bool inside = (xv >= min_val && xv <= max_val);
        grad_x.data[i] = inside ? g : 0.0f;
    }
    return Status::Ok;
}

Status clamp_inplace(MutableTensorView x, float min_val, float max_val) {
    if (std::isnan(min_val) || std::isnan(max_val) || min_val > max_val) {
        return Status::InvalidArgument;
    }
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    for (std::size_t i = 0; i < x.numel(); ++i) {
        float v = x.data[i];
        if (v < min_val) v = min_val;
        if (v > max_val) v = max_val;
        x.data[i] = v;
    }
    return Status::Ok;
}

uint32_t float_to_bits(float x) {
    uint32_t bits = 0;
    std::memcpy(&bits, &x, sizeof(bits));
    return bits;
}

float bits_to_float(uint32_t bits) {
    float x = 0.0f;
    std::memcpy(&x, &bits, sizeof(x));
    return x;
}

uint16_t float_to_fp16(float x) {
    const uint32_t bits = float_to_bits(x);
    const uint16_t sign = static_cast<uint16_t>((bits >> 16) & 0x8000u);
    const uint32_t exp = (bits >> 23) & 0xFFu;
    const uint32_t mant = bits & 0x7FFFFFu;

    if (exp == 0xFFu) {
        if (mant != 0u) {
            // Preserve NaN payload (high mantissa bits), ensure quiet NaN.
            return static_cast<uint16_t>(sign | 0x7E00u | (mant >> 13));
        }
        return static_cast<uint16_t>(sign | 0x7C00u);
    }

    const int32_t new_exp = static_cast<int32_t>(exp) - 127 + 15;
    if (new_exp >= 31) {
        return static_cast<uint16_t>(sign | 0x7C00u);
    }
    if (new_exp <= 0) {
        if (new_exp < -10) {
            return sign;  // underflow to signed zero
        }
        const uint32_t m = mant | 0x800000u;
        const uint32_t shift = static_cast<uint32_t>(14 - new_exp);
        uint32_t half = m >> shift;
        const uint32_t rem_mask = (1u << shift) - 1u;
        const uint32_t rem = m & rem_mask;
        const uint32_t round_bit = 1u << (shift - 1u);
        if (rem > round_bit || (rem == round_bit && (half & 1u) != 0u)) {
            ++half;
        }
        return static_cast<uint16_t>(sign | half);
    }

    uint32_t half_exp = static_cast<uint32_t>(new_exp) << 10;
    uint32_t half_mant = mant >> 13;
    const uint32_t rem = mant & 0x1FFFu;
    if (rem > 0x1000u || (rem == 0x1000u && (half_mant & 1u) != 0u)) {
        ++half_mant;
        if (half_mant == 0x400u) {
            half_mant = 0;
            half_exp += 0x400u;
            if (half_exp >= 0x7C00u) {
                return static_cast<uint16_t>(sign | 0x7C00u);
            }
        }
    }
    return static_cast<uint16_t>(sign | half_exp | half_mant);
}

float fp16_to_float(uint16_t h) {
    const uint32_t sign = static_cast<uint32_t>(h & 0x8000u) << 16;
    const uint32_t exp = (h >> 10) & 0x1Fu;
    const uint32_t mant = h & 0x3FFu;
    uint32_t bits = 0;
    if (exp == 0u) {
        if (mant == 0u) {
            bits = sign;
        } else {
            uint32_t m = mant;
            int32_t e = -14;
            while ((m & 0x400u) == 0u) {
                m <<= 1;
                --e;
            }
            m &= 0x3FFu;
            bits = sign | (static_cast<uint32_t>(e + 127) << 23) |
                   (m << 13);
        }
    } else if (exp == 0x1Fu) {
        bits = sign | 0x7F800000u | (mant << 13);
    } else {
        bits = sign | ((exp + 127u - 15u) << 23) | (mant << 13);
    }
    return bits_to_float(bits);
}

int32_t float_to_int32(float x) {
    if (std::isnan(x)) return 0;
    constexpr float kMin = -2147483648.0f;
    constexpr float kUpper = 2147483648.0f;  // 2^31, first f32 above INT32_MAX
    if (x <= kMin) return std::numeric_limits<int32_t>::min();
    if (x >= kUpper) return std::numeric_limits<int32_t>::max();
    return static_cast<int32_t>(x);
}

Status cast_f32_to_f16(TensorView x, uint16_t* out) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    if (x.numel() > 0 && out == nullptr) return Status::InvalidArgument;
    for (std::size_t i = 0; i < x.numel(); ++i) {
        out[i] = float_to_fp16(x.data[i]);
    }
    return Status::Ok;
}

Status cast_f16_to_f32(const uint16_t* in, MutableTensorView y) {
    Status s = validate_view(y);
    if (s != Status::Ok) return s;
    if (y.numel() > 0 && in == nullptr) return Status::InvalidArgument;
    for (std::size_t i = 0; i < y.numel(); ++i) {
        y.data[i] = fp16_to_float(in[i]);
    }
    return Status::Ok;
}

Status cast_f32_to_i32(TensorView x, int32_t* out) {
    Status s = validate_view(x);
    if (s != Status::Ok) return s;
    if (x.numel() > 0 && out == nullptr) return Status::InvalidArgument;
    for (std::size_t i = 0; i < x.numel(); ++i) {
        out[i] = float_to_int32(x.data[i]);
    }
    return Status::Ok;
}

Status cast_i32_to_f32(const int32_t* in, MutableTensorView y) {
    Status s = validate_view(y);
    if (s != Status::Ok) return s;
    if (y.numel() > 0 && in == nullptr) return Status::InvalidArgument;
    for (std::size_t i = 0; i < y.numel(); ++i) {
        y.data[i] = static_cast<float>(in[i]);
    }
    return Status::Ok;
}

}  // namespace ops
}  // namespace qwan
