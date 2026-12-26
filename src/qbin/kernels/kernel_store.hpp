#pragma once

// qbin v3 kernel store: in-memory registry of execution kernels keyed by
// stable kernel ID, deterministic dispatch/selection over kernel-selection
// hints (section 155) and fused-kernel/offload descriptors (sections 156/157),
// plus section payload version negotiation helpers.
//
// Kernel op IDs use the qbin-v3 op ID space (1..23 built-in, custom >= 1000;
// see graph_v3.hpp).  Sections 155..157 layouts remain controlled by
// fused_kernels.hpp; this layer stores, validates, encodes and applies those
// payloads and never mutates the serialized formats.

#include "fused_kernels.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qbin {
namespace kernels {

// KernelEntry feature bits. The first five mirror FusedKernelDesc flag bits
// 2..6 (supports_i8 .. supports_igpu); deterministic/reference/portable are
// selector capabilities.
constexpr uint32_t kKernelFeatureI8 = 1u << 0;
constexpr uint32_t kKernelFeatureI4 = 1u << 1;
constexpr uint32_t kKernelFeatureFp8 = 1u << 2;
constexpr uint32_t kKernelFeatureBf16 = 1u << 3;
constexpr uint32_t kKernelFeatureIgpu = 1u << 4;
constexpr uint32_t kKernelFeatureDeterministic = 1u << 5;
constexpr uint32_t kKernelFeatureReference = 1u << 6;
constexpr uint32_t kKernelFeaturePortable = 1u << 7;
constexpr uint32_t kKernelFeatureKnownMask = 0xFFu;

constexpr uint32_t kKernelMinVersion = 1u;
constexpr uint32_t kKernelMaxVersion = 1u;

// Stable kernel entry. `kernel_id` is the stable string recorded in traces
// (for example "dense.linear.f32.avx2"); `op_id` is a qbin-v3 op ID.
struct KernelEntry {
  std::string kernel_id;
  uint32_t op_id = 0;
  BackendId backend = BackendId::Cpu;
  uint16_t fusion_kind = 0;  // FusionKind; 0 is a valid fused_attention value
  uint32_t features = kKernelFeatureDeterministic | kKernelFeaturePortable;
  uint32_t priority = 0;  // lower preferred
  bool deterministic = true;
  bool fallback = false;  // true for scalar/reference/portable fallback kernels
  uint32_t min_batch = 0;  // 0 means 1
  uint32_t max_tokens = 0;  // 0 means unbounded
  uint32_t input_count = 0;
  uint32_t output_count = 0;
  uint64_t workspace_bytes = 0;  // 0 or multiple of 64
  uint32_t tile_m = 0;
  uint32_t tile_n = 0;
  uint32_t tile_k = 0;
  uint32_t workgroup_size = 0;
  uint32_t occupancy_target = 0;  // 0 or 1..100
  uint32_t kernel_version = kKernelMinVersion;
  uint32_t payload_version = kKernelPayloadVersion;
  double effective_bandwidth_bytes_per_second = 0.0;  // 0 = unknown
  uint64_t fixed_bytes_per_call = 0;
  std::string variant;
  std::string arch;
};

// Requirements used by compatibility helpers and direct callers.
struct KernelCompatibilityRequirements {
  uint32_t op_id = 0;  // 0 = any op
  BackendId backend = BackendId::Auto;
  uint32_t required_features = 0;
  uint32_t min_version = kKernelMinVersion;
  uint32_t max_version = kKernelMaxVersion;
  bool deterministic_only = false;
  uint32_t batch_tokens = 0;  // 0 = unknown/unspecified
};

struct KernelVersionRange {
  uint32_t min_version = 0;
  uint32_t max_version = 0;
  bool valid = false;
};

struct OffloadCompatibilityRequirements {
  uint32_t required_flags = 0;
  bool require_zero_copy = false;
  bool require_device_residency = false;
  uint32_t available_device_count = 0;  // 0 = any/default device model
};

// Converts a FusedKernelDesc (section 156) into a KernelEntry. Returns false
// when required strings are missing or the descriptor is structurally invalid.
bool make_kernel_entry_from_fused(const FusedKernelDesc& desc,
                                  const graph::v3::StringTable& strings,
                                  KernelEntry& out,
                                  std::string* error = nullptr);

bool kernel_entry_compatible(
    const KernelEntry& entry,
    const KernelCompatibilityRequirements& requirements,
    std::string* reason = nullptr);

// Checks the entry's kernel_version/payload_version against a supported range.
bool negotiate_kernel_version(const KernelEntry& entry,
                              uint32_t peer_min_version,
                              uint32_t peer_max_version,
                              uint32_t& out_version,
                              std::string* error = nullptr);

// Section 155..157 payload versions implemented by this store.
KernelVersionRange kernel_section_supported_versions(uint32_t section_id);

// Negotiates the highest common payload version for a kernel section in
// [peer_min_version, peer_max_version]. Fails for unknown IDs or empty ranges.
bool negotiate_kernel_section_version(uint32_t section_id,
                                      uint32_t peer_min_version,
                                      uint32_t peer_max_version,
                                      uint32_t& out_version,
                                      std::string* error = nullptr);

bool offload_entry_compatible(const OffloadRec& entry,
                              const OffloadCompatibilityRequirements& req,
                              std::string* reason = nullptr);

// Deterministic selection request. All IDs are qbin-v3 space; tensor/layer/
// expert may be kNoneId (UINT32_MAX) when not applicable.
struct KernelSelectionRequest {
  uint32_t op_id = 0;
  uint32_t node_kind = 0;  // HintNodeKind
  uint32_t tensor_id = kNoneId;
  uint32_t layer_id = kNoneId;
  uint32_t expert_id = kNoneId;
  uint32_t batch_tokens = 0;  // 0 = unspecified
  uint32_t required_features = 0;
  BackendId preferred_backend = BackendId::Auto;
  bool deterministic_only = false;
  bool allow_fallback = true;
  bool strict_preferred = false;
  bool apply_stored_hints = true;
};

struct KernelSelectionResult {
  const KernelEntry* kernel = nullptr;
  std::string selected_kernel_id;
  bool used_fallback = false;
  bool required_hint_satisfied = true;
  bool preferred_hint_satisfied = true;
  std::string reason;
  const KernelHintRec* applied_hint = nullptr;
};

class KernelStore {
 public:
  KernelStore() = default;

  // Registration preserves deterministic ordering by kernel_id. Duplicate
  // names/IDs are rejected. If `registry` is non-null, custom op IDs must be
  // present in that registry; built-in IDs are checked against 1..23.
  bool register_kernel(const KernelEntry& entry,
                       const graph::OpRegistry* registry = nullptr,
                       std::string* error = nullptr);
  bool register_kernel(const KernelEntry& entry, std::string* error);
  bool register_kernels(const std::vector<KernelEntry>& entries,
                        const graph::OpRegistry* registry = nullptr,
                        std::string* error = nullptr);
  bool unregister_kernel(const std::string& kernel_id,
                         std::string* error = nullptr);
  void clear();

  const KernelEntry* find(const std::string& kernel_id) const;
  const KernelEntry* find_by_name(const std::string& kernel_id) const {
    return find(kernel_id);
  }
  std::vector<const KernelEntry*> find_by_op(uint32_t op_id) const;
  std::vector<const KernelEntry*> find_by_backend(BackendId backend) const;
  std::vector<const KernelEntry*> find_by_op_and_backend(
      uint32_t op_id, BackendId backend) const;
  const std::vector<KernelEntry>& entries() const { return kernels_; }
  size_t size() const { return kernels_.size(); }
  bool empty() const { return kernels_.empty(); }

  // Deterministic selection. `select` applies stored hints when present and
  // request.apply_stored_hints is true; `select_without_hints` ignores them.
  bool select(const KernelSelectionRequest& request,
              KernelSelectionResult& result,
              std::string* error = nullptr) const;
  bool select_without_hints(const KernelSelectionRequest& request,
                            KernelSelectionResult& result,
                            std::string* error = nullptr) const;

  // Section 155/156/157 storage. Each setter validates before committing.
  bool set_kernel_hints(const KernelHints& hints,
                        const graph::v3::StringTable& strings,
                        const graph::OpRegistry* registry = nullptr,
                        uint32_t tensor_count = kNoneId,
                        std::string* error = nullptr);
  bool set_fused_kernels(const FusedKernels& fused,
                         const graph::v3::StringTable& strings,
                         const graph::OpRegistry* registry = nullptr,
                         uint32_t graph_node_count = kNoneId,
                         std::string* error = nullptr);
  bool set_offload_map(const OffloadMap& map,
                       const graph::v3::StringTable& strings,
                       const std::vector<uint64_t>& tensor_sizes,
                       std::string* error = nullptr);

  bool has_kernel_hints() const { return has_kernel_hints_; }
  bool has_fused_kernels() const { return has_fused_kernels_; }
  bool has_offload_map() const { return has_offload_map_; }
  const KernelHints* kernel_hints() const {
    return has_kernel_hints_ ? &kernel_hints_ : nullptr;
  }
  const FusedKernels* fused_kernels() const {
    return has_fused_kernels_ ? &fused_kernels_ : nullptr;
  }
  const OffloadMap* offload_map() const {
    return has_offload_map_ ? &offload_map_ : nullptr;
  }
  const graph::v3::StringTable* hint_strings() const {
    return has_kernel_hints_ ? &hint_strings_ : nullptr;
  }

  // Decodes and validates a section 155/156/157 payload, then stores it.
  // Section 157 requires tensor_sizes; section 156 optionally bounds slices by
  // graph_node_count and section 155 optionally bounds tensor IDs by
  // tensor_sizes->size() when supplied.
  bool apply_section_payload(
      uint32_t section_id, uint32_t payload_version, graph::ByteSpan payload,
      const graph::v3::StringTable& strings,
      const graph::OpRegistry* registry = nullptr,
      const std::vector<uint64_t>* tensor_sizes = nullptr,
      uint32_t graph_node_count = kNoneId,
      std::string* error = nullptr);

  // Re-encodes a stored section (155..157) into its canonical payload.
  bool encode_section(uint32_t section_id, std::vector<uint8_t>& out,
                      std::string* error = nullptr) const;

  // Re-validates all stored sections against the supplied external metadata.
  bool validate_all(const graph::v3::StringTable& strings,
                    const graph::OpRegistry* registry = nullptr,
                    const std::vector<uint64_t>* tensor_sizes = nullptr,
                    uint32_t graph_node_count = kNoneId,
                    std::string* error = nullptr) const;

 private:
  bool select_impl(const KernelSelectionRequest& request, bool use_hints,
                   KernelSelectionResult& result,
                   std::string* error) const;

  std::vector<KernelEntry> kernels_;  // sorted by kernel_id

  bool has_kernel_hints_ = false;
  KernelHints kernel_hints_;
  graph::v3::StringTable hint_strings_;

  bool has_fused_kernels_ = false;
  FusedKernels fused_kernels_;

  bool has_offload_map_ = false;
  OffloadMap offload_map_;
  std::vector<uint64_t> offload_tensor_sizes_;
};

}  // namespace kernels
}  // namespace qbin
