#pragma once

// Format detection + extraction dispatcher for raw fetched bytes:
// HTML, PDF, DOCX and plain text. Produces ExtractedContent ready for the
// document assembler / A31 pipeline.

#include "docx.hpp"
#include "html.hpp"
#include "pdf.hpp"

#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace qwan::scrape {

enum class DocumentFormat { Unknown, Html, Pdf, Docx, Text };

struct ExtractOptions {
    HtmlParseOptions html;
    PdfExtractOptions pdf;
    DocxExtractOptions docx;
    std::string charset_hint;  // overrides Content-Type charset when non-empty
    bool prefer_main_content = true;
    std::size_t max_plain_text_chars = 4 * 1024 * 1024;
};

struct ExtractedContent {
    bool ok = false;
    std::string error;
    std::string format;  // "html", "pdf", "docx", "text"
    std::string title;
    std::string description;
    std::string author;
    std::string language;
    std::string canonical_url;
    std::string site_name;
    std::string published_at;
    std::string encoding;
    std::string encoding_source;
    bool encoding_fallback = false;
    std::size_t encoding_replacements = 0;

    std::string text;       // selected (usually main) text
    std::string full_text;  // boilerplate-stripped full text for HTML
    std::string format_error;
    std::map<std::string, std::string> metadata;
    std::vector<std::string> headings;
    std::vector<HtmlLink> links;
    std::size_t link_text_chars = 0;
    std::vector<std::string> warnings;
    bool truncated = false;
};

const char* format_name(DocumentFormat format);

DocumentFormat detect_format(const std::string& bytes,
                             const std::string& content_type,
                             const std::string& url = "");

// Extracts content from raw bytes. content_type may be empty; base_url is used
// to resolve links/canonical URLs. charset_hint in options overrides the
// charset parameter parsed from content_type.
ExtractedContent extract_content(const uint8_t* data, std::size_t size,
                                 const std::string& content_type,
                                 const std::string& base_url = "",
                                 const ExtractOptions& options = ExtractOptions());
ExtractedContent extract_content(const std::string& bytes,
                                 const std::string& content_type,
                                 const std::string& base_url = "",
                                 const ExtractOptions& options = ExtractOptions());

}  // namespace qwan::scrape
