#pragma once

#include "json.hpp"
#include "types.hpp"

#include <cstdint>
#include <map>
#include <string>
#include <string_view>
#include <vector>

namespace qwan::pipeline {

// Raw/cleaned document model. `text` starts as parsed raw text and is replaced
// by the cleaned text after the Clean stage. Metadata is preserved verbatim as
// string key/value pairs (scalar JSON values are stringified deterministically).
struct Document {
    std::string id;
    std::string kind = "document";  // document | qa | trace | text
    std::string source;
    std::string title;
    std::string question;
    std::string answer;
    std::string category;
    std::string language;
    std::string text;
    std::string content_hash;
    std::map<std::string, std::string> metadata;
    uint64_t source_line = 0;
    uint64_t source_byte_offset = 0;
    uint64_t token_count = 0;
    double quality = 0.0;
    std::vector<std::string> quality_reasons;
};

// Chunk model persisted into corpus shards. `char_start`/`char_end` index the
// cleaned document text (bytes); `token_start`/`token_end` index the tokenizer
// feed sequence. `token_ids` is populated only when corpus.store_token_ids is
// enabled and a tokenizer feed is attached.
struct Chunk {
    std::string id;
    std::string doc_id;
    uint32_t ordinal = 0;
    std::string text;
    std::string hash;
    uint32_t token_count = 0;
    uint64_t char_start = 0;
    uint64_t char_end = 0;
    uint32_t token_start = 0;
    uint32_t token_end = 0;
    double quality = 0.0;
    std::string source;
    std::string title;
    std::string language;
    std::string category;
    std::map<std::string, std::string> metadata;
    std::vector<int32_t> token_ids;
};

struct CleanConfig {
    bool strip_html = true;
    bool normalize_whitespace = true;
    bool drop_control_chars = true;
    bool drop_boilerplate_lines = true;
    bool dedupe_repeated_lines = true;
    bool ensure_utf8 = true;
    bool normalize_crlf = true;
    bool lowercase = false;
    size_t min_line_chars = 0;
    size_t max_repeated_line_drops = 0;  // 0 = unlimited
    std::vector<std::string> boilerplate_substrings = {
        "javascript is disabled", "enable javascript", "accept cookies",
        "cookie policy", "subscribe to our newsletter", "all rights reserved",
        "advertisement", "share this article", "click here to",
        "sign in to continue", "skip to main content", "lorem ipsum dolor sit amet",
        "we use cookies", "privacy policy", "terms of service",
    };
};

struct CleanStats {
    uint64_t input_bytes = 0;
    uint64_t output_bytes = 0;
    uint64_t invalid_utf8_replaced = 0;
    uint64_t control_chars_removed = 0;
    uint64_t boilerplate_lines_removed = 0;
    uint64_t duplicate_lines_removed = 0;
    bool html_stripped = false;
};

// Parsing: accepts scraped document JSON, QA/trace JSON, arrays of documents,
// HTML, Markdown and plain text. JSONL streaming is driven by the pipeline.
bool parse_document_json(const JsonValue& value, const std::string& source_path,
                         Document* out, std::string* error = nullptr);
bool parse_document_json_string(std::string_view json, const std::string& source_path,
                                std::vector<Document>* out, std::string* error = nullptr);
bool parse_document_text_blob(std::string_view blob, const std::string& source_path,
                              const std::string& extension, std::vector<Document>* out,
                              std::string* error = nullptr);

// Cleaning is deterministic and byte-oriented; it safely handles malformed
// UTF-8 and never splits a code point.
std::string clean_text(std::string_view input, const CleanConfig& config,
                       CleanStats* stats = nullptr);
void finalize_document(Document* doc, const CleanConfig& config, CleanStats* stats = nullptr);

std::string compute_document_id(const Document& doc);
std::string compute_chunk_id(const std::string& doc_id, uint32_t ordinal,
                             const std::string& text);

// Chunk JSON serialization helpers shared by the corpus writer/reader.
JsonValue chunk_to_json(const Chunk& chunk, bool include_text, bool include_token_ids);
bool chunk_from_json(const JsonValue& value, Chunk* out, std::string* error = nullptr);

}  // namespace qwan::pipeline
