#include "json.hpp"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <sstream>

#include "common.hpp"

namespace qwan {
namespace reasoning {
namespace cache {

Json Json::integer(std::int64_t value) {
    Json j;
    j.type_ = Type::Number;
    j.num_kind_ = NumberKind::Int;
    j.int_ = value;
    return j;
}

Json Json::uinteger(std::uint64_t value) {
    Json j;
    j.type_ = Type::Number;
    j.num_kind_ = NumberKind::UInt;
    j.uint_ = value;
    return j;
}

double Json::as_number(double fallback) const noexcept {
    if (type_ != Type::Number) return fallback;
    if (num_kind_ == NumberKind::Int) return static_cast<double>(int_);
    if (num_kind_ == NumberKind::UInt) return static_cast<double>(uint_);
    return number_;
}

std::int64_t Json::as_int64(std::int64_t fallback) const noexcept {
    if (type_ != Type::Number) return fallback;
    if (num_kind_ == NumberKind::Int) return int_;
    if (num_kind_ == NumberKind::UInt) {
        if (uint_ <= static_cast<std::uint64_t>(9223372036854775807LL)) {
            return static_cast<std::int64_t>(uint_);
        }
        return fallback;
    }
    if (!std::isfinite(number_)) return fallback;
    if (number_ < -9.2233720368547758e18 || number_ > 9.2233720368547758e18) return fallback;
    return static_cast<std::int64_t>(number_);
}

std::uint64_t Json::as_uint64(std::uint64_t fallback) const noexcept {
    if (type_ != Type::Number) return fallback;
    if (num_kind_ == NumberKind::UInt) return uint_;
    if (num_kind_ == NumberKind::Int) {
        if (int_ >= 0) return static_cast<std::uint64_t>(int_);
        return fallback;
    }
    if (!std::isfinite(number_) || number_ < 0.0 || number_ > 1.8446744073709552e19) {
        return fallback;
    }
    return static_cast<std::uint64_t>(number_);
}

std::size_t Json::size() const noexcept {
    if (type_ == Type::Array) return array_.size();
    if (type_ == Type::Object) return object_.size();
    if (type_ == Type::String) return string_.size();
    return 0;
}

bool Json::empty() const noexcept {
    if (type_ == Type::Null) return true;
    if (type_ == Type::String) return string_.empty();
    if (type_ == Type::Array) return array_.empty();
    if (type_ == Type::Object) return object_.empty();
    return false;
}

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
    const Json* found = find(key);
    if (found == nullptr) throw CacheError("json_key_missing", "missing JSON key: " + key);
    return *found;
}

Json& Json::at(const std::string& key) {
    Json* found = find(key);
    if (found == nullptr) throw CacheError("json_key_missing", "missing JSON key: " + key);
    return *found;
}

const Json& Json::get(const std::string& key) const noexcept {
    static const Json null_value;
    const Json* found = find(key);
    return found == nullptr ? null_value : *found;
}

void Json::set(const std::string& key, Json value) {
    if (type_ != Type::Object) {
        type_ = Type::Object;
        object_.clear();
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
    if (type_ != Type::Array) {
        type_ = Type::Array;
        array_.clear();
    }
    array_.push_back(std::move(value));
}

void Json::clear() {
    if (type_ == Type::Array) array_.clear();
    else if (type_ == Type::Object) object_.clear();
    else if (type_ == Type::String) string_.clear();
    else if (type_ == Type::Number) {
        int_ = 0;
        uint_ = 0;
        number_ = 0.0;
        num_kind_ = NumberKind::Double;
    } else if (type_ == Type::Boolean) {
        bool_ = false;
    } else {
        type_ = Type::Null;
    }
}

std::string json_escape(std::string_view text) {
    static const char* kHex = "0123456789abcdef";
    std::string out;
    out.reserve(text.size() + 2);
    out.push_back('"');
    for (std::size_t i = 0; i < text.size(); ++i) {
        const unsigned char c = static_cast<unsigned char>(text[i]);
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
                    out.append("\\u00");
                    out.push_back(kHex[(c >> 4) & 0x0F]);
                    out.push_back(kHex[c & 0x0F]);
                } else {
                    out.push_back(static_cast<char>(c));
                }
                break;
        }
    }
    out.push_back('"');
    return out;
}

std::string Json::dump(int indent) const {
    std::string out;
    dump_to(out, indent, 0);
    return out;
}

void Json::dump_to(std::string& out, int indent, int depth) const {
    const bool pretty = indent >= 0;
    switch (type_) {
        case Type::Null:
            out.append("null");
            return;
        case Type::Boolean:
            out.append(bool_ ? "true" : "false");
            return;
        case Type::Number: {
            if (num_kind_ == NumberKind::Int) {
                out.append(std::to_string(int_));
            } else if (num_kind_ == NumberKind::UInt) {
                out.append(std::to_string(uint_));
            } else {
                if (!std::isfinite(number_)) {
                    out.append("null");
                } else {
                    char buffer[64];
                    std::snprintf(buffer, sizeof(buffer), "%.17g", number_);
                    std::string text(buffer);
                    if (text.find('.') == std::string::npos &&
                        text.find('e') == std::string::npos &&
                        text.find('E') == std::string::npos) {
                        text.append(".0");
                    }
                    out.append(text);
                }
            }
            return;
        }
        case Type::String:
            out.append(json_escape(string_));
            return;
        case Type::Array: {
            out.push_back('[');
            for (std::size_t i = 0; i < array_.size(); ++i) {
                if (i != 0) {
                    out.push_back(',');
                    if (pretty) out.push_back(' ');
                }
                if (pretty) {
                    out.push_back('\n');
                    out.append(static_cast<std::size_t>((depth + 1) * indent), ' ');
                }
                array_[i].dump_to(out, indent, depth + 1);
            }
            if (pretty && !array_.empty()) {
                out.push_back('\n');
                out.append(static_cast<std::size_t>(depth * indent), ' ');
            }
            out.push_back(']');
            return;
        }
        case Type::Object: {
            out.push_back('{');
            for (std::size_t i = 0; i < object_.size(); ++i) {
                if (i != 0) out.push_back(',');
                if (pretty) {
                    out.push_back('\n');
                    out.append(static_cast<std::size_t>((depth + 1) * indent), ' ');
                }
                out.append(json_escape(object_[i].first));
                out.push_back(':');
                if (pretty) out.push_back(' ');
                object_[i].second.dump_to(out, indent, depth + 1);
            }
            if (pretty && !object_.empty()) {
                out.push_back('\n');
                out.append(static_cast<std::size_t>(depth * indent), ' ');
            }
            out.push_back('}');
            return;
        }
    }
}

bool Json::operator==(const Json& other) const {
    if (type_ != other.type_) return false;
    switch (type_) {
        case Type::Null: return true;
        case Type::Boolean: return bool_ == other.bool_;
        case Type::Number:
            if (num_kind_ == NumberKind::Double || other.num_kind_ == NumberKind::Double) {
                return number_ == other.number_;
            }
            if (num_kind_ == NumberKind::Int && other.num_kind_ == NumberKind::Int) {
                return int_ == other.int_;
            }
            if (num_kind_ == NumberKind::UInt && other.num_kind_ == NumberKind::UInt) {
                return uint_ == other.uint_;
            }
            if (num_kind_ == NumberKind::Int) return int_ >= 0 && static_cast<std::uint64_t>(int_) == other.uint_;
            return other.int_ >= 0 && static_cast<std::uint64_t>(other.int_) == uint_;
        case Type::String: return string_ == other.string_;
        case Type::Array: return array_ == other.array_;
        case Type::Object: return object_ == other.object_;
    }
    return false;
}

namespace {

class JsonParser {
 public:
    JsonParser(const std::string& text, const JsonParseOptions& options)
        : text_(text), options_(options) {}

    bool parse(Json& out, JsonParseError* error) {
        skip_ws();
        if (!parse_value(out, 0)) {
            fill_error(error);
            return false;
        }
        skip_ws();
        if (pos_ != text_.size()) {
            fail("trailing characters after JSON value");
            fill_error(error);
            return false;
        }
        return true;
    }

 private:
    void fail(const std::string& message) {
        if (error_.empty()) {
            error_ = message;
            error_pos_ = pos_;
        }
    }

    void fill_error(JsonParseError* error) const {
        if (error == nullptr) return;
        error->offset = error_pos_;
        error->message = error_;
        int line = 1;
        int column = 1;
        for (std::size_t i = 0; i < error_pos_ && i < text_.size(); ++i) {
            if (text_[i] == '\n') {
                ++line;
                column = 1;
            } else {
                ++column;
            }
        }
        error->line = line;
        error->column = column;
    }

    void skip_ws() {
        while (pos_ < text_.size()) {
            char c = text_[pos_];
            if (c == ' ' || c == '\t' || c == '\n' || c == '\r') ++pos_;
            else break;
        }
    }

    bool parse_value(Json& out, std::size_t depth) {
        if (depth > options_.max_depth) {
            fail("maximum JSON nesting depth exceeded");
            return false;
        }
        skip_ws();
        if (pos_ >= text_.size()) {
            fail("unexpected end of JSON input");
            return false;
        }
        char c = text_[pos_];
        if (c == '{') return parse_object(out, depth);
        if (c == '[') return parse_array(out, depth);
        if (c == '"') {
            std::string value;
            if (!parse_string(value)) return false;
            out = Json::string(std::move(value));
            return true;
        }
        if (c == 't' && text_.compare(pos_, 4, "true") == 0) {
            pos_ += 4;
            out = Json::boolean(true);
            return true;
        }
        if (c == 'f' && text_.compare(pos_, 5, "false") == 0) {
            pos_ += 5;
            out = Json::boolean(false);
            return true;
        }
        if (c == 'n' && text_.compare(pos_, 4, "null") == 0) {
            pos_ += 4;
            out = Json::null();
            return true;
        }
        if (c == '-' || (c >= '0' && c <= '9')) return parse_number(out);
        fail("unexpected character in JSON value");
        return false;
    }

    bool parse_object(Json& out, std::size_t depth) {
        out = Json::object();
        ++pos_;  // '{'
        skip_ws();
        if (pos_ < text_.size() && text_[pos_] == '}') {
            ++pos_;
            return true;
        }
        while (true) {
            skip_ws();
            if (pos_ >= text_.size() || text_[pos_] != '"') {
                fail("expected object key string");
                return false;
            }
            std::string key;
            if (!parse_string(key)) return false;
            skip_ws();
            if (pos_ >= text_.size() || text_[pos_] != ':') {
                fail("expected ':' after object key");
                return false;
            }
            ++pos_;
            Json value;
            if (!parse_value(value, depth + 1)) return false;
            out.set(key, std::move(value));
            skip_ws();
            if (pos_ >= text_.size()) {
                fail("unterminated JSON object");
                return false;
            }
            if (text_[pos_] == ',') {
                ++pos_;
                continue;
            }
            if (text_[pos_] == '}') {
                ++pos_;
                return true;
            }
            fail("expected ',' or '}' in object");
            return false;
        }
    }

    bool parse_array(Json& out, std::size_t depth) {
        out = Json::array();
        ++pos_;  // '['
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
                fail("unterminated JSON array");
                return false;
            }
            if (text_[pos_] == ',') {
                ++pos_;
                continue;
            }
            if (text_[pos_] == ']') {
                ++pos_;
                return true;
            }
            fail("expected ',' or ']' in array");
            return false;
        }
    }

    static int hex_digit(char c) {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        if (c >= 'A' && c <= 'F') return c - 'A' + 10;
        return -1;
    }

    static void append_utf8(std::string& out, std::uint32_t cp) {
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
    }

    bool parse_string(std::string& out) {
        ++pos_;  // opening quote
        std::string result;
        while (pos_ < text_.size()) {
            unsigned char c = static_cast<unsigned char>(text_[pos_++]);
            if (c == '"') {
                out = std::move(result);
                return true;
            }
            if (c < 0x20) {
                fail("unescaped control character in JSON string");
                return false;
            }
            if (c != '\\') {
                result.push_back(static_cast<char>(c));
                continue;
            }
            if (pos_ >= text_.size()) {
                fail("unterminated escape in JSON string");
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
                    if (pos_ + 4 > text_.size()) {
                        fail("truncated \\u escape in JSON string");
                        return false;
                    }
                    std::uint32_t cp = 0;
                    for (int i = 0; i < 4; ++i) {
                        int d = hex_digit(text_[pos_ + i]);
                        if (d < 0) {
                            fail("invalid \\u escape in JSON string");
                            return false;
                        }
                        cp = (cp << 4) | static_cast<std::uint32_t>(d);
                    }
                    pos_ += 4;
                    if (cp >= 0xD800 && cp <= 0xDBFF) {
                        if (pos_ + 6 <= text_.size() && text_[pos_] == '\\' &&
                            text_[pos_ + 1] == 'u') {
                            std::uint32_t low = 0;
                            bool ok = true;
                            for (int i = 0; i < 4; ++i) {
                                int d = hex_digit(text_[pos_ + 2 + i]);
                                if (d < 0) { ok = false; break; }
                                low = (low << 4) | static_cast<std::uint32_t>(d);
                            }
                            if (ok && low >= 0xDC00 && low <= 0xDFFF) {
                                pos_ += 6;
                                cp = 0x10000 + ((cp - 0xD800) << 10) + (low - 0xDC00);
                                append_utf8(result, cp);
                                break;
                            }
                        }
                        fail("unpaired UTF-16 high surrogate in JSON string");
                        return false;
                    }
                    if (cp >= 0xDC00 && cp <= 0xDFFF) {
                        fail("unpaired UTF-16 low surrogate in JSON string");
                        return false;
                    }
                    append_utf8(result, cp);
                    break;
                }
                default:
                    fail("invalid escape in JSON string");
                    return false;
            }
        }
        fail("unterminated JSON string");
        return false;
    }

    bool parse_number(Json& out) {
        const std::size_t start = pos_;
        if (text_[pos_] == '-') ++pos_;
        if (pos_ >= text_.size()) {
            fail("invalid JSON number");
            return false;
        }
        if (text_[pos_] == '0') {
            ++pos_;
            if (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') {
                fail("leading zero in JSON number");
                return false;
            }
        } else if (text_[pos_] >= '1' && text_[pos_] <= '9') {
            while (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') ++pos_;
        } else {
            fail("invalid JSON number");
            return false;
        }
        bool is_float = false;
        if (pos_ < text_.size() && text_[pos_] == '.') {
            is_float = true;
            ++pos_;
            if (pos_ >= text_.size() || text_[pos_] < '0' || text_[pos_] > '9') {
                fail("invalid fraction in JSON number");
                return false;
            }
            while (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') ++pos_;
        }
        if (pos_ < text_.size() && (text_[pos_] == 'e' || text_[pos_] == 'E')) {
            is_float = true;
            ++pos_;
            if (pos_ < text_.size() && (text_[pos_] == '+' || text_[pos_] == '-')) ++pos_;
            if (pos_ >= text_.size() || text_[pos_] < '0' || text_[pos_] > '9') {
                fail("invalid exponent in JSON number");
                return false;
            }
            while (pos_ < text_.size() && text_[pos_] >= '0' && text_[pos_] <= '9') ++pos_;
        }
        const std::string token = text_.substr(start, pos_ - start);
        if (!is_float) {
            if (!token.empty() && token[0] == '-') {
                try {
                    std::size_t used = 0;
                    long long value = std::stoll(token, &used, 10);
                    if (used == token.size()) {
                        out = Json::integer(static_cast<std::int64_t>(value));
                        return true;
                    }
                } catch (...) {
                    // Fall through to double for out-of-range integers.
                }
            } else {
                try {
                    std::size_t used = 0;
                    unsigned long long value = std::stoull(token, &used, 10);
                    if (used == token.size()) {
                        out = Json::uinteger(static_cast<std::uint64_t>(value));
                        return true;
                    }
                } catch (...) {
                    // Fall through to double.
                }
            }
        }
        try {
            std::size_t used = 0;
            double value = std::stod(token, &used);
            if (used != token.size() || !std::isfinite(value)) {
                fail("number out of range in JSON");
                return false;
            }
            out = Json::number(value);
            return true;
        } catch (...) {
            fail("invalid JSON number");
            return false;
        }
    }

    const std::string& text_;
    JsonParseOptions options_;
    std::size_t pos_ = 0;
    std::string error_;
    std::size_t error_pos_ = 0;
};

}  // namespace

bool parse_json(const std::string& text, Json& out, JsonParseError* error,
                const JsonParseOptions& options) {
    if (error != nullptr) *error = JsonParseError();
    if (text.size() > options.max_input_bytes) {
        if (error != nullptr) {
            error->message = "JSON input exceeds maximum size";
        }
        out = Json::null();
        return false;
    }
    JsonParser parser(text, options);
    Json parsed;
    if (!parser.parse(parsed, error)) {
        out = Json::null();
        return false;
    }
    out = std::move(parsed);
    return true;
}

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
