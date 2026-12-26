#pragma once

// Encoding detection (BOM, HTTP hint, HTML/XML meta) and conversion to UTF-8.
// Supported source encodings: UTF-8, UTF-16LE/BE, UTF-32LE/BE, windows-1252
// (which also covers latin1/iso-8859-1/us-ascii labels as browsers do).
// Unsupported declared labels fall back to UTF-8 validation or windows-1252
// and are reported via DecodedText::fallback.

#include <cstddef>
#include <cstdint>
#include <string>

namespace qwan::scrape {

struct DecodedText {
    std::string utf8;
    std::string encoding;   // normalized encoding actually used
    std::string source;     // "bom", "http", "meta", "utf8-validate", "fallback"
    bool had_bom = false;
    bool fallback = false;  // declared label was unsupported or absent fallback
    std::size_t replacement_count = 0;
};

bool is_valid_utf8(const uint8_t* data, std::size_t size,
                   std::size_t* first_invalid = nullptr);
bool is_valid_utf8(const std::string& text,
                   std::size_t* first_invalid = nullptr);

// Replaces malformed UTF-8 sequences with U+FFFD.
std::string sanitize_utf8(const std::string& input,
                          std::size_t* replacement_count = nullptr);

// Encodes a Unicode scalar value as UTF-8; invalid values become U+FFFD.
std::string encode_utf8(uint32_t codepoint);

// Lower-cases/aliases an encoding label ("UTF8" -> "utf-8", "latin1" ->
// "windows-1252", ...). Returns "" for empty/unknown labels.
std::string normalize_encoding_label(const std::string& label);
bool encoding_supported(const std::string& normalized);

// Returns "utf-8", "utf-16le", "utf-16be", "utf-32le", "utf-32be" or "".
std::string detect_bom_encoding(const uint8_t* data, std::size_t size,
                                std::size_t* bom_length = nullptr);

// Scans the first scan_limit bytes for <meta charset>, <meta http-equiv=
// content-type content="...charset=...">, or <?xml ... encoding="...">.
// Returns a normalized label or "".
std::string sniff_html_charset(const uint8_t* data, std::size_t size,
                               std::size_t scan_limit = 8192);

// Converts bytes in a declared encoding to UTF-8. Unsupported encodings return
// an empty string and set *replacements to 0.
std::string convert_to_utf8(const uint8_t* data, std::size_t size,
                            const std::string& encoding,
                            std::size_t* replacement_count = nullptr);

// Full detection + conversion pipeline. charset_hint is typically the HTTP
// Content-Type charset parameter; BOM takes precedence over everything.
DecodedText decode_bytes(const uint8_t* data, std::size_t size,
                         const std::string& charset_hint = "");
DecodedText decode_bytes(const std::string& bytes,
                         const std::string& charset_hint = "");

}  // namespace qwan::scrape
