// QWAN compiler backend — qbin v3 graph serializer (sections 48-52).
//
// v3 upgrades GraphMeta to GraphMetaV3 (64 B, pv2) and GraphNodes to
// GraphNodeV3 (96 B, pv2) while GraphEdges/GraphAttrs/GraphAttrData keep the
// v2 byte layouts.  Optional OpRegistry (53) and Subgraphs (54) payloads are
// supplied externally and summarized through V3GraphSerializeAux.
#ifndef QWAN_COMPILER_BACKEND_QBIN_V3_GRAPH_HPP
#define QWAN_COMPILER_BACKEND_QBIN_V3_GRAPH_HPP

#include <cstdint>
#include <vector>

#include "qbin_v3_model.hpp"
#include "qbin_v3_tensors.hpp"

namespace qwan {
namespace compiler {
namespace backend {

struct V3GraphSerializeAux {
    bool has_op_registry = false;
    std::uint32_t op_count = 0;
    std::uint32_t op_registry_crc32c = 0;
    bool has_subgraphs = false;
    std::uint32_t subgraph_count = 0;
    std::uint32_t subgraph_crc32c = 0;
    std::vector<std::uint32_t> valid_subgraph_ids;
    bool has_kernel_hints = false;
    std::uint32_t kernel_hint_count = 0;
};

struct GraphV3Serialization {
    std::vector<std::uint8_t> meta_payload;      // section 48, pv2, 64 B
    std::vector<std::uint8_t> nodes_payload;     // section 49, pv2, 96 B each
    std::vector<std::uint8_t> edges_payload;     // section 50, pv1
    std::vector<std::uint8_t> attrs_payload;     // section 51, pv1
    std::vector<std::uint8_t> attr_data_payload; // section 52, pv1

    std::uint32_t node_count = 0;
    std::uint32_t edge_count = 0;
    std::uint32_t attr_count = 0;
    std::uint32_t attr_data_size = 0;
    std::uint32_t input_count = 0;
    std::uint32_t output_count = 0;
    std::uint32_t op_count = 0;
    std::uint32_t subgraph_count = 0;
    std::uint16_t meta_flags = 0;

    // Topological mapping between the caller's original node indices and the
    // serialized node record indices.
    std::vector<std::uint32_t> topo_index_of_original;
    std::vector<std::uint32_t> original_of_topo;
};

// Register all strings required by the v3 graph (node names, attribute keys,
// string attribute values, and optional extra tensor names) before finalize().
void collectGraphStringsV3(const EmitterGraph& graph,
                           const std::vector<V3GraphNodeExtra>& extras,
                           StringInterner& interner,
                           Diagnostics& diagnostics);

// Serialize graph sections 48-52 in v3 layouts.  `extras` is indexed by the
// caller's original node index and may be shorter than the node list.
// `placed_tensors`, when non-null, validates tensor_ref/attribute tensor IDs
// and node/tensor name collisions.
bool serializeGraphV3(const EmitterGraph& graph,
                      const StringInterner& interner,
                      const std::vector<PlacedV3Tensor>* placed_tensors,
                      const std::vector<V3GraphNodeExtra>& extras,
                      const V3GraphSerializeAux& aux,
                      Diagnostics& diagnostics,
                      GraphV3Serialization& out);

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_QBIN_V3_GRAPH_HPP
