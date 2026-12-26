#include "chunker.hpp"

#include <algorithm>
#include <cctype>

namespace qwan::pipeline {

bool validate_chunk_config(const ChunkConfig& c, std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return false;
    };
    if (c.max_chars == 0) return fail("chunk.max_chars must be > 0");
    if (c.max_tokens == 0 && c.max_chars == 0) return fail("chunk.max_tokens or max_chars required");
    if (c.min_chars > c.max_chars) return fail("chunk.min_chars must be <= max_chars");
    if (c.min_tokens > c.max_tokens && c.max_tokens > 0) {
        return fail("chunk.min_tokens must be <= max_tokens");
    }
    if (c.overlap_chars >= c.max_chars) {
        return fail("chunk.overlap_chars must be < max_chars");
    }
    if (c.max_tokens > 0 && c.overlap_tokens >= c.max_tokens) {
        return fail("chunk.overlap_tokens must be < max_tokens");
    }
    return true;
}

namespace {

bool is_space_char(char c) {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' || c == '\v';
}

bool is_sentence_end_char(char c) {
    return c == '.' || c == '!' || c == '?' || c == ';' || c == '\n';
}

bool ends_at_natural_boundary(std::string_view text, size_t pos) {
    if (pos == 0 || pos > text.size()) return false;
    size_t i = pos;
    while (i > 0 && (text[i - 1] == ' ' || text[i - 1] == '\t' || text[i - 1] == '\r')) --i;
    if (i == 0) return false;
    char c = text[i - 1];
    if (c == '"' || c == '\'' || c == ')' || c == ']' || c == '}') {
        if (i >= 2) c = text[i - 2];
    }
    if (c == '\n') return true;
    if (!is_sentence_end_char(c)) return false;
    // Require whitespace/end after punctuation for sentence boundaries.
    if (pos >= text.size()) return true;
    char next = text[pos];
    return is_space_char(next) || next == '"' || next == '\'' || next == ')' || next == ']';
}

}  // namespace

std::vector<Chunk> chunk_document(const Document& doc, const ChunkConfig& config,
                                  const TokenizerFeed* tokenizer, std::string* error) {
    std::vector<Chunk> chunks;
    if (!validate_chunk_config(config, error)) return chunks;
    const std::string& text = doc.text;
    if (text.empty()) return chunks;

    std::vector<int32_t> doc_ids;
    std::vector<uint32_t> raw_offsets;
    bool have_offsets = false;
    uint32_t token_count = 0;
    bool used_feed = false;

    if (tokenizer && config.token_aware) {
        std::string encode_error;
        if (tokenizer->encode(text, &doc_ids, &raw_offsets, &encode_error)) {
            token_count = static_cast<uint32_t>(doc_ids.size());
            used_feed = true;
            if (tokenizer->token_offsets_supported() &&
                raw_offsets.size() == doc_ids.size() + 1 && raw_offsets.front() == 0 &&
                raw_offsets.back() == text.size()) {
                bool monotonic = true;
                for (size_t i = 1; i < raw_offsets.size(); ++i) {
                    if (raw_offsets[i] < raw_offsets[i - 1]) {
                        monotonic = false;
                        break;
                    }
                }
                if (monotonic) have_offsets = true;
            }
        }
    }

    // Build token byte-offset table of length token_count + 1. Every entry is a
    // safe UTF-8 boundary even if a hook returned byte positions inside code
    // points; such unsafe entries are rounded down to the nearest boundary.
    std::vector<size_t> off;
    if (used_feed && have_offsets) {
        off.resize(raw_offsets.size());
        size_t prev = 0;
        for (size_t i = 0; i < raw_offsets.size(); ++i) {
            size_t pos = std::min<size_t>(raw_offsets[i], text.size());
            pos = utf8_floor_boundary(text, pos);
            if (pos < prev) pos = prev;
            off[i] = pos;
            prev = pos;
        }
        off.front() = 0;
        off.back() = text.size();
    } else if (used_feed) {
        // No usable offsets: distribute token boundaries proportionally across
        // the text, snapped to UTF-8 boundaries.
        off.resize(static_cast<size_t>(token_count) + 1);
        size_t prev = 0;
        for (uint32_t i = 0; i < token_count; ++i) {
            size_t approx = static_cast<size_t>(
                (static_cast<uint64_t>(text.size()) * i) / (token_count ? token_count : 1));
            size_t pos = utf8_floor_boundary(text, approx);
            if (pos < prev) pos = prev;
            off[i] = pos;
            prev = pos;
        }
        off[token_count] = text.size();
    } else {
        // Byte fallback: one logical token per byte, char limits still apply.
        token_count = static_cast<uint32_t>(text.size());
        off.resize(static_cast<size_t>(token_count) + 1);
        for (size_t i = 0; i <= text.size(); ++i) off[i] = i;
    }

    if (token_count == 0 || off.size() < 2) return chunks;

    uint32_t tok_start = 0;
    uint32_t ordinal = 0;
    const uint32_t max_tokens = config.max_tokens;
    const uint32_t min_tokens = config.min_tokens;
    const uint32_t overlap_tokens = config.overlap_tokens;

    while (tok_start < token_count) {
        if (config.max_chunks_per_doc > 0 && ordinal >= config.max_chunks_per_doc) break;
        const size_t start_byte = off[tok_start];
        uint32_t tok_end = tok_start;
        size_t end_byte = start_byte;

        while (tok_end < token_count) {
            if (max_tokens > 0 && tok_end - tok_start >= max_tokens) break;
            size_t next_end = off[tok_end + 1];
            if (next_end < end_byte) next_end = end_byte;
            if (config.max_chars > 0 && tok_end > tok_start &&
                next_end - start_byte > config.max_chars) {
                break;
            }
            end_byte = next_end;
            ++tok_end;
        }
        if (tok_end <= tok_start) tok_end = tok_start + 1;

        // Snap the end backward to a sentence/line boundary when it does not
        // make the chunk too small.
        if (config.prefer_sentence_boundary && tok_end < token_count &&
            tok_end > tok_start + 1) {
            uint32_t min_k = tok_start + 1;
            if (min_tokens > 0 && min_tokens < tok_end - tok_start) {
                min_k = std::max(min_k, tok_start + min_tokens);
            }
            if (config.min_chars > 0) {
                size_t min_byte = start_byte + std::min(config.min_chars, config.max_chars / 2);
                while (min_k < tok_end && off[min_k] < min_byte) ++min_k;
            }
            uint32_t span = tok_end - tok_start;
            uint32_t limit_k = tok_start + (span * 2) / 3;
            if (limit_k < min_k) limit_k = min_k;
            uint32_t best = tok_end;
            for (uint32_t k = tok_end; k > limit_k; --k) {
                if (ends_at_natural_boundary(text, off[k])) {
                    best = k;
                    break;
                }
            }
            if (best < tok_end && best > tok_start) {
                tok_end = best;
                end_byte = off[tok_end];
            }
        }

        size_t byte_start = off[tok_start];
        size_t byte_end = off[tok_end];
        byte_start = std::min(byte_start, text.size());
        byte_end = std::min(byte_end, text.size());
        // Ensure safe UTF-8 slicing and trim surrounding whitespace.
        byte_start = utf8_ceil_boundary(text, byte_start);
        byte_end = utf8_floor_boundary(text, byte_end);
        while (byte_start < byte_end && is_space_char(text[byte_start])) ++byte_start;
        while (byte_end > byte_start && is_space_char(text[byte_end - 1])) --byte_end;
        byte_start = utf8_ceil_boundary(text, byte_start);
        byte_end = utf8_floor_boundary(text, byte_end);

        if (byte_end > byte_start) {
            Chunk chunk;
            chunk.doc_id = doc.id;
            chunk.ordinal = ordinal;
            chunk.text = text.substr(byte_start, byte_end - byte_start);
            chunk.hash = sha256_hex(chunk.text);
            chunk.char_start = byte_start;
            chunk.char_end = byte_end;
            chunk.token_start = tok_start;
            chunk.token_end = tok_end;
            chunk.source = doc.source;
            chunk.title = doc.title;
            chunk.language = doc.language;
            chunk.category = doc.category;
            chunk.metadata = doc.metadata;

            if (tokenizer) {
                std::vector<int32_t> chunk_ids;
                std::vector<uint32_t> chunk_offsets;
                std::string encode_error;
                if (tokenizer->encode(chunk.text, &chunk_ids, &chunk_offsets, &encode_error)) {
                    chunk.token_ids = std::move(chunk_ids);
                    chunk.token_count = static_cast<uint32_t>(chunk.token_ids.size());
                } else if (used_feed && have_offsets && tok_end <= doc_ids.size()) {
                    chunk.token_ids.assign(doc_ids.begin() + tok_start, doc_ids.begin() + tok_end);
                    chunk.token_count = static_cast<uint32_t>(chunk.token_ids.size());
                } else {
                    chunk.token_count = tok_end - tok_start;
                }
            } else {
                chunk.token_count = tok_end - tok_start;
            }
            chunk.id = compute_chunk_id(doc.id, ordinal, chunk.text);
            chunks.push_back(std::move(chunk));
            ++ordinal;
        }

        if (tok_end >= token_count) break;
        uint32_t next_start = tok_end;
        if (overlap_tokens > 0 && tok_end > tok_start + overlap_tokens) {
            next_start = tok_end - overlap_tokens;
        } else if (overlap_tokens > 0) {
            next_start = tok_start + 1;
        }
        if (config.overlap_chars > 0) {
            while (next_start < tok_end &&
                   off[tok_end] - off[next_start] > config.overlap_chars) {
                ++next_start;
            }
            if (next_start >= tok_end) next_start = tok_end;
        }
        if (next_start <= tok_start) next_start = tok_start + 1;
        if (next_start > tok_end) next_start = tok_end;
        tok_start = next_start;
    }

    return chunks;
}

}  // namespace qwan::pipeline
