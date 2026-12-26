// SPDX-License-Identifier: MIT
//
// QWAN qbin v3 dtype / quantization helpers shared by A25 section codecs.
//
// Implements the packed dtype byte-size formulas and quantization layout rules
// from docs/spec/qbin-v3.md sections 11.3 and 11.4. The helpers are pure
// validation / sizing utilities; dequantization math is left to kernels.

#ifndef QWAN_QBIN_V3_PAYLOAD_HPP
#define QWAN_QBIN_V3_PAYLOAD_HPP

#include "wire.hpp"

#include <cmath>
#include <cstdint>
#include <string>

namespace qbin {
namespace v3 {

inline float half_to_float(uint16_t h) noexcept {
  const uint32_t sign = (static_cast<uint32_t>(h & 0x8000u)) << 16;
  uint32_t exp = (h >> 10) & 0x1Fu;
  uint32_t mant = h & 0x03FFu;
  uint32_t bits = 0;
  if (exp == 0) {
    if (mant == 0) {
      bits = sign;
    } else {
      exp = 1;
      while ((mant & 0x0400u) == 0) {
        mant <<= 1;
        --exp;
      }
      mant &= 0x03FFu;
      const uint32_t fexp = exp + (127 - 15);
      bits = sign | (fexp << 23) | (mant << 13);
    }
  } else if (exp == 31) {
    bits = sign | 0x7F800000u | (mant << 13);
  } else {
    const uint32_t fexp = exp + (127 - 15);
    bits = sign | (fexp << 23) | (mant << 13);
  }
  float f = 0.0f;
  std::memcpy(&f, &bits, sizeof(f));
  return f;
}

inline uint16_t float_to_half(float value) noexcept {
  uint32_t bits = 0;
  std::memcpy(&bits, &value, sizeof(bits));
  const uint16_t sign = static_cast<uint16_t>((bits >> 16) & 0x8000u);
  const uint32_t exp = (bits >> 23) & 0xFFu;
  uint32_t mant = bits & 0x007FFFFFu;
  if (exp == 0xFFu) {
    if (mant == 0) return static_cast<uint16_t>(sign | 0x7C00u);
    mant >>= 13;
    return static_cast<uint16_t>(sign | 0x7C00u | (mant ? mant : 1u));
  }
  if (exp == 0) return sign;
  const int new_exp = static_cast<int>(exp) - 127 + 15;
  if (new_exp >= 31) return static_cast<uint16_t>(sign | 0x7C00u);
  if (new_exp <= 0) {
    if (new_exp < -10) return sign;
    mant |= 0x00800000u;
    const uint32_t shift = static_cast<uint32_t>(14 - new_exp);
    uint32_t half_mant = mant >> shift;
    const uint32_t round_bit = 1u << (shift - 1u);
    if ((mant & round_bit) != 0 &&
        ((mant & (round_bit - 1u)) != 0 || (half_mant & 1u) != 0)) {
      ++half_mant;
    }
    return static_cast<uint16_t>(sign | half_mant);
  }
  uint32_t half_exp = static_cast<uint32_t>(new_exp);
  uint32_t half_mant = mant >> 13;
  const uint32_t rem = mant & 0x1FFFu;
  if (rem > 0x1000u || (rem == 0x1000u && (half_mant & 1u) != 0)) {
    ++half_mant;
    if (half_mant == 0x0400u) {
      half_mant = 0;
      ++half_exp;
      if (half_exp >= 31) return static_cast<uint16_t>(sign | 0x7C00u);
    }
  }
  return static_cast<uint16_t>(sign | (half_exp << 10) | half_mant);
}

inline float bf16_to_float(uint16_t bits) noexcept {
  const uint32_t wide = static_cast<uint32_t>(bits) << 16;
  float f = 0.0f;
  std::memcpy(&f, &wide, sizeof(f));
  return f;
}

inline uint16_t float_to_bf16(float value) noexcept {
  uint32_t bits = 0;
  std::memcpy(&bits, &value, sizeof(bits));
  if ((bits & 0x7FFFFFFFu) > 0x7F800000u) {
    return static_cast<uint16_t>((bits >> 16) | 0x0040u);
  }
  const uint32_t lsb = (bits >> 16) & 1u;
  bits += 0x7FFFu + lsb;
  return static_cast<uint16_t>(bits >> 16);
}

inline bool finite_f32(float v) noexcept {
  return std::isfinite(v) != 0;
}
inline bool finite_f64(double v) noexcept {
  return std::isfinite(v) != 0;
}

// Product of dims[0..rank-1] with overflow and 2^48 element limit checks.
bool product_dims(uint8_t rank, const uint64_t dims[8], uint64_t& out_elems) noexcept;

struct TensorShapeInfo {
  uint8_t rank = 0;
  uint64_t dims[8] = {0, 0, 0, 0, 0, 0, 0, 0};
  uint16_t dtype = 0;
  uint8_t quant_scheme = 0;
  uint8_t quant_axis = 0;
  uint32_t quant_group_size = 0;
  uint8_t scale_format = 0;
  uint8_t zero_format = 0;
  uint16_t codec_flags = 0;
};

struct QuantLayout {
  uint64_t elems = 0;
  uint64_t data_bytes = 0;
  uint64_t scale_count = 0;
  uint64_t zero_count = 0;
  uint32_t scale_width = 0;
  uint32_t zero_width = 0;
  bool has_scales = false;
  bool has_zero_points = false;
};

// Validates shape/dtype/quant metadata and computes exact data/scale/zero
// region byte counts. `error_code` is the caller's stable error prefix (for
// example "bad_adapter" or "bad_fast_weight").
bool compute_tensor_layout(const TensorShapeInfo& shape, QuantLayout& out,
                           std::string* error = nullptr,
                           const char* error_code = "bad_quant");

// Validates scale/zero-point bytes against `shape`. The byte views must match
// the exact expected sizes (empty when the region is absent).
bool validate_quant_payload(const TensorShapeInfo& shape, ByteView scales,
                            ByteView zero_points, std::string* error = nullptr,
                            const char* error_code = "bad_quant");

// Content-only validators used when a codec stores multiple regions packed in
// one descriptor-sized scales/zp field.
bool validate_scales(ByteView scales, uint8_t scale_format, uint64_t count,
                     std::string* error = nullptr,
                     const char* error_code = "bad_quant");
bool validate_zero_points(ByteView zero_points, uint8_t zero_format,
                          uint64_t count, uint16_t storage_dtype,
                          std::string* error = nullptr,
                          const char* error_code = "bad_quant");

// Signed element range of an integer storage dtype; returns false for
// non-integer / invalid dtypes.
bool integer_dtype_range(uint16_t dtype, int64_t& qmin, int64_t& qmax) noexcept;

}  // namespace v3
}  // namespace qbin

#endif  // QWAN_QBIN_V3_PAYLOAD_HPP
