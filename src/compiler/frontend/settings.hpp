// QWAN compiler frontend — tiny JSON reader, qwan.json settings store and
// schema-aware settings resolver. C++17 standard library only.
#pragma once

#include "ast.hpp"
#include "source.hpp"

#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <vector>

namespace qwan::compiler::frontend {

// ---- JSON values ----------------------------------------------------------

class JsonValue {
public:
    enum class Type { Null, Bool, Number, String, Array, Object };
    Type type = Type::Null;

    bool boolValue = false;
    double numberValue = 0.0;
    bool isInteger = false;
    std::int64_t integerValue = 0;
    std::string stringValue;
    std::vector<JsonValue> array;
    std::map<std::string, JsonValue> object;

    static JsonValue null() { return JsonValue(); }
    static JsonValue makeBool(bool v) {
        JsonValue x;
        x.type = Type::Bool;
        x.boolValue = v;
        return x;
    }
    static JsonValue makeInt(std::int64_t v) {
        JsonValue x;
        x.type = Type::Number;
        x.isInteger = true;
        x.integerValue = v;
        x.numberValue = static_cast<double>(v);
        return x;
    }
    static JsonValue makeNumber(double v) {
        JsonValue x;
        x.type = Type::Number;
        x.numberValue = v;
        return x;
    }
    static JsonValue makeString(std::string v) {
        JsonValue x;
        x.type = Type::String;
        x.stringValue = std::move(v);
        return x;
    }
    static JsonValue makeArray(std::vector<JsonValue> v = {}) {
        JsonValue x;
        x.type = Type::Array;
        x.array = std::move(v);
        return x;
    }
    static JsonValue makeObject(std::map<std::string, JsonValue> v = {}) {
        JsonValue x;
        x.type = Type::Object;
        x.object = std::move(v);
        return x;
    }

    bool isNull() const { return type == Type::Null; }
    bool isBool() const { return type == Type::Bool; }
    bool isNumber() const { return type == Type::Number; }
    bool isString() const { return type == Type::String; }
    bool isArray() const { return type == Type::Array; }
    bool isObject() const { return type == Type::Object; }

    const JsonValue* find(const std::string& key) const {
        if (type != Type::Object) return nullptr;
        auto it = object.find(key);
        return it == object.end() ? nullptr : &it->second;
    }
    JsonValue* find(const std::string& key) {
        if (type != Type::Object) return nullptr;
        auto it = object.find(key);
        return it == object.end() ? nullptr : &it->second;
    }

    std::string toJson(bool pretty = false, int indent = 0) const;
    std::string typeName() const;
};

struct JsonParseError {
    std::string message;
    std::size_t offset = 0;
    std::uint32_t line = 1;
    std::uint32_t column = 1;
    bool ok = true;
};

JsonValue parseJson(const std::string& text, JsonParseError& error);
bool parseJsonChecked(const std::string& text, JsonValue& out,
                      JsonParseError& error);

// ---- schema ---------------------------------------------------------------

struct SchemaKnob {
    std::string path;       // section.group.knob
    std::string section;
    std::string group;
    std::string leaf;
    std::string type;       // boolean, integer, number, string, array, object
    std::string description;
    bool hasDefault = false;
    JsonValue defaultValue;
    std::vector<JsonValue> enumValues;
    bool hasMinimum = false;
    double minimum = 0.0;
    bool hasMaximum = false;
    double maximum = 0.0;
    std::string itemType;
};

class SettingsSchema {
public:
    bool loadFromJson(const JsonValue& root, std::string& error);
    bool loadFromString(const std::string& text, std::string& error);
    bool loadFromFile(const std::string& path, std::string& error,
                      const std::function<bool(const std::string&, std::string&)>&
                          reader = {});
    bool loaded() const { return loaded_; }
    const std::string& version() const { return version_; }
    std::size_t knobCount() const { return knobs_.size(); }

    const SchemaKnob* findKnob(const std::string& path) const;
    const std::map<std::string, SchemaKnob>& knobs() const { return knobs_; }
    std::vector<const SchemaKnob*> knobsInSection(const std::string& section) const;

private:
    void walk(const JsonValue& node, const std::string& path,
              const std::string& section);

    bool loaded_ = false;
    std::string version_;
    std::map<std::string, SchemaKnob> knobs_;
};

class SettingsStore {
public:
    bool loadFromJson(const JsonValue& root, std::string& error);
    bool loadFromString(const std::string& text, std::string& error);
    bool loadFromFile(const std::string& path, std::string& error,
                      const std::function<bool(const std::string&, std::string&)>&
                          reader = {});
    bool loaded() const { return loaded_; }
    bool has(const std::string& path) const;
    const JsonValue* get(const std::string& path) const;
    const std::map<std::string, JsonValue>& values() const { return values_; }

private:
    void flatten(const JsonValue& node, const std::string& prefix);
    bool loaded_ = false;
    std::map<std::string, JsonValue> values_;
};

// ---- resolver -------------------------------------------------------------

class SettingsResolver {
public:
    SettingsResolver() = default;
    SettingsResolver(const SettingsSchema* schema, const SettingsStore* store)
        : schema_(schema), store_(store) {}

    void setSchema(const SettingsSchema* schema) { schema_ = schema; }
    void setStore(const SettingsStore* store) { store_ = store; }
    bool hasSchema() const { return schema_ != nullptr && schema_->loaded(); }
    bool hasStore() const { return store_ != nullptr && store_->loaded(); }

    static std::string sectionFor(ConfigBlockKind kind);
    std::string sectionForBlock(const ConfigBlock& block) const;

    // Resolve a key from a config block. `groups` are enclosing nested block
    // names (for example {"optimizer"} or {"moe"}).
    const SchemaKnob* resolveKey(ConfigBlockKind kind,
                                 const std::vector<std::string>& groups,
                                 const std::string& key) const;

    JsonValue effectiveValue(const SchemaKnob& knob) const;
    const JsonValue* storeOverride(const std::string& path) const;
    bool validateValue(const SchemaKnob& knob, const JsonValue& value,
                       std::string& error) const;

    std::vector<const SchemaKnob*> knobsForBlock(ConfigBlockKind kind) const;

private:
    const SchemaKnob* findByLeaf(const std::string& section,
                                 const std::vector<std::string>& groups,
                                 const std::string& leaf) const;

    const SettingsSchema* schema_ = nullptr;
    const SettingsStore* store_ = nullptr;
};

// JSON helper conversions used by semantic analysis and AST dumps.
JsonValue exprToJsonLiteral(const Expr& expr, bool& ok);
std::string jsonEscapeString(const std::string& s);

// Discovery helpers (walk upwards from `startPath` to filesystem root).
std::string discoverSettingsFile(const std::string& startPath,
                                 const std::string& fileName);

} // namespace qwan::compiler::frontend
