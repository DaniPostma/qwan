#pragma once

// Self-contained deterministic JSON value/parser/serializer for the QWAN
// reasoning cache subsystem. C++17 standard library only.
//
// Object member insertion order is preserved. Callers that need canonical
// ordering construct objects from sorted maps or insert in a fixed order.

#include <cstdint>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace qwan {
namespace reasoning {
namespace cache {

class Json {
 public:
    enum class Type { Null, Boolean, Number, String, Array, Object };
    using Array = std::vector<Json>;
    using Member = std::pair<std::string, Json>;
    using Object = std::vector<Member>;

    Json() = default;
    explicit Json(bool value) : type_(Type::Boolean), bool_(value) {}
    explicit Json(double value) : type_(Type::Number), num_kind_(NumberKind::Double), number_(value) {}
    explicit Json(const char* value)
        : type_(Type::String), string_(value == nullptr ? "" : value) {}
    explicit Json(std::string value)
        : type_(Type::String), string_(std::move(value)) {}

    static Json null() { return Json(); }
    static Json boolean(bool value) { return Json(value); }
    static Json number(double value) { return Json(value); }
    static Json integer(std::int64_t value);
    static Json uinteger(std::uint64_t value);
    static Json string(std::string value) { return Json(std::move(value)); }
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
    double as_number(double fallback = 0.0) const noexcept;
    std::int64_t as_int64(std::int64_t fallback = 0) const noexcept;
    std::uint64_t as_uint64(std::uint64_t fallback = 0) const noexcept;

    const std::string& as_string() const noexcept { return string_; }
    std::string& as_string() noexcept { return string_; }
    const Array& as_array() const noexcept { return array_; }
    Array& as_array() noexcept { return array_; }
    const Object& as_object() const noexcept { return object_; }
    Object& as_object() noexcept { return object_; }

    std::size_t size() const noexcept;
    bool empty() const noexcept;

    bool contains(const std::string& key) const noexcept;
    const Json* find(const std::string& key) const noexcept;
    Json* find(const std::string& key) noexcept;
    const Json& at(const std::string& key) const;
    Json& at(const std::string& key);
    const Json& get(const std::string& key) const noexcept;

    void set(const std::string& key, Json value);
    bool erase(const std::string& key);
    void push_back(Json value);
    void clear();

    std::string dump(int indent = -1) const;
    bool operator==(const Json& other) const;
    bool operator!=(const Json& other) const { return !(*this == other); }

 private:
    enum class NumberKind { Int, UInt, Double };
    void dump_to(std::string& out, int indent, int depth) const;

    Type type_ = Type::Null;
    bool bool_ = false;
    NumberKind num_kind_ = NumberKind::Double;
    std::int64_t int_ = 0;
    std::uint64_t uint_ = 0;
    double number_ = 0.0;
    std::string string_;
    Array array_;
    Object object_;
};

struct JsonParseOptions {
    std::size_t max_depth = 128;
    std::size_t max_input_bytes = 64ULL * 1024ULL * 1024ULL;
};

struct JsonParseError {
    std::size_t offset = 0;
    int line = 1;
    int column = 1;
    std::string message;
};

bool parse_json(const std::string& text, Json& out, JsonParseError* error = nullptr,
                const JsonParseOptions& options = JsonParseOptions());

std::string json_escape(std::string_view text);

}  // namespace cache
}  // namespace reasoning
}  // namespace qwan
