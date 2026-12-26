#include "corpus.hpp"

#include <algorithm>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <sstream>

namespace qwan::pipeline {

// ------------------------------- writer state -------------------------------

JsonValue CorpusWriterState::to_json() const {
    JsonValue root = JsonValue::object();
    root.set("schema", JsonValue("qwan.corpus.writer_state.v1"));
    root.set("shard_open", JsonValue(shard_open));
    root.set("current_shard_index", JsonValue(static_cast<int64_t>(current_shard_index)));
    root.set("shard_chunks", JsonValue::unsigned_int(shard_chunks));
    root.set("shard_tokens", JsonValue::unsigned_int(shard_tokens));
    root.set("shard_bytes", JsonValue::unsigned_int(shard_bytes));
    JsonValue docs = JsonValue::array();
    for (const std::string& id : shard_doc_ids) docs.push(JsonValue(id));
    root.set("shard_doc_ids", std::move(docs));
    root.set("shard_sha", JsonValue(sha256_state_to_hex(shard_sha)));
    JsonValue completed = JsonValue::array();
    for (const ShardInfo& s : completed_shards) completed.push(shard_info_to_json(s));
    root.set("completed_shards", std::move(completed));
    return root;
}

bool CorpusWriterState::from_json(const JsonValue& value, CorpusWriterState* out,
                                  std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    if (!out || !value.is_object()) return fail("writer state is not an object");
    CorpusWriterState s;
    s.shard_open = value.get_bool("shard_open", false);
    s.current_shard_index = static_cast<uint32_t>(value.get_uint("current_shard_index"));
    s.shard_chunks = value.get_uint("shard_chunks");
    s.shard_tokens = value.get_uint("shard_tokens");
    s.shard_bytes = value.get_uint("shard_bytes");
    if (const JsonValue* docs = value.get_array("shard_doc_ids")) {
        for (const JsonValue& id : docs->items()) s.shard_doc_ids.push_back(id.as_string_or());
    }
    if (!sha256_state_from_hex(value.get_string("shard_sha"), &s.shard_sha)) {
        return fail("invalid writer shard_sha");
    }
    if (const JsonValue* completed = value.get_array("completed_shards")) {
        for (const JsonValue& item : completed->items()) {
            ShardInfo info;
            std::string info_error;
            if (!shard_info_from_json(item, &info, &info_error)) return fail(info_error);
            s.completed_shards.push_back(std::move(info));
        }
    }
    if (s.shard_open && s.current_shard_index != s.completed_shards.size()) {
        return fail("writer state current_shard_index must equal completed shard count");
    }
    *out = std::move(s);
    return true;
}

// --------------------------------- writer -----------------------------------

CorpusWriter::CorpusWriter(std::string output_dir, ShardConfig config)
    : output_dir_(std::move(output_dir)), config_(config) {
    sha256_init(shard_sha_);
}

std::string CorpusWriter::partial_path(uint32_t index) const {
    return (std::filesystem::path(output_dir_) / (shard_relative_path(index) + ".partial"))
        .string();
}

std::string CorpusWriter::final_path(uint32_t index) const {
    return (std::filesystem::path(output_dir_) / shard_relative_path(index)).string();
}

std::string CorpusWriter::encode_record(const Chunk& chunk, const ShardConfig& config) {
    JsonValue obj = chunk_to_json(chunk, config.store_text, config.store_token_ids);
    return obj.dump(config.json_indent) + "\n";
}

uint64_t CorpusWriter::estimate_record_bytes(const Chunk& chunk, const ShardConfig& config) {
    return static_cast<uint64_t>(encode_record(chunk, config).size());
}

bool CorpusWriter::begin(std::string* error) {
    namespace fs = std::filesystem;
    abort();
    completed_.clear();
    shard_open_ = false;
    shard_chunks_ = 0;
    shard_tokens_ = 0;
    shard_bytes_ = 0;
    shard_doc_ids_.clear();
    sha256_init(shard_sha_);
    std::error_code ec;
    fs::create_directories(fs::path(output_dir_) / "shards", ec);
    if (ec) {
        if (error) *error = "cannot create corpus shards directory: " + ec.message();
        return false;
    }
    if (!config_.overwrite) {
        if (fs::exists(fs::path(output_dir_) / "manifest.json")) {
            if (error) {
                *error = "corpus manifest already exists (overwrite disabled): " + output_dir_;
            }
            return false;
        }
    }
    // Remove stale shards only when overwriting explicitly.
    if (config_.overwrite) {
        for (uint32_t i = 0;; ++i) {
            fs::path p = fs::path(output_dir_) / shard_relative_path(i);
            fs::path partial = fs::path(p.string() + ".partial");
            std::error_code rm_ec;
            bool removed = fs::remove(p, rm_ec);
            rm_ec.clear();
            bool removed_partial = fs::remove(partial, rm_ec);
            if (!removed && !removed_partial) break;
        }
        std::error_code rm_ec;
        fs::remove(fs::path(output_dir_) / "manifest.json", rm_ec);
    }
    return open_partial(0, error);
}

bool CorpusWriter::open_partial(uint32_t index, std::string* error) {
    namespace fs = std::filesystem;
    std::error_code ec;
    fs::create_directories(fs::path(output_dir_) / "shards", ec);
    if (ec) {
        if (error) *error = "cannot create shard directory: " + ec.message();
        return false;
    }
    std::string path = partial_path(index);
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        if (error) *error = "cannot open shard for writing: " + path;
        return false;
    }
    out_.close();
    out_.open(path, std::ios::binary | std::ios::app);
    if (!out_) {
        if (error) *error = "cannot reopen shard for writing: " + path;
        return false;
    }
    shard_open_ = true;
    current_shard_index_ = index;
    shard_chunks_ = 0;
    shard_tokens_ = 0;
    shard_bytes_ = 0;
    shard_doc_ids_.clear();
    sha256_init(shard_sha_);
    return true;
}

bool CorpusWriter::restore(const CorpusWriterState& state, std::string* error) {
    namespace fs = std::filesystem;
    abort();
    completed_ = state.completed_shards;
    shard_open_ = false;
    shard_chunks_ = 0;
    shard_tokens_ = 0;
    shard_bytes_ = 0;
    shard_doc_ids_.clear();
    sha256_init(shard_sha_);
    std::error_code ec;
    fs::create_directories(fs::path(output_dir_) / "shards", ec);
    if (ec) {
        if (error) *error = "cannot create shard directory: " + ec.message();
        return false;
    }
    if (!state.shard_open) {
        return true;
    }
    uint32_t index = state.current_shard_index;
    if (index != completed_.size()) {
        if (error) *error = "writer checkpoint shard index mismatch";
        return false;
    }
    std::string partial = partial_path(index);
    if (!fs::exists(partial)) {
        if (error) *error = "missing partial shard for resume: " + partial;
        return false;
    }
    std::error_code size_ec;
    uintmax_t actual = fs::file_size(partial, size_ec);
    if (size_ec) {
        if (error) *error = "cannot stat partial shard: " + size_ec.message();
        return false;
    }
    if (actual < state.shard_bytes) {
        if (error) *error = "partial shard is shorter than checkpoint byte size";
        return false;
    }
    if (actual > state.shard_bytes) {
        fs::resize_file(partial, state.shard_bytes, ec);
        if (ec) {
            if (error) *error = "cannot truncate partial shard: " + ec.message();
            return false;
        }
    }
    out_.close();
    out_.open(partial, std::ios::binary | std::ios::app);
    if (!out_) {
        if (error) *error = "cannot reopen partial shard for resume: " + partial;
        return false;
    }
    shard_open_ = true;
    current_shard_index_ = index;
    shard_chunks_ = state.shard_chunks;
    shard_tokens_ = state.shard_tokens;
    shard_bytes_ = state.shard_bytes;
    shard_doc_ids_.clear();
    for (const std::string& id : state.shard_doc_ids) shard_doc_ids_.insert(id);
    shard_sha_ = state.shard_sha;
    return true;
}

bool CorpusWriter::close_current_shard(std::string* error) {
    if (!shard_open_) return true;
    if (out_.is_open()) {
        out_.flush();
        if (!out_) {
            if (error) *error = "failed flushing shard before close";
            return false;
        }
        out_.close();
    }
    uint8_t digest[32];
    sha256_final(shard_sha_, digest);
    ShardInfo info;
    info.index = current_shard_index_;
    info.path = shard_relative_path(current_shard_index_);
    info.byte_size = shard_bytes_;
    info.sha256 = hex_bytes(digest, 32);
    info.chunks = shard_chunks_;
    info.tokens = shard_tokens_;
    info.documents = shard_doc_ids_.size();
    std::string partial = partial_path(current_shard_index_);
    std::string final_path_str = final_path(current_shard_index_);
    if (std::rename(partial.c_str(), final_path_str.c_str()) != 0) {
        int err = errno;
        if (error) {
            *error = "cannot finalize shard " + final_path_str + ": " + std::strerror(err);
        }
        return false;
    }
    completed_.push_back(std::move(info));
    shard_open_ = false;
    shard_chunks_ = 0;
    shard_tokens_ = 0;
    shard_bytes_ = 0;
    shard_doc_ids_.clear();
    sha256_init(shard_sha_);
    return true;
}

bool CorpusWriter::append(const Chunk& chunk, std::string* error) {
    std::string record = encode_record(chunk, config_);
    if (!shard_open_) {
        if (!open_partial(static_cast<uint32_t>(completed_.size()), error)) return false;
    } else if (shard_chunks_ > 0 &&
               (shard_chunks_ >= config_.max_chunks_per_shard ||
                shard_bytes_ + record.size() > config_.max_bytes_per_shard)) {
        if (!close_current_shard(error)) return false;
        if (!open_partial(static_cast<uint32_t>(completed_.size()), error)) return false;
    }
    out_.write(record.data(), static_cast<std::streamsize>(record.size()));
    out_.flush();
    if (!out_) {
        if (error) *error = "failed writing shard record";
        return false;
    }
    sha256_update(shard_sha_, record);
    shard_bytes_ += record.size();
    ++shard_chunks_;
    shard_tokens_ += chunk.token_count;
    if (!chunk.doc_id.empty()) shard_doc_ids_.insert(chunk.doc_id);
    return true;
}

bool CorpusWriter::flush(std::string* error) {
    if (out_.is_open()) {
        out_.flush();
        if (!out_) {
            if (error) *error = "failed flushing shard";
            return false;
        }
    }
    return true;
}

CorpusWriterState CorpusWriter::state() const {
    CorpusWriterState s;
    s.shard_open = shard_open_;
    s.current_shard_index = current_shard_index_;
    s.shard_chunks = shard_chunks_;
    s.shard_tokens = shard_tokens_;
    s.shard_bytes = shard_bytes_;
    s.shard_doc_ids.assign(shard_doc_ids_.begin(), shard_doc_ids_.end());
    s.shard_sha = shard_sha_;
    s.completed_shards = completed_;
    return s;
}

bool CorpusWriter::finalize(Manifest& manifest, std::string* error) {
    if (!close_current_shard(error)) return false;
    out_.close();
    manifest.shards = completed_;
    manifest.shard_config = config_;
    manifest.schema = kCorpusManifestSchema;
    manifest.format_version = 1;
    uint64_t chunks = 0, tokens = 0, bytes = 0;
    for (const ShardInfo& s : completed_) {
        chunks += s.chunks;
        tokens += s.tokens;
        bytes += s.byte_size;
    }
    manifest.chunk_count = chunks;
    manifest.token_count = tokens;
    manifest.total_bytes = bytes;
    manifest.stats.shards_written = completed_.size();
    manifest.stats.bytes_written = bytes;
    manifest.stats.chunks_kept = chunks;
    manifest.stats.tokens_kept = tokens;
    manifest.corpus_id = compute_corpus_id(manifest);
    if (!manifest.validate(error)) return false;
    return write_manifest_file(output_dir_, manifest, true, error);
}

void CorpusWriter::abort() {
    if (out_.is_open()) out_.close();
}

// --------------------------------- reader -----------------------------------

bool CorpusReader::open(const std::string& corpus_dir, bool verify_checksums,
                        std::string* error) {
    dir_ = corpus_dir;
    if (!read_manifest_file(corpus_dir, &manifest_, error)) return false;
    if (verify_checksums) return verify(error);
    return true;
}

bool CorpusReader::for_each_chunk(const std::function<bool(const Chunk&)>& callback,
                                  std::string* error) const {
    namespace fs = std::filesystem;
    for (const ShardInfo& shard : manifest_.shards) {
        std::string path = (fs::path(dir_) / shard.path).string();
        std::ifstream in(path, std::ios::binary);
        if (!in) {
            if (error) *error = "cannot open shard for reading: " + path;
            return false;
        }
        std::string line;
        uint64_t line_no = 0;
        while (std::getline(in, line)) {
            ++line_no;
            if (!line.empty() && line.back() == '\r') line.pop_back();
            if (line.empty()) continue;
            JsonValue value;
            std::string parse_error;
            size_t offset = 0;
            if (!JsonValue::parse(line, &value, &parse_error, &offset)) {
                if (error) {
                    *error = "chunk JSON parse error in " + shard.path + " line " +
                             std::to_string(line_no) + ": " + parse_error;
                }
                return false;
            }
            Chunk chunk;
            std::string chunk_error;
            if (!chunk_from_json(value, &chunk, &chunk_error)) {
                if (error) {
                    *error = shard.path + " line " + std::to_string(line_no) + ": " + chunk_error;
                }
                return false;
            }
            if (!callback(chunk)) {
                if (error && error->empty()) *error = "chunk iteration stopped by callback";
                return false;
            }
        }
        if (in.bad()) {
            if (error) *error = "I/O error reading shard: " + path;
            return false;
        }
    }
    return true;
}

bool CorpusReader::verify(std::string* error) const {
    namespace fs = std::filesystem;
    if (!manifest_.validate(error)) return false;
    for (const ShardInfo& shard : manifest_.shards) {
        std::string path = (fs::path(dir_) / shard.path).string();
        std::string data;
        if (!read_file_binary(path, &data, error)) return false;
        if (data.size() != shard.byte_size) {
            if (error) {
                *error = "shard size mismatch for " + shard.path + ": expected " +
                         std::to_string(shard.byte_size) + " got " + std::to_string(data.size());
            }
            return false;
        }
        std::string actual_sha = sha256_hex(data);
        if (actual_sha != shard.sha256) {
            if (error) *error = "shard sha256 mismatch for " + shard.path;
            return false;
        }
        size_t start = 0;
        uint64_t chunks = 0;
        uint64_t tokens = 0;
        uint64_t line_no = 0;
        while (start < data.size()) {
            size_t nl = data.find('\n', start);
            size_t end = (nl == std::string::npos) ? data.size() : nl;
            std::string line = data.substr(start, end - start);
            start = (nl == std::string::npos) ? data.size() : nl + 1;
            ++line_no;
            if (!line.empty() && line.back() == '\r') line.pop_back();
            if (line.empty()) continue;
            JsonValue value;
            std::string parse_error;
            size_t offset = 0;
            if (!JsonValue::parse(line, &value, &parse_error, &offset)) {
                if (error) {
                    *error = "chunk JSON parse error in " + shard.path + " line " +
                             std::to_string(line_no) + ": " + parse_error;
                }
                return false;
            }
            if (value.get_string("schema") != kCorpusChunkSchema) {
                if (error) {
                    *error = "unexpected chunk schema in " + shard.path + " line " +
                             std::to_string(line_no);
                }
                return false;
            }
            Chunk chunk;
            if (!chunk_from_json(value, &chunk, error)) return false;
            if (value.find("text")) {
                std::string expected = sha256_hex(chunk.text);
                if (!chunk.hash.empty() && chunk.hash != expected) {
                    if (error) {
                        *error = "chunk hash mismatch for " + chunk.id + " in " + shard.path;
                    }
                    return false;
                }
            }
            ++chunks;
            tokens += chunk.token_count;
        }
        if (chunks != shard.chunks) {
            if (error) {
                *error = "shard chunk count mismatch for " + shard.path + ": expected " +
                         std::to_string(shard.chunks) + " got " + std::to_string(chunks);
            }
            return false;
        }
        if (tokens != shard.tokens) {
            if (error) {
                *error = "shard token count mismatch for " + shard.path;
            }
            return false;
        }
    }
    return true;
}

// ------------------------------ inspection ----------------------------------

CorpusInspection inspect_corpus(const std::string& corpus_dir, bool verify_checksums) {
    namespace fs = std::filesystem;
    CorpusInspection report;
    report.corpus_dir = corpus_dir;
    std::string error;
    if (!read_manifest_file(corpus_dir, &report.manifest, &error)) {
        Diagnostic d;
        d.severity = Severity::Error;
        d.stage = Stage::Corpus;
        d.code = "manifest_invalid";
        d.message = error;
        d.path = (fs::path(corpus_dir) / "manifest.json").string();
        report.issues.push_back(d);
        report.valid = false;
        return report;
    }
    report.manifest_ok = true;
    for (const ShardInfo& shard : report.manifest.shards) {
        ++report.shards_checked;
        std::string path = (fs::path(corpus_dir) / shard.path).string();
        std::error_code ec;
        if (!fs::exists(path, ec)) {
            Diagnostic d;
            d.severity = Severity::Error;
            d.stage = Stage::Corpus;
            d.code = "shard_missing";
            d.message = "shard missing: " + shard.path;
            d.path = path;
            report.issues.push_back(d);
            continue;
        }
        std::string data;
        if (!read_file_binary(path, &data, &error)) {
            Diagnostic d;
            d.severity = Severity::Error;
            d.stage = Stage::Corpus;
            d.code = "shard_unreadable";
            d.message = error;
            d.path = path;
            report.issues.push_back(d);
            continue;
        }
        report.bytes_checked += data.size();
        if (data.size() != shard.byte_size) {
            Diagnostic d;
            d.severity = Severity::Error;
            d.stage = Stage::Corpus;
            d.code = "shard_size_mismatch";
            d.message = "expected " + std::to_string(shard.byte_size) + " bytes, got " +
                        std::to_string(data.size());
            d.path = path;
            report.issues.push_back(d);
        }
        if (verify_checksums) {
            std::string sha = sha256_hex(data);
            if (sha != shard.sha256) {
                Diagnostic d;
                d.severity = Severity::Error;
                d.stage = Stage::Corpus;
                d.code = "shard_checksum_mismatch";
                d.message = "expected sha256 " + shard.sha256 + ", got " + sha;
                d.path = path;
                report.issues.push_back(d);
            }
        }
        uint64_t chunks = 0;
        uint64_t tokens = 0;
        uint64_t line_no = 0;
        size_t start = 0;
        while (start < data.size()) {
            size_t nl = data.find('\n', start);
            size_t end = (nl == std::string::npos) ? data.size() : nl;
            std::string line = data.substr(start, end - start);
            start = (nl == std::string::npos) ? data.size() : nl + 1;
            ++line_no;
            if (!line.empty() && line.back() == '\r') line.pop_back();
            if (line.empty()) continue;
            JsonValue value;
            std::string parse_error;
            size_t offset = 0;
            if (!JsonValue::parse(line, &value, &parse_error, &offset)) {
                Diagnostic d;
                d.severity = Severity::Error;
                d.stage = Stage::Corpus;
                d.code = "chunk_json_invalid";
                d.message = "line " + std::to_string(line_no) + ": " + parse_error;
                d.path = path;
                d.offset = start;
                report.issues.push_back(d);
                break;
            }
            if (value.get_string("schema") != kCorpusChunkSchema) {
                Diagnostic d;
                d.severity = Severity::Error;
                d.stage = Stage::Corpus;
                d.code = "chunk_schema_mismatch";
                d.message = "unexpected chunk schema on line " + std::to_string(line_no);
                d.path = path;
                report.issues.push_back(d);
            }
            Chunk chunk;
            std::string chunk_error;
            if (!chunk_from_json(value, &chunk, &chunk_error)) {
                Diagnostic d;
                d.severity = Severity::Error;
                d.stage = Stage::Corpus;
                d.code = "chunk_invalid";
                d.message = "line " + std::to_string(line_no) + ": " + chunk_error;
                d.path = path;
                report.issues.push_back(d);
                continue;
            }
            if (value.find("text") && !chunk.hash.empty()) {
                std::string expected = sha256_hex(chunk.text);
                if (expected != chunk.hash) {
                    Diagnostic d;
                    d.severity = Severity::Error;
                    d.stage = Stage::Corpus;
                    d.code = "chunk_hash_mismatch";
                    d.message = "chunk " + chunk.id + " hash mismatch";
                    d.path = path;
                    report.issues.push_back(d);
                }
            }
            ++chunks;
            tokens += chunk.token_count;
            ++report.chunks_checked;
        }
        report.tokens_checked += tokens;
        if (chunks != shard.chunks) {
            Diagnostic d;
            d.severity = Severity::Error;
            d.stage = Stage::Corpus;
            d.code = "shard_chunk_count_mismatch";
            d.message = "manifest=" + std::to_string(shard.chunks) +
                        " actual=" + std::to_string(chunks);
            d.path = path;
            report.issues.push_back(d);
        }
        if (tokens != shard.tokens) {
            Diagnostic d;
            d.severity = Severity::Error;
            d.stage = Stage::Corpus;
            d.code = "shard_token_count_mismatch";
            d.message = "manifest=" + std::to_string(shard.tokens) +
                        " actual=" + std::to_string(tokens);
            d.path = path;
            report.issues.push_back(d);
        }
    }
    if (!report.manifest.complete) {
        Diagnostic d;
        d.severity = Severity::Warning;
        d.stage = Stage::Corpus;
        d.code = "manifest_incomplete";
        d.message = "manifest marks corpus as incomplete (budget stop or interrupted run)";
        d.path = (fs::path(corpus_dir) / "manifest.json").string();
        report.issues.push_back(d);
    }
    report.valid = true;
    for (const Diagnostic& d : report.issues) {
        if (d.severity == Severity::Error) {
            report.valid = false;
            break;
        }
    }
    return report;
}

JsonValue inspection_to_json(const CorpusInspection& report) {
    JsonValue root = JsonValue::object();
    root.set("schema", JsonValue(kInspectionSchema));
    root.set("corpus_dir", JsonValue(report.corpus_dir));
    root.set("valid", JsonValue(report.valid));
    root.set("manifest_ok", JsonValue(report.manifest_ok));
    root.set("shards_checked", JsonValue::unsigned_int(report.shards_checked));
    root.set("chunks_checked", JsonValue::unsigned_int(report.chunks_checked));
    root.set("tokens_checked", JsonValue::unsigned_int(report.tokens_checked));
    root.set("bytes_checked", JsonValue::unsigned_int(report.bytes_checked));
    if (report.manifest_ok) root.set("manifest", report.manifest.to_json());
    JsonValue issues = JsonValue::array();
    for (const Diagnostic& d : report.issues) {
        JsonValue obj = JsonValue::object();
        obj.set("severity", JsonValue(severity_name(d.severity)));
        obj.set("stage", JsonValue(stage_name(d.stage)));
        obj.set("code", JsonValue(d.code));
        obj.set("message", JsonValue(d.message));
        obj.set("path", JsonValue(d.path));
        obj.set("offset", JsonValue::unsigned_int(d.offset));
        issues.push(std::move(obj));
    }
    root.set("issues", std::move(issues));
    return root;
}

std::string render_inspection_text(const CorpusInspection& report) {
    std::ostringstream ss;
    ss << "Corpus inspection: " << report.corpus_dir << "\n";
    ss << "  status: " << (report.valid ? "VALID" : "INVALID") << "\n";
    if (report.manifest_ok) {
        const Manifest& m = report.manifest;
        ss << "  corpus_id: " << m.corpus_id << "\n";
        ss << "  complete: " << (m.complete ? "true" : "false")
           << "  budget_truncated: " << (m.truncated_by_budget ? "true" : "false") << "\n";
        ss << "  tokenizer: " << m.tokenizer_name << " (vocab " << m.vocab_size << ")\n";
        ss << "  documents: " << m.document_count << "  chunks: " << m.chunk_count
           << "  tokens: " << m.token_count << "  bytes: " << m.total_bytes << "\n";
        ss << "  shards: " << m.shards.size() << "\n";
        ss << "  stats: parsed=" << m.stats.documents_parsed
           << " clean=" << m.stats.documents_cleaned
           << " dup_docs=" << m.stats.documents_duplicate
           << " emitted=" << m.stats.chunks_emitted
           << " dup_chunks=" << m.stats.chunks_duplicate
           << " quality_rejected=" << m.stats.chunks_quality_rejected
           << " kept=" << m.stats.chunks_kept << "\n";
    }
    ss << "  checked: shards=" << report.shards_checked
       << " chunks=" << report.chunks_checked << " tokens=" << report.tokens_checked
       << " bytes=" << report.bytes_checked << "\n";
    if (!report.issues.empty()) {
        ss << "  issues (" << report.issues.size() << "):\n";
        for (const Diagnostic& d : report.issues) {
            ss << "    [" << severity_name(d.severity) << "] " << d.code << ": " << d.message;
            if (!d.path.empty()) ss << " (" << d.path << ")";
            ss << "\n";
        }
    }
    return ss.str();
}

bool verify_corpus(const std::string& corpus_dir, std::string* error) {
    CorpusReader reader;
    if (!reader.open(corpus_dir, true, error)) return false;
    return true;
}

// --------------------------------- export -----------------------------------

static bool rename_temp_or_fail(const std::string& tmp, const std::string& output_path,
                                std::string* error) {
    if (std::rename(tmp.c_str(), output_path.c_str()) != 0) {
        int err = errno;
        std::remove(tmp.c_str());
        if (error) *error = "cannot replace export output " + output_path + ": " + std::strerror(err);
        return false;
    }
    return true;
}

bool export_corpus_jsonl(const std::string& corpus_dir, const std::string& output_path,
                         bool include_text, bool include_token_ids, std::string* error) {
    CorpusReader reader;
    if (!reader.open(corpus_dir, false, error)) return false;
    std::string tmp = output_path + ".tmp";
    std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
    if (!out) {
        if (error) *error = "cannot open export output: " + tmp;
        return false;
    }
    bool ok = true;
    std::string err;
    ok = reader.for_each_chunk(
        [&](const Chunk& chunk) {
            JsonValue obj = chunk_to_json(chunk, include_text, include_token_ids);
            std::string line = obj.dump(0);
            line.push_back('\n');
            out.write(line.data(), static_cast<std::streamsize>(line.size()));
            if (!out) {
                err = "failed writing export output";
                return false;
            }
            return true;
        },
        &err);
    out.flush();
    if (ok && !out) {
        ok = false;
        err = "failed flushing export output";
    }
    out.close();
    if (!ok) {
        std::remove(tmp.c_str());
        if (error) *error = err;
        return false;
    }
    return rename_temp_or_fail(tmp, output_path, error);
}

bool export_corpus_text(const std::string& corpus_dir, const std::string& output_path,
                        std::string* error) {
    CorpusReader reader;
    if (!reader.open(corpus_dir, false, error)) return false;
    std::string tmp = output_path + ".tmp";
    std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
    if (!out) {
        if (error) *error = "cannot open export output: " + tmp;
        return false;
    }
    bool ok = true;
    std::string err;
    ok = reader.for_each_chunk(
        [&](const Chunk& chunk) {
            out << "[" << chunk.id << "]\n";
            if (!chunk.title.empty()) out << "# " << chunk.title << "\n";
            out << chunk.text << "\n\n";
            if (!out) {
                err = "failed writing export output";
                return false;
            }
            return true;
        },
        &err);
    out.flush();
    if (ok && !out) {
        ok = false;
        err = "failed flushing export output";
    }
    out.close();
    if (!ok) {
        std::remove(tmp.c_str());
        if (error) *error = err;
        return false;
    }
    return rename_temp_or_fail(tmp, output_path, error);
}

}  // namespace qwan::pipeline
