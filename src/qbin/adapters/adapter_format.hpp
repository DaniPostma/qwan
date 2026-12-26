// SPDX-License-Identifier: MIT
//
// QWAN qbin v3 adapter sections 136-138 (Run 3, A25).
//
// Normative layouts follow docs/spec/qbin-v3.md section 17:
//   * section 136 AdapterConfig: 64-byte AdapterConfigRec, magic "QADC";
//   * section 137 AdapterDirectory: 128-byte AdapterDesc records, dense
//     adapter_id == record index, sorted ascending;
//   * section 138 AdapterData: raw blob holding, for each adapter, an embedded
//     table of 96-byte AdapterTargetRec records followed by 64-byte-aligned
//     patch/scale/zero-point regions and zero padding.
//
// Patch quantisation metadata follows section 11.4. All region CRCs are
// CRC32C; non-overlap/alignment/zero-padding are validated against section
// 138. Optional callbacks let the container reader supply string-pool ID
// validation and target tensor shapes (TensorDirectory) for deep geometry
// validation.

#ifndef QWAN_QBIN_V3_ADAPTER_FORMAT_HPP
#define QWAN_QBIN_V3_ADAPTER_FORMAT_HPP

#include "payload.hpp"
#include "wire.hpp"

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace qbin {
namespace v3 {

constexpr uint32_t kAdapterConfigRecSize = 64;
constexpr uint32_t kAdapterDescSize = 128;
constexpr uint32_t kAdapterTargetRecSize = 96;
constexpr uint16_t kAdapterConfigMagic = 0x43444151u;  // "QADC" LE

constexpr uint16_t kAdapterConfigVersion = 1;

namespace adapter_config_flags {
constexpr uint16_t kLora = 1u << 0;
constexpr uint16_t kQlora = 1u << 1;
constexpr uint16_t kPrefix = 1u << 2;
constexpr uint16_t kControlVector = 1u << 3;
constexpr uint16_t kEmbeddingPatch = 1u << 4;
constexpr uint16_t kTrainedMetadata = 1u << 5;
constexpr uint16_t kKnownMask = 0x003Fu;
}  // namespace adapter_config_flags

namespace adapter_kind {
constexpr uint16_t kLora = 0;
constexpr uint16_t kQlora = 1;
constexpr uint16_t kPrefix = 2;
constexpr uint16_t kControlVector = 3;
constexpr uint16_t kEmbeddingPatch = 4;
constexpr uint16_t kCustom = 5;
constexpr uint16_t kMax = 5;
}  // namespace adapter_kind

namespace adapter_desc_flags {
constexpr uint16_t kActive = 1u << 0;
constexpr uint16_t kFrozen = 1u << 1;
constexpr uint16_t kMergeable = 1u << 2;
constexpr uint16_t kHasQuantScales = 1u << 3;
constexpr uint16_t kPerExpert = 1u << 4;
constexpr uint16_t kKnownMask = 0x001Fu;
}  // namespace adapter_desc_flags

namespace adapter_target_flags {
constexpr uint16_t kIsLora = 1u << 0;
constexpr uint16_t kIsBias = 1u << 1;
constexpr uint16_t kHasScales = 1u << 2;
constexpr uint16_t kQuantized = 1u << 3;
constexpr uint16_t kPerExpert = 1u << 4;
constexpr uint16_t kIsDelta = 1u << 5;
constexpr uint16_t kInheritQuantDefaults = 1u << 6;
constexpr uint16_t kKnownMask = 0x007Fu;
}  // namespace adapter_target_flags

struct AdapterConfigRec {
  uint16_t flags = 0;
  uint32_t adapter_count = 0;
  uint32_t model_config_crc32c = 0;
  uint32_t model_fingerprint = 0;
  uint16_t default_rank = 0;
  float default_alpha = 1.0f;
  float default_dropout = 0.0f;
  uint64_t data_size = 0;
  uint32_t data_crc32c = 0;
  uint64_t created_unix = 0;
};

struct AdapterDesc {
  uint32_t adapter_id = 0;
  uint32_t name_str = 0;
  uint16_t kind = adapter_kind::kLora;
  uint16_t flags = 0;
  uint16_t rank = 0;  // 0 = inherit AdapterConfig.default_rank
  float alpha = 0.0f;  // 0 = inherit default
  float dropout = 0.0f;  // 0 = inherit default
  uint32_t target_count = 0;
  uint8_t quant_scheme = 0;
  uint8_t dtype = 0;
  uint8_t scale_format = 0;
  uint8_t zero_format = 0;
  uint32_t quant_group_size = 0;
  uint64_t data_offset = 0;
  uint64_t data_size = 0;
  uint32_t data_crc32c = 0;
};

struct AdapterTargetRec {
  uint32_t tensor_id = 0;
  uint16_t rank = 0;
  uint16_t flags = 0;
  float alpha = 0.0f;
  uint8_t dtype = 0;
  uint8_t quant_scheme = 0;
  uint8_t scale_format = 0;
  uint8_t zero_format = 0;
  uint32_t quant_group_size = 0;
  uint64_t a_offset = 0;
  uint64_t a_size = 0;
  uint64_t b_offset = 0;
  uint64_t b_size = 0;
  uint64_t scales_offset = 0;
  uint64_t scales_size = 0;
  uint64_t zp_offset = 0;
  uint64_t zp_size = 0;
  uint32_t a_crc32c = 0;
  uint32_t b_crc32c = 0;
};

// Resolves a TensorDirectory tensor ID to its logical shape/quant metadata.
using AdapterTensorResolver =
    std::function<bool(uint32_t tensor_id, TensorShapeInfo& out)>;

bool serialize_adapter_config(const AdapterConfigRec& rec,
                              std::vector<uint8_t>& out,
                              std::string* error = nullptr);
bool parse_adapter_config(ByteView in, AdapterConfigRec& out,
                          std::string* error = nullptr);

bool serialize_adapter_desc(const AdapterDesc& rec, std::vector<uint8_t>& out,
                            std::string* error = nullptr);
bool parse_adapter_desc(ByteView in, AdapterDesc& out,
                        std::string* error = nullptr);

bool serialize_adapter_target(const AdapterTargetRec& rec,
                              std::vector<uint8_t>& out,
                              std::string* error = nullptr);
bool parse_adapter_target(ByteView in, AdapterTargetRec& out,
                          std::string* error = nullptr);

struct AdapterBuildTarget {
  AdapterTargetRec rec;
  ByteView a;
  ByteView b;
  ByteView scales;
  ByteView zp;
};

struct AdapterBuildDesc {
  AdapterDesc rec;
  std::vector<AdapterBuildTarget> targets;
};

struct AdapterSetInput {
  AdapterConfigRec config;
  std::vector<AdapterBuildDesc> adapters;
};

struct AdapterSections {
  EncodedSection config;
  EncodedSection directory;
  EncodedSection data;
};

struct DecodedAdapterTarget {
  AdapterTargetRec rec;
  ByteView a;
  ByteView b;
  ByteView scales;
  ByteView zp;
};

struct DecodedAdapter {
  AdapterDesc desc;
  std::vector<DecodedAdapterTarget> targets;
};

struct DecodedAdapterSet {
  AdapterConfigRec config;
  std::vector<DecodedAdapter> adapters;
};

bool validate_adapter_config(const AdapterConfigRec& rec,
                             std::string* error = nullptr);
bool validate_adapter_desc(const AdapterDesc& rec,
                           const StringIdValidator* string_validator,
                           std::string* error = nullptr);
bool validate_adapter_target(
    const AdapterTargetRec& rec, const AdapterConfigRec& config,
    const AdapterDesc& desc, const StringIdValidator* string_validator,
    const AdapterTensorResolver* tensor_resolver, std::string* error = nullptr);

// Validates inputs, sorts adapters densely by adapter_id and targets by
// tensor_id, lays out each adapter region in section 138 at 64-byte alignment,
// fills CRCs/counts, and produces the three EncodedSection payloads.
bool build_adapter_sections(const AdapterSetInput& input,
                            AdapterSections& out,
                            std::string* error = nullptr,
                            const StringIdValidator* string_validator = nullptr,
                            const AdapterTensorResolver* tensor_resolver = nullptr);

// Decodes and validates the three sections. `directory_count` is the count
// field of section 137's directory entry. Returned ByteViews point into
// `data_payload`.
bool decode_adapter_sections(ByteView config_payload,
                             ByteView directory_payload,
                             ByteView data_payload,
                             uint32_t directory_count,
                             DecodedAdapterSet& out,
                             std::string* error = nullptr,
                             const StringIdValidator* string_validator = nullptr,
                             const AdapterTensorResolver* tensor_resolver = nullptr);

// Convenience overload over raw section views (sections 136/137/138).
bool decode_adapter_sections(const std::vector<RawSection>& sections,
                             DecodedAdapterSet& out,
                             std::string* error = nullptr,
                             const StringIdValidator* string_validator = nullptr,
                             const AdapterTensorResolver* tensor_resolver = nullptr);

}  // namespace v3
}  // namespace qbin

#endif  // QWAN_QBIN_V3_ADAPTER_FORMAT_HPP
