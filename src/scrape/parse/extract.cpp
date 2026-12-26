#include "extract.hpp"

#include "../fetch/http.hpp"
#include "encoding.hpp"

#include <algorithm>
#include <cctype>
#include <cstring>
#include <string>

namespace qwan::scrape {
namespace {

std::string lower_str(const std::string& s) {
    std::string out = s;
    for (char& c : out) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return out;
}

bool has_suffix_ci(const std::string& s, const std::string& suffix) {
    if (suffix.size() > s.size()) return false;
    std::string tail = lower_str(s.substr(s.size() - suffix.size()));
    return tail == suffix;
}

bool looks_like_html(const uint8_t* data, std::size_t size) {
    std::size_t limit = std::min<std::size_t>(size, 1024);
    std::string head;
    head.reserve(limit);
    for (std::size_t i = 0; i < limit; ++i) {
        char c = static_cast<char>(data[i]);
        if (c == '\0') break;
        head.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(c))));
    }
    // Strip UTF-8 BOM text if decoded as chars.
    if (head.compare(0, 3, "\xEF\xBB\xBF") == 0) head = head.substr(3);
    std::size_t start = 0;
    while (start < head.size() && (head[start] == ' ' || head[start] == '\t' ||
                                   head[start] == '\r' || head[start] == '\n')) {
        ++start;
    }
    if (start > 0) head = head.substr(start);
    if (head.compare(0, 15, "<!doctype html") == 0) return true;
    if (head.compare(0, 5, "<html") == 0 || head.compare(0, 6, "<head") == 0 ||
        head.compare(0, 6, "<body") == 0) {
        return true;
    }
    if (head.find("<html") != std::string::npos &&
        (head.find("<head") != std::string::npos ||
         head.find("<body") != std::string::npos ||
         head.find("<title") != std::string::npos)) {
        return true;
    }
    return false;
}

bool looks_like_text(const uint8_t* data, std::size_t size) {
    if (size == 0) return true;
    std::size_t sample = std::min<std::size_t>(size, 4096);
    std::size_t controls = 0;
    for (std::size_t i = 0; i < sample; ++i) {
        uint8_t c = data[i];
        if (c == 0) return false;
        if (c < 0x09 || (c > 0x0D && c < 0x20) || c == 0x7F) ++controls;
    }
    return controls * 20 < sample;
}

bool url_has_ext(const std::string& url, const char* ext) {
    std::string u = url;
    std::size_t q = u.find_first_of("?#");
    if (q != std::string::npos) u = u.substr(0, q);
    return has_suffix_ci(u, ext);
}

}  // namespace

const char* format_name(DocumentFormat format) {
    switch (format) {
        case DocumentFormat::Html: return "html";
        case DocumentFormat::Pdf: return "pdf";
        case DocumentFormat::Docx: return "docx";
        case DocumentFormat::Text: return "text";
        default: return "unknown";
    }
}

DocumentFormat detect_format(const std::string& bytes,
                             const std::string& content_type,
                             const std::string& url) {
    const uint8_t* data = reinterpret_cast<const uint8_t*>(bytes.data());
    std::size_t size = bytes.size();
    fetch::ContentType ct = fetch::parse_content_type(content_type);
    std::string mt = ct.media_type;

    // Binary magics take priority over a missing/misleading text/plain header.
    if (size >= 5 && std::memcmp(data, "%PDF-", 5) == 0) return DocumentFormat::Pdf;
    if (size >= 1024) {
        std::size_t limit = std::min<std::size_t>(size, 1024);
        for (std::size_t i = 0; i + 5 <= limit; ++i) {
            if (std::memcmp(data + i, "%PDF-", 5) == 0) return DocumentFormat::Pdf;
        }
    }
    if (size >= 4 && data[0] == 'P' && data[1] == 'K' && data[2] == 3 && data[3] == 4) {
        bool docx_hint = mt ==
                         "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
        if (!docx_hint) docx_hint = url_has_ext(url, ".docx");
        if (!docx_hint && bytes.find("word/document.xml") != std::string::npos) {
            docx_hint = true;
        }
        if (docx_hint) return DocumentFormat::Docx;
        // Only treat as DOCX if the archive visibly contains Word parts.
        if (bytes.find("word/") != std::string::npos) return DocumentFormat::Docx;
    }
    if (mt == "application/pdf") return DocumentFormat::Pdf;
    if (ct.is_docx()) return DocumentFormat::Docx;
    if (mt == "application/xhtml+xml" || mt == "text/html") return DocumentFormat::Html;
    if (url_has_ext(url, ".pdf")) return DocumentFormat::Pdf;
    if (url_has_ext(url, ".docx")) return DocumentFormat::Docx;
    if (url_has_ext(url, ".html") || url_has_ext(url, ".htm") ||
        url_has_ext(url, ".xhtml")) {
        return DocumentFormat::Html;
    }
    if (looks_like_html(data, size)) return DocumentFormat::Html;
    if (ct.is_text()) return DocumentFormat::Text;
    if (mt.empty() || mt == "application/octet-stream" ||
        mt == "binary/octet-stream") {
        if (looks_like_text(data, size)) return DocumentFormat::Text;
    }
    return DocumentFormat::Unknown;
}

ExtractedContent extract_content(const uint8_t* data, std::size_t size,
                                 const std::string& content_type,
                                 const std::string& base_url,
                                 const ExtractOptions& options) {
    ExtractedContent out;
    if (data == nullptr) data = reinterpret_cast<const uint8_t*>("");
    std::string raw(reinterpret_cast<const char*>(data), size);
    DocumentFormat format = detect_format(raw, content_type, base_url);
    out.format = format_name(format);
    fetch::ContentType ct = fetch::parse_content_type(content_type);

    if (format == DocumentFormat::Unknown) {
        out.ok = false;
        out.error = "unsupported content type or format: " +
                    (ct.media_type.empty() ? std::string("(unknown)") : ct.media_type);
        return out;
    }

    if (format == DocumentFormat::Html) {
        std::string hint = options.charset_hint.empty() ? ct.charset
                                                        : options.charset_hint;
        DecodedText decoded = decode_bytes(data, size, hint);
        out.encoding = decoded.encoding;
        out.encoding_source = decoded.source;
        out.encoding_fallback = decoded.fallback;
        out.encoding_replacements = decoded.replacement_count;
        HtmlParseResult parsed = parse_html(decoded.utf8, options.html, base_url);
        out.ok = parsed.ok;
        out.error = parsed.error;
        out.title = parsed.title;
        out.description = parsed.description;
        out.language = parsed.lang;
        out.canonical_url = parsed.canonical_url;
        out.site_name = parsed.site_name;
        out.metadata = parsed.meta;
        if (!parsed.charset_declared.empty()) {
            out.metadata["charset_declared"] = parsed.charset_declared;
        }
        out.metadata["encoding_source"] = decoded.source;
        if (decoded.fallback) out.metadata["encoding_fallback"] = "true";
        out.headings = parsed.headings;
        out.links = parsed.links;
        out.link_text_chars = parsed.link_text_chars;
        out.full_text = parsed.text;
        out.text = options.prefer_main_content && !parsed.main_text.empty()
                       ? parsed.main_text
                       : parsed.text;
        out.truncated = parsed.truncated;
        if (parsed.truncated) out.warnings.push_back("HTML parsing hit node/depth limit");
        if (decoded.replacement_count > 0) {
            out.warnings.push_back("replaced " +
                                   std::to_string(decoded.replacement_count) +
                                   " malformed source bytes during decoding");
        }
        if (parsed.main_text.empty() && parsed.text.empty()) {
            out.warnings.push_back("no readable text extracted from HTML");
        }
        return out;
    }

    if (format == DocumentFormat::Pdf) {
        PdfExtractResult pdf = extract_pdf_text(data, size, options.pdf);
        out.ok = pdf.ok;
        out.error = pdf.error;
        out.format_error = pdf.error;
        out.title = pdf.title;
        out.author = pdf.author;
        out.description = pdf.subject;
        out.encoding = "binary";
        out.text = pdf.text;
        out.full_text = pdf.text;
        out.truncated = pdf.truncated;
        out.warnings = pdf.warnings;
        if (!pdf.title.empty()) out.metadata["title"] = pdf.title;
        if (!pdf.author.empty()) out.metadata["author"] = pdf.author;
        if (!pdf.subject.empty()) out.metadata["subject"] = pdf.subject;
        out.metadata["pdf_pages"] = std::to_string(pdf.page_count);
        out.metadata["pdf_pages_with_text"] = std::to_string(pdf.pages_with_text);
        if (pdf.encrypted) out.metadata["encrypted"] = "true";
        return out;
    }

    if (format == DocumentFormat::Docx) {
        DocxExtractResult docx = extract_docx_text(data, size, options.docx);
        out.ok = docx.ok;
        out.error = docx.error;
        out.format_error = docx.error;
        out.title = docx.title;
        out.author = docx.author;
        out.encoding = "utf-8";
        out.text = docx.text;
        out.full_text = docx.text;
        out.truncated = docx.truncated;
        out.warnings = docx.warnings;
        if (!docx.title.empty()) out.metadata["title"] = docx.title;
        if (!docx.author.empty()) out.metadata["author"] = docx.author;
        if (!docx.created.empty()) out.metadata["created"] = docx.created;
        if (!docx.modified.empty()) out.metadata["modified"] = docx.modified;
        return out;
    }

    // Plain text / JSON / XML / other textual payloads.
    std::string hint = options.charset_hint.empty() ? ct.charset
                                                    : options.charset_hint;
    DecodedText decoded = decode_bytes(data, size, hint);
    out.encoding = decoded.encoding;
    out.encoding_source = decoded.source;
    out.encoding_fallback = decoded.fallback;
    out.encoding_replacements = decoded.replacement_count;
    out.text = normalize_html_text(decoded.utf8);
    out.full_text = out.text;
    if (out.text.size() > options.max_plain_text_chars) {
        out.text.resize(options.max_plain_text_chars);
        out.full_text = out.text;
        out.truncated = true;
        out.warnings.push_back("plain text truncated at max_plain_text_chars");
    }
    out.ok = true;
    if (decoded.replacement_count > 0) {
        out.warnings.push_back("replaced " + std::to_string(decoded.replacement_count) +
                               " malformed source bytes during decoding");
    }
    return out;
}

ExtractedContent extract_content(const std::string& bytes,
                                 const std::string& content_type,
                                 const std::string& base_url,
                                 const ExtractOptions& options) {
    return extract_content(reinterpret_cast<const uint8_t*>(bytes.data()),
                           bytes.size(), content_type, base_url, options);
}

}  // namespace qwan::scrape
