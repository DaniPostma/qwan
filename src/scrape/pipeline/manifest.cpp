#include "manifest.hpp"

#include <filesystem>
#include <fstream>
#include <iomanip>
#include <sstream>

namespace qwan::pipeline {

JsonValue shard_config_to_json(const ShardConfig& cfg) {
    JsonValue obj = JsonValue::object();
    obj.set("max_chunks_per_shard", JsonValue(static_cast<int64_t>(cfg.max_chunks_per_shard)));
    obj.set("max_bytes_per_shard", JsonValue::unsigned_int(cfg.max_bytes_per_shard));
    obj.set("store_text", JsonValue(cfg.store_text));
    obj.set("store_token_ids", JsonValue(cfg.store_token_ids));
    obj.set("fsync", JsonValue(cfg.fsync));
    obj.set("json_indent", JsonValue(static_cast<int64_t>(cfg.json_indent)));
    return obj;
}

bool shard_config_from_json(const JsonValue& value, ShardConfig* out, std::string* error) {
    if (!out || !value.is_object()) {
        if (error) *error = "shard_config is not an object";
        return false;
    }
    ShardConfig cfg;
    cfg.max_chunks_per_shard = static_cast<uint32_t>(value.get_uint("max_chunks_per_shard", 4096));
    cfg.max_bytes_per_shard = value.get_uint("max_bytes_per_shard", 64ULL * 1024ULL * 1024ULL);
    cfg.store_text = value.get_bool("store_text", true);
    cfg.store_token_ids = value.get_bool("store_token_ids", false);
    cfg.fsync = value.get_bool("fsync", true);
    cfg.json_indent = static_cast<int>(value.get_int("json_indent", 0));
    if (cfg.max_chunks_per_shard == 0) {
        if (error) *error = "max_chunks_per_shard must be > 0";
        return false;
    }
    if (cfg.max_bytes_per_shard == 0) {
        if (error) *error = "max_bytes_per_shard must be > 0";
        return false;
    }
    if (cfg.json_indent < 0 || cfg.json_indent > 16) {
        if (error) *error = "json_indent must be in [0,16]";
        return false;
    }
    *out = cfg;
    return true;
}

JsonValue stats_to_json(const PipelineStats& s) {
    JsonValue obj = JsonValue::object();
    obj.set("files_discovered", JsonValue::unsigned_int(s.files_discovered));
    obj.set("files_processed", JsonValue::unsigned_int(s.files_processed));
    obj.set("bytes_read", JsonValue::unsigned_int(s.bytes_read));
    obj.set("documents_parsed", JsonValue::unsigned_int(s.documents_parsed));
    obj.set("parse_errors", JsonValue::unsigned_int(s.parse_errors));
    obj.set("documents_cleaned", JsonValue::unsigned_int(s.documents_cleaned));
    obj.set("documents_duplicate", JsonValue::unsigned_int(s.documents_duplicate));
    obj.set("documents_uncleanable", JsonValue::unsigned_int(s.documents_uncleanable));
    obj.set("documents_kept", JsonValue::unsigned_int(s.documents_kept));
    obj.set("chunks_emitted", JsonValue::unsigned_int(s.chunks_emitted));
    obj.set("chunks_duplicate", JsonValue::unsigned_int(s.chunks_duplicate));
    obj.set("chunks_exact_duplicate", JsonValue::unsigned_int(s.chunks_exact_duplicate));
    obj.set("chunks_near_duplicate", JsonValue::unsigned_int(s.chunks_near_duplicate));
    obj.set("chunks_quality_rejected", JsonValue::unsigned_int(s.chunks_quality_rejected));
    obj.set("chunks_kept", JsonValue::unsigned_int(s.chunks_kept));
    obj.set("tokens_in", JsonValue::unsigned_int(s.tokens_in));
    obj.set("tokens_kept", JsonValue::unsigned_int(s.tokens_kept));
    obj.set("shards_written", JsonValue::unsigned_int(s.shards_written));
    obj.set("bytes_written", JsonValue::unsigned_int(s.bytes_written));
    obj.set("budget_stops", JsonValue::unsigned_int(s.budget_stops));
    return obj;
}

bool stats_from_json(const JsonValue& value, PipelineStats* out, std::string* error) {
    if (!out || !value.is_object()) {
        if (error) *error = "stats is not an object";
        return false;
    }
    PipelineStats s;
    s.files_discovered = value.get_uint("files_discovered");
    s.files_processed = value.get_uint("files_processed");
    s.bytes_read = value.get_uint("bytes_read");
    s.documents_parsed = value.get_uint("documents_parsed");
    s.parse_errors = value.get_uint("parse_errors");
    s.documents_cleaned = value.get_uint("documents_cleaned");
    s.documents_duplicate = value.get_uint("documents_duplicate");
    s.documents_uncleanable = value.get_uint("documents_uncleanable");
    s.documents_kept = value.get_uint("documents_kept");
    s.chunks_emitted = value.get_uint("chunks_emitted");
    s.chunks_duplicate = value.get_uint("chunks_duplicate");
    s.chunks_exact_duplicate = value.get_uint("chunks_exact_duplicate");
    s.chunks_near_duplicate = value.get_uint("chunks_near_duplicate");
    s.chunks_quality_rejected = value.get_uint("chunks_quality_rejected");
    s.chunks_kept = value.get_uint("chunks_kept");
    s.tokens_in = value.get_uint("tokens_in");
    s.tokens_kept = value.get_uint("tokens_kept");
    s.shards_written = value.get_uint("shards_written");
    s.bytes_written = value.get_uint("bytes_written");
    s.budget_stops = value.get_uint("budget_stops");
    *out = s;
    return true;
}

JsonValue shard_info_to_json(const ShardInfo& info) {
    JsonValue obj = JsonValue::object();
    obj.set("index", JsonValue(static_cast<int64_t>(info.index)));
    obj.set("path", JsonValue(info.path));
    obj.set("byte_size", JsonValue::unsigned_int(info.byte_size));
    obj.set("sha256", JsonValue(info.sha256));
    obj.set("chunks", JsonValue::unsigned_int(info.chunks));
    obj.set("tokens", JsonValue::unsigned_int(info.tokens));
    obj.set("documents", JsonValue::unsigned_int(info.documents));
    return obj;
}

bool shard_info_from_json(const JsonValue& value, ShardInfo* out, std::string* error) {
    if (!out || !value.is_object()) {
        if (error) *error = "shard entry is not an object";
        return false;
    }
    ShardInfo info;
    info.index = static_cast<uint32_t>(value.get_uint("index"));
    info.path = value.get_string("path");
    info.byte_size = value.get_uint("byte_size");
    info.sha256 = value.get_string("sha256");
    info.chunks = value.get_uint("chunks");
    info.tokens = value.get_uint("tokens");
    info.documents = value.get_uint("documents");
    if (info.path.empty()) {
        if (error) *error = "shard entry missing path";
        return false;
    }
    *out = info;
    return true;
}

static JsonValue manifest_to_json_internal(const Manifest& m, bool include_corpus_id) {
    JsonValue root = JsonValue::object();
    root.set("schema", JsonValue(m.schema));
    root.set("format_version", JsonValue(static_cast<int64_t>(m.format_version)));
    if (include_corpus_id) root.set("corpus_id", JsonValue(m.corpus_id));
    root.set("pipeline_version", JsonValue(m.pipeline_version));
    root.set("created_unix", JsonValue::unsigned_int(m.created_unix));
    root.set("tokenizer", JsonValue(m.tokenizer_name));
    root.set("vocab_size", JsonValue::unsigned_int(m.vocab_size));
    root.set("complete", JsonValue(m.complete));
    root.set("truncated_by_budget", JsonValue(m.truncated_by_budget));
    root.set("document_count", JsonValue::unsigned_int(m.document_count));
    root.set("chunk_count", JsonValue::unsigned_int(m.chunk_count));
    root.set("token_count", JsonValue::unsigned_int(m.token_count));
    root.set("total_bytes", JsonValue::unsigned_int(m.total_bytes));
    root.set("shard_config", shard_config_to_json(m.shard_config));
    root.set("settings", m.settings);
    root.set("stats", stats_to_json(m.stats));
    JsonValue shards = JsonValue::array();
    for (const ShardInfo& s : m.shards) shards.push(shard_info_to_json(s));
    root.set("shards", std::move(shards));
    return root;
}

JsonValue Manifest::to_json() const {
    return manifest_to_json_internal(*this, true);
}

bool Manifest::from_json(const JsonValue& value, Manifest* out, std::string* error) {
    if (!out || !value.is_object()) {
        if (error) *error = "manifest is not an object";
        return false;
    }
    Manifest m;
    m.schema = value.get_string("schema");
    m.format_version = static_cast<uint32_t>(value.get_uint("format_version"));
    m.corpus_id = value.get_string("corpus_id");
    m.pipeline_version = value.get_string("pipeline_version", kPipelineVersion);
    m.created_unix = value.get_uint("created_unix");
    m.tokenizer_name = value.get_string("tokenizer", "byte");
    m.vocab_size = value.get_uint("vocab_size", 256);
    m.complete = value.get_bool("complete", false);
    m.truncated_by_budget = value.get_bool("truncated_by_budget", false);
    m.document_count = value.get_uint("document_count");
    m.chunk_count = value.get_uint("chunk_count");
    m.token_count = value.get_uint("token_count");
    m.total_bytes = value.get_uint("total_bytes");
    if (const JsonValue* sc = value.get_object("shard_config")) {
        std::string cfg_error;
        if (!shard_config_from_json(*sc, &m.shard_config, &cfg_error)) {
            if (error) *error = cfg_error;
            return false;
        }
    }
    if (const JsonValue* st = value.find("settings")) m.settings = *st;
    if (const JsonValue* stats = value.get_object("stats")) {
        std::string stats_error;
        if (!stats_from_json(*stats, &m.stats, &stats_error)) {
            if (error) *error = stats_error;
            return false;
        }
    }
    if (const JsonValue* shards = value.get_array("shards")) {
        for (size_t i = 0; i < shards->items().size(); ++i) {
            ShardInfo info;
            std::string info_error;
            if (!shard_info_from_json(shards->items()[i], &info, &info_error)) {
                if (error) *error = "shards[" + std::to_string(i) + "]: " + info_error;
                return false;
            }
            m.shards.push_back(std::move(info));
        }
    }
    *out = std::move(m);
    return true;
}

bool Manifest::validate(std::string* error) const {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    if (schema != kCorpusManifestSchema) return fail("unsupported manifest schema: " + schema);
    if (format_version != 1) return fail("unsupported manifest format_version");
    if (shard_config.max_chunks_per_shard == 0 || shard_config.max_bytes_per_shard == 0) {
        return fail("invalid shard_config limits");
    }
    uint64_t shard_chunks = 0;
    uint64_t shard_tokens = 0;
    uint64_t shard_bytes = 0;
    for (size_t i = 0; i < shards.size(); ++i) {
        const ShardInfo& s = shards[i];
        if (s.index != i) return fail("shard indices must be contiguous from 0");
        if (s.path.empty() || s.path[0] == '/' || s.path.find("..") != std::string::npos) {
            return fail("unsafe shard path: " + s.path);
        }
        if (s.sha256.size() != 64) return fail("shard sha256 must be 64 hex characters");
        shard_chunks += s.chunks;
        shard_tokens += s.tokens;
        shard_bytes += s.byte_size;
    }
    if (shard_chunks != chunk_count) {
        return fail("manifest chunk_count does not match shard totals");
    }
    if (shard_tokens != token_count) {
        return fail("manifest token_count does not match shard totals");
    }
    if (shard_bytes != total_bytes) {
        return fail("manifest total_bytes does not match shard totals");
    }
    return true;
}

std::string compute_corpus_id(const Manifest& manifest) {
    JsonValue root = manifest_to_json_internal(manifest, false);
    // corpus_id is derived from the canonical manifest payload with the id
    // omitted; timestamps are included only when the caller sets them.
    return "corpus-" + sha256_hex(root.dump(0)).substr(0, 24);
}

std::string manifest_digest(const Manifest& manifest) {
    return sha256_hex(manifest.to_json().dump(0));
}

std::string shard_relative_path(uint32_t index) {
    std::ostringstream ss;
    ss << "shards/shard-" << std::setw(5) << std::setfill('0') << index << ".jsonl";
    return ss.str();
}

bool write_manifest_file(const std::string& corpus_dir, const Manifest& manifest, bool atomic,
                         std::string* error) {
    namespace fs = std::filesystem;
    std::error_code ec;
    fs::create_directories(corpus_dir, ec);
    if (ec) {
        if (error) *error = "cannot create corpus directory: " + ec.message();
        return false;
    }
    std::string path = (fs::path(corpus_dir) / "manifest.json").string();
    std::string text = manifest.to_json().dump(2);
    text.push_back('\n');
    if (atomic) return write_file_atomic(path, text, true, error);
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        if (error) *error = "cannot open manifest for writing: " + path;
        return false;
    }
    out.write(text.data(), static_cast<std::streamsize>(text.size()));
    out.flush();
    if (!out) {
        if (error) *error = "failed writing manifest: " + path;
        return false;
    }
    return true;
}

bool read_manifest_file(const std::string& corpus_dir, Manifest* out, std::string* error) {
    namespace fs = std::filesystem;
    std::string path = (fs::path(corpus_dir) / "manifest.json").string();
    std::string text;
    if (!read_file_binary(path, &text, error)) return false;
    JsonValue value;
    std::string parse_error;
    size_t offset = 0;
    if (!JsonValue::parse(text, &value, &parse_error, &offset)) {
        if (error) {
            *error = "manifest JSON parse error at byte " + std::to_string(offset) + ": " +
                     parse_error;
        }
        return false;
    }
    if (!Manifest::from_json(value, out, error)) return false;
    return out->validate(error);
}

}  // namespace qwan::pipeline
