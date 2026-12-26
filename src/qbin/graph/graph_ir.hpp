#pragma once

#include "attributes.hpp"
#include "op_registry.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace qbin {
namespace graph {

using NodeId = uint32_t;
using EdgeId = uint32_t;

constexpr NodeId kInvalidNodeId = 0xFFFFFFFFu;
// Reserved attribute owners stored in the attribute table.
constexpr NodeId kGraphAttributeOwner = 0xFFFFFFFFu;
constexpr NodeId kMetadataOwner = 0xFFFFFFFEu;
constexpr EdgeId kInvalidEdgeId = 0xFFFFFFFFu;

enum class DType : uint32_t {
  Unknown = 0,
  F32 = 1,
  F16 = 2,
  BF16 = 3,
  I32 = 4,
  I64 = 5,
  U8 = 6,
  Bool = 7,
  U32 = 8,
  F64 = 9
};

inline bool is_valid_dtype(uint32_t dtype) {
  return dtype <= static_cast<uint32_t>(DType::F64);
}

struct TensorType {
  uint32_t dtype = static_cast<uint32_t>(DType::Unknown);
  std::vector<int64_t> shape;

  bool operator==(const TensorType& other) const {
    return dtype == other.dtype && shape == other.shape;
  }
  bool operator!=(const TensorType& other) const { return !(*this == other); }
};

struct Node {
  NodeId id = kInvalidNodeId;
  OpId op = kInvalidOpId;
  std::string name;
  // Input edge IDs. When populated these must match the incoming edges derived
  // from Graph::edges; encoders canonicalize them from the edge table.
  std::vector<EdgeId> input_edges;
  std::vector<TensorType> outputs;
  std::vector<NamedAttribute> attributes;
  uint32_t flags = 0;
  // Optional qbin-v3 cross-section references (UINT32_MAX = none).
  uint32_t tensor_ref = 0xFFFFFFFFu;
  uint32_t subgraph_id = 0xFFFFFFFFu;
  uint32_t kernel_hint_index = 0xFFFFFFFFu;
};

struct Edge {
  EdgeId id = kInvalidEdgeId;
  NodeId src_node = kInvalidNodeId;
  uint32_t src_port = 0;
  NodeId dst_node = kInvalidNodeId;
  uint32_t dst_port = 0;
  uint32_t flags = 0;
};

struct SubgraphRef {
  uint32_t id = 0;
  NodeId node = kInvalidNodeId;
  NodeId entry = kInvalidNodeId;
  std::string name;
  uint32_t flags = 0;
};

struct Graph {
  uint32_t flags = 0;
  std::vector<Node> nodes;
  std::vector<Edge> edges;
  std::vector<NodeId> inputs;
  std::vector<NodeId> outputs;
  // Graph-level named attributes (owner kGraphAttributeOwner).
  std::vector<NamedAttribute> attributes;
  // Free-form metadata entries (owner kMetadataOwner).
  std::vector<NamedAttribute> metadata;
  std::vector<SubgraphRef> subgraphs;
};

const Node* find_node(const Graph& graph, NodeId id);
Node* find_node(Graph& graph, NodeId id);
const Edge* find_edge(const Graph& graph, EdgeId id);
Edge* find_edge(Graph& graph, EdgeId id);

// Structural validation: unique IDs, dangling edges, ID/owner sentinels,
// output types/shapes, attribute validity, duplicate attributes, subgraph
// references. Does not reject cycles and does not consult an OpRegistry.
bool graph_validate_structure(const Graph& graph, std::string* error = nullptr);

// Returns true when the graph contains a directed cycle. On structural error
// returns false and populates `error` when provided.
bool graph_has_cycle(const Graph& graph, std::string* error = nullptr);

// Deterministic Kahn topological sort (ties broken by ascending NodeId).
// Returns false on structural error or when a cycle is present.
bool graph_topological_sort(const Graph& graph, std::vector<NodeId>& order,
                            std::string* error = nullptr);

// Structural validation plus acyclicity check.
bool graph_validate(const Graph& graph, std::string* error = nullptr);

// Structural validation, acyclicity, op existence, arity checks, and
// attribute schema validation against `registry`.
bool graph_validate_with_ops(const Graph& graph, const OpRegistry& registry,
                             std::string* error = nullptr);

}  // namespace graph
}  // namespace qbin
