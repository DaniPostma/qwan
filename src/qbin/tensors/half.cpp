#include "half.hpp"

#include <cstring>

namespace qbin::tensors {
namespace {

inline uint32_t float_bits(float value) noexcept {
    uint32_t bits = 0;
    std::memcpy(&bits, &value, sizeof(bits));
    return bits;
}

inline float bits_float(uint32_t bits) noexcept {
    float value = 0.0f;
    std::memcpy(&value, &bits, sizeof(value));
    return value;
}

}  // namespace

uint16_t f32_bits_to_f16_bits(uint32_t x) noexcept {
    const uint32_t sign = (x >> 16) & 0x8000u;
    const uint32_t abs = x & 0x7FFFFFFFu;
    const uint32_t exp = abs >> 23;
    const uint32_t mant = abs & 0x7FFFFFu;

    // Inf / NaN.
    if (exp == 0xFFu) {
        if (mant == 0) return static_cast<uint16_t>(sign | 0x7C00u);  // infinity
        uint32_t payload = mant >> 13;
        if (payload == 0) payload = 0x0200u;  // keep NaN nonzero
        payload |= 0x0200u;                   // quiet NaN
        return static_cast<uint16_t>(sign | 0x7C00u | (payload & 0x3FFu));
    }

    // Normalize f32 zero/subnormals into an integer significand and an
    // effective unbiased exponent (value = sig * 2^(eff_exp - 23)).
    uint32_t sig = mant;
    int32_t eff_exp = static_cast<int32_t>(exp) - 127;
    if (exp == 0) {
        eff_exp = -126;
    } else {
        sig |= 0x800000u;
    }

    // Binary16 normal range: unbiased exponent in [-14, 15].
    if (eff_exp >= -14) {
        if (eff_exp > 15) {
            return static_cast<uint16_t>(sign | 0x7C00u);  // overflow
        }
        int32_t half_exp = eff_exp + 15;  // 1..30
        uint32_t half_mant = sig >> 13;
        const uint32_t rem = sig & 0x1FFFu;
        if (rem > 0x1000u || (rem == 0x1000u && (half_mant & 1u))) {
            ++half_mant;
            if (half_mant == 0x400u) {
                half_mant = 0;
                ++half_exp;
            }
        }
        if (half_exp >= 31) {
            return static_cast<uint16_t>(sign | 0x7C00u);  // rounded overflow
        }
        return static_cast<uint16_t>(sign | (static_cast<uint32_t>(half_exp) << 10) |
                                     half_mant);
    }

    // Binary16 subnormal range (eff_exp < -14). Value in units of 2^-24:
    // sig * 2^(eff_exp + 1). Shift right with round-to-nearest-even.
    const int32_t shift = -eff_exp - 1;  // >= 14
    if (shift >= 25) {
        // Below half of the smallest subnormal (or exactly lower).
        return static_cast<uint16_t>(sign);
    }
    const uint64_t v = static_cast<uint64_t>(sig);
    const uint64_t q = v >> shift;
    if (shift == 0) {
        return static_cast<uint16_t>(sign | (q & 0x3FFu));
    }
    const uint64_t rem_mask = (1ULL << shift) - 1ULL;
    const uint64_t rem = v & rem_mask;
    const uint64_t half = 1ULL << (shift - 1);
    uint64_t rounded = q;
    if (rem > half || (rem == half && (q & 1ULL))) {
        ++rounded;
    }
    if (rounded >= 0x400ULL) {
        // Rounded up to the smallest normal.
        return static_cast<uint16_t>(sign | 0x0400u);
    }
    return static_cast<uint16_t>(sign | rounded);
}

uint32_t f16_bits_to_f32_bits(uint16_t h) noexcept {
    const uint32_t sign = (static_cast<uint32_t>(h) & 0x8000u) << 16;
    const uint32_t exp = (static_cast<uint32_t>(h) >> 10) & 0x1Fu;
    uint32_t mant = static_cast<uint32_t>(h) & 0x3FFu;

    if (exp == 0) {
        if (mant == 0) return sign;  // signed zero
        // Normalize subnormal: value = mant * 2^-24.
        int32_t e = -14;
        while ((mant & 0x400u) == 0) {
            mant <<= 1;
            --e;
        }
        mant &= 0x3FFu;
        const uint32_t f_exp = static_cast<uint32_t>(e + 127);
        return sign | (f_exp << 23) | (mant << 13);
    }
    if (exp == 31) {
        // Inf or NaN (payload preserved in high mantissa bits).
        return sign | 0x7F800000u | (mant << 13);
    }
    const uint32_t f_exp = exp - 15u + 127u;
    return sign | (f_exp << 23) | (mant << 13);
}

uint16_t float_to_f16_bits(float value) noexcept {
    return f32_bits_to_f16_bits(float_bits(value));
}

float f16_bits_to_float(uint16_t bits) noexcept {
    return bits_float(f16_bits_to_f32_bits(bits));
}

void f32_array_to_f16_bits(const float* src, uint16_t* dst, size_t count) noexcept {
    if (!src || !dst) return;
    for (size_t i = 0; i < count; ++i) {
        dst[i] = float_to_f16_bits(src[i]);
    }
}

void f16_bits_array_to_f32(const uint16_t* src, float* dst, size_t count) noexcept {
    if (!src || !dst) return;
    for (size_t i = 0; i < count; ++i) {
        dst[i] = f16_bits_to_float(src[i]);
    }
}

}  // namespace qbin::tensors
