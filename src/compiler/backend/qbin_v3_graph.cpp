#include "qbin_v3_graph.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <map>
#include <queue>
#include <set>
#include <string>
#include <unordered_map>
#include <utility>

#include "tensor_placer.hpp"

namespace qwan {
namespace compiler {
namespace backend {

namespace {

std::uint64_t attrScalarBits(const EmitterAttr& a, const StringInterner& str,
                             bool& ok, std::string& err) {
    ok = true;
    switch (a.type) {
        case AttrType::U64: return a.u64;
        case AttrType::I64: return static_cast<std::uint64_t>(a.i64);
        case AttrType::F64: {
            std::uint64_t bits = 0;
            std::memcpy(&bits, &a.f64, sizeof(bits));
            return bits;
        }
        case AttrType::Bool: return a.boolean ? 1u : 0u;
        case AttrType::String: {
            const std::uint32_t id = str.idOf(a.text);
            if (id == UINT32_MAX) {
                ok = false;
                err = "string attribute value not interned";
                return 0;
            }
            return id;
        }
        case AttrType::Tensor: return a.tensor_id;
        default:
            ok = false;
            err = "attribute is not scalar";
            return 0;
    }
}

bool isScalarAttr(AttrType t) {
    return t == AttrType::U64 || t == AttrType::I64 ||
           t == AttrType::F64 || t == AttrType::Bool ||
           t == AttrType::String || t == AttrType::Tensor;
}

bool isArrayAttr(AttrType t) {
    return t == AttrType::U64Array || t == AttrType::I64Array ||
           t == AttrType::F64Array || t == AttrType::U32Array;
}

} // namespace

void collectGraphStringsV3(const EmitterGraph& graph,
                           const std::vector<V3GraphNodeExtra>& extras,
                           StringInterner& interner,
                           Diagnostics& diagnostics) {
    (void)diagnostics;
    for (const EmitterNode& n : graph.nodes) {
        if (!n.name.empty()) interner.add(n.name);
        for (const EmitterAttr& a : n.attrs) {
            if (!a.key.empty()) interner.add(a.key);
            if (a.type == AttrType::String) interner.add(a.text);
        }
    }
    for (const V3GraphNodeExtra& e : extras) {
        if (!e.tensor_name.empty()) interner.add(e.tensor_name);
    }
}

bool serializeGraphV3(const EmitterGraph& graph,
                      const StringInterner& interner,
                      const std::vector<PlacedV3Tensor>* placed_tensors,
                      const std::vector<V3GraphNodeExtra>& extras,
                      const V3GraphSerializeAux& aux,
                      Diagnostics& diagnostics,
                      GraphV3Serialization& out) {
    out = GraphV3Serialization();
    if (!interner.finalized()) {
        diagnostics.error("internal",
                          "string interner must be finalized before graph serialization",
                          48);
        return false;
    }
    const std::size_t ncount = graph.nodes.size();
    if (ncount == 0) {
        diagnostics.error("bad_graph", "graph has no nodes", 49);
        return false;
    }
    if (ncount > 0x1000000u) {
        diagnostics.error("limit_exceeded", "graph node count exceeds 2^24", 49);
        return false;
    }
    if (graph.edges.size() > 0x4000000u) {
        diagnostics.error("limit_exceeded", "graph edge count exceeds 2^26", 50);
        return false;
    }
    if (extras.size() > ncount) {
        diagnostics.error("bad_graph",
                          "graph node extras exceed node count", 49);
        return false;
    }
    if (aux.has_op_registry) {
        if (aux.op_count == 0 || aux.op_registry_crc32c == 0) {
            diagnostics.error("bad_graph",
                              "op registry auxiliary metadata incomplete", 53);
            return false;
        }
    } else if (aux.op_count != 0 || aux.op_registry_crc32c != 0) {
        diagnostics.error("bad_graph",
                          "op registry summaries present without section", 48);
        return false;
    }
    if (aux.has_subgraphs) {
        if (aux.subgraph_count == 0 || aux.subgraph_crc32c == 0) {
            diagnostics.error("bad_graph",
                              "subgraph auxiliary metadata incomplete", 54);
            return false;
        }
        for (std::size_t i = 1; i < aux.valid_subgraph_ids.size(); ++i) {
            if (aux.valid_subgraph_ids[i] <= aux.valid_subgraph_ids[i - 1]) {
                diagnostics.error("bad_graph",
                                  "auxiliary subgraph IDs not sorted/unique", 54);
                return false;
            }
        }
    } else if (aux.subgraph_count != 0 || aux.subgraph_crc32c != 0) {
        diagnostics.error("bad_graph",
                          "subgraph summaries present without section", 48);
        return false;
    }

    std::set<std::string> tensor_names;
    if (placed_tensors != nullptr) {
        for (const PlacedV3Tensor& t : *placed_tensors) tensor_names.insert(t.name);
    }
    std::unordered_map<std::string, std::uint32_t> tensor_by_name;
    if (placed_tensors != nullptr) {
        for (const PlacedV3Tensor& t : *placed_tensors) {
            tensor_by_name.emplace(t.name, t.tensor_id);
        }
    }

    // Validate node names, op IDs and extras.
    std::set<std::string> names;
    std::vector<V3GraphNodeExtra> norm_extras(ncount);
    for (std::size_t i = 0; i < ncount; ++i) {
        const EmitterNode& n = graph.nodes[i];
        if (n.name.empty()) {
            diagnostics.error("bad_graph", "node name must be non-empty", 49);
            return false;
        }
        if (!names.insert(n.name).second) {
            diagnostics.error("bad_graph",
                              "duplicate node name '" + n.name + "'", 49);
            return false;
        }
        if (tensor_names.find(n.name) != tensor_names.end()) {
            diagnostics.error("bad_graph",
                              "node name '" + n.name +
                              "' collides with a tensor name", 49);
            return false;
        }
        const std::uint16_t code = static_cast<std::uint16_t>(n.op);
        if (code < 1 || code > 23) {
            diagnostics.error("bad_graph",
                              "node '" + n.name + "' has invalid built-in op ID " +
                                  std::to_string(code),
                              49);
            return false;
        }
        if (n.attrs.size() > 0x10000u) {
            diagnostics.error("limit_exceeded",
                              "node '" + n.name + "' attribute count exceeds 2^16",
                              51);
            return false;
        }
        V3GraphNodeExtra ex;
        if (i < extras.size()) ex = extras[i];
        if ((ex.flags & ~0x001Fu) != 0) {
            diagnostics.error("bad_graph",
                              "node '" + n.name + "' extra flags contain reserved bits",
                              49);
            return false;
        }
        if (code == 3) ex.flags = static_cast<std::uint16_t>(ex.flags | 1u);
        const bool tensor_bound_op = code == 1 || code == 2 || code == 3;
        std::uint32_t resolved_tensor = ex.tensor_id;
        if (!ex.tensor_name.empty()) {
            const std::uint32_t nm_id = interner.idOf(ex.tensor_name);
            if (nm_id == UINT32_MAX) {
                diagnostics.error("bad_graph",
                                  "extra tensor name not interned: '" +
                                  ex.tensor_name + "'", 49);
                return false;
            }
            if (placed_tensors == nullptr) {
                diagnostics.error("bad_graph",
                                  "extra tensor name requires tensor directory", 49);
                return false;
            }
            auto it = tensor_by_name.find(ex.tensor_name);
            if (it == tensor_by_name.end()) {
                diagnostics.error("bad_graph",
                                  "node '" + n.name + "' references unknown tensor '" +
                                  ex.tensor_name + "'", 49);
                return false;
            }
            if (resolved_tensor != UINT32_MAX &&
                resolved_tensor != it->second) {
                diagnostics.error("bad_graph",
                                  "node '" + n.name +
                                  "' tensor_id/name disagree", 49);
                return false;
            }
            resolved_tensor = it->second;
        }
        if (resolved_tensor != UINT32_MAX) {
            if (!tensor_bound_op) {
                diagnostics.error("bad_graph",
                                  "node '" + n.name +
                                  "' tensor_ref is only valid on CONST/INPUT/OUTPUT",
                                  49);
                return false;
            }
            if (placed_tensors == nullptr ||
                resolved_tensor >= placed_tensors->size()) {
                diagnostics.error("bad_graph",
                                  "node '" + n.name +
                                  "' tensor_ref out of range", 49);
                return false;
            }
        }
        ex.tensor_id = resolved_tensor;

        if (ex.subgraph_id != UINT32_MAX) {
            if (!aux.has_subgraphs) {
                diagnostics.error("bad_graph",
                                  "node '" + n.name +
                                  "' references subgraph without section 54", 49);
                return false;
            }
            bool found = false;
            if (!aux.valid_subgraph_ids.empty()) {
                found = std::binary_search(aux.valid_subgraph_ids.begin(),
                                           aux.valid_subgraph_ids.end(),
                                           ex.subgraph_id);
            } else {
                found = ex.subgraph_id < aux.subgraph_count;
            }
            if (!found) {
                diagnostics.error("bad_graph",
                                  "node '" + n.name +
                                  "' references unknown subgraph ID", 49);
                return false;
            }
        }
        if (ex.kernel_hint_index != UINT32_MAX) {
            if (!aux.has_kernel_hints ||
                ex.kernel_hint_index >= aux.kernel_hint_count) {
                diagnostics.error("bad_graph",
                                  "node '" + n.name +
                                  "' kernel_hint_index out of range", 49);
                return false;
            }
        }
        norm_extras[i] = ex;

        for (const EmitterAttr& a : n.attrs) {
            if (!isScalarAttr(a.type) && !isArrayAttr(a.type)) {
                diagnostics.error("bad_attr",
                                  "node '" + n.name + "' has unknown attribute type", 51);
                return false;
            }
            if (a.type == AttrType::Tensor) {
                if (a.tensor_id == UINT32_MAX ||
                    placed_tensors == nullptr ||
                    a.tensor_id >= placed_tensors->size()) {
                    diagnostics.error("bad_attr",
                                      "node '" + n.name +
                                      "' tensor attribute ID out of range", 51);
                    return false;
                }
            }
        }
    }

    for (const EmitterEdge& e : graph.edges) {
        if (e.src_node >= ncount || e.dst_node >= ncount) {
            diagnostics.error("bad_graph", "edge endpoint out of range", 50);
            return false;
        }
        if (e.src_node == e.dst_node) {
            diagnostics.error("bad_graph", "self edge on node index " +
                              std::to_string(e.src_node), 50);
            return false;
        }
    }

    // Deterministic topological order: Kahn with bytewise name priority.
    std::vector<std::vector<std::size_t>> succ(ncount);
    std::vector<std::size_t> indeg(ncount, 0);
    for (const EmitterEdge& e : graph.edges) {
        succ[e.src_node].push_back(e.dst_node);
        ++indeg[e.dst_node];
    }
    struct ReadyCmp {
        const std::vector<EmitterNode>* nodes;
        bool operator()(std::size_t a, std::size_t b) const {
            return bytesLess((*nodes)[b].name, (*nodes)[a].name);
        }
    };
    ReadyCmp cmp{&graph.nodes};
    std::priority_queue<std::size_t, std::vector<std::size_t>, ReadyCmp> ready(cmp);
    for (std::size_t i = 0; i < ncount; ++i) {
        if (indeg[i] == 0) ready.push(i);
    }
    std::vector<std::size_t> topo;
    topo.reserve(ncount);
    while (!ready.empty()) {
        const std::size_t u = ready.top();
        ready.pop();
        topo.push_back(u);
        for (std::size_t v : succ[u]) {
            if (--indeg[v] == 0) ready.push(v);
        }
    }
    if (topo.size() != ncount) {
        diagnostics.error("bad_graph", "graph contains a cycle", 50);
        return false;
    }
    std::vector<std::uint32_t> new_index(ncount, 0);
    std::vector<std::uint32_t> original_of_topo(ncount, 0);
    for (std::size_t i = 0; i < ncount; ++i) {
        new_index[topo[i]] = static_cast<std::uint32_t>(i);
        original_of_topo[i] = static_cast<std::uint32_t>(topo[i]);
    }

    // Derive output counts from explicit values/outgoing slots.
    std::vector<std::uint32_t> derived_out(ncount, 0);
    for (const EmitterEdge& e : graph.edges) {
        const std::uint32_t slot = static_cast<std::uint32_t>(e.src_slot) + 1u;
        if (slot > derived_out[e.src_node]) derived_out[e.src_node] = slot;
    }
    std::vector<std::uint32_t> out_count(ncount, 0);
    for (std::size_t i = 0; i < ncount; ++i) {
        const EmitterNode& n = graph.nodes[i];
        if (n.op == OpCode::OUTPUT) {
            out_count[i] = 0;
            if (derived_out[i] != 0) {
                diagnostics.error("bad_graph",
                                  "OUTPUT node '" + n.name +
                                  "' must not produce outputs", 50);
                return false;
            }
        } else if (n.output_count > 0) {
            out_count[i] = n.output_count;
            if (derived_out[i] > out_count[i]) {
                diagnostics.error("bad_graph",
                                  "node '" + n.name +
                                  "' output_count too small for outgoing edges", 49);
                return false;
            }
        } else {
            out_count[i] = derived_out[i] > 0 ? derived_out[i] : 1u;
        }
        if (out_count[i] > 0xFFFFu) {
            diagnostics.error("limit_exceeded",
                              "node '" + n.name + "' output count too large", 49);
            return false;
        }
    }

    struct NewEdge {
        std::size_t src;
        std::size_t dst;
        std::uint16_t src_slot;
        std::uint16_t dst_slot;
    };
    std::vector<NewEdge> edges;
    edges.reserve(graph.edges.size());
    for (const EmitterEdge& e : graph.edges) {
        const std::size_t src = new_index[e.src_node];
        const std::size_t dst = new_index[e.dst_node];
        if (src >= dst) {
            diagnostics.error("bad_graph",
                              "edge is not forward in topological order", 50);
            return false;
        }
        if (static_cast<std::uint32_t>(e.src_slot) >= out_count[e.src_node]) {
            diagnostics.error("bad_graph",
                              "edge src_slot out of range for producer node", 50);
            return false;
        }
        NewEdge ne;
        ne.src = src;
        ne.dst = dst;
        ne.src_slot = e.src_slot;
        ne.dst_slot = e.dst_slot;
        edges.push_back(ne);
    }
    std::sort(edges.begin(), edges.end(), [](const NewEdge& a, const NewEdge& b) {
        if (a.dst != b.dst) return a.dst < b.dst;
        if (a.dst_slot != b.dst_slot) return a.dst_slot < b.dst_slot;
        if (a.src != b.src) return a.src < b.src;
        return a.src_slot < b.src_slot;
    });
    std::vector<std::uint32_t> in_edge_off(ncount, 0);
    std::vector<std::uint32_t> in_edge_count(ncount, 0);
    for (std::size_t i = 0; i < edges.size(); ++i) {
        if (i > 0 && edges[i].dst == edges[i - 1].dst &&
            edges[i].dst_slot == edges[i - 1].dst_slot) {
            diagnostics.error("bad_graph",
                              "duplicate edge for (dst_node, dst_slot)", 50);
            return false;
        }
        if (in_edge_count[edges[i].dst] == 0) {
            in_edge_off[edges[i].dst] = static_cast<std::uint32_t>(i);
        }
        ++in_edge_count[edges[i].dst];
    }
    for (std::size_t i = 0; i < ncount; ++i) {
        if (in_edge_count[i] == 0) in_edge_off[i] = 0;
    }

    // Attributes and attribute data (v2 layouts).
    std::vector<std::uint8_t> attr_data;
    std::vector<std::uint8_t> attrs_payload;
    std::vector<std::uint32_t> attr_off(ncount, 0);
    std::vector<std::uint32_t> attr_count(ncount, 0);
    std::uint32_t total_attrs = 0;
    std::uint32_t input_count = 0;
    std::uint32_t output_count = 0;
    bool dynamic_shapes = false;

    for (std::size_t topo_i = 0; topo_i < ncount; ++topo_i) {
        const std::size_t old_i = topo[topo_i];
        const EmitterNode& n = graph.nodes[old_i];
        const V3GraphNodeExtra& ex = norm_extras[old_i];
        if (n.op == OpCode::INPUT) ++input_count;
        if (n.op == OpCode::OUTPUT) ++output_count;
        if ((ex.flags & (1u << 2)) != 0) dynamic_shapes = true;

        std::vector<const EmitterAttr*> attrs;
        attrs.reserve(n.attrs.size());
        for (const EmitterAttr& a : n.attrs) attrs.push_back(&a);
        std::sort(attrs.begin(), attrs.end(),
                  [](const EmitterAttr* a, const EmitterAttr* b) {
                      return bytesLess(a->key, b->key);
                  });
        for (std::size_t k = 1; k < attrs.size(); ++k) {
            if (attrs[k]->key == attrs[k - 1]->key) {
                diagnostics.error("bad_attr",
                                  "duplicate attribute key '" + attrs[k]->key +
                                      "' on node '" + n.name + "'", 51);
                return false;
            }
        }
        attr_off[topo_i] = total_attrs;
        attr_count[topo_i] = static_cast<std::uint32_t>(attrs.size());
        total_attrs += static_cast<std::uint32_t>(attrs.size());
        if (total_attrs > 0x1000000u) {
            diagnostics.error("limit_exceeded",
                              "total attribute count too high", 51);
            return false;
        }

        for (const EmitterAttr* a : attrs) {
            if (a->key.empty()) {
                diagnostics.error("bad_attr", "empty attribute key", 51);
                return false;
            }
            const std::uint32_t key_id = interner.idOf(a->key);
            if (key_id == UINT32_MAX) {
                diagnostics.error("bad_attr",
                                  "attribute key not interned: '" + a->key + "'", 51);
                return false;
            }
            std::uint64_t a_bits = 0;
            std::uint64_t b_bits = 0;
            if (isScalarAttr(a->type)) {
                bool ok = false;
                std::string err;
                a_bits = attrScalarBits(*a, interner, ok, err);
                if (!ok) {
                    diagnostics.error("bad_attr",
                                      "node '" + n.name + "' attr '" + a->key +
                                          "': " + err, 51);
                    return false;
                }
            } else {
                std::uint64_t count = 0;
                switch (a->type) {
                    case AttrType::U64Array: count = a->u64s.size(); break;
                    case AttrType::I64Array: count = a->i64s.size(); break;
                    case AttrType::F64Array: count = a->f64s.size(); break;
                    case AttrType::U32Array: count = a->u32s.size(); break;
                    default: count = 0; break;
                }
                if (count == 0) {
                    diagnostics.error("bad_attr",
                                      "node '" + n.name + "' attr '" + a->key +
                                      "': zero-length array attribute is invalid",
                                      51);
                    return false;
                }
                if (count > 0x1000000u) {
                    diagnostics.error("limit_exceeded",
                                      "node '" + n.name + "' attr '" + a->key +
                                      "': array exceeds 2^24 elements", 51);
                    return false;
                }
                const std::uint64_t alignment =
                    (a->type == AttrType::U32Array) ? 4u : 8u;
                detail::padTo(attr_data, alignment);
                a_bits = attr_data.size();
                b_bits = count;
                switch (a->type) {
                    case AttrType::U64Array:
                        for (std::uint64_t v : a->u64s) detail::appendU64(attr_data, v);
                        break;
                    case AttrType::I64Array:
                        for (std::int64_t v : a->i64s) {
                            detail::appendU64(attr_data,
                                              static_cast<std::uint64_t>(v));
                        }
                        break;
                    case AttrType::F64Array:
                        for (double v : a->f64s) {
                            std::uint64_t bits = 0;
                            std::memcpy(&bits, &v, sizeof(bits));
                            detail::appendU64(attr_data, bits);
                        }
                        break;
                    case AttrType::U32Array:
                        for (std::uint32_t v : a->u32s) detail::appendU32(attr_data, v);
                        break;
                    default: break;
                }
            }
            detail::appendU32(attrs_payload, key_id);
            attrs_payload.push_back(static_cast<std::uint8_t>(a->type));
            attrs_payload.push_back(0);
            detail::appendU16(attrs_payload, 0);
            detail::appendU64(attrs_payload, a_bits);
            detail::appendU64(attrs_payload, b_bits);
            detail::appendU64(attrs_payload, 0);
        }
    }
    if (attr_data.size() > 0xFFFFFFFFull) {
        diagnostics.error("limit_exceeded", "attribute data exceeds u32 size", 52);
        return false;
    }
    if (input_count == 0 || output_count == 0) {
        diagnostics.error("bad_graph",
                          "graph must contain at least one INPUT and one OUTPUT node",
                          48);
        return false;
    }

    // GraphMetaV3 (64 bytes).
    std::uint16_t meta_flags = 1u << 0; // TOPOLOGICALLY_SORTED
    if (dynamic_shapes) meta_flags |= 1u << 1;
    if (aux.has_op_registry) meta_flags |= 1u << 2;
    if (aux.has_subgraphs) meta_flags |= 1u << 3;
    // bit4 HAS_SECTION_REFS is only set by callers that emit refs; the graph
    // serializer itself does not create SectionRefRec rows.
    std::vector<std::uint8_t>& meta = out.meta_payload;
    meta.reserve(64);
    meta.insert(meta.end(), {'Q', 'G', 'R', 'F'});
    detail::appendU16(meta, 2);
    detail::appendU16(meta, meta_flags);
    detail::appendU32(meta, static_cast<std::uint32_t>(ncount));
    detail::appendU32(meta, static_cast<std::uint32_t>(edges.size()));
    detail::appendU32(meta, total_attrs);
    detail::appendU32(meta, static_cast<std::uint32_t>(attr_data.size()));
    detail::appendU32(meta, input_count);
    detail::appendU32(meta, output_count);
    detail::appendU32(meta, aux.has_op_registry ? aux.op_count : 0);
    detail::appendU32(meta, aux.has_subgraphs ? aux.subgraph_count : 0);
    detail::appendU32(meta, 96);
    detail::appendU16(meta, 0);
    detail::appendU16(meta, 0);
    detail::appendU32(meta, aux.has_op_registry ? aux.op_registry_crc32c : 0);
    detail::appendU32(meta, aux.has_subgraphs ? aux.subgraph_crc32c : 0);
    detail::appendU64(meta, 0);
    if (meta.size() != 64) {
        diagnostics.error("internal", "GraphMetaV3 size mismatch", 48);
        return false;
    }

    // GraphNodeV3 (96 bytes each).
    std::vector<std::uint8_t>& nodes_payload = out.nodes_payload;
    nodes_payload.reserve(ncount * 96u);
    for (std::size_t topo_i = 0; topo_i < ncount; ++topo_i) {
        const std::size_t old_i = topo[topo_i];
        const EmitterNode& n = graph.nodes[old_i];
        const V3GraphNodeExtra& ex = norm_extras[old_i];
        const std::uint32_t name_id = interner.idOf(n.name);
        if (name_id == UINT32_MAX) {
            diagnostics.error("bad_graph",
                              "node name not interned: '" + n.name + "'", 49);
            return false;
        }
        detail::appendU32(nodes_payload, name_id);
        detail::appendU32(nodes_payload,
                          static_cast<std::uint32_t>(static_cast<std::uint16_t>(n.op)));
        detail::appendU16(nodes_payload, ex.flags);
        detail::appendU16(nodes_payload, 0);
        detail::appendU32(nodes_payload, in_edge_off[topo_i]);
        detail::appendU32(nodes_payload, in_edge_count[topo_i]);
        detail::appendU32(nodes_payload, out_count[old_i]);
        detail::appendU32(nodes_payload, attr_off[topo_i]);
        detail::appendU32(nodes_payload, attr_count[topo_i]);
        detail::appendU32(nodes_payload, ex.tensor_id);
        detail::appendU32(nodes_payload, ex.subgraph_id);
        detail::appendU32(nodes_payload, ex.kernel_hint_index);
        detail::appendU32(nodes_payload, 0);
        for (int k = 0; k < 6; ++k) detail::appendU64(nodes_payload, 0);
    }
    if (nodes_payload.size() != ncount * 96u) {
        diagnostics.error("internal", "GraphNodeV3 size mismatch", 49);
        return false;
    }

    // GraphEdges (32 bytes each, v2 layout).
    std::vector<std::uint8_t>& edges_payload = out.edges_payload;
    edges_payload.reserve(edges.size() * 32u);
    for (const NewEdge& e : edges) {
        detail::appendU32(edges_payload, static_cast<std::uint32_t>(e.src));
        detail::appendU16(edges_payload, e.src_slot);
        detail::appendU16(edges_payload, 0);
        detail::appendU32(edges_payload, static_cast<std::uint32_t>(e.dst));
        detail::appendU16(edges_payload, e.dst_slot);
        detail::appendU16(edges_payload, 0);
        detail::appendU32(edges_payload, 0);
        detail::appendU32(edges_payload, 0);
        detail::appendU64(edges_payload, 0);
    }
    if (edges_payload.size() != edges.size() * 32u) {
        diagnostics.error("internal", "GraphEdge size mismatch", 50);
        return false;
    }

    out.attrs_payload = std::move(attrs_payload);
    out.attr_data_payload = std::move(attr_data);
    out.node_count = static_cast<std::uint32_t>(ncount);
    out.edge_count = static_cast<std::uint32_t>(edges.size());
    out.attr_count = total_attrs;
    out.attr_data_size = static_cast<std::uint32_t>(out.attr_data_payload.size());
    out.input_count = input_count;
    out.output_count = output_count;
    out.op_count = aux.has_op_registry ? aux.op_count : 0;
    out.subgraph_count = aux.has_subgraphs ? aux.subgraph_count : 0;
    out.meta_flags = meta_flags;
    out.original_of_topo = std::move(original_of_topo);
    out.topo_index_of_original = std::move(new_index);
    return true;
}

} // namespace backend
} // namespace compiler
} // namespace qwan
