// QWAN Neural IR core types.
//
// Self-contained C++17 representation shared by lowering, passes, verification,
// serialization, and the backend emission hook. No external dependencies.
#pragma once

#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <utility>
#include <variant>
#include <vector>

namespace qwan {
namespace ir {

using ValueId = uint32_t;
using NodeId = uint32_t;

constexpr ValueId kInvalidValue = 0xFFFFFFFFu;
constexpr NodeId kInvalidNode = 0xFFFFFFFFu;

// ---------------------------------------------------------------------------
// DType
// ---------------------------------------------------------------------------
enum class DType : uint16_t {
  UNKNOWN = 0,
  F32 = 1,
  F16 = 2,
  BF16 = 3,
  I64 = 4,
  I32 = 5,
  I16 = 6,
  I8 = 7,
  U8 = 8,
  BOOL = 9,
};

const char* dtype_name(DType dt);
DType dtype_from_string(const std::string& s);
bool dtype_is_valid(DType dt);
bool dtype_is_float(DType dt);
bool dtype_is_int(DType dt);
uint32_t dtype_size(DType dt);

// A tensor type: dtype + shape (-1 marks a dynamic dimension) + device.
struct TensorType {
  DType dtype = DType::F32;
  std::vector<int64_t> shape;
  std::string device = "cpu";

  TensorType() = default;
  TensorType(DType d, std::vector<int64_t> s, std::string dev = "cpu")
      : dtype(d), shape(std::move(s)), device(std::move(dev)) {}

  bool operator==(const TensorType& o) const {
    return dtype == o.dtype && shape == o.shape && device == o.device;
  }
  bool operator!=(const TensorType& o) const { return !(*this == o); }

  bool has_dynamic_dim() const;
  bool is_fully_static() const;
  // Returns -1 when any dimension is dynamic; returns 0 for zero-sized dims.
  int64_t numel() const;
  // Returns 0 on overflow or dynamic shape.
  uint64_t byte_size() const;
  std::string str() const;
};

// True when two tensor types are compatible (dynamic dims and UNKNOWN dtype
// match anything). Device mismatch is reported separately.
bool types_compatible(const TensorType& a, const TensorType& b);
// Merge two types: prefer concrete dtype/shape where the other is unknown or
// dynamic. Returns false if the known parts conflict.
bool merge_types(const TensorType& a, const TensorType& b, TensorType& out);

// ---------------------------------------------------------------------------
// Attributes
// ---------------------------------------------------------------------------
using AttrValue =
    std::variant<std::monostate, int64_t, double, bool, std::string,
                 std::vector<int64_t>, std::vector<double>,
                 std::vector<std::string>>;
using AttrMap = std::map<std::string, AttrValue>;

AttrValue attr_int(int64_t v);
AttrValue attr_float(double v);
AttrValue attr_bool(bool v);
AttrValue attr_string(std::string v);
AttrValue attr_ints(std::vector<int64_t> v);
AttrValue attr_floats(std::vector<double> v);
AttrValue attr_strings(std::vector<std::string> v);

bool attr_has(const AttrMap& attrs, const std::string& key);
bool attr_is_int(const AttrMap& attrs, const std::string& key);
bool attr_is_float(const AttrMap& attrs, const std::string& key);
bool attr_is_bool(const AttrMap& attrs, const std::string& key);
bool attr_is_string(const AttrMap& attrs, const std::string& key);
bool attr_is_ints(const AttrMap& attrs, const std::string& key);
bool attr_is_floats(const AttrMap& attrs, const std::string& key);
bool attr_is_strings(const AttrMap& attrs, const std::string& key);

int64_t attr_get_int(const AttrMap& attrs, const std::string& key,
                     int64_t def = 0);
double attr_get_float(const AttrMap& attrs, const std::string& key,
                      double def = 0.0);
bool attr_get_bool(const AttrMap& attrs, const std::string& key,
                   bool def = false);
std::string attr_get_string(const AttrMap& attrs, const std::string& key,
                            const std::string& def = std::string());
std::vector<int64_t> attr_get_ints(const AttrMap& attrs,
                                   const std::string& key,
                                   const std::vector<int64_t>& def = {});
std::vector<double> attr_get_floats(const AttrMap& attrs,
                                    const std::string& key,
                                    const std::vector<double>& def = {});
std::vector<std::string> attr_get_strings(
    const AttrMap& attrs, const std::string& key,
    const std::vector<std::string>& def = {});

std::string attr_to_string(const AttrValue& v);
const char* attr_kind_name(const AttrValue& v);

// ---------------------------------------------------------------------------
// Source locations and diagnostics
// ---------------------------------------------------------------------------
struct SourceLoc {
  std::string file;
  uint32_t line = 0;
  uint32_t column = 0;

  bool valid() const { return !file.empty() || line != 0 || column != 0; }
  std::string str() const;
};

struct Diagnostic {
  enum class Severity { Error, Warning, Info };
  Severity severity = Severity::Error;
  std::string code;
  std::string message;
  NodeId node = kInvalidNode;
  ValueId value = kInvalidValue;
  SourceLoc loc;

  bool is_error() const { return severity == Severity::Error; }
  std::string str() const;
};

const char* severity_name(Diagnostic::Severity s);
bool has_errors(const std::vector<Diagnostic>& diags);
// Returns a deterministic, newline-delimited text block.
std::string format_diagnostics(const std::vector<Diagnostic>& diags);

// ---------------------------------------------------------------------------
// Constant pool
// ---------------------------------------------------------------------------
// Tensor payloads are stored as raw little-endian bytes in row-major order.
struct ConstantEntry {
  uint64_t id = 0;
  TensorType type;
  std::vector<uint8_t> data;
  std::string name;
  uint32_t alignment = 64;
};

class ConstantPool {
 public:
  // Appends a new entry. Always allocates a fresh id.
  uint64_t add(const TensorType& type, std::vector<uint8_t> data,
               std::string name = std::string(),
               uint32_t alignment = 64);
  // Returns an existing id for identical dtype/shape/device/bytes, else adds.
  uint64_t intern(const TensorType& type, const std::vector<uint8_t>& data,
                  const std::string& name = std::string(),
                  uint32_t alignment = 64);

  const ConstantEntry* get(uint64_t id) const;
  ConstantEntry* get(uint64_t id);
  bool contains(uint64_t id) const { return get(id) != nullptr; }
  size_t size() const { return entries_.size(); }
  const std::vector<ConstantEntry>& entries() const { return entries_; }
  std::vector<ConstantEntry>& entries() { return entries_; }
  void clear() { entries_.clear(); }

  // Checks entry count / id / dtype / shape / byte-count consistency.
  void validate(std::vector<Diagnostic>& diags) const;

 private:
  std::vector<ConstantEntry> entries_;
};

// ---------------------------------------------------------------------------
// IR values, nodes, graph
// ---------------------------------------------------------------------------
struct IRValue {
  ValueId id = kInvalidValue;
  TensorType type;
  std::string name;
  bool is_constant = false;
  uint64_t constant_id = 0;
  NodeId producer = kInvalidNode;
  SourceLoc loc;
  AttrMap attrs;
};

// Node flag bits.
enum NodeFlags : uint32_t {
  kNodeNone = 0,
  kNodePure = 1u << 0,
  kNodeFused = 1u << 1,
  kNodeSideEffect = 1u << 2,
  kNodeStateful = 1u << 3,
};

struct IRNode {
  NodeId id = kInvalidNode;
  std::string op;
  std::vector<ValueId> inputs;
  std::vector<ValueId> outputs;
  AttrMap attrs;
  std::string name;
  SourceLoc loc;
  uint32_t flags = 0;
};

struct IRGraph {
  std::vector<IRValue> values;  // value.id == index
  std::vector<IRNode> nodes;    // node.id == index
  std::vector<ValueId> inputs;
  std::vector<ValueId> outputs;
  std::map<std::string, std::string> metadata;
  ConstantPool constants;

  // Creation helpers.
  ValueId add_value(const TensorType& type, std::string name = std::string());
  NodeId add_node(const std::string& op, std::vector<ValueId> inputs,
                  std::vector<ValueId> outputs, AttrMap attrs = AttrMap(),
                  std::string name = std::string(), SourceLoc loc = SourceLoc(),
                  uint32_t flags = 0);

  const IRValue* find_value(ValueId id) const;
  IRValue* find_value(ValueId id);
  const IRNode* find_node(NodeId id) const;
  IRNode* find_node(NodeId id);
  const IRValue& value(ValueId id) const { return values.at(id); }
  IRValue& value(ValueId id) { return values.at(id); }
  const IRNode& node(NodeId id) const { return nodes.at(id); }
  IRNode& node(NodeId id) { return nodes.at(id); }

  // Deterministic Kahn topological sort (ties broken by node id).
  // Returns false and fills err when a cycle is present.
  bool toposort(std::vector<NodeId>& order, std::string* err = nullptr) const;
  // Reorders nodes topologically, updating ids and value producers.
  bool reorder_topological(std::string* err = nullptr);

  // Replace all uses of oldv in node inputs and graph outputs with newv.
  // Returns the number of replacements made.
  size_t replace_uses(ValueId oldv, ValueId newv);

  // Removes the listed nodes (compacts node ids) and clears orphaned
  // producers. Values are preserved (orphans remain valid for debugging).
  // Returns the number of removed nodes.
  size_t remove_nodes(const std::vector<NodeId>& dead);

  // Structural validation (delegates to full verification).
  void validate(std::vector<Diagnostic>& diags) const;
};

// ---------------------------------------------------------------------------
// Op registry
// ---------------------------------------------------------------------------
struct OpInfo {
  std::string name;
  int min_inputs = 0;
  int max_inputs = 0;  // -1 means unbounded
  int min_outputs = 0;
  int max_outputs = 0;  // -1 means unbounded
  bool pure = true;
  bool known_shape = true;
};

const std::vector<OpInfo>& op_registry();
const OpInfo* find_op(const std::string& op);
bool is_registered_op(const std::string& op);
bool is_pure_op(const std::string& op);

// Shape/dtype helpers shared by inference and passes.
bool broadcast_shapes(const std::vector<int64_t>& a,
                      const std::vector<int64_t>& b,
                      std::vector<int64_t>& out);
DType promote_dtype(DType a, DType b);
bool is_broadcastable_to(const std::vector<int64_t>& from,
                         const std::vector<int64_t>& to);

}  // namespace ir
}  // namespace qwan
