#include "qbin_v3_emitter.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <ctime>
#include <limits>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <tuple>
#include <utility>

#include "adapter_emitter.hpp"
#include "checksum.hpp"
#include "fused_kernel_codegen.hpp"
#include "qbin_v3_graph.hpp"
#include "qbin_v3_tensors.hpp"
#include "qbin_v3_validate.hpp"
#include "sparse_moe.hpp"
#include "streaming_layout.hpp"

namespace qwan {
namespace compiler {
namespace backend {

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
    std::size_t payload_offset = 0;
    std::uint32_t string_id = 0;
};

bool isPow2(std::uint64_t v) { return v != 0 && (v & (v - 1)) == 0; }

std::string quantizationName() { return "mixed"; }
std::string granularityName() { return "mixed"; }

std::string hexU32(std::uint32_t value) {
    static const char* d = "0123456789abcdef";
    std::string s(8, '0');
    for (int i = 7; i >= 0; --i) {
        s[static_cast<std::size_t>(i)] = d[value & 0xFu];
        value >>= 4;
    }
    return s;
}

std::string hexU64(std::uint64_t value) {
    static const char* d = "0123456789abcdef";
    std::string s(16, '0');
    for (int i = 15; i >= 0; --i) {
        s[static_cast<std::size_t>(i)] = d[value & 0xFu];
        value >>= 4;
    }
    return s;
}

std::string jsonEscape(const std::string& in) {
    std::string out;
    out.push_back('"');
    for (unsigned char c : in) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    static const char* d = "0123456789abcdef";
                    out += "\\u00";
                    out.push_back(d[(c >> 4) & 0xF]);
                    out.push_back(d[c & 0xF]);
                } else {
                    out.push_back(static_cast<char>(c));
                }
                break;
        }
    }
    out.push_back('"');
    return out;
}

void jkey(std::ostringstream& os, const std::string& k, int ind) {
    os << std::string(static_cast<std::size_t>(ind * 2), ' ') << '"' << k
       << "\": ";
}

std::string shapeJson(const std::vector<std::uint64_t>& shape) {
    std::ostringstream os;
    os << '[';
    for (std::size_t i = 0; i < shape.size(); ++i) {
        if (i) os << ", ";
        os << shape[i];
    }
    os << ']';
    return os.str();
}

std::uint32_t f32Bits(float f) {
    std::uint32_t b = 0;
    std::memcpy(&b, &f, sizeof(b));
    return b;
}

std::string buildStringSection(const StringInterner& interner,
                               std::vector<std::uint8_t>& p) {
    const std::uint32_t count = interner.count();
    const std::uint64_t data_off = detail::alignUp(40ull + 16ull * count, 8);
    p.clear();
    p.reserve(static_cast<std::size_t>(data_off + interner.data().size()));
    p.insert(p.end(), {'Q', 'S', 'T', 'R'});
    detail::appendU16(p, 1);
    detail::appendU16(p, 0);
    detail::appendU32(p, count);
    detail::appendU32(p, 0);
    detail::appendU64(p, 40);
    detail::appendU64(p, data_off);
    detail::appendU64(p, interner.data().size());
    for (std::uint32_t i = 0; i < count; ++i) {
        detail::appendU64(p, interner.offsets()[i]);
        detail::appendU32(p, static_cast<std::uint32_t>(interner.strings()[i].size()));
        detail::appendU32(p, interner.hashes()[i]);
    }
    while (p.size() < data_off) p.push_back(0);
    p.insert(p.end(), interner.data().begin(), interner.data().end());
    return std::string();
}

bool buildMetaSection(const std::vector<EmitterMetaEntry>& entries,
                      const StringInterner& interner, Diagnostics& diag,
                      std::vector<std::uint8_t>& payload,
                      std::vector<MetaPatch>& patches, std::uint64_t& count) {
    std::vector<const EmitterMetaEntry*> sorted;
    for (const EmitterMetaEntry& e : entries) sorted.push_back(&e);
    std::sort(sorted.begin(), sorted.end(),
              [](const EmitterMetaEntry* a, const EmitterMetaEntry* b) {
                  return bytesLess(a->key, b->key);
              });
    payload.clear();
    payload.reserve(sorted.size() * 32u);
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
            case MetaKind::U64: value_type = 0; value_a = v.u64; break;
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
                    diag.error("bad_meta", "metadata string value not interned", 1);
                    return false;
                }
                value_a = id;
                break;
            }
            case MetaKind::Bytes: {
                value_type = 5;
                if (v.bytes.size() > 0x1000000u) {
                    diag.error("limit_exceeded", "metadata bytes too large", 1);
                    return false;
                }
                const std::uint32_t id =
                    interner.idOfBytes(v.bytes.data(), v.bytes.size());
                if (id == UINT32_MAX) {
                    diag.error("bad_meta", "metadata bytes not interned", 1);
                    return false;
                }
                value_a = 0;
                value_b = static_cast<std::uint32_t>(v.bytes.size());
                patch = true;
                break;
            }
        }
        const std::size_t rec_off = payload.size();
        detail::appendU32(payload, key_id);
        payload.push_back(value_type);
        payload.push_back(0);
        detail::appendU16(payload, 0);
        detail::appendU64(payload, value_a);
        detail::appendU32(payload, value_b);
        detail::appendU32(payload, 0);
        detail::appendU32(payload, 0);
        detail::appendU32(payload, 0);
        if (patch) {
            MetaPatch mp;
            mp.payload_offset = rec_off + 8;
            mp.string_id = interner.idOfBytes(v.bytes.data(), v.bytes.size());
            patches.push_back(mp);
        }
    }
    count = sorted.size();
    return true;
}

bool buildModelConfigPayload(const V3ModelConfig& c, std::uint32_t tokenizer_crc,
                             std::vector<std::uint8_t>& p,
                             std::uint32_t& fingerprint,
                             Diagnostics& diag) {
    if ((c.flags & ~0x001Fu) != 0) {
        diag.error("bad_model_config", "ModelConfig reserved flag bits set", 3);
        return false;
    }
    if ((c.tie_word_embeddings != 0) != ((c.flags & 2u) != 0)) {
        diag.error("bad_model_config",
                   "ModelConfig tied_embeddings flag disagrees", 3);
        return false;
    }
    if ((c.flags & 4u) != 0 && c.num_experts == 0) {
        diag.error("bad_model_config", "ModelConfig moe flag set without experts", 3);
        return false;
    }
    p.clear();
    p.reserve(kV3ModelConfigSize);
    p.insert(p.end(), {'Q', 'M', 'C', 'F'});
    detail::appendU16(p, 1);
    detail::appendU16(p, c.flags);
    detail::appendU32(p, c.model_type);
    detail::appendU32(p, c.vocab_size);
    detail::appendU32(p, c.hidden_size);
    detail::appendU32(p, c.intermediate_size);
    detail::appendU32(p, c.num_layers);
    detail::appendU32(p, c.num_heads);
    detail::appendU32(p, c.num_kv_heads);
    detail::appendU32(p, c.head_dim);
    detail::appendU32(p, c.max_position_embeddings);
    detail::appendU32(p, c.rotary_dim);
    detail::appendU32(p, f32Bits(c.rope_theta));
    detail::appendU32(p, f32Bits(c.rms_norm_eps));
    detail::appendU32(p, f32Bits(c.attention_dropout));
    detail::appendU32(p, f32Bits(c.initializer_range));
    detail::appendU32(p, c.bos_token_id);
    detail::appendU32(p, c.eos_token_id);
    detail::appendU32(p, c.pad_token_id);
    detail::appendU32(p, c.unk_token_id);
    detail::appendU32(p, c.tie_word_embeddings);
    detail::appendU32(p, c.sliding_window);
    detail::appendU32(p, c.sliding_window_pattern);
    detail::appendU32(p, 0); // reserved0
    detail::appendU32(p, tokenizer_crc);
    detail::appendU32(p, 0); // model_fingerprint placeholder
    detail::appendU32(p, c.num_experts);
    detail::appendU32(p, c.num_experts_per_tok);
    detail::appendU32(p, c.default_quant_scheme);
    detail::appendU32(p, c.norm_version);
    detail::appendU32(p, 0);
    detail::appendU32(p, 0);
    if (p.size() != kV3ModelConfigSize) {
        diag.error("internal", "ModelConfig payload size mismatch", 3);
        return false;
    }
    fingerprint = crc32c(p.data(), p.size());
    detail::writeU32(p, 100, fingerprint);
    return true;
}

bool buildModelSpecPayload(const V3ModelSpec& s, std::vector<std::uint8_t>& p,
                           Diagnostics& diag) {
    if ((s.flags & ~0x0001u) != 0) {
        diag.error("bad_model_spec", "ModelSpec reserved flags set", 4);
        return false;
    }
    if (s.content.size() > kQbinV3MaxSectionSize - 32) {
        diag.error("limit_exceeded", "ModelSpec content too large", 4);
        return false;
    }
    p.clear();
    p.reserve(32 + s.content.size());
    p.insert(p.end(), {'Q', 'M', 'S', 'P'});
    detail::appendU16(p, 1);
    detail::appendU16(p, s.flags);
    detail::appendU32(p, s.language_version);
    detail::appendU32(p, s.content.empty()
                             ? 0u
                             : crc32c(s.content.data(), s.content.size()));
    detail::appendU64(p, 32);
    detail::appendU64(p, s.content.size());
    p.insert(p.end(), s.content.begin(), s.content.end());
    return true;
}

std::uint32_t findSectionCrc(const std::vector<RawSection>& raw,
                             std::uint32_t id, bool& found) {
    found = false;
    for (const RawSection& r : raw) {
        if (r.id == id) {
            found = true;
            return r.payload.empty()
                ? 0u : crc32c(r.payload.data(), r.payload.size());
        }
    }
    return 0;
}

bool parseOpRegistryAux(const RawSection& r, V3GraphSerializeAux& aux,
                        Diagnostics& diag) {
    if (r.payload.size() < 48) {
        diag.error("bad_op_registry", "OpRegistry header truncated", 53);
        return false;
    }
    if (std::memcmp(r.payload.data(), "QOPR", 4) != 0 ||
        (r.payload[4] | (r.payload[5] << 8)) != 1) {
        diag.error("bad_op_registry", "OpRegistry magic/version invalid", 53);
        return false;
    }
    const std::uint16_t flags = static_cast<std::uint16_t>(
        r.payload[6] | (r.payload[7] << 8));
    if ((flags & ~1u) != 0) {
        diag.error("bad_op_registry", "OpRegistry reserved flags set", 53);
        return false;
    }
    const std::uint32_t op_count = detail::readU32(r.payload, 8);
    const std::uint32_t schema_count = detail::readU32(r.payload, 12);
    const std::uint32_t desc_size = detail::readU32(r.payload, 16);
    const std::uint32_t schema_size = detail::readU32(r.payload, 20);
    const std::uint64_t desc_off = detail::readU64(r.payload, 24);
    const std::uint64_t schema_off = detail::readU64(r.payload, 32);
    if (desc_size != 64 || schema_size != 32 || desc_off != 48) {
        diag.error("bad_op_registry", "OpRegistry sizes/offset invalid", 53);
        return false;
    }
    std::uint64_t dbytes = 0, sbytes = 0, schema_expect = 0;
    if (!checkedMul64(op_count, 64, dbytes) ||
        !checkedMul64(schema_count, 32, sbytes)) {
        diag.error("overflow", "OpRegistry size overflow", 53);
        return false;
    }
    if (!checkedAdd64(desc_off, dbytes, schema_expect) ||
        !alignUpChecked(schema_expect, 8, schema_expect) ||
        schema_off != schema_expect ||
        schema_off > r.payload.size() ||
        sbytes > r.payload.size() - schema_off) {
        diag.error("bad_op_registry", "OpRegistry table bounds invalid", 53);
        return false;
    }
    if (r.count != op_count) {
        diag.error("bad_record_size", "OpRegistry directory count mismatch", 53);
        return false;
    }
    aux.has_op_registry = true;
    aux.op_count = op_count;
    aux.op_registry_crc32c = crc32c(r.payload.data(), r.payload.size());
    return true;
}

bool parseSubgraphsAux(const RawSection& r, V3GraphSerializeAux& aux,
                       Diagnostics& diag) {
    if (r.payload.size() < 16) {
        diag.error("bad_subgraph", "Subgraphs header truncated", 54);
        return false;
    }
    if (std::memcmp(r.payload.data(), "QSGB", 4) != 0 ||
        (r.payload[4] | (r.payload[5] << 8)) != 1) {
        diag.error("bad_subgraph", "Subgraphs magic/version invalid", 54);
        return false;
    }
    const std::uint16_t flags = static_cast<std::uint16_t>(
        r.payload[6] | (r.payload[7] << 8));
    if ((flags & ~1u) != 0) {
        diag.error("bad_subgraph", "Subgraphs reserved flags set", 54);
        return false;
    }
    const std::uint32_t count = detail::readU32(r.payload, 8);
    std::uint64_t rec_bytes = 0;
    if (!checkedMul64(count, 32, rec_bytes) ||
        16 + rec_bytes != r.payload.size() || r.count != count) {
        diag.error("bad_subgraph", "Subgraphs payload/count mismatch", 54);
        return false;
    }
    std::vector<std::uint32_t> ids;
    ids.reserve(count);
    for (std::uint32_t i = 0; i < count; ++i) {
        const std::size_t off = 16 + static_cast<std::size_t>(i) * 32;
        const std::uint32_t id = detail::readU32(r.payload, off);
        if (i > 0 && id <= ids.back()) {
            diag.error("bad_subgraph", "Subgraphs IDs not sorted/unique", 54);
            return false;
        }
        ids.push_back(id);
    }
    aux.has_subgraphs = true;
    aux.subgraph_count = count;
    aux.subgraph_crc32c = crc32c(r.payload.data(), r.payload.size());
    aux.valid_subgraph_ids = std::move(ids);
    return true;
}

bool collectRawSections(const std::vector<RawSection>& raw,
                        const std::set<std::uint32_t>& auto_ids,
                        Diagnostics& diag, std::vector<SectionBuf>& out) {
    std::set<std::uint32_t> seen;
    for (const RawSection& r : raw) {
        if (!isKnownSectionIdV3(r.id)) {
            diag.error("bad_section_id",
                       "raw section id unknown/reserved: " +
                           std::to_string(r.id), r.id);
            return false;
        }
        if (auto_ids.count(r.id) != 0) {
            diag.error("duplicate_section",
                       "raw section duplicates generated section " +
                           std::to_string(r.id), r.id);
            return false;
        }
        if (!seen.insert(r.id).second) {
            diag.error("duplicate_section",
                       "duplicate raw section id " + std::to_string(r.id), r.id);
            return false;
        }
        if ((r.flags & ~kV3SectionFlagValidMask) != 0) {
            diag.error("unsupported_feature",
                       "raw section flags contain reserved/compressed bits", r.id);
            return false;
        }
        const std::uint32_t a = r.alignment == 0 ? 64u : r.alignment;
        if (!isPow2(a) || a < kQbinV3MinAlignment || a > kQbinV3MaxAlignment) {
            diag.error("bad_alignment", "raw section alignment invalid", r.id);
            return false;
        }
        const std::uint32_t pv = r.payload_version == 0 ? 1u : r.payload_version;
        if (!isSupportedPayloadVersionV3(r.id, pv)) {
            diag.error("unsupported_feature",
                       "raw section payload_version unsupported", r.id);
            return false;
        }
        if (r.payload.size() > kQbinV3MaxSectionSize) {
            diag.error("limit_exceeded", "raw section payload too large", r.id);
            return false;
        }
        SectionBuf s;
        s.id = r.id;
        s.kind = sectionKindV3(r.id);
        s.flags = r.flags;
        s.alignment = a;
        s.payload_version = pv;
        s.count = r.count;
        s.payload = r.payload;
        out.push_back(std::move(s));
    }
    return true;
}

struct GraphEdgePlan {
    std::uint32_t dst = 0;
    std::uint16_t rel = 0;
};

bool buildSectionGraphPayload(const std::vector<SectionBuf>& all,
                              std::vector<std::uint8_t>& payload,
                              std::uint32_t& node_count,
                              std::uint32_t& edge_count,
                              Diagnostics& diag) {
    std::map<std::uint32_t, const SectionBuf*> by_id;
    for (const SectionBuf& s : all) by_id[s.id] = &s;
    auto has = [&](std::uint32_t id) { return by_id.count(id) != 0; };

    std::map<std::uint32_t, std::vector<GraphEdgePlan>> deps;
    auto add = [&](std::uint32_t src, std::uint32_t dst, std::uint16_t rel) {
        if (src == dst || !has(src) || !has(dst)) return;
        deps[src].push_back(GraphEdgePlan{dst, rel});
    };
    const std::uint32_t ref = kV3RelReferences;

    // Strings dependency for sections that carry string IDs.
    for (const SectionBuf& s : all) {
        if (s.id == 2 || s.id == 5) continue;
        if (s.id == 1 || s.id == 3 || s.id == 4 || s.id == 6 || s.id == 7 ||
            s.id == 8 || s.id == 9 || (s.id >= 16 && s.id <= 20) ||
            (s.id >= 32 && s.id <= 36) || (s.id >= 40 && s.id <= 43) ||
            (s.id >= 48 && s.id <= 54) || (s.id >= 64 && s.id <= 71) ||
            (s.id >= 80 && s.id <= 84) || (s.id >= 96 && s.id <= 103) ||
            (s.id >= 104 && s.id <= 113) || (s.id >= 120 && s.id <= 127) ||
            (s.id >= 136 && s.id <= 138) || (s.id >= 144 && s.id <= 146) ||
            (s.id >= 152 && s.id <= 157)) {
            add(s.id, 2, ref);
        }
    }
    add(32, 33, kV3RelContains);
    add(49, 32, ref);
    add(50, 49, ref);
    add(51, 49, ref);
    add(34, 35, kV3RelContains);
    add(34, 36, kV3RelContains);
    add(40, 41, kV3RelContains);
    add(40, 42, kV3RelContains);
    add(41, 42, ref);
    add(42, 32, ref);
    add(42, 33, ref);
    add(43, 41, ref);
    add(43, 42, ref);
    add(43, 32, ref);
    add(43, 33, ref);
    add(20, 16, ref);
    add(20, 17, ref);
    add(20, 18, ref);
    add(20, 19, ref);
    add(71, 16, ref);
    add(71, 64, ref);
    add(71, 3, ref);
    add(136, 3, ref);
    add(136, 32, ref);
    add(136, 137, kV3RelContains);
    add(136, 138, ref);
    add(137, 3, ref);
    add(137, 32, ref);
    add(137, 138, ref);
    add(152, 32, ref);
    add(152, 33, ref);
    add(153, 32, ref);
    add(154, 32, ref);
    add(154, 33, kV3RelReferences);
    add(155, 3, ref);
    add(155, 32, ref);
    add(155, 48, ref);
    add(155, 49, ref);
    add(156, 3, ref);
    add(156, 32, ref);
    add(156, 48, ref);
    add(156, 49, ref);
    add(157, 3, ref);
    add(157, 32, ref);
    add(157, 153, ref);

    struct NodePlan {
        std::uint32_t id = 0;
        std::uint16_t kind = 0;
        std::uint16_t pv = 1;
        std::uint32_t dep_off = 0;
        std::uint32_t dep_count = 0;
    };
    std::vector<NodePlan> nodes;
    nodes.reserve(all.size());
    struct EdgeRec {
        std::uint32_t src;
        std::uint32_t dst;
        std::uint16_t rel;
    };
    std::vector<EdgeRec> edges;
    for (const SectionBuf& s : all) {
        NodePlan np;
        np.id = s.id;
        np.kind = s.kind;
        np.pv = static_cast<std::uint16_t>(s.payload_version);
        if (s.id != 5) {
            auto& v = deps[s.id];
            std::sort(v.begin(), v.end(),
                      [](const GraphEdgePlan& a, const GraphEdgePlan& b) {
                          if (a.dst != b.dst) return a.dst < b.dst;
                          return a.rel < b.rel;
                      });
            v.erase(std::unique(v.begin(), v.end(),
                                [](const GraphEdgePlan& a,
                                   const GraphEdgePlan& b) {
                                    return a.dst == b.dst && a.rel == b.rel;
                                }),
                    v.end());
            np.dep_off = static_cast<std::uint32_t>(edges.size());
            np.dep_count = static_cast<std::uint32_t>(v.size());
            for (const GraphEdgePlan& e : v) {
                edges.push_back(EdgeRec{s.id, e.dst, e.rel});
            }
        }
        nodes.push_back(np);
    }
    if (edges.size() > 0xFFFFFFFFull) {
        diag.error("limit_exceeded", "SectionGraph edge count overflow", 5);
        return false;
    }
    const std::uint64_t nodes_off = 48;
    const std::uint64_t edges_off =
        detail::alignUp(nodes_off + nodes.size() * 24ull, 8);
    const std::uint64_t refs_off =
        detail::alignUp(edges_off + edges.size() * 16ull, 8);

    payload.clear();
    payload.reserve(static_cast<std::size_t>(refs_off));
    payload.insert(payload.end(), {'Q', 'S', 'G', 'R'});
    detail::appendU16(payload, 1);
    detail::appendU16(payload, 1); // complete graph
    detail::appendU32(payload, static_cast<std::uint32_t>(nodes.size()));
    detail::appendU32(payload, static_cast<std::uint32_t>(edges.size()));
    detail::appendU32(payload, 0); // ref_count
    detail::appendU32(payload, 0);
    detail::appendU64(payload, nodes_off);
    detail::appendU64(payload, edges_off);
    detail::appendU64(payload, refs_off);
    for (const NodePlan& np : nodes) {
        detail::appendU32(payload, np.id);
        detail::appendU16(payload, np.kind);
        detail::appendU16(payload, np.pv);
        detail::appendU32(payload, np.dep_off);
        detail::appendU32(payload, np.dep_count);
        detail::appendU64(payload, 0);
    }
    while (payload.size() < edges_off) payload.push_back(0);
    for (const EdgeRec& e : edges) {
        detail::appendU32(payload, e.src);
        detail::appendU32(payload, e.dst);
        detail::appendU16(payload, e.rel);
        detail::appendU16(payload, 0);
        detail::appendU32(payload, 0);
    }
    while (payload.size() < refs_off) payload.push_back(0);
    node_count = static_cast<std::uint32_t>(nodes.size());
    edge_count = static_cast<std::uint32_t>(edges.size());
    return true;
}

std::uint64_t featureBitsForSections(const std::vector<SectionBuf>& secs) {
    std::uint64_t f = 0;
    for (const SectionBuf& s : secs) {
        const std::uint32_t id = s.id;
        if (id == 1 || id == 3 || id == 4) f |= 1ull << 0;
        if (id == 2) f |= 1ull << 1;
        if (id >= 16 && id <= 20) f |= 1ull << 2;
        if (id >= 32 && id <= 36) f |= 1ull << 3;
        if (id >= 48 && id <= 54) f |= 1ull << 4;
        if (id >= 64 && id <= 71) f |= 1ull << 5;
        if ((id >= 80 && id <= 84)) f |= 1ull << 6;
        if (id >= 96 && id <= 103) f |= 1ull << 7;
        if (id >= 5 && id <= 9) f |= 1ull << 8;
        if (id >= 34 && id <= 36) f |= 1ull << 9;
        if (id >= 40 && id <= 43) f |= 1ull << 10;
        if (id >= 152 && id <= 154) f |= 1ull << 11;
        if (id >= 136 && id <= 138) f |= 1ull << 12;
        if (id >= 144 && id <= 146) f |= 1ull << 13;
        if (id >= 104 && id <= 113) f |= 1ull << 14;
        if (id >= 120 && id <= 127) f |= 1ull << 15;
        if (id >= 155 && id <= 157) f |= 1ull << 16;
        if (id >= 3 && id <= 4) f |= 1ull << 17;
        if (id >= 6 && id <= 8) f |= 1ull << 18;
    }
    return f;
}

} // namespace

std::string manifestV3ToJson(const V3BuildManifest& m, bool include_build_id) {
    std::ostringstream os;
    os << "{\n";
    jkey(os, "backend", 1) << "\"qwan-compiler-backend-v3\"";
    os << ",\n";
    jkey(os, "format_major", 1) << m.format_major << ",\n";
    jkey(os, "format_minor", 1) << m.format_minor << ",\n";
    jkey(os, "deterministic", 1) << (m.deterministic ? "true" : "false") << ",\n";
    jkey(os, "alignment", 1) << m.alignment << ",\n";
    jkey(os, "quantization", 1) << jsonEscape(m.quantization) << ",\n";
    jkey(os, "granularity", 1) << jsonEscape(m.granularity) << ",\n";
    jkey(os, "created_unix", 1) << m.created_unix << ",\n";
    jkey(os, "file_size", 1) << m.file_size << ",\n";
    jkey(os, "footer_offset", 1) << m.footer_offset << ",\n";
    jkey(os, "first_section_offset", 1) << m.first_section_offset << ",\n";
    jkey(os, "flags", 1) << m.flags << ",\n";
    jkey(os, "feature_bits", 1) << m.feature_bits << ",\n";
    jkey(os, "header_crc32c", 1) << jsonEscape("0x" + hexU32(m.header_crc32c)) << ",\n";
    jkey(os, "directory_crc32c", 1) << jsonEscape("0x" + hexU32(m.directory_crc32c)) << ",\n";
    jkey(os, "footer_crc32c", 1) << jsonEscape("0x" + hexU32(m.footer_crc32c)) << ",\n";
    jkey(os, "file_crc32c", 1) << jsonEscape("0x" + hexU32(m.file_crc32c)) << ",\n";
    if (include_build_id) {
        jkey(os, "build_id", 1) << jsonEscape(m.build_id) << ",\n";
    }
    jkey(os, "counts", 1) << "{\n";
    jkey(os, "section_count", 2) << m.counts.section_count << ",\n";
    jkey(os, "metadata_count", 2) << m.counts.metadata_count << ",\n";
    jkey(os, "string_count", 2) << m.counts.string_count << ",\n";
    jkey(os, "tensor_count", 2) << m.counts.tensor_count << ",\n";
    jkey(os, "sparse_count", 2) << m.counts.sparse_count << ",\n";
    jkey(os, "moe_layer_count", 2) << m.counts.moe_layer_count << ",\n";
    jkey(os, "moe_expert_count", 2) << m.counts.moe_expert_count << ",\n";
    jkey(os, "moe_map_count", 2) << m.counts.moe_map_count << ",\n";
    jkey(os, "adapter_count", 2) << m.counts.adapter_count << ",\n";
    jkey(os, "fused_kernel_count", 2) << m.counts.fused_kernel_count << ",\n";
    jkey(os, "kernel_hint_count", 2) << m.counts.kernel_hint_count << ",\n";
    jkey(os, "stream_entry_count", 2) << m.counts.stream_entry_count << ",\n";
    jkey(os, "bandwidth_hint_count", 2) << m.counts.bandwidth_hint_count << ",\n";
    jkey(os, "layout_chunk_count", 2) << m.counts.layout_chunk_count << ",\n";
    jkey(os, "offload_count", 2) << m.counts.offload_count << ",\n";
    jkey(os, "graph_node_count", 2) << m.counts.graph_node_count << ",\n";
    jkey(os, "graph_edge_count", 2) << m.counts.graph_edge_count << ",\n";
    jkey(os, "graph_attr_count", 2) << m.counts.graph_attr_count << ",\n";
    jkey(os, "section_graph_nodes", 2) << m.counts.section_graph_nodes << ",\n";
    jkey(os, "section_graph_edges", 2) << m.counts.section_graph_edges << "\n";
    os << "  },\n";

    jkey(os, "budget", 1) << "{\n";
    jkey(os, "analytical", 2) << (m.budget.analytical ? "true" : "false") << ",\n";
    jkey(os, "total_params", 2) << m.budget.total_params << ",\n";
    jkey(os, "active_params", 2) << m.budget.active_params << ",\n";
    jkey(os, "total_weight_bytes", 2) << m.budget.total_weight_bytes << ",\n";
    jkey(os, "weight_bytes_per_token", 2) << m.budget.weight_bytes_per_token << ",\n";
    jkey(os, "kv_bytes_per_token", 2) << m.budget.kv_bytes_per_token << ",\n";
    jkey(os, "shared_bytes_per_token", 2) << m.budget.shared_bytes_per_token << ",\n";
    jkey(os, "head_bytes_per_token", 2) << m.budget.head_bytes_per_token << ",\n";
    jkey(os, "total_bytes_per_token", 2) << m.budget.total_bytes_per_token << ",\n";
    jkey(os, "layer_count", 2) << m.budget.layer_count << ",\n";
    jkey(os, "weight_by_class", 2) << "[";
    for (int i = 0; i < 32; ++i) {
        if (i) os << ", ";
        os << m.budget.weight_bytes_per_token_by_class[static_cast<std::size_t>(i)];
    }
    os << "],\n";
    jkey(os, "total_by_class", 2) << "[";
    for (int i = 0; i < 32; ++i) {
        if (i) os << ", ";
        os << m.budget.total_bytes_per_token_by_class[static_cast<std::size_t>(i)];
    }
    os << "]\n  },\n";

    jkey(os, "sections", 1) << "[\n";
    for (std::size_t i = 0; i < m.sections.size(); ++i) {
        const SectionManifestEntry& s = m.sections[i];
        os << "    {\n";
        jkey(os, "id", 3) << s.id << ",\n";
        jkey(os, "kind", 3) << s.kind << ",\n";
        jkey(os, "kind_name", 3) << jsonEscape(s.kind_name) << ",\n";
        jkey(os, "name", 3) << jsonEscape(s.name) << ",\n";
        jkey(os, "flags", 3) << s.flags << ",\n";
        jkey(os, "offset", 3) << s.offset << ",\n";
        jkey(os, "size", 3) << s.size << ",\n";
        jkey(os, "count", 3) << s.count << ",\n";
        jkey(os, "crc32c", 3) << jsonEscape("0x" + hexU32(s.crc32c)) << ",\n";
        jkey(os, "crc32", 3) << jsonEscape("0x" + hexU32(s.crc32)) << ",\n";
        jkey(os, "alignment", 3) << s.alignment << ",\n";
        jkey(os, "payload_version", 3) << s.payload_version << "\n";
        os << "    }" << (i + 1 < m.sections.size() ? "," : "") << "\n";
    }
    os << "  ],\n";

    jkey(os, "tensors", 1) << "[\n";
    for (std::size_t i = 0; i < m.tensors.size(); ++i) {
        const TensorManifestEntry& t = m.tensors[i];
        os << "    {\n";
        jkey(os, "name", 3) << jsonEscape(t.name) << ",\n";
        jkey(os, "dtype", 3) << jsonEscape(t.dtype) << ",\n";
        jkey(os, "quant_scheme", 3) << t.quant_scheme << ",\n";
        jkey(os, "elem_count", 3) << t.elem_count << ",\n";
        jkey(os, "shape", 3) << shapeJson(t.shape) << ",\n";
        jkey(os, "data_offset", 3) << t.data_offset << ",\n";
        jkey(os, "data_size", 3) << t.data_size << ",\n";
        jkey(os, "data_crc32c", 3) << jsonEscape("0x" + hexU32(t.data_crc32c)) << ",\n";
        jkey(os, "scale_count", 3) << t.scale_count << ",\n";
        jkey(os, "zero_point_count", 3) << t.zero_point_count << "\n";
        os << "    }" << (i + 1 < m.tensors.size() ? "," : "") << "\n";
    }
    os << "  ]\n";
    os << "}\n";
    return os.str();
}

std::string computeBuildIdV3(const V3BuildManifest& manifest) {
    const std::string body = manifestV3ToJson(manifest, false);
    std::uint64_t h = fnv1a64(body.data(), body.size());
    const std::uint8_t crc_le[4] = {
        static_cast<std::uint8_t>(manifest.file_crc32c & 0xFFu),
        static_cast<std::uint8_t>((manifest.file_crc32c >> 8) & 0xFFu),
        static_cast<std::uint8_t>((manifest.file_crc32c >> 16) & 0xFFu),
        static_cast<std::uint8_t>((manifest.file_crc32c >> 24) & 0xFFu),
    };
    h ^= fnv1a64(crc_le, sizeof(crc_le));
    h *= 0x100000001b3ull;
    return hexU64(h);
}

void finalizeManifestV3(V3BuildManifest& manifest) {
    manifest.build_id = computeBuildIdV3(manifest);
}

std::string V3BuildResult::error() const {
    for (const Diagnostic& d : diagnostics.entries()) {
        if (d.severity == Severity::Error) {
            return d.code + ": " + d.message;
        }
    }
    return std::string();
}

bool emitQbinV3(const V3EmitterModel& model_in, const V3BuildOptions& options,
                Diagnostics& diagnostics, V3EmitOutput& out) {
    out = V3EmitOutput();
    if (options.alignment < kQbinV3MinAlignment ||
        options.alignment > kQbinV3MaxAlignment ||
        !isPow2(options.alignment)) {
        diagnostics.error("bad_option",
                          "alignment must be a power of two in [64, 2^20]");
        return false;
    }
    if (options.max_memory_bytes > kQbinV3MaxSectionSize) {
        diagnostics.error("limit_exceeded",
                          "max_memory_bytes exceeds 2^46 - 1");
        return false;
    }
    std::uint32_t chunk_align = options.streaming_chunk_align == 0
        ? 64u : options.streaming_chunk_align;
    if (chunk_align < 64 || chunk_align > (1u << 30) || !isPow2(chunk_align)) {
        diagnostics.error("bad_option",
                          "streaming_chunk_align must be power of two in [64, 2^30]");
        return false;
    }

    std::uint64_t created_unix = 0;
    if (options.determinism && !options.force_created_unix) {
        created_unix = 0;
    } else if (options.created_unix != 0) {
        created_unix = options.created_unix;
    } else if (!options.determinism) {
        created_unix = static_cast<std::uint64_t>(std::time(nullptr));
    }

    V3EmitterModel model = model_in;
    model.kernel_config.created_unix =
        model.kernel_config.created_unix == 0 ? created_unix
                                              : model.kernel_config.created_unix;
    if (model.streaming_config.max_memory_bytes == 0 &&
        options.max_memory_bytes != 0) {
        model.streaming_config.max_memory_bytes = options.max_memory_bytes;
    }

    // Prepare adapters before interning names (prepare can normalise names and
    // targets). This is the deterministic pre-finalize adapter phase.
    if (!prepareV3Adapters(model.adapters, options.adapter_hooks, diagnostics)) {
        return false;
    }

    // ------------------------------------------------------------------
    // Metadata and defaults.
    // ------------------------------------------------------------------
    if (model.metadata.size() > (1u << 20)) {
        diagnostics.error("limit_exceeded", "metadata count exceeds 2^20", 1);
        return false;
    }
    std::map<std::string, EmitterMetaEntry> meta_map;
    for (const EmitterMetaEntry& e : model.metadata) {
        if (e.key.empty()) {
            diagnostics.error("bad_meta", "metadata key must be non-empty", 1);
            return false;
        }
        if (e.key.size() > 0xFFFFFFu ||
            (e.value.kind == MetaKind::String && e.value.text.size() > 0xFFFFFFu)) {
            diagnostics.error("limit_exceeded", "metadata key/value too long", 1);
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
            e.value = MetaValue::makeString("3.0");
            meta_map.emplace(e.key, e);
        } else if (it->second.value.kind != MetaKind::String ||
                   it->second.value.text != "3.0") {
            diagnostics.error("bad_meta",
                              "format.version metadata must be string \"3.0\"", 1);
            return false;
        }
    }
    auto addDefault = [&](const std::string& k, const MetaValue& v) {
        if (meta_map.find(k) == meta_map.end()) {
            EmitterMetaEntry e;
            e.key = k;
            e.value = v;
            meta_map.emplace(k, e);
        }
    };
    addDefault("compiler.name", MetaValue::makeString("qwan-compile"));
    addDefault("compiler.version", MetaValue::makeString("3.0.0"));
    addDefault("build.created_unix", MetaValue::makeU64(created_unix));
    std::vector<EmitterMetaEntry> meta_entries;
    meta_entries.reserve(meta_map.size());
    for (const auto& kv : meta_map) meta_entries.push_back(kv.second);

    const bool want_graph = model.has_graph || !model.graph.nodes.empty();
    if (want_graph && model.graph.nodes.empty()) {
        diagnostics.error("bad_graph", "graph has no nodes", 49);
        return false;
    }

    // Pre-intern all strings referenced by generated sections.
    StringInterner interner;
    for (const EmitterMetaEntry& e : meta_entries) {
        interner.add(e.key);
        if (e.value.kind == MetaKind::String) interner.add(e.value.text);
        else if (e.value.kind == MetaKind::Bytes) interner.addBytes(e.value.bytes);
    }
    for (const V3Tensor& t : model.tensors) interner.add(t.name);
    if (want_graph) {
        collectGraphStringsV3(model.graph, model.graph_node_extras, interner,
                              diagnostics);
        if (diagnostics.hasErrors()) return false;
        if (model.kernel_config.synthesize_fused &&
            options.synthesize_fused_flag) {
            for (const EmitterEdge& e : model.graph.edges) {
                if (e.src_node >= model.graph.nodes.size() ||
                    e.dst_node >= model.graph.nodes.size()) continue;
                if (e.src_slot != 0 || e.dst_slot != 0) continue;
                interner.add("auto_fused_" +
                             model.graph.nodes[e.src_node].name + "_" +
                             model.graph.nodes[e.dst_node].name);
            }
        }
    }
    for (const V3SparseTensor& s : model.sparse_tensors) interner.add(s.name);
    for (const V3Adapter& a : model.adapters) interner.add(a.name);
    for (const V3KernelHint& h : model.kernel_hints) {
        interner.add(h.key);
        if (!h.value.empty()) interner.add(h.value);
        if (!h.variant.empty()) interner.add(h.variant);
    }
    if (!model.kernel_config.target_arch.empty())
        interner.add(model.kernel_config.target_arch);
    if (!model.kernel_config.backend.empty())
        interner.add(model.kernel_config.backend);
    if (!model.kernel_config.offload_target_arch.empty())
        interner.add(model.kernel_config.offload_target_arch);
    for (const V3FusedKernel& f : model.fused_kernels) {
        interner.add(f.name);
        if (!f.arch_str.empty()) interner.add(f.arch_str);
        if (!f.variant_str.empty()) interner.add(f.variant_str);
    }
    interner.finalize();
    if (interner.count() > kQbinV3MaxStringEntries) {
        diagnostics.error("limit_exceeded",
                          "string pool entry count exceeds 2^24 - 1", 2);
        return false;
    }

    std::vector<SectionBuf> sections;
    std::vector<MetaPatch> meta_patches;

    // Meta (1).
    {
        SectionBuf s;
        s.id = kV3SecMeta;
        s.kind = sectionKindV3(s.id);
        s.payload_version = 1;
        if (!buildMetaSection(meta_entries, interner, diagnostics, s.payload,
                              meta_patches, s.count)) {
            return false;
        }
        sections.push_back(std::move(s));
    }
    // Strings (2).
    {
        SectionBuf s;
        s.id = kV3SecStrings;
        s.kind = sectionKindV3(s.id);
        s.payload_version = 1;
        buildStringSection(interner, s.payload);
        s.count = interner.count();
        sections.push_back(std::move(s));
    }

    // ModelConfig (3), ModelSpec (4), and TokenizerCompat auto bind (20).
    std::uint32_t tokenizer_crc = 0;
    bool has_sec16 = false;
    for (const RawSection& r : model.raw_sections) {
        if (r.id == kV3SecTokenizerConfig) {
            tokenizer_crc = crc32c(r.payload.data(), r.payload.size());
            has_sec16 = true;
            break;
        }
    }
    std::uint32_t model_config_crc = 0;
    std::uint32_t model_fingerprint = 0;
    bool has_model_config_sec = false;
    if (model.has_model_config) {
        SectionBuf s;
        s.id = kV3SecModelConfig;
        s.kind = sectionKindV3(s.id);
        s.payload_version = 1;
        s.count = 1;
        if (!buildModelConfigPayload(model.model_config,
                                     has_sec16 ? tokenizer_crc : 0u,
                                     s.payload, model_fingerprint, diagnostics)) {
            return false;
        }
        model_config_crc = crc32c(s.payload.data(), s.payload.size());
        has_model_config_sec = true;
        sections.push_back(std::move(s));
    }
    if (model.model_spec.present) {
        SectionBuf s;
        s.id = kV3SecModelSpec;
        s.kind = sectionKindV3(s.id);
        s.payload_version = 1;
        s.count = 1;
        if (!buildModelSpecPayload(model.model_spec, s.payload, diagnostics)) {
            return false;
        }
        sections.push_back(std::move(s));
    }

    // Sparse (34-36).
    std::vector<std::uint32_t> sparse_ids;
    {
        SparseEmissionOutput so;
        if (!emitV3Sparse(model.sparse_tensors, diagnostics, interner, so)) {
            return false;
        }
        if (so.emitted) {
            SectionBuf dir;
            dir.id = kV3SecSparseDirectory;
            dir.kind = sectionKindV3(dir.id);
            dir.payload_version = 1;
            dir.count = so.entry_count;
            dir.payload = std::move(so.dir_payload);
            SectionBuf idx;
            idx.id = kV3SecSparseIndexData;
            idx.kind = sectionKindV3(idx.id);
            idx.flags = kV3SectionFlagBlob;
            idx.payload_version = 1;
            idx.payload = std::move(so.index_payload);
            SectionBuf val;
            val.id = kV3SecSparseValueData;
            val.kind = sectionKindV3(val.id);
            val.flags = kV3SectionFlagBlob;
            val.payload_version = 1;
            val.payload = std::move(so.value_payload);
            sections.push_back(std::move(dir));
            if (so.entry_count > 0 || !idx.payload.empty())
                sections.push_back(std::move(idx));
            if (so.entry_count > 0 || !val.payload.empty())
                sections.push_back(std::move(val));
            sparse_ids = {kV3SecSparseDirectory, kV3SecSparseIndexData,
                          kV3SecSparseValueData};
        }
    }

    // Tensors (32/33).
    V3TensorPlacementOutput placed;
    bool have_tensors = false;
    if (!model.tensors.empty()) {
        if (!placeV3Tensors(model.tensors,
                            static_cast<std::uint32_t>(model.sparse_tensors.size()),
                            options.alignment, diagnostics, interner, placed)) {
            return false;
        }
        if (placed.tensors.size() > (1u << 24)) {
            diagnostics.error("limit_exceeded", "tensor count exceeds 2^24", 32);
            return false;
        }
        SectionBuf dir;
        dir.id = kV3SecTensorDirectory;
        dir.kind = sectionKindV3(dir.id);
        dir.payload_version = 2;
        dir.count = placed.tensors.size();
        dir.payload = std::move(placed.dir_payload);
        SectionBuf data;
        data.id = kV3SecTensorData;
        data.kind = sectionKindV3(data.id);
        data.flags = kV3SectionFlagBlob;
        data.payload_version = 2;
        data.payload = std::move(placed.data_payload);
        sections.push_back(std::move(dir));
        sections.push_back(std::move(data));
        have_tensors = true;
    }

    // MoE (40-43).
    {
        MoEEmissionOutput mo;
        if (!emitV3MoE(model.moe, have_tensors ? &placed.tensors : nullptr,
                       diagnostics, mo)) {
            return false;
        }
        if (mo.emitted) {
            SectionBuf cfg;
            cfg.id = kV3SecMoEConfig;
            cfg.kind = sectionKindV3(cfg.id);
            cfg.payload_version = 1;
            cfg.count = 1;
            cfg.payload = std::move(mo.config_payload);
            sections.push_back(std::move(cfg));
            if (!mo.layers_payload.empty()) {
                SectionBuf s;
                s.id = kV3SecMoELayerTable;
                s.kind = sectionKindV3(s.id);
                s.payload_version = 1;
                s.count = mo.layer_count;
                s.payload = std::move(mo.layers_payload);
                sections.push_back(std::move(s));
            }
            if (!mo.experts_payload.empty()) {
                SectionBuf s;
                s.id = kV3SecMoEExpertTable;
                s.kind = sectionKindV3(s.id);
                s.payload_version = 1;
                s.count = mo.expert_count;
                s.payload = std::move(mo.experts_payload);
                sections.push_back(std::move(s));
            }
            if (mo.has_map && !mo.map_payload.empty()) {
                SectionBuf s;
                s.id = kV3SecMoEExpertTensorMap;
                s.kind = sectionKindV3(s.id);
                s.payload_version = 1;
                s.count = mo.map_count;
                s.payload = std::move(mo.map_payload);
                sections.push_back(std::move(s));
            }
        }
    }

    // Parse raw 53/54 summaries before graph serialization.
    V3GraphSerializeAux aux;
    for (const RawSection& r : model.raw_sections) {
        if (r.id == kV3SecOpRegistry) {
            if (!parseOpRegistryAux(r, aux, diagnostics)) return false;
        } else if (r.id == kV3SecSubgraphs) {
            if (!parseSubgraphsAux(r, aux, diagnostics)) return false;
        }
    }

    // Kernel hints (155) before graph so aux.count matches emitted hints.
    KernelHintsEmissionOutput kh;
    if (!model.kernel_hints.empty()) {
        if (!emitV3KernelHints(model.kernel_hints, interner,
                               static_cast<std::uint32_t>(placed.tensors.size()),
                               model.moe.enabled ? &model.moe : nullptr,
                               model.kernel_config, model_config_crc,
                               diagnostics, kh)) {
            return false;
        }
        if (kh.emitted) {
            aux.has_kernel_hints = true;
            aux.kernel_hint_count = kh.hint_count;
        }
    }

    // Graph (48-52).
    GraphV3Serialization gs;
    if (want_graph) {
        if (!serializeGraphV3(model.graph, interner,
                              have_tensors ? &placed.tensors : nullptr,
                              model.graph_node_extras, aux, diagnostics, gs)) {
            return false;
        }
        auto addGraph = [&](std::uint32_t id, std::uint16_t flags,
                            std::uint64_t count,
                            std::vector<std::uint8_t>&& payload, int pv) {
            SectionBuf s;
            s.id = id;
            s.kind = sectionKindV3(id);
            s.flags = flags;
            s.payload_version = static_cast<std::uint32_t>(pv);
            s.count = count;
            s.payload = std::move(payload);
            sections.push_back(std::move(s));
        };
        addGraph(kV3SecGraphMeta, 0, 1, std::move(gs.meta_payload), 2);
        addGraph(kV3SecGraphNodes, 0, gs.node_count,
                 std::move(gs.nodes_payload), 2);
        addGraph(kV3SecGraphEdges, 0, gs.edge_count,
                 std::move(gs.edges_payload), 1);
        addGraph(kV3SecGraphAttrs, 0, gs.attr_count,
                 std::move(gs.attrs_payload), 1);
        addGraph(kV3SecGraphAttrData, kV3SectionFlagBlob, 0,
                 std::move(gs.attr_data_payload), 1);
    }

    // Fused kernels (156).
    FusedEmissionOutput fo;
    std::vector<V3FusedKernel> fused = model.fused_kernels;
    if (want_graph && model.kernel_config.synthesize_fused &&
        options.synthesize_fused_flag && fused.empty()) {
        if (!synthesizeV3FusedKernels(model.graph, gs.topo_index_of_original,
                                      gs.original_of_topo, diagnostics, fused)) {
            return false;
        }
    }
    if (!fused.empty()) {
        const std::uint32_t nodes_crc =
            (want_graph && !gs.nodes_payload.empty())
                ? crc32c(gs.nodes_payload.data(), gs.nodes_payload.size())
                : 0u;
        if (!emitV3FusedKernels(fused, interner, gs.node_count,
                                gs.topo_index_of_original,
                                want_graph ? &nodes_crc : nullptr,
                                model.kernel_config, model_config_crc,
                                diagnostics, fo)) {
            return false;
        }
    }

    // Offload map (157).
    OffloadEmissionOutput oo;
    if (!model.offload_entries.empty()) {
        if (!emitV3OffloadMap(model.offload_entries, placed.tensors, interner,
                              model.kernel_config, model_config_crc,
                              diagnostics, oo)) {
            return false;
        }
    }

    // Adapters (136-138). Requires finalized interner and placed tensors.
    AdapterEmissionOutput ao;
    if (!model.adapters.empty()) {
        if (!emitV3Adapters(model.adapters, interner,
                            have_tensors ? &placed.tensors : nullptr,
                            model_config_crc,
                            has_model_config_sec ? model_fingerprint : 0u,
                            created_unix, options.adapter_hooks, diagnostics,
                            ao)) {
            return false;
        }
        if (ao.emitted) {
            SectionBuf cfg;
            cfg.id = kV3SecAdapterConfig;
            cfg.kind = sectionKindV3(cfg.id);
            cfg.payload_version = 1;
            cfg.count = 1;
            cfg.payload = std::move(ao.config_payload);
            sections.push_back(std::move(cfg));
            SectionBuf dir;
            dir.id = kV3SecAdapterDirectory;
            dir.kind = sectionKindV3(dir.id);
            dir.payload_version = 1;
            dir.count = ao.adapter_count;
            dir.payload = std::move(ao.dir_payload);
            sections.push_back(std::move(dir));
            SectionBuf data;
            data.id = kV3SecAdapterData;
            data.kind = sectionKindV3(data.id);
            data.flags = kV3SectionFlagBlob;
            data.payload_version = 1;
            data.payload = std::move(ao.data_payload);
            sections.push_back(std::move(data));
        }
    }

    // Streaming (152), bandwidth hints (153), tensor layout (154).
    StreamingEmissionOutput sp;
    if (!model.stream_entries.empty() ||
        options.synthesize_streaming_plan) {
        if (!emitV3StreamingPlan(placed.tensors, model.stream_entries,
                                 model.streaming_config,
                                 model.stream_entries.empty() &&
                                     options.synthesize_streaming_plan,
                                 diagnostics, sp)) {
            return false;
        }
    }
    BandwidthEmissionOutput bh;
    if (!model.bandwidth_hints.empty() ||
        options.synthesize_bandwidth_hints) {
        if (!emitV3BandwidthHints(
                placed.tensors, model.stream_entries, model.bandwidth_hints,
                model.bandwidth_config,
                model.bandwidth_hints.empty() &&
                    options.synthesize_bandwidth_hints,
                diagnostics, bh)) {
            return false;
        }
    }
    LayoutEmissionOutput lh;
    if (!model.layout_chunks.empty() || options.synthesize_tensor_layout) {
        if (!emitV3TensorLayout(
                placed.tensors, placed.data_payload, model.layout_chunks,
                model.layout_config,
                model.layout_chunks.empty() &&
                    options.synthesize_tensor_layout,
                diagnostics, lh)) {
            return false;
        }
    }

    auto addOptional = [&](std::uint32_t id, std::uint16_t flags,
                           std::uint64_t count,
                           const std::vector<std::uint8_t>& payload) {
        SectionBuf s;
        s.id = id;
        s.kind = sectionKindV3(id);
        s.flags = flags;
        s.payload_version = 1;
        s.count = count;
        s.payload = payload;
        sections.push_back(std::move(s));
    };
    if (kh.emitted)
        addOptional(kV3SecKernelSelectionHints, 0, kh.hint_count, kh.payload);
    if (fo.emitted)
        addOptional(kV3SecFusedKernels, 0, fo.kernel_count, fo.payload);
    if (oo.emitted)
        addOptional(kV3SecOffloadMap, 0, oo.entry_count, oo.payload);
    if (sp.emitted)
        addOptional(kV3SecStreamingPlan, kV3SectionFlagStreaming,
                    sp.entry_count, sp.payload);
    if (bh.emitted)
        addOptional(kV3SecBandwidthHints, 0, bh.hint_count, bh.payload);
    if (lh.emitted)
        addOptional(kV3SecTensorLayout, kV3SectionFlagStreaming,
                    lh.chunk_count, lh.payload);

    // Raw passthrough sections (including externally supplied 53/54).
    std::set<std::uint32_t> auto_ids;
    for (const SectionBuf& s : sections) auto_ids.insert(s.id);
    auto_ids.insert(kV3SecSectionGraph);
    if (!collectRawSections(model.raw_sections, auto_ids, diagnostics,
                            sections)) {
        return false;
    }

    // SectionGraph (5).
    std::vector<std::uint8_t> sg_payload;
    std::uint32_t sg_nodes = 0, sg_edges = 0;
    if (options.emit_section_graph) {
        std::vector<SectionBuf> preview = sections;
        SectionBuf sg;
        sg.id = kV3SecSectionGraph;
        sg.kind = sectionKindV3(sg.id);
        sg.flags = kV3SectionFlagRequired;
        sg.payload_version = 1;
        preview.push_back(sg);
        std::vector<SectionBuf> sorted = preview;
        std::sort(sorted.begin(), sorted.end(),
                  [](const SectionBuf& a, const SectionBuf& b) {
                      return a.id < b.id;
                  });
        if (!buildSectionGraphPayload(sorted, sg_payload, sg_nodes, sg_edges,
                                      diagnostics)) {
            return false;
        }
        sg.count = sg_nodes;
        sg.payload = std::move(sg_payload);
        sections.push_back(std::move(sg));
    } else {
        diagnostics.error("unsupported_feature",
                          "v3 files require SectionGraph (section 5)", 5);
        return false;
    }

    // Sort by ascending ID, reject duplicates, enforce limits.
    std::sort(sections.begin(), sections.end(),
              [](const SectionBuf& a, const SectionBuf& b) {
                  return a.id < b.id;
              });
    if (sections.size() > kQbinV3MaxSectionCount) {
        diagnostics.error("limit_exceeded", "section count exceeds 8192");
        return false;
    }
    for (std::size_t i = 0; i < sections.size(); ++i) {
        SectionBuf& s = sections[i];
        if (i > 0 && s.id == sections[i - 1].id) {
            diagnostics.error("duplicate_section",
                              "duplicate section id " + std::to_string(s.id),
                              s.id);
            return false;
        }
        if (s.kind == 0) {
            diagnostics.error("bad_section_id",
                              "unknown/reserved section id " +
                                  std::to_string(s.id), s.id);
            return false;
        }
        if (s.payload.size() > kQbinV3MaxSectionSize) {
            diagnostics.error("limit_exceeded", "section payload exceeds 2^46-1",
                              s.id);
            return false;
        }
        if (s.alignment < 64 || s.alignment > kQbinV3MaxAlignment ||
            !isPow2(s.alignment)) {
            diagnostics.error("bad_alignment", "section alignment invalid", s.id);
            return false;
        }
    }

    // ------------------------------------------------------------------
    // Layout (two-pass), directory, checksums.
    // ------------------------------------------------------------------
    const std::uint32_t section_count = static_cast<std::uint32_t>(sections.size());
    const std::uint64_t directory_offset = kQbinV3DirectoryOffset;
    const std::uint64_t directory_size =
        static_cast<std::uint64_t>(section_count) * kQbinV3DirectoryEntrySize;
    const std::uint64_t first_section_offset =
        align64V3(directory_offset + directory_size);
    std::vector<std::uint64_t> offsets(sections.size(), 0);
    std::uint64_t cursor = first_section_offset;
    for (std::size_t i = 0; i < sections.size(); ++i) {
        const std::uint64_t a = std::max<std::uint64_t>(
            kQbinV3MinAlignment, sections[i].alignment);
        std::uint64_t aligned = 0;
        if (!alignUpChecked(cursor, a, aligned) ||
            aligned > kQbinV3MaxFileSize ||
            sections[i].payload.size() >
                kQbinV3MaxFileSize - aligned) {
            diagnostics.error("overflow", "file layout overflow", sections[i].id);
            return false;
        }
        offsets[i] = aligned;
        cursor = aligned + sections[i].payload.size();
    }
    std::uint64_t footer_offset = 0;
    if (!alignUpChecked(cursor, kQbinV3MinAlignment, footer_offset) ||
        footer_offset > kQbinV3MaxFileSize - kQbinV3FooterSize) {
        diagnostics.error("limit_exceeded", "file size exceeds 2^48 - 1");
        return false;
    }
    const std::uint64_t file_size = footer_offset + kQbinV3FooterSize;

    // Patch Meta bytes offsets (absolute file offsets into Strings data).
    if (!meta_patches.empty()) {
        std::size_t strings_index = sections.size();
        for (std::size_t i = 0; i < sections.size(); ++i) {
            if (sections[i].id == kV3SecStrings) {
                strings_index = i;
                break;
            }
        }
        if (strings_index == sections.size()) {
            diagnostics.error("bad_meta", "strings section missing", 1);
            return false;
        }
        const std::uint64_t strings_off = offsets[strings_index];
        const std::uint64_t data_off =
            detail::alignUp(40ull + 16ull * interner.count(), 8);
        for (const MetaPatch& mp : meta_patches) {
            const std::uint64_t entry_off = interner.offsets()[mp.string_id];
            const std::uint64_t abs = strings_off + data_off + entry_off;
            detail::writeU64(sections[0].payload, mp.payload_offset, abs);
        }
    }

    struct DirEntry {
        std::uint32_t id = 0;
        std::uint16_t kind = 0;
        std::uint16_t flags = 0;
        std::uint64_t offset = 0;
        std::uint64_t size = 0;
        std::uint64_t count = 0;
        std::uint32_t crc32c = 0;
        std::uint32_t crc32 = 0;
        std::uint32_t alignment = 64;
        std::uint32_t payload_version = 1;
    };
    std::vector<DirEntry> dir;
    dir.reserve(sections.size());
    for (std::size_t i = 0; i < sections.size(); ++i) {
        const SectionBuf& s = sections[i];
        DirEntry d;
        d.id = s.id;
        d.kind = s.kind;
        d.flags = s.flags;
        d.offset = offsets[i];
        d.size = s.payload.size();
        d.count = s.count;
        d.crc32c = s.payload.empty()
            ? 0u : crc32c(s.payload.data(), s.payload.size());
        d.crc32 = s.payload.empty()
            ? 0u : crc32(s.payload.data(), s.payload.size());
        d.alignment = std::max<std::uint32_t>(kQbinV3MinAlignment, s.alignment);
        d.payload_version = s.payload_version;
        dir.push_back(d);
    }
    std::sort(dir.begin(), dir.end(),
              [](const DirEntry& a, const DirEntry& b) {
                  if (a.offset != b.offset) return a.offset < b.offset;
                  return a.id < b.id;
              });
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
    const std::uint32_t directory_crc =
        crc32c(directory.data(), directory.size());

    const std::uint64_t feature_bits = featureBitsForSections(sections);
    std::uint32_t header_flags = kV3HeaderFlagLe |
                                 kV3HeaderFlagZeroCopyClean |
                                 kV3HeaderFlagHasSectionGraph;
    header_flags |= kV3HeaderFlagStrictChecksums;
    if (options.determinism) header_flags |= kV3HeaderFlagDeterministic;
    if (sp.emitted) header_flags |= kV3HeaderFlagStreamingPlan;
    if (fo.emitted) header_flags |= kV3HeaderFlagFusedPlans;
    // Signatures are never emitted automatically; raw section 7 requires
    // validation and signing support, so reject rather than claim SIGNED.
    for (const SectionBuf& s : sections) {
        if (s.id == kV3SecSignatures) {
            diagnostics.error("bad_signature",
                              "v3 writer does not emit unverifiable signatures",
                              kV3SecSignatures);
            return false;
        }
        if (s.id == kV3SecIntegrityManifest) {
            diagnostics.error("bad_manifest",
                              "v3 writer does not auto-emit uncomputed SHA-256 manifest",
                              kV3SecIntegrityManifest);
            return false;
        }
    }

    std::vector<std::uint8_t> header;
    header.reserve(kQbinV3HeaderSize);
    header.insert(header.end(), {'Q', 'W', 'B', 'I', 'N', '3', 0, 0});
    detail::appendU16(header, 3);
    detail::appendU16(header, 0);
    detail::appendU32(header, 128);
    detail::appendU32(header, section_count);
    detail::appendU32(header, header_flags);
    detail::appendU32(header, kQbinV3ChecksumAlgCrc32c);
    detail::appendU32(header, 0); // header crc placeholder
    detail::appendU64(header, directory_offset);
    detail::appendU64(header, directory_size);
    detail::appendU32(header, directory_crc);
    detail::appendU32(header, 0);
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

    std::vector<std::uint8_t> buffer(static_cast<std::size_t>(file_size), 0);
    std::memcpy(buffer.data(), header.data(), header.size());
    if (!directory.empty()) {
        std::memcpy(buffer.data() + 128, directory.data(), directory.size());
    }
    for (std::size_t i = 0; i < sections.size(); ++i) {
        if (!sections[i].payload.empty()) {
            std::memcpy(buffer.data() + static_cast<std::size_t>(offsets[i]),
                        sections[i].payload.data(), sections[i].payload.size());
        }
    }
    const std::uint32_t file_crc =
        crc32c(buffer.data(), static_cast<std::size_t>(footer_offset));

    std::vector<std::uint8_t> footer;
    footer.reserve(kQbinV3FooterSize);
    footer.insert(footer.end(), {'Q', 'W', 'F', 'T', 'R', '3', 0, 0});
    detail::appendU32(footer, 64);
    detail::appendU32(footer, kQbinV3ChecksumAlgCrc32c);
    detail::appendU64(footer, directory_offset);
    detail::appendU64(footer, directory_size);
    detail::appendU32(footer, directory_crc);
    detail::appendU32(footer, 0); // footer crc placeholder
    detail::appendU64(footer, file_size);
    detail::appendU32(footer, file_crc);
    detail::appendU32(footer, 0);
    footer.insert(footer.end(), {'Q', 'E', 'N', 'D', '3', 0, 0, 0});
    const std::uint32_t footer_crc = crc32c(footer.data(), footer.size());
    detail::writeU32(footer, 36, footer_crc);
    std::memcpy(buffer.data() + static_cast<std::size_t>(footer_offset),
                footer.data(), footer.size());

    // Manifest and budget summary.
    V3BuildManifest m;
    m.format_major = 3;
    m.format_minor = 0;
    m.deterministic = options.determinism;
    m.alignment = options.alignment;
    m.quantization = quantizationName();
    m.granularity = granularityName();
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
        sm.kind_name = sectionKindNameV3(s.kind);
        sm.name = sectionNameV3(s.id);
        sm.flags = s.flags;
        sm.offset = d.offset;
        sm.size = d.size;
        sm.count = d.count;
        sm.crc32c = d.crc32c;
        sm.crc32 = d.crc32;
        sm.alignment = d.alignment;
        sm.payload_version = d.payload_version;
        m.sections.push_back(sm);
    }
    m.tensors = std::move(placed.manifest_tensors);
    m.counts.section_count = section_count;
    m.counts.metadata_count = static_cast<std::uint32_t>(meta_entries.size());
    m.counts.string_count = interner.count();
    m.counts.tensor_count = static_cast<std::uint32_t>(placed.tensors.size());
    m.counts.sparse_count = static_cast<std::uint32_t>(model.sparse_tensors.size());
    m.counts.adapter_count = static_cast<std::uint32_t>(model.adapters.size());
    m.counts.fused_kernel_count = fo.kernel_count;
    m.counts.kernel_hint_count = kh.hint_count;
    m.counts.stream_entry_count = sp.entry_count;
    m.counts.bandwidth_hint_count = bh.hint_count;
    m.counts.layout_chunk_count = lh.chunk_count;
    m.counts.offload_count = oo.entry_count;
    m.counts.graph_node_count = gs.node_count;
    m.counts.graph_edge_count = gs.edge_count;
    m.counts.graph_attr_count = gs.attr_count;
    m.counts.section_graph_nodes = sg_nodes;
    m.counts.section_graph_edges = sg_edges;
    for (const V3MoELayer& l : model.moe.layers)
        (void)l;
    m.counts.moe_layer_count = static_cast<std::uint32_t>(model.moe.layers.size());
    m.counts.moe_expert_count = static_cast<std::uint32_t>(model.moe.experts.size());
    m.counts.moe_map_count = static_cast<std::uint32_t>(model.moe.tensor_map.size());
    const V3BandwidthBudget budget =
        computeV3BandwidthBudget(model, placed.tensors);
    m.budget.total_params = budget.total_params;
    m.budget.active_params = budget.active_params;
    m.budget.total_weight_bytes = budget.total_weight_bytes;
    m.budget.weight_bytes_per_token = budget.weight_bytes_per_token;
    m.budget.kv_bytes_per_token = budget.kv_bytes_per_token;
    m.budget.shared_bytes_per_token = budget.shared_bytes_per_token;
    m.budget.head_bytes_per_token = budget.head_bytes_per_token;
    m.budget.total_bytes_per_token = budget.total_bytes_per_token;
    m.budget.layer_count = static_cast<std::uint32_t>(budget.layers.size());
    m.budget.weight_bytes_per_token_by_class =
        budget.weight_bytes_per_token_by_class;
    m.budget.total_bytes_per_token_by_class =
        budget.total_bytes_per_token_by_class;
    m.budget.analytical = true;
    finalizeManifestV3(m);

    if (options.self_validate) {
        Diagnostics vd;
        if (!validateQbinV3(buffer, vd)) {
            for (const Diagnostic& d : vd.entries()) {
                diagnostics.add(d.severity, d.code, d.message, d.section_id);
            }
            return false;
        }
    }

    if (options.write_file && !options.output_path.empty()) {
        if (!writeFileAtomic(options.output_path, buffer, diagnostics)) {
            return false;
        }
    }
    if (!options.manifest_path.empty()) {
        const std::string json = manifestV3ToJson(m, true);
        std::vector<std::uint8_t> jb(json.begin(), json.end());
        if (!writeFileAtomic(options.manifest_path, jb, diagnostics)) {
            return false;
        }
    }

    out.bytes = std::move(buffer);
    out.manifest = std::move(m);
    return true;
}

V3BuildResult compileV3(const V3EmitterModel& model,
                        const V3BuildOptions& options) {
    V3BuildResult r;
    V3EmitOutput out;
    r.ok = emitQbinV3(model, options, r.diagnostics, out);
    if (r.ok) {
        r.bytes = std::move(out.bytes);
        r.manifest = std::move(out.manifest);
        if (options.write_file) r.output_path = options.output_path;
    }
    return r;
}

V3BuildResult compileV3(const V3EmitterModel& model,
                        const V3BuildOptions& options,
                        std::vector<std::uint8_t>& out_bytes) {
    V3BuildResult r = compileV3(model, options);
    if (r.ok) out_bytes = r.bytes;
    return r;
}

V3BuildResult compileV3(const V3EmitterModel& model) {
    V3BuildOptions options;
    options.write_file = false;
    return compileV3(model, options);
}

} // namespace backend
} // namespace compiler
} // namespace qwan
