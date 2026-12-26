#include "graph_ir.hpp"

#include <functional>
#include <queue>
#include <unordered_map>
#include <unordered_set>

namespace qbin {
namespace graph {

namespace {

bool fail(std::string* error, const std::string& message) {
  if (error != nullptr) *error = message;
  return false;
}

bool validate_named_attrs(const std::vector<NamedAttribute>& attrs,
                          const char* scope, std::string* error) {
  std::unordered_set<std::string> names;
  for (const NamedAttribute& attr : attrs) {
    if (attr.name.empty()) {
      return fail(error, std::string(scope) + " attribute name is empty");
    }
    if (!names.insert(attr.name).second) {
      return fail(error, std::string(scope) + " has duplicate attribute '" +
                             attr.name + "'");
    }
    if (!attribute_value_is_valid(attr.value, error)) return false;
  }
  return true;
}

bool topo_sort_unchecked(const Graph& graph, std::vector<NodeId>& order) {
  order.clear();
  const size_t n = graph.nodes.size();
  std::unordered_map<NodeId, size_t> index;
  index.reserve(n * 2 + 1);
  for (size_t i = 0; i < n; ++i) index[graph.nodes[i].id] = i;

  std::vector<std::vector<size_t>> adj(n);
  std::vector<size_t> indegree(n, 0);
  for (const Edge& e : graph.edges) {
    const size_t s = index[e.src_node];
    const size_t d = index[e.dst_node];
    adj[s].push_back(d);
    ++indegree[d];
  }

  std::priority_queue<NodeId, std::vector<NodeId>, std::greater<NodeId>> ready;
  for (size_t i = 0; i < n; ++i) {
    if (indegree[i] == 0) ready.push(graph.nodes[i].id);
  }

  order.reserve(n);
  while (!ready.empty()) {
    const NodeId id = ready.top();
    ready.pop();
    order.push_back(id);
    const size_t i = index[id];
    for (size_t d : adj[i]) {
      if (--indegree[d] == 0) ready.push(graph.nodes[d].id);
    }
  }
  return order.size() == n;
}

}  // namespace

const Node* find_node(const Graph& graph, NodeId id) {
  for (const Node& n : graph.nodes) {
    if (n.id == id) return &n;
  }
  return nullptr;
}

Node* find_node(Graph& graph, NodeId id) {
  for (Node& n : graph.nodes) {
    if (n.id == id) return &n;
  }
  return nullptr;
}

const Edge* find_edge(const Graph& graph, EdgeId id) {
  for (const Edge& e : graph.edges) {
    if (e.id == id) return &e;
  }
  return nullptr;
}

Edge* find_edge(Graph& graph, EdgeId id) {
  for (Edge& e : graph.edges) {
    if (e.id == id) return &e;
  }
  return nullptr;
}

bool graph_validate_structure(const Graph& graph, std::string* error) {
  std::unordered_map<NodeId, size_t> node_index;
  node_index.reserve(graph.nodes.size() * 2 + 1);
  for (size_t i = 0; i < graph.nodes.size(); ++i) {
    const Node& node = graph.nodes[i];
    if (node.id >= kMetadataOwner) {
      return fail(error, "node id " + std::to_string(node.id) +
                             " is reserved or invalid");
    }
    if (!node_index.emplace(node.id, i).second) {
      return fail(error, "duplicate node id " + std::to_string(node.id));
    }
    if (node.op == kInvalidOpId) {
      return fail(error, "node " + std::to_string(node.id) +
                             " has invalid op id 0");
    }
    for (const TensorType& t : node.outputs) {
      if (!is_valid_dtype(t.dtype)) {
        return fail(error, "node " + std::to_string(node.id) +
                               " has invalid output dtype " +
                               std::to_string(t.dtype));
      }
      for (int64_t dim : t.shape) {
        if (dim < -1) {
          return fail(error, "node " + std::to_string(node.id) +
                                 " has invalid output dimension");
        }
      }
    }
    if (!validate_named_attrs(node.attributes, "node", error)) return false;
  }

  std::unordered_map<EdgeId, const Edge*> edge_by_id;
  edge_by_id.reserve(graph.edges.size() * 2 + 1);
  std::unordered_map<NodeId, std::vector<EdgeId>> incoming;
  for (const Edge& edge : graph.edges) {
    if (edge.id == kInvalidEdgeId) {
      return fail(error, "edge uses reserved id UINT32_MAX");
    }
    if (!edge_by_id.emplace(edge.id, &edge).second) {
      return fail(error, "duplicate edge id " + std::to_string(edge.id));
    }
    if (node_index.find(edge.src_node) == node_index.end()) {
      return fail(error, "edge " + std::to_string(edge.id) +
                             " references missing source node " +
                             std::to_string(edge.src_node));
    }
    if (node_index.find(edge.dst_node) == node_index.end()) {
      return fail(error, "edge " + std::to_string(edge.id) +
                             " references missing destination node " +
                             std::to_string(edge.dst_node));
    }
    incoming[edge.dst_node].push_back(edge.id);
  }

  for (const Node& node : graph.nodes) {
    const auto it = incoming.find(node.id);
    const size_t derived_count =
        (it == incoming.end()) ? 0 : it->second.size();
    if (!node.input_edges.empty()) {
      if (node.input_edges.size() != derived_count) {
        return fail(error, "node " + std::to_string(node.id) +
                               " input edge list does not match incoming edges");
      }
      std::unordered_set<EdgeId> seen;
      for (EdgeId eid : node.input_edges) {
        if (!seen.insert(eid).second) {
          return fail(error, "node " + std::to_string(node.id) +
                                 " repeats input edge " +
                                 std::to_string(eid));
        }
        auto eit = edge_by_id.find(eid);
        if (eit == edge_by_id.end()) {
          return fail(error, "node " + std::to_string(node.id) +
                                 " references missing input edge " +
                                 std::to_string(eid));
        }
        if (eit->second->dst_node != node.id) {
          return fail(error, "node " + std::to_string(node.id) +
                                 " input edge " + std::to_string(eid) +
                                 " does not target this node");
        }
      }
      if (it != incoming.end()) {
        for (EdgeId eid : it->second) {
          if (seen.find(eid) == seen.end()) {
            return fail(error, "node " + std::to_string(node.id) +
                                   " input edge list is incomplete");
          }
        }
      }
    }
  }

  std::unordered_set<NodeId> endpoint_seen;
  for (NodeId id : graph.inputs) {
    if (node_index.find(id) == node_index.end()) {
      return fail(error, "graph input references missing node " +
                             std::to_string(id));
    }
    if (!endpoint_seen.insert(id).second) {
      return fail(error, "duplicate graph input node " + std::to_string(id));
    }
  }
  endpoint_seen.clear();
  for (NodeId id : graph.outputs) {
    if (node_index.find(id) == node_index.end()) {
      return fail(error, "graph output references missing node " +
                             std::to_string(id));
    }
    if (!endpoint_seen.insert(id).second) {
      return fail(error, "duplicate graph output node " + std::to_string(id));
    }
  }

  if (!validate_named_attrs(graph.attributes, "graph", error)) return false;
  if (!validate_named_attrs(graph.metadata, "metadata", error)) return false;

  std::unordered_set<uint32_t> subgraph_ids;
  for (const SubgraphRef& ref : graph.subgraphs) {
    if (!subgraph_ids.insert(ref.id).second) {
      return fail(error, "duplicate subgraph reference id " +
                             std::to_string(ref.id));
    }
    if (node_index.find(ref.node) == node_index.end()) {
      return fail(error, "subgraph " + std::to_string(ref.id) +
                             " references missing node " +
                             std::to_string(ref.node));
    }
    if (ref.entry != kInvalidNodeId &&
        node_index.find(ref.entry) == node_index.end()) {
      return fail(error, "subgraph " + std::to_string(ref.id) +
                             " references missing entry node " +
                             std::to_string(ref.entry));
    }
  }
  return true;
}

bool graph_has_cycle(const Graph& graph, std::string* error) {
  if (!graph_validate_structure(graph, error)) return false;
  std::vector<NodeId> order;
  if (!topo_sort_unchecked(graph, order)) return true;
  return false;
}

bool graph_topological_sort(const Graph& graph, std::vector<NodeId>& order,
                            std::string* error) {
  if (!graph_validate_structure(graph, error)) {
    order.clear();
    return false;
  }
  if (!topo_sort_unchecked(graph, order)) {
    order.clear();
    return fail(error, "graph contains a cycle");
  }
  return true;
}

bool graph_validate(const Graph& graph, std::string* error) {
  if (!graph_validate_structure(graph, error)) return false;
  std::vector<NodeId> order;
  if (!topo_sort_unchecked(graph, order)) {
    return fail(error, "graph contains a cycle");
  }
  return true;
}

bool graph_validate_with_ops(const Graph& graph, const OpRegistry& registry,
                             std::string* error) {
  if (!graph_validate_structure(graph, error)) return false;

  std::unordered_map<NodeId, size_t> incoming_count;
  for (const Edge& edge : graph.edges) {
    ++incoming_count[edge.dst_node];
  }

  for (const Node& node : graph.nodes) {
    const OpDesc* op = registry.find(node.op);
    if (op == nullptr) {
      return fail(error, "node " + std::to_string(node.id) +
                             " uses unknown op id " +
                             std::to_string(node.op));
    }
    const size_t arity = incoming_count[node.id];
    if (arity < op->min_arity || arity > op->max_arity) {
      return fail(error, "node " + std::to_string(node.id) + " op '" +
                             op->name + "' expects " +
                             std::to_string(op->min_arity) + ".." +
                             std::to_string(op->max_arity) +
                             " inputs but has " + std::to_string(arity));
    }
    if (!validate_node_attributes(*op, node.attributes, error)) return false;
  }

  std::vector<NodeId> order;
  if (!topo_sort_unchecked(graph, order)) {
    return fail(error, "graph contains a cycle");
  }
  return true;
}

}  // namespace graph
}  // namespace qbin
