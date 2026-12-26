#pragma once

// Structured scrape output for ingestion by A31 (chunker/corpus/training).
// Serializes as deterministic JSON or JSONL with both rich structured fields
// and the legacy flat fields used by existing scraped-document corpora.

#include "dedup.hpp"
#include "extract.hpp"
#include "quality.hpp"

#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan::scrape {

inline constexpr const char* kScrapeDocumentSchema = "qwan.scrape.document.v1";

struct ChunkOptions {
    std::size_t max_chars = 1200;
    std::size_t min_chars = 80;
    std::size_t overlap_chars = 120;
    std::size_t max_chunks = 0;  // 0 = unlimited
    bool prefer_sentence_boundary = true;
};

struct DocumentChunk {
    std::size_t index = 0;
    std::size_t start_char = 0;  // byte offset in document text (UTF-8 safe)
    std::size_t end_char = 0;
    std::string text;
    std::size_t char_count = 0;  // UTF-8 code points
    std::size_t word_count = 0;
    std::string sha256;
    std::string id;  // "<document_id>#c<index>"
};

struct DocumentFields {
    std::string id;
    std::string requested_url;
    std::string final_url;
    std::string canonical_url;
    std::string source_url;
    std::string content_type;
    int http_status = 0;
    std::string title;
    std::string description;
    std::string author;
    std::string site_name;
    std::string language;
    std::string published_at;
    std::string format;
    std::string encoding;
    std::string encoding_source;
    bool encoding_fallback = false;
    std::size_t encoding_replacements = 0;
    std::int64_t fetched_at = 0;  // unix seconds (0 if unknown)
    bool truncated = false;
    bool body_decompressed = false;
    bool body_truncated = false;
    std::vector<std::string> redirect_chain;
    std::map<std::string, std::string> metadata;
    std::vector<std::string> headings;
    std::vector<HtmlLink> links;
    std::vector<std::string> warnings;
    std::string format_error;
};

struct StructuredDocument {
    std::string schema = kScrapeDocumentSchema;
    std::string id;
    std::string requested_url;
    std::string final_url;
    std::string canonical_url;
    std::string source_url;
    std::string content_type;
    int http_status = 0;

    std::string title;
    std::string description;
    std::string author;
    std::string site_name;
    std::string language;
    std::string published_at;

    std::string format;  // "html", "pdf", "docx", "text", "unknown"
    std::string text;    // selected content text
    std::string full_text;
    bool has_full_text = false;

    std::string encoding;
    std::string encoding_source;
    bool encoding_fallback = false;
    std::size_t encoding_replacements = 0;

    std::int64_t fetched_at = 0;
    bool truncated = false;
    bool body_decompressed = false;
    bool body_truncated = false;

    std::map<std::string, std::string> metadata;
    std::vector<std::string> headings;
    std::vector<HtmlLink> links;
    std::vector<std::string> warnings;
    std::string format_error;
    std::vector<std::string> redirect_chain;

    std::size_t char_count = 0;
    std::size_t word_count = 0;
    std::size_t link_count = 0;

    // Content fingerprints (of full raw content bytes and selected text).
    std::string content_sha256;  // raw bytes hash (set by pipeline when known)
    std::string text_sha256;     // raw selected-text hash
    std::string normalized_sha256;
    uint64_t simhash = 0;
    std::vector<uint32_t> minhash;

    QualityReport quality;
    bool has_quality = false;

    std::vector<DocumentChunk> chunks;
};

// Splits text into UTF-8-safe chunks preferring paragraph/sentence boundaries,
// with optional overlap and a minimum length for non-final chunks.
std::vector<DocumentChunk> chunk_text(const std::string& text,
                                      const std::string& document_id,
                                      const ChunkOptions& options = ChunkOptions());

// Fills char_count/word_count/link_count and chunks from text and fields.
void finalize_document(StructuredDocument& document,
                       const ChunkOptions& chunk_options = ChunkOptions());

std::string json_escape_string(const std::string& value);
std::string format_json_double(double value);

// Deterministic JSON (pretty=true adds two-space indentation/newlines for
// inspection; pretty=false is compact single-line JSON).
std::string document_to_json(const StructuredDocument& document, bool pretty = false);
std::string document_to_jsonl(const StructuredDocument& document);
std::string documents_to_jsonl(const std::vector<StructuredDocument>& documents);

// Legacy flat A31/corpus shape (kind/title/question/answer/context/category/
// source/language). Mirrors config/dataset/scraped/docs/*.json.
std::string document_to_legacy_json(const StructuredDocument& document,
                                    bool pretty = false);

}  // namespace qwan::scrape
