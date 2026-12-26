#include "qbin_emitter.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <ctime>
#include <limits>
#include <map>
#include <set>
#include <string>
#include <utility>

#include "checksum.hpp"
#include "graph_serializer.hpp"
#include "manifest.hpp"
#include "tensor_placer.hpp"

namespace qwan {
namespace compiler {
namespace backend {

// ---------------------------------------------------------------------------
// StringInterner
// ---------------------------------------------------------------------------
StringInterner::StringInterner() { pending_.push_back(std::string()); }

void StringInterner::add(const std::string& value) { pending_.push_back(value); }

void StringInterner::addBytes(const std::uint8_t* data, std::size_t size) {
    pending_.emplace_back(reinterpret_cast<const char*>(data), size);
}

void StringInterner::addBytes(const std::vector<std::uint8_t>& bytes) {
    if (bytes.empty()) {
        pending_.push_back(std::string());
    } else {
        pending_.emplace_back(reinterpret_cast<const char*>(bytes.data()),
                              bytes.size());
    }
}

void StringInterner::finalize() {
    std::sort(pending_.begin(), pending_.end(),
              [](const std::string& a, const std::string& b) {
                  return bytesLess(a, b);
              });
    pending_.erase(std::unique(pending_.begin(), pending_.end()), pending_.end());

    strings_ = pending_;
    pending_.clear();
    offsets_.clear();
    hashes_.clear();
    data_.clear();
    index_.clear();
    offsets_.reserve(strings_.size());
    hashes_.reserve(strings_.size());

    std::uint64_t off = 0;
    for (const std::string& s : strings_) {
        offsets_.push_back(off);
        hashes_.push_back(crc32c(s.data(), s.size()));
        data_.insert(data_.end(),
                     reinterpret_cast<const std::uint8_t*>(s.data()),
                     reinterpret_cast<const std::uint8_t*>(s.data()) + s.size());
        off += s.size();
    }
    for (std::size_t i = 0; i < strings_.size(); ++i) {
        index_.emplace(strings_[i], static_cast<std::uint32_t>(i));
    }
    finalized_ = true;
}

std::uint32_t StringInterner::idOf(const std::string& value) const {
    if (!finalized_) return UINT32_MAX;
    auto it = index_.find(value);
    if (it == index_.end()) return UINT32_MAX;
    return it->second;
}

std::uint32_t StringInterner::idOfBytes(const std::uint8_t* data,
                                        std::size_t size) const {
    std::string s;
    if (size != 0) s.assign(reinterpret_cast<const char*>(data), size);
    return idOf(s);
}

// ---------------------------------------------------------------------------
// Section registry (qbin v2 section 7)
// ---------------------------------------------------------------------------
std::uint16_t sectionKind(std::uint32_t id) {
    if (id == 1) return 1;
    if (id == 2) return 2;
    if (id >= 16 && id <= 19) return 3;
    if (id == 32 || id == 33) return 4;
    if (id >= 48 && id <= 52) return 5;
    if (id >= 64 && id <= 70) return 6;
    if (id == 80 || id == 82 || id == 83 || id == 84) return 7;
    if (id >= 96 && id <= 103) return 8;
    return 0;
}

const char* sectionKindName(std::uint16_t kind) {
    switch (kind) {
        case 1: return "Meta";
        case 2: return "Strings";
        case 3: return "Tokenizer";
        case 4: return "Tensors";
        case 5: return "Graph";
        case 6: return "Index";
        case 7: return "Patterns";
        case 8: return "Reasoning";
        default: return "Unknown";
    }
}

const char* sectionName(std::uint32_t id) {
    switch (id) {
        case 1: return "Meta";
        case 2: return "Strings";
        case 16: return "TokenizerConfig";
        case 17: return "TokenizerVocab";
        case 18: return "TokenizerMerges";
        case 19: return "TokenizerScores";
        case 32: return "TensorDirectory";
        case 33: return "TensorData";
        case 48: return "GraphMeta";
        case 49: return "GraphNodes";
        case 50: return "GraphEdges";
        case 51: return "GraphAttrs";
        case 52: return "GraphAttrData";
        case 64: return "IndexConfig";
        case 65: return "IndexDocs";
        case 66: return "IndexDocContent";
        case 67: return "IndexTerms";
        case 68: return "IndexPostings";
        case 69: return "IndexSkip";
        case 70: return "IndexDocMap";
        case 80: return "PatternTable";
        case 82: return "Aliases";
        case 83: return "Pins";
        case 84: return "Cues";
        case 96: return "Symbols";
        case 97: return "SymbolEdgeOff";
        case 98: return "SymbolEdges";
        case 99: return "Rules";
        case 100: return "RuleConds";
        case 101: return "EvidenceLinks";
        case 102: return "TypeSchema";
        case 103: return "IntentSeeds";
        default: return "Unknown";
    }
}

bool isKnownSectionId(std::uint32_t id) {
    return sectionKind(id) != 0;
}

namespace {

struct SectionBuf {
    std::uint32_t id = 0;
    std::uint16_t kind = 0;
    std::uint16_t flags = 0;
    std::uint32_t alignment = 64;
    std::uint32_t payload_version = 1;
    std::uint64_t count = 0;
    std::vector<std::uint8_t> payload;
};

struct MetaPatch {
    std::size_t payload_offset = 0; // offset of value_a field inside meta payload
    std::uint32_t string_id = 0;
};

std::uint64_t align64(std::uint64_t v) { return (v + 63u) & ~63ull; }

bool isPowerOfTwo(std::uint64_t v) { return v != 0 && (v & (v - 1)) == 0; }

std::string quantizationName(Quantization q) {
    switch (q) {
        case Quantization::F32: return "f32";
        case Quantization::Int8: return "int8";
        case Quantization::Int4: return "int4";
    }
    return "f32";
}

std::string granularityName(QuantGranularity g) {
    switch (g) {
        case QuantGranularity::PerTensor: return "per_tensor";
        case QuantGranularity::PerChannel: return "per_channel";
        case QuantGranularity::PerGroup: return "per_group";
    }
    return "per_tensor";
}

// Serialize the String pool section (section 2). Payload follows spec
// section 10 exactly.
void buildStringSection(const StringInterner& interner, SectionBuf& out) {
    const std::uint32_t count = interner.count();
    const std::uint64_t data_off = detail::alignUp(40ull + 16ull * count, 8);
    std::vector<std::uint8_t>& p = out.payload;
    p.clear();
    p.reserve(static_cast<std::size_t>(data_off + interner.data().size()));
    p.insert(p.end(), {'Q', 'S', 'T', 'R'});
    detail::appendU16(p, 1);     // version
    detail::appendU16(p, 0);     // flags
    detail::appendU32(p, count);
    detail::appendU32(p, 0);     // reserved
    detail::appendU64(p, 40);    // offsets_off
    detail::appendU64(p, data_off);
    detail::appendU64(p, interner.data().size());
    for (std::uint32_t i = 0; i < count; ++i) {
        detail::appendU64(p, interner.offsets()[i]);
        detail::appendU32(p, static_cast<std::uint32_t>(interner.strings()[i].size()));
        detail::appendU32(p, interner.hashes()[i]);
    }
    while (p.size() < data_off) p.push_back(0);
    p.insert(p.end(), interner.data().begin(), interner.data().end());
}

// Serialize Meta (section 1) with placeholders for byte-value file offsets.
bool buildMetaSection(const std::vector<EmitterMetaEntry>& entries,
                      const StringInterner& interner, Diagnostics& diag,
                      SectionBuf& out, std::vector<MetaPatch>& patches) {
    std::vector<const EmitterMetaEntry*> sorted;
    sorted.reserve(entries.size());
    for (const EmitterMetaEntry& e : entries) sorted.push_back(&e);
    std::sort(sorted.begin(), sorted.end(),
              [](const EmitterMetaEntry* a, const EmitterMetaEntry* b) {
                  return bytesLess(a->key, b->key);
              });

    out.payload.clear();
    out.payload.reserve(sorted.size() * 32u);
    for (const EmitterMetaEntry* e : sorted) {
        const std::uint32_t key_id = interner.idOf(e->key);
        if (key_id == UINT32_MAX) {
            diag.error("bad_meta", "metadata key not interned", 1);
            return false;
        }
        std::uint8_t value_type = 0;
        std::uint64_t value_a = 0;
        std::uint32_t value_b = 0;
        bool patch = false;
        const MetaValue& v = e->value;
        switch (v.kind) {
            case MetaKind::U64:
                value_type = 0;
                value_a = v.u64;
                break;
            case MetaKind::I64:
                value_type = 1;
                value_a = static_cast<std::uint64_t>(v.i64);
                break;
            case MetaKind::F64: {
                value_type = 2;
                std::uint64_t bits = 0;
                std::memcpy(&bits, &v.f64, sizeof(bits));
                value_a = bits;
                break;
            }
            case MetaKind::Bool:
                value_type = 3;
                value_a = v.boolean ? 1u : 0u;
                break;
            case MetaKind::String: {
                value_type = 4;
                const std::uint32_t id = interner.idOf(v.text);
                if (id == UINT32_MAX) {
                    diag.error("bad_meta",
                               "metadata string value not interned for key '" +
                                   e->key + "'",
                               1);
                    return false;
                }
                value_a = id;
                break;
            }
            case MetaKind::Bytes: {
                value_type = 5;
                if (v.bytes.size() > 0x1000000u) {
                    diag.error("limit_exceeded",
                               "metadata bytes value too large for key '" + e->key +
                                   "'",
                               1);
                    return false;
                }
                const std::uint32_t id =
                    interner.idOfBytes(v.bytes.data(), v.bytes.size());
                if (id == UINT32_MAX) {
                    diag.error("bad_meta",
                               "metadata bytes value not interned for key '" +
                                   e->key + "'",
                               1);
                    return false;
                }
                value_a = 0; // patched after section layout
                value_b = static_cast<std::uint32_t>(v.bytes.size());
                patch = true;
                break;
            }
        }
        const std::size_t rec_off = out.payload.size();
        detail::appendU32(out.payload, key_id);
        out.payload.push_back(value_type);
        out.payload.push_back(0); // flags
        detail::appendU16(out.payload, 0); // reserved
        detail::appendU64(out.payload, value_a);
        detail::appendU32(out.payload, value_b);
        detail::appendU32(out.payload, 0);
        detail::appendU32(out.payload, 0);
        detail::appendU32(out.payload, 0);
        if (patch) {
            MetaPatch mp;
            mp.payload_offset = rec_off + 8;
            mp.string_id = interner.idOfBytes(v.bytes.data(), v.bytes.size());
            patches.push_back(mp);
        }
    }
    out.count = sorted.size();
    return true;
}

bool buildTensorSections(const std::vector<EmitterTensor>& tensors,
                         const StringInterner& interner,
                         const BuildOptions& options, Diagnostics& diag,
                         SectionBuf& dir_section, SectionBuf& data_section,
                         std::vector<TensorManifestEntry>& manifest_tensors) {
    TensorPlacementOutput placed;
    if (!placeTensors(tensors, options, diag, placed)) return false;
    if (placed.tensors.size() > 0x1000000u) {
        diag.error("limit_exceeded", "tensor count exceeds 2^24", 32);
        return false;
    }

    // Assign string IDs.
    for (PlacedTensor& pt : placed.tensors) {
        const std::uint32_t id = interner.idOf(pt.name);
        if (id == UINT32_MAX) {
            diag.error("bad_tensor", "tensor name not interned", 32);
            return false;
        }
        pt.name_str = id;
    }

    std::vector<std::uint8_t>& dp = dir_section.payload;
    dp.clear();
    dp.reserve(32u + placed.tensors.size() * 128u);
    dp.insert(dp.end(), {'Q', 'T', 'E', 'N'});
    detail::appendU16(dp, 1);  // version
    detail::appendU16(dp, 0);  // flags
    detail::appendU32(dp, static_cast<std::uint32_t>(placed.tensors.size()));
    detail::appendU32(dp, 128); // descriptor_size
    detail::appendU64(dp, placed.data_payload.size());
    detail::appendU64(dp, 0);   // reserved

    for (const PlacedTensor& t : placed.tensors) {
        detail::appendU32(dp, t.name_str);
        detail::appendU16(dp, t.dtype);
        detail::appendU16(dp, t.layout);
        dp.push_back(t.rank);
        dp.push_back(t.quant_scheme);
        dp.push_back(t.quant_axis);
        dp.push_back(t.flags);
        dp.push_back(t.quant_group_size);
        dp.push_back(0);
        dp.push_back(0);
        dp.push_back(0);
        for (int i = 0; i < 8; ++i) detail::appendU64(dp, t.dims[i]);
        detail::appendU64(dp, t.data_offset);
        detail::appendU64(dp, t.data_size);
        detail::appendU64(dp, t.scales_offset);
        detail::appendU64(dp, t.zero_points_offset);
        detail::appendU32(dp, t.scale_count);
        detail::appendU32(dp, t.zero_point_count);
        detail::appendU32(dp, t.data_crc32c);
        detail::appendU32(dp, 0);
    }

    dir_section.count = placed.tensors.size();
    data_section.payload = std::move(placed.data_payload);
    data_section.count = 0;
    manifest_tensors = std::move(placed.manifest_tensors);
    return true;
}

bool collectRawGroup(const std::vector<RawSection>& src,
                     const std::set<std::uint32_t>& allowed,
                     const std::string& group_name, Diagnostics& diag,
                     std::vector<SectionBuf>& out) {
    std::set<std::uint32_t> seen;
    for (const RawSection& r : src) {
        if (allowed.find(r.id) == allowed.end()) {
            diag.error("bad_section_id",
                       group_name + " passthrough contains invalid section id " +
                           std::to_string(r.id),
                       r.id);
            return false;
        }
        if (!seen.insert(r.id).second) {
            diag.error("duplicate_section",
                       group_name + " passthrough repeats section id " +
                           std::to_string(r.id),
                       r.id);
            return false;
        }
        if ((r.flags & ~0x0003u) != 0) {
            diag.error("bad_flags",
                       "section flags contain reserved bits", r.id);
            return false;
        }
        const std::uint32_t alignment = r.alignment == 0 ? 64 : r.alignment;
        if (!isPowerOfTwo(alignment) || alignment < 64 || alignment > (1u << 20)) {
            diag.error("bad_alignment", "section alignment invalid", r.id);
            return false;
        }
        const std::uint32_t version = r.payload_version == 0 ? 1 : r.payload_version;
        if (version != 1) {
            diag.error("unsupported_version",
                       "v2.0 writer must emit payload_version 1", r.id);
            return false;
        }
        if (r.payload.size() > (1ull << 46)) {
            diag.error("limit_exceeded", "section payload too large", r.id);
            return false;
        }
        SectionBuf s;
        s.id = r.id;
        s.kind = sectionKind(r.id);
        s.flags = r.flags;
        s.alignment = alignment;
        s.payload_version = version;
        s.count = r.count;
        s.payload = r.payload;
        out.push_back(std::move(s));
    }
    return true;
}

} // namespace

bool emitQbin(const EmitterModel& model, const BuildOptions& options,
              Diagnostics& diagnostics, EmitOutput& out) {
    out = EmitOutput();

    // ------------------------------------------------------------------
    // 1. Validate options.
    // ------------------------------------------------------------------
    if (options.alignment != 32 && options.alignment != 64) {
        diagnostics.error("bad_option", "alignment must be 32 or 64");
        return false;
    }
    if (options.quantization != Quantization::F32 &&
        options.quantization != Quantization::Int8 &&
        options.quantization != Quantization::Int4) {
        diagnostics.error("bad_option", "unknown quantization option");
        return false;
    }

    std::uint64_t created_unix = 0;
    if (options.determinism && !options.force_created_unix) {
        created_unix = 0;
    } else if (options.created_unix != 0) {
        created_unix = options.created_unix;
    } else {
        created_unix = static_cast<std::uint64_t>(std::time(nullptr));
    }

    // ------------------------------------------------------------------
    // 2. Assemble metadata entries (sorted, with required defaults).
    // ------------------------------------------------------------------
    if (model.metadata.size() > 0x100000u) {
        diagnostics.error("limit_exceeded", "metadata record count exceeds 2^20", 1);
        return false;
    }
    std::map<std::string, EmitterMetaEntry> meta_map;
    for (const EmitterMetaEntry& e : model.metadata) {
        if (e.key.empty()) {
            diagnostics.error("bad_meta", "metadata key must be non-empty", 1);
            return false;
        }
        if (e.key.size() > 0xFFFFFFu) {
            diagnostics.error("limit_exceeded", "metadata key too long", 1);
            return false;
        }
        if (e.value.kind == MetaKind::String && e.value.text.size() > 0xFFFFFFu) {
            diagnostics.error("limit_exceeded", "metadata string value too long", 1);
            return false;
        }
        if (!meta_map.emplace(e.key, e).second) {
            diagnostics.error("bad_meta", "duplicate metadata key '" + e.key + "'", 1);
            return false;
        }
    }
    {
        auto it = meta_map.find("format.version");
        if (it == meta_map.end()) {
            EmitterMetaEntry e;
            e.key = "format.version";
            e.value = MetaValue::makeString("2.0");
            meta_map.emplace(e.key, e);
        } else if (it->second.value.kind != MetaKind::String ||
                   it->second.value.text != "2.0") {
            diagnostics.error("bad_meta",
                              "format.version metadata must be string \"2.0\"", 1);
            return false;
        }
    }
    auto addDefaultMeta = [&](const std::string& k, const MetaValue& v) {
        if (meta_map.find(k) == meta_map.end()) {
            EmitterMetaEntry e;
            e.key = k;
            e.value = v;
            meta_map.emplace(k, e);
        }
    };
    addDefaultMeta("compiler.name", MetaValue::makeString("qwan-compile"));
    addDefaultMeta("compiler.version", MetaValue::makeString("2.0.0"));
    addDefaultMeta("build.created_unix", MetaValue::makeU64(created_unix));

    std::vector<EmitterMetaEntry> meta_entries;
    meta_entries.reserve(meta_map.size());
    for (const auto& kv : meta_map) meta_entries.push_back(kv.second);

    // ------------------------------------------------------------------
    // 3. Collect all strings and finalize the string pool.
    // ------------------------------------------------------------------
    StringInterner interner;
    for (const EmitterMetaEntry& e : meta_entries) {
        interner.add(e.key);
        if (e.value.kind == MetaKind::String) {
            interner.add(e.value.text);
        } else if (e.value.kind == MetaKind::Bytes) {
            interner.addBytes(e.value.bytes);
        }
    }
    for (const EmitterTensor& t : model.tensors) {
        if (!t.name.empty()) interner.add(t.name);
    }
    const bool want_graph = model.has_graph || !model.graph.nodes.empty();
    if (want_graph) {
        collectGraphStrings(model.graph, interner, diagnostics);
        if (diagnostics.hasErrors()) return false;
    }
    interner.finalize();
    if (interner.count() > 0xFFFFFFu) {
        diagnostics.error("limit_exceeded",
                          "string pool entry count exceeds 2^24 - 1", 2);
        return false;
    }

    // ------------------------------------------------------------------
    // 4. Serialize generated sections.
    // ------------------------------------------------------------------
    std::vector<SectionBuf> sections;
    std::vector<MetaPatch> meta_patches;

    // Meta (id 1).
    {
        SectionBuf s;
        s.id = 1;
        s.kind = sectionKind(1);
        s.flags = 0;
        s.alignment = 64;
        s.payload_version = 1;
        if (!buildMetaSection(meta_entries, interner, diagnostics, s,
                              meta_patches)) {
            return false;
        }
        sections.push_back(std::move(s));
    }

    // Strings (id 2).
    {
        SectionBuf s;
        s.id = 2;
        s.kind = sectionKind(2);
        s.flags = 0;
        s.alignment = 64;
        s.payload_version = 1;
        buildStringSection(interner, s);
        s.count = interner.count();
        sections.push_back(std::move(s));
    }

    // Tensors (ids 32, 33) — omitted when there are no tensors.
    std::vector<TensorManifestEntry> tensor_manifest;
    if (!model.tensors.empty()) {
        SectionBuf dir_s;
        dir_s.id = 32;
        dir_s.kind = sectionKind(32);
        dir_s.flags = 0;
        dir_s.alignment = 64;
        dir_s.payload_version = 1;

        SectionBuf data_s;
        data_s.id = 33;
        data_s.kind = sectionKind(33);
        data_s.flags = 0x0002; // BLOB
        data_s.alignment = 64;
        data_s.payload_version = 1;

        if (!buildTensorSections(model.tensors, interner, options, diagnostics,
                                 dir_s, data_s, tensor_manifest)) {
            return false;
        }
        sections.push_back(std::move(dir_s));
        sections.push_back(std::move(data_s));
    }

    // Graph (ids 48..52).
    std::uint32_t graph_node_count = 0;
    std::uint32_t graph_edge_count = 0;
    std::uint32_t graph_attr_count = 0;
    if (want_graph) {
        // Reject node names colliding with tensor names.
        std::set<std::string> tensor_names;
        for (const EmitterTensor& t : model.tensors) tensor_names.insert(t.name);
        for (const EmitterNode& n : model.graph.nodes) {
            if (tensor_names.find(n.name) != tensor_names.end()) {
                diagnostics.error("bad_graph",
                                  "node name '" + n.name +
                                      "' collides with a tensor name",
                                  49);
                return false;
            }
        }
        GraphSerialization gs;
        if (!serializeGraph(model.graph, interner, diagnostics, gs)) return false;

        auto addGraph = [&](std::uint32_t id, std::uint16_t flags,
                            std::uint64_t count,
                            std::vector<std::uint8_t>&& payload) {
            SectionBuf s;
            s.id = id;
            s.kind = sectionKind(id);
            s.flags = flags;
            s.alignment = 64;
            s.payload_version = 1;
            s.count = count;
            s.payload = std::move(payload);
            sections.push_back(std::move(s));
        };
        addGraph(48, 0, 1, std::move(gs.meta_payload));
        addGraph(49, 0, gs.node_count, std::move(gs.nodes_payload));
        addGraph(50, 0, gs.edge_count, std::move(gs.edges_payload));
        addGraph(51, 0, gs.attr_count, std::move(gs.attrs_payload));
        addGraph(52, 0x0002, 0, std::move(gs.attr_data_payload));
        graph_node_count = gs.node_count;
        graph_edge_count = gs.edge_count;
        graph_attr_count = gs.attr_count;
    }

    // Passthrough feature groups.
    if (options.include_tokenizer) {
        if (!collectRawGroup(model.tokenizer_sections,
                             {16, 17, 18, 19}, "tokenizer", diagnostics,
                             sections)) {
            return false;
        }
    }
    if (options.include_index) {
        if (!collectRawGroup(model.index_sections,
                             {64, 65, 66, 67, 68, 69, 70}, "index", diagnostics,
                             sections)) {
            return false;
        }
    }
    if (options.include_patterns) {
        if (!collectRawGroup(model.pattern_sections, {80, 82, 83, 84},
                             "patterns", diagnostics, sections)) {
            return false;
        }
    }
    if (options.include_reasoning) {
        if (!collectRawGroup(model.reasoning_sections,
                             {96, 97, 98, 99, 100, 101, 102, 103},
                             "reasoning", diagnostics, sections)) {
            return false;
        }
    }

    // Sort sections by ascending section ID and check duplicates / limits.
    std::sort(sections.begin(), sections.end(),
              [](const SectionBuf& a, const SectionBuf& b) { return a.id < b.id; });
    for (std::size_t i = 0; i < sections.size(); ++i) {
        if (i > 0 && sections[i].id == sections[i - 1].id) {
            diagnostics.error("duplicate_section",
                              "duplicate section id " +
                                  std::to_string(sections[i].id),
                              sections[i].id);
            return false;
        }
        if (sections[i].kind == 0) {
            diagnostics.error("bad_section_id",
                              "unknown section id " +
                                  std::to_string(sections[i].id),
                              sections[i].id);
            return false;
        }
        if (sections[i].payload.size() > (1ull << 46)) {
            diagnostics.error("limit_exceeded", "section payload exceeds 2^46",
                              sections[i].id);
            return false;
        }
    }
    if (sections.size() > 4096) {
        diagnostics.error("limit_exceeded", "section count exceeds 4096");
        return false;
    }

    // ------------------------------------------------------------------
    // 5. Two-pass file layout.
    // ------------------------------------------------------------------
    const std::uint32_t section_count = static_cast<std::uint32_t>(sections.size());
    const std::uint64_t directory_offset = 128;
    const std::uint64_t directory_size = 64ull * section_count;
    const std::uint64_t first_section_offset = align64(128 + directory_size);

    std::vector<std::uint64_t> section_offsets(sections.size(), 0);
    std::uint64_t cursor = first_section_offset;
    for (std::size_t i = 0; i < sections.size(); ++i) {
        std::uint64_t a = sections[i].alignment < 64 ? 64 : sections[i].alignment;
        cursor = detail::alignUp(cursor, a);
        section_offsets[i] = cursor;
        cursor = cursor + sections[i].payload.size();
    }
    const std::uint64_t footer_offset = align64(cursor);
    const std::uint64_t file_size = footer_offset + 64;

    if (file_size >= (1ull << 48)) {
        diagnostics.error("limit_exceeded", "file size exceeds 2^48 - 1");
        return false;
    }

    // Patch meta bytes values: absolute file offset into Strings data blob.
    if (!meta_patches.empty()) {
        std::size_t strings_index = sections.size();
        for (std::size_t i = 0; i < sections.size(); ++i) {
            if (sections[i].id == 2) {
                strings_index = i;
                break;
            }
        }
        if (strings_index == sections.size()) {
            diagnostics.error("bad_meta", "strings section missing", 1);
            return false;
        }
        const std::uint64_t strings_file_off = section_offsets[strings_index];
        const std::uint64_t data_off =
            detail::alignUp(40ull + 16ull * interner.count(), 8);
        for (const MetaPatch& mp : meta_patches) {
            const std::uint64_t entry_off = interner.offsets()[mp.string_id];
            const std::uint64_t abs_off = strings_file_off + data_off + entry_off;
            detail::writeU64(sections[0].payload, mp.payload_offset, abs_off);
        }
    }

    // ------------------------------------------------------------------
    // 6. Section checksums + directory entries.
    // ------------------------------------------------------------------
    struct DirEntry {
        std::uint32_t id;
        std::uint16_t kind;
        std::uint16_t flags;
        std::uint64_t offset;
        std::uint64_t size;
        std::uint64_t count;
        std::uint32_t crc32c;
        std::uint32_t crc32;
        std::uint32_t alignment;
        std::uint32_t payload_version;
    };
    std::vector<DirEntry> dir;
    dir.reserve(sections.size());
    for (std::size_t i = 0; i < sections.size(); ++i) {
        const SectionBuf& s = sections[i];
        DirEntry d;
        d.id = s.id;
        d.kind = s.kind;
        d.flags = s.flags;
        d.offset = section_offsets[i];
        d.size = s.payload.size();
        d.count = s.count;
        d.crc32c = crc32c(s.payload.data(), s.payload.size());
        d.crc32 = crc32(s.payload.data(), s.payload.size());
        d.alignment = s.alignment < 64 ? 64 : s.alignment;
        d.payload_version = s.payload_version;
        dir.push_back(d);
    }

    // Build directory bytes (entries already in ascending offset order because
    // sections are sorted by ID and allocated sequentially).
    std::vector<std::uint8_t> directory;
    directory.reserve(static_cast<std::size_t>(directory_size));
    for (const DirEntry& d : dir) {
        detail::appendU32(directory, d.id);
        detail::appendU16(directory, d.kind);
        detail::appendU16(directory, d.flags);
        detail::appendU64(directory, d.offset);
        detail::appendU64(directory, d.size);
        detail::appendU64(directory, d.count);
        detail::appendU32(directory, d.crc32c);
        detail::appendU32(directory, d.crc32);
        detail::appendU32(directory, d.alignment);
        detail::appendU32(directory, d.payload_version);
        detail::appendU64(directory, 0);
        detail::appendU64(directory, 0);
    }
    const std::uint32_t directory_crc = crc32c(directory.data(), directory.size());

    // Feature bits.
    std::uint64_t feature_bits = 0;
    for (const SectionBuf& s : sections) {
        switch (s.kind) {
            case 1: feature_bits |= 1ull << 0; break;
            case 2: feature_bits |= 1ull << 1; break;
            case 3: feature_bits |= 1ull << 2; break;
            case 4: feature_bits |= 1ull << 3; break;
            case 5: feature_bits |= 1ull << 4; break;
            case 6: feature_bits |= 1ull << 5; break;
            case 7: feature_bits |= 1ull << 6; break;
            case 8: feature_bits |= 1ull << 7; break;
            default: break;
        }
    }

    std::uint32_t header_flags = 0;
    header_flags |= 1u << 0; // LE
    header_flags |= 1u << 1; // ZERO_COPY_CLEAN
    header_flags |= 1u << 2; // STRICT_CHECKSUMS (writer computed/verified all)
    if (options.determinism) header_flags |= 1u << 3; // DETERMINISTIC_BUILD

    // ------------------------------------------------------------------
    // 7. Header (128 bytes) with header CRC.
    // ------------------------------------------------------------------
    std::vector<std::uint8_t> header;
    header.reserve(128);
    header.insert(header.end(), {'Q', 'W', 'B', 'I', 'N', '2', 0, 0});
    detail::appendU16(header, 2);            // version_major
    detail::appendU16(header, 0);            // version_minor
    detail::appendU32(header, 128);          // header_size
    detail::appendU32(header, section_count);
    detail::appendU32(header, header_flags);
    detail::appendU32(header, 1);            // checksum_alg = CRC32C
    detail::appendU32(header, 0);            // header_crc32c placeholder
    detail::appendU64(header, directory_offset);
    detail::appendU64(header, directory_size);
    detail::appendU32(header, directory_crc);
    detail::appendU32(header, 0);            // reserved0
    detail::appendU64(header, file_size);
    detail::appendU64(header, footer_offset);
    detail::appendU64(header, created_unix);
    detail::appendU64(header, feature_bits);
    detail::appendU64(header, first_section_offset);
    detail::appendU64(header, 0);
    detail::appendU64(header, 0);
    detail::appendU64(header, 0);
    detail::appendU64(header, 0);
    const std::uint32_t header_crc = crc32c(header.data(), header.size());
    detail::writeU32(header, 28, header_crc);

    // ------------------------------------------------------------------
    // 8. Assemble [0, footer_offset), compute file CRC, then footer.
    // ------------------------------------------------------------------
    std::vector<std::uint8_t> buffer(static_cast<std::size_t>(file_size), 0);
    std::memcpy(buffer.data(), header.data(), 128);
    if (!directory.empty()) {
        std::memcpy(buffer.data() + 128, directory.data(), directory.size());
    }
    for (std::size_t i = 0; i < sections.size(); ++i) {
        if (sections[i].payload.empty()) continue;
        std::memcpy(buffer.data() + static_cast<std::size_t>(section_offsets[i]),
                    sections[i].payload.data(), sections[i].payload.size());
    }
    const std::uint32_t file_crc = crc32c(buffer.data(), static_cast<std::size_t>(footer_offset));

    std::vector<std::uint8_t> footer;
    footer.reserve(64);
    footer.insert(footer.end(), {'Q', 'W', 'F', 'T', 'R', '2', 0, 0});
    detail::appendU32(footer, 64);
    detail::appendU32(footer, 1);
    detail::appendU64(footer, directory_offset);
    detail::appendU64(footer, directory_size);
    detail::appendU32(footer, directory_crc);
    detail::appendU32(footer, 0); // footer_crc32c placeholder
    detail::appendU64(footer, file_size);
    detail::appendU32(footer, file_crc);
    detail::appendU32(footer, 0); // reserved
    footer.insert(footer.end(), {'Q', 'E', 'N', 'D', '2', 0, 0, 0});
    const std::uint32_t footer_crc = crc32c(footer.data(), footer.size());
    detail::writeU32(footer, 36, footer_crc);
    std::memcpy(buffer.data() + static_cast<std::size_t>(footer_offset),
                footer.data(), footer.size());

    // ------------------------------------------------------------------
    // 9. Build manifest.
    // ------------------------------------------------------------------
    BuildManifest m;
    m.format_major = 2;
    m.format_minor = 0;
    m.deterministic = options.determinism;
    m.alignment = options.alignment;
    m.quantization = quantizationName(options.quantization);
    m.granularity = granularityName(options.granularity);
    m.created_unix = created_unix;
    m.file_size = file_size;
    m.footer_offset = footer_offset;
    m.first_section_offset = first_section_offset;
    m.flags = header_flags;
    m.feature_bits = feature_bits;
    m.header_crc32c = header_crc;
    m.directory_crc32c = directory_crc;
    m.footer_crc32c = footer_crc;
    m.file_crc32c = file_crc;

    for (std::size_t i = 0; i < sections.size(); ++i) {
        const SectionBuf& s = sections[i];
        const DirEntry& d = dir[i];
        SectionManifestEntry sm;
        sm.id = s.id;
        sm.kind = s.kind;
        sm.kind_name = sectionKindName(s.kind);
        sm.name = sectionName(s.id);
        sm.flags = s.flags;
        sm.offset = d.offset;
        sm.size = d.size;
        sm.count = d.count;
        sm.crc32c = d.crc32c;
        sm.crc32 = d.crc32;
        sm.alignment = d.alignment;
        sm.payload_version = d.payload_version;
        m.sections.push_back(sm);
        if (s.id == 16) {
            // tokenizer config count is 1
        }
    }
    m.tensors = std::move(tensor_manifest);
    m.counts.section_count = section_count;
    m.counts.metadata_count = static_cast<std::uint32_t>(meta_entries.size());
    m.counts.string_count = interner.count();
    m.counts.tensor_count = static_cast<std::uint32_t>(model.tensors.size());
    m.counts.node_count = graph_node_count;
    m.counts.edge_count = graph_edge_count;
    m.counts.attr_count = graph_attr_count;
    for (const SectionBuf& s : sections) {
        if (s.id == 17) m.counts.vocab_count = static_cast<std::uint32_t>(s.count);
        if (s.id == 18) m.counts.merge_count = static_cast<std::uint32_t>(s.count);
        if (s.id == 65) m.counts.doc_count = static_cast<std::uint32_t>(s.count);
        if (s.id == 67) m.counts.index_term_count = static_cast<std::uint32_t>(s.count);
        if (s.id == 80) m.counts.pattern_count = static_cast<std::uint32_t>(s.count);
    }
    finalizeManifest(m);

    out.bytes = std::move(buffer);
    out.manifest = std::move(m);
    return true;
}

} // namespace backend
} // namespace compiler
} // namespace qwan
