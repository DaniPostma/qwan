// QWAN runtime sparsity/MoE: qbin v3 sparse/MoE metadata records.
//
// Section IDs / record sizes follow docs/spec/qbin-v3.md:
//   34 SparseDirectory   : SparseDirHeader (32 B) + SparseDesc[count] (160 B)
//   40 MoEConfig         : MoEConfigRec (64 B)
//   41 MoELayerTable     : MoELayerRec[count] (64 B)
//   42 MoEExpertTable    : MoEExpertRec[count] (96 B)
//   43 MoEExpertTensorMap: MoETensorMapRec[count] (32 B)
//
// qbin-v3.md specifies section IDs, kinds, payload versions and fixed record
// sizes but not the field layouts of these records in the current revision.
// This header is the runtime's explicit little-endian layout contract for
// those records; reserved fields MUST be zero on write and are validated on
// read. All multi-byte fields are little-endian on disk.
#pragma once

#include "types.hpp"

namespace qwan {
namespace sparse {
namespace qbin_v3 {

constexpr uint32_t kSectionSparseDirectory = 34;
constexpr uint32_t kSectionSparseIndexData = 35;
constexpr uint32_t kSectionSparseValueData = 36;
constexpr uint32_t kSectionMoEConfig = 40;
constexpr uint32_t kSectionMoELayerTable = 41;
constexpr uint32_t kSectionMoEExpertTable = 42;
constexpr uint32_t kSectionMoEExpertTensorMap = 43;

constexpr size_t kMoEConfigRecSize = 64;
constexpr size_t kMoELayerRecSize = 64;
constexpr size_t kMoEExpertRecSize = 96;
constexpr size_t kMoETensorMapRecSize = 32;
constexpr size_t kSparseDirHeaderSize = 32;
constexpr size_t kSparseDescSize = 160;

// Little-endian little 'QSPD' magic: bytes 0x51,0x50,0x53,0x44.
constexpr uint32_t kSparseDirMagic = 0x44505351u;
constexpr uint16_t kSparseDirVersion = 1;

constexpr uint32_t kNoIndex = 0xFFFFFFFFu;

enum class SparseFormat : uint8_t {
    Csr = 0,
    Coo = 1,
    Structured24 = 2,
    BlockSparse = 3,
};

enum class TensorRole : uint8_t {
    RouterWeight = 0,
    GateWeight = 1,
    UpWeight = 2,
    DownWeight = 3,
    GateBias = 4,
    UpBias = 5,
    DownBias = 6,
    SharedWeight = 7,
};

struct MoEConfigRec {
    uint32_t num_experts = 0;
    uint32_t top_k = 1;
    uint32_t num_layers = 0;
    uint32_t num_shared_experts = 0;
    uint32_t expert_intermediate = 0;
    uint32_t hidden_size = 0;
    uint32_t scoring_mode = 0;   // 0 softmax, 1 sigmoid
    uint32_t normalize_gates = 1;
    uint32_t noisy_gating = 0;
    uint32_t flags = 0;
    uint32_t min_capacity = 0;
    uint32_t overflow_policy = 0;  // 0 drop, 1 residual
    float noise_scale = 0.0f;
    float capacity_factor = 1.0f;
    float temperature = 1.0f;
    float aux_loss_coeff = 0.0f;
};

struct MoELayerRec {
    uint32_t layer_index = 0;
    uint32_t num_experts = 0;
    uint32_t router_tensor = kNoIndex;
    uint32_t expert_start = 0;
    uint32_t expert_count = 0;
    uint32_t shared_start = 0;
    uint32_t shared_count = 0;
    uint32_t sparse_desc_start = kNoIndex;
    uint32_t tensor_map_start = kNoIndex;
    uint32_t flags = 0;
    uint32_t activation = 0;  // 0 SiLU, 1 GELU, 2 ReLU, 3 none
    uint32_t reserved0 = 0;
    float capacity_factor = 1.0f;
    float aux_loss_coeff = 0.0f;
    uint32_t reserved1 = 0;
    uint32_t reserved2 = 0;
};

struct MoEExpertRec {
    uint64_t gate_params = 0;
    uint64_t up_params = 0;
    uint64_t down_params = 0;
    uint64_t total_params = 0;
    uint64_t weight_bytes = 0;

    uint32_t expert_id = 0;
    uint32_t layer_index = 0;
    uint32_t gate_tensor = kNoIndex;
    uint32_t up_tensor = kNoIndex;
    uint32_t down_tensor = kNoIndex;
    uint32_t gate_bias = kNoIndex;
    uint32_t up_bias = kNoIndex;
    uint32_t down_bias = kNoIndex;
    uint32_t shared_index = kNoIndex;
    uint32_t activation = 0;
    uint32_t sparse_desc = kNoIndex;
    uint32_t name_str_id = 0;
    uint32_t flags = 0;
    uint32_t reserved0 = 0;
};

struct MoETensorMapRec {
    uint64_t byte_offset = 0;
    uint32_t expert_index = 0;
    uint32_t layer_index = 0;
    uint32_t role = 0;
    uint32_t tensor_id = kNoIndex;
    uint32_t tensor_desc_index = 0;
    uint32_t flags = 0;
};

struct SparseDirHeader {
    uint32_t magic = kSparseDirMagic;
    uint16_t version = kSparseDirVersion;
    uint16_t flags = 0;
    uint32_t count = 0;
    uint32_t index_section = kSectionSparseIndexData;
    uint32_t value_section = kSectionSparseValueData;
    uint32_t reserved0 = 0;
    uint64_t desc_offset = 0;
};

struct SparseDesc {
    uint32_t sparse_id = 0;
    uint32_t tensor_id = kNoIndex;
    uint32_t format = static_cast<uint32_t>(SparseFormat::Csr);
    uint32_t dtype = 0;
    uint32_t rank = 2;
    uint32_t flags = 0;

    uint64_t rows = 0;
    uint64_t cols = 0;
    uint64_t nnz = 0;
    uint64_t index_offset = 0;
    uint64_t value_offset = 0;
    uint64_t index_bytes = 0;
    uint64_t value_bytes = 0;
    uint64_t row_ptr_offset = 0;
    uint64_t row_ptr_bytes = 0;
    uint64_t meta_offset = 0;
    uint64_t meta_bytes = 0;
    uint64_t scale_offset = 0;
    uint64_t scale_bytes = 0;
    uint64_t zp_offset = 0;
    uint64_t zp_bytes = 0;
    uint64_t reserved64_0 = 0;
    uint64_t reserved64_1 = 0;
};

static_assert(sizeof(MoEConfigRec) == kMoEConfigRecSize, "MoEConfigRec size");
static_assert(sizeof(MoELayerRec) == kMoELayerRecSize, "MoELayerRec size");
static_assert(sizeof(MoEExpertRec) == kMoEExpertRecSize, "MoEExpertRec size");
static_assert(sizeof(MoETensorMapRec) == kMoETensorMapRecSize,
              "MoETensorMapRec size");
static_assert(sizeof(SparseDirHeader) == kSparseDirHeaderSize,
              "SparseDirHeader size");
static_assert(sizeof(SparseDesc) == kSparseDescSize, "SparseDesc size");

// Single-record little-endian serializers (return fixed-size byte vectors).
std::vector<uint8_t> serialize_moe_config(const MoEConfigRec& rec);
std::vector<uint8_t> serialize_moe_layer(const MoELayerRec& rec);
std::vector<uint8_t> serialize_moe_expert(const MoEExpertRec& rec);
std::vector<uint8_t> serialize_moe_tensor_map(const MoETensorMapRec& rec);
std::vector<uint8_t> serialize_sparse_dir_header(const SparseDirHeader& rec);
std::vector<uint8_t> serialize_sparse_desc(const SparseDesc& rec);

// Single-record decoders. `size` must equal the record size; reserved fields
// are checked and basic enum/value invariants validated.
Status parse_moe_config(const uint8_t* data, size_t size, MoEConfigRec& out);
Status parse_moe_layer(const uint8_t* data, size_t size, MoELayerRec& out);
Status parse_moe_expert(const uint8_t* data, size_t size, MoEExpertRec& out);
Status parse_moe_tensor_map(const uint8_t* data, size_t size,
                            MoETensorMapRec& out);
Status parse_sparse_dir_header(const uint8_t* data, size_t size,
                               SparseDirHeader& out);
Status parse_sparse_desc(const uint8_t* data, size_t size, SparseDesc& out);

// Array-section decoders; payload size must be count * record_size.
Status parse_moe_layers(const uint8_t* data, size_t size,
                        std::vector<MoELayerRec>& out);
Status parse_moe_experts(const uint8_t* data, size_t size,
                         std::vector<MoEExpertRec>& out);
Status parse_moe_tensor_maps(const uint8_t* data, size_t size,
                             std::vector<MoETensorMapRec>& out);
Status parse_sparse_descs(const uint8_t* data, size_t size,
                          std::vector<SparseDesc>& out);

// Cross-section structural validation (sizes, indices and counts). If config is
// non-null, layer/expert/map counts and ranges are checked against it.
Status validate_moe_metadata_sections(const uint8_t* layer_payload,
                                      size_t layer_bytes,
                                      const uint8_t* expert_payload,
                                      size_t expert_bytes,
                                      const uint8_t* map_payload,
                                      size_t map_bytes,
                                      const MoEConfigRec* config = nullptr);

}  // namespace qbin_v3
}  // namespace sparse
}  // namespace qwan
