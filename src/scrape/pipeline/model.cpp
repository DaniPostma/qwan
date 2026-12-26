#include "model.hpp"

#include <algorithm>
#include <set>
#include <sstream>

namespace qwan::pipeline {

namespace {

std::string scalar_to_string(const JsonValue& v) {
    switch (v.type()) {
        case JsonValue::Type::String: return v.as_string();
        case JsonValue::Type::Int: return std::to_string(v.as_int());
        case JsonValue::Type::Double: return format_double(v.as_double(), 6);
        case JsonValue::Type::Bool: return v.as_bool() ? "true" : "false";
        case JsonValue::Type::Null: return "";
        default: return v.dump(0);
    }
}

std::string get_first_string(const JsonValue& obj, const std::vector<std::string>& keys) {
    for (const std::string& key : keys) {
        const JsonValue* v = obj.find(key);
        if (v && v->is_string() && !v->as_string().empty()) return v->as_string();
    }
    return "";
}

bool looks_like_html(std::string_view text) {
    std::string lower = lower_ascii(text.substr(0, std::min<size_t>(text.size(), 4096)));
    if (lower.find("<html") != std::string::npos ||
        lower.find("<!doctype html") != std::string::npos ||
        lower.find("<body") != std::string::npos ||
        lower.find("<article") != std::string::npos) {
        return true;
    }
    size_t opens = 0;
    for (size_t i = 0; i + 1 < lower.size(); ++i) {
        if (lower[i] == '<' && ((lower[i + 1] >= 'a' && lower[i + 1] <= 'z') ||
                                lower[i + 1] == '/' || lower[i + 1] == '!')) {
            ++opens;
        }
    }
    return opens >= 4;
}

bool path_looks_html(const std::string& path) {
    std::string lower = lower_ascii(path);
    return ends_with(lower, ".html") || ends_with(lower, ".htm") ||
           ends_with(lower, ".xhtml");
}

std::string path_stem(const std::string& path) {
    size_t slash = path.find_last_of("/\\");
    std::string name = (slash == std::string::npos) ? path : path.substr(slash + 1);
    size_t dot = name.find_last_of('.');
    return dot == std::string::npos ? name : name.substr(0, dot);
}

}  // namespace

bool parse_document_json(const JsonValue& value, const std::string& source_path,
                         Document* out, std::string* error) {
    if (!out) return false;
    if (!value.is_object()) {
        if (error) *error = "document JSON value is not an object";
        return false;
    }
    Document doc;
    doc.kind = get_first_string(value, {"kind", "type"});
    if (doc.kind.empty()) doc.kind = "document";
    doc.source = get_first_string(value, {"source", "url", "uri"});
    if (doc.source.empty()) doc.source = source_path;
    doc.title = get_first_string(value, {"title", "topic", "heading"});
    doc.question = get_first_string(value, {"question", "prompt", "query"});
    doc.answer = get_first_string(value, {"answer", "response", "completion"});
    doc.category = get_first_string(value, {"category", "site", "domain"});
    doc.language = get_first_string(value, {"language", "lang", "locale"});
    doc.text = get_first_string(value, {"text", "content", "context", "body", "markdown"});

    if (doc.text.empty() && !doc.answer.empty()) {
        if (!doc.question.empty()) {
            doc.text = doc.question + "\n" + doc.answer;
            if (doc.kind == "document") doc.kind = "qa";
        } else {
            doc.text = doc.answer;
        }
    } else if (doc.text.empty() && !doc.question.empty()) {
        doc.text = doc.question;
    }

    const JsonValue* idv = value.find("id");
    if (idv && (idv->is_string() || idv->is_number())) {
        std::string given = scalar_to_string(*idv);
        if (!given.empty()) doc.metadata["given_id"] = given;
    }
    // Preserve extra scalar metadata, excluding fields already modeled.
    static const std::set<std::string> modeled = {
        "id", "kind", "type", "source", "url", "uri", "title", "topic", "heading",
        "question", "prompt", "query", "answer", "response", "completion", "category",
        "site", "domain", "language", "lang", "locale", "text", "content", "context",
        "body", "markdown",
    };
    for (const auto& kv : value.members()) {
        if (modeled.count(kv.first)) continue;
        if (kv.second.is_object() || kv.second.is_array()) {
            doc.metadata[kv.first] = kv.second.dump(0);
        } else {
            doc.metadata[kv.first] = scalar_to_string(kv.second);
        }
    }
    if (doc.text.empty() && doc.title.empty() && doc.answer.empty()) {
        if (error) *error = "document has no text/content/answer field";
        return false;
    }
    if (doc.title.empty()) doc.title = doc.question;
    *out = std::move(doc);
    return true;
}

bool parse_document_json_string(std::string_view json, const std::string& source_path,
                                std::vector<Document>* out, std::string* error) {
    if (!out) return false;
    JsonValue value;
    std::string parse_error;
    size_t offset = 0;
    if (!JsonValue::parse(json, &value, &parse_error, &offset)) {
        if (error) {
            *error = "JSON parse error at byte " + std::to_string(offset) + ": " + parse_error;
        }
        return false;
    }
    if (value.is_array()) {
        for (size_t i = 0; i < value.items().size(); ++i) {
            Document doc;
            std::string item_error;
            if (!parse_document_json(value.items()[i], source_path, &doc, &item_error)) {
                if (error) {
                    *error = "document[" + std::to_string(i) + "]: " + item_error;
                }
                return false;
            }
            doc.metadata["record_index"] = std::to_string(i);
            out->push_back(std::move(doc));
        }
        return true;
    }
    if (value.is_object()) {
        const JsonValue* docs = value.find("documents");
        if (docs && docs->is_array()) {
            for (size_t i = 0; i < docs->items().size(); ++i) {
                Document doc;
                std::string item_error;
                if (!parse_document_json(docs->items()[i], source_path, &doc, &item_error)) {
                    if (error) {
                        *error = "documents[" + std::to_string(i) + "]: " + item_error;
                    }
                    return false;
                }
                doc.metadata["record_index"] = std::to_string(i);
                out->push_back(std::move(doc));
            }
            return true;
        }
        Document doc;
        if (!parse_document_json(value, source_path, &doc, error)) return false;
        out->push_back(std::move(doc));
        return true;
    }
    if (error) *error = "top-level JSON must be an object or array";
    return false;
}

bool parse_document_text_blob(std::string_view blob, const std::string& source_path,
                              const std::string& extension, std::vector<Document>* out,
                              std::string* error) {
    if (!out) return false;
    std::string ext = lower_ascii(extension);
    Document doc;
    doc.kind = "text";
    doc.source = source_path;
    doc.title = path_stem(source_path);
    if (ext == ".html" || ext == ".htm" || ext == ".xhtml") {
        doc.text = html_to_text(blob);
        doc.metadata["format"] = "html";
    } else if (ext == ".md" || ext == ".markdown") {
        doc.text = std::string(blob);
        doc.metadata["format"] = "markdown";
    } else if (ext == ".csv") {
        doc.text = std::string(blob);
        doc.metadata["format"] = "csv";
    } else {
        doc.text = std::string(blob);
        doc.metadata["format"] = "text";
    }
    if (doc.text.empty()) {
        if (error) *error = "empty text source: " + source_path;
        return false;
    }
    out->push_back(std::move(doc));
    return true;
}

static bool is_boilerplate_line(const std::string& lower_line,
                                const std::vector<std::string>& needles) {
    for (const std::string& n : needles) {
        if (!n.empty() && lower_line.find(n) != std::string::npos) return true;
    }
    return false;
}

std::string clean_text(std::string_view input, const CleanConfig& config,
                       CleanStats* stats_out) {
    CleanStats stats;
    stats.input_bytes = input.size();
    std::string text(input);

    if (config.normalize_crlf) {
        std::string normalized;
        normalized.reserve(text.size());
        for (size_t i = 0; i < text.size(); ++i) {
            if (text[i] == '\r') {
                if (i + 1 < text.size() && text[i + 1] == '\n') continue;
                normalized.push_back('\n');
            } else {
                normalized.push_back(text[i]);
            }
        }
        text.swap(normalized);
    }

    if (config.ensure_utf8) {
        uint64_t replaced = 0;
        text = sanitize_utf8(text, &replaced);
        stats.invalid_utf8_replaced = replaced;
    }
    // Strip a UTF-8 BOM if present.
    if (text.size() >= 3 && static_cast<unsigned char>(text[0]) == 0xEF &&
        static_cast<unsigned char>(text[1]) == 0xBB &&
        static_cast<unsigned char>(text[2]) == 0xBF) {
        text.erase(0, 3);
    }

    if (config.strip_html && looks_like_html(text)) {
        text = html_to_text(text);
        stats.html_stripped = true;
    }

    if (config.drop_control_chars) {
        std::string cleaned;
        cleaned.reserve(text.size());
        for (char c : text) {
            unsigned char u = static_cast<unsigned char>(c);
            if (u == 0) {
                ++stats.control_chars_removed;
                continue;
            }
            if (u < 0x20 && u != '\n' && u != '\t') {
                if (u == '\r') {
                    cleaned.push_back('\n');
                } else {
                    cleaned.push_back(' ');
                }
                ++stats.control_chars_removed;
                continue;
            }
            if (u == 0x7F) {
                ++stats.control_chars_removed;
                continue;
            }
            cleaned.push_back(c);
        }
        text.swap(cleaned);
    }

    std::vector<std::string> lines = split_lines(text);
    std::vector<std::string> kept_lines;
    kept_lines.reserve(lines.size());
    std::set<std::string> seen_long_lines;
    uint64_t drops = 0;

    for (std::string line : lines) {
        if (config.normalize_whitespace) {
            std::string collapsed;
            collapsed.reserve(line.size());
            bool prev_space = true;
            for (char c : line) {
                if (c == ' ' || c == '\t' || c == '\f' || c == '\v') {
                    if (!prev_space) {
                        collapsed.push_back(' ');
                        prev_space = true;
                    }
                } else {
                    collapsed.push_back(c);
                    prev_space = false;
                }
            }
            while (!collapsed.empty() && collapsed.back() == ' ') collapsed.pop_back();
            line.swap(collapsed);
        }
        if (line.empty()) {
            // Keep at most one blank line in a row; trailing blanks are dropped
            // during final trimming.
            if (!kept_lines.empty() && !kept_lines.back().empty()) kept_lines.push_back("");
            continue;
        }
        if (line.size() < config.min_line_chars) {
            ++stats.boilerplate_lines_removed;
            continue;
        }
        std::string lower = lower_ascii(line);
        if (config.drop_boilerplate_lines &&
            is_boilerplate_line(lower, config.boilerplate_substrings)) {
            ++stats.boilerplate_lines_removed;
            continue;
        }
        if (config.dedupe_repeated_lines && line.size() >= 40) {
            if (!seen_long_lines.insert(line).second) {
                ++stats.duplicate_lines_removed;
                continue;
            }
        }
        if (config.max_repeated_line_drops > 0 && drops >= config.max_repeated_line_drops) {
            // Remaining lines are kept; limit only applies to drops above.
        }
        kept_lines.push_back(std::move(line));
    }
    while (!kept_lines.empty() && kept_lines.back().empty()) kept_lines.pop_back();
    while (!kept_lines.empty() && kept_lines.front().empty()) kept_lines.erase(kept_lines.begin());

    std::string result = join_strings(kept_lines, "\n");
    if (config.lowercase) result = lower_ascii(result);
    if (stats_out) *stats_out = stats;
    return result;
}

std::string compute_document_id(const Document& doc) {
    std::string key = doc.source;
    key.push_back('\n');
    key.append(doc.title);
    key.push_back('\n');
    key.append(doc.text);
    return "doc-" + sha256_hex(key).substr(0, 24);
}

std::string compute_chunk_id(const std::string& doc_id, uint32_t ordinal,
                             const std::string& text) {
    std::string key = doc_id;
    key.push_back(':');
    key.append(std::to_string(ordinal));
    key.push_back(':');
    key.append(sha256_hex(text));
    return "chk-" + sha256_hex(key).substr(0, 24);
}

void finalize_document(Document* doc, const CleanConfig& config, CleanStats* stats) {
    if (!doc) return;
    CleanStats local;
    doc->text = clean_text(doc->text, config, &local);
    if (stats) *stats = local;
    doc->content_hash = sha256_hex(doc->text);
    doc->id = compute_document_id(*doc);
    if (doc->title.empty()) {
        size_t nl = doc->text.find('\n');
        std::string first = doc->text.substr(0, std::min<size_t>(nl, 80));
        doc->title = trim_copy(first);
    }
}

JsonValue chunk_to_json(const Chunk& chunk, bool include_text, bool include_token_ids) {
    JsonValue obj = JsonValue::object();
    obj.set("schema", JsonValue(kCorpusChunkSchema));
    obj.set("id", JsonValue(chunk.id));
    obj.set("doc_id", JsonValue(chunk.doc_id));
    obj.set("ordinal", JsonValue(static_cast<int64_t>(chunk.ordinal)));
    obj.set("hash", JsonValue(chunk.hash));
    obj.set("token_count", JsonValue(static_cast<int64_t>(chunk.token_count)));
    obj.set("char_start", JsonValue::unsigned_int(chunk.char_start));
    obj.set("char_end", JsonValue::unsigned_int(chunk.char_end));
    obj.set("token_start", JsonValue(static_cast<int64_t>(chunk.token_start)));
    obj.set("token_end", JsonValue(static_cast<int64_t>(chunk.token_end)));
    obj.set("quality", JsonValue(chunk.quality));
    obj.set("source", JsonValue(chunk.source));
    if (!chunk.title.empty()) obj.set("title", JsonValue(chunk.title));
    if (!chunk.language.empty()) obj.set("language", JsonValue(chunk.language));
    if (!chunk.category.empty()) obj.set("category", JsonValue(chunk.category));
    if (!chunk.metadata.empty()) {
        JsonValue meta = JsonValue::object();
        for (const auto& kv : chunk.metadata) meta.set(kv.first, JsonValue(kv.second));
        obj.set("metadata", std::move(meta));
    }
    if (include_text) obj.set("text", JsonValue(chunk.text));
    if (include_token_ids && !chunk.token_ids.empty()) {
        JsonValue ids = JsonValue::array();
        for (int32_t id : chunk.token_ids) ids.push(JsonValue(static_cast<int64_t>(id)));
        obj.set("token_ids", std::move(ids));
    }
    return obj;
}

bool chunk_from_json(const JsonValue& value, Chunk* out, std::string* error) {
    if (!out) return false;
    if (!value.is_object()) {
        if (error) *error = "chunk record is not an object";
        return false;
    }
    Chunk c;
    c.id = value.get_string("id");
    c.doc_id = value.get_string("doc_id");
    c.ordinal = static_cast<uint32_t>(value.get_uint("ordinal"));
    c.text = value.get_string("text");
    c.hash = value.get_string("hash");
    c.token_count = static_cast<uint32_t>(value.get_uint("token_count"));
    c.char_start = value.get_uint("char_start");
    c.char_end = value.get_uint("char_end");
    c.token_start = static_cast<uint32_t>(value.get_uint("token_start"));
    c.token_end = static_cast<uint32_t>(value.get_uint("token_end"));
    c.quality = value.get_double("quality");
    c.source = value.get_string("source");
    c.title = value.get_string("title");
    c.language = value.get_string("language");
    c.category = value.get_string("category");
    if (const JsonValue* meta = value.get_object("metadata")) {
        for (const auto& kv : meta->members()) {
            if (kv.second.is_string()) c.metadata[kv.first] = kv.second.as_string();
            else c.metadata[kv.first] = kv.second.dump(0);
        }
    }
    if (const JsonValue* ids = value.get_array("token_ids")) {
        c.token_ids.reserve(ids->items().size());
        for (const JsonValue& idv : ids->items()) {
            c.token_ids.push_back(static_cast<int32_t>(idv.as_int()));
        }
    }
    if (c.id.empty() && !c.doc_id.empty()) {
        c.id = compute_chunk_id(c.doc_id, c.ordinal, c.text);
    }
    if (c.hash.empty() && !c.text.empty()) c.hash = sha256_hex(c.text);
    *out = std::move(c);
    return true;
}

}  // namespace qwan::pipeline
