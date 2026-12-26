#include "serialization.hpp"

#include <cmath>
#include <cstddef>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <limits>
#include <map>
#include <sstream>
#include <utility>
#include <variant>
#include <vector>

namespace qwan::reasoning::personality {
namespace {

struct JsonValue {
    using Array = std::vector<JsonValue>;
    using Object = std::map<std::string, JsonValue>;
    using Storage =
        std::variant<std::nullptr_t, bool, double, std::string, Array, Object>;

    Storage value;

    JsonValue() : value(nullptr) {}
    explicit JsonValue(std::nullptr_t) : value(nullptr) {}
    explicit JsonValue(bool v) : value(v) {}
    explicit JsonValue(double v) : value(v) {}
    explicit JsonValue(std::string v) : value(std::move(v)) {}
    explicit JsonValue(const char* v) : value(std::string(v)) {}
    explicit JsonValue(Array v) : value(std::move(v)) {}
    explicit JsonValue(Object v) : value(std::move(v)) {}

    bool is_null() const { return std::holds_alternative<std::nullptr_t>(value); }
    bool is_bool() const { return std::holds_alternative<bool>(value); }
    bool is_number() const { return std::holds_alternative<double>(value); }
    bool is_string() const { return std::holds_alternative<std::string>(value); }
    bool is_array() const { return std::holds_alternative<Array>(value); }
    bool is_object() const { return std::holds_alternative<Object>(value); }

    const bool* as_bool() const { return std::get_if<bool>(&value); }
    const double* as_number() const { return std::get_if<double>(&value); }
    const std::string* as_string() const {
        return std::get_if<std::string>(&value);
    }
    const Array* as_array() const { return std::get_if<Array>(&value); }
    const Object* as_object() const { return std::get_if<Object>(&value); }
};

std::string error_message(const std::string& message, std::size_t offset) {
    std::ostringstream stream;
    stream << "JSON error at byte " << offset << ": " << message;
    return stream.str();
}

void set_error(std::string* error, const std::string& message) {
    if (error != nullptr) {
        *error = message;
    }
}

class JsonParser {
public:
    explicit JsonParser(std::string_view input) : input_(input) {}

    bool parse(JsonValue& out, std::string* error) {
        skip_ws();
        if (!parse_value(out, 0, error)) {
            return false;
        }
        skip_ws();
        if (pos_ != input_.size()) {
            set_error(error, error_message("trailing content", pos_));
            return false;
        }
        return true;
    }

private:
    void skip_ws() {
        while (pos_ < input_.size()) {
            const char ch = input_[pos_];
            if (ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n') {
                ++pos_;
            } else {
                break;
            }
        }
    }

    bool parse_value(JsonValue& out, int depth, std::string* error) {
        if (depth > 64) {
            set_error(error, error_message("nesting too deep", pos_));
            return false;
        }
        skip_ws();
        if (pos_ >= input_.size()) {
            set_error(error, error_message("unexpected end of input", pos_));
            return false;
        }
        const char ch = input_[pos_];
        if (ch == '{') {
            return parse_object(out, depth, error);
        }
        if (ch == '[') {
            return parse_array(out, depth, error);
        }
        if (ch == '"') {
            std::string text;
            if (!parse_string(text, error)) {
                return false;
            }
            out = JsonValue(std::move(text));
            return true;
        }
        if (ch == 't') {
            return parse_literal("true", JsonValue(true), out, error);
        }
        if (ch == 'f') {
            return parse_literal("false", JsonValue(false), out, error);
        }
        if (ch == 'n') {
            return parse_literal("null", JsonValue(nullptr), out, error);
        }
        if (ch == '-' || (ch >= '0' && ch <= '9')) {
            return parse_number(out, error);
        }
        set_error(error, error_message("unexpected character", pos_));
        return false;
    }

    bool parse_literal(std::string_view literal, JsonValue value,
                       JsonValue& out, std::string* error) {
        if (input_.substr(pos_, literal.size()) == literal) {
            pos_ += literal.size();
            out = std::move(value);
            return true;
        }
        set_error(error, error_message("invalid literal", pos_));
        return false;
    }

    bool parse_number(JsonValue& out, std::string* error) {
        const std::size_t start = pos_;
        if (pos_ < input_.size() && input_[pos_] == '-') {
            ++pos_;
        }
        const std::size_t int_start = pos_;
        while (pos_ < input_.size() && input_[pos_] >= '0' &&
               input_[pos_] <= '9') {
            ++pos_;
        }
        if (pos_ == int_start) {
            set_error(error, error_message("invalid number", start));
            return false;
        }
        if (pos_ < input_.size() && input_[pos_] == '.') {
            ++pos_;
            const std::size_t frac_start = pos_;
            while (pos_ < input_.size() && input_[pos_] >= '0' &&
                   input_[pos_] <= '9') {
                ++pos_;
            }
            if (pos_ == frac_start) {
                set_error(error, error_message("invalid number fraction", start));
                return false;
            }
        }
        if (pos_ < input_.size() &&
            (input_[pos_] == 'e' || input_[pos_] == 'E')) {
            ++pos_;
            if (pos_ < input_.size() &&
                (input_[pos_] == '+' || input_[pos_] == '-')) {
                ++pos_;
            }
            const std::size_t exp_start = pos_;
            while (pos_ < input_.size() && input_[pos_] >= '0' &&
                   input_[pos_] <= '9') {
                ++pos_;
            }
            if (pos_ == exp_start) {
                set_error(error, error_message("invalid number exponent", start));
                return false;
            }
        }
        const std::string text(input_.substr(start, pos_ - start));
        char* end = nullptr;
        const double value = std::strtod(text.c_str(), &end);
        if (end == text.c_str() || !std::isfinite(value)) {
            set_error(error, error_message("invalid number", start));
            return false;
        }
        out = JsonValue(value);
        return true;
    }

    static bool hex_value(char ch, int& out) {
        if (ch >= '0' && ch <= '9') {
            out = ch - '0';
            return true;
        }
        if (ch >= 'a' && ch <= 'f') {
            out = ch - 'a' + 10;
            return true;
        }
        if (ch >= 'A' && ch <= 'F') {
            out = ch - 'A' + 10;
            return true;
        }
        return false;
    }

    bool parse_hex4(unsigned int& out, std::string* error) {
        if (pos_ + 4 > input_.size()) {
            set_error(error, error_message("truncated unicode escape", pos_));
            return false;
        }
        unsigned int value = 0;
        for (int i = 0; i < 4; ++i) {
            int digit = 0;
            if (!hex_value(input_[pos_ + static_cast<std::size_t>(i)], digit)) {
                set_error(error, error_message("invalid unicode escape", pos_));
                return false;
            }
            value = (value << 4) | static_cast<unsigned int>(digit);
        }
        pos_ += 4;
        out = value;
        return true;
    }

    static void append_utf8(std::string& out, unsigned int codepoint) {
        if (codepoint <= 0x7F) {
            out.push_back(static_cast<char>(codepoint));
        } else if (codepoint <= 0x7FF) {
            out.push_back(static_cast<char>(0xC0 | (codepoint >> 6)));
            out.push_back(static_cast<char>(0x80 | (codepoint & 0x3F)));
        } else if (codepoint <= 0xFFFF) {
            out.push_back(static_cast<char>(0xE0 | (codepoint >> 12)));
            out.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | (codepoint & 0x3F)));
        } else {
            out.push_back(static_cast<char>(0xF0 | (codepoint >> 18)));
            out.push_back(static_cast<char>(0x80 | ((codepoint >> 12) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | ((codepoint >> 6) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | (codepoint & 0x3F)));
        }
    }

    bool parse_string(std::string& out, std::string* error) {
        if (pos_ >= input_.size() || input_[pos_] != '"') {
            set_error(error, error_message("expected string", pos_));
            return false;
        }
        ++pos_;
        out.clear();
        while (pos_ < input_.size()) {
            const unsigned char byte =
                static_cast<unsigned char>(input_[pos_]);
            if (byte == '"') {
                ++pos_;
                return true;
            }
            if (byte == '\\') {
                ++pos_;
                if (pos_ >= input_.size()) {
                    set_error(error, error_message("truncated escape", pos_));
                    return false;
                }
                const char esc = input_[pos_++];
                switch (esc) {
                    case '"':
                        out.push_back('"');
                        break;
                    case '\\':
                        out.push_back('\\');
                        break;
                    case '/':
                        out.push_back('/');
                        break;
                    case 'b':
                        out.push_back('\b');
                        break;
                    case 'f':
                        out.push_back('\f');
                        break;
                    case 'n':
                        out.push_back('\n');
                        break;
                    case 'r':
                        out.push_back('\r');
                        break;
                    case 't':
                        out.push_back('\t');
                        break;
                    case 'u': {
                        unsigned int code = 0;
                        if (!parse_hex4(code, error)) {
                            return false;
                        }
                        if (code >= 0xD800 && code <= 0xDBFF) {
                            if (pos_ + 6 > input_.size() ||
                                input_[pos_] != '\\' ||
                                input_[pos_ + 1] != 'u') {
                                set_error(error,
                                          error_message("missing low surrogate",
                                                        pos_));
                                return false;
                            }
                            pos_ += 2;
                            unsigned int low = 0;
                            if (!parse_hex4(low, error)) {
                                return false;
                            }
                            if (low < 0xDC00 || low > 0xDFFF) {
                                set_error(error,
                                          error_message("invalid low surrogate",
                                                        pos_));
                                return false;
                            }
                            code = 0x10000 +
                                   ((code - 0xD800) << 10) + (low - 0xDC00);
                        } else if (code >= 0xDC00 && code <= 0xDFFF) {
                            set_error(error,
                                      error_message("unexpected low surrogate",
                                                    pos_));
                            return false;
                        }
                        append_utf8(out, code);
                        break;
                    }
                    default:
                        set_error(error, error_message("invalid escape", pos_));
                        return false;
                }
                continue;
            }
            if (byte < 0x20) {
                set_error(error,
                          error_message("control character in string", pos_));
                return false;
            }
            out.push_back(static_cast<char>(byte));
            ++pos_;
        }
        set_error(error, error_message("unterminated string", pos_));
        return false;
    }

    bool parse_object(JsonValue& out, int depth, std::string* error) {
        ++pos_;  // '{'
        JsonValue::Object object;
        skip_ws();
        if (pos_ < input_.size() && input_[pos_] == '}') {
            ++pos_;
            out = JsonValue(std::move(object));
            return true;
        }
        while (true) {
            skip_ws();
            std::string key;
            if (!parse_string(key, error)) {
                return false;
            }
            skip_ws();
            if (pos_ >= input_.size() || input_[pos_] != ':') {
                set_error(error, error_message("expected ':'", pos_));
                return false;
            }
            ++pos_;
            JsonValue value;
            if (!parse_value(value, depth + 1, error)) {
                return false;
            }
            object[std::move(key)] = std::move(value);
            skip_ws();
            if (pos_ >= input_.size()) {
                set_error(error, error_message("unterminated object", pos_));
                return false;
            }
            if (input_[pos_] == ',') {
                ++pos_;
                continue;
            }
            if (input_[pos_] == '}') {
                ++pos_;
                out = JsonValue(std::move(object));
                return true;
            }
            set_error(error, error_message("expected ',' or '}'", pos_));
            return false;
        }
    }

    bool parse_array(JsonValue& out, int depth, std::string* error) {
        ++pos_;  // '['
        JsonValue::Array array;
        skip_ws();
        if (pos_ < input_.size() && input_[pos_] == ']') {
            ++pos_;
            out = JsonValue(std::move(array));
            return true;
        }
        while (true) {
            JsonValue value;
            if (!parse_value(value, depth + 1, error)) {
                return false;
            }
            array.push_back(std::move(value));
            skip_ws();
            if (pos_ >= input_.size()) {
                set_error(error, error_message("unterminated array", pos_));
                return false;
            }
            if (input_[pos_] == ',') {
                ++pos_;
                continue;
            }
            if (input_[pos_] == ']') {
                ++pos_;
                out = JsonValue(std::move(array));
                return true;
            }
            set_error(error, error_message("expected ',' or ']'", pos_));
            return false;
        }
    }

    std::string_view input_;
    std::size_t pos_ = 0;
};

std::string escape_json_string(std::string_view text) {
    std::string out;
    out.reserve(text.size() + 2);
    out.push_back('"');
    for (char ch : text) {
        const unsigned char byte = static_cast<unsigned char>(ch);
        switch (ch) {
            case '"':
                out += "\\\"";
                break;
            case '\\':
                out += "\\\\";
                break;
            case '\b':
                out += "\\b";
                break;
            case '\f':
                out += "\\f";
                break;
            case '\n':
                out += "\\n";
                break;
            case '\r':
                out += "\\r";
                break;
            case '\t':
                out += "\\t";
                break;
            default:
                if (byte < 0x20) {
                    std::ostringstream stream;
                    stream << "\\u" << std::hex << std::setw(4)
                           << std::setfill('0')
                           << static_cast<unsigned int>(byte);
                    out += stream.str();
                } else {
                    out.push_back(ch);
                }
                break;
        }
    }
    out.push_back('"');
    return out;
}

std::string format_json_number(double value) {
    if (!std::isfinite(value)) {
        return "0";
    }
    if (value == 0.0) {
        return "0";
    }
    std::ostringstream stream;
    stream << std::setprecision(15) << value;
    return stream.str();
}

void dump_json(const JsonValue& value, std::string& out, bool pretty,
               int depth) {
    const auto newline_indent = [&](int level) {
        if (!pretty) {
            return;
        }
        out.push_back('\n');
        out.append(static_cast<std::size_t>(level) * 2, ' ');
    };
    if (value.is_null()) {
        out += "null";
    } else if (const bool* b = value.as_bool()) {
        out += *b ? "true" : "false";
    } else if (const double* number = value.as_number()) {
        out += format_json_number(*number);
    } else if (const std::string* text = value.as_string()) {
        out += escape_json_string(*text);
    } else if (const JsonValue::Array* array = value.as_array()) {
        out.push_back('[');
        for (std::size_t i = 0; i < array->size(); ++i) {
            if (i != 0) {
                out.push_back(',');
            }
            newline_indent(depth + 1);
            dump_json((*array)[i], out, pretty, depth + 1);
        }
        if (!array->empty()) {
            newline_indent(depth);
        }
        out.push_back(']');
    } else if (const JsonValue::Object* object = value.as_object()) {
        out.push_back('{');
        bool first = true;
        for (const auto& entry : *object) {
            if (!first) {
                out.push_back(',');
            }
            first = false;
            newline_indent(depth + 1);
            out += escape_json_string(entry.first);
            out.push_back(':');
            if (pretty) {
                out.push_back(' ');
            }
            dump_json(entry.second, out, pretty, depth + 1);
        }
        if (!object->empty()) {
            newline_indent(depth);
        }
        out.push_back('}');
    }
}

std::string dump_json(const JsonValue& value, bool pretty) {
    std::string out;
    dump_json(value, out, pretty, 0);
    if (pretty) {
        out.push_back('\n');
    }
    return out;
}

bool parse_json(std::string_view text, JsonValue& out, std::string* error) {
    JsonParser parser(text);
    return parser.parse(out, error);
}

bool require_object(const JsonValue& value, const char* what,
                    std::string* error) {
    if (!value.is_object()) {
        set_error(error, std::string(what) + " must be a JSON object");
        return false;
    }
    return true;
}

bool read_unit_number(const JsonValue& value, const char* key, double& out,
                      std::string* error) {
    const double* number = value.as_number();
    if (number == nullptr || !std::isfinite(*number) || *number < 0.0 ||
        *number > 1.0) {
        set_error(error,
                  std::string(key) + " must be a number in [0, 1]");
        return false;
    }
    out = *number;
    return true;
}

JsonValue trait_vector_to_value(const TraitVector& traits) {
    JsonValue::Object big_five;
    big_five["openness"] =
        JsonValue(traits.get(TraitId::Openness));
    big_five["conscientiousness"] =
        JsonValue(traits.get(TraitId::Conscientiousness));
    big_five["extraversion"] =
        JsonValue(traits.get(TraitId::Extraversion));
    big_five["agreeableness"] =
        JsonValue(traits.get(TraitId::Agreeableness));
    big_five["neuroticism"] = JsonValue(traits.get(TraitId::Neuroticism));

    JsonValue::Object hexaco;
    hexaco["honesty_humility"] =
        JsonValue(traits.get(TraitId::HonestyHumility));
    hexaco["emotionality"] = JsonValue(traits.get(TraitId::Emotionality));
    hexaco["extraversion"] = JsonValue(traits.get(TraitId::Extraversion));
    hexaco["agreeableness"] = JsonValue(traits.get(TraitId::Agreeableness));
    hexaco["conscientiousness"] =
        JsonValue(traits.get(TraitId::Conscientiousness));
    hexaco["openness"] = JsonValue(traits.get(TraitId::Openness));

    JsonValue::Object custom;
    for (const auto& entry : traits.custom_traits()) {
        custom[entry.first] = JsonValue(entry.second);
    }
    JsonValue::Object root;
    root["schema"] = JsonValue("qwan.personality.traits/1");
    root["big_five"] = JsonValue(std::move(big_five));
    root["hexaco"] = JsonValue(std::move(hexaco));
    root["custom"] = JsonValue(std::move(custom));
    return JsonValue(std::move(root));
}

bool trait_vector_from_value(const JsonValue& value, TraitVector& out,
                             std::string* error) {
    if (!require_object(value, "traits", error)) {
        return false;
    }
    const JsonValue::Object& object = *value.as_object();
    TraitVector traits;

    const auto read_group = [&](const char* group_name,
                                bool custom_group) -> bool {
        const auto it = object.find(group_name);
        if (it == object.end()) {
            return true;
        }
        if (!it->second.is_object()) {
            set_error(error,
                      std::string(group_name) + " must be a JSON object");
            return false;
        }
        for (const auto& entry : *it->second.as_object()) {
            const double* number = entry.second.as_number();
            if (number == nullptr || !std::isfinite(*number)) {
                set_error(error, std::string(group_name) + "." + entry.first +
                                     " must be a finite number");
                return false;
            }
            bool ok = false;
            if (custom_group) {
                ok = traits.set_custom(entry.first, *number, false);
            } else {
                TraitId id{};
                if (!trait_from_name(entry.first, id)) {
                    set_error(error, std::string(group_name) + "." +
                                         entry.first + " is not a known trait");
                    return false;
                }
                ok = traits.set(id, *number, false);
            }
            if (!ok) {
                set_error(error, std::string(group_name) + "." + entry.first +
                                     " is out of range [0, 1] or invalid");
                return false;
            }
        }
        return true;
    };

    if (!read_group("big_five", false) || !read_group("hexaco", false) ||
        !read_group("custom", true)) {
        return false;
    }

    // Optional flat form: {"openness": 0.7, ...}.
    for (const auto& entry : object) {
        if (entry.first == "schema" || entry.first == "big_five" ||
            entry.first == "hexaco" || entry.first == "custom") {
            continue;
        }
        TraitId id{};
        if (trait_from_name(entry.first, id)) {
            const double* number = entry.second.as_number();
            if (number == nullptr || !traits.set(id, *number, false)) {
                set_error(error, entry.first + " must be a trait number in "
                                         "[0, 1]");
                return false;
            }
        }
    }

    if (!traits.valid()) {
        set_error(error, "trait vector is invalid");
        return false;
    }
    out = traits;
    return true;
}

JsonValue style_knobs_to_value(const StyleKnobs& knobs) {
    JsonValue::Object object;
    object["voice"] = JsonValue(voice_name(knobs.voice));
    object["tone"] = JsonValue(tone_name(knobs.tone));
    object["verbosity"] = JsonValue(knobs.verbosity);
    object["humor"] = JsonValue(knobs.humor);
    object["warmth"] = JsonValue(knobs.warmth);
    object["formality"] = JsonValue(knobs.formality);
    object["precision"] = JsonValue(knobs.precision);
    object["directness"] = JsonValue(knobs.directness);
    object["empathy"] = JsonValue(knobs.empathy);
    object["enthusiasm"] = JsonValue(knobs.enthusiasm);
    return JsonValue(std::move(object));
}

bool style_knobs_from_value(const JsonValue& value, StyleKnobs& out,
                            std::string* error) {
    if (!require_object(value, "style", error)) {
        return false;
    }
    StyleKnobs knobs;
    const JsonValue::Object& object = *value.as_object();
    for (const auto& entry : object) {
        const std::string& key = entry.first;
        if (key == "voice") {
            const std::string* text = entry.second.as_string();
            if (text == nullptr || !voice_from_name(*text, knobs.voice)) {
                set_error(error, "style.voice is not a recognised voice");
                return false;
            }
        } else if (key == "tone") {
            const std::string* text = entry.second.as_string();
            if (text == nullptr || !tone_from_name(*text, knobs.tone)) {
                set_error(error, "style.tone is not a recognised tone");
                return false;
            }
        } else if (key == "verbosity") {
            if (const double* number = entry.second.as_number()) {
                if (!std::isfinite(*number) || *number < 0.0 ||
                    *number > 1.0) {
                    set_error(error,
                              "style.verbosity must be in [0, 1] or a level");
                    return false;
                }
                knobs.verbosity = *number;
            } else if (const std::string* text = entry.second.as_string()) {
                if (!knobs.set_verbosity_level(*text)) {
                    set_error(error, "style.verbosity level is invalid");
                    return false;
                }
            } else {
                set_error(error, "style.verbosity must be a number or string");
                return false;
            }
        } else {
            double* target = nullptr;
            if (key == "humor") target = &knobs.humor;
            else if (key == "warmth") target = &knobs.warmth;
            else if (key == "formality") target = &knobs.formality;
            else if (key == "precision") target = &knobs.precision;
            else if (key == "directness") target = &knobs.directness;
            else if (key == "empathy") target = &knobs.empathy;
            else if (key == "enthusiasm") target = &knobs.enthusiasm;
            if (target != nullptr) {
                if (!read_unit_number(entry.second, key.c_str(), *target,
                                      error)) {
                    return false;
                }
            }
            // Unknown style keys are ignored for forward compatibility.
        }
    }
    if (!knobs.valid()) {
        set_error(error, "style knobs are invalid");
        return false;
    }
    out = knobs;
    return true;
}

JsonValue style_config_to_value(const StyleConditioningConfig& config) {
    JsonValue::Object object;
    object["scale"] = JsonValue(config.scale);
    object["normalization"] =
        JsonValue(style_normalization_name(config.normalization));
    object["include_trait_signal"] =
        JsonValue(config.include_trait_signal);
    object["creativity_bias"] = JsonValue(config.creativity_bias);
    return JsonValue(std::move(object));
}

bool style_config_from_value(const JsonValue& value,
                             StyleConditioningConfig& out,
                             std::string* error) {
    if (!require_object(value, "style_conditioning", error)) {
        return false;
    }
    StyleConditioningConfig config;
    for (const auto& entry : *value.as_object()) {
        const std::string& key = entry.first;
        if (key == "scale") {
            const double* number = entry.second.as_number();
            if (number == nullptr || !std::isfinite(*number) || *number < 0.0 ||
                *number > 16.0) {
                set_error(error, "style_conditioning.scale must be in [0, 16]");
                return false;
            }
            config.scale = *number;
        } else if (key == "normalization") {
            const std::string* text = entry.second.as_string();
            if (text == nullptr ||
                !style_normalization_from_name(*text, config.normalization)) {
                set_error(error,
                          "style_conditioning.normalization is invalid");
                return false;
            }
        } else if (key == "include_trait_signal") {
            const bool* flag = entry.second.as_bool();
            if (flag == nullptr) {
                set_error(error,
                          "style_conditioning.include_trait_signal must be "
                          "boolean");
                return false;
            }
            config.include_trait_signal = *flag;
        } else if (key == "creativity_bias") {
            const double* number = entry.second.as_number();
            if (number == nullptr || !std::isfinite(*number) || *number < -1.0 ||
                *number > 1.0) {
                set_error(error,
                          "style_conditioning.creativity_bias must be in "
                          "[-1, 1]");
                return false;
            }
            config.creativity_bias = *number;
        }
    }
    if (!config.valid()) {
        set_error(error, "style conditioning config is invalid");
        return false;
    }
    out = config;
    return true;
}

JsonValue guidance_config_to_value(const CreativityGuidanceConfig& config) {
    JsonValue::Object object;
    object["enabled"] = JsonValue(config.enabled);
    object["temperature_span"] = JsonValue(config.temperature_span);
    object["top_p_span"] = JsonValue(config.top_p_span);
    object["min_temperature"] = JsonValue(config.min_temperature);
    object["max_temperature"] = JsonValue(config.max_temperature);
    object["min_top_p"] = JsonValue(config.min_top_p);
    object["max_top_p"] = JsonValue(config.max_top_p);
    object["creativity_bias"] = JsonValue(config.creativity_bias);
    object["adjust_top_p"] = JsonValue(config.adjust_top_p);
    object["adjust_reasoning_temperature"] =
        JsonValue(config.adjust_reasoning_temperature);
    object["adjust_max_tokens"] = JsonValue(config.adjust_max_tokens);
    return JsonValue(std::move(object));
}

bool guidance_config_from_value(const JsonValue& value,
                                CreativityGuidanceConfig& out,
                                std::string* error) {
    if (!require_object(value, "creativity", error)) {
        return false;
    }
    CreativityGuidanceConfig config;
    const auto read_bool = [&](const char* key, bool& target) -> bool {
        const auto it = value.as_object()->find(key);
        if (it == value.as_object()->end()) {
            return true;
        }
        const bool* flag = it->second.as_bool();
        if (flag == nullptr) {
            set_error(error, std::string("creativity.") + key +
                                 " must be boolean");
            return false;
        }
        target = *flag;
        return true;
    };
    const auto read_number = [&](const char* key, double& target,
                                 double low, double high) -> bool {
        const auto it = value.as_object()->find(key);
        if (it == value.as_object()->end()) {
            return true;
        }
        const double* number = it->second.as_number();
        if (number == nullptr || !std::isfinite(*number) || *number < low ||
            *number > high) {
            set_error(error, std::string("creativity.") + key +
                                 " is out of range");
            return false;
        }
        target = *number;
        return true;
    };
    if (!read_bool("enabled", config.enabled) ||
        !read_number("temperature_span", config.temperature_span, 0.0, 4.0) ||
        !read_number("top_p_span", config.top_p_span, 0.0, 1.0) ||
        !read_number("min_temperature", config.min_temperature, 0.0, 5.0) ||
        !read_number("max_temperature", config.max_temperature, 0.0, 5.0) ||
        !read_number("min_top_p", config.min_top_p, 0.0, 1.0) ||
        !read_number("max_top_p", config.max_top_p, 0.0, 1.0) ||
        !read_number("creativity_bias", config.creativity_bias, -1.0, 1.0) ||
        !read_bool("adjust_top_p", config.adjust_top_p) ||
        !read_bool("adjust_reasoning_temperature",
                   config.adjust_reasoning_temperature) ||
        !read_bool("adjust_max_tokens", config.adjust_max_tokens)) {
        return false;
    }
    if (!config.valid()) {
        set_error(error, "creativity guidance config is invalid");
        return false;
    }
    out = config;
    return true;
}

JsonValue profile_to_value(const PersonalityProfile& profile) {
    JsonValue::Object metadata;
    for (const auto& entry : profile.metadata) {
        metadata[entry.first] = JsonValue(entry.second);
    }
    JsonValue::Object root;
    root["schema"] = JsonValue(kProfileSchemaId);
    root["version"] = JsonValue(1.0);
    root["name"] = JsonValue(profile.name);
    root["description"] = JsonValue(profile.description);
    root["traits"] = trait_vector_to_value(profile.traits);
    root["style"] = style_knobs_to_value(profile.knobs);
    root["style_conditioning"] =
        style_config_to_value(profile.style_conditioning);
    root["creativity"] = guidance_config_to_value(profile.creativity);
    root["metadata"] = JsonValue(std::move(metadata));
    return JsonValue(std::move(root));
}

bool profile_from_value(const JsonValue& value, PersonalityProfile& out,
                        std::string* error) {
    if (!require_object(value, "profile", error)) {
        return false;
    }
    PersonalityProfile profile;
    for (const auto& entry : *value.as_object()) {
        const std::string& key = entry.first;
        if (key == "schema" || key == "version") {
            continue;
        }
        if (key == "name") {
            const std::string* text = entry.second.as_string();
            if (text == nullptr) {
                set_error(error, "profile.name must be a string");
                return false;
            }
            profile.name = *text;
        } else if (key == "description") {
            const std::string* text = entry.second.as_string();
            if (text == nullptr) {
                set_error(error, "profile.description must be a string");
                return false;
            }
            profile.description = *text;
        } else if (key == "traits") {
            if (!trait_vector_from_value(entry.second, profile.traits,
                                         error)) {
                return false;
            }
        } else if (key == "style") {
            if (!style_knobs_from_value(entry.second, profile.knobs, error)) {
                return false;
            }
        } else if (key == "style_conditioning") {
            if (!style_config_from_value(entry.second,
                                         profile.style_conditioning, error)) {
                return false;
            }
        } else if (key == "creativity") {
            if (!guidance_config_from_value(entry.second, profile.creativity,
                                            error)) {
                return false;
            }
        } else if (key == "metadata") {
            if (!entry.second.is_object()) {
                set_error(error, "profile.metadata must be an object");
                return false;
            }
            for (const auto& meta : *entry.second.as_object()) {
                if (!meta.second.is_string()) {
                    set_error(error,
                              "profile.metadata values must be strings");
                    return false;
                }
                profile.metadata[meta.first] = *meta.second.as_string();
            }
        }
    }
    if (profile.name.empty()) {
        set_error(error, "profile.name may not be empty");
        return false;
    }
    if (!profile.valid()) {
        set_error(error, "profile contains out-of-range or invalid values");
        return false;
    }
    out = std::move(profile);
    return true;
}

JsonValue drift_observation_to_value(const StyleObservation& obs) {
    JsonValue::Object object;
    object["verbosity"] = JsonValue(obs.verbosity);
    object["humor"] = JsonValue(obs.humor);
    object["warmth"] = JsonValue(obs.warmth);
    object["formality"] = JsonValue(obs.formality);
    object["precision"] = JsonValue(obs.precision);
    object["directness"] = JsonValue(obs.directness);
    object["creativity"] = JsonValue(obs.creativity);
    object["lexical_diversity"] = JsonValue(obs.lexical_diversity);
    object["word_count"] = JsonValue(static_cast<double>(obs.word_count));
    object["sentence_count"] =
        JsonValue(static_cast<double>(obs.sentence_count));
    return JsonValue(std::move(object));
}

JsonValue drift_report_to_value(const DriftReport& report) {
    JsonValue::Array samples;
    for (const DriftSample& sample : report.samples) {
        JsonValue::Object item;
        item["turn_index"] =
            JsonValue(static_cast<double>(sample.turn_index));
        item["score"] = JsonValue(sample.score);
        item["severity"] = JsonValue(drift_severity_name(sample.severity));
        item["observed"] = drift_observation_to_value(sample.observed);
        item["expected"] = drift_observation_to_value(sample.expected);
        JsonValue::Array dims;
        for (const std::string& dim : sample.dimensions) {
            dims.emplace_back(dim);
        }
        item["dimensions"] = JsonValue(std::move(dims));
        samples.emplace_back(std::move(item));
    }
    JsonValue::Array dominant;
    for (const std::string& dim : report.dominant_dimensions) {
        dominant.emplace_back(dim);
    }
    JsonValue::Object root;
    root["schema"] = JsonValue("qwan.personality.drift/1");
    root["analyzed_turns"] =
        JsonValue(static_cast<double>(report.analyzed_turns));
    root["mean_score"] = JsonValue(report.mean_score);
    root["max_score"] = JsonValue(report.max_score);
    root["last_score"] = JsonValue(report.last_score);
    root["trend"] = JsonValue(report.trend);
    root["severity"] = JsonValue(drift_severity_name(report.severity));
    root["drifted"] = JsonValue(report.drifted);
    root["dominant_dimensions"] = JsonValue(std::move(dominant));
    root["summary"] = JsonValue(report.summary);
    root["samples"] = JsonValue(std::move(samples));
    return JsonValue(std::move(root));
}

bool read_entire_file(const std::string& path, std::string& out,
                      std::string* error) {
    std::ifstream stream(path, std::ios::binary);
    if (!stream) {
        set_error(error, "cannot open file for reading: " + path);
        return false;
    }
    std::ostringstream buffer;
    buffer << stream.rdbuf();
    if (!stream.good() && !stream.eof()) {
        set_error(error, "failed while reading file: " + path);
        return false;
    }
    out = buffer.str();
    return true;
}

}  // namespace

std::string to_json(const TraitVector& traits, bool pretty) {
    return dump_json(trait_vector_to_value(traits), pretty);
}

bool from_json(std::string_view json, TraitVector& out, std::string* error) {
    JsonValue value;
    if (!parse_json(json, value, error)) {
        return false;
    }
    return trait_vector_from_value(value, out, error);
}

std::string to_json(const StyleKnobs& knobs, bool pretty) {
    return dump_json(style_knobs_to_value(knobs), pretty);
}

bool from_json(std::string_view json, StyleKnobs& out, std::string* error) {
    JsonValue value;
    if (!parse_json(json, value, error)) {
        return false;
    }
    return style_knobs_from_value(value, out, error);
}

std::string to_json(const StyleConditioningConfig& config, bool pretty) {
    return dump_json(style_config_to_value(config), pretty);
}

bool from_json(std::string_view json, StyleConditioningConfig& out,
               std::string* error) {
    JsonValue value;
    if (!parse_json(json, value, error)) {
        return false;
    }
    return style_config_from_value(value, out, error);
}

std::string to_json(const CreativityGuidanceConfig& config, bool pretty) {
    return dump_json(guidance_config_to_value(config), pretty);
}

bool from_json(std::string_view json, CreativityGuidanceConfig& out,
               std::string* error) {
    JsonValue value;
    if (!parse_json(json, value, error)) {
        return false;
    }
    return guidance_config_from_value(value, out, error);
}

std::string to_json(const PersonalityProfile& profile, bool pretty) {
    return dump_json(profile_to_value(profile), pretty);
}

bool from_json(std::string_view json, PersonalityProfile& out,
               std::string* error) {
    JsonValue value;
    if (!parse_json(json, value, error)) {
        return false;
    }
    return profile_from_value(value, out, error);
}

std::string serialize_profile(const PersonalityProfile& profile, bool pretty) {
    return to_json(profile, pretty);
}

bool deserialize_profile(std::string_view json, PersonalityProfile& out,
                         std::string* error) {
    return from_json(json, out, error);
}

bool write_profile_file(const std::string& path,
                        const PersonalityProfile& profile,
                        std::string* error) {
    if (path.empty()) {
        set_error(error, "profile path may not be empty");
        return false;
    }
    if (!profile.valid()) {
        set_error(error, "refusing to write invalid personality profile");
        return false;
    }
    const std::string temp_path = path + ".tmp";
    {
        std::ofstream stream(temp_path,
                             std::ios::binary | std::ios::trunc);
        if (!stream) {
            set_error(error, "cannot open temporary profile path: " +
                                 temp_path);
            return false;
        }
        const std::string text = serialize_profile(profile, true);
        stream.write(text.data(), static_cast<std::streamsize>(text.size()));
        stream.flush();
        if (!stream.good()) {
            set_error(error, "failed writing temporary profile: " + temp_path);
            stream.close();
            std::remove(temp_path.c_str());
            return false;
        }
    }
    if (std::rename(temp_path.c_str(), path.c_str()) != 0) {
        set_error(error, "cannot replace profile file: " + path);
        std::remove(temp_path.c_str());
        return false;
    }
    return true;
}

bool read_profile_file(const std::string& path, PersonalityProfile& out,
                       std::string* error) {
    std::string text;
    if (!read_entire_file(path, text, error)) {
        return false;
    }
    return deserialize_profile(text, out, error);
}

std::string to_json(const SettingsMap& settings, bool pretty) {
    JsonValue::Object object;
    for (const auto& entry : settings) {
        const SettingValue& value = entry.second;
        switch (value.type()) {
            case SettingValue::Type::Null:
                object[entry.first] = JsonValue(nullptr);
                break;
            case SettingValue::Type::Bool:
                object[entry.first] = JsonValue(value.as_bool());
                break;
            case SettingValue::Type::Number:
                object[entry.first] = JsonValue(value.as_number());
                break;
            case SettingValue::Type::String:
                object[entry.first] = JsonValue(value.as_string());
                break;
            case SettingValue::Type::List: {
                JsonValue::Array array;
                for (const std::string& item : value.as_list()) {
                    array.emplace_back(item);
                }
                object[entry.first] = JsonValue(std::move(array));
                break;
            }
        }
    }
    return dump_json(JsonValue(std::move(object)), pretty);
}

bool from_json(std::string_view json, SettingsMap& out, std::string* error) {
    JsonValue value;
    if (!parse_json(json, value, error)) {
        return false;
    }
    if (!require_object(value, "settings", error)) {
        return false;
    }
    SettingsMap result;
    for (const auto& entry : *value.as_object()) {
        const JsonValue& item = entry.second;
        if (item.is_null()) {
            result[entry.first] = SettingValue::null();
        } else if (const bool* flag = item.as_bool()) {
            result[entry.first] = SettingValue(*flag);
        } else if (const double* number = item.as_number()) {
            result[entry.first] = SettingValue(*number);
        } else if (const std::string* text = item.as_string()) {
            result[entry.first] = SettingValue(*text);
        } else if (const JsonValue::Array* array = item.as_array()) {
            SettingValue::List list;
            for (const JsonValue& element : *array) {
                if (const std::string* text = element.as_string()) {
                    list.push_back(*text);
                } else if (const double* number = element.as_number()) {
                    list.push_back(format_json_number(*number));
                } else if (const bool* flag = element.as_bool()) {
                    list.push_back(*flag ? "true" : "false");
                } else if (element.is_null()) {
                    list.emplace_back();
                } else {
                    set_error(error, "settings." + entry.first +
                                         " array elements must be scalar");
                    return false;
                }
            }
            result[entry.first] = SettingValue(std::move(list));
        } else {
            set_error(error, "settings." + entry.first +
                                 " has unsupported value type");
            return false;
        }
    }
    out = std::move(result);
    return true;
}

std::string to_json(const DriftReport& report, bool pretty) {
    return dump_json(drift_report_to_value(report), pretty);
}

}  // namespace qwan::reasoning::personality
