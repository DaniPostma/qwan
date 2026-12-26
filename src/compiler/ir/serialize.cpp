#include "serialize.hpp"

#include <cstring>
#include <iomanip>
#include <limits>
#include <map>
#include <sstream>

namespace qwan {
namespace ir {

namespace {

std::string json_escape(const std::string& s) {
  std::ostringstream ss;
  ss << '"';
  for (unsigned char c : s) {
    switch (c) {
      case '"': ss << "\\\""; break;
      case '\\': ss << "\\\\"; break;
      case '\b': ss << "\\b"; break;
      case '\f': ss << "\\f"; break;
      case '\n': ss << "\\n"; break;
      case '\r': ss << "\\r"; break;
      case '\t': ss << "\\t"; break;
      default:
        if (c < 0x20) {
          ss << "\\u" << std::hex << std::setw(4) << std::setfill('0')
             << static_cast<int>(c) << std::dec;
        } else {
          ss << static_cast<char>(c);
        }
    }
  }
  ss << '"';
  return ss.str();
}

void dump_shape(std::ostringstream& ss, const std::vector<int64_t>& shape) {
  ss << '[';
  for (size_t i = 0; i < shape.size(); ++i) {
    if (i) ss << ',';
    ss << shape[i];
  }
  ss << ']';
}

std::string double_repr(double v) {
  std::ostringstream ss;
  ss << std::setprecision(17) << v;
  std::string s = ss.str();
  // JSON does not allow nan/inf literals; quote non-finite numbers.
  if (s == "nan" || s == "-nan" || s == "inf" || s == "-inf") {
    return json_escape("nonfinite:" + s);
  }
  return s;
}

void dump_attr(std::ostringstream& ss, const AttrValue& v) {
  if (std::holds_alternative<std::monostate>(v)) {
    ss << "null";
  } else if (auto p = std::get_if<int64_t>(&v)) {
    ss << *p;
  } else if (auto p = std::get_if<double>(&v)) {
    ss << double_repr(*p);
  } else if (auto p = std::get_if<bool>(&v)) {
    ss << (*p ? "true" : "false");
  } else if (auto p = std::get_if<std::string>(&v)) {
    ss << json_escape(*p);
  } else if (auto p = std::get_if<std::vector<int64_t>>(&v)) {
    ss << '[';
    for (size_t i = 0; i < p->size(); ++i) {
      if (i) ss << ',';
      ss << (*p)[i];
    }
    ss << ']';
  } else if (auto p = std::get_if<std::vector<double>>(&v)) {
    ss << '[';
    for (size_t i = 0; i < p->size(); ++i) {
      if (i) ss << ',';
      ss << double_repr((*p)[i]);
    }
    ss << ']';
  } else if (auto p = std::get_if<std::vector<std::string>>(&v)) {
    ss << '[';
    for (size_t i = 0; i < p->size(); ++i) {
      if (i) ss << ',';
      ss << json_escape((*p)[i]);
    }
    ss << ']';
  } else {
    ss << "null";
  }
}

void dump_attrs(std::ostringstream& ss, const AttrMap& attrs, int indent) {
  if (attrs.empty()) {
    ss << "{}";
    return;
  }
  ss << "{\n";
  size_t i = 0;
  for (const auto& kv : attrs) {
    ss << std::string(static_cast<size_t>(indent + 2), ' ')
       << json_escape(kv.first) << ": ";
    dump_attr(ss, kv.second);
    if (++i != attrs.size()) ss << ',';
    ss << '\n';
  }
  ss << std::string(static_cast<size_t>(indent), ' ') << '}';
}

void dump_type(std::ostringstream& ss, const TensorType& t) {
  ss << "{\"dtype\": " << json_escape(dtype_name(t.dtype))
     << ", \"shape\": ";
  dump_shape(ss, t.shape);
  ss << ", \"device\": " << json_escape(t.device) << "}";
}

void dump_loc(std::ostringstream& ss, const SourceLoc& loc) {
  ss << "{\"file\": " << json_escape(loc.file)
     << ", \"line\": " << loc.line << ", \"column\": " << loc.column << "}";
}

std::string hex_bytes(const std::vector<uint8_t>& data, size_t max_bytes) {
  static const char* kHex = "0123456789abcdef";
  size_t n = data.size() < max_bytes ? data.size() : max_bytes;
  std::string out;
  out.reserve(n * 2);
  for (size_t i = 0; i < n; ++i) {
    out.push_back(kHex[(data[i] >> 4) & 0xF]);
    out.push_back(kHex[data[i] & 0xF]);
  }
  return out;
}

// ---------------------------------------------------------------------------
// Binary writer / reader
// ---------------------------------------------------------------------------
class Writer {
 public:
  std::vector<uint8_t> buf;
  void u8(uint8_t v) { buf.push_back(v); }
  void u16(uint16_t v) {
    buf.push_back(static_cast<uint8_t>(v & 0xFF));
    buf.push_back(static_cast<uint8_t>((v >> 8) & 0xFF));
  }
  void u32(uint32_t v) {
    for (int i = 0; i < 4; ++i)
      buf.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFF));
  }
  void u64(uint64_t v) {
    for (int i = 0; i < 8; ++i)
      buf.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFF));
  }
  void i64(int64_t v) { u64(static_cast<uint64_t>(v)); }
  void f64(double v) {
    uint64_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    u64(bits);
  }
  void str(const std::string& s) {
    size_t len = s.size() > 0xFFFFFFFFu ? 0xFFFFFFFFu : s.size();
    u32(static_cast<uint32_t>(len));
    buf.insert(buf.end(), s.begin(),
               s.begin() + static_cast<std::string::difference_type>(len));
  }
  void bytes(const std::vector<uint8_t>& d) {
    u64(static_cast<uint64_t>(d.size()));
    buf.insert(buf.end(), d.begin(), d.end());
  }
  void type(const TensorType& t) {
    u16(static_cast<uint16_t>(t.dtype));
    u32(static_cast<uint32_t>(t.shape.size()));
    for (int64_t d : t.shape) i64(d);
    str(t.device);
  }
  void attrs(const AttrMap& m) {
    u32(static_cast<uint32_t>(m.size()));
    for (const auto& kv : m) {
      str(kv.first);
      const AttrValue& v = kv.second;
      if (std::holds_alternative<std::monostate>(v)) {
        u8(0);
      } else if (auto p = std::get_if<int64_t>(&v)) {
        u8(1);
        i64(*p);
      } else if (auto p = std::get_if<double>(&v)) {
        u8(2);
        f64(*p);
      } else if (auto p = std::get_if<bool>(&v)) {
        u8(3);
        u8(*p ? 1 : 0);
      } else if (auto p = std::get_if<std::string>(&v)) {
        u8(4);
        str(*p);
      } else if (auto p = std::get_if<std::vector<int64_t>>(&v)) {
        u8(5);
        u32(static_cast<uint32_t>(p->size()));
        for (int64_t x : *p) i64(x);
      } else if (auto p = std::get_if<std::vector<double>>(&v)) {
        u8(6);
        u32(static_cast<uint32_t>(p->size()));
        for (double x : *p) f64(x);
      } else if (auto p = std::get_if<std::vector<std::string>>(&v)) {
        u8(7);
        u32(static_cast<uint32_t>(p->size()));
        for (const auto& x : *p) str(x);
      } else {
        u8(0);
      }
    }
  }
};

class Reader {
 public:
  Reader(const uint8_t* data, size_t size) : data_(data), size_(size) {}
  size_t pos = 0;
  bool ok = true;

  size_t remaining() const { return pos <= size_ ? size_ - pos : 0; }
  bool need(size_t n) const { return n <= remaining(); }
  bool read_u8(uint8_t& v) {
    if (!need(1)) {
      ok = false;
      return false;
    }
    v = data_[pos++];
    return true;
  }
  bool read_u16(uint16_t& v) {
    if (!need(2)) {
      ok = false;
      return false;
    }
    v = static_cast<uint16_t>(data_[pos]) |
        (static_cast<uint16_t>(data_[pos + 1]) << 8);
    pos += 2;
    return true;
  }
  bool read_u32(uint32_t& v) {
    if (!need(4)) {
      ok = false;
      return false;
    }
    v = 0;
    for (int i = 0; i < 4; ++i)
      v |= static_cast<uint32_t>(data_[pos + i]) << (8 * i);
    pos += 4;
    return true;
  }
  bool read_u64(uint64_t& v) {
    if (!need(8)) {
      ok = false;
      return false;
    }
    v = 0;
    for (int i = 0; i < 8; ++i)
      v |= static_cast<uint64_t>(data_[pos + i]) << (8 * i);
    pos += 8;
    return true;
  }
  bool read_i64(int64_t& v) {
    uint64_t u = 0;
    if (!read_u64(u)) return false;
    v = static_cast<int64_t>(u);
    return true;
  }
  bool read_f64(double& v) {
    uint64_t bits = 0;
    if (!read_u64(bits)) return false;
    std::memcpy(&v, &bits, sizeof(v));
    return true;
  }
  bool read_count(uint32_t& c) {
    if (!read_u32(c)) return false;
    if (c > (1u << 24)) {
      ok = false;
      return false;
    }
    return true;
  }
  bool read_str(std::string& s) {
    uint32_t len = 0;
    if (!read_u32(len)) return false;
    if (!need(len)) {
      ok = false;
      return false;
    }
    s.assign(reinterpret_cast<const char*>(data_ + pos), len);
    pos += len;
    return true;
  }
  bool read_bytes(std::vector<uint8_t>& out) {
    uint64_t len = 0;
    if (!read_u64(len)) return false;
    if (len > static_cast<uint64_t>(remaining())) {
      ok = false;
      return false;
    }
    out.assign(data_ + pos, data_ + pos + static_cast<size_t>(len));
    pos += static_cast<size_t>(len);
    return true;
  }
  bool read_type(TensorType& t) {
    uint16_t dt = 0;
    if (!read_u16(dt)) return false;
    if (dt > static_cast<uint16_t>(DType::BOOL)) {
      ok = false;
      return false;
    }
    t.dtype = static_cast<DType>(dt);
    uint32_t n = 0;
    if (!read_count(n)) return false;
    t.shape.clear();
    t.shape.reserve(n);
    for (uint32_t i = 0; i < n; ++i) {
      int64_t d = 0;
      if (!read_i64(d)) return false;
      t.shape.push_back(d);
    }
    return read_str(t.device);
  }
  bool read_attrs(AttrMap& m) {
    uint32_t count = 0;
    if (!read_count(count)) return false;
    for (uint32_t i = 0; i < count; ++i) {
      std::string key;
      uint8_t tag = 0;
      if (!read_str(key)) return false;
      if (!read_u8(tag)) return false;
      AttrValue val;
      if (tag == 0) {
        val = AttrValue(std::monostate{});
      } else if (tag == 1) {
        int64_t x = 0;
        if (!read_i64(x)) return false;
        val = AttrValue(x);
      } else if (tag == 2) {
        double x = 0;
        if (!read_f64(x)) return false;
        val = AttrValue(x);
      } else if (tag == 3) {
        uint8_t b = 0;
        if (!read_u8(b)) return false;
        val = AttrValue(b != 0);
      } else if (tag == 4) {
        std::string s;
        if (!read_str(s)) return false;
        val = AttrValue(std::move(s));
      } else if (tag == 5) {
        uint32_t n = 0;
        if (!read_count(n)) return false;
        std::vector<int64_t> xs;
        xs.reserve(n);
        for (uint32_t j = 0; j < n; ++j) {
          int64_t x = 0;
          if (!read_i64(x)) return false;
          xs.push_back(x);
        }
        val = AttrValue(std::move(xs));
      } else if (tag == 6) {
        uint32_t n = 0;
        if (!read_count(n)) return false;
        std::vector<double> xs;
        xs.reserve(n);
        for (uint32_t j = 0; j < n; ++j) {
          double x = 0;
          if (!read_f64(x)) return false;
          xs.push_back(x);
        }
        val = AttrValue(std::move(xs));
      } else if (tag == 7) {
        uint32_t n = 0;
        if (!read_count(n)) return false;
        std::vector<std::string> xs;
        xs.reserve(n);
        for (uint32_t j = 0; j < n; ++j) {
          std::string x;
          if (!read_str(x)) return false;
          xs.push_back(std::move(x));
        }
        val = AttrValue(std::move(xs));
      } else {
        ok = false;
        return false;
      }
      m[key] = std::move(val);
    }
    return true;
  }

 private:
  const uint8_t* data_;
  size_t size_;
};

}  // namespace

// ---------------------------------------------------------------------------
// Text dump
// ---------------------------------------------------------------------------
std::string dump_text(const IRGraph& g, const SerializeOptions& options) {
  std::ostringstream ss;
  ss << "{\n";
  ss << "  \"format\": \"qwan-ir-v1\",\n";
  ss << "  \"ir_version\": 1,\n";

  ss << "  \"metadata\": {";
  if (!g.metadata.empty()) ss << "\n";
  {
    size_t i = 0;
    for (const auto& kv : g.metadata) {
      ss << "    " << json_escape(kv.first) << ": "
         << json_escape(kv.second);
      if (++i != g.metadata.size()) ss << ',';
      ss << '\n';
    }
  }
  ss << (g.metadata.empty() ? "}" : "  }") << ",\n";

  auto dump_id_list = [&](const char* key, const std::vector<ValueId>& ids) {
    ss << "  \"" << key << "\": [";
    for (size_t i = 0; i < ids.size(); ++i) {
      if (i) ss << ", ";
      ss << ids[i];
    }
    ss << "]";
  };
  dump_id_list("inputs", g.inputs);
  ss << ",\n";
  dump_id_list("outputs", g.outputs);
  ss << ",\n";

  ss << "  \"constants\": [";
  if (!g.constants.entries().empty()) ss << "\n";
  {
    size_t i = 0;
    for (const auto& c : g.constants.entries()) {
      ss << "    {\"id\": " << c.id << ", \"name\": " << json_escape(c.name)
         << ", \"type\": ";
      dump_type(ss, c.type);
      ss << ", \"alignment\": " << c.alignment
         << ", \"bytes\": " << c.data.size();
      if (options.include_constant_data) {
        ss << ", \"data_hex\": "
           << json_escape(hex_bytes(c.data, options.max_constant_hex_bytes))
           << ", \"truncated\": "
           << (c.data.size() > options.max_constant_hex_bytes ? "true"
                                                              : "false");
      }
      ss << "}";
      if (++i != g.constants.entries().size()) ss << ',';
      ss << '\n';
    }
  }
  ss << (g.constants.entries().empty() ? "]" : "  ]") << ",\n";

  ss << "  \"values\": [";
  if (!g.values.empty()) ss << "\n";
  for (size_t i = 0; i < g.values.size(); ++i) {
    const IRValue& v = g.values[i];
    ss << "    {\"id\": " << v.id << ", \"name\": " << json_escape(v.name)
       << ", \"type\": ";
    dump_type(ss, v.type);
    ss << ", \"is_constant\": " << (v.is_constant ? "true" : "false")
       << ", \"constant_id\": " << v.constant_id
       << ", \"producer\": ";
    if (v.producer == kInvalidNode)
      ss << "null";
    else
      ss << v.producer;
    ss << ", \"loc\": ";
    dump_loc(ss, v.loc);
    ss << ", \"attrs\": ";
    dump_attrs(ss, v.attrs, 4);
    ss << "}";
    if (i + 1 != g.values.size()) ss << ',';
    ss << '\n';
  }
  ss << (g.values.empty() ? "]" : "  ]") << ",\n";

  ss << "  \"nodes\": [";
  if (!g.nodes.empty()) ss << "\n";
  for (size_t i = 0; i < g.nodes.size(); ++i) {
    const IRNode& n = g.nodes[i];
    ss << "    {\"id\": " << n.id << ", \"op\": " << json_escape(n.op)
       << ", \"name\": " << json_escape(n.name) << ", \"inputs\": [";
    for (size_t j = 0; j < n.inputs.size(); ++j) {
      if (j) ss << ", ";
      ss << n.inputs[j];
    }
    ss << "], \"outputs\": [";
    for (size_t j = 0; j < n.outputs.size(); ++j) {
      if (j) ss << ", ";
      ss << n.outputs[j];
    }
    ss << "], \"flags\": " << n.flags << ", \"loc\": ";
    dump_loc(ss, n.loc);
    ss << ", \"attrs\": ";
    dump_attrs(ss, n.attrs, 4);
    ss << "}";
    if (i + 1 != g.nodes.size()) ss << ',';
    ss << '\n';
  }
  ss << (g.nodes.empty() ? "]" : "  ]") << "\n";
  ss << "}\n";
  return ss.str();
}

// ---------------------------------------------------------------------------
// Binary pack / unpack
// ---------------------------------------------------------------------------
std::vector<uint8_t> pack_binary(const IRGraph& g) {
  Writer w;
  w.u8('Q');
  w.u8('I');
  w.u8('R');
  w.u8('1');
  w.u32(1);  // container version

  w.u32(static_cast<uint32_t>(g.metadata.size()));
  for (const auto& kv : g.metadata) {
    w.str(kv.first);
    w.str(kv.second);
  }

  w.u32(static_cast<uint32_t>(g.inputs.size()));
  for (ValueId id : g.inputs) w.u32(id);
  w.u32(static_cast<uint32_t>(g.outputs.size()));
  for (ValueId id : g.outputs) w.u32(id);

  const auto& consts = g.constants.entries();
  w.u32(static_cast<uint32_t>(consts.size()));
  for (const auto& c : consts) {
    w.u64(c.id);
    w.str(c.name);
    w.type(c.type);
    w.u32(c.alignment);
    w.bytes(c.data);
  }

  w.u32(static_cast<uint32_t>(g.values.size()));
  for (const auto& v : g.values) {
    w.u32(v.id);
    w.str(v.name);
    w.type(v.type);
    w.u8(v.is_constant ? 1 : 0);
    w.u64(v.constant_id);
    w.u32(v.producer);
    w.str(v.loc.file);
    w.u32(v.loc.line);
    w.u32(v.loc.column);
    w.attrs(v.attrs);
  }

  w.u32(static_cast<uint32_t>(g.nodes.size()));
  for (const auto& n : g.nodes) {
    w.u32(n.id);
    w.str(n.op);
    w.str(n.name);
    w.str(n.loc.file);
    w.u32(n.loc.line);
    w.u32(n.loc.column);
    w.u32(n.flags);
    w.u32(static_cast<uint32_t>(n.inputs.size()));
    for (ValueId id : n.inputs) w.u32(id);
    w.u32(static_cast<uint32_t>(n.outputs.size()));
    for (ValueId id : n.outputs) w.u32(id);
    w.attrs(n.attrs);
  }
  return w.buf;
}

bool unpack_binary(const uint8_t* data, size_t size, IRGraph& out,
                   std::string* error) {
  auto fail = [&](const std::string& msg) {
    if (error) *error = msg;
    return false;
  };
  if (!data || size < 8) return fail("truncated IR header");
  Reader r(data, size);
  uint8_t magic[4] = {0, 0, 0, 0};
  for (int i = 0; i < 4; ++i) r.read_u8(magic[i]);
  if (magic[0] != 'Q' || magic[1] != 'I' || magic[2] != 'R' || magic[3] != '1')
    return fail("bad IR magic");
  uint32_t version = 0;
  if (!r.read_u32(version)) return fail("truncated IR version");
  if (version != 1) return fail("unsupported IR container version");

  IRGraph g;

  uint32_t meta_count = 0;
  if (!r.read_count(meta_count)) return fail("bad metadata count");
  for (uint32_t i = 0; i < meta_count; ++i) {
    std::string k, v;
    if (!r.read_str(k) || !r.read_str(v)) return fail("truncated metadata");
    g.metadata[k] = v;
  }

  uint32_t in_count = 0;
  if (!r.read_count(in_count)) return fail("bad input count");
  for (uint32_t i = 0; i < in_count; ++i) {
    uint32_t id = 0;
    if (!r.read_u32(id)) return fail("truncated graph inputs");
    g.inputs.push_back(id);
  }
  uint32_t out_count = 0;
  if (!r.read_count(out_count)) return fail("bad output count");
  for (uint32_t i = 0; i < out_count; ++i) {
    uint32_t id = 0;
    if (!r.read_u32(id)) return fail("truncated graph outputs");
    g.outputs.push_back(id);
  }

  uint32_t const_count = 0;
  if (!r.read_count(const_count)) return fail("bad constant count");
  g.constants.entries().clear();
  g.constants.entries().reserve(const_count);
  for (uint32_t i = 0; i < const_count; ++i) {
    ConstantEntry c;
    if (!r.read_u64(c.id) || !r.read_str(c.name)) return fail("bad constant");
    if (!r.read_type(c.type)) return fail("bad constant type");
    if (!r.read_u32(c.alignment)) return fail("bad constant alignment");
    if (!r.read_bytes(c.data)) return fail("bad constant payload");
    g.constants.entries().push_back(std::move(c));
  }

  uint32_t value_count = 0;
  if (!r.read_count(value_count)) return fail("bad value count");
  g.values.reserve(value_count);
  for (uint32_t i = 0; i < value_count; ++i) {
    IRValue v;
    uint8_t is_const = 0;
    if (!r.read_u32(v.id) || !r.read_str(v.name)) return fail("bad value");
    if (!r.read_type(v.type)) return fail("bad value type");
    if (!r.read_u8(is_const)) return fail("bad value constant flag");
    v.is_constant = is_const != 0;
    if (!r.read_u64(v.constant_id) || !r.read_u32(v.producer))
      return fail("bad value constant/producer");
    if (!r.read_str(v.loc.file) || !r.read_u32(v.loc.line) ||
        !r.read_u32(v.loc.column))
      return fail("bad value location");
    if (!r.read_attrs(v.attrs)) return fail("bad value attrs");
    g.values.push_back(std::move(v));
  }

  uint32_t node_count = 0;
  if (!r.read_count(node_count)) return fail("bad node count");
  g.nodes.reserve(node_count);
  for (uint32_t i = 0; i < node_count; ++i) {
    IRNode n;
    if (!r.read_u32(n.id) || !r.read_str(n.op) || !r.read_str(n.name))
      return fail("bad node");
    if (!r.read_str(n.loc.file) || !r.read_u32(n.loc.line) ||
        !r.read_u32(n.loc.column))
      return fail("bad node location");
    if (!r.read_u32(n.flags)) return fail("bad node flags");
    uint32_t inc = 0, outc = 0;
    if (!r.read_count(inc)) return fail("bad node input count");
    n.inputs.reserve(inc);
    for (uint32_t j = 0; j < inc; ++j) {
      uint32_t id = 0;
      if (!r.read_u32(id)) return fail("truncated node inputs");
      n.inputs.push_back(id);
    }
    if (!r.read_count(outc)) return fail("bad node output count");
    n.outputs.reserve(outc);
    for (uint32_t j = 0; j < outc; ++j) {
      uint32_t id = 0;
      if (!r.read_u32(id)) return fail("truncated node outputs");
      n.outputs.push_back(id);
    }
    if (!r.read_attrs(n.attrs)) return fail("bad node attrs");
    g.nodes.push_back(std::move(n));
  }

  if (!r.ok) return fail("malformed IR binary");
  if (r.pos != size) return fail("trailing bytes after IR payload");
  out = std::move(g);
  return true;
}

bool unpack_binary(const std::vector<uint8_t>& data, IRGraph& out,
                   std::string* error) {
  return unpack_binary(data.empty() ? nullptr : data.data(), data.size(), out,
                       error);
}

// ---------------------------------------------------------------------------
// Qbin emission hook
// ---------------------------------------------------------------------------
bool emit_to_qbin_hook(QbinEmitHook& hook, const IRGraph& graph,
                       std::string* error) {
  QbinEmitInfo info;
  info.ir_version = 1;
  auto it = graph.metadata.find("module.name");
  if (it != graph.metadata.end()) info.graph_name = it->second;
  std::string local_err;
  bool ok = hook.emit_ir(graph, info, &local_err);
  if (!ok && error) *error = local_err.empty() ? "qbin hook failed" : local_err;
  return ok;
}

bool emit_to_qbin_callback(const IRGraph& graph,
                           const QbinEmitCallback& callback,
                           std::string* error) {
  if (!callback) {
    if (error) *error = "null qbin emit callback";
    return false;
  }
  QbinEmitInfo info;
  info.ir_version = 1;
  auto it = graph.metadata.find("module.name");
  if (it != graph.metadata.end()) info.graph_name = it->second;
  std::string local_err;
  bool ok = callback(graph, info, local_err);
  if (!ok && error) *error = local_err.empty() ? "qbin callback failed"
                                                : local_err;
  return ok;
}

}  // namespace ir
}  // namespace qwan
