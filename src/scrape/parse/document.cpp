#include "document.hpp"

#include "../fetch/url.hpp"
#include "encoding.hpp"

#include <algorithm>
#include <cctype>
#include <cstdio>
#include <sstream>

namespace qwan::scrape {
namespace {

inline bool is_utf8_cont(unsigned char c) { return (c & 0xC0) == 0x80; }

std::size_t utf8_floor(const std::string& s, std::size_t pos) {
    if (pos > s.size()) pos = s.size();
    while (pos > 0 && pos < s.size() && is_utf8_cont(static_cast<unsigned char>(s[pos]))) {
        --pos;
    }
    return pos;
}

std::size_t utf8_ceil(const std::string& s, std::size_t pos) {
    if (pos > s.size()) pos = s.size();
    while (pos < s.size() && is_utf8_cont(static_cast<unsigned char>(s[pos]))) ++pos;
    return pos;
}

std::size_t utf8_count(const std::string& s) {
    std::size_t n = 0;
    for (unsigned char c : s) {
        if (!is_utf8_cont(c)) ++n;
    }
    return n;
}

bool is_space_char(char c) {
    return c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\f' || c == '\v';
}

// Finds a good split point in (from, to] by scanning backwards. Returns 0 if
// no reasonable boundary is found.
std::size_t find_split(const std::string& text, std::size_t from, std::size_t to) {
    if (to <= from) return 0;
    // Paragraph break (double newline), then single newline.
    for (std::size_t i = to; i > from; --i) {
        if (text[i - 1] == '\n') {
            if (i >= 2 && text[i - 2] == '\n') return i;
        }
    }
    for (std::size_t i = to; i > from; --i) {
        if (text[i - 1] == '\n') return i;
    }
    // Sentence terminators followed by whitespace (ASCII or CJK full stop).
    for (std::size_t i = to; i > from; --i) {
        char c = text[i - 1];
        if (c == '.' || c == '!' || c == '?' || c == ';') {
            if (i == text.size() || is_space_char(text[i])) return i;
        }
        if (c == '\x82' && i >= 3 &&
            static_cast<unsigned char>(text[i - 2]) == 0x80 &&
            (static_cast<unsigned char>(text[i - 3]) == 0xE3 ||
             static_cast<unsigned char>(text[i - 3]) == 0xE2)) {
            return i;
        }
    }
    // Word boundary.
    for (std::size_t i = to; i > from; --i) {
        if (is_space_char(text[i - 1])) return i;
    }
    return 0;
}

struct JsonWriter {
    std::string out;
    bool pretty = false;
    int depth = 0;
    std::vector<bool> first;
    bool after_key = false;

    explicit JsonWriter(bool p) : pretty(p) {}

    void indent() {
        if (!pretty) return;
        out.push_back('\n');
        out.append(static_cast<std::size_t>(depth) * 2, ' ');
    }

    void pre_value() {
        if (after_key) {
            after_key = false;
            return;
        }
        if (!first.empty()) {
            if (!first.back()) out.push_back(',');
            first.back() = false;
            indent();
        }
    }

    void key(const std::string& k) {
        pre_value();
        out.push_back('"');
        out += json_escape_string(k);
        out.push_back('"');
        out.push_back(':');
        if (pretty) out.push_back(' ');
        after_key = true;
    }

    void begin_object() {
        pre_value();
        out.push_back('{');
        first.push_back(true);
        ++depth;
    }
    void end_object() {
        bool empty = first.back();
        first.pop_back();
        --depth;
        if (pretty && !empty) indent();
        out.push_back('}');
    }
    void begin_array() {
        pre_value();
        out.push_back('[');
        first.push_back(true);
        ++depth;
    }
    void end_array() {
        bool empty = first.back();
        first.pop_back();
        --depth;
        if (pretty && !empty) indent();
        out.push_back(']');
    }
    void string_value(const std::string& v) {
        pre_value();
        out.push_back('"');
        out += json_escape_string(v);
        out.push_back('"');
    }
    void raw_value(const std::string& raw) {
        pre_value();
        out += raw;
    }
    void bool_value(bool v) {
        pre_value();
        out += v ? "true" : "false";
    }
    void null_value() {
        pre_value();
        out += "null";
    }
    void uint_value(uint64_t v) {
        pre_value();
        out += std::to_string(v);
    }
    void int_value(int64_t v) {
        pre_value();
        out += std::to_string(v);
    }
    void double_value(double v) {
        pre_value();
        out += format_json_double(v);
    }
    void string_array(const std::vector<std::string>& values) {
        begin_array();
        for (const std::string& v : values) string_value(v);
        end_array();
    }
    void string_map(const std::map<std::string, std::string>& values) {
        begin_object();
        for (const auto& kv : values) {
            key(kv.first);
            string_value(kv.second);
        }
        end_object();
    }
    void number_map(const std::map<std::string, double>& values) {
        begin_object();
        for (const auto& kv : values) {
            key(kv.first);
            double_value(kv.second);
        }
        end_object();
    }
};

void write_links(JsonWriter& w, const std::vector<HtmlLink>& links) {
    w.begin_array();
    for (const HtmlLink& link : links) {
        w.begin_object();
        w.key("url");
        w.string_value(link.url);
        w.key("text");
        w.string_value(link.text);
        w.key("rel");
        w.string_value(link.rel);
        w.key("title");
        w.string_value(link.title);
        w.key("nofollow");
        w.bool_value(link.nofollow);
        w.key("ugc");
        w.bool_value(link.ugc);
        w.key("sponsored");
        w.bool_value(link.sponsored);
        w.end_object();
    }
    w.end_array();
}

void write_quality(JsonWriter& w, const QualityReport& q) {
    w.begin_object();
    w.key("score");
    w.double_value(q.score);
    w.key("passed");
    w.bool_value(q.passed);
    w.key("has_title");
    w.bool_value(q.has_title);
    w.key("too_short");
    w.bool_value(q.too_short);
    w.key("too_long");
    w.bool_value(q.too_long);
    w.key("char_count");
    w.uint_value(q.char_count);
    w.key("word_count");
    w.uint_value(q.word_count);
    w.key("sentence_count");
    w.uint_value(q.sentence_count);
    w.key("unique_words");
    w.uint_value(q.unique_words);
    w.key("replacement_chars");
    w.uint_value(q.replacement_chars);
    w.key("control_chars");
    w.uint_value(q.control_chars);
    w.key("lexical_diversity");
    w.double_value(q.lexical_diversity);
    w.key("alpha_ratio");
    w.double_value(q.alpha_ratio);
    w.key("digit_ratio");
    w.double_value(q.digit_ratio);
    w.key("upper_ratio");
    w.double_value(q.upper_ratio);
    w.key("avg_word_length");
    w.double_value(q.avg_word_length);
    w.key("avg_sentence_words");
    w.double_value(q.avg_sentence_words);
    w.key("repetition_ratio");
    w.double_value(q.repetition_ratio);
    w.key("link_density");
    w.double_value(q.link_density);
    w.key("components");
    w.number_map(q.components);
    w.key("metrics");
    w.number_map(q.metrics);
    w.key("penalties");
    w.string_array(q.penalties);
    w.key("notes");
    w.string_array(q.notes);
    w.end_object();
}

void write_chunks(JsonWriter& w, const std::vector<DocumentChunk>& chunks) {
    w.begin_array();
    for (const DocumentChunk& chunk : chunks) {
        w.begin_object();
        w.key("index");
        w.uint_value(chunk.index);
        w.key("id");
        w.string_value(chunk.id);
        w.key("start_char");
        w.uint_value(chunk.start_char);
        w.key("end_char");
        w.uint_value(chunk.end_char);
        w.key("char_count");
        w.uint_value(chunk.char_count);
        w.key("word_count");
        w.uint_value(chunk.word_count);
        w.key("sha256");
        w.string_value(chunk.sha256);
        w.key("text");
        w.string_value(chunk.text);
        w.end_object();
    }
    w.end_array();
}

void write_fingerprint(JsonWriter& w, const StructuredDocument& doc) {
    w.begin_object();
    w.key("content_sha256");
    w.string_value(doc.content_sha256);
    w.key("text_sha256");
    w.string_value(doc.text_sha256);
    w.key("normalized_sha256");
    w.string_value(doc.normalized_sha256);
    w.key("simhash");
    w.uint_value(doc.simhash);
    char hexbuf[32];
    std::snprintf(hexbuf, sizeof(hexbuf), "%016llx",
                  static_cast<unsigned long long>(doc.simhash));
    w.key("simhash_hex");
    w.string_value(hexbuf);
    w.key("minhash");
    w.begin_array();
    for (uint32_t v : doc.minhash) w.uint_value(v);
    w.end_array();
    w.end_object();
}

std::string host_of(const std::string& url) {
    fetch::Url parsed;
    if (fetch::parse_url(url, parsed) && parsed.valid()) return parsed.host;
    // Lightweight fallback: strip scheme and path.
    std::string s = url;
    std::size_t scheme = s.find("://");
    if (scheme != std::string::npos) s = s.substr(scheme + 3);
    std::size_t slash = s.find_first_of("/?#");
    if (slash != std::string::npos) s = s.substr(0, slash);
    std::size_t at = s.rfind('@');
    if (at != std::string::npos) s = s.substr(at + 1);
    std::size_t colon = s.find(':');
    if (colon != std::string::npos) s = s.substr(0, colon);
    return s;
}

}  // namespace

std::string json_escape_string(const std::string& value) {
    static const char* hex = "0123456789abcdef";
    std::string out;
    out.reserve(value.size() + 8);
    for (unsigned char c : value) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20 || c == 0x7F) {
                    out += "\\u00";
                    out.push_back(hex[c >> 4]);
                    out.push_back(hex[c & 0x0F]);
                } else {
                    out.push_back(static_cast<char>(c));
                }
                break;
        }
    }
    return out;
}

std::string format_json_double(double value) {
    if (value != value) return "null";  // NaN
    if (value > 1e308) return "null";
    if (value < -1e308) return "null";
    char buf[64];
    std::snprintf(buf, sizeof(buf), "%.6f", value);
    std::string s(buf);
    // Trim trailing zeros but leave at least one decimal digit.
    std::size_t dot = s.find('.');
    if (dot != std::string::npos) {
        std::size_t end = s.size();
        while (end > dot + 2 && s[end - 1] == '0') --end;
        s.resize(end);
    }
    if (s == "-0.0" || s == "-0") s = "0.0";
    return s;
}

std::vector<DocumentChunk> chunk_text(const std::string& text,
                                      const std::string& document_id,
                                      const ChunkOptions& options) {
    std::vector<DocumentChunk> chunks;
    if (text.empty()) return chunks;
    std::size_t len = text.size();
    std::size_t max_chars = options.max_chars == 0 ? 1200 : options.max_chars;
    std::size_t overlap = std::min(options.overlap_chars, max_chars / 2);
    std::size_t pos = 0;
    std::size_t safety = 0;
    std::size_t max_iterations = len / std::max<std::size_t>(1, max_chars / 2) + 100;
    (void)safety;

    while (pos < len && chunks.size() < max_iterations) {
        if (options.max_chunks > 0 && chunks.size() >= options.max_chunks) break;
        std::size_t raw_end = std::min(len, pos + max_chars);
        raw_end = utf8_floor(text, raw_end);
        if (raw_end <= pos) raw_end = utf8_ceil(text, std::min(len, pos + max_chars));
        if (raw_end <= pos) raw_end = len;

        if (raw_end < len && options.prefer_sentence_boundary) {
            std::size_t min_break = pos + std::max(options.min_chars, max_chars / 2);
            if (min_break >= raw_end || min_break < pos) {
                min_break = pos + max_chars / 2;
                if (min_break > raw_end) min_break = raw_end;
            }
            std::size_t split = find_split(text, min_break > pos ? min_break - 1 : pos, raw_end);
            if (split > pos && split <= raw_end) raw_end = split;
        }
        if (raw_end <= pos) raw_end = std::min(len, pos + max_chars);
        if (raw_end <= pos) break;

        std::size_t start = pos;
        while (start < raw_end && is_space_char(text[start])) ++start;
        std::size_t end = raw_end;
        while (end > start && is_space_char(text[end - 1])) --end;

        if (end > start) {
            DocumentChunk chunk;
            chunk.index = chunks.size();
            chunk.start_char = start;
            chunk.end_char = end;
            chunk.text = text.substr(start, end - start);
            chunk.char_count = utf8_count(chunk.text);
            chunk.word_count = count_text_words(chunk.text);
            chunk.sha256 = sha256_hex(chunk.text);
            chunk.id = (document_id.empty() ? std::string("doc") : document_id) +
                       "#c" + std::to_string(chunk.index);
            chunks.push_back(std::move(chunk));
        }

        if (raw_end >= len) break;
        std::size_t next = raw_end > overlap ? raw_end - overlap : raw_end;
        if (next <= pos) next = raw_end;
        if (next <= pos) next = pos + 1;
        // Never start inside a UTF-8 code point.
        next = utf8_ceil(text, next);
        if (next >= raw_end) next = raw_end;
        if (next <= pos) next = raw_end;
        pos = next;
        if (chunks.size() > 1000000) break;
    }
    return chunks;
}

void finalize_document(StructuredDocument& document, const ChunkOptions& chunk_options) {
    document.char_count = utf8_count(document.text);
    document.word_count = count_text_words(document.text);
    document.link_count = document.links.size();
    document.text_sha256 = sha256_hex(document.text);
    std::string normalized = normalize_text_for_hash(document.text);
    document.normalized_sha256 = sha256_hex(normalized);
    TextFingerprint fp = compute_fingerprint(document.text);
    document.simhash = fp.simhash;
    document.minhash = fp.minhash;
    document.chunks = chunk_text(document.text, document.id, chunk_options);
    for (std::size_t i = 0; i < document.chunks.size(); ++i) {
        document.chunks[i].index = i;
        document.chunks[i].id = (document.id.empty() ? std::string("doc") : document.id) +
                                "#c" + std::to_string(i);
    }
}

std::string document_to_json(const StructuredDocument& document, bool pretty) {
    JsonWriter w(pretty);
    w.begin_object();
    w.key("schema");
    w.string_value(document.schema);
    w.key("id");
    w.string_value(document.id);
    w.key("kind");
    w.string_value("document");
    w.key("title");
    w.string_value(document.title);
    w.key("description");
    w.string_value(document.description);
    w.key("author");
    w.string_value(document.author);
    w.key("site_name");
    w.string_value(document.site_name);
    w.key("language");
    w.string_value(document.language);
    w.key("published_at");
    w.string_value(document.published_at);
    w.key("format");
    w.string_value(document.format);
    w.key("url");
    w.string_value(document.final_url.empty() ? document.requested_url
                                               : document.final_url);
    w.key("requested_url");
    w.string_value(document.requested_url);
    w.key("final_url");
    w.string_value(document.final_url);
    w.key("canonical_url");
    w.string_value(document.canonical_url);
    w.key("source");
    w.string_value(document.source_url);
    w.key("category");
    w.string_value(host_of(document.source_url));
    w.key("content_type");
    w.string_value(document.content_type);
    w.key("http_status");
    w.int_value(document.http_status);
    w.key("fetched_at");
    w.int_value(document.fetched_at);
    w.key("encoding");
    w.string_value(document.encoding);
    w.key("encoding_source");
    w.string_value(document.encoding_source);
    w.key("encoding_fallback");
    w.bool_value(document.encoding_fallback);
    w.key("encoding_replacements");
    w.uint_value(document.encoding_replacements);
    w.key("truncated");
    w.bool_value(document.truncated);
    w.key("body_decompressed");
    w.bool_value(document.body_decompressed);
    w.key("body_truncated");
    w.bool_value(document.body_truncated);
    w.key("char_count");
    w.uint_value(document.char_count);
    w.key("word_count");
    w.uint_value(document.word_count);
    w.key("link_count");
    w.uint_value(document.link_count);
    w.key("text");
    w.string_value(document.text);
    w.key("context");
    w.string_value(document.text);
    if (document.has_full_text) {
        w.key("full_text");
        w.string_value(document.full_text);
    }
    w.key("metadata");
    w.string_map(document.metadata);
    w.key("headings");
    w.string_array(document.headings);
    w.key("links");
    write_links(w, document.links);
    w.key("warnings");
    w.string_array(document.warnings);
    w.key("format_error");
    w.string_value(document.format_error);
    w.key("redirect_chain");
    w.string_array(document.redirect_chain);
    w.key("fingerprint");
    write_fingerprint(w, document);
    w.key("quality");
    write_quality(w, document.quality);
    w.key("chunks");
    write_chunks(w, document.chunks);
    w.end_object();
    if (pretty) w.out.push_back('\n');
    return w.out;
}

std::string document_to_jsonl(const StructuredDocument& document) {
    return document_to_json(document, false) + "\n";
}

std::string documents_to_jsonl(const std::vector<StructuredDocument>& documents) {
    std::string out;
    for (const StructuredDocument& d : documents) {
        out += document_to_jsonl(d);
    }
    return out;
}

std::string document_to_legacy_json(const StructuredDocument& document, bool pretty) {
    JsonWriter w(pretty);
    w.begin_object();
    w.key("kind");
    w.string_value("document");
    w.key("title");
    w.string_value(document.title);
    w.key("question");
    w.string_value("");
    w.key("answer");
    w.string_value("");
    w.key("context");
    w.string_value(document.text);
    w.key("category");
    w.string_value(host_of(document.source_url.empty() ? document.final_url
                                                      : document.source_url));
    w.key("source");
    w.string_value(document.source_url.empty()
                       ? (document.final_url.empty() ? document.requested_url
                                                     : document.final_url)
                       : document.source_url);
    w.key("language");
    w.string_value(document.language.empty() ? "en" : document.language);
    w.end_object();
    return w.out;
}

}  // namespace qwan::scrape
