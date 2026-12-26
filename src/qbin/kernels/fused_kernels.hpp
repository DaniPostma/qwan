#pragma once

// qbin v3 kernel execution descriptors: sections 155 (KernelSelectionHints),
// 156 (FusedKernels), and 157 (OffloadMap). Layouts follow
// docs/spec/qbin-v3.md section 20 exactly; all new fields added here are
// in-memory helpers (fingerprints, patterns, bandwidth estimates) and do not
// alter the serialized record layouts.

#include "../graph/attributes.hpp"
#include "../graph/graph_v3.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qbin {
namespace kernels {

using graph::ByteSpan;

constexpr uint32_t kSectionKernelSelectionHints = 155;
constexpr uint32_t kSectionFusedKernels = 156;
constexpr uint32_t kSectionOffloadMap = 157;
constexpr uint16_t kExecutionSectionKind = 17;
constexpr uint32_t kKernelPayloadVersion = 1;

constexpr uint32_t kKernelHintsHeaderSize = 48;
constexpr uint32_t kKernelHintRecSize = 64;
constexpr uint32_t kFusedKernelsHeaderSize = 48;
constexpr uint32_t kFusedKernelDescSize = 128;
constexpr uint32_t kOffloadHeaderSize = 48;
constexpr uint32_t kOffloadRecSize = 64;

constexpr uint32_t kKernelHintsMagic = 0x48534B51u;   // "QKSH"
constexpr uint32_t kFusedKernelsMagic = 0x534B4651u;  // "QFKS"
constexpr uint32_t kOffloadMagic = 0x4C464F51u;       // "QOFL"

constexpr uint16_t kKernelHintsFlagArchitectureHints = 1u << 0;
constexpr uint16_t kKernelHintsFlagCalibrated = 1u << 1;
constexpr uint16_t kKernelHintsFlagStrictPreferred = 1u << 2;
constexpr uint16_t kKernelHintsKnownFlags = 0x07u;

constexpr uint16_t kFusedKernelsFlagStrictPlans = 1u << 0;
constexpr uint16_t kFusedKernelsFlagFallbackAllowed = 1u << 1;
constexpr uint16_t kFusedKernelsFlagFusedAttention = 1u << 2;
constexpr uint16_t kFusedKernelsFlagFusedMlp = 1u << 3;
constexpr uint16_t kFusedKernelsKnownFlags = 0x0Fu;

constexpr uint16_t kOffloadHeaderFlagIgpuTarget = 1u << 0;
constexpr uint16_t kOffloadHeaderFlagUnifiedMemory = 1u << 1;
constexpr uint16_t kOffloadHeaderFlagZeroCopyHost = 1u << 2;
constexpr uint16_t kOffloadHeaderFlagPinnedHost = 1u << 3;
constexpr uint16_t kOffloadHeaderFlagStreamingOffload = 1u << 4;
constexpr uint16_t kOffloadHeaderKnownFlags = 0x1Fu;

constexpr uint32_t kHintFlagRequired = 1u << 0;
constexpr uint32_t kHintFlagFallbackAllowed = 1u << 1;
constexpr uint32_t kHintFlagLowerIsBetter = 1u << 2;
constexpr uint32_t kHintFlagPerLayer = 1u << 3;
constexpr uint32_t kHintFlagPerExpert = 1u << 4;
constexpr uint32_t kHintKnownFlags = 0x1Fu;

constexpr uint16_t kFusedFlagRequired = 1u << 0;
constexpr uint16_t kFusedFlagFallbackOk = 1u << 1;
constexpr uint16_t kFusedFlagSupportsI8 = 1u << 2;
constexpr uint16_t kFusedFlagSupportsI4 = 1u << 3;
constexpr uint16_t kFusedFlagSupportsFp8 = 1u << 4;
constexpr uint16_t kFusedFlagSupportsBf16 = 1u << 5;
constexpr uint16_t kFusedFlagSupportsIgpu = 1u << 6;
constexpr uint16_t kFusedKnownFlags = 0x7Fu;

constexpr uint32_t kOffloadFlagPinned = 1u << 0;
constexpr uint32_t kOffloadFlagStreamable = 1u << 1;
constexpr uint32_t kOffloadFlagPrefetch = 1u << 2;
constexpr uint32_t kOffloadFlagShareable = 1u << 3;
constexpr uint32_t kOffloadFlagReadOnly = 1u << 4;
constexpr uint32_t kOffloadFlagZeroCopyEligible = 1u << 5;
constexpr uint32_t kOffloadKnownFlags = 0x3Fu;

constexpr uint32_t kNoneId = 0xFFFFFFFFu;

// Backend IDs shared by sections 155/156 (spec section 20.1/20.2).
enum class BackendId : uint32_t {
  Auto = 0,
  Cpu = 1,
  Cuda = 2,
  Metal = 3,
  Vulkan = 4,
  OpenCl = 5,
  Igpu = 6,
  Custom = 7
};

enum class HintNodeKind : uint32_t {
  Any = 0,
  Matmul = 1,
  Attention = 2,
  Norm = 3,
  Activation = 4,
  Moe = 5,
  Conv = 6,
  Custom = 7
};

enum class FusionKind : uint16_t {
  FusedAttention = 0,
  FusedMlp = 1,
  FusedNormAct = 2,
  FusedQkv = 3,
  FusedRouter = 4,
  FusedConv = 5,
  Custom = 6
};

enum class OffloadResidency : uint16_t {
  Host = 0,
  Device = 1,
  UnifiedShared = 2,
  DiskStream = 3,
  Auto = 4
};

bool valid_backend_id(uint32_t backend_id);
const char* backend_id_name(uint32_t backend_id);
const char* hint_node_kind_name(uint32_t kind);
const char* fusion_kind_name(uint16_t kind);
const char* offload_residency_name(uint16_t residency);

// ---------------------------------------------------------------------------
// Section 155: KernelSelectionHints
// ---------------------------------------------------------------------------

struct KernelHintsHeader {
  uint16_t flags = 0;
  uint32_t target_arch_str = 0;
  uint32_t model_config_crc32c = 0;
  uint32_t backend_str = 0;
  uint32_t created_unix = 0;
};

struct KernelHintRec {
  uint32_t op_id = 0;                 // qbin-v3 op ID space (1..23 or >=1000)
  uint32_t node_kind = 0;
  uint32_t key_str = 0;
  uint32_t value_str = 0;
  uint32_t tensor_id = kNoneId;
  uint32_t layer_id = kNoneId;
  uint32_t expert_id = kNoneId;
  uint32_t flags = 0;
  uint32_t backend_id = 0;
  uint32_t kernel_variant_str = 0;
  uint32_t tile_m = 0;
  uint32_t tile_n = 0;
  uint32_t tile_k = 0;
  uint32_t workgroup_size = 0;
  uint32_t occupancy_target = 0;
  uint32_t priority = 0;
};

struct KernelHints {
  KernelHintsHeader header;
  std::vector<KernelHintRec> hints;
};

bool encode_kernel_hints(const KernelHints& hints, std::vector<uint8_t>& out,
                         std::string* error = nullptr);
bool decode_kernel_hints(ByteSpan payload, KernelHints& out,
                         std::string* error = nullptr);
bool validate_kernel_hints(const KernelHints& hints,
                           const graph::v3::StringTable& strings,
                           const graph::OpRegistry* registry,
                           uint32_t tensor_count = kNoneId,
                           std::string* error = nullptr);

// ---------------------------------------------------------------------------
// Section 156: FusedKernels
// ---------------------------------------------------------------------------

struct FusedKernelsHeader {
  uint16_t flags = 0;
  uint32_t covered_node_count = 0;
  uint32_t model_config_crc32c = 0;
  uint32_t graph_nodes_crc32c = 0;
};

struct FusedKernelDesc {
  uint32_t kernel_id = 0;
  uint32_t name_str = 0;
  uint16_t kind = 0;
  uint16_t flags = 0;
  uint32_t node_off = 0;
  uint32_t node_count = 0;
  uint32_t op_id = 0;
  uint32_t backend_id = 0;
  uint32_t input_count = 0;
  uint32_t output_count = 0;
  uint32_t max_tokens = 0;
  uint64_t workspace_bytes = 0;
  uint32_t min_batch = 0;
  uint32_t expected_launch_count = 0;
  uint32_t arch_str = 0;
  uint32_t variant_str = 0;
};

struct FusedKernels {
  FusedKernelsHeader header;
  std::vector<FusedKernelDesc> kernels;
};

bool encode_fused_kernels(const FusedKernels& fused, std::vector<uint8_t>& out,
                          std::string* error = nullptr);
bool decode_fused_kernels(ByteSpan payload, FusedKernels& out,
                          std::string* error = nullptr);
bool validate_fused_kernels(const FusedKernels& fused,
                            const graph::v3::StringTable& strings,
                            const graph::OpRegistry* registry,
                            uint32_t graph_node_count = kNoneId,
                            std::string* error = nullptr);

// Determinstic FNV-1a helpers. The fingerprint covers the 128-byte serialized
// descriptor (with reserved fields zero); the pattern ID covers the slice's
// qbin-v3 op IDs in node order.
uint64_t fused_kernel_fingerprint(const FusedKernelDesc& desc);
uint32_t fused_pattern_id(const uint32_t* op_ids, size_t count);
bool fused_kernel_pattern_from_graph(const FusedKernelDesc& desc,
                                     const graph::Graph& graph,
                                     uint32_t& out_pattern_id,
                                     std::string* error = nullptr);

struct BandwidthEstimate {
  uint64_t bytes_per_token = 0;
  uint64_t bytes_per_call = 0;
  uint64_t total_bytes = 0;
  double effective_bw_bytes_per_second = 0.0;
  double estimated_seconds = 0.0;
};

bool estimate_fused_kernel_bandwidth(const FusedKernelDesc& desc,
                                     uint32_t batch_tokens,
                                     uint64_t bytes_per_token,
                                     uint64_t fixed_bytes_per_call,
                                     double effective_bw_bytes_per_second,
                                     BandwidthEstimate& out,
                                     std::string* error = nullptr);

// ---------------------------------------------------------------------------
// Section 157: OffloadMap
// ---------------------------------------------------------------------------

struct OffloadHeader {
  uint16_t flags = 0;
  uint32_t device_count = 0;
  uint32_t target_arch_str = 0;
  uint32_t model_config_crc32c = 0;
  uint64_t total_offload_bytes = 0;
  uint64_t device_budget_bytes = 0;
  uint64_t host_reserved_bytes = 0;
};

struct OffloadRec {
  uint32_t entry_id = 0;
  uint32_t tensor_id = 0;
  uint32_t layer_id = kNoneId;
  uint32_t expert_id = kNoneId;
  uint32_t flags = 0;
  uint16_t residency = 0;
  uint16_t priority = 0;
  uint64_t data_offset = 0;
  uint64_t data_size = 0;
  uint32_t device_id = 0;
  uint32_t bandwidth_class = 0;
  uint32_t alignment = 0;
};

struct OffloadMap {
  OffloadHeader header;
  std::vector<OffloadRec> entries;
};

bool encode_offload_map(const OffloadMap& map,
                        const std::vector<uint64_t>* tensor_sizes,
                        std::vector<uint8_t>& out,
                        std::string* error = nullptr);
bool decode_offload_map(ByteSpan payload, OffloadMap& out,
                        std::string* error = nullptr);
bool validate_offload_map(const OffloadMap& map,
                          const graph::v3::StringTable& strings,
                          const std::vector<uint64_t>& tensor_sizes,
                          std::string* error = nullptr);
uint64_t offload_entry_resolved_bytes(const OffloadRec& entry,
                                      uint64_t tensor_size);

bool valid_section_payload_version(uint32_t section_id,
                                   uint32_t payload_version);

}  // namespace kernels
}  // namespace qbin
