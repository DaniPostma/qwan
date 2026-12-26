#include "store_v3.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <set>
#include <unordered_set>

#include <cerrno>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

namespace qbin {
namespace tensors {
namespace v3 {

using namespace section_id;

namespace {

bool all_zero(const uint8_t* p, uint64_t n) noexcept {
    for (uint64_t i = 0; i < n; ++i) {
        if (p[i] != 0) return false;
    }
    return true;
}

const uint8_t* bytes_at(const uint8_t* base, uint64_t file_size, uint64_t off,
                        uint64_t len) noexcept {
    if (!base || off > file_size || len > file_size - off) return nullptr;
    return base + off;
}

}  // namespace

// ---------------------------------------------------------------------------
// Header / footer codecs
// ---------------------------------------------------------------------------

void encode_container_header(const ContainerHeaderV3& h, uint8_t* rec) noexcept {
    std::memset(rec, 0, kHeaderSize);
    std::memcpy(rec + 0, kHeaderMagicBytes.data(), 8);
    wr16(rec + 8, h.version_major);
    wr16(rec + 10, h.version_minor);
    wr32(rec + 12, h.header_size);
    wr32(rec + 16, h.section_count);
    wr32(rec + 20, h.flags);
    wr32(rec + 24, h.checksum_alg);
    wr32(rec + 28, h.header_crc32c);
    wr64(rec + 32, h.directory_offset);
    wr64(rec + 40, h.directory_size);
    wr32(rec + 48, h.directory_crc32c);
    wr64(rec + 56, h.file_size);
    wr64(rec + 64, h.footer_offset);
    wr64(rec + 72, h.created_unix);
    wr64(rec + 80, h.feature_bits);
    wr64(rec + 88, h.first_section_offset);
}

void encode_container_footer(const ContainerFooterV3& f, uint8_t* rec) noexcept {
    std::memset(rec, 0, kFooterSize);
    std::memcpy(rec + 0, kFooterMagicBytes.data(), 8);
    std::memcpy(rec + 56, kEndMagicBytes.data(), 8);
    wr32(rec + 8, f.footer_size);
    wr32(rec + 12, f.checksum_alg);
    wr64(rec + 16, f.directory_offset);
    wr64(rec + 24, f.directory_size);
    wr32(rec + 32, f.directory_crc32c);
    wr32(rec + 36, f.footer_crc32c);
    wr64(rec + 40, f.file_size);
    wr32(rec + 48, f.file_crc32c);
}

uint32_t container_header_crc32c(const uint8_t* rec) noexcept {
    if (!rec) return 0;
    uint8_t copy[kHeaderSize];
    std::memcpy(copy, rec, kHeaderSize);
    std::memset(copy + 28, 0, 4);
    return crc32c(copy, kHeaderSize);
}

uint32_t container_footer_crc32c(const uint8_t* rec) noexcept {
    if (!rec) return 0;
    uint8_t copy[kFooterSize];
    std::memcpy(copy, rec, kFooterSize);
    std::memset(copy + 36, 0, 4);
    return crc32c(copy, kFooterSize);
}

V3Status decode_container_header(const uint8_t* rec, size_t size,
                                 ContainerHeaderV3& out) {
    out = ContainerHeaderV3();
    if (!rec || size < kHeaderSize)
        return V3Status::error("truncated", "container header truncated");
    if (std::memcmp(rec, kHeaderMagicBytes.data(), 8) != 0)
        return V3Status::error("bad_magic", "container header magic mismatch");
    const uint16_t major = rd16(rec + 8);
    const uint16_t minor = rd16(rec + 10);
    if (major != kVersionMajor)
        return V3Status::error("unsupported_version", "unsupported container major version");
    if (minor != kVersionMinor)
        return V3Status::error("unsupported_feature", "unsupported container minor version");
    out.version_major = major;
    out.version_minor = minor;
    out.header_size = rd32(rec + 12);
    out.section_count = rd32(rec + 16);
    out.flags = rd32(rec + 20);
    out.checksum_alg = rd32(rec + 24);
    out.header_crc32c = rd32(rec + 28);
    out.directory_offset = rd64(rec + 32);
    out.directory_size = rd64(rec + 40);
    out.directory_crc32c = rd32(rec + 48);
    out.file_size = rd64(rec + 56);
    out.footer_offset = rd64(rec + 64);
    out.created_unix = rd64(rec + 72);
    out.feature_bits = rd64(rec + 80);
    out.first_section_offset = rd64(rec + 88);
    return V3Status::ok();
}

V3Status decode_container_footer(const uint8_t* rec, size_t size,
                                 ContainerFooterV3& out) {
    out = ContainerFooterV3();
    if (!rec || size < kFooterSize)
        return V3Status::error("truncated", "container footer truncated");
    if (std::memcmp(rec, kFooterMagicBytes.data(), 8) != 0)
        return V3Status::error("bad_footer", "container footer magic mismatch");
    if (std::memcmp(rec + 56, kEndMagicBytes.data(), 8) != 0)
        return V3Status::error("bad_footer", "container end magic mismatch");
    out.footer_size = rd32(rec + 8);
    out.checksum_alg = rd32(rec + 12);
    out.directory_offset = rd64(rec + 16);
    out.directory_size = rd64(rec + 24);
    out.directory_crc32c = rd32(rec + 32);
    out.footer_crc32c = rd32(rec + 36);
    out.file_size = rd64(rec + 40);
    out.file_crc32c = rd32(rec + 48);
    return V3Status::ok();
}

// ---------------------------------------------------------------------------
// Section graph (section 5)
// ---------------------------------------------------------------------------

V3Status decode_section_graph(const uint8_t* payload, size_t size,
                              const std::vector<SectionEntryV3>& sections,
                              uint64_t expected_node_count,
                              SectionGraphViewV3& out) {
    out = SectionGraphViewV3();
    if (!payload || size < 48)
        return V3Status::error("bad_section_graph", "section graph payload truncated");
    if (rd32(payload + 0) != make_magic('Q', 'S', 'G', 'R'))
        return V3Status::error("bad_section_graph", "section graph magic mismatch");
    if (rd16(payload + 4) != 1)
        return V3Status::error("unsupported_feature", "unsupported section graph version");
    const uint16_t flags = rd16(payload + 6);
    if ((flags & ~graph_flag::kHeaderKnownMask) != 0)
        return V3Status::error("bad_section_graph", "section graph flags reserved bits set");
    const uint32_t node_count = rd32(payload + 8);
    const uint32_t edge_count = rd32(payload + 12);
    const uint32_t ref_count = rd32(payload + 16);
    if (rd32(payload + 20) != 0)
        return V3Status::error("bad_section_graph", "section graph reserved0 nonzero");
    const uint64_t nodes_off = rd64(payload + 24);
    const uint64_t edges_off = rd64(payload + 32);
    const uint64_t refs_off = rd64(payload + 40);
    if (nodes_off != 48)
        return V3Status::error("bad_section_graph", "section graph nodes_off must be 48");
    if (node_count != expected_node_count ||
        node_count != static_cast<uint64_t>(sections.size()))
        return V3Status::error("bad_section_graph", "section graph node_count mismatch");
    if (node_count > (1u << 24))
        return V3Status::error("limit_exceeded", "section graph nodes exceed limit");
    if (edge_count > (1u << 26))
        return V3Status::error("limit_exceeded", "section graph edges exceed limit");
    uint64_t nodes_end = 0;
    if (!checked_mul(node_count, 24ull, nodes_end) ||
        !checked_add(nodes_off, nodes_end, nodes_end))
        return V3Status::error("overflow", "section graph node table overflow");
    uint64_t expected_edges_off = 0;
    if (!checked_align_up(nodes_end, 8, expected_edges_off) ||
        edges_off != expected_edges_off)
        return V3Status::error("bad_section_graph", "section graph edges_off mismatch");
    uint64_t edges_end = 0;
    if (!checked_mul(static_cast<uint64_t>(edge_count), 16ull, edges_end) ||
        !checked_add(edges_off, edges_end, edges_end))
        return V3Status::error("overflow", "section graph edge table overflow");
    uint64_t expected_refs_off = 0;
    if (!checked_align_up(edges_end, 8, expected_refs_off) ||
        refs_off != expected_refs_off)
        return V3Status::error("bad_section_graph", "section graph refs_off mismatch");
    uint64_t refs_end = 0;
    if (!checked_mul(static_cast<uint64_t>(ref_count), 24ull, refs_end) ||
        !checked_add(refs_off, refs_end, refs_end) || refs_end != size)
        return V3Status::error("bad_section_graph", "section graph payload size mismatch");
    if (edges_off > size || refs_off > size)
        return V3Status::error("bad_section_graph", "section graph offsets out of bounds");
    if (!all_zero(payload + nodes_end, edges_off - nodes_end) ||
        !all_zero(payload + edges_end, refs_off - edges_end))
        return V3Status::error("bad_section_graph", "section graph padding nonzero");

    out.version = 1;
    out.flags = flags;
    out.nodes.reserve(node_count);
    out.edges.reserve(edge_count);
    out.refs.reserve(ref_count);

    // Nodes sorted by section_id and must cover exactly the directory.
    std::vector<SectionEntryV3> sorted_sections = sections;
    std::sort(sorted_sections.begin(), sorted_sections.end(),
              [](const SectionEntryV3& a, const SectionEntryV3& b) {
                  return a.id < b.id;
              });
    for (uint32_t i = 0; i < node_count; ++i) {
        const uint8_t* rec = payload + nodes_off + static_cast<uint64_t>(i) * 24;
        SectionGraphNodeV3 n;
        n.section_id = rd32(rec + 0);
        n.kind = rd16(rec + 4);
        n.payload_version = rd16(rec + 6);
        n.dep_off = rd32(rec + 8);
        n.dep_count = rd32(rec + 12);
        if (rd64(rec + 16) != 0)
            return V3Status::error("bad_section_graph", "section node reserved nonzero");
        if (n.section_id != sorted_sections[i].id)
            return V3Status::error("bad_section_graph", "section nodes do not match directory");
        if (n.kind != sorted_sections[i].kind ||
            n.payload_version != sorted_sections[i].payload_version)
            return V3Status::error("bad_section_graph", "section node kind/version mismatch");
        uint64_t dep_end = 0;
        if (!checked_add(n.dep_off, n.dep_count, dep_end) || dep_end > edge_count)
            return V3Status::error("bad_section_graph", "section node edge slice out of range");
        if (i == 0) {
            if (n.dep_off != 0)
                return V3Status::error("bad_section_graph", "first node edge slice must start at 0");
        } else {
            const SectionGraphNodeV3& prev = out.nodes.back();
            if (static_cast<uint64_t>(prev.dep_off) + prev.dep_count != n.dep_off)
                return V3Status::error("bad_section_graph", "node edge slices not contiguous");
        }
        out.nodes.push_back(n);
    }
    if (!out.nodes.empty() &&
        static_cast<uint64_t>(out.nodes.back().dep_off) + out.nodes.back().dep_count !=
            edge_count)
        return V3Status::error("bad_section_graph", "node edge slices do not cover all edges");

    std::unordered_map<uint32_t, size_t> section_index;
    section_index.reserve(sections.size() * 2 + 1);
    for (size_t i = 0; i < sections.size(); ++i)
        section_index.emplace(sections[i].id, i);
    std::unordered_map<uint32_t, size_t> node_index;
    node_index.reserve(out.nodes.size() * 2 + 1);
    for (size_t i = 0; i < out.nodes.size(); ++i)
        node_index.emplace(out.nodes[i].section_id, i);

    for (uint32_t i = 0; i < edge_count; ++i) {
        const uint8_t* rec = payload + edges_off + static_cast<uint64_t>(i) * 16;
        SectionGraphEdgeV3 e;
        e.src_section = rd32(rec + 0);
        e.dst_section = rd32(rec + 4);
        e.relation = rd16(rec + 8);
        e.flags = rd16(rec + 10);
        e.aux = rd32(rec + 12);
        if ((e.flags & ~graph_flag::kEdgeKnownMask) != 0)
            return V3Status::error("bad_section_graph", "section edge reserved flags set");
        if (e.relation < 1 || e.relation > graph_flag::kRelationMaxValid)
            return V3Status::error("bad_section_graph", "section edge relation invalid");
        if (e.src_section == e.dst_section)
            return V3Status::error("bad_section_graph", "section graph self edge");
        auto sit = node_index.find(e.src_section);
        if (sit == node_index.end())
            return V3Status::error("bad_section_graph", "edge source not in directory");
        const SectionGraphNodeV3& owner = out.nodes[sit->second];
        if (i < owner.dep_off || i >= static_cast<uint64_t>(owner.dep_off) + owner.dep_count)
            return V3Status::error("bad_section_graph", "edge outside owning node slice");
        if (i > owner.dep_off) {
            const SectionGraphEdgeV3& prev = out.edges.back();
            if (prev.src_section != e.src_section)
                return V3Status::error("bad_section_graph", "edge slice src mismatch");
            if (prev.dst_section > e.dst_section ||
                (prev.dst_section == e.dst_section && prev.relation >= e.relation))
                return V3Status::error("bad_section_graph", "node edges not sorted/unique");
        } else if (i != owner.dep_off) {
            return V3Status::error("bad_section_graph", "edge slice offset mismatch");
        }
        if (section_index.find(e.dst_section) == section_index.end()) {
            if ((e.flags & graph_flag::kEdgeOptional) == 0)
                return V3Status::error("bad_section_graph",
                                       "non-optional edge targets absent section");
        }
        out.edges.push_back(e);
    }

    // DAG check (iterative Kahn over all nodes/edges).
    std::vector<uint32_t> indegree(out.nodes.size(), 0);
    std::vector<std::vector<size_t>> adj(out.nodes.size());
    for (const auto& e : out.edges) {
        auto s = node_index.find(e.src_section);
        auto d = node_index.find(e.dst_section);
        if (s == node_index.end() || d == node_index.end()) continue;
        // src depends on dst: orient topological order dst -> src.
        adj[d->second].push_back(s->second);
        ++indegree[s->second];
    }
    std::vector<size_t> queue;
    queue.reserve(out.nodes.size());
    for (size_t i = 0; i < indegree.size(); ++i)
        if (indegree[i] == 0) queue.push_back(i);
    size_t head = 0, visited = 0;
    while (head < queue.size()) {
        const size_t n = queue[head++];
        ++visited;
        for (size_t m : adj[n]) {
            if (--indegree[m] == 0) queue.push_back(m);
        }
    }
    if (visited != out.nodes.size())
        return V3Status::error("bad_section_graph", "section graph contains a cycle");

    for (uint32_t i = 0; i < ref_count; ++i) {
        const uint8_t* rec = payload + refs_off + static_cast<uint64_t>(i) * 24;
        SectionGraphRefV3 r;
        r.from_section = rd32(rec + 0);
        r.to_section = rd32(rec + 4);
        r.kind = rd16(rec + 8);
        r.flags = rd16(rec + 10);
        r.ref_index = rd32(rec + 12);
        r.aux = rd64(rec + 16);
        if ((r.flags & ~graph_flag::kRefKnownMask) != 0)
            return V3Status::error("bad_section_ref", "section ref reserved flags set");
        if (r.kind < 1 || r.kind > graph_flag::kRefKindMaxValid)
            return V3Status::error("bad_section_ref", "section ref kind invalid");
        auto fit = section_index.find(r.from_section);
        if (fit == section_index.end())
            return V3Status::error("bad_section_ref", "section ref from_section absent");
        if (section_index.find(r.to_section) == section_index.end()) {
            if ((r.flags & graph_flag::kRefOptional) == 0)
                return V3Status::error("bad_section_ref",
                                       "non-optional ref targets absent section");
        }
        const SectionEntryV3& from = sections[fit->second];
        const bool fixed_count = (from.flags & section_flags::kBlob) == 0 &&
                                 from.kind != kind_id::kStrings &&
                                 from.kind != kind_id::kMetadata;
        if (fixed_count && r.ref_index >= from.count)
            return V3Status::error("bad_section_ref", "section ref ref_index out of range");
        if (!out.refs.empty()) {
            const SectionGraphRefV3& prev = out.refs.back();
            const bool greater =
                prev.from_section < r.from_section ||
                (prev.from_section == r.from_section &&
                 (prev.to_section < r.to_section ||
                  (prev.to_section == r.to_section &&
                   (prev.kind < r.kind ||
                    (prev.kind == r.kind && prev.ref_index < r.ref_index)))));
            if (!greater)
                return V3Status::error("bad_section_ref",
                                       "section refs not sorted/unique");
        }
        out.refs.push_back(r);
    }
    return V3Status::ok();
}

// ---------------------------------------------------------------------------
// MappedFileV3
// ---------------------------------------------------------------------------

MappedFileV3::~MappedFileV3() { close(); }

MappedFileV3::MappedFileV3(MappedFileV3&& other) noexcept
    : fd_(other.fd_),
      data_(other.data_),
      size_(other.size_),
      path_(std::move(other.path_)),
      open_(other.open_) {
    other.fd_ = -1;
    other.data_ = nullptr;
    other.size_ = 0;
    other.open_ = false;
}

MappedFileV3& MappedFileV3::operator=(MappedFileV3&& other) noexcept {
    if (this != &other) {
        close();
        fd_ = other.fd_;
        data_ = other.data_;
        size_ = other.size_;
        path_ = std::move(other.path_);
        open_ = other.open_;
        other.fd_ = -1;
        other.data_ = nullptr;
        other.size_ = 0;
        other.open_ = false;
    }
    return *this;
}

V3Status MappedFileV3::open(const std::string& path) {
    close();
#ifdef _WIN32
    (void)path;
    return V3Status::error("unsupported_feature", "mmap store is not implemented on Windows");
#else
    const int fd = ::open(path.c_str(), O_RDONLY);
    if (fd < 0)
        return V3Status::error("truncated", "unable to open container file");
    struct stat st;
    if (::fstat(fd, &st) != 0) {
        ::close(fd);
        return V3Status::error("truncated", "unable to stat container file");
    }
    if (st.st_size < 0) {
        ::close(fd);
        return V3Status::error("truncated", "negative container file size");
    }
    const uint64_t file_size = static_cast<uint64_t>(st.st_size);
    if (file_size > (1ull << 48) - 1) {
        ::close(fd);
        return V3Status::error("limit_exceeded", "container file exceeds 2^48-1 bytes");
    }
    const uint8_t* data = nullptr;
    if (file_size > 0) {
        void* p = ::mmap(nullptr, static_cast<size_t>(file_size), PROT_READ,
                         MAP_PRIVATE, fd, 0);
        if (p == MAP_FAILED) {
            ::close(fd);
            return V3Status::error("truncated", "mmap of container failed");
        }
        data = static_cast<const uint8_t*>(p);
    }
    fd_ = fd;
    data_ = data;
    size_ = file_size;
    path_ = path;
    open_ = true;
    return V3Status::ok();
#endif
}

void MappedFileV3::close() noexcept {
#ifndef _WIN32
    if (data_ && size_ > 0)
        ::munmap(const_cast<uint8_t*>(data_), static_cast<size_t>(size_));
    if (fd_ >= 0) ::close(fd_);
#endif
    fd_ = -1;
    data_ = nullptr;
    size_ = 0;
    path_.clear();
    open_ = false;
}

// ---------------------------------------------------------------------------
// StoreV3 open / validation
// ---------------------------------------------------------------------------

void StoreV3::close() noexcept {
    open_ = false;
    file_.close();
    header_ = ContainerHeaderV3();
    footer_ = ContainerFooterV3();
    sections_.clear();
    section_by_id_.clear();
    section_verified_.clear();
    has_section_graph_ = false;
    graph_ = SectionGraphViewV3();
    has_strings_ = false;
    string_pool_ = StringPoolView();
    has_tensor_dir_ = false;
    tensors_.clear();
    has_sparse_ = false;
    sparse_header_ = SparseDirHeaderV3();
    sparse_descriptors_.clear();
    has_moe_ = false;
    moe_config_ = MoEConfigRecV3();
    moe_layers_.clear();
    moe_experts_.clear();
    moe_maps_.clear();
    has_streaming_plan_ = false;
    streaming_plan_ = StreamingPlanV3();
    has_bandwidth_hints_ = false;
    bandwidth_header_ = BandwidthHeaderV3();
    bandwidth_hints_.clear();
    has_tensor_layout_ = false;
    layout_header_ = TensorLayoutHeaderV3();
    layout_chunks_.clear();
}

bool StoreV3::lookup_section_for_callback(uint32_t section_id, const uint8_t*& data,
                                          uint64_t& size) const noexcept {
    const SectionEntryV3* e = find_section(section_id);
    if (!e) return false;
    const uint8_t* p = bytes_at(file_.data(), file_.size(), e->offset, e->size);
    if (!p) return false;
    data = p;
    size = e->size;
    return true;
}

bool StoreV3::section_lookup_callback(void* ctx, uint32_t section_id,
                                      const uint8_t*& data, uint64_t& size) noexcept {
    if (!ctx) return false;
    return static_cast<const StoreV3*>(ctx)->lookup_section_for_callback(
        section_id, data, size);
}

const SectionEntryV3* StoreV3::find_section(uint32_t section_id) const noexcept {
    auto it = section_by_id_.find(section_id);
    if (it == section_by_id_.end()) return nullptr;
    return &sections_[it->second];
}

bool StoreV3::has_section(uint32_t section_id) const noexcept {
    return section_by_id_.find(section_id) != section_by_id_.end();
}

bool StoreV3::section_span(uint32_t section_id, const uint8_t*& data,
                           uint64_t& size) const noexcept {
    return lookup_section_for_callback(section_id, data, size);
}

V3Status StoreV3::open(const std::string& path, StoreV3& out,
                       const StoreOpenOptionsV3& options) {
    out.close();
    V3Status st = out.open_impl(path, options);
    if (!st) out.close();
    return st;
}

V3Status StoreV3::validate_file(const std::string& path,
                                const StoreOpenOptionsV3& options) {
    StoreV3 tmp;
    return open(path, tmp, options);
}

V3Status StoreV3::validate_directory(const uint8_t* directory_bytes,
                                     uint64_t directory_size) {
    const uint8_t* base = file_.data();
    if (!directory_bytes || directory_size != header_.directory_size)
        return V3Status::error("bad_directory_crc", "directory bytes unavailable");
    if (header_.section_count > kMaxSectionCount)
        return V3Status::error("limit_exceeded", "section_count exceeds 8192");
    uint64_t expected_size = 0;
    if (!checked_mul(header_.section_count, static_cast<uint64_t>(kDirectoryEntrySize),
                     expected_size) ||
        expected_size != directory_size)
        return V3Status::error("bad_record_size", "directory_size mismatch");

    sections_.clear();
    section_by_id_.clear();
    sections_.reserve(header_.section_count);
    section_by_id_.reserve(header_.section_count * 2 + 1);

    uint64_t prev_offset = 0;
    uint64_t prev_end = 0;
    bool have_prev = false;
    for (uint32_t i = 0; i < header_.section_count; ++i) {
        SectionEntryV3 e;
        if (!parse_section_entry(directory_bytes +
                                     static_cast<uint64_t>(i) * kDirectoryEntrySize,
                                 e))
            return V3Status::error("bad_record_size", "section entry reserved fields nonzero");
        if ((e.flags & ~section_flags::kKnownMask) != 0 ||
            (e.flags & section_flags::kCompressed) != 0)
            return V3Status::error("unsupported_feature", "section flags reserved/compressed bit set");
        uint16_t expected_kind = 0;
        const bool known_id = expected_kind_for_id(e.id, expected_kind);
        if (known_id && e.kind != expected_kind)
            return V3Status::error("bad_record_size", "known section ID has wrong kind");
        if (!known_id && (e.flags & section_flags::kRequired) != 0)
            return V3Status::error("unknown_required_section",
                                   "unknown required section ID");
        if (known_id && !is_supported_payload_version(e.id, e.payload_version))
            return V3Status::error("unsupported_feature", "unsupported section payload_version");
        if (!is_power_of_two(e.alignment) || e.alignment < kMinAlignment ||
            e.alignment > kMaxAlignment)
            return V3Status::error("misaligned_section", "section alignment out of range");
        if (e.size > (1ull << 46) - 1)
            return V3Status::error("limit_exceeded", "section size exceeds limit");
        uint64_t end = 0;
        if (!checked_add(e.offset, e.size, end))
            return V3Status::error("overflow", "section offset+size overflow");
        if (e.offset > header_.footer_offset || end > header_.footer_offset)
            return V3Status::error("bad_section_bounds", "section payload out of bounds");
        const uint64_t align = e.alignment > kMinAlignment ? e.alignment : kMinAlignment;
        if ((e.offset % align) != 0)
            return V3Status::error("misaligned_section", "section payload misaligned");
        if (have_prev) {
            if (e.offset < prev_offset)
                return V3Status::error("bad_section_order",
                                       "directory entries not sorted by offset");
            if (e.offset < prev_end)
                return V3Status::error("section_overlap", "section payloads overlap");
            if (e.offset > prev_end) {
                const uint8_t* gap = bytes_at(base, file_.size(), prev_end,
                                              e.offset - prev_end);
                if (!gap || !all_zero(gap, e.offset - prev_end))
                    return V3Status::error("bad_section_bounds", "nonzero gap between sections");
            }
        } else {
            if (e.offset < header_.first_section_offset)
                return V3Status::error("bad_section_bounds",
                                       "section starts before first_section_offset");
            if (e.offset > header_.first_section_offset) {
                const uint8_t* gap = bytes_at(base, file_.size(),
                                              header_.first_section_offset,
                                              e.offset - header_.first_section_offset);
                if (!gap || !all_zero(gap, e.offset - header_.first_section_offset))
                    return V3Status::error("bad_section_bounds",
                                           "nonzero gap after directory");
            }
        }
        if (!section_by_id_.emplace(e.id, sections_.size()).second)
            return V3Status::error("duplicate_section", "duplicate section ID");
        sections_.push_back(e);
        prev_offset = e.offset;
        prev_end = end;
        have_prev = true;
    }
    return V3Status::ok();
}

V3Status StoreV3::open_impl(const std::string& path,
                            const StoreOpenOptionsV3& options) {
    V3Status st = file_.open(path);
    if (!st) return st;
    if (!file_.is_open())
        return V3Status::error("truncated", "mapping not open");
    const uint8_t* base = file_.data();
    const uint64_t file_size = file_.size();
    if (file_size < static_cast<uint64_t>(kHeaderSize) + kFooterSize)
        return V3Status::error("truncated", "file shorter than header plus footer");

    st = decode_container_header(base, static_cast<size_t>(file_size), header_);
    if (!st) return st;
    if (header_.header_size != kHeaderSize)
        return V3Status::error("bad_record_size", "header_size must be 128");
    if ((header_.flags & ~kHeaderFlagKnownMask) != 0)
        return V3Status::error("unsupported_feature", "unknown header flag bits set");
    if ((header_.flags & kHeaderFlagRequiredMask) != kHeaderFlagRequiredMask)
        return V3Status::error("unsupported_feature", "required header flag bits missing");
    if (header_.checksum_alg != kChecksumAlgCrc32c)
        return V3Status::error("unsupported_feature", "checksum_alg must be 1");
    if (rd32(base + 52) != 0 || rd64(base + 96) != 0 || rd64(base + 104) != 0 ||
        rd64(base + 112) != 0 || rd64(base + 120) != 0)
        return V3Status::error("unsupported_feature", "header reserved fields nonzero");
    if ((header_.feature_bits & ~kFeatureKnownMask) != 0)
        return V3Status::error("unsupported_feature", "feature_bits reserved bits set");
    if (header_.section_count > kMaxSectionCount)
        return V3Status::error("limit_exceeded", "section_count exceeds 8192");
    if (header_.directory_offset != kDirectoryOffset)
        return V3Status::error("bad_record_size", "directory_offset must be 128");
    uint64_t expected_dir_size = 0;
    if (!checked_mul(header_.section_count, static_cast<uint64_t>(kDirectoryEntrySize),
                     expected_dir_size) ||
        header_.directory_size != expected_dir_size)
        return V3Status::error("bad_record_size", "directory_size mismatch");
    uint64_t expected_first = 0;
    if (!checked_add(static_cast<uint64_t>(kHeaderSize), header_.directory_size,
                     expected_first) ||
        !checked_align_up(expected_first, kMinAlignment, expected_first) ||
        header_.first_section_offset != expected_first)
        return V3Status::error("bad_record_size", "first_section_offset mismatch");
    if (header_.file_size > file_size)
        return V3Status::error("truncated", "file shorter than header file_size");
    if (header_.file_size != file_size)
        return V3Status::error("bad_footer", "file_size does not match actual size");
    if (header_.footer_offset + kFooterSize != header_.file_size ||
        header_.footer_offset < header_.first_section_offset)
        return V3Status::error("bad_footer", "footer_offset mismatch");
    if (header_.header_crc32c != container_header_crc32c(base))
        return V3Status::error("bad_header_crc", "header CRC32C mismatch");

    const uint8_t* footer_bytes = base + header_.footer_offset;
    st = decode_container_footer(footer_bytes, kFooterSize, footer_);
    if (!st) return st;
    if (footer_.footer_size != kFooterSize)
        return V3Status::error("bad_footer", "footer_size must be 64");
    if (footer_.checksum_alg != kChecksumAlgCrc32c)
        return V3Status::error("bad_footer", "footer checksum_alg mismatch");
    if (footer_.directory_offset != header_.directory_offset ||
        footer_.directory_size != header_.directory_size ||
        footer_.directory_crc32c != header_.directory_crc32c ||
        footer_.file_size != header_.file_size)
        return V3Status::error("bad_footer", "footer copies disagree with header");
    if (rd32(footer_bytes + 52) != 0)
        return V3Status::error("bad_footer", "footer reserved field nonzero");
    if (footer_.footer_crc32c != container_footer_crc32c(footer_bytes))
        return V3Status::error("bad_footer", "footer CRC32C mismatch");
    if (footer_.file_crc32c != crc32c(base, static_cast<size_t>(header_.footer_offset)))
        return V3Status::error("bad_file_crc", "file CRC32C mismatch");

    const uint8_t* directory_bytes = base + header_.directory_offset;
    if (header_.directory_offset + header_.directory_size > header_.footer_offset)
        return V3Status::error("bad_section_bounds", "directory overlaps footer");
    if (crc32c(directory_bytes, static_cast<size_t>(header_.directory_size)) !=
        header_.directory_crc32c)
        return V3Status::error("bad_directory_crc", "directory CRC32C mismatch");
    st = validate_directory(directory_bytes, header_.directory_size);
    if (!st) return st;

    uint64_t last_end = header_.first_section_offset;
    if (!sections_.empty()) {
        const SectionEntryV3& last = sections_.back();
        if (!checked_add(last.offset, last.size, last_end))
            return V3Status::error("overflow", "last section end overflow");
    }
    if (last_end > header_.footer_offset)
        return V3Status::error("bad_section_bounds", "sections extend past footer");
    uint64_t expected_footer = 0;
    if (!checked_align_up(last_end, kMinAlignment, expected_footer))
        return V3Status::error("overflow", "footer alignment overflow");
    if (header_.footer_offset != expected_footer)
        return V3Status::error("bad_footer", "footer_offset not aligned after sections");
    if (header_.footer_offset > last_end &&
        !all_zero(base + last_end, header_.footer_offset - last_end))
        return V3Status::error("bad_section_bounds", "nonzero padding before footer");

    section_verified_.assign(sections_.size(), 1);
    for (const auto& e : sections_) {
        const uint8_t* p = base + e.offset;
        if (crc32c(p, static_cast<size_t>(e.size)) != e.crc32c ||
            crc32(p, static_cast<size_t>(e.size)) != e.crc32)
            return V3Status::error("bad_section_crc", "section payload CRC mismatch");
    }

    const bool has5 = has_section(kSectionGraph);
    if (!has5) return V3Status::error("bad_section_graph", "SectionGraph section 5 required");
    if (!has_section(kStrings))
        return V3Status::error("bad_strings", "Strings section 2 required");
    const bool has152 = has_section(section_id::kStreamingPlan);
    if (((header_.flags & kHeaderFlagStreamingPlan) != 0) != has152)
        return V3Status::error("bad_streaming_plan",
                               "STREAMING_PLAN flag does not match section 152 presence");
    const bool has156 = has_section(section_id::kFusedKernels);
    if (((header_.flags & kHeaderFlagFusedPlans) != 0) != has156)
        return V3Status::error("bad_fused_kernels",
                               "FUSED_PLANS flag does not match section 156 presence");
    if ((header_.flags & kHeaderFlagSigned) != 0 && !has_section(section_id::kSignatures))
        return V3Status::error("bad_signature", "SIGNED flag requires Signatures section 7");

    st = validate_strings_section(options);
    if (!st) return st;
    st = validate_graph_section();
    if (!st) return st;
    st = validate_tensor_sections(options);
    if (!st) return st;
    st = validate_sparse_sections(options);
    if (!st) return st;
    st = validate_moe_sections(options);
    if (!st) return st;
    st = validate_streaming_sections(options);
    if (!st) return st;
    st = validate_tensor_payload_values(options);
    if (!st) return st;
    st = validate_cross_features();
    if (!st) return st;

    open_ = true;
    return V3Status::ok();
}

V3Status StoreV3::validate_graph_section() {
    has_section_graph_ = false;
    graph_ = SectionGraphViewV3();
    const SectionEntryV3* e = find_section(kSectionGraph);
    if (!e) return V3Status::error("bad_section_graph", "SectionGraph missing");
    if ((e->flags & section_flags::kRequired) == 0)
        return V3Status::error("bad_section_graph", "SectionGraph must have REQUIRED flag");
    const uint8_t* payload = nullptr;
    uint64_t size = 0;
    if (!section_span(kSectionGraph, payload, size))
        return V3Status::error("bad_section_graph", "SectionGraph payload unavailable");
    V3Status st = decode_section_graph(payload, static_cast<size_t>(size), sections_,
                                       sections_.size(), graph_);
    if (!st) return st;
    if (e->count != sections_.size())
        return V3Status::error("bad_section_graph",
                               "SectionGraph directory count does not match nodes");
    for (const auto& n : graph_.nodes) {
        if (n.section_id == kSectionGraph && n.dep_count != 0)
            return V3Status::error("bad_section_graph",
                                   "SectionGraph node must have no dependencies");
    }
    has_section_graph_ = true;
    return V3Status::ok();
}

V3Status StoreV3::validate_strings_section(const StoreOpenOptionsV3& options) {
    has_strings_ = false;
    string_pool_ = StringPoolView();
    const SectionEntryV3* e = find_section(kStrings);
    if (!e) return V3Status::error("bad_strings", "Strings section missing");
    if (e->payload_version != 1)
        return V3Status::error("unsupported_feature", "String pool must be payload_version 1");
    if (e->count >= (1ull << 24))
        return V3Status::error("limit_exceeded", "string pool entries exceed 2^24-1");
    const uint8_t* payload = nullptr;
    uint64_t size = 0;
    if (!section_span(kStrings, payload, size))
        return V3Status::error("bad_strings", "Strings payload unavailable");
    StringPoolView view;
    V3Status st = view.bind(payload, static_cast<size_t>(size), e->count,
                            options.verify_string_hashes);
    if (!st) return st;
    for (uint32_t i = 0; i < e->count; ++i) {
        const uint8_t* sdata = nullptr;
        uint32_t len = 0;
        if (!view.string(i, sdata, len))
            return V3Status::error("bad_strings", "string entry out of range");
        if (len >= (1u << 24))
            return V3Status::error("limit_exceeded", "single string exceeds 2^24-1 bytes");
        (void)sdata;
    }
    string_pool_ = view;
    has_strings_ = true;
    return V3Status::ok();
}

V3Status StoreV3::validate_tensor_sections(const StoreOpenOptionsV3& options) {
    has_tensor_dir_ = false;
    tensors_.clear();
    const SectionEntryV3* e = find_section(section_id::kTensorDirectory);
    if (!e) return V3Status::ok();
    if (e->count > (1u << 24))
        return V3Status::error("limit_exceeded", "tensor count exceeds 2^24");
    const uint8_t* payload = nullptr;
    uint64_t size = 0;
    if (!section_span(section_id::kTensorDirectory, payload, size))
        return V3Status::error("bad_tensor", "tensor directory payload unavailable");
    std::vector<TensorDescV3> desc;
    V3Status st = decode_tensor_directory(payload, static_cast<size_t>(size),
                                          e->payload_version, desc);
    if (!st) return st;
    if (desc.size() != e->count)
        return V3Status::error("bad_record_size",
                               "TensorDirectory count does not match directory entry");
    if (desc.size() > (1u << 24))
        return V3Status::error("limit_exceeded", "tensor count exceeds 2^24");
    for (const auto& d : desc) {
        if (d.name_str == 0)
            return V3Status::error("bad_tensor", "tensor name_str must be non-empty");
        std::string_view name;
        st = string_pool_.validate_string_id(d.name_str);
        if (!st) return st;
        if (!string_pool_.string_view(d.name_str, name) || name.empty())
            return V3Status::error("bad_tensor", "tensor name string missing or empty");
    }
    st = validate_tensor_regions(desc, kMinAlignment, this,
                                 &StoreV3::section_lookup_callback,
                                 options.verify_tensor_region_crcs);
    if (!st) return st;
    tensors_ = std::move(desc);
    has_tensor_dir_ = true;
    return V3Status::ok();
}

V3Status StoreV3::validate_sparse_sections(const StoreOpenOptionsV3& options) {
    has_sparse_ = false;
    sparse_header_ = SparseDirHeaderV3();
    sparse_descriptors_.clear();
    const SectionEntryV3* e34 = find_section(section_id::kSparseDirectory);
    const SectionEntryV3* e35 = find_section(section_id::kSparseIndexData);
    const SectionEntryV3* e36 = find_section(section_id::kSparseValueData);
    if (!e34) {
        if (e35 || e36)
            return V3Status::error("bad_sparse", "sparse data sections without directory");
        return V3Status::ok();
    }
    if (e34->count > (1u << 24))
        return V3Status::error("limit_exceeded", "sparse entry count exceeds 2^24");
    const uint8_t* payload = nullptr;
    uint64_t size = 0;
    if (!section_span(section_id::kSparseDirectory, payload, size))
        return V3Status::error("bad_sparse", "sparse directory payload unavailable");
    std::vector<SparseDescV3> desc;
    SparseDirHeaderV3 hdr;
    V3Status st = decode_sparse_directory(payload, static_cast<size_t>(size), desc,
                                          kUint64Max, kUint64Max, &hdr);
    if (!st) return st;
    if (hdr.entry_count != e34->count)
        return V3Status::error("bad_record_size",
                               "SparseDirectory count does not match directory entry");
    if (hdr.entry_count > 0 && (!e35 || !e36))
        return V3Status::error("bad_sparse", "sparse index/value sections required with entries");
    if (e35) {
        if (hdr.index_data_size != e35->size)
            return V3Status::error("bad_sparse", "sparse index_data_size mismatch");
    } else if (hdr.index_data_size != 0) {
        return V3Status::error("bad_sparse", "sparse index_data_size nonzero without section 35");
    }
    if (e36) {
        if (hdr.value_data_size != e36->size)
            return V3Status::error("bad_sparse", "sparse value_data_size mismatch");
    } else if (hdr.value_data_size != 0) {
        return V3Status::error("bad_sparse", "sparse value_data_size nonzero without section 36");
    }
    const uint8_t* idx_base = nullptr;
    uint64_t idx_base_size = 0;
    const uint8_t* val_base = nullptr;
    uint64_t val_base_size = 0;
    if (e35 && !section_span(section_id::kSparseIndexData, idx_base, idx_base_size))
        return V3Status::error("bad_sparse", "sparse index section unavailable");
    if (e36 && !section_span(section_id::kSparseValueData, val_base, val_base_size))
        return V3Status::error("bad_sparse", "sparse value section unavailable");
    for (const auto& d : desc) {
        std::string_view name;
        st = string_pool_.validate_string_id(d.name_str);
        if (!st) return st;
        if (d.name_str == 0 || !string_pool_.string_view(d.name_str, name) || name.empty())
            return V3Status::error("bad_sparse", "sparse name string missing or empty");
        uint64_t iend = 0, vend = 0;
        if (!checked_add(d.index_offset, d.index_size, iend) || iend > idx_base_size ||
            !checked_add(d.value_offset, d.value_size, vend) || vend > val_base_size)
            return V3Status::error("bad_sparse", "sparse blob range out of bounds");
        const uint8_t* ib = d.index_size > 0 ? idx_base + d.index_offset : nullptr;
        const uint8_t* vb = d.value_size > 0 ? val_base + d.value_offset : nullptr;
        st = validate_sparse_contents(d, ib, d.index_size, vb, d.value_size,
                                      options.verify_sparse_crcs);
        if (!st) return st;
    }
    sparse_header_ = hdr;
    sparse_descriptors_ = std::move(desc);
    has_sparse_ = true;
    return V3Status::ok();
}

V3Status StoreV3::validate_moe_sections(const StoreOpenOptionsV3& options) {
    has_moe_ = false;
    moe_config_ = MoEConfigRecV3();
    moe_layers_.clear();
    moe_experts_.clear();
    moe_maps_.clear();
    const SectionEntryV3* e40 = find_section(section_id::kMoeConfig);
    const SectionEntryV3* e41 = find_section(section_id::kMoeLayerTable);
    const SectionEntryV3* e42 = find_section(section_id::kMoeExpertTable);
    const SectionEntryV3* e43 = find_section(section_id::kMoeTensorMap);
    if (!e40 && !e41 && !e42 && !e43) return V3Status::ok();
    if (!e40 || !e41 || !e42)
        return V3Status::error("bad_moe", "MoE config/layer/expert sections required together");
    if (e40->count != 1)
        return V3Status::error("bad_record_size", "MoE config section count must be 1");
    if (e43 && e43->payload_version != 1)
        return V3Status::error("unsupported_feature", "unsupported MoE map payload_version");
    const uint8_t* cptr = nullptr; uint64_t csz = 0;
    const uint8_t* lptr = nullptr; uint64_t lsz = 0;
    const uint8_t* eptr = nullptr; uint64_t esz = 0;
    const uint8_t* mptr = nullptr; uint64_t msz = 0;
    if (!section_span(section_id::kMoeConfig, cptr, csz) ||
        !section_span(section_id::kMoeLayerTable, lptr, lsz) ||
        !section_span(section_id::kMoeExpertTable, eptr, esz))
        return V3Status::error("bad_moe", "MoE table payload unavailable");
    uint64_t map_count = 0;
    if (e43) {
        if (!section_span(section_id::kMoeTensorMap, mptr, msz))
            return V3Status::error("bad_moe", "MoE map payload unavailable");
        map_count = e43->count;
    }
    MoEConfigRecV3 cfg;
    std::vector<MoELayerRecV3> layers;
    std::vector<MoEExpertRecV3> experts;
    std::vector<MoETensorMapRecV3> maps;
    V3Status st = decode_moe_tables(cptr, static_cast<size_t>(csz),
                                    lptr, static_cast<size_t>(lsz), e41->count,
                                    eptr, static_cast<size_t>(esz), e42->count,
                                    e43 ? mptr : nullptr,
                                    e43 ? static_cast<size_t>(msz) : 0, map_count,
                                    cfg, layers, experts, maps);
    if (!st) return st;
    st = validate_moe_tensor_links(cfg, layers, experts, maps, tensors_,
                                   options.allow_external_moe_weights);
    if (!st) return st;
    moe_config_ = cfg;
    moe_layers_ = std::move(layers);
    moe_experts_ = std::move(experts);
    moe_maps_ = std::move(maps);
    has_moe_ = true;
    return V3Status::ok();
}

V3Status StoreV3::validate_streaming_sections(const StoreOpenOptionsV3& options) {
    has_streaming_plan_ = false;
    streaming_plan_ = StreamingPlanV3();
    has_bandwidth_hints_ = false;
    bandwidth_header_ = BandwidthHeaderV3();
    bandwidth_hints_.clear();
    has_tensor_layout_ = false;
    layout_header_ = TensorLayoutHeaderV3();
    layout_chunks_.clear();

    const SectionEntryV3* e153 = find_section(section_id::kBandwidthHints);
    if (e153) {
        const uint8_t* p = nullptr; uint64_t sz = 0;
        if (!section_span(section_id::kBandwidthHints, p, sz))
            return V3Status::error("bad_bandwidth_hints", "bandwidth hints payload unavailable");
        BandwidthHeaderV3 bh;
        std::vector<BandwidthHintRecV3> hints;
        V3Status st = decode_bandwidth_hints(p, static_cast<size_t>(sz), e153->count,
                                             bh, hints);
        if (!st) return st;
        if (has_tensor_dir_) {
            BandwidthClassInfoV3 info;
            for (const auto& d : tensors_) {
                if (d.bandwidth_class != 0 &&
                    !lookup_bandwidth_class(hints, d.bandwidth_class, info))
                    return V3Status::error("bad_bandwidth_hints",
                                           "tensor references unknown bandwidth class");
            }
        }
        bandwidth_header_ = bh;
        bandwidth_hints_ = std::move(hints);
        has_bandwidth_hints_ = true;
    }

    const SectionEntryV3* e152 = find_section(section_id::kStreamingPlan);
    if (e152) {
        const uint8_t* p = nullptr; uint64_t sz = 0;
        if (!section_span(section_id::kStreamingPlan, p, sz))
            return V3Status::error("bad_streaming_plan", "streaming plan payload unavailable");
        StreamingPlanV3 plan;
        V3Status st = decode_streaming_plan(
            p, static_cast<size_t>(sz), e152->count, tensors_, plan,
            has_bandwidth_hints_ ? &bandwidth_hints_ : nullptr, true);
        if (!st) return st;
        if (has_moe_) {
            for (const auto& en : plan.entries) {
                if (en.layer_id != kNoTensorId) {
                    bool found = false;
                    for (const auto& l : moe_layers_)
                        if (l.layer_id == en.layer_id) { found = true; break; }
                    if (!found)
                        return V3Status::error("bad_streaming_plan",
                                               "stream entry references unknown MoE layer");
                }
                if (en.expert_id != kNoTensorId) {
                    bool found = false;
                    for (const auto& ex : moe_experts_)
                        if (ex.expert_id == en.expert_id) { found = true; break; }
                    if (!found)
                        return V3Status::error("bad_streaming_plan",
                                               "stream entry references unknown MoE expert");
                }
            }
        }
        streaming_plan_ = std::move(plan);
        has_streaming_plan_ = true;
    }

    const SectionEntryV3* e154 = find_section(section_id::kTensorLayout);
    if (e154) {
        const uint8_t* p = nullptr; uint64_t sz = 0;
        if (!section_span(section_id::kTensorLayout, p, sz))
            return V3Status::error("bad_layout", "tensor layout payload unavailable");
        TensorLayoutHeaderV3 lh;
        std::vector<LayoutChunkRecV3> chunks;
        V3Status st = decode_tensor_layout(p, static_cast<size_t>(sz), e154->count,
                                           lh, chunks);
        if (!st) return st;
        const SectionEntryV3* se = find_section(lh.storage_section);
        if (!se)
            return V3Status::error("bad_layout", "layout storage_section absent");
        const uint8_t* storage = nullptr; uint64_t storage_size = 0;
        if (!section_span(lh.storage_section, storage, storage_size))
            return V3Status::error("bad_layout", "layout storage payload unavailable");
        if (storage_size == 0 && !chunks.empty())
            return V3Status::error("bad_layout", "layout chunks exceed empty storage section");
        st = validate_tensor_layout(lh, chunks, tensors_, storage, storage_size,
                                    options.verify_layout_crcs);
        if (!st) return st;
        layout_header_ = lh;
        layout_chunks_ = std::move(chunks);
        has_tensor_layout_ = true;
    }
    return V3Status::ok();
}

V3Status StoreV3::validate_tensor_payload_values(const StoreOpenOptionsV3& options) {
    if (!options.verify_quant_values || !has_tensor_dir_) return V3Status::ok();
    for (const auto& d : tensors_) {
        TensorLayoutV3 layout;
        V3Status st = compute_tensor_layout(d, layout, d.upgraded_from_v2 ? 1u : 2u);
        if (!st) return st;
        const uint8_t* scales = nullptr;
        const uint8_t* zp = nullptr;
        if (d.scales_size > 0) {
            uint64_t ssize = 0;
            if (!section_span(d.scales_section, scales, ssize) ||
                d.scales_offset > ssize ||
                d.scales_size > ssize - d.scales_offset)
                return V3Status::error("bad_quant", "scale region unavailable");
            scales += d.scales_offset;
        }
        if (d.zero_points_size > 0) {
            uint64_t zsize = 0;
            if (!section_span(d.zero_points_section, zp, zsize) ||
                d.zero_points_offset > zsize ||
                d.zero_points_size > zsize - d.zero_points_offset)
                return V3Status::error("bad_quant", "zero-point region unavailable");
            zp += d.zero_points_offset;
        }
        st = validate_quant_values(d, layout, scales, d.scales_size, zp,
                                   d.zero_points_size);
        if (!st) return st;
    }
    return V3Status::ok();
}

V3Status StoreV3::validate_cross_features() {
    // Sparse-view tensor descriptors must match their SparseDesc exactly.
    for (const auto& d : tensors_) {
        const bool sparse = (d.storage_flags & storage_flag::kSparseView) != 0;
        if (!sparse) continue;
        if (!has_sparse_)
            return V3Status::error("bad_sparse", "sparse_view tensor without SparseDirectory");
        if (d.sparse_entry >= sparse_descriptors_.size())
            return V3Status::error("bad_sparse", "sparse_entry index out of range");
        const SparseDescV3& sd = sparse_descriptors_[d.sparse_entry];
        if (d.dtype != sd.dtype || d.rank != sd.rank)
            return V3Status::error("bad_sparse", "sparse_view dtype/rank mismatch");
        for (int i = 0; i < 8; ++i) {
            if (d.dims[i] != sd.dims[i])
                return V3Status::error("bad_sparse", "sparse_view dims mismatch");
        }
        if (d.quant_scheme != 0 || d.data_section != 0 || d.data_offset != 0 ||
            d.data_size != 0 || d.scales_section != 0 || d.scales_offset != 0 ||
            d.scales_size != 0 || d.zero_points_section != 0 ||
            d.zero_points_offset != 0 || d.zero_points_size != 0)
            return V3Status::error("bad_sparse",
                                   "sparse_view descriptor must have zero data/quant regions");
    }
    if (!has_moe_) {
        for (const auto& d : tensors_) {
            if ((d.storage_flags & storage_flag::kMoeWeight) != 0)
                return V3Status::error("bad_moe", "moe_weight tensor without MoE tables");
        }
    }
    // v2/v3 mixed payload pair rules (section 22.2).
    const SectionEntryV3* e32 = find_section(section_id::kTensorDirectory);
    const SectionEntryV3* e33 = find_section(section_id::kTensorData);
    if (e32 && e33 && e32->payload_version == 1 && e33->payload_version != 1)
        return V3Status::error("bad_tensor", "32 pv1 requires 33 pv1 when present");
    const SectionEntryV3* e48 = find_section(section_id::kGraphMeta);
    const SectionEntryV3* e49 = find_section(section_id::kGraphNodes);
    if (e48 && e49 && e48->payload_version == 1 && e49->payload_version != 1)
        return V3Status::error("bad_graph", "48 pv1 requires 49 pv1 when present");
    if (e48 && e48->payload_version == 1 &&
        (has_section(section_id::kOpRegistry) || has_section(section_id::kSubgraphs)))
        return V3Status::error("bad_graph", "48 pv1 forbids sections 53/54");
    return V3Status::ok();
}

// ---------------------------------------------------------------------------
// Store accessors
// ---------------------------------------------------------------------------

V3Status StoreV3::string_view(uint32_t string_id, std::string_view& out) const {
    if (!has_strings_) return V3Status::error("bad_strings", "string pool not loaded");
    V3Status st = string_pool_.validate_string_id(string_id);
    if (!st) return st;
    if (!string_pool_.string_view(string_id, out))
        return V3Status::error("bad_strings", "string ID unavailable");
    return V3Status::ok();
}

V3Status StoreV3::string_bytes(uint32_t string_id, const uint8_t*& data,
                               uint32_t& length) const {
    if (!has_strings_) return V3Status::error("bad_strings", "string pool not loaded");
    V3Status st = string_pool_.validate_string_id(string_id);
    if (!st) return st;
    if (!string_pool_.string(string_id, data, length))
        return V3Status::error("bad_strings", "string ID unavailable");
    return V3Status::ok();
}

const TensorDescV3* StoreV3::tensor(uint32_t tensor_id) const noexcept {
    if (!has_tensor_dir_ || tensor_id >= tensors_.size()) return nullptr;
    if (tensors_[tensor_id].tensor_id != tensor_id) return nullptr;
    return &tensors_[tensor_id];
}

const TensorDescV3* StoreV3::tensor_by_name(std::string_view name) const noexcept {
    if (!has_tensor_dir_ || !has_strings_ || name.empty()) return nullptr;
    uint32_t sid = 0;
    if (!lookup_string_for_name(name, sid)) return nullptr;
    // Descriptor names are sorted by string ID; binary search.
    size_t lo = 0, hi = tensors_.size();
    while (lo < hi) {
        size_t mid = lo + (hi - lo) / 2;
        if (tensors_[mid].name_str == sid) return &tensors_[mid];
        if (tensors_[mid].name_str < sid) lo = mid + 1;
        else hi = mid;
    }
    return nullptr;
}

bool StoreV3::lookup_string_for_name(std::string_view name,
                                     uint32_t& string_id) const noexcept {
    if (!has_strings_ || name.empty()) return false;
    // The string pool is deterministically sorted; binary search all entries.
    uint64_t lo = 0, hi = string_pool_.count();
    const uint64_t nmax = hi;
    while (lo < hi) {
        const uint64_t mid = lo + (hi - lo) / 2;
        const uint8_t* d = nullptr;
        uint32_t len = 0;
        if (!string_pool_.string(static_cast<uint32_t>(mid), d, len)) return false;
        const size_t minlen = name.size() < len ? name.size() : len;
        int cmp = minlen ? std::memcmp(name.data(), d, minlen) : 0;
        if (cmp == 0) {
            if (name.size() < len) cmp = -1;
            else if (name.size() > len) cmp = 1;
        }
        if (cmp == 0) {
            string_id = static_cast<uint32_t>(mid);
            return mid < nmax;
        }
        if (cmp < 0) hi = mid;
        else lo = mid + 1;
    }
    return false;
}

V3Status StoreV3::tensor_view(uint32_t tensor_id, TensorViewV3& out) const {
    out = TensorViewV3();
    const TensorDescV3* d = tensor(tensor_id);
    if (!d) return V3Status::error("bad_tensor", "unknown tensor ID");
    TensorViewV3 v;
    v.desc = *d;
    if (d->data_size > 0) {
        const uint8_t* base = nullptr; uint64_t sz = 0;
        if (!section_span(d->data_section, base, sz) ||
            d->data_offset > sz || d->data_size > sz - d->data_offset)
            return V3Status::error("bad_tensor", "tensor data region unavailable");
        v.data = base + d->data_offset;
        v.data_size = d->data_size;
    }
    if (d->scales_size > 0) {
        const uint8_t* base = nullptr; uint64_t sz = 0;
        if (!section_span(d->scales_section, base, sz) ||
            d->scales_offset > sz || d->scales_size > sz - d->scales_offset)
            return V3Status::error("bad_quant", "tensor scales region unavailable");
        v.scales = base + d->scales_offset;
        v.scales_size = d->scales_size;
    }
    if (d->zero_points_size > 0) {
        const uint8_t* base = nullptr; uint64_t sz = 0;
        if (!section_span(d->zero_points_section, base, sz) ||
            d->zero_points_offset > sz ||
            d->zero_points_size > sz - d->zero_points_offset)
            return V3Status::error("bad_quant", "tensor zero-point region unavailable");
        v.zero_points = base + d->zero_points_offset;
        v.zero_points_size = d->zero_points_size;
    }
    v.valid = true;
    out = v;
    return V3Status::ok();
}

V3Status StoreV3::tensor_view_by_name(std::string_view name,
                                      TensorViewV3& out) const {
    const TensorDescV3* d = tensor_by_name(name);
    if (!d) return V3Status::error("bad_tensor", "tensor name not found");
    return tensor_view(d->tensor_id, out);
}

const SparseDescV3* StoreV3::sparse_descriptor(uint32_t entry) const noexcept {
    if (!has_sparse_ || entry >= sparse_descriptors_.size()) return nullptr;
    return &sparse_descriptors_[entry];
}

V3Status StoreV3::sparse_blob_span(const SparseDescV3& d,
                                   const uint8_t*& index_data,
                                   uint64_t& index_size,
                                   const uint8_t*& value_data,
                                   uint64_t& value_size) const {
    index_data = nullptr; index_size = 0;
    value_data = nullptr; value_size = 0;
    if (d.index_size > 0) {
        const uint8_t* base = nullptr; uint64_t sz = 0;
        if (!section_span(d.index_section, base, sz) ||
            d.index_offset > sz || d.index_size > sz - d.index_offset)
            return V3Status::error("bad_sparse", "sparse index blob unavailable");
        index_data = base + d.index_offset;
        index_size = d.index_size;
    }
    if (d.value_size > 0) {
        const uint8_t* base = nullptr; uint64_t sz = 0;
        if (!section_span(d.value_section, base, sz) ||
            d.value_offset > sz || d.value_size > sz - d.value_offset)
            return V3Status::error("bad_sparse", "sparse value blob unavailable");
        value_data = base + d.value_offset;
        value_size = d.value_size;
    }
    return V3Status::ok();
}

V3Status StoreV3::sparse_view(uint32_t entry, SparseBlobViewV3& out) const {
    out = SparseBlobViewV3();
    const SparseDescV3* d = sparse_descriptor(entry);
    if (!d) return V3Status::error("bad_sparse", "unknown sparse entry");
    SparseBlobViewV3 v;
    v.entry = entry;
    v.desc = *d;
    V3Status st = sparse_blob_span(*d, v.index_data, v.index_size,
                                   v.value_data, v.value_size);
    if (!st) return st;
    v.valid = true;
    out = v;
    return V3Status::ok();
}

V3Status StoreV3::effective_streaming_plan(const StreamingSynthesisOptions& options,
                                           StreamingPlanV3& out) const {
    if (has_streaming_plan_) {
        out = streaming_plan_;
        return V3Status::ok();
    }
    if (!has_tensor_dir_)
        return V3Status::error("bad_streaming_plan", "no tensor directory for streaming");
    return synthesize_streaming_plan(tensors_, options, out);
}

V3Status StoreV3::bind_streaming_reader(StreamingWeightReader& reader,
                                        const StreamingSynthesisOptions& options,
                                        bool use_explicit_plan) const {
    if (!has_tensor_dir_)
        return V3Status::error("bad_streaming_plan", "no tensor directory for streaming");
    const StreamingPlanV3* plan = (use_explicit_plan && has_streaming_plan_)
                                      ? &streaming_plan_
                                      : nullptr;
    return reader.bind(tensors_, &StoreV3::section_lookup_callback,
                       const_cast<StoreV3*>(this), plan, options);
}

V3Status StoreV3::summarize_bandwidth(BandwidthAccountingV3& out,
                                      const StreamingSynthesisOptions& options) const {
    StreamingPlanV3 plan;
    if (has_streaming_plan_) {
        plan = streaming_plan_;
    } else {
        V3Status st = synthesize_streaming_plan(tensors_, options, plan);
        if (!st) return st;
    }
    return summarize_stream_bandwidth(plan, tensors_, bandwidth_hints_, out);
}

}  // namespace v3
}  // namespace tensors
}  // namespace qbin
