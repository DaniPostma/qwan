#pragma once

// QWAN qbin v3 mmap-first, read-only tensor container store (A23, Run 3).
//
// Provides POSIX mmap RAII access, full container header/footer/directory
// validation per docs/spec/qbin-v3.md sections 2-8, section graph validation
// (section 5), string pool binding (section 2), and zero-copy views over the
// tensor directory/data (32/33), sparse blocks (34-36), MoE tables (40-43),
// streaming plan / bandwidth hints / tensor layout (152-154).
//
// The store never copies section payloads: all exposed pointers live in the
// mapping and remain valid until StoreV3 is closed/destroyed.

#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

#include "sparse_moe_v3.hpp"
#include "stream_v3.hpp"
#include "tensor_v3.hpp"

namespace qbin {
namespace tensors {
namespace v3 {

// ---------------------------------------------------------------------------
// Container header / footer (sections 3-4)
// ---------------------------------------------------------------------------

struct ContainerHeaderV3 {
    uint16_t version_major = 3;
    uint16_t version_minor = 0;
    uint32_t header_size = kHeaderSize;
    uint32_t section_count = 0;
    uint32_t flags = 0;
    uint32_t checksum_alg = kChecksumAlgCrc32c;
    uint32_t header_crc32c = 0;
    uint64_t directory_offset = kDirectoryOffset;
    uint64_t directory_size = 0;
    uint32_t directory_crc32c = 0;
    uint64_t file_size = 0;
    uint64_t footer_offset = 0;
    uint64_t created_unix = 0;
    uint64_t feature_bits = 0;
    uint64_t first_section_offset = 0;
};

struct ContainerFooterV3 {
    uint32_t footer_size = kFooterSize;
    uint32_t checksum_alg = kChecksumAlgCrc32c;
    uint64_t directory_offset = kDirectoryOffset;
    uint64_t directory_size = 0;
    uint32_t directory_crc32c = 0;
    uint32_t footer_crc32c = 0;
    uint64_t file_size = 0;
    uint32_t file_crc32c = 0;
};

// Low-level serialization. Callers are responsible for computing the three
// CRC fields (helpers below) in the order documented in section 24.2:
// header CRC over bytes 0..127 with bytes 28..31 zeroed, footer CRC over
// bytes 0..63 with bytes 36..39 zeroed, file CRC over [0, footer_offset).
void encode_container_header(const ContainerHeaderV3& h, uint8_t* rec) noexcept;
void encode_container_footer(const ContainerFooterV3& f, uint8_t* rec) noexcept;
uint32_t container_header_crc32c(const uint8_t* rec) noexcept;
uint32_t container_footer_crc32c(const uint8_t* rec) noexcept;

// Structural decode (magic/version/size). Cross-field and CRC validation is
// performed by StoreV3::open; these helpers return specific stable codes.
V3Status decode_container_header(const uint8_t* rec, size_t size,
                                 ContainerHeaderV3& out);
V3Status decode_container_footer(const uint8_t* rec, size_t size,
                                 ContainerFooterV3& out);

// ---------------------------------------------------------------------------
// Section graph (section 5)
// ---------------------------------------------------------------------------

namespace graph_flag {
constexpr uint16_t kComplete = 1u << 0;
constexpr uint16_t kHeaderKnownMask = 0x0001u;
constexpr uint16_t kEdgeOptional = 1u << 0;
constexpr uint16_t kEdgeKnownMask = 0x0001u;
constexpr uint16_t kRefOptional = 1u << 0;
constexpr uint16_t kRefKnownMask = 0x0001u;
constexpr uint16_t kRelationContains = 1;
constexpr uint16_t kRelationReferences = 2;
constexpr uint16_t kRelationPatches = 3;
constexpr uint16_t kRelationDerivedFrom = 4;
constexpr uint16_t kRelationIndexFor = 5;
constexpr uint16_t kRelationAdapterFor = 6;
constexpr uint16_t kRelationCacheFor = 7;
constexpr uint16_t kRelationCheckpointFor = 8;
constexpr uint16_t kRelationStreamFrom = 9;
constexpr uint16_t kRelationKernelFor = 10;
constexpr uint16_t kRelationIntegrityFor = 11;
constexpr uint16_t kRelationMaxValid = 11;
constexpr uint16_t kRefKindTensor = 1;
constexpr uint16_t kRefKindGraphNode = 2;
constexpr uint16_t kRefKindAdapter = 3;
constexpr uint16_t kRefKindCache = 4;
constexpr uint16_t kRefKindTraining = 5;
constexpr uint16_t kRefKindKernel = 6;
constexpr uint16_t kRefKindModelConfig = 7;
constexpr uint16_t kRefKindTokenizer = 8;
constexpr uint16_t kRefKindIndex = 9;
constexpr uint16_t kRefKindMaxValid = 9;
}  // namespace graph_flag

struct SectionGraphNodeV3 {
    uint32_t section_id = 0;
    uint16_t kind = 0;
    uint16_t payload_version = 0;
    uint32_t dep_off = 0;
    uint32_t dep_count = 0;
};

struct SectionGraphEdgeV3 {
    uint32_t src_section = 0;
    uint32_t dst_section = 0;
    uint16_t relation = 0;
    uint16_t flags = 0;
    uint32_t aux = 0;
};

struct SectionGraphRefV3 {
    uint32_t from_section = 0;
    uint32_t to_section = 0;
    uint16_t kind = 0;
    uint16_t flags = 0;
    uint32_t ref_index = 0;
    uint64_t aux = 0;
};

struct SectionGraphViewV3 {
    uint16_t version = 1;
    uint16_t flags = 0;
    std::vector<SectionGraphNodeV3> nodes;
    std::vector<SectionGraphEdgeV3> edges;
    std::vector<SectionGraphRefV3> refs;
};

// Decodes and validates section 5 against the parsed directory. `sections`
// may be in directory order (ascending offset); nodes are matched by ID.
V3Status decode_section_graph(const uint8_t* payload, size_t size,
                              const std::vector<SectionEntryV3>& sections,
                              uint64_t expected_node_count,
                              SectionGraphViewV3& out);

// ---------------------------------------------------------------------------
// Read-only mmap wrapper
// ---------------------------------------------------------------------------

class MappedFileV3 {
public:
    MappedFileV3() = default;
    ~MappedFileV3();
    MappedFileV3(const MappedFileV3&) = delete;
    MappedFileV3& operator=(const MappedFileV3&) = delete;
    MappedFileV3(MappedFileV3&& other) noexcept;
    MappedFileV3& operator=(MappedFileV3&& other) noexcept;

    V3Status open(const std::string& path);
    void close() noexcept;
    bool is_open() const noexcept { return open_; }
    const uint8_t* data() const noexcept { return data_; }
    uint64_t size() const noexcept { return size_; }
    const std::string& path() const noexcept { return path_; }

private:
    int fd_ = -1;
    const uint8_t* data_ = nullptr;
    uint64_t size_ = 0;
    std::string path_;
    bool open_ = false;
};

// ---------------------------------------------------------------------------
// Store open options
// ---------------------------------------------------------------------------

struct StoreOpenOptionsV3 {
    bool verify_string_hashes = true;
    bool verify_tensor_region_crcs = true;
    bool verify_quant_values = true;
    bool verify_sparse_crcs = true;
    bool verify_layout_crcs = true;
    bool allow_external_moe_weights = false;
    bool require_sections_in_id_order = false;
};

struct SparseBlobViewV3 {
    uint32_t entry = 0;
    SparseDescV3 desc;
    const uint8_t* index_data = nullptr;
    uint64_t index_size = 0;
    const uint8_t* value_data = nullptr;
    uint64_t value_size = 0;
    bool valid = false;
};

// ---------------------------------------------------------------------------
// StoreV3: validated, mmap-backed zero-copy view of one v3 container
// ---------------------------------------------------------------------------

class StoreV3 {
public:
    StoreV3() = default;
    ~StoreV3() = default;
    StoreV3(const StoreV3&) = delete;
    StoreV3& operator=(const StoreV3&) = delete;
    StoreV3(StoreV3&&) noexcept = default;
    StoreV3& operator=(StoreV3&&) noexcept = default;

    // Opens, maps and fully validates a v3 file. Both variants leave `this`
    // closed on failure.
    static V3Status open(const std::string& path, StoreV3& out,
                         const StoreOpenOptionsV3& options = StoreOpenOptionsV3());
    static V3Status validate_file(const std::string& path,
                                  const StoreOpenOptionsV3& options = StoreOpenOptionsV3());

    bool is_open() const noexcept { return open_; }
    void close() noexcept;

    const ContainerHeaderV3& header() const noexcept { return header_; }
    const ContainerFooterV3& footer() const noexcept { return footer_; }
    const MappedFileV3& mapping() const noexcept { return file_; }
    uint64_t file_size() const noexcept { return header_.file_size; }

    // Sections / directory.
    const std::vector<SectionEntryV3>& sections() const noexcept { return sections_; }
    const SectionEntryV3* find_section(uint32_t section_id) const noexcept;
    bool has_section(uint32_t section_id) const noexcept;
    bool section_span(uint32_t section_id, const uint8_t*& data,
                      uint64_t& size) const noexcept;

    // Section 2 strings.
    bool has_strings() const noexcept { return has_strings_; }
    const StringPoolView& string_pool() const noexcept { return string_pool_; }
    V3Status string_view(uint32_t string_id, std::string_view& out) const;
    V3Status string_bytes(uint32_t string_id, const uint8_t*& data,
                          uint32_t& length) const;

    // Sections 32/33 tensors.
    bool has_tensor_directory() const noexcept { return has_tensor_dir_; }
    const std::vector<TensorDescV3>& tensors() const noexcept { return tensors_; }
    uint64_t tensor_count() const noexcept { return tensors_.size(); }
    const TensorDescV3* tensor(uint32_t tensor_id) const noexcept;
    const TensorDescV3* tensor_by_name(std::string_view name) const noexcept;
    V3Status tensor_view(uint32_t tensor_id, TensorViewV3& out) const;
    V3Status tensor_view_by_name(std::string_view name, TensorViewV3& out) const;

    // Sections 34-36 sparse blocks.
    bool has_sparse() const noexcept { return has_sparse_; }
    const SparseDirHeaderV3& sparse_header() const noexcept { return sparse_header_; }
    const std::vector<SparseDescV3>& sparse_descriptors() const noexcept {
        return sparse_descriptors_;
    }
    const SparseDescV3* sparse_descriptor(uint32_t entry) const noexcept;
    V3Status sparse_view(uint32_t entry, SparseBlobViewV3& out) const;
    V3Status sparse_blob_span(const SparseDescV3& d, const uint8_t*& index_data,
                              uint64_t& index_size, const uint8_t*& value_data,
                              uint64_t& value_size) const;

    // Sections 40-43 MoE tables.
    bool has_moe() const noexcept { return has_moe_; }
    const MoEConfigRecV3* moe_config() const noexcept {
        return has_moe_ ? &moe_config_ : nullptr;
    }
    const std::vector<MoELayerRecV3>& moe_layers() const noexcept { return moe_layers_; }
    const std::vector<MoEExpertRecV3>& moe_experts() const noexcept { return moe_experts_; }
    const std::vector<MoETensorMapRecV3>& moe_tensor_maps() const noexcept {
        return moe_maps_;
    }

    // Sections 152-154 streaming/layout.
    bool has_streaming_plan() const noexcept { return has_streaming_plan_; }
    const StreamingPlanV3* streaming_plan() const noexcept {
        return has_streaming_plan_ ? &streaming_plan_ : nullptr;
    }
    bool has_bandwidth_hints() const noexcept { return has_bandwidth_hints_; }
    const BandwidthHeaderV3* bandwidth_header() const noexcept {
        return has_bandwidth_hints_ ? &bandwidth_header_ : nullptr;
    }
    const std::vector<BandwidthHintRecV3>* bandwidth_hints() const noexcept {
        return has_bandwidth_hints_ ? &bandwidth_hints_ : nullptr;
    }
    bool has_tensor_layout() const noexcept { return has_tensor_layout_; }
    const TensorLayoutHeaderV3* tensor_layout_header() const noexcept {
        return has_tensor_layout_ ? &layout_header_ : nullptr;
    }
    const std::vector<LayoutChunkRecV3>* tensor_layout_chunks() const noexcept {
        return has_tensor_layout_ ? &layout_chunks_ : nullptr;
    }

    // Returns the explicit plan when present, otherwise synthesizes one from
    // the tensor descriptors using section 8.3.
    V3Status effective_streaming_plan(const StreamingSynthesisOptions& options,
                                      StreamingPlanV3& out) const;

    // Binds a bounded zero-copy reader. `this` must outlive `reader`.
    V3Status bind_streaming_reader(StreamingWeightReader& reader,
                                   const StreamingSynthesisOptions& options =
                                       StreamingSynthesisOptions(),
                                   bool use_explicit_plan = true) const;

    V3Status summarize_bandwidth(BandwidthAccountingV3& out,
                                 const StreamingSynthesisOptions& options =
                                     StreamingSynthesisOptions()) const;

    // Section 5 graph.
    bool has_section_graph() const noexcept { return has_section_graph_; }
    const SectionGraphViewV3& section_graph() const noexcept { return graph_; }

    // Raw lookup thunk usable with SectionSpanLookup / StreamSectionLookup.
    static bool section_lookup_callback(void* ctx, uint32_t section_id,
                                        const uint8_t*& data, uint64_t& size) noexcept;

private:
    V3Status open_impl(const std::string& path, const StoreOpenOptionsV3& options);
    V3Status validate_directory(const uint8_t* directory_bytes, uint64_t directory_size);
    V3Status validate_section_bodies(const StoreOpenOptionsV3& options);
    V3Status validate_graph_section();
    V3Status validate_strings_section(const StoreOpenOptionsV3& options);
    V3Status validate_tensor_sections(const StoreOpenOptionsV3& options);
    V3Status validate_sparse_sections(const StoreOpenOptionsV3& options);
    V3Status validate_moe_sections(const StoreOpenOptionsV3& options);
    V3Status validate_streaming_sections(const StoreOpenOptionsV3& options);
    V3Status validate_tensor_payload_values(const StoreOpenOptionsV3& options);
    V3Status validate_cross_features();

    bool lookup_section_for_callback(uint32_t section_id, const uint8_t*& data,
                                     uint64_t& size) const noexcept;
    bool lookup_string_for_name(std::string_view name, uint32_t& string_id) const noexcept;

    bool open_ = false;
    MappedFileV3 file_;
    ContainerHeaderV3 header_;
    ContainerFooterV3 footer_;

    std::vector<SectionEntryV3> sections_;
    std::unordered_map<uint32_t, size_t> section_by_id_;
    std::vector<uint8_t> section_verified_;  // 1 if CRC checked during open

    bool has_section_graph_ = false;
    SectionGraphViewV3 graph_;

    bool has_strings_ = false;
    StringPoolView string_pool_;

    bool has_tensor_dir_ = false;
    std::vector<TensorDescV3> tensors_;

    bool has_sparse_ = false;
    SparseDirHeaderV3 sparse_header_;
    std::vector<SparseDescV3> sparse_descriptors_;

    bool has_moe_ = false;
    MoEConfigRecV3 moe_config_;
    std::vector<MoELayerRecV3> moe_layers_;
    std::vector<MoEExpertRecV3> moe_experts_;
    std::vector<MoETensorMapRecV3> moe_maps_;

    bool has_streaming_plan_ = false;
    StreamingPlanV3 streaming_plan_;
    bool has_bandwidth_hints_ = false;
    BandwidthHeaderV3 bandwidth_header_;
    std::vector<BandwidthHintRecV3> bandwidth_hints_;
    bool has_tensor_layout_ = false;
    TensorLayoutHeaderV3 layout_header_;
    std::vector<LayoutChunkRecV3> layout_chunks_;
};

}  // namespace v3
}  // namespace tensors
}  // namespace qbin
