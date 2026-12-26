#include "settings.hpp"

#include <algorithm>
#include <cerrno>
#include <cmath>
#include <cstdlib>
#include <iomanip>
#include <sstream>
#include <utility>

namespace qwan::reasoning::personality {
namespace {

std::string trim(std::string_view text) {
    std::size_t begin = 0;
    std::size_t end = text.size();
    while (begin < end) {
        const unsigned char ch = static_cast<unsigned char>(text[begin]);
        if (ch != ' ' && ch != '\t' && ch != '\r' && ch != '\n') {
            break;
        }
        ++begin;
    }
    while (end > begin) {
        const unsigned char ch = static_cast<unsigned char>(text[end - 1]);
        if (ch != ' ' && ch != '\t' && ch != '\r' && ch != '\n') {
            break;
        }
        --end;
    }
    return std::string(text.substr(begin, end - begin));
}

std::string lowercase(std::string_view text) {
    std::string out;
    out.reserve(text.size());
    for (char ch : text) {
        const unsigned char byte = static_cast<unsigned char>(ch);
        if (byte >= 'A' && byte <= 'Z') {
            out.push_back(static_cast<char>(byte - 'A' + 'a'));
        } else {
            out.push_back(ch);
        }
    }
    return out;
}

std::string format_number(double value) {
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

bool parse_number_literal(const std::string& text, double& out) {
    if (text.empty()) {
        return false;
    }
    errno = 0;
    char* end = nullptr;
    const double value = std::strtod(text.c_str(), &end);
    if (errno != 0 || end == text.c_str()) {
        return false;
    }
    while (*end != '\0') {
        if (*end != ' ' && *end != '\t' && *end != '\r' && *end != '\n') {
            return false;
        }
        ++end;
    }
    if (!std::isfinite(value)) {
        return false;
    }
    out = value;
    return true;
}

bool parse_bool_literal(const std::string& text, bool& out) {
    const std::string key = lowercase(trim(text));
    if (key == "true" || key == "1" || key == "yes" || key == "on") {
        out = true;
        return true;
    }
    if (key == "false" || key == "0" || key == "no" || key == "off") {
        out = false;
        return true;
    }
    return false;
}

std::string unquote(std::string_view raw) {
    std::string text = trim(raw);
    if (text.size() >= 2) {
        const char first = text.front();
        const char last = text.back();
        if ((first == '"' && last == '"') || (first == '\'' && last == '\'')) {
            return text.substr(1, text.size() - 2);
        }
    }
    return text;
}

SettingValue::List parse_list_literal(std::string_view raw) {
    std::string text = trim(raw);
    if (text.size() >= 2 && text.front() == '[' && text.back() == ']') {
        text = trim(text.substr(1, text.size() - 2));
    }
    SettingValue::List out;
    if (text.empty()) {
        return out;
    }
    std::string current;
    bool in_single = false;
    bool in_double = false;
    for (char ch : text) {
        if (ch == '\'' && !in_double) {
            in_single = !in_single;
            continue;
        }
        if (ch == '"' && !in_single) {
            in_double = !in_double;
            continue;
        }
        if (ch == ',' && !in_single && !in_double) {
            std::string item = trim(current);
            if (!item.empty()) {
                out.push_back(item);
            }
            current.clear();
            continue;
        }
        current.push_back(ch);
    }
    std::string item = trim(current);
    if (!item.empty()) {
        out.push_back(item);
    }
    return out;
}

bool starts_with(const std::string& value, std::string_view prefix) {
    return value.size() >= prefix.size() &&
           value.compare(0, prefix.size(), prefix) == 0;
}

}  // namespace

SettingValue::SettingValue() : value_(std::nullptr_t{}) {}

SettingValue::SettingValue(std::nullptr_t) : value_(std::nullptr_t{}) {}

SettingValue::SettingValue(bool value) : value_(value) {}

SettingValue::SettingValue(double value)
    : value_(std::isfinite(value) ? value : 0.0) {}

SettingValue::SettingValue(int value) : value_(static_cast<double>(value)) {}

SettingValue::SettingValue(long long value)
    : value_(static_cast<double>(value)) {}

SettingValue::SettingValue(std::string value) : value_(std::move(value)) {}

SettingValue::SettingValue(const char* value)
    : value_(std::string(value == nullptr ? "" : value)) {}

SettingValue::SettingValue(List value) : value_(std::move(value)) {}

SettingValue SettingValue::null() {
    return SettingValue(std::nullptr_t{});
}

SettingValue SettingValue::boolean(bool value) {
    return SettingValue(value);
}

SettingValue::Type SettingValue::type() const noexcept {
    if (std::holds_alternative<std::nullptr_t>(value_)) {
        return Type::Null;
    }
    if (std::holds_alternative<bool>(value_)) {
        return Type::Bool;
    }
    if (std::holds_alternative<double>(value_)) {
        return Type::Number;
    }
    if (std::holds_alternative<std::string>(value_)) {
        return Type::String;
    }
    return Type::List;
}

bool SettingValue::is_null() const noexcept {
    return type() == Type::Null;
}

bool SettingValue::is_bool() const noexcept {
    return type() == Type::Bool;
}

bool SettingValue::is_number() const noexcept {
    return type() == Type::Number;
}

bool SettingValue::is_string() const noexcept {
    return type() == Type::String;
}

bool SettingValue::is_list() const noexcept {
    return type() == Type::List;
}

bool SettingValue::as_bool(bool fallback) const {
    if (const bool* value = std::get_if<bool>(&value_)) {
        return *value;
    }
    if (const double* value = std::get_if<double>(&value_)) {
        return *value != 0.0;
    }
    if (const std::string* value = std::get_if<std::string>(&value_)) {
        bool parsed = false;
        if (parse_bool_literal(*value, parsed)) {
            return parsed;
        }
        return fallback;
    }
    if (const List* value = std::get_if<List>(&value_)) {
        return !value->empty();
    }
    return fallback;
}

double SettingValue::as_number(double fallback) const {
    if (const double* value = std::get_if<double>(&value_)) {
        return *value;
    }
    if (const bool* value = std::get_if<bool>(&value_)) {
        return *value ? 1.0 : 0.0;
    }
    if (const std::string* value = std::get_if<std::string>(&value_)) {
        double parsed = 0.0;
        if (parse_number_literal(*value, parsed)) {
            return parsed;
        }
        return fallback;
    }
    if (const List* value = std::get_if<List>(&value_)) {
        if (!value->empty()) {
            double parsed = 0.0;
            if (parse_number_literal((*value)[0], parsed)) {
                return parsed;
            }
        }
        return fallback;
    }
    return fallback;
}

long long SettingValue::as_integer(long long fallback) const {
    if (const double* value = std::get_if<double>(&value_)) {
        if (!std::isfinite(*value)) {
            return fallback;
        }
        return static_cast<long long>(std::llround(*value));
    }
    if (const bool* value = std::get_if<bool>(&value_)) {
        return *value ? 1 : 0;
    }
    const std::string text = is_string() ? std::get<std::string>(value_)
                                         : std::string();
    if (!text.empty()) {
        double parsed = 0.0;
        if (parse_number_literal(text, parsed)) {
            return static_cast<long long>(std::llround(parsed));
        }
    }
    return fallback;
}

std::string SettingValue::as_string(const std::string& fallback) const {
    if (const std::string* value = std::get_if<std::string>(&value_)) {
        return *value;
    }
    if (const bool* value = std::get_if<bool>(&value_)) {
        return *value ? "true" : "false";
    }
    if (const double* value = std::get_if<double>(&value_)) {
        return format_number(*value);
    }
    if (const List* value = std::get_if<List>(&value_)) {
        std::string out;
        for (std::size_t i = 0; i < value->size(); ++i) {
            if (i != 0) {
                out += ", ";
            }
            out += (*value)[i];
        }
        return out;
    }
    return fallback;
}

SettingValue::List SettingValue::as_list() const {
    if (const List* value = std::get_if<List>(&value_)) {
        return *value;
    }
    if (const std::string* value = std::get_if<std::string>(&value_)) {
        return parse_list_literal(*value);
    }
    if (is_null()) {
        return {};
    }
    return {as_string()};
}

const std::variant<std::nullptr_t, bool, double, std::string,
                   SettingValue::List>&
SettingValue::raw() const noexcept {
    return value_;
}

std::string SettingValue::type_name() const {
    switch (type()) {
        case Type::Null:
            return "null";
        case Type::Bool:
            return "bool";
        case Type::Number:
            return "number";
        case Type::String:
            return "string";
        case Type::List:
            return "list";
    }
    return "null";
}

std::string SettingValue::to_string() const {
    if (const std::string* value = std::get_if<std::string>(&value_)) {
        return *value;
    }
    if (const bool* value = std::get_if<bool>(&value_)) {
        return *value ? "true" : "false";
    }
    if (const double* value = std::get_if<double>(&value_)) {
        return format_number(*value);
    }
    if (const List* value = std::get_if<List>(&value_)) {
        std::string out = "[";
        for (std::size_t i = 0; i < value->size(); ++i) {
            if (i != 0) {
                out += ", ";
            }
            out += (*value)[i];
        }
        out += "]";
        return out;
    }
    return "null";
}

bool SettingValue::operator==(const SettingValue& other) const {
    if (type() != other.type()) {
        return false;
    }
    if (is_number()) {
        return std::fabs(std::get<double>(value_) -
                         std::get<double>(other.value_)) <= 1e-12;
    }
    return value_ == other.value_;
}

bool SettingValue::operator!=(const SettingValue& other) const {
    return !(*this == other);
}

const SettingValue* find_setting(const SettingsMap& settings,
                                 std::string_view key) {
    const auto it = settings.find(std::string(key));
    if (it == settings.end()) {
        return nullptr;
    }
    return &it->second;
}

const SettingValue* find_setting_any(
    const SettingsMap& settings,
    std::initializer_list<std::string_view> keys) {
    for (std::string_view key : keys) {
        const SettingValue* value = find_setting(settings, key);
        if (value != nullptr) {
            return value;
        }
    }
    return nullptr;
}

bool has_setting(const SettingsMap& settings, std::string_view key) {
    return find_setting(settings, key) != nullptr;
}

std::string get_setting_string(const SettingsMap& settings,
                               std::string_view key,
                               const std::string& fallback) {
    const SettingValue* value = find_setting(settings, key);
    if (value == nullptr) {
        return fallback;
    }
    return value->as_string(fallback);
}

std::string get_setting_string_any(
    const SettingsMap& settings,
    std::initializer_list<std::string_view> keys,
    const std::string& fallback) {
    const SettingValue* value = find_setting_any(settings, keys);
    if (value == nullptr) {
        return fallback;
    }
    return value->as_string(fallback);
}

bool get_setting_bool(const SettingsMap& settings, std::string_view key,
                      bool fallback) {
    const SettingValue* value = find_setting(settings, key);
    if (value == nullptr) {
        return fallback;
    }
    return value->as_bool(fallback);
}

bool get_setting_bool_any(const SettingsMap& settings,
                          std::initializer_list<std::string_view> keys,
                          bool fallback) {
    const SettingValue* value = find_setting_any(settings, keys);
    if (value == nullptr) {
        return fallback;
    }
    return value->as_bool(fallback);
}

double get_setting_number(const SettingsMap& settings, std::string_view key,
                          double fallback) {
    const SettingValue* value = find_setting(settings, key);
    if (value == nullptr) {
        return fallback;
    }
    return value->as_number(fallback);
}

double get_setting_number_any(const SettingsMap& settings,
                              std::initializer_list<std::string_view> keys,
                              double fallback) {
    const SettingValue* value = find_setting_any(settings, keys);
    if (value == nullptr) {
        return fallback;
    }
    return value->as_number(fallback);
}

long long get_setting_integer(const SettingsMap& settings, std::string_view key,
                              long long fallback) {
    const SettingValue* value = find_setting(settings, key);
    if (value == nullptr) {
        return fallback;
    }
    return value->as_integer(fallback);
}

long long get_setting_integer_any(const SettingsMap& settings,
                                  std::initializer_list<std::string_view> keys,
                                  long long fallback) {
    const SettingValue* value = find_setting_any(settings, keys);
    if (value == nullptr) {
        return fallback;
    }
    return value->as_integer(fallback);
}

SettingValue::List get_setting_list(const SettingsMap& settings,
                                    std::string_view key,
                                    const SettingValue::List& fallback) {
    const SettingValue* value = find_setting(settings, key);
    if (value == nullptr) {
        return fallback;
    }
    return value->as_list();
}

bool parse_setting_value(std::string_view raw, SettingValue& out) {
    const std::string text = trim(raw);
    if (text.empty()) {
        out = SettingValue(std::string());
        return true;
    }
    if (text.size() >= 2 && text.front() == '[' && text.back() == ']') {
        out = SettingValue(parse_list_literal(text));
        return true;
    }
    if (text.front() == '"' || text.front() == '\'') {
        out = SettingValue(unquote(text));
        return true;
    }
    bool boolean = false;
    if (parse_bool_literal(text, boolean)) {
        out = SettingValue(boolean);
        return true;
    }
    double number = 0.0;
    if (parse_number_literal(text, number)) {
        out = SettingValue(number);
        return true;
    }
    out = SettingValue(text);
    return true;
}

bool parse_flat_settings(std::string_view text, SettingsMap& out,
                         std::string* error) {
    std::size_t pos = 0;
    std::size_t line_number = 0;
    while (pos <= text.size()) {
        std::size_t end = text.find('\n', pos);
        if (end == std::string_view::npos) {
            end = text.size();
        }
        ++line_number;
        std::string line = trim(text.substr(pos, end - pos));
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        pos = end + 1;
        if (line.empty() || line.front() == '#' || line.front() == ';') {
            if (end == text.size()) {
                break;
            }
            continue;
        }
        const std::size_t eq = line.find('=');
        const std::size_t colon = line.find(':');
        std::size_t sep = std::string::npos;
        if (eq != std::string::npos && colon != std::string::npos) {
            sep = std::min(eq, colon);
        } else if (eq != std::string::npos) {
            sep = eq;
        } else if (colon != std::string::npos) {
            sep = colon;
        }
        if (sep == std::string::npos) {
            if (error != nullptr) {
                std::ostringstream stream;
                stream << "line " << line_number << ": expected key = value";
                *error = stream.str();
            }
            return false;
        }
        std::string key = trim(line.substr(0, sep));
        std::string value_text = trim(line.substr(sep + 1));
        if (key.empty()) {
            if (error != nullptr) {
                std::ostringstream stream;
                stream << "line " << line_number << ": empty key";
                *error = stream.str();
            }
            return false;
        }
        SettingValue value;
        if (!parse_setting_value(value_text, value)) {
            if (error != nullptr) {
                std::ostringstream stream;
                stream << "line " << line_number << ": invalid value for "
                       << key;
                *error = stream.str();
            }
            return false;
        }
        out[key] = std::move(value);
        if (end == text.size()) {
            break;
        }
    }
    return true;
}

bool is_known_personality_setting_key(std::string_view key) {
    if (is_schema_setting_key(key)) {
        return true;
    }
    const std::string text(key);
    static const std::vector<std::string> kExtensions = {
        kKeyPersonalityPreset,
        kKeyPersonalityVoice,
        kKeyPersonalityToneLabel,
        kKeyPersonalityPrecision,
        kKeyExtPreset,
        kKeyExtVoice,
        kKeyExtTone,
        kKeyExtVerbosity,
        kKeyExtHumor,
        kKeyExtWarmth,
        kKeyExtFormality,
        kKeyExtPrecision,
        kKeyExtDirectness,
        kKeyExtEmpathy,
        kKeyExtEnthusiasm,
        kKeyExtStyleScale,
        kKeyExtStyleNormalization,
        kKeyExtStyleIncludeTraits,
        kKeyExtStyleCreativityBias,
        kKeyExtCreativityEnabled,
        kKeyExtCreativityTemperatureSpan,
        kKeyExtCreativityTopPSpan,
        kKeyExtCreativityMinTemperature,
        kKeyExtCreativityMaxTemperature,
        kKeyExtCreativityMinTopP,
        kKeyExtCreativityMaxTopP,
        kKeyExtCreativityBias,
        kKeyExtCreativityAdjustTopP,
        kKeyExtCreativityAdjustReasoning,
        kKeyExtCreativityAdjustMaxTokens,
        kKeyExtPromptMaxChars,
    };
    for (const std::string& extension : kExtensions) {
        if (text == extension) {
            return true;
        }
    }
    if (starts_with(text, kKeyExtTraitsPrefix) &&
        text.size() > std::string_view(kKeyExtTraitsPrefix).size()) {
        return true;
    }
    if (starts_with(text, kKeyExtCustomTraitsPrefix) &&
        text.size() > std::string_view(kKeyExtCustomTraitsPrefix).size()) {
        return true;
    }
    if (starts_with(text, "personality.traits.") ||
        starts_with(text, "personality.custom_traits.") ||
        starts_with(text, "personality.creativity.") ||
        starts_with(text, "personality.style_conditioning.")) {
        return true;
    }
    return false;
}

}  // namespace qwan::reasoning::personality
