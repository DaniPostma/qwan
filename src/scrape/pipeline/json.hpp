#pragma once

#include <cstdint>
#include <map>
#include <string>
#include <string_view>
#include <vector>

namespace qwan::pipeline {

// Small dependency-free JSON DOM used for scraped documents, pipeline settings,
// manifests, checkpoints and inspection reports. Objects are std::map-backed so
// serialization is deterministic (lexicographic key order).
class JsonValue {
public:
    enum class Type : uint8_t {
        Null = 0,
        Bool = 1,
        Int = 2,
        Double = 3,
        String = 4,
        Array = 5,
        Object = 6,
    };

    JsonValue() = default;
    explicit JsonValue(bool v) : type_(Type::Bool), bool_(v) {}
    explicit JsonValue(int64_t v) : type_(Type::Int), int_(v) {}
    explicit JsonValue(double v) : type_(Type::Double), double_(v) {}
    explicit JsonValue(const std::string& v) : type_(Type::String), string_(v) {}
    explicit JsonValue(std::string&& v) : type_(Type::String), string_(std::move(v)) {}
    explicit JsonValue(const char* v) : type_(Type::String), string_(v ? v : "") {}

    static JsonValue null() { return JsonValue(); }
    static JsonValue object() {
        JsonValue v;
        v.type_ = Type::Object;
        return v;
    }
    static JsonValue array() {
        JsonValue v;
        v.type_ = Type::Array;
        return v;
    }
    static JsonValue integer(int64_t x) { return JsonValue(x); }
    static JsonValue unsigned_int(uint64_t x) {
        if (x <= 0x7FFFFFFFFFFFFFFFULL) return JsonValue(static_cast<int64_t>(x));
        return JsonValue(std::to_string(x));
    }
    static JsonValue number(double x) { return JsonValue(x); }
    static JsonValue string(const std::string& x) { return JsonValue(x); }
    static JsonValue string(std::string&& x) { return JsonValue(std::move(x)); }
    static JsonValue boolean(bool x) { return JsonValue(x); }

    Type type() const { return type_; }
    bool is_null() const { return type_ == Type::Null; }
    bool is_bool() const { return type_ == Type::Bool; }
    bool is_int() const { return type_ == Type::Int; }
    bool is_double() const { return type_ == Type::Double; }
    bool is_number() const { return type_ == Type::Int || type_ == Type::Double; }
    bool is_string() const { return type_ == Type::String; }
    bool is_array() const { return type_ == Type::Array; }
    bool is_object() const { return type_ == Type::Object; }

    bool as_bool(bool fallback = false) const {
        return type_ == Type::Bool ? bool_ : fallback;
    }
    int64_t as_int(int64_t fallback = 0) const {
        if (type_ == Type::Int) return int_;
        if (type_ == Type::Double) return static_cast<int64_t>(double_);
        if (type_ == Type::String) {
            try {
                size_t used = 0;
                int64_t v = std::stoll(string_, &used);
                if (used == string_.size()) return v;
            } catch (...) {
            }
        }
        return fallback;
    }
    uint64_t as_uint(uint64_t fallback = 0) const {
        if (type_ == Type::Int) return int_ >= 0 ? static_cast<uint64_t>(int_) : fallback;
        if (type_ == Type::Double) return double_ >= 0 ? static_cast<uint64_t>(double_) : fallback;
        if (type_ == Type::String) {
            try {
                size_t used = 0;
                uint64_t v = std::stoull(string_, &used);
                if (used == string_.size()) return v;
            } catch (...) {
            }
        }
        return fallback;
    }
    double as_double(double fallback = 0.0) const {
        if (type_ == Type::Double) return double_;
        if (type_ == Type::Int) return static_cast<double>(int_);
        if (type_ == Type::String) {
            try {
                size_t used = 0;
                double v = std::stod(string_, &used);
                if (used == string_.size()) return v;
            } catch (...) {
            }
        }
        return fallback;
    }
    const std::string& as_string() const { return string_; }
    std::string as_string_or(const std::string& fallback = "") const {
        return type_ == Type::String ? string_ : fallback;
    }

    const std::vector<JsonValue>& items() const { return array_; }
    std::vector<JsonValue>& items() { return array_; }
    const std::map<std::string, JsonValue>& members() const { return object_; }
    std::map<std::string, JsonValue>& members() { return object_; }

    size_t size() const {
        if (type_ == Type::Array) return array_.size();
        if (type_ == Type::Object) return object_.size();
        return 0;
    }
    bool empty() const { return size() == 0; }

    void push(JsonValue v) {
        if (type_ == Type::Null) type_ = Type::Array;
        if (type_ == Type::Array) array_.push_back(std::move(v));
    }
    void set(const std::string& key, JsonValue v) {
        if (type_ == Type::Null) type_ = Type::Object;
        if (type_ == Type::Object) object_[key] = std::move(v);
    }
    JsonValue& operator[](const std::string& key) {
        if (type_ == Type::Null) type_ = Type::Object;
        return object_[key];
    }
    const JsonValue* find(const std::string& key) const {
        if (type_ != Type::Object) return nullptr;
        auto it = object_.find(key);
        return it == object_.end() ? nullptr : &it->second;
    }
    JsonValue* find(const std::string& key) {
        if (type_ != Type::Object) return nullptr;
        auto it = object_.find(key);
        return it == object_.end() ? nullptr : &it->second;
    }
    std::string get_string(const std::string& key, const std::string& fallback = "") const {
        const JsonValue* v = find(key);
        return v ? v->as_string_or(fallback) : fallback;
    }
    int64_t get_int(const std::string& key, int64_t fallback = 0) const {
        const JsonValue* v = find(key);
        return v ? v->as_int(fallback) : fallback;
    }
    uint64_t get_uint(const std::string& key, uint64_t fallback = 0) const {
        const JsonValue* v = find(key);
        return v ? v->as_uint(fallback) : fallback;
    }
    double get_double(const std::string& key, double fallback = 0.0) const {
        const JsonValue* v = find(key);
        return v ? v->as_double(fallback) : fallback;
    }
    bool get_bool(const std::string& key, bool fallback = false) const {
        const JsonValue* v = find(key);
        return v ? v->as_bool(fallback) : fallback;
    }
    const JsonValue* get_array(const std::string& key) const {
        const JsonValue* v = find(key);
        return (v && v->is_array()) ? v : nullptr;
    }
    const JsonValue* get_object(const std::string& key) const {
        const JsonValue* v = find(key);
        return (v && v->is_object()) ? v : nullptr;
    }

    std::string dump(int indent = 2) const;

    static bool parse(std::string_view text, JsonValue* out, std::string* error = nullptr,
                      size_t* error_offset = nullptr);

private:
    Type type_ = Type::Null;
    bool bool_ = false;
    int64_t int_ = 0;
    double double_ = 0.0;
    std::string string_;
    std::vector<JsonValue> array_;
    std::map<std::string, JsonValue> object_;
};

}  // namespace qwan::pipeline
