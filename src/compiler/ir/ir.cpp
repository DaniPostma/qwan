#include "ir.hpp"

#include <algorithm>
#include <cstring>
#include <functional>
#include <iomanip>
#include <limits>
#include <queue>
#include <sstream>
#include <utility>

namespace qwan {
namespace ir {

// ---------------------------------------------------------------------------
// DType
// ---------------------------------------------------------------------------
const char* dtype_name(DType dt) {
  switch (dt) {
    case DType::UNKNOWN: return "unknown";
    case DType::F32: return "f32";
    case DType::F16: return "f16";
    case DType::BF16: return "bf16";
    case DType::I64: return "i64";
    case DType::I32: return "i32";
    case DType::I16: return "i16";
    case DType::I8: return "i8";
    case DType::U8: return "u8";
    case DType::BOOL: return "bool";
  }
  return "unknown";
}

DType dtype_from_string(const std::string& s) {
  if (s == "f32" || s == "float32" || s == "float") return DType::F32;
  if (s == "f16" || s == "float16" || s == "half") return DType::F16;
  if (s == "bf16" || s == "bfloat16") return DType::BF16;
  if (s == "i64" || s == "int64") return DType::I64;
  if (s == "i32" || s == "int32" || s == "int") return DType::I32;
  if (s == "i16" || s == "int16") return DType::I16;
  if (s == "i8" || s == "int8") return DType::I8;
  if (s == "u8" || s == "uint8") return DType::U8;
  if (s == "bool" || s == "b1") return DType::BOOL;
  return DType::UNKNOWN;
}

bool dtype_is_valid(DType dt) { return dt != DType::UNKNOWN; }

bool dtype_is_float(DType dt) {
  return dt == DType::F32 || dt == DType::F16 || dt == DType::BF16;
}

bool dtype_is_int(DType dt) {
  return dt == DType::I64 || dt == DType::I32 || dt == DType::I16 ||
         dt == DType::I8 || dt == DType::U8;
}

uint32_t dtype_size(DType dt) {
  switch (dt) {
    case DType::F32: return 4;
    case DType::F16: return 2;
    case DType::BF16: return 2;
    case DType::I64: return 8;
    case DType::I32: return 4;
    case DType::I16: return 2;
    case DType::I8: return 1;
    case DType::U8: return 1;
    case DType::BOOL: return 1;
    case DType::UNKNOWN: return 0;
  }
  return 0;
}

bool TensorType::has_dynamic_dim() const {
  for (int64_t d : shape) {
    if (d < 0) return true;
  }
  return false;
}

bool TensorType::is_fully_static() const {
  if (dtype == DType::UNKNOWN) return false;
  for (int64_t d : shape) {
    if (d < 0) return false;
  }
  return true;
}

int64_t TensorType::numel() const {
  int64_t n = 1;
  for (int64_t d : shape) {
    if (d < 0) return -1;
    if (d == 0) return 0;
    if (n > std::numeric_limits<int64_t>::max() / d) return -1;
    n *= d;
  }
  return n;
}

uint64_t TensorType::byte_size() const {
  if (dtype == DType::UNKNOWN) return 0;
  int64_t n = numel();
  if (n <= 0) return 0;
  uint64_t es = dtype_size(dtype);
  if (static_cast<uint64_t>(n) >
      std::numeric_limits<uint64_t>::max() / (es ? es : 1)) {
    return 0;
  }
  return static_cast<uint64_t>(n) * es;
}

std::string TensorType::str() const {
  std::ostringstream ss;
  ss << dtype_name(dtype) << "[";
  for (size_t i = 0; i < shape.size(); ++i) {
    if (i) ss << ",";
    ss << shape[i];
  }
  ss << "]";
  if (!device.empty()) ss << "@" << device;
  return ss.str();
}

bool types_compatible(const TensorType& a, const TensorType& b) {
  if (a.dtype != DType::UNKNOWN && b.dtype != DType::UNKNOWN &&
      a.dtype != b.dtype) {
    return false;
  }
  if (a.shape.size() != b.shape.size()) return false;
  for (size_t i = 0; i < a.shape.size(); ++i) {
    int64_t da = a.shape[i];
    int64_t db = b.shape[i];
    if (da >= 0 && db >= 0 && da != db) return false;
  }
  return true;
}

bool merge_types(const TensorType& a, const TensorType& b, TensorType& out) {
  if (!types_compatible(a, b)) return false;
  out = a;
  if (out.dtype == DType::UNKNOWN) out.dtype = b.dtype;
  for (size_t i = 0; i < out.shape.size(); ++i) {
    if (out.shape[i] < 0 && b.shape[i] >= 0) out.shape[i] = b.shape[i];
  }
  if (out.device.empty()) out.device = b.device;
  return true;
}

// ---------------------------------------------------------------------------
// Attributes
// ---------------------------------------------------------------------------
AttrValue attr_int(int64_t v) { return AttrValue(v); }
AttrValue attr_float(double v) { return AttrValue(v); }
AttrValue attr_bool(bool v) { return AttrValue(v); }
AttrValue attr_string(std::string v) { return AttrValue(std::move(v)); }
AttrValue attr_ints(std::vector<int64_t> v) { return AttrValue(std::move(v)); }
AttrValue attr_floats(std::vector<double> v) { return AttrValue(std::move(v)); }
AttrValue attr_strings(std::vector<std::string> v) {
  return AttrValue(std::move(v));
}

namespace {
const AttrValue* find_attr(const AttrMap& attrs, const std::string& key) {
  auto it = attrs.find(key);
  return it == attrs.end() ? nullptr : &it->second;
}
}  // namespace

bool attr_has(const AttrMap& attrs, const std::string& key) {
  return find_attr(attrs, key) != nullptr;
}
bool attr_is_int(const AttrMap& attrs, const std::string& key) {
  const AttrValue* v = find_attr(attrs, key);
  return v && std::holds_alternative<int64_t>(*v);
}
bool attr_is_float(const AttrMap& attrs, const std::string& key) {
  const AttrValue* v = find_attr(attrs, key);
  return v && std::holds_alternative<double>(*v);
}
bool attr_is_bool(const AttrMap& attrs, const std::string& key) {
  const AttrValue* v = find_attr(attrs, key);
  return v && std::holds_alternative<bool>(*v);
}
bool attr_is_string(const AttrMap& attrs, const std::string& key) {
  const AttrValue* v = find_attr(attrs, key);
  return v && std::holds_alternative<std::string>(*v);
}
bool attr_is_ints(const AttrMap& attrs, const std::string& key) {
  const AttrValue* v = find_attr(attrs, key);
  return v && std::holds_alternative<std::vector<int64_t>>(*v);
}
bool attr_is_floats(const AttrMap& attrs, const std::string& key) {
  const AttrValue* v = find_attr(attrs, key);
  return v && std::holds_alternative<std::vector<double>>(*v);
}
bool attr_is_strings(const AttrMap& attrs, const std::string& key) {
  const AttrValue* v = find_attr(attrs, key);
  return v && std::holds_alternative<std::vector<std::string>>(*v);
}

int64_t attr_get_int(const AttrMap& attrs, const std::string& key,
                     int64_t def) {
  const AttrValue* v = find_attr(attrs, key);
  if (!v) return def;
  if (auto p = std::get_if<int64_t>(v)) return *p;
  return def;
}
double attr_get_float(const AttrMap& attrs, const std::string& key,
                      double def) {
  const AttrValue* v = find_attr(attrs, key);
  if (!v) return def;
  if (auto p = std::get_if<double>(v)) return *p;
  if (auto p = std::get_if<int64_t>(v)) return static_cast<double>(*p);
  return def;
}
bool attr_get_bool(const AttrMap& attrs, const std::string& key, bool def) {
  const AttrValue* v = find_attr(attrs, key);
  if (!v) return def;
  if (auto p = std::get_if<bool>(v)) return *p;
  return def;
}
std::string attr_get_string(const AttrMap& attrs, const std::string& key,
                            const std::string& def) {
  const AttrValue* v = find_attr(attrs, key);
  if (!v) return def;
  if (auto p = std::get_if<std::string>(v)) return *p;
  return def;
}
std::vector<int64_t> attr_get_ints(const AttrMap& attrs,
                                   const std::string& key,
                                   const std::vector<int64_t>& def) {
  const AttrValue* v = find_attr(attrs, key);
  if (!v) return def;
  if (auto p = std::get_if<std::vector<int64_t>>(v)) return *p;
  return def;
}
std::vector<double> attr_get_floats(const AttrMap& attrs,
                                    const std::string& key,
                                    const std::vector<double>& def) {
  const AttrValue* v = find_attr(attrs, key);
  if (!v) return def;
  if (auto p = std::get_if<std::vector<double>>(v)) return *p;
  return def;
}
std::vector<std::string> attr_get_strings(
    const AttrMap& attrs, const std::string& key,
    const std::vector<std::string>& def) {
  const AttrValue* v = find_attr(attrs, key);
  if (!v) return def;
  if (auto p = std::get_if<std::vector<std::string>>(v)) return *p;
  return def;
}

const char* attr_kind_name(const AttrValue& v) {
  if (std::holds_alternative<std::monostate>(v)) return "null";
  if (std::holds_alternative<int64_t>(v)) return "int";
  if (std::holds_alternative<double>(v)) return "float";
  if (std::holds_alternative<bool>(v)) return "bool";
  if (std::holds_alternative<std::string>(v)) return "string";
  if (std::holds_alternative<std::vector<int64_t>>(v)) return "ints";
  if (std::holds_alternative<std::vector<double>>(v)) return "floats";
  if (std::holds_alternative<std::vector<std::string>>(v)) return "strings";
  return "null";
}

std::string attr_to_string(const AttrValue& v) {
  std::ostringstream ss;
  if (std::holds_alternative<std::monostate>(v)) {
    ss << "null";
  } else if (auto p = std::get_if<int64_t>(&v)) {
    ss << *p;
  } else if (auto p = std::get_if<double>(&v)) {
    ss << std::setprecision(9) << *p;
  } else if (auto p = std::get_if<bool>(&v)) {
    ss << (*p ? "true" : "false");
  } else if (auto p = std::get_if<std::string>(&v)) {
    ss << *p;
  } else if (auto p = std::get_if<std::vector<int64_t>>(&v)) {
    ss << "[";
    for (size_t i = 0; i < p->size(); ++i) {
      if (i) ss << ",";
      ss << (*p)[i];
    }
    ss << "]";
  } else if (auto p = std::get_if<std::vector<double>>(&v)) {
    ss << "[" << std::setprecision(9);
    for (size_t i = 0; i < p->size(); ++i) {
      if (i) ss << ",";
      ss << (*p)[i];
    }
    ss << "]";
  } else if (auto p = std::get_if<std::vector<std::string>>(&v)) {
    ss << "[";
    for (size_t i = 0; i < p->size(); ++i) {
      if (i) ss << ",";
      ss << (*p)[i];
    }
    ss << "]";
  }
  return ss.str();
}

// ---------------------------------------------------------------------------
// Diagnostics
// ---------------------------------------------------------------------------
std::string SourceLoc::str() const {
  std::ostringstream ss;
  if (!file.empty()) {
    ss << file;
    if (line) {
      ss << ":" << line;
      if (column) ss << ":" << column;
    }
  } else if (line) {
    ss << "line " << line;
    if (column) ss << ":" << column;
  }
  return ss.str();
}

const char* severity_name(Diagnostic::Severity s) {
  switch (s) {
    case Diagnostic::Severity::Error: return "error";
    case Diagnostic::Severity::Warning: return "warning";
    case Diagnostic::Severity::Info: return "info";
  }
  return "error";
}

std::string Diagnostic::str() const {
  std::ostringstream ss;
  ss << severity_name(severity);
  if (!code.empty()) ss << "[" << code << "]";
  if (loc.valid()) ss << " " << loc.str();
  if (node != kInvalidNode) ss << " node=" << node;
  if (value != kInvalidValue) ss << " value=" << value;
  if (!message.empty()) ss << ": " << message;
  return ss.str();
}

bool has_errors(const std::vector<Diagnostic>& diags) {
  for (const auto& d : diags) {
    if (d.is_error()) return true;
  }
  return false;
}

std::string format_diagnostics(const std::vector<Diagnostic>& diags) {
  std::ostringstream ss;
  for (const auto& d : diags) ss << d.str() << "\n";
  return ss.str();
}

// ---------------------------------------------------------------------------
// ConstantPool
// ---------------------------------------------------------------------------
uint64_t ConstantPool::add(const TensorType& type, std::vector<uint8_t> data,
                           std::string name, uint32_t alignment) {
  ConstantEntry e;
  e.id = static_cast<uint64_t>(entries_.size());
  e.type = type;
  e.data = std::move(data);
  e.name = std::move(name);
  e.alignment = alignment ? alignment : 64;
  entries_.push_back(std::move(e));
  return entries_.back().id;
}

uint64_t ConstantPool::intern(const TensorType& type,
                              const std::vector<uint8_t>& data,
                              const std::string& name, uint32_t alignment) {
  for (const auto& e : entries_) {
    if (e.type.dtype == type.dtype && e.type.shape == type.shape &&
        e.type.device == type.device && e.data == data) {
      return e.id;
    }
  }
  return add(type, data, name, alignment);
}

const ConstantEntry* ConstantPool::get(uint64_t id) const {
  if (id >= entries_.size()) return nullptr;
  return &entries_[static_cast<size_t>(id)];
}

ConstantEntry* ConstantPool::get(uint64_t id) {
  if (id >= entries_.size()) return nullptr;
  return &entries_[static_cast<size_t>(id)];
}

void ConstantPool::validate(std::vector<Diagnostic>& diags) const {
  for (size_t i = 0; i < entries_.size(); ++i) {
    const ConstantEntry& e = entries_[i];
    if (e.id != static_cast<uint64_t>(i)) {
      Diagnostic d;
      d.code = "E_CONST_ID";
      d.message = "constant entry id does not match pool index";
      diags.push_back(d);
    }
    if (!dtype_is_valid(e.type.dtype)) {
      Diagnostic d;
      d.code = "E_CONST_DTYPE";
      d.message = "constant entry has unknown dtype";
      diags.push_back(d);
    }
    if (e.type.has_dynamic_dim()) {
      Diagnostic d;
      d.code = "E_CONST_SHAPE";
      d.message = "constant entry has a dynamic dimension";
      diags.push_back(d);
    }
    if (e.type.dtype != DType::UNKNOWN && !e.type.has_dynamic_dim()) {
      uint64_t expect = e.type.byte_size();
      if (expect != static_cast<uint64_t>(e.data.size())) {
        Diagnostic d;
        d.code = "E_CONST_BYTES";
        std::ostringstream ss;
        ss << "constant payload size " << e.data.size() << " does not match "
           << expect << " bytes for " << e.type.str();
        d.message = ss.str();
        diags.push_back(d);
      }
    }
  }
}

// ---------------------------------------------------------------------------
// IRGraph
// ---------------------------------------------------------------------------
ValueId IRGraph::add_value(const TensorType& type, std::string name) {
  IRValue v;
  v.id = static_cast<ValueId>(values.size());
  v.type = type;
  v.name = std::move(name);
  values.push_back(std::move(v));
  return static_cast<ValueId>(values.size() - 1);
}

NodeId IRGraph::add_node(const std::string& op, std::vector<ValueId> inputs,
                         std::vector<ValueId> outputs, AttrMap attrs,
                         std::string name, SourceLoc loc, uint32_t flags) {
  IRNode n;
  n.id = static_cast<NodeId>(nodes.size());
  n.op = op;
  n.inputs = std::move(inputs);
  n.outputs = outputs;
  n.attrs = std::move(attrs);
  n.name = std::move(name);
  n.loc = std::move(loc);
  n.flags = flags;
  for (ValueId out : outputs) {
    if (out < values.size()) values[out].producer = n.id;
  }
  nodes.push_back(std::move(n));
  return static_cast<NodeId>(nodes.size() - 1);
}

const IRValue* IRGraph::find_value(ValueId id) const {
  return id < values.size() ? &values[id] : nullptr;
}
IRValue* IRGraph::find_value(ValueId id) {
  return id < values.size() ? &values[id] : nullptr;
}
const IRNode* IRGraph::find_node(NodeId id) const {
  return id < nodes.size() ? &nodes[id] : nullptr;
}
IRNode* IRGraph::find_node(NodeId id) {
  return id < nodes.size() ? &nodes[id] : nullptr;
}

bool IRGraph::toposort(std::vector<NodeId>& order, std::string* err) const {
  const size_t n = nodes.size();
  std::vector<size_t> indeg(n, 0);
  // producer values -> node ids
  std::vector<std::vector<size_t>> consumers(n);
  for (size_t i = 0; i < n; ++i) {
    const IRNode& node = nodes[i];
    std::vector<size_t> deps;
    for (ValueId in : node.inputs) {
      if (in >= values.size()) continue;
      NodeId p = values[in].producer;
      if (p == kInvalidNode || p >= n) continue;
      if (p == i) {
        if (err) *err = "node consumes its own output";
        return false;
      }
      deps.push_back(p);
    }
    std::sort(deps.begin(), deps.end());
    deps.erase(std::unique(deps.begin(), deps.end()), deps.end());
    for (size_t p : deps) {
      consumers[p].push_back(i);
      indeg[i]++;
    }
  }
  std::priority_queue<size_t, std::vector<size_t>, std::greater<size_t>> ready;
  for (size_t i = 0; i < n; ++i) {
    if (indeg[i] == 0) ready.push(i);
  }
  order.clear();
  order.reserve(n);
  while (!ready.empty()) {
    size_t u = ready.top();
    ready.pop();
    order.push_back(static_cast<NodeId>(u));
    for (size_t v : consumers[u]) {
      if (--indeg[v] == 0) ready.push(v);
    }
  }
  if (order.size() != n) {
    if (err) *err = "cycle detected in IR graph";
    return false;
  }
  return true;
}

bool IRGraph::reorder_topological(std::string* err) {
  std::vector<NodeId> order;
  if (!toposort(order, err)) return false;
  std::vector<IRNode> rebuilt;
  rebuilt.reserve(nodes.size());
  std::vector<NodeId> remap(nodes.size(), kInvalidNode);
  for (NodeId oldId : order) {
    IRNode n = nodes[oldId];
    remap[oldId] = static_cast<NodeId>(rebuilt.size());
    n.id = remap[oldId];
    rebuilt.push_back(std::move(n));
  }
  nodes = std::move(rebuilt);
  for (auto& v : values) v.producer = kInvalidNode;
  for (const auto& n : nodes) {
    for (ValueId out : n.outputs) {
      if (out < values.size()) values[out].producer = n.id;
    }
  }
  return true;
}

size_t IRGraph::replace_uses(ValueId oldv, ValueId newv) {
  if (oldv == newv) return 0;
  size_t count = 0;
  for (auto& n : nodes) {
    for (ValueId& in : n.inputs) {
      if (in == oldv) {
        in = newv;
        ++count;
      }
    }
  }
  for (ValueId& o : outputs) {
    if (o == oldv) {
      o = newv;
      ++count;
    }
  }
  return count;
}

size_t IRGraph::remove_nodes(const std::vector<NodeId>& dead) {
  std::vector<uint8_t> is_dead(nodes.size(), 0);
  for (NodeId id : dead) {
    if (id < nodes.size()) is_dead[id] = 1;
  }
  std::vector<NodeId> remap(nodes.size(), kInvalidNode);
  std::vector<IRNode> kept;
  kept.reserve(nodes.size());
  for (size_t i = 0; i < nodes.size(); ++i) {
    if (is_dead[i]) continue;
    remap[i] = static_cast<NodeId>(kept.size());
    IRNode n = nodes[i];
    n.id = remap[i];
    kept.push_back(std::move(n));
  }
  size_t removed = nodes.size() - kept.size();
  nodes = std::move(kept);
  for (auto& v : values) {
    if (v.producer != kInvalidNode) {
      if (v.producer >= remap.size() || remap[v.producer] == kInvalidNode) {
        v.producer = kInvalidNode;
      } else {
        v.producer = remap[v.producer];
      }
    }
  }
  return removed;
}

void IRGraph::validate(std::vector<Diagnostic>& diags) const {
  for (size_t i = 0; i < values.size(); ++i) {
    if (values[i].id != static_cast<ValueId>(i)) {
      Diagnostic d;
      d.code = "E_VALUE_ID";
      d.message = "value id does not match index";
      d.value = static_cast<ValueId>(i);
      diags.push_back(d);
    }
  }
  for (size_t i = 0; i < nodes.size(); ++i) {
    if (nodes[i].id != static_cast<NodeId>(i)) {
      Diagnostic d;
      d.code = "E_NODE_ID";
      d.message = "node id does not match index";
      d.node = static_cast<NodeId>(i);
      diags.push_back(d);
    }
  }
  for (NodeId id : inputs) {
    if (id >= values.size()) {
      Diagnostic d;
      d.code = "E_INPUT_REF";
      d.message = "graph input references missing value";
      d.value = id;
      diags.push_back(d);
    }
  }
  for (NodeId id : outputs) {
    if (id >= values.size()) {
      Diagnostic d;
      d.code = "E_OUTPUT_REF";
      d.message = "graph output references missing value";
      d.value = id;
      diags.push_back(d);
    }
  }
  std::vector<NodeId> order;
  std::string err;
  if (!toposort(order, &err)) {
    Diagnostic d;
    d.code = "E_CYCLE";
    d.message = err;
    diags.push_back(d);
  }
  constants.validate(diags);
}

// ---------------------------------------------------------------------------
// Op registry
// ---------------------------------------------------------------------------
namespace {
std::vector<OpInfo> build_registry() {
  // name, min_in, max_in (-1 unbounded), min_out, max_out, pure
  return {
      {"add", 2, 2, 1, 1, true},
      {"sub", 2, 2, 1, 1, true},
      {"mul", 2, 2, 1, 1, true},
      {"div", 2, 2, 1, 1, true},
      {"maximum", 2, 2, 1, 1, true},
      {"minimum", 2, 2, 1, 1, true},
      {"pow", 2, 2, 1, 1, true},
      {"equal", 2, 2, 1, 1, true},
      {"greater", 2, 2, 1, 1, true},
      {"less", 2, 2, 1, 1, true},
      {"logical_and", 2, 2, 1, 1, true},
      {"logical_or", 2, 2, 1, 1, true},
      {"neg", 1, 1, 1, 1, true},
      {"abs", 1, 1, 1, 1, true},
      {"exp", 1, 1, 1, 1, true},
      {"log", 1, 1, 1, 1, true},
      {"sqrt", 1, 1, 1, 1, true},
      {"tanh", 1, 1, 1, 1, true},
      {"sigmoid", 1, 1, 1, 1, true},
      {"relu", 1, 1, 1, 1, true},
      {"gelu", 1, 1, 1, 1, true},
      {"silu", 1, 1, 1, 1, true},
      {"softmax", 1, 1, 1, 1, true},
      {"dropout", 1, 1, 1, 1, true},
      {"rope", 1, 2, 1, 1, true},
      {"copy", 1, 1, 1, 1, true},
      {"identity", 1, 1, 1, 1, true},
      {"scale", 1, 2, 1, 1, true},
      {"bias_add", 2, 2, 1, 1, true},
      {"residual_add", 2, 2, 1, 1, true},
      {"matmul", 2, 2, 1, 1, true},
      {"linear", 2, 3, 1, 1, true},
      {"fused_linear_activation", 2, 3, 1, 1, true},
      {"embedding", 2, 2, 1, 1, true},
      {"layernorm", 1, 3, 1, 1, true},
      {"rmsnorm", 1, 3, 1, 1, true},
      {"attention", 3, 4, 1, 1, true},
      {"scaled_dot_product_attention", 3, 4, 1, 1, true},
      {"transpose", 1, 1, 1, 1, true},
      {"permute", 1, 1, 1, 1, true},
      {"reshape", 1, 1, 1, 1, true},
      {"cast", 1, 1, 1, 1, true},
      {"concat", 1, -1, 1, 1, true},
      {"split", 1, 1, 1, -1, true},
      {"slice", 1, 1, 1, 1, true},
      {"gather", 2, 2, 1, 1, true},
      {"reduce_sum", 1, 1, 1, 1, true},
      {"reduce_mean", 1, 1, 1, 1, true},
      {"reduce_max", 1, 1, 1, 1, true},
      {"argmax", 1, 1, 1, 1, true},
      {"batch_norm", 1, 5, 1, 1, true},
      {"where", 3, 3, 1, 1, true},
      {"pad", 1, 1, 1, 1, true},
      {"unsqueeze", 1, 1, 1, 1, true},
      {"squeeze", 1, 1, 1, 1, true},
      {"flatten", 1, 1, 1, 1, true},
      {"constant", 0, 0, 1, 1, true},
      {"input", 0, 0, 1, 1, true},
      {"output", 1, 1, 1, 1, true},
  };
}
}  // namespace

const std::vector<OpInfo>& op_registry() {
  static const std::vector<OpInfo> reg = build_registry();
  return reg;
}

const OpInfo* find_op(const std::string& op) {
  const auto& reg = op_registry();
  for (const auto& info : reg) {
    if (info.name == op) return &info;
  }
  return nullptr;
}

bool is_registered_op(const std::string& op) { return find_op(op) != nullptr; }

bool is_pure_op(const std::string& op) {
  const OpInfo* info = find_op(op);
  return info ? info->pure : false;
}

// ---------------------------------------------------------------------------
// Shape / dtype helpers
// ---------------------------------------------------------------------------
bool broadcast_shapes(const std::vector<int64_t>& a,
                      const std::vector<int64_t>& b,
                      std::vector<int64_t>& out) {
  const size_t rank = std::max(a.size(), b.size());
  out.assign(rank, 1);
  for (size_t i = 0; i < rank; ++i) {
    int64_t da = 1;
    int64_t db = 1;
    if (i < rank - a.size()) {
      da = 1;
    } else {
      da = a[i - (rank - a.size())];
    }
    if (i < rank - b.size()) {
      db = 1;
    } else {
      db = b[i - (rank - b.size())];
    }
    if (da == db) {
      out[i] = da;
    } else if (da == 1) {
      out[i] = db;
    } else if (db == 1) {
      out[i] = da;
    } else if (da < 0 && db < 0) {
      out[i] = -1;
    } else if (da < 0) {
      out[i] = (db == 0) ? 0 : -1;
    } else if (db < 0) {
      out[i] = (da == 0) ? 0 : -1;
    } else {
      return false;
    }
  }
  return true;
}

DType promote_dtype(DType a, DType b) {
  if (a == DType::UNKNOWN) return b;
  if (b == DType::UNKNOWN) return a;
  if (a == b) return a;
  if (a == DType::F32 || b == DType::F32) return DType::F32;
  if (a == DType::F16 || b == DType::F16) return DType::F16;
  if (a == DType::BF16 || b == DType::BF16) return DType::BF16;
  if (a == DType::I64 || b == DType::I64) return DType::I64;
  if (a == DType::I32 || b == DType::I32) return DType::I32;
  if (a == DType::I16 || b == DType::I16) return DType::I16;
  if (a == DType::I8 || b == DType::I8) return DType::I8;
  if (a == DType::U8 || b == DType::U8) return DType::U8;
  if (a == DType::BOOL || b == DType::BOOL) return DType::BOOL;
  return a;
}

bool is_broadcastable_to(const std::vector<int64_t>& from,
                         const std::vector<int64_t>& to) {
  if (from.size() > to.size()) return false;
  const size_t off = to.size() - from.size();
  for (size_t i = 0; i < from.size(); ++i) {
    int64_t f = from[i];
    int64_t t = to[off + i];
    if (f == 1 || f < 0 || t < 0) continue;
    if (f != t) return false;
  }
  return true;
}

}  // namespace ir
}  // namespace qwan
