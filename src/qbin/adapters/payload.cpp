// SPDX-License-Identifier: MIT
//
// QWAN qbin v3 dtype / quantization validation helpers (Run 3, A25).

#include "payload.hpp"

#include <cmath>
#include <limits>

namespace qbin {
namespace v3 {

bool product_dims(uint8_t rank, const uint64_t dims[8], uint64_t& out_elems) noexcept {
  if (rank == 0 || rank > 8) return false;
  uint64_t elems = 1;
  for (uint8_t i = 0; i < rank; ++i) {
    if (dims[i] == 0) return false;
    if (!checked_mul(elems, dims[i], elems)) return false;
  }
  if (elems > (1ull << 48)) return false;
  out_elems = elems;
  return true;
}

bool integer_dtype_range(uint16_t dtype_code, int64_t& qmin,
                         int64_t& qmax) noexcept {
  switch (dtype_code) {
    case dtype::kI2: qmin = -2; qmax = 1; return true;
    case dtype::kI3: qmin = -4; qmax = 3; return true;
    case dtype::kI4: qmin = -8; qmax = 7; return true;
    case dtype::kI8: qmin = -128; qmax = 127; return true;
    case dtype::kI16: qmin = -32768; qmax = 32767; return true;
    default: return false;
  }
}

namespace {

bool is_pow2_in_range(uint32_t v, uint32_t lo, uint32_t hi) noexcept {
  return v >= lo && v <= hi && is_power_of_two(v);
}

uint32_t scale_width_for(uint8_t format, bool scheme5) noexcept {
  if (format == 0) return 4;
  if (format == 1) return 2;
  if (format == 2 && scheme5) return 1;
  return 0;
}

uint32_t zero_width_for(uint8_t format) noexcept {
  switch (format) {
    case 1: return 1;
    case 2: return 2;
    case 3: return 4;
    default: return 0;
  }
}

bool is_quant_integer_dtype(uint16_t code) noexcept {
  return code == dtype::kI2 || code == dtype::kI3 || code == dtype::kI4 ||
         code == dtype::kI8 || code == dtype::kI16;
}

}  // namespace

bool compute_tensor_layout(const TensorShapeInfo& shape, QuantLayout& out,
                           std::string* error, const char* error_code) {
  QuantLayout layout;
  if (!valid_dtype(shape.dtype)) {
    return set_error(error, error_code, "invalid tensor dtype code");
  }
  if (shape.rank == 0 || shape.rank > 8) {
    return set_error(error, error_code, "tensor rank must be 1..8");
  }
  for (uint8_t i = 0; i < 8; ++i) {
    if (i < shape.rank) {
      if (shape.dims[i] == 0) {
        return set_error(error, error_code, "tensor dims must be nonzero");
      }
    } else if (shape.dims[i] != 0) {
      return set_error(error, error_code, "unused tensor dims must be zero");
    }
  }
  if (!product_dims(shape.rank, shape.dims, layout.elems)) {
    return set_error(error, error_code, "tensor element count invalid/overflow");
  }
  if (!packed_dtype_bytes(shape.dtype, layout.elems, layout.data_bytes)) {
    return set_error(error, error_code, "tensor data byte size overflow");
  }
  if ((shape.codec_flags & ~0x001Fu) != 0) {
    return set_error(error, error_code, "unsupported codec_flags bits");
  }
  const uint8_t scheme = shape.quant_scheme;
  if (scheme > 8) {
    return set_error(error, error_code, "unsupported quant_scheme");
  }
  if (scheme == 0) {
    if (shape.scale_format != 0 || shape.zero_format != 0 ||
        shape.quant_group_size != 0 || shape.quant_axis != 0) {
      return set_error(error, error_code,
                       "unquantized tensor must use zero format/axis/group");
    }
    if ((shape.codec_flags & 0x000Fu) != 0) {
      return set_error(error, error_code,
                       "unquantized tensor has quantization codec flags");
    }
    layout.has_scales = false;
    layout.has_zero_points = false;
    layout.scale_count = 0;
    layout.zero_count = 0;
    layout.scale_width = 0;
    layout.zero_width = 0;
    out = layout;
    return true;
  }
  if (!is_quant_integer_dtype(shape.dtype)) {
    return set_error(error, error_code,
                     "quantized tensor dtype must be i2/i3/i4/i8/i16");
  }
  if (scheme == 5 && shape.dtype != dtype::kI8 && shape.dtype != dtype::kI16) {
    return set_error(error, error_code, "block_fp requires i8 or i16 storage");
  }
  const bool block_fp = (scheme == 5);
  layout.scale_width = scale_width_for(shape.scale_format, block_fp);
  if (layout.scale_width == 0) {
    return set_error(error, error_code, "invalid scale_format for quant_scheme");
  }
  layout.has_scales = true;

  bool zp_required = false;
  bool zp_optional = false;
  if (scheme >= 1 && scheme <= 4) {
    zp_required = true;
  } else if (scheme == 5) {
    zp_optional = true;
  } else {
    if (shape.zero_format != 0) {
      return set_error(error, error_code,
                       "symmetric quant scheme must not set zero_format");
    }
  }
  if (zp_required) {
    if (shape.zero_format < 1 || shape.zero_format > 3) {
      return set_error(error, error_code,
                       "affine quant scheme requires zero_format 1..3");
    }
    layout.has_zero_points = true;
  } else if (zp_optional) {
    if (shape.zero_format > 3) {
      return set_error(error, error_code, "invalid zero_format");
    }
    layout.has_zero_points = (shape.zero_format != 0);
  } else {
    layout.has_zero_points = false;
  }
  if (layout.has_zero_points) {
    layout.zero_width = zero_width_for(shape.zero_format);
    if (layout.zero_width == 0) {
      return set_error(error, error_code, "invalid zero_format");
    }
  }

  uint64_t count = 0;
  switch (scheme) {
    case 1:
    case 8:
      if (shape.quant_axis != 0) {
        return set_error(error, error_code,
                         "per-tensor quant scheme requires quant_axis 0");
      }
      count = 1;
      break;
    case 2:
    case 7:
      if (shape.quant_axis >= shape.rank) {
        return set_error(error, error_code,
                         "per-channel quant_axis out of range");
      }
      count = shape.dims[shape.quant_axis];
      break;
    case 4:
      if (shape.quant_axis != 0) {
        return set_error(error, error_code,
                         "per-expert quant scheme requires quant_axis 0");
      }
      count = shape.dims[0];
      break;
    case 3:
    case 5:
    case 6: {
      if (shape.quant_axis != static_cast<uint8_t>(shape.rank - 1)) {
        return set_error(error, error_code,
                         "group quant scheme requires quant_axis == rank-1");
      }
      if (!is_pow2_in_range(shape.quant_group_size, 2, 4096)) {
        return set_error(error, error_code,
                         "quant_group_size must be power of two in [2,4096]");
      }
      uint64_t rows = 1;
      for (uint8_t i = 0; i + 1 < shape.rank; ++i) {
        if (!checked_mul(rows, shape.dims[i], rows)) {
          return set_error(error, error_code, "quant row count overflow");
        }
      }
      const uint64_t cols = shape.dims[shape.rank - 1];
      const uint64_t gs = shape.quant_group_size;
      const uint64_t groups_per_row = (cols + gs - 1u) / gs;
      if (!checked_mul(rows, groups_per_row, count)) {
        return set_error(error, error_code, "quant group count overflow");
      }
      break;
    }
    default:
      return set_error(error, error_code, "unsupported quant_scheme");
  }
  layout.scale_count = count;
  layout.zero_count = layout.has_zero_points ? count : 0;
  out = layout;
  return true;
}

bool validate_scales(ByteView scales, uint8_t scale_format, uint64_t count,
                     std::string* error, const char* error_code) {
  uint32_t width = 0;
  if (scale_format == 0) width = 4;
  else if (scale_format == 1) width = 2;
  else if (scale_format == 2) width = 1;
  else return set_error(error, error_code, "invalid scale_format");
  uint64_t expected = 0;
  if (!checked_mul(count, static_cast<uint64_t>(width), expected) ||
      expected != scales.size) {
    return set_error(error, error_code, "scale region size mismatch");
  }
  for (uint64_t i = 0; i < count; ++i) {
    const uint8_t* p = scales.data + static_cast<size_t>(i * width);
    if (scale_format == 0) {
      const float v = load_f32(p);
      if (!finite_f32(v) || !(v > 0.0f) || !std::isnormal(v)) {
        return set_error(error, error_code,
                         "f32 scale must be finite positive normal");
      }
    } else if (scale_format == 1) {
      const uint16_t bits = load_u16(p);
      const uint32_t exponent = (bits >> 10) & 0x1Fu;
      if ((bits & 0x8000u) != 0 || exponent == 0 || exponent == 31) {
        return set_error(error, error_code,
                         "f16 scale must be finite positive normal");
      }
      const float v = half_to_float(bits);
      if (!finite_f32(v) || !(v > 0.0f)) {
        return set_error(error, error_code,
                         "f16 scale must be finite positive normal");
      }
    } else {
      if (p[0] == 0xFFu) {
        return set_error(error, error_code, "e8m0 scale byte 255 is invalid");
      }
    }
  }
  return true;
}

bool validate_zero_points(ByteView zero_points, uint8_t zero_format,
                          uint64_t count, uint16_t storage_dtype,
                          std::string* error, const char* error_code) {
  int64_t qmin = 0;
  int64_t qmax = 0;
  if (!integer_dtype_range(storage_dtype, qmin, qmax)) {
    return set_error(error, error_code,
                     "zero points require integer storage dtype");
  }
  uint32_t width = 0;
  if (zero_format == 1) width = 1;
  else if (zero_format == 2) width = 2;
  else if (zero_format == 3) width = 4;
  else return set_error(error, error_code, "invalid zero_format");
  uint64_t expected = 0;
  if (!checked_mul(count, static_cast<uint64_t>(width), expected) ||
      expected != zero_points.size) {
    return set_error(error, error_code, "zero-point region size mismatch");
  }
  for (uint64_t i = 0; i < count; ++i) {
    const uint8_t* p = zero_points.data + static_cast<size_t>(i * width);
    int64_t v = 0;
    if (zero_format == 1) {
      const uint8_t u = p[0];
      v = (u < 128u) ? static_cast<int64_t>(u)
                     : static_cast<int64_t>(u) - 256;
    } else if (zero_format == 2) {
      const uint16_t u = load_u16(p);
      v = (u < 32768u) ? static_cast<int64_t>(u)
                       : static_cast<int64_t>(u) - 65536;
    } else {
      const uint32_t u = load_u32(p);
      v = (u < 0x80000000u) ? static_cast<int64_t>(u)
                            : static_cast<int64_t>(u) - 0x100000000ll;
    }
    if (v < qmin || v > qmax) {
      return set_error(error, error_code,
                       "zero point lies outside storage dtype range");
    }
  }
  return true;
}

bool validate_quant_payload(const TensorShapeInfo& shape, ByteView scales,
                            ByteView zero_points, std::string* error,
                            const char* error_code) {
  QuantLayout layout;
  if (!compute_tensor_layout(shape, layout, error, error_code)) return false;
  uint64_t expected_scales = 0;
  if (layout.has_scales) {
    if (!checked_mul(layout.scale_count,
                     static_cast<uint64_t>(layout.scale_width),
                     expected_scales) ||
        expected_scales != scales.size) {
      return set_error(error, error_code, "scale region size mismatch");
    }
    if (!validate_scales(scales, shape.scale_format, layout.scale_count, error,
                         error_code)) {
      return false;
    }
  } else if (scales.size != 0) {
    return set_error(error, error_code,
                     "unexpected scales for unquantized shape");
  }
  uint64_t expected_zp = 0;
  if (layout.has_zero_points) {
    if (!checked_mul(layout.zero_count,
                     static_cast<uint64_t>(layout.zero_width),
                     expected_zp) ||
        expected_zp != zero_points.size) {
      return set_error(error, error_code, "zero-point region size mismatch");
    }
    if (!validate_zero_points(zero_points, shape.zero_format, layout.zero_count,
                              shape.dtype, error, error_code)) {
      return false;
    }
  } else if (zero_points.size != 0) {
    return set_error(error, error_code,
                     "unexpected zero points for quant scheme");
  }
  return true;
}

}  // namespace v3
}  // namespace qbin
