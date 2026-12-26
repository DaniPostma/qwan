// QWAN compiler backend — deterministic graph section serializer.
#ifndef QWAN_COMPILER_BACKEND_GRAPH_SERIALIZER_HPP
#define QWAN_COMPILER_BACKEND_GRAPH_SERIALIZER_HPP

#include <cstdint>
#include <vector>

#include "backend.hpp"

namespace qwan {
namespace compiler {
namespace backend {

struct GraphSerialization {
    std::vector<std::uint8_t> meta_payload;      // section 48
    std::vector<std::uint8_t> nodes_payload;     // section 49
    std::vector<std::uint8_t> edges_payload;     // section 50
    std::vector<std::uint8_t> attrs_payload;     // section 51
    std::vector<std::uint8_t> attr_data_payload; // section 52

    std::uint32_t node_count = 0;
    std::uint32_t edge_count = 0;
    std::uint32_t attr_count = 0;
    std::uint32_t input_count = 0;
    std::uint32_t output_count = 0;
};

// Register all strings needed by the graph (node names, attribute keys,
// string attribute values) with the interner before finalize().
void collectGraphStrings(const EmitterGraph& graph, StringInterner& interner,
                         Diagnostics& diagnostics);

// Serialize graph sections. Nodes are topologically sorted with node-name
// tie-breaking; edges are sorted by (dst_node, dst_slot); attributes are
// sorted per node by key bytes. interner must be finalized.
bool serializeGraph(const EmitterGraph& graph, const StringInterner& interner,
                    Diagnostics& diagnostics, GraphSerialization& out);

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_GRAPH_SERIALIZER_HPP
