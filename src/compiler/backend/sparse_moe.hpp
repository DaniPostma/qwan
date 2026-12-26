// QWAN compiler backend — qbin v3 sparse tensors (34-36) and MoE (40-43).
#ifndef QWAN_COMPILER_BACKEND_SPARSE_MOE_HPP
#define QWAN_COMPILER_BACKEND_SPARSE_MOE_HPP

#include <cstdint>
#include <vector>

#include "qbin_v3_model.hpp"
#include "qbin_v3_tensors.hpp"

namespace qwan {
namespace compiler {
namespace backend {

struct SparseEmissionOutput {
    bool emitted = false;
    std::vector<std::uint8_t> dir_payload;
    std::vector<std::uint8_t> index_payload;
    std::vector<std::uint8_t> value_payload;
    std::uint32_t entry_count = 0;
    std::uint32_t header_flags = 0;
};

bool emitV3Sparse(const std::vector<V3SparseTensor>& sparse,
                  Diagnostics& diagnostics, StringInterner& interner,
                  SparseEmissionOutput& out);

struct MoEEmissionOutput {
    bool emitted = false;
    bool has_map = false;
    std::vector<std::uint8_t> config_payload;
    std::vector<std::uint8_t> layers_payload;
    std::vector<std::uint8_t> experts_payload;
    std::vector<std::uint8_t> map_payload;
    std::uint32_t layer_count = 0;
    std::uint32_t expert_count = 0;
    std::uint32_t map_count = 0;
    std::uint32_t top_k = 0;
    std::uint32_t shared_expert_count = 0;
};

bool emitV3MoE(const V3MoEConfig& config,
               const std::vector<PlacedV3Tensor>* placed_tensors,
               Diagnostics& diagnostics, MoEEmissionOutput& out);

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_SPARSE_MOE_HPP
