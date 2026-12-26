#include "json.hpp"

#include <cctype>
#include <cerrno>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iomanip>
#include <locale>
#include <sstream>

namespace qwan::pipeline {

namespace {

void dump_string(std::string& out, const std::string& s) {
    out.push_back('"');
    for (unsigned char c : s) {
        switch (c) {
            case '"': out.append("\\\""); break;
            case '\\': out.append("\\\\"); break;
            case '\b': out.append("\\b"); break;
            case '\f': out.append("\\f"); break;
            case '\n': out.append("\\n"); break;
            case '\r': out.append("\\r"); break;
            case '\t': out.append("\\t"); break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out.append(buf);
                } else {
                    out.push_back(static_cast<char>(c));
                }
        }
    }
    out.push_back('"');
}

std::string dump_number_double(double v) {
    if (!std::isfinite(v)) return "0";
    std::ostringstream ss;
    ss.imbue(std::locale::classic());
    ss << std::setprecision(15) << v;
    std::string s = ss.str();
    if (s.find('.') == std::string::npos && s.find('e') == std::string::npos &&
        s.find('E') == std::string::npos) {
        s += ".0";
    }
    return s;
}

void dump_impl(const JsonValue& v, std::string& out, int indent, int depth) {
    auto newline = [&]() {
        if (indent > 0) {
            out.push_back('\n');
            out.append(static_cast<size_t>(indent) * static_cast<size_t>(depth), ' ');
        }
    };
    switch (v.type()) {
        case JsonValue::Type::Null: out.append("null"); break;
        case JsonValue::Type::Bool: out.append(v.as_bool() ? "true" : "false"); break;
        case JsonValue::Type::Int: out.append(std::to_string(v.as_int())); break;
        case JsonValue::Type::Double: out.append(dump_number_double(v.as_double())); break;
        case JsonValue::Type::String: dump_string(out, v.as_string()); break;
        case JsonValue::Type::Array: {
            if (v.items().empty()) {
                out.append("[]");
                break;
            }
            out.push_back('[');
            ++depth;
            for (size_t i = 0; i < v.items().size(); ++i) {
                if (i) out.push_back(',');
                newline();
                dump_impl(v.items()[i], out, indent, depth);
            }
            --depth;
            newline();
            out.push_back(']');
            break;
        }
        case JsonValue::Type::Object: {
            if (v.members().empty()) {
                out.append("{}");
                break;
            }
            out.push_back('{');
            ++depth;
            bool first = true;
            for (const auto& kv : v.members()) {
                if (!first) out.push_back(',');
                first = false;
                newline();
                dump_string(out, kv.first);
                out.push_back(':');
                if (indent > 0) out.push_back(' ');
                dump_impl(kv.second, out, indent, depth);
            }
            --depth;
            newline();
            out.push_back('}');
            break;
        }
    }
}

class Parser {
public:
    explicit Parser(std::string_view text) : text_(text) {}

    bool parse(JsonValue* out, std::string* error, size_t* error_offset) {
        skip_ws();
        if (!parse_value(out)) {
            if (error) *error = error_;
            if (error_offset) *error_offset = pos_;
            return false;
        }
        skip_ws();
        if (pos_ != text_.size()) {
            fail("unexpected trailing characters");
            if (error) *error = error_;
            if (error_offset) *error_offset = pos_;
            return false;
        }
        return true;
    }

private:
    void fail(const char* message) {
        if (error_.empty()) error_ = std::string(message) + " at byte " + std::to_string(pos_);
    }

    void skip_ws() {
        while (pos_ < text_.size()) {
            char c = text_[pos_];
            if (c == ' ' || c == '\t' || c == '\n' || c == '\r') ++pos_;
            else break;
        }
    }

    bool consume(char c) {
        if (pos_ < text_.size() && text_[pos_] == c) {
            ++pos_;
            return true;
        }
        return false;
    }

    bool parse_value(JsonValue* out) {
        skip_ws();
        if (pos_ >= text_.size()) {
            fail("unexpected end of input");
            return false;
        }
        char c = text_[pos_];
        if (c == '{') return parse_object(out);
        if (c == '[') return parse_array(out);
        if (c == '"') {
            std::string s;
            if (!parse_string(&s)) return false;
            *out = JsonValue(std::move(s));
            return true;
        }
        if (c == 't') return parse_literal("true", JsonValue(true), out);
        if (c == 'f') return parse_literal("false", JsonValue(false), out);
        if (c == 'n') return parse_literal("null", JsonValue(), out);
        if (c == '-' || (c >= '0' && c <= '9')) return parse_number(out);
        fail("unexpected value");
        return false;
    }

    bool parse_literal(std::string_view lit, JsonValue value, JsonValue* out) {
        if (text_.substr(pos_, lit.size()) != lit) {
            fail("invalid literal");
            return false;
        }
        pos_ += lit.size();
        *out = std::move(value);
        return true;
    }

    static int hex_digit(char c) {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return 10 + c - 'a';
        if (c >= 'A' && c <= 'F') return 10 + c - 'A';
        return -1;
    }

    bool parse_hex4(uint32_t* out) {
        if (pos_ + 4 > text_.size()) {
            fail("truncated unicode escape");
            return false;
        }
        uint32_t v = 0;
        for (int i = 0; i < 4; ++i) {
            int d = hex_digit(text_[pos_ + static_cast<size_t>(i)]);
            if (d < 0) {
                fail("invalid unicode escape");
                return false;
            }
            v = (v << 4) | static_cast<uint32_t>(d);
        }
        pos_ += 4;
        *out = v;
        return true;
    }

    static void append_cp(std::string& out, uint32_t cp) {
        if (cp < 0x80) {
            out.push_back(static_cast<char>(cp));
        } else if (cp < 0x800) {
            out.push_back(static_cast<char>(0xC0 | (cp >> 6)));
            out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        } else if (cp < 0x10000) {
            out.push_back(static_cast<char>(0xE0 | (cp >> 12)));
            out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        } else {
            out.push_back(static_cast<char>(0xF0 | (cp >> 18)));
            out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        }
    }

    bool parse_string(std::string* out) {
        if (!consume('"')) {
            fail("expected string");
            return false;
        }
        std::string result;
        while (pos_ < text_.size()) {
            unsigned char c = static_cast<unsigned char>(text_[pos_++]);
            if (c == '"') {
                *out = std::move(result);
                return true;
            }
            if (c < 0x20) {
                fail("unescaped control character in string");
                return false;
            }
            if (c != '\\') {
                result.push_back(static_cast<char>(c));
                continue;
            }
            if (pos_ >= text_.size()) {
                fail("truncated escape");
                return false;
            }
            char esc = text_[pos_++];
            switch (esc) {
                case '"': result.push_back('"'); break;
                case '\\': result.push_back('\\'); break;
                case '/': result.push_back('/'); break;
                case 'b': result.push_back('\b'); break;
                case 'f': result.push_back('\f'); break;
                case 'n': result.push_back('\n'); break;
                case 'r': result.push_back('\r'); break;
                case 't': result.push_back('\t'); break;
                case 'u': {
                    uint32_t cp = 0;
                    if (!parse_hex4(&cp)) return false;
                    if (cp >= 0xD800 && cp <= 0xDBFF) {
                        if (pos_ + 2 <= text_.size() && text_[pos_] == '\\' &&
                            text_[pos_ + 1] == 'u') {
                            pos_ += 2;
                            uint32_t low = 0;
                            if (!parse_hex4(&low)) return false;
                            if (low < 0xDC00 || low > 0xDFFF) {
                                fail("invalid low surrogate");
                                return false;
                            }
                            cp = 0x10000 + ((cp - 0xD800) << 10) + (low - 0xDC00);
                        } else {
                            fail("unpaired high surrogate");
                            return false;
                        }
                    } else if (cp >= 0xDC00 && cp <= 0xDFFF) {
                        fail("unpaired low surrogate");
                        return false;
                    }
                    append_cp(result, cp);
                    break;
                }
                default:
                    fail("invalid escape sequence");
                    return false;
            }
        }
        fail("unterminated string");
        return false;
    }

    bool parse_number(JsonValue* out) {
        size_t start = pos_;
        if (text_[pos_] == '-') ++pos_;
        if (pos_ >= text_.size()) {
            fail("invalid number");
            return false;
        }
        if (text_[pos_] == '0') {
            ++pos_;
        } else if (text_[pos_] >= '1' && text_[pos_] <= '9') {
            while (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') ++pos_;
        } else {
            fail("invalid number");
            return false;
        }
        bool is_float = false;
        if (pos_ < text_.size() && text_[pos_] == '.') {
            is_float = true;
            ++pos_;
            if (pos_ >= text_.size() || text_[pos_] < '0' || text_[pos_] > '9') {
                fail("invalid fraction");
                return false;
            }
            while (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') ++pos_;
        }
        if (pos_ < text_.size() && (text_[pos_] == 'e' || text_[pos_] == 'E')) {
            is_float = true;
            ++pos_;
            if (pos_ < text_.size() && (text_[pos_] == '+' || text_[pos_] == '-')) ++pos_;
            if (pos_ >= text_.size() || text_[pos_] < '0' || text_[pos_] > '9') {
                fail("invalid exponent");
                return false;
            }
            while (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') ++pos_;
        }
        std::string token(text_.substr(start, pos_ - start));
        if (!is_float) {
            errno = 0;
            char* end = nullptr;
            long long v = std::strtoll(token.c_str(), &end, 10);
            if (errno == 0 && end && *end == '\0') {
                *out = JsonValue(static_cast<int64_t>(v));
                return true;
            }
        }
        errno = 0;
        char* end = nullptr;
        double d = std::strtod(token.c_str(), &end);
        if (!end || *end != '\0' || !std::isfinite(d)) {
            fail("invalid number");
            return false;
        }
        *out = JsonValue(d);
        return true;
    }

    bool parse_object(JsonValue* out) {
        consume('{');
        JsonValue obj = JsonValue::object();
        skip_ws();
        if (consume('}')) {
            *out = std::move(obj);
            return true;
        }
        for (;;) {
            skip_ws();
            if (pos_ >= text_.size() || text_[pos_] != '"') {
                fail("expected object key");
                return false;
            }
            std::string key;
            if (!parse_string(&key)) return false;
            skip_ws();
            if (!consume(':')) {
                fail("expected ':' after object key");
                return false;
            }
            JsonValue value;
            if (!parse_value(&value)) return false;
            obj[key] = std::move(value);
            skip_ws();
            if (consume(',')) continue;
            if (consume('}')) {
                *out = std::move(obj);
                return true;
            }
            fail("expected ',' or '}' in object");
            return false;
        }
    }

    bool parse_array(JsonValue* out) {
        consume('[');
        JsonValue arr = JsonValue::array();
        skip_ws();
        if (consume(']')) {
            *out = std::move(arr);
            return true;
        }
        for (;;) {
            JsonValue value;
            if (!parse_value(&value)) return false;
            arr.push(std::move(value));
            skip_ws();
            if (consume(',')) continue;
            if (consume(']')) {
                *out = std::move(arr);
                return true;
            }
            fail("expected ',' or ']' in array");
            return false;
        }
    }

    std::string_view text_;
    size_t pos_ = 0;
    std::string error_;
};

}  // namespace

std::string JsonValue::dump(int indent) const {
    std::string out;
    dump_impl(*this, out, indent, 0);
    return out;
}

bool JsonValue::parse(std::string_view text, JsonValue* out, std::string* error,
                      size_t* error_offset) {
    if (!out) return false;
    Parser parser(text);
    return parser.parse(out, error, error_offset);
}

}  // namespace qwan::pipeline
