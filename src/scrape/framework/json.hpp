#pragma once

// Minimal deterministic JSON value, parser, and serializer used by the
// crawler framework for configuration, checkpoints, adapter state, and
// observability snapshots. Kept in-tree so the framework has no third-party
// dependencies.

#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <type_traits>
#include <utility>
#include <vector>

namespace qwan::scrape::json {

class Value {
 public:
  enum class Type { Null, Bool, Int, Double, String, Array, Object };
  using Array = std::vector<Value>;
  using Object = std::map<std::string, Value>;

  Value() = default;
  Value(std::nullptr_t) : type_(Type::Null) {}
  Value(bool b) : type_(Type::Bool), bool_(b) {}
  template <typename T,
            typename std::enable_if<std::is_integral<T>::value &&
                                        !std::is_same<T, bool>::value,
                                    int>::type = 0>
  Value(T v) : type_(Type::Int), int_(static_cast<std::int64_t>(v)) {}
  Value(double v) : type_(Type::Double), double_(v) {}
  Value(const char* s) : type_(Type::String), string_(s ? s : "") {}
  Value(std::string s) : type_(Type::String), string_(std::move(s)) {}

  static Value array() {
    Value v;
    v.type_ = Type::Array;
    return v;
  }
  static Value array(Array items) {
    Value v;
    v.type_ = Type::Array;
    v.array_ = std::move(items);
    return v;
  }
  static Value object() {
    Value v;
    v.type_ = Type::Object;
    return v;
  }
  static Value object(Object members) {
    Value v;
    v.type_ = Type::Object;
    v.object_ = std::move(members);
    return v;
  }

  Type type() const { return type_; }
  bool is_null() const { return type_ == Type::Null; }
  bool is_bool() const { return type_ == Type::Bool; }
  bool is_int() const { return type_ == Type::Int; }
  bool is_double() const { return type_ == Type::Double; }
  bool is_number() const { return type_ == Type::Int || type_ == Type::Double; }
  bool is_string() const { return type_ == Type::String; }
  bool is_array() const { return type_ == Type::Array; }
  bool is_object() const { return type_ == Type::Object; }

  bool as_bool(bool def = false) const {
    if (type_ == Type::Bool) return bool_;
    if (type_ == Type::Int) return int_ != 0;
    return def;
  }
  std::int64_t as_int(std::int64_t def = 0) const {
    if (type_ == Type::Int) return int_;
    if (type_ == Type::Double) return static_cast<std::int64_t>(double_);
    if (type_ == Type::Bool) return bool_ ? 1 : 0;
    return def;
  }
  double as_double(double def = 0.0) const {
    if (type_ == Type::Double) return double_;
    if (type_ == Type::Int) return static_cast<double>(int_);
    return def;
  }
  const std::string& as_string() const {
    static const std::string empty;
    return type_ == Type::String ? string_ : empty;
  }
  std::string string_or(const std::string& def) const {
    return type_ == Type::String ? string_ : def;
  }

  Array& items() { return array_; }
  const Array& items() const { return array_; }
  Object& members() { return object_; }
  const Object& members() const { return object_; }

  Value* find(const std::string& key) {
    if (type_ != Type::Object) return nullptr;
    auto it = object_.find(key);
    return it == object_.end() ? nullptr : &it->second;
  }
  const Value* find(const std::string& key) const {
    if (type_ != Type::Object) return nullptr;
    auto it = object_.find(key);
    return it == object_.end() ? nullptr : &it->second;
  }
  bool contains(const std::string& key) const { return find(key) != nullptr; }

  Value& operator[](const std::string& key) {
    if (type_ != Type::Object) {
      type_ = Type::Object;
      object_.clear();
    }
    return object_[key];
  }
  const Value& operator[](const std::string& key) const {
    static const Value null_value;
    const Value* found = find(key);
    return found ? *found : null_value;
  }

  void push(Value v) {
    if (type_ != Type::Array) {
      type_ = Type::Array;
      array_.clear();
    }
    array_.push_back(std::move(v));
  }
  bool erase(const std::string& key) {
    if (type_ != Type::Object) return false;
    return object_.erase(key) > 0;
  }
  std::size_t size() const {
    if (type_ == Type::Array) return array_.size();
    if (type_ == Type::Object) return object_.size();
    return 0;
  }

 private:
  Type type_ = Type::Null;
  bool bool_ = false;
  std::int64_t int_ = 0;
  double double_ = 0.0;
  std::string string_;
  Array array_;
  Object object_;
};

// Compact when indent <= 0, pretty-printed with two-space indentation otherwise.
std::string dump(const Value& value, int indent = 0);
bool parse(const std::string& text, Value* out, std::string* error = nullptr);

}  // namespace qwan::scrape::json
