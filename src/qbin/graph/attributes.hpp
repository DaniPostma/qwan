#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qbin {
namespace graph {

// A non-owning read-only byte view (C++17 replacement for std::span).
struct ByteSpan {
  const uint8_t* data = nullptr;
  size_t size = 0;

  const uint8_t* begin() const { return data; }
  const uint8_t* end() const { return data ? data + size : nullptr; }
  bool empty() const { return size == 0; }
  uint8_t operator[](size_t i) const { return data[i]; }

  ByteSpan subspan(size_t off) const {
    if (data == nullptr || off > size) return ByteSpan{};
    return ByteSpan{data + off, size - off};
  }

  ByteSpan subspan(size_t off, size_t len) const {
    if (data == nullptr || off > size || len > size - off) return ByteSpan{};
    return ByteSpan{data + off, len};
  }
};

inline ByteSpan byte_span(const void* p, size_t n) {
  return ByteSpan{static_cast<const uint8_t*>(p), n};
}

template <typename T>
inline ByteSpan byte_span_of(const std::vector<T>& v) {
  return ByteSpan{reinterpret_cast<const uint8_t*>(v.data()), v.size() * sizeof(T)};
}

// Tag values used by the packed attribute encoding.
enum class AttrType : uint8_t {
  I64 = 1,
  F64 = 2,
  String = 3,
  Bool = 4,
  IntList = 5,
  FloatList = 6,
  Bytes = 7
};

inline bool is_valid_attr_type(AttrType t) {
  const uint8_t v = static_cast<uint8_t>(t);
  return v >= 1 && v <= 7;
}

const char* attr_type_name(AttrType t);
bool attr_type_from_name(const std::string& name, AttrType& out);

// Typed attribute value. Only the member matching `type` is semantically
// meaningful; the constructors below keep the struct consistent.
struct AttributeValue {
  AttrType type = AttrType::I64;
  int64_t i64_value = 0;
  double f64_value = 0.0;
  std::string string_value;
  bool bool_value = false;
  std::vector<int64_t> int_list;
  std::vector<double> float_list;
  std::vector<uint8_t> bytes_value;

  AttributeValue() = default;

  static AttributeValue make_i64(int64_t v);
  static AttributeValue make_f64(double v);
  static AttributeValue make_string(std::string v);
  static AttributeValue make_bool(bool v);
  static AttributeValue make_int_list(std::vector<int64_t> v);
  static AttributeValue make_float_list(std::vector<double> v);
  static AttributeValue make_bytes(std::vector<uint8_t> v);

  bool operator==(const AttributeValue& other) const;
  bool operator!=(const AttributeValue& other) const { return !(*this == other); }
};

bool attribute_value_is_valid(const AttributeValue& value,
                              std::string* error = nullptr);

struct NamedAttribute {
  std::string name;
  AttributeValue value;
};

// Unsigned LEB128 / ZigZag signed varints as defined by qbin v2 section 8.
// Decoders reject overlong encodings, >10 bytes, and 64-bit overflow.
void append_uvarint(std::vector<uint8_t>& out, uint64_t value);
void append_ivarint(std::vector<uint8_t>& out, int64_t value);
bool read_uvarint(ByteSpan in, size_t& pos, uint64_t& out,
                  std::string* error = nullptr);
bool read_ivarint(ByteSpan in, size_t& pos, int64_t& out,
                  std::string* error = nullptr);

// Deterministic packed attribute encoding: tag byte followed by varint and/or
// explicit-length byte payloads. Scalars/float lists use little-endian IEEE
// 754 binary64 for f64.
void append_attr_value(std::vector<uint8_t>& out, const AttributeValue& value);
bool encode_attr_value(const AttributeValue& value, std::vector<uint8_t>& out,
                       std::string* error = nullptr);
bool decode_attr_value(ByteSpan in, size_t& pos, AttributeValue& out,
                       std::string* error = nullptr);
bool decode_attr_value_exact(ByteSpan in, AttributeValue& out,
                             std::string* error = nullptr);

}  // namespace graph
}  // namespace qbin
