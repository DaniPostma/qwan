#include "encoding.hpp"

#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <string>
#include <vector>

namespace qwan::scrape {
namespace {

char lower_ascii(char c) {
    return (c >= 'A' && c <= 'Z') ? static_cast<char>(c - 'A' + 'a') : c;
}
std::string lower_str(const std::string& s) {
    std::string out = s;
    for (char& c : out) c = lower_ascii(c);
    return out;
}
std::string trim(const std::string& s) {
    std::size_t a = 0;
    std::size_t b = s.size();
    while (a < b && (s[a] == ' ' || s[a] == '\t' || s[a] == '\r' || s[a] == '\n')) ++a;
    while (b > a && (s[b - 1] == ' ' || s[b - 1] == '\t' || s[b - 1] == '\r' ||
                     s[b - 1] == '\n')) {
        --b;
    }
    return s.substr(a, b - a);
}

void append_replacement(std::string& out, std::size_t* count) {
    out += "\xEF\xBF\xBD";
    if (count) ++(*count);
}

// windows-1252 0x80..0x9F; entries not listed are C1 controls in WHATWG.
const uint32_t kCp1252High[32] = {
    0x20AC, 0x0081, 0x201A, 0x0192, 0x201E, 0x2026, 0x2020, 0x2021,
    0x02C6, 0x2030, 0x0160, 0x2039, 0x0152, 0x008D, 0x017D, 0x008F,
    0x0090, 0x2018, 0x2019, 0x201C, 0x201D, 0x2022, 0x2013, 0x2014,
    0x02DC, 0x2122, 0x0161, 0x203A, 0x0153, 0x009D, 0x017E, 0x0178,
};

bool parse_attr_value(const std::string& tag_lower, const std::string& tag_orig,
                      const std::string& attr, std::string& value) {
    // Searches for attribute name followed by optional spaces and '='.
    std::size_t pos = 0;
    while (pos < tag_lower.size()) {
        std::size_t found = tag_lower.find(attr, pos);
        if (found == std::string::npos) return false;
        // Ensure token boundary before attribute name.
        bool left_ok = found == 0 ||
                       !(std::isalnum(static_cast<unsigned char>(tag_lower[found - 1])) ||
                         tag_lower[found - 1] == '-' || tag_lower[found - 1] == '_');
        std::size_t after = found + attr.size();
        bool right_ok = after >= tag_lower.size() ||
                        !(std::isalnum(static_cast<unsigned char>(tag_lower[after])) ||
                          tag_lower[after] == '-' || tag_lower[after] == '_');
        pos = found + 1;
        if (!left_ok || !right_ok) continue;
        std::size_t i = after;
        while (i < tag_lower.size() && std::isspace(static_cast<unsigned char>(tag_lower[i]))) ++i;
        if (i >= tag_lower.size() || tag_lower[i] != '=') continue;
        ++i;
        while (i < tag_lower.size() && std::isspace(static_cast<unsigned char>(tag_lower[i]))) ++i;
        if (i >= tag_lower.size()) return false;
        if (tag_orig[i] == '"' || tag_orig[i] == '\'') {
            char quote = tag_orig[i];
            ++i;
            std::size_t start = i;
            while (i < tag_orig.size() && tag_orig[i] != quote) ++i;
            value = tag_orig.substr(start, i - start);
            return true;
        }
        std::size_t start = i;
        while (i < tag_orig.size() && !std::isspace(static_cast<unsigned char>(tag_orig[i])) &&
               tag_orig[i] != '>') {
            ++i;
        }
        value = tag_orig.substr(start, i - start);
        return true;
    }
    return false;
}

std::string extract_charset_param(const std::string& content) {
    std::string lower = lower_str(content);
    std::size_t pos = lower.find("charset");
    if (pos == std::string::npos) return std::string();
    pos += 7;
    while (pos < lower.size() && std::isspace(static_cast<unsigned char>(lower[pos]))) ++pos;
    if (pos < lower.size() && lower[pos] == '=') ++pos;
    while (pos < lower.size() && std::isspace(static_cast<unsigned char>(lower[pos]))) ++pos;
    if (pos >= lower.size()) return std::string();
    if (content[pos] == '"' || content[pos] == '\'') {
        char quote = content[pos++];
        std::size_t start = pos;
        while (pos < content.size() && content[pos] != quote) ++pos;
        return content.substr(start, pos - start);
    }
    std::size_t start = pos;
    while (pos < content.size() &&
           !std::isspace(static_cast<unsigned char>(content[pos])) &&
           content[pos] != ';' && content[pos] != '"' && content[pos] != '\'') {
        ++pos;
    }
    return content.substr(start, pos - start);
}

void append_cp(std::string& out, uint32_t cp, std::size_t* replacements) {
    if ((cp >= 0xD800 && cp <= 0xDFFF) || cp > 0x10FFFF) {
        append_replacement(out, replacements);
        return;
    }
    out += encode_utf8(cp);
}

}  // namespace

std::string encode_utf8(uint32_t cp) {
    if ((cp >= 0xD800 && cp <= 0xDFFF) || cp > 0x10FFFF) cp = 0xFFFD;
    std::string out;
    if (cp <= 0x7F) {
        out.push_back(static_cast<char>(cp));
    } else if (cp <= 0x7FF) {
        out.push_back(static_cast<char>(0xC0 | (cp >> 6)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else if (cp <= 0xFFFF) {
        out.push_back(static_cast<char>(0xE0 | (cp >> 12)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    } else {
        out.push_back(static_cast<char>(0xF0 | (cp >> 18)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
        out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
    }
    return out;
}

bool is_valid_utf8(const uint8_t* data, std::size_t size,
                   std::size_t* first_invalid) {
    std::size_t i = 0;
    while (i < size) {
        std::size_t start = i;
        uint8_t c = data[i];
        if (c < 0x80) {
            ++i;
            continue;
        }
        std::size_t need = 0;
        uint32_t cp = 0;
        if (c >= 0xC2 && c <= 0xDF) {
            need = 1;
            cp = c & 0x1F;
        } else if (c >= 0xE0 && c <= 0xEF) {
            need = 2;
            cp = c & 0x0F;
        } else if (c >= 0xF0 && c <= 0xF4) {
            need = 3;
            cp = c & 0x07;
        } else {
            if (first_invalid) *first_invalid = start;
            return false;
        }
        if (i + need >= size) {
            if (first_invalid) *first_invalid = start;
            return false;
        }
        bool ok = true;
        for (std::size_t k = 1; k <= need; ++k) {
            uint8_t cc = data[i + k];
            if ((cc & 0xC0) != 0x80) {
                ok = false;
                break;
            }
            cp = (cp << 6) | (cc & 0x3F);
        }
        if (!ok) {
            if (first_invalid) *first_invalid = start;
            return false;
        }
        if ((need == 2 && (cp < 0x800 || (cp >= 0xD800 && cp <= 0xDFFF))) ||
            (need == 3 && (cp < 0x10000 || cp > 0x10FFFF))) {
            if (first_invalid) *first_invalid = start;
            return false;
        }
        i += need + 1;
    }
    return true;
}

bool is_valid_utf8(const std::string& text, std::size_t* first_invalid) {
    return is_valid_utf8(reinterpret_cast<const uint8_t*>(text.data()), text.size(),
                         first_invalid);
}

std::string sanitize_utf8(const std::string& input, std::size_t* replacement_count) {
    std::string out;
    out.reserve(input.size());
    std::size_t replacements = 0;
    const uint8_t* data = reinterpret_cast<const uint8_t*>(input.data());
    std::size_t size = input.size();
    std::size_t i = 0;
    while (i < size) {
        uint8_t c = data[i];
        if (c < 0x80) {
            out.push_back(static_cast<char>(c));
            ++i;
            continue;
        }
        std::size_t need = 0;
        uint32_t cp = 0;
        uint32_t min_cp = 0;
        if (c >= 0xC2 && c <= 0xDF) {
            need = 1;
            cp = c & 0x1F;
            min_cp = 0x80;
        } else if (c >= 0xE0 && c <= 0xEF) {
            need = 2;
            cp = c & 0x0F;
            min_cp = 0x800;
        } else if (c >= 0xF0 && c <= 0xF4) {
            need = 3;
            cp = c & 0x07;
            min_cp = 0x10000;
        } else {
            append_replacement(out, &replacements);
            ++i;
            continue;
        }
        if (i + need >= size) {
            append_replacement(out, &replacements);
            ++i;
            continue;
        }
        bool ok = true;
        for (std::size_t k = 1; k <= need; ++k) {
            uint8_t cc = data[i + k];
            if ((cc & 0xC0) != 0x80) {
                ok = false;
                break;
            }
            cp = (cp << 6) | (cc & 0x3F);
        }
        if (!ok || cp < min_cp || cp > 0x10FFFF ||
            (cp >= 0xD800 && cp <= 0xDFFF)) {
            append_replacement(out, &replacements);
            ++i;
            continue;
        }
        out.append(input, i, need + 1);
        i += need + 1;
    }
    if (replacement_count) *replacement_count = replacements;
    return out;
}

std::string normalize_encoding_label(const std::string& label) {
    std::string s;
    for (char c : label) {
        unsigned char uc = static_cast<unsigned char>(c);
        if (uc == ' ' || uc == '\t' || uc == '\r' || uc == '\n' || uc == '"' ||
            uc == '\'') {
            continue;
        }
        if (uc >= 'A' && uc <= 'Z') {
            s.push_back(static_cast<char>(uc - 'A' + 'a'));
        } else if (uc < 0x80) {
            s.push_back(static_cast<char>(uc));
        }
    }
    if (s.empty()) return std::string();
    if (s == "utf8" || s == "unicode-1-1-utf-8" || s == "unicode11utf8" ||
        s == "unicode20utf8" || s == "x-unicode20utf8" || s == "utf-8") {
        return "utf-8";
    }
    if (s == "utf-16le" || s == "utf16le" || s == "ucs-2" || s == "unicode" ||
        s == "utf-16") {
        return "utf-16le";
    }
    if (s == "utf-16be" || s == "utf16be") return "utf-16be";
    if (s == "utf-32le" || s == "utf32le" || s == "utf-32") return "utf-32le";
    if (s == "utf-32be" || s == "utf32be") return "utf-32be";
    if (s == "windows-1252" || s == "cp1252" || s == "x-cp1252" ||
        s == "iso-8859-1" || s == "iso8859-1" || s == "iso88591" ||
        s == "iso_8859-1" || s == "latin1" || s == "latin-1" || s == "l1" ||
        s == "ascii" || s == "us-ascii" || s == "ansi_x3.4-1968" ||
        s == "cp819" || s == "ibm819" || s == "csisolatin1" ||
        s == "windows-1252") {
        return "windows-1252";
    }
    return std::string();
}

bool encoding_supported(const std::string& normalized) {
    return normalized == "utf-8" || normalized == "utf-16le" ||
           normalized == "utf-16be" || normalized == "utf-32le" ||
           normalized == "utf-32be" || normalized == "windows-1252";
}

std::string detect_bom_encoding(const uint8_t* data, std::size_t size,
                                std::size_t* bom_length) {
    if (bom_length) *bom_length = 0;
    if (data == nullptr) return std::string();
    if (size >= 4 && data[0] == 0xFF && data[1] == 0xFE && data[2] == 0x00 &&
        data[3] == 0x00) {
        if (bom_length) *bom_length = 4;
        return "utf-32le";
    }
    if (size >= 4 && data[0] == 0x00 && data[1] == 0x00 && data[2] == 0xFE &&
        data[3] == 0xFF) {
        if (bom_length) *bom_length = 4;
        return "utf-32be";
    }
    if (size >= 3 && data[0] == 0xEF && data[1] == 0xBB && data[2] == 0xBF) {
        if (bom_length) *bom_length = 3;
        return "utf-8";
    }
    if (size >= 2 && data[0] == 0xFF && data[1] == 0xFE) {
        if (bom_length) *bom_length = 2;
        return "utf-16le";
    }
    if (size >= 2 && data[0] == 0xFE && data[1] == 0xFF) {
        if (bom_length) *bom_length = 2;
        return "utf-16be";
    }
    return std::string();
}

std::string sniff_html_charset(const uint8_t* data, std::size_t size,
                               std::size_t scan_limit) {
    if (data == nullptr) return std::string();
    std::size_t limit = std::min(size, scan_limit);
    std::string raw(reinterpret_cast<const char*>(data), limit);
    std::string lower = lower_str(raw);

    // XML declaration: <?xml version="1.0" encoding="..."?>
    std::size_t xml_pos = lower.find("<?xml");
    if (xml_pos != std::string::npos && xml_pos < 1024) {
        std::size_t end = lower.find("?>", xml_pos);
        if (end == std::string::npos) end = std::min(lower.size(), xml_pos + 256);
        std::string decl_orig = raw.substr(xml_pos, end - xml_pos);
        std::string decl_lower = lower.substr(xml_pos, end - xml_pos);
        std::string value;
        if (parse_attr_value(decl_lower, decl_orig, "encoding", value)) {
            std::string norm = normalize_encoding_label(value);
            if (!norm.empty()) return norm;
        }
    }

    std::size_t pos = 0;
    while (pos < lower.size()) {
        std::size_t meta = lower.find("<meta", pos);
        if (meta == std::string::npos) break;
        // Must be a tag boundary.
        if (meta + 5 < lower.size()) {
            char next = lower[meta + 5];
            if (!(std::isspace(static_cast<unsigned char>(next)) || next == '/' ||
                  next == '>')) {
                pos = meta + 5;
                continue;
            }
        }
        std::size_t i = meta + 5;
        char quote = 0;
        while (i < lower.size()) {
            char c = lower[i];
            if (quote) {
                if (c == quote) quote = 0;
            } else if (c == '"' || c == '\'') {
                quote = c;
            } else if (c == '>') {
                break;
            }
            ++i;
        }
        std::string tag_lower = lower.substr(meta, std::min(i + 1, lower.size()) - meta);
        std::string tag_orig = raw.substr(meta, std::min(i + 1, raw.size()) - meta);
        pos = i + 1;

        std::string charset;
        if (parse_attr_value(tag_lower, tag_orig, "charset", charset)) {
            std::string norm = normalize_encoding_label(charset);
            if (!norm.empty()) return norm;
        }
        std::string http_equiv;
        if (parse_attr_value(tag_lower, tag_orig, "http-equiv", http_equiv) &&
            lower_str(trim(http_equiv)) == "content-type") {
            std::string content;
            if (parse_attr_value(tag_lower, tag_orig, "content", content)) {
                std::string label = extract_charset_param(content);
                std::string norm = normalize_encoding_label(label);
                if (!norm.empty()) return norm;
            }
        }
    }
    return std::string();
}

std::string convert_to_utf8(const uint8_t* data, std::size_t size,
                            const std::string& encoding_in,
                            std::size_t* replacement_count) {
    if (replacement_count) *replacement_count = 0;
    std::string enc = normalize_encoding_label(encoding_in);
    if (!encoding_supported(enc)) return std::string();
    std::string out;
    std::size_t replacements = 0;

    if (enc == "utf-8") {
        std::string raw(reinterpret_cast<const char*>(data), size);
        out = sanitize_utf8(raw, &replacements);
    } else if (enc == "windows-1252") {
        out.reserve(size);
        for (std::size_t i = 0; i < size; ++i) {
            uint8_t b = data[i];
            if (b < 0x80) {
                out.push_back(static_cast<char>(b));
            } else if (b < 0xA0) {
                out += encode_utf8(kCp1252High[b - 0x80]);
            } else {
                out += encode_utf8(b);
            }
        }
    } else if (enc == "utf-16le" || enc == "utf-16be") {
        bool le = enc == "utf-16le";
        std::size_t i = 0;
        while (i + 1 < size) {
            uint32_t u = le ? (static_cast<uint32_t>(data[i]) |
                               (static_cast<uint32_t>(data[i + 1]) << 8))
                            : ((static_cast<uint32_t>(data[i]) << 8) |
                               static_cast<uint32_t>(data[i + 1]));
            i += 2;
            if (u >= 0xD800 && u <= 0xDBFF) {
                if (i + 1 < size) {
                    uint32_t lo = le ? (static_cast<uint32_t>(data[i]) |
                                        (static_cast<uint32_t>(data[i + 1]) << 8))
                                     : ((static_cast<uint32_t>(data[i]) << 8) |
                                        static_cast<uint32_t>(data[i + 1]));
                    if (lo >= 0xDC00 && lo <= 0xDFFF) {
                        uint32_t cp = 0x10000 + ((u - 0xD800) << 10) + (lo - 0xDC00);
                        out += encode_utf8(cp);
                        i += 2;
                        continue;
                    }
                }
                append_replacement(out, &replacements);
            } else if (u >= 0xDC00 && u <= 0xDFFF) {
                append_replacement(out, &replacements);
            } else {
                out += encode_utf8(u);
            }
        }
        if (i < size) append_replacement(out, &replacements);
    } else if (enc == "utf-32le" || enc == "utf-32be") {
        bool le = enc == "utf-32le";
        std::size_t i = 0;
        while (i + 3 < size) {
            uint32_t cp;
            if (le) {
                cp = static_cast<uint32_t>(data[i]) |
                     (static_cast<uint32_t>(data[i + 1]) << 8) |
                     (static_cast<uint32_t>(data[i + 2]) << 16) |
                     (static_cast<uint32_t>(data[i + 3]) << 24);
            } else {
                cp = (static_cast<uint32_t>(data[i]) << 24) |
                     (static_cast<uint32_t>(data[i + 1]) << 16) |
                     (static_cast<uint32_t>(data[i + 2]) << 8) |
                     static_cast<uint32_t>(data[i + 3]);
            }
            i += 4;
            append_cp(out, cp, &replacements);
        }
        if (i < size) append_replacement(out, &replacements);
    }
    if (replacement_count) *replacement_count = replacements;
    return out;
}

DecodedText decode_bytes(const uint8_t* data, std::size_t size,
                         const std::string& charset_hint) {
    DecodedText result;
    if (data == nullptr) data = reinterpret_cast<const uint8_t*>("");
    std::size_t bom_len = 0;
    std::string bom = detect_bom_encoding(data, size, &bom_len);
    if (!bom.empty()) {
        result.had_bom = true;
        result.encoding = bom;
        result.source = "bom";
        result.utf8 = convert_to_utf8(data + bom_len, size - bom_len, bom,
                                      &result.replacement_count);
        return result;
    }

    std::string hint_norm = normalize_encoding_label(charset_hint);
    bool hint_supported = encoding_supported(hint_norm);
    if (hint_supported) {
        result.encoding = hint_norm;
        result.source = "http";
    } else {
        if (!charset_hint.empty()) result.fallback = true;
        std::string meta = sniff_html_charset(data, size);
        if (!meta.empty() && encoding_supported(meta)) {
            result.encoding = meta;
            result.source = "meta";
        } else if (!meta.empty()) {
            result.fallback = true;
        }
    }

    if (result.encoding.empty()) {
        if (is_valid_utf8(data, size)) {
            result.encoding = "utf-8";
            result.source = "utf8-validate";
        } else {
            result.encoding = "windows-1252";
            result.source = "fallback";
            result.fallback = true;
        }
    }
    result.utf8 = convert_to_utf8(data, size, result.encoding,
                                  &result.replacement_count);
    return result;
}

DecodedText decode_bytes(const std::string& bytes,
                         const std::string& charset_hint) {
    return decode_bytes(reinterpret_cast<const uint8_t*>(bytes.data()),
                        bytes.size(), charset_hint);
}

}  // namespace qwan::scrape
