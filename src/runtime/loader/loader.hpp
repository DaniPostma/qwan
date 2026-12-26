// QWAN runtime qbin v2 loader (A14).
//
// Loads a v2 bank into a RuntimeModel with zero-copy views. When the A02/A03
// public headers are not available this loader uses the internal fallback
// container/record layouts documented in docs/swarm/A14-report.md.
#pragma once

#include "types.hpp"

#include <cstdint>
#include <map>
#include <memory>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

namespace qwan {
namespace runtime {

// Read-only mmap owner. RuntimeModel keeps a shared_ptr to this so every
// zero-copy ByteSpan in the model remains valid for the model's lifetime.
class MappedFile {
public:
    MappedFile() = default;
    ~MappedFile();
    MappedFile(const MappedFile&) = delete;
    MappedFile& operator=(const MappedFile&) = delete;

    bool open(const std::string& path, std::string& error);
    void close();

    const uint8_t* data() const { return data_; }
    uint64_t size() const { return size_; }
    const std::string& path() const { return path_; }
    bool valid() const { return data_ != nullptr && size_ > 0; }

private:
    int fd_ = -1;
    const uint8_t* data_ = nullptr;
    uint64_t size_ = 0;
    std::string path_;
};

enum class LoadErrorCode {
    Ok = 0,
    IoError,
    BadMagic,
    UnsupportedVersion,
    Truncated,
    BadHeader,
    BadFooter,
    BadChecksum,
    BadDirectory,
    BadSection,
    BadStrings,
    BadMeta,
    BadTensor,
    BadGraph,
    BadTokenizer,
    BadIndex,
    InvalidArgument,
    OutOfMemory,
    InternalError,
};

const char* load_error_code_name(LoadErrorCode code);

struct LoadError {
    LoadErrorCode code = LoadErrorCode::Ok;
    std::string message;
    uint32_t section_id = 0;

    bool ok() const { return code == LoadErrorCode::Ok; }
    void clear() {
        code = LoadErrorCode::Ok;
        message.clear();
        section_id = 0;
    }
    std::string to_string() const;
};

struct LoadOptions {
    bool verify_checksums = true;
    bool verify_file_crc = true;
    bool verify_zero_gaps = true;
    bool verify_tensor_crc = true;
    bool allow_unknown_required = false;
    bool validate_graph = true;
    bool require_tensors = false;
    bool require_graph = false;
    bool require_tokenizer = false;
    uint16_t max_minor_supported = 0;
    bool allow_minor_forward = false;
    bool allow_unknown_sections = true;  // unknown optional sections skipped
};

struct VersionInfo {
    uint16_t major = 0;
    uint16_t minor = 0;
    uint32_t flags = 0;
    uint32_t checksum_alg = 0;
    uint32_t section_count = 0;
    uint32_t header_crc32c = 0;
    uint64_t file_size = 0;
    uint64_t feature_bits = 0;
    uint64_t footer_offset = 0;
    uint64_t created_unix = 0;
    uint64_t first_section_offset = 0;
};

bool probe_qbin_version(const std::string& path, VersionInfo& info, LoadError& error);
bool check_version_compatible(const VersionInfo& info, const LoadOptions& options,
                              std::string& error);

struct SectionInfo {
    uint32_t id = 0;
    uint16_t kind = 0;
    uint16_t flags = 0;
    uint64_t offset = 0;
    uint64_t size = 0;
    uint64_t count = 0;
    uint32_t crc32c = 0;
    uint32_t crc32_ieee = 0;
    uint32_t alignment = 64;
    uint32_t payload_version = 0;
    bool known = false;
    bool validated = false;
};

struct StringEntryView {
    ByteSpan text;
    uint32_t hash32 = 0;
    uint64_t payload_offset = 0;
};

struct MetadataEntry {
    std::string key;
    std::string value;
    uint32_t type = 0;
    uint32_t flags = 0;
};

struct RuntimeTensor {
    std::string name;
    uint32_t id = 0;
    DType dtype = DType::Unknown;
    DType storage_dtype = DType::Unknown;
    std::vector<uint64_t> shape;
    uint64_t numel = 0;
    QuantParams quant;
    uint64_t data_file_offset = 0;
    uint64_t data_section_offset = 0;
    ByteSpan data;
    ByteSpan scales_raw;
    ByteSpan zero_points_raw;
    uint32_t data_crc32c = 0;
    uint32_t flags = 0;
    bool valid = false;
};

struct AttrValue {
    enum class Kind { None, Int, Float, String, Ints, Floats, Bytes };
    Kind kind = Kind::None;
    int64_t i = 0;
    double f = 0.0;
    std::string s;
    std::vector<int64_t> ints;
    std::vector<float> floats;
    std::vector<uint8_t> bytes;

    bool as_int(int64_t& out) const;
    bool as_float(double& out) const;
    bool as_string(std::string& out) const;
    bool as_ints(std::vector<int64_t>& out) const;
};

struct GraphNode {
    uint32_t id = 0;
    std::string op;
    std::string name;
    std::vector<uint32_t> inputs;
    std::vector<uint32_t> outputs;
    std::map<std::string, AttrValue> attrs;

    const AttrValue* attr(const std::string& key) const {
        auto it = attrs.find(key);
        return it == attrs.end() ? nullptr : &it->second;
    }
};

struct GraphEdge {
    uint32_t from = 0;
    uint32_t to = 0;
    uint32_t port = 0;
};

struct Graph {
    bool present = false;
    uint32_t flags = 0;
    std::vector<GraphNode> nodes;
    std::vector<GraphEdge> edges;
    std::vector<uint32_t> inputs;
    std::vector<uint32_t> outputs;
    std::map<std::string, AttrValue> attrs;
    std::unordered_map<uint32_t, size_t> node_by_id;

    const GraphNode* find_node(uint32_t id) const {
        auto it = node_by_id.find(id);
        return it == node_by_id.end() ? nullptr : &nodes[it->second];
    }
    GraphNode* find_node(uint32_t id) {
        auto it = node_by_id.find(id);
        return it == node_by_id.end() ? nullptr : &nodes[it->second];
    }
    bool find_node_index(uint32_t id, size_t& index) const {
        auto it = node_by_id.find(id);
        if (it == node_by_id.end()) return false;
        index = it->second;
        return true;
    }
};

struct TokenizerData {
    bool present = false;
    bool config_present = false;
    uint32_t vocab_size = 0;
    uint32_t merge_count = 0;
    uint32_t score_count = 0;
    int32_t bos_id = -1;
    int32_t eos_id = -1;
    int32_t pad_id = -1;
    int32_t unk_id = -1;
    uint32_t model_type = 0;
    uint32_t flags = 0;
    ByteSpan config_raw;
    ByteSpan vocab_raw;
    ByteSpan merges_raw;
    ByteSpan scores_raw;
    std::vector<std::string> vocab_tokens;
    std::vector<uint32_t> vocab_ids;
    std::vector<std::pair<std::string, std::string>> merges;
    std::vector<std::pair<std::string, float>> scores;
};

struct IndexHandles {
    bool present = false;
    ByteSpan config;
    ByteSpan docs;
    ByteSpan doc_content;
    ByteSpan terms;
    ByteSpan postings;
    ByteSpan skip;
    ByteSpan doc_map;
    uint64_t doc_count = 0;
    uint64_t term_count = 0;
    uint64_t skip_count = 0;
    uint64_t doc_map_count = 0;
    ByteSpan patterns;
    ByteSpan aliases;
    ByteSpan pins;
    ByteSpan cues;
    ByteSpan symbols;
    ByteSpan symbol_edge_offsets;
    ByteSpan symbol_edges;
    ByteSpan rules;
    ByteSpan rule_conditions;
    ByteSpan evidence_links;
    ByteSpan type_schema;
    ByteSpan intent_seeds;
    bool has_section(uint32_t id) const;
    ByteSpan section_span(uint32_t id) const;
};

struct RuntimeModel {
    std::shared_ptr<MappedFile> mapping;
    std::string path;
    VersionInfo version;

    std::vector<SectionInfo> sections;
    std::unordered_map<uint32_t, size_t> section_index;

    ByteSpan strings_payload;
    uint64_t strings_data_offset = 0;
    uint64_t strings_data_size = 0;
    std::vector<StringEntryView> strings;

    std::vector<MetadataEntry> metadata;
    std::map<std::string, std::string> meta;

    std::vector<RuntimeTensor> tensors;
    std::unordered_map<std::string, size_t> tensor_by_name;
    std::unordered_map<uint32_t, size_t> tensor_by_id;

    Graph graph;
    TokenizerData tokenizer;
    IndexHandles index;

    const SectionInfo* find_section(uint32_t id) const;
    ByteSpan section_span(uint32_t id) const;
    const RuntimeTensor* find_tensor(const std::string& name) const;
    const RuntimeTensor* find_tensor(uint32_t id) const;
    const std::string* find_meta(const std::string& key) const;
    ByteSpan string_span(uint32_t off, uint32_t len) const;
    std::string string_copy(uint32_t off, uint32_t len, bool* ok = nullptr) const;
    uint64_t mapped_size() const;
};

struct ValidationReport {
    bool valid = false;
    uint64_t file_size = 0;
    uint32_t section_count = 0;
    std::vector<std::string> errors;
    std::string to_string() const;
};

class Loader {
public:
    Loader() = default;

    // Parse and fully validate a qbin v2 file into a new model. `out_model` is
    // only assigned on success.
    bool load(const std::string& path, const LoadOptions& options,
              std::shared_ptr<RuntimeModel>& out_model, LoadError& error);

    // Convenience: load into the Loader's current model (replacing it only on
    // success).
    bool load(const std::string& path, const LoadOptions& options, LoadError& error);

    // Reload the previously loaded path. On failure the old model is retained.
    bool reload(LoadError& error);
    bool reload(const std::string& path, const LoadOptions& options, LoadError& error);

    // Validate only; does not retain a model or mapping.
    bool validate_only(const std::string& path, const LoadOptions& options,
                       ValidationReport& report);

    std::shared_ptr<const RuntimeModel> model() const { return model_; }
    std::shared_ptr<RuntimeModel> model_shared() const { return model_; }
    const std::string& path() const { return path_; }
    const LoadOptions& options() const { return options_; }
    bool loaded() const { return model_ != nullptr; }

    static bool probe_version(const std::string& path, VersionInfo& info,
                              LoadError& error);

private:
    std::string path_;
    LoadOptions options_;
    std::shared_ptr<RuntimeModel> model_;
};

} // namespace runtime
} // namespace qwan
