#include "common.hpp"

#include <algorithm>
#include <atomic>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <limits>
#include <sstream>

#include "json.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

namespace {

bool ascii_is_alnum(unsigned char c) noexcept {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
           (c >= '0' && c <= '9');
}

bool ascii_iequals_at(std::string_view text, std::size_t pos,
                      std::string_view needle) noexcept {
    if (pos + needle.size() > text.size()) return false;
    for (std::size_t i = 0; i < needle.size(); ++i) {
        unsigned char a = static_cast<unsigned char>(text[pos + i]);
        unsigned char b = static_cast<unsigned char>(needle[i]);
        if (std::tolower(a) != std::tolower(b)) return false;
    }
    return true;
}

bool is_word_char(unsigned char c) noexcept {
    return ascii_is_alnum(c) || c == '_' || c == '-';
}

// Returns length of a valid UTF-8 sequence at text[pos], or 0 if invalid.
std::size_t valid_utf8_length(std::string_view text, std::size_t pos) {
    const unsigned char c0 = static_cast<unsigned char>(text[pos]);
    if (c0 < 0x80) return 1;
    std::size_t len = 0;
    std::uint32_t cp = 0;
    if ((c0 & 0xE0) == 0xC0) {
        len = 2;
        cp = c0 & 0x1F;
    } else if ((c0 & 0xF0) == 0xE0) {
        len = 3;
        cp = c0 & 0x0F;
    } else if ((c0 & 0xF8) == 0xF0) {
        len = 4;
        cp = c0 & 0x07;
    } else {
        return 0;
    }
    if (pos + len > text.size()) return 0;
    for (std::size_t i = 1; i < len; ++i) {
        const unsigned char ci = static_cast<unsigned char>(text[pos + i]);
        if ((ci & 0xC0) != 0x80) return 0;
        cp = (cp << 6) | (ci & 0x3F);
    }
    if (len == 2 && cp < 0x80) return 0;
    if (len == 3 && cp < 0x800) return 0;
    if (len == 4 && (cp < 0x10000 || cp > 0x10FFFF)) return 0;
    if (cp >= 0xD800 && cp <= 0xDFFF) return 0;
    return len;
}

std::string redact_value_token(std::string_view text, std::size_t begin,
                               std::size_t& end) {
    // Handles quoted or unquoted values for key=value / key: value patterns.
    std::size_t i = begin;
    if (i < text.size() && (text[i] == '"' || text[i] == '\'')) {
        const char q = text[i];
        ++i;
        while (i < text.size() && text[i] != q) {
            if (text[i] == '\\' && i + 1 < text.size()) i += 2;
            else ++i;
        }
        end = (i < text.size()) ? i + 1 : i;
        return std::string("[REDACTED]");
    }
    while (i < text.size() && text[i] != ' ' && text[i] != '\t' &&
           text[i] != '\n' && text[i] != '\r' && text[i] != ',' &&
           text[i] != ';' && text[i] != '&') {
        ++i;
    }
    end = i;
    return std::string("[REDACTED]");
}

}  // namespace

const char* event_kind_name(TraceEventKind kind) noexcept {
    switch (kind) {
        case TraceEventKind::System: return "system";
        case TraceEventKind::User: return "user";
        case TraceEventKind::Assistant: return "assistant";
        case TraceEventKind::ToolCall: return "tool_call";
        case TraceEventKind::ToolResult: return "tool_result";
        case TraceEventKind::Reasoning: return "reasoning";
        case TraceEventKind::Observation: return "observation";
        case TraceEventKind::Error: return "error";
        case TraceEventKind::Final: return "final";
        case TraceEventKind::Other: return "other";
    }
    return "other";
}

bool parse_event_kind(std::string_view text, TraceEventKind& out) noexcept {
    const std::string k = lower_ascii(trim_copy(text));
    if (k == "system" || k == "instruction") { out = TraceEventKind::System; return true; }
    if (k == "user" || k == "human" || k == "prompt" || k == "question") {
        out = TraceEventKind::User;
        return true;
    }
    if (k == "assistant" || k == "model" || k == "agent" || k == "response" ||
        k == "bot") {
        out = TraceEventKind::Assistant;
        return true;
    }
    if (k == "tool_call" || k == "tool-call" || k == "toolcall" ||
        k == "function_call" || k == "call" || k == "action") {
        out = TraceEventKind::ToolCall;
        return true;
    }
    if (k == "tool_result" || k == "tool-result" || k == "toolresult" ||
        k == "function_result" || k == "tool" || k == "result") {
        out = TraceEventKind::ToolResult;
        return true;
    }
    if (k == "reasoning" || k == "thought" || k == "thinking" || k == "plan" ||
        k == "analysis" || k == "cot") {
        out = TraceEventKind::Reasoning;
        return true;
    }
    if (k == "observation" || k == "observe" || k == "context") {
        out = TraceEventKind::Observation;
        return true;
    }
    if (k == "error" || k == "failure" || k == "failed" || k == "exception") {
        out = TraceEventKind::Error;
        return true;
    }
    if (k == "final" || k == "final_answer" || k == "answer" || k == "output" ||
        k == "final-answer") {
        out = TraceEventKind::Final;
        return true;
    }
    if (k == "other" || k == "note" || k == "meta" || k == "event") {
        out = TraceEventKind::Other;
        return true;
    }
    return false;
}

std::uint16_t event_kind_code(std::string_view kind) noexcept {
    TraceEventKind parsed = TraceEventKind::Other;
    if (parse_event_kind(kind, parsed)) return static_cast<std::uint16_t>(parsed);
    return static_cast<std::uint16_t>(TraceEventKind::Other);
}

std::string event_kind_from_code(std::uint16_t code) {
    if (code <= static_cast<std::uint16_t>(TraceEventKind::Other)) {
        return event_kind_name(static_cast<TraceEventKind>(code));
    }
    return "other";
}

std::string canonicalize_event_kind(std::string_view kind) {
    TraceEventKind parsed = TraceEventKind::Other;
    if (parse_event_kind(kind, parsed)) return event_kind_name(parsed);
    std::string out;
    out.reserve(kind.size());
    bool last_dash = false;
    for (char ch : kind) {
        if (ch >= 'A' && ch <= 'Z') ch = static_cast<char>(ch - 'A' + 'a');
        const bool ok = ascii_is_alnum(static_cast<unsigned char>(ch)) ||
                        ch == '_' || ch == '-' || ch == '.';
        if (!ok) {
            if (!last_dash && !out.empty()) out.push_back('_');
            last_dash = true;
            continue;
        }
        last_dash = false;
        out.push_back(ch);
    }
    if (out.size() > 32) out.resize(32);
    if (out.empty()) return "other";
    return out;
}

// ---------------------------------------------------------------------------
// Accounting / budget
// ---------------------------------------------------------------------------

void Accounting::reset() noexcept { *this = Accounting(); }

std::string Accounting::to_json(bool pretty) const {
    Json root = Json::object();
    root.set("schema", Json::string("qwan.reasoning.accounting/1"));
    root.set("traces_read", Json::integer(static_cast<std::int64_t>(traces_read)));
    root.set("traces_written", Json::integer(static_cast<std::int64_t>(traces_written)));
    root.set("events_in", Json::integer(static_cast<std::int64_t>(events_in)));
    root.set("events_out", Json::integer(static_cast<std::int64_t>(events_out)));
    root.set("bytes_in", Json::integer(static_cast<std::int64_t>(bytes_in)));
    root.set("bytes_out", Json::integer(static_cast<std::int64_t>(bytes_out)));
    root.set("store_hits", Json::integer(static_cast<std::int64_t>(store_hits)));
    root.set("store_misses", Json::integer(static_cast<std::int64_t>(store_misses)));
    root.set("store_evictions", Json::integer(static_cast<std::int64_t>(store_evictions)));
    root.set("similarity_candidates",
             Json::integer(static_cast<std::int64_t>(similarity_candidates)));
    root.set("similarity_comparisons",
             Json::integer(static_cast<std::int64_t>(similarity_comparisons)));
    root.set("similarity_hits", Json::integer(static_cast<std::int64_t>(similarity_hits)));
    root.set("cache_hits", Json::integer(static_cast<std::int64_t>(cache_hits)));
    root.set("cache_misses", Json::integer(static_cast<std::int64_t>(cache_misses)));
    root.set("distill_input_events",
             Json::integer(static_cast<std::int64_t>(distill_input_events)));
    root.set("distill_output_events",
             Json::integer(static_cast<std::int64_t>(distill_output_events)));
    root.set("distill_input_bytes",
             Json::integer(static_cast<std::int64_t>(distill_input_bytes)));
    root.set("distill_output_bytes",
             Json::integer(static_cast<std::int64_t>(distill_output_bytes)));
    root.set("quality_evaluations",
             Json::integer(static_cast<std::int64_t>(quality_evaluations)));
    root.set("replay_steps", Json::integer(static_cast<std::int64_t>(replay_steps)));
    root.set("export_count", Json::integer(static_cast<std::int64_t>(export_count)));
    root.set("import_count", Json::integer(static_cast<std::int64_t>(import_count)));
    root.set("budget_rejections",
             Json::integer(static_cast<std::int64_t>(budget_rejections)));
    return root.dump(pretty ? 2 : -1);
}

bool BudgetTracker::consume_bytes(std::uint64_t n) {
    if (!limits.enabled) return true;
    if (limits.max_bytes != 0 && (n > limits.max_bytes ||
                                  bytes_used > limits.max_bytes - n)) {
        last_error = "budget_bytes_exceeded";
        return false;
    }
    bytes_used += n;
    return true;
}

bool BudgetTracker::consume_events(std::uint64_t n) {
    if (!limits.enabled) return true;
    if (limits.max_events != 0 && (n > limits.max_events ||
                                   events_used > limits.max_events - n)) {
        last_error = "budget_events_exceeded";
        return false;
    }
    events_used += n;
    return true;
}

bool BudgetTracker::consume_comparisons(std::uint64_t n) {
    if (!limits.enabled) return true;
    if (limits.max_similarity_comparisons != 0 &&
        (n > limits.max_similarity_comparisons ||
         comparisons_used > limits.max_similarity_comparisons - n)) {
        last_error = "budget_similarity_comparisons_exceeded";
        return false;
    }
    comparisons_used += n;
    return true;
}

bool BudgetTracker::consume_replay_steps(std::uint64_t n) {
    if (!limits.enabled) return true;
    if (limits.max_replay_steps != 0 &&
        (n > limits.max_replay_steps ||
         replay_steps_used > limits.max_replay_steps - n)) {
        last_error = "budget_replay_steps_exceeded";
        return false;
    }
    replay_steps_used += n;
    return true;
}

void BudgetTracker::reset() noexcept {
    bytes_used = 0;
    events_used = 0;
    comparisons_used = 0;
    replay_steps_used = 0;
    last_error.clear();
}

// ---------------------------------------------------------------------------
// String helpers
// ---------------------------------------------------------------------------

std::string trim_copy(std::string_view text) {
    std::size_t b = 0;
    std::size_t e = text.size();
    auto is_ws = [](unsigned char c) {
        return c == ' ' || c == '\t' || c == '\n' || c == '\r' ||
               c == '\f' || c == '\v';
    };
    while (b < e && is_ws(static_cast<unsigned char>(text[b]))) ++b;
    while (e > b && is_ws(static_cast<unsigned char>(text[e - 1]))) --e;
    return std::string(text.substr(b, e - b));
}

std::string lower_ascii(std::string_view text) {
    std::string out;
    out.reserve(text.size());
    for (char ch : text) {
        if (ch >= 'A' && ch <= 'Z') out.push_back(static_cast<char>(ch - 'A' + 'a'));
        else out.push_back(ch);
    }
    return out;
}

bool starts_with(std::string_view text, std::string_view prefix) noexcept {
    return text.size() >= prefix.size() &&
           text.compare(0, prefix.size(), prefix) == 0;
}

bool ends_with(std::string_view text, std::string_view suffix) noexcept {
    return text.size() >= suffix.size() &&
           text.compare(text.size() - suffix.size(), suffix.size(), suffix) == 0;
}

std::vector<std::string> split(std::string_view text, char delimiter, bool skip_empty) {
    std::vector<std::string> out;
    std::size_t start = 0;
    for (std::size_t i = 0; i <= text.size(); ++i) {
        if (i == text.size() || text[i] == delimiter) {
            std::string part(text.substr(start, i - start));
            if (!skip_empty || !part.empty()) out.push_back(std::move(part));
            start = i + 1;
        }
    }
    return out;
}

std::string hex_encode(std::string_view bytes) {
    static const char kHex[] = "0123456789abcdef";
    std::string out;
    out.reserve(bytes.size() * 2);
    for (unsigned char c : bytes) {
        out.push_back(kHex[(c >> 4) & 0x0F]);
        out.push_back(kHex[c & 0x0F]);
    }
    return out;
}

bool hex_decode(std::string_view hex, std::string& out) {
    if (hex.size() % 2 != 0) return false;
    auto nibble = [](char c) -> int {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        if (c >= 'A' && c <= 'F') return c - 'A' + 10;
        return -1;
    };
    std::string result;
    result.reserve(hex.size() / 2);
    for (std::size_t i = 0; i < hex.size(); i += 2) {
        int hi = nibble(hex[i]);
        int lo = nibble(hex[i + 1]);
        if (hi < 0 || lo < 0) return false;
        result.push_back(static_cast<char>((hi << 4) | lo));
    }
    out = std::move(result);
    return true;
}

bool is_valid_utf8(std::string_view text) {
    std::size_t i = 0;
    while (i < text.size()) {
        std::size_t len = valid_utf8_length(text, i);
        if (len == 0) return false;
        i += len;
    }
    return true;
}

std::string sanitize_utf8(std::string_view text) {
    std::string out;
    out.reserve(text.size());
    std::size_t i = 0;
    while (i < text.size()) {
        std::size_t len = valid_utf8_length(text, i);
        if (len == 0) {
            out.append("\xEF\xBF\xBD");
            ++i;
        } else {
            out.append(text.data() + i, len);
            i += len;
        }
    }
    return out;
}

std::string strip_control_chars(std::string_view text, bool keep_newlines) {
    std::string out;
    out.reserve(text.size());
    for (std::size_t i = 0; i < text.size(); ++i) {
        unsigned char c = static_cast<unsigned char>(text[i]);
        if (c == '\r') {
            if (keep_newlines) {
                if (i + 1 < text.size() && text[i + 1] == '\n') continue;
                out.push_back('\n');
            }
            continue;
        }
        if (keep_newlines && (c == '\n' || c == '\t')) {
            out.push_back(static_cast<char>(c));
            continue;
        }
        if (c < 0x20 || c == 0x7F) {
            if (c == '\n' || c == '\t') {
                out.push_back(' ');
            }
            continue;
        }
        out.push_back(static_cast<char>(c));
    }
    return out;
}

std::string normalize_whitespace(std::string_view text) {
    std::string normalized;
    normalized.reserve(text.size());
    // First normalize line endings and trim trailing spaces per line.
    std::size_t start = 0;
    while (start <= text.size()) {
        std::size_t end = text.find('\n', start);
        if (end == std::string_view::npos) end = text.size();
        std::size_t line_end = end;
        while (line_end > start &&
               (text[line_end - 1] == ' ' || text[line_end - 1] == '\t' ||
                text[line_end - 1] == '\r')) {
            --line_end;
        }
        normalized.append(text.data() + start, line_end - start);
        if (end < text.size()) normalized.push_back('\n');
        if (end == text.size()) break;
        start = end + 1;
    }
    // Collapse runs of 3+ newlines to 2 and trim the whole string.
    std::string collapsed;
    collapsed.reserve(normalized.size());
    int newline_run = 0;
    for (char ch : normalized) {
        if (ch == '\n') {
            ++newline_run;
            if (newline_run <= 2) collapsed.push_back('\n');
        } else {
            newline_run = 0;
            collapsed.push_back(ch);
        }
    }
    return trim_copy(collapsed);
}

std::string truncate_utf8(std::string_view text, std::size_t max_bytes,
                          const std::string& marker) {
    if (text.size() <= max_bytes) return std::string(text);
    if (max_bytes == 0) return std::string();
    if (marker.size() >= max_bytes) return std::string(marker.substr(0, max_bytes));
    std::size_t limit = max_bytes - marker.size();
    // Avoid splitting a multi-byte UTF-8 sequence.
    while (limit > 0) {
        std::size_t len = valid_utf8_length(text, limit - 1);
        if (len == 0) {
            // Could be a continuation byte or invalid byte; step back.
            --limit;
            continue;
        }
        if (limit - 1 + len > limit) {
            --limit;
            continue;
        }
        break;
    }
    std::string out(text.substr(0, limit));
    out.append(marker);
    return out;
}

std::string redact_secrets(std::string_view text) {
    static const char* kSensitiveKeys[] = {
        "password", "passwd", "pwd", "secret", "api_key", "apikey", "api-key",
        "access_token", "auth_token", "refresh_token", "authorization",
        "client_secret", "private_key", "token"
    };
    std::string out;
    out.reserve(text.size());
    std::size_t i = 0;
    while (i < text.size()) {
        // Bearer / Basic auth tokens.
        if (ascii_iequals_at(text, i, "bearer ") ||
            ascii_iequals_at(text, i, "basic ")) {
            const std::size_t prefix_len = (text[i] == 'B' || text[i] == 'b') ? 7 : 6;
            out.append(text.data() + i, prefix_len);
            i += prefix_len;
            std::size_t j = i;
            while (j < text.size() && text[j] != ' ' && text[j] != '\n' &&
                   text[j] != '\r' && text[j] != '\t') {
                ++j;
            }
            if (j > i) out.append("[REDACTED]");
            i = j;
            continue;
        }
        // Common token prefixes.
        bool prefix_match = false;
        if (ascii_iequals_at(text, i, "sk-") ||
            ascii_iequals_at(text, i, "ghp_") ||
            ascii_iequals_at(text, i, "gho_") ||
            ascii_iequals_at(text, i, "xoxb-") ||
            ascii_iequals_at(text, i, "xoxp-") ||
            ascii_iequals_at(text, i, "github_pat_")) {
            std::size_t j = i;
            while (j < text.size() && is_word_char(static_cast<unsigned char>(text[j]))) {
                ++j;
            }
            if (j - i >= 16) {
                out.append("[REDACTED]");
                i = j;
                prefix_match = true;
            }
        }
        if (prefix_match) continue;

        // key=value / key: value patterns.
        bool redacted_key = false;
        for (const char* key : kSensitiveKeys) {
            const std::string_view key_view(key);
            if (!ascii_iequals_at(text, i, key_view)) continue;
            const bool left_boundary =
                (i == 0) || !is_word_char(static_cast<unsigned char>(text[i - 1]));
            const std::size_t after = i + key_view.size();
            const bool right_boundary =
                (after >= text.size()) ||
                !is_word_char(static_cast<unsigned char>(text[after]));
            if (!left_boundary || !right_boundary) continue;
            std::size_t j = after;
            while (j < text.size() &&
                   (text[j] == ' ' || text[j] == '\t')) ++j;
            if (j >= text.size() || (text[j] != ':' && text[j] != '=')) continue;
            out.append(text.data() + i, after - i);
            out.append(text.data() + after, j - after);
            out.push_back(text[j]);
            ++j;
            while (j < text.size() && (text[j] == ' ' || text[j] == '\t')) {
                out.push_back(text[j]);
                ++j;
            }
            if (j < text.size()) {
                std::size_t end = j;
                std::string replacement = redact_value_token(text, j, end);
                // Preserve surrounding quote when value was quoted.
                if (j < text.size() && (text[j] == '"' || text[j] == '\'')) {
                    out.push_back(text[j]);
                }
                out.append(replacement);
                if (j < text.size() && (text[j] == '"' || text[j] == '\'')) {
                    out.push_back(text[j]);
                }
                i = end;
                redacted_key = true;
                break;
            }
            i = j;
            redacted_key = true;
            break;
        }
        if (redacted_key) continue;

        out.push_back(text[i]);
        ++i;
    }
    return out;
}

bool contains_secret_like(std::string_view text) {
    return redact_secrets(text) != std::string(text);
}

std::uint32_t float_to_bits(float value) noexcept {
    std::uint32_t bits = 0;
    std::memcpy(&bits, &value, sizeof(bits));
    return bits;
}

float bits_to_float(std::uint32_t bits) noexcept {
    float value = 0.0F;
    std::memcpy(&value, &bits, sizeof(value));
    return value;
}

double round_to(double value, int decimals) {
    if (decimals <= 0) return std::round(value);
    const double scale = std::pow(10.0, decimals);
    return std::round(value * scale) / scale;
}

// ---------------------------------------------------------------------------
// File helpers
// ---------------------------------------------------------------------------

bool ensure_directory(const std::filesystem::path& path, std::string* error) {
    if (path.empty()) return true;
    std::error_code ec;
    if (std::filesystem::exists(path, ec)) {
        if (ec) {
            if (error) *error = "cannot stat directory: " + path.string();
            return false;
        }
        if (std::filesystem::is_directory(path, ec)) return true;
        if (error) *error = "path is not a directory: " + path.string();
        return false;
    }
    std::filesystem::create_directories(path, ec);
    if (ec) {
        if (error) *error = "cannot create directory: " + path.string() + ": " + ec.message();
        return false;
    }
    return true;
}

bool atomic_write_file(const std::filesystem::path& path, std::string_view data,
                       std::string* error) {
    static std::atomic<std::uint64_t> counter{0};
    const std::filesystem::path parent = path.parent_path();
    if (!ensure_directory(parent, error)) return false;
    const std::uint64_t seq = counter.fetch_add(1, std::memory_order_relaxed);
    std::filesystem::path temp = path;
    temp += ".tmp." + std::to_string(seq);
    {
        std::ofstream out(temp, std::ios::binary | std::ios::trunc);
        if (!out) {
            if (error) *error = "cannot open temp file for write: " + temp.string();
            return false;
        }
        out.write(data.data(), static_cast<std::streamsize>(data.size()));
        out.flush();
        if (!out.good()) {
            out.close();
            std::error_code ec;
            std::filesystem::remove(temp, ec);
            if (error) *error = "write failed: " + temp.string();
            return false;
        }
    }
    std::error_code ec;
    std::filesystem::rename(temp, path, ec);
    if (ec) {
        // Windows cannot rename over existing files; remove and retry.
        std::error_code ec2;
        std::filesystem::remove(path, ec2);
        ec.clear();
        std::filesystem::rename(temp, path, ec);
    }
    if (ec) {
        std::error_code ec2;
        std::filesystem::remove(temp, ec2);
        if (error) *error = "atomic rename failed: " + path.string() + ": " + ec.message();
        return false;
    }
    return true;
}

bool read_text_file(const std::filesystem::path& path, std::string& out,
                    std::string* error) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        if (error) *error = "cannot open file: " + path.string();
        return false;
    }
    std::ostringstream ss;
    ss << in.rdbuf();
    if (!in.good() && !in.eof()) {
        if (error) *error = "read failed: " + path.string();
        return false;
    }
    out = ss.str();
    return true;
}

bool read_binary_file(const std::filesystem::path& path, std::string& out,
                      std::string* error) {
    return read_text_file(path, out, error);
}

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
