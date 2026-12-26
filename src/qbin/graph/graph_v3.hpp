#pragma once

// QWAN qbin v3 neural graph encoding (sections 48..54) with v2 compatibility
// for section payload versions 1 (GraphMeta 32 B, GraphNodes 64 B).
//
// Section IDs (docs/spec/qbin-v3.md section 6.3 / section 14):
//   48 GraphMeta      GraphMetaV3 (64 B, pv2; pv1 = v2 32 B GraphMeta)
//   49 GraphNodes     GraphNodeV3[count] (96 B, pv2; pv1 = v2 64 B GraphNode)
//   50 GraphEdges     GraphEdge[count] (32 B, pv1, v2 layout)
//   51 GraphAttrs     GraphAttrRec[count] (32 B, pv1, v2 layout)
//   52 GraphAttrData  attribute array blob (pv1, v2 layout)
//   53 OpRegistry     OpRegistryHeader (48 B) + OpDescRec[op_count] (64 B) +
//                     zero padding + AttrSchemaRec[schema_count] (32 B)
//   54 Subgraphs      SubgraphHeader (16 B) + SubgraphRec[count] (32 B)
//
// All graph strings are 32-bit IDs into section 2 (StringPool). Every section
// payload is little-endian with explicit field offsets; no implicit struct
// layout is relied upon.
//
// Documented representation notes (mapping the existing in-memory Graph IR to
// the normative on-disk v3 op ID space):
//   * Built-in ops are mapped between the in-memory OpId constants and the
//     qbin-v3 / neural-ir IDs (1 INPUT .. 23 DEQUANTIZE). Custom IDs >= 1000
//     are written unchanged.
//   * GraphNodeV3 tensor_ref / subgraph_id / kernel_hint_index use the fields
//     appended to graph::Node; UINT32_MAX means "none".
//   * GraphNodeV3 has no output type table; output_count is preserved, output
//     TensorType placeholders (dtype Unknown, empty shape) are reconstructed
//     on decode. Callers needing shapes should keep them in tensor metadata.
//   * Graph-level attributes and metadata entries have no owner slice in the
//     v3 graph sections and are rejected by the encoder when non-empty.
//   * Existing AttrType values map onto v2 GraphAttr value types:
//     I64->1, F64->2, Bool->3, String->4 (ID), IntList->7 (i64[] blob),
//     FloatList->8 (f64[] blob). AttrType::Bytes has no v2 value type and is
//     rejected by graph v3 serialization.
//   * Subgraphs: SubgraphRec stores a contiguous node slice. When encoding an
//     existing graph::SubgraphRef, the slice is derived as the range covering
//     its node and entry (entry defaults to node); decode stores the slice
//     start in ref.node and the entry node in ref.entry.

#include "attributes.hpp"
#include "graph_ir.hpp"
#include "op_registry.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qbin {
namespace graph {
namespace v3 {

constexpr uint32_t kSectionGraphMeta = 48;
constexpr uint32_t kSectionGraphNodes = 49;
constexpr uint32_t kSectionGraphEdges = 50;
constexpr uint32_t kSectionGraphAttrs = 51;
constexpr uint32_t kSectionGraphAttrData = 52;
constexpr uint32_t kSectionOpRegistry = 53;
constexpr uint32_t kSectionSubgraphs = 54;

constexpr uint32_t kGraphMetaPayloadVersion = 2;
constexpr uint32_t kGraphNodesPayloadVersion = 2;
constexpr uint32_t kGraphAuxPayloadVersion = 1;
constexpr uint32_t kGraphMetaPayloadVersionV1 = 1;
constexpr uint32_t kGraphNodesPayloadVersionV1 = 1;

constexpr uint32_t kGraphMetaSizeV3 = 64;
constexpr uint32_t kGraphMetaSizeV2 = 32;
constexpr uint32_t kGraphNodeSizeV3 = 96;
constexpr uint32_t kGraphNodeSizeV2 = 64;
constexpr uint32_t kGraphEdgeSize = 32;
constexpr uint32_t kGraphAttrSize = 32;

constexpr uint32_t kOpRegistryHeaderSize = 48;
constexpr uint32_t kOpDescRecordSize = 64;
constexpr uint32_t kAttrSchemaRecordSize = 32;
constexpr uint32_t kSubgraphHeaderSize = 16;
constexpr uint32_t kSubgraphRecordSize = 32;

constexpr uint32_t kGraphMetaMagic = 0x46524751u;    // "QGRF"
constexpr uint32_t kOpRegistryMagic = 0x52504F51u;   // "QOPR"
constexpr uint32_t kSubgraphMagic = 0x42475351u;     // "QSGB"
constexpr uint32_t kStringPoolMagic = 0x52545351u;   // "QSTR"
constexpr uint32_t kStringPoolPayloadVersion = 1;
constexpr uint32_t kStringPoolHeaderSize = 40;
constexpr uint32_t kStringPoolEntrySize = 16;

// GraphMetaV3 flags (spec section 14.1).
constexpr uint32_t kGraphMetaFlagTopologicallySorted = 1u << 0;
constexpr uint32_t kGraphMetaFlagHasDynamicShapes = 1u << 1;
constexpr uint32_t kGraphMetaFlagHasOpRegistry = 1u << 2;
constexpr uint32_t kGraphMetaFlagHasSubgraphs = 1u << 3;
constexpr uint32_t kGraphMetaFlagHasSectionRefs = 1u << 4;
constexpr uint32_t kGraphMetaKnownFlags =
    kGraphMetaFlagTopologicallySorted | kGraphMetaFlagHasDynamicShapes |
    kGraphMetaFlagHasOpRegistry | kGraphMetaFlagHasSubgraphs |
    kGraphMetaFlagHasSectionRefs;

// GraphNodeV3 flags.
constexpr uint32_t kGraphNodeFlagConstant = 1u << 0;
constexpr uint32_t kGraphNodeFlagTrainable = 1u << 1;
constexpr uint32_t kGraphNodeFlagDynamicShape = 1u << 2;
constexpr uint32_t kGraphNodeFlagFused = 1u << 3;
constexpr uint32_t kGraphNodeFlagControlFlow = 1u << 4;
constexpr uint32_t kGraphNodeKnownFlags = 0x1Fu;

// OpDescriptor / AttrSchema flags.
constexpr uint16_t kOpDescFlagSideEffect = 1u << 0;
constexpr uint16_t kOpDescFlagDeterministic = 1u << 1;
constexpr uint16_t kOpDescFlagVariadic = 1u << 2;
constexpr uint16_t kOpDescFlagStateful = 1u << 3;
constexpr uint16_t kOpDescKnownFlags = 0x0Fu;

constexpr uint8_t kAttrSchemaFlagRequired = 1u << 0;
constexpr uint8_t kAttrSchemaFlagHasDefault = 1u << 1;
constexpr uint8_t kAttrSchemaFlagRepeated = 1u << 2;
constexpr uint8_t kAttrSchemaKnownFlags = 0x07u;

// SubgraphRec flags.
constexpr uint32_t kSubgraphFlagExported = 1u << 0;
constexpr uint32_t kSubgraphFlagRecursive = 1u << 1;
constexpr uint32_t kSubgraphKnownFlags = 0x03u;

constexpr uint32_t kSubgraphHeaderMagic = kSubgraphMagic;

// v2 GraphAttr value_type codes (qbin-v2 section 14.4).
constexpr uint8_t kAttrValueU64 = 0;
constexpr uint8_t kAttrValueI64 = 1;
constexpr uint8_t kAttrValueF64 = 2;
constexpr uint8_t kAttrValueBool = 3;
constexpr uint8_t kAttrValueString = 4;
constexpr uint8_t kAttrValueTensor = 5;
constexpr uint8_t kAttrValueU64Array = 6;
constexpr uint8_t kAttrValueI64Array = 7;
constexpr uint8_t kAttrValueF64Array = 8;
constexpr uint8_t kAttrValueU32Array = 9;
constexpr uint8_t kAttrValueKnownMax = kAttrValueU32Array;

// CRC32C / CRC32 helpers (reflected 0x82F63B78 / 0xEDB88320, init/final
// 0xFFFFFFFF). Empty input yields 0.
uint32_t graph_crc32c(const uint8_t* data, size_t size);
uint32_t graph_crc32c(ByteSpan data);
uint32_t graph_crc32(const uint8_t* data, size_t size);
uint32_t graph_crc32(ByteSpan data);

// Conversion between the in-memory OpId constants (op_registry.hpp) and the
// normative qbin-v3 op ID space (spec section 14.2). Returns 0 / kInvalidOpId
// for IDs in reserved ranges 24..999.
uint32_t qbin_v3_op_id_from_graph(OpId op);
OpId graph_op_id_from_qbin_v3(uint32_t spec_op_id);

// Deterministic string table matching section 2. ID 0 is always "" and all
// entries are sorted in strictly ascending unsigned-byte order.
class StringTable {
 public:
  StringTable();

  static StringTable from_strings(const std::vector<std::string>& strings);
  static StringTable build_from_graph(const Graph& graph,
                                      const OpRegistry& registry);

  bool assign_sorted(std::vector<std::string> sorted_strings,
                     std::string* error = nullptr);

  uint32_t find(const std::string& value) const;
  const std::string* get(uint32_t id) const;
  bool contains(uint32_t id) const { return id < strings_.size(); }
  size_t size() const { return strings_.size(); }
  bool empty() const { return strings_.empty(); }
  const std::vector<std::string>& strings() const { return strings_; }

  bool operator==(const StringTable& other) const {
    return strings_ == other.strings_;
  }
  bool operator!=(const StringTable& other) const { return !(*this == other); }

 private:
  std::vector<std::string> strings_;
};

// Standalone section 2 StringPool payload (v2 layout unchanged, pv1).
bool encode_string_pool(const StringTable& table, std::vector<uint8_t>& out,
                        std::string* error = nullptr);
bool decode_string_pool(ByteSpan payload, StringTable& out,
                        std::string* error = nullptr);

struct SectionPayload {
  uint32_t id = 0;
  uint32_t payload_version = 1;
  std::vector<uint8_t> bytes;
  uint32_t crc32c = 0;
  uint32_t crc32 = 0;
  bool present = false;
};

// Sections are emitted in ascending ID order: 48,49,50,51,52,53,54. Optional
// sections 53/54 have present == false and empty bytes when absent.
using EncodedGraphSections = std::array<SectionPayload, 7>;

struct SectionInput {
  uint32_t id = 0;
  uint32_t payload_version = 1;
  ByteSpan bytes{};
};

// Decoded GraphMetaV3 / GraphMeta v1 fields.
struct GraphMetaInfo {
  uint32_t version = kGraphMetaPayloadVersion;
  uint32_t flags = 0;
  uint32_t node_count = 0;
  uint32_t edge_count = 0;
  uint32_t attr_count = 0;
  uint32_t attr_data_size = 0;
  uint32_t input_count = 0;
  uint32_t output_count = 0;
  uint32_t op_count = 0;
  uint32_t subgraph_count = 0;
  uint32_t node_record_size = kGraphNodeSizeV3;
  uint32_t op_registry_crc32c = 0;
  uint32_t subgraph_crc32c = 0;
};

// Explicit-format records for inspection / low-level construction.
struct GraphNodeV3Rec {
  uint32_t name_str = 0;
  uint32_t op_id = 0;
  uint16_t flags = 0;
  uint32_t in_edge_off = 0;
  uint32_t in_edge_count = 0;
  uint32_t output_count = 0;
  uint32_t attr_off = 0;
  uint32_t attr_count = 0;
  uint32_t tensor_ref = 0xFFFFFFFFu;
  uint32_t subgraph_id = 0xFFFFFFFFu;
  uint32_t kernel_hint_index = 0xFFFFFFFFu;
};

struct GraphEdgeRec {
  uint32_t src_node = 0;
  uint16_t src_slot = 0;
  uint32_t dst_node = 0;
  uint16_t dst_slot = 0;
};

struct GraphAttrRec {
  uint32_t key_str = 0;
  uint8_t value_type = 0;
  uint64_t a = 0;
  uint64_t b = 0;
};

struct OpDescRec {
  uint32_t op_id = 0;
  uint32_t name_str = 0;
  uint16_t min_arity = 0;
  uint16_t max_arity = 0;
  uint32_t attr_schema_off = 0;
  uint32_t attr_schema_count = 0;
  uint16_t flags = 0;
};

struct AttrSchemaRec {
  uint32_t name_str = 0;
  uint32_t op_id = 0;
  uint8_t attr_type = 0;
  uint8_t flags = 0;
  uint64_t default_a = 0;
  uint64_t default_b = 0;
};

struct SubgraphRec {
  uint32_t subgraph_id = 0;
  uint32_t name_str = 0;
  uint32_t node_off = 0;
  uint32_t node_count = 0;
  uint32_t entry_node = 0;
  uint32_t flags = 0;
};

// Deterministic canonicalization:
//   * topologically sorts nodes (ties broken by ascending old node ID then
//     name bytes), assigns node IDs 0..N-1;
//   * validates unique non-empty names, valid ops/flags, existing graph and
//     metadata attributes are rejected (not representable in v3 sections);
//   * rebuilds edges sorted by (dst_node, dst_slot, src_node, src_slot),
//     assigns edge IDs 0..E-1, requires contiguous dst slots 0..k-1, sets
//     node.input_edges, and enforces src_node < dst_node;
//   * rebuilds inputs/outputs from INPUT/OUTPUT nodes in canonical order.
bool canonicalize_graph_v3(Graph& graph, std::string* error = nullptr);
bool assign_deterministic_ids(Graph& graph, std::string* error = nullptr);

// Structural + op validation of a graph in v3/Graph form.
bool validate_graph_v3(const Graph& graph, const OpRegistry& registry,
                       std::string* error = nullptr);

// Encodes graph sections 48..54. The graph is canonicalized in a private copy
// (the caller's graph is untouched). `strings` must contain every referenced
// string; the second overload builds and returns a fresh canonical table.
bool encode_graph_sections_v3(const Graph& graph, const OpRegistry& registry,
                              const StringTable& strings,
                              EncodedGraphSections& out,
                              std::string* error = nullptr);
bool encode_graph_sections_v3(const Graph& graph, const OpRegistry& registry,
                              EncodedGraphSections& out,
                              StringTable& out_strings,
                              std::string* error = nullptr);

// Decodes sections 48..54. Required sections 48..52 must be present; 53 and
// 54 are optional. String IDs resolve through `strings`. The decoded graph is
// canonical, structurally validated and checked against the decoded (or
// built-in) op registry. Accepts pv1 for sections 48/49 (v2 compatibility).
bool decode_graph_sections_v3(const std::vector<SectionInput>& inputs,
                              const StringTable& strings, Graph& out_graph,
                              OpRegistry& out_registry,
                              std::string* error = nullptr);
bool decode_graph_sections_v3(const std::array<ByteSpan, 7>& sections,
                              const StringTable& strings, Graph& out_graph,
                              OpRegistry& out_registry,
                              std::string* error = nullptr);
bool decode_graph_sections_v3(const std::vector<SectionInput>& inputs,
                              ByteSpan string_pool_payload, Graph& out_graph,
                              OpRegistry& out_registry,
                              std::string* error = nullptr);

// Topology traversal helpers over Graph (works for any canonical graph).
bool graph_v3_topological_order(const Graph& graph, std::vector<NodeId>& order,
                                std::string* error = nullptr);
bool graph_v3_reachable_from(const Graph& graph,
                             const std::vector<NodeId>& roots,
                             std::vector<NodeId>& reachable,
                             std::string* error = nullptr);

}  // namespace v3
}  // namespace graph
}  // namespace qbin
