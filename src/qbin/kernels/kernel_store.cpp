#include "kernel_store.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <string>
#include <tuple>
#include <utility>
#include <vector>

namespace qbin {
namespace kernels {

namespace {

using graph::OpId;
using graph::OpRegistry;
using graph::kFirstCustomOpId;
using graph::kInvalidOpId;
using graph::v3::StringTable;

bool fail(std::string* error, const std::string& message) {
  if (error != nullptr) *error = message;
  return false;
}

bool valid_spec_op_id(uint32_t op_id, const OpRegistry* registry,
                      bool require_concrete) {
  if (op_id == 0) return !require_concrete;
  if (op_id < kFirstCustomOpId) {
    const OpId mapped = graph::v3::graph_op_id_from_qbin_v3(op_id);
    return mapped != kInvalidOpId && graph::is_builtin_op_id(mapped);
  }
  if (registry != nullptr) return registry->find(op_id) != nullptr;
  return true;
}

bool validate_kernel_entry(const KernelEntry& entry,
                           const OpRegistry* registry, std::string* error) {
  if (entry.kernel_id.empty()) {
    return fail(error, "KernelEntry kernel_id must be non-empty");
  }
  if (entry.kernel_id.find('\0') != std::string::npos) {
    return fail(error, "KernelEntry kernel_id must not contain NUL");
  }
  if (!valid_spec_op_id(entry.op_id, registry, true)) {
    return fail(error, "KernelEntry op_id is not a valid qbin-v3 op ID");
  }
  if (!valid_backend_id(static_cast<uint32_t>(entry.backend))) {
    return fail(error, "KernelEntry backend is out of range");
  }
  if (entry.fusion_kind > static_cast<uint16_t>(FusionKind::Custom)) {
    return fail(error, "KernelEntry fusion_kind out of range");
  }
  if ((entry.features & ~kKernelFeatureKnownMask) != 0) {
    return fail(error, "KernelEntry features has reserved bits set");
  }
  const bool has_det_bit =
      (entry.features & kKernelFeatureDeterministic) != 0;
  if (entry.deterministic != has_det_bit) {
    return fail(error,
                "KernelEntry deterministic flag disagrees with "
                "kKernelFeatureDeterministic");
  }
  if (entry.fallback &&
      (entry.features &
       (kKernelFeatureReference | kKernelFeaturePortable)) == 0) {
    return fail(error,
                "fallback KernelEntry must declare reference or portable "
                "feature");
  }
  if (entry.min_batch != 0 && entry.max_tokens != 0 &&
      entry.min_batch > entry.max_tokens) {
    return fail(error, "KernelEntry min_batch exceeds max_tokens");
  }
  if (entry.workspace_bytes != 0 && (entry.workspace_bytes & 63u) != 0) {
    return fail(error, "KernelEntry workspace_bytes must be 64-aligned");
  }
  if (entry.occupancy_target > 100u) {
    return fail(error, "KernelEntry occupancy_target exceeds 100");
  }
  if (entry.kernel_version < kKernelMinVersion) {
    return fail(error, "KernelEntry kernel_version must be >= 1");
  }
  if (entry.payload_version < 1u) {
    return fail(error, "KernelEntry payload_version must be >= 1");
  }
  if (!std::isfinite(entry.effective_bandwidth_bytes_per_second) ||
      entry.effective_bandwidth_bytes_per_second < 0.0) {
    return fail(error,
                "KernelEntry effective_bandwidth_bytes_per_second must be "
                "finite and non-negative");
  }
  return true;
}

bool insert_entry(std::vector<KernelEntry>& entries,
                  const KernelEntry& entry, std::string* error) {
  auto it = std::lower_bound(
      entries.begin(), entries.end(), entry.kernel_id,
      [](const KernelEntry& existing, const std::string& id) {
        return existing.kernel_id < id;
      });
  if (it != entries.end() && it->kernel_id == entry.kernel_id) {
    return fail(error, "duplicate kernel_id '" + entry.kernel_id + "'");
  }
  entries.insert(it, entry);
  return true;
}

bool kernel_pointer_less(const KernelEntry* a, const KernelEntry* b) {
  if (a->priority != b->priority) return a->priority < b->priority;
  return a->kernel_id < b->kernel_id;
}

uint32_t effective_min_batch(const KernelEntry& entry) {
  return entry.min_batch == 0 ? 1u : entry.min_batch;
}

bool entry_accepts_batch(const KernelEntry& entry, uint32_t batch_tokens) {
  if (batch_tokens == 0) return true;
  if (batch_tokens < effective_min_batch(entry)) return false;
  if (entry.max_tokens != 0 && batch_tokens > entry.max_tokens) return false;
  return true;
}

bool parse_u32(const std::string& s, uint32_t& out) {
  if (s.empty()) return false;
  uint64_t value = 0;
  for (char ch : s) {
    if (ch < '0' || ch > '9') return false;
    value = value * 10u + static_cast<uint64_t>(ch - '0');
    if (value > std::numeric_limits<uint32_t>::max()) return false;
  }
  out = static_cast<uint32_t>(value);
  return true;
}

bool parse_backend(const std::string& value, uint32_t& out) {
  for (uint32_t id = 0; id <= 7; ++id) {
    if (value == backend_id_name(id)) {
      out = id;
      return true;
    }
  }
  uint32_t numeric = 0;
  if (parse_u32(value, numeric) && valid_backend_id(numeric)) {
    out = numeric;
    return true;
  }
  return false;
}

bool parse_bool_string(const std::string& value, bool& out) {
  if (value == "true" || value == "1") {
    out = true;
    return true;
  }
  if (value == "false" || value == "0") {
    out = false;
    return true;
  }
  return false;
}

bool hint_applies_to_request(const KernelHintRec& hint,
                             const KernelSelectionRequest& request) {
  if (hint.op_id != request.op_id) return false;
  if (hint.node_kind != 0 && request.node_kind != 0 &&
      hint.node_kind != request.node_kind) {
    return false;
  }
  if (hint.tensor_id != kNoneId && hint.tensor_id != request.tensor_id) {
    return false;
  }
  if (hint.layer_id != kNoneId && hint.layer_id != request.layer_id) {
    return false;
  }
  if (hint.expert_id != kNoneId && hint.expert_id != request.expert_id) {
    return false;
  }
  return true;
}

// Returns true when `entry` satisfies all constraints encoded by `hint`.
// `recognized_key` is false for forward-compatible unknown hint keys, which
// are treated as non-constraining rather than unsatisfiable.
bool hint_matches_entry(const KernelHintRec& hint, const KernelEntry& entry,
                        const StringTable& strings, bool& recognized_key) {
  recognized_key = true;
  if (entry.fallback && (hint.flags & kHintFlagFallbackAllowed) == 0) {
    return false;
  }
  if (hint.backend_id != 0 &&
      static_cast<uint32_t>(entry.backend) != hint.backend_id) {
    return false;
  }
  if (hint.kernel_variant_str != 0) {
    if (!strings.contains(hint.kernel_variant_str)) return false;
    const std::string* variant = strings.get(hint.kernel_variant_str);
    if (variant != nullptr && !variant->empty() && entry.variant != *variant) {
      return false;
    }
  }
  if (hint.tile_m != 0 && entry.tile_m != hint.tile_m) return false;
  if (hint.tile_n != 0 && entry.tile_n != hint.tile_n) return false;
  if (hint.tile_k != 0 && entry.tile_k != hint.tile_k) return false;
  if (hint.workgroup_size != 0 &&
      entry.workgroup_size != hint.workgroup_size) {
    return false;
  }
  if (hint.occupancy_target != 0 &&
      entry.occupancy_target != hint.occupancy_target) {
    return false;
  }
  if (!strings.contains(hint.key_str) ||
      !strings.contains(hint.value_str)) {
    return false;
  }
  const std::string* key = strings.get(hint.key_str);
  const std::string* value = strings.get(hint.value_str);
  if (key == nullptr || value == nullptr) return false;

  if (*key == "kernel" || *key == "kernel_id" ||
      *key == "preferred_kernel_id") {
    return value->empty() ? false : entry.kernel_id == *value;
  }
  if (*key == "variant" || *key == "kernel_variant") {
    return entry.variant == *value;
  }
  if (*key == "backend" || *key == "backend_id") {
    uint32_t backend = 0;
    if (!parse_backend(*value, backend)) return false;
    return static_cast<uint32_t>(entry.backend) == backend;
  }
  if (*key == "tile_m") {
    uint32_t v = 0;
    return parse_u32(*value, v) && entry.tile_m == v;
  }
  if (*key == "tile_n") {
    uint32_t v = 0;
    return parse_u32(*value, v) && entry.tile_n == v;
  }
  if (*key == "tile_k") {
    uint32_t v = 0;
    return parse_u32(*value, v) && entry.tile_k == v;
  }
  if (*key == "workgroup_size") {
    uint32_t v = 0;
    return parse_u32(*value, v) && entry.workgroup_size == v;
  }
  if (*key == "occupancy_target") {
    uint32_t v = 0;
    return parse_u32(*value, v) && entry.occupancy_target == v;
  }
  if (*key == "priority") {
    uint32_t v = 0;
    return parse_u32(*value, v) && entry.priority == v;
  }
  if (*key == "op_id") {
    uint32_t v = 0;
    return parse_u32(*value, v) && entry.op_id == v;
  }
  if (*key == "fusion_kind" || *key == "kind") {
    uint32_t v = 0;
    return parse_u32(*value, v) &&
           static_cast<uint32_t>(entry.fusion_kind) == v;
  }
  if (*key == "fallback") {
    bool v = false;
    return parse_bool_string(*value, v) && entry.fallback == v;
  }
  if (*key == "deterministic") {
    bool v = false;
    return parse_bool_string(*value, v) && entry.deterministic == v;
  }
  recognized_key = false;
  return true;
}

}  // namespace

bool make_kernel_entry_from_fused(const FusedKernelDesc& desc,
                                  const StringTable& strings,
                                  KernelEntry& out, std::string* error) {
  if (desc.name_str == 0 || !strings.contains(desc.name_str)) {
    return fail(error, "FusedKernelDesc name_str is not a valid string ID");
  }
  const std::string* name = strings.get(desc.name_str);
  if (name == nullptr || name->empty()) {
    return fail(error, "FusedKernelDesc name_str must be non-empty");
  }
  if (!strings.contains(desc.arch_str)) {
    return fail(error, "FusedKernelDesc arch_str invalid");
  }
  if (!strings.contains(desc.variant_str)) {
    return fail(error, "FusedKernelDesc variant_str invalid");
  }
  if (desc.op_id == 0 || !valid_spec_op_id(desc.op_id, nullptr, true)) {
    return fail(error, "FusedKernelDesc op_id is not a valid qbin-v3 op ID");
  }
  if (!valid_backend_id(desc.backend_id)) {
    return fail(error, "FusedKernelDesc backend_id out of range");
  }
  if (desc.kind > static_cast<uint16_t>(FusionKind::Custom)) {
    return fail(error, "FusedKernelDesc kind out of range");
  }
  if ((desc.flags & ~kFusedKnownFlags) != 0) {
    return fail(error, "FusedKernelDesc has reserved flag bits set");
  }
  if (desc.node_count == 0) {
    return fail(error, "FusedKernelDesc node_count must be > 0");
  }
  if (desc.input_count == 0 || desc.output_count == 0) {
    return fail(error,
                "FusedKernelDesc input_count/output_count must be > 0");
  }
  if (desc.min_batch != 0 && desc.max_tokens != 0 &&
      desc.min_batch > desc.max_tokens) {
    return fail(error, "FusedKernelDesc min_batch exceeds max_tokens");
  }
  if (desc.workspace_bytes != 0 && (desc.workspace_bytes & 63u) != 0) {
    return fail(error, "FusedKernelDesc workspace_bytes must be 64-aligned");
  }

  const std::string* arch = strings.get(desc.arch_str);
  const std::string* variant = strings.get(desc.variant_str);
  KernelEntry entry;
  entry.kernel_id = *name;
  if (variant != nullptr && !variant->empty()) {
    entry.kernel_id += ".";
    entry.kernel_id += *variant;
  }
  if (arch != nullptr && !arch->empty()) {
    entry.kernel_id += ".";
    entry.kernel_id += *arch;
  }
  entry.op_id = desc.op_id;
  entry.backend = static_cast<BackendId>(desc.backend_id);
  entry.fusion_kind = desc.kind;
  entry.features = kKernelFeatureDeterministic;
  if ((desc.flags & kFusedFlagSupportsI8) != 0) {
    entry.features |= kKernelFeatureI8;
  }
  if ((desc.flags & kFusedFlagSupportsI4) != 0) {
    entry.features |= kKernelFeatureI4;
  }
  if ((desc.flags & kFusedFlagSupportsFp8) != 0) {
    entry.features |= kKernelFeatureFp8;
  }
  if ((desc.flags & kFusedFlagSupportsBf16) != 0) {
    entry.features |= kKernelFeatureBf16;
  }
  if ((desc.flags & kFusedFlagSupportsIgpu) != 0) {
    entry.features |= kKernelFeatureIgpu;
  }
  entry.priority = desc.kernel_id;
  entry.deterministic = true;
  entry.fallback = false;
  entry.min_batch = desc.min_batch;
  entry.max_tokens = desc.max_tokens;
  entry.input_count = desc.input_count;
  entry.output_count = desc.output_count;
  entry.workspace_bytes = desc.workspace_bytes;
  entry.kernel_version = kKernelMinVersion;
  entry.payload_version = kKernelPayloadVersion;
  entry.effective_bandwidth_bytes_per_second = 0.0;
  entry.fixed_bytes_per_call = 0;
  entry.variant = variant != nullptr ? *variant : std::string();
  entry.arch = arch != nullptr ? *arch : std::string();

  if (!validate_kernel_entry(entry, nullptr, error)) return false;
  out = std::move(entry);
  return true;
}

bool kernel_entry_compatible(const KernelEntry& entry,
                             const KernelCompatibilityRequirements& req,
                             std::string* reason) {
  if (!validate_kernel_entry(entry, nullptr, reason)) return false;
  if (req.op_id != 0 && entry.op_id != req.op_id) {
    return fail(reason, "kernel op_id does not match requirement");
  }
  if (req.backend != BackendId::Auto && entry.backend != req.backend) {
    return fail(reason, "kernel backend does not match requirement");
  }
  if ((entry.features & req.required_features) != req.required_features) {
    return fail(reason, "kernel lacks required features");
  }
  if (req.min_version > req.max_version) {
    return fail(reason, "invalid version requirement range");
  }
  if (entry.kernel_version < req.min_version ||
      (req.max_version != 0 && entry.kernel_version > req.max_version)) {
    return fail(reason, "kernel_version outside requirement range");
  }
  if (entry.payload_version < req.min_version ||
      (req.max_version != 0 && entry.payload_version > req.max_version)) {
    return fail(reason, "payload_version outside requirement range");
  }
  if (req.deterministic_only &&
      (!entry.deterministic ||
       (entry.features & kKernelFeatureDeterministic) == 0)) {
    return fail(reason, "kernel is not deterministic");
  }
  if (!entry_accepts_batch(entry, req.batch_tokens)) {
    return fail(reason, "kernel does not support requested batch/tokens");
  }
  return true;
}

bool negotiate_kernel_version(const KernelEntry& entry,
                              uint32_t peer_min_version,
                              uint32_t peer_max_version,
                              uint32_t& out_version, std::string* error) {
  if (peer_min_version == 0 || peer_min_version > peer_max_version) {
    return fail(error, "invalid peer kernel version range");
  }
  if (entry.kernel_version < kKernelMinVersion ||
      entry.payload_version < 1u) {
    return fail(error, "KernelEntry has invalid version fields");
  }
  if (entry.kernel_version < peer_min_version ||
      entry.kernel_version > peer_max_version) {
    return fail(error, "KernelEntry kernel_version not in peer range");
  }
  if (entry.payload_version < peer_min_version ||
      entry.payload_version > peer_max_version) {
    return fail(error, "KernelEntry payload_version not in peer range");
  }
  out_version = entry.kernel_version;
  return true;
}

KernelVersionRange kernel_section_supported_versions(uint32_t section_id) {
  KernelVersionRange range;
  if (section_id == kSectionKernelSelectionHints ||
      section_id == kSectionFusedKernels ||
      section_id == kSectionOffloadMap) {
    range.min_version = kKernelPayloadVersion;
    range.max_version = kKernelPayloadVersion;
    range.valid = true;
  }
  return range;
}

bool negotiate_kernel_section_version(uint32_t section_id,
                                      uint32_t peer_min_version,
                                      uint32_t peer_max_version,
                                      uint32_t& out_version,
                                      std::string* error) {
  const KernelVersionRange range =
      kernel_section_supported_versions(section_id);
  if (!range.valid) {
    return fail(error, "unknown kernel section ID " +
                           std::to_string(section_id));
  }
  if (peer_min_version == 0 || peer_min_version > peer_max_version) {
    return fail(error, "invalid peer payload version range");
  }
  const uint32_t low = std::max(range.min_version, peer_min_version);
  const uint32_t high = std::min(range.max_version, peer_max_version);
  if (low > high) {
    return fail(error, "no common payload version for kernel section");
  }
  out_version = high;
  return true;
}

bool offload_entry_compatible(const OffloadRec& entry,
                              const OffloadCompatibilityRequirements& req,
                              std::string* reason) {
  if ((entry.flags & ~kOffloadKnownFlags) != 0) {
    return fail(reason, "OffloadRec has reserved flag bits set");
  }
  if (entry.residency > static_cast<uint16_t>(OffloadResidency::Auto)) {
    return fail(reason, "OffloadRec residency out of range");
  }
  if ((entry.data_offset & 63u) != 0) {
    return fail(reason, "OffloadRec data_offset is not 64-byte aligned");
  }
  if (entry.alignment != 0) {
    const uint32_t a = entry.alignment;
    if ((a & (a - 1u)) != 0 || a < 64u || a > (1u << 20)) {
      return fail(reason, "OffloadRec alignment out of range");
    }
  }
  if ((entry.flags & req.required_flags) != req.required_flags) {
    return fail(reason, "OffloadRec lacks required flags");
  }
  if (req.require_zero_copy) {
    if ((entry.flags & kOffloadFlagZeroCopyEligible) == 0) {
      return fail(reason, "OffloadRec is not zero-copy eligible");
    }
    if (entry.residency ==
        static_cast<uint16_t>(OffloadResidency::DiskStream)) {
      return fail(reason, "disk-stream entry cannot be zero-copy");
    }
  }
  if (req.require_device_residency) {
    if (entry.residency !=
            static_cast<uint16_t>(OffloadResidency::Device) &&
        entry.residency !=
            static_cast<uint16_t>(OffloadResidency::UnifiedShared)) {
      return fail(reason, "OffloadRec is not device-resident");
    }
  }
  if (req.available_device_count != 0 &&
      entry.device_id >= req.available_device_count) {
    return fail(reason, "OffloadRec device_id not available");
  }
  return true;
}

bool KernelStore::register_kernel(const KernelEntry& entry,
                                  const OpRegistry* registry,
                                  std::string* error) {
  if (!validate_kernel_entry(entry, registry, error)) return false;
  return insert_entry(kernels_, entry, error);
}

bool KernelStore::register_kernel(const KernelEntry& entry,
                                  std::string* error) {
  return register_kernel(entry, nullptr, error);
}

bool KernelStore::register_kernels(const std::vector<KernelEntry>& entries,
                                   const OpRegistry* registry,
                                   std::string* error) {
  std::vector<KernelEntry> updated = kernels_;
  for (const KernelEntry& entry : entries) {
    if (!validate_kernel_entry(entry, registry, error)) return false;
    if (!insert_entry(updated, entry, error)) return false;
  }
  kernels_.swap(updated);
  return true;
}

bool KernelStore::unregister_kernel(const std::string& kernel_id,
                                    std::string* error) {
  auto it = std::lower_bound(
      kernels_.begin(), kernels_.end(), kernel_id,
      [](const KernelEntry& existing, const std::string& id) {
        return existing.kernel_id < id;
      });
  if (it == kernels_.end() || it->kernel_id != kernel_id) {
    return fail(error, "kernel_id not registered: " + kernel_id);
  }
  kernels_.erase(it);
  return true;
}

void KernelStore::clear() {
  kernels_.clear();
  has_kernel_hints_ = false;
  kernel_hints_ = KernelHints{};
  hint_strings_ = StringTable{};
  has_fused_kernels_ = false;
  fused_kernels_ = FusedKernels{};
  has_offload_map_ = false;
  offload_map_ = OffloadMap{};
  offload_tensor_sizes_.clear();
}

const KernelEntry* KernelStore::find(const std::string& kernel_id) const {
  auto it = std::lower_bound(
      kernels_.begin(), kernels_.end(), kernel_id,
      [](const KernelEntry& existing, const std::string& id) {
        return existing.kernel_id < id;
      });
  if (it == kernels_.end() || it->kernel_id != kernel_id) return nullptr;
  return &(*it);
}

std::vector<const KernelEntry*> KernelStore::find_by_op(
    uint32_t op_id) const {
  std::vector<const KernelEntry*> out;
  for (const KernelEntry& entry : kernels_) {
    if (entry.op_id == op_id) out.push_back(&entry);
  }
  std::sort(out.begin(), out.end(), kernel_pointer_less);
  return out;
}

std::vector<const KernelEntry*> KernelStore::find_by_backend(
    BackendId backend) const {
  std::vector<const KernelEntry*> out;
  for (const KernelEntry& entry : kernels_) {
    if (entry.backend == backend) out.push_back(&entry);
  }
  std::sort(out.begin(), out.end(), kernel_pointer_less);
  return out;
}

std::vector<const KernelEntry*> KernelStore::find_by_op_and_backend(
    uint32_t op_id, BackendId backend) const {
  std::vector<const KernelEntry*> out;
  for (const KernelEntry& entry : kernels_) {
    if (entry.op_id == op_id && entry.backend == backend) {
      out.push_back(&entry);
    }
  }
  std::sort(out.begin(), out.end(), kernel_pointer_less);
  return out;
}

bool KernelStore::select(const KernelSelectionRequest& request,
                         KernelSelectionResult& result,
                         std::string* error) const {
  return select_impl(request, true, result, error);
}

bool KernelStore::select_without_hints(const KernelSelectionRequest& request,
                                       KernelSelectionResult& result,
                                       std::string* error) const {
  return select_impl(request, false, result, error);
}

bool KernelStore::select_impl(const KernelSelectionRequest& request,
                              bool use_hints,
                              KernelSelectionResult& result,
                              std::string* error) const {
  result = KernelSelectionResult{};
  if ((request.required_features & ~kKernelFeatureKnownMask) != 0) {
    return fail(error, "selection request has unknown feature bits");
  }
  if (!valid_backend_id(static_cast<uint32_t>(request.preferred_backend))) {
    return fail(error, "selection request preferred_backend out of range");
  }
  if (request.deterministic_only &&
      (request.required_features & kKernelFeatureDeterministic) == 0) {
    // deterministic_only is enforced below in addition to required_features.
  }

  std::vector<const KernelEntry*> candidates;
  for (const KernelEntry& entry : kernels_) {
    if (request.op_id != 0 && entry.op_id != request.op_id) continue;
    if ((entry.features & request.required_features) !=
        request.required_features) {
      continue;
    }
    if (request.deterministic_only &&
        (!entry.deterministic ||
         (entry.features & kKernelFeatureDeterministic) == 0)) {
      continue;
    }
    if (!entry_accepts_batch(entry, request.batch_tokens)) continue;
    if (!request.allow_fallback && entry.fallback) continue;
    candidates.push_back(&entry);
  }
  if (candidates.empty()) {
    return fail(error, "no kernel satisfies base selection constraints");
  }

  const bool header_strict =
      use_hints && has_kernel_hints_ &&
      (kernel_hints_.header.flags & kKernelHintsFlagStrictPreferred) != 0;
  const bool strict_hints =
      request.strict_preferred || header_strict;

  if (strict_hints && request.preferred_backend != BackendId::Auto) {
    std::vector<const KernelEntry*> filtered;
    for (const KernelEntry* entry : candidates) {
      if (entry->backend == request.preferred_backend) {
        filtered.push_back(entry);
      }
    }
    if (filtered.empty()) {
      return fail(error, "strict preferred backend is unavailable");
    }
    candidates.swap(filtered);
  }

  const KernelHintRec* applied_hint = nullptr;
  bool required_hint_satisfied = true;
  bool preferred_hint_satisfied = true;
  bool used_hint_fallback = false;
  std::string selected_reason;

  if (use_hints && request.apply_stored_hints && has_kernel_hints_ &&
      !kernel_hints_.hints.empty()) {
    std::vector<const KernelHintRec*> applicable;
    for (const KernelHintRec& hint : kernel_hints_.hints) {
      if (hint_applies_to_request(hint, request)) {
        applicable.push_back(&hint);
      }
    }
    std::sort(applicable.begin(), applicable.end(),
              [](const KernelHintRec* a, const KernelHintRec* b) {
                return std::tie(a->priority, a->op_id, a->key_str,
                                a->tensor_id) <
                       std::tie(b->priority, b->op_id, b->key_str,
                                b->tensor_id);
              });
    for (const KernelHintRec* hint : applicable) {
      std::vector<const KernelEntry*> matched;
      bool all_recognized = true;
      for (const KernelEntry* entry : candidates) {
        bool recognized = true;
        if (hint_matches_entry(*hint, *entry, hint_strings_, recognized)) {
          matched.push_back(entry);
        }
        all_recognized = all_recognized && recognized;
      }
      (void)all_recognized;
      const bool required = (hint->flags & kHintFlagRequired) != 0;
      if (required) {
        if (matched.empty()) {
          required_hint_satisfied = false;
          result.required_hint_satisfied = false;
          result.preferred_hint_satisfied = preferred_hint_satisfied;
          result.reason = "required kernel hint unsatisfied";
          return fail(error, "required kernel hint cannot be satisfied");
        }
        candidates.swap(matched);
        if (applied_hint == nullptr) applied_hint = hint;
        selected_reason = "required_hint";
      } else {
        if (!matched.empty()) {
          candidates.swap(matched);
          if (applied_hint == nullptr) applied_hint = hint;
          if (selected_reason.empty()) selected_reason = "hint";
        } else {
          preferred_hint_satisfied = false;
          if (!all_recognized) {
            // Unknown hint key is ignored for forward compatibility.
            continue;
          }
          if (strict_hints || !request.allow_fallback) {
            result.required_hint_satisfied = required_hint_satisfied;
            result.preferred_hint_satisfied = false;
            result.reason = "preferred kernel hint unsatisfied";
            return fail(error, "preferred kernel hint cannot be satisfied");
          }
          used_hint_fallback = true;
          selected_reason = "hint_unsatisfied_fallback";
        }
      }
    }
  }

  if (candidates.empty()) {
    return fail(error, "no kernel remains after hint filtering");
  }

  const BackendId preferred = request.preferred_backend;
  std::sort(candidates.begin(), candidates.end(),
            [preferred](const KernelEntry* a, const KernelEntry* b) {
              const bool a_fallback = a->fallback;
              const bool b_fallback = b->fallback;
              if (a_fallback != b_fallback) return !a_fallback;
              const bool a_backend =
                  preferred != BackendId::Auto && a->backend == preferred;
              const bool b_backend =
                  preferred != BackendId::Auto && b->backend == preferred;
              if (a_backend != b_backend) return a_backend;
              if (a->priority != b->priority) return a->priority < b->priority;
              return a->kernel_id < b->kernel_id;
            });

  const KernelEntry* chosen = candidates.front();
  result.kernel = chosen;
  result.selected_kernel_id = chosen->kernel_id;
  result.used_fallback = chosen->fallback;
  result.required_hint_satisfied = required_hint_satisfied;
  result.preferred_hint_satisfied = preferred_hint_satisfied;
  result.applied_hint = applied_hint;

  if (!selected_reason.empty()) {
    result.reason = selected_reason;
  } else if (chosen->fallback) {
    result.reason = "fallback";
  } else {
    result.reason = "priority";
  }
  if ((used_hint_fallback || preferred_hint_satisfied == false) &&
      result.reason.find("fallback") == std::string::npos) {
    result.reason += "+fallback";
  }
  if (chosen->fallback) result.used_fallback = true;
  return true;
}

bool KernelStore::set_kernel_hints(const KernelHints& hints,
                                   const StringTable& strings,
                                   const OpRegistry* registry,
                                   uint32_t tensor_count,
                                   std::string* error) {
  std::vector<uint8_t> payload;
  if (!encode_kernel_hints(hints, payload, error)) return false;
  KernelHints canonical;
  if (!decode_kernel_hints(ByteSpan(payload.data(), payload.size()),
                           canonical, error)) {
    return false;
  }
  if (!validate_kernel_hints(canonical, strings, registry, tensor_count,
                             error)) {
    return false;
  }
  kernel_hints_ = std::move(canonical);
  hint_strings_ = strings;
  has_kernel_hints_ = true;
  return true;
}

bool KernelStore::set_fused_kernels(const FusedKernels& fused,
                                    const StringTable& strings,
                                    const OpRegistry* registry,
                                    uint32_t graph_node_count,
                                    std::string* error) {
  std::vector<uint8_t> payload;
  if (!encode_fused_kernels(fused, payload, error)) return false;
  FusedKernels canonical;
  if (!decode_fused_kernels(ByteSpan(payload.data(), payload.size()),
                            canonical, error)) {
    return false;
  }
  if (!validate_fused_kernels(canonical, strings, registry, graph_node_count,
                              error)) {
    return false;
  }
  fused_kernels_ = std::move(canonical);
  has_fused_kernels_ = true;
  return true;
}

bool KernelStore::set_offload_map(const OffloadMap& map,
                                  const StringTable& strings,
                                  const std::vector<uint64_t>& tensor_sizes,
                                  std::string* error) {
  std::vector<uint8_t> payload;
  if (!encode_offload_map(map, &tensor_sizes, payload, error)) return false;
  OffloadMap canonical;
  if (!decode_offload_map(ByteSpan(payload.data(), payload.size()),
                          canonical, error)) {
    return false;
  }
  if (!validate_offload_map(canonical, strings, tensor_sizes, error)) {
    return false;
  }
  offload_map_ = std::move(canonical);
  offload_tensor_sizes_ = tensor_sizes;
  has_offload_map_ = true;
  return true;
}

bool KernelStore::apply_section_payload(
    uint32_t section_id, uint32_t payload_version, graph::ByteSpan payload,
    const StringTable& strings, const OpRegistry* registry,
    const std::vector<uint64_t>* tensor_sizes, uint32_t graph_node_count,
    std::string* error) {
  if (!valid_section_payload_version(section_id, payload_version)) {
    return fail(error, "unsupported payload version for kernel section " +
                           std::to_string(section_id));
  }
  if (section_id == kSectionKernelSelectionHints) {
    KernelHints hints;
    if (!decode_kernel_hints(payload, hints, error)) return false;
    const uint32_t tensor_count =
        tensor_sizes != nullptr && tensor_sizes->size() <= kNoneId - 1
            ? static_cast<uint32_t>(tensor_sizes->size())
            : kNoneId;
    return set_kernel_hints(hints, strings, registry, tensor_count, error);
  }
  if (section_id == kSectionFusedKernels) {
    FusedKernels fused;
    if (!decode_fused_kernels(payload, fused, error)) return false;
    return set_fused_kernels(fused, strings, registry, graph_node_count,
                             error);
  }
  if (section_id == kSectionOffloadMap) {
    if (tensor_sizes == nullptr) {
      return fail(error, "OffloadMap requires tensor_sizes metadata");
    }
    OffloadMap map;
    if (!decode_offload_map(payload, map, error)) return false;
    return set_offload_map(map, strings, *tensor_sizes, error);
  }
  return fail(error, "section is not a kernel store section");
}

bool KernelStore::encode_section(uint32_t section_id,
                                 std::vector<uint8_t>& out,
                                 std::string* error) const {
  if (section_id == kSectionKernelSelectionHints) {
    if (!has_kernel_hints_) {
      return fail(error, "KernelSelectionHints section not set");
    }
    return encode_kernel_hints(kernel_hints_, out, error);
  }
  if (section_id == kSectionFusedKernels) {
    if (!has_fused_kernels_) {
      return fail(error, "FusedKernels section not set");
    }
    return encode_fused_kernels(fused_kernels_, out, error);
  }
  if (section_id == kSectionOffloadMap) {
    if (!has_offload_map_) {
      return fail(error, "OffloadMap section not set");
    }
    return encode_offload_map(offload_map_, &offload_tensor_sizes_, out,
                              error);
  }
  return fail(error, "section is not a kernel store section");
}

bool KernelStore::validate_all(const StringTable& strings,
                               const OpRegistry* registry,
                               const std::vector<uint64_t>* tensor_sizes,
                               uint32_t graph_node_count,
                               std::string* error) const {
  if (has_kernel_hints_) {
    const uint32_t tensor_count =
        tensor_sizes != nullptr && tensor_sizes->size() <= kNoneId - 1
            ? static_cast<uint32_t>(tensor_sizes->size())
            : kNoneId;
    if (!validate_kernel_hints(kernel_hints_, strings, registry,
                               tensor_count, error)) {
      return false;
    }
  }
  if (has_fused_kernels_) {
    if (!validate_fused_kernels(fused_kernels_, strings, registry,
                                graph_node_count, error)) {
      return false;
    }
  }
  if (has_offload_map_) {
    const std::vector<uint64_t>& sizes =
        tensor_sizes != nullptr ? *tensor_sizes : offload_tensor_sizes_;
    if (!validate_offload_map(offload_map_, strings, sizes, error)) {
      return false;
    }
  }
  return true;
}

}  // namespace kernels
}  // namespace qbin
