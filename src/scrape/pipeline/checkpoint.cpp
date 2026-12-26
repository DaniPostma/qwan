#include "checkpoint.hpp"

#include "settings.hpp"

#include <filesystem>
#include <string>

namespace qwan::pipeline {

namespace {

JsonValue budget_snapshot_to_json(const BudgetSnapshot& s) {
    JsonValue obj = JsonValue::object();
    obj.set("limits", budget_config_to_json(s.limits));
    obj.set("documents", JsonValue::unsigned_int(s.documents));
    obj.set("chunks", JsonValue::unsigned_int(s.chunks));
    obj.set("tokens", JsonValue::unsigned_int(s.tokens));
    obj.set("input_bytes", JsonValue::unsigned_int(s.input_bytes));
    obj.set("output_bytes", JsonValue::unsigned_int(s.output_bytes));
    obj.set("exhausted", JsonValue(s.exhausted));
    return obj;
}

bool budget_snapshot_from_json(const JsonValue& value, BudgetSnapshot* out,
                               std::string* error) {
    if (!out || !value.is_object()) {
        if (error) *error = "checkpoint budget snapshot is not an object";
        return false;
    }
    BudgetSnapshot s;
    if (const JsonValue* limits = value.get_object("limits")) {
        if (!budget_config_from_json(*limits, &s.limits, error)) return false;
    }
    s.documents = value.get_uint("documents");
    s.chunks = value.get_uint("chunks");
    s.tokens = value.get_uint("tokens");
    s.input_bytes = value.get_uint("input_bytes");
    s.output_bytes = value.get_uint("output_bytes");
    s.documents_exhausted = s.limits.max_documents != 0 && s.documents >= s.limits.max_documents;
    s.chunks_exhausted = s.limits.max_chunks != 0 && s.chunks >= s.limits.max_chunks;
    s.tokens_exhausted = s.limits.max_tokens != 0 && s.tokens >= s.limits.max_tokens;
    s.input_exhausted = s.limits.max_input_bytes != 0 && s.input_bytes >= s.limits.max_input_bytes;
    s.output_exhausted =
        s.limits.max_output_bytes != 0 && s.output_bytes >= s.limits.max_output_bytes;
    s.exhausted = s.documents_exhausted || s.chunks_exhausted || s.tokens_exhausted ||
                  s.input_exhausted || s.output_exhausted;
    *out = s;
    return true;
}

}  // namespace

JsonValue CheckpointState::to_json() const {
    JsonValue root = JsonValue::object();
    root.set("schema", JsonValue(schema));
    root.set("pipeline_version", JsonValue(pipeline_version));
    root.set("config_fingerprint", JsonValue(config_fingerprint));
    root.set("source_fingerprint", JsonValue(source_fingerprint));
    root.set("source_index", JsonValue::unsigned_int(source_index));
    root.set("byte_offset", JsonValue::unsigned_int(byte_offset));
    root.set("record_index", JsonValue::unsigned_int(record_index));
    root.set("file_input_counted", JsonValue(file_input_counted));
    root.set("finished", JsonValue(finished));
    root.set("complete", JsonValue(complete));
    root.set("truncated_by_budget", JsonValue(truncated_by_budget));
    root.set("created_unix", JsonValue::unsigned_int(created_unix));
    root.set("stats", stats_to_json(stats));
    root.set("budget", budget_snapshot_to_json(budget));
    root.set("writer", writer.to_json());
    root.set("dedup", dedup_state);
    return root;
}

bool CheckpointState::from_json(const JsonValue& value, CheckpointState* out,
                                std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    if (!out || !value.is_object()) return fail("checkpoint root is not an object");
    CheckpointState s;
    s.schema = value.get_string("schema");
    if (s.schema != kCheckpointSchema) {
        return fail("unsupported checkpoint schema: " + s.schema);
    }
    s.pipeline_version = value.get_string("pipeline_version", kPipelineVersion);
    s.config_fingerprint = value.get_string("config_fingerprint");
    s.source_fingerprint = value.get_string("source_fingerprint");
    s.source_index = value.get_uint("source_index");
    s.byte_offset = value.get_uint("byte_offset");
    s.record_index = value.get_uint("record_index");
    s.file_input_counted = value.get_bool("file_input_counted", false);
    s.finished = value.get_bool("finished", false);
    s.complete = value.get_bool("complete", false);
    s.truncated_by_budget = value.get_bool("truncated_by_budget", false);
    s.created_unix = value.get_uint("created_unix");
    if (const JsonValue* stats = value.get_object("stats")) {
        if (!stats_from_json(*stats, &s.stats, error)) return false;
    } else {
        return fail("checkpoint missing stats object");
    }
    if (const JsonValue* budget = value.get_object("budget")) {
        if (!budget_snapshot_from_json(*budget, &s.budget, error)) return false;
    } else {
        return fail("checkpoint missing budget object");
    }
    if (const JsonValue* writer = value.get_object("writer")) {
        if (!CorpusWriterState::from_json(*writer, &s.writer, error)) return false;
    } else {
        return fail("checkpoint missing writer object");
    }
    if (const JsonValue* dedup = value.find("dedup")) {
        if (!dedup->is_object()) return fail("checkpoint dedup state is not an object");
        s.dedup_state = *dedup;
    }
    if (s.complete && !s.finished) s.finished = true;
    *out = std::move(s);
    return true;
}

std::string checkpoint_path(const std::string& corpus_dir) {
    return (std::filesystem::path(corpus_dir) / "checkpoint.json").string();
}

bool save_checkpoint(const std::string& corpus_dir, const CheckpointState& state,
                     std::string* error) {
    namespace fs = std::filesystem;
    std::error_code ec;
    fs::create_directories(corpus_dir, ec);
    if (ec) {
        if (error) *error = "cannot create corpus directory for checkpoint: " + ec.message();
        return false;
    }
    std::string text = state.to_json().dump(2);
    text.push_back('\n');
    return write_file_atomic(checkpoint_path(corpus_dir), text, true, error);
}

bool load_checkpoint(const std::string& corpus_dir, CheckpointState* out,
                     std::string* error) {
    std::string text;
    if (!read_file_binary(checkpoint_path(corpus_dir), &text, error)) return false;
    JsonValue root;
    std::string parse_error;
    size_t offset = 0;
    if (!JsonValue::parse(text, &root, &parse_error, &offset)) {
        if (error) {
            *error = "checkpoint JSON parse error at byte " + std::to_string(offset) + ": " +
                     parse_error;
        }
        return false;
    }
    return CheckpointState::from_json(root, out, error);
}

bool checkpoint_exists(const std::string& corpus_dir) {
    std::error_code ec;
    return std::filesystem::exists(checkpoint_path(corpus_dir), ec);
}

bool remove_checkpoint(const std::string& corpus_dir, std::string* error) {
    std::error_code ec;
    std::filesystem::remove(checkpoint_path(corpus_dir), ec);
    if (ec) {
        if (error) *error = "cannot remove checkpoint: " + ec.message();
        return false;
    }
    return true;
}

void restore_budget_tracker(BudgetTracker* tracker, const BudgetSnapshot& snapshot) {
    if (!tracker) return;
    tracker->set_config(snapshot.limits);
    tracker->reset();
    for (uint64_t i = 0; i < snapshot.documents; ++i) tracker->consume_document();
    tracker->consume_input(snapshot.input_bytes);
    if (snapshot.chunks > 0) {
        for (uint64_t i = 0; i + 1 < snapshot.chunks; ++i) tracker->consume_chunk(0, 0);
        tracker->consume_chunk(snapshot.tokens, snapshot.output_bytes);
    } else if (snapshot.tokens > 0 || snapshot.output_bytes > 0) {
        // Defensive: a well-formed checkpoint never has token/output accounting
        // without at least one consumed chunk, but preserve the counters if it
        // does so totals remain monotonic.
        tracker->consume_chunk(snapshot.tokens, snapshot.output_bytes);
    }
}

}  // namespace qwan::pipeline
