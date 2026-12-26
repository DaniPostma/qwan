#pragma once

// Safe, dependency-free PDF text extractor.
//
// Supports uncompressed and FlateDecode streams (via the bundled inflate),
// ASCIIHexDecode, ASCII85Decode, RunLengthDecode, object streams (/ObjStm),
// page-tree traversal with inherited resources, ToUnicode CMaps, and common
// text-showing operators (Tj, TJ, ', "). Encrypted PDFs and unsupported
// image/compression filters are reported cleanly rather than guessed at.

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::scrape {

struct PdfExtractOptions {
    std::size_t max_input_bytes = 64 * 1024 * 1024;
    std::size_t max_stream_bytes = 16 * 1024 * 1024;
    std::size_t max_decompressed_total = 64 * 1024 * 1024;
    std::size_t max_output_chars = 4 * 1024 * 1024;
    std::size_t max_objects = 200000;
    std::size_t max_pages = 10000;
};

struct PdfExtractResult {
    bool ok = false;
    std::string error;
    std::string text;
    std::string title;
    std::string author;
    std::string subject;
    int page_count = 0;
    int pages_with_text = 0;
    bool encrypted = false;
    bool truncated = false;
    std::vector<std::string> warnings;
};

PdfExtractResult extract_pdf_text(const uint8_t* data, std::size_t size,
                                 const PdfExtractOptions& options = PdfExtractOptions());
PdfExtractResult extract_pdf_text(const std::string& bytes,
                                 const PdfExtractOptions& options = PdfExtractOptions());

}  // namespace qwan::scrape
