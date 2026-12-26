// SPDX-License-Identifier: MIT
//
// QWAN qbin v3 fast-weight sections 144-146 (Run 3, A25).
//
// Normative layouts follow docs/spec/qbin-v3.md section 18:
//   * section 144 FastWeightConfigRec (64 B, magic "QFWC");
//   * section 145 FastWeightRec records (160 B), dense entry_id == index;
//   * section 146 FastWeightData raw blob with 64-byte-aligned non-overlapping
//     data/scales/zero-point regions and zero padding.
//
// The runtime policy enums in src/train/fastweights/fastweight_types.hpp are
// not stored in these wire records; only the spec flags/quant metadata are.

#ifndef QWAN_QBIN_V3_FAST_WEIGHT_FORMAT_HPP
#define QWAN_QBIN_V3_FAST_WEIGHT_FORMAT_HPP

#include "payload.hpp"
#include "wire.hpp"

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace qbin {
namespace v3 {

constexpr uint32_t kFastWeightConfigSize = 64;
constexpr uint32_t kFastWeightRecSize = 160;
constexpr uint16_t kFastWeightConfigMagic = 0x43574651u;  // "QFWC" LE
constexpr uint16_t kFastWeightConfigVersion = 1;

namespace fast_weight_config_flags {
constexpr uint16_t kEphemeral = 1u << 0;
constexpr uint16_t kQuantizedDefault = 1u << 1;
constexpr uint16_t kPerExpert = 1u << 2;
constexpr uint16_t kHasExpiry = 1u << 3;
constexpr uint16_t kDeterministic = 1u << 4;
constexpr uint16_t kKnownMask = 0x001Fu;
}  // namespace fast_weight_config_flags

namespace fast_weight_entry_flags {
constexpr uint16_t kActive = 1u << 0;
constexpr uint16_t kEphemeral = 1u << 1;
constexpr uint16_t kPinned = 1u << 2;
constexpr uint16_t kQuantized = 1u << 3;
constexpr uint16_t kHasScales = 1u << 4;
constexpr uint16_t kHasZp = 1u << 5;
constexpr uint16_t kPerExpert = 1u << 6;
constexpr uint16_t kTrainable = 1u << 7;
constexpr uint16_t kKnownMask = 0x00FFu;
}  // namespace fast_weight_entry_flags

struct FastWeightConfigRec {
  uint16_t flags = 0;
  uint32_t entry_count = 0;
  uint32_t model_config_crc32c = 0;
  uint32_t model_fingerprint = 0;
  uint32_t default_dtype = 0;
  uint32_t default_quant_scheme = 0;
  uint32_t default_group_size = 0;
  uint64_t data_size = 0;
  uint32_t data_crc32c = 0;
  uint64_t created_unix = 0;
};

struct FastWeightRec {
  uint32_t entry_id = 0;
  uint32_t tensor_id = 0;
  uint32_t name_str = 0;
  uint16_t flags = 0;
  uint16_t dtype = 0;  // 0 = inherit config default
  uint8_t quant_scheme = 0;  // 0 = inherit config default
  uint8_t scale_format = 0;
  uint8_t zero_format = 0;
  uint8_t rank_override = 0;
  uint32_t quant_group_size = 0;  // 0 = inherit config default
  uint64_t step_id = 0;
  uint64_t expiry_unix = 0;
  uint64_t data_offset = 0;
  uint64_t data_size = 0;
  uint64_t scales_offset = 0;
  uint64_t scales_size = 0;
  uint64_t zp_offset = 0;
  uint64_t zp_size = 0;
  uint32_t data_crc32c = 0;
  uint32_t scales_crc32c = 0;
  uint32_t zp_crc32c = 0;
  uint32_t expert_id = kUint32Max;
  uint32_t moe_layer_id = kUint32Max;
};

using FastWeightTensorResolver =
    std::function<bool(uint32_t tensor_id, TensorShapeInfo& out)>;
// Optional MoE cross-reference validator for per-expert entries.
using FastWeightMoeResolver =
    std::function<bool(uint32_t expert_id, uint32_t moe_layer_id,
                       uint32_t tensor_id)>;

bool serialize_fast_weight_config(const FastWeightConfigRec& rec,
                                  std::vector<uint8_t>& out,
                                  std::string* error = nullptr);
bool parse_fast_weight_config(ByteView in, FastWeightConfigRec& out,
                              std::string* error = nullptr);
bool validate_fast_weight_config(const FastWeightConfigRec& rec,
                                 std::string* error = nullptr);

bool serialize_fast_weight_rec(const FastWeightRec& rec,
                               std::vector<uint8_t>& out,
                               std::string* error = nullptr);
bool parse_fast_weight_rec(ByteView in, FastWeightRec& out,
                           std::string* error = nullptr);

struct FastWeightBuildEntry {
  FastWeightRec rec;
  ByteView data;
  ByteView scales;
  ByteView zp;
};

struct FastWeightSetInput {
  FastWeightConfigRec config;
  std::vector<FastWeightBuildEntry> entries;
};

struct FastWeightSections {
  EncodedSection config;
  EncodedSection directory;
  EncodedSection data;
  bool has_data = false;
};

struct DecodedFastWeightEntry {
  FastWeightRec rec;
  ByteView data;
  ByteView scales;
  ByteView zp;
};

struct DecodedFastWeightSet {
  FastWeightConfigRec config;
  std::vector<DecodedFastWeightEntry> entries;
};

bool validate_fast_weight_entry(
    const FastWeightRec& rec, const FastWeightConfigRec& config,
    const StringIdValidator* string_validator,
    const FastWeightTensorResolver* tensor_resolver,
    const FastWeightMoeResolver* moe_resolver, std::string* error = nullptr);

bool build_fast_weight_sections(const FastWeightSetInput& input,
                                FastWeightSections& out,
                                std::string* error = nullptr,
                                const StringIdValidator* string_validator = nullptr,
                                const FastWeightTensorResolver* tensor_resolver = nullptr,
                                const FastWeightMoeResolver* moe_resolver = nullptr);

bool decode_fast_weight_sections(ByteView config_payload,
                                 ByteView directory_payload,
                                 bool has_data_section,
                                 ByteView data_payload,
                                 uint32_t directory_count,
                                 DecodedFastWeightSet& out,
                                 std::string* error = nullptr,
                                 const StringIdValidator* string_validator = nullptr,
                                 const FastWeightTensorResolver* tensor_resolver = nullptr,
                                 const FastWeightMoeResolver* moe_resolver = nullptr);

bool decode_fast_weight_sections(const std::vector<RawSection>& sections,
                                 DecodedFastWeightSet& out,
                                 std::string* error = nullptr,
                                 const StringIdValidator* string_validator = nullptr,
                                 const FastWeightTensorResolver* tensor_resolver = nullptr,
                                 const FastWeightMoeResolver* moe_resolver = nullptr);

}  // namespace v3
}  // namespace qbin

#endif  // QWAN_QBIN_V3_FAST_WEIGHT_FORMAT_HPP
