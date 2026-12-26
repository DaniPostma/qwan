#include "pipeline.hpp"

#include <algorithm>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <memory>
#include <set>
#include <sstream>
#include <utility>
#include <vector>

namespace qwan::pipeline {

namespace {

namespace fs = std::filesystem;

std::string extension_lower(const std::string& path) {
    return lower_ascii(fs::path(path).extension().string());
}

bool is_jsonl_extension(const std::string& ext) {
    return ext == ".jsonl" || ext == ".ndjson";
}

bool looks_like_json(const std::string& data) {
    for (char c : data) {
        if (c == ' ' || c == '\t' || c == '\r' || c == '\n') continue;
        return c == '{' || c == '[';
    }
    return false;
}

bool path_within(const fs::path& p, const fs::path& dir) {
    if (dir.empty()) return false;
    std::error_code ec1;
    std::error_code ec2;
    fs::path cp = fs::weakly_canonical(p, ec1);
    fs::path cd = fs::weakly_canonical(dir, ec2);
    if (ec1 || ec2) return false;
    auto pit = cp.begin();
    for (auto cit = cd.begin(); cit != cd.end(); ++cit, ++pit) {
        if (pit == cp.end() || *pit != *cit) return false;
    }
    return true;
}

std::string source_fingerprint_for(const std::vector<std::string>& files) {
    std::string payload = "qwan.pipeline.sources.v1\n";
    for (const std::string& path : files) {
        std::error_code ec;
        uintmax_t size = fs::file_size(path, ec);
        if (ec) size = 0;
        payload += path;
        payload.push_back('\t');
        payload += std::to_string(static_cast<uint64_t>(size));
        payload.push_back('\n');
    }
    return sha256_hex(payload);
}

uint64_t completed_bytes(const CorpusWriter& writer) {
    uint64_t total = writer.current_shard_bytes();
    for (const ShardInfo& info : writer.completed_shards()) total += info.byte_size;
    return total;
}

}  // namespace

// ----------------------------- source discovery -----------------------------

std::vector<std::string> discover_pipeline_sources(
    const std::vector<std::string>& inputs, bool recursive, bool follow_symlinks,
    const std::vector<std::string>& extensions, const std::string& exclude_dir,
    bool* ok, std::string* error) {
    if (ok) *ok = true;
    std::set<std::string> found;
    std::vector<std::string> ext_filter;
    ext_filter.reserve(extensions.size());
    for (const std::string& e : extensions) {
        std::string norm = lower_ascii(e);
        if (!norm.empty() && norm[0] != '.') norm.insert(norm.begin(), '.');
        ext_filter.push_back(norm);
    }
    auto extension_allowed = [&](const std::string& path) {
        if (ext_filter.empty()) return true;
        std::string ext = extension_lower(path);
        return std::find(ext_filter.begin(), ext_filter.end(), ext) != ext_filter.end();
    };
    fs::path exclude_path(exclude_dir);

    for (const std::string& input : inputs) {
        std::error_code ec;
        fs::file_status st = fs::status(input, ec);
        if (ec || !fs::exists(st)) {
            if (error) *error = "input path does not exist: " + input;
            if (ok) *ok = false;
            return {};
        }
        if (fs::is_regular_file(st)) {
            if (extension_allowed(input)) found.insert(fs::path(input).string());
            continue;
        }
        if (!fs::is_directory(st)) {
            if (error) *error = "input is not a regular file or directory: " + input;
            if (ok) *ok = false;
            return {};
        }
        try {
            fs::directory_options opts = fs::directory_options::skip_permission_denied;
            if (follow_symlinks) opts |= fs::directory_options::follow_directory_symlink;
            if (recursive) {
                for (fs::recursive_directory_iterator it(input, opts), end; it != end; ++it) {
                    if (!follow_symlinks) {
                        std::error_code sec;
                        fs::file_status ls = it->symlink_status(sec);
                        if (!sec && fs::is_symlink(ls)) {
                            if (it->is_directory(sec)) it.disable_recursion_pending();
                            continue;
                        }
                    }
                    std::error_code sec;
                    fs::file_status es = it->status(sec);
                    if (sec || !fs::is_regular_file(es)) continue;
                    std::string path = it->path().string();
                    if (!exclude_dir.empty() && path_within(it->path(), exclude_path)) continue;
                    if (!extension_allowed(path)) continue;
                    found.insert(path);
                }
            } else {
                for (fs::directory_iterator it(input, opts), end; it != end; ++it) {
                    if (!follow_symlinks) {
                        std::error_code sec;
                        fs::file_status ls = it->symlink_status(sec);
                        if (!sec && fs::is_symlink(ls)) continue;
                    }
                    std::error_code sec;
                    fs::file_status es = it->status(sec);
                    if (sec || !fs::is_regular_file(es)) continue;
                    std::string path = it->path().string();
                    if (!exclude_dir.empty() && path_within(it->path(), exclude_path)) continue;
                    if (!extension_allowed(path)) continue;
                    found.insert(path);
                }
            }
        } catch (const fs::filesystem_error& e) {
            if (error) *error = std::string("directory discovery failed: ") + e.what();
            if (ok) *ok = false;
            return {};
        }
    }
    return std::vector<std::string>(found.begin(), found.end());
}

// --------------------------------- report -----------------------------------

JsonValue PipelineReport::to_json() const {
    JsonValue root = JsonValue::object();
    root.set("schema", JsonValue("qwan.pipeline.report.v1"));
    root.set("ok", JsonValue(ok));
    root.set("resumed", JsonValue(resumed));
    root.set("already_finished", JsonValue(already_finished));
    root.set("complete", JsonValue(complete));
    root.set("truncated_by_budget", JsonValue(truncated_by_budget));
    root.set("files_discovered", JsonValue::unsigned_int(files_discovered));
    root.set("source_index", JsonValue::unsigned_int(source_index));
    root.set("byte_offset", JsonValue::unsigned_int(byte_offset));
    root.set("record_index", JsonValue::unsigned_int(record_index));
    root.set("stats", stats_to_json(stats));
    JsonValue budget_obj = JsonValue::object();
    budget_obj.set("limits", budget_config_to_json(budget.limits));
    budget_obj.set("documents", JsonValue::unsigned_int(budget.documents));
    budget_obj.set("chunks", JsonValue::unsigned_int(budget.chunks));
    budget_obj.set("tokens", JsonValue::unsigned_int(budget.tokens));
    budget_obj.set("input_bytes", JsonValue::unsigned_int(budget.input_bytes));
    budget_obj.set("output_bytes", JsonValue::unsigned_int(budget.output_bytes));
    budget_obj.set("exhausted", JsonValue(budget.exhausted));
    root.set("budget", std::move(budget_obj));
    if (!manifest.corpus_id.empty() || !manifest.schema.empty()) {
        root.set("manifest", manifest.to_json());
    }
    JsonValue diags = JsonValue::array();
    for (const Diagnostic& d : diagnostics) {
        JsonValue obj = JsonValue::object();
        obj.set("severity", JsonValue(severity_name(d.severity)));
        obj.set("stage", JsonValue(stage_name(d.stage)));
        obj.set("code", JsonValue(d.code));
        obj.set("message", JsonValue(d.message));
        obj.set("path", JsonValue(d.path));
        obj.set("offset", JsonValue::unsigned_int(d.offset));
        obj.set("record", JsonValue::unsigned_int(d.record));
        diags.push(std::move(obj));
    }
    root.set("diagnostics", std::move(diags));
    root.set("handoff_written", JsonValue(handoff_written));
    root.set("handoff_dir", JsonValue(handoff_dir));
    root.set("error", JsonValue(error));
    return root;
}

std::string PipelineReport::render_text() const {
    std::ostringstream ss;
    ss << "Pipeline report: " << (ok ? "OK" : "FAILED") << "\n";
    if (resumed) ss << "  resumed: true\n";
    if (already_finished) ss << "  already_finished: true\n";
    ss << "  complete: " << (complete ? "true" : "false")
       << "  truncated_by_budget: " << (truncated_by_budget ? "true" : "false") << "\n";
    ss << "  files: discovered=" << files_discovered
       << " processed=" << stats.files_processed << " bytes_read=" << stats.bytes_read
       << "\n";
    ss << "  documents: parsed=" << stats.documents_parsed
       << " cleaned=" << stats.documents_cleaned
       << " dup=" << stats.documents_duplicate
       << " uncleanable=" << stats.documents_uncleanable
       << " kept=" << stats.documents_kept << "\n";
    ss << "  chunks: emitted=" << stats.chunks_emitted
       << " duplicate=" << stats.chunks_duplicate
       << " quality_rejected=" << stats.chunks_quality_rejected
       << " kept=" << stats.chunks_kept << "\n";
    ss << "  tokens: in=" << stats.tokens_in << " kept=" << stats.tokens_kept
       << "  shards=" << stats.shards_written << " bytes_written=" << stats.bytes_written
       << "\n";
    ss << "  cursor: source_index=" << source_index << " byte_offset=" << byte_offset
       << " record_index=" << record_index << "\n";
    if (!manifest.corpus_id.empty()) {
        ss << "  corpus_id: " << manifest.corpus_id << "\n";
    }
    if (handoff_written) ss << "  handoff: " << handoff_dir << "\n";
    if (!error.empty()) ss << "  error: " << error << "\n";
    if (!diagnostics.empty()) {
        ss << "  diagnostics (" << diagnostics.size() << "):\n";
        for (const Diagnostic& d : diagnostics) {
            ss << "    [" << severity_name(d.severity) << "] " << stage_name(d.stage) << "/"
               << d.code << ": " << d.message;
            if (!d.path.empty()) ss << " (" << d.path << ")";
            if (d.offset != 0) ss << " @byte " << d.offset;
            ss << "\n";
        }
    }
    return ss.str();
}

// ------------------------------ pipeline runner -----------------------------

CorpusPipeline::CorpusPipeline(PipelineOptions options, PipelineHooks hooks)
    : options_(std::move(options)), hooks_(std::move(hooks)) {}

PipelineReport CorpusPipeline::run() {
    PipelineReport report;
    const PipelineSettings& settings = options_.settings;

    auto add_diag = [&](Severity severity, Stage stage, const std::string& code,
                        const std::string& message, const std::string& path = "",
                        uint64_t offset = 0, uint64_t record = 0) {
        Diagnostic d;
        d.severity = severity;
        d.stage = stage;
        d.code = code;
        d.message = message;
        d.path = path;
        d.offset = offset;
        d.record = record;
        report.diagnostics.push_back(d);
        if (hooks_.on_diagnostic) {
            try {
                hooks_.on_diagnostic(d);
            } catch (...) {
            }
        }
    };
    auto notify_stage = [&](Stage stage, const std::string& path) {
        if (hooks_.on_stage) {
            try {
                hooks_.on_stage(stage, path);
            } catch (...) {
            }
        }
    };
    auto notify_document = [&](const Document& doc) {
        if (hooks_.on_document) {
            try {
                hooks_.on_document(doc);
            } catch (...) {
            }
        }
    };
    auto notify_chunk = [&](const Chunk& chunk) {
        if (hooks_.on_chunk) {
            try {
                hooks_.on_chunk(chunk);
            } catch (...) {
            }
        }
    };
    auto notify_progress = [&]() {
        if (hooks_.on_progress) {
            try {
                hooks_.on_progress(report.stats);
            } catch (...) {
            }
        }
    };
    auto notify_budget = [&]() {
        BudgetSnapshot snap = report.budget;
        if (hooks_.on_budget) {
            try {
                hooks_.on_budget(snap);
            } catch (...) {
            }
        }
    };

    auto fail = [&](const std::string& code, const std::string& message, Stage stage,
                    const std::string& path) {
        if (report.error.empty()) report.error = message;
        add_diag(Severity::Error, stage, code, message, path);
        report.ok = false;
        return report;
    };

    if (!settings.validate(&report.error)) {
        return fail("settings_invalid", report.error, Stage::Corpus, "");
    }
    if (options_.inputs.empty()) {
        return fail("no_inputs", "pipeline requires at least one input path", Stage::Crawl, "");
    }
    if (options_.output_dir.empty()) {
        return fail("no_output_dir", "pipeline requires an output directory", Stage::Corpus, "");
    }

    bool discovered_ok = true;
    std::string discover_error;
    std::vector<std::string> sources = discover_pipeline_sources(
        options_.inputs, options_.recursive, options_.follow_symlinks, options_.extensions,
        options_.output_dir, &discovered_ok, &discover_error);
    if (!discovered_ok) {
        return fail("discovery_failed", discover_error, Stage::Crawl);
    }
    report.files_discovered = static_cast<uint64_t>(sources.size());
    notify_stage(Stage::Crawl, options_.output_dir);

    // Resolve tokenizer feed (owned byte fallback or caller-provided hook).
    std::unique_ptr<TokenizerFeed> owned_tokenizer;
    const TokenizerFeed* tokenizer = options_.tokenizer;
    if (!tokenizer && options_.tokenizer_holder) tokenizer = options_.tokenizer_holder.get();
    if (!tokenizer) {
        std::string tname = lower_ascii(settings.tokenizer_name);
        if (tname == "byte" || tname == "raw") {
            ByteTokenizerFeed::Config bc;
            bc.add_bos = settings.add_bos;
            bc.add_eos = settings.add_eos;
            bc.bos_id = settings.bos_token_id >= 0 ? static_cast<int32_t>(settings.bos_token_id) : 0;
            bc.eos_id = settings.eos_token_id >= 0 ? static_cast<int32_t>(settings.eos_token_id) : 0;
            owned_tokenizer = make_byte_tokenizer_feed(bc);
            tokenizer = owned_tokenizer.get();
        } else {
            return fail("tokenizer_required",
                        "settings tokenizer '" + settings.tokenizer_name +
                            "' requires a TokenizerFeed hook",
                        Stage::Chunk);
        }
    }
    if (!tokenizer) return fail("tokenizer_required", "no tokenizer feed available", Stage::Chunk);

    const std::string config_fp = settings.fingerprint();
    const std::string source_fp = source_fingerprint_for(sources);
    const std::string ckpt_path = checkpoint_path(options_.output_dir);

    bool has_checkpoint = checkpoint_exists(options_.output_dir);
    bool resuming = false;
    bool fresh_overwrite = settings.shard.overwrite;
    CheckpointState loaded;
    if (has_checkpoint && settings.resume && !fresh_overwrite) {
        std::string load_error;
        if (!load_checkpoint(options_.output_dir, &loaded, &load_error)) {
            return fail("checkpoint_invalid", load_error, Stage::Corpus, ckpt_path);
        }
        if (loaded.config_fingerprint != config_fp) {
            return fail("checkpoint_config_mismatch",
                        "checkpoint settings differ from current pipeline settings; "
                        "use matching settings or enable shard overwrite for a fresh run",
                        Stage::Corpus, ckpt_path);
        }
        if (loaded.source_fingerprint != source_fp) {
            return fail("checkpoint_source_mismatch",
                        "checkpoint input set differs from current discovered inputs",
                        Stage::Corpus, ckpt_path);
        }
        resuming = true;
    } else if (has_checkpoint && !settings.resume && !fresh_overwrite) {
        return fail("checkpoint_exists",
                    "checkpoint exists but resume is disabled; enable resume or overwrite",
                    Stage::Corpus, ckpt_path);
    }

    if (resuming && loaded.finished) {
        Manifest manifest;
        std::string m_error;
        if (!read_manifest_file(options_.output_dir, &manifest, &m_error)) {
            return fail("manifest_invalid", m_error, Stage::Corpus,
                        (fs::path(options_.output_dir) / "manifest.json").string());
        }
        report.ok = true;
        report.resumed = true;
        report.already_finished = true;
        report.complete = manifest.complete;
        report.truncated_by_budget = manifest.truncated_by_budget;
        report.manifest = manifest;
        report.stats = manifest.stats;
        report.budget = loaded.budget;
        report.source_index = loaded.source_index;
        report.byte_offset = loaded.byte_offset;
        report.record_index = loaded.record_index;
        if (settings.verify_shards) {
            std::string verify_error;
            if (!verify_corpus(options_.output_dir, &verify_error)) {
                return fail("verification_failed", verify_error, Stage::Corpus,
                            options_.output_dir);
            }
        }
        add_diag(Severity::Info, Stage::Complete, "already_finished",
                 "checkpoint marks this run as finished; returning existing manifest",
                 ckpt_path);

        bool want_handoff = options_.build_handoff || !options_.handoff_dir.empty();
        if (want_handoff) {
            std::string hdir = options_.handoff_dir.empty()
                                   ? (fs::path(options_.output_dir) / "handoff").string()
                                   : options_.handoff_dir;
            HandoffSplit split;
            std::string h_error;
            if (!build_train_handoff(options_.output_dir, *tokenizer, settings.handoff, &split,
                                     &h_error) ||
                !write_train_handoff(hdir, split, settings.handoff, tokenizer->name(),
                                     tokenizer->vocab_size(), manifest.corpus_id, &h_error)) {
                return fail("handoff_failed", h_error, Stage::Complete, hdir);
            }
            report.handoff_written = true;
            report.handoff_dir = hdir;
        }
        return report;
    }

    PipelineStats stats;
    BudgetTracker tracker;
    tracker.set_config(settings.budget);
    DedupIndex dedup(settings.dedup);
    CorpusWriter writer(options_.output_dir, settings.shard);
    uint64_t created_unix = options_.created_unix;
    uint64_t source_index = 0;
    uint64_t cur_byte_offset = 0;
    uint64_t cur_record_index = 0;
    bool cur_file_input_counted = false;
    uint64_t docs_since_checkpoint = 0;
    bool budget_stopped = false;
    bool fatal = false;

    if (resuming) {
        std::string restore_error;
        if (!writer.restore(loaded.writer, &restore_error)) {
            return fail("checkpoint_restore_failed", restore_error, Stage::Corpus, ckpt_path);
        }
        if (!dedup.from_json(loaded.dedup_state, &restore_error)) {
            return fail("checkpoint_restore_failed", "dedup state: " + restore_error,
                        Stage::Dedup, ckpt_path);
        }
        restore_budget_tracker(&tracker, loaded.budget);
        stats = loaded.stats;
        stats.files_discovered = static_cast<uint64_t>(sources.size());
        created_unix = loaded.created_unix;
        source_index = loaded.source_index;
        cur_byte_offset = loaded.byte_offset;
        cur_record_index = loaded.record_index;
        cur_file_input_counted = loaded.file_input_counted;
        report.resumed = true;
    } else {
        if (fresh_overwrite) {
            std::string rm_error;
            remove_checkpoint(options_.output_dir, &rm_error);
        }
        std::string begin_error;
        if (!writer.begin(&begin_error)) {
            return fail("corpus_begin_failed", begin_error, Stage::Corpus, options_.output_dir);
        }
        stats.files_discovered = static_cast<uint64_t>(sources.size());
    }

    auto build_manifest = [&](bool complete, bool truncated) {
        Manifest m;
        m.schema = kCorpusManifestSchema;
        m.format_version = 1;
        m.pipeline_version = kPipelineVersion;
        m.created_unix = created_unix;
        m.tokenizer_name = tokenizer->name();
        m.vocab_size = tokenizer->vocab_size();
        m.complete = complete;
        m.truncated_by_budget = truncated;
        m.document_count = stats.documents_kept;
        m.shard_config = settings.shard;
        m.settings = settings.to_json();
        m.stats = stats;
        return m;
    };

    auto write_incomplete_manifest = [&]() -> bool {
        Manifest m = build_manifest(false, budget_stopped);
        m.shards = writer.completed_shards();
        uint64_t chunks = 0, tokens = 0, bytes = 0;
        for (const ShardInfo& s : m.shards) {
            chunks += s.chunks;
            tokens += s.tokens;
            bytes += s.byte_size;
        }
        m.chunk_count = chunks;
        m.token_count = tokens;
        m.total_bytes = bytes;
        m.corpus_id = compute_corpus_id(m);
        std::string m_error;
        if (!m.validate(&m_error) ||
            !write_manifest_file(options_.output_dir, m, true, &m_error)) {
            add_diag(Severity::Error, Stage::Corpus, "manifest_write_failed", m_error,
                     (fs::path(options_.output_dir) / "manifest.json").string());
            if (report.error.empty()) report.error = m_error;
            return false;
        }
        return true;
    };

    if (options_.write_initial_manifest) {
        if (!write_incomplete_manifest()) {
            writer.abort();
            report.ok = false;
            report.stats = stats;
            report.budget = tracker.snapshot();
            return report;
        }
    }

    auto persist_checkpoint = [&](bool finished, bool complete, bool truncated) -> bool {
        if (!settings.checkpoint_enabled) return true;
        CheckpointState c;
        c.config_fingerprint = config_fp;
        c.source_fingerprint = source_fp;
        c.source_index = source_index;
        c.byte_offset = cur_byte_offset;
        c.record_index = cur_record_index;
        c.file_input_counted = cur_file_input_counted;
        c.finished = finished;
        c.complete = complete;
        c.truncated_by_budget = truncated;
        c.created_unix = created_unix;
        c.stats = stats;
        c.budget = tracker.snapshot();
        c.writer = writer.state();
        c.dedup_state = dedup.to_json();
        std::string c_error;
        if (!save_checkpoint(options_.output_dir, c, &c_error)) {
            add_diag(Severity::Error, Stage::Corpus, "checkpoint_write_failed", c_error, ckpt_path);
            if (report.error.empty()) report.error = c_error;
            return false;
        }
        if (hooks_.on_budget) {
            try {
                hooks_.on_budget(c.budget);
            } catch (...) {
            }
        }
        if (hooks_.budget.on_checkpoint) {
            try {
                hooks_.budget.on_checkpoint(c.budget);
            } catch (...) {
            }
        }
        return true;
    };
    auto save_ckpt = [&]() -> bool {
        return persist_checkpoint(false, false, budget_stopped);
    };
    auto maybe_checkpoint = [&](bool force) -> bool {
        if (!settings.checkpoint_enabled) return true;
        if (!force && docs_since_checkpoint < settings.checkpoint_every_documents) return true;
        docs_since_checkpoint = 0;
        return save_ckpt();
    };

    auto stop_budget = [&](const std::string& code, const std::string& message) {
        if (!budget_stopped) {
            budget_stopped = true;
            report.truncated_by_budget = true;
            stats.budget_stops++;
            add_diag(Severity::Warning, Stage::Corpus, code, message);
            if (hooks_.budget.on_exhausted) {
                try {
                    hooks_.budget.on_exhausted(tracker.snapshot());
                } catch (...) {
                }
            }
        }
    };

    // Processes one parsed document through clean -> document dedup -> chunk ->
    // chunk dedup -> quality -> corpus write. Returns 0=ok, 1=budget stop,
    // 2=fatal.
    auto process_document = [&](Document doc, const std::string& source_path) -> int {
        if (!tracker.can_accept_document()) {
            stop_budget("budget_documents_exhausted",
                        "document budget reached; corpus truncated by budget");
            return 1;
        }
        tracker.consume_document();
        stats.documents_parsed++;
        notify_stage(Stage::Clean, source_path);

        finalize_document(&doc, settings.clean);
        if (doc.text.empty()) {
            stats.documents_uncleanable++;
            add_diag(Severity::Warning, Stage::Clean, "document_empty",
                     "document text is empty after cleaning", source_path, doc.source_byte_offset,
                     doc.source_line);
            notify_document(doc);
            return 0;
        }

        stats.documents_cleaned++;
        std::string matched_doc;
        if (dedup.check_document(doc.content_hash, &matched_doc)) {
            stats.documents_duplicate++;
            notify_document(doc);
            return 0;
        }
        dedup.insert_document(doc.content_hash, doc.id);

        notify_stage(Stage::Chunk, doc.id);
        std::string chunk_error;
        std::vector<Chunk> chunks =
            chunk_document(doc, settings.chunk, tokenizer, &chunk_error);
        if (!chunk_error.empty()) {
            add_diag(Severity::Warning, Stage::Chunk, "chunk_error", chunk_error, source_path,
                     doc.source_byte_offset, doc.source_line);
            notify_document(doc);
            return 0;
        }
        if (chunks.empty()) {
            stats.documents_uncleanable++;
            add_diag(Severity::Warning, Stage::Chunk, "no_chunks",
                     "chunker produced no chunks for document", source_path,
                     doc.source_byte_offset, doc.source_line);
            notify_document(doc);
            return 0;
        }

        bool any_kept = false;
        for (Chunk& chunk : chunks) {
            stats.chunks_emitted++;
            stats.tokens_in += chunk.token_count;

            notify_stage(Stage::Dedup, chunk.id);
            DedupDecision decision = dedup.check_and_insert(chunk.id, chunk.text);
            if (decision.duplicate) {
                stats.chunks_duplicate++;
                if (decision.exact) {
                    stats.chunks_exact_duplicate++;
                } else {
                    stats.chunks_near_duplicate++;
                }
                continue;
            }

            notify_stage(Stage::Quality, chunk.id);
            QualityResult qr = score_quality(chunk.text, chunk.token_count, settings.quality);
            chunk.quality = qr.score;
            if (!qr.pass) {
                stats.chunks_quality_rejected++;
                continue;
            }

            uint64_t record_bytes =
                CorpusWriter::estimate_record_bytes(chunk, settings.shard);
            if (!tracker.can_accept_chunk(chunk.token_count, record_bytes)) {
                stop_budget("budget_chunk_limit",
                            "chunk/token/output budget reached; corpus truncated by budget");
                return 1;
            }

            notify_stage(Stage::Corpus, chunk.id);
            std::string write_error;
            if (!writer.append(chunk, &write_error)) {
                add_diag(Severity::Error, Stage::Corpus, "corpus_write_failed", write_error,
                         options_.output_dir);
                if (report.error.empty()) report.error = write_error;
                return 2;
            }
            tracker.consume_chunk(chunk.token_count, record_bytes);
            stats.chunks_kept++;
            stats.tokens_kept += chunk.token_count;
            stats.shards_written = static_cast<uint64_t>(writer.completed_shards().size());
            stats.bytes_written = completed_bytes(writer);
            any_kept = true;
            notify_chunk(chunk);
        }
        if (any_kept) stats.documents_kept++;
        notify_document(doc);
        return 0;
    };

    // ----------------------------- crawl/process ----------------------------
    while (source_index < sources.size() && !budget_stopped && !fatal) {
        const std::string path = sources[static_cast<size_t>(source_index)];
        const bool at_resume_file = resuming && source_index == loaded.source_index;
        if (!at_resume_file) {
            cur_byte_offset = 0;
            cur_record_index = 0;
            cur_file_input_counted = false;
        }
        const std::string ext = extension_lower(path);
        notify_stage(Stage::Parse, path);

        if (is_jsonl_extension(ext)) {
            uint64_t file_size = 0;
            {
                std::error_code ec;
                uintmax_t sz = fs::file_size(path, ec);
                if (!ec) file_size = static_cast<uint64_t>(sz);
            }
            std::ifstream in(path, std::ios::binary);
            if (!in) {
                stats.parse_errors++;
                add_diag(Severity::Error, Stage::Parse, "input_read_failed",
                         "cannot open input file for reading", path);
                stats.files_processed++;
                source_index++;
                cur_byte_offset = 0;
                cur_record_index = 0;
                cur_file_input_counted = false;
                if (!maybe_checkpoint(true)) {
                    fatal = true;
                    break;
                }
                continue;
            }
            if (cur_byte_offset > 0) {
                in.seekg(static_cast<std::streamoff>(cur_byte_offset), std::ios::beg);
                if (!in) {
                    add_diag(Severity::Error, Stage::Parse, "input_seek_failed",
                             "cannot seek to checkpoint byte offset", path, cur_byte_offset);
                    if (report.error.empty()) report.error = "input seek failed";
                    fatal = true;
                    break;
                }
            }
            uint64_t start_record = cur_record_index;
            uint64_t local_line = 0;
            std::string line;
            while (std::getline(in, line)) {
                ++local_line;
                if (budget_stopped || fatal) break;
                uint64_t line_start = cur_byte_offset;
                uint64_t next_offset = file_size;
                std::streampos pos = in.tellg();
                if (pos >= 0) next_offset = static_cast<uint64_t>(pos);
                if (next_offset < line_start) next_offset = line_start;
                uint64_t line_bytes = next_offset - line_start;
                if (!line.empty() && line.back() == '\r') line.pop_back();

                if (trim_copy(line).empty()) {
                    if (!tracker.can_read_bytes(line_bytes)) {
                        stop_budget("budget_input_bytes",
                                    "input byte budget reached; corpus truncated by budget");
                        break;
                    }
                    tracker.consume_input(line_bytes);
                    stats.bytes_read += line_bytes;
                    cur_byte_offset = next_offset;
                    cur_record_index = 0;
                    start_record = 0;
                    continue;
                }
                if (!tracker.can_read_bytes(line_bytes)) {
                    stop_budget("budget_input_bytes",
                                "input byte budget reached; corpus truncated by budget");
                    break;
                }

                std::vector<Document> docs;
                std::string parse_error;
                if (!parse_document_json_string(line, path, &docs, &parse_error)) {
                    stats.parse_errors++;
                    add_diag(Severity::Error, Stage::Parse, "parse_error", parse_error, path,
                             line_start, local_line);
                    tracker.consume_input(line_bytes);
                    stats.bytes_read += line_bytes;
                    cur_byte_offset = next_offset;
                    cur_record_index = 0;
                    start_record = 0;
                    if (!maybe_checkpoint(true)) {
                        fatal = true;
                        break;
                    }
                    continue;
                }

                uint64_t skip = start_record;
                if (skip > static_cast<uint64_t>(docs.size())) {
                    skip = static_cast<uint64_t>(docs.size());
                }
                bool line_advanced = false;
                bool stop_line = false;
                for (size_t di = static_cast<size_t>(skip); di < docs.size(); ++di) {
                    Document& doc = docs[di];
                    doc.source_line = local_line;
                    doc.source_byte_offset = line_start;
                    int outcome = process_document(std::move(doc), path);
                    if (outcome == 2) {
                        fatal = true;
                        stop_line = true;
                        break;
                    }
                    if (outcome == 1) {
                        stop_line = true;
                        break;
                    }
                    cur_record_index = static_cast<uint64_t>(di + 1);
                    if (cur_record_index >= static_cast<uint64_t>(docs.size())) {
                        tracker.consume_input(line_bytes);
                        stats.bytes_read += line_bytes;
                        cur_byte_offset = next_offset;
                        cur_record_index = 0;
                        start_record = 0;
                        line_advanced = true;
                    } else {
                        cur_byte_offset = line_start;
                        start_record = cur_record_index;
                    }
                    docs_since_checkpoint++;
                    report.stats = stats;
                    notify_progress();
                    if (!maybe_checkpoint(false)) {
                        fatal = true;
                        stop_line = true;
                        break;
                    }
                }
                if (fatal || budget_stopped) break;
                if (stop_line) {
                    if (budget_stopped) break;
                    continue;
                }
                if (!line_advanced) {
                    tracker.consume_input(line_bytes);
                    stats.bytes_read += line_bytes;
                    cur_byte_offset = next_offset;
                    cur_record_index = 0;
                    start_record = 0;
                }
            }
            if (in.bad()) {
                stats.parse_errors++;
                add_diag(Severity::Error, Stage::Parse, "input_read_failed",
                         "I/O error while reading input file", path, cur_byte_offset);
            }
            if (!fatal && !budget_stopped) {
                stats.files_processed++;
                source_index++;
                cur_byte_offset = 0;
                cur_record_index = 0;
                cur_file_input_counted = false;
                if (!maybe_checkpoint(true)) {
                    fatal = true;
                    break;
                }
            }
            continue;
        }

        // Whole-file / blob inputs: JSON, HTML, Markdown, text, CSV.
        std::string blob;
        std::error_code size_ec;
        uintmax_t file_size_raw = fs::file_size(path, size_ec);
        uint64_t file_size = size_ec ? 0 : static_cast<uint64_t>(file_size_raw);
        if (!cur_file_input_counted) {
            if (!tracker.can_read_bytes(file_size)) {
                stop_budget("budget_input_bytes",
                            "input byte budget reached; corpus truncated by budget");
                break;
            }
            std::string read_error;
            if (!read_file_binary(path, &blob, &read_error)) {
                stats.parse_errors++;
                add_diag(Severity::Error, Stage::Parse, "input_read_failed", read_error, path);
                stats.files_processed++;
                source_index++;
                cur_byte_offset = 0;
                cur_record_index = 0;
                cur_file_input_counted = false;
                if (!maybe_checkpoint(true)) {
                    fatal = true;
                    break;
                }
                continue;
            }
            tracker.consume_input(static_cast<uint64_t>(blob.size()));
            stats.bytes_read += static_cast<uint64_t>(blob.size());
            cur_file_input_counted = true;
            if (!persist_checkpoint(false, false, budget_stopped)) {
                fatal = true;
                break;
            }
        } else {
            std::string read_error;
            if (!read_file_binary(path, &blob, &read_error)) {
                stats.parse_errors++;
                add_diag(Severity::Error, Stage::Parse, "input_read_failed", read_error, path);
                stats.files_processed++;
                source_index++;
                cur_byte_offset = 0;
                cur_record_index = 0;
                cur_file_input_counted = false;
                if (!maybe_checkpoint(true)) fatal = true;
                break;
            }
        }

        std::vector<Document> docs;
        std::string parse_error;
        bool parsed = false;
        if (ext == ".json") {
            parsed = parse_document_json_string(blob, path, &docs, &parse_error);
        } else if (ext == ".txt" || ext == ".text" || ext == ".csv" || ext == ".tsv" ||
                   ext == ".html" || ext == ".htm" || ext == ".xhtml" || ext == ".md" ||
                   ext == ".markdown" || ext == ".xml") {
            parsed = parse_document_text_blob(blob, path, ext, &docs, &parse_error);
        } else if (looks_like_json(blob)) {
            parsed = parse_document_json_string(blob, path, &docs, &parse_error);
        } else {
            parsed = parse_document_text_blob(blob, path, ext, &docs, &parse_error);
        }
        if (!parsed) {
            stats.parse_errors++;
            add_diag(Severity::Error, Stage::Parse, "parse_error", parse_error, path, 0, 0);
        } else {
            uint64_t skip = cur_record_index;
            if (skip > static_cast<uint64_t>(docs.size())) {
                skip = static_cast<uint64_t>(docs.size());
            }
            for (size_t di = static_cast<size_t>(skip); di < docs.size(); ++di) {
                docs[di].source_line = static_cast<uint64_t>(di + 1);
                docs[di].source_byte_offset = 0;
                int outcome = process_document(std::move(docs[di]), path);
                if (outcome == 2) {
                    fatal = true;
                    break;
                }
                if (outcome == 1) break;
                cur_record_index = static_cast<uint64_t>(di + 1);
                docs_since_checkpoint++;
                report.stats = stats;
                notify_progress();
                if (!maybe_checkpoint(false)) {
                    fatal = true;
                    break;
                }
            }
        }
        if (fatal || budget_stopped) break;
        stats.files_processed++;
        source_index++;
        cur_byte_offset = 0;
        cur_record_index = 0;
        cur_file_input_counted = false;
        if (!maybe_checkpoint(true)) {
            fatal = true;
            break;
        }
    }

    report.stats = stats;
    report.budget = tracker.snapshot();
    report.source_index = source_index;
    report.byte_offset = cur_byte_offset;
    report.record_index = cur_record_index;

    if (fatal) {
        writer.abort();
        report.ok = false;
        if (report.error.empty()) report.error = "pipeline failed";
        return report;
    }

    // Finalize the corpus (complete or budget-truncated) and write the manifest.
    notify_stage(Stage::Complete, options_.output_dir);
    const bool terminal_complete = !budget_stopped;
    Manifest manifest = build_manifest(terminal_complete, budget_stopped);
    std::string finalize_error;
    if (!writer.finalize(manifest, &finalize_error)) {
        add_diag(Severity::Error, Stage::Corpus, "manifest_write_failed", finalize_error,
                 (fs::path(options_.output_dir) / "manifest.json").string());
        if (report.error.empty()) report.error = finalize_error;
        writer.abort();
        report.stats = stats;
        report.budget = tracker.snapshot();
        report.ok = false;
        return report;
    }
    stats = manifest.stats;
    stats.files_discovered = static_cast<uint64_t>(sources.size());
    manifest.stats.files_discovered = stats.files_discovered;
    report.manifest = manifest;
    report.stats = stats;
    report.complete = manifest.complete;
    report.truncated_by_budget = manifest.truncated_by_budget;
    report.budget = tracker.snapshot();
    report.source_index = source_index;
    report.byte_offset = cur_byte_offset;
    report.record_index = cur_record_index;

    if (budget_stopped) {
        add_diag(Severity::Warning, Stage::Complete, "budget_truncated",
                 "corpus finalized early because a budget limit was reached");
    }
    notify_budget();

    bool ok = true;
    if (!persist_checkpoint(true, terminal_complete, budget_stopped)) {
        ok = false;
    }
    if (settings.verify_shards) {
        std::string verify_error;
        if (!verify_corpus(options_.output_dir, &verify_error)) {
            add_diag(Severity::Error, Stage::Corpus, "verification_failed", verify_error,
                     options_.output_dir);
            if (report.error.empty()) report.error = verify_error;
            ok = false;
        }
    }
    bool want_handoff = options_.build_handoff || !options_.handoff_dir.empty();
    if (ok && want_handoff) {
        std::string hdir = options_.handoff_dir.empty()
                               ? (fs::path(options_.output_dir) / "handoff").string()
                               : options_.handoff_dir;
        HandoffSplit split;
        std::string h_error;
        if (!build_train_handoff(options_.output_dir, *tokenizer, settings.handoff, &split,
                                 &h_error) ||
            !write_train_handoff(hdir, split, settings.handoff, tokenizer->name(),
                                 tokenizer->vocab_size(), manifest.corpus_id, &h_error)) {
            add_diag(Severity::Error, Stage::Complete, "handoff_failed", h_error, hdir);
            if (report.error.empty()) report.error = h_error;
            ok = false;
        } else {
            report.handoff_written = true;
            report.handoff_dir = hdir;
        }
    }

    report.ok = ok;
    report.stats = stats;
    report.budget = tracker.snapshot();
    return report;
}

PipelineReport run_pipeline(PipelineOptions options, PipelineHooks hooks) {
    CorpusPipeline pipeline(std::move(options), std::move(hooks));
    return pipeline.run();
}

}  // namespace qwan::pipeline
