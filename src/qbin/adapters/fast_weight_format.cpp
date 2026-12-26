// SPDX-License-Identifier: MIT
//
// QWAN qbin v3 fast-weight section codecs (sections 144-146, Run 3 A25).

#include "fast_weight_format.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <utility>

namespace qbin {
namespace v3 {

namespace {

bool validate_fw_quant_metadata(uint16_t dtype, uint8_t scheme,
                                uint8_t scale_format, uint8_t zero_format,
                                uint32_t group_size, std::string* error) {
  if (!valid_dtype(dtype)) {
    return set_error(error, "bad_fast_weight", "invalid fast-weight dtype code");
  }
  if (scheme > 8) {
    return set_error(error, "bad_fast_weight", "unsupported fast-weight quant_scheme");
  }
  if (scheme == 0) {
    if (scale_format != 0 || zero_format != 0 || group_size != 0) {
      return set_error(error, "bad_fast_weight",
                       "unquantized fast weight must use zero scheme fields");
    }
    return true;
  }
  if (!(dtype == dtype::kI2 || dtype == dtype::kI3 || dtype == dtype::kI4 ||
        dtype == dtype::kI8 || dtype == dtype::kI16)) {
    return set_error(error, "bad_fast_weight",
                     "quantized fast-weight dtype must be i2/i3/i4/i8/i16");
  }
  const bool block_fp = scheme == 5;
  if (block_fp && dtype != dtype::kI8 && dtype != dtype::kI16) {
    return set_error(error, "bad_fast_weight", "block_fp requires i8/i16 storage");
  }
  if (block_fp) {
    if (scale_format > 2) {
      return set_error(error, "bad_fast_weight", "invalid block_fp scale_format");
    }
  } else if (scale_format > 1) {
    return set_error(error, "bad_fast_weight", "invalid fast-weight scale_format");
  }
  if (scheme >= 1 && scheme <= 4) {
    if (zero_format < 1 || zero_format > 3) {
      return set_error(error, "bad_fast_weight",
                       "affine fast-weight scheme requires zero_format 1..3");
    }
  } else if (block_fp) {
    if (zero_format > 3) {
      return set_error(error, "bad_fast_weight", "invalid zero_format");
    }
  } else if (zero_format != 0) {
    return set_error(error, "bad_fast_weight",
                     "symmetric fast-weight scheme must use zero_format 0");
  }
  if (scheme == 3 || scheme == 5 || scheme == 6) {
    if (!is_power_of_two(group_size) || group_size < 2 || group_size > 4096) {
      return set_error(error, "bad_fast_weight",
                       "quant_group_size must be power of two in [2,4096]");
    }
  } else if (group_size != 0) {
    return set_error(error, "bad_fast_weight",
                     "quant_group_size must be 0 for non-group schemes");
  }
  return true;
}

void effective_fw_quant(const FastWeightRec& rec,
                        const FastWeightConfigRec& config, uint16_t& dtype,
                        uint8_t& scheme, uint32_t& group) {
  dtype = rec.dtype == 0 ? static_cast<uint16_t>(config.default_dtype)
                         : rec.dtype;
  scheme = rec.quant_scheme == 0 ? static_cast<uint8_t>(config.default_quant_scheme)
                                 : rec.quant_scheme;
  group = rec.quant_group_size == 0 ? config.default_group_size
                                    : rec.quant_group_size;
}

bool fw_patch_shape(const FastWeightRec& rec, const FastWeightConfigRec& config,
                    const TensorShapeInfo& target_shape,
                    TensorShapeInfo& out_shape, QuantLayout& out_layout,
                    std::string* error) {
  uint16_t dtype = 0;
  uint8_t scheme = 0;
  uint32_t group = 0;
  effective_fw_quant(rec, config, dtype, scheme, group);
  TensorShapeInfo s;
  s.rank = target_shape.rank;
  for (uint8_t i = 0; i < 8; ++i) s.dims[i] = target_shape.dims[i];
  s.dtype = dtype;
  s.quant_scheme = scheme;
  s.quant_group_size = group;
  s.scale_format = rec.scale_format;
  s.zero_format = rec.zero_format;
  s.codec_flags = 0;
  if (scheme == 3 || scheme == 5 || scheme == 6) {
    s.quant_axis = static_cast<uint8_t>(s.rank - 1);
  } else if (scheme == 2 || scheme == 7) {
    if (target_shape.quant_axis >= s.rank) {
      return set_error(error, "bad_fast_weight",
                       "per-channel target quant_axis out of range");
    }
    s.quant_axis = target_shape.quant_axis;
  } else {
    s.quant_axis = 0;
  }
  if (rec.rank_override != 0 && rec.rank_override != s.rank) {
    return set_error(error, "bad_fast_weight",
                     "rank_override does not match target tensor rank");
  }
  if (!compute_tensor_layout(s, out_layout, error, "bad_fast_weight")) {
    return false;
  }
  out_shape = s;
  return true;
}

bool validate_fw_entry_common(
    const FastWeightRec& rec, const FastWeightConfigRec& config,
    const StringIdValidator* string_validator,
    const FastWeightTensorResolver* tensor_resolver,
    const FastWeightMoeResolver* moe_resolver, std::string* error) {
  if ((rec.flags & ~fast_weight_entry_flags::kKnownMask) != 0) {
    return set_error(error, "bad_fast_weight", "fast-weight reserved flag bits set");
  }
  if (rec.tensor_id == kUint32Max) {
    return set_error(error, "bad_fast_weight", "fast-weight tensor_id is invalid");
  }
  if (!check_string_id(string_validator, rec.name_str, "name_str", error, false)) {
    return false;
  }
  if (rec.rank_override > 8) {
    return set_error(error, "bad_fast_weight", "rank_override must be 0..8");
  }
  uint16_t dtype = 0;
  uint8_t scheme = 0;
  uint32_t group = 0;
  effective_fw_quant(rec, config, dtype, scheme, group);
  if (!validate_fw_quant_metadata(dtype, scheme, rec.scale_format,
                                  rec.zero_format, group, error)) {
    return false;
  }
  const bool quantized = (rec.flags & fast_weight_entry_flags::kQuantized) != 0;
  const bool has_scales = (rec.flags & fast_weight_entry_flags::kHasScales) != 0;
  const bool has_zp = (rec.flags & fast_weight_entry_flags::kHasZp) != 0;
  if (scheme == 0) {
    if (quantized || has_scales || has_zp || rec.scales_size != 0 ||
        rec.zp_size != 0) {
      return set_error(error, "bad_fast_weight",
                       "unquantized fast weight must not carry scales/zp");
    }
  } else {
    if (!quantized || !has_scales || rec.scales_size == 0) {
      return set_error(error, "bad_fast_weight",
                       "quantized fast weight requires scales");
    }
    if (scheme >= 1 && scheme <= 4) {
      if (!has_zp || rec.zp_size == 0) {
        return set_error(error, "bad_fast_weight",
                         "affine fast weight requires zero points");
      }
    } else if (scheme == 5) {
      if (rec.zero_format == 0) {
        if (has_zp || rec.zp_size != 0) {
          return set_error(error, "bad_fast_weight",
                           "symmetric block_fp must not carry zero points");
        }
      } else if (!has_zp || rec.zp_size == 0) {
        return set_error(error, "bad_fast_weight",
                         "block_fp with zero_format requires zero points");
      }
    } else if (has_zp || rec.zp_size != 0) {
      return set_error(error, "bad_fast_weight",
                       "symmetric scheme must not carry zero points");
    }
  }
  if (rec.data_size == 0) {
    return set_error(error, "bad_fast_weight", "fast-weight data_size must be > 0");
  }
  if ((rec.data_offset % 64u) != 0) {
    return set_error(error, "bad_fast_weight",
                     "fast-weight data_offset must be 64-byte aligned");
  }
  if (rec.scales_size == 0) {
    if (rec.scales_offset != 0 || rec.scales_crc32c != 0) {
      return set_error(error, "bad_fast_weight",
                       "absent fast-weight scales must have zero offset/CRC");
    }
  } else if ((rec.scales_offset % 64u) != 0) {
    return set_error(error, "bad_fast_weight",
                     "fast-weight scales_offset must be 64-byte aligned");
  }
  if (rec.zp_size == 0) {
    if (rec.zp_offset != 0 || rec.zp_crc32c != 0) {
      return set_error(error, "bad_fast_weight",
                       "absent fast-weight zp must have zero offset/CRC");
    }
  } else if ((rec.zp_offset % 64u) != 0) {
    return set_error(error, "bad_fast_weight",
                     "fast-weight zp_offset must be 64-byte aligned");
  }
  const bool per_expert =
      (rec.flags & fast_weight_entry_flags::kPerExpert) != 0;
  if (per_expert) {
    if (rec.expert_id == kUint32Max || rec.moe_layer_id == kUint32Max) {
      return set_error(error, "bad_fast_weight",
                       "per-expert entry requires valid expert_id and moe_layer_id");
    }
    if (moe_resolver != nullptr && *moe_resolver) {
      if (!(*moe_resolver)(rec.expert_id, rec.moe_layer_id, rec.tensor_id)) {
        return set_error(error, "bad_moe",
                         "fast-weight expert/layer does not match a MoE expert record");
      }
    }
  } else if (rec.moe_layer_id != kUint32Max) {
    return set_error(error, "bad_fast_weight",
                     "moe_layer_id must be UINT32_MAX when per_expert flag is clear");
  }
  if (tensor_resolver != nullptr && *tensor_resolver) {
    TensorShapeInfo shape;
    if (!(*tensor_resolver)(rec.tensor_id, shape)) {
      return set_error(error, "bad_fast_weight",
                       "fast-weight target tensor_id does not exist");
    }
    TensorShapeInfo ps;
    QuantLayout layout;
    if (!fw_patch_shape(rec, config, shape, ps, layout, error)) return false;
    if (rec.data_size != layout.data_bytes) {
      return set_error(error, "bad_fast_weight",
                       "fast-weight data_size does not match target shape/dtype");
    }
    const uint64_t expected_scales =
        layout.has_scales ? layout.scale_count * layout.scale_width : 0;
    if (rec.scales_size != expected_scales) {
      return set_error(error, "bad_fast_weight",
                       "fast-weight scales_size does not match target layout");
    }
    const uint64_t expected_zp =
        layout.has_zero_points ? layout.zero_count * layout.zero_width : 0;
    if (rec.zp_size != expected_zp) {
      return set_error(error, "bad_fast_weight",
                       "fast-weight zp_size does not match target layout");
    }
  }
  return true;
}

bool validate_fw_payload_values(const FastWeightRec& rec,
                                const FastWeightConfigRec& config,
                                ByteView data, ByteView scales, ByteView zp,
                                const FastWeightTensorResolver* tensor_resolver,
                                std::string* error) {
  if (data.size != rec.data_size || scales.size != rec.scales_size ||
      zp.size != rec.zp_size) {
    return set_error(error, "bad_fast_weight",
                     "fast-weight payload view size mismatch");
  }
  if (crc32c_bytes(data) != rec.data_crc32c) {
    return set_error(error, "bad_fast_weight", "fast-weight data CRC mismatch");
  }
  if (rec.scales_size != 0 && crc32c_bytes(scales) != rec.scales_crc32c) {
    return set_error(error, "bad_fast_weight", "fast-weight scales CRC mismatch");
  }
  if (rec.zp_size != 0 && crc32c_bytes(zp) != rec.zp_crc32c) {
    return set_error(error, "bad_fast_weight", "fast-weight zp CRC mismatch");
  }
  if (tensor_resolver != nullptr && *tensor_resolver) {
    TensorShapeInfo shape;
    if (!(*tensor_resolver)(rec.tensor_id, shape)) return true;
    TensorShapeInfo ps;
    QuantLayout layout;
    if (!fw_patch_shape(rec, config, shape, ps, layout, error)) return false;
    if (!validate_quant_payload(ps, scales, zp, error, "bad_fast_weight")) {
      return false;
    }
  }
  return true;
}

}  // namespace

bool serialize_fast_weight_config(const FastWeightConfigRec& rec,
                                  std::vector<uint8_t>& out,
                                  std::string* error) {
  if (!validate_fast_weight_config(rec, error)) return false;
  ByteWriter w(kFastWeightConfigSize);
  w.bytes(reinterpret_cast<const uint8_t*>("QFWC"), 4);
  w.u16(kFastWeightConfigVersion);
  w.u16(rec.flags);
  w.u32(rec.entry_count);
  w.u32(rec.model_config_crc32c);
  w.u32(rec.model_fingerprint);
  w.u32(rec.default_dtype);
  w.u32(rec.default_quant_scheme);
  w.u32(rec.default_group_size);
  w.u64(rec.data_size);
  w.u32(rec.data_crc32c);
  w.u32(0);
  w.u64(rec.created_unix);
  w.u64(0);
  out = w.take();
  return true;
}

bool validate_fast_weight_config(const FastWeightConfigRec& rec,
                                 std::string* error) {
  if ((rec.flags & ~fast_weight_config_flags::kKnownMask) != 0) {
    return set_error(error, "bad_fast_weight",
                     "fast-weight config reserved flag bits set");
  }
  if (rec.entry_count > (1u << 24)) {
    return set_error(error, "limit_exceeded",
                     "fast-weight entry count exceeds 2^24");
  }
  if (rec.default_dtype > 0xFFFFu ||
      !valid_dtype(static_cast<uint16_t>(rec.default_dtype))) {
    return set_error(error, "bad_fast_weight", "invalid default_dtype");
  }
  if (rec.default_quant_scheme > 8) {
    return set_error(error, "bad_fast_weight", "invalid default_quant_scheme");
  }
  if (rec.default_quant_scheme == 0) {
    if (rec.default_group_size != 0) {
      return set_error(error, "bad_fast_weight",
                       "default_group_size must be 0 for unquantized default");
    }
  } else {
    const uint16_t dt = static_cast<uint16_t>(rec.default_dtype);
    if (!(dt == dtype::kI2 || dt == dtype::kI3 || dt == dtype::kI4 ||
          dt == dtype::kI8 || dt == dtype::kI16)) {
      return set_error(error, "bad_fast_weight",
                       "quantized default_dtype must be i2/i3/i4/i8/i16");
    }
    if (rec.default_quant_scheme == 5 && dt != dtype::kI8 && dt != dtype::kI16) {
      return set_error(error, "bad_fast_weight", "block_fp default requires i8/i16");
    }
    if (rec.default_quant_scheme == 3 || rec.default_quant_scheme == 5 ||
        rec.default_quant_scheme == 6) {
      if (!is_power_of_two(rec.default_group_size) ||
          rec.default_group_size < 2 || rec.default_group_size > 4096) {
        return set_error(error, "bad_fast_weight",
                         "default_group_size must be power of two in [2,4096]");
      }
    } else if (rec.default_group_size != 0) {
      return set_error(error, "bad_fast_weight",
                       "default_group_size must be 0 for non-group schemes");
    }
  }
  return true;
}

bool parse_fast_weight_config(ByteView in, FastWeightConfigRec& out,
                              std::string* error) {
  if (in.size != kFastWeightConfigSize) {
    return set_error(error, "bad_fast_weight", "fast-weight config must be 64 bytes");
  }
  if (std::memcmp(in.data, "QFWC", 4) != 0) {
    return set_error(error, "bad_magic", "fast-weight config magic is not QFWC");
  }
  if (load_u16(in.data + 4) != kFastWeightConfigVersion) {
    return set_error(error, "unsupported_version",
                     "unsupported fast-weight config version");
  }
  if (load_u32(in.data + 44) != 0 || load_u64(in.data + 56) != 0) {
    return set_error(error, "invalid_reserved",
                     "fast-weight config reserved fields must be zero");
  }
  FastWeightConfigRec rec;
  rec.flags = load_u16(in.data + 6);
  rec.entry_count = load_u32(in.data + 8);
  rec.model_config_crc32c = load_u32(in.data + 12);
  rec.model_fingerprint = load_u32(in.data + 16);
  rec.default_dtype = load_u32(in.data + 20);
  rec.default_quant_scheme = load_u32(in.data + 24);
  rec.default_group_size = load_u32(in.data + 28);
  rec.data_size = load_u64(in.data + 32);
  rec.data_crc32c = load_u32(in.data + 40);
  rec.created_unix = load_u64(in.data + 48);
  if (!validate_fast_weight_config(rec, error)) return false;
  out = rec;
  return true;
}

bool serialize_fast_weight_rec(const FastWeightRec& rec,
                               std::vector<uint8_t>& out,
                               std::string* error) {
  if ((rec.flags & ~fast_weight_entry_flags::kKnownMask) != 0) {
    return set_error(error, "bad_fast_weight", "fast-weight reserved flag bits set");
  }
  ByteWriter w(kFastWeightRecSize);
  w.u32(rec.entry_id);
  w.u32(rec.tensor_id);
  w.u32(rec.name_str);
  w.u16(rec.flags);
  w.u16(rec.dtype);
  w.u8(rec.quant_scheme);
  w.u8(rec.scale_format);
  w.u8(rec.zero_format);
  w.u8(rec.rank_override);
  w.u32(rec.quant_group_size);
  w.u64(rec.step_id);
  w.u64(rec.expiry_unix);
  w.u64(rec.data_offset);
  w.u64(rec.data_size);
  w.u64(rec.scales_offset);
  w.u64(rec.scales_size);
  w.u64(rec.zp_offset);
  w.u64(rec.zp_size);
  w.u32(rec.data_crc32c);
  w.u32(rec.scales_crc32c);
  w.u32(rec.zp_crc32c);
  w.u32(rec.expert_id);
  w.u32(rec.moe_layer_id);
  w.u32(0);
  w.u64(0);
  w.u64(0);
  w.u64(0);
  w.u64(0);
  w.u64(0);
  w.u64(0);
  out = w.take();
  return true;
}

bool parse_fast_weight_rec(ByteView in, FastWeightRec& out,
                           std::string* error) {
  if (in.size != kFastWeightRecSize) {
    return set_error(error, "bad_fast_weight", "fast-weight record must be 160 bytes");
  }
  if (load_u32(in.data + 108) != 0 || !all_zero(in.data + 112, 48)) {
    return set_error(error, "invalid_reserved",
                     "fast-weight record reserved fields must be zero");
  }
  FastWeightRec rec;
  rec.entry_id = load_u32(in.data + 0);
  rec.tensor_id = load_u32(in.data + 4);
  rec.name_str = load_u32(in.data + 8);
  rec.flags = load_u16(in.data + 12);
  rec.dtype = load_u16(in.data + 14);
  rec.quant_scheme = in.data[16];
  rec.scale_format = in.data[17];
  rec.zero_format = in.data[18];
  rec.rank_override = in.data[19];
  rec.quant_group_size = load_u32(in.data + 20);
  rec.step_id = load_u64(in.data + 24);
  rec.expiry_unix = load_u64(in.data + 32);
  rec.data_offset = load_u64(in.data + 40);
  rec.data_size = load_u64(in.data + 48);
  rec.scales_offset = load_u64(in.data + 56);
  rec.scales_size = load_u64(in.data + 64);
  rec.zp_offset = load_u64(in.data + 72);
  rec.zp_size = load_u64(in.data + 80);
  rec.data_crc32c = load_u32(in.data + 88);
  rec.scales_crc32c = load_u32(in.data + 92);
  rec.zp_crc32c = load_u32(in.data + 96);
  rec.expert_id = load_u32(in.data + 100);
  rec.moe_layer_id = load_u32(in.data + 104);
  out = rec;
  return true;
}

bool validate_fast_weight_entry(
    const FastWeightRec& rec, const FastWeightConfigRec& config,
    const StringIdValidator* string_validator,
    const FastWeightTensorResolver* tensor_resolver,
    const FastWeightMoeResolver* moe_resolver, std::string* error) {
  return validate_fw_entry_common(rec, config, string_validator,
                                  tensor_resolver, moe_resolver, error);
}

bool build_fast_weight_sections(const FastWeightSetInput& input,
                                FastWeightSections& out, std::string* error,
                                const StringIdValidator* string_validator,
                                const FastWeightTensorResolver* tensor_resolver,
                                const FastWeightMoeResolver* moe_resolver) {
  FastWeightConfigRec config = input.config;
  config.entry_count = static_cast<uint32_t>(input.entries.size());
  if (!validate_fast_weight_config(config, error)) return false;
  std::vector<FastWeightBuildEntry> entries = input.entries;
  std::stable_sort(entries.begin(), entries.end(),
                   [](const FastWeightBuildEntry& a,
                      const FastWeightBuildEntry& b) {
                     return a.rec.entry_id < b.rec.entry_id;
                   });
  // Validate entries before laying out data.
  for (size_t i = 0; i < entries.size(); ++i) {
    FastWeightBuildEntry& e = entries[i];
    e.rec.entry_id = static_cast<uint32_t>(i);
    e.rec.data_size = static_cast<uint64_t>(e.data.size);
    e.rec.scales_size = static_cast<uint64_t>(e.scales.size);
    e.rec.zp_size = static_cast<uint64_t>(e.zp.size);
    e.rec.data_offset = 0;
    e.rec.scales_offset = 0;
    e.rec.zp_offset = 0;
    e.rec.data_crc32c = crc32c_bytes(e.data);
    e.rec.scales_crc32c = crc32c_bytes(e.scales);
    e.rec.zp_crc32c = crc32c_bytes(e.zp);
    if (!validate_fw_entry_common(e.rec, config, string_validator,
                                  tensor_resolver, moe_resolver, error)) {
      return false;
    }
    if (!validate_fw_payload_values(e.rec, config, e.data, e.scales, e.zp,
                                    tensor_resolver, error)) {
      return false;
    }
  }
  // Section 146 layout.
  ByteWriter data_writer;
  for (FastWeightBuildEntry& e : entries) {
    if (!data_writer.align_to(64)) {
      return set_error(error, "overflow", "fast-weight data alignment overflow");
    }
    e.rec.data_offset = data_writer.size();
    data_writer.bytes(e.data);
    if (e.rec.scales_size != 0) {
      if (!data_writer.align_to(64)) {
        return set_error(error, "overflow", "fast-weight scales alignment overflow");
      }
      e.rec.scales_offset = data_writer.size();
      data_writer.bytes(e.scales);
    }
    if (e.rec.zp_size != 0) {
      if (!data_writer.align_to(64)) {
        return set_error(error, "overflow", "fast-weight zp alignment overflow");
      }
      e.rec.zp_offset = data_writer.size();
      data_writer.bytes(e.zp);
    }
  }
  std::vector<uint8_t> data_payload = data_writer.take();
  config.data_size = static_cast<uint64_t>(data_payload.size());
  config.data_crc32c = crc32c_bytes(data_payload.data(), data_payload.size());
  std::vector<uint8_t> config_payload;
  if (!serialize_fast_weight_config(config, config_payload, error)) return false;
  ByteWriter dir_writer;
  for (const FastWeightBuildEntry& e : entries) {
    std::vector<uint8_t> rec_bytes;
    if (!serialize_fast_weight_rec(e.rec, rec_bytes, error)) return false;
    dir_writer.bytes(rec_bytes.data(), rec_bytes.size());
  }
  out = FastWeightSections();
  out.config = make_section(section_id::kFastWeightConfig,
                            section_kind::kFastWeights, 0, 1,
                            std::move(config_payload));
  out.directory = make_section(section_id::kFastWeightDirectory,
                               section_kind::kFastWeights, 0,
                               static_cast<uint64_t>(entries.size()),
                               dir_writer.take());
  if (config.entry_count != 0 || !data_payload.empty()) {
    out.has_data = true;
    out.data = make_section(section_id::kFastWeightData,
                            section_kind::kFastWeights, section_flags::kBlob,
                            0, data_payload);
  }
  return true;
}

bool decode_fast_weight_sections(ByteView config_payload,
                                 ByteView directory_payload,
                                 bool has_data_section,
                                 ByteView data_payload,
                                 uint32_t directory_count,
                                 DecodedFastWeightSet& out,
                                 std::string* error,
                                 const StringIdValidator* string_validator,
                                 const FastWeightTensorResolver* tensor_resolver,
                                 const FastWeightMoeResolver* moe_resolver) {
  DecodedFastWeightSet result;
  if (!parse_fast_weight_config(config_payload, result.config, error)) {
    return false;
  }
  if (directory_count != result.config.entry_count) {
    return set_error(error, "bad_fast_weight",
                     "directory count must equal config entry_count");
  }
  if (result.config.entry_count > 0 && !has_data_section) {
    return set_error(error, "bad_fast_weight",
                     "section 146 is required when entry_count > 0");
  }
  if (!has_data_section) {
    if (result.config.data_size != 0 || result.config.data_crc32c != 0) {
      return set_error(error, "bad_fast_weight",
                       "absent section 146 requires zero data_size and data_crc32c");
    }
  } else {
    if (result.config.data_size != data_payload.size) {
      return set_error(error, "bad_fast_weight",
                       "config data_size does not equal section 146 size");
    }
    if (result.config.data_crc32c != crc32c_bytes(data_payload)) {
      return set_error(error, "bad_fast_weight",
                       "config data_crc32c does not match section 146 payload");
    }
  }
  uint64_t expected_dir_bytes = 0;
  if (!checked_mul(result.config.entry_count,
                   static_cast<uint64_t>(kFastWeightRecSize),
                   expected_dir_bytes) ||
      expected_dir_bytes != directory_payload.size) {
    return set_error(error, "bad_fast_weight",
                     "section 145 payload size does not match entry_count*160");
  }
  struct Region {
    uint64_t begin;
    uint64_t end;
  };
  std::vector<Region> regs;
  struct TensorStepKey {
    uint32_t tensor_id;
    uint64_t step_id;
    bool operator<(const TensorStepKey& o) const {
      if (tensor_id != o.tensor_id) return tensor_id < o.tensor_id;
      return step_id < o.step_id;
    }
    bool operator==(const TensorStepKey& o) const {
      return tensor_id == o.tensor_id && step_id == o.step_id;
    }
  };
  std::vector<TensorStepKey> keys;
  result.entries.resize(result.config.entry_count);
  for (uint32_t i = 0; i < result.config.entry_count; ++i) {
    ByteView rec_view;
    if (!directory_payload.sub(static_cast<size_t>(i) * kFastWeightRecSize,
                               kFastWeightRecSize, rec_view)) {
      return set_error(error, "bad_fast_weight", "fast-weight directory truncated");
    }
    DecodedFastWeightEntry& dec = result.entries[i];
    if (!parse_fast_weight_rec(rec_view, dec.rec, error)) return false;
    if (dec.rec.entry_id != i) {
      return set_error(error, "bad_fast_weight",
                       "entry_id must be dense and equal record index");
    }
    if (!validate_fw_entry_common(dec.rec, result.config, string_validator,
                                  tensor_resolver, moe_resolver, error)) {
      return false;
    }
    TensorStepKey key{dec.rec.tensor_id, dec.rec.step_id};
    if (std::find(keys.begin(), keys.end(), key) != keys.end()) {
      return set_error(error, "bad_fast_weight",
                       "duplicate (tensor_id, step_id) fast-weight entry");
    }
    keys.push_back(key);
    auto check_region = [&](uint64_t off, uint64_t size, const char* name,
                            ByteView& view) -> bool {
      if (size == 0) {
        view = ByteView();
        return true;
      }
      uint64_t end = 0;
      if (!checked_add(off, size, end) || end > data_payload.size) {
        return set_error(error, "bad_fast_weight",
                         std::string(name) + " region exceeds section 146");
      }
      if ((off % 64u) != 0) {
        return set_error(error, "bad_fast_weight",
                         std::string(name) + " region not 64-byte aligned");
      }
      for (const Region& r : regs) {
        if (off < r.end && r.begin < end) {
          return set_error(error, "bad_fast_weight",
                           std::string(name) + " region overlaps another region");
        }
      }
      regs.push_back({off, end});
      if (!data_payload.sub(static_cast<size_t>(off), static_cast<size_t>(size),
                            view)) {
        return set_error(error, "bad_fast_weight",
                         std::string(name) + " region slice failed");
      }
      return true;
    };
    if (!check_region(dec.rec.data_offset, dec.rec.data_size, "data", dec.data) ||
        !check_region(dec.rec.scales_offset, dec.rec.scales_size, "scales",
                      dec.scales) ||
        !check_region(dec.rec.zp_offset, dec.rec.zp_size, "zp", dec.zp)) {
      return false;
    }
    if (!validate_fw_payload_values(dec.rec, result.config, dec.data,
                                    dec.scales, dec.zp, tensor_resolver,
                                    error)) {
      return false;
    }
  }
  // Ensure zero padding across all gaps in section 146.
  std::sort(regs.begin(), regs.end(),
            [](const Region& a, const Region& b) { return a.begin < b.begin; });
  uint64_t cursor = 0;
  for (const Region& r : regs) {
    if (r.begin > cursor) {
      if (!all_zero(data_payload.data + static_cast<size_t>(cursor),
                    static_cast<size_t>(r.begin - cursor))) {
        return set_error(error, "bad_fast_weight",
                         "section 146 padding bytes must be zero");
      }
    }
    cursor = r.end;
  }
  if (cursor < data_payload.size) {
    if (!all_zero(data_payload.data + static_cast<size_t>(cursor),
                  data_payload.size - static_cast<size_t>(cursor))) {
      return set_error(error, "bad_fast_weight",
                       "section 146 trailing bytes must be zero");
    }
  }
  out = std::move(result);
  return true;
}

bool decode_fast_weight_sections(const std::vector<RawSection>& sections,
                                 DecodedFastWeightSet& out, std::string* error,
                                 const StringIdValidator* string_validator,
                                 const FastWeightTensorResolver* tensor_resolver,
                                 const FastWeightMoeResolver* moe_resolver) {
  const RawSection* config =
      find_raw_section(sections, section_id::kFastWeightConfig);
  const RawSection* dir =
      find_raw_section(sections, section_id::kFastWeightDirectory);
  const RawSection* data =
      find_raw_section(sections, section_id::kFastWeightData);
  if (config == nullptr || dir == nullptr) {
    return set_error(error, "bad_fast_weight",
                     "fast-weight sections 144 and 145 must both be present");
  }
  if (config->kind != section_kind::kFastWeights ||
      dir->kind != section_kind::kFastWeights) {
    return set_error(error, "bad_fast_weight",
                     "fast-weight config/directory section kind must be 14");
  }
  if (config->count != 1) {
    return set_error(error, "bad_fast_weight", "fast-weight config count must be 1");
  }
  if (data != nullptr && data->kind != section_kind::kFastWeights) {
    return set_error(error, "bad_fast_weight",
                     "fast-weight data section kind must be 14");
  }
  ByteView data_view = data != nullptr ? data->payload : ByteView();
  return decode_fast_weight_sections(
      config->payload, dir->payload, data != nullptr, data_view,
      static_cast<uint32_t>(dir->count), out, error, string_validator,
      tensor_resolver, moe_resolver);
}

}  // namespace v3
}  // namespace qbin
