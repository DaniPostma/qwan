// QWAN compiler backend — qbin v3 execution descriptors: kernel selection
// hints (155), fused kernels (156) and offload map (157).
#ifndef QWAN_COMPILER_BACKEND_FUSED_KERNEL_CODEGEN_HPP
#define QWAN_COMPILER_BACKEND_FUSED_KERNEL_CODEGEN_HPP

#include <cstdint>
#include <vector>

#include "qbin_v3_model.hpp"
#include "qbin_v3_tensors.hpp"

namespace qwan {
namespace compiler {
namespace backend {

struct KernelHintsEmissionOutput {
    bool emitted = false;
    std::vector<std::uint8_t> payload;
    std::uint32_t hint_count = 0;
};

bool emitV3KernelHints(const std::vector<V3KernelHint>& hints,
                       StringInterner& interner,
                       std::uint32_t tensor_count,
                       const V3MoEConfig* moe,
                       const V3KernelConfig& config,
                       std::uint32_t model_config_crc32c,
                       Diagnostics& diagnostics,
                       KernelHintsEmissionOutput& out);

struct FusedEmissionOutput {
    bool emitted = false;
    std::vector<std::uint8_t> payload;
    std::uint32_t kernel_count = 0;
    std::uint32_t covered_node_count = 0;
};

bool emitV3FusedKernels(const std::vector<V3FusedKernel>& kernels,
                        StringInterner& interner,
                        std::uint32_t graph_node_count,
                        const std::vector<std::uint32_t>& topo_index_of_original,
                        const std::uint32_t* graph_nodes_crc32c,
                        const V3KernelConfig& config,
                        std::uint32_t model_config_crc32c,
                        Diagnostics& diagnostics,
                        FusedEmissionOutput& out);

// Deterministic, conservative automatic descriptor synthesis for adjacent
// activation/norm patterns in a topologically sorted graph. Only invoked when
// the caller explicitly enables V3KernelConfig::synthesize_fused.
bool synthesizeV3FusedKernels(const EmitterGraph& graph,
                              const std::vector<std::uint32_t>& topo_index_of_original,
                              const std::vector<std::uint32_t>& original_of_topo,
                              Diagnostics& diagnostics,
                              std::vector<V3FusedKernel>& out);

struct OffloadEmissionOutput {
    bool emitted = false;
    std::vector<std::uint8_t> payload;
    std::uint32_t entry_count = 0;
    std::uint64_t total_offload_bytes = 0;
};

bool emitV3OffloadMap(const std::vector<V3OffloadEntry>& entries,
                      const std::vector<PlacedV3Tensor>& tensors,
                      StringInterner& interner,
                      const V3KernelConfig& config,
                      std::uint32_t model_config_crc32c,
                      Diagnostics& diagnostics,
                      OffloadEmissionOutput& out);

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_FUSED_KERNEL_CODEGEN_HPP
