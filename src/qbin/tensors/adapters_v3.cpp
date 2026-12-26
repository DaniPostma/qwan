#include "adapters_v3.hpp"

#include <algorithm>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <limits>
#include <set>

namespace qbin {
namespace tensors {
namespace v3 {

namespace {

bool string_less_u8(const std::string& a, const std::string& b) noexcept {
    const size_t n = a.size() < b.size() ? a.size() : b.size();
    const int c = n ? std::memcmp(a.data(), b.data(), n) : 0;
    if (c != 0) return c < 0;
    return a.size() < b.size();
}

void set_feature_bit_for_id(uint32_t id, uint64_t& bits) noexcept {
    auto set = [&](unsigned b) { bits |= (1ull << b); };
    if (id == 1 || id == 3 || id == 4) set(0);
    if (id == 2) set(1);
    if (id >= 16 && id <= 20) set(2);
    if (id >= 32 && id <= 36) set(3);
    if (id >= 48 && id <= 54) set(4);
    if (id >= 64 && id <= 71) set(5);
    if (id == 80 || (id >= 82 && id <= 84)) set(6);
    if (id >= 96 && id <= 103) set(7);
    if (id >= 5 && id <= 9) set(8);
    if (id >= 34 && id <= 36) set(9);
    if (id >= 40 && id <= 43) set(10);
    if (id >= 152 && id <= 154) set(11);
    if (id >= 136 && id <= 138) set(12);
    if (id >= 144 && id <= 146) set(13);
    if (id >= 104 && id <= 113) set(14);
    if (id >= 120 && id <= 127) set(15);
    if (id >= 155 && id <= 157) set(16);
    if (id == 3 || id == 4) set(17);
    if (id == 6 || id == 7 || id == 8) set(18);
}

V3Status make_section_graph_payload(
    const std::vector<std::pair<uint32_t, std::pair<uint16_t, uint16_t>>>& nodes_in,
    bool complete, std::vector<uint8_t>& payload, uint64_t& node_count_out) {
    struct Node {
        uint32_t id;
        uint16_t kind;
        uint16_t pv;
    };
    std::vector<Node> nodes;
    nodes.reserve(nodes_in.size());
    for (const auto& n : nodes_in) nodes.push_back(Node{n.first, n.second.first, n.second.second});
    std::sort(nodes.begin(), nodes.end(), [](const Node& a, const Node& b) {
        return a.id < b.id;
    });
    const uint64_t node_count = nodes.size();
    if (node_count > (1u << 24))
        return V3Status::error("limit_exceeded", "section graph node count exceeds limit");
    uint64_t nodes_end = 0;
    uint64_t edges_off = 0;
    if (!checked_mul(node_count, 24ull, nodes_end) ||
        !checked_add(48, nodes_end, nodes_end) ||
        !checked_align_up(nodes_end, 8, edges_off))
        return V3Status::error("overflow", "section graph size overflow");
    payload.assign(static_cast<size_t>(edges_off), 0);
    wr32(payload.data() + 0, make_magic('Q', 'S', 'G', 'R'));
    wr16(payload.data() + 4, 1);
    wr16(payload.data() + 6, complete ? graph_flag::kComplete : 0);
    wr32(payload.data() + 8, static_cast<uint32_t>(node_count));
    wr32(payload.data() + 12, 0);
    wr32(payload.data() + 16, 0);
    wr32(payload.data() + 20, 0);
    wr64(payload.data() + 24, 48);
    wr64(payload.data() + 32, edges_off);
    wr64(payload.data() + 40, edges_off);
    for (size_t i = 0; i < nodes.size(); ++i) {
        uint8_t* rec = payload.data() + 48 + i * 24;
        wr32(rec + 0, nodes[i].id);
        wr16(rec + 4, nodes[i].kind);
        wr16(rec + 6, nodes[i].pv);
        wr32(rec + 8, 0);
        wr32(rec + 12, 0);
        wr64(rec + 16, 0);
    }
    node_count_out = node_count;
    return V3Status::ok();
}

struct SinkCtxV3 {
    const StreamChunkSinkV3* sink = nullptr;
    StreamExportStatsV3* stats = nullptr;
};

const TensorDescV3* cb_resolve_by_id(void* ctx, uint32_t id) {
    const StoreV3* store = static_cast<const StoreV3*>(ctx);
    return store ? store->tensor(id) : nullptr;
}
const TensorDescV3* cb_resolve_by_name(void* ctx, std::string_view name) {
    const StoreV3* store = static_cast<const StoreV3*>(ctx);
    return store ? store->tensor_by_name(name) : nullptr;
}
V3Status cb_resolve_view_by_id(void* ctx, uint32_t id, TensorViewV3& out) {
    const StoreV3* store = static_cast<const StoreV3*>(ctx);
    if (!store) return V3Status::error("bad_tensor", "null store resolver");
    return store->tensor_view(id, out);
}
V3Status cb_resolve_view_by_name(void* ctx, std::string_view name, TensorViewV3& out) {
    const StoreV3* store = static_cast<const StoreV3*>(ctx);
    if (!store) return V3Status::error("bad_tensor", "null store resolver");
    return store->tensor_view_by_name(name, out);
}
V3Status cb_default_dequant(void*, const TensorDescV3& desc,
                            const uint8_t* data, uint64_t data_size,
                            const uint8_t* scales, uint64_t scales_size,
                            const uint8_t* zero_points, uint64_t zero_points_size,
                            std::vector<float>& out) {
    return dequantize_record_to_f32(desc, data, data_size, scales, scales_size,
                                    zero_points, zero_points_size, out);
}

}  // namespace

// ---------------------------------------------------------------------------
// String pool builder
// ---------------------------------------------------------------------------

V3Status build_string_pool_v3(std::vector<std::string> strings,
                              std::vector<uint8_t>& payload,
                              std::vector<std::string>& strings_by_id) {
    payload.clear();
    strings_by_id.clear();
    std::vector<std::string> unique;
    unique.reserve(strings.size() + 1);
    for (const auto& s : strings) {
        if (s.size() >= (1u << 24))
            return V3Status::error("limit_exceeded", "string length exceeds 2^24-1");
        if (!s.empty()) unique.push_back(s);
    }
    std::sort(unique.begin(), unique.end(), string_less_u8);
    unique.erase(std::unique(unique.begin(), unique.end()), unique.end());
    std::vector<std::string> all;
    all.reserve(unique.size() + 1);
    all.emplace_back();  // ID 0 empty string
    for (const auto& s : unique) all.push_back(s);
    if (all.size() >= (1ull << 24))
        return V3Status::error("limit_exceeded", "string pool entries exceed 2^24-1");
    const uint64_t count = all.size();
    uint64_t table_end = 0, data_off = 0;
    if (!checked_mul(count, 16ull, table_end) ||
        !checked_add(40, table_end, table_end) ||
        !checked_align_up(table_end, 8, data_off))
        return V3Status::error("overflow", "string pool table size overflow");
    uint64_t data_size = 0;
    for (const auto& s : all) {
        if (!checked_add(data_size, s.size(), data_size))
            return V3Status::error("overflow", "string pool data size overflow");
    }
    uint64_t total = 0;
    if (!checked_add(data_off, data_size, total) ||
        total > static_cast<uint64_t>(std::numeric_limits<size_t>::max()))
        return V3Status::error("overflow", "string pool payload too large");
    payload.assign(static_cast<size_t>(total), 0);
    uint8_t* p = payload.data();
    wr32(p + 0, kMagicStringPool);
    wr16(p + 4, 1);
    wr16(p + 6, 0);
    wr32(p + 8, static_cast<uint32_t>(count));
    wr32(p + 12, 0);
    wr64(p + 16, 40);
    wr64(p + 24, data_off);
    wr64(p + 32, data_size);
    uint64_t off = 0;
    for (uint64_t i = 0; i < count; ++i) {
        const std::string& s = all[static_cast<size_t>(i)];
        uint8_t* rec = p + 40 + i * 16;
        wr64(rec + 0, off);
        wr32(rec + 8, static_cast<uint32_t>(s.size()));
        const uint32_t hash = s.empty()
                                  ? 0u
                                  : crc32c(reinterpret_cast<const uint8_t*>(s.data()),
                                           s.size());
        wr32(rec + 12, hash);
        if (!s.empty())
            std::memcpy(p + data_off + off, s.data(), s.size());
        off += s.size();
    }
    strings_by_id = std::move(all);
    return V3Status::ok();
}

V3Status StringPoolBuilderV3::add(std::string_view s) {
    if (built_) return V3Status::error("bad_strings", "string pool already built");
    if (s.size() >= (1u << 24))
        return V3Status::error("limit_exceeded", "string length exceeds 2^24-1");
    if (!s.empty()) strings_.emplace_back(s.data(), s.size());
    return V3Status::ok();
}

V3Status StringPoolBuilderV3::build(std::vector<uint8_t>& payload,
                                    std::vector<std::string>* strings_by_id) const {
    std::vector<std::string> ids;
    V3Status st = build_string_pool_v3(strings_, payload, ids);
    if (!st) return st;
    if (strings_by_id) *strings_by_id = ids;
    return V3Status::ok();
}

bool StringPoolBuilderV3::lookup(std::string_view s, uint32_t& id) const {
    if (s.empty()) {
        id = 0;
        return true;
    }
    std::vector<std::string> ids;
    std::vector<uint8_t> dummy;
    if (!build(dummy, &ids)) return false;
    for (size_t i = 0; i < ids.size(); ++i) {
        if (ids[i].size() == s.size() &&
            (s.empty() || std::memcmp(ids[i].data(), s.data(), s.size()) == 0)) {
            id = static_cast<uint32_t>(i);
            return true;
        }
    }
    return false;
}

// ---------------------------------------------------------------------------
// Section builders and container assembly
// ---------------------------------------------------------------------------

V3Status extract_section_blobs_v3(const StoreV3& store,
                                  std::vector<SectionBlobV3>& out_blobs) {
    out_blobs.clear();
    const auto& secs = store.sections();
    out_blobs.reserve(secs.size());
    const uint8_t* base = store.mapping().data();
    for (const auto& e : secs) {
        if (e.offset > store.mapping().size() || e.size > store.mapping().size() - e.offset)
            return V3Status::error("bad_section_bounds", "section outside mapping");
        SectionBlobV3 b;
        b.id = e.id;
        b.kind = e.kind;
        b.flags = e.flags;
        b.count = e.count;
        b.payload_version = e.payload_version;
        b.alignment = e.alignment;
        if (e.size > static_cast<uint64_t>(std::numeric_limits<size_t>::max()))
            return V3Status::error("limit_exceeded", "section payload too large to copy");
        b.payload.assign(base + e.offset, base + e.offset + e.size);
        out_blobs.push_back(std::move(b));
    }
    return V3Status::ok();
}

V3Status build_container_v3(std::vector<SectionBlobV3> blobs,
                            const ContainerBuildOptionsV3& options,
                            std::vector<uint8_t>& out_bytes) {
    out_bytes.clear();
    auto has_id = [&](uint32_t id) {
        for (const auto& b : blobs) if (b.id == id) return true;
        return false;
    };
    uint16_t kind = 0;
    if (!has_id(section_id::kStrings) && options.add_missing_string_pool) {
        SectionBlobV3 b;
        b.id = section_id::kStrings;
        b.kind = kind_id::kStrings;
        b.flags = 0;
        b.count = 1;
        b.payload_version = 1;
        std::vector<std::string> ids;
        V3Status st = build_string_pool_v3({}, b.payload, ids);
        if (!st) return st;
        blobs.push_back(std::move(b));
    }
    if (!has_id(section_id::kSectionGraph) && options.add_missing_section_graph) {
        std::vector<std::pair<uint32_t, std::pair<uint16_t, uint16_t>>> nodes;
        for (const auto& b : blobs) {
            uint16_t expected = 0;
            uint16_t k = b.kind;
            if (expected_kind_for_id(b.id, expected)) k = expected;
            nodes.push_back({b.id, {k, b.payload_version}});
        }
        nodes.push_back({section_id::kSectionGraph, {kind_id::kControlIntegrity, 1}});
        SectionBlobV3 g;
        g.id = section_id::kSectionGraph;
        g.kind = kind_id::kControlIntegrity;
        g.flags = section_flags::kRequired;
        g.payload_version = 1;
        uint64_t node_count = 0;
        V3Status st = make_section_graph_payload(nodes, options.complete_section_graph,
                                                 g.payload, node_count);
        if (!st) return st;
        g.count = node_count;
        blobs.push_back(std::move(g));
    }
    if (blobs.size() > kMaxSectionCount)
        return V3Status::error("limit_exceeded", "section count exceeds 8192");
    for (auto& b : blobs) {
        if (expected_kind_for_id(b.id, kind)) {
            if (b.kind == 0) b.kind = kind;
            if (b.kind != kind)
                return V3Status::error("bad_record_size", "known section ID kind mismatch");
            if (!is_supported_payload_version(b.id, b.payload_version))
                return V3Status::error("unsupported_feature", "unsupported payload_version");
        } else if (b.kind == 0) {
            return V3Status::error("bad_record_size", "unknown section requires explicit kind");
        }
        if ((b.flags & ~section_flags::kKnownMask) != 0 ||
            (b.flags & section_flags::kCompressed) != 0)
            return V3Status::error("unsupported_feature", "invalid section flags");
        if (!is_power_of_two(b.alignment) || b.alignment < kMinAlignment ||
            b.alignment > kMaxAlignment)
            return V3Status::error("misaligned_section", "invalid section alignment");
        if (b.payload.size() > ((1ull << 46) - 1))
            return V3Status::error("limit_exceeded", "section size exceeds limit");
    }
    std::sort(blobs.begin(), blobs.end(), [](const SectionBlobV3& a, const SectionBlobV3& b) {
        return a.id < b.id;
    });
    for (size_t i = 1; i < blobs.size(); ++i) {
        if (blobs[i].id == blobs[i - 1].id)
            return V3Status::error("duplicate_section", "duplicate section ID in build input");
    }

    uint64_t directory_size = 0;
    if (!checked_mul(blobs.size(), static_cast<uint64_t>(kDirectoryEntrySize),
                     directory_size))
        return V3Status::error("overflow", "directory size overflow");
    uint64_t first_section_offset = 0;
    if (!checked_add(kHeaderSize, directory_size, first_section_offset) ||
        !checked_align_up(first_section_offset, kMinAlignment, first_section_offset))
        return V3Status::error("overflow", "first section offset overflow");

    struct Placed {
        const SectionBlobV3* blob = nullptr;
        uint64_t offset = 0;
        uint64_t end = 0;
        uint32_t crc32c = 0;
        uint32_t crc32 = 0;
    };
    std::vector<Placed> placed;
    placed.reserve(blobs.size());
    uint64_t cursor = first_section_offset;
    for (const auto& b : blobs) {
        uint64_t off = 0;
        if (!checked_align_up(cursor, b.alignment, off))
            return V3Status::error("overflow", "section offset alignment overflow");
        uint64_t end = 0;
        if (!checked_add(off, b.payload.size(), end))
            return V3Status::error("overflow", "section end overflow");
        if (end > (1ull << 48) - 1 - kFooterSize)
            return V3Status::error("limit_exceeded", "container exceeds file size limit");
        const uint8_t* p = b.payload.empty() ? nullptr : b.payload.data();
        const size_t sz = b.payload.size();
        Placed pl;
        pl.blob = &b;
        pl.offset = off;
        pl.end = end;
        pl.crc32c = crc32c(p, sz);
        pl.crc32 = crc32(p, sz);
        placed.push_back(pl);
        if (b.payload.empty()) {
            if (!checked_add(off, kMinAlignment, cursor))
                return V3Status::error("overflow", "cursor overflow");
        } else {
            cursor = end;
        }
    }
    uint64_t footer_offset = first_section_offset;
    if (!placed.empty()) {
        const uint64_t last_end = placed.back().end;
        if (!checked_align_up(last_end, kMinAlignment, footer_offset))
            return V3Status::error("overflow", "footer offset overflow");
    }
    uint64_t file_size = 0;
    if (!checked_add(footer_offset, kFooterSize, file_size) ||
        file_size > static_cast<uint64_t>(std::numeric_limits<size_t>::max()))
        return V3Status::error("overflow", "container size overflow");

    out_bytes.assign(static_cast<size_t>(file_size), 0);
    uint8_t* base = out_bytes.data();
    for (const auto& pl : placed) {
        if (!pl.blob->payload.empty())
            std::memcpy(base + pl.offset, pl.blob->payload.data(),
                        pl.blob->payload.size());
    }
    // Directory.
    for (size_t i = 0; i < placed.size(); ++i) {
        SectionEntryV3 e;
        e.id = placed[i].blob->id;
        e.kind = placed[i].blob->kind;
        e.flags = placed[i].blob->flags;
        e.offset = placed[i].offset;
        e.size = placed[i].blob->payload.size();
        e.count = placed[i].blob->count;
        e.crc32c = placed[i].crc32c;
        e.crc32 = placed[i].crc32;
        e.alignment = placed[i].blob->alignment;
        e.payload_version = placed[i].blob->payload_version;
        write_section_entry(base + kDirectoryOffset +
                                i * static_cast<uint64_t>(kDirectoryEntrySize),
                            e);
    }
    const uint32_t directory_crc = crc32c(base + kDirectoryOffset,
                                          static_cast<size_t>(directory_size));

    ContainerHeaderV3 h;
    h.version_major = kVersionMajor;
    h.version_minor = kVersionMinor;
    h.header_size = kHeaderSize;
    h.section_count = static_cast<uint32_t>(blobs.size());
    h.flags = kHeaderFlagLe | kHeaderFlagZeroCopyClean |
              kHeaderFlagHasSectionGraph;
    if (options.strict_checksums) h.flags |= kHeaderFlagStrictChecksums;
    if (options.deterministic_build) h.flags |= kHeaderFlagDeterministicBuild;
    if (has_id(section_id::kSignatures)) h.flags |= kHeaderFlagSigned;
    if (has_id(section_id::kStreamingPlan)) h.flags |= kHeaderFlagStreamingPlan;
    if (has_id(section_id::kFusedKernels)) h.flags |= kHeaderFlagFusedPlans;
    h.checksum_alg = kChecksumAlgCrc32c;
    h.directory_offset = kDirectoryOffset;
    h.directory_size = directory_size;
    h.directory_crc32c = directory_crc;
    h.file_size = file_size;
    h.footer_offset = footer_offset;
    h.created_unix = options.created_unix;
    h.first_section_offset = first_section_offset;
    uint64_t features = 0;
    for (const auto& b : blobs) set_feature_bit_for_id(b.id, features);
    h.feature_bits = features;
    h.header_crc32c = 0;
    encode_container_header(h, base);
    wr32(base + 28, container_header_crc32c(base));

    ContainerFooterV3 f;
    f.footer_size = kFooterSize;
    f.checksum_alg = kChecksumAlgCrc32c;
    f.directory_offset = h.directory_offset;
    f.directory_size = h.directory_size;
    f.directory_crc32c = h.directory_crc32c;
    f.footer_crc32c = 0;
    f.file_size = h.file_size;
    f.file_crc32c = crc32c(base, static_cast<size_t>(footer_offset));
    encode_container_footer(f, base + footer_offset);
    wr32(base + footer_offset + 36, container_footer_crc32c(base + footer_offset));
    return V3Status::ok();
}

V3Status write_container_file_v3(const std::string& path,
                                 std::vector<SectionBlobV3> blobs,
                                 const ContainerBuildOptionsV3& options) {
    std::vector<uint8_t> bytes;
    V3Status st = build_container_v3(std::move(blobs), options, bytes);
    if (!st) return st;
    const std::string tmp = path + ".tmp";
    std::FILE* fp = std::fopen(tmp.c_str(), "wb");
    if (!fp) return V3Status::error("truncated", "unable to create temporary container file");
    const size_t written = bytes.empty() ? 0 : std::fwrite(bytes.data(), 1, bytes.size(), fp);
    const bool ok_close = std::fclose(fp) == 0;
    if (written != bytes.size() || !ok_close) {
        std::remove(tmp.c_str());
        return V3Status::error("truncated", "failed writing temporary container file");
    }
    if (std::rename(tmp.c_str(), path.c_str()) != 0) {
        std::remove(tmp.c_str());
        return V3Status::error("truncated", "failed to rename container file into place");
    }
    return V3Status::ok();
}

V3Status make_tensor_section_blobs_v3(std::vector<TensorRecordV3>& records,
                                      std::vector<SectionBlobV3>& out_blobs,
                                      uint32_t data_section_id,
                                      uint64_t alignment) {
    std::vector<uint8_t> dir, data;
    V3Status st = encode_tensor_bundle(records, dir, data, data_section_id, alignment);
    if (!st) return st;
    SectionBlobV3 d;
    d.id = section_id::kTensorDirectory;
    d.kind = kind_id::kTensors;
    d.flags = 0;
    d.count = records.size();
    d.payload_version = 2;
    d.payload = std::move(dir);
    out_blobs.push_back(std::move(d));
    if (!data.empty()) {
        SectionBlobV3 b;
        b.id = data_section_id;
        b.kind = kind_id::kTensors;
        b.flags = section_flags::kBlob;
        b.count = 0;
        b.payload_version = 2;
        b.alignment = static_cast<uint32_t>(alignment);
        b.payload = std::move(data);
        out_blobs.push_back(std::move(b));
    }
    return V3Status::ok();
}

V3Status make_sparse_section_blobs_v3(std::vector<SparseRecordV3>& records,
                                      std::vector<SectionBlobV3>& out_blobs,
                                      uint32_t index_section_id,
                                      uint32_t value_section_id) {
    std::vector<uint8_t> dir, idx, val;
    V3Status st = encode_sparse_bundle(records, dir, idx, val,
                                       index_section_id, value_section_id);
    if (!st) return st;
    SectionBlobV3 d;
    d.id = section_id::kSparseDirectory;
    d.kind = kind_id::kSparse;
    d.count = records.size();
    d.payload_version = 1;
    d.payload = std::move(dir);
    out_blobs.push_back(std::move(d));
    if (!records.empty()) {
        SectionBlobV3 ib;
        ib.id = index_section_id;
        ib.kind = kind_id::kSparse;
        ib.flags = section_flags::kBlob;
        ib.count = 0;
        ib.payload_version = 1;
        ib.payload = std::move(idx);
        out_blobs.push_back(std::move(ib));
        SectionBlobV3 vb;
        vb.id = value_section_id;
        vb.kind = kind_id::kSparse;
        vb.flags = section_flags::kBlob;
        vb.count = 0;
        vb.payload_version = 1;
        vb.payload = std::move(val);
        out_blobs.push_back(std::move(vb));
    }
    return V3Status::ok();
}

V3Status make_moe_section_blobs_v3(const MoEConfigRecV3& config,
                                   const std::vector<MoELayerRecV3>& layers,
                                   const std::vector<MoEExpertRecV3>& experts,
                                   const std::vector<MoETensorMapRecV3>& maps,
                                   std::vector<SectionBlobV3>& out_blobs) {
    std::vector<uint8_t> cfg, lay, exp, mp;
    V3Status st = encode_moe_sections(config, layers, experts, maps, cfg, lay, exp, mp);
    if (!st) return st;
    SectionBlobV3 c;
    c.id = section_id::kMoeConfig;
    c.kind = kind_id::kMoe;
    c.count = 1;
    c.payload_version = 1;
    c.payload = std::move(cfg);
    out_blobs.push_back(std::move(c));
    SectionBlobV3 l;
    l.id = section_id::kMoeLayerTable;
    l.kind = kind_id::kMoe;
    l.count = layers.size();
    l.payload_version = 1;
    l.payload = std::move(lay);
    out_blobs.push_back(std::move(l));
    SectionBlobV3 e;
    e.id = section_id::kMoeExpertTable;
    e.kind = kind_id::kMoe;
    e.count = experts.size();
    e.payload_version = 1;
    e.payload = std::move(exp);
    out_blobs.push_back(std::move(e));
    if (!maps.empty()) {
        SectionBlobV3 m;
        m.id = section_id::kMoeTensorMap;
        m.kind = kind_id::kMoe;
        m.count = maps.size();
        m.payload_version = 1;
        m.payload = std::move(mp);
        out_blobs.push_back(std::move(m));
    }
    return V3Status::ok();
}

V3Status make_streaming_plan_blob_v3(const StreamingPlanV3& plan,
                                     const std::vector<TensorDescV3>& descriptors,
                                     std::vector<SectionBlobV3>& out_blobs,
                                     bool compute_crc) {
    std::vector<uint8_t> payload;
    V3Status st = encode_streaming_plan(plan, descriptors, payload, compute_crc);
    if (!st) return st;
    SectionBlobV3 b;
    b.id = section_id::kStreamingPlan;
    b.kind = kind_id::kStreaming;
    b.count = plan.entries.size();
    b.payload_version = 1;
    b.payload = std::move(payload);
    out_blobs.push_back(std::move(b));
    return V3Status::ok();
}

V3Status make_bandwidth_hints_blob_v3(const BandwidthHeaderV3& header,
                                      const std::vector<BandwidthHintRecV3>& hints,
                                      std::vector<SectionBlobV3>& out_blobs) {
    std::vector<uint8_t> payload;
    V3Status st = encode_bandwidth_hints(header, hints, payload);
    if (!st) return st;
    SectionBlobV3 b;
    b.id = section_id::kBandwidthHints;
    b.kind = kind_id::kStreaming;
    b.count = hints.size();
    b.payload_version = 1;
    b.payload = std::move(payload);
    out_blobs.push_back(std::move(b));
    return V3Status::ok();
}

V3Status make_tensor_layout_blob_v3(const TensorLayoutHeaderV3& header,
                                    const std::vector<LayoutChunkRecV3>& chunks,
                                    std::vector<SectionBlobV3>& out_blobs) {
    std::vector<uint8_t> payload;
    V3Status st = encode_tensor_layout(header, chunks, payload);
    if (!st) return st;
    SectionBlobV3 b;
    b.id = section_id::kTensorLayout;
    b.kind = kind_id::kStreaming;
    b.count = chunks.size();
    b.payload_version = 1;
    b.payload = std::move(payload);
    out_blobs.push_back(std::move(b));
    return V3Status::ok();
}

// ---------------------------------------------------------------------------
// A24 resolver / dequant hooks
// ---------------------------------------------------------------------------

TensorResolverCallbacksV3 make_store_tensor_resolver_v3(const StoreV3& store) {
    TensorResolverCallbacksV3 cb;
    cb.ctx = const_cast<StoreV3*>(&store);
    cb.resolve_by_id = &cb_resolve_by_id;
    cb.resolve_by_name = &cb_resolve_by_name;
    cb.resolve_view_by_id = &cb_resolve_view_by_id;
    cb.resolve_view_by_name = &cb_resolve_view_by_name;
    return cb;
}

DequantKernelV3 default_dequant_kernel_v3() {
    DequantKernelV3 k;
    k.ctx = nullptr;
    k.run = &cb_default_dequant;
    return k;
}

V3Status invoke_dequant_kernel_v3(const DequantKernelV3& kernel,
                                  const TensorViewV3& view,
                                  std::vector<float>& out) {
    if (!view.valid)
        return V3Status::error("bad_tensor", "invalid tensor view");
    if (!kernel.run)
        return V3Status::error("bad_adapter", "dequant kernel callback missing");
    return kernel.run(kernel.ctx, view.desc, view.data, view.data_size,
                      view.scales, view.scales_size, view.zero_points,
                      view.zero_points_size, out);
}

// ---------------------------------------------------------------------------
// A25 streaming export
// ---------------------------------------------------------------------------

V3Status export_streaming_chunks_v3(const StoreV3& store,
                                    const StreamingSynthesisOptions& options,
                                    bool use_explicit_plan,
                                    const StreamChunkSinkV3& sink,
                                    StreamExportStatsV3& stats) {
    stats = StreamExportStatsV3();
    if (!sink.write_chunk)
        return V3Status::error("bad_adapter", "stream chunk sink callback missing");
    StreamingWeightReader reader;
    V3Status st = store.bind_streaming_reader(reader, options, use_explicit_plan);
    if (!st) return st;
    for (;;) {
        ChunkWindowV3 chunk;
        StreamPollResultV3 pr = reader.next(chunk);
        if (pr.state == StreamPollState::kEnd) {
            if (!pr.status) return pr.status;
            break;
        }
        if (pr.state == StreamPollState::kWouldBlock) {
            return V3Status::error("bad_streaming_plan",
                                   "streaming reader unexpectedly would block");
        }
        st = sink.write_chunk(sink.ctx, chunk);
        if (!st) {
            reader.release(chunk);
            return st;
        }
        uint64_t nb = 0;
        if (!checked_add(stats.bytes, chunk.size, nb))
            return V3Status::error("overflow", "stream export byte counter overflow");
        stats.bytes = nb;
        ++stats.chunks;
        if (reader.effective_plan().entries.size() > 0)
            stats.entries = reader.effective_plan().entries.size();
        st = reader.release(chunk);
        if (!st) return st;
    }
    return V3Status::ok();
}

}  // namespace v3
}  // namespace tensors
}  // namespace qbin
