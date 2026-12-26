#include "settings.hpp"

#include <filesystem>
#include <string>
#include <utility>
#include <vector>

namespace qwan::pipeline {

namespace {

void read_string_array(const JsonValue& obj, const std::string& key,
                       std::vector<std::string>* out) {
    const JsonValue* arr = obj.get_array(key);
    if (!arr) return;
    out->clear();
    out->reserve(arr->items().size());
    for (const JsonValue& item : arr->items()) {
        if (item.is_string()) out->push_back(item.as_string());
    }
}

JsonValue string_array_to_json(const std::vector<std::string>& values) {
    JsonValue arr = JsonValue::array();
    for (const std::string& s : values) arr.push(JsonValue(s));
    return arr;
}

const JsonValue* find_path(const JsonValue& root, const std::vector<std::string>& path) {
    const JsonValue* cur = &root;
    for (const std::string& part : path) {
        if (!cur->is_object()) return nullptr;
        cur = cur->find(part);
        if (!cur) return nullptr;
    }
    return cur;
}

bool read_unsigned(const JsonValue& root, const std::vector<std::string>& path,
                   uint64_t* out) {
    const JsonValue* v = find_path(root, path);
    if (!v || !v->is_number() || v->as_double() < 0.0) return false;
    *out = v->as_uint(*out);
    return true;
}

bool read_int(const JsonValue& root, const std::vector<std::string>& path, int64_t* out) {
    const JsonValue* v = find_path(root, path);
    if (!v || !v->is_number()) return false;
    *out = v->as_int(*out);
    return true;
}

bool read_double(const JsonValue& root, const std::vector<std::string>& path, double* out) {
    const JsonValue* v = find_path(root, path);
    if (!v || !v->is_number()) return false;
    *out = v->as_double(*out);
    return true;
}

bool read_bool(const JsonValue& root, const std::vector<std::string>& path, bool* out) {
    const JsonValue* v = find_path(root, path);
    if (!v || !v->is_bool()) return false;
    *out = v->as_bool(*out);
    return true;
}

}  // namespace

// ------------------------------- clean --------------------------------------

JsonValue clean_config_to_json(const CleanConfig& c) {
    JsonValue obj = JsonValue::object();
    obj.set("strip_html", JsonValue(c.strip_html));
    obj.set("normalize_whitespace", JsonValue(c.normalize_whitespace));
    obj.set("drop_control_chars", JsonValue(c.drop_control_chars));
    obj.set("drop_boilerplate_lines", JsonValue(c.drop_boilerplate_lines));
    obj.set("dedupe_repeated_lines", JsonValue(c.dedupe_repeated_lines));
    obj.set("ensure_utf8", JsonValue(c.ensure_utf8));
    obj.set("normalize_crlf", JsonValue(c.normalize_crlf));
    obj.set("lowercase", JsonValue(c.lowercase));
    obj.set("min_line_chars", JsonValue::unsigned_int(static_cast<uint64_t>(c.min_line_chars)));
    obj.set("max_repeated_line_drops",
            JsonValue::unsigned_int(static_cast<uint64_t>(c.max_repeated_line_drops)));
    obj.set("boilerplate_substrings", string_array_to_json(c.boilerplate_substrings));
    return obj;
}

bool clean_config_from_json(const JsonValue& value, CleanConfig* out, std::string* error) {
    if (!out || !value.is_object()) {
        if (error) *error = "clean settings must be an object";
        return false;
    }
    CleanConfig c;
    c.strip_html = value.get_bool("strip_html", c.strip_html);
    c.normalize_whitespace = value.get_bool("normalize_whitespace", c.normalize_whitespace);
    c.drop_control_chars = value.get_bool("drop_control_chars", c.drop_control_chars);
    c.drop_boilerplate_lines = value.get_bool("drop_boilerplate_lines", c.drop_boilerplate_lines);
    c.dedupe_repeated_lines = value.get_bool("dedupe_repeated_lines", c.dedupe_repeated_lines);
    c.ensure_utf8 = value.get_bool("ensure_utf8", c.ensure_utf8);
    c.normalize_crlf = value.get_bool("normalize_crlf", c.normalize_crlf);
    c.lowercase = value.get_bool("lowercase", c.lowercase);
    c.min_line_chars = static_cast<size_t>(value.get_uint("min_line_chars", c.min_line_chars));
    c.max_repeated_line_drops =
        static_cast<size_t>(value.get_uint("max_repeated_line_drops", c.max_repeated_line_drops));
    read_string_array(value, "boilerplate_substrings", &c.boilerplate_substrings);
    *out = std::move(c);
    return true;
}

// ------------------------------- chunk --------------------------------------

JsonValue chunk_config_to_json(const ChunkConfig& c) {
    JsonValue obj = JsonValue::object();
    obj.set("max_chars", JsonValue::unsigned_int(static_cast<uint64_t>(c.max_chars)));
    obj.set("min_chars", JsonValue::unsigned_int(static_cast<uint64_t>(c.min_chars)));
    obj.set("overlap_chars", JsonValue::unsigned_int(static_cast<uint64_t>(c.overlap_chars)));
    obj.set("max_tokens", JsonValue::unsigned_int(c.max_tokens));
    obj.set("min_tokens", JsonValue::unsigned_int(c.min_tokens));
    obj.set("overlap_tokens", JsonValue::unsigned_int(c.overlap_tokens));
    obj.set("token_aware", JsonValue(c.token_aware));
    obj.set("prefer_sentence_boundary", JsonValue(c.prefer_sentence_boundary));
    obj.set("keep_short_tail", JsonValue(c.keep_short_tail));
    obj.set("max_chunks_per_doc", JsonValue::unsigned_int(c.max_chunks_per_doc));
    return obj;
}

bool chunk_config_from_json(const JsonValue& value, ChunkConfig* out, std::string* error) {
    if (!out || !value.is_object()) {
        if (error) *error = "chunk settings must be an object";
        return false;
    }
    ChunkConfig c;
    c.max_chars = static_cast<size_t>(value.get_uint("max_chars", c.max_chars));
    c.min_chars = static_cast<size_t>(value.get_uint("min_chars", c.min_chars));
    c.overlap_chars = static_cast<size_t>(value.get_uint("overlap_chars", c.overlap_chars));
    c.max_tokens = static_cast<uint32_t>(value.get_uint("max_tokens", c.max_tokens));
    c.min_tokens = static_cast<uint32_t>(value.get_uint("min_tokens", c.min_tokens));
    c.overlap_tokens = static_cast<uint32_t>(value.get_uint("overlap_tokens", c.overlap_tokens));
    c.token_aware = value.get_bool("token_aware", c.token_aware);
    c.prefer_sentence_boundary =
        value.get_bool("prefer_sentence_boundary", c.prefer_sentence_boundary);
    c.keep_short_tail = value.get_bool("keep_short_tail", c.keep_short_tail);
    c.max_chunks_per_doc =
        static_cast<uint32_t>(value.get_uint("max_chunks_per_doc", c.max_chunks_per_doc));
    *out = c;
    return true;
}

// ------------------------------- dedup --------------------------------------

JsonValue dedup_config_to_json(const DedupConfig& c) {
    JsonValue obj = JsonValue::object();
    obj.set("exact", JsonValue(c.exact));
    obj.set("near_duplicate", JsonValue(c.near_duplicate));
    obj.set("document_exact", JsonValue(c.document_exact));
    obj.set("shingle_size", JsonValue::unsigned_int(c.shingle_size));
    obj.set("minhash_permutations", JsonValue::unsigned_int(c.minhash_permutations));
    obj.set("lsh_bands", JsonValue::unsigned_int(c.lsh_bands));
    obj.set("lsh_rows", JsonValue::unsigned_int(c.lsh_rows));
    obj.set("similarity_threshold", JsonValue(c.similarity_threshold));
    obj.set("require_simhash", JsonValue(c.require_simhash));
    obj.set("simhash_max_hamming", JsonValue::unsigned_int(c.simhash_max_hamming));
    return obj;
}

bool dedup_config_from_json(const JsonValue& value, DedupConfig* out, std::string* error) {
    if (!out || !value.is_object()) {
        if (error) *error = "dedup settings must be an object";
        return false;
    }
    DedupConfig c;
    c.exact = value.get_bool("exact", c.exact);
    c.near_duplicate = value.get_bool("near_duplicate", c.near_duplicate);
    c.document_exact = value.get_bool("document_exact", c.document_exact);
    c.shingle_size = static_cast<uint32_t>(value.get_uint("shingle_size", c.shingle_size));
    c.minhash_permutations =
        static_cast<uint32_t>(value.get_uint("minhash_permutations", c.minhash_permutations));
    c.lsh_bands = static_cast<uint32_t>(value.get_uint("lsh_bands", c.lsh_bands));
    c.lsh_rows = static_cast<uint32_t>(value.get_uint("lsh_rows", c.lsh_rows));
    c.similarity_threshold = value.get_double("similarity_threshold", c.similarity_threshold);
    c.require_simhash = value.get_bool("require_simhash", c.require_simhash);
    c.simhash_max_hamming =
        static_cast<uint32_t>(value.get_uint("simhash_max_hamming", c.simhash_max_hamming));
    *out = c;
    return true;
}

// ------------------------------ quality -------------------------------------

JsonValue quality_config_to_json(const QualityConfig& c) {
    JsonValue obj = JsonValue::object();
    obj.set("min_chars", JsonValue::unsigned_int(static_cast<uint64_t>(c.min_chars)));
    obj.set("min_tokens", JsonValue::unsigned_int(c.min_tokens));
    obj.set("min_words", JsonValue::unsigned_int(c.min_words));
    obj.set("min_score", JsonValue(c.min_score));
    obj.set("min_unique_word_ratio", JsonValue(c.min_unique_word_ratio));
    obj.set("max_boilerplate_ratio", JsonValue(c.max_boilerplate_ratio));
    obj.set("max_symbol_ratio", JsonValue(c.max_symbol_ratio));
    obj.set("min_alpha_ratio", JsonValue(c.min_alpha_ratio));
    obj.set("min_byte_entropy", JsonValue(c.min_byte_entropy));
    obj.set("max_repetition_ratio", JsonValue(c.max_repetition_ratio));
    obj.set("max_control_ratio", JsonValue(c.max_control_ratio));
    obj.set("max_uppercase_ratio", JsonValue(c.max_uppercase_ratio));
    obj.set("max_words", JsonValue::unsigned_int(c.max_words));
    obj.set("enabled", JsonValue(c.enabled));
    obj.set("boilerplate_phrases", string_array_to_json(c.boilerplate_phrases));
    return obj;
}

bool quality_config_from_json(const JsonValue& value, QualityConfig* out,
                              std::string* error) {
    if (!out || !value.is_object()) {
        if (error) *error = "quality settings must be an object";
        return false;
    }
    QualityConfig c;
    c.min_chars = static_cast<size_t>(value.get_uint("min_chars", c.min_chars));
    c.min_tokens = static_cast<uint32_t>(value.get_uint("min_tokens", c.min_tokens));
    c.min_words = static_cast<uint32_t>(value.get_uint("min_words", c.min_words));
    c.min_score = value.get_double("min_score", c.min_score);
    c.min_unique_word_ratio =
        value.get_double("min_unique_word_ratio", c.min_unique_word_ratio);
    c.max_boilerplate_ratio = value.get_double("max_boilerplate_ratio", c.max_boilerplate_ratio);
    c.max_symbol_ratio = value.get_double("max_symbol_ratio", c.max_symbol_ratio);
    c.min_alpha_ratio = value.get_double("min_alpha_ratio", c.min_alpha_ratio);
    c.min_byte_entropy = value.get_double("min_byte_entropy", c.min_byte_entropy);
    c.max_repetition_ratio = value.get_double("max_repetition_ratio", c.max_repetition_ratio);
    c.max_control_ratio = value.get_double("max_control_ratio", c.max_control_ratio);
    c.max_uppercase_ratio = value.get_double("max_uppercase_ratio", c.max_uppercase_ratio);
    c.max_words = static_cast<uint32_t>(value.get_uint("max_words", c.max_words));
    c.enabled = value.get_bool("enabled", c.enabled);
    read_string_array(value, "boilerplate_phrases", &c.boilerplate_phrases);
    *out = std::move(c);
    return true;
}

// ------------------------------- budget -------------------------------------

JsonValue budget_config_to_json(const BudgetConfig& c) {
    JsonValue obj = JsonValue::object();
    obj.set("max_documents", JsonValue::unsigned_int(c.max_documents));
    obj.set("max_chunks", JsonValue::unsigned_int(c.max_chunks));
    obj.set("max_tokens", JsonValue::unsigned_int(c.max_tokens));
    obj.set("max_input_bytes", JsonValue::unsigned_int(c.max_input_bytes));
    obj.set("max_output_bytes", JsonValue::unsigned_int(c.max_output_bytes));
    return obj;
}

bool budget_config_from_json(const JsonValue& value, BudgetConfig* out, std::string* error) {
    if (!out || !value.is_object()) {
        if (error) *error = "budget settings must be an object";
        return false;
    }
    BudgetConfig c;
    c.max_documents = value.get_uint("max_documents", c.max_documents);
    c.max_chunks = value.get_uint("max_chunks", c.max_chunks);
    c.max_tokens = value.get_uint("max_tokens", c.max_tokens);
    c.max_input_bytes = value.get_uint("max_input_bytes", c.max_input_bytes);
    c.max_output_bytes = value.get_uint("max_output_bytes", c.max_output_bytes);
    *out = c;
    return true;
}

// ------------------------------ handoff -------------------------------------

JsonValue train_handoff_config_to_json(const TrainHandoffConfig& c) {
    JsonValue obj = JsonValue::object();
    obj.set("max_seq_length", JsonValue::unsigned_int(c.max_seq_length));
    obj.set("validation_split", JsonValue(c.validation_split));
    obj.set("packing", JsonValue(c.packing));
    obj.set("append_eos", JsonValue(c.append_eos));
    obj.set("eos_token_id", JsonValue(static_cast<int64_t>(c.eos_token_id)));
    obj.set("add_bos", JsonValue(c.add_bos));
    obj.set("bos_token_id", JsonValue(static_cast<int64_t>(c.bos_token_id)));
    obj.set("truncate_long", JsonValue(c.truncate_long));
    obj.set("min_sequence_tokens", JsonValue::unsigned_int(c.min_sequence_tokens));
    obj.set("seed", JsonValue::unsigned_int(c.seed));
    return obj;
}

bool train_handoff_config_from_json(const JsonValue& value, TrainHandoffConfig* out,
                                    std::string* error) {
    if (!out || !value.is_object()) {
        if (error) *error = "handoff settings must be an object";
        return false;
    }
    TrainHandoffConfig c;
    c.max_seq_length = static_cast<uint32_t>(value.get_uint("max_seq_length", c.max_seq_length));
    c.validation_split = value.get_double("validation_split", c.validation_split);
    c.packing = value.get_bool("packing", c.packing);
    c.append_eos = value.get_bool("append_eos", c.append_eos);
    c.eos_token_id = static_cast<int32_t>(value.get_int("eos_token_id", c.eos_token_id));
    c.add_bos = value.get_bool("add_bos", c.add_bos);
    c.bos_token_id = static_cast<int32_t>(value.get_int("bos_token_id", c.bos_token_id));
    c.truncate_long = value.get_bool("truncate_long", c.truncate_long);
    c.min_sequence_tokens =
        static_cast<uint32_t>(value.get_uint("min_sequence_tokens", c.min_sequence_tokens));
    c.seed = value.get_uint("seed", c.seed);
    *out = c;
    return true;
}

// ---------------------------- pipeline settings -----------------------------

JsonValue PipelineSettings::to_json() const {
    JsonValue root = JsonValue::object();
    root.set("schema", JsonValue("qwan.pipeline.settings.v1"));
    root.set("tokenizer_name", JsonValue(tokenizer_name));
    root.set("vocab_size", JsonValue::unsigned_int(vocab_size));
    root.set("bos_token_id", JsonValue(bos_token_id));
    root.set("eos_token_id", JsonValue(eos_token_id));
    root.set("add_bos", JsonValue(add_bos));
    root.set("add_eos", JsonValue(add_eos));
    root.set("seed", JsonValue::unsigned_int(seed));
    root.set("verify_shards", JsonValue(verify_shards));
    root.set("checkpoint_enabled", JsonValue(checkpoint_enabled));
    root.set("resume", JsonValue(resume));
    root.set("checkpoint_every_documents", JsonValue::unsigned_int(checkpoint_every_documents));
    root.set("clean", clean_config_to_json(clean));
    root.set("chunk", chunk_config_to_json(chunk));
    root.set("dedup", dedup_config_to_json(dedup));
    root.set("quality", quality_config_to_json(quality));
    root.set("shard", shard_config_to_json(shard));
    root.set("budget", budget_config_to_json(budget));
    root.set("handoff", train_handoff_config_to_json(handoff));
    return root;
}

bool PipelineSettings::from_json(const JsonValue& value, PipelineSettings* out,
                                 std::string* error) {
    if (!out || !value.is_object()) {
        if (error) *error = "pipeline settings root must be an object";
        return false;
    }
    PipelineSettings s;

    // --- First pass: QWAN schema-driven project configuration pods. --------
    if (const JsonValue* v = find_path(value, {"model", "vocabulary", "tokenizer"})) {
        if (v->is_string() && !v->as_string().empty()) s.tokenizer_name = v->as_string();
    }
    read_unsigned(value, {"model", "vocabulary", "vocab_size"}, &s.vocab_size);
    read_int(value, {"model", "vocabulary", "bos_token_id"}, &s.bos_token_id);
    read_int(value, {"model", "vocabulary", "eos_token_id"}, &s.eos_token_id);

    uint64_t seed = s.seed;
    if (read_unsigned(value, {"training", "checkpoints", "seed"}, &seed)) s.seed = seed;
    if (read_unsigned(value, {"project", "behavior", "deterministic_seed"}, &seed)) s.seed = seed;

    // max_seq_length is a uint32_t; read into a dedicated temporary.
    {
        uint64_t max_seq = s.handoff.max_seq_length;
        if (read_unsigned(value, {"training", "data", "max_seq_length"}, &max_seq)) {
            s.handoff.max_seq_length = static_cast<uint32_t>(max_seq);
        }
    }
    read_bool(value, {"training", "data", "packing"}, &s.handoff.packing);
    read_double(value, {"training", "data", "validation_split"}, &s.handoff.validation_split);

    read_bool(value, {"io", "safety", "fsync_on_write"}, &s.shard.fsync);
    read_bool(value, {"io", "safety", "checksum_verify"}, &s.verify_shards);

    if (const JsonValue* ow = find_path(value, {"io", "files", "overwrite"})) {
        if (ow->is_string()) {
            const std::string& policy = ow->as_string();
            s.shard.overwrite = (policy == "always" || policy == "atomic");
        } else if (ow->is_bool()) {
            s.shard.overwrite = ow->as_bool();
        }
    }
    {
        uint64_t indent = static_cast<uint64_t>(s.shard.json_indent);
        if (read_unsigned(value, {"io", "formats", "json_indent"}, &indent)) {
            if (indent > 16) {
                if (error) *error = "io.formats.json_indent must be in [0,16]";
                return false;
            }
            s.shard.json_indent = static_cast<int>(indent);
        }
    }
    // Vocabulary special tokens feed the handoff defaults unless overridden by
    // the direct handoff object below.
    if (s.eos_token_id >= 0) s.handoff.eos_token_id = static_cast<int32_t>(s.eos_token_id);
    if (s.bos_token_id >= 0) s.handoff.bos_token_id = static_cast<int32_t>(s.bos_token_id);
    s.handoff.seed = s.seed;

    // --- Second pass: direct pipeline settings / snapshot objects. ----------
    if (const JsonValue* v = value.find("tokenizer_name")) {
        if (!v->is_string()) {
            if (error) *error = "tokenizer_name must be a string";
            return false;
        }
        s.tokenizer_name = v->as_string();
    }
    if (const JsonValue* v = value.find("tokenizer")) {
        if (v->is_string()) s.tokenizer_name = v->as_string();
    }
    s.vocab_size = value.get_uint("vocab_size", s.vocab_size);
    s.bos_token_id = value.get_int("bos_token_id", s.bos_token_id);
    s.eos_token_id = value.get_int("eos_token_id", s.eos_token_id);
    s.add_bos = value.get_bool("add_bos", s.add_bos);
    s.add_eos = value.get_bool("add_eos", s.add_eos);
    s.seed = value.get_uint("seed", s.seed);
    s.verify_shards = value.get_bool("verify_shards", s.verify_shards);
    s.checkpoint_enabled = value.get_bool("checkpoint_enabled", s.checkpoint_enabled);
    s.resume = value.get_bool("resume", s.resume);
    s.checkpoint_every_documents =
        value.get_uint("checkpoint_every_documents", s.checkpoint_every_documents);

    auto apply_stage = [&](const char* key, auto* cfg_ptr, auto from_fn) -> bool {
        const JsonValue* stage = value.find(key);
        if (!stage) return true;
        if (!stage->is_object()) {
            if (error) *error = std::string(key) + " must be an object";
            return false;
        }
        return from_fn(*stage, cfg_ptr, error);
    };
    if (!apply_stage("clean", &s.clean, clean_config_from_json)) return false;
    if (!apply_stage("chunk", &s.chunk, chunk_config_from_json)) return false;
    if (!apply_stage("dedup", &s.dedup, dedup_config_from_json)) return false;
    if (!apply_stage("quality", &s.quality, quality_config_from_json)) return false;
    if (const JsonValue* shard = value.find("shard")) {
        if (!shard->is_object()) {
            if (error) *error = "shard must be an object";
            return false;
        }
        // Preserve the non-serialized overwrite flag unless specified.
        ShardConfig sc = s.shard;
        const bool previous_overwrite = s.shard.overwrite;
        if (!shard_config_from_json(*shard, &sc, error)) return false;
        sc.overwrite = previous_overwrite;
        if (const JsonValue* ow = shard->find("overwrite")) sc.overwrite = ow->as_bool(sc.overwrite);
        s.shard = sc;
    }
    if (!apply_stage("budget", &s.budget, budget_config_from_json)) return false;
    if (!apply_stage("handoff", &s.handoff, train_handoff_config_from_json)) return false;
    // Direct handoff seed tracks the top-level seed unless explicitly set.
    if (const JsonValue* ho = value.find("handoff")) {
        if (ho->is_object() && !ho->find("seed")) s.handoff.seed = s.seed;
    } else {
        s.handoff.seed = s.seed;
    }
    if (!s.validate(error)) return false;
    *out = std::move(s);
    return true;
}

bool PipelineSettings::load_file(const std::string& path, PipelineSettings* out,
                                 std::string* error) {
    std::string text;
    if (!read_file_binary(path, &text, error)) return false;
    JsonValue root;
    std::string parse_error;
    size_t offset = 0;
    if (!JsonValue::parse(text, &root, &parse_error, &offset)) {
        if (error) {
            *error = "settings JSON parse error at byte " + std::to_string(offset) + ": " +
                     parse_error;
        }
        return false;
    }
    if (!PipelineSettings::from_json(root, out, error)) return false;
    return true;
}

bool PipelineSettings::save_file(const std::string& path, std::string* error) const {
    if (!validate(error)) return false;
    namespace fs = std::filesystem;
    std::error_code ec;
    fs::path p(path);
    if (p.has_parent_path()) {
        fs::create_directories(p.parent_path(), ec);
        if (ec) {
            if (error) *error = "cannot create settings directory: " + ec.message();
            return false;
        }
    }
    std::string text = to_json().dump(2);
    text.push_back('\n');
    return write_file_atomic(path, text, true, error);
}

bool PipelineSettings::validate(std::string* error) const {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    if (tokenizer_name.empty()) return fail("tokenizer_name must not be empty");
    if (vocab_size == 0) return fail("vocab_size must be > 0");
    if (bos_token_id > 0x7FFFFFFFLL || eos_token_id > 0x7FFFFFFFLL) {
        return fail("special token ids out of range");
    }
    if (checkpoint_every_documents == 0) {
        return fail("checkpoint_every_documents must be > 0");
    }
    if (shard.max_chunks_per_shard == 0) return fail("shard.max_chunks_per_shard must be > 0");
    if (shard.max_bytes_per_shard == 0) return fail("shard.max_bytes_per_shard must be > 0");
    if (shard.json_indent < 0 || shard.json_indent > 16) {
        return fail("shard.json_indent must be in [0,16]");
    }
    if (clean.min_line_chars > 4096) return fail("clean.min_line_chars is unreasonably large");
    if (!validate_chunk_config(chunk, error)) return false;
    if (!validate_dedup_config(dedup, error)) return false;
    if (!validate_quality_config(quality, error)) return false;
    if (!validate_budget_config(budget, error)) return false;
    if (!validate_train_handoff_config(handoff, error)) return false;
    if (handoff.eos_token_id < -1 || handoff.bos_token_id < -1) {
        return fail("handoff special token ids must be >= -1");
    }
    return true;
}

std::string PipelineSettings::fingerprint() const {
    return sha256_hex(to_json().dump(0));
}

}  // namespace qwan::pipeline
