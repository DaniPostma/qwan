#include "graph_v3.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <map>
#include <queue>
#include <set>
#include <unordered_map>
#include <unordered_set>
#include <utility>

namespace qbin {
namespace graph {
namespace v3 {

namespace {

bool fail(std::string* error, const std::string& message) {
  if (error != nullptr) *error = message;
  return false;
}

bool string_less_unsigned(const std::string& a, const std::string& b) {
  const size_t n = std::min(a.size(), b.size());
  for (size_t i = 0; i < n; ++i) {
    const unsigned char ca = static_cast<unsigned char>(a[i]);
    const unsigned char cb = static_cast<unsigned char>(b[i]);
    if (ca != cb) return ca < cb;
  }
  return a.size() < b.size();
}

uint64_t align8(uint64_t v) {
  return (v + 7u) & ~uint64_t{7};
}

void write_u16_le(uint8_t* p, uint16_t v) {
  p[0] = static_cast<uint8_t>(v & 0xFFu);
  p[1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
}

void write_u32_le(uint8_t* p, uint32_t v) {
  for (unsigned i = 0; i < 4; ++i) {
    p[i] = static_cast<uint8_t>((v >> (8u * i)) & 0xFFu);
  }
}

void write_u64_le(uint8_t* p, uint64_t v) {
  for (unsigned i = 0; i < 8; ++i) {
    p[i] = static_cast<uint8_t>((v >> (8u * i)) & 0xFFu);
  }
}

uint16_t read_u16_le(const uint8_t* p) {
  return static_cast<uint16_t>(p[0]) |
         static_cast<uint16_t>(static_cast<uint16_t>(p[1]) << 8);
}

uint32_t read_u32_le(const uint8_t* p) {
  uint32_t v = 0;
  for (unsigned i = 0; i < 4; ++i) {
    v |= static_cast<uint32_t>(p[i]) << (8u * i);
  }
  return v;
}

uint64_t read_u64_le(const uint8_t* p) {
  uint64_t v = 0;
  for (unsigned i = 0; i < 8; ++i) {
    v |= static_cast<uint64_t>(p[i]) << (8u * i);
  }
  return v;
}

void append_u16_le(std::vector<uint8_t>& out, uint16_t v) {
  out.push_back(static_cast<uint8_t>(v & 0xFFu));
  out.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
}

void append_u32_le(std::vector<uint8_t>& out, uint32_t v) {
  for (unsigned i = 0; i < 4; ++i) {
    out.push_back(static_cast<uint8_t>((v >> (8u * i)) & 0xFFu));
  }
}

void append_u64_le(std::vector<uint8_t>& out, uint64_t v) {
  for (unsigned i = 0; i < 8; ++i) {
    out.push_back(static_cast<uint8_t>((v >> (8u * i)) & 0xFFu));
  }
}

void pad_to_align8(std::vector<uint8_t>& out) {
  while ((out.size() & 7u) != 0) out.push_back(0);
}

uint64_t double_to_bits(double v) {
  uint64_t bits = 0;
  std::memcpy(&bits, &v, sizeof(bits));
  return bits;
}

double bits_to_double(uint64_t bits) {
  double v = 0.0;
  std::memcpy(&v, &bits, sizeof(v));
  return v;
}

bool bytes_all_zero(const uint8_t* data, size_t size) {
  for (size_t i = 0; i < size; ++i) {
    if (data[i] != 0) return false;
  }
  return true;
}

uint32_t crc_update(uint32_t poly, uint32_t crc, const uint8_t* data,
                    size_t size) {
  for (size_t i = 0; i < size; ++i) {
    crc ^= static_cast<uint32_t>(data[i]);
    for (unsigned b = 0; b < 8; ++b) {
      const uint32_t mask = (crc & 1u) ? poly : 0u;
      crc = (crc >> 1) ^ mask;
    }
  }
  return crc;
}

bool lookup_string(const StringTable& table, const std::string& value,
                   uint32_t& out, std::string* error) {
  if (!table.contains(0)) {
    return fail(error, "string table has no empty string at ID 0");
  }
  const uint32_t id = table.find(value);
  if (id == 0xFFFFFFFFu) {
    return fail(error, "string table is missing referenced string '" + value +
                           "'");
  }
  out = id;
  return true;
}

bool decode_string_id(const StringTable& table, uint32_t id,
                      const std::string& what, std::string& out,
                      std::string* error) {
  const std::string* s = table.get(id);
  if (s == nullptr) {
    return fail(error, what + " references invalid string id " +
                           std::to_string(id));
  }
  out = *s;
  return true;
}

bool encode_attr_type(AttrType type, uint8_t& out) {
  switch (type) {
    case AttrType::I64: out = kAttrValueI64; return true;
    case AttrType::F64: out = kAttrValueF64; return true;
    case AttrType::Bool: out = kAttrValueBool; return true;
    case AttrType::String: out = kAttrValueString; return true;
    case AttrType::IntList: out = kAttrValueI64Array; return true;
    case AttrType::FloatList: out = kAttrValueF64Array; return true;
    case AttrType::Bytes:
      return false;
  }
  return false;
}

bool decode_attr_type(uint8_t code, AttrType& out) {
  switch (code) {
    case kAttrValueU64:
    case kAttrValueI64:
    case kAttrValueTensor:
      out = AttrType::I64;
      return true;
    case kAttrValueF64:
      out = AttrType::F64;
      return true;
    case kAttrValueBool:
      out = AttrType::Bool;
      return true;
    case kAttrValueString:
      out = AttrType::String;
      return true;
    case kAttrValueU64Array:
    case kAttrValueI64Array:
    case kAttrValueU32Array:
      out = AttrType::IntList;
      return true;
    case kAttrValueF64Array:
      out = AttrType::FloatList;
      return true;
    default:
      return false;
  }
}

bool attr_type_is_array(AttrType t) {
  return t == AttrType::IntList || t == AttrType::FloatList;
}

bool append_attr_value_for_graph(const NamedAttribute& attr,
                                 const StringTable& strings,
                                 std::vector<uint8_t>& attr_data,
                                 GraphAttrRec& rec, uint32_t& next_attr_index,
                                 std::string* error) {
  if (!attribute_value_is_valid(attr.value, error)) return false;
  if (attr.name.empty()) {
    return fail(error, "attribute name is empty");
  }
  uint32_t key_str = 0;
  if (!lookup_string(strings, attr.name, key_str, error)) return false;
  rec.key_str = key_str;
  if (!encode_attr_type(attr.value.type, rec.value_type)) {
    return fail(error, "attribute '" + attr.name +
                           "' uses a type not representable in GraphAttrRec");
  }
  rec.a = 0;
  rec.b = 0;
  switch (attr.value.type) {
    case AttrType::I64:
      rec.a = static_cast<uint64_t>(attr.value.i64_value);
      break;
    case AttrType::F64:
      rec.a = double_to_bits(attr.value.f64_value);
      break;
    case AttrType::Bool:
      rec.a = attr.value.bool_value ? 1u : 0u;
      break;
    case AttrType::String: {
      uint32_t sid = 0;
      if (!lookup_string(strings, attr.value.string_value, sid, error)) {
        return false;
      }
      rec.a = sid;
      break;
    }
    case AttrType::IntList: {
      if (attr.value.int_list.empty()) {
        return fail(error, "empty IntList attribute '" + attr.name +
                               "' is invalid in GraphAttrRec");
      }
      pad_to_align8(attr_data);
      if (attr_data.size() > std::numeric_limits<uint32_t>::max()) {
        return fail(error, "GraphAttrData exceeds 32-bit offset space");
      }
      rec.a = static_cast<uint64_t>(attr_data.size());
      rec.b = static_cast<uint64_t>(attr.value.int_list.size());
      for (int64_t v : attr.value.int_list) append_u64_le(attr_data, static_cast<uint64_t>(v));
      break;
    }
    case AttrType::FloatList: {
      if (attr.value.float_list.empty()) {
        return fail(error, "empty FloatList attribute '" + attr.name +
                               "' is invalid in GraphAttrRec");
      }
      pad_to_align8(attr_data);
      if (attr_data.size() > std::numeric_limits<uint32_t>::max()) {
        return fail(error, "GraphAttrData exceeds 32-bit offset space");
      }
      rec.a = static_cast<uint64_t>(attr_data.size());
      rec.b = static_cast<uint64_t>(attr.value.float_list.size());
      for (double v : attr.value.float_list) {
        append_u64_le(attr_data, double_to_bits(v));
      }
      break;
    }
    case AttrType::Bytes:
      return fail(error, "Bytes attributes are not representable in GraphAttrRec");
  }
  ++next_attr_index;
  return true;
}

bool decode_attr_value_from_graph(const GraphAttrRec& rec,
                                  const StringTable& strings,
                                  ByteSpan attr_data, AttributeValue& out,
                                  std::string* error) {
  if (rec.value_type > kAttrValueKnownMax) {
    return fail(error, "unknown GraphAttr value_type " +
                           std::to_string(rec.value_type));
  }
  switch (rec.value_type) {
    case kAttrValueU64:
    case kAttrValueI64:
      out = AttributeValue::make_i64(static_cast<int64_t>(rec.a));
      return true;
    case kAttrValueF64:
      out = AttributeValue::make_f64(bits_to_double(rec.a));
      return true;
    case kAttrValueBool:
      if (rec.a > 1u) return fail(error, "bool GraphAttr value is not 0 or 1");
      out = AttributeValue::make_bool(rec.a == 1u);
      return true;
    case kAttrValueString: {
      if (rec.a > std::numeric_limits<uint32_t>::max()) {
        return fail(error, "GraphAttr string id out of range");
      }
      std::string s;
      if (!decode_string_id(strings, static_cast<uint32_t>(rec.a),
                            "GraphAttr string", s, error)) {
        return false;
      }
      out = AttributeValue::make_string(std::move(s));
      return true;
    }
    case kAttrValueTensor:
      out = AttributeValue::make_i64(static_cast<int64_t>(rec.a));
      return true;
    case kAttrValueU64Array:
    case kAttrValueI64Array:
    case kAttrValueF64Array:
    case kAttrValueU32Array: {
      const uint32_t elem = (rec.value_type == kAttrValueU32Array) ? 4u : 8u;
      if (rec.b == 0) {
        return fail(error, "GraphAttr array has zero elements");
      }
      if (rec.a > attr_data.size || rec.b > std::numeric_limits<uint64_t>::max() / elem) {
        return fail(error, "GraphAttr array slice overflows");
      }
      const uint64_t bytes = rec.b * elem;
      if (rec.a > attr_data.size || bytes > attr_data.size - rec.a) {
        return fail(error, "GraphAttr array slice out of bounds");
      }
      const uint32_t align = (rec.value_type == kAttrValueU32Array) ? 4u : 8u;
      if ((rec.a & (align - 1u)) != 0) {
        return fail(error, "GraphAttr array slice is misaligned");
      }
      const uint8_t* p = attr_data.data + static_cast<size_t>(rec.a);
      if (rec.value_type == kAttrValueF64Array) {
        std::vector<double> vals;
        vals.reserve(static_cast<size_t>(rec.b));
        for (uint64_t i = 0; i < rec.b; ++i) {
          vals.push_back(bits_to_double(read_u64_le(p + i * 8)));
        }
        out = AttributeValue::make_float_list(std::move(vals));
      } else {
        std::vector<int64_t> vals;
        vals.reserve(static_cast<size_t>(rec.b));
        for (uint64_t i = 0; i < rec.b; ++i) {
          if (rec.value_type == kAttrValueU32Array) {
            vals.push_back(static_cast<int64_t>(read_u32_le(p + i * 4)));
          } else {
            vals.push_back(static_cast<int64_t>(read_u64_le(p + i * 8)));
          }
        }
        out = AttributeValue::make_int_list(std::move(vals));
      }
      return true;
    }
    default:
      return fail(error, "unsupported GraphAttr value_type");
  }
}

}  // namespace

// ---------------------------------------------------------------------------
// CRC API
// ---------------------------------------------------------------------------

uint32_t graph_crc32c(const uint8_t* data, size_t size) {
  if (data == nullptr || size == 0) return 0;
  return crc_update(0x82F63B78u, 0xFFFFFFFFu, data, size) ^ 0xFFFFFFFFu;
}

uint32_t graph_crc32c(ByteSpan data) {
  return graph_crc32c(data.data, data.size);
}

uint32_t graph_crc32(const uint8_t* data, size_t size) {
  if (data == nullptr || size == 0) return 0;
  return crc_update(0xEDB88320u, 0xFFFFFFFFu, data, size) ^ 0xFFFFFFFFu;
}

uint32_t graph_crc32(ByteSpan data) {
  return graph_crc32(data.data, data.size);
}

// ---------------------------------------------------------------------------
// op ID mapping
// ---------------------------------------------------------------------------

uint32_t qbin_v3_op_id_from_graph(OpId op) {
  switch (op) {
    case kOpInput: return 1;
    case kOpOutput: return 2;
    case kOpConst: return 3;
    default:
      if (op >= kOpMatMul && op <= kOpDequantize) return op + 3;
      if (op >= kFirstCustomOpId) return op;
      return 0;
  }
}

OpId graph_op_id_from_qbin_v3(uint32_t spec_op_id) {
  if (spec_op_id == 1) return kOpInput;
  if (spec_op_id == 2) return kOpOutput;
  if (spec_op_id == 3) return kOpConst;
  if (spec_op_id >= 4 && spec_op_id <= 23) {
    return spec_op_id - 3;
  }
  if (spec_op_id >= kFirstCustomOpId) return spec_op_id;
  return kInvalidOpId;
}

// ---------------------------------------------------------------------------
// StringTable and section 2 StringPool
// ---------------------------------------------------------------------------

StringTable::StringTable() {}

StringTable StringTable::from_strings(const std::vector<std::string>& strings) {
  std::vector<std::string> sorted;
  sorted.reserve(strings.size() + 1);
  bool has_empty = false;
  for (const std::string& s : strings) {
    sorted.push_back(s);
    if (s.empty()) has_empty = true;
  }
  if (!has_empty) sorted.push_back(std::string());
  std::sort(sorted.begin(), sorted.end(), string_less_unsigned);
  sorted.erase(std::unique(sorted.begin(), sorted.end()), sorted.end());
  StringTable table;
  table.strings_ = std::move(sorted);
  return table;
}

StringTable StringTable::build_from_graph(const Graph& graph,
                                          const OpRegistry& registry) {
  std::vector<std::string> strings;
  strings.emplace_back();
  for (const Node& node : graph.nodes) {
    strings.push_back(node.name);
    for (const NamedAttribute& attr : node.attributes) {
      strings.push_back(attr.name);
      if (attr.value.type == AttrType::String) {
        strings.push_back(attr.value.string_value);
      }
    }
  }
  for (const NamedAttribute& attr : graph.attributes) {
    strings.push_back(attr.name);
    if (attr.value.type == AttrType::String) {
      strings.push_back(attr.value.string_value);
    }
  }
  for (const NamedAttribute& attr : graph.metadata) {
    strings.push_back(attr.name);
    if (attr.value.type == AttrType::String) {
      strings.push_back(attr.value.string_value);
    }
  }
  for (const SubgraphRef& ref : graph.subgraphs) {
    strings.push_back(ref.name);
  }
  for (const OpDesc& op : registry.ops()) {
    if (is_builtin_op_id(op.id)) continue;
    strings.push_back(op.name);
    for (const AttrSchema& schema : op.attrs) {
      strings.push_back(schema.name);
      if (schema.has_default &&
          schema.default_value.type == AttrType::String) {
        strings.push_back(schema.default_value.string_value);
      }
    }
  }
  return from_strings(strings);
}

bool StringTable::assign_sorted(std::vector<std::string> sorted_strings,
                                std::string* error) {
  if (sorted_strings.empty() || !sorted_strings[0].empty()) {
    return fail(error, "string table entry 0 must be the empty string");
  }
  for (size_t i = 1; i < sorted_strings.size(); ++i) {
    if (!string_less_unsigned(sorted_strings[i - 1], sorted_strings[i])) {
      return fail(error, "string table entries are not strictly sorted/unique");
    }
  }
  strings_ = std::move(sorted_strings);
  return true;
}

uint32_t StringTable::find(const std::string& value) const {
  size_t lo = 0;
  size_t hi = strings_.size();
  while (lo < hi) {
    const size_t mid = lo + (hi - lo) / 2;
    if (strings_[mid] == value) return static_cast<uint32_t>(mid);
    if (string_less_unsigned(strings_[mid], value)) {
      lo = mid + 1;
    } else {
      hi = mid;
    }
  }
  return 0xFFFFFFFFu;
}

const std::string* StringTable::get(uint32_t id) const {
  if (id >= strings_.size()) return nullptr;
  return &strings_[id];
}

bool encode_string_pool(const StringTable& table, std::vector<uint8_t>& out,
                        std::string* error) {
  if (table.empty() || table.strings()[0] != "") {
    return fail(error, "cannot encode string pool without empty string at ID 0");
  }
  const uint64_t count = table.size();
  if (count > std::numeric_limits<uint32_t>::max()) {
    return fail(error, "string pool count exceeds uint32");
  }
  const uint64_t entries_size = count * kStringPoolEntrySize;
  const uint64_t data_off = align8(kStringPoolHeaderSize + entries_size);
  uint64_t data_size = 0;
  for (const std::string& s : table.strings()) {
    if (s.size() > std::numeric_limits<uint32_t>::max()) {
      return fail(error, "string exceeds 32-bit length");
    }
    data_size += s.size();
    if (data_size > std::numeric_limits<uint64_t>::max() / 2) {
      return fail(error, "string pool data size overflow");
    }
  }
  if (data_off + data_size > std::numeric_limits<size_t>::max()) {
    return fail(error, "string pool exceeds addressable size");
  }
  std::vector<uint8_t> bytes(static_cast<size_t>(data_off + data_size), 0);
  write_u32_le(bytes.data() + 0, kStringPoolMagic);
  write_u16_le(bytes.data() + 4, 1);
  write_u16_le(bytes.data() + 6, 0);
  write_u32_le(bytes.data() + 8, static_cast<uint32_t>(count));
  write_u32_le(bytes.data() + 12, 0);
  write_u64_le(bytes.data() + 16, kStringPoolHeaderSize);
  write_u64_le(bytes.data() + 24, data_off);
  write_u64_le(bytes.data() + 32, data_size);

  uint64_t off = 0;
  for (size_t i = 0; i < table.size(); ++i) {
    const std::string& s = table.strings()[i];
    uint8_t* e = bytes.data() + kStringPoolHeaderSize +
                 i * kStringPoolEntrySize;
    write_u64_le(e + 0, off);
    write_u32_le(e + 8, static_cast<uint32_t>(s.size()));
    const uint32_t hash = s.empty()
                             ? 0u
                             : graph_crc32c(
                                   reinterpret_cast<const uint8_t*>(s.data()),
                                   s.size());
    write_u32_le(e + 12, hash);
    if (!s.empty()) {
      std::memcpy(bytes.data() + data_off + off, s.data(), s.size());
    }
    off += s.size();
  }
  out = std::move(bytes);
  return true;
}

bool decode_string_pool(ByteSpan payload, StringTable& out,
                        std::string* error) {
  if (payload.data == nullptr || payload.size < kStringPoolHeaderSize) {
    return fail(error, "truncated StringPoolHeader");
  }
  const uint8_t* p = payload.data;
  if (read_u32_le(p + 0) != kStringPoolMagic) {
    return fail(error, "bad StringPool magic");
  }
  if (read_u16_le(p + 4) != 1) return fail(error, "unsupported StringPool version");
  if (read_u16_le(p + 6) != 0) return fail(error, "StringPool flags must be 0");
  const uint32_t count = read_u32_le(p + 8);
  if (read_u32_le(p + 12) != 0) {
    return fail(error, "StringPool reserved field must be 0");
  }
  if (read_u64_le(p + 16) != kStringPoolHeaderSize) {
    return fail(error, "StringPool offsets_off must be 40");
  }
  const uint64_t data_off = read_u64_le(p + 24);
  const uint64_t data_size = read_u64_le(p + 32);
  if (count == 0) return fail(error, "StringPool has zero entries");
  const uint64_t entries_end =
      static_cast<uint64_t>(kStringPoolHeaderSize) +
      static_cast<uint64_t>(count) * kStringPoolEntrySize;
  if (entries_end > payload.size) {
    return fail(error, "truncated StringPool entries");
  }
  if (data_off != align8(entries_end) || data_off > payload.size ||
      data_size > payload.size - data_off) {
    return fail(error, "StringPool data range invalid");
  }
  if (!bytes_all_zero(p + entries_end, static_cast<size_t>(data_off - entries_end))) {
    return fail(error, "StringPool entry padding is nonzero");
  }
  std::vector<std::string> strings;
  strings.reserve(count);
  uint64_t prev_end = 0;
  uint64_t prev_off = 0;
  for (uint32_t i = 0; i < count; ++i) {
    const uint8_t* e = p + kStringPoolHeaderSize + i * kStringPoolEntrySize;
    const uint64_t off = read_u64_le(e + 0);
    const uint32_t len = read_u32_le(e + 8);
    const uint32_t hash = read_u32_le(e + 12);
    if (off > data_size || len > data_size - off) {
      return fail(error, "StringPool entry slice out of bounds");
    }
    if (i == 0) {
      if (off != 0 || len != 0 || hash != 0) {
        return fail(error, "StringPool entry 0 must be empty with zero fields");
      }
    } else if (off < prev_end) {
      return fail(error, "StringPool entries overlap or are out of order");
    } else if (off != prev_off) {
      return fail(error, "StringPool entry offsets must be contiguous");
    }
    if (i > 0 && off > prev_end) {
      if (!bytes_all_zero(payload.data + data_off + prev_end,
                          static_cast<size_t>(off - prev_end))) {
        return fail(error, "StringPool gap padding is nonzero");
      }
    }
    const uint8_t* sptr = payload.data + data_off + off;
    const uint32_t actual_hash =
        len == 0 ? 0u : graph_crc32c(sptr, len);
    if (actual_hash != hash) {
      return fail(error, "StringPool entry hash32 mismatch");
    }
    std::string s(reinterpret_cast<const char*>(sptr), len);
    if (i > 0 && !string_less_unsigned(strings.back(), s)) {
      return fail(error, "StringPool entries not strictly sorted/unique");
    }
    strings.push_back(std::move(s));
    prev_off = off + len;
    prev_end = prev_off;
  }
  if (prev_off != data_size) {
    if (prev_off > data_size) return fail(error, "StringPool data overflow");
    if (!bytes_all_zero(payload.data + data_off + prev_off,
                        static_cast<size_t>(data_size - prev_off))) {
      return fail(error, "StringPool trailing padding is nonzero");
    }
  }
  out = StringTable();
  return out.assign_sorted(std::move(strings), error);
}

// ---------------------------------------------------------------------------
// Canonicalization and validation
// ---------------------------------------------------------------------------

bool canonicalize_graph_v3(Graph& graph, std::string* error) {
  if (!graph.attributes.empty()) {
    return fail(error,
                "graph-level attributes are not representable in qbin v3 graph sections");
  }
  if (!graph.metadata.empty()) {
    return fail(error,
                "graph metadata attributes are not representable in qbin v3 graph sections");
  }

  const size_t n = graph.nodes.size();
  std::unordered_map<NodeId, size_t> by_old_id;
  by_old_id.reserve(n * 2 + 1);
  std::set<std::string> names;
  for (size_t i = 0; i < n; ++i) {
    const Node& node = graph.nodes[i];
    if (node.id == kInvalidNodeId || node.id >= kMetadataOwner) {
      return fail(error, "node has reserved/invalid id " +
                             std::to_string(node.id));
    }
    if (!by_old_id.emplace(node.id, i).second) {
      return fail(error, "duplicate node id " + std::to_string(node.id));
    }
    if (node.name.empty()) {
      return fail(error, "node " + std::to_string(node.id) +
                             " has an empty name");
    }
    if (!names.insert(node.name).second) {
      return fail(error, "duplicate node name '" + node.name + "'");
    }
    if (node.op == kInvalidOpId) {
      return fail(error, "node " + std::to_string(node.id) +
                             " has invalid op id 0");
    }
    if ((node.flags & ~kGraphNodeKnownFlags) != 0) {
      return fail(error, "node " + std::to_string(node.id) +
                             " has reserved flag bits set");
    }
    for (const TensorType& t : node.outputs) {
      if (!is_valid_dtype(t.dtype)) {
        return fail(error, "node " + std::to_string(node.id) +
                               " has invalid output dtype");
      }
      for (int64_t dim : t.shape) {
        if (dim < -1) {
          return fail(error, "node " + std::to_string(node.id) +
                                 " has invalid output dimension");
        }
      }
    }
    std::set<std::string> attr_names;
    for (const NamedAttribute& attr : node.attributes) {
      if (attr.name.empty()) {
        return fail(error, "node " + std::to_string(node.id) +
                               " has an empty attribute name");
      }
      if (!attr_names.insert(attr.name).second) {
        return fail(error, "node " + std::to_string(node.id) +
                               " has duplicate attribute '" + attr.name + "'");
      }
      if (!attribute_value_is_valid(attr.value, error)) return false;
      if (attr.value.type == AttrType::Bytes) {
        return fail(error, "node " + std::to_string(node.id) +
                               " uses Bytes attribute '" + attr.name +
                               "' not representable in GraphAttrRec");
      }
    }
  }

  for (const Edge& e : graph.edges) {
    if (e.flags != 0) {
      return fail(error, "edge flags must be zero in graph v3");
    }
    if (e.src_node >= kMetadataOwner || e.src_node == kInvalidNodeId ||
        e.dst_node >= kMetadataOwner || e.dst_node == kInvalidNodeId) {
      return fail(error, "edge references reserved node id");
    }
    if (by_old_id.find(e.src_node) == by_old_id.end()) {
      return fail(error, "edge references missing source node " +
                             std::to_string(e.src_node));
    }
    if (by_old_id.find(e.dst_node) == by_old_id.end()) {
      return fail(error, "edge references missing destination node " +
                             std::to_string(e.dst_node));
    }
    if (e.src_port > 0xFFFFu || e.dst_port > 0xFFFFu) {
      return fail(error, "edge port exceeds uint16 range");
    }
  }

  // Deterministic Kahn topological sort; ties by (old node id, name bytes).
  std::vector<std::vector<size_t>> adj(n);
  std::vector<uint32_t> indegree(n, 0);
  for (const Edge& e : graph.edges) {
    const size_t s = by_old_id[e.src_node];
    const size_t d = by_old_id[e.dst_node];
    adj[s].push_back(d);
    ++indegree[d];
  }
  std::vector<bool> placed(n, false);
  std::vector<size_t> order;
  order.reserve(n);
  for (size_t step = 0; step < n; ++step) {
    size_t best = n;
    for (size_t i = 0; i < n; ++i) {
      if (placed[i] || indegree[i] != 0) continue;
      if (best == n) {
        best = i;
      } else {
        const Node& a = graph.nodes[i];
        const Node& b = graph.nodes[best];
        if (a.id < b.id ||
            (a.id == b.id && (string_less_unsigned(a.name, b.name)))) {
          best = i;
        }
      }
    }
    if (best == n) {
      return fail(error, "graph contains a cycle");
    }
    placed[best] = true;
    order.push_back(best);
    for (size_t d : adj[best]) {
      if (indegree[d] > 0) --indegree[d];
    }
  }

  std::unordered_map<NodeId, NodeId> new_id;
  new_id.reserve(n * 2 + 1);
  for (size_t i = 0; i < n; ++i) {
    new_id[graph.nodes[order[i]].id] = static_cast<NodeId>(i);
  }

  std::vector<Node> new_nodes;
  new_nodes.reserve(n);
  for (size_t i = 0; i < n; ++i) {
    Node node = graph.nodes[order[i]];
    node.id = static_cast<NodeId>(i);
    node.input_edges.clear();
    new_nodes.push_back(std::move(node));
  }

  struct RemappedEdge {
    NodeId src = kInvalidNodeId;
    uint16_t src_port = 0;
    NodeId dst = kInvalidNodeId;
    uint16_t dst_port = 0;
  };
  std::vector<RemappedEdge> redges;
  redges.reserve(graph.edges.size());
  for (const Edge& e : graph.edges) {
    RemappedEdge r;
    r.src = new_id[e.src_node];
    r.src_port = static_cast<uint16_t>(e.src_port);
    r.dst = new_id[e.dst_node];
    r.dst_port = static_cast<uint16_t>(e.dst_port);
    if (r.src >= r.dst) {
      return fail(error, "edge is not forward after topological ordering");
    }
    redges.push_back(r);
  }
  std::sort(redges.begin(), redges.end(),
            [](const RemappedEdge& a, const RemappedEdge& b) {
              if (a.dst != b.dst) return a.dst < b.dst;
              if (a.dst_port != b.dst_port) return a.dst_port < b.dst_port;
              if (a.src != b.src) return a.src < b.src;
              return a.src_port < b.src_port;
            });
  std::vector<Edge> new_edges;
  new_edges.reserve(redges.size());
  std::vector<uint32_t> max_src_port(n, 0);
  for (size_t i = 0; i < redges.size(); ++i) {
    const RemappedEdge& r = redges[i];
    // Verify contiguous dst slots per node (0..k-1) in sorted order.
    if (i == 0 || redges[i - 1].dst != r.dst) {
      if (r.dst_port != 0) {
        return fail(error, "incoming edge slots for node " +
                               std::to_string(r.dst) +
                               " do not start at slot 0");
      }
    } else if (static_cast<uint32_t>(r.dst_port) !=
               static_cast<uint32_t>(redges[i - 1].dst_port) + 1u) {
      return fail(error, "incoming edge slots for node " +
                             std::to_string(r.dst) + " are not contiguous");
    }
    Edge e;
    e.id = static_cast<EdgeId>(i);
    e.src_node = r.src;
    e.src_port = r.src_port;
    e.dst_node = r.dst;
    e.dst_port = r.dst_port;
    e.flags = 0;
    new_edges.push_back(e);
    new_nodes[r.dst].input_edges.push_back(e.id);
    if (r.src_port >= max_src_port[r.src]) {
      max_src_port[r.src] = static_cast<uint32_t>(r.src_port) + 1u;
    }
  }
  for (size_t i = 0; i < n; ++i) {
    if (new_nodes[i].outputs.size() < max_src_port[i]) {
      new_nodes[i].outputs.resize(max_src_port[i]);
    }
  }

  graph.nodes = std::move(new_nodes);
  graph.edges = std::move(new_edges);
  graph.inputs.clear();
  graph.outputs.clear();
  for (const Node& node : graph.nodes) {
    if (node.op == kOpInput) graph.inputs.push_back(node.id);
    if (node.op == kOpOutput) graph.outputs.push_back(node.id);
  }

  std::vector<SubgraphRef> subgraphs;
  subgraphs.reserve(graph.subgraphs.size());
  std::set<uint32_t> subgraph_ids;
  for (SubgraphRef ref : graph.subgraphs) {
    auto nit = new_id.find(ref.node);
    if (nit == new_id.end()) {
      return fail(error, "subgraph references missing node " +
                             std::to_string(ref.node));
    }
    ref.node = nit->second;
    if (ref.entry == kInvalidNodeId) {
      ref.entry = ref.node;
    } else {
      auto eit = new_id.find(ref.entry);
      if (eit == new_id.end()) {
        return fail(error, "subgraph references missing entry node " +
                               std::to_string(ref.entry));
      }
      ref.entry = eit->second;
    }
    if ((ref.flags & ~kSubgraphKnownFlags) != 0) {
      return fail(error, "subgraph has reserved flag bits set");
    }
    if (!subgraph_ids.insert(ref.id).second) {
      return fail(error, "duplicate subgraph id " + std::to_string(ref.id));
    }
    subgraphs.push_back(std::move(ref));
  }
  std::sort(subgraphs.begin(), subgraphs.end(),
            [](const SubgraphRef& a, const SubgraphRef& b) {
              return a.id < b.id;
            });
  graph.subgraphs = std::move(subgraphs);
  return true;
}

bool assign_deterministic_ids(Graph& graph, std::string* error) {
  return canonicalize_graph_v3(graph, error);
}

bool validate_graph_v3(const Graph& graph, const OpRegistry& registry,
                       std::string* error) {
  if (!graph.attributes.empty() || !graph.metadata.empty()) {
    return fail(error,
                "graph attributes/metadata are not representable in qbin v3");
  }
  if (graph.nodes.empty()) {
    return fail(error, "graph has no nodes");
  }
  std::set<std::string> names;
  for (size_t i = 0; i < graph.nodes.size(); ++i) {
    const Node& node = graph.nodes[i];
    if (node.id != i) {
      return fail(error, "graph node IDs are not canonical record indices");
    }
    if (node.name.empty() || !names.insert(node.name).second) {
      return fail(error, "node names must be non-empty and unique");
    }
    if ((node.flags & ~kGraphNodeKnownFlags) != 0) {
      return fail(error, "node has reserved flag bits set");
    }
    for (const NamedAttribute& attr : node.attributes) {
      if (attr.value.type == AttrType::Bytes) {
        return fail(error, "Bytes attribute is not representable in GraphAttrRec");
      }
    }
  }
  if (!graph_validate_with_ops(graph, registry, error)) return false;

  bool has_input = false;
  bool has_output = false;
  uint32_t input_nodes = 0;
  uint32_t output_nodes = 0;
  for (const Node& node : graph.nodes) {
    if (node.op == kOpInput) {
      has_input = true;
      ++input_nodes;
    }
    if (node.op == kOpOutput) {
      has_output = true;
      ++output_nodes;
    }
  }
  if (!has_input || !has_output) {
    return fail(error, "graph must contain at least one INPUT and one OUTPUT");
  }
  if (graph.inputs.size() != input_nodes || graph.outputs.size() != output_nodes) {
    return fail(error, "graph input/output node lists are inconsistent");
  }

  std::vector<uint32_t> next_slot(graph.nodes.size(), 0);
  std::vector<uint32_t> seen_dst(graph.nodes.size(), 0);
  for (size_t i = 0; i < graph.edges.size(); ++i) {
    const Edge& e = graph.edges[i];
    if (e.id != i) return fail(error, "edge IDs are not canonical indices");
    if (e.flags != 0) return fail(error, "edge flags must be zero");
    if (e.src_node >= graph.nodes.size() || e.dst_node >= graph.nodes.size()) {
      return fail(error, "edge endpoint out of bounds");
    }
    if (e.src_node >= e.dst_node) {
      return fail(error, "edge is not forward in topological order");
    }
    if (e.src_port >= graph.nodes[e.src_node].outputs.size()) {
      return fail(error, "edge source slot exceeds producer output_count");
    }
    if (seen_dst[e.dst_node] == 0 && e.dst_port != 0) {
      return fail(error, "incoming edge slots must start at slot 0");
    }
    if (e.dst_port != next_slot[e.dst_node]) {
      return fail(error, "incoming edges are not sorted by dst slot");
    }
    next_slot[e.dst_node] = static_cast<uint32_t>(e.dst_port) + 1u;
    ++seen_dst[e.dst_node];
  }
  for (size_t i = 0; i < graph.nodes.size(); ++i) {
    if (graph.nodes[i].input_edges.size() != seen_dst[i]) {
      return fail(error, "node input_edges slice does not match edges");
    }
  }
  std::set<uint32_t> sub_ids;
  for (const SubgraphRef& ref : graph.subgraphs) {
    if (!sub_ids.insert(ref.id).second) {
      return fail(error, "duplicate subgraph id");
    }
    if (ref.node >= graph.nodes.size()) {
      return fail(error, "subgraph references invalid node");
    }
    if (ref.entry != kInvalidNodeId && ref.entry >= graph.nodes.size()) {
      return fail(error, "subgraph references invalid entry node");
    }
    if ((ref.flags & ~kSubgraphKnownFlags) != 0) {
      return fail(error, "subgraph has reserved flag bits set");
    }
  }
  return true;
}

// ---------------------------------------------------------------------------
// OpRegistry section 53 encode/decode helpers
// ---------------------------------------------------------------------------

namespace {

bool encode_schema_default(const AttrSchema& schema, const StringTable& strings,
                           uint64_t& a, uint64_t& b, std::string* error) {
  a = 0;
  b = 0;
  if (!schema.has_default) return true;
  const AttributeValue& v = schema.default_value;
  if (v.type != schema.type) {
    return fail(error, "attribute schema default type mismatch for '" +
                           schema.name + "'");
  }
  if (!attribute_value_is_valid(v, error)) return false;
  switch (schema.type) {
    case AttrType::I64:
      a = static_cast<uint64_t>(v.i64_value);
      return true;
    case AttrType::F64:
      a = double_to_bits(v.f64_value);
      return true;
    case AttrType::Bool:
      a = v.bool_value ? 1u : 0u;
      return true;
    case AttrType::String: {
      uint32_t sid = 0;
      if (!lookup_string(strings, v.string_value, sid, error)) return false;
      a = sid;
      return true;
    }
    case AttrType::IntList:
      if (!v.int_list.empty()) {
        return fail(error,
                    "non-empty list defaults are not representable in AttrSchemaRec");
      }
      return true;
    case AttrType::FloatList:
      if (!v.float_list.empty()) {
        return fail(error,
                    "non-empty list defaults are not representable in AttrSchemaRec");
      }
      return true;
    case AttrType::Bytes:
      return fail(error,
                  "Bytes defaults are not representable in AttrSchemaRec");
  }
  return fail(error, "unsupported attribute schema type");
}

bool decode_schema_default(uint8_t code, uint8_t flags, uint64_t a, uint64_t b,
                           const StringTable& strings, AttrSchema& schema,
                           std::string* error) {
  schema.has_default = (flags & kAttrSchemaFlagHasDefault) != 0;
  if (!schema.has_default) {
    if (a != 0 || b != 0) {
      return fail(error, "AttrSchemaRec without default has nonzero default fields");
    }
    return true;
  }
  if (b != 0) {
    return fail(error, "AttrSchemaRec default_b must be 0 in v3.0");
  }
  if (a != 0 &&
      (code == kAttrValueF64Array || code == kAttrValueU64Array ||
       code == kAttrValueI64Array || code == kAttrValueU32Array)) {
    return fail(error,
                "array AttrSchemaRec defaults cannot be encoded in v3.0");
  }
  switch (code) {
    case kAttrValueU64:
    case kAttrValueI64:
    case kAttrValueTensor:
      schema.default_value = AttributeValue::make_i64(static_cast<int64_t>(a));
      return true;
    case kAttrValueF64:
      schema.default_value = AttributeValue::make_f64(bits_to_double(a));
      return true;
    case kAttrValueBool:
      if (a > 1u) return fail(error, "bool schema default must be 0 or 1");
      schema.default_value = AttributeValue::make_bool(a == 1u);
      return true;
    case kAttrValueString: {
      if (a > std::numeric_limits<uint32_t>::max()) {
        return fail(error, "schema default string id out of range");
      }
      std::string s;
      if (!decode_string_id(strings, static_cast<uint32_t>(a),
                            "AttrSchemaRec default string", s, error)) {
        return false;
      }
      schema.default_value = AttributeValue::make_string(std::move(s));
      return true;
    }
    case kAttrValueU64Array:
    case kAttrValueI64Array:
    case kAttrValueU32Array:
      schema.default_value = AttributeValue::make_int_list({});
      return true;
    case kAttrValueF64Array:
      schema.default_value = AttributeValue::make_float_list({});
      return true;
    default:
      return fail(error, "unknown AttrSchemaRec attr_type");
  }
}

bool encode_op_registry_v3(const OpRegistry& registry,
                           const StringTable& strings,
                           std::vector<uint8_t>& out, uint32_t& op_count,
                           uint32_t& schema_count, std::string* error) {
  std::vector<const OpDesc*> ops;
  for (const OpDesc& op : registry.ops()) {
    if (is_builtin_op_id(op.id)) continue;
    if (op.id < kFirstCustomOpId) {
      return fail(error, "registry contains non-builtin op with reserved id " +
                             std::to_string(op.id));
    }
    ops.push_back(&op);
  }
  std::sort(ops.begin(), ops.end(),
            [](const OpDesc* a, const OpDesc* b) { return a->id < b->id; });
  if (ops.empty()) {
    op_count = 0;
    schema_count = 0;
    out.clear();
    return true;
  }
  if (ops.size() > std::numeric_limits<uint32_t>::max()) {
    return fail(error, "op_count exceeds uint32");
  }
  op_count = static_cast<uint32_t>(ops.size());

  std::vector<OpDescRec> descs;
  std::vector<AttrSchemaRec> schemas;
  descs.reserve(ops.size());
  for (const OpDesc* op : ops) {
    OpDescRec d;
    d.op_id = op->id;
    if (!lookup_string(strings, op->name, d.name_str, error)) return false;
    d.min_arity = op->min_arity;
    d.max_arity = op->max_arity;
    if (d.max_arity != 65535u && d.max_arity < d.min_arity) {
      return fail(error, "op '" + op->name + "' has max_arity < min_arity");
    }
    d.attr_schema_off = static_cast<uint32_t>(schemas.size());
    std::vector<const AttrSchema*> attrs;
    std::set<std::string> seen;
    for (const AttrSchema& attr : op->attrs) {
      if (attr.name.empty()) {
        return fail(error, "op '" + op->name + "' has empty attribute schema name");
      }
      if (!seen.insert(attr.name).second) {
        return fail(error, "op '" + op->name +
                               "' has duplicate attribute schema '" + attr.name +
                               "'");
      }
      attrs.push_back(&attr);
    }
    std::sort(attrs.begin(), attrs.end(),
              [](const AttrSchema* a, const AttrSchema* b) {
                return string_less_unsigned(a->name, b->name);
              });
    d.attr_schema_count = static_cast<uint32_t>(attrs.size());
    d.flags = 0;
    if (d.max_arity == 65535u) d.flags |= kOpDescFlagVariadic;
    for (const AttrSchema* attr : attrs) {
      AttrSchemaRec r;
      if (!lookup_string(strings, attr->name, r.name_str, error)) return false;
      r.op_id = op->id;
      if (!encode_attr_type(attr->type, r.attr_type)) {
        return fail(error, "op '" + op->name + "' attribute '" + attr->name +
                               "' has unsupported schema type");
      }
      r.flags = 0;
      if (attr->required) r.flags |= kAttrSchemaFlagRequired;
      if (attr->has_default) r.flags |= kAttrSchemaFlagHasDefault;
      if (!encode_schema_default(*attr, strings, r.default_a, r.default_b,
                                 error)) {
        return false;
      }
      schemas.push_back(r);
    }
    descs.push_back(d);
  }
  if (schemas.size() > std::numeric_limits<uint32_t>::max()) {
    return fail(error, "schema_count exceeds uint32");
  }
  schema_count = static_cast<uint32_t>(schemas.size());
  const uint64_t desc_off = kOpRegistryHeaderSize;
  const uint64_t schema_off =
      align8(desc_off + static_cast<uint64_t>(descs.size()) * kOpDescRecordSize);
  const uint64_t total =
      schema_off + static_cast<uint64_t>(schemas.size()) * kAttrSchemaRecordSize;
  if (total > std::numeric_limits<size_t>::max()) {
    return fail(error, "op registry section too large");
  }
  out.assign(static_cast<size_t>(total), 0);
  uint8_t* h = out.data();
  write_u32_le(h + 0, kOpRegistryMagic);
  write_u16_le(h + 4, 1);
  write_u16_le(h + 6, 1);  // deterministic
  write_u32_le(h + 8, op_count);
  write_u32_le(h + 12, schema_count);
  write_u32_le(h + 16, kOpDescRecordSize);
  write_u32_le(h + 20, kAttrSchemaRecordSize);
  write_u64_le(h + 24, desc_off);
  write_u64_le(h + 32, schema_off);
  write_u64_le(h + 40, 0);
  for (size_t i = 0; i < descs.size(); ++i) {
    const OpDescRec& d = descs[i];
    uint8_t* p = out.data() + desc_off + i * kOpDescRecordSize;
    write_u32_le(p + 0, d.op_id);
    write_u32_le(p + 4, d.name_str);
    write_u16_le(p + 8, d.min_arity);
    write_u16_le(p + 10, d.max_arity);
    write_u32_le(p + 12, d.attr_schema_off);
    write_u32_le(p + 16, d.attr_schema_count);
    write_u16_le(p + 20, d.flags);
    write_u16_le(p + 22, 0);
  }
  for (size_t i = 0; i < schemas.size(); ++i) {
    const AttrSchemaRec& r = schemas[i];
    uint8_t* p = out.data() + schema_off + i * kAttrSchemaRecordSize;
    write_u32_le(p + 0, r.name_str);
    write_u32_le(p + 4, r.op_id);
    p[8] = r.attr_type;
    p[9] = r.flags;
    write_u64_le(p + 16, r.default_a);
    write_u64_le(p + 24, r.default_b);
  }
  return true;
}

}  // namespace

namespace {

bool encode_subgraphs_v3(const Graph& graph, const StringTable& strings,
                         std::vector<uint8_t>& out, uint32_t& sub_count,
                         std::string* error) {
  sub_count = static_cast<uint32_t>(graph.subgraphs.size());
  if (sub_count == 0) {
    out.clear();
    return true;
  }
  const uint64_t total = static_cast<uint64_t>(kSubgraphHeaderSize) +
                         static_cast<uint64_t>(sub_count) * kSubgraphRecordSize;
  out.assign(static_cast<size_t>(total), 0);
  uint8_t* h = out.data();
  write_u32_le(h + 0, kSubgraphMagic);
  write_u16_le(h + 4, 1);
  write_u16_le(h + 6, 1);  // deterministic
  write_u32_le(h + 8, sub_count);
  write_u32_le(h + 12, 0);

  std::vector<SubgraphRec> recs;
  recs.reserve(graph.subgraphs.size());
  std::vector<bool> covered(graph.nodes.size(), false);
  for (const SubgraphRef& ref : graph.subgraphs) {
    const uint32_t a = ref.node;
    const uint32_t b =
        (ref.entry == kInvalidNodeId) ? ref.node : ref.entry;
    if (a >= graph.nodes.size() || b >= graph.nodes.size()) {
      return fail(error, "subgraph references node outside graph");
    }
    const uint32_t lo = std::min(a, b);
    const uint32_t hi = std::max(a, b);
    const uint32_t count = hi - lo + 1u;
    for (uint32_t i = lo; i <= hi; ++i) {
      if (covered[i]) {
        return fail(error, "subgraph node slices overlap");
      }
      covered[i] = true;
    }
    SubgraphRec rec;
    rec.subgraph_id = ref.id;
    if (!lookup_string(strings, ref.name, rec.name_str, error)) return false;
    rec.node_off = lo;
    rec.node_count = count;
    rec.entry_node = b;
    rec.flags = ref.flags;
    recs.push_back(rec);
  }
  std::sort(recs.begin(), recs.end(),
            [](const SubgraphRec& x, const SubgraphRec& y) {
              return x.subgraph_id < y.subgraph_id;
            });
  for (size_t i = 0; i < recs.size(); ++i) {
    if (i > 0 && recs[i - 1].subgraph_id == recs[i].subgraph_id) {
      return fail(error, "duplicate subgraph id");
    }
    const SubgraphRec& r = recs[i];
    uint8_t* p = out.data() + kSubgraphHeaderSize + i * kSubgraphRecordSize;
    write_u32_le(p + 0, r.subgraph_id);
    write_u32_le(p + 4, r.name_str);
    write_u32_le(p + 8, r.node_off);
    write_u32_le(p + 12, r.node_count);
    write_u32_le(p + 16, r.entry_node);
    write_u32_le(p + 20, r.flags);
    write_u32_le(p + 24, 0);
    write_u32_le(p + 28, 0);
  }
  return true;
}

void set_section_payload(EncodedGraphSections& out, size_t index,
                         uint32_t id, uint32_t payload_version,
                         std::vector<uint8_t> bytes, bool present) {
  SectionPayload& s = out[index];
  s.id = id;
  s.payload_version = payload_version;
  s.bytes = std::move(bytes);
  s.present = present;
  if (present) {
    s.crc32c = graph_crc32c(s.bytes.data(), s.bytes.size());
    s.crc32 = graph_crc32(s.bytes.data(), s.bytes.size());
  } else {
    s.crc32c = 0;
    s.crc32 = 0;
    s.bytes.clear();
  }
}

}  // namespace

bool encode_graph_sections_v3(const Graph& graph, const OpRegistry& registry,
                              const StringTable& strings,
                              EncodedGraphSections& out,
                              std::string* error) {
  for (SectionPayload& s : out) s = SectionPayload{};
  if (strings.empty() || strings.strings()[0] != "") {
    return fail(error, "string table must have empty string at ID 0");
  }
  Graph g = graph;
  if (!canonicalize_graph_v3(g, error)) return false;
  if (!validate_graph_v3(g, registry, error)) return false;
  if (g.nodes.size() > std::numeric_limits<uint32_t>::max() ||
      g.edges.size() > std::numeric_limits<uint32_t>::max()) {
    return fail(error, "graph node/edge count exceeds uint32");
  }

  // Attributes (sections 51 and 52).
  std::vector<GraphAttrRec> attr_recs;
  std::vector<uint8_t> attr_data;
  std::vector<uint32_t> node_attr_off(g.nodes.size(), 0);
  std::vector<uint32_t> node_attr_count(g.nodes.size(), 0);
  for (size_t ni = 0; ni < g.nodes.size(); ++ni) {
    std::vector<const NamedAttribute*> attrs;
    for (const NamedAttribute& a : g.nodes[ni].attributes) {
      attrs.push_back(&a);
    }
    std::sort(attrs.begin(), attrs.end(),
              [](const NamedAttribute* a, const NamedAttribute* b) {
                return string_less_unsigned(a->name, b->name);
              });
    for (size_t i = 1; i < attrs.size(); ++i) {
      if (attrs[i - 1]->name == attrs[i]->name) {
        return fail(error, "duplicate node attribute name");
      }
    }
    if (attr_recs.size() > std::numeric_limits<uint32_t>::max()) {
      return fail(error, "attribute count exceeds uint32");
    }
    node_attr_off[ni] = static_cast<uint32_t>(attr_recs.size());
    uint32_t next_index = node_attr_off[ni];
    for (const NamedAttribute* attr : attrs) {
      GraphAttrRec rec;
      if (!append_attr_value_for_graph(*attr, strings, attr_data, rec,
                                       next_index, error)) {
        return false;
      }
      attr_recs.push_back(rec);
    }
    node_attr_count[ni] =
        static_cast<uint32_t>(attr_recs.size()) - node_attr_off[ni];
  }
  pad_to_align8(attr_data);
  if (attr_data.size() > std::numeric_limits<uint32_t>::max()) {
    return fail(error, "GraphAttrData exceeds uint32 size");
  }
  std::vector<uint8_t> attr_bytes(attr_recs.size() * kGraphAttrSize, 0);
  for (size_t i = 0; i < attr_recs.size(); ++i) {
    const GraphAttrRec& r = attr_recs[i];
    uint8_t* p = attr_bytes.data() + i * kGraphAttrSize;
    write_u32_le(p + 0, r.key_str);
    p[4] = r.value_type;
    p[5] = 0;
    write_u16_le(p + 6, 0);
    write_u64_le(p + 8, r.a);
    write_u64_le(p + 16, r.b);
    write_u64_le(p + 24, 0);
  }

  // Edges (section 50).
  std::vector<uint8_t> edge_bytes(g.edges.size() * kGraphEdgeSize, 0);
  std::vector<uint32_t> in_off(g.nodes.size(), 0);
  std::vector<uint32_t> in_count(g.nodes.size(), 0);
  for (size_t i = 0; i < g.edges.size(); ++i) {
    const Edge& e = g.edges[i];
    if (e.src_node >= g.nodes.size() || e.dst_node >= g.nodes.size()) {
      return fail(error, "edge endpoint out of range");
    }
    if (in_count[e.dst_node] == 0) {
      in_off[e.dst_node] = static_cast<uint32_t>(i);
    }
    ++in_count[e.dst_node];
    uint8_t* p = edge_bytes.data() + i * kGraphEdgeSize;
    write_u32_le(p + 0, e.src_node);
    write_u16_le(p + 4, static_cast<uint16_t>(e.src_port));
    write_u16_le(p + 6, 0);
    write_u32_le(p + 8, e.dst_node);
    write_u16_le(p + 12, static_cast<uint16_t>(e.dst_port));
    write_u16_le(p + 14, 0);
    write_u32_le(p + 16, 0);
    write_u32_le(p + 20, 0);
    write_u64_le(p + 24, 0);
  }

  // Nodes (section 49) and meta counters.
  std::vector<uint8_t> node_bytes(g.nodes.size() * kGraphNodeSizeV3, 0);
  uint32_t input_nodes = 0;
  uint32_t output_nodes = 0;
  bool has_dynamic = false;
  bool has_section_refs = false;
  for (size_t i = 0; i < g.nodes.size(); ++i) {
    const Node& node = g.nodes[i];
    if (node.op == kOpInput) ++input_nodes;
    if (node.op == kOpOutput) ++output_nodes;
    if ((node.flags & kGraphNodeFlagDynamicShape) != 0) has_dynamic = true;
    for (const TensorType& t : node.outputs) {
      for (int64_t dim : t.shape) {
        if (dim <= 0) has_dynamic = true;
      }
    }
    if (node.tensor_ref != 0xFFFFFFFFu ||
        node.subgraph_id != 0xFFFFFFFFu ||
        node.kernel_hint_index != 0xFFFFFFFFu) {
      has_section_refs = true;
    }
    const uint32_t spec_op = qbin_v3_op_id_from_graph(node.op);
    if (spec_op == 0) {
      return fail(error, "node '" + node.name + "' has reserved op id " +
                             std::to_string(node.op));
    }
    uint32_t name_str = 0;
    if (!lookup_string(strings, node.name, name_str, error)) return false;
    uint8_t* p = node_bytes.data() + i * kGraphNodeSizeV3;
    write_u32_le(p + 0, name_str);
    write_u32_le(p + 4, spec_op);
    write_u16_le(p + 8, static_cast<uint16_t>(node.flags));
    write_u16_le(p + 10, 0);
    write_u32_le(p + 12, in_off[i]);
    write_u32_le(p + 16, in_count[i]);
    if (node.outputs.size() > std::numeric_limits<uint32_t>::max()) {
      return fail(error, "node output count exceeds uint32");
    }
    write_u32_le(p + 20, static_cast<uint32_t>(node.outputs.size()));
    write_u32_le(p + 24, node_attr_off[i]);
    write_u32_le(p + 28, node_attr_count[i]);
    write_u32_le(p + 32, node.tensor_ref);
    write_u32_le(p + 36, node.subgraph_id);
    write_u32_le(p + 40, node.kernel_hint_index);
    write_u32_le(p + 44, 0);
  }

  // OpRegistry (section 53) and Subgraphs (section 54).
  std::vector<uint8_t> op_bytes;
  uint32_t op_count = 0;
  uint32_t schema_count = 0;
  if (!encode_op_registry_v3(registry, strings, op_bytes, op_count,
                             schema_count, error)) {
    return false;
  }
  (void)schema_count;
  const bool has_op_registry = op_count > 0;

  std::vector<uint8_t> sub_bytes;
  uint32_t sub_count = 0;
  if (!encode_subgraphs_v3(g, strings, sub_bytes, sub_count, error)) {
    return false;
  }
  const bool has_subgraphs = sub_count > 0;

  const uint32_t op_crc =
      has_op_registry ? graph_crc32c(op_bytes.data(), op_bytes.size()) : 0;
  const uint32_t sub_crc =
      has_subgraphs ? graph_crc32c(sub_bytes.data(), sub_bytes.size()) : 0;

  // GraphMeta (section 48).
  uint32_t meta_flags = kGraphMetaFlagTopologicallySorted;
  if (has_dynamic) meta_flags |= kGraphMetaFlagHasDynamicShapes;
  if (has_op_registry) meta_flags |= kGraphMetaFlagHasOpRegistry;
  if (has_subgraphs) meta_flags |= kGraphMetaFlagHasSubgraphs;
  if (has_section_refs || has_subgraphs) {
    meta_flags |= kGraphMetaFlagHasSectionRefs;
  }
  std::vector<uint8_t> meta_bytes(kGraphMetaSizeV3, 0);
  uint8_t* m = meta_bytes.data();
  write_u32_le(m + 0, kGraphMetaMagic);
  write_u16_le(m + 4, 2);
  write_u16_le(m + 6, static_cast<uint16_t>(meta_flags));
  write_u32_le(m + 8, static_cast<uint32_t>(g.nodes.size()));
  write_u32_le(m + 12, static_cast<uint32_t>(g.edges.size()));
  write_u32_le(m + 16, static_cast<uint32_t>(attr_recs.size()));
  write_u32_le(m + 20, static_cast<uint32_t>(attr_data.size()));
  write_u32_le(m + 24, input_nodes);
  write_u32_le(m + 28, output_nodes);
  write_u32_le(m + 32, op_count);
  write_u32_le(m + 36, sub_count);
  write_u32_le(m + 40, kGraphNodeSizeV3);
  write_u16_le(m + 44, 0);
  write_u16_le(m + 46, 0);
  write_u32_le(m + 48, op_crc);
  write_u32_le(m + 52, sub_crc);
  write_u64_le(m + 56, 0);

  set_section_payload(out, 0, kSectionGraphMeta, kGraphMetaPayloadVersion,
                      std::move(meta_bytes), true);
  set_section_payload(out, 1, kSectionGraphNodes, kGraphNodesPayloadVersion,
                      std::move(node_bytes), true);
  set_section_payload(out, 2, kSectionGraphEdges, kGraphAuxPayloadVersion,
                      std::move(edge_bytes), true);
  set_section_payload(out, 3, kSectionGraphAttrs, kGraphAuxPayloadVersion,
                      std::move(attr_bytes), true);
  set_section_payload(out, 4, kSectionGraphAttrData, kGraphAuxPayloadVersion,
                      std::move(attr_data), true);
  set_section_payload(out, 5, kSectionOpRegistry, kGraphAuxPayloadVersion,
                      std::move(op_bytes), has_op_registry);
  set_section_payload(out, 6, kSectionSubgraphs, kGraphAuxPayloadVersion,
                      std::move(sub_bytes), has_subgraphs);
  return true;
}

bool encode_graph_sections_v3(const Graph& graph, const OpRegistry& registry,
                              EncodedGraphSections& out,
                              StringTable& out_strings,
                              std::string* error) {
  StringTable strings = StringTable::build_from_graph(graph, registry);
  if (!encode_graph_sections_v3(graph, registry, strings, out, error)) {
    return false;
  }
  out_strings = std::move(strings);
  return true;
}

namespace {

bool parse_graph_meta_v3(ByteSpan payload, uint32_t payload_version,
                         GraphMetaInfo& out, std::string* error) {
  out = GraphMetaInfo{};
  if (payload.data == nullptr) return fail(error, "missing GraphMeta payload");
  if (payload_version == kGraphMetaPayloadVersionV1) {
    if (payload.size != kGraphMetaSizeV2) {
      return fail(error, "GraphMeta pv1 must be 32 bytes");
    }
    const uint8_t* p = payload.data;
    if (read_u32_le(p + 0) != kGraphMetaMagic) {
      return fail(error, "bad GraphMeta magic");
    }
    if (read_u16_le(p + 4) != 1) {
      return fail(error, "GraphMeta pv1 version field must be 1");
    }
    const uint16_t flags = read_u16_le(p + 6);
    if ((flags & ~3u) != 0) {
      return fail(error, "GraphMeta pv1 has reserved flag bits set");
    }
    if ((flags & 1u) == 0) {
      return fail(error, "GraphMeta pv1 TOPOLOGICALLY_SORTED flag must be 1");
    }
    out.version = 1;
    out.flags = flags;
    out.node_count = read_u32_le(p + 8);
    out.edge_count = read_u32_le(p + 12);
    out.attr_count = read_u32_le(p + 16);
    out.attr_data_size = read_u32_le(p + 20);
    out.input_count = read_u32_le(p + 24);
    out.output_count = read_u32_le(p + 28);
    out.op_count = 0;
    out.subgraph_count = 0;
    out.node_record_size = kGraphNodeSizeV2;
    out.op_registry_crc32c = 0;
    out.subgraph_crc32c = 0;
    return true;
  }
  if (payload_version != kGraphMetaPayloadVersion) {
    return fail(error, "unsupported GraphMeta payload_version " +
                           std::to_string(payload_version));
  }
  if (payload.size != kGraphMetaSizeV3) {
    return fail(error, "GraphMetaV3 must be exactly 64 bytes");
  }
  const uint8_t* p = payload.data;
  if (read_u32_le(p + 0) != kGraphMetaMagic) {
    return fail(error, "bad GraphMeta magic");
  }
  if (read_u16_le(p + 4) != 2) {
    return fail(error, "GraphMetaV3 version field must be 2");
  }
  const uint16_t flags = read_u16_le(p + 6);
  if ((flags & ~static_cast<uint16_t>(kGraphMetaKnownFlags)) != 0) {
    return fail(error, "GraphMetaV3 has reserved flag bits set");
  }
  if ((flags & kGraphMetaFlagTopologicallySorted) == 0) {
    return fail(error, "GraphMetaV3 TOPOLOGICALLY_SORTED flag must be 1");
  }
  out.version = 2;
  out.flags = flags;
  out.node_count = read_u32_le(p + 8);
  out.edge_count = read_u32_le(p + 12);
  out.attr_count = read_u32_le(p + 16);
  out.attr_data_size = read_u32_le(p + 20);
  out.input_count = read_u32_le(p + 24);
  out.output_count = read_u32_le(p + 28);
  out.op_count = read_u32_le(p + 32);
  out.subgraph_count = read_u32_le(p + 36);
  out.node_record_size = read_u32_le(p + 40);
  if (out.node_record_size != kGraphNodeSizeV3) {
    return fail(error, "GraphMetaV3 node_record_size must be 96");
  }
  if (read_u16_le(p + 44) != 0 || read_u16_le(p + 46) != 0 ||
      read_u64_le(p + 56) != 0) {
    return fail(error, "GraphMetaV3 reserved fields must be zero");
  }
  out.op_registry_crc32c = read_u32_le(p + 48);
  out.subgraph_crc32c = read_u32_le(p + 52);
  return true;
}

bool parse_op_registry_v3(ByteSpan payload, const StringTable& strings,
                          uint32_t expected_op_count,
                          uint32_t expected_crc32c, OpRegistry& out_registry,
                          std::string* error) {
  out_registry = OpRegistry::with_builtins();
  if (payload.data == nullptr || payload.size < kOpRegistryHeaderSize) {
    return fail(error, "truncated OpRegistryHeader");
  }
  const uint8_t* p = payload.data;
  if (read_u32_le(p + 0) != kOpRegistryMagic) {
    return fail(error, "bad OpRegistry magic");
  }
  if (read_u16_le(p + 4) != 1) {
    return fail(error, "unsupported OpRegistry version");
  }
  const uint16_t hflags = read_u16_le(p + 6);
  if ((hflags & ~1u) != 0) {
    return fail(error, "OpRegistry reserved header flags set");
  }
  const uint32_t op_count = read_u32_le(p + 8);
  const uint32_t schema_count = read_u32_le(p + 12);
  if (op_count != expected_op_count) {
    return fail(error, "OpRegistry op_count does not match GraphMeta");
  }
  if (read_u32_le(p + 16) != kOpDescRecordSize ||
      read_u32_le(p + 20) != kAttrSchemaRecordSize) {
    return fail(error, "OpRegistry record sizes invalid");
  }
  if (read_u64_le(p + 24) != kOpRegistryHeaderSize) {
    return fail(error, "OpRegistry desc_off must be 48");
  }
  const uint64_t schema_off = read_u64_le(p + 32);
  const uint64_t expected_schema_off =
      align8(static_cast<uint64_t>(kOpRegistryHeaderSize) +
             static_cast<uint64_t>(op_count) * kOpDescRecordSize);
  if (schema_off != expected_schema_off) {
    return fail(error, "OpRegistry schema_off mismatch");
  }
  if (read_u64_le(p + 40) != 0) {
    return fail(error, "OpRegistry reserved0 must be zero");
  }
  const uint64_t desc_end = static_cast<uint64_t>(kOpRegistryHeaderSize) +
                            static_cast<uint64_t>(op_count) * kOpDescRecordSize;
  const uint64_t total = schema_off +
                         static_cast<uint64_t>(schema_count) *
                             kAttrSchemaRecordSize;
  if (schema_off > payload.size || total != payload.size) {
    return fail(error, "OpRegistry payload size mismatch");
  }
  if (desc_end > schema_off) return fail(error, "OpRegistry desc overflow");
  if (!bytes_all_zero(p + desc_end,
                      static_cast<size_t>(schema_off - desc_end))) {
    return fail(error, "OpRegistry padding is nonzero");
  }
  if (graph_crc32c(payload) != expected_crc32c) {
    return fail(error, "OpRegistry CRC32C mismatch with GraphMeta");
  }

  uint32_t running_schema = 0;
  for (uint32_t i = 0; i < op_count; ++i) {
    const uint8_t* d = p + kOpRegistryHeaderSize + i * kOpDescRecordSize;
    const uint32_t op_id = read_u32_le(d + 0);
    const uint32_t name_str = read_u32_le(d + 4);
    const uint16_t min_arity = read_u16_le(d + 8);
    const uint16_t max_arity = read_u16_le(d + 10);
    const uint32_t schema_idx = read_u32_le(d + 12);
    const uint32_t schema_cnt = read_u32_le(d + 16);
    const uint16_t oflags = read_u16_le(d + 20);
    if ((oflags & ~kOpDescKnownFlags) != 0) {
      return fail(error, "OpDescRec reserved flag bits set");
    }
    if (read_u16_le(d + 22) != 0 || read_u64_le(d + 24) != 0 ||
        read_u64_le(d + 32) != 0 || read_u64_le(d + 40) != 0 ||
        read_u64_le(d + 48) != 0 || read_u64_le(d + 56) != 0) {
      return fail(error, "OpDescRec reserved fields must be zero");
    }
    if (i > 0 && read_u32_le(p + kOpRegistryHeaderSize +
                              (i - 1) * kOpDescRecordSize) >= op_id) {
      return fail(error, "OpDescRec records are not sorted/unique by op_id");
    }
    const bool variadic = (oflags & kOpDescFlagVariadic) != 0;
    if (variadic) {
      if (max_arity != 65535u) {
        return fail(error, "variadic OpDescRec must use max_arity 65535");
      }
    } else {
      if (max_arity == 65535u || max_arity < min_arity) {
        return fail(error, "OpDescRec has invalid arity range");
      }
    }
    if (schema_idx != running_schema) {
      return fail(error, "OpDescRec schema slices must be contiguous");
    }
    if (schema_cnt > schema_count - running_schema) {
      return fail(error, "OpDescRec schema slice out of bounds");
    }
    running_schema += schema_cnt;
    std::string op_name;
    if (!decode_string_id(strings, name_str, "OpDescRec name", op_name,
                          error)) {
      return false;
    }
    if (op_name.empty()) return fail(error, "OpDescRec name is empty");

    std::vector<AttrSchema> attrs;
    attrs.reserve(schema_cnt);
    std::string prev_attr_name;
    bool have_prev = false;
    for (uint32_t j = 0; j < schema_cnt; ++j) {
      const uint8_t* s = p + schema_off +
                         (schema_idx + j) * kAttrSchemaRecordSize;
      const uint32_t aname_str = read_u32_le(s + 0);
      const uint32_t aop = read_u32_le(s + 4);
      const uint8_t atype = s[8];
      const uint8_t aflags = s[9];
      if (aop != op_id) {
        return fail(error, "AttrSchemaRec op_id does not match owner");
      }
      if ((aflags & ~kAttrSchemaKnownFlags) != 0) {
        return fail(error, "AttrSchemaRec has reserved flags set");
      }
      if (read_u16_le(s + 10) != 0 || read_u32_le(s + 12) != 0) {
        return fail(error, "AttrSchemaRec reserved fields must be zero");
      }
      if (atype > kAttrValueKnownMax) {
        return fail(error, "AttrSchemaRec has unknown attr_type");
      }
      std::string aname;
      if (!decode_string_id(strings, aname_str, "AttrSchemaRec name", aname,
                            error)) {
        return false;
      }
      if (aname.empty()) return fail(error, "AttrSchemaRec name is empty");
      if (have_prev && !string_less_unsigned(prev_attr_name, aname)) {
        return fail(error,
                    "AttrSchemaRec entries must be sorted/unique by name");
      }
      prev_attr_name = aname;
      have_prev = true;
      AttrSchema schema;
      schema.name = aname;
      if (!decode_attr_type(atype, schema.type)) {
        return fail(error, "unsupported AttrSchemaRec attr_type");
      }
      schema.required = (aflags & kAttrSchemaFlagRequired) != 0;
      if (!decode_schema_default(atype, aflags, read_u64_le(s + 16),
                                 read_u64_le(s + 24), strings, schema,
                                 error)) {
        return false;
      }
      if (!attribute_value_is_valid(schema.default_value, error)) return false;
      attrs.push_back(std::move(schema));
    }

    if (op_id < kFirstCustomOpId) {
      const OpId mapped = graph_op_id_from_qbin_v3(op_id);
      if (mapped == kInvalidOpId || !is_builtin_op_id(mapped)) {
        return fail(error, "OpRegistry lists invalid built-in op id " +
                               std::to_string(op_id));
      }
      const char* expected_name = builtin_op_name(mapped);
      if (expected_name == nullptr || op_name != expected_name) {
        return fail(error, "OpRegistry built-in op name mismatch");
      }
      continue;
    }
    if (out_registry.find(op_name) != nullptr) {
      return fail(error, "OpRegistry duplicate op name '" + op_name + "'");
    }
    if (!out_registry.register_custom_with_id(op_id, op_name, min_arity,
                                              max_arity, std::move(attrs),
                                              error)) {
      return false;
    }
  }
  if (running_schema != schema_count) {
    return fail(error, "OpDescRec schema slices do not cover all AttrSchemaRec");
  }
  return true;
}

bool parse_subgraphs_v3(ByteSpan payload, const StringTable& strings,
                        uint32_t expected_count, uint32_t expected_crc32c,
                        uint32_t graph_node_count,
                        std::vector<SubgraphRef>& out, std::string* error) {
  out.clear();
  if (payload.data == nullptr || payload.size < kSubgraphHeaderSize) {
    return fail(error, "truncated SubgraphHeader");
  }
  const uint8_t* p = payload.data;
  if (read_u32_le(p + 0) != kSubgraphMagic) {
    return fail(error, "bad Subgraphs magic");
  }
  if (read_u16_le(p + 4) != 1) {
    return fail(error, "unsupported Subgraphs version");
  }
  const uint16_t sflags = read_u16_le(p + 6);
  if ((sflags & ~1u) != 0) {
    return fail(error, "Subgraphs header reserved flag bits set");
  }
  const uint32_t count = read_u32_le(p + 8);
  if (count != expected_count) {
    return fail(error, "Subgraphs count does not match GraphMeta");
  }
  if (read_u32_le(p + 12) != 0) {
    return fail(error, "SubgraphHeader reserved field must be zero");
  }
  const uint64_t total = static_cast<uint64_t>(kSubgraphHeaderSize) +
                         static_cast<uint64_t>(count) * kSubgraphRecordSize;
  if (total != payload.size) {
    return fail(error, "Subgraphs payload size mismatch");
  }
  if (graph_crc32c(payload) != expected_crc32c) {
    return fail(error, "Subgraphs CRC32C mismatch with GraphMeta");
  }
  std::vector<bool> covered(graph_node_count, false);
  out.reserve(count);
  for (uint32_t i = 0; i < count; ++i) {
    const uint8_t* r = p + kSubgraphHeaderSize + i * kSubgraphRecordSize;
    SubgraphRec rec;
    rec.subgraph_id = read_u32_le(r + 0);
    rec.name_str = read_u32_le(r + 4);
    rec.node_off = read_u32_le(r + 8);
    rec.node_count = read_u32_le(r + 12);
    rec.entry_node = read_u32_le(r + 16);
    rec.flags = read_u32_le(r + 20);
    if (i > 0) {
      const uint8_t* prev = r - kSubgraphRecordSize;
      if (read_u32_le(prev + 0) >= rec.subgraph_id) {
        return fail(error, "SubgraphRec records not sorted/unique by id");
      }
    }
    if (read_u32_le(r + 24) != 0 || read_u32_le(r + 28) != 0) {
      return fail(error, "SubgraphRec reserved fields must be zero");
    }
    if ((rec.flags & ~kSubgraphKnownFlags) != 0) {
      return fail(error, "SubgraphRec reserved flags set");
    }
    if (rec.node_count == 0 || rec.node_off > graph_node_count ||
        rec.node_count > graph_node_count - rec.node_off) {
      return fail(error, "SubgraphRec node slice out of bounds");
    }
    if (rec.entry_node < rec.node_off ||
        rec.entry_node >= rec.node_off + rec.node_count) {
      return fail(error, "SubgraphRec entry_node outside node slice");
    }
    for (uint32_t k = 0; k < rec.node_count; ++k) {
      if (covered[rec.node_off + k]) {
        return fail(error, "SubgraphRec node slices overlap");
      }
      covered[rec.node_off + k] = true;
    }
    std::string name;
    if (!decode_string_id(strings, rec.name_str, "SubgraphRec name", name,
                          error)) {
      return false;
    }
    SubgraphRef ref;
    ref.id = rec.subgraph_id;
    ref.node = rec.node_off;
    ref.entry = rec.entry_node;
    ref.name = std::move(name);
    ref.flags = rec.flags;
    out.push_back(std::move(ref));
  }
  return true;
}

bool parse_attributes_v3(ByteSpan attr_bytes, ByteSpan attr_data,
                         uint32_t attr_count, const StringTable& strings,
                         std::vector<GraphAttrRec>& recs,
                         std::vector<std::pair<uint64_t, uint64_t>>& ranges,
                         std::string* error) {
  recs.clear();
  ranges.clear();
  if (attr_data.size != 0 && attr_data.data == nullptr) {
    return fail(error, "missing GraphAttrData payload");
  }
  if (attr_bytes.size != static_cast<uint64_t>(attr_count) * kGraphAttrSize) {
    return fail(error, "GraphAttrs size does not match attr_count");
  }
  if (attr_count > 0 && attr_bytes.data == nullptr) {
    return fail(error, "missing GraphAttrs payload");
  }
  for (uint32_t i = 0; i < attr_count; ++i) {
    const uint8_t* p = attr_bytes.data + i * kGraphAttrSize;
    GraphAttrRec r;
    r.key_str = read_u32_le(p + 0);
    r.value_type = p[4];
    if (p[5] != 0 || read_u16_le(p + 6) != 0 || read_u64_le(p + 24) != 0) {
      return fail(error, "GraphAttrRec reserved fields must be zero");
    }
    if (r.value_type > kAttrValueKnownMax) {
      return fail(error, "GraphAttrRec has unknown value_type");
    }
    r.a = read_u64_le(p + 8);
    r.b = read_u64_le(p + 16);
    std::string key;
    if (!decode_string_id(strings, r.key_str, "GraphAttrRec key", key, error)) {
      return false;
    }
    if (key.empty()) return fail(error, "GraphAttrRec key is empty");
    if (r.value_type == kAttrValueU64Array ||
        r.value_type == kAttrValueI64Array ||
        r.value_type == kAttrValueF64Array ||
        r.value_type == kAttrValueU32Array) {
      const uint32_t elem = (r.value_type == kAttrValueU32Array) ? 4u : 8u;
      const uint32_t align = (r.value_type == kAttrValueU32Array) ? 4u : 8u;
      if (r.b == 0) return fail(error, "GraphAttr array has zero elements");
      if ((r.a & (align - 1u)) != 0) {
        return fail(error, "GraphAttr array offset misaligned");
      }
      if (r.b > std::numeric_limits<uint64_t>::max() / elem) {
        return fail(error, "GraphAttr array size overflow");
      }
      const uint64_t bytes = r.b * elem;
      if (r.a > attr_data.size || bytes > attr_data.size - r.a) {
        return fail(error, "GraphAttr array slice out of bounds");
      }
      ranges.emplace_back(r.a, r.a + bytes);
    } else {
      if (r.b != 0) {
        return fail(error, "scalar GraphAttr has nonzero b field");
      }
    }
    recs.push_back(r);
  }
  // Validate array slices do not overlap and uncovered blob bytes are zero.
  std::sort(ranges.begin(), ranges.end());
  for (size_t i = 1; i < ranges.size(); ++i) {
    if (ranges[i].first < ranges[i - 1].second) {
      return fail(error, "GraphAttr array slices overlap");
    }
  }
  uint64_t cursor = 0;
  for (const auto& range : ranges) {
    if (range.first > cursor) {
      if (!bytes_all_zero(attr_data.data + cursor,
                          static_cast<size_t>(range.first - cursor))) {
        return fail(error, "GraphAttrData padding bytes are nonzero");
      }
    }
    cursor = range.second;
  }
  if (cursor < attr_data.size) {
    if (attr_data.size - cursor > 0 &&
        !bytes_all_zero(attr_data.data + cursor,
                        static_cast<size_t>(attr_data.size - cursor))) {
      return fail(error, "GraphAttrData trailing padding is nonzero");
    }
  }
  return true;
}

}  // namespace

bool decode_graph_sections_v3(const std::vector<SectionInput>& inputs,
                              const StringTable& strings, Graph& out_graph,
                              OpRegistry& out_registry,
                              std::string* error) {
  if (strings.empty() || strings.strings()[0] != "") {
    return fail(error, "string table must have empty string at ID 0");
  }
  std::array<const SectionInput*, 7> sec{};
  for (const SectionInput& in : inputs) {
    if (in.id < kSectionGraphMeta || in.id > kSectionSubgraphs) {
      return fail(error, "unexpected section id " + std::to_string(in.id) +
                             " in graph section bundle");
    }
    const size_t idx = in.id - kSectionGraphMeta;
    if (sec[idx] != nullptr) {
      return fail(error, "duplicate graph section id " +
                             std::to_string(in.id));
    }
    sec[idx] = &in;
  }
  for (size_t i = 0; i < 5; ++i) {
    if (sec[i] == nullptr) {
      return fail(error, "missing required graph section id " +
                             std::to_string(kSectionGraphMeta + i));
    }
  }
  const SectionInput& meta_in = *sec[0];
  if (meta_in.payload_version != kGraphMetaPayloadVersion &&
      meta_in.payload_version != kGraphMetaPayloadVersionV1) {
    return fail(error, "unsupported GraphMeta payload_version");
  }
  const SectionInput& nodes_in = *sec[1];
  if (nodes_in.payload_version != kGraphNodesPayloadVersion &&
      nodes_in.payload_version != kGraphNodesPayloadVersionV1) {
    return fail(error, "unsupported GraphNodes payload_version");
  }
  for (size_t i = 2; i < 5; ++i) {
    if (sec[i]->payload_version != kGraphAuxPayloadVersion) {
      return fail(error, "unsupported graph auxiliary payload_version");
    }
  }
  for (size_t i = 5; i < 7; ++i) {
    if (sec[i] != nullptr && sec[i]->payload_version != kGraphAuxPayloadVersion) {
      return fail(error, "unsupported graph op/subgraph payload_version");
    }
  }

  GraphMetaInfo meta;
  if (!parse_graph_meta_v3(meta_in.bytes, meta_in.payload_version, meta,
                           error)) {
    return false;
  }
  if (meta.version == 1) {
    if (nodes_in.payload_version != kGraphNodesPayloadVersionV1) {
      return fail(error, "GraphMeta pv1 requires GraphNodes pv1");
    }
    if (sec[5] != nullptr || sec[6] != nullptr) {
      return fail(error,
                  "OpRegistry/Subgraphs sections require GraphMetaV3 pv2");
    }
  } else if (nodes_in.payload_version != kGraphNodesPayloadVersion) {
    return fail(error, "GraphMetaV3 pv2 requires GraphNodes pv2");
  }

  const SectionInput& edges_in = *sec[2];
  const SectionInput& attrs_in = *sec[3];
  const SectionInput& attr_data_in = *sec[4];
  if (edges_in.bytes.size != static_cast<uint64_t>(meta.edge_count) * kGraphEdgeSize) {
    return fail(error, "GraphEdges size does not match edge_count");
  }
  if (attrs_in.bytes.size != static_cast<uint64_t>(meta.attr_count) * kGraphAttrSize) {
    return fail(error, "GraphAttrs size does not match attr_count");
  }
  if (attr_data_in.bytes.size != meta.attr_data_size) {
    return fail(error, "GraphAttrData size does not match GraphMeta");
  }
  const uint32_t node_rec_size =
      (meta.version == 1) ? kGraphNodeSizeV2 : kGraphNodeSizeV3;
  if (nodes_in.bytes.size != static_cast<uint64_t>(meta.node_count) * node_rec_size) {
    return fail(error, "GraphNodes size does not match node_count");
  }

  Graph g;
  g.nodes.reserve(meta.node_count);
  std::vector<GraphNodeV3Rec> nrecs(meta.node_count);
  std::vector<uint32_t> n_out_count(meta.node_count, 0);
  std::set<std::string> node_names;
  for (uint32_t i = 0; i < meta.node_count; ++i) {
    const uint8_t* p = nullptr;
    if (nodes_in.bytes.data == nullptr) {
      return fail(error, "missing GraphNodes payload");
    }
    p = nodes_in.bytes.data + static_cast<size_t>(i) * node_rec_size;
    GraphNodeV3Rec rec;
    uint32_t node_flags = 0;
    if (meta.version == 1) {
      rec.name_str = read_u32_le(p + 0);
      const uint16_t spec_op = read_u16_le(p + 4);
      const uint16_t flags = read_u16_le(p + 6);
      if (flags != 0 || read_u32_le(p + 28) != 0 ||
          read_u64_le(p + 32) != 0 || read_u64_le(p + 40) != 0 ||
          read_u64_le(p + 48) != 0 || read_u64_le(p + 56) != 0) {
        return fail(error, "reserved GraphNode v1 fields must be zero");
      }
      rec.op_id = spec_op;
      rec.in_edge_off = read_u32_le(p + 8);
      rec.in_edge_count = read_u32_le(p + 12);
      n_out_count[i] = read_u32_le(p + 16);
      rec.attr_off = read_u32_le(p + 20);
      rec.attr_count = read_u32_le(p + 24);
      rec.tensor_ref = 0xFFFFFFFFu;
      rec.subgraph_id = 0xFFFFFFFFu;
      rec.kernel_hint_index = 0xFFFFFFFFu;
    } else {
      rec.name_str = read_u32_le(p + 0);
      rec.op_id = read_u32_le(p + 4);
      const uint16_t flags = read_u16_le(p + 8);
      if ((flags & ~static_cast<uint16_t>(kGraphNodeKnownFlags)) != 0) {
        return fail(error, "GraphNodeV3 has reserved flag bits set");
      }
      node_flags = flags;
      if (read_u16_le(p + 10) != 0 || read_u32_le(p + 44) != 0) {
        return fail(error, "GraphNodeV3 reserved fields must be zero");
      }
      for (unsigned k = 0; k < 6; ++k) {
        if (read_u64_le(p + 48 + k * 8) != 0) {
          return fail(error, "GraphNodeV3 reserved2 fields must be zero");
        }
      }
      rec.in_edge_off = read_u32_le(p + 12);
      rec.in_edge_count = read_u32_le(p + 16);
      n_out_count[i] = read_u32_le(p + 20);
      rec.attr_off = read_u32_le(p + 24);
      rec.attr_count = read_u32_le(p + 28);
      rec.tensor_ref = read_u32_le(p + 32);
      rec.subgraph_id = read_u32_le(p + 36);
      rec.kernel_hint_index = read_u32_le(p + 40);
    }
    if (n_out_count[i] > 0xFFFFu) {
      return fail(error, "node output_count is unreasonably large");
    }
    if (rec.in_edge_off > meta.edge_count ||
        rec.in_edge_count > meta.edge_count - rec.in_edge_off) {
      return fail(error, "GraphNode incoming edge slice out of bounds");
    }
    if (rec.attr_off > meta.attr_count ||
        rec.attr_count > meta.attr_count - rec.attr_off) {
      return fail(error, "GraphNode attribute slice out of bounds");
    }
    std::string name;
    if (!decode_string_id(strings, rec.name_str, "GraphNode name", name,
                          error)) {
      return false;
    }
    if (name.empty()) return fail(error, "GraphNode name is empty");
    if (!node_names.insert(name).second) {
      return fail(error, "duplicate GraphNode name '" + name + "'");
    }
    const OpId op = graph_op_id_from_qbin_v3(rec.op_id);
    if (op == kInvalidOpId) {
      return fail(error, "GraphNode has reserved/invalid op_id " +
                             std::to_string(rec.op_id));
    }
    Node node;
    node.id = i;
    node.op = op;
    node.name = std::move(name);
    node.flags = node_flags;
    node.tensor_ref = rec.tensor_ref;
    node.subgraph_id = rec.subgraph_id;
    node.kernel_hint_index = rec.kernel_hint_index;
    g.nodes.push_back(std::move(node));
    nrecs[i] = rec;
  }

  // Edges (section 50).
  std::vector<Edge> edges;
  edges.reserve(meta.edge_count);
  if (meta.edge_count > 0 && edges_in.bytes.data == nullptr) {
    return fail(error, "missing GraphEdges payload");
  }
  for (uint32_t i = 0; i < meta.edge_count; ++i) {
    const uint8_t* p = edges_in.bytes.data + static_cast<size_t>(i) * kGraphEdgeSize;
    const uint32_t src_node = read_u32_le(p + 0);
    const uint16_t src_slot = read_u16_le(p + 4);
    const uint16_t flags = read_u16_le(p + 6);
    const uint32_t dst_node = read_u32_le(p + 8);
    const uint16_t dst_slot = read_u16_le(p + 12);
    if (flags != 0 || read_u16_le(p + 14) != 0 ||
        read_u32_le(p + 16) != 0 || read_u32_le(p + 20) != 0 ||
        read_u64_le(p + 24) != 0) {
      return fail(error, "GraphEdge reserved fields must be zero");
    }
    if (src_node >= meta.node_count || dst_node >= meta.node_count) {
      return fail(error, "GraphEdge endpoint out of bounds");
    }
    if (src_node >= dst_node) {
      return fail(error, "GraphEdge is not forward in topological order");
    }
    if (src_slot >= nrecs[src_node].output_count) {
      return fail(error, "GraphEdge source slot exceeds output_count");
    }
    if (i > 0) {
      const uint8_t* pp = p - kGraphEdgeSize;
      const uint32_t prev_dst = read_u32_le(pp + 8);
      const uint16_t prev_slot = read_u16_le(pp + 12);
      if (prev_dst > dst_node ||
          (prev_dst == dst_node && prev_slot >= dst_slot)) {
        return fail(error, "GraphEdges are not sorted/unique by (dst, slot)");
      }
    }
    Edge e;
    e.id = i;
    e.src_node = src_node;
    e.src_port = src_slot;
    e.dst_node = dst_node;
    e.dst_port = dst_slot;
    e.flags = 0;
    edges.push_back(e);
  }
  uint64_t pos = 0;
  for (uint32_t i = 0; i < meta.node_count; ++i) {
    if (nrecs[i].in_edge_off != pos) {
      return fail(error, "incoming edge slices are not contiguous in node order");
    }
    if (nrecs[i].in_edge_count > meta.edge_count - pos) {
      return fail(error, "incoming edge slice out of bounds");
    }
    for (uint32_t k = 0; k < nrecs[i].in_edge_count; ++k) {
      const Edge& e = edges[static_cast<size_t>(pos + k)];
      if (e.dst_node != i) {
        return fail(error, "incoming edge slice contains wrong dst_node");
      }
      if (e.dst_port != k) {
        return fail(error, "incoming edge dst_slot not contiguous from 0");
      }
    }
    pos += nrecs[i].in_edge_count;
  }
  if (pos != meta.edge_count) {
    return fail(error, "incoming edge slices do not cover GraphEdges");
  }
  g.edges = std::move(edges);
  for (const Edge& e : g.edges) {
    g.nodes[e.dst_node].input_edges.push_back(e.id);
  }
  for (uint32_t i = 0; i < meta.node_count; ++i) {
    g.nodes[i].outputs.resize(nrecs[i].output_count);
  }

  // Attributes (sections 51 and 52).
  std::vector<GraphAttrRec> attr_recs;
  std::vector<std::pair<uint64_t, uint64_t>> ranges;
  if (!parse_attributes_v3(attrs_in.bytes, attr_data_in.bytes,
                           meta.attr_count, strings, attr_recs, ranges,
                           error)) {
    return false;
  }
  uint32_t running_attr = 0;
  for (uint32_t i = 0; i < meta.node_count; ++i) {
    if (nrecs[i].attr_off != running_attr) {
      return fail(error, "attribute slices are not contiguous in node order");
    }
    if (nrecs[i].attr_count > meta.attr_count - running_attr) {
      return fail(error, "attribute slice out of bounds");
    }
    std::string prev_key;
    bool have_prev = false;
    for (uint32_t k = 0; k < nrecs[i].attr_count; ++k) {
      const GraphAttrRec& r =
          attr_recs[static_cast<size_t>(running_attr + k)];
      std::string key;
      if (!decode_string_id(strings, r.key_str, "GraphAttr key", key, error)) {
        return false;
      }
      if (have_prev && !string_less_unsigned(prev_key, key)) {
        return fail(error, "node attributes must be sorted/unique by key");
      }
      prev_key = key;
      have_prev = true;
      AttributeValue value;
      if (!decode_attr_value_from_graph(r, strings, attr_data_in.bytes, value,
                                        error)) {
        return false;
      }
      NamedAttribute attr;
      attr.name = std::move(key);
      attr.value = std::move(value);
      g.nodes[i].attributes.push_back(std::move(attr));
    }
    running_attr += nrecs[i].attr_count;
  }
  if (running_attr != meta.attr_count) {
    return fail(error, "attribute slices do not cover GraphAttrs");
  }

  // OpRegistry (section 53).
  const bool op_present = sec[5] != nullptr;
  const bool sub_present = sec[6] != nullptr;
  if (meta.version == 1) {
    if (op_present || sub_present || meta.op_count != 0 ||
        meta.subgraph_count != 0) {
      return fail(error, "unexpected section 53/54 with GraphMeta pv1");
    }
  }
  if (meta.version == 2) {
    const bool flag_op = (meta.flags & kGraphMetaFlagHasOpRegistry) != 0;
    const bool flag_sub = (meta.flags & kGraphMetaFlagHasSubgraphs) != 0;
    if (flag_op) {
      if (!op_present || meta.op_count == 0) {
        return fail(error,
                    "HAS_OP_REGISTRY requires section 53 with op_count > 0");
      }
    } else if (op_present || meta.op_count != 0) {
      return fail(error,
                  "section 53/op_count present without HAS_OP_REGISTRY flag");
    }
    if (flag_sub) {
      if (!sub_present || meta.subgraph_count == 0) {
        return fail(error,
                    "HAS_SUBGRAPHS requires section 54 with subgraph_count > 0");
      }
    } else if (sub_present || meta.subgraph_count != 0) {
      return fail(error,
                  "section 54/subgraph_count present without HAS_SUBGRAPHS flag");
    }
  }
  OpRegistry registry;
  if (op_present) {
    if (!parse_op_registry_v3(sec[5]->bytes, strings, meta.op_count,
                              meta.op_registry_crc32c, registry, error)) {
      return false;
    }
  } else {
    registry = OpRegistry::with_builtins();
    if (meta.op_registry_crc32c != 0) {
      return fail(error, "op_registry_crc32c must be 0 when section 53 absent");
    }
  }

  // Subgraphs (section 54).
  if (sub_present) {
    if (!parse_subgraphs_v3(sec[6]->bytes, strings, meta.subgraph_count,
                            meta.subgraph_crc32c, meta.node_count, g.subgraphs,
                            error)) {
      return false;
    }
  } else if (meta.subgraph_crc32c != 0) {
    return fail(error, "subgraph_crc32c must be 0 when section 54 absent");
  }

  uint32_t input_nodes = 0;
  uint32_t output_nodes = 0;
  for (const Node& node : g.nodes) {
    if (node.op == kOpInput) {
      ++input_nodes;
      g.inputs.push_back(node.id);
    }
    if (node.op == kOpOutput) {
      ++output_nodes;
      g.outputs.push_back(node.id);
    }
  }
  if (input_nodes != meta.input_count || output_nodes != meta.output_count) {
    return fail(error, "GraphMeta input/output counts do not match nodes");
  }
  g.flags = meta.flags;

  if (!validate_graph_v3(g, registry, error)) return false;
  out_graph = std::move(g);
  out_registry = std::move(registry);
  return true;
}

bool decode_graph_sections_v3(const std::array<ByteSpan, 7>& sections,
                              const StringTable& strings, Graph& out_graph,
                              OpRegistry& out_registry,
                              std::string* error) {
  std::vector<SectionInput> inputs;
  uint32_t meta_pv = kGraphMetaPayloadVersion;
  if (sections[0].data != nullptr) {
    if (sections[0].size == kGraphMetaSizeV2) {
      meta_pv = kGraphMetaPayloadVersionV1;
    } else if (sections[0].size != kGraphMetaSizeV3) {
      meta_pv = kGraphMetaPayloadVersion;  // parse reports size error
    }
  }
  uint32_t node_pv = meta_pv;
  if (meta_pv == kGraphMetaPayloadVersion && sections[0].size >= 12) {
    const uint32_t node_count = read_u32_le(sections[0].data + 8);
    if (sections[1].size == static_cast<uint64_t>(node_count) * kGraphNodeSizeV3) {
      node_pv = kGraphNodesPayloadVersion;
    } else if (sections[1].size ==
               static_cast<uint64_t>(node_count) * kGraphNodeSizeV2) {
      node_pv = kGraphNodesPayloadVersionV1;
    }
  }
  inputs.push_back(SectionInput{kSectionGraphMeta, meta_pv, sections[0]});
  inputs.push_back(SectionInput{kSectionGraphNodes, node_pv, sections[1]});
  inputs.push_back(
      SectionInput{kSectionGraphEdges, kGraphAuxPayloadVersion, sections[2]});
  inputs.push_back(
      SectionInput{kSectionGraphAttrs, kGraphAuxPayloadVersion, sections[3]});
  inputs.push_back(SectionInput{kSectionGraphAttrData,
                                kGraphAuxPayloadVersion, sections[4]});
  if (sections[5].data != nullptr || sections[5].size != 0) {
    inputs.push_back(SectionInput{kSectionOpRegistry,
                                  kGraphAuxPayloadVersion, sections[5]});
  }
  if (sections[6].data != nullptr || sections[6].size != 0) {
    inputs.push_back(
        SectionInput{kSectionSubgraphs, kGraphAuxPayloadVersion, sections[6]});
  }
  return decode_graph_sections_v3(inputs, strings, out_graph, out_registry,
                                  error);
}

bool decode_graph_sections_v3(const std::vector<SectionInput>& inputs,
                              ByteSpan string_pool_payload, Graph& out_graph,
                              OpRegistry& out_registry,
                              std::string* error) {
  StringTable strings;
  if (!decode_string_pool(string_pool_payload, strings, error)) return false;
  return decode_graph_sections_v3(inputs, strings, out_graph, out_registry,
                                  error);
}

// ---------------------------------------------------------------------------
// Topology traversal helpers
// ---------------------------------------------------------------------------

bool graph_v3_topological_order(const Graph& graph, std::vector<NodeId>& order,
                                std::string* error) {
  return graph_topological_sort(graph, order, error);
}

bool graph_v3_reachable_from(const Graph& graph,
                             const std::vector<NodeId>& roots,
                             std::vector<NodeId>& reachable,
                             std::string* error) {
  reachable.clear();
  if (!graph_validate_structure(graph, error)) return false;
  std::unordered_map<NodeId, std::vector<NodeId>> adj;
  adj.reserve(graph.nodes.size() * 2 + 1);
  for (const Node& node : graph.nodes) adj[node.id];
  for (const Edge& e : graph.edges) {
    adj[e.src_node].push_back(e.dst_node);
  }
  for (auto& kv : adj) {
    std::sort(kv.second.begin(), kv.second.end());
    kv.second.erase(std::unique(kv.second.begin(), kv.second.end()),
                    kv.second.end());
  }
  std::set<NodeId> visited;
  std::queue<NodeId> q;
  for (NodeId root : roots) {
    if (find_node(graph, root) == nullptr) {
      return fail(error, "reachability root references missing node " +
                             std::to_string(root));
    }
    if (visited.insert(root).second) q.push(root);
  }
  while (!q.empty()) {
    const NodeId u = q.front();
    q.pop();
    auto it = adj.find(u);
    if (it == adj.end()) continue;
    for (NodeId v : it->second) {
      if (visited.insert(v).second) q.push(v);
    }
  }
  reachable.assign(visited.begin(), visited.end());
  std::sort(reachable.begin(), reachable.end());
  return true;
}

}  // namespace v3
}  // namespace graph
}  // namespace qbin
