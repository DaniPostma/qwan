#include "graph_serializer.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <map>
#include <queue>
#include <set>
#include <string>
#include <utility>

#include "tensor_placer.hpp"

namespace qwan {
namespace compiler {
namespace backend {

const char* opName(OpCode op) {
    switch (op) {
        case OpCode::NONE: return "NONE";
        case OpCode::INPUT: return "INPUT";
        case OpCode::OUTPUT: return "OUTPUT";
        case OpCode::CONST: return "CONST";
        case OpCode::MATMUL: return "MATMUL";
        case OpCode::LINEAR: return "LINEAR";
        case OpCode::EMBEDDING: return "EMBEDDING";
        case OpCode::LAYERNORM: return "LAYERNORM";
        case OpCode::RMSNORM: return "RMSNORM";
        case OpCode::RELU: return "RELU";
        case OpCode::GELU: return "GELU";
        case OpCode::SILU: return "SILU";
        case OpCode::SOFTMAX: return "SOFTMAX";
        case OpCode::ATTENTION: return "ATTENTION";
        case OpCode::CROSS_ENTROPY: return "CROSS_ENTROPY";
        case OpCode::MSE: return "MSE";
        case OpCode::ADD: return "ADD";
        case OpCode::MUL: return "MUL";
        case OpCode::RESHAPE: return "RESHAPE";
        case OpCode::TRANSPOSE: return "TRANSPOSE";
        case OpCode::CONCAT: return "CONCAT";
        case OpCode::CAST: return "CAST";
        case OpCode::QUANTIZE: return "QUANTIZE";
        case OpCode::DEQUANTIZE: return "DEQUANTIZE";
    }
    return "UNKNOWN";
}

bool opCodeFromName(const std::string& name, OpCode& out) {
    static const OpCode codes[] = {
        OpCode::NONE,        OpCode::INPUT,     OpCode::OUTPUT,
        OpCode::CONST,       OpCode::MATMUL,    OpCode::LINEAR,
        OpCode::EMBEDDING,   OpCode::LAYERNORM, OpCode::RMSNORM,
        OpCode::RELU,        OpCode::GELU,      OpCode::SILU,
        OpCode::SOFTMAX,     OpCode::ATTENTION, OpCode::CROSS_ENTROPY,
        OpCode::MSE,         OpCode::ADD,       OpCode::MUL,
        OpCode::RESHAPE,     OpCode::TRANSPOSE, OpCode::CONCAT,
        OpCode::CAST,        OpCode::QUANTIZE,  OpCode::DEQUANTIZE,
    };
    for (OpCode c : codes) {
        if (name == opName(c)) {
            out = c;
            return true;
        }
    }
    return false;
}

bool isValidOpCode(std::uint16_t code) { return code >= 1 && code <= 23; }

void collectGraphStrings(const EmitterGraph& graph, StringInterner& interner,
                         Diagnostics& diagnostics) {
    (void)diagnostics;
    for (const EmitterNode& n : graph.nodes) {
        if (!n.name.empty()) interner.add(n.name);
        for (const EmitterAttr& a : n.attrs) {
            if (!a.key.empty()) interner.add(a.key);
            if (a.type == AttrType::String) interner.add(a.text);
        }
    }
}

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

} // namespace

bool serializeGraph(const EmitterGraph& graph, const StringInterner& interner,
                    Diagnostics& diagnostics, GraphSerialization& out) {
    out = GraphSerialization();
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

    // Validate node names and op codes.
    std::set<std::string> names;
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
        const std::uint16_t code = static_cast<std::uint16_t>(n.op);
        if (!isValidOpCode(code)) {
            diagnostics.error("bad_graph",
                              "node '" + n.name + "' has invalid op code " +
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
    }

    // Validate edges against original node indices.
    for (const EmitterEdge& e : graph.edges) {
        if (e.src_node >= ncount || e.dst_node >= ncount) {
            diagnostics.error("bad_graph", "edge endpoint out of range", 50);
            return false;
        }
    }

    // Deterministic topological order: Kahn with node-name priority among
    // ready nodes. This yields "topologically sorted, then name" ordering for
    // independent nodes (qbin v2 section 23).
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
    std::vector<std::size_t> new_index(ncount, 0);
    for (std::size_t i = 0; i < ncount; ++i) new_index[topo[i]] = i;

    // Output counts.
    std::vector<std::uint32_t> out_count(ncount, 0);
    for (std::size_t i = 0; i < ncount; ++i) {
        const EmitterNode& n = graph.nodes[i];
        if (n.op == OpCode::OUTPUT) {
            out_count[i] = 0;
        } else if (n.output_count > 0) {
            out_count[i] = n.output_count;
        } else {
            out_count[i] = 1;
        }
        if (out_count[i] > 0xFFFFu) {
            diagnostics.error("limit_exceeded",
                              "node '" + n.name + "' output count too large", 49);
            return false;
        }
    }

    // Sort edges by (dst_node, dst_slot) after remapping to topo indices.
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
    // Unique (dst, dst_slot).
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
        if (in_edge_count[i] == 0) in_edge_off[i] = static_cast<std::uint32_t>(0);
    }

    // Build attr records and attr data blob (section 52).
    std::vector<std::uint8_t> attr_data;
    std::vector<std::uint8_t> attrs_payload;
    std::vector<std::uint32_t> attr_off(ncount, 0);
    std::vector<std::uint32_t> attr_count(ncount, 0);
    std::uint32_t total_attrs = 0;
    std::uint32_t input_count = 0;
    std::uint32_t output_count = 0;

    for (std::size_t topo_i = 0; topo_i < ncount; ++topo_i) {
        const std::size_t old_i = topo[topo_i];
        const EmitterNode& n = graph.nodes[old_i];
        if (n.op == OpCode::INPUT) ++input_count;
        if (n.op == OpCode::OUTPUT) ++output_count;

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
                                      "' on node '" + n.name + "'",
                                  51);
                return false;
            }
        }
        if (attrs.size() > 0x10000u) {
            diagnostics.error("limit_exceeded",
                              "node '" + n.name + "' attribute count exceeds 2^16",
                              51);
            return false;
        }
        attr_off[topo_i] = total_attrs;
        attr_count[topo_i] = static_cast<std::uint32_t>(attrs.size());
        total_attrs += static_cast<std::uint32_t>(attrs.size());
        if (total_attrs > 0x1000000u) {
            diagnostics.error("limit_exceeded", "total attribute count too high", 51);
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
            if (a->type == AttrType::U64 || a->type == AttrType::I64 ||
                a->type == AttrType::F64 || a->type == AttrType::Bool ||
                a->type == AttrType::String || a->type == AttrType::Tensor) {
                bool ok = false;
                std::string err;
                a_bits = attrScalarBits(*a, interner, ok, err);
                if (!ok) {
                    diagnostics.error("bad_attr",
                                      "node '" + n.name + "' attr '" + a->key +
                                          "': " + err,
                                      51);
                    return false;
                }
                b_bits = 0;
            } else {
                const std::uint64_t count = [&]() -> std::uint64_t {
                    switch (a->type) {
                        case AttrType::U64Array: return a->u64s.size();
                        case AttrType::I64Array: return a->i64s.size();
                        case AttrType::F64Array: return a->f64s.size();
                        case AttrType::U32Array: return a->u32s.size();
                        default: return 0;
                    }
                }();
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
                                          "': array exceeds 2^24 elements",
                                      51);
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
                    default:
                        break;
                }
            }
            detail::appendU32(attrs_payload, key_id);
            attrs_payload.push_back(static_cast<std::uint8_t>(a->type));
            attrs_payload.push_back(0); // flags
            detail::appendU16(attrs_payload, 0); // reserved
            detail::appendU64(attrs_payload, a_bits);
            detail::appendU64(attrs_payload, b_bits);
            detail::appendU64(attrs_payload, 0); // reserved c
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

    // GraphMeta (32 bytes).
    std::vector<std::uint8_t>& meta = out.meta_payload;
    meta.insert(meta.end(), {'Q', 'G', 'R', 'F'});
    detail::appendU16(meta, 1);   // version
    detail::appendU16(meta, 1);   // flags: TOPOLOGICALLY_SORTED
    detail::appendU32(meta, static_cast<std::uint32_t>(ncount));
    detail::appendU32(meta, static_cast<std::uint32_t>(edges.size()));
    detail::appendU32(meta, total_attrs);
    detail::appendU32(meta, static_cast<std::uint32_t>(attr_data.size()));
    detail::appendU32(meta, input_count);
    detail::appendU32(meta, output_count);

    // Nodes (64 bytes each).
    std::vector<std::uint8_t>& nodes_payload = out.nodes_payload;
    nodes_payload.reserve(ncount * 64u);
    for (std::size_t topo_i = 0; topo_i < ncount; ++topo_i) {
        const EmitterNode& n = graph.nodes[topo[topo_i]];
        const std::uint32_t name_id = interner.idOf(n.name);
        if (name_id == UINT32_MAX) {
            diagnostics.error("bad_graph",
                              "node name not interned: '" + n.name + "'", 49);
            return false;
        }
        detail::appendU32(nodes_payload, name_id);
        detail::appendU16(nodes_payload, static_cast<std::uint16_t>(n.op));
        detail::appendU16(nodes_payload, 0); // flags
        detail::appendU32(nodes_payload, in_edge_off[topo_i]);
        detail::appendU32(nodes_payload, in_edge_count[topo_i]);
        detail::appendU32(nodes_payload, out_count[topo[topo_i]]);
        detail::appendU32(nodes_payload, attr_off[topo_i]);
        detail::appendU32(nodes_payload, attr_count[topo_i]);
        detail::appendU32(nodes_payload, 0); // reserved0
        detail::appendU64(nodes_payload, 0); // reserved1
        detail::appendU64(nodes_payload, 0); // reserved2
        detail::appendU64(nodes_payload, 0); // reserved3
        detail::appendU64(nodes_payload, 0); // reserved4
    }

    // Edges (32 bytes each).
    std::vector<std::uint8_t>& edges_payload = out.edges_payload;
    edges_payload.reserve(edges.size() * 32u);
    for (const NewEdge& e : edges) {
        detail::appendU32(edges_payload, static_cast<std::uint32_t>(e.src));
        detail::appendU16(edges_payload, e.src_slot);
        detail::appendU16(edges_payload, 0); // flags
        detail::appendU32(edges_payload, static_cast<std::uint32_t>(e.dst));
        detail::appendU16(edges_payload, e.dst_slot);
        detail::appendU16(edges_payload, 0); // reserved0
        detail::appendU32(edges_payload, 0); // reserved1
        detail::appendU32(edges_payload, 0); // reserved2
        detail::appendU64(edges_payload, 0); // reserved3
    }

    out.attrs_payload = std::move(attrs_payload);
    out.attr_data_payload = std::move(attr_data);
    out.node_count = static_cast<std::uint32_t>(ncount);
    out.edge_count = static_cast<std::uint32_t>(edges.size());
    out.attr_count = total_attrs;
    out.input_count = input_count;
    out.output_count = output_count;
    return true;
}

} // namespace backend
} // namespace compiler
} // namespace qwan
