#pragma once

// QWAN qbin v3 sparse tensor directory (sections 34-36) and MoE expert
// tables (sections 40-43).
//
// Normative layouts: docs/spec/qbin-v3.md sections 12 and 13. All records
// are fixed-width little-endian with reserved fields zero.

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "tensor_v3.hpp"

namespace qbin {
namespace tensors {
namespace v3 {

constexpr uint32_t kSparseHeaderSize = 32;
constexpr uint32_t kSparseDescSize = 160;
constexpr uint32_t kSparseVersion = 1;
constexpr uint32_t kSparseMaxIndexWidth = 8;

constexpr uint32_t kMoeConfigSize = 64;
constexpr uint32_t kMoeLayerSize = 64;
constexpr uint32_t kMoeExpertSize = 96;
constexpr uint32_t kMoeMapSize = 32;
constexpr uint32_t kMoeVersion = 1;
constexpr uint32_t kMoeMaxLayers = 4096;
constexpr uint32_t kMoeMaxExpertsTotal = 1u << 20;
constexpr uint32_t kMoeMaxTopK = 64;

namespace sparse_format {
constexpr uint32_t kCoo = 0;
constexpr uint32_t kCsr = 1;
constexpr uint32_t kCsc = 2;
constexpr uint32_t kBlockCoo = 3;
constexpr uint32_t kMaxValid = 3;
}  // namespace sparse_format

namespace sparse_dir_flag {
constexpr uint16_t kHasCoo = 1u << 0;
constexpr uint16_t kHasCsr = 1u << 1;
constexpr uint16_t kHasCsc = 1u << 2;
constexpr uint16_t kHasBlock = 1u << 3;
constexpr uint16_t kKnownMask = 0x000Fu;
}  // namespace sparse_dir_flag

namespace sparse_flag {
constexpr uint32_t kSortedIndices = 1u << 0;
constexpr uint32_t kUniqueIndices = 1u << 1;
constexpr uint32_t kCanonicalValues = 1u << 2;
constexpr uint32_t kExplicitZeros = 1u << 3;
constexpr uint32_t kKnownMask = 0x000Fu;
}  // namespace sparse_flag

namespace moe_flag {
// MoEConfigRec.flags
constexpr uint16_t kTopkEnabled = 1u << 0;
constexpr uint16_t kSharedExpert = 1u << 1;
constexpr uint16_t kExpertParallel = 1u << 2;
constexpr uint16_t kCapacityLimit = 1u << 3;
constexpr uint16_t kConfigKnownMask = 0x000Fu;
// MoELayerRec.flags
constexpr uint32_t kLayerSharedExpert = 1u << 0;
constexpr uint32_t kLayerCapacity = 1u << 1;
constexpr uint32_t kLayerDropless = 1u << 2;
constexpr uint32_t kLayerKnownMask = 0x0007u;
// MoEExpertRec.flags
constexpr uint32_t kExpertActive = 1u << 0;
constexpr uint32_t kExpertShared = 1u << 1;
constexpr uint32_t kExpertQuantized = 1u << 2;
constexpr uint32_t kExpertKnownMask = 0x0007u;
// MoETensorMapRec.flags
constexpr uint32_t kMapOverrideOffset = 1u << 0;
constexpr uint32_t kMapKnownMask = 0x0001u;
}  // namespace moe_flag

namespace moe_slot {
constexpr uint32_t kW1 = 0;
constexpr uint32_t kW2 = 1;
constexpr uint32_t kW3 = 2;
constexpr uint32_t kBias = 3;
constexpr uint32_t kRouter = 4;
constexpr uint32_t kShared = 5;
constexpr uint32_t kScales = 6;
constexpr uint32_t kZeroPoints = 7;
constexpr uint32_t kMaxValid = 7;
}  // namespace moe_slot

constexpr uint32_t kNoTensorId = 0xFFFFFFFFu;

// ---------------------------------------------------------------------------
// Sparse tensors (sections 34-36)
// ---------------------------------------------------------------------------

// Section 34 header (32 bytes).
struct SparseDirHeaderV3 {
    uint16_t version = kSparseVersion;
    uint16_t flags = 0;
    uint32_t entry_count = 0;
    uint32_t header_size = kSparseHeaderSize;
    uint64_t index_data_size = 0;
    uint64_t value_data_size = 0;
};

// Section 34 descriptor (160 bytes).
struct SparseDescV3 {
    uint32_t id = 0;
    uint32_t name_str = 0;
    uint16_t dtype = static_cast<uint16_t>(DTypeCode::kF32);
    uint8_t rank = 2;
    uint8_t format = sparse_format::kCoo;
    uint32_t flags = 0;
    uint64_t dims[8] = {0, 0, 0, 0, 0, 0, 0, 0};
    uint32_t index_section = section_id::kSparseIndexData;
    uint32_t value_section = section_id::kSparseValueData;
    uint64_t index_offset = 0;
    uint64_t index_size = 0;
    uint64_t value_offset = 0;
    uint64_t value_size = 0;
    uint64_t nnz = 0;
    uint32_t block_dim0 = 0;
    uint32_t block_dim1 = 0;
    uint32_t index_width = 4;
    uint32_t index_crc32c = 0;
    uint32_t value_crc32c = 0;
};

struct SparseLayoutV3 {
    uint64_t index_bytes = 0;
    uint64_t value_bytes = 0;
    uint64_t blocks = 0;
    uint64_t value_elements = 0;
    uint64_t block_elements = 0;
    uint64_t block_bytes = 0;
    uint32_t index_width = 0;
    uint32_t value_elem_bytes = 0;
};

void encode_sparse_dir_header(const SparseDirHeaderV3& h, uint8_t* rec) noexcept;
bool decode_sparse_dir_header(const uint8_t* rec, SparseDirHeaderV3& h) noexcept;
void encode_sparse_desc(const SparseDescV3& d, uint8_t* rec) noexcept;
bool decode_sparse_desc(const uint8_t* rec, SparseDescV3& d) noexcept;

V3Status compute_sparse_layout(const SparseDescV3& d, SparseLayoutV3& out);
V3Status validate_sparse_descriptor(const SparseDescV3& d);

// Reads/writes one little-endian unsigned coordinate of width 1/2/4/8.
uint64_t read_index_width(const uint8_t* p, uint32_t width) noexcept;
void write_index_width(uint8_t* p, uint32_t width, uint64_t value) noexcept;

// Validates CSR/CSC offsets, coordinate bounds, optional sorted/unique
// ordering promises and embedded CRCs.
V3Status validate_sparse_contents(const SparseDescV3& d,
                                  const uint8_t* index_data, uint64_t index_size,
                                  const uint8_t* value_data, uint64_t value_size,
                                  bool deep_crc = true);

struct SparseRecordV3 {
    SparseDescV3 desc;
    std::vector<uint8_t> indices;
    std::vector<uint8_t> values;
};

// Deterministically sorts records by ascending name_str, assigns id = index,
// packs blobs at 64-byte aligned offsets, fills sizes/CRCs and emits the
// 32-byte header + 160-byte descriptor table. After the call records[i].desc
// is the descriptor at sparse entry i (for TensorDescV3.sparse_entry).
V3Status encode_sparse_bundle(std::vector<SparseRecordV3>& records,
                              std::vector<uint8_t>& directory_payload,
                              std::vector<uint8_t>& index_payload,
                              std::vector<uint8_t>& value_payload,
                              uint32_t index_section_id = section_id::kSparseIndexData,
                              uint32_t value_section_id = section_id::kSparseValueData);

// Decodes and validates the directory payload. When expected sizes are not
// UINT64_MAX they must match the header's index/value data sizes (normally
// the section 35/36 payload sizes).
V3Status decode_sparse_directory(const uint8_t* payload, size_t size,
                                 std::vector<SparseDescV3>& descriptors,
                                 uint64_t expected_index_size = kUint64Max,
                                 uint64_t expected_value_size = kUint64Max,
                                 SparseDirHeaderV3* out_header = nullptr);

// Packs COO coordinates (u32 host values written as index_width bytes) and
// integer values (encoded into value_dtype) into a sparse record.
V3Status pack_sparse_coo(uint32_t index_width, uint16_t value_dtype,
                         uint64_t row_count, uint64_t col_count,
                         const std::vector<uint32_t>& rows,
                         const std::vector<uint32_t>& cols,
                         const std::vector<int32_t>& values,
                         SparseRecordV3& out);

// ---------------------------------------------------------------------------
// MoE tables (sections 40-43)
// ---------------------------------------------------------------------------

// Section 40 (64 bytes).
struct MoEConfigRecV3 {
    uint16_t version = kMoeVersion;
    uint16_t flags = moe_flag::kTopkEnabled;
    uint32_t layer_count = 0;
    uint32_t expert_count_total = 0;
    uint32_t top_k = 1;
    float capacity_factor = 1.25f;
    float aux_loss_coeff = 0.0f;
    float jitter_eps = 0.0f;
    uint32_t router_dtype = static_cast<uint16_t>(DTypeCode::kF32);
    uint32_t hidden_size = 0;
    uint32_t expert_hidden_size = 0;
    uint32_t max_tokens_per_expert = 0;
    uint32_t shared_expert_count = 0;
    uint32_t norm_topk_prob = 0;
};

// Section 41 (64 bytes).
struct MoELayerRecV3 {
    uint32_t layer_id = 0;
    uint32_t router_tensor = kNoTensorId;
    uint32_t expert_off = 0;
    uint32_t expert_count = 0;
    uint32_t shared_tensor = kNoTensorId;
    uint32_t top_k = 0;
    uint32_t activation_op = 0;
    uint32_t flags = 0;
};

// Section 42 (96 bytes).
struct MoEExpertRecV3 {
    uint32_t expert_id = 0;
    uint32_t layer_id = 0;
    uint32_t local_index = 0;
    uint32_t w1_tensor = kNoTensorId;
    uint32_t w2_tensor = kNoTensorId;
    uint32_t w3_tensor = kNoTensorId;
    uint32_t bias_tensor = kNoTensorId;
    uint32_t flags = 0;
};

// Section 43 (32 bytes).
struct MoETensorMapRecV3 {
    uint32_t expert_id = 0;
    uint32_t slot = moe_slot::kW1;
    uint32_t tensor_id = 0;
    uint32_t tensor_section = section_id::kTensorData;
    uint64_t data_offset = 0;
    uint32_t flags = 0;
};

void encode_moe_config(const MoEConfigRecV3& c, uint8_t* rec) noexcept;
bool decode_moe_config(const uint8_t* rec, MoEConfigRecV3& c) noexcept;
void encode_moe_layer(const MoELayerRecV3& l, uint8_t* rec) noexcept;
bool decode_moe_layer(const uint8_t* rec, MoELayerRecV3& l) noexcept;
void encode_moe_expert(const MoEExpertRecV3& e, uint8_t* rec) noexcept;
bool decode_moe_expert(const uint8_t* rec, MoEExpertRecV3& e) noexcept;
void encode_moe_map(const MoETensorMapRecV3& m, uint8_t* rec) noexcept;
bool decode_moe_map(const uint8_t* rec, MoETensorMapRecV3& m) noexcept;

V3Status validate_moe_config(const MoEConfigRecV3& c);
V3Status validate_moe_tables(const MoEConfigRecV3& c,
                             const std::vector<MoELayerRecV3>& layers,
                             const std::vector<MoEExpertRecV3>& experts,
                             const std::vector<MoETensorMapRecV3>& maps);

// Packs already validated MoE tables into section payloads (40-43). Maps may
// be empty, in which case map_payload is empty (section 43 optional).
V3Status encode_moe_sections(const MoEConfigRecV3& c,
                             const std::vector<MoELayerRecV3>& layers,
                             const std::vector<MoEExpertRecV3>& experts,
                             const std::vector<MoETensorMapRecV3>& maps,
                             std::vector<uint8_t>& config_payload,
                             std::vector<uint8_t>& layer_payload,
                             std::vector<uint8_t>& expert_payload,
                             std::vector<uint8_t>& map_payload);

// Decodes fixed record arrays (section counts are validated by the caller
// against the directory).
V3Status decode_moe_tables(const uint8_t* config, size_t config_size,
                           const uint8_t* layers, size_t layer_bytes,
                           uint64_t layer_count,
                           const uint8_t* experts, size_t expert_bytes,
                           uint64_t expert_count,
                           const uint8_t* maps, size_t map_bytes,
                           uint64_t map_count,
                           MoEConfigRecV3& out_config,
                           std::vector<MoELayerRecV3>& out_layers,
                           std::vector<MoEExpertRecV3>& out_experts,
                           std::vector<MoETensorMapRecV3>& out_maps);

// Cross-validates MoE tables/maps against decoded tensor descriptors. When
// allow_external_weights is false an active expert must carry valid w1/w2
// tensor IDs (no adapter/fast-weight fallback is assumed).
V3Status validate_moe_tensor_links(const MoEConfigRecV3& c,
                                   const std::vector<MoELayerRecV3>& layers,
                                   const std::vector<MoEExpertRecV3>& experts,
                                   const std::vector<MoETensorMapRecV3>& maps,
                                   const std::vector<TensorDescV3>& tensors,
                                   bool allow_external_weights = false);

}  // namespace v3
}  // namespace tensors
}  // namespace qbin
