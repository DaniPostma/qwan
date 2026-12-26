#pragma once

// Persistent disk and memory content-addressed reasoning trace store with
// metadata index, revision lineage, similarity lookup and budget eviction.
//
// Disk layout under StoreConfig::root:
//   index.json            schema "qwan.reasoning.store/1", sorted records
//   objects/<id>.qtr      sealed canonical trace object ("QWTRC001" + CRC32C)
//
// All writes use a sibling temp file + rename (atomic on POSIX). The store is
// single-process/single-threaded; callers coordinate concurrent access.

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <map>
#include <string>
#include <vector>

#include "common.hpp"
#include "similarity.hpp"
#include "trace.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

struct StoreConfig {
    std::filesystem::path root;
    bool memory_only = false;
    std::size_t max_traces = 10000;
    std::uint64_t max_total_bytes = 256ULL * 1024ULL * 1024ULL;
    bool verify_on_load = true;
    bool default_sanitize = true;
    bool keep_versions = true;
    TraceLimits limits;
};

struct TraceRecordMeta {
    std::string id;
    std::string lineage_root;
    std::string parent_id;
    std::uint32_t revision = 1;
    bool latest = true;
    std::string source;
    std::string model_id;
    std::string task;
    std::string domain;
    std::vector<std::string> tags;
    bool success = true;
    double reward = 0.0;
    double quality_score = 0.0;
    std::size_t event_count = 0;
    std::size_t content_bytes = 0;
    std::size_t object_bytes = 0;
    std::uint64_t created_unix = 0;

    Json to_json() const;
    static bool from_json(const Json& value, TraceRecordMeta& out,
                          std::string* error = nullptr);
};

struct PutOptions {
    bool sanitize = true;
    bool validate = true;
    bool overwrite = false;
    bool allow_orphan_parent = false;
    bool allow_version_update = true;
};

struct StoreWriteResult {
    bool ok = false;
    bool existed = false;
    bool versioned = false;
    bool sanitized = false;
    std::string id;
    std::string error;
};

struct StoreFilter {
    bool latest_only = false;
    std::string lineage_root;
    std::string parent_id;
    std::string tag;
    std::string task;
    std::string source;
    int success_filter = -1;  // -1 any, 0 false, 1 true
    bool has_min_quality = false;
    double min_quality = 0.0;
    std::size_t limit = 0;
};

class TraceStore {
 public:
    TraceStore() = default;
    explicit TraceStore(const StoreConfig& config);

    bool open(const StoreConfig& config, std::string* error = nullptr);
    void close();
    bool is_open() const noexcept { return open_; }
    const StoreConfig& config() const noexcept { return config_; }

    StoreWriteResult put_trace(Trace trace, const PutOptions& options = PutOptions());
    StoreWriteResult put_version(const std::string& parent_id, Trace trace,
                                 const PutOptions& options = PutOptions());

    bool get(const std::string& id, Trace& out, std::string* error = nullptr);
    bool exists(const std::string& id) const;
    std::vector<TraceRecordMeta> list(const StoreFilter& filter = StoreFilter()) const;
    std::vector<TraceRecordMeta> history(const std::string& id) const;
    bool latest_for_lineage(const std::string& lineage_root,
                            TraceRecordMeta& out) const;

    bool remove(const std::string& id, std::string* error = nullptr);
    bool set_quality(const std::string& id, double quality_score,
                     std::string* error = nullptr);
    bool set_latest(const std::string& id, const std::string& lineage_root,
                    std::string* error = nullptr);

    bool enforce_budget(const std::string& protect_id = std::string(),
                        std::string* error = nullptr);
    bool flush_index(std::string* error = nullptr);
    bool rebuild_index(std::string* error = nullptr);

    std::vector<SimilarityMatch> find_similar(
        const Trace& query,
        const SimilarityQueryOptions& options = SimilarityQueryOptions(),
        BudgetTracker* budget = nullptr);

    const std::map<std::string, TraceRecordMeta>& records() const noexcept {
        return records_;
    }
    SimilarityIndex& similarity_index() noexcept { return similarity_; }
    const SimilarityIndex& similarity_index() const noexcept { return similarity_; }
    Accounting& accounting() noexcept { return accounting_; }
    const Accounting& accounting() const noexcept { return accounting_; }

 private:
    std::filesystem::path object_path(const std::string& id) const;
    std::filesystem::path index_path() const;
    bool save_index(std::string* error = nullptr);
    bool load_index(std::string* error = nullptr);
    bool write_record_object(const Trace& trace, std::string* error);
    bool read_record_object(const std::string& id, Trace& out, std::string* error);
    TraceRecordMeta make_meta(const Trace& trace, std::size_t object_bytes) const;
    StoreWriteResult put_internal(Trace trace, const PutOptions& options);

    StoreConfig config_;
    bool open_ = false;
    std::map<std::string, TraceRecordMeta> records_;
    std::map<std::string, Trace> memory_;
    SimilarityIndex similarity_;
    Accounting accounting_;
};

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
