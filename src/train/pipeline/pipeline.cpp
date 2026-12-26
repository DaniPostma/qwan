#include "pipeline.hpp"

#include "util.hpp"

#include <exception>
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <limits>
#include <locale>
#include <map>
#include <set>
#include <sstream>
#include <unordered_set>

namespace qwan::train::pipeline {

namespace {

uint64_t sat_add64(uint64_t a, uint64_t b) { return sat_add_u64(a, b); }

void mix_bytes(uint64_t& h, const void* data, std::size_t size) {
    const uint8_t* p = static_cast<const uint8_t*>(data);
    for (std::size_t i = 0; i < size; ++i) {
        h ^= p[i];
        h *= 1099511628211ull;
    }
}

void mix_u64(uint64_t& h, uint64_t v) {
    uint8_t buf[8];
    for (int i = 0; i < 8; ++i) buf[i] = static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
    mix_bytes(h, buf, sizeof(buf));
}

void mix_string(uint64_t& h, const std::string& s) {
    mix_u64(h, static_cast<uint64_t>(s.size()));
    mix_bytes(h, s.data(), s.size());
}

void mix_double(uint64_t& h, double d) {
    mix_string(h, format_double(d));
}

uint64_t compute_input_signature(const PipelineConfig& cfg) {
    uint64_t h = 1469598103934665603ull;
    mix_string(h, cfg.run_id);
    mix_u64(h, static_cast<uint64_t>(cfg.request.task.kind));
    mix_u64(h, cfg.request.task.has_labels ? 1 : 0);
    mix_u64(h, cfg.request.task.has_queries ? 1 : 0);
    mix_u64(h, cfg.request.task.has_teacher ? 1 : 0);
    mix_u64(h, cfg.request.task.streaming_corpus ? 1 : 0);
    mix_u64(h, cfg.request.task.online_updates ? 1 : 0);
    mix_u64(h, cfg.request.task.require_citations ? 1 : 0);
    mix_double(h, cfg.request.task.labeled_fraction);
    mix_u64(h, cfg.request.task.base_model_params);
    mix_double(h, cfg.request.task.quality_target);
    mix_u64(h, cfg.request.has_forced_strategy ? 1 : 0);
    mix_u64(h, static_cast<uint64_t>(cfg.request.forced_strategy));
    mix_u64(h, cfg.request.budget.wall_ms);
    mix_u64(h, cfg.request.budget.max_steps);
    mix_u64(h, cfg.request.budget.memory_bytes);
    mix_u64(h, cfg.request.budget.bandwidth_bytes);
    mix_u64(h, cfg.request.budget.max_tokens);
    mix_u64(h, cfg.request.corpus.documents);
    mix_u64(h, cfg.request.corpus.bytes);
    mix_u64(h, cfg.request.corpus.tokens);
    mix_u64(h, static_cast<uint64_t>(cfg.input_paths.size()));
    for (const std::string& p : cfg.input_paths) mix_string(h, p);
    mix_u64(h, static_cast<uint64_t>(cfg.inline_documents.size()));
    for (const PipelineDocument& d : cfg.inline_documents) {
        mix_string(h, d.id);
        mix_string(h, d.title);
        mix_string(h, d.text);
        mix_string(h, d.source);
    }
    return h;
}

bool is_hidden_path(const std::filesystem::path& p) {
    const std::string name = p.filename().string();
    return !name.empty() && name[0] == '.';
}

bool read_limited_text(const std::string& path, uint64_t limit, bool skip_large,
                       std::string* out, bool* truncated, std::string* error) {
    *truncated = false;
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        if (error) *error = "cannot open input file '" + path + "'";
        return false;
    }
    in.seekg(0, std::ios::end);
    const std::streamoff end = in.tellg();
    if (end < 0) {
        if (error) *error = "cannot determine size of input file '" + path + "'";
        return false;
    }
    uint64_t size = static_cast<uint64_t>(end);
    uint64_t to_read = size;
    if (limit > 0 && size > limit) {
        if (skip_large) {
            *truncated = true;
            out->clear();
            return true;
        }
        to_read = limit;
        *truncated = true;
    }
    in.seekg(0, std::ios::beg);
    out->resize(static_cast<std::size_t>(to_read));
    if (to_read > 0) {
        in.read(&(*out)[0], static_cast<std::streamsize>(to_read));
        if (!in) {
            if (error) *error = "failed reading input file '" + path + "'";
            return false;
        }
    }
    return true;
}

std::vector<std::string> split_words(const std::string& text) {
    std::vector<std::string> words;
    std::istringstream iss(text);
    std::string w;
    while (iss >> w) words.push_back(std::move(w));
    return words;
}

std::vector<PipelineChunk> chunk_documents(const std::vector<PipelineDocument>& docs,
                                           uint64_t chunk_tokens,
                                           uint64_t overlap_tokens) {
    std::vector<PipelineChunk> chunks;
    const std::size_t window = static_cast<std::size_t>(
        std::max<uint64_t>(1, chunk_tokens));
    const std::size_t overlap = static_cast<std::size_t>(
        std::min<uint64_t>(overlap_tokens, window > 1 ? window - 1 : 0));
    const std::size_t step_words = window - overlap;
    for (const PipelineDocument& doc : docs) {
        const std::vector<std::string> words = split_words(doc.text);
        if (words.empty()) continue;
        std::size_t chunk_idx = 0;
        for (std::size_t start = 0; start < words.size(); start += step_words) {
            const std::size_t end = std::min(words.size(), start + window);
            std::string text;
            for (std::size_t i = start; i < end; ++i) {
                if (i > start) text.push_back(' ');
                text += words[i];
            }
            PipelineChunk c;
            c.id = doc.id + "#" + std::to_string(chunk_idx++);
            c.doc_id = doc.id;
            c.text = std::move(text);
            c.token_count = estimate_token_count(c.text);
            chunks.push_back(std::move(c));
            if (end >= words.size()) break;
        }
    }
    return chunks;
}

CorpusStats corpus_from_documents(const std::vector<PipelineDocument>& docs,
                                  uint64_t truncated_docs) {
    CorpusStats stats;
    std::unordered_set<std::string> vocab;
    std::set<std::string> sources;
    for (const PipelineDocument& d : docs) {
        ++stats.documents;
        stats.bytes = sat_add_u64(stats.bytes, static_cast<uint64_t>(d.text.size()) +
                                                  static_cast<uint64_t>(d.title.size()));
        stats.characters = sat_add_u64(stats.characters,
                                       static_cast<uint64_t>(d.text.size()));
        stats.tokens = sat_add_u64(stats.tokens, estimate_token_count(d.text));
        if (!d.source.empty()) sources.insert(d.source);
        for (const std::string& term : tokenize_ascii_lower(d.text)) {
            if (vocab.size() < 1000000) vocab.insert(term);
        }
    }
    stats.vocabulary_estimate = vocab.size();
    stats.languages = 1;
    stats.sources = static_cast<uint32_t>(sources.size());
    stats.truncated_documents = truncated_docs;
    return stats;
}

uint64_t estimate_elapsed_ms(uint64_t work, uint64_t rate_per_sec, uint64_t cap_ms) {
    if (work == 0 || rate_per_sec == 0) return 1;
    const long double ms = (static_cast<long double>(work) * 1000.0L) /
                           static_cast<long double>(rate_per_sec);
    if (ms < 1.0L) return 1;
    const long double cap = cap_ms > 0 ? static_cast<long double>(cap_ms)
                                       : static_cast<long double>(std::numeric_limits<uint64_t>::max());
    const long double clamped = std::min(ms, cap);
    if (clamped >= static_cast<long double>(std::numeric_limits<uint64_t>::max())) {
        return std::numeric_limits<uint64_t>::max();
    }
    return static_cast<uint64_t>(clamped);
}

class SinkGuard {
public:
    SinkGuard(EventBus& bus, JsonlEventSink* sink)
        : bus_(bus), sink_(sink) {}
    ~SinkGuard() {
        if (sink_ != nullptr) {
            if (token_ != 0) bus_.remove_sink(token_);
            sink_->close();
        }
    }
    void attach() {
        if (sink_ != nullptr) token_ = bus_.add_sink(sink_);
    }

private:
    EventBus& bus_;
    JsonlEventSink* sink_;
    uint64_t token_ = 0;
};

void emit_run_event(EventBus& bus, const std::string& run_id,
                    const StrategyPlan& plan, const std::string& status,
                    const std::string& stage, uint64_t step, uint64_t epoch) {
    Event ev;
    ev.kind = EventKind::Run;
    ev.type = "train.run";
    ev.run_id = run_id;
    ev.status = status;
    ev.stage = stage;
    ev.message = run_id;
    ev.step = step;
    ev.epoch = epoch;
    ev.strings["strategy"] = to_string(plan.strategy);
    ev.strings["task"] = to_string(plan.task);
    ev.numbers["total_steps"] = static_cast<double>(plan.estimated_steps);
    ev.numbers["total_epochs"] = 1.0;
    if (plan.strategy == Strategy::Adapter) {
        ev.numbers["batch_size"] = static_cast<double>(plan.hyper.adapter.batch_size);
        ev.numbers["seq_len"] = static_cast<double>(plan.hyper.adapter.seq_len);
    } else {
        ev.numbers["batch_size"] = static_cast<double>(
            std::max<uint32_t>(1, plan.hyper.fast_weight.chunk_tokens / 64));
        ev.numbers["seq_len"] = static_cast<double>(
            plan.hyper.one_pass.chunk_tokens);
    }
    bus.emit(std::move(ev));
}

}  // namespace

std::string RunResult::summary() const {
    std::ostringstream oss;
    oss.imbue(std::locale::classic());
    oss << (ok() ? "ok" : "failed");
    if (!ok()) {
        oss << " (" << to_string(code) << ": " << error.message << ")";
    }
    oss << " resumed=" << (resumed ? "yes" : "no")
        << " executed=" << stages_executed << " skipped=" << stages_skipped
        << " elapsed=" << usage.elapsed_ms << "ms"
        << " steps=" << usage.steps << " tokens=" << usage.tokens;
    if (!manifest_path.empty()) oss << " manifest=" << manifest_path;
    return oss.str();
}

Pipeline::Pipeline(PipelineConfig config) : config_(std::move(config)) {}

std::string Pipeline::resolved_workspace() const {
    return config_.workspace_dir.empty() ? std::string("qwan_train_output")
                                         : config_.workspace_dir;
}

std::string Pipeline::resolved_state_path() const {
    if (!config_.state_path.empty()) return config_.state_path;
    return join_path(resolved_workspace(), "state.qstate");
}

std::string Pipeline::resolved_events_path() const {
    if (!config_.events_path.empty()) return config_.events_path;
    return join_path(resolved_workspace(), "events.jsonl");
}

std::string Pipeline::resolved_artifact_dir() const {
    if (!config_.ship.output_dir.empty()) return config_.ship.output_dir;
    return join_path(resolved_workspace(), "artifacts");
}

Error Pipeline::preflight(std::vector<PipelineDocument>* docs, CorpusStats* stats,
                          std::string* error) const {
    docs->clear();
    uint64_t truncated_docs = 0;

    // Inline documents first, in caller order.
    for (std::size_t i = 0; i < config_.inline_documents.size(); ++i) {
        if (config_.max_documents > 0 && docs->size() >= config_.max_documents) {
            ++truncated_docs;
            continue;
        }
        PipelineDocument d = config_.inline_documents[i];
        if (d.id.empty()) d.id = "inline-" + std::to_string(i);
        if (d.source.empty()) d.source = "inline";
        docs->push_back(std::move(d));
    }

    // Collect local files deterministically.
    struct FileEntry {
        std::string path;
        std::string rel;
    };
    std::vector<FileEntry> files;
    for (const std::string& raw : config_.input_paths) {
        std::error_code ec;
        const std::filesystem::path root(raw);
        if (!std::filesystem::exists(root, ec) || ec) {
            if (error) *error = "input path does not exist: '" + raw + "'";
            return Error(StatusCode::IoError, "input path does not exist: '" + raw + "'");
        }
        if (std::filesystem::is_regular_file(root, ec)) {
            FileEntry fe;
            fe.path = root.generic_string();
            fe.rel = root.filename().generic_string();
            files.push_back(std::move(fe));
        } else if (std::filesystem::is_directory(root, ec)) {
            if (config_.recursive) {
                std::filesystem::recursive_directory_iterator it(
                    root, std::filesystem::directory_options::skip_permission_denied, ec);
                std::filesystem::recursive_directory_iterator end;
                for (; !ec && it != end; it.increment(ec)) {
                    const std::filesystem::directory_entry& entry = *it;
                    std::error_code ec2;
                    if (!entry.is_regular_file(ec2) || ec2) continue;
                    if (!config_.include_hidden && is_hidden_path(entry.path())) continue;
                    FileEntry fe;
                    fe.path = entry.path().generic_string();
                    std::error_code rel_ec;
                    const std::filesystem::path rel =
                        std::filesystem::relative(entry.path(), root, rel_ec);
                    fe.rel = rel_ec ? entry.path().filename().generic_string()
                                    : rel.generic_string();
                    files.push_back(std::move(fe));
                }
                if (ec) {
                    if (error) *error = "error walking input directory '" + raw +
                                        "': " + ec.message();
                    return Error(StatusCode::IoError, *error);
                }
            } else {
                std::filesystem::directory_iterator it(
                    root, std::filesystem::directory_options::skip_permission_denied, ec);
                std::filesystem::directory_iterator end;
                for (; !ec && it != end; it.increment(ec)) {
                    const std::filesystem::directory_entry& entry = *it;
                    std::error_code ec2;
                    if (!entry.is_regular_file(ec2) || ec2) continue;
                    if (!config_.include_hidden && is_hidden_path(entry.path())) continue;
                    FileEntry fe;
                    fe.path = entry.path().generic_string();
                    fe.rel = entry.path().filename().generic_string();
                    files.push_back(std::move(fe));
                }
                if (ec) {
                    if (error) *error = "error walking input directory '" + raw +
                                        "': " + ec.message();
                    return Error(StatusCode::IoError, *error);
                }
            }
        } else {
            if (error) *error = "input path is not a regular file or directory: '" +
                                raw + "'";
            return Error(StatusCode::IoError, *error);
        }
    }
    std::sort(files.begin(), files.end(), [](const FileEntry& a, const FileEntry& b) {
        if (a.path != b.path) return a.path < b.path;
        return a.rel < b.rel;
    });
    std::set<std::string> seen_paths;
    for (const FileEntry& fe : files) {
        if (!seen_paths.insert(fe.path).second) continue;
        if (config_.max_documents > 0 && docs->size() >= config_.max_documents) {
            ++truncated_docs;
            continue;
        }
        std::string text;
        bool truncated = false;
        std::string rerr;
        if (!read_limited_text(fe.path, config_.max_file_bytes,
                               config_.skip_large_files, &text, &truncated, &rerr)) {
            if (error) *error = rerr;
            return Error(StatusCode::IoError, rerr);
        }
        if (truncated) ++truncated_docs;
        if (config_.skip_large_files && truncated) continue;
        PipelineDocument d;
        d.id = fe.rel;
        const std::size_t slash = fe.rel.find_last_of('/');
        d.title = slash == std::string::npos ? fe.rel : fe.rel.substr(slash + 1);
        d.text = std::move(text);
        d.source = fe.path;
        docs->push_back(std::move(d));
    }

    const CorpusStats computed = corpus_from_documents(*docs, truncated_docs);
    const CorpusStats& provided = config_.request.corpus;
    const bool provided_any = provided.documents != 0 || provided.bytes != 0 ||
                              provided.tokens != 0 || provided.characters != 0 ||
                              provided.labeled_documents != 0 || provided.queries != 0 ||
                              provided.vocabulary_estimate != 0 ||
                              provided.truncated_documents != 0;
    CorpusStats merged = computed;
    if (provided_any) {
        merged = provided;
        if (merged.documents == 0) merged.documents = computed.documents;
        if (merged.bytes == 0) merged.bytes = computed.bytes;
        if (merged.tokens == 0) merged.tokens = computed.tokens;
        if (merged.characters == 0) merged.characters = computed.characters;
        if (merged.vocabulary_estimate == 0) {
            merged.vocabulary_estimate = computed.vocabulary_estimate;
        }
        if (merged.sources == 0) merged.sources = computed.sources;
        if (merged.languages == 0) merged.languages = 1;
        if (merged.truncated_documents == 0) {
            merged.truncated_documents = computed.truncated_documents;
        }
    }
    if (stats) *stats = merged;
    if (error) error->clear();
    return Error();
}

Error Pipeline::dispatch_stage(StageContext& ctx, StageOutputs& out) {
    switch (ctx.stage) {
        case Stage::Scrape:
            if (config_.handlers.scrape) return config_.handlers.scrape(ctx, out);
            return default_scrape(ctx, out);
        case Stage::Ingest:
            if (config_.handlers.ingest) return config_.handlers.ingest(ctx, out);
            return default_ingest(ctx, out);
        case Stage::Adapt:
            if (config_.handlers.adapt) return config_.handlers.adapt(ctx, out);
            return default_adapt(ctx, out);
        case Stage::Evaluate:
            if (config_.handlers.evaluate) return config_.handlers.evaluate(ctx, out);
            return default_evaluate(ctx, out);
        case Stage::Ship:
            if (config_.handlers.ship) return config_.handlers.ship(ctx, out);
            return default_ship(ctx, out);
        case Stage::Done:
            break;
    }
    return Error(StatusCode::InvalidArgument, "invalid pipeline stage", -1);
}

Error Pipeline::default_scrape(StageContext& ctx, StageOutputs& out) {
    out.has_documents = true;
    out.documents = prepared_ ? prepared_documents_ : state_.documents;
    out.has_corpus = true;
    out.corpus = state_.corpus;
    const uint64_t bytes = state_.corpus.bytes;
    out.bandwidth_bytes = bytes;
    const uint64_t rate = sat_add_u64(
        config_.request.hardware.storage_read_bps,
        config_.request.hardware.network_bps);
    out.elapsed_ms = estimate_elapsed_ms(bytes, rate, 0);
    out.metrics["documents"] = static_cast<double>(out.documents.size());
    out.metrics["bytes"] = static_cast<double>(bytes);
    out.metrics["tokens"] = static_cast<double>(state_.corpus.tokens);
    std::ostringstream oss;
    oss << "scraped " << out.documents.size() << " documents, " << bytes << " bytes";
    out.detail = oss.str();
    return Error();
}

Error Pipeline::default_ingest(StageContext& ctx, StageOutputs& out) {
    uint64_t chunk_tokens = config_.chunk_tokens > 0
                                ? config_.chunk_tokens
                                : state_.plan.hyper.retrieval.chunk_tokens;
    if (chunk_tokens == 0) chunk_tokens = 256;
    uint64_t overlap = config_.chunk_overlap_tokens;
    if (overlap >= chunk_tokens) overlap = chunk_tokens > 1 ? chunk_tokens - 1 : 0;
    out.has_chunks = true;
    out.chunks = chunk_documents(state_.documents, chunk_tokens, overlap);
    uint64_t tokens = 0;
    for (const PipelineChunk& c : out.chunks) {
        tokens = sat_add_u64(tokens, c.token_count);
    }
    const double tps = std::max(1.0, state_.plan.estimated_tokens_per_sec);
    out.elapsed_ms = estimate_elapsed_ms(
        tokens, static_cast<uint64_t>(std::max(1.0, tps)), 0);
    out.metrics["chunks"] = static_cast<double>(out.chunks.size());
    out.metrics["ingested_tokens"] = static_cast<double>(tokens);
    std::ostringstream oss;
    oss << "ingested " << state_.documents.size() << " documents into "
        << out.chunks.size() << " chunks (" << tokens << " tokens)";
    out.detail = oss.str();
    return Error();
}

Error Pipeline::default_adapt(StageContext& ctx, StageOutputs& out) {
    if (state_.plan.strategy != Strategy::Retrieval) {
        return Error(StatusCode::Unsupported,
                     "strategy '" + std::string(to_string(state_.plan.strategy)) +
                         "' has no built-in trainer; provide StageHandlers::adapt "
                         "(or force strategy=retrieval)",
                     static_cast<int>(Stage::Adapt));
    }
    std::vector<IndexDocument> index_docs;
    if (!state_.chunks.empty()) {
        std::map<std::string, std::string> titles;
        for (const PipelineDocument& d : state_.documents) titles[d.id] = d.title;
        index_docs.reserve(state_.chunks.size());
        for (const PipelineChunk& c : state_.chunks) {
            IndexDocument d;
            d.id = c.id;
            auto it = titles.find(c.doc_id);
            if (it != titles.end()) d.title = it->second;
            d.text = c.text;
            index_docs.push_back(std::move(d));
        }
    } else {
        index_docs.reserve(state_.documents.size());
        for (const PipelineDocument& d : state_.documents) {
            IndexDocument idoc;
            idoc.id = d.id;
            idoc.title = d.title;
            idoc.text = d.text;
            index_docs.push_back(std::move(idoc));
        }
    }
    RetrievalIndex index;
    std::string err;
    if (!index.build(index_docs, state_.plan.hyper.retrieval, &err)) {
        return Error(StatusCode::HandlerError, "retrieval index build failed: " + err,
                     static_cast<int>(Stage::Adapt));
    }
    out.retrieval_index_payload = index.serialize();
    out.steps = 0;
    out.tokens = 0;
    const uint64_t index_tokens = index.total_tokens();
    const double tps = std::max(1.0, state_.plan.estimated_tokens_per_sec);
    out.elapsed_ms = estimate_elapsed_ms(
        index_tokens, static_cast<uint64_t>(std::max(1.0, tps)), 0);
    out.bandwidth_bytes = static_cast<uint64_t>(out.retrieval_index_payload.size());
    out.metrics["index_documents"] = static_cast<double>(index.document_count());
    out.metrics["index_terms"] = static_cast<double>(index.term_count());
    out.metrics["index_tokens"] = static_cast<double>(index_tokens);
    out.metrics["tokens_per_sec"] = tps;
    std::ostringstream oss;
    oss << "built retrieval index: " << index.document_count() << " units, "
        << index.term_count() << " terms";
    out.detail = oss.str();
    return Error();
}

Error Pipeline::default_evaluate(StageContext& ctx, StageOutputs& out) {
    EvalRequest req;
    req.run_id = config_.run_id;
    req.strategy = state_.plan.strategy;
    req.task = state_.plan.task;
    req.split = "eval";
    req.stage = "evaluate";
    req.step = state_.current_step;
    req.epoch = state_.current_epoch;
    req.tokens = state_.usage.tokens;
    req.budget_ms = ctx.allocation.wall_ms;
    req.eval_steps = ctx.allocation.steps;
    req.corpus = state_.corpus;
    req.require_citations = config_.request.task.require_citations;
    req.quality_target = config_.request.task.quality_target;

    EvalPolicy policy = config_.use_custom_eval_policy
                            ? config_.eval_policy
                            : EvalPolicy::from_task(config_.request.task);
    EvalResult eval;
    Error err = EvaluationContract::run(config_.eval_harness, req, ctx.cancel,
                                        policy, &eval);
    out.metrics = eval.metrics;
    out.metrics["eval_executed"] = eval.executed ? 1.0 : 0.0;
    if (eval.executed) {
        out.steps = ctx.allocation.steps;
        out.tokens = 0;
        out.elapsed_ms = std::max<uint64_t>(1, eval.elapsed_ms);
    } else {
        out.elapsed_ms = 0;
    }
    out.detail = EvaluationContract::summarize(eval);
    return err;
}

Error Pipeline::default_ship(StageContext& ctx, StageOutputs& out) {
    if (!config_.enable_ship) {
        out.skipped = true;
        out.detail = "shipping disabled";
        return Error();
    }
    ShipInput in;
    in.run_id = config_.run_id;
    in.plan = &state_.plan;
    in.usage = &state_.usage;
    in.corpus = &state_.corpus;
    in.metrics = state_.metrics;
    in.qbin_payload = state_.qbin_payload;
    in.adapter_payload = state_.adapter_payload;
    in.checkpoint_payload = state_.checkpoint_payload;
    in.retrieval_index_payload = state_.retrieval_payload;
    in.step = state_.current_step;
    in.epoch = state_.current_epoch;
    in.checkpoint_id = "ship-" + config_.run_id;

    in.documents.reserve(state_.documents.size());
    for (const PipelineDocument& d : state_.documents) {
        IndexDocument idoc;
        idoc.id = d.id;
        idoc.title = d.title;
        idoc.text = d.text;
        in.documents.push_back(std::move(idoc));
    }
    std::map<std::string, std::string> titles;
    for (const PipelineDocument& d : state_.documents) titles[d.id] = d.title;
    in.index_documents.reserve(state_.chunks.size());
    for (const PipelineChunk& c : state_.chunks) {
        IndexDocument idoc;
        idoc.id = c.id;
        auto it = titles.find(c.doc_id);
        if (it != titles.end()) idoc.title = it->second;
        idoc.text = c.text;
        in.index_documents.push_back(std::move(idoc));
    }

    ShipConfig ship_cfg = config_.ship;
    if (ship_cfg.output_dir.empty()) ship_cfg.output_dir = resolved_artifact_dir();
    ShipResult sr;
    Error err = Exporter::ship(ship_cfg, in, config_.ship_hooks, &sr);
    if (!err.ok()) return err;

    state_.manifest_path = sr.manifest_path;
    state_.artifacts.clear();
    uint64_t total_bytes = 0;
    for (const ShippedArtifact& a : sr.artifacts) {
        ArtifactRecord rec;
        rec.kind = to_string(a.kind);
        rec.name = a.name;
        rec.path = a.path;
        rec.bytes = a.bytes;
        rec.crc32c = a.crc32c;
        rec.payload_bytes = a.payload_bytes;
        rec.payload_crc32c = a.payload_crc32c;
        state_.artifacts.push_back(std::move(rec));
        total_bytes = sat_add_u64(total_bytes, a.bytes);
    }
    if (ship_cfg.ship_manifest) {
        total_bytes = sat_add_u64(
            total_bytes, static_cast<uint64_t>(sr.manifest_json.size()));
    }
    out.bandwidth_bytes = total_bytes;
    const uint64_t write_bps =
        std::max<uint64_t>(1, config_.request.hardware.storage_write_bps);
    out.elapsed_ms = estimate_elapsed_ms(total_bytes, write_bps, 0);
    out.metrics["ship_artifacts"] = static_cast<double>(sr.artifacts.size());
    out.metrics["ship_bytes"] = static_cast<double>(total_bytes);
    out.detail = "shipped " + std::to_string(sr.artifacts.size()) +
                 " artifacts to " + sr.output_dir +
                 "; manifest=" + sr.manifest_path;

    ctx.events.emit_checkpoint(
        config_.run_id, "ship-" + config_.run_id, sr.manifest_path,
        state_.current_step, state_.current_epoch, "ship",
        {{"strategy", to_string(state_.plan.strategy)},
         {"task", to_string(state_.plan.task)},
         {"artifacts", std::to_string(sr.artifacts.size())}},
        false, 0.0);
    return Error();
}

Error Pipeline::save_state_now(bool emit_event, const std::string& kind) {
    if (!config_.persist_state) return Error();
    const std::string path = resolved_state_path();
    Error err = state_.save(path);
    if (!err.ok()) return err;
    if (emit_event) {
        event_bus_.emit_checkpoint(
            config_.run_id, "state-" + std::to_string(state_.revision), path,
            state_.current_step, state_.current_epoch, kind,
            {{"strategy", to_string(state_.plan.strategy)},
             {"task", to_string(state_.plan.task)},
             {"revision", std::to_string(state_.revision)}},
            false, 0.0);
    }
    return Error();
}

Error Pipeline::run_stage(Stage stage, BudgetAccount& account, bool& skipped) {
    skipped = false;
    StageRecord& rec = state_.stage(stage);
    rec.state = StageRunState::Running;
    rec.detail.clear();
    state_.cancelled = false;

    const double progress = static_cast<double>(static_cast<uint32_t>(stage)) /
                            static_cast<double>(kExecutableStageCount);
    event_bus_.emit_status(config_.run_id, "running", to_string(stage),
                           "stage started", progress);
    event_bus_.emit_log(config_.run_id, "info",
                        "stage " + std::string(to_string(stage)) + " started",
                        state_.current_step, state_.current_epoch, to_string(stage));

    const StageAllocation& alloc = state_.plan.budget_plan.for_stage(stage);
    StageContext ctx{config_, state_, event_bus_, account, *clock_, cancel_,
                     stage, alloc};
    StageOutputs out;
    const uint64_t before = clock_->now_ms();
    Error err = dispatch_stage(ctx, out);
    const uint64_t after = clock_->now_ms();
    const uint64_t delta = after > before ? after - before : 0;
    const bool cancelled_now = cancel_.cancelled() || err.code == StatusCode::Cancelled;

    if (cancelled_now) {
        rec.state = StageRunState::Cancelled;
        rec.detail = cancel_.cancelled() ? cancel_.reason()
                                         : (err.message.empty() ? "cancelled" : err.message);
        state_.cancelled = true;
        state_.last_error = rec.detail;
        if (err.code != StatusCode::Cancelled) {
            return Error(StatusCode::Cancelled, rec.detail, static_cast<int>(stage));
        }
        return err;
    }
    if (!err.ok()) {
        rec.state = StageRunState::Failed;
        rec.detail = err.to_string();
        state_.last_error = rec.detail;
        return err;
    }

    const uint64_t elapsed = out.elapsed_ms > delta ? out.elapsed_ms : delta;
    std::string budget_err;
    if (!account.charge(elapsed, out.steps, out.tokens, out.bandwidth_bytes,
                        out.memory_peak_bytes, &budget_err)) {
        Error be(StatusCode::BudgetExceeded, budget_err, static_cast<int>(stage));
        rec.state = StageRunState::Failed;
        rec.detail = be.to_string();
        state_.last_error = be.to_string();
        return be;
    }

    if (stage == Stage::Scrape) {
        if (out.has_documents) state_.documents = out.documents;
        if (out.has_corpus) state_.corpus = out.corpus;
    } else if (stage == Stage::Ingest) {
        if (out.has_chunks) state_.chunks = out.chunks;
    } else if (stage == Stage::Adapt) {
        state_.current_step = sat_add_u64(state_.current_step, out.steps);
        state_.current_epoch = state_.current_step > 0 ? 1 : state_.current_epoch;
    }
    if (!out.qbin_payload.empty()) state_.qbin_payload = out.qbin_payload;
    if (!out.adapter_payload.empty()) state_.adapter_payload = out.adapter_payload;
    if (!out.checkpoint_payload.empty()) {
        state_.checkpoint_payload = out.checkpoint_payload;
    }
    if (!out.retrieval_index_payload.empty()) {
        state_.retrieval_payload = out.retrieval_index_payload;
    }

    state_.merge_metrics(out.metrics);
    const std::string split = (stage == Stage::Evaluate) ? "eval" : "train";
    for (const auto& kv : out.metrics) {
        if (kv.first.empty() || !std::isfinite(kv.second)) continue;
        event_bus_.emit_metric(config_.run_id, kv.first, kv.second,
                               state_.current_step, state_.current_epoch, split,
                               to_string(stage));
    }

    if (out.skipped) {
        rec.state = StageRunState::Skipped;
        skipped = true;
    } else {
        rec.state = StageRunState::Done;
    }
    rec.detail = out.detail;
    rec.elapsed_ms = sat_add_u64(rec.elapsed_ms, elapsed);
    rec.steps = sat_add_u64(rec.steps, out.steps);
    rec.tokens = sat_add_u64(rec.tokens, out.tokens);
    rec.bandwidth_bytes = sat_add_u64(rec.bandwidth_bytes, out.bandwidth_bytes);
    rec.memory_peak_bytes =
        std::max(rec.memory_peak_bytes, account.usage().memory_peak_bytes);
    state_.usage = account.usage();
    state_.revision = sat_add_u64(state_.revision, 1);

    const double done_progress =
        static_cast<double>(static_cast<uint32_t>(stage) + 1) /
        static_cast<double>(kExecutableStageCount);
    event_bus_.emit_status(config_.run_id, "running", to_string(stage),
                           out.skipped ? "stage skipped" : "stage completed",
                           done_progress);
    event_bus_.emit_log(config_.run_id, "info",
                        "stage " + std::string(to_string(stage)) + " done: " +
                            out.detail,
                        state_.current_step, state_.current_epoch, to_string(stage));
    if (config_.persist_state && config_.autosave) {
        Error save_err = save_state_now(true, "stage");
        if (!save_err.ok()) {
            rec.state = StageRunState::Failed;
            rec.detail = save_err.to_string();
            state_.last_error = rec.detail;
            return save_err;
        }
    }
    return Error();
}

RunResult Pipeline::run() {
    RunResult result;
    resumed_ = false;
    prepared_ = false;
    prepared_documents_.clear();

    if (config_.run_id.empty()) config_.run_id = "instant-train";
    if (config_.request.budget.wall_ms == 0 && config_.request.budget.max_steps == 0 &&
        config_.request.budget.memory_bytes == 0 &&
        config_.request.budget.bandwidth_bytes == 0 &&
        config_.request.budget.max_tokens == 0) {
        // Keep Budget default (60s) from types.hpp; explicit zero means default.
    }
    std::string verr;
    if (!config_.request.hardware.validate(&verr)) {
        result.code = StatusCode::InvalidArgument;
        result.error = Error(StatusCode::InvalidArgument, verr, -1);
        return result;
    }

    clock_ = config_.clock != nullptr ? config_.clock : &default_clock_;
    state_ = PipelineState{};

    if (config_.resume) {
        if (!config_.persist_state) {
            result.code = StatusCode::InvalidArgument;
            result.error = Error(StatusCode::InvalidArgument,
                                 "resume requires persist_state=true", -1);
            return result;
        }
        Error load_err = PipelineState::load(resolved_state_path(), &state_);
        if (!load_err.ok()) {
            result.code = load_err.code == StatusCode::IoError
                              ? StatusCode::StateError
                              : load_err.code;
            result.error = load_err;
            return result;
        }
        resumed_ = true;
        if (state_.run_id != config_.run_id) {
            result.code = StatusCode::StateError;
            result.error = Error(StatusCode::StateError,
                                 "resume run_id mismatch: state='" + state_.run_id +
                                     "' config='" + config_.run_id + "'",
                                 -1);
            return result;
        }
        const uint64_t sig = compute_input_signature(config_);
        if (!config_.allow_resume_mismatch && state_.input_signature != 0 &&
            sig != state_.input_signature) {
            result.code = StatusCode::StateError;
            result.error = Error(StatusCode::StateError,
                                 "resume input signature mismatch (set "
                                 "allow_resume_mismatch to override)",
                                 -1);
            return result;
        }
        if (static_cast<uint32_t>(state_.plan.strategy) >= kStrategyCount ||
            state_.plan.ranking.empty()) {
            result.code = StatusCode::StateError;
            result.error = Error(StatusCode::StateError,
                                 "resumed state has an invalid strategy plan", -1);
            return result;
        }
        state_.reset_for_resume();
        if (state_.stage(Stage::Scrape).state != StageRunState::Done &&
            !config_.handlers.scrape) {
            Error pre = preflight(&prepared_documents_, &state_.corpus, &verr);
            if (!pre.ok()) {
                result.code = pre.code;
                result.error = pre;
                return result;
            }
            prepared_ = true;
        }
    } else {
        CorpusStats stats;
        Error pre = preflight(&prepared_documents_, &stats, &verr);
        if (!pre.ok()) {
            result.code = pre.code;
            result.error = pre;
            return result;
        }
        prepared_ = true;
        StrategyRequest req = config_.request;
        req.corpus = stats;
        StrategyPlan plan;
        std::string perr;
        if (!StrategyPlanner::plan(req, &plan, &perr)) {
            result.code = StatusCode::InvalidArgument;
            result.error = Error(StatusCode::InvalidArgument, perr, -1);
            return result;
        }
        state_.run_id = config_.run_id;
        state_.revision = 1;
        state_.input_signature = compute_input_signature(config_);
        state_.plan = std::move(plan);
        state_.corpus = stats;
    }

    event_bus_.set_deterministic_timestamps(config_.deterministic_events,
                                            config_.event_epoch_ms);

    std::unique_ptr<JsonlEventSink> sink;
    if (config_.write_events) {
        const std::string ev_path = resolved_events_path();
        const std::size_t slash = ev_path.find_last_of('/');
        if (slash != std::string::npos) {
            std::string derr;
            if (!ensure_directory(ev_path.substr(0, slash), &derr)) {
                result.code = StatusCode::IoError;
                result.error = Error(StatusCode::IoError, derr, -1);
                return result;
            }
        }
        sink.reset(new JsonlEventSink());
        if (!sink->open(ev_path, !resumed_, &verr)) {
            result.code = StatusCode::IoError;
            result.error = Error(StatusCode::IoError, verr, -1);
            return result;
        }
    }
    // Recreate the guard with the actual sink when present.
    std::unique_ptr<JsonlEventSink> sink_holder = std::move(sink);
    SinkGuard active_guard(event_bus_, sink_holder.get());
    active_guard.attach();

    BudgetAccount account(state_.plan.effective_budget, clock_);
    account.adopt_usage(state_.usage);

    emit_run_event(event_bus_, config_.run_id, state_.plan, "running", "start",
                   state_.current_step, state_.current_epoch);
    event_bus_.emit_status(config_.run_id, "running", "start",
                           resumed_ ? "pipeline resumed" : "pipeline started",
                           0.0);

    if (!resumed_ && config_.persist_state && config_.autosave) {
        Error se = save_state_now(true, "init");
        if (!se.ok()) {
            result.code = se.code;
            result.error = se;
            return result;
        }
    }

    for (uint32_t i = 0; i < kExecutableStageCount; ++i) {
        const Stage stage = static_cast<Stage>(i);
        StageRecord& rec = state_.stage(stage);
        if (rec.state == StageRunState::Done) {
            ++result.stages_skipped;
            event_bus_.emit_log(config_.run_id, "info",
                                "stage " + std::string(to_string(stage)) +
                                    " already done; skipping",
                                state_.current_step, state_.current_epoch,
                                to_string(stage));
            continue;
        }
        if (cancel_.cancelled()) {
            state_.cancelled = true;
            state_.last_error = cancel_.reason();
            result.code = StatusCode::Cancelled;
            result.error = Error(StatusCode::Cancelled, cancel_.reason(),
                                 static_cast<int>(stage));
            if (config_.persist_state) save_state_now(false, "cancel");
            event_bus_.emit_status(config_.run_id, "cancelled", "cancel",
                                   cancel_.reason(), -1.0);
            event_bus_.emit_log(config_.run_id, "warn",
                                "pipeline cancelled: " + cancel_.reason(),
                                state_.current_step, state_.current_epoch,
                                to_string(stage));
            emit_run_event(event_bus_, config_.run_id, state_.plan, "cancelled",
                           "cancel", state_.current_step, state_.current_epoch);
            result.manifest_path = state_.manifest_path;
            result.usage = state_.usage;
            result.resumed = resumed_;
            return result;
        }
        bool skipped = false;
        Error err = run_stage(stage, account, skipped);
        if (!err.ok()) {
            const bool cancelled = err.code == StatusCode::Cancelled;
            if (cancelled) state_.cancelled = true;
            state_.last_error = err.to_string();
            result.code = err.code;
            result.error = err;
            if (config_.persist_state) save_state_now(false, cancelled ? "cancel" : "failure");
            event_bus_.emit_status(config_.run_id,
                                   cancelled ? "cancelled" : "failed",
                                   to_string(stage), err.to_string(), -1.0);
            event_bus_.emit_log(config_.run_id, cancelled ? "warn" : "error",
                                "stage " + std::string(to_string(stage)) +
                                    " failed: " + err.to_string(),
                                state_.current_step, state_.current_epoch,
                                to_string(stage));
            emit_run_event(event_bus_, config_.run_id, state_.plan,
                           cancelled ? "cancelled" : "failed", to_string(stage),
                           state_.current_step, state_.current_epoch);
            result.manifest_path = state_.manifest_path;
            result.usage = state_.usage;
            result.resumed = resumed_;
            return result;
        }
        ++result.stages_executed;
        (void)skipped;
    }

    bool all_complete = true;
    for (const StageRecord& st : state_.stages) {
        if (st.state != StageRunState::Done && st.state != StageRunState::Skipped) {
            all_complete = false;
            break;
        }
    }
    if (all_complete) {
        state_.completed = true;
        state_.revision = sat_add_u64(state_.revision, 1);
        if (config_.persist_state) {
            Error se = save_state_now(true, "complete");
            if (!se.ok()) {
                result.code = se.code;
                result.error = se;
                result.usage = state_.usage;
                result.resumed = resumed_;
                event_bus_.emit_status(config_.run_id, "failed", "complete",
                                       se.to_string(), -1.0);
                return result;
            }
        }
        std::ostringstream msg;
        msg << "pipeline completed: strategy=" << to_string(state_.plan.strategy)
            << " task=" << to_string(state_.plan.task)
            << " steps=" << state_.current_step
            << " elapsed=" << state_.usage.elapsed_ms << "ms";
        event_bus_.emit_status(config_.run_id, "completed", "done", msg.str(), 1.0);
        event_bus_.emit_log(config_.run_id, "info", msg.str(), state_.current_step,
                            state_.current_epoch, "done");
        emit_run_event(event_bus_, config_.run_id, state_.plan, "completed", "done",
                       state_.current_step, state_.current_epoch);
    }

    result.code = StatusCode::Ok;
    result.error = Error();
    result.resumed = resumed_;
    result.manifest_path = state_.manifest_path;
    result.usage = state_.usage;
    return result;
}

}  // namespace qwan::train::pipeline
