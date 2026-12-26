#pragma once

// Self-contained JSON value, strict parser, lenient repair parser, and
// deterministic serializer for the QWAN reasoning tool-use subsystem.
// C++17 standard library only.

#include <cstddef>
#include <cstdint>
#include <string>
#include <utility>
#include <vector>

namespace qwan {
namespace reasoning {
namespace tools {

class Json {
 public:
    enum class Type { Null, Boolean, Number, String, Array, Object };
    using Array = std::vector<Json>;
    using Member = std::pair<std::string, Json>;
    using Object = std::vector<Member>;

    Json() = default;
    explicit Json(bool value) : type_(Type::Boolean), bool_(value) {}
    explicit Json(double value) : type_(Type::Number), number_(value) {}
    explicit Json(int value) : type_(Type::Number), number_(static_cast<double>(value)) {}
    explicit Json(std::int64_t value)
        : type_(Type::Number), number_(static_cast<double>(value)) {}
    explicit Json(std::uint64_t value)
        : type_(Type::Number), number_(static_cast<double>(value)) {}
    explicit Json(const char* value)
        : type_(Type::String), string_(value == nullptr ? "" : value) {}
    explicit Json(std::string value)
        : type_(Type::String), string_(std::move(value)) {}

    static Json null() { return Json(); }
    static Json boolean(bool v) { return Json(v); }
    static Json number(double v) { return Json(v); }
    static Json integer(std::int64_t v) { return Json(v); }
    static Json string(std::string v) { return Json(std::move(v)); }
    static Json array() {
        Json j;
        j.type_ = Type::Array;
        return j;
    }
    static Json object() {
        Json j;
        j.type_ = Type::Object;
        return j;
    }

    Type type() const noexcept { return type_; }
    bool is_null() const noexcept { return type_ == Type::Null; }
    bool is_bool() const noexcept { return type_ == Type::Boolean; }
    bool is_number() const noexcept { return type_ == Type::Number; }
    bool is_string() const noexcept { return type_ == Type::String; }
    bool is_array() const noexcept { return type_ == Type::Array; }
    bool is_object() const noexcept { return type_ == Type::Object; }

    bool as_bool(bool fallback = false) const noexcept {
        return type_ == Type::Boolean ? bool_ : fallback;
    }
    double as_number(double fallback = 0.0) const noexcept {
        return type_ == Type::Number ? number_ : fallback;
    }
    const std::string& as_string() const noexcept { return string_; }
    std::string& as_string() noexcept { return string_; }
    const Array& as_array() const noexcept { return array_; }
    Array& as_array() noexcept { return array_; }
    const Object& as_object() const noexcept { return object_; }
    Object& as_object() noexcept { return object_; }

    std::size_t size() const noexcept {
        if (type_ == Type::Array) return array_.size();
        if (type_ == Type::Object) return object_.size();
        if (type_ == Type::String) return string_.size();
        return 0;
    }
    bool empty() const noexcept {
        if (type_ == Type::Null) return true;
        if (type_ == Type::String) return string_.empty();
        if (type_ == Type::Array) return array_.empty();
        if (type_ == Type::Object) return object_.empty();
        return false;
    }

    bool contains(const std::string& key) const noexcept;
    const Json* find(const std::string& key) const noexcept;
    Json* find(const std::string& key) noexcept;
    const Json& at(const std::string& key) const;
    Json& at(const std::string& key);
    // Returns the existing member or a null placeholder when absent.
    const Json& get(const std::string& key) const noexcept;
    // Inserts or replaces an object member while preserving first-insertion
    // order of existing keys.
    void set(const std::string& key, Json value);
    bool erase(const std::string& key);
    void push_back(Json value);
    void clear();

    // Deterministic serialization. indent < 0 emits compact JSON; indent >= 0
    // emits pretty JSON with that many spaces per nesting level.
    std::string dump(int indent = -1) const;

    bool operator==(const Json& other) const;
    bool operator!=(const Json& other) const { return !(*this == other); }

 private:
    void dump_to(std::string& out, int indent, int depth) const;

    Type type_ = Type::Null;
    bool bool_ = false;
    double number_ = 0.0;
    std::string string_;
    Array array_;
    Object object_;
};

struct JsonParseError {
    std::size_t offset = 0;
    int line = 1;
    int column = 1;
    std::string message;
    std::string to_string() const;
};

struct JsonParseOptions {
    bool allow_comments = false;
    bool allow_trailing_commas = false;
    bool allow_single_quotes = false;
    bool allow_unquoted_keys = false;
    bool allow_python_literals = false;
    std::size_t max_depth = 128;
};

JsonParseOptions lenient_json_options();
JsonParseOptions strict_json_options();

// Parse exactly one JSON value (surrounding whitespace allowed). On failure
// `out` is reset to null and `error` describes the first syntax error.
bool parse_json(const std::string& text, Json& out, JsonParseError& error,
                const JsonParseOptions& options = strict_json_options());
bool parse_json(const std::string& text, Json& out, std::string* error = nullptr,
                const JsonParseOptions& options = strict_json_options());

// Best-effort textual repair for model-emitted JSON: converts smart quotes,
// removes // and /* */ comments, drops trailing commas, and quotes simple
// unquoted object keys. Balance/truncation repair is done by call_codec
// because only it knows the surrounding tool-call envelope.
std::string repair_json_text(const std::string& text);

}  // namespace tools
}  // namespace reasoning
}  // namespace qwan
