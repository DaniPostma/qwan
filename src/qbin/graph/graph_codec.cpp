#include "graph_codec.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <map>
#include <set>
#include <unordered_map>
#include <unordered_set>
#include <utility>

namespace qbin {
namespace graph {

namespace {

bool fail(std::string* error, const std::string& message) {
  if (error != nullptr) *error = message;
  return false;
}

bool host_is_little_endian() {
  const uint16_t x = 1;
  return *reinterpret_cast<const uint8_t*>(&x) == 1;
}

uint16_t read_u16_le(const uint8_t* p) {
  return static_cast<uint16_t>(static_cast<uint16_t>(p[0]) |
                               (static_cast<uint16_t>(p[1]) << 8));
}

uint32_t read_u32_le(const uint8_t* p) {
  return static_cast<uint32_t>(p[0]) |
         (static_cast<uint32_t>(p[1]) << 8) |
         (static_cast<uint32_t>(p[2]) << 16) |
         (static_cast<uint32_t>(p[3]) << 24);
}

uint64_t read_u64_le(const uint8_t* p) {
  uint64_t v = 0;
  for (unsigned i = 0; i < 8; ++i) {
    v |= static_cast<uint64_t>(p[i]) << (8u * i);
  }
  return v;
}

int64_t read_i64_le(const uint8_t* p) {
  return static_cast<int64_t>(read_u64_le(p));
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

void append_i64_le(std::vector<uint8_t>& out, int64_t v) {
  append_u64_le(out, static_cast<uint64_t>(v));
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

bool to_u32(size_t v, uint32_t& out) {
  if (v > static_cast<size_t>(std::numeric_limits<uint32_t>::max())) {
    return false;
  }
  out = static_cast<uint32_t>(v);
  return true;
}

uint64_t double_bits(double v) {
  uint64_t bits = 0;
  std::memcpy(&bits, &v, sizeof(bits));
  return bits;
}

double bits_double(uint64_t bits) {
  double v = 0.0;
  std::memcpy(&v, &bits, sizeof(v));
  return v;
}

std::string span_to_string(ByteSpan s) {
  if (s.size == 0) return std::string();
  return std::string(reinterpret_cast<const char*>(s.data), s.size);
}

struct Reader {
  ByteSpan in;
  size_t pos = 0;

  bool read_u8(uint8_t& out) {
    if (pos >= in.size) return false;
    out = in.data[pos++];
    return true;
  }
  bool read_u16(uint16_t& out) {
    if (in.size - pos < 2) return false;
    out = read_u16_le(in.data + pos);
    pos += 2;
    return true;
  }
  bool read_u32(uint32_t& out) {
    if (in.size - pos < 4) return false;
    out = read_u32_le(in.data + pos);
    pos += 4;
    return true;
  }
  bool read_u64(uint64_t& out) {
    if (in.size - pos < 8) return false;
    out = read_u64_le(in.data + pos);
    pos += 8;
    return true;
  }
  bool read_bytes(size_t n, ByteSpan& out) {
    if (pos > in.size || n > in.size - pos) return false;
    out = ByteSpan{in.data == nullptr ? nullptr : in.data + pos, n};
    pos += n;
    return true;
  }
  size_t remaining() const { return pos <= in.size ? in.size - pos : 0; }
};

uint32_t crc32c_update(uint32_t crc, const uint8_t* data, size_t size) {
  for (size_t i = 0; i < size; ++i) {
    crc ^= data[i];
    for (int b = 0; b < 8; ++b) {
      const uint32_t mask = 0u - (crc & 1u);
      crc = (crc >> 1) ^ (0x82F63B78u & mask);
    }
  }
  return crc;
}

uint32_t crc32_ieee_update(uint32_t crc, const uint8_t* data, size_t size) {
  for (size_t i = 0; i < size; ++i) {
    crc ^= data[i];
    for (int b = 0; b < 8; ++b) {
      const uint32_t mask = 0u - (crc & 1u);
      crc = (crc >> 1) ^ (0xEDB88320u & mask);
    }
  }
  return crc;
}

bool align_up_size(size_t& value, size_t alignment) {
  if (alignment == 0 || (alignment & (alignment - 1)) != 0) return false;
  const size_t rem = value % alignment;
  if (rem == 0) return true;
  const size_t add = alignment - rem;
  if (value > std::numeric_limits<size_t>::max() - add) return false;
  value += add;
  return true;
}

void pad_vector(std::vector<uint8_t>& v, size_t alignment) {
  while ((v.size() % alignment) != 0) v.push_back(0);
}

// ---------------------------------------------------------------------------
// String pool
// ---------------------------------------------------------------------------

void collect_named_strings(const std::vector<NamedAttribute>& attrs,
                           std::set<std::string>& strings) {
  for (const NamedAttribute& attr : attrs) {
    strings.insert(attr.name);
    if (attr.value.type == AttrType::String) {
      strings.insert(attr.value.string_value);
    }
  }
}

struct StringPool {
  std::vector<std::string> ordered;
  std::vector<uint32_t> offsets;
  std::vector<uint32_t> lengths;
  std::vector<uint8_t> data;
  std::map<std::string, std::pair<uint32_t, uint32_t>> index;
};

bool build_string_pool(const Graph& graph, StringPool& pool,
                       std::string* error) {
  std::set<std::string> strings;
  for (const Node& node : graph.nodes) {
    strings.insert(node.name);
    collect_named_strings(node.attributes, strings);
  }
  for (const SubgraphRef& ref : graph.subgraphs) strings.insert(ref.name);
  collect_named_strings(graph.attributes, strings);
  collect_named_strings(graph.metadata, strings);

  uint64_t cursor = 0;
  for (const std::string& s : strings) {
    if (s.size() > std::numeric_limits<uint32_t>::max()) {
      return fail(error, "string exceeds uint32 length");
    }
    const uint64_t len = static_cast<uint64_t>(s.size());
    if (cursor + len > std::numeric_limits<uint32_t>::max()) {
      return fail(error, "string pool data exceeds uint32 size");
    }
    const uint32_t off = static_cast<uint32_t>(cursor);
    const uint32_t l = static_cast<uint32_t>(len);
    pool.ordered.push_back(s);
    pool.offsets.push_back(off);
    pool.lengths.push_back(l);
    pool.index.emplace(s, std::make_pair(off, l));
    if (!s.empty()) {
      pool.data.insert(pool.data.end(), s.begin(), s.end());
    }
    cursor += len;
  }
  return true;
}

bool pool_lookup(const StringPool& pool, const std::string& s, uint32_t& off,
                 uint32_t& len) {
  auto it = pool.index.find(s);
  if (it == pool.index.end()) return false;
  off = it->second.first;
  len = it->second.second;
  return true;
}

// ---------------------------------------------------------------------------
// Op table encoding / decoding
// ---------------------------------------------------------------------------

bool encode_op_table(const OpRegistry& registry, std::vector<uint8_t>& out,
                     uint32_t& op_count, std::string* error) {
  out.clear();
  const std::vector<OpDesc> ops = registry.sorted_ops();
  if (!to_u32(ops.size(), op_count)) {
    return fail(error, "op table count exceeds uint32");
  }
  append_u32_le(out, op_count);
  for (const OpDesc& op : ops) {
    uint32_t name_len = 0;
    if (!to_u32(op.name.size(), name_len)) {
      return fail(error, "op name exceeds uint32 length");
    }
    append_u32_le(out, op.id);
    append_u16_le(out, op.min_arity);
    append_u16_le(out, op.max_arity);
    append_u32_le(out, name_len);
    out.insert(out.end(), op.name.begin(), op.name.end());
    uint32_t attr_count = 0;
    if (!to_u32(op.attrs.size(), attr_count)) {
      return fail(error, "op attribute schema count exceeds uint32");
    }
    append_u32_le(out, attr_count);
    for (const AttrSchema& schema : op.attrs) {
      uint32_t attr_name_len = 0;
      if (!to_u32(schema.name.size(), attr_name_len)) {
        return fail(error, "attribute schema name exceeds uint32 length");
      }
      if (schema.has_default) {
        if (!attribute_value_is_valid(schema.default_value, error)) {
          return false;
        }
        if (schema.default_value.type != schema.type) {
          return fail(error, "default value type mismatch");
        }
      }
      append_u32_le(out, attr_name_len);
      out.insert(out.end(), schema.name.begin(), schema.name.end());
      out.push_back(static_cast<uint8_t>(schema.type));
      out.push_back(schema.required ? 1u : 0u);
      out.push_back(schema.has_default ? 1u : 0u);
      out.push_back(0);
      if (schema.has_default) {
        append_attr_value(out, schema.default_value);
      }
    }
  }
  return true;
}

bool decode_op_table(ByteSpan in, uint32_t expected_count,
                     OpRegistry& registry, std::string* error) {
  registry = OpRegistry();
  Reader r{in, 0};
  uint32_t count = 0;
  if (!r.read_u32(count)) return fail(error, "truncated op table count");
  if (count != expected_count) {
    return fail(error, "op table count does not match GraphMeta");
  }
  if (static_cast<uint64_t>(count) > static_cast<uint64_t>(in.size / 16) + 1) {
    return fail(error, "op table count exceeds section bounds");
  }
  for (uint32_t i = 0; i < count; ++i) {
    uint32_t id = 0;
    uint16_t min_arity = 0;
    uint16_t max_arity = 0;
    uint32_t name_len = 0;
    ByteSpan name_span;
    if (!r.read_u32(id) || !r.read_u16(min_arity) ||
        !r.read_u16(max_arity) || !r.read_u32(name_len) ||
        !r.read_bytes(name_len, name_span)) {
      return fail(error, "truncated op table entry");
    }
    uint32_t attr_count = 0;
    if (!r.read_u32(attr_count)) {
      return fail(error, "truncated op attribute schema count");
    }
    if (static_cast<uint64_t>(attr_count) > r.remaining() / 8 + 1) {
      return fail(error, "op attribute schema count exceeds bounds");
    }
    std::vector<AttrSchema> attrs;
    attrs.reserve(attr_count);
    for (uint32_t j = 0; j < attr_count; ++j) {
      uint32_t attr_name_len = 0;
      ByteSpan attr_name_span;
      if (!r.read_u32(attr_name_len) ||
          !r.read_bytes(attr_name_len, attr_name_span)) {
        return fail(error, "truncated attribute schema name");
      }
      uint8_t type = 0;
      uint8_t required = 0;
      uint8_t has_default = 0;
      uint8_t reserved = 0;
      if (!r.read_u8(type) || !r.read_u8(required) ||
          !r.read_u8(has_default) || !r.read_u8(reserved)) {
        return fail(error, "truncated attribute schema flags");
      }
      if (type < 1 || type > 7) {
        return fail(error, "invalid attribute schema type");
      }
      if (required > 1 || has_default > 1 || reserved != 0) {
        return fail(error, "invalid attribute schema flags");
      }
      AttrSchema schema;
      schema.name = span_to_string(attr_name_span);
      schema.type = static_cast<AttrType>(type);
      schema.required = (required != 0);
      schema.has_default = (has_default != 0);
      if (schema.has_default) {
        size_t pos = r.pos;
        AttributeValue def;
        if (!decode_attr_value(in, pos, def, error)) return false;
        r.pos = pos;
        if (def.type != schema.type) {
          return fail(error, "attribute default type mismatch");
        }
        schema.default_value = std::move(def);
      }
      if (schema.required && schema.has_default) {
        return fail(error, "required attribute has a default");
      }
      attrs.push_back(std::move(schema));
    }
    OpDesc desc;
    desc.id = id;
    desc.name = span_to_string(name_span);
    desc.min_arity = min_arity;
    desc.max_arity = max_arity;
    desc.attrs = std::move(attrs);
    if (!registry.register_op(desc, error)) return false;
  }
  if (r.pos != in.size) {
    return fail(error, "trailing bytes in op table");
  }
  return true;
}

// ---------------------------------------------------------------------------
// Attribute raw blob encoding
// ---------------------------------------------------------------------------

bool encode_attr_raw(const AttributeValue& value, std::vector<uint8_t>& raw,
                     uint32_t& elem_count, std::string* error) {
  raw.clear();
  elem_count = 0;
  if (!attribute_value_is_valid(value, error)) return false;
  switch (value.type) {
    case AttrType::I64:
      append_i64_le(raw, value.i64_value);
      elem_count = 1;
      break;
    case AttrType::F64:
      append_u64_le(raw, double_bits(value.f64_value));
      elem_count = 1;
      break;
    case AttrType::Bool:
      raw.push_back(value.bool_value ? 1u : 0u);
      elem_count = 1;
      break;
    case AttrType::IntList:
      if (value.int_list.size() >
          std::numeric_limits<uint32_t>::max() / 8u) {
        return fail(error, "int-list attribute exceeds uint32 size");
      }
      elem_count = static_cast<uint32_t>(value.int_list.size());
      raw.reserve(value.int_list.size() * 8);
      for (int64_t v : value.int_list) append_i64_le(raw, v);
      break;
    case AttrType::FloatList:
      if (value.float_list.size() >
          std::numeric_limits<uint32_t>::max() / 8u) {
        return fail(error, "float-list attribute exceeds uint32 size");
      }
      elem_count = static_cast<uint32_t>(value.float_list.size());
      raw.reserve(value.float_list.size() * 8);
      for (double v : value.float_list) {
        append_u64_le(raw, double_bits(v));
      }
      break;
    case AttrType::Bytes:
      if (value.bytes_value.size() >
          std::numeric_limits<uint32_t>::max()) {
        return fail(error, "bytes attribute exceeds uint32 size");
      }
      elem_count = static_cast<uint32_t>(value.bytes_value.size());
      raw = value.bytes_value;
      break;
    case AttrType::String:
      return fail(error, "string attributes are stored in the string pool");
  }
  if (raw.size() > std::numeric_limits<uint32_t>::max()) {
    return fail(error, "attribute blob exceeds uint32 size");
  }
  return true;
}

// ---------------------------------------------------------------------------
// Decode implementation over a section view
// ---------------------------------------------------------------------------

bool decode_from_view(const GraphSectionsView& view, Graph& out_graph,
                      OpRegistry& out_registry, std::string* error) {
  Graph graph;
  OpRegistry registry;
  if (!decode_op_table(view.op_table, view.meta.op_count, registry, error)) {
    return false;
  }

  const size_t node_count = view.meta.node_count;
  const size_t edge_count = view.meta.edge_count;
  const size_t attr_count = view.meta.attr_count;

  std::vector<std::vector<EdgeId>> node_inputs(node_count);
  std::vector<std::pair<uint32_t, uint32_t>> node_attr_ranges(node_count);
  std::unordered_map<NodeId, size_t> node_index;
  node_index.reserve(node_count * 2 + 1);
  graph.nodes.reserve(node_count);

  for (size_t i = 0; i < node_count; ++i) {
    NodeRecordDisk rec{};
    if (!view.node_record(i, rec)) {
      return fail(error, "node record out of bounds");
    }
    if (rec.reserved0 != 0 || rec.reserved1 != 0 || rec.reserved2 != 0) {
      return fail(error, "node record has nonzero reserved field");
    }
    if (rec.id >= kMetadataOwner) {
      return fail(error, "node record uses reserved node id");
    }
    if (rec.op_id == kInvalidOpId) {
      return fail(error, "node record has op id 0");
    }
    if (!node_index.emplace(rec.id, i).second) {
      return fail(error, "duplicate node id in node table");
    }
    ByteSpan name_span;
    if (!view.string_span(rec.name_off, rec.name_len, name_span) ||
        !view.string_in_pool(rec.name_off, rec.name_len)) {
      return fail(error, "node name is not a valid string pool entry");
    }

    if (rec.input_edge_off > view.aux.size ||
        rec.input_edge_off % 4 != 0) {
      return fail(error, "invalid node input edge offset");
    }
    if (static_cast<uint64_t>(rec.input_edge_off) +
            static_cast<uint64_t>(rec.input_edge_count) * 4u >
        view.aux.size) {
      return fail(error, "node input edge list exceeds aux data");
    }
    std::vector<EdgeId> inputs;
    inputs.reserve(rec.input_edge_count);
    for (uint32_t j = 0; j < rec.input_edge_count; ++j) {
      const size_t p = static_cast<size_t>(rec.input_edge_off) +
                       static_cast<size_t>(j) * 4u;
      inputs.push_back(read_u32_le(view.aux.data + p));
    }

    if (rec.output_off > view.aux.size) {
      return fail(error, "invalid node output offset");
    }
    if (rec.output_count > 0 && rec.output_off % 8 != 0) {
      return fail(error, "node output table is not 8-byte aligned");
    }
    std::vector<TensorType> outputs;
    outputs.reserve(rec.output_count);
    size_t aux_pos = rec.output_off;
    for (uint32_t j = 0; j < rec.output_count; ++j) {
      if (aux_pos > view.aux.size || view.aux.size - aux_pos < 8) {
        return fail(error, "truncated output type record");
      }
      const uint32_t dtype = read_u32_le(view.aux.data + aux_pos);
      const uint32_t rank = read_u32_le(view.aux.data + aux_pos + 4);
      aux_pos += 8;
      if (!is_valid_dtype(dtype)) {
        return fail(error, "invalid output dtype");
      }
      if (static_cast<uint64_t>(rank) >
          static_cast<uint64_t>(view.aux.size - aux_pos) / 8u) {
        return fail(error, "output shape exceeds aux data");
      }
      TensorType tt;
      tt.dtype = dtype;
      tt.shape.reserve(rank);
      for (uint32_t r = 0; r < rank; ++r) {
        const int64_t dim = read_i64_le(view.aux.data + aux_pos);
        aux_pos += 8;
        if (dim < -1) {
          return fail(error, "invalid output shape dimension");
        }
        tt.shape.push_back(dim);
      }
      outputs.push_back(std::move(tt));
    }

    if (static_cast<uint64_t>(rec.attr_first) +
            static_cast<uint64_t>(rec.attr_count) >
        attr_count) {
      return fail(error, "node attribute range exceeds attribute table");
    }

    Node node;
    node.id = rec.id;
    node.op = rec.op_id;
    node.name = span_to_string(name_span);
    node_inputs[i] = inputs;
    node.input_edges = std::move(inputs);
    node.outputs = std::move(outputs);
    node.flags = rec.flags;
    node_attr_ranges[i] = std::make_pair(rec.attr_first, rec.attr_count);
    graph.nodes.push_back(std::move(node));
  }

  graph.edges.reserve(edge_count);
  std::unordered_map<EdgeId, size_t> edge_index;
  edge_index.reserve(edge_count * 2 + 1);
  std::unordered_map<NodeId, std::vector<EdgeId>> incoming;
  for (size_t i = 0; i < edge_count; ++i) {
    EdgeRecordDisk rec{};
    if (!view.edge_record(i, rec)) {
      return fail(error, "edge record out of bounds");
    }
    if (rec.id == kInvalidEdgeId) {
      return fail(error, "edge uses reserved id UINT32_MAX");
    }
    if (!edge_index.emplace(rec.id, i).second) {
      return fail(error, "duplicate edge id in edge table");
    }
    if (node_index.find(rec.src_node) == node_index.end()) {
      return fail(error, "edge references missing source node");
    }
    if (node_index.find(rec.dst_node) == node_index.end()) {
      return fail(error, "edge references missing destination node");
    }
    Edge edge;
    edge.id = rec.id;
    edge.src_node = rec.src_node;
    edge.src_port = rec.src_port;
    edge.dst_node = rec.dst_node;
    edge.dst_port = rec.dst_port;
    edge.flags = rec.flags;
    incoming[rec.dst_node].push_back(rec.id);
    graph.edges.push_back(edge);
  }

  for (size_t i = 0; i < node_count; ++i) {
    const NodeId id = graph.nodes[i].id;
    auto it = incoming.find(id);
    std::vector<EdgeId> derived;
    if (it != incoming.end()) derived = it->second;
    std::sort(derived.begin(), derived.end());
    std::vector<EdgeId>& listed = node_inputs[i];
    for (EdgeId eid : listed) {
      auto eit = edge_index.find(eid);
      if (eit == edge_index.end()) {
        return fail(error, "node input references missing edge");
      }
      if (graph.edges[eit->second].dst_node != id) {
        return fail(error, "node input edge does not target node");
      }
    }
    std::vector<EdgeId> listed_sorted = listed;
    std::sort(listed_sorted.begin(), listed_sorted.end());
    if (listed_sorted != derived) {
      return fail(error, "node input edge list mismatch");
    }
    graph.nodes[i].input_edges = std::move(listed_sorted);
  }

  auto read_node_id_array = [&](uint32_t offset, uint32_t count,
                                std::vector<NodeId>& dst,
                                const char* label) -> bool {
    if (offset > view.aux.size) {
      return fail(error, std::string(label) + " offset out of bounds");
    }
    if (count > 0) {
      if (offset % 4 != 0) {
        return fail(error, std::string(label) + " is not 4-byte aligned");
      }
      if (static_cast<uint64_t>(offset) +
              static_cast<uint64_t>(count) * 4u >
          view.aux.size) {
        return fail(error, std::string(label) + " exceeds aux data");
      }
    }
    dst.clear();
    dst.reserve(count);
    std::unordered_set<NodeId> seen;
    for (uint32_t i = 0; i < count; ++i) {
      const NodeId id = read_u32_le(
          view.aux.data + static_cast<size_t>(offset) +
          static_cast<size_t>(i) * 4u);
      if (node_index.find(id) == node_index.end()) {
        return fail(error, std::string(label) + " references missing node");
      }
      if (!seen.insert(id).second) {
        return fail(error, std::string(label) + " contains duplicate node");
      }
      dst.push_back(id);
    }
    return true;
  };
  if (!read_node_id_array(view.graph_input_offset, view.graph_input_count,
                          graph.inputs, "graph input")) {
    return false;
  }
  if (!read_node_id_array(view.graph_output_offset, view.graph_output_count,
                          graph.outputs, "graph output")) {
    return false;
  }

  struct ParsedAttr {
    uint32_t owner = 0;
    std::string name;
    AttributeValue value;
  };
  std::vector<ParsedAttr> parsed;
  parsed.reserve(attr_count);
  for (size_t i = 0; i < attr_count; ++i) {
    AttrRecordDisk rec{};
    if (!view.attr_record(i, rec)) {
      return fail(error, "attribute record out of bounds");
    }
    if (rec.flags != 0 || rec.reserved0 != 0 || rec.reserved1 != 0) {
      return fail(error, "attribute record has nonzero reserved field");
    }
    const bool node_owner =
        node_index.find(rec.owner_node) != node_index.end();
    const bool sentinel_owner = (rec.owner_node == kGraphAttributeOwner ||
                                 rec.owner_node == kMetadataOwner);
    if (!node_owner && !sentinel_owner) {
      return fail(error, "attribute record has unknown owner");
    }
    ByteSpan name_span;
    if (!view.string_span(rec.name_off, rec.name_len, name_span) ||
        !view.string_in_pool(rec.name_off, rec.name_len)) {
      return fail(error, "attribute name is not in string pool");
    }
    std::string attr_name = span_to_string(name_span);
    if (attr_name.empty()) {
      return fail(error, "attribute name is empty");
    }
    if (rec.type < 1 || rec.type > 7) {
      return fail(error, "attribute record has invalid type");
    }
    const AttrType type = static_cast<AttrType>(rec.type);
    AttributeValue value;
    value.type = type;

    switch (type) {
      case AttrType::I64: {
        if (rec.elem_count != 1 || rec.data_len != 8) {
          return fail(error, "invalid i64 attribute extent");
        }
        if (rec.data_off % 8 != 0) {
          return fail(error, "i64 attribute is not 8-byte aligned");
        }
        ByteSpan raw;
        if (!view.attr_raw_span(rec, raw)) {
          return fail(error, "i64 attribute data out of bounds");
        }
        value.i64_value = read_i64_le(raw.data);
        break;
      }
      case AttrType::F64: {
        if (rec.elem_count != 1 || rec.data_len != 8) {
          return fail(error, "invalid f64 attribute extent");
        }
        if (rec.data_off % 8 != 0) {
          return fail(error, "f64 attribute is not 8-byte aligned");
        }
        ByteSpan raw;
        if (!view.attr_raw_span(rec, raw)) {
          return fail(error, "f64 attribute data out of bounds");
        }
        value.f64_value = bits_double(read_u64_le(raw.data));
        break;
      }
      case AttrType::Bool: {
        if (rec.elem_count != 1 || rec.data_len != 1) {
          return fail(error, "invalid bool attribute extent");
        }
        ByteSpan raw;
        if (!view.attr_raw_span(rec, raw)) {
          return fail(error, "bool attribute data out of bounds");
        }
        if (raw.data[0] > 1) {
          return fail(error, "invalid bool attribute byte");
        }
        value.bool_value = (raw.data[0] != 0);
        break;
      }
      case AttrType::String: {
        if (rec.elem_count != rec.data_len) {
          return fail(error, "invalid string attribute extent");
        }
        ByteSpan raw;
        if (!view.attr_string_span(rec, raw) ||
            !view.string_in_pool(rec.data_off, rec.data_len)) {
          return fail(error, "string attribute is not a string pool entry");
        }
        value.string_value = span_to_string(raw);
        break;
      }
      case AttrType::IntList: {
        if (rec.data_off % 8 != 0) {
          return fail(error, "int-list attribute is not 8-byte aligned");
        }
        if (static_cast<uint64_t>(rec.elem_count) * 8u != rec.data_len) {
          return fail(error, "invalid int-list attribute extent");
        }
        ByteSpan raw;
        if (!view.attr_raw_span(rec, raw)) {
          return fail(error, "int-list attribute data out of bounds");
        }
        value.int_list.resize(rec.elem_count);
        for (uint32_t j = 0; j < rec.elem_count; ++j) {
          value.int_list[j] = read_i64_le(raw.data + static_cast<size_t>(j) * 8u);
        }
        break;
      }
      case AttrType::FloatList: {
        if (rec.data_off % 8 != 0) {
          return fail(error, "float-list attribute is not 8-byte aligned");
        }
        if (static_cast<uint64_t>(rec.elem_count) * 8u != rec.data_len) {
          return fail(error, "invalid float-list attribute extent");
        }
        ByteSpan raw;
        if (!view.attr_raw_span(rec, raw)) {
          return fail(error, "float-list attribute data out of bounds");
        }
        value.float_list.resize(rec.elem_count);
        for (uint32_t j = 0; j < rec.elem_count; ++j) {
          value.float_list[j] = bits_double(
              read_u64_le(raw.data + static_cast<size_t>(j) * 8u));
        }
        break;
      }
      case AttrType::Bytes: {
        if (rec.elem_count != rec.data_len) {
          return fail(error, "invalid bytes attribute extent");
        }
        if (rec.data_off % 8 != 0) {
          return fail(error, "bytes attribute is not 8-byte aligned");
        }
        ByteSpan raw;
        if (!view.attr_raw_span(rec, raw)) {
          return fail(error, "bytes attribute data out of bounds");
        }
        if (raw.size > 0) {
          value.bytes_value.assign(raw.data, raw.data + raw.size);
        }
        break;
      }
    }
    ParsedAttr pa;
    pa.owner = rec.owner_node;
    pa.name = std::move(attr_name);
    pa.value = std::move(value);
    parsed.push_back(std::move(pa));
  }

  std::vector<bool> covered(attr_count, false);
  for (size_t i = 0; i < node_count; ++i) {
    const uint32_t first = node_attr_ranges[i].first;
    const uint32_t count = node_attr_ranges[i].second;
    if (static_cast<uint64_t>(first) + count > parsed.size()) {
      return fail(error, "node attribute range out of bounds");
    }
    for (uint32_t j = 0; j < count; ++j) {
      const size_t idx = static_cast<size_t>(first) + j;
      if (covered[idx]) {
        return fail(error, "overlapping node attribute ranges");
      }
      if (parsed[idx].owner != graph.nodes[i].id) {
        return fail(error, "node attribute owner mismatch");
      }
      covered[idx] = true;
      NamedAttribute attr;
      attr.name = parsed[idx].name;
      attr.value = parsed[idx].value;
      graph.nodes[i].attributes.push_back(std::move(attr));
    }
  }
  for (size_t i = 0; i < parsed.size(); ++i) {
    const bool is_node_owner =
        node_index.find(parsed[i].owner) != node_index.end();
    if (is_node_owner) {
      if (!covered[i]) {
        return fail(error, "node attribute is not referenced by its node");
      }
    } else if (parsed[i].owner == kGraphAttributeOwner) {
      NamedAttribute attr;
      attr.name = parsed[i].name;
      attr.value = parsed[i].value;
      graph.attributes.push_back(std::move(attr));
    } else if (parsed[i].owner == kMetadataOwner) {
      NamedAttribute attr;
      attr.name = parsed[i].name;
      attr.value = parsed[i].value;
      graph.metadata.push_back(std::move(attr));
    } else {
      return fail(error, "attribute owner was not resolved");
    }
  }

  uint32_t subgraph_count = 0;
  if (!view.subgraph_count(subgraph_count) ||
      subgraph_count != view.meta.subgraph_count) {
    return fail(error, "subgraph count mismatch");
  }
  std::unordered_set<uint32_t> subgraph_ids;
  graph.subgraphs.reserve(subgraph_count);
  for (uint32_t i = 0; i < subgraph_count; ++i) {
    SubgraphRecordDisk rec{};
    if (!view.subgraph_record(i, rec)) {
      return fail(error, "subgraph record out of bounds");
    }
    if (!subgraph_ids.insert(rec.id).second) {
      return fail(error, "duplicate subgraph reference id");
    }
    if (node_index.find(rec.node) == node_index.end()) {
      return fail(error, "subgraph references missing node");
    }
    if (rec.entry != kInvalidNodeId &&
        node_index.find(rec.entry) == node_index.end()) {
      return fail(error, "subgraph references missing entry node");
    }
    ByteSpan name_span;
    if (!view.string_span(rec.name_off, rec.name_len, name_span) ||
        !view.string_in_pool(rec.name_off, rec.name_len)) {
      return fail(error, "subgraph name is not in string pool");
    }
    SubgraphRef ref;
    ref.id = rec.id;
    ref.node = rec.node;
    ref.entry = rec.entry;
    ref.flags = rec.flags;
    ref.name = span_to_string(name_span);
    graph.subgraphs.push_back(std::move(ref));
  }

  graph.flags = view.meta.flags;

  out_graph = std::move(graph);
  out_registry = std::move(registry);
  if (!graph_validate_with_ops(out_graph, out_registry, error)) return false;
  return true;
}

}  // namespace

// ---------------------------------------------------------------------------
// CRC API
// ---------------------------------------------------------------------------

uint32_t crc32c(ByteSpan data) {
  if (data.data == nullptr || data.size == 0) return 0;
  return crc32c_update(0xFFFFFFFFu, data.data, data.size) ^ 0xFFFFFFFFu;
}

uint32_t crc32c(const uint8_t* data, size_t size) {
  return crc32c(ByteSpan{data, size});
}

uint32_t crc32_ieee(ByteSpan data) {
  if (data.data == nullptr || data.size == 0) return 0;
  return crc32_ieee_update(0xFFFFFFFFu, data.data, data.size) ^ 0xFFFFFFFFu;
}

uint32_t crc32_ieee(const uint8_t* data, size_t size) {
  return crc32_ieee(ByteSpan{data, size});
}

// ---------------------------------------------------------------------------
// Zero-copy section view
// ---------------------------------------------------------------------------

bool GraphSectionsView::parse(const std::array<ByteSpan, 5>& sections,
                              GraphSectionsView& out, std::string* error) {
  out = GraphSectionsView{};
  const ByteSpan meta_bytes = sections[0];
  const ByteSpan node_bytes = sections[1];
  const ByteSpan edge_bytes = sections[2];
  const ByteSpan attr_bytes = sections[3];
  const ByteSpan attr_data_bytes = sections[4];

  if (meta_bytes.data == nullptr || meta_bytes.size != 32) {
    return fail(error, "GraphMeta section must be exactly 32 bytes");
  }
  out.meta_bytes = meta_bytes;
  out.meta.format_version = read_u32_le(meta_bytes.data + 0);
  out.meta.flags = read_u32_le(meta_bytes.data + 4);
  out.meta.node_count = read_u32_le(meta_bytes.data + 8);
  out.meta.edge_count = read_u32_le(meta_bytes.data + 12);
  out.meta.attr_count = read_u32_le(meta_bytes.data + 16);
  out.meta.attr_data_size = read_u32_le(meta_bytes.data + 20);
  out.meta.op_count = read_u32_le(meta_bytes.data + 24);
  out.meta.subgraph_count = read_u32_le(meta_bytes.data + 28);
  if (out.meta.format_version != kGraphFormatVersion) {
    return fail(error, "unsupported graph payload_format_version");
  }

  if (static_cast<uint64_t>(out.meta.node_count) * 56u != node_bytes.size) {
    return fail(error, "GraphNodes size does not match node_count");
  }
  if (static_cast<uint64_t>(out.meta.edge_count) * 24u != edge_bytes.size) {
    return fail(error, "GraphEdges size does not match edge_count");
  }
  if (static_cast<uint64_t>(out.meta.attr_count) * 40u != attr_bytes.size) {
    return fail(error, "GraphAttrs size does not match attr_count");
  }
  if (out.meta.attr_data_size != attr_data_bytes.size ||
      attr_data_bytes.size < kGraphAttrDataHeaderSize) {
    return fail(error, "GraphAttrData size does not match GraphMeta");
  }
  out.node_bytes = node_bytes;
  out.edge_bytes = edge_bytes;
  out.attr_bytes = attr_bytes;
  out.attr_data_bytes = attr_data_bytes;

  const uint8_t* h = attr_data_bytes.data;
  static const uint8_t kAttrMagic[8] = {'Q', 'G', 'R', 'A', '2', 0, 0, 0};
  if (std::memcmp(h, kAttrMagic, 8) != 0) {
    return fail(error, "bad GraphAttrData magic");
  }
  const uint32_t header_size = read_u32_le(h + 8);
  const uint32_t ext_flags = read_u32_le(h + 12);
  const uint32_t total_size = read_u32_le(h + 16);
  const uint32_t string_count = read_u32_le(h + 20);
  if (header_size != kGraphAttrDataHeaderSize) {
    return fail(error, "bad GraphAttrData header size");
  }
  if (ext_flags != 0) return fail(error, "unsupported GraphAttrData flags");
  if (total_size != attr_data_bytes.size) {
    return fail(error, "GraphAttrData total_size mismatch");
  }
  for (size_t i = 88; i < kGraphAttrDataHeaderSize; ++i) {
    if (h[i] != 0) return fail(error, "nonzero reserved GraphAttrData field");
  }

  const uint32_t aux_off = read_u32_le(h + 24);
  const uint32_t aux_size = read_u32_le(h + 28);
  const uint32_t attr_blob_off = read_u32_le(h + 32);
  const uint32_t attr_blob_size = read_u32_le(h + 36);
  const uint32_t str_off_off = read_u32_le(h + 40);
  const uint32_t str_off_size = read_u32_le(h + 44);
  const uint32_t str_data_off = read_u32_le(h + 48);
  const uint32_t str_data_size = read_u32_le(h + 52);
  const uint32_t op_off = read_u32_le(h + 56);
  const uint32_t op_size = read_u32_le(h + 60);
  const uint32_t sg_off = read_u32_le(h + 64);
  const uint32_t sg_size = read_u32_le(h + 68);
  const uint32_t gin_off = read_u32_le(h + 72);
  const uint32_t gin_count = read_u32_le(h + 76);
  const uint32_t gout_off = read_u32_le(h + 80);
  const uint32_t gout_count = read_u32_le(h + 84);

  auto region = [&](uint32_t off, uint32_t size, size_t alignment,
                    ByteSpan& span) -> bool {
    const uint64_t end = static_cast<uint64_t>(off) + size;
    if (end > attr_data_bytes.size) return false;
    if (size > 0) {
      if (off < kGraphAttrDataHeaderSize) return false;
      if (off % alignment != 0) return false;
    } else if (off > attr_data_bytes.size) {
      return false;
    }
    span = attr_data_bytes.subspan(off, size);
    return true;
  };

  if (!region(aux_off, aux_size, 8, out.aux) ||
      !region(attr_blob_off, attr_blob_size, 8, out.attr_blobs) ||
      !region(str_off_off, str_off_size, 8, out.string_offsets) ||
      !region(str_data_off, str_data_size, 8, out.string_data) ||
      !region(op_off, op_size, 8, out.op_table) ||
      !region(sg_off, sg_size, 8, out.subgraph_table)) {
    return fail(error, "GraphAttrData region out of bounds or misaligned");
  }
  if (op_size < 4) return fail(error, "op table too short");
  if (static_cast<uint64_t>(string_count) * 8u != str_off_size) {
    return fail(error, "string offset table size mismatch");
  }
  if (string_count == 0 && str_data_size != 0) {
    return fail(error, "string data present without string offsets");
  }

  uint64_t expected_off = 0;
  for (uint32_t i = 0; i < string_count; ++i) {
    const size_t p = static_cast<size_t>(i) * 8u;
    const uint32_t off = read_u32_le(out.string_offsets.data + p);
    const uint32_t len = read_u32_le(out.string_offsets.data + p + 4);
    if (static_cast<uint64_t>(off) != expected_off) {
      return fail(error, "string pool offsets are not contiguous");
    }
    if (static_cast<uint64_t>(off) + len > str_data_size) {
      return fail(error, "string pool entry out of bounds");
    }
    expected_off += len;
  }
  if (expected_off != str_data_size) {
    return fail(error, "string pool data size mismatch");
  }

  if (sg_size < 4) return fail(error, "subgraph table too short");
  const uint32_t sg_count = read_u32_le(out.subgraph_table.data);
  if (sg_count != out.meta.subgraph_count) {
    return fail(error, "subgraph table count does not match GraphMeta");
  }
  if (static_cast<uint64_t>(sg_count) * 24u + 4u != sg_size) {
    return fail(error, "subgraph table size mismatch");
  }

  out.graph_input_offset = gin_off;
  out.graph_input_count = gin_count;
  out.graph_output_offset = gout_off;
  out.graph_output_count = gout_count;
  out.attr_blob_start = attr_blob_off;
  out.string_count = string_count;
  return true;
}

bool GraphSectionsView::node_record(size_t index, NodeRecordDisk& out) const {
  if (index >= meta.node_count) return false;
  const size_t off = index * 56u;
  if (off + 56u > node_bytes.size) return false;
  const uint8_t* p = node_bytes.data + off;
  out.id = read_u32_le(p + 0);
  out.op_id = read_u32_le(p + 4);
  out.name_off = read_u32_le(p + 8);
  out.name_len = read_u32_le(p + 12);
  out.input_edge_off = read_u32_le(p + 16);
  out.input_edge_count = read_u32_le(p + 20);
  out.output_off = read_u32_le(p + 24);
  out.output_count = read_u32_le(p + 28);
  out.attr_first = read_u32_le(p + 32);
  out.attr_count = read_u32_le(p + 36);
  out.flags = read_u32_le(p + 40);
  out.reserved0 = read_u32_le(p + 44);
  out.reserved1 = read_u32_le(p + 48);
  out.reserved2 = read_u32_le(p + 52);
  return true;
}

bool GraphSectionsView::edge_record(size_t index, EdgeRecordDisk& out) const {
  if (index >= meta.edge_count) return false;
  const size_t off = index * 24u;
  if (off + 24u > edge_bytes.size) return false;
  const uint8_t* p = edge_bytes.data + off;
  out.id = read_u32_le(p + 0);
  out.src_node = read_u32_le(p + 4);
  out.src_port = read_u32_le(p + 8);
  out.dst_node = read_u32_le(p + 12);
  out.dst_port = read_u32_le(p + 16);
  out.flags = read_u32_le(p + 20);
  return true;
}

bool GraphSectionsView::attr_record(size_t index, AttrRecordDisk& out) const {
  if (index >= meta.attr_count) return false;
  const size_t off = index * 40u;
  if (off + 40u > attr_bytes.size) return false;
  const uint8_t* p = attr_bytes.data + off;
  out.owner_node = read_u32_le(p + 0);
  out.name_off = read_u32_le(p + 4);
  out.name_len = read_u32_le(p + 8);
  out.type = read_u32_le(p + 12);
  out.elem_count = read_u32_le(p + 16);
  out.data_off = read_u32_le(p + 20);
  out.data_len = read_u32_le(p + 24);
  out.flags = read_u32_le(p + 28);
  out.reserved0 = read_u32_le(p + 32);
  out.reserved1 = read_u32_le(p + 36);
  return true;
}

bool GraphSectionsView::subgraph_count(uint32_t& out) const {
  if (subgraph_table.data == nullptr || subgraph_table.size < 4) return false;
  out = read_u32_le(subgraph_table.data);
  return true;
}

bool GraphSectionsView::subgraph_record(size_t index,
                                        SubgraphRecordDisk& out) const {
  uint32_t count = 0;
  if (!subgraph_count(count) || index >= count) return false;
  const size_t off = 4u + index * 24u;
  if (off + 24u > subgraph_table.size) return false;
  const uint8_t* p = subgraph_table.data + off;
  out.id = read_u32_le(p + 0);
  out.node = read_u32_le(p + 4);
  out.entry = read_u32_le(p + 8);
  out.flags = read_u32_le(p + 12);
  out.name_off = read_u32_le(p + 16);
  out.name_len = read_u32_le(p + 20);
  return true;
}

bool GraphSectionsView::string_span(uint32_t off, uint32_t len,
                                    ByteSpan& out) const {
  if (static_cast<uint64_t>(off) + len > string_data.size) return false;
  out = string_data.subspan(off, len);
  return true;
}

bool GraphSectionsView::string_in_pool(uint32_t off, uint32_t len) const {
  if (static_cast<uint64_t>(off) + len > string_data.size) return false;
  for (uint32_t i = 0; i < string_count; ++i) {
    if (static_cast<uint64_t>(i) * 8u + 8u > string_offsets.size) return false;
    const uint8_t* p = string_offsets.data + static_cast<size_t>(i) * 8u;
    if (read_u32_le(p) == off && read_u32_le(p + 4) == len) return true;
  }
  return false;
}

bool GraphSectionsView::node_name(size_t index, ByteSpan& out) const {
  NodeRecordDisk rec{};
  if (!node_record(index, rec)) return false;
  return string_span(rec.name_off, rec.name_len, out);
}

bool GraphSectionsView::attr_raw_span(const AttrRecordDisk& rec,
                                      ByteSpan& out) const {
  if (rec.type < 1 || rec.type > 7) return false;
  if (rec.type == static_cast<uint32_t>(AttrType::String)) return false;
  if (rec.data_off < attr_blob_start) return false;
  const uint64_t start = rec.data_off;
  const uint64_t end = start + rec.data_len;
  const uint64_t blob_end =
      static_cast<uint64_t>(attr_blob_start) + attr_blobs.size;
  if (end > blob_end) return false;
  out = attr_blobs.subspan(static_cast<size_t>(start - attr_blob_start),
                           rec.data_len);
  return true;
}

bool GraphSectionsView::attr_string_span(const AttrRecordDisk& rec,
                                         ByteSpan& out) const {
  if (rec.type != static_cast<uint32_t>(AttrType::String)) return false;
  return string_span(rec.data_off, rec.data_len, out);
}

bool GraphSectionsView::attr_i64_view(size_t attr_index, const int64_t*& data,
                                      size_t& count) const {
  if (!host_is_little_endian()) return false;
  AttrRecordDisk rec{};
  if (!attr_record(attr_index, rec)) return false;
  if (rec.data_off % 8 != 0) return false;
  if (rec.type == static_cast<uint32_t>(AttrType::I64)) {
    if (rec.elem_count != 1 || rec.data_len != 8) return false;
    count = 1;
  } else if (rec.type == static_cast<uint32_t>(AttrType::IntList)) {
    if (static_cast<uint64_t>(rec.elem_count) * 8u != rec.data_len) return false;
    count = rec.elem_count;
  } else {
    return false;
  }
  ByteSpan raw;
  if (!attr_raw_span(rec, raw)) return false;
  if (count > 0 &&
      reinterpret_cast<uintptr_t>(raw.data) % alignof(int64_t) != 0) {
    return false;
  }
  data = reinterpret_cast<const int64_t*>(raw.data);
  return true;
}

bool GraphSectionsView::attr_f64_view(size_t attr_index, const double*& data,
                                      size_t& count) const {
  if (!host_is_little_endian()) return false;
  AttrRecordDisk rec{};
  if (!attr_record(attr_index, rec)) return false;
  if (rec.data_off % 8 != 0) return false;
  if (rec.type == static_cast<uint32_t>(AttrType::F64)) {
    if (rec.elem_count != 1 || rec.data_len != 8) return false;
    count = 1;
  } else if (rec.type == static_cast<uint32_t>(AttrType::FloatList)) {
    if (static_cast<uint64_t>(rec.elem_count) * 8u != rec.data_len) return false;
    count = rec.elem_count;
  } else {
    return false;
  }
  ByteSpan raw;
  if (!attr_raw_span(rec, raw)) return false;
  if (count > 0 &&
      reinterpret_cast<uintptr_t>(raw.data) % alignof(double) != 0) {
    return false;
  }
  data = reinterpret_cast<const double*>(raw.data);
  return true;
}

// ---------------------------------------------------------------------------
// Encoding into sections
// ---------------------------------------------------------------------------

bool encode_graph_sections(const Graph& graph, const OpRegistry& registry,
                           EncodedGraphSections& out, std::string* error) {
  if (!graph_validate_with_ops(graph, registry, error)) return false;

  StringPool pool;
  if (!build_string_pool(graph, pool, error)) return false;
  if (pool.ordered.size() >
      static_cast<size_t>(std::numeric_limits<uint32_t>::max()) / 8u) {
    return fail(error, "string pool entry count exceeds uint32 limits");
  }

  std::vector<size_t> node_order(graph.nodes.size());
  for (size_t i = 0; i < node_order.size(); ++i) node_order[i] = i;
  std::sort(node_order.begin(), node_order.end(), [&](size_t a, size_t b) {
    return graph.nodes[a].id < graph.nodes[b].id;
  });

  std::vector<size_t> edge_order(graph.edges.size());
  for (size_t i = 0; i < edge_order.size(); ++i) edge_order[i] = i;
  std::sort(edge_order.begin(), edge_order.end(), [&](size_t a, size_t b) {
    return graph.edges[a].id < graph.edges[b].id;
  });

  std::unordered_map<NodeId, std::vector<EdgeId>> incoming;
  for (const Edge& e : graph.edges) incoming[e.dst_node].push_back(e.id);
  for (auto& kv : incoming) {
    std::sort(kv.second.begin(), kv.second.end());
  }

  struct NodeAuxInfo {
    uint32_t input_off = 0;
    uint32_t input_count = 0;
    uint32_t output_off = 0;
    uint32_t output_count = 0;
  };
  std::vector<NodeAuxInfo> node_aux(node_order.size());
  std::vector<uint8_t> aux;
  for (size_t k = 0; k < node_order.size(); ++k) {
    const Node& node = graph.nodes[node_order[k]];
    NodeAuxInfo info;
    if (!to_u32(aux.size(), info.input_off)) {
      return fail(error, "aux region exceeds uint32 size");
    }
    auto it = incoming.find(node.id);
    if (it != incoming.end()) {
      if (!to_u32(it->second.size(), info.input_count)) {
        return fail(error, "node input edge count exceeds uint32");
      }
      for (EdgeId eid : it->second) append_u32_le(aux, eid);
    }
    pad_vector(aux, 8);
    if (!to_u32(aux.size(), info.output_off)) {
      return fail(error, "aux region exceeds uint32 size");
    }
    if (!to_u32(node.outputs.size(), info.output_count)) {
      return fail(error, "node output count exceeds uint32");
    }
    for (const TensorType& tt : node.outputs) {
      uint32_t rank = 0;
      if (!to_u32(tt.shape.size(), rank)) {
        return fail(error, "tensor shape rank exceeds uint32");
      }
      append_u32_le(aux, tt.dtype);
      append_u32_le(aux, rank);
      for (int64_t dim : tt.shape) append_i64_le(aux, dim);
    }
    if (aux.size() > std::numeric_limits<uint32_t>::max()) {
      return fail(error, "aux region exceeds uint32 size");
    }
    node_aux[k] = info;
  }
  pad_vector(aux, 4);
  uint32_t graph_input_offset = 0;
  uint32_t graph_input_count = 0;
  if (!to_u32(aux.size(), graph_input_offset)) {
    return fail(error, "aux region exceeds uint32 size");
  }
  if (!to_u32(graph.inputs.size(), graph_input_count)) {
    return fail(error, "graph input count exceeds uint32");
  }
  for (NodeId id : graph.inputs) append_u32_le(aux, id);
  pad_vector(aux, 4);
  uint32_t graph_output_offset = 0;
  uint32_t graph_output_count = 0;
  if (!to_u32(aux.size(), graph_output_offset)) {
    return fail(error, "aux region exceeds uint32 size");
  }
  if (!to_u32(graph.outputs.size(), graph_output_count)) {
    return fail(error, "graph output count exceeds uint32");
  }
  for (NodeId id : graph.outputs) append_u32_le(aux, id);
  if (aux.size() > std::numeric_limits<uint32_t>::max()) {
    return fail(error, "aux region exceeds uint32 size");
  }

  struct EncAttrEntry {
    uint32_t owner = 0;
    const NamedAttribute* attr = nullptr;
  };
  std::vector<EncAttrEntry> attr_entries;
  for (const Node& node : graph.nodes) {
    for (const NamedAttribute& attr : node.attributes) {
      attr_entries.push_back(EncAttrEntry{node.id, &attr});
    }
  }
  for (const NamedAttribute& attr : graph.attributes) {
    attr_entries.push_back(EncAttrEntry{kGraphAttributeOwner, &attr});
  }
  for (const NamedAttribute& attr : graph.metadata) {
    attr_entries.push_back(EncAttrEntry{kMetadataOwner, &attr});
  }
  std::sort(attr_entries.begin(), attr_entries.end(),
            [](const EncAttrEntry& a, const EncAttrEntry& b) {
              if (a.owner != b.owner) return a.owner < b.owner;
              return a.attr->name < b.attr->name;
            });
  uint32_t attr_count = 0;
  if (!to_u32(attr_entries.size(), attr_count)) {
    return fail(error, "attribute count exceeds uint32");
  }

  std::unordered_map<NodeId, std::pair<uint32_t, uint32_t>> owner_ranges;
  for (size_t i = 0; i < attr_entries.size(); ++i) {
    uint32_t idx = 0;
    if (!to_u32(i, idx)) {
      return fail(error, "attribute index exceeds uint32");
    }
    auto it = owner_ranges.find(attr_entries[i].owner);
    if (it == owner_ranges.end()) {
      owner_ranges.emplace(attr_entries[i].owner, std::make_pair(idx, 1u));
    } else {
      ++it->second.second;
    }
  }

  std::vector<uint8_t> attr_data(kGraphAttrDataHeaderSize, 0);
  attr_data.insert(attr_data.end(), aux.begin(), aux.end());

  auto pad_attr = [&]() { pad_vector(attr_data, 8); };
  pad_attr();
  uint32_t attr_blob_off = 0;
  if (!to_u32(attr_data.size(), attr_blob_off)) {
    return fail(error, "GraphAttrData exceeds uint32 size");
  }

  std::vector<AttrRecordDisk> attr_records;
  attr_records.reserve(attr_entries.size());
  for (const EncAttrEntry& entry : attr_entries) {
    const NamedAttribute& attr = *entry.attr;
    AttrRecordDisk rec{};
    rec.owner_node = entry.owner;
    if (!pool_lookup(pool, attr.name, rec.name_off, rec.name_len)) {
      return fail(error, "attribute name missing from string pool");
    }
    rec.type = static_cast<uint32_t>(attr.value.type);
    if (attr.value.type == AttrType::String) {
      if (!pool_lookup(pool, attr.value.string_value, rec.data_off,
                       rec.data_len)) {
        return fail(error, "string attribute value missing from string pool");
      }
      rec.elem_count = rec.data_len;
    } else {
      std::vector<uint8_t> raw;
      uint32_t elem_count = 0;
      if (!encode_attr_raw(attr.value, raw, elem_count, error)) return false;
      pad_attr();
      if (attr_data.size() > std::numeric_limits<uint32_t>::max()) {
        return fail(error, "GraphAttrData exceeds uint32 size");
      }
      rec.data_off = static_cast<uint32_t>(attr_data.size());
      if (!to_u32(raw.size(), rec.data_len)) {
        return fail(error, "attribute blob exceeds uint32 size");
      }
      rec.elem_count = elem_count;
      attr_data.insert(attr_data.end(), raw.begin(), raw.end());
    }
    rec.flags = 0;
    rec.reserved0 = 0;
    rec.reserved1 = 0;
    attr_records.push_back(rec);
  }
  uint32_t attr_blob_size = 0;
  if (attr_data.size() < attr_blob_off ||
      !to_u32(attr_data.size() - attr_blob_off, attr_blob_size)) {
    return fail(error, "attribute blob region exceeds uint32 size");
  }

  pad_attr();
  uint32_t str_offsets_off = 0;
  if (!to_u32(attr_data.size(), str_offsets_off)) {
    return fail(error, "GraphAttrData exceeds uint32 size");
  }
  for (size_t i = 0; i < pool.ordered.size(); ++i) {
    append_u32_le(attr_data, pool.offsets[i]);
    append_u32_le(attr_data, pool.lengths[i]);
  }
  uint32_t str_offsets_size = 0;
  if (!to_u32(pool.ordered.size() * 8u, str_offsets_size)) {
    return fail(error, "string offset table exceeds uint32 size");
  }

  pad_attr();
  uint32_t str_data_off = 0;
  if (!to_u32(attr_data.size(), str_data_off)) {
    return fail(error, "GraphAttrData exceeds uint32 size");
  }
  attr_data.insert(attr_data.end(), pool.data.begin(), pool.data.end());
  uint32_t str_data_size = 0;
  if (!to_u32(pool.data.size(), str_data_size)) {
    return fail(error, "string data exceeds uint32 size");
  }

  pad_attr();
  uint32_t op_off = 0;
  if (!to_u32(attr_data.size(), op_off)) {
    return fail(error, "GraphAttrData exceeds uint32 size");
  }
  std::vector<uint8_t> op_table_bytes;
  uint32_t op_count = 0;
  if (!encode_op_table(registry, op_table_bytes, op_count, error)) return false;
  uint32_t op_size = 0;
  if (!to_u32(op_table_bytes.size(), op_size)) {
    return fail(error, "op table exceeds uint32 size");
  }
  attr_data.insert(attr_data.end(), op_table_bytes.begin(),
                   op_table_bytes.end());

  pad_attr();
  uint32_t subgraph_off = 0;
  if (!to_u32(attr_data.size(), subgraph_off)) {
    return fail(error, "GraphAttrData exceeds uint32 size");
  }
  std::vector<const SubgraphRef*> subgraph_order;
  subgraph_order.reserve(graph.subgraphs.size());
  for (const SubgraphRef& ref : graph.subgraphs) subgraph_order.push_back(&ref);
  std::sort(subgraph_order.begin(), subgraph_order.end(),
            [](const SubgraphRef* a, const SubgraphRef* b) {
              return a->id < b->id;
            });
  std::vector<uint8_t> subgraph_bytes;
  uint32_t subgraph_count = 0;
  if (!to_u32(subgraph_order.size(), subgraph_count)) {
    return fail(error, "subgraph count exceeds uint32");
  }
  append_u32_le(subgraph_bytes, subgraph_count);
  for (const SubgraphRef* ref : subgraph_order) {
    uint32_t name_off = 0;
    uint32_t name_len = 0;
    if (!pool_lookup(pool, ref->name, name_off, name_len)) {
      return fail(error, "subgraph name missing from string pool");
    }
    append_u32_le(subgraph_bytes, ref->id);
    append_u32_le(subgraph_bytes, ref->node);
    append_u32_le(subgraph_bytes, ref->entry);
    append_u32_le(subgraph_bytes, ref->flags);
    append_u32_le(subgraph_bytes, name_off);
    append_u32_le(subgraph_bytes, name_len);
  }
  attr_data.insert(attr_data.end(), subgraph_bytes.begin(),
                   subgraph_bytes.end());
  uint32_t subgraph_size = 0;
  if (!to_u32(subgraph_bytes.size(), subgraph_size)) {
    return fail(error, "subgraph table exceeds uint32 size");
  }
  if (attr_data.size() > std::numeric_limits<uint32_t>::max()) {
    return fail(error, "GraphAttrData exceeds uint32 size");
  }
  const uint32_t attr_data_size = static_cast<uint32_t>(attr_data.size());

  uint32_t aux_off = 0;
  uint32_t aux_size = 0;
  if (!to_u32(kGraphAttrDataHeaderSize, aux_off) ||
      !to_u32(aux.size(), aux_size)) {
    return fail(error, "aux size exceeds uint32");
  }
  uint8_t* eh = attr_data.data();
  static const uint8_t kAttrMagic[8] = {'Q', 'G', 'R', 'A', '2', 0, 0, 0};
  std::memcpy(eh, kAttrMagic, 8);
  write_u32_le(eh + 8, static_cast<uint32_t>(kGraphAttrDataHeaderSize));
  write_u32_le(eh + 12, 0);
  write_u32_le(eh + 16, attr_data_size);
  write_u32_le(eh + 20, static_cast<uint32_t>(pool.ordered.size()));
  write_u32_le(eh + 24, aux_off);
  write_u32_le(eh + 28, aux_size);
  write_u32_le(eh + 32, attr_blob_off);
  write_u32_le(eh + 36, attr_blob_size);
  write_u32_le(eh + 40, str_offsets_off);
  write_u32_le(eh + 44, str_offsets_size);
  write_u32_le(eh + 48, str_data_off);
  write_u32_le(eh + 52, str_data_size);
  write_u32_le(eh + 56, op_off);
  write_u32_le(eh + 60, op_size);
  write_u32_le(eh + 64, subgraph_off);
  write_u32_le(eh + 68, subgraph_size);
  write_u32_le(eh + 72, graph_input_offset);
  write_u32_le(eh + 76, graph_input_count);
  write_u32_le(eh + 80, graph_output_offset);
  write_u32_le(eh + 84, graph_output_count);

  std::vector<uint8_t> node_bytes;
  node_bytes.reserve(graph.nodes.size() * 56u);
  for (size_t k = 0; k < node_order.size(); ++k) {
    const Node& node = graph.nodes[node_order[k]];
    const NodeAuxInfo& info = node_aux[k];
    uint32_t name_off = 0;
    uint32_t name_len = 0;
    if (!pool_lookup(pool, node.name, name_off, name_len)) {
      return fail(error, "node name missing from string pool");
    }
    uint32_t attr_first = 0;
    uint32_t node_attr_count = 0;
    auto ait = owner_ranges.find(node.id);
    if (ait != owner_ranges.end()) {
      attr_first = ait->second.first;
      node_attr_count = ait->second.second;
    }
    append_u32_le(node_bytes, node.id);
    append_u32_le(node_bytes, node.op);
    append_u32_le(node_bytes, name_off);
    append_u32_le(node_bytes, name_len);
    append_u32_le(node_bytes, info.input_off);
    append_u32_le(node_bytes, info.input_count);
    append_u32_le(node_bytes, info.output_off);
    append_u32_le(node_bytes, info.output_count);
    append_u32_le(node_bytes, attr_first);
    append_u32_le(node_bytes, node_attr_count);
    append_u32_le(node_bytes, node.flags);
    append_u32_le(node_bytes, 0);
    append_u32_le(node_bytes, 0);
    append_u32_le(node_bytes, 0);
  }

  std::vector<uint8_t> edge_bytes;
  edge_bytes.reserve(graph.edges.size() * 24u);
  for (size_t idx : edge_order) {
    const Edge& e = graph.edges[idx];
    append_u32_le(edge_bytes, e.id);
    append_u32_le(edge_bytes, e.src_node);
    append_u32_le(edge_bytes, e.src_port);
    append_u32_le(edge_bytes, e.dst_node);
    append_u32_le(edge_bytes, e.dst_port);
    append_u32_le(edge_bytes, e.flags);
  }

  std::vector<uint8_t> attr_bytes;
  attr_bytes.reserve(attr_records.size() * 40u);
  for (const AttrRecordDisk& rec : attr_records) {
    append_u32_le(attr_bytes, rec.owner_node);
    append_u32_le(attr_bytes, rec.name_off);
    append_u32_le(attr_bytes, rec.name_len);
    append_u32_le(attr_bytes, rec.type);
    append_u32_le(attr_bytes, rec.elem_count);
    append_u32_le(attr_bytes, rec.data_off);
    append_u32_le(attr_bytes, rec.data_len);
    append_u32_le(attr_bytes, rec.flags);
    append_u32_le(attr_bytes, rec.reserved0);
    append_u32_le(attr_bytes, rec.reserved1);
  }

  uint32_t node_count = 0;
  uint32_t edge_count = 0;
  if (!to_u32(graph.nodes.size(), node_count) ||
      !to_u32(graph.edges.size(), edge_count)) {
    return fail(error, "graph table count exceeds uint32");
  }
  std::vector<uint8_t> meta_bytes;
  meta_bytes.reserve(32);
  append_u32_le(meta_bytes, kGraphFormatVersion);
  append_u32_le(meta_bytes, graph.flags);
  append_u32_le(meta_bytes, node_count);
  append_u32_le(meta_bytes, edge_count);
  append_u32_le(meta_bytes, attr_count);
  append_u32_le(meta_bytes, attr_data_size);
  append_u32_le(meta_bytes, op_count);
  append_u32_le(meta_bytes, subgraph_count);

  const std::array<uint32_t, 5> ids = {
      kGraphSectionMeta, kGraphSectionNodes, kGraphSectionEdges,
      kGraphSectionAttrs, kGraphSectionAttrData};
  std::array<std::vector<uint8_t>*, 5> payloads = {
      &meta_bytes, &node_bytes, &edge_bytes, &attr_bytes, &attr_data};
  for (size_t i = 0; i < 5; ++i) {
    out[i].id = ids[i];
    out[i].payload_version = kGraphPayloadVersion;
    out[i].bytes = std::move(*payloads[i]);
    const ByteSpan span =
        ByteSpan{out[i].bytes.data(), out[i].bytes.size()};
    out[i].crc32c = crc32c(span);
    out[i].crc32 = crc32_ieee(span);
  }
  return true;
}

// ---------------------------------------------------------------------------
// Bundle encoding
// ---------------------------------------------------------------------------

bool encode_graph_bundle(const Graph& graph, const OpRegistry& registry,
                         std::vector<uint8_t>& out, std::string* error) {
  EncodedGraphSections sections;
  if (!encode_graph_sections(graph, registry, sections, error)) return false;

  std::vector<uint8_t> bytes(kGraphBundleHeaderSize, 0);
  std::array<uint64_t, 5> offsets{};
  std::array<uint64_t, 5> sizes{};
  std::array<uint32_t, 5> crcs{};
  size_t cursor = kGraphBundleHeaderSize;
  for (size_t i = 0; i < 5; ++i) {
    if (!align_up_size(cursor, 64)) {
      return fail(error, "bundle offset overflow");
    }
    if (bytes.size() < cursor) bytes.resize(cursor, 0);
    offsets[i] = cursor;
    sizes[i] = sections[i].bytes.size();
    crcs[i] = sections[i].crc32c;
    bytes.insert(bytes.end(), sections[i].bytes.begin(),
                 sections[i].bytes.end());
    cursor += sections[i].bytes.size();
  }
  if (!align_up_size(cursor, 64)) {
    return fail(error, "bundle size overflow");
  }
  bytes.resize(cursor, 0);
  const uint64_t total_size = static_cast<uint64_t>(bytes.size());
  const uint32_t body_crc =
      crc32c(ByteSpan{bytes.data() + kGraphBundleHeaderSize,
                      bytes.size() - kGraphBundleHeaderSize});

  uint8_t* h = bytes.data();
  static const uint8_t kMagic[8] = {'Q', 'G', 'R', 'P', 'H', '2', 0, 0};
  std::memcpy(h, kMagic, 8);
  h[8] = static_cast<uint8_t>(kGraphBundleVersionMajor & 0xFFu);
  h[9] = static_cast<uint8_t>((kGraphBundleVersionMajor >> 8) & 0xFFu);
  h[10] = static_cast<uint8_t>(kGraphBundleVersionMinor & 0xFFu);
  h[11] = static_cast<uint8_t>((kGraphBundleVersionMinor >> 8) & 0xFFu);
  write_u32_le(h + 12, static_cast<uint32_t>(kGraphBundleHeaderSize));
  write_u32_le(h + 16, 0);  // bundle header flags (reserved)
  write_u32_le(h + 20, 5);  // section count
  write_u32_le(h + 24, 0);  // reserved0
  write_u32_le(h + 28, 0);  // header_crc32c placeholder
  write_u64_le(h + 32, total_size);
  write_u32_le(h + 40, body_crc);
  write_u32_le(h + 44, 0);  // reserved1
  for (size_t i = 0; i < 5; ++i) {
    uint8_t* e = h + 48 + i * 24;
    write_u64_le(e + 0, offsets[i]);
    write_u64_le(e + 8, sizes[i]);
    write_u32_le(e + 16, crcs[i]);
    write_u32_le(e + 20, kGraphPayloadVersion);
  }
  const uint32_t header_crc = crc32c(ByteSpan{h, kGraphBundleHeaderSize});
  write_u32_le(h + 28, header_crc);
  out = std::move(bytes);
  return true;
}

// ---------------------------------------------------------------------------
// Bundle view parsing and public decode entry points
// ---------------------------------------------------------------------------

bool GraphBundleView::parse(ByteSpan input, GraphBundleView& out,
                            std::string* error) {
  out = GraphBundleView{};
  if (input.data == nullptr || input.size < kGraphBundleHeaderSize) {
    return fail(error, "graph bundle is shorter than its header");
  }
  static const uint8_t kMagic[8] = {'Q', 'G', 'R', 'P', 'H', '2', 0, 0};
  if (std::memcmp(input.data, kMagic, 8) != 0) {
    return fail(error, "bad graph bundle magic");
  }
  const uint16_t major = read_u16_le(input.data + 8);
  const uint16_t minor = read_u16_le(input.data + 10);
  if (major != kGraphBundleVersionMajor || minor != kGraphBundleVersionMinor) {
    return fail(error, "unsupported graph bundle version");
  }
  const uint32_t header_size = read_u32_le(input.data + 12);
  const uint32_t flags = read_u32_le(input.data + 16);
  const uint32_t section_count = read_u32_le(input.data + 20);
  const uint32_t reserved0 = read_u32_le(input.data + 24);
  const uint32_t header_crc = read_u32_le(input.data + 28);
  const uint64_t total_size = read_u64_le(input.data + 32);
  const uint32_t body_crc = read_u32_le(input.data + 40);
  const uint32_t reserved1 = read_u32_le(input.data + 44);
  if (header_size != kGraphBundleHeaderSize) {
    return fail(error, "bad graph bundle header_size");
  }
  if (flags != 0 || reserved0 != 0 || reserved1 != 0) {
    return fail(error, "nonzero reserved graph bundle header field");
  }
  if (section_count != 5) {
    return fail(error, "graph bundle must contain exactly 5 sections");
  }
  if (total_size != input.size) {
    return fail(error, "graph bundle total_size mismatch");
  }
  if (total_size > std::numeric_limits<uint32_t>::max()) {
    return fail(error, "graph bundle exceeds uint32 size limit");
  }
  if (total_size % 64 != 0) {
    return fail(error, "graph bundle total_size is not 64-byte aligned");
  }
  for (size_t i = 48 + 5 * 24; i < kGraphBundleHeaderSize; ++i) {
    if (input.data[i] != 0) {
      return fail(error, "nonzero reserved bytes in graph bundle header");
    }
  }

  std::array<uint8_t, kGraphBundleHeaderSize> hdr_copy{};
  std::memcpy(hdr_copy.data(), input.data, kGraphBundleHeaderSize);
  std::memset(hdr_copy.data() + 28, 0, 4);
  const uint32_t expect_header_crc = crc32c(hdr_copy.data(), hdr_copy.size());
  if (expect_header_crc != header_crc) {
    return fail(error, "graph bundle header CRC32C mismatch");
  }
  const uint32_t expect_body_crc =
      crc32c(input.data + kGraphBundleHeaderSize,
             input.size - kGraphBundleHeaderSize);
  if (expect_body_crc != body_crc) {
    return fail(error, "graph bundle body CRC32C mismatch");
  }

  std::array<uint64_t, 5> offsets{};
  std::array<uint64_t, 5> sizes{};
  for (size_t i = 0; i < 5; ++i) {
    const uint8_t* e = input.data + 48 + i * 24;
    offsets[i] = read_u64_le(e + 0);
    sizes[i] = read_u64_le(e + 8);
    out.section_crc32c[i] = read_u32_le(e + 16);
    const uint32_t payload_ver = read_u32_le(e + 20);
    if (payload_ver != kGraphPayloadVersion) {
      return fail(error, "unsupported graph section payload_version");
    }
  }

  uint64_t start = kGraphBundleHeaderSize;
  for (size_t i = 0; i < 5; ++i) {
    if (offsets[i] < kGraphBundleHeaderSize || offsets[i] % 64 != 0) {
      return fail(error, "graph section offset is invalid or misaligned");
    }
    if (offsets[i] < start) {
      return fail(error, "graph sections overlap or are out of order");
    }
    if (sizes[i] > total_size ||
        offsets[i] > total_size - sizes[i]) {
      return fail(error, "graph section exceeds bundle bounds");
    }
    for (uint64_t p = start; p < offsets[i]; ++p) {
      if (input.data[p] != 0) {
        return fail(error, "nonzero padding between graph sections");
      }
    }
    out.sections[i] = input.subspan(static_cast<size_t>(offsets[i]),
                                    static_cast<size_t>(sizes[i]));
    const uint32_t crc = crc32c(out.sections[i]);
    if (crc != out.section_crc32c[i]) {
      return fail(error, "graph section CRC32C mismatch");
    }
    start = offsets[i] + sizes[i];
  }
  for (uint64_t p = start; p < total_size; ++p) {
    if (input.data[p] != 0) {
      return fail(error, "nonzero padding after final graph section");
    }
  }

  if (!GraphSectionsView::parse(out.sections, out.parsed, error)) {
    return false;
  }
  out.raw = input;
  out.version_major = major;
  out.version_minor = minor;
  out.flags = flags;
  out.total_size = static_cast<uint32_t>(total_size);
  return true;
}

bool GraphBundleView::validate(std::string* error) const {
  Graph graph;
  OpRegistry registry;
  return decode_graph_bundle(raw, graph, registry, error);
}

bool decode_graph_sections(const std::array<ByteSpan, 5>& sections,
                           Graph& out_graph, OpRegistry& out_registry,
                           std::string* error) {
  GraphSectionsView view;
  if (!GraphSectionsView::parse(sections, view, error)) return false;
  return decode_from_view(view, out_graph, out_registry, error);
}

bool decode_graph_bundle(ByteSpan input, Graph& out_graph,
                         OpRegistry& out_registry, std::string* error) {
  GraphBundleView view;
  if (!GraphBundleView::parse(input, view, error)) return false;
  return decode_from_view(view.parsed, out_graph, out_registry, error);
}

}  // namespace graph
}  // namespace qbin
