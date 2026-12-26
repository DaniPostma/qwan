#include "docx.hpp"

#include "deflate.hpp"
#include "encoding.hpp"
#include "html.hpp"

#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <utility>
#include <vector>

namespace qwan::scrape {
namespace {

uint16_t rd16(const uint8_t* p) {
    return static_cast<uint16_t>(p[0]) | (static_cast<uint16_t>(p[1]) << 8);
}
uint32_t rd32(const uint8_t* p) {
    return static_cast<uint32_t>(p[0]) |
           (static_cast<uint32_t>(p[1]) << 8) |
           (static_cast<uint32_t>(p[2]) << 16) |
           (static_cast<uint32_t>(p[3]) << 24);
}

uint32_t crc32_bytes(const uint8_t* data, std::size_t size) {
    uint32_t crc = 0xFFFFFFFFu;
    for (std::size_t i = 0; i < size; ++i) {
        crc ^= data[i];
        for (int k = 0; k < 8; ++k) {
            if (crc & 1u) crc = (crc >> 1) ^ 0xEDB88320u;
            else crc >>= 1;
        }
    }
    return crc ^ 0xFFFFFFFFu;
}

std::string lower_str(const std::string& s) {
    std::string out = s;
    for (char& c : out) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return out;
}

struct ZipEntry {
    std::string name;
    uint16_t method = 0;
    uint16_t flags = 0;
    uint32_t crc = 0;
    uint32_t compressed_size = 0;
    uint32_t uncompressed_size = 0;
    uint32_t local_header_offset = 0;
};

bool read_zip_entries(const uint8_t* data, std::size_t size,
                      const DocxExtractOptions& opts,
                      std::vector<ZipEntry>& entries,
                      std::string& error,
                      std::vector<std::string>& warnings) {
    entries.clear();
    if (data == nullptr || size < 22) {
        error = "not a ZIP/DOCX archive (too small)";
        return false;
    }
    std::size_t min_pos = size > 22 + 65535 ? size - 22 - 65535 : 0;
    std::size_t eocd = std::string::npos;
    for (std::size_t i = size - 22 + 1; i > min_pos;) {
        --i;
        if (rd32(data + i) == 0x06054b50u) {
            uint16_t comment_len = rd16(data + i + 20);
            if (i + 22 + comment_len <= size) {
                eocd = i;
                break;
            }
        }
    }
    if (eocd == std::string::npos) {
        error = "ZIP end-of-central-directory not found";
        return false;
    }
    uint16_t disk = rd16(data + eocd + 4);
    uint16_t cd_disk = rd16(data + eocd + 6);
    uint16_t disk_entries = rd16(data + eocd + 8);
    uint16_t total_entries = rd16(data + eocd + 10);
    uint32_t cd_size = rd32(data + eocd + 12);
    uint32_t cd_offset = rd32(data + eocd + 16);
    if (disk != 0 || cd_disk != 0 || disk_entries != total_entries) {
        error = "multi-disk ZIP archives are not supported";
        return false;
    }
    if (total_entries == 0xFFFF || cd_offset == 0xFFFFFFFFu || cd_size == 0xFFFFFFFFu) {
        error = "ZIP64 archives are not supported";
        return false;
    }
    if (total_entries > opts.max_entries) {
        error = "ZIP entry count exceeds limit";
        return false;
    }
    if (static_cast<uint64_t>(cd_offset) + cd_size > size) {
        error = "ZIP central directory out of bounds";
        return false;
    }
    std::size_t pos = cd_offset;
    for (uint32_t i = 0; i < total_entries; ++i) {
        if (pos + 46 > size || rd32(data + pos) != 0x02014b50u) {
            error = "malformed ZIP central directory entry";
            return false;
        }
        ZipEntry e;
        e.flags = rd16(data + pos + 8);
        e.method = rd16(data + pos + 10);
        e.crc = rd32(data + pos + 16);
        e.compressed_size = rd32(data + pos + 20);
        e.uncompressed_size = rd32(data + pos + 24);
        uint16_t name_len = rd16(data + pos + 28);
        uint16_t extra_len = rd16(data + pos + 30);
        uint16_t comment_len = rd16(data + pos + 32);
        e.local_header_offset = rd32(data + pos + 42);
        if (pos + 46 + name_len + extra_len + comment_len > size) {
            error = "truncated ZIP central directory";
            return false;
        }
        e.name.assign(reinterpret_cast<const char*>(data + pos + 46), name_len);
        // Reject ZIP64 extended information.
        std::size_t ex = pos + 46 + name_len;
        std::size_t ex_end = ex + extra_len;
        while (ex + 4 <= ex_end) {
            uint16_t id = rd16(data + ex);
            uint16_t len = rd16(data + ex + 2);
            if (ex + 4 + len > ex_end) break;
            if (id == 0x0001) {
                error = "ZIP64 extended entry is not supported";
                return false;
            }
            ex += 4 + len;
        }
        if (e.compressed_size == 0xFFFFFFFFu || e.uncompressed_size == 0xFFFFFFFFu ||
            e.local_header_offset == 0xFFFFFFFFu) {
            error = "ZIP64 entry size/offset is not supported";
            return false;
        }
        if (e.flags & 0x0001) {
            warnings.push_back("skipping encrypted ZIP entry: " + e.name);
        } else if (e.uncompressed_size > opts.max_entry_uncompressed) {
            warnings.push_back("skipping oversized ZIP entry: " + e.name);
        } else {
            entries.push_back(std::move(e));
        }
        pos += 46 + name_len + extra_len + comment_len;
    }
    return true;
}

bool extract_zip_entry(const uint8_t* data, std::size_t size,
                       const ZipEntry& entry,
                       const DocxExtractOptions& opts,
                       std::size_t& total_uncompressed,
                       std::string& out, std::string& error) {
    out.clear();
    if (static_cast<std::size_t>(entry.local_header_offset) + 30 > size ||
        rd32(data + entry.local_header_offset) != 0x04034b50u) {
        error = "malformed ZIP local header for " + entry.name;
        return false;
    }
    uint16_t name_len = rd16(data + entry.local_header_offset + 26);
    uint16_t extra_len = rd16(data + entry.local_header_offset + 28);
    std::size_t data_off = static_cast<std::size_t>(entry.local_header_offset) + 30 +
                           name_len + extra_len;
    if (data_off + entry.compressed_size > size) {
        error = "ZIP entry data out of bounds: " + entry.name;
        return false;
    }
    const uint8_t* compressed = data + data_off;
    if (entry.method == 0) {
        if (entry.compressed_size != entry.uncompressed_size) {
            error = "stored ZIP entry size mismatch: " + entry.name;
            return false;
        }
        out.assign(reinterpret_cast<const char*>(compressed), entry.compressed_size);
    } else if (entry.method == 8) {
        std::string derr;
        bool dtrunc = false;
        if (!raw_inflate(compressed, entry.compressed_size, out,
                         opts.max_entry_uncompressed, &derr, &dtrunc)) {
            error = "DEFLATE failed for " + entry.name + ": " + derr;
            return false;
        }
        if (dtrunc) {
            error = "ZIP entry exceeds uncompressed size limit: " + entry.name;
            return false;
        }
        if (entry.uncompressed_size != 0 && out.size() != entry.uncompressed_size) {
            error = "ZIP entry uncompressed size mismatch: " + entry.name;
            return false;
        }
    } else {
        error = "unsupported ZIP compression method for " + entry.name;
        return false;
    }
    if (out.size() > opts.max_entry_uncompressed) {
        error = "ZIP entry exceeds uncompressed size limit: " + entry.name;
        return false;
    }
    if (out.size() > opts.max_total_uncompressed - total_uncompressed) {
        error = "ZIP archive exceeds total uncompressed size limit";
        return false;
    }
    total_uncompressed += out.size();
    uint32_t crc = crc32_bytes(reinterpret_cast<const uint8_t*>(out.data()), out.size());
    if (crc != entry.crc) {
        error = "ZIP CRC mismatch for " + entry.name;
        return false;
    }
    return true;
}

std::size_t find_tag_end(const std::string& xml, std::size_t lt) {
    char quote = 0;
    for (std::size_t i = lt + 1; i < xml.size(); ++i) {
        char c = xml[i];
        if (quote) {
            if (c == quote) quote = 0;
        } else if (c == '"' || c == '\'') {
            quote = c;
        } else if (c == '>') {
            return i;
        }
    }
    return std::string::npos;
}

struct DocxTextBuilder {
    std::string out;
    std::size_t max_chars = 0;
    bool truncated = false;
    bool capture_t = false;
    int skip_depth = 0;
    int fallback_depth = 0;

    void append_raw(const std::string& s) {
        if (skip_depth > 0 || fallback_depth > 0) return;
        if (out.size() >= max_chars) {
            truncated = true;
            return;
        }
        std::size_t room = max_chars - out.size();
        if (s.size() > room) {
            out.append(s, 0, room);
            truncated = true;
        } else {
            out += s;
        }
    }
    void append_text(const std::string& raw) {
        if (!capture_t || skip_depth > 0 || fallback_depth > 0) return;
        append_raw(decode_html_entities(raw, false));
    }
    void newline() {
        if (skip_depth > 0 || fallback_depth > 0) return;
        if (out.empty()) return;
        if (out.back() == '\n') return;
        append_raw("\n");
    }
    void tab() {
        if (skip_depth > 0 || fallback_depth > 0) return;
        if (out.empty() || out.back() == '\n') return;
        append_raw("\t");
    }
};

std::string local_name_of(const std::string& qname, std::string& prefix) {
    std::size_t colon = qname.find(':');
    if (colon == std::string::npos) {
        prefix.clear();
        return lower_str(qname);
    }
    prefix = lower_str(qname.substr(0, colon));
    return lower_str(qname.substr(colon + 1));
}

// Extracts textual content from word/document.xml or another WordprocessingML
// part. Paragraphs/rows become newlines; cells/tabs become tabs.
std::string extract_wordml_text(const std::string& xml, std::size_t max_chars,
                                bool& truncated) {
    DocxTextBuilder b;
    b.max_chars = max_chars;
    std::size_t pos = 0;
    while (pos < xml.size()) {
        std::size_t lt = xml.find('<', pos);
        if (lt == std::string::npos) {
            b.append_text(xml.substr(pos));
            break;
        }
        if (lt > pos) b.append_text(xml.substr(pos, lt - pos));
        if (lt + 1 >= xml.size()) break;
        char next = xml[lt + 1];
        if (next == '!') {
            if (xml.compare(lt, 4, "<!--") == 0) {
                std::size_t end = xml.find("-->", lt + 4);
                pos = end == std::string::npos ? xml.size() : end + 3;
            } else if (xml.compare(lt, 9, "<![CDATA[") == 0) {
                std::size_t end = xml.find("]]>", lt + 9);
                std::size_t stop = end == std::string::npos ? xml.size() : end;
                if (b.capture_t) b.append_raw(xml.substr(lt + 9, stop - lt - 9));
                pos = end == std::string::npos ? xml.size() : end + 3;
            } else {
                std::size_t end = xml.find('>', lt + 2);
                pos = end == std::string::npos ? xml.size() : end + 1;
            }
            continue;
        }
        if (next == '?') {
            std::size_t end = xml.find("?>", lt + 2);
            pos = end == std::string::npos ? xml.size() : end + 2;
            continue;
        }
        std::size_t gt = find_tag_end(xml, lt);
        if (gt == std::string::npos) {
            pos = xml.size();
            break;
        }
        std::string inner = xml.substr(lt + 1, gt - lt - 1);
        pos = gt + 1;
        // Trim.
        std::size_t a = 0;
        std::size_t z = inner.size();
        while (a < z && std::isspace(static_cast<unsigned char>(inner[a]))) ++a;
        while (z > a && std::isspace(static_cast<unsigned char>(inner[z - 1]))) --z;
        inner = inner.substr(a, z - a);
        if (inner.empty()) continue;
        bool closing = inner[0] == '/';
        std::size_t name_start = closing ? 1 : 0;
        std::size_t name_end = name_start;
        while (name_end < inner.size() &&
               !std::isspace(static_cast<unsigned char>(inner[name_end])) &&
               inner[name_end] != '/') {
            ++name_end;
        }
        std::string qname = inner.substr(name_start, name_end - name_start);
        bool self_closing = !closing && !inner.empty() && inner.back() == '/';
        std::string prefix;
        std::string local = local_name_of(qname, prefix);

        bool is_w = (prefix == "w" || prefix.empty());
        bool is_mc = (prefix == "mc");

        if (is_mc && local == "fallback") {
            if (closing) {
                if (b.fallback_depth > 0) --b.fallback_depth;
            } else if (!self_closing) {
                ++b.fallback_depth;
            }
            continue;
        }
        if (is_w && (local == "drawing" || local == "pict" || local == "object")) {
            if (closing) {
                if (b.skip_depth > 0) --b.skip_depth;
            } else if (!self_closing) {
                ++b.skip_depth;
            }
            continue;
        }
        if (is_w && local == "t") {
            if (closing) {
                b.capture_t = false;
            } else if (!self_closing) {
                b.capture_t = true;
            }
            continue;
        }
        if (!is_w) continue;
        if (closing) {
            if (local == "p" || local == "tr") {
                b.newline();
            } else if (local == "tc") {
                b.tab();
            } else if (local == "tbl") {
                b.newline();
            }
        } else {
            if (local == "tab") b.append_raw("\t");
            else if (local == "br" || local == "cr") b.newline();
            else if (local == "noBreakHyphen") b.append_raw("-");
            else if (local == "tbl") {
                // table start
            } else if (local == "p" || local == "tr" || local == "tc") {
                // structure closing adds separation
            }
        }
    }
    truncated = b.truncated;
    // Normalize whitespace while preserving line paragraphs.
    std::string norm;
    std::string line;
    auto flush = [&]() {
        std::string cleaned;
        bool space = false;
        for (char c : line) {
            if (c == ' ' || c == '\t' || c == '\r' || c == '\f' || c == '\v') {
                space = true;
            } else {
                if (space && !cleaned.empty()) cleaned.push_back(' ');
                space = false;
                cleaned.push_back(c);
            }
        }
        while (!cleaned.empty() && cleaned.back() == ' ') cleaned.pop_back();
        if (!cleaned.empty()) {
            if (!norm.empty()) norm.push_back('\n');
            norm += cleaned;
        }
        line.clear();
    };
    for (char c : b.out) {
        if (c == '\n') flush();
        else line.push_back(c);
    }
    flush();
    return norm;
}

std::string find_xml_element_text(const std::string& xml, const std::string& want_local) {
    std::size_t pos = 0;
    while (pos < xml.size()) {
        std::size_t lt = xml.find('<', pos);
        if (lt == std::string::npos) break;
        if (lt + 1 >= xml.size()) break;
        if (xml[lt + 1] == '!' || xml[lt + 1] == '?' || xml[lt + 1] == '/') {
            pos = lt + 1;
            continue;
        }
        std::size_t gt = find_tag_end(xml, lt);
        if (gt == std::string::npos) break;
        std::string inner = xml.substr(lt + 1, gt - lt - 1);
        std::size_t ne = 0;
        while (ne < inner.size() &&
               !std::isspace(static_cast<unsigned char>(inner[ne])) &&
               inner[ne] != '/') {
            ++ne;
        }
        std::string prefix;
        std::string local = local_name_of(inner.substr(0, ne), prefix);
        pos = gt + 1;
        if (local != want_local) continue;
        bool self_closing = !inner.empty() && inner.back() == '/';
        if (self_closing) return std::string();
        // Find matching closing tag (assume no nested same-name element).
        std::size_t close = xml.find("</", gt + 1);
        while (close != std::string::npos) {
            std::size_t cgt = xml.find('>', close + 2);
            if (cgt == std::string::npos) break;
            std::string cname = xml.substr(close + 2, cgt - close - 2);
            std::size_t ca = 0, cz = cname.size();
            while (ca < cz && std::isspace(static_cast<unsigned char>(cname[ca]))) ++ca;
            while (cz > ca && std::isspace(static_cast<unsigned char>(cname[cz - 1]))) --cz;
            std::string cp;
            std::string cl = local_name_of(cname.substr(ca, cz - ca), cp);
            if (cl == want_local) {
                std::string raw = xml.substr(gt + 1, close - (gt + 1));
                return decode_html_entities(raw, false);
            }
            close = xml.find("</", cgt + 1);
        }
        return std::string();
    }
    return std::string();
}

}  // namespace

DocxExtractResult extract_docx_text(const uint8_t* data, std::size_t size,
                                    const DocxExtractOptions& options) {
    DocxExtractResult result;
    if (data == nullptr || size == 0) {
        result.error = "empty DOCX input";
        return result;
    }
    if (size < 4 || data[0] != 'P' || data[1] != 'K') {
        result.error = "not a DOCX/ZIP archive";
        return result;
    }
    std::vector<ZipEntry> entries;
    if (!read_zip_entries(data, size, options, entries, result.error,
                          result.warnings)) {
        return result;
    }
    if (entries.empty()) {
        result.error = "DOCX archive contains no readable entries";
        return result;
    }
    std::size_t total_uncompressed = 0;
    const ZipEntry* document_entry = nullptr;
    const ZipEntry* core_entry = nullptr;
    std::vector<const ZipEntry*> extra_parts;
    for (const ZipEntry& e : entries) {
        if (e.name == "word/document.xml") {
            document_entry = &e;
        } else if (e.name == "docProps/core.xml") {
            core_entry = &e;
        } else if (e.name == "word/footnotes.xml" || e.name == "word/endnotes.xml") {
            if (options.include_footnotes) extra_parts.push_back(&e);
        } else if (options.include_headers_footers &&
                   (e.name.compare(0, 11, "word/header") == 0 ||
                    e.name.compare(0, 11, "word/footer") == 0) &&
                   e.name.size() > 4 &&
                   e.name.compare(e.name.size() - 4, 4, ".xml") == 0) {
            extra_parts.push_back(&e);
        }
    }
    if (!document_entry) {
        result.error = "DOCX archive is missing word/document.xml";
        return result;
    }
    std::string document_xml;
    std::string eerr;
    if (!extract_zip_entry(data, size, *document_entry, options, total_uncompressed,
                           document_xml, eerr)) {
        result.error = eerr;
        return result;
    }
    bool truncated = false;
    result.text = extract_wordml_text(document_xml, options.max_text_chars, truncated);
    if (truncated) result.truncated = true;

    for (const ZipEntry* part : extra_parts) {
        std::string xml;
        std::string perr;
        if (!extract_zip_entry(data, size, *part, options, total_uncompressed, xml, perr)) {
            result.warnings.push_back(perr);
            continue;
        }
        bool p_trunc = false;
        std::string part_text = extract_wordml_text(
            xml, options.max_text_chars > result.text.size()
                     ? options.max_text_chars - result.text.size()
                     : 0,
            p_trunc);
        if (p_trunc) result.truncated = true;
        if (!part_text.empty()) {
            if (!result.text.empty()) result.text.push_back('\n');
            result.text += part_text;
        }
    }

    if (core_entry) {
        std::string core_xml;
        std::string cerr;
        if (extract_zip_entry(data, size, *core_entry, options, total_uncompressed,
                              core_xml, cerr)) {
            result.title = find_xml_element_text(core_xml, "title");
            result.author = find_xml_element_text(core_xml, "creator");
            result.created = find_xml_element_text(core_xml, "created");
            result.modified = find_xml_element_text(core_xml, "modified");
        } else {
            result.warnings.push_back(cerr);
        }
    }
    result.ok = true;
    return result;
}

DocxExtractResult extract_docx_text(const std::string& bytes,
                                    const DocxExtractOptions& options) {
    return extract_docx_text(reinterpret_cast<const uint8_t*>(bytes.data()),
                             bytes.size(), options);
}

}  // namespace qwan::scrape
