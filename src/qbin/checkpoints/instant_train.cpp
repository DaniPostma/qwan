// SPDX-License-Identifier: MIT
//
// QWAN qbin v3 instant-training operations (Run 3 A25).

#include "instant_train.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <utility>

namespace qbin {
namespace v3 {

namespace {

bool fail(std::string* error, const char* code, const std::string& msg) {
  return set_error(error, code, msg);
}

bool dtype_int_bounds(uint16_t dtype_code, long double& lo,
                      long double& hi) {
  switch (dtype_code) {
    case dtype::kI2: lo = -2; hi = 1; return true;
    case dtype::kI3: lo = -4; hi = 3; return true;
    case dtype::kI4: lo = -8; hi = 7; return true;
    case dtype::kI8: lo = -128; hi = 127; return true;
    case dtype::kI16: lo = -32768; hi = 32767; return true;
    case dtype::kI32: lo = -2147483648.0L; hi = 2147483647.0L; return true;
    case dtype::kI64:
      lo = -9223372036854775808.0L;
      hi = 9223372036854775807.0L;
      return true;
    case dtype::kU2: lo = 0; hi = 3; return true;
    case dtype::kU3: lo = 0; hi = 7; return true;
    case dtype::kU4: lo = 0; hi = 15; return true;
    case dtype::kU8: lo = 0; hi = 255; return true;
    case dtype::kU16: lo = 0; hi = 65535; return true;
    case dtype::kU32: lo = 0; hi = 4294967295.0L; return true;
    case dtype::kU64:
      lo = 0;
      hi = 18446744073709551615.0L;
      return true;
    default:
      return false;
  }
}

long double round_half_even(long double v) {
  return std::nearbyintl(v);
}

float decode_f8_e4m3(uint8_t b) {
  const bool neg = (b & 0x80u) != 0;
  const uint32_t exp = (b >> 3) & 0x0Fu;
  const uint32_t mant = b & 0x07u;
  if (exp == 15 && mant == 7) {
    return std::numeric_limits<float>::quiet_NaN();
  }
  double value = 0.0;
  if (exp == 0) {
    value = static_cast<double>(mant) * std::ldexp(1.0, -9);
  } else {
    value = (1.0 + static_cast<double>(mant) / 8.0) *
            std::ldexp(1.0, static_cast<int>(exp) - 7);
  }
  return static_cast<float>(neg ? -value : value);
}

uint8_t encode_f8_e4m3(float value) {
  const bool neg = std::signbit(value);
  const uint8_t sign = neg ? 0x80u : 0;
  if (std::isnan(value)) return static_cast<uint8_t>(sign | 0x7Fu);
  if (std::isinf(value)) return static_cast<uint8_t>(sign | 0x7Fu);
  const double a = std::fabs(static_cast<double>(value));
  if (a == 0.0) return sign;
  int e = 0;
  const double m = std::frexp(a, &e);
  int field = e + 6;  // unbiased exponent e-1, bias 7
  if (field <= 0) {
    double mant_real = std::nearbyint(a * 512.0);
    if (mant_real >= 8.0) {
      field = 1;
      return static_cast<uint8_t>(sign | static_cast<uint8_t>(field << 3));
    }
    return static_cast<uint8_t>(sign | static_cast<uint8_t>(mant_real));
  }
  double mant_real = std::nearbyint((m * 2.0 - 1.0) * 8.0);
  if (mant_real >= 8.0) {
    mant_real = 0.0;
    ++field;
  }
  if (field > 15 || (field == 15 && mant_real > 6.0)) {
    // Saturate to maximum finite E4M3 value (0x7E).
    return static_cast<uint8_t>(sign | 0x7Eu);
  }
  return static_cast<uint8_t>(sign |
                              static_cast<uint8_t>((field << 3) |
                                                   static_cast<int>(mant_real)));
}

float decode_f8_e5m2(uint8_t b) {
  const bool neg = (b & 0x80u) != 0;
  const uint32_t exp = (b >> 2) & 0x1Fu;
  const uint32_t mant = b & 0x03u;
  if (exp == 31) {
    if (mant == 0) {
      return neg ? -std::numeric_limits<float>::infinity()
                 : std::numeric_limits<float>::infinity();
    }
    return std::numeric_limits<float>::quiet_NaN();
  }
  double value = 0.0;
  if (exp == 0) {
    value = static_cast<double>(mant) * std::ldexp(1.0, -16);
  } else {
    value = (1.0 + static_cast<double>(mant) / 4.0) *
            std::ldexp(1.0, static_cast<int>(exp) - 15);
  }
  return static_cast<float>(neg ? -value : value);
}

uint8_t encode_f8_e5m2(float value) {
  const bool neg = std::signbit(value);
  const uint8_t sign = neg ? 0x80u : 0;
  if (std::isnan(value)) return static_cast<uint8_t>(sign | 0x7Fu);
  if (std::isinf(value)) return static_cast<uint8_t>(sign | 0x7Cu);
  const double a = std::fabs(static_cast<double>(value));
  if (a == 0.0) return sign;
  int e = 0;
  const double m = std::frexp(a, &e);
  int field = e + 14;  // unbiased e-1, bias 15
  if (field <= 0) {
    double mant_real = std::nearbyint(a * 65536.0);
    if (mant_real >= 4.0) {
      field = 1;
      return static_cast<uint8_t>(sign | static_cast<uint8_t>(field << 2));
    }
    return static_cast<uint8_t>(sign | static_cast<uint8_t>(mant_real));
  }
  double mant_real = std::nearbyint((m * 2.0 - 1.0) * 4.0);
  if (mant_real >= 4.0) {
    mant_real = 0.0;
    ++field;
  }
  if (field >= 31 || (field == 31 && mant_real != 0.0)) {
    return static_cast<uint8_t>(sign | 0x7Bu);  // max finite 0x7B
  }
  return static_cast<uint8_t>(sign |
                              static_cast<uint8_t>((field << 2) |
                                                   static_cast<int>(mant_real)));
}

bool raw_read(uint16_t dt, const uint8_t* base, uint64_t elems, uint64_t index,
              double& out) {
  if (base == nullptr || index >= elems) return false;
  switch (dt) {
    case dtype::kF32: {
      out = static_cast<double>(load_f32(base + index * 4));
      return true;
    }
    case dtype::kF16: {
      out = static_cast<double>(half_to_float(load_u16(base + index * 2)));
      return true;
    }
    case dtype::kI8: {
      out = static_cast<double>(static_cast<int8_t>(base[index]));
      return true;
    }
    case dtype::kI4:
    case dtype::kU4: {
      const uint8_t b = base[index / 2];
      const uint8_t code =
          static_cast<uint8_t>((index & 1u) ? (b >> 4) : (b & 0x0Fu));
      if (dt == dtype::kI4) {
        out = static_cast<double>((code & 0x08u) ? (code - 16) : code);
      } else {
        out = static_cast<double>(code);
      }
      return true;
    }
    case dtype::kI32: {
      out = static_cast<double>(static_cast<int32_t>(load_u32(base + index * 4)));
      return true;
    }
    case dtype::kU8: {
      out = static_cast<double>(base[index]);
      return true;
    }
    case dtype::kBF16: {
      out = static_cast<double>(bf16_to_float(load_u16(base + index * 2)));
      return true;
    }
    case dtype::kI16: {
      out = static_cast<double>(static_cast<int16_t>(load_u16(base + index * 2)));
      return true;
    }
    case dtype::kU16: {
      out = static_cast<double>(load_u16(base + index * 2));
      return true;
    }
    case dtype::kU32: {
      out = static_cast<double>(load_u32(base + index * 4));
      return true;
    }
    case dtype::kI64: {
      const uint64_t raw = load_u64(base + index * 8);
      int64_t v = 0;
      std::memcpy(&v, &raw, sizeof(v));
      out = static_cast<double>(v);
      return true;
    }
    case dtype::kU64: {
      out = static_cast<double>(load_u64(base + index * 8));
      return true;
    }
    case dtype::kF8E4M3: {
      out = static_cast<double>(decode_f8_e4m3(base[index]));
      return true;
    }
    case dtype::kF8E5M2: {
      out = static_cast<double>(decode_f8_e5m2(base[index]));
      return true;
    }
    case dtype::kI2:
    case dtype::kU2: {
      const uint8_t b = base[index / 4];
      const uint8_t code =
          static_cast<uint8_t>((b >> (2 * (index % 4))) & 0x03u);
      if (dt == dtype::kI2) {
        out = static_cast<double>((code & 0x02u) ? (code - 4) : code);
      } else {
        out = static_cast<double>(code);
      }
      return true;
    }
    case dtype::kI3:
    case dtype::kU3: {
      uint8_t code = 0;
      for (uint32_t k = 0; k < 3; ++k) {
        const uint64_t bit = index * 3 + k;
        const uint8_t bitval =
            static_cast<uint8_t>((base[bit / 8] >> (bit % 8)) & 1u);
        code = static_cast<uint8_t>(code | (bitval << k));
      }
      if (dt == dtype::kI3) {
        out = static_cast<double>((code & 0x04u) ? (code - 8) : code);
      } else {
        out = static_cast<double>(code);
      }
      return true;
    }
    default:
      return false;
  }
}

void clear_unused_tail_bits(uint16_t dt, uint8_t* base, uint64_t elems) {
  if (base == nullptr || elems == 0) return;
  switch (dt) {
    case dtype::kI4:
    case dtype::kU4:
      if ((elems & 1u) != 0) base[elems / 2] &= 0x0Fu;
      break;
    case dtype::kI2:
    case dtype::kU2: {
      const uint64_t rem = elems % 4;
      if (rem != 0) {
        const uint8_t mask =
            static_cast<uint8_t>((1u << (2u * rem)) - 1u);
        base[elems / 4] &= mask;
      }
      break;
    }
    case dtype::kI3:
    case dtype::kU3: {
      const uint64_t used_bits = elems * 3;
      const uint64_t rem = used_bits % 8;
      if (rem != 0) {
        const uint8_t mask = static_cast<uint8_t>((1u << rem) - 1u);
        base[used_bits / 8] &= mask;
      }
      break;
    }
    default:
      break;
  }
}

bool raw_write(uint16_t dt, uint8_t* base, uint64_t elems, uint64_t index,
               double value) {
  if (base == nullptr || index >= elems) return false;
  switch (dt) {
    case dtype::kF32:
      store_f32(base + index * 4, static_cast<float>(value));
      return true;
    case dtype::kF16:
      store_u16(base + index * 2, float_to_half(static_cast<float>(value)));
      return true;
    case dtype::kBF16:
      store_u16(base + index * 2, float_to_bf16(static_cast<float>(value)));
      return true;
    case dtype::kF8E4M3:
      base[index] = encode_f8_e4m3(static_cast<float>(value));
      return true;
    case dtype::kF8E5M2:
      base[index] = encode_f8_e5m2(static_cast<float>(value));
      return true;
    case dtype::kI8:
    case dtype::kI4:
    case dtype::kI2:
    case dtype::kI16:
    case dtype::kI32:
    case dtype::kI64:
    case dtype::kU8:
    case dtype::kU4:
    case dtype::kU2:
    case dtype::kU16:
    case dtype::kU32:
    case dtype::kU64:
    case dtype::kI3:
    case dtype::kU3: {
      if (!std::isfinite(value)) return false;
      long double lo = 0.0L;
      long double hi = 0.0L;
      if (!dtype_int_bounds(dt, lo, hi)) return false;
      long double v = static_cast<long double>(value);
      v = round_half_even(v);
      if (v < lo) v = lo;
      if (v > hi) v = hi;
      const long double i64_min = -std::ldexp(1.0L, 63);
      const long double i64_limit = std::ldexp(1.0L, 63);
      const long double u64_limit = std::ldexp(1.0L, 64);
      int64_t sval = 0;
      uint64_t uval = 0;
      if (v <= i64_min) {
        sval = std::numeric_limits<int64_t>::min();
        uval = 0;
      } else if (v >= i64_limit) {
        sval = std::numeric_limits<int64_t>::max();
        uval = (v >= u64_limit)
                   ? std::numeric_limits<uint64_t>::max()
                   : static_cast<uint64_t>(v);
      } else {
        sval = static_cast<int64_t>(v);
        uval = sval >= 0 ? static_cast<uint64_t>(sval) : 0;
      }
      switch (dt) {
        case dtype::kI8:
          base[index] = static_cast<uint8_t>(static_cast<int8_t>(sval));
          return true;
        case dtype::kI16:
          store_u16(base + index * 2,
                    static_cast<uint16_t>(static_cast<int16_t>(sval)));
          return true;
        case dtype::kI32:
          store_u32(base + index * 4,
                    static_cast<uint32_t>(static_cast<int32_t>(sval)));
          return true;
        case dtype::kI64: {
          uint64_t raw = 0;
          std::memcpy(&raw, &sval, sizeof(raw));
          store_u64(base + index * 8, raw);
          return true;
        }
        case dtype::kU8:
          base[index] = static_cast<uint8_t>(uval);
          return true;
        case dtype::kU16:
          store_u16(base + index * 2, static_cast<uint16_t>(uval));
          return true;
        case dtype::kU32:
          store_u32(base + index * 4, static_cast<uint32_t>(uval));
          return true;
        case dtype::kU64:
          store_u64(base + index * 8, uval);
          return true;
        case dtype::kI4:
        case dtype::kU4: {
          const uint8_t code =
              dt == dtype::kI4
                  ? static_cast<uint8_t>(sval & 0x0F)
                  : static_cast<uint8_t>(uval & 0x0F);
          uint8_t& b = base[index / 2];
          if ((index & 1u) != 0) {
            b = static_cast<uint8_t>((b & 0x0Fu) | (code << 4));
          } else {
            b = static_cast<uint8_t>((b & 0xF0u) | code);
          }
          if (index + 1 == elems) clear_unused_tail_bits(dt, base, elems);
          return true;
        }
        case dtype::kI2:
        case dtype::kU2: {
          const uint8_t code =
              dt == dtype::kI2
                  ? static_cast<uint8_t>(sval & 0x03)
                  : static_cast<uint8_t>(uval & 0x03);
          const uint32_t shift = static_cast<uint32_t>(2 * (index % 4));
          uint8_t& b = base[index / 4];
          b = static_cast<uint8_t>(
              (static_cast<uint32_t>(b) & ~(0x03u << shift)) |
              (static_cast<uint32_t>(code) << shift));
          if (index + 1 == elems) clear_unused_tail_bits(dt, base, elems);
          return true;
        }
        case dtype::kI3:
        case dtype::kU3: {
          const uint8_t code =
              dt == dtype::kI3
                  ? static_cast<uint8_t>(sval & 0x07)
                  : static_cast<uint8_t>(uval & 0x07);
          for (uint32_t k = 0; k < 3; ++k) {
            const uint64_t bit = index * 3 + k;
            uint8_t& byte = base[bit / 8];
            const uint8_t mask = static_cast<uint8_t>(1u << (bit % 8));
            if (((code >> k) & 1u) != 0) {
              byte = static_cast<uint8_t>(byte | mask);
            } else {
              byte = static_cast<uint8_t>(byte & ~mask);
            }
          }
          if (index + 1 == elems) clear_unused_tail_bits(dt, base, elems);
          return true;
        }
        default:
          return false;
      }
    }
    default:
      return false;
  }
}

bool validate_dense_tail(const DenseTensor& tensor) {
  if (tensor.data.empty()) return true;
  switch (tensor.dtype) {
    case dtype::kI4:
    case dtype::kU4:
      if ((tensor.elems & 1u) != 0 && (tensor.data.back() & 0xF0u) != 0) {
        return false;
      }
      return true;
    case dtype::kI2:
    case dtype::kU2: {
      const uint64_t rem = tensor.elems % 4;
      if (rem != 0) {
        const uint8_t mask = static_cast<uint8_t>(~((1u << (2u * rem)) - 1u));
        if ((tensor.data.back() & mask) != 0) return false;
      }
      return true;
    }
    case dtype::kI3:
    case dtype::kU3: {
      const uint64_t rem = (tensor.elems * 3) % 8;
      if (rem != 0) {
        const uint8_t mask = static_cast<uint8_t>(~((1u << rem) - 1u));
        if ((tensor.data.back() & mask) != 0) return false;
      }
      return true;
    }
    default:
      return true;
  }
}

bool find_tensor(std::vector<TensorSnapshot>& tensors, uint32_t tensor_id,
                 TensorSnapshot*& out) {
  for (TensorSnapshot& ts : tensors) {
    if (ts.tensor_id == tensor_id) {
      out = &ts;
      return true;
    }
  }
  out = nullptr;
  return false;
}

bool find_optimizer(std::vector<OptimizerSnapshot>& optimizers,
                    uint32_t optimizer_id, OptimizerSnapshot*& out) {
  for (OptimizerSnapshot& os : optimizers) {
    if (os.optimizer_id == optimizer_id) {
      out = &os;
      return true;
    }
  }
  out = nullptr;
  return false;
}

}  // namespace

bool dense_tensor_storage_size(uint16_t dt, uint64_t elems,
                               uint64_t& out_bytes) noexcept {
  return packed_dtype_bytes(dt, elems, out_bytes);
}

bool validate_dense_tensor(const DenseTensor& tensor, std::string* error) {
  if (!valid_dtype(tensor.dtype)) {
    return fail(error, "bad_training", "dense tensor has invalid dtype");
  }
  if (tensor.elems == 0) {
    return fail(error, "bad_training", "dense tensor must have nonzero elements");
  }
  uint64_t expected = 0;
  if (!packed_dtype_bytes(tensor.dtype, tensor.elems, expected)) {
    return fail(error, "overflow", "dense tensor storage size overflow");
  }
  if (expected != tensor.data.size()) {
    return fail(error, "bad_training",
                "dense tensor byte size does not match dtype/element count");
  }
  if (!validate_dense_tail(tensor)) {
    return fail(error, "bad_training",
                "dense tensor unused packed tail bits must be zero");
  }
  return true;
}

bool read_dense_element(const DenseTensor& tensor, uint64_t index,
                        double& out_value) noexcept {
  return raw_read(tensor.dtype, tensor.data.data(), tensor.elems, index,
                  out_value);
}

bool write_dense_element(DenseTensor& tensor, uint64_t index,
                         double value) noexcept {
  if (tensor.data.empty()) return false;
  return raw_write(tensor.dtype, tensor.data.data(), tensor.elems, index,
                   value);
}

bool apply_delta_in_place(const DeltaRec& rec, DenseTensor& target,
                          ByteView patch, const LoraPatchInfo* lora,
                          DenseOptimizerBuffers* optimizer,
                          std::string* error) {
  if (!validate_delta(rec, error)) return false;
  if (patch.size != rec.data_size) {
    return fail(error, "bad_training",
                "delta patch view size does not match DeltaRec");
  }
  if (rec.data_size != 0 && crc32c_bytes(patch) != rec.data_crc32c) {
    return fail(error, "bad_training", "delta patch CRC mismatch");
  }
  if (rec.kind == delta_kind::kOptimizerReset) {
    if (optimizer != nullptr) {
      std::fill(optimizer->m.begin(), optimizer->m.end(), 0);
      std::fill(optimizer->v.begin(), optimizer->v.end(), 0);
      std::fill(optimizer->master.begin(), optimizer->master.end(), 0);
    }
    return true;
  }
  if ((rec.flags & delta_flags::kSparse) != 0 && rec.data_size == 0) {
    return fail(error, "unsupported_feature",
                "sparse delta without dense payload requires sparse table application");
  }
  if (!validate_dense_tensor(target, error)) return false;

  if (rec.kind == delta_kind::kLoraPatch) {
    if (lora == nullptr || lora->rank == 0 || lora->out_dim == 0 ||
        lora->in_dim == 0) {
      return fail(error, "bad_training",
                  "lora_patch requires LoraPatchInfo with nonzero dimensions");
    }
    uint64_t target_elems = 0;
    if (!checked_mul(lora->out_dim, lora->in_dim, target_elems) ||
        target_elems != target.elems) {
      return fail(error, "bad_training",
                  "lora_patch dimensions do not match target tensor size");
    }
    if (!dtype_is_float(target.dtype) || !dtype_is_float(rec.dtype)) {
      return fail(error, "bad_training",
                  "lora_patch requires floating-point target and delta dtypes");
    }
    uint64_t a_elems = 0;
    uint64_t b_elems = 0;
    uint64_t total_elems = 0;
    if (!checked_mul(static_cast<uint64_t>(lora->rank), lora->in_dim, a_elems) ||
        !checked_mul(lora->out_dim, static_cast<uint64_t>(lora->rank),
                     b_elems) ||
        !checked_add(a_elems, b_elems, total_elems)) {
      return fail(error, "overflow", "lora_patch element count overflow");
    }
    uint64_t expected_bytes = 0;
    if (!packed_dtype_bytes(rec.dtype, total_elems, expected_bytes) ||
        expected_bytes != patch.size) {
      return fail(error, "bad_training",
                  "lora_patch payload size does not match dimensions/rank");
    }
    std::vector<uint8_t> patch_copy(patch.data, patch.data + patch.size);
    for (uint64_t o = 0; o < lora->out_dim; ++o) {
      for (uint64_t i = 0; i < lora->in_dim; ++i) {
        double acc = 0.0;
        for (uint32_t r = 0; r < lora->rank; ++r) {
          double av = 0.0;
          double bv = 0.0;
          const uint64_t a_idx = static_cast<uint64_t>(r) * lora->in_dim + i;
          const uint64_t b_idx = a_elems + o * lora->rank + r;
          if (!raw_read(rec.dtype, patch_copy.data(), total_elems, a_idx, av) ||
              !raw_read(rec.dtype, patch_copy.data(), total_elems, b_idx, bv)) {
            return fail(error, "bad_training", "lora_patch element read failed");
          }
          acc += av * bv;
        }
        const uint64_t idx = o * lora->in_dim + i;
        double cur = 0.0;
        if (!read_dense_element(target, idx, cur)) {
          return fail(error, "bad_training", "target tensor element read failed");
        }
        if (!write_dense_element(target, idx, cur + acc)) {
          return fail(error, "bad_training", "target tensor element write failed");
        }
      }
    }
    return true;
  }

  if (target.dtype != rec.dtype) {
    return fail(error, "bad_training",
                "delta dtype must match target tensor dtype");
  }
  if (patch.size != target.data.size) {
    return fail(error, "bad_training",
                "delta payload size must match target tensor payload size");
  }
  if (rec.kind == delta_kind::kReplace ||
      rec.kind == delta_kind::kValueReplace) {
    if (!patch.empty()) {
      std::memcpy(target.data.data(), patch.data, patch.size);
    }
    return true;
  }
  if (rec.kind == delta_kind::kAdd) {
    for (uint64_t i = 0; i < target.elems; ++i) {
      double tv = 0.0;
      double pv = 0.0;
      if (!read_dense_element(target, i, tv) ||
          !raw_read(rec.dtype, patch.data, target.elems, i, pv)) {
        return fail(error, "bad_training", "delta add element read failed");
      }
      if (!write_dense_element(target, i, tv + pv)) {
        return fail(error, "bad_training", "delta add element write failed");
      }
    }
    return true;
  }
  if (rec.kind == delta_kind::kScale) {
    for (uint64_t i = 0; i < target.elems; ++i) {
      double tv = 0.0;
      double pv = 0.0;
      if (!read_dense_element(target, i, tv) ||
          !raw_read(rec.dtype, patch.data, target.elems, i, pv)) {
        return fail(error, "bad_training", "delta scale element read failed");
      }
      if (!write_dense_element(target, i, tv * pv)) {
        return fail(error, "bad_training", "delta scale element write failed");
      }
    }
    return true;
  }
  return fail(error, "unsupported_feature",
              "unsupported delta kind for in-place application");
}

bool apply_delta_inverse_in_place(const DeltaRec& rec, DenseTensor& target,
                                  ByteView patch,
                                  const DeltaInverseContext& context,
                                  const LoraPatchInfo* lora,
                                  DenseOptimizerBuffers* optimizer,
                                  std::string* error) {
  if (!validate_delta(rec, error)) return false;
  if (patch.size != rec.data_size) {
    return fail(error, "bad_training",
                "delta patch view size does not match DeltaRec");
  }
  if (rec.data_size != 0 && crc32c_bytes(patch) != rec.data_crc32c) {
    return fail(error, "bad_training", "delta patch CRC mismatch");
  }
  if (rec.kind == delta_kind::kOptimizerReset) {
    if (context.optimizer_snapshot != nullptr) {
      if (optimizer != nullptr) *optimizer = *context.optimizer_snapshot;
      return true;
    }
    return fail(error, "bad_training",
                "optimizer_reset inverse requires optimizer snapshot");
  }
  if ((rec.flags & delta_flags::kSparse) != 0 && rec.data_size == 0) {
    return fail(error, "unsupported_feature",
                "sparse delta without dense payload requires sparse table inversion");
  }
  if (!validate_dense_tensor(target, error)) return false;

  if (rec.kind == delta_kind::kReplace ||
      rec.kind == delta_kind::kValueReplace) {
    if (context.original_target.size != target.data.size) {
      return fail(error, "bad_training",
                  "replace inverse requires original_target bytes");
    }
    if (!target.data.empty()) {
      std::memcpy(target.data.data(), context.original_target.data,
                  target.data.size);
    }
    return true;
  }

  if (rec.kind == delta_kind::kLoraPatch) {
    if (lora == nullptr || lora->rank == 0 || lora->out_dim == 0 ||
        lora->in_dim == 0) {
      return fail(error, "bad_training",
                  "lora_patch inverse requires LoraPatchInfo");
    }
    uint64_t target_elems = 0;
    if (!checked_mul(lora->out_dim, lora->in_dim, target_elems) ||
        target_elems != target.elems) {
      return fail(error, "bad_training",
                  "lora_patch inverse dimensions do not match target tensor");
    }
    if (!dtype_is_float(target.dtype) || !dtype_is_float(rec.dtype)) {
      return fail(error, "bad_training",
                  "lora_patch inverse requires floating-point dtypes");
    }
    uint64_t a_elems = 0;
    uint64_t b_elems = 0;
    uint64_t total_elems = 0;
    if (!checked_mul(static_cast<uint64_t>(lora->rank), lora->in_dim, a_elems) ||
        !checked_mul(lora->out_dim, static_cast<uint64_t>(lora->rank),
                     b_elems) ||
        !checked_add(a_elems, b_elems, total_elems)) {
      return fail(error, "overflow", "lora_patch inverse element overflow");
    }
    uint64_t expected_bytes = 0;
    if (!packed_dtype_bytes(rec.dtype, total_elems, expected_bytes) ||
        expected_bytes != patch.size) {
      return fail(error, "bad_training",
                  "lora_patch inverse payload size mismatch");
    }
    std::vector<uint8_t> patch_copy(patch.data, patch.data + patch.size);
    for (uint64_t o = 0; o < lora->out_dim; ++o) {
      for (uint64_t i = 0; i < lora->in_dim; ++i) {
        double acc = 0.0;
        for (uint32_t r = 0; r < lora->rank; ++r) {
          double av = 0.0;
          double bv = 0.0;
          const uint64_t a_idx = static_cast<uint64_t>(r) * lora->in_dim + i;
          const uint64_t b_idx = a_elems + o * lora->rank + r;
          if (!raw_read(rec.dtype, patch_copy.data(), total_elems, a_idx, av) ||
              !raw_read(rec.dtype, patch_copy.data(), total_elems, b_idx, bv)) {
            return fail(error, "bad_training",
                        "lora_patch inverse element read failed");
          }
          acc += av * bv;
        }
        const uint64_t idx = o * lora->in_dim + i;
        double cur = 0.0;
        if (!read_dense_element(target, idx, cur)) {
          return fail(error, "bad_training",
                      "lora_patch inverse target read failed");
        }
        if (!write_dense_element(target, idx, cur - acc)) {
          return fail(error, "bad_training",
                      "lora_patch inverse target write failed");
        }
      }
    }
    return true;
  }

  if (target.dtype != rec.dtype) {
    return fail(error, "bad_training",
                "delta dtype must match target tensor dtype");
  }
  if (patch.size != target.data.size) {
    return fail(error, "bad_training",
                "delta inverse payload size must match target tensor payload size");
  }
  if (rec.kind == delta_kind::kAdd) {
    for (uint64_t i = 0; i < target.elems; ++i) {
      double tv = 0.0;
      double pv = 0.0;
      if (!read_dense_element(target, i, tv) ||
          !raw_read(rec.dtype, patch.data, target.elems, i, pv)) {
        return fail(error, "bad_training", "delta inverse add read failed");
      }
      if (!write_dense_element(target, i, tv - pv)) {
        return fail(error, "bad_training", "delta inverse add write failed");
      }
    }
    return true;
  }
  if (rec.kind == delta_kind::kScale) {
    for (uint64_t i = 0; i < target.elems; ++i) {
      double tv = 0.0;
      double pv = 0.0;
      if (!read_dense_element(target, i, tv) ||
          !raw_read(rec.dtype, patch.data, target.elems, i, pv)) {
        return fail(error, "bad_training", "delta inverse scale read failed");
      }
      if (pv == 0.0) {
        return fail(error, "bad_training",
                    "cannot invert scale delta with zero factor");
      }
      if (!write_dense_element(target, i, tv / pv)) {
        return fail(error, "bad_training", "delta inverse scale write failed");
      }
    }
    return true;
  }
  return fail(error, "unsupported_feature",
              "unsupported delta kind for inverse application");
}

bool create_delta_from_difference(const DeltaRec& template_rec,
                                  const DenseTensor& base,
                                  const DenseTensor& target,
                                  std::vector<uint8_t>& payload,
                                  DeltaRec& out_rec, std::string* error) {
  if (!validate_dense_tensor(base, error) ||
      !validate_dense_tensor(target, error)) {
    return false;
  }
  if (base.dtype != target.dtype || base.elems != target.elems ||
      base.data.size() != target.data.size()) {
    return fail(error, "bad_training",
                "base and target tensors must have identical dtype/shape");
  }
  if (template_rec.kind > delta_kind::kMax) {
    return fail(error, "bad_training", "invalid template delta kind");
  }
  if (template_rec.kind == delta_kind::kLoraPatch ||
      template_rec.kind == delta_kind::kOptimizerReset) {
    return fail(error, "unsupported_feature",
                "cannot synthesize lora_patch/optimizer_reset from dense diff");
  }
  if ((template_rec.flags & delta_flags::kSparse) != 0) {
    return fail(error, "unsupported_feature",
                "cannot synthesize sparse delta from dense diff");
  }
  payload.assign(base.data.size(), 0);
  switch (template_rec.kind) {
    case delta_kind::kReplace:
    case delta_kind::kValueReplace:
      payload = target.data;
      break;
    case delta_kind::kAdd: {
      for (uint64_t i = 0; i < base.elems; ++i) {
        double bv = 0.0;
        double tv = 0.0;
        if (!read_dense_element(base, i, bv) ||
            !read_dense_element(target, i, tv)) {
          return fail(error, "bad_training", "dense diff element read failed");
        }
        const double diff = tv - bv;
        if (!dtype_is_float(base.dtype)) {
          long double lo = 0.0L;
          long double hi = 0.0L;
          if (!dtype_int_bounds(base.dtype, lo, hi) ||
              static_cast<long double>(diff) < lo ||
              static_cast<long double>(diff) > hi) {
            return fail(error, "bad_training",
                        "add difference is outside delta dtype range");
          }
        }
        if (!raw_write(base.dtype, payload.data(), base.elems, i, diff)) {
          return fail(error, "bad_training",
                      "dense add diff cannot be represented in dtype");
        }
      }
      break;
    }
    case delta_kind::kScale: {
      for (uint64_t i = 0; i < base.elems; ++i) {
        double bv = 0.0;
        double tv = 0.0;
        if (!read_dense_element(base, i, bv) ||
            !read_dense_element(target, i, tv)) {
          return fail(error, "bad_training", "dense scale diff read failed");
        }
        double ratio = 1.0;
        if (bv == 0.0) {
          if (tv != 0.0) {
            return fail(error, "bad_training",
                        "cannot express nonzero target from zero base as scale");
          }
          ratio = 1.0;
        } else {
          ratio = tv / bv;
          if (!std::isfinite(ratio)) {
            return fail(error, "bad_training",
                        "scale ratio is non-finite");
          }
        }
        if (!raw_write(base.dtype, payload.data(), base.elems, i, ratio)) {
          return fail(error, "bad_training",
                      "scale ratio cannot be represented in dtype");
        }
      }
      break;
    }
    default:
      return fail(error, "unsupported_feature",
                  "unsupported delta kind for dense diff");
  }
  out_rec = template_rec;
  out_rec.dtype = base.dtype;
  out_rec.data_offset = 0;
  out_rec.data_size = static_cast<uint64_t>(payload.size());
  out_rec.data_crc32c = crc32c_bytes(payload.data(), payload.size());
  out_rec.sparse_entry = kUint32Max;
  out_rec.flags &= ~(delta_flags::kSparse | delta_flags::kQuantized);
  return validate_delta(out_rec, error);
}

bool capture_rollback_snapshot(const RollbackRec& segment,
                               const TrainStateRec& state,
                               const std::vector<TensorSnapshot>& tensors,
                               const std::vector<OptimizerSnapshot>& optimizers,
                               RollbackSnapshot& out, std::string* error) {
  if (!validate_rollback(segment, error)) return false;
  if (!validate_train_state(state, error)) return false;
  std::vector<TensorSnapshot> seen_tensors;
  for (const TensorSnapshot& ts : tensors) {
    if (!validate_dense_tensor(ts.tensor, error)) return false;
    for (const TensorSnapshot& prev : seen_tensors) {
      if (prev.tensor_id == ts.tensor_id) {
        return fail(error, "bad_training",
                    "duplicate tensor_id in rollback snapshot");
      }
    }
    seen_tensors.push_back(ts);
  }
  std::vector<uint32_t> seen_optimizers;
  for (const OptimizerSnapshot& os : optimizers) {
    if (std::find(seen_optimizers.begin(), seen_optimizers.end(),
                  os.optimizer_id) != seen_optimizers.end()) {
      return fail(error, "bad_training",
                  "duplicate optimizer_id in rollback snapshot");
    }
    seen_optimizers.push_back(os.optimizer_id);
  }
  RollbackSnapshot snap;
  snap.segment_id = segment.segment_id;
  snap.step = segment.step;
  snap.state = state;
  snap.tensors = tensors;
  snap.optimizers = optimizers;
  out = std::move(snap);
  return true;
}

bool restore_rollback_snapshot(const RollbackSnapshot& snapshot,
                               std::vector<TensorSnapshot>& tensors,
                               std::vector<OptimizerSnapshot>& optimizers,
                               TrainStateRec* state, std::string* error) {
  for (const TensorSnapshot& ts : snapshot.tensors) {
    if (!validate_dense_tensor(ts.tensor, error)) return false;
  }
  for (const TensorSnapshot& ts : snapshot.tensors) {
    TensorSnapshot* existing = nullptr;
    if (find_tensor(tensors, ts.tensor_id, existing)) {
      existing->tensor = ts.tensor;
    } else {
      tensors.push_back(ts);
    }
  }
  for (const OptimizerSnapshot& os : snapshot.optimizers) {
    OptimizerSnapshot* existing = nullptr;
    if (find_optimizer(optimizers, os.optimizer_id, existing)) {
      existing->tensor_id = os.tensor_id;
      existing->buffers = os.buffers;
    } else {
      optimizers.push_back(os);
    }
  }
  if (state != nullptr) *state = snapshot.state;
  return true;
}

bool apply_rollback_segment(const RollbackRec& segment,
                            const std::vector<DecodedDelta>& deltas,
                            std::vector<TensorSnapshot>& tensors,
                            std::vector<OptimizerSnapshot>& optimizers,
                            TrainStateRec* state,
                            const DeltaRollbackContext& context,
                            std::string* error) {
  if (!validate_rollback(segment, error)) return false;
  if ((segment.flags & rollback_flags::kHasCheckpointRef) != 0) {
    if (context.checkpoint_snapshot == nullptr) {
      return fail(error, "bad_training",
                  "rollback uses checkpoint reference but no snapshot supplied");
    }
    return restore_rollback_snapshot(*context.checkpoint_snapshot, tensors,
                                     optimizers, state, error);
  }
  if (segment.delta_count == 0) return true;
  uint64_t end = 0;
  if (!checked_add(segment.delta_off, segment.delta_count, end) ||
      end > deltas.size()) {
    return fail(error, "bad_training",
                "rollback delta slice exceeds delta directory");
  }
  for (uint32_t k = segment.delta_count; k > 0; --k) {
    const DeltaRec& rec = deltas[segment.delta_off + (k - 1)].rec;
    const DecodedDelta& dec = deltas[segment.delta_off + (k - 1)];
    if (!validate_delta(rec, error)) return false;
    if ((rec.flags & delta_flags::kRollbackable) == 0) {
      return fail(error, "bad_training",
                  "rollback references non-rollbackable delta");
    }
    if (rec.kind == delta_kind::kOptimizerReset) {
      if (!context.optimizer_snapshot_provider) {
        return fail(error, "bad_training",
                    "optimizer_reset rollback requires optimizer snapshot provider");
      }
      DenseOptimizerBuffers restored;
      if (!context.optimizer_snapshot_provider(rec.delta_id, rec.tensor_id,
                                               restored)) {
        return fail(error, "bad_training",
                    "optimizer_reset rollback snapshot unavailable");
      }
      bool any = false;
      for (OptimizerSnapshot& os : optimizers) {
        if (os.tensor_id == rec.tensor_id) {
          os.buffers = restored;
          any = true;
          break;
        }
      }
      if (!any) {
        return fail(error, "bad_training",
                    "optimizer_reset rollback found no matching optimizer buffers");
      }
      continue;
    }
    TensorSnapshot* target = nullptr;
    if (!find_tensor(tensors, rec.tensor_id, target)) {
      return fail(error, "bad_training",
                  "rollback delta references unknown target tensor_id");
    }
    LoraPatchInfo lora_info;
    const LoraPatchInfo* lora_ptr = nullptr;
    if (rec.kind == delta_kind::kLoraPatch) {
      if (!context.lora_provider ||
          !context.lora_provider(rec.tensor_id, lora_info)) {
        return fail(error, "bad_training",
                    "rollback lora_patch requires LoraInfoProvider");
      }
      lora_ptr = &lora_info;
    }
    DeltaInverseContext inv;
    std::vector<uint8_t> original;
    if (rec.kind == delta_kind::kReplace ||
        rec.kind == delta_kind::kValueReplace) {
      if (!context.original_target_provider ||
          !context.original_target_provider(rec.delta_id, original) ||
          original.size() != target->tensor.data.size()) {
        return fail(error, "bad_training",
                    "replace rollback requires original target bytes");
      }
      inv.original_target = ByteView(original.data(), original.size());
    }
    if (!apply_delta_inverse_in_place(rec, target->tensor, dec.data, inv,
                                      lora_ptr, nullptr, error)) {
      return false;
    }
  }
  return true;
}

bool update_train_state_progress(TrainStateRec& state, uint64_t step,
                                 uint64_t epoch, uint64_t sample_offset,
                                 uint64_t tokens_seen, double learning_rate,
                                 float loss_scale, std::string* error) {
  if (!validate_train_state(state, error)) return false;
  if (step <= state.step) {
    return fail(error, "bad_training",
                "updated training step must exceed current step");
  }
  if (epoch < state.epoch) {
    return fail(error, "bad_training",
                "training epoch must not decrease");
  }
  if (epoch == state.epoch && sample_offset < state.sample_offset) {
    return fail(error, "bad_training",
                "sample_offset must not decrease within an epoch");
  }
  if (tokens_seen < state.tokens_seen) {
    return fail(error, "bad_training",
                "tokens_seen must not decrease");
  }
  if (!finite_f64(learning_rate) || learning_rate < 0.0) {
    return fail(error, "bad_training",
                "learning_rate must be finite >= 0");
  }
  if (!finite_f32(loss_scale) || !(loss_scale > 0.0f)) {
    return fail(error, "bad_training",
                "loss_scale must be finite > 0");
  }
  TrainStateRec updated = state;
  updated.step = step;
  updated.epoch = epoch;
  updated.sample_offset = sample_offset;
  updated.tokens_seen = tokens_seen;
  updated.learning_rate = learning_rate;
  updated.loss_scale = loss_scale;
  if (!validate_train_state(updated, error)) return false;
  state = updated;
  return true;
}

bool append_train_history(std::vector<TrainHistoryRec>& history,
                          const TrainHistoryRec& rec, std::string* error) {
  if (!validate_history(rec, error)) return false;
  if (!history.empty()) {
    const TrainHistoryRec& last = history.back();
    if (rec.step <= last.step) {
      return fail(error, "bad_training",
                  "history steps must be strictly ascending");
    }
    if (rec.tokens_seen < last.tokens_seen) {
      return fail(error, "bad_training",
                  "history tokens_seen must be nondecreasing");
    }
  }
  history.push_back(rec);
  return true;
}

}  // namespace v3
}  // namespace qbin
