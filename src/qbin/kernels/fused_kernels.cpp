#include "fused_kernels.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <map>
#include <set>
#include <tuple>
#include <utility>

namespace qbin {
namespace kernels {

namespace {

using graph::OpId;
using graph::kInvalidOpId;
using graph::v3::StringTable;

bool fail(std::string* error, const std::string& message) {
  if (error != nullptr) *error = message;
  return false;
}

void write_u16_le(uint8_t* p, uint16_t v) {
  p[0] = static_cast<uint8_t>(v & 0xFFu);
  p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
}

void write_u32_le(uint8_t* p, uint32_t v) {
  for (unsigned i = 0; i < 4; ++i) {
    p[i] = static_cast<uint8_t>((v >> (8u * i)) & 0xFFu);
  }
}

void write_u64_le(uint8_t* p, uint64_t v) {
  for (unsigned i = 0; i < 8; ++i) {
    p[i] = static_cast<uint8_t>((v >> (8u * i)) & 0xFFu);
  }
}

uint16_t read_u16_le(const uint8_t* p) {
  return static_cast<uint16_t>(p[0]) |
         static_cast<uint16_t>(static_cast<uint16_t>(p[1]) << 8);
}

uint32_t read_u32_le(const uint8_t* p) {
  uint32_t v = 0;
  for (unsigned i = 0; i < 4; ++i) {
    v |= static_cast<uint32_t>(p[i]) << (8u * i);
  }
  return v;
}

uint64_t read_u64_le(const uint8_t* p) {
  uint64_t v = 0;
  for (unsigned i = 0; i < 8; ++i) {
    v |= static_cast<uint64_t>(p[i]) << (8u * i);
  }
  return v;
}

bool valid_string_id(const StringTable& strings, uint32_t id) {
  return strings.contains(id);
}

bool valid_nonempty_string_id(const StringTable& strings, uint32_t id,
                              std::string* error, const char* what) {
  if (!strings.contains(id)) {
    return fail(error, std::string(what) + " references invalid string id " +
                           std::to_string(id));
  }
  if (id == 0 || strings.get(id)->empty()) {
    return fail(error, std::string(what) + " must name a non-empty string");
  }
  return true;
}

bool spec_op_exists_in_registry(uint32_t spec_op_id,
                                const graph::OpRegistry* registry) {
  if (spec_op_id == 0) return false;
  if (spec_op_id < graph::kFirstCustomOpId) {
    const OpId mapped = graph::v3::graph_op_id_from_qbin_v3(spec_op_id);
    return mapped != kInvalidOpId && graph::is_builtin_op_id(mapped);
  }
  if (registry == nullptr) return false;
  return registry->find(spec_op_id) != nullptr;
}

bool hint_less(const KernelHintRec& a, const KernelHintRec& b) {
  if (a.priority != b.priority) return a.priority < b.priority;
  if (a.op_id != b.op_id) return a.op_id < b.op_id;
  if (a.key_str != b.key_str) return a.key_str < b.key_str;
  return a.tensor_id < b.tensor_id;
}

bool validate_hint_structure(const KernelHints& hints, std::string* error) {
  if ((hints.header.flags & ~kKernelHintsKnownFlags) != 0) {
    return fail(error, "KernelHintsHeader has reserved flags set");
  }
  for (size_t i = 0; i < hints.hints.size(); ++i) {
    const KernelHintRec& h = hints.hints[i];
    if (h.op_id == 0) {
      return fail(error, "KernelHintRec op_id 0 is invalid");
    }
    if (h.node_kind > 7u) {
      return fail(error, "KernelHintRec node_kind out of range");
    }
    if (h.key_str == 0) {
      return fail(error, "KernelHintRec key_str must be non-empty");
    }
    if ((h.flags & ~kHintKnownFlags) != 0) {
      return fail(error, "KernelHintRec has reserved flag bits set");
    }
    if (!valid_backend_id(h.backend_id)) {
      return fail(error, "KernelHintRec backend_id out of range");
    }
    if (h.occupancy_target > 100u) {
      return fail(error, "KernelHintRec occupancy_target exceeds 100");
    }
    if (i > 0 && !hint_less(hints.hints[i - 1], h)) {
      return fail(error,
                  "KernelHintRec records not strictly sorted/unique by "
                  "(priority, op_id, key_str, tensor_id)");
    }
  }
  return true;
}

uint16_t expected_node_kind_for_spec_op(uint32_t spec_op_id) {
  // MATMUL=4, LINEAR=5 -> matmul; ATTENTION=13 -> attention;
  // LAYERNORM=7, RMSNORM=8 -> norm; activations 9..12 -> activation.
  if (spec_op_id == 4 || spec_op_id == 5) return 1;
  if (spec_op_id == 13) return 2;
  if (spec_op_id == 7 || spec_op_id == 8) return 3;
  if (spec_op_id >= 9 && spec_op_id <= 12) return 4;
  return 0;
}

void write_fused_desc(uint8_t* p, const FusedKernelDesc& d) {
  for (size_t i = 0; i < kFusedKernelDescSize; ++i) p[i] = 0;
  write_u32_le(p + 0, d.kernel_id);
  write_u32_le(p + 4, d.name_str);
  write_u16_le(p + 8, d.kind);
  write_u16_le(p + 10, d.flags);
  write_u32_le(p + 12, d.node_off);
  write_u32_le(p + 16, d.node_count);
  write_u32_le(p + 20, d.op_id);
  write_u32_le(p + 24, d.backend_id);
  write_u32_le(p + 28, d.input_count);
  write_u32_le(p + 32, d.output_count);
  write_u32_le(p + 36, d.max_tokens);
  write_u64_le(p + 40, d.workspace_bytes);
  write_u32_le(p + 48, d.min_batch);
  write_u32_le(p + 52, d.expected_launch_count);
  write_u32_le(p + 56, d.arch_str);
  write_u32_le(p + 60, d.variant_str);
}

FusedKernelDesc read_fused_desc(const uint8_t* p) {
  FusedKernelDesc d;
  d.kernel_id = read_u32_le(p + 0);
  d.name_str = read_u32_le(p + 4);
  d.kind = read_u16_le(p + 8);
  d.flags = read_u16_le(p + 10);
  d.node_off = read_u32_le(p + 12);
  d.node_count = read_u32_le(p + 16);
  d.op_id = read_u32_le(p + 20);
  d.backend_id = read_u32_le(p + 24);
  d.input_count = read_u32_le(p + 28);
  d.output_count = read_u32_le(p + 32);
  d.max_tokens = read_u32_le(p + 36);
  d.workspace_bytes = read_u64_le(p + 40);
  d.min_batch = read_u32_le(p + 48);
  d.expected_launch_count = read_u32_le(p + 52);
  d.arch_str = read_u32_le(p + 56);
  d.variant_str = read_u32_le(p + 60);
  return d;
}

bool validate_fused_structure(const FusedKernels& fused,
                              uint32_t graph_node_count,
                              std::string* error) {
  if ((fused.header.flags & ~kFusedKernelsKnownFlags) != 0) {
    return fail(error, "FusedKernelsHeader has reserved flags set");
  }
  uint64_t covered = 0;
  std::vector<std::pair<uint64_t, uint64_t>> ranges;
  ranges.reserve(fused.kernels.size());
  for (size_t i = 0; i < fused.kernels.size(); ++i) {
    const FusedKernelDesc& d = fused.kernels[i];
    if (d.kernel_id != i) {
      return fail(error,
                  "FusedKernelDesc kernel_id must be dense and equal record index");
    }
    if (d.name_str == 0) {
      return fail(error, "FusedKernelDesc name_str must be non-empty");
    }
    if (d.kind > 6u) {
      return fail(error, "FusedKernelDesc kind out of range");
    }
    if ((d.flags & ~kFusedKnownFlags) != 0) {
      return fail(error, "FusedKernelDesc has reserved flag bits set");
    }
    if (d.node_count == 0) {
      return fail(error, "FusedKernelDesc node_count must be > 0");
    }
    if (graph_node_count != kNoneId &&
        (d.node_off > graph_node_count ||
         d.node_count > graph_node_count - d.node_off)) {
      return fail(error, "FusedKernelDesc node slice out of graph bounds");
    }
    if (d.input_count == 0 || d.output_count == 0) {
      return fail(error, "FusedKernelDesc input_count/output_count must be > 0");
    }
    if (d.min_batch != 0 && d.max_tokens != 0 && d.min_batch > d.max_tokens) {
      return fail(error, "FusedKernelDesc min_batch exceeds max_tokens");
    }
    if (d.workspace_bytes != 0 && (d.workspace_bytes & 63u) != 0) {
      return fail(error, "FusedKernelDesc workspace_bytes must be 64-aligned");
    }
    if (!valid_backend_id(d.backend_id)) {
      return fail(error, "FusedKernelDesc backend_id out of range");
    }
    const uint64_t start = d.node_off;
    const uint64_t end = start + d.node_count;
    if (end < start) return fail(error, "FusedKernelDesc node slice overflow");
    ranges.emplace_back(start, end);
    covered += d.node_count;
    if (covered > std::numeric_limits<uint32_t>::max()) {
      return fail(error, "FusedKernels covered_node_count exceeds uint32");
    }
  }
  std::sort(ranges.begin(), ranges.end());
  for (size_t i = 1; i < ranges.size(); ++i) {
    if (ranges[i].first < ranges[i - 1].second) {
      return fail(error, "FusedKernelDesc node slices overlap");
    }
  }
  if (fused.header.covered_node_count != covered) {
    return fail(error,
                "FusedKernelsHeader covered_node_count does not match coverage");
  }
  return true;
}

bool validate_offload_structure(const OffloadMap& map, std::string* error) {
  if ((map.header.flags & ~kOffloadHeaderKnownFlags) != 0) {
    return fail(error, "OffloadHeader has reserved flags set");
  }
  if (map.header.device_budget_bytes != 0 &&
      map.header.total_offload_bytes > map.header.device_budget_bytes) {
    return fail(error, "OffloadHeader total bytes exceed device budget");
  }
  for (size_t i = 0; i < map.entries.size(); ++i) {
    const OffloadRec& e = map.entries[i];
    if (e.entry_id != i) {
      return fail(error, "OffloadRec entry_id must equal record index");
    }
    if ((e.flags & ~kOffloadKnownFlags) != 0) {
      return fail(error, "OffloadRec has reserved flag bits set");
    }
    if (e.residency > 4u) {
      return fail(error, "OffloadRec residency out of range");
    }
    if ((e.data_offset & 63u) != 0) {
      return fail(error, "OffloadRec data_offset must be 64-byte aligned");
    }
    if (e.alignment != 0) {
      const uint32_t a = e.alignment;
      const bool pow2 = (a & (a - 1u)) == 0;
      if (!pow2 || a < 64u || a > (1u << 20)) {
        return fail(error,
                    "OffloadRec alignment must be power of two in [64, 2^20]");
      }
    }
    if (map.header.device_count == 0) {
      if (e.device_id != 0) {
        return fail(error, "OffloadRec device_id must be 0 for single device");
      }
    } else if (e.device_id >= map.header.device_count) {
      return fail(error, "OffloadRec device_id out of range");
    }
    if (i > 0) {
      const OffloadRec& p = map.entries[i - 1];
      bool ordered = false;
      if (p.tensor_id != e.tensor_id) {
        ordered = p.tensor_id < e.tensor_id;
      } else if (p.layer_id != e.layer_id) {
        ordered = p.layer_id < e.layer_id;
      } else if (p.expert_id != e.expert_id) {
        ordered = p.expert_id < e.expert_id;
      } else {
        ordered = p.data_offset < e.data_offset;
      }
      if (!ordered) {
        return fail(error,
                    "OffloadRec records not strictly sorted/unique by "
                    "(tensor_id, layer_id, expert_id, data_offset)");
      }
    }
  }
  return true;
}

bool compute_offload_total(const OffloadMap& map,
                           const std::vector<uint64_t>& tensor_sizes,
                           uint64_t& total, std::string* error) {
  total = 0;
  for (size_t i = 0; i < map.entries.size(); ++i) {
    const OffloadRec& e = map.entries[i];
    if (e.tensor_id >= tensor_sizes.size()) {
      return fail(error, "OffloadRec tensor_id out of range");
    }
    const uint64_t tsize = tensor_sizes[e.tensor_id];
    if (e.data_offset > tsize) {
      return fail(error, "OffloadRec data_offset exceeds tensor size");
    }
    if (e.data_size != 0) {
      if (e.data_size > tsize - e.data_offset) {
        return fail(error, "OffloadRec data_size exceeds tensor bounds");
      }
    }
    if (i > 0 && map.entries[i - 1].tensor_id == e.tensor_id) {
      const OffloadRec& p = map.entries[i - 1];
      const uint64_t p_end =
          p.data_size == 0 ? tsize : p.data_offset + p.data_size;
      const uint64_t e_start = e.data_offset;
      if (e_start < p_end) {
        return fail(error, "OffloadRec byte ranges overlap for a tensor");
      }
    }
    if (e.residency == 1 || e.residency == 2 || e.residency == 3) {
      const uint64_t resolved = offload_entry_resolved_bytes(e, tsize);
      if (resolved > std::numeric_limits<uint64_t>::max() - total) {
        return fail(error, "OffloadHeader total_offload_bytes overflow");
      }
      total += resolved;
    }
  }
  return true;
}

}  // namespace

bool valid_backend_id(uint32_t backend_id) { return backend_id <= 7u; }

const char* backend_id_name(uint32_t backend_id) {
  switch (backend_id) {
    case 0: return "auto";
    case 1: return "cpu";
    case 2: return "cuda";
    case 3: return "metal";
    case 4: return "vulkan";
    case 5: return "opencl";
    case 6: return "igpu";
    case 7: return "custom";
    default: return "invalid";
  }
}

const char* hint_node_kind_name(uint32_t kind) {
  switch (kind) {
    case 0: return "any";
    case 1: return "matmul";
    case 2: return "attention";
    case 3: return "norm";
    case 4: return "activation";
    case 5: return "moe";
    case 6: return "conv";
    case 7: return "custom";
    default: return "invalid";
  }
}

const char* fusion_kind_name(uint16_t kind) {
  switch (kind) {
    case 0: return "fused_attention";
    case 1: return "fused_mlp";
    case 2: return "fused_norm_act";
    case 3: return "fused_qkv";
    case 4: return "fused_router";
    case 5: return "fused_conv";
    case 6: return "custom";
    default: return "invalid";
  }
}

const char* offload_residency_name(uint16_t residency) {
  switch (residency) {
    case 0: return "host";
    case 1: return "device";
    case 2: return "unified_shared";
    case 3: return "disk_stream";
    case 4: return "auto";
    default: return "invalid";
  }
}

// ---------------------------------------------------------------------------
// Section 155: KernelSelectionHints
// ---------------------------------------------------------------------------

bool encode_kernel_hints(const KernelHints& hints, std::vector<uint8_t>& out,
                         std::string* error) {
  KernelHints canonical = hints;
  std::sort(canonical.hints.begin(), canonical.hints.end(), hint_less);
  if (!validate_hint_structure(canonical, error)) return false;
  const uint64_t count = canonical.hints.size();
  const uint64_t total = kKernelHintsHeaderSize + count * kKernelHintRecSize;
  if (total > std::numeric_limits<size_t>::max() ||
      count > std::numeric_limits<uint32_t>::max()) {
    return fail(error, "KernelHints payload too large");
  }
  std::vector<uint8_t> bytes(static_cast<size_t>(total), 0);
  uint8_t* p = bytes.data();
  write_u32_le(p + 0, kKernelHintsMagic);
  write_u16_le(p + 4, 1);
  write_u16_le(p + 6, canonical.header.flags);
  write_u32_le(p + 8, static_cast<uint32_t>(count));
  write_u32_le(p + 12, canonical.header.target_arch_str);
  write_u32_le(p + 16, canonical.header.model_config_crc32c);
  write_u32_le(p + 20, canonical.header.backend_str);
  write_u32_le(p + 24, 0);
  write_u32_le(p + 28, canonical.header.created_unix);
  write_u64_le(p + 32, 0);
  write_u64_le(p + 40, 0);
  for (size_t i = 0; i < canonical.hints.size(); ++i) {
    const KernelHintRec& h = canonical.hints[i];
    uint8_t* r = p + kKernelHintsHeaderSize + i * kKernelHintRecSize;
    write_u32_le(r + 0, h.op_id);
    write_u32_le(r + 4, h.node_kind);
    write_u32_le(r + 8, h.key_str);
    write_u32_le(r + 12, h.value_str);
    write_u32_le(r + 16, h.tensor_id);
    write_u32_le(r + 20, h.layer_id);
    write_u32_le(r + 24, h.expert_id);
    write_u32_le(r + 28, h.flags);
    write_u32_le(r + 32, h.backend_id);
    write_u32_le(r + 36, h.kernel_variant_str);
    write_u32_le(r + 40, h.tile_m);
    write_u32_le(r + 44, h.tile_n);
    write_u32_le(r + 48, h.tile_k);
    write_u32_le(r + 52, h.workgroup_size);
    write_u32_le(r + 56, h.occupancy_target);
    write_u32_le(r + 60, h.priority);
  }
  out = std::move(bytes);
  return true;
}

bool decode_kernel_hints(ByteSpan payload, KernelHints& out,
                         std::string* error) {
  out = KernelHints{};
  if (payload.data == nullptr || payload.size < kKernelHintsHeaderSize) {
    return fail(error, "truncated KernelHintsHeader");
  }
  const uint8_t* p = payload.data;
  if (read_u32_le(p + 0) != kKernelHintsMagic) {
    return fail(error, "bad KernelHints magic");
  }
  if (read_u16_le(p + 4) != 1) {
    return fail(error, "unsupported KernelHints version");
  }
  if (read_u32_le(p + 24) != 0 || read_u64_le(p + 32) != 0 ||
      read_u64_le(p + 40) != 0) {
    return fail(error, "KernelHintsHeader reserved fields must be zero");
  }
  const uint32_t count = read_u32_le(p + 8);
  const uint64_t total = kKernelHintsHeaderSize +
                         static_cast<uint64_t>(count) * kKernelHintRecSize;
  if (total != payload.size) {
    return fail(error, "KernelHints payload size mismatch");
  }
  KernelHints hints;
  hints.header.flags = read_u16_le(p + 6);
  hints.header.target_arch_str = read_u32_le(p + 12);
  hints.header.model_config_crc32c = read_u32_le(p + 16);
  hints.header.backend_str = read_u32_le(p + 20);
  hints.header.created_unix = read_u32_le(p + 28);
  hints.hints.reserve(count);
  for (uint32_t i = 0; i < count; ++i) {
    const uint8_t* r = p + kKernelHintsHeaderSize + i * kKernelHintRecSize;
    KernelHintRec h;
    h.op_id = read_u32_le(r + 0);
    h.node_kind = read_u32_le(r + 4);
    h.key_str = read_u32_le(r + 8);
    h.value_str = read_u32_le(r + 12);
    h.tensor_id = read_u32_le(r + 16);
    h.layer_id = read_u32_le(r + 20);
    h.expert_id = read_u32_le(r + 24);
    h.flags = read_u32_le(r + 28);
    h.backend_id = read_u32_le(r + 32);
    h.kernel_variant_str = read_u32_le(r + 36);
    h.tile_m = read_u32_le(r + 40);
    h.tile_n = read_u32_le(r + 44);
    h.tile_k = read_u32_le(r + 48);
    h.workgroup_size = read_u32_le(r + 52);
    h.occupancy_target = read_u32_le(r + 56);
    h.priority = read_u32_le(r + 60);
    hints.hints.push_back(h);
  }
  if (!validate_hint_structure(hints, error)) return false;
  out = std::move(hints);
  return true;
}

bool validate_kernel_hints(const KernelHints& hints,
                           const StringTable& strings,
                           const graph::OpRegistry* registry,
                           uint32_t tensor_count, std::string* error) {
  if (!validate_hint_structure(hints, error)) return false;
  if (!valid_string_id(strings, hints.header.target_arch_str)) {
    return fail(error, "KernelHintsHeader target_arch_str invalid");
  }
  if (!valid_string_id(strings, hints.header.backend_str)) {
    return fail(error, "KernelHintsHeader backend_str invalid");
  }
  using ConflictKey =
      std::tuple<uint32_t, uint32_t, uint32_t, uint32_t, uint32_t>;
  using ConflictValue = std::tuple<uint32_t, uint32_t, uint32_t>;
  std::map<ConflictKey, ConflictValue> required;
  for (const KernelHintRec& h : hints.hints) {
    if (!spec_op_exists_in_registry(h.op_id, registry)) {
      return fail(error, "KernelHintRec references unknown op_id " +
                             std::to_string(h.op_id));
    }
    if (!valid_nonempty_string_id(strings, h.key_str, error,
                                  "KernelHintRec key_str")) {
      return false;
    }
    if (!valid_string_id(strings, h.value_str)) {
      return fail(error, "KernelHintRec value_str invalid");
    }
    if (!valid_string_id(strings, h.kernel_variant_str)) {
      return fail(error, "KernelHintRec kernel_variant_str invalid");
    }
    if (h.tensor_id != kNoneId && tensor_count != kNoneId &&
        h.tensor_id >= tensor_count) {
      return fail(error, "KernelHintRec tensor_id out of range");
    }
    const uint16_t expected = expected_node_kind_for_spec_op(h.op_id);
    if (expected != 0 && h.node_kind != 0 && h.node_kind != expected) {
      return fail(error,
                  "KernelHintRec node_kind disagrees with op mapping");
    }
    if ((h.flags & kHintFlagRequired) != 0) {
      const ConflictKey key{h.op_id, h.key_str, h.tensor_id, h.layer_id,
                            h.expert_id};
      const ConflictValue value{h.value_str, h.backend_id,
                                h.kernel_variant_str};
      auto it = required.find(key);
      if (it == required.end()) {
        required.emplace(key, value);
      } else if (it->second != value) {
        return fail(error, "conflicting required KernelHintRec entries");
      }
    }
  }
  return true;
}

// ---------------------------------------------------------------------------
// Section 156: FusedKernels
// ---------------------------------------------------------------------------

bool encode_fused_kernels(const FusedKernels& fused, std::vector<uint8_t>& out,
                          std::string* error) {
  FusedKernels canonical = fused;
  uint64_t covered = 0;
  for (const FusedKernelDesc& d : canonical.kernels) {
    covered += d.node_count;
    if (covered > std::numeric_limits<uint32_t>::max()) {
      return fail(error, "FusedKernels coverage exceeds uint32");
    }
  }
  canonical.header.covered_node_count = static_cast<uint32_t>(covered);
  if (!validate_fused_structure(canonical, kNoneId, error)) return false;
  const uint64_t count = canonical.kernels.size();
  const uint64_t total = kFusedKernelsHeaderSize +
                         count * kFusedKernelDescSize;
  if (total > std::numeric_limits<size_t>::max() ||
      count > std::numeric_limits<uint32_t>::max()) {
    return fail(error, "FusedKernels payload too large");
  }
  std::vector<uint8_t> bytes(static_cast<size_t>(total), 0);
  uint8_t* p = bytes.data();
  write_u32_le(p + 0, kFusedKernelsMagic);
  write_u16_le(p + 4, 1);
  write_u16_le(p + 6, canonical.header.flags);
  write_u32_le(p + 8, static_cast<uint32_t>(count));
  write_u32_le(p + 12, canonical.header.covered_node_count);
  write_u32_le(p + 16, canonical.header.model_config_crc32c);
  write_u32_le(p + 20, canonical.header.graph_nodes_crc32c);
  write_u64_le(p + 24, 0);
  write_u64_le(p + 32, 0);
  write_u64_le(p + 40, 0);
  for (size_t i = 0; i < canonical.kernels.size(); ++i) {
    write_fused_desc(p + kFusedKernelsHeaderSize +
                         i * kFusedKernelDescSize,
                     canonical.kernels[i]);
  }
  out = std::move(bytes);
  return true;
}

bool decode_fused_kernels(ByteSpan payload, FusedKernels& out,
                          std::string* error) {
  out = FusedKernels{};
  if (payload.data == nullptr || payload.size < kFusedKernelsHeaderSize) {
    return fail(error, "truncated FusedKernelsHeader");
  }
  const uint8_t* p = payload.data;
  if (read_u32_le(p + 0) != kFusedKernelsMagic) {
    return fail(error, "bad FusedKernels magic");
  }
  if (read_u16_le(p + 4) != 1) {
    return fail(error, "unsupported FusedKernels version");
  }
  if (read_u64_le(p + 24) != 0 || read_u64_le(p + 32) != 0 ||
      read_u64_le(p + 40) != 0) {
    return fail(error, "FusedKernelsHeader reserved fields must be zero");
  }
  const uint32_t count = read_u32_le(p + 8);
  const uint64_t total = kFusedKernelsHeaderSize +
                         static_cast<uint64_t>(count) * kFusedKernelDescSize;
  if (total != payload.size) {
    return fail(error, "FusedKernels payload size mismatch");
  }
  FusedKernels fused;
  fused.header.flags = read_u16_le(p + 6);
  fused.header.covered_node_count = read_u32_le(p + 12);
  fused.header.model_config_crc32c = read_u32_le(p + 16);
  fused.header.graph_nodes_crc32c = read_u32_le(p + 20);
  fused.kernels.reserve(count);
  for (uint32_t i = 0; i < count; ++i) {
    const uint8_t* r = p + kFusedKernelsHeaderSize +
                       static_cast<size_t>(i) * kFusedKernelDescSize;
    for (size_t k = 64; k < kFusedKernelDescSize; ++k) {
      if (r[k] != 0) {
        return fail(error, "FusedKernelDesc reserved fields must be zero");
      }
    }
    fused.kernels.push_back(read_fused_desc(r));
  }
  if (!validate_fused_structure(fused, kNoneId, error)) return false;
  out = std::move(fused);
  return true;
}

bool validate_fused_kernels(const FusedKernels& fused,
                            const StringTable& strings,
                            const graph::OpRegistry* registry,
                            uint32_t graph_node_count, std::string* error) {
  if (!validate_fused_structure(fused, graph_node_count, error)) return false;
  for (const FusedKernelDesc& d : fused.kernels) {
    if (!valid_nonempty_string_id(strings, d.name_str, error,
                                  "FusedKernelDesc name_str")) {
      return false;
    }
    if (!valid_string_id(strings, d.arch_str)) {
      return fail(error, "FusedKernelDesc arch_str invalid");
    }
    if (!valid_string_id(strings, d.variant_str)) {
      return fail(error, "FusedKernelDesc variant_str invalid");
    }
    if (d.op_id != 0 && !spec_op_exists_in_registry(d.op_id, registry)) {
      return fail(error, "FusedKernelDesc op_id not found in op registry");
    }
  }
  return true;
}

uint64_t fused_kernel_fingerprint(const FusedKernelDesc& desc) {
  uint8_t rec[kFusedKernelDescSize];
  write_fused_desc(rec, desc);
  uint64_t h = 0xcbf29ce484222325ull;
  for (size_t i = 0; i < sizeof(rec); ++i) {
    h ^= static_cast<uint64_t>(rec[i]);
    h *= 0x100000001b3ull;
  }
  return h;
}

uint32_t fused_pattern_id(const uint32_t* op_ids, size_t count) {
  uint32_t h = 0x811C9DC5u;
  if (op_ids == nullptr) count = 0;
  for (size_t i = 0; i < count; ++i) {
    uint32_t v = op_ids[i];
    for (unsigned b = 0; b < 4; ++b) {
      h ^= static_cast<uint32_t>((v >> (8u * b)) & 0xFFu);
      h *= 0x01000193u;
    }
  }
  return h;
}

bool fused_kernel_pattern_from_graph(const FusedKernelDesc& desc,
                                     const graph::Graph& graph,
                                     uint32_t& out_pattern_id,
                                     std::string* error) {
  if (desc.node_count == 0) {
    return fail(error, "FusedKernelDesc node_count is zero");
  }
  if (desc.node_off > graph.nodes.size() ||
      desc.node_count > graph.nodes.size() - desc.node_off) {
    return fail(error, "FusedKernelDesc node slice out of graph bounds");
  }
  std::vector<uint32_t> ops;
  ops.reserve(desc.node_count);
  for (uint32_t i = 0; i < desc.node_count; ++i) {
    const graph::Node& node = graph.nodes[desc.node_off + i];
    const uint32_t spec = graph::v3::qbin_v3_op_id_from_graph(node.op);
    if (spec == 0) {
      return fail(error, "graph node has reserved op id");
    }
    ops.push_back(spec);
  }
  out_pattern_id = fused_pattern_id(ops.data(), ops.size());
  return true;
}

bool estimate_fused_kernel_bandwidth(const FusedKernelDesc& desc,
                                     uint32_t batch_tokens,
                                     uint64_t bytes_per_token,
                                     uint64_t fixed_bytes_per_call,
                                     double effective_bw_bytes_per_second,
                                     BandwidthEstimate& out,
                                     std::string* error) {
  if (!(effective_bw_bytes_per_second > 0.0) ||
      !std::isfinite(effective_bw_bytes_per_second)) {
    return fail(error, "effective bandwidth must be finite and positive");
  }
  if (desc.node_count == 0) {
    return fail(error, "FusedKernelDesc node_count is zero");
  }
  if (desc.max_tokens != 0 && batch_tokens > desc.max_tokens) {
    return fail(error, "batch_tokens exceeds FusedKernelDesc max_tokens");
  }
  if (desc.min_batch != 0 && batch_tokens != 0 &&
      batch_tokens < desc.min_batch) {
    return fail(error, "batch_tokens is below FusedKernelDesc min_batch");
  }
  if (bytes_per_token != 0 &&
      batch_tokens > std::numeric_limits<uint64_t>::max() / bytes_per_token) {
    return fail(error, "bandwidth byte count overflow");
  }
  const uint64_t dynamic_bytes =
      static_cast<uint64_t>(batch_tokens) * bytes_per_token;
  if (fixed_bytes_per_call >
      std::numeric_limits<uint64_t>::max() - dynamic_bytes) {
    return fail(error, "total bandwidth bytes overflow");
  }
  out.bytes_per_token = bytes_per_token;
  out.bytes_per_call = fixed_bytes_per_call;
  out.total_bytes = dynamic_bytes + fixed_bytes_per_call;
  out.effective_bw_bytes_per_second = effective_bw_bytes_per_second;
  out.estimated_seconds =
      static_cast<double>(out.total_bytes) / effective_bw_bytes_per_second;
  return true;
}

// ---------------------------------------------------------------------------
// Section 157: OffloadMap
// ---------------------------------------------------------------------------

uint64_t offload_entry_resolved_bytes(const OffloadRec& entry,
                                      uint64_t tensor_size) {
  if (entry.data_size != 0) return entry.data_size;
  if (entry.data_offset > tensor_size) return 0;
  return tensor_size - entry.data_offset;
}

bool encode_offload_map(const OffloadMap& map,
                        const std::vector<uint64_t>* tensor_sizes,
                        std::vector<uint8_t>& out, std::string* error) {
  OffloadMap canonical = map;
  std::sort(canonical.entries.begin(), canonical.entries.end(),
            [](const OffloadRec& a, const OffloadRec& b) {
              if (a.tensor_id != b.tensor_id) return a.tensor_id < b.tensor_id;
              if (a.layer_id != b.layer_id) return a.layer_id < b.layer_id;
              if (a.expert_id != b.expert_id) return a.expert_id < b.expert_id;
              return a.data_offset < b.data_offset;
            });
  for (size_t i = 0; i < canonical.entries.size(); ++i) {
    canonical.entries[i].entry_id = static_cast<uint32_t>(i);
  }
  if (canonical.entries.size() > std::numeric_limits<uint32_t>::max()) {
    return fail(error, "OffloadMap entry count exceeds uint32");
  }
  if (tensor_sizes != nullptr) {
    uint64_t total = 0;
    if (!validate_offload_structure(canonical, error)) return false;
    if (!compute_offload_total(canonical, *tensor_sizes, total, error)) {
      return false;
    }
    canonical.header.total_offload_bytes = total;
  }
  if (!validate_offload_structure(canonical, error)) return false;
  if (tensor_sizes != nullptr) {
    uint64_t total = 0;
    if (!compute_offload_total(canonical, *tensor_sizes, total, error)) {
      return false;
    }
    if (canonical.header.total_offload_bytes != total) {
      return fail(error, "OffloadHeader total_offload_bytes mismatch");
    }
  }
  const uint64_t count = canonical.entries.size();
  const uint64_t total_bytes = kOffloadHeaderSize + count * kOffloadRecSize;
  if (total_bytes > std::numeric_limits<size_t>::max()) {
    return fail(error, "OffloadMap payload too large");
  }
  std::vector<uint8_t> bytes(static_cast<size_t>(total_bytes), 0);
  uint8_t* p = bytes.data();
  write_u32_le(p + 0, kOffloadMagic);
  write_u16_le(p + 4, 1);
  write_u16_le(p + 6, canonical.header.flags);
  write_u32_le(p + 8, static_cast<uint32_t>(count));
  write_u32_le(p + 12, canonical.header.device_count);
  write_u32_le(p + 16, canonical.header.target_arch_str);
  write_u32_le(p + 20, canonical.header.model_config_crc32c);
  write_u64_le(p + 24, canonical.header.total_offload_bytes);
  write_u64_le(p + 32, canonical.header.device_budget_bytes);
  write_u64_le(p + 40, canonical.header.host_reserved_bytes);
  for (size_t i = 0; i < canonical.entries.size(); ++i) {
    const OffloadRec& e = canonical.entries[i];
    uint8_t* r = p + kOffloadHeaderSize + i * kOffloadRecSize;
    write_u32_le(r + 0, e.entry_id);
    write_u32_le(r + 4, e.tensor_id);
    write_u32_le(r + 8, e.layer_id);
    write_u32_le(r + 12, e.expert_id);
    write_u32_le(r + 16, e.flags);
    write_u16_le(r + 20, e.residency);
    write_u16_le(r + 22, e.priority);
    write_u64_le(r + 24, e.data_offset);
    write_u64_le(r + 32, e.data_size);
    write_u32_le(r + 40, e.device_id);
    write_u32_le(r + 44, e.bandwidth_class);
    write_u32_le(r + 48, e.alignment);
    write_u32_le(r + 52, 0);
    write_u64_le(r + 56, 0);
  }
  out = std::move(bytes);
  return true;
}

bool decode_offload_map(ByteSpan payload, OffloadMap& out,
                        std::string* error) {
  out = OffloadMap{};
  if (payload.data == nullptr || payload.size < kOffloadHeaderSize) {
    return fail(error, "truncated OffloadHeader");
  }
  const uint8_t* p = payload.data;
  if (read_u32_le(p + 0) != kOffloadMagic) {
    return fail(error, "bad OffloadMap magic");
  }
  if (read_u16_le(p + 4) != 1) {
    return fail(error, "unsupported OffloadMap version");
  }
  const uint32_t count = read_u32_le(p + 8);
  const uint64_t total_bytes = kOffloadHeaderSize +
                               static_cast<uint64_t>(count) * kOffloadRecSize;
  if (total_bytes != payload.size) {
    return fail(error, "OffloadMap payload size mismatch");
  }
  OffloadMap map;
  map.header.flags = read_u16_le(p + 6);
  map.header.device_count = read_u32_le(p + 12);
  map.header.target_arch_str = read_u32_le(p + 16);
  map.header.model_config_crc32c = read_u32_le(p + 20);
  map.header.total_offload_bytes = read_u64_le(p + 24);
  map.header.device_budget_bytes = read_u64_le(p + 32);
  map.header.host_reserved_bytes = read_u64_le(p + 40);
  map.entries.reserve(count);
  for (uint32_t i = 0; i < count; ++i) {
    const uint8_t* r = p + kOffloadHeaderSize +
                       static_cast<size_t>(i) * kOffloadRecSize;
    if (read_u32_le(r + 52) != 0 || read_u64_le(r + 56) != 0) {
      return fail(error, "OffloadRec reserved fields must be zero");
    }
    OffloadRec e;
    e.entry_id = read_u32_le(r + 0);
    e.tensor_id = read_u32_le(r + 4);
    e.layer_id = read_u32_le(r + 8);
    e.expert_id = read_u32_le(r + 12);
    e.flags = read_u32_le(r + 16);
    e.residency = read_u16_le(r + 20);
    e.priority = read_u16_le(r + 22);
    e.data_offset = read_u64_le(r + 24);
    e.data_size = read_u64_le(r + 32);
    e.device_id = read_u32_le(r + 40);
    e.bandwidth_class = read_u32_le(r + 44);
    e.alignment = read_u32_le(r + 48);
    map.entries.push_back(e);
  }
  if (!validate_offload_structure(map, error)) return false;
  out = std::move(map);
  return true;
}

bool validate_offload_map(const OffloadMap& map,
                          const StringTable& strings,
                          const std::vector<uint64_t>& tensor_sizes,
                          std::string* error) {
  if (!validate_offload_structure(map, error)) return false;
  if (!valid_string_id(strings, map.header.target_arch_str)) {
    return fail(error, "OffloadHeader target_arch_str invalid");
  }
  uint64_t computed = 0;
  if (!compute_offload_total(map, tensor_sizes, computed, error)) {
    return false;
  }
  if (computed != map.header.total_offload_bytes) {
    return fail(error, "OffloadHeader total_offload_bytes mismatch");
  }
  if (map.header.device_budget_bytes != 0 &&
      computed > map.header.device_budget_bytes) {
    return fail(error, "OffloadHeader total exceeds device_budget_bytes");
  }
  return true;
}

bool valid_section_payload_version(uint32_t section_id,
                                   uint32_t payload_version) {
  if (section_id == kSectionKernelSelectionHints ||
      section_id == kSectionFusedKernels || section_id == kSectionOffloadMap) {
    return payload_version == kKernelPayloadVersion;
  }
  return false;
}

}  // namespace kernels
}  // namespace qbin
