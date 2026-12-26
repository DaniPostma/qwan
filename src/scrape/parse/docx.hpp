#pragma once

// Safe DOCX (Office Open XML) text extractor.
//
// Parses the ZIP container directly (stored + raw-DEFLATE entries via the
// bundled inflate) and walks word/document.xml without a general XML DOM.
// Repositories are validated against size, entry-count and CRC limits; ZIP64
// and encrypted entries are rejected cleanly.

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::scrape {

struct DocxExtractOptions {
    std::size_t max_entries = 2048;
    std::size_t max_entry_uncompressed = 32 * 1024 * 1024;
    std::size_t max_total_uncompressed = 64 * 1024 * 1024;
    std::size_t max_text_chars = 4 * 1024 * 1024;
    bool include_footnotes = true;
    bool include_headers_footers = false;
};

struct DocxExtractResult {
    bool ok = false;
    std::string error;
    std::string text;
    std::string title;
    std::string author;
    std::string created;
    std::string modified;
    bool truncated = false;
    std::vector<std::string> warnings;
};

DocxExtractResult extract_docx_text(const uint8_t* data, std::size_t size,
                                    const DocxExtractOptions& options = DocxExtractOptions());
DocxExtractResult extract_docx_text(const std::string& bytes,
                                    const DocxExtractOptions& options = DocxExtractOptions());

}  // namespace qwan::scrape
