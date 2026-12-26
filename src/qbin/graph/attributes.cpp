#include "attributes.hpp"

#include <cstring>
#include <limits>
#include <utility>

namespace qbin {
namespace graph {

namespace {

bool fail(std::string* error, const char* message) {
  if (error != nullptr) *error = message;
  return false;
}

uint64_t double_to_bits(double v) {
  uint64_t bits = 0;
  static_assert(sizeof(bits) == sizeof(v), "binary64 size");
  std::memcpy(&bits, &v, sizeof(bits));
  return bits;
}

double bits_to_double(uint64_t bits) {
  double v = 0.0;
  std::memcpy(&v, &bits, sizeof(v));
  return v;
}

void append_u64_le(std::vector<uint8_t>& out, uint64_t v) {
  for (unsigned i = 0; i < 8; ++i) {
    out.push_back(static_cast<uint8_t>((v >> (8u * i)) & 0xFFu));
  }
}

bool read_u64_le(ByteSpan in, size_t& pos, uint64_t& out) {
  if (pos > in.size || in.size - pos < 8) return false;
  uint64_t v = 0;
  for (unsigned i = 0; i < 8; ++i) {
    v |= static_cast<uint64_t>(in.data[pos + i]) << (8u * i);
  }
  pos += 8;
  out = v;
  return true;
}

}  // namespace

const char* attr_type_name(AttrType t) {
  switch (t) {
    case AttrType::I64: return "i64";
    case AttrType::F64: return "f64";
    case AttrType::String: return "string";
    case AttrType::Bool: return "bool";
    case AttrType::IntList: return "int-list";
    case AttrType::FloatList: return "float-list";
    case AttrType::Bytes: return "bytes";
  }
  return "invalid";
}

bool attr_type_from_name(const std::string& name, AttrType& out) {
  if (name == "i64") { out = AttrType::I64; return true; }
  if (name == "f64") { out = AttrType::F64; return true; }
  if (name == "string") { out = AttrType::String; return true; }
  if (name == "bool") { out = AttrType::Bool; return true; }
  if (name == "int-list") { out = AttrType::IntList; return true; }
  if (name == "float-list") { out = AttrType::FloatList; return true; }
  if (name == "bytes") { out = AttrType::Bytes; return true; }
  return false;
}

AttributeValue AttributeValue::make_i64(int64_t v) {
  AttributeValue a;
  a.type = AttrType::I64;
  a.i64_value = v;
  return a;
}

AttributeValue AttributeValue::make_f64(double v) {
  AttributeValue a;
  a.type = AttrType::F64;
  a.f64_value = v;
  return a;
}

AttributeValue AttributeValue::make_string(std::string v) {
  AttributeValue a;
  a.type = AttrType::String;
  a.string_value = std::move(v);
  return a;
}

AttributeValue AttributeValue::make_bool(bool v) {
  AttributeValue a;
  a.type = AttrType::Bool;
  a.bool_value = v;
  return a;
}

AttributeValue AttributeValue::make_int_list(std::vector<int64_t> v) {
  AttributeValue a;
  a.type = AttrType::IntList;
  a.int_list = std::move(v);
  return a;
}

AttributeValue AttributeValue::make_float_list(std::vector<double> v) {
  AttributeValue a;
  a.type = AttrType::FloatList;
  a.float_list = std::move(v);
  return a;
}

AttributeValue AttributeValue::make_bytes(std::vector<uint8_t> v) {
  AttributeValue a;
  a.type = AttrType::Bytes;
  a.bytes_value = std::move(v);
  return a;
}

bool AttributeValue::operator==(const AttributeValue& other) const {
  if (type != other.type) return false;
  switch (type) {
    case AttrType::I64: return i64_value == other.i64_value;
    case AttrType::F64:
      return double_to_bits(f64_value) == double_to_bits(other.f64_value);
    case AttrType::String: return string_value == other.string_value;
    case AttrType::Bool: return bool_value == other.bool_value;
    case AttrType::IntList: return int_list == other.int_list;
    case AttrType::FloatList: {
      if (float_list.size() != other.float_list.size()) return false;
      for (size_t i = 0; i < float_list.size(); ++i) {
        if (double_to_bits(float_list[i]) !=
            double_to_bits(other.float_list[i])) {
          return false;
        }
      }
      return true;
    }
    case AttrType::Bytes: return bytes_value == other.bytes_value;
  }
  return false;
}

bool attribute_value_is_valid(const AttributeValue& value,
                              std::string* error) {
  if (!is_valid_attr_type(value.type)) {
    return fail(error, "invalid attribute type tag");
  }
  return true;
}

void append_uvarint(std::vector<uint8_t>& out, uint64_t value) {
  do {
    uint8_t byte = static_cast<uint8_t>(value & 0x7Fu);
    value >>= 7;
    if (value != 0) byte |= 0x80u;
    out.push_back(byte);
  } while (value != 0);
}

void append_ivarint(std::vector<uint8_t>& out, int64_t value) {
  const uint64_t u = static_cast<uint64_t>(value);
  const uint64_t sign_mask = (value < 0) ? ~uint64_t{0} : uint64_t{0};
  const uint64_t zz = (u << 1) ^ sign_mask;
  append_uvarint(out, zz);
}

bool read_uvarint(ByteSpan in, size_t& pos, uint64_t& out,
                  std::string* error) {
  if (in.data == nullptr || pos > in.size) {
    return fail(error, "varint cursor out of bounds");
  }
  uint64_t result = 0;
  for (unsigned i = 0; i < 10; ++i) {
    if (pos >= in.size) return fail(error, "truncated varint");
    const uint8_t b = in.data[pos++];
    if (i == 9 && (b & 0xFEu) != 0) {
      return fail(error, "varint overflow or too long");
    }
    const uint64_t payload = static_cast<uint64_t>(b & 0x7Fu);
    result |= payload << (7u * i);
    if ((b & 0x80u) == 0) {
      if (i > 0 && b == 0) {
        return fail(error, "overlong varint encoding");
      }
      out = result;
      return true;
    }
  }
  return fail(error, "varint longer than 10 bytes");
}

bool read_ivarint(ByteSpan in, size_t& pos, int64_t& out,
                  std::string* error) {
  uint64_t zz = 0;
  if (!read_uvarint(in, pos, zz, error)) return false;
  const uint64_t mask = uint64_t{0} - (zz & 1u);
  const uint64_t value = (zz >> 1) ^ mask;
  out = static_cast<int64_t>(value);
  return true;
}

void append_attr_value(std::vector<uint8_t>& out, const AttributeValue& value) {
  out.push_back(static_cast<uint8_t>(value.type));
  switch (value.type) {
    case AttrType::I64:
      append_ivarint(out, value.i64_value);
      return;
    case AttrType::F64:
      append_u64_le(out, double_to_bits(value.f64_value));
      return;
    case AttrType::String:
      append_uvarint(out, static_cast<uint64_t>(value.string_value.size()));
      out.insert(out.end(), value.string_value.begin(),
                 value.string_value.end());
      return;
    case AttrType::Bool:
      append_uvarint(out, value.bool_value ? 1u : 0u);
      return;
    case AttrType::IntList:
      append_uvarint(out, static_cast<uint64_t>(value.int_list.size()));
      for (int64_t v : value.int_list) append_ivarint(out, v);
      return;
    case AttrType::FloatList:
      append_uvarint(out, static_cast<uint64_t>(value.float_list.size()));
      for (double v : value.float_list) append_u64_le(out, double_to_bits(v));
      return;
    case AttrType::Bytes:
      append_uvarint(out, static_cast<uint64_t>(value.bytes_value.size()));
      out.insert(out.end(), value.bytes_value.begin(), value.bytes_value.end());
      return;
  }
}

bool encode_attr_value(const AttributeValue& value, std::vector<uint8_t>& out,
                       std::string* error) {
  if (!attribute_value_is_valid(value, error)) return false;
  out.clear();
  append_attr_value(out, value);
  return true;
}

bool decode_attr_value(ByteSpan in, size_t& pos, AttributeValue& out,
                       std::string* error) {
  if (in.data == nullptr || pos >= in.size) {
    return fail(error, "truncated attribute value tag");
  }
  const uint8_t tag = in.data[pos++];
  if (tag < 1 || tag > 7) {
    return fail(error, "invalid attribute value tag");
  }
  out = AttributeValue();
  out.type = static_cast<AttrType>(tag);

  switch (out.type) {
    case AttrType::I64: {
      if (!read_ivarint(in, pos, out.i64_value, error)) return false;
      return true;
    }
    case AttrType::F64: {
      uint64_t bits = 0;
      if (!read_u64_le(in, pos, bits)) {
        return fail(error, "truncated f64 attribute value");
      }
      out.f64_value = bits_to_double(bits);
      return true;
    }
    case AttrType::String: {
      uint64_t len = 0;
      if (!read_uvarint(in, pos, len, error)) return false;
      if (len > static_cast<uint64_t>(in.size - pos)) {
        return fail(error, "string attribute length exceeds input");
      }
      out.string_value.assign(
          reinterpret_cast<const char*>(in.data + pos),
          static_cast<size_t>(len));
      pos += static_cast<size_t>(len);
      return true;
    }
    case AttrType::Bool: {
      uint64_t v = 0;
      if (!read_uvarint(in, pos, v, error)) return false;
      if (v > 1) return fail(error, "invalid bool attribute value");
      out.bool_value = (v != 0);
      return true;
    }
    case AttrType::IntList: {
      uint64_t count = 0;
      if (!read_uvarint(in, pos, count, error)) return false;
      if (count > static_cast<uint64_t>(in.size - pos)) {
        return fail(error, "int-list attribute count exceeds input");
      }
      out.int_list.resize(static_cast<size_t>(count));
      for (size_t i = 0; i < out.int_list.size(); ++i) {
        if (!read_ivarint(in, pos, out.int_list[i], error)) return false;
      }
      return true;
    }
    case AttrType::FloatList: {
      uint64_t count = 0;
      if (!read_uvarint(in, pos, count, error)) return false;
      if (count > static_cast<uint64_t>((in.size - pos) / 8)) {
        return fail(error, "float-list attribute count exceeds input");
      }
      out.float_list.resize(static_cast<size_t>(count));
      for (size_t i = 0; i < out.float_list.size(); ++i) {
        uint64_t bits = 0;
        if (!read_u64_le(in, pos, bits)) {
          return fail(error, "truncated float-list attribute value");
        }
        out.float_list[i] = bits_to_double(bits);
      }
      return true;
    }
    case AttrType::Bytes: {
      uint64_t len = 0;
      if (!read_uvarint(in, pos, len, error)) return false;
      if (len > static_cast<uint64_t>(in.size - pos)) {
        return fail(error, "bytes attribute length exceeds input");
      }
      const size_t n = static_cast<size_t>(len);
      out.bytes_value.assign(in.data + pos, in.data + pos + n);
      pos += n;
      return true;
    }
  }
  return fail(error, "unreachable attribute type");
}

bool decode_attr_value_exact(ByteSpan in, AttributeValue& out,
                             std::string* error) {
  size_t pos = 0;
  if (!decode_attr_value(in, pos, out, error)) return false;
  if (pos != in.size) {
    return fail(error, "trailing bytes after attribute value");
  }
  return true;
}

}  // namespace graph
}  // namespace qbin
