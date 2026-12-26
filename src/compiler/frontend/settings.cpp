#include "settings.hpp"

#include <cctype>
#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <limits>
#include <sstream>
#include <utility>

namespace qwan::compiler::frontend {

// ---- JSON -----------------------------------------------------------------

std::string jsonEscapeString(const std::string& s) {
    return detail::jsonEscape(s);
}

std::string JsonValue::typeName() const {
    switch (type) {
        case Type::Null: return "null";
        case Type::Bool: return "boolean";
        case Type::Number: return "number";
        case Type::String: return "string";
        case Type::Array: return "array";
        case Type::Object: return "object";
    }
    return "unknown";
}

std::string JsonValue::toJson(bool pretty, int indent) const {
    std::string pad(static_cast<std::size_t>(indent), ' ');
    std::string childPad(static_cast<std::size_t>(indent + 2), ' ');
    switch (type) {
        case Type::Null: return "null";
        case Type::Bool: return boolValue ? "true" : "false";
        case Type::Number: {
            if (isInteger) return std::to_string(integerValue);
            std::ostringstream os;
            os.precision(17);
            if (std::isfinite(numberValue)) {
                os << numberValue;
            } else {
                os << "null";
            }
            return os.str();
        }
        case Type::String: return "\"" + jsonEscapeString(stringValue) + "\"";
        case Type::Array: {
            if (array.empty()) return "[]";
            std::ostringstream os;
            os << '[';
            for (std::size_t i = 0; i < array.size(); ++i) {
                if (i) os << ',';
                if (pretty) os << '\n' << childPad;
                os << array[i].toJson(pretty, indent + 2);
            }
            if (pretty) os << '\n' << pad;
            os << ']';
            return os.str();
        }
        case Type::Object: {
            if (object.empty()) return "{}";
            std::ostringstream os;
            os << '{';
            bool first = true;
            for (const auto& kv : object) {
                if (!first) os << ',';
                first = false;
                if (pretty) os << '\n' << childPad;
                os << '"' << jsonEscapeString(kv.first) << '"' << ':';
                if (pretty) os << ' ';
                os << kv.second.toJson(pretty, indent + 2);
            }
            if (pretty) os << '\n' << pad;
            os << '}';
            return os.str();
        }
    }
    return "null";
}

namespace {

class JsonParser {
public:
    explicit JsonParser(const std::string& text) : text_(text) {}

    bool parse(JsonValue& out, JsonParseError& error) {
        skipWs();
        if (!parseValue(out, 0)) {
            error = err_;
            return false;
        }
        skipWs();
        if (!eof()) {
            fail("unexpected trailing content after JSON value");
            error = err_;
            return false;
        }
        error.ok = true;
        return true;
    }

private:
    bool eof() const { return pos_ >= text_.size(); }
    char peek(std::size_t off = 0) const {
        return pos_ + off < text_.size() ? text_[pos_ + off] : '\0';
    }
    char advance() {
        if (eof()) return '\0';
        char c = text_[pos_++];
        if (c == '\n') {
            ++line_;
            col_ = 1;
        } else if (c == '\r') {
            if (pos_ < text_.size() && text_[pos_] == '\n') ++pos_;
            ++line_;
            col_ = 1;
        } else {
            ++col_;
        }
        return c;
    }
    void skipWs() {
        while (!eof()) {
            char c = peek();
            if (c == ' ' || c == '\t' || c == '\n' || c == '\r') {
                advance();
            } else {
                break;
            }
        }
    }
    void fail(const std::string& message) {
        if (!err_.ok) return; // keep first error
        err_.ok = false;
        err_.message = message;
        err_.offset = pos_;
        err_.line = line_;
        err_.column = col_;
    }

    bool parseValue(JsonValue& out, int depth) {
        if (depth > 128) {
            fail("JSON nesting depth exceeded");
            return false;
        }
        skipWs();
        if (eof()) {
            fail("unexpected end of JSON input");
            return false;
        }
        char c = peek();
        if (c == '{') return parseObject(out, depth);
        if (c == '[') return parseArray(out, depth);
        if (c == '"') {
            std::string s;
            if (!parseString(s)) return false;
            out = JsonValue::makeString(std::move(s));
            return true;
        }
        if (c == 't') {
            if (!consumeWord("true")) return false;
            out = JsonValue::makeBool(true);
            return true;
        }
        if (c == 'f') {
            if (!consumeWord("false")) return false;
            out = JsonValue::makeBool(false);
            return true;
        }
        if (c == 'n') {
            if (!consumeWord("null")) return false;
            out = JsonValue::null();
            return true;
        }
        if (c == '-' || (c >= '0' && c <= '9')) return parseNumber(out);
        fail(std::string("unexpected character '") + c + "' in JSON");
        return false;
    }

    bool consumeWord(const char* word) {
        std::size_t n = 0;
        while (word[n] != '\0') {
            if (peek() != word[n]) {
                fail(std::string("expected '") + word + "'");
                return false;
            }
            advance();
            ++n;
        }
        return true;
    }

    bool parseString(std::string& out) {
        if (peek() != '"') {
            fail("expected string");
            return false;
        }
        advance();
        while (!eof()) {
            char c = peek();
            if (c == '"') {
                advance();
                return true;
            }
            if (static_cast<unsigned char>(c) < 0x20) {
                fail("control character in JSON string");
                return false;
            }
            if (c != '\\') {
                out.push_back(advance());
                continue;
            }
            advance();
            if (eof()) {
                fail("unterminated escape in JSON string");
                return false;
            }
            char e = advance();
            switch (e) {
                case '"': out.push_back('"'); break;
                case '\\': out.push_back('\\'); break;
                case '/': out.push_back('/'); break;
                case 'b': out.push_back('\b'); break;
                case 'f': out.push_back('\f'); break;
                case 'n': out.push_back('\n'); break;
                case 'r': out.push_back('\r'); break;
                case 't': out.push_back('\t'); break;
                case 'u': {
                    std::uint32_t cp = 0;
                    for (int i = 0; i < 4; ++i) {
                        if (eof()) {
                            fail("unterminated \\u escape in JSON string");
                            return false;
                        }
                        char h = advance();
                        int v = -1;
                        if (h >= '0' && h <= '9') v = h - '0';
                        else if (h >= 'a' && h <= 'f') v = h - 'a' + 10;
                        else if (h >= 'A' && h <= 'F') v = h - 'A' + 10;
                        if (v < 0) {
                            fail("invalid \\u escape in JSON string");
                            return false;
                        }
                        cp = cp * 16 + static_cast<std::uint32_t>(v);
                    }
                    if (cp >= 0xD800 && cp <= 0xDBFF) {
                        if (peek() == '\\' && peek(1) == 'u') {
                            advance();
                            advance();
                            std::uint32_t low = 0;
                            for (int i = 0; i < 4; ++i) {
                                if (eof()) {
                                    fail("unterminated surrogate escape");
                                    return false;
                                }
                                char h = advance();
                                int v = -1;
                                if (h >= '0' && h <= '9') v = h - '0';
                                else if (h >= 'a' && h <= 'f') v = h - 'a' + 10;
                                else if (h >= 'A' && h <= 'F') v = h - 'A' + 10;
                                if (v < 0) {
                                    fail("invalid surrogate escape");
                                    return false;
                                }
                                low = low * 16 + static_cast<std::uint32_t>(v);
                            }
                            if (low < 0xDC00 || low > 0xDFFF) {
                                fail("invalid low surrogate in JSON string");
                                return false;
                            }
                            cp = 0x10000 + ((cp - 0xD800) << 10) + (low - 0xDC00);
                        } else {
                            fail("unpaired high surrogate in JSON string");
                            return false;
                        }
                    } else if (cp >= 0xDC00 && cp <= 0xDFFF) {
                        fail("unpaired low surrogate in JSON string");
                        return false;
                    }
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

    bool parseNumber(JsonValue& out) {
        std::size_t start = pos_;
        bool isFloat = false;
        if (peek() == '-') advance();
        if (peek() == '0') {
            advance();
            if (peek() >= '0' && peek() <= '9') {
                fail("leading zero in JSON number");
                return false;
            }
        } else if (peek() >= '1' && peek() <= '9') {
            while (peek() >= '0' && peek() <= '9') advance();
        } else {
            fail("invalid JSON number");
            return false;
        }
        if (peek() == '.') {
            isFloat = true;
            advance();
            if (!(peek() >= '0' && peek() <= '9')) {
                fail("expected digit after decimal point");
                return false;
            }
            while (peek() >= '0' && peek() <= '9') advance();
        }
        if (peek() == 'e' || peek() == 'E') {
            isFloat = true;
            advance();
            if (peek() == '+' || peek() == '-') advance();
            if (!(peek() >= '0' && peek() <= '9')) {
                fail("expected digit in exponent");
                return false;
            }
            while (peek() >= '0' && peek() <= '9') advance();
        }
        std::string token = text_.substr(start, pos_ - start);
        if (!isFloat) {
            errno = 0;
            char* end = nullptr;
            long long v = std::strtoll(token.c_str(), &end, 10);
            if (errno == 0 && end && *end == '\0') {
                out = JsonValue::makeInt(static_cast<std::int64_t>(v));
                return true;
            }
        }
        errno = 0;
        char* end = nullptr;
        double d = std::strtod(token.c_str(), &end);
        if (errno == ERANGE || !end || *end != '\0' || !std::isfinite(d)) {
            fail("JSON number out of finite double range");
            return false;
        }
        out = JsonValue::makeNumber(d);
        return true;
    }

    bool parseArray(JsonValue& out, int depth) {
        advance(); // '['
        out = JsonValue::makeArray();
        skipWs();
        if (peek() == ']') {
            advance();
            return true;
        }
        while (true) {
            JsonValue item;
            if (!parseValue(item, depth + 1)) return false;
            out.array.push_back(std::move(item));
            skipWs();
            if (peek() == ',') {
                advance();
                skipWs();
                if (peek() == ']') {
                    fail("trailing comma in JSON array");
                    return false;
                }
                continue;
            }
            if (peek() == ']') {
                advance();
                return true;
            }
            fail("expected ',' or ']' in JSON array");
            return false;
        }
    }

    bool parseObject(JsonValue& out, int depth) {
        advance(); // '{'
        out = JsonValue::makeObject();
        skipWs();
        if (peek() == '}') {
            advance();
            return true;
        }
        while (true) {
            skipWs();
            if (peek() != '"') {
                fail("expected string key in JSON object");
                return false;
            }
            std::string key;
            if (!parseString(key)) return false;
            skipWs();
            if (peek() != ':') {
                fail("expected ':' after JSON object key");
                return false;
            }
            advance();
            JsonValue value;
            if (!parseValue(value, depth + 1)) return false;
            out.object[std::move(key)] = std::move(value);
            skipWs();
            if (peek() == ',') {
                advance();
                skipWs();
                if (peek() == '}') {
                    fail("trailing comma in JSON object");
                    return false;
                }
                continue;
            }
            if (peek() == '}') {
                advance();
                return true;
            }
            fail("expected ',' or '}' in JSON object");
            return false;
        }
    }

    const std::string& text_;
    std::size_t pos_ = 0;
    std::uint32_t line_ = 1;
    std::uint32_t col_ = 1;
    JsonParseError err_;
};

} // namespace

JsonValue parseJson(const std::string& text, JsonParseError& error) {
    JsonValue out;
    JsonParser parser(text);
    if (!parser.parse(out, error)) return JsonValue::null();
    error.ok = true;
    return out;
}

bool parseJsonChecked(const std::string& text, JsonValue& out,
                      JsonParseError& error) {
    JsonParser parser(text);
    return parser.parse(out, error);
}

// ---- schema ---------------------------------------------------------------

void SettingsSchema::walk(const JsonValue& node, const std::string& path,
                          const std::string& section) {
    if (!node.isObject()) return;
    const JsonValue* props = node.find("properties");
    if (props && props->isObject()) {
        std::string sec = section;
        if (path.empty()) sec = "";
        for (const auto& kv : props->object) {
            std::string childPath = path.empty() ? kv.first : path + "." + kv.first;
            std::string childSection = path.empty() ? kv.first : sec;
            walk(kv.second, childPath, childSection);
        }
        return;
    }
    const JsonValue* typeVal = node.find("type");
    if (!typeVal || !typeVal->isString()) return;
    if (typeVal->stringValue == "object") return;
    SchemaKnob knob;
    knob.path = path;
    knob.type = typeVal->stringValue;
    std::size_t firstDot = path.find('.');
    knob.section = section.empty() && firstDot == std::string::npos
                       ? ""
                       : section;
    if (knob.section.empty()) {
        if (firstDot != std::string::npos) {
            knob.section = path.substr(0, firstDot);
        } else {
            knob.section = path;
        }
    }
    std::size_t lastDot = path.rfind('.');
    knob.leaf = lastDot == std::string::npos ? path : path.substr(lastDot + 1);
    if (lastDot != std::string::npos) {
        std::string prefix = path.substr(0, lastDot);
        if (!knob.section.empty() && prefix.size() > knob.section.size() + 1 &&
            prefix.compare(0, knob.section.size(), knob.section) == 0 &&
            prefix[knob.section.size()] == '.') {
            knob.group = prefix.substr(knob.section.size() + 1);
        } else if (prefix != knob.section) {
            knob.group = prefix;
        }
    }
    if (const JsonValue* d = node.find("description")) {
        if (d->isString()) knob.description = d->stringValue;
    }
    if (const JsonValue* def = node.find("default")) {
        knob.hasDefault = true;
        knob.defaultValue = *def;
    }
    if (const JsonValue* en = node.find("enum")) {
        if (en->isArray()) knob.enumValues = en->array;
    }
    if (const JsonValue* mn = node.find("minimum")) {
        if (mn->isNumber()) {
            knob.hasMinimum = true;
            knob.minimum = mn->numberValue;
        }
    }
    if (const JsonValue* mx = node.find("maximum")) {
        if (mx->isNumber()) {
            knob.hasMaximum = true;
            knob.maximum = mx->numberValue;
        }
    }
    if (const JsonValue* items = node.find("items")) {
        if (items->isObject()) {
            if (const JsonValue* it = items->find("type")) {
                if (it->isString()) knob.itemType = it->stringValue;
            }
        }
    }
    knobs_[path] = std::move(knob);
}

bool SettingsSchema::loadFromJson(const JsonValue& root, std::string& error) {
    if (!root.isObject()) {
        error = "settings schema root must be a JSON object";
        return false;
    }
    knobs_.clear();
    if (const JsonValue* v = root.find("x-qwan-schema-version")) {
        if (v->isString()) version_ = v->stringValue;
    }
    walk(root, "", "");
    if (knobs_.empty()) {
        error = "settings schema contains no leaf knobs";
        return false;
    }
    loaded_ = true;
    return true;
}

bool SettingsSchema::loadFromString(const std::string& text, std::string& error) {
    JsonParseError perr;
    JsonValue root = parseJson(text, perr);
    if (!perr.ok) {
        std::ostringstream os;
        os << "schema JSON parse error at " << perr.line << ':' << perr.column
           << ": " << perr.message;
        error = os.str();
        return false;
    }
    return loadFromJson(root, error);
}

static bool readTextFile(const std::string& path, std::string& out,
                         const std::function<bool(const std::string&, std::string&)>&
                             reader) {
    if (reader) {
        if (reader(path, out)) return true;
    }
    std::ifstream in(path, std::ios::binary);
    if (!in) return false;
    std::ostringstream os;
    os << in.rdbuf();
    if (in.bad()) return false;
    out = os.str();
    return true;
}

bool SettingsSchema::loadFromFile(
    const std::string& path, std::string& error,
    const std::function<bool(const std::string&, std::string&)>& reader) {
    std::string text;
    if (!readTextFile(path, text, reader)) {
        error = "cannot read schema file '" + path + "'";
        return false;
    }
    if (!loadFromString(text, error)) {
        error = path + ": " + error;
        return false;
    }
    return true;
}

const SchemaKnob* SettingsSchema::findKnob(const std::string& path) const {
    auto it = knobs_.find(path);
    return it == knobs_.end() ? nullptr : &it->second;
}

std::vector<const SchemaKnob*> SettingsSchema::knobsInSection(
    const std::string& section) const {
    std::vector<const SchemaKnob*> out;
    const std::string prefix = section + ".";
    for (const auto& kv : knobs_) {
        if (kv.first.compare(0, prefix.size(), prefix) == 0) {
            out.push_back(&kv.second);
        }
    }
    return out;
}

// ---- store ----------------------------------------------------------------

void SettingsStore::flatten(const JsonValue& node, const std::string& prefix) {
    if (node.isObject()) {
        for (const auto& kv : node.object) {
            std::string path = prefix.empty() ? kv.first : prefix + "." + kv.first;
            if (kv.second.isObject()) {
                flatten(kv.second, path);
            } else {
                values_[path] = kv.second;
            }
        }
        return;
    }
    if (!prefix.empty()) values_[prefix] = node;
}

bool SettingsStore::loadFromJson(const JsonValue& root, std::string& error) {
    if (!root.isObject()) {
        error = "settings file root must be a JSON object";
        return false;
    }
    values_.clear();
    flatten(root, "");
    loaded_ = true;
    return true;
}

bool SettingsStore::loadFromString(const std::string& text, std::string& error) {
    JsonParseError perr;
    JsonValue root = parseJson(text, perr);
    if (!perr.ok) {
        std::ostringstream os;
        os << "settings JSON parse error at " << perr.line << ':' << perr.column
           << ": " << perr.message;
        error = os.str();
        return false;
    }
    return loadFromJson(root, error);
}

bool SettingsStore::loadFromFile(
    const std::string& path, std::string& error,
    const std::function<bool(const std::string&, std::string&)>& reader) {
    std::string text;
    if (!readTextFile(path, text, reader)) {
        error = "cannot read settings file '" + path + "'";
        return false;
    }
    if (!loadFromString(text, error)) {
        error = path + ": " + error;
        return false;
    }
    return true;
}

bool SettingsStore::has(const std::string& path) const {
    return values_.find(path) != values_.end();
}

const JsonValue* SettingsStore::get(const std::string& path) const {
    auto it = values_.find(path);
    return it == values_.end() ? nullptr : &it->second;
}

// ---- resolver -------------------------------------------------------------

std::string SettingsResolver::sectionFor(ConfigBlockKind kind) {
    switch (kind) {
        case ConfigBlockKind::MoE: return "sparsity_moe";
        case ConfigBlockKind::Sparse: return "sparsity_moe";
        case ConfigBlockKind::Adapter:
        case ConfigBlockKind::Adapters: return "adapters";
        case ConfigBlockKind::Reasoning: return "reasoning_latent";
        case ConfigBlockKind::QuantizationPlan: return "quant";
        case ConfigBlockKind::FastWeights: return "fast_weights";
        case ConfigBlockKind::Training: return "training";
        case ConfigBlockKind::Settings: return "";
        case ConfigBlockKind::Other: return "";
    }
    return "";
}

std::string SettingsResolver::sectionForBlock(const ConfigBlock& block) const {
    return sectionFor(block.kind);
}

static std::string joinGroups(const std::vector<std::string>& groups) {
    std::string out;
    for (std::size_t i = 0; i < groups.size(); ++i) {
        if (i) out += '.';
        out += groups[i];
    }
    return out;
}

const SchemaKnob* SettingsResolver::resolveKey(
    ConfigBlockKind kind, const std::vector<std::string>& groups,
    const std::string& key) const {
    if (!hasSchema() || key.empty()) return nullptr;
    const std::string section = sectionFor(kind);
    const std::string joinedGroups = joinGroups(groups);
    auto tryPath = [&](const std::string& path) -> const SchemaKnob* {
        if (path.empty()) return nullptr;
        return schema_->findKnob(path);
    };

    if (kind == ConfigBlockKind::Settings) {
        if (const SchemaKnob* k = tryPath(key)) return k;
        if (!joinedGroups.empty()) {
            if (const SchemaKnob* k = tryPath(joinedGroups + "." + key)) return k;
        }
        // Find a unique leaf name across the whole schema.
        std::string leaf = key;
        std::size_t dot = key.rfind('.');
        if (dot != std::string::npos) leaf = key.substr(dot + 1);
        const SchemaKnob* unique = nullptr;
        std::size_t matches = 0;
        for (const auto& kv : schema_->knobs()) {
            if (kv.second.leaf == leaf) {
                unique = &kv.second;
                ++matches;
            }
        }
        if (matches == 1) return unique;
        if (matches > 1 && !groups.empty()) {
            for (const auto& kv : schema_->knobs()) {
                if (kv.second.leaf == leaf &&
                    kv.second.group.find(groups.back()) != std::string::npos) {
                    return &kv.second;
                }
            }
        }
        return nullptr;
    }

    if (section.empty()) return nullptr;

    // Context-qualified path first: `section.group...key`.
    if (!joinedGroups.empty() && key.find('.') == std::string::npos) {
        if (const SchemaKnob* k = tryPath(section + "." + joinedGroups + "." + key)) {
            return k;
        }
    }

    // Explicit aliases between .qms vocabulary and schema knob names.
    if (kind == ConfigBlockKind::Training) {
        static const std::map<std::string, std::string> aliases = {
            {"lr", "training.optimizer.learning_rate"},
            {"learning_rate", "training.optimizer.learning_rate"},
            {"dataset", "training.data.dataset_path"},
            {"dataset_path", "training.data.dataset_path"},
            {"epochs", "training.loop.epochs"},
            {"batch_size", "training.loop.batch_size"},
            {"grad_accum", "training.loop.gradient_accumulation_steps"},
            {"gradient_accumulation_steps", "training.loop.gradient_accumulation_steps"},
            {"max_steps", "training.loop.max_steps"},
            {"shuffle", "training.loop.shuffle"},
            {"seed", "training.checkpoints.seed"},
            {"checkpoint", "training.checkpoints.checkpoint_dir"},
            {"checkpoint_dir", "training.checkpoints.checkpoint_dir"},
            {"optimizer", "training.optimizer.optimizer"},
            {"weight_decay", "training.optimizer.weight_decay"},
            {"beta1", "training.optimizer.beta1"},
            {"beta2", "training.optimizer.beta2"},
            {"eps", "training.optimizer.eps"},
            {"precision", "training.precision.precision"},
            {"loss_scale", "training.precision.loss_scale"},
            {"loss_scaler", "training.precision.loss_scaler"},
            {"grad_clip_norm", "training.precision.grad_clip_norm"},
            {"grad_clip_value", "training.precision.grad_clip_value"},
            {"zero_stage", "training.precision.zero_stage"},
            {"save_every_steps", "training.checkpoints.save_every_steps"},
            {"keep_last", "training.checkpoints.keep_last"},
            {"keep_best", "training.checkpoints.keep_best"},
            {"resume_from", "training.checkpoints.resume_from"},
            {"max_seq_length", "training.data.max_seq_length"},
            {"packing", "training.data.packing"},
            {"validation_split", "training.data.validation_split"},
            {"num_workers", "training.data.num_workers"},
            {"prefetch_batches", "training.data.prefetch_batches"},
            {"enabled", "training.loop.enabled"}
        };
        auto it = aliases.find(key);
        if (it != aliases.end()) {
            if (const SchemaKnob* k = tryPath(it->second)) return k;
        }
    } else if (kind == ConfigBlockKind::QuantizationPlan) {
        static const std::map<std::string, std::string> aliases = {
            {"enabled", "quant.scheme.enabled"},
            {"method", "quant.scheme.method"},
            {"bits", "quant.scheme.weight_bits"},
            {"weight_bits", "quant.scheme.weight_bits"},
            {"activation_bits", "quant.scheme.activation_bits"},
            {"group_size", "quant.scheme.group_size"},
            {"symmetric", "quant.scheme.symmetric"},
            {"per_channel", "quant.granularity.per_channel"},
            {"per_group", "quant.granularity.per_group"},
            {"per_token", "quant.granularity.per_token"},
            {"block_size", "quant.granularity.block_size"},
            {"scale_dtype", "quant.granularity.scale_dtype"},
            {"zero_point_dtype", "quant.granularity.zero_point_dtype"}
        };
        auto it = aliases.find(key);
        if (it != aliases.end()) {
            if (const SchemaKnob* k = tryPath(it->second)) return k;
        }
    } else if (kind == ConfigBlockKind::MoE) {
        static const std::map<std::string, std::string> aliases = {
            {"top_k", "sparsity_moe.moe.experts_per_token"},
            {"num_experts_per_tok", "sparsity_moe.moe.experts_per_token"},
            {"experts_per_token", "sparsity_moe.moe.experts_per_token"},
            {"capacity_factor", "sparsity_moe.moe.expert_capacity_factor"},
            {"expert_capacity_factor", "sparsity_moe.moe.expert_capacity_factor"},
            {"router_aux_loss", "sparsity_moe.routing.router_aux_loss"},
            {"aux_loss_coeff", "sparsity_moe.routing.router_aux_loss"},
            {"router_z_loss", "sparsity_moe.routing.router_z_loss"},
            {"jitter_noise", "sparsity_moe.routing.jitter_noise"},
            {"normalize_gate", "sparsity_moe.routing.normalize_gate"},
            {"drop_tokens", "sparsity_moe.routing.drop_tokens"}
        };
        auto it = aliases.find(key);
        if (it != aliases.end()) {
            if (const SchemaKnob* k = tryPath(it->second)) return k;
        }
    } else if (kind == ConfigBlockKind::Sparse) {
        static const std::map<std::string, std::string> aliases = {
            {"ratio", "sparsity_moe.sparsity.sparsity_ratio"},
            {"sparsity_ratio", "sparsity_moe.sparsity.sparsity_ratio"},
            {"enabled", "sparsity_moe.sparsity.enabled"},
            {"pattern", "sparsity_moe.sparsity.pattern"},
            {"method", "sparsity_moe.pruning.method"}
        };
        auto it = aliases.find(key);
        if (it != aliases.end()) {
            if (const SchemaKnob* k = tryPath(it->second)) return k;
        }
    } else if (kind == ConfigBlockKind::Reasoning) {
        static const std::map<std::string, std::string> aliases = {
            {"enabled", "reasoning_latent.budget.enabled"},
            {"style", "reasoning_latent.mode.style"},
            {"verbosity", "reasoning_latent.mode.verbosity"},
            {"latent_dim", "reasoning_latent.latent.latent_dim"},
            {"num_recurrent_steps", "reasoning_latent.latent.num_recurrent_steps"},
            {"dtype", "reasoning_latent.latent.recurrent_state_dtype"},
            {"recurrent_state_dtype", "reasoning_latent.latent.recurrent_state_dtype"},
            {"trace_dir", "reasoning_latent.traces.save_trace_dir"},
            {"save_trace_dir", "reasoning_latent.traces.save_trace_dir"}
        };
        auto it = aliases.find(key);
        if (it != aliases.end()) {
            if (const SchemaKnob* k = tryPath(it->second)) return k;
        }
    } else if (kind == ConfigBlockKind::Adapter ||
               kind == ConfigBlockKind::Adapters) {
        static const std::map<std::string, std::string> aliases = {
            {"enabled", "adapters.lora.enabled"},
            {"rank", "adapters.lora.rank"},
            {"alpha", "adapters.lora.alpha"},
            {"dropout", "adapters.lora.dropout"},
            {"target_modules", "adapters.lora.target_modules"},
            {"merge_on_load", "adapters.lora.merge_on_load"},
            {"routing_mode", "adapters.routing.routing_mode"}
        };
        auto it = aliases.find(key);
        if (it != aliases.end()) {
            if (const SchemaKnob* k = tryPath(it->second)) return k;
        }
    } else if (kind == ConfigBlockKind::FastWeights) {
        static const std::map<std::string, std::string> aliases = {
            {"enabled", "fast_weights.format.enabled"},
            {"format", "fast_weights.format.format"},
            {"compression", "fast_weights.format.compression"},
            {"lazy", "fast_weights.loading.lazy"},
            {"mmap", "fast_weights.loading.mmap"},
            {"delta_enabled", "fast_weights.delta.delta_enabled"}
        };
        auto it = aliases.find(key);
        if (it != aliases.end()) {
            if (const SchemaKnob* k = tryPath(it->second)) return k;
        }
    }

    if (const SchemaKnob* k = tryPath(section + "." + key)) return k;
    if (!joinedGroups.empty()) {
        if (const SchemaKnob* k = tryPath(section + "." + joinedGroups + "." + key)) {
            return k;
        }
    }

    std::string leaf = key;
    std::size_t dot = leaf.rfind('.');
    if (dot != std::string::npos) leaf = leaf.substr(dot + 1);
    return findByLeaf(section, groups, leaf);
}

const SchemaKnob* SettingsResolver::findByLeaf(
    const std::string& section, const std::vector<std::string>& groups,
    const std::string& leaf) const {
    const SchemaKnob* chosen = nullptr;
    std::size_t matches = 0;
    std::string groupFilter = groups.empty() ? std::string() : groups.back();
    const SchemaKnob* groupMatch = nullptr;
    for (const auto& kv : schema_->knobs()) {
        const SchemaKnob& k = kv.second;
        if (k.section != section || k.leaf != leaf) continue;
        ++matches;
        if (!groupMatch && !groupFilter.empty() &&
            k.group.find(groupFilter) != std::string::npos) {
            groupMatch = &k;
        }
        if (!chosen) chosen = &k;
    }
    if (groupMatch) return groupMatch;
    return matches >= 1 ? chosen : nullptr;
}

JsonValue SettingsResolver::effectiveValue(const SchemaKnob& knob) const {
    if (store_) {
        if (const JsonValue* v = store_->get(knob.path)) {
            return *v;
        }
    }
    if (knob.hasDefault) return knob.defaultValue;
    return JsonValue::null();
}

const JsonValue* SettingsResolver::storeOverride(const std::string& path) const {
    if (!store_) return nullptr;
    return store_->get(path);
}

bool SettingsResolver::validateValue(const SchemaKnob& knob,
                                     const JsonValue& value,
                                     std::string& error) const {
    auto enumOk = [&](const JsonValue& v) {
        if (knob.enumValues.empty()) return true;
        for (const JsonValue& allowed : knob.enumValues) {
            if (allowed.type != v.type) continue;
            switch (v.type) {
                case JsonValue::Type::Null: return true;
                case JsonValue::Type::Bool:
                    if (allowed.boolValue == v.boolValue) return true;
                    break;
                case JsonValue::Type::Number:
                    if (allowed.numberValue == v.numberValue) return true;
                    break;
                case JsonValue::Type::String:
                    if (allowed.stringValue == v.stringValue) return true;
                    break;
                case JsonValue::Type::Array:
                    if (allowed.toJson() == v.toJson()) return true;
                    break;
                case JsonValue::Type::Object:
                    return true;
            }
        }
        return false;
    };

    if (knob.type == "boolean") {
        if (!value.isBool()) {
            error = "expected boolean, got " + value.typeName();
            return false;
        }
    } else if (knob.type == "integer") {
        if (!value.isNumber() || !value.isInteger) {
            error = "expected integer, got " + value.typeName();
            return false;
        }
    } else if (knob.type == "number") {
        if (!value.isNumber()) {
            error = "expected number, got " + value.typeName();
            return false;
        }
        if (!std::isfinite(value.numberValue)) {
            error = "number must be finite";
            return false;
        }
    } else if (knob.type == "string") {
        if (!value.isString()) {
            error = "expected string, got " + value.typeName();
            return false;
        }
    } else if (knob.type == "array") {
        if (!value.isArray()) {
            error = "expected array, got " + value.typeName();
            return false;
        }
        if (!knob.itemType.empty()) {
            for (const JsonValue& item : value.array) {
                if (knob.itemType == "string" && !item.isString()) {
                    error = "expected array of strings";
                    return false;
                }
                if (knob.itemType == "integer" &&
                    (!item.isNumber() || !item.isInteger)) {
                    error = "expected array of integers";
                    return false;
                }
                if (knob.itemType == "number" && !item.isNumber()) {
                    error = "expected array of numbers";
                    return false;
                }
                if (knob.itemType == "boolean" && !item.isBool()) {
                    error = "expected array of booleans";
                    return false;
                }
            }
        }
    }
    if (value.isNumber()) {
        if (knob.hasMinimum && value.numberValue < knob.minimum) {
            std::ostringstream os;
            os << "value " << value.numberValue << " is below minimum "
               << knob.minimum;
            error = os.str();
            return false;
        }
        if (knob.hasMaximum && value.numberValue > knob.maximum) {
            std::ostringstream os;
            os << "value " << value.numberValue << " is above maximum "
               << knob.maximum;
            error = os.str();
            return false;
        }
    }
    if (!enumOk(value)) {
        error = "value is not one of the allowed enum values";
        return false;
    }
    return true;
}

std::vector<const SchemaKnob*> SettingsResolver::knobsForBlock(
    ConfigBlockKind kind) const {
    if (!hasSchema()) return {};
    std::string section = sectionFor(kind);
    if (section.empty()) return {};
    return schema_->knobsInSection(section);
}

JsonValue exprToJsonLiteral(const Expr& expr, bool& ok) {
    ok = true;
    switch (expr.kind) {
        case Expr::Kind::IntLit: return JsonValue::makeInt(expr.intValue);
        case Expr::Kind::FloatLit: return JsonValue::makeNumber(expr.floatValue);
        case Expr::Kind::BoolLit: return JsonValue::makeBool(expr.boolValue);
        case Expr::Kind::StringLit:
            return JsonValue::makeString(expr.stringValue);
        case Expr::Kind::NullLit: return JsonValue::null();
        case Expr::Kind::Ident:
            if (expr.name == "true") return JsonValue::makeBool(true);
            if (expr.name == "false") return JsonValue::makeBool(false);
            if (expr.name == "null") return JsonValue::null();
            return JsonValue::makeString(expr.name);
        case Expr::Kind::Unary: {
            if (!expr.lhs) {
                ok = false;
                return JsonValue::null();
            }
            bool innerOk = false;
            JsonValue inner = exprToJsonLiteral(*expr.lhs, innerOk);
            if (!innerOk) {
                ok = false;
                return JsonValue::null();
            }
            if (expr.unaryOp == UnaryOp::Plus && inner.isNumber()) return inner;
            if (expr.unaryOp == UnaryOp::Neg && inner.isNumber()) {
                if (inner.isInteger && inner.integerValue !=
                        std::numeric_limits<std::int64_t>::min()) {
                    return JsonValue::makeInt(-inner.integerValue);
                }
                return JsonValue::makeNumber(-inner.numberValue);
            }
            ok = false;
            return JsonValue::null();
        }
        case Expr::Kind::List: {
            std::vector<JsonValue> items;
            for (const ExprPtr& e : expr.elements) {
                if (!e) {
                    ok = false;
                    return JsonValue::null();
                }
                bool itemOk = false;
                JsonValue item = exprToJsonLiteral(*e, itemOk);
                if (!itemOk) {
                    ok = false;
                    return JsonValue::null();
                }
                items.push_back(std::move(item));
            }
            return JsonValue::makeArray(std::move(items));
        }
        default:
            ok = false;
            return JsonValue::null();
    }
}

std::string discoverSettingsFile(const std::string& startPath,
                                 const std::string& fileName) {
    std::string dir;
    if (startPath.empty() || startPath == "<input>") {
        dir = ".";
    } else {
        std::ifstream probe(startPath, std::ios::binary);
        if (probe.good()) {
            std::size_t slash = startPath.find_last_of("/\\");
            dir = slash == std::string::npos ? "." : startPath.substr(0, slash);
            if (dir.empty()) dir = "/";
        } else {
            // Treat a non-existing path with an extension as a file path
            // whose directory is searched.
            std::size_t slash = startPath.find_last_of("/\\");
            std::string leaf = slash == std::string::npos
                                   ? startPath
                                   : startPath.substr(slash + 1);
            if (!leaf.empty() && leaf.find('.') != std::string::npos) {
                dir = slash == std::string::npos ? "." : startPath.substr(0, slash);
                if (dir.empty()) dir = "/";
            } else {
                dir = startPath;
            }
        }
    }
    for (int depth = 0; depth < 64; ++depth) {
        std::string candidate = dir;
        if (candidate.empty()) candidate = ".";
        if (candidate.back() != '/') candidate += '/';
        candidate += fileName;
        std::ifstream in(candidate, std::ios::binary);
        if (in.good()) return candidate;
        if (dir == "/" || dir.empty() || dir == ".") break;
        std::size_t slash = dir.find_last_of('/');
        if (slash == std::string::npos) {
            dir = ".";
        } else if (slash == 0) {
            dir = "/";
        } else {
            dir = dir.substr(0, slash);
        }
    }
    return {};
}

} // namespace qwan::compiler::frontend
