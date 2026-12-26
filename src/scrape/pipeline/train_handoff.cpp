#include "train_handoff.hpp"

#include <algorithm>
#include <filesystem>
#include <fstream>
#include <set>

namespace qwan::pipeline {

bool validate_train_handoff_config(const TrainHandoffConfig& c, std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    if (c.max_seq_length == 0) return fail("handoff.max_seq_length must be > 0");
    if (c.validation_split < 0.0 || c.validation_split > 1.0) {
        return fail("handoff.validation_split must be in [0,1]");
    }
    if (c.min_sequence_tokens == 0) return fail("handoff.min_sequence_tokens must be > 0");
    if (c.append_eos && c.eos_token_id < 0) {
        // Allowed: append_eos is simply ignored when no eos id is configured.
    }
    return true;
}

namespace {

bool is_validation_chunk(const std::string& chunk_id, const TrainHandoffConfig& cfg) {
    if (cfg.validation_split <= 0.0) return false;
    if (cfg.validation_split >= 1.0) return true;
    uint64_t h = splitmix64(fnv1a64(chunk_id) ^ cfg.seed);
    double fraction = static_cast<double>(h % 1000000ULL) / 1000000.0;
    return fraction < cfg.validation_split;
}

struct SplitBuilder {
    const TrainHandoffConfig& cfg;
    HandoffSplit& out;
    std::vector<int32_t> pending_train;
    std::vector<int32_t> pending_validation;

    SplitBuilder(const TrainHandoffConfig& c, HandoffSplit& o) : cfg(c), out(o) {}

    void push_ready(bool validation, std::vector<int32_t>&& seq) {
        if (static_cast<uint32_t>(seq.size()) < cfg.min_sequence_tokens) {
            ++out.chunks_skipped_short;
            return;
        }
        TrainingSequence ts;
        ts.token_ids = std::move(seq);
        ts.validation = validation;
        if (validation) {
            out.validation_tokens += ts.token_ids.size();
        } else {
            out.train_tokens += ts.token_ids.size();
        }
        if (validation) out.validation.push_back(std::move(ts));
        else out.train.push_back(std::move(ts));
    }

    void flush_pending(bool validation) {
        std::vector<int32_t>& buf = validation ? pending_validation : pending_train;
        if (!buf.empty()) {
            std::vector<int32_t> seq;
            seq.swap(buf);
            push_ready(validation, std::move(seq));
        }
    }

    void append_chunk(std::vector<int32_t> tokens, bool validation) {
        if (tokens.empty()) return;
        if (cfg.packing) {
            std::vector<int32_t>& buf = validation ? pending_validation : pending_train;
            size_t offset = 0;
            while (offset < tokens.size()) {
                size_t need = cfg.max_seq_length - buf.size();
                size_t take = std::min(need, tokens.size() - offset);
                buf.insert(buf.end(), tokens.begin() + static_cast<std::ptrdiff_t>(offset),
                           tokens.begin() + static_cast<std::ptrdiff_t>(offset + take));
                offset += take;
                if (buf.size() >= cfg.max_seq_length) {
                    std::vector<int32_t> seq;
                    seq.swap(buf);
                    push_ready(validation, std::move(seq));
                }
            }
        } else {
            if (tokens.size() > cfg.max_seq_length) {
                if (cfg.truncate_long) {
                    tokens.resize(cfg.max_seq_length);
                    push_ready(validation, std::move(tokens));
                } else {
                    size_t offset = 0;
                    while (offset < tokens.size()) {
                        size_t take = std::min<size_t>(cfg.max_seq_length, tokens.size() - offset);
                        std::vector<int32_t> seq(tokens.begin() + static_cast<std::ptrdiff_t>(offset),
                                                 tokens.begin() + static_cast<std::ptrdiff_t>(offset + take));
                        push_ready(validation, std::move(seq));
                        offset += take;
                    }
                }
            } else {
                push_ready(validation, std::move(tokens));
            }
        }
    }

    void finish() {
        flush_pending(false);
        flush_pending(true);
    }
};

void append_u32_le(std::string& out, uint32_t v) {
    for (int i = 0; i < 4; ++i) out.push_back(static_cast<char>((v >> (i * 8)) & 0xFF));
}

void append_u64_le(std::string& out, uint64_t v) {
    for (int i = 0; i < 8; ++i) out.push_back(static_cast<char>((v >> (i * 8)) & 0xFF));
}

bool read_u64_le(const std::string& data, size_t offset, uint64_t* out) {
    if (offset + 8 > data.size()) return false;
    uint64_t v = 0;
    for (int i = 0; i < 8; ++i) {
        v |= static_cast<uint64_t>(static_cast<unsigned char>(data[offset + static_cast<size_t>(i)]))
             << (i * 8);
    }
    *out = v;
    return true;
}

bool build_binary_stream(const std::vector<TrainingSequence>& seqs, std::string* tokens_out,
                         std::string* offsets_out, uint64_t* token_count) {
    tokens_out->clear();
    offsets_out->clear();
    uint64_t total = 0;
    append_u64_le(*offsets_out, 0);
    for (const TrainingSequence& seq : seqs) {
        for (int32_t id : seq.token_ids) {
            append_u32_le(*tokens_out, static_cast<uint32_t>(id));
            ++total;
        }
        append_u64_le(*offsets_out, total);
    }
    *token_count = total;
    return true;
}

JsonValue handoff_file_record(const std::string& dir, const std::string& name,
                              const std::string& data) {
    JsonValue obj = JsonValue::object();
    obj.set("path", JsonValue(name));
    obj.set("byte_size", JsonValue::unsigned_int(data.size()));
    obj.set("sha256", JsonValue(sha256_hex(data)));
    (void)dir;
    return obj;
}

}  // namespace

bool build_train_handoff(const std::string& corpus_dir, const TokenizerFeed& tokenizer,
                         const TrainHandoffConfig& config, HandoffSplit* out,
                         std::string* error) {
    if (!out) return false;
    if (!validate_train_handoff_config(config, error)) return false;
    CorpusReader reader;
    if (!reader.open(corpus_dir, false, error)) return false;

    HandoffSplit split;
    SplitBuilder builder(config, split);
    bool ok = reader.for_each_chunk(
        [&](const Chunk& chunk) {
            ++split.chunks_seen;
            std::vector<int32_t> ids;
            if (!chunk.token_ids.empty()) {
                ids = chunk.token_ids;
            } else if (!chunk.text.empty()) {
                std::vector<uint32_t> offsets;
                std::string encode_error;
                if (!tokenizer.encode(chunk.text, &ids, &offsets, &encode_error)) {
                    if (error) {
                        *error = "tokenizer failed on chunk " + chunk.id + ": " + encode_error;
                    }
                    return false;
                }
            }
            if (ids.empty()) return true;
            if (config.add_bos && config.bos_token_id >= 0) {
                ids.insert(ids.begin(), config.bos_token_id);
            }
            if (config.append_eos && config.eos_token_id >= 0) {
                ids.push_back(config.eos_token_id);
            }
            bool validation = is_validation_chunk(chunk.id, config);
            builder.append_chunk(std::move(ids), validation);
            return true;
        },
        error);
    if (!ok) return false;
    builder.finish();
    // Attach chunk/doc provenance in order. Because packing concatenates
    // multiple chunks into one sequence, provenance is recorded at the chunk
    // level on the split only when a sequence maps 1:1; we keep a summary in
    // metadata instead and preserve sequence order.
    for (TrainingSequence& seq : split.train) {
        if (seq.chunk_id.empty()) seq.chunk_id = "packed-train";
    }
    for (TrainingSequence& seq : split.validation) {
        if (seq.chunk_id.empty()) seq.chunk_id = "packed-validation";
    }
    *out = std::move(split);
    return true;
}

bool write_train_handoff(const std::string& output_dir, const HandoffSplit& split,
                         const TrainHandoffConfig& config, const std::string& tokenizer_name,
                         uint64_t vocab_size, const std::string& corpus_id,
                         std::string* error) {
    if (!validate_train_handoff_config(config, error)) return false;
    namespace fs = std::filesystem;
    std::error_code ec;
    fs::create_directories(output_dir, ec);
    if (ec) {
        if (error) *error = "cannot create handoff directory: " + ec.message();
        return false;
    }
    std::string train_tokens, train_offsets, val_tokens, val_offsets;
    uint64_t train_token_count = 0, val_token_count = 0;
    build_binary_stream(split.train, &train_tokens, &train_offsets, &train_token_count);
    build_binary_stream(split.validation, &val_tokens, &val_offsets, &val_token_count);

    struct PendingFile {
        std::string name;
        std::string data;
    };
    std::vector<PendingFile> files;
    files.push_back({"train.u32", train_tokens});
    files.push_back({"train.idx", train_offsets});
    files.push_back({"validation.u32", val_tokens});
    files.push_back({"validation.idx", val_offsets});

    JsonValue root = JsonValue::object();
    root.set("schema", JsonValue(kTrainHandoffSchema));
    root.set("format_version", JsonValue(1));
    root.set("corpus_id", JsonValue(corpus_id));
    root.set("tokenizer", JsonValue(tokenizer_name));
    root.set("vocab_size", JsonValue::unsigned_int(vocab_size));
    root.set("max_seq_length", JsonValue(static_cast<int64_t>(config.max_seq_length)));
    root.set("validation_split", JsonValue(config.validation_split));
    root.set("packing", JsonValue(config.packing));
    root.set("truncate_long", JsonValue(config.truncate_long));
    root.set("seed", JsonValue::unsigned_int(config.seed));
    root.set("append_eos", JsonValue(config.append_eos));
    root.set("eos_token_id", JsonValue(static_cast<int64_t>(config.eos_token_id)));
    root.set("add_bos", JsonValue(config.add_bos));
    root.set("bos_token_id", JsonValue(static_cast<int64_t>(config.bos_token_id)));
    root.set("train_sequences", JsonValue::unsigned_int(split.train.size()));
    root.set("validation_sequences", JsonValue::unsigned_int(split.validation.size()));
    root.set("train_tokens", JsonValue::unsigned_int(train_token_count));
    root.set("validation_tokens", JsonValue::unsigned_int(val_token_count));
    root.set("chunks_seen", JsonValue::unsigned_int(split.chunks_seen));
    root.set("chunks_skipped_short", JsonValue::unsigned_int(split.chunks_skipped_short));
    root.set("encoding", JsonValue("int32-le"));
    root.set("offsets_encoding", JsonValue("uint64-le-cumulative"));
    JsonValue file_arr = JsonValue::array();
    for (const PendingFile& f : files) {
        file_arr.push(handoff_file_record(output_dir, f.name, f.data));
    }
    root.set("files", std::move(file_arr));

    for (const PendingFile& f : files) {
        std::string path = (fs::path(output_dir) / f.name).string();
        if (!write_file_atomic(path, f.data, true, error)) return false;
    }
    std::string manifest_path = (fs::path(output_dir) / "handoff.json").string();
    std::string text = root.dump(2);
    text.push_back('\n');
    return write_file_atomic(manifest_path, text, true, error);
}

bool load_train_handoff(const std::string& handoff_dir, HandoffSplit* out, std::string* error) {
    namespace fs = std::filesystem;
    if (!out) return false;
    std::string manifest_text;
    std::string manifest_path = (fs::path(handoff_dir) / "handoff.json").string();
    if (!read_file_binary(manifest_path, &manifest_text, error)) return false;
    JsonValue root;
    std::string parse_error;
    size_t offset = 0;
    if (!JsonValue::parse(manifest_text, &root, &parse_error, &offset)) {
        if (error) *error = "handoff.json parse error: " + parse_error;
        return false;
    }
    if (root.get_string("schema") != kTrainHandoffSchema) {
        if (error) *error = "unsupported handoff schema";
        return false;
    }
    auto load_split = [&](const std::string& prefix, bool validation,
                          std::vector<TrainingSequence>* seqs, uint64_t* token_total) -> bool {
        std::string token_data, offset_data;
        std::string token_path = (fs::path(handoff_dir) / (prefix + ".u32")).string();
        std::string offset_path = (fs::path(handoff_dir) / (prefix + ".idx")).string();
        if (!read_file_binary(token_path, &token_data, error)) return false;
        if (!read_file_binary(offset_path, &offset_data, error)) return false;
        if (token_data.size() % 4 != 0 || offset_data.size() % 8 != 0 || offset_data.size() < 8) {
            if (error) *error = "invalid handoff binary sizes for " + prefix;
            return false;
        }
        size_t seq_count = offset_data.size() / 8 - 1;
        uint64_t total_tokens = 0;
        for (size_t i = 0; i < seq_count; ++i) {
            uint64_t start = 0, end = 0;
            if (!read_u64_le(offset_data, i * 8, &start) ||
                !read_u64_le(offset_data, (i + 1) * 8, &end) || end < start ||
                end * 4 > token_data.size()) {
                if (error) *error = "invalid handoff offsets for " + prefix;
                return false;
            }
            TrainingSequence seq;
            seq.validation = validation;
            seq.chunk_id = validation ? "packed-validation" : "packed-train";
            seq.token_ids.reserve(static_cast<size_t>(end - start));
            for (uint64_t t = start; t < end; ++t) {
                size_t pos = static_cast<size_t>(t * 4);
                uint32_t v = 0;
                for (int b = 0; b < 4; ++b) {
                    v |= static_cast<uint32_t>(
                             static_cast<unsigned char>(token_data[pos + static_cast<size_t>(b)]))
                         << (b * 8);
                }
                seq.token_ids.push_back(static_cast<int32_t>(v));
            }
            total_tokens += seq.token_ids.size();
            seqs->push_back(std::move(seq));
        }
        *token_total = total_tokens;
        return true;
    };
    HandoffSplit split;
    if (!load_split("train", false, &split.train, &split.train_tokens)) return false;
    if (!load_split("validation", true, &split.validation, &split.validation_tokens)) return false;
    split.chunks_seen = root.get_uint("chunks_seen");
    split.chunks_skipped_short = root.get_uint("chunks_skipped_short");
    *out = std::move(split);
    return true;
}

std::vector<std::vector<int32_t>> to_trainer_sequences(const HandoffSplit& split,
                                                       bool validation) {
    const std::vector<TrainingSequence>& src = validation ? split.validation : split.train;
    std::vector<std::vector<int32_t>> out;
    out.reserve(src.size());
    for (const TrainingSequence& seq : src) out.push_back(seq.token_ids);
    return out;
}

bool emit_sequences(const HandoffSplit& split, bool validation,
                    const std::function<bool(const std::vector<int32_t>&)>& consumer,
                    std::string* error) {
    if (!consumer) {
        if (error) *error = "emit_sequences requires a consumer";
        return false;
    }
    const std::vector<TrainingSequence>& src = validation ? split.validation : split.train;
    for (const TrainingSequence& seq : src) {
        if (!consumer(seq.token_ids)) {
            if (error) *error = "sequence consumer stopped emission";
            return false;
        }
    }
    return true;
}

InstantTrainFeed::InstantTrainFeed(HandoffSplit split) : split_(std::move(split)) {}

bool InstantTrainFeed::load(const std::string& handoff_dir, std::string* error) {
    HandoffSplit split;
    if (!load_train_handoff(handoff_dir, &split, error)) return false;
    split_ = std::move(split);
    reset();
    return true;
}

void InstantTrainFeed::reset() {
    train_cursor_ = 0;
    validation_cursor_ = 0;
}

bool InstantTrainFeed::next_train(std::vector<int32_t>* out) {
    if (!out || train_cursor_ >= split_.train.size()) return false;
    *out = split_.train[train_cursor_++].token_ids;
    return true;
}

bool InstantTrainFeed::next_validation(std::vector<int32_t>* out) {
    if (!out || validation_cursor_ >= split_.validation.size()) return false;
    *out = split_.validation[validation_cursor_++].token_ids;
    return true;
}

bool InstantTrainFeed::next_train_batch(size_t batch_size,
                                        std::vector<std::vector<int32_t>>* out) {
    if (!out || batch_size == 0) return false;
    out->clear();
    out->reserve(batch_size);
    while (out->size() < batch_size && train_cursor_ < split_.train.size()) {
        out->push_back(split_.train[train_cursor_++].token_ids);
    }
    return !out->empty();
}

bool InstantTrainFeed::next_validation_batch(size_t batch_size,
                                             std::vector<std::vector<int32_t>>* out) {
    if (!out || batch_size == 0) return false;
    out->clear();
    out->reserve(batch_size);
    while (out->size() < batch_size && validation_cursor_ < split_.validation.size()) {
        out->push_back(split_.validation[validation_cursor_++].token_ids);
    }
    return !out->empty();
}

size_t InstantTrainFeed::remaining_train() const {
    return split_.train.size() - train_cursor_;
}

size_t InstantTrainFeed::remaining_validation() const {
    return split_.validation.size() - validation_cursor_;
}

}  // namespace qwan::pipeline
