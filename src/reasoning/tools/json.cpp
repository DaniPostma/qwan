#include "json.hpp"

#include <cerrno>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>

namespace qwan {
namespace reasoning {
namespace tools {

namespace {

bool is_hex_digit(char c) {
    return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') ||
           (c >= 'A' && c <= 'F');
}

int hex_value(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

bool is_ident_start(char c) {
    return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || c == '_';
}

bool is_ident_char(char c) {
    return is_ident_start(c) || (c >= '0' && c <= '9') || c == '-' || c == '$';
}

void append_utf8(std::string& out, std::uint32_t cp) {
    if (cp <= 0x7Fu) {
        out.push_back(static_cast<char>(cp));
    } else if (cp <= 0x7FFu) {
        out.push_back(static_cast<char>(0xC0u | (cp >> 6)));
        out.push_back(static_cast<char>(0x80u | (cp & 0x3Fu)));
    } else if (cp <= 0xFFFFu) {
        out.push_back(static_cast<char>(0xE0u | (cp >> 12)));
        out.push_back(static_cast<char>(0x80u | ((cp >> 6) & 0x3Fu)));
        out.push_back(static_cast<char>(0x80u | (cp & 0x3Fu)));
    } else {
        out.push_back(static_cast<char>(0xF0u | (cp >> 18)));
        out.push_back(static_cast<char>(0x80u | ((cp >> 12) & 0x3Fu)));
        out.push_back(static_cast<char>(0x80u | ((cp >> 6) & 0x3Fu)));
        out.push_back(static_cast<char>(0x80u | (cp & 0x3Fu)));
    }
}

class Parser {
 public:
    Parser(const std::string& text, const JsonParseOptions& options)
        : text_(text), options_(options) {}

    bool parse(Json& out, JsonParseError& error) {
        skip_ws();
        if (pos_ >= text_.size()) {
            fail(error, "empty JSON input");
            return false;
        }
        if (!parse_value(out, 0)) {
            error = error_;
            return false;
        }
        skip_ws();
        if (pos_ != text_.size()) {
            fail(error, "unexpected trailing characters");
            return false;
        }
        return true;
    }

 private:
    void fail(JsonParseError& error, const std::string& message) {
        if (failed_) return;
        failed_ = true;
        error_.offset = pos_;
        error_.message = message;
        error_.line = 1;
        error_.column = 1;
        for (std::size_t i = 0; i < pos_ && i < text_.size(); ++i) {
            if (text_[i] == '\n') {
                ++error_.line;
                error_.column = 1;
            } else {
                ++error_.column;
            }
        }
        error = error_;
    }

    bool error_at(std::size_t offset, const std::string& message) {
        if (!failed_) {
            pos_ = offset;
            JsonParseError tmp;
            fail(tmp, message);
        }
        return false;
    }

    void skip_ws() {
        while (pos_ < text_.size()) {
            const char c = text_[pos_];
            if (c == ' ' || c == '\t' || c == '\n' || c == '\r') {
                ++pos_;
            } else if (options_.allow_comments && c == '/' &&
                       pos_ + 1 < text_.size()) {
                const char n = text_[pos_ + 1];
                if (n == '/') {
                    pos_ += 2;
                    while (pos_ < text_.size() && text_[pos_] != '\n') ++pos_;
                } else if (n == '*') {
                    pos_ += 2;
                    bool closed = false;
                    while (pos_ + 1 < text_.size()) {
                        if (text_[pos_] == '*' && text_[pos_ + 1] == '/') {
                            pos_ += 2;
                            closed = true;
                            break;
                        }
                        ++pos_;
                    }
                    if (!closed) {
                        pos_ = text_.size();
                        return;
                    }
                } else {
                    return;
                }
            } else {
                return;
            }
        }
    }

    bool parse_value(Json& out, std::size_t depth) {
        if (depth > options_.max_depth) {
            return error_at(pos_, "maximum JSON nesting depth exceeded");
        }
        skip_ws();
        if (pos_ >= text_.size()) {
            return error_at(pos_, "unexpected end of JSON input");
        }
        const char c = text_[pos_];
        switch (c) {
            case '{':
                return parse_object(out, depth);
            case '[':
                return parse_array(out, depth);
            case '"':
                return parse_string_value(out);
            case '\'':
                if (!options_.allow_single_quotes) {
                    return error_at(pos_, "single-quoted strings are not allowed");
                }
                return parse_string_value(out);
            case 't':
                return parse_literal("true", Json::boolean(true), out);
            case 'f':
                return parse_literal("false", Json::boolean(false), out);
            case 'n':
                return parse_literal("null", Json::null(), out);
            case 'T':
                if (!options_.allow_python_literals) {
                    return error_at(pos_, "unexpected token");
                }
                return parse_literal("True", Json::boolean(true), out);
            case 'F':
                if (!options_.allow_python_literals) {
                    return error_at(pos_, "unexpected token");
                }
                return parse_literal("False", Json::boolean(false), out);
            case 'N':
                if (!options_.allow_python_literals) {
                    return error_at(pos_, "unexpected token");
                }
                return parse_literal("None", Json::null(), out);
            default:
                if (c == '-' || (c >= '0' && c <= '9')) {
                    return parse_number(out);
                }
                return error_at(pos_, "unexpected character in JSON value");
        }
    }

    bool parse_literal(const char* literal, Json value, Json& out) {
        const std::size_t len = std::strlen(literal);
        if (text_.compare(pos_, len, literal) != 0) {
            return error_at(pos_, "invalid literal");
        }
        pos_ += len;
        if (pos_ < text_.size() && is_ident_char(text_[pos_])) {
            return error_at(pos_, "invalid literal suffix");
        }
        out = std::move(value);
        return true;
    }

    bool parse_object(Json& out, std::size_t depth) {
        ++pos_;  // '{'
        out = Json::object();
        skip_ws();
        if (pos_ < text_.size() && text_[pos_] == '}') {
            ++pos_;
            return true;
        }
        while (true) {
            skip_ws();
            if (pos_ >= text_.size()) {
                return error_at(pos_, "unterminated JSON object");
            }
            std::string key;
            if (text_[pos_] == '"' ||
                (text_[pos_] == '\'' && options_.allow_single_quotes)) {
                if (!parse_string(key)) return false;
            } else if (options_.allow_unquoted_keys &&
                       is_ident_start(text_[pos_])) {
                const std::size_t start = pos_;
                ++pos_;
                while (pos_ < text_.size() &&
                       is_ident_char(text_[pos_])) {
                    ++pos_;
                }
                key = text_.substr(start, pos_ - start);
            } else {
                return error_at(pos_, "expected JSON object key");
            }
            skip_ws();
            if (pos_ >= text_.size() || text_[pos_] != ':') {
                return error_at(pos_, "expected ':' after object key");
            }
            ++pos_;
            Json value;
            if (!parse_value(value, depth + 1)) return false;
            out.set(key, std::move(value));
            skip_ws();
            if (pos_ >= text_.size()) {
                return error_at(pos_, "unterminated JSON object");
            }
            if (text_[pos_] == ',') {
                ++pos_;
                skip_ws();
                if (pos_ < text_.size() && text_[pos_] == '}') {
                    if (!options_.allow_trailing_commas) {
                        return error_at(pos_, "trailing comma in JSON object");
                    }
                    ++pos_;
                    return true;
                }
                continue;
            }
            if (text_[pos_] == '}') {
                ++pos_;
                return true;
            }
            return error_at(pos_, "expected ',' or '}' in JSON object");
        }
    }

    bool parse_array(Json& out, std::size_t depth) {
        ++pos_;  // '['
        out = Json::array();
        skip_ws();
        if (pos_ < text_.size() && text_[pos_] == ']') {
            ++pos_;
            return true;
        }
        while (true) {
            Json value;
            if (!parse_value(value, depth + 1)) return false;
            out.push_back(std::move(value));
            skip_ws();
            if (pos_ >= text_.size()) {
                return error_at(pos_, "unterminated JSON array");
            }
            if (text_[pos_] == ',') {
                ++pos_;
                skip_ws();
                if (pos_ < text_.size() && text_[pos_] == ']') {
                    if (!options_.allow_trailing_commas) {
                        return error_at(pos_, "trailing comma in JSON array");
                    }
                    ++pos_;
                    return true;
                }
                continue;
            }
            if (text_[pos_] == ']') {
                ++pos_;
                return true;
            }
            return error_at(pos_, "expected ',' or ']' in JSON array");
        }
    }

    bool parse_string_value(Json& out) {
        std::string value;
        if (!parse_string(value)) return false;
        out = Json::string(std::move(value));
        return true;
    }

    bool parse_hex4(std::uint32_t& out) {
        if (pos_ + 4 > text_.size()) {
            return error_at(pos_, "incomplete \\u escape");
        }
        std::uint32_t v = 0;
        for (int i = 0; i < 4; ++i) {
            const int h = hex_value(text_[pos_ + static_cast<std::size_t>(i)]);
            if (h < 0) return error_at(pos_, "invalid hex digit in \\u escape");
            v = (v << 4) | static_cast<std::uint32_t>(h);
        }
        pos_ += 4;
        out = v;
        return true;
    }

    bool parse_string(std::string& out) {
        const char quote = text_[pos_];
        ++pos_;
        out.clear();
        while (pos_ < text_.size()) {
            const unsigned char uc = static_cast<unsigned char>(text_[pos_]);
            const char c = text_[pos_];
            if (c == quote) {
                ++pos_;
                return true;
            }
            if (c == '\\') {
                ++pos_;
                if (pos_ >= text_.size()) {
                    return error_at(pos_, "unterminated escape sequence");
                }
                const char esc = text_[pos_++];
                switch (esc) {
                    case '"': out.push_back('"'); break;
                    case '\'': out.push_back('\''); break;
                    case '\\': out.push_back('\\'); break;
                    case '/': out.push_back('/'); break;
                    case 'b': out.push_back('\b'); break;
                    case 'f': out.push_back('\f'); break;
                    case 'n': out.push_back('\n'); break;
                    case 'r': out.push_back('\r'); break;
                    case 't': out.push_back('\t'); break;
                    case 'u': {
                        std::uint32_t cp = 0;
                        if (!parse_hex4(cp)) return false;
                        if (cp >= 0xD800u && cp <= 0xDBFFu) {
                            if (pos_ + 2 > text_.size() ||
                                text_[pos_] != '\\' ||
                                text_[pos_ + 1] != 'u') {
                                return error_at(pos_, "missing low surrogate");
                            }
                            pos_ += 2;
                            std::uint32_t low = 0;
                            if (!parse_hex4(low)) return false;
                            if (low < 0xDC00u || low > 0xDFFFu) {
                                return error_at(pos_, "invalid low surrogate");
                            }
                            cp = 0x10000u +
                                 ((cp - 0xD800u) << 10) + (low - 0xDC00u);
                        } else if (cp >= 0xDC00u && cp <= 0xDFFFu) {
                            return error_at(pos_, "unexpected low surrogate");
                        }
                        append_utf8(out, cp);
                        break;
                    }
                    default:
                        return error_at(pos_, "unknown escape sequence");
                }
                continue;
            }
            if (uc < 0x20u) {
                return error_at(pos_, "unescaped control character in string");
            }
            out.push_back(c);
            ++pos_;
        }
        return error_at(pos_, "unterminated JSON string");
    }

    bool parse_number(Json& out) {
        const std::size_t start = pos_;
        if (text_[pos_] == '-') ++pos_;
        if (pos_ >= text_.size()) {
            return error_at(pos_, "incomplete JSON number");
        }
        if (text_[pos_] == '0') {
            ++pos_;
            if (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') {
                return error_at(pos_, "leading zero in JSON number");
            }
        } else if (text_[pos_] >= '1' && text_[pos_] <= '9') {
            while (pos_ < text_.size() && text_[pos_] >= '0' &&
                   text_[pos_] <= '9') {
                ++pos_;
            }
        } else {
            return error_at(pos_, "invalid JSON number");
        }
        if (pos_ < text_.size() && text_[pos_] == '.') {
            ++pos_;
            if (pos_ >= text_.size() || text_[pos_] < '0' || text_[pos_] > '9') {
                return error_at(pos_, "missing fraction digits");
            }
            while (pos_ < text_.size() && text_[pos_] >= '0' &&
                   text_[pos_] <= '9') {
                ++pos_;
            }
        }
        if (pos_ < text_.size() && (text_[pos_] == 'e' || text_[pos_] == 'E')) {
            ++pos_;
            if (pos_ < text_.size() &&
                (text_[pos_] == '+' || text_[pos_] == '-')) {
                ++pos_;
            }
            if (pos_ >= text_.size() || text_[pos_] < '0' || text_[pos_] > '9') {
                return error_at(pos_, "missing exponent digits");
            }
            while (pos_ < text_.size() && text_[pos_] >= '0' &&
                   text_[pos_] <= '9') {
                ++pos_;
            }
        }
        const std::string token = text_.substr(start, pos_ - start);
        errno = 0;
        char* end = nullptr;
        const double value = std::strtod(token.c_str(), &end);
        if (end == token.c_str() || *end != '\0') {
            return error_at(start, "invalid JSON number");
        }
        if (!std::isfinite(value) || (errno == ERANGE && std::fabs(value) > 1.0)) {
            return error_at(start, "JSON number out of range");
        }
        out = Json::number(value);
        return true;
    }

    const std::string& text_;
    JsonParseOptions options_;
    std::size_t pos_ = 0;
    bool failed_ = false;
    JsonParseError error_;
};

std::string format_number(double value) {
    if (!std::isfinite(value)) return "null";
    if (value == 0.0) return "0";
    char buf[64];
    // Find the shortest precision that round-trips exactly.
    for (int precision = 1; precision <= 17; ++precision) {
        std::snprintf(buf, sizeof(buf), "%.*g", precision, value);
        char* end = nullptr;
        const double back = std::strtod(buf, &end);
        if (end != nullptr && *end == '\0' && back == value) {
            return std::string(buf);
        }
    }
    std::snprintf(buf, sizeof(buf), "%.17g", value);
    return std::string(buf);
}

bool decode_smart_quotes(const std::string& in, std::string& out) {
    out.clear();
    out.reserve(in.size());
    bool changed = false;
    for (std::size_t i = 0; i < in.size();) {
        const unsigned char c = static_cast<unsigned char>(in[i]);
        // U+2018/U+2019/U+201A/U+201B: E2 80 98..9B
        // U+201C/U+201D/U+201E/U+201F: E2 80 9C..9F
        if (c == 0xE2u && i + 2 < in.size() &&
            static_cast<unsigned char>(in[i + 1]) == 0x80u) {
            const unsigned char t = static_cast<unsigned char>(in[i + 2]);
            if (t >= 0x98u && t <= 0x9Bu) {
                out.push_back('\'');
                i += 3;
                changed = true;
                continue;
            }
            if (t >= 0x9Cu && t <= 0x9Fu) {
                out.push_back('"');
                i += 3;
                changed = true;
                continue;
            }
        }
        // U+00A0 no-break space -> normal space.
        if (c == 0xC2u && i + 1 < in.size() &&
            static_cast<unsigned char>(in[i + 1]) == 0xA0u) {
            out.push_back(' ');
            i += 2;
            changed = true;
            continue;
        }
        out.push_back(in[i]);
        ++i;
    }
    return changed;
}

}  // namespace

bool Json::contains(const std::string& key) const noexcept {
    return find(key) != nullptr;
}

const Json* Json::find(const std::string& key) const noexcept {
    if (type_ != Type::Object) return nullptr;
    for (const auto& member : object_) {
        if (member.first == key) return &member.second;
    }
    return nullptr;
}

Json* Json::find(const std::string& key) noexcept {
    if (type_ != Type::Object) return nullptr;
    for (auto& member : object_) {
        if (member.first == key) return &member.second;
    }
    return nullptr;
}

const Json& Json::at(const std::string& key) const {
    const Json* value = find(key);
    if (value == nullptr) return get(key);
    return *value;
}

Json& Json::at(const std::string& key) {
    Json* value = find(key);
    if (value == nullptr) {
        static Json null_sentinel;
        // Keep the sentinel read-only null; mutation should use set().
        null_sentinel = Json();
        return null_sentinel;
    }
    return *value;
}

const Json& Json::get(const std::string& key) const noexcept {
    static const Json kNull;
    const Json* value = find(key);
    return value == nullptr ? kNull : *value;
}

void Json::set(const std::string& key, Json value) {
    if (type_ != Type::Object) {
        *this = Json::object();
    }
    for (auto& member : object_) {
        if (member.first == key) {
            member.second = std::move(value);
            return;
        }
    }
    object_.emplace_back(key, std::move(value));
}

bool Json::erase(const std::string& key) {
    if (type_ != Type::Object) return false;
    for (auto it = object_.begin(); it != object_.end(); ++it) {
        if (it->first == key) {
            object_.erase(it);
            return true;
        }
    }
    return false;
}

void Json::push_back(Json value) {
    if (type_ != Type::Array) *this = Json::array();
    array_.push_back(std::move(value));
}

void Json::clear() {
    *this = Json();
}

std::string Json::dump(int indent) const {
    std::string out;
    dump_to(out, indent, 0);
    return out;
}

void Json::dump_to(std::string& out, int indent, int depth) const {
    auto newline = [&](int level) {
        if (indent < 0) return;
        out.push_back('\n');
        out.append(static_cast<std::size_t>(level * indent), ' ');
    };
    switch (type_) {
        case Type::Null:
            out += "null";
            break;
        case Type::Boolean:
            out += bool_ ? "true" : "false";
            break;
        case Type::Number:
            out += format_number(number_);
            break;
        case Type::String: {
            out.push_back('"');
            for (unsigned char c : string_) {
                switch (c) {
                    case '"': out += "\\\""; break;
                    case '\\': out += "\\\\"; break;
                    case '\b': out += "\\b"; break;
                    case '\f': out += "\\f"; break;
                    case '\n': out += "\\n"; break;
                    case '\r': out += "\\r"; break;
                    case '\t': out += "\\t"; break;
                    default:
                        if (c < 0x20u) {
                            char buf[8];
                            std::snprintf(buf, sizeof(buf), "\\u%04x",
                                          static_cast<unsigned>(c));
                            out += buf;
                        } else {
                            out.push_back(static_cast<char>(c));
                        }
                }
            }
            out.push_back('"');
            break;
        }
        case Type::Array: {
            if (array_.empty()) {
                out += "[]";
                break;
            }
            out.push_back('[');
            for (std::size_t i = 0; i < array_.size(); ++i) {
                if (i != 0) out.push_back(',');
                newline(depth + 1);
                array_[i].dump_to(out, indent, depth + 1);
            }
            newline(depth);
            out.push_back(']');
            break;
        }
        case Type::Object: {
            if (object_.empty()) {
                out += "{}";
                break;
            }
            out.push_back('{');
            for (std::size_t i = 0; i < object_.size(); ++i) {
                if (i != 0) out.push_back(',');
                newline(depth + 1);
                Json key;
                key.type_ = Type::String;
                key.string_ = object_[i].first;
                key.dump_to(out, indent, depth + 1);
                out.push_back(':');
                if (indent >= 0) out.push_back(' ');
                object_[i].second.dump_to(out, indent, depth + 1);
            }
            newline(depth);
            out.push_back('}');
            break;
        }
    }
}

bool Json::operator==(const Json& other) const {
    if (type_ != other.type_) return false;
    switch (type_) {
        case Type::Null: return true;
        case Type::Boolean: return bool_ == other.bool_;
        case Type::Number: return number_ == other.number_;
        case Type::String: return string_ == other.string_;
        case Type::Array: return array_ == other.array_;
        case Type::Object: {
            if (object_.size() != other.object_.size()) return false;
            for (const auto& member : object_) {
                const Json* v = other.find(member.first);
                if (v == nullptr || !(*v == member.second)) return false;
            }
            return true;
        }
    }
    return false;
}

std::string JsonParseError::to_string() const {
    return "line " + std::to_string(line) + ", column " +
           std::to_string(column) + ": " + message;
}

JsonParseOptions lenient_json_options() {
    JsonParseOptions opt;
    opt.allow_comments = true;
    opt.allow_trailing_commas = true;
    opt.allow_single_quotes = true;
    opt.allow_unquoted_keys = true;
    opt.allow_python_literals = true;
    opt.max_depth = 128;
    return opt;
}

JsonParseOptions strict_json_options() {
    return JsonParseOptions();
}

bool parse_json(const std::string& text, Json& out, JsonParseError& error,
                const JsonParseOptions& options) {
    out = Json();
    error = JsonParseError();
    Parser parser(text, options);
    return parser.parse(out, error);
}

bool parse_json(const std::string& text, Json& out, std::string* error,
                const JsonParseOptions& options) {
    JsonParseError parse_error;
    const bool ok = parse_json(text, out, parse_error, options);
    if (!ok && error != nullptr) *error = parse_error.to_string();
    return ok;
}

std::string repair_json_text(const std::string& text) {
    std::string input;
    decode_smart_quotes(text, input);
    // Strip comments and trailing commas outside string literals, then
    // rewrite Python boolean/null literals.
    std::string stripped;
    stripped.reserve(input.size());
    bool in_double = false;
    bool in_single = false;
    bool escaped = false;
    for (std::size_t i = 0; i < input.size();) {
        const char c = input[i];
        if (in_double || in_single) {
            stripped.push_back(c);
            if (escaped) {
                escaped = false;
            } else if (c == '\\') {
                escaped = true;
            } else if ((in_double && c == '"') || (in_single && c == '\'')) {
                in_double = false;
                in_single = false;
            }
            ++i;
            continue;
        }
        if (c == '"') {
            in_double = true;
            stripped.push_back(c);
            ++i;
            continue;
        }
        if (c == '\'') {
            in_single = true;
            stripped.push_back(c);
            ++i;
            continue;
        }
        if (c == '/' && i + 1 < input.size() && input[i + 1] == '/') {
            i += 2;
            while (i < input.size() && input[i] != '\n') ++i;
            continue;
        }
        if (c == '/' && i + 1 < input.size() && input[i + 1] == '*') {
            i += 2;
            while (i + 1 < input.size() &&
                   !(input[i] == '*' && input[i + 1] == '/')) {
                ++i;
            }
            if (i + 1 < input.size()) i += 2;
            continue;
        }
        stripped.push_back(c);
        ++i;
    }

    // Remove commas directly followed by a closing bracket outside strings.
    std::string no_trailing;
    no_trailing.reserve(stripped.size());
    in_double = false;
    in_single = false;
    escaped = false;
    for (std::size_t i = 0; i < stripped.size(); ++i) {
        const char c = stripped[i];
        if (in_double || in_single) {
            no_trailing.push_back(c);
            if (escaped) {
                escaped = false;
            } else if (c == '\\') {
                escaped = true;
            } else if ((in_double && c == '"') ||
                       (in_single && c == '\'')) {
                in_double = false;
                in_single = false;
            }
            continue;
        }
        if (c == '"') in_double = true;
        if (c == '\'') in_single = true;
        if (c == ',') {
            std::size_t j = i + 1;
            while (j < stripped.size() &&
                   (stripped[j] == ' ' || stripped[j] == '\t' ||
                    stripped[j] == '\n' || stripped[j] == '\r')) {
                ++j;
            }
            if (j < stripped.size() &&
                (stripped[j] == '}' || stripped[j] == ']')) {
                continue;
            }
        }
        no_trailing.push_back(c);
    }

    // Rewrite Python literals outside strings.
    std::string out;
    out.reserve(no_trailing.size());
    in_double = false;
    in_single = false;
    escaped = false;
    auto boundary = [&](std::size_t idx, std::size_t len) {
        const bool left_ok =
            idx == 0 || !is_ident_char(no_trailing[idx - 1]);
        const bool right_ok = idx + len >= no_trailing.size() ||
                              !is_ident_char(no_trailing[idx + len]);
        return left_ok && right_ok;
    };
    for (std::size_t i = 0; i < no_trailing.size();) {
        const char c = no_trailing[i];
        if (in_double || in_single) {
            out.push_back(c);
            if (escaped) {
                escaped = false;
            } else if (c == '\\') {
                escaped = true;
            } else if ((in_double && c == '"') ||
                       (in_single && c == '\'')) {
                in_double = false;
                in_single = false;
            }
            ++i;
            continue;
        }
        if (c == '"') {
            in_double = true;
            out.push_back(c);
            ++i;
            continue;
        }
        if (c == '\'') {
            in_single = true;
            out.push_back(c);
            ++i;
            continue;
        }
        if (no_trailing.compare(i, 4, "True") == 0 && boundary(i, 4)) {
            out += "true";
            i += 4;
            continue;
        }
        if (no_trailing.compare(i, 5, "False") == 0 && boundary(i, 5)) {
            out += "false";
            i += 5;
            continue;
        }
        if (no_trailing.compare(i, 4, "None") == 0 && boundary(i, 4)) {
            out += "null";
            i += 4;
            continue;
        }
        out.push_back(c);
        ++i;
    }
    return out;
}

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
