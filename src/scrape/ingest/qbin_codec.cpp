#include "qbin_codec.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <limits>
#include <map>
#include <set>
#include <string_view>
#include <utility>

namespace qwan::ingest {

namespace {

constexpr char kQbinMagic[8] = {'Q', 'W', 'B', 'I', 'N', '3', '\0', '\0'};
constexpr char kFooterMagic[8] = {'Q', 'W', 'F', 'T', 'R', '3', '\0', '\0'};
constexpr char kEndMagic[8] = {'Q', 'E', 'N', 'D', '3', '\0', '\0', '\0'};
constexpr char kStringsMagic[4] = {'Q', 'S', 'T', 'R'};
constexpr char kSectionGraphMagic[4] = {'Q', 'S', 'G', 'R'};
constexpr char kIndexConfigMagic[4] = {'Q', 'I', 'D', 'X'};
constexpr char kDocMapMagic[4] = {'Q', 'D', 'I', 'M'};
constexpr char kChunkTableMagic[4] = {'Q', 'C', 'H', 'K'};
constexpr char kEmbeddingHeaderMagic[4] = {'Q', 'E', 'M', 'B'};
constexpr char kManifestMagic[4] = {'Q', 'H', 'Y', 'M'};
constexpr char kDocMetaTableMagic[4] = {'Q', 'M', 'E', 'T'};

constexpr uint32_t kHeaderSize = 128;
constexpr uint32_t kFooterSize = 64;
constexpr uint32_t kDirectoryEntrySize = 64;
constexpr uint32_t kMaxSections = 8192;
constexpr uint64_t kMaxFileSize = (1ULL << 48) - 1ULL;
constexpr uint64_t kMaxSectionSize = (1ULL << 46) - 1ULL;
constexpr uint64_t kMaxStringEntries = (1ULL << 24) - 1ULL;
constexpr uint64_t kMaxStringBytes = (1ULL << 24) - 1ULL;
constexpr uint32_t kHeaderFlagsV3 = 0x1Fu;  // LE|ZERO_COPY_CLEAN|STRICT|DETERM|HAS_GRAPH
constexpr uint32_t kGraphRequiredFlag = kSectionFlagRequired;

Status err(ErrorCode code, const std::string& message) {
    return Status::failure(code, message);
}

Status corrupt(const std::string& message) {
    return Status::failure(ErrorCode::corrupt_data, message);
}

bool is_power_of_two(uint32_t value) noexcept {
    return value != 0 && (value & (value - 1u)) == 0;
}

bool align_up_u64(uint64_t value, uint64_t alignment, uint64_t& out) noexcept {
    if (alignment == 0 || (alignment & (alignment - 1ULL)) != 0) return false;
    if (value > std::numeric_limits<uint64_t>::max() - (alignment - 1ULL)) return false;
    out = (value + alignment - 1ULL) & ~(alignment - 1ULL);
    return true;
}

uint64_t align8_u64(uint64_t value) noexcept { return (value + 7ULL) & ~7ULL; }
uint64_t align64_u64(uint64_t value) noexcept { return (value + 63ULL) & ~63ULL; }

uint32_t crc_with_zero_field(const uint8_t* data, size_t size, size_t field_off) {
    std::vector<uint8_t> copy(data, data + size);
    if (field_off + 4 <= size) std::memset(copy.data() + field_off, 0, 4);
    return crc32c(copy.data(), copy.size());
}

bool read_exact_magic(ByteReader& r, const char* magic, size_t n) {
    std::string s;
    if (!r.bytes(n, s)) return false;
    return s.size() == n && std::memcmp(s.data(), magic, n) == 0;
}

std::string string_from_bytes(const uint8_t* data, size_t size) {
    return std::string(reinterpret_cast<const char*>(data), size);
}

bool bytes_all_zero(const uint8_t* data, size_t size) noexcept {
    for (size_t i = 0; i < size; ++i) {
        if (data[i] != 0) return false;
    }
    return true;
}

struct StringPool {
    std::vector<std::string> strings;
    std::map<std::string, uint32_t, ByteLess> ids;

    Status build(const std::set<std::string, ByteLess>& needed) {
        strings.clear();
        ids.clear();
        std::set<std::string, ByteLess> sorted = needed;
        sorted.insert(std::string());
        if (sorted.size() > kMaxStringEntries) {
            return err(ErrorCode::budget_exceeded, "string pool exceeds qbin entry limit");
        }
        strings.reserve(sorted.size());
        for (const std::string& s : sorted) {
            if (s.size() > kMaxStringBytes) {
                return err(ErrorCode::budget_exceeded, "string exceeds qbin length limit");
            }
            const uint32_t id = static_cast<uint32_t>(strings.size());
            strings.push_back(s);
            ids[s] = id;
        }
        if (strings.empty() || !strings[0].empty()) {
            return err(ErrorCode::internal_error, "string pool id 0 is not empty");
        }
        return Status::success();
    }

    uint32_t id(const std::string& s) const {
        const auto it = ids.find(s);
        return it == ids.end() ? 0u : it->second;
    }
};

SectionBlob make_strings_section(const StringPool& pool) {
    SectionBlob sec;
    sec.id = kSectionStrings;
    sec.kind = kKindStrings;
    sec.flags = 0;
    sec.payload_version = 1;
    sec.alignment = 64;
    sec.count = pool.strings.size();

    const uint64_t count = pool.strings.size();
    const uint64_t entries_bytes = count * 16ULL;
    const uint64_t data_off = align8_u64(40ULL + entries_bytes);
    uint64_t data_size = 0;
    for (const std::string& s : pool.strings) data_size += s.size();

    ByteWriter w;
    w.string_raw(std::string_view(kStringsMagic, 4));
    w.u16(1);
    w.u16(0);
    w.u32(static_cast<uint32_t>(count));
    w.u32(0);
    w.u64(40);
    w.u64(data_off);
    w.u64(data_size);

    uint64_t offset = 0;
    for (const std::string& s : pool.strings) {
        w.u64(offset);
        w.u32(static_cast<uint32_t>(s.size()));
        w.u32(crc32c(s.data(), s.size()));
        offset += s.size();
    }
    while (w.size() < data_off) w.u8(0);
    for (const std::string& s : pool.strings) {
        if (!s.empty()) w.raw(s.data(), s.size());
    }
    sec.payload = std::move(w.bytes);
    return sec;
}

Status parse_string_pool_section(const SectionBlob& sec, std::vector<std::string>& out_strings) {
    out_strings.clear();
    if (sec.id != kSectionStrings || sec.kind != kKindStrings || sec.payload_version != 1) {
        return corrupt("section 2 is not a v1 Strings section");
    }
    if (sec.payload.size() < 40) return corrupt("Strings section shorter than header");
    ByteReader r(sec.payload);
    if (!read_exact_magic(r, kStringsMagic, 4)) return corrupt("Strings magic mismatch");
    uint16_t version = 0, flags = 0;
    uint32_t count = 0, reserved = 0;
    uint64_t offsets_off = 0, data_off = 0, data_size = 0;
    if (!r.u16(version) || !r.u16(flags) || !r.u32(count) || !r.u32(reserved) ||
        !r.u64(offsets_off) || !r.u64(data_off) || !r.u64(data_size)) {
        return corrupt("truncated Strings header");
    }
    if (version != 1 || flags != 0 || reserved != 0) return corrupt("invalid Strings header");
    if (offsets_off != 40) return corrupt("Strings offsets_off must be 40");
    if (count == 0 || count > kMaxStringEntries) return corrupt("invalid Strings entry count");
    uint64_t expected_data_off = 0;
    if (!align_up_u64(40ULL + static_cast<uint64_t>(count) * 16ULL, 8, expected_data_off) ||
        data_off != expected_data_off) {
        return corrupt("Strings data_off is not align8(40 + count*16)");
    }
    if (data_off > sec.payload.size() || data_size > sec.payload.size() - data_off) {
        return corrupt("Strings data region out of bounds");
    }
    if (sec.count != count) return corrupt("Strings directory count mismatch");
    const size_t entries_end = 40 + static_cast<size_t>(count) * 16;
    if (!bytes_all_zero(sec.payload.data() + entries_end,
                        static_cast<size_t>(data_off) - entries_end)) {
        return corrupt("nonzero padding before Strings data");
    }
    const size_t data_end = static_cast<size_t>(data_off + data_size);
    if (data_end < sec.payload.size() &&
        !bytes_all_zero(sec.payload.data() + data_end, sec.payload.size() - data_end)) {
        return corrupt("nonzero trailing bytes in Strings section");
    }

    out_strings.resize(count);
    uint64_t prev_off = 0;
    uint64_t prev_end = 0;
    for (uint32_t i = 0; i < count; ++i) {
        uint64_t off = 0;
        uint32_t len = 0, hash = 0;
        if (!r.u64(off) || !r.u32(len) || !r.u32(hash)) {
            return corrupt("truncated Strings entry table");
        }
        if (static_cast<uint64_t>(len) > kMaxStringBytes) {
            return corrupt("Strings entry exceeds max string length");
        }
        if (off > data_size || static_cast<uint64_t>(len) > data_size - off) {
            return corrupt("Strings entry range out of bounds");
        }
        if (off < prev_end) return corrupt("overlapping Strings entries");
        const uint8_t* ptr = sec.payload.data() + data_off + off;
        if (crc32c(ptr, len) != hash) return corrupt("Strings entry CRC32C mismatch");
        std::string value = string_from_bytes(ptr, len);
        if (i == 0) {
            if (!value.empty() || off != 0 || hash != 0) {
                return corrupt("Strings entry 0 must be the empty string");
            }
        } else {
            if (value.empty()) return corrupt("duplicate empty String entry");
            const ByteLess less;
            if (!less(out_strings[i - 1], value)) {
                return corrupt("Strings entries are not strictly sorted");
            }
        }
        out_strings[i] = std::move(value);
        prev_off = off;
        prev_end = off + len;
        (void)prev_off;
    }
    return Status::success();
}

// Builds the canonical section graph for a list of non-graph sections. The
// returned blob for section 5 is not included in `sections`.
void build_graph_section(const std::vector<SectionBlob>& sections,
                         SectionBlob& out_graph) {
    struct NodeInfo {
        uint32_t id = 0;
        uint16_t kind = 0;
        uint16_t flags = 0;
        uint32_t payload_version = 1;
        std::vector<std::pair<uint32_t, uint16_t>> deps;  // (dst, relation)
    };
    std::set<uint32_t> present;
    for (const SectionBlob& s : sections) present.insert(s.id);

    auto add_dep = [&](NodeInfo& node, uint32_t dst, uint16_t relation) {
        if (present.find(dst) != present.end()) node.deps.emplace_back(dst, relation);
    };

    std::vector<NodeInfo> nodes;
    nodes.reserve(sections.size() + 1);
    for (const SectionBlob& s : sections) {
        NodeInfo n;
        n.id = s.id;
        n.kind = s.kind;
        n.flags = s.flags;
        n.payload_version = s.payload_version;

        switch (s.id) {
            case kSectionIndexConfig:
                add_dep(n, kSectionIndexDocs, 2);
                add_dep(n, kSectionIndexTerms, 2);
                add_dep(n, kSectionIndexPostings, 2);
                add_dep(n, kSectionIndexSkip, 2);
                add_dep(n, kSectionIndexDocMap, 2);
                break;
            case kSectionIndexDocs:
                add_dep(n, kSectionStrings, 2);
                add_dep(n, kSectionIndexDocContent, 2);
                break;
            case kSectionIndexTerms:
                add_dep(n, kSectionStrings, 2);
                break;
            case kSectionIndexPostings:
                add_dep(n, kSectionIndexDocs, 2);
                break;
            case kSectionIndexSkip:
                add_dep(n, kSectionIndexPostings, 2);
                break;
            case kSectionIndexDocMap:
                add_dep(n, kSectionStrings, 2);
                add_dep(n, kSectionIndexDocs, 2);
                break;
            case kSectionChunkTable:
                add_dep(n, kSectionIndexDocs, 2);
                add_dep(n, kSectionIndexDocContent, 2);
                break;
            case kSectionEmbeddingHeader:
                add_dep(n, kSectionEmbeddingData, 1);
                break;
            case kSectionHybridManifest:
                add_dep(n, kSectionChunkTable, 2);
                add_dep(n, kSectionEmbeddingHeader, 2);
                add_dep(n, kSectionDocMetaTable, 2);
                add_dep(n, kSectionDocMetaData, 2);
                break;
            case kSectionDocMetaTable:
                add_dep(n, kSectionIndexDocs, 2);
                add_dep(n, kSectionDocMetaData, 2);
                break;
            default:
                break;
        }
        std::sort(n.deps.begin(), n.deps.end(),
                  [](const std::pair<uint32_t, uint16_t>& a,
                     const std::pair<uint32_t, uint16_t>& b) {
                      if (a.first != b.first) return a.first < b.first;
                      return a.second < b.second;
                  });
        nodes.push_back(std::move(n));
    }

    NodeInfo graph_node;
    graph_node.id = kSectionGraph;
    graph_node.kind = kKindSectionGraph;
    graph_node.flags = kGraphRequiredFlag;
    graph_node.payload_version = 1;
    nodes.push_back(std::move(graph_node));

    std::sort(nodes.begin(), nodes.end(),
              [](const NodeInfo& a, const NodeInfo& b) { return a.id < b.id; });

    struct Edge {
        uint32_t src = 0;
        uint32_t dst = 0;
        uint16_t relation = 0;
    };
    std::vector<Edge> edges;
    std::vector<uint32_t> dep_offs(nodes.size(), 0);
    std::vector<uint32_t> dep_counts(nodes.size(), 0);
    for (size_t i = 0; i < nodes.size(); ++i) {
        dep_offs[i] = static_cast<uint32_t>(edges.size());
        dep_counts[i] = static_cast<uint32_t>(nodes[i].deps.size());
        for (const auto& d : nodes[i].deps) {
            edges.push_back(Edge{nodes[i].id, d.first, d.second});
        }
    }

    const uint64_t node_count = nodes.size();
    const uint64_t edge_count = edges.size();
    const uint64_t nodes_off = 48;
    const uint64_t edges_off = align8_u64(nodes_off + node_count * 24ULL);
    const uint64_t refs_off = align8_u64(edges_off + edge_count * 16ULL);

    ByteWriter w;
    w.string_raw(std::string_view(kSectionGraphMagic, 4));
    w.u16(1);
    w.u16(1);  // complete graph
    w.u32(static_cast<uint32_t>(node_count));
    w.u32(static_cast<uint32_t>(edge_count));
    w.u32(0);  // ref_count
    w.u32(0);  // reserved0
    w.u64(nodes_off);
    w.u64(edges_off);
    w.u64(refs_off);
    for (size_t i = 0; i < nodes.size(); ++i) {
        w.u32(nodes[i].id);
        w.u16(nodes[i].kind);
        w.u16(nodes[i].payload_version);
        w.u32(dep_offs[i]);
        w.u32(dep_counts[i]);
        w.u64(0);
    }
    while (w.size() < edges_off) w.u8(0);
    for (const Edge& e : edges) {
        w.u32(e.src);
        w.u32(e.dst);
        w.u16(e.relation);
        w.u16(0);
        w.u32(0);
    }
    while (w.size() < refs_off) w.u8(0);

    out_graph.id = kSectionGraph;
    out_graph.kind = kKindSectionGraph;
    out_graph.flags = kGraphRequiredFlag;
    out_graph.count = node_count;
    out_graph.payload_version = 1;
    out_graph.alignment = 64;
    out_graph.payload = std::move(w.bytes);
}

Status validate_section_graph(const SectionBlob& graph,
                              const std::vector<SectionBlob>& all_sections) {
    if (graph.id != kSectionGraph || graph.kind != kKindSectionGraph ||
        graph.payload_version != 1) {
        return corrupt("section 5 is not a v1 SectionGraph");
    }
    if ((graph.flags & kSectionFlagRequired) == 0) {
        return corrupt("section 5 requires REQUIRED flag");
    }
    if ((graph.flags & ~(kSectionFlagRequired | kSectionFlagBlob |
                         kSectionFlagStreaming)) != 0) {
        return corrupt("section 5 has invalid flags");
    }
    if (graph.payload.size() < 48) return corrupt("SectionGraph shorter than header");
    ByteReader r(graph.payload);
    if (!read_exact_magic(r, kSectionGraphMagic, 4)) return corrupt("SectionGraph magic mismatch");
    uint16_t version = 0, flags = 0;
    uint32_t node_count = 0, edge_count = 0, ref_count = 0, reserved0 = 0;
    uint64_t nodes_off = 0, edges_off = 0, refs_off = 0;
    if (!r.u16(version) || !r.u16(flags) || !r.u32(node_count) || !r.u32(edge_count) ||
        !r.u32(ref_count) || !r.u32(reserved0) || !r.u64(nodes_off) ||
        !r.u64(edges_off) || !r.u64(refs_off)) {
        return corrupt("truncated SectionGraph header");
    }
    if (version != 1 || flags != 1 || reserved0 != 0) return corrupt("invalid SectionGraph header");
    if (node_count != all_sections.size() || node_count > kMaxSections) {
        return corrupt("SectionGraph node_count does not match directory");
    }
    if (graph.count != node_count) {
        return corrupt("SectionGraph directory count mismatch");
    }
    if (nodes_off != 48) return corrupt("SectionGraph nodes_off must be 48");
    uint64_t exp_edges_off = 0, exp_refs_off = 0;
    if (!align_up_u64(nodes_off + static_cast<uint64_t>(node_count) * 24ULL, 8, exp_edges_off) ||
        edges_off != exp_edges_off) {
        return corrupt("SectionGraph edges_off mismatch");
    }
    if (!align_up_u64(edges_off + static_cast<uint64_t>(edge_count) * 16ULL, 8, exp_refs_off) ||
        refs_off != exp_refs_off) {
        return corrupt("SectionGraph refs_off mismatch");
    }
    if (refs_off > graph.payload.size() ||
        static_cast<uint64_t>(ref_count) * 24ULL > graph.payload.size() - refs_off) {
        return corrupt("SectionGraph payload truncated");
    }
    const uint64_t refs_end = refs_off + static_cast<uint64_t>(ref_count) * 24ULL;
    if (refs_end < graph.payload.size() &&
        !bytes_all_zero(graph.payload.data() + static_cast<size_t>(refs_end),
                        graph.payload.size() - static_cast<size_t>(refs_end))) {
        return corrupt("nonzero trailing bytes in SectionGraph");
    }

    std::map<uint32_t, const SectionBlob*> by_id;
    for (const SectionBlob& s : all_sections) {
        if (by_id.find(s.id) != by_id.end()) return corrupt("duplicate section id");
        by_id[s.id] = &s;
    }

    struct NodeInfo {
        uint32_t id = 0;
        uint16_t kind = 0;
        uint16_t payload_version = 1;
        uint32_t dep_off = 0;
        uint32_t dep_count = 0;
    };
    std::vector<NodeInfo> nodes(node_count);
    uint32_t expected_dep_off = 0;
    for (uint32_t i = 0; i < node_count; ++i) {
        NodeInfo n;
        uint64_t reserved = 0;
        if (!r.u32(n.id) || !r.u16(n.kind) || !r.u16(n.payload_version) ||
            !r.u32(n.dep_off) || !r.u32(n.dep_count) || !r.u64(reserved)) {
            return corrupt("truncated SectionGraph node table");
        }
        if (reserved != 0) return corrupt("nonzero SectionGraph node reserved field");
        if (i > 0 && n.id <= nodes[i - 1].id) {
            return corrupt("SectionGraph nodes not sorted");
        }
        const auto found = by_id.find(n.id);
        if (found == by_id.end()) return corrupt("SectionGraph node has unknown section id");
        if (found->second->kind != n.kind ||
            found->second->payload_version != n.payload_version) {
            return corrupt("SectionGraph node kind/payload_version mismatch");
        }
        if (n.dep_off != expected_dep_off) {
            return corrupt("SectionGraph node dependency slices not contiguous");
        }
        if (n.dep_count > edge_count - expected_dep_off) {
            return corrupt("SectionGraph node dependency slice out of range");
        }
        expected_dep_off += n.dep_count;
        if (n.id == kSectionGraph && n.dep_count != 0) {
            return corrupt("SectionGraph node must have no dependencies");
        }
        nodes[i] = n;
    }
    if (expected_dep_off != edge_count) {
        return corrupt("SectionGraph edges not fully covered by nodes");
    }
    const uint64_t nodes_end = 48ULL + static_cast<uint64_t>(node_count) * 24ULL;
    if (nodes_end < edges_off &&
        !bytes_all_zero(graph.payload.data() + static_cast<size_t>(nodes_end),
                        static_cast<size_t>(edges_off - nodes_end))) {
        return corrupt("nonzero padding between SectionGraph node and edge tables");
    }
    if (nodes.size() != by_id.size()) return corrupt("SectionGraph is not complete");
    for (const auto& item : by_id) {
        bool found = false;
        for (const NodeInfo& n : nodes) {
            if (n.id == item.first) {
                found = true;
                break;
            }
        }
        if (!found) return corrupt("SectionGraph misses a directory section");
    }

    if (refs_off < edges_off ||
        static_cast<uint64_t>(edge_count) * 16ULL > graph.payload.size() - edges_off) {
        return corrupt("SectionGraph edges out of bounds");
    }
    ByteReader er(graph.payload.data() + static_cast<size_t>(edges_off),
                  graph.payload.size() - static_cast<size_t>(edges_off));
    std::map<uint32_t, size_t> index_by_id;
    for (size_t i = 0; i < nodes.size(); ++i) index_by_id[nodes[i].id] = i;
    std::vector<std::vector<size_t>> outgoing(nodes.size());
    std::vector<uint32_t> indegree(nodes.size(), 0);
    for (size_t ni = 0; ni < nodes.size(); ++ni) {
        const NodeInfo& n = nodes[ni];
        uint32_t prev_dst = 0;
        uint16_t prev_rel = 0;
        for (uint32_t j = 0; j < n.dep_count; ++j) {
            uint32_t src = 0, dst = 0, aux = 0;
            uint16_t rel = 0, eflags = 0;
            if (!er.u32(src) || !er.u32(dst) || !er.u16(rel) || !er.u16(eflags) ||
                !er.u32(aux)) {
                return corrupt("truncated SectionGraph edge table");
            }
            (void)aux;
            if (src != n.id) return corrupt("SectionGraph edge src mismatch");
            if (rel < 1 || rel > 11) return corrupt("SectionGraph edge relation invalid");
            if ((eflags & ~1u) != 0) return corrupt("SectionGraph edge flags invalid");
            if (dst == src) return corrupt("SectionGraph self edge");
            if (j > 0) {
                if (dst < prev_dst || (dst == prev_dst && rel <= prev_rel)) {
                    return corrupt("SectionGraph outgoing edges not sorted/unique");
                }
            }
            prev_dst = dst;
            prev_rel = rel;
            const auto dit = index_by_id.find(dst);
            if (dit == index_by_id.end()) {
                if ((eflags & 1u) == 0) {
                    return corrupt("SectionGraph edge references missing section");
                }
            } else {
                outgoing[ni].push_back(dit->second);
                ++indegree[dit->second];
            }
        }
    }

    const uint64_t edges_end =
        edges_off + static_cast<uint64_t>(edge_count) * 16ULL;
    if (edges_end < refs_off &&
        !bytes_all_zero(graph.payload.data() + static_cast<size_t>(edges_end),
                        static_cast<size_t>(refs_off - edges_end))) {
        return corrupt("nonzero padding between SectionGraph edge and ref tables");
    }

    // Iterative cycle detection (Kahn). Duplicated target edges are harmless
    // because both outgoing entries and indegree are incremented together.
    std::vector<size_t> queue;
    queue.reserve(nodes.size());
    for (size_t i = 0; i < nodes.size(); ++i) {
        if (indegree[i] == 0) queue.push_back(i);
    }
    size_t processed = 0;
    while (processed < queue.size()) {
        const size_t u = queue[processed++];
        for (size_t v : outgoing[u]) {
            if (--indegree[v] == 0) queue.push_back(v);
        }
    }
    if (processed != nodes.size()) return corrupt("SectionGraph contains a cycle");

    ByteReader rr(graph.payload.data() + static_cast<size_t>(refs_off),
                  graph.payload.size() - static_cast<size_t>(refs_off));
    uint32_t prev_from = 0, prev_to = 0, prev_ref = 0;
    uint16_t prev_kind = 0;
    for (uint32_t i = 0; i < ref_count; ++i) {
        uint32_t from = 0, to = 0, ref_index = 0;
        uint16_t kind = 0, rflags = 0;
        uint64_t aux = 0;
        if (!rr.u32(from) || !rr.u32(to) || !rr.u16(kind) || !rr.u16(rflags) ||
            !rr.u32(ref_index) || !rr.u64(aux)) {
            return corrupt("truncated SectionGraph reference table");
        }
        (void)aux;
        if (kind < 1 || kind > 9) return corrupt("SectionGraph ref_kind invalid");
        if ((rflags & ~1u) != 0) return corrupt("SectionGraph ref flags invalid");
        if (by_id.find(from) == by_id.end()) return corrupt("SectionGraph ref from missing");
        if (by_id.find(to) == by_id.end() && (rflags & 1u) == 0) {
            return corrupt("SectionGraph ref to missing section");
        }
        if (i > 0) {
            if (from < prev_from ||
                (from == prev_from && to < prev_to) ||
                (from == prev_from && to == prev_to && kind < prev_kind) ||
                (from == prev_from && to == prev_to && kind == prev_kind &&
                 ref_index <= prev_ref)) {
                return corrupt("SectionGraph refs not sorted/unique");
            }
        }
        prev_from = from;
        prev_to = to;
        prev_kind = kind;
        prev_ref = ref_index;
    }
    return Status::success();
}

Status encode_manifest(const HybridManifest& m, std::vector<uint8_t>& out) {
    if (m.format_version != kFormatVersion) {
        return err(ErrorCode::unsupported_version, "unsupported manifest format version");
    }
    uint32_t analyzer_flags = 0;
    if (m.analyzer.lowercase) analyzer_flags |= 1u;
    if (m.analyzer.ascii_fold) analyzer_flags |= 2u;
    if (m.analyzer.drop_stopwords) analyzer_flags |= 4u;
    if (m.analyzer.include_bigrams) analyzer_flags |= 8u;

    ByteWriter w;
    w.string_raw(std::string_view(kManifestMagic, 4));
    w.u16(1);
    w.u16(0);
    w.u32(m.format_version);
    w.u32(m.embedding_dimension);
    w.u32(m.encoder_kind);
    w.u32(m.posting_block_size);
    w.u64(m.encoder_seed);
    w.f32(m.k1);
    w.f32(m.b);
    w.f32(m.lexical_weight);
    w.f32(m.neural_weight);
    w.u32(m.fusion_mode);
    w.u32(m.rrf_k);
    w.u32(m.chunk_max_chars);
    w.u32(m.chunk_overlap_chars);
    w.u32(analyzer_flags);
    w.u32(m.analyzer.min_token_len);
    w.u64(m.max_documents);
    w.u64(m.max_chunks);
    w.u64(m.max_tokens);
    w.u64(m.max_index_bytes);
    w.u64(m.generation);
    w.u64(m.state_hash);
    w.u32(m.doc_count);
    w.u32(m.chunk_count);
    w.u32(m.chunk_table_crc32c);
    w.u32(m.embedding_header_crc32c);
    w.u32(m.doc_meta_table_crc32c);
    w.u32(m.doc_meta_data_crc32c);
    w.u32(m.term_count);
    w.u32(m.posting_count);
    w.u32(0);
    w.u32(0);
    if (w.size() != 160) return err(ErrorCode::internal_error, "manifest encoding size mismatch");
    const uint32_t crc = crc_with_zero_field(w.bytes.data(), w.bytes.size(), 156);
    w.patch_u32(156, crc);
    out = std::move(w.bytes);
    return Status::success();
}

Status decode_manifest_payload(const std::vector<uint8_t>& payload, HybridManifest& out) {
    if (payload.size() != 160) return corrupt("HybridManifest must be 160 bytes");
    ByteReader r(payload);
    if (!read_exact_magic(r, kManifestMagic, 4)) return corrupt("HybridManifest magic mismatch");
    uint16_t version = 0, flags = 0;
    if (!r.u16(version) || !r.u16(flags)) return corrupt("truncated HybridManifest header");
    if (version != 1 || flags != 0) return corrupt("invalid HybridManifest version/flags");

    HybridManifest m;
    uint32_t analyzer_flags = 0;
    uint32_t reserved = 0;
    uint32_t stored_crc = 0;
    if (!r.u32(m.format_version) || !r.u32(m.embedding_dimension) ||
        !r.u32(m.encoder_kind) || !r.u32(m.posting_block_size) ||
        !r.u64(m.encoder_seed) || !r.f32(m.k1) || !r.f32(m.b) ||
        !r.f32(m.lexical_weight) || !r.f32(m.neural_weight) ||
        !r.u32(m.fusion_mode) || !r.u32(m.rrf_k) ||
        !r.u32(m.chunk_max_chars) || !r.u32(m.chunk_overlap_chars) ||
        !r.u32(analyzer_flags) || !r.u32(m.analyzer.min_token_len) ||
        !r.u64(m.max_documents) || !r.u64(m.max_chunks) ||
        !r.u64(m.max_tokens) || !r.u64(m.max_index_bytes) ||
        !r.u64(m.generation) || !r.u64(m.state_hash) ||
        !r.u32(m.doc_count) || !r.u32(m.chunk_count) ||
        !r.u32(m.chunk_table_crc32c) || !r.u32(m.embedding_header_crc32c) ||
        !r.u32(m.doc_meta_table_crc32c) || !r.u32(m.doc_meta_data_crc32c) ||
        !r.u32(m.term_count) || !r.u32(m.posting_count) ||
        !r.u32(reserved) || !r.u32(stored_crc)) {
        return corrupt("truncated HybridManifest fields");
    }
    if (reserved != 0) return corrupt("nonzero HybridManifest reserved field");
    if ((analyzer_flags & ~0xFu) != 0) return corrupt("invalid analyzer flags in manifest");
    const uint32_t actual_crc = crc_with_zero_field(payload.data(), payload.size(), 156);
    if (actual_crc != stored_crc) return corrupt("HybridManifest CRC32C mismatch");
    m.analyzer.lowercase = (analyzer_flags & 1u) != 0;
    m.analyzer.ascii_fold = (analyzer_flags & 2u) != 0;
    m.analyzer.drop_stopwords = (analyzer_flags & 4u) != 0;
    m.analyzer.include_bigrams = (analyzer_flags & 8u) != 0;
    out = m;
    return Status::success();
}

Status read_file_bytes(const std::string& path, std::vector<uint8_t>& out) {
    out.clear();
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    if (!in) return err(ErrorCode::io_error, "cannot open file: " + path);
    const std::streamoff end = in.tellg();
    if (end < 0) return err(ErrorCode::io_error, "cannot determine file size: " + path);
    const uint64_t size = static_cast<uint64_t>(end);
    if (size > kMaxFileSize) {
        return err(ErrorCode::budget_exceeded, "file exceeds qbin size limit");
    }
    in.seekg(0, std::ios::beg);
    if (!in) return err(ErrorCode::io_error, "cannot seek file: " + path);
    out.resize(static_cast<size_t>(size));
    if (size > 0) {
        in.read(reinterpret_cast<char*>(out.data()), static_cast<std::streamsize>(size));
        if (!in || static_cast<uint64_t>(in.gcount()) != size) {
            out.clear();
            return err(ErrorCode::io_error, "short read: " + path);
        }
    }
    return Status::success();
}

Status write_file_atomic(const std::string& path, const std::vector<uint8_t>& bytes) {
    if (path.empty()) return err(ErrorCode::invalid_argument, "empty output path");
    const std::filesystem::path target(path);
    std::filesystem::path temp = target;
    temp += ".tmp";
    {
        std::ofstream out(temp, std::ios::binary | std::ios::trunc);
        if (!out) return err(ErrorCode::io_error, "cannot create temporary file: " + temp.string());
        if (!bytes.empty()) {
            out.write(reinterpret_cast<const char*>(bytes.data()),
                      static_cast<std::streamsize>(bytes.size()));
        }
        out.flush();
        if (!out) {
            out.close();
            std::error_code ignore;
            std::filesystem::remove(temp, ignore);
            return err(ErrorCode::io_error, "failed writing temporary file: " + temp.string());
        }
    }
    std::error_code ec;
    std::filesystem::rename(temp, target, ec);
    if (ec) {
        std::error_code ignore;
        std::filesystem::remove(temp, ignore);
        return err(ErrorCode::io_error, "atomic rename failed: " + ec.message());
    }
    return Status::success();
}


struct IndexConfigRec {
    uint32_t doc_count = 0;
    uint32_t term_count = 0;
    uint32_t posting_count = 0;
    uint32_t tokenizer_crc = 0;
    float k1 = 0.0f;
    float b = 0.0f;
    float avgdl = 0.0f;
    uint32_t doc_map_count = 0;
    uint64_t postings_size = 0;
    uint64_t skip_size = 0;
    uint32_t block_size = 0;
};

struct StandardDoc {
    uint32_t doc_id = 0;
    std::string external_id;
    std::string path;
    std::string kind;
    std::string title;
    std::string content;
    uint64_t external_hash = 0;
    uint32_t flags = 0;
    uint32_t token_count = 0;
};

struct ParsedStandardIndex {
    IndexConfigRec config;
    std::vector<StandardDoc> docs;
};

Status find_section(const std::map<uint32_t, const SectionBlob*>& by_id, uint32_t id,
                    const SectionBlob*& out) {
    const auto it = by_id.find(id);
    if (it == by_id.end()) {
        return corrupt("missing required section " + std::to_string(id));
    }
    out = it->second;
    return Status::success();
}

bool finite_float(float v) noexcept {
    return std::isfinite(static_cast<double>(v));
}

Status parse_index_config_section(const SectionBlob& sec, IndexConfigRec& out) {
    if (sec.id != kSectionIndexConfig || sec.kind != kKindIndex ||
        sec.payload_version != 1) {
        return corrupt("section 64 is not a v1 IndexConfig");
    }
    if (sec.payload.size() != 64) return corrupt("IndexConfig must be exactly 64 bytes");
    if (sec.count != 0 && sec.count != 1) return corrupt("IndexConfig directory count must be 1");
    ByteReader r(sec.payload);
    if (!read_exact_magic(r, kIndexConfigMagic, 4)) return corrupt("IndexConfig magic mismatch");
    uint16_t version = 0, flags = 0;
    uint32_t reserved = 0;
    IndexConfigRec c;
    if (!r.u16(version) || !r.u16(flags) || !r.u32(c.doc_count) || !r.u32(c.term_count) ||
        !r.u32(c.posting_count) || !r.u32(c.tokenizer_crc) || !r.f32(c.k1) ||
        !r.f32(c.b) || !r.f32(c.avgdl) || !r.u32(c.doc_map_count) ||
        !r.u64(c.postings_size) || !r.u64(c.skip_size) || !r.u32(c.block_size) ||
        !r.u32(reserved)) {
        return corrupt("truncated IndexConfig");
    }
    if (version != 1 || flags != 3 || reserved != 0) {
        return corrupt("invalid IndexConfig version/flags/reserved");
    }
    if (!finite_float(c.k1) || c.k1 <= 0.0f) return corrupt("IndexConfig k1 must be > 0");
    if (!finite_float(c.b) || c.b < 0.0f || c.b > 1.0f) {
        return corrupt("IndexConfig b must be in [0,1]");
    }
    if (!finite_float(c.avgdl) || c.avgdl <= 0.0f) {
        return corrupt("IndexConfig avgdl must be > 0");
    }
    if (c.doc_map_count != c.doc_count) return corrupt("IndexConfig doc_map_count mismatch");
    if (c.block_size < 1 || c.block_size > 64) {
        return corrupt("IndexConfig block_size out of range");
    }
    if (c.doc_count > (1u << 28) || c.term_count > (1u << 28)) {
        return corrupt("IndexConfig count exceeds qbin limit");
    }
    out = c;
    return Status::success();
}

Status parse_standard_index(const std::map<uint32_t, const SectionBlob*>& by_id,
                            const std::vector<std::string>& strings,
                            ParsedStandardIndex& out) {
    out = ParsedStandardIndex{};
    const SectionBlob* s64 = nullptr;
    const SectionBlob* s65 = nullptr;
    const SectionBlob* s66 = nullptr;
    const SectionBlob* s67 = nullptr;
    const SectionBlob* s68 = nullptr;
    const SectionBlob* s69 = nullptr;
    const SectionBlob* s70 = nullptr;
    Status st = find_section(by_id, kSectionIndexConfig, s64);
    if (!st.ok()) return st;
    st = find_section(by_id, kSectionIndexDocs, s65);
    if (!st.ok()) return st;
    st = find_section(by_id, kSectionIndexDocContent, s66);
    if (!st.ok()) return st;
    st = find_section(by_id, kSectionIndexTerms, s67);
    if (!st.ok()) return st;
    st = find_section(by_id, kSectionIndexPostings, s68);
    if (!st.ok()) return st;
    st = find_section(by_id, kSectionIndexSkip, s69);
    if (!st.ok()) return st;
    st = find_section(by_id, kSectionIndexDocMap, s70);
    if (!st.ok()) return st;

    if (s65->kind != kKindIndex || s66->kind != kKindIndex ||
        s67->kind != kKindIndex || s68->kind != kKindIndex ||
        s69->kind != kKindIndex || s70->kind != kKindIndex ||
        s65->payload_version != 1 || s66->payload_version != 1 ||
        s67->payload_version != 1 || s68->payload_version != 1 ||
        s69->payload_version != 1 || s70->payload_version != 1) {
        return corrupt("index section has wrong kind or payload_version");
    }

    st = parse_index_config_section(*s64, out.config);
    if (!st.ok()) return st;
    const IndexConfigRec& cfg = out.config;
    if (cfg.postings_size != s68->payload.size()) {
        return corrupt("IndexConfig postings_size mismatch");
    }
    if (cfg.skip_size != s69->payload.size()) {
        return corrupt("IndexConfig skip_size mismatch");
    }

    // ---- Documents (section 65) and content blob (section 66) ----
    uint64_t docs_bytes = 0;
    if (!checked_mul_u64(cfg.doc_count, 64, docs_bytes)) {
        return corrupt("doc table size overflow");
    }
    if (s65->payload.size() != docs_bytes) return corrupt("section 65 size mismatch");
    if (s65->count != cfg.doc_count) return corrupt("section 65 directory count mismatch");
    out.docs.resize(cfg.doc_count);
    std::map<std::string, uint32_t, ByteLess> external_ids;
    struct Interval {
        uint64_t off = 0;
        uint64_t len = 0;
    };
    std::vector<Interval> content_intervals;
    content_intervals.reserve(cfg.doc_count);
    ByteReader dr(s65->payload);
    for (uint32_t i = 0; i < cfg.doc_count; ++i) {
        uint32_t ext_str = 0, path_str = 0, kind_str = 0, title_str = 0;
        uint64_t ext_hash = 0, content_off = 0, content_len = 0;
        uint32_t token_count = 0, flags = 0, content_crc = 0, reserved = 0;
        uint64_t reserved2 = 0;
        if (!dr.u32(ext_str) || !dr.u32(path_str) || !dr.u32(kind_str) ||
            !dr.u32(title_str) || !dr.u64(ext_hash) || !dr.u64(content_off) ||
            !dr.u64(content_len) || !dr.u32(token_count) || !dr.u32(flags) ||
            !dr.u32(content_crc) || !dr.u32(reserved) || !dr.u64(reserved2)) {
            return corrupt("truncated DocRec table");
        }
        if (reserved != 0 || reserved2 != 0) return corrupt("nonzero DocRec reserved field");
        if (ext_str >= strings.size() || path_str >= strings.size() ||
            kind_str >= strings.size() || title_str >= strings.size()) {
            return corrupt("DocRec string id out of range");
        }
        if (strings[ext_str].empty()) return corrupt("DocRec external_id is empty");
        if ((flags & ~kDocFlagKnownMask) != 0) return corrupt("DocRec unknown flag bits");
        if (content_off > s66->payload.size() ||
            content_len > s66->payload.size() - content_off) {
            return corrupt("DocRec content slice out of bounds");
        }
        const uint8_t* cp = s66->payload.data() + content_off;
        if (crc32c(cp, static_cast<size_t>(content_len)) != content_crc) {
            return corrupt("DocRec content CRC32C mismatch");
        }
        if (ext_hash != fnv1a64(strings[ext_str].data(), strings[ext_str].size())) {
            return corrupt("DocRec external_hash mismatch");
        }
        if (external_ids.find(strings[ext_str]) != external_ids.end()) {
            return corrupt("duplicate DocRec external id");
        }
        external_ids[strings[ext_str]] = i;
        StandardDoc doc;
        doc.doc_id = i;
        doc.external_id = strings[ext_str];
        doc.path = strings[path_str];
        doc.kind = strings[kind_str];
        doc.title = strings[title_str];
        doc.content = string_from_bytes(cp, static_cast<size_t>(content_len));
        doc.external_hash = ext_hash;
        doc.flags = flags;
        doc.token_count = token_count;
        out.docs[i] = std::move(doc);
        if (content_len > 0) content_intervals.push_back(Interval{content_off, content_len});
    }
    std::sort(content_intervals.begin(), content_intervals.end(),
              [](const Interval& a, const Interval& b) {
                  if (a.off != b.off) return a.off < b.off;
                  return a.len < b.len;
              });
    uint64_t prev_content_end = 0;
    bool have_content_interval = false;
    for (const Interval& iv : content_intervals) {
        if (have_content_interval && iv.off < prev_content_end) {
            return corrupt("DocRec content slices overlap");
        }
        prev_content_end = iv.off + iv.len;
        have_content_interval = true;
    }

    // ---- Skip table (section 69) ----
    if (s69->payload.size() % 16 != 0) return corrupt("section 69 size not a SkipRec multiple");
    uint64_t skip_total = s69->payload.size() / 16;
    if (s69->count != skip_total) return corrupt("section 69 directory count mismatch");
    if (skip_total > std::numeric_limits<uint32_t>::max()) {
        return corrupt("too many skip records");
    }
    struct SkipRec {
        uint32_t first_doc = 0;
        uint32_t last_doc = 0;
        uint32_t block_off = 0;
        uint16_t count = 0;
        uint16_t payload_bytes = 0;
    };
    std::vector<SkipRec> skips(static_cast<size_t>(skip_total));
    ByteReader sr(s69->payload);
    for (size_t i = 0; i < skips.size(); ++i) {
        SkipRec& sk = skips[i];
        if (!sr.u32(sk.first_doc) || !sr.u32(sk.last_doc) || !sr.u32(sk.block_off) ||
            !sr.u16(sk.count) || !sr.u16(sk.payload_bytes)) {
            return corrupt("truncated SkipRec table");
        }
        if ((sk.block_off & 7u) != 0) return corrupt("SkipRec block_off not 8-byte aligned");
        if (sk.count < 1 || sk.count > cfg.block_size) {
            return corrupt("SkipRec count out of range");
        }
        if (sk.payload_bytes == 0) return corrupt("SkipRec payload_bytes is zero");
        if (static_cast<uint64_t>(sk.block_off) + 16ULL + sk.payload_bytes >
            s68->payload.size()) {
            return corrupt("SkipRec block range out of bounds");
        }
    }

    // ---- Term table (section 67) ----
    uint64_t terms_bytes = 0;
    if (!checked_mul_u64(cfg.term_count, 40, terms_bytes)) {
        return corrupt("term table size overflow");
    }
    if (s67->payload.size() != terms_bytes) return corrupt("section 67 size mismatch");
    if (s67->count != cfg.term_count) return corrupt("section 67 directory count mismatch");

    struct TermInfo {
        std::string token;
        uint64_t hash = 0;
        uint32_t token_str = 0;
        uint32_t doc_freq = 0;
        uint32_t posting_count = 0;
        uint32_t skip_off = 0;
        uint32_t skip_count = 0;
        uint64_t postings_off = 0;
    };
    std::vector<TermInfo> terms(cfg.term_count);
    ByteReader tr(s67->payload);
    uint64_t total_postings = 0;
    for (uint32_t i = 0; i < cfg.term_count; ++i) {
        TermInfo t;
        uint32_t flags = 0;
        if (!tr.u64(t.hash) || !tr.u32(t.token_str) || !tr.u32(t.doc_freq) ||
            !tr.u32(t.posting_count) || !tr.u32(t.skip_off) || !tr.u32(t.skip_count) ||
            !tr.u32(flags) || !tr.u64(t.postings_off)) {
            return corrupt("truncated TermRec table");
        }
        if (flags != 0) return corrupt("nonzero TermRec flags");
        if (t.token_str >= strings.size()) return corrupt("TermRec string id out of range");
        t.token = strings[t.token_str];
        if (t.token.empty()) return corrupt("TermRec token is empty");
        if (t.hash != fnv1a64(t.token.data(), t.token.size())) {
            return corrupt("TermRec token_hash mismatch");
        }
        if (t.doc_freq < 1 || t.doc_freq > cfg.doc_count) {
            return corrupt("TermRec doc_freq out of range");
        }
        if (t.posting_count < t.doc_freq) return corrupt("TermRec posting_count < doc_freq");
        const uint64_t expected_skip_count =
            (static_cast<uint64_t>(t.posting_count) + cfg.block_size - 1ULL) / cfg.block_size;
        if (t.skip_count != expected_skip_count || t.skip_count == 0) {
            return corrupt("TermRec skip_count mismatch");
        }
        if (static_cast<uint64_t>(t.skip_off) + t.skip_count > skip_total) {
            return corrupt("TermRec skip range out of bounds");
        }
        if ((t.postings_off & 7ULL) != 0 || t.postings_off >= s68->payload.size()) {
            return corrupt("TermRec postings_off invalid");
        }
        if (i > 0) {
            const TermInfo& prev = terms[i - 1];
            if (t.hash < prev.hash ||
                (t.hash == prev.hash && !ByteLess{}(prev.token, t.token))) {
                return corrupt("TermRec table not sorted/unique");
            }
        }
        total_postings += t.posting_count;
        if (total_postings > std::numeric_limits<uint32_t>::max()) {
            return corrupt("total postings overflow u32");
        }
        terms[i] = std::move(t);
    }
    if (total_postings != cfg.posting_count) {
        return corrupt("sum of TermRec posting_count mismatch");
    }
    if (cfg.term_count == 0) {
        if (!s68->payload.empty() || skip_total != 0 || cfg.posting_count != 0) {
            return corrupt("empty term table has postings or skips");
        }
    }

    // ---- Decode/validate every posting block and skip list ----
    uint64_t expected_skip = 0;
    uint64_t prev_block_end = 0;
    bool have_block = false;
    uint64_t decoded_postings = 0;
    for (const TermInfo& t : terms) {
        if (t.skip_off != expected_skip) {
            return corrupt("TermRec skip lists are not contiguous");
        }
        expected_skip += t.skip_count;
        if (!have_block) {
            if (t.postings_off != 0) return corrupt("first posting block must start at offset 0");
        } else if (t.postings_off < prev_block_end) {
            return corrupt("posting term regions overlap");
        }
        if (have_block && t.postings_off > prev_block_end) {
            if (!bytes_all_zero(s68->payload.data() + prev_block_end,
                                static_cast<size_t>(t.postings_off - prev_block_end))) {
                return corrupt("nonzero padding between posting terms");
            }
        }
        uint32_t prev_doc_for_term = 0;
        bool have_doc_for_term = false;
        uint64_t remaining = t.posting_count;
        for (uint32_t b = 0; b < t.skip_count; ++b) {
            if (remaining == 0) return corrupt("extra skip block for term");
            const uint32_t exp_count =
                remaining >= cfg.block_size ? cfg.block_size
                                            : static_cast<uint32_t>(remaining);
            remaining -= exp_count;
            const SkipRec& sk = skips[static_cast<size_t>(t.skip_off + b)];
            if (sk.count != exp_count) return corrupt("SkipRec count mismatch");
            if (b == 0 && sk.block_off != t.postings_off) {
                return corrupt("first SkipRec block_off != TermRec.postings_off");
            }
            if (have_block) {
                if (sk.block_off < prev_block_end) return corrupt("posting blocks overlap");
                if (sk.block_off > prev_block_end) {
                    if (!bytes_all_zero(s68->payload.data() + prev_block_end,
                                        static_cast<size_t>(sk.block_off - prev_block_end))) {
                        return corrupt("nonzero padding between posting blocks");
                    }
                }
            } else if (sk.block_off != 0) {
                return corrupt("first posting block offset nonzero");
            }
            if (sk.block_off > s68->payload.size() ||
                16ULL + sk.payload_bytes > s68->payload.size() - sk.block_off) {
                return corrupt("posting block out of bounds");
            }
            ByteReader br(s68->payload);
            br.pos = sk.block_off;
            uint32_t first_doc = 0, last_doc = 0, reserved = 0;
            uint16_t count = 0, payload_bytes = 0;
            if (!br.u32(first_doc) || !br.u32(last_doc) || !br.u16(count) ||
                !br.u16(payload_bytes) || !br.u32(reserved)) {
                return corrupt("truncated posting block header");
            }
            if (reserved != 0) return corrupt("nonzero posting block reserved field");
            if (first_doc != sk.first_doc || last_doc != sk.last_doc ||
                count != sk.count || payload_bytes != sk.payload_bytes) {
                return corrupt("posting block header does not match SkipRec");
            }
            if (first_doc >= cfg.doc_count || last_doc >= cfg.doc_count) {
                return corrupt("posting doc id out of range");
            }
            if (have_doc_for_term && first_doc <= prev_doc_for_term) {
                return corrupt("posting block first_doc not ascending");
            }
            if (count > 1 && first_doc >= last_doc) {
                return corrupt("posting block first_doc/last_doc order invalid");
            }
            const size_t payload_start = static_cast<size_t>(sk.block_off) + 16;
            const uint8_t* payload = s68->payload.data() + payload_start;
            size_t pos = 0;
            uint32_t prev_doc = first_doc;
            for (uint16_t k = 0; k < count; ++k) {
                uint64_t tf = 0, doc = 0;
                if (k == 0) {
                    if (!decode_uvarint(payload, payload_bytes, pos, tf)) {
                        return corrupt("invalid first posting tf varint");
                    }
                    doc = first_doc;
                } else {
                    uint64_t delta = 0;
                    if (!decode_uvarint(payload, payload_bytes, pos, delta) ||
                        !decode_uvarint(payload, payload_bytes, pos, tf)) {
                        return corrupt("invalid posting varint");
                    }
                    if (delta == 0) return corrupt("posting delta must be >= 1");
                    doc = static_cast<uint64_t>(prev_doc) + delta;
                    if (doc > std::numeric_limits<uint32_t>::max() || doc > last_doc) {
                        return corrupt("posting delta out of range");
                    }
                }
                if (tf == 0 || tf > std::numeric_limits<uint32_t>::max()) {
                    return corrupt("posting tf out of range");
                }
                if (k == 0 && count == 1 && first_doc != last_doc) {
                    return corrupt("single-posting last_doc mismatch");
                }
                prev_doc = static_cast<uint32_t>(doc);
            }
            if (pos != payload_bytes) return corrupt("trailing bytes in posting payload");
            if (prev_doc != last_doc) return corrupt("posting block last_doc mismatch");
            prev_doc_for_term = last_doc;
            have_doc_for_term = true;
            prev_block_end = payload_start + payload_bytes;
            have_block = true;
            decoded_postings += count;
        }
        if (remaining != 0) return corrupt("term posting blocks do not cover posting_count");
        if (t.doc_freq != t.posting_count) {
            return corrupt("document-level TermRec doc_freq must equal posting_count");
        }
    }
    if (expected_skip != skip_total) return corrupt("unused SkipRec entries");
    if (decoded_postings != cfg.posting_count) {
        return corrupt("decoded posting count mismatch");
    }
    if (have_block) {
        if (prev_block_end > s68->payload.size() ||
            !bytes_all_zero(s68->payload.data() + prev_block_end,
                            s68->payload.size() - static_cast<size_t>(prev_block_end))) {
            return corrupt("nonzero trailing bytes in section 68");
        }
    } else if (!s68->payload.empty()) {
        return corrupt("section 68 must be empty when there are no terms");
    }

    // ---- Document id map (section 70) ----
    if (s70->payload.size() < 16) return corrupt("section 70 shorter than header");
    ByteReader mr(s70->payload);
    if (!read_exact_magic(mr, kDocMapMagic, 4)) return corrupt("DocIdMap magic mismatch");
    uint16_t mver = 0, mflags = 0;
    uint32_t mcount = 0, mreserved = 0;
    if (!mr.u16(mver) || !mr.u16(mflags) || !mr.u32(mcount) || !mr.u32(mreserved)) {
        return corrupt("truncated DocIdMap header");
    }
    if (mver != 1 || mflags != 0 || mreserved != 0) {
        return corrupt("invalid DocIdMap header");
    }
    if (mcount != cfg.doc_count) return corrupt("DocIdMap count mismatch");
    if (s70->count != cfg.doc_count) return corrupt("section 70 directory count mismatch");
    uint64_t map_bytes = 0;
    if (!checked_add_u64(16, static_cast<uint64_t>(mcount) * 16ULL, map_bytes) ||
        s70->payload.size() != map_bytes) {
        return corrupt("section 70 size mismatch");
    }
    struct MapEntry {
        uint32_t ext_str = 0;
        uint32_t doc_id = 0;
        uint64_t ext_hash = 0;
        std::string external_id;
    };
    std::vector<MapEntry> map_entries(mcount);
    std::vector<bool> doc_seen(mcount, false);
    for (uint32_t i = 0; i < mcount; ++i) {
        MapEntry e;
        if (!mr.u32(e.ext_str) || !mr.u32(e.doc_id) || !mr.u64(e.ext_hash)) {
            return corrupt("truncated DocIdMap entry");
        }
        if (e.ext_str >= strings.size()) return corrupt("DocIdMap string id out of range");
        e.external_id = strings[e.ext_str];
        if (e.external_id.empty()) return corrupt("DocIdMap external id empty");
        if (e.doc_id >= mcount) return corrupt("DocIdMap doc_id out of range");
        if (doc_seen[e.doc_id]) return corrupt("DocIdMap doc_id duplicate");
        doc_seen[e.doc_id] = true;
        if (e.ext_hash != fnv1a64(e.external_id.data(), e.external_id.size())) {
            return corrupt("DocIdMap external_hash mismatch");
        }
        if (i > 0) {
            const MapEntry& prev = map_entries[i - 1];
            if (e.ext_hash < prev.ext_hash ||
                (e.ext_hash == prev.ext_hash && !ByteLess{}(prev.external_id, e.external_id))) {
                return corrupt("DocIdMap entries not sorted/unique");
            }
        }
        map_entries[i] = std::move(e);
    }
    std::vector<bool> doc_mapped(mcount, false);
    for (const MapEntry& e : map_entries) {
        const StandardDoc& doc = out.docs[e.doc_id];
        if (doc.external_id != e.external_id || doc.external_hash != e.ext_hash) {
            return corrupt("DocIdMap entry does not match DocRec");
        }
        doc_mapped[e.doc_id] = true;
    }
    for (bool seen : doc_mapped) {
        if (!seen) return corrupt("DocIdMap is not a bijection");
    }
    return Status::success();
}


struct ExportChunkRef {
    const ChunkRecord* rec = nullptr;
    uint32_t new_chunk_id = 0;
    uint32_t new_doc_id = 0;
};

struct ExportTermRef {
    std::string token;
    uint64_t hash = 0;
    uint32_t token_str = 0;
    uint32_t doc_freq = 0;
    uint32_t posting_count = 0;
    uint32_t skip_off = 0;
    uint32_t skip_count = 0;
    uint64_t postings_off = 0;
    std::vector<std::pair<uint32_t, uint32_t>> postings;
};

Status build_hybrid_sections(const HybridIndex& index, std::vector<SectionBlob>& out_sections) {
    out_sections.clear();
    Status valid = index.validate();
    if (!valid.ok()) return valid;
    const HybridConfig& cfg = index.config();
    const Analyzer& analyzer = index.analyzer();

    std::vector<const DocumentRecord*> live_docs;
    for (const DocumentRecord& doc : index.documents()) {
        if (doc.alive) live_docs.push_back(&doc);
    }
    const ByteLess byte_less;
    std::sort(live_docs.begin(), live_docs.end(),
              [&byte_less](const DocumentRecord* a, const DocumentRecord* b) {
                  if (byte_less(a->external_id, b->external_id)) return true;
                  if (byte_less(b->external_id, a->external_id)) return false;
                  return a->doc_id < b->doc_id;
              });
    if (live_docs.size() > static_cast<size_t>(UINT32_MAX)) {
        return err(ErrorCode::budget_exceeded, "document count exceeds u32");
    }
    const uint32_t doc_count = static_cast<uint32_t>(live_docs.size());

    std::vector<ExportChunkRef> all_chunks;
    std::vector<std::vector<uint32_t>> doc_new_chunk_ids(live_docs.size());
    for (size_t di = 0; di < live_docs.size(); ++di) {
        const DocumentRecord& doc = *live_docs[di];
        std::vector<const ChunkRecord*> chunks;
        chunks.reserve(doc.chunk_ids.size());
        std::set<uint32_t> seen_chunk_ids;
        for (uint32_t old_cid : doc.chunk_ids) {
            if (old_cid >= index.chunks().size()) {
                return err(ErrorCode::corrupt_data, "document references missing chunk slot");
            }
            if (!seen_chunk_ids.insert(old_cid).second) {
                return err(ErrorCode::corrupt_data, "document references chunk twice");
            }
            const ChunkRecord& ch = index.chunks()[old_cid];
            if (!ch.alive) {
                return err(ErrorCode::corrupt_data, "document links dead chunk");
            }
            if (ch.doc_id != doc.doc_id) {
                return err(ErrorCode::corrupt_data, "chunk doc_id does not match owning document");
            }
            chunks.push_back(&ch);
        }
        std::sort(chunks.begin(), chunks.end(),
                  [](const ChunkRecord* a, const ChunkRecord* b) {
                      if (a->ordinal != b->ordinal) return a->ordinal < b->ordinal;
                      return a->chunk_id < b->chunk_id;
                  });
        for (const ChunkRecord* ch : chunks) {
            if (all_chunks.size() >= static_cast<size_t>(UINT32_MAX)) {
                return err(ErrorCode::budget_exceeded, "chunk count exceeds u32");
            }
            ExportChunkRef ref;
            ref.rec = ch;
            ref.new_chunk_id = static_cast<uint32_t>(all_chunks.size());
            ref.new_doc_id = static_cast<uint32_t>(di);
            all_chunks.push_back(ref);
            doc_new_chunk_ids[di].push_back(ref.new_chunk_id);
        }
    }
    (void)doc_new_chunk_ids;

    std::set<std::string, ByteLess> string_set;
    std::vector<TermFreqMap> doc_term_freqs(live_docs.size());
    std::vector<uint32_t> doc_token_counts(live_docs.size(), 0);
    std::map<std::string, std::vector<std::pair<uint32_t, uint32_t>>, ByteLess> term_docs;
    for (size_t i = 0; i < live_docs.size(); ++i) {
        const DocumentRecord& doc = *live_docs[i];
        string_set.insert(doc.external_id);
        string_set.insert(doc.path);
        string_set.insert(doc.kind);
        string_set.insert(doc.title);
        uint32_t tokens = 0;
        doc_term_freqs[i] = analyzer.term_freqs(doc.content, &tokens);
        doc_token_counts[i] = tokens;
        for (const auto& item : doc_term_freqs[i]) {
            string_set.insert(item.first);
            term_docs[item.first].emplace_back(static_cast<uint32_t>(i), item.second);
        }
    }
    StringPool pool;
    Status pool_status = pool.build(string_set);
    if (!pool_status.ok()) return pool_status;

    // ---- Section 64: IndexConfig ----
    double total_doc_tokens = 0.0;
    for (uint32_t t : doc_token_counts) total_doc_tokens += static_cast<double>(t);
    float avgdl = 1.0f;
    if (doc_count > 0 && total_doc_tokens > 0.0) {
        const double avg = total_doc_tokens / static_cast<double>(doc_count);
        if (std::isfinite(avg) && avg > 0.0) avgdl = static_cast<float>(avg);
    }
    if (!finite_float(avgdl) || avgdl <= 0.0f) avgdl = 1.0f;

    // ---- Sections 65 & 66: document records and content ----
    ByteWriter doc_table;
    ByteWriter content_blob;
    for (size_t i = 0; i < live_docs.size(); ++i) {
        const DocumentRecord& doc = *live_docs[i];
        if (doc.content.size() > static_cast<size_t>(UINT64_MAX)) {
            return err(ErrorCode::budget_exceeded, "document content too large");
        }
        const uint64_t content_off = content_blob.size();
        doc_table.u32(pool.id(doc.external_id));
        doc_table.u32(pool.id(doc.path));
        doc_table.u32(pool.id(doc.kind));
        doc_table.u32(pool.id(doc.title));
        doc_table.u64(fnv1a64(doc.external_id.data(), doc.external_id.size()));
        doc_table.u64(content_off);
        doc_table.u64(doc.content.size());
        doc_table.u32(doc_token_counts[i]);
        doc_table.u32(doc.flags);
        doc_table.u32(crc32c(doc.content.data(), doc.content.size()));
        doc_table.u32(0);
        doc_table.u64(0);
        if (!doc.content.empty()) content_blob.raw(doc.content.data(), doc.content.size());
    }

    // ---- Sections 67, 68, 69, 70: document-level BM25 index ----
    std::vector<ExportTermRef> terms;
    terms.reserve(term_docs.size());
    for (const auto& item : term_docs) {
        ExportTermRef t;
        t.token = item.first;
        t.hash = fnv1a64(t.token.data(), t.token.size());
        t.token_str = pool.id(t.token);
        t.postings = item.second;
        t.doc_freq = static_cast<uint32_t>(t.postings.size());
        t.posting_count = static_cast<uint32_t>(t.postings.size());
        terms.push_back(std::move(t));
    }
    std::sort(terms.begin(), terms.end(), [&byte_less](const ExportTermRef& a,
                                                       const ExportTermRef& b) {
        if (a.hash != b.hash) return a.hash < b.hash;
        return byte_less(a.token, b.token);
    });

    ByteWriter postings_blob;
    ByteWriter skip_blob;
    ByteWriter term_table;
    uint64_t total_skips = 0;
    uint64_t total_postings = 0;
    for (ExportTermRef& t : terms) {
        if (t.doc_freq == 0 || t.posting_count == 0) {
            return err(ErrorCode::internal_error, "exported term has no postings");
        }
        if (total_postings + t.posting_count > std::numeric_limits<uint32_t>::max()) {
            return err(ErrorCode::budget_exceeded, "posting count exceeds u32 field");
        }
        if (total_skips > std::numeric_limits<uint32_t>::max()) {
            return err(ErrorCode::budget_exceeded, "skip entry count exceeds u32 field");
        }
        t.skip_off = static_cast<uint32_t>(total_skips);
        const uint32_t block_size = cfg.posting_block_size;
        t.skip_count = static_cast<uint32_t>(
            (static_cast<uint64_t>(t.posting_count) + block_size - 1ULL) / block_size);
        if (total_skips + t.skip_count > std::numeric_limits<uint32_t>::max()) {
            return err(ErrorCode::budget_exceeded, "skip entry count exceeds u32 field");
        }
        if (postings_blob.size() > std::numeric_limits<uint32_t>::max()) {
            return err(ErrorCode::budget_exceeded, "postings section exceeds SkipRec block_off range");
        }
        t.postings_off = postings_blob.size();
        for (uint32_t start = 0; start < t.posting_count; start += block_size) {
            const uint32_t end = std::min<uint32_t>(t.posting_count, start + block_size);
            ByteWriter payload;
            for (uint32_t k = start; k < end; ++k) {
                const uint32_t doc_id = t.postings[k].first;
                const uint32_t tf = t.postings[k].second;
                if (tf == 0) return err(ErrorCode::internal_error, "zero term frequency");
                if (k == start) {
                    encode_uvarint(tf, payload.bytes);
                } else {
                    const uint32_t prev = t.postings[k - 1].first;
                    if (doc_id <= prev) {
                        return err(ErrorCode::internal_error, "postings doc ids not ascending");
                    }
                    encode_uvarint(static_cast<uint64_t>(doc_id) - prev, payload.bytes);
                    encode_uvarint(tf, payload.bytes);
                }
            }
            if (payload.size() > std::numeric_limits<uint16_t>::max()) {
                return err(ErrorCode::budget_exceeded, "posting block payload exceeds u16");
            }
            const uint32_t block_off = static_cast<uint32_t>(postings_blob.size());
            if ((block_off & 7u) != 0) {
                return err(ErrorCode::internal_error, "posting block offset not aligned");
            }
            const uint32_t first_doc = t.postings[start].first;
            const uint32_t last_doc = t.postings[end - 1].first;
            const uint32_t count = end - start;
            const uint16_t payload_bytes = static_cast<uint16_t>(payload.size());
            postings_blob.u32(first_doc);
            postings_blob.u32(last_doc);
            postings_blob.u16(static_cast<uint16_t>(count));
            postings_blob.u16(payload_bytes);
            postings_blob.u32(0);
            if (!payload.bytes.empty()) {
                postings_blob.raw(payload.bytes.data(), payload.bytes.size());
            }
            postings_blob.align_to(8, 0);
            skip_blob.u32(first_doc);
            skip_blob.u32(last_doc);
            skip_blob.u32(block_off);
            skip_blob.u16(static_cast<uint16_t>(count));
            skip_blob.u16(payload_bytes);
        }
        total_skips += t.skip_count;
        total_postings += t.posting_count;
        term_table.u64(t.hash);
        term_table.u32(t.token_str);
        term_table.u32(t.doc_freq);
        term_table.u32(t.posting_count);
        term_table.u32(t.skip_off);
        term_table.u32(t.skip_count);
        term_table.u32(0);
        term_table.u64(t.postings_off);
    }

    ByteWriter index_config;
    index_config.string_raw(std::string_view(kIndexConfigMagic, 4));
    index_config.u16(1);
    index_config.u16(3);
    index_config.u32(doc_count);
    index_config.u32(static_cast<uint32_t>(terms.size()));
    index_config.u32(static_cast<uint32_t>(total_postings));
    index_config.u32(0);  // tokenizer_crc
    index_config.f32(cfg.k1);
    index_config.f32(cfg.b);
    index_config.f32(avgdl);
    index_config.u32(doc_count);
    index_config.u64(postings_blob.size());
    index_config.u64(skip_blob.size());
    index_config.u32(cfg.posting_block_size);
    index_config.u32(0);

    struct MapEntryExport {
        uint32_t ext_str = 0;
        uint32_t doc_id = 0;
        uint64_t ext_hash = 0;
        std::string external_id;
    };
    std::vector<MapEntryExport> doc_map_entries;
    doc_map_entries.reserve(live_docs.size());
    for (uint32_t i = 0; i < live_docs.size(); ++i) {
        MapEntryExport e;
        e.external_id = live_docs[i]->external_id;
        e.ext_str = pool.id(e.external_id);
        e.doc_id = i;
        e.ext_hash = fnv1a64(e.external_id.data(), e.external_id.size());
        doc_map_entries.push_back(std::move(e));
    }
    std::sort(doc_map_entries.begin(), doc_map_entries.end(),
              [&byte_less](const MapEntryExport& a, const MapEntryExport& b) {
                  if (a.ext_hash != b.ext_hash) return a.ext_hash < b.ext_hash;
                  return byte_less(a.external_id, b.external_id);
              });
    ByteWriter doc_map;
    doc_map.string_raw(std::string_view(kDocMapMagic, 4));
    doc_map.u16(1);
    doc_map.u16(0);
    doc_map.u32(doc_count);
    doc_map.u32(0);
    for (const MapEntryExport& e : doc_map_entries) {
        doc_map.u32(e.ext_str);
        doc_map.u32(e.doc_id);
        doc_map.u64(e.ext_hash);
    }

    // ---- Extension 256: ChunkTable ----
    ByteWriter chunk_table;
    chunk_table.string_raw(std::string_view(kChunkTableMagic, 4));
    chunk_table.u16(1);
    chunk_table.u16(0);
    chunk_table.u32(static_cast<uint32_t>(all_chunks.size()));
    chunk_table.u32(0);
    chunk_table.u32(doc_count);
    chunk_table.u32(48);
    chunk_table.u64(0);
    for (const ExportChunkRef& ref : all_chunks) {
        const ChunkRecord& ch = *ref.rec;
        chunk_table.u32(ref.new_chunk_id);
        chunk_table.u32(ref.new_doc_id);
        chunk_table.u32(ch.ordinal);
        chunk_table.u32(ch.char_start);
        chunk_table.u32(ch.char_end);
        chunk_table.u32(ch.token_count);
        chunk_table.u32(ch.flags);
        chunk_table.u32(ch.content_crc32c);
        chunk_table.u64(0);
        chunk_table.u64(0);
    }

    // ---- Extension 257/258: embeddings ----
    const uint32_t dim = cfg.embedding_dimension;
    const uint64_t expected_data_bytes =
        static_cast<uint64_t>(all_chunks.size()) * static_cast<uint64_t>(dim) * sizeof(float);
    if (expected_data_bytes > kMaxSectionSize) {
        return err(ErrorCode::budget_exceeded, "embedding data exceeds qbin section limit");
    }
    ByteWriter embedding_data;
    embedding_data.bytes.reserve(static_cast<size_t>(expected_data_bytes));
    for (const ExportChunkRef& ref : all_chunks) {
        const std::vector<float>* vec = index.embedding_store().get(ref.rec->chunk_id);
        if (vec == nullptr || vec->size() != dim) {
            return err(ErrorCode::corrupt_data, "live chunk is missing its embedding");
        }
        for (float v : *vec) {
            if (!finite_float(v)) {
                return err(ErrorCode::corrupt_data, "embedding contains non-finite value");
            }
            embedding_data.f32(v);
        }
    }
    if (embedding_data.size() != expected_data_bytes) {
        return err(ErrorCode::internal_error, "embedding data size mismatch");
    }
    ByteWriter embedding_header;
    embedding_header.string_raw(std::string_view(kEmbeddingHeaderMagic, 4));
    embedding_header.u16(1);
    embedding_header.u16(0);
    embedding_header.u32(dim);
    embedding_header.u32(static_cast<uint32_t>(cfg.encoder_kind));
    embedding_header.u64(cfg.encoder_seed);
    embedding_header.u64(all_chunks.size());
    embedding_header.u64(embedding_data.size());
    embedding_header.u32(crc32c(embedding_data.bytes.data(), embedding_data.bytes.size()));
    embedding_header.u32(0);

    // ---- Extension 260/261: metadata table/data ----
    ByteWriter doc_meta_table;
    ByteWriter doc_meta_data;
    doc_meta_table.string_raw(std::string_view(kDocMetaTableMagic, 4));
    doc_meta_table.u16(1);
    doc_meta_table.u16(0);
    doc_meta_table.u32(doc_count);
    doc_meta_table.u32(24);
    doc_meta_table.u64(0);  // patched data_size
    doc_meta_table.u32(0);  // patched data_crc
    doc_meta_table.u32(0);
    const size_t data_size_patch_off = 16;
    for (uint32_t i = 0; i < doc_count; ++i) {
        const std::string& meta = live_docs[i]->metadata;
        if (meta.size() > static_cast<size_t>(UINT32_MAX)) {
            return err(ErrorCode::budget_exceeded, "document metadata exceeds u32 length");
        }
        const uint64_t off = doc_meta_data.size();
        const uint32_t len = static_cast<uint32_t>(meta.size());
        if (!meta.empty()) doc_meta_data.raw(meta.data(), meta.size());
        doc_meta_table.u64(off);
        doc_meta_table.u32(len);
        doc_meta_table.u32(0);
        doc_meta_table.u32(crc32c(meta.data(), meta.size()));
        doc_meta_table.u32(i);
    }
    doc_meta_table.patch_u64(data_size_patch_off, doc_meta_data.size());
    doc_meta_table.patch_u32(data_size_patch_off + 8,
                             crc32c(doc_meta_data.bytes.data(), doc_meta_data.bytes.size()));

    // ---- Extension 259: HybridManifest ----
    HybridManifest manifest;
    manifest.format_version = cfg.format_version;
    manifest.embedding_dimension = cfg.embedding_dimension;
    manifest.encoder_kind = static_cast<uint32_t>(cfg.encoder_kind);
    manifest.encoder_seed = cfg.encoder_seed;
    manifest.k1 = cfg.k1;
    manifest.b = cfg.b;
    manifest.lexical_weight = cfg.lexical_weight;
    manifest.neural_weight = cfg.neural_weight;
    manifest.fusion_mode = static_cast<uint32_t>(cfg.fusion_mode);
    manifest.rrf_k = cfg.rrf_k;
    manifest.chunk_max_chars = cfg.chunk_max_chars;
    manifest.chunk_overlap_chars = cfg.chunk_overlap_chars;
    manifest.posting_block_size = cfg.posting_block_size;
    manifest.analyzer = cfg.analyzer;
    manifest.max_documents = cfg.max_documents;
    manifest.max_chunks = cfg.max_chunks;
    manifest.max_tokens = cfg.max_tokens;
    manifest.max_index_bytes = cfg.max_index_bytes;
    manifest.generation = index.generation();
    manifest.state_hash = index.state_hash();
    manifest.doc_count = doc_count;
    manifest.chunk_count = static_cast<uint32_t>(all_chunks.size());
    manifest.term_count = static_cast<uint32_t>(terms.size());
    manifest.posting_count = static_cast<uint32_t>(total_postings);
    manifest.chunk_table_crc32c = crc32c(chunk_table.bytes.data(), chunk_table.bytes.size());
    manifest.embedding_header_crc32c =
        crc32c(embedding_header.bytes.data(), embedding_header.bytes.size());
    manifest.doc_meta_table_crc32c =
        crc32c(doc_meta_table.bytes.data(), doc_meta_table.bytes.size());
    manifest.doc_meta_data_crc32c =
        crc32c(doc_meta_data.bytes.data(), doc_meta_data.bytes.size());
    std::vector<uint8_t> manifest_payload;
    Status mst = encode_manifest(manifest, manifest_payload);
    if (!mst.ok()) return mst;

    // ---- Assemble section blobs and graph ----
    auto add_section = [&out_sections](uint32_t id, uint16_t kind, uint16_t flags,
                                       uint64_t count, uint32_t pv,
                                       std::vector<uint8_t> payload) {
        SectionBlob s;
        s.id = id;
        s.kind = kind;
        s.flags = flags;
        s.count = count;
        s.payload_version = pv;
        s.alignment = 64;
        s.payload = std::move(payload);
        out_sections.push_back(std::move(s));
    };
    add_section(kSectionStrings, kKindStrings, 0, pool.strings.size(), 1,
                make_strings_section(pool).payload);
    add_section(kSectionIndexConfig, kKindIndex, 0, 1, 1,
                std::move(index_config.bytes));
    add_section(kSectionIndexDocs, kKindIndex, 0, doc_count, 1,
                std::move(doc_table.bytes));
    add_section(kSectionIndexDocContent, kKindIndex, kSectionFlagBlob, 0, 1,
                std::move(content_blob.bytes));
    add_section(kSectionIndexTerms, kKindIndex, 0, terms.size(), 1,
                std::move(term_table.bytes));
    add_section(kSectionIndexPostings, kKindIndex, kSectionFlagBlob, 0, 1,
                std::move(postings_blob.bytes));
    add_section(kSectionIndexSkip, kKindIndex, 0, total_skips, 1,
                std::move(skip_blob.bytes));
    add_section(kSectionIndexDocMap, kKindIndex, 0, doc_count, 1,
                std::move(doc_map.bytes));
    add_section(kSectionChunkTable, kKindExtension, 0, all_chunks.size(), 1,
                std::move(chunk_table.bytes));
    add_section(kSectionEmbeddingHeader, kKindExtension, 0, 1, 1,
                std::move(embedding_header.bytes));
    add_section(kSectionEmbeddingData, kKindExtension, kSectionFlagBlob, 0, 1,
                std::move(embedding_data.bytes));
    add_section(kSectionHybridManifest, kKindExtension, 0, 1, 1,
                std::move(manifest_payload));
    add_section(kSectionDocMetaTable, kKindExtension, 0, doc_count, 1,
                std::move(doc_meta_table.bytes));
    add_section(kSectionDocMetaData, kKindExtension, kSectionFlagBlob, 0, 1,
                std::move(doc_meta_data.bytes));

    SectionBlob graph;
    build_graph_section(out_sections, graph);
    out_sections.push_back(std::move(graph));
    std::sort(out_sections.begin(), out_sections.end(),
              [](const SectionBlob& a, const SectionBlob& b) { return a.id < b.id; });
    return Status::success();
}

Status parse_hybrid_sections(const std::vector<SectionBlob>& sections, HybridIndex& out_index) {
    std::map<uint32_t, const SectionBlob*> by_id;
    for (const SectionBlob& s : sections) {
        if (by_id.find(s.id) != by_id.end()) return corrupt("duplicate section id");
        by_id[s.id] = &s;
    }
    const SectionBlob* s2 = nullptr;
    const SectionBlob* s5 = nullptr;
    const SectionBlob* s256 = nullptr;
    const SectionBlob* s257 = nullptr;
    const SectionBlob* s258 = nullptr;
    const SectionBlob* s259 = nullptr;
    const SectionBlob* s260 = nullptr;
    const SectionBlob* s261 = nullptr;
    Status st = find_section(by_id, kSectionStrings, s2);
    if (!st.ok()) return st;
    st = find_section(by_id, kSectionGraph, s5);
    if (!st.ok()) return st;
    st = find_section(by_id, kSectionChunkTable, s256);
    if (!st.ok()) return st;
    st = find_section(by_id, kSectionEmbeddingHeader, s257);
    if (!st.ok()) return st;
    st = find_section(by_id, kSectionEmbeddingData, s258);
    if (!st.ok()) return st;
    st = find_section(by_id, kSectionHybridManifest, s259);
    if (!st.ok()) return st;
    st = find_section(by_id, kSectionDocMetaTable, s260);
    if (!st.ok()) return st;
    st = find_section(by_id, kSectionDocMetaData, s261);
    if (!st.ok()) return st;

    st = validate_section_graph(*s5, sections);
    if (!st.ok()) return st;
    std::vector<std::string> strings;
    st = parse_string_pool_section(*s2, strings);
    if (!st.ok()) return st;

    HybridManifest manifest;
    st = decode_manifest_payload(s259->payload, manifest);
    if (!st.ok()) return st;
    HybridConfig cfg;
    cfg.format_version = manifest.format_version;
    cfg.embedding_dimension = manifest.embedding_dimension;
    cfg.encoder_kind = static_cast<EncoderKind>(manifest.encoder_kind);
    cfg.encoder_seed = manifest.encoder_seed;
    cfg.k1 = manifest.k1;
    cfg.b = manifest.b;
    cfg.lexical_weight = manifest.lexical_weight;
    cfg.neural_weight = manifest.neural_weight;
    cfg.fusion_mode = static_cast<FusionMode>(manifest.fusion_mode);
    cfg.rrf_k = manifest.rrf_k;
    cfg.chunk_max_chars = manifest.chunk_max_chars;
    cfg.chunk_overlap_chars = manifest.chunk_overlap_chars;
    cfg.posting_block_size = manifest.posting_block_size;
    cfg.analyzer = manifest.analyzer;
    cfg.max_documents = manifest.max_documents;
    cfg.max_chunks = manifest.max_chunks;
    cfg.max_tokens = manifest.max_tokens;
    cfg.max_index_bytes = manifest.max_index_bytes;
    st = validate_hybrid_config(cfg);
    if (!st.ok()) return st;

    ParsedStandardIndex parsed;
    st = parse_standard_index(by_id, strings, parsed);
    if (!st.ok()) return st;
    if (parsed.config.doc_count != manifest.doc_count ||
        parsed.config.term_count != manifest.term_count ||
        parsed.config.posting_count != manifest.posting_count) {
        return corrupt("manifest counts do not match standard index sections");
    }
    if (std::memcmp(&parsed.config.k1, &cfg.k1, sizeof(float)) != 0 ||
        std::memcmp(&parsed.config.b, &cfg.b, sizeof(float)) != 0 ||
        parsed.config.block_size != cfg.posting_block_size) {
        return corrupt("manifest BM25/block settings do not match IndexConfig");
    }
    if (s256->kind != kKindExtension || s256->payload_version != 1 ||
        s257->kind != kKindExtension || s257->payload_version != 1 ||
        s258->kind != kKindExtension || s258->payload_version != 1 ||
        s259->kind != kKindExtension || s259->payload_version != 1 ||
        s260->kind != kKindExtension || s260->payload_version != 1 ||
        s261->kind != kKindExtension || s261->payload_version != 1) {
        return corrupt("extension section kind/payload_version mismatch");
    }

    std::vector<DocumentRecord> docs(parsed.docs.size());
    for (size_t i = 0; i < parsed.docs.size(); ++i) {
        const StandardDoc& sd = parsed.docs[i];
        DocumentRecord& doc = docs[i];
        doc.doc_id = static_cast<uint32_t>(i);
        doc.external_id = sd.external_id;
        doc.path = sd.path;
        doc.kind = sd.kind;
        doc.title = sd.title;
        doc.content = sd.content;
        doc.metadata.clear();
        doc.external_hash = sd.external_hash;
        doc.content_hash = fnv1a64(doc.content.data(), doc.content.size());
        doc.flags = sd.flags;
        doc.token_count = 0;
        doc.alive = true;
        doc.chunk_ids.clear();
    }

    // ---- Parse ChunkTable (256) ----
    if (s256->payload.size() < 32) return corrupt("ChunkTable shorter than header");
    ByteReader cr(s256->payload);
    if (!read_exact_magic(cr, kChunkTableMagic, 4)) return corrupt("ChunkTable magic mismatch");
    uint16_t cver = 0, cflags = 0;
    uint32_t ccount = 0, creserved0 = 0, cdoc_count = 0, crec_size = 0;
    uint64_t creserved2 = 0;
    if (!cr.u16(cver) || !cr.u16(cflags) || !cr.u32(ccount) || !cr.u32(creserved0) ||
        !cr.u32(cdoc_count) || !cr.u32(crec_size) || !cr.u64(creserved2)) {
        return corrupt("truncated ChunkTable header");
    }
    if (cver != 1 || cflags != 0 || creserved0 != 0 || creserved2 != 0 ||
        crec_size != 48) {
        return corrupt("invalid ChunkTable header");
    }
    if (ccount != manifest.chunk_count || cdoc_count != manifest.doc_count ||
        cdoc_count != docs.size()) {
        return corrupt("ChunkTable count mismatch with manifest");
    }
    if (s256->count != ccount) return corrupt("ChunkTable directory count mismatch");
    uint64_t chunk_bytes = 0;
    if (!checked_mul_u64(ccount, 48, chunk_bytes) ||
        s256->payload.size() != 32ULL + chunk_bytes) {
        return corrupt("ChunkTable size mismatch");
    }
    std::vector<ChunkRecord> chunks(ccount);
    const Analyzer analyzer(cfg.analyzer);
    bool have_chunk = false;
    uint32_t prev_chunk_doc = 0;
    uint32_t prev_chunk_ordinal = 0;
    for (uint32_t i = 0; i < ccount; ++i) {
        uint32_t chunk_id = 0, doc_id = 0, ordinal = 0, char_start = 0, char_end = 0;
        uint32_t token_count = 0, flags = 0, content_crc = 0;
        uint64_t r0 = 0, r1 = 0;
        if (!cr.u32(chunk_id) || !cr.u32(doc_id) || !cr.u32(ordinal) ||
            !cr.u32(char_start) || !cr.u32(char_end) || !cr.u32(token_count) ||
            !cr.u32(flags) || !cr.u32(content_crc) || !cr.u64(r0) || !cr.u64(r1)) {
            return corrupt("truncated ChunkRec table");
        }
        if (r0 != 0 || r1 != 0) return corrupt("nonzero ChunkRec reserved field");
        if (chunk_id != i) return corrupt("ChunkRec ids are not dense");
        if (doc_id >= docs.size()) return corrupt("ChunkRec doc_id out of range");
        if (have_chunk) {
            if (doc_id < prev_chunk_doc ||
                (doc_id == prev_chunk_doc && ordinal <= prev_chunk_ordinal)) {
                return corrupt("ChunkTable not sorted by (doc_id, ordinal)");
            }
        }
        have_chunk = true;
        prev_chunk_doc = doc_id;
        prev_chunk_ordinal = ordinal;
        const std::string& content = docs[doc_id].content;
        if (char_start > char_end || char_end > content.size()) {
            return corrupt("ChunkRec character offsets out of bounds");
        }
        const uint32_t actual_crc = crc32c(content.data() + char_start, char_end - char_start);
        if (actual_crc != content_crc) return corrupt("ChunkRec content CRC32C mismatch");
        std::string ctext = content.substr(char_start, char_end - char_start);
        uint32_t actual_tokens = 0;
        analyzer.term_freqs(ctext, &actual_tokens);
        if (actual_tokens != token_count) {
            return corrupt("ChunkRec token_count does not match chunk text");
        }
        ChunkRecord& ch = chunks[i];
        ch.chunk_id = i;
        ch.doc_id = doc_id;
        ch.ordinal = ordinal;
        ch.char_start = char_start;
        ch.char_end = char_end;
        ch.token_count = token_count;
        ch.flags = flags;
        ch.content_crc32c = content_crc;
        ch.alive = true;
    }

    // ---- Parse EmbeddingHeader/Data (257/258) ----
    if (s257->payload.size() != 48) return corrupt("EmbeddingHeader must be 48 bytes");
    ByteReader er(s257->payload);
    if (!read_exact_magic(er, kEmbeddingHeaderMagic, 4)) {
        return corrupt("EmbeddingHeader magic mismatch");
    }
    uint16_t ever = 0, eflags = 0;
    uint32_t edim = 0, ekind = 0, edata_crc = 0, ereserved = 0;
    uint64_t eseed = 0, evectors = 0, edata_bytes = 0;
    if (!er.u16(ever) || !er.u16(eflags) || !er.u32(edim) || !er.u32(ekind) ||
        !er.u64(eseed) || !er.u64(evectors) || !er.u64(edata_bytes) ||
        !er.u32(edata_crc) || !er.u32(ereserved)) {
        return corrupt("truncated EmbeddingHeader");
    }
    if (ever != 1 || eflags != 0 || ereserved != 0) {
        return corrupt("invalid EmbeddingHeader header fields");
    }
    if (edim != cfg.embedding_dimension ||
        ekind != static_cast<uint32_t>(cfg.encoder_kind) || eseed != cfg.encoder_seed) {
        return corrupt("EmbeddingHeader does not match manifest config");
    }
    if (evectors != manifest.chunk_count || evectors != chunks.size()) {
        return corrupt("EmbeddingHeader vector_count mismatch");
    }
    uint64_t expected_emb_bytes = 0;
    if (!checked_mul_u64(evectors, edim, expected_emb_bytes) ||
        !checked_mul_u64(expected_emb_bytes, sizeof(float), expected_emb_bytes) ||
        edata_bytes != expected_emb_bytes || edata_bytes != s258->payload.size()) {
        return corrupt("EmbeddingHeader data_bytes mismatch");
    }
    if (edata_crc != crc32c(s258->payload.data(), s258->payload.size())) {
        return corrupt("EmbeddingData CRC32C mismatch");
    }
    std::map<uint32_t, std::vector<float>> embeddings;
    ByteReader embr(s258->payload);
    for (uint32_t i = 0; i < evectors; ++i) {
        std::vector<float> vec(edim);
        for (uint32_t j = 0; j < edim; ++j) {
            if (!embr.f32(vec[j])) return corrupt("truncated EmbeddingData");
            if (!finite_float(vec[j])) return corrupt("non-finite embedding value");
        }
        embeddings[i] = std::move(vec);
    }
    if (embr.remaining() != 0) return corrupt("trailing bytes in EmbeddingData");

    // ---- Parse DocMetaTable/Data (260/261) ----
    if (s260->payload.size() < 32) return corrupt("DocMetaTable shorter than header");
    ByteReader mr(s260->payload);
    if (!read_exact_magic(mr, kDocMetaTableMagic, 4)) {
        return corrupt("DocMetaTable magic mismatch");
    }
    uint16_t mver = 0, mflags = 0;
    uint32_t mcount = 0, mentry_size = 0, mdata_crc = 0, mreserved = 0;
    uint64_t mdata_size = 0;
    if (!mr.u16(mver) || !mr.u16(mflags) || !mr.u32(mcount) || !mr.u32(mentry_size) ||
        !mr.u64(mdata_size) || !mr.u32(mdata_crc) || !mr.u32(mreserved)) {
        return corrupt("truncated DocMetaTable header");
    }
    if (mver != 1 || mflags != 0 || mreserved != 0 || mentry_size != 24) {
        return corrupt("invalid DocMetaTable header");
    }
    if (mcount != manifest.doc_count || mcount != docs.size()) {
        return corrupt("DocMetaTable count mismatch");
    }
    if (s260->count != mcount) return corrupt("DocMetaTable directory count mismatch");
    uint64_t meta_bytes = 0;
    if (!checked_mul_u64(mcount, 24, meta_bytes) ||
        s260->payload.size() != 32ULL + meta_bytes) {
        return corrupt("DocMetaTable size mismatch");
    }
    if (mdata_size != s261->payload.size()) {
        return corrupt("DocMetaData data_size mismatch");
    }
    if (mdata_crc != crc32c(s261->payload.data(), s261->payload.size())) {
        return corrupt("DocMetaData CRC32C mismatch");
    }
    struct MetaInterval {
        uint64_t off = 0;
        uint64_t len = 0;
    };
    std::vector<MetaInterval> meta_intervals;
    meta_intervals.reserve(mcount);
    for (uint32_t i = 0; i < mcount; ++i) {
        uint64_t off = 0;
        uint32_t len = 0, flags = 0, crc = 0, doc_id = 0;
        if (!mr.u64(off) || !mr.u32(len) || !mr.u32(flags) || !mr.u32(crc) ||
            !mr.u32(doc_id)) {
            return corrupt("truncated DocMetaTable entry");
        }
        if (flags != 0 || doc_id != i) return corrupt("invalid DocMetaTable entry");
        if (off > s261->payload.size() || len > s261->payload.size() - off) {
            return corrupt("DocMetaTable slice out of bounds");
        }
        const uint8_t* ptr = s261->payload.data() + off;
        if (crc32c(ptr, len) != crc) return corrupt("DocMetaTable metadata CRC mismatch");
        docs[i].metadata = string_from_bytes(ptr, len);
        if (len > 0) meta_intervals.push_back(MetaInterval{off, len});
    }
    std::sort(meta_intervals.begin(), meta_intervals.end(),
              [](const MetaInterval& a, const MetaInterval& b) {
                  if (a.off != b.off) return a.off < b.off;
                  return a.len < b.len;
              });
    uint64_t prev_meta_end = 0;
    bool have_meta = false;
    for (const MetaInterval& iv : meta_intervals) {
        if (have_meta && iv.off < prev_meta_end) {
            return corrupt("DocMetaTable slices overlap");
        }
        prev_meta_end = iv.off + iv.len;
        have_meta = true;
    }

    if (manifest.chunk_table_crc32c !=
            crc32c(s256->payload.data(), s256->payload.size()) ||
        manifest.embedding_header_crc32c !=
            crc32c(s257->payload.data(), s257->payload.size()) ||
        manifest.doc_meta_table_crc32c !=
            crc32c(s260->payload.data(), s260->payload.size()) ||
        manifest.doc_meta_data_crc32c !=
            crc32c(s261->payload.data(), s261->payload.size())) {
        return corrupt("manifest auxiliary section CRC mismatch");
    }

    HybridIndex restored;
    st = restored.restore_state(cfg, std::move(docs), std::move(chunks),
                                std::move(embeddings), manifest.generation);
    if (!st.ok()) return st;
    if (restored.state_hash() != manifest.state_hash) {
        return corrupt("restored state hash does not match manifest");
    }
    out_index = std::move(restored);
    return Status::success();
}


constexpr uint32_t kMaxSectionAlignment = 1u << 20;
constexpr uint64_t kKnownFeatureBitsMask = (1ULL << 19) - 1ULL;
constexpr uint16_t kSectionFlagsKnownMask =
    kSectionFlagRequired | kSectionFlagBlob | kSectionFlagStreaming;

uint16_t expected_kind_impl(uint32_t id) noexcept {
    switch (id) {
        case 1:
            return 1;  // Meta
        case 2:
            return kKindStrings;
        case 3:
        case 4:
            return 18;  // Model configuration
        case 5:
        case 6:
        case 7:
        case 8:
        case 9:
            return kKindSectionGraph;  // Control / integrity / graph group
        case 16:
        case 17:
        case 18:
        case 19:
        case 20:
            return 3;  // Tokenizer
        case 32:
        case 33:
            return 4;  // Tensors
        case 34:
        case 35:
        case 36:
            return 10;  // Sparse tensors
        case 40:
        case 41:
        case 42:
        case 43:
            return 11;  // MoE
        case 48:
        case 49:
        case 50:
        case 51:
        case 52:
        case 53:
        case 54:
            return 5;  // Graph
        case 64:
        case 65:
        case 66:
        case 67:
        case 68:
        case 69:
        case 70:
        case 71:
            return kKindIndex;
        case 80:
        case 82:
        case 83:
        case 84:
            return 7;  // Pattern tables
        case 96:
        case 97:
        case 98:
        case 99:
        case 100:
        case 101:
        case 102:
        case 103:
            return 8;  // Reasoning / symbols
        case 104:
        case 105:
        case 106:
        case 107:
        case 108:
        case 109:
        case 110:
        case 111:
        case 112:
        case 113:
            return 15;  // Runtime caches
        case 120:
        case 121:
        case 122:
        case 123:
        case 124:
        case 125:
        case 126:
        case 127:
            return 16;  // Training state
        case 136:
        case 137:
        case 138:
            return 13;  // Adapters
        case 144:
        case 145:
        case 146:
            return 14;  // Fast weights
        case 152:
        case 153:
        case 154:
            return 12;  // Streaming / layout
        case 155:
        case 156:
        case 157:
            return 17;  // Execution descriptors
        case kSectionChunkTable:
        case kSectionEmbeddingHeader:
        case kSectionEmbeddingData:
        case kSectionHybridManifest:
        case kSectionDocMetaTable:
        case kSectionDocMetaData:
            return kKindExtension;
        default:
            return 0;
    }
}

bool supported_payload_version(uint32_t id, uint32_t pv) noexcept {
    if (pv == 0) return false;
    const uint16_t kind = expected_kind_impl(id);
    if (kind == 0) return true;  // optional future/experimental section
    if (id == 32 || id == 33 || id == 48 || id == 49) {
        return pv == 1 || pv == 2;
    }
    return pv == 1;
}

Status validate_section_descriptor(const SectionBlob& s, ErrorCode code) {
    if (s.id == 0) {
        return Status::failure(code, "section id 0 is reserved");
    }
    if (s.kind == 0) {
        return Status::failure(code, "section " + std::to_string(s.id) +
                                         " has invalid kind 0");
    }
    const uint16_t expected = expected_kind_impl(s.id);
    if (expected != 0 && s.kind != expected) {
        return Status::failure(code, "section " + std::to_string(s.id) +
                                         " has wrong kind " + std::to_string(s.kind));
    }
    if ((s.flags & ~kSectionFlagsKnownMask) != 0) {
        return Status::failure(code, "section " + std::to_string(s.id) +
                                         " has reserved flag bits set");
    }
    if (!supported_payload_version(s.id, s.payload_version)) {
        return Status::failure(ErrorCode::unsupported_version,
                               "section " + std::to_string(s.id) +
                                   " has unsupported payload_version");
    }
    if (expected == 0 && (s.flags & kSectionFlagRequired) != 0) {
        return Status::failure(ErrorCode::unsupported_version,
                               "unknown REQUIRED section " + std::to_string(s.id));
    }
    if (!is_power_of_two(s.alignment) ||
        s.alignment < 64 || s.alignment > kMaxSectionAlignment) {
        return Status::failure(code, "section " + std::to_string(s.id) +
                                         " alignment must be a power of two in [64, 2^20]");
    }
    if (s.payload.size() > kMaxSectionSize) {
        return Status::failure(ErrorCode::budget_exceeded,
                               "section " + std::to_string(s.id) +
                                   " exceeds qbin section size limit");
    }
    return Status::success();
}

uint64_t feature_bits_impl(const std::vector<SectionBlob>& sections) noexcept {
    uint64_t bits = 0;
    for (const SectionBlob& s : sections) {
        const uint32_t id = s.id;
        if (id == 1 || id == 3 || id == 4) bits |= 1ULL << 0;
        if (id == 2) bits |= 1ULL << 1;
        if (id >= 16 && id <= 20) bits |= 1ULL << 2;
        if (id >= 32 && id <= 36) bits |= 1ULL << 3;
        if (id >= 48 && id <= 54) bits |= 1ULL << 4;
        if (id >= 64 && id <= 71) bits |= 1ULL << 5;
        if (id >= 80 && id <= 84) bits |= 1ULL << 6;
        if (id >= 96 && id <= 103) bits |= 1ULL << 7;
        if (id >= 5 && id <= 9) bits |= 1ULL << 8;
        if (id >= 34 && id <= 36) bits |= 1ULL << 9;
        if (id >= 40 && id <= 43) bits |= 1ULL << 10;
        if (id >= 152 && id <= 154) bits |= 1ULL << 11;
        if (id >= 136 && id <= 138) bits |= 1ULL << 12;
        if (id >= 144 && id <= 146) bits |= 1ULL << 13;
        if (id >= 104 && id <= 113) bits |= 1ULL << 14;
        if (id >= 120 && id <= 127) bits |= 1ULL << 15;
        if (id >= 155 && id <= 157) bits |= 1ULL << 16;
        if (id == 3 || id == 4) bits |= 1ULL << 17;
        if (id >= 6 && id <= 8) bits |= 1ULL << 18;
    }
    return bits;
}

bool range_is_zero(const std::vector<uint8_t>& bytes, uint64_t from, uint64_t to) noexcept {
    if (to < from || to > bytes.size()) return false;
    for (uint64_t i = from; i < to; ++i) {
        if (bytes[static_cast<size_t>(i)] != 0) return false;
    }
    return true;
}

SectionBlob* find_mut_section(std::vector<SectionBlob>& sections, uint32_t id) noexcept {
    for (SectionBlob& s : sections) {
        if (s.id == id) return &s;
    }
    return nullptr;
}

}  // namespace


Status QbinCodec::hybrid_index_to_sections(const HybridIndex& index,
                                           std::vector<SectionBlob>& out_sections) {
    return build_hybrid_sections(index, out_sections);
}

Status QbinCodec::hybrid_index_from_sections(const std::vector<SectionBlob>& sections,
                                             HybridIndex& out_index) {
    return parse_hybrid_sections(sections, out_index);
}

Status QbinCodec::encode_qbin_v3_bytes(const std::vector<SectionBlob>& sections,
                                       std::vector<uint8_t>& out_bytes) {
    out_bytes.clear();
    if (sections.size() > kMaxSections) {
        return err(ErrorCode::budget_exceeded, "section count exceeds qbin limit");
    }
    if (sections.empty()) {
        return err(ErrorCode::invalid_argument, "qbin v3 requires Strings and SectionGraph");
    }

    std::vector<const SectionBlob*> ordered;
    ordered.reserve(sections.size());
    std::set<uint32_t> ids;
    for (const SectionBlob& s : sections) {
        Status st = validate_section_descriptor(s, ErrorCode::invalid_argument);
        if (!st.ok()) return st;
        if (!ids.insert(s.id).second) {
            return err(ErrorCode::duplicate,
                       "duplicate section id " + std::to_string(s.id));
        }
        ordered.push_back(&s);
    }
    std::sort(ordered.begin(), ordered.end(),
              [](const SectionBlob* a, const SectionBlob* b) { return a->id < b->id; });

    const SectionBlob* strings = nullptr;
    const SectionBlob* graph = nullptr;
    bool has_streaming_plan = false;
    bool has_fused_plans = false;
    for (const SectionBlob* s : ordered) {
        if (s->id == kSectionStrings) strings = s;
        if (s->id == kSectionGraph) graph = s;
        if (s->id == 152) has_streaming_plan = true;
        if (s->id == 156) has_fused_plans = true;
        if (s->id == 7) {
            return err(ErrorCode::unsupported_version,
                       "signed qbin v3 files are not produced by this codec");
        }
    }
    if (strings == nullptr) {
        return err(ErrorCode::invalid_argument, "qbin v3 requires section 2 Strings");
    }
    if (graph == nullptr) {
        return err(ErrorCode::invalid_argument, "qbin v3 requires section 5 SectionGraph");
    }
    if ((graph->flags & kSectionFlagRequired) == 0) {
        return err(ErrorCode::invalid_argument, "section 5 must have REQUIRED flag");
    }

    std::vector<std::string> strings_check;
    Status st = parse_string_pool_section(*strings, strings_check);
    if (!st.ok()) return st;
    st = validate_section_graph(*graph, sections);
    if (!st.ok()) return st;

    const uint64_t dir_size = static_cast<uint64_t>(ordered.size()) * kDirectoryEntrySize;
    uint64_t first_section_offset = 0;
    if (!align_up_u64(kHeaderSize + dir_size, 64, first_section_offset)) {
        return err(ErrorCode::internal_error, "first section offset overflow");
    }

    struct Placement {
        const SectionBlob* section = nullptr;
        uint64_t offset = 0;
        uint32_t crc32c = 0;
        uint32_t crc32 = 0;
    };
    std::vector<Placement> placements;
    placements.reserve(ordered.size());
    uint64_t cursor = first_section_offset;
    for (const SectionBlob* s : ordered) {
        uint64_t offset = 0;
        if (!align_up_u64(cursor, s->alignment, offset)) {
            return err(ErrorCode::budget_exceeded, "section offset overflow");
        }
        const uint64_t size = static_cast<uint64_t>(s->payload.size());
        if (offset > kMaxFileSize || size > kMaxFileSize - offset) {
            return err(ErrorCode::budget_exceeded, "qbin file exceeds size limit");
        }
        uint64_t end = 0;
        if (!checked_add_u64(offset, size, end)) {
            return err(ErrorCode::budget_exceeded, "section end overflow");
        }
        Placement p;
        p.section = s;
        p.offset = offset;
        p.crc32c = crc32c(s->payload.data(), s->payload.size());
        p.crc32 = crc32(s->payload.data(), s->payload.size());
        placements.push_back(p);
        cursor = end;
    }
    uint64_t footer_offset = 0;
    if (!align_up_u64(cursor, 64, footer_offset) ||
        footer_offset > kMaxFileSize - kFooterSize) {
        return err(ErrorCode::budget_exceeded, "qbin file exceeds size limit");
    }
    const uint64_t file_size = footer_offset + kFooterSize;

    ByteWriter directory;
    for (const Placement& p : placements) {
        const SectionBlob& s = *p.section;
        directory.u32(s.id);
        directory.u16(s.kind);
        directory.u16(s.flags);
        directory.u64(p.offset);
        directory.u64(static_cast<uint64_t>(s.payload.size()));
        directory.u64(s.count);
        directory.u32(p.crc32c);
        directory.u32(p.crc32);
        directory.u32(s.alignment);
        directory.u32(s.payload_version);
        directory.u64(0);
        directory.u64(0);
    }
    if (directory.size() != dir_size) {
        return err(ErrorCode::internal_error, "directory size mismatch");
    }
    const uint32_t directory_crc = crc32c(directory.bytes.data(), directory.bytes.size());
    const uint32_t header_flags =
        kHeaderFlagsV3 | (has_streaming_plan ? (1u << 6) : 0u) |
        (has_fused_plans ? (1u << 7) : 0u);
    const uint64_t feature_bits = feature_bits_impl(sections);

    ByteWriter header;
    header.string_raw(std::string_view(kQbinMagic, 8));
    header.u16(3);
    header.u16(0);
    header.u32(kHeaderSize);
    header.u32(static_cast<uint32_t>(ordered.size()));
    header.u32(header_flags);
    header.u32(1);
    header.u32(0);  // header_crc32c placeholder
    header.u64(128);
    header.u64(dir_size);
    header.u32(directory_crc);
    header.u32(0);
    header.u64(file_size);
    header.u64(footer_offset);
    header.u64(0);  // created_unix = 0 for deterministic builds
    header.u64(feature_bits);
    header.u64(first_section_offset);
    header.u64(0);
    header.u64(0);
    header.u64(0);
    header.u64(0);
    if (header.size() != kHeaderSize) {
        return err(ErrorCode::internal_error, "header size mismatch");
    }
    const uint32_t header_crc = crc32c(header.bytes.data(), header.bytes.size());
    header.patch_u32(28, header_crc);

    ByteWriter footer;
    footer.string_raw(std::string_view(kFooterMagic, 8));
    footer.u32(kFooterSize);
    footer.u32(1);
    footer.u64(128);
    footer.u64(dir_size);
    footer.u32(directory_crc);
    footer.u32(0);  // footer_crc32c placeholder
    footer.u64(file_size);
    footer.u32(0);  // file_crc32c placeholder
    footer.u32(0);
    footer.string_raw(std::string_view(kEndMagic, 8));
    if (footer.size() != kFooterSize) {
        return err(ErrorCode::internal_error, "footer size mismatch");
    }

    std::vector<uint8_t> bytes(static_cast<size_t>(file_size), 0);
    std::memcpy(bytes.data(), header.bytes.data(), header.bytes.size());
    std::memcpy(bytes.data() + kHeaderSize, directory.bytes.data(), directory.bytes.size());
    for (const Placement& p : placements) {
        if (!p.section->payload.empty()) {
            std::memcpy(bytes.data() + static_cast<size_t>(p.offset),
                        p.section->payload.data(), p.section->payload.size());
        }
    }
    const uint32_t file_crc =
        crc32c(bytes.data(), static_cast<size_t>(footer_offset));
    footer.patch_u32(48, file_crc);
    const uint32_t footer_crc = crc32c(footer.bytes.data(), footer.bytes.size());
    footer.patch_u32(36, footer_crc);
    std::memcpy(bytes.data() + static_cast<size_t>(footer_offset),
                footer.bytes.data(), footer.bytes.size());
    out_bytes = std::move(bytes);
    return Status::success();
}

Status QbinCodec::decode_qbin_v3_bytes(const std::vector<uint8_t>& bytes,
                                       std::vector<SectionBlob>& out_sections) {
    out_sections.clear();
    if (bytes.size() < kHeaderSize + kFooterSize) {
        return corrupt("qbin file shorter than header plus footer");
    }
    if (bytes.size() > kMaxFileSize) {
        return err(ErrorCode::budget_exceeded, "qbin file exceeds size limit");
    }

    ByteReader hr(bytes.data(), kHeaderSize);
    if (!read_exact_magic(hr, kQbinMagic, 8)) return corrupt("qbin header magic mismatch");
    uint16_t major = 0, minor = 0;
    uint32_t header_size = 0, section_count = 0, flags = 0, checksum_alg = 0;
    uint32_t header_crc = 0, directory_crc = 0, reserved0 = 0;
    uint64_t directory_offset = 0, directory_size = 0;
    uint64_t file_size = 0, footer_offset = 0, created_unix = 0;
    uint64_t feature_bits = 0, first_section_offset = 0;
    uint64_t reserved1 = 0, reserved2 = 0, reserved3 = 0, reserved4 = 0;
    if (!hr.u16(major) || !hr.u16(minor) || !hr.u32(header_size) ||
        !hr.u32(section_count) || !hr.u32(flags) || !hr.u32(checksum_alg) ||
        !hr.u32(header_crc) || !hr.u64(directory_offset) ||
        !hr.u64(directory_size) || !hr.u32(directory_crc) || !hr.u32(reserved0) ||
        !hr.u64(file_size) || !hr.u64(footer_offset) || !hr.u64(created_unix) ||
        !hr.u64(feature_bits) || !hr.u64(first_section_offset) ||
        !hr.u64(reserved1) || !hr.u64(reserved2) || !hr.u64(reserved3) ||
        !hr.u64(reserved4)) {
        return corrupt("truncated qbin header");
    }
    if (major != 3 || minor != 0) return err(ErrorCode::unsupported_version, "unsupported qbin version");
    if (header_size != kHeaderSize) return corrupt("qbin header_size mismatch");
    if (checksum_alg != 1) return err(ErrorCode::unsupported_version, "unsupported checksum algorithm");
    if (section_count > kMaxSections) return err(ErrorCode::budget_exceeded, "section count exceeds limit");
    if (reserved0 != 0 || reserved1 != 0 || reserved2 != 0 || reserved3 != 0 || reserved4 != 0) {
        return corrupt("nonzero reserved field in qbin header");
    }
    if ((flags & ~0xFFu) != 0) {
        return err(ErrorCode::unsupported_version, "unknown qbin header flag bits");
    }
    const uint32_t required_flags = (1u << 0) | (1u << 1) | (1u << 4);
    if ((flags & required_flags) != required_flags) {
        return corrupt("qbin header missing required LE/ZERO_COPY/HAS_SECTION_GRAPH flags");
    }
    if ((feature_bits & ~kKnownFeatureBitsMask) != 0) {
        return err(ErrorCode::unsupported_version, "reserved header feature_bits set");
    }
    if (crc_with_zero_field(bytes.data(), kHeaderSize, 28) != header_crc) {
        return corrupt("qbin header CRC32C mismatch");
    }
    if (directory_offset != 128) return corrupt("qbin directory_offset must be 128");
    if (section_count > std::numeric_limits<uint32_t>::max()) {
        return corrupt("section_count overflow");
    }
    const uint64_t expected_dir_size = static_cast<uint64_t>(section_count) * kDirectoryEntrySize;
    if (directory_size != expected_dir_size) return corrupt("qbin directory_size mismatch");
    if (file_size != bytes.size()) return corrupt("qbin file_size does not match input size");
    if (file_size < kHeaderSize + kFooterSize) return corrupt("invalid qbin file_size");
    if (footer_offset != file_size - kFooterSize) return corrupt("qbin footer_offset mismatch");
    if (footer_offset < 128) return corrupt("qbin footer_offset inside header");
    if (directory_size > footer_offset - 128) return corrupt("qbin directory extends past footer");
    uint64_t expected_first = 0;
    if (!align_up_u64(kHeaderSize + directory_size, 64, expected_first) ||
        first_section_offset != expected_first) {
        return corrupt("qbin first_section_offset mismatch");
    }
    if (first_section_offset > footer_offset) return corrupt("qbin sections start past footer");

    const uint8_t* footer_ptr = bytes.data() + static_cast<size_t>(footer_offset);
    ByteReader fr(footer_ptr, kFooterSize);
    if (!read_exact_magic(fr, kFooterMagic, 8)) return corrupt("qbin footer magic mismatch");
    uint32_t footer_size = 0, footer_checksum_alg = 0, footer_dir_crc = 0, footer_crc = 0;
    uint32_t file_crc = 0, footer_reserved = 0;
    uint64_t footer_dir_offset = 0, footer_dir_size = 0, footer_file_size = 0;
    if (!fr.u32(footer_size) || !fr.u32(footer_checksum_alg) ||
        !fr.u64(footer_dir_offset) || !fr.u64(footer_dir_size) ||
        !fr.u32(footer_dir_crc) || !fr.u32(footer_crc) || !fr.u64(footer_file_size) ||
        !fr.u32(file_crc) || !fr.u32(footer_reserved)) {
        return corrupt("truncated qbin footer");
    }
    if (!read_exact_magic(fr, kEndMagic, 8)) return corrupt("qbin end magic mismatch");
    if (footer_size != kFooterSize || footer_checksum_alg != 1 ||
        footer_reserved != 0 || footer_dir_offset != directory_offset ||
        footer_dir_size != directory_size || footer_dir_crc != directory_crc ||
        footer_file_size != file_size) {
        return corrupt("qbin footer copies/fields mismatch");
    }
    if (crc_with_zero_field(footer_ptr, kFooterSize, 36) != footer_crc) {
        return corrupt("qbin footer CRC32C mismatch");
    }
    if (crc32c(bytes.data(), static_cast<size_t>(footer_offset)) != file_crc) {
        return corrupt("qbin file CRC32C mismatch");
    }
    const uint8_t* dir_ptr = bytes.data() + 128;
    if (crc32c(dir_ptr, static_cast<size_t>(directory_size)) != directory_crc) {
        return corrupt("qbin directory CRC32C mismatch");
    }

    ByteReader dir_reader(dir_ptr, static_cast<size_t>(directory_size));
    std::set<uint32_t> seen_ids;
    uint64_t cursor = first_section_offset;
    uint64_t prev_offset = 0;
    bool have_prev = false;
    out_sections.reserve(section_count);
    for (uint32_t i = 0; i < section_count; ++i) {
        SectionBlob s;
        uint32_t stored_crc32c = 0, stored_crc32 = 0;
        uint64_t offset = 0, size = 0;
        uint64_t r0 = 0, r1 = 0;
        if (!dir_reader.u32(s.id) || !dir_reader.u16(s.kind) || !dir_reader.u16(s.flags) ||
            !dir_reader.u64(offset) || !dir_reader.u64(size) || !dir_reader.u64(s.count) ||
            !dir_reader.u32(stored_crc32c) || !dir_reader.u32(stored_crc32) ||
            !dir_reader.u32(s.alignment) || !dir_reader.u32(s.payload_version) ||
            !dir_reader.u64(r0) || !dir_reader.u64(r1)) {
            return corrupt("truncated qbin directory entry");
        }
        if (r0 != 0 || r1 != 0) return corrupt("nonzero reserved field in directory entry");
        Status st = validate_section_descriptor(s, ErrorCode::corrupt_data);
        if (!st.ok()) return st;
        if (!seen_ids.insert(s.id).second) {
            return corrupt("duplicate section id " + std::to_string(s.id));
        }
        if (have_prev && offset < prev_offset) {
            return corrupt("qbin directory not sorted by ascending offset");
        }
        const uint64_t align = std::max<uint64_t>(64, s.alignment);
        if ((offset % align) != 0) return corrupt("section offset not aligned");
        if (offset < first_section_offset) return corrupt("section starts inside header/directory");
        if (offset > footer_offset) return corrupt("section offset past footer");
        if (size > footer_offset - offset) return corrupt("section payload extends past footer");
        if (offset < cursor) return corrupt("section payloads overlap");
        if (!range_is_zero(bytes, cursor, offset)) {
            return corrupt("nonzero padding before section");
        }
        uint64_t end = 0;
        if (!checked_add_u64(offset, size, end)) return corrupt("section end overflow");
        const uint8_t* payload = bytes.data() + static_cast<size_t>(offset);
        if (crc32c(payload, static_cast<size_t>(size)) != stored_crc32c ||
            crc32(payload, static_cast<size_t>(size)) != stored_crc32) {
            return corrupt("section CRC mismatch for section " + std::to_string(s.id));
        }
        s.payload.assign(payload, payload + static_cast<size_t>(size));
        out_sections.push_back(std::move(s));
        cursor = end;
        prev_offset = offset;
        have_prev = true;
    }
    uint64_t expected_footer = 0;
    if (!align_up_u64(cursor, 64, expected_footer) || expected_footer != footer_offset) {
        return corrupt("footer_offset does not equal align64(last section end)");
    }
    if (!range_is_zero(bytes, cursor, footer_offset)) {
        return corrupt("nonzero padding before footer");
    }

    SectionBlob* strings = find_mut_section(out_sections, kSectionStrings);
    SectionBlob* graph = find_mut_section(out_sections, kSectionGraph);
    if (strings == nullptr) return corrupt("qbin v3 missing required section 2 Strings");
    if (graph == nullptr) return corrupt("qbin v3 missing required section 5 SectionGraph");
    if ((graph->flags & kSectionFlagRequired) == 0) {
        return corrupt("section 5 SectionGraph must have REQUIRED flag");
    }
    std::vector<std::string> strings_check;
    Status st = parse_string_pool_section(*strings, strings_check);
    if (!st.ok()) return st;
    st = validate_section_graph(*graph, out_sections);
    if (!st.ok()) return st;

    const bool has_signed = (flags & (1u << 5)) != 0 ||
                            find_mut_section(out_sections, 7) != nullptr;
    if (has_signed) {
        return err(ErrorCode::unsupported_version,
                   "signed qbin v3 files are not authenticated by this codec");
    }
    const bool has_streaming_plan = find_mut_section(out_sections, 152) != nullptr;
    const bool has_fused_plans = find_mut_section(out_sections, 156) != nullptr;
    if (((flags & (1u << 6)) != 0) != has_streaming_plan) {
        return corrupt("STREAMING_PLAN header flag does not match section 152 presence");
    }
    if (((flags & (1u << 7)) != 0) != has_fused_plans) {
        return corrupt("FUSED_PLANS header flag does not match section 156 presence");
    }
    (void)created_unix;
    return Status::success();
}

Status QbinCodec::write_qbin_v3_file(const std::string& path,
                                     const std::vector<SectionBlob>& sections) {
    std::vector<uint8_t> bytes;
    Status st = encode_qbin_v3_bytes(sections, bytes);
    if (!st.ok()) return st;
    return write_file_atomic(path, bytes);
}

Status QbinCodec::read_qbin_v3_file(const std::string& path,
                                    std::vector<SectionBlob>& out_sections) {
    std::vector<uint8_t> bytes;
    Status st = read_file_bytes(path, bytes);
    if (!st.ok()) return st;
    return decode_qbin_v3_bytes(bytes, out_sections);
}

Status QbinCodec::export_sections(const HybridIndex& index,
                                  std::vector<SectionBlob>& out_sections) {
    return hybrid_index_to_sections(index, out_sections);
}

Status QbinCodec::import_sections(const std::vector<SectionBlob>& sections,
                                  HybridIndex& out_index) {
    return hybrid_index_from_sections(sections, out_index);
}

Status QbinCodec::save_snapshot_bytes(const HybridIndex& index,
                                      std::vector<uint8_t>& out_bytes) {
    out_bytes.clear();
    std::vector<SectionBlob> sections;
    Status st = hybrid_index_to_sections(index, sections);
    if (!st.ok()) return st;
    return encode_qbin_v3_bytes(sections, out_bytes);
}

Status QbinCodec::load_snapshot_bytes(const std::vector<uint8_t>& bytes,
                                      HybridIndex& out_index) {
    std::vector<SectionBlob> sections;
    Status st = decode_qbin_v3_bytes(bytes, sections);
    if (!st.ok()) return st;
    return hybrid_index_from_sections(sections, out_index);
}

Status QbinCodec::save_snapshot(const HybridIndex& index, const std::string& path) {
    std::vector<uint8_t> bytes;
    Status st = save_snapshot_bytes(index, bytes);
    if (!st.ok()) return st;
    return write_file_atomic(path, bytes);
}

Status QbinCodec::load_snapshot(const std::string& path, HybridIndex& out_index) {
    std::vector<uint8_t> bytes;
    Status st = read_file_bytes(path, bytes);
    if (!st.ok()) return st;
    return load_snapshot_bytes(bytes, out_index);
}

Status QbinCodec::parse_manifest(const SectionBlob& manifest_section,
                                 HybridManifest& out_manifest) {
    if (manifest_section.id != kSectionHybridManifest ||
        manifest_section.kind != kKindExtension ||
        manifest_section.payload_version != 1) {
        return corrupt("section 259 is not a v1 extension HybridManifest");
    }
    return decode_manifest_payload(manifest_section.payload, out_manifest);
}

uint16_t QbinCodec::expected_kind(uint32_t section_id) noexcept {
    return expected_kind_impl(section_id);
}

uint64_t QbinCodec::feature_bits_for_sections(const std::vector<SectionBlob>& sections) noexcept {
    return feature_bits_impl(sections);
}

}  // namespace qwan::ingest
