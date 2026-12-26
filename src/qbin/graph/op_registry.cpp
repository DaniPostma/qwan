#include "op_registry.hpp"

#include <limits>
#include <unordered_set>
#include <utility>

namespace qbin {
namespace graph {

namespace {

bool fail(std::string* error, const std::string& message) {
  if (error != nullptr) *error = message;
  return false;
}

AttrSchema schema(const char* name, AttrType type, bool required = false) {
  AttrSchema s;
  s.name = name;
  s.type = type;
  s.required = required;
  return s;
}

AttrSchema schema_default(const char* name, AttrType type,
                          AttributeValue value) {
  AttrSchema s;
  s.name = name;
  s.type = type;
  s.required = false;
  s.has_default = true;
  s.default_value = std::move(value);
  return s;
}

OpDesc make_op(OpId id, const char* name, uint16_t min_arity,
               uint16_t max_arity, std::vector<AttrSchema> attrs) {
  OpDesc d;
  d.id = id;
  d.name = name;
  d.min_arity = min_arity;
  d.max_arity = max_arity;
  d.attrs = std::move(attrs);
  return d;
}

std::vector<OpDesc> builtin_descs() {
  const uint16_t kVariadicMax = std::numeric_limits<uint16_t>::max();
  std::vector<OpDesc> v;
  v.push_back(make_op(kOpMatMul, "matmul", 2, 2,
                      {schema_default("transpose_a", AttrType::Bool,
                                      AttributeValue::make_bool(false)),
                       schema_default("transpose_b", AttrType::Bool,
                                      AttributeValue::make_bool(false))}));
  v.push_back(make_op(kOpLinear, "linear", 2, 3, {}));
  v.push_back(make_op(kOpEmbedding, "embedding", 2, 2,
                      {schema_default("padding_idx", AttrType::I64,
                                      AttributeValue::make_i64(-1))}));
  v.push_back(make_op(kOpLayerNorm, "layernorm", 2, 3,
                      {schema_default("eps", AttrType::F64,
                                      AttributeValue::make_f64(1e-5)),
                       schema_default("normalized_shape", AttrType::IntList,
                                      AttributeValue::make_int_list({}))}));
  v.push_back(make_op(kOpRMSNorm, "rmsnorm", 2, 2,
                      {schema_default("eps", AttrType::F64,
                                      AttributeValue::make_f64(1e-6))}));
  v.push_back(make_op(kOpRelu, "relu", 1, 1, {}));
  v.push_back(make_op(kOpGelu, "gelu", 1, 1,
                      {schema_default("approximate", AttrType::String,
                                      AttributeValue::make_string("none"))}));
  v.push_back(make_op(kOpSilu, "silu", 1, 1, {}));
  v.push_back(make_op(kOpSoftmax, "softmax", 1, 1,
                      {schema_default("axis", AttrType::I64,
                                      AttributeValue::make_i64(-1))}));
  v.push_back(make_op(kOpAttention, "attention", 3, 4,
                      {schema_default("causal", AttrType::Bool,
                                      AttributeValue::make_bool(false)),
                       schema_default("scale", AttrType::F64,
                                      AttributeValue::make_f64(0.0)),
                       schema_default("num_heads", AttrType::I64,
                                      AttributeValue::make_i64(1))}));
  v.push_back(make_op(kOpCrossEntropy, "cross_entropy", 2, 2,
                      {schema_default("reduction", AttrType::String,
                                      AttributeValue::make_string("mean"))}));
  v.push_back(make_op(kOpMse, "mse", 2, 2,
                      {schema_default("reduction", AttrType::String,
                                      AttributeValue::make_string("mean"))}));
  v.push_back(make_op(kOpAdd, "add", 2, 2, {}));
  v.push_back(make_op(kOpMul, "mul", 2, 2, {}));
  v.push_back(make_op(kOpReshape, "reshape", 1, 2,
                      {schema("shape", AttrType::IntList, true)}));
  v.push_back(make_op(kOpTranspose, "transpose", 1, 1,
                      {schema_default("perm", AttrType::IntList,
                                      AttributeValue::make_int_list({}))}));
  v.push_back(make_op(kOpConcat, "concat", 1, kVariadicMax,
                      {schema_default("axis", AttrType::I64,
                                      AttributeValue::make_i64(0))}));
  v.push_back(make_op(kOpCast, "cast", 1, 1,
                      {schema_default("dtype", AttrType::String,
                                      AttributeValue::make_string("f32"))}));
  v.push_back(make_op(kOpQuantize, "quantize", 1, 1,
                      {schema_default("bits", AttrType::I64,
                                      AttributeValue::make_i64(8)),
                       schema_default("scheme", AttrType::String,
                                      AttributeValue::make_string("symmetric"))}));
  v.push_back(make_op(kOpDequantize, "dequantize", 1, 1, {}));
  v.push_back(make_op(kOpConst, "const", 0, 0,
                      {schema_default("value", AttrType::Bytes,
                                      AttributeValue::make_bytes({}))}));
  v.push_back(make_op(kOpInput, "input", 0, 0,
                      {schema_default("name", AttrType::String,
                                      AttributeValue::make_string(""))}));
  v.push_back(make_op(kOpOutput, "output", 1, 1,
                      {schema_default("name", AttrType::String,
                                      AttributeValue::make_string(""))}));
  return v;
}

bool is_builtin_op_name(const std::string& name) {
  for (OpId id = 1; id <= kOpOutput; ++id) {
    const char* n = builtin_op_name(id);
    if (n != nullptr && name == n) return true;
  }
  return false;
}

}  // namespace

const AttrSchema* OpDesc::find_attr(const std::string& attr_name) const {
  for (const AttrSchema& s : attrs) {
    if (s.name == attr_name) return &s;
  }
  return nullptr;
}

const char* builtin_op_name(OpId id) {
  switch (id) {
    case kOpMatMul: return "matmul";
    case kOpLinear: return "linear";
    case kOpEmbedding: return "embedding";
    case kOpLayerNorm: return "layernorm";
    case kOpRMSNorm: return "rmsnorm";
    case kOpRelu: return "relu";
    case kOpGelu: return "gelu";
    case kOpSilu: return "silu";
    case kOpSoftmax: return "softmax";
    case kOpAttention: return "attention";
    case kOpCrossEntropy: return "cross_entropy";
    case kOpMse: return "mse";
    case kOpAdd: return "add";
    case kOpMul: return "mul";
    case kOpReshape: return "reshape";
    case kOpTranspose: return "transpose";
    case kOpConcat: return "concat";
    case kOpCast: return "cast";
    case kOpQuantize: return "quantize";
    case kOpDequantize: return "dequantize";
    case kOpConst: return "const";
    case kOpInput: return "input";
    case kOpOutput: return "output";
    default: return nullptr;
  }
}

bool is_builtin_op_id(OpId id) { return builtin_op_name(id) != nullptr; }

const AttrSchema* find_attr_schema(const OpDesc& op, const std::string& name) {
  return op.find_attr(name);
}

OpRegistry OpRegistry::with_builtins() {
  OpRegistry r;
  r.register_builtins();
  return r;
}

void OpRegistry::register_builtins() {
  for (const OpDesc& desc : builtin_descs()) {
    if (const OpDesc* existing = find(desc.id)) {
      if (existing->name == desc.name) continue;
    }
    if (find_id(desc.name) != kInvalidOpId) continue;
    std::string ignored;
    register_op(desc, &ignored);
  }
}

bool OpRegistry::register_op(const OpDesc& desc, std::string* error) {
  if (desc.id == kInvalidOpId) {
    return fail(error, "op id 0 is reserved");
  }
  if (desc.name.empty()) {
    return fail(error, "op name must not be empty");
  }
  if (desc.min_arity > desc.max_arity) {
    return fail(error, "op min_arity exceeds max_arity");
  }

  if (is_builtin_op_id(desc.id)) {
    const char* expected = builtin_op_name(desc.id);
    if (desc.name != expected) {
      return fail(error, "op id " + std::to_string(desc.id) +
                             " is reserved for built-in '" + expected + "'");
    }
  } else {
    if (desc.id < kFirstCustomOpId) {
      return fail(error, "op id " + std::to_string(desc.id) +
                             " is reserved for future built-ins");
    }
    if (desc.id == std::numeric_limits<OpId>::max()) {
      return fail(error, "op id UINT32_MAX is reserved");
    }
    if (is_builtin_op_name(desc.name)) {
      return fail(error, "op name '" + desc.name +
                             "' is reserved for a built-in operation");
    }
  }

  if (by_id_.find(desc.id) != by_id_.end()) {
    return fail(error, "duplicate op id " + std::to_string(desc.id));
  }
  if (by_name_.find(desc.name) != by_name_.end()) {
    return fail(error, "duplicate op name '" + desc.name + "'");
  }

  std::unordered_set<std::string> attr_names;
  for (const AttrSchema& s : desc.attrs) {
    if (s.name.empty()) {
      return fail(error, "attribute schema name must not be empty");
    }
    if (!is_valid_attr_type(s.type)) {
      return fail(error, "attribute schema '" + s.name +
                             "' has invalid type");
    }
    if (!attr_names.insert(s.name).second) {
      return fail(error, "duplicate attribute schema '" + s.name + "'");
    }
    if (s.required && s.has_default) {
      return fail(error, "required attribute '" + s.name +
                             "' must not declare a default");
    }
    if (s.has_default) {
      if (!attribute_value_is_valid(s.default_value, nullptr)) {
        return fail(error, "attribute schema '" + s.name +
                               "' has invalid default value");
      }
      if (s.default_value.type != s.type) {
        return fail(error, "default value type mismatch for attribute '" +
                               s.name + "'");
      }
    }
  }

  const size_t idx = ops_.size();
  ops_.push_back(desc);
  by_id_[desc.id] = idx;
  by_name_[desc.name] = desc.id;
  if (desc.id >= kFirstCustomOpId && desc.id >= next_custom_id_) {
    if (desc.id < std::numeric_limits<OpId>::max()) {
      next_custom_id_ = desc.id + 1;
    }
  }
  return true;
}

OpId OpRegistry::register_custom(const std::string& name, uint16_t min_arity,
                                 uint16_t max_arity,
                                 std::vector<AttrSchema> attrs,
                                 std::string* error) {
  OpId id = next_custom_id_;
  if (id < kFirstCustomOpId) id = kFirstCustomOpId;
  while (find(id) != nullptr || is_builtin_op_id(id)) {
    if (id == std::numeric_limits<OpId>::max() - 1) {
      fail(error, "custom op id space exhausted");
      return kInvalidOpId;
    }
    ++id;
  }
  if (id == std::numeric_limits<OpId>::max()) {
    fail(error, "custom op id space exhausted");
    return kInvalidOpId;
  }
  OpDesc desc;
  desc.id = id;
  desc.name = name;
  desc.min_arity = min_arity;
  desc.max_arity = max_arity;
  desc.attrs = std::move(attrs);
  if (!register_op(desc, error)) return kInvalidOpId;
  next_custom_id_ = id + 1;
  return id;
}

bool OpRegistry::register_custom_with_id(OpId id, const std::string& name,
                                         uint16_t min_arity,
                                         uint16_t max_arity,
                                         std::vector<AttrSchema> attrs,
                                         std::string* error) {
  if (id < kFirstCustomOpId) {
    return fail(error, "custom op id must be >= " +
                           std::to_string(kFirstCustomOpId));
  }
  OpDesc desc;
  desc.id = id;
  desc.name = name;
  desc.min_arity = min_arity;
  desc.max_arity = max_arity;
  desc.attrs = std::move(attrs);
  return register_op(desc, error);
}

const OpDesc* OpRegistry::find(OpId id) const {
  auto it = by_id_.find(id);
  if (it == by_id_.end()) return nullptr;
  return &ops_[it->second];
}

const OpDesc* OpRegistry::find(const std::string& name) const {
  auto it = by_name_.find(name);
  if (it == by_name_.end()) return nullptr;
  return find(it->second);
}

OpId OpRegistry::find_id(const std::string& name) const {
  auto it = by_name_.find(name);
  return it == by_name_.end() ? kInvalidOpId : it->second;
}

const char* OpRegistry::name_of(OpId id) const {
  const OpDesc* d = find(id);
  return d == nullptr ? nullptr : d->name.c_str();
}

std::vector<OpDesc> OpRegistry::sorted_ops() const {
  std::vector<OpDesc> result = ops_;
  for (size_t i = 1; i < result.size(); ++i) {
    OpDesc key = result[i];
    size_t j = i;
    while (j > 0 && result[j - 1].id > key.id) {
      result[j] = result[j - 1];
      --j;
    }
    result[j] = key;
  }
  return result;
}

bool validate_node_attributes(const OpDesc& op,
                              const std::vector<NamedAttribute>& attrs,
                              std::string* error) {
  std::unordered_set<std::string> seen;
  for (const NamedAttribute& attr : attrs) {
    if (attr.name.empty()) {
      return fail(error, "node attribute name must not be empty");
    }
    if (!seen.insert(attr.name).second) {
      return fail(error, "duplicate node attribute '" + attr.name + "'");
    }
    const AttrSchema* schema = op.find_attr(attr.name);
    if (schema == nullptr) {
      return fail(error, "unknown attribute '" + attr.name + "' for op '" +
                             op.name + "'");
    }
    if (!attribute_value_is_valid(attr.value, error)) return false;
    if (attr.value.type != schema->type) {
      return fail(error, "attribute '" + attr.name + "' for op '" + op.name +
                             "' expects " + attr_type_name(schema->type) +
                             " but got " + attr_type_name(attr.value.type));
    }
  }
  for (const AttrSchema& schema : op.attrs) {
    if (schema.required && seen.find(schema.name) == seen.end()) {
      return fail(error, "missing required attribute '" + schema.name +
                             "' for op '" + op.name + "'");
    }
  }
  return true;
}

}  // namespace graph
}  // namespace qbin
