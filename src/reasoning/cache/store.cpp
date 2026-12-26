#include "store.hpp"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <set>

#include "json.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

namespace {

Json strings_to_json_array(const std::vector<std::string>& values) {
    Json array = Json::array();
    for (const auto& value : values) array.push_back(Json::string(value));
    return array;
}

bool json_strings(const Json& value, std::vector<std::string>& out,
                  std::string* error, const char* field) {
    out.clear();
    if (!value.is_array()) {
        if (error) *error = std::string(field) + " is not an array";
        return false;
    }
    for (const auto& item : value.as_array()) {
        if (!item.is_string()) {
            if (error) *error = std::string(field) + " contains non-string";
            return false;
        }
        out.push_back(item.as_string());
    }
    return true;
}

std::string field_str(const Json& object, const char* key,
                      const std::string& fallback = std::string()) {
    const Json* value = object.find(key);
    if (value == nullptr || !value->is_string()) return fallback;
    return value->as_string();
}

bool field_bool(const Json& object, const char* key, bool fallback) {
    const Json* value = object.find(key);
    if (value == nullptr || !value->is_bool()) return fallback;
    return value->as_bool();
}

double field_double(const Json& object, const char* key, double fallback) {
    const Json* value = object.find(key);
    if (value == nullptr || !value->is_number()) return fallback;
    return value->as_number();
}

std::uint64_t field_u64(const Json& object, const char* key, std::uint64_t fallback) {
    const Json* value = object.find(key);
    if (value == nullptr || !value->is_number()) return fallback;
    return value->as_uint64(fallback);
}

bool is_valid_id(const std::string& id) {
    if (id.size() != kSha256HexSize) return false;
    for (char c : id) {
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
    }
    return true;
}

}  // namespace

Json TraceRecordMeta::to_json() const {
    Json root = Json::object();
    root.set("id", Json::string(id));
    root.set("lineage_root", Json::string(lineage_root));
    root.set("parent_id", Json::string(parent_id));
    root.set("revision", Json::uinteger(revision));
    root.set("latest", Json::boolean(latest));
    root.set("source", Json::string(source));
    root.set("model_id", Json::string(model_id));
    root.set("task", Json::string(task));
    root.set("domain", Json::string(domain));
    root.set("tags", strings_to_json_array(tags));
    root.set("success", Json::boolean(success));
    root.set("reward", Json::number(reward));
    root.set("quality_score", Json::number(quality_score));
    root.set("event_count", Json::uinteger(event_count));
    root.set("content_bytes", Json::uinteger(content_bytes));
    root.set("object_bytes", Json::uinteger(object_bytes));
    root.set("created_unix", Json::uinteger(created_unix));
    return root;
}

bool TraceRecordMeta::from_json(const Json& value, TraceRecordMeta& out,
                                std::string* error) {
    if (!value.is_object()) {
        if (error) *error = "store record is not an object";
        return false;
    }
    TraceRecordMeta record;
    record.id = field_str(value, "id");
    if (!is_valid_id(record.id)) {
        if (error) *error = "store record has invalid id";
        return false;
    }
    record.lineage_root = field_str(value, "lineage_root", record.id);
    if (!is_valid_id(record.lineage_root)) record.lineage_root = record.id;
    record.parent_id = field_str(value, "parent_id");
    if (!record.parent_id.empty() && !is_valid_id(record.parent_id)) {
        if (error) *error = "store record has invalid parent_id";
        return false;
    }
    record.revision = static_cast<std::uint32_t>(field_u64(value, "revision", 1));
    if (record.revision == 0) record.revision = 1;
    record.latest = field_bool(value, "latest", true);
    record.source = field_str(value, "source");
    record.model_id = field_str(value, "model_id");
    record.task = field_str(value, "task");
    record.domain = field_str(value, "domain");
    const Json* tags = value.find("tags");
    if (tags != nullptr && !json_strings(*tags, record.tags, error, "tags")) {
        return false;
    }
    record.success = field_bool(value, "success", true);
    record.reward = field_double(value, "reward", 0.0);
    record.quality_score = field_double(value, "quality_score", 0.0);
    record.event_count = static_cast<std::size_t>(field_u64(value, "event_count", 0));
    record.content_bytes = static_cast<std::size_t>(field_u64(value, "content_bytes", 0));
    record.object_bytes = static_cast<std::size_t>(field_u64(value, "object_bytes", 0));
    record.created_unix = field_u64(value, "created_unix", 0);
    out = std::move(record);
    return true;
}

TraceStore::TraceStore(const StoreConfig& config) { (void)open(config); }

bool TraceStore::open(const StoreConfig& config, std::string* error) {
    close();
    config_ = config;
    accounting_.reset();
    similarity_.set_config(SimilarityConfig());
    records_.clear();
    memory_.clear();
    similarity_.clear();

    if (!config_.memory_only) {
        if (config_.root.empty()) {
            if (error) *error = "store root is empty";
            return false;
        }
        if (!ensure_directory(config_.root, error)) return false;
        if (!ensure_directory(config_.root / "objects", error)) return false;

        const std::filesystem::path idx = index_path();
        std::error_code ec;
        const bool has_index = std::filesystem::exists(idx, ec);
        if (has_index && !load_index(error)) return false;

        // Rebuild similarity fingerprints and optionally verify object bytes.
        std::vector<std::string> invalid_ids;
        for (const auto& entry : records_) {
            Trace trace;
            std::string load_error;
            if (!read_record_object(entry.first, trace, &load_error)) {
                if (config_.verify_on_load) {
                    if (error) {
                        *error = "failed to verify stored trace " + entry.first +
                                 ": " + load_error;
                    }
                    return false;
                }
                invalid_ids.push_back(entry.first);
                continue;
            }
            if (trace.id != entry.first) {
                if (config_.verify_on_load) {
                    if (error) *error = "stored trace id mismatch: " + entry.first;
                    return false;
                }
                invalid_ids.push_back(entry.first);
                continue;
            }
            if (config_.verify_on_load) {
                ValidationOptions options;
                options.verify_id = true;
                options.check_secrets = false;
                options.limits = config_.limits;
                const ValidationReport report = validate_trace(trace, options);
                if (!report.valid) {
                    if (error) {
                        *error = "stored trace failed validation: " + entry.first;
                    }
                    return false;
                }
                const TraceRecordMeta expected = make_meta(trace, entry.second.object_bytes);
                if (expected.id != entry.second.id ||
                    expected.revision != entry.second.revision ||
                    expected.parent_id != entry.second.parent_id) {
                    if (error) {
                        *error = "store index metadata mismatch for " + entry.first;
                    }
                    return false;
                }
            }
            similarity_.add(build_fingerprint(trace, similarity_.config()));
        }
        for (const auto& id : invalid_ids) records_.erase(id);

        if (!has_index) {
            // Rebuild from objects/ directory if no index existed.
            if (records_.empty()) {
                std::error_code dir_ec;
                for (const auto& item :
                     std::filesystem::directory_iterator(config_.root / "objects", dir_ec)) {
                    if (dir_ec) break;
                    if (!item.is_regular_file()) continue;
                    if (item.path().extension() != ".qtr") continue;
                    const std::string stem = item.path().stem().string();
                    if (!is_valid_id(stem)) continue;
                    Trace trace;
                    std::string load_error;
                    if (!read_record_object(stem, trace, &load_error)) {
                        if (config_.verify_on_load) {
                            if (error) {
                                *error = "corrupt trace object during index rebuild: " +
                                         stem + ": " + load_error;
                            }
                            return false;
                        }
                        continue;
                    }
                    std::error_code size_ec;
                    const auto file_size =
                        std::filesystem::file_size(item.path(), size_ec);
                    TraceRecordMeta meta = make_meta(
                        trace, size_ec ? 0 : static_cast<std::size_t>(file_size));
                    records_[meta.id] = meta;
                    similarity_.add(build_fingerprint(trace, similarity_.config()));
                }
            }
            if (!save_index(error)) return false;
        }
    }
    open_ = true;
    return true;
}

void TraceStore::close() {
    open_ = false;
    records_.clear();
    memory_.clear();
    similarity_.clear();
}

std::filesystem::path TraceStore::object_path(const std::string& id) const {
    return config_.root / "objects" / (id + ".qtr");
}

std::filesystem::path TraceStore::index_path() const {
    return config_.root / "index.json";
}

bool TraceStore::save_index(std::string* error) {
    if (config_.memory_only) return true;
    Json root = Json::object();
    root.set("schema", Json::string("qwan.reasoning.store/1"));
    root.set("format_version", Json::uinteger(1));
    Json list = Json::array();
    for (const auto& entry : records_) {
        list.push_back(entry.second.to_json());
    }
    root.set("records", std::move(list));
    return atomic_write_file(index_path(), root.dump(2), error);
}

bool TraceStore::load_index(std::string* error) {
    std::string text;
    if (!read_text_file(index_path(), text, error)) return false;
    Json parsed;
    JsonParseError parse_error;
    if (!parse_json(text, parsed, &parse_error)) {
        if (error) {
            *error = "store index JSON error at line " +
                     std::to_string(parse_error.line) + ": " + parse_error.message;
        }
        return false;
    }
    if (!parsed.is_object()) {
        if (error) *error = "store index root is not an object";
        return false;
    }
    const Json* schema = parsed.find("schema");
    if (schema != nullptr &&
        (!schema->is_string() || schema->as_string() != "qwan.reasoning.store/1")) {
        if (error) *error = "unsupported store index schema";
        return false;
    }
    const Json* records = parsed.find("records");
    if (records == nullptr || !records->is_array()) {
        if (error) *error = "store index has no records array";
        return false;
    }
    records_.clear();
    for (const auto& item : records->as_array()) {
        TraceRecordMeta meta;
        if (!TraceRecordMeta::from_json(item, meta, error)) return false;
        if (records_.find(meta.id) != records_.end()) {
            if (error) *error = "duplicate trace id in store index: " + meta.id;
            return false;
        }
        records_.emplace(meta.id, std::move(meta));
    }
    return true;
}

bool TraceStore::write_record_object(const Trace& trace, std::string* error) {
    if (config_.memory_only) return true;
    const std::string bytes = serialize_trace_object(trace);
    return atomic_write_file(object_path(trace.id), bytes, error);
}

bool TraceStore::read_record_object(const std::string& id, Trace& out,
                                    std::string* error) {
    if (config_.memory_only) {
        auto it = memory_.find(id);
        if (it == memory_.end()) {
            if (error) *error = "trace not in memory store";
            return false;
        }
        out = it->second;
        return true;
    }
    std::string bytes;
    if (!read_binary_file(object_path(id), bytes, error)) return false;
    if (!deserialize_trace_object(bytes, out, error)) return false;
    return true;
}

TraceRecordMeta TraceStore::make_meta(const Trace& trace,
                                      std::size_t object_bytes) const {
    TraceRecordMeta meta;
    meta.id = trace.id;
    meta.parent_id = trace.parent_id;
    meta.revision = trace.revision == 0 ? 1 : trace.revision;
    meta.source = trace.metadata.source;
    meta.model_id = trace.metadata.model_id;
    meta.task = trace.metadata.task;
    meta.domain = trace.metadata.domain;
    meta.tags = trace.metadata.tags;
    meta.success = trace.metadata.success;
    meta.reward = trace.metadata.reward;
    meta.quality_score = 0.0;
    auto ext = trace.extensions.find("qwan.quality.score");
    if (ext != trace.extensions.end()) {
        try {
            std::size_t used = 0;
            double value = std::stod(ext->second, &used);
            if (used == ext->second.size() && std::isfinite(value)) {
                meta.quality_score = value;
            }
        } catch (...) {
            // Ignore malformed informational quality extension.
        }
    }
    meta.event_count = trace.events.size();
    meta.content_bytes = trace_content_bytes(trace);
    meta.object_bytes = object_bytes;
    meta.created_unix = trace.metadata.created_unix;
    return meta;
}

StoreWriteResult TraceStore::put_trace(Trace trace, const PutOptions& options) {
    return put_internal(std::move(trace), options);
}

StoreWriteResult TraceStore::put_version(const std::string& parent_id, Trace trace,
                                         const PutOptions& options) {
    PutOptions effective = options;
    effective.allow_orphan_parent = false;
    trace.parent_id = parent_id;
    return put_trace(std::move(trace), effective);
}

bool TraceStore::get(const std::string& id, Trace& out, std::string* error) {
    if (!open_) {
        if (error) *error = "store is not open";
        return false;
    }
    auto record_it = records_.find(id);
    if (record_it == records_.end()) {
        ++accounting_.store_misses;
        if (error) *error = "trace not found: " + id;
        return false;
    }
    std::string load_error;
    if (!read_record_object(id, out, &load_error)) {
        ++accounting_.store_misses;
        if (error) *error = load_error;
        return false;
    }
    if (out.id != id) {
        ++accounting_.store_misses;
        if (error) *error = "stored trace id mismatch";
        return false;
    }
    ++accounting_.store_hits;
    ++accounting_.traces_read;
    ++accounting_.bytes_in;
    accounting_.bytes_in += record_it->second.object_bytes;
    return true;
}

bool TraceStore::exists(const std::string& id) const {
    return records_.find(id) != records_.end();
}

std::vector<TraceRecordMeta> TraceStore::list(const StoreFilter& filter) const {
    std::vector<TraceRecordMeta> out;
    for (const auto& entry : records_) {
        const TraceRecordMeta& meta = entry.second;
        if (filter.latest_only && !meta.latest) continue;
        if (!filter.lineage_root.empty() && meta.lineage_root != filter.lineage_root) continue;
        if (!filter.parent_id.empty() && meta.parent_id != filter.parent_id) continue;
        if (!filter.task.empty() && meta.task != filter.task) continue;
        if (!filter.source.empty() && meta.source != filter.source) continue;
        if (!filter.tag.empty() &&
            std::find(meta.tags.begin(), meta.tags.end(), filter.tag) == meta.tags.end()) {
            continue;
        }
        if (filter.success_filter >= 0 &&
            meta.success != (filter.success_filter != 0)) {
            continue;
        }
        if (filter.has_min_quality && meta.quality_score < filter.min_quality) continue;
        out.push_back(meta);
    }
    std::sort(out.begin(), out.end(), [](const TraceRecordMeta& a,
                                         const TraceRecordMeta& b) {
        if (a.created_unix != b.created_unix) return a.created_unix < b.created_unix;
        return a.id < b.id;
    });
    if (filter.limit > 0 && out.size() > filter.limit) out.resize(filter.limit);
    return out;
}

std::vector<TraceRecordMeta> TraceStore::history(const std::string& id) const {
    std::vector<TraceRecordMeta> chain;
    std::set<std::string> seen;
    std::string current = id;
    while (!current.empty()) {
        if (seen.find(current) != seen.end()) break;  // cycle guard
        seen.insert(current);
        auto it = records_.find(current);
        if (it == records_.end()) break;
        chain.push_back(it->second);
        current = it->second.parent_id;
    }
    std::reverse(chain.begin(), chain.end());
    return chain;
}

bool TraceStore::latest_for_lineage(const std::string& lineage_root,
                                    TraceRecordMeta& out) const {
    const TraceRecordMeta* best = nullptr;
    for (const auto& entry : records_) {
        const TraceRecordMeta& meta = entry.second;
        if (meta.lineage_root != lineage_root) continue;
        if (best == nullptr || meta.revision > best->revision ||
            (meta.revision == best->revision && meta.id < best->id)) {
            best = &meta;
        }
    }
    if (best == nullptr) return false;
    out = *best;
    return true;
}

bool TraceStore::remove(const std::string& id, std::string* error) {
    auto it = records_.find(id);
    if (it == records_.end()) {
        if (error) *error = "trace not found: " + id;
        return false;
    }
    const TraceRecordMeta removed = it->second;
    records_.erase(it);
    memory_.erase(id);
    similarity_.remove(id);
    if (!config_.memory_only) {
        std::error_code ec;
        std::filesystem::remove(object_path(id), ec);
    }
    // Promote the parent to latest if it is the closest remaining ancestor.
    if (!removed.parent_id.empty()) {
        auto parent = records_.find(removed.parent_id);
        if (parent != records_.end()) {
            bool has_child = false;
            for (const auto& entry : records_) {
                if (entry.second.parent_id == removed.parent_id) {
                    has_child = true;
                    break;
                }
            }
            if (!has_child) parent->second.latest = true;
        }
    }
    return save_index(error);
}

bool TraceStore::set_quality(const std::string& id, double quality_score,
                             std::string* error) {
    auto it = records_.find(id);
    if (it == records_.end()) {
        if (error) *error = "trace not found: " + id;
        return false;
    }
    it->second.quality_score = std::isfinite(quality_score) ? quality_score : 0.0;
    return save_index(error);
}

bool TraceStore::set_latest(const std::string& id, const std::string& lineage_root,
                            std::string* error) {
    auto target = records_.find(id);
    if (target == records_.end()) {
        if (error) *error = "trace not found: " + id;
        return false;
    }
    for (auto& entry : records_) {
        if (entry.second.lineage_root == lineage_root) {
            entry.second.latest = (entry.first == id);
        }
    }
    return save_index(error);
}

bool TraceStore::enforce_budget(const std::string& protect_id, std::string* error) {
    if (config_.max_traces == 0 && config_.max_total_bytes == 0) return true;
    auto exceeds = [&]() {
        if (config_.max_traces != 0 && records_.size() > config_.max_traces) return true;
        if (config_.max_total_bytes != 0) {
            std::uint64_t total = 0;
            for (const auto& entry : records_) {
                total += entry.second.object_bytes;
                if (total > config_.max_total_bytes) return true;
            }
        }
        return false;
    };
    while (exceeds()) {
        const TraceRecordMeta* victim = nullptr;
        for (const auto& entry : records_) {
            if (entry.first == protect_id) continue;
            const TraceRecordMeta& meta = entry.second;
            if (victim == nullptr ||
                meta.quality_score < victim->quality_score ||
                (meta.quality_score == victim->quality_score &&
                 (meta.created_unix < victim->created_unix ||
                  (meta.created_unix == victim->created_unix &&
                   meta.id < victim->id)))) {
                victim = &meta;
            }
        }
        if (victim == nullptr) break;
        const std::string victim_id = victim->id;
        if (!remove(victim_id, error)) return false;
        ++accounting_.store_evictions;
    }
    return true;
}

bool TraceStore::flush_index(std::string* error) {
    return save_index(error);
}

bool TraceStore::rebuild_index(std::string* error) {
    if (config_.memory_only) return true;
    records_.clear();
    similarity_.clear();
    std::error_code ec;
    if (!std::filesystem::exists(config_.root / "objects", ec)) {
        if (!ensure_directory(config_.root / "objects", error)) return false;
    }
    for (const auto& item :
         std::filesystem::directory_iterator(config_.root / "objects", ec)) {
        if (ec) break;
        if (!item.is_regular_file()) continue;
        if (item.path().extension() != ".qtr") continue;
        const std::string stem = item.path().stem().string();
        if (!is_valid_id(stem)) continue;
        Trace trace;
        std::string load_error;
        if (!read_record_object(stem, trace, &load_error)) {
            if (error) *error = "corrupt trace object " + stem + ": " + load_error;
            return false;
        }
        std::error_code size_ec;
        const auto size = std::filesystem::file_size(item.path(), size_ec);
        TraceRecordMeta meta = make_meta(trace, size_ec ? 0 : static_cast<std::size_t>(size));
        records_[meta.id] = meta;
        similarity_.add(build_fingerprint(trace, similarity_.config()));
    }
    // Recompute lineage latest flags from parent links.
    std::map<std::string, std::uint32_t> max_rev;
    for (const auto& entry : records_) {
        auto& rev = max_rev[entry.second.lineage_root];
        if (entry.second.revision > rev) rev = entry.second.revision;
    }
    for (auto& entry : records_) {
        entry.second.latest = entry.second.revision >= max_rev[entry.second.lineage_root];
    }
    return save_index(error);
}

std::vector<SimilarityMatch> TraceStore::find_similar(
    const Trace& query, const SimilarityQueryOptions& options,
    BudgetTracker* budget) {
    return similarity_.find_similar_trace(query, options, &accounting_, budget);
}

// ---------------------------------------------------------------------------
// put internal implementation
// ---------------------------------------------------------------------------

StoreWriteResult TraceStore::put_internal(Trace trace, const PutOptions& options) {
    StoreWriteResult result;
    if (!open_) {
        result.error = "store is not open";
        return result;
    }
    const bool do_sanitize = options.sanitize && config_.default_sanitize;
    if (do_sanitize) {
        SanitizeOptions sanitize_options;
        sanitize_options.limits = config_.limits;
        SanitizeStats stats;
        trace = sanitize_and_seal_trace(std::move(trace), sanitize_options, &stats);
        result.sanitized = (stats.events_dropped > 0 || stats.events_truncated > 0 ||
                            stats.secrets_redacted > 0 || stats.control_chars_removed > 0 ||
                            stats.attributes_dropped > 0);
    } else {
        if (trace.format_version == 0) trace.format_version = kTraceFormatVersion;
        if (trace.revision == 0) trace.revision = 1;
        seal_trace(trace);
    }
    if (options.validate) {
        ValidationOptions validation_options;
        validation_options.verify_id = true;
        validation_options.check_secrets = false;
        validation_options.limits = config_.limits;
        const ValidationReport report = validate_trace(trace, validation_options);
        if (!report.valid) {
            result.error = report.issues.empty() ? "invalid trace"
                                                 : report.issues.front().code + ": " +
                                                       report.issues.front().message;
            return result;
        }
    }
    result.id = trace.id;
    auto existing = records_.find(trace.id);
    if (existing != records_.end()) {
        result.existed = true;
        if (!options.overwrite) {
            result.ok = true;
            return result;
        }
        // Overwrite updates metadata; content bytes are identical by ID.
        TraceRecordMeta meta = make_meta(trace, existing->second.object_bytes);
        meta.lineage_root = trace.parent_id.empty() ? trace.id
                           : (records_.count(trace.parent_id) ? records_[trace.parent_id].lineage_root
                                                              : trace.id);
        meta.latest = existing->second.latest;
        records_[trace.id] = meta;
        if (config_.memory_only) memory_[trace.id] = trace;
        similarity_.add(build_fingerprint(trace, similarity_.config()));
        ++accounting_.traces_written;
        if (!save_index(&result.error)) return result;
        result.ok = true;
        return result;
    }

    // Resolve version lineage.
    if (!trace.parent_id.empty()) {
        auto parent_it = records_.find(trace.parent_id);
        if (parent_it == records_.end()) {
            if (!options.allow_orphan_parent) {
                result.error = "parent trace not found: " + trace.parent_id;
                return result;
            }
            trace.revision = trace.revision == 0 ? 1 : trace.revision;
        } else {
            if (!options.allow_version_update && !config_.keep_versions) {
                result.error = "version updates disabled";
                return result;
            }
            if (trace.revision <= parent_it->second.revision) {
                trace.revision = parent_it->second.revision + 1;
            }
            result.versioned = true;
        }
    } else if (trace.revision == 0) {
        trace.revision = 1;
    }
    seal_trace(trace);
    result.id = trace.id;
    // Re-check ID after lineage resolution (revision may have changed).
    existing = records_.find(trace.id);
    if (existing != records_.end()) {
        result.existed = true;
        result.ok = true;
        return result;
    }

    const std::string object_bytes = serialize_trace_object(trace);
    const std::size_t object_size = object_bytes.size();
    if (!config_.memory_only) {
        if (!atomic_write_file(object_path(trace.id), object_bytes, &result.error)) {
            return result;
        }
    } else {
        memory_[trace.id] = trace;
    }
    TraceRecordMeta meta = make_meta(trace, object_size);
    if (!trace.parent_id.empty()) {
        auto parent_it = records_.find(trace.parent_id);
        if (parent_it != records_.end()) {
            meta.lineage_root = parent_it->second.lineage_root;
            parent_it->second.latest = false;
        } else {
            meta.lineage_root = trace.id;
        }
    } else {
        meta.lineage_root = trace.id;
    }
    meta.latest = true;
    records_[trace.id] = meta;
    similarity_.add(build_fingerprint(trace, similarity_.config()));
    ++accounting_.traces_written;
    accounting_.events_out += trace.events.size();
    accounting_.bytes_out += object_size;
    if (!save_index(&result.error)) {
        // Roll back in-memory state on index save failure.
        records_.erase(trace.id);
        memory_.erase(trace.id);
        similarity_.remove(trace.id);
        if (!config_.memory_only) {
            std::error_code ec;
            std::filesystem::remove(object_path(trace.id), ec);
        }
        return result;
    }
    if (!enforce_budget(trace.id, &result.error)) return result;
    result.ok = true;
    return result;
}

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
