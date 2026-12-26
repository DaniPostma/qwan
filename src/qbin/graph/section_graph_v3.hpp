#pragma once

// qbin v3 SectionGraph (section 5) encoder/decoder and traversal helpers.
// Layout and rules: docs/spec/qbin-v3.md section 10.
//
// Payload:
//   SectionGraphHeader (48 B)
//   SectionNodeRec[node_count] (24 B)
//   zero padding to edges_off (align8)
//   SectionEdgeRec[edge_count] (16 B)
//   zero padding to refs_off (align8)
//   SectionRefRec[ref_count] (24 B)

#include "attributes.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qbin {
namespace graph {
namespace v3 {

constexpr uint32_t kSectionSectionGraph = 5;
constexpr uint32_t kSectionGraphPayloadVersion = 1;
constexpr uint32_t kSectionGraphMagic = 0x52475351u;  // "QSGR"
constexpr uint32_t kSectionGraphHeaderSize = 48;
constexpr uint32_t kSectionGraphNodeSize = 24;
constexpr uint32_t kSectionGraphEdgeSize = 16;
constexpr uint32_t kSectionGraphRefSize = 24;
constexpr uint16_t kSectionGraphFlagComplete = 1u << 0;
constexpr uint16_t kSectionGraphKnownFlags = kSectionGraphFlagComplete;
constexpr uint16_t kSectionGraphEdgeFlagOptional = 1u << 0;
constexpr uint16_t kSectionGraphEdgeKnownFlags = kSectionGraphEdgeFlagOptional;
constexpr uint16_t kSectionGraphRefFlagOptional = 1u << 0;
constexpr uint16_t kSectionGraphRefKnownFlags = kSectionGraphRefFlagOptional;

// Edge relation codes (spec section 10).
constexpr uint16_t kRelationContains = 1;
constexpr uint16_t kRelationReferences = 2;
constexpr uint16_t kRelationPatches = 3;
constexpr uint16_t kRelationDerivedFrom = 4;
constexpr uint16_t kRelationIndexFor = 5;
constexpr uint16_t kRelationAdapterFor = 6;
constexpr uint16_t kRelationCacheFor = 7;
constexpr uint16_t kRelationCheckpointFor = 8;
constexpr uint16_t kRelationStreamFrom = 9;
constexpr uint16_t kRelationKernelFor = 10;
constexpr uint16_t kRelationIntegrityFor = 11;

// Concrete reference kind codes (spec section 10).
constexpr uint16_t kRefKindTensor = 1;
constexpr uint16_t kRefKindGraphNode = 2;
constexpr uint16_t kRefKindAdapter = 3;
constexpr uint16_t kRefKindCache = 4;
constexpr uint16_t kRefKindTraining = 5;
constexpr uint16_t kRefKindKernel = 6;
constexpr uint16_t kRefKindModelConfig = 7;
constexpr uint16_t kRefKindTokenizer = 8;
constexpr uint16_t kRefKindIndex = 9;

struct SectionGraphDirectoryEntry {
  uint32_t section_id = 0;
  uint16_t kind = 0;
  uint16_t payload_version = 1;
};

struct SectionGraphNode {
  uint32_t section_id = 0;
  uint16_t kind = 0;
  uint16_t payload_version = 1;
  uint32_t dep_off = 0;
  uint32_t dep_count = 0;
  uint64_t reserved0 = 0;
};

struct SectionGraphEdge {
  uint32_t src_section = 0;
  uint32_t dst_section = 0;
  uint16_t relation = 0;
  uint16_t flags = 0;
  uint32_t aux = 0;
};

struct SectionGraphRef {
  uint32_t from_section = 0;
  uint32_t to_section = 0;
  uint16_t kind = 0;
  uint16_t flags = 0;
  uint32_t ref_index = 0;
  uint64_t aux = 0;
};

struct SectionGraph {
  uint16_t flags = kSectionGraphFlagComplete;
  std::vector<SectionGraphNode> nodes;
  std::vector<SectionGraphEdge> edges;
  std::vector<SectionGraphRef> refs;
};

const char* section_relation_name(uint16_t relation);
const char* section_ref_kind_name(uint16_t kind);

// Encodes a canonical section graph from directory entries and edges/refs.
// `directory` must include section 5 itself (it has no outgoing edges).
// Edges and refs are sorted deterministically; references to absent sections
// require the OPTIONAL flag. Returns false on duplicates, missing required
// endpoints, invalid codes or cycles.
bool encode_section_graph(
    const std::vector<SectionGraphDirectoryEntry>& directory,
    const std::vector<SectionGraphEdge>& edges,
    const std::vector<SectionGraphRef>& refs, std::vector<uint8_t>& out,
    SectionGraph* canonical_out = nullptr, std::string* error = nullptr);

// Encodes an already assembled SectionGraph (nodes must have dep slices).
bool encode_section_graph(const SectionGraph& graph, std::vector<uint8_t>& out,
                          std::string* error = nullptr);

// Decodes and validates a section 5 payload.
bool decode_section_graph(ByteSpan payload, SectionGraph& out,
                          std::string* error = nullptr);

// Validates internal consistency, optional reference rules, sortedness and
// acyclicity. If optional_directory_ids is non-null it must contain every
// present section ID.
bool section_graph_validate(
    const SectionGraph& graph,
    const std::vector<uint32_t>* optional_directory_ids = nullptr,
    std::string* error = nullptr);

// Required closure: root plus all sections reached through non-OPTIONAL
// dependency edges, sorted ascending and unique.
bool section_graph_required_closure(const SectionGraph& graph,
                                    uint32_t root_section,
                                    std::vector<uint32_t>& out_sections,
                                    std::string* error = nullptr);

// Topological order with dependencies before dependents (iterative Kahn,
// deterministic by ascending section ID).
bool section_graph_topological_order(const SectionGraph& graph,
                                     std::vector<uint32_t>& out_order,
                                     std::string* error = nullptr);

}  // namespace v3
}  // namespace graph
}  // namespace qbin
