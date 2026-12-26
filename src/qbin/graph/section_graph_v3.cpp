#include "section_graph_v3.hpp"

#include <algorithm>
#include <limits>
#include <queue>
#include <set>
#include <tuple>
#include <unordered_map>
#include <utility>

namespace qbin {
namespace graph {
namespace v3 {

namespace {

bool fail(std::string* error, const std::string& message) {
  if (error != nullptr) *error = message;
  return false;
}

uint64_t align8(uint64_t v) { return (v + 7u) & ~uint64_t{7}; }

void write_u16_le(uint8_t* p, uint16_t v) {
  p[0] = static_cast<uint8_t>(v & 0xFFu);
  p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
}

void write_u32_le(uint8_t* p, uint32_t v) {
  for (unsigned i = 0; i < 4; ++i) {
    p[i] = static_cast<uint8_t>((v >> (8u * i)) & 0xFFu);
  }
}

void write_u64_le(uint8_t* p, uint64_t v) {
  for (unsigned i = 0; i < 8; ++i) {
    p[i] = static_cast<uint8_t>((v >> (8u * i)) & 0xFFu);
  }
}

uint16_t read_u16_le(const uint8_t* p) {
  return static_cast<uint16_t>(p[0]) |
         static_cast<uint16_t>(static_cast<uint16_t>(p[1]) << 8);
}

uint32_t read_u32_le(const uint8_t* p) {
  uint32_t v = 0;
  for (unsigned i = 0; i < 4; ++i) {
    v |= static_cast<uint32_t>(p[i]) << (8u * i);
  }
  return v;
}

uint64_t read_u64_le(const uint8_t* p) {
  uint64_t v = 0;
  for (unsigned i = 0; i < 8; ++i) {
    v |= static_cast<uint64_t>(p[i]) << (8u * i);
  }
  return v;
}

bool bytes_zero(const uint8_t* p, size_t n) {
  for (size_t i = 0; i < n; ++i) {
    if (p[i] != 0) return false;
  }
  return true;
}

bool valid_relation(uint16_t r) {
  return r >= kRelationContains && r <= kRelationIntegrityFor;
}

bool valid_ref_kind(uint16_t k) {
  return k >= kRefKindTensor && k <= kRefKindIndex;
}

bool check_cycle(const SectionGraph& graph, std::string* error) {
  const size_t n = graph.nodes.size();
  std::unordered_map<uint32_t, size_t> idx;
  idx.reserve(n * 2 + 1);
  for (size_t i = 0; i < n; ++i) {
    idx[graph.nodes[i].section_id] = i;
  }
  std::vector<uint32_t> pending(n, 0);
  std::vector<std::vector<size_t>> dependents(n);
  for (const SectionGraphEdge& e : graph.edges) {
    auto si = idx.find(e.src_section);
    if (si == idx.end()) continue;
    auto di = idx.find(e.dst_section);
    if (di == idx.end()) continue;  // absent OPTIONAL dependency
    ++pending[si->second];
    dependents[di->second].push_back(si->second);
  }
  std::priority_queue<uint32_t, std::vector<uint32_t>, std::greater<uint32_t>>
      ready;
  for (size_t i = 0; i < n; ++i) {
    if (pending[i] == 0) ready.push(graph.nodes[i].section_id);
  }
  size_t placed = 0;
  while (!ready.empty()) {
    const uint32_t id = ready.top();
    ready.pop();
    ++placed;
    const size_t i = idx[id];
    for (size_t dep : dependents[i]) {
      if (pending[dep] > 0 && --pending[dep] == 0) {
        ready.push(graph.nodes[dep].section_id);
      }
    }
  }
  if (placed != n) return fail(error, "SectionGraph contains a cycle");
  return true;
}

void fill_header(uint8_t* p, const SectionGraph& graph, uint64_t edges_off,
                 uint64_t refs_off) {
  write_u32_le(p + 0, kSectionGraphMagic);
  write_u16_le(p + 4, 1);
  write_u16_le(p + 6, graph.flags);
  write_u32_le(p + 8, static_cast<uint32_t>(graph.nodes.size()));
  write_u32_le(p + 12, static_cast<uint32_t>(graph.edges.size()));
  write_u32_le(p + 16, static_cast<uint32_t>(graph.refs.size()));
  write_u32_le(p + 20, 0);
  write_u64_le(p + 24, kSectionGraphHeaderSize);
  write_u64_le(p + 32, edges_off);
  write_u64_le(p + 40, refs_off);
}

}  // namespace

const char* section_relation_name(uint16_t relation) {
  switch (relation) {
    case kRelationContains: return "CONTAINS";
    case kRelationReferences: return "REFERENCES";
    case kRelationPatches: return "PATCHES";
    case kRelationDerivedFrom: return "DERIVED_FROM";
    case kRelationIndexFor: return "INDEX_FOR";
    case kRelationAdapterFor: return "ADAPTER_FOR";
    case kRelationCacheFor: return "CACHE_FOR";
    case kRelationCheckpointFor: return "CHECKPOINT_FOR";
    case kRelationStreamFrom: return "STREAM_FROM";
    case kRelationKernelFor: return "KERNEL_FOR";
    case kRelationIntegrityFor: return "INTEGRITY_FOR";
    default: return "INVALID";
  }
}

const char* section_ref_kind_name(uint16_t kind) {
  switch (kind) {
    case kRefKindTensor: return "tensor";
    case kRefKindGraphNode: return "graph_node";
    case kRefKindAdapter: return "adapter";
    case kRefKindCache: return "cache";
    case kRefKindTraining: return "training";
    case kRefKindKernel: return "kernel";
    case kRefKindModelConfig: return "model_config";
    case kRefKindTokenizer: return "tokenizer";
    case kRefKindIndex: return "index";
    default: return "invalid";
  }
}

bool section_graph_validate(const SectionGraph& graph,
                            const std::vector<uint32_t>* optional_directory_ids,
                            std::string* error) {
  if ((graph.flags & ~kSectionGraphKnownFlags) != 0) {
    return fail(error, "SectionGraph has reserved header flags set");
  }
  const size_t n = graph.nodes.size();
  if (graph.nodes.size() > std::numeric_limits<uint32_t>::max() ||
      graph.edges.size() > std::numeric_limits<uint32_t>::max() ||
      graph.refs.size() > std::numeric_limits<uint32_t>::max()) {
    return fail(error, "SectionGraph counts exceed uint32");
  }
  std::unordered_map<uint32_t, size_t> node_index;
  node_index.reserve(n * 2 + 1);
  for (size_t i = 0; i < n; ++i) {
    const SectionGraphNode& node = graph.nodes[i];
    if (node.section_id == 0) {
      return fail(error, "SectionGraph node has section_id 0");
    }
    if (i > 0 && graph.nodes[i - 1].section_id >= node.section_id) {
      return fail(error, "SectionGraph nodes must be sorted/unique by section_id");
    }
    if (node.reserved0 != 0) {
      return fail(error, "SectionGraph node reserved0 must be zero");
    }
    node_index.emplace(node.section_id, i);
  }
  if (optional_directory_ids != nullptr) {
    std::vector<uint32_t> dir = *optional_directory_ids;
    std::sort(dir.begin(), dir.end());
    dir.erase(std::unique(dir.begin(), dir.end()), dir.end());
    if (dir.size() != n) {
      return fail(error, "SectionGraph nodes do not cover directory entries");
    }
    for (size_t i = 0; i < n; ++i) {
      if (dir[i] != graph.nodes[i].section_id) {
        return fail(error, "SectionGraph nodes do not match directory IDs");
      }
    }
  }

  uint64_t running = 0;
  for (size_t i = 0; i < n; ++i) {
    const SectionGraphNode& node = graph.nodes[i];
    if (node.dep_off != running) {
      return fail(error, "SectionGraph node edge slices are not contiguous");
    }
    if (node.dep_count > graph.edges.size() - static_cast<size_t>(running)) {
      return fail(error, "SectionGraph node edge slice out of bounds");
    }
    bool have_prev = false;
    uint32_t prev_dst = 0;
    uint16_t prev_rel = 0;
    for (uint32_t k = 0; k < node.dep_count; ++k) {
      const SectionGraphEdge& e =
          graph.edges[static_cast<size_t>(running + k)];
      if (e.src_section != node.section_id) {
        return fail(error, "SectionGraph edge src does not match owning node");
      }
      if (!valid_relation(e.relation)) {
        return fail(error, "SectionGraph edge has reserved relation code");
      }
      if ((e.flags & ~kSectionGraphEdgeKnownFlags) != 0) {
        return fail(error, "SectionGraph edge has reserved flag bits set");
      }
      if (e.src_section == e.dst_section) {
        return fail(error, "SectionGraph self edge is invalid");
      }
      if (node_index.find(e.dst_section) == node_index.end() &&
          (e.flags & kSectionGraphEdgeFlagOptional) == 0) {
        return fail(error, "SectionGraph required edge targets absent section");
      }
      if (have_prev) {
        if (prev_dst > e.dst_section ||
            (prev_dst == e.dst_section && prev_rel >= e.relation)) {
          return fail(error,
                      "SectionGraph outgoing edges not sorted/unique by dst/relation");
        }
      }
      prev_dst = e.dst_section;
      prev_rel = e.relation;
      have_prev = true;
    }
    running += node.dep_count;
  }
  if (running != graph.edges.size()) {
    return fail(error, "SectionGraph node slices do not cover all edges");
  }

  bool have_prev_ref = false;
  SectionGraphRef prev{};
  for (const SectionGraphRef& r : graph.refs) {
    if (!valid_ref_kind(r.kind)) {
      return fail(error, "SectionGraph reference has reserved kind");
    }
    if ((r.flags & ~kSectionGraphRefKnownFlags) != 0) {
      return fail(error, "SectionGraph reference has reserved flag bits set");
    }
    if (node_index.find(r.from_section) == node_index.end()) {
      return fail(error, "SectionGraph reference from_section absent");
    }
    if (node_index.find(r.to_section) == node_index.end() &&
        (r.flags & kSectionGraphRefFlagOptional) == 0) {
      return fail(error, "SectionGraph required reference targets absent section");
    }
    if (have_prev_ref) {
      bool greater = false;
      if (prev.from_section != r.from_section) {
        greater = prev.from_section < r.from_section;
      } else if (prev.to_section != r.to_section) {
        greater = prev.to_section < r.to_section;
      } else if (prev.kind != r.kind) {
        greater = prev.kind < r.kind;
      } else {
        greater = prev.ref_index < r.ref_index;
      }
      if (!greater) {
        return fail(error,
                    "SectionGraph references not strictly sorted/unique");
      }
    }
    prev = r;
    have_prev_ref = true;
  }
  return check_cycle(graph, error);
}

bool encode_section_graph(const SectionGraph& graph, std::vector<uint8_t>& out,
                          std::string* error) {
  if (!section_graph_validate(graph, nullptr, error)) return false;
  const uint64_t n = graph.nodes.size();
  const uint64_t e = graph.edges.size();
  const uint64_t r = graph.refs.size();
  const uint64_t nodes_end = kSectionGraphHeaderSize + n * kSectionGraphNodeSize;
  const uint64_t edges_off = align8(nodes_end);
  const uint64_t edges_end = edges_off + e * kSectionGraphEdgeSize;
  const uint64_t refs_off = align8(edges_end);
  const uint64_t total = refs_off + r * kSectionGraphRefSize;
  if (total > std::numeric_limits<size_t>::max()) {
    return fail(error, "SectionGraph payload too large");
  }
  std::vector<uint8_t> bytes(static_cast<size_t>(total), 0);
  fill_header(bytes.data(), graph, edges_off, refs_off);
  for (size_t i = 0; i < graph.nodes.size(); ++i) {
    const SectionGraphNode& node = graph.nodes[i];
    uint8_t* p = bytes.data() + kSectionGraphHeaderSize +
                 i * kSectionGraphNodeSize;
    write_u32_le(p + 0, node.section_id);
    write_u16_le(p + 4, node.kind);
    write_u16_le(p + 6, node.payload_version);
    write_u32_le(p + 8, node.dep_off);
    write_u32_le(p + 12, node.dep_count);
    write_u64_le(p + 16, 0);
  }
  for (size_t i = 0; i < graph.edges.size(); ++i) {
    const SectionGraphEdge& edge = graph.edges[i];
    uint8_t* p = bytes.data() + edges_off + i * kSectionGraphEdgeSize;
    write_u32_le(p + 0, edge.src_section);
    write_u32_le(p + 4, edge.dst_section);
    write_u16_le(p + 8, edge.relation);
    write_u16_le(p + 10, edge.flags);
    write_u32_le(p + 12, edge.aux);
  }
  for (size_t i = 0; i < graph.refs.size(); ++i) {
    const SectionGraphRef& ref = graph.refs[i];
    uint8_t* p = bytes.data() + refs_off + i * kSectionGraphRefSize;
    write_u32_le(p + 0, ref.from_section);
    write_u32_le(p + 4, ref.to_section);
    write_u16_le(p + 8, ref.kind);
    write_u16_le(p + 10, ref.flags);
    write_u32_le(p + 12, ref.ref_index);
    write_u64_le(p + 16, ref.aux);
  }
  out = std::move(bytes);
  return true;
}

bool encode_section_graph(
    const std::vector<SectionGraphDirectoryEntry>& directory,
    const std::vector<SectionGraphEdge>& edges,
    const std::vector<SectionGraphRef>& refs, std::vector<uint8_t>& out,
    SectionGraph* canonical_out, std::string* error) {
  std::vector<SectionGraphDirectoryEntry> dir = directory;
  if (dir.empty()) return fail(error, "SectionGraph directory is empty");
  std::sort(dir.begin(), dir.end(),
            [](const SectionGraphDirectoryEntry& a,
               const SectionGraphDirectoryEntry& b) {
              return a.section_id < b.section_id;
            });
  for (size_t i = 0; i < dir.size(); ++i) {
    if (dir[i].section_id == 0) {
      return fail(error, "SectionGraph directory contains section id 0");
    }
    if (i > 0 && dir[i - 1].section_id == dir[i].section_id) {
      return fail(error, "SectionGraph directory has duplicate section id");
    }
  }
  std::set<uint32_t> ids;
  for (const auto& d : dir) ids.insert(d.section_id);
  if (ids.find(kSectionSectionGraph) == ids.end()) {
    return fail(error, "SectionGraph directory must include section 5");
  }

  std::vector<SectionGraphEdge> sorted_edges = edges;
  std::set<std::tuple<uint32_t, uint32_t, uint16_t>> edge_keys;
  for (const SectionGraphEdge& e : sorted_edges) {
    if (!valid_relation(e.relation)) {
      return fail(error, "SectionGraph edge has reserved relation code");
    }
    if ((e.flags & ~kSectionGraphEdgeKnownFlags) != 0) {
      return fail(error, "SectionGraph edge has reserved flag bits set");
    }
    if (ids.find(e.src_section) == ids.end()) {
      return fail(error, "SectionGraph edge source section absent from directory");
    }
    if (ids.find(e.dst_section) == ids.end() &&
        (e.flags & kSectionGraphEdgeFlagOptional) == 0) {
      return fail(error,
                  "SectionGraph edge to absent section must be OPTIONAL");
    }
    if (e.src_section == e.dst_section) {
      return fail(error, "SectionGraph self edge is invalid");
    }
    if (!edge_keys.emplace(e.src_section, e.dst_section, e.relation).second) {
      return fail(error, "duplicate SectionGraph (src,dst,relation) edge");
    }
  }
  std::sort(sorted_edges.begin(), sorted_edges.end(),
            [](const SectionGraphEdge& a, const SectionGraphEdge& b) {
              if (a.src_section != b.src_section) {
                return a.src_section < b.src_section;
              }
              if (a.dst_section != b.dst_section) {
                return a.dst_section < b.dst_section;
              }
              return a.relation < b.relation;
            });

  SectionGraph g;
  g.flags = kSectionGraphFlagComplete;
  g.edges = sorted_edges;
  g.nodes.reserve(dir.size());
  size_t edge_cursor = 0;
  for (const auto& d : dir) {
    SectionGraphNode node;
    node.section_id = d.section_id;
    node.kind = d.kind;
    node.payload_version = d.payload_version;
    node.dep_off = static_cast<uint32_t>(edge_cursor);
    while (edge_cursor < sorted_edges.size() &&
           sorted_edges[edge_cursor].src_section == d.section_id) {
      ++node.dep_count;
      ++edge_cursor;
    }
    if (d.section_id == kSectionSectionGraph && node.dep_count != 0) {
      return fail(error, "section 5 node must have no outgoing dependencies");
    }
    g.nodes.push_back(node);
  }
  if (edge_cursor != sorted_edges.size()) {
    return fail(error, "SectionGraph edges reference unknown source section");
  }

  g.refs = refs;
  std::set<std::tuple<uint32_t, uint32_t, uint16_t, uint32_t>> ref_keys;
  for (const SectionGraphRef& r : g.refs) {
    if (!valid_ref_kind(r.kind)) {
      return fail(error, "SectionGraph reference has reserved kind");
    }
    if ((r.flags & ~kSectionGraphRefKnownFlags) != 0) {
      return fail(error, "SectionGraph reference has reserved flag bits");
    }
    if (ids.find(r.from_section) == ids.end()) {
      return fail(error, "SectionGraph reference from_section absent");
    }
    if (ids.find(r.to_section) == ids.end() &&
        (r.flags & kSectionGraphRefFlagOptional) == 0) {
      return fail(error,
                  "SectionGraph reference to absent section must be OPTIONAL");
    }
    if (!ref_keys.emplace(r.from_section, r.to_section, r.kind, r.ref_index)
             .second) {
      return fail(error, "duplicate SectionGraph reference");
    }
  }
  std::sort(g.refs.begin(), g.refs.end(),
            [](const SectionGraphRef& a, const SectionGraphRef& b) {
              if (a.from_section != b.from_section) {
                return a.from_section < b.from_section;
              }
              if (a.to_section != b.to_section) {
                return a.to_section < b.to_section;
              }
              if (a.kind != b.kind) return a.kind < b.kind;
              return a.ref_index < b.ref_index;
            });
  std::vector<uint32_t> dir_ids;
  dir_ids.reserve(dir.size());
  for (const auto& d : dir) dir_ids.push_back(d.section_id);
  if (!section_graph_validate(g, &dir_ids, error)) return false;
  if (canonical_out != nullptr) *canonical_out = g;
  return encode_section_graph(g, out, error);
}

bool decode_section_graph(ByteSpan payload, SectionGraph& out,
                          std::string* error) {
  out = SectionGraph{};
  if (payload.data == nullptr || payload.size < kSectionGraphHeaderSize) {
    return fail(error, "truncated SectionGraphHeader");
  }
  const uint8_t* p = payload.data;
  if (read_u32_le(p + 0) != kSectionGraphMagic) {
    return fail(error, "bad SectionGraph magic");
  }
  if (read_u16_le(p + 4) != 1) {
    return fail(error, "unsupported SectionGraph version");
  }
  const uint16_t flags = read_u16_le(p + 6);
  if ((flags & ~kSectionGraphKnownFlags) != 0) {
    return fail(error, "SectionGraph has reserved header flags set");
  }
  const uint32_t node_count = read_u32_le(p + 8);
  const uint32_t edge_count = read_u32_le(p + 12);
  const uint32_t ref_count = read_u32_le(p + 16);
  if (read_u32_le(p + 20) != 0) {
    return fail(error, "SectionGraphHeader reserved0 must be zero");
  }
  const uint64_t nodes_off = read_u64_le(p + 24);
  const uint64_t edges_off = read_u64_le(p + 32);
  const uint64_t refs_off = read_u64_le(p + 40);
  const uint64_t expected_edges_off =
      align8(static_cast<uint64_t>(kSectionGraphHeaderSize) +
             static_cast<uint64_t>(node_count) * kSectionGraphNodeSize);
  const uint64_t expected_refs_off =
      align8(expected_edges_off +
             static_cast<uint64_t>(edge_count) * kSectionGraphEdgeSize);
  if (nodes_off != kSectionGraphHeaderSize ||
      edges_off != expected_edges_off || refs_off != expected_refs_off) {
    return fail(error, "SectionGraph header offsets mismatch");
  }
  const uint64_t total =
      refs_off + static_cast<uint64_t>(ref_count) * kSectionGraphRefSize;
  if (total > std::numeric_limits<size_t>::max() ||
      static_cast<uint64_t>(payload.size) != total) {
    return fail(error, "SectionGraph payload size mismatch");
  }
  const uint64_t nodes_end =
      static_cast<uint64_t>(kSectionGraphHeaderSize) +
      static_cast<uint64_t>(node_count) * kSectionGraphNodeSize;
  const uint64_t edges_end =
      expected_edges_off + static_cast<uint64_t>(edge_count) * kSectionGraphEdgeSize;
  if (nodes_end > edges_off || edges_end > refs_off) {
    return fail(error, "SectionGraph offset ordering invalid");
  }
  if (!bytes_zero(p + nodes_end, static_cast<size_t>(edges_off - nodes_end)) ||
      !bytes_zero(p + edges_end, static_cast<size_t>(refs_off - edges_end))) {
    return fail(error, "SectionGraph alignment padding must be zero");
  }

  SectionGraph g;
  g.flags = flags;
  g.nodes.reserve(node_count);
  for (uint32_t i = 0; i < node_count; ++i) {
    const uint8_t* r = p + kSectionGraphHeaderSize + i * kSectionGraphNodeSize;
    SectionGraphNode node;
    node.section_id = read_u32_le(r + 0);
    node.kind = read_u16_le(r + 4);
    node.payload_version = read_u16_le(r + 6);
    node.dep_off = read_u32_le(r + 8);
    node.dep_count = read_u32_le(r + 12);
    node.reserved0 = read_u64_le(r + 16);
    if (node.reserved0 != 0) {
      return fail(error, "SectionNodeRec reserved0 must be zero");
    }
    if (node.section_id == 0) {
      return fail(error, "SectionNodeRec has section_id 0");
    }
    if (i > 0 && g.nodes.back().section_id >= node.section_id) {
      return fail(error, "SectionNodeRec records must be sorted/unique");
    }
    g.nodes.push_back(node);
  }
  g.edges.reserve(edge_count);
  for (uint32_t i = 0; i < edge_count; ++i) {
    const uint8_t* r = p + edges_off + i * kSectionGraphEdgeSize;
    SectionGraphEdge e;
    e.src_section = read_u32_le(r + 0);
    e.dst_section = read_u32_le(r + 4);
    e.relation = read_u16_le(r + 8);
    e.flags = read_u16_le(r + 10);
    e.aux = read_u32_le(r + 12);
    g.edges.push_back(e);
  }
  g.refs.reserve(ref_count);
  for (uint32_t i = 0; i < ref_count; ++i) {
    const uint8_t* r = p + refs_off + i * kSectionGraphRefSize;
    SectionGraphRef ref;
    ref.from_section = read_u32_le(r + 0);
    ref.to_section = read_u32_le(r + 4);
    ref.kind = read_u16_le(r + 8);
    ref.flags = read_u16_le(r + 10);
    ref.ref_index = read_u32_le(r + 12);
    ref.aux = read_u64_le(r + 16);
    g.refs.push_back(ref);
  }
  if (!section_graph_validate(g, nullptr, error)) return false;
  out = std::move(g);
  return true;
}

bool section_graph_required_closure(const SectionGraph& graph,
                                    uint32_t root_section,
                                    std::vector<uint32_t>& out_sections,
                                    std::string* error) {
  out_sections.clear();
  if (!section_graph_validate(graph, nullptr, error)) return false;
  bool root_found = false;
  for (const SectionGraphNode& node : graph.nodes) {
    if (node.section_id == root_section) root_found = true;
  }
  if (!root_found) {
    return fail(error, "required closure root section is absent from SectionGraph");
  }
  std::set<uint32_t> visited;
  std::vector<uint32_t> stack;
  stack.push_back(root_section);
  visited.insert(root_section);
  while (!stack.empty()) {
    const uint32_t cur = stack.back();
    stack.pop_back();
    for (const SectionGraphNode& node : graph.nodes) {
      if (node.section_id != cur) continue;
      for (uint32_t k = 0; k < node.dep_count; ++k) {
        const SectionGraphEdge& e =
            graph.edges[static_cast<size_t>(node.dep_off) + k];
        if ((e.flags & kSectionGraphEdgeFlagOptional) != 0) continue;
        if (visited.insert(e.dst_section).second) {
          stack.push_back(e.dst_section);
        }
      }
      break;
    }
  }
  out_sections.assign(visited.begin(), visited.end());
  return true;
}

bool section_graph_topological_order(const SectionGraph& graph,
                                     std::vector<uint32_t>& out_order,
                                     std::string* error) {
  out_order.clear();
  if (!section_graph_validate(graph, nullptr, error)) return false;
  const size_t n = graph.nodes.size();
  std::unordered_map<uint32_t, size_t> idx;
  idx.reserve(n * 2 + 1);
  for (size_t i = 0; i < n; ++i) idx[graph.nodes[i].section_id] = i;
  std::vector<uint32_t> pending(n, 0);
  std::vector<std::vector<size_t>> dependents(n);
  for (const SectionGraphEdge& e : graph.edges) {
    auto si = idx.find(e.src_section);
    if (si == idx.end()) continue;
    auto di = idx.find(e.dst_section);
    if (di == idx.end()) continue;
    ++pending[si->second];
    dependents[di->second].push_back(si->second);
  }
  std::priority_queue<uint32_t, std::vector<uint32_t>, std::greater<uint32_t>>
      ready;
  for (size_t i = 0; i < n; ++i) {
    if (pending[i] == 0) ready.push(graph.nodes[i].section_id);
  }
  while (!ready.empty()) {
    const uint32_t id = ready.top();
    ready.pop();
    out_order.push_back(id);
    const size_t i = idx[id];
    for (size_t dep : dependents[i]) {
      if (pending[dep] > 0 && --pending[dep] == 0) {
        ready.push(graph.nodes[dep].section_id);
      }
    }
  }
  if (out_order.size() != n) {
    return fail(error, "SectionGraph contains a cycle");
  }
  return true;
}

}  // namespace v3
}  // namespace graph
}  // namespace qbin
