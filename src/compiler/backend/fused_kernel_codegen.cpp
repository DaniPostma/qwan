#include "fused_kernel_codegen.hpp"

#include <algorithm>
#include <map>
#include <set>
#include <string>
#include <tuple>
#include <utility>

#include "checksum.hpp"

namespace qwan {
namespace compiler {
namespace backend {

namespace {

bool validBuiltinOp(std::uint32_t op) { return op >= 1 && op <= 23; }
bool isActivation(std::uint16_t op) {
    return op == static_cast<std::uint16_t>(OpCode::RELU) ||
           op == static_cast<std::uint16_t>(OpCode::GELU) ||
           op == static_cast<std::uint16_t>(OpCode::SILU);
}
bool isNorm(std::uint16_t op) {
    return op == static_cast<std::uint16_t>(OpCode::LAYERNORM) ||
           op == static_cast<std::uint16_t>(OpCode::RMSNORM);
}
bool isMatmulLike(std::uint16_t op) {
    return op == static_cast<std::uint16_t>(OpCode::MATMUL) ||
           op == static_cast<std::uint16_t>(OpCode::LINEAR);
}

bool alignValid(std::uint32_t a) {
    if (a == 0) return true;
    return isPowerOfTwo64(a) && a >= kQbinV3MinAlignment &&
           a <= kQbinV3MaxAlignment;
}

} // namespace

bool emitV3KernelHints(const std::vector<V3KernelHint>& hints,
                       StringInterner& interner,
                       std::uint32_t tensor_count,
                       const V3MoEConfig* moe,
                       const V3KernelConfig& config,
                       std::uint32_t model_config_crc32c,
                       Diagnostics& diagnostics,
                       KernelHintsEmissionOutput& out) {
    out = KernelHintsEmissionOutput();
    if (hints.empty()) return true;
    if (!interner.finalized()) {
        diagnostics.error("internal", "string interner not finalized", 155);
        return false;
    }
    if ((config.hints_flags & ~0x0007u) != 0) {
        diagnostics.error("bad_kernel_hints",
                          "KernelHintsHeader reserved flags set", 155);
        return false;
    }
    if (hints.size() > (1u << 24)) {
        diagnostics.error("limit_exceeded", "kernel hints exceed 2^24", 155);
        return false;
    }
    std::set<std::uint32_t> moe_layers;
    std::set<std::uint32_t> moe_experts;
    if (moe != nullptr) {
        for (const V3MoELayer& l : moe->layers) moe_layers.insert(l.layer_id);
        for (const V3MoEExpert& e : moe->experts)
            moe_experts.insert(e.expert_id);
    }
    struct Key {
        std::uint32_t priority;
        std::uint32_t op_id;
        std::string key;
        std::uint32_t tensor_id;
        bool operator<(const Key& o) const {
            if (priority != o.priority) return priority < o.priority;
            if (op_id != o.op_id) return op_id < o.op_id;
            if (key != o.key) return key < o.key;
            return tensor_id < o.tensor_id;
        }
    };
    std::vector<V3KernelHint> ordered = hints;
    std::sort(ordered.begin(), ordered.end(),
              [](const V3KernelHint& a, const V3KernelHint& b) {
                  if (a.priority != b.priority) return a.priority < b.priority;
                  if (a.op_id != b.op_id) return a.op_id < b.op_id;
                  if (a.key != b.key) return a.key < b.key;
                  return a.tensor_id < b.tensor_id;
              });
    std::set<Key> seen;
    for (const V3KernelHint& h : ordered) {
        if (!validBuiltinOp(h.op_id)) {
            diagnostics.error("bad_kernel_hints",
                              "kernel hint op_id unsupported (no OpRegistry)",
                              155);
            return false;
        }
        if (h.node_kind > 7) {
            diagnostics.error("bad_kernel_hints",
                              "kernel hint node_kind out of range", 155);
            return false;
        }
        if (h.key.empty() || interner.idOf(h.key) == UINT32_MAX) {
            diagnostics.error("bad_kernel_hints",
                              "kernel hint key must be non-empty interned string",
                              155);
            return false;
        }
        if (!h.value.empty() && interner.idOf(h.value) == UINT32_MAX) {
            diagnostics.error("bad_kernel_hints",
                              "kernel hint value string not interned", 155);
            return false;
        }
        if (!h.variant.empty() && interner.idOf(h.variant) == UINT32_MAX) {
            diagnostics.error("bad_kernel_hints",
                              "kernel hint variant string not interned", 155);
            return false;
        }
        if (h.tensor_id != UINT32_MAX && h.tensor_id >= tensor_count) {
            diagnostics.error("bad_kernel_hints",
                              "kernel hint tensor_id out of range", 155);
            return false;
        }
        if ((h.flags & ~0x1Fu) != 0) {
            diagnostics.error("bad_kernel_hints",
                              "kernel hint reserved flags set", 155);
            return false;
        }
        if (h.backend_id > 7) {
            diagnostics.error("bad_kernel_hints",
                              "kernel hint backend_id out of range", 155);
            return false;
        }
        if (h.occupancy_target > 100) {
            diagnostics.error("bad_kernel_hints",
                              "kernel hint occupancy_target > 100", 155);
            return false;
        }
        if (h.layer_id != UINT32_MAX && !moe_layers.empty() &&
            !moe_layers.count(h.layer_id)) {
            diagnostics.error("bad_kernel_hints",
                              "kernel hint layer_id does not exist", 155);
            return false;
        }
        if (h.expert_id != UINT32_MAX && !moe_experts.empty() &&
            !moe_experts.count(h.expert_id)) {
            diagnostics.error("bad_kernel_hints",
                              "kernel hint expert_id does not exist", 155);
            return false;
        }
        Key k{h.priority, h.op_id, h.key, h.tensor_id};
        if (!seen.insert(k).second) {
            diagnostics.error("bad_kernel_hints",
                              "duplicate kernel hint selector", 155);
            return false;
        }
    }
    // Required hints with the same selector/key must agree on value.
    std::map<std::tuple<std::uint32_t, std::uint32_t, std::uint32_t,
                        std::uint32_t, std::uint32_t, std::string>, std::string>
        required_values;
    for (const V3KernelHint& h : ordered) {
        if ((h.flags & 1u) == 0) continue;
        auto key = std::make_tuple(h.op_id, h.node_kind, h.tensor_id,
                                   h.layer_id, h.expert_id, h.key);
        auto it = required_values.find(key);
        if (it != required_values.end() && it->second != h.value) {
            diagnostics.error("bad_kernel_hints",
                              "conflicting required kernel hints", 155);
            return false;
        }
        required_values.emplace(std::move(key), h.value);
    }

    const std::uint32_t arch_id = config.target_arch.empty()
        ? 0 : interner.idOf(config.target_arch);
    const std::uint32_t backend_id = config.backend.empty()
        ? 0 : interner.idOf(config.backend);
    if (!config.target_arch.empty() && arch_id == UINT32_MAX) {
        diagnostics.error("bad_kernel_hints",
                          "kernel target_arch not interned", 155);
        return false;
    }
    if (!config.backend.empty() && backend_id == UINT32_MAX) {
        diagnostics.error("bad_kernel_hints",
                          "kernel backend not interned", 155);
        return false;
    }

    std::vector<std::uint8_t> p;
    p.reserve(kV3KernelHintsHeaderSize +
              ordered.size() * kV3KernelHintRecSize);
    p.insert(p.end(), {'Q', 'K', 'S', 'H'});
    detail::appendU16(p, 1);
    detail::appendU16(p, config.hints_flags);
    detail::appendU32(p, static_cast<std::uint32_t>(ordered.size()));
    detail::appendU32(p, arch_id);
    detail::appendU32(p, model_config_crc32c);
    detail::appendU32(p, backend_id);
    detail::appendU32(p, 0);
    detail::appendU32(p, static_cast<std::uint32_t>(
        config.created_unix & 0xFFFFFFFFull));
    detail::appendU64(p, 0);
    detail::appendU64(p, 0);
    for (const V3KernelHint& h : ordered) {
        detail::appendU32(p, h.op_id);
        detail::appendU32(p, h.node_kind);
        detail::appendU32(p, interner.idOf(h.key));
        detail::appendU32(p, h.value.empty() ? 0 : interner.idOf(h.value));
        detail::appendU32(p, h.tensor_id);
        detail::appendU32(p, h.layer_id);
        detail::appendU32(p, h.expert_id);
        detail::appendU32(p, h.flags);
        detail::appendU32(p, h.backend_id);
        detail::appendU32(p, h.variant.empty() ? 0 : interner.idOf(h.variant));
        detail::appendU32(p, h.tile_m);
        detail::appendU32(p, h.tile_n);
        detail::appendU32(p, h.tile_k);
        detail::appendU32(p, h.workgroup_size);
        detail::appendU32(p, h.occupancy_target);
        detail::appendU32(p, h.priority);
    }
    if (p.size() != kV3KernelHintsHeaderSize +
                          ordered.size() * kV3KernelHintRecSize) {
        diagnostics.error("internal", "KernelSelectionHints size mismatch", 155);
        return false;
    }
    out.emitted = true;
    out.payload = std::move(p);
    out.hint_count = static_cast<std::uint32_t>(ordered.size());
    return true;
}

bool synthesizeV3FusedKernels(const EmitterGraph& graph,
                              const std::vector<std::uint32_t>& topo_index_of_original,
                              const std::vector<std::uint32_t>& original_of_topo,
                              Diagnostics& diagnostics,
                              std::vector<V3FusedKernel>& out) {
    out.clear();
    (void)diagnostics;
    if (original_of_topo.empty() ||
        original_of_topo.size() != graph.nodes.size() ||
        topo_index_of_original.size() != graph.nodes.size()) {
        return false;
    }
    // Build successor adjacency in topo coordinates.
    const std::size_t n = original_of_topo.size();
    std::vector<std::vector<std::size_t>> succ(n);
    for (const EmitterEdge& e : graph.edges) {
        if (e.src_node >= graph.nodes.size() ||
            e.dst_node >= graph.nodes.size()) return false;
        const std::size_t s = topo_index_of_original[e.src_node];
        const std::size_t d = topo_index_of_original[e.dst_node];
        if (s < n && d < n && e.src_slot == 0 && e.dst_slot == 0)
            succ[s].push_back(d);
    }
    auto nodeAt = [&](std::size_t topo_i) -> const EmitterNode& {
        return graph.nodes[original_of_topo[topo_i]];
    };
    std::size_t i = 0;
    while (i + 1 < n) {
        const EmitterNode& a = nodeAt(i);
        const EmitterNode& b = nodeAt(i + 1);
        const std::uint16_t ao = static_cast<std::uint16_t>(a.op);
        const std::uint16_t bo = static_cast<std::uint16_t>(b.op);
        bool adjacent_edge = false;
        for (std::size_t d : succ[i]) if (d == i + 1) adjacent_edge = true;
        if (!adjacent_edge) { ++i; continue; }
        bool match = false;
        std::uint16_t kind = 0;
        if ((isMatmulLike(ao) && isActivation(bo)) ||
            (isMatmulLike(ao) && isNorm(bo))) {
            match = true;
            kind = 1; // fused_mlp-style linear + pointwise/norm pattern
        } else if (isNorm(ao) && isActivation(bo)) {
            match = true;
            kind = 2; // fused_norm_act
        } else if (ao == static_cast<std::uint16_t>(OpCode::SOFTMAX) &&
                   bo == static_cast<std::uint16_t>(OpCode::ATTENTION)) {
            match = true;
            kind = 0;
        }
        if (!match) { ++i; continue; }
        V3FusedKernel f;
        f.name = "auto_fused_" + a.name + "_" + b.name;
        f.kind = kind;
        f.flags = 0; // optional plan, safe fallback
        f.node_off = static_cast<std::uint32_t>(i);
        f.node_count = 2;
        f.op_id = 0; // plan-only; semantics verified by writer pattern
        f.backend_id = 0;
        f.input_count = 1;
        f.output_count = 1;
        f.min_batch = 0;
        out.push_back(std::move(f));
        i += 2;
    }
    return true;
}

bool emitV3FusedKernels(const std::vector<V3FusedKernel>& kernels,
                        StringInterner& interner,
                        std::uint32_t graph_node_count,
                        const std::vector<std::uint32_t>& topo_index_of_original,
                        const std::uint32_t* graph_nodes_crc32c,
                        const V3KernelConfig& config,
                        std::uint32_t model_config_crc32c,
                        Diagnostics& diagnostics,
                        FusedEmissionOutput& out) {
    out = FusedEmissionOutput();
    if (kernels.empty()) return true;
    if (!interner.finalized()) {
        diagnostics.error("internal", "string interner not finalized", 156);
        return false;
    }
    if (graph_node_count == 0) {
        diagnostics.error("bad_fused_kernels",
                          "FusedKernels requires GraphNodes", 156);
        return false;
    }
    if ((config.fused_flags & ~0x000Fu) != 0) {
        diagnostics.error("bad_fused_kernels",
                          "FusedKernelsHeader reserved flags set", 156);
        return false;
    }
    if (kernels.size() > (1u << 24)) {
        diagnostics.error("limit_exceeded", "fused kernels exceed 2^24", 156);
        return false;
    }
    std::vector<V3FusedKernel> ordered = kernels;
    std::vector<std::pair<std::uint32_t, std::uint32_t>> slices;
    std::uint32_t covered = 0;
    for (V3FusedKernel& k : ordered) {
        if (k.name.empty() || interner.idOf(k.name) == UINT32_MAX) {
            diagnostics.error("bad_fused_kernels",
                              "fused kernel name must be non-empty interned",
                              156);
            return false;
        }
        if (!k.arch_str.empty() && interner.idOf(k.arch_str) == UINT32_MAX) {
            diagnostics.error("bad_fused_kernels",
                              "fused kernel arch string not interned", 156);
            return false;
        }
        if (!k.variant_str.empty() &&
            interner.idOf(k.variant_str) == UINT32_MAX) {
            diagnostics.error("bad_fused_kernels",
                              "fused kernel variant string not interned", 156);
            return false;
        }
        if (k.kind > 6) {
            diagnostics.error("bad_fused_kernels",
                              "fused kernel kind out of range", 156);
            return false;
        }
        if ((k.flags & ~0x007Fu) != 0) {
            diagnostics.error("bad_fused_kernels",
                              "fused kernel reserved flags set", 156);
            return false;
        }
        if (k.node_count == 0 && !k.original_node_ids.empty()) {
            if (topo_index_of_original.empty()) {
                diagnostics.error("bad_fused_kernels",
                                  "no graph mapping for node resolution", 156);
                return false;
            }
            std::vector<std::uint32_t> topo_ids;
            for (std::uint32_t orig : k.original_node_ids) {
                if (orig >= topo_index_of_original.size()) {
                    diagnostics.error("bad_fused_kernels",
                                      "fused original node id invalid", 156);
                    return false;
                }
                topo_ids.push_back(topo_index_of_original[orig]);
            }
            std::sort(topo_ids.begin(), topo_ids.end());
            topo_ids.erase(std::unique(topo_ids.begin(), topo_ids.end()),
                           topo_ids.end());
            if (topo_ids.size() != k.original_node_ids.size()) {
                diagnostics.error("bad_fused_kernels",
                                  "duplicate original node ids", 156);
                return false;
            }
            for (std::size_t i = 0; i < topo_ids.size(); ++i) {
                if (topo_ids[i] != topo_ids[0] + i) {
                    diagnostics.error("bad_fused_kernels",
                                      "fused nodes not a contiguous topo slice",
                                      156);
                    return false;
                }
            }
            k.node_off = topo_ids[0];
            k.node_count = static_cast<std::uint32_t>(topo_ids.size());
        }
        if (k.node_count == 0 ||
            k.node_off > graph_node_count ||
            k.node_count > graph_node_count - k.node_off) {
            diagnostics.error("bad_fused_kernels",
                              "fused kernel node slice out of bounds", 156);
            return false;
        }
        if (!k.original_node_ids.empty() && k.node_count != 0 &&
            !topo_index_of_original.empty()) {
            std::vector<std::uint32_t> topo_ids;
            for (std::uint32_t orig : k.original_node_ids) {
                if (orig >= topo_index_of_original.size()) {
                    diagnostics.error("bad_fused_kernels",
                                      "fused original node id invalid", 156);
                    return false;
                }
                topo_ids.push_back(topo_index_of_original[orig]);
            }
            std::sort(topo_ids.begin(), topo_ids.end());
            topo_ids.erase(std::unique(topo_ids.begin(), topo_ids.end()),
                           topo_ids.end());
            if (topo_ids.size() != k.original_node_ids.size() ||
                topo_ids.empty() || topo_ids.front() != k.node_off ||
                topo_ids.size() != k.node_count) {
                diagnostics.error("bad_fused_kernels",
                                  "fused node_ids disagree with node slice",
                                  156);
                return false;
            }
            for (std::size_t i = 0; i < topo_ids.size(); ++i) {
                if (topo_ids[i] != k.node_off + i) {
                    diagnostics.error("bad_fused_kernels",
                                      "fused node_ids not contiguous", 156);
                    return false;
                }
            }
        }
        if (k.op_id != 0 && !validBuiltinOp(k.op_id)) {
            diagnostics.error("bad_fused_kernels",
                              "fused op_id unsupported (no OpRegistry)", 156);
            return false;
        }
        if (k.backend_id > 7) {
            diagnostics.error("bad_fused_kernels",
                              "fused backend_id out of range", 156);
            return false;
        }
        if (k.input_count < 1 || k.output_count < 1) {
            diagnostics.error("bad_fused_kernels",
                              "fused input_count/output_count must be >= 1",
                              156);
            return false;
        }
        if (k.min_batch > 0 && k.max_tokens > 0 &&
            k.min_batch > k.max_tokens) {
            diagnostics.error("bad_fused_kernels",
                              "fused min_batch > max_tokens", 156);
            return false;
        }
        if (k.workspace_bytes % 64u != 0) {
            diagnostics.error("bad_fused_kernels",
                              "fused workspace_bytes must be multiple of 64",
                              156);
            return false;
        }
        slices.emplace_back(k.node_off, k.node_off + k.node_count);
    }
    // Slices must be pairwise disjoint (also rejects nesting/overlap).
    std::sort(slices.begin(), slices.end());
    for (std::size_t i = 1; i < slices.size(); ++i) {
        if (slices[i].first < slices[i - 1].second) {
            diagnostics.error("bad_fused_kernels",
                              "fused kernel node slices overlap", 156);
            return false;
        }
    }
    for (const auto& s : slices) covered += s.second - s.first;
    // Sorting canonical by kernel_id is input order (ID == index). If the
    // input had explicit node slices the caller order is the ID assignment;
    // keep it stable and deterministic.

    std::vector<std::uint8_t> p;
    p.reserve(kV3FusedKernelsHeaderSize +
              ordered.size() * kV3FusedKernelDescSize);
    p.insert(p.end(), {'Q', 'F', 'K', 'S'});
    detail::appendU16(p, 1);
    detail::appendU16(p, config.fused_flags);
    detail::appendU32(p, static_cast<std::uint32_t>(ordered.size()));
    detail::appendU32(p, covered);
    detail::appendU32(p, model_config_crc32c);
    detail::appendU32(p, graph_nodes_crc32c != nullptr ? *graph_nodes_crc32c : 0);
    detail::appendU64(p, 0);
    detail::appendU64(p, 0);
    detail::appendU64(p, 0);
    for (std::size_t idx = 0; idx < ordered.size(); ++idx) {
        const V3FusedKernel& k = ordered[idx];
        detail::appendU32(p, static_cast<std::uint32_t>(idx));
        detail::appendU32(p, interner.idOf(k.name));
        detail::appendU16(p, k.kind);
        detail::appendU16(p, k.flags);
        detail::appendU32(p, k.node_off);
        detail::appendU32(p, k.node_count);
        detail::appendU32(p, k.op_id);
        detail::appendU32(p, k.backend_id);
        detail::appendU32(p, k.input_count);
        detail::appendU32(p, k.output_count);
        detail::appendU32(p, k.max_tokens);
        detail::appendU64(p, k.workspace_bytes);
        detail::appendU32(p, k.min_batch);
        detail::appendU32(p, k.expected_launch_count);
        detail::appendU32(p, k.arch_str.empty() ? 0 : interner.idOf(k.arch_str));
        detail::appendU32(p, k.variant_str.empty() ? 0
                                                   : interner.idOf(k.variant_str));
        for (int i = 0; i < 8; ++i) detail::appendU64(p, 0);
    }
    if (p.size() != kV3FusedKernelsHeaderSize +
                          ordered.size() * kV3FusedKernelDescSize) {
        diagnostics.error("internal", "FusedKernels size mismatch", 156);
        return false;
    }
    out.emitted = true;
    out.payload = std::move(p);
    out.kernel_count = static_cast<std::uint32_t>(ordered.size());
    out.covered_node_count = covered;
    return true;
}

bool emitV3OffloadMap(const std::vector<V3OffloadEntry>& entries,
                      const std::vector<PlacedV3Tensor>& tensors,
                      StringInterner& interner,
                      const V3KernelConfig& config,
                      std::uint32_t model_config_crc32c,
                      Diagnostics& diagnostics,
                      OffloadEmissionOutput& out) {
    out = OffloadEmissionOutput();
    if (entries.empty()) return true;
    if (!interner.finalized()) {
        diagnostics.error("internal", "string interner not finalized", 157);
        return false;
    }
    if ((config.offload_flags & ~0x001Fu) != 0) {
        diagnostics.error("bad_offload",
                          "OffloadHeader reserved flags set", 157);
        return false;
    }
    if (entries.size() > (1u << 24)) {
        diagnostics.error("limit_exceeded", "offload entries exceed 2^24", 157);
        return false;
    }
    if (config.device_count > 64) {
        diagnostics.error("limit_exceeded", "offload device_count > 64", 157);
        return false;
    }
    std::vector<V3OffloadEntry> ordered = entries;
    std::sort(ordered.begin(), ordered.end(),
              [](const V3OffloadEntry& a, const V3OffloadEntry& b) {
                  return std::tie(a.tensor_id, a.layer_id, a.expert_id,
                                  a.data_offset) <
                         std::tie(b.tensor_id, b.layer_id, b.expert_id,
                                  b.data_offset);
              });
    std::uint64_t total = 0;
    std::uint32_t prev_tid = UINT32_MAX;
    std::uint64_t prev_end = 0;
    for (const V3OffloadEntry& e : ordered) {
        if (e.tensor_id >= tensors.size()) {
            diagnostics.error("bad_offload",
                              "offload tensor_id out of range", 157);
            return false;
        }
        const PlacedV3Tensor& t = tensors[e.tensor_id];
        if ((e.flags & ~0x003Fu) != 0) {
            diagnostics.error("bad_offload",
                              "offload reserved flags set", 157);
            return false;
        }
        if (e.residency > 4) {
            diagnostics.error("bad_offload",
                              "offload residency out of range", 157);
            return false;
        }
        if (!alignValid(e.alignment)) {
            diagnostics.error("bad_offload", "offload alignment invalid", 157);
            return false;
        }
        if (e.device_count == 0) { /* no constraint */ }
        if (config.device_count > 0 && e.device_id >= config.device_count) {
            diagnostics.error("bad_offload", "offload device_id invalid", 157);
            return false;
        }
        if (e.bandwidth_class > 31) {
            diagnostics.error("bad_offload",
                              "offload bandwidth_class out of range", 157);
            return false;
        }
        if (e.data_offset % 64u != 0 ||
            e.data_offset > t.data_size ||
            (e.data_size != 0 &&
             (e.data_size > t.data_size - e.data_offset))) {
            diagnostics.error("bad_offload", "offload range invalid", 157);
            return false;
        }
        const std::uint64_t resolved = e.data_size == 0
            ? t.data_size - e.data_offset : e.data_size;
        if (resolved == 0 && e.data_size == 0 && e.data_offset == t.data_size) {
            // empty whole-tensor tail allowed but contributes 0 bytes
        }
        if (e.tensor_id == prev_tid) {
            if (e.data_offset < prev_end) {
                diagnostics.error("bad_offload",
                                  "offload ranges overlap for tensor", 157);
                return false;
            }
        }
        prev_tid = e.tensor_id;
        prev_end = e.data_offset + resolved;
        if (e.residency == 1 || e.residency == 2 || e.residency == 3) {
            if (total > UINT64_MAX - resolved) {
                diagnostics.error("overflow", "offload total overflow", 157);
                return false;
            }
            total += resolved;
        }
    }
    if (config.device_budget_bytes != 0 &&
        total > config.device_budget_bytes) {
        diagnostics.error("bad_offload",
                          "total_offload_bytes exceeds device_budget_bytes",
                          157);
        return false;
    }
    const std::uint32_t arch_id = config.offload_target_arch.empty()
        ? 0 : interner.idOf(config.offload_target_arch);
    if (!config.offload_target_arch.empty() && arch_id == UINT32_MAX) {
        diagnostics.error("bad_offload",
                          "offload target_arch not interned", 157);
        return false;
    }

    std::vector<std::uint8_t> p;
    p.reserve(kV3OffloadHeaderSize + ordered.size() * kV3OffloadRecSize);
    p.insert(p.end(), {'Q', 'O', 'F', 'L'});
    detail::appendU16(p, 1);
    detail::appendU16(p, config.offload_flags);
    detail::appendU32(p, static_cast<std::uint32_t>(ordered.size()));
    detail::appendU32(p, config.device_count);
    detail::appendU32(p, arch_id);
    detail::appendU32(p, model_config_crc32c);
    detail::appendU64(p, total);
    detail::appendU64(p, config.device_budget_bytes);
    detail::appendU64(p, config.host_reserved_bytes);
    for (std::size_t idx = 0; idx < ordered.size(); ++idx) {
        const V3OffloadEntry& e = ordered[idx];
        detail::appendU32(p, static_cast<std::uint32_t>(idx));
        detail::appendU32(p, e.tensor_id);
        detail::appendU32(p, e.layer_id);
        detail::appendU32(p, e.expert_id);
        detail::appendU32(p, e.flags);
        detail::appendU16(p, e.residency);
        detail::appendU16(p, e.priority);
        detail::appendU64(p, e.data_offset);
        detail::appendU64(p, e.data_size);
        detail::appendU32(p, e.device_id);
        detail::appendU32(p, e.bandwidth_class);
        detail::appendU32(p, e.alignment);
        detail::appendU32(p, 0);
        detail::appendU64(p, 0);
    }
    if (p.size() != kV3OffloadHeaderSize +
                          ordered.size() * kV3OffloadRecSize) {
        diagnostics.error("internal", "OffloadMap size mismatch", 157);
        return false;
    }
    out.emitted = true;
    out.payload = std::move(p);
    out.entry_count = static_cast<std::uint32_t>(ordered.size());
    out.total_offload_bytes = total;
    return true;
}

} // namespace backend
} // namespace compiler
} // namespace qwan
