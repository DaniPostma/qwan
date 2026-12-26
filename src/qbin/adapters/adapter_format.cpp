// SPDX-License-Identifier: MIT
//
// QWAN qbin v3 adapter section codecs (sections 136-138, Run 3 A25).

#include "adapter_format.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <utility>

namespace qbin {
namespace v3 {

namespace {

bool validate_quant_metadata(uint8_t dtype, uint8_t scheme,
                             uint8_t scale_format, uint8_t zero_format,
                             uint32_t group_size, std::string* error) {
  if (!valid_dtype(dtype)) {
    return set_error(error, "bad_adapter", "invalid adapter dtype code");
  }
  if (scheme > 8) {
    return set_error(error, "bad_adapter", "unsupported adapter quant_scheme");
  }
  if (scheme == 0) {
    if (scale_format != 0 || zero_format != 0 || group_size != 0) {
      return set_error(error, "bad_adapter",
                       "unquantized adapter metadata must use zero scheme fields");
    }
    return true;
  }
  if (!(dtype == dtype::kI2 || dtype == dtype::kI3 || dtype == dtype::kI4 ||
        dtype == dtype::kI8 || dtype == dtype::kI16)) {
    return set_error(error, "bad_adapter",
                     "quantized adapter dtype must be i2/i3/i4/i8/i16");
  }
  const bool block_fp = scheme == 5;
  if (block_fp && dtype != dtype::kI8 && dtype != dtype::kI16) {
    return set_error(error, "bad_adapter", "block_fp requires i8/i16 storage");
  }
  if (block_fp) {
    if (scale_format > 2) {
      return set_error(error, "bad_adapter", "invalid block_fp scale_format");
    }
  } else if (scale_format > 1) {
    return set_error(error, "bad_adapter", "invalid adapter scale_format");
  }
  if (scheme >= 1 && scheme <= 4) {
    if (zero_format < 1 || zero_format > 3) {
      return set_error(error, "bad_adapter",
                       "affine adapter scheme requires zero_format 1..3");
    }
  } else if (block_fp) {
    if (zero_format > 3) {
      return set_error(error, "bad_adapter", "invalid zero_format");
    }
  } else if (zero_format != 0) {
    return set_error(error, "bad_adapter",
                     "symmetric adapter scheme must use zero_format 0");
  }
  if (scheme == 3 || scheme == 5 || scheme == 6) {
    if (!is_power_of_two(group_size) || group_size < 2 || group_size > 4096) {
      return set_error(error, "bad_adapter",
                       "adapter quant_group_size must be power of two in [2,4096]");
    }
  } else if (group_size != 0) {
    return set_error(error, "bad_adapter",
                     "quant_group_size must be 0 for non-group schemes");
  }
  return true;
}

bool split_scales_zp_validate(const TensorShapeInfo& shape_a,
                              const TensorShapeInfo& shape_b,
                              bool has_b, ByteView scales, ByteView zp,
                              std::string* error) {
  QuantLayout la, lb;
  if (!compute_tensor_layout(shape_a, la, error, "bad_adapter")) return false;
  if (has_b && !compute_tensor_layout(shape_b, lb, error, "bad_adapter")) {
    return false;
  }
  const uint64_t a_scales_bytes =
      la.has_scales ? la.scale_count * la.scale_width : 0;
  const uint64_t b_scales_bytes =
      (has_b && lb.has_scales) ? lb.scale_count * lb.scale_width : 0;
  uint64_t total_scales = 0;
  if (!checked_add(a_scales_bytes, b_scales_bytes, total_scales) ||
      total_scales != scales.size) {
    return set_error(error, "bad_adapter", "adapter scales region size mismatch");
  }
  const uint64_t a_zp_bytes = la.has_zero_points ? la.zero_count * la.zero_width : 0;
  const uint64_t b_zp_bytes =
      (has_b && lb.has_zero_points) ? lb.zero_count * lb.zero_width : 0;
  uint64_t total_zp = 0;
  if (!checked_add(a_zp_bytes, b_zp_bytes, total_zp) || total_zp != zp.size) {
    return set_error(error, "bad_adapter", "adapter zp region size mismatch");
  }
  if (la.has_scales) {
    ByteView a_scales;
    if (!scales.sub(0, static_cast<size_t>(a_scales_bytes), a_scales)) {
      return set_error(error, "bad_adapter", "adapter scales split failed");
    }
    ByteView b_scales;
    if (has_b && lb.has_scales) {
      if (!scales.sub(static_cast<size_t>(a_scales_bytes),
                      static_cast<size_t>(b_scales_bytes), b_scales)) {
        return set_error(error, "bad_adapter", "adapter scales split failed");
      }
    }
    if (!validate_scales(a_scales, shape_a.scale_format, la.scale_count, error,
                         "bad_adapter")) {
      return false;
    }
    if (has_b && lb.has_scales &&
        !validate_scales(b_scales, shape_b.scale_format, lb.scale_count, error,
                         "bad_adapter")) {
      return false;
    }
  }
  if (la.has_zero_points) {
    ByteView a_zp;
    if (!zp.sub(0, static_cast<size_t>(a_zp_bytes), a_zp)) {
      return set_error(error, "bad_adapter", "adapter zp split failed");
    }
    ByteView b_zp;
    if (has_b && lb.has_zero_points) {
      if (!zp.sub(static_cast<size_t>(a_zp_bytes),
                  static_cast<size_t>(b_zp_bytes), b_zp)) {
        return set_error(error, "bad_adapter", "adapter zp split failed");
      }
    }
    if (!validate_zero_points(a_zp, shape_a.zero_format, la.zero_count,
                              shape_a.dtype, error, "bad_adapter")) {
      return false;
    }
    if (has_b && lb.has_zero_points &&
        !validate_zero_points(b_zp, shape_b.zero_format, lb.zero_count,
                              shape_b.dtype, error, "bad_adapter")) {
      return false;
    }
  }
  return true;
}

void effective_quant(uint16_t target_flags, const AdapterDesc& desc,
                     uint8_t& dtype_out, uint8_t& scheme_out,
                     uint8_t& scale_format_out, uint8_t& zero_format_out,
                     uint32_t& group_out) {
  if ((target_flags & adapter_target_flags::kInheritQuantDefaults) != 0) {
    dtype_out = desc.dtype;
    scheme_out = desc.quant_scheme;
    scale_format_out = desc.scale_format;
    zero_format_out = desc.zero_format;
    group_out = desc.quant_group_size;
  } else {
    // Caller copies from target record fields.
    dtype_out = 0;
    scheme_out = 0;
    scale_format_out = 0;
    zero_format_out = 0;
    group_out = 0;
  }
}

bool validate_target_common(const AdapterTargetRec& rec,
                            const AdapterConfigRec& config,
                            const AdapterDesc& desc,
                            const AdapterTensorResolver* tensor_resolver,
                            std::string* error) {
  if ((rec.flags & ~adapter_target_flags::kKnownMask) != 0) {
    return set_error(error, "bad_adapter", "adapter target reserved flag bits set");
  }
  if (rec.tensor_id == kUint32Max) {
    return set_error(error, "bad_adapter", "adapter target tensor_id is invalid");
  }
  if (rec.rank > 256) {
    return set_error(error, "bad_adapter", "adapter target rank exceeds 256");
  }
  if (rec.alpha != 0.0f && (!finite_f32(rec.alpha) || !(rec.alpha > 0.0f))) {
    return set_error(error, "bad_adapter", "adapter target alpha must be finite > 0");
  }
  uint8_t dtype = rec.dtype;
  uint8_t scheme = rec.quant_scheme;
  uint8_t scale_format = rec.scale_format;
  uint8_t zero_format = rec.zero_format;
  uint32_t group = rec.quant_group_size;
  const bool inherit = (rec.flags & adapter_target_flags::kInheritQuantDefaults) != 0;
  if (inherit) {
    if (rec.dtype != 0 || rec.quant_scheme != 0 || rec.scale_format != 0 ||
        rec.zero_format != 0 || rec.quant_group_size != 0) {
      return set_error(error, "bad_adapter",
                       "inherit_quant_defaults requires target quant fields zero");
    }
    effective_quant(rec.flags, desc, dtype, scheme, scale_format, zero_format,
                    group);
  }
  if (!validate_quant_metadata(dtype, scheme, scale_format, zero_format, group,
                               error)) {
    return false;
  }
  const bool quantized = (rec.flags & adapter_target_flags::kQuantized) != 0;
  const bool has_scales = (rec.flags & adapter_target_flags::kHasScales) != 0;
  if (scheme == 0) {
    if (quantized || has_scales || rec.scales_size != 0 || rec.zp_size != 0) {
      return set_error(error, "bad_adapter",
                       "unquantized adapter target must not carry scales/zp");
    }
  } else {
    if (!quantized || !has_scales) {
      return set_error(error, "bad_adapter",
                       "quantized adapter target must set quantized and has_scales flags");
    }
    if (rec.scales_size == 0) {
      return set_error(error, "bad_adapter", "quantized adapter target needs scales");
    }
    if (scheme >= 1 && scheme <= 4) {
      if (rec.zp_size == 0) {
        return set_error(error, "bad_adapter",
                         "affine adapter target requires zero points");
      }
    } else if (scheme == 5) {
      if (zero_format == 0 && rec.zp_size != 0) {
        return set_error(error, "bad_adapter",
                         "block_fp symmetric target must not carry zero points");
      }
      if (zero_format != 0 && rec.zp_size == 0) {
        return set_error(error, "bad_adapter",
                         "block_fp affine target requires zero points");
      }
    } else if (rec.zp_size != 0) {
      return set_error(error, "bad_adapter",
                       "symmetric adapter target must not carry zero points");
    }
  }
  if (rec.a_size == 0) {
    return set_error(error, "bad_adapter", "adapter target A payload must be nonempty");
  }
  if ((rec.a_offset % 64u) != 0) {
    return set_error(error, "bad_adapter", "adapter target a_offset must be 64-byte aligned");
  }
  if (rec.b_size == 0) {
    if (rec.b_offset != 0 || rec.b_crc32c != 0) {
      return set_error(error, "bad_adapter",
                       "absent adapter target B must have zero offset and CRC");
    }
  } else if ((rec.b_offset % 64u) != 0) {
    return set_error(error, "bad_adapter", "adapter target b_offset must be 64-byte aligned");
  }
  if (rec.scales_size == 0) {
    if (rec.scales_offset != 0) {
      return set_error(error, "bad_adapter",
                       "absent adapter scales must have zero offset");
    }
  } else if ((rec.scales_offset % 64u) != 0) {
    return set_error(error, "bad_adapter",
                     "adapter target scales_offset must be 64-byte aligned");
  }
  if (rec.zp_size == 0) {
    if (rec.zp_offset != 0) {
      return set_error(error, "bad_adapter", "absent adapter zp must have zero offset");
    }
  } else if ((rec.zp_offset % 64u) != 0) {
    return set_error(error, "bad_adapter",
                     "adapter target zp_offset must be 64-byte aligned");
  }
  const bool lora_target = (desc.kind == adapter_kind::kLora ||
                            desc.kind == adapter_kind::kQlora ||
                            (rec.flags & adapter_target_flags::kIsLora) != 0);
  if (lora_target) {
    if (rec.b_size == 0) {
      return set_error(error, "bad_adapter", "LoRA/QLoRA adapter target requires B");
    }
    const uint32_t eff_rank = rec.rank != 0
                                  ? rec.rank
                                  : (desc.rank != 0 ? desc.rank : config.default_rank);
    if (eff_rank < 1 || eff_rank > 256) {
      return set_error(error, "bad_adapter",
                       "LoRA effective rank must be 1..256");
    }
  }
  if (desc.kind == adapter_kind::kEmbeddingPatch && rec.b_size != 0) {
    return set_error(error, "bad_adapter", "embedding_patch target must not carry B");
  }
  if (desc.kind == adapter_kind::kPrefix && rec.b_size != 0) {
    return set_error(error, "bad_adapter", "prefix target must not carry B");
  }

  if (tensor_resolver != nullptr && *tensor_resolver) {
    TensorShapeInfo shape;
    if (!(*tensor_resolver)(rec.tensor_id, shape)) {
      return set_error(error, "bad_adapter", "adapter target tensor_id does not exist");
    }
    // Validate the base target descriptor itself.
    QuantLayout base_layout;
    if (!compute_tensor_layout(shape, base_layout, error, "bad_adapter")) {
      return false;
    }
    auto make_shape = [&](uint64_t d0, uint64_t d1, bool use2) {
      TensorShapeInfo s;
      s.dtype = dtype;
      s.quant_scheme = scheme;
      s.quant_axis = 0;
      s.quant_group_size = group;
      s.scale_format = scale_format;
      s.zero_format = zero_format;
      s.codec_flags = 0;
      if (use2) {
        s.rank = 2;
        s.dims[0] = d0;
        s.dims[1] = d1;
      } else {
        s.rank = 1;
        s.dims[0] = d0;
      }
      return s;
    };
    if (lora_target) {
      if (shape.rank < 2) {
        return set_error(error, "bad_adapter",
                         "LoRA target tensor must have rank >= 2");
      }
      const uint64_t in_dim = shape.dims[shape.rank - 1];
      const uint64_t out_dim = shape.dims[shape.rank - 2];
      const uint32_t eff_rank = rec.rank != 0
                                    ? rec.rank
                                    : (desc.rank != 0 ? desc.rank : config.default_rank);
      TensorShapeInfo a_shape = make_shape(eff_rank, in_dim, true);
      a_shape.quant_axis = a_shape.rank - 1;
      if (scheme == 2 || scheme == 7) {
        // Per-channel patches use the final matrix axis.
        a_shape.quant_axis = 1;
      } else if (scheme == 1 || scheme == 8) {
        a_shape.quant_axis = 0;
      }
      TensorShapeInfo b_shape = make_shape(out_dim, eff_rank, true);
      b_shape.quant_axis = b_shape.rank - 1;
      if (scheme == 2 || scheme == 7) b_shape.quant_axis = 1;
      else if (scheme == 1 || scheme == 8) b_shape.quant_axis = 0;
      QuantLayout al, bl;
      if (!compute_tensor_layout(a_shape, al, error, "bad_adapter")) return false;
      if (!compute_tensor_layout(b_shape, bl, error, "bad_adapter")) return false;
      if (rec.a_size != al.data_bytes) {
        return set_error(error, "bad_adapter", "LoRA A payload size mismatch");
      }
      if (rec.b_size != bl.data_bytes) {
        return set_error(error, "bad_adapter", "LoRA B payload size mismatch");
      }
      if (scheme != 0) {
        uint64_t expected_scales = 0;
        if (!checked_add(al.scale_count * al.scale_width,
                         bl.scale_count * bl.scale_width, expected_scales) ||
            rec.scales_size != expected_scales) {
          return set_error(error, "bad_adapter", "LoRA scales size mismatch");
        }
        const uint64_t az = al.has_zero_points ? al.zero_count * al.zero_width : 0;
        const uint64_t bz = bl.has_zero_points ? bl.zero_count * bl.zero_width : 0;
        uint64_t expected_zp = 0;
        if (!checked_add(az, bz, expected_zp) || rec.zp_size != expected_zp) {
          return set_error(error, "bad_adapter", "LoRA zero-point size mismatch");
        }
      }
    } else if (desc.kind == adapter_kind::kEmbeddingPatch) {
      TensorShapeInfo patch_shape = shape;
      patch_shape.dtype = dtype;
      patch_shape.quant_scheme = scheme;
      patch_shape.quant_group_size = group;
      patch_shape.scale_format = scale_format;
      patch_shape.zero_format = zero_format;
      patch_shape.codec_flags = 0;
      if (scheme == 3 || scheme == 5 || scheme == 6) {
        patch_shape.quant_axis = static_cast<uint8_t>(patch_shape.rank - 1);
      } else if (scheme == 2 || scheme == 7) {
        if (patch_shape.quant_axis >= patch_shape.rank) patch_shape.quant_axis = 0;
      } else {
        patch_shape.quant_axis = 0;
      }
      QuantLayout pl;
      if (!compute_tensor_layout(patch_shape, pl, error, "bad_adapter")) return false;
      if (rec.a_size != pl.data_bytes) {
        return set_error(error, "bad_adapter", "embedding_patch payload size mismatch");
      }
      if (scheme != 0) {
        if (rec.scales_size != pl.scale_count * pl.scale_width) {
          return set_error(error, "bad_adapter",
                           "embedding_patch scales size mismatch");
        }
        const uint64_t ez = pl.has_zero_points ? pl.zero_count * pl.zero_width : 0;
        if (rec.zp_size != ez) {
          return set_error(error, "bad_adapter",
                           "embedding_patch zero-point size mismatch");
        }
      }
    }
  }
  return true;
}

bool validate_target_payloads(const AdapterTargetRec& rec,
                              const AdapterConfigRec& config,
                              const AdapterDesc& desc,
                              ByteView a, ByteView b, ByteView scales, ByteView zp,
                              const AdapterTensorResolver* tensor_resolver,
                              std::string* error) {
  if (a.size != rec.a_size || b.size != rec.b_size ||
      scales.size != rec.scales_size || zp.size != rec.zp_size) {
    return set_error(error, "bad_adapter", "adapter target payload view size mismatch");
  }
  if (crc32c_bytes(a) != rec.a_crc32c) {
    return set_error(error, "bad_adapter", "adapter target A CRC mismatch");
  }
  if (rec.b_size != 0 && crc32c_bytes(b) != rec.b_crc32c) {
    return set_error(error, "bad_adapter", "adapter target B CRC mismatch");
  }
  if (tensor_resolver == nullptr || !*tensor_resolver) return true;
  uint8_t dtype = rec.dtype;
  uint8_t scheme = rec.quant_scheme;
  uint8_t scale_format = rec.scale_format;
  uint8_t zero_format = rec.zero_format;
  uint32_t group = rec.quant_group_size;
  if ((rec.flags & adapter_target_flags::kInheritQuantDefaults) != 0) {
    effective_quant(rec.flags, desc, dtype, scheme, scale_format, zero_format,
                    group);
  }
  TensorShapeInfo shape;
  if (!(*tensor_resolver)(rec.tensor_id, shape)) return true;  // already reported
  auto make_shape2 = [&](uint64_t d0, uint64_t d1) {
    TensorShapeInfo s;
    s.dtype = dtype;
    s.quant_scheme = scheme;
    s.quant_axis = 0;
    s.quant_group_size = group;
    s.scale_format = scale_format;
    s.zero_format = zero_format;
    s.codec_flags = 0;
    s.rank = 2;
    s.dims[0] = d0;
    s.dims[1] = d1;
    if (scheme == 2 || scheme == 7) s.quant_axis = 1;
    else if (scheme == 3 || scheme == 5 || scheme == 6) s.quant_axis = 1;
    return s;
  };
  const bool lora_target = (desc.kind == adapter_kind::kLora ||
                            desc.kind == adapter_kind::kQlora ||
                            (rec.flags & adapter_target_flags::kIsLora) != 0);
  if (lora_target) {
    const uint64_t in_dim = shape.dims[shape.rank - 1];
    const uint64_t out_dim = shape.dims[shape.rank - 2];
    const uint32_t eff_rank = rec.rank != 0
                                  ? rec.rank
                                  : (desc.rank != 0 ? desc.rank : config.default_rank);
    TensorShapeInfo as = make_shape2(eff_rank, in_dim);
    TensorShapeInfo bs = make_shape2(out_dim, eff_rank);
    if (!split_scales_zp_validate(as, bs, true, scales, zp, error)) return false;
  } else if (desc.kind == adapter_kind::kEmbeddingPatch) {
    TensorShapeInfo ps = shape;
    ps.dtype = dtype;
    ps.quant_scheme = scheme;
    ps.quant_group_size = group;
    ps.scale_format = scale_format;
    ps.zero_format = zero_format;
    ps.codec_flags = 0;
    if (scheme == 3 || scheme == 5 || scheme == 6) {
      ps.quant_axis = static_cast<uint8_t>(ps.rank - 1);
    } else if (scheme == 2 || scheme == 7) {
      if (ps.quant_axis >= ps.rank) ps.quant_axis = 0;
    } else {
      ps.quant_axis = 0;
    }
    if (!validate_quant_payload(ps, scales, zp, error, "bad_adapter")) return false;
  }
  return true;
}

}  // namespace

bool serialize_adapter_config(const AdapterConfigRec& rec,
                              std::vector<uint8_t>& out, std::string* error) {
  if (!validate_adapter_config(rec, error)) return false;
  ByteWriter w(kAdapterConfigRecSize);
  w.bytes(reinterpret_cast<const uint8_t*>("QADC"), 4);
  w.u16(kAdapterConfigVersion);
  w.u16(rec.flags);
  w.u32(rec.adapter_count);
  w.u32(rec.model_config_crc32c);
  w.u32(rec.model_fingerprint);
  w.u16(rec.default_rank);
  w.u16(0);
  w.f32(rec.default_alpha);
  w.f32(rec.default_dropout);
  w.u64(rec.data_size);
  w.u32(rec.data_crc32c);
  w.u32(0);
  w.u64(rec.created_unix);
  w.u64(0);
  out = w.take();
  return true;
}

bool parse_adapter_config(ByteView in, AdapterConfigRec& out,
                          std::string* error) {
  if (in.size != kAdapterConfigRecSize) {
    return set_error(error, "bad_adapter", "adapter config must be exactly 64 bytes");
  }
  if (std::memcmp(in.data, "QADC", 4) != 0) {
    return set_error(error, "bad_magic", "adapter config magic is not QADC");
  }
  if (load_u16(in.data + 4) != kAdapterConfigVersion) {
    return set_error(error, "unsupported_version", "unsupported adapter config version");
  }
  AdapterConfigRec rec;
  rec.flags = load_u16(in.data + 6);
  rec.adapter_count = load_u32(in.data + 8);
  rec.model_config_crc32c = load_u32(in.data + 12);
  rec.model_fingerprint = load_u32(in.data + 16);
  rec.default_rank = load_u16(in.data + 20);
  if (load_u16(in.data + 22) != 0 || load_u32(in.data + 44) != 0 ||
      load_u64(in.data + 56) != 0) {
    return set_error(error, "invalid_reserved", "adapter config reserved fields must be zero");
  }
  rec.default_alpha = load_f32(in.data + 24);
  rec.default_dropout = load_f32(in.data + 28);
  rec.data_size = load_u64(in.data + 32);
  rec.data_crc32c = load_u32(in.data + 40);
  rec.created_unix = load_u64(in.data + 48);
  if (!validate_adapter_config(rec, error)) return false;
  out = rec;
  return true;
}

bool validate_adapter_config(const AdapterConfigRec& rec, std::string* error) {
  if ((rec.flags & ~adapter_config_flags::kKnownMask) != 0) {
    return set_error(error, "bad_adapter", "adapter config reserved flag bits set");
  }
  if (rec.adapter_count > (1u << 16)) {
    return set_error(error, "limit_exceeded", "adapter count exceeds 2^16");
  }
  if (rec.default_rank > 256) {
    return set_error(error, "bad_adapter", "adapter default_rank exceeds 256");
  }
  if (!finite_f32(rec.default_alpha) || !(rec.default_alpha > 0.0f)) {
    return set_error(error, "bad_adapter", "adapter default_alpha must be finite > 0");
  }
  if (!finite_f32(rec.default_dropout) || rec.default_dropout < 0.0f ||
      rec.default_dropout > 1.0f) {
    return set_error(error, "bad_adapter",
                     "adapter default_dropout must be finite in [0,1]");
  }
  return true;
}

bool serialize_adapter_desc(const AdapterDesc& rec, std::vector<uint8_t>& out,
                            std::string* error) {
  if (!validate_adapter_desc(rec, nullptr, error)) return false;
  ByteWriter w(kAdapterDescSize);
  w.u32(rec.adapter_id);
  w.u32(rec.name_str);
  w.u16(rec.kind);
  w.u16(rec.flags);
  w.u16(rec.rank);
  w.u16(0);
  w.f32(rec.alpha);
  w.f32(rec.dropout);
  w.u32(rec.target_count);
  w.u8(rec.quant_scheme);
  w.u8(rec.dtype);
  w.u8(rec.scale_format);
  w.u8(rec.zero_format);
  w.u32(rec.quant_group_size);
  w.u32(0);
  w.u64(rec.data_offset);
  w.u64(rec.data_size);
  w.u32(rec.data_crc32c);
  w.u32(0);
  w.zeros(64);
  out = w.take();
  return true;
}

bool parse_adapter_desc(ByteView in, AdapterDesc& out, std::string* error) {
  if (in.size != kAdapterDescSize) {
    return set_error(error, "bad_adapter", "adapter descriptor must be 128 bytes");
  }
  if (load_u16(in.data + 14) != 0 || load_u32(in.data + 36) != 0 ||
      load_u32(in.data + 60) != 0 || !all_zero(in.data + 64, 64)) {
    return set_error(error, "invalid_reserved", "adapter descriptor reserved fields must be zero");
  }
  AdapterDesc rec;
  rec.adapter_id = load_u32(in.data + 0);
  rec.name_str = load_u32(in.data + 4);
  rec.kind = load_u16(in.data + 8);
  rec.flags = load_u16(in.data + 10);
  rec.rank = load_u16(in.data + 12);
  rec.alpha = load_f32(in.data + 16);
  rec.dropout = load_f32(in.data + 20);
  rec.target_count = load_u32(in.data + 24);
  rec.quant_scheme = in.data[28];
  rec.dtype = in.data[29];
  rec.scale_format = in.data[30];
  rec.zero_format = in.data[31];
  rec.quant_group_size = load_u32(in.data + 32);
  rec.data_offset = load_u64(in.data + 40);
  rec.data_size = load_u64(in.data + 48);
  rec.data_crc32c = load_u32(in.data + 56);
  if (!validate_adapter_desc(rec, nullptr, error)) return false;
  out = rec;
  return true;
}

bool validate_adapter_desc(const AdapterDesc& rec,
                           const StringIdValidator* string_validator,
                           std::string* error) {
  if (!check_string_id(string_validator, rec.name_str, "name_str", error, false)) {
    return false;
  }
  if (rec.kind > adapter_kind::kMax) {
    return set_error(error, "bad_adapter", "invalid adapter kind");
  }
  if ((rec.flags & ~adapter_desc_flags::kKnownMask) != 0) {
    return set_error(error, "bad_adapter", "adapter descriptor reserved flag bits set");
  }
  if (rec.rank > 256) {
    return set_error(error, "bad_adapter", "adapter rank must be 0 or 1..256");
  }
  if (rec.alpha != 0.0f && (!finite_f32(rec.alpha) || !(rec.alpha > 0.0f))) {
    return set_error(error, "bad_adapter", "adapter alpha must be finite > 0");
  }
  if (!finite_f32(rec.dropout) || rec.dropout < 0.0f || rec.dropout > 1.0f) {
    return set_error(error, "bad_adapter", "adapter dropout must be finite in [0,1]");
  }
  if (rec.target_count == 0) {
    return set_error(error, "bad_adapter", "adapter target_count must be > 0");
  }
  if (rec.target_count > (1u << 20)) {
    return set_error(error, "limit_exceeded", "adapter target_count exceeds 2^20");
  }
  if (!validate_quant_metadata(rec.dtype, rec.quant_scheme, rec.scale_format,
                               rec.zero_format, rec.quant_group_size, error)) {
    return false;
  }
  if ((rec.data_offset % 64u) != 0) {
    return set_error(error, "bad_adapter", "adapter data_offset must be 64-byte aligned");
  }
  uint64_t table_bytes = 0;
  if (!checked_mul(rec.target_count, static_cast<uint64_t>(kAdapterTargetRecSize),
                   table_bytes) ||
      rec.data_size < table_bytes) {
    return set_error(error, "bad_adapter",
                     "adapter region too small for its target table");
  }
  return true;
}

bool serialize_adapter_target(const AdapterTargetRec& rec,
                              std::vector<uint8_t>& out, std::string* error) {
  if ((rec.flags & ~adapter_target_flags::kKnownMask) != 0) {
    return set_error(error, "bad_adapter", "adapter target reserved flag bits set");
  }
  ByteWriter w(kAdapterTargetRecSize);
  w.u32(rec.tensor_id);
  w.u16(rec.rank);
  w.u16(rec.flags);
  w.f32(rec.alpha);
  w.u8(rec.dtype);
  w.u8(rec.quant_scheme);
  w.u8(rec.scale_format);
  w.u8(rec.zero_format);
  w.u32(rec.quant_group_size);
  w.u32(0);
  w.u64(rec.a_offset);
  w.u64(rec.a_size);
  w.u64(rec.b_offset);
  w.u64(rec.b_size);
  w.u64(rec.scales_offset);
  w.u64(rec.scales_size);
  w.u64(rec.zp_offset);
  w.u64(rec.zp_size);
  w.u32(rec.a_crc32c);
  w.u32(rec.b_crc32c);
  out = w.take();
  return true;
}

bool parse_adapter_target(ByteView in, AdapterTargetRec& out,
                          std::string* error) {
  if (in.size != kAdapterTargetRecSize) {
    return set_error(error, "bad_adapter", "adapter target record must be 96 bytes");
  }
  if (load_u32(in.data + 20) != 0) {
    return set_error(error, "invalid_reserved", "adapter target reserved field must be zero");
  }
  AdapterTargetRec rec;
  rec.tensor_id = load_u32(in.data + 0);
  rec.rank = load_u16(in.data + 4);
  rec.flags = load_u16(in.data + 6);
  rec.alpha = load_f32(in.data + 8);
  rec.dtype = in.data[12];
  rec.quant_scheme = in.data[13];
  rec.scale_format = in.data[14];
  rec.zero_format = in.data[15];
  rec.quant_group_size = load_u32(in.data + 16);
  rec.a_offset = load_u64(in.data + 24);
  rec.a_size = load_u64(in.data + 32);
  rec.b_offset = load_u64(in.data + 40);
  rec.b_size = load_u64(in.data + 48);
  rec.scales_offset = load_u64(in.data + 56);
  rec.scales_size = load_u64(in.data + 64);
  rec.zp_offset = load_u64(in.data + 72);
  rec.zp_size = load_u64(in.data + 80);
  rec.a_crc32c = load_u32(in.data + 88);
  rec.b_crc32c = load_u32(in.data + 92);
  out = rec;
  return true;
}

bool validate_adapter_target(
    const AdapterTargetRec& rec, const AdapterConfigRec& config,
    const AdapterDesc& desc, const StringIdValidator* /*string_validator*/,
    const AdapterTensorResolver* tensor_resolver, std::string* error) {
  return validate_target_common(rec, config, desc, tensor_resolver, error);
}

bool build_adapter_sections(const AdapterSetInput& input,
                            AdapterSections& out, std::string* error,
                            const StringIdValidator* string_validator,
                            const AdapterTensorResolver* tensor_resolver) {
  AdapterSetInput in = input;
  if (!validate_adapter_config(in.config, error)) return false;
  if (in.config.adapter_count != in.adapters.size()) {
    return set_error(error, "bad_adapter",
                     "config adapter_count must equal adapter record count");
  }
  std::sort(in.adapters.begin(), in.adapters.end(),
            [](const AdapterBuildDesc& a, const AdapterBuildDesc& b) {
              return a.rec.adapter_id < b.rec.adapter_id;
            });
  bool any_lora = false;
  uint64_t total_targets = 0;
  std::vector<uint32_t> seen_names;
  for (size_t i = 0; i < in.adapters.size(); ++i) {
    AdapterBuildDesc& ad = in.adapters[i];
    ad.rec.adapter_id = static_cast<uint32_t>(i);
    ad.rec.target_count = static_cast<uint32_t>(ad.targets.size());
    ad.rec.data_offset = 0;
    ad.rec.data_size =
        static_cast<uint64_t>(ad.rec.target_count) * kAdapterTargetRecSize;
    ad.rec.data_crc32c = 0;
    if (!validate_adapter_desc(ad.rec, string_validator, error)) return false;
    if (std::find(seen_names.begin(), seen_names.end(), ad.rec.name_str) !=
        seen_names.end()) {
      return set_error(error, "bad_adapter", "adapter name_str must be unique");
    }
    seen_names.push_back(ad.rec.name_str);
    if (ad.rec.kind == adapter_kind::kLora || ad.rec.kind == adapter_kind::kQlora) {
      any_lora = true;
    }
    total_targets += ad.targets.size();
    if (total_targets > (1u << 20)) {
      return set_error(error, "limit_exceeded", "total adapter targets exceed 2^20");
    }
    if (!ad.targets.empty()) {
      std::stable_sort(ad.targets.begin(), ad.targets.end(),
                       [](const AdapterBuildTarget& a, const AdapterBuildTarget& b) {
                         return a.rec.tensor_id < b.rec.tensor_id;
                       });
    }
  }
  if (any_lora) {
    if (in.config.default_rank < 1 || in.config.default_rank > 256) {
      return set_error(error, "bad_adapter",
                       "default_rank must be 1..256 when LoRA/QLoRA adapters exist");
    }
  } else if (in.config.default_rank != 0) {
    return set_error(error, "bad_adapter",
                     "default_rank must be 0 when no LoRA/QLoRA adapters exist");
  }

  ByteWriter data_writer;
  for (size_t ai = 0; ai < in.adapters.size(); ++ai) {
    AdapterBuildDesc& ad = in.adapters[ai];
    if (!data_writer.align_to(64)) {
      return set_error(error, "overflow", "adapter data alignment overflow");
    }
    const uint64_t region_start = data_writer.size();
    const uint64_t table_bytes =
        static_cast<uint64_t>(ad.targets.size()) * kAdapterTargetRecSize;
    uint64_t payload_cursor = 0;
    if (!align_up(region_start + table_bytes, 64u, payload_cursor)) {
      return set_error(error, "overflow", "adapter region layout overflow");
    }
    struct Placed {
      uint64_t a_off = 0, b_off = 0, s_off = 0, z_off = 0;
      uint32_t a_crc = 0, b_crc = 0;
    };
    std::vector<Placed> placed(ad.targets.size());
    for (size_t ti = 0; ti < ad.targets.size(); ++ti) {
      AdapterBuildTarget& t = ad.targets[ti];
      t.rec.a_size = static_cast<uint64_t>(t.a.size);
      t.rec.b_size = static_cast<uint64_t>(t.b.size);
      t.rec.scales_size = static_cast<uint64_t>(t.scales.size);
      t.rec.zp_size = static_cast<uint64_t>(t.zp.size);
      t.rec.a_offset = 0;
      t.rec.b_offset = 0;
      t.rec.scales_offset = 0;
      t.rec.zp_offset = 0;
      t.rec.a_crc32c = crc32c_bytes(t.a);
      t.rec.b_crc32c = crc32c_bytes(t.b);
      if (!validate_target_common(t.rec, in.config, ad.rec, tensor_resolver,
                                  error)) {
        return false;
      }
      if (t.rec.b_size == 0) t.rec.b_crc32c = 0;
      Placed p;
      p.a_crc = t.rec.a_crc32c;
      p.b_crc = t.rec.b_crc32c;
      auto place = [&](uint64_t size, uint64_t& off) -> bool {
        if (size == 0) {
          off = 0;
          return true;
        }
        off = (payload_cursor + 63u) & ~uint64_t{63u};
        if (!checked_add(off, size, payload_cursor)) return false;
        return true;
      };
      if (!place(t.a.size, p.a_off) || !place(t.b.size, p.b_off) ||
          !place(t.scales.size, p.s_off) || !place(t.zp.size, p.z_off)) {
        return set_error(error, "overflow", "adapter payload layout overflow");
      }
      t.rec.a_offset = p.a_off;
      t.rec.b_offset = p.b_off;
      t.rec.scales_offset = p.s_off;
      t.rec.zp_offset = p.z_off;
      placed[ti] = p;
    }
    uint64_t region_end = 0;
    if (!align_up(payload_cursor, 64u, region_end)) {
      return set_error(error, "overflow", "adapter region end overflow");
    }
    if (region_end > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
      return set_error(error, "limit_exceeded", "adapter data section too large");
    }
    // Serialize target table into a temporary region buffer.
    std::vector<uint8_t> region(static_cast<size_t>(region_end - region_start), 0);
    for (size_t ti = 0; ti < ad.targets.size(); ++ti) {
      std::vector<uint8_t> rec_bytes;
      if (!serialize_adapter_target(ad.targets[ti].rec, rec_bytes, error)) {
        return false;
      }
      std::memcpy(region.data() + ti * kAdapterTargetRecSize,
                  rec_bytes.data(), rec_bytes.size());
      const AdapterBuildTarget& t = ad.targets[ti];
      const Placed& p = placed[ti];
      auto copy_at = [&](uint64_t abs_off, ByteView bytes) {
        if (bytes.empty()) return;
        const uint64_t rel = abs_off - region_start;
        std::memcpy(region.data() + static_cast<size_t>(rel), bytes.data,
                    bytes.size);
      };
      copy_at(p.a_off, t.a);
      copy_at(p.b_off, t.b);
      copy_at(p.s_off, t.scales);
      copy_at(p.z_off, t.zp);
      // Ensure payloads are inside the region and do not overlap the table.
      (void)region_start;
    }
    for (size_t ti = 0; ti < ad.targets.size(); ++ti) {
      const AdapterBuildTarget& t = ad.targets[ti];
      const Placed& p = placed[ti];
      auto view_at = [&](uint64_t abs_off, uint64_t size) -> ByteView {
        if (size == 0) return ByteView();
        return ByteView(region.data() + (abs_off - region_start),
                        static_cast<size_t>(size));
      };
      ByteView av = view_at(p.a_off, t.rec.a_size);
      ByteView bv = view_at(p.b_off, t.rec.b_size);
      ByteView sv = view_at(p.s_off, t.rec.scales_size);
      ByteView zv = view_at(p.z_off, t.rec.zp_size);
      if (!validate_target_payloads(t.rec, in.config, ad.rec, av, bv, sv, zv,
                                    tensor_resolver, error)) {
        return false;
      }
    }
    ad.rec.data_offset = region_start;
    ad.rec.data_size = static_cast<uint64_t>(region.size());
    ad.rec.data_crc32c = crc32c_bytes(region.data(), region.size());
    if (!data_writer.align_to(64)) {
      return set_error(error, "overflow", "adapter data alignment overflow");
    }
    data_writer.bytes(region.data(), region.size());
  }
  std::vector<uint8_t> data_payload = data_writer.take();
  AdapterConfigRec config = in.config;
  config.data_size = static_cast<uint64_t>(data_payload.size());
  config.data_crc32c = crc32c_bytes(data_payload.data(), data_payload.size());

  std::vector<uint8_t> config_payload;
  if (!serialize_adapter_config(config, config_payload, error)) return false;
  ByteWriter dir_writer;
  for (const AdapterBuildDesc& ad : in.adapters) {
    std::vector<uint8_t> desc_bytes;
    if (!serialize_adapter_desc(ad.rec, desc_bytes, error)) return false;
    dir_writer.bytes(desc_bytes.data(), desc_bytes.size());
  }
  out.config = make_section(section_id::kAdapterConfig, section_kind::kAdapters,
                            0, 1, std::move(config_payload));
  out.directory = make_section(section_id::kAdapterDirectory,
                               section_kind::kAdapters, 0,
                               static_cast<uint64_t>(in.adapters.size()),
                               dir_writer.take());
  out.data = make_section(section_id::kAdapterData, section_kind::kAdapters,
                          section_flags::kBlob, 0, std::move(data_payload));
  return true;
}

bool decode_adapter_sections(ByteView config_payload,
                             ByteView directory_payload,
                             ByteView data_payload,
                             uint32_t directory_count,
                             DecodedAdapterSet& out,
                             std::string* error,
                             const StringIdValidator* string_validator,
                             const AdapterTensorResolver* tensor_resolver) {
  DecodedAdapterSet result;
  if (!parse_adapter_config(config_payload, result.config, error)) return false;
  if (directory_count != result.config.adapter_count) {
    return set_error(error, "bad_adapter",
                     "directory count must equal config adapter_count");
  }
  if (result.config.data_size != data_payload.size) {
    return set_error(error, "bad_adapter",
                     "config data_size does not equal section 138 size");
  }
  if (result.config.data_crc32c != crc32c_bytes(data_payload)) {
    return set_error(error, "bad_adapter",
                     "config data_crc32c does not match section 138 payload");
  }
  uint64_t expected_dir_bytes = 0;
  if (!checked_mul(result.config.adapter_count,
                   static_cast<uint64_t>(kAdapterDescSize),
                   expected_dir_bytes) ||
      expected_dir_bytes != directory_payload.size) {
    return set_error(error, "bad_adapter",
                     "section 137 payload size does not match adapter_count*128");
  }
  struct Region {
    uint64_t begin;
    uint64_t end;
  };
  std::vector<Region> adapter_regions;
  adapter_regions.reserve(result.config.adapter_count);
  uint64_t total_targets = 0;
  bool any_lora = false;
  std::vector<uint32_t> seen_names;
  result.adapters.resize(result.config.adapter_count);
  for (uint32_t i = 0; i < result.config.adapter_count; ++i) {
    ByteView desc_view;
    if (!directory_payload.sub(static_cast<size_t>(i) * kAdapterDescSize,
                               kAdapterDescSize, desc_view)) {
      return set_error(error, "bad_adapter", "adapter directory truncated");
    }
    DecodedAdapter& dec = result.adapters[i];
    if (!parse_adapter_desc(desc_view, dec.desc, error)) return false;
    if (dec.desc.adapter_id != i) {
      return set_error(error, "bad_adapter",
                       "adapter_id must be dense and equal record index");
    }
    if (!validate_adapter_desc(dec.desc, string_validator, error)) return false;
    if (std::find(seen_names.begin(), seen_names.end(), dec.desc.name_str) !=
        seen_names.end()) {
      return set_error(error, "bad_adapter", "adapter name_str must be unique");
    }
    seen_names.push_back(dec.desc.name_str);
    if (dec.desc.kind == adapter_kind::kLora ||
        dec.desc.kind == adapter_kind::kQlora) {
      any_lora = true;
    }
    if (dec.desc.kind == adapter_kind::kCustom &&
        (dec.desc.flags & adapter_desc_flags::kActive) != 0) {
      return set_error(error, "unsupported_feature",
                       "active custom adapter requires an extension not present");
    }
    total_targets += dec.desc.target_count;
    if (total_targets > (1u << 20)) {
      return set_error(error, "limit_exceeded", "total adapter targets exceed 2^20");
    }
    if (dec.desc.data_size == 0) {
      return set_error(error, "bad_adapter", "adapter region must be nonempty");
    }
    uint64_t region_end = 0;
    if (!checked_add(dec.desc.data_offset, dec.desc.data_size, region_end) ||
        region_end > data_payload.size) {
      return set_error(error, "bad_adapter", "adapter region exceeds section 138");
    }
    for (const Region& r : adapter_regions) {
      if (dec.desc.data_offset < r.end && r.begin < region_end) {
        return set_error(error, "bad_adapter", "adapter regions overlap");
      }
    }
    adapter_regions.push_back({dec.desc.data_offset, region_end});
    ByteView region_view;
    if (!data_payload.sub(static_cast<size_t>(dec.desc.data_offset),
                          static_cast<size_t>(dec.desc.data_size), region_view)) {
      return set_error(error, "bad_adapter", "adapter region slice failed");
    }
    if (crc32c_bytes(region_view) != dec.desc.data_crc32c) {
      return set_error(error, "bad_adapter", "adapter region CRC mismatch");
    }
    const uint64_t table_bytes =
        static_cast<uint64_t>(dec.desc.target_count) * kAdapterTargetRecSize;
    if (table_bytes > dec.desc.data_size) {
      return set_error(error, "bad_adapter", "adapter target table exceeds region");
    }
    dec.targets.resize(dec.desc.target_count);
    uint32_t last_tensor_id = 0;
    bool have_last = false;
    // Covered ranges within the region for gap zero-padding checks.
    std::vector<Region> covered;
    covered.push_back({dec.desc.data_offset, dec.desc.data_offset + table_bytes});
    for (uint32_t ti = 0; ti < dec.desc.target_count; ++ti) {
      ByteView rec_view;
      if (!data_payload.sub(
              static_cast<size_t>(dec.desc.data_offset +
                                  static_cast<uint64_t>(ti) * kAdapterTargetRecSize),
              kAdapterTargetRecSize, rec_view)) {
        return set_error(error, "bad_adapter", "adapter target record truncated");
      }
      (void)table_bytes;
      DecodedAdapterTarget& target = dec.targets[ti];
      if (!parse_adapter_target(rec_view, target.rec, error)) return false;
      if (have_last && target.rec.tensor_id < last_tensor_id) {
        return set_error(error, "bad_adapter",
                         "adapter target records must be sorted by tensor_id");
      }
      last_tensor_id = target.rec.tensor_id;
      have_last = true;
      if (!validate_target_common(target.rec, result.config, dec.desc,
                                  tensor_resolver, error)) {
        return false;
      }
      const uint64_t table_end = dec.desc.data_offset + table_bytes;
      auto check_region = [&](uint64_t off, uint64_t size, const char* name,
                              ByteView& view) -> bool {
        if (size == 0) {
          if (off != 0) {
            return set_error(error, "bad_adapter",
                             std::string(name) + " offset must be 0 when absent");
          }
          view = ByteView();
          return true;
        }
        uint64_t end = 0;
        if (!checked_add(off, size, end) ||
            off < table_end || end > dec.desc.data_offset + dec.desc.data_size ||
            off < dec.desc.data_offset) {
          return set_error(error, "bad_adapter",
                           std::string(name) + " region lies outside adapter region");
        }
        if ((off % 64u) != 0) {
          return set_error(error, "bad_adapter",
                           std::string(name) + " region must be 64-byte aligned");
        }
        for (const Region& r : covered) {
          if (off < r.end && r.begin < end) {
            return set_error(error, "bad_adapter",
                             std::string(name) + " region overlaps another region");
          }
        }
        covered.push_back({off, end});
        if (!data_payload.sub(static_cast<size_t>(off), static_cast<size_t>(size),
                              view)) {
          return set_error(error, "bad_adapter",
                           std::string(name) + " region slice failed");
        }
        return true;
      };
      if (!check_region(target.rec.a_offset, target.rec.a_size, "A", target.a) ||
          !check_region(target.rec.b_offset, target.rec.b_size, "B", target.b) ||
          !check_region(target.rec.scales_offset, target.rec.scales_size,
                        "scales", target.scales) ||
          !check_region(target.rec.zp_offset, target.rec.zp_size, "zp",
                        target.zp)) {
        return false;
      }
      if (!validate_target_payloads(target.rec, result.config, dec.desc,
                                    target.a, target.b, target.scales,
                                    target.zp, tensor_resolver, error)) {
        return false;
      }
    }
    // All bytes in the adapter region not belonging to the table or payloads
    // must be zero padding.
    std::sort(covered.begin(), covered.end(),
              [](const Region& a, const Region& b) { return a.begin < b.begin; });
    uint64_t cursor = dec.desc.data_offset;
    for (const Region& r : covered) {
      if (r.begin > cursor) {
        if (!all_zero(data_payload.data + static_cast<size_t>(cursor),
                      static_cast<size_t>(r.begin - cursor))) {
          return set_error(error, "bad_adapter",
                           "adapter region padding bytes must be zero");
        }
      }
      cursor = r.end;
    }
    if (cursor < dec.desc.data_offset + dec.desc.data_size) {
      if (!all_zero(data_payload.data + static_cast<size_t>(cursor),
                    static_cast<size_t>(dec.desc.data_offset +
                                        dec.desc.data_size - cursor))) {
        return set_error(error, "bad_adapter",
                         "adapter region trailing bytes must be zero");
      }
    }
  }
  if (any_lora) {
    if (result.config.default_rank < 1 || result.config.default_rank > 256) {
      return set_error(error, "bad_adapter",
                       "default_rank must be 1..256 when LoRA/QLoRA adapters exist");
    }
  } else if (result.config.default_rank != 0) {
    return set_error(error, "bad_adapter",
                     "default_rank must be 0 when no LoRA/QLoRA adapters exist");
  }
  out = std::move(result);
  return true;
}

bool decode_adapter_sections(const std::vector<RawSection>& sections,
                             DecodedAdapterSet& out, std::string* error,
                             const StringIdValidator* string_validator,
                             const AdapterTensorResolver* tensor_resolver) {
  const RawSection* config = find_raw_section(sections, section_id::kAdapterConfig);
  const RawSection* dir = find_raw_section(sections, section_id::kAdapterDirectory);
  const RawSection* data = find_raw_section(sections, section_id::kAdapterData);
  if (config == nullptr || dir == nullptr || data == nullptr) {
    return set_error(error, "bad_adapter",
                     "adapter sections 136, 137 and 138 must all be present");
  }
  if (config->kind != section_kind::kAdapters ||
      dir->kind != section_kind::kAdapters ||
      data->kind != section_kind::kAdapters) {
    return set_error(error, "bad_adapter", "adapter section kind must be 13");
  }
  if (config->count != 1) {
    return set_error(error, "bad_adapter", "adapter config count must be 1");
  }
  if ((dir->flags & section_flags::kBlob) != 0) {
    return set_error(error, "bad_adapter", "adapter directory must not be BLOB");
  }
  return decode_adapter_sections(config->payload, dir->payload, data->payload,
                                 static_cast<uint32_t>(dir->count), out, error,
                                 string_validator, tensor_resolver);
}

}  // namespace v3
}  // namespace qbin
