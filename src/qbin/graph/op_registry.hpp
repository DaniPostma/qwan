#pragma once

#include "attributes.hpp"

#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

namespace qbin {
namespace graph {

using OpId = uint32_t;

constexpr OpId kInvalidOpId = 0;

// Stable built-in operation IDs.
constexpr OpId kOpMatMul = 1;
constexpr OpId kOpLinear = 2;
constexpr OpId kOpEmbedding = 3;
constexpr OpId kOpLayerNorm = 4;
constexpr OpId kOpRMSNorm = 5;
constexpr OpId kOpRelu = 6;
constexpr OpId kOpGelu = 7;
constexpr OpId kOpSilu = 8;
constexpr OpId kOpSoftmax = 9;
constexpr OpId kOpAttention = 10;
constexpr OpId kOpCrossEntropy = 11;
constexpr OpId kOpMse = 12;
constexpr OpId kOpAdd = 13;
constexpr OpId kOpMul = 14;
constexpr OpId kOpReshape = 15;
constexpr OpId kOpTranspose = 16;
constexpr OpId kOpConcat = 17;
constexpr OpId kOpCast = 18;
constexpr OpId kOpQuantize = 19;
constexpr OpId kOpDequantize = 20;
constexpr OpId kOpConst = 21;
constexpr OpId kOpInput = 22;
constexpr OpId kOpOutput = 23;

constexpr OpId kFirstCustomOpId = 1000;

struct AttrSchema {
  std::string name;
  AttrType type = AttrType::I64;
  bool required = false;
  bool has_default = false;
  AttributeValue default_value;
};

struct OpDesc {
  OpId id = kInvalidOpId;
  std::string name;
  uint16_t min_arity = 0;
  uint16_t max_arity = 0;
  std::vector<AttrSchema> attrs;

  const AttrSchema* find_attr(const std::string& attr_name) const;
};

const char* builtin_op_name(OpId id);
bool is_builtin_op_id(OpId id);
const AttrSchema* find_attr_schema(const OpDesc& op, const std::string& name);

class OpRegistry {
 public:
  OpRegistry() = default;

  // Returns a registry pre-populated with the 23 built-in operations.
  static OpRegistry with_builtins();
  static OpRegistry empty() { return OpRegistry(); }

  // Idempotently adds built-ins that are not already present.
  void register_builtins();

  // Registers an op descriptor with collision and schema checks.
  bool register_op(const OpDesc& desc, std::string* error = nullptr);

  // Registers a custom op with an automatically assigned ID >= 1000.
  // Returns kInvalidOpId on failure.
  OpId register_custom(const std::string& name, uint16_t min_arity,
                       uint16_t max_arity, std::vector<AttrSchema> attrs = {},
                       std::string* error = nullptr);

  // Registers a custom op with an explicit ID (must be >= 1000).
  bool register_custom_with_id(OpId id, const std::string& name,
                               uint16_t min_arity, uint16_t max_arity,
                               std::vector<AttrSchema> attrs = {},
                               std::string* error = nullptr);

  const OpDesc* find(OpId id) const;
  const OpDesc* find(const std::string& name) const;
  OpId find_id(const std::string& name) const;
  const char* name_of(OpId id) const;

  const std::vector<OpDesc>& ops() const { return ops_; }
  size_t size() const { return ops_.size(); }
  bool empty() const { return ops_.empty(); }

  // Copy of ops sorted by ascending ID (deterministic serialization order).
  std::vector<OpDesc> sorted_ops() const;

 private:
  std::vector<OpDesc> ops_;
  std::unordered_map<OpId, size_t> by_id_;
  std::unordered_map<std::string, OpId> by_name_;
  OpId next_custom_id_ = kFirstCustomOpId;
};

// Validates that `attrs` conform to the operation's attribute schema.
bool validate_node_attributes(const OpDesc& op,
                              const std::vector<NamedAttribute>& attrs,
                              std::string* error = nullptr);

}  // namespace graph
}  // namespace qbin
