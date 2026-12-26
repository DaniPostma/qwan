#include "builtin_tools.hpp"

#include "builtin_utils.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <limits>
#include <string>
#include <system_error>
#include <unordered_map>
#include <utility>
#include <vector>

namespace qwan {
namespace reasoning {
namespace tools {

namespace {

namespace fs = std::filesystem;

constexpr std::size_t kMaxSnippetByteLimit = 4096;

std::string ascii_lower(std::string value) {
    for (char& c : value) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return value;
}

bool is_word_byte(unsigned char c) {
    return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') ||
           (c >= 'A' && c <= 'Z') || c == '_' || c >= 0x80;
}

std::vector<std::string> tokenize(const std::string& text,
                                  bool case_sensitive) {
    std::vector<std::string> tokens;
    std::string current;
    current.reserve(32);
    for (unsigned char raw : text) {
        if (is_word_byte(raw)) {
            char c = static_cast<char>(raw);
            if (!case_sensitive && c >= 'A' && c <= 'Z') {
                c = static_cast<char>(c - 'A' + 'a');
            }
            current.push_back(c);
        } else if (!current.empty()) {
            tokens.push_back(std::move(current));
            current.clear();
            current.reserve(32);
        }
    }
    if (!current.empty()) tokens.push_back(std::move(current));
    return tokens;
}

bool extension_allowed(const fs::path& file,
                       const std::vector<std::string>& extensions) {
    if (extensions.empty()) return true;
    const std::string ext = ascii_lower(file.extension().generic_string());
    if (ext.empty()) return false;
    for (const auto& configured : extensions) {
        std::string normalized = ascii_lower(configured);
        if (normalized.empty()) continue;
        if (normalized[0] != '.') normalized.insert(normalized.begin(), '.');
        if (normalized == ext) return true;
    }
    return false;
}

bool set_error(std::string* error, const std::string& message) {
    if (error != nullptr) *error = message;
    return false;
}

std::string normalize_whitespace(std::string value) {
    for (char& c : value) {
        if (c == '\n' || c == '\r' || c == '\t' || c == '\v' || c == '\f') {
            c = ' ';
        }
    }
    return value;
}

std::string trim_spaces(const std::string& value) {
    std::size_t begin = 0;
    while (begin < value.size() && value[begin] == ' ') ++begin;
    std::size_t end = value.size();
    while (end > begin && value[end - 1] == ' ') --end;
    return value.substr(begin, end - begin);
}

std::size_t utf8_advance(const std::string& text, std::size_t pos,
                         std::size_t end) {
    while (pos < end &&
           (static_cast<unsigned char>(text[pos]) & 0xC0) == 0x80) {
        ++pos;
    }
    return pos;
}

std::size_t utf8_retreat(const std::string& text, std::size_t begin,
                         std::size_t end) {
    while (end > begin && end < text.size() &&
           (static_cast<unsigned char>(text[end]) & 0xC0) == 0x80) {
        --end;
    }
    return end;
}

std::string make_snippet(const std::string& text,
                         const std::vector<std::string>& terms,
                         bool case_sensitive, std::size_t max_bytes) {
    if (text.empty()) return "";
    if (max_bytes == 0) max_bytes = 1;
    const std::string haystack =
        case_sensitive ? text : ascii_lower(text);
    std::size_t match_offset = std::string::npos;
    for (const auto& term : terms) {
        if (term.empty()) continue;
        const std::string needle =
            case_sensitive ? term : ascii_lower(term);
        const std::size_t pos = haystack.find(needle);
        if (pos != std::string::npos &&
            (match_offset == std::string::npos || pos < match_offset)) {
            match_offset = pos;
        }
    }
    if (match_offset == std::string::npos) match_offset = 0;

    std::string raw;
    bool prefix = false;
    bool suffix = false;
    if (text.size() <= max_bytes) {
        raw = text;
    } else if (max_bytes <= 3) {
        const std::size_t start =
            match_offset < text.size() ? match_offset : 0;
        raw = text.substr(start, max_bytes);
    } else {
        const std::size_t context_before = max_bytes / 3;
        std::size_t start = match_offset > context_before
                                ? match_offset - context_before
                                : 0;
        if (start >= text.size()) start = 0;
        prefix = start > 0;
        std::size_t budget = prefix ? max_bytes - 3 : max_bytes;
        const std::size_t remaining = text.size() - start;
        std::size_t end = start + (budget < remaining ? budget : remaining);
        suffix = end < text.size();
        if (suffix) {
            if (budget > 3) {
                budget -= 3;
                const std::size_t remain2 = text.size() - start;
                end = start + (budget < remain2 ? budget : remain2);
            } else {
                suffix = false;
            }
        }
        std::size_t adjusted_start = utf8_advance(text, start, end);
        std::size_t adjusted_end = utf8_retreat(text, adjusted_start, end);
        if (adjusted_end <= adjusted_start) {
            adjusted_start = start;
            adjusted_end = end;
        }
        raw = text.substr(adjusted_start, adjusted_end - adjusted_start);
    }

    std::string cleaned = trim_spaces(normalize_whitespace(std::move(raw)));
    std::string snippet;
    if (prefix) snippet += "...";
    snippet += cleaned;
    if (suffix) snippet += "...";
    return snippet;
}

}  // namespace

// ---------------------------------------------------------------------------
// LocalCorpus
// ---------------------------------------------------------------------------

void LocalCorpus::add_document(std::string id, std::string title,
                               std::string text, std::string path) {
    if (id.empty()) {
        std::size_t counter = documents_.size();
        do {
            id = "doc-" + std::to_string(counter);
            ++counter;
            bool exists = false;
            for (const auto& doc : documents_) {
                if (doc.id == id) {
                    exists = true;
                    break;
                }
            }
            if (!exists) break;
        } while (true);
    }
    CorpusDocument doc;
    doc.id = std::move(id);
    doc.title = std::move(title);
    doc.text = std::move(text);
    doc.path = std::move(path);
    documents_.push_back(std::move(doc));
}

bool LocalCorpus::add_file(const std::string& path, std::string* error,
                           const CorpusLoadConfig& config) {
    if (path.empty()) return set_error(error, "path is empty");
    fs::path canonical;
    std::string path_error;
    if (!detail::canonicalize_path(path, canonical, path_error)) {
        return set_error(error, path_error);
    }
    if (!extension_allowed(canonical, config.extensions)) {
        return set_error(error,
                         "file extension is not in the configured allowlist: " +
                             canonical.generic_string());
    }
    std::error_code ec;
    const fs::file_status status = fs::status(canonical, ec);
    if (ec || !fs::exists(status)) {
        return set_error(error,
                         "file not found: " + canonical.generic_string());
    }
    if (fs::is_directory(status)) {
        return set_error(error, "path is a directory: " +
                                   canonical.generic_string());
    }
    if (!fs::is_regular_file(status)) {
        return set_error(error, "path is not a regular file: " +
                                   canonical.generic_string());
    }
    const std::uint64_t max_bytes =
        config.max_file_bytes == 0 ? 1 : config.max_file_bytes;
    const std::uintmax_t file_size = fs::file_size(canonical, ec);
    if (ec) {
        return set_error(error, "failed to stat file: " + ec.message());
    }
    if (file_size > static_cast<std::uintmax_t>(max_bytes)) {
        return set_error(error, "file exceeds max_file_bytes (" +
                                   std::to_string(max_bytes) + "): " +
                                   canonical.generic_string());
    }
    if (file_size > static_cast<std::uintmax_t>(
                        std::numeric_limits<std::size_t>::max())) {
        return set_error(error, "file is too large to load into memory: " +
                                   canonical.generic_string());
    }
    std::ifstream input(canonical, std::ios::binary);
    if (!input.is_open()) {
        return set_error(error,
                         "failed to open file: " + canonical.generic_string());
    }
    std::string content;
    if (file_size > 0) {
        content.reserve(static_cast<std::size_t>(file_size));
    }
    char buffer[65536];
    std::uint64_t total = 0;
    while (input) {
        input.read(buffer, static_cast<std::streamsize>(sizeof(buffer)));
        const std::streamsize got = input.gcount();
        if (got > 0) {
            total += static_cast<std::uint64_t>(got);
            if (total > max_bytes) {
                return set_error(error, "file exceeds max_file_bytes while "
                                        "reading: " +
                                            canonical.generic_string());
            }
            content.append(buffer, static_cast<std::size_t>(got));
        }
        if (!input) break;
    }
    if (input.bad()) {
        return set_error(error,
                         "failed while reading file: " +
                             canonical.generic_string());
    }
    if (content.find('\0') != std::string::npos) {
        return set_error(error, "binary file contains NUL bytes: " +
                                   canonical.generic_string());
    }
    if (content.size() >= 3 &&
        static_cast<unsigned char>(content[0]) == 0xEF &&
        static_cast<unsigned char>(content[1]) == 0xBB &&
        static_cast<unsigned char>(content[2]) == 0xBF) {
        content.erase(0, 3);
    }
    const std::string id = canonical.generic_string();
    const std::string title = canonical.filename().generic_string();
    add_document(id, title, std::move(content), id);
    return true;
}

bool LocalCorpus::add_directory(const std::string& path, std::string* error,
                                const CorpusLoadConfig& config) {
    if (path.empty()) return set_error(error, "path is empty");
    fs::path base;
    std::string path_error;
    if (!detail::canonicalize_path(path, base, path_error)) {
        return set_error(error, path_error);
    }
    std::error_code ec;
    const fs::file_status status = fs::status(base, ec);
    if (ec || !fs::exists(status)) {
        return set_error(error,
                         "directory not found: " + base.generic_string());
    }
    if (!fs::is_directory(status)) {
        return set_error(error,
                         "path is not a directory: " + base.generic_string());
    }
    std::vector<fs::path> files;
    const fs::directory_options options =
        fs::directory_options::skip_permission_denied;
    if (config.recursive) {
        fs::recursive_directory_iterator it(base, options, ec);
        if (ec) {
            return set_error(error, "failed to open directory: " +
                                       ec.message());
        }
        const fs::recursive_directory_iterator end;
        while (it != end) {
            const fs::file_status entry_status =
                it->symlink_status(ec);
            if (!ec && fs::is_regular_file(entry_status)) {
                if (extension_allowed(it->path(), config.extensions)) {
                    files.push_back(it->path());
                }
            }
            ec.clear();
            it.increment(ec);
            if (ec) {
                return set_error(error, "directory traversal failed: " +
                                           ec.message());
            }
        }
    } else {
        fs::directory_iterator it(base, options, ec);
        if (ec) {
            return set_error(error, "failed to open directory: " +
                                       ec.message());
        }
        const fs::directory_iterator end;
        while (it != end) {
            const fs::file_status entry_status =
                it->symlink_status(ec);
            if (!ec && fs::is_regular_file(entry_status)) {
                if (extension_allowed(it->path(), config.extensions)) {
                    files.push_back(it->path());
                }
            }
            ec.clear();
            it.increment(ec);
            if (ec) {
                return set_error(error, "directory traversal failed: " +
                                           ec.message());
            }
        }
    }
    std::sort(files.begin(), files.end(),
              [](const fs::path& a, const fs::path& b) {
                  return a.generic_string() < b.generic_string();
              });
    for (const auto& file : files) {
        std::string ignored_error;
        // Binary, oversized, or unreadable files are skipped during directory
        // ingestion; add_file reports the reason to callers that target one.
        add_file(file.generic_string(), &ignored_error, config);
    }
    return true;
}

void LocalCorpus::clear() { documents_.clear(); }

LocalCorpus::SearchResponse LocalCorpus::search(
    const std::string& query, const SearchOptions& options) const {
    SearchResponse response;
    response.query = query;
    response.mode = options.mode == "lexical" ? "lexical" : "bm25";
    const bool case_sensitive = options.case_sensitive;
    const std::size_t max_snippet_bytes =
        options.max_snippet_bytes == 0 ? 1 : options.max_snippet_bytes;

    const std::vector<std::string> query_tokens =
        tokenize(query, case_sensitive);
    if (query_tokens.empty() || documents_.empty()) return response;

    std::unordered_map<std::string, std::uint64_t> query_tf;
    for (const auto& token : query_tokens) ++query_tf[token];
    std::vector<std::string> unique_terms;
    unique_terms.reserve(query_tf.size());
    for (const auto& entry : query_tf) unique_terms.push_back(entry.first);
    std::sort(unique_terms.begin(), unique_terms.end());

    const std::size_t doc_count = documents_.size();
    std::vector<std::unordered_map<std::string, std::uint32_t>> doc_tf(
        doc_count);
    std::vector<std::uint64_t> doc_len(doc_count, 0);
    std::uint64_t total_len = 0;
    for (std::size_t i = 0; i < doc_count; ++i) {
        std::string combined;
        combined.reserve(documents_[i].title.size() +
                         documents_[i].text.size() + 1);
        combined += documents_[i].title;
        combined.push_back('\n');
        combined += documents_[i].text;
        const std::vector<std::string> tokens =
            tokenize(combined, case_sensitive);
        doc_len[i] = static_cast<std::uint64_t>(tokens.size());
        total_len += doc_len[i];
        for (const auto& token : tokens) {
            ++doc_tf[i][token];
        }
    }
    std::unordered_map<std::string, std::uint64_t> doc_freq;
    for (std::size_t i = 0; i < doc_count; ++i) {
        for (const auto& entry : doc_tf[i]) {
            ++doc_freq[entry.first];
        }
    }
    const double average_len =
        doc_count == 0 ? 0.0
                       : static_cast<double>(total_len) /
                             static_cast<double>(doc_count);
    const double k1 = 1.2;
    const double b = 0.75;
    const bool lexical = response.mode == "lexical";

    std::vector<SearchHit> hits;
    for (std::size_t i = 0; i < doc_count; ++i) {
        double score = 0.0;
        std::vector<std::string> matched_terms;
        for (const auto& term : unique_terms) {
            const auto tf_it = doc_tf[i].find(term);
            if (tf_it == doc_tf[i].end()) continue;
            const auto df_it = doc_freq.find(term);
            const std::uint64_t df =
                df_it == doc_freq.end() ? 0 : df_it->second;
            if (df == 0) continue;
            const double tf = static_cast<double>(tf_it->second);
            const double qtf =
                static_cast<double>(query_tf.at(term));
            if (lexical) {
                score += qtf * tf;
            } else {
                const double idf = std::log(
                    1.0 + (static_cast<double>(doc_count) -
                               static_cast<double>(df) +
                           0.5) /
                              (static_cast<double>(df) + 0.5));
                const double dl =
                    static_cast<double>(doc_len[i]);
                const double norm =
                    1.0 - b + b * (average_len > 0.0 ? dl / average_len
                                                      : 1.0);
                const double denominator = tf + k1 * norm;
                if (denominator > 0.0) {
                    score += qtf * idf *
                             (tf * (k1 + 1.0) / denominator);
                }
            }
            matched_terms.push_back(term);
        }
        if (score <= 0.0 || matched_terms.empty()) continue;
        SearchHit hit;
        hit.id = documents_[i].id;
        hit.title = documents_[i].title;
        hit.path = documents_[i].path;
        hit.score = score;
        const std::string& snippet_source = documents_[i].text.empty()
                                                ? documents_[i].title
                                                : documents_[i].text;
        hit.snippet = make_snippet(snippet_source, matched_terms,
                                   case_sensitive, max_snippet_bytes);
        hit.matched_terms = std::move(matched_terms);
        hits.push_back(std::move(hit));
    }

    std::stable_sort(hits.begin(), hits.end(),
                     [](const SearchHit& a, const SearchHit& b) {
                         if (a.score != b.score) return a.score > b.score;
                         if (a.id != b.id) return a.id < b.id;
                         return a.path < b.path;
                     });
    response.total_matches = hits.size();
    const std::size_t limit =
        options.top_k < hits.size() ? options.top_k : hits.size();
    if (limit < hits.size()) hits.resize(limit);
    response.hits = std::move(hits);
    return response;
}

// ---------------------------------------------------------------------------
// CorpusSearchTool
// ---------------------------------------------------------------------------

CorpusSearchTool::CorpusSearchTool(std::shared_ptr<LocalCorpus> corpus,
                                   CorpusSearchConfig config)
    : corpus_(std::move(corpus)), config_(std::move(config)) {
    if (!corpus_) corpus_ = std::make_shared<LocalCorpus>();
    if (config_.max_top_k == 0) config_.max_top_k = 1;
    if (config_.default_top_k == 0) config_.default_top_k = 1;
    if (config_.default_top_k > config_.max_top_k) {
        config_.default_top_k = config_.max_top_k;
    }
    if (config_.max_query_length == 0) config_.max_query_length = 1;
    if (config_.max_snippet_bytes == 0) config_.max_snippet_bytes = 1;
    if (config_.max_snippet_bytes > kMaxSnippetByteLimit) {
        config_.max_snippet_bytes = kMaxSnippetByteLimit;
    }
}

ToolSpec CorpusSearchTool::spec() const {
    ToolSpec spec;
    spec.name = "corpus_search";
    spec.description =
        "Search the local in-memory document corpus using deterministic BM25 "
        "or lexical term matching. Returns ranked hits with scores, matched "
        "terms, and bounded text snippets. No network or filesystem access "
        "happens during a search.";
    spec.category = "retrieval";
    spec.read_only = true;
    spec.mutating = false;
    spec.idempotent = true;
    Schema params = detail::make_object("corpus_search arguments");
    detail::add_property(
        params, "query",
        detail::make_string("Search query text", 1,
                             config_.max_query_length),
        true);
    Schema top_k = detail::make_integer(
        "Maximum number of hits to return", true, 1.0, true,
        static_cast<double>(config_.max_top_k));
    top_k.has_default = true;
    top_k.default_value =
        Json::number(static_cast<double>(config_.default_top_k));
    detail::add_property(params, "top_k", std::move(top_k), false);
    detail::add_property(
        params, "mode",
        detail::make_enum("Ranking mode", {"bm25", "lexical"}, true, "bm25"),
        false);
    detail::add_property(
        params, "case_sensitive",
        detail::make_boolean("Match tokens case-sensitively", true, false),
        false);
    Schema snippet = detail::make_integer(
        "Maximum snippet length in bytes", true, 1.0, true,
        static_cast<double>(kMaxSnippetByteLimit));
    snippet.has_default = true;
    snippet.default_value = Json::number(
        static_cast<double>(config_.max_snippet_bytes));
    detail::add_property(params, "max_snippet_bytes", std::move(snippet),
                         false);
    spec.parameters = std::move(params);
    return spec;
}

ToolResult CorpusSearchTool::invoke(const Json& arguments,
                                    ToolContext& context) {
    if (context.is_cancelled()) {
        return ToolResult::failure("cancelled", "corpus_search cancelled",
                                   false);
    }
    if (!corpus_) {
        return ToolResult::failure("not_configured",
                                   "corpus is not configured", false);
    }
    const Json* query_value = arguments.find("query");
    if (query_value == nullptr || !query_value->is_string()) {
        return ToolResult::failure("invalid_arguments",
                                   "query must be a string", false);
    }
    const std::string query = query_value->as_string();
    if (detail::trim_string(query).empty()) {
        return ToolResult::failure("invalid_arguments",
                                   "query must not be empty", false);
    }
    if (query.size() > config_.max_query_length) {
        return ToolResult::failure(
            "limit_exceeded",
            "query length " + std::to_string(query.size()) +
                " exceeds limit " +
                std::to_string(config_.max_query_length),
            false);
    }

    std::uint64_t top_k = config_.default_top_k;
    if (const Json* top_k_value = arguments.find("top_k")) {
        std::uint64_t parsed = 0;
        if (!detail::parse_nonnegative_int(*top_k_value, parsed) ||
            parsed == 0 || parsed > config_.max_top_k) {
            return ToolResult::failure(
                "invalid_arguments",
                "top_k must be in [1, " +
                    std::to_string(config_.max_top_k) + "]",
                false);
        }
        top_k = parsed;
    }

    std::string mode = "bm25";
    if (const Json* mode_value = arguments.find("mode")) {
        if (!mode_value->is_string()) {
            return ToolResult::failure("invalid_arguments",
                                       "mode must be a string", false);
        }
        mode = mode_value->as_string();
        if (mode != "bm25" && mode != "lexical") {
            return ToolResult::failure(
                "invalid_arguments", "mode must be 'bm25' or 'lexical'",
                false);
        }
    }

    const bool case_sensitive =
        detail::parse_bool_argument(arguments, "case_sensitive", false);

    std::uint64_t max_snippet_bytes = config_.max_snippet_bytes;
    if (const Json* snippet_value = arguments.find("max_snippet_bytes")) {
        std::uint64_t parsed = 0;
        if (!detail::parse_nonnegative_int(*snippet_value, parsed) ||
            parsed == 0 || parsed > kMaxSnippetByteLimit) {
            return ToolResult::failure(
                "invalid_arguments",
                "max_snippet_bytes must be in [1, " +
                    std::to_string(kMaxSnippetByteLimit) + "]",
                false);
        }
        max_snippet_bytes = parsed;
    }

    LocalCorpus::SearchOptions options;
    options.top_k = static_cast<std::size_t>(top_k);
    options.mode = mode;
    options.case_sensitive = case_sensitive;
    options.max_snippet_bytes =
        static_cast<std::size_t>(max_snippet_bytes);

    const LocalCorpus::SearchResponse response =
        corpus_->search(query, options);

    Json hits = Json::array();
    for (const auto& hit : response.hits) {
        Json item = Json::object();
        item.set("id", Json::string(hit.id));
        item.set("title", Json::string(hit.title));
        item.set("path", Json::string(hit.path));
        item.set("score", Json::number(hit.score));
        item.set("snippet", Json::string(hit.snippet));
        Json terms = Json::array();
        for (const auto& term : hit.matched_terms) {
            terms.push_back(Json::string(term));
        }
        item.set("matched_terms", std::move(terms));
        hits.push_back(std::move(item));
    }
    Json result = Json::object();
    result.set("query", Json::string(response.query));
    result.set("mode", Json::string(response.mode));
    result.set("top_k", Json::number(static_cast<double>(top_k)));
    result.set("total_matches",
               Json::number(
                   static_cast<double>(response.total_matches)));
    result.set("corpus_size",
               Json::number(static_cast<double>(corpus_->size())));
    result.set("hits", std::move(hits));
    return ToolResult::success(std::move(result));
}

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
